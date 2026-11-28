"""Finite authored contact spaces bound to real B arrivals and actor instances."""
from copy import deepcopy
from service.combat_rules.validator import fingerprint
from .contracts import need, exact, identity
from . import actors, space, ABSTRACT_PROFILE, MAP_PROFILE


def enabled(pack): return 'world_spells_passives' in pack.source_material


def declarations(pack): return pack.source_material['world_spells_passives']['scenes']


def scene_key(location_id,room_id):
    if (location_id,room_id)==('dragons_rest','room.A1'): return 'dragons_rest.A1.contact'
    if (location_id,room_id)==('cursed_shipwreck','room.C1'): return 'ship.C1.deck'
    if (location_id,room_id)==('cursed_shipwreck','room.C8'): return 'ship.C8.lower'
    if (location_id,room_id)==('cursed_shipwreck','room.C4'): return 'ship.C4.contact'
    if (location_id,room_id)==('clifftop','room.D4'): return 'clifftop.D4.author_start'
    return None


def _rule(pack,key,world):
    if key.startswith('author.alert.'):
        fid=key.removeprefix('author.');rule=pack.source_material['world_spells_passives']['author_fixtures'][fid]
        return {'location_id':rule['location_id'],'room_id':rule['room_id'],'party_offsets':deepcopy(rule['party_offsets']),
            'bounds':deepcopy(rule['bounds']),'elevation_u':0,'terrain_multiplier':1,'light':'bright','sunlight':False,
            'anchors':{'approach':10000,'clear':25000},**({'anchor_labels':{k:v for k,v in pack.source_material['world_spells_passives']['public_anchor_labels'].items() if k in ('approach','clear')}} if pack.source_material['world_spells_passives'].get('public_anchor_labels') else {}),'author_fixture_id':fid,
            'source_refs':[{'kind':'independent_author_initial_scene_not_B2','fixture_id':fid}]}
    if key!='ship.C4.contact': return deepcopy(declarations(pack)[key])
    rule=pack.source_material['c4_encounter']; attempts=[]
    for receipt in world['receipts']:
        mechanical=receipt.get('source',{}).get('mechanical')
        if mechanical and mechanical['source_key']==rule['source_key'] and mechanical['result'].get('attempt_completed'):
            attempts.append(mechanical['request_id'])
    layout='door_alerted' if len(attempts)>1 else 'cabin_unalerted'; values=rule['layouts'][layout]
    return {'location_id':rule['location_id'],'room_id':rule['room_id'],'party_offsets':{k:values[k] for k in rule['party_roles']},
        'bounds':[rule['center_bounds_u']['minimum_u'],rule['center_bounds_u']['maximum_u']],
        'elevation_u':0,'terrain_multiplier':1,'light':'interior_clock','sunlight':False,
        'anchors':{'door':0,'floor':14000 if layout=='door_alerted' else 5000},
        **({'anchor_labels':{k:v for k,v in pack.source_material['world_spells_passives']['public_anchor_labels'].items() if k in ('door','floor')}} if pack.source_material['world_spells_passives'].get('public_anchor_labels') else {}),
        'encounter_id':rule['encounter_id'],'enemy_offsets':[values['zombie.0'],values['zombie.1']],
        'layout_key':layout,'attempt_owner_ids':attempts,'source_refs':[{'source':'stormwreck-C4-abstract-arrival.json'}]}


def _light(rule,seconds):
    daytime=21600 <= seconds%86400 < 64800
    if rule['light']=='outdoor_clock': return 'bright' if daytime else 'dark'
    if rule['light']=='interior_clock': return 'dim' if daytime else 'dark'
    return rule['light']


def _anchors(key,rule,source_id):
    return {key+'.'+name:{'anchor_id':key+'.'+name,'label':rule.get('anchor_labels',{}).get(name,name),'offset_u':value,'support_id':key+'.floor',
        'source_ref':source_id,'known_by':'current_party','mode':'walk'} for name,value in rule['anchors'].items()}


