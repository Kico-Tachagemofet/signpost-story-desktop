"""Zero-additional-time module consequences of one actual C/B proposal pair."""
from copy import deepcopy
from service.combat_rules.validator import fingerprint
from . import world_operation_time as wt

def _b():
    from . import service
    return service

def validate_completion(state,a,*,mechanical,clock_proposal,world_proposal):
    """Read the actual unsaved pair. This does not make drafts durable sources."""
    b=_b()
    b._need(type(clock_proposal) is dict and clock_proposal.get('replayed') is False
        and clock_proposal.get('continuation_authorized') is True and type(clock_proposal.get('receipt')) is dict,
        'WORLD_OPERATION_COMPLETION','需要本次实际C结果对应的新B钟提议，原回执不能续做后果。')
    clock=clock_proposal['receipt'];m=wt._mechanical(mechanical,clock.get('world_operation_policy_sha256'));s=wt.owner_binding(clock.get('owned_source'))
    wt._validate_mechanical(state,a,s,m,clock.get('world_operation_policy_sha256'))
    b._need(clock_proposal.get('owner_binding')==s and s['request_id']==clock.get('request_id')
        and clock.get('source_revision')==a.revision and clock.get('clock_before')==state.get('world_clock')
        and clock.get('clock_after')==(clock_proposal.get('state') or {}).get('world_clock')
        and clock['duration_seconds']==m['duration_seconds'],'WORLD_OPERATION_COMPLETION','本次钟原件、修订与实际机械耗时不一致。')
    b._need(type(world_proposal) is dict and world_proposal.get('replayed') is False
        and world_proposal.get('continuation_authorized') is True and type(world_proposal.get('state')) is dict
        and type(world_proposal.get('receipt')) is dict,'WORLD_OPERATION_COMPLETION','需要同次真实C完成提议，不能用成功字样或旧结果代替。')
    work=world_proposal['state'];receipt=world_proposal['receipt'];world=work.get('common_world');before=state.get('common_world')
    b._need(type(world) is dict and type(before) is dict and receipt.get('contract_version')=='common-world-receipt/2'
        and receipt.get('operation')=='operation' and receipt.get('request_id')==s['request_id'] and receipt.get('scope')==m['scope']
        and receipt.get('source')=={'before_world_fingerprint':fingerprint(before),'clock_receipt':clock,'mechanical':m},
        'WORLD_OPERATION_COMPLETION','C完成原件必须包含同一次完整机械提议与B钟，不能交换其他人的结果。')
    b._need(work.get('party')==m['after_party'] and work.get('world_clock')==clock['clock_after']
        and work.get('combat_runtime')==state.get('combat_runtime')
        and world.get('revision')==before.get('revision')+1 and world.get('receipts')==before.get('receipts')+[receipt]
        and world.get('effects')==m['after_effects'] and world.get('baseline_conditions')==m['after_baseline_conditions']
        and world.get('spatial')==m['after_spatial'] and world.get('settled_clock_seconds')==clock['clock_after']['seconds'],
        'WORLD_OPERATION_COMPLETION','C完成后的当前party、效果、空间、原record和唯一钟不符合原提议。')
    if m['contract_version']=='common-world-mechanical/2':
        b._need(world.get('scene_source')==m['after_scene_source'],'WORLD_OPERATION_COMPLETION','场景中非party的同实例状态须与C完成原件一同保存。')
    expected=deepcopy(state);expected.update(party=deepcopy(work['party']),common_world=deepcopy(world),world_clock=deepcopy(work['world_clock']))
    from .journey import KEY
    expected[KEY]=deepcopy(clock_proposal['state'][KEY])
    b._need(work==expected,'WORLD_OPERATION_COMPLETION','机械完成提议改动了该动作以外的玩法原件。')
    drafts=world_proposal.get('drafts')
    b._need(type(drafts) is list and len(drafts)==1 and drafts[0].get('type')=='world.runtime'
        and drafts[0].get('source')=='engine' and (drafts[0].get('payload') or {}).get('kind')=='world_operation'
        and drafts[0]['payload'].get('receipt')==receipt and drafts[0]['payload'].get('mechanical_proposal')==m
        and drafts[0]['payload'].get('clock_binding')==s,'WORLD_OPERATION_COMPLETION','世界动作草稿须与实际机械及钟逐值配对；草稿本身不冒称已耐久。')
    return {'mechanical':m,'clock':clock,'world_receipt':receipt,'state':deepcopy(work)}

