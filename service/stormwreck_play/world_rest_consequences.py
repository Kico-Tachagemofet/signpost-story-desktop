"""A completed ordinary ship rest returns one source-backed harpy, once."""
from copy import deepcopy
from service.combat_rules.validator import fingerprint
from .world_contacts import DATA

SOURCE_FIELDS = {'schema', 'operation_key', 'owner_request_id', 'owner_receipt_id', 'owner_result_fingerprint',
    'clock_receipt_id', 'world_receipt_id', 'world_result_fingerprint', 'location_id', 'room_id', 'source_refs'}


def _b():
    from . import service
    return service


def _no(actual, kind='no_fixed_module_consequence'):
    return {'ok': True, 'state': deepcopy(actual['state']), 'drafts': [],
        'result': {'kind': kind, 'additional_seconds': 0}, 'replayed': False, 'additional_seconds': 0}


def world_rest_scene_source(state, a, *, kind):
    """Private source before C's rest; never creates an actor or advances time."""
    b = _b(); b._need(kind in ('short','long'), 'REST_RETURN_SOURCE', '普通休息只接受实际短休或长休。')
    c = b._core(state,a); room = b._room(c,a); encounter = DATA['harpy_return']['encounter_id']
    links = [row for key,row in c['facts'].items() if key.startswith('encounter.link.') and row.get('encounter_id')==encounter]
    prior = [p for row in c['requests'].values() for p in row['receipt']['result'].get('pending_encounters',[]) if p.get('encounter_id')==encounter]
    if ('harpy_resolved' in c['facts'] or 'encounter.cleared.'+encounter in c['facts']
            or any(row.get('status')=='resolved' for row in links)): status='resolved'
    elif links: status='linked'
    elif DATA['harpy_return']['heard_fact'] in c['facts'] or prior: status='returned'
    else: status='not_returned'
    on_ship = a.location_id==DATA['harpy_return']['location_id'] and room in {'room.C'+str(i) for i in range(1,10)}
    return {'contract_version':'stormwreck-rest-scene-source/1',
        'scope':{'game_id':a.game_id,'branch_id':a.branch_id,'scene_id':a.scene_id}, 'source_revision':a.revision,
        'actor_id':a.actor_id,'location_id':a.location_id,'room_id':room,'rest_kind':kind,
        'party_fingerprint':fingerprint(state['party']),'world_fingerprint':fingerprint(state.get('common_world')),
        'eligible_return':on_ship and status=='not_returned','harpy_state':status,
        'source_key':'ship.harpy.ordinary_rest_return','source_refs':deepcopy(DATA['sources']['harpy_return'])}


def existing_harpy_episode(c, a):
    """Reuse the first actual descriptor, including one created by ship rest."""
    from . import traversal as t
    values = []
    for saved in c['requests'].values():
        for pending in saved['receipt']['result'].get('pending_encounters', []):
            if pending.get('encounter_id') == DATA['harpy_return']['encounter_id']:
                owner = t._owner_event(a, pending); values.append((pending, owner))
    return min(values, key=lambda item: item[1]['seq']) if values else None


def validate_harpy_reentry(a, receipt, event):
    from . import traversal as t
    b = _b(); original = receipt['reused_harpy_pending']; source = receipt.get('harpy_episode_source') or {}
    owner = t._events(a).get(source.get('event_id')); saved = (owner or {}).get('payload', {}).get('receipt') or {}
    b._need(receipt['action_id'] == 'room.enter' and receipt['target_id'] == DATA['harpy_return']['visible_room_id']
        and original.get('encounter_id') == DATA['harpy_return']['encounter_id'] and owner is not None
        and owner['seq'] < event['seq'] and saved.get('receipt_id') == source.get('receipt_id') == original.get('owner_receipt_id')
        and original in saved.get('result', {}).get('pending_encounters', [])
        and source['event_id'] in receipt['source_event_ids'], 'REST_RETURN_SOURCE', '再次显露必须复用原Harpy返回实例与实际耐久所有者。')


