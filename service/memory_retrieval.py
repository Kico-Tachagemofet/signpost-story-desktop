"""记忆 M2b：混合检索（精确 + 语义）与叙述接线共用的纯逻辑。

设计边界：
- `prepare` 在宿主锁内只取快照：候选、来源绑定、查询文本、精确 fallback；不调外部模型。
- `query` 在宿主锁外跑：用 Embeddings.query_semantic 与当前叙事调用的 CancelToken；失败返回原因，不写 packet。
- `finalize` 在宿主锁内：核对 session / game / branch / 上下文签名与来源仍有效；通过后只更新
  packet["retrieved"]，保留原 at_seq / 幂等身份。
- 上下文签名忽略 `model.call_recorded` 与 `memory.page_written`（本次查询自己的 embedding 录制、
  正常后台整理出的派生页不算上下文变化），但会看见 `record.voided` / 新正文 / 换分支 / 世界状态改变。

候选只来自当前有效分支谱系里 active 记忆页的 facts / summary 与过期带入往事；索引文件里
保留的兄弟分支行不是候选。精确旧正文 / 台词沿用 PacketBuilder.retrieved 的 fallback；页命中只作
「哪一页被字面命中」的线索，按页换回同页结构化 fact/summary 候选，保证精确路径同样带条件 / 状态 /
known_by。来源化去重在语义 top-K / 最终预算之前：recent 已覆盖的 fact / summary、standing 已常驻
事实与同页相同 summary 不占槽；跨 recent 边界的页仍保留旧来源 fact。
"""
import copy
import math
import re

from . import config
from . import memory as mem
from .memory_index import page_entries, constraint_entries, index_version_for

# 派生整理 / 纯调用录制不改变已封好的输入包；原文、撤回、机械状态与分支变更仍算有效变化。
EXCLUDE_FROM_CONTEXT = ("model.call_recorded", "memory.page_written")


def context_signature(s):
    """实际上下文 / 来源事件的身份；忽略纯调用录制（自己 embedding 的录制不使本拍失效）。"""
    return tuple(e.get("event_id") for e in s.view() if e.get("type") not in EXCLUDE_FROM_CONTEXT)


def _recency(seq, last_seq):
    try:
        return config.EMBED_RECENCY_BOOST * min(1.0, max(0.0, float(seq or 0) / max(1.0, float(last_seq or 0))))
    except (TypeError, ValueError):
        return 0.0


def _first_source(view, event_ids):
    by_id = {e.get("event_id"): e for e in view}
    for eid in event_ids or []:
        e = by_id.get(eid)
        if e is not None:
            return e
    return None


def _scope(s):
    return f"game:{s.game_id}/{s.branch_id}"


