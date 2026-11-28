"""Fresh world authority rebuilt from actual terminal and operation sources."""
from copy import deepcopy
from service.combat_rules.validator import fingerprint
from . import RUNTIME_VERSION, EXECUTION_PROFILE
from .contracts import need, closed, exact, scoped, identity
from .installation import verified
from .world_projection import terminal_party, mechanical_party, party_fingerprints
from . import world_effects, world_sources

TRANSFER_ANCHOR_FIELDS = {'transfer_id', 'combat_id', 'runtime_content_pin', 'runtime_state_fingerprint', 'terminal_event_id',
    'owner_request_id', 'owner_receipt_id', 'owner_result_fingerprint', 'clock_op_id', 'clock_receipt_id', 'clock_result_fingerprint',
    'elapsed_catalogue_fingerprint', 'clock_consumption_fingerprint', 'clock_declaration_id', 'clock_before_seconds', 'clock_after_seconds'}
LATEST_SOURCE_FIELDS = {'owner_kind', 'owner_receipt_id', 'owner_result_fingerprint', 'world_receipt_id', 'world_result_fingerprint', 'mechanical_party_fingerprint'}
HOST_WORLD_BINDING_FIELDS = {'contract_version', 'owner_kind', 'owner_receipt_id', 'owner_result_fingerprint', 'world_receipt_id',
    'world_result_fingerprint', 'world_revision', 'world_fingerprint', 'mechanical_party_fingerprint', 'transfer_id', 'runtime_state_fingerprint'}
WORLD_FIELDS = {'contract_version', 'runtime_version', 'execution_profile', 'content_pin', 'scope', 'revision', 'transfer_anchor',
    'transfer_party_source', 'baseline_conditions', 'effects', 'receipts', 'latest_source', 'settled_clock_seconds', 'clock_declaration_id', 'scene_source'}
RECEIPT_FIELDS = {'contract_version', 'receipt_id', 'operation', 'scope', 'request_id', 'source', 'rolls', 'result'}


def _record(host_state, combat_id):
    value = host_state.get('combat_runtime')
    if type(value) is dict and value.get('combat_id') == combat_id: return value
    archive = host_state.get('combat_runtime_archive') or {}
    need(type(archive) is dict and combat_id in archive, 'WORLD_RUNTIME_TRANSFER_REQUIRED', 'Original ended source must remain retained or actually archived')
    return archive[combat_id]


def _terminal(record, pack):
    from .bridge import validate_record
    validate_record(record, pack)
    runtime = record['state']; terminal = [event for event in runtime['events'] if event['payload']['type'] == 'combat_ended']
    need(runtime['combat']['phase'] == 'ended' and runtime['combat']['pending_root_action_id'] is None and not runtime['pending_turn_hooks']
         and not any(w['status'] == 'open' for w in runtime['windows'].values()) and len(terminal) == 1,
         'WORLD_RUNTIME_TRANSFER_REQUIRED', 'Actual terminal combat with all continuations settled required')
    return runtime, terminal[0]


def _result(party, effects, baseline, seconds, declaration):
    return {'mechanical_party_fingerprint': fingerprint(mechanical_party(party)), 'effects_fingerprint': fingerprint(effects),
        'baseline_fingerprint': fingerprint(baseline), 'settled_clock_seconds': seconds, 'clock_declaration_id': declaration}


def _latest(receipt, owner_kind, owner_id, owner_fp):
    return {'owner_kind': owner_kind, 'owner_receipt_id': owner_id, 'owner_result_fingerprint': owner_fp,
        'world_receipt_id': receipt['receipt_id'], 'world_result_fingerprint': fingerprint(receipt),
        'mechanical_party_fingerprint': receipt['result']['mechanical_party_fingerprint']}


