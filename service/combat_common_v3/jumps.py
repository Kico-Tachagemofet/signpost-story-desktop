"""The approved same-support abstract jump; map collision remains separate."""
from decimal import Decimal, localcontext, ROUND_HALF_UP
from fractions import Fraction
from . import ABSTRACT_PROFILE
from .contracts import need


def facts(before, actor_id, target_id, command, pack):
    spatial = before['spatial']; actor = before['actors'][actor_id]
    need(spatial['profile_id'] == ABSTRACT_PROFILE and 'selected_abilities' in pack.source_material,
         'JUMP_SOURCE_REQUIRED', 'This installation connects jumping only on its sourced simplified route')
    setup = spatial['source']['declaration']['setup']; basis = setup.get('area_basis')
    need(basis is not None and basis['kind'] == 'straight_supported_route' and basis['line_of_effect'] == 'clear',
         'JUMP_SOURCE_REQUIRED', 'Actual straight same-level support source required')
    need(not before['effect_regions'], 'JUMP_SOURCE_REQUIRED', 'This airborne port does not yet sweep actual vertical effect regions')
    need(actor['source']['kind'] == 'pc', 'CAPABILITY_REQUIRED', 'A real selected PC Strength source is required')
    conditions = set(actor['body']['conditions'])
    need(not conditions & {'heavily_encumbered','encumbered_heavy','prone','restrained','grappled','frightened_frozen'},
         'JUMP_DISABLED', 'Current actual condition prevents this jump')
    strength = actor['source']['profile']['abilities']['str']
    need(type(strength) is int and 1 <= strength <= 30, 'JUMP_SOURCE_REQUIRED', 'Actual trusted Strength score required')
    radius = Fraction(15000) + Fraction(10000,3) * max(0,(strength-10)//2)
    if 'encumbered' in conditions: radius /= 2
    radius_u = (radius.numerator * 2 + radius.denominator) // (2 * radius.denominator)
    horizontal = command['displacement_u']
    need(0 < horizontal <= radius_u, 'JUMP_OUT_OF_RANGE', 'This landing exceeds the adopted source jump reach')
    geometry=spatial['authority']['route'].get('source_geometry')
    if geometry:
        from .support_geometry import point
        from .space.routes import _direction
        start=spatial['authority']['route']['offsets_u'][actor_id]
        end=start+_direction(spatial['authority'],actor_id,target_id,command)*horizontal
        _,z1,s1=point(start,geometry);_,z2,s2=point(end,geometry)
        need(s1==s2 and z1==z2 and s1!='rigging','JUMP_SOURCE_REQUIRED','This adopted jump remains on the same actual horizontal support')
        basis={**basis,'support_id':s1,'elevation_u':z1}
    # Scalar source routes declare no vertical map obstacle. We retain the
    # ideal low arc and its quantization without claiming a BQ collision run.
    with localcontext() as ctx:
        ctx.prec = 40
        ideal = (Decimal(radius_u) - Decimal(radius_u*radius_u-horizontal*horizontal).sqrt()) / 4
        apex = int(ideal.quantize(Decimal(1),rounding=ROUND_HALF_UP))
        error = str(Decimal(apex)-ideal)
    return {'strength':strength,'range_u':radius_u,'maximum_rise_u':radius_u // 2,
        'horizontal_u':horizontal,'rise_u':0,'apex_u':apex,'apex_quantization_error_u':error,
        'ideal_apex':{'expression':'(R-sqrt(R^2-h^2))/4','R_u':radius_u,'h_u':horizontal},
        'support_id':basis['support_id'],'elevation_u':basis['elevation_u'],'source_ref':basis['source_ref'],
        'encumbrance_policy':pack.source_material['selected_abilities']['jump']['encumbrance_policy'],
        'encumbered':'encumbered' in conditions,'geometry':'author_simplified_same_support_no_declared_air_obstacles'}


def plan(before, actor_id, target_id, request_id, command, pack):
    from .space.routes import _direction, _center_bounds
    info = facts(before,actor_id,target_id,command,pack)
    a = before['spatial']['authority']; offsets = a['route']['offsets_u']
    need(target_id in a['observers'][actor_id]['current_ids'], 'INVALID_TARGET', 'An actually known relational landing direction is required')
    end = offsets[actor_id] + _direction(a,actor_id,target_id,command) * info['horizontal_u']
    need(abs(end) <= 10_000_000,'JUMP_OUT_OF_RANGE','Landing must remain inside the supported source route bounds')
    _center_bounds(before['spatial']['source']['declaration']['setup'],{actor_id:end})
    own_radius = a['entities'][actor_id]['radius_u']
    start = offsets[actor_id]; sign = _direction(a,actor_id,target_id,command); boundaries = []
    from .actors import weapon
    from .contracts import identity
    for tid, other in before['actors'].items():
        if tid == actor_id or other['body']['hp'] <= 0: continue
        need(abs(end-offsets[tid]) >= own_radius + a['entities'][tid]['radius_u'], 'KNOWN_BLOCKED', 'The actual landing is occupied')
        if before['factions'][tid] == before['factions'][actor_id] or other['body']['death']['dead']: continue
        selected = next(w for w in other['body']['equipment'] if w['equipped'])
        if selected.get('ranged'): continue
        reach = weapon(other,selected['instance_id'],pack)['reach_u']
        separation = own_radius + a['entities'][tid]['radius_u']
        if abs(start-offsets[tid])-separation <= reach and abs(end-offsets[tid])-separation > reach:
            point = offsets[tid] + (reach+separation)*(1 if start >= offsets[tid] else -1)
            at = (point-start)*sign
            if 0 <= at < info['horizontal_u']:
                boundaries.append({'event_id':identity('abstract.boundary',[before['spatial'],request_id,tid,at]),
                    'type':'opportunity','subject_id':tid,'distance_u':at})
    boundaries.sort(key=lambda row:(row['distance_u'],row['subject_id']))
    need(before['movement_remaining_u'] >= 10000,'INSUFFICIENT_RESOURCE','Jump requires the fixed actual10ft movement cost')
    return {'distance_u':info['horizontal_u'],'movement_cost_u':10000,'map_path':None,'boundaries':boundaries}