def propose_world_operation_consequence(state,a,*,mechanical,clock_proposal,world_proposal,module_permission=None):
    """All resource math stays in C; this API returns only additional B drafts."""
    actual=validate_completion(state,a,mechanical=mechanical,clock_proposal=clock_proposal,world_proposal=world_proposal)
    m=actual['mechanical']
    if m['operation_key']!='check':
        _b()._need(module_permission is None,'MODULE_PERMISSION_UNEXPECTED','普通施法、休息或起身无需模组检查权限原件。')
        return {'ok':True,'state':actual['state'],'drafts':[],'result':{'kind':'no_fixed_module_consequence','additional_seconds':0},'replayed':False}
    from .module_checks import read_result
    checked=read_result(state,a,m,module_permission)
    return _propose_check(state,a,actual,checked)

def _set(c,a,name,rid,uid,evidence,*,personal=False,**extra):
    from .consequences import _set as fixed_set
    key=name
    if personal:
        from .module_operations import knowledge_key
        key=knowledge_key(a.actor_id,name)
        extra={**extra,'actor_id':a.actor_id,'knowledge_key':name}
    fixed_set(c,key,rid,uid,evidence,**extra)
    return key

def _apply_check(c,a,checked,rid,refs):
    """Fixed domain consequences only; numeric/mechanical outcome is C-owned."""
    b=_b();m=checked['mechanical'];p=checked['permission'];row=checked['row'];out=checked['result'];checks=checked['checks']
    key=m['source_key'];main=checks.get('main')
    b._need(main is not None and main['actor_id']==a.actor_id and main['dc']==row['dc'],
        'MODULE_CHECK_RESULT','本条单人固定后果需要同人物、同原DC的main结果。')
    success=main['success'];changed=[];finding=None;quantity_dice=None;quantity_status=None
    extra={'world_owner_receipt_id':m['transaction_id'],'world_owner_result_fingerprint':fingerprint(m)}
    if key=='check.stormwreck.C4.force_door':
        sr=out['spatial_resolution'];space=(m.get('after_spatial') or {})
        if ((m.get('source_evidence') or {}).get('spatial_plan') or {}).get('profile_id')=='layered_2d.v1' or space.get('profile_id')=='layered_2d.v1':
            b._need(sr['kind']=='door_state' and sr['map_door_id'] is not None
                and sr['after_spatial_fingerprint']==fingerprint(m['after_spatial'])
                and (not success or sr['after_state']=='open'),
                'MODULE_CHECK_SPATIAL_SOURCE','原生地图的门态须与实际C空间一同改变。')
        else:
            b._need(sr['kind']=='not_instantiated' and all(sr[k] is None for k in sr if k not in ('kind','object_id')),
                'MODULE_CHECK_SPATIAL_SOURCE','逻辑房间后果不伪造地图门或XY。')
        if success:changed.append(_set(c,a,'door.C4.unbarred',rid,row['source']['uid'],refs,**extra))
    elif key in ('check.stormwreck.D4.journal.pick_lock','check.stormwreck.D4.journal.break_lock'):
        facts={r['fact_id']:r['value'] for r in p['requirements']['facts']}
        armed=not facts['D4.rune_disarmed'];was_open=facts['D4.journal_open']
        b._need(not was_open,'JOURNAL_ALREADY_OPEN','已打开的原日志不再当作新开启尝试。')
        should_poison=success and armed
        b._need(bool(out['hp_changes'])==should_poison
            and all(r['damage_type']=='poison' and r['actor_id']==a.actor_id and bool(r['roll_refs']) for r in out['hp_changes']),
            'MODULE_CHECK_TRAP_SOURCE','只有实际新开启且符文仍有效才触发同次毒气；失败或已拆除不会凭source键下毒。')
        if success:changed.append(_set(c,a,'D4.journal_open',rid,41,refs,**extra))
    elif key=='check.stormwreck.D4.journal.disarm':
        b._need(main['method']=='manual' and bool(out['tool_uses']),'MODULE_CHECK_TOOL_SOURCE','刮除只消费实际锐物操作，不编造检定或工具。')
        if success:changed.append(_set(c,a,'D4.rune_disarmed',rid,41,refs,**extra))
    elif key=='check.stormwreck.D6.treasure.search':
        if success:
            from .module_objects import POLICY,ROWS
            remaining=[oid for oid in POLICY['ordinary_D6_search_order'] if 'D6.treasure.located.'+oid not in c['facts']]
            b._need(bool(remaining),'MODULE_TREASURE_EXHAUSTED','这两件固定物件已各自找到；不再生成另一份。')
            finding=remaining[0];spec=ROWS[finding]
            changed.append(_set(c,a,'D6.treasure.located.'+finding,rid,43,refs,object_id=finding,**extra))
            changed.append(_set(c,a,spec['knowledge_key'],rid,43,refs,personal=True,object_id=finding,**extra))
    elif key in ('check.stormwreck.B2.heart_caps.nature','check.stormwreck.B2.heart_caps.survival'):
        if success:
            quantity_dice,quantity_status='1d6','actual_dice_required'
            changed.append(_set(c,a,'B2.heart_caps_found',rid,24,refs,method=key,**extra))
            # The source gives 1d6; B must not roll it. The pending fact makes
            # the missing actual die explicit instead of inventing a quantity.
            changed.append(_set(c,a,'B2.heart_caps_quantity_pending',rid,24,refs,
                dice='1d6',status='actual_dice_required',source_key=key,**extra))
    elif key=='check.stormwreck.C3.wheel':
        if success:
            changed.append(_set(c,a,'ship.wheel_caught',rid,31,refs,source_key=key,**extra))
        else:
            changed.append(_set(c,a,'ship.wheel_dropped',rid,31,refs,source_key=key,**extra))
            changed.append(_set(c,a,'ship.c4_alerted',rid,31,refs,alert_source='wheel_drop',source_key=key,**extra))
    else:
        names={'check.stormwreck.D4.journal.rune':'knowledge.D4.rune_seen',
            'check.stormwreck.D4.journal.analyze':'knowledge.D4.disarm_known',
            'check.stormwreck.D4.cache.search':'knowledge.D4.cache_found',
            'check.stormwreck.D5.constellation.search':'knowledge.D5.constellation_found',
            'check.stormwreck.D5.statue.grooves':'knowledge.D5.turning_bases'}
        b._need(key in names,'MODULE_COUPLED_CHECK_REQUIRED','潜行／转像复合后果需要其实际参与者与朝向端口，本条不把main布尔替代整组。')
        if success:changed.append(_set(c,a,names[key],rid,row['source']['uid'],refs,personal=True,**extra))
    return {'kind':'fixed_check_consequence','source_key':key,'success':success,'changed_fact_ids':changed,
        'found_object_id':finding,'quantity_dice':quantity_dice,'quantity_status':quantity_status,
        'discovery_is_taking':False,'additional_seconds':0}