def _transfer(record, pack, source_party, transaction, clock_receipt, consumed):
    runtime = record['state']; links = record['resource_ledger']['party']
    source, first, last, catalogue, consumption = world_sources.terminal_source(runtime, pack, transaction, clock_receipt, consumed)
    rid = source['request_id']; scope = runtime['scope']
    transfer_id = identity('common.world_transfer', [scope['game_id'], scope['branch_id'], record['combat_id']])
    party = terminal_party(runtime, source_party, links)
    baseline = world_effects.baseline_conditions(runtime, source_party, links)
    effects = world_effects.from_runtime(runtime, links, last['seconds'], catalogue)
    world_effects.project_conditions(party, links, baseline, effects)
    receipt = {'contract_version': 'common-world-receipt/1', 'receipt_id': transfer_id, 'operation': 'transfer', 'scope': deepcopy(scope),
        'request_id': rid, 'source': {'transaction': deepcopy(transaction), 'clock_receipt': deepcopy(clock_receipt), 'consumed_segments': deepcopy(consumed)},
        'rolls': [], 'result': _result(party, effects, baseline, last['seconds'], last['declaration']['id'])}
    terminal = next(event for event in runtime['events'] if event['payload']['type'] == 'combat_ended')
    anchor = {'transfer_id': transfer_id, 'combat_id': record['combat_id'], 'runtime_content_pin': record['content_pin'],
        'runtime_state_fingerprint': fingerprint(runtime), 'terminal_event_id': terminal['event_id'], 'owner_request_id': transaction['request_id'],
        'owner_receipt_id': transaction['transaction_id'], 'owner_result_fingerprint': fingerprint(transaction), 'clock_op_id': source['op_id'],
        'clock_receipt_id': clock_receipt['receipt_id'], 'clock_result_fingerprint': fingerprint(clock_receipt),
        'elapsed_catalogue_fingerprint': fingerprint(catalogue), 'clock_consumption_fingerprint': fingerprint(consumption),
        'clock_declaration_id': last['declaration']['id'], 'clock_before_seconds': first['seconds'], 'clock_after_seconds': last['seconds']}
    world = {'contract_version': 'common-world/1', 'runtime_version': RUNTIME_VERSION, 'execution_profile': EXECUTION_PROFILE,
        'content_pin': pack.pin['content_fingerprint'], 'scope': {key: scope[key] for key in ('game_id', 'branch_id')}, 'revision': 1,
        'transfer_anchor': anchor, 'transfer_party_source': deepcopy(source_party), 'baseline_conditions': baseline, 'effects': effects,
        'receipts': [receipt], 'latest_source': _latest(receipt, 'combat.runtime', transaction['transaction_id'], fingerprint(transaction)),
        'settled_clock_seconds': last['seconds'], 'clock_declaration_id': last['declaration']['id'],
        'scene_source': {'scope': deepcopy(scope), 'spatial_fingerprint': fingerprint(runtime['spatial']), 'kind': 'terminal_spatial'}}
    return party, world, receipt


def _tick(party, world, record, scope, request_id, clock_receipt, *, provider=None, recorded_rolls=None):
    first, last = world_sources.clock_pair(clock_receipt, scope=scope)
    need(first['seconds'] == world['settled_clock_seconds'] and first['declaration']['id'] == world['clock_declaration_id'],
         'WORLD_TICK_SOURCE', 'Tick must extend the actual settled world source')
    need(clock_receipt['request_id'] == request_id, 'WORLD_TICK_SOURCE', 'World tick and B clock use the actual same Host commit request')
    party = deepcopy(party)
    party, effects, rolls = world_effects.tick(party, world['effects'], record['resource_ledger']['party'], world['baseline_conditions'],
        last['seconds'], provider=provider, recorded_rolls=recorded_rolls)
    source = {'before_world_fingerprint': fingerprint(world), 'clock_receipt': deepcopy(clock_receipt)}
    receipt = {'contract_version': 'common-world-receipt/1', 'receipt_id': identity('common.world_tick', [scope, request_id]),
        'operation': 'tick', 'scope': deepcopy(scope), 'request_id': request_id, 'source': source, 'rolls': rolls,
        'result': _result(party, effects, world['baseline_conditions'], last['seconds'], last['declaration']['id'])}
    owner_fp = fingerprint(receipt)
    result = deepcopy(world); result['effects'] = effects; result['receipts'].append(receipt); result['revision'] += 1
    result['latest_source'] = _latest(receipt, 'world.runtime', receipt['receipt_id'], owner_fp)
    result['settled_clock_seconds'] = last['seconds']
    if not exact(scope, world['scene_source']['scope']):
        result['scene_source'] = {'scope': deepcopy(scope), 'spatial_fingerprint': None, 'kind': 'world_transition'}
    return party, result, receipt


