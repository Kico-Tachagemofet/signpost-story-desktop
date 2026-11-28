"""Bounded carried sources. The outer Host validates their real world anchor."""
from copy import deepcopy
from service.combat_rules.validator import fingerprint
from service.combat_runtime import bridge as old_bridge
from .contracts import closed, exact, identity, make, need, scoped, uint

FIELDS = {'contract_version', 'scope', 'content_pin', 'world_revision', 'world_fingerprint', 'world_receipt_id',
    'world_receipt_fingerprint', 'clock_seconds', 'party', 'baseline_conditions', 'effects', 'spatial_fingerprint'}


def capsule(party, world, pack, scope, *, version=None):
    value = {'contract_version': 'common-world-begin-source/1', 'scope': deepcopy(scope), 'content_pin': pack.pin['content_fingerprint'],
        'world_revision': world['revision'], 'world_fingerprint': fingerprint(world), 'world_receipt_id': world['latest_source']['world_receipt_id'],
        'world_receipt_fingerprint': world['latest_source']['world_result_fingerprint'], 'clock_seconds': world['settled_clock_seconds'],
        'party': deepcopy(party), 'baseline_conditions': deepcopy(world['baseline_conditions']), 'effects': deepcopy(world['effects']),
        'spatial_fingerprint': fingerprint(world['spatial']) if world['spatial'] is not None else None}
    if world['scene_source'].get('kind') == 'world_scene' and version!='common-world-begin-source/1':
        value.update(contract_version='common-world-begin-source/2', scene_source=deepcopy(world['scene_source']))
    return value


def validate(value, pack, scope):
    extended = value.get('contract_version') == 'common-world-begin-source/2'
    closed(value, FIELDS | ({'scene_source'} if extended else set()), 'WORLD_BEGIN_SOURCE'); scoped(value['scope'])
    need(value['contract_version'] in ('common-world-begin-source/1','common-world-begin-source/2') and value['content_pin'] == pack.pin['content_fingerprint']
         and exact(value['scope'], scope) and uint(value['world_revision'], 4096) and value['world_revision'] > 0
         and uint(value['clock_seconds'], 10**12) and type(value['party']) is dict and type(value['effects']) is dict
         and type(value['baseline_conditions']) is dict, 'WORLD_BEGIN_SOURCE', 'Actual complete current world source required')
    for key in ('world_fingerprint', 'world_receipt_fingerprint'):
        need(type(value[key]) is str and len(value[key]) == 71 and value[key].startswith('sha256:'), 'WORLD_BEGIN_SOURCE', 'Exact source fingerprint required')
    need(type(value['world_receipt_id']) is str and value['world_receipt_id'], 'WORLD_BEGIN_SOURCE', 'Actual durable source receipt required')
    ids = {unit['entity_id'] for unit in value['party'].values()}
    permitted = ids | set(value['scene_source']['scene']['actors']) if extended else ids
    if extended:
        place = value['scene_source']
        need('world_spells_passives' in pack.source_material and place.get('kind') == 'world_scene'
             and exact(place['scope'],scope) and type(place.get('stored_scenes')) is dict and type(place.get('memory')) is dict,
             'WORLD_BEGIN_SOURCE','The actual current full scene instance must own a new world begin source')
        permitted |= {aid for scene in place['stored_scenes'].values() for aid in scene['actors']}
    need(set(value['baseline_conditions']) == ids and all(e['target_id'] in permitted for e in value['effects'].values()),
         'WORLD_BEGIN_SOURCE', 'Complete actual party condition/effect sources required')
    return value


def origin_party(value):
    party = deepcopy(value['party'])
    for unit in party.values():
        unit['conditions'] = deepcopy(value['baseline_conditions'][unit['entity_id']])
    return party


def selected(state):
    return state['initial_resource_import']['report'].get('world_import')


def effect(value, effect_id, applied_event_id):
    source = value['effects'].get(effect_id)
    need(source is not None and source['status'] == 'active', 'WORLD_CARRIED_SOURCE', 'One actual live independent world effect required')
    need(source['expires_at_seconds'] is None or source['expires_at_seconds'] > value['clock_seconds'],
         'WORLD_CARRIED_EXPIRED', 'Expired sources must settle before the next battle')
    original = source['source_data']
    need(source['source_kind'] in ('CommonEffect', 'CommonRuleEffect', 'WorldRuleEffect'), 'WORLD_CARRIED_PENDING', 'This independent source has no import port')
    if source['source_kind'] == 'WorldRuleEffect':
        recipe = source['recipe_key']
        need(recipe in ('survival.prone','bardic_inspiration','bardic_roll_setting','song_of_rest_used'), 'WORLD_CARRIED_PENDING', 'This world effect still needs its real combat adapter')
        selected = recipe != 'survival.prone'
        parameters = deepcopy(original['parameters']) if selected else {'world_origin': deepcopy(original)}
        expiry = {'kind':'until_long_rest' if recipe in ('bardic_inspiration','song_of_rest_used') else 'permanent',
            'actor_id':None,'boundary':None,'remaining_count':0}
        raw = make('CommonRuleEffect', effect_id=effect_id, source_actor_id=source['source_actor_id'], target_id=source['target_id'],
            condition=source['condition'], source_ref=original['source_key'], source_fingerprint=fingerprint(original), applied_event_id=applied_event_id,
            removed_event_id=None, status='active', remaining_turns=0, expires_elapsed_ms=60000, recipe_key=recipe,
            parameters=parameters, concentration_owner_id=None, dependent_on=None, expiry=expiry)
    else:
        raw = deepcopy(original)
        need(raw['kind'] == source['source_kind'] and raw['effect_id'] == effect_id and raw['target_id'] == source['target_id']
             and (value.get('contract_version') == 'common-world-begin-source/2'
                  or raw.get('concentration_owner_id') is None and raw.get('dependent_on') is None),
             'WORLD_CARRIED_SOURCE', 'Actual independent original effect identity required')
        raw.update(applied_event_id=applied_event_id, removed_event_id=None, status='active', remaining_turns=source['remaining_count'])
        if source['expires_at_seconds'] is not None: raw['expires_elapsed_ms'] = (source['expires_at_seconds'] - value['clock_seconds']) * 1000
        if raw['kind'] == 'CommonRuleEffect' and raw['expiry']['kind'] == 'turn_boundary': raw['expiry']['remaining_count'] = source['remaining_count']
    return raw