def _propose_check(state,a,actual,checked):
    b=_b();c=b._core(state,a);previous=deepcopy(c);m=checked['mechanical'];clock=actual['clock'];world=actual['world_receipt'];rid=clock['request_id']
    b._need(rid not in c['requests'] and len(c['requests'])<4096,'PLAY_REQUEST_CONFLICT','本次固定后果需要一个未占用的真实Host请求。')
    intent={'request_id':rid,'action_id':'world.check.apply','target_id':m['source_key'],'parameters':{'owner_request_id':m['request_id']}}
    identity=b._sha(intent);receipt_id='spr-'+b._sha([a.game_id,a.branch_id,rid,identity])[:32]
    refs=[r['source_event_id'] for r in checked['permission']['requirements']['facts'] if r['source_event_id'] is not None]
    result=_apply_check(c,a,checked,receipt_id,refs)
    room=b._room(c,a);c['position']={'location_id':a.location_id,'scene_id':a.scene_id,'room_id':room,'receipt_id':receipt_id}
    if room and room not in c['visited_rooms']:c['visited_rooms'].append(room)
    c['schema']=b.SCHEMA
    groups=('facts','observed','quests','instances','claims','statues','installed')
    effects={g:{k:deepcopy(v) for k,v in c[g].items() if previous[g].get(k)!=v} for g in groups}
    effects.update(position=deepcopy(c['position']),visited_added=[r for r in c['visited_rooms'] if r not in previous['visited_rooms']],
        removed_facts=[],removed_installed=[])
    source={'schema':'stormwreck-module-check-source/1','source_policy_sha256':clock['world_operation_policy_sha256'],
        'owner_request_id':m['request_id'],'owner_receipt_id':m['transaction_id'],'owner_result_fingerprint':fingerprint(m),
        'clock_receipt_id':clock['receipt_id'],'world_receipt_id':world['receipt_id'],'world_result_fingerprint':fingerprint(world),
        'module_permission':deepcopy(checked['permission'])}
    from .consequences import POLICY_SHA256
    from .module_objects import POLICY_SHA256 as objects_sha
    receipt={'schema':'stormwreck-play-receipt/6','producer_policy_sha256':POLICY_SHA256,'module_object_policy_sha256':objects_sha,
        'receipt_id':receipt_id,'game_id':a.game_id,'branch_id':a.branch_id,'request_id':rid,'intent_sha256':identity,
        'catalog_sha256':b.CATALOG_SHA256,'source_revision':a.revision,'scene_id':a.scene_id,'location_id':a.location_id,'actor_id':a.actor_id,
        'action_id':'world.check.apply','target_id':m['source_key'],'intent':intent,'source_event_ids':sorted(set(refs)),
        'effects':effects,'changed_fact_ids':result['changed_fact_ids'],'result':result,'world_operation_source':source}
    c['requests'][rid]={'intent_sha256':identity,'receipt':deepcopy(receipt)}
    work=deepcopy(actual['state']);work[b.KEY]=c
    draft={'type':'engine.play','source':'engine','payload_v':1,'causation_id':None,'call_id':None,
        'payload':{'schema':b.SCHEMA,'receipt_id':receipt_id,'receipt_sha256':b._sha(receipt),'receipt':deepcopy(receipt)}}
    return {'ok':True,'state':work,'drafts':[draft],'receipt':receipt,'result':result,'replayed':False,'additional_seconds':0}

