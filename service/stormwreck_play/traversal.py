"""Finite source-backed room movement; no coordinates, dice or NPC director."""
from copy import deepcopy
from dataclasses import asdict

from service.combat_rules.validator import fingerprint

from .policies import CURRENT_SHA256 as POLICY_SHA256,CURRENT as POLICY,LEGACY_SHA256,SHIP_SHA256,get_policy
ROUTES = {(r["from"],r["to"]):r for r in POLICY["routes"]}
ENCOUNTERS = {r["id"]:r for r in POLICY["encounters"]}


def _b():
    from . import service
    return service


def _fixed():
    from . import consequences
    return consequences


def _events(a):
    return _fixed()._events(a)


def _descriptor(encounter_id, receipt, owner,policy_sha=None):
    policy_sha=policy_sha or receipt.get("traversal_policy_sha256") or LEGACY_SHA256
    role=next(r for r in get_policy(policy_sha)["encounters"] if r["id"]==encounter_id)
    result={"pending_id":"spe-"+_b()._sha([receipt["game_id"],receipt["branch_id"],receipt["request_id"],encounter_id])[:32],
            "encounter_id":encounter_id,"source_policy_sha256":policy_sha,"owner_type":owner,
            "owner_receipt_id":receipt["receipt_id"],"request_id":receipt["request_id"],
            "game_id":receipt["game_id"],"branch_id":receipt["branch_id"],
            "scene_id":receipt.get("commit_scene_id",receipt.get("scene_id")),
            "location_id":role["location_id"],"room_id":role["room_id"],
            "source":deepcopy(role["source"]),"roster":deepcopy(role["roster"]),
            "trigger":role["trigger"],"status":"pending","threat_present":True}
    for key in ('third_party','initial_attention','runtime_required_code'):
        if key in role:result[key]=deepcopy(role[key])
    return result


def journey_arrival(receipt):
    transition = receipt.get("scene_transition")
    if transition is None: return []
    policy=get_policy(receipt.get("traversal_policy_sha256") or LEGACY_SHA256)
    role = policy["entry_encounters"].get(transition["to_location_id"])
    return [_descriptor(role,receipt,"engine.journey")] if role else []


def validate_journey_arrival(receipt):
    # Only the new version promises arrival consequences; old receipts stay
    # byte-identical and do not silently gain retrospective new event claims.
    if receipt.get("owned_source") is None:
        _b()._need(receipt.get("arrival_encounters")==journey_arrival(receipt),
                   "TRAVERSAL_SOURCE_INVALID","原到达结果的威胁来源或精确名册被删改。")


def _room_arrival(receipt, route, facts=None):
    if receipt.get('reused_D2_pending') is not None:return [deepcopy(receipt['reused_D2_pending'])]
    if receipt.get('reused_harpy_pending') is not None:return [deepcopy(receipt['reused_harpy_pending'])]
    role = route.get("arrival_encounter")
    if receipt.get("harpy_landing_source") is not None:role="stormwreck.shipwreck.harpy"
    if role and facts and 'encounter.cleared.'+role in facts:return []
    return [_descriptor(role,receipt,"engine.play")] if role else []


def site_entry(location_id):
    from .catalog import LOCATIONS
    return POLICY.get("site_entries",{}).get(location_id,LOCATIONS[location_id]["entry_room_id"])


def current_entry(a):
    """Keep explicit old arrivals; new unrecorded ship entry is boat-side."""
    from .catalog import ROOMS
    candidates=[]
    for e in _events(a).values():
        p=e.get("payload") or {};r=p.get("receipt") or {};t=r.get("scene_transition") or {}
        if e.get("type")=="engine.journey" and e.get("scene_id")==a.scene_id and t.get("destination_scene_id")==a.scene_id and t.get("to_location_id")==a.location_id:
            value=t.get("arrival_room_id")
            _b()._need(p.get("receipt_sha256")==_b()._sha(r) and (type(value) is str and value in ROOMS or value is None and site_entry(a.location_id) is None),
                       "JOURNEY_SOURCE_INVALID","原实际到达位置损坏。")
            candidates.append((e["seq"],t["arrival_room_id"]))
    if candidates: return max(candidates)[1]
    from .initial_world import initial_room
    initial = initial_room(a)
    return initial if initial is not None else site_entry(a.location_id)


