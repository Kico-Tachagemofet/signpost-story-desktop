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
    'transfer_party_source', 'baseline_conditions', 'effects', 'receipts', 'latest_source', 'settled_clock_seconds', 'clock_declaration_id', 'scene_source', 'spatial'}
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
    party = terminal_party(runtime, source_party, links, pack=pack)
    baseline = world_effects.baseline_conditions(runtime, source_party, links)
    effects = world_effects.from_runtime(runtime, links, last['seconds'], catalogue,pack=pack)
    world_effects.project_conditions(party, links, baseline, effects)
    receipt = {'contract_version': 'common-world-receipt/2', 'receipt_id': transfer_id, 'operation': 'transfer', 'scope': deepcopy(scope),
        'request_id': rid, 'source': {'transaction': deepcopy(transaction), 'clock_receipt': deepcopy(clock_receipt), 'consumed_segments': deepcopy(consumed)},
        'rolls': [], 'result': _result(party, effects, baseline, last['seconds'], last['declaration']['id'])}
    terminal = next(event for event in runtime['events'] if event['payload']['type'] == 'combat_ended')
    anchor = {'transfer_id': transfer_id, 'combat_id': record['combat_id'], 'runtime_content_pin': record['content_pin'],
        'runtime_state_fingerprint': fingerprint(runtime), 'terminal_event_id': terminal['event_id'], 'owner_request_id': transaction['request_id'],
        'owner_receipt_id': transaction['transaction_id'], 'owner_result_fingerprint': fingerprint(transaction), 'clock_op_id': source['op_id'],
        'clock_receipt_id': clock_receipt['receipt_id'], 'clock_result_fingerprint': fingerprint(clock_receipt),
        'elapsed_catalogue_fingerprint': fingerprint(catalogue), 'clock_consumption_fingerprint': fingerprint(consumption),
        'clock_declaration_id': last['declaration']['id'], 'clock_before_seconds': first['seconds'], 'clock_after_seconds': last['seconds']}
    world = {'contract_version': 'common-world/2', 'runtime_version': RUNTIME_VERSION, 'execution_profile': EXECUTION_PROFILE,
        'content_pin': pack.pin['content_fingerprint'], 'scope': {key: scope[key] for key in ('game_id', 'branch_id')}, 'revision': 1,
        'transfer_anchor': anchor, 'transfer_party_source': deepcopy(source_party), 'baseline_conditions': baseline, 'effects': effects,
        'receipts': [receipt], 'latest_source': _latest(receipt, 'combat.runtime', transaction['transaction_id'], fingerprint(transaction)),
        'settled_clock_seconds': last['seconds'], 'clock_declaration_id': last['declaration']['id'],
        'scene_source': {'scope': deepcopy(scope), 'spatial_fingerprint': fingerprint(runtime['spatial']), 'kind': 'terminal_spatial'},
        'spatial': deepcopy(runtime['spatial'])}
    from .world_scenes import enabled,from_terminal
    if enabled(pack):
        current_scene=from_terminal(party,runtime,pack,last['seconds'])
        if current_scene is not None:
            from .world_scenes import create_spatial
            world['scene_source']=current_scene;world['spatial']=create_spatial(party,current_scene,pack,scope)
            world['scene_source']['spatial_fingerprint']=fingerprint(world['spatial'])
    return party, world, receipt