def validate_saved_check(a,receipt):
    b=_b();source=receipt.get('world_operation_source')
    fields=set('schema source_policy_sha256 owner_request_id owner_receipt_id owner_result_fingerprint clock_receipt_id world_receipt_id world_result_fingerprint module_permission'.split())
    b._need(type(source) is dict and set(source)==fields and source['schema']=='stormwreck-module-check-source/1'
        and source['source_policy_sha256'] in wt.POLICIES,'MODULE_CHECK_SOURCE','固定检查后果缺少明确的原C／B来源。')
    events=[e for e in a.effective_events if type(e) is dict and e.get('source')=='engine' and e.get('game_id')==a.game_id]
    owners=[e for e in events if e.get('type')=='world.runtime' and ((e.get('payload') or {}).get('receipt') or {}).get('receipt_id')==source['world_receipt_id']]
    clocks=[e for e in events if e.get('type')=='engine.journey' and (e.get('payload') or {}).get('receipt_id')==source['clock_receipt_id']]
    b._need(len(owners)==len(clocks)==1,'MODULE_CHECK_SOURCE','同次实际世界动作／时钟原信封缺失或不唯一。')
    owner,clock_event=owners[0],clocks[0];payload=owner.get('payload') or {};m=payload.get('mechanical_proposal');world=payload.get('receipt');clock=clock_event['payload']['receipt']
    b._need(type(m) is dict and fingerprint(m)==source['owner_result_fingerprint'] and m['transaction_id']==source['owner_receipt_id']
        and m['request_id']==source['owner_request_id'] and m['source_key']==receipt['target_id']
        and receipt['actor_id']==m['source_evidence'].get('actor_id')==source['module_permission'].get('actor_id')
        and source['module_permission'].get('source_revision')==receipt['source_revision']
        and source['module_permission'].get('scope')=={'game_id':receipt['game_id'],'branch_id':receipt['branch_id'],'scene_id':receipt['scene_id']}
        and world['source']['mechanical']==m and fingerprint(world)==source['world_result_fingerprint']
        and world['source']['clock_receipt']==clock and payload.get('clock_binding')==clock.get('owned_source')
        and clock.get('world_operation_policy_sha256')==source['source_policy_sha256']==source['module_permission'].get('source_policy_sha256')
        and m['source_evidence'].get('module_permission')==source['module_permission']
        and (clock.get('owned_source') or {}).get('owner_result_fingerprint')==fingerprint(m),
        'MODULE_CHECK_SOURCE','原固定后果未绑定同次完整C机械／世界结果／B钟。')
    b._need(all(e.get('request_id')==receipt['request_id'] and e.get('branch_id')==receipt['branch_id']
        and e.get('scene_id')==receipt['scene_id'] and e.get('engine_revision')==receipt['source_revision']+1 for e in (owner,clock_event)),
        'MODULE_CHECK_SOURCE','原检查三类信封不属于同一真实Host提交。')
