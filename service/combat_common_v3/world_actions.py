"""World owners for the installed kernels, with no initiative or turn grants."""
from copy import deepcopy
from service.combat_rules.validator import fingerprint
from .contracts import need,closed,exact,identity
from . import RUNTIME_VERSION,EXECUTION_PROFILE,actors,effects,capability_rules
from .world_random import Tape
from .world_frames import PendingWorldSave,pending_frame


def plan(party,world,record,pack,scope,command,common,optional,*,context=None):
    from . import world_scenes,world_social
    context=context or world_scenes.context(party,world,record,pack,scope)
    aid=common['actor_id'];actor=context['actors'][aid];unit=party[common['actor_name']]
    need(not effects.incapacitated(actor),'INCAPACITATED','The actual body cannot perform this world action')
    if command['action']!='cast':
        return {**common,**world_social.preflight(context,party,world,aid,command,pack,optional),
            'duration_adoption':'root.world-spells-passives.20261029','disposition':'world'}
    target_keys=set(command)&{'target_id','target_ids','anchor_id'}
    need(len(target_keys)==1,'WORLD_COMMAND','Choose exactly one target form')
    closed(command,{'action','definition_id'}|target_keys|optional|(set(command)&{'slot_level'}),'WORLD_COMMAND')
    did=command['definition_id'];operation=pack.operation(did)
    need(operation in capability_rules.SPELL_OPERATIONS,'WORLD_OPERATION_PENDING','One of the actual installed selected spells required')
    minimum=pack.policy(did)['minimum_slot'];level=command.get('slot_level',minimum)
    need(type(level) is int and minimum<=level<=9 and (minimum!=0 or level==0),'SPELL_SLOT_LEVEL','Exact legal selected spell level required')
    if minimum:need(type(unit.get('slots',{}).get(str(level))) is int and unit['slots'][str(level)]>0,'INSUFFICIENT_RESOURCE','The actual selected slot is empty')
    targets=command.get('target_ids') or [command.get('target_id') or command.get('anchor_id')]
    need(type(targets) is list and targets and all(type(t) is str for t in targets),'WORLD_TARGET','Actual selected target identities required')
    area=operation in ('cloud_daggers','faerie_fire','minor_illusion')
    need(('anchor_id' in target_keys)==area,'AREA_SOURCE_REQUIRED','This selected source spell uses its actual target or fixed anchor form')
    intent={'actor_id':aid,'definition_id':did,'target':{'entity_ids':targets},'choices':{'spell_slot':{'level':level} if minimum else None}}
    facts=capability_rules.spell_facts(context,intent,operation,pack)
    covered=facts['area']['covered_entity_ids'] if area else targets
    harmful=operation not in ('family.restore_hp','minor_illusion')
    foreign=[tid for tid in covered if tid not in context['world_links'] and context['actors'][tid]['body']['hp']>0]
    pending_ids={context['world_scene'].get('actor_pending',{}).get(tid) for tid in foreign}
    need(not harmful or not foreign or len(pending_ids)==1 and None not in pending_ids,
        'WORLD_ENCOUNTER_SOURCE_REQUIRED','This hostile contact needs an actual current encounter source before initiative')
    opening=next(iter(pending_ids)) if harmful and foreign else None
    need(opening is None or opening not in context['world_scene'].get('bound_pending_ids',[]),'WORLD_ENCOUNTER_ALREADY_BOUND','This actual threat is already bound to its original encounter')
    return {**common,'operation_key':'cast','source_key':did,'duration_seconds':0 if opening else 6,
        'costs':[{'kind':'spell_slot','actor_id':aid,'level':level,'amount':1}] if minimum else [],
        'source':{'definition':pack.definition(did),'facts':facts,'actor_source':actor['source'],'intent':intent,
            'operation':operation,'encounter_pending_id':opening},
        'spatial':{'profile_id':context['spatial']['profile_id'],'actor_id':aid,'target_id':targets[0] if not area else None,
            'range':{'within_range':True,'clear':True}},'disposition':'encounter' if opening else 'world',
        'input_mode':'anchor' if area else 'multi_target' if operation=='hold_person' and level>2 else 'single_target',
        'coverage':covered,'opening_pending_id':opening}


def _frame(context,request_id,aid,did,operation,targets,facts,level=None):
    root=identity('common.world.action',[context['scope'],request_id])
    return {'root_action_id':root,'action_id':root,'frame_id':identity('common.world.frame',root),'parent_frame_id':None,
        'intent':{'request_id':request_id,'actor_id':aid,'definition_id':did,'target':{'entity_ids':targets},'choices':{'spell_slot':{'level':level} if level else None}},
        'operation':operation,'facts':facts,'step':'resolve','resolution':{'roll_ids':{},'packets':[],'packet_index':0,
            'attack_result':None,'attack_selection':'single','check_adjustment':0,'reduction':0,'extra_damage':0,'extra_roll_refs':[],
            'critical':False,'save_success':None,'opened_triggers':[]}}


