"""Pure source producers for ordinary play; no fabricated combat or dice."""
from copy import deepcopy
from service.combat_rules.validator import fingerprint
from . import RUNTIME_VERSION
from .contracts import need, scoped
from .installation import verified
from . import actors


def _seal(value):
    return {**value, 'evidence_fingerprint': fingerprint(value)}


def _party(host_state, pack, scope):
    verified(pack); scoped(scope)
    if host_state.get('combat_runtime') is not None or host_state.get('common_world') is not None:
        from .world_authority import require_world
        require_world(host_state, pack, scope)
    party = host_state.get('party')
    need(type(party) is dict, 'PARTY_PROFILE', 'Actual current party source required')
    return party


def _capability(party, pack, scope, entity_id):
    matches = [(name, unit) for name, unit in party.items() if type(unit) is dict and unit.get('entity_id') == entity_id]
    need(len(matches) == 1, 'PARTY_PROFILE', 'One actual stable selected actor required')
    name, unit = matches[0]
    profile, body, selected = actors.pc_inputs(name, deepcopy(unit), pack)
    melee = [{key: deepcopy(item[key]) for key in ('instance_id', 'source_id', 'source_pointer', 'source_value_fingerprint')}
             for item in body['equipment'] if item['equipped'] and not item['ranged'] and item['kind'] == 'weapon']
    return _seal({'contract_version': 'common-party-capability/1', 'scope': deepcopy(scope), 'entity_id': entity_id,
        'party_fingerprint': fingerprint(party), 'content_pin': pack.pin['content_fingerprint'],
        'can_act': body['hp'] > 0 and not body['death']['dead'] and not set(body['conditions']) & {'incapacitated', 'paralyzed', 'stunned', 'unconscious'},
        'equipped_melee': melee})


def party_capability(host_state, pack, scope, entity_id):
    return _capability(_party(host_state, pack, scope), pack, scope, entity_id)


def _traversal(party, pack, scope, entity_id):
    from service.combat_runtime.actors import pc_parameters
    from .world_positions import climb_allowed
    matches = [(name, unit) for name, unit in party.items() if type(unit) is dict and unit.get('entity_id') == entity_id]
    need(len(matches) == 1, 'PARTY_PROFILE', 'One actual stable selected actor required')
    name, unit = matches[0]; profile, body, selected = actors.pc_inputs(name, deepcopy(unit), pack)
    params = pc_parameters(profile, pack)
    can_walk = body['hp'] > 0 and not body['death']['dead'] and params['movement_speed_u'] > 0 and not set(body['conditions']) & {
        'incapacitated', 'paralyzed', 'stunned', 'unconscious', 'restrained', 'grappled', 'petrified', 'prone', 'frightened'}
    return _seal({'contract_version': 'common-party-traversal/1', 'scope': deepcopy(scope), 'entity_id': entity_id,
        'party_fingerprint': fingerprint(party), 'content_pin': pack.pin['content_fingerprint'],
        'movement': {'walk': bool(can_walk), 'swim': False, 'climb': bool(climb_allowed(profile, body, selected, params, pack))}})


def party_traversal(host_state, pack, scope, entity_id):
    return _traversal(_party(host_state, pack, scope), pack, scope, entity_id)


def world_material(host_state, pack, scope):
    """One source validation for the complete fresh party in one Host operation."""
    from .world_authority import _material
    need(host_state.get('common_world') is not None, 'WORLD_RUNTIME_TRANSFER_REQUIRED', 'Actual world transfer required')
    party = _party(host_state, pack, scope)
    ids = [unit['entity_id'] for unit in party.values()]
    return {'world_party': _material(host_state, pack, scope),
        'capabilities': [_capability(party, pack, scope, aid) for aid in ids],
        'traversals': [_traversal(party, pack, scope, aid) for aid in ids]}


def final_battle(runtime, pack):
    from .integrity import validate_state
    from .bridge import battle_outcome
    validate_state(runtime, pack)
    terminal = [e for e in runtime['events'] if e['payload']['type'] == 'combat_ended']
    need(len(terminal) <= 1, 'COMMON_BATTLE_FINAL', 'At most one actual terminal event allowed')
    ended = terminal[0] if terminal else None
    fully_resolved = runtime['combat']['phase'] == 'ended' and ended is not None and runtime['combat']['pending_root_action_id'] is None \
        and not runtime['pending_turn_hooks'] and not any(w['status'] == 'open' for w in runtime['windows'].values())
    enemies = []
    for participant in runtime['combat']['participants']:
        if participant['faction_id'] != 'foes': continue
        aid = participant['entity_id']; actor = runtime['actors'][aid]; source = actor['source']['profile']
        enemies.append({'actor_id': aid, 'template_key': source['template_key'], 'template_fingerprint': source['template_fingerprint'],
                        'hp': actor['body']['hp'], 'dead': actor['body']['death']['dead']})
    return _seal({'contract_version': 'common-battle-final/1', 'scope': deepcopy(runtime['scope']), 'runtime_version': RUNTIME_VERSION,
        'combat_id': runtime['combat']['combat_id'], 'content_pin': pack.pin['content_fingerprint'], 'phase': runtime['combat']['phase'],
        'terminal_event_id': ended['event_id'] if ended else None, 'terminal_reason': ended['payload']['reason'] if ended else None,
        'outcome': battle_outcome(runtime), 'fully_resolved': bool(fully_resolved), 'enemies': sorted(enemies, key=lambda row: row['actor_id'])})
