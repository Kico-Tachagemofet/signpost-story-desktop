"""DND-side Claudian-style conversational Director Agent service.

Maintains branch-isolated chat transcripts in `director_agent_<branch_id>.json`
via `atomic_io.write_bytes_atomic` (never polluting `events.jsonl`), exposes
read-only `HostMaterialAccess` + `inspect_game_state`, and gates any persistent
guidance/notes feedback behind explicit player-confirmed `propose_director_update`
-> `apply_proposal`.
"""
from copy import deepcopy
import json
from pathlib import Path
import re
import threading
import time

from atomic_io import path_lock, read_bytes, write_bytes_atomic

from . import agent_materials, config, engine_ops, events as ev
from .agent_materials import MaterialError, RecordMaterial, TaskScope
from .agent_materials_host import HostMaterialAccess
from .director_agent import (
    list_director_model_choices,
    resolve_director_adapter,
    run_director_agent,
)
from .model_layer import CancelToken


_SCHEMA = "director-dnd-agent/1"
_MAX_HISTORY_MESSAGES = 24
_MAX_STORED_MESSAGES = 240
_MAX_STORED_REQUESTS = 80
_SAFE_BRANCH_RE = re.compile(r"[^A-Za-z0-9_.-]")
_VALID_MODULE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")

_DND_DIRECTOR_SYSTEM = """你是当前 DND 跑团局的场外导演与共创搭档（Claudian 式自然对话助手）。

## 交流方式
- **平时闲聊、吐槽、聊角色互动、感受节奏或氛围时**：直接用自然、流畅、像熟人搭档一样的中文 Markdown 对话即可；不要套公文体、不要硬列「一、二、三、四」模板、不要输出 JSON 外壳，也不要强行推销修改按钮。
- **需要核实当前局实时数值或状态时**：调用 `inspect_game_state` 查看当前场景、回合/战斗状态、队伍成员 HP/法术位/状态/位置摘要、以及当前导演笔记和有效指导概览；不要凭空猜测具体数字。
- **需要考据模组设定、人物卡、历史台词/事件、记忆页或创作/导演方法时**：按需调用 `materials_discover`、`materials_search`、`materials_read`、`materials_links`、`materials_follow` 查阅原文再回答。可用资料域包括：
  - `module`：当前模组原文与设定；
  - `party`：队伍人物卡原始资料；
  - `events`：本分支有效剧情事件与台词；
  - `memory`：已整理的记忆页；
  - `director`：当前局导演笔记、有效演员指导与场外反馈；
  - `methods`：内置方法库（含 `story-craft` 剧情/创作讨论与 `module-director` 导演方法等）。
- **提出修改建议的边界**：
  - 只有当玩家**明确希望**写入「给演员的后续指导」或「本局导演笔记」时，才调用 `propose_director_update` 生成待确认卡片。
  - 普通讨论想法时不要自作主张生成提案卡片，也绝不要在玩家尚未点击应用前声称「已经写入/已经生效」。"""


def _error(code, detail, status=409, request_id=None, **extra):
    from .host import HostError
    return HostError(code, status, detail, request_id=request_id, **extra)


def _module_id_of(session):
    if session is None:
        return None
    mid = (session.state.get("campaign") or {}).get("module_id") or session.meta.get("module_id")
    if isinstance(mid, str):
        mid = mid.strip()
        return mid or None
    return None


def _valid_scope_module_id(module_id):
    return (
        isinstance(module_id, str)
        and bool(module_id)
        and Path(module_id).name == module_id
        and module_id not in (".", "..")
        and bool(_VALID_MODULE_RE.match(module_id))
    )


def _session_dir(session):
    base = getattr(session, "path", None)
    if base is None:
        gdir = getattr(session, "gdir", None)
        base = getattr(gdir, "dir", None) if gdir is not None else None
    if base is None:
        raise _error("NO_GAME_OPEN", "当前游戏会话未提供持久化目录。", 409)
    return Path(base)


def _empty_store(game_id, branch_id):
    return {
        "schema": _SCHEMA,
        "game_id": game_id,
        "branch_id": branch_id,
        "epoch": 0,
        "messages": [],
        "requests": {},
    }


def _live_stream_snapshot(preview_text="", active_tool=None, tool_traces=None):
    text = preview_text or ""
    return {
        "preview_text": text,
        "active_tool": active_tool,
        "tool_traces": deepcopy(list(tool_traces or [])),
        "char_count": len(text),
    }


def _normalize_scope_kind(raw_scope, *, scene_id, beat_id):
    kind = str(raw_scope or "scene").strip().lower()
    if kind not in ("scene", "beat", "branch"):
        kind = "scene"
    if kind == "beat" and not beat_id:
        kind = "scene" if scene_id else "branch"
    if kind == "scene" and not scene_id:
        kind = "branch"
    return kind


def _tool_definitions():
    defs = list(agent_materials.tool_definitions())
    defs.append({
        "name": "inspect_game_state",
        "description": "查看当前局的场景、回合/战斗状态、队伍成员 HP/法术位/状态/位置摘要，以及当前导演笔记和有效演员指导。",
        "input_schema": {
            "type": "object",
            "properties": {
                "include_notes": {
                    "type": "boolean",
                    "description": "是否同时返回当前导演笔记、有效演员指导与近期场外反馈，默认 true。",
                },
            },
            "required": [],
            "additionalProperties": False,
        },
    })
    defs.append({
        "name": "propose_director_update",
        "description": (
            "仅当玩家明确希望写入「给演员的后续指导」或「本局导演笔记」时调用；"
            "生成一张带唯一 proposal_id 的待确认卡片，由玩家确认后才写入游戏状态。"
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "summary": {
                    "type": "string",
                    "description": "提案卡片的一句话摘要，说明要更新哪项指导或笔记。",
                },
                "guidance_text": {
                    "type": "string",
                    "description": "拟写入的「给演员的后续指导」内容；不调整则省略或留空。",
                },
                "notes": {
                    "type": "string",
                    "description": "拟写入的「本局导演笔记」内容；不调整则省略或留空。",
                },
                "scope": {
                    "type": "string",
                    "enum": ["scene", "beat", "branch"],
                    "description": "生效范围：scene（当前场景，默认）、beat（当前拍）或 branch（整个当前分支）。",
                },
            },
            "required": ["summary"],
            "additionalProperties": False,
        },
    })
    defs.append({
        "name": "prepare_sidequest_candidate",
        "description": (
            "当确认需要筹备一条新支线时调用，在后台生成单盲盖牌支线候选（玩家可见表象钩子，幕后真实因果盖牌存入暗盒，"
            "确认进入后才向演员透底防吃书）。"
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "anchor_hint": {"type": "string", "description": "既存 NPC、地点或承诺锚点提示"},
                "concern_hint": {"type": "string", "description": "玩家眼前可接触的具体困难或线索"},
                "relation_hint": {"type": "string", "description": "收束后与主线/后续行程的具体变化"},
                "scale": {"type": "string", "enum": ["small", "medium"], "description": "支线规模：small（默认）或 medium"},
                "use_symbol_seed": {"type": "boolean", "description": "是否在生成前抽一次单次符号定调种子，默认 true"},
            },
            "required": [],
            "additionalProperties": False,
        },
    })
    return defs


