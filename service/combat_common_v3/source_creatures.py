"""The three finite source creatures needed by actual world contacts."""
from copy import deepcopy
from service.combat_rules.bp_b import resources as bp
from service.combat_rules.validator import fingerprint
from service.combat_runtime import actors as old_actors
from .contracts import identity, need, exact

KEYS={'/狗头人':'stormwreck_kobold','/鹰身女妖':'stormwreck_harpy','/紫菌':'stormwreck_violet_fungus',
      '/僵尸':'stormwreck_zombie_2014','/食尸鬼':'stormwreck_ghoul'}


def create(aid,key,pack,scope,cid):
    source=pack.source_material['templates'][key]; stats=source['reference_statistics']; physical=source['physical_body']; defenses=source['defenses']
    profile={'actor_id':aid,'source_id':'common.source.'+key,'pointer':'/', 'template_key':key,
        'template_fingerprint':fingerprint(source),'value_fingerprint':fingerprint(source)}
    from .harpy import enabled as harpy_enabled
    harpy_actions=key=='stormwreck_harpy' and harpy_enabled(pack)
    speed=stats['speed_ft']['walk']*1000
    grants=[bp.grant(bp.resource('turn',name,'actor',aid),kind,amount,'turn_start',aid,
        expires=kind!='reaction',eligibility='movement_only' if kind=='movement' else 'any_action',remaining=amount if kind=='reaction' else 0)
        for name,kind,amount in (('main','action',1),('bonus','bonus_action',1),('reaction','reaction',1),('movement','movement',speed),('interaction','interaction',1))]
    params={'grants':grants,'movement_speed_u':speed,'attacks_per_action':2 if harpy_actions else 1,'capabilities':['budget.basic','creature.statblock'],
        'slot_resources':[],'item_resources':[],'unlimited_resources':[],'known_spell_ids':[],'attack_roll_method':'d20',
        'derivation_scope':'finite installed world-contact full creature source'}
    projection=old_actors._projection(params,profile,pack,scope,cid,identity('common.turn',[cid,1,aid]),1)
    template={'template_id':'common.body.'+key+'.standing','source_reference':key+'#/physical_body',
        'source_fingerprint':fingerprint(physical),'radius_u':physical['radius_u'],'height_u':physical['height_u'],
        'maximum_jump_distance_u':0,'maximum_jump_rise_u':0,'maximum_safe_fall_u':0,'capability_scope':'source standing body'}
    attacks=[row for row in source['actions'] if 'attack_bonus' in row]
    equipment=[]
    for index,row in enumerate(attacks):
        part=row['damage_parts'][0]
        melee=type(row.get('reach_ft')) is int and row['reach_ft']>0
        ranges=row.get('ranged_ft')
        need(melee or row.get('reach_ft') is None and type(ranges) is list and len(ranges)==2
             and all(type(n) is int and n>0 for n in ranges) and ranges[0]<=ranges[1],
             'COMMON_SOURCE','An actual melee reach or complete ranged source is required')
        equipment.append({'instance_id':aid+'.'+row['editorial_action_key'],'kind':'natural','equipped':index==0 or harpy_actions,
            'source_id':'common.source.'+key,'source_pointer':'/actions/'+row['editorial_action_key'],'source_value_fingerprint':fingerprint(source),
            'dice':part['dice'],'attack_modifier':row['attack_bonus'],'damage_type':part['damage_type'],
            'reach_u':row['reach_ft']*1000 if melee else None,'finesse':False,'ranged':not melee,
            **({'normal_range_u':ranges[0]*1000,'long_range_u':ranges[1]*1000} if not melee else {})})
    senses=source['senses']
    body={'hp':stats['hit_points'],'max_hp':stats['hit_points'],'temp_hp':0,'ac':stats['armor_class'],
        'initiative_modifier':stats['initiative_modifier'],'creature_type':source['identity']['creature_type'],
        'abilities':{k.lower():v for k,v in stats['ability_modifiers'].items()},
        'save_modifiers':{k.lower():v for k,v in stats['saving_throw_totals'].items()},
        'spell_ability':None,'spell_save_dc':None,'spell_attack_modifier':None,'conditions':[],
        'resistances':deepcopy(defenses['damage_resistances']),'immunities':deepcopy(defenses['damage_immunities']),
        'condition_immunities':deepcopy(defenses['condition_immunities']),'vulnerabilities':deepcopy(defenses['damage_vulnerabilities']),
        'traits':deepcopy(source['traits']),'death':{'successes':0,'failures':0,'stable':False,'dead':False},'concentration_effect_id':None,
        'equipment':equipment,'perception':{'sight_range_u':0 if senses.get('blind_beyond_blindsight') else 120000,
            'darkvision_range_u':senses.get('darkvision_ft',0)*1000,'blindsight_range_u':senses.get('blindsight_ft',0)*1000,'see_invisibility':False},
        'physical_template':template,'monster_multiattack':{'template_key':key,'children':['claw','club']} if harpy_actions else None}
    bp.check_projection(projection,pack)
    return {'source':{'kind':'creature','profile':profile},'projection':projection,'body':old_actors._body(body)}


def weapon(actor,selected,pack):
    key=actor['source']['profile']['template_key']; source=pack.source_material['templates'][key]
    row=next((r for r in source['actions'] if '/actions/'+r['editorial_action_key']==selected['source_pointer']),None)
    need(row is not None and 'attack_bonus' in row and actor['source']['profile']['template_fingerprint']==fingerprint(source)
         and selected['source_value_fingerprint']==fingerprint(source) and selected['dice']==row['damage_parts'][0]['dice']
         and selected['attack_modifier']==row['attack_bonus'] and selected['damage_type']==row['damage_parts'][0]['damage_type']
         and selected['reach_u']==row['reach_ft']*1000,'COMMON_SOURCE','Actual installed creature action facts required')
    return {'dice':selected['dice'],'attack_modifier':selected['attack_modifier'],'damage_modifier':0,
        'damage_type':selected['damage_type'],'reach_u':selected['reach_u'],'on_hit':None,'disadvantage':False}
