"""Owned C elapsed consumption. C validates mechanics; A owns one commit."""
from copy import deepcopy
from dataclasses import asdict,dataclass
import json

from service.combat_rules.validator import fingerprint

KIND="stormwreck.combat_elapsed/1"
SEGMENT_FIELDS={"segment_id","combat_id","round","kind","seconds","runtime_source_event_ids","runtime_sources_fingerprint"}
SOURCE_FIELDS={"kind","op_id","request_id","owner_request_id","scope","combat_id","content_pin","owner_kind","owner_receipt_id","clock_receipt_id",
               "owner_result_fingerprint","runtime_state_fingerprint","segments","segments_fingerprint","seconds"}


@dataclass(frozen=True)
class CombatScope:
    game_id:str
    branch_id:str
    scene_id:str


@dataclass(frozen=True)
class CombatSegment:
    segment_id:str
    combat_id:str
    round:int
    kind:str
    seconds:int
    runtime_source_event_ids:tuple[str,...]
    runtime_sources_fingerprint:str


@dataclass(frozen=True)
class CombatTimeSource:
    kind:str
    op_id:str
    request_id:str
    owner_request_id:str
    scope:CombatScope
    combat_id:str
    content_pin:str
    owner_kind:str
    owner_receipt_id:str
    clock_receipt_id:str
    owner_result_fingerprint:str
    runtime_state_fingerprint:str
    segments:tuple[CombatSegment,...]
    segments_fingerprint:str
    seconds:int


def _b():
    from . import service
    return service


def _scope(a):return {"game_id":a.game_id,"branch_id":a.branch_id,"scene_id":a.scene_id}
def _op(scope,rid,combat_id):return "common.combat_time."+fingerprint([scope,combat_id,rid])[7:39]
def _clock_id(op):
    from .owned_time import clock_receipt_id
    return clock_receipt_id(op)
def _fp(v):return type(v) is str and v.startswith("sha256:") and len(v)==71
def _json(v):return json.loads(json.dumps(v,ensure_ascii=False,allow_nan=False))
def trigger_key(row):return "combat:"+row["combat_id"]+":"+row["segment_id"]


def _shape(row):
    b=_b()
    b._need(type(row) is dict and set(row)==SOURCE_FIELDS and row.get("kind")==KIND,"CLOCK_COMBAT_SOURCE","需要实际C时间生产者的固定合同。")
    b._need(type(row["scope"]) is dict and set(row["scope"])=={"game_id","branch_id","scene_id"}
            and all(b._text(v) for v in row["scope"].values()) and all(b._text(row[k]) for k in ("op_id","request_id","owner_request_id","combat_id","owner_receipt_id","clock_receipt_id"))
            and row["owner_kind"]=="combat.runtime" and all(_fp(row[k]) for k in ("content_pin","owner_result_fingerprint","runtime_state_fingerprint","segments_fingerprint")),
            "CLOCK_COMBAT_SOURCE","C时间来源的局、人物场景或结果摘要不完整。")
    rows=row["segments"]
    b._need(type(rows) is list and len(rows)<=4096 and all(type(r) is dict and set(r)==SEGMENT_FIELDS for r in rows),"CLOCK_COMBAT_SOURCE","C时间段清单不完整或超出首版上限。")
    identities=set();rounds=set()
    for r in rows:
        b._need(b._text(r["segment_id"]) and r["combat_id"]==row["combat_id"] and type(r["round"]) is int and r["round"]>0
                and r["segment_id"]=="common.elapsed."+fingerprint([r["combat_id"],r["round"]])[7:39]
                and r["kind"] in ("complete_round","terminal_partial") and type(r["seconds"]) is int and r["seconds"]==6
                and type(r["runtime_source_event_ids"]) is list and 0<len(r["runtime_source_event_ids"])<=4096
                and len(set(r["runtime_source_event_ids"]))==len(r["runtime_source_event_ids"]) and all(b._text(v) for v in r["runtime_source_event_ids"])
                and _fp(r["runtime_sources_fingerprint"]) and r["segment_id"] not in identities and r["round"] not in rounds,
                "CLOCK_COMBAT_SOURCE","每个实际战斗轮只能有一份完整或残轮来源。")
        identities.add(r["segment_id"]);rounds.add(r["round"])
    b._need(fingerprint(rows)==row["segments_fingerprint"] and type(row["seconds"]) is int and row["seconds"]==sum(r["seconds"] for r in rows)
            and 0<=row["seconds"]<=86400 and row["op_id"]==_op(row["scope"],row["request_id"],row["combat_id"])
            and row["clock_receipt_id"]==_clock_id(row["op_id"]),"CLOCK_COMBAT_SOURCE","C时间段摘要、固定身份或总秒数不一致。")
    return row