def _tick(party, world, record, scope, request_id, clock_receipt, *, provider=None, recorded_rolls=None, position_source=None, pack=None,continuation=None):
    first, last = world_sources.clock_pair(clock_receipt, scope=scope)
    need(first['seconds'] == world['settled_clock_seconds'] and first['declaration']['id'] == world['clock_declaration_id'],
         'WORLD_TICK_SOURCE', 'Tick must extend the actual settled world source')
    need(clock_receipt['request_id'] == request_id, 'WORLD_TICK_SOURCE', 'World tick and B clock use the actual same Host commit request')
    arrival = None
    if position_source is not None:
        from .world_positions import validate_source
        _, arrival = validate_source(party, world, scope, position_source, clock_receipt, pack)
    party = deepcopy(party);new_data=None
    if world['scene_source'].get('kind')=='world_scene' or 'retained_scene_source' in world['scene_source']:
        from .world_actions import tick_data
        new_data=tick_data(party,world,record,pack,scope,request_id,clock_receipt,provider=provider,
            recorded_rolls=recorded_rolls,position_source=position_source,continuation=continuation)
        if new_data['status']=='pending':return new_data
        party,effects,rolls=new_data['party'],new_data['effects'],new_data['rolls']
    else:
        party, effects, rolls = world_effects.tick(party, world['effects'], record['resource_ledger']['party'], world['baseline_conditions'],
            last['seconds'], provider=provider, recorded_rolls=recorded_rolls)
    source = {'before_world_fingerprint': fingerprint(world), 'clock_receipt': deepcopy(clock_receipt)}
    receipt = {'contract_version': 'common-world-receipt/2', 'receipt_id': identity('common.world_tick', [scope, request_id]),
        'operation': 'tick', 'scope': deepcopy(scope), 'request_id': request_id, 'source': source, 'rolls': rolls,
        'result': _result(party, effects, world['baseline_conditions'], last['seconds'], last['declaration']['id'])}
    if arrival is not None:
        source['position_source'] = deepcopy(position_source)
        receipt.update(contract_version='common-world-receipt/3', operation='transit',
            receipt_id=identity('common.world_transit', [scope, request_id]))
    if new_data is not None:
        source['frame']=deepcopy(new_data['frame']);receipt['contract_version']='common-world-receipt/5'
    owner_fp = fingerprint(receipt)
    result = deepcopy(world); result['effects'] = effects; result['receipts'].append(receipt); result['revision'] += 1
    result['latest_source'] = _latest(receipt, 'world.runtime', receipt['receipt_id'], owner_fp)
    result['settled_clock_seconds'] = last['seconds']
    if new_data is not None:
        result['scene_source']=deepcopy(new_data['scene_source']);result['spatial']=deepcopy(new_data['spatial'])
    if arrival is not None:
        from .world_scenes import enabled,bind_arrival
        if enabled(pack):
            interim={**deepcopy(world),'scene_source':deepcopy(result['scene_source']),'settled_clock_seconds':last['seconds']}
            place,spatial=bind_arrival(party,interim,pack,scope,arrival,position_source)
            result['scene_source']=place;result['spatial']=spatial
        else:
            result['scene_source'] = arrival
            result['spatial'] = None
    elif not exact(scope, world['scene_source']['scope']):
        result['scene_source'] = {'scope': deepcopy(scope), 'spatial_fingerprint': None, 'kind': 'world_transition'}
        result['spatial'] = None
    return party, result, receipt


def _transaction_record(host_state, transaction, pack):
    archive = host_state.get('combat_runtime_archive') or {}
    need(type(archive) is dict and len(archive) <= 4096, 'WORLD_ARCHIVE', 'Bounded actual archived records required')
    candidates = list(archive.values())
    if host_state.get('combat_runtime') is not None: candidates.append(host_state['combat_runtime'])
    found = [row for row in candidates if type(row) is dict and type(row.get('state')) is dict
             and fingerprint(row['state']) == transaction['after_fingerprint']]
    unique = {row.get('combat_id'): row for row in found}
    need(len(unique) == 1 and all(exact(found[0], row) for row in found), 'WORLD_RUNTIME_TRANSFER_REQUIRED', 'Actual retained terminal record for this transaction is required')
    original = next(iter(unique.values())); _terminal(original, pack)
    return original


def _transfer_again(party, world, record, pack, transaction, clock_receipt, consumed):
    from . import world_import
    imported = world_import.selected(record['state'])
    need(imported is not None and exact(imported, world_import.capsule(party, world, pack, record['state']['scope'],version=imported['contract_version'])),
         'WORLD_BEGIN_SOURCE', 'Later transfer must extend the same actual world source used by its begin')
    party, latest, receipt = _transfer(record, pack, party, transaction, clock_receipt, consumed)
    rebuilt = deepcopy(latest)
    if world['contract_version']=='common-world/3':
        rebuilt.pop('transfer_anchor');rebuilt['contract_version']='common-world/3';rebuilt['origin_source']=deepcopy(world['origin_source'])
    rebuilt['transfer_party_source'] = deepcopy(world['transfer_party_source'])
    rebuilt['revision'] = world['revision'] + 1; rebuilt['receipts'] = [*deepcopy(world['receipts']), receipt]
    return party, rebuilt, receipt