def require_site_exit(state,a):
    if a.location_id=="cursed_shipwreck":
        b=_b();c=b._core(state,a)
        b._need(b._room(c,a)=="spot.ship.approach","JOURNEY_EXIT_REQUIRED","先沿实际通路离开船舱并回到船边小艇，不能从货舱直接开始划艇。")
    if a.location_id=='clifftop':
        b=_b();c=b._core(state,a)
        b._need(b._room(c,a)=='room.D1','JOURNEY_EXIT_REQUIRED','先沿实际光桥/通路回到崖边来路，不能从高塔或密室直接开始整段返程。')


def _owner_event(a, descriptor):
    rows = [e for e in _events(a).values() if e.get("type")==descriptor["owner_type"]
            and (e.get("payload") or {}).get("receipt_id")==descriptor["owner_receipt_id"]]
    _b()._need(len(rows)==1,"ENCOUNTER_SOURCE_REQUIRED","待处理遭遇缺少原到达或通行耐久锚。")
    return rows[0]


def pending(state,a,c=None):
    """Project the existing owner receipts plus core CAS facts; no new ledger."""
    from . import journey
    b = _b(); c = b._core(state,a) if c is None else c
    j,_ = journey._load(state,a)
    descriptors = []
    for row in j["requests"].values(): descriptors.extend(row["receipt"].get("arrival_encounters") or [])
    for row in c["requests"].values(): descriptors.extend(row["receipt"]["result"].get("pending_encounters") or [])
    result = []; seen = set()
    for d in descriptors:
        policy=get_policy(d.get("source_policy_sha256")) if type(d) is dict else {}
        roles={r["id"]:r for r in policy.get("encounters",[])}
        b._need(type(d) is dict and d.get("encounter_id") in roles,
                "ENCOUNTER_SOURCE_REQUIRED","原待处理威胁版本不匹配。")
        if d["pending_id"] in seen: continue
        seen.add(d["pending_id"]); _owner_event(a,d)
        role = roles[d["encounter_id"]]
        cleared = c["facts"].get("encounter.cleared."+d["encounter_id"])
        legacy_clear = c["facts"].get(role["effect"]) if role.get("effect") in ("B6_guards_cleared","harpy_resolved") else None
        if cleared or legacy_clear: continue
        status = c["facts"].get("encounter.link."+d["pending_id"])
        if status and status.get("status")=="resolved": continue
        result.append({**deepcopy(d),**({k:deepcopy(status[k]) for k in ("status","combat_id","begin_event_id") if k in status} if status else {})})
    return result


def current_threats(c,a,values,*,retreat_to=None):
    room=_b()._room(c,a)
    def blocks(p):
        if p['location_id']!=a.location_id:return False
        if p.get('encounter_id')=='stormwreck.observatory.stirges':
            return room=='room.D2' and retreat_to!='room.D1'
        return True
    return [p for p in values if blocks(p)]

def require_safe(state,a,c=None,*,retreat_to=None):
    c = _b()._core(state,a) if c is None else c
    current = current_threats(c,a,[*_fixed().pending(c),*pending(state,a,c)],retreat_to=retreat_to)
    code=current[0].get('block_code','D2_ENCOUNTER_RUNTIME_REQUIRED' if current[0].get('encounter_id')=='stormwreck.observatory.stirges' else 'PENDING_ENCOUNTER') if current else 'PENDING_ENCOUNTER'
    _b()._need(not current,code,"这处原威胁仍待真实处理，不能把路况合法当成安全通过。",
               pending_id=current[0]["pending_id"] if current else None)