def source_from_c(value):
    row=_shape(deepcopy(value))
    return CombatTimeSource(**{**row,"scope":CombatScope(**row["scope"]),"segments":tuple(CombatSegment(**{**r,"runtime_source_event_ids":tuple(r["runtime_source_event_ids"])}) for r in row["segments"])})


def combat_preflight(state,a,request_id):
    from . import journey
    b=_b();b._need(b._text(request_id),"CLOCK_COMBAT_SOURCE","需要稳定的原机械请求身份。")
    j,clock=journey._load(state,a)
    b._need(clock is not None,"CLOCK_DECLARATION_REQUIRED","实际战斗计时前须先采用并保存开场声明。")
    row=j["requests"].get(request_id)
    if row:
        b._need((row["receipt"].get("owned_source") or {}).get("kind")==KIND,"JOURNEY_REQUEST_CONFLICT","原请求已用于别的时间操作。")
        return {"ok":True,"recorded":True,"receipt":deepcopy(row["receipt"]),"continuation_authorized":False}
    b._need(len(j["requests"])<4096,"JOURNEY_LEDGER_FULL","时间原记录已达首版上限。")
    return {"ok":True,"recorded":False,"clock":deepcopy(clock)}


def combat_binding(state,a,*,request_id,transaction,runtime):
    b=_b();combat_preflight(state,a,request_id)
    b._need(type(transaction) is dict and transaction.get("scope")==_scope(a) and b._text(transaction.get("request_id"))
            and b._text(transaction.get("transaction_id")) and type(runtime) is dict and runtime.get("scope")==_scope(a)
            and b._text((runtime.get("combat") or {}).get("combat_id")) and transaction.get("after_fingerprint")==fingerprint(runtime),
            "CLOCK_COMBAT_OWNER","需要本次真实C事务原件，不制造终结回执。")
    combat_id=runtime["combat"]["combat_id"]
    _current_record(state,transaction,runtime)
    op=_op(_scope(a),request_id,combat_id)
    return {"op_id":op,"request_id":request_id,"owner_request_id":transaction["request_id"],"owner_receipt_id":transaction["transaction_id"],"clock_receipt_id":_clock_id(op),"owner_result_fingerprint":fingerprint(transaction)}


def consumed_combat_segments(state,a,combat_id):
    from . import journey
    _b()._need(_b()._text(combat_id),"CLOCK_COMBAT_SOURCE","需要原战斗身份。")
    j,_=journey._load(state,a);result=[]
    for row in j["requests"].values():
        r=row["receipt"];s=r.get("owned_source") or {}
        if s.get("kind")==KIND and s["combat_id"]==combat_id:
            result.extend({**deepcopy(segment),"clock_receipt_id":r["receipt_id"],"clock_receipt_fingerprint":fingerprint(r)} for segment in s["segments"])
    return sorted(result,key=lambda r:(r["round"],r["segment_id"]))


def _current_record(state,transaction,runtime):
    b=_b();record=state.get("combat_runtime")
    b._need(type(record) is dict and record.get("combat_id")==runtime.get("combat",{}).get("combat_id")
            and record.get("content_pin")==runtime.get("rules",{}).get("content_fingerprint") and type(record.get("state")) is dict
            and transaction.get("before_fingerprint")==fingerprint(record["state"]),
            "CLOCK_RUNTIME_SOURCE","当前Host保留的战斗原件不是这次C事务的实际before状态。")


