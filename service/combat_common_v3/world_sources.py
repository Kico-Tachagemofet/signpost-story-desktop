"""Narrow data seam to B's one clock; no B or application imports."""
from copy import deepcopy
from service.combat_rules.validator import fingerprint
from .contracts import need, closed, exact, document, identity, scoped
from .world_time import _catalogue, _unconsumed


def proposal_clock(proposal):
    """Actual room proposals contain both a play owner and its journey draft."""
    need(type(proposal) is dict and type(proposal.get('state')) is dict, 'WORLD_CLOCK_SOURCE', 'Actual B proposal required')
    receipt = proposal.get('receipt')
    if type(receipt) is dict and str(receipt.get('schema', '')).startswith('stormwreck-journey-receipt/'):
        return receipt
    need(type(receipt) is dict and receipt.get('schema') in ('stormwreck-play-receipt/4', 'stormwreck-play-receipt/5', 'stormwreck-play-receipt/6')
         and receipt.get('action_id') in ('room.enter', 'object.unbar'), 'WORLD_CLOCK_SOURCE', 'Supported actual room owner required')
    candidates = [row.get('payload', {}).get('receipt') for row in proposal.get('drafts', []) if row.get('type') == 'engine.journey']
    candidates = [row for row in candidates if type(row) is dict and row.get('receipt_id') == proposal['state'].get('world_clock', {}).get('last_receipt_id')]
    need(len(candidates) == 1, 'WORLD_CLOCK_SOURCE', 'One actual clock draft must accompany this room proposal')
    clock = candidates[0]; source = clock.get('owned_source') or {}
    need(source.get('kind') in ('stormwreck.room_operation/2', 'stormwreck.room_operation/3') and source.get('owner_receipt_id') == receipt['receipt_id']
         and source.get('request_id') == receipt['request_id'] == clock.get('request_id')
         and exact(receipt.get('time_source'), source), 'WORLD_CLOCK_SOURCE', 'Clock draft must belong to this actual room operation')
    return clock


def clock_pair(receipt, *, scope, before=None, after=None, policy_revision=None):
    scoped(scope)
    need(type(receipt) is dict and receipt.get('schema') in ('stormwreck-journey-receipt/1', 'stormwreck-journey-receipt/2',
         'stormwreck-journey-receipt/3', 'stormwreck-journey-receipt/4', 'stormwreck-journey-receipt/5', 'stormwreck-journey-receipt/6'), 'WORLD_CLOCK_SOURCE', 'Actual B journey receipt required')
    if receipt['schema'] == 'stormwreck-journey-receipt/6' and receipt.get('owned_source', {}).get('kind') == 'stormwreck.world_operation/1':
        from .content import WORLD_OPERATION_REVISIONS
        actual_revision = receipt.get('world_operation_policy_sha256')
        need(actual_revision in WORLD_OPERATION_REVISIONS and (policy_revision is None or actual_revision == policy_revision),
             'WORLD_CLOCK_SOURCE', 'The published world-operation policy revision is required')
    need(receipt.get('game_id') == scope['game_id'] and receipt.get('branch_id') == scope['branch_id']
         and receipt.get('commit_scene_id') == scope['scene_id'], 'WORLD_CLOCK_SOURCE', 'Clock result must belong to this actual Host scope')
    first, last = receipt.get('clock_before'), receipt.get('clock_after')
    for value in (first, last):
        closed(value, {'schema', 'seconds', 'declaration', 'last_receipt_id'}, 'WORLD_CLOCK_SOURCE')
        need(value['schema'] == 'world-clock/1' and type(value['seconds']) is int and value['seconds'] >= 0
             and type(value['declaration']) is dict and type(value['declaration'].get('id')) is str,
             'WORLD_CLOCK_SOURCE', 'One declared integer clock required')
    need(exact(first['declaration'], last['declaration']) and type(receipt.get('duration_seconds')) is int
         and 0 <= receipt['duration_seconds'] <= 86400 and last['seconds'] - first['seconds'] == receipt['duration_seconds']
         and last['last_receipt_id'] == receipt.get('receipt_id'), 'WORLD_CLOCK_SOURCE', 'Actual B clock before/after and receipt differ')
    if before is not None: need(exact(first, before), 'WORLD_CLOCK_SOURCE', 'Clock proposal does not extend the actual current clock')
    if after is not None: need(exact(last, after), 'WORLD_CLOCK_SOURCE', 'Clock result differs from the same proposed Host state')
    return first, last


