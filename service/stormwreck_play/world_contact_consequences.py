"""Current A1 presences bind the actual completed C contact and one B clock."""
from copy import deepcopy
from service.combat_rules.validator import fingerprint
from .world_contacts import DATA, contact_source


def _b():
    from . import service
    return service


def propose_world_contact_consequence(state, a, *, mechanical, clock_proposal, world_proposal):
    from .world_operation_consequences import validate_completion
    actual = validate_completion(state, a, mechanical=mechanical, clock_proposal=clock_proposal, world_proposal=world_proposal)
    b = _b(); m = actual['mechanical']; result = m['result']
    b._need(m['operation_key'] == 'contact' and m['source_key'] == 'scene.A1.contact'
        and m['command'].get('action') == 'contact' and m['command'].get('contact_id') == 'scene.A1.contact'
        and result.get('kind') == 'contact' and result.get('contact_id') == 'scene.A1.contact',
        'CONTACT_SOURCE', '普通接触须来自当前A1的实际C动作结果。')
    permission = contact_source(state, a, contact_id='scene.A1.contact')
    spec = {row['npc_ref']: row for row in DATA['npcs']}; presences = result.get('presences')
    fields = {'presence_id', 'npc_id', 'entity_id', 'name', 'attitude'}
    b._need(type(presences) is list and len(presences) == 2 and all(type(row) is dict and set(row) == fields
        and row.get('npc_id') in spec and row.get('name') == spec[row['npc_id']]['name'] and row.get('attitude') == 'friendly'
        and all(b._text(row.get(key)) for key in ('presence_id', 'entity_id')) for row in presences)
        and {row['npc_id'] for row in presences} == set(spec)
        and len({row['presence_id'] for row in presences}) == len({row['entity_id'] for row in presences}) == 2,
        'CONTACT_SOURCE', '需要Kilnip和Frub当前同实例的真实在场结果。')
    c = b._core(state, a); previous = deepcopy(c); clock = actual['clock']; world = actual['world_receipt']; rid = clock['request_id']
    b._need(rid not in c['requests'] and len(c['requests']) < 4096, 'PLAY_REQUEST_CONFLICT', '原请求已用于另一项接触。')
    intent = {'request_id': rid, 'action_id': 'world.contact.apply', 'target_id': result['contact_id'],
        'parameters': {'owner_request_id': m['request_id']}}
    identity = b._sha(intent); receipt_id = 'spr-' + b._sha([a.game_id, a.branch_id, rid, identity])[:32]
    source = {'schema': 'stormwreck-world-contact-source/1', 'contact_source': permission,
        'owner_request_id': m['request_id'], 'owner_receipt_id': m['transaction_id'], 'owner_result_fingerprint': fingerprint(m),
        'clock_receipt_id': clock['receipt_id'], 'world_receipt_id': world['receipt_id'], 'world_result_fingerprint': fingerprint(world)}
    from .consequences import _set, POLICY_SHA256
    keys = []
    for row in presences:
        key = 'contact_presence.' + a.scene_id + '.' + row['npc_id']; keys.append(key)
        _set(c, key, receipt_id, 9, [permission['arrival']['owner_event_id']],
            **deepcopy(row), location_id=a.location_id, room_id='room.A1', scene_id=a.scene_id)
    c['position'] = {'location_id': a.location_id, 'scene_id': a.scene_id, 'room_id': 'room.A1', 'receipt_id': receipt_id}
    if 'room.A1' not in c['visited_rooms']: c['visited_rooms'].append('room.A1')
    c['schema'] = b.SCHEMA
    groups = ('facts', 'observed', 'quests', 'instances', 'claims', 'statues', 'installed')
    effects = {group: {key: deepcopy(value) for key, value in c[group].items() if previous[group].get(key) != value} for group in groups}
    effects.update(position=deepcopy(c['position']), visited_added=[r for r in c['visited_rooms'] if r not in previous['visited_rooms']],
        removed_facts=[], removed_installed=[])
    out = {'kind': 'npc_contact_recorded', 'contact_id': result['contact_id'], 'presences': deepcopy(presences), 'additional_seconds': 0}
    receipt = {'schema': 'stormwreck-play-receipt/6', 'producer_policy_sha256': POLICY_SHA256,
        'receipt_id': receipt_id, 'game_id': a.game_id, 'branch_id': a.branch_id, 'request_id': rid,
        'intent_sha256': identity, 'catalog_sha256': b.CATALOG_SHA256, 'source_revision': a.revision,
        'scene_id': a.scene_id, 'location_id': a.location_id, 'actor_id': a.actor_id, 'action_id': intent['action_id'],
        'target_id': result['contact_id'], 'intent': intent, 'source_event_ids': [permission['arrival']['owner_event_id']],
        'effects': effects, 'changed_fact_ids': keys, 'result': out, 'world_contact_source': source}
    c['requests'][rid] = {'intent_sha256': identity, 'receipt': deepcopy(receipt)}
    work = deepcopy(actual['state']); work[b.KEY] = c
    draft = {'type': 'engine.play', 'source': 'engine', 'payload_v': 1, 'causation_id': None, 'call_id': None,
        'payload': {'schema': b.SCHEMA, 'receipt_id': receipt_id, 'receipt_sha256': b._sha(receipt), 'receipt': deepcopy(receipt)}}
    return {'ok': True, 'state': work, 'drafts': [draft], 'receipt': receipt, 'result': deepcopy(out),
        'replayed': False, 'additional_seconds': 0}