def _source_world(host_state, pack, scope, wanted=None):
    """Full retained sources only; callers separately gate current authority."""
    verified(pack); scoped(scope)
    world = host_state.get('common_world')
    need(type(world) is dict, 'WORLD_RUNTIME_TRANSFER_REQUIRED', 'Actual world transfer is required before ordinary party consumers')
    if world.get('contract_version')=='common-world/3':
        from .world_start import source_world
        return source_world(host_state,pack,scope,wanted)
    closed(world, WORLD_FIELDS, 'WORLD_AUTHORITY'); closed(world['scope'], {'game_id', 'branch_id'}, 'WORLD_AUTHORITY')
    need(world['contract_version'] == 'common-world/2' and world['runtime_version'] == RUNTIME_VERSION and world['execution_profile'] == EXECUTION_PROFILE
         and world['content_pin'] == pack.pin['content_fingerprint'] and all(world['scope'][key] == scope[key] for key in world['scope'])
         and type(world['revision']) is int and 1 <= world['revision'] <= 4096 and type(world['receipts']) is list
         and len(world['receipts']) == world['revision'], 'WORLD_AUTHORITY', 'Actual scoped rules and bounded world operation sources required')
    anchor = world['transfer_anchor']; closed(anchor, TRANSFER_ANCHOR_FIELDS, 'WORLD_TRANSFER_ANCHOR')
    first = world['receipts'][0]; closed(first, RECEIPT_FIELDS, 'WORLD_RECEIPT')
    need(first['operation'] == 'transfer' and first['contract_version'] == 'common-world-receipt/2', 'WORLD_RECEIPT', 'Initial actual transfer source required')
    closed(first['source'], {'transaction', 'clock_receipt', 'consumed_segments'}, 'WORLD_RECEIPT')
    original = _transaction_record(host_state, first['source']['transaction'], pack)
    party, rebuilt, expected = _transfer(original, pack, world['transfer_party_source'], first['source']['transaction'],
        first['source']['clock_receipt'], first['source']['consumed_segments'])
    need(exact(first, expected), 'WORLD_RECEIPT', 'Transfer result differs from actual terminal source')
    request_ids = {first['request_id']}; combat_ids = {original['combat_id']}; owner_ids = set()
    found = (deepcopy(party), deepcopy(rebuilt)) if fingerprint(rebuilt) == wanted else None
    for receipt in world['receipts'][1:]:
        closed(receipt, RECEIPT_FIELDS, 'WORLD_RECEIPT'); scoped(receipt['scope'])
        need((receipt['contract_version'], receipt['operation']) in (('common-world-receipt/2', 'tick'),
                ('common-world-receipt/2', 'operation'), ('common-world-receipt/2', 'transfer'), ('common-world-receipt/3', 'transit'),
                ('common-world-receipt/5','tick'),('common-world-receipt/5','transit'))
             and receipt['request_id'] not in request_ids and all(receipt['scope'][key] == scope[key] for key in ('game_id', 'branch_id')),
             'WORLD_RECEIPT', 'Actual independent world operation source required')
        if receipt['operation'] == 'transfer':
            closed(receipt['source'], {'transaction', 'clock_receipt', 'consumed_segments'}, 'WORLD_RECEIPT')
            original = _transaction_record(host_state, receipt['source']['transaction'], pack)
            need(original['combat_id'] not in combat_ids, 'WORLD_REQUEST_REUSE', 'One actual transfer per combat')
            combat_ids.add(original['combat_id'])
            party, rebuilt, expected = _transfer_again(party, rebuilt, original, pack, receipt['source']['transaction'], receipt['source']['clock_receipt'], receipt['source']['consumed_segments'])
        else:
            closed(receipt['source'], {'before_world_fingerprint', 'clock_receipt'} | ({'mechanical'} if receipt['operation'] == 'operation'
                else {'position_source'} if receipt['operation'] == 'transit' else set())
                |({'frame'} if receipt['contract_version']=='common-world-receipt/5' else set()), 'WORLD_RECEIPT')
            need(receipt['source']['before_world_fingerprint'] == fingerprint(rebuilt), 'WORLD_RECEIPT', 'World operations must extend their actual source in order')
            if receipt['operation'] in ('tick', 'transit'):
                party, rebuilt, expected = _tick(party, rebuilt, original, receipt['scope'], receipt['request_id'], receipt['source']['clock_receipt'],
                    recorded_rolls=receipt['rolls'], position_source=receipt['source'].get('position_source'), pack=pack,
                    continuation=receipt['source'].get('frame'))
            else:
                owner = receipt['source']['mechanical']['transaction_id']
                need(owner not in owner_ids, 'WORLD_REQUEST_REUSE', 'One actual result per C world owner')
                owner_ids.add(owner)
                party, rebuilt, expected = _operation(party, rebuilt, original, receipt['source']['mechanical'], receipt['source']['clock_receipt'], pack)
        need(exact(receipt, expected), 'WORLD_RECEIPT', 'World result differs from its actual per-source effect resolution')
        request_ids.add(receipt['request_id'])
        if fingerprint(rebuilt) == wanted: found = (deepcopy(party), deepcopy(rebuilt))
    need(exact(rebuilt, world), 'WORLD_AUTHORITY', 'Current world differs from its actual terminal and operation sources')
    return party, world, original, found


