"""One C-owned world attempt consumes one existing B-clock receipt.

C validates mechanical resolution. B checks original owner/source identity,
the fixed time table and actual Host envelope pairing. No world2 wildcard
reader, mechanical execution, RNG, callbacks or persistence lives here.
"""
from copy import deepcopy
from dataclasses import asdict,dataclass
import hashlib
import json
from pathlib import Path
import re

from service.combat_rules.validator import canonical_json,fingerprint,strict_loads

KIND='stormwreck.world_operation/1'
LEGACY_POLICY_SHA256='7d1077483c6b8083924dd9d1da52db5bde0eee55d1626b7538231be32fa09e56'
PREVIOUS_POLICY_SHA256='62e4e10b78d4c69eb8d49be9f85f46a3147dc89af4c51f410c991673ab211f28'
GROUP1_POLICY_SHA256='stormwreck.world-operations.20261029.1'
POLICY_SHA256='stormwreck.world-operations.20261103.1'
LEGACY_V4_POLICY_SHA256='stormwreck.world-operations.20261029.2'

def _load_policy(name,count):
    value=strict_loads(Path(__file__).with_name(name).read_text(encoding='utf-8-sig'))
    if (type(value) is not dict or value.get('schema')!='stormwreck-world-operation-sources/1'
            or type(value.get('rows')) is not list or len(value['rows'])!=count
            or any(type(row) is not dict or type(row.get('operation_key')) is not str or type(row.get('source_key')) is not str
            or not (type(row.get('duration_seconds')) is int and row['duration_seconds']>=0
                or row.get('duration_kind')=='owner_derived' and row.get('duration_seconds') is None)
            for row in value['rows'])):
        raise RuntimeError('WORLD_OPERATION_POLICY_DATA')
    rows={(r['operation_key'],r['source_key']):r for r in value['rows']}
    if len(rows)!=len(value['rows']):raise RuntimeError('WORLD_OPERATION_SOURCE_DUPLICATE')
    return value,rows

LEGACY_POLICY,LEGACY_ALLOWED=_load_policy('world_operation_sources_legacy_v1.json',25)
PREVIOUS_POLICY,PREVIOUS_ALLOWED=_load_policy('world_operation_sources_legacy_v2.json',29)
GROUP1_POLICY,GROUP1_ALLOWED=_load_policy('world_operation_sources_legacy_v3.json',40)
LEGACY_V4_POLICY,LEGACY_V4_ALLOWED=_load_policy('world_operation_sources_legacy_v4.json',41)
POLICY,ALLOWED=_load_policy('world_operation_sources.json',44)
# Finite publication identities select semantic tables. No source bytes are
# rehashed; the installed 25/29/40-row tables keep their original readers.
POLICIES={LEGACY_POLICY_SHA256:LEGACY_POLICY,PREVIOUS_POLICY_SHA256:PREVIOUS_POLICY,
    GROUP1_POLICY_SHA256:GROUP1_POLICY,LEGACY_V4_POLICY_SHA256:LEGACY_V4_POLICY,POLICY_SHA256:POLICY}
ALLOWED_BY_REVISION={LEGACY_POLICY_SHA256:LEGACY_ALLOWED,PREVIOUS_POLICY_SHA256:PREVIOUS_ALLOWED,
    GROUP1_POLICY_SHA256:GROUP1_ALLOWED,LEGACY_V4_POLICY_SHA256:LEGACY_V4_ALLOWED,POLICY_SHA256:ALLOWED}

def allowed_for_policy(policy_revision=None):
    revision=POLICY_SHA256 if policy_revision is None else policy_revision
    _b()._need(type(revision) is str and revision in ALLOWED_BY_REVISION,
        'WORLD_OPERATION_POLICY_UNAVAILABLE','这份已安装规则的世界动作来源版本尚未安装，保留原结果。')
    return ALLOWED_BY_REVISION[revision]
SOURCE_FIELDS=set('kind op_id request_id owner_request_id scope owner_kind operation_key source_key owner_receipt_id owner_result_fingerprint clock_receipt_id duration_seconds source_evidence_fingerprint'.split())
MECHANICAL_FIELDS=set('contract_version runtime_version execution_profile content_pin scope request_id transaction_id operation_key source_key before_world_fingerprint before_party_fingerprint source_evidence duration_seconds command rolls costs result after_party after_effects after_baseline_conditions after_spatial'.split())
ID=re.compile(r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,159}\Z')
HASH=re.compile(r'sha256:[0-9a-f]{64}\Z')
MAX_MECHANICAL_BYTES=16*1024*1024

@dataclass(frozen=True)
class WorldOperationScope:
    game_id:str
    branch_id:str
    scene_id:str

