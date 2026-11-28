"""The five selected source spells; shared costs/stages/effects remain central."""
from copy import deepcopy
from .contracts import need, make, identity
from .state import roll, emit
from . import areas, rule_effects, source_saves, space


def concentration(state, receipt, frame):
    aid = frame['intent']['actor_id']; old = state['actors'][aid]['body']['concentration_effect_id']
    own = identity('common.rule_effect', [frame['action_id'], aid, frame['operation'] + '.concentration'])
    if own in state['effects']: return own
    if old is not None: rule_effects.end(state, receipt, frame, old, 'concentration_replaced')
    eid = rule_effects.add(state, receipt, frame, aid, frame['operation'] + '.concentration',
        parameters={'spell_operation': frame['operation']}, concentration_owner_id=aid)
    state['actors'][aid]['body']['concentration_effect_id'] = eid
    return eid


def execute(state, receipt, frame, pack, provider):
    op, aid, r = frame['operation'], frame['intent']['actor_id'], frame['resolution']
    if op == 'stand':
        for effect in list(state['effects'].values()):
            if effect['status'] == 'active' and effect['target_id'] == aid and effect.get('recipe_key') == 'survival.prone':
                rule_effects.end(state, receipt, frame, effect['effect_id'], 'stood_up')
        frame['step'] = 'finalize'; return
    if op == 'investigate_illusion':
        from .illusions import roll_investigation
        roll_investigation(state, receipt, frame, provider, pack=pack)
        frame['step'] = 'check_reactions'; return
    if op == 'minor_illusion':
        from .illusions import create
        create(state, receipt, frame, pack)
        frame['step'] = 'finalize'; return
    targets = frame['intent']['target']['entity_ids']
    if op == 'vicious_mockery':
        target = targets[0]; dc = frame['facts']['spell']['casting']['save_dc']
        success, _ = source_saves.resolve(state, receipt, frame, target, 'wis', dc, provider, key='save.' + target, pack=pack)
        r['save_success'] = success
        if success: frame['step'] = 'finalize'; return
        level = sum(c['level'] for c in state['actors'][aid]['source']['profile']['classes'])
        count = 4 if level >= 17 else 3 if level >= 10 else 2 if level >= 5 else 1
        value, ref = roll(state, receipt, frame, 'damage', {'method': 'dice', 'notations': [str(count) + 'd4']}, provider, phase='damage_roll')
        r['packets'] = [make('CommonDamagePacket', damage_id=identity('common.damage', [frame['action_id'], target]), source_actor_id=aid,
            target_id=target, amount=value['total'], raw_amount=value['total'], damage_type='psychic', critical=False, source_roll_refs=[ref],
            attack_roll_ref=None, damage_scale={'numerator': 1, 'denominator': 1}, packet_binding={'type': 'action_packet', 'ordinal': 0}, reductions=[])]
        frame['step'] = 'damage_reactions'; return
    if op == 'faerie_fire':
        areas.require_proof(state, frame['facts']['area'], pack)
        targets = frame['facts']['area']['covered_entity_ids']
    root = concentration(state, receipt, frame)
    need(op in ('faerie_fire', 'hideous_laughter', 'hold_person'), 'MISSING_RESOLVER', 'Only the selected condition spells are admitted')
    condition = {'faerie_fire': 'faerie_fire', 'hideous_laughter': 'incapacitated', 'hold_person': 'paralyzed'}[op]
    for target in targets:
        body = state['actors'][target]['body']
        if body['death']['dead']: continue
        success, saved = source_saves.resolve(state, receipt, frame, target, 'dex' if op == 'faerie_fire' else 'wis',
            frame['facts']['spell']['casting']['save_dc'], provider, key='save.' + target, pack=pack)
        if success or condition in body['condition_immunities']: continue
        expiry = None if op == 'faerie_fire' else {'kind': 'turn_boundary', 'actor_id': target, 'boundary': 'end', 'remaining_count': 10}
        rule_effects.add(state, receipt, frame, target, op, condition=condition,
            parameters={'save_dc': frame['facts']['spell']['casting']['save_dc'], 'initial_save_event_id': saved}, expiry=expiry, dependent_on=root)
        if op == 'hideous_laughter' and 'prone' not in body['conditions']:
            rule_effects.add(state, receipt, frame, target, 'survival.prone', condition='prone', parameters={},
                expiry={'kind': 'permanent', 'actor_id': None, 'boundary': None, 'remaining_count': 0})
        own_concentration = body['concentration_effect_id']
        if own_concentration is not None and condition in ('incapacitated', 'paralyzed'):
            rule_effects.end(state, receipt, frame, own_concentration, 'concentration_broken')
    frame['step'] = 'finalize'
