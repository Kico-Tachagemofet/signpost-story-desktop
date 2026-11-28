"""Relative kernel effects with absolute world deadlines and source-owned ticks."""
from copy import deepcopy
from .contracts import need,identity
from . import rule_effects,effects


def install_context(context,world,pack):
    from .world_import import effect as old_import
    epoch=world['settled_clock_seconds'];context['_world_epoch_seconds']=epoch;context['clock']['elapsed_ms']=0
    context['_world_next_saves']={};context['_world_foreign_effects']={};context['effects']={}
    for eid,row in sorted(world['effects'].items()):
        if row['status']=='ended':
            context['_world_foreign_effects'][eid]=deepcopy(row);continue
        if row['target_id'] not in context['actors']:
            context['_world_foreign_effects'][eid]=deepcopy(row);continue
        if row['source_kind']=='WorldRuleEffect':
            raw=old_import({'effects':{eid:row},'clock_seconds':epoch},eid,row['source_data'].get('operation_id',eid))
        else:raw=deepcopy(row['source_data'])
        raw['status']=row['status'];raw['remaining_turns']=row['remaining_count']
        if row['expires_at_seconds'] is not None:raw['expires_elapsed_ms']=max(0,row['expires_at_seconds']-epoch)*1000
        if raw.get('expiry',{}).get('kind')=='turn_boundary':raw['expiry']['remaining_count']=row['remaining_count']
        context['effects'][eid]=raw
        if row['next_save_seconds'] is not None:context['_world_next_saves'][eid]=row['next_save_seconds']
        if raw.get('concentration_owner_id') is not None and raw['status']=='active':
            context['actors'][raw['concentration_owner_id']]['body']['concentration_effect_id']=eid
    for aid in context['actors']:effects._refresh_conditions(context,aid)
    context['effect_regions']={};context['region_triggers']=[]
    for eid,row in context['effects'].items():
        if row['status']!='active' or row.get('recipe_key')!='cloud_daggers':continue
        if row['parameters'].get('world_scene_instance_id')!=context['world_scene']['instance_id']:continue
        rid=identity('common.region',eid)
        context['effect_regions'][rid]={'region_id':rid,'effect_instance_id':eid,'area_proof':deepcopy(row['parameters']['area']),
            'known_by':sorted(context['actors']),'created_event_id':row['applied_event_id']}


def export_context(context,pack):
    epoch=context['_world_epoch_seconds'];result=deepcopy(context['_world_foreign_effects'])
    for eid,raw in context['effects'].items():
        expiry=raw.get('expiry');permanent=expiry is not None and expiry['kind'] in ('permanent','until_long_rest')
        deadline=None if permanent else epoch+(raw['expires_elapsed_ms']+999)//1000
        if expiry is not None and expiry['kind']=='turn_boundary' and eid not in context['_world_next_saves']:
            deadline=min(deadline,epoch+expiry['remaining_count']*6)
        next_save=context['_world_next_saves'].get(eid)
        if next_save is None and raw['status']=='active' and (raw['kind']=='CommonEffect' or raw.get('recipe_key')=='cloud_daggers'
            or expiry is not None and expiry['kind']=='turn_boundary'):next_save=epoch+6
        if raw['status']=='ended':next_save=None
        result[eid]={'effect_id':eid,'target_id':raw['target_id'],'source_actor_id':raw['source_actor_id'],
            'source_kind':raw['kind'],'source_data':deepcopy(raw),'origin_scope':deepcopy(context['scope']),
            'condition':raw['condition'],'recipe_key':raw.get('recipe_key','ghoul_paralysis'),'status':raw['status'],
            'expires_at_seconds':deadline,'remaining_count':raw['remaining_turns'],'next_save_seconds':next_save}
    return result


def _frame(context,key,aid,did='world.effect.boundary',operation='world_tick'):
    root=identity('common.world.action',[context['scope'],context['_world_request_id']]);action=identity('common.world.stage',[root,key])
    return {'root_action_id':root,'action_id':action,'intent':{'request_id':context['_world_request_id']+':'+key,
        'actor_id':aid,'definition_id':did,'target':{'entity_ids':[aid]},'choices':{'spell_slot':None}},
        'operation':operation,'facts':{},'resolution':{'roll_ids':{},'packets':[],'packet_index':0}}