def _pending(receipt,key):
    candidates=receipt.get('result',{}).get('pending_encounters') or []
    return next((r for r in candidates if r['encounter_id']==key),None)


def bind_arrival(party,world,pack,scope,arrival,source):
    """The arrival producer alone creates the new scene; reads never do."""
    key=source.get('author_scene_key') or scene_key(arrival['location_id'],arrival['room_id'])
    if key is None:
        old=world['scene_source'];retained=deepcopy(old if old.get('kind')=='world_scene' else old.get('retained_scene_source'))
        if retained is None:return deepcopy(arrival),None
        return {**deepcopy(arrival),'retained_scene_source':retained,
            'retained_spatial':deepcopy(world['spatial'] if old.get('kind')=='world_scene' else old['retained_spatial'])},None
    rule=_rule(pack,key,world); sid=identity('common.world.scene',[scope['game_id'],scope['branch_id'],key])
    old=world['scene_source'];old=old.get('retained_scene_source') or old
    stored=deepcopy(old.get('stored_scenes',{}))
    if old.get('kind')=='world_scene': stored[old['scene']['instance_id']]=deepcopy(old['scene'])
    if sid in stored:
        scene=deepcopy(stored[sid])
    else:
        scene={'contract_version':'common-world-scene/1','instance_id':sid,'scene_key':key,
            'adoption_id':pack.source_material['world_spells_passives']['adoption_id'],
            'rule':rule,'actors':{},'offsets_u':{},'factions':{},'baseline_conditions':{},
            'anchors':_anchors(key,rule,sid),'objects':{},'presences':{},'voice_samples':{},
            'identities':{},'disguises':{},'documents':{},'unrecognized_actor_ids':[], 'encounter_sources':{}}
        if key.startswith('author.alert.'):
            fid=key.removeprefix('author.');fixture=pack.source_material['world_spells_passives']['author_fixtures'][fid]
            aid=identity('common.author.fungus',[scope,fid])
            scene['actors'][aid]=actors.creature(aid,'stormwreck_violet_fungus',pack,scope,sid)
            scene['offsets_u'][aid]=fixture['enemy_offset_u'];scene['factions'][aid]='foes';scene['baseline_conditions'][aid]=[]
            scene['unrecognized_actor_ids']=[aid];scene['author_fixture_id']=fid
            scene['objects'][aid+'.appearance']={'object_id':aid+'.appearance','kind':'unrecognized_fungus','label':'静止菌丛','source_ref':sid,'offset_u':fixture['enemy_offset_u']}
            if fixture['obscured']:scene['obscurity_zones']=[{'source_ref':fixture['obscurity_source'],'minimum_u':-5000,'maximum_u':5000}]
    from service import party_control
    offsets = rule['party_offsets']
    canonical = party_control.canonical_names(offsets)
    need(len(party) == len(canonical), 'WORLD_SCENE_PARTY', 'Authored offsets and the actual party must have the same seat count')
    seat = party_control.canonical_map(list(party), canonical)
    for name,unit in party.items():scene['offsets_u'][unit['entity_id']]=offsets[seat[name]]
    encounter_key=rule.get('encounter_id') or ('stormwreck.shipwreck.harpy' if key=='ship.C1.deck' else None)
    current=_pending(source['receipt'],encounter_key) if encounter_key else None
    if key=='ship.C1.deck' and pack.source_material['world_spells_passives']['features'].get('always_c1_rigging'):
        rigging=declarations(pack)['ship.C1.harpy_return']
        scene['rule']['bounds']=deepcopy(rigging['bounds']);scene['rule']['supports']=deepcopy(rigging['supports']);scene['rule']['connector']=deepcopy(rigging['connector'])
        for name,offset in rigging['anchors'].items():
            scene['anchors'][key+'.'+name]={'anchor_id':key+'.'+name,'label':pack.source_material['world_spells_passives'].get('public_anchor_labels',{}).get(name,name),'offset_u':offset,'support_id':'crow_nest',
                'mode':'climb' if name=='ladder_top' else 'walk','source_ref':sid,'known_by':'current_party'}
    if current is not None:install_pending(scene,current,pack,scope,party)
    scene['light']=_light(rule,world['settled_clock_seconds']); scene['sunlight']=rule['sunlight'] and scene['light']=='bright'
    scene['arrival_source']=deepcopy(source)
    memory=deepcopy(old.get('memory',{}))
    for group in ('voice_samples','identities','disguises','documents'):
        scene[group]=deepcopy(memory.get(group,scene[group]))
    place={**deepcopy(arrival),'kind':'world_scene','contract_version':'common-world-scene-source/1',
        'scene':scene,'stored_scenes':stored,'memory':memory}
    if scene.get('retained_map_spatial') is not None:
        from .ship_story import rebind_arrival
        rebind_arrival(party,scene,pack,scope,arrival)
    spatial=create_spatial(party,place,pack,scope)
    place['spatial_fingerprint']=fingerprint(spatial)
    return place,spatial


