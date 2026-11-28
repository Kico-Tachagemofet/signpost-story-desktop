"""The installed harpy song over actual hearing, source saves and movement."""
from copy import deepcopy
from service.combat_rules.validator import fingerprint
from .contracts import need,exact,identity
from . import effects,rule_effects

ACTIONS={'action.harpy.song':'harpy_song','action.harpy.continue':'harpy_continue',
         'action.harpy.stop':'harpy_stop','action.harpy.forced_move':'move','action.harpy.hook_finish':'start_hooks'}
COMMANDS={'harpy_song':'action.harpy.song','harpy_continue':'action.harpy.continue','harpy_stop':'action.harpy.stop',
          'harpy_forced_move':'action.harpy.forced_move'}
PERMANENT={'kind':'permanent','actor_id':None,'boundary':None,'remaining_count':0}


def compile_definitions(legacy):
    definitions={};policies={}
    for did,op in ACTIONS.items():
        base='action.turn_start_hook' if op=='start_hooks' else 'action.move' if op=='move' else 'action.dash.bonus' if op=='harpy_continue' else 'action.end_turn' if op=='harpy_stop' else 'action.interact.main'
        d=deepcopy(legacy.definition(base));d.pop('rules',None)
        d.update(definition_id=did,display_name={'harpy_song':'诱惑歌声','harpy_continue':'维持诱惑歌声','harpy_stop':'停止歌声','move':'歌声驱使的移动','start_hooks':'结清歌声驱动的实际受阻'}[op],
            timing=['own_turn'],tags=['engine_only'],checks=[],precondition_rule_ids=[],costs=[])
        if op!='move':d['target']={'selection':'self','min_targets':0,'max_targets':0,'area_shapes':[],'spatial_rule_ids':[]}
        else:d['target'].update(selection='entities',min_targets=1,max_targets=1)
        d['status'].update(entry='available',definition='defined',resolver='implemented',verification='isolated')
        d['effects']=[{'effect_id':did,'resolver_id':'common.'+op+'.v2','lifetime_rule_id':'runtime.lifetime.v1','end_rule_ids':['runtime.end.v1']}]
        d['sources'].append({'source_id':'source.common.harpy','kind':'data_correction',
            'reference':'service/combat_common_v3/data/sources/stormwreck_harpy.json','observed_on':'2026-10-29',
            'adopted_revision':'root.world-spells-passives.20261029','acceptance_case_ids':[did],
            'difference_summary':'Finite installed harpy song source; source movement retains the shared real path and budget owner.'})
        p=deepcopy(legacy.policy(base));p.update(operation='spend' if op!='move' else p['operation'],required_capability=None,
            first_attack=False,minimum_slot=0,known_spell_required=False,class_pool=None)
        definitions[did]=d;policies[did]=p
    return definitions,policies,dict(ACTIONS)


def enabled(pack):
    return pack.source_material.get('world_spells_passives',{}).get('features',{}).get('harpy_source_actions') is True


def now(state):
    if state.get('_world_owner'):return state['_world_epoch_seconds']+state['clock']['elapsed_ms']//1000
    carried=state['initial_resource_import']['report'].get('world_import') or {}
    return carried.get('clock_seconds',0)+state['clock']['elapsed_ms']//1000


def song(state,actor_id):
    return next((e for e in state['effects'].values() if e['status']=='active' and e.get('recipe_key')=='harpy_song' and e['target_id']==actor_id),None)


def charm(state,actor_id):
    return next((e for e in state['effects'].values() if e['status']=='active' and e.get('recipe_key')=='harpy_charmed' and e['target_id']==actor_id),None)


def immune(state,actor_id,harpy_id):
    return any(e['status']=='active' and e.get('recipe_key')=='harpy_immunity' and e['target_id']==actor_id
        and e['parameters']['harpy_actor_id']==harpy_id and now(state)<e['parameters']['until_seconds'] for e in state['effects'].values())


def _distance(state,first,second):
    from .support_geometry import center_distance
    route=state['spatial']['authority']['route']
    return center_distance(route['offsets_u'][first],route['offsets_u'][second],route.get('source_geometry',[]))


