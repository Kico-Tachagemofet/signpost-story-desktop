"""Pure explicit site journeys and the one integer-second world clock.

The Host owns actual scene preparation and one durable commit. No callbacks,
file writes, model, RNG, automatic effects or rest-resource calculations.
"""
from copy import deepcopy
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path

import dnd_hub as _hub

from .catalog import LOCATIONS, CATALOG_SHA256
from .models import PlayError
from .service import _authority, _need, _sha, _text

from .journey_policies import CURRENT_SHA256 as POLICY_SHA256,CURRENT as POLICY,LEGACY_SHA256 as LEGACY_POLICY_SHA256,get_policy as get_journey_policy,validate_duration
SCHEMA, CLOCK_SCHEMA, KEY = "stormwreck-journey/6", "world-clock/1", "stormwreck_journey"
ROUTES = {r["id"]: r for r in POLICY["routes"]}
DECLARATIONS = {d["id"]: d for d in POLICY["clock_declarations"]}
MAX_CLOCK_SECONDS = (1 << 53) - 1


@dataclass(frozen=True)
class TimeAdvance:
    """A reviewed A/C producer supplies exact elapsed time and stable sources.

    This value is deliberately not accepted by the public JSON intent parser.
    It produces time only, never awakening, healing, expiration or resources.
    """
    trigger_id: str
    seconds: int
    purpose: str
    source_event_ids: tuple[str, ...]


def _initial(game_id):
    return {"schema": SCHEMA, "game_id": game_id, "policy_sha256": POLICY_SHA256, "requests": {}, "triggers": {}}


def _intent(value):
    _need(type(value) is dict and _text(value.get("request_id")), "JOURNEY_INTENT", "需要原旅行请求身份。")
    action = value.get("action_id")
    allowed = {"request_id", "action_id", "clock_declaration_id"}
    if action == "journey.travel":
        allowed.add("route_id")
        _need(_text(value.get("route_id")), "JOURNEY_INTENT", "只选择已返回的路线。")
    elif action == "journey.wait":
        allowed.add("seconds")
        _need(type(value.get("seconds")) is int and POLICY["wait"]["minimum_seconds"] <= value["seconds"] <= POLICY["wait"]["maximum_seconds"],
              "WAIT_RANGE", "等待时长须在1秒至24小时内。")
    else:
        raise PlayError("JOURNEY_ACTION", "只支持明确旅行或等待。")
    _need(set(value) <= allowed and {"request_id", "action_id"} <= set(value), "JOURNEY_INTENT", "旅行不接收目的地、潮相、时钟或结果字段。")
    if "clock_declaration_id" in value:
        _need(_text(value["clock_declaration_id"]) and value["clock_declaration_id"] in DECLARATIONS, "CLOCK_DECLARATION", "这个开局时钟声明尚未核定。")
    return deepcopy(value)


def _advance_intent(value):
    _need(type(value) is TimeAdvance and _text(value.trigger_id, 96) and type(value.seconds) is int and 0 <= value.seconds <= 86400,
          "CLOCK_TRIGGER", "世界时间生产者缺少有界的稳定触发身份。")
    _need(value.purpose in ("combat_elapsed", "world_effect_elapsed", "rest_elapsed") and type(value.source_event_ids) is tuple
          and 0 < len(value.source_event_ids) <= 64 and len(set(value.source_event_ids)) == len(value.source_event_ids)
          and all(_text(v) for v in value.source_event_ids), "CLOCK_TRIGGER", "世界时间生产者需要真实的原结果引用。")
    return {"request_id": "clock:"+value.trigger_id, "action_id": "server.clock_advance", "trigger_id": value.trigger_id,
            "seconds": value.seconds, "purpose": value.purpose, "source_event_ids": sorted(value.source_event_ids)}