def install_pending(scene,pending,pack,scope,party):
    need(type(pending) is dict and pending.get('pending_id') and pending.get('roster'), 'WORLD_ENCOUNTER_SOURCE','Actual B pending descriptor required')
    old=scene['encounter_sources'].get(pending['pending_id'])
    if old is not None:
        need(exact(old,pending),'WORLD_ENCOUNTER_SOURCE','Same actual encounter instance cannot change')
        return
    scene['encounter_sources'][pending['pending_id']]=deepcopy(pending)
    rows=[r for r in pending['roster'] for _ in range(r['count'])]
    rule=scene['rule']; positions=rule.get('enemy_offsets',[])
    if any(r['template_key']=='stormwreck_harpy' for r in rows):
        harpy=declarations(pack)['ship.C1.harpy_return']
        rule['bounds']=deepcopy(harpy['bounds']); rule['supports']=deepcopy(harpy['supports']);rule['connector']=deepcopy(harpy['connector'])
        for name,offset in harpy['anchors'].items():
            scene['anchors']['ship.C1.deck.'+name]={'anchor_id':'ship.C1.deck.'+name,'label':pack.source_material['world_spells_passives'].get('public_anchor_labels',{}).get(name,name),'offset_u':offset,
                'support_id':'crow_nest','mode':'climb' if name=='ladder_top' else 'walk','source_ref':scene['instance_id'],'known_by':'current_party'}
        positions=[harpy['enemy_offset_u']]
    need(len(rows)==len(positions),'WORLD_ENCOUNTER_SOURCE','Actual finite encounter roster and author positions must match')
    cid=identity('common.world.scene.actors',[scope,scene['instance_id']])
    for index,(row,offset) in enumerate(zip(rows,positions)):
        aid=identity('common.world.harpy',[scope['game_id'],scope['branch_id'],'stormwreck.shipwreck.harpy']) if row['template_key']=='stormwreck_harpy' else identity('common.world.creature',[scope['game_id'],scope['branch_id'],pending['pending_id'],index])
        if aid not in scene['actors']:
            actor=actors.creature(aid,row['template_key'],pack,scope,cid)
            if row['template_key']=='stormwreck_harpy':offset=harpy_landing(scene,actor,party,pack,scope,include_party=True)
            scene['actors'][aid]=actor
            scene['offsets_u'][aid]=offset;scene['factions'][aid]='foes';scene['baseline_conditions'][aid]=[]
        scene.setdefault('actor_pending',{})[aid]=pending['pending_id']
        if row['template_key'] in rule.get('initially_unrecognized',[]):scene['unrecognized_actor_ids'].append(aid)


