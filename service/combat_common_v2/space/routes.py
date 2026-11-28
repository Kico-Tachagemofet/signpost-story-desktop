"""Sourced ordered-route relations for the first multi-entity abstract slice.

Offsets are a declared scalar route, never XY or a synthetic BQ scene. Arbitrary
planar placements and regions remain explicit further source capabilities.
"""
from copy import deepcopy
from itertools import combinations

from service.combat_rules.validator import fingerprint
from .. import ABSTRACT_PROFILE
from ..contracts import need, closed, exact, uint, identity


def _setup_fields(value):
    return {'source_ref', 'route_id', 'offsets_u', 'known_by'} | ({'area_basis'} if type(value) is dict and 'area_basis' in value else set())


def _area_basis(setup):
    if 'area_basis' not in setup: return
    basis = setup['area_basis']
    closed(basis, {'kind', 'source_ref', 'route_id', 'support_id', 'elevation_u', 'line_of_effect'}, 'AREA_SOURCE_REQUIRED')
    need(basis['kind'] == 'straight_supported_route' and basis['route_id'] == setup['route_id']
         and all(type(basis[key]) is str and basis[key] for key in ('source_ref', 'support_id'))
         and type(basis['elevation_u']) is int and abs(basis['elevation_u']) <= 10_000_000
         and basis['line_of_effect'] == 'clear', 'AREA_SOURCE_REQUIRED', 'Explicit sourced straight support/plane/effect line required')


def _pairs(offsets):
    return [{'entity_ids': [a, b], 'minimum_u': abs(offsets[a] - offsets[b]), 'maximum_u': abs(offsets[a] - offsets[b])}
            for a, b in combinations(sorted(offsets), 2)]


def _refresh(a):
    a['relations'] = _pairs(a['route']['offsets_u'])
    for facts in a['observers'].values():
        known = set(facts['current_ids'])
        facts['relations'] = [deepcopy(r) for r in a['relations'] if set(r['entity_ids']) <= known]


def create(scope, pack, actors, controllers, *, positions=None, abstract_setup=None, scenario_id=None):
    need(positions is None and scenario_id is None, 'SPATIAL_PROFILE_MISMATCH', 'Abstract routes consume source relations, never map positions')
    closed(abstract_setup, _setup_fields(abstract_setup), 'COMMON_ABSTRACT_SOURCE_REQUIRED')
    _area_basis(abstract_setup)
    offsets, known = abstract_setup['offsets_u'], abstract_setup['known_by']
    need(2 <= len(actors) <= 64 and type(offsets) is dict and type(known) is dict and set(offsets) == set(actors) == set(known),
         'COMMON_ABSTRACT_SOURCE_REQUIRED', 'Complete multi-entity route/observer source required')
    need(all(type(v) is int and abs(v) <= 10_000_000 for v in offsets.values())
         and all(type(abstract_setup[key]) is str and abstract_setup[key] for key in ('source_ref', 'route_id')),
         'COMMON_ABSTRACT_SOURCE_REQUIRED', 'Bounded exact source offsets/route identity required')
    entities = {aid: {'radius_u': a['body']['physical_template']['radius_u'], 'height_u': a['body']['physical_template']['height_u']} for aid, a in actors.items()}
    for a, b in combinations(sorted(actors), 2):
        need(abs(offsets[a] - offsets[b]) >= entities[a]['radius_u'] + entities[b]['radius_u'],
             'COMMON_ABSTRACT_SOURCE_REQUIRED', 'Initial actual bodies cannot overlap on a declared route')
    observers = {}
    for aid, ids in known.items():
        need(type(ids) is list and aid in ids and len(ids) == len(set(ids)) and set(ids) <= set(actors),
             'COMMON_ABSTRACT_SOURCE_REQUIRED', 'Explicit known identities required for each observer')
        observers[aid] = {'revision': 1, 'current_ids': sorted(ids), 'relations': []}
    raw = {'version': ABSTRACT_PROFILE, 'scope': deepcopy(scope), 'revision': 1, 'entities': entities, 'relations': [],
           'observers': observers, 'regions': {}, 'route': {'route_id': abstract_setup['route_id'], 'offsets_u': deepcopy(offsets)}}
    _refresh(raw)
    declaration = {'setup': deepcopy(abstract_setup), 'entities': deepcopy(entities)}
    return raw, None, {'kind': 'relational_route_source', 'source_ref': abstract_setup['source_ref'],
                      'declaration': declaration, 'source_fingerprint': fingerprint(declaration)}