def propose_world_rest_consequence(state, a, *, mechanical, clock_proposal, world_proposal):
    from .world_operation_consequences import validate_completion
    actual = validate_completion(state, a, mechanical=mechanical, clock_proposal=clock_proposal, world_proposal=world_proposal)
    b = _b(); m = actual['mechanical']; rule = DATA['harpy_return']
    if a.location_id != rule['location_id'] or m['operation_key'] not in rule['ordinary_operations']:
        return _no(actual)
    kind = m['operation_key'].split('.')[1]; result = m['result']
    source_before = world_rest_scene_source(state,a,kind=kind)
    if source_before['room_id'] not in {'room.C'+str(i) for i in range(1,10)}: return _no(actual)
    b._need(m['source_evidence'].get('rest_scene_source')==source_before,
        'REST_RETURN_SOURCE','同次普通休息和Harpy场景体态须采用相同真实B前置来源。')
    if result.get('kind')!='rest': return _no(actual)
    b._need(m['source_key'] == 'house.rest.' + kind + '.v1' and m['command'].get('action') == 'rest'
        and m['command'].get('kind') == kind and result.get('kind') == 'rest' and result.get('kind_selected') == kind,
        'REST_RETURN_SOURCE', '返回来源只能是这次实际完成的普通短休或长休。')
    if not any(row.get('restored') is True for row in result.get('actors', {}).values()): return _no(actual)
    c = b._core(state, a); previous = deepcopy(c); room = b._room(c, a); encounter = rule['encounter_id']
    if (rule['heard_fact'] in c['facts'] or 'harpy_resolved' in c['facts']
            or 'encounter.cleared.' + encounter in c['facts']
            or any(fact.get('encounter_id') == encounter for key, fact in c['facts'].items() if key.startswith('encounter.link.'))):
        return _no(actual, 'harpy_return_already_recorded')
    from . import traversal as t
    prior = [pending for saved in c['requests'].values() for pending in saved['receipt']['result'].get('pending_encounters', [])
        if pending.get('encounter_id') == encounter]
    if prior: return _no(actual, 'harpy_return_already_recorded')
    clock = actual['clock']; world = actual['world_receipt']; rid = clock['request_id']
    b._need(rid not in c['requests'] and len(c['requests']) < 4096, 'PLAY_REQUEST_CONFLICT', '原请求已用于另一项固定后果。')
    intent = {'request_id': rid, 'action_id': 'world.rest.apply', 'target_id': encounter,
        'parameters': {'owner_request_id': m['request_id']}}
    identity = b._sha(intent); receipt_id = 'spr-' + b._sha([a.game_id, a.branch_id, rid, identity])[:32]
    source = {'schema': 'stormwreck-world-rest-source/1', 'operation_key': m['operation_key'],
        'owner_request_id': m['request_id'], 'owner_receipt_id': m['transaction_id'], 'owner_result_fingerprint': fingerprint(m),
        'clock_receipt_id': clock['receipt_id'], 'world_receipt_id': world['receipt_id'], 'world_result_fingerprint': fingerprint(world),
        'location_id': a.location_id, 'room_id': room, 'source_refs': deepcopy(DATA['sources']['harpy_return'])}
    from .consequences import _set, POLICY_SHA256
    _set(c, rule['heard_fact'], receipt_id, 37, [], return_kind='ordinary_rest',
        world_owner_receipt_id=m['transaction_id'], world_owner_result_fingerprint=fingerprint(m))
    c['position'] = {'location_id': a.location_id, 'scene_id': a.scene_id, 'room_id': room, 'receipt_id': receipt_id}
    if room and room not in c['visited_rooms']: c['visited_rooms'].append(room)
    c['schema'] = b.SCHEMA
    groups = ('facts', 'observed', 'quests', 'instances', 'claims', 'statues', 'installed')
    effects = {group: {key: deepcopy(value) for key, value in c[group].items() if previous[group].get(key) != value} for group in groups}
    effects.update(position=deepcopy(c['position']), visited_added=[r for r in c['visited_rooms'] if r not in previous['visited_rooms']],
        removed_facts=[], removed_installed=[])
    result = {'kind': 'harpy_returned', 'return_kind': 'ordinary_rest', 'room_id': room,
        'visible': room == rule['visible_room_id'], 'pending_encounters': [], 'additional_seconds': 0}
    receipt = {'schema': 'stormwreck-play-receipt/6', 'producer_policy_sha256': POLICY_SHA256,
        'traversal_policy_sha256': t.POLICY_SHA256, 'receipt_id': receipt_id, 'game_id': a.game_id, 'branch_id': a.branch_id,
        'request_id': rid, 'intent_sha256': identity, 'catalog_sha256': b.CATALOG_SHA256, 'source_revision': a.revision,
        'scene_id': a.scene_id, 'location_id': a.location_id, 'actor_id': a.actor_id, 'action_id': intent['action_id'],
        'target_id': encounter, 'intent': intent, 'source_event_ids': [], 'effects': effects,
        'changed_fact_ids': [rule['heard_fact']], 'result': result, 'world_rest_source': source}
    if result['visible']:
        descriptor = t._descriptor(encounter, receipt, 'engine.play', t.POLICY_SHA256)
        descriptor['trigger'] = rule['trigger']; result['pending_encounters'] = [descriptor]
    c['requests'][rid] = {'intent_sha256': identity, 'receipt': deepcopy(receipt)}
    work = deepcopy(actual['state']); work[b.KEY] = c
    draft = {'type': 'engine.play', 'source': 'engine', 'payload_v': 1, 'causation_id': None, 'call_id': None,
        'payload': {'schema': b.SCHEMA, 'receipt_id': receipt_id, 'receipt_sha256': b._sha(receipt), 'receipt': deepcopy(receipt)}}
    return {'ok': True, 'state': work, 'drafts': [draft], 'receipt': receipt, 'result': deepcopy(result),
        'replayed': False, 'additional_seconds': 0}


