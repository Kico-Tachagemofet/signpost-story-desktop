"""T-059 v2 contracts: actor request, director/2 delivery, director-probe/1.

Pure validation only.  The old director/1 contract and every old event reader
stay in ``director_contract.py``; nothing here rewrites their semantics.
The v2 director result keeps independent delivery axes: a reply for the
requester, notes operations, a guidance action, follow-up conditions, a
read request and an optional main-director handoff.
"""
from copy import deepcopy
import re

from .narrative_style import validate_presentation

CONTRACT = "director/2"
NARRATOR_CONTRACT = "narrator/2"
PROBE_CONTRACT = "director-probe/1"

TIMINGS = ("after_beat", "before_current")
GUIDANCE_ACTIONS = ("keep", "replace", "withdraw")
NOTE_OPS = ("add", "revise", "supersede", "fulfill", "defer", "invalidate", "resolve_unknown")
NOTE_KINDS = ("judgment", "expectation", "pace", "style", "promise", "unknown")
OUTPUT_KINDS = ("answer", "read_request")
SCOPE_KINDS = ("beat", "scene", "persistent")
INVALIDATE_KINDS = ("beat_end", "scene_exit", "prep_mismatch", "source_voided", "manual_disable")
FOLLOWUP_KINDS = ("beat_end", "scene_exit", "source_voided", "manual", "actor_report")
UNRESOLVED_OWNERS = ("director", "materials", "actor")
PROBE_DECISIONS = ("continue", "director_review", "insufficient_context")
GUIDANCE_STATUSES = ("active", "superseded", "withdrawn", "expired")
NOTE_STATUSES = ("active", "deferred", "fulfilled", "invalidated", "superseded", "resolved")

REF_SHAPE = re.compile(r"^(?:event|module_source|memory_page|prep|direction|note|sidequest|feedback|method|file|prompt_source|prompt_package):\S+$")
MAX_REF = 64
MAX_READ_REQUEST_ITEMS = 32
MAX_TEXT = 12000


class V2ContractError(ValueError):
    """A fixed v2 payload failed structural or reference validation."""


def _text(value, path, *, empty=False, limit=MAX_TEXT):
    if not isinstance(value, str) or (not empty and not value.strip()) or len(value) > limit:
        raise V2ContractError(f"{path} 需要{'可空的' if empty else '非空的'}有界字符串")
    return value


def _obj(value, keys, path):
    if not isinstance(value, dict) or set(value) != set(keys):
        missing = sorted(set(keys) - set(value if isinstance(value, dict) else {}))
        unknown = sorted(set(value if isinstance(value, dict) else {}) - set(keys))
        raise V2ContractError(f"{path} 字段不闭合；缺 {missing}，多出 {unknown}")
    return value


def _refs(value, path, allowed, *, nonempty=False):
    if not isinstance(value, list) or (nonempty and not value) or len(value) > MAX_REF:
        raise V2ContractError(f"{path} 需要来源数组")
    out = []
    for ref in value:
        if not isinstance(ref, str) or not ref.strip() or not REF_SHAPE.fullmatch(ref):
            raise V2ContractError(f"{path} 含不是实际来源的写法：{ref!r}")
        if ref not in allowed:
            raise V2ContractError(f"{path} 含本次没有提供的来源：{ref}")
        out.append(ref)
    return list(out)


def _revision(value, expected, path):
    if type(value) is not int or value != expected:
        raise V2ContractError(f"{path} 必须等于当前修订 {expected}")
    return value


# ── actor request ──
ACTOR_REQUEST_KEYS = ("timing", "issue", "change_refs", "guidance_ref", "question")


def validate_actor_request(value, allowed_refs, *, guidance_id=None):
    """The actor supplies problem semantics and actual sources; Host binds identity."""
    if value is None:
        return None
    _obj(value, ACTOR_REQUEST_KEYS, "director_request")
    if value["timing"] not in TIMINGS:
        raise V2ContractError("director_request.timing 必须是 after_beat 或 before_current")
    _text(value["issue"], "director_request.issue")
    _text(value["question"], "director_request.question")
    refs = _refs(value["change_refs"], "director_request.change_refs", set(allowed_refs or ()))
    guidance_ref = value["guidance_ref"]
    if guidance_ref is not None:
        if not isinstance(guidance_ref, str):
            raise V2ContractError("director_request.guidance_ref 必须指向本次实际提供的指导")
        if guidance_id is None or guidance_ref != guidance_id:
            raise V2ContractError("director_request.guidance_ref 与当前有效指导不一致")
    return {"timing": value["timing"], "issue": value["issue"].strip(),
            "change_refs": refs, "guidance_ref": guidance_ref,
            "question": value["question"].strip()}