def _movement(state,a,mode):
    b = _b()
    from .world_gate import validate_world
    material=validate_world(state,a)
    b._need({p.name for p in a.party}==set(state.get("party") or {}),"TRAVERSAL_PARTY","通行须核完整队伍。")
    rows = a.traversal_capabilities
    b._need(len(rows)==len(a.party) and len({r.get("entity_id") for r in rows})==len(a.party),
            "TRAVERSAL_CAPABILITY_REQUIRED","实际规则端尚未提供全队行走、涉水或攀爬能力；能行动不能替代。")
    for actor in a.party:
        unit = state["party"][actor.name]
        b._need(type(unit.get("hp")) is int and unit["hp"]>0 and not unit.get("dead") and not unit.get("down"),
                "TRAVERSAL_PARTY_UNAVAILABLE","队伍中有人尚不能执行这次主动通行。",actor_name=actor.name)
        values = [r for r in rows if r.get("entity_id")==actor.actor_id]
        b._need(len(values)==1,"TRAVERSAL_CAPABILITY_REQUIRED","每个人都需要实际移动能力材料。")
        cap = values[0]
        if material is not None:b._need(cap.get("content_pin")==material["content_pin"],"TRAVERSAL_CAPABILITY_STALE","移动材料与当前世界来源的规则版本不同。")
        b._need(set(cap)=={"contract_version","scope","entity_id","party_fingerprint","content_pin","movement","evidence_fingerprint"}
                and cap["contract_version"]==POLICY["movement_contract"]
                and cap["scope"]=={"game_id":a.game_id,"branch_id":a.branch_id,"scene_id":a.scene_id}
                and cap["party_fingerprint"]==fingerprint(state["party"]) and b._text(cap["content_pin"])
                and cap["evidence_fingerprint"]==fingerprint({k:v for k,v in cap.items() if k!="evidence_fingerprint"})
                and type(cap["movement"]) is dict and set(cap["movement"])=={"walk","swim","climb"}
                and all(type(v) is bool for v in cap["movement"].values()),
                "TRAVERSAL_CAPABILITY_STALE","移动能力、身体或场景已变化，需要重新取得实际来源。")
        b._need(cap["movement"][mode],"TRAVERSAL_MODE_UNAVAILABLE","队伍中有人当前不能按这条路线的方式通行。",actor_name=actor.name,mode=mode)
    return [r["evidence_fingerprint"] for r in rows]


