"""记忆服务（棒 BS · 记忆 M1；《记忆系统设计v1.md》§2 四层、§3 决定 ①②⑤⑥、§4 M1 行；契约 2 §3.20、契约 3 §2.1 `standing`）。

数据流：
  host._commit 末尾 → `MemoryService.on_commit(host, s, envs)`（宿主锁内：只看这批事件的类型与"上次页之后"的字数，决定要不要起任务）
    → 工作线程：锁内取有效视图里上次页之后的一段（事件经 describe() 的人话 + 各拍正文 + 台词 + 在场名单 + 地点 + 日期），记下 epoch
    → 渲染 prompts/memory_extract.md → 适配器（`roles.memory`，没配就 `roles.beat`；密钥查找同叙述）→ 解析 + 校验（结构不合修复重试 1 次）
    → 锁内核对 epoch（局 / 分支 / 作废代次；晚到的不写）→ 一次 _commit：model.call_recorded(purpose="memory") → memory.page_written
  三种触发：(a) 上次页之后的正文（prose + 台词）累计 ≥ config.MEMORY_EXTRACT_MIN_CHARS；(b) 重要事件入账（开战 / 战斗结束 /
  带入生效 / 时间跳跃 / 换场，不足额也提）；(c) `POST /memory/extract {request_id, scene_id?}`。同一时刻只跑一个任务，后来的排队。
  派生（零模型调用、每拍重算）：页的 `source_event_ids` 任一被 record.voided 指向即停用；`standing`（在场要点）与 `retrieved` 的
  `memory_page` 命中都只看未停用的页。重开一局不恢复任务：下一次触发按"上次页之后"重算，天然续上。
  自动触发只在配置里有 `roles.memory` 或 `roles.beat`（或构造时给了适配器）时开；`rules.memory_auto=false` 可关；手动端点不受这两条管。
"""
import copy
import hashlib
import json
import os
import re
import threading
import time
import traceback

from . import config, engine_ops, events as ev, memory_verify
from .describe import describe
from .memory_facts import fact_ref, parse_ref, repair_aliases, superseded_refs
from .memory_index import Embeddings
from .memory_repair import carry_remaining_facts, merge_repair_facts, repair_plans, repair_summary
from . import memory_ui, memory_calls
from .memory_history import MemoryHistory, HISTORY_TYPES, inherited_pages
from .memory_knowledge import MemoryKnowledge, apply_revisions, DECLARED, REVISED, POLICY as KNOWLEDGE_POLICY
from .model_layer import (ModelRequest, CancelToken, RETRYABLE_KINDS, can_retry,
                          delivery_of, delivery_info, FakeAdapter, adapter_from_config, prepare_request)

HERE = os.path.dirname(os.path.abspath(__file__))
PROMPTS_DIR = os.path.join(HERE, "prompts")
MEMORY_FIXTURES_DIR = os.path.join(HERE, "fixtures", "memory")
PAGE_TYPE = "memory.page_written"
SKIP_TYPES = ("model.call_recorded", PAGE_TYPE, "await.input", "register.pinned", "beat.failed", "beat.cancelled", "record.voided", "branch.forked",
              "check.proposal_voided", "encounter.proposal_voided", DECLARED, REVISED) + HISTORY_TYPES
TEXT_TYPES = ("narration.rendered", "npc.line")
_TRIG_INTERNAL = ("request_id", "ticket", "empty_ok", "pass", "manual", "repair_key", "game_id", "branch_id",
                  'index_event_ids', '_index_commit_token', 'expected_index_version')


def public_trigger(trig):
    """触发信息进页 payload / 报告时去掉内部字段（ticket 不是 JSON）。"""
    return {k: v for k, v in (trig or {}).items() if k not in _TRIG_INTERNAL}


class InvalidExtraction(Exception):
    """提取输出坏到不能用（没有 summary、顶层不是对象……）。"""


# ══ 派生：页、停用、在场要点、检索命中（只读有效视图，不调模型）══
def voided_ids(view_all):
    out = set()
    for e in view_all:
        if e.get("type") == "record.voided":
            p = e.get("payload") or {}
            out.update(p.get("target_ids") or [])
            out.update(p.get("cascade") or [])
    return out


def pages(s, scene_id=None, view_all=None):
    """当前分支谱系里的记忆页，按 seq 升序；每页多 `active` 与 `deactivated`（来源被作废的那几条 id）。"""
    view_all = s.view() if view_all is None else view_all
    voided = voided_ids(view_all)
    out = []
    for e in view_all:
        if e.get("type") != PAGE_TYPE or e.get("event_id") in voided:
            continue
        p = e.get("payload") or {}
        if scene_id is not None and p.get("scene_id") != scene_id:
            continue
        hit = [i for i in (p.get("source_event_ids") or []) if i in voided]
        out.append({**p, "event_id": e.get("event_id"), "seq": e.get("seq"), "ts": e.get("ts"),
                    "active": not hit, "deactivated": None if not hit else {"reason": "source_voided", "voided_source_event_ids": hit}})
    if scene_id is None:
        out += inherited_pages(s)
    out.sort(key=lambda p: int(p.get("seq") or 0))
    return apply_revisions(s, out)


def active_pages(s, scene_id=None):
    return [p for p in pages(s, scene_id) if p["active"]]


def last_page_to(s, scene_id=None):
    """未停用页的最大区间终点（展示/兼容指标，不证明中间其他场来源已覆盖）。"""
    return max([int(p["seq_range"][1]) for p in active_pages(s, scene_id) if p.get("seq_range")] or [0])


def covered_source_ids(s):
    """来源覆盖以实际event_id为准；旧无来源字段的页只兼容其声明场景/区间。"""
    covered = set()
    view = s.effective_view()
    for p in active_pages(s):
        if isinstance(p.get("source_event_ids"), list):
            covered.update(p["source_event_ids"])
            continue
        rng = p.get("seq_range") or []
        if len(rng) != 2:
            continue
        lo, hi = int(rng[0]), int(rng[1])
        for e in view:
            if not lo <= int(e.get("seq") or 0) <= hi:
                continue
            scene = p.get("scene_id")
            if scene is None or scene in (e.get("scene_id"), (e.get("payload") or {}).get("scene_id")):
                covered.add(e.get("event_id"))
    return covered


def _clip(text, n):
    t = str(text or "")
    return t if len(t) <= n else t[:n]


def standing(s, *, unbounded=False):
    """在场要点：未停用的页里 status=open、kind 在 STANDING_KINDS 的 facts，按页新到旧，上限 STANDING_MAX，每条 ≤ STANDING_TEXT_MAX 字。
    T064 F2：已被较新事实显式替代（supersedes）或旧页兼容的“同 kind/同文本 resolved”替代的 open facts 不再常驻。"""
    all_pages = pages(s)
    active = [p for p in all_pages if p["active"]]
    superseded = superseded_refs(active, aliases=repair_aliases(all_pages))
    out, seen = [], set()
    for p in reversed(active):
        for n, f in enumerate(p.get("facts") or [], 1):
            if f.get("status") != "open" or f.get("kind") not in config.STANDING_KINDS:
                continue
            if fact_ref(p.get("page_id"), n) in superseded:
                continue
            key = (p.get("page_id"), n) if unbounded else (f.get("kind"), str(f.get("text") or "").strip())
            if not key[1] or key in seen:
                continue
            seen.add(key)
            out.append({"text": _clip(f.get("text"), config.STANDING_TEXT_MAX), "kind": f.get("kind"),
                        "subjects": list(f.get("subjects") or []), "conditions": str(f.get("conditions") or ""),
                        "status": "open", "known_by": list(f.get("known_by") or []),
                        "source": {"page_id": p.get("page_id"), "event_id": p.get("event_id"), "seq": p.get("seq"),
                                   "scene_id": p.get("scene_id"), "source_seqs": list(f.get("source_seqs") or []), "fact_n": n},
                        "date": p.get("date")})
            if not unbounded and len(out) >= config.STANDING_MAX:
                return out
    return out


def page_hits(page_list, needles, clip_n=None):
    """精确匹配扩到记忆页：在场人名 / 地点 / 专名命中页的 summary 或 facts.text → 一条 `kind=memory_page`（命中的 facts 原文，没命中 facts 就取摘要）。"""
    clip_n = clip_n or config.RETRIEVED_TEXT_MAX
    out = []
    for p in page_list:
        facts_hit = [str(f.get("text") or "") for f in (p.get("facts") or []) if any(n in str(f.get("text") or "") for n in needles)]
        summary = str(p.get("summary") or "")
        if not facts_hit and not any(n in summary for n in needles):
            continue
        text = "；".join(facts_hit) if facts_hit else summary
        out.append({"text": _clip(text, clip_n), "date": p.get("date"),
                    "source": {"event_id": p.get("event_id"), "seq": p.get("seq"), "scene_id": p.get("scene_id"), "page_id": p.get("page_id")},
                    "kind": "memory_page"})
    return out


# ══ 这一段的有效视图 → 提取输入 ══
def segment(s, scene_id=None, upto_seq=None, from_seq=None):
    """实际未覆盖来源到`upto_seq`的有效事件；`from_seq`给了就显式重读区间（旧洞修复）。
    返回 {from, to, events, beats, lines, chars, source_event_ids}；
    `scene_id` 给了只取那一场（信封 scene_id 或 payload.scene_id 对得上的）。"""
    view = s.effective_view()
    covered = covered_source_ids(s) if from_seq is None else set()
    if from_seq is None:
        frontier = last_page_to(s, scene_id) + 1
        gaps = [int(e.get("seq") or 0) for e in view
                if e.get("type") not in SKIP_TYPES and e.get("event_id") not in covered
                and (scene_id is None or scene_id in (e.get("scene_id"), (e.get("payload") or {}).get("scene_id")))]
        from_seq = min([frontier] + gaps)
    else:
        from_seq = int(from_seq)
    to_seq = int(upto_seq) if upto_seq is not None else (int(view[-1]["seq"]) if view else 0)
    evs, beats, lines, ids = [], [], [], []
    chars = 0
    for e in view:
        seq = int(e.get("seq") or 0)
        if seq < from_seq or seq > to_seq or e.get("type") in SKIP_TYPES or e.get("event_id") in covered:
            continue
        p = e.get("payload") or {}
        if scene_id is not None and e.get("scene_id") != scene_id and p.get("scene_id") != scene_id:
            continue
        ids.append(e.get("event_id"))
        t = e.get("type")
        if t == "narration.rendered":
            prose = str(p.get("prose") or "")
            chars += len(prose)
            beats.append({"seq": seq, "event_id": e.get("event_id"), "beat_id": e.get("beat_id"), "prose": prose})
        elif t == "npc.line":
            text = str(p.get("text") or "")
            chars += len(text)
            lines.append({"seq": seq, "event_id": e.get("event_id"), "speaker": p.get("npc_ref"), "text": text})
        else:
            evs.append({"seq": seq, "type": t, "text": describe(e).split("] ", 1)[-1]})
    return {"from": from_seq, "to": to_seq, "events": evs, "beats": beats, "lines": lines, "chars": chars, "source_event_ids": ids}


def present_names(s):
    raw = engine_ops.state_slice(s.state, ("party", "cast"), revision=s.revision, scene=s.scene)
    names = [p["name"] for p in raw["party"]]
    names += [c["name"] for c in raw["cast"]["social"] if c.get("name") not in names]
    return names


def build_packet(s, seg, call_id, trigger, scene_id, prior_pages, *, present=None,
                 idem_key=None, date_at=None, location_id=None):
    raw = engine_ops.state_slice(s.state, ("presence", "clock"), revision=s.revision, scene=s.scene)
    loc = raw["presence"]["location_id"] if location_id is None else location_id
    clock = (raw["clock"] or {})
    at = date_at if date_at is not None else {"day": clock.get("day", 0), "minute": clock.get("minute", 0)}
    names = present_names(s) if present is None else list(present)
    return {"memory_contract": config.MEMORY_CONTRACT, "call_id": call_id,
            "idempotency_key": idem_key or f"{s.game_id}:{s.branch_id}:{seg['to']}:memory:1",
            "game_id": s.game_id, "branch_id": s.branch_id, "mode": "memory",
            "trigger": trigger, "scene_id": scene_id, "location": {"location_id": loc},
            "date": {"at": at},
            "present": names, "seq_range": [seg["from"], seg["to"]],
            "prior_pages": [{"page_id": p.get("page_id"), "summary": p.get("summary")} for p in prior_pages],
            "events": seg["events"], "beats": seg["beats"], "lines": seg["lines"]}