def _page_candidates(page, view, scope):
    """active 页 → facts + summary 的检索候选（与索引条目同 id / embed_text / text_sha256）。"""
    out = []
    facts = page.get("facts") or []
    by_seq = {int(e.get("seq") or 0): e for e in view}
    for entry in page_entries(page):
        if entry.get("kind") == "fact":
            n = int(entry.get("fact_n") or 0)
            fact = facts[n - 1] if 0 < n <= len(facts) else {}
            seqs = [int(x) for x in (fact.get("source_seqs") or []) if str(x).isdigit()]
            src_events = [by_seq[q] for q in seqs if q in by_seq]
            source_ids = [e.get("event_id") for e in src_events if e.get("event_id")]
            if not source_ids:
                source_ids = list(page.get("source_event_ids") or [])[:1]
            src = src_events[0] if src_events else _first_source(view, source_ids)
            text = str(fact.get("text") or entry.get("text") or "").strip()
            cond = str(fact.get("conditions") or "").strip()
            status = str(fact.get("status") or "").strip()
            display = text + (f"（条件：{cond}）" if cond else "") + (f"（状态：{status}）" if status and status != "open" else "")
            out.append({
                "id": entry["id"], "kind": "memory_fact", "page_id": page.get("page_id"), "fact_n": n,
                "fact_kind": fact.get("kind"), "text": display, "raw_text": text,
                "conditions": cond, "status": status, "subjects": list(fact.get("subjects") or []),
                "known_by": list(fact.get("known_by") or []), "known_by_known": True,
                "source_seqs": seqs, "source_event_ids": source_ids,
                "source_branch": page.get("branch_id"), "page_event_id": page.get("event_id"),
                "seq": int((src or {}).get("seq") or (page.get("seq_range") or [0])[0] or 0),
                "date": {"at": None, "ts": (src or {}).get("ts")},
                "source": {"event_id": (src or {}).get("event_id") or page.get("event_id"),
                           "seq": (src or {}).get("seq") or (page.get("seq_range") or [0])[0],
                           "scene_id": (src or {}).get("scene_id"), "page_id": page.get("page_id")},
                "source_id": f"mp:{page.get('page_id')}#{n}", "scope": scope,
                "provenance": f"memory.page_written#{n}", "text_sha256": entry.get("text_sha256"),
                "embed_text": entry.get("embed_text"), "strict": True,
                "dedupe_key": ("fact", page.get("page_id"), n),
            })
        elif entry.get("kind") == "summary":
            src = _first_source(view, page.get("source_event_ids"))
            out.append({
                "id": entry["id"], "kind": "memory_page", "page_id": page.get("page_id"), "fact_n": None,
                "fact_kind": None, "text": str(entry.get("text") or ""), "raw_text": str(entry.get("text") or ""),
                "conditions": "", "status": "", "subjects": [], "known_by": None, "known_by_known": False,
                "source_seqs": [], "source_event_ids": list(page.get("source_event_ids") or []),
                "source_branch": page.get("branch_id"), "page_event_id": page.get("event_id"),
                "seq": int((src or {}).get("seq") or (page.get("seq_range") or [0])[0] or 0),
                "date": {"at": None, "ts": (src or {}).get("ts")},
                "source": {"event_id": (src or {}).get("event_id") or page.get("event_id"),
                           "seq": (src or {}).get("seq") or (page.get("seq_range") or [0])[0],
                           "scene_id": (src or {}).get("scene_id"), "page_id": page.get("page_id")},
                "source_id": f"mp:{page.get('page_id')}#summary", "scope": scope,
                "provenance": "memory.page_written#summary", "text_sha256": entry.get("text_sha256"),
                "embed_text": entry.get("embed_text"), "strict": False,
                "dedupe_key": ("summary", page.get("page_id")),
            })
    return out


def _constraint_candidates(expired, by_id, scope):
    out = []
    for entry in constraint_entries(expired, by_id):
        rec = (entry.get("past") or {}).get("record") or {}
        e = by_id.get(entry.get("event_id")) or {}
        out.append({
            "id": entry["id"], "kind": "past_constraint", "page_id": None, "fact_n": None,
            "fact_kind": "past_constraint", "text": str(entry.get("text") or ""), "raw_text": str(entry.get("text") or ""),
            "conditions": "", "status": "", "subjects": [], "known_by": None, "known_by_known": False,
            "source_seqs": [], "source_event_ids": list(entry.get("source_event_ids") or []),
            "source_branch": e.get("branch_id"), "page_event_id": None,
            "seq": int(e.get("seq") or entry.get("seq") or 0),
            "date": {"at": rec.get("at"), "ts": e.get("ts")},
            "source": {"event_id": entry.get("event_id"), "seq": e.get("seq"), "scene_id": rec.get("scene_id")},
            "source_id": f"ev:{entry.get('event_id')}", "scope": scope,
            "provenance": "constraint.expired.record", "text_sha256": entry.get("text_sha256"),
            "embed_text": entry.get("embed_text"), "strict": False,
            "dedupe_key": ("ev", entry.get("event_id")),
        })
    return out


