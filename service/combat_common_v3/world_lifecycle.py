"""Actual next-battle lifecycle; prior ended records remain immutable history."""
from copy import deepcopy
from .contracts import closed, exact, need
from . import ABSTRACT_PROFILE, MAP_PROFILE


def prepare_next_begin(host_state, pack, *, scope, request_id, selection, encounter, spatial_source, provider,_contact_fixture=None):
    from . import bridge, world_import
    from .world_authority import require_world
    world, original = require_world(host_state, pack, scope)
    closed(selection, {'runtime_version', 'execution_profile', 'content_pin', 'spatial_profile'}, 'COMMON_SELECTION')
    need(selection['content_pin'] == pack.pin['content_fingerprint'], 'WORLD_BEGIN_PIN', 'Next battle uses the actual same world interpreter, no implicit upgrade')
    closed(encounter, {'enemies'}, 'WORLD_ENCOUNTER_SOURCE')
    closed(spatial_source, {'source_ref', 'before_world_fingerprint', 'abstract_setup', 'positions', 'scenario_id'} | (set(spatial_source) & {'map_source'}), 'WORLD_POSITION_SOURCE')
    need(spatial_source['before_world_fingerprint'] == world_import.fingerprint(world) and type(spatial_source['source_ref']) is str
         and spatial_source['source_ref'] and exact(world['scene_source']['scope'], scope),
         'WORLD_POSITION_REQUIRED', 'Actual terminal/arrival position source is required for a next battle')
    profile = selection['spatial_profile']
    ids = {unit['entity_id'] for unit in host_state['party'].values()}
    if world['scene_source'].get('kind')=='world_scene':
        from .world_scene_encounters import current,contact_current
        if _contact_fixture is not None:
            actual=contact_current(host_state,host_state['party'],world,pack,scope,_contact_fixture)
        else:
            from .world_scenes import context,project_pending
            ctx=context(host_state['party'],world,original,pack,scope);project_pending(ctx,host_state)
            wanted={row['actor_id'] for row in encounter['enemies']}
            pending_ids={pid for aid,pid in ctx['world_scene'].get('actor_pending',{}).items() if aid in wanted}
            need(len(pending_ids)==1,'WORLD_ENCOUNTER_SOURCE','One actual current pending encounter owns this complete roster')
            actual=current(host_state,host_state['party'],world,pack,scope,next(iter(pending_ids)))
            if profile == MAP_PROFILE:
                from .ship_story import option
                actual, reason = option(host_state, world, pack, actual)
                need(actual is not None, 'WORLD_MODE_PLACEMENT_REQUIRED', reason)
        need(exact(selection,actual['selection']) and exact(encounter,actual['encounter']) and exact(spatial_source,actual['spatial_source']),
             'WORLD_ENCOUNTER_SOURCE','The full current source/roster/position proposal must be consumed unchanged')
    if world['spatial'] is None:
        from .world_encounters import current
        controlled = current(host_state, host_state['party'], world, pack, scope)
        need(exact(selection, controlled['selection']) and exact(encounter, controlled['encounter'])
             and exact(spatial_source, controlled['spatial_source']),
            'C4_PLACEMENT_SOURCE', 'Unknown world positions admit only the current complete source-bound C4 placement')
    elif profile == ABSTRACT_PROFILE:
        need(profile == world['spatial']['profile_id'], 'WORLD_MODE_PLACEMENT_REQUIRED', 'Mode conversion needs its actual corresponding controlled arrival/placement source')
        setup = spatial_source['abstract_setup']; old = world['spatial']['authority']['route']
        need(type(setup) is dict and setup.get('route_id') == old['route_id'] and spatial_source['positions'] is None and spatial_source['scenario_id'] is None
             and all(type(setup.get('offsets_u', {}).get(aid)) is int and setup['offsets_u'][aid] == old['offsets_u'][aid] for aid in ids),
             'WORLD_POSITION_SOURCE', 'Next source must retain every actual party position on the same route')
    else:
        if world['spatial']['profile_id'] == ABSTRACT_PROFILE:
            need(spatial_source.get('map_source') is not None and world['scene_source'].get('kind') == 'world_scene',
                 'WORLD_MODE_PLACEMENT_REQUIRED', 'A controlled actual room arrival must own this map placement')
        need(profile == MAP_PROFILE and spatial_source['abstract_setup'] is None, 'WORLD_POSITION_SOURCE', 'Actual selected map source required')
        if world['spatial']['profile_id'] == MAP_PROFILE:
            old = {e['entity_id']: e['position'] for e in world['spatial']['authority']['entities']}
            positions = spatial_source['positions']
            need(type(positions) is dict and all(exact(positions.get(aid), old.get(aid)) for aid in ids),
                 'WORLD_POSITION_SOURCE', 'Next source must preserve actual PC map positions')
    value = world_import.capsule(host_state['party'], world, pack, scope)
    work = deepcopy(host_state)
    if original is not None:
        archive=work.setdefault('combat_runtime_archive',{})
        need(type(archive) is dict and (original['combat_id'] not in archive or exact(archive[original['combat_id']], original)),
             'WORLD_ARCHIVE_CONFLICT', 'Original archived combat cannot change')
        archive[original['combat_id']] = deepcopy(original);work.pop('combat_runtime')
    initial = deepcopy(work); initial['party'] = world_import.origin_party(value)
    built = bridge._begin(initial, request_id=request_id, **scope, provider=provider, enemies=encounter['enemies'],
        include_party=list(host_state['party']), pack=pack, selection=selection, abstract_setup=spatial_source['abstract_setup'],
        positions=spatial_source['positions'], scenario_id=spatial_source['scenario_id'], _world_import=value, _map_source=spatial_source.get('map_source'))
    record = bridge.make_record(built); work['combat_runtime'] = record
    bridge.require_record(work, pack=pack)
    return {'state': work, 'built': built, 'record': record, 'archived_combat_id': original['combat_id'] if original else None,
        'drafts': [], 'replayed': False, 'stage': 'common_next_begin_proposal_not_saved'}
