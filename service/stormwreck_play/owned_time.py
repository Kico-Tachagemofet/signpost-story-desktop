"""Only two server-owned same-commit time sources; no generic draft proof API."""
from copy import deepcopy
from dataclasses import asdict, dataclass

from service.combat_rules.validator import fingerprint


@dataclass(frozen=True)
class RoomTimeSource:
    op_id: str
    request_id: str
    owner_receipt_id: str
    clock_receipt_id: str
    traversal_policy_sha256: str
    route_id: str
    from_room_id: str
    to_room_id: str
    duration_seconds: int
    kind: str = "stormwreck.room_operation/3"
    action_id: str = "room.enter"


@dataclass(frozen=True)
class BeginTimeSource:
    op_id: str
    request_id: str
    combat_id: str
    scene_id: str
    content_pin: str
    kind: str = "stormwreck.combat_begin/1"


def _b():
    from . import service
    return service


def operation_id(a, request_id, kind):
    return "swo-" + _b()._sha([a.game_id, a.branch_id, request_id, kind])[:32]


def clock_receipt_id(op_id):
    return "sjr-" + _b()._sha([op_id, "clock"] )[:32]


def room_source(a, request_id, owner_receipt_id, route,*,action_id="room.enter"):
    from .traversal import POLICY_SHA256
    op = operation_id(a, request_id, "room_operation")
    return RoomTimeSource(op, request_id, owner_receipt_id, clock_receipt_id(op), POLICY_SHA256,
                          route["id"], route["from"], route["to"], route["duration_seconds"],action_id=action_id)


def begin_source(a, request_id, record):
    """A passes its actual C-validated, just-prepared record, never client JSON."""
    b = _b()
    b._need(type(record) is dict and b._text(request_id), "CLOCK_BEGIN_REQUIRED", "开场时钟需要本次真实开战结果。")
    raw = record.get("state") or {}; combat = raw.get("combat") or {}; scope = {"game_id":a.game_id,"branch_id":a.branch_id,"scene_id":a.scene_id}
    b._need(record.get("begin_request_id") == request_id and record.get("combat_id") == combat.get("combat_id")
            and raw.get("scope") == scope and b._text(record.get("combat_id")) and b._text(record.get("content_pin")),
            "CLOCK_BEGIN_REQUIRED", "开场时钟与实际开战身份或场景不一致。")
    return BeginTimeSource(operation_id(a, request_id, "combat_begin"), request_id, record["combat_id"], a.scene_id, record["content_pin"])


def _source(value):
    b = _b()
    b._need(type(value) in (RoomTimeSource, BeginTimeSource), "CLOCK_OWNED_SOURCE", "只接受宿主本次固定通行或真实开战的内部来源。")
    row = asdict(value)
    b._need(all(b._text(v) for k,v in row.items() if k != "duration_seconds"), "CLOCK_OWNED_SOURCE", "当前操作来源身份不完整。")
    if type(value) is RoomTimeSource:
        b._need(value.kind=="stormwreck.room_operation/3" and value.action_id in ("room.enter","object.unbar","object.insert","object.remove","object.rotate","device.lift","object.clear","object.assist_clear")
                and type(value.duration_seconds) is int and 0 < value.duration_seconds <= 86400, "CLOCK_OWNED_SOURCE", "只接受固定通行或内侧门杠的已核定整数秒操作。")
    else:
        b._need(value.kind=="stormwreck.combat_begin/1","CLOCK_OWNED_SOURCE","只接受真实开战的内部来源。")
    return row


def append_room_clock(state, a, source):
    b = _b(); row = _source(source)
    b._need(type(source) is RoomTimeSource and source.op_id == operation_id(a,source.request_id,"room_operation")
            and source.clock_receipt_id == clock_receipt_id(source.op_id), "CLOCK_OWNED_SOURCE", "这段房间时间不是本次固定通行。")
    return _append(state,a,row,source.duration_seconds)