def source_snapshot(host_state, pack, scope, world_fingerprint):
    _, _, _, found = _source_world(host_state, pack, scope, wanted=world_fingerprint)
    need(found is not None, 'WORLD_BEGIN_SOURCE', 'The actual retained world history does not contain the saved begin source')
    return found


def require_world(host_state, pack, scope):
    current = host_state.get('combat_runtime')
    need(current is None or (type(current) is dict and current.get('state', {}).get('combat', {}).get('phase') == 'ended'),
         'WORLD_ACTIVE_COMBAT', 'Actual active combat owns its actors')
    party, world, original, _ = _source_world(host_state, pack, scope)
    if current is not None:
        need(original is not None and current['combat_id'] == (world['transfer_anchor']['combat_id'] if world['contract_version']=='common-world/2' else original['combat_id']), 'WORLD_RUNTIME_TRANSFER_REQUIRED', 'The latest ended battle has not transferred yet')
    need(exact(mechanical_party(host_state.get('party')), mechanical_party(party)), 'WORLD_PARTY_SOURCE', 'Current party differs from the actual mechanical sources')
    clock = host_state.get('world_clock')
    need(type(clock) is dict and clock.get('schema') == 'world-clock/1' and type(clock.get('seconds')) is int
         and clock.get('declaration', {}).get('id') == world['clock_declaration_id'] and clock['seconds'] == world['settled_clock_seconds'],
         'WORLD_TICK_REQUIRED', 'World effect projection must be settled against the one actual B clock')
    return world, original


def _material(host_state, pack, scope):
    world = host_state['common_world']
    if world['contract_version']=='common-world/3':
        value={'contract_version':'common-world-party/2','scope':deepcopy(scope),'content_pin':pack.pin['content_fingerprint'],
            **party_fingerprints(host_state['party']),'world_revision':world['revision'],'world_fingerprint':fingerprint(world),
            'origin_source':deepcopy(world['origin_source']),'latest_source':deepcopy(world['latest_source'])}
        return {**value,'evidence_fingerprint':fingerprint(value)}
    value = {'contract_version': 'common-world-party/1', 'scope': deepcopy(scope), 'content_pin': pack.pin['content_fingerprint'],
        **party_fingerprints(host_state['party']), 'world_revision': world['revision'], 'world_fingerprint': fingerprint(world),
        'transfer_anchor': deepcopy(world['transfer_anchor']), 'latest_source': deepcopy(world['latest_source'])}
    return {**value, 'evidence_fingerprint': fingerprint(value)}


def world_party(host_state, pack, scope):
    require_world(host_state, pack, scope)
    return _material(host_state, pack, scope)


def host_world_binding(material):
    if material['contract_version']=='common-world-party/2':
        origin=material['origin_source']
        return {'contract_version':'common-world-binding/2',**deepcopy(material['latest_source']),
            'world_revision':material['world_revision'],'world_fingerprint':material['world_fingerprint'],
            'origin_source_id':origin['source_id'],'origin_source_fingerprint':fingerprint(origin)}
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
    if host_state.get('common_world') is None:
        party, world, receipt = _transfer(record, pack, host_state['party'], proposal['transaction'], clock_receipt, consumed_segments)
    else:
        source_party, source_world, _, _ = _source_world(host_state, pack, before['scope'])
        party, world, receipt = _transfer_again(source_party, source_world, record, pack, proposal['transaction'], clock_receipt, consumed_segments)
    work = deepcopy(proposed); work['party'] = party; work['common_world'] = world; work['combat_runtime'] = deepcopy(record)
    material = _material(work, pack, before['scope'])
    return {'state': work, 'receipt': receipt, 'world_party': material, 'world_binding': host_world_binding(material),
        'drafts': [], 'replayed': False, 'stage': 'common_world_proposal_not_saved'}