def _material_trace_meta(name, arguments, result):
    if isinstance(result, dict) and result.get("status") == "error":
        detail = ((result.get("error") or {}).get("detail")) or "资料读取失败"
        return f"查阅资料失败（{name}）", str(detail)
    if name == "materials_discover":
        domain = arguments.get("domain")
        label = f"查看 {domain} 资料清单" if domain else "查看可用资料清单"
        total = result.get("total_sources", 0) if isinstance(result, dict) else 0
        return label, f"共 {total} 项可读资料"
    if name == "materials_search":
        q = str(arguments.get("query") or "")
        q_short = q if len(q) <= 18 else q[:18] + "…"
        total = result.get("total_matches", 0) if isinstance(result, dict) else 0
        return f"检索资料「{q_short}」", f"命中 {total} 处"
    if name == "materials_read":
        title = (result.get("title") or result.get("ref") or arguments.get("ref") or "原文") if isinstance(result, dict) else "原文"
        rng = result.get("range") if isinstance(result, dict) and isinstance(result.get("range"), dict) else {}
        chars = max(0, int(rng.get("end", 0)) - int(rng.get("start", 0))) if rng else len(str((result or {}).get("text") or ""))
        return f"翻阅《{title}》", f"读取 {chars} 字"
    if name == "materials_links":
        ref = (result.get("ref") or arguments.get("ref") or "") if isinstance(result, dict) else ""
        total = result.get("total_links", 0) if isinstance(result, dict) else 0
        return f"检查引用 {ref}", f"共 {total} 条引用"
    if name == "materials_follow":
        title = (result.get("title") or result.get("ref") or arguments.get("link_id") or "") if isinstance(result, dict) else ""
        return f"跟进引用《{title}》", "已读取关联原文"
    return name, ""