@dataclass(frozen=True)
class WorldOperationTimeSource:
    kind:str
    op_id:str
    request_id:str
    owner_request_id:str
    scope:WorldOperationScope
    owner_kind:str
    operation_key:str
    source_key:str
    owner_receipt_id:str
    owner_result_fingerprint:str
    clock_receipt_id:str
    duration_seconds:int
    source_evidence_fingerprint:str

def _b():
    from . import service
    return service

def _scope(a):return {'game_id':a.game_id,'branch_id':a.branch_id,'scene_id':a.scene_id}
def _id(v):return type(v) is str and bool(ID.fullmatch(v))
def _hash(v):return type(v) is str and bool(HASH.fullmatch(v))
def _identity(prefix,value):return prefix+'.'+fingerprint(value)[7:39]
def operation_id(scope,host_request_id,transaction_id):return _identity('common.world_operation_time',[scope,host_request_id,transaction_id])
def _clock_id(op):
    from .owned_time import clock_receipt_id
    return clock_receipt_id(op)

def _json(value,code='WORLD_OPERATION_SOURCE'):
    try:return json.loads(canonical_json(value))
    except (TypeError,ValueError,RecursionError):
        _b()._need(False,code,'需要完整整数JSON原件，不接受浮点、重复解释或任意对象。')

def _allowed(operation,source,seconds,policy_revision=None):
    row=allowed_for_policy(policy_revision).get((operation,source))
    _b()._need(row is not None,'WORLD_OPERATION_SOURCE_UNKNOWN','这项操作和原规则来源尚未列入本版固定时间合同。')
    _b()._need(type(seconds) is int and seconds>=0 and (row.get('duration_kind')=='owner_derived'
        or seconds==row['duration_seconds']),'WORLD_OPERATION_DURATION','这项实际尝试的时间不符合它已采用的来源；派生时长只读实际C所有者。')
    return row

def _shape(source,policy_revision=None):
    b=_b()
    b._need(type(source) is dict and set(source)==SOURCE_FIELDS and source.get('kind')==KIND,'WORLD_OPERATION_SOURCE','只接受已核定的13字段C世界动作时间来源。')
    s=source.get('scope')
    b._need(type(s) is dict and set(s)=={'game_id','branch_id','scene_id'} and all(_id(v) for v in s.values())
        and all(_id(source[k]) for k in ('op_id','request_id','owner_request_id','operation_key','source_key','owner_receipt_id','clock_receipt_id'))
        and source['owner_kind']=='world.runtime' and _hash(source['owner_result_fingerprint']) and _hash(source['source_evidence_fingerprint']),
        'WORLD_OPERATION_SOURCE','世界动作的当前scope、来源或原结果身份不完整。')
    _allowed(source['operation_key'],source['source_key'],source['duration_seconds'],policy_revision)
    b._need(source['owner_receipt_id']==_identity('common.world_operation',[s,source['owner_request_id']])
        and source['op_id']==operation_id(s,source['request_id'],source['owner_receipt_id'])
        and source['clock_receipt_id']==_clock_id(source['op_id']),'WORLD_OPERATION_SOURCE','世界动作、原C事务与唯一钟的稳定身份不一致。')
    return source

def world_source_from_c(value):
    row=_shape(_json(deepcopy(value)))
    return WorldOperationTimeSource(**{**row,'scope':WorldOperationScope(**row['scope'])})

def _mechanical(value,policy_revision=None):
    b=_b();version=value.get('contract_version') if type(value) is dict else None
    fields=MECHANICAL_FIELDS|{'status','frame','after_scene_source'} if version=='common-world-mechanical/2' else MECHANICAL_FIELDS
    b._need(type(value) is dict and set(value)==fields,'WORLD_OPERATION_MECHANICAL','需要实际C机械提议的完整闭合原件。')
    m=_json(value,'WORLD_OPERATION_MECHANICAL')
    b._need(len(canonical_json(m).encode('utf8'))<=MAX_MECHANICAL_BYTES,'WORLD_OPERATION_LIMIT','机械原件超出16MiB合同界限，保留原结果而不截断。')
    b._need(version in ('common-world-mechanical/1','common-world-mechanical/2')
        and (version=='common-world-mechanical/1' or m.get('status')=='completed' and type(m.get('frame')) is dict)
        and m.get('runtime_version')=='2.2.0'
        and m.get('execution_profile')=='common.dual_space.v3' and _hash(m.get('content_pin'))
        and type(m.get('scope')) is dict and set(m['scope'])=={'game_id','branch_id','scene_id'} and all(_id(v) for v in m['scope'].values())
        and _id(m.get('request_id')) and m.get('transaction_id')==_identity('common.world_operation',[m['scope'],m['request_id']])
        and _hash(m.get('before_world_fingerprint')) and _hash(m.get('before_party_fingerprint'))
        and type(m.get('source_evidence')) is dict and bool(m['source_evidence']),
        'WORLD_OPERATION_MECHANICAL','C机械原件的明确版本、原scope或来源不完整。')
    _allowed(m['operation_key'],m['source_key'],m['duration_seconds'],policy_revision)
    return m