# ── director/2 ──
NOTE_OP_ADD = {"op", "kind", "text", "evidence_refs", "scope"}
NOTE_OP_EXISTING = {"op", "note_id", "text", "evidence_refs", "reason", "scope"}
NOTE_OP_STATUS = {"op", "note_id", "reason"}
REPLY_KEYS = ("text", "evidence_refs", "gap")
GUIDANCE_KEYS = ("focus", "scene_arrangement", "techniques", "style", "scope", "invalidate_on", "source_refs")
SCOPE_KEYS = ("kind", "scene_id", "beat_id")
SCOPE_OPTIONAL_NULL_KEYS = {"beat": ("scene_id",), "scene": ("beat_id",),
                            "persistent": ("scene_id", "beat_id")}
FOLLOWUP_KEYS = ("kind", "text", "scope")
UNRESOLVED_KEYS = ("text", "evidence_refs", "owner")
READ_REQUEST_KEYS = ("refs", "question", "reason")
MATERIAL_OPERATIONS = frozenset(("materials_discover", "materials_search", "materials_read",
                                 "materials_links", "materials_follow"))
HANDOFF_KEYS = ("reason", "scope")
OUTPUT_KEYS = ("director_contract", "kind", "reply", "notes_ops", "guidance_action", "guidance",
               "followup_conditions", "unresolved", "handoff", "read_request",
               "expected_notes_revision", "expected_guidance_revision")


def director_output_constraints():
    """Advertise accepted values and canonical scope shapes in new task packets."""
    return {"schema": "director-output-constraints/1", "enums": {
        "director_contract": [CONTRACT], "kind": list(OUTPUT_KINDS),
        "notes_ops[].op": list(NOTE_OPS), "notes_ops[op=add].kind": list(NOTE_KINDS),
        "notes_ops[].scope.kind": list(SCOPE_KINDS),
        "guidance_action": list(GUIDANCE_ACTIONS), "guidance.scope.kind": list(SCOPE_KINDS),
        "guidance.invalidate_on[].kind": list(INVALIDATE_KINDS),
        "followup_conditions[].kind": list(FOLLOWUP_KINDS),
        "followup_conditions[].scope.kind": list(SCOPE_KINDS),
        "unresolved[].owner": list(UNRESOLVED_OWNERS),
        "read_request.operations[].operation": sorted(MATERIAL_OPERATIONS)},
        "guidance_fields": {"techniques": {
            "type": "array", "max_items": 16,
            "items": {"type": "string", "non_blank": True, "max_length": 2000},
            "single_string_compatibility": "wrap_as_one_item", "strip_items": True},
            "source_refs": {"type": "array", "min_items": 1, "must_be_in_allowed_sources": True},
            "empty_string_when_unused": ["scene_arrangement", "style"],
            "invalidate_on": {"type": "array", "min_items": 0,
                "items": {"type": "object", "required_keys": ["kind"], "additional_keys": False,
                    "properties": {"kind": {"type": "string", "enum": list(INVALIDATE_KINDS)}}}}},
        "reply_fields": {
            "evidence_refs": {"type": "array", "min_items": 1, "must_be_in_allowed_sources": True},
            "gap_when_empty": ""},
        "read_request_fields": {
            "max_refs": MAX_READ_REQUEST_ITEMS,
            "max_operations": MAX_READ_REQUEST_ITEMS,
            "require_non_empty_refs_or_operations": True,
            "avoid_duplicate_refs_and_read_operations": True,
            "when_kind_is_read_request": {
                "reply": None, "notes_ops": [], "guidance_action": "keep", "guidance": None,
                "followup_conditions": [], "unresolved": [], "handoff": None}},
        "scope_shapes": {
            "applies_to": ["notes_ops[op=add|revise].scope", "followup_conditions[].scope", "guidance.scope"],
            "nullable_paths": ["notes_ops[op=add|revise].scope", "followup_conditions[].scope"],
            "canonical_keys": list(SCOPE_KEYS), "additional_keys": False,
            "identity_types": ["string", "null"],
            "by_kind": {kind: {
                "required_keys": [key for key in SCOPE_KEYS if key not in SCOPE_OPTIONAL_NULL_KEYS[kind]],
                "nullable_keys": ["scene_id", "beat_id"],
                "omitted_to_null": list(SCOPE_OPTIONAL_NULL_KEYS[kind]),
                "null_only_keys": list(SCOPE_OPTIONAL_NULL_KEYS[kind]) if kind == "persistent" else []}
                for kind in SCOPE_KINDS},
            "guidance_context": {
                "scene_id_when_scene": "must_equal_task.scene_id",
                "beat_id_when_scene": "null_or_task.beat_id_normalized_to_null",
                "beat_id_when_beat": "null_or_task.beat_id",
                "explicit_null_beat_with_presentation": "bind_task.beat_id"}}}