def _receipt(frame,context):
    return {'action_id':frame['root_action_id'],'event_range':{'first_seq':len(context['events'])+1,'last_seq':len(context['events'])},
        'executed_phases':[],'roll_refs':[]}


def spell(context,party,selected,command,pack,provider,request_id):
    from . import selected_spells,source_ports,regions,rule_effects
    info=selected['source'];op=info['operation'];aid=selected['actor_id'];intent=info['intent'];level=command.get('slot_level',pack.policy(command['definition_id'])['minimum_slot'])
    f=_frame(context,request_id,aid,command['definition_id'],op,intent['target']['entity_ids'],info['facts'],level);r=_receipt(f,context)
    if op in ('faerie_fire','hideous_laughter','hold_person','minor_illusion','vicious_mockery'):
        selected_spells.execute(context,r,f,pack,provider)
    elif op=='cloud_daggers':regions.create_cloud(context,r,f,pack,provider)
    else:source_ports.simple(context,r,f,[f],pack,provider)
    for packet in f['resolution']['packets']:rule_effects.commit_packet(context,r,f,packet,provider,pack=pack)
    if op in ('dissonant_whispers','vicious_mockery') and not f['resolution']['save_success']:
        tid=intent['target']['entity_ids'][0];body=context['actors'][tid]['body']
        condition='frightened_frozen' if op=='dissonant_whispers' else 'mockery_disadvantage'
        if body['hp']>0 and ('frightened' if op=='dissonant_whispers' else condition) not in body['condition_immunities']:
            rule_effects.add(context,r,f,tid,op,condition=condition,parameters={},
                expiry={'kind':'turn_boundary','actor_id':tid,'boundary':'end','remaining_count':2 if op=='dissonant_whispers' else 1})
    scene=context['world_scene']['instance_id']
    for raw in context['effects'].values():
        if raw['applied_event_id'] in {e['event_id'] for e in context['events']} and raw.get('recipe_key') in ('minor_illusion','cloud_daggers'):
            raw['parameters']['world_scene_instance_id']=scene
    return {'kind':'spell','definition_id':command['definition_id'],'name':pack.definition(command['definition_id'])['display_name'],
        'operation':op,'actor_id':aid,'target_ids':deepcopy(selected.get('coverage') or intent['target']['entity_ids']),
        'effect_ids':[eid for eid,row in context['effects'].items() if row['status']=='active' and row['source_ref']==command['definition_id']],
        'events':deepcopy(context['events'])}


def _init(party,world,record,pack,scope,request_id,provider,recorded,continuation,costs,kind):
    from .world_scenes import context as scene_context
    retained=world['scene_source'].get('retained_scene_source')
    detached={**world,'scene_source':retained,'spatial':world['scene_source']['retained_spatial']} if retained is not None else world
    actual_scope=detached['scene_source']['scope'];ctx=scene_context(party,detached,record,pack,actual_scope)
    previous=continuation
    if previous is not None:
        from .world_frames import _frame as validate_frame
        validate_frame(previous,pack)
        need(previous['kind']==kind and previous['owner_request_id']==request_id and previous['before_world_fingerprint']==fingerprint(world)
             and previous['before_party_fingerprint']==fingerprint(party) and exact(previous['scope'],scope),
            'WORLD_CONTINUATION_SOURCE','Original world proposal source and owner must remain the same')
    rows=recorded['operation'] if recorded is not None else previous['roll_facts']['operation'] if previous is not None else None
    ctx['_world_tape']=Tape(scope,request_id,provider=provider,recorded=rows,extend=recorded is None and previous is not None)
    ctx['_world_request_id']=request_id;ctx['_world_responses']=deepcopy(previous['responses']) if previous else []
    ctx['_world_used_responses']=[];ctx['_world_continuation']=previous;ctx['_world_costs']=[];ctx['_world_party']=deepcopy(party);ctx['_world_place']=deepcopy(detached['scene_source'])
    return ctx


def _completed_frame(ctx,world,party,pack,scope,request_id,command,kind='operation'):
    from .world_frames import pending_frame,checkpoint
    ctx['_world_pending_window']=None;ctx['_world_pending_stage']='completed'
    frame=pending_frame(ctx,world,party,pack,scope,request_id,command,kind)
    frame['status']='completed';frame['checkpoint']=checkpoint(ctx)
    need(set(ctx['_world_used_responses'])=={r['request_id'] for r in ctx['_world_responses']},'WORLD_RESPONSE_ORPHAN','Every saved response must belong to its actual reached original save')
    return frame


