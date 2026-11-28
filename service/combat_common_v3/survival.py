"""Adopted 5e survival rules: turn-start death saves and damage at zero HP."""
from .state import emit, roll

SOURCE_OPERATION = 'death_save'
SOURCE_DEFINITION = 'survival.death_save'


def source():
    """Stable synthetic source identity for turn-start survival facts."""
    return {'operation': SOURCE_OPERATION, 'definition_id': SOURCE_DEFINITION}


def turn_frame(root, request_id, actor_id):
    """The one frame shared by the turn-start roll, event and prone effect."""
    return {'root_action_id': root, 'action_id': root, 'operation': SOURCE_OPERATION,
            'intent': {'request_id': request_id, 'actor_id': actor_id, 'definition_id': SOURCE_DEFINITION},
            'facts': {}}


def unstable(body):
    """Zero HP PC with death saves still pending (not stable, not dead)."""
    return body['hp'] == 0 and not body['death']['stable'] and not body['death']['dead']


def needs_death_save(actor):
    return actor['source']['kind'] == 'pc' and unstable(actor['body'])


def _refresh(state, target_id):
    from .effects import _refresh_conditions
    _refresh_conditions(state, target_id)


def death_save_effect(death, face, bonus=0):
    """Pure shared rule: counters and HP after one actual d20 death-save face."""
    success, crit, fumble = face != 1 and face + bonus >= 10, face == 20, face == 1
    expected = dict(death)
    hp_after = 0
    if crit:
        expected.update(successes=0, failures=0, stable=False, dead=False)
        hp_after = 1
    else:
        if success:
            expected['successes'] = min(3, expected['successes'] + 1)
        else:
            expected['failures'] = min(3, expected['failures'] + (2 if fumble else 1))
        if expected['successes'] >= 3:
            expected['stable'] = True
        if expected['failures'] >= 3:
            expected['dead'] = True
    return expected, hp_after


def death_save(state, receipt, frame, actor_id, provider, *, pack=None):
    """One turn-start d20+0 death save for an actually unstable PC."""
    actor = state['actors'][actor_id]
    if not needs_death_save(actor):
        return None
    body = actor['body']
    token = actor['projection']['budget']['turn_token']
    if any(e['payload']['type'] == 'death_save_resolved' and e['payload']['turn_token'] == token for e in state['events']): return
    result, roll_ref = roll(state, receipt, frame, 'death_save.' + token,
        {'method': 'd20', 'modifier': 0}, provider, phase='death_save')
    face = result['faces'][result['kept_index']]
    from .selected_saves import total
    adjusted = total(state, receipt, frame, actor_id, roll_ref, 'death', 10, pack) if pack is not None else result['total']
    success, crit, fumble = face != 1 and adjusted >= 10, face == 20, face == 1
    hp_before = body['hp']
    # A natural 20 is a survival event, not an ordinary restore-HP source:
    # it must not fabricate healing_committed.
    death, hp_after = death_save_effect(body['death'], face, adjusted - result['total'])
    body['hp'] = hp_after
    body['death'] = death
    emit(state, receipt['action_id'] if receipt is not None else frame['root_action_id'], frame['intent']['request_id'],
        {'type': 'death_save_resolved', 'actor_id': actor_id, 'turn_token': token, 'face': face, 'success': success,
         'crit': crit, 'fumble': fumble, 'successes': death['successes'], 'failures': death['failures'],
         'stable': death['stable'], 'dead': death['dead'], 'roll_ref': roll_ref,
         'hp_before': hp_before, 'hp_after': body['hp']}, receipt=receipt, phase='death_save')
    if crit and 'prone' in body['conditions']:
        # Regaining 1 HP does not end the prone condition: keep it through the
        # same source-effect shape ordinary zero-HP healing uses.
        from .rule_effects import add
        add(state, receipt, frame, actor_id, 'survival.prone', condition='prone', parameters={},
            expiry={'kind': 'permanent', 'actor_id': None, 'boundary': None, 'remaining_count': 0})
    else:
        _refresh(state, actor_id)


def zero_hp_effect(body, source_kind, *, hp_before, hp_damage, critical, reset_stable=False):
    """Pure shared rule: mutate death counters for damage taken at zero HP.

    `hp_damage` is damage that reached HP after temporary HP was absorbed.
    Callers guarantee body['hp'] == 0, hp_damage > 0 and not already dead.
    """
    death = body['death']
    if source_kind == 'creature':
        death['dead'] = True
        return 'creature'
    if hp_damage - hp_before >= body['max_hp']:
        death['dead'] = True
        return 'massive'
    if hp_before == 0:
        if reset_stable and death['stable']:death.update(successes=0,failures=0,stable=False)
        death['failures'] = min(3, death['failures'] + (2 if critical else 1))
        death['stable'] = False
        if death['failures'] >= 3:
            death['dead'] = True
        return 'zero_hp'
    death.update(successes=0, failures=0, stable=False)
    return 'first_down'


def damage_at_zero(state, receipt, frame, target_id, *, hp_before, hp_damage, critical, pack=None):
    """Apply zero-HP damage rules to one already-updated target body."""
    actor = state['actors'][target_id]; body = actor['body']
    if body['hp'] != 0 or hp_damage <= 0 or body['death']['dead']:
        return None
    trigger = zero_hp_effect(body, actor['source']['kind'], hp_before=hp_before,
        hp_damage=hp_damage, critical=critical,reset_stable=pack is not None and pack.source_material.get('world_spells_passives',{}).get('features',{}).get('world_survival') is True)
    _refresh(state, target_id)
    return trigger