def _scope(value, path):
    if not isinstance(value, dict):
        _obj(value, SCOPE_KEYS, path)
    kind = value.get("kind")
    if kind not in SCOPE_KINDS:
        raise V2ContractError(f"{path}.kind 不受支持")
    result = deepcopy(value)
    for key in SCOPE_OPTIONAL_NULL_KEYS[kind]:
        result.setdefault(key, None)
    _obj(result, SCOPE_KEYS, path)
    for key in ("scene_id", "beat_id"):
        if result[key] is not None and not isinstance(result[key], str):
            raise V2ContractError(f"{path}.{key} 需要可空字符串")
    if kind == "persistent" and (result["scene_id"] is not None or result["beat_id"] is not None):
        raise V2ContractError(f"{path} persistent 范围需要空场景和拍身份")
    return {key: result[key] for key in SCOPE_KEYS}


def _guidance(value, path, allowed, scene_id, beat_id, style_catalog=None):
    extended = isinstance(value, dict) and "presentation" in value
    _obj(value, (*GUIDANCE_KEYS, "presentation") if extended else GUIDANCE_KEYS, path)
    presentation = None
    if extended:
        try:
            presentation = validate_presentation(value["presentation"], style_catalog)
        except ValueError as exc:
            raise V2ContractError(f"{path}.presentation: {exc}") from exc
    _text(value["focus"], path + ".focus")
    scene_arrangement = "" if value["scene_arrangement"] is None else value["scene_arrangement"]
    _text(scene_arrangement, path + ".scene_arrangement", empty=True)
    techniques = value["techniques"]
    if isinstance(techniques, str):
        techniques = [techniques]
    if not isinstance(techniques, list) or len(techniques) > 16:
        raise V2ContractError(path + ".techniques 需要数组")
    for index, row in enumerate(techniques):
        _text(row, f"{path}.techniques[{index}]", empty=False, limit=2000)
    style = "" if value["style"] is None else value["style"]
    _text(style, path + ".style", empty=True, limit=2000)
    scope = _scope(value["scope"], path + ".scope")
    if scope["kind"] == "scene" and scope["beat_id"] is not None and scope["beat_id"] == beat_id:
        scope["beat_id"] = None
    if extended and scope["kind"] == "beat" and scope["beat_id"] is None:
        scope["beat_id"] = beat_id
    if scope["kind"] == "beat" and scope["beat_id"] not in (None, beat_id):
        raise V2ContractError(path + ".scope 只能指向本拍")
    if scope["kind"] == "scene" and (not scene_id or scope["scene_id"] != scene_id):
        raise V2ContractError(path + ".scope 只能指向当前场景")
    if scope["kind"] == "persistent" and (scope["scene_id"] is not None or scope["beat_id"] is not None):
        raise V2ContractError(path + ".scope 不得伪造场景或拍身份")
    if scope["kind"] == "scene" and scope["beat_id"] is not None:
        raise V2ContractError(path + ".scope 场景指导不得钉死单一拍")
    if not isinstance(value["invalidate_on"], list):
        raise V2ContractError(path + ".invalidate_on 需要数组")
    for index, row in enumerate(value["invalidate_on"]):
        _obj(row, ("kind",), f"{path}.invalidate_on[{index}]")
        if row["kind"] not in INVALIDATE_KINDS:
            raise V2ContractError(path + ".invalidate_on 含宿主无法执行的检查条件")
    _refs(value["source_refs"], path + ".source_refs", allowed, nonempty=True)
    result = {"focus": value["focus"].strip(),
            "scene_arrangement": scene_arrangement.strip(),
            "techniques": [row.strip() for row in techniques],
            "style": style.strip(), "scope": scope,
            "invalidate_on": deepcopy(value["invalidate_on"]),
            "source_refs": list(value["source_refs"])}
    if extended:
        result["presentation"] = presentation
    return result