def require_world(host_state, pack, scope):
    verified(pack); scoped(scope)
    current = host_state.get('combat_runtime')
    need(current is None or (type(current) is dict and current.get('state', {}).get('combat', {}).get('phase') == 'ended'),
         'WORLD_ACTIVE_COMBAT', 'Actual active combat owns its actors')
    world = host_state.get('common_world')
    need(type(world) is dict, 'WORLD_RUNTIME_TRANSFER_REQUIRED', 'Actual world transfer is required before ordinary party consumers')
    closed(world, WORLD_FIELDS, 'WORLD_AUTHORITY'); closed(world['scope'], {'game_id', 'branch_id'}, 'WORLD_AUTHORITY')
    need(world['contract_version'] == 'common-world/1' and world['runtime_version'] == RUNTIME_VERSION and world['execution_profile'] == EXECUTION_PROFILE
         and world['content_pin'] == pack.pin['content_fingerprint'] and all(world['scope'][key] == scope[key] for key in world['scope'])
         and type(world['revision']) is int and 1 <= world['revision'] <= 4096 and type(world['receipts']) is list
         and len(world['receipts']) == world['revision'], 'WORLD_AUTHORITY', 'Actual scoped rules and bounded world operation sources required')
    anchor = world['transfer_anchor']; closed(anchor, TRANSFER_ANCHOR_FIELDS, 'WORLD_TRANSFER_ANCHOR')
    original = _record(host_state, anchor['combat_id']); _terminal(original, pack)
    if current is not None:
        need(current['combat_id'] == anchor['combat_id'], 'WORLD_RUNTIME_TRANSFER_REQUIRED', 'The latest ended battle has not transferred yet')
    first = world['receipts'][0]; closed(first, RECEIPT_FIELDS, 'WORLD_RECEIPT')
    need(first['operation'] == 'transfer' and first['contract_version'] == 'common-world-receipt/1', 'WORLD_RECEIPT', 'Initial actual transfer source required')
    closed(first['source'], {'transaction', 'clock_receipt', 'consumed_segments'}, 'WORLD_RECEIPT')
    party, rebuilt, expected = _transfer(original, pack, world['transfer_party_source'], first['source']['transaction'],
        first['source']['clock_receipt'], first['source']['consumed_segments'])
    need(exact(first, expected), 'WORLD_RECEIPT', 'Transfer result differs from actual terminal source')
    request_ids = {first['request_id']}
    for receipt in world['receipts'][1:]:
        closed(receipt, RECEIPT_FIELDS, 'WORLD_RECEIPT'); scoped(receipt['scope'])
        need(receipt['contract_version'] == 'common-world-receipt/1' and receipt['operation'] == 'tick'
             and receipt['request_id'] not in request_ids and all(receipt['scope'][key] == scope[key] for key in ('game_id', 'branch_id')),
             'WORLD_RECEIPT', 'Actual independent world operation source required')
        closed(receipt['source'], {'before_world_fingerprint', 'clock_receipt'}, 'WORLD_RECEIPT')
        need(receipt['source']['before_world_fingerprint'] == fingerprint(rebuilt), 'WORLD_RECEIPT', 'World operations must extend their actual source in order')
        party, rebuilt, expected = _tick(party, rebuilt, original, receipt['scope'], receipt['request_id'], receipt['source']['clock_receipt'], recorded_rolls=receipt['rolls'])
        need(exact(receipt, expected), 'WORLD_RECEIPT', 'World result differs from its actual per-source effect resolution')
        request_ids.add(receipt['request_id'])
    need(exact(rebuilt, world), 'WORLD_AUTHORITY', 'Current world differs from its actual terminal and operation sources')
    need(exact(mechanical_party(host_state.get('party')), mechanical_party(party)), 'WORLD_PARTY_SOURCE', 'Current party differs from the actual mechanical sources')
    clock = host_state.get('world_clock')
    need(type(clock) is dict and clock.get('schema') == 'world-clock/1' and type(clock.get('seconds')) is int
         and clock.get('declaration', {}).get('id') == world['clock_declaration_id'] and clock['seconds'] == world['settled_clock_seconds'],
         'WORLD_TICK_REQUIRED', 'World effect projection must be settled against the one actual B clock')
    return world, original


def _material(host_state, pack, scope):
    world = host_state['common_world']
    value = {'contract_version': 'common-world-party/1', 'scope': deepcopy(scope), 'content_pin': pack.pin['content_fingerprint'],
        **party_fingerprints(host_state['party']), 'world_revision': world['revision'], 'world_fingerprint': fingerprint(world),
        'transfer_anchor': deepcopy(world['transfer_anchor']), 'latest_source': deepcopy(world['latest_source'])}
    return {**value, 'evidence_fingerprint': fingerprint(value)}


def world_party(host_state, pack, scope):
    require_world(host_state, pack, scope)
    return _material(host_state, pack, scope)