def harpy_landing(scene,actor,party,pack,scope,*,include_party):
    rule=declarations(pack)['ship.C1.harpy_return'];others=deepcopy(scene['actors'])
    if include_party:
        for name,unit in party.items():others[unit['entity_id']]=actors.pc(name,unit,pack,scope,scene['instance_id'])
    radius=actor['body']['physical_template']['radius_u']
    choices=rule.get('landing_offsets_u',[rule['enemy_offset_u']])
    for offset in choices:
        if all(abs(offset-scene['offsets_u'][aid])>=radius+other['body']['physical_template']['radius_u'] for aid,other in others.items()):
            scene['harpy_landing']={'offset_u':offset,'candidate_offsets_u':deepcopy(choices),'source_ref':scene['instance_id']}
            return offset
    need(False,'HARPY_LANDING_OCCUPIED','Every finite current upper-support landing is occupied; no PC is moved and no flight is invented')


def context(party,world,record,pack,scope):
    place=world['scene_source']
    need(place.get('kind')=='world_scene' and exact(place['scope'],scope) and world['spatial'] is not None,
        'WORLD_POSITION_REQUIRED','Current actual source scene and positions are required')
    scene=place['scene']; current=deepcopy(scene['actors']); links={u['entity_id']:name for name,u in party.items()}
    for name,unit in party.items():
        clean=deepcopy(unit);clean['conditions']=deepcopy(world['baseline_conditions'][unit['entity_id']])
        from .world_start import context_id
        current[unit['entity_id']]=actors.pc(name,clean,pack,scope,context_id(world,record))
    from service.combat_runtime.bridge import import_resources
    import_resources(current,party,links,pack)
    from service import party_control
    controls={aid:{'entity_id':aid,'controller':party_control.v3_controller(party_control.controller(party,aid)),'faction_id':'party'} for aid,name in links.items()}
    controls.update({aid:{'entity_id':aid,'controller':'hostile_ai','faction_id':scene['factions'][aid]} for aid in scene['actors']})
    result={'scope':deepcopy(scope),'rules':pack.pin,'spatial':deepcopy(world['spatial']),'actors':current,
        'actor_origins':deepcopy(current),'combat':{'participants':list(controls.values())},
        'effects':{},'world_scene':deepcopy(scene),'world_scope':deepcopy(scope),'world_links':links,
        'clock':{'elapsed_ms':world['settled_clock_seconds']*1000},'events':[],'random_facts':{},'damage_resolutions':[],
        'effect_regions':{},'region_triggers':[],'_world_owner':True}
    for aid in scene['actors']: result['actor_origins'][aid]['body']['conditions']=deepcopy(scene['baseline_conditions'].get(aid,[]))
    from .world_spell_effects import install_context
    install_context(result,world,pack)
    from .world_survival import install as install_survival
    install_survival(result,place,pack)
    refresh_light(result,world['settled_clock_seconds'])
    return result


def refresh_light(context,seconds):
    scene=context['world_scene'];scene['light']=_light(scene['rule'],seconds)
    scene['sunlight']=scene['rule']['sunlight'] and scene['light']=='bright'
    # Map light is an effect-aware query overlay. Retain the paid movement
    # checkpoints and their original source instead of rewriting their history.
    if context['spatial']['profile_id'] == MAP_PROFILE:return
    spatial=context['spatial'];declaration=spatial['source']['declaration'];meta=declaration['setup'].get('world_scene')
    if meta is not None:
        meta['light']=scene['light'];meta['sunlight']=scene['sunlight']
        spatial['source']['source_fingerprint']=fingerprint(declaration)


REST_SOURCE_FIELDS={'contract_version','scope','source_revision','actor_id','location_id','room_id','rest_kind',
    'party_fingerprint','world_fingerprint','eligible_return','harpy_state','source_key','source_refs'}