def _notes_ops(value, allowed, existing_ids):
    if not isinstance(value, list) or len(value) > 32:
        raise V2ContractError("notes_ops 需要数组")
    out = []
    for index, row in enumerate(value):
        path = f"notes_ops[{index}]"
        if not isinstance(row, dict) or row.get("op") not in NOTE_OPS:
            raise V2ContractError(path + ".op 不受支持")
        op = row["op"]
        if op == "add":
            _obj(row, NOTE_OP_ADD, path)
            if row["kind"] not in NOTE_KINDS:
                raise V2ContractError(path + ".kind 不受支持")
            _text(row["text"], path + ".text")
            refs = _refs(row["evidence_refs"], path + ".evidence_refs", allowed)
            scope = _scope(row["scope"], path + ".scope") if row["scope"] is not None else None
            out.append({"op": "add", "kind": row["kind"], "text": row["text"].strip(),
                        "evidence_refs": refs, "scope": scope})
        elif op == "revise":
            _obj(row, NOTE_OP_EXISTING, path)
            if row["note_id"] not in existing_ids:
                raise V2ContractError(path + ".note_id 不是当前有效笔记")
            _text(row["text"], path + ".text")
            _text(row["reason"], path + ".reason", limit=2000)
            refs = _refs(row["evidence_refs"], path + ".evidence_refs", allowed)
            scope = _scope(row["scope"], path + ".scope") if row["scope"] is not None else None
            out.append({"op": "revise", "note_id": row["note_id"], "text": row["text"].strip(),
                        "evidence_refs": refs, "reason": row["reason"].strip(), "scope": scope})
        else:
            _obj(row, NOTE_OP_STATUS, path)
            if row["note_id"] not in existing_ids:
                raise V2ContractError(path + ".note_id 不是当前有效笔记")
            _text(row["reason"], path + ".reason", limit=2000)
            out.append({"op": op, "note_id": row["note_id"], "reason": row["reason"].strip()})
    return out


def _add_ref(target, value):
    if isinstance(value, str) and REF_SHAPE.fullmatch(value):
        target.add(value)