def host_world_binding(material):
    source = material['latest_source']; anchor = material['transfer_anchor']
    value = {'contract_version': 'common-world-binding/1', **deepcopy(source), 'world_revision': material['world_revision'],
        'world_fingerprint': material['world_fingerprint'], 'transfer_id': anchor['transfer_id'], 'runtime_state_fingerprint': anchor['runtime_state_fingerprint']}
    closed(value, HOST_WORLD_BINDING_FIELDS, 'WORLD_SOURCE')
    return value


def propose_world_transfer(host_state, before, proposal, pack, *, record, clock_proposal, consumed_segments):
    from .integrity import validate_proposal
    validate_proposal(before, proposal, pack); _terminal(record, pack)
    need(exact(host_state.get('combat_runtime', {}).get('state'), before) and exact(record['state'], proposal['state']),
         'WORLD_TRANSFER_SOURCE', 'Actual Host current runtime and original end proposal required')
    need(type(clock_proposal) is dict and clock_proposal.get('continuation_authorized') is True
         and clock_proposal.get('replayed') is False, 'WORLD_TIME_BINDING', 'A fresh actual B terminal clock proposal is required')
    clock_receipt = clock_proposal['receipt']; proposed = clock_proposal['state']
    world_sources.clock_pair(clock_receipt, scope=before['scope'], before=host_state.get('world_clock'), after=proposed.get('world_clock'))
    need(exact(proposed.get('party'), host_state.get('party')) and exact(proposed.get('combat_runtime'), host_state.get('combat_runtime')),
         'WORLD_TIME_BINDING', 'Clock proposal cannot replace the current mechanical owner or party')
    need(host_state.get('common_world') is None, 'WORLD_ALREADY_TRANSFERRED', 'Next transfer requires the explicit second-battle lifecycle')
    party, world, receipt = _transfer(record, pack, host_state['party'], proposal['transaction'], clock_receipt, consumed_segments)
    work = deepcopy(proposed); work['party'] = party; work['common_world'] = world; work['combat_runtime'] = deepcopy(record)
    material = _material(work, pack, before['scope'])
    return {'state': work, 'receipt': receipt, 'world_party': material, 'world_binding': host_world_binding(material),
        'drafts': [], 'replayed': False, 'stage': 'common_world_proposal_not_saved'}


def propose_world_tick(host_state, pack, *, scope, request_id, clock_proposal, provider=None):
    world, record = require_world(host_state, pack, scope)
    need(type(clock_proposal) is dict and clock_proposal.get('receipt') is not None, 'WORLD_TICK_SOURCE', 'Actual B time proposal required')
    clock_receipt = world_sources.proposal_clock(clock_proposal)
    old = next((r for r in world['receipts'] if r['request_id'] == request_id), None)
    if old is not None:
        need(old['operation'] == 'tick' and exact(old['source']['clock_receipt'], clock_receipt), 'WORLD_REQUEST_REUSE', 'Original world request cannot change its clock source')
        return {'state': deepcopy(host_state), 'receipt': deepcopy(old), 'drafts': [], 'replayed': True, 'stage': 'common_world_original_result'}
    need(clock_proposal.get('replayed') is False and clock_proposal.get('continuation_authorized', True) is True,
         'WORLD_TICK_SOURCE', 'An old B result does not authorize a new world operation')
    proposed = clock_proposal['state']
    world_sources.clock_pair(clock_receipt, scope=scope, before=host_state['world_clock'], after=proposed.get('world_clock'))
    need(exact(proposed.get('party'), host_state.get('party')) and exact(proposed.get('common_world'), world)
         and exact(proposed.get('combat_runtime'), host_state.get('combat_runtime')), 'WORLD_TICK_SOURCE', 'Time proposal cannot rewrite current mechanical state')
    need(world['revision'] < 4096, 'WORLD_LEDGER_FULL', 'Bounded world history reached')
    party, after, receipt = _tick(host_state['party'], world, record, scope, request_id, clock_receipt, provider=provider)
    work = deepcopy(proposed); work['party'] = party; work['common_world'] = after
    material = _material(work, pack, scope); binding = host_world_binding(material)
    draft = {'type': 'world.runtime', 'source': 'engine', 'payload_v': 1, 'causation_id': None, 'call_id': None,
        'payload': {'schema': 'common-world-event/1', 'kind': 'tick', 'receipt': deepcopy(receipt), 'world_binding': binding}}
    return {'state': work, 'receipt': receipt, 'world_party': material, 'world_binding': binding, 'drafts': [draft],
        'replayed': False, 'stage': 'common_world_proposal_not_saved'}

