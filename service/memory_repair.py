# memory_repair.py — T-064 F2/M3 旧页修复范围（纯逻辑）
#
# 现状缺口：memory.last_page_to 取最高有效页 seq_range[1]，只能追加尾段；旧页某来源被撤回、
# 同页其他来源仍有效、后面又已有较新有效页时，旧洞落在高水位之前，现有 pass 不会补。
#
# 本模块只计算“需要修复的范围”，不调度模型、不写事件：
# - 只看当前谱系页（含已停用页）与作废集合；
# - 一页任一 source_event_id 被作废 → 该页进入修复范围；
# - 范围取该页所有来源事件 seq 的 min..max（无事件时退回 seq_range）；
# - 同页仍有效的 facts 作为 remaining_fact_refs 返回，供后续提取去重/保留；
# - 不按相似度猜事实，不重写原始页。
import hashlib
import heapq

from .memory_facts import fact_ref, iter_facts, normalize_text, parse_ref


def _page_sources(page, by_id):
    ids = [str(x) for x in (page.get("source_event_ids") or []) if x]
    seqs = []
    for eid in ids:
        e = by_id.get(eid) or {}
        try:
            seqs.append(int(e.get("seq")))
        except (TypeError, ValueError):
            continue
    if not seqs:
        rng = page.get("seq_range") or []
        try:
            seqs = [int(rng[0]), int(rng[1])]
        except (TypeError, ValueError, IndexError):
            seqs = []
    return ids, seqs


def _refs(value):
    """repair_of / supersedes 一类字段：字符串、对象或数组 → 字符串列表。"""
    if value is None:
        return []
    if isinstance(value, (str, dict)):
        value = [value]
    if not isinstance(value, (list, tuple)):
        return []
    out = []
    for item in value:
        if isinstance(item, dict):
            item = item.get("page_id") or item.get("page")
        if item is None:
            continue
        item = str(item)
        if item and item not in out:
            out.append(item)
    return out


def voided_reasons(events):
    """record.voided 的 target_ids / cascade → reason 集合；cascade 继承同一个 reason。"""
    out = {}
    for e in events or []:
        if e.get("type") != "record.voided":
            continue
        payload = e.get("payload") or {}
        reason = payload.get("reason")
        for key in ("target_ids", "cascade"):
            for target in payload.get(key) or []:
                if target:
                    out.setdefault(str(target), set()).add(str(reason) if reason is not None else "")
    return out