def _retained_tick_context(context,after_seconds,pack,provider,*,departing=False,advance_position=None,stop_actor_id=None):
    from .state import roll
    from .source_saves import resolve
    from .selected_saves import total
    epoch=context['_world_epoch_seconds'];need(after_seconds>=epoch,'WORLD_TICK_SOURCE','World time cannot run backwards')
    while True:
        due=[(when,eid) for eid,when in context['_world_next_saves'].items() if when<=after_seconds
             and eid in context['effects'] and context['effects'][eid]['status']=='active'
             and when<epoch+(context['effects'][eid]['expires_elapsed_ms']+999)//1000]
        if not due:break
        when,eid=min(due);raw=context['effects'][eid];aid=raw['target_id'];context['clock']['elapsed_ms']=(when-epoch)*1000
        if advance_position is not None:advance_position(when)
        f=_frame(context,'boundary.'+eid+'.'+str(when),aid,raw['source_ref'],'world_tick')
        receipt={'action_id':f['root_action_id'],'event_range':{'first_seq':1,'last_seq':len(context['events'])},'executed_phases':[],'roll_refs':[]}
        saved=False;ref=None
        if raw.get('recipe_key')=='cloud_daggers':
            rid=identity('common.region',eid)
            if rid in context['effect_regions']:
                from .areas import covered
                for target in covered(context,context['effect_regions'][rid]['area_proof'],pack):
                    if departing and target in context['world_links']:continue
                    if not context['actors'][target]['body']['death']['dead']:region_damage(context,rid,target,'world_boundary.'+str(when),pack,provider)
            context['_world_next_saves'][eid]=when+6
            if stop_actor_id is not None and effects.incapacitated(context['actors'][stop_actor_id]):
                context['_world_interrupted_at']=when;after_seconds=when;break
            continue
        elif raw['kind']=='CommonEffect':
            value,ref=roll(context,receipt,f,'save',{'method':'d20','modifier':context['actors'][aid]['body']['save_modifiers']['con']},provider,phase='source_save')
            saved=total(context,receipt,f,aid,ref,'con',10,pack)>=10
        elif raw['recipe_key'] in ('hold_person','hideous_laughter'):
            saved,event_id=resolve(context,receipt,f,aid,'wis',raw['parameters']['save_dc'],provider,key='saveends.'+eid,effect_id=eid,pack=pack)
            ref=next(e['payload']['roll_ref'] for e in context['events'] if e['event_id']==event_id)
        if saved:
            if raw['kind']=='CommonEffect':effects._remove(context,receipt,f,raw,'world_source_save_ends',ref)
            else:rule_effects.end(context,receipt,f,eid,'world_source_save_ends',ref)
        else:
            raw['remaining_turns']=max(0,raw['remaining_turns']-1)
            if raw.get('expiry',{}).get('kind')=='turn_boundary':raw['expiry']['remaining_count']=raw['remaining_turns']
            if raw['remaining_turns']==0:
                if raw['kind']=='CommonEffect':effects._remove(context,receipt,f,raw,'world_source_expired')
                else:rule_effects.end(context,receipt,f,eid,'world_source_expired')
        context['_world_next_saves'][eid]=when+6
        if stop_actor_id is not None and effects.incapacitated(context['actors'][stop_actor_id]):
            context['_world_interrupted_at']=when;after_seconds=when;break
    for eid,raw in list(context['effects'].items()):
        permanent=raw.get('expiry',{}).get('kind') in ('permanent','until_long_rest')
        if raw['status']=='active' and not permanent and epoch+(raw['expires_elapsed_ms']+999)//1000<=after_seconds:
            f=_frame(context,'expire.'+eid,raw['target_id'])
            if raw['kind']=='CommonEffect':effects._remove(context,None,f,raw,'world_source_expired')
            else:rule_effects.end(context,None,f,eid,'world_source_expired')
    for row in context['_world_foreign_effects'].values():
        if row['status']=='active' and row['expires_at_seconds'] is not None and row['expires_at_seconds']<=after_seconds:
            row['status']='ended';row['next_save_seconds']=None
    delta=(after_seconds-epoch)*1000
    for raw in context['effects'].values():raw['expires_elapsed_ms']=max(0,raw['expires_elapsed_ms']-delta)
    context['_world_epoch_seconds']=after_seconds;context['clock']['elapsed_ms']=0


def tick_context(context,after_seconds,pack,provider,*,departing=False,advance_position=None,stop_actor_id=None):
    from . import world_survival
    if not world_survival.enabled(pack):
        return _retained_tick_context(context,after_seconds,pack,provider,departing=departing,advance_position=advance_position,stop_actor_id=stop_actor_id)
    need(after_seconds>=context['_world_epoch_seconds'],'WORLD_TICK_SOURCE','World time cannot run backwards')
    world_survival.synchronize(context,context['_world_epoch_seconds'],pack,provider,roll_recovery=True)
    while True:
        current=context['_world_epoch_seconds']
        candidates=world_survival.boundaries(context,after_seconds)+[
            row for row in world_survival._effect_boundaries(context) if current<=row['at_seconds']<=after_seconds]
        if not candidates:break
        when=min(row['at_seconds'] for row in candidates)
        if advance_position is not None:advance_position(when)
        # Absolute world deadlines may be hours away. Rebase the detached
        # effect epoch, keeping source DTO durations small without fake turns.
        for raw in context['effects'].values():raw['expires_elapsed_ms']=max(0,raw['expires_elapsed_ms']-(when-current)*1000)
        context['_world_epoch_seconds']=when;context['clock']['elapsed_ms']=0
        due=[row for row in world_survival.boundaries(context,when) if row['at_seconds']==when]
        for row in sorted(due,key=lambda row:(row['kind']!='death_save',row['actor_id'])):
            world_survival.resolve_boundary(context,row,pack,provider)
        # This retained owner still handles each actual save/expiry/damage. All
        # same-second death saves above complete before any region damage.
        _retained_tick_context(context,when,pack,provider,departing=departing,advance_position=advance_position,stop_actor_id=stop_actor_id)
        world_survival.synchronize(context,when,pack,provider,roll_recovery=True)
        if '_world_interrupted_at' in context or when==after_seconds:return
    _retained_tick_context(context,after_seconds,pack,provider,departing=departing,advance_position=advance_position,stop_actor_id=stop_actor_id)
    world_survival.synchronize(context,context['_world_epoch_seconds'],pack,provider,roll_recovery=True)


def region_damage(context,rid,target_id,logical,pack,provider):
    from .state import roll,emit
    from .contracts import make
    region=context['effect_regions'][rid];effect=context['effects'][region['effect_instance_id']]
    if effect['status']!='active':return
    when=context['_world_epoch_seconds']+context['clock']['elapsed_ms']//1000
    key=(rid,target_id,when)
    if key in context.setdefault('_world_region_damage_at',set()):return
    frame=_frame(context,'region.'+rid+'.'+target_id+'.'+logical,effect['source_actor_id'],effect['source_ref'],'world_region')
    receipt={'action_id':frame['root_action_id'],'event_range':{'first_seq':len(context['events'])+1,'last_seq':len(context['events'])},'executed_phases':[],'roll_refs':[]}
    value,ref=roll(context,receipt,frame,'region_damage',{'method':'dice','notations':[effect['parameters']['dice']]},provider,phase='damage_roll')
    damage_id=identity('common.world.region_damage',[context['_world_request_id'],rid,target_id,logical])
    packet=make('CommonDamagePacket',damage_id=damage_id,source_actor_id=effect['source_actor_id'],target_id=target_id,
        amount=value['total'],raw_amount=value['total'],damage_type='slashing',critical=False,source_roll_refs=[ref],attack_roll_ref=None,
        damage_scale={'numerator':1,'denominator':1},packet_binding={'type':'world_region','ordinal':0},reductions=[])
    rule_effects.commit_packet(context,receipt,frame,packet,provider,pack=pack)
    context['_world_region_damage_at'].add(key)


def write_party(context,party):
    from service.combat_runtime.bridge import CONDITION_KEYS
    reverse={value:key for key,value in CONDITION_KEYS.items()}
    for aid,name in context['world_links'].items():
        unit=party[name];body=context['actors'][aid]['body']
        unit.update(hp=body['hp'],temp_hp=body['temp_hp'],dead=body['death']['dead'],down=body['hp']==0 and not body['death']['dead'],
            death={'s':body['death']['successes'],'f':body['death']['failures'],'stable':body['death']['stable']})
        conditions={}
        for condition in body['conditions']:
            ids=[eid for eid,row in context['effects'].items() if row['status']=='active' and row['target_id']==aid and row['condition']==condition]
            conditions[reverse.get(condition,condition)]={'common_world_sources':sorted(ids)} if ids else deepcopy(unit.get('conditions',{}).get(reverse.get(condition,condition),{'source_baseline':True}))
        unit['conditions']=conditions
        if body['concentration_effect_id'] is None:unit.pop('concentration',None)
        else:unit['concentration']={'common_world_effect_id':body['concentration_effect_id']}
    return party