def mechanical(party,world,record,pack,scope,request_id,command,*,provider=None,recorded=None,authority='player',module_permission=None,continuation=None,rest_scene_source=None):
    from .world_operations import preflight,_actor
    from .world_scenes import after_scene
    from . import world_spell_effects as we,world_social,world_selected,world_rules,world_module_checks
    ctx=_init(party,world,record,pack,scope,request_id,provider,recorded,continuation,[], 'operation')
    selected=preflight(party,world,record,pack,scope,command,authority=authority,module_permission=module_permission,_context=ctx)
    need(selected.get('disposition','world')=='world','WORLD_ENCOUNTER_REQUIRED','The actual encounter and initiative must begin before this hostile spell')
    if continuation is not None:need(exact(continuation['command'],command),'WORLD_REQUEST_REUSE','Original world action command cannot change')
    after=ctx['_world_party'];baseline=deepcopy(world['baseline_conditions']);started=world['settled_clock_seconds']
    finished=None if selected['duration_seconds'] is None else started+selected['duration_seconds']
    transaction=identity('common.world_operation',[scope,request_id]);action=command['action'];pending=False;result=None
    if action=='rest':
        from .world_scenes import validate_rest_source
        validate_rest_source(party,world,pack,scope,command,rest_scene_source)
    try:
        if action=='survival_wait':
            from . import world_survival
            world_survival.synchronize(ctx,started,pack,provider,roll_recovery=True)
            duration=world_survival.duration_source(ctx,pack,allow_unrolled=False)
            selected['source']['duration_source']=duration;selected['duration_seconds']=duration['after_seconds']-started
            finished=duration['after_seconds']
        if action=='relocate':
            from .world_relocation import execute as relocate
            result=relocate(ctx,after,selected,pack,provider,request_id,started);finished=started+selected['duration_seconds']
        else:we.tick_context(ctx,finished,pack,provider)
        from .world_scenes import refresh_light
        refresh_light(ctx,finished)
        if action=='cast' and not effects.incapacitated(ctx['actors'][selected['actor_id']]):
            from service.combat_runtime.common import RuntimeRule
            try:selected['source']['facts']=capability_rules.spell_facts(ctx,selected['source']['intent'],selected['source']['operation'],pack)
            except RuntimeRule as exc:result={'kind':'interrupted','reason':exc.code}
        we.write_party(ctx,after)
        if action=='relocate' or result is not None and result.get('kind')=='interrupted':pass
        elif action not in ('rest','survival_wait') and effects.incapacitated(ctx['actors'][selected['actor_id']]):result={'kind':'interrupted','reason':'actor_incapacitated_before_action'}
        else:
            ctx['_world_costs']=deepcopy(selected['costs'])
            if action=='survival_wait':
                from .world_survival import result as survival_result
                result=survival_result(ctx,selected['source']['duration_source'])
            elif action=='cast':
                if selected['costs']:after[selected['actor_name']]['slots'][str(selected['costs'][0]['level'])]-=1
                result=spell(ctx,after,selected,command,pack,provider,request_id)
            elif action in ('rest','bardic_grant','song_of_rest','equip','bardic_roll'):
                active=we.export_context(ctx,pack)
                if action=='rest':
                    rested,summary=world_rules.rest(after,command['kind']);after.clear();after.update(rested)
                    if command['kind']=='long':
                        for name,entry in summary.items():
                            if entry['restored']:
                                aid=after[name]['entity_id'];baseline[aid]={};after[name].pop('concentration',None)
                                for row in active.values():
                                    if row['target_id']==aid and row['recipe_key'] in ('bardic_inspiration','song_of_rest_used'):row['status']='ended'
                    result={'kind':'rest','kind_selected':command['kind'],'actors':summary}
                else:result=world_selected.execute(after,active,selected,command,scope,transaction,pack)
                for name,unit in after.items():
                    aid=unit['entity_id'];body=ctx['actors'][aid]['body'];body['hp']=unit['hp'];body['temp_hp']=unit.get('temp_hp',0)
                    if action=='rest' and command['kind']=='long' and result['actors'][name]['restored']:
                        ctx['actor_origins'][aid]['body']['conditions']=[];body['death'].update(successes=0,failures=0,stable=False)
                we.install_context(ctx,{**world,'effects':active,'settled_clock_seconds':finished},pack)
                if action=='rest' and any(row['restored'] for row in result['actors'].values()):
                    from .world_scenes import apply_rest_return
                    apply_rest_return(ctx,after,world,pack,rest_scene_source)
            elif action=='check':
                unit=after[selected['actor_name']];result=world_module_checks.resolve(unit,selected['module_check'],ctx['_world_tape'])
                active=we.export_context(ctx,pack);result=world_selected.check_bonus(result,active,selected['actor_id'],ctx['_world_tape'])
                we.install_context(ctx,{**world,'effects':active,'settled_clock_seconds':finished},pack)
                if command['source_key'].startswith('check.stormwreck.D4.'):
                    from .world_module_d4 import apply_trap
                    result=apply_trap(ctx,selected['module_check'],result,pack,provider,request_id)
            elif action=='stand':
                from .rule_effects import end
                f={'root_action_id':transaction,'intent':{'request_id':request_id}}
                for eid,row in list(ctx['effects'].items()):
                    if row['target_id']==selected['actor_id'] and row['status']=='active' and row.get('recipe_key')=='survival.prone':end(ctx,None,f,eid,'stood_up')
                baseline[selected['actor_id']]={k:v for k,v in baseline[selected['actor_id']].items() if k not in ('prone','倒伏')}
                ctx['actor_origins'][selected['actor_id']]['body']['conditions']=[c for c in ctx['actor_origins'][selected['actor_id']]['body']['conditions'] if c!='prone']
                effects._refresh_conditions(ctx,selected['actor_id']);result={'kind':'stand','actor_id':selected['actor_id']}
            elif action=='investigate_illusion':
                from .illusions import roll_investigation,investigate
                f=_frame(ctx,request_id,selected['actor_id'],'action.investigate_illusion','investigate_illusion',[],selected['source']);r=_receipt(f,ctx)
                roll_investigation(ctx,r,f,provider,pack=pack);investigate(ctx,r,f,pack)
                result={'kind':'illusion_investigation','effect_id':command['effect_id'],'actor_id':selected['actor_id'],
                    'success':ctx['events'][-1]['payload']['success'],'roll_refs':list(f['resolution']['roll_ids'].values())}
            elif action=='use_item':result=sleep_scroll(ctx,after,selected,command,pack,provider,request_id)
            else:result=world_social.execute(ctx,after,selected,command,pack,ctx['_world_tape'],request_id,started,finished)
        from .world_survival import synchronize
        synchronize(ctx,finished,pack,provider,roll_recovery=True)
    except PendingWorldSave:pending=True
    we.write_party(ctx,after);active=we.export_context(ctx,pack)
    frame=pending_frame(ctx,world,party,pack,scope,request_id,command) if pending else _completed_frame(ctx,world,party,pack,scope,request_id,command)
    if not pending:ctx['_world_tape'].finish()
    evidence={'authority':authority,'actor_id':selected['actor_id'],'rule_source':deepcopy(selected['source']),
        'spatial_plan':deepcopy(selected['spatial']),'duration_adoption':selected['duration_adoption']}
    if rest_scene_source is not None:evidence['rest_scene_source']=deepcopy(rest_scene_source)
    if action=='check':evidence.update(module_permission=selected['module_check']['permission'],module_permission_fingerprint=fingerprint(selected['module_check']['permission']),check=selected['module_check']['check'])
    return {'contract_version':'common-world-mechanical/2','runtime_version':RUNTIME_VERSION,'execution_profile':EXECUTION_PROFILE,
        'content_pin':pack.pin['content_fingerprint'],'scope':deepcopy(scope),'request_id':request_id,'transaction_id':transaction,
        'operation_key':selected['operation_key'],'source_key':selected['source_key'],'before_world_fingerprint':fingerprint(world),
        'before_party_fingerprint':fingerprint(party),'source_evidence':evidence,'duration_seconds':selected['duration_seconds'],
        'command':deepcopy(command),'rolls':{'world_saves':[],'operation':deepcopy(ctx['_world_tape'].rows)},'costs':deepcopy(ctx['_world_costs']),
        'result':result,'after_party':after,'after_effects':active,'after_baseline_conditions':baseline,
        'after_spatial':None if 'retained_scene_source' in world['scene_source'] else deepcopy(ctx['spatial']),
        'status':'pending' if pending else 'completed','frame':frame,
        'after_scene_source':wrap_place(world,after_scene(ctx,ctx['_world_place'],after,pack),ctx['spatial'])}


