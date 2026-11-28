"""Finite D actions and original-instance consequences, no checks or NPC mind."""
from copy import deepcopy
from dataclasses import asdict
from .policies import CURRENT,CURRENT_SHA256

POLICY=CURRENT['observatory']
KEY_GROUPS=POLICY['key_groups']

def _b():
    from . import service
    return service

def _f():
    from . import consequences
    return consequences

def handles(intent):
    action,target=intent['action_id'],intent['target_id']
    return action in ('device.lift','object.clear','object.assist_clear','npc.retrieve_key') or (action in ('object.insert','object.remove') and target in KEY_GROUPS) or (action=='object.rotate' and target.startswith('object.D5.statue.'))

def bridge_open(c,gate):
    groups=('object.D1.key_socket','object.D2.west_key_socket') if gate=='bridge_d1' else ('object.D2.key_socket',)
    return any(g in c['installed'] for g in groups)

def note_observed(c,oid,receipt_id):
    if oid in ('object.D3.cavein_view','object.D5.cavein_view'):
        _f()._set(c,'observatory.cavein_seen',receipt_id,40 if oid=='object.D3.cavein_view' else 43,object_id=oid)

def attach_D2_arrival(c,a,receipt,result,effects):
    """Retain the original source/episode when withdrawing and entering again."""
    b=_b();key=POLICY['D2_pending_fact'];old=c['facts'].get(key)
    if old:
        owner=_f()._anchor(a,old['receipt_id']);original=owner['payload']['receipt'];pending=old.get('pending')
        b._need(type(pending) is dict and pending in original['result'].get('pending_encounters',[]),
            'OBSERVATORY_SOURCE_INVALID','原D2待处理威胁的第一份来源不完整。')
        receipt['reused_D2_pending']=deepcopy(pending)
        receipt['D2_episode_source']={'event_id':owner['event_id'],'receipt_id':old['receipt_id']}
        receipt['source_event_ids']=sorted(set([*receipt['source_event_ids'],owner['event_id']]))
        result['pending_encounters']=[deepcopy(pending)]
    else:
        b._need(len(result['pending_encounters'])==1,'OBSERVATORY_SOURCE_INVALID','D2初始到达须有唯一精确来源组。')
        _f()._set(c,key,receipt['receipt_id'],39,pending=deepcopy(result['pending_encounters'][0]))
        effects['facts'][key]=deepcopy(c['facts'][key])
        receipt['changed_fact_ids']=sorted(set([*receipt['changed_fact_ids'],key]))

def validate_D2_arrival(a,receipt):
    if receipt.get('reused_D2_pending') is None:return
    b=_b();d=receipt['reused_D2_pending'];ref=receipt.get('D2_episode_source') or {};events=_f()._events(a)
    e=events.get(ref.get('event_id'));original=(e or {}).get('payload',{}).get('receipt') or {};current=_f()._anchor(a,receipt['receipt_id'])
    b._need(receipt['result'].get('room_id')=='room.D2' and type(d) is dict and d.get('encounter_id')==POLICY['D2_encounter_id']
        and e is not None and e['seq']<current['seq'] and original.get('receipt_id')==ref.get('receipt_id')
        and d in original.get('result',{}).get('pending_encounters',[]) and ref['event_id'] in receipt['source_event_ids']
        and ((original.get('effects') or {}).get('facts',{}).get(POLICY['D2_pending_fact']) or {}).get('pending')==d,
        'OBSERVATORY_SOURCE_INVALID','重返D2必须复用原威胁及第一份实际到达来源，不能重造或改名刷安全。')

def _assisted_workers(c,a):
    """Other party members who explicitly registered consent for the rubble."""
    party={p.actor_id for p in a.party}
    rows=[]
    for key,fact in c['facts'].items():
        if not key.startswith('assist.observatory.rubble.') or type(fact) is not dict:
            continue
        if fact.get('scene_id') != a.scene_id:
            continue
        if fact.get('target_id') != 'object.observatory.rubble':
            continue
        if fact.get('status') != 'authorized':
            continue
        actor_id=fact.get('actor_id') or key.rsplit('.',1)[-1]
        key_actor = key[len('assist.observatory.rubble.'):]
        if actor_id != key_actor:
            continue
        if actor_id in party and actor_id != a.actor_id:
            rows.append(actor_id)
    return sorted(set(rows))