def repair_units(pages, events, voided_ids):
    """→ 按页的修复单元列表（seq 升序）。

    `pages`：当前分支谱系的 memory.page_written payload（含 active 标记可选）。
    `events`：当前谱系事件（含被作废事件本身），用于把 source_event_id 映射到 seq。
    `voided_ids`：record.voided 的 target_ids + cascade。

    事实状态：
    - remaining_fact_refs：本事实全部 source_seqs 能映射到现存事件、这些事件属于本页来源集、且均未被撤回；
    - affected_fact_refs：本事实至少一个来源事件被撤回；
    - uncertain_fact_refs：来源缺失、映射不全、source_seqs 为空、或事件不属于本页来源集；
      不能从“没在已知作废 seq 里”推出仍有效。
    """
    by_id = {e.get("event_id"): e for e in (events or []) if e.get("event_id")}
    by_seq = {}
    for e in events or []:
        try:
            by_seq[int(e.get("seq"))] = e
        except (TypeError, ValueError):
            continue
    voided = set(voided_ids or [])
    repaired = set()
    for page in pages or []:
        for pid in _refs(page.get("repair_of")):
            if pid and pid != str(page.get("page_id") or ""):
                repaired.add(pid)
    for event in events or []:
        if event.get("type") != "record.voided":
            continue
        payload = event.get("payload") or {}
        if payload.get("reason") == "memory_repair_empty":
            repaired.update(_refs(payload.get("repair_of")))
            repaired.update(_refs(payload.get("page_ids")))
    units = []
    for page in pages or []:
        page_id = str(page.get("page_id") or "")
        if page_id and page_id in repaired:
            continue
        source_ids, seqs = _page_sources(page, by_id)
        hit = [eid for eid in source_ids if eid in voided]
        if not hit:
            continue
        source_set = set(source_ids)
        page_sources_complete = all(eid in by_id for eid in source_ids)
        remaining, affected, uncertain, states = [], [], [], []
        for n, f in enumerate(page.get("facts") or [], 1):
            ref = fact_ref(page.get("page_id"), n)
            fseqs = []
            for x in f.get("source_seqs") or []:
                try:
                    fseqs.append(int(x))
                except (TypeError, ValueError):
                    continue
            if not fseqs:
                uncertain.append(ref)
                states.append({"ref": ref, "state": "uncertain", "reason": "no_source_seqs"})
                continue
            missing = [s for s in fseqs if s not in by_seq]
            outside = [s for s in fseqs if s in by_seq and by_seq[s].get("event_id") not in source_set]
            if missing or outside:
                uncertain.append(ref)
                states.append({"ref": ref, "state": "uncertain",
                               "reason": "source_missing" if missing else "source_not_in_page"})
                continue
            if not page_sources_complete:
                uncertain.append(ref)
                states.append({"ref": ref, "state": "uncertain", "reason": "page_sources_incomplete"})
                continue
            if any(by_seq[s].get("event_id") in voided for s in fseqs):
                affected.append(ref)
                states.append({"ref": ref, "state": "affected", "reason": "source_voided"})
            else:
                remaining.append(ref)
                states.append({"ref": ref, "state": "remaining", "reason": "sources_valid"})
        if seqs:
            lo, hi = min(seqs), max(seqs)
        else:
            rng = page.get("seq_range") or [0, 0]
            try:
                lo, hi = int(rng[0]), int(rng[1])
            except (TypeError, ValueError, IndexError):
                lo = hi = 0
        units.append({
            "page_id": page.get("page_id"),
            "page_event_id": page.get("event_id"),
            "scene_id": page.get("scene_id"),
            "repair_of": _refs(page.get("repair_of")),
            "source_event_ids": source_ids,
            "voided_source_event_ids": hit,
            "seq_range": [lo, hi],
            "remaining_fact_refs": remaining,
            "affected_fact_refs": affected,
            "uncertain_fact_refs": uncertain,
            "fact_states": states,
            "active": bool(page.get("active", True)),
        })
    units.sort(key=lambda u: (int(u.get("seq_range")[0]), str(u.get("page_id"))))
    return units


def repair_needed(pages, events, voided_ids):
    return bool(repair_units(pages, events, voided_ids))


def merge_overlapping(units):
    """把重叠/相邻的修复区间合并，保留所有来源与 remaining refs；供一次提取覆盖多个旧洞。
    只合并同一 scene 的页；不合并仅相邻但无重叠的页（避免把两段无关剧情拼成一段）。"""
    out = []
    for u in sorted(units or [], key=lambda x: (int(x["seq_range"][0]), int(x["seq_range"][1]))):
        if (out and int(u["seq_range"][0]) <= int(out[-1]["seq_range"][1])
                and (u.get("scene_id") or "") == (out[-1].get("scene_id") or "")):
            prev = out[-1]
            prev["seq_range"] = [min(int(prev["seq_range"][0]), int(u["seq_range"][0])),
                                 max(int(prev["seq_range"][1]), int(u["seq_range"][1]))]
            for key in ("source_event_ids", "voided_source_event_ids", "remaining_fact_refs",
                        "affected_fact_refs", "uncertain_fact_refs", "repair_of", "page_ids"):
                if key == "page_ids":
                    prev.setdefault("page_ids", [prev.get("page_id")])
                    prev["page_ids"] += [u.get("page_id")]
                    prev["page_ids"] = [x for i, x in enumerate(prev["page_ids"]) if x and x not in prev["page_ids"][:i]]
                else:
                    prev[key] = list(dict.fromkeys((prev.get(key) or []) + (u.get(key) or [])))
            seen = {x.get("ref") for x in (prev.get("fact_states") or [])}
            prev["fact_states"] = list(prev.get("fact_states") or []) + [
                x for x in (u.get("fact_states") or []) if x.get("ref") not in seen]
        else:
            out.append(dict(u))
    return out