def _validate_producer(state,a,s,transaction,runtime):
    b=_b()
    b._need(s["scope"]==_scope(a) and type(runtime) is dict and runtime.get("scope")==s["scope"]
            and (runtime.get("combat") or {}).get("combat_id")==s["combat_id"] and fingerprint(runtime)==s["runtime_state_fingerprint"]
            and (runtime.get("rules") or {}).get("content_fingerprint")==s["content_pin"],"CLOCK_COMBAT_STALE","C时间来源不属于当前实际runtime原件。")
    b._need(type(transaction) is dict and transaction.get("scope")==s["scope"] and transaction.get("request_id")==s["owner_request_id"]
            and transaction.get("transaction_id")==s["owner_receipt_id"] and transaction.get("after_fingerprint")==s["runtime_state_fingerprint"]
            and fingerprint(transaction)==s["owner_result_fingerprint"],"CLOCK_COMBAT_OWNER","原机械事务与本次C时间摘要不一致。")
    _current_record(state,transaction,runtime)
    events={e["event_id"]:e for e in runtime.get("events",[])}
    b._need(all(events.get(e.get("event_id"))==e for e in transaction.get("events",[])),"CLOCK_COMBAT_OWNER","事务的实际事件未留在C原runtime。")
    for r in s["segments"]:
        b._need(all(v in events for v in r["runtime_source_event_ids"])
                and fingerprint([events[v] for v in r["runtime_source_event_ids"]])==r["runtime_sources_fingerprint"],"CLOCK_COMBAT_SOURCE","时间段的实际C事件摘要不匹配。")
    b._need(any((e.get("payload") or {}).get("type") in ("turn_ended","combat_ended") for e in transaction.get("events",[])),"CLOCK_COMBAT_OWNER","当前所有者并非实际回合或终结命令。")


def owner_binding(source):
    s=_shape(_json(asdict(source)) if type(source) is CombatTimeSource else deepcopy(source))
    return {k:deepcopy(s[k]) for k in ("kind","op_id","owner_request_id","owner_receipt_id","clock_receipt_id","combat_id","content_pin","segments_fingerprint","runtime_state_fingerprint","owner_result_fingerprint")}


def accumulate_triggers(triggers,receipt):
    s=receipt.get("owned_source") or {}
    if s.get("kind")!=KIND:return
    _shape(s)
    for row in s["segments"]:
        key=trigger_key(row)
        _b()._need(key not in triggers,"CLOCK_SEGMENT_CONFLICT","同一实际战斗段在原事件链中重复计时。")
        triggers[key]=receipt["request_id"]