def _route(state,c,a,target,clock):
    from . import journey
    b = _b(); origin = b._room(c,a); route = ROUTES.get((origin,target))
    b._need(route is not None and route["location_id"]==a.location_id,"ROOM_NOT_ADJACENT","这条固定通路不从当前已证明位置出发。")
    gate = route["gate"]
    if gate=="captain_bar":
        b._need("door.C4.unbarred" in c["facts"],"DOOR_RESULT_REQUIRED","门杠仍在；外侧须真实DC10力量检定，或从内侧明确解除。",check_required={"ability":"STR","dc":10,"kind":"ability_check"})
    if gate=="barred_door": b._need(False,"DOOR_RESULT_REQUIRED","这扇门仍有内侧门杠，需要真实解除或破门结果，不能套用水晶的一次重击规则。")
    if gate=="grave_known": b._need("captain_journal_read" in c["facts"],"PLACE_NOT_DISCOVERED","墓地尚未从已知线索中发现。")
    if gate in ("bridge_d1","bridge_d2"):
        from .observatory import bridge_open
        b._need(bridge_open(c,gate),"PASSAGE_CLOSED","对应这边的光桥尚未由原钥匙开启。")
    if gate=='pulley_lift':b._need(False,'DEVICE_OPERATION_REQUIRED','这里是十五英尺高差的滑轮装置，请明确选择操绳升降。')
    if gate=='exterior_cavein':b._need('observatory.cavein_seen' in c['facts'],'PLACE_NOT_DISCOVERED','尚未实际发现塔下塌口，营地的明确观察才提供该路线线索。')
    if gate=='rubble_cleared':b._need('observatory.rubble_cleared' in c['facts'],'RUBBLE_NOT_CLEARED','原堵墙尚未由实际工作清通。')
    if gate=="secret_stair": b._need("secret_stair_open" in c["facts"],"PASSAGE_CLOSED","秘密楼梯尚未实际开启。")
    if route["block_code"]: b._need(False,route["block_code"],"该通路的实际层级、机械方式或耗时尚未核定；本版保留原件和缺项。")
    b._need(type(route["duration_seconds"]) is int and route["duration_seconds"]>0,"ROUTE_DISTANCE_REQUIRED","缺少这条路线已采用的时间费用。")
    b._need(clock is not None,"CLOCK_DECLARATION_REQUIRED","房间通行需要已实际建立的世界钟。")
    if gate=="low_tide":
        b._need(journey.low_tide_interval(clock,route["duration_seconds"]),"TIDE_WINDOW_CLOSED","低潮步道须整段到达前均未转高潮；泳行/舟行能力尚未接入这条房间路。")
    if gate=="myconid_escort":
        b._need("myconid_escort" in c["facts"] or "seagrow_vented" in c["facts"],"MYCONID_ESCORT_REQUIRED","这条守卫通路需要实际护送/友善来源；进入按钮不会替真菌人作决定。")
    evidence = _movement(state,a,route["mode"])
    return route,evidence