def _packet_allowed_refs(packet):
    """Collect verified refs reachable from the packet and read_results."""
    content_allowed = set()
    catalog_allowed = set()
    baseline = packet.get("baseline") if isinstance(packet.get("baseline"), dict) else {}
    for ref in baseline.get("source_refs") or []:
        _add_ref(content_allowed, ref)
    materials = packet.get("materials") if isinstance(packet.get("materials"), dict) else {}
    prep_id = baseline.get("prep_id")
    if prep_id or materials.get("relevant_prep"):
        _add_ref(content_allowed, "prep:current")
        if isinstance(prep_id, str) and prep_id:
            _add_ref(content_allowed, f"prep:{prep_id}")
    methods = packet.get("methods") if isinstance(packet.get("methods"), dict) else {}
    for row in list(methods.get("basic") or []) + list(methods.get("technical_seams") or []):
        if isinstance(row, dict):
            _add_ref(content_allowed, row.get("ref"))
    for row in methods.get("index") or []:
        if isinstance(row, dict):
            _add_ref(catalog_allowed, row.get("ref"))
    style_presets = packet.get("style_presets") if isinstance(packet.get("style_presets"), dict) else {}
    for row in style_presets.get("entries") or []:
        if not isinstance(row, dict):
            continue
        _add_ref(content_allowed, row.get("ref"))
        for sub in row.get("source_refs") or []:
            if isinstance(sub, dict):
                _add_ref(content_allowed, sub.get("ref"))
    for row in materials.get("notes") or []:
        if not isinstance(row, dict):
            continue
        if row.get("note_id"):
            _add_ref(content_allowed, f"note:{row['note_id']}")
        for ref in row.get("evidence_refs") or []:
            _add_ref(content_allowed, ref)
    cg = materials.get("current_guidance")
    if isinstance(cg, dict) and cg.get("guidance_id"):
        _add_ref(content_allowed, f"direction:{cg['guidance_id']}")
    for row in (list(materials.get("recent_events") or [])
                + list(materials.get("recent_player_inputs") or [])
                + list(materials.get("settled_action_results") or [])):
        if not isinstance(row, dict):
            continue
        if row.get("event_ref"):
            _add_ref(content_allowed, row.get("event_ref"))
        elif row.get("event_id"):
            _add_ref(content_allowed, f"event:{row['event_id']}")
    pm = materials.get("previous_menu")
    if isinstance(pm, dict) and pm.get("source_event_id"):
        _add_ref(content_allowed, f"event:{pm['source_event_id']}")
    for row in materials.get("feedback") or []:
        if isinstance(row, dict) and row.get("feedback_id"):
            _add_ref(content_allowed, f"feedback:{row['feedback_id']}")
    for row in packet.get("read_results") or []:
        if not isinstance(row, dict):
            continue
        for result in (row.get("coverage") or {}).get("results") or []:
            if not isinstance(result, dict) or result.get("status") not in ("read", "ok"):
                continue
            _add_ref(content_allowed, result.get("ref"))
            _add_ref(content_allowed, result.get("requested_ref"))
            via = result.get("via")
            if isinstance(via, dict):
                _add_ref(content_allowed, via.get("ref"))
                _add_ref(content_allowed, via.get("target_ref"))
            for hit in result.get("matches") or []:
                if isinstance(hit, dict):
                    _add_ref(content_allowed, hit.get("ref"))
            if result.get("operation") == "materials_search" or "matches" in result:
                args = result.get("arguments")
                arg_ref = args.get("ref") if isinstance(args, dict) else None
                unread = {
                    u.get("ref")
                    for u in ((result.get("coverage") or {}).get("unread_sources") or [])
                    if isinstance(u, dict)
                }
                if isinstance(arg_ref, str) and arg_ref not in unread:
                    _add_ref(content_allowed, arg_ref)
            for src in result.get("sources") or []:
                if isinstance(src, dict):
                    _add_ref(catalog_allowed, src.get("ref"))
            for link in result.get("links") or []:
                if isinstance(link, dict) and link.get("status") == "available":
                    _add_ref(catalog_allowed, link.get("target_ref"))
    return content_allowed, content_allowed | catalog_allowed