def eligible(state,source_id,target_id):
    source=state['actors'][source_id];target=state['actors'][target_id]
    return bool(target_id!=source_id and target['body']['hp']>0 and not target['body']['death']['dead']
        and target['body']['creature_type'] in ('humanoid','giant') and 'deafened' not in target['body']['conditions']
        and 'silenced' not in source['body']['conditions'] and _distance(state,source_id,target_id)<=300000
        and 'charmed' not in target['body']['condition_immunities'] and not immune(state,target_id,source_id))


def preflight(state,intent,operation,pack):
    aid=intent['actor_id'];actor=state['actors'][aid]
    need(actor['source']['kind']=='creature' and actor['source']['profile']['template_key']=='stormwreck_harpy'
         and exact(intent['target'],{'type':'self'}),'HARPY_SOURCE','Only this actual harpy may use its source song action')
    active=song(state,aid)
    if operation=='harpy_song':
        need(active is None and 'silenced' not in actor['body']['conditions'],'HARPY_SONG_SOURCE','A new audible song must not replace an active song')
    else:need(active is not None,'HARPY_SONG_SOURCE','This actual song must still be active')
    from .support_geometry import require_supported_targets
    if operation=='harpy_song':require_supported_targets(state,[tid for tid in state['actors'] if eligible(state,aid,tid)],'harpy_song')
    return {'source_action':{'template_key':'stormwreck_harpy','action_key':'luring_song' if operation=='harpy_song' else 'continue_song' if operation=='harpy_continue' else 'stop_song',
        'template_fingerprint':fingerprint(pack.source_material['templates']['stormwreck_harpy']),
        'target_ids':sorted(tid for tid in state['actors'] if eligible(state,aid,tid)) if operation=='harpy_song' else [],
        'song_effect_id':active['effect_id'] if active else None}}


def _immunity(state,receipt,frame,target_id,harpy_id,saved_event_id):
    rule_effects.add(state,receipt,frame,target_id,'harpy_immunity',parameters={'harpy_actor_id':harpy_id,
        'until_seconds':now(state)+86400,'save_event_id':saved_event_id},expiry=PERMANENT)


def _save(state,receipt,frame,target_id,provider,pack,*,key,effect_id=None):
    from .source_saves import resolve
    from .world_passives import fey
    return resolve(state,receipt,frame,target_id,'wis',11,provider,key=key,effect_id=effect_id,
        selection='higher' if fey(state['actors'][target_id]) else 'single',pack=pack)


def execute(state,receipt,frame,pack,provider):
    aid=frame['intent']['actor_id'];op=frame['operation'];facts=frame['facts']['source_action']
    if op=='harpy_song':
        root=rule_effects.add(state,receipt,frame,aid,'harpy_song',parameters={'started_round':state['combat']['round']},expiry=PERMANENT)
        for tid in facts['target_ids']:
            success,event_id=_save(state,receipt,frame,tid,provider,pack,key='harpy.initial.'+tid)
            if success:_immunity(state,receipt,frame,tid,aid,event_id);continue
            eid=rule_effects.add(state,receipt,frame,tid,'harpy_charmed',condition='charmed',
                parameters={'harpy_actor_id':aid,'save_dc':11,'initial_save_event_id':event_id},expiry=PERMANENT,dependent_on=root)
            rule_effects.add(state,receipt,frame,tid,'harpy_incapacitated',condition='incapacitated',
                parameters={'harpy_actor_id':aid},expiry=PERMANENT,dependent_on=eid)
            concentration=state['actors'][tid]['body']['concentration_effect_id']
            if concentration is not None:rule_effects.end(state,receipt,frame,concentration,'concentration_broken')
    elif op=='harpy_continue':
        from .state import emit
        emit(state,receipt['action_id'],frame['intent']['request_id'],{'type':'harpy_song_maintained','actor_id':aid,
            'effect_id':facts['song_effect_id'],'round':state['combat']['round']},receipt=receipt,phase='effect_apply')
    else:rule_effects.end(state,receipt,frame,facts['song_effect_id'],'harpy_stopped')
    frame['step']='finalize'