def propose_world_tick(host_state, pack, *, scope, request_id, clock_proposal, provider=None, position_source=None,continuation=None):
    world, record = require_world(host_state, pack, scope)
    need(type(clock_proposal) is dict and clock_proposal.get('receipt') is not None, 'WORLD_TICK_SOURCE', 'Actual B time proposal required')
    clock_receipt = world_sources.proposal_clock(clock_proposal)
    old = next((r for r in world['receipts'] if r['request_id'] == request_id), None)
    if old is not None:
        need(old['operation'] == ('transit' if position_source is not None else 'tick')
             and exact(old['source']['clock_receipt'], clock_receipt)
             and exact(old['source'].get('position_source'), position_source), 'WORLD_REQUEST_REUSE', 'Original world request cannot change its clock or position source')
        return {'state': deepcopy(host_state), 'receipt': deepcopy(old), 'drafts': [], 'replayed': True, 'stage': 'common_world_original_result'}
    need(clock_proposal.get('replayed') is False and clock_proposal.get('continuation_authorized', True) is True,
         'WORLD_TICK_SOURCE', 'An old B result does not authorize a new world operation')
    proposed = clock_proposal['state']
    world_sources.clock_pair(clock_receipt, scope=scope, before=host_state['world_clock'], after=proposed.get('world_clock'))
    need(exact(proposed.get('party'), host_state.get('party')) and exact(proposed.get('common_world'), world)
         and exact(proposed.get('combat_runtime'), host_state.get('combat_runtime')), 'WORLD_TICK_SOURCE', 'Time proposal cannot rewrite current mechanical state')
    need(world['revision'] < 4096, 'WORLD_LEDGER_FULL', 'Bounded world history reached')
    if position_source is not None:
        from .world_positions import validate_source, current_source
        origin, _ = validate_source(host_state['party'], world, scope, position_source, clock_receipt, pack)
        current_source(host_state, position_source, origin)
        need(exact(position_source['receipt'], clock_proposal.get('receipt')), 'WORLD_POSITION_SOURCE', 'The same complete actual B arrival proposal is required')
    tick = _tick(host_state['party'], world, record, scope, request_id, clock_receipt, provider=provider,
        position_source=position_source, pack=pack,continuation=continuation)
    if type(tick) is dict:
        return {**tick,'state':deepcopy(host_state),'drafts':[],'replayed':False,'continuation_authorized':False,'stage':'common_world_action_pending'}
    party,after,receipt=tick
    work = deepcopy(proposed); work['party'] = party; work['common_world'] = after
    material = _material(work, pack, scope); binding = host_world_binding(material)
    draft = {'type': 'world.runtime', 'source': 'engine', 'payload_v': 1, 'causation_id': None, 'call_id': None,
        'payload': {'schema': 'common-world-event/5' if receipt['contract_version']=='common-world-receipt/5' else 'common-world-event/3' if position_source is not None else 'common-world-event/2',
            'kind': 'transit' if position_source is not None else 'tick', 'receipt': deepcopy(receipt), 'world_binding': binding}}
    return {'state': work, 'receipt': receipt, 'world_party': material, 'world_binding': binding, 'drafts': [draft],
        'replayed': False,'status':'completed', 'stage': 'common_world_proposal_not_saved'}