def propose_room(state,a,intent,c):
    from . import journey
    from .owned_time import room_source,append_room_clock
    b = _b(); b._writable(state,a); _fixed().require_safe(c,a,state,retreat_to=intent['target_id'] if intent['action_id']=='room.enter' else None)
    b._need(len(c["requests"])<4096,"PLAY_LEDGER_FULL","原玩法记录已达首版容量。")
    _,clock = journey._load(state,a)
    stationary=intent["action_id"]=="object.unbar"
    if stationary:
        b._need(intent["target_id"]=="object.C4.door" and b._room(c,a)=="room.C4","DOOR_INSIDE_REQUIRED","只能在船长室真实内侧解除门杠。")
        b._need("door.C4.unbarred" not in c["facts"],"DOOR_ALREADY_UNBARRED","门杠已由原请求解除；不会再次耗时。")
        cap=_fixed()._cap(state,a);cap_refs=[cap["evidence_fingerprint"]]
        route=POLICY["operations"][0]
    else:route,cap_refs = _route(state,c,a,intent["target_id"],clock)
    rid = intent["request_id"]; digest = b._sha(intent); receipt_id = "spr-"+b._sha([a.game_id,a.branch_id,rid,digest])[:32]
    source = room_source(a,rid,receipt_id,route,action_id=intent["action_id"])
    cp = append_room_clock(state,a,source); work = cp["state"]; previous = deepcopy(c); c["schema"] = b.SCHEMA
    c["position"] = {"location_id":a.location_id,"scene_id":a.scene_id,"room_id":route["to"],"receipt_id":receipt_id}
    for room in (route["from"],route["to"]):
        if room not in c["visited_rooms"]: c["visited_rooms"].append(room)
    result = {"kind":"door_unbarred" if stationary else "room_entered","from":route["from"],"room_id":route["to"],"route_id":route["id"],
              "source":deepcopy(route["source"]),"path_nodes":deepcopy(route["path_nodes"]),
              "duration_seconds":route["duration_seconds"],"time_kind":route["kind"],"clock_after":cp["result"]["clock_after"],
              "movement_evidence_fingerprints":cap_refs}
    if stationary:_fixed()._set(c,"door.C4.unbarred",receipt_id,32)
    if not stationary and route["from"]=="room.C9" and route["to"]=="room.C8" and "object.C9.chest" in c["observed"] and "ship.harpy_landing_heard" not in c["facts"] and "harpy_resolved" not in c["facts"]:
        chest=_fixed()._anchor(a,c["observed"]["object.C9.chest"]["receipt_id"])
        _fixed()._set(c,"ship.harpy_landing_heard",receipt_id,37,[chest["event_id"]],chest_receipt_id=c["observed"]["object.C9.chest"]["receipt_id"])
    effects = {group:{k:deepcopy(v) for k,v in c[group].items() if previous[group].get(k)!=v} for group in ("facts","observed","quests","instances","claims","statues","installed")}
    effects.update(position=deepcopy(c["position"]),visited_added=[r for r in c["visited_rooms"] if r not in previous["visited_rooms"]],removed_facts=[],removed_installed=[])
    receipt = {"schema":"stormwreck-play-receipt/6","producer_policy_sha256":_fixed().POLICY_SHA256,
               "receipt_id":receipt_id,"game_id":a.game_id,"branch_id":a.branch_id,"request_id":rid,"intent_sha256":digest,
               "catalog_sha256":b.CATALOG_SHA256,"source_revision":a.revision,"scene_id":a.scene_id,"location_id":a.location_id,
               "actor_id":a.actor_id,"action_id":intent["action_id"],"target_id":intent["target_id"],"intent":deepcopy(intent),
               "source_event_ids":_fixed().source_events(c,a,intent,receipt_id),"effects":effects,"changed_fact_ids":sorted(set(c["facts"])-set(previous["facts"])),"result":result,
               "traversal_policy_sha256":POLICY_SHA256,"time_source":asdict(source)}
    if not stationary and route["to"]=="room.C1" and "ship.harpy_landing_heard" in c["facts"] and "harpy_resolved" not in c["facts"]:
        heard=_fixed()._anchor(a,c["facts"]["ship.harpy_landing_heard"]["receipt_id"])
        receipt["harpy_landing_source"]={"receipt_id":c["facts"]["ship.harpy_landing_heard"]["receipt_id"],"event_id":heard["event_id"]}
        receipt["source_event_ids"].append(heard["event_id"])
        from .world_rest_consequences import existing_harpy_episode
        original=existing_harpy_episode(c,a)
        if original is not None:
            descriptor,owner=original
            receipt['reused_harpy_pending']=deepcopy(descriptor)
            receipt['harpy_episode_source']={'receipt_id':descriptor['owner_receipt_id'],'event_id':owner['event_id']}
            if owner['event_id'] not in receipt['source_event_ids']:receipt['source_event_ids'].append(owner['event_id'])
    arrival_role = route.get("arrival_encounter")
    if receipt.get("harpy_landing_source") is not None: arrival_role = "stormwreck.shipwreck.harpy"
    cleared_arrival = [arrival_role] if arrival_role and 'encounter.cleared.'+arrival_role in c['facts'] else []
    result["cleared_arrival_encounter_ids"] = cleared_arrival
    result["pending_encounters"] = _room_arrival(receipt,route,c['facts'])
    if route['to']=='room.D2' and route.get('arrival_encounter')=='stormwreck.observatory.stirges':
        from .observatory import attach_D2_arrival
        attach_D2_arrival(c,a,receipt,result,effects)
    c["requests"][rid] = {"intent_sha256":digest,"receipt":deepcopy(receipt)}; work[b.KEY] = c
    draft = {"type":"engine.play","source":"engine","payload_v":1,"causation_id":None,"call_id":None,
             "payload":{"schema":b.SCHEMA,"receipt_id":receipt_id,"receipt_sha256":b._sha(receipt),"receipt":deepcopy(receipt)}}
    return {"ok":True,"state":work,"drafts":[draft,*cp["drafts"]],"receipt":receipt,"result":deepcopy(result),"replayed":False}


