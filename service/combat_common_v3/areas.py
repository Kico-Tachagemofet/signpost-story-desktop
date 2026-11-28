"""Source-bound supported area placements; abstract mode never creates XY."""
from . import perception
from copy import deepcopy
from service.combat_rules.validator import fingerprint
from . import ABSTRACT_PROFILE
from .contracts import need, closed, exact, make, document, checked_hash
from . import space


def dimensions(kind):
    if kind == 'cloud_daggers': return {'radius_u': 7000, 'height_u': 5000}
    if kind == 'faerie_fire': return {'edge_u': 20000}
    need(kind == 'minor_illusion', 'MISSING_RESOLVER', 'Only the selected source area shapes are installed')
    return {'duration_ms': 60000, 'solid': False}


def _map_view(state, pack=None):
    if pack is not None: return perception.layered_view(state, pack)
    return {'scene': deepcopy(state['spatial']['authority']), 'map_runtime': deepcopy(state['spatial']['map_runtime']),
            'actors': state['actors'], 'combat': state['combat'], 'observed_threats': {}}


def _origin(state, aid, anchor_id, pack):
    spatial = state['spatial']
    from .map_actions import anchor_point, resolve_command
    chosen = anchor_point(anchor_id)
    if chosen is not None:
        from . import MAP_PROFILE
        from service.combat_space.geometry import distance_3d
        from service.combat_runtime import layered2d
        need(spatial['profile_id'] == MAP_PROFILE, 'POINT_NOT_KNOWN', 'Area origin requires map mode')
        resolved, supports = resolve_command(state, pack, {'action': 'cast', 'actor_id': aid, 'point': chosen})
        need(not supports and resolved['point'] == chosen, 'POINT_NOT_KNOWN', 'Area origin requires one actual known support')
        view = _map_view(state, pack)
        caster = layered2d.selected_entity(view, aid, aid, aid)
        need(distance_3d(caster['position'], chosen) <= 60000, 'OUT_OF_RANGE', 'Actual selected origin is beyond60ft')
        line = layered2d.answer(view, aid, {'type': 'line_of_effect', 'actor_id': aid, 'target': chosen, 'penetration_rule_id': 'runtime.solid.v1'}, pack)
        need(line['clear'], 'KNOWN_BLOCKED', 'Actual source geometry blocks the selected area origin')
        return {'kind': 'layered_supported_origin', 'position': deepcopy(chosen)}
    setup=spatial.get('source',{}).get('declaration',{}).get('setup',{})
    fixed=setup.get('world_scene',{}).get('anchors',{}).get(anchor_id)
    need((anchor_id in state['actors'] or fixed is not None) and perception.visible(state, aid, anchor_id, pack),
         'AREA_SOURCE_REQUIRED','Select one actually known actor support or fixed source anchor')
    if spatial['profile_id'] == ABSTRACT_PROFILE:
        setup = spatial['source']['declaration']['setup']; basis = setup.get('area_basis')
        closed(basis, {'kind', 'source_ref', 'route_id', 'support_id', 'elevation_u', 'line_of_effect'}, 'AREA_SOURCE_REQUIRED')
        need(basis['kind'] == 'straight_supported_route' and basis['route_id'] == setup['route_id']
             and type(basis['support_id']) is str and basis['support_id'] and type(basis['source_ref']) is str and basis['source_ref']
             and type(basis['elevation_u']) is int and basis['line_of_effect'] == 'clear', 'AREA_SOURCE_REQUIRED', 'Actual same straight route/support/elevation/effect-line source required')
        offsets = spatial['authority']['route']['offsets_u']
        offset=fixed['offset_u'] if fixed is not None else offsets[anchor_id]
        from .support_geometry import center_distance,point
        geometry=setup.get('world_scene',{}).get('supports',[])
        need(center_distance(offsets[aid],offset,geometry)<=60000,'OUT_OF_RANGE','Actual area origin is beyond60ft')
        _,height,support=point(offset,geometry)
        need(support!='rigging','AREA_SOURCE_REQUIRED','An area origin needs an actual standing support, not a rope midpoint')
        return {'kind': 'source_route_origin', 'route_id': basis['route_id'], 'offset_u':offset,
                'support_id':support if geometry else basis['support_id'],'elevation_u':height if geometry else basis['elevation_u'],'source_ref':basis['source_ref']}
    from service.combat_runtime import layered2d
    from service.combat_space.geometry import distance_3d, on_plane
    need(anchor_id in state['actors'],'AREA_SOURCE_REQUIRED','地图施法需要实际角色支撑点或已知地图落点；旧一维锚点没有地图对应。')
    view = _map_view(state, pack)
    anchor = layered2d.selected_entity(view, aid, anchor_id, aid)
    caster = layered2d.selected_entity(view, aid, aid, aid)
    origin = deepcopy(anchor['position'])
    surface = next((s for s in view['scene']['geometry']['surfaces'] if s['surface_id'] == origin['surface_id']), None)
    need(surface is not None and on_plane(surface['height_plane'], origin), 'AREA_SOURCE_REQUIRED', 'Supported placement uses the actual support plane, never body midpoint')
    need(distance_3d(caster['position'], origin) <= 60000, 'OUT_OF_RANGE', 'Actual supported face origin is beyond60ft')
    line = layered2d.answer(view, aid, {'type': 'line_of_effect', 'actor_id': aid, 'target': origin, 'penetration_rule_id': 'runtime.solid.v1'}, pack)
    need(line['clear'], 'KNOWN_BLOCKED', 'Actual source geometry blocks the selected area origin')
    return {'kind': 'layered_supported_origin', 'position': origin}