def validate_saved_contact(a, receipt):
    b = _b(); source = receipt.get('world_contact_source')
    fields = {'schema', 'contact_source', 'owner_request_id', 'owner_receipt_id', 'owner_result_fingerprint',
        'clock_receipt_id', 'world_receipt_id', 'world_result_fingerprint'}
    b._need(type(source) is dict and set(source) == fields and source['schema'] == 'stormwreck-world-contact-source/1',
        'CONTACT_SOURCE', '在场记录缺少真实接触所有者来源。')
    values = [event for event in a.effective_events if event.get('game_id') == a.game_id and event.get('source') == 'engine']
    owners = [e for e in values if e.get('type') == 'world.runtime' and e.get('payload', {}).get('receipt', {}).get('receipt_id') == source['world_receipt_id']]
    clocks = [e for e in values if e.get('type') == 'engine.journey' and e.get('payload', {}).get('receipt_id') == source['clock_receipt_id']]
    links = [e for e in values if e.get('type') == 'engine.play' and e.get('payload', {}).get('receipt') == receipt]
    b._need(len(owners) == len(clocks) == len(links) == 1, 'CONTACT_SOURCE', '接触、唯一钟与在场后果原信封缺失或不唯一。')
    payload = owners[0]['payload']; m = payload.get('mechanical_proposal') or {}; world = payload.get('receipt') or {}; clock = clocks[0]['payload']['receipt']
    permission = source['contact_source']; arrival = permission.get('arrival') or {}
    actual_arrival = next((e for e in values if e['event_id'] == arrival.get('owner_event_id')), None)
    b._need(receipt['action_id'] == 'world.contact.apply' and receipt['target_id'] == 'scene.A1.contact'
        and m.get('operation_key') == 'contact' and m.get('source_key') == 'scene.A1.contact'
        and m.get('result', {}).get('kind') == 'contact' and m['result'].get('contact_id') == receipt['target_id']
        and m['result'].get('presences') == receipt['result'].get('presences')
        and m.get('request_id') == source['owner_request_id'] and m.get('transaction_id') == source['owner_receipt_id']
        and fingerprint(m) == source['owner_result_fingerprint'] and world.get('source', {}).get('mechanical') == m
        and fingerprint(world) == source['world_result_fingerprint'] and world['source'].get('clock_receipt') == clock
        and payload.get('clock_binding') == clock.get('owned_source')
        and receipt['actor_id'] == m.get('source_evidence', {}).get('actor_id')
        and permission.get('source_revision') == receipt['source_revision'] and permission.get('scope') == m.get('scope')
        and permission.get('npcs') == DATA['npcs'] and permission.get('contact') == DATA['contact']
        and actual_arrival is not None and actual_arrival['seq'] < links[0]['seq']
        and actual_arrival.get('type') == arrival.get('owner_type')
        and actual_arrival.get('payload', {}).get('receipt', {}).get('receipt_id') == arrival.get('owner_receipt_id')
        and arrival['owner_event_id'] in receipt['source_event_ids'], 'CONTACT_SOURCE', '在场后果未配对原实际接触／当前到达与唯一钟。')
    b._need(all(e.get('request_id') == receipt['request_id'] and e.get('branch_id') == receipt['branch_id']
        and e.get('scene_id') == receipt['scene_id'] and e.get('engine_revision') == receipt['source_revision'] + 1
        for e in (owners[0], clocks[0], links[0])) and receipt['result'].get('additional_seconds') == 0,
        'CONTACT_SOURCE', '实际接触及在场后果必须同一次Host提交且无额外计时。')


def resident_presences(state, a):
    """Only current saved contact facts become Host-owned NpcPresence values."""
    b = _b(); c = b._core(state, a); room = b._room(c, a)
    if a.location_id != DATA['contact']['location_id'] or room != DATA['contact']['room_id']: return ()
    from .consequences import _anchor
    from .models import NpcPresence
    values = []
    for spec in DATA['npcs']:
        fact = c['facts'].get('contact_presence.' + a.scene_id + '.' + spec['npc_ref'])
        if fact is None: continue
        owner = _anchor(a, fact['receipt_id'])
        values.append(NpcPresence(spec['npc_ref'], spec['name'], a.location_id, room, (owner['event_id'],)))
    return tuple(values)