def validate_saved_receipt(a,receipt):
    b = _b()
    rows = [e for e in _events(a).values() if e.get("type")=="engine.play" and (e.get("payload") or {}).get("receipt_id")==receipt["receipt_id"]]
    b._need(len(rows)==1 and rows[0].get("engine_revision")==receipt["source_revision"]+1,
            "PLAY_SOURCE_INVALID","新版玩法记录缺少原提交修订。")
    from . import observatory
    if receipt['schema'] in ('stormwreck-play-receipt/5','stormwreck-play-receipt/6') and observatory.handles(receipt['intent']):
        return observatory.validate_saved(a,receipt)
    if receipt["action_id"] not in ("room.enter","object.unbar"): return
    policy_sha=receipt.get("traversal_policy_sha256");policy=get_policy(policy_sha)
    routes={(r["from"],r["to"]):r for r in policy["routes"]}
    route = routes.get((receipt["result"].get("from"),receipt["target_id"])) if receipt["action_id"]=="room.enter" else next((r for r in policy.get("operations",[]) if r["action_id"]=="object.unbar" and r["target_id"]==receipt["target_id"]),None)
    source = receipt.get("time_source") or {}
    cleared = receipt["result"].get("cleared_arrival_encounter_ids") or []
    arrival_facts = {('encounter.cleared.'+role): True for role in cleared} if cleared else None
    b._need(route is not None and source.get("traversal_policy_sha256")==policy_sha and source.get("route_id")==route["id"]
            and source.get("from_room_id")==route["from"] and source.get("to_room_id")==route["to"]
            and source.get("owner_receipt_id")==receipt["receipt_id"] and source.get("request_id")==receipt["request_id"]
            and source.get("duration_seconds")==route["duration_seconds"]==receipt["result"].get("duration_seconds")
            and receipt["result"].get("path_nodes")==route["path_nodes"] and receipt["result"].get("source")==route["source"]
            and receipt["result"].get("time_kind")==route["kind"]
            and receipt["result"].get("pending_encounters")==_room_arrival(receipt,route,arrival_facts),
            "TRAVERSAL_SOURCE_INVALID","原房间通行的固定路线、时间或到达威胁被删改。")
    if receipt["schema"] in ("stormwreck-play-receipt/5","stormwreck-play-receipt/6"):
        b._need(policy_sha==POLICY_SHA256 and source.get("kind")=="stormwreck.room_operation/3" and source.get("action_id")==receipt["action_id"],"TRAVERSAL_SOURCE_INVALID","本版固定操作身份不一致。")
    elif receipt["schema"]=="stormwreck-play-receipt/4":
        b._need(policy_sha==SHIP_SHA256 and source.get("kind")=="stormwreck.room_operation/2" and source.get("action_id")==receipt["action_id"],"TRAVERSAL_SOURCE_INVALID","旧船操作身份不一致。")
    else:b._need(policy_sha==LEGACY_SHA256 and source.get("kind")=="stormwreck.room_transition/1","TRAVERSAL_SOURCE_INVALID","旧路线不使用新操作身份。")
    observatory.validate_D2_arrival(a,receipt)
    heard=receipt.get("harpy_landing_source")
    if heard:
        e=_events(a).get(heard.get("event_id"));r=(e or {}).get("payload",{}).get("receipt") or {}
        b._need(receipt["action_id"]=="room.enter" and route["to"]=="room.C1" and e is not None and e["seq"]<rows[0]["seq"]
                and r.get("receipt_id")==heard.get("receipt_id") and "ship.harpy_landing_heard" in (r.get("effects") or {}).get("facts",{}),"TRAVERSAL_SOURCE_INVALID","甲板可见威胁缺少之前实际听声来源。")
    if receipt.get('reused_harpy_pending') is not None:
        from .world_rest_consequences import validate_harpy_reentry
        validate_harpy_reentry(a,receipt,rows[0])
    landing=(receipt.get("effects") or {}).get("facts",{}).get("ship.harpy_landing_heard")
    if landing:
        refs=landing.get("evidence") or [];e=_events(a).get(refs[0]) if len(refs)==1 else None;r=(e or {}).get("payload",{}).get("receipt") or {}
        b._need(route["from"]=="room.C9" and route["to"]=="room.C8" and e is not None and e["seq"]<rows[0]["seq"]
                and r.get("receipt_id")==landing.get("chest_receipt_id") and r.get("action_id")=="object.inspect" and r.get("target_id")=="object.C9.chest"
                and "object.C9.chest" in (r.get("effects") or {}).get("observed",{}),"TRAVERSAL_SOURCE_INVALID","落地声缺少原找到箱子并实际上浮的来源。")
    from .owned_time import validate_room_source
    validate_room_source(a,receipt)