def _append(state, a, source, seconds, *, declaration_id=None, begin_proof=None):
    from . import journey
    b = _b(); j, clock = journey._load(state,a); rid = source["request_id"]
    b._need(rid not in j["requests"] and len(j["requests"]) < 4096, "JOURNEY_REQUEST_CONFLICT", "原请求已记录，不能另开同名时间结果。")
    if declaration_id is None:
        b._need(clock is not None, "CLOCK_DECLARATION_REQUIRED", "通行需要已实际建立的世界时间；读取和失败操作不会初始化时钟。")
    before = deepcopy(clock); receipt_id = source.get("clock_receipt_id") or clock_receipt_id(source["op_id"])
    after = journey._clock_after(before,seconds,declaration_id,receipt_id)
    intent = {"request_id":rid,"action_id":"server.room_operation" if source["kind"] in ("stormwreck.room_operation/2","stormwreck.room_operation/3") else "server.clock_declare",
              "owned_source":deepcopy(source)}
    if declaration_id is not None: intent["clock_declaration_id"] = declaration_id
    result = {"kind":"room_time_advanced" if seconds else "clock_declared", "duration_seconds":seconds,
              "clock_after":journey.project_clock(after), "world_effects_applied":[],"rest_resources_applied":False}
    from .policies import CURRENT_SHA256
    receipt = {"schema":"stormwreck-journey-receipt/6","traversal_policy_sha256":CURRENT_SHA256,"receipt_id":receipt_id,"game_id":a.game_id,"branch_id":a.branch_id,
               "request_id":rid,"intent_sha256":b._sha(intent),"intent":intent,"policy_sha256":journey.POLICY_SHA256,
               "catalog_sha256":journey.CATALOG_SHA256,"source_revision":a.revision,"origin_scene_id":a.scene_id,
               "commit_scene_id":a.scene_id,"scene_transition":None,"travelers":[p.actor_id for p in a.party],
               "duration_seconds":seconds,"clock_before":before,"clock_after":after,"result":result,
               "owned_source":deepcopy(source),"begin_proof":deepcopy(begin_proof)}
    j["schema"] = journey.SCHEMA; j["policy_sha256"] = journey.POLICY_SHA256; j["requests"][rid] = {"intent_sha256":receipt["intent_sha256"],"receipt":deepcopy(receipt)}
    work = deepcopy(state); work[journey.KEY] = j; work["world_clock"] = after
    draft = {"type":"engine.journey","source":"engine","payload_v":1,"causation_id":None,"call_id":None,
             "payload":{"schema":journey.SCHEMA,"receipt_id":receipt_id,"receipt_sha256":b._sha(receipt),"receipt":deepcopy(receipt)}}
    return {"ok":True,"state":work,"drafts":[draft],"receipt":receipt,"result":deepcopy(result),"replayed":False,"scene_transition":None}


def declaration_preflight(state, a, *, request_id, declaration_id):
    """A calls this before any begin dice; this never initializes the clock."""
    from . import journey
    b = _b(); j, clock = journey._load(state,a)
    b._need(b._text(request_id) and b._text(declaration_id) and declaration_id in journey.DECLARATIONS,
            "CLOCK_DECLARATION", "请先明确选择已返回的开局时钟声明。")
    old = j["requests"].get(request_id)
    if old:
        i = old["receipt"]["intent"]
        b._need(i.get("action_id")=="server.clock_declare" and i.get("clock_declaration_id")==declaration_id,
                "JOURNEY_REQUEST_CONFLICT", "原请求已用于另一项时间操作。")
        return {"ok":True,"replayed":True,"receipt":deepcopy(old["receipt"]),"would_initialize_clock":False}
    b._need(clock is None,"CLOCK_ALREADY_SET","已有世界钟保留原值；本次不重复声明或重设。")
    b._need(request_id not in ((state.get("stormwreck_play") or {}).get("requests") or {}),
            "JOURNEY_REQUEST_CONFLICT", "这个请求已用于原普通玩法操作。")
    return {"ok":True,"replayed":False,"declaration":deepcopy(journey.DECLARATIONS[declaration_id]),"would_initialize_clock":True}