def retry(state,receipt,frame,target_id,provider,pack,*,reason):
    effect=charm(state,target_id)
    if effect is None:return False
    success,event_id=_save(state,receipt,frame,target_id,provider,pack,key='harpy.'+reason+'.'+effect['effect_id'],effect_id=effect['effect_id'])
    if success:
        ref=next(e['payload']['roll_ref'] for e in state['events'] if e['event_id']==event_id)
        rule_effects.end(state,receipt,frame,effect['effect_id'],'harpy_save_ends',ref)
        _immunity(state,receipt,frame,target_id,effect['parameters']['harpy_actor_id'],event_id)
    return success


def source_incapacitated(state,receipt,frame,pack):
    for effect in list(state['effects'].values()):
        if effect['status']=='active' and effect.get('recipe_key')=='harpy_song' and effects.incapacitated(state['actors'][effect['target_id']]):
            rule_effects.end(state,receipt,frame,effect['effect_id'],'harpy_source_incapacitated')


def end_turn(state,receipt,frame,actor_id,provider,pack):
    active=song(state,actor_id)
    if active is not None:
        maintained=active['parameters']['started_round']==state['combat']['round'] or any(e['payload']['type']=='harpy_song_maintained'
            and e['payload']['effect_id']==active['effect_id'] and e['payload']['round']==state['combat']['round'] for e in state['events'])
        if not maintained:rule_effects.end(state,receipt,frame,active['effect_id'],'harpy_not_maintained')
    retry(state,receipt,frame,actor_id,provider,pack,reason='turn_end')


def needs_forced_move(state,actor_id):
    effect=charm(state,actor_id)
    if effect is None:return False
    body=state['actors'][actor_id]['body'];source=effect['parameters']['harpy_actor_id']
    return bool(body['hp']>0 and not body['death']['dead'] and not set(body['conditions'])&{'prone','restrained','grappled','paralyzed','stunned'}
        and _distance(state,actor_id,source)>5000+body['physical_template']['radius_u']+state['actors'][source]['body']['physical_template']['radius_u'])


def forced_command(state,actor_id,pack):
    if not needs_forced_move(state,actor_id):return None
    from . import space
    from .support_geometry import cost
    effect=charm(state,actor_id);tid=effect['parameters']['harpy_actor_id'];actor=state['actors'][actor_id]
    route=state['spatial']['authority']['route'];start=route['offsets_u'][actor_id];target=route['offsets_u'][tid]
    meta=state['spatial']['source']['declaration']['setup']['world_scene'];remaining=sum(g['remaining'] for g in actor['projection']['budget']['grants'] if g['kind']=='movement')
    maximum=max(0,abs(target-start)-5000-actor['body']['physical_template']['radius_u']-state['actors'][tid]['body']['physical_template']['radius_u'])
    sign=1 if target>start else -1;low=0;high=maximum
    while low<high:
        mid=(low+high+1)//2
        if cost(start,start+sign*mid,meta,actor,pack)<=remaining:low=mid
        else:high=mid-1
    if low<=0:return None
    from .world_relocation import guard_climb_hazard
    guard_climb_hazard(state,{'actor_id':actor_id,'from_u':start,'to_u':start+sign*low})
    candidate={'action':'harpy_forced_move','actor_id':actor_id,'target_id':tid,'direction':'approach','displacement_u':low}
    return candidate


def finish_forced_hook(state,receipt,frame):
    if frame['intent']['definition_id']!='action.harpy.forced_move':return
    from .state import emit
    aid=frame['intent']['actor_id']
    need(state['pending_turn_hooks'] and state['pending_turn_hooks'][0]==aid,'PENDING_TURN_HOOK','Actual harpy-driven personal start required')
    state['pending_turn_hooks'].pop(0)
    emit(state,receipt['action_id'],frame['intent']['request_id'],{'type':'turn_hooks_settled','actor_id':aid,
        'turn_token':state['actors'][aid]['projection']['budget']['turn_token']},receipt=receipt,phase='turn_start_effects')