def _find(state,c,a,pending_id):
    rows = [p for p in pending(state,a,c) if p["pending_id"]==pending_id]
    _b()._need(len(rows)==1,"PENDING_BINDING_REQUIRED","没有这份有效原待处理遭遇。")
    return rows[0]


def handles(state,c,a,intent):
    if intent["action_id"]=="encounter.link": return any(p["pending_id"]==intent["target_id"] for p in pending(state,a,c))
    event_id = intent["parameters"]["event_id"]
    rows = [v for v in a.battle_bindings if v.host_event_id==event_id]
    if len(rows)!=1: return False
    start = _events(a).get(rows[0].begin_event_id) or {}
    return ((start.get("payload") or {}).get("module_encounter") or {}).get("source_policy_sha256") in (POLICY_SHA256,SHIP_SHA256,LEGACY_SHA256)


def _roster(runtime,expected):
    actual = []
    for p in runtime.get("combat",{}).get("participants",[]):
        if p.get("faction_id")!="foes": continue
        actor = (runtime.get("actors") or {}).get(p.get("entity_id")) or {}; profile = (actor.get("source") or {}).get("profile") or {}
        actual.append((profile.get("template_key"),profile.get("template_fingerprint")))
    desired = [(r["template_key"],r["template_fingerprint"]) for r in expected for _ in range(r["count"])]
    return sorted(actual)==sorted(desired)