def validate_director_output(value, packet, style_catalog=None):
    """Validate against the exact frozen packet; never invent identities."""
    if not isinstance(packet, dict) or packet.get("director_contract") != CONTRACT:
        raise V2ContractError("缺 director/2 输入基线")
    baseline = packet["baseline"]
    content_allowed, evidence_allowed = _packet_allowed_refs(packet)
    _obj(value, OUTPUT_KEYS, "output")
    if value["director_contract"] != CONTRACT:
        raise V2ContractError("output.director_contract 必须是 director/2")
    if value["kind"] not in OUTPUT_KINDS:
        raise V2ContractError("output.kind 必须是 answer 或 read_request")
    _revision(value["expected_notes_revision"], baseline["notes_revision"], "output.expected_notes_revision")
    _revision(value["expected_guidance_revision"], baseline["guidance_revision"], "output.expected_guidance_revision")
    task = packet["task"]
    scene_id, beat_id = task.get("scene_id"), task.get("beat_id")
    if value["guidance_action"] not in GUIDANCE_ACTIONS:
        raise V2ContractError("output.guidance_action 必须是 keep / replace / withdraw")
    notes_ops = _notes_ops(value["notes_ops"], evidence_allowed, set(packet.get("effective_note_ids") or []))
    if not isinstance(value["followup_conditions"], list) or len(value["followup_conditions"]) > 16:
        raise V2ContractError("output.followup_conditions 需要数组")
    followups = []
    for index, row in enumerate(value["followup_conditions"]):
        _obj(row, FOLLOWUP_KEYS, f"followup_conditions[{index}]")
        if row["kind"] not in FOLLOWUP_KINDS:
            raise V2ContractError(f"followup_conditions[{index}].kind 不受支持")
        _text(row["text"], f"followup_conditions[{index}].text", limit=2000)
        scope = _scope(row["scope"], f"followup_conditions[{index}].scope") if row["scope"] is not None else None
        followups.append({"kind": row["kind"], "text": row["text"].strip(), "scope": scope})
    if not isinstance(value["unresolved"], list) or len(value["unresolved"]) > 32:
        raise V2ContractError("output.unresolved 需要数组")
    unresolved = []
    for index, row in enumerate(value["unresolved"]):
        _obj(row, UNRESOLVED_KEYS, f"unresolved[{index}]")
        _text(row["text"], f"unresolved[{index}].text", limit=2000)
        if row["owner"] not in UNRESOLVED_OWNERS:
            raise V2ContractError(f"unresolved[{index}].owner 不受支持")
        refs = _refs(row["evidence_refs"], f"unresolved[{index}].evidence_refs", evidence_allowed)
        unresolved.append({"text": row["text"].strip(), "evidence_refs": refs, "owner": row["owner"]})
    handoff = value["handoff"]
    if handoff is not None:
        _obj(handoff, HANDOFF_KEYS, "output.handoff")
        _text(handoff["reason"], "output.handoff.reason", limit=4000)
        _text(handoff["scope"], "output.handoff.scope", limit=4000)
        handoff = {"reason": handoff["reason"].strip(), "scope": handoff["scope"].strip()}
    read_request = value["read_request"]
    if value["kind"] == "read_request":
        if value["reply"] is not None or notes_ops or value["guidance_action"] != "keep" \
                or value["guidance"] is not None or followups or unresolved or handoff is not None:
            raise V2ContractError("read_request 不得提前应用笔记、指导或转交")
        if (not isinstance(read_request, dict)
                or set(read_request) - {"refs", "operations", "question", "reason"}
                or not {"question", "reason"}.issubset(read_request)):
            raise V2ContractError("output.read_request 需要 question/reason 及 refs 或 operations")
        refs = read_request.get("refs")
        refs = [] if refs is None else refs
        if not isinstance(refs, list) or len(refs) > MAX_READ_REQUEST_ITEMS:
            raise V2ContractError(f"output.read_request.refs 需要至多{MAX_READ_REQUEST_ITEMS}个来源")
        for ref in refs:
            if not isinstance(ref, str) or not REF_SHAPE.fullmatch(ref):
                raise V2ContractError(f"output.read_request.refs 含无法读取的来源：{ref!r}")
        operations = read_request.get("operations")
        operations = [] if operations is None else operations
        if not isinstance(operations, list) or len(operations) > MAX_READ_REQUEST_ITEMS:
            raise V2ContractError(f"output.read_request.operations 需要至多{MAX_READ_REQUEST_ITEMS}个只读操作")
        for index, operation in enumerate(operations):
            _obj(operation, ("operation", "arguments"), f"output.read_request.operations[{index}]")
            if (not isinstance(operation["operation"], str) or operation["operation"] not in MATERIAL_OPERATIONS
                    or not isinstance(operation["arguments"], dict)):
                raise V2ContractError("资料读取只能使用本任务提供的五个只读操作与参数对象")
        if not refs and not operations:
            raise V2ContractError("output.read_request 至少提供一个来源或只读操作")
        _text(read_request["question"], "output.read_request.question", limit=4000)
        _text(read_request["reason"], "output.read_request.reason", limit=4000)
        read_request = {"refs": list(refs), "question": read_request["question"].strip(),
                        "reason": read_request["reason"].strip()}
        if operations:
            read_request["operations"] = deepcopy(operations)
        reply = None
        guidance = None
    else:
        if read_request is not None:
            raise V2ContractError("answer 不得同时返回 read_request")
        _obj(value["reply"], REPLY_KEYS, "output.reply")
        _text(value["reply"]["text"], "output.reply.text")
        refs = _refs(value["reply"]["evidence_refs"], "output.reply.evidence_refs", evidence_allowed, nonempty=True)
        gap = "" if value["reply"]["gap"] is None else value["reply"]["gap"]
        _text(gap, "output.reply.gap", empty=True, limit=4000)
        reply = {"text": value["reply"]["text"].strip(), "evidence_refs": refs,
                 "gap": gap.strip()}
        if handoff is not None:
            if notes_ops or value["guidance_action"] != "keep" or value["guidance"] is not None:
                raise V2ContractError("转交主导演前不得先应用笔记或新指导")
        if value["guidance_action"] == "replace":
            guidance = _guidance(value["guidance"], "output.guidance", content_allowed, scene_id, beat_id, style_catalog)
        elif value["guidance"] is not None:
            raise V2ContractError("keep / withdraw 不得附带新指导")
        else:
            guidance = None
    return {"director_contract": CONTRACT, "kind": value["kind"], "reply": reply,
            "notes_ops": notes_ops, "guidance_action": value["guidance_action"],
            "guidance": guidance, "followup_conditions": followups,
            "unresolved": unresolved, "handoff": handoff, "read_request": read_request,
            "expected_notes_revision": baseline["notes_revision"],
            "expected_guidance_revision": baseline["guidance_revision"]}