def _landed_replacement_beats(unit, events, voided):
    """本单元作废来源所在拍里，已经有一版非作废 narration.rendered 落账的拍。"""
    by_id = {e.get("event_id"): e for e in (events or []) if e.get("event_id")}
    voided_beats = {}
    for eid in unit.get("voided_source_event_ids") or []:
        e = by_id.get(eid) or {}
        beat_id = e.get("beat_id")
        if not beat_id:
            continue
        try:
            seq = int(e.get("seq") or 0)
        except (TypeError, ValueError):
            seq = 0
        voided_beats[beat_id] = max(voided_beats.get(beat_id, 0), seq)
    out = []
    for beat_id, after_seq in voided_beats.items():
        for e in events or []:
            if e.get("type") != "narration.rendered" or e.get("beat_id") != beat_id:
                continue
            if e.get("event_id") in voided:
                continue
            try:
                seq = int(e.get("seq") or 0)
            except (TypeError, ValueError):
                continue
            if seq > after_seq:
                out.append(beat_id)
                break
    return out


def _readiness(unit, events, voided, reasons, landed):
    """ready / awaiting_replacement / abandoned。

    只有 regenerate 作废了 narration、且同拍还没有新正文时，才可能需要等；
    如果之后已经出现别的拍的新正文，说明用户放弃重写，按旧范围立即修。
    """
    by_id = {e.get("event_id"): e for e in (events or []) if e.get("event_id")}
    regen = []
    for eid in unit.get("voided_source_event_ids") or []:
        if "regenerate" in (reasons.get(eid) or set()):
            regen.append(by_id.get(eid) or {"event_id": eid})
    if not regen:
        return "ready"
    if landed:
        return "ready"
    after = 0
    beats = set()
    for e in regen:
        try:
            after = max(after, int(e.get("seq") or 0))
        except (TypeError, ValueError):
            pass
        if e.get("beat_id"):
            beats.add(e["beat_id"])
    for e in events or []:
        if e.get("type") != "narration.rendered" or e.get("event_id") in voided:
            continue
        if e.get("beat_id") in beats:
            continue
        try:
            seq = int(e.get("seq") or 0)
        except (TypeError, ValueError):
            continue
        if seq > after:
            return "abandoned"
    return "awaiting_replacement"


_REPLACEMENT_META_TYPES = ("record.voided", "model.call_recorded", "memory.page_written", "beat.failed", 'beat.cancelled')


def _replacement_events(beats, events, voided):
    """替换拍里仍有效的剧情事件。

    记忆/模型自己的记账事件也会继承当前拍号；它们若进入替换范围，会把失败录制
    当成新正文，扩出新的 repair_key，或在旧结果丢弃后改变待修范围。范围只认剧情事件。
    """
    beats = set(beats or [])
    return [e for e in (events or [])
            if e.get("beat_id") in beats and e.get("event_id") not in voided
            and e.get("type") not in _REPLACEMENT_META_TYPES]


def _active_page_overlaps(pages, page_ids, lo, hi):
    """旧范围/替换范围里是否夹着别的 active 页；有就不扩 target_range，避免跳段或重复提取。"""
    page_ids = set(page_ids or [])
    for p in pages or []:
        if p.get("page_id") in page_ids or not p.get("active", True):
            continue
        rng = p.get("seq_range") or []
        try:
            plo, phi = int(rng[0]), int(rng[1])
        except (TypeError, ValueError, IndexError):
            continue
        if plo <= hi and phi >= lo:
            return True
    return False


def _has_text(events, voided, lo, hi):
    for e in events or []:
        if e.get("event_id") in voided or e.get("type") not in ("narration.rendered", "npc.line"):
            continue
        try:
            seq = int(e.get("seq") or 0)
        except (TypeError, ValueError):
            continue
        if lo <= seq <= hi:
            return True
    return False


