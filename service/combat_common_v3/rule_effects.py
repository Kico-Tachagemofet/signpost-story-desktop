"""Selected-source healing, conditions and damage after staged reactions."""
from copy import deepcopy
from service.combat_rules.validator import fingerprint
from .contracts import make, need, document, identity
from .state import emit, roll
from . import survival


def refresh(state, target):
    from .effects import _refresh_conditions
    _refresh_conditions(state, target)


def heal(state, receipt, frame, target_id, amount):
    target = state['actors'][target_id]['body']
    need(type(amount) is int and amount >= 0 and not target['death']['dead'], 'HEALING_DEAD', 'Recorded ordinary healing cannot resurrect')
    before = target['hp']; target['hp'] = min(target['max_hp'], before + amount)
    values = frame.get('resolution', frame)
    ref = values['roll_ids']['family.restore_hp.' + target_id]
    emit(state, receipt['action_id'], frame['intent']['request_id'], {'type': 'healing_committed', 'source_actor_id': frame['intent']['actor_id'],
         'target_id': target_id, 'hp_before': before, 'hp_after': target['hp'], 'healing': amount, 'roll_ref': ref}, receipt=receipt, phase='effect_apply')
    if before == 0 and target['hp'] > 0:
        target['death'].update(successes=0, failures=0, stable=False)
        if 'prone' in target['conditions']:
            add(state, receipt, frame, target_id, 'survival.prone', condition='prone', parameters={},
                expiry={'kind': 'permanent', 'actor_id': None, 'boundary': None, 'remaining_count': 0})
    refresh(state, target_id)


def add(state, receipt, frame, target_id, recipe_key, *, condition=None, parameters=None, expiry=None, dependent_on=None, concentration_owner_id=None):
    parameters = deepcopy(parameters or {})
    expiry = deepcopy(expiry or {'kind': 'clock', 'actor_id': None, 'boundary': None, 'remaining_count': 10})
    eid = identity('common.rule_effect', [frame['action_id'], target_id, recipe_key])
    if eid in state['effects']:
        need(state['effects'][eid]['source_ref'] == frame['intent']['definition_id'], 'COMMON_EFFECT', 'One original source per resumed effect')
        return eid
    root = receipt['action_id'] if receipt is not None else frame['root_action_id']
    event = emit(state, root, frame['intent']['request_id'], {'type': 'rule_effect_created', 'effect_id': eid,
        'source_actor_id': frame['intent']['actor_id'], 'target_id': target_id, 'recipe_key': recipe_key}, receipt=receipt, phase='effect_apply')
    source = frame['facts'].get('spell') or {'operation': frame['operation'], 'definition_id': frame['intent']['definition_id']}
    state['effects'][eid] = make('CommonRuleEffect', effect_id=eid, source_actor_id=frame['intent']['actor_id'], target_id=target_id,
        condition=condition, source_ref=frame['intent']['definition_id'], source_fingerprint=fingerprint(source), applied_event_id=event['event_id'],
        removed_event_id=None, status='active', remaining_turns=expiry['remaining_count'], expires_elapsed_ms=state['clock']['elapsed_ms'] + 60000,
        recipe_key=recipe_key, parameters=parameters, concentration_owner_id=concentration_owner_id, dependent_on=dependent_on, expiry=expiry)
    refresh(state, target_id)
    return eid


def end(state, receipt, frame, effect_id, reason, roll_ref=None):
    effect = state['effects'][effect_id]
    if effect['status'] == 'ended': return
    event = emit(state, frame['root_action_id'], frame['intent']['request_id'], {'type': 'rule_effect_ended', 'effect_id': effect_id,
        'target_id': effect['target_id'], 'reason': reason, 'roll_ref': roll_ref}, receipt=receipt, phase='effect_end')
    effect.update(status='ended', removed_event_id=event['event_id'])
    for child in list(state['effects'].values()):
        if child.get('dependent_on') == effect_id and child['status'] == 'active': end(state, receipt, frame, child['effect_id'], 'source_ended')
    owner = effect.get('concentration_owner_id')
    if owner is not None and state['actors'][owner]['body']['concentration_effect_id'] == effect_id:
        state['actors'][owner]['body']['concentration_effect_id'] = None
    refresh(state, effect['target_id'])