def declare_clock(state, a, *, request_id, declaration_id, begin, record):
    """Zero elapsed; compose with the actual begin in A's one Host commit."""
    from . import journey
    b = _b(); declaration_preflight(state,a,request_id=request_id,declaration_id=declaration_id)
    j, clock = journey._load(state,a); row = _source(begin)
    b._need(type(begin) is BeginTimeSource and request_id == begin.request_id,
            "CLOCK_DECLARATION", "只采用已确认的开局声明与本次开战请求。")
    old = j["requests"].get(request_id)
    expected = {"request_id":request_id,"action_id":"server.clock_declare","owned_source":row,"clock_declaration_id":declaration_id}
    if old:
        b._need(old["intent_sha256"]==b._sha(expected),"JOURNEY_REQUEST_CONFLICT","原请求已用于另一项开场声明。")
        r = deepcopy(old["receipt"])
        return {"ok":True,"state":deepcopy(state),"drafts":[],"receipt":r,"result":deepcopy(r["result"]),"replayed":True,"scene_transition":None}
    b._need(clock is None,"CLOCK_ALREADY_SET","已有世界钟保留原值；本次不重复声明或重设。")
    b._need(begin_source(a,request_id,record)==begin,"CLOCK_BEGIN_REQUIRED","声明必须对应本次真实准备的开战。")
    raw = record["state"]
    starts = [e for e in raw.get("events",[]) if (e.get("payload") or {}).get("type")=="combat_started"
              and (e.get("payload") or {}).get("combat_id")==begin.combat_id and e.get("request_id")==request_id]
    b._need(len(starts)==1 and (raw.get("clock") or {}).get("elapsed_ms")==0,
            "CLOCK_BEGIN_REQUIRED","需要尚未流逝战斗时间的真实开战事件。")
    proof = {"runtime_begin_event_id":starts[0]["event_id"],"runtime_begin_fingerprint":fingerprint(starts[0]),
             "runtime_version":record.get("runtime_version"),"content_pin":begin.content_pin}
    return _append(state,a,row,0,declaration_id=declaration_id,begin_proof=proof)


def _engine_events(a, typ):
    return [e for e in a.effective_events if type(e) is dict and e.get("game_id")==a.game_id and e.get("source")=="engine" and e.get("type")==typ]


def _envelope_pair(a, receipt, owner, event, other):
    b = _b()
    b._need(all(e.get("branch_id")==receipt["branch_id"] and e.get("scene_id")==receipt["commit_scene_id"]
                and e.get("request_id")==receipt["request_id"] and type(e.get("seq")) is int and e["seq"]>0
                and e.get("engine_revision")==receipt["source_revision"]+1 for e in (event,other))
            and owner.get("source_revision")==receipt["source_revision"],
            "CLOCK_OWNER_SOURCE","房间与时钟尚无同一提交修订的真实信封。")


