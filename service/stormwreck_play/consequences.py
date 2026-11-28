"""Finite fixed Stormwreck producers and typed source consumers, no dice/I/O."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path

from service.combat_rules.validator import fingerprint, strict_loads
from .models import NpcPresence, BattleBinding, PlayError

POLICY_SHA256 = "8350db214cf6ad7bb8bf44424036d363dbc09309bb1ae67985736963c9c7a37f"
_RAW = Path(__file__).with_name("consequence_data.json").read_bytes()
POLICY = strict_loads(_RAW.decode('utf-8-sig'))
if (type(POLICY) is not dict or POLICY.get('schema') != 'stormwreck-consequences-policy/1'
        or any(type(POLICY.get(key)) is not dict for key in ('morning', 'crystal', 'templates', 'battle_roles', 'gifts'))):
    raise RuntimeError('CONSEQUENCE_POLICY_DATA')
EXTRA_ACTIONS = {"object.strike", "world.consume", "battle.consume", "encounter.link", "npc.turn_in", "npc.claim", "npc.exchange", "npc.release", "npc.escort"}


def _b():
    from . import service
    return service


def source(uid):
    return {"path":"packs/stormwreck/worldbook.json","sha256":"4959dbc6be5afcd534deb0df78b7f05fde2401ab75dfbc0bad091f8942abd321","uid":uid,"pointer":f"/entries/{uid}/content"}


def _need(test,code,text,**extra): _b()._need(test,code,text,**extra)


def _events(a):
    return {e.get("event_id"):e for e in a.effective_events if type(e) is dict and e.get("game_id")==a.game_id and e.get("source")=="engine"}


def _anchor(a,receipt_id):
    rows=[e for e in _events(a).values() if e.get("type")=="engine.play" and (e.get("payload") or {}).get("receipt_id")==receipt_id]
    _need(len(rows)==1,"FIXED_SOURCE_REQUIRED","需要当前有效分支的原固定后果回执。")
    return rows[0]


def source_events(c,a,intent,receipt_id):
    events=_events(a);refs=set()
    for fact in c["facts"].values():
        if fact.get("receipt_id")==receipt_id:
            refs.update(v for v in fact.get("evidence",[]) if v in events)
    target=intent["target_id"];action=intent["action_id"]
    npc=target if target.startswith("npc.") else ("npc.tarak" if action=="quest.accept" and target=="quest.seagrow" or action=="supplies.claim" and target=="supplies.tarak" else "npc.varnoth" if action=="quest.accept" and target=="quest.shipwreck" else "npc.runara" if action=="reward.claim" else None)
    for p in a.npc_presences:
        if p.ref==npc:refs.update(p.source_event_ids)
    return sorted(refs)


def _set(c,key,rid,uid,evidence=(),**extra):
    c["facts"][key]={"receipt_id":rid,"source":source(uid),"evidence":list(evidence),**deepcopy(extra)}


def _cap(state,a,*,melee=False):
    from .world_gate import validate_world
    material=validate_world(state,a)
    _need(type(a.party_capabilities) is tuple,"ACTOR_CAPABILITY_REQUIRED","需要实际人物能力生产者。")
    rows=[v for v in a.party_capabilities if type(v) is dict and v.get("entity_id")==a.actor_id]
    _need(len(rows)==1,"ACTOR_CAPABILITY_REQUIRED","尚未取得当前人物的实际能力与装备来源。")
    cap=rows[0]
    if material is not None:_need(cap.get("content_pin")==material["content_pin"],"ACTOR_CAPABILITY_STALE","人物能力与实际世界来源不属于同一规则版本。")
    required={"contract_version","scope","entity_id","party_fingerprint","content_pin","can_act","equipped_melee","evidence_fingerprint"}
    _need(set(cap)==required and cap["contract_version"]=="common-party-capability/1" and cap["evidence_fingerprint"]==fingerprint({k:v for k,v in cap.items() if k!="evidence_fingerprint"})
          and cap["scope"]=={"game_id":a.game_id,"branch_id":a.branch_id,"scene_id":a.scene_id}
          and cap["party_fingerprint"]==fingerprint(state["party"]) and type(cap["can_act"]) is bool,
          "ACTOR_CAPABILITY_STALE","人物能力或装备已变化，请重新取得真实来源。")
    _need(cap["can_act"],"ACTOR_CANNOT_ACT","这个人物当前不能执行交互。")
    _need(type(cap["equipped_melee"]) is list,"ACTOR_CAPABILITY_REQUIRED","实际器具来源不完整。")
    if melee:
        rows=cap["equipped_melee"]
        _need(bool(rows) and all(type(r) is dict and set(r)=={"instance_id","source_id","source_pointer","source_value_fingerprint"}
              and all(type(v) is str and v for v in r.values()) for r in rows),"EQUIPPED_MELEE_REQUIRED","需要当前实际已装备、适用于重击的近战器具。")
    return cap


def _presence(c,a,ref):
    _need(type(a.npc_presences) is tuple,"NPC_NOT_PRESENT","尚无实际在场人物来源。")
    rows=[p for p in a.npc_presences if type(p) is NpcPresence and p.ref==ref]
    room=_b()._room(c,a)
    names=POLICY['npc_names'].get(ref,[]);rooms=POLICY['npc_rooms'].get(ref,[])
    if not names:
        from .world_contacts import DATA
        resident=next((p for p in DATA['npcs'] if p['npc_ref']==ref),None)
        if resident is not None:names=[resident['name']];rooms=[resident['home_room_id']]
    _need(len(rows)==1 and rows[0].name in names and rows[0].location_id==a.location_id
          and rows[0].room_id==room and room in rooms,"NPC_NOT_PRESENT","请在实际地点面对这位人物交接。")
    p=rows[0];events=_events(a)
    _need(type(p.source_event_ids) is tuple and bool(p.source_event_ids) and all(eid in events for eid in p.source_event_ids),
          "NPC_PRESENCE_SOURCE","人物在场缺少当前有效的引擎来源。")
    _need(any(e.get("scene_id")==a.scene_id or (e.get("payload") or {}).get("scene_id")==a.scene_id for e in (events[eid] for eid in p.source_event_ids)),
          "NPC_PRESENCE_SOURCE","这份人物在场材料属于之前的场景。")
    if ref=="npc.sinensa":
        _need("sinensa_awake" in c["facts"],"NPC_NOT_AWAKE","Sinensa还没有实际苏醒。")
        awake=_anchor(a,c["facts"]["sinensa_awake"]["receipt_id"])
        _need(awake["event_id"] in p.source_event_ids,"NPC_PRESENCE_SOURCE","需要实际苏醒后的人物在场来源。")
    if ref=="npc.aidron" and room=="room.A1":
        _need("aidron_returned" in c["facts"] and _anchor(a,c["facts"]["aidron_returned"]["receipt_id"])["event_id"] in p.source_event_ids,
              "NPC_PRESENCE_SOURCE","Aidron尚未实际归返。")
    return p


def pending(c):
    p=c["facts"].get("pending.fire_snake")
    result=[deepcopy(p)] if p and p.get("status")!="resolved" else []
    noise=c['facts'].get('pending.observatory.noise')
    if noise and noise.get('status')!='resolved' and 'observatory_safe_interaction' not in c['facts']:result.append(deepcopy(noise))
    return result


def guard(state,a):
    from . import traversal
    c=_b()._core(state,a);unresolved=pending(c)+traversal.pending(state,a,c)
    current=traversal.current_threats(c,a,unresolved)
    blocked=bool(current)
    code=current[0].get('block_code','D2_ENCOUNTER_RUNTIME_REQUIRED' if current[0].get('encounter_id')=='stormwreck.observatory.stirges' else 'PENDING_ENCOUNTER') if current else None
    return {"ok":True,"safe":not blocked,"block":{"code":code,"detail":"当前威胁仍待实际处理，这里不能当成安全通路。"} if blocked else None,"pending_encounters":unresolved}


def require_safe(c,a,state=None,*,retreat_to=None):
    local=[p for p in pending(c) if p['location_id']==a.location_id]
    _need(not local,local[0].get('block_code','PENDING_ENCOUNTER') if local else 'PENDING_ENCOUNTER',"原物件/世界后果尚未实际处理，不能继续安全场景的操作。")
    if state is not None:
        from . import traversal
        traversal.require_safe(state,a,c,retreat_to=retreat_to)


def _clock(state,a,event_id=None):
    # Lazy import also works after publication under the actual package name:
    # journey imports the shared service helpers, which must already exist.
    from . import journey as clock_service
    from . import models as clock_models
    ca=clock_models.Authority(a.game_id,a.branch_id,a.revision,a.scene_id,a.location_id,a.room_id,a.actor_id,a.actor_name,
       tuple(clock_models.Actor(p.actor_id,p.name,p.level) for p in a.party),a.effective_events)
    raw=state.get("world_clock");_need(type(raw) is dict,"CLOCK_EVIDENCE_REQUIRED","需要已实际保存的世界时间。")
    rows=[(rid,v["receipt"]) for rid,v in ((state.get("stormwreck_journey") or {}).get("requests") or {}).items()
          if v.get("receipt",{}).get("receipt_id")==raw.get("last_receipt_id")]
    _need(len(rows)==1,"CLOCK_EVIDENCE_REQUIRED","世界时间缺少唯一原推进回执。")
    status=clock_service.status(state,ca,rows[0][0]);_need(status["found"],"CLOCK_EVIDENCE_REQUIRED","原时间结果尚未实际保存。")
    refs=[e for e in _events(a).values() if e.get("type")=="engine.journey" and (e.get("payload") or {}).get("receipt_id")==raw["last_receipt_id"]]
    _need(len(refs)==1 and (event_id is None or refs[0]["event_id"]==event_id),"CLOCK_EVIDENCE_REQUIRED","只消费当前实际时间推进锚，不接受时钟字段或文字代替。")
    return raw,refs[0],status["receipt"]


def _binding(state,a,event_id,*,source_policy_sha256=POLICY_SHA256):
    rows=[b for b in a.battle_bindings if type(b) is BattleBinding and b.host_event_id==event_id]
    _need(len(rows)==1,"BATTLE_RESULT_REQUIRED","需要实际战斗解释器的完整终结结果。")
    binding=rows[0];summary=binding.summary;events=_events(a)
    start,end=events.get(binding.begin_event_id),events.get(binding.host_event_id)
    _need(start is not None and end is not None and start.get("type")==end.get("type")=="combat.runtime"
          and (start.get("payload") or {}).get("kind")=="combat_start" and (end.get("payload") or {}).get("kind")=="combat_end",
          "BATTLE_SOURCE_REQUIRED","战斗没有真实开战与收束锚。")
    _need(type(summary) is dict and summary.get("contract_version")=="common-battle-final/1"
          and summary.get("evidence_fingerprint")==fingerprint({k:v for k,v in summary.items() if k!="evidence_fingerprint"}),
          "BATTLE_RESULT_REQUIRED","战斗终结材料不完整。")
    scope=summary.get("scope") or {}
    _need(scope=={"game_id":a.game_id,"branch_id":end.get("branch_id"),"scene_id":end.get("scene_id")}
          and start.get("branch_id")==end.get("branch_id") and start["seq"]<end["seq"],"BATTLE_SOURCE_REQUIRED","战斗终结不属于这份有效来源。")
    runtime=((state.get("combat_runtime") or {}).get("state") or {})
    _need((runtime.get("combat") or {}).get("combat_id")==summary.get("combat_id") and runtime.get("scope")==scope
          and any(e.get("event_id")==summary.get("terminal_event_id") and (e.get("payload") or {}).get("type")=="combat_ended" for e in runtime.get("events",[])),
          "BATTLE_SOURCE_REQUIRED","原战斗状态没有对应的实际终结事件。")
    actual=[]
    for participant in runtime.get("combat",{}).get("participants",[]):
        if participant.get("faction_id")!="foes":continue
        actor=runtime.get("actors",{}).get(participant["entity_id"],{});profile=actor.get("source",{}).get("profile") or {};body=actor.get("body") or {}
        actual.append({"actor_id":participant["entity_id"],"template_key":profile.get("template_key"),"template_fingerprint":profile.get("template_fingerprint"),"hp":body.get("hp"),"dead":(body.get("death") or {}).get("dead")})
    terminal=next(e for e in runtime["events"] if e.get("event_id")==summary["terminal_event_id"])
    _need(sorted(actual,key=lambda r:r["actor_id"])==summary.get("enemies")
          and terminal["payload"].get("reason")==summary.get("terminal_reason")
          and (runtime.get("combat") or {}).get("phase")==summary.get("phase"),"BATTLE_RESULT_STALE","实际战斗身体、终结或阶段与摘要不一致。")
    module=(start.get("payload") or {}).get("module_encounter")
    _need(type(module) is dict and module.get("source_policy_sha256")==source_policy_sha256
          and (start.get("payload") or {}).get("combat_id")==summary["combat_id"],"BATTLE_SOURCE_REQUIRED","原开战没有固定模组来源绑定。")
    return binding,summary,module


def _victory(summary,template,count):
    rows=summary.get("enemies")
    _need(summary.get("phase")=="ended" and summary.get("fully_resolved") is True and summary.get("outcome")=="victory"
          and summary.get("terminal_reason") in ("victory","foes_down","enemies_defeated"),
          "BATTLE_NOT_RESOLVED","手动结束、撤退或未决战斗不能当成已清除威胁。")
    expected=POLICY["templates"][template]["template_fingerprint"]
    _need(type(rows) is list and len(rows)==count and len({r.get("actor_id") for r in rows})==count
          and all(r.get("template_key")==template and r.get("template_fingerprint")==expected and type(r.get("hp")) is int and r["hp"]<=0 for r in rows),
          "BATTLE_ENEMY_SOURCE","敌人模板、数量或实际结果与这处威胁不一致。")


def _battle_consume(state,c,a,intent,rid):
    binding,s,module=_binding(state,a,intent["parameters"]["event_id"])
    role=POLICY["battle_roles"].get(module.get("id"));p=c["facts"].get("pending.fire_snake")
    if role:
        _need(module.get("location_id")==role["location_id"] and module.get("room_id")==role["room_id"],"BATTLE_SOURCE_REQUIRED","不是这处守卫的实际开战来源。")
        if role["fact"]=="observatory_safe_interaction":
            _need(module.get("variant","ordinary")=="ordinary","RITUAL_MECHANICS_REQUIRED","仪式场景不能沿普通救援后果解释，须由其实际锁链/仪式机制接入。")
        _victory(s,role["template"],role["count"])
        _set(c,role["fact"],rid,28 if role["fact"]=="B6_guards_cleared" else 16 if role["fact"]=="harpy_resolved" else 43,
             [binding.begin_event_id,binding.host_event_id],combat_id=s["combat_id"],summary_fingerprint=s["evidence_fingerprint"])
        return {"kind":"battle_consequence","fact_id":role["fact"],"combat_id":s["combat_id"]}
    _need(p is not None and module.get("id")==p["pending_id"] and p.get("combat_id")==s["combat_id"] and p.get("status")=="linked", "PENDING_BINDING_REQUIRED","火蛇必须先绑定同一待处理遭遇的实际开战。")
    _victory(s,"stormwreck_fire_snake",1)
    c["facts"]["pending.fire_snake"]={**p,"receipt_id":rid,"status":"resolved","evidence":[*p["evidence"],binding.host_event_id]}
    _set(c,"fire_snake_resolved",rid,28,[binding.host_event_id],pending_id=p["pending_id"],combat_id=s["combat_id"])
    return {"kind":"pending_resolved","pending_id":p["pending_id"],"combat_id":s["combat_id"]}


def _link(state,c,a,intent,rid):
    p=c["facts"].get("pending.fire_snake");_need(p is not None and intent["target_id"]==p["pending_id"],"PENDING_BINDING_REQUIRED","没有这份原待处理遭遇。")
    e=_events(a).get(intent["parameters"]["event_id"]);payload=(e or {}).get("payload") or {}
    runtime=((state.get("combat_runtime") or {}).get("state") or {});combat_id=(runtime.get("combat") or {}).get("combat_id")
    m=payload.get("module_encounter") or {}
    _need(e is not None and e.get("type")=="combat.runtime" and payload.get("kind")=="combat_start" and payload.get("combat_id")==combat_id
          and m.get("id")==p["pending_id"] and m.get("source_policy_sha256")==POLICY_SHA256
          and m.get("location_id")==p["location_id"] and m.get("room_id")==p["room_id"]
          and runtime.get("scope")=={"game_id":a.game_id,"branch_id":e.get("branch_id"),"scene_id":p["scene_id"]},
          "PENDING_BINDING_REQUIRED","实际开战与原火蛇来源不一致。")
    foes=[runtime["actors"][v["entity_id"]] for v in runtime.get("combat",{}).get("participants",[]) if v.get("faction_id")=="foes"]
    _need(len(foes)==1 and (foes[0].get("source",{}).get("profile") or {}).get("template_key")=="stormwreck_fire_snake"
          and (foes[0].get("source",{}).get("profile") or {}).get("template_fingerprint")==POLICY["templates"]["stormwreck_fire_snake"]["template_fingerprint"],"BATTLE_ENEMY_SOURCE","开战不是来源规定的一条火蛇。")
    _need(p.get("status")=="pending" or (p.get("combat_id")==combat_id and p.get("begin_event_id")==e["event_id"]),"PENDING_LINK_CONFLICT","原待处理遭遇已绑定另一场战斗。")
    if p.get("status")=="pending": c["facts"]["pending.fire_snake"]={**p,"receipt_id":rid,"status":"linked","combat_id":combat_id,"begin_event_id":e["event_id"],"evidence":[*p["evidence"],e["event_id"]]}
    return {"kind":"pending_linked","pending_id":p["pending_id"],"combat_id":combat_id}


def _consume_clock(state,c,a,intent,rid):
    raw,event,clock_receipt=_clock(state,a,intent["parameters"]["event_id"])
    marker="world.consumed."+clock_receipt["receipt_id"]
    if marker in c["facts"]: return {"kind":"world_already_consumed","clock_receipt_id":clock_receipt["receipt_id"]}
    changed=[];vent=c["facts"].get("seagrow_vented")
    if vent and "sinensa_awake" not in c["facts"] and raw["seconds"]>=vent["awakening_due_seconds"]:
        original=_events(a).get(vent["clock_event_id"]);ve=_anchor(a,vent["receipt_id"])
        _need(original is not None and original["seq"]<ve["seq"]<event["seq"]
              and (original.get("payload",{}).get("receipt",{}).get("clock_after") or {}).get("seconds")==vent["vent_clock_seconds"],
              "CLOCK_EVIDENCE_REQUIRED","需要原通气时钟与后续实际时间推进的先后证据。")
        _set(c,"sinensa_awake",rid,10,[ve["event_id"],event["event_id"]],awakening_due_seconds=vent["awakening_due_seconds"],clock_seconds=raw["seconds"],room_id="room.B5")
        changed.append("sinensa_awake")
    escort=c["facts"].get("aidron_escorting");transition=clock_receipt.get("scene_transition") or {}
    if escort and "aidron_returned" not in c["facts"] and transition.get("from_location_id")=="clifftop" and transition.get("to_location_id")=="dragons_rest":
        ee=_anchor(a,escort["receipt_id"])
        _need(ee["seq"]<event["seq"],"ESCORT_SOURCE_REQUIRED","需要实际救出并同行后的返程。")
        _set(c,"aidron_returned",rid,43,[ee["event_id"],event["event_id"]],location_id="dragons_rest",room_id="room.A1",scene_id=transition["destination_scene_id"])
        changed.append("aidron_returned")
    _set(c,marker,rid,10,[event["event_id"]],clock_receipt_id=clock_receipt["receipt_id"])
    return {"kind":"world_consumed","clock_receipt_id":clock_receipt["receipt_id"],"changed_fact_ids":changed,"clock_increment_seconds":0,"resource_changes":[]}


def _grant(state,c,a,rid,gift,*,items=None):
    return _b()._grant(c,state,gift["entitlement_id"],items or [{"item":gift["item"],"qty":gift["qty"]}],rid,gift["source"])


def run(state,c,a,intent,rid):
    action,target,p=intent["action_id"],intent["target_id"],intent["parameters"]
    if action=="world.consume":
        _need(target=="world.effects","PLAY_TARGET","只消费固定世界后果。")
        return _consume_clock(state,c,a,intent,rid)
    if action=="battle.consume":
        _need(target=="battle.outcome","PLAY_TARGET","只消费实际战斗后果。")
        return _battle_consume(state,c,a,intent,rid)
    if action=="encounter.link":return _link(state,c,a,intent,rid)
    require_safe(c,a);cap=_cap(state,a,melee=action=="object.strike")
    if action=="object.strike":
        crystal=POLICY["crystal"]
        _need(target==crystal["object_id"] and a.location_id==crystal["location_id"] and _b()._room(c,a)==crystal["room_id"],"OBJECT_NOT_VISIBLE","先到实际水晶洞中的橙水晶前。")
        _need(target in c["observed"],"OBJECT_NOT_OBSERVED","先查看实际可见的橙水晶。")
        _need("B6_guards_cleared" in c["facts"],"GUARD_RESULT_REQUIRED","晶洞守卫尚无对应的实际清除结果。")
        if "seagrow_vented" in c["facts"]:return {"kind":"crystal_already_broken","origin_receipt_id":c["facts"]["seagrow_vented"]["receipt_id"]}
        raw,event,_=_clock(state,a)
        due=(raw["seconds"]//86400)*86400+POLICY["morning"]["hour"]*3600
        if due<=raw["seconds"]:due+=86400
        guardian=_anchor(a,c["facts"]["B6_guards_cleared"]["receipt_id"])
        _set(c,"seagrow_vented",rid,28,[event["event_id"],guardian["event_id"]],capability_fingerprint=cap["evidence_fingerprint"],vent_clock_seconds=raw["seconds"],clock_event_id=event["event_id"],awakening_due_seconds=due,morning_kind="author_default")
        pending_id="pending.fire_snake."+_b()._sha([a.game_id,rid])[:24]
        _set(c,"pending.fire_snake",rid,28,[event["event_id"]],pending_id=pending_id,status="pending",combat_id=None,origin_receipt_id=rid,
             location_id=a.location_id,room_id="room.B6",scene_id=a.scene_id,template_key="stormwreck_fire_snake",source_pointer="/火蛇",count=1,
             template=POLICY["templates"]["stormwreck_fire_snake"])
        return {"kind":"crystal_broken_and_vented","pending_id":pending_id,"pending_count":1,"safe":False,"awakening_due_seconds":due,"morning_kind":"author_default"}
    if action=="npc.claim":
        _need(target=="npc.sinensa","NPC_DELIVERY_UNSUPPORTED","这位人物没有已核定的固定馈赠。")
        _presence(c,a,target)
        return _grant(state,c,a,rid,POLICY["gifts"]["ruby_morel"])
    if action=="npc.exchange":
        _need(target=="npc.tarak","NPC_DELIVERY_UNSUPPORTED","没有这项固定兑换。")
        _presence(c,a,target);gift=POLICY["gifts"]["morel_exchange"]
        if gift["entitlement_id"] in c["claims"]:return _grant(state,c,a,rid,gift)
        iid,inst=_b()._owned(c,state,gift["input_item"])
        _b()._change_item(state,gift["input_item"],-1);inst.update(state="exchanged",used_receipt_id=rid)
        return _grant(state,c,a,rid,gift)
    if action=="npc.turn_in":
        _presence(c,a,target);quest=p["quest_id"]
        if target=="npc.tarak" and quest=="quest.seagrow":
            _need("seagrow_vented" in c["facts"] and "fire_snake_resolved" in c["facts"],"QUEST_CONDITIONS","洞窟任务的实际后果还未处理完。")
            _set(c,"quest.seagrow.turned_in",rid,7);return {"kind":"quest_turned_in","quest_id":quest}
        if target=="npc.varnoth" and quest=="quest.shipwreck":
            _need(all(k in c["facts"] for k in ("harpy_resolved","shipwreck_curse_broken")),"QUEST_CONDITIONS","沉船的两项条件尚未同时完成。")
            _set(c,"quest.shipwreck.turned_in",rid,8);return {"kind":"quest_turned_in","quest_id":quest}
        _need(target=="npc.runara","NPC_DELIVERY_UNSUPPORTED","这项交接不属于当前人物。")
        if quest=="quest.observatory":
            _need(all(k in c["facts"] for k in ("seagrow_vented","fire_snake_resolved","harpy_resolved","shipwreck_curse_broken")),"QUEST_CONDITIONS","洞窟和沉船的实际后果还未全部解决。")
            _need(all(p.level>=3 for p in a.party),"PARTY_LEVEL_REQUIRED","队伍尚未达到原文的三级要求。")
            c["quests"].setdefault(quest,{"receipt_id":rid,"source":source(17)})
            return _grant(state,c,a,rid,POLICY["gifts"]["key"])
        _need(quest=="quest.ending" and all(k in c["facts"] for k in ("aidron_freed","aidron_escorting","aidron_returned")),"QUEST_CONDITIONS","Aidron尚未实际救出并同行归返。")
        gift=POLICY["gifts"]["ending"]
        if gift["entitlement_id"] in c["claims"]:
            return _grant(state,c,a,rid,gift,items=gift["per_member"])|{"recipient_actor_ids":deepcopy(c["claims"][gift["entitlement_id"]].get("recipient_actor_ids",[]))}
        items=[]
        for actor in a.party:
            for item in POLICY["gifts"]["ending"]["per_member"]:items.append({**item,"recipient_actor_id":actor.actor_id})
        result=_grant(state,c,a,rid,gift,items=items)
        recipients=[p.actor_id for p in a.party]
        c["claims"][gift["entitlement_id"]]["recipient_actor_ids"]=recipients
        assigned=[item["recipient_actor_id"] for item in items for _ in range(item["qty"])]
        for iid,recipient in zip(result["instance_ids"],assigned):c["instances"][iid]["recipient_actor_id"]=recipient
        return result|{"recipient_actor_ids":recipients}
    if action=="npc.release":
        _need(target=="npc.aidron" and a.location_id=="clifftop" and _b()._room(c,a)=="room.D6","NPC_NOT_PRESENT","先到实际密室面对Aidron。")
        _presence(c,a,target)
        _need("observatory_ritual_active" not in c["facts"],"RITUAL_MECHANICS_REQUIRED","仪式锁链必须走实际预算动作，不能用普通解救按钮跳过。")
        from .module_objects import exit_source
        exit_key,exit_fact=exit_source(c)
        if 'aidron_freed' in c['facts']:return {'kind':'aidron_already_released','origin_receipt_id':c['facts']['aidron_freed']['receipt_id']}
        exit_event=_anchor(a,exit_fact['receipt_id'])
        _set(c,"aidron_freed",rid,43,[exit_event['event_id']],exit_fact_id=exit_key,exit_receipt_id=exit_fact['receipt_id'])
        return {"kind":"aidron_released","variant":"ordinary","exit_fact_id":exit_key}
    if action=="npc.escort":
        _need(target=="npc.aidron" and "aidron_freed" in c["facts"],"ESCORT_SOURCE_REQUIRED","先实际救出Aidron。")
        _presence(c,a,target)
        _set(c,"aidron_escorting",rid,12,party_actor_ids=[p.actor_id for p in a.party]);return {"kind":"aidron_escort_started"}
    raise PlayError("PLAY_ACTION","没有这项固定后果。")