def _operation(a,intent,origin):
    b=_b();action,target,p=intent['action_id'],intent['target_id'],intent['parameters']
    seconds=6;room=origin;nodes=[]
    if action in ('object.insert','object.remove'):
        from .catalog import OBJECTS
        b._need(target in KEY_GROUPS,'PLAY_TARGET','这里不是已核定的原钥匙桥锚。')
        room=OBJECTS[target]['room_id'];b._need(origin==room,'OBJECT_NOT_VISIBLE','只能在钥匙实际所在端点取放，不能隔桥遥取。')
        source=OBJECTS[target]['source']
    elif action=='object.rotate':
        from .catalog import OBJECTS
        b._need(target in OBJECTS and target in {f'object.D5.statue.{n}' for n in range(1,5)} and origin=='room.D5','OBJECT_NOT_VISIBLE','先到实际观星塔的学者像前。')
        b._need(p['direction'] in b._DIRECTIONS,'PLAY_PARAMETERS','只选择已返回的明确地板目标方向。')
        source=OBJECTS[target]['source']
    elif action=='device.lift':
        from .traversal import ROUTES
        route=ROUTES.get((origin,target))
        b._need(route is not None and route['gate']=='pulley_lift','DEVICE_LOCATION_REQUIRED','只能在升降装置实际一端明确上下，不能跨房间调用。')
        return deepcopy(route)
    elif action=='object.clear':
        from .catalog import OBJECTS
        b._need(target=='object.observatory.rubble' and origin=='spot.observatory.cavein','RUBBLE_ACCESS_REQUIRED','先沿真实攀行或海面路径到达塌口，营地远眺不提供直接位置。')
        mode=p['mode'];b._need(mode in ('solo','solo_quiet','assisted','assisted_quiet'),'PLAY_PARAMETERS','只选择独自、明确协助或相应静音方式。')
        base=POLICY['solo_clear_seconds'] if mode in ('solo','solo_quiet') else POLICY['assisted_clear_seconds']
        seconds=base*(POLICY['quiet_multiplier'] if mode in ('solo_quiet','assisted_quiet') else 1)
        source=OBJECTS[target]['source']
    elif action=='object.assist_clear':
        from .catalog import OBJECTS
        b._need(target=='object.observatory.rubble' and origin=='spot.observatory.cavein',
            'RUBBLE_ACCESS_REQUIRED','先到达实际塌口，再明确登记协助清理。')
        # A short explicit-consent step; the 30/15/6-minute work itself stays
        # on the separate object.clear action.
        seconds=6
        source=OBJECTS[target]['source']
    else:
        b._need(False,'PLAY_ACTION','这项观星所操作尚未接入。')
    return {'id':'obs.'+action+'.'+target+('.'+p['mode'] if action=='object.clear' else ''),'from':room,'to':room,
        'location_id':'clifftop','duration_seconds':seconds,'source':deepcopy(source),'kind':'source_duration' if action=='object.clear' else 'author_default',
        'path_nodes':nodes,'gate':'fixed_operation','mode':'interaction','arrival_encounter':None,'block_code':None}

