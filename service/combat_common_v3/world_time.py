"""C-owned elapsed facts. B alone owns the live world clock and its ledger."""
from copy import deepcopy
from service.combat_rules.validator import fingerprint
from .contracts import need, closed, exact, identity

SEGMENT_FIELDS = {'segment_id', 'combat_id', 'round', 'kind', 'seconds', 'runtime_source_event_ids', 'runtime_sources_fingerprint'}


def operation_id(runtime, request_id):
    return identity('common.combat_time', [runtime['scope'], runtime['combat']['combat_id'], request_id])


def _segment(state, round_number, kind, events):
    combat_id = state['combat']['combat_id']
    return {'segment_id': identity('common.elapsed', [combat_id, round_number]), 'combat_id': combat_id, 'round': round_number,
        'kind': kind, 'seconds': 6, 'runtime_source_event_ids': [event['event_id'] for event in events],
        'runtime_sources_fingerprint': fingerprint(events)}


def elapsed_segments(runtime, pack):
    """Complete historical catalogue, not a command to charge all its entries."""
    from .integrity import validate_state
    validate_state(runtime, pack)
    return _catalogue(runtime)


def _catalogue(runtime):
    """Only callers that already validated this actual state use this helper."""
    events = {event['event_id']: event for event in runtime['events']}
    result = [_segment(runtime, row['round'], 'complete_round', [events[row['event_id']]]) for row in runtime['clock']['slices']]
    round_number = runtime['combat']['round']
    if runtime['combat']['phase'] == 'ended' and not any(row['round'] == round_number for row in result):
        terminal = [event for event in runtime['events'] if event['payload']['type'] == 'combat_ended']
        need(len(terminal) == 1, 'WORLD_TIME_SOURCE', 'One real terminal event required')
        activity = []
        for event in runtime['events'][runtime['round_first_seq'] - 1:terminal[0]['seq'] - 1]:
            payload = event['payload']
            if payload['type'] == 'turn_ended': activity.append(event)
            elif payload['type'] == 'action_completed':
                action = runtime['action_inputs'].get(payload['action_id'])
                if action is not None and action['operation'] != 'start_hooks': activity.append(event)
        if activity: result.append(_segment(runtime, round_number, 'terminal_partial', [*activity, terminal[0]]))
    need(len({row['segment_id'] for row in result}) == len(result), 'WORLD_TIME_SOURCE', 'One elapsed identity per actual combat/round')
    return deepcopy(result)


def unconsumed_segments(runtime, pack, consumed_segments):
    """A supplies B's actually verified durable segment material, never HTTP IDs."""
    return _unconsumed(elapsed_segments(runtime, pack), consumed_segments)


def _unconsumed(catalogue, consumed_segments):
    by_id = {row['segment_id']: row for row in catalogue}
    need(type(consumed_segments) is list, 'WORLD_TIME_SOURCE', 'Actual B consumption material required')
    used = set()
    for row in consumed_segments:
        closed(row, SEGMENT_FIELDS | {'clock_receipt_id', 'clock_receipt_fingerprint'}, 'WORLD_TIME_SOURCE')
        source = {key: row[key] for key in SEGMENT_FIELDS}
        need(row['segment_id'] in by_id and exact(source, by_id[row['segment_id']]) and row['segment_id'] not in used
             and type(row['clock_receipt_id']) is str and row['clock_receipt_id'] and type(row['clock_receipt_fingerprint']) is str
             and row['clock_receipt_fingerprint'].startswith('sha256:'), 'WORLD_TIME_SOURCE', 'Consumed segment must retain the exact C event source and real B receipt reference')
        used.add(row['segment_id'])
    return [row for row in catalogue if row['segment_id'] not in used]


def combat_time_source(before, proposal, pack, *, binding, consumed_segments):
    """Closed server-only source for B owned_time; no call to B or Host."""
    from .integrity import validate_proposal
    validate_proposal(before, proposal, pack)
    runtime = proposal['state']
    closed(binding, {'op_id', 'request_id', 'owner_request_id', 'owner_receipt_id', 'clock_receipt_id', 'owner_result_fingerprint'}, 'WORLD_TIME_BINDING')
    need(all(type(value) is str and value for value in binding.values()), 'WORLD_TIME_BINDING', 'Exact actual owner/clock receipt identities required')
    need(binding['op_id'] == operation_id(runtime, binding['request_id']), 'WORLD_TIME_BINDING', 'Fixed logical combat/time operation identity required')
    need(binding['owner_request_id'] == proposal['transaction']['request_id'], 'WORLD_TIME_BINDING', 'Time source must bind the actual internal C proposal request separately from its Host envelope')
    need(binding['owner_receipt_id'] == proposal['transaction']['transaction_id'] and binding['owner_result_fingerprint'] == fingerprint(proposal['transaction']),
         'WORLD_TIME_BINDING', 'Owner identity and result must come from the actual verified C transaction')
    own = [event for event in proposal['events'] if event['request_id'] == binding['owner_request_id']]
    ids = {event['event_id'] for event in own}
    need(any(event['payload']['type'] == 'combat_ended' for event in own) or any(row['event_id'] in ids for row in runtime['clock']['slices']),
         'WORLD_TIME_BINDING', 'Time owner is an actual C completed-round or terminal command')
    rows = _unconsumed(_catalogue(runtime), consumed_segments)
    return {'kind': 'stormwreck.combat_elapsed/1', **deepcopy(binding), 'scope': deepcopy(runtime['scope']),
        'combat_id': runtime['combat']['combat_id'], 'content_pin': pack.pin['content_fingerprint'], 'owner_kind': 'combat.runtime',
        'runtime_state_fingerprint': fingerprint(runtime), 'segments': rows, 'segments_fingerprint': fingerprint(rows),
        'seconds': sum(row['seconds'] for row in rows)}
