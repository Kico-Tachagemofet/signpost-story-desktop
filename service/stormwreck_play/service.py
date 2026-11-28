"""Explicit fixed-object operations. No file I/O, randomness, model or callbacks."""
from copy import deepcopy
import hashlib
import json

from .catalog import CATALOG_SHA256, DATA, LOCATIONS, ROOMS, OBJECTS, QUESTS, ENTITLEMENTS, ROUTES
from .models import Actor, Authority, PlayError, NpcPresence, BattleBinding
from . import consequences as fixed

SCHEMA = "stormwreck-play/6"
KEY = "stormwreck_play"
_PARAMS = {
    "room.enter": set(), "object.inspect": set(), "object.open": set(), "object.take": set(),
    "object.read": set(), "object.bury": {"instance_id"}, "object.insert": {"instance_id"},
    "object.remove": set(), "object.rotate": {"direction"}, "quest.accept": set(),
    "quest.track": set(), "supplies.claim": set(), "reward.claim": set(),
    "mechanical.apply": {"event_id"},
    "object.strike": set(), "world.consume": {"event_id"}, "battle.consume": {"event_id"},
    "encounter.link": {"event_id"}, "npc.turn_in": {"quest_id"}, "npc.claim": set(),
    "npc.exchange": set(), "npc.release": set(), "npc.escort": set(),
    "object.unbar":set(),
    "device.lift":set(), "object.clear":{"mode"}, "object.assist_clear":set(), "npc.retrieve_key":{"instance_id"},
    "world.check.apply":{"owner_request_id"},
    "world.rest.apply":{"owner_request_id"},
    "world.contact.apply":{"owner_request_id"},
}
_DIRECTIONS = {"north", "northeast", "east", "southeast", "south", "southwest", "west", "northwest"}
_PROVEN_FACTS = {"seagrow_vented", "sinensa_awake", "harpy_resolved", "shipwreck_curse_broken", "aidron_freed", "aidron_returned"}


def _need(value, code, detail, **data):
    if not value:
        raise PlayError(code, detail, **data)