def render_prompt(prompt_text, packet):
    user = ("这一段（JSON；`events` 是事件人话、`beats` 是各拍正文、`lines` 是台词，都带 `seq`；`present` 是在场名单；"
            "`prior_pages` 是之前几页的摘要，只作上下文，已记过的事只在有新变化时再记）：\n```json\n"
            + json.dumps(packet, ensure_ascii=False, indent=1)
            + "\n```\n\n只回复一个 JSON 对象：summary、facts、entities。")
    blocks = {"memory_extract": hashlib.sha256(prompt_text.encode("utf-8")).hexdigest()}
    return prompt_text, user, blocks


# ══ 校验（契约 3 §7.3 的"结构不合修复重试 1 次"在服务里；这里是确定性规则）══
def validate_extraction(out, present, seq_range, allowed_seqs=None):
    report = {"passed": True, "dropped": [], "fixed": [], "errors": []}
    if not isinstance(out, dict):
        raise InvalidExtraction("顶层不是对象")
    summary = out.get("summary")
    if not isinstance(summary, str) or not summary.strip():
        raise InvalidExtraction("summary 缺失或为空")
    facts_in = out.get("facts")
    if facts_in is None:
        facts_in = []
    if not isinstance(facts_in, list):
        raise InvalidExtraction("facts 不是数组")
    lo, hi = int(seq_range[0]), int(seq_range[1])
    allowed = None
    if allowed_seqs is not None:
        allowed = set()
        for x in allowed_seqs:
            try:
                allowed.add(int(x))
            except (TypeError, ValueError):
                continue
    present_set = {str(n) for n in present}
    facts = []
    for i, f in enumerate(facts_in):
        if not isinstance(f, dict) or not isinstance(f.get("text"), str) or not f["text"].strip():
            report["dropped"].append({"what": "fact", "reason": "malformed", "item": f}); continue
        if f.get("kind") not in config.MEMORY_FACT_KINDS:
            report["dropped"].append({"what": "fact", "reason": "kind_invalid", "item": f}); continue
        status = f.get("status")
        if status not in config.MEMORY_FACT_STATUSES:
            report["fixed"].append({"what": f"facts[{i}].status", "detail": f"{status!r} → open"})
            status = "open"
        subjects = [str(x) for x in f.get("subjects") or [] if isinstance(x, (str, int))] if isinstance(f.get("subjects"), list) else []
        known_raw = f.get("known_by") if isinstance(f.get("known_by"), list) else []
        known = [str(x) for x in known_raw if str(x) in present_set]
        lost = [str(x) for x in known_raw if str(x) not in present_set]
        if lost:
            report["fixed"].append({"what": f"facts[{i}].known_by", "detail": f"不在在场名单里，去掉：{lost}"})
        seqs_raw = f.get("source_seqs") if isinstance(f.get("source_seqs"), list) else []
        seqs, bad = [], []
        for x in seqs_raw:
            try:
                n = int(x)
            except (TypeError, ValueError):
                bad.append(x); continue
            if lo <= n <= hi and (allowed is None or n in allowed):
                seqs.append(n)
            else:
                bad.append(n)
        if bad:
            detail = f"不在本段允许的 seq 里，去掉：{bad}" if allowed is not None else f"不在本段 {lo}–{hi} 内，去掉：{bad}"
            report["fixed"].append({"what": f"facts[{i}].source_seqs", "detail": detail})
        cond = f.get("conditions")
        raw_sup = f.get("supersedes")
        if raw_sup is None:
            raw_sup = f.get("replaces")
        if isinstance(raw_sup, (str, dict)):
            raw_sup = [raw_sup]
        sup = []
        if isinstance(raw_sup, list):
            for x in raw_sup:
                parsed = parse_ref(x)
                if parsed:
                    ref = fact_ref(*parsed)
                    if ref not in sup:
                        sup.append(ref)
                elif x:
                    report["fixed"].append({"what": f"facts[{i}].supersedes", "detail": f"忽略非法引用：{x!r}"})
        fact = {"text": f["text"].strip(), "kind": f["kind"], "subjects": subjects,
                "conditions": cond.strip() if isinstance(cond, str) else "", "status": status,
                "known_by": known, "source_seqs": sorted(set(seqs))}
        if sup:
            fact["supersedes"] = sup
        facts.append(fact)
    ents = out.get("entities") if isinstance(out.get("entities"), list) else []
    entities = [str(x).strip() for x in ents if isinstance(x, (str, int)) and str(x).strip()]
    return {"summary": summary.strip(), "facts": facts, "entities": entities}, report