def _plan_from_unit(unit, pages_by_id, events, voided, reasons, readiness):
    by_id = {e.get("event_id"): e for e in (events or []) if e.get("event_id")}
    page_ids = [pid for pid in (unit.get("page_ids") or [unit.get("page_id")]) if pid]
    page_ids = [pid for i, pid in enumerate(page_ids) if pid not in page_ids[:i]]
    ancestors = []
    for pid in page_ids:
        ancestors.extend(_refs((pages_by_id.get(pid) or {}).get("repair_of")))
    repair_of = [pid for i, pid in enumerate(page_ids + ancestors) if pid and pid not in (page_ids + ancestors)[:i]]

    lo, hi = (int(unit["seq_range"][0]), int(unit["seq_range"][1]))
    landed = _landed_replacement_beats(unit, events, voided)
    repl = _replacement_events(landed, events, voided)
    repl_range = None
    if repl:
        seqs = []
        for e in repl:
            try:
                seqs.append(int(e.get("seq") or 0))
            except (TypeError, ValueError):
                continue
        if seqs:
            repl_range = [min(seqs), max(seqs)]

    deferred = False
    target = [lo, hi]
    if readiness in ("ready", "abandoned") and repl_range:
        target_hi = max(hi, repl_range[1])
        if target_hi > hi and _active_page_overlaps(pages_by_id.values(), page_ids, lo, target_hi):
            deferred = True
        else:
            target = [min(lo, repl_range[0]), target_hi]

    fact_order = {}
    for pid in page_ids:
        page = pages_by_id.get(pid) or {}
        page_seq = int(page.get("seq") or 0)
        for n, _ in enumerate(page.get("facts") or [], 1):
            fact_order[fact_ref(pid, n)] = [page_seq, n]
    valid_old = [eid for eid in (unit.get("source_event_ids") or []) if eid not in voided and eid in by_id]
    repl_ids = [e.get("event_id") for e in repl] if target[1] >= (repl_range[1] if repl_range else hi) and not deferred else []
    source_event_ids = [x for i, x in enumerate(valid_old + repl_ids) if x and x not in (valid_old + repl_ids)[:i]]
    has_text = _has_text(events, voided, target[0], target[1])
    # 旧事实不因后来页同文而删除；保留它作为后来页撤回后的依赖。
    # 最终生效顺序由 memory_facts 的来源 seq 时间 + 修复页 carried/merged 别名处理。
    remaining_refs = list(unit.get("remaining_fact_refs") or [])
    review_refs = list(unit.get("uncertain_fact_refs") or [])
    for pid in page_ids:
        old = pages_by_id.get(pid) or {}
        review = (old.get("repair") or {}).get("review") or {}
        for ref in review.get("refs") or []:
            if ref not in review_refs:
                review_refs.append(ref)
    if readiness in ("ready", "abandoned") and not has_text:
        if not unit.get("remaining_fact_refs") and not unit.get("uncertain_fact_refs") and not review_refs:
            readiness = "closed_empty"
        else:
            readiness = "needs_review"
    scene_id = unit.get("scene_id")
    if scene_id is None and page_ids:
        scene_id = (pages_by_id.get(page_ids[0]) or {}).get("scene_id")
    key = hashlib.sha256(("|".join(repair_of) + f":{target[0]}-{target[1]}").encode("utf-8")).hexdigest()[:16]
    return {
        "page_ids": page_ids,
        "repair_of": repair_of,
        "scene_id": scene_id,
        "seq_range": [lo, hi],
        "target_range": target,
        "source_event_ids": source_event_ids,
        "voided_source_event_ids": list(unit.get("voided_source_event_ids") or []),
        "remaining_fact_refs": remaining_refs,
        "fact_order": fact_order,
        "affected_fact_refs": list(unit.get("affected_fact_refs") or []),
        "uncertain_fact_refs": list(unit.get("uncertain_fact_refs") or []),
        "review_refs": review_refs,
        "has_text": has_text,
        "replacement_beat_ids": landed,
        "readiness": readiness,
        "deferred_replacement": deferred,
        "repair_key": key,
        "fact_states": list(unit.get("fact_states") or []),
    }


def repair_plans(pages, events, voided_ids):
    """→ 可执行修复计划（纯计算）。

    同一 scene + 同一 readiness 的单元才合并；等待替换的单元不会阻塞 ready 单元。
    target_range 只在没有别的 active 页夹在旧范围与替换拍之间时才扩到替换拍。
    """
    units = repair_units(pages, events, voided_ids)
    if not units:
        return []
    voided = set(voided_ids or [])
    reasons = voided_reasons(events)
    pages_by_id = {p.get("page_id"): p for p in (pages or []) if p.get("page_id")}
    annotated = []
    for u in units:
        landed = _landed_replacement_beats(u, events, voided)
        readiness = _readiness(u, events, voided, reasons, landed)
        annotated.append({**u, "_readiness": readiness})
    groups = {}
    for u in annotated:
        groups.setdefault((u.get("scene_id") or "", u["_readiness"]), []).append(u)
    plans = []
    for group_key in sorted(groups, key=lambda k: (str(k[0]), str(k[1]))):
        readiness = group_key[1]
        for merged in merge_overlapping(groups[group_key]):
            plans.append(_plan_from_unit(merged, pages_by_id, events, voided, reasons, readiness))
    plans.sort(key=lambda p: (int(p["target_range"][0]), int(p["target_range"][1]), "|".join(p["page_ids"])))
    return plans


