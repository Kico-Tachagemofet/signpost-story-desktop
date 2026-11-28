"""Source-sized world rule kernels, also used for deterministic validation."""
from copy import deepcopy
from service.combat_runtime import bridge as old_bridge
from .contracts import need, uint

ABILITY_NAMES = {value: key for key, value in old_bridge.ABILITY_KEYS.items()}


def unstable_actor_ids(party):
    """Zero HP with pending death saves is unresolved survival, not a rest."""
    result = []
    for unit in party.values():
        need(type(unit.get('hp')) is int, 'WORLD_SURVIVAL_SOURCE', 'Actual current HP required')
        death = unit.get('death') or {}
        need(type(death) is dict, 'WORLD_SURVIVAL_SOURCE', 'Actual current death counters required')
        stable = death.get('stable', death.get('s', 0) >= 3)
        need(type(stable) is bool and type(unit.get('dead', False)) is bool, 'WORLD_SURVIVAL_SOURCE', 'Exact survival flags required')
        if unit['hp'] == 0 and not unit.get('dead', False) and not stable: result.append(unit['entity_id'])
    return sorted(result)


def rest(party, kind):
    """Versioned extraction of dnd_bridge._rest; current survival gates added."""
    need(kind in ('short', 'long'), 'WORLD_REST', 'Choose the adopted short or long rest')
    work = deepcopy(party); report = {}
    for name, unit in work.items():
        need(all(type(unit.get(key)) is int for key in ('hp', 'max')) and 0 <= unit['hp'] <= unit['max'],
             'WORLD_REST_SOURCE', 'Actual current bounded HP source is required')
        dead = unit.get('dead', False); down = unit.get('down', False)
        need(type(dead) is bool and type(down) is bool, 'WORLD_REST_SOURCE', 'Exact current survival flags required')
        if dead or down or unit['hp'] == 0:
            report[name] = {'restored': False, 'reason': 'dead' if dead else 'down', 'hp': unit['hp']}
            continue
        unit['hp'] = unit['max'] if kind == 'long' else min(unit['max'], unit['hp'] + unit['max'] // 2)
        if kind == 'long':
            unit['temp_hp'] = 0
            if 'slots_max' in unit:
                need(type(unit['slots_max']) is dict and all(type(key) is str and key.isdigit() and uint(n) for key, n in unit['slots_max'].items()),
                     'WORLD_REST_SOURCE', 'Actual maximum spell slots required')
                unit['slots'] = deepcopy(unit['slots_max'])
            if 'bardic' in unit:
                b = unit['bardic']; need(type(b) is dict and uint(b.get('max')), 'WORLD_REST_SOURCE', 'Actual bardic maximum required')
                b['left'] = b['max']
        pools = unit.get('pools') or {}
        need(type(pools) is dict, 'WORLD_REST_SOURCE', 'Actual current resource pools required')
        for pool in pools.values():
            need(type(pool) is dict and uint(pool.get('max')), 'WORLD_REST_SOURCE', 'Actual bounded resource pool required')
            if kind == 'long' or pool.get('recover') == 'short': pool['left'] = pool['max']
        if unit.get('pact'):
            pact = unit['pact']; need(type(pact) is dict and uint(pact.get('max')), 'WORLD_REST_SOURCE', 'Actual pact capacity required')
            pact['left'] = pact['max']
        report[name] = {'restored': True, 'reason': None, 'hp': unit['hp']}
    return work, report


def resolve_check(unit, source, tape):
    """DC belongs to a fixed installed operation; Ast ability checks use cups."""
    ability, dc = source['ability'], source['dc']
    need(ability in ABILITY_NAMES and type(dc) is int and 0 <= dc <= 100, 'WORLD_CHECK_SOURCE', 'Actual source ability and DC required')
    name = ABILITY_NAMES[ability]
    symbolic = (unit.get('build') or {}).get('attack_mode', 'd20') == 'jiaobei'
    if symbolic:
        spec = {'method': 'jiaobei', 'purpose': 'ability_check'}
    else:
        skill = source.get('skill')
        values = unit.get('skills') if skill is not None else unit.get('abilities')
        key = skill if skill is not None else name
        need(type(values) is dict and type(values.get(key)) is int, 'WORLD_CHECK_MODIFIER_REQUIRED', 'Actual declared check modifier required; no guessed zero')
        spec = {'method': 'd20', 'modifier': values[key]}
        conditions = {old_bridge.CONDITION_KEYS.get(c, c) for c in unit.get('conditions', {})}
        if conditions & {'poisoned', 'frightened', 'frightened_frozen'}: spec['selection'] = 'lower'
    result, ref = tape.roll('ability_check', spec)
    return {'method': spec['method'], 'ability': ability, 'skill': source.get('skill'), 'dc': dc,
        'success': result['success'] if symbolic else result['total'] >= dc,
        'total': None if symbolic else result['total'], 'roll_refs': [ref]}