def _query_texts(packet, runtime):
    ss = packet.get("state_slice") or {}
    parts = []
    loc = (ss.get("presence") or {}).get("location_id")
    if loc:
        parts.append(str(loc))
    if runtime:
        combat = ss.get("combat") or {}
        for p in combat.get("participants") or []:
            if p.get("name"):
                parts.append(str(p["name"]))
    else:
        for c in ss.get("cast_present") or []:
            if c.get("name"):
                parts.append(str(c["name"]))
        for p in ss.get("party") or []:
            if p.get("name"):
                parts.append(str(p["name"]))
    for b in (packet.get("recent_beats") or [])[-config.EMBED_QUERY_RECENT_BEATS:]:
        prose = str(b.get("prose") or "")
        if prose:
            parts.append(prose[-config.EMBED_QUERY_TAIL_CHARS:])
    inp = (packet.get("input") or {}).get("text")
    if inp:
        parts.append(str(inp))
    standing = [str(x.get("text") or "") for x in packet.get("standing") or []
                if x.get("status") == "open"][:config.EMBED_QUERY_STANDING_MAX]
    parts += [t for t in standing if t]
    text = "\n".join(p for p in parts if p)
    out = [text] if text else []
    if config.EMBED_QUERY_INPUT_VECTOR and inp:
        out.append(str(inp))
    return out


def _enrich_exact(items, s, pages, view):
    """把 PacketBuilder.retrieved 的精确条目补齐来源字段；不改变 text 语义。"""
    scope = _scope(s)
    by_id = {e.get("event_id"): e for e in view}
    page_by_id = {p.get("page_id"): p for p in pages}
    out = []
    for it in items or []:
        item = copy.deepcopy(it)
        kind = item.get("kind")
        src = item.get("source") or {}
        eid = src.get("event_id")
        page_id = src.get("page_id")
        branch = (by_id.get(eid) or {}).get("branch_id") or (page_by_id.get(page_id) or {}).get("branch_id")
        if kind == "past_constraint":
            item["source_id"] = f"ev:{eid}"
            item["provenance"] = "constraint.expired.record"
            item["dedupe_key"] = ("ev", eid)
        elif kind in ("narration", "npc_line"):
            item["source_id"] = f"ev:{eid}"
            item["provenance"] = "narration.rendered" if kind == "narration" else "npc.line"
            item["dedupe_key"] = ("ev", eid)
        else:
            item["source_id"] = f"mp:{page_id}#hit"
            item["provenance"] = "memory.page_written"
            item["dedupe_key"] = ("pg", page_id)
            # 精确页命中的时间也回到来源事件，不拿页写入时间冒充事件发生时间
            p = page_by_id.get(page_id) or {}
            src_e = _first_source(view, p.get("source_event_ids"))
            if src_e is not None:
                item["date"] = {"at": None, "ts": src_e.get("ts")}
                item["source"] = {**src, "event_id": src_e.get("event_id"), "seq": src_e.get("seq"),
                                  "scene_id": src_e.get("scene_id"), "page_id": page_id}
                src["seq"] = src_e.get("seq")
        item.update(scope=scope, source_branch=branch, score=0.0, matched_by="exact")
        item["seq"] = int(src.get("seq") or 0)
        out.append(item)
    return out


def _norm(text):
    return re.sub(r"[\s。！？!?；;，,、]+$", "", str(text or "").strip())


def _recent_sources(packet, view):
    beat_ids = {b.get("beat_id") for b in packet.get("recent_beats") or [] if b.get("beat_id")}
    ids = {e.get("event_id") for e in view if e.get("beat_id") in beat_ids}
    seqs = {int(e.get("seq") or 0) for e in view if e.get("beat_id") in beat_ids}
    return ids, seqs


def _covered_by_recent(c, recent_ids, recent_seqs):
    """最近拍已覆盖来源：fact 全来源在 recent 内才排除；summary 只要碰到 recent 就不回带。"""
    if not c.get("page_id"):
        return False
    sids = set(c.get("source_event_ids") or [])
    sseqs = {int(x) for x in (c.get("source_seqs") or []) if str(x).isdigit()}
    if c.get("kind") == "memory_page" and c.get("fact_n") is None:
        return bool(sids & recent_ids) or bool(sseqs & recent_seqs)
    if sids and sseqs:
        return sids <= recent_ids and sseqs <= recent_seqs
    if sids:
        return sids <= recent_ids
    if sseqs:
        return sseqs <= recent_seqs
    return False


