"""宿主核心（契约 5 §1 进程模型、§4 握手、§5 持久化；契约 2 §5 存储、§6 分支）。

一把进程锁下的当前局上下文。数据流：

  HTTP 端点（app.py）→ Host 方法 → [写操作] deepcopy 当前状态 → engine_ops 改内存态并产事件草稿
      → 分配 seq / event_id、装信封 → 引擎状态原子写（meta.host_revision + meta.last_commit）
      → events.jsonl 追加 + fsync → game.json 更新 → 快照（按事件类型）→ 推流 → 返回

重开（game.open）对账：引擎修订号 − 日志末条 engine_revision = 0 正常；= 1 且 last_commit 对得上 → 把
last_commit.events 补追加（healed_from_last_commit）；其余 → NEEDS_RECOVERY，不猜。

棒 2（已接）：`narrator.NarratorService(host, adapter)` 把自己挂到 `Host.narrator` / `Host.narrator_hook`——`/input` 落完
`player.action` 后调用它，在工作线程里组包、调模型、把 `model.call_recorded` → `narration.rendered` → … → `await.input`
经同一条 `_commit` 入账；`/call/<id>/cancel`、`/regenerate` 转给它；`game_close` / `shutdown` 先取消进行中的调用。
棒 4（已接）：`Host.imports`（`POST /imports`，主进程调）走同一条 `_commit` 管线，一批里写 `symbol.imported`（原符号、读法留档）
+ `constraint.activated`（只放 Ada 那句话；`scope` / `expires` 按带入时刻是否在场景内定）；`scene.left` 产生时（`_op_context.scene_leave`）
同批派生 `constraint.expired`（`scene_left` / `next_scene_left` 两种规则）；手动清走 `Host.constraint_expire`（`POST /constraints/<id>/expire`）；
`view_constraints()` 从日志派生生效集合，`include="expired"` 另给 `kind=past_constraint` 的往事。
棒 3 对接：事件流帧（`event` / `engine.status`）与错误形状都在这里定型。
棒 BH（遭遇怎么开，决策 §5.4）：引擎写操作都走 `run_engine_op`（`dnd_op` 与宿主自己发起的开战共用）；叙述层的遭遇提议通过后由
`narrator` 在本拍落账后调它跑 `combat/begin`；`rules.auto_begin_forced_encounter`（缺省关）为真时，`scene.entered` 落账后
（新建一局、换地点两处）`_auto_begin_forced` 对 mode=强制、未开过的组开战。
"""
import copy
import hashlib
import json
import logging
import os
import queue
import re
import threading
import time
import traceback
from functools import wraps
from collections import OrderedDict

from . import combat_arbiter, config, engine_ops, events as ev, model_layer, party_contract
from .gamestore import GameDir, GameLock, GameLocked, valid_branch_id, valid_game_id

import dnd5e      # noqa: E402  (engine_ops 已把仓库根加进 sys.path)
import dnd_hub    # noqa: E402


from .character_contract import CharacterContractError
from . import character_instance
from .character_instance import CharacterInstanceError
from .character_library import CharacterLibraryError


class HostError(Exception):
    """统一错误形状：HTTP 状态 + {"ok": false, "error": {"code", "detail", "request_id", ...}}。"""

    def __init__(self, code, status, detail, request_id=None, **extra):
        super().__init__(detail)
        self.code = code
        self.status = status
        self.detail = detail
        self.request_id = request_id
        self.extra = extra

    def body(self):
        err = {"code": self.code, "detail": self.detail, "request_id": self.request_id}
        err.update(self.extra)
        return {"ok": False, "error": err}


def _runtime_operation(method):
    """Scope immutable binding admission to this actual lock-held operation."""
    @wraps(method)
    def call(host, *args, **kwargs):
        from .runtime_bindings import operation
        with host.lock, operation(host.session):
            return method(host, *args, **kwargs)
    return call


def _token_fingerprint(token):
    return hashlib.sha256((token or "").encode("utf-8")).hexdigest()[:16]


class Session:
    """当前打开的一局：目录、game.json、内存状态、修订号、日志、锁、幂等缓存。"""

    def __init__(self, gdir, meta, state, log, lock):
        self.gdir = gdir
        self.game_id = gdir.game_id
        self.session_id = ev.new_ulid()          # 本次打开生命周期；只在内存，不写入游戏元信息
        self.meta = meta
        self.state = state
        self.log = log
        self.lock = lock
        self.request_cache = OrderedDict()
        self.healed = False
        self.storage_pending = None
        self.notification_pending = {}
        self.notification_persistence = "durable"
        from .model_attempts import ModelAttempts
        self.model_attempts = ModelAttempts(gdir.dir, self.game_id)

    @property
    def revision(self):
        return int((self.state.get("meta") or {}).get("host_revision") or 0)

    @property
    def branch_id(self):
        return self.meta["branch_id"]

    @property
    def scene(self):
        return self.meta.get("scene") or {}

    def next_id(self, prefix):
        counters = self.meta.setdefault("counters", {})
        counters[prefix] = int(counters.get(prefix) or 0) + 1
        return f"{prefix}-{counters[prefix]:04d}"

    # ── 分支谱系与有效视图（契约 2 §6.1）──
    def lineage(self, branch_id=None):
        """[(branch_id, seq_cap)]：当前分支 cap=None；每个祖先只看 seq ≤ 子分支 fork_seq 的事件。"""
        branches = self.meta.get("branches") or {}
        chain = []
        b = branch_id or self.branch_id
        cap = None
        seen = set()
        while b and b not in seen:
            seen.add(b)
            chain.append((b, cap))
            info = branches.get(b) or {}
            cap = info.get("fork_seq")
            b = info.get("parent")
        return chain

    def view(self, branch_id=None):
        """当前分支谱系内的事件，按 seq 升序（作废集合在此棒还没有消费者，先不剔除）。"""
        caps = dict(self.lineage(branch_id))
        out = []
        for e in self.log.events:
            b = e.get("branch_id")
            if b not in caps:
                continue
            cap = caps[b]
            if cap is not None and int(e.get("seq") or 0) > int(cap):
                continue
            out.append(e)
        out.sort(key=lambda e: int(e.get("seq") or 0))
        return out

    def effective_view(self, branch_id=None):
        """有效视图（契约 2 §6.1）：谱系内且未被 record.voided 指向（含 cascade）。叙述输入包、重新生成都读它。"""
        v = self.view(branch_id)
        voided = set()
        for e in v:
            if e.get("type") == "record.voided":
                p = e.get("payload") or {}
                voided.update(p.get("target_ids") or [])
                voided.update(p.get("cascade") or [])
        return [e for e in v if e.get("event_id") not in voided]

    def last_seq(self):
        v = self.view()
        if v:
            return int(v[-1]["seq"])
        info = (self.meta.get("branches") or {}).get(self.branch_id) or {}
        return int(info.get("fork_seq") or 0)

    def log_revision(self):
        """日志末条带 engine_revision 的事件的修订号（对账用）。"""
        for e in reversed(self.view()):
            if e.get("engine_revision") is not None:
                return int(e["engine_revision"])
        return 0