def propose_combat_time(state,a,source,*,transaction,runtime):
    from . import journey
    from .policies import CURRENT_SHA256
    b=_b();b._need(type(source) is CombatTimeSource,"CLOCK_COMBAT_SOURCE","只接受server构造的不可变C时间来源。")
    s=_shape(_json(asdict(source)));j,clock=journey._load(state,a);rid=s["request_id"]
    intent={"request_id":rid,"action_id":"server.combat_elapsed","owned_source":deepcopy(s)}
    old=j["requests"].get(rid)
    if old:
        b._need(old["intent_sha256"]==b._sha(intent),"JOURNEY_REQUEST_CONFLICT","原请求已绑定另一项机械时间结果。")
        return {"ok":True,"state":deepcopy(state),"drafts":[],"receipt":deepcopy(old["receipt"]),"result":deepcopy(old["receipt"]["result"]),"replayed":True,"continuation_authorized":False,"request_recorded":True}
    combat_preflight(state,a,rid);_validate_producer(state,a,s,transaction,runtime)
    used=consumed_combat_segments(state,a,s["combat_id"]);by_id={r["segment_id"]:r for r in used};by_round={r["round"]:r for r in used};matches=[]
    for row in s["segments"]:
        prior=by_id.get(row["segment_id"])
        b._need(row["round"] not in by_round or by_round[row["round"]]["segment_id"]==row["segment_id"],"CLOCK_SEGMENT_CONFLICT","同轮不能借改名获得第二份时间。")
        if prior:
            b._need({k:prior[k] for k in SEGMENT_FIELDS}==row,"CLOCK_SEGMENT_CONFLICT","原已计时间段的C来源被改写。")
            matches.append(prior)
    if matches:
        b._need(len(matches)==len(s["segments"]),"CLOCK_SEGMENT_OVERLAP","本次时间批次与原已消费段部分重叠，保留当前钟并先核原件。")
        return {"ok":True,"state":deepcopy(state),"drafts":[],"receipt":None,"result":{"kind":"combat_segments_already_consumed","recorded_segments":deepcopy(matches),"clock_current":journey.project_clock(clock)},
                "replayed":True,"already_consumed":True,"request_recorded":False,"continuation_authorized":False}
    after=journey._clock_after(clock,s["seconds"],None,s["clock_receipt_id"])
    result={"kind":"combat_time_recorded","duration_seconds":s["seconds"],"segment_ids":[r["segment_id"] for r in s["segments"]],"clock_after":journey.project_clock(after),"world_effects_applied":[]}
    receipt={"schema":"stormwreck-journey-receipt/6","traversal_policy_sha256":CURRENT_SHA256,"receipt_id":s["clock_receipt_id"],"game_id":a.game_id,"branch_id":a.branch_id,
             "request_id":rid,"intent_sha256":b._sha(intent),"intent":intent,"policy_sha256":journey.POLICY_SHA256,"catalog_sha256":journey.CATALOG_SHA256,
             "source_revision":a.revision,"origin_scene_id":a.scene_id,"commit_scene_id":a.scene_id,"scene_transition":None,"travelers":[p.actor_id for p in a.party],
             "duration_seconds":s["seconds"],"clock_before":deepcopy(clock),"clock_after":after,"result":result,"owned_source":s}
    j["schema"]=journey.SCHEMA;j["policy_sha256"]=journey.POLICY_SHA256;j["requests"][rid]={"intent_sha256":receipt["intent_sha256"],"receipt":deepcopy(receipt)};accumulate_triggers(j["triggers"],receipt)
    work=deepcopy(state);work[journey.KEY]=j;work["world_clock"]=after
    draft={"type":"engine.journey","source":"engine","payload_v":1,"causation_id":None,"call_id":None,"payload":{"schema":journey.SCHEMA,"receipt_id":receipt["receipt_id"],"receipt_sha256":b._sha(receipt),"receipt":deepcopy(receipt)}}
    return {"ok":True,"state":work,"drafts":[draft],"receipt":receipt,"result":deepcopy(result),"replayed":False,"request_recorded":True,"continuation_authorized":True,"owner_binding":owner_binding(source)}


def validate_source(a,receipt,event):
    b=_b();s=_shape(receipt.get("owned_source"))
    b._need(receipt.get("schema") in ("stormwreck-journey-receipt/4","stormwreck-journey-receipt/5","stormwreck-journey-receipt/6") and receipt["intent"].get("owned_source")==s
            and s["clock_receipt_id"]==receipt["receipt_id"] and s["seconds"]==receipt["duration_seconds"]
            and s["request_id"]==receipt["request_id"] and s["scope"]=={"game_id":receipt["game_id"],"branch_id":receipt["branch_id"],"scene_id":receipt["commit_scene_id"]},"CLOCK_COMBAT_SOURCE","原C时间回执的固定身份不一致。")
    matches=[e for e in a.effective_events if type(e) is dict and e.get("source")=="engine" and e.get("type")=="combat.runtime"
             and e.get("game_id")==a.game_id and (e.get("payload") or {}).get("clock_binding")==owner_binding(s)]
    b._need(len(matches)==1,"CLOCK_COMBAT_OWNER","原实际C所有者信封尚未完整保存。")
    other=matches[0]
    b._need(all(e.get("branch_id")==receipt["branch_id"] and e.get("scene_id")==receipt["commit_scene_id"] and e.get("request_id")==receipt["request_id"]
                and type(e.get("seq")) is int and e["seq"]>0 and e.get("engine_revision")==receipt["source_revision"]+1 for e in (event,other))
            and (other.get("payload") or {}).get("kind") in ("action","autonomous_action","engine_action","combat_end"),"CLOCK_COMBAT_OWNER","C所有者与钟不是同一次真实Host提交。")