def observed(spatial, observer_id, pack):
    need(observer_id in spatial['authority']['observers'], 'OBSERVER_UNKNOWN', 'Explicit observer required')
    return deepcopy(spatial['authority']['observers'][observer_id])


def range_result(spatial, actor_id, target_id, reach_u, pack):
    a, view = spatial['authority'], observed(spatial, actor_id, pack)
    relation = next((r for r in view['relations'] if r['entity_ids'] == sorted((actor_id, target_id))), None)
    need(relation is not None, 'DISTANCE_RULING_REQUIRED', 'Current sourced relation required')
    distance = max(0, relation['maximum_u'] - a['entities'][actor_id]['radius_u'] - a['entities'][target_id]['radius_u'])
    return {'within_range': distance <= reach_u, 'distance_u': distance, 'minimum_u': distance, 'maximum_u': distance, 'clear': True}


def _direction(a, actor_id, target_id, command):
    sign = 1 if a['route']['offsets_u'][target_id] >= a['route']['offsets_u'][actor_id] else -1
    return sign if command['direction'] == 'approach' else -sign


def plan(before, actor_id, target_id, request_id, command, pack):
    spatial, a = before['spatial'], before['spatial']['authority']
    validate({**deepcopy(spatial), 'movement_records': {}}, pack)
    closed(command, {'direction', 'displacement_u', 'destination'}, 'COMMON_MOVE_COMMAND')
    distance = command['displacement_u']
    need(command['direction'] in ('approach', 'withdraw') and command['destination'] is None and uint(distance) and distance > 0,
         'COMMON_MOVE_COMMAND', 'Exact known approach/withdraw source intention required')
    need(target_id in observed(spatial, actor_id, pack)['current_ids'], 'INVALID_TARGET', 'Currently observed route target required')
    need(distance <= before['movement_remaining_u'], 'INSUFFICIENT_RESOURCE', 'Actual remaining movement required')
    sign, offsets = _direction(a, actor_id, target_id, command), a['route']['offsets_u']
    start, end = offsets[actor_id], offsets[actor_id] + sign * distance
    need(abs(end) <= 10_000_000, 'COMMON_MOVE_COMMAND', 'Source route exceeds supported bounds')
    radius = a['entities'][actor_id]['radius_u']
    boundaries = []
    from ..actors import weapon
    for tid, target in before['actors'].items():
        if tid == actor_id: continue
        separation = radius + a['entities'][tid]['radius_u']
        if target['body']['hp'] > 0:
            need(abs(end - offsets[tid]) >= separation, 'KNOWN_BLOCKED', 'Route destination is occupied by an actual body')
            # A source route cannot jump through an intervening hostile body.
            if before['factions'][tid] != before['factions'][actor_id]:
                near = (offsets[tid] - start) * sign
                need(not 0 < near < distance + separation, 'KNOWN_BLOCKED', 'This ordered source route is blocked before the destination')
        if before['factions'][tid] == before['factions'][actor_id] or target['body']['hp'] <= 0 or target['body']['death']['dead']: continue
        selected = next(w for w in target['body']['equipment'] if w['equipped'])
        reach = weapon(target, selected['instance_id'], pack)['reach_u']
        if abs(start - offsets[tid]) - separation <= reach and abs(end - offsets[tid]) - separation > reach:
            exit_point = offsets[tid] + (reach + separation) * (1 if start >= offsets[tid] else -1)
            at = (exit_point - start) * sign
            if 0 <= at < distance:
                boundaries.append({'event_id': identity('abstract.boundary', [spatial, request_id, tid, at]),
                                   'type': 'opportunity', 'subject_id': tid, 'distance_u': at})
    boundaries.sort(key=lambda row: (row['distance_u'], row['subject_id']))
    for rid, region in before['effect_regions'].items():
        proof = region['area_proof']; center = proof['origin']['offset_u']; extent = proof['dimensions']['radius_u'] + radius
        for point, kind in ((center - extent, 'enter' if sign > 0 else 'exit'), (center + extent, 'exit' if sign > 0 else 'enter')):
            at = (point - start) * sign
            if 0 < at < distance or at == distance and kind == 'enter':
                boundaries.append({'event_id': identity('abstract.region_boundary', [spatial, request_id, rid, kind, at]),
                                   'type': kind, 'subject_id': rid, 'distance_u': at})
    priority = {'exit': 0, 'opportunity': 1, 'enter': 2}
    boundaries.sort(key=lambda row: (row['distance_u'], priority[row['type']], row['subject_id']))
    return {'distance_u': distance, 'movement_cost_u': distance, 'map_path': None, 'boundaries': boundaries}


