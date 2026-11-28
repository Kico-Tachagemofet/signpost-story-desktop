"""Actual B arrivals update logical place; room identity never invents range."""
from copy import deepcopy
from service.combat_rules.validator import fingerprint
from .contracts import closed, exact, need

POSITION_FIELDS = {'contract_version', 'kind', 'receipt', 'participants'}


def climb_allowed(profile, body, selected, params, pack):
    """The source explicitly lets these actual humanoid PCs use easy rigging.

    This is physical eligibility. B still owns the finite route, its state
    gates and its adopted time; it grants neither arbitrary walls nor a speed.
    """
    rule = pack.source_material['world_transit']['ordinary_climb']
    from service.combat_runtime import bridge as old_bridge
    try:
        race, subrace = old_bridge.resolve_race(selected.get('race'), selected.get('subrace'))
    except Exception:
        return False
    return (rule['rule'] == 'source_easy_rigging' and rule['check'] is None
        and profile['actor_id'] in rule['selected_actor_ids']
        and (race, subrace) in (('半精灵', None), ('精灵', '高等精灵'))
        and params['movement_speed_u'] > 0 and body['hp'] > 0 and not body['death']['dead']
        and not set(body['conditions']) & {'incapacitated', 'paralyzed', 'stunned', 'unconscious',
            'restrained', 'grappled', 'petrified', 'prone', 'frightened', 'frightened_frozen'})