def wrap_place(world,place,spatial):
    if 'retained_scene_source' not in world['scene_source']:return place
    return {**deepcopy(world['scene_source']),'retained_scene_source':place,'retained_spatial':deepcopy(spatial)}


def sleep_scroll(ctx,party,selected,command,pack,provider,request_id):
    from .world_items import consume
    from .world_passives import fey
    from .state import roll
    from .support_geometry import center_distance
    from . import rule_effects
    aid=selected['actor_id'];source=selected['source'];unit=party[selected['actor_name']]
    debit=consume(unit,pack,command['item_instance_id']);f=_frame(ctx,request_id,aid,'item.scroll.sleep.2014','sleep',[],{})
    receipt=_receipt(f,ctx);value,ref=roll(ctx,receipt,f,'sleep_pool',{'method':'dice','notations':['5d8']},provider,phase='effect_apply')
    remaining=value['total'];route=ctx['spatial']['authority']['route'];center=source['anchor']['offset_u']
    targets=sorted((tid for tid,body in ctx['actors'].items() if body['body']['hp']>0 and not body['body']['death']['dead']
        and center_distance(route['offsets_u'][tid],center,route.get('source_geometry'))<=source['item']['radius_u']+body['body']['physical_template']['radius_u']),key=lambda tid:(ctx['actors'][tid]['body']['hp'],tid))
    outcomes=[]
    for tid in targets:
        actor=ctx['actors'][tid];body=actor['body'];immune=fey(actor) or body['creature_type']=='undead' or 'charmed' in body['condition_immunities']
        if immune:outcomes.append({'target_id':tid,'immune':True,'reason':'fey_magical_sleep' if fey(actor) else 'source_type_or_charm_immunity'});continue
        if 'unconscious' in body['conditions'] or body['hp']>remaining:continue
        remaining-=body['hp'];eid=rule_effects.add(ctx,receipt,f,tid,'sleep',condition='unconscious',parameters={'sleep_pool_roll_ref':ref,'wake_on_damage':True},
            expiry={'kind':'clock','actor_id':None,'boundary':None,'remaining_count':10})
        outcomes.append({'target_id':tid,'immune':False,'effect_id':eid})
    return {'kind':'scroll_cast','spell':'睡眠术','actor_id':aid,'pool':value['total'],'remaining_pool':remaining,'roll_refs':[ref],'targets':outcomes,'consumed':[debit]}


