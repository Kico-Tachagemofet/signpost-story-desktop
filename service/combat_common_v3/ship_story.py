"""Application-owned formal ship placement over the approved C6 geometry."""
from copy import deepcopy
import json
from pathlib import Path
from service.combat_rules.validator import fingerprint
from . import MAP_PROFILE, ABSTRACT_PROFILE
from .contracts import exact, need, identity

FORMAL_SHIP = 'compass_rose_layered_2d_story'
DECLARATION = Path(__file__).resolve().parents[1] / 'data/stormwreck-ship-story-v1.json'


def declaration():
    value = json.loads(DECLARATION.read_text(encoding='utf-8'))
    need(value.get('schema') == 'stormwreck-ship-story/1' and value.get('scenario_id') == FORMAL_SHIP, 'SHIP_STORY_SOURCE', 'Actual application ship declaration required')
    return value


def recipe(pack, scenario_id):
    if scenario_id != FORMAL_SHIP: return pack.spatial_recipes[scenario_id]
    from service.combat_content.maps.stormwreck_v1.layered2d import SHIP
    source = declaration(); value = deepcopy(pack.spatial_recipes[SHIP])
    value.update(scenario_id=FORMAL_SHIP, title=source['title'], source=source['adoption'])
    return value


def _placement(rule,key):
    if 'layouts' not in rule:return None,rule
    need(key in rule['layouts'],'SHIP_STORY_LAYOUT_REQUIRED','当前船长室来源尚未提供已选的警觉布局。')
    return key,rule['layouts'][key]


def option(host_state, world, pack, source):
    """Return the paired current map source, or one concrete retention reason."""
    place = world['scene_source']; room = place.get('room_id'); declared = declaration(); rule = declared['rooms'].get(room)
    if rule is None or source['module_encounter']['encounter_id'] != rule['encounter_id']:
        return None, '本场高桅空间不在已接的沉船平面图中，继续使用简化空间。'
    if place.get('kind') != 'world_scene':
        return None, '这份旧逻辑到达尚未保存当前房间的完整地图观察与门态来源，保留简化空间。'
    spatial = world.get('spatial'); scene = place.get('scene') or {}
    layout_key,placement=_placement(rule,source['placement'].get('layout_key'))
    mapped=spatial is not None and spatial['profile_id']==MAP_PROFILE
    if not mapped and any(row.get('status') == 'active' and row.get('recipe_key') in ('cloud_daggers','minor_illusion')
           and row.get('source_data', {}).get('parameters', {}).get('world_scene_instance_id') == scene.get('instance_id') for row in world['effects'].values()):
        return None, '当前房间仍有持续空间效果，缺少可精确对应的二维原点；保留原模式及其效果。'
    party_ids = [unit['entity_id'] for unit in host_state['party'].values()]
    enemies = [row['actor_id'] for row in source['encounter']['enemies']]
    if len(party_ids) > len(placement['party_positions']) or len(enemies) != len(placement['enemy_positions']):
        return None, '当前完整名册尚无对应的沉船摆位声明，保留原模式。'
    if mapped:
        retained = {row['entity_id']: row['position'] for row in spatial['authority']['entities']}
        if not all(aid in retained for aid in party_ids + enemies):
            return None, '当前地图中的同一批角色位置尚不能完整对应下一场，保留原模式。'
        positions = {aid: deepcopy(retained[aid]) for aid in party_ids + enemies}
    else:
        if scene and spatial is not None:
            expected = scene.get('rule', {}).get('party_offsets', {})
            offsets = spatial['authority']['route']['offsets_u']
            if any(name in expected and offsets[unit['entity_id']] != expected[name] for name, unit in host_state['party'].items()):
                return None, '角色已在本房间实际移动，当前位置没有已采用的二维对应；保留原模式。'
        positions = {aid: deepcopy(point) for aid, point in zip(party_ids, placement['party_positions'])}
        positions.update({aid: deepcopy(point) for aid, point in zip(enemies, placement['enemy_positions'])})
    facts = (host_state.get('stormwreck_play') or {}).get('facts', {})
    story = {'source_ref': declared['source_ref'], 'declaration_fingerprint': fingerprint(declared), 'room_id': room,
        'arrival_source': deepcopy(place.get('receipt_id') or scene.get('arrival_source', {}).get('receipt', {}).get('receipt_id')),
        'scene_instance_id': scene.get('instance_id'), 'layout_key':layout_key, 'known_surfaces': deepcopy(rule['known_surfaces']),
        'captain_door_open': bool(facts.get('door.C4.unbarred')),
        'initial_knowledge': deepcopy(spatial['authority']['knowledge']) if mapped else None,
        'door_states': {row['door_id']:row['state'] for row in spatial['authority']['doors']} if mapped else None,
        'abstract_setup': deepcopy(source['spatial_source'].get('abstract_setup')),
        'world_scene': deepcopy(source['spatial_source']['abstract_setup'].get('world_scene')) if source['spatial_source'].get('abstract_setup') else None}
    value = deepcopy(source); value['selection']['spatial_profile'] = MAP_PROFILE
    value['spatial_source'] = {'source_ref': identity('common.ship.arrival', [source['spatial_source']['source_ref'], story, positions]),
        'before_world_fingerprint': fingerprint(world), 'abstract_setup': None, 'positions': positions, 'scenario_id': FORMAL_SHIP,
        'map_source': story}
    value['placement']['map_source'] = deepcopy(story)
    return value, None