def _sha(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf8")).hexdigest()


def _text(value, maximum=128):
    return type(value) is str and 0 < len(value) <= maximum and value.strip() == value and not any(ord(x) < 32 for x in value)


def initial(game_id):
    _need(_text(game_id), "PLAY_SCOPE", "缺少合法的手札身份。")
    return {"schema": SCHEMA, "game_id": game_id, "catalog_sha256": CATALOG_SHA256,
            "position": None, "visited_rooms": [], "observed": {}, "facts": {}, "quests": {},
            "tracked_quest": None, "instances": {}, "claims": {}, "requests": {}, "statues": {}, "installed": {}}


def _authority(state, a):
    _need(type(a) is Authority and all(_text(v) for v in (a.game_id, a.branch_id, a.scene_id, a.actor_id, a.actor_name)),
          "PLAY_AUTHORITY", "这次操作缺少宿主当前场景与人物身份。")
    _need(type(a.revision) is int and a.revision >= 0 and type(state) is dict, "PLAY_AUTHORITY", "宿主修订身份无效。")
    _need((state.get("meta") or {}).get("host_revision") == a.revision, "PLAY_REVISION", "手札已变化，请重新查看。")
    camp = state.get("campaign") or {}
    _need(camp.get("module_id") == "stormwreck" and camp.get("location") == a.location_id and a.location_id in LOCATIONS,
          "PLAY_LOCATION", "这次操作不属于当前风暴礁岛地点。")
    _need(type(a.party) is tuple and 0 < len(a.party) <= 16 and all(type(p) is Actor and _text(p.actor_id) and _text(p.name)
          and type(p.level) is int and p.level > 0 for p in a.party), "PLAY_PARTY", "当前队伍身份不完整。")
    _need(len({p.actor_id for p in a.party}) == len(a.party) and len({p.name for p in a.party}) == len(a.party)
          and any(p.actor_id == a.actor_id and p.name == a.actor_name for p in a.party), "PLAY_PARTY", "当前操作人物不在队伍中。")
    for p in a.party:
        unit = (state.get("party") or {}).get(p.name)
        _need(type(unit) is dict and unit.get("entity_id") == p.actor_id, "PLAY_PARTY", "人物身份与当前引擎队伍不一致。")
    _need(type(a.effective_events) is tuple, "PLAY_AUTHORITY", "来源必须来自宿主有效事件视图。")
    _need(type(a.npc_presences) is tuple and len(a.npc_presences)<=32 and all(type(p) is NpcPresence for p in a.npc_presences)
          and type(a.party_capabilities) is tuple and len(a.party_capabilities)<=16 and all(type(p) is dict for p in a.party_capabilities)
          and type(a.battle_bindings) is tuple and len(a.battle_bindings)<=32 and all(type(p) is BattleBinding for p in a.battle_bindings)
          and type(a.traversal_capabilities) is tuple and len(a.traversal_capabilities)<=16 and all(type(p) is dict for p in a.traversal_capabilities)
          and type(a.world_parties) is tuple and len(a.world_parties)<=1 and all(type(p) is dict for p in a.world_parties),
          "PLAY_AUTHORITY", "固定后果需要宿主构造的具名在场与真实能力/战斗材料。")


def _event_receipts(a):
    out = {}
    for e in a.effective_events:
        if type(e) is dict and e.get("game_id") == a.game_id and e.get("source") == "engine" and e.get("type") == "engine.play":
            p = e.get("payload") or {}
            r = p.get("receipt")
            if (p.get("schema") in ("stormwreck-play/1","stormwreck-play/2","stormwreck-play/3","stormwreck-play/4","stormwreck-play/5",SCHEMA) and type(r) is dict and r.get("receipt_id") and p.get("receipt_sha256") == _sha(r)
                    and e.get("request_id") == r.get("request_id") and e.get("branch_id") == r.get("branch_id")
                    and e.get("scene_id") == r.get("scene_id") and r.get("catalog_sha256") == CATALOG_SHA256):
                _need(r["receipt_id"] not in out or out[r["receipt_id"]] == r, "PLAY_SOURCE_CONFLICT", "同一玩法回执的来源不一致。")
                out[r["receipt_id"]] = r
    return out


def _core(state, a):
    _authority(state, a)
    c = deepcopy(state.get(KEY)) if KEY in state else initial(a.game_id)
    _need(type(c) is dict and c.get("schema") in ("stormwreck-play/1","stormwreck-play/2","stormwreck-play/3","stormwreck-play/4","stormwreck-play/5",SCHEMA) and c.get("game_id") == a.game_id and c.get("catalog_sha256") == CATALOG_SHA256,
          "PLAY_VERSION", "这份玩法记录的版本或手札身份不匹配，保留原件并先核对。")
    template = initial(a.game_id)
    _need(set(c) == set(template) and all(type(c[k]) is dict for k in ("observed", "facts", "quests", "instances", "claims", "requests", "statues", "installed"))
          and type(c["visited_rooms"]) is list, "PLAY_STATE", "玩法记录缺少完整字段，先核对原件。")
    sources = _event_receipts(a)
    saved = {}
    for rid, row in c["requests"].items():
        _need(_text(rid) and type(row) is dict and type(row.get("receipt")) is dict, "PLAY_STATE", "原操作回执损坏。")
        r = row["receipt"]
        _need(r.get("request_id") == rid and r.get("game_id") == a.game_id and sources.get(r.get("receipt_id")) == r,
              "PLAY_SOURCE_INVALID", "原玩法回执不在当前有效分支，先核对来源。", request_id=rid)
        _need(type(r.get("intent")) is dict and _sha(_intent(r["intent"])) == row.get("intent_sha256") == r.get("intent_sha256")
              and r["intent"]["request_id"] == rid and r["intent"]["action_id"] == r.get("action_id")
              and r["intent"]["target_id"] == r.get("target_id") and type(r.get("effects")) is dict,
              "PLAY_SOURCE_INVALID", "原回执的操作身份或固定后果不完整。")
        _need((r.get("schema")=="stormwreck-play-receipt/1" and r.get("producer_policy_sha256") is None)
              or (r.get("schema")=="stormwreck-play-receipt/2" and r.get("producer_policy_sha256")==fixed.POLICY_SHA256 and c["schema"] in ("stormwreck-play/2","stormwreck-play/3","stormwreck-play/4","stormwreck-play/5",SCHEMA))
              or (r.get("schema")=="stormwreck-play-receipt/3" and r.get("producer_policy_sha256")==fixed.POLICY_SHA256 and c["schema"] in ("stormwreck-play/3","stormwreck-play/4","stormwreck-play/5",SCHEMA))
              or (r.get("schema")=="stormwreck-play-receipt/4" and r.get("producer_policy_sha256")==fixed.POLICY_SHA256 and c["schema"] in ("stormwreck-play/4","stormwreck-play/5",SCHEMA))
              or (r.get("schema")=="stormwreck-play-receipt/5" and r.get("producer_policy_sha256")==fixed.POLICY_SHA256 and c["schema"] in ("stormwreck-play/5",SCHEMA))
              or (r.get("schema")=="stormwreck-play-receipt/6" and r.get("producer_policy_sha256")==fixed.POLICY_SHA256 and c["schema"]==SCHEMA),
              "PLAY_VERSION", "原固定后果的生产版本未受当前解释器支持。")
        if r.get("schema") in ("stormwreck-play-receipt/2","stormwreck-play-receipt/3","stormwreck-play-receipt/4","stormwreck-play-receipt/5","stormwreck-play-receipt/6"):
            refs=r.get("source_event_ids")
            active=fixed._events(a)
            _need(type(refs) is list and all(type(eid) is str and eid in active for eid in refs),
                  "PLAY_SOURCE_INVALID", "原固定后果的引擎来源已不在有效链中。")
        if r.get("schema") in ("stormwreck-play-receipt/3","stormwreck-play-receipt/4","stormwreck-play-receipt/5","stormwreck-play-receipt/6"):
            from .traversal import validate_saved_receipt
            validate_saved_receipt(a,r)
        if r.get('schema')=='stormwreck-play-receipt/6':
            from .module_objects import validate_saved
            validate_saved(a,r)
            if r['action_id']=='world.check.apply':
                from .world_operation_consequences import validate_saved_check
                validate_saved_check(a,r)
            if r['action_id']=='world.rest.apply':
                from .world_rest_consequences import validate_saved_rest
                validate_saved_rest(a,r)
            if r['action_id']=='world.contact.apply':
                from .world_contact_consequences import validate_saved_contact
                validate_saved_contact(a,r)
            if r.get('encounter_begin_source') is not None:
                from .encounter_begin import validate_saved as validate_begin
                validate_begin(state,a,r)
        saved[r["receipt_id"]] = r
    def justified(group, key, value, ref):
        r = saved.get(ref)
        return r is not None and (r["effects"].get(group) or {}).get(key) == value
    for key, claim in c["claims"].items():
        _need(type(claim) is dict and justified("claims",key,claim,claim.get("receipt_id")), "PLAY_SOURCE_INVALID", "领取记录与原回执的实际权益不匹配。")
    for key, inst in c["instances"].items():
        _need(type(inst) is dict and justified("instances",key,inst,inst.get("used_receipt_id") or inst.get("grant_receipt_id")),
              "PLAY_SOURCE_INVALID", "物件与原回执的实际实例不匹配。")
    for group in ("facts", "observed", "quests", "statues", "installed"):
        for key, rec in c[group].items():
            _need(type(rec) is dict and justified(group,key,rec,rec.get("receipt_id")), "PLAY_SOURCE_INVALID", "场景事实、发现或机关状态与原回执的实际后果不匹配。")
    if c["position"] is not None:
        pos = c["position"]
        _need(type(pos) is dict and saved.get(pos.get("receipt_id"),{}).get("effects",{}).get("position") == pos,
              "PLAY_SOURCE_INVALID", "当前位置缺少一致的已保存操作后果。")
    legitimate_rooms = set()
    for r in saved.values(): legitimate_rooms.update(r["effects"].get("visited_added") or [])
    _need(len(c["visited_rooms"]) == len(set(c["visited_rooms"])) and set(c["visited_rooms"]) == legitimate_rooms,
          "PLAY_SOURCE_INVALID", "已访问房间缺少完整来源。")
    _need(set(saved) == set(sources), "PLAY_SOURCE_INVALID", "玩法原回执与状态记录不完整，先核对原提交。")
    # All fixed effects must remain represented. Deleting both a claim and its
    # instances must not make a previously granted entitlement available again.
    sequence = {e.get("payload",{}).get("receipt_id"): e.get("seq",0) for e in a.effective_events
                if e.get("type") == "engine.play" and e.get("game_id") == a.game_id}
    projected = {group: {} for group in ("facts", "observed", "quests", "instances", "claims", "statues", "installed")}
    for r in sorted(saved.values(), key=lambda row: sequence.get(row["receipt_id"],0)):
        eff = r["effects"]
        for group in projected: projected[group].update(deepcopy(eff.get(group) or {}))
        for key in eff.get("removed_facts") or []: projected["facts"].pop(key,None)
        for key in eff.get("removed_installed") or []: projected["installed"].pop(key,None)
    _need(all(c[group] == values for group,values in projected.items()), "PLAY_SOURCE_INVALID", "原回执的固定后果被删改，先核对原件。")
    _need(c["tracked_quest"] is None or c["tracked_quest"] in c["quests"], "PLAY_SOURCE_INVALID", "追踪任务尚未合法接取。")
    if any(r.get("time_source") is not None for r in saved.values()):
        from . import journey
        journey._load(state,a)
    return c


def current_room(state, a):
    c = _core(state, a)
    return _room(c, a)


def _room(c, a):
    from .traversal import current_entry
    stored = c["position"]
    current = stored.get("room_id") if type(stored) is dict and stored.get("location_id") == a.location_id and stored.get("scene_id") == a.scene_id else None
    # A can supply a separately verified physical position. Its adapter must use
    # this saved room or real mechanics, never the request's selected target.
    if a.room_id is not None:
        _need(a.room_id in ROOMS and ROOMS[a.room_id]["location_id"] == a.location_id, "PLAY_ROOM", "当前房间不属于实际地点。")
        _need((current or current_entry(a)) == a.room_id,
              "PLAY_ROOM_CONFLICT", "房间提示不能跳过原位置与实际入口通路。")
        return a.room_id
    return current or current_entry(a)


def _intent(value):
    _need(type(value) is dict and {"request_id", "action_id", "target_id"} <= set(value)
          and set(value) <= {"request_id", "action_id", "target_id", "parameters"}, "PLAY_INTENT", "只选择操作和已返回的物件，不接收额外结果字段。")
    _need(all(_text(value.get(k)) for k in ("request_id", "action_id", "target_id")), "PLAY_INTENT", "操作身份无效。")
    action = value["action_id"]
    _need(action in _PARAMS, "PLAY_ACTION", "这项普通玩法操作尚未支持。")
    p = value.get("parameters", {})
    _need(type(p) is dict and set(p) == _PARAMS[action] and all(_text(v) for v in p.values()), "PLAY_PARAMETERS", "操作参数不完整或包含未支持字段。")
    return {k: value[k] for k in ("request_id", "action_id", "target_id")} | {"parameters": deepcopy(p)}


def request_status(state, a, request_id):
    _need(_text(request_id), "PLAY_INTENT", "原操作身份无效。")
    c = _core(state, a)
    row = c["requests"].get(request_id)
    return {"ok": True, "found": row is not None, "request_id": request_id,
            "receipt": deepcopy(row["receipt"]) if row else None}


def _fact(c, key):
    return key in c["facts"]


def _visible(c, obj, room):
    if obj["room_id"] != room:
        return False
    condition = obj.get("condition")
    if condition and (_fact(c, condition)
                      or (condition == "search_heart_caps" and _fact(c, "B2.heart_caps_found"))):
        return True
    if obj["visibility"] == "room":
        return True
    if obj["visibility"] == "condition":
        return _fact(c, obj["condition"])
    return obj["id"] in c["observed"]


def _object(c, a, oid):
    obj = OBJECTS.get(oid)
    _need(obj is not None and _visible(c, obj, _room(c, a)), "OBJECT_NOT_VISIBLE", "先到实际位置查看已发现的物件。")
    return obj


def _owned(c, state, item, instance_id=None):
    rows = [(iid, r) for iid, r in c["instances"].items() if r.get("item") == item and r.get("state") == "held"
            and (instance_id is None or iid == instance_id)]
    _need(len(rows) == 1 if instance_id is not None else bool(rows), "ITEM_INSTANCE_REQUIRED", "需要本局合法取得且仍持有的原物件。")
    iid, inst = rows[0]
    _need(_count((state.get("inventory") or {}).get("items", {}).get(item, 0)) >= len(rows), "ITEM_BACKING_MISSING", "背包数量与原物件记录不一致，先核对。")
    return iid, inst


def _count(value):
    if type(value) is dict:
        value = value.get("数量", value.get("count", 0))
    _need(type(value) is int and value >= 0, "PLAY_INVENTORY", "背包物品数量需要先核对。")
    return value


def _change_item(state, item, delta):
    items = state.setdefault("inventory", {}).setdefault("items", {})
    old = items.get(item, 0)
    result = _count(old) + delta
    _need(result >= 0, "ITEM_BACKING_MISSING", "实际持有数量不足。")
    if result == 0:
        items.pop(item, None)
    elif type(old) is dict:
        items[item] = deepcopy(old) | {("数量" if "数量" in old else "count"): result}
    else:
        items[item] = result


def _setfact(c, key, receipt_id, source, evidence=None):
    c["facts"].setdefault(key, {"receipt_id": receipt_id, "source": deepcopy(source), "evidence": deepcopy(evidence or [])})


def _grant(c, state, entitlement_id, items, receipt_id, source):
    old = c["claims"].get(entitlement_id)
    if old:
        return {"claim_id": entitlement_id, "already_claimed": True, "claim_receipt_id": old["receipt_id"], "instance_ids": deepcopy(old["instance_ids"])}
    ids = []
    for slot, item in enumerate(items):
        _need(type(item.get("qty")) is int and item["qty"] > 0, "SOURCE_RULE_REQUIRED", "物件数量尚未核定。")
        _change_item(state, item["item"], item["qty"])
        for n in range(item["qty"]):
            iid = "spi-" + _sha([c["game_id"], entitlement_id, slot, n])[:24]
            _need(iid not in c["instances"], "PLAY_INSTANCE_CONFLICT", "原物件身份冲突，先核对。")
            c["instances"][iid] = {"instance_id": iid, "item": item["item"], "state": "held", "owner": "party",
                                   "grant_receipt_id": receipt_id, "claim_id": entitlement_id, "source": deepcopy(source)}
            ids.append(iid)
    c["claims"][entitlement_id] = {"receipt_id": receipt_id, "instance_ids": ids, "source": deepcopy(source)}
    return {"claim_id": entitlement_id, "already_claimed": False, "claim_receipt_id": receipt_id, "instance_ids": ids}


def _writable(state, a):
    definition = (((state.get('campaign') or {}).get('author_initial_source') or {}).get('definition') or {}).get('definition') or {}
    _need(definition.get('module_interactions') is not False, 'AUTHOR_SAMPLE_MODULE_DISABLED',
        '这个独立规则样本只采用自身场景与接触来源，普通模组操作在实际剧情局进行。')
    from .world_gate import validate_world
    validate_world(state,a)
    runtime = (state.get("combat_runtime") or {}).get("state") or {}
    _need(not (state.get("combat") or {}).get("active") and (not runtime or (runtime.get("combat") or {}).get("phase") == "ended"),
          "PLAY_IN_COMBAT", "战斗进行中，请先完成当前机械流程。")
    actor = state["party"][a.actor_name]
    _need(not actor.get("dead") and not actor.get("down") and type(actor.get("hp")) is int and actor["hp"] > 0,
          "PLAY_ACTOR_UNAVAILABLE", "当前人物尚不能执行这项行动。")


def _route(c, a, target):
    current = _room(c, a)
    row = ROUTES.get((current, target))
    _need(row is not None and target in ROOMS and ROOMS[target]["location_id"] == a.location_id, "ROOM_NOT_ADJACENT", "这条通路不属于当前可达位置。")
    gate = row["gate"]
    if gate == "mechanical_entry":
        raise PlayError("ROOM_TRAVERSAL_REQUIRED", "这条通路需要实际涉水、攀爬、破门或潜行结果；本片尚未接上其解释器。")
    _need(gate != "grave_known" or _fact(c, "captain_journal_read"), "PLACE_NOT_DISCOVERED", "这处地点尚未从已知线索中发现。")
    _need(gate != "bridge_d1" or "object.D1.key_socket" in c["installed"], "PASSAGE_CLOSED", "月光石光桥尚未开启。")
    _need(gate != "bridge_d2" or "object.D2.key_socket" in c["installed"], "PASSAGE_CLOSED", "通往书房的光桥尚未开启。")
    _need(gate != "secret_stair" or _fact(c, "secret_stair_open"), "PASSAGE_CLOSED", "这里还没有已开通的楼梯。")
    return row


def _run(work, c, a, intent, receipt_id):
    action, target, params = intent["action_id"], intent["target_id"], intent["parameters"]
    if action in ("world.consume","battle.consume","encounter.link"):
        from . import traversal
        if action in ("battle.consume","encounter.link") and traversal.handles(work,c,a,intent):
            return traversal.consume(work,c,a,intent,receipt_id)
        return fixed.run(work,c,a,intent,receipt_id)
    room = _room(c, a)
    c["position"] = {"location_id": a.location_id, "scene_id": a.scene_id, "room_id": room, "receipt_id": receipt_id}
    if room and room not in c["visited_rooms"]:
        c["visited_rooms"].append(room)
    if action in fixed.EXTRA_ACTIONS:
        return fixed.run(work,c,a,intent,receipt_id)
    from . import module_objects
    if module_objects.handles(intent):return module_objects.run(work,c,a,intent,receipt_id)
    if action=="reward.claim" and target in ("reward.moonstone_key","reward.ending"):
        return fixed.run(work,c,a,{"action_id":"npc.turn_in","target_id":"npc.runara","parameters":{"quest_id":"quest.observatory" if target=="reward.moonstone_key" else "quest.ending"}},receipt_id)
    if action=="quest.accept" and target in ("quest.seagrow","quest.shipwreck"):
        fixed._presence(c,a,"npc.tarak" if target=="quest.seagrow" else "npc.varnoth")
        fixed._cap(work,a)
    if action=="supplies.claim" and target=="supplies.tarak" and target not in c["claims"]:
        fixed._presence(c,a,"npc.tarak");fixed._cap(work,a)
    if action == "room.enter":
        row = _route(c, a, target)
        c["position"]["room_id"] = target
        if target not in c["visited_rooms"]:
            c["visited_rooms"].append(target)
        return {"kind": "room_entered", "from": room, "room_id": target, "source": deepcopy(row["source"])}
    if action in ("quest.accept", "quest.track"):
        q = QUESTS.get(target)
        _need(q is not None, "QUEST_UNKNOWN", "这条任务尚未开放。")
        if action == "quest.accept":
            _need(a.location_id == q["accept_location"], "QUEST_LOCATION", "先回到这条任务的实际交接地点。")
            _need(target != "quest.observatory", "NPC_GRANT_REQUIRED", "先取得真实的钥匙与任务交接，不能仅凭目标名称接取。")
            c["quests"].setdefault(target, {"receipt_id": receipt_id, "source": deepcopy(q["source"])})
        _need(target in c["quests"], "QUEST_NOT_ACCEPTED", "先明确接取这条任务。")
        c["tracked_quest"] = target
        return {"kind": "quest_accepted" if action == "quest.accept" else "quest_tracked", "quest_id": target}
    if action in ("supplies.claim", "reward.claim"):
        e = ENTITLEMENTS.get(target)
        _need(e is not None and ((action == "supplies.claim") == target.startswith("supplies.")), "ENTITLEMENT_UNKNOWN", "这份权益尚未开放。")
        if target in c["claims"]:
            return _grant(c, work, target, e["items"], receipt_id, e["source"])
        _need(a.location_id == e["location_id"], "REWARD_LOCATION", "先到实际交接地点领取。")
        _need(not e.get("requires_quest") or e["requires_quest"] in c["quests"], "QUEST_NOT_ACCEPTED", "先明确接取对应任务。")
        missing = [key for key in e["requires_facts"] if not _fact(c, key)]
        _need(not missing, "QUEST_CONDITIONS", "任务条件还没有全部落实。", missing=missing)
        _need(not e.get("requires_party_level") or all(p.level >= e["requires_party_level"] for p in a.party), "PARTY_LEVEL_REQUIRED", "队伍尚未达到原文要求的级别。")
        _need(not e.get("requires_grant"), "NPC_GRANT_REQUIRED", "领取条件已列出，但仍需要真实交接回执；不能由叙述一句话或按钮代替。")
        return _grant(c, work, target, e["items"], receipt_id, e["source"])
    if action == "mechanical.apply":
        # No currently installed source provides the crystal/rope/awakening
        # resolver. This closed gate deliberately has no boolean substitute.
        _need(target in _PROVEN_FACTS, "PLAY_TARGET", "没有这项固定机械后果。")
        matches = [e for e in a.effective_events if e.get("event_id") == params["event_id"] and e.get("game_id") == a.game_id and e.get("source") == "engine"]
        _need(len(matches) == 1, "MECHANICAL_EVIDENCE_REQUIRED", "这项后果需要当前有效分支的实际机械回执。")
        code = "CLOCK_EVIDENCE_REQUIRED" if target == "sinensa_awake" else "MECHANICAL_EVIDENCE_REQUIRED"
        raise PlayError(code, "该物件或条件的真实解释器尚未接入；现有成功字样不能证明此后果。")
    if action == "object.read" and target == "object.C9.journal":
        obj = OBJECTS[target]
        iid, _ = _owned(c, work, "船长日志")
        _setfact(c, "captain_journal_read", receipt_id, obj["source"], [iid])
        return {"kind": "clue_read", "object_id": target, "text": "Aleitha的护符与Brastos有关；将护符带到他在憩所西北崖顶的墓地埋葬或烧毁，或在沉船上毁掉它，可解除诅咒。"}
    obj = _object(c, a, target)
    if action == "object.inspect":
        c["observed"].setdefault(target, {"receipt_id": receipt_id, "source": deepcopy(obj["source"])})
        from .observatory import note_observed
        note_observed(c,target,receipt_id)
        from .module_operations import object_text
        return {"kind": "object_observed", "object_id": target, "text": object_text(c,a,obj)}
    _need(target in c["observed"] or obj["visibility"] == "condition", "OBJECT_NOT_OBSERVED", "先查看当前实际可见的物件。")
    if action == "object.open":
        condition = {"object.C4.desk": "captain_desk_open", "object.C9.chest": "captain_chest_open"}.get(target)
        _need(condition is not None, "MECHANICAL_EVIDENCE_REQUIRED", "这个物件需要已核定的开锁、搜寻或机械交互结果。")
        _setfact(c, condition, receipt_id, obj["source"])
        return {"kind": "object_opened", "object_id": target, "fact_id": condition}
    if action == "object.take":
        _need(obj.get("take") is not None, "SOURCE_RULE_REQUIRED", "这个物件的取得条件或确切数量尚未核定。")
        return _grant(c, work, "take."+target, [obj["take"]], receipt_id, obj["source"])
    if action == "object.read":
        raise PlayError("MECHANICAL_EVIDENCE_REQUIRED", "这份线索仍需合法打开或已核定的调查结果。")
    if action == "object.bury":
        _need(target == "object.grave.brastos" and room == "spot.brastos_grave", "REWARD_LOCATION", "先到已发现的Brastos墓前。")
        iid, inst = _owned(c, work, "诅咒护符", params["instance_id"])
        _change_item(work, "诅咒护符", -1)
        inst.update(state="buried", used_receipt_id=receipt_id, place_id=target)
        _setfact(c, "shipwreck_curse_broken", receipt_id, obj["source"], [iid])
        return {"kind": "talisman_buried", "instance_id": iid, "fact_id": "shipwreck_curse_broken"}
    if action == "object.insert":
        _need(target in ("object.D1.key_socket", "object.D2.key_socket"), "PLAY_TARGET", "这里不是已声明的钥匙凹槽。")
        _need(target not in c["installed"], "OBJECT_ALREADY_APPLIED", "这个凹槽已有原钥匙。")
        iid, inst = _owned(c, work, "月光石钥匙", params["instance_id"])
        _change_item(work, "月光石钥匙", -1)
        inst.update(state="installed", used_receipt_id=receipt_id, place_id=target)
        c["installed"][target] = {"instance_id": iid, "receipt_id": receipt_id}
        return {"kind": "bridge_opened", "object_id": target, "instance_id": iid}
    if action == "object.remove":
        iid = (c["installed"].get(target) or {}).get("instance_id")
        _need(iid is not None and iid in c["instances"] and c["instances"][iid].get("state") == "installed", "ITEM_INSTANCE_REQUIRED", "这里没有本局已插入的原钥匙。")
        c["instances"][iid].update(state="held", used_receipt_id=receipt_id, place_id=None)
        del c["installed"][target]
        _change_item(work, "月光石钥匙", 1)
        return {"kind": "bridge_closed", "object_id": target, "instance_id": iid}
    if action == "object.rotate":
        _need(target.startswith("object.D5.statue.") and params["direction"] in _DIRECTIONS, "PLAY_PARAMETERS", "只选择已发现学者像的明确朝向。")
        # Whether turning silently avoids the real sleeping dragon is unresolved.
        # A finalized combat/stealth resolver must establish safe access first.
        _need(_fact(c, "observatory_safe_interaction"), "MECHANICAL_EVIDENCE_REQUIRED", "先取得实际潜行或战斗后的安全交互回执。")
        c["statues"][target] = {"direction": params["direction"], "receipt_id": receipt_id}
        aligned = all((c["statues"].get(f"object.D5.statue.{i}") or {}).get("direction") == "southeast" for i in range(1,5))
        if aligned:
            _setfact(c, "secret_stair_open", receipt_id, obj["source"])
        else:
            c["facts"].pop("secret_stair_open", None)
        return {"kind": "statue_turned", "object_id": target, "direction": params["direction"], "passage_open": aligned}
    raise PlayError("PLAY_ACTION", "这个物件尚不支持该操作。")


def propose(state, a, intent):
    c = _core(state, a)
    chosen = _intent(intent)
    identity = _sha(chosen)
    rid = chosen["request_id"]
    old = c["requests"].get(rid)
    if old:
        _need(old["intent_sha256"] == identity, "PLAY_REQUEST_CONFLICT", "原请求已用于另一项操作，请查看原回执。")
        return {"ok": True, "state": deepcopy(state), "drafts": [], "receipt": deepcopy(old["receipt"]), "result": deepcopy(old["receipt"]["result"]), "replayed": True}
    _need(chosen['action_id']!='world.check.apply','SERVER_ONLY_ACTION','固定检查后果只由同次实际C机械与唯一钟提交，客户端不能认领结果。')
    from . import observatory
    if observatory.handles(chosen):
        return observatory.propose(state,a,chosen,c)
    if chosen["action_id"] in ("room.enter","object.unbar"):
        from .traversal import propose_room
        return propose_room(state,a,chosen,c)
    if chosen["action_id"] not in ("world.consume","battle.consume","encounter.link"):
        _writable(state, a)
        fixed.require_safe(c,a,state)
        if chosen["action_id"].startswith("object.") and _room(c,a)=="room.C9":
            from .traversal import _movement
            fixed._cap(state,a)
            _movement(state,a,"swim")
    _need(len(c["requests"]) < 4096, "PLAY_LEDGER_FULL", "这份玩法记录已达首版容量，保留原件后先核对。")
    work = deepcopy(state)
    c["schema"]=SCHEMA
    receipt_id = "spr-" + _sha([a.game_id, a.branch_id, rid, identity])[:32]
    previous = deepcopy(c)
    facts_before = set(c["facts"])
    result = _run(work, c, a, chosen, receipt_id)
    effects = {group: {k: deepcopy(v) for k,v in c[group].items() if previous[group].get(k) != v}
               for group in ("facts", "observed", "quests", "instances", "claims", "statues", "installed")}
    effects.update(position=deepcopy(c["position"]), visited_added=[r for r in c["visited_rooms"] if r not in previous["visited_rooms"]],
                   removed_facts=[k for k in previous["facts"] if k not in c["facts"]],
                   removed_installed=[k for k in previous["installed"] if k not in c["installed"]])
    receipt = {"schema": "stormwreck-play-receipt/6", "producer_policy_sha256":fixed.POLICY_SHA256,
               "receipt_id": receipt_id, "game_id": a.game_id, "branch_id": a.branch_id,
               "request_id": rid, "intent_sha256": identity, "catalog_sha256": CATALOG_SHA256,
               "source_revision": a.revision, "scene_id": a.scene_id, "location_id": a.location_id,
               "actor_id": a.actor_id, "action_id": chosen["action_id"], "target_id": chosen["target_id"],
               "intent": deepcopy(chosen), "source_event_ids":fixed.source_events(c,a,chosen,receipt_id),
               "effects": effects, "changed_fact_ids": sorted(set(c["facts"]) - facts_before), "result": result}
    from . import module_objects
    if module_objects.handles(chosen):
        receipt['module_object_policy_sha256']=module_objects.POLICY_SHA256
        receipt['source_event_ids']=sorted(set(receipt['source_event_ids']+module_objects.source_events(c,a,chosen)))
    c["requests"][rid] = {"intent_sha256": identity, "receipt": deepcopy(receipt)}
    work[KEY] = c
    draft = {"type": "engine.play", "source": "engine", "payload_v": 1, "causation_id": None, "call_id": None,
             "payload": {"schema": SCHEMA, "receipt_id": receipt_id, "receipt_sha256": _sha(receipt), "receipt": deepcopy(receipt)}}
    return {"ok": True, "state": work, "drafts": [draft], "receipt": receipt, "result": deepcopy(result), "replayed": False}


def preview(state, a, intent):
    try:
        p = propose(state, a, intent)
        return {"ok": True, "executable": True, "replayed": p["replayed"], "result": deepcopy(p["result"]),
                "would_change": p["state"] != state, "committed": False}
    except PlayError as exc:
        return exc.public() | {"executable": False, "committed": False}


def view(state, a):
    c = _core(state, a)
    room = _room(c, a)
    from .module_objects import visible_objects
    known_objects={**OBJECTS,**{o['id']:o for o in visible_objects(c,a)}}
    objects = [{k: deepcopy(o[k]) for k in ("id", "name", "public_text", "source")} | {"observed": o["id"] in c["observed"]}
               for o in known_objects.values() if _visible(c, o, room)]
    for obj in objects:
        from .module_operations import object_text
        obj['public_text']=object_text(c,a,known_objects[obj['id']])
        if obj["id"]=="object.B6.orange_crystal" and _fact(c,"seagrow_vented"):
            obj["public_text"]="橙水晶已经碎裂，岩隙现在能够向外排气。"+("孵出的火蛇后果尚未实际处理，这里不能当成安全洞室。" if fixed.pending(c) else "原火蛇威胁已有实际处理回执。")
        if obj["id"]=="object.D6.aidron" and _fact(c,"aidron_freed"):
            obj["public_text"]="密室的出路已经实际打开，Aidron已获解救。"
    quests = []
    for qid, q in QUESTS.items():
        if qid in c["quests"] or (a.location_id == q["accept_location"] and qid != "quest.observatory"):
            quests.append({"id": qid, "name": q["name"], "accepted": qid in c["quests"], "tracked": c["tracked_quest"] == qid,
                           "conditions": [{"id": k, "fulfilled": _fact(c, k)} for k in q["conditions"]]})
    actions = []
    def offer(action, target, params=None):
        value = {"request_id": "preview.choice", "action_id": action, "target_id": target, "parameters": params or {}}
        result = preview(state, a, value)
        named = known_objects.get(target) or QUESTS.get(target) or ENTITLEMENTS.get(target) or ROOMS.get(target) or {}
        if not named:
            named=next((row for row in DATA["npcs"] if row["id"]==target),{})
        target_name = named.get("name") or "这项操作"
        verb = {"room.enter":"前往", "object.inspect":"查看", "object.open":"打开", "object.take":"取得", "object.read":"阅读",
                "object.insert":"插入钥匙", "object.remove":"取回钥匙", "object.rotate":"转动学者像", "device.lift":"操绳升降至", "object.clear":"清理碎石", "object.assist_clear":"登记协助清理", "npc.retrieve_key":"请求取回原钥匙", "quest.accept":"接取", "quest.track":"追踪", "supplies.claim":"领取", "reward.claim":"领取",
                "object.strike":"重击", "object.unbar":"解除内侧门杠", "npc.turn_in":"交接", "npc.claim":"领取馈赠", "npc.exchange":"兑换", "npc.release":"解救", "npc.escort":"同行返程", "world.consume":"结算固定时间后果"}.get(action,"处理")
        actions.append({"action_id": action, "target_id": target, "target_name": target_name, "display_label": verb+" · "+target_name,
                        "parameters": params or {}, "executable": result["executable"],
                        "block": result.get("error")})
        if action=='object.rotate':
            actions[-1]['display_label']+='（'+{'north':'北','northeast':'东北','east':'东','southeast':'东南','south':'南','southwest':'西南','west':'西','northwest':'西北'}[params['direction']]+'侧地板）'
        if action=='object.clear':
            actions[-1]['display_label']={'solo':'独自清理（30分钟）','solo_quiet':'独自静音清理（60分钟）','assisted':'请求协助清理（需真实确认）','assisted_quiet':'请求协助静音清理（需真实确认）'}[params['mode']]
    for o in objects:
        offer("object.inspect", o["id"])
        if o["id"] in ("object.C4.desk", "object.C9.chest"): offer("object.open", o["id"])
        if known_objects[o["id"]].get("take"): offer("object.take", o["id"])
        if o["id"] in ("object.C9.journal","object.D4.scholar_journal"): offer("object.read", o["id"])
    for q in quests:
        offer("quest.track" if q["accepted"] else "quest.accept", q["id"])
    for e in ENTITLEMENTS.values():
        if a.location_id == e["location_id"] and (e["id"].startswith("supplies.") or all(_fact(c, k) for k in e["requires_facts"])):
            offer("supplies.claim" if e["id"].startswith("supplies.") else "reward.claim", e["id"])
    from .traversal import visible_routes
    for route in visible_routes(c,a):
        offer("device.lift" if route['gate']=='pulley_lift' else "room.enter", route["to"])
    if room=="room.C4" and not _fact(c,"door.C4.unbarred"):
        offer("object.unbar","object.C4.door")
    for target, installed in c["installed"].items():
        if OBJECTS[target]["room_id"] == room: offer("object.remove", target)
    from .observatory import KEY_GROUPS
    for o in objects:
        if o['id'] in KEY_GROUPS and o['id'] not in c['installed']:
            for iid,inst in c['instances'].items():
                if inst.get('item')=='月光石钥匙' and inst.get('state')=='held':offer('object.insert',o['id'],{'instance_id':iid})
        if o['id'].startswith('object.D5.statue.'):
            for direction in ('north','northeast','east','southeast','south','southwest','west','northwest'):offer('object.rotate',o['id'],{'direction':direction})
        if o['id']=='object.observatory.rubble' and not _fact(c,'observatory.rubble_cleared'):
            for mode in ('solo','solo_quiet'):offer('object.clear',o['id'],{'mode':mode})
            assistants=[key for key,fact in c['facts'].items()
                        if key.startswith('assist.observatory.rubble.')
                        and isinstance(fact,dict) and fact.get('actor_id')!=a.actor_id
                        and fact.get('target_id')=='object.observatory.rubble'
                        and fact.get('scene_id')==a.scene_id
                        and fact.get('status')=='authorized'
                        and fact.get('actor_id') in {p.actor_id for p in a.party}
                        and fact.get('actor_id')==key[len('assist.observatory.rubble.'):]]
            if assistants:
                for mode in ('assisted','assisted_quiet'):offer('object.clear',o['id'],{'mode':mode})
            offer('object.assist_clear',o['id'])
    if any(o["id"]=="object.B6.orange_crystal" for o in objects):offer("object.strike","object.B6.orange_crystal")
    for presence in a.npc_presences:
        if presence.location_id!=a.location_id or presence.room_id!=room:continue
        if presence.ref=="npc.tarak":
            offer("npc.turn_in",presence.ref,{"quest_id":"quest.seagrow"});offer("npc.exchange",presence.ref)
        elif presence.ref=="npc.varnoth":offer("npc.turn_in",presence.ref,{"quest_id":"quest.shipwreck"})
        elif presence.ref=="npc.runara":
            offer("npc.turn_in",presence.ref,{"quest_id":"quest.observatory"});offer("npc.turn_in",presence.ref,{"quest_id":"quest.ending"})
        elif presence.ref=="npc.sinensa":offer("npc.claim",presence.ref)
        elif presence.ref=="npc.aidron":
            offer("npc.release",presence.ref);offer("npc.escort",presence.ref)
    if any(r["item"] == "船长日志" and r["state"] == "held" for r in c["instances"].values()) and not any(x["action_id"] == "object.read" and x["target_id"] == "object.C9.journal" for x in actions):
        offer("object.read","object.C9.journal")
    instances = [{"instance_id": iid, "item": r["item"], "state": r["state"], "claim_id": r["claim_id"]} for iid, r in c["instances"].items()]
    inventory = {"items": [{"item": name, "qty": _count(value)} for name,value in ((state.get("inventory") or {}).get("items") or {}).items()],
                 "instances": instances, "gold": (state.get("inventory") or {}).get("gold",0), "mechanical_use_supported": False}
    clues = []
    if _fact(c, "captain_journal_read"):
        clues.append("船长日志已揭示Aleitha与Brastos的护符线索，以及憩所西北崖顶墓地的位置。")
    if room=="room.B5" and _fact(c,"sinensa_awake"):
        try:
            fixed._presence(c,a,"npc.sinensa")
            clues.append("眼前的Sinensa已经实际苏醒；馈赠仍由你明确交接领取。")
        except PlayError:
            pass
    if room=="room.C8" and _fact(c,"ship.harpy_landing_heard"):
        clues.append("上方主甲板传来一次沉重的落地声；这里还看不到声源。")
    if room=="room.C1" and any(p.get("encounter_id")=="stormwreck.shipwreck.harpy" for p in fixed.guard(state,a)["pending_encounters"]):
        clues.append("一只鹰身女妖已经落到眼前的主甲板上；它的后续尚未实际处理。")
    from .module_objects import own_noise
    noise=own_noise(c,a)
    if noise:clues.append(noise['text'])
    # Keep this order aligned with module_materials._one's physical-fact keys.
    if _fact(c,'captain_desk_open'):clues.append('C4 船长室的书桌已经实际打开。')
    if _fact(c,'captain_chest_open'):clues.append('C9 货舱的船长箱已经实际打开。')
    if _fact(c,'seagrow_vented'):clues.append('B6 的橙水晶已经碎裂，洞穴已经实际排气。')
    if _fact(c,'B2.heart_caps_found'):clues.append('B2 已经实际找到心帽菇。')
    if _fact(c,'observatory.rubble_cleared'):clues.append('D6 塌口的碎石已经实际清通。')
    public_text = [LOCATIONS[a.location_id]["name"]] + ([ROOMS[room]["name"]] if room else []) + [o["public_text"] for o in objects] + clues
    return {"ok": True, "schema": SCHEMA, "catalog_sha256": CATALOG_SHA256,
            "position": {"location_id": a.location_id, "current_room_id": room, "scene_id": a.scene_id},
            "current_room": deepcopy({k: ROOMS[room][k] for k in ("id", "name", "location_id")} if room else None),
            "objects": objects, "actions": actions, "quests": quests, "inventory": inventory,
            "claims": [{"claim_id": key, "receipt_id": val["receipt_id"]} for key, val in c["claims"].items()],
            "materials": {"player": {"fixed_facts": public_text}, "gm": {"fixed_facts": deepcopy(public_text), "source_scope": "curated_current_known_facts_only"}},
            "producer_policy_sha256":fixed.POLICY_SHA256,"pending_encounters":fixed.guard(state,a)["pending_encounters"],
            "pending": [{"id": p["id"], "code": p["code"]} for p in DATA["pending"] if p["id"] not in ("crystal_resolver","sinensa_morning")],
            "requests_count": len(c["requests"])}