def validate_clock_source(a, receipt, event):
    """Read only real durable envelopes; never treat a proposed draft as past."""
    b = _b(); source = receipt.get("owned_source")
    if source is None: return
    if source.get("kind")=="stormwreck.world_operation/1":
        from .world_operation_time import validate_source
        return validate_source(a,receipt,event)
    if source.get("kind")=="stormwreck.combat_elapsed/1":
        from .combat_time import validate_source
        return validate_source(a,receipt,event)
    if source.get('kind') == 'stormwreck.initial_world/1':
        from .initial_world import validate_source
        return validate_source(a, receipt, event)
    b._need(type(source) is dict and receipt["intent"].get("owned_source")==source
            and source.get("request_id")==receipt["request_id"],"CLOCK_OWNER_SOURCE","时间来源身份不完整。")
    tag = "room_transition" if source.get("kind")=="stormwreck.room_transition/1" else "room_operation" if source.get("kind") in ("stormwreck.room_operation/2","stormwreck.room_operation/3") else "combat_begin"
    b._need(source.get("op_id")=="swo-"+b._sha([receipt["game_id"],receipt["branch_id"],receipt["request_id"],tag])[:32],
            "CLOCK_OWNER_SOURCE","当前操作时间身份不一致。")
    if source.get("kind") in ("stormwreck.room_transition/1","stormwreck.room_operation/2","stormwreck.room_operation/3"):
        rows = [e for e in _engine_events(a,"engine.play") if (e.get("payload") or {}).get("receipt_id")==source.get("owner_receipt_id")]
        b._need(len(rows)==1,"CLOCK_OWNER_SOURCE","房间通行的真实耐久回执尚未到齐。")
        other = rows[0]; p = other.get("payload") or {}; owner = p.get("receipt")
        b._need(type(owner) is dict and p.get("receipt_sha256")==b._sha(owner) and owner.get("time_source")==source
                and source.get("clock_receipt_id")==receipt["receipt_id"] and receipt["duration_seconds"]==source.get("duration_seconds")
                and owner.get("request_id")==source["request_id"],"CLOCK_OWNER_SOURCE","房间与时钟原件不匹配。")
        _envelope_pair(a,receipt,owner,event,other)
    elif source.get("kind")=="stormwreck.combat_begin/1":
        rows = [e for e in _engine_events(a,"combat.runtime") if (e.get("payload") or {}).get("kind")=="combat_start"
                and (e.get("payload") or {}).get("combat_id")==source.get("combat_id")
                and e.get("request_id")==source.get("request_id")]
        b._need(len(rows)==1,"CLOCK_BEGIN_SOURCE","开场声明尚无同次真实开战耐久锚。")
        other = rows[0]; payload = other["payload"]; proof = receipt.get("begin_proof") or {}
        b._need(receipt["duration_seconds"]==0 and receipt["clock_before"] is None
                and source.get("scene_id")==receipt["commit_scene_id"]
                and payload.get("clock_operation_id")==source.get("op_id") and payload.get("clock_receipt_id")==receipt["receipt_id"]
                and payload.get("runtime_begin_event_id")==proof.get("runtime_begin_event_id")
                and payload.get("runtime_begin_fingerprint")==proof.get("runtime_begin_fingerprint")
                and payload.get("content_pin")==source.get("content_pin")
                and other.get("branch_id")==receipt["branch_id"] and other.get("scene_id")==receipt["commit_scene_id"]
                and other.get("engine_revision")==event.get("engine_revision")==receipt["source_revision"]+1,
                "CLOCK_BEGIN_SOURCE","开场声明与同次实际战斗来源不一致。")
    else:
        b._need(False,"CLOCK_OWNED_SOURCE","这个当前操作时间来源尚未受支持。")


def validate_room_source(a, receipt):
    b = _b(); source = receipt.get("time_source")
    b._need(type(source) is dict and source.get("kind") in ("stormwreck.room_transition/1","stormwreck.room_operation/2","stormwreck.room_operation/3"),"CLOCK_OWNER_SOURCE","房间操作缺少固定时间来源。")
    clocks = [e for e in _engine_events(a,"engine.journey") if (e.get("payload") or {}).get("receipt_id")==source.get("clock_receipt_id")]
    plays = [e for e in _engine_events(a,"engine.play") if (e.get("payload") or {}).get("receipt_id")==receipt["receipt_id"]]
    b._need(len(clocks)==len(plays)==1,"CLOCK_OWNER_SOURCE","房间通行与时钟原提交尚未完整保存。")
    r = clocks[0].get("payload",{}).get("receipt")
    b._need(type(r) is dict and clocks[0]["payload"].get("receipt_sha256")==b._sha(r)
            and r.get("owned_source")==source,"CLOCK_OWNER_SOURCE","房间通行与时钟固定来源不匹配。")
    validate_clock_source(a,r,clocks[0])