def prefix(plan, distance, processed, pack):
    need(plan['map_path'] is None, 'SPATIAL_PROFILE_MISMATCH', 'Abstract cursor cannot contain BQ path')
    return {'movement_spent_u': distance, 'map_cursor': None}


def apply_prefixes(plan, prefixes, pack):
    result = deepcopy(plan['authority_before']['spatial'])
    a = result['authority']
    original = a['route']['offsets_u'][plan['actor_id']]
    sign = _direction(a, plan['actor_id'], plan['target_id'], plan['command'])
    for distance in prefixes:
        need(uint(distance) and distance <= plan['distance_u'], 'COMMON_SPATIAL_CURSOR', 'Bounded original movement prefix required')
        a['route']['offsets_u'][plan['actor_id']] = original + sign * distance
        a['revision'] += 1
        for facts in a['observers'].values(): facts['revision'] += 1
        _refresh(a)
    result['revision'] = a['revision']
    return result


def validate(spatial, pack):
    a, source = spatial['authority'], spatial['source']
    closed(a, {'version', 'scope', 'revision', 'entities', 'relations', 'observers', 'regions', 'route'}, 'COMMON_ABSTRACT_STATE')
    need(a['version'] == ABSTRACT_PROFILE and exact(a['scope'], spatial['scope']) and uint(a['revision'])
         and 2 <= len(a['entities']) <= 64 and a['regions'] == {}, 'COMMON_ABSTRACT_STATE', 'Exact multi-entity source route required')
    closed(a['route'], {'route_id', 'offsets_u'}, 'COMMON_ABSTRACT_STATE')
    need(set(a['route']['offsets_u']) == set(a['entities']) == set(a['observers'])
         and all(type(v) is int and abs(v) <= 10_000_000 for v in a['route']['offsets_u'].values())
         and exact(a['relations'], _pairs(a['route']['offsets_u'])), 'COMMON_ABSTRACT_STATE', 'All pair relations must equal the one actual source route')
    for value in a['entities'].values():
        closed(value, {'radius_u', 'height_u'}, 'COMMON_ABSTRACT_STATE')
        need(all(type(v) is int and 0 < v <= 10_000_000 for v in value.values()), 'COMMON_ABSTRACT_STATE', 'Actual source bodies required')
    for aid, facts in a['observers'].items():
        closed(facts, {'revision', 'current_ids', 'relations'}, 'COMMON_ABSTRACT_STATE')
        ids = facts['current_ids']
        need(uint(facts['revision']) and type(ids) is list and ids == sorted(set(ids)) and aid in ids and set(ids) <= set(a['entities'])
             and exact(facts['relations'], [r for r in a['relations'] if set(r['entity_ids']) <= set(ids)]), 'COMMON_ABSTRACT_STATE', 'Exact current observed relations required')
    closed(source, {'kind', 'source_ref', 'declaration', 'source_fingerprint'}, 'COMMON_ABSTRACT_SOURCE_REQUIRED')
    closed(source['declaration'], {'setup', 'entities'}, 'COMMON_ABSTRACT_SOURCE_REQUIRED')
    setup = source['declaration']['setup']
    closed(setup, _setup_fields(setup), 'COMMON_ABSTRACT_SOURCE_REQUIRED')
    _area_basis(setup)
    need(source['kind'] == 'relational_route_source' and source['source_ref'] == setup['source_ref']
         and a['route']['route_id'] == setup['route_id'] and set(setup['offsets_u']) == set(a['entities'])
         and all(type(v) is int for v in setup['offsets_u'].values()) and source['source_fingerprint'] == fingerprint(source['declaration'])
         and exact(source['declaration']['entities'], a['entities'])
         and exact({aid: sorted(ids) for aid, ids in setup['known_by'].items()}, {aid: f['current_ids'] for aid, f in a['observers'].items()}),
         'COMMON_ABSTRACT_SOURCE_REQUIRED', 'Original source route/body/knowledge declaration required')


def validate_origin(spatial, pack):
    """The first historical checkpoint must actually start at its source route."""
    validate(spatial, pack)
    a = spatial['authority']
    need(a['revision'] == spatial['revision'] == 1
         and exact(a['route']['offsets_u'], spatial['source']['declaration']['setup']['offsets_u'])
         and all(f['revision'] == 1 for f in a['observers'].values()),
         'COMMON_ABSTRACT_SOURCE_REQUIRED', 'Initial route checkpoint differs from its declared source')