def _sources(a):
    result = {}
    events = [e for e in a.effective_events if type(e) is dict]
    for e in events:
        p = e.get("payload") or {}
        r = p.get("receipt")
        if e.get("type") != "engine.journey" or e.get("source") != "engine" or e.get("game_id") != a.game_id or p.get("schema") not in ("stormwreck-journey/1","stormwreck-journey/2","stormwreck-journey/3","stormwreck-journey/4","stormwreck-journey/5",SCHEMA):
            continue
        _need(type(r) is dict and p.get("receipt_sha256") == _sha(r) and r.get("receipt_id") == p.get("receipt_id")
              and r.get("game_id") == a.game_id and r.get("branch_id") == e.get("branch_id")
              and r.get("request_id") == e.get("request_id") and r.get("commit_scene_id") == e.get("scene_id")
              and type(e.get("seq")) is int and e["seq"] > 0,
              "JOURNEY_SOURCE_INVALID", "原旅行回执的耐久信封不完整。")
        if r.get("schema") in ("stormwreck-journey-receipt/2","stormwreck-journey-receipt/3","stormwreck-journey-receipt/4","stormwreck-journey-receipt/5","stormwreck-journey-receipt/6"):
            _need(e.get("engine_revision")==r.get("source_revision",-2)+1,"JOURNEY_SOURCE_INVALID","新版时间结果缺少原提交修订。")
            from .owned_time import validate_clock_source
            validate_clock_source(a,r,e)
            from .traversal import validate_journey_arrival
            validate_journey_arrival(r)
        else:
            _need(r.get("schema")=="stormwreck-journey-receipt/1" and r.get("owned_source") is None,
                  "JOURNEY_VERSION","这份时间生产版本尚未受支持。")
        if r.get("scene_transition") is not None:
            t = r["scene_transition"]
            def match(typ, scene, location):
                return [x for x in events if x.get("type") == typ and x.get("source") == "engine"
                        and x.get("game_id") == a.game_id and x.get("branch_id") == r["branch_id"] and x.get("request_id") == r["request_id"]
                        and (x.get("payload") or {}).get("scene_id") == scene
                        and (x.get("payload") or {}).get("location_id") == location and (x.get("payload") or {}).get("cause") == "journey"]
            left = match("scene.left", t["origin_scene_id"], t["from_location_id"])
            entered = match("scene.entered", t["destination_scene_id"], t["to_location_id"])
            _need(len(left) == len(entered) == 1 and left[0]["seq"] < entered[0]["seq"] < e["seq"]
                  and r["commit_scene_id"] == t["destination_scene_id"],
                  "JOURNEY_SCENE_SOURCE", "旅行还没有同批真实离场、进场与到达回执。")
        _need(r["receipt_id"] not in result, "JOURNEY_SOURCE_CONFLICT", "同一旅行回执重复或冲突。")
        result[r["receipt_id"]] = (r, e["seq"])
    return result


def _clock_after(before, seconds, declaration_id, receipt_id):
    if before is None:
        _need(declaration_id in DECLARATIONS, "CLOCK_DECLARATION_REQUIRED", "世界时间尚未建立；请先明确采用预览中的开局声明。")
        d = deepcopy(DECLARATIONS[declaration_id])
        before = {"schema": CLOCK_SCHEMA, "seconds": d["start_seconds"], "declaration": d, "last_receipt_id": None}
    _need(type(before) is dict and before.get("schema") == CLOCK_SCHEMA and set(before) == {"schema","seconds","declaration","last_receipt_id"}
          and type(before.get("seconds")) is int, "CLOCK_VERSION", "已有世界钟的版本无法直接使用，保留原值并先核对。")
    d = before["declaration"]
    _need(type(d) is dict and d.get("id") in DECLARATIONS and d == DECLARATIONS[d["id"]]
          and before["seconds"] >= d["start_seconds"], "CLOCK_DECLARATION", "已有世界钟声明不完整；不会重置继续中的手札。")
    _need(declaration_id is None or declaration_id == d["id"], "CLOCK_ALREADY_SET", "这局已有世界时间，不能用新的开局声明重设。")
    total = before["seconds"] + seconds
    _need(type(seconds) is int and seconds >= 0 and total <= MAX_CLOCK_SECONDS, "CLOCK_RANGE", "世界时间超出整数秒范围。")
    return {"schema": CLOCK_SCHEMA, "seconds": total, "declaration": deepcopy(d), "last_receipt_id": receipt_id}