def _exact_from_pages(raw_exact, candidates, scope):
    """把精确 page_hits 换回同页的结构化 fact/summary 候选，保留条件 / 状态 / known_by。"""
    by_page = {}
    for c in candidates:
        if c.get("page_id"):
            by_page.setdefault(c["page_id"], []).append(c)
    out = []
    for hit in raw_exact:
        if hit.get("kind") not in ("memory_page", "memory_fact"):
            continue
        pid = (hit.get("source") or {}).get("page_id")
        page_cands = by_page.get(pid) or []
        facts = [c for c in page_cands if c.get("fact_n")]
        hit_text = str(hit.get("text") or "")
        matched = [c for c in facts
                   if str(c.get("raw_text") or "") in hit_text
                   or (str(c.get("raw_text") or "")[:40] and str(c.get("raw_text") or "")[:40] in hit_text)]
        if not matched and facts:
            matched = facts
        if matched:
            out.extend(copy.deepcopy(c) for c in matched)
        else:
            summary = next((c for c in page_cands if c.get("kind") == "memory_page" and c.get("fact_n") is None), None)
            if summary:
                out.append(copy.deepcopy(summary))
    return out


def prepare(host, s, packet, *, runtime=False):
    """锁内只取快照；不调 embedding。返回 plan（含 exact fallback、候选、query 文本、绑定）。"""
    view = s.view()
    pages = mem.pages(s)
    active = [p for p in pages if p.get("active")]
    scope = _scope(s)
    candidates = []
    for p in active:
        candidates += _page_candidates(p, view, scope)
    by_id = {e.get("event_id"): e for e in view}
    expired = host.view_constraints(include="expired").get("expired") or []
    candidates += _constraint_candidates(expired, by_id, scope)
    candidates_before_filter = len(candidates)
    # standing 已常驻的事实不再进 retrieved（同页同 kind 同文本前缀视为同一条）
    standing_facts, standing_refs, standing_pages = set(), set(), set()
    for x in packet.get("standing") or []:
        src = x.get("source") or {}
        if src.get("page_id"):
            standing_pages.add(src.get("page_id"))
            if src.get('fact_n') or x.get('fact_n'):
                standing_refs.add((src['page_id'], int(src.get('fact_n') or x['fact_n'])))
            standing_facts.add((src.get("page_id"), x.get("kind"), str(x.get("text") or "")[:config.STANDING_TEXT_MAX]))
    candidates = [c for c in candidates
                  if not (c.get("page_id") and ((c.get('page_id'), c.get('fact_n')) in standing_refs
                         or (c.get("page_id"), c.get("fact_kind"),
                             str(c.get("raw_text") or "")[:config.STANDING_TEXT_MAX]) in standing_facts))]
    standing_exclusions = candidates_before_filter - len(candidates)
    # 最近拍已覆盖来源：在语义 top-K / 预算之前排除
    recent_ids, recent_seqs = _recent_sources(packet, view)
    before_recent = len(candidates)
    candidates = [c for c in candidates if not _covered_by_recent(c, recent_ids, recent_seqs)]
    recent_exclusions = before_recent - len(candidates)
    # 同页 fact 与相同 summary 只占一槽；standing 不从 summary 绕回
    fact_texts = {(c.get("page_id"), _norm(c.get("raw_text"))) for c in candidates if c.get("fact_n")}
    before_summary = len(candidates)
    candidates = [c for c in candidates
                  if not (c.get("kind") == "memory_page" and c.get("fact_n") is None
                          and (c.get("page_id") in standing_pages
                               or (c.get("page_id"), _norm(c.get("text"))) in fact_texts))]
    summary_exclusions = before_summary - len(candidates)
    from .memory_knowledge import _merge_items, candidate_audiences
    # Early projection can place private exact hits only in their character slot.
    # Retain those sources in the bound plan, then run the same canonical filters;
    # never put an unfiltered raw pool in the model packet.
    raw_exact = _merge_items(list(packet.get('retrieved') or []) + [
        item for block in (packet.get('memory_by_character') or {}).values()
        for item in block.get('retrieved') or []])
    exact = _enrich_exact([it for it in raw_exact if it.get("kind") not in ("memory_page", "memory_fact")], s, pages, view)
    exact += _exact_from_pages(raw_exact, candidates, scope)
    emb = getattr(getattr(host, "memory", None), "embeddings", None)
    info = {}
    if emb is not None:
        try:
            _, info = emb.adapter()
        except Exception:
            info = {}
    version = index_version_for(info)
    audiences = candidate_audiences(host, s, packet, candidates)
    cause = ({'event_id': (packet.get('input') or {}).get('event_id')}
             if (packet.get('input') or {}).get('event_id') else
             {'runtime_generation': packet.get('idempotency_key')} if runtime else {'unbound_query': True})
    return {"session": s, "game_id": s.game_id, "branch_id": s.branch_id, "signature": context_signature(s),
            "at_seq": int(packet.get("at_seq") or 0), "pages": pages, "candidates": candidates,
            "exact": exact, "texts": _query_texts(packet, runtime), "embeddings": emb,
            "info": dict(info or {}), "version": version, "runtime": bool(runtime),
            "scope": scope, "standing_pages": standing_pages, "audiences": audiences,
            "query_causation": cause,
            "diagnostics": {"candidates_before_filter": candidates_before_filter,
                            "candidates_after_filter": len(candidates),
                            "standing_exclusions": standing_exclusions, "recent_exclusions": recent_exclusions,
                            "summary_exclusions": summary_exclusions,
                            "duplicate_exclusions": candidates_before_filter - len(candidates)}}


