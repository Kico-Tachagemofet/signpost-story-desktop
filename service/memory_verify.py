"""来源回查与健康检查（T-058 · 记忆 M2a；契约 2 §3.20、§5 派生侧文件）。

两个只读用途，都不写事件、不调模型：
- `open_page(host, s, page_id)`：回到原文。页级 `source_event_ids` 逐条解析成事件（present / voided / unknown / missing）；
  每条 fact 的 `source_seqs` 按序号解析到原文，找不到的进 `missing_seqs`，不拿别的页顶替。
  fact 的 `source_seqs` 是模型自指、只做过范围校验；响应标 `fact_citation: "model_asserted"`，页级 `source_event_ids`
  才是系统校验过的来源。
- `verify_page` / `verify_all` / `verify_index`：来源与索引的健康检查。error：页没有任何来源、来源事件在日志里找不到、
  来源事件序号落在 `seq_range` 外、fact 序号落在页范围外。warn：fact 没有 `source_seqs`、fact 指的序号不在本页来源集合里、
  页已停用、索引还有 pending、embedding 不可用。

状态：`present`（当前谱系、未作废）/ `voided`（被 record.voided 指向，原文仍可读）/ `unknown`（在日志里，但不在当前谱系）/
`missing`（日志里也没有）。open source 用 `Session.view()`（含作废），verify 的索引部分用 `Embeddings.view()`。
调用方持宿主锁（`verify_all` 自己取一次）。
"""
from . import config, events as ev
from .describe import describe

PAGE_TYPE = "memory.page_written"
MAX_TEXT = config.MEMORY_OPEN_SOURCE_TEXT_MAX


def _clip(text, n=None):
    t = str(text or "")
    n = MAX_TEXT if n is None else int(n)
    return t if len(t) <= n else t[:n]


def _seqs(value):
    """fact.source_seqs → 整数列表（验证器存的是 int；手写 / 旧数据里的数字字符串也认）。"""
    out = []
    for x in value or []:
        try:
            out.append(int(x))
        except (TypeError, ValueError):
            continue
    return out


def voided_ids(view):
    out = set()
    for e in view:
        if e.get("type") == "record.voided":
            p = e.get("payload") or {}
            out.update(p.get("target_ids") or [])
            out.update(p.get("cascade") or [])
    return out


def page_records(s):
    """当前分支谱系里所有 memory.page_written（含页事件本身被作废的），按 seq 升序。
    每页多 `active` / `deactivated`：页自己的事件被作废 → page_voided；来源之一被作废 → source_voided。"""
    view = s.view()
    voided = voided_ids(view)
    out = []
    for e in view:
        if e.get("type") != PAGE_TYPE:
            continue
        p = e.get("payload") or {}
        own = e.get("event_id") in voided
        hit = [i for i in (p.get("source_event_ids") or []) if i in voided]
        if own:
            deact = {"reason": "page_voided"}
        elif hit:
            deact = {"reason": "source_voided", "voided_source_event_ids": hit}
        else:
            deact = None
        out.append({**p, "event_id": e.get("event_id"), "seq": e.get("seq"), "ts": e.get("ts"),
                    "active": deact is None, "deactivated": deact})
    from .memory_history import inherited_pages
    from .memory_knowledge import apply_revisions
    out += inherited_pages(s)
    out.sort(key=lambda p: int(p.get("seq") or 0))
    return apply_revisions(s, out)


def resolve_page(s, page_id):
    return next((p for p in page_records(s) if p.get("page_id") == page_id), None)


def context(s):
    """一次读视图建好的查找表：当前谱系、完整日志、作废集合、按 seq 的索引。"""
    view = s.view()
    log = list(getattr(s.log, "events", []) or [])
    view_by_id = {e.get("event_id"): e for e in view}
    log_by_id = {e.get("event_id"): e for e in log}
    view_by_seq, log_by_seq = {}, {}
    for e in view:
        view_by_seq.setdefault(int(e.get("seq") or 0), e)
    for e in log:
        log_by_seq.setdefault(int(e.get("seq") or 0), e)
    return {"view": view, "log": log, "view_by_id": view_by_id, "log_by_id": log_by_id,
            "voided": voided_ids(view), "view_by_seq": view_by_seq, "log_by_seq": log_by_seq}


def raw_text(e):
    """事件 → 人能读的原文：正文取 prose，台词带说话人，输入取 text，其余用 describe 的人话。"""
    p = e.get("payload") or {}
    t = e.get("type")
    if t == "narration.rendered":
        return str(p.get("prose") or "")
    if t == "npc.line":
        return f"{p.get('npc_ref') or '?'}：“{p.get('text') or ''}”"
    if t == "player.action":
        return str(p.get("text") or "")
    return describe(e).split("] ", 1)[-1]