def validate_rest_source(party,world,pack,scope,command,source):
    from .contracts import closed
    if source is None:
        need(world['scene_source'].get('location_id')!='cursed_shipwreck' or world['scene_source'].get('room_id') not in {'room.C'+str(i) for i in range(1,10)},
            'WORLD_REST_SCENE_SOURCE','This ordinary onboard rest requires its actual B return source')
        return
    closed(source,REST_SOURCE_FIELDS,'WORLD_REST_SCENE_SOURCE')
    need(source['contract_version']=='stormwreck-rest-scene-source/1' and exact(source['scope'],scope)
        and source['actor_id']==command.get('actor_id','entity-000001') and source['rest_kind']==command['kind']
        and source['party_fingerprint']==fingerprint(party) and source['world_fingerprint']==fingerprint(world)
        and source['location_id']==world['scene_source'].get('location_id') and source['room_id']==world['scene_source'].get('room_id')
        and source['source_key']=='ship.harpy.ordinary_rest_return' and type(source['eligible_return']) is bool
        and source['harpy_state'] in ('not_returned','returned','linked','resolved') and type(source['source_refs']) is list,
        'WORLD_REST_SCENE_SOURCE','Actual ordinary rest, current place/party/world and finite return source required')
    need(not source['eligible_return'] or source['location_id']=='cursed_shipwreck' and source['room_id'] in {'room.C'+str(i) for i in range(1,10)}
        and source['harpy_state']=='not_returned','WORLD_REST_SCENE_SOURCE','Only ordinary interior ship rest can first return this same harpy')


def apply_rest_return(context,party,world,pack,source):
    if source is None or not source['eligible_return']:return
    key='ship.C1.deck';sid=identity('common.world.scene',[context['scope']['game_id'],context['scope']['branch_id'],key])
    place=context['_world_place'];current=context['world_scene']['scene_key']==key
    scene=context['world_scene'] if current else place.get('stored_scenes',{}).get(sid)
    need(scene is not None,'WORLD_REST_SCENE_SOURCE','The actual prior deck scene must remain retained')
    aid=identity('common.world.harpy',[context['scope']['game_id'],context['scope']['branch_id'],'stormwreck.shipwreck.harpy'])
    if aid in scene['actors']:return
    rule=declarations(pack)['ship.C1.harpy_return'];actor=actors.creature(aid,'stormwreck_harpy',pack,context['scope'],sid)
    offset=harpy_landing(scene,actor,party,pack,context['scope'],include_party=current)
    scene['actors'][aid]=actor;scene['offsets_u'][aid]=offset;scene['factions'][aid]='foes';scene['baseline_conditions'][aid]=[]
    scene['rule']['bounds']=deepcopy(rule['bounds']);scene['rule']['supports']=deepcopy(rule['supports']);scene['rule']['connector']=deepcopy(rule['connector'])
    for name,offset in rule['anchors'].items():
        scene['anchors'][key+'.'+name]={'anchor_id':key+'.'+name,'label':pack.source_material['world_spells_passives'].get('public_anchor_labels',{}).get(name,name),'offset_u':offset,'support_id':'crow_nest',
            'mode':'climb' if name=='ladder_top' else 'walk','source_ref':sid,'known_by':'current_party'}
    scene['harpy_return_source']=deepcopy(source)
    if current:
        context['actors'][aid]=deepcopy(actor);context['actor_origins'][aid]=deepcopy(actor)
        context['combat']['participants'].append({'entity_id':aid,'controller':'hostile_ai','faction_id':'foes'})
        context['spatial']=create_spatial(party,{'scene':scene},pack,context['scope'])


def retained_pending(host_state):
    result={}
    def visit(value):
        if type(value) is dict:
            if value.get('pending_id') and value.get('encounter_id') and type(value.get('roster')) is list:
                result[value['pending_id']]=deepcopy(value);return
            for child in value.values():visit(child)
        elif type(value) is list:
            for child in value:visit(child)
    for key,value in host_state.items():
        if key not in ('combat_runtime','combat_runtime_archive','common_world','party','meta','campaign'):visit(value)
    return result