def _apply(work,c,a,intent,rid):
    b=_b();f=_f();action,target,p=intent['action_id'],intent['target_id'],intent['parameters']
    if action in ('object.insert','object.remove'):
        b._object(c,a,target)
        b._need(target in c['observed'],'OBJECT_NOT_OBSERVED','先查看当前实际桥锚。')
        if action=='object.insert':
            b._need(target not in c['installed'],'OBJECT_ALREADY_APPLIED','这里已经插着原钥匙，不会发第二枚或再次开启。')
            iid,inst=b._owned(c,work,'月光石钥匙',p['instance_id'])
            b._need(not any(x.get('instance_id')==iid for x in c['installed'].values()),'ITEM_INSTANCE_REQUIRED','同一钥匙已在另一处，不能复制开启两桥。')
            b._change_item(work,'月光石钥匙',-1);inst.update(state='installed',used_receipt_id=rid,place_id=target)
            c['installed'][target]={'instance_id':iid,'receipt_id':rid}
            return {'kind':'bridge_opened','object_id':target,'instance_id':iid,'bridge_group':KEY_GROUPS[target]}
        iid=(c['installed'].get(target) or {}).get('instance_id');inst=c['instances'].get(iid)
        b._need(inst is not None and inst.get('state')=='installed' and inst.get('place_id')==target,'ITEM_INSTANCE_REQUIRED','这里没有本局已插入的原钥匙。')
        inst.update(state='held',used_receipt_id=rid,place_id=None);del c['installed'][target];b._change_item(work,'月光石钥匙',1)
        return {'kind':'bridge_closed','object_id':target,'instance_id':iid,'bridge_group':KEY_GROUPS[target]}
    if action=='device.lift':
        from .traversal import _movement
        cap=f._cap(work,a);refs=_movement(work,a,'walk')
        b._need(len(a.party)==2 and {p.name for p in a.party}=={'Ada','Leon'},'LIFT_PARTY_SCOPE','本版升降仅采用当前两名中型PC及个人装备，其他队伍或重物需实际载荷方案。')
        return {'kind':'lift_used','operator_actor_id':a.actor_id,'passenger_actor_ids':[p.actor_id for p in a.party],
            'operator_capability_fingerprint':cap['evidence_fingerprint'],'movement_evidence_fingerprints':refs,
            'source_rise_ft':15,'capacity_kind':'author_default_current_two_PC_not_source_rating','automatic_companion_operator':False}
    if action=='object.rotate':
        b._object(c,a,target);b._need(target in c['observed'],'OBJECT_NOT_OBSERVED','先查看实际学者像。')
        b._need('observatory_safe_interaction' in c['facts'],'CHECK_RESULT_REQUIRED','尚无实际潜行或蓝龙已处理后的安全交互来源；北/东像静音须真实DC14潜行，不能由按钮报成功。')
        b._need((c['statues'].get(target) or {}).get('direction')!=p['direction'],'STATUE_ALREADY_ORIENTED','这尊像已经指向该目标区，不再次耗时转动。')
        c['statues'][target]={'direction':p['direction'],'receipt_id':rid}
        aligned=all((c['statues'].get(f'object.D5.statue.{n}') or {}).get('direction')=='southeast' for n in range(1,5))
        if aligned:f._set(c,'secret_stair_open',rid,42,target_semantics='southeast_floor_constellation_sector')
        else:c['facts'].pop('secret_stair_open',None)
        return {'kind':'statue_turned','object_id':target,'direction':p['direction'],'passage_open':aligned,'orientation_semantics':'floor_target_sector'}
    if action=='object.assist_clear':
        b._object(c,a,target);b._need(target in c['observed'],'OBJECT_NOT_OBSERVED','先查看眼前实际碎石。')
        b._need('observatory.rubble_cleared' not in c['facts'],'RUBBLE_ALREADY_CLEARED','这处碎石已经清通，不再登记协助。')
        key='assist.observatory.rubble.'+a.actor_id
        b._need(key not in c['facts'],'ASSISTANCE_ALREADY_REGISTERED','这位人物已经明确登记协助清理。')
        position=c['position'];refs=[]
        if position and position.get('receipt_id')!=rid:
            refs.append(f._anchor(a,position['receipt_id'])['event_id'])
        f._set(c,key,rid,43,refs,target_id=target,actor_id=a.actor_id,scene_id=a.scene_id,status='authorized')
        return {'kind':'assist_clear_authorized','target_id':target,'actor_id':a.actor_id,
            'assistance_fact_id':key,'work_started':False}
    if action=='object.clear':
        b._object(c,a,target);b._need(target in c['observed'],'OBJECT_NOT_OBSERVED','先查看眼前实际碎石。')
        b._need('observatory.rubble_cleared' not in c['facts'],'RUBBLE_ALREADY_CLEARED','这处碎石已由原请求清通，不再次搬运或耗时。')
        mode=p['mode']
        assistants=_assisted_workers(c,a) if mode in ('assisted','assisted_quiet') else []
        if mode in ('assisted','assisted_quiet'):
            b._need(len(assistants)==1,'ASSISTANCE_SOURCE_REQUIRED',
                '需要另一名队员先在实际塌口明确登记协助；五人6分钟分支保留为来源资料，本版两人队只执行15分钟。')
        if mode in ('solo_quiet','assisted_quiet'):
            b._need('observatory_safe_interaction' in c['facts'],'CHECK_RESULT_REQUIRED','静音清理需要实际DC14潜行结果，当前world check producer尚未接入。')
        position=c['position'];refs=[]
        if position and position.get('receipt_id')!=rid:
            refs.append(f._anchor(a,position['receipt_id'])['event_id'])
        worker_ids=[a.actor_id]+assistants
        minutes=30 if mode in ('solo','solo_quiet') else 15
        f._set(c,'observatory.rubble_cleared',rid,43,refs,worker_actor_ids=worker_ids,work_mode=mode,
            source_character_minutes=minutes,companion_assistance_used=bool(assistants),
            assistance_fact_ids=['assist.observatory.rubble.'+x for x in assistants])
        if 'observatory_safe_interaction' not in c['facts']:
            f._set(c,'pending.observatory.noise',rid,43,refs,pending_id='obs-noise-'+b._sha([a.game_id,a.branch_id,rid])[:24],
                status='actual_NPC_sleep_result_required',location_id='clifftop',room_id='room.D5',
                subject='Sparkrender',kind='world_consequence',block_code='NPC_NOISE_RESULT_REQUIRED',
                detail='普通清墙的噪声已发生，蓝龙的实际睡眠/惊醒来源尚需接入；没有把它当已安全或直接开战。')
        return {'kind':'rubble_cleared','worker_actor_ids':worker_ids,'work_mode':mode,
            'companion_assistance_used':bool(assistants),'assistance_fact_ids':['assist.observatory.rubble.'+x for x in assistants],
            'source_character_minutes':minutes,
            'quiet_actual_check_applied':False,'noise_kind':'ordinary_work' if mode in ('solo','assisted') else 'quiet_work_after_actual_threat_resolved',
            'library_entered':False,'awakening_consequence_status':'actual_sleeping_NPC_source_required' if 'observatory_safe_interaction' not in c['facts'] else 'threat_already_resolved'}
    b._need(False,'PLAY_ACTION','这项后果尚未接入。')