def query(plan, token):
    """锁外查询；返回 {scores, reason, info, version}。取消 / 无候选 / 无服务都走 fallback 或 abort。"""
    if token is not None and getattr(token, "cancelled", False):
        return {"scores": None, "reason": "cancelled", "query_state": "cancelled",
                "info": plan.get("info") or {}, "version": plan.get("version")}
    emb = plan.get("embeddings")
    if emb is None:
        return {"scores": None, "reason": "not_configured", "query_state": "not_run",
                "cache_hits": 0, "requested_queries": 0, "provider_calls": 0,
                "query_count_unit": "query_texts", "info": {}, "version": None}
    if not plan.get("candidates") or not plan.get("texts"):
        return {"scores": {}, "reason": None,
                "query_state": "no_candidates" if not plan.get("candidates") else "not_run",
                "query_skip_reason": "no_candidates" if not plan.get("candidates") else "empty_query",
                "cache_hits": 0, "requested_queries": 0, "provider_calls": 0, "query_count_unit": "query_texts",
                "info": plan.get("info") or {}, "version": plan.get("version")}
    binding = {"game_id": plan["game_id"], "branch_id": plan["branch_id"],
               "causation": plan["query_causation"], "expected_index_version": plan.get("version")}
    try:
        return emb.query_semantic(plan["session"], plan["candidates"], plan["texts"],
                                  binding=binding, causation_id=None, cancel_token=token)
    except Exception as exc:
        return {"scores": None, "reason": f"query_error:{type(exc).__name__}",
                "query_state": "degraded",
                "info": plan.get("info") or {}, "version": plan.get("version")}


def _valid_sources(plan, s, active_pages, view_ids):
    """finalize 时重新核对候选 / 精确条目的来源仍有效。"""
    cands = []
    for c in plan.get("candidates") or []:
        if c.get("page_id") and c.get("page_id") not in active_pages:
            continue
        if c.get("source_event_ids") and not any(i in view_ids for i in c["source_event_ids"]):
            continue
        cands.append(c)
    exact = []
    for it in plan.get("exact") or []:
        src = it.get("source") or {}
        if it.get("kind") == "memory_page":
            if src.get("page_id") and src.get("page_id") not in active_pages:
                continue
        elif src.get("event_id") and src.get("event_id") not in view_ids:
            continue
        exact.append(it)
    return cands, exact