def repair_summary(pages, events, voided_ids):
    """只读修复意图摘要：给 view_memory / 调度器用；不触发模型、不写事件。

    `plans` 是可执行单元；`replacement_beat_ids` 只列已经落账的新正文拍；
    `awaiting_replacement` / `deferred_replacement` 让界面能说清“为什么还没修”。
    """
    units = repair_units(pages, events, voided_ids)
    plans = repair_plans(pages, events, voided_ids)

    def union(key):
        out = []
        for u in units:
            for x in u.get(key) or []:
                if x not in out:
                    out.append(x)
        return out

    page_ids = []
    for p in plans:
        for pid in p.get("page_ids") or []:
            if pid and pid not in page_ids:
                page_ids.append(pid)
    replacement_beats = []
    for p in plans:
        for beat in p.get("replacement_beat_ids") or []:
            if beat not in replacement_beats:
                replacement_beats.append(beat)
    referenced = set()
    for p in pages or []:
        for pid in _refs(p.get("repair_of")):
            referenced.add(pid)
    review = []
    for p in pages or []:
        if p.get("page_id") in referenced:
            continue
        meta = (p.get("repair") or {}).get("review") or {}
        refs = list(meta.get("refs") or [])
        if refs:
            review.append({"page_id": p.get("page_id"), "repair_of": _refs(p.get("repair_of")),
                           "status": meta.get("status") or "partial", "refs": refs})
    for p in plans:
        if p.get("readiness") == "needs_review" or p.get("review_refs"):
            review.append({"page_ids": list(p.get("page_ids") or []),
                           "status": "needs_review" if p.get("readiness") == "needs_review" else "partial",
                           "refs": list(p.get("review_refs") or []),
                           "remaining_fact_refs": list(p.get("remaining_fact_refs") or [])})
    cleared = []
    for e in events or []:
        if e.get("type") != "record.voided":
            continue
        payload = e.get("payload") or {}
        if payload.get("reason") == "memory_repair_empty":
            cleared.append({"event_id": e.get("event_id"), "page_ids": list(payload.get("page_ids") or []),
                            "range": payload.get("range")})
    fact_states = [x for u in units for x in (u.get("fact_states") or [])]
    return {
        "needs_repair": bool(units),
        "units": len(units),
        "merged_units": len(plans),
        "page_ids": page_ids,
        "seq_ranges": [list(p.get("seq_range") or [0, 0]) for p in plans],
        "source_event_ids": union("source_event_ids"),
        "voided_source_event_ids": union("voided_source_event_ids"),
        "remaining_fact_refs": [ref for p in plans for ref in (p.get("remaining_fact_refs") or [])],
        "affected_fact_refs": union("affected_fact_refs"),
        "uncertain_fact_refs": union("uncertain_fact_refs"),
        "replacement_beat_ids": replacement_beats,
        "fact_states": fact_states,
        "plans": plans,
        "actionable": [p["page_ids"] for p in plans if p.get("readiness") in ("ready", "abandoned", "closed_empty")],
        "awaiting_replacement": [p["page_ids"] for p in plans if p["readiness"] == "awaiting_replacement"],
        "deferred_replacement": [p["page_ids"] for p in plans if p["deferred_replacement"]],
        "closed_empty": [p["page_ids"] for p in plans if p["readiness"] == "closed_empty"],
        "needs_review": review,
        "cleared": cleared,
    }


def _allowed_seq_set(allowed_seqs):
    if allowed_seqs is None:
        return None
    out = set()
    for x in allowed_seqs:
        try:
            out.add(int(x))
        except (TypeError, ValueError):
            continue
    return out


def _fact_key(fact):
    return (str(fact.get("kind") or ""), normalize_text(fact.get("text")),
            tuple(sorted(str(x) for x in (fact.get("subjects") or []))),
            normalize_text(fact.get("conditions")))


def _merge_key(fact):
    """同一次发生的重述还必须同 status；同拍内 resolved/open 是两条不同发生。"""
    return (_fact_key(fact), str(fact.get("status") or "open"))