def parse_director_output(raw_text, packet, style_catalog=None):
    import json
    text = (raw_text or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.IGNORECASE)
    try:
        value = json.loads(text)
    except (TypeError, ValueError) as exc:
        value = None
        candidates = []
        fenced = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, flags=re.DOTALL | re.IGNORECASE)
        if fenced:
            candidates.append(fenced.group(1))
        start, end = text.find("{"), text.rfind("}")
        if start != -1 and end > start:
            candidates.append(text[start:end + 1])
        for candidate in candidates:
            try:
                value = json.loads(candidate)
                break
            except (TypeError, ValueError):
                continue
        if value is None:
            raise V2ContractError(f"导演交付不是 JSON 对象：{exc}") from exc
    return validate_director_output(value, packet, style_catalog)


# ── probe ──
PROBE_KEYS = ("decision", "issue", "evidence", "director_question")


def _normalize_probe_evidence_item(row, source_table):
    if isinstance(row, dict):
        return row
    if not isinstance(row, str) or not isinstance(source_table, dict) or not source_table:
        return row
    preferred = [sid for sid in source_table if sid in row]
    ordered_sids = preferred + [sid for sid in source_table if sid not in preferred]
    candidates = []
    for pattern in (r"「([^」]{4,})」", r"“([^”]{4,})”", r'"([^"]{4,})"'):
        candidates.extend(m.group(1) for m in re.finditer(pattern, row))
    if not candidates and len(row.strip()) >= 4:
        candidates.append(row.strip())
    for quote in candidates:
        for sid in ordered_sids:
            text = source_table.get(sid)
            if isinstance(text, str) and quote in text:
                return {"source_id": sid, "quote": quote}
    return row


def validate_probe_output(value, source_table):
    _obj(value, PROBE_KEYS, "probe")
    if value["decision"] not in PROBE_DECISIONS:
        raise V2ContractError("probe.decision 不是 continue / director_review / insufficient_context")
    _text(value["issue"], "probe.issue")
    raw_evidence = value["evidence"]
    if isinstance(raw_evidence, str):
        raw_evidence = [raw_evidence]
    if not isinstance(raw_evidence, list) or len(raw_evidence) > 32:
        raise V2ContractError("probe.evidence 需要数组")
    evidence = []
    for index, raw_row in enumerate(raw_evidence):
        row = _normalize_probe_evidence_item(raw_row, source_table)
        _obj(row, ("source_id", "quote"), f"probe.evidence[{index}]")
        source_id = row["source_id"]
        if source_id not in source_table:
            raise V2ContractError(f"probe.evidence[{index}].source_id 不是本次实际提供的来源")
        quote = row["quote"]
        _text(quote, f"probe.evidence[{index}].quote", limit=4000)
        if quote not in source_table[source_id]:
            raise V2ContractError(f"probe.evidence[{index}].quote 不是该来源中的连续原文")
        evidence.append({"source_id": source_id, "quote": quote})
    _text(value["director_question"], "probe.director_question", empty=value["decision"] == "continue",
          limit=4000)
    if value["decision"] != "continue" and not value["director_question"].strip():
        raise V2ContractError("probe.director_question 在需要裁量或回查时不能为空")
    if value["decision"] == "continue" and value["director_question"].strip():
        raise V2ContractError("probe.decision=continue 时 director_question 应为空")
    return {"decision": value["decision"], "issue": value["issue"].strip(), "evidence": evidence,
            "director_question": value["director_question"].strip()}


def parse_probe_output(raw_text, source_table):
    import json
    text = (raw_text or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.IGNORECASE)
    try:
        value = json.loads(text)
    except (TypeError, ValueError) as exc:
        value = None
        candidates = []
        fenced = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, flags=re.DOTALL | re.IGNORECASE)
        if fenced:
            candidates.append(fenced.group(1))
        start, end = text.find("{"), text.rfind("}")
        if start != -1 and end > start:
            candidates.append(text[start:end + 1])
        for candidate in candidates:
            try:
                value = json.loads(candidate)
                break
            except (TypeError, ValueError):
                continue
        if value is None:
            raise V2ContractError(f"探针交付不是 JSON 对象：{exc}") from exc
    return validate_probe_output(value, source_table)