def binding_valid(host, s, plan):
    """叙事提交前再核一次同一绑定；忽略纯调用录制。"""
    with host.lock:
        return (host.session is s and s.game_id == plan.get("game_id")
                and s.branch_id == plan.get("branch_id") and context_signature(s) == plan.get("signature"))


def _budget(items):
    """统一 RETRIEVED_MAX / RETRIEVED_CHAR_BUDGET / 单条长度；带条件的 fact 装不下就换下一条。"""
    ordered = sorted(items, key=lambda x: (-float(x.get("score") or 0.0), -int(x.get("seq") or 0),
                                           str(x.get("source_id") or "")))
    out, seen, used = [], set(), 0
    for it in ordered:
        if len(out) >= config.RETRIEVED_MAX:
            break
        key = it.get("dedupe_key")
        if key is not None and key in seen:
            continue
        text = str(it.get("text") or "")
        if it.get("strict"):
            need = len(text) + (1 if out else 0)
            if len(text) > config.RETRIEVED_TEXT_MAX or used + need > config.RETRIEVED_CHAR_BUDGET:
                continue
            clipped = text
        else:
            clipped = text if len(text) <= config.RETRIEVED_TEXT_MAX else text[:config.RETRIEVED_TEXT_MAX]
            need = len(clipped) + (1 if out else 0)
            if used + need > config.RETRIEVED_CHAR_BUDGET:
                left = config.RETRIEVED_CHAR_BUDGET - used - (1 if out else 0)
                if left < config.RETRIEVED_MIN_CLIP_CHARS:
                    break
                clipped = clipped[:left]
                need = len(clipped) + (1 if out else 0)
        item = {**it, "text": clipped}
        out.append(item)
        used += need
        if key is not None:
            seen.add(key)
    return out


def _semantic_keep(scores):
    """余弦下限 + top-K + 相对阈值；返回保留下来的 id 集合与诊断。"""
    if not scores:
        return set(), {}
    pairs = sorted(((eid, float(v)) for eid, v in scores.items() if float(v) >= config.EMBED_MIN_COSINE),
                   key=lambda x: (-x[1], x[0]))
    top = pairs[:config.EMBED_TOP_K]
    thr = config.EMBED_MIN_COSINE
    if len(top) >= config.EMBED_RELATIVE_MIN_N:
        vals = [v for _, v in top]
        mean = sum(vals) / len(vals)
        std = math.sqrt(sum((v - mean) ** 2 for v in vals) / len(vals))
        thr = max(thr, mean + config.EMBED_RELATIVE_Z * std)
    keep = {eid for eid, v in top if v >= thr}
    return keep, {"semantic_candidates": len(pairs), "semantic_kept": len(keep), "threshold": round(thr, 6)}