def project_pending(context,host_state):
    """Read actual B descriptors to label an already stored actor, never build HP."""
    scene=context['world_scene'];pending=retained_pending(host_state);facts=(host_state.get('stormwreck_play') or {}).get('facts',{})
    for pid,row in pending.items():
        if row.get('location_id')!=(host_state.get('campaign') or {}).get('location') or row.get('room_id')!=scene['rule'].get('room_id'):continue
        if 'encounter.cleared.'+row['encounter_id'] in facts:continue
        ids=[aid for aid,actor in scene['actors'].items() if actor['source']['profile']['template_key'] in {r['template_key'] for r in row['roster']}]
        for aid in ids:scene.setdefault('actor_pending',{})[aid]=pid
        scene['encounter_sources'][pid]=row
        if 'encounter.link.'+pid in facts:scene.setdefault('bound_pending_ids',[]).append(pid)


def from_terminal(party,runtime,pack,seconds):
    """Retain the actual terminal scene and each existing nonparty instance."""
    imported=runtime['initial_resource_import']['report'].get('world_import')
    old=deepcopy(imported.get('scene_source')) if imported and imported.get('scene_source',{}).get('kind')=='world_scene' else None
    mapped=runtime['spatial']['profile_id']==MAP_PROFILE
    setup=runtime['spatial']['source']['declaration'].get('setup')
    if mapped:
        if old is None:return None
        scene=old['scene'];scene['retained_map_spatial']=deepcopy(runtime['spatial'])
    elif setup is None:return None
    if old is not None:scene=old['scene']
    else:
        sid=identity('common.world.terminal_scene',[runtime['scope'],runtime['combat']['combat_id']]);basis=setup.get('area_basis')
        if basis is None:return None
        offsets=runtime['spatial']['authority']['route']['offsets_u'];bounds=setup.get('center_bounds_u')
        scene={'contract_version':'common-world-scene/1','instance_id':sid,'scene_key':'terminal.'+runtime['combat']['combat_id'],
            'adoption_id':'actual.terminal.spatial','rule':{'bounds':[bounds['minimum_u'],bounds['maximum_u']] if bounds else [-10000000,10000000],
                'elevation_u':basis['elevation_u'],'terrain_multiplier':1,'light':'bright','sunlight':False,'party_offsets':{},'anchors':{}},
            'actors':{},'offsets_u':deepcopy(offsets),'factions':{},'baseline_conditions':{},'anchors':{},'objects':{},'presences':{},
            'voice_samples':{},'identities':{},'disguises':{},'documents':{},'unrecognized_actor_ids':[],'encounter_sources':{},'light':'bright','sunlight':False}
        for aid,offset in offsets.items():
            anchor=sid+'.floor.'+aid;scene['anchors'][anchor]={'anchor_id':anchor,'label':'原支撑点','offset_u':offset,
                'support_id':basis['support_id'],'source_ref':runtime['spatial']['source']['source_ref'],'known_by':'current_party','mode':'walk'}
        old={'kind':'world_scene','contract_version':'common-world-scene-source/1','scope':deepcopy(runtime['scope']),
            'location_id':None,'room_id':None,'participants':sorted(runtime['initial_resource_import']['links']),
            'receipt_id':runtime['combat']['combat_id'],'scene':scene,'stored_scenes':{},'memory':{}}
    ids=set(runtime['initial_resource_import']['links'])
    if not mapped:scene['offsets_u'].update(deepcopy(runtime['spatial']['authority']['route']['offsets_u']))
    revealed={e['payload'].get('actor_id') for e in runtime['events'] if e['payload']['type'] in ('movement_segment','attack_resolved')}
    revealed|={e['payload']['target_id'] for e in runtime['events'] if e['payload']['type']=='rule_effect_created' and e['payload']['recipe_key']=='faerie_fire'}
    scene['unrecognized_actor_ids']=[aid for aid in scene['unrecognized_actor_ids'] if aid not in revealed]
    scene['light']=_light(scene['rule'],seconds);scene['sunlight']=scene['rule']['sunlight'] and scene['light']=='bright'
    for participant in runtime['combat']['participants']:
        aid=participant['entity_id']
        if aid in ids:continue
        scene['actors'][aid]=deepcopy(runtime['actors'][aid]);scene['factions'][aid]=participant['faction_id'];scene['baseline_conditions'][aid]=[]
    if 'contact_source' in scene:scene['contact_combat_id']=runtime['combat']['combat_id']
    from .world_survival import terminal_sources
    terminal_sources(old,runtime,seconds,pack)
    old['spatial_fingerprint']=fingerprint(runtime['spatial']);return old