def _geometry(origin, kind):
    if origin['kind'] == 'source_route_origin' or kind == 'minor_illusion': return None
    point = origin['position']
    if kind == 'cloud_daggers':
        from service.combat_runtime.map_adapter import cloud_area
        return cloud_area(point)
    # BQ cube encodes the minimum corner. The cast/propagation origin remains
    # the selected bottom-face center, as explicitly adopted for this subset.
    corner = {**deepcopy(point), 'x_u': point['x_u'] - 10000, 'y_u': point['y_u'] - 10000}
    return {'shape': 'cube', 'origin': corner, 'edge_u': 20000}


def covered(state, proof, pack):
    if proof['area_kind'] == 'minor_illusion': return []
    candidates = sorted(state['actors'])
    if state['spatial']['profile_id'] == ABSTRACT_PROFILE:
        origin = proof['origin']; a = state['spatial']['authority']; size = dimensions(proof['area_kind'])
        half = size.get('radius_u', size.get('edge_u', 0) // 2)
        need(origin['route_id'] == a['route']['route_id'], 'AREA_SOURCE_REQUIRED', 'Area must retain the same actual source route')
        from .support_geometry import point
        geometry=a['route'].get('source_geometry',[]);ox,oz,_=point(origin['offset_u'],geometry)
        result=[]
        for aid in candidates:
            x,z,_=point(a['route']['offsets_u'][aid],geometry);entity=a['entities'][aid]
            if abs(x-ox)<=half+entity['radius_u'] and (not geometry or z<=oz+size.get('height_u',size.get('edge_u',0)) and z+entity['height_u']>=oz):result.append(aid)
        return result
    from service.combat_runtime.layered2d import compile_layer
    from service.combat_space.engine import coverage_result
    # The frozen layered dispatcher only extracts a layer from circles/polygons.
    # A source cube already has an exact validated supported origin; select that
    # actual layer and reuse the same BQ coverage kernel without mutating it.
    compiled = compile_layer(_map_view(state), pack, proof['origin']['position']['layer_id'], None)
    result = coverage_result(compiled, {'type': 'coverage', 'area': proof['geometry'], 'candidate_entity_ids': [aid for aid in candidates if aid in compiled.entities],
        'propagation': {'origin': proof['origin']['position'], 'requires_line_of_effect': True,
                        'penetration_rule_id': 'runtime.solid.v1', 'floor_policy': 'blocked_by_floor'}})
    return result['covered_entity_ids']


def plan(state, aid, anchor_id, kind, pack):
    origin = _origin(state, aid, anchor_id, pack)
    proof = make('CommonAreaProof', scope=state['scope'], profile_id=state['spatial']['profile_id'], scene_revision=state['spatial']['revision'],
        source_fingerprint=state['spatial']['source']['source_fingerprint'], caster_id=aid, anchor_id=anchor_id, area_kind=kind,
        dimensions=dimensions(kind), origin=origin, geometry=_geometry(origin, kind),
        candidate_entity_ids=sorted(state['actors']), covered_entity_ids=[], proof_fingerprint='pending')
    proof['covered_entity_ids'] = covered(state, proof, pack)
    proof['proof_fingerprint'] = fingerprint({k: v for k, v in proof.items() if k != 'proof_fingerprint'})
    return document(proof, 'CommonAreaProof')


def require_proof(state, proof, pack):
    document(proof, 'CommonAreaProof'); checked_hash(proof, 'proof_fingerprint')
    need(exact(proof, plan(state, proof['caster_id'], proof['anchor_id'], proof['area_kind'], pack)), 'AREA_SOURCE_REQUIRED', 'Area proof must equal the actual source/known origin/all-body geometry')
    return proof


def preview(state, proof, pack):
    known = set(perception.ids(state, proof['caster_id'], pack))
    return {'selection_kind': 'placement_anchor', 'anchor_id': proof['anchor_id'], 'shape': {'cloud_daggers': 'circle', 'faerie_fire': 'cube', 'minor_illusion': 'image_proxy'}[proof['area_kind']],
            'area': deepcopy(proof['geometry']), 'geometry': deepcopy(proof['geometry']), 'origin': deepcopy(proof['origin']),
            'dimensions': deepcopy(proof['dimensions']), 'origin_rule': 'supported_bottom_face_center' if proof['area_kind'] == 'faerie_fire' else 'supported_surface_point',
            'known_covered_entity_ids': [aid for aid in proof['covered_entity_ids'] if aid in known], 'scene_revision': proof['scene_revision'],
            'proof_fingerprint': proof['proof_fingerprint'], 'supported_placements': 'this source support only'}