def _load(state, a):
    _authority(state, a)
    sources = _sources(a)
    j = deepcopy(state.get(KEY)) if KEY in state else _initial(a.game_id)
    _need(type(j) is dict and set(j) == {"schema","game_id","policy_sha256","requests","triggers"} and j.get("schema") in ("stormwreck-journey/1","stormwreck-journey/2","stormwreck-journey/3","stormwreck-journey/4","stormwreck-journey/5",SCHEMA)
          and j.get("game_id") == a.game_id and j.get("policy_sha256") in (LEGACY_POLICY_SHA256,POLICY_SHA256)
          and type(j.get("requests")) is dict and type(j.get("triggers")) is dict,
          "JOURNEY_VERSION", "这份旅行记录的身份或版本不匹配，保留原件。")
    indexed = {}
    for rid, row in j["requests"].items():
        r = row.get("receipt") if type(row) is dict else None
        _need(_text(rid) and type(r) is dict and r.get("request_id") == rid and r.get("policy_sha256") in (LEGACY_POLICY_SHA256,POLICY_SHA256)
              and sources.get(r.get("receipt_id"), (None,None))[0] == r and row.get("intent_sha256") == _sha(r.get("intent")) == r.get("intent_sha256"),
              "JOURNEY_SOURCE_INVALID", "原旅行结果不在当前有效分支，先核对原提交。")
        validate_duration(r)
        indexed[r["receipt_id"]] = r
    _need(set(indexed) == set(sources), "JOURNEY_SOURCE_INVALID", "旅行状态与原事件回执不完整，不能再次走同一趟。")
    expected_clock = None
    triggers = {}
    for r in sorted(indexed.values(), key=lambda value: sources[value["receipt_id"]][1]):
        _need(r.get("clock_before") == expected_clock, "CLOCK_SOURCE_INVALID", "世界钟的原先值与旅行链不一致。")
        expected_clock = _clock_after(expected_clock, r["duration_seconds"], r["intent"].get("clock_declaration_id"), r["receipt_id"])
        _need(r.get("clock_after") == expected_clock, "CLOCK_SOURCE_INVALID", "世界钟与固定旅行结果不一致。")
        if r["intent"]["action_id"] == "server.clock_advance": triggers[r["intent"]["trigger_id"]] = r["request_id"]
        from .combat_time import accumulate_triggers
        accumulate_triggers(triggers,r)
        from .world_operation_time import accumulate_triggers as world_triggers
        world_triggers(triggers,r)
    _need(j["triggers"] == triggers, "CLOCK_TRIGGER_CONFLICT", "原时间触发回执不完整。")
    _need(state.get("world_clock") == expected_clock, "CLOCK_SOURCE_INVALID", "已有世界钟缺少一致的耐久来源；不会自动重建或重置。")
    return j, deepcopy(expected_clock)


def project_clock(clock):
    if clock is None:
        return None
    seconds, d = clock["seconds"], clock["declaration"]
    day, dayseconds = divmod(seconds, 86400)
    hour, rest = divmod(dayseconds, 3600)
    minute, second = divmod(rest, 60)
    phase_index = (seconds - d["start_seconds"]) // d["tide_phase_seconds"]
    phase = d["initial_tide"] if phase_index % 2 == 0 else ("high" if d["initial_tide"] == "low" else "low")
    next_change = d["start_seconds"] + (phase_index + 1) * d["tide_phase_seconds"]
    return {"seconds": seconds, "day": day+1, "hour": hour, "minute": minute, "second": second,
            "label": f"第{day+1}日 {hour:02d}:{minute:02d}:{second:02d}",
            "tide": {"phase": phase, "label": "低潮" if phase == "low" else "高潮", "next_change_seconds": next_change},
            "clock_declaration_id": d["id"], "origin_kind": d["kind"]}