def enemy_command(state,actor_id,pack):
    actor=state['actors'][actor_id]
    if not enabled(pack) or actor['source']['profile'].get('template_key')!='stormwreck_harpy' or effects.incapacitated(actor):return None
    grants=actor['projection']['budget']['grants'];active=song(state,actor_id)
    if active is None and any(g['kind']=='action' and g['remaining'] for g in grants):return {'action':'harpy_song','actor_id':actor_id}
    if (active is not None and active['parameters']['started_round']!=state['combat']['round'] and any(g['kind']=='bonus_action' and g['remaining'] for g in grants)
            and not any(e['payload']['type']=='harpy_song_maintained' and e['payload']['effect_id']==active['effect_id']
                and e['payload']['round']==state['combat']['round'] for e in state['events'])):return {'action':'harpy_continue','actor_id':actor_id}
    return None


def validate_initial_effect(state,effect,event,current,pack,elapsed):
    """A compact reader for this fixed source and its actual save lineage."""
    from .source_saves import initial_event
    inp=next((row for row in state['action_inputs'].values() if row['intent']['request_id']==event['request_id']),None)
    need(inp is not None,'HARPY_SOURCE','A harpy source effect needs its real paid action or retry')
    recipe=effect['recipe_key'];aid=inp['intent']['actor_id'];tid=effect['target_id'];params=effect['parameters']
    need(effect['effect_id']==identity('common.rule_effect',[inp['action_id'],tid,recipe])
         and effect['source_fingerprint']==fingerprint(inp['facts'].get('spell') or {'operation':inp['operation'],'definition_id':inp['intent']['definition_id']})
         and effect['expires_elapsed_ms']==elapsed+60000 and exact(effect['expiry'],PERMANENT),'HARPY_SOURCE','Actual fixed harpy lineage and source lifetime required')
    if recipe=='harpy_song':
        need(inp['operation']=='harpy_song' and tid==aid and effect['condition'] is None and effect['dependent_on'] is None
             and params.get('started_round')==1+sum(e['payload']['type']=='round_read_acknowledged' for e in state['events'][:event['seq']]),'HARPY_SOURCE','Actual new paid song required')
    elif recipe in ('harpy_charmed','harpy_incapacitated'):
        need(inp['operation']=='harpy_song' and tid in inp['facts']['source_action']['target_ids'],'HARPY_SOURCE','The actual song must have affected this hearing target')
        if recipe=='harpy_charmed':
            saved=initial_event(state,inp,tid)
            need(saved['payload']['success'] is False and params=={'harpy_actor_id':aid,'save_dc':11,'initial_save_event_id':saved['event_id']}
                 and effect['condition']=='charmed' and effect['dependent_on']==identity('common.rule_effect',[inp['action_id'],aid,'harpy_song']),
                 'HARPY_SOURCE','Actual failed WIS11 source save required for charm')
        else:need(params=={'harpy_actor_id':aid} and effect['condition']=='incapacitated'
             and effect['dependent_on']==identity('common.rule_effect',[inp['action_id'],tid,'harpy_charmed']),'HARPY_SOURCE','Incapacitation depends on this actual charm')
    else:
        need(recipe=='harpy_immunity' and effect['condition'] is None and effect['dependent_on'] is None,'HARPY_SOURCE','Only the finite song immunity source is admitted')
        saved=next((e for e in state['events'][:event['seq']-1] if e['event_id']==params.get('save_event_id')),None)
        clock=state['initial_resource_import']['report'].get('world_import',{}).get('clock_seconds',0)+elapsed//1000
        need(saved is not None and saved['payload']['type']=='source_save_resolved' and saved['payload']['success'] is True
             and saved['payload']['target_id']==tid and params['until_seconds']==clock+86400,'HARPY_SOURCE','A real successful source save grants the 24-hour immunity')
    return {**deepcopy(effect),'status':'active','removed_event_id':None,'remaining_turns':0}