class Host:
    def __init__(self, data_dir, token, *, scripts_dir=None, packs_builtin_dir=None, log_dir=None,
                 log_level="INFO", renderer_origin=None, secrets=None, host_config=None, logger=None):
        self.data_dir = os.path.abspath(data_dir)
        self.games_root = os.path.join(self.data_dir, "games")
        self.token = token or ""
        self.token_fp = _token_fingerprint(self.token)
        self.scripts_dir = scripts_dir or dnd5e.SCRIPTS
        self.packs_builtin_dir = packs_builtin_dir or os.path.join(engine_ops.REPO, "packs")
        self.renderer_origin = renderer_origin or config.DEFAULT_RENDERER_ORIGIN   # 预检与 CORS 只认这一个来源
        self.secrets = dict(secrets or {})          # 只在内存（契约 5 §6.3）
        self.credential_epoch = os.urandom(16).hex()
        self.host_config = dict(host_config or {})
        self.lock = threading.RLock()
        from .model_probes import PurposeProbes
        self.model_probes = PurposeProbes(self)
        from .model_catalog import ModelCatalog
        self.model_catalog = ModelCatalog(self)
        from .scene_opening import SceneOpening
        self.scene_opening = SceneOpening(self)
        from .style_presets import StylePresetStore
        self.style_presets = StylePresetStore(self.data_dir)
        from .character_library import CharacterLibraryStore
        self.characters = CharacterLibraryStore(self.data_dir)
        from .prompt_config import PromptConfigStore
        self.prompt_toolbox = PromptConfigStore(self.style_presets)
        self.session = None
        self.shutting_down = False
        self.closing = False                       # 普通关局流程：取消录制落账期间不再拉起新记忆任务
        self.model_recovering = False              # 只补本地模型审计时暂停派生模型调度
        self._stream_stop = threading.Event()
        self._subscribers = []
        self._subs_lock = threading.Lock()
        self._arbiter_calls = set()
        self.pid = os.getpid()
        self.narrator_hook = None                   # 棒 2：callable(host, player_event) -> call_id | None（narrator.NarratorService 接上）
        self.narrator = None                        # 棒 2：NarratorService 实例（取消 / 重新生成 / BEAT_IN_PROGRESS 守门）
        self.director = None                        # T-059：拍前导演；只经事件投影与同一 _commit 生效
        self.director_v2 = None                     # T-059：演员请求/探针的 director/2 生命周期
        self._director_threads = set()              # 输入已返回后，等待审核再续原演员的守护线程
        self.memory = None                          # 棒 BS：memory.MemoryService 实例（_commit 末尾回调 + 三个转发；None = 没挂记忆服务）
        self.voice = None                           # T062：派生语音服务，不写故事真值
        self.spirit = None                          # T065：独立符号账与解读服务
        self.sillytavern = None                     # 小剧场：内建页的后端服务（由 app.py 注册路由时建立）
        self.desktop_extensions = None
        self.desktop_extension_shutdown = []
        self.desktop_extension_resume = []
        self.runtime_random = None                  # T-057 K3-B：运行战斗的随机源（None = 真骰/茭杯；隔离冒烟可注入固定源）
        self.runtime_encounter_source = None
        if self.rule("v3_author_samples"):
            from .runtime_encounters import stormwreck_sources
            self.runtime_encounter_source = stormwreck_sources
        self.runtime_autonomous_intent_source = None  # 正式同伴选择器尚待接入；无意图时引擎明确停下
        from .stormwreck_host import StormwreckHost
        self.play = StormwreckHost(self)
        from .world_host import WorldActions
        self.world_actions = WorldActions(self)
        from .action_story import ActionStory
        self.action_story = ActionStory(self)
        from .journey_input import JourneyInput
        self.journey_input = JourneyInput(self)
        from .actor_actions import ActorActions
        self.actor_actions = ActorActions(self)
        from .runtime_requests import RuntimeRequests
        self.runtime_requests = RuntimeRequests(self)
        from .runtime_intents import RuntimeIntents
        self.runtime_intents = RuntimeIntents(self)
        from .director_dnd_agent import DndDirectorAgentService
        self.director_agent = DndDirectorAgentService(self)
        from .world_oracle import WorldOracleService
        self.world_oracle = WorldOracleService(self)
        from .sidequest_service import SidequestService
        self.sidequest = SidequestService(self)
        self.ready_reason = None
        self.log = logger or logging.getLogger("service.host")
        self.started_at = time.time()
        self._prepare()

    # ── 启动自检（契约 5 §1.2-9）──
    def _prepare(self):
        reasons = []
        try:
            os.makedirs(self.games_root, exist_ok=True)
            probe = os.path.join(self.data_dir, ".write_probe")
            with open(probe, "w") as f:
                f.write("ok")
            os.remove(probe)
        except OSError as exc:
            reasons.append(f"data_dir 不可写：{exc}")
        if self.scripts_dir != dnd5e.SCRIPTS and os.path.isdir(self.scripts_dir):
            dnd5e.SCRIPTS = self.scripts_dir      # 启动包指定的符号脚本目录（替代引擎自行探测）
        missing = [k for k, fname in config.REQUIRED_SCRIPTS.items()
                   if not os.path.isfile(os.path.join(self.scripts_dir, fname))]
        if missing:
            reasons.append("符号脚本缺失：" + ", ".join(missing))
        self.ready_reason = "；".join(reasons) if reasons else None

    @property
    def ready(self):
        return self.ready_reason is None and not self.shutting_down

    def scripts_status(self):
        return {k: os.path.isfile(os.path.join(self.scripts_dir, fname)) for k, fname in config.REQUIRED_SCRIPTS.items()}

    # ── 握手（契约 5 §4）──
    def health(self):
        with self.lock:
            current = None
            if self.session is not None:
                s = self.session
                current = {"game_id": s.game_id, "branch_id": s.branch_id, "revision": s.revision, "last_seq": s.last_seq()}
                if s.storage_pending is not None:
                    current["save_pending"] = True
            memory = self._memory_health()
            return {"ok": True, "ready": self.ready,
                    "reason": ("shutting_down" if self.shutting_down else self.ready_reason),
                    "engine_version": config.ENGINE_VERSION,
                    "api_contract": config.API_CONTRACT, "event_contract": config.EVENT_CONTRACT,
                    "narrator_contract": config.NARRATOR_CONTRACT,
                    "state_schema": dnd_hub.STATE_SCHEMA, "pack_schema": 4,
                    "scripts": self.scripts_status(),
                    "narrator": (self.narrator.describe() if self.narrator is not None
                                 else {"adapter": None, "model": None}),          # 设置页显示用（棒 5a）
                    "memory": memory,
                    "current_game": current, "pid": self.pid}

    # ── T-058：记忆服务是可选插件（演示 / 测试可能放一个只有 M1 四个方法的占位对象）──
    @staticmethod
    def _memory_callable(mem, name):
        fn = getattr(mem, name, None) if mem is not None else None
        return fn if callable(fn) else None

    def _memory_health(self):
        """只有完整记忆服务（busy / auto_enabled / describe / embeddings.label）才填详情；M1 占位对象 → null。"""
        mem = self.memory
        if mem is None:
            return None
        if not all(self._memory_callable(mem, n) for n in ("busy", "auto_enabled", "describe")):
            return None
        label = self._memory_callable(getattr(mem, "embeddings", None), "label")
        if label is None:
            return None
        # embedding 状态用 label(None)（不带局），避免在宿主锁里加载索引文件
        return {"busy": mem.busy(), "auto": mem.auto_enabled(), "extractor": mem.describe(),
                "embedding": label(None)}

    def party_dir(self):
        """队伍人物卡目录：启动包 / `POST /host/config` 的 `config.party_dir`，缺省仓库 `party/`（决策 §3.1）。"""
        return (self.host_config or {}).get("party_dir") or config.PARTY_DIR

    # ── 守门 ──
    def _require_ready(self):
        if self.shutting_down:
            raise HostError("SHUTTING_DOWN", 503, "宿主正在关闭")
        if not self.ready:
            raise HostError("NOT_READY", 503, self.ready_reason or "未就绪")

    def _require_game(self):
        self._require_ready()
        if self.session is None:
            raise HostError("NO_GAME_OPEN", 409, "没有打开的局（先 POST /game/open）")
        if self.session.storage_pending is not None:
            raise HostError("SAVE_PENDING", 503, "已有保存待本地恢复；先查询原请求，再重新打开本局恢复。",
                            request_id=self.session.storage_pending.get("request_id"), result_status="unknown",
                            recovery="game.open")
        return self.session

    @staticmethod
    def _require_request_id(body):
        rid = (body or {}).get("request_id")
        if not isinstance(rid, str) or not rid.strip():
            raise HostError("VALIDATION", 422, "缺 request_id")
        return rid.strip()

    # ── 局列表 / 新建（契约 1 §3.1；契约 5 §3.2）──
    def game_list(self):
        # Coordinate the complete read with commits, including all meta readers.
        with self.lock:
            return self._game_list_locked()

    def _game_list_locked(self):
        self._require_ready()
        out = []
        if os.path.isdir(self.games_root):
            for name in sorted(os.listdir(self.games_root)):
                gdir = GameDir(self.games_root, name)
                if not gdir.exists():
                    continue
                try:
                    meta = gdir.read_meta()
                except Exception as exc:
                    out.append({"game_id": name, "error": f"game.json 读取失败：{exc}"})
                    continue
                rec = {k: meta.get(k) for k in ("game_id", "module_id", "created_at", "updated_at", "branch_id",
                                                 "state_schema", "last_seq", "revision", "app_version")}
                if meta.get("play_mode"):
                    rec["play_mode"] = meta["play_mode"]
                rec["read_only"] = int(meta.get("state_schema") or 0) > dnd_hub.STATE_SCHEMA
                rec["open"] = bool(self.session and self.session.game_id == name)
                rec["locked"] = os.path.exists(gdir.lock_path) and not rec["open"]
                out.append(rec)
        return {"ok": True, "games": out, "modules": self.module_list()["modules"]}

    def module_list(self):
        return {"ok": True, "modules": self._installed_modules()}

    def _installed_modules(self):
        if os.path.normcase(os.path.abspath(self.packs_builtin_dir)) == os.path.normcase(os.path.join(dnd_hub.HERE, "packs")):
            return [self._with_play_mode(row) for row in dnd_hub.list_modules()]
        if not os.path.isdir(self.packs_builtin_dir):
            return []
        modules = []
        for entry in sorted(os.scandir(self.packs_builtin_dir), key=lambda row: row.name):
            path = os.path.join(entry.path, "manifest.json")
            if entry.name.startswith(".") or entry.name == "__pycache__" or not entry.is_dir() or not os.path.isfile(path):
                continue
            try:
                with open(path, encoding="utf-8") as source:
                    manifest = json.load(source)
                if not isinstance(manifest, dict):
                    raise ValueError("manifest.json 顶层需要对象")
            except (OSError, ValueError) as exc:
                modules.append({"id": entry.name, "pack_dir": entry.path, "valid": False, "errors": [str(exc)]})
                continue
            worldbook = manifest.get("worldbook")
            errors = []
            if manifest.get("id") != entry.name or manifest.get("schema_version") != 4:
                errors.append("模组 id 或 schema_version 无效")
            modules.append({**manifest, "id": entry.name, "pack_dir": entry.path, "valid": not errors, "errors": errors,
                            "worldbook_file": worldbook.get("file", "") if isinstance(worldbook, dict) else ""})
        return modules

    @staticmethod
    def _with_play_mode(module):
        """dnd_hub 的模组列表只带固定字段；声明了 play_mode 的模组把它带出来，其他模组原样返回。"""
        try:
            with open(os.path.join(module.get("pack_dir") or "", "manifest.json"), encoding="utf-8") as source:
                mode = json.load(source).get("play_mode")
        except (OSError, ValueError, AttributeError):
            return module
        return {**module, "play_mode": mode} if isinstance(mode, str) and mode else module

    def _validate_module(self, module_id):
        mods = self._installed_modules()
        mod = next((m for m in mods if m["id"] == module_id), None)
        if not mod:
            raise HostError("MODULE_INVALID", 422, f"未知模组 id：{module_id}",
                            available=sorted(m["id"] for m in mods if m.get("valid")))
        if not mod.get("valid"):
            raise HostError("MODULE_INVALID", 422, "模组清单校验未过", errors=mod.get("errors"))
        import contextlib, io
        import validate_pack
        with contextlib.redirect_stdout(io.StringIO()):
            ok, errors, warnings = validate_pack.validate(mod["pack_dir"])
        if not ok:
            raise HostError("MODULE_INVALID", 422, "模组校验未过", errors=errors)
        return mod, list(warnings or [])

    def _resolve_party_spec(self, body, module_id, request_id):
        """Resolve/validate a new-game party before any file-system change."""
        from . import party_contract, character_sources
        try:
            spec = party_contract.legacy_spec((body or {}).get("party_spec"))
            if spec is None:
                return None, (body or {}).get("party_spec")
            preview = party_contract.preview(
                spec, lambda source: character_sources.instance_for_source(self, source),
                module_id=module_id)
        except party_contract.PartyContractError as exc:
            raise HostError(exc.code, 422, exc.detail, request_id=request_id,
                            fields=exc.fields) from exc
        if not preview.get("ok"):
            raise HostError(preview.get("code") or "PARTY_SPEC_INVALID", 422,
                            preview.get("error") or "队伍选择无效", request_id=request_id,
                            fields=preview.get("fields") or [preview.get("error")])
        party = preview["party"]
        unsupported = sorted({member["control"]["mode"] for member in party["members"]
                              if member["control"]["mode"] not in ("human", "autonomous")})
        if unsupported:
            raise HostError("PARTY_CONTROL_UNSUPPORTED", 422,
                            "当前版本只支持 human/autonomous 控制；%s 尚未实现，不会被静默当作 autonomous。"
                            % "、".join(unsupported),
                            request_id=request_id,
                            fields=["control.mode=%s" % mode for mode in unsupported])
        if not party["support"]["supported"]:
            raise HostError("PARTY_MODULE_SHAPE", 422,
                            party["support"]["reason"] or "当前模组不支持这个队伍人数。",
                            request_id=request_id)
        return party, spec

    def _instantiate_party(self, state, party, module_id):
        """Build complete legacy units and the per-game source record."""
        from . import party_control
        from .character_sources import instance_for_source
        party_control.clear_party(state)
        members = party["members"]
        seats = party["seats"]
        # Human seats get the first stable entity ids; party dict order stays
        # seat order so authored seat mapping never depends on display names.
        human_first = [index for index, member in enumerate(members)
                       if member["control"]["mode"] == "human"]
        human_first += [index for index in range(len(members)) if index not in human_first]
        ids = {}
        for index in human_first:
            ids[index] = dnd_hub.allocate_entity_id(state)
        units, source_members, order = {}, {}, []
        xp = {}
        for index, member in enumerate(members):
            instance = member["instance"]
            mode = member["control"]["mode"]
            controller = party_control.CONTROL_TO_ENGINE.get(mode)
            if controller is None:
                raise HostError("PARTY_CONTROL_UNSUPPORTED", 422,
                                "控制方式 %s 尚未实现，不能静默当作 autonomous。" % mode,
                                fields=["control.mode=%s" % mode])
            unit = character_instance.instance_to_unit(
                instance, entity_id=ids[index], controller=controller,
                auto=mode != "human")
            name = instance["identity"]["name"]
            level = sum(int(row.get("level") or 0) for row in (instance.get("build") or {}).get("classes") or [])
            level = max(1, level)
            units[name] = unit
            order.append(name)
            xp[name] = dnd_hub.level_xp(level) or 0
            seat = next((row for row in seats if row["instance_id"] == instance["instance_id"]), {})
            source_members[unit["entity_id"]] = {
                "instance_id": instance["instance_id"],
                "character_id": instance.get("character_id"),
                "name": name,
                "level": level,
                "source": copy.deepcopy(instance.get("source") or {}),
                "control": copy.deepcopy(member["control"]),
                "seat": seat.get("seat_id"),
                "scenario_role": seat.get("scenario_role"),
                "combat_card": copy.deepcopy(unit.get("combat_card")),
                "persona": copy.deepcopy(instance.get("persona") or {}),
                "tags": list(instance.get("tags") or []),
            }
        state["party"] = units
        state["party_source"] = {
            "schema": "dnd.party-source/1",
            "party_id": party.get("party_id"),
            "module_id": module_id,
            "order": order,
            "seats": copy.deepcopy(party.get("seats") or []),
            "scenario": copy.deepcopy(party.get("scenario") or {}),
            "members": source_members,
            "support": copy.deepcopy(party.get("support") or {}),
            "provenance": copy.deepcopy(party.get("provenance") or {}),
        }
        state.setdefault("inventory", {})["xp"] = xp
        return state

    def game_create(self, body):
        with self.lock:
            self._require_ready()
            request_id = self._require_request_id(body)
            module_id = (body.get("module_id") or "").strip()
            if not module_id:
                raise HostError("VALIDATION", 422, "缺 module_id", request_id=request_id)
            game_id = body.get("game_id") or f"g-{module_id}-{time.strftime('%Y%m%d-%H%M%S')}"
            if not valid_game_id(game_id):
                raise HostError("VALIDATION", 422, f"game_id 不合法：{game_id!r}", request_id=request_id)
            gdir = GameDir(self.games_root, game_id)
            if gdir.exists():
                raise HostError("GAME_EXISTS", 409, f"局已存在：{game_id}", request_id=request_id)
            party, raw_party_spec = self._resolve_party_spec(body, module_id, request_id)
            if party is not None and (body.get("author_fixture_id") is not None
                                      or body.get("clock_declaration_id") is not None):
                raise HostError("PARTY_AUTHOR_CONFLICT", 422,
                                "自定义队伍不能与作者初始样本或开局时钟声明同时创建。",
                                request_id=request_id,
                                fields=["party_spec", "author_fixture_id", "clock_declaration_id"])
            mod, warnings = self._validate_module(module_id)
            play_mode = mod.get("play_mode")
            if play_mode is not None:
                raise HostError("MODULE_INVALID", 422, f"未知玩法：{play_mode}", request_id=request_id)
            state = json.loads(json.dumps(dnd_hub.DEFAULTS))
            start = mod.get("start") if isinstance(mod.get("start"), dict) else {}
            start_loc = (start.get("location") or "").strip() if isinstance(start.get("location"), str) else ""
            mod_name = mod.get("name_zh") or mod.get("name") or module_id
            state["campaign"].update(
                module_id=module_id,
                name=mod_name,
                world=mod.get("worldview_value") or mod.get("world") or "",
                map=os.path.join(mod["pack_dir"], "map.json"),
                location="",
                visited=[],
                act=start.get("act") or "",
                objective=start.get("objective") or "",
            )
            if start_loc:
                try:
                    dnd_hub.move(state, start_loc)
                except KeyError as exc:
                    raise HostError("MODULE_INVALID", 422, f"模组起始地点不存在：{start_loc}",
                                    request_id=request_id) from exc
            if party is not None:
                self._instantiate_party(state, party, module_id)
            from . import author_initial
            selected_author = author_initial.prepare(self, state, body)
            if party is not None:
                try:
                    dry = json.loads(json.dumps(state))
                    dnd_hub.normalize(dry)
                    dnd_hub.assert_ai_mutable(dry)
                except ValueError as exc:
                    raise HostError("PARTY_STATE_INVALID", 422, str(exc),
                                    request_id=request_id) from exc
            committed = False
            try:
                gdir.ensure_layout()
                now = time.strftime("%Y-%m-%dT%H:%M:%S")
                meta = {"game_id": game_id, "module_id": module_id, "created_at": now, "updated_at": now,
                        "branch_id": "main", "branches": {"main": {"parent": None, "fork_seq": None, "created_at": now}},
                        "state_schema": dnd_hub.STATE_SCHEMA, "last_seq": 0, "revision": 0,
                        "app_version": config.ENGINE_VERSION, "party_spec": raw_party_spec,
                        "scene": None, "counters": {}, "module_warnings": warnings}
                if play_mode is not None:
                    meta["play_mode"] = play_mode
                state.setdefault("meta", {})["host_revision"] = 0
                # 用一次临时会话走同一条写管线：起始地点进场 = 这一局的第一条事件
                log = ev.EventLog(gdir.events_path)
                log.open()
                lock = GameLock(gdir.lock_path, self.token_fp, log=self.log)
                lock.acquire()
                session = Session(gdir, meta, state, log, lock)
                try:
                    self.prompt_toolbox.initialize_game(session, request_id)
                    loc = (state.get("campaign") or {}).get("location") or ""
                    drafts = []
                    scene_id = session.next_id("hs") if loc else None
                    if loc:
                        meta["scene"] = {"scene_id": scene_id, "location_id": loc}
                        drafts.append(ev.draft("scene.entered", {"scene_id": scene_id, "location_id": loc, "spot_id": None,
                                                                 "cause": "game_create"}))
                    if selected_author is not None:
                        drafts += author_initial.start(self, session, body, selected_author)
                    envs = self._commit(session, drafts, request_id=request_id, state_changed=True, scene_id=scene_id)
                    if envs and envs[0].get("type") == "scene.entered":
                        self._auto_begin_forced(session, envs[0], request_id=request_id)     # 副路（缺省关）
                    committed = True
                finally:
                    log.close()
                    lock.release()
            finally:
                if not committed:
                    gdir.remove_tree()
            self.log.info("game.create %s module=%s request_id=%s party=%s", game_id, module_id, request_id,
                          bool(party))
            return {"ok": True, "game_id": game_id, "state_path": gdir.state_path, "revision": session.revision,
                    "module": {"id": mod.get("id") or module_id, "name": mod_name}, "warnings": warnings}

    def game_create_options(self, module_id):
        with self.lock:
            self._require_ready()
            from .author_initial import options
            return options(self, module_id)

    # ── 角色库 / 合同（D1：模板级，不碰游戏 state）──
    def character_assistant_models(self):
        with self.lock:
            self._require_ready()
            cfg = copy.deepcopy(self.host_config)
        from . import character_assistant
        return character_assistant.assistant_models(cfg)

    def character_assistant_chat(self, body):
        with self.lock:
            self._require_ready()
            cfg = copy.deepcopy(self.host_config)
            secrets_lookup = getattr(self, "secret_lookup", None)
        from . import character_assistant
        return character_assistant.assistant_chat(cfg, body, secrets_lookup=secrets_lookup)

    def character_options(self):
        with self.lock:
            self._require_ready()
            from . import character_contract
            return character_contract.options()

    def character_preview(self, body):
        with self.lock:
            self._require_ready()
            from . import character_contract
            body = body or {}
            return character_contract.preview(
                body.get("spec"),
                persona=body.get("persona"),
                tags=body.get("tags"),
            )

    def character_create(self, body):
        request_id = self._require_request_id(body)
        with self.lock:
            self._require_ready()
            try:
                result = self.characters.create(body)
            except CharacterLibraryError as exc:
                raise HostError(exc.code, exc.status, exc.detail, request_id=request_id,
                                current_revision=exc.current_revision) from exc
            except CharacterContractError as exc:
                raise HostError(exc.code, 422, exc.detail, request_id=request_id,
                                fields=exc.fields) from exc
            return result

    def character_list(self):
        with self.lock:
            self._require_ready()
            return self.characters.list_templates()

    def character_get(self, character_id, revision=None):
        with self.lock:
            self._require_ready()
            from . import character_sources
            try:
                record = self.characters.get_record(character_id, revision)
            except CharacterLibraryError as exc:
                raise HostError(exc.code, exc.status, exc.detail, current_revision=exc.current_revision) from exc
            seed = character_sources.seed_defaults_for_record(record, party_dir=self.party_dir())
            out = {"ok": True, "character": record}
            if seed:
                out["seed_defaults"] = seed
            return out

    def character_existing(self, game_id=None):
        with self.lock:
            self._require_ready()
            from . import character_sources
            return character_sources.list_existing(self, game_id=game_id)

    def character_import(self, body):
        request_id = self._require_request_id(body)
        with self.lock:
            self._require_ready()
            from . import character_import, character_sources
            body = body or {}
            try:
                if isinstance(body.get("source"), dict):
                    source = {**body["source"],
                              "usage": body.get("usage") or body["source"].get("usage")}
                    instance = character_sources.existing_instance(self, source)
                    payload = character_import.export_instance(instance)
                elif isinstance(body.get("import"), dict):
                    payload = body["import"]
                elif body.get("schema") == "dnd.character-import/1":
                    payload = body
                else:
                    raise CharacterInstanceError("CHARACTER_IMPORT_INVALID",
                                                 "导入请求需要 import 或既有角色 source。")
                result = self.characters.create_import({
                    "request_id": request_id,
                    "import": payload,
                    "record_id": body.get("record_id"),
                })
            except CharacterLibraryError as exc:
                raise HostError(exc.code, exc.status, exc.detail, request_id=request_id,
                                current_revision=exc.current_revision) from exc
            except CharacterInstanceError as exc:
                raise HostError(exc.code, 422, exc.detail, request_id=request_id,
                                fields=exc.fields) from exc
            return result

    def character_export(self, body):
        with self.lock:
            self._require_ready()
            from . import character_import, character_sources
            body = body or {}
            try:
                source = body.get("source")
                if not isinstance(source, dict):
                    if body.get("record_id"):
                        source = {"kind": "imported_record", "record_id": body["record_id"],
                                  "revision": body.get("revision")}
                    elif body.get("character_id"):
                        source = {"kind": "custom_template", "character_id": body["character_id"],
                                  "revision": body.get("revision")}
                    else:
                        raise CharacterInstanceError("CHARACTER_SOURCE_INVALID",
                                                     "导出需要 source 或 character_id/record_id。")
                instance = character_sources.instance_for_source(self, source)
                return {"ok": True, "schema": "dnd.character-export/1",
                        "import": character_import.export_instance(instance)}
            except CharacterLibraryError as exc:
                raise HostError(exc.code, exc.status, exc.detail,
                                current_revision=exc.current_revision) from exc
            except CharacterInstanceError as exc:
                raise HostError(exc.code, 422, exc.detail, fields=exc.fields) from exc

    def character_update(self, body):
        request_id = self._require_request_id(body)
        with self.lock:
            self._require_ready()
            try:
                return self.characters.update_record(body)
            except CharacterLibraryError as exc:
                raise HostError(exc.code, exc.status, exc.detail, request_id=request_id,
                                current_revision=exc.current_revision) from exc

    def character_copy(self, body):
        request_id = self._require_request_id(body)
        with self.lock:
            self._require_ready()
            try:
                return self.characters.copy_record(body)
            except CharacterLibraryError as exc:
                raise HostError(exc.code, exc.status, exc.detail, request_id=request_id,
                                current_revision=exc.current_revision) from exc

    def character_delete(self, body):
        request_id = self._require_request_id(body)
        with self.lock:
            self._require_ready()
            try:
                return self.characters.delete_record(body)
            except CharacterLibraryError as exc:
                raise HostError(exc.code, exc.status, exc.detail, request_id=request_id,
                                current_revision=exc.current_revision) from exc

    def party_preview(self, body):
        with self.lock:
            self._require_ready()
            from . import character_sources, party_contract
            body = body or {}
            spec = body.get("party_spec") if isinstance(body.get("party_spec"), dict) else body
            try:
                return party_contract.preview(
                    spec, lambda source: character_sources.instance_for_source(self, source),
                    module_id=body.get("module_id") or spec.get("module_id"),
                    local_controller_id=body.get("controller_id") or "local-owner")
            except (CharacterLibraryError, CharacterInstanceError) as exc:
                return {"ok": False, "code": getattr(exc, "code", "CHARACTER_SOURCE_INVALID"),
                        "error": getattr(exc, "detail", str(exc)),
                        "fields": getattr(exc, "fields", [getattr(exc, "detail", str(exc))])}

    def character_levelup_preview(self, body):
        with self.lock:
            self._require_ready()
            from . import character_contract
            body = body or {}
            try:
                template = self.characters.get_template(body.get("character_id"))
            except CharacterLibraryError as exc:
                raise HostError(exc.code, exc.status, exc.detail, current_revision=exc.current_revision) from exc
            return character_contract.levelup_preview(template, body.get("target_level"), body.get("choices") or {})

    def character_levelup(self, body):
        request_id = self._require_request_id(body)
        with self.lock:
            self._require_ready()
            try:
                return self.characters.levelup(body)
            except CharacterLibraryError as exc:
                raise HostError(exc.code, exc.status, exc.detail, request_id=request_id,
                                current_revision=exc.current_revision) from exc
            except CharacterContractError as exc:
                raise HostError(exc.code, 422, exc.detail, request_id=request_id,
                                fields=exc.fields) from exc

    # ── 打开 / 关闭 ──
    def game_open(self, body):
        with self.lock:
            self._require_ready()
            game_id = (body or {}).get("game_id")
            if not valid_game_id(game_id):
                raise HostError("VALIDATION", 422, "缺 game_id 或不合法")
            if self.session is not None:
                if self.session.game_id == game_id:
                    self._recover_model_work(self.session, recover_game=True)
                    self.runtime_requests.sync_committed(self.session)
                    if (self.session.state.get("campaign") or {}).get("module_id") == "stormwreck":
                        self.play.consume_battle_result(self.session)
                    return self._open_result(self.session, reopened=False)
                raise HostError("GAME_ALREADY_OPEN", 409, f"已打开另一局 {self.session.game_id}，先 /game/close",
                                open_game_id=self.session.game_id)
            session = self._open_session(game_id)
            self.session = session
            try:
                if self.voice is not None:
                    self.voice.cancel_all("SOURCE_STALE")
                self._recover_model_work(session)
                self.runtime_requests.sync_committed(session)
                if (session.state.get("campaign") or {}).get("module_id") == "stormwreck":
                    self.play.consume_battle_result(session)
                if self.memory is not None:
                    on_open = self._memory_callable(self.memory, "on_open")
                    if on_open is not None:
                        try:
                            on_open(self, session)
                        except Exception:
                            self.log.error("memory on_open 失败\n%s", traceback.format_exc())
                self._push_status()
                return self._open_result(session, reopened=True)
            except Exception:
                self._close_session()
                raise

    def _recover_model_work(self, s, *, recover_game=False):
        previous = self.model_recovering
        self.model_recovering = True
        try:
            if recover_game and s.storage_pending is not None:
                self._recover_pending(s, reload=True)
                self.runtime_requests.sync_committed(s)
            self._recover_model_audits(s)
            self.world_actions.recover(s)
            if self.director is not None:
                self.director.recover_interrupted(s)
            if self.director_v2 is not None:
                self.director_v2.recover_interrupted(s)
            if self.narrator is not None:
                self.narrator.recover_interrupted(s)
                if s.state.get("combat_runtime"):
                    self.runtime_intents.recover(s)
                    self.narrator.recover_runtime(s)
        finally:
            self.model_recovering = previous

    def _open_result(self, session, reopened):
        state = engine_ops.state_slice(session.state, engine_ops.SLICE_SCOPES, revision=session.revision, scene=session.scene)
        if (session.state.get('campaign') or {}).get('module_id') == 'stormwreck' and self.play is not None:
            state['clock'] = self.play.clock(session)
        result = {"ok": True, "game_id": session.game_id, "branch_id": session.branch_id, "session_id": session.session_id,
                  "revision": session.revision, "last_seq": session.last_seq(), "reopened": reopened,
                  "healed": session.healed, "scene": session.scene or None,
                  "state_slice": state}
        if session.meta.get("play_mode"):
            result["play_mode"] = session.meta["play_mode"]
        return result

    def _open_session(self, game_id, reconcile=True):
        gdir = GameDir(self.games_root, game_id)
        if not gdir.exists():
            raise HostError("GAME_NOT_FOUND", 404, f"没有这一局：{game_id}")
        meta = gdir.read_meta()
        if int(meta.get("state_schema") or 0) > dnd_hub.STATE_SCHEMA:
            raise HostError("SCHEMA_AHEAD", 409, "这一局由更新的版本保存，只能回看",
                            game_state_schema=meta.get("state_schema"), engine_state_schema=dnd_hub.STATE_SCHEMA)
        lock = GameLock(gdir.lock_path, self.token_fp, log=self.log)
        try:
            lock.acquire()
        except GameLocked as exc:
            raise HostError("GAME_LOCKED", 409, "这一局被另一个进程持有", lock=exc.info)
        log = None
        try:
            gdir.ensure_layout()
            try:
                state = dnd_hub.load_from(gdir.state_path)
            except Exception as exc:
                raise HostError("NEEDS_RECOVERY", 409, f"引擎状态文件读不出：{exc}", snapshots=gdir.list_snapshots())
            log = ev.EventLog(gdir.events_path)
            try:
                log.open()
            except ev.LogCorrupt as exc:
                raise HostError("NEEDS_RECOVERY", 409, str(exc), snapshots=gdir.list_snapshots())
            session = Session(gdir, meta, state, log, lock)
            if reconcile:
                self._reconcile(session)
                inheritance = (session.meta.get('branches', {}).get(session.branch_id) or {}).get('prompt_config_inheritance')
                if isinstance(inheritance, dict):
                    self.prompt_toolbox.inherit_branch(session, inheritance.get('binding'), inheritance['request_id'])
            return session
        except Exception:
            if log is not None:
                log.close()
            lock.release()
            raise

    def _reconcile(self, session):
        """契约 5 §5.5 对账表。"""
        if session.gdir.read_pending() is not None:
            self._recover_pending(session)
        meta_state = session.state.get("meta") or {}
        engine_rev = session.revision
        log_rev = session.log_revision()
        diff = engine_rev - log_rev
        if diff == 0:
            self._repair_stale_meta(session)
        else:
            last_commit = meta_state.get("last_commit") or {}
            lc_events = last_commit.get("events") or []
            expected_first_seq = session.last_seq() + 1
            if (diff == 1 and int(last_commit.get("revision") or -1) == engine_rev and lc_events
                    and int(lc_events[0].get("seq") or -1) == expected_first_seq
                    and all(e.get("branch_id") == session.branch_id for e in lc_events)):
                session.log.append([dict(e) for e in lc_events])
                session.healed = True
                self._write_meta(session)
                self.log.warning("healed_from_last_commit game=%s revision=%d seq=%s..%s request_id=%s",
                                 session.game_id, engine_rev, lc_events[0].get("seq"), lc_events[-1].get("seq"),
                                 last_commit.get("request_id"))
            else:
                raise HostError("NEEDS_RECOVERY", 409,
                                f"引擎修订号 {engine_rev} 与日志末条 {log_rev} 对不上（差 {diff}），停在需要恢复",
                                engine_revision=engine_rev, log_revision=log_rev,
                                last_commit_revision=last_commit.get("revision"),
                                snapshots=session.gdir.list_snapshots())
        if session.log.truncated_bytes:
            # Resolve the fixed transaction first, so a diagnostic cannot steal
            # the missing suffix's seq or falsely make its revision look current.
            truncated = session.log.truncated_bytes
            session.log.truncated_bytes = 0
            self.log.warning("events.jsonl 末行不完整，已截断 %d 字节（%s）", truncated, session.game_id)
            self._append_only(session, [ev.draft("beat.failed", {"call_id": None, "error_kind": "log_truncated",
                                                               "detail": f"truncated {truncated} bytes",
                                                               "ui_state": "error", "derived_by": "host"},
                                                 source="narrator")], engine_revision=session.revision)

    def game_close(self, body=None):
        with self.lock:
            self.closing = True
        try:
            if self.voice is not None:
                self.voice.cancel_all()
            if self.director is not None:
                self.director.cancel_all(wait_s=config.SHUTDOWN_WRITE_WAIT_S)
            if self.director_v2 is not None:
                self.director_v2.cancel_all(wait_s=config.SHUTDOWN_WRITE_WAIT_S)
            if getattr(self, "director_agent", None) is not None:
                self.director_agent.shutdown(wait_s=config.SHUTDOWN_WRITE_WAIT_S)
            cancel_memory = self._memory_callable(self.memory, "cancel_all")
            if cancel_memory is not None:
                cancel_memory(wait_s=config.SHUTDOWN_WRITE_WAIT_S)            # T-058：锁外等：工作线程要拿锁提交
            if self.narrator is not None:
                self.narrator.cancel_all(wait_s=config.SHUTDOWN_WRITE_WAIT_S) # 锁外等：工作线程要拿锁写录制
            with self.lock:
                if self.session is None:
                    return {"ok": True, "closed": None}
                s = self.session
                label = (body or {}).get("label") or "close"
                snap = self._snapshot(s, label=label)
                self._close_session()
                self._push_status()
                self.log.info("game.close %s snapshot=%s", s.game_id, snap["snapshot_id"])
                return {"ok": True, "closed": s.game_id, "snapshot_id": snap["snapshot_id"], "last_seq": snap["seq"]}
        finally:
            with self.lock:
                self.closing = False

    def _close_session(self):
        if getattr(self, "director_agent", None) is not None:
            self.director_agent.shutdown(wait_s=0)
        s = self.session
        self.session = None
        try:
            s.log.close()
        finally:
            s.lock.release()

    # ── 快照 / 回滚（契约 2 §5.2、§6.3）──
    def game_snapshot(self, body):
        with self.lock:
            s = self._require_game()
            request_id = self._require_request_id(body)
            label = (body.get("label") or "manual").strip() or "manual"
            snap = self._snapshot(s, label=label)
            return {"ok": True, "snapshot_id": snap["snapshot_id"], "revision": snap["engine_revision"],
                    "seq": snap["seq"], "label": label, "request_id": request_id}

    def _snapshot(self, s, label, *, recovering=False):
        if s.storage_pending is not None and not recovering:
            raise HostError("SAVE_PENDING", 503, "先恢复原提交，再创建快照。",
                            request_id=s.storage_pending.get("request_id"), recovery="game.open")
        seq = s.last_seq()
        snapshot_state = copy.deepcopy(s.state)
        applied = self.prompt_toolbox.get_applied_config(s)
        binding = copy.deepcopy(applied['binding']) if applied else None
        if label == 'beat':
            recorded = next((event for event in reversed(s.view())
                             if event.get('type') == 'model.call_recorded'
                             and (event.get('payload') or {}).get('purpose') == 'beat'), None)
            if recorded is not None:
                packet = (recorded.get('payload') or {}).get('input_packet') or {}
                binding = copy.deepcopy((packet.get('applied_prompt_config') or {}).get('binding'))
        snapshot_state.setdefault('meta', {})['prompt_config_binding'] = binding
        rec = s.gdir.write_snapshot(branch_id=s.branch_id, seq=seq, engine_revision=s.revision, label=label,
                                    state=snapshot_state)
        referenced = {b.get("snapshot_id") for b in (s.meta.get("branches") or {}).values() if b.get("snapshot_id")}
        s.gdir.prune_snapshots(referenced_ids=referenced)
        return rec

    def game_restore(self, body):
        with self.lock:
            self._require_ready()
            request_id = self._require_request_id(body)
            snapshot_id = body.get("snapshot_id")
            new_branch = body.get("new_branch_id")
            game_id = body.get("game_id") or (self.session.game_id if self.session else None)
            if not valid_game_id(game_id):
                raise HostError("VALIDATION", 422, "缺 game_id", request_id=request_id)
            if not valid_branch_id(new_branch):
                raise HostError("VALIDATION", 422, "new_branch_id 缺失或不合法", request_id=request_id)
            if self.session is not None and self.session.game_id != game_id:
                raise HostError("GAME_ALREADY_OPEN", 409, "已打开另一局", request_id=request_id)
            opened_here = False
            if self.session is None:
                self.session = self._open_session(game_id, reconcile=False)   # 恢复路径：跳过对账
                opened_here = True
            s = self.session
            try:
                if new_branch in (s.meta.get("branches") or {}):
                    raise HostError("VALIDATION", 422, f"分支已存在：{new_branch}", request_id=request_id)
                snap = s.gdir.read_snapshot(snapshot_id)
                if snap is None:
                    raise HostError("SNAPSHOT_MISSING", 404, f"没有这个快照：{snapshot_id}", request_id=request_id,
                                    snapshots=s.gdir.list_snapshots())
                if not opened_here:
                    self._snapshot(s, label="pre_restore")      # 给回退留路
                state = copy.deepcopy(snap["state"])
                inherited_prompt_binding = copy.deepcopy((state.get('meta') or {}).get('prompt_config_binding'))
                # A named historical beat uses its recorded request binding.
                # Manual/current snapshots retain their explicit config cursor,
                # even when several applications share the same game sequence.
                if snap.get('label') == 'beat':
                    historical_calls = [event for event in s.view(snap['branch_id'])
                                        if int(event.get('seq') or 0) <= int(snap['seq'])
                                        and event.get('type') == 'model.call_recorded'
                                        and (event.get('payload') or {}).get('purpose') == 'beat']
                    if historical_calls:
                        original = (historical_calls[-1].get('payload') or {}).get('input_packet') or {}
                        inherited_prompt_binding = copy.deepcopy((original.get('applied_prompt_config') or {}).get('binding'))
                state.setdefault('meta', {}).pop('prompt_config_binding', None)
                state.setdefault("meta", {})["host_revision"] = int(snap["engine_revision"])
                state["meta"]["last_commit"] = None
                from_branch = s.branch_id
                s.meta["branches"][new_branch] = {"parent": snap["branch_id"], "fork_seq": int(snap["seq"]),
                                                  "created_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                                                  "snapshot_id": snap["snapshot_id"],
                                                  'prompt_config_inheritance': {'binding': copy.deepcopy(inherited_prompt_binding),
                                                                                'request_id': request_id}}
                s.meta["branch_id"] = new_branch
                s.state = state
                dnd_hub.save_to(s.state, s.gdir.state_path)
                s.request_cache.clear()
                self._commit(s, [ev.draft("branch.forked", {"from_branch": from_branch, "at_seq": int(snap["seq"]),
                                                            "snapshot_id": snap["snapshot_id"], "new_branch": new_branch,
                                                            "restored_revision": int(snap["engine_revision"])},
                                          source="author")],
                             request_id=request_id, state_changed=False)
                self.prompt_toolbox.inherit_branch(s, inherited_prompt_binding, request_id)
                if self.narrator is not None:
                    self.narrator.recover_runtime(s)
                self._push_status()
                self.log.info("game.restore %s snapshot=%s new_branch=%s", game_id, snapshot_id, new_branch)
                return {"ok": True, "game_id": game_id, "branch_id": new_branch, "revision": s.revision,
                        "last_seq": s.last_seq(), "from_branch": from_branch, "snapshot_id": snap["snapshot_id"]}
            except Exception:
                if opened_here:
                    self._close_session()
                raise

    # ── 写操作管线（契约 5 §5.5）──
    def _assign(self, s, drafts, request_id, engine_revision, scene_id=None, beat_id=None):
        seq = s.last_seq()
        out = []
        for d in drafts:
            seq += 1
            out.append(ev.envelope(d, game_id=s.game_id, branch_id=s.branch_id, seq=seq,
                                   beat_id=beat_id if beat_id is not None else s.meta.get("current_beat"),
                                   scene_id=scene_id if scene_id is not None else (s.scene or {}).get("scene_id"),
                                   request_id=request_id, engine_revision=engine_revision))
        return out

    def _write_meta(self, s):
        s.meta["last_seq"] = s.last_seq()
        s.meta["revision"] = s.revision
        s.meta["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
        s.gdir.write_meta(s.meta)

    def _append_only(self, s, drafts, engine_revision, request_id=None):
        # Truncation diagnostics do not change engine state, but their derived
        # writes need the same recovery boundary as ordinary commits.
        if engine_revision != s.revision:
            raise HostError("NEEDS_RECOVERY", 409, "先完成引擎对账，再追加诊断。")
        return self._commit(s, drafts, request_id=request_id, state_changed=False, snapshot=False)

    def _commit(self, s, drafts, *, request_id, state_changed, scene_id=None, beat_id=None, snapshot=True):
        """顺序：1 算结果（调用方已做）→ 2 状态原子写（含 last_commit）→ 3 事件追加 fsync → 4 派生 + 推流。
        `snapshot=False`：这一批不按事件类型自动落快照，由调用方稍后自己打（叙述拍有通过的遭遇提议时，拍快照落在开战之后）。"""
        if s.storage_pending is not None:
            raise HostError("SAVE_PENDING", 503, "已有保存待恢复；本次业务未再次执行。", request_id=request_id,
                            recovery_request_id=s.storage_pending.get("request_id"), result_status="unknown")
        before_rev = s.revision
        new_rev = before_rev + 1 if state_changed else before_rev
        envs = self._assign(s, drafts, request_id, new_rev, scene_id=scene_id, beat_id=beat_id)
        labels = [config.SNAPSHOT_LABEL_BY_TYPE[e["type"]] for e in envs if e["type"] in config.SNAPSHOT_TRIGGER_TYPES]
        frozen_meta = copy.deepcopy(s.meta)
        frozen_meta.update(last_seq=envs[-1]["seq"] if envs else s.last_seq(), revision=new_rev,
                           updated_at=time.strftime("%Y-%m-%dT%H:%M:%S"))
        pending = {"v": 1, "game_id": s.game_id, "branch_id": s.branch_id, "request_id": request_id,
                   "before_revision": before_rev, "revision": new_rev, "state_changed": bool(state_changed),
                   "events": copy.deepcopy(envs), "meta": frozen_meta,
                   "snapshot_label": labels[-1] if labels and snapshot else None}
        if state_changed:
            meta_state = s.state.setdefault("meta", {})
            meta_state["host_revision"] = new_rev
            meta_state["last_commit"] = {"request_id": request_id, "revision": new_rev, "events": copy.deepcopy(envs)}
            # Freeze the already computed result as recovery material. If the
            # engine-file replacement itself fails, recovery writes this result
            # instead of running the engine (and its dice) a second time.
            pending["state"] = copy.deepcopy(s.state)
        pending["sha256"] = self._pending_digest(pending)
        try:
            s.gdir.write_pending(pending)
            if state_changed:
                dnd_hub.save_to(s.state, s.gdir.state_path)
            s.log.append(envs)
            s.meta = frozen_meta
            self._write_meta(s)
            if labels and snapshot:
                self._snapshot(s, label=labels[-1])
            s.gdir.clear_pending()
        except OSError as exc:
            s.storage_pending = {"request_id": request_id, "result_status": "unknown",
                                 "recovery": "game.open", "detail": str(exc)}
            self._push_frame({"frame": "engine.status", "status": "save_pending", "request_id": request_id})
            raise HostError("SAVE_PENDING", 503, "文件仍被占用，原请求结果待查；恢复只补本地文件，不重做业务。",
                            request_id=request_id, result_status="unknown", recovery="game.open") from exc
        # All authoritative files now committed. Notification failure belongs
        # to a separate derived-work status, never to a retry of this business.
        self._notify_committed(s, envs, request_id)
        return envs

    def _notification_rows(self, s):
        """Pure-read status; an unreadable sidecar does not negate a commit."""
        persistence = s.notification_persistence
        try:
            saved = s.gdir.read_notifications()
            if saved is None:
                rows = {}
            elif saved.get("v") == 1 and isinstance(saved.get("rows"), dict):
                rows = copy.deepcopy(saved["rows"])
            else:
                rows, persistence = {}, "unknown"
        except Exception:
            rows, persistence = {}, "unknown"
        rows.update(copy.deepcopy(s.notification_pending))
        return rows, persistence

    def _notification_failed(self, s, consumer, envs, request_id, exc):
        event_ids = [e["event_id"] for e in envs]
        key = consumer + ":" + (event_ids[-1] if event_ids else str(request_id))
        action = {"memory": {"method": "POST", "path": "/memory/extract"},
                  "voice": {"method": "GET", "path": "/speech/jobs/<existing_job_id>"},
                  "event_stream": {"method": "GET", "path": "/events"}}[consumer]
        row = {"consumer": consumer, "request_id": request_id, "event_ids": event_ids,
               "status": "pending_review", "consumer_started": True, "work_outcome": "unknown",
               "error_type": type(exc).__name__, "retry_automatically": False,
               "next_action": action, "ts": ev.now_iso()}
        s.notification_pending[key] = row
        try:
            rows, persistence = self._notification_rows(s)
            if persistence != "durable":
                raise OSError("prior notification status could not be confirmed")
            s.gdir.write_notifications(rows)
        except Exception:
            # A sidecar write cannot send the caller back across the primary
            # commit boundary either. The Session still exposes the warning.
            s.notification_persistence = "unknown"
            self.log.error("derived notification status not durable game=%s request=%s consumer=%s",
                           s.game_id, request_id, consumer)
        self.log.warning("derived notification pending game=%s request=%s consumer=%s error=%s",
                         s.game_id, request_id, consumer, type(exc).__name__)
        try:
            self._push_frame({"frame": "derived.status", "status": "pending_review", "consumer": consumer,
                              "request_id": request_id, "persistence": s.notification_persistence})
        except Exception:
            self.log.error("derived notification warning frame unavailable game=%s request=%s", s.game_id, request_id)

    def _notify_committed(self, s, envs, request_id):
        try:
            self._push_events(envs)
        except Exception as exc:
            self._notification_failed(s, "event_stream", envs, request_id, exc)
        for consumer in ("memory", "voice"):
            target = getattr(self, consumer, None)
            callback = getattr(target, "on_commit", None)
            if not callable(callback):
                continue
            try:
                if consumer == "memory":
                    callback(self, s, envs)
                else:
                    callback(s, envs)
            except Exception as exc:
                self._notification_failed(s, consumer, envs, request_id, exc)

    @staticmethod
    def _pending_digest(pending):
        material = {k: v for k, v in pending.items() if k != "sha256"}
        return hashlib.sha256(json.dumps(material, ensure_ascii=False, sort_keys=True,
                                         separators=(",", ":")).encode("utf-8")).hexdigest()

    def _recover_pending(self, s, reload=False):
        try:
            return self._recover_pending_files(s, reload=reload)
        except (ValueError, TypeError, KeyError) as exc:
            raise HostError("NEEDS_RECOVERY", 409, "保存恢复记录无法完整解析；保留原件。") from exc
        except OSError as exc:
            pending = s.gdir.read_pending() or {}
            s.storage_pending = {"request_id": pending.get("request_id"), "result_status": "unknown",
                                 "recovery": "game.open", "detail": str(exc)}
            raise HostError("SAVE_PENDING", 503, "本地保存仍被占用；保留原记录，释放后重新打开本局恢复。",
                            request_id=pending.get("request_id"), recovery="game.open", result_status="unknown") from exc

    def _recover_pending_files(self, s, reload=False):
        """Reconcile fixed envelopes against disk; never run an engine/model hook.

        The record is recovery intent, not independent game truth. Events must
        match by complete envelope/seq; a new engine state must prove the exact
        last_commit. Partial log prefixes can then receive only their suffix.
        """
        pending = s.gdir.read_pending()
        if reload:
            s.log.close()
            s.log.open()
            s.state = dnd_hub.load_from(s.gdir.state_path)
            s.meta = s.gdir.read_meta()
        if pending is None:
            s.storage_pending = None
            self._repair_stale_meta(s)
            return
        if (not isinstance(pending, dict) or pending.get("v") != 1 or pending.get("game_id") != s.game_id
                or not valid_branch_id(pending.get("branch_id"))
                or pending.get("sha256") != self._pending_digest(pending)
                or not isinstance(pending.get("events"), list)
                or (pending.get("meta") or {}).get("game_id") != s.game_id
                or (pending.get("meta") or {}).get("branch_id") != pending.get("branch_id")):
            raise HostError("NEEDS_RECOVERY", 409, "保存恢复记录校验失败，保留原件。")
        envs = pending["events"]
        branch = pending["branch_id"]
        expected_rev = pending["revision"]
        if any(e.get("game_id") != s.game_id or e.get("branch_id") != branch
               or e.get("engine_revision") != expected_rev for e in envs):
            raise HostError("NEEDS_RECOVERY", 409, "保存恢复事件身份不一致。")
        by_seq = {e["seq"]: e for e in s.log.events if e.get("branch_id") == branch}
        prefix = 0
        missing = False
        for index, event in enumerate(envs):
            if index and event["seq"] != envs[index - 1]["seq"] + 1:
                raise HostError("NEEDS_RECOVERY", 409, "保存恢复事件序号不连续。")
            actual = by_seq.get(event["seq"])
            if actual is None:
                missing = True
            elif missing or actual != event:
                raise HostError("NEEDS_RECOVERY", 409, "事件日志与保存恢复记录冲突，保留原件。")
            else:
                prefix += 1
        if envs and any(seq > envs[-1]["seq"] for seq in by_seq):
            raise HostError("NEEDS_RECOVERY", 409, "恢复记录之后已有其他事件，停止自动恢复。")
        if pending["state_changed"]:
            last = (s.state.get("meta") or {}).get("last_commit") or {}
            primary_saved = (s.revision == expected_rev and last.get("events") == envs
                             and last.get("request_id") == pending.get("request_id"))
            if not primary_saved:
                fixed_state = pending.get("state") or {}
                fixed_meta = fixed_state.get("meta") or {}
                fixed_last = fixed_meta.get("last_commit") or {}
                if (s.revision != pending["before_revision"] or prefix
                        or fixed_meta.get("host_revision") != expected_rev
                        or fixed_last.get("events") != envs
                        or fixed_last.get("request_id") != pending.get("request_id")):
                    raise HostError("NEEDS_RECOVERY", 409, "引擎状态与待恢复事件不一致。")
                dnd_hub.save_to(fixed_state, s.gdir.state_path)
                s.state = fixed_state
        elif s.revision != expected_rev:
            raise HostError("NEEDS_RECOVERY", 409, "非机械提交的修订号已变化。")
        s.meta = copy.deepcopy(pending["meta"])
        if prefix < len(envs):
            if envs[prefix]["seq"] != s.last_seq() + 1:
                raise HostError("NEEDS_RECOVERY", 409, "待恢复事件与当前日志末尾不相接。")
            s.log.append(copy.deepcopy(envs[prefix:]))
        self._write_meta(s)
        if pending.get("snapshot_label"):
            self._snapshot(s, label=pending["snapshot_label"], recovering=True)
        s.gdir.clear_pending()
        s.storage_pending = None
        s.healed = True

    def _repair_stale_meta(self, s):
        """Upgrade recovery for older saves with a complete log but stale meta."""
        if (int(s.meta.get("last_seq") or 0) == s.last_seq()
                and int(s.meta.get("revision") or 0) == s.revision):
            return
        counters = s.meta.setdefault("counters", {})
        def visit(value):
            if isinstance(value, dict):
                for part in value.values():
                    visit(part)
            elif isinstance(value, list):
                for part in value:
                    visit(part)
            elif isinstance(value, str):
                match = re.fullmatch(r"(hs|b|call|cp|tp|en|ck|cn)-(\d+)", value)
                if match:
                    key, number = match.groups()
                    counters[key] = max(int(counters.get(key) or 0), int(number))
        for event in s.view():
            visit(event)
            if event.get("beat_id"):
                s.meta["current_beat"] = event["beat_id"]
            if event.get("type") == "scene.entered":
                pl = event.get("payload") or {}
                s.meta["scene"] = {k: pl.get(k) for k in ("scene_id", "location_id")}
            elif event.get("type") == "scene.left":
                s.meta["scene"] = None
        self._write_meta(s)
        # This is a current recovery checkpoint, not a fabricated historical one.
        self._snapshot(s, label="recovery")
        s.healed = True

    def request_result(self, request_id):
        """Read-only reconciliation; unknown never means a safe automatic retry."""
        with self.lock:
            s = self.session
            if s is None:
                raise HostError("NO_GAME_OPEN", 409, "先打开原局，再查询请求。", request_id=request_id)
            if not isinstance(request_id, str) or not request_id.strip():
                raise HostError("VALIDATION", 422, "缺request_id")
            hits = [copy.deepcopy(e) for e in s.view() if e.get("request_id") == request_id]
            following = [copy.deepcopy(e) for e in s.view()
                         if str(e.get("request_id") or "").startswith(request_id + ":")]
            pending = s.gdir.read_pending()
            pending_id = (pending or {}).get("request_id")
            pending_here = pending_id == request_id or str(pending_id or "").startswith(request_id + ":")
            status = "committed_pending" if hits and pending_here else "committed" if hits else "unknown"
            calls = [e for e in hits + following if e.get("type") == "model.call_recorded"]
            current = self.narrator.current if self.narrator is not None else None
            runtime_binding = (current or {}).get("runtime_binding") or {}
            runtime_here = bool(current and current.get("session") is s
                                and runtime_binding.get("game_id") == s.game_id
                                and runtime_binding.get("branch_id") == s.branch_id
                                and request_id == "runtime-narrative:" + str(runtime_binding.get("generation_id") or ""))
            companion_here = bool(current and current.get('session') is s and current.get('branch_id') == s.branch_id
                and current.get('companion_binding') and (current.get('request_id') == request_id
                or request_id in current.get('source_request_ids', [])))
            running_here = companion_here or runtime_here or bool(current and any(e.get("beat_id") == current.get("beat_id") for e in hits))
            model_started = (any(not (e.get("payload") or {}).get("not_started") for e in calls)
                             if calls or not running_here else None)
            notification_rows, notification_persistence = self._notification_rows(s)
            notifications = [row for row in notification_rows.values()
                             if row.get("request_id") == request_id
                             or str(row.get("request_id") or "").startswith(request_id + ":")]
            attempts = self.model_attempt_status(s, request_id=request_id)
            # A communication's model choice is a following operation. Keep
            # the original request's paid outcome visible even if the process
            # stopped after claiming, before any audit event was appended.
            related = []
            for owner_row in (s.state.get('runtime_intents') or {}).get('combats', {}).values():
                for generation in owner_row.get('generations', {}).values():
                    if request_id in [r['request_id'] for r in generation.get('requests', [])]:
                        related.extend(self.model_attempt_status(s, owner='narrator', operation_key='companion:' + generation['generation_id']))
            known_operations = {row['operation_id'] for row in attempts}
            attempts.extend(row for row in related if row['operation_id'] not in known_operations)
            from .model_layer import delivery_of
            outcomes = [row["model_outcome"] for row in attempts]
            if not outcomes:
                outcomes = [delivery_of(e.get("payload") or {})["state"] for e in calls]
            model_outcome = ("outcome_unknown" if "outcome_unknown" in outcomes else outcomes[-1] if outcomes else None)
            if attempts and any(row["phase"] == "claimed" for row in attempts) and not calls:
                model_started = None
            return {"ok": True, "request_id": request_id, "game_id": s.game_id, "branch_id": s.branch_id,
                    "status": status, "events": hits, "following_events": following,
                    "model_started": model_started,
                    "model_outcome": model_outcome, "model_attempts": attempts, "model_running": running_here,
                    "model_status": ((calls[-1].get("payload") or {}).get("status") if calls
                                     else "running_or_unrecorded" if running_here else None),
                    "continuation": ("await_explicit_generation" if hits and not calls and not running_here
                                     and any(e.get("type") in ("player.action", "record.voided") for e in hits) else None),
                    "notification_pending": notifications,
                    "notification_persistence": notification_persistence,
                    "retry_automatically": False,
                    "recovery": "game.open" if s.storage_pending or pending_here or any(
                        row["audit_pending"] or row["cleanup_pending"] for row in attempts) else None}

    @staticmethod
    def _model_scope(s):
        return {"game_id": s.game_id, "branch_id": s.branch_id}

    @staticmethod
    def _model_attempt_error(exc):
        raise HostError(exc.code, exc.status, exc.detail, **exc.extra) from exc

    def model_attempt_reserve(self, s, *, owner, operation_key, input_identity, audit_base=None,
                              previous_claim=None, retry_reason=None):
        from .model_attempts import ModelAttemptError
        with self.lock:
            if (self.session is not s or self.closing or self.shutting_down or s.storage_pending is not None):
                raise HostError("MODEL_CONTEXT_CHANGED", 409, "原调用上下文已变化，本次没有重新调用模型。")
            try:
                return s.model_attempts.reserve(self._model_scope(s), owner=owner, operation_key=operation_key,
                    input_identity=input_identity, audit_base=audit_base,
                    previous_claim=previous_claim, retry_reason=retry_reason)
            except ModelAttemptError as exc:
                self._model_attempt_error(exc)

    def model_attempt_store_result(self, s, claim, result, audits):
        from .model_attempts import ModelAttemptError
        # Only the original immutable claim is updated. Late results never
        # write another Session's events, state, prose, or mechanical outcome.
        with self.lock:
            try:
                return s.model_attempts.store_result(claim, result, audits)
            except ModelAttemptError as exc:
                self._model_attempt_error(exc)

    def model_attempt_mark_committed(self, s, claim, events):
        from .model_attempts import ModelAttemptError
        with self.lock:
            if self.session is not s or self._model_scope(s) != claim.get("scope"):
                raise HostError("MODEL_CONTEXT_CHANGED", 409, "原调用审计保留在原手札，当前上下文没有追加正文。")
            ids = {e.get("event_id") for e in events if isinstance(e, dict)}
            actual = [e for e in s.log.events if e.get("event_id") in ids]
            try:
                return s.model_attempts.mark_committed(claim, actual)
            except ModelAttemptError as exc:
                if exc.code == "MODEL_ATTEMPT_SAVE_PENDING":
                    self.log.warning("model audit receipt pending attempt=%s", claim.get("attempt_id"))
                    return {"audit_pending": True, "warning": exc.code, "retry_automatically": False}
                self._model_attempt_error(exc)

    def model_attempt_entries(self, s, *, owner=None, operation_key=None, request_id=None):
        """Private owner inspection; never expose frozen raw/input/vectors over HTTP."""
        from .model_attempts import ModelAttemptError
        with self.lock:
            if self.session is not s:
                raise HostError("MODEL_CONTEXT_CHANGED", 409, "请打开原手札后查询原调用。")
            try:
                return s.model_attempts.entries(self._model_scope(s), owner=owner,
                                               operation_key=operation_key, request_id=request_id)
            except ModelAttemptError as exc:
                self._model_attempt_error(exc)

    def model_attempt_status(self, s, *, owner=None, operation_key=None, request_id=None):
        from .model_attempts import ModelAttemptError
        with self.lock:
            if self.session is not s:
                raise HostError("MODEL_CONTEXT_CHANGED", 409, "请打开原手札后查询原调用。")
            try:
                return s.model_attempts.status(self._model_scope(s), owner=owner,
                                              operation_key=operation_key, request_id=request_id)
            except ModelAttemptError as exc:
                self._model_attempt_error(exc)

    def _recover_model_audits(self, s):
        from .model_attempts import ModelAttempts, ModelAttemptError
        try:
            rows = s.model_attempts.entries(self._model_scope(s))
            for row in rows:
                for item in row["attempts"]:
                    call_id = (item.get("audit_base") or {}).get("call_id")
                    if isinstance(call_id, str) and re.fullmatch(r"call-\d+", call_id):
                        counters = s.meta.setdefault("counters", {})
                        counters["call"] = max(int(counters.get("call") or 0), int(call_id.split("-")[-1]))
                    claim = ModelAttempts._claim(row["binding"], item)
                    if row.get("_prepared"):
                        s.model_attempts.publish_prepared(claim)
                    if item["phase"] == "claimed":
                        continue
                    actual = {e.get("event_id"): e for e in s.log.events}
                    missing = []
                    for audit in item["audits"]:
                        previous = actual.get(audit["event_id"])
                        if previous is not None:
                            if (previous.get("type") != audit.get("type") or previous.get("payload") != audit.get("payload")
                                    or previous.get("branch_id") != row["binding"]["scope"]["branch_id"]):
                                raise ModelAttemptError("MODEL_ATTEMPT_CONFLICT", "原调用审计与日志不同，已保留待核对。")
                        else:
                            missing.append(copy.deepcopy(audit))
                    if missing:
                        rid = (item.get("input_identity") or {}).get("request_id") or "model-audit"
                        self._commit(s, missing, request_id=f"{rid}:model-audit:{item['attempt_id']}",
                                     state_changed=False, snapshot=False)
                    self.model_attempt_mark_committed(s, claim, s.log.events)
        except ModelAttemptError as exc:
            self._model_attempt_error(exc)

    def _op_context(self, s):
        """给 engine_ops 的上下文：id 分配 + 场景进出（宿主分配 scene_id、记进 game.json）。"""
        ctx = engine_ops.OpContext(s.next_id)

        def scene_leave(location_id, cause):
            cur = s.meta.get("scene") or {}
            scene_id = cur.get("scene_id")
            if scene_id:
                loc = cur.get("location_id") or location_id
                left = ev.draft("scene.left", {"scene_id": scene_id, "location_id": loc, "spot_id": None, "cause": cause})
                left["event_id"] = ev.new_ulid()        # 先定 id：同批的 constraint.expired 要引用它
                ctx.events.append(left)
                # 棒 4：这一场结束，按 expires.on 把生效中的约束写成往事（契约 2 §4），与 scene.left 同一批入账
                ctx.events.extend(self._expiry_drafts(s, scene_id, loc, trigger_event_id=left["event_id"]))
            s.meta["scene"] = None
            return scene_id

        def scene_enter(location_id, cause):
            scene_id = s.next_id("hs")
            s.meta["scene"] = {"scene_id": scene_id, "location_id": location_id}
            ctx.emit("scene.entered", {"scene_id": scene_id, "location_id": location_id, "spot_id": None, "cause": cause})
            return scene_id

        ctx.scene_leave = scene_leave
        ctx.scene_enter = scene_enter
        return ctx

    def _cached(self, s, request_id):
        if request_id in s.request_cache:
            cached = copy.deepcopy(s.request_cache[request_id])
            cached["replayed"] = True
            return cached
        hits = [e for e in s.view() if e.get("request_id") == request_id]
        if hits:
            return {"ok": True, "revision": hits[-1].get("engine_revision"), "events": hits, "replayed": True,
                    "result": None, "request_id": request_id}
        return None

    def _remember(self, s, request_id, response):
        s.request_cache[request_id] = copy.deepcopy(response)
        while len(s.request_cache) > config.REQUEST_CACHE_MAX:
            s.request_cache.popitem(last=False)

    def dnd_op(self, op, body):
        """POST /dnd/<op> with request replay and optimistic revision checks."""
        with self.lock:
            s = self._require_game()
            request_id = self._require_request_id(body)
            if op not in engine_ops.OPS:
                raise HostError("VALIDATION", 404, f"没有这个引擎操作：{op}", request_id=request_id,
                                available=list(engine_ops.OPS))
            cached = self._cached(s, request_id)
            if cached is not None:
                return cached
            try:
                replay = None
                if op == "primitive/apply_combat_effect":
                    replay = engine_ops.ledger.replay_effect(s.state, body.get("effect_id"))
                elif op in ("primitive/propose_check", "check", "save"):
                    replay = engine_ops.ledger.replay_check(s.state, body.get("proposal_id"))
                elif op == "primitive/record_fact":
                    replay = engine_ops.ledger.replay_fact(s.state, body.get("fact_id"))
                elif op in ("primitive/propose_encounter", "combat/begin"):
                    replay = engine_ops.ledger.replay_encounter(s.state, body.get("proposal_id"))
                elif op == "combat/freeform":
                    replay = combat_arbiter.replay(s.state, body)
                if replay is not None:
                    response = self._engine_response(s, op, request_id, replay, [])
                    self._remember(s, request_id, response)
                    return response
                self._check_engine_revision(s, body, request_id)
                prompt = (None if op == "combat/freeform" and "effect" in body
                          else engine_ops.theater_action_prompt(s.state, op, body))
                if prompt is None:
                    response = self.run_engine_op(s, op, body, request_id=request_id)
                    self._remember(s, request_id, response)
                    return response
                self._runtime_guard_legacy(s, f"engine op {op}")
                user_input, actor = prompt
            except engine_ops.EngineRule as exc:
                raise HostError("ENGINE_RULE", 409, exc.detail, request_id=request_id, rule_code=exc.rule_code) from exc
            branch_id, revision = s.branch_id, s.revision
            identity = (s.session_id, branch_id, "request", request_id)
            effect_id = combat_arbiter.effect_id(body) if op == "combat/freeform" else None
            effect_identity = (s.session_id, branch_id, "effect", effect_id) if effect_id is not None else None
            if identity in self._arbiter_calls:
                raise HostError("ARBITER_IN_PROGRESS", 409, "这项自由行动正在裁定", request_id=request_id)
            if effect_identity is not None and effect_identity in self._arbiter_calls:
                raise HostError("ARBITER_IN_PROGRESS", 409, "这项自由行动正在裁定", request_id=request_id)
            self._arbiter_calls.add(identity)
            if effect_identity is not None:
                self._arbiter_calls.add(effect_identity)
            host_config = copy.deepcopy(self.host_config)
        try:
            try:
                intent = combat_arbiter.interpret(user_input, actor, host_config=host_config,
                    secret_lookup=self.secret_lookup, idempotency_key=f"{s.game_id}:{branch_id}:{request_id}:arbiter",
                    log=self.log)
            except engine_ops.EngineRule as exc:
                raise HostError("ENGINE_RULE", 409, exc.detail, request_id=request_id, rule_code=exc.rule_code) from exc
            with self.lock:
                live = self._require_game()
                if live is not s or s.branch_id != branch_id:
                    raise HostError("ARBITER_SOURCE_CHANGED", 409, "裁定期间已切换手札或分支", request_id=request_id)
                cached = self._cached(s, request_id)
                if cached is not None:
                    return cached
                replay = combat_arbiter.replay(s.state, body) if op == "combat/freeform" else None
                if replay is not None:
                    response = self._engine_response(s, op, request_id, replay, [])
                    self._remember(s, request_id, response)
                    return response
                if s.revision != revision:
                    raise HostError("REVISION_MISMATCH", 409, "裁定期间战斗状态已变化", request_id=request_id,
                                    revision=live.revision)
                response = self.run_engine_op(s, op, {**body, "actor": actor}, request_id=request_id,
                                              combat_intent=intent)
                self._remember(s, request_id, response)
                return response
        finally:
            with self.lock:
                self._arbiter_calls.discard(identity)
                self._arbiter_calls.discard(effect_identity)

    @staticmethod
    def _check_engine_revision(s, body, request_id):
        expected = body.get("expected_revision")
        try:
            revision = int(expected)
        except (TypeError, ValueError, OverflowError):
            raise HostError("VALIDATION", 422, "expected_revision 需要当前修订号（GET /dnd/state/slice）",
                            request_id=request_id) from None
        if revision != s.revision:
            raise HostError("REVISION_MISMATCH", 409, f"expected_revision={expected}，当前 {s.revision}",
                            request_id=request_id, revision=s.revision)

    def run_engine_op(self, s, op, args, *, request_id, causation_id=None, cause=None, extra=None, combat_intent=None,
                      head_drafts=(), tail=None, advance_combat=False):
        """宿主内部跑一个引擎操作（`dnd_op` 与宿主自己发起的开战共用）：deepcopy 状态 → engine_ops 改 → 一次 _commit。
        `causation_id` 补到没有因果的草稿上（遭遇提议开战指回 encounter.proposed、副路开战指回 scene.entered）；
        `cause` / `extra` 写进 `engine.combat kind=encounter_started` 的 payload（谁开的这一仗）。
        剧场动作可在同一状态副本推进回合，与玩家输入一批落账。
        这一批里有 `scene.entered` 时，接着按副路规则查要不要自动开战（决策 §5.4）。调用方持宿主锁。"""
        fn = engine_ops.OPS.get(op) or engine_ops.INTERNAL_OPS.get(op)   # 内部操作只从宿主这里进来，dnd_op 仍只认 OPS
        if fn is None:
            raise HostError("VALIDATION", 404, f"没有这个引擎操作：{op}", request_id=request_id, available=list(engine_ops.OPS))
        # 主门：旧引擎的每一个写入口都必须经过这里（dnd_op、叙述层、宿主自己的开战/推进）。
        # 运行战斗进行中一律拒绝——内部调用也不例外；旧局（没有运行记录 / 已收束）照常放行。
        self._runtime_guard_legacy(s, "engine op %s" % op)
        work = copy.deepcopy(s.state)
        meta_backup = copy.deepcopy(s.meta)
        ctx = self._op_context(s)
        ctx.combat_intent = combat_intent
        t0 = time.time()
        advance = None
        try:
            result = fn(work, args, ctx)
            if advance_combat and not result.get("retains_turn") and (work.get("combat") or {}).get("active"):
                advance = engine_ops.combat_advance(work, {}, ctx)
            if tail is not None:
                ctx.events.extend(tail(work, result))
        except engine_ops.EngineRule as exc:
            s.meta = meta_backup
            raise HostError("ENGINE_RULE", 409, exc.detail, request_id=request_id, rule_code=exc.rule_code)
        except HostError:
            s.meta = meta_backup
            raise
        except Exception as exc:
            s.meta = meta_backup
            self.log.error("dnd/%s 失败 request_id=%s\n%s", op, request_id, traceback.format_exc())
            raise HostError("ENGINE_ERROR", 500, f"{type(exc).__name__}: {exc}", request_id=request_id)
        if result.get("replayed") and not ctx.events and not head_drafts:
            return self._engine_response(s, op, request_id, result, [])
        for d in ctx.events:
            if causation_id and not d.get("causation_id"):
                d["causation_id"] = causation_id
            if (cause or extra) and d.get("type") == "engine.combat" and (d.get("payload") or {}).get("kind") == "encounter_started":
                if cause:
                    d["payload"]["cause"] = cause
                d["payload"].update(extra or {})
        rev_before = s.revision
        state_changed = work != s.state
        s.state = work
        envs = self._commit(s, [*head_drafts, *ctx.events], request_id=request_id, state_changed=state_changed)
        self.log.info("dnd/%s request_id=%s revision %d->%d events=%d %.0fms", op, request_id, rev_before,
                      s.revision, len(envs), (time.time() - t0) * 1000)
        entered = next((e for e in envs if e.get("type") == "scene.entered"), None)
        if entered is not None:
            envs = envs + self._auto_begin_forced(s, entered, request_id=request_id)
        response = self._engine_response(s, op, request_id, result, envs)
        if advance_combat:
            response["advance"] = advance
        return response

    @staticmethod
    def _engine_response(s, op, request_id, result, events):
        response = {"ok": True, "op": op, "request_id": request_id, "revision": s.revision, "result": result,
                    "events": events, "state_slice": engine_ops.state_slice(s.state, ("presence", "party", "combat"),
                                                                          revision=s.revision, scene=s.scene)}
        if result.get("replayed"):
            response["replayed"] = True
        return response

    # ── 副路：进场即战（决策 §5.4；契约 3 §4.3-5 末段）──
    def rule(self, name):
        """宿主规则：`host_config.rules` 里有就用，没有取 `config.RULES_DEFAULTS`。"""
        rules = (self.host_config or {}).get("rules") or {}
        return rules[name] if isinstance(rules, dict) and name in rules else config.RULES_DEFAULTS.get(name)

    def _auto_begin_forced(self, s, entered_event, *, request_id):
        """`rules.auto_begin_forced_encounter` 为真时：`scene.entered` 落账之后，当前地点 mode=强制、还没开过的敌对组
        逐个 combat/begin（不经模型；encounter_started 带 cause=auto_forced，causation 指回 scene.entered）。
        一组开战后战斗即在进行中，后面的组等这一仗打完；缺省关时什么都不做。返回新落账的事件。"""
        if not self.rule("auto_begin_forced_encounter"):
            return []
        out = []
        for g in dnd_hub.potential_foes(s.state):
            if g.get("mode") != "强制":
                continue
            if (s.state.get("combat") or {}).get("active"):
                break
            try:
                resp = self.run_engine_op(s, "combat/begin", {"index": g["index"]},
                                          request_id=f"{request_id}:auto_forced:{g['index']}",
                                          causation_id=entered_event.get("event_id"), cause="auto_forced")
                out += resp["events"]
            except HostError as exc:
                self.log.warning("副路开战 %s#%s 被引擎拒绝：%s %s", entered_event.get("payload", {}).get("location_id"),
                                 g.get("index"), exc.code, exc.detail)
        return out

    # ── /input（契约 2 §3.1；T-059 拍前导演）──
    def input_event(self, body):
        response = self._prepare_input(body)
        return response() if callable(response) else response

    def _prepare_input(self, body):
        with self.lock:
            s = self._require_game()
            if isinstance(body, dict) and 'scope' in body:
                self.world_actions.check_scope(s, body['scope'])
            request_id = self._require_request_id(body)
            # K6 owns input during a v3 runtime fight. Theater uses legacy combat below.
            journey_control = ((body.get('journey_input') or {}).get('operation')
                               if body.get('kind') == 'ui' and isinstance(body.get('journey_input'), dict) else None)
            if journey_control not in ('query', 'respond', 'cancel'):
                self._runtime_guard_legacy(s, "自由输入尚未接入新战斗，请使用战斗面板")
            journey_replay = self.journey_input.replay(s, request_id)
            if journey_replay is not None:
                return journey_replay
            cached = self._cached(s, request_id)
            if cached is not None:
                return cached
            expected = body.get("expected_revision")
            if expected is not None and int(expected) != s.revision:
                raise HostError("REVISION_MISMATCH", 409, f"expected_revision={expected}，当前 {s.revision}",
                                request_id=request_id, revision=s.revision)
            kind = body.get("kind") or "act"
            if kind not in ("act", "say", "request", "confirm", "ui", "combat_action"):
                raise HostError("VALIDATION", 422, "kind 必须是 act / say / request / confirm / ui / combat_action", request_id=request_id)
            if kind == "combat_action":
                self._runtime_guard_legacy(s, "POST /input kind=combat_action")
                return self._combat_action(s, request_id, body)
            text = body.get("text")
            if text is not None and not isinstance(text, str):
                raise HostError("VALIDATION", 422, "text 必须是字符串", request_id=request_id)
            if not (text and text.strip()) and kind in ("act", "say", "request"):
                raise HostError("VALIDATION", 422, "text 为空", request_id=request_id)
            if kind == "ui" and isinstance(body.get("register_pin"), dict):
                return self._register_pin(s, request_id, body["register_pin"])
            if kind == "ui" and "action_narration" in body:
                result = self.action_story.request(s, request_id, body["action_narration"])
                self._remember(s, request_id, result)
                return result
            if kind == "ui" and "journey_input" in body:
                result = self.journey_input.request(s, request_id, body["journey_input"])
                self._remember(s, request_id, result)
                return result
            self.journey_input.before_input(s, body)
            combat = s.state.get("combat") or {}
            awaiting = combat.get("awaiting")
            if (kind == "act" and combat.get("active") and awaiting in (s.state.get("party") or {})
                    and not party_contract.is_autonomous(s.state, awaiting)):
                return self._combat_action(s, request_id, {**body, "action": "freeform", "text": text, "_origin_kind": "act"})
            confirms = body.get("confirms")
            encounter = None
            if self.narrator is not None and isinstance(confirms, dict) and confirms.get("proposal_id"):
                encounter = self.narrator._find_open_encounter(s, confirms["proposal_id"])
            if self.director_v2 is not None:
                self.director_v2.before_input(s, body)     # 当前拍挂起 / 已保存输入等待探针
            if self.narrator is not None:
                self.narrator.before_input(s, body)          # BEAT_IN_PROGRESS / confirms 合法性，在落账之前
            payload = {"text": text, "kind": kind, "addressed_to": body.get("addressed_to"),
                       "confirms": body.get("confirms"), "engine_request": body.get("engine_request")}
            if kind in ('act', 'say', 'request'):
                payload['actor_id'] = self.world_actions.resolve_actor(s, body.get('actor_id'), controlled=True)['actor_id']
            meta_before = copy.deepcopy(s.meta) if encounter is not None and confirms["choice"] == "begin" else None
            beat_id = s.next_id("b")
            s.meta["current_beat"] = beat_id
            draft = ev.draft("player.action", payload, source="player")
            if meta_before is not None:
                draft["event_id"] = ev.new_ulid()
                player_event = {**draft, "request_id": request_id, "beat_id": beat_id}
                try:
                    result = self.narrator._begin_encounter(s, encounter, player_event, player_draft=draft)
                except HostError as exc:
                    if exc.code != "SAVE_PENDING":
                        s.meta = meta_before
                    raise
                return self._finish_encounter_input(s, request_id, result["events"][0], result)
            envs = self._commit(s, [draft],
                                request_id=request_id, state_changed=False, beat_id=beat_id)
            if encounter is not None:
                self.narrator._resolve_encounter(s, envs[0], encounter, confirms["choice"])
                return self._finish_encounter_input(s, request_id, envs[0])
            # With director/2 on, a check confirmation is settled before the
            # director reads, so its actual rules result is already in material.
            # The later actor pass resolves the same confirm as a no-op.
            if (self.director_v2 is not None and self.director_v2.mode() == "on"
                    and self.narrator is not None and kind == "confirm"
                    and isinstance(confirms, dict) and confirms.get("proposal_id")
                    and self.narrator._find_open_encounter(s, confirms["proposal_id"]) is None
                    and self.narrator._find_open_proposal(s, confirms["proposal_id"]) is not None):
                self.narrator._resolve_confirm(s, envs[0], confirms)
            plan, call_id = self._start_input_narration(s, envs[0])
            response = {"ok": True, "event_id": envs[0]["event_id"], "seq": envs[0]["seq"], "beat_id": beat_id,
                        "call_id": call_id, "request_id": request_id,
                        "director_review_id": (plan.get("director_task_id") or plan.get("review_request_id")),
                        "director": {k: copy.deepcopy(v) for k, v in plan.items() if k != "action"}}
            self._remember(s, request_id, response)
            return response

    def _start_input_narration(self, s, trigger):
        plan = (self.director_v2.prepare_input(s, trigger) if self.director_v2 is not None
                else {"action": "proceed", "status": "idle", "review_request_id": None})
        if plan.get("action") in ("run", "wait"):
            self._launch_upstream_continuation(s, trigger, plan)
            return {**plan, "status": plan.get("status") or "running"}, None
        if plan.get("action") == "proceed" and self.director is not None:
            plan = self.director.prepare_input(s, trigger)
            if plan.get("action") in ("run", "wait"):
                self._launch_director_continuation(s, trigger, plan)
                return {**plan, "status": "running"}, None
        call_id = self.narrator_hook(self, trigger) if plan.get("action") == "proceed" and self.narrator_hook else None
        return plan, call_id

    def _finish_encounter_input(self, s, request_id, player_event, result=None):
        response = {"ok": True, "event_id": player_event["event_id"], "seq": player_event["seq"],
                    "beat_id": player_event["beat_id"], "call_id": None, "request_id": request_id,
                    "director_review_id": None, "director": {"status": "idle", "review_request_id": None},
                    "revision": s.revision}
        if result is not None:
            response.update(result=result["result"], events=result["events"], state_slice=result["state_slice"])
        self._remember(s, request_id, response)
        return response

    def schedule_action_actor(self, s, trigger):
        """Same director/actor pipeline as input, for a durable result trigger."""
        if not self.actor_trigger_allowed(s, trigger):
            raise HostError("ACTION_SOURCE_CHANGED", 409, "原行动结果已失效或已承接，不另起正文。")
        plan = (self.director_v2.prepare_input(s, trigger) if self.director_v2 is not None
                else {"action": "proceed", "status": "idle"})
        if plan.get("action") in ("run", "wait"):
            self._launch_upstream_continuation(s, trigger, plan)
        elif plan.get("action") == "proceed":
            plan = (self.director.prepare_input(s, trigger) if self.director is not None
                    else {"action": "proceed", "status": "idle"})
            if plan.get("action") in ("run", "wait"):
                self._launch_director_continuation(s, trigger, plan)
        call_id = None
        if plan.get("action") == "proceed" and self.narrator is not None:
            call_id = self.narrator.start_beat(trigger)
        return {"ok": True, "seq": trigger["seq"], "event_id": trigger["event_id"],
                "beat_id": trigger.get("beat_id"), "call_id": call_id, "narration_pending": call_id is None,
                "director_review_id": plan.get("director_task_id") or plan.get("review_request_id"),
                "director": {key: copy.deepcopy(value) for key, value in plan.items() if key != "action"}}

    def actor_trigger_allowed(self, s, trigger):
        from .scene_opening import REQUEST
        if trigger.get('type') == REQUEST:
            return self.scene_opening.trigger_allowed(s, trigger)
        return self.action_story.trigger_allowed(s, trigger)

    def schedule_opening_actor(self, s, trigger):
        if not self.actor_trigger_allowed(s, trigger):
            raise HostError('OPENING_SOURCE_STALE', 409, '原首场景来源已失效，不另起演员。')
        return self.schedule_action_actor(s, trigger)

    def scene_opening_get(self, request_id=None):
        return self.scene_opening.get(request_id)

    def scene_opening_act(self, body):
        return self.scene_opening.act(body)

    def _launch_upstream_continuation(self, s, trigger, plan):
        """Return /input immediately; director/2 may wait for a probe or task."""
        thread = threading.Thread(target=self._continue_upstream_input, args=(s, trigger, plan),
                                  name=f"director-v2-continue-{trigger.get('beat_id')}", daemon=True)
        self._director_threads.add(thread)
        thread.start()

    def _continue_upstream_input(self, s, trigger, plan):
        try:
            while plan.get("action") in ("run", "wait"):
                if not self.director_v2.wait_for(plan):
                    continue
                with self.lock:
                    if self.session is not s or self.closing or self.shutting_down:
                        return
                    plan = self.director_v2.after_wait(s, trigger, plan)
            with self.lock:
                if (self.session is s and not self.closing and not self.shutting_down
                        and plan.get("action") == "proceed" and self.actor_trigger_allowed(s, trigger)):
                    if plan.get("same_trigger") and self.narrator is not None:
                        # before_current continuation: same trigger/input and
                        # settled engine results, a fresh actor attempt group.
                        self.narrator.continue_beat(trigger)
                    elif self.narrator_hook is not None:
                        self.narrator_hook(self, trigger)
        except Exception as exc:
            self.log.error("director v2 continuation %s failed: %s\n%s",
                           trigger.get("event_id"), exc, traceback.format_exc())
            self._push_frame({"frame": "director.status", "protocol": "director/2",
                              "status": "continuation_failed",
                              "task_id": plan.get("director_task_id"),
                              "error": {"code": getattr(exc, "code", "DIRECTOR_CONTINUATION_FAILED"),
                                        "detail": str(exc)}})
        finally:
            with self.lock:
                self._director_threads.discard(threading.current_thread())

    def _launch_director_continuation(self, s, trigger, plan):
        """Return /input immediately; only the newest valid trigger may start its actor."""
        thread = threading.Thread(target=self._continue_director_input, args=(s, trigger, plan),
                                  name=f"director-continue-{trigger.get('beat_id')}", daemon=True)
        self._director_threads.add(thread)
        thread.start()

    def _continue_director_input(self, s, trigger, plan):
        try:
            while plan.get("action") in ("run", "wait"):
                if not self.director.wait_for(plan):
                    continue
                with self.lock:
                    if self.session is not s or self.closing or self.shutting_down:
                        return
                    plan = self.director.after_wait(s, trigger, plan)
            with self.lock:
                if (self.session is s and not self.closing and not self.shutting_down
                        and plan.get("action") == "proceed" and self.narrator_hook is not None
                        and self.actor_trigger_allowed(s, trigger)):
                    self.narrator_hook(self, trigger)
        except Exception as exc:
            self.log.error("director continuation %s failed: %s\n%s",
                           trigger.get("event_id"), exc, traceback.format_exc())
            self._push_frame({"frame": "director.status", "status": "continuation_failed",
                              "review_request_id": plan.get("review_request_id"),
                              "error": {"code": getattr(exc, "code", "DIRECTOR_CONTINUATION_FAILED"),
                                        "detail": str(exc)}})
        finally:
            with self.lock:
                self._director_threads.discard(threading.current_thread())

    # ── 棒 BN：她的回合动作（决策 §13.1）──
    COMBAT_ACTIONS = ("attack", "move", "wait", "cast", "ability", "use_item", "freeform")

    def _combat_action(self, s, request_id, body):
        """Prepare the current player's theater action. Model calls run outside the Host lock."""
        player = (s.state.get("combat") or {}).get("awaiting") or party_contract.primary_actor(s.state)
        action = body.get("action")
        if action not in self.COMBAT_ACTIONS:
            raise HostError("VALIDATION", 422, f"combat_action.action 只收 {' / '.join(self.COMBAT_ACTIONS)}", request_id=request_id)
        target = body.get("target")
        if target is not None and (not isinstance(target, str) or not target.strip()):
            raise HostError("VALIDATION", 422, "target 要么不给，要么是单位名", request_id=request_id)
        target = target.strip() if target else None
        intent = body.get("intent")
        verb = {"attack": "攻击", "move": "移动", "wait": "等待", "cast": "施放",
                "ability": "使用", "use_item": "使用", "freeform": "执行自由行动"}[action]
        try:
            _, _, unit = engine_ops._require_turn(s.state, player, verb)
        except engine_ops.EngineRule as exc:
            code = "NOT_YOUR_TURN" if exc.rule_code in ("NOT_YOUR_TURN", "NOT_IN_COMBAT") else "ENGINE_RULE"
            raise HostError(code, 409, exc.detail, request_id=request_id, rule_code=exc.rule_code) from exc
        actor_field = "caster" if action == "cast" else "actor"
        if body.get(actor_field) is not None and body[actor_field] != player:
            raise HostError("NOT_YOUR_TURN", 409, f"现在轮到 {player}", request_id=request_id)
        if body.get("actor_id") is not None:
            actor_id = self.world_actions.resolve_actor(s, body["actor_id"], controlled=True)["actor_id"]
            if actor_id != unit.get("entity_id"):
                raise HostError("NOT_YOUR_TURN", 409, f"现在轮到 {player}", request_id=request_id)
        details = {"action": action, "target": target, "intent": (intent or "approach") if action == "move" else None}
        summary = f"{verb} {target}".strip() if target else verb
        if action == "attack":
            acts = engine_ops.combat_view(s.state, revision=s.revision, actor=player)["actions"]
            if acts["attack"].get("available") is False:
                raise HostError("ENGINE_RULE", 409, acts["attack"].get("reason") or "本回合的标准动作已用",
                                request_id=request_id, rule_code="ACTION_ALREADY_USED")
            if not target:
                raise HostError("VALIDATION", 422, "攻击要给 target（/view/combat 的 actions.attack.targets[].name）", request_id=request_id)
            cand = next((t for t in acts["attack"]["targets"] if t["name"] == target), None)
            if cand is None:
                raise HostError("ENGINE_RULE", 409, f"{target} 不是能攻击的目标（不在场或已倒下）", request_id=request_id, rule_code="TARGET_INVALID")
            if cand.get("in_reach") is False:
                band = (cand.get("distance") or {}).get("band_name") or "够不到"
                raise HostError("ENGINE_RULE", 409, f"{player} 够不到 {target}（{band}·先移动靠近）", request_id=request_id, rule_code="OUT_OF_REACH")
            op, args = "attack", {"attacker": player, "target": target}
        elif action == "move":
            acts = engine_ops.combat_view(s.state, revision=s.revision, actor=player)["actions"]
            if intent not in (None, "approach", "pull"):
                raise HostError("VALIDATION", 422, "intent 只收 approach（靠近）/ pull（拉开）", request_id=request_id)
            if not acts["move"]["intents"]:
                raise HostError("ENGINE_RULE", 409, "这场战斗没有空间运行态（没有距离档），不能移动", request_id=request_id, rule_code="NO_SPATIAL")
            if not acts["move"]["remaining_steps"]:
                raise HostError("ENGINE_RULE", 409, "本回合没有剩余移动额度", request_id=request_id, rule_code="NO_MOVEMENT_LEFT")
            if target and not any(t["name"] == target for t in acts["move"]["targets"]):
                raise HostError("ENGINE_RULE", 409, f"{target} 不是能移动参照的目标", request_id=request_id, rule_code="TARGET_INVALID")
            op, args = "combat/move", {"name": player, "intent": details["intent"], "target": target}
            summary = ("拉开" if intent == "pull" else "靠近") + (f" {target}" if target else "")
        elif action == "wait":
            op, args = "combat/wait", {"name": player}
        elif action == "freeform":
            if not isinstance(body.get("text"), str) or not body["text"].strip():
                raise HostError("VALIDATION", 422, "自由行动需要文字", request_id=request_id)
            op, args = "combat/freeform", {"actor": player, "action_text": body["text"], "target": target}
        else:
            field = {"cast": "spell", "ability": "ability_id", "use_item": "item"}[action]
            if not isinstance(body.get(field), str) or not body[field].strip():
                raise HostError("VALIDATION", 422, f"{field} 需要名称", request_id=request_id)
            details[field] = body[field].strip()
            fields = {field: details[field], "target": target}
            if action == "cast":
                fields["slot_level"] = details["slot_level"] = body.get("slot_level")
            if action == "ability":
                fields["text"] = body.get("text")
            op, args = f"combat/{action}", {actor_field: player, **fields}
            label = fields[field]
            if action == "ability":
                ability = engine_ops._ability_choices(s.state, player, unit, None).get(label)
                label = ability["name"] if ability else label
            summary = f"{verb} {label}" + (f" → {target}" if target else "")
        self._combat_input_gate(s, body)
        try:
            prompt = engine_ops.theater_action_prompt(s.state, op, args)
        except engine_ops.EngineRule as exc:
            raise HostError("ENGINE_RULE", 409, exc.detail, request_id=request_id, rule_code=exc.rule_code) from exc
        origin_act = body.get("_origin_kind") == "act"
        text = body.get("text") if isinstance(body.get("text"), str) and body["text"].strip() else f"（战斗动作）{summary}"
        payload = {"text": text, "kind": "combat_action", "addressed_to": None, "confirms": None, "engine_request": None,
                   "actor_id": unit.get("entity_id"), "combat_action": details}
        if prompt is None:
            return self._commit_combat_input(s, request_id, payload, op, args, origin_act=origin_act)
        branch_id, revision, seq = s.branch_id, s.revision, s.last_seq()
        identity = (s.session_id, branch_id, "input", request_id)
        if identity in self._arbiter_calls:
            raise HostError("ARBITER_IN_PROGRESS", 409, "这项战斗行动正在裁定", request_id=request_id)
        self._arbiter_calls.add(identity)
        host_config = copy.deepcopy(self.host_config)

        def resolve():
            try:
                try:
                    if (not ((host_config or {}).get("roles") or {})
                            and getattr(getattr(self.narrator, "adapter", None), "provider", None) == "fake"):
                        adjudicated = {"intent_kind": "narrative_only", "effect": {}, "check": {}, "rationale": ""}
                    else:
                        adjudicated = combat_arbiter.interpret(*prompt, host_config=host_config, secret_lookup=self.secret_lookup,
                            idempotency_key=f"{s.game_id}:{branch_id}:{request_id}:arbiter", log=self.log)
                except engine_ops.EngineRule as exc:
                    raise HostError("ENGINE_RULE", 409, exc.detail, request_id=request_id, rule_code=exc.rule_code) from exc
                with self.lock:
                    live = self._require_game()
                    if live is not s or s.branch_id != branch_id:
                        raise HostError("ARBITER_SOURCE_CHANGED", 409, "裁定期间已切换手札或分支", request_id=request_id)
                    cached = self._cached(s, request_id)
                    if cached is not None:
                        return cached
                    if s.revision != revision or s.last_seq() != seq:
                        raise HostError("REVISION_MISMATCH", 409, "裁定期间当前拍已变化，请重新提交",
                                        request_id=request_id, revision=s.revision)
                    self._combat_input_gate(s, body)
                    return self._commit_combat_input(s, request_id, payload, op, args, adjudicated, origin_act=origin_act)
            finally:
                with self.lock:
                    self._arbiter_calls.discard(identity)
        return resolve

    def _combat_input_gate(self, s, body):
        if self.director_v2 is not None:
            self.director_v2.before_input(s, body)
        if self.narrator is not None:
            self.narrator.before_input(s, body)

    def _commit_combat_input(self, s, request_id, payload, op, args, intent=None, origin_act=False):
        meta_before = copy.deepcopy(s.meta)
        view = s.effective_view()
        started_seq = max((int(e.get("seq") or 0) for e in view
                           if e.get("type") == "engine.combat" and (e.get("payload") or {}).get("kind") == "encounter_started"),
                          default=0)
        rendered_seq = max((int(e.get("seq") or 0) for e in view if e.get("type") == "narration.rendered"), default=0)
        since_seq = max(started_seq, rendered_seq)
        current_beat = s.meta.get("current_beat")
        reuse_beat = (
            isinstance(current_beat, str)
            and any(e.get("type") == "player.action" and e.get("beat_id") == current_beat
                    and int(e.get("seq") or 0) > since_seq for e in view)
            and not any(e.get("type") == "narration.rendered" and e.get("beat_id") == current_beat for e in view)
        )
        beat_id = current_beat if reuse_beat else s.next_id("b")
        s.meta["current_beat"] = beat_id
        commit_payload = copy.deepcopy(payload)
        pure_narrative = bool(op == "combat/freeform" and (intent or {}).get("intent_kind") == "narrative_only")
        if origin_act and pure_narrative:
            commit_payload["kind"] = "act"
            commit_payload["combat_action"] = None
        draft = ev.draft("player.action", commit_payload, source="player")
        draft["event_id"] = ev.new_ulid()
        actor_fallback = (s.state.get("combat") or {}).get("awaiting")

        def _mid_turn_await(work, result):
            if pure_narrative or not (result.get("retains_turn") and (work.get("combat") or {}).get("active")):
                return []
            cb_work = work.get("combat") or {}
            awaiting = cb_work.get("awaiting") or actor_fallback
            rnd = int(cb_work.get("round", 1) or 1)
            return [ev.draft("await.input", {
                "reason": "none",
                "detail": "本回合尚有可用动作，可继续操作或结束回合",
                "awaiting": "ada",
                "turn": {"round": rnd, "actor": awaiting},
            }, source="engine", causation_id=draft["event_id"])]

        try:
            settled = self.run_engine_op(s, op, args, request_id=request_id, causation_id=draft["event_id"],
                                         combat_intent=intent, head_drafts=[draft], tail=_mid_turn_await,
                                         advance_combat=True)
        except HostError as exc:
            if exc.code != "SAVE_PENDING":
                s.meta = meta_before
            raise
        input_event = settled["events"][0]
        keeps_turn = not pure_narrative and bool(
            (settled["result"] or {}).get("retains_turn") and (s.state.get("combat") or {}).get("active"))
        if keeps_turn:
            plan, call_id = {}, None
        else:
            plan, call_id = self._start_input_narration(s, input_event)
        cb = s.state.get("combat") or {}
        response = {"ok": True, "event_id": input_event["event_id"], "seq": input_event["seq"], "beat_id": beat_id, "call_id": call_id,
                    "request_id": request_id, "action": payload["combat_action"]["action"], "result": settled["result"],
                    "advance": settled["advance"], "engine_events": len(settled["events"]) - 1,
                    "director_review_id": plan.get("director_task_id") or plan.get("review_request_id"),
                    "director": {k: copy.deepcopy(v) for k, v in plan.items() if k != "action"},
                    "combat": {"active": bool(cb.get("active")), "awaiting": cb.get("awaiting"), "round": cb.get("round")},
                    "revision": s.revision}
        self._remember(s, request_id, response)
        return response

    # ── T-057 K3-B：完整战斗运行态（服务层入口；K5 只读投影）────────────────────────
    # 运行态整份挂在 state["combat_runtime"]["state"]，随同一条 _commit 落盘；旧局没有这条记录，继续走 legacy。
    @staticmethod
    def _runtime_modules():
        try:
            from . import combat_router_v3 as bridge_mod
        except ModuleNotFoundError as exc:
            if exc.name == "shapely":
                raise HostError("WORLD_VERSION_UNAVAILABLE", 409,
                                "当前环境未加载二维几何空间依赖（shapely），本局沿用通用剧场距离档规则。",
                                not_started=True) from exc
            raise
        from .combat_runtime.common import RuntimeRule
        from .combat_rules.bp_b.resources import BudgetError
        return bridge_mod, RuntimeRule, BudgetError

    def _runtime_guard_legacy(self, s, where):
        """Avoid parallel state writers while an archived runtime combat is live."""
        record = s.state.get("combat_runtime") or {}
        combat = (record.get("state") or {}).get("combat") or {}
        if combat and combat.get("phase") != "ended" and combat.get("active", True):
            raise HostError("RUNTIME_COMBAT_ACTIVE", 409,
                            "另一场规则战斗正在进行（%s）" % where)

    @staticmethod
    def _runtime_guard_terminal_read(s):
        record = s.state.get("combat_runtime") or {}
        combat = (record.get("state") or {}).get("combat") or {}
        if (record.get("execution_profile") == "common.dual_space.v3" and combat.get("phase") == "ended"
                and (combat.get("round_read_gate") or {}).get("status") == "awaiting"):
            raise HostError("ROUND_READ_REQUIRED", 409, "本场已经结束；先读完最后一段正文，或处理原阅读门，再回到故事。",
                            not_started=True)

    def _runtime_pack(self, s):
        bridge, RuntimeRule, BudgetError = self._runtime_modules()
        from .runtime_bindings import for_session
        try:
            binding = for_session(s)
            if binding is None:
                bridge.require_record(s.state)
        except (RuntimeRule, BudgetError) as exc:
            self._runtime_rule_error(exc, None)
        return bridge.record(s.state), binding.pack

    def _runtime_record(self, s):
        """Locked follow-up read after this operation admitted its installation."""
        bridge, _, _ = self._runtime_modules()
        record = bridge.record(s.state)
        if (record or {}).get("runtime_version") in ("2.1.0", "2.2.0"):
            from .runtime_bindings import current_record
            return current_record(s)
        if (record or {}).get("execution_profile") in ("common.dual_space.v1", "common.dual_space.v2", "common.dual_space.v3"):
            from .runtime_bindings import selected
            entry = getattr(s, "_runtime_binding_cache", None)
            if entry is None:
                return self._runtime_pack(s)[0]
            binding = selected(s, entry.binding.pack)
            return binding.bridge.require_record(s.state, pack=binding.pack)
        return bridge.require_record(s.state)

    def _runtime_selected_bridge(self, s, pack):
        bridge, _, _ = self._runtime_modules()
        if (s.state.get("combat_runtime") or {}).get("execution_profile") in ("common.dual_space.v1", "common.dual_space.v2", "common.dual_space.v3"):
            from .runtime_bindings import selected
            return selected(s, pack).bridge
        return bridge

    def _runtime_executor(self, s, pack):
        # Old interpreters retain their original facade. New common methods
        # use the binding already admitted by this operation; core mechanical
        # submit/respond keep their own unchanged physical closure gates.
        if s.state.get('combat_runtime') is None and (s.state.get('common_world') or {}).get('contract_version') == 'common-world/3':
            from .runtime_bindings import for_session
            return for_session(s).bridge
        if (s.state.get('combat_runtime') or {}).get('runtime_version') in ('2.1.0', '2.2.0'):
            return self._runtime_selected_bridge(s, pack)
        return self._runtime_modules()[0]

    # 结构性错误直接把规则码交给客户端（缺运行记录 / 版本不符），其余运行规则统一折进
    # RUNTIME_RULE；席位越权仍单列，前端要能直接看到 AUTONOMOUS_SEAT。
    RUNTIME_PUBLIC_CODES = frozenset(("AUTONOMOUS_SEAT", "NO_RUNTIME_COMBAT",
                                      "RUNTIME_VERSION_MISMATCH", "RUNTIME_CONTENT_MISMATCH",
                                      "RUNTIME_PROFILE_UNAVAILABLE"))

    def _runtime_rule_error(self, exc, request_id):
        code = exc.code if exc.code in self.RUNTIME_PUBLIC_CODES else "RUNTIME_RULE"
        raise HostError(code, 409, "%s：%s" % (exc.code, exc), request_id=request_id,
                        rule_code=exc.code)

    def _runtime_remember(self, s, request_id, response):
        if (s.state.get("combat_runtime") or {}).get("runtime_version") in ("2.1.0", "2.2.0"):
            from .runtime_encounters import scope
            response["request_scope"] = scope(s)
        self._remember(s, request_id, response)
        return response

    @staticmethod
    def _runtime_external_scope(s, body):
        selection = body.get("selection") if type(body.get("selection")) is dict else {}
        if ((s.state.get("combat_runtime") or {}).get("runtime_version") in ("2.1.0", "2.2.0")
                or selection.get("runtime_version") in ("2.1.0", "2.2.0")):
            from .runtime_encounters import validate_scope
            validate_scope(s, body.get("scope"))

    def _runtime_commit_proposal(self, s, proposal, request_id, kind, *, extra_drafts=None, beat_id=None, begin_clock=None,
                                 event_id=None, module_encounter=None, encounter_confirmation=None, tail_drafts=None):
        """把一个执行器提议写进宿主权威状态 + 一条宿主事件；replayed/noop 不重复落账。"""
        if proposal.get("replayed") or proposal.get("noop"):
            return []
        bridge, _, _ = self._runtime_modules()
        runtime = proposal["state"]
        record, pack = self._runtime_pack(s)
        if kind not in ("combat_start", "request_noop"):
            self._runtime_executor(s, pack).validate_proposal(record["state"], proposal, pack)
        elif kind == "request_noop" and (runtime != record["state"] or proposal.get("events") or proposal.get("receipt")):
            raise HostError("RUNTIME_REQUEST_BINDING", 409, "只读回执不能夹带新的机械结果。", request_id=request_id)
        receipt = proposal.get("receipt")
        payload = {"kind": kind, "action_id": receipt["action_id"] if receipt else None,
                   "status": receipt["status"] if receipt else None,
                   "outcome": copy.deepcopy(receipt["outcome"]) if receipt else None,
                   "runtime_revision": runtime["revision"],
                   "runtime_events": len(proposal.get("events") or [])}
        if kind == "combat_start":
            payload.update({"combat_id": runtime["combat"]["combat_id"],
                            "participants": [p["entity_id"] for p in runtime["combat"]["participants"]],
                            "content_pin": record["content_pin"]})
            if module_encounter is not None:
                payload['module_encounter'] = copy.deepcopy(module_encounter)
            if encounter_confirmation is not None:
                payload.update(copy.deepcopy(encounter_confirmation))
            if begin_clock is not None:
                payload.update(self.play.begin_clock_binding(begin_clock))
                extra_drafts = list(extra_drafts or []) + list(begin_clock['drafts'])
        work = copy.deepcopy(s.state)
        work["combat_runtime"]["state"] = runtime
        if (record.get("execution_profile") == "common.dual_space.v3"
                and record["state"]["combat"]["phase"] == "ended"
                and any((row.get("payload") or {}).get("type") in
                        ("round_read_choice", "round_read_acknowledged") for row in proposal.get("events") or [])):
            # World transfer retains the original terminal transaction source.
            # Later prose/read receipts update only the current presentation.
            archive = work.setdefault("combat_runtime_archive", {})
            archive.setdefault(record["combat_id"], copy.deepcopy(record))
        timed = None
        if kind not in ('combat_start', 'request_noop', 'narrative'):
            timed = self.play.runtime_time(s, record, proposal, request_id,
                self._runtime_executor(s, pack), pack)
        if timed is not None:
            work = timed['state']
            payload.update(timed['payload'])
            extra_drafts = list(extra_drafts or []) + timed['drafts']
        if work["combat_runtime"]["runtime_version"] == "1.1.0":
            work["combat_runtime"]["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
        ledger = work["combat_runtime"].get("resource_ledger")
        if (timed is None and ledger is not None and runtime["combat"]["phase"] == "ended"
                and ledger.get("written_back") is None
                and not (record.get("execution_profile") == "common.dual_space.v3"
                         and record["state"]["combat"]["phase"] == "ended")):
            # The live party is the next authority after combat; this is the one
            # explicit write-back of slots/bardic/reaction spend.  Short/long
            # rest restoration stays in the old engine and is not changed here.
            ledger["written_back"] = self._runtime_selected_bridge(s, pack).write_back_resources(runtime, work, ledger)
        event_id = event_id or ev.new_ulid()
        if record.get('execution_profile') in ('common.dual_space.v2', 'common.dual_space.v3'):
            self.runtime_intents.attach_proposal(s, work, proposal, request_id, event_id)
        self.runtime_requests.attach_commit(s, work, payload, event_id, request_id, kind,
                                            bridge.receipt_summary(receipt))
        runtime_draft = ev.draft("combat.runtime", payload, source="engine",
            causation_id=(encounter_confirmation or {}).get('proposal_event_id'))
        runtime_draft["event_id"] = event_id
        s.state = work
        envs = self._commit(s, list(extra_drafts or []) + [runtime_draft] + list(tail_drafts or []),
                            request_id=request_id, state_changed=True, beat_id=beat_id)
        self.runtime_requests.sync_committed(s)
        self.log.info("runtime %s request_id=%s action=%s status=%s revision=%d",
                      kind, request_id, payload["action_id"], payload["status"], runtime["revision"])
        if self.narrator is not None and kind != "request_noop":
            if (kind not in ('combat_start', 'narrative') and runtime["combat"]["phase"] != "ended"
                    and record.get('execution_profile') in ('common.dual_space.v2', 'common.dual_space.v3')):
                self.runtime_intents.after_change(s, event_id)
            self.narrator.on_runtime_change(s)
        return envs

    def _runtime_settle_hooks(self, s, request_id):
        """起点效果根逐个提交；反应窗打开时停在该待答根，不越过执行器。"""
        bridge, _, _ = self._runtime_modules()
        if (bridge.record(s.state) or {}).get('runtime_version') in ('2.1.0', '2.2.0'):
            current = self._runtime_record(s)
            if not current['state']['pending_turn_hooks']:
                return []
        record, pack = self._runtime_pack(s)
        out = self._runtime_executor(s, pack).settle_hooks(record["state"], pack, bridge.provider(self))
        for index, proposal in enumerate(out["proposals"]):
            self._runtime_commit_proposal(s, proposal, "%s:hook:%d" % (request_id, index), "turn_start_hook")
        return out["proposals"]

    def _runtime_end_combat_locked(self, s, reason, request_id):
        """普通战斗收束的唯一实现（runtime_end_combat 与 advance 共用，调用方持锁）。"""
        bridge, RuntimeRule, BudgetError = self._runtime_modules()
        record, pack = self._runtime_pack(s)
        self.play.combat_clock_preflight(s, request_id)
        proposal = self._runtime_executor(s, pack).end_combat(record["state"], pack, reason, request_id)
        self._runtime_commit_proposal(s, proposal, request_id, "combat_end")
        self.play.consume_battle_result(s)
        return proposal

    def _runtime_settle_outcome(self, s, request_id):
        """敌人全倒 / 我方全倒时自动收束；等待反应根时不越过执行器。"""
        bridge, _, _ = self._runtime_modules()
        record, pack = self._runtime_pack(s)
        state = record["state"]
        if state["combat"]["phase"] == "ended" or state["combat"]["pending_root_action_id"] is not None:
            return None
        reason = self._runtime_selected_bridge(s, pack).battle_outcome(state)
        if reason is None:
            return None
        commit_id = request_id + ":outcome"
        self._runtime_end_combat_locked(s, reason, commit_id)
        return {"reason": reason, "request_id": commit_id}

    def _runtime_view(self, s, observer=None):
        """内部视图：observer 只能由宿主/探针指名，HTTP 永不透传客户端 observer。"""
        bridge, _, _ = self._runtime_modules()
        if (bridge.record(s.state) or {}).get('runtime_version') in ('2.1.0', '2.2.0'):
            from .runtime_bindings import public_view
            return public_view(s, observer)
        record, pack = self._runtime_pack(s)
        selected = self._runtime_selected_bridge(s, pack)
        obs = selected.observer(s.state, observer, pack=pack) if selected is not bridge else bridge.observer(s.state, observer)
        names = (record.get("resource_ledger") or {}).get("party") or {}
        return selected.view(record["state"], obs, pack=pack, names=names)

    @_runtime_operation
    def runtime_options(self, scope):
        with self.lock:
            s = self._require_game()
            from . import runtime_encounters
            runtime_encounters.validate_read_scope(s, scope)
            from .combat_runtime.common import RuntimeRule
            from .combat_rules.bp_b.resources import BudgetError
            try:
                return runtime_encounters.options(self, s)
            except (RuntimeRule, BudgetError) as exc:
                self._runtime_rule_error(exc, None)

    def _bind_runtime_party_control(self, s, built):
        """Replace the v3 fixed-name controller guess with saved per-member control."""
        from . import party_control
        source = s.state.get("party_source") or {}
        members = source.get("members") or {}
        if not members or not isinstance(built, dict):
            return built
        state = built.get("state") or {}
        combat = state.get("combat") or {}
        participants = combat.get("participants")
        if not isinstance(participants, list):
            return built
        links = built.get("party_links") or {}
        party = s.state.get("party") or {}
        for participant in participants:
            aid = participant.get("entity_id")
            name = links.get(aid)
            if name is None:
                continue
            unit = party.get(name) or {}
            row = members.get(aid) or {}
            mode = (row.get("control") or {}).get("mode") or unit.get("controller") or (
                "human" if name == party_control.PLAYER_NAME else "autonomous")
            participant["controller"] = party_control.v3_controller(mode)
        selected = combat.get("selected_actor_id")
        if selected is not None:
            control = next((row.get("controller") for row in participants
                            if row.get("entity_id") == selected), "autonomous_player")
            combat["selection_authority"] = "player" if control == "player" else "engine"
        built["participants"] = copy.deepcopy(participants)
        return built

    @_runtime_operation
    def runtime_begin(self, body, *, _defer_intents=False):
        """开局：显式钉运行版本，从当前 party 与真实 statblock 建运行态；一次提交是开战事件。"""
        with self.lock:
            s = self._require_game()
            request_id = self._require_request_id(body)
            cached = self._cached(s, request_id)
            if cached is not None:
                return cached
            from . import runtime_encounters
            if body.get("selection") == runtime_encounters.THEATER_SELECTION:
                _, proposed = runtime_encounters.resolve_theater(self, s, body)
                if proposed is not None and self.narrator is not None:
                    confirm = {"proposal_id": proposed["payload"]["proposal_id"], "choice": "begin"}
                    result = self.input_event({"request_id": request_id, "kind": "confirm", "confirms": confirm})
                    return {**result, "view": engine_ops.combat_view(s.state, revision=s.revision)}
                response = self.run_engine_op(s, "combat/begin", {"encounter_id": body.get("encounter_id")},
                                              request_id=request_id)
                response["view"] = engine_ops.combat_view(s.state, revision=s.revision)
                self._remember(s, request_id, response)
                return response
            self.world_actions.pending.require_idle(s)
            self._runtime_external_scope(s, body)
            bridge, RuntimeRule, BudgetError = self._runtime_modules()
            record = bridge.record(s.state)
            if record is not None:
                if record.get("begin_request_id") == request_id:
                    return self._runtime_remember(s, request_id, {
                        "ok": True, "request_id": request_id, "replayed": True,
                        "combat_id": record["combat_id"], "content_pin": record["content_pin"],
                        "runtime_version": record["runtime_version"], "host_revision": s.revision,
                        "view": self._runtime_view(s)})
                if (record.get('execution_profile') == 'common.dual_space.v3'
                        and (record.get('state') or {}).get('combat', {}).get('phase') == 'ended'
                        and s.state.get('common_world') is not None and 'selection' in body):
                    return self._runtime_next_begin(s, body, defer_intents=_defer_intents)
                raise HostError("RUNTIME_COMBAT_EXISTS", 409,
                                "这一局已有运行战斗记录；同局再开战留给 K5/K6 的持久世界流程",
                                request_id=request_id)
            declaration = None
            if record is None and s.state.get('common_world') is not None and 'selection' in body:
                return self._runtime_next_begin(s, body, defer_intents=_defer_intents)
            try:
                encounter_proposal = None
                scene_id = (s.scene or {}).get("scene_id") or "combat.arena"
                if "selection" in body:
                    from . import runtime_encounters
                    source, selected = runtime_encounters.resolve(self, s, body)
                    encounter_proposal = runtime_encounters.proposal_event(self, s, body)
                    if encounter_proposal is not None:
                        if self.director_v2 is not None:
                            try:
                                self.director_v2.before_input(s, body)
                            except HostError as exc:
                                exc.extra['not_started'] = True
                                raise
                        if self.narrator is not None and self.narrator.busy():
                            raise HostError('BEAT_IN_PROGRESS', 409, '上一拍仍在处理中；本次尚未开战。',
                                            request_id=request_id, not_started=True)
                    if (selected.descriptor['runtime_version'] in ('2.1.0', '2.2.0')
                            and (s.state.get('campaign') or {}).get('module_id') == 'stormwreck'):
                        declaration = self.play.begin_clock_preflight(s, body)
                    begin_impl = selected.bridge.begin if selected.descriptor["runtime_version"] in ("2.1.0", "2.2.0") else bridge.begin
                    selected_pack = {"pack": selected.pack} if selected.descriptor["runtime_version"] in ("2.1.0", "2.2.0") else {}
                    built = begin_impl(s.state, request_id=request_id, game_id=s.game_id,
                        branch_id=s.branch_id, scene_id=scene_id, provider=bridge.provider(self),
                        selection=source["selection"], **selected_pack, **source["begin"])
                else:
                    from . import runtime_encounters
                    runtime_encounters.proposal_event(self, s, body)
                    bridge.installation()
                    scenario_id = body.get("scenario_id")
                    if scenario_id is not None and not getattr(self, "runtime_training_scenarios_enabled", False):
                        raise HostError("TRAINING_SCENARIO_DISABLED", 409,
                                        "已勘查地图只由隔离训练宿主准备，不能在剧情局自动揭示", request_id=request_id)
                    built = bridge.begin(s.state, request_id=request_id, game_id=s.game_id,
                                         branch_id=s.branch_id, scene_id=scene_id,
                                         provider=bridge.provider(self), enemies=body.get("enemies"),
                                         positions=body.get("positions"), include_party=body.get("party"),
                                         equipment=body.get("equipment"), scenario_id=scenario_id)
            except (RuntimeRule, BudgetError) as exc:
                self._runtime_rule_error(exc, request_id)
            self._bind_runtime_party_control(s, built)
            record = bridge.make_record(built)
            begin_clock = self.play.prepare_begin_clock(s, body, record, declaration) if declaration is not None else None
            work = copy.deepcopy(begin_clock['state'] if begin_clock is not None else s.state)
            work["combat_runtime"] = record
            s.state = work
            if "selection" in body:
                from .runtime_bindings import prime
                prime(s, selected)
            extra_drafts, tail_drafts, confirmation, confirmation_beat = [], [], None, None
            if encounter_proposal is not None:
                confirmation_event_id = ev.new_ulid()
                proposal_id = encounter_proposal['payload']['proposal_id']
                confirmation = {'proposal_id': proposal_id,
                    'proposal_event_id': encounter_proposal['event_id'],
                    'confirmation_event_id': confirmation_event_id}
                confirmation_beat = s.next_id('b')
                s.meta['current_beat'] = confirmation_beat
                player_draft = ev.draft('player.action', {'text': None, 'kind': 'confirm', 'addressed_to': None,
                    'confirms': {'proposal_id': proposal_id, 'choice': 'begin'}, 'engine_request': None},
                    source='player', causation_id=encounter_proposal['event_id'])
                player_draft['event_id'] = confirmation_event_id
                extra_drafts.append(player_draft)
                tail_drafts.append(ev.draft('await.input', {'reason': 'check_or_engine',
                    'detail': '共同战斗已开始，请按当前战斗状态继续。', 'awaiting': 'ada',
                    'ui_state': 'awaiting_input', 'derived_by': 'host', 'runtime_combat_id': record['combat_id']},
                    source='narrator', causation_id=confirmation_event_id))
            self._runtime_commit_proposal(s, {"state": built["state"], "events": [], "receipt": None},
                                          request_id, "combat_start", begin_clock=begin_clock,
                                          extra_drafts=extra_drafts, tail_drafts=tail_drafts,
                                          beat_id=confirmation_beat, encounter_confirmation=confirmation)
            # The mechanical start is already authoritative. A derived choice
            # failure cannot report it as uncommitted or replay initiative.
            try:
                if not _defer_intents: self.runtime_intents.on_begin(s, request_id)
            except Exception:
                self.log.exception('companion opening needs explicit continuation request=%s', request_id)
            response = {"ok": True, "request_id": request_id, "replayed": False,
                        "combat_id": built["combat_id"], "content_pin": built["content_pin"],
                        "runtime_version": built["runtime_version"], "host_revision": s.revision,
                        "view": self._runtime_view(s)}
            return self._runtime_remember(s, request_id, response)

    def _runtime_next_begin(self, s, body, *, defer_intents=False):
        from . import runtime_encounters
        from .runtime_bindings import prime
        self._runtime_guard_terminal_read(s)
        request_id = body['request_id']; router, RuntimeRule, BudgetError = self._runtime_modules()
        self.runtime_intents.require_decision_resolved(s)
        if self.narrator is not None and self.narrator.busy():
            raise HostError('BEAT_IN_PROGRESS', 409, '上一项本人回应仍在进行，请先等待或取消。', request_id=request_id)
        try:
            source, selected = runtime_encounters.resolve(self, s, body)
            if source.get('author_fixture_id') is not None:
                built = selected.bridge.prepare_contact_begin(s.state, selected.pack,
                    scope={'game_id': s.game_id, 'branch_id': s.branch_id, 'scene_id': s.scene['scene_id']},
                    request_id=request_id, fixture_id=source['author_fixture_id'], provider=router.provider(self))
                if s.state.get('combat_runtime') is not None:
                    raise HostError('AUTHOR_SOURCE_USED', 409, '初始作者接触样本已经进入过真实战斗。')
                self._bind_runtime_party_control(s, built)
                work = copy.deepcopy(s.state); work['combat_runtime'] = router.make_record(built); s.state = work
                prime(s, selected)
                self._runtime_commit_proposal(s, {'state': built['state'], 'events': [], 'receipt': None},
                    request_id, 'combat_start')
                try:
                    if not defer_intents: self.runtime_intents.on_begin(s, request_id)
                except Exception:
                    self.log.exception('companion author contact opening needs explicit consideration request=%s', request_id)
                return self._runtime_remember(s, request_id, {'ok': True, 'request_id': request_id, 'replayed': False,
                    'combat_id': built['combat_id'], 'content_pin': built['content_pin'], 'runtime_version': built['runtime_version'],
                    'host_revision': s.revision, 'view': self._runtime_view(s)})
            controlled = source.get('next_begin_source')
            if controlled is None:
                raise HostError('RUNTIME_ENCOUNTER_UNAVAILABLE', 409, '当前场景缺少实际下一场战斗来源。', request_id=request_id)
            self.play.begin_clock_preflight(s, body)
            b = self.play._lib(); authority = self.play._authority(s, b)
            next_begin = selected.bridge.prepare_next_begin(s.state, selected.pack,
                scope={'game_id': s.game_id, 'branch_id': s.branch_id, 'scene_id': s.scene['scene_id']},
                request_id=request_id, selection=controlled['selection'], encounter=controlled['encounter'],
                spatial_source=controlled['spatial_source'], provider=router.provider(self))
            begin_event_id = ev.new_ulid()
            linked = self.play._call(b, 'propose_encounter_begin', s.state, authority,
                pending_id=controlled['module_encounter']['id'], begin_proposal=next_begin,
                begin_event_id=begin_event_id, request_id=request_id, module_encounter=controlled['module_encounter'])
            if linked.get('replayed') or next_begin.get('replayed'):
                raise HostError('RESULT_UNCONFIRMED', 409, '原开战结果需要查询，不借旧提议重复开战。', request_id=request_id)
            s.state = linked['state']; prime(s, selected)
            built = next_begin['built']
            self._bind_runtime_party_control(s, built)
            self._runtime_commit_proposal(s, {'state': built['state'], 'events': [], 'receipt': None},
                request_id, 'combat_start', extra_drafts=list(next_begin['drafts']) + list(linked['drafts']),
                event_id=begin_event_id, module_encounter=linked['module_encounter'])
        except (RuntimeRule, BudgetError) as exc:
            self._runtime_rule_error(exc, request_id)
        try:
            if not defer_intents: self.runtime_intents.on_begin(s, request_id)
        except Exception:
            self.log.exception('companion next opening needs explicit continuation request=%s', request_id)
        response = {'ok': True, 'request_id': request_id, 'replayed': False,
            'combat_id': built['combat_id'], 'content_pin': built['content_pin'], 'runtime_version': built['runtime_version'],
            'archived_combat_id': next_begin['archived_combat_id'], 'host_revision': s.revision, 'view': self._runtime_view(s)}
        return self._runtime_remember(s, request_id, response)

    @_runtime_operation
    def runtime_view(self, observer=None):
        """公共读取：没有运行记录回 409 NO_RUNTIME_COMBAT；observer 仅供宿主内部探针。

        HTTP 面不向客户端开放 observer（见 app.py），所以这里默认始终是 Ada 席位。
        """
        with self.lock:
            s = self._require_game()
            bridge, RuntimeRule, BudgetError = self._runtime_modules()
            try:
                record = self._runtime_record(s)
                view = self._runtime_view(s, observer)
            except (RuntimeRule, BudgetError) as exc:
                self._runtime_rule_error(exc, None)
            return {"ok": True, "host_revision": s.revision, "runtime_version": record["runtime_version"],
                    "content_pin": record["content_pin"], "combat_id": record["combat_id"],
                    **{key: record[key] for key in ("execution_profile", "spatial_profile") if key in record},
                    "view": view,
                    **({'companion': self.runtime_intents.status(s)} if record.get('execution_profile') in ('common.dual_space.v2', 'common.dual_space.v3') else {}),
                    **({"request_scope": {"game_id": s.game_id, "branch_id": s.branch_id, "session_id": s.session_id}} if record["runtime_version"] in ("2.1.0", "2.2.0") else {})}

    def runtime_request_status(self, game_id, branch_id, request_id):
        return self.runtime_requests.status(game_id, branch_id, request_id)

    def _companion_entry(self, s, body, *, read=False):
        from .runtime_encounters import validate_scope
        from .runtime_intents import IntentError
        validate_scope(s, body.get('scope'))
        try:
            record, _, _, _, _ = self.runtime_intents._runtime(s, body.get('actor_id'))
            if not read and record['state']['combat']['phase'] == 'ended':
                raise HostError('COMBAT_ENDED', 409, '本场已经结束，原选择可回看。')
            return record
        except IntentError as exc:
            raise HostError(exc.code, 409, exc.detail) from exc

    @_runtime_operation
    def runtime_intent_status(self, scope):
        from .runtime_intents import IntentError
        from .runtime_encounters import validate_scope
        with self.lock:
            s = self._require_game()
            validate_scope(s, dict(scope))
            try:
                return {'ok': True, 'companion': self.runtime_intents.status(s)}
            except IntentError as exc:
                raise HostError(exc.code, 409, exc.detail) from exc

    @_runtime_operation
    def runtime_intent_form(self, body):
        from .runtime_intents import IntentError
        with self.lock:
            s = self._require_game()
            if type(body) is not dict or not {'request_id', 'scope', 'expected_revision'} <= set(body) <= {'request_id', 'scope', 'expected_revision', 'confirm_unknown', 'response_window_id', 'actor_id'}:
                raise HostError('VALIDATION', 422, '请从当前战斗明确发起一次新的考虑。')
            rid = self._require_request_id(body)
            record = self._companion_entry(s, body)
            row = self.runtime_intents._combat_row(s) or {}
            if (self.runtime_intents.window_material_request(s, rid) is not None
                    or any(r['request_id'] == rid for r in row.get('requests', {}).values())):
                raise HostError('REQUEST_REUSE', 409, '原请求号属于另一项已记录操作，请保留原结果。')
            previous_response = self.runtime_intents.response_request(s, rid)
            if previous_response is not None:
                if body.get('response_window_id') != previous_response['window_id']:
                    raise HostError('REQUEST_REUSE', 409, '原考虑不能改绑另一个窗口。')
                try: self.runtime_intents.require_recorded_source(s, previous_response, rid)
                except IntentError as exc: raise HostError(exc.code, 409, exc.detail) from exc
                return {'ok': True, 'request_id': rid, 'replayed': True, 'companion': self.runtime_intents.status(s, body.get('actor_id'))}
            for generation in row.get('generations', {}).values():
                for slot in (generation.get('response_choices') or {}).values():
                    if slot['request_id'] == rid:
                        if body.get('response_window_id') != slot['window']['window_id']:
                            raise HostError('REQUEST_REUSE', 409, '原考虑不能改绑另一个窗口。')
                        return {'ok': True, 'request_id': rid, 'replayed': True, 'companion': self.runtime_intents.status(s, body.get('actor_id'))}
            if any(g['request_id'] == rid for g in row.get('generations', {}).values()):
                return {'ok': True, 'request_id': rid, 'replayed': True, 'companion': self.runtime_intents.status(s, body.get('actor_id'))}
            if type(body['expected_revision']) is not int or body['expected_revision'] != record['state']['revision']:
                raise HostError('REVISION_MISMATCH', 409, '战况已变化，请重新查看后确认。')
            if 'response_window_id' in body:
                window_id = body['response_window_id']
                if not isinstance(window_id, str) or not window_id or len(window_id) > 200:
                    raise HostError('VALIDATION', 422, '请从原窗口重新查看并考虑。')
                try: return self.runtime_intents.form_response(s, rid, window_id, confirm_unknown=body.get('confirm_unknown') is True)
                except IntentError as exc: raise HostError(exc.code, 409, exc.detail) from exc
            status = self.runtime_intents.status(s, body.get('actor_id'))
            if status.get('model_outcome') == 'outcome_unknown' and body.get('confirm_unknown') is not True:
                raise HostError('COMPANION_OUTCOME_UNKNOWN', 409, '原调用结果未知，可能已计费。查询原请求后，可明确另开一次考虑。')
            try:
                return self.runtime_intents.form(s, rid, '明确重新考虑当前局势', actor_id=body.get('actor_id'))
            except IntentError as exc:
                raise HostError(exc.code, 409, exc.detail) from exc

    @_runtime_operation
    def runtime_intent_communicate(self, body):
        from .runtime_intents import IntentError
        with self.lock:
            s = self._require_game()
            required = {'request_id', 'scope', 'expected_revision', 'text', 'tactic'}
            if type(body) is not dict or not required <= set(body) <= required | {'target_id', 'reply_to', 'withdraws_request_id', 'response_window_id', 'actor_id'}:
                raise HostError('VALIDATION', 422, '请保留原话并明确这项沟通的意思。')
            self._require_request_id(body)
            record = self._companion_entry(s, body)
            row = self.runtime_intents._combat_row(s) or {}
            replay = (any(r['request_id'] == body['request_id'] for r in row.get('requests', {}).values())
                      or self.runtime_intents.window_material_request(s, body['request_id']) is not None)
            if not replay and (type(body['expected_revision']) is not int or body['expected_revision'] != record['state']['revision']):
                raise HostError('REVISION_MISMATCH', 409, '战况已变化，请重新查看后送出原话。')
            try:
                return self.runtime_intents.communicate(s, body)
            except IntentError as exc:
                raise HostError(exc.code, 409, exc.detail) from exc

    @_runtime_operation
    def runtime_preview(self, body):
        """只读预览：同一预检/费用入口；非法动作回 legal=false + 原因，不落账。"""
        with self.lock:
            s = self._require_game()
            request_id = self._require_request_id(body)
            self._runtime_external_scope(s, body)
            bridge, RuntimeRule, BudgetError = self._runtime_modules()
            record, pack = self._runtime_pack(s)
            try:
                command = body.get("command") or {}
                if record.get("execution_profile") in ("common.dual_space.v1", "common.dual_space.v2", "common.dual_space.v3"):
                    from .runtime_bindings import selected
                    binding = selected(s, pack)
                else:
                    binding = bridge.resolve_runtime_state(record["state"], pack)
                common = binding.descriptor["execution_profile"] in ("common.dual_space.v1", "common.dual_space.v2", "common.dual_space.v3")
                if common and record.get('spatial_profile') == 'layered_2d.v1' and hasattr(binding.bridge, 'resolve_command'):
                    resolved, supports = binding.bridge.resolve_command(record['state'], pack, command)
                else:
                    resolved, supports = (command, []) if common else binding.bridge.resolve_command(record["state"], command)
                preview, feedback = self._runtime_executor(s, pack).preview_with_feedback(record["state"], pack,
                    command if supports else resolved, request_id,
                    binding.bridge.observer(s.state, pack=pack) if common else bridge.observer(s.state), unresolved=bool(supports))
                summary = None
                if not common:
                    from .combat_runtime.scene_interactions import action_summary
                    summary = action_summary(record["state"], resolved, preview, pack) if resolved is not None else None
                elif record.get('spatial_profile') == 'layered_2d.v1' and resolved is not None:
                    from .combat_runtime.scene_interactions import action_summary
                    from .combat_common_v3.map_actions import view as map_view
                    summary = action_summary(map_view(record['state'], pack), resolved, preview, pack)
            except (RuntimeRule, BudgetError) as exc:
                self._runtime_rule_error(exc, request_id)
            return {"ok": True, "request_id": request_id, "host_revision": s.revision,
                    "runtime_revision": record["state"]["revision"], "preview": preview,
                    "resolved_command": resolved, "supports": supports,
                    "action_summary": summary, "preview_feedback": feedback}

    @_runtime_operation
    def _runtime_commit(self, body, *, end_turn=False, _authority='player'):
        with self.lock:
            s = self._require_game()
            request_id = self._require_request_id(body)
            self._runtime_external_scope(s, body)
            cached = self._cached(s, request_id)
            if cached is not None:
                return cached
            if (s.state.get('combat_runtime') or {}).get('execution_profile') in ('common.dual_space.v2', 'common.dual_space.v3'):
                self.runtime_intents.require_decision_resolved(s)
            bridge, RuntimeRule, BudgetError = self._runtime_modules()
            record, pack = self._runtime_pack(s)
            if "expected_revision" in body:
                expected = body["expected_revision"]
                if type(expected) is not int:
                    raise HostError("VALIDATION", 422, "expected_revision 必须是整数", request_id=request_id)
                if expected != record["state"]["revision"]:
                    raise HostError("REVISION_MISMATCH", 409,
                                    f"expected_revision={expected}，当前运行修订 {record['state']['revision']}",
                                    request_id=request_id, revision=record["state"]["revision"])
            if end_turn:
                self.play.combat_clock_preflight(s, request_id)
            try:
                if end_turn:
                    proposal = self._runtime_executor(s, pack).end_turn(record["state"], pack, request_id, bridge.provider(self),
                                               actor_id=body.get("actor_id"))
                else:
                    proposal = self._runtime_executor(s, pack).commit(record["state"], pack, body.get("command") or {},
                                             request_id, bridge.provider(self), **({'authority': _authority} if _authority != 'player' else {}))
            except (RuntimeRule, BudgetError) as exc:
                self._runtime_rule_error(exc, request_id)
            self._runtime_commit_proposal(s, proposal, request_id, "action")
            self._runtime_settle_hooks(s, request_id)
            ended = self._runtime_settle_outcome(s, request_id)
            record = self._runtime_record(s)
            response = {"ok": True, "request_id": request_id, "replayed": bool(proposal.get("replayed")),
                        "noop": bool(proposal.get("noop")),
                        "receipt": bridge.receipt_summary(proposal.get("receipt")),
                        "combat_ended": ended,
                        "runtime_revision": record["state"]["revision"], "host_revision": s.revision,
                        "view": self._runtime_view(s)}
            return self._runtime_remember(s, request_id, response)

    def runtime_commit(self, body):
        return self._runtime_commit(body)

    def runtime_end_turn(self, body):
        return self._runtime_commit(body, end_turn=True)

    @_runtime_operation
    def runtime_response(self, body):
        with self.lock:
            s = self._require_game()
            request_id = self._require_request_id(body)
            self._runtime_external_scope(s, body)
            cached = self._cached(s, request_id)
            if cached is not None:
                return cached
            bridge, RuntimeRule, BudgetError = self._runtime_modules()
            record, pack = self._runtime_pack(s)
            try:
                proposal = self._runtime_executor(s, pack).response(record["state"], pack, body.get("response") or {},
                                           request_id, bridge.provider(self))
            except (RuntimeRule, BudgetError) as exc:
                self._runtime_rule_error(exc, request_id)
            self._runtime_commit_proposal(s, proposal, request_id, "reaction_response")
            self._runtime_settle_hooks(s, request_id)
            # 原动作继续后可能开出只属于自主/敌方席位的后续窗口；它们不画给玩家，
            # 由下一次受控推进的宿主循环统一处理（runtime_advance）。
            ended = self._runtime_settle_outcome(s, request_id)
            record = self._runtime_record(s)
            response = {"ok": True, "request_id": request_id, "replayed": bool(proposal.get("replayed")),
                        "receipt": bridge.receipt_summary(proposal.get("receipt")),
                        "response_receipt": None if proposal.get("response_receipt") is None else {
                            "response_id": proposal["response_receipt"]["response"]["response_id"],
                            "status": proposal["response_receipt"]["status"]},
                        "combat_ended": ended,
                        "runtime_revision": record["state"]["revision"], "host_revision": s.revision,
                        "view": self._runtime_view(s)}
            return self._runtime_remember(s, request_id, response)

    @_runtime_operation
    def runtime_advance(self, body):
        """受控推进（K3-B4）：客户端只给 request_id / expected_revision。

        宿主按当前席位用角色原意图及普通敌方策略推进，处理产生的非玩家反应窗，
        停在玩家回合 / 玩家反应窗 / 轮末阅读门 / 战斗结束。战斗收束走同一
        `bridge.end_combat` + 正常提交；不新增 K6 战术，也不接受前端动作清单。
        """
        with self.lock:
            s = self._require_game()
            request_id = self._require_request_id(body)
            self._runtime_external_scope(s, body)
            extra = set(body) - ({"request_id", "expected_revision", "scope", "continuation_from"} if (s.state.get("combat_runtime") or {}).get("runtime_version") in ("2.1.0", "2.2.0") else {"request_id", "expected_revision"})
            if extra:
                raise HostError("VALIDATION", 422, "推进只接受 request_id / expected_revision",
                                request_id=request_id, unexpected=sorted(extra))
            cached = self._cached(s, request_id)
            if cached is not None:
                return cached
            if (s.state.get('combat_runtime') or {}).get('execution_profile') in ('common.dual_space.v2', 'common.dual_space.v3'):
                self.runtime_intents.require_decision_resolved(s)
            if 'continuation_from' in body:
                previous = body['continuation_from']
                if not isinstance(previous, str) or not previous or previous == request_id:
                    raise HostError('VALIDATION', 422, '续行需要原段确认，请重新查看。')
                self.runtime_requests.require_successor(s, previous, body.get('expected_revision'))
            bridge, RuntimeRule, BudgetError = self._runtime_modules()
            try:
                record, pack = self._runtime_pack(s)
            except (RuntimeRule, BudgetError) as exc:
                self._runtime_rule_error(exc, request_id)
            expected = body.get("expected_revision")
            if expected is not None:
                try:
                    expected = int(expected)
                except (TypeError, ValueError):
                    raise HostError("VALIDATION", 422, "expected_revision 必须是整数", request_id=request_id)
                if expected != record["state"]["revision"]:
                    raise HostError("REVISION_MISMATCH", 409,
                                    f"expected_revision={expected}，当前运行修订 {record['state']['revision']}",
                                    request_id=request_id, revision=record["state"]["revision"])
            self.play.combat_clock_preflight(s, request_id)
            provider = bridge.provider(self)
            committed_steps = []
            companion_responses = []
            class AutomaticBoundary(Exception):
                """A normal Host return point after the real mechanical turn."""
                def __init__(self, reason): self.reason = reason

            def current():
                return self._runtime_record(s)["state"]

            def commit(proposal, index):
                commit_id = "%s:advance:%d" % (request_id, index)
                before_windows = s.state['combat_runtime']['state']['windows'] if s.state['combat_runtime'].get('runtime_version') in ('2.1.0', '2.2.0') else {}
                companion_id = next((aid for aid, name in (s.state['combat_runtime'].get('resource_ledger') or {}).get('party', {}).items() if name == 'Leon'), None)
                for wid, window in proposal['state'].get('windows', {}).items():
                    previous = before_windows.get(wid)
                    actual_response = window.get('selected_response') or {}
                    if (previous and previous['status'] == 'open' and window['status'] == 'closed'
                            and actual_response.get('responder_id') == companion_id):
                        option = next((o for responder in previous['responders'] for o in responder['options']
                                       if o['option_id'] == actual_response.get('option_id')), None)
                        companion_responses.append({'responder_id': companion_id, 'decision': actual_response['decision'],
                            'name': pack.definition(option['definition_id'])['display_name'] if option else '本次回应', 'window_id': wid})
                self._runtime_commit_proposal(s, proposal, commit_id, "autonomous_action")
                self._runtime_settle_hooks(s, commit_id)
                receipt = proposal.get('receipt')
                if receipt is None or receipt.get('status') != 'completed': return
                after = self._runtime_record(s)
                command = (after['state']['command_records'].get(receipt['intent']['request_id']) or {}).get('command') or {}
                if not any(row['action_id'] == receipt['action_id'] for row in committed_steps):
                    committed_steps.append({'kind': command.get('action'), 'actor_id': receipt['intent']['actor_id'], 'action_id': receipt['action_id']})
                if (after.get('runtime_version') not in ('2.1.0', '2.2.0') or after['state']['combat']['phase'] != 'active_turn'
                        or after['state']['combat']['pending_root_action_id'] is not None or after['state']['pending_turn_hooks']): return
                seat = next(p['controller'] for p in after['state']['combat']['participants'] if p['entity_id'] == receipt['intent']['actor_id'])
                if seat not in ('autonomous_player', 'hostile_ai'): return
                # Do not use a transport boundary to refresh a turn or budget.
                # Each return follows an actual completed mechanical action.
                raise AutomaticBoundary('automatic_turn_completed' if command.get('action') == 'end_turn' else 'automatic_step_completed')

            try:
                state = record["state"]
                if state["pending_turn_hooks"] and state["combat"]["pending_root_action_id"] is None:
                    self._runtime_settle_hooks(s, request_id)
                autonomous = {}
                if record.get("runtime_version") in ("2.1.0", "2.2.0"):
                    producer = self.runtime_autonomous_intent_source
                    autonomous["autonomous_intent"] = ((lambda state, actor: producer(copy.deepcopy(state), actor))
                        if callable(producer) else lambda state, actor: self.runtime_intents.next_command(s, state, actor))
                    autonomous['response_decider'] = lambda public, offered: self.runtime_intents.choose_response(s, public, offered)
                out = self._runtime_executor(s, pack).advance(record["state"], pack, provider, request_id, current=current, commit=commit, **autonomous)
            except AutomaticBoundary as boundary:
                # All authority/hook commits above finished. This is a normal
                # return, not a transport failure or a deferred automatic POST.
                out = {'state': current(), 'stop': boundary.reason,
                    'steps': [{k: row[k] for k in ('kind', 'actor_id')} for row in committed_steps], 'reactions': companion_responses}
            except (RuntimeRule, BudgetError) as exc:
                self._runtime_rule_error(exc, request_id)
            ended = self._runtime_settle_outcome(s, request_id)
            if companion_responses and out['reactions'] is not companion_responses:
                responders = {row['responder_id'] for row in companion_responses}
                out['reactions'] = [row for row in out['reactions'] if row['responder_id'] not in responders] + companion_responses
            record = self._runtime_record(s)
            response = {"ok": True, "request_id": request_id, "replayed": False,
                        "noop": not out["steps"] and not out["reactions"] and ended is None,
                        "stopped_reason": out["stop"], "steps": out["steps"],
                        "autonomous_reactions": out["reactions"], "combat_ended": ended,
                        "runtime_revision": record["state"]["revision"], "host_revision": s.revision,
                        "view": self._runtime_view(s)}
            return self._runtime_remember(s, request_id, response)

    @_runtime_operation
    def runtime_autonomous_response(self, body):
        """宿主内部：只替 `autonomous_player` 席位回应当前反应窗（不挂 HTTP 路由）。

        玩家入口 `/combat/runtime/response` 仍以 player 权限调用，不能声明 engine；
        这里由宿主自己用 engine 权限回应，复用同一 respond/提交/保存/幂等。
        最小策略（不扩 K6）：只接受窗口已报价的防御性反应（如诡谲闪避），否则拒绝。
        窗口关闭后重复调用返回 noop，不重掷、不重复扣费。"""
        with self.lock:
            s = self._require_game()
            request_id = self._require_request_id(body)
            cached = self._cached(s, request_id)
            if cached is not None:
                return cached
            bridge, RuntimeRule, BudgetError = self._runtime_modules()
            record, pack = self._runtime_pack(s)
            try:
                kwargs = ({'response_decider': lambda public, offered: self.runtime_intents.choose_response(s, public, offered)}
                          if record.get('runtime_version') in ('2.1.0', '2.2.0') else {})
                out = self._runtime_executor(s, pack).autonomous_response(record["state"], pack, bridge.provider(self), **kwargs)
            except (RuntimeRule, BudgetError) as exc:
                self._runtime_rule_error(exc, request_id)
            for index, proposal in enumerate(out["proposals"]):
                commit_id = request_id if index == 0 else "%s:auto:%d" % (request_id, index)
                self._runtime_commit_proposal(s, proposal, commit_id, "reaction_response")
            if out["proposals"]:
                self._runtime_settle_hooks(s, request_id)
            record = self._runtime_record(s)
            last = out["proposals"][-1] if out["proposals"] else None
            response = {"ok": True, "request_id": request_id, "noop": not out["proposals"],
                        "choices": copy.deepcopy(out["choices"]),
                        "receipt": bridge.receipt_summary(last.get("receipt")) if last else None,
                        "response_receipt": None if last is None else {
                            "response_id": last["response_receipt"]["response"]["response_id"],
                            "status": last["response_receipt"]["status"],
                            "paid_costs": copy.deepcopy(last["response_receipt"]["paid_costs"])},
                        "pending": bool(record["state"]["combat"]["pending_root_action_id"]),
                        "runtime_revision": record["state"]["revision"], "host_revision": s.revision,
                        "view": self._runtime_view(s)}
            return self._runtime_remember(s, request_id, response)

    @_runtime_operation
    def runtime_control(self, body):
        """玩家侧控制：选人 / 反应策略 / 阅读门（retry + 明确只看记录 + 确认）。"""
        with self.lock:
            s = self._require_game()
            request_id = self._require_request_id(body)
            self._runtime_external_scope(s, body)
            cached = self._cached(s, request_id)
            if cached is not None:
                return cached
            if ((s.state.get('combat_runtime') or {}).get('execution_profile') in ('common.dual_space.v2', 'common.dual_space.v3')
                    and (s.state.get('combat_runtime') or {}).get('state', {}).get('combat', {}).get('phase') != 'ended'
                    and body.get('operation') in ('ack_round', 'choose_log_only', 'retry_narrative')):
                self.runtime_intents.require_decision_resolved(s)
                if self.runtime_intents.blocking(s):
                    raise HostError('COMPANION_CHOICE_PENDING', 409, '原同伴选择尚未解决；先查回或明确重新考虑，再继续阅读确认。')
            bridge, RuntimeRule, BudgetError = self._runtime_modules()
            record, pack = self._runtime_pack(s)
            try:
                request = {key: value for key, value in body.items() if key not in ("request_id", "scope")} if record.get("execution_profile") in ("common.dual_space.v1", "common.dual_space.v2", "common.dual_space.v3") else body
                proposal = self._runtime_executor(s, pack).control(record["state"], pack, request, request_id,
                    **({'provider': bridge.provider(self)} if record.get('execution_profile') == 'common.dual_space.v3' else {}))
            except (RuntimeRule, BudgetError) as exc:
                self._runtime_rule_error(exc, request_id)
            self._runtime_commit_proposal(s, proposal, request_id, "control")
            self._runtime_settle_hooks(s, request_id)
            record = self._runtime_record(s)
            response = {"ok": True, "request_id": request_id, "replayed": bool(proposal.get("replayed")),
                        "result": copy.deepcopy(proposal.get("result")),
                        "runtime_revision": record["state"]["revision"], "host_revision": s.revision,
                        "view": self._runtime_view(s)}
            return self._runtime_remember(s, request_id, response)

    @_runtime_operation
    def runtime_narrative(self, body):
        """引擎侧叙述事实（narrator 服务调用，不经客户端）：成功 / 失败 / 重试。"""
        with self.lock:
            s = self._require_game()
            request_id = self._require_request_id(body)
            bridge, RuntimeRule, BudgetError = self._runtime_modules()
            record, pack = self._runtime_pack(s)
            try:
                request = {key: value for key, value in body.items() if key not in ("request_id", "scope")} if record.get("execution_profile") in ("common.dual_space.v1", "common.dual_space.v2", "common.dual_space.v3") else body
                proposal = self._runtime_executor(s, pack).narrative(record["state"], pack, request, request_id)
            except (RuntimeRule, BudgetError) as exc:
                self._runtime_rule_error(exc, request_id)
            self._runtime_commit_proposal(s, proposal, request_id, "narrative")
            response = {"ok": True, "request_id": request_id, "replayed": bool(proposal.get("replayed")),
                        "result": copy.deepcopy(proposal.get("result")), "host_revision": s.revision,
                        "view": self._runtime_view(s)}
            return self._runtime_remember(s, request_id, response)

    @_runtime_operation
    def runtime_end_combat(self, body):
        """引擎侧收束运行战斗（叙事/世界流程调用，不经玩家 HTTP 意图）。

        结束提议走同一 `_commit`；`_runtime_commit_proposal` 在那一次里把
        法位/激励/反应已用写回宿主 party，之后旧引擎的短休/长休规则不变。
        """
        with self.lock:
            s = self._require_game()
            request_id = self._require_request_id(body)
            cached = self._cached(s, request_id)
            if cached is not None:
                return cached
            bridge, RuntimeRule, BudgetError = self._runtime_modules()
            try:
                proposal = self._runtime_end_combat_locked(s, body.get("reason") or "manual", request_id)
            except (RuntimeRule, BudgetError) as exc:
                self._runtime_rule_error(exc, request_id)
            record = self._runtime_record(s)
            response = {"ok": True, "request_id": request_id, "replayed": bool(proposal.get("replayed")),
                        "result": copy.deepcopy(proposal.get("result")),
                        "resource_write_back": copy.deepcopy((record.get("resource_ledger") or {}).get("written_back")),
                        "runtime_revision": record["state"]["revision"], "host_revision": s.revision,
                        "view": self._runtime_view(s)}
            return self._runtime_remember(s, request_id, response)

    @_runtime_operation
    def runtime_engine_step(self, body):
        """自主席位的最小驱动（K6 前的服务层夹具）：只跑调用方明确列出的动作。"""
        with self.lock:
            s = self._require_game()
            request_id = self._require_request_id(body)
            bridge, RuntimeRule, BudgetError = self._runtime_modules()
            record, pack = self._runtime_pack(s)
            try:
                out = self._runtime_executor(s, pack).engine_actions(record["state"], pack, bridge.provider(self),
                                            body.get("actions") or [], request_id)
            except (RuntimeRule, BudgetError) as exc:
                self._runtime_rule_error(exc, request_id)
            for index, proposal in enumerate(out["proposals"]):
                self._runtime_commit_proposal(s, proposal, "%s:step:%d" % (request_id, index), "engine_action")
            self._runtime_settle_hooks(s, request_id)
            record = bridge.require_record(s.state)
            proposals = out["proposals"]
            last = proposals[-1] if proposals else None
            response = {"ok": True, "request_id": request_id,
                        "receipt": bridge.receipt_summary(last.get("receipt")) if last else None,
                        "pending": bool(record["state"]["combat"]["pending_root_action_id"]),
                        "runtime_revision": record["state"]["revision"], "host_revision": s.revision,
                        "view": self._runtime_view(s)}
            return self._runtime_remember(s, request_id, response)

    def view_combat(self):
        """GET /view/combat（决策 §13.2，给 BO）：engine_ops.combat_view + 叙述阶段。只读。"""
        with self.lock:
            s = self._require_game()
            out = engine_ops.combat_view(s.state, revision=s.revision)
            busy = bool(self.narrator is not None and self.narrator.busy())
            if not out["active"]:
                phase = "narrating" if busy else "inactive"
            elif busy:
                phase = "narrating"
            elif out["actions"]["available"]:
                phase = "ada_turn"
            else:
                phase = "resolving"
            out.update({"ok": True, "phase": phase, "last_seq": s.last_seq()})
            return out

    def _register_pin(self, s, request_id, pin):
        """Ada 的场合 / 长度开关（契约 2 §3.19）：author 事件，不触发叙述调用；下一拍组包时派生 register 读它。"""
        occ, ln = pin.get("occasion"), pin.get("length")
        if occ is not None and occ not in ("dialogue", "exploration"):
            raise HostError("VALIDATION", 422, "register_pin.occasion 只收 dialogue / exploration 或 null", request_id=request_id)
        if ln is not None and ln not in ("short", "long"):
            raise HostError("VALIDATION", 422, "register_pin.length 只收 short / long 或 null", request_id=request_id)
        envs = self._commit(s, [ev.draft("register.pinned", {"occasion": occ, "length": ln, "lock": bool(pin.get("lock"))},
                                         source="author")], request_id=request_id, state_changed=False)
        response = {"ok": True, "event_id": envs[0]["event_id"], "seq": envs[0]["seq"], "beat_id": envs[0]["beat_id"],
                    "call_id": None, "request_id": request_id}
        self._remember(s, request_id, response)
        return response

    # ── 棒 2：取消 / 重新生成（契约 5 §3.2；契约 2 §6.2）──
    def call_cancel(self, call_id):
        self._require_game()
        if self.narrator is None:
            raise HostError("CALL_NOT_RUNNING", 409, "没有叙述服务", call_id=call_id)
        out = self.narrator.cancel(call_id)
        if out is None:
            raise HostError("CALL_NOT_RUNNING", 409, f"没有正在进行的调用 {call_id}", call_id=call_id)
        return {"ok": True, **out}

    def regenerate(self, body):
        with self.lock:
            s = self._require_game()
            request_id = self._require_request_id(body)
            self._runtime_guard_legacy(s, "请使用战斗阅读面板重试本轮正文")
            if self.narrator is None:
                raise HostError("NOT_IMPLEMENTED", 501, "没有叙述服务", request_id=request_id)
            cached = self._cached(s, request_id)
            if cached is not None:
                return cached
            if not isinstance(body.get("target_event_id"), str):
                raise HostError("VALIDATION", 422, "缺 target_event_id", request_id=request_id)
            response = self.narrator.regenerate(s, body)
            self._remember(s, request_id, response)
            return response

    # ── 读接口 ──
    def events_page(self, branch=None, after_seq=0, limit=200):
        with self.lock:
            s = self._require_game()
            branch = branch or s.branch_id
            if branch not in (s.meta.get("branches") or {}):
                raise HostError("VALIDATION", 422, f"没有这个分支：{branch}")
            limit = max(1, min(int(limit or 200), 1000))
            view = [e for e in s.view(branch) if int(e["seq"]) > int(after_seq or 0)]
            page = view[:limit]
            return {"ok": True, "branch_id": branch, "events": page,
                    "next_after_seq": page[-1]["seq"] if page else int(after_seq or 0),
                    "has_more": len(view) > limit, "revision": s.revision}

    def state_slice(self, scopes):
        with self.lock:
            s = self._require_game()
            bad = [x for x in scopes if x not in engine_ops.SLICE_SCOPES]
            if bad:
                raise HostError("VALIDATION", 422, f"未知 scope：{bad}", allowed=list(engine_ops.SLICE_SCOPES))
            out = engine_ops.state_slice(s.state, scopes or engine_ops.SLICE_SCOPES, revision=s.revision, scene=s.scene)
            if 'clock' in out and (s.state.get('campaign') or {}).get('module_id') == 'stormwreck':
                out['clock'] = self.play.clock(s)
            out["ok"] = True
            out["branch_id"] = s.branch_id
            out["last_seq"] = s.last_seq()
            return out

    # ── 棒 4：临时约束的派生（契约 2 §4）──
    def _constraint_index(self, s):
        """从当前分支视图派生 {constraint_id: {"activated": 事件, "expired": 事件 | None}}；
        被 record.voided 指向（含 cascade）的激活 / 过期事件不算数。"""
        voided = set()
        acts, exps = {}, {}
        for e in s.view():
            t = e.get("type"); p = e.get("payload") or {}
            if t == "record.voided":
                voided.update(p.get("target_ids") or []); voided.update(p.get("cascade") or [])
            elif t == "constraint.activated":
                acts[p.get("constraint_id")] = e
            elif t == "constraint.expired":
                exps.setdefault(p.get("constraint_id"), e)
        out = {}
        for cid, a in acts.items():
            if a["event_id"] in voided:
                continue
            x = exps.get(cid)
            out[cid] = {"activated": a, "expired": None if (x is None or x["event_id"] in voided) else x}
        return out

    def _past_record(self, s, payload, scene_id, location_id):
        """过期后的往事记录（契约 2 §4 `constraint.expired.record`）：带日期、带场景的一句话。"""
        c = payload.get("content") or {}
        subject = payload.get("subject") or ""
        if payload.get("kind") == "author_note":
            text = f"{subject}：{c.get('note') or ''}"
        else:
            text = f"{subject}在这一场的态度：{c.get('attitude') or ''}"
            if c.get("wants"):
                text += f"；想做的：{c.get('wants')}"
        clock = self.play.clock(s) if (s.state.get('campaign') or {}).get('module_id') == 'stormwreck' else engine_ops.state_slice(s.state, ("clock",), revision=s.revision, scene=s.scene).get("clock") or {}
        return {"at": {"day": clock.get("day", 0), "minute": clock.get("minute", 0)}, "ts": ev.now_iso(),
                "scene_id": scene_id, "location_id": location_id, "text": text}

    def _expiry_drafts(self, s, scene_id, location_id, trigger_event_id):
        """scene.left 到达时：scope 指向这一场的 `scene_left` 约束，以及场景外带入、延续进这一场的 `next_scene_left` 约束，各写一条过期。"""
        drafts = []
        for cid, rec in self._constraint_index(s).items():
            if rec["expired"] is not None:
                continue
            p = rec["activated"].get("payload") or {}
            on = (p.get("expires") or {}).get("on")
            if on == "scene_left" and (p.get("scope") or {}).get("scene_id") == scene_id:
                reason = "scene_left"
            elif on == "next_scene_left":
                reason = "next_scene_left"
            else:
                continue
            drafts.append(ev.draft("constraint.expired", {"constraint_id": cid, "reason": reason, "trigger_event_id": trigger_event_id,
                                                           "record": self._past_record(s, p, scene_id, location_id), "derived_by": "host"},
                                   source="engine", causation_id=trigger_event_id))
        return drafts

    def view_constraints(self, include=None):
        """生效约束集合（契约 2 §4）：已激活、未过期、未作废。`include="expired"` 时另附 `expired`：
        过期后的往事，每条 `kind=past_constraint`，带当时那句话、过期原因、`record`（日期、场景、地点、一句话）。"""
        with self.lock:
            s = self._require_game()
            active, expired = [], []
            for cid, rec in self._constraint_index(s).items():
                a = rec["activated"]; p = a.get("payload") or {}
                resolved_subject = self.resolve_constraint_subject(s, a)
                subject_status = ({"status": "resolved", **resolved_subject} if resolved_subject is not None else
                                  {"status": "unknown", "reason": "SUBJECT_BINDING_UNAVAILABLE"})
                if rec["expired"] is None:
                    active.append({"event_id": a["event_id"], "seq": a["seq"], **p, "subject_resolution": subject_status})
                elif include == "expired":
                    x = rec["expired"]; xp = x.get("payload") or {}
                    expired.append({"kind": "past_constraint", "constraint_id": cid, "subject": p.get("subject"),
                                    "constraint_kind": p.get("kind"), "content": p.get("content"), "scope": p.get("scope"),
                                    "source": p.get("source"), "reason": xp.get("reason"), "record": xp.get("record"),
                                    "subject_resolution": subject_status,
                                    "activated_event_id": a["event_id"], "activated_ts": a.get("ts"),
                                    "expired_event_id": x["event_id"], "expired_ts": x.get("ts")})
            out = {"ok": True, "revision": s.revision, "scene_id": (s.scene or {}).get("scene_id"), "constraints": active}
            if include == "expired":
                out["expired"] = expired
            return out

    # ── 棒 4：侧栏带入（契约 5 §3.2 POST /imports；契约 4 §3.5；契约 2 §3.8、§4）──
    IMPORT_INTO = ("constraint", "record")
    IMPORT_PURPOSES = ("attitude_intent", "scene_field", "brief_segment", "record_only")
    CONSTRAINT_KINDS = ("attitude_intent", "scene_field")

    def _subject_actor_roster(self, s):
        """Only actual party members and current scene characters, with refs."""
        raw = engine_ops.state_slice(s.state, ("party", "cast"), revision=s.revision, scene=s.scene)
        rows = [("party:" + row["name"], row["name"]) for row in raw.get("party") or []]
        rows += [("cast:" + row["name"], row["name"]) for row in (raw.get("cast") or {}).get("social") or []]
        return rows

    def _resolve_subject_candidate(self, s, subject, identity, source_branch, symbol_id, saved_binding=None):
        """Resolve explicit source data, never a name prefix or model guess."""
        if not isinstance(subject, str) or not subject:
            return None
        if identity is not None and (not isinstance(identity, dict)
                or not isinstance(identity.get("subject_id"), str) or not identity["subject_id"]
                or set(identity) - {"subject_id", "profile_id"}
                or ("profile_id" in identity and (not isinstance(identity["profile_id"], str) or not identity["profile_id"]))):
            return None
        spirit = getattr(self, 'spirit', None)
        if spirit is not None and identity is not None:
            declared = spirit.subject_binding_candidate(s, subject, identity, source_branch, symbol_id,
                                                        snapshot=saved_binding)
            if declared is not None:
                return declared
            if isinstance(saved_binding, dict) and saved_binding.get('source') == 'spirit.subject_bindings':
                return None
        roster = self._subject_actor_roster(s)
        exact = [(ref, name) for ref, name in roster if name == subject]
        if identity is None and len(exact) == 1:
            actor_ref, name = exact[0]
            return {"actor_name": name, "subject": subject, "binding": {
                "schema": "symbol-game-binding/1", "source": "effective_game_actor", "version": 1,
                "subject_id": None, "actor_ref": actor_ref, "game_id": s.game_id,
                "source_branch_id": source_branch, "symbol_event_id": symbol_id, "mode": "exact"}}
        registry_path = os.path.join(config.REPO_DIR, "party", "spirit-subject-bindings.json")
        try:
            from atomic_io import read_bytes
            raw = read_bytes(registry_path)
            registry = json.loads(raw.decode("utf-8"))
            if (registry.get("schema") != "symbol-game-binding/1" or type(registry.get("version")) is not int
                    or registry["version"] != 1 or not isinstance(registry.get("bindings"), list)):
                return None
            rows = [row for row in registry["bindings"] if isinstance(row, dict)
                    and subject in (row.get("display_names") or [])
                    and (identity is None or (row.get("subject_id") == identity.get("subject_id")
                         and ("profile_id" not in identity or row.get("profile_id") == identity["profile_id"])))]
            if len(rows) != 1:
                return None
            row = rows[0]
            actor_ref = row.get("actor_ref")
            actors = [(ref, name) for ref, name in roster if ref == actor_ref]
            if len(actors) != 1 or sum(name == actors[0][1] for _, name in roster) != 1:
                return None
            # The current default-party contract identifies the built-in card.
            # Custom party specifications/alternate cards need their own explicit
            # registration; a same-named actor alone does not meet this binding.
            if row.get("default_party_only") is not True or s.meta.get("party_spec") is not None:
                return None
            if os.path.normcase(os.path.realpath(self.party_dir())) != os.path.normcase(os.path.realpath(config.PARTY_DIR)):
                return None
            card_file = row.get("card_file")
            if not isinstance(card_file, str) or os.path.basename(card_file) != card_file or ".." in card_file:
                return None
            card_hash = hashlib.sha256(read_bytes(os.path.join(config.PARTY_DIR, card_file))).hexdigest()
            if card_hash != row.get("card_sha256"):
                return None
            binding = {"schema": registry["schema"], "source": "party/spirit-subject-bindings.json",
                "version": registry["version"], "binding_id": row.get("binding_id"),
                "subject_id": row.get("subject_id"), "profile_id": row.get("profile_id"),
                "actor_ref": actor_ref, "registry_sha256": hashlib.sha256(raw).hexdigest(), "card_sha256": card_hash,
                "game_id": s.game_id, "source_branch_id": source_branch, "symbol_event_id": symbol_id, "mode": "registered"}
            return {"actor_name": actors[0][1], "subject": subject, "binding": binding}
        except (OSError, ValueError, TypeError, KeyError):
            # Missing/unavailable private data affects only this resolution.
            return None

    @staticmethod
    def _human_actor_candidate(s, report, subject, source_branch, symbol_id):
        """An existing party ID is authoritative; it does not register a profile."""
        original = (report or {}).get('subject') or {}
        actor_id = original.get('actor_id')
        matches = [(name, unit) for name, unit in (s.state.get('party') or {}).items()
                   if isinstance(unit, dict) and unit.get('entity_id') == actor_id and unit.get('public_view') is not False]
        if (not actor_id or original.get('subject_id') != actor_id or original.get('game_id') != s.game_id
                or len(matches) != 1 or matches[0][0] != subject):
            return None
        return {'actor_name': subject, 'subject': subject, 'binding': {
            'schema': 'symbol-game-binding/1', 'source': 'effective_game_actor', 'version': 1,
            'subject_id': None, 'actor_id': actor_id, 'actor_ref': 'party:' + subject, 'game_id': s.game_id,
            'source_branch_id': source_branch, 'symbol_event_id': symbol_id, 'mode': 'exact'}}

    def resolve_constraint_subject(self, s, activation, symbol=None):
        """Read-only actor identity proof from effective sources and registered data.

        A valid inherited source keeps its own branch identity. Explicit invalid
        evidence never falls back to the exact-name compatibility branch.
        """
        with self.lock:
            if self.session is not s or not isinstance(activation, dict):
                return None
            by_id = {event.get("event_id"): event for event in s.effective_view()}
            if (activation.get("type") != "constraint.activated"
                    or by_id.get(activation.get("event_id")) != activation
                    or activation.get("game_id") != s.game_id):
                return None
            adopted = activation.get("payload") or {}
            source_id = (adopted.get("source") or {}).get("event_id")
            if source_id is not None:
                actual = by_id.get(source_id)
                if (not actual or actual.get("type") != "symbol.imported"
                        or (symbol is not None and symbol != actual)
                        or actual.get("game_id") != s.game_id
                        or actual.get("branch_id") != activation.get("branch_id")):
                    return None
                symbol = actual
            elif symbol is not None:
                return None
            symbolic = (symbol or {}).get("payload") or {}
            if symbol is not None and symbolic.get("subject") != adopted.get("subject"):
                return None
            for key in ("subject_identity", "subject_binding"):
                if symbol is not None and adopted.get(key) != symbolic.get(key):
                    return None
            identity = adopted.get("subject_identity")
            if "subject_identity" in adopted and identity is None:
                return None
            report = ((symbolic.get('raw') or {}).get('human_report') or {}) if symbolic.get('source_kind') == 'human_report' else {}
            if (report.get('subject') or {}).get('actor_id'):
                resolved = self._human_actor_candidate(s, report, adopted.get('subject'), activation.get('branch_id'), source_id)
            else:
                resolved = self._resolve_subject_candidate(s, adopted.get("subject"), identity,
                                                          activation.get("branch_id"), source_id,
                                                          saved_binding=adopted.get('subject_binding'))
            if resolved is None:
                return None
            if "subject_binding" in adopted and adopted["subject_binding"] != resolved["binding"]:
                return None
            return resolved

    def _import_replay(self, s, rid):
        """同一 import_request_id 重发：先查内存缓存，再从日志按 request_id 重建回执。"""
        if rid in s.request_cache:
            cached = copy.deepcopy(s.request_cache[rid]); cached["replayed"] = True
            return self.decorate_import_receipt(cached)
        hits = [e for e in s.view() if e.get("request_id") == rid and e.get("type") in ("symbol.imported", "constraint.activated")]
        if not hits:
            return None
        sym = next((e for e in hits if e["type"] == "symbol.imported"), None)
        act = next((e for e in hits if e["type"] == "constraint.activated"), None)
        return {"ok": True, "import_request_id": rid, "game_id": s.game_id, "branch_id": s.branch_id,
                "symbol_imported_event_id": sym["event_id"] if sym else None,
                "constraint_activated_event_id": act["event_id"] if act else None,
                "constraint_id": (act.get("payload") or {}).get("constraint_id") if act else None,
                "seq": hits[-1]["seq"], "revision": s.revision, "replayed": True,
                **self._import_receipt_details(s, sym, act)}

    def _import_receipt_details(self, s, symbol, activation=None):
        p = (symbol or {}).get('payload') or {}
        adopted = (activation or {}).get('payload') or {}
        binding = p.get('subject_binding') or adopted.get('subject_binding') or {}
        actor_ref = binding.get('actor_ref')
        actor_label = actor_ref.removeprefix('party:') if isinstance(actor_ref, str) and actor_ref.startswith('party:') else None
        actor_id = binding.get('actor_id')
        if actor_id is None and actor_label is not None:
            matches = [unit for name, unit in (s.state.get('party') or {}).items()
                       if name == actor_label and isinstance(unit, dict)]
            actor_id = matches[0].get('entity_id') if len(matches) == 1 else None
        subject_id = (p.get('subject_identity') or {}).get('subject_id')
        if subject_id is None and p.get('source_kind') == 'human_report':
            subject_id = (((p.get('raw') or {}).get('human_report') or {}).get('subject') or {}).get('subject_id')
        into = p.get('into') or ('constraint' if activation else 'record')
        target = {'game_id': (symbol or {}).get('game_id') or s.game_id,
                  'branch_id': (symbol or {}).get('branch_id') or s.branch_id,
                  'scene_id': (adopted.get('scope') or {}).get('scene_id', (symbol or {}).get('scene_id')),
                  'actor_id': actor_id, 'actor_label': actor_label, 'actor_ref': actor_ref,
                  'subject_id': subject_id, 'subject_display_name': p.get('subject'),
                  'actor_bound': bool(actor_ref)}
        active = None
        if activation is not None:
            row = self._constraint_index(s).get(adopted.get('constraint_id'))
            active = bool(row and row.get('expired') is None)
        return {'into': into, 'target': target, 'effect': 'scene_constraint' if into == 'constraint' else 'record_only',
                'effective_from': 'next_new_actor_request' if into == 'constraint' else 'record_only',
                'constraint_active': active}

    def decorate_import_receipt(self, receipt):
        """Read the original events for display; never rewrite a saved receipt."""
        with self.lock:
            result = copy.deepcopy(receipt)
            s = self.session
            if s is None or receipt.get('game_id') != s.game_id:
                return result
            symbol = next((event for event in s.log.events
                           if event.get('event_id') == receipt.get('symbol_imported_event_id')
                           and event.get('type') == 'symbol.imported'), None)
            if symbol is None:
                return result
            activation = next((event for event in s.log.events
                               if event.get('event_id') == receipt.get('constraint_activated_event_id')
                               and event.get('type') == 'constraint.activated'), None)
            result.update(self._import_receipt_details(s, symbol, activation))
            return result

    @staticmethod
    def _opt_str(body, key, rid):
        v = body.get(key)
        if v is not None and not isinstance(v, str):
            raise HostError("VALIDATION", 422, f"{key} 必须是字符串或 null", request_id=rid)
        return v

    def _validate_import(self, body, rid):
        """校验契约 4 §3.5 的请求形状；返回整理后的字段。"""
        def bad(detail):
            raise HostError("VALIDATION", 422, detail, request_id=rid)
        into = body.get("into")
        if into == "brief":
            bad("into=brief 走简报草稿提交（契约 4 §4，后续棒），本端点收 constraint / record")
        if into not in self.IMPORT_INTO:
            bad(f"into 只收 {' / '.join(self.IMPORT_INTO)}，现在是 {into!r}")
        purpose = body.get("purpose") or ("attitude_intent" if into == "constraint" else "record_only")
        if purpose not in self.IMPORT_PURPOSES:
            bad(f"purpose 只收 {' / '.join(self.IMPORT_PURPOSES)}，现在是 {purpose!r}")
        if into == "constraint" and purpose not in self.CONSTRAINT_KINDS:
            bad(f"into=constraint 时 purpose 只收 {' / '.join(self.CONSTRAINT_KINDS)}（它就是约束的 kind）")
        subject = body.get("subject")
        if not isinstance(subject, str) or not subject.strip():
            bad("缺 subject")
        if "subject_binding" in body:
            bad("subject_binding由宿主根据已登记对象生成，不能由带入正文自报")
        identity = body.get("subject_identity")
        if "subject_identity" in body and (not isinstance(identity, dict)
                or not isinstance(identity.get("subject_id"), str) or not identity["subject_id"]
                or set(identity) - {"subject_id", "profile_id"}
                or ("profile_id" in identity and (not isinstance(identity["profile_id"], str) or not identity["profile_id"]))):
            bad("subject_identity需要受控subject_id与可选profile_id")
        source_kind = body.get('source_kind') or 'symbols'
        if source_kind not in ('symbols', 'human_report'):
            bad('source_kind 只收 symbols / human_report')
        for key in (('sidebar_session_id', 'note_id') if source_kind == 'human_report' else ('sidebar_session_id', 'draw_id')):
            v = body.get(key)
            if not isinstance(v, str) or not v.strip():
                bad(f"缺 {key}")
        tools = body.get("tools")
        raw = body.get("raw")
        if not isinstance(tools, list) or not tools or not all(isinstance(t, str) and t for t in tools):
            bad("tools 必须是非空的工具键列表")
        if not isinstance(raw, dict) or set(raw) != set(tools):
            bad("raw 必须是对象，键与 tools 一一对应（只带勾进来的工具）")
        if 'human_report' in tools and source_kind != 'human_report':
            bad('人工原话使用明确 human_report 来源与 note_id，不伪装成抽取')
        if source_kind == 'human_report':
            if tools != ['human_report'] or body.get('draw_id') is not None or body.get('thread_id') is not None or body.get('reading') is not None:
                bad('人工转述使用 note_id 与原话来源，不借用抽取或模型解读标识')
            report = raw.get('human_report')
            if not isinstance(report, dict) or not isinstance(report.get('subject'), dict):
                bad('人工转述缺少原对象与原话记录')
            spirit = getattr(self, 'spirit', None)
            if spirit is None:
                bad('人工转述来源记录未就绪')
            original = spirit.human_source({'subject_id': report['subject'].get('subject_id'),
                'sidebar_session_id': body['sidebar_session_id'], 'note_id': body['note_id']})
            if original != report:
                bad('人工转述须保持已保存的原话、对象与来源，不改写原记录')
            actual_target = {'game_id': self.session.game_id, 'branch_id': self.session.branch_id,
                             'expected_scene_id': (self.session.scene or {}).get('scene_id')}
            if original.get('target') is not None and original['target'] != actual_target:
                raise HostError('SPIRIT_CONTEXT_CHANGED', 409, '这份原话记录属于另一局、分支或场景。', request_id=rid)
            expected_anchor = original.get('anchored_field') if into == 'constraint' else None
            if body.get('anchored_field') != expected_anchor:
                bad('人工原话只使用保存时明确选择的决定锚点')
            actor_id = original['subject'].get('actor_id')
            if actor_id:
                names = [name for name, unit in (self.session.state.get('party') or {}).items()
                         if isinstance(unit, dict) and unit.get('entity_id') == actor_id and unit.get('public_view') is not False]
                if original['subject'].get('game_id') != self.session.game_id or names != [subject.strip()] or identity is not None:
                    bad('人工原话的实际角色与本局对象不对应')
            elif identity is None or identity.get('subject_id') != original['subject']['subject_id']:
                bad('符号对象的人工原话保留原 subject_id，由既有登记解析游戏绑定')
        question = self._opt_str(body, "question", rid)
        asked_at = body.get("asked_at")
        if asked_at is not None and (not isinstance(asked_at, dict) or not {"ask_id", "beat_id", "at_seq"} <= set(asked_at)):
            bad("asked_at 要么为 null，要么是 {ask_id, beat_id, at_seq}")
        reading = body.get("reading")
        if reading is not None and (not isinstance(reading, dict) or not {"reading_id", "text", "pipeline", "call_ref"} <= set(reading)):
            bad("reading 要么为 null，要么是 {reading_id, text, pipeline, call_ref}")
        anchored_field = self._opt_str(body, "anchored_field", rid)
        content = None
        if into == "constraint":
            c = body.get("content")
            if not isinstance(c, dict):
                bad("into=constraint 需要 content {attitude, wants}（带入框里那句话）；框空着只能 into=record")
            attitude = (c.get("attitude") or "") if isinstance(c.get("attitude"), (str, type(None))) else None
            wants = (c.get("wants") or "") if isinstance(c.get("wants"), (str, type(None))) else None
            if attitude is None or wants is None:
                bad("content.attitude / content.wants 必须是字符串")
            attitude, wants = attitude.strip(), wants.strip()
            if not attitude and not wants:
                bad("带入框空着（content 两项都是空白），只能 into=record")
            content = {"attitude": attitude, "wants": wants}
        return {"into": into, "purpose": purpose, "subject": subject.strip(), "tools": list(tools), "raw": raw,
                "subject_identity": copy.deepcopy(identity),
                "question": question, "asked_at": asked_at, "reading": reading, "anchored_field": anchored_field,
                "content": content,
                "sidebar_session_id": body["sidebar_session_id"].strip(),
                "draw_id": body['draw_id'].strip() if source_kind == 'symbols' else None,
                "source_kind": source_kind, "note_id": body['note_id'].strip() if source_kind == 'human_report' else None,
                "thread_id": self._opt_str(body, "thread_id", rid), "turn_id": self._opt_str(body, "turn_id", rid),
                "ask_id": self._opt_str(body, "ask_id", rid)}

    def imports(self, body):
        """POST /imports：校验 → 一批写 symbol.imported（+ into=constraint 时的 constraint.activated）→ 回执。
        幂等键 import_request_id；原符号与读法留在 symbol.imported，约束里只有那句话。"""
        with self.lock:
            s = self._require_game()
            # T065: explicit handoffs bind the target under the same lock as
            # replay/commit. Old callers without these fields remain compatible.
            expected_target = {"game_id": s.game_id, "branch_id": s.branch_id,
                               "expected_scene_id": (s.scene or {}).get("scene_id")}
            if any(k in (body or {}) and body[k] != v for k, v in expected_target.items()):
                raise HostError("SPIRIT_CONTEXT_CHANGED", 409, "带入的局、分支或场景已变化，请核对后重新发起。")
            rid = (body or {}).get("import_request_id")
            if not isinstance(rid, str) or not rid.strip():
                raise HostError("VALIDATION", 422, "缺 import_request_id")
            rid = rid.strip()
            replay = self._import_replay(s, rid)
            if replay is not None:
                return replay
            if (s.state.get('combat_runtime') or {}).get('execution_profile') in ('common.dual_space.v2', 'common.dual_space.v3'):
                from .runtime_intents import IntentError
                try: self.runtime_intents.check_import(s, body)
                except IntentError as exc: raise HostError(exc.code, 409, exc.detail) from exc
            f = self._validate_import(body, rid)
            scene_id = (s.scene or {}).get("scene_id")
            meta_backup = copy.deepcopy(s.meta)
            try:
                sym_id = ev.new_ulid()
                report = f['raw']['human_report'] if f['source_kind'] == 'human_report' else {}
                if (report.get('subject') or {}).get('actor_id'):
                    resolved_subject = self._human_actor_candidate(s, report, f['subject'], s.branch_id, sym_id)
                else:
                    resolved_subject = self._resolve_subject_candidate(s, f["subject"], f["subject_identity"], s.branch_id, sym_id)
                if (f['anchored_field'] is not None and (s.state.get('combat_runtime') or {}).get('execution_profile') in ('common.dual_space.v2', 'common.dual_space.v3')
                        and (resolved_subject or {}).get('actor_name') != 'Leon'):
                    raise HostError('COMPANION_DECISION_BINDING', 409, '这项决定须属于当前这位同伴，本次尚未带入。', request_id=rid)
                if (f["subject_identity"] is not None and resolved_subject is None
                        and f["into"] == "constraint" and f["purpose"] == "attitude_intent"):
                    raise HostError("SPIRIT_SUBJECT_UNBOUND", 409, "此符号对象尚无可验证的本局角色绑定；原记录保留。", request_id=rid)
                subject_fields = ({"subject_identity": copy.deepcopy(f["subject_identity"])}
                                  if f["subject_identity"] is not None else {})
                if resolved_subject is not None:
                    binding = resolved_subject["binding"]
                    subject_fields["subject_binding"] = copy.deepcopy(binding)
                    if binding.get("subject_id"):
                        subject_fields["subject_identity"] = {key: binding[key] for key in ("subject_id", "profile_id") if binding.get(key)}
                constraint_id = s.next_id("cn") if f["into"] == "constraint" else None
                sym = ev.draft("symbol.imported", {
                    "sidebar_session_id": f["sidebar_session_id"], "draw_id": f["draw_id"],
                    **({'source_kind': 'human_report', 'note_id': f['note_id']} if f['source_kind'] == 'human_report' else {}),
                    "thread_id": f["thread_id"], "turn_id": f["turn_id"], "ask_id": f["ask_id"],
                    "purpose": f["purpose"], "subject": f["subject"], "tools": f["tools"], "raw": f["raw"],
                    "question": f["question"], "asked_at": f["asked_at"], "reading": f["reading"],
                    "anchored_field": f["anchored_field"], "into": f["into"], "constraint_id": constraint_id,
                    **copy.deepcopy(subject_fields)}, source="sidebar")
                sym["event_id"] = sym_id
                drafts = [sym]
                if constraint_id:
                    drafts.append(ev.draft("constraint.activated", {
                        "constraint_id": constraint_id, "subject": f["subject"], "kind": f["purpose"],
                        **copy.deepcopy(subject_fields),
                        "source": {"type": "symbol.imported", "event_id": sym_id},
                        "content": f["content"],
                        "scope": {"scene_id": scene_id},
                        "expires": {"on": "scene_left" if scene_id else "next_scene_left", "or_manual": True}},
                        source="sidebar", causation_id=sym_id))
                envs = self._commit(s, drafts, request_id=rid, state_changed=False)
            except HostError:
                s.meta = meta_backup
                raise
            except Exception as exc:
                s.meta = meta_backup
                self.log.error("imports 失败 import_request_id=%s\n%s", rid, traceback.format_exc())
                raise HostError("INTERNAL", 500, f"{type(exc).__name__}: {exc}", request_id=rid)
            response = {"ok": True, "import_request_id": rid, "game_id": s.game_id, "branch_id": s.branch_id,
                        "symbol_imported_event_id": envs[0]["event_id"],
                        "constraint_activated_event_id": envs[1]["event_id"] if len(envs) > 1 else None,
                        "constraint_id": constraint_id, "seq": envs[-1]["seq"], "revision": s.revision,
                        **self._import_receipt_details(s, envs[0], envs[1] if len(envs) > 1 else None)}
            self._remember(s, rid, response)
            self.log.info("imports %s into=%s constraint=%s seq=%s", rid, f["into"], constraint_id, envs[-1]["seq"])
            if (s.state.get('combat_runtime') or {}).get('execution_profile') in ('common.dual_space.v2', 'common.dual_space.v3'):
                # The import is already durable. A local companion tail must
                # never turn it into a failed/repeated symbol import.
                try: self.runtime_intents.after_import(s, envs)
                except Exception:
                    self.log.exception('companion decision receipt needs local review import=%s', rid)
                    response['companion_local_pending'] = True
            return response

    def constraint_expire(self, constraint_id, body=None):
        """POST /constraints/<id>/expire：Ada 手动清（author 事件，reason=manual）。已过期的再清一次返回原过期事件，不再写。"""
        with self.lock:
            s = self._require_game()
            body = body or {}
            rid = body.get("request_id")
            if rid is not None and (not isinstance(rid, str) or not rid.strip()):
                raise HostError("VALIDATION", 422, "request_id 要么不给，要么是非空字符串")
            if rid:
                rid = rid.strip()
                if rid in s.request_cache:
                    cached = copy.deepcopy(s.request_cache[rid]); cached["replayed"] = True
                    return cached
            rec = self._constraint_index(s).get(constraint_id)
            if rec is None:
                raise HostError("CONSTRAINT_UNKNOWN", 404, f"没有这条约束：{constraint_id}", request_id=rid,
                                constraint_id=constraint_id)
            if rec["expired"] is not None:
                x = rec["expired"]
                return {"ok": True, "constraint_id": constraint_id, "already_expired": True, "expired_event_id": x["event_id"],
                        "reason": (x.get("payload") or {}).get("reason"), "seq": x["seq"], "revision": s.revision, "request_id": rid}
            p = rec["activated"].get("payload") or {}
            cur = s.scene or {}
            scene_id = (p.get("scope") or {}).get("scene_id") or cur.get("scene_id")
            location_id = cur.get("location_id") if scene_id == cur.get("scene_id") else None
            envs = self._commit(s, [ev.draft("constraint.expired", {
                "constraint_id": constraint_id, "reason": "manual", "trigger_event_id": None,
                "record": self._past_record(s, p, scene_id, location_id), "derived_by": "host"}, source="author")],
                request_id=rid, state_changed=False)
            response = {"ok": True, "constraint_id": constraint_id, "already_expired": False, "expired_event_id": envs[0]["event_id"],
                        "reason": "manual", "seq": envs[0]["seq"], "revision": s.revision, "request_id": rid}
            if rid:
                self._remember(s, rid, response)
            return response

    def view_quest(self):
        with self.lock:
            s = self._require_game()
            camp = s.state.get("campaign") or {}
            return {"ok": True, "revision": s.revision, "lines": [],
                    "current": {"act": camp.get("act") or "", "objective": camp.get("objective") or ""}}

    @_runtime_operation
    def play_view(self, scope): return self.play.view(scope)
    @_runtime_operation
    def play_preview(self, body): return self.play.preview(body)
    @_runtime_operation
    def play_act(self, body): return self.play.act(body)
    @_runtime_operation
    def play_request_status(self, scope, request_id): return self.play.request_status(scope, request_id)
    @_runtime_operation
    def journey_view(self, scope): return self.play.journey_view(scope)
    @_runtime_operation
    def journey_preview(self, body): return self.play.journey_preview(body)
    @_runtime_operation
    def journey_act(self, body): return self.play.journey_act(body)
    @_runtime_operation
    def journey_status(self, scope, request_id): return self.play.journey_status(scope, request_id)

    # ── 棒 BS：记忆 M1 的三个转发（逻辑都在 memory.MemoryService；没挂记忆服务 → 501）──
    def memory_extract(self, body):
        """POST /memory/extract {request_id, scene_id?}：手动提一页（触发 (c)）。"""
        if self.memory is None:
            raise HostError("NOT_IMPLEMENTED", 501, "没有挂记忆服务", request_id=(body or {}).get("request_id"))
        return self.memory.extract(body or {})

    def view_memory(self, scene_id=None, *, game_id=None, branch_id=None):
        """GET /view/memory[?scene_id=]：页列表（含停用标记与原因）+ 进行中的任务。"""
        if self.memory is None:
            raise HostError("NOT_IMPLEMENTED", 501, "没有挂记忆服务")
        if game_id is None and branch_id is None:
            return self.memory.view_memory(scene_id)
        return self.memory.view_memory(scene_id, game_id=game_id, branch_id=branch_id)

    def view_standing(self):
        """GET /view/standing：当前在场要点（与下一拍输入包的 `standing` 同一份派生）。"""
        if self.memory is None:
            raise HostError("NOT_IMPLEMENTED", 501, "没有挂记忆服务")
        return self.memory.view_standing()

    # ── T-058：边界 pass / 索引 / 来源回查（M1 占位对象没有这些方法 → 501，不是 AttributeError）──
    def _memory_forward(self, name, request_id=None):
        fn = self._memory_callable(self.memory, name)
        if fn is None:
            raise HostError("NOT_IMPLEMENTED", 501, "没有挂记忆服务", request_id=request_id)
        return fn

    def memory_manage(self, body, *, read_only):
        """Scoped author management; the facade owns validation and normal commits."""
        if self.memory is None:
            raise HostError("NOT_IMPLEMENTED", 501, "没有挂记忆服务")
        from .memory_management import MemoryManagement
        return MemoryManagement(self.memory).execute(body, read_only=read_only)

    def memory_pass(self, body):
        """POST /memory/pass {request_id, scene_id?}：提取 → 补索引 → 来源自检，锁外等最终报告返回。"""
        return self._memory_forward("run_pass", (body or {}).get("request_id"))(body or {})

    def memory_pass_new(self, body):
        """Scoped explicit new work; legacy internal pass remains separate."""
        return self._memory_forward("run_pass_new", (body or {}).get("request_id"))(body or {})

    def memory_reindex(self, body):
        """POST /memory/reindex {request_id}：整份重建索引，锁外等最终报告返回。"""
        return self._memory_forward("reindex", (body or {}).get("request_id"))(body or {})

    def memory_reindex_new(self, body):
        return self._memory_forward("run_reindex_new", (body or {}).get("request_id"))(body or {})

    def memory_repair(self, body):
        """M3d：作用域绑定、非阻塞的显式修复；直接旧run_repair默认等待不变。"""
        return self._memory_forward("run_repair", (body or {}).get("request_id"))(
            body or {}, wait=False, require_scope=True)

    def memory_repair_status(self, body):
        """只读查询原修复请求，未知ID不生成新任务。"""
        return self._memory_forward("repair_status", (body or {}).get("request_id"))(body or {})

    def memory_recover_material(self, body):
        """Explicit local publication of the producer's frozen validated page."""
        return self._memory_forward("recover_material", (body or {}).get("request_id"))(body or {})

    def view_memory_page(self, page_id):
        """GET /view/memory/page?page_id=：回到这一页的原文（含作废事件；fact 来源标模型自指）。"""
        return self._memory_forward("view_memory_page")(page_id)

    def view_memory_verify(self, page_id=None):
        """GET /view/memory/verify[?page_id=]：来源与索引健康检查（只读）。"""
        return self._memory_forward("view_memory_verify")(page_id)

    def view_memory_index(self):
        """GET /view/memory/index：当前索引的条目数、pending、embedding 状态（只读）。"""
        return self._memory_forward("view_memory_index")()

    def memory_index_save_status(self, body):
        from .memory_ui import validate_scope
        with self.lock:
            self._require_ready()
            s = self.session
            if s is None:
                raise HostError("NO_GAME_OPEN", 409, "请先打开一份手札")
            scope = validate_scope(s, (body or {}).get("scope"))
            embeddings = getattr(self.memory, "embeddings", None)
            if embeddings is None:
                raise HostError("NOT_IMPLEMENTED", 501, "没有挂记忆索引服务")
            version, operation = (body or {}).get("index_version"), (body or {}).get("operation_id")
            if operation is not None and (not isinstance(operation, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,159}", operation) or version is None):
                raise HostError("VALIDATION", 422, "查询原操作需要索引版本与操作编号")
            try:
                saves = embeddings.local_save_status(s, version, operation)
            except (ValueError, TypeError):
                raise HostError("VALIDATION", 422, "索引版本需要重新读取") from None
            return {"ok": True, "scope": scope, "saves": saves, "local_only": True}

    def memory_index_save_recover(self, body):
        from .memory_ui import validate_scope, require_writable
        from .index_save import IndexSaveError
        with self.lock:
            s = self._require_game()
            scope = validate_scope(s, (body or {}).get("scope"))
            require_writable(s)
            embeddings = getattr(self.memory, "embeddings", None)
            if embeddings is None:
                raise HostError("NOT_IMPLEMENTED", 501, "没有挂记忆索引服务")
            operation = (body or {}).get("operation_id")
            if not isinstance(operation, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,159}", operation):
                raise HostError("VALIDATION", 422, "请先查回原保存操作")
            try:
                saved = embeddings.recover_local_save(s, (body or {}).get("index_version"), operation)
            except IndexSaveError as exc:
                state = exc.save_state
                reason = state.get("reason")
                code = "INDEX_SAVE_SCOPE_CHANGED" if reason == "INDEX_SAVE_SCOPE_CHANGED" else "INDEX_SAVE_CONFLICT" if state["status"] == "conflict" else "INDEX_SAVE_PENDING"
                raise HostError(code, 409 if code != "INDEX_SAVE_PENDING" else 503,
                                "原索引保存尚未完成，请核对状态；本次没有调用模型。", operation_id=operation, save=state) from None
            except (ValueError, TypeError):
                raise HostError("VALIDATION", 422, "保存资料需要重新核对") from None
            except OSError:
                raise HostError("INDEX_SAVE_PENDING", 503, "索引文件仍被占用；没有再次调用模型。", operation_id=operation) from None
            return {"ok": True, "scope": scope, "save": saved, "local_only": True}

    # M4/M5 service owns validation, scope, idempotency and the existing lock.
    # These seams deliberately add no second history or knowledge rules.
    def memory_history_preview(self, body):
        return self._memory_forward("history_preview", (body or {}).get("request_id"))(body or {})

    def memory_history_import(self, body):
        return self._memory_forward("history_import", (body or {}).get("request_id"))(body or {})

    def memory_history_groups(self):
        return self._memory_forward("history_groups")()

    def memory_history_inherit(self, body):
        return self._memory_forward("history_inherit", (body or {}).get("request_id"))(body or {})

    def memory_history_source(self, page_id):
        return self._memory_forward("history_source")(page_id)

    def memory_history_process(self, body):
        return self._memory_forward("history_process", (body or {}).get("request_id"))(body or {})

    def memory_history_process_status(self, job_id):
        return self._memory_forward("history_process_status")(job_id)

    def memory_history_recover(self, body):
        return self._memory_forward("history_recover", (body or {}).get("request_id"))(body or {})

    def memory_knowledge_declare(self, body):
        return self._memory_forward("knowledge_declare", (body or {}).get("request_id"))(body or {})

    def memory_fact_revise(self, body):
        return self._memory_forward("fact_revise", (body or {}).get("request_id"))(body or {})

    # ── 事件流（契约 5 §3.2）──
    def _status_frame(self):
        s = self.session
        return {"frame": "engine.status", "ready": self.ready,
                "game_id": s.game_id if s else None, "branch_id": s.branch_id if s else None,
                "revision": s.revision if s else None, "last_seq": s.last_seq() if s else None}

    def _push_events(self, envs):
        with self._subs_lock:
            subs = list(self._subscribers)
        for q in subs:
            for e in envs:
                q.put({"frame": "event", "event": e})

    def _push_frame(self, frame):
        """非事件帧（call.delta / call.status，契约 5 §3.2）：只做预览，落账以 event 帧为准。"""
        with self._subs_lock:
            subs = list(self._subscribers)
        for q in subs:
            q.put(frame)

    def _push_status(self):
        frame = self._status_frame()
        with self._subs_lock:
            subs = list(self._subscribers)
        for q in subs:
            q.put(frame)

    def stream(self, after_seq=0, idle_frame_s=None, poll_s=None):
        """同步生成器：先一帧 engine.status，再补 after_seq 之后的事件，然后跟实时帧。
        客户端断开或宿主关闭即结束。每行一个 JSON 对象（调用方负责加换行）。"""
        idle_frame_s = config.STREAM_IDLE_FRAME_S if idle_frame_s is None else idle_frame_s
        poll_s = config.STREAM_POLL_S if poll_s is None else poll_s
        q = queue.Queue()
        with self.lock:
            self._require_ready()
            with self._subs_lock:
                self._subscribers.append(q)
            backlog = []
            last_sent = int(after_seq or 0)
            last_branch = self.session.branch_id if self.session is not None else None
            if self.session is not None:
                backlog = [e for e in self.session.view() if int(e["seq"]) > last_sent]
            first = self._status_frame()
        try:
            yield first
            for e in backlog:
                last_sent = int(e["seq"]); last_branch = e.get("branch_id")
                yield {"frame": "event", "event": e}
            idle = 0.0
            while not self._stream_stop.is_set():
                try:
                    frame = q.get(timeout=poll_s)
                except queue.Empty:
                    idle += poll_s
                    if idle >= idle_frame_s:
                        idle = 0.0
                        with self.lock:
                            frame = self._status_frame()
                        yield frame
                    continue
                idle = 0.0
                if frame.get("frame") == "event":
                    seq = int(frame["event"]["seq"]); branch = frame["event"].get("branch_id")
                    if branch == last_branch and seq <= last_sent:
                        continue        # 补发 backlog 与实时推送交叠的那几条，只发一次
                    last_sent, last_branch = seq, branch
                yield frame
        finally:
            with self._subs_lock:
                if q in self._subscribers:
                    self._subscribers.remove(q)

    # ── /host/*（契约 5 §1.6、§6.3）──
    def set_config(self, body):
        with self.lock:
            from .narrative_style import validate_setting
            rules = (body or {}).get("rules")
            if isinstance(rules, dict) and "narrative_style" in rules:
                try:
                    validate_setting(rules["narrative_style"])
                except ValueError as exc:
                    raise HostError("VALIDATION", 422, str(exc)) from exc
            from .voice_settings import normalize, settings_signature
            director = (body or {}).get("director")
            current_director = copy.deepcopy((self.host_config or {}).get("director") or {})
            if "director" in (body or {}):
                if not isinstance(director, dict) or set(director) - {"mode", "probe"}:
                    raise HostError("VALIDATION", 422, "director 只接受 {mode, probe: {enabled}}")
                merged = {**current_director, **director}
                mode = merged.get("mode", "off")
                if mode not in ("off", "shadow", "pre_beat", "on"):
                    raise HostError("VALIDATION", 422, "导演模式必须是 off / shadow / pre_beat / on")
                probe = merged.get("probe") if isinstance(merged.get("probe"), dict) else {}
                if set(probe) - {"enabled"} or not isinstance(probe.get("enabled", False), bool):
                    raise HostError("VALIDATION", 422, "probe 只接受 {enabled: true/false}")
                if probe.get("enabled") and mode != "on":
                    raise HostError("DIRECTOR_PROBE_REQUIRES_ON",
                                    "探针需要按需导演模式：请先把导演模式设为按需，再开启探针；本次没有暗改开关。", 422)
                if probe.get("enabled") and not (current_director.get("probe") if isinstance(current_director.get("probe"), dict) else {}).get("enabled"):
                    from .model_roles import resolve_role
                    role = resolve_role({**(body or {}), "providers": (body or {}).get("providers", (self.host_config or {}).get("providers")),
                                         "roles": (body or {}).get("roles", (self.host_config or {}).get("roles"))},
                                        "director_probe")
                    if role["state"] != "ready":
                        raise HostError("DIRECTOR_PROBE_UNCONFIGURED",
                                        "探针模型尚未配置：" + (role["issues"][0]["detail"] if role["issues"]
                                                                else "请在模型用途里显式保存 director_probe。"), 422)
                    if ((role.get("provider") or {}).get("kind")
                            not in ("openai-compatible", "anthropic", "fake", "claude_cli", "codex_cli", "kimi_cli")):
                        raise HostError("DIRECTOR_PROBE_BACKEND_UNSUPPORTED",
                                        "当前连接尚未接入正文探针；请为该用途选择已支持的HTTP或CLI连接。", 422)
                director = merged
                if self.director_v2 is not None and mode != (current_director.get("mode") or "off"):
                    self.director_v2.assert_mode_change_allowed(mode)
            next_config = {k: body.get(k) for k in ("providers", "roles", "rules", "party_dir", "speech", "spirit", "director", "translation") if k in (body or {})}
            from .model_roles import NAME, CODEX_PURPOSES, KIMI_PURPOSES
            if "translation" in next_config:
                raw_trans = next_config["translation"]
                if raw_trans is None:
                    next_config["translation"] = {"key_ref": None, "monthly_char_limit": 450000}
                else:
                    if not isinstance(raw_trans, dict) or set(raw_trans) - {"key_ref", "monthly_char_limit"}:
                        raise HostError("VALIDATION", 422, "translation 只接受 {key_ref, monthly_char_limit}")
                    t_ref = raw_trans.get("key_ref")
                    if t_ref is not None:
                        if (not isinstance(t_ref, dict) or set(t_ref) != {"store", "name"}
                                or t_ref.get("store") != "os_keychain"
                                or not isinstance(t_ref.get("name"), str) or not NAME.fullmatch(t_ref["name"])):
                            raise HostError("VALIDATION", 422, "translation.key_ref 需要有效的本机密钥引用")
                    t_limit = raw_trans.get("monthly_char_limit", 450000)
                    if type(t_limit) is not int or not (0 <= t_limit <= 50_000_000):
                        raise HostError("VALIDATION", 422, "translation.monthly_char_limit 需为 0 至 50000000 的整数")
                    next_config["translation"] = {"key_ref": copy.deepcopy(t_ref), "monthly_char_limit": t_limit}
            cli_ids = {}
            providers = next_config.get('providers') if isinstance(next_config.get('providers'), list) else []
            for provider in providers:
                if isinstance(provider, dict) and provider.get('kind') in ('codex_cli', 'kimi_cli'):
                    if (set(provider) - {'id', 'kind', 'base_url', 'key_ref'} or not isinstance(provider.get('id'), str)
                            or not NAME.fullmatch(provider['id']) or provider.get('base_url') is not None or provider.get('key_ref') is not None):
                        raise HostError('VALIDATION', 422, 'CLI连接使用已安装登录，不接受服务地址或API Key。')
                    cli_ids[provider['id']] = provider['kind']
            roles = next_config.get('roles') if isinstance(next_config.get('roles'), dict) else {}
            for purpose, role in roles.items():
                if isinstance(role, dict) and any(key in role for key in ('thinking', 'output_config')):
                    from .model_roles import message_options
                    provider = next((row for row in providers if isinstance(row, dict) and row.get('id') == role.get('provider')), {})
                    try:
                        message_options(role, provider.get('kind'))
                    except ValueError as exc:
                        raise HostError('MESSAGES_PARAMETER_INVALID', 422, str(exc)) from None
                if isinstance(role, dict) and isinstance(role.get('provider'), str) and role.get('provider') in cli_ids:
                    model = role.get('model')
                    allowed = {'provider', 'model', 'reasoning_effort'}
                    supported = CODEX_PURPOSES if cli_ids[role['provider']] == 'codex_cli' else KIMI_PURPOSES
                    if (purpose not in supported or set(role) - allowed
                            or model is not None and (not isinstance(model, str)
                                or len(model) > (256 if cli_ids[role['provider']] == 'kimi_cli' else 200)
                                or any(ord(ch) < 32 for ch in model))):
                        uses = '演员、记忆整理、主导演、轻指导、支线生成、独立解读、正文探针与旁白翻译'
                        raise HostError('VALIDATION', 422, '此CLI只支持' + uses + '，不支持应用输出上限或Messages对象参数。')
                if isinstance(role, dict) and 'reasoning_effort' in role:
                    value = role['reasoning_effort']
                    if (cli_ids.get(role.get('provider')) not in ('kimi_cli', 'codex_cli') or not isinstance(value, str)
                            or not value.strip() or value != value.strip() or len(value) > 256
                            or any(ord(ch) < 32 or ord(ch) == 127 for ch in value)):
                        raise HostError('REASONING_PARAMETER_INVALID', 422, 'CLI思考档位需为精确非空值；Kimi按会话广告值，Codex按CLI支持值；未设置请移除字段。')
            if "director" in next_config:
                next_config["director"] = director
            if "speech" in next_config:
                next_config["speech"] = normalize(next_config["speech"])
            previous_config = copy.deepcopy(self.host_config)
            changed = settings_signature(self.host_config) != settings_signature(next_config)
            self.host_config = next_config
            if changed and self.voice is not None:
                self.voice.cancel_all("CONFIG_CHANGED")
            if self.director is not None:
                self.director.on_config_changed(previous_config, next_config)
            if self.director_v2 is not None:
                self.director_v2.on_config_changed(previous_config, next_config)
            return {"ok": True, "keys": sorted(self.host_config)}        # 换 provider 后由叙述服务在下一拍按新配置选适配器

    def secret_lookup(self, name):
        """模型调用层按 `key_ref.name` 取密钥值（契约 5 §6.3）：只回值，不记日志；调用方用完即丢。"""
        return self.secrets.get(str(name)) if name is not None else None

    def model_probe(self, body):
        """Compatibility route delegates to the same durable purpose operation."""
        return self.model_probe_start(body)

    def _probe_forward(self, method, *args):
        from .model_probes import ProbeError
        try:
            return getattr(self.model_probes, method)(*args)
        except ProbeError as exc:
            raise HostError(exc.code, exc.status, exc.detail) from None
        except OSError:
            raise HostError("PROBE_LOCAL_PENDING", 503, "连接测试的本地记录暂未收好，请查询原编号；不会自动再测。") from None

    def model_purposes(self):
        return self._probe_forward("describe")

    def models_catalog(self, body):
        return self.model_catalog.read(body)

    def models_catalog_status(self, request_id):
        return self.model_catalog.status(request_id)

    def models_catalog_cancel(self, request_id):
        return self.model_catalog.cancel(request_id)

    def _style_forward(self, method, *args):
        from .style_presets import StylePresetError, compatibility_policy
        try:
            with self.lock:
                result = getattr(self.style_presets, method)(*args)
                if method == 'list_presets':
                    result['compatibility'] = compatibility_policy(self.rule('narrative_style'))
                return result
        except StylePresetError as exc:
            status = (404 if exc.code in ('PRESET_NOT_FOUND', 'VERSION_NOT_FOUND') else
                      409 if exc.code in ('VERSION_CONFLICT', 'REQUEST_ID_CONFLICT') else 422)
            extra = {'current_version': exc.current_version} if exc.current_version is not None else {}
            raise HostError(exc.code, status, exc.detail, **extra) from None
        except OSError:
            raise HostError('STYLE_STORAGE_PENDING', 503,
                '文风本地记录暂未收好；保留草稿与原请求编号，同一写入请求可明确补完。') from None

    def style_presets_list(self):
        return self._style_forward('list_presets')

    def style_presets_get(self, preset_id, version=None):
        return self._style_forward('get_preset', preset_id, version)

    def style_presets_save(self, body):
        return self._style_forward('save', body)

    def style_presets_activate(self, body):
        if self.session is not None and self.prompt_toolbox.get_applied_config(self.session) is not None:
            raise HostError('USE_TOOLBOX_APPLY', 409,
                            '当前局已采用提示词工具箱；启停请保存完整配置后应用到显示范围。')
        return self._style_forward('activate', body)

    def style_presets_preview(self, body):
        return self._style_forward('preview', body)

    def _toolbox_scope(self, value=None, *, require_current=False):
        from .prompt_config import scope_of
        if value is None:
            value = self.session if self.session is not None else {'kind': 'new_game_defaults'}
        scope = scope_of(value)
        if require_current and scope['kind'] == 'current_branch':
            if (self.session is None or self.session.game_id != scope['game_id']
                    or self.session.branch_id != scope['branch_id']):
                raise HostError('TOOLBOX_SCOPE_CHANGED', 409,
                                '当前打开的局或分支已变化；这次没有应用到另一局。', scope=scope)
            if self.session.storage_pending is not None:
                raise HostError('SAVE_PENDING', 503, '请先完成当前局的原保存。')
        return scope

    def _toolbox_forward(self, call):
        from .style_presets import StylePresetError
        try:
            with self.lock:
                return call()
        except StylePresetError as exc:
            status = (404 if exc.code in ('SOURCE_NOT_FOUND', 'PACKAGE_NOT_FOUND', 'CONFIG_NOT_FOUND',
                                         'VERSION_NOT_FOUND', 'REQUEST_SNAPSHOT_NOT_FOUND') else
                      409 if exc.code in ('VERSION_CONFLICT', 'LIBRARY_VERSION_CONFLICT',
                                         'APPLIED_VERSION_CONFLICT', 'REQUEST_ID_CONFLICT') else 422)
            extra = copy.deepcopy(getattr(exc, 'extra', {}))
            if exc.current_version is not None:
                extra['current_version'] = exc.current_version
            raise HostError(exc.code, status, exc.detail, **extra) from None
        except OSError:
            raise HostError('STYLE_STORAGE_PENDING', 503,
                            '本地记录的结果待确认；保留原操作编号与内容，完成同一次操作。',
                            result_status='unknown') from None

    def _toolbox_query_scope(self, game_id=None, branch_id=None, scope_kind=None):
        if game_id is not None or branch_id is not None:
            return self._toolbox_scope({'kind': 'current_branch', 'game_id': game_id, 'branch_id': branch_id})
        if scope_kind is not None:
            return self._toolbox_scope({'kind': scope_kind})
        return self._toolbox_scope()

    def style_toolbox_get(self, game_id=None, branch_id=None, config_revision=None, scope_kind=None):
        return self._toolbox_forward(lambda: self.prompt_toolbox.view(
            self._toolbox_query_scope(game_id, branch_id, scope_kind), config_revision))

    def style_toolbox_save(self, body):
        return self._toolbox_forward(lambda: self.prompt_toolbox.save(body, self._toolbox_scope(body.get('scope'))))

    def style_toolbox_apply(self, body):
        def apply():
            previous = self.prompt_toolbox.prior_result('toolbox.apply', body)
            if previous is not None:
                return previous
            scope = self._toolbox_scope(body.get('scope'), require_current=True)
            view = self.session.view() if scope['kind'] == 'current_branch' else []
            anchor = {'event_id': view[-1]['event_id'] if view else None,
                      'seq': self.session.last_seq() if scope['kind'] == 'current_branch' else None}
            return self.prompt_toolbox.apply(body, anchor)
        return self._toolbox_forward(apply)

    def style_toolbox_preview(self, body):
        return self._toolbox_forward(lambda: self.prompt_toolbox.preview(body, self._toolbox_scope(body.get('scope'))))

    def style_toolbox_history(self, game_id=None, branch_id=None, scope_kind=None, source_id=None, package_id=None):
        def history():
            scope = self._toolbox_query_scope(game_id, branch_id, scope_kind)
            result = self.prompt_toolbox.history(scope, source_id, package_id)
            if scope['kind'] == 'current_branch':
                from .prompt_snapshots import request_index
                result['requests'] = request_index(self, self._toolbox_read_session(scope), scope)
            return result
        return self._toolbox_forward(history)

    def _toolbox_read_session(self, scope):
        s = self._require_game()
        if s.game_id != scope['game_id'] or scope['branch_id'] not in s.meta.get('branches', {}):
            raise HostError('TOOLBOX_SCOPE_CHANGED', 409, '请打开实际请求所属的局后查看。', scope=scope)
        return s

    def view_beat_trace(self, game_id, branch_id, event_id):
        with self.lock:
            s = self._require_game()
            if not all(isinstance(value, str) and value.strip() for value in (game_id, branch_id, event_id)):
                raise HostError('VALIDATION', 422, '请指定当前手札、分支和正文事件。')
            scope = {'game_id': game_id, 'branch_id': branch_id}
            if s.game_id != game_id or s.branch_id != branch_id:
                raise HostError('BEAT_TRACE_SCOPE_CHANGED', 409, '手札或分支已变化，请在当前正文重新打开追溯。', scope=scope)
            from .beat_trace import view_beat_trace
            return view_beat_trace(self, s, scope, event_id)

    def style_toolbox_request(self, attempt_id, game_id=None, branch_id=None):
        def read():
            scope = self._toolbox_query_scope(game_id, branch_id)
            if scope['kind'] != 'current_branch':
                raise HostError('NO_GAME_OPEN', 409, '请打开实际请求所属的局。')
            from .prompt_snapshots import read_request
            return read_request(self, self._toolbox_read_session(scope), scope, attempt_id)
        return self._toolbox_forward(read)

    def model_probe_start(self, body):
        return self._probe_forward("start", body)

    def model_probe_status(self, request_id):
        return self._probe_forward("status", request_id)

    def model_probe_cancel(self, request_id):
        return self._probe_forward('cancel', request_id)

    def model_probe_recover(self, request_id, body):
        return self._probe_forward("recover", request_id, body)

    def set_secrets(self, body):
        with self.lock:
            secrets = (body or {}).get("secrets")
            if not isinstance(secrets, dict):
                raise HostError("VALIDATION", 422, "secrets 必须是 {name: value} 对象")
            next_secrets = {str(k): str(v) for k, v in secrets.items()}
            changed = next_secrets != self.secrets
            self.secrets = next_secrets
            if changed:
                self.credential_epoch = os.urandom(16).hex()
            if changed and self.voice is not None:
                self.voice.cancel_all("CONFIG_CHANGED")
            self.log.info("secrets replaced: %s", sorted(self.secrets))   # 只记名字
            return {"ok": True, "names": sorted(self.secrets)}

    def shutdown(self):
        """停接新写操作 → 取消进行中的模型调用（录制落账）→ 当前局落 shutdown 快照、释放锁 → 关事件流。"""
        with self.lock:
            self.shutting_down = True          # 先关门：取消叙述时的录制落账不再自动拉起记忆修复
        # Installed services and built-in theater report received-but-unsaved
        # results before the core closes any session or shared service.
        unsaved_results, unsaved_memory = [], []
        st_shut_down = False
        try:
            if self.sillytavern is not None:
                small_theater = self.sillytavern.shutdown()
                st_shut_down = True
                if isinstance(small_theater, dict):
                    unsaved_results.extend(small_theater.get("unsaved_result_request_ids") or [])
                    unsaved_memory.extend(small_theater.get("unsaved_memory_request_ids") or [])
            for shutdown in getattr(self, "desktop_extension_shutdown", []):
                result = shutdown()
                if isinstance(result, dict):
                    unsaved_results.extend(result.get("unsaved_result_request_ids") or [])
                    unsaved_memory.extend(result.get("unsaved_memory_request_ids") or [])
            if unsaved_results or unsaved_memory:
                raise HostError("ST_STORAGE_SAVE_PENDING", 503,
                                "回复已收到但尚未保存，程序会保持打开。请在小剧场查询原结果，保存完成后再退出。",
                                unsaved_result_request_ids=unsaved_results,
                                unsaved_memory_request_ids=unsaved_memory)
        except Exception:
            with self.lock:
                self.shutting_down = False
            if st_shut_down and self.sillytavern is not None:
                self.sillytavern.resume_after_shutdown()
            for resume in getattr(self, "desktop_extension_resume", []):
                resume()
            raise
        self.model_catalog.cancel_all()
        self.model_probes.cancel_all()
        if self.spirit is not None:
            self.spirit.shutdown()
        if self.voice is not None:
            self.voice.close()
        self.runtime_requests.close()
        if self.director is not None:
            self.director.cancel_all(wait_s=config.SHUTDOWN_WRITE_WAIT_S)
        if self.director_v2 is not None:
            self.director_v2.cancel_all(wait_s=config.SHUTDOWN_WRITE_WAIT_S)
        if getattr(self, "director_agent", None) is not None:
            self.director_agent.shutdown(wait_s=config.SHUTDOWN_WRITE_WAIT_S)
        cancel_memory = self._memory_callable(self.memory, "cancel_all")
        if cancel_memory is not None:
            cancel_memory(wait_s=config.SHUTDOWN_WRITE_WAIT_S)                # T-058：记忆任务也取消，不写半页
        if self.narrator is not None:
            self.narrator.cancel_all(wait_s=config.SHUTDOWN_WRITE_WAIT_S)
        with self.lock:
            self.shutting_down = True
            closed = None
            if self.session is not None:
                s = self.session
                try:
                    if s.storage_pending is None:
                        snap = self._snapshot(s, label="shutdown")
                        closed = {"game_id": s.game_id, "snapshot_id": snap["snapshot_id"]}
                    else:
                        closed = {"game_id": s.game_id, "snapshot_id": None, "save_pending": True}
                finally:
                    self._close_session()
            self._push_status()
        self._stream_stop.set()
        self.log.info("shutdown closed=%s", closed)
        return {"ok": True, "closed": closed}

    def export_game(self, game_id):
        """契约 5 §5.6 导出 zip —— 本棒只留接口名。"""
        raise HostError("NOT_IMPLEMENTED", 501, "导出在后续棒做")

    def import_game(self, zip_path):
        raise HostError("NOT_IMPLEMENTED", 501, "导入在后续棒做")