def low_tide_interval(clock, duration_seconds):
    """Both endpoints and every instant between must remain in one low window."""
    _need(clock is not None and type(duration_seconds) is int and duration_seconds >= 0, "CLOCK_INTERVAL", "需要已确定的时钟与整段行程时长。")
    p = project_clock(clock)
    return p["tide"]["phase"] == "low" and clock["seconds"] + duration_seconds < p["tide"]["next_change_seconds"]


def _ready(state, a, *, travelling):
    definition = (((state.get('campaign') or {}).get('author_initial_source') or {}).get('definition') or {}).get('definition') or {}
    _need(definition.get('module_interactions') is not False, 'AUTHOR_SAMPLE_MODULE_DISABLED',
        '独立规则样本只采用自己的场景移动与真实接触；普通模组行程在剧情局进行。')
    from .world_gate import validate_world
    material=validate_world(state,a)
    _need({p.name for p in a.party} == set(state.get("party") or {}), "JOURNEY_PARTY", "旅行必须核对完整队伍，不能遗漏同伴。")
    runtime = ((state.get("combat_runtime") or {}).get("state") or {}).get("combat") or {}
    _need(not (state.get("combat") or {}).get("active") and (not runtime or runtime.get("phase") == "ended"), "JOURNEY_IN_COMBAT", "先完成当前战斗，不能同时旅行或普通等待。")
    for p in a.party:
        u = state["party"][p.name]
        _need(type(u.get("hp")) is int, "JOURNEY_PARTY_UNAVAILABLE", "队伍生命值需要精确核对。", actor_name=p.name)
        _need(u["hp"] > 0 and not u.get("dead") and not u.get("down"),
              "JOURNEY_PARTY_UNAVAILABLE" if travelling else "WORLD_TICK_REQUIRED",
              "队伍中有人尚不能主动旅行。" if travelling else "尚有待决伤势或死亡流程；先接真实世界时间效果，不能用等待跳过。", actor_name=p.name)
        if not travelling:
            continue
        if material is not None:
            continue
        conditions = u.get("conditions", {})
        _need(type(conditions) is dict and all(type(key) is str and key in _hub.CONDITION_EFFECTS for key in conditions),
              "JOURNEY_CONDITION_UNRESOLVED", "队伍中有尚未接入当前行动规则的状态，先核对原效果。", actor_name=p.name)
        _need(_hub.can_act(u), "JOURNEY_PARTY_UNAVAILABLE", "队伍中有人当前无法行动，不能把仍有生命值当成可旅行。", actor_name=p.name)
    if travelling and material is not None:
        from .traversal import _movement
        _movement(state,a,"walk")


def _plan(state, a, intent, clock):
    from .traversal import require_site_exit,site_entry
    action = intent["action_id"]
    route = None
    if action == "journey.travel":
        require_site_exit(state,a)
        route = ROUTES.get(intent["route_id"])
        _need(route is not None and route["from"] == a.location_id and route["to"] in LOCATIONS[a.location_id]["exits"], "JOURNEY_ROUTE", "这条路线不从当前实际地点出发。")
        _need(type(route["duration_seconds"]) is int, "ROUTE_DISTANCE_REQUIRED", "这条沿岸步行路的完整距离尚未核定；不会套用划艇距离。")
        seconds = route["duration_seconds"]
    elif action == "journey.wait":
        seconds = intent["seconds"]
    else:
        seconds = intent["seconds"]
    declaration_id = intent.get("clock_declaration_id")
    trial = _clock_after(clock, seconds, declaration_id, "preview")
    beginning = deepcopy(clock)
    if beginning is None:
        beginning = _clock_after(None, 0, declaration_id, None)
    if route and route.get("low_tide_required"):
        _need(low_tide_interval(beginning, seconds), "TIDE_WINDOW_CLOSED", "整段行程（包括到达）不能跨进高潮，请等待合适的潮窗。")
    return {"duration_seconds": seconds, "route": deepcopy(route), "clock_before": deepcopy(clock), "clock_start": project_clock(beginning),
            "clock_after": project_clock(trial), "will_initialize_clock": clock is None,
            "clock_declaration": deepcopy(trial["declaration"]) if clock is None else None,
            "arrival_location_id": route["to"] if route else a.location_id,
            "arrival_room_id": site_entry(route["to"]) if route else None,
            "world_effects_applied": [], "world_effects_status": "pending_consumer", "rest_resources_applied": False}