def status_of(event_id, ctx):
    if event_id in ctx["view_by_id"]:
        return "voided" if event_id in ctx["voided"] else "present"
    if event_id in ctx["log_by_id"]:
        return "unknown"
    return "missing"


def source_view(e, ctx):
    text = raw_text(e)
    return {"event_id": e.get("event_id"), "seq": e.get("seq"), "type": e.get("type"),
            "status": status_of(e.get("event_id"), ctx), "text": _clip(text), "chars": len(text),
            "truncated": len(text) > MAX_TEXT, "event_ts": e.get("ts")}


def open_page(host, s, page_id):
    """→ 来源回查的完整响应；没有这一页 → None。调用方持宿主锁。"""
    page = resolve_page(s, page_id)
    if page is None:
        return None
    if page.get("origin"):
        original = host.memory.history_source(page_id)
        return {"ok": True, "page_id": page_id, "page": page, "active": page["active"],
                "deactivated": page.get("deactivated"), "fact_citation": "external_origin",
                "citation_note": "原页身份独立于本局序号；继承事件只证明当前选择。",
                "sources": [{"origin": original["origin"], "text": _clip(original["raw"]),
                             "chars": len(original["raw"]), "truncated": len(original["raw"]) > MAX_TEXT,
                             "status": "present"}],
                "missing": [], "facts": [{"n": n, **f, "citation": "external_origin",
                                         "resolved": f.get("origin_refs") or [], "missing_seqs": []}
                                        for n, f in enumerate(page.get("facts") or [], 1)]}
    ctx = context(s)
    sources, missing = [], []
    for eid in page.get("source_event_ids") or []:
        e = ctx["view_by_id"].get(eid) or ctx["log_by_id"].get(eid)
        if e is None:
            missing.append({"event_id": eid, "status": "missing"})
        else:
            sources.append(source_view(e, ctx))
    page_source_ids = {x["event_id"] for x in sources}
    facts = []
    for n, f in enumerate(page.get("facts") or [], 1):
        seqs = _seqs(f.get("source_seqs"))
        resolved, missing_seqs = [], []
        for seq in seqs:
            e = ctx["view_by_seq"].get(seq) or ctx["log_by_seq"].get(seq)
            if e is None:
                missing_seqs.append(seq)
                continue
            rec = source_view(e, ctx)
            rec["in_page_sources"] = e.get("event_id") in page_source_ids
            resolved.append(rec)
        facts.append({"n": n, "text": f.get("text"), "kind": f.get("kind"), "status": f.get("status"),
                      "conditions": f.get("conditions") or "", "source_seqs": seqs, "citation": "model_asserted",
                      "resolved": resolved, "missing_seqs": missing_seqs})
    return {"ok": True, "page_id": page_id, "page": page,
            "active": page.get("active"), "deactivated": page.get("deactivated"),
            "fact_citation": "model_asserted",
            "citation_note": "fact 的 source_seqs 由模型自指，只做过范围校验；这里列的是它指到的原文，不是证明。"
                             "页级 source_event_ids 才是系统校验过的来源。",
            "sources": sources, "missing": missing, "facts": facts}