def finalize(host, s, packet, plan, qres):
    """锁内收束；返回 {ok, stale?, mode, reason, matched, ...}。只更新 packet["retrieved"]。"""
    with host.lock:
        if (host.session is not s or s.game_id != plan.get("game_id") or s.branch_id != plan.get("branch_id")
                or context_signature(s) != plan.get("signature")):
            return {"ok": False, "stale": True, "reason": "context_changed", "mode": "aborted"}
        view = s.effective_view()
        view_ids = {e.get("event_id") for e in view}
        active_pages = {p.get("page_id"): p for p in mem.pages(s) if p.get("active")}
        candidates, exact = _valid_sources(plan, s, active_pages, view_ids)
        scores = (qres or {}).get("scores")
        reason = (qres or {}).get("reason")
        version = (qres or {}).get("version")
        semantic_ok = scores is not None and (version is None or version == plan.get("version"))
        exact_ids = {it.get("source_id") for it in exact}
        page_exact = {((it.get("source") or {}).get("page_id")) for it in exact if it.get("kind") == "memory_page"}
        items = []
        candidate_ids = {c.get('id') for c in candidates}
        for it in exact:
            item = copy.deepcopy(it)
            if item.get('id') in candidate_ids:
                permitted = [who for who, allowed in plan.get('audiences', {}).items() if item['id'] in allowed]
                if not permitted:
                    continue
                item['_retrieval_for'] = permitted
            item["score"] = float(item.get("score") or 0.0) + config.EMBED_EXACT_BOOST + _recency(item.get("seq"), plan.get("at_seq"))
            item["matched_by"] = "exact"
            items.append(item)
        diag = {"mode": "exact", "reason": reason, "matched": {"exact": len(exact), "semantic": 0, "both": 0}}
        if semantic_ok:
            valid_ids = {c.get('id') for c in candidates}
            selected_for = {}
            for who, allowed in plan.get('audiences', {}).items():
                selected, _ = _semantic_keep({k: v for k, v in (scores or {}).items() if k in allowed and k in valid_ids})
                for candidate_id in selected:
                    selected_for.setdefault(candidate_id, []).append(who)
            keep = set(selected_for)
            _, sdiag = _semantic_keep({k: v for k, v in (scores or {}).items() if k in keep})
            diag.update(sdiag)
            sem_count = both_count = 0
            for c in candidates:
                eid = c.get("id")
                if eid not in keep:
                    continue
                if c.get("page_id") and c.get("page_id") in page_exact:
                    # 精确页命中会与 fact/summary 重复；有 fact 级候选时让位
                    pass
                item = copy.deepcopy(c)
                item['_retrieval_for'] = selected_for[eid]
                item["score"] = float(scores[eid]) + (config.EMBED_EXACT_BOOST if c.get("source_id") in exact_ids else 0.0) \
                    + _recency(c.get("seq"), plan.get("at_seq"))
                item["matched_by"] = "both" if c.get("source_id") in exact_ids else "semantic"
                if item["matched_by"] == "both":
                    both_count += 1
                else:
                    sem_count += 1
                items.append(item)
            # 同页 fact/summary 已覆盖的精确页命中让位；没有 fact 级候选的页仍保留精确命中
            semantic_pages = {c.get("page_id") for c in candidates if c.get("id") in keep and c.get("page_id")}
            standing_pages = plan.get("standing_pages") or set()
            items = [it for it in items if not (it.get("kind") == "memory_page" and it.get("matched_by") == "exact"
                                                and ((it.get("source") or {}).get("page_id") in semantic_pages
                                                     or (it.get("source") or {}).get("page_id") in standing_pages))]
            diag["mode"] = "hybrid"
            diag["matched"] = {"exact": len([x for x in items if x.get("matched_by") == "exact"]),
                               "semantic": sem_count, "both": both_count}
        else:
            if isinstance(reason, str) and reason == "cancelled":
                return {"ok": False, "stale": False, "reason": "cancelled", "mode": "aborted"}
            diag["reason"] = reason or "fallback"
        packet["retrieved"] = items
        from .memory_knowledge import project_packet
        project_packet(host, s, packet, retrieved_budget=_budget, retrieved_mode='replace')
        final = packet['retrieved']
        diag.update(items=len(final), query_chars=sum(len(t) for t in plan.get("texts") or []),
                    index_version=plan.get("version"))
        return {"ok": True, "stale": False, "mode": diag["mode"], "reason": diag.get("reason"),
                "matched": diag["matched"], "index_version": plan.get("version"), "items": len(final),
                "query_chars": diag.get("query_chars"), "semantic": diag.get("semantic_kept"),
                "query_state": (qres or {}).get("query_state") or "not_recorded",
                **copy.deepcopy(plan.get("diagnostics") or {}), "final_injected": len(final),
                **{key: copy.deepcopy(qres[key]) for key in
                   ("indexed_candidates", "cache_hits", "requested_queries", "query_skip_reason", "query_count_unit", "provider_calls")
                   if key in (qres or {})}}