def validate_source(party, world, scope, source, clock, pack):
    closed(source, POSITION_FIELDS, 'WORLD_POSITION_SOURCE')
    need(source['contract_version'] == 'common-world-position-source/1' and source['kind'] in ('room', 'journey'),
        'WORLD_POSITION_SOURCE', 'An explicit actual room or journey arrival is required')
    ids = sorted(u['entity_id'] for u in party.values())
    need(source['participants'] == ids and len(ids) == len(set(ids))
         and sorted(clock.get('travelers') or []) == ids,
        'WORLD_POSITION_PARTICIPANTS', 'The actual whole traveling party must match this arrival')
    receipt = source['receipt']; adoption = pack.source_material['world_transit']
    need(type(receipt) is dict and receipt.get('game_id') == scope['game_id'] and receipt.get('branch_id') == scope['branch_id']
         and receipt.get('request_id') == clock['request_id'] and type(receipt.get('source_revision')) is int
         and receipt['source_revision'] == clock['source_revision'] and receipt.get('intent', {}).get('request_id') == clock['request_id'],
        'WORLD_POSITION_SOURCE', 'The actual B owner, unique clock and Host revision must agree')
    if source['kind'] == 'room':
        result = receipt.get('result') or {}; intent = receipt.get('intent') or {}; binding = clock.get('owned_source') or {}
        row = next((r for r in adoption['traversal_policy']['routes'] if r['id'] == result.get('route_id')), None)
        need(row is not None and receipt.get('schema') == 'stormwreck-play-receipt/6' and receipt.get('action_id') == 'room.enter'
             and receipt.get('scene_id') == scope['scene_id'] == clock['commit_scene_id'] == clock['origin_scene_id']
             and receipt.get('location_id') == row['location_id'] and receipt.get('actor_id') in ids
             and exact(intent, {'request_id': clock['request_id'], 'action_id': 'room.enter', 'target_id': row['to'], 'parameters': {}})
             and receipt.get('target_id') == row['to'] and result.get('from') == row['from'] and result.get('room_id') == row['to']
             and result.get('duration_seconds') == row['duration_seconds'] == clock['duration_seconds']
             and result.get('time_kind') == row['kind'] and exact(result.get('source'), row['source'])
             and exact(result.get('path_nodes'), row['path_nodes'])
             and receipt.get('traversal_policy_sha256') == adoption['traversal_policy_revision']
             and binding.get('kind') == 'stormwreck.room_operation/3' and binding.get('action_id') == 'room.enter'
             and exact(receipt.get('time_source'), binding) and binding.get('owner_receipt_id') == receipt.get('receipt_id')
             and binding.get('route_id') == row['id'] and binding.get('from_room_id') == row['from'] and binding.get('to_room_id') == row['to']
             and binding.get('traversal_policy_sha256') == adoption['traversal_policy_revision']
             and binding.get('clock_receipt_id') == clock['receipt_id'] and binding.get('request_id') == clock['request_id'],
            'WORLD_POSITION_SOURCE', 'The actual room owner must use its installed route and the same B clock')
        from .world_ports import _traversal
        caps = [_traversal(party, pack, scope, unit['entity_id']) for unit in party.values()]
        refs = result.get('movement_evidence_fingerprints')
        need(all(cap['movement'][row['mode']] for cap in caps)
             and type(refs) is list and len(refs) == len(caps)
             and sorted(refs) == sorted(cap['evidence_fingerprint'] for cap in caps),
            'WORLD_POSITION_CAPABILITY', 'This actual route needs each participant current source-backed movement')
        origin = {'scope': deepcopy(scope), 'location_id': row['location_id'], 'room_id': row['from']}
        destination = {'location_id': row['location_id'], 'room_id': row['to']}
    else:
        intent = receipt.get('intent') or {}; transition = receipt.get('scene_transition') or {}; result = receipt.get('result') or {}
        row = next((r for r in adoption['journey_policy']['routes'] if r['id'] == intent.get('route_id')), None)
        entries = adoption['traversal_policy']['site_entries']
        need(row is not None and receipt == clock and receipt.get('schema') == 'stormwreck-journey-receipt/6'
             and intent.get('action_id') == 'journey.travel' and receipt.get('policy_sha256') == adoption['journey_policy_revision']
             and receipt.get('traversal_policy_sha256') == adoption['traversal_policy_revision']
             and receipt.get('commit_scene_id') == scope['scene_id'] == transition.get('destination_scene_id')
             and receipt.get('origin_scene_id') == transition.get('origin_scene_id')
             and transition.get('from_location_id') == row['from'] and transition.get('to_location_id') == row['to']
             and row['duration_seconds'] == receipt.get('duration_seconds') and exact(result.get('route'), row)
             and transition.get('arrival_room_id') == result.get('arrival_room_id')
             and (row['to'] not in entries or transition['arrival_room_id'] == entries[row['to']]),
            'WORLD_POSITION_SOURCE', 'The actual journey arrival must retain its installed route, scene and unique clock')
        origin = {'scope': {**scope, 'scene_id': receipt['origin_scene_id']}, 'location_id': row['from'], 'room_id': None}
        destination = {'location_id': row['to'], 'room_id': transition['arrival_room_id']}
    previous = world['scene_source']
    need(exact(previous['scope'], origin['scope']), 'WORLD_POSITION_SOURCE', 'The actual departure scene must match the settled world')
    if previous.get('kind') in ('logical_arrival','world_scene') and previous.get('location_id') is not None:
        need(previous['location_id'] == origin['location_id']
             and (source['kind'] == 'journey' or previous['room_id'] == origin['room_id']),
            'WORLD_POSITION_SOURCE', 'This route must depart from the actual last logical arrival')
    return origin, {'scope': deepcopy(scope), 'spatial_fingerprint': None, 'kind': 'logical_arrival',
        **destination, 'participants': ids, 'receipt_id': receipt['receipt_id']}


def current_source(host_state, source, origin):
    receipt = source['receipt']
    need(receipt['source_revision'] == (host_state.get('meta') or {}).get('host_revision')
         and origin['location_id'] == (host_state.get('campaign') or {}).get('location'),
        'WORLD_POSITION_SOURCE', 'The actual unsaved arrival must extend this current Host revision and departure location')
    position = (host_state.get('stormwreck_play') or {}).get('position')
    if source['kind'] == 'room' and type(position) is dict and position.get('location_id') == origin['location_id']:
        need(position.get('scene_id') == origin['scope']['scene_id'] and position.get('room_id') == origin['room_id'],
            'WORLD_POSITION_SOURCE', 'The actual room operation must depart from its current saved room')
