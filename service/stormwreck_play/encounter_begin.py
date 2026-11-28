"""One same-commit pending link from an actual complete C next-begin proposal."""
from copy import deepcopy
from service.combat_rules.validator import fingerprint

BINDING_FIELDS = {'schema', 'pending_id', 'combat_id', 'begin_event_id', 'module_encounter',
    'runtime_begin_event_id', 'runtime_begin_event_fingerprint', 'before_world_fingerprint', 'before_party_fingerprint'}


def _module(p):
    return {'id': p['pending_id'], 'encounter_id': p['encounter_id'], 'source_policy_sha256': p['source_policy_sha256'],
        'location_id': p['location_id'], 'room_id': p['room_id']}


def _runtime_start(record, request_id):
    from . import service as b
    rows = [e for e in record['state']['events'] if e.get('request_id') == request_id
        and e.get('payload', {}).get('type') == 'combat_started']
    b._need(len(rows) == 1, 'PENDING_BEGIN_SOURCE', '需要这次实际C开战事件原件。')
    return rows[0]


def propose_encounter_begin(state, a, *, pending_id, begin_proposal, begin_event_id, request_id, module_encounter):
    from . import service as b, traversal as t
    c = b._core(state, a); b._writable(state, a)
    p = t._find(state, c, a, pending_id); origin = t._owner_event(a, p)
    rooms = {'stormwreck.shipwreck.captain': 'room.C4', 'stormwreck.shipwreck.lower': 'room.C8',
        'stormwreck.shipwreck.harpy': 'room.C1'}
    b._need(p['encounter_id'] in rooms and p['location_id'] == a.location_id == 'cursed_shipwreck'
        and p['room_id'] == b._room(c, a) == rooms[p['encounter_id']] and p['scene_id'] == a.scene_id
        and module_encounter == _module(p), 'PENDING_BEGIN_SOURCE', '本口只绑定当前实际房间的同一批有限模组威胁。')
    b._need('encounter.link.' + pending_id not in c['facts'] and 'encounter.cleared.' + p['encounter_id'] not in c['facts'],
        'PENDING_LINK_CONFLICT', '这份威胁已绑定或处理；原开战请求只读，不创建第二份战斗。')
    b._need(b._text(request_id) and b._text(begin_event_id) and begin_event_id not in t._events(a)
        and request_id not in c['requests'] and len(c['requests']) < 4096,
        'PENDING_BEGIN_SOURCE', '同次开战需要尚未使用的Host请求与预分配实际事件身份。')
    fields = {'state', 'built', 'record', 'archived_combat_id', 'drafts', 'replayed', 'stage'}
    b._need(type(begin_proposal) is dict and set(begin_proposal) == fields and begin_proposal['replayed'] is False
        and begin_proposal['drafts'] == [], 'PENDING_BEGIN_SOURCE', '需要C完整、尚未提交的实际next-begin提议。')
    work = begin_proposal['state']; record = begin_proposal['record']; built = begin_proposal['built']
    before_record = state.get('combat_runtime') or {}; scope = {'game_id': a.game_id, 'branch_id': a.branch_id, 'scene_id': a.scene_id}
    b._need(type(work) is dict and type(record) is dict and type(built) is dict
        and work.get('combat_runtime') == record and built.get('state') == record.get('state')
        and record.get('begin_request_id') == request_id and record.get('combat_id') != before_record.get('combat_id')
        and begin_proposal['archived_combat_id'] == before_record.get('combat_id')
        and ((before_record.get('state') or {}).get('combat', {}).get('phase') == 'ended'
            if before_record else (state.get('common_world') or {}).get('contract_version') == 'common-world/3'),
        'PENDING_BEGIN_SOURCE', '本次必须实际创建新战斗并原样归档已转移旧战。')
    expected = deepcopy(state)
    if before_record: expected.setdefault('combat_runtime_archive', {}).setdefault(before_record['combat_id'], deepcopy(before_record))
    expected['combat_runtime'] = deepcopy(record)
    b._need(work == expected and built.get('combat_id') == record['combat_id']
        and built.get('content_pin') == record.get('content_pin') and record.get('execution_profile') == 'common.dual_space.v3',
        'PENDING_BEGIN_SOURCE', 'C开场提议只能新增真实record/归档，不能改人物、世界钟或原玩法状态。')
    runtime = record['state']; capsule = runtime.get('initial_resource_import', {}).get('report', {}).get('world_import') or {}
    b._need(runtime.get('scope') == scope and runtime.get('combat', {}).get('phase') != 'ended'
        and t._roster(runtime, p['roster'])
        and {x['entity_id'] for x in runtime['combat']['participants'] if x['faction_id'] == 'party'} == {x.actor_id for x in a.party}
        and len(runtime['combat']['participants']) == len(a.party) + sum(row['count'] for row in p['roster'])
        and capsule.get('party') == state.get('party') and capsule.get('world_fingerprint') == fingerprint(state.get('common_world'))
        and capsule.get('clock_seconds') == state.get('world_clock', {}).get('seconds'),
        'PENDING_BEGIN_SOURCE', '实际C开战必须导入当前全队资源、同一世界来源和精确两只来源僵尸。')
    start = _runtime_start(record, request_id)
    binding = {'schema': 'stormwreck-encounter-begin-source/1', 'pending_id': pending_id, 'combat_id': record['combat_id'],
        'begin_event_id': begin_event_id, 'module_encounter': deepcopy(module_encounter),
        'runtime_begin_event_id': start['event_id'], 'runtime_begin_event_fingerprint': fingerprint(start),
        'before_world_fingerprint': fingerprint(state['common_world']), 'before_party_fingerprint': fingerprint(state['party'])}
    intent = {'request_id': request_id, 'action_id': 'encounter.link', 'target_id': pending_id, 'parameters': {'event_id': begin_event_id}}
    digest = b._sha(intent); receipt_id = 'spr-' + b._sha([a.game_id, a.branch_id, request_id, digest])[:32]
    fact_key = 'encounter.link.' + pending_id
    fact = {'receipt_id': receipt_id, 'source': deepcopy(p['source']), 'evidence': [origin['event_id'], begin_event_id],
        'status': 'linked', 'pending_id': pending_id, 'encounter_id': p['encounter_id'], 'combat_id': record['combat_id'],
        'begin_event_id': begin_event_id}
    c['facts'][fact_key] = fact; c['schema'] = b.SCHEMA
    groups = ('facts', 'observed', 'quests', 'instances', 'claims', 'statues', 'installed')
    effects = {group: ({fact_key: deepcopy(fact)} if group == 'facts' else {}) for group in groups}
    effects.update(position=deepcopy(c['position']), visited_added=[], removed_facts=[], removed_installed=[])
    result = {'kind': 'pending_linked', 'pending_id': pending_id, 'combat_id': record['combat_id']}
    from .consequences import POLICY_SHA256
    receipt = {'schema': 'stormwreck-play-receipt/6', 'producer_policy_sha256': POLICY_SHA256,
        'receipt_id': receipt_id, 'game_id': a.game_id, 'branch_id': a.branch_id, 'request_id': request_id,
        'intent_sha256': digest, 'intent': intent, 'catalog_sha256': b.CATALOG_SHA256, 'source_revision': a.revision,
        'scene_id': a.scene_id, 'location_id': a.location_id, 'actor_id': a.actor_id,
        'action_id': 'encounter.link', 'target_id': pending_id, 'source_event_ids': [origin['event_id'], begin_event_id],
        'effects': effects, 'changed_fact_ids': [fact_key], 'result': result, 'encounter_begin_source': binding}
    c['requests'][request_id] = {'intent_sha256': digest, 'receipt': deepcopy(receipt)}
    after = deepcopy(work); after[b.KEY] = c
    draft = {'type': 'engine.play', 'source': 'engine', 'payload_v': 1, 'causation_id': None, 'call_id': None,
        'payload': {'schema': b.SCHEMA, 'receipt_id': receipt_id, 'receipt_sha256': b._sha(receipt), 'receipt': deepcopy(receipt)}}
    return {'ok': True, 'state': after, 'drafts': [draft], 'receipt': receipt, 'result': result,
        'module_encounter': deepcopy(module_encounter), 'begin_binding': binding, 'replayed': False}


