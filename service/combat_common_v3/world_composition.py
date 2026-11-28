"""One synchronous C composition. Only trusted pure B callbacks cross here."""
from copy import deepcopy
from .contracts import closed, need, exact
from .installation import verified
from .validation_scope import entry


@entry
def compose_combat_world(host_state, pack, *, operation, clock_callback):
    """Return unsaved C/B material; no Host commit, model wait or cache handle.

    clock_callback(actual_C_proposal, make_time_source) returns exactly
    {clock_proposal, consumed_segments}. make_time_source(binding, consumed)
    performs C's original actual transaction/source checks.
    """
    from . import bridge
    need(callable(clock_callback), 'WORLD_COMPOSE_CALLBACK', 'A trusted synchronous pure clock proposer is required')
    record = bridge.require_record(host_state, pack=pack); before = record['state']
    need(type(operation) is dict and operation.get('kind') in ('end_combat', 'proposal'), 'WORLD_COMPOSE_OPERATION', 'Closed actual C operation required')
    if operation['kind'] == 'end_combat':
        closed(operation, {'kind', 'request_id', 'reason'}, 'WORLD_COMPOSE_OPERATION')
        proposal = bridge.end_combat(before, pack, operation['reason'], operation['request_id'])
    else:
        closed(operation, {'kind', 'proposal'}, 'WORLD_COMPOSE_OPERATION')
        proposal = operation['proposal']; verified(pack, physical=True)
        bridge.validate_proposal(before, proposal, pack)
    sources = []
    def make_time_source(binding, consumed):
        need(not sources, 'WORLD_COMPOSE_CALLBACK', 'One actual clock owner per C composition')
        source = bridge.combat_time_source(before, proposal, pack, binding=binding, consumed_segments=consumed)
        sources.append((deepcopy(source), deepcopy(consumed)))
        return source
    result = clock_callback(deepcopy(proposal), make_time_source)
    closed(result, {'clock_proposal', 'consumed_segments'}, 'WORLD_COMPOSE_CALLBACK')
    need(len(sources) == 1 and exact(sources[0][1], result['consumed_segments']), 'WORLD_COMPOSE_CALLBACK', 'The clock callback must consume C actual source exactly once')
    clock = result['clock_proposal']
    need(type(clock) is dict and clock.get('replayed') is False and clock.get('continuation_authorized') is True
         and exact(clock.get('receipt', {}).get('owned_source'), sources[0][0]), 'WORLD_COMPOSE_CALLBACK', 'One fresh actual B result bound to C original source is required')
    final = deepcopy(record); final['state'] = deepcopy(proposal['state'])
    terminal = any(e['payload']['type'] == 'combat_ended' for e in proposal['events'])
    if terminal:
        transfer = bridge.propose_world_transfer(host_state, before, proposal, pack, record=final,
            clock_proposal=clock, consumed_segments=result['consumed_segments'])
        work = transfer['state']; drafts = deepcopy(clock['drafts']) + transfer['drafts']
        payload = {'clock_binding': deepcopy(clock['owner_binding']), 'world_binding': transfer['world_binding']}
        material = bridge.world_material(work, pack, before['scope'])
    else:
        need(exact(clock['state'].get('combat_runtime'), record) and exact(clock['state'].get('party'), host_state.get('party')),
             'WORLD_TIME_BINDING', 'B clock proposal cannot replace current mechanical state')
        work = deepcopy(clock['state']); work['combat_runtime'] = final
        drafts = deepcopy(clock['drafts']); payload = {'clock_binding': deepcopy(clock['owner_binding'])}; material = None
    return {'proposal': proposal, 'state': work, 'drafts': drafts, 'payload': payload,
        'world_material': material, 'clock_receipt': deepcopy(clock['receipt']), 'stage': 'common_composed_proposal_not_saved'}