def world_operation_preflight_clock(state,a,*,request_id):
    """A calls before a new mechanical attempt; recorded means local read only."""
    from . import journey
    b=_b();b._need(_id(request_id),'WORLD_OPERATION_REQUEST','需要本次真实Host请求身份。')
    j,clock=journey._load(state,a);old=j['requests'].get(request_id)
    if old:
        b._need((old['receipt'].get('owned_source') or {}).get('kind')==KIND,'JOURNEY_REQUEST_CONFLICT','这个原请求已用于其他时间操作。')
        return {'ok':True,'recorded':True,'receipt':deepcopy(old['receipt']),'continuation_authorized':False}
    b._need(clock is not None,'CLOCK_DECLARATION_REQUIRED','先明确建立真实世界钟；读取和失败不会偷偷初始化或制造开战。')
    b._need(request_id not in ((state.get('stormwreck_play') or {}).get('requests') or {}),'JOURNEY_REQUEST_CONFLICT','这个请求已用于固定物件操作。')
    b._need(len(j['requests'])<4096,'JOURNEY_LEDGER_FULL','世界钟原记录已达首版容量。')
    return {'ok':True,'recorded':False,'clock':deepcopy(clock),'continuation_authorized':False}

def _current_before(state,a,m):
    b=_b()
    b._need(m['scope']==_scope(a) and type(state.get('common_world')) is dict
        and m['before_world_fingerprint']==fingerprint(state['common_world']) and m['before_party_fingerprint']==fingerprint(state.get('party')),
        'WORLD_OPERATION_STALE','机械提议不属于当前实际世界/party原件；不能重解释过期结果。')
    b._need(m['source_evidence'].get('actor_id') in {p.actor_id for p in a.party},'WORLD_OPERATION_ACTOR','机械原件的实际人物不在当前队伍。')

def world_operation_binding(state,a,*,request_id,mechanical,policy_revision=None):
    world_operation_preflight_clock(state,a,request_id=request_id);m=_mechanical(mechanical,policy_revision);_current_before(state,a,m)
    op=operation_id(m['scope'],request_id,m['transaction_id'])
    return {'op_id':op,'request_id':request_id,'owner_request_id':m['request_id'],'owner_receipt_id':m['transaction_id'],
        'owner_result_fingerprint':fingerprint(m),'clock_receipt_id':_clock_id(op)}

def owner_binding(source):
    return deepcopy(_shape(_json(asdict(source)) if type(source) is WorldOperationTimeSource else _json(source)))

def _validate_mechanical(state,a,s,mechanical,policy_revision=None):
    m=_mechanical(mechanical,policy_revision);_current_before(state,a,m)
    _b()._need(s['scope']==m['scope'] and s['owner_request_id']==m['request_id'] and s['owner_receipt_id']==m['transaction_id']
        and s['owner_result_fingerprint']==fingerprint(m) and s['source_evidence_fingerprint']==fingerprint(m['source_evidence'])
        and s['operation_key']==m['operation_key'] and s['source_key']==m['source_key'] and s['duration_seconds']==m['duration_seconds'],
        'WORLD_OPERATION_OWNER','世界动作时间与同次实际C机械原件不一致。')

def _trigger(source):return 'world_operation:'+source['owner_receipt_id']

def accumulate_triggers(triggers,receipt):
    source=receipt.get('owned_source') or {}
    if source.get('kind')!=KIND:return
    _shape(source,receipt.get('world_operation_policy_sha256'));key=_trigger(source)
    _b()._need(key not in triggers,'WORLD_OPERATION_DUPLICATE','同一实际C事务不能借另一Host请求再次计时。')
    triggers[key]=receipt['request_id']