def terminal_source(runtime, pack, transaction, clock_receipt, consumed):
    """Rebuild the fixed transfer seam from the retained mechanical original."""
    document(transaction, 'CommonEventTransaction')
    scope = runtime['scope']; first, last = clock_pair(clock_receipt, scope=scope)
    source = clock_receipt.get('owned_source')
    fields = {'kind', 'op_id', 'request_id', 'owner_request_id', 'owner_receipt_id', 'clock_receipt_id', 'owner_result_fingerprint',
        'scope', 'combat_id', 'content_pin', 'owner_kind', 'runtime_state_fingerprint', 'segments', 'segments_fingerprint', 'seconds'}
    closed(source, fields, 'WORLD_TIME_BINDING')
    tx = transaction; events = runtime['events']; terminal = [e for e in events if e['payload']['type'] == 'combat_ended']
    need(len(terminal) == 1 and terminal[0] in tx['events'] and tx['receipt_after'] is None
         and tx['request_id'] == terminal[0]['request_id'] and tx['committed_revision'] == runtime['revision']
         and tx['expected_revision'] == runtime['revision'] - 1 and tx['after_fingerprint'] == fingerprint(runtime)
         and tx['transaction_id'] == identity('common.tx', [scope, tx['request_id'], runtime['revision']])
         and tx['root_action_id'] == identity('common.control', [scope, tx['request_id']])
         and exact(tx['scope'], scope) and exact(tx['rules'], pack.pin)
         and exact(events[-len(tx['events']):], tx['events'])
         and tx['spatial_fingerprint'] == fingerprint(runtime['spatial'])
         and exact(tx['budget_fingerprints'], {aid: fingerprint(a['projection']) for aid, a in runtime['actors'].items()}),
         'WORLD_TRANSFER_SOURCE', 'Actual final C transaction and retained runtime must agree')
    from .world_time import operation_id
    catalogue = _catalogue(runtime)
    batch = _unconsumed(catalogue, consumed)
    expected = {'kind': 'stormwreck.combat_elapsed/1', 'op_id': operation_id(runtime, clock_receipt['request_id']),
        'request_id': clock_receipt['request_id'], 'owner_request_id': tx['request_id'], 'owner_receipt_id': tx['transaction_id'],
        'clock_receipt_id': clock_receipt['receipt_id'], 'owner_result_fingerprint': fingerprint(tx), 'scope': deepcopy(scope),
        'combat_id': runtime['combat']['combat_id'], 'content_pin': pack.pin['content_fingerprint'], 'owner_kind': 'combat.runtime',
        'runtime_state_fingerprint': fingerprint(runtime), 'segments': batch, 'segments_fingerprint': fingerprint(batch),
        'seconds': sum(row['seconds'] for row in batch)}
    need(exact(source, expected) and source['seconds'] == clock_receipt['duration_seconds'],
         'WORLD_TIME_BINDING', 'Transfer requires this actual terminal command and its fresh B clock result')
    all_consumed = deepcopy(consumed) + [{**deepcopy(row), 'clock_receipt_id': clock_receipt['receipt_id'],
        'clock_receipt_fingerprint': fingerprint(clock_receipt)} for row in batch]
    need(not _unconsumed(catalogue, all_consumed), 'WORLD_TIME_UNSETTLED', 'Every actual combat segment must have one B consumption source')
    all_consumed.sort(key=lambda row: (row['round'], row['segment_id']))
    return source, first, last, catalogue, all_consumed