class DndDirectorAgentService:
    """Conversational Claudian-style Director Agent for active DND game sessions."""

    def __init__(self, host, *, adapter=None, repo_root=None, run_in_thread=True, transport=None):
        self.host = host
        self.adapter = adapter
        self.repo_root = Path(repo_root).resolve() if repo_root else Path(config.REPO_DIR).resolve()
        self.run_in_thread = bool(run_in_thread)
        self.transport = transport
        self.log = getattr(host, "log", None)
        self._lock = threading.RLock()
        self._active = {}
        self._live_streams = {}
        self._threads = set()

    # ── Storage helpers (isolated per branch, never touches events.jsonl) ──
    @staticmethod
    def _store_path(session, branch_id=None):
        bid = branch_id or session.branch_id
        safe_bid = _SAFE_BRANCH_RE.sub("_", str(bid or "main"))
        return _session_dir(session) / f"director_agent_{safe_bid}.json"

    def _load_store(self, path, game_id, branch_id):
        with path_lock(path):
            if not path.is_file():
                return _empty_store(game_id, branch_id), False
            try:
                raw = json.loads(read_bytes(path).decode("utf-8"))
            except Exception as exc:
                if self.log is not None:
                    self.log.warning("director_agent store unreadable (%s): %s", path, exc)
                return _empty_store(game_id, branch_id), False
            if not isinstance(raw, dict):
                return _empty_store(game_id, branch_id), False
            if raw.get("game_id") != game_id or raw.get("branch_id") != branch_id:
                return _empty_store(game_id, branch_id), False
            store = _empty_store(game_id, branch_id)
            store["epoch"] = int(raw.get("epoch") or 0)
            if isinstance(raw.get("messages"), list):
                store["messages"] = deepcopy(raw["messages"])
            if isinstance(raw.get("requests"), dict):
                store["requests"] = deepcopy(raw["requests"])
            dirty = self._reconcile_interrupted(store, game_id, branch_id)
            return store, dirty

    def _save_store(self, path, store):
        trimmed = deepcopy(store)
        msgs = trimmed.get("messages") or []
        if len(msgs) > _MAX_STORED_MESSAGES:
            trimmed["messages"] = msgs[-_MAX_STORED_MESSAGES:]
        reqs = trimmed.get("requests") or {}
        if len(reqs) > _MAX_STORED_REQUESTS:
            keep_ids = {m.get("request_id") for m in trimmed["messages"] if m.get("request_id")}
            for rid, row in reqs.items():
                if row.get("status") == "running" or any(not p.get("applied") for p in (row.get("proposals") or [])):
                    keep_ids.add(rid)
            ordered = list(reqs.keys())
            tail = set(ordered[-_MAX_STORED_REQUESTS:]) | keep_ids
            trimmed["requests"] = {k: reqs[k] for k in ordered if k in tail}
        payload = json.dumps(trimmed, ensure_ascii=False, indent=2).encode("utf-8")
        with path_lock(path):
            path.parent.mkdir(parents=True, exist_ok=True)
            write_bytes_atomic(path, payload)

    def _reconcile_interrupted(self, store, game_id, branch_id):
        changed = False
        for rid, job in (store.get("requests") or {}).items():
            if not isinstance(job, dict) or job.get("status") != "running":
                continue
            active = self._active.get(rid)
            if active and active.get("game_id") == game_id and active.get("branch_id") == branch_id:
                continue
            job["status"] = "interrupted"
            job["finished_at"] = job.get("finished_at") or ev.now_iso()
            job["error"] = job.get("error") or {
                "kind": "interrupted",
                "detail": "服务已重启或会话已关闭，该对话尚未完成。",
            }
            changed = True
        return changed

    # ── Director projection & game state snapshot helpers ──
    def _director_projection(self, session):
        """Read current notes / guidance / feedback without assuming stormwreck prep."""
        out = {"notes": [], "guidance": None, "feedback": [], "v1_prep": None, "mode": "off"}
        v2 = getattr(self.host, "director_v2", None)
        if v2 is not None:
            try:
                out["mode"] = v2.mode()
            except Exception:
                pass
            try:
                ext = v2.extend_state(session, {})
                if isinstance(ext, dict):
                    v2_notes = ext.get("v2_notes") or {}
                    out["notes"] = deepcopy(v2_notes.get("effective") or v2_notes.get("entries") or [])
                    out["guidance"] = deepcopy(ext.get("v2_guidance"))
                    out["feedback"] = deepcopy(ext.get("feedback") or [])
                    return out
            except Exception:
                pass
        v1 = getattr(self.host, "director", None)
        if v1 is not None:
            try:
                out["mode"] = v1.mode()
            except Exception:
                pass
            try:
                proj = v1.project(session)
                out["v1_prep"] = deepcopy(proj.get("prep"))
                notes = proj.get("notes")
                if isinstance(notes, dict):
                    out["notes"] = [deepcopy(notes)]
                out["guidance"] = deepcopy(proj.get("current_direction"))
            except Exception:
                pass
        return out

    def _extra_records(self, session):
        proj = self._director_projection(session)
        records = []
        seen = set()

        def add_record(ref, title, purpose, obj):
            if not ref or ref in seen or obj is None:
                return
            seen.add(ref)
            text = obj if isinstance(obj, str) else json.dumps(obj, ensure_ascii=False, indent=2)
            records.append(RecordMaterial(ref, "director", title, purpose, text, obj if isinstance(obj, (dict, list)) else {"text": text}))

        if proj["notes"]:
            add_record(
                "note:current",
                "当前局导演笔记",
                "当前分支的有效导演笔记（只读）",
                proj["notes"],
            )
        guidance = proj["guidance"]
        if isinstance(guidance, dict):
            gid = guidance.get("guidance_id") or guidance.get("direction_id") or "current"
            add_record(
                f"direction:{gid}",
                "当前有效演员指导",
                "当前对演员生效的导演指导（只读）",
                guidance,
            )
        for idx, fb in enumerate(proj["feedback"]):
            if not isinstance(fb, dict):
                continue
            fb_id = fb.get("feedback_id") or f"row-{idx + 1}"
            add_record(
                f"feedback:{fb_id}",
                f"场外导演反馈 {fb_id}",
                "已记录的场外导演反馈（只读）",
                fb,
            )
        if proj["v1_prep"] is not None:
            add_record(
                "prep:current",
                "模组导演底稿",
                "当前模组的初始导演底稿（只读）",
                proj["v1_prep"],
            )
        side_svc = getattr(self.host, "sidequest", None)
        if side_svc is not None:
            add_record(
                "sidequest:state",
                "当前支线与幕后底牌状态",
                "待用/进行中支线的表象边界与已收束支线的翻牌底牌（单盲保护，未收束支线对玩家盖牌）",
                side_svc.player_view(session),
            )
        return records

    def _game_state_payload(self, session, *, include_notes=True):
        scopes = ("presence", "clock", "party", "combat", "plot", "inventory")
        data = engine_ops.state_slice(session.state, scopes, revision=session.revision, scene=session.scene)
        module_id = _module_id_of(session)
        if module_id == "stormwreck" and getattr(self.host, "play", None) is not None:
            try:
                data["clock"] = self.host.play.clock(session)
            except Exception:
                pass
        camp = session.state.get("campaign") or {}
        out = {
            "game_id": session.game_id,
            "branch_id": session.branch_id,
            "module_id": module_id,
            "module_name": camp.get("name") or module_id or "",
            "revision": session.revision,
            "scene_id": (session.scene or {}).get("scene_id"),
            "beat_id": session.meta.get("current_beat"),
            "presence": data.get("presence"),
            "plot": data.get("plot"),
            "clock": data.get("clock"),
            "combat": data.get("combat"),
            "party": data.get("party"),
            "inventory": data.get("inventory"),
        }
        if include_notes:
            proj = self._director_projection(session)
            out["director"] = {
                "mode": proj["mode"],
                "notes": proj["notes"],
                "current_guidance": proj["guidance"],
                "recent_feedback": proj["feedback"][-8:],
            }
        return out

    def _build_context_brief(self, session):
        """Build a concise ~1-2k char situational brief for conversational context."""
        snapshot = self._game_state_payload(session, include_notes=True)
        lines = [
            f"- 局与分支：`{snapshot['game_id']}` / 分支 `{snapshot['branch_id']}`"
            f"（模组：{snapshot['module_name']} `{snapshot['module_id'] or '未知'}`）",
        ]
        plot = snapshot.get("plot") or {}
        presence = snapshot.get("presence") or {}
        lines.append(
            f"- 当前场况：地点 `{presence.get('location_id') or '未定'}`"
            f" · 场景 `{snapshot.get('scene_id') or '无'}`"
            f" · 幕/目标：{plot.get('act') or '未标注'} / {plot.get('objective') or '未标注'}"
        )
        combat = snapshot.get("combat") or {}
        if combat.get("active"):
            cur = (combat.get("current") or {}).get("name") or "未定"
            foes = ", ".join(
                f"{f.get('name')}({f.get('hp')}/{f.get('max')})"
                for f in (combat.get("foes") or [])[:6]
            )
            lines.append(f"- 战斗进行中：第 {combat.get('round', 1)} 轮，当前行动：{cur}；敌方：{foes or '无'}")
        else:
            lines.append("- 战斗状态：非战斗（自由探索/社交阶段）")
        party = snapshot.get("party") or []
        if party:
            p_desc = "；".join(
                f"{u.get('name')} HP {u.get('hp')}/{u.get('max')} AC {u.get('ac')}"
                + (f" [{','.join(u['conditions'])}]" if u.get("conditions") else "")
                for u in party[:8]
            )
            lines.append(f"- 队伍成员：{p_desc}")
        d_info = snapshot.get("director") or {}
        notes = d_info.get("notes") or []
        guidance = d_info.get("current_guidance")
        g_focus = guidance.get("focus") if isinstance(guidance, dict) else None
        lines.append(
            f"- 导演层状态：模式 `{d_info.get('mode')}` · 有效笔记 {len(notes)} 条"
            + (f" · 当前指导：{g_focus[:120]}" if g_focus else " · 当前无独立演员指导")
        )
        recent = []
        for event in reversed(session.effective_view()):
            etype = event.get("type")
            payload = event.get("payload") or {}
            if etype == "narration.rendered" and isinstance(payload.get("prose"), str):
                txt = payload["prose"].strip()
                if txt:
                    recent.append(f"叙述：{txt[-220:]}" if len(txt) > 220 else f"叙述：{txt}")
            elif etype in ("player.action", "npc.line") and isinstance(payload.get("text"), str):
                txt = payload["text"].strip()
                if txt:
                    who = "玩家" if etype == "player.action" else (payload.get("speaker") or "NPC")
                    recent.append(f"{who}：{txt[-180:]}" if len(txt) > 180 else f"{who}：{txt}")
            if len(recent) >= 3:
                break
        if recent:
            lines.append("- 最近几拍摘要：\n  " + "\n  ".join(reversed(recent)))
        return "\n".join(lines)

    # ── Public HTTP-facing API ──
    def state(self):
        with self.host.lock:
            self.host._require_ready()
            choices = list_director_model_choices(self.host.host_config)
            s = self.host.session
            if s is None:
                return {
                    "ok": True,
                    "game_id": None,
                    "branch_id": None,
                    "messages": [],
                    "active_job": None,
                    "model_choices": choices,
                }
            game_id, branch_id = s.game_id, s.branch_id
            store_path = self._store_path(s)
        with self._lock:
            store, dirty = self._load_store(store_path, game_id, branch_id)
            if dirty:
                self._save_store(store_path, store)
            active_job = None
            for rid, entry in self._active.items():
                if entry.get("game_id") == game_id and entry.get("branch_id") == branch_id:
                    job = store["requests"].get(rid)
                    if isinstance(job, dict) and job.get("status") == "running":
                        active_job = deepcopy(job)
                        live = self._live_streams.get(rid)
                        if live is not None:
                            active_job["live_stream"] = deepcopy(live)
                            active_job["tool_traces"] = deepcopy(live.get("tool_traces") or [])
                        break
            return {
                "ok": True,
                "game_id": game_id,
                "branch_id": branch_id,
                "messages": deepcopy(store["messages"]),
                "active_job": active_job,
                "model_choices": choices,
            }

    def send(self, body):
        payload = body if isinstance(body, dict) else {}
        request_id = self.host._require_request_id(payload)
        raw_text = payload.get("text")
        if not isinstance(raw_text, str) or not raw_text.strip():
            raise _error("VALIDATION", "请输入想对导演说的话。", 422, request_id=request_id)
        text = raw_text.strip()
        model_override = payload.get("model_override")
        if model_override is not None and not isinstance(model_override, dict):
            raise _error("MODEL_OVERRIDE_INVALID", "model_override 需要对象或 null。", 422, request_id=request_id)

        with self.host.lock:
            s = self.host._require_game()
            game_id, branch_id = s.game_id, s.branch_id
            module_id = _module_id_of(s)
            scene_id = (s.scene or {}).get("scene_id")
            beat_id = s.meta.get("current_beat")
            store_path = self._store_path(s)
            host_cfg = deepcopy(self.host.host_config)

            if self.adapter is not None:
                adapter = self.adapter
                model_info = {
                    "provider": getattr(adapter, "provider", "fake"),
                    "provider_id": model_override.get("provider_id") if isinstance(model_override, dict) else None,
                    "model": (model_override.get("model") if isinstance(model_override, dict) and model_override.get("model") else getattr(adapter, "model", None)),
                    "kind": "fake",
                    "effective_role": "director",
                    "overridden": bool(model_override),
                }
            else:
                adapter, model_info = resolve_director_adapter(
                    host_cfg,
                    secrets_lookup=self.host.secret_lookup,
                    model_override=model_override,
                    fallback_purpose="director",
                    transport=self.transport,
                )

            context_brief = self._build_context_brief(s)

            with self._lock:
                store, dirty = self._load_store(store_path, game_id, branch_id)
                if request_id in store["requests"]:
                    if dirty:
                        self._save_store(store_path, store)
                    existing_job = deepcopy(store["requests"][request_id])
                    existing_msg = next(
                        (
                            deepcopy(m)
                            for m in store["messages"]
                            if m.get("request_id") == request_id and m.get("role") == "user"
                        ),
                        None,
                    )
                    return {
                        "ok": True,
                        "job": existing_job,
                        "message": existing_msg,
                        "replayed": True,
                    }

                for rid, entry in self._active.items():
                    if entry.get("game_id") == game_id and entry.get("branch_id") == branch_id:
                        raise _error(
                            "DIRECTOR_AGENT_BUSY",
                            "导演正在回复上一条消息，请等待完成或先停止当前生成。",
                            409,
                            request_id=request_id,
                            active_request_id=rid,
                        )

                history = deepcopy(store["messages"][-_MAX_HISTORY_MESSAGES:])
                epoch = int(store.get("epoch") or 0)
                created_at = ev.now_iso()
                user_msg = {
                    "message_id": f"dam-{ev.new_ulid()}",
                    "role": "user",
                    "text": text,
                    "model": None,
                    "provider_id": None,
                    "tool_traces": [],
                    "proposals": [],
                    "created_at": created_at,
                    "request_id": request_id,
                }
                job = {
                    "request_id": request_id,
                    "game_id": game_id,
                    "branch_id": branch_id,
                    "status": "running",
                    "model": model_info.get("model"),
                    "provider_id": model_info.get("provider_id"),
                    "overridden": bool(model_info.get("overridden")),
                    "user_message_id": user_msg["message_id"],
                    "assistant_message_id": None,
                    "created_at": created_at,
                    "started_at": created_at,
                    "finished_at": None,
                    "error": None,
                    "usage": None,
                    "tool_traces": [],
                    "proposals": [],
                }
                store["messages"].append(user_msg)
                store["requests"][request_id] = job
                self._save_store(store_path, store)

                cancel_token = CancelToken()
                self._live_streams[request_id] = _live_stream_snapshot()
                self._active[request_id] = {
                    "game_id": game_id,
                    "branch_id": branch_id,
                    "cancel_token": cancel_token,
                    "thread": None,
                }

        run_ctx = {
            "request_id": request_id,
            "game_id": game_id,
            "branch_id": branch_id,
            "module_id": module_id,
            "scene_id": scene_id,
            "beat_id": beat_id,
            "epoch": epoch,
            "store_path": store_path,
            "adapter": adapter,
            "model_info": model_info,
            "context_brief": context_brief,
            "history": history,
            "text": text,
            "cancel_token": cancel_token,
        }

        if self.run_in_thread:
            worker = threading.Thread(
                target=self._run_job,
                args=(run_ctx,),
                name=f"dnd-director-agent:{request_id}",
                daemon=True,
            )
            with self._lock:
                if request_id in self._active:
                    self._active[request_id]["thread"] = worker
                self._threads.add(worker)
            worker.start()
            return {"ok": True, "job": deepcopy(job), "message": deepcopy(user_msg)}

        self._run_job(run_ctx)
        with self._lock:
            latest_store, _ = self._load_store(store_path, game_id, branch_id)
            final_job = deepcopy(latest_store["requests"].get(request_id) or job)
            return {"ok": True, "job": final_job, "message": deepcopy(user_msg)}

    def _run_job(self, ctx):
        request_id = ctx["request_id"]
        game_id = ctx["game_id"]
        branch_id = ctx["branch_id"]
        module_id = ctx["module_id"]
        store_path = ctx["store_path"]
        cancel_token = ctx["cancel_token"]
        proposals = []
        acc_chunks = []

        def on_delta(chunk):
            if not isinstance(chunk, str) or not chunk:
                return
            acc_chunks.append(chunk)
            preview = "".join(acc_chunks)
            with self._lock:
                stream = self._live_streams.get(request_id)
                if stream is not None:
                    stream["preview_text"] = preview
                    stream["char_count"] = len(preview)

        def on_tool_event(evt):
            if not isinstance(evt, dict):
                return
            with self._lock:
                stream = self._live_streams.get(request_id)
                if stream is None:
                    return
                if evt.get("status") == "running":
                    stream["active_tool"] = str(evt.get("label") or evt.get("name") or "")
                else:
                    stream["active_tool"] = None
                    traces = stream.setdefault("tool_traces", [])
                    traces.append(deepcopy(evt))

        material_session = None
        material_access = None
        material_scope = None

        def open_materials():
            if not _valid_scope_module_id(module_id):
                return None, None, None
            access = HostMaterialAccess(
                self.host,
                self.repo_root,
                extra_records=lambda sess: self._extra_records(sess),
                task_guard=lambda sess, _scope: [
                    row.get("event_id")
                    for row in sess.effective_view()
                    if str(row.get("type") or "").startswith("sidequest.")
                ],
            )
            scope = TaskScope(
                task_id=f"dnd-agent:{request_id}",
                purpose="director",
                game_id=game_id,
                branch_id=branch_id,
                module_id=module_id,
                domains=("methods", "module", "party", "events", "memory", "director"),
            )
            return access, scope, access.open_task(scope)

        def tool_executor(name, arguments):
            nonlocal material_access, material_scope, material_session
            args = arguments if isinstance(arguments, dict) else {}
            if name in (
                "materials_discover",
                "materials_search",
                "materials_read",
                "materials_links",
                "materials_follow",
            ):
                if material_session is None:
                    try:
                        material_access, material_scope, material_session = open_materials()
                    except MaterialError as exc:
                        return {"result": exc.reply(), "label": f"查阅资料受限（{name}）", "summary": exc.detail}
                if material_session is None:
                    return {
                        "result": MaterialError("invalid_scope", "当前局缺少有效模组资料根。").reply(),
                        "label": f"查阅资料受限（{name}）",
                        "summary": "无可用模组目录",
                    }
                res = material_session.dispatch(name, args)
                err_code = ((res.get("error") or {}).get("code")) if res.get("status") == "error" else None
                if err_code in ("task_stale", "source_changed", "catalog_changed"):
                    same_branch = False
                    with self.host.lock:
                        cur = self.host.session
                        same_branch = bool(
                            cur is not None
                            and cur.game_id == game_id
                            and cur.branch_id == branch_id
                            and _module_id_of(cur) == module_id
                        )
                    if same_branch:
                        try:
                            material_session = material_access.open_task(material_scope)
                            res = material_session.dispatch(name, args)
                        except MaterialError as exc:
                            res = exc.reply()
                label, summary = _material_trace_meta(name, args, res)
                return {"result": res, "label": label, "summary": summary}

            if name == "inspect_game_state":
                include_notes = args.get("include_notes")
                include_notes = True if include_notes is None else bool(include_notes)
                with self.host.lock:
                    cur = self.host.session
                    if cur is None or cur.game_id != game_id or cur.branch_id != branch_id:
                        return {
                            "result": {"status": "error", "error": {"code": "task_stale", "detail": "当前局或分支已切换。"}},
                            "label": "查看战局状态（已切换）",
                            "summary": "局或分支已切换",
                        }
                    snap = self._game_state_payload(cur, include_notes=include_notes)
                loc = ((snap.get("presence") or {}).get("location_id")) or "当前场景"
                party_n = len(snap.get("party") or [])
                return {
                    "result": snap,
                    "label": "查看当前战局与队伍状态",
                    "summary": f"{loc} · 队伍 {party_n} 人",
                }

            if name == "propose_director_update":
                summary = str(args.get("summary") or "").strip()
                guidance_text = str(args.get("guidance_text") or "").strip()
                notes_text = str(args.get("notes") or "").strip()
                if not summary:
                    return {
                        "result": {"status": "error", "error": {"code": "invalid_proposal", "detail": "summary 不能为空。"}},
                        "label": "整理导演提案失败",
                        "summary": "缺少摘要",
                    }
                if not guidance_text and not notes_text:
                    return {
                        "result": {
                            "status": "error",
                            "error": {"code": "invalid_proposal", "detail": "请至少填写 guidance_text 或 notes 其中一项具体内容。"},
                        },
                        "label": "整理导演提案失败",
                        "summary": "指导与笔记均为空",
                    }
                with self.host.lock:
                    cur = self.host.session
                    cur_scene = (cur.scene or {}).get("scene_id") if cur and cur.game_id == game_id and cur.branch_id == branch_id else ctx["scene_id"]
                    cur_beat = cur.meta.get("current_beat") if cur and cur.game_id == game_id and cur.branch_id == branch_id else ctx["beat_id"]
                scope_kind = _normalize_scope_kind(args.get("scope"), scene_id=cur_scene, beat_id=cur_beat)
                proposal = {
                    "proposal_id": f"prop-{ev.new_ulid()}",
                    "request_id": request_id,
                    "summary": summary,
                    "guidance_text": guidance_text,
                    "notes": notes_text,
                    "scope": scope_kind,
                    "scene_id": cur_scene,
                    "beat_id": cur_beat,
                    "applied": False,
                    "applied_at": None,
                    "feedback_id": None,
                    "event_id": None,
                }
                with self._lock:
                    proposals.append(proposal)
                return {
                    "result": {
                        "status": "ok",
                        "proposal": deepcopy(proposal),
                        "note": "提案卡片已就绪，等待玩家确认应用后才会写入游戏。",
                    },
                    "label": "整理导演指导/笔记更新提案",
                    "summary": summary,
                }

            if name == "prepare_sidequest_candidate":
                side_svc = getattr(self.host, "sidequest", None)
                if side_svc is None:
                    return {
                        "result": {"status": "error", "error": {"code": "sidequest_unavailable", "detail": "支线生成器未挂载。"}},
                        "label": "支线生成不可用",
                        "summary": "服务未挂载",
                    }
                try:
                    out = side_svc.generate({
                        "anchor_hint": str(args.get("anchor_hint") or "").strip(),
                        "concern_hint": str(args.get("concern_hint") or "").strip(),
                        "relation_hint": str(args.get("relation_hint") or "").strip(),
                        "scale": str(args.get("scale") or "small").strip(),
                        "use_symbol_seed": True if args.get("use_symbol_seed") is None else bool(args.get("use_symbol_seed")),
                    })
                    standby = out.get("standby") or {}
                    return {
                        "result": {
                            "status": "ok",
                            "standby": standby,
                            "truth_covered": True,
                            "note": "单盲盖牌支线候选已生成并放入「支线暗匣」待用，等待玩家确认进入（确认前对玩家盖住幕后底牌）。",
                        },
                        "label": f"已备支线《{standby.get('title') or '未命名'}》",
                        "summary": "已存入待用暗匣",
                    }
                except Exception as exc:
                    return {
                        "result": {"status": "error", "error": {"code": getattr(exc, "code", "sidequest_failed"), "detail": str(exc)}},
                        "label": "生成支线候选失败",
                        "summary": str(exc)[:60],
                    }

            return {
                "result": {"status": "error", "error": {"code": "unknown_tool", "detail": f"未知工具：{name}"}},
                "label": f"未知工具 {name}",
                "summary": "未提供该工具",
            }

        result = None
        unexpected_exc = None
        try:
            result = run_director_agent(
                adapter=ctx["adapter"],
                model_info=ctx["model_info"],
                system_prompt=_DND_DIRECTOR_SYSTEM,
                context_brief=ctx["context_brief"],
                history=ctx["history"],
                user_text=ctx["text"],
                tools=_tool_definitions(),
                tool_executor=tool_executor,
                cancel_token=cancel_token,
                on_delta=on_delta,
                on_tool_event=on_tool_event,
                max_steps=6,
            )
        except Exception as exc:
            unexpected_exc = exc
            if self.log is not None:
                self.log.exception("director_dnd_agent worker failed request_id=%s", request_id)
        finally:
            try:
                finished_at = ev.now_iso()
                with self._lock:
                    if unexpected_exc is not None:
                        if cancel_token.cancelled:
                            final_status = "cancelled"
                            err = {"kind": "cancelled", "detail": "已停止生成。"}
                        else:
                            final_status = "failed"
                            err = {"kind": "internal", "detail": f"{type(unexpected_exc).__name__}: {unexpected_exc}"}
                        reply_text = ""
                        actual_model = ctx["model_info"].get("model")
                        usage = None
                        traces = deepcopy((self._live_streams.get(request_id) or {}).get("tool_traces") or [])
                    else:
                        if cancel_token.cancelled or result.status == "cancelled":
                            final_status = "cancelled"
                            err = result.error or {"kind": "cancelled", "detail": "已停止生成。"}
                        elif result.status == "ok":
                            final_status = "completed"
                            err = None
                        else:
                            final_status = "failed"
                            err = result.error or {"kind": "failed", "detail": "导演调用未能完成。"}
                        reply_text = result.reply_text if final_status == "completed" else ""
                        actual_model = result.model or ctx["model_info"].get("model")
                        usage = deepcopy(result.usage)
                        traces = deepcopy(result.tool_traces or [])

                    if store_path.parent.is_dir():
                        store, _ = self._load_store(store_path, game_id, branch_id)
                        job = store["requests"].get(request_id)
                        if isinstance(job, dict) and int(store.get("epoch") or 0) == ctx["epoch"]:
                            job["status"] = final_status
                            job["model"] = actual_model
                            job["finished_at"] = finished_at
                            job["error"] = deepcopy(err)
                            job["usage"] = usage
                            job["tool_traces"] = deepcopy(traces)
                            job["proposals"] = deepcopy(proposals) if final_status == "completed" else []
                            if final_status == "completed":
                                assistant_msg = {
                                    "message_id": f"dam-{ev.new_ulid()}",
                                    "role": "assistant",
                                    "text": reply_text,
                                    "model": actual_model,
                                    "provider_id": ctx["model_info"].get("provider_id"),
                                    "tool_traces": deepcopy(traces),
                                    "proposals": deepcopy(proposals),
                                    "created_at": finished_at,
                                    "request_id": request_id,
                                }
                                job["assistant_message_id"] = assistant_msg["message_id"]
                                store["messages"].append(assistant_msg)
                            self._save_store(store_path, store)
            finally:
                with self._lock:
                    self._active.pop(request_id, None)
                    self._live_streams.pop(request_id, None)
                    self._threads.discard(threading.current_thread())

    def request_status(self, request_id):
        if not isinstance(request_id, str) or not request_id.strip():
            raise _error("VALIDATION", "缺 request_id", 422)
        request_id = request_id.strip()

        with self.host.lock:
            self.host._require_ready()
            s = self.host.session
            if s is None:
                raise _error("NO_GAME_OPEN", "没有打开的局（先 POST /game/open）", 409, request_id=request_id)
            game_id, branch_id = s.game_id, s.branch_id
            store_path = self._store_path(s)

        with self._lock:
            store, dirty = self._load_store(store_path, game_id, branch_id)
            if dirty:
                self._save_store(store_path, store)
            job = store["requests"].get(request_id)
            if not isinstance(job, dict):
                raise _error(
                    "DIRECTOR_AGENT_REQUEST_NOT_FOUND",
                    f"没有找到导演对话请求：{request_id}",
                    404,
                    request_id=request_id,
                )
            job_out = deepcopy(job)
            msg_out = None
            aid = job_out.get("assistant_message_id")
            if aid:
                msg_out = next(
                    (deepcopy(m) for m in store["messages"] if m.get("message_id") == aid),
                    None,
                )
            if job_out.get("status") == "running" and request_id in self._live_streams:
                live = deepcopy(self._live_streams[request_id])
                job_out["tool_traces"] = deepcopy(live.get("tool_traces") or [])
            elif msg_out is not None:
                live = _live_stream_snapshot(
                    preview_text=msg_out.get("text") or "",
                    active_tool=None,
                    tool_traces=msg_out.get("tool_traces") or [],
                )
            else:
                live = _live_stream_snapshot(
                    preview_text="",
                    active_tool=None,
                    tool_traces=job_out.get("tool_traces") or [],
                )
            return {
                "ok": True,
                "job": job_out,
                "live_stream": live,
                "message": msg_out,
            }

    def cancel(self, body):
        payload = body if isinstance(body, dict) else {}
        request_id = self.host._require_request_id(payload)
        with self.host.lock:
            s = self.host._require_game()
            game_id, branch_id = s.game_id, s.branch_id
            store_path = self._store_path(s)

        worker = None
        with self._lock:
            entry = self._active.get(request_id)
            if entry and entry.get("game_id") == game_id and entry.get("branch_id") == branch_id:
                entry["cancel_token"].cancel()
                stream = self._live_streams.get(request_id)
                if stream is not None:
                    stream["active_tool"] = None
                worker = entry.get("thread")
            else:
                store, dirty = self._load_store(store_path, game_id, branch_id)
                if dirty:
                    self._save_store(store_path, store)
                job = store["requests"].get(request_id)
                if not isinstance(job, dict):
                    raise _error(
                        "DIRECTOR_AGENT_REQUEST_NOT_FOUND",
                        f"没有找到导演对话请求：{request_id}",
                        404,
                        request_id=request_id,
                    )
                return {
                    "ok": True,
                    "request_id": request_id,
                    "cancelled": False,
                    "already_finished": True,
                    "status": job.get("status"),
                    "job": deepcopy(job),
                }

        if worker is not None and worker.is_alive():
            worker.join(timeout=0.25)

        with self._lock:
            store, _ = self._load_store(store_path, game_id, branch_id)
            job = store["requests"].get(request_id) or {}
            return {
                "ok": True,
                "request_id": request_id,
                "cancelled": True,
                "already_finished": False,
                "status": job.get("status") or "cancelling",
                "job": deepcopy(job),
            }

    def apply_proposal(self, body):
        payload = body if isinstance(body, dict) else {}
        request_id = self.host._require_request_id(payload)
        raw_pid = payload.get("proposal_id")
        if not isinstance(raw_pid, str) or not raw_pid.strip():
            raise _error("VALIDATION", "缺 proposal_id", 422, request_id=request_id)
        proposal_id = raw_pid.strip()

        with self.host.lock:
            s = self.host._require_game()
            game_id, branch_id = s.game_id, s.branch_id
            cur_scene_id = (s.scene or {}).get("scene_id")
            cur_beat_id = s.meta.get("current_beat")
            store_path = self._store_path(s)

            with self._lock:
                store, dirty = self._load_store(store_path, game_id, branch_id)
                if dirty:
                    self._save_store(store_path, store)
                job = store["requests"].get(request_id)
                if not isinstance(job, dict):
                    raise _error(
                        "DIRECTOR_PROPOSAL_NOT_FOUND",
                        "当前分支没有找到该导演提案请求。",
                        404,
                        request_id=request_id,
                    )
                target_prop = next(
                    (p for p in (job.get("proposals") or []) if isinstance(p, dict) and p.get("proposal_id") == proposal_id),
                    None,
                )
                if target_prop is None:
                    for msg in store["messages"]:
                        if msg.get("request_id") != request_id:
                            continue
                        target_prop = next(
                            (p for p in (msg.get("proposals") or []) if isinstance(p, dict) and p.get("proposal_id") == proposal_id),
                            None,
                        )
                        if target_prop is not None:
                            break
                if target_prop is None:
                    raise _error(
                        "DIRECTOR_PROPOSAL_NOT_FOUND",
                        f"没有找到提案：{proposal_id}",
                        404,
                        request_id=request_id,
                    )
                if target_prop.get("applied"):
                    return self.state()
                if target_prop.get("expired"):
                    raise _error(
                        "DIRECTOR_PROPOSAL_EXPIRED",
                        "该提案已过期，请让导演结合当前局势重新整理。",
                        409,
                        request_id=request_id,
                    )
                prop_scope = target_prop.get("scope") or "scene"
                if prop_scope == "beat" and target_prop.get("beat_id") and cur_beat_id != target_prop.get("beat_id"):
                    raise _error(
                        "DIRECTOR_PROPOSAL_EXPIRED",
                        "当前拍次已推进，该单拍提案已过期。",
                        409,
                        request_id=request_id,
                    )
                if prop_scope == "scene" and target_prop.get("scene_id") and cur_scene_id != target_prop.get("scene_id"):
                    raise _error(
                        "DIRECTOR_PROPOSAL_EXPIRED",
                        "当前已离开提案所在场景，该场景提案已过期。",
                        409,
                        request_id=request_id,
                    )
                prop_snapshot = deepcopy(target_prop)

            sections = []
            guidance_text = (prop_snapshot.get("guidance_text") or "").strip()
            notes_text = (prop_snapshot.get("notes") or "").strip()
            if guidance_text:
                sections.append(f"【给演员的后续指导】\n{guidance_text}")
            if notes_text:
                sections.append(f"【本局导演笔记】\n{notes_text}")
            combined_text = "\n\n".join(sections) or (prop_snapshot.get("summary") or "").strip()
            scope_kind = _normalize_scope_kind(prop_snapshot.get("scope"), scene_id=cur_scene_id, beat_id=cur_beat_id)

            v2 = getattr(self.host, "director_v2", None)
            feedback_id = None
            event_id = None
            if v2 is not None:
                fb_res = v2.feedback({
                    "request_id": f"agent-apply:{request_id}:{proposal_id}",
                    "text": combined_text,
                    "scope": {"kind": scope_kind},
                })
                fb_obj = (fb_res or {}).get("feedback") or {}
                feedback_id = fb_obj.get("feedback_id")
                event_id = fb_obj.get("event_id")
            else:
                expected_client_req_id = f"agent-apply:{request_id}:{proposal_id}"
                existing_env = next(
                    (
                        e for e in reversed(getattr(s.log, "events", None) or ())
                        if isinstance(e, dict)
                        and e.get("type") == "director.feedback_recorded"
                        and ((e.get("payload") or {}).get("client_request_id") == expected_client_req_id)
                    ),
                    None,
                )
                if existing_env is not None:
                    existing_payload = existing_env.get("payload") or {}
                    feedback_id = existing_payload.get("feedback_id")
                    event_id = existing_env.get("event_id")
                else:
                    feedback_id = s.next_id("fb")
                    scope_obj = {
                        "kind": scope_kind,
                        "scene_id": cur_scene_id if scope_kind in ("scene", "beat", "branch") else None,
                        "beat_id": cur_beat_id if scope_kind == "beat" else None,
                    }
                    record = {
                        "feedback_id": feedback_id,
                        "text": combined_text,
                        "scope": scope_obj,
                        "source": "out_of_character",
                        "not_character_speech": True,
                        "applies_to": "next_related_judgment",
                        "delivery": "once",
                        "target": {
                            "phase": "reference",
                            "event_id": None,
                            "beat_id": cur_beat_id,
                            "game_id": s.game_id,
                            "branch_id": s.branch_id,
                            "scene_id": cur_scene_id,
                        },
                        "client_request_id": expected_client_req_id,
                        "feedback_body": {"text": combined_text, "scope": {"kind": scope_kind}, "target": None},
                        "game_id": s.game_id,
                        "branch_id": s.branch_id,
                        "proposal_meta": {
                            "proposal_id": proposal_id,
                            "summary": prop_snapshot.get("summary") or "",
                            "guidance_text": guidance_text,
                            "notes": notes_text,
                        },
                    }
                    envs = self.host._commit(
                        s,
                        [ev.draft("director.feedback_recorded", record, source="author")],
                        request_id=f"director-feedback:{feedback_id}",
                        state_changed=False,
                        snapshot=False,
                    )
                    event_id = envs[0]["event_id"] if envs else None

            applied_at = ev.now_iso()
            with self._lock:
                store, _ = self._load_store(store_path, game_id, branch_id)
                for row in (store["requests"].get(request_id) or {}).get("proposals") or []:
                    if isinstance(row, dict) and row.get("proposal_id") == proposal_id:
                        row["applied"] = True
                        row["applied_at"] = applied_at
                        row["feedback_id"] = feedback_id
                        row["event_id"] = event_id
                for msg in store["messages"]:
                    if msg.get("request_id") != request_id:
                        continue
                    for row in msg.get("proposals") or []:
                        if isinstance(row, dict) and row.get("proposal_id") == proposal_id:
                            row["applied"] = True
                            row["applied_at"] = applied_at
                            row["feedback_id"] = feedback_id
                            row["event_id"] = event_id
                self._save_store(store_path, store)
            return self.state()

    def clear(self, body=None):
        _ = body
        with self.host.lock:
            s = self.host._require_game()
            game_id, branch_id = s.game_id, s.branch_id
            store_path = self._store_path(s)
            with self._lock:
                for rid, entry in list(self._active.items()):
                    if entry.get("game_id") == game_id and entry.get("branch_id") == branch_id:
                        entry["cancel_token"].cancel()
                        stream = self._live_streams.get(rid)
                        if stream is not None:
                            stream["active_tool"] = None
                store, _ = self._load_store(store_path, game_id, branch_id)
                store["epoch"] = int(store.get("epoch") or 0) + 1
                store["messages"] = []
                store["requests"] = {}
                self._save_store(store_path, store)
            return self.state()

    def shutdown(self, wait_s=None):
        with self._lock:
            for entry in self._active.values():
                entry["cancel_token"].cancel()
            for stream in self._live_streams.values():
                stream["active_tool"] = None
            threads = [t for t in self._threads if t.is_alive()]
        timeout = config.SHUTDOWN_WRITE_WAIT_S if wait_s is None else float(wait_s)
        if timeout > 0 and threads:
            deadline = time.monotonic() + timeout
            for t in threads:
                rem = deadline - time.monotonic()
                if rem <= 0:
                    break
                t.join(timeout=rem)
        with self._lock:
            for t in list(self._threads):
                if not t.is_alive():
                    self._threads.discard(t)