def turn_end(state, receipt, frame, actor_id, provider, *, pack=None):
    for effect in list(state['effects'].values()):
        if effect['kind'] != 'CommonRuleEffect' or effect['status'] != 'active': continue
        if any(e['request_id'] == frame['intent']['request_id'] and e['payload']['type'] == 'rule_effect_advanced'
               and e['payload']['effect_id'] == effect['effect_id'] for e in state['events']): continue
        expiry = effect['expiry']
        if expiry['kind'] != 'turn_boundary' or expiry['actor_id'] != actor_id or expiry['boundary'] != 'end': continue
        if effect['recipe_key'] in ('hideous_laughter', 'hold_person'):
            from .source_saves import resolve
            success, event_id = resolve(state, receipt, frame, actor_id, 'wis', effect['parameters']['save_dc'], provider,
                key='saveends.' + effect['effect_id'], effect_id=effect['effect_id'], pack=pack)
            if success:
                ref = next(e['payload']['roll_ref'] for e in state['events'] if e['event_id'] == event_id)
                end(state, receipt, frame, effect['effect_id'], 'source_save_ends', ref)
                continue
        before = expiry['remaining_count']; expiry['remaining_count'] -= 1; effect['remaining_turns'] = expiry['remaining_count']
        emit(state, receipt['action_id'], frame['intent']['request_id'], {'type': 'rule_effect_advanced', 'effect_id': effect['effect_id'],
            'target_id': actor_id, 'before_remaining': before, 'after_remaining': expiry['remaining_count'], 'boundary': 'turn_end'}, receipt=receipt, phase='turn_end_effect')
        if expiry['remaining_count'] == 0: end(state, receipt, frame, effect['effect_id'], 'source_turn_expiry')


def commit_packet(state, receipt, frame, packet, provider, *, pack=None):
    """One HP/type/replacement/concentration path after actual staged reactions."""
    from .effects import _ghoul_rider, incapacitated
    document(packet, 'CommonDamagePacket')
    target_id = packet['target_id']; target = state['actors'][target_id]['body']; amount = packet['amount']
    previous = next((r for r in state['damage_resolutions'] if r['damage_id'] == packet['damage_id']), None)
    if previous is not None:
        need(previous['action_id'] == frame['action_id'] and previous['packet'] == packet, 'DUPLICATE_DAMAGE', 'A resumed source save must retain its original HP packet')
        amount = previous['amount']
        return _after_packet(state, receipt, frame, packet, amount, provider, pack)
    if packet['damage_type'] in target['immunities']: amount = 0
    else:
        if packet['damage_type'] in target['resistances']: amount //= 2
        if packet['damage_type'] in target['vulnerabilities']: amount *= 2
    if state.get('_world_owner'):
        from .world_survival import cancel_on_damage
        cancel_on_damage(state,target_id,amount)
    hp_before, temp_before = target['hp'], target['temp_hp']
    absorbed = min(temp_before, amount); hp_damage = amount - absorbed
    target['temp_hp'] -= absorbed; target['hp'] = max(0, hp_before - hp_damage)
    source = state['actors'][target_id]['source']; replacement = None
    if any(t['key'] == 'undead_fortitude' for t in target['traits']) and target['hp'] == 0 and hp_before > 0 and amount > 0 and packet['damage_type'] != 'radiant' and not packet['critical']:
        saved, ref = roll(state, receipt, frame, 'undead_fortitude.' + packet['damage_id'], {'method': 'd20', 'modifier': target['save_modifiers']['con']}, provider, phase='zero_hp_replacement')
        replacement = {'trait': 'undead_fortitude', 'template_fingerprint': source['profile']['template_fingerprint'], 'dc': 5 + amount,
                       'modifier': target['save_modifiers']['con'], 'roll_ref': ref, 'applied': saved['total'] >= 5 + amount}
        if replacement['applied']: target['hp'] = 1
    survival.damage_at_zero(state, receipt, frame, target_id, hp_before=hp_before, hp_damage=hp_damage, critical=packet['critical'],pack=pack)
    damage_ref = packet['source_roll_refs'][0]
    event = emit(state, receipt['action_id'], frame['intent']['request_id'], {'type': 'damage_committed', 'damage_id': packet['damage_id'],
        'source_actor_id': packet['source_actor_id'], 'target_id': target_id, 'amount': amount, 'damage_type': packet['damage_type'],
        'hp_before': hp_before, 'hp_after': target['hp'], 'temp_before': temp_before, 'temp_after': target['temp_hp'], 'damage_roll_ref': damage_ref}, receipt=receipt, phase='hp_commit')
    state['damage_resolutions'].append(make('CommonDamageResolution', damage_id=packet['damage_id'], root_action_id=receipt['action_id'],
        action_id=frame['action_id'], request_id=frame['intent']['request_id'], source_actor_id=packet['source_actor_id'], target_id=target_id,
        attack_roll_ref=packet['attack_roll_ref'], damage_roll_ref=damage_ref, weapon=frame['facts'].get('weapon'), critical=packet['critical'],
        raw_amount=packet['raw_amount'], damage_type=packet['damage_type'], hp_before=hp_before, hp_after=target['hp'], temp_before=temp_before,
        temp_after=target['temp_hp'], amount=amount, damage_scale=packet['damage_scale'], zero_hp_replacement=replacement, event_id=event['event_id'], packet=packet))
    refresh(state, target_id)
    return _after_packet(state, receipt, frame, packet, amount, provider, pack)