def create_spatial(party,place,pack,scope):
    from service import party_control
    scene=place['scene']
    if scene.get('retained_map_spatial') is not None:
        return deepcopy(scene['retained_map_spatial'])
    current=deepcopy(scene['actors']);controls={}
    for name,unit in party.items():
        aid=unit['entity_id'];current[aid]=actors.pc(name,unit,pack,scope,scene['instance_id'])
        controls[aid]={'controller':party_control.v3_controller(party_control.controller(party,aid)),'faction_id':'party'}
    for aid in scene['actors']: controls[aid]={'controller':'hostile_ai','faction_id':scene['factions'][aid]}
    known=sorted(current);rule=scene['rule']
    setup={'source_ref':scene['instance_id'],'route_id':scene['instance_id']+'.route','offsets_u':deepcopy(scene['offsets_u']),
        'known_by':{aid:known[:] for aid in current},
        'center_bounds_u':{'minimum_u':rule['bounds'][0],'maximum_u':rule['bounds'][1]},
        'area_basis':{'kind':'straight_supported_route','source_ref':scene['instance_id'],'route_id':scene['instance_id']+'.route',
            'support_id':scene['instance_id']+'.floor','elevation_u':rule['elevation_u'],'line_of_effect':'clear'},
        'world_scene':{'scene_key':scene['scene_key'],'light':scene['light'],'sunlight':scene['sunlight'],
            'anchors':deepcopy(scene['anchors']),'unrecognized_actor_ids':deepcopy(scene['unrecognized_actor_ids']),
            'terrain_multiplier':rule['terrain_multiplier'],'supports':deepcopy(rule.get('supports',[]))}}
    if 'obscurity_zones' in scene:setup['world_scene']['obscurity_zones']=deepcopy(scene['obscurity_zones'])
    if 'contact_source' in scene:setup['world_scene']['contact_source']=deepcopy(scene['contact_source'])
    return space.create(ABSTRACT_PROFILE,scope,pack,current,controls,abstract_setup=setup)


def after_scene(context,place,party,pack):
    result=deepcopy(place);scene=result['scene']
    scene.update(deepcopy(context['world_scene']))
    if context['spatial']['profile_id']==MAP_PROFILE:
        scene['retained_map_spatial']=deepcopy(context['spatial'])
    else:scene['offsets_u']=deepcopy(context['spatial']['authority']['route']['offsets_u'])
    for aid in scene['actors']:scene['actors'][aid]=deepcopy(context['actors'][aid])
    result['memory']={**deepcopy(result.get('memory',{})),**{group:deepcopy(scene[group]) for group in ('voice_samples','identities','disguises','documents')}}
    if '_world_survival' in context:result['memory']['survival']=deepcopy(context['_world_survival'])
    result['spatial_fingerprint']=fingerprint(context['spatial'])
    return result


def add_contact(context,pack,contact_id,at_seconds):
    scene=context['world_scene'];spec=scene['rule'].get('contacts',{}).get(contact_id)
    need(spec is not None,'WORLD_CONTACT_REQUIRED','Actual A1 contact arrangement required')
    from .effects import _refresh_conditions
    rows=[]
    for npc_id,row in spec.items():
        aid=identity('common.world.npc',[context['scope']['game_id'],context['scope']['branch_id'],npc_id])
        pid=identity('common.world.presence',[scene['instance_id'],npc_id])
        if aid not in scene['actors']:
            actor=actors.creature(aid,row['template_key'],pack,context['scope'],scene['instance_id'])
            scene['actors'][aid]=deepcopy(actor);context['actors'][aid]=actor;context['actor_origins'][aid]=deepcopy(actor)
            scene['offsets_u'][aid]=row['offset_u'];scene['factions'][aid]='friendly';scene['baseline_conditions'][aid]=[]
            scene['presences'][pid]={'presence_id':pid,'npc_id':npc_id,'entity_id':aid,'name':row['name'],'attitude':'friendly',
                'language':row['language'],'arrived_at_seconds':at_seconds,'contact_id':contact_id,'source_ref':scene['instance_id']}
            context['combat']['participants'].append({'entity_id':aid,'controller':'hostile_ai','faction_id':'friendly'})
        rows.append({key:deepcopy(scene['presences'][pid][key]) for key in ('presence_id','npc_id','entity_id','name','attitude')})
    return {'kind':'contact','contact_id':contact_id,'presences':rows}


