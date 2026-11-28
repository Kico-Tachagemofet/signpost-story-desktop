# memory_facts.py — T-064 F2 记忆事实更新/替代（纯逻辑）
#
# 边界：
# - 只读页/事实，不改原始历史，不调模型，不依赖 Host。
# - 显式替代：fact["supersedes"] / ["replaces"] 里的 `page_id#fact_n` 引用。
# - 旧页兼容回退：较新的 resolved 事实在同 kind、同规范化文本下替代较早 open 事实。
#   这是确定性的兼容规则，不做相似度猜测；新数据应优先写显式 supersedes。
# - 返回的是“派生生效集”，用于 standing / 后续检索过滤；原始 fact 仍在页里可回查。
import re

_WS = re.compile(r"\s+")


def normalize_text(text):
    """只做空白规范化；不改标点/措辞，避免把“相似”当同一事实。"""
    return _WS.sub(" ", str(text or "").strip())


def fact_ref(page_id, fact_n):
    return f"{page_id}#{int(fact_n)}"


def parse_ref(value):
    """接受 `page#n` 字符串或 {page_id, fact_n} / {page, n} 对象；非法返回 None。"""
    if isinstance(value, dict):
        page_id = value.get("page_id") or value.get("page")
        n = value.get("fact_n", value.get("n"))
        if page_id is None or n is None:
            return None
        try:
            n = int(n)
        except (TypeError, ValueError):
            return None
        if not str(page_id) or n < 1:
            return None
        return str(page_id), n
    s = str(value or "")
    if "#" not in s:
        return None
    page_id, _, n = s.rpartition("#")
    try:
        n = int(n)
    except (TypeError, ValueError):
        return None
    if not page_id or n < 1:
        return None
    return page_id, n


def supersedes_refs(fact):
    raw = (fact or {}).get("supersedes")
    if raw is None:
        raw = (fact or {}).get("replaces")
    if raw is None:
        return []
    if isinstance(raw, (str, dict)):
        raw = [raw]
    if not isinstance(raw, list):
        return []
    out = []
    for item in raw:
        parsed = parse_ref(item)
        if parsed and fact_ref(*parsed) not in out:
            out.append(fact_ref(*parsed))
    return out


def iter_facts(pages):
    """按传入页顺序产出事实行；页应已按 seq 升序。"""
    for page in pages or []:
        page_id = str(page.get("page_id") or "")
        seq = int(page.get("seq") or 0)
        for n, fact in enumerate(page.get("facts") or [], 1):
            if not isinstance(fact, dict):
                continue
            yield {
                "ref": fact_ref(page_id, n), "page_id": page_id, "page": page,
                "fact": fact, "fact_n": n, "seq": seq,
                "kind": str(fact.get("kind") or ""), "status": str(fact.get("status") or "open"),
                "text": str(fact.get("text") or ""), "norm": normalize_text(fact.get("text")),
                "subjects": tuple(sorted(str(x) for x in (fact.get("subjects") or []))),
                "conditions": normalize_text(fact.get("conditions")),
            }


def _active(row):
    """页可选 active=False（停用页）；缺省视为有效。调用方应优先传 active_pages。"""
    return (row.get("page") or {}).get("active", True) is not False


def _pos(row):
    """事实发生位置：优先来源 seq（一条正文可支撑多个动作），页写入 seq 只作兜底。"""
    fact = row.get("fact") or {}
    seqs = []
    for x in fact.get("source_seqs") or []:
        try:
            seqs.append(int(x))
        except (TypeError, ValueError):
            continue
    page_seq = int(row.get("seq") or 0)
    return ((max(seqs) if seqs else page_seq), page_seq, int(row.get("fact_n") or 0))


def repair_aliases(pages):
    """修复页的 carried/merged 映射：旧 ref → 新 ref；供跨页 supersedes 解析。"""
    out = {}
    for page in pages or []:
        meta = page.get("repair") or {}
        for key in ("carried", "merged"):
            for item in meta.get(key) or []:
                if not isinstance(item, dict):
                    continue
                old, new = item.get("ref"), item.get("new_ref")
                if old and new:
                    out[str(old)] = str(new)
    return out


def _follow_alias(ref, aliases):
    for _ in range(16):
        nxt = (aliases or {}).get(ref)
        if not nxt or nxt == ref:
            break
        ref = nxt
    return ref


def superseded_refs(pages, aliases=None):
    """→ {被替代 fact_ref: {"by": 替代者 ref, "reason": "explicit"|"legacy_exact_resolved"}}。

    只标记“较新事实替代较早事实”；自引用、未来引用、停用页之间的引用都不生效。
    显式替代允许 kind/text/subjects/conditions 不同，但目标必须存在、有效且位置更早。
    """
    rows = list(iter_facts(pages))
    by_ref = {r["ref"]: r for r in rows}
    out = {}
    # 显式替代：目标必须存在、有效、且严格早于声明者（防未来引用 / 自引用 / 反向边）。
    for r in rows:
        if not _active(r):
            continue
        for target in supersedes_refs(r["fact"]):
            target = _follow_alias(target, aliases)
            if target == r["ref"]:
                continue
            t = by_ref.get(target)
            if t is None or not _active(t):
                continue
            if _pos(t) >= _pos(r):
                continue
            out.setdefault(target, {"by": r["ref"], "reason": "explicit"})
    # 旧页兼容：同 kind + 同规范化文本 + 同 subjects + 同 conditions，
    # 较新的 resolved 替代较早的 open；条件/主体不同则必须走显式 supersedes。
    groups = {}
    for r in rows:
        if not _active(r):
            continue
        if r["kind"] and r["norm"]:
            groups.setdefault((r["kind"], r["norm"], r["subjects"], r["conditions"]), []).append(r)
    for group in groups.values():
        resolved = [r for r in group if r["status"] == "resolved"]
        if not resolved:
            continue
        for r in group:
            if r["status"] != "open":
                continue
            later = [x for x in resolved if _pos(x) > _pos(r)]
            if later:
                latest = max(later, key=_pos)
                out.setdefault(r["ref"], {"by": latest["ref"], "reason": "legacy_exact_resolved"})
    return out


def effective_open_facts(pages, aliases=None):
    """→ 未被替代的 open 事实行（按页/事实原顺序）。standing 及后续 M5 过滤共用。"""
    superseded = superseded_refs(pages, aliases=aliases)
    return [r for r in iter_facts(pages) if r["status"] == "open" and r["ref"] not in superseded]


def explain_ref(pages, ref, aliases=None):
    """回查一个 ref 的派生状态；供测试/诊断。"""
    parsed = parse_ref(ref)
    if not parsed:
        return None
    target = fact_ref(*parsed)
    superseded = superseded_refs(pages, aliases=aliases)
    row = next((r for r in iter_facts(pages) if r["ref"] == target), None)
    if row is None:
        return None
    return {**row, "superseded_by": superseded.get(target)}