def _after_packet(state, receipt, frame, packet, amount, provider, pack):
    from .effects import _ghoul_rider, incapacitated
    target_id = packet['target_id']; target = state['actors'][target_id]['body']
    weapon = frame['facts'].get('weapon')
    if weapon is not None and weapon['on_hit'] == 'ghoul_paralysis' and target['hp'] > 0: _ghoul_rider(state, receipt, frame, target_id, provider, pack=pack)
    from .harpy import source_incapacitated,retry,charm
    source_incapacitated(state,receipt,frame,pack)
    enthralled=charm(state,target_id)
    if amount>0 and enthralled is not None and packet['source_actor_id']!=enthralled['parameters']['harpy_actor_id']:
        retry(state,receipt,frame,target_id,provider,pack,reason='damage.'+packet['damage_id'])
    concentration = target['concentration_effect_id']
    if concentration is not None and amount > 0:
        if incapacitated(state['actors'][target_id]): end(state, receipt, frame, concentration, 'concentration_broken')
        else:
            saved, ref = roll(state, receipt, frame, 'concentration.' + packet['damage_id'], {'method': 'd20', 'modifier': target['save_modifiers'].get('con', target['abilities']['con'])}, provider, phase='concentration_save')
            from .selected_saves import total
            if total(state, receipt, frame, target_id, ref, 'con', max(10, amount // 2), pack) < max(10, amount // 2): end(state, receipt, frame, concentration, 'concentration_broken', ref)
    if amount > 0:
        from .source_saves import resolve
        for effect in list(state['effects'].values()):
            if effect['status'] != 'active' or effect.get('recipe_key') != 'hideous_laughter' or effect['target_id'] != target_id: continue
            success, event_id = resolve(state, receipt, frame, target_id, 'wis', effect['parameters']['save_dc'], provider,
                key='damage_save.' + effect['effect_id'] + '.' + packet['damage_id'], effect_id=effect['effect_id'], selection='higher', pack=pack)
            if success:
                ref = next(e['payload']['roll_ref'] for e in state['events'] if e['event_id'] == event_id)
                end(state, receipt, frame, effect['effect_id'], 'source_damage_save_ends', ref)
    return amount