def propose_world_operation_time(state,a,source,*,mechanical,policy_revision=None):
    from . import journey
    from .policies import CURRENT_SHA256
    b=_b();b._need(type(source) is WorldOperationTimeSource,'WORLD_OPERATION_SOURCE','只接受服务器构造的不可变世界动作来源。')
    revision=POLICY_SHA256 if policy_revision is None else policy_revision
    s=_shape(_json(asdict(source)),revision);j,clock=journey._load(state,a);rid=s['request_id']
    intent={'request_id':rid,'action_id':'server.world_operation','owned_source':deepcopy(s)};identity=b._sha(intent)
    old=j['requests'].get(rid)
    if old:
        b._need(old['intent_sha256']==identity,'JOURNEY_REQUEST_CONFLICT','同一原请求已绑定另一真实动作。')
        return {'ok':True,'state':deepcopy(state),'drafts':[],'receipt':deepcopy(old['receipt']),'result':deepcopy(old['receipt']['result']),
            'replayed':True,'request_recorded':True,'continuation_authorized':False}
    for row in j['requests'].values():
        prior=row['receipt'];p=prior.get('owned_source') or {}
        if p.get('kind')==KIND and p.get('owner_receipt_id')==s['owner_receipt_id']:
            b._need(p['owner_result_fingerprint']==s['owner_result_fingerprint'],'WORLD_OPERATION_CONFLICT','同一C事务ID绑定了不同结果。')
            return {'ok':True,'state':deepcopy(state),'drafts':[],'receipt':deepcopy(prior),
                'result':{'kind':'world_operation_already_consumed','clock_current':journey.project_clock(clock)},
                'replayed':True,'already_consumed':True,'request_recorded':False,'continuation_authorized':False}
    world_operation_preflight_clock(state,a,request_id=rid);_validate_mechanical(state,a,s,mechanical,revision)
    after=journey._clock_after(clock,s['duration_seconds'],None,s['clock_receipt_id'])
    result={'kind':'world_operation_time_recorded','duration_seconds':s['duration_seconds'],'operation_key':s['operation_key'],
        'source_key':s['source_key'],'clock_after':journey.project_clock(after),'mechanical_executed_by_B':False,'additional_B_clock_seconds':0}
    receipt={'schema':'stormwreck-journey-receipt/6','receipt_id':s['clock_receipt_id'],'game_id':a.game_id,'branch_id':a.branch_id,
        'request_id':rid,'intent_sha256':identity,'intent':intent,'policy_sha256':journey.POLICY_SHA256,'world_operation_policy_sha256':revision,
        'catalog_sha256':journey.CATALOG_SHA256,'traversal_policy_sha256':CURRENT_SHA256,'source_revision':a.revision,'origin_scene_id':a.scene_id,
        'commit_scene_id':a.scene_id,'scene_transition':None,'travelers':[p.actor_id for p in a.party],'duration_seconds':s['duration_seconds'],
        'clock_before':deepcopy(clock),'clock_after':after,'result':deepcopy(result),'owned_source':s}
    j['schema']=journey.SCHEMA;j['policy_sha256']=journey.POLICY_SHA256;j['requests'][rid]={'intent_sha256':identity,'receipt':deepcopy(receipt)}
    accumulate_triggers(j['triggers'],receipt)
    work=deepcopy(state);work[journey.KEY]=j;work['world_clock']=after
    draft={'type':'engine.journey','source':'engine','payload_v':1,'causation_id':None,'call_id':None,
        'payload':{'schema':journey.SCHEMA,'receipt_id':receipt['receipt_id'],'receipt_sha256':b._sha(receipt),'receipt':deepcopy(receipt)}}
    return {'ok':True,'state':work,'drafts':[draft],'receipt':receipt,'result':result,'replayed':False,'request_recorded':True,
        'continuation_authorized':True,'owner_binding':owner_binding(source)}

def validate_source(a,receipt,event):
    revision=receipt.get('world_operation_policy_sha256')
    b=_b();s=_shape(receipt.get('owned_source'),revision)
    b._need(receipt.get('schema')=='stormwreck-journey-receipt/6' and revision in POLICIES
        and receipt['intent'].get('owned_source')==s and receipt['intent'].get('action_id')=='server.world_operation'
        and receipt['duration_seconds']==s['duration_seconds'] and receipt['receipt_id']==s['clock_receipt_id']
        and receipt['request_id']==s['request_id'] and s['scope']=={'game_id':receipt['game_id'],'branch_id':receipt['branch_id'],'scene_id':receipt['commit_scene_id']},
        'WORLD_OPERATION_SOURCE','原世界动作钟回执的版本、固定来源或身份被改写。')
    matches=[e for e in a.effective_events if type(e) is dict and e.get('game_id')==a.game_id and e.get('source')=='engine'
        and e.get('type')=='world.runtime' and (e.get('payload') or {}).get('clock_binding')==owner_binding(s)]
    b._need(len(matches)==1,'WORLD_OPERATION_OWNER_SOURCE','原C世界动作所有者与唯一钟尚未同次耐久。')
    other=matches[0]
    b._need((other.get('payload') or {}).get('kind')=='world_operation'
        and all(e.get('branch_id')==receipt['branch_id'] and e.get('scene_id')==receipt['commit_scene_id'] and e.get('request_id')==receipt['request_id']
            and type(e.get('seq')) is int and e['seq']>0 and e.get('engine_revision')==receipt['source_revision']+1 for e in (event,other)),
        'WORLD_OPERATION_OWNER_SOURCE','C世界动作与B钟不是同一实际Host提交。')