def propose(state,a,intent,c):
    from .owned_time import room_source,append_room_clock
    b=_b();f=_f();b._writable(state,a);f.require_safe(c,a,state)
    b._need(a.location_id=='clifftop','PLAY_LOCATION','该固定装置不在当前地点。')
    b._need(len(c['requests'])<4096,'PLAY_LEDGER_FULL','原玩法记录已达首版容量。')
    if intent['action_id']=='npc.retrieve_key':
        b._need(intent['target_id'] in ('npc.mek','npc.minn'),'PLAY_TARGET','这里只有已给定的翼狗头人取钥支路。')
        b._need(False,'NPC_FRIENDLY_SOURCE_REQUIRED','需要实际已知、存活且友好的翼狗头人与明确原钥匙交付来源；允许谈话或能飞不等同友好。')
    f._cap(state,a)
    origin=b._room(c,a);route=_operation(a,intent,origin);rid=intent['request_id'];identity=b._sha(intent)
    receipt_id='spr-'+b._sha([a.game_id,a.branch_id,rid,identity])[:32]
    previous=deepcopy(c)
    # All effects remain local until the one Host commit, including time.
    work=deepcopy(state);result=_apply(work,c,a,intent,receipt_id)
    src=room_source(a,rid,receipt_id,route,action_id=intent['action_id']);cp=append_room_clock(work,a,src);work=cp['state']
    c['schema']=b.SCHEMA;c['position']={'location_id':a.location_id,'scene_id':a.scene_id,'room_id':route['to'],'receipt_id':receipt_id}
    for room in (route['from'],route['to']):
        if room not in c['visited_rooms']:c['visited_rooms'].append(room)
    result.update({'from':route['from'],'room_id':route['to'],'route_id':route['id'],'source':deepcopy(route['source']),
        'path_nodes':deepcopy(route['path_nodes']),'duration_seconds':route['duration_seconds'],'time_kind':route['kind'],
        'clock_after':deepcopy(cp['result']['clock_after']),'pending_encounters':[]})
    effects={group:{k:deepcopy(v) for k,v in c[group].items() if previous[group].get(k)!=v} for group in ('facts','observed','quests','instances','claims','statues','installed')}
    effects.update(position=deepcopy(c['position']),visited_added=[r for r in c['visited_rooms'] if r not in previous['visited_rooms']],
        removed_facts=[k for k in previous['facts'] if k not in c['facts']],removed_installed=[k for k in previous['installed'] if k not in c['installed']])
    receipt={'schema':'stormwreck-play-receipt/6','producer_policy_sha256':f.POLICY_SHA256,'receipt_id':receipt_id,
        'game_id':a.game_id,'branch_id':a.branch_id,'request_id':rid,'intent_sha256':identity,'catalog_sha256':b.CATALOG_SHA256,
        'source_revision':a.revision,'scene_id':a.scene_id,'location_id':a.location_id,'actor_id':a.actor_id,
        'action_id':intent['action_id'],'target_id':intent['target_id'],'intent':deepcopy(intent),'source_event_ids':f.source_events(c,a,intent,receipt_id),
        'effects':effects,'changed_fact_ids':sorted(set(c['facts'])-set(previous['facts'])),'result':deepcopy(result),
        'traversal_policy_sha256':CURRENT_SHA256,'time_source':asdict(src)}
    if intent['action_id']=='device.lift' and route['to']=='room.D2':
        from .traversal import _room_arrival
        result['pending_encounters']=_room_arrival(receipt,route)
        attach_D2_arrival(c,a,receipt,result,effects)
        receipt['result']=deepcopy(result)
    c['requests'][rid]={'intent_sha256':identity,'receipt':deepcopy(receipt)};work[b.KEY]=c
    draft={'type':'engine.play','source':'engine','payload_v':1,'causation_id':None,'call_id':None,
        'payload':{'schema':b.SCHEMA,'receipt_id':receipt_id,'receipt_sha256':b._sha(receipt),'receipt':deepcopy(receipt)}}
    return {'ok':True,'state':work,'drafts':[draft,*cp['drafts']],'receipt':receipt,'result':result,'replayed':False}