def movement(context,actor_id,anchor_id,pack,mode=None):
    from .world_passives import normal_climb
    need(context['spatial']['profile_id']==ABSTRACT_PROFILE,'WORLD_MAP_ANCHOR_REQUIRED',
        '地图终场位置已保留；一维锚点没有精确地图对应，请沿当前已知的房间路线旅行。')
    scene=context['world_scene'];anchor=scene['anchors'].get(anchor_id)
    need(anchor is not None,'WORLD_ANCHOR','One current known fixed source anchor required')
    aid=actor_id;offsets=context['spatial']['authority']['route']['offsets_u'];start=offsets[aid];end=anchor['offset_u']
    need(start!=end,'WORLD_POSITION_UNCHANGED','Actor already occupies this anchor')
    selected_mode=mode;need(selected_mode in (None,'walk','climb'),'MOVEMENT_MODE','Supported source movement mode required')
    connector=scene['rule'].get('connector');climbing=False
    lower=scene['anchors']['ship.C1.deck.'+connector['from_anchor']]['offset_u'] if connector else None
    upper=scene['anchors']['ship.C1.deck.'+connector['to_anchor']]['offset_u'] if connector else None
    if connector and min(start,end)<upper and max(start,end)>lower:
        need(selected_mode in (None,'climb') and start in (lower,upper) and end in (lower,upper),
            'CLIMB_ANCHOR_REQUIRED','Use the actual mast foot or ladder top before this finite climb')
        climbing=True;selected_mode='climb'
    else:
        need(selected_mode in (None,'walk'),'MOVEMENT_MODE','This source leg is ordinary supported walking');selected_mode='walk'
    actor=context['actors'][aid];body=actor['body'];need(body['hp']>0 and not body['death']['dead']
        and not set(body['conditions']) & {'prone','restrained','grappled','paralyzed','incapacitated','unconscious','frightened_frozen'},
        'MOVEMENT_DISABLED','Current actual body cannot perform this source movement')
    radius=body['physical_template']['radius_u']
    for other,offset in offsets.items():
        if other==aid or context['actors'][other]['body']['hp']<=0:continue
        separation=radius+context['actors'][other]['body']['physical_template']['radius_u']
        need(abs(end-offset)>=separation,'KNOWN_BLOCKED','Actual source destination is occupied')
        if context['world_scene']['factions'].get(other)=='foes':need(not min(start,end)<offset<max(start,end),'KNOWN_BLOCKED','A current hostile body blocks this ordered source path')
    speed=actor['projection']['movement_speed_u'];extra=1 if not climbing or normal_climb(actor,pack) else 2
    multiplier=extra+scene['rule']['terrain_multiplier']-1
    cost=abs(end-start)*multiplier;seconds=(cost*6+speed-1)//speed
    plan={'actor_id':aid,'anchor_id':anchor_id,'mode':selected_mode,'distance_u':abs(end-start),'movement_cost_u':cost,
        'duration_seconds':seconds,'from_u':start,'to_u':end,'second_story_normal_speed':climbing and normal_climb(actor,pack),
        'source_ref':scene['instance_id'],'connector_id':connector['connector_id'] if climbing else None}
    from .world_relocation import preflight
    return preflight(context,plan,pack)