def validate_saved_rest(a, receipt):
    b = _b(); source = receipt.get('world_rest_source'); rule = DATA['harpy_return']
    b._need(type(source) is dict and set(source) == SOURCE_FIELDS and source['schema'] == 'stormwreck-world-rest-source/1'
        and source['operation_key'] in rule['ordinary_operations'] and source['source_refs'] == DATA['sources']['harpy_return']
        and receipt['action_id'] == 'world.rest.apply' and receipt['target_id'] == rule['encounter_id']
        and receipt['location_id'] == source['location_id'] == rule['location_id'],
        'REST_RETURN_SOURCE', '返回记录缺少原普通休息的明确来源。')
    events = [event for event in a.effective_events if event.get('source') == 'engine' and event.get('game_id') == a.game_id]
    owners = [event for event in events if event.get('type') == 'world.runtime'
        and event.get('payload', {}).get('receipt', {}).get('receipt_id') == source['world_receipt_id']]
    clocks = [event for event in events if event.get('type') == 'engine.journey'
        and event.get('payload', {}).get('receipt_id') == source['clock_receipt_id']]
    links = [event for event in events if event.get('type') == 'engine.play' and event.get('payload', {}).get('receipt') == receipt]
    b._need(len(owners) == len(clocks) == len(links) == 1, 'REST_RETURN_SOURCE', '休息、唯一钟与返回后果原信封必须完整且唯一。')
    owner, clock_event, link = owners[0], clocks[0], links[0]
    payload = owner['payload']; m = payload.get('mechanical_proposal') or {}; world = payload.get('receipt') or {}; clock = clock_event['payload']['receipt']
    kind = source['operation_key'].split('.')[1]
    scene_source = (m.get('source_evidence') or {}).get('rest_scene_source') or {}
    b._need(m.get('operation_key') == source['operation_key'] and m.get('source_key') == 'house.rest.' + kind + '.v1'
        and m.get('command', {}).get('action') == 'rest' and m['command'].get('kind') == kind
        and m.get('result', {}).get('kind') == 'rest' and m['result'].get('kind_selected') == kind
        and m.get('request_id') == source['owner_request_id'] and m.get('transaction_id') == source['owner_receipt_id']
        and fingerprint(m) == source['owner_result_fingerprint'] and world.get('source', {}).get('mechanical') == m
        and fingerprint(world) == source['world_result_fingerprint'] and world['source'].get('clock_receipt') == clock
        and payload.get('clock_binding') == clock.get('owned_source')
        and (clock.get('owned_source') or {}).get('owner_result_fingerprint') == fingerprint(m)
        and receipt['actor_id'] == m.get('source_evidence', {}).get('actor_id')
        and source['room_id'] == receipt['result'].get('room_id'), 'REST_RETURN_SOURCE', '返回后果须配对原实际休息与原C结果／B钟。')
    b._need(set(scene_source)=={'contract_version','scope','source_revision','actor_id','location_id','room_id','rest_kind',
        'party_fingerprint','world_fingerprint','eligible_return','harpy_state','source_key','source_refs'}
        and scene_source.get('contract_version')=='stormwreck-rest-scene-source/1'
        and scene_source.get('scope')==m['scope'] and scene_source.get('source_revision')==receipt['source_revision']
        and scene_source.get('actor_id')==receipt['actor_id'] and scene_source.get('location_id')==receipt['location_id']
        and scene_source.get('room_id')==source['room_id'] and scene_source.get('rest_kind')==kind
        and scene_source.get('party_fingerprint')==m['before_party_fingerprint']
        and scene_source.get('world_fingerprint')==m['before_world_fingerprint']
        and scene_source.get('eligible_return') is True and scene_source.get('harpy_state')=='not_returned'
        and scene_source.get('source_key')=='ship.harpy.ordinary_rest_return'
        and scene_source.get('source_refs')==DATA['sources']['harpy_return'],
        'REST_RETURN_SOURCE','同实例Harpy体态和原返回pending必须由同份普通休息来源生成。')
    b._need(all(event.get('request_id') == receipt['request_id'] and event.get('branch_id') == receipt['branch_id']
        and event.get('scene_id') == receipt['scene_id'] and event.get('engine_revision') == receipt['source_revision'] + 1
        for event in (owner, clock_event, link)), 'REST_RETURN_SOURCE', '返回后果不属于原休息同一次Host提交。')
    b._need(receipt['result'].get('additional_seconds') == 0 and receipt['result'].get('return_kind') == 'ordinary_rest'
        and rule['heard_fact'] in receipt['effects'].get('facts', {}), 'REST_RETURN_SOURCE', '普通休息返回只增加零秒来源后果。')
    from . import traversal as t
    expected = []
    if source['room_id'] == rule['visible_room_id']:
        descriptor = t._descriptor(rule['encounter_id'], receipt, 'engine.play', receipt['traversal_policy_sha256'])
        descriptor['trigger'] = rule['trigger']; expected.append(descriptor)
    b._need(receipt['result'].get('visible') == bool(expected) and receipt['result'].get('pending_encounters') == expected,
        'REST_RETURN_SOURCE', '返回可见性及原Harpy实例必须匹配实际休息地点。')