def tick_data(party,world,record,pack,scope,request_id,clock_receipt,*,provider=None,recorded_rolls=None,position_source=None,continuation=None):
    from .world_scenes import after_scene
    from . import world_spell_effects as we
    before=clock_receipt['clock_before']['seconds'];after=clock_receipt['clock_after']['seconds']
    position=None
    if position_source is not None:
        receipt=position_source['receipt']
        position={'kind':position_source['kind'],'participants':deepcopy(position_source['participants']),
            'intent':deepcopy(receipt.get('intent')),'scene_transition':deepcopy(receipt.get('scene_transition')),
            'from':receipt.get('result',{}).get('from'),'room_id':receipt.get('result',{}).get('room_id'),
            'route_id':receipt.get('result',{}).get('route_id'),'receipt_id':receipt['receipt_id']}
    command={'action':'world_tick','before_seconds':before,'after_seconds':after,'position':position}
    recorded={'operation':recorded_rolls,'world_saves':[]} if recorded_rolls is not None else None
    ctx=_init(party,world,record,pack,scope,request_id,provider,recorded,continuation,[],'tick')
    if continuation is not None:need(exact(continuation['command'],command),'WORLD_REQUEST_REUSE','The actual unchanged arrival/time intent is required')
    try:we.tick_context(ctx,after,pack,provider,departing=position_source is not None or 'retained_scene_source' in world['scene_source'])
    except PendingWorldSave:
        return {'status':'pending','pending':pending_frame(ctx,world,party,pack,scope,request_id,command,'tick')}
    we.write_party(ctx,ctx['_world_party']);ctx['_world_tape'].finish()
    from .world_scenes import refresh_light
    refresh_light(ctx,after)
    frame=_completed_frame(ctx,world,party,pack,scope,request_id,command,'tick')
    place=after_scene(ctx,ctx['_world_place'],ctx['_world_party'],pack)
    scene=place['scene'];from .world_scenes import _light
    scene['light']=_light(scene['rule'],after);scene['sunlight']=scene['rule']['sunlight'] and scene['light']=='bright'
    return {'status':'completed','party':ctx['_world_party'],'effects':we.export_context(ctx,pack),'rolls':deepcopy(ctx['_world_tape'].rows),
        'frame':frame,'scene_source':wrap_place(world,place,ctx['spatial']),
        'spatial':None if 'retained_scene_source' in world['scene_source'] else deepcopy(ctx['spatial'])}