def carry_remaining_facts(pages, refs, seq_range, allowed_seqs=None):
    """remaining fact ref → 可带回的旧 fact；只认 source_seqs 全在本段/允许集内的。

    → {"facts": [{"ref", "fact"}], "skipped": [{"ref", "reason"}]}
    不修改原页；由 merge_repair_facts 决定去重和 supersedes 重映射。
    """
    lo, hi = int(seq_range[0]), int(seq_range[1])
    allowed = _allowed_seq_set(allowed_seqs)
    rows = {r["ref"]: r for r in iter_facts(pages or [])}
    facts, skipped = [], []
    for ref in list(dict.fromkeys(refs or [])):
        row = rows.get(ref)
        if row is None:
            skipped.append({"ref": ref, "reason": "missing_ref"})
            continue
        fact = dict(row["fact"])
        seqs = []
        bad = False
        for x in fact.get("source_seqs") or []:
            try:
                n = int(x)
            except (TypeError, ValueError):
                bad = True
                break
            seqs.append(n)
        if bad:
            skipped.append({"ref": ref, "reason": "bad_source"})
            continue
        if not seqs:
            skipped.append({"ref": ref, "reason": "no_source"})
            continue
        if any(n < lo or n > hi or (allowed is not None and n not in allowed) for n in seqs):
            skipped.append({"ref": ref, "reason": "source_not_in_segment"})
            continue
        fact["source_seqs"] = sorted(set(seqs))
        facts.append({"ref": ref, "fact": fact})
    return {"facts": facts, "skipped": skipped}


def _source_seqs(fact):
    out = set()
    for x in (fact or {}).get("source_seqs") or []:
        try:
            out.add(int(x))
        except (TypeError, ValueError):
            continue
    return out


def _source_covers(candidate, incoming):
    """候选事实的来源是 incoming 的子集，才视为同一次发生的重述。

    共享上下文（incoming=[4,8] 而旧 resolved 只有 [4]）属于不同发生，
    不能因为交集就把旧 resolved 的状态盖到后来新 open 上。
    """
    cand, incoming_s = _source_seqs(candidate), _source_seqs(incoming)
    return bool(cand) and cand <= incoming_s