def status(state, a, request_id):
    _need(_text(request_id), "JOURNEY_INTENT", "原旅行请求身份无效。")
    j, _ = _load(state, a)
    row = j["requests"].get(request_id)
    return {"ok": True, "found": row is not None, "request_id": request_id, "receipt": deepcopy(row["receipt"]) if row else None}


def _propose(state, a, intent, *, arrival_scene_id=None, advance=False):
    j, clock = _load(state, a)
    digest, rid = _sha(intent), intent["request_id"]
    old = j["requests"].get(rid)
    if old:
        _need(old["intent_sha256"] == digest, "JOURNEY_REQUEST_CONFLICT", "原请求已用于另一段旅行或时间结果。")
        r = deepcopy(old["receipt"])
        return {"ok": True, "state": deepcopy(state), "drafts": [], "receipt": r, "result": deepcopy(r["result"]), "replayed": True, "scene_transition": deepcopy(r["scene_transition"])}
    _need(rid not in ((state.get("stormwreck_play") or {}).get("requests") or {}), "JOURNEY_REQUEST_CONFLICT", "这个请求身份已用于原普通玩法操作。")
    _need(len(j["requests"]) < 4096, "JOURNEY_LEDGER_FULL", "旅行原记录已达首版容量，保留原件后先核对。")
    if advance:
        _need(clock is not None, "CLOCK_DECLARATION_REQUIRED", "尚未明确建立世界时间，后台结果不能偷偷采用开局钟。")
        _need(intent["trigger_id"] not in j["triggers"], "CLOCK_TRIGGER_CONFLICT", "这个原时间触发已被记录。")
        by_id = {e.get("event_id"): e for e in a.effective_events if type(e) is dict and e.get("game_id") == a.game_id and e.get("source") == "engine"}
        _need(all(key in by_id for key in intent["source_event_ids"]), "CLOCK_TRIGGER_SOURCE", "时间生产者必须引用当前有效的真实引擎结果。")
    else:
        _ready(state, a, travelling=intent["action_id"] == "journey.travel")
        from .traversal import require_safe
        require_safe(state,a)
    plan = _plan(state, a, intent, clock)
    transition = None
    if plan["route"]:
        _need(_text(arrival_scene_id) and arrival_scene_id != a.scene_id, "JOURNEY_SCENE_REQUIRED", "宿主须准备同一次实际到达场景。")
        transition = {"from_location_id": a.location_id, "to_location_id": plan["arrival_location_id"], "origin_scene_id": a.scene_id,
                      "destination_scene_id": arrival_scene_id, "arrival_room_id": plan["arrival_room_id"], "cause": "journey"}
    else:
        _need(arrival_scene_id is None, "JOURNEY_SCENE_REQUIRED", "等待或时间结果不应新建场景。")
    work = deepcopy(state)
    receipt_id = "sjr-" + _sha([a.game_id,a.branch_id,rid,digest])[:32]
    after = _clock_after(clock, plan["duration_seconds"], intent.get("clock_declaration_id"), receipt_id)
    if transition:
        work["campaign"]["location"] = transition["to_location_id"]
        visited = work["campaign"].setdefault("visited", [])
        if transition["to_location_id"] not in visited: visited.append(transition["to_location_id"])
    work["world_clock"] = after
    result = {"kind": "journey_completed" if transition else "clock_advanced" if advance else "wait_completed", **plan,
              "clock_after": project_clock(after), "arrival_scene_id": arrival_scene_id if transition else a.scene_id}
    receipt = {"schema": "stormwreck-journey-receipt/6", "receipt_id": receipt_id, "game_id": a.game_id, "branch_id": a.branch_id,
               "request_id": rid, "intent_sha256": digest, "intent": deepcopy(intent), "policy_sha256": POLICY_SHA256,
               "catalog_sha256": CATALOG_SHA256, "source_revision": a.revision, "origin_scene_id": a.scene_id,
               "commit_scene_id": arrival_scene_id if transition else a.scene_id, "scene_transition": transition,
               "travelers": [p.actor_id for p in a.party], "duration_seconds": plan["duration_seconds"],
               "clock_before": deepcopy(clock), "clock_after": after, "result": result}
    from .traversal import journey_arrival,POLICY_SHA256 as traversal_sha
    receipt["traversal_policy_sha256"]=traversal_sha
    receipt["arrival_encounters"] = journey_arrival(receipt)
    result["pending_encounters"] = deepcopy(receipt["arrival_encounters"])
    receipt["result"] = deepcopy(result)
    j["schema"] = SCHEMA; j["policy_sha256"] = POLICY_SHA256
    j["requests"][rid] = {"intent_sha256": digest, "receipt": deepcopy(receipt)}
    if advance: j["triggers"][intent["trigger_id"]] = rid
    work[KEY] = j
    d = {"type": "engine.journey", "source": "engine", "payload_v": 1, "causation_id": None, "call_id": None,
         "payload": {"schema": SCHEMA, "receipt_id": receipt_id, "receipt_sha256": _sha(receipt), "receipt": deepcopy(receipt)}}
    return {"ok": True, "state": work, "drafts": [d], "receipt": receipt, "result": deepcopy(result), "replayed": False, "scene_transition": transition}