def verify_page(host, s, page, ctx=None):
    """一页的来源检查 → {page_id, active, errors[], warnings[], sources, facts}。"""
    ctx = ctx or context(s)
    pid = page.get("page_id")
    rng = page.get("seq_range") or [None, None]
    try:
        lo, hi = int(rng[0]), int(rng[1])
    except (TypeError, ValueError):
        lo = hi = None
    errors, warnings = [], []
    if page.get("origin"):
        for n, f in enumerate(page.get("facts") or [], 1):
            if f.get("source_seqs") or page["origin"] not in (f.get("origin_refs") or []):
                errors.append({"code": "external_source_invalid", "page_id": pid, "fact_n": n,
                               "detail": "外部事实必须引用原页身份，不能伪造本局序号"})
        return {"page_id": pid, "active": bool(page.get("active")), "errors": errors, "warnings": warnings,
                "sources": 1, "facts": len(page.get("facts") or []), "origin": page["origin"]}
    source_ids = list(page.get("source_event_ids") or [])
    if not source_ids:
        errors.append({"code": "no_source", "page_id": pid, "detail": "页没有任何来源事件"})
    source_set = set()
    for eid in source_ids:
        e = ctx["view_by_id"].get(eid) or ctx["log_by_id"].get(eid)
        if e is None:
            errors.append({"code": "source_missing", "page_id": pid, "event_id": eid,
                           "detail": "来源事件在日志里找不到"})
            continue
        source_set.add(eid)
        seq = int(e.get("seq") or 0)
        if lo is not None and not (lo <= seq <= hi):
            errors.append({"code": "source_out_of_range", "page_id": pid, "event_id": eid, "seq": seq,
                           "seq_range": [lo, hi], "detail": "来源事件的序号落在页的 seq_range 外"})
    for n, f in enumerate(page.get("facts") or [], 1):
        seqs = _seqs(f.get("source_seqs"))
        if not seqs:
            warnings.append({"code": "fact_without_source", "page_id": pid, "fact_n": n,
                             "detail": "这一条 fact 没有 source_seqs"})
        for seq in seqs:
            if lo is not None and not (lo <= seq <= hi):
                errors.append({"code": "fact_source_out_of_range", "page_id": pid, "fact_n": n, "seq": seq,
                               "seq_range": [lo, hi], "detail": "fact 指的序号落在页的 seq_range 外"})
                continue
            e = ctx["view_by_seq"].get(seq)
            if e is None:
                warnings.append({"code": "fact_source_missing", "page_id": pid, "fact_n": n, "seq": seq,
                                 "detail": "fact 指的序号找不到对应事件"})
                continue
            if e.get("event_id") not in source_set:
                warnings.append({"code": "fact_source_not_in_page", "page_id": pid, "fact_n": n, "seq": seq,
                                 "event_id": e.get("event_id"),
                                 "detail": "fact 指的序号不在本页来源集合里"})
    if not page.get("active"):
        warnings.append({"code": "page_inactive", "page_id": pid, "deactivated": page.get("deactivated"),
                         "detail": "页已停用；原文仍可按页回查"})
    return {"page_id": pid, "active": bool(page.get("active")), "errors": errors, "warnings": warnings,
            "sources": len(source_ids), "facts": len(page.get("facts") or [])}


def verify_index(host, s, embeddings):
    """索引健康：条目数、pending、embedding 状态 → {status, index_version, entries, pending, warnings[], errors[]}。调用方持宿主锁。"""
    if embeddings is None:
        return {"status": None, "index_version": None, "entries": 0, "pending": 0,
                "warnings": [{"code": "embedding_unavailable", "detail": "没有挂 embedding 一侧"}], "errors": []}
    view = embeddings.view(s)
    warnings, errors = [], []
    status = str(view.get("status") or "")
    if status.startswith("unavailable"):
        warnings.append({"code": "embedding_unavailable", "status": status,
                         "detail": "embedding 不可用：%s" % status})
    pending = int(view.get("pending") or 0)
    if pending:
        warnings.append({"code": "index_pending", "pending": pending,
                         "detail": "还有 %d 条没进索引（下一次 pass 继续补，或 POST /memory/reindex）" % pending})
    return {"status": status, "index_version": view.get("index_version"), "entries": view.get("entries"),
            "pending": pending, "warnings": warnings, "errors": errors}


def verify_all(host, s, embeddings=None, page_id=None):
    """全部页（或指定一页）+ 索引 → {ok, healthy, pages, errors[], warnings[], page_checks[], index}。
    自己取宿主锁（RLock；调用方已经在锁内也没问题）。没有这一页 → None；局已换 → skipped。"""
    with host.lock:
        if host.session is not s:
            return {"ok": True, "healthy": False, "skipped": "session_closed", "branch_id": None, "pages": 0,
                    "page_id": page_id, "errors": [], "warnings": [], "page_checks": [], "index": None,
                    "checked_at": ev.now_iso()}
        if page_id is not None:
            page = resolve_page(s, page_id)
            if page is None:
                return None
            targets = [page]
        else:
            targets = page_records(s)
        ctx = context(s)
        checks = [verify_page(host, s, p, ctx) for p in targets]
        errors = [e for c in checks for e in c["errors"]]
        warnings = [w for c in checks for w in c["warnings"]]
        index = verify_index(host, s, embeddings)
        errors += index.get("errors") or []
        warnings += index.get("warnings") or []
        return {"ok": True, "healthy": not errors, "branch_id": s.branch_id, "pages": len(targets),
                "page_id": page_id, "errors": errors, "warnings": warnings,
                "page_checks": [c for c in checks if c["errors"] or c["warnings"]],
                "index": index, "checked_at": ev.now_iso()}