def apply_source(spatial, story, pack):
    scene = spatial['authority']; metadata = spatial['map_runtime']
    need(spatial['profile_id'] == MAP_PROFILE and metadata['scenario_id'] == FORMAL_SHIP and type(story) is dict,
         'SHIP_STORY_SOURCE', 'Formal map requires its actual current arrival source')
    metadata['story_source'] = deepcopy(story)
    metadata['world_scene'] = deepcopy(story.get('world_scene'))
    if story.get('world_scene') is not None:
        scene['ambient_light'] = story['world_scene']['light']
        for row in metadata.get('policy_metadata',{}).get('regional_ambient',[]):row['lighting']=story['world_scene']['light']
    for door in scene['doors']:
        retained=(story.get('door_states') or {}).get(door['door_id'])
        if retained is not None:door['state']=retained
        elif 'captain' in door['door_id'] and story['captain_door_open']: door['state'] = 'open'
    allowed = set(story['known_surfaces'])
    retained={row['observer_id']:row for row in story.get('initial_knowledge') or []}
    unrevealed=set((story.get('world_scene') or {}).get('unrecognized_actor_ids',[]))
    for known in scene['knowledge']:
        previous=retained.get(known['observer_id'])
        if previous is not None:known.update(deepcopy(previous))
        else:known['entity_observations']=[row for row in known['entity_observations'] if row['entity_id']==known['observer_id']]
        known['entity_observations']=[row for row in known['entity_observations'] if row['entity_id']==known['observer_id'] or row['entity_id'] not in unrevealed]
        geometry = known['geometry_snapshot']
        geometry['surfaces'] = [s for s in geometry['surfaces'] if s['surface_id'] in allowed]
        # Layers are disclosed by the current room/known stair source. Walls
        # remain actual geometry; enemy sight still comes from real BQ rays.
        layers = {s['layer_id'] for s in geometry['surfaces']}
        geometry['obstacles'] = [o for o in geometry['obstacles'] if metadata['obstacle_layers'].get(o['obstacle_id']) in layers]
        obstacle_ids={row['obstacle_id'] for row in geometry['obstacles']}
        known['door_observations'] = [row for row in known['door_observations'] if row['last_known_state']['obstacle_id'] in obstacle_ids]
        for row in known['door_observations']:
            row['last_known_state'] = deepcopy(next(d for d in scene['doors'] if d['door_id'] == row['door_id']))
        for group in ('object','light'):
            known[group+'_observations']=[row for row in known[group+'_observations'] if row['last_known_state']['position']['layer_id'] in layers]
        known['region_observations']=[row for row in known['region_observations'] if (row['last_known_state']['area'].get('layer_id')
            or (row['last_known_state']['area'].get('center') or row['last_known_state']['area'].get('origin') or {}).get('layer_id')) in layers]
        known['ambient_light_snapshot'] = scene['ambient_light']
    spatial['source']['declaration']['story_source'] = deepcopy(story)
    spatial['source']['source_fingerprint'] = fingerprint(spatial['source']['declaration'])
    return spatial


def rebind_arrival(party,scene,pack,scope,arrival):
    """A real logical return supplies new party landings, not old route offsets."""
    from . import actors,space
    from service.party_control import controller
    old=scene['retained_map_spatial'];rule=declaration()['rooms'].get(arrival['room_id'])
    need(rule is not None,'WORLD_MAP_ARRIVAL_REQUIRED','本次实际返回尚无正式房间地图声明。')
    layout_key,placement=_placement(rule,scene['rule'].get('layout_key'))
    need(len(party)<=len(placement['party_positions']),'WORLD_MAP_ARRIVAL_REQUIRED','本次实际返回尚无完整队伍的正式地图落点。')
    current=deepcopy(scene['actors']);controls={aid:{'controller':'hostile_ai','faction_id':scene['factions'][aid]} for aid in current}
    positions={row['entity_id']:deepcopy(row['position']) for row in old['authority']['entities']}
    for (name,unit),point in zip(party.items(),placement['party_positions']):
        aid=unit['entity_id'];current[aid]=actors.pc(name,unit,pack,scope,scene['instance_id'])
        controls[aid]={'controller':controller(party,aid),'faction_id':'party'};positions[aid]=deepcopy(point)
    need(set(current)<=set(positions),'WORLD_MAP_ARRIVAL_REQUIRED','已存地图尚不能完整保留当前房间的同一批角色位置。')
    story=deepcopy(old['source']['declaration']['story_source'])
    story.update(arrival_source=arrival['receipt_id'],layout_key=layout_key,initial_knowledge=deepcopy(old['authority']['knowledge']),
        door_states={row['door_id']:row['state'] for row in old['authority']['doors']})
    story['world_scene'].update(light=scene['light'],sunlight=scene['sunlight'],unrecognized_actor_ids=deepcopy(scene['unrecognized_actor_ids']))
    result=space.create(MAP_PROFILE,scope,pack,current,controls,positions={aid:positions[aid] for aid in current},scenario_id=FORMAL_SHIP)
    apply_source(result,story,pack)
    from .perception import illuminate
    native={'scene':result['authority'],'map_runtime':result['map_runtime'],'actors':current,'observed_threats':{},
        'combat':{'participants':[{'entity_id':aid,**row} for aid,row in controls.items()]}}
    illuminate(native,pack)
    scene['retained_map_spatial']=result
