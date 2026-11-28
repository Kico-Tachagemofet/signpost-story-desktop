"""Current effect-aware sight through the original BQ/light query kernels."""
from copy import deepcopy
from . import ABSTRACT_PROFILE
from .contracts import need, identity
from . import space


def layered_view(state, pack):
    view = {'scene': deepcopy(state['spatial']['authority']), 'map_runtime': deepcopy(state['spatial']['map_runtime']),
            'actors': deepcopy(state['actors']), 'combat': deepcopy(state['combat']), 'observed_threats': {}}
    illuminate(view, pack)
    return view


def illuminate(view, pack):
    """Overlay actual outlined bodies; never change saved map/source geometry."""
    from service.combat_runtime import map_adapter
    entities = {entry['entity_id']: entry for entry in view['scene']['entities']}
    for aid, actor in view['actors'].items():
        conditions = actor['body']['conditions']
        if aid not in entities or 'faerie_fire' not in conditions: continue
        # Source outline denies Invisible's benefit without ending that other
        # source. Only this detached native query body has the flag removed.
        actor['body']['conditions'] = [key for key in conditions if key != 'invisible']
        view['scene']['lights'].append({'light_id': identity('common.faerie_light', aid), 'position': deepcopy(entities[aid]['position']),
            'bright_radius_u': 0, 'dim_radius_u': 10000, 'active': True})
    map_adapter.refresh_observations(view, pack)
    return view


def effective_spatial(state, observer_id, pack):
    spatial = state['spatial']
    if spatial['profile_id'] == ABSTRACT_PROFILE: return spatial
    view = layered_view(state, pack)
    # Transient light is a source-effect query input. The physical base map,
    # its source pin and source declaration remain the original actual bytes.
    return {**spatial, 'authority': view['scene']}


def observed(state, observer_id, pack):
    spatial = effective_spatial(state, observer_id, pack)
    value = deepcopy(space.strategy(spatial['profile_id']).observed(spatial, observer_id, pack))
    if 'blinded' in state['actors'][observer_id]['body']['conditions']:
        value['current_ids'] = [observer_id]
        if 'relations' in value: value['relations'] = []
        if 'bq_snapshot' in value:
            for observation in value['bq_snapshot']['entity_observations']:
                if observation['entity_id'] != observer_id: observation['visibility'] = 'remembered'
        return value
    if spatial['profile_id'] == ABSTRACT_PROFILE:
        # A declared abstract unknown stays unknown. Source conditions may
        # withhold an observation; there is no invented visual map/reveal.
        senses = state['actors'][observer_id]['body']['perception']
        hidden = {aid for aid in value['current_ids'] if aid != observer_id and 'invisible' in state['actors'][aid]['body']['conditions']
                  and 'faerie_fire' not in state['actors'][aid]['body']['conditions'] and not senses['see_invisibility']}
        value['current_ids'] = [aid for aid in value['current_ids'] if aid not in hidden]
        if 'relations' in value: value['relations'] = [r for r in value['relations'] if not set(r['entity_ids']) & hidden]
    return value


def ids(state, observer_id, pack): return observed(state, observer_id, pack)['current_ids']


def visible(state, observer_id, target_id, pack): return target_id in ids(state, observer_id, pack)


def range_result(state, actor_id, target_id, maximum_u, pack):
    need(visible(state, actor_id, target_id, pack), 'INVALID_TARGET', 'Actual effect-aware observation required')
    if actor_id == target_id: return {'within_range': True, 'clear': True, 'distance_u': 0}
    spatial = effective_spatial(state, actor_id, pack)
    return space.strategy(spatial['profile_id']).range_result(spatial, actor_id, target_id, maximum_u, pack)
