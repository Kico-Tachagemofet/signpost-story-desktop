"""An authored stair connection uses the common movement debit and frames."""
from copy import deepcopy
from .contracts import need, closed, identity


def plan(before, actor_id, target_id, request_id, command, pack):
    from .space.map import _view
    from .actors import weapon
    from service.combat_runtime.scene_interactions import connection
    closed(command, {'direction', 'displacement_u', 'destination', 'connection_id'}, 'COMMON_MOVE_COMMAND')
    need(command['direction'] == 'connection' and command['displacement_u'] is command['destination'] is None and target_id == actor_id,
         'COMMON_MOVE_COMMAND', 'A connection retains its own actor and actual stair source')
    current = _view(before['spatial'], before['actors'], before['factions'])
    from .perception import illuminate
    illuminate(current, pack)
    if 'observer_entities' in before:
        next(k for k in current['scene']['knowledge'] if k['observer_id']==actor_id)['entity_observations']=deepcopy(before['observer_entities'])
    row = connection(current, actor_id, command['connection_id'], pack)
    connection(current, actor_id, command['connection_id'], pack, actual=True)
    distance = row['movement_cost_u']
    boundaries = []
    from service.combat_runtime import layered2d
    for aid, actor in before['actors'].items():
        if aid == actor_id or before['factions'][aid] == before['factions'][actor_id] or actor['body']['hp'] <= 0: continue
        known = next(k for k in current['scene']['knowledge'] if k['observer_id'] == actor_id)
        if not any(o['entity_id'] == aid and o['visibility'] == 'current' for o in known['entity_observations']): continue
        equipped = next((w for w in actor['body']['equipment'] if w['equipped']), None)
        if equipped is None: continue
        reach = weapon(actor, equipped['instance_id'], pack)['reach_u']
        answer = layered2d.answer(current, actor_id, {'type': 'range', 'actor_id': actor_id, 'target_id': aid,
            'measurement': 'footprint_edge_3d', 'maximum_u': reach, 'maximum_height_delta_u': None}, pack)
        if answer['within_range']:
            boundaries.append({'event_id': identity('common.connection.oa', [request_id, aid]),
                'type': 'opportunity', 'subject_id': aid, 'distance_u': 0})
    # The adopted stair has no modeled midpoint. Source regions therefore
    # leave at the old landing and enter at the paid terminal landing.
    from .areas import covered
    destination=deepcopy(before['spatial'])
    next(e for e in destination['authority']['entities'] if e['entity_id']==actor_id)['position']=deepcopy(row['to_position'])
    for rid,region in sorted(before['effect_regions'].items()):
        start_inside=actor_id in covered({'spatial':before['spatial'],'actors':before['actors']},region['area_proof'],pack)
        end_inside=actor_id in covered({'spatial':destination,'actors':before['actors']},region['area_proof'],pack)
        if start_inside==end_inside:continue
        kind='enter' if end_inside else 'exit'
        boundaries.append({'event_id':identity('common.connection.region',[request_id,rid,kind]),
            'type':kind,'subject_id':rid,'distance_u':distance if end_inside else 0})
    priority={'exit':0,'opportunity':1,'enter':2}
    boundaries.sort(key=lambda value:(value['distance_u'],priority[value['type']],value['subject_id']))
    path = {'kind': 'common.connection-path/1', 'connection_id': row['connection_id'], 'label': row['label'],
        'start': deepcopy(row['source_position']), 'end': deepcopy(row['to_position']),
        'distance_u': distance, 'movement_cost_u': distance, 'segments': [], 'connection': deepcopy(row)}
    return {'distance_u': distance, 'movement_cost_u': distance, 'map_path': path, 'boundaries': boundaries}


def prefix(plan, distance, processed, pack):
    path = plan['map_path']
    need(distance in (0, path['distance_u']), 'COMMON_SPATIAL_CURSOR', 'A paid stair has only its real start and terminal landing')
    return {'movement_spent_u': distance, 'map_cursor': {'connection_id': path['connection_id'], 'distance_u': distance,
        'position': deepcopy(path['end'] if distance else path['start']), 'processed_boundary_event_ids': list(processed)}}


def apply_prefixes(plan, prefixes, pack):
    from .space.map import _view
    from service.combat_runtime.movement import set_position
    from .perception import illuminate
    result = deepcopy(plan['authority_before']['spatial'])
    if not prefixes: return result
    need(prefixes == [plan['distance_u']], 'COMMON_SPATIAL_CURSOR', 'One actual terminal stair move')
    current = _view(result, plan['authority_before']['actors'], plan['authority_before']['factions'])
    set_position(current, plan['actor_id'], plan['map_path']['end'], pack)
    illuminate(current, pack)
    result['authority'] = current['scene']; result['revision'] = current['scene']['revision']
    return result