def validate_saved(a,receipt):
    b=_b();intent=receipt['intent'];origin=receipt['result'].get('from');route=_operation(a,intent,origin);src=receipt.get('time_source') or {};result=receipt['result']
    b._need(receipt.get('traversal_policy_sha256')==CURRENT_SHA256 and src.get('kind')=='stormwreck.room_operation/3'
        and src.get('action_id')==intent['action_id'] and src.get('traversal_policy_sha256')==CURRENT_SHA256
        and src.get('route_id')==route['id'] and src.get('from_room_id')==route['from'] and src.get('to_room_id')==route['to']
        and src.get('duration_seconds')==result.get('duration_seconds')==route['duration_seconds']
        and src.get('request_id')==receipt['request_id'] and src.get('owner_receipt_id')==receipt['receipt_id']
        and result.get('route_id')==route['id'] and result.get('source')==route['source'] and result.get('path_nodes')==route['path_nodes']
        and result.get('time_kind')==route['kind'],'OBSERVATORY_SOURCE_INVALID','原观星所固定操作、时间或来源被改写。')
    if intent['action_id']=='device.lift':
        b._need(result.get('operator_actor_id')==receipt['actor_id'] and result.get('automatic_companion_operator') is False
            and type(result.get('passenger_actor_ids')) is list and len(result['passenger_actor_ids'])==2,
            'OBSERVATORY_SOURCE_INVALID','升降原操作者与已采用乘员范围不一致。')
    if intent['action_id']=='object.assist_clear':
        b._need(result.get('actor_id')==receipt['actor_id'] and result.get('work_started') is False
            and type(result.get('assistance_fact_id')) is str and result['assistance_fact_id'].startswith('assist.observatory.rubble.'),
            'OBSERVATORY_SOURCE_INVALID','协助登记必须只登记本次明确同意的队员，不开始工作。')
    if intent['action_id']=='object.clear':
        mode=intent['parameters']['mode'];workers=result.get('worker_actor_ids')
        if mode in ('assisted','assisted_quiet'):
            b._need(type(workers) is list and len(workers)==2 and workers[0]==receipt['actor_id']
                and workers[1]!=receipt['actor_id'] and workers[1] in {p.actor_id for p in a.party}
                and result.get('companion_assistance_used') is True
                and type(result.get('assistance_fact_ids')) is list and len(result['assistance_fact_ids'])==1
                and result['assistance_fact_ids'][0]=='assist.observatory.rubble.'+workers[1]
                and result.get('work_mode')==mode and result.get('source_character_minutes')==15,
                'OBSERVATORY_SOURCE_INVALID','协助清理需要一名已明确登记的其他队员、正确工作方式和15分钟来源。')
        else:
            b._need(workers==[receipt['actor_id']] and result.get('companion_assistance_used') is False
                and result.get('work_mode')==mode and result.get('source_character_minutes')==30,
                'OBSERVATORY_SOURCE_INVALID','独自清理不能被改写成有协助，也不能改写工作方式或30分钟来源。')
    if intent['action_id']=='device.lift':
        from .traversal import _room_arrival
        b._need(result.get('pending_encounters')==_room_arrival(receipt,route),'OBSERVATORY_SOURCE_INVALID','升降到达来源被改写。')
        validate_D2_arrival(a,receipt)
    from .owned_time import validate_room_source
    validate_room_source(a,receipt)
