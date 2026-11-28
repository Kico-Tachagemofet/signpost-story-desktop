"""One installed C4 contact placement from an actual logical arrival/pending."""
from copy import deepcopy
from service.combat_rules.validator import fingerprint
from . import RUNTIME_VERSION, EXECUTION_PROFILE, ABSTRACT_PROFILE
from .contracts import exact, identity, need


def derive(party, world, pack, scope, pending_id=None):
    """Pure historical derivation; current linked/cleared admission is separate."""
    rule = pack.source_material['c4_encounter']; place = world['scene_source']
    need(world['spatial'] is None and place.get('kind') == 'logical_arrival' and exact(place.get('scope'), scope)
         and place.get('location_id') == rule['location_id'] and place.get('room_id') == rule['room_id']
         and sorted(place.get('participants') or []) == sorted(u['entity_id'] for u in party.values()),
        'C4_ARRIVAL_REQUIRED', 'The actual complete party must have arrived in C4 before this encounter placement')
    matches = [row for row in world['receipts'] if row['operation'] == 'transit'
        and row['source']['position_source']['kind'] == 'room'
        and row['source']['position_source']['receipt']['receipt_id'] == place['receipt_id']]
    need(len(matches) == 1, 'C4_ARRIVAL_REQUIRED', 'One actual retained C4 arrival source is required')
    arrival_world = matches[0]; arrival = arrival_world['source']['position_source']['receipt']
    need(arrival.get('action_id') == 'room.enter' and arrival.get('target_id') == rule['room_id']
         and arrival.get('result', {}).get('route_id') == rule['arrival_route_id'],
        'C4_ARRIVAL_REQUIRED', 'This placement uses the actual captain-door entrance, not another room or floor hole')
    pending = [p for p in arrival['result']['pending_encounters'] if p['encounter_id'] == rule['encounter_id']
        and (pending_id is None or p['pending_id'] == pending_id)]
    need(len(pending) == 1, 'C4_PENDING_REQUIRED', 'The actual arrival must own this exact two-zombie pending encounter')
    pending = pending[0]
    roles = pack.source_material['world_transit']['traversal_policy']['encounters']
    role = next(row for row in roles if row['id'] == rule['encounter_id'])
    need(pending['location_id'] == rule['location_id'] and pending['room_id'] == rule['room_id']
         and pending['scene_id'] == scope['scene_id'] and pending['game_id'] == scope['game_id']
         and pending['branch_id'] == scope['branch_id'] and pending['owner_receipt_id'] == arrival['receipt_id']
         and pending['request_id'] == arrival['request_id'] and pending['owner_type'] == 'engine.play'
         and pending['source_policy_sha256'] == pack.source_material['world_transit']['traversal_policy_revision']
         and exact(pending['roster'], role['roster']) and exact(pending['source'], role['source'])
         and len(pending['roster']) == 1 and pending['roster'][0]['count'] == rule['count'] == 2
         and pending['roster'][0]['template_key'] == 'stormwreck_zombie_2014'
         and pending['roster'][0]['template_fingerprint'] == fingerprint(pack.source_material['templates']['stormwreck_zombie_2014']),
        'C4_PENDING_REQUIRED', 'The source must retain the actual C4 identity and approved pair of zombies')
    attempts = []
    for receipt in world['receipts']:
        if receipt['receipt_id'] == arrival_world['receipt_id']: break
        if receipt['operation'] != 'operation': continue
        mechanical = receipt['source']['mechanical']
        if mechanical['source_key'] == rule['source_key'] and exact(mechanical['scope'], scope):
            need(mechanical['result'].get('kind') == 'module_check' and mechanical['result'].get('attempt_completed') is True,
                'C4_ATTEMPT_SOURCE', 'C4 alerting counts complete actual mechanical attempts')
            attempts.append(mechanical['request_id'])
    need(bool(attempts), 'C4_ATTEMPT_SOURCE', 'This captain-door entry needs its actual force-door attempt history')
    layout_key = 'door_alerted' if len(attempts) > 1 else 'cabin_unalerted'
    layout = rule['layouts'][layout_key]
    from service import party_control
    roles = party_control.canonical_names(rule['party_roles'])
    need(len(party) == len(roles), 'C4_PARTY_SOURCE', 'This adopted placement requires the actual selected two-person party')
    seat = party_control.canonical_map(list(party), roles)
    foe_ids = [identity('common.C4.zombie', [scope, pending['pending_id'], i]) for i in range(2)]
    ids = {seat[name]: unit['entity_id'] for name, unit in party.items()}
    ids.update({'zombie.' + str(i): aid for i, aid in enumerate(foe_ids)})
    source_ref = identity('common.C4.placement', [scope, pending['pending_id'], arrival_world['receipt_id'],
        rule['adoption_id'], layout_key, attempts])
    route_id = identity('common.C4.route', [scope, pending['pending_id']])
    known = sorted(ids.values()); support = rule['support_adoption']
    setup = {'source_ref': source_ref, 'route_id': route_id,
        'offsets_u': {ids[name]: offset for name, offset in layout.items()}, 'known_by': {aid: known[:] for aid in known},
        'area_basis': {'kind': support['kind'], 'source_ref': source_ref, 'route_id': route_id,
            'support_id': support['support_id'], 'elevation_u': support['elevation_u'], 'line_of_effect': support['line_of_effect']},
        'center_bounds_u': deepcopy(rule['center_bounds_u'])}
    module = {'id': pending['pending_id'], 'encounter_id': pending['encounter_id'],
        'source_policy_sha256': pending['source_policy_sha256'], 'location_id': pending['location_id'], 'room_id': pending['room_id']}
    return {'contract_version': 'common-C4-encounter-source/1',
        'selection': {'runtime_version': RUNTIME_VERSION, 'execution_profile': EXECUTION_PROFILE,
            'content_pin': pack.pin['content_fingerprint'], 'spatial_profile': ABSTRACT_PROFILE},
        'encounter': {'enemies': [{'actor_id': aid, 'statblock': rule['statblock']} for aid in foe_ids]},
        'spatial_source': {'source_ref': source_ref, 'before_world_fingerprint': fingerprint(world),
            'abstract_setup': setup, 'positions': None, 'scenario_id': None}, 'module_encounter': module,
        'placement': {'adoption_id': rule['adoption_id'], 'layout_key': layout_key, 'attempt_owner_ids': attempts,
            'center_bounds_u': deepcopy(rule['center_bounds_u']), 'arrival_world_receipt_id': arrival_world['receipt_id'],
            'arrival_play_receipt_id': arrival['receipt_id']}}