def validate_saved(state, a, receipt):
    """Only actual persisted envelopes satisfy the previously unsaved binding."""
    from . import service as b, traversal as t
    binding = receipt.get('encounter_begin_source')
    b._need(type(binding) is dict and set(binding) == BINDING_FIELDS
        and binding['schema'] == 'stormwreck-encounter-begin-source/1'
        and receipt['action_id'] == 'encounter.link' and receipt['target_id'] == binding['pending_id']
        and receipt['intent']['parameters'] == {'event_id': binding['begin_event_id']},
        'PENDING_BEGIN_SOURCE', '同次开战绑定缺少明确的原件身份。')
    events = t._events(a); begin = events.get(binding['begin_event_id'])
    links = [e for e in events.values() if e.get('type') == 'engine.play' and e.get('payload', {}).get('receipt') == receipt]
    b._need(len(links) == 1 and begin is not None and begin.get('type') == 'combat.runtime'
        and begin.get('payload', {}).get('kind') == 'combat_start'
        and begin['payload'].get('combat_id') == binding['combat_id']
        and begin['payload'].get('module_encounter') == binding['module_encounter'],
        'PENDING_BEGIN_SOURCE', '真实combat_start与同次玩法link必须完整保存。')
    b._need(all(e.get('branch_id') == receipt['branch_id'] and e.get('scene_id') == receipt['scene_id']
        and e.get('request_id') == receipt['request_id'] and e.get('engine_revision') == receipt['source_revision'] + 1
        and type(e.get('seq')) is int and e['seq'] > 0 for e in (begin, links[0])),
        'PENDING_BEGIN_SOURCE', '开战与link不属于同一实际Host提交。')
    fact = receipt['effects']['facts'].get('encounter.link.' + binding['pending_id']) or {}
    refs = fact.get('evidence') or []; origin = events.get(refs[0]) if len(refs) == 2 else None
    owner = (origin or {}).get('payload', {}).get('receipt') or {}
    pending = [p for p in owner.get('result', {}).get('pending_encounters', []) if p.get('pending_id') == binding['pending_id']]
    b._need(len(pending) == 1 and origin['seq'] < begin['seq'] and origin['seq'] < links[0]['seq']
        and _module(pending[0]) == binding['module_encounter'] and refs[1] == binding['begin_event_id']
        and fact.get('status') == 'linked' and fact.get('combat_id') == binding['combat_id'],
        'PENDING_BEGIN_SOURCE', '实际新战必须继续原已耐久的到达威胁。')
    current = state.get('combat_runtime') or {}
    record = current if current.get('combat_id') == binding['combat_id'] else (state.get('combat_runtime_archive') or {}).get(binding['combat_id'])
    b._need(type(record) is dict and record.get('content_pin') == begin['payload'].get('content_pin')
        and t._roster(record['state'], pending[0]['roster']), 'PENDING_BEGIN_SOURCE', '实际开战record或归档中的精确来源名册缺失。')
    raw = record['state']; capsule = raw.get('initial_resource_import', {}).get('report', {}).get('world_import') or {}
    start = _runtime_start(record, receipt['request_id'])
    b._need(raw.get('scope') == {'game_id': receipt['game_id'], 'branch_id': receipt['branch_id'], 'scene_id': receipt['scene_id']}
        and start['event_id'] == binding['runtime_begin_event_id'] and fingerprint(start) == binding['runtime_begin_event_fingerprint']
        and capsule.get('world_fingerprint') == binding['before_world_fingerprint']
        and fingerprint(capsule.get('party')) == binding['before_party_fingerprint'],
        'PENDING_BEGIN_SOURCE', '实际C原start、历史人物和世界输入与原绑定不一致。')