def merge_repair_facts(model_facts, carried, page_id, old_page_ids, present=None,
                       allowed_seqs=None, old_order=None):
    """模型 facts + remaining 旧 facts → 新页 facts，保持来源/条件/known_by，并重映射 supersedes。

    `carried` 是 carry_remaining_facts 的 facts 列表。同文（kind+规范化 text+subjects+conditions）
    保留模型版，并把旧 source_seqs / known_by 并进去；模型没写的旧 fact 才追加。
    最后按 supersedes 依赖做稳定拓扑排序：被替代的事实必须排在替代者之前，
    否则现有 memory_facts 的“只允许新→旧”时间方向会拒绝这条边，已兑现承诺会复活。
    """
    allowed = _allowed_seq_set(allowed_seqs)
    present_set = None if present is None else {str(x) for x in present}
    facts = [dict(f) for f in (model_facts or []) if isinstance(f, dict)]
    model_count = len(facts)
    by_key = {}
    for i, fact in enumerate(facts):
        by_key.setdefault(_merge_key(fact), []).append(i)
    claimed = set()
    old_page_ids = {str(x) for x in (old_page_ids or []) if x}
    old_ref_to_idx = {}
    merged = []
    carried_added = []
    skipped = []

    def seqs_of(fact):
        seqs = []
        for x in fact.get("source_seqs") or []:
            try:
                n = int(x)
            except (TypeError, ValueError):
                return None
            if allowed is not None and n not in allowed:
                return None
            seqs.append(n)
        return sorted(set(seqs)) or None

    for item in carried or []:
        ref = item.get("ref")
        fact = dict(item.get("fact") or {})
        seqs = seqs_of(fact)
        if seqs is None:
            skipped.append({"ref": ref, "reason": "source_not_in_segment"})
            continue
        fact["source_seqs"] = seqs
        key = _merge_key(fact)
        candidates = [i for i in (by_key.get(key) or [])
                      if i < model_count and i not in claimed]
        idx = next((i for i in candidates if _source_covers(facts[i], fact)), None)
        if idx is not None:
            claimed.add(idx)
            target = facts[idx]
            target["source_seqs"] = sorted(set((target.get("source_seqs") or []) + seqs))
            known = list(target.get("known_by") or [])
            for name in fact.get("known_by") or []:
                if name not in known and (present_set is None or str(name) in present_set):
                    known.append(name)
            target["known_by"] = known
            if old_order and ref in old_order:
                old_pos = list(old_order[ref])
                cur = target.get("_order")
                target["_order"] = old_pos if not cur else list(min(tuple(cur), tuple(old_pos)))
            old_sup = list(fact.get("supersedes") or [])
            if old_sup:
                merged_sup = list(target.get("supersedes") or [])
                for sup_ref in old_sup:
                    if sup_ref not in merged_sup:
                        merged_sup.append(sup_ref)
                target["supersedes"] = merged_sup
            if fact.get("status") == "resolved" and target.get("status") == "open":
                target["status"] = "resolved"
            old_ref_to_idx[ref] = idx
            merged.append(ref)
            continue
        if present_set is not None:
            fact["known_by"] = [x for x in (fact.get("known_by") or []) if str(x) in present_set]
        if old_order and ref in old_order:
            fact["_order"] = list(old_order[ref])
        facts.append(fact)
        idx = len(facts) - 1
        old_ref_to_idx[ref] = idx
        carried_added.append(ref)

    internal = [[] for _ in facts]
    external = [[] for _ in facts]
    for i, fact in enumerate(facts):
        raw = fact.get("supersedes")
        if not isinstance(raw, list):
            continue
        for item in raw:
            parsed = parse_ref(item)
            if not parsed:
                continue
            ref = fact_ref(*parsed)
            if ref in old_ref_to_idx:
                target = old_ref_to_idx[ref]
                if target != i and target not in internal[i]:
                    internal[i].append(target)
            elif parsed[0] in old_page_ids:
                continue
            elif ref not in external[i]:
                external[i].append(ref)

    deps = [set(targets) for targets in internal]
    def source_rank(i):
        seqs = []
        for x in facts[i].get("source_seqs") or []:
            try:
                seqs.append(int(x))
            except (TypeError, ValueError):
                continue
        order = facts[i].get("_order")
        tie = (tuple(order) if order else (10**9, i))
        return (min(seqs) if seqs else 10**9, max(seqs) if seqs else 10**9, tie[0], tie[1])
    remaining = set(range(len(facts)))
    indeg = {i: len(deps[i]) for i in remaining}
    order = []
    ready = [(source_rank(i), i) for i in remaining if indeg[i] == 0]
    heapq.heapify(ready)
    while ready:
        _, i = heapq.heappop(ready)
        if i not in remaining:
            continue
        order.append(i)
        remaining.discard(i)
        for j in list(remaining):
            if i in deps[j]:
                deps[j].discard(i)
                indeg[j] -= 1
                if indeg[j] == 0:
                    heapq.heappush(ready, (source_rank(j), j))
    cycles = sorted(remaining)
    if cycles:
        # 环内的同页替代关系无法用“早于”表示；整组丢掉同页边，保留外部引用并回报。
        for i in cycles:
            deps[i] = set()
        order.extend(sorted(cycles, key=source_rank))
    pos = {old: new for new, old in enumerate(order)}
    final = [facts[i] for i in order]
    for new, old in enumerate(order):
        fact = final[new]
        refs = list(external[old])
        if old not in cycles:
            for target in internal[old]:
                if target == old:
                    continue
                ref = fact_ref(page_id, pos[target] + 1)
                if ref not in refs:
                    refs.append(ref)
        self_ref = fact_ref(page_id, new + 1)
        refs = [r for k, r in enumerate(refs) if r and r != self_ref and r not in refs[:k]]
        if refs:
            fact["supersedes"] = refs
        else:
            fact.pop("supersedes", None)
        fact.pop("_order", None)
    old_to_new = {ref: fact_ref(page_id, pos[idx] + 1) for ref, idx in old_ref_to_idx.items()}
    return final, {
        "carried": [{"ref": ref, "new_ref": old_to_new[ref]} for ref in carried_added],
        "merged": [{"ref": ref, "new_ref": old_to_new[ref]} for ref in merged],
        "skipped": skipped,
        "cycles": [fact_ref(page_id, pos[i] + 1) for i in cycles],
    }