def current(host_state, party, world, pack, scope, pending_id=None):
    value = derive(party, world, pack, scope, pending_id)
    play = host_state.get('stormwreck_play') or {}; module = value['module_encounter']
    need('encounter.link.' + module['id'] not in play.get('facts', {})
         and 'encounter.cleared.' + module['encounter_id'] not in play.get('facts', {}),
        'C4_ENCOUNTER_ALREADY_BOUND', 'This pending encounter is already linked or resolved; original begin is read-only')
    sources = [r['receipt'] for r in play.get('requests', {}).values()
        if r.get('receipt', {}).get('receipt_id') == value['placement']['arrival_play_receipt_id']]
    arrivals = [r['source']['position_source']['receipt'] for r in world['receipts'] if r['operation'] == 'transit'
        and r['receipt_id'] == value['placement']['arrival_world_receipt_id']]
    need(len(sources) == len(arrivals) == 1 and exact(sources[0], arrivals[0]) and sources[0]['target_id'] == module['room_id'],
        'C4_ARRIVAL_REQUIRED', 'The actual B arrival must remain retained in this Host state')
    return value


def c4_encounter_source(host_state, pack, *, scope, pending_id):
    from .world_authority import require_world
    world, _ = require_world(host_state, pack, scope)
    return current(host_state, host_state['party'], world, pack, scope, pending_id)


def validate_historical(party, world, record, pack):
    """A later linked state cannot invalidate an already-produced first placement."""
    value = derive(party, world, pack, record['state']['scope'])
    state = record['state']; setup = state['spatial']['source']['declaration'].get('setup')
    need(record['spatial_profile'] == ABSTRACT_PROFILE
         and state['spatial']['source']['source_ref'] == value['spatial_source']['source_ref']
         and exact(setup, value['spatial_source']['abstract_setup']),
        'C4_PLACEMENT_SOURCE', 'Saved C4 initial placement differs from the actual arrival and installed author declaration')
    from . import actors
    foes = {p['entity_id'] for p in state['combat']['participants'] if p['faction_id'] == 'foes'}
    need(foes == {row['actor_id'] for row in value['encounter']['enemies']}, 'C4_PLACEMENT_SOURCE', 'The saved C4 battle must retain exactly its actual pair')
    for aid in foes:
        expected = actors.creature(aid, 'stormwreck_zombie_2014', pack, state['scope'], record['combat_id'])
        actual = state['actor_origins'][aid]
        need(exact(actual['source'], expected['source']) and exact(actual['body'], expected['body']),
            'C4_PLACEMENT_SOURCE', 'The initial C4 enemy must use the actual installed zombie source and body')