def consume(state,c,a,intent,receipt_id):
    b = _b(); f = _fixed(); events = _events(a)
    if intent["action_id"]=="encounter.link":
        p = _find(state,c,a,intent["target_id"])
        b._need(p['encounter_id']!='stormwreck.observatory.stirges','D2_ENCOUNTER_RUNTIME_REQUIRED','这组来源需要真实第三方NPC/目标归属版本；不能只生成八个foes来替代。')
        e = events.get(intent["parameters"]["event_id"])
        payload = (e or {}).get("payload") or {}; module = payload.get("module_encounter") or {}
        runtime = (state.get("combat_runtime") or {}).get("state") or {}; combat_id = (runtime.get("combat") or {}).get("combat_id")
        origin = _owner_event(a,p)
        b._need(e is not None and e.get("type")=="combat.runtime" and payload.get("kind")=="combat_start"
                and payload.get("combat_id")==combat_id and origin["seq"]<e["seq"]
                and module.get("id")==p["pending_id"] and module.get("encounter_id")==p["encounter_id"]
                and module.get("source_policy_sha256")==p["source_policy_sha256"] and module.get("location_id")==p["location_id"]
                and module.get("room_id")==p["room_id"] and runtime.get("scope")=={"game_id":a.game_id,"branch_id":e.get("branch_id"),"scene_id":p["scene_id"]},
                "PENDING_BINDING_REQUIRED","实际开战没有绑定原到达、房间与精确模组威胁。")
        b._need(_roster(runtime,p["roster"]),"BATTLE_ENEMY_SOURCE","实际开战敌人不符合这处来源名册。")
        previous = c["facts"].get("encounter.link."+p["pending_id"])
        b._need(previous is None or previous.get("combat_id")==combat_id and previous.get("begin_event_id")==e["event_id"],
                "PENDING_LINK_CONFLICT","原待处理遭遇已绑定另一场战斗。")
        c["facts"]["encounter.link."+p["pending_id"]] = {"receipt_id":receipt_id,"source":p["source"],"evidence":[origin["event_id"],e["event_id"]],
                "status":"linked","pending_id":p["pending_id"],"encounter_id":p["encounter_id"],"combat_id":combat_id,"begin_event_id":e["event_id"]}
        return {"kind":"pending_linked","pending_id":p["pending_id"],"combat_id":combat_id}
    incoming=next(v for v in a.battle_bindings if v.host_event_id==intent["parameters"]["event_id"])
    pin=(_events(a)[incoming.begin_event_id]["payload"]["module_encounter"])["source_policy_sha256"]
    binding,summary,module = f._binding(state,a,intent["parameters"]["event_id"],source_policy_sha256=pin)
    p = _find(state,c,a,module.get("id")); linked = c["facts"].get("encounter.link."+p["pending_id"])
    b._need(p['encounter_id']!='stormwreck.observatory.stirges','D2_ENCOUNTER_RESULT_REQUIRED','现终结摘要只列foes，不足证明两名第三方NPC实际存活/行为；保留原pending待真实结果。')
    b._need(linked is not None and linked.get("combat_id")==summary["combat_id"] and linked.get("begin_event_id")==binding.begin_event_id,
            "PENDING_BINDING_REQUIRED","先将同一待处理遭遇绑定原真实开战。")
    b._need(summary.get("phase")=="ended" and summary.get("fully_resolved") is True and summary.get("outcome")=="victory"
            and summary.get("terminal_reason") in ("victory","foes_down","enemies_defeated"),
            "ENCOUNTER_RESOLUTION_REQUIRED","手动结束、合法撤退或和平不等于清空；后两种仍待其真实独立结果接缝，原威胁保留。")
    runtime = state["combat_runtime"]["state"]
    b._need(_roster(runtime,p["roster"]) and all(type(r.get("hp")) is int and r["hp"]<=0 for r in summary["enemies"]),
            "BATTLE_ENEMY_SOURCE","原终结没有处理完整来源名册。")
    refs = [*linked["evidence"],binding.host_event_id]
    c["facts"]["encounter.link."+p["pending_id"]] = {**linked,"receipt_id":receipt_id,"status":"resolved","evidence":refs}
    c["facts"]["encounter.cleared."+p["encounter_id"]] = {"receipt_id":receipt_id,"source":p["source"],"evidence":refs,
                                                               "combat_id":summary["combat_id"],"summary_fingerprint":summary["evidence_fingerprint"]}
    role = next(r for r in get_policy(p["source_policy_sha256"])["encounters"] if r["id"]==p["encounter_id"])
    if role.get("effect"):
        f._set(c,role["effect"],receipt_id,role["source"]["uid"],refs,combat_id=summary["combat_id"],summary_fingerprint=summary["evidence_fingerprint"])
    return {"kind":"pending_resolved","pending_id":p["pending_id"],"encounter_id":p["encounter_id"],"combat_id":summary["combat_id"],"threat_present":False}


def visible_routes(c,a):
    b = _b(); room = b._room(c,a)
    return [r for (fr,to),r in ROUTES.items() if fr==room
            and r['gate']!='no_direct_route'
            and not (r['gate']=='secret_stair' and 'secret_stair_open' not in c['facts'])
            and not (to=='spot.observatory.cavein' and 'observatory.cavein_seen' not in c['facts'] and 'observatory.rubble_cleared' not in c['facts'])
            and not (to=="spot.brastos_grave" and "captain_journal_read" not in c["facts"])]