def imported_ids(value, actor_ids):
    extended=value.get('contract_version')=='common-world-begin-source/2'
    scene=value['scene_source']['scene']['instance_id'] if extended else None
    return sorted(eid for eid,row in value['effects'].items() if row['status']=='active' and row['target_id'] in actor_ids
        and not (extended and row['recipe_key']=='minor_illusion'
                 and row['source_data'].get('parameters',{}).get('world_scene_instance_id')!=scene))


def origin_actors(value, actual, pack):
    """Use current mutable NPC facts while keeping template identity/build fixed."""
    if value.get('contract_version')!='common-world-begin-source/2':return
    scene=value['scene_source']['scene']
    for aid,saved in scene['actors'].items():
        if aid not in actual:continue
        target=actual[aid]
        need(exact(target['source'],saved['source']),'WORLD_BEGIN_SOURCE','Current creature instance must retain its actual template identity')
        for key,original in target['body'].items():
            if key in ('hp','temp_hp','death','conditions','concentration_effect_id','equipment'):continue
            need(exact(original,saved['body'][key]),'WORLD_BEGIN_SOURCE','Current creature immutable source body changed')
        target['body']=deepcopy(saved['body']);target['body']['conditions']=deepcopy(scene['baseline_conditions'][aid])
        target['body']['concentration_effect_id']=None


def install(state, root, request_id, pack):
    from .state import emit
    from .effects import _refresh_conditions
    value = selected(state)
    if value is None: return
    validate(value, pack, state['scope'])
    for eid in imported_ids(value,state['actors']):
        row=value['effects'][eid]
        event = emit(state, root, request_id, {'type': 'world_effect_imported', 'effect_id': eid, 'target_id': row['target_id'],
            'source_world_fingerprint': value['world_fingerprint']})
        state['effects'][eid] = effect(value, eid, event['event_id'])
        raw=state['effects'][eid]
        if raw.get('concentration_owner_id') is not None:
            state['actors'][raw['concentration_owner_id']]['body']['concentration_effect_id']=eid
        if (value.get('contract_version')=='common-world-begin-source/2' and raw.get('recipe_key')=='cloud_daggers'
                and raw['parameters'].get('world_scene_instance_id')==value['scene_source']['scene']['instance_id']):
            from . import perception
            rid=identity('common.region',eid);proof=deepcopy(raw['parameters']['area'])
            state['effect_regions'][rid]={'region_id':rid,'effect_instance_id':eid,'area_proof':proof,
                'known_by':sorted(observer for observer in state['actors'] if perception.visible(state,observer,proof['anchor_id'],pack)),
                'created_event_id':event['event_id']}
        _refresh_conditions(state, row['target_id'])


def validate_origins(state, pack):
    from . import actors
    value = selected(state)
    if value is None: return
    validate(value, pack, state['scope']); source_party = origin_party(value)
    active = imported_ids(value,state['actors'])
    need([event['payload'].get('effect_id') for event in state['events'][:len(active)]] == active
         and all(event['payload']['type'] == 'world_effect_imported' for event in state['events'][:len(active)]),
         'WORLD_CARRIED_SOURCE', 'Every carried source must be imported before real initiative/actions')
    links = state['initial_resource_import']['links']
    need(set(links) == {u['entity_id'] for u in source_party.values()}, 'WORLD_BEGIN_SOURCE', 'Full current party must enter the next actual battle')
    for aid, name in links.items():
        expected = actors.pc(name, source_party[name], pack, state['scope'], state['combat']['combat_id'])
        need(exact(expected['body'], state['actor_origins'][aid]['body']) and exact(expected['source'], state['actor_origins'][aid]['source']),
             'WORLD_BEGIN_SOURCE', 'New body/origin differs from actual current party with sourced conditions separated')
    if value.get('contract_version')=='common-world-begin-source/2':
        from .source_creatures import KEYS
        expected={aid:actors.creature(aid,row['source']['profile']['template_key'],pack,state['scope'],state['combat']['combat_id'])
            for aid,row in value['scene_source']['scene']['actors'].items() if aid in state['actors']}
        origin_actors(value,expected,pack)
        need(all(exact(row['body'],state['actor_origins'][aid]['body']) and exact(row['source'],state['actor_origins'][aid]['source'])
                 for aid,row in expected.items()),'WORLD_BEGIN_SOURCE','Current nonparty instances must retain their actual mutable state')


def validate_host(host_state, record, pack):
    value = selected(record['state'])
    if value is None: return
    from .world_authority import source_snapshot
    party, world = source_snapshot(host_state, pack, record['state']['scope'], value['world_fingerprint'])
    need(exact(value, capsule(party, world, pack, record['state']['scope'],version=value['contract_version'])), 'WORLD_BEGIN_SOURCE', 'Saved next battle lacks its actual retained world/receipt source')
    if value['spatial_fingerprint'] is None:
        from .world_encounters import validate_historical
        validate_historical(party, world, record, pack)