# ── notes projection ──
def empty_notes():
    return {"schema": "director-notes/2", "notes_revision": 0, "entries": [], "history": []}


def apply_notes_ops(notes, ops, task_id):
    """Apply one validated batch atomically; stable ids and old versions stay."""
    current = deepcopy(notes) if isinstance(notes, dict) else empty_notes()
    entries = current.setdefault("entries", [])
    by_id = {row.get("note_id"): row for row in entries}
    applied = []
    counter = int(current.get("counter") or 0)
    for op in ops:
        if op["op"] == "add":
            counter += 1
            note_id = f"{task_id}-n{counter}"
            row = {"note_id": note_id, "kind": op["kind"], "text": op["text"],
                   "status": "active", "scope": op.get("scope"),
                   "evidence_refs": list(op["evidence_refs"]),
                   "revision": 1, "created_task_id": task_id, "updated_task_id": task_id,
                   "history": []}
            entries.append(row); by_id[note_id] = row
            applied.append({"op": "add", "note_id": note_id})
        else:
            row = by_id.get(op["note_id"])
            if row is None:
                raise V2ContractError("笔记操作指向已不在当前有效集合中的条目")
            before = {k: deepcopy(row.get(k)) for k in ("text", "status", "evidence_refs", "scope", "revision")}
            if op["op"] == "revise":
                row["history"] = (row.get("history") or []) + [before]
                row["text"] = op["text"]
                row["evidence_refs"] = list(op["evidence_refs"])
                row["scope"] = op.get("scope")
                row["revision"] = int(row.get("revision") or 1) + 1
                row["status"] = "active"
                row["updated_task_id"] = task_id
                applied.append({"op": "revise", "note_id": row["note_id"], "revision": row["revision"]})
            else:
                row["history"] = (row.get("history") or []) + [before]
                row["status"] = {"supersede": "superseded", "fulfill": "fulfilled", "defer": "deferred",
                                 "invalidate": "invalidated", "resolve_unknown": "resolved"}[op["op"]]
                row["revision"] = int(row.get("revision") or 1) + 1
                row["updated_task_id"] = task_id
                applied.append({"op": op["op"], "note_id": row["note_id"], "status": row["status"]})
        current["history"] = (current.get("history") or []) + [{"task_id": task_id, "op": op}]
    if ops:
        current["notes_revision"] = int(current.get("notes_revision") or 0) + 1
    current["counter"] = counter
    return current, applied


def effective_notes(notes):
    rows = [deepcopy(row) for row in (notes or {}).get("entries") or []
            if row.get("status") in ("active", "deferred", "resolved")]
    return rows


def actor_guidance(guidance):
    """Only the actor-facing surface; basis/debug stays with the Host."""
    if not isinstance(guidance, dict):
        return None
    result = {"guidance_id": guidance["guidance_id"], "guidance_revision": guidance["guidance_revision"],
            "focus": guidance["focus"], "scene_arrangement": guidance.get("scene_arrangement") or "",
            "techniques": list(guidance.get("techniques") or []),
            "style": guidance.get("style") or "",
            "scope": deepcopy(guidance.get("scope") or {}),
            "followup_conditions": [deepcopy(row) for row in guidance.get("followup_conditions") or []]}
    if "presentation" in guidance:
        result["presentation"] = deepcopy(guidance["presentation"])
    if "style_selection" in guidance:
        result["style_selection"] = deepcopy(guidance["style_selection"])
    for key in ("package_ids", "prompt_config_basis"):
        if key in guidance:
            result[key] = deepcopy(guidance[key])
    return result


ACTOR_REQUEST_METHOD = (
    "## 演员向上游请求\n"
    "你在完成本拍时，如果发现原指导失效、场面重心需要上游判断、持续期待需要改变，或当前拍确实无法合理承接，"
    "可以附带 director_request。timing=after_beat：先完成并提交本拍正文，再保存请求，导演在下一玩家输入到来后判断；"
    "timing=before_current：本拍不写正文、选项或世界提案，只提交请求，等导演答复后继续同一拍。"
    "请求只写问题、实际来源和需要判断什么；把普通表达选择留在自己手里，没有问题就不要请求。"
    "同一问题已有答复且没有新增依据时复用答复，不要重复请求。"
)