def propose(state, a, intent, *, arrival_scene_id=None):
    return _propose(state, a, _intent(intent), arrival_scene_id=arrival_scene_id)


def propose_advance(state, a, advance):
    return _propose(state, a, _advance_intent(advance), advance=True)


def preview(state, a, intent):
    try:
        j, clock = _load(state, a)
        chosen = _intent(intent)
        old = j["requests"].get(chosen["request_id"])
        if old:
            _need(old["intent_sha256"] == _sha(chosen), "JOURNEY_REQUEST_CONFLICT", "原请求已用于另一段旅行。")
            return {"ok": True, "executable": True, "replayed": True, "result": deepcopy(old["receipt"]["result"]), "committed": False}
        _need(chosen["request_id"] not in ((state.get("stormwreck_play") or {}).get("requests") or {}), "JOURNEY_REQUEST_CONFLICT", "这个请求身份已用于原普通玩法操作。")
        _ready(state, a, travelling=chosen["action_id"] == "journey.travel")
        from .traversal import require_safe
        require_safe(state,a)
        return {"ok": True, "executable": True, "replayed": False, "result": _plan(state,a,chosen,clock), "committed": False}
    except PlayError as exc:
        return exc.public() | {"executable": False, "committed": False}


def view(state, a):
    j, clock = _load(state, a)
    rows = []
    for route in ROUTES.values():
        if route["from"] != a.location_id: continue
        chosen = {"request_id": "preview.route", "action_id": "journey.travel", "route_id": route["id"]}
        if clock is None: chosen["clock_declaration_id"] = POLICY["clock_declarations"][0]["id"]
        p = preview(state,a,chosen)
        rows.append({"route_id": route["id"], "display_label": route["name"], "mode": route["mode"],
                     "duration_seconds": route["duration_seconds"], "kind": route["kind"], "source": deepcopy(route["source"]),
                     "formula": route["formula"], "adoption": route["adoption"], "executable": p["executable"], "block": p.get("error")})
    return {"ok": True, "schema": SCHEMA, "policy_sha256": POLICY_SHA256, "clock": project_clock(clock),
            "clock_state": "ready" if clock is not None else "uninitialized", "requires_clock_declaration": clock is None,
            "clock_declarations": deepcopy(POLICY["clock_declarations"]) if clock is None else [], "routes": rows,
            "wait": deepcopy(POLICY["wait"]), "pending": deepcopy(POLICY["pending"]), "requests_count": len(j["requests"])}
