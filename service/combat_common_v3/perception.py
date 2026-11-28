"""Current effect-aware sight through the original BQ/light query kernels."""
from copy import deepcopy
from . import ABSTRACT_PROFILE
from .contracts import need, identity
from . import space


def scene_source(state,pack):
    scene=deepcopy(state['spatial'].get('source',{}).get('declaration',{}).get('setup',{}).get('world_scene'))
    if scene is None: scene = deepcopy((state['spatial'].get('map_runtime') or {}).get('world_scene'))
    if scene is None:return None
    if state.get('_world_owner'):
        rule=state['world_scene']['rule'];seconds=state['_world_epoch_seconds']+state['clock']['elapsed_ms']//1000
        scene['unrecognized_actor_ids']=deepcopy(state['world_scene']['unrecognized_actor_ids'])
    else:
        origin=state.get('initial_resource_import',{}).get('report',{}).get('world_import') or {}
        place=origin.get('scene_source') or {};rule=place.get('scene',{}).get('rule')
        if rule is None:return scene
        seconds=origin['clock_seconds']+state['clock']['elapsed_ms']//1000
    from .world_scenes import _light
    scene['light']=_light(rule,seconds);scene['sunlight']=rule['sunlight'] and scene['light']=='bright'
    return scene


def at_seq(state,seq):
    events={e['event_id']:e['seq'] for e in state['events']}
    elapsed=sum(row['delta_ms'] for row in state['clock']['slices'] if events[row['event_id']]<=seq)
    return {**state,'clock':{**state['clock'],'elapsed_ms':elapsed}}


def layered_view(state, pack):
    from .validation_scope import derive
    source=scene_source(state,pack)
    # Native sight needs current bodies, not their budget/action replay tapes.
    actors={aid:{**actor,'body':deepcopy(actor['body'])} for aid,actor in state['actors'].items()}
    for actor in actors.values():
        if 'faerie_fire' in actor['body']['conditions']:
            actor['body']['conditions']=[value for value in actor['body']['conditions'] if value!='invisible']
    inputs=[state['spatial']['authority'],state['spatial']['map_runtime'],
        {aid:actor['body'] for aid,actor in actors.items()},
        [(row['entity_id'],row['faction_id']) for row in state['combat']['participants']],source]
    current=derive(inputs,pack,lambda:_layered_view(state,pack,actors,source),domain='common3.perception.layered_view')
    return {**current,'actors':actors,'combat':state['combat']}


def _layered_view(state, pack,actors,source):
    view = {'scene': deepcopy(state['spatial']['authority']), 'map_runtime': deepcopy(state['spatial']['map_runtime']),
            'actors': actors, 'combat': state['combat'], 'observed_threats': {}}
    if source is not None:
        view['scene']['ambient_light']=source['light']
        for known in view['scene']['knowledge']:known['ambient_light_snapshot']=source['light']
        if view['map_runtime'].get('scenario_id')=='compass_rose_layered_2d_story':
            for row in view['map_runtime'].get('policy_metadata',{}).get('regional_ambient',[]):row['lighting']=source['light']
    illuminate(view, pack)
    return {key:view[key] for key in ('scene','map_runtime','observed_threats')}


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
    unrecognized = set()
    scene=scene_source(state,pack)
    if scene is not None and spatial['profile_id'] == ABSTRACT_PROFILE:
        from .support_geometry import center_distance
        offsets=spatial['authority']['route']['offsets_u'];geometry=scene['supports'];body=state['actors'][observer_id]['body'];senses=body['perception']
        def sensed(aid):
            if aid==observer_id:return True
            distance=center_distance(offsets[observer_id],offsets[aid],geometry)
            if senses['blindsight_range_u']>=distance and senses['blindsight_range_u']>0:return True
            if 'blinded' in body['conditions'] or distance>senses['sight_range_u']:return False
            if any(z['minimum_u']<=offsets[aid]<=z['maximum_u'] or z['minimum_u']<=offsets[observer_id]<=z['maximum_u'] for z in scene.get('obscurity_zones',[])):return False
            if scene['light']=='dark' and distance>senses['darkvision_range_u'] and 'faerie_fire' not in state['actors'][aid]['body']['conditions']:return False
            if state['actors'][observer_id]['source']['kind']=='pc' and aid in scene['unrecognized_actor_ids'] and 'faerie_fire' not in state['actors'][aid]['body']['conditions']:
                if not any(e['payload'].get('actor_id')==aid and e['payload']['type'] in ('movement_segment','attack_resolved')
                    or e['payload'].get('target_id')==aid and e['payload']['type']=='rule_effect_created' and e['payload'].get('recipe_key')=='faerie_fire'
                    for e in state.get('events',[])):return False
            return True
        value['current_ids']=[aid for aid in value['current_ids'] if sensed(aid)]
        if 'relations' in value:value['relations']=[r for r in value['relations'] if set(r['entity_ids'])<=set(value['current_ids'])]
    elif scene is not None:
        if state['actors'][observer_id]['source']['kind'] == 'pc':
            revealed = {e['payload'].get('actor_id') for e in state.get('events', []) if e['payload']['type'] in ('movement_segment','attack_resolved')}
            revealed |= {e['payload'].get('target_id') for e in state.get('events', []) if e['payload']['type'] == 'rule_effect_created' and e['payload'].get('recipe_key') == 'faerie_fire'}
            hidden = set(scene.get('unrecognized_actor_ids', [])) - revealed
            unrecognized = {aid for aid in hidden if 'faerie_fire' not in state['actors'][aid]['body']['conditions']}
            value['current_ids'] = [aid for aid in value['current_ids'] if aid not in hidden or 'faerie_fire' in state['actors'][aid]['body']['conditions']]
    concealed = {e['target_id'] for e in state.get('effects', {}).values() if e['status'] == 'active'
        and e.get('recipe_key') == 'hidden' and observer_id in e['parameters']['observer_ids']}
    value['current_ids'] = [aid for aid in value['current_ids'] if aid not in concealed]
    if 'bq_snapshot' in value:
        value['bq_snapshot']['entity_observations'] = [row for row in value['bq_snapshot']['entity_observations'] if row['entity_id'] not in unrecognized]
        for observation in value['bq_snapshot']['entity_observations']:
            if observation['entity_id'] not in value['current_ids']: observation['visibility'] = 'remembered'
    if 'relations' in value: value['relations'] = [r for r in value['relations'] if not set(r['entity_ids']) & concealed]
    if 'blinded' in state['actors'][observer_id]['body']['conditions'] and scene is None:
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


def visible(state, observer_id, target_id, pack):
    from .map_actions import anchor_point, point_visible
    chosen = anchor_point(target_id)
    if chosen is not None: return point_visible(state, observer_id, chosen, pack)
    scene=state['spatial'].get('source',{}).get('declaration',{}).get('setup',{}).get('world_scene',{})
    if target_id in scene.get('anchors',{}):
        return observer_id in state['actors'] and 'blinded' not in state['actors'][observer_id]['body']['conditions']
    return target_id in ids(state, observer_id, pack)


def range_result(state, actor_id, target_id, maximum_u, pack):
    need(visible(state, actor_id, target_id, pack), 'INVALID_TARGET', 'Actual effect-aware observation required')
    if actor_id == target_id: return {'within_range': True, 'clear': True, 'distance_u': 0}
    spatial = effective_spatial(state, actor_id, pack)
    return space.strategy(spatial['profile_id']).range_result(spatial, actor_id, target_id, maximum_u, pack)