# ══ 服务 ══
class MemoryService:
    """`adapter` 给了就固定用它（测试 / 演示）；为 None 时每次任务按 `host.host_config` 解析：`roles.memory` → 没配就 `roles.beat`，
    映射成 `adapter_from_config` 认的形状；两者都没有 → 自动触发不开、手动端点回 MEMORY_NO_MODEL。"""

    def __init__(self, host, adapter=None, *, prompts_dir=None, run_in_thread=True, repair_retries=None,
                 transport_retries=None, embedding_adapter=None):
        self.host = host
        self.adapter = adapter
        self._cfg_adapter = None
        self._cfg_sig = None
        self.adapter_info = None
        self.prompts_dir = prompts_dir or PROMPTS_DIR
        self.run_in_thread = run_in_thread
        self.repair_retries = config.MODEL_REPAIR_RETRIES if repair_retries is None else repair_retries
        self.transport_retries = config.MODEL_TRANSPORT_RETRIES if transport_retries is None else transport_retries
        self.log = host.log
        self.embeddings = Embeddings(self, embedding_adapter)     # T-058：M2 索引接上（显式适配器给测试 / 演示）
        self._lock = threading.Lock()
        self._idle = threading.Condition(self._lock)
        self.current = None              # {"call_id", "trigger", "token", "thread", "started_at", "seq_range", "kind", "ticket"}
        self._queued = []                # 任务进行中到达的触发，按先后排队（同 kind 只留一条）
        self._chaining = 0               # _finish → _start 的交接深度：>0 时 busy / wait_idle 都不算空闲
        self._pass_requests = {}         # (game_id, branch_id, request_id) → ticket（进行中的 pass / reindex；同一请求重发等同一份报告）
        self.last_result = None          # {"call_id", "status", "error", "page_id", "dropped_reason"}
        self._last_result_scope = None
        self._repair_ui_receipts = {}    # Session生命周期绑定，未知GET不创建条目
        self._repair_ui_operations = {}  # 首次有效POST绑定意图/目标；计划失效也不能同ID换操作
        self.last_pass = None            # 最近一次 pass 的完整报告（只在内存，重启即丢）
        self._last_pass_scope = None     # last_pass 所属 (game_id, branch_id)；换局 / 换分支不展示旧报告
        self._cancel_gen = 0             # 取消代次：cancel_all 递增；任务认领 current 时在锁内核对，防止取消后启动已取出的候选
        self._cooldown_until = 0.0
        self._clearing_empty = False     # 清空会嵌套 _commit；由外层循环统一接手，不能递归清理
        self._recovering_material = False
        self._auto_scope = None          # 最近合法 open/正常事件授予的 (Session, game, branch, cancel_gen)
        self._index_commit_token = object()  # in-process on_commit provenance; never serialized or accepted from HTTP
        host.memory = self
        self.history = MemoryHistory(self)
        self.knowledge = MemoryKnowledge(self)
        if getattr(host, "session", None) is not None:
            memory_calls.sync_counters(host, host.session)

    # ── 适配器 ──
    def _prompt_text(self):
        with open(os.path.join(self.prompts_dir, "memory_extract.md"), encoding="utf-8") as f:
            return f.read().strip()

    @staticmethod
    def role_config(cfg):
        """Only an absent memory key inherits the explicitly configured beat role."""
        from .model_roles import resolve_role, as_adapter_config
        selection = resolve_role(cfg, 'memory')
        if selection['state'] != 'ready':
            return None, None
        return as_adapter_config(selection), selection['effective_role']

    def configured(self):
        from .model_roles import resolve_role
        return self.adapter is not None or resolve_role(self.host.host_config, 'memory')['state'] == 'ready'

    def current_adapter(self):
        if self.adapter is not None:
            return self.adapter
        from .model_roles import resolve_role, as_adapter_config
        selection = resolve_role(self.host.host_config, 'memory')
        if selection['state'] != 'ready':
            self._cfg_adapter = self._cfg_sig = self.adapter_info = None
            return None
        mapped, role = as_adapter_config(selection), selection['effective_role']
        sig = json.dumps(mapped, sort_keys=True, ensure_ascii=False, default=str)
        if sig != self._cfg_sig or self._cfg_adapter is None:
            lookup = getattr(self.host, "secret_lookup", None)
            ad, info = adapter_from_config(mapped, log=self.log, secrets_lookup=lookup if callable(lookup) else None, purpose="memory")
            prov = selection['provider']
            if info.get("kind") == "fake" and not prov.get("fixtures"):
                ad = FakeAdapter(fixtures_dir=MEMORY_FIXTURES_DIR)          # 假供应商没指定目录时用记忆自己的固定回复
            self._cfg_adapter, self.adapter_info = ad, {**info, "role": role,
                'role_mode': selection['mode'], 'configuration_sha': selection['configuration_sha']}
            self._cfg_sig = sig
        return self._cfg_adapter

    def describe(self):
        ad = self.current_adapter()
        if ad is None:
            from .model_roles import resolve_role
            selection = resolve_role(self.host.host_config, 'memory')
            if selection['state'] == 'invalid':
                return {'adapter': None, 'model': None, 'role': selection['effective_role'],
                        'configuration_state': 'invalid', 'mode': selection['mode'], 'issues': selection['issues']}
            return {"adapter": None, "model": None, "role": None}
        base = ad.describe() if callable(getattr(ad, "describe", None)) else {"adapter": getattr(ad, "provider", None), "model": getattr(ad, "model", None)}
        if self.adapter is not None:
            return {**base, 'role': 'explicit'}
        info = self.adapter_info or {}
        return {**base, 'role': info.get('role'), 'mode': info.get('role_mode'),
                'configuration_state': 'ready', 'configuration_sha': info.get('configuration_sha'), 'issues': []}

    # ── 状态 ──
    def busy(self):
        with self._lock:
            return self.current is not None or self._chaining > 0 or bool(self._queued)

    def wait_idle(self, timeout=30.0):
        with self._idle:
            deadline = time.time() + timeout
            while self.current is not None or self._chaining > 0 or self._queued:
                left = deadline - time.time()
                if left <= 0:
                    return False
                self._idle.wait(left)
            return True

    def cancel_all(self, wait_s=5.0):
        # 与零模型清理提交共用 Host 锁；先取消或先提交有确定边界。
        # 等待一定在 Host 锁外，worker 才能完成录制/收尾。
        with self.host.lock:
            with self._lock:
                self._cancel_gen += 1
                cur = self.current
                chaining = self._chaining > 0
                self._queued = []
                if cur is not None:
                    cur["token"].cancel()
        if cur is not None or chaining:
            self.wait_idle(wait_s)

    @staticmethod
    def epoch(s):
        """局 / 分支 / 作废代次：任何一个变了，进行中的任务结果就不落账。"""
        return (s.game_id, s.branch_id, len([e for e in s.view() if e.get("type") == "record.voided"]))

    def auto_enabled(self):
        return bool(self.host.rule("memory_auto")) and self.configured()

    def _auto_blocked(self):
        session = getattr(self.host, "session", None)
        return bool(getattr(self.host, "shutting_down", False)
                    or self._recovering_material
                    or getattr(self.host, "model_recovering", False)
                    or getattr(self.host, "closing", False)
                    or getattr(session, "storage_pending", None) is not None)

    def _trigger_allowed(self, trig):
        """自动入口和所有队列出口共用同一门；显式手动仍可在失败冷却内重试。"""
        if self._auto_blocked():
            return False
        if trig.get("kind") in ("manual", "pass", "reindex") or trig.get("manual"):
            return True
        return self.auto_enabled() and time.time() >= self._cooldown_until

    def _mark_auto_scope(self, s):
        with self._lock:
            self._auto_scope = (s, s.game_id, s.branch_id, self._cancel_gen)
            return self._cancel_gen

    def _auto_scope_gen(self, s):
        with self._lock:
            mark = self._auto_scope
            if (mark is not None and mark[0] is s and mark[1:3] == (s.game_id, s.branch_id)
                    and mark[3] == self._cancel_gen):
                return mark[3]
        return None

    def _pending_boundary(self, s):
        """从持久事件恢复尚未入页的换场职责，不用休眠队列冒充正在工作。

        冷却期间不自动重试；下次合法 commit/open 再按当前有效页重算，
        因此关开/晚到修复页不会丢掉短片段，也不会重复提取已覆盖正文。
        """
        for e in s.effective_view():
            if e.get("type") != "scene.left":
                continue
            seg = segment(s, upto_seq=e["seq"])
            if seg["beats"] or seg["lines"]:
                return self._stamp_scope(s, {"kind": "scene_left", "event_type": "scene.left", "event_id": e.get("event_id"),
                                            "seq": e["seq"], "scene_id": (e.get("payload") or {}).get("scene_id")})
        return None

    # ── 挂点：_commit 末尾（宿主锁内）──
    def on_commit(self, host, s, envs):
        if (host.session is not s or self._clearing_empty or self._auto_blocked() or not self.auto_enabled()
                or time.time() < self._cooldown_until):
            return
        # 修复优先，但不能吞掉同批的正常提取职责：repair 忙时 _request 会排队，
        # 等 repair/_finish 让出单飞槽后再补 scene.left / 重要事件 / 字数页。
        normal_event = any(e.get("type") not in SKIP_TYPES or e.get("type") == "branch.forked" for e in envs)
        if normal_event:
            cancel_gen = self._mark_auto_scope(s)
        else:
            # 旧调用的 cancelled 录制/作废等记账不能自己复活已取消的自动职责。
            cancel_gen = self._auto_scope_gen(s)
            if cancel_gen is None:
                return
        with self._lock:
            reindex_record = not normal_event and (self.current or {}).get("kind") == "reindex"
        self._auto_repair(s, cancel_gen=cancel_gen, empty_only=reindex_record)
        if reindex_record:
            return                                       # 重建自身的派生记账不是新的模型工作授权
        trig = self._pending_boundary(s)
        for e in envs:
            if trig is not None and trig.get("kind") == "scene_left":
                break
            t = e.get("type"); p = e.get("payload") or {}
            if t == "scene.left":
                trig = {"kind": "scene_left", "event_type": t, "event_id": e.get("event_id"), "seq": e.get("seq"), "scene_id": p.get("scene_id")}
                break
            if trig is None and (t in config.MEMORY_TRIGGER_EVENT_TYPES
                                 or (t == "engine.combat" and p.get("kind") in config.MEMORY_TRIGGER_COMBAT_KINDS)):
                trig = {"kind": "event", "event_type": t, "event_id": e.get("event_id"), "seq": e.get("seq")}
                if t == "engine.combat":
                    trig["detail"] = p.get("kind")
        if trig is None:
            if not any(e.get("type") in TEXT_TYPES for e in envs):
                return
            trig = self._chars_trigger(s)
            if trig is None:
                return
        index_events = [e['event_id'] for e in envs if e.get('type') == 'constraint.expired'
                        and e.get('event_id') and e.get('branch_id') == s.branch_id]
        if index_events:
            trig['index_event_ids'] = index_events
            trig['_index_commit_token'] = self._index_commit_token
        self._request(s, trig)

    def _chars_trigger(self, s):
        seg = segment(s)
        if seg["chars"] >= config.MEMORY_EXTRACT_MIN_CHARS and seg["beats"]:
            return self._stamp_scope(s, {"kind": "chars", "chars": seg["chars"], "seq": seg["to"]})
        return None

    def _repair_trigger(self, s, manual=False):
        """第一个可执行的修复单元 → trigger；等待替换/无正文的单元跳过。"""
        if not manual and (not self.auto_enabled() or time.time() < self._cooldown_until):
            return None
        plans = repair_plans(pages(s), s.view(), voided_ids(s.view()))
        for plan in plans:
            if plan.get("readiness") in ("awaiting_replacement", "closed_empty", "needs_review"):
                continue
            lo, hi = plan["target_range"]
            seg = segment(s, None, hi, from_seq=lo)
            if not (seg["beats"] or seg["lines"]):
                continue
            return {"kind": "repair", "repair_of": list(plan.get("repair_of") or []),
                    "repair_key": plan.get("repair_key"), "game_id": s.game_id,
                    "branch_id": s.branch_id, "scene_id": plan.get("scene_id"),
                    "seq": hi, "range": [lo, hi]}
        return None

    def _repair_none_reason(self, s):
        plans = repair_plans(pages(s), s.view(), voided_ids(s.view()))
        if not plans:
            return "nothing_to_repair"
        if any(p.get("readiness") == "closed_empty" for p in plans):
            return "closed_empty"
        if any(p.get("readiness") == "needs_review" for p in plans):
            return "needs_review"
        if any(p.get("readiness") == "awaiting_replacement" for p in plans):
            return "awaiting_replacement"
        return "no_text"

    def _clear_empty_repair(self, s, plan, request_id, *, remember=True):
        """旧页内容已全部撤回且无存活正文：零模型调用，作废旧页事件并留清理记录。"""
        host = self.host
        by_id = {p.get("page_id"): p for p in pages(s)}
        targets = [by_id[pid].get("event_id") for pid in plan.get("page_ids") or []
                   if pid in by_id and by_id[pid].get("event_id")]
        if not targets:
            response = {"ok": True, "request_id": request_id, "started": False,
                        "status": "empty", "reason": "already_cleared",
                        "page_ids": list(plan.get("page_ids") or []), "model_calls": 0}
            if remember:
                host._remember(s, request_id, response)
            return response
        draft = ev.draft("record.voided", {
            "target_ids": targets, "reason": "memory_repair_empty",
            "page_ids": list(plan.get("page_ids") or []),
            "repair_of": list(plan.get("repair_of") or []),
            "range": list(plan.get("target_range") or []),
            "derived_by": "memory_repair",
        }, source="narrator")
        envs = host._commit(s, [draft], request_id=f"memory-repair-empty:{request_id}",
                            state_changed=False, snapshot=False)
        response = {"ok": True, "request_id": request_id, "started": False,
                    "status": "empty", "reason": "cleared_empty",
                    "page_ids": list(plan.get("page_ids") or []),
                    "event_id": envs[-1]["event_id"] if envs else None, "model_calls": 0}
        if remember:
            host._remember(s, request_id, response)
        return response

    def _stamp_scope(self, s, trig):
        """队列任务带上所属局 / 分支，旧 worker 收尾时只清自己那一代。"""
        trig.setdefault("game_id", s.game_id)
        trig.setdefault("branch_id", s.branch_id)
        return trig

    @staticmethod
    def _in_scope(trig, s):
        return (s is not None and trig.get("game_id") == s.game_id
                and trig.get("branch_id") == s.branch_id)

    def _request_repair(self, s, trig):
        """repair 专用入队：current/queued 同 repair_key 去重；返回是否已交给单飞槽。"""
        if self._auto_blocked():
            return False
        key = trig.get("repair_key")
        self._stamp_scope(s, trig)
        with self._lock:
            cur = self.current
            if cur is not None or self._chaining > 0 or self._queued:
                if (cur is not None and cur.get("kind") == "repair" and cur.get("repair_key") == key
                        and cur.get("session") is s and self._in_scope(cur, s)):
                    return True
                if any(q.get("kind") == "repair" and q.get("repair_key") == key and self._in_scope(q, s)
                       for q in self._queued):
                    return True
                self._queued.append(trig)
                return True
            cancel_gen = self._cancel_gen
        return self._start(s, trig, cancel_gen) is not None

    def _auto_repair(self, s, allow_during_handoff=False, cancel_gen=None, empty_only=False):
        """自动路径：closed_empty 零模型清空；ready/abandoned 启动 repair。
        → "handled"（已启动/排队/清空）/False。awaiting 与 needs_review 不自动动。"""
        with self.host.lock:
            if (self.host.session is not s or self._clearing_empty or self._auto_blocked()
                    or not self.auto_enabled() or time.time() < self._cooldown_until):
                return False
            with self._lock:
                if cancel_gen is not None and self._cancel_gen != cancel_gen:
                    return False
            cleared = False
            seen = set()
            self._clearing_empty = True
            try:
                while True:
                    plans = repair_plans(pages(s), s.view(), voided_ids(s.view()))
                    empty = next((p for p in plans if p.get("readiness") == "closed_empty"), None)
                    if empty is None:
                        break
                    with self._lock:
                        if self.current is not None or (self._chaining > 0 and not allow_during_handoff):
                            break                         # 只延后空清理，不能吞掉同次正常事件的新ready职责
                    key = (empty.get("repair_key"), tuple(empty.get("page_ids") or []))
                    if key in seen:
                        break                              # 必须每次有实际进展，坏计划不能死循环
                    seen.add(key)
                    response = self._clear_empty_repair(s, empty, s.next_id("mr"))
                    if response.get("reason") != "cleared_empty":
                        break
                    cleared = True
            finally:
                self._clearing_empty = False
            if empty_only:
                return "cleared" if cleared else False     # reindex只接本地空清理，不凭重建额外启动模型
            trig = self._repair_trigger(s)
            if trig is not None and self._request_repair(s, trig):
                return "handled"
            return "cleared" if cleared else False

    def on_open(self, host, s):
        """game_open 后立即尝试修复；不阻塞（生产默认工作线程）。"""
        memory_calls.sync_counters(host, s)
        if host.session is not s or self._auto_blocked() or not self.auto_enabled():
            return None
        cancel_gen = self._mark_auto_scope(s)
        handled = self._auto_repair(s, cancel_gen=cancel_gen)
        trig = self._pending_boundary(s)
        if trig is not None and time.time() >= self._cooldown_until:
            self._request(s, trig)
        return handled

    def _request(self, s, trig):
        self._stamp_scope(s, trig)
        with self._lock:
            if self.current is not None or self._chaining > 0 or self._queued:
                if trig["kind"] != "chars" and not any(q["kind"] == trig["kind"] and q.get("event_id") == trig.get("event_id")
                                                       and self._in_scope(q, s) for q in self._queued):
                    self._queued.append(trig)
                return None
            cancel_gen = self._cancel_gen
        return self._start(s, trig, cancel_gen)

    def _resume_queue(self, s):
        """旧 worker 退出后，接手新 Session / 新分支在自己的队列里的任务。"""
        with self.host.lock:
            if self.host.session is not s or self._auto_blocked():
                return
            cancel_gen = self._auto_scope_gen(s)
            if cancel_gen is not None:
                self._auto_repair(s, allow_during_handoff=True, cancel_gen=cancel_gen)
            if cancel_gen is not None and self.auto_enabled() and time.time() >= self._cooldown_until:
                boundary = self._pending_boundary(s)
                if boundary is not None:
                    self._request(s, boundary)
        while True:
            with self._idle:
                if (self._auto_blocked() or self.host.session is not s
                        or self.current is not None):
                    return
                idx = next((i for i, q in enumerate(self._queued) if self._in_scope(q, s)), None)
                if idx is None:
                    return
                nxt = self._queued.pop(idx)
                # 从取出到 _start 之间不能让 wait_idle 误以为已经空闲；任务真正落到
                # current 后再交还这份占位。
                self._chaining += 1
                cancel_gen = self._cancel_gen
                self._idle.notify_all()
            try:
                if not self._trigger_allowed(nxt):
                    continue
                if self._start(s, nxt, cancel_gen) is not None:
                    return
            finally:
                with self._idle:
                    self._chaining -= 1
                    self._idle.notify_all()

    # ── 手动端点 ──
    def extract(self, body):
        from .host import HostError
        host = self.host
        with host.lock:
            s = host._require_game()
            request_id = host._require_request_id(body)
            cached = host._cached(s, request_id)
            if cached is not None:
                return cached
            scene_id = body.get("scene_id")
            if scene_id is not None and not isinstance(scene_id, str):
                raise HostError("VALIDATION", 422, "scene_id 要么不给，要么是字符串", request_id=request_id)
            if self.current_adapter() is None:
                raise HostError("MEMORY_NO_MODEL", 409, "没有可用的提取模型：配置里要有 roles.memory 或 roles.beat", request_id=request_id)
            with self._lock:
                running = self.current
                chaining = self._chaining
                queued = bool(self._queued)
                cancel_gen = self._cancel_gen
            if running is not None or chaining or queued:
                raise HostError("MEMORY_IN_PROGRESS", 409, "上一页还在提取中", request_id=request_id,
                                call_id=running["call_id"] if running is not None else None)
            seg = segment(s, scene_id)
            if not seg["beats"] and not seg["lines"]:
                response = {"ok": True, "request_id": request_id, "started": False, "reason": "nothing_to_extract",
                            "seq_range": [seg["from"], seg["to"]], "scene_id": scene_id}
                host._remember(s, request_id, response)
                return response
            trig = {"kind": "manual", "request_id": request_id, "scene_id": scene_id, "seq": seg["to"]}
            call_id = self._start(s, trig, cancel_gen)
            if call_id is None:
                response = {"ok": True, "request_id": request_id, "started": False, "reason": "cancelled",
                            "seq_range": [seg["from"], seg["to"]], "scene_id": scene_id}
                host._remember(s, request_id, response)
                return response
            response = {"ok": True, "request_id": request_id, "started": True, "call_id": call_id,
                        "seq_range": [seg["from"], seg["to"]], "scene_id": scene_id}
            host._remember(s, request_id, response)
            return response

    # ── T-058：边界一次过 pass（提取 → 补索引 → 来源自检）与整份重建 ──
    def _noop_report(self, request_id, call_id, status, reason):
        return {"ok": True, "request_id": request_id, "call_id": call_id, "status": status,
                "extract": {"status": status, "reason": reason, "page_id": None},
                "index": {"status": "skipped", "reason": status},
                "verify": {"status": "skipped", "reason": status}, "elapsed_ms": 0, "partial": False}

    @staticmethod
    def _pass_key(s, request_id):
        """pass / reindex 的请求身份：局 + 分支 + request_id。换局 / 换分支不串旧票。"""
        return (s.game_id, s.branch_id, request_id)

    def _wait_ticket(self, s, request_id, key, ticket, call_id):
        """锁外等 ticket（工作线程要拿宿主锁提交，锁内等会死锁）。
        超时只结束本次 HTTP 等待：ticket 留在 _pass_requests，后台完成后由 _finish 写最终报告；重试会等到同一份。"""
        ticket["done"].wait(config.MEMORY_PASS_WAIT_S)
        report = ticket.get("report")
        if report is None:
            return {"ok": True, "request_id": request_id, "call_id": call_id, "status": "running",
                    **({'scope': copy.deepcopy(ticket['public_scope'])} if ticket.get('public_scope') else {}),
                    "extract": {"status": "running"}, "index": {"status": "pending"},
                    "verify": {"status": "pending"}, "elapsed_ms": int(config.MEMORY_PASS_WAIT_S * 1000),
                    "partial": False,
                    "note": "等待超时；任务仍在跑，用 GET /view/memory 看 last_pass / task"}
        report = dict(report)
        report["request_id"] = request_id
        if ticket.get('public_scope'):
            report['scope'] = copy.deepcopy(ticket['public_scope'])
        # 锁序：宿主锁 → 本对象锁；只写回票据所属的局 / 分支
        with self.host.lock:
            if self.host.session is s and s.branch_id == ticket.get("branch_id"):
                self.host._remember(s, request_id, report)
            with self._lock:
                if self._pass_requests.get(key) is ticket:
                    self._pass_requests.pop(key, None)
        return report

    def run_pass_new(self, body):
        return self.run_pass(body, require_scope=True)

    def run_pass(self, body, *, require_scope=False):
        """POST /memory/pass {request_id, scene_id?}：一次边界任务（提取 → 补索引 → verify），**锁外等最终报告**返回。
        同一请求进行中重发等同一份；完成后重放回缓存里的最终报告（不是 started 回执）；忙 → 409。"""
        from .host import HostError
        host = self.host
        body = body or {}
        request_id = host._require_request_id(body)
        with host.lock:
            s = host._require_game()
            if require_scope or 'scope' in body:
                memory_ui.validate_scope(s, body.get('scope'), request_id)
                memory_ui.require_writable(s, request_id)
            cached = host._cached(s, request_id)
            if cached is not None:
                return cached
            if require_scope:
                prior = host.model_attempt_status(s, owner=memory_calls.EXTRACT, request_id=request_id)
                with self._lock:
                    running = self._pass_requests.get(self._pass_key(s, request_id))
                if prior and running is None:
                    return {'ok': True, 'request_id': request_id, 'scope': memory_ui.scope_of(s),
                            'status': 'recorded', 'model_attempts': prior, 'retry_automatically': False}
            scene_id = body.get("scene_id")
            if scene_id is not None and not isinstance(scene_id, str):
                raise HostError("VALIDATION", 422, "scene_id 要么不给，要么是字符串", request_id=request_id)
            if self.current_adapter() is None:
                raise HostError("MEMORY_NO_MODEL", 409, "没有可用的提取模型：配置里要有 roles.memory 或 roles.beat",
                                request_id=request_id)
            key = self._pass_key(s, request_id)
            start_now = False
            with self._lock:
                ticket = self._pass_requests.get(key)
                if ticket is not None:
                    call_id = ticket.get("call_id")
                elif self.current is not None or self._chaining > 0 or self._queued:
                    raise HostError("MEMORY_IN_PROGRESS", 409, "上一页还在处理中", request_id=request_id,
                                    call_id=(self.current or {}).get("call_id"))
                else:
                    ticket = {"done": threading.Event(), "report": None, "call_id": None,
                              "game_id": s.game_id, "branch_id": s.branch_id, "request_id": request_id}
                    if require_scope:
                        ticket['public_scope'] = memory_ui.scope_of(s)
                    self._pass_requests[key] = ticket
                    call_id = None
                    cancel_gen = self._cancel_gen
                    start_now = True
            if start_now:
                # _start 在 self._lock 外调：run_in_thread=False 时它会同步跑完 _run → _finish（_finish 要拿这把锁）
                trig = {"kind": "pass", "request_id": request_id, "scene_id": scene_id,
                        "pass": True, "empty_ok": True, "ticket": ticket}
                call_id = self._start(s, trig, cancel_gen)
                ticket["call_id"] = call_id
                if call_id is None:
                    with self._lock:
                        if self._pass_requests.get(key) is ticket:
                            self._pass_requests.pop(key, None)
                    report = self._noop_report(request_id, None, "dropped", "session_closed")
                    if require_scope:
                        report['scope'] = memory_ui.scope_of(s)
                    host._remember(s, request_id, report)
                    return report
        return self._wait_ticket(s, request_id, key, ticket, call_id)

    def _repair_ui_response(self, entry):
        """只复制已有结果/票据；不认领工作、不修改回执。"""
        with self._lock:
            ticket = entry.get("ticket") or {}
            result = entry.get("result") or ticket.get("report")
            result = copy.deepcopy(result) if result is not None else None
            call_id = ticket.get("call_id")
        if result is not None:
            return {**result, "request_id": entry["request_id"], "scope": dict(entry["scope"]),
                    **copy.deepcopy(entry.get("operation") or {})}
        return {"ok": True, "request_id": entry["request_id"], "scope": dict(entry["scope"]),
                "started": True, "call_id": call_id, "status": "running",
                **copy.deepcopy(entry.get("operation") or {})}

    def repair_status(self, body):
        """M3d只读回执；未知ID不读旧缓存、不创建票据，也不触发修复。"""
        host = self.host
        body = body or {}
        request_id = host._require_request_id(body)
        with host.lock:
            s = host._require_game()
            scope = memory_ui.validate_scope(s, body.get("scope"), request_id)
            entry = self._repair_ui_receipts.get(memory_ui.receipt_key(scope, request_id))
            result = self._repair_ui_response(entry) if entry is not None else None
            status = "unknown" if result is None else "running" if result.get("status") == "running" else "complete"
            return {"ok": True, "request_id": request_id, "scope": scope, "status": status,
                    "result": None if status in ("unknown", "running") else result}

    def run_repair(self, body=None, *, wait=True, require_scope=False):
        """修复一个可执行单元并等最终报告；手动路径不要求 memory_auto。
        closed_empty 是不需要模型的本地清理；只有 ready/abandoned 才要求 adapter。
        没有可执行单元 → started=false + reason；忙 → 409；晚到/关局不写半页。"""
        from .host import HostError
        host = self.host
        body = body or {}
        request_id = host._require_request_id(body)
        ui_scope = ui_key = ui_operation = entry = None
        with host.lock:
            s = host._require_game()
            if require_scope:
                ui_scope = memory_ui.validate_scope(s, body.get("scope"), request_id)
                memory_ui.require_writable(s, request_id)
                ui_key = memory_ui.receipt_key(ui_scope, request_id)
                ui_operation = memory_ui.repair_operation(body, request_id)
                original = self._repair_ui_operations.get(ui_key)
                if original is not None and original != ui_operation:
                    raise HostError("MEMORY_REQUEST_CONFLICT", 409, "这次请求已绑定其他记忆操作，请重新选择",
                                    request_id=request_id)
                self._repair_ui_operations[ui_key] = copy.deepcopy(ui_operation)
                entry = self._repair_ui_receipts.get(ui_key)
                if entry is not None:
                    return self._repair_ui_response(entry)
            else:
                cached = host._cached(s, request_id)
                if cached is not None:
                    return cached

            def terminal(response, *, remember=True):
                if ui_scope is not None:
                    response = {**response, "scope": dict(ui_scope), **copy.deepcopy(ui_operation)}
                    self._repair_ui_receipts[ui_key] = {"scope": dict(ui_scope), "request_id": request_id,
                                                        "operation": copy.deepcopy(ui_operation),
                                                        "result": copy.deepcopy(response)}
                elif remember:
                    host._remember(s, request_id, response)
                return response

            if self._auto_blocked():
                return terminal({"ok": True, "request_id": request_id, "started": False, "reason": "cancelled"},
                                remember=False)
            plans = repair_plans(pages(s), s.view(), voided_ids(s.view()))
            if ui_operation is not None and ui_operation["intent"] == "clear_empty":
                # 同一Host锁内校验并清理点击时的完整单元。绝不回落到其他ready或模型路径。
                empty = next((p for p in plans if p.get("readiness") == "closed_empty"
                              and sorted(set(p.get("page_ids") or [])) == ui_operation["target_page_ids"]), None)
                if empty is None:
                    raise HostError("MEMORY_PLAN_CHANGED", 409, "这组空项已变化，请刷新后重新选择", request_id=request_id)
                with self._lock:
                    if self.current is not None or self._chaining > 0 or self._queued:
                        raise HostError("MEMORY_IN_PROGRESS", 409, "上一页还在处理中", request_id=request_id,
                                        call_id=(self.current or {}).get("call_id"))
                clearing = self._clearing_empty
                self._clearing_empty = True
                try:
                    result = self._clear_empty_repair(s, empty, request_id, remember=False)
                finally:
                    self._clearing_empty = clearing
                return terminal(result, remember=False)
            trig = self._repair_trigger(s, manual=True)
            if trig is None:
                empty = next((p for p in plans if p.get("readiness") == "closed_empty"), None)
                if empty is not None:
                    with self._lock:
                        if self.current is not None or self._chaining > 0 or self._queued:
                            raise HostError("MEMORY_IN_PROGRESS", 409, "上一页还在处理中", request_id=request_id,
                                            call_id=(self.current or {}).get("call_id"))
                    result = self._clear_empty_repair(s, empty, request_id, remember=ui_scope is None)
                    return terminal(result, remember=False)
                response = {"ok": True, "request_id": request_id, "started": False,
                            "reason": self._repair_none_reason(s)}
                return terminal(response)
            if self.current_adapter() is None:
                raise HostError("MEMORY_NO_MODEL", 409, "没有可用的提取模型：配置里要有 roles.memory 或 roles.beat",
                                request_id=request_id)
            key = ui_key if ui_scope is not None else self._pass_key(s, request_id)
            start_now = False
            with self._lock:
                ticket = self._pass_requests.get(key)
                if ticket is not None:
                    call_id = ticket.get("call_id")
                elif self.current is not None or self._chaining > 0 or self._queued:
                    raise HostError("MEMORY_IN_PROGRESS", 409, "上一页还在处理中", request_id=request_id,
                                    call_id=(self.current or {}).get("call_id"))
                else:
                    ticket = {"done": threading.Event(), "report": None, "call_id": None,
                              "game_id": s.game_id, "branch_id": s.branch_id, "request_id": request_id}
                    if ui_scope is not None:
                        ticket.update(memory_ui_scope=dict(ui_scope), request_key=ui_key)
                    self._pass_requests[key] = ticket
                    call_id = None
                    cancel_gen = self._cancel_gen
                    start_now = True
            if ui_scope is not None:
                entry = {"scope": dict(ui_scope), "request_id": request_id, "operation": copy.deepcopy(ui_operation),
                         "ticket": ticket, "result": None}
                self._repair_ui_receipts[ui_key] = entry
            if start_now:
                trig = {**trig, "request_id": request_id, "ticket": ticket, "manual": True}
                call_id = self._start(s, trig, cancel_gen) if wait else self._start(s, trig, cancel_gen, force_thread=True)
                ticket["call_id"] = call_id
                if call_id is None:
                    with self._lock:
                        if self._pass_requests.get(key) is ticket:
                            self._pass_requests.pop(key, None)
                    response = {"ok": True, "request_id": request_id, "started": False, "reason": "cancelled"}
                    return terminal(response)
            if not wait:
                if entry is None:
                    entry = {"scope": memory_ui.scope_of(s), "request_id": request_id, "ticket": ticket}
                return self._repair_ui_response(entry)
        if ui_scope is not None:
            ticket["done"].wait(config.MEMORY_PASS_WAIT_S)
            with host.lock:
                return self._repair_ui_response(entry)
        return self._wait_ticket(s, request_id, key, ticket, call_id)

    def run_reindex_new(self, body):
        return self.reindex_new(body)

    def reindex_new(self, body):
        """Explicit current-space rebuild; field validation precedes the old worker path."""
        from .host import HostError
        if (not isinstance(body, dict) or set(body) != {'request_id', 'scope', 'expected_index_version'}
                or not isinstance(body.get('scope'), dict) or set(body['scope']) != {'game_id', 'branch_id', 'session_id'}
                or not re.fullmatch(r'[a-f0-9]{16}', str(body.get('expected_index_version') or ''))):
            raise HostError('VALIDATION', 422, '重建需要当前手札、请求编号与刚读取的索引版本。')
        return self.reindex(body, require_scope=True, expected_index_version=body['expected_index_version'])

    def reindex(self, body, *, require_scope=False, expected_index_version=None):
        """POST /memory/reindex {request_id}：整份重建当前分支谱系的索引；锁外等最终报告。
        与 pass / 补索引共用同一个单飞槽（忙 → 409），写文件走 MemoryIndex 自己的锁。"""
        from .host import HostError
        host = self.host
        body = body or {}
        request_id = host._require_request_id(body)
        with host.lock:
            s = host._require_game()
            if require_scope or 'scope' in body:
                memory_ui.validate_scope(s, body.get('scope'), request_id)
                memory_ui.require_writable(s, request_id)
            if require_scope:
                prior_rows = host.model_attempt_entries(s, owner=memory_calls.INDEX, request_id=request_id)
                if prior_rows:
                    if any(item['input_identity'].get('index_version') != expected_index_version
                           for row in prior_rows for item in row['attempts']):
                        raise HostError('MEMORY_REQUEST_CONFLICT', 409, '原重建请求属于不同索引空间，请查询原请求。')
                else:
                    from .memory_index import index_version_for
                    adapter, info = self.embeddings.adapter()
                    if adapter is None or index_version_for(info) != expected_index_version:
                        raise HostError('MEMORY_PLAN_CHANGED', 409, '检索连接或空间已变化，请重新读取后再选择重建。')
            cached = host._cached(s, request_id)
            if cached is not None:
                return {**cached, 'scope': memory_ui.scope_of(s)} if require_scope else cached
            key = self._pass_key(s, request_id)
            with self._lock:
                prior_ticket = self._pass_requests.get(key)
            prior = host.model_attempt_status(s, owner=memory_calls.INDEX, request_id=request_id)
            if prior and prior_ticket is None:
                return {'ok': True, 'request_id': request_id, 'status': 'recorded', 'replayed': True,
                        'model_attempts': prior, 'retry_automatically': False,
                        **({'scope': memory_ui.scope_of(s)} if require_scope else {})}
            if body.get('confirm_unknown') is None:
                self.embeddings.require_index_handoff(s)
            handoff = None
            if body.get('confirm_unknown') is not None and prior_ticket is None:
                handoff = self.embeddings.confirm_new_index(s, body)
            start_now = False
            with self._lock:
                ticket = self._pass_requests.get(key)
                if ticket is not None:
                    call_id = ticket.get("call_id")
                elif self.current is not None or self._chaining > 0 or self._queued:
                    raise HostError("MEMORY_IN_PROGRESS", 409, "有任务在进行中，等它结束再重建", request_id=request_id,
                                    call_id=(self.current or {}).get("call_id"))
                else:
                    ticket = {"done": threading.Event(), "report": None, "call_id": None,
                              "game_id": s.game_id, "branch_id": s.branch_id, "request_id": request_id}
                    if require_scope:
                        ticket['public_scope'] = memory_ui.scope_of(s)
                    self._pass_requests[key] = ticket
                    call_id = None
                    cancel_gen = self._cancel_gen
                    start_now = True
            if start_now:
                trig = {"kind": "reindex", "request_id": request_id, "ticket": ticket, 'confirmed_unknown': handoff,
                        'handoff_refs': self.embeddings.handoff_refs(s), 'expected_index_version': expected_index_version}
                call_id = self._start_task(s, trig, self._run_reindex, cancel_gen)
                ticket["call_id"] = call_id
                if call_id is None:
                    with self._lock:
                        if self._pass_requests.get(key) is ticket:
                            self._pass_requests.pop(key, None)
                    report = self._noop_report(request_id, None, "dropped", "session_closed")
                    host._remember(s, request_id, report)
                    return report
        return self._wait_ticket(s, request_id, key, ticket, call_id)

    def view_memory(self, scene_id=None, *, game_id=None, branch_id=None):
        """GET /view/memory[?scene_id=]：页列表 + 修复意图摘要。
        `repair` 始终按整个分支算（旧洞可能跨 scene）；`scene_id` 只过滤 `pages`。"""
        host = self.host
        with host.lock:
            s = host._require_game()
            memory_ui.validate_view_target(s, game_id, branch_id)
            scope = memory_ui.scope_of(s)
            view_all = s.view()
            page_list = pages(s, scene_id, view_all=view_all)
            repair = repair_summary(pages(s, view_all=view_all), view_all, voided_ids(view_all))
            with self._lock:
                cur = self.current
                current_here = cur is not None and cur.get("session") is s and self._in_scope(cur, s)
                task = None if not current_here else {"call_id": cur["call_id"], "kind": cur.get("kind"),
                                                 "trigger": public_trigger(cur["trigger"]), "seq_range": cur["seq_range"],
                                                 "elapsed_ms": int((time.time() - cur["started_at"]) * 1000)}
                queued = [public_trigger(q) for q in self._queued if self._in_scope(q, s)]
                chaining = self._chaining > 0
                pass_here = self._last_pass_scope is not None and self._last_pass_scope[:2] == (s.game_id, s.branch_id)
                if game_id is not None or branch_id is not None:
                    pass_here = self._last_pass_scope == (s.game_id, s.branch_id, s.session_id)
                last_pass = self.last_pass if pass_here else None   # legacy历史报告兼容；显式UI目标严格绑定Session
                last_result = self.last_result if self._last_result_scope == scope else None
                busy = self.current is not None or self._chaining > 0 or bool(self._queued)
            index_view = self.embeddings.view(s)
            public_index = {key: index_view.get(key) for key in ('index_version', 'model', 'dimensions', 'provider',
                'entries', 'pending', 'expected', 'requires_reindex', 'can_reindex', 'block_reason', 'embedding_space')}
            return {"ok": True, "revision": s.revision, "game_id": s.game_id, "scope": scope,
                    "read_only": memory_ui.read_only(s), "busy": busy, "branch_id": s.branch_id, "scene_id": scene_id,
                    "pages": page_list, "last_page_to": last_page_to(s, scene_id),
                    "pending_chars": segment(s, scene_id)["chars"],
                    "task": task, "chaining": chaining, "queued": queued, "last_result": last_result,
                    "last_pass": last_pass, "auto": self.auto_enabled(), "model": self.describe(),
                    "repair": repair,
                    'model_attempts': [row for row in host.model_attempt_status(s)
                        if row.get('owner', '').startswith('memory.')],
                    'producer_materials': self.materials_view(s), 'index': public_index}

    def _check_material(self, s, row, item):
        from .host import HostError
        from .model_attempts import ModelAttempts
        material = (item.get('result') or {}).get('producer_material')
        if not isinstance(material, dict):
            raise HostError('MEMORY_MATERIAL_UNAVAILABLE', 409, '原记录只有模型原件，没有已校验的记忆页材料；不会重新解释或调用模型。')
        body = copy.deepcopy(material)
        expected = body.pop('sha256', None)
        claim = ModelAttempts._claim(row['binding'], item)
        if (material.get('schema') != 'memory-page-material/1' or material.get('type') != 'memory_page'
                or material.get('version') != 1 or memory_calls.digest(body) != expected
                or material.get('claim') != claim or material.get('scope') != claim['scope']
                or material['scope'] != {'game_id': s.game_id, 'branch_id': s.branch_id}):
            raise HostError('MEMORY_MATERIAL_INVALID', 409, '原记忆页材料的完整性或来源身份不符，当前未改动。')
        draft = material.get('page_draft') or {}
        payload = draft.get('payload') or {}
        if (draft.get('type') != PAGE_TYPE or not isinstance(draft.get('event_id'), str)
                or draft.get('call_id') != (item.get('audit_base') or {}).get('call_id')
                or payload.get('model_call_id') != draft.get('call_id')
                or not re.fullmatch(r'mp-\d+', str(payload.get('page_id') or ''))
                or payload.get('branch_id') != s.branch_id):
            raise HostError('MEMORY_MATERIAL_INVALID', 409, '原记忆页草稿身份无效。')
        actual = next((event for event in s.log.events if event.get('event_id') == draft['event_id']), None)
        if actual is not None:
            if actual.get('type') != PAGE_TYPE or actual.get('payload') != payload or actual.get('branch_id') != s.branch_id:
                raise HostError('MEMORY_MATERIAL_ID_CONFLICT', 409, '原页事件编号已有其他内容，当前未改动。')
            return material, claim, True
        if any(event.get('type') == PAGE_TYPE and event.get('payload', {}).get('page_id') == payload['page_id'] for event in s.log.events):
            raise HostError('MEMORY_MATERIAL_ID_CONFLICT', 409, '原页编号已有其他内容，当前未改动。')
        if (material.get('contracts') != {'memory': config.MEMORY_CONTRACT, 'knowledge': KNOWLEDGE_POLICY}
                or payload.get('knowledge_policy') != KNOWLEDGE_POLICY
                or material.get('business_signature') != self._material_business_signature(s)):
            raise HostError('MEMORY_MATERIAL_CONTEXT_CHANGED', 409, '原页校验后的正文或规则已变化，请核对原件；当前未发布旧页。')
        view = {event['event_id']: event for event in s.effective_view()}
        sources = material.get('sources') or []
        if (not sources or sorted(source.get('event_id') for source in sources) != sorted(set(payload.get('source_event_ids') or []))
                or any(source.get('event_id') not in view or memory_calls.digest(view[source['event_id']]) != source.get('sha256') for source in sources)):
            raise HostError('MEMORY_MATERIAL_SOURCE_CHANGED', 409, '原页的有效来源已变化，当前未发布。')
        repair = material.get('repair_binding') or {}
        if repair.get('repair_key'):
            plans = repair_plans(pages(s), s.view(), voided_ids(s.view()))
            if not any(plan.get('repair_key') == repair['repair_key'] and
                       sorted(plan.get('page_ids') or []) == sorted(repair.get('page_ids') or []) for plan in plans):
                raise HostError('MEMORY_MATERIAL_REPAIR_CHANGED', 409, '原修复目标已变化，当前未发布旧修复页。')
        if set(payload.get('source_event_ids') or []) & covered_source_ids(s):
            raise HostError('MEMORY_MATERIAL_SUPERSEDED', 409, '这些来源已有另一份记忆页，请先核对现页。')
        return material, claim, False

    def materials_view(self, s):
        from .model_attempts import ModelAttempts
        out = []
        for row in self.host.model_attempt_entries(s, owner=memory_calls.EXTRACT):
            for item in row['attempts']:
                claim = ModelAttempts._claim(row['binding'], item)
                material = (item.get('result') or {}).get('producer_material') or {}
                data = {'model_operation_id': claim['operation_id'], 'attempt_id': claim['attempt_id'],
                    'material_sha256': material.get('sha256'),
                    'page_id': (material.get('page_draft') or {}).get('payload', {}).get('page_id'),
                    'can_recover_locally': False, 'reason': 'no_frozen_page_material'}
                if material:
                    try:
                        _, _, written = self._check_material(s, row, item)
                        data.update(can_recover_locally=not written, reason='already_written' if written else 'ready')
                    except Exception as exc:
                        data['reason'] = getattr(exc, 'code', 'MEMORY_MATERIAL_INVALID')
                out.append(data)
        return out

    def recover_material(self, body):
        """Explicit local publication of one previously frozen producer draft."""
        from .host import HostError
        host = self.host
        with host.lock:
            s = host._require_game()
            rid = host._require_request_id(body)
            memory_ui.validate_scope(s, body.get('scope'), rid)
            memory_ui.require_writable(s, rid)
            if (not re.fullmatch(r'[a-f0-9]{64}', str(body.get('model_operation_id') or ''))
                    or not re.fullmatch(r'[a-f0-9]{32}', str(body.get('attempt_id') or ''))
                    or not re.fullmatch(r'[a-f0-9]{64}', str(body.get('expected_material_sha256') or ''))):
                raise HostError('VALIDATION', 422, '本地恢复需要原记忆材料与完整身份。')
            state = next((state for state in host.model_attempt_status(s, owner=memory_calls.EXTRACT)
                          if state['operation_id'] == body['model_operation_id']), None)
            if state is None:
                raise HostError('MEMORY_MATERIAL_UNAVAILABLE', 409, '请先打开原手札与分支查询材料。')
            row = host.model_attempt_entries(s, owner=memory_calls.EXTRACT, operation_key=state['operation_key'])[0]
            item = next((item for item in row['attempts'] if item['attempt_id'] == body['attempt_id']), None)
            if item is None:
                raise HostError('MEMORY_MATERIAL_UNAVAILABLE', 409, '原尝试编号没有记忆材料。')
            material, claim, written = self._check_material(s, row, item)
            if material['sha256'] != body['expected_material_sha256']:
                raise HostError('MEMORY_MATERIAL_CHANGED', 409, '当前材料与所选摘要不同，请重新查回。')
            draft = material['page_draft']
            cached = host._cached(s, rid)
            if cached is not None and not (cached.get('material_sha256') == material['sha256']
                    or any(event.get('event_id') == draft['event_id'] for event in cached.get('events') or [])):
                raise HostError('MEMORY_REQUEST_CONFLICT', 409, '同一次本地恢复已绑定其他材料。')
            if not written:
                if self.busy():
                    raise HostError('MEMORY_IN_PROGRESS', 409, '记忆任务仍在工作，请等待后再收好原页。')
                actual = {event['event_id']: event for event in s.log.events}
                audits = []
                for audit in item.get('audits') or []:
                    old = actual.get(audit['event_id'])
                    if old is not None and (old.get('payload') != audit.get('payload') or old.get('type') != audit['type']):
                        raise HostError('MEMORY_MATERIAL_ID_CONFLICT', 409, '原审计编号已有其他内容。')
                    if old is None:
                        audits.append(copy.deepcopy(audit))
                memory_calls.sync_counters(host, s)
                self._recovering_material = True
                try:
                    host._commit(s, audits + [copy.deepcopy(draft)], request_id=rid, state_changed=False, snapshot=False)
                    memory_calls.mark(host, s, [claim], s.log.events)
                finally:
                    self._recovering_material = False
            response = {'ok': True, 'status': 'already_written' if written else 'recovered', 'local_only': True,
                'request_id': rid, 'scope': memory_ui.scope_of(s), 'page_id': draft['payload']['page_id'],
                'event_id': draft['event_id'], 'model_operation_id': claim['operation_id'], 'attempt_id': claim['attempt_id'],
                'material_sha256': material['sha256'], 'model_calls': 0}
            host._remember(s, rid, response)
            return response

    def history_preview(self, body):
        return self.history.preview(body)

    def history_import(self, body):
        return self.history.install(body)

    def history_groups(self):
        return self.history.groups()

    def history_inherit(self, body):
        return self.history.inherit(body)

    def history_source(self, page_id):
        return self.history.source(page_id)

    def history_process(self, body):
        return self.history.process(body)

    def history_process_status(self, job_id):
        return self.history.process_status(job_id)

    def history_recover(self, body):
        return self.history.recover(body)

    def knowledge_declare(self, body):
        return self.knowledge.declare(body)

    def fact_revise(self, body):
        return self.knowledge.revise(body)

    def view_standing(self):
        host = self.host
        with host.lock:
            s = host._require_game()
            return {"ok": True, "revision": s.revision, "branch_id": s.branch_id, "standing": standing(s)}

    def view_memory_page(self, page_id):
        """GET /view/memory/page?page_id=：回到原文（含作废事件；fact 来源标模型自指）。"""
        from .host import HostError
        with self.host.lock:
            s = self.host._require_game()
            if not isinstance(page_id, str) or not page_id.strip():
                raise HostError("VALIDATION", 422, "缺 page_id")
            out = memory_verify.open_page(self.host, s, page_id.strip())
            if out is None:
                raise HostError("MEMORY_PAGE_UNKNOWN", 404, "没有这一页：%s" % page_id)
            return out

    def view_memory_verify(self, page_id=None):
        """GET /view/memory/verify[?page_id=]：来源 / 索引健康检查（只读）。"""
        from .host import HostError
        pid = None
        if page_id is not None and str(page_id).strip():
            pid = str(page_id).strip()
        with self.host.lock:
            s = self.host._require_game()
            out = memory_verify.verify_all(self.host, s, embeddings=self.embeddings, page_id=pid)
            if out is None:
                raise HostError("MEMORY_PAGE_UNKNOWN", 404, "没有这一页：%s" % pid)
            return out

    def view_memory_index(self):
        """GET /view/memory/index：索引条目数、pending、embedding 状态（只读；会加载本版本索引文件）。"""
        with self.host.lock:
            s = self.host._require_game()
            out = self.embeddings.view(s)
            out.update({"ok": True, "revision": s.revision, "game_id": s.game_id,
                        "branch_id": s.branch_id, "scope": memory_ui.scope_of(s)})
            return out

    # ── 任务 ──
    def _start_task(self, s, trig, worker, cancel_gen=None):
        """把任意 worker(s, trig, call_id, token) 放进同一个单飞槽（reindex 用）；返回 call_id | None。"""
        host = self.host
        with host.lock:
            if host.session is not s:
                return None
            memory_calls.sync_counters(host, s)
            call_id = s.next_id("mc")
            token = CancelToken()
            with self._lock:
                if self.current is not None:
                    return None                           # 单飞：已有任务在跑，不覆盖 current
                if cancel_gen is not None and self._cancel_gen != cancel_gen:
                    return None                           # 取消后不再认领旧候选
                self.current = {"call_id": call_id, "trigger": trig, "token": token, "thread": None,
                                "started_at": time.time(), "seq_range": None, "session": s,
                                "game_id": s.game_id, "branch_id": s.branch_id,
                                "kind": trig.get("kind"), "ticket": trig.get("ticket"),
                                "cancel_gen": self._cancel_gen}
        host._push_frame({"frame": "memory.status", "call_id": call_id, "status": "running", "kind": trig.get("kind")})
        args = (s, trig, call_id, token)
        if self.run_in_thread:
            th = threading.Thread(target=worker, args=args, name=f"memory-{call_id}", daemon=True)
            with self._lock:
                if self.current is not None and self.current.get("call_id") == call_id:
                    self.current["thread"] = th
            th.start()
        else:
            worker(*args)
        return call_id

    def _resolve_repair(self, s, trig):
        """锁内重算当前分支的修复计划；只返回仍存在且可执行的 plan 及其上下文。"""
        current_pages = pages(s)
        view_all = s.view()
        plans = repair_plans(current_pages, view_all, voided_ids(view_all))
        if not plans:
            return None
        plan = None
        key = trig.get("repair_key")
        if key:
            plan = next((p for p in plans if p.get("repair_key") == key), None)
        wanted = tuple(trig.get("repair_of") or [])
        if plan is None and wanted:
            plan = next((p for p in plans if tuple(p.get("repair_of") or []) == wanted), None)
        if plan is None or plan.get("readiness") == "awaiting_replacement":
            return None
        by_id = {p.get("page_id"): p for p in current_pages}
        old_pages = [by_id[pid] for pid in plan.get("page_ids") or [] if pid in by_id]
        if not old_pages:
            return None
        lo, hi = plan["target_range"]
        seg = segment(s, None, hi, from_seq=lo)
        if not (seg["beats"] or seg["lines"]):
            return None
        allowed = set()
        for group in ("events", "beats", "lines"):
            for item in seg.get(group) or []:
                try:
                    allowed.add(int(item.get("seq")))
                except (TypeError, ValueError):
                    continue
        present = []
        for page in old_pages:
            for name in page.get("present") or []:
                if name not in present:
                    present.append(name)
        for name in present_names(s):
            if name not in present:
                present.append(name)
        latest = max(old_pages, key=lambda p: int(p.get("seq") or 0))
        date = latest.get("date") if isinstance(latest.get("date"), dict) else None
        return {"plan": plan, "pages": old_pages, "seg": seg, "allowed_seqs": allowed,
                "present": present, "date": date, "location_id": latest.get("location_id")}

    def _start(self, s, trig, cancel_gen=None, *, force_thread=False):
        host = self.host
        with host.lock:
            if self._auto_blocked() or host.session is not s:
                return None
            if not self._trigger_allowed(trig):
                return None
            # 身份必须在候选构造/入队时冻结；认领时不能从可变Session给旧候选补新分支。
            if "game_id" in trig or "branch_id" in trig:
                if not self._in_scope(trig, s):
                    return None
            elif trig.get("kind") not in ("manual", "pass") and not trig.get("manual"):
                return None                               # 自动候选缺身份则fail-closed
            with self._lock:
                if self.current is not None:
                    return None                               # 单飞：已有任务在跑，不覆盖 current
                if cancel_gen is not None and self._cancel_gen != cancel_gen:
                    return None                               # 取消后不再认领旧候选
            repair_ctx = None
            if trig.get("kind") == "repair":
                repair_ctx = self._resolve_repair(s, trig)
                if repair_ctx is None:
                    return None
                seg = repair_ctx["seg"]
                scene_id = repair_ctx["plan"].get("scene_id")
                page_scene = scene_id or (s.scene or {}).get("scene_id")
                prior = []
                present = repair_ctx["present"]
                idem = (f"{s.game_id}:{s.branch_id}:{seg['to']}:memory:repair:"
                        f"{repair_ctx['plan']['repair_key']}")
                date_at = (repair_ctx.get("date") or {}).get("at")
                location_id = repair_ctx.get("location_id")
            else:
                scene_id = trig.get("scene_id") if trig["kind"] in ("manual", "pass", "scene_left") else None
                upto = trig.get("seq") if trig["kind"] in ("event", "scene_left") else None
                seg = segment(s, scene_id if trig["kind"] in ("manual", "pass") else None, upto)
                page_scene = scene_id if trig["kind"] == "scene_left" else (scene_id or (s.scene or {}).get("scene_id"))
                prior = active_pages(s)[-2:]
                present = idem = date_at = location_id = None
            has_text = bool(seg["beats"] or seg["lines"])
            if not has_text and not trig.get("empty_ok"):
                return None                                   # 这一段没有正文也没有台词（只有引擎事件）→ 没东西可记
            adapter = self.current_adapter()
            if adapter is None:
                return None
            memory_calls.sync_counters(host, s)
            call_id = s.next_id("mc")
            packet = build_packet(s, seg, call_id, public_trigger(trig), page_scene, prior,
                                  present=present, idem_key=idem, date_at=date_at,
                                  location_id=location_id) if has_text else None
            epoch0 = self.epoch(s)
            token = CancelToken()
            with self._lock:
                if self.current is not None:
                    return None
                if cancel_gen is not None and self._cancel_gen != cancel_gen:
                    return None
                self.current = {"call_id": call_id, "trigger": trig, "token": token, "thread": None, "started_at": time.time(),
                                "seq_range": [seg["from"], seg["to"]], "kind": trig.get("kind"), "ticket": trig.get("ticket"),
                                "session": s, "game_id": s.game_id, "branch_id": s.branch_id,
                                "repair_key": trig.get("repair_key"), "cancel_gen": self._cancel_gen}
        host._push_frame({"frame": "memory.status", "call_id": call_id, "status": "running",
                          "seq_range": [seg["from"], seg["to"]], "kind": trig.get("kind")})
        args = (s, packet, seg, page_scene, trig, call_id, token, epoch0, adapter, repair_ctx)
        if self.run_in_thread or force_thread:
            th = threading.Thread(target=self._run, args=args, name=f"memory-{call_id}", daemon=True)
            with self._lock:
                if self.current is not None and self.current.get("call_id") == call_id:
                    self.current["thread"] = th
            th.start()
        else:
            self._run(*args)
        return call_id

    def _cache_pass_report(self, s, ticket, report):
        """完成方把终态写进请求缓存；只写回票据所属的局 / 分支，晚到结果不串新上下文。"""
        request_id = report.get("request_id")
        if not request_id:
            return
        with self.host.lock:
            if ticket.get("memory_ui_scope") is not None:
                key = ticket["request_key"]
                entry = self._repair_ui_receipts.get(key)
                if entry is not None and entry.get("ticket") is ticket:
                    entry["result"] = {**copy.deepcopy(report), "scope": dict(ticket["memory_ui_scope"])}
            elif self.host.session is s and s.branch_id == ticket.get("branch_id"):
                self.host._remember(s, request_id, dict(report))
            key = ticket.get("request_key") or (ticket.get("game_id"), ticket.get("branch_id"), request_id)
            with self._lock:
                if self._pass_requests.get(key) is ticket:
                    self._pass_requests.pop(key, None)

    def _finish(self, s, call_id, status, error=None, page_id=None, dropped_reason=None, report=None, ticket=None,
                record_last=True, kind=None, cancelled=False, automatic_tail=True):
        """收尾 + 交接。只结束属于自己的任务；`_chaining` 盖住空窗；排队任务与字数追补互斥。"""
        host = self.host
        with self._idle:
            owner = self.current
            if owner is None or owner.get("call_id") != call_id:
                # 这个任务已经不是 current（重复收尾 / 被别的任务接管）：不结束别人、不接管队列，只兑现自己的 ticket
                if owner is not None:
                    self.log.warning("memory 任务 %s 收尾时 current 是 %s，忽略这次交接", call_id, owner.get("call_id"))
                if ticket is not None:
                    ticket["report"] = report
                    ticket["done"].set()
                self._idle.notify_all()
                return
            gen0 = owner.get("cancel_gen", self._cancel_gen)
            branch0 = owner.get("branch_id") or s.branch_id
            if record_last:
                self.last_result = {"call_id": call_id, "status": status, "error": error, "page_id": page_id,
                                    "dropped_reason": dropped_reason}
                self._last_result_scope = {"game_id": owner.get("game_id"), "branch_id": branch0,
                                           "session_id": getattr(owner.get("session"), "session_id", None)}
            self.current = None
            if ticket is not None:
                ticket["report"] = report
                ticket["done"].set()
            self._chaining += 1
            new_s = host.session
            resume_s = None
            if host.shutting_down or new_s is None:
                self._queued = []
                nxt = None
            elif new_s is not s or new_s.branch_id != branch0 or self._cancel_gen != gen0:
                # 旧任务只清自己那一代；新 scope/取消后合法新事件的职责另行接手。
                self._queued = [q for q in self._queued if self._in_scope(q, new_s)]
                resume_s = new_s
                nxt = None
            elif cancelled:
                self._queued = []
                nxt = None
            else:
                nxt = self._queued.pop(0) if self._queued else None
            self._idle.notify_all()
        started_next = False
        try:
            if ticket is not None and report is not None:
                try:
                    self._cache_pass_report(s, ticket, report)
                except Exception:
                    self.log.error("memory 任务 %s 写请求缓存失败\n%s", call_id, traceback.format_exc())
            if status == "failed":
                self._cooldown_until = time.time() + config.MEMORY_FAIL_COOLDOWN_S
            while nxt is not None:
                cur_s = host.session
                if host.shutting_down or cur_s is None:
                    with self._lock:
                        self._queued = []
                    nxt = None
                    break
                with self._lock:
                    generation_changed = self._cancel_gen != gen0
                if cur_s is not s or cur_s.branch_id != branch0 or generation_changed:
                    with self._lock:
                        self._queued = [q for q in self._queued if self._in_scope(q, cur_s)]
                    resume_s = cur_s
                    nxt = None
                    break
                if cancelled:
                    with self._lock:
                        self._queued = []
                    nxt = None
                    break
                if not self._trigger_allowed(nxt):
                    # 不起任何自动模型任务。scene_left 的职责仍在持久事件中，
                    # 冷却后由下一次合法 commit/open 重新派生，不留无人工作的忙队列。
                    with self._lock:
                        nxt = self._queued.pop(0) if self._queued else None
                    continue
                if self._start(s, nxt, gen0) is not None:
                    started_next = True
                    nxt = None
                    break
                with self._lock:
                    nxt = self._queued.pop(0) if self._queued else None
            same_scope = (host.session is s and host.session.branch_id == branch0)
            if (automatic_tail and not started_next and nxt is None and not cancelled
                    and status in ("ok", "dropped") and not host.shutting_down
                    and same_scope and self.auto_enabled()):
                handled = False
                with host.lock:
                    if host.session is s and host.session.branch_id == branch0:
                        handled = self._auto_repair(s, allow_during_handoff=True, cancel_gen=gen0,
                                                    empty_only=kind == "reindex") == "handled"
                if not handled and status == "ok" and kind != "reindex":
                    trig = None
                    with host.lock:
                        if host.session is s and host.session.branch_id == branch0:
                            trig = self._pending_boundary(s) or self._chars_trigger(s)
                    if trig is not None:
                        self._start(s, trig, gen0)
        finally:
            # 收尾职责结束前的最后一次交接：缓存终态期间新到的队列必须有人接管；
            # 不能把 _chaining 降到 0 后留下 current=None + _queued 非空（无人接管的孤队列）。
            resume_guard = False
            while True:
                with self._idle:
                    cur_s = host.session
                    if host.shutting_down or cur_s is None:
                        self._queued = []
                        self._chaining -= 1
                        self._idle.notify_all()
                        break
                    if cur_s is not s or cur_s.branch_id != branch0 or self._cancel_gen != gen0:
                        self._queued = [q for q in self._queued if self._in_scope(q, cur_s)]
                        resume_s = cur_s
                        resume_guard = True
                        self._idle.notify_all()
                        break
                    if cancelled:
                        self._queued = []
                        self._chaining -= 1
                        self._idle.notify_all()
                        break
                    if self._queued and self.current is None:
                        nxt2 = self._queued.pop(0)
                    else:
                        self._chaining -= 1
                        self._idle.notify_all()
                        break
                if not self._trigger_allowed(nxt2):
                    continue
                if self._start(s, nxt2, gen0) is not None:
                    with self._idle:
                        self._chaining -= 1
                        self._idle.notify_all()
                    break
                # _start 返回 None（无内容 / 当前已占）：回到循环，继续看队列
            if resume_guard:
                try:
                    if resume_s is not None and not host.shutting_down:
                        self._resume_queue(resume_s)
                finally:
                    with self._idle:
                        self._chaining -= 1
                        self._idle.notify_all()

    def _after_extract(self, s, report, final_status, token, trig, page_event_id):
        """提取之后：补索引 → 来源自检。各自 try/except：索引或 verify 出错只进报告（partial），不把已写的页标成失败。"""
        host = self.host
        if final_status not in ("ok", "empty"):
            report["index"] = {"status": "skipped", "reason": final_status}
            report["verify"] = {"status": "skipped", "reason": final_status}
            return
        if token.cancelled or host.shutting_down or host.session is not s:
            reason = "cancelled" if token.cancelled else "session_closed"
            report["index"] = {"status": "skipped", "reason": reason}
            report["verify"] = {"status": "skipped", "reason": reason}
            return
        try:
            status, detail = self.embeddings.run_backfill(s, token, causation_id=page_event_id, trigger=trig)
            report["index"] = {"status": status, **detail}
            if status == 'failed' or detail.get('model_outcome') == 'outcome_unknown' or detail.get('requires_reindex'):
                report['partial'] = True
        except Exception as exc:
            report["partial"] = True
            report["index"] = {"status": "error", "detail": "%s: %s" % (type(exc).__name__, exc)}
            self.log.error("memory pass %s 补索引内部错误\n%s", report.get("call_id"), traceback.format_exc())
        if token.cancelled or host.shutting_down or host.session is not s:
            reason = "cancelled" if token.cancelled else "session_closed"
            report["verify"] = {"status": "skipped", "reason": reason}
            return
        try:
            report["verify"] = memory_verify.verify_all(host, s, embeddings=self.embeddings)
        except Exception as exc:
            report["partial"] = True
            report["verify"] = {"status": "error", "detail": "%s: %s" % (type(exc).__name__, exc)}
            self.log.error("memory pass %s 自检内部错误\n%s", report.get("call_id"), traceback.format_exc())

    @staticmethod
    def _material_business_signature(s):
        meta = {'model.call_recorded', PAGE_TYPE, 'await.input', 'register.pinned', 'beat.failed', 'beat.cancelled',
                'memory.history_process_started', 'memory.history_process_finished'}
        return memory_calls.digest([event for event in s.effective_view() if event.get('type') not in meta])

    def _make_page_material(self, s, packet, seg, page_scene, trig, call_id, clean, repair_ctx, report, claim):
        """Freeze the already validated producer draft under the original Host lock."""
        page_id = s.next_id("mp")
        n_prev = len([p for p in pages(s, page_scene)]) if page_scene else len(pages(s))
        repair_report = None
        source_ids = list(seg["source_event_ids"])
        if repair_ctx:
            plan = repair_ctx["plan"]
            carried = carry_remaining_facts(
                repair_ctx["pages"], plan.get("remaining_fact_refs"),
                plan["target_range"], repair_ctx["allowed_seqs"])
            clean["facts"], repair_report = merge_repair_facts(
                clean["facts"], carried["facts"], page_id,
                plan.get("repair_of"), present=packet["present"],
                allowed_seqs=repair_ctx["allowed_seqs"],
                old_order=plan.get("fact_order"))
            entities = list(clean.get("entities") or [])
            for old in repair_ctx["pages"]:
                for name in old.get("entities") or []:
                    if name not in entities:
                        entities.append(name)
            clean["entities"] = entities
            for eid in plan.get("source_event_ids") or []:
                if eid not in source_ids:
                    source_ids.append(eid)
            review_refs = list(plan.get("review_refs") or [])
            for item in repair_report.get("skipped") or []:
                ref = item.get("ref")
                if ref and ref not in review_refs:
                    review_refs.append(ref)
            report["extract"]["repair"] = {
                "page_ids": plan.get("page_ids"),
                "target_range": plan.get("target_range"),
                "readiness": plan.get("readiness"),
                "replacement_beat_ids": plan.get("replacement_beat_ids"),
                "deferred_replacement": plan.get("deferred_replacement"),
                "carried": repair_report["carried"],
                "merged": repair_report["merged"],
                "skipped": repair_report["skipped"],
                "review": {"status": "partial" if review_refs else "complete",
                           "refs": review_refs},
            }
        old_date = (repair_ctx or {}).get("date") or {}
        date = {"at": old_date.get("at") or packet["date"]["at"],
                "ts": old_date.get("ts") or ev.now_iso()}
        location_id = (repair_ctx or {}).get("location_id") or packet["location"]["location_id"]
        payload = {
            "page_id": page_id, "scene_id": page_scene, "branch_id": s.branch_id, "segment_n": n_prev + 1,
            "seq_range": [seg["from"], seg["to"]], "source_event_ids": source_ids,
            "date": date, "location_id": location_id, "entities": clean["entities"],
            "summary": clean["summary"], "facts": clean["facts"],
            "source": "manual" if trig["kind"] in ("manual", "pass") else "model",
            "knowledge_policy": KNOWLEDGE_POLICY,
            "trigger": public_trigger(trig), "present": packet["present"],
            "model_call_id": call_id, "chars": seg["chars"]}
        if repair_ctx:
            plan = repair_ctx["plan"]
            payload["repair_of"] = list(plan.get("repair_of") or [])
            payload["repair"] = report["extract"]["repair"]
        draft = ev.draft(PAGE_TYPE, payload, source='narrator', call_id=call_id, causation_id=trig.get('event_id'))
        draft['event_id'] = ev.new_ulid()
        view = {event['event_id']: event for event in s.effective_view()}
        material = {'schema': 'memory-page-material/1', 'type': 'memory_page', 'version': 1,
            'scope': {'game_id': s.game_id, 'branch_id': s.branch_id}, 'claim': copy.deepcopy(claim),
            'contracts': {'memory': config.MEMORY_CONTRACT, 'knowledge': KNOWLEDGE_POLICY},
            'business_signature': self._material_business_signature(s),
            'sources': [{'event_id': event_id, 'sha256': memory_calls.digest(view[event_id])}
                        for event_id in sorted(set(source_ids))],
            'repair_binding': {'repair_key': (repair_ctx or {}).get('plan', {}).get('repair_key'),
                               'page_ids': list((repair_ctx or {}).get('plan', {}).get('page_ids') or [])},
            'page_draft': draft}
        material['sha256'] = memory_calls.digest(material)
        return material

    def _run(self, s, packet, seg, page_scene, trig, call_id, token, epoch0, adapter, repair_ctx=None):
        from .narrator import parse_output, rendered_sha256, InvalidOutput, REPAIR_HINT
        host = self.host
        t_start = time.time()
        drafts = []
        claims = []
        page_material = None
        final_status, final_error, page_id, dropped = "failed", None, None, None
        page_event_id = None
        report = {"ok": True, "call_id": call_id, "request_id": trig.get("request_id"), "kind": trig.get("kind"),
                  "status": "failed", "partial": False,
                  "extract": {"status": "failed", "page_id": None, "seq_range": [seg["from"], seg["to"]],
                              "scene_id": page_scene, "trigger": public_trigger(trig), "model_call_id": call_id,
                              "chars": seg["chars"], "facts": 0, "error": None, "dropped_reason": None},
                  "index": None, "verify": None}
        try:
            if packet is None:
                final_status = "empty"
                report["extract"].update(status="empty", reason="nothing_to_extract")
            else:
                system_text, user_text, blocks = render_prompt(self._prompt_text(), packet)
                prompt_sha = rendered_sha256(system_text, user_text)
                user_now = user_text
                attempt, repair_left, transport_left = 0, self.repair_retries, self.transport_retries
                backoff = config.MODEL_RETRY_BACKOFF_S
                clean = report_validation = None
                operation_key = memory_calls.extraction_key(trig, seg['source_event_ids'], scene_id=page_scene,
                    repair_key=(repair_ctx or {}).get('plan', {}).get('repair_key'))
                previous_claim = retry_reason = None

                def on_progress(ms):
                    if host.shutting_down or host.session is not s:
                        token.cancel()
                    host._push_frame({"frame": "memory.status", "call_id": call_id, "status": "running", "elapsed_ms": ms})
                while True:
                    with host.lock:
                        if token.cancelled or host.shutting_down:
                            final_status, final_error = 'cancelled', {'kind': 'cancelled', 'detail': '调用前已取消'}
                            break
                        if host.session is not s or self.epoch(s) != epoch0:
                            final_status, dropped = 'dropped', 'epoch_changed'
                            break
                    attempt += 1
                    req = ModelRequest(provider=adapter.provider, model=getattr(adapter, "model", None) or "", system=system_text, user=user_now,
                                       idempotency_key=packet["idempotency_key"], attempt=attempt, purpose="memory", cancel_token=token,
                                       key_ref=getattr(adapter, "key_ref", None))
                    prepare_request(adapter, req)
                    identity = {'request_id': trig.get('request_id'), 'causation_id': trig.get('event_id'),
                        'source_event_ids': sorted(set(seg['source_event_ids'])),
                        'actual_input_sha': rendered_sha256(system_text, user_now),
                        'model': memory_calls.model_identity(adapter),
                        'request_parameters': {'max_output_tokens': req.max_output_tokens},
                        'request': {'system': system_text, 'user': user_now, 'idempotency_key': req.idempotency_key}}
                    try:
                        claim = memory_calls.reserve(host, s, memory_calls.EXTRACT, operation_key, identity,
                            automatic=not memory_calls.explicit(trig), source_ids=seg['source_event_ids'],
                            previous=previous_claim, retry_reason=retry_reason,
                            audit_base={'purpose': 'memory', 'call_id': call_id})
                    except Exception as exc:
                        if not getattr(exc, 'code', '').startswith('MODEL_'):
                            raise
                        final_status, final_error = 'failed', memory_calls.failure(exc)
                        break
                    claims.append(claim)
                    if token.cancelled:
                        stopped = {'status': 'cancelled', 'usage': None,
                                   'delivery': delivery_info('not_sent', 'cancelled_before_adapter')}
                        memory_calls.store(host, s, claim, stopped, [])
                        report['extract']['delivery'] = stopped['delivery']
                        final_status, final_error = 'cancelled', {'kind': 'cancelled', 'detail': '调用前已取消'}
                        break
                    res = adapter.call(req, on_progress=on_progress)
                    report['extract'].update(delivery=delivery_of(res), provider_request_id=res.provider_request_id,
                                             model_attempt_id=claim['attempt_id'])
                    rec = {"call_id": call_id, "purpose": "memory", "provider": adapter.provider,
                           "model": res.model or getattr(adapter, "model", None) or "", "idempotency_key": packet["idempotency_key"],
                           "attempt": attempt, "input_packet": packet, "prompt_rendered_sha256": prompt_sha, "prompt_blocks": blocks,
                            "request_parameters": {"max_output_tokens": req.max_output_tokens},
                           "raw_output": res.raw_text, "status": res.status, "parsed_ok": False, "validation": None,
                           "usage": res.usage, "latency_ms": res.latency_ms, "provider_request_id": res.provider_request_id,
                           "error": res.error, "memory_contract": config.MEMORY_CONTRACT,
                           'delivery': delivery_of(res), 'provider_status': res.status,
                           'provider_meta': copy.deepcopy(res.provider_meta)}
                    if token.cancelled:
                        drafts.extend(memory_calls.store(host, s, claim, res, [ev.draft('model.call_recorded', rec,
                            source='narrator', call_id=call_id, causation_id=trig.get('event_id'))]))
                        final_status, final_error = 'cancelled', {'kind': 'cancelled', 'detail': '原调用结果已保留，正文记忆未追加。'}
                        break
                    if res.status == "ok" and delivery_of(res)['state'] == 'completed':
                        try:
                            parsed = parse_output(res.raw_text)
                            rec["parsed_ok"] = True
                            clean, report_validation = validate_extraction(
                                parsed, packet["present"], packet["seq_range"],
                                allowed_seqs=(repair_ctx or {}).get("allowed_seqs"))
                            rec["validation"] = report_validation
                            with host.lock:
                                if host.session is s and self.epoch(s) == epoch0 and not token.cancelled:
                                    page_material = self._make_page_material(s, packet, seg, page_scene, trig, call_id,
                                        clean, repair_ctx, report, claim)
                                drafts.extend(memory_calls.store(host, s, claim, res, [ev.draft("model.call_recorded", rec,
                                    source="narrator", call_id=call_id, causation_id=trig.get("event_id"))], material=page_material))
                            final_status = 'ok' if page_material else 'cancelled' if token.cancelled else 'dropped'
                            break
                        except (InvalidOutput, InvalidExtraction) as exc:
                            rec["status"] = "invalid_output"
                            rec["validation"] = {"passed": False, "errors": [str(exc)], "dropped": [], "fixed": []}
                            rec["error"] = {"kind": "schema", "detail": str(exc)}
                            drafts.extend(memory_calls.store(host, s, claim, res, [ev.draft("model.call_recorded", rec,
                                source="narrator", call_id=call_id, causation_id=trig.get("event_id"))]))
                            if repair_left > 0 and not token.cancelled:
                                repair_left -= 1
                                user_now = user_text + "\n\n" + REPAIR_HINT.format(exc=exc)
                                previous_claim, retry_reason = claim, 'repair'
                                continue
                            final_status, final_error = "failed", {"kind": "invalid_output", "detail": str(exc)}
                            break
                    drafts.extend(memory_calls.store(host, s, claim, res, [ev.draft("model.call_recorded", rec,
                        source="narrator", call_id=call_id, causation_id=trig.get("event_id"))]))
                    if res.status == "cancelled":
                        final_status, final_error = "cancelled", res.error
                        break
                    kind = (res.error or {}).get("kind")
                    if can_retry(res) and transport_left > 0 and not token.cancelled:
                        transport_left -= 1
                        if token.wait(backoff):
                            final_status, final_error = "cancelled", {"kind": "cancelled", "detail": "退避期间取消"}
                            break
                        backoff *= 2
                        previous_claim, retry_reason = claim, 'transport_retry'
                        continue
                    final_status, final_error = "failed", res.error or {"kind": "server", "detail": "未知失败"}
                    if delivery_of(res)['state'] == 'outcome_unknown':
                        final_error = {**final_error, 'code': 'MODEL_OUTCOME_UNKNOWN', 'query_original': True,
                                       'retry_automatically': False}
                    break
                # 入账：先核对代次
                with host.lock:
                    if host.session is not s:
                        dropped = "session_closed"
                    elif self.epoch(s) != epoch0:
                        dropped = "epoch_changed"
                    if dropped:
                        self.log.warning("memory call %s 完成时%s（epoch %s → %s），结果不落账", call_id,
                                         "局已关闭" if dropped == "session_closed" else "局 / 分支 / 作废代次已变",
                                         epoch0, None if dropped == "session_closed" else self.epoch(s))
                        final_status = "dropped"
                    else:
                        if final_status == 'ok' and token.cancelled:
                            final_status, final_error = 'cancelled', {'kind': 'cancelled', 'detail': '原结果已固定，记忆页未追加。'}
                        if final_status == 'ok':
                            page_id = page_material['page_draft']['payload']['page_id']
                            drafts.append(copy.deepcopy(page_material['page_draft']))
                        envs = host._commit(s, drafts, request_id=f"{trig.get('request_id') or 'memory'}:{call_id}", state_changed=False,
                                            beat_id=None, snapshot=False)
                        memory_calls.mark(host, s, claims, envs)
                        if envs:
                            page_event_id = envs[-1]["event_id"]
                report["extract"].update(status=final_status, page_id=page_id, error=final_error, dropped_reason=dropped,
                                         facts=len(clean["facts"]) if clean else 0)
        except Exception as exc:
            self.log.error("memory call %s 内部错误\n%s", call_id, traceback.format_exc())
            final_status, final_error = "failed", {"kind": "internal", "detail": f"{type(exc).__name__}: {exc}"}
            report["extract"].update(status=final_status, error=final_error)
        finally:
            try:
                self._after_extract(s, report, final_status, token, trig, page_event_id)
            except Exception as exc:                      # 兜底：报告本身出错也不丢已写的页 / 不跳过 _finish
                report["partial"] = True
                report["post_extract_error"] = "%s: %s" % (type(exc).__name__, exc)
                self.log.error("memory pass %s 收尾内部错误\n%s", call_id, traceback.format_exc())
            report["status"] = final_status
            report["ok"] = final_status in ("ok", "empty")
            report["elapsed_ms"] = int((time.time() - t_start) * 1000)
            if trig.get("kind") != "reindex":
                branch0 = epoch0[1]
                if not dropped and host.session is s and s.branch_id == branch0:
                    self.last_pass = report
                    self._last_pass_scope = (s.game_id, s.branch_id, s.session_id)
            host._push_frame({"frame": "memory.status", "call_id": call_id,
                              "status": {"ok": "done", "empty": "done", "cancelled": "cancelled",
                                         "dropped": "dropped"}.get(final_status, "failed"),
                              "page_id": page_id, "elapsed_ms": int((time.time() - t_start) * 1000), "error": final_error})
            self._finish(s, call_id, final_status, final_error, page_id, dropped, report=report,
                         ticket=trig.get("ticket"), kind=trig.get("kind"), cancelled=token.cancelled)

    def _run_reindex(self, s, trig, call_id, token):
        """POST /memory/reindex 的工作线程：整份重建，锁外等 embedding，写回前核对局 / 分支。"""
        host = self.host
        t_start = time.time()
        status, detail = "failed", {}
        try:
            status, detail = self.embeddings.run_reindex_task(s, trig, token)
        except Exception as exc:
            self.log.error("memory reindex %s 内部错误\n%s", call_id, traceback.format_exc())
            detail = {"error": {"kind": "internal", "detail": "%s: %s" % (type(exc).__name__, exc)}}
        report = {"ok": status == "ok", "request_id": trig.get("request_id"), "call_id": call_id, "kind": "reindex",
                  "status": status, "elapsed_ms": int((time.time() - t_start) * 1000), "partial": False,
                  'confirmed_unknown': trig.get('confirmed_unknown'), **detail}
        final = "ok" if status in ("ok", "skipped") else status
        host._push_frame({"frame": "memory.status", "call_id": call_id,
                          "status": {"ok": "done", "cancelled": "cancelled", "dropped": "dropped"}.get(final, "failed"),
                          "kind": "reindex", "elapsed_ms": report["elapsed_ms"]})
        self._finish(s, call_id, final, None, None, None, report=report, ticket=trig.get("ticket"),
                     record_last=False, kind="reindex", cancelled=token.cancelled)