def _operation(party, world, record, mechanical, clock_receipt, pack):
    from .world_operations import _validate, _time_source, BINDING_FIELDS, TIME_FIELDS
    _validate(party, world, record, mechanical, pack)
    source = clock_receipt.get('owned_source'); closed(source, TIME_FIELDS, 'WORLD_TIME_BINDING')
    need(exact(source, _time_source(mechanical, {key: source[key] for key in BINDING_FIELDS})),
         'WORLD_TIME_BINDING', 'Actual B clock must own exactly this complete C mechanical result')
    first, last = world_sources.clock_pair(clock_receipt, scope=mechanical['scope'], policy_revision=pack.source_material['world_operation_policy_sha256'])
    need(first['seconds'] == world['settled_clock_seconds'] and first['declaration']['id'] == world['clock_declaration_id']
         and last['seconds'] - first['seconds'] == mechanical['duration_seconds'] and source['request_id'] == clock_receipt['request_id'],
         'WORLD_TIME_BINDING', 'One actual operation duration must extend the current settled clock')
    after = deepcopy(world); after['effects'] = deepcopy(mechanical['after_effects'])
    after['baseline_conditions'] = deepcopy(mechanical['after_baseline_conditions']); after['spatial'] = deepcopy(mechanical['after_spatial'])
    if mechanical['contract_version']=='common-world-mechanical/2':after['scene_source']=deepcopy(mechanical['after_scene_source'])
    after['settled_clock_seconds'] = last['seconds']; after['revision'] += 1
    party = deepcopy(mechanical['after_party'])
    receipt = {'contract_version': 'common-world-receipt/2', 'receipt_id': identity('common.world_finish', [mechanical['scope'], mechanical['request_id']]),
        'operation': 'operation', 'scope': deepcopy(mechanical['scope']), 'request_id': source['request_id'],
        'source': {'before_world_fingerprint': fingerprint(world), 'clock_receipt': deepcopy(clock_receipt), 'mechanical': deepcopy(mechanical)},
        'rolls': [], 'result': _result(party, after['effects'], after['baseline_conditions'], last['seconds'], last['declaration']['id'])}
    after['receipts'].append(receipt)
    after['latest_source'] = _latest(receipt, 'world.runtime', mechanical['transaction_id'], fingerprint(mechanical))
    return party, after, receipt


def finish_world_operation(host_state, mechanical, pack, *, clock_proposal):
    world, record = require_world(host_state, pack, mechanical['scope'])
    original = next((row for row in world['receipts'] if row['operation'] == 'operation'
                     and row['source']['mechanical']['request_id'] == mechanical['request_id']), None)
    if original is not None:
        need(exact(original['source']['mechanical'], mechanical), 'WORLD_REQUEST_REUSE', 'Original owner result cannot change')
        return {'state': deepcopy(host_state), 'receipt': deepcopy(original), 'drafts': [], 'replayed': True,
            'continuation_authorized': False, 'stage': 'common_world_original_result'}
    need(type(clock_proposal) is dict and clock_proposal.get('replayed') is False and clock_proposal.get('continuation_authorized') is True,
         'WORLD_TIME_BINDING', 'A fresh actual B clock proposal is required for a new world operation')
    proposed, clock_receipt = clock_proposal['state'], clock_proposal['receipt']
    world_sources.clock_pair(clock_receipt, scope=mechanical['scope'], before=host_state['world_clock'], after=proposed.get('world_clock'), policy_revision=pack.source_material['world_operation_policy_sha256'])
    need(exact(proposed.get('party'), host_state.get('party')) and exact(proposed.get('common_world'), world)
         and exact(proposed.get('combat_runtime'), host_state.get('combat_runtime')), 'WORLD_TIME_BINDING', 'B time proposal cannot replace the mechanical owner')
    need(world['revision'] < 4096, 'WORLD_LEDGER_FULL', 'Bounded world source history reached')
    party, after, receipt = _operation(host_state['party'], world, record, mechanical, clock_receipt, pack)
    need(exact(clock_proposal.get('owner_binding'), clock_receipt['owned_source']), 'WORLD_TIME_BINDING', 'Actual B owner binding must match the original world clock source')
    work = deepcopy(proposed); work['party'] = party; work['common_world'] = after
    material = _material(work, pack, mechanical['scope']); binding = host_world_binding(material)
    draft = {'type': 'world.runtime', 'source': 'engine', 'payload_v': 1, 'causation_id': None, 'call_id': None,
        'payload': {'schema': 'common-world-event/2', 'kind': 'world_operation', 'mechanical_proposal': deepcopy(mechanical),
            'receipt': deepcopy(receipt), 'world_binding': binding, 'clock_binding': deepcopy(clock_proposal['owner_binding'])}}
    return {'state': work, 'receipt': receipt, 'world_party': material, 'world_binding': binding, 'drafts': [draft], 'replayed': False,
        'continuation_authorized': True, 'stage': 'common_world_proposal_not_saved'}

