"""Actual source saving throws, including source paralysis automatic failures."""
from .contracts import need, exact
from .state import emit, roll


def resolve(state, receipt, frame, target_id, ability, dc, provider, *, key, effect_id=None, selection='single'):
    body = state['actors'][target_id]['body']
    automatic = ability in ('str', 'dex') and 'paralyzed' in body['conditions']
    ref = None
    if automatic: success = False
    else:
        spec = {'method': 'd20', 'modifier': body['save_modifiers'].get(ability, body['abilities'][ability])}
        if selection != 'single': spec['selection'] = selection
        outcome, ref = roll(state, receipt, frame, key, spec, provider, phase='source_save')
        success = outcome['total'] >= dc
    did = state['effects'][effect_id]['source_ref'] if effect_id is not None else frame['intent']['definition_id']
    event = emit(state, receipt['action_id'], frame['intent']['request_id'], {'type': 'source_save_resolved',
        'actor_id': frame['intent']['actor_id'], 'target_id': target_id, 'source_definition_id': did,
        'ability': ability, 'dc': dc, 'success': success, 'roll_ref': ref, 'automatic': automatic,
        'effect_id': effect_id, 'save_key': key, 'selection': selection}, receipt=receipt, phase='source_save')
    return success, event['event_id']


def initial_event(state, inp, target_id):
    rows = [e for e in state['events'] if e['payload']['type'] == 'source_save_resolved' and e['request_id'] == inp['intent']['request_id']
            and e['payload']['effect_id'] is None and e['payload']['target_id'] == target_id]
    need(len(rows) == 1, 'COMMON_RULE_SOURCE', 'One actual initial selected-source target save required')
    return rows[0]


def validate(state, event, current, running):
    p = event['payload']; inp = next((v for v in state['action_inputs'].values() if v['intent']['request_id'] == event['request_id']), None)
    need(inp is not None and p['actor_id'] == inp['intent']['actor_id'] and p['target_id'] in current,
         'COMMON_RULE_SOURCE', 'Saving throw must retain its actual source action and target')
    effect = state['effects'].get(p['effect_id']) if p['effect_id'] is not None else None
    if effect is None:
        need(p['effect_id'] is None and inp['operation'] in ('vicious_mockery', 'faerie_fire', 'hideous_laughter', 'hold_person')
             and p['source_definition_id'] == inp['intent']['definition_id'] and p['dc'] == inp['facts']['spell']['casting']['save_dc']
             and p['ability'] == ('dex' if inp['operation'] == 'faerie_fire' else 'wis') and p['selection'] == 'single'
             and p['save_key'] == 'save.' + p['target_id'], 'COMMON_RULE_SOURCE', 'Initial save differs from selected source ability/DC')
        targets = inp['facts']['area']['covered_entity_ids'] if inp['operation'] == 'faerie_fire' else inp['intent']['target']['entity_ids']
        need(p['target_id'] in targets, 'COMMON_RULE_SOURCE', 'Saving target must come from actual single selection or whole area coverage')
    else:
        need(p['effect_id'] in running and running[p['effect_id']]['status'] == 'active' and effect['recipe_key'] in ('hold_person', 'hideous_laughter') and effect['target_id'] == p['target_id']
             and effect['source_ref'] == p['source_definition_id'] and p['ability'] == 'wis' and p['dc'] == effect['parameters']['save_dc'],
             'COMMON_RULE_SOURCE', 'Retry save must retain the actual independent effect source')
        if p['save_key'] == 'saveends.' + effect['effect_id']:
            need(inp['operation'] == 'end_turn' and inp['intent']['actor_id'] == p['target_id'] and p['selection'] == 'single',
                 'COMMON_RULE_SOURCE', 'Retry save occurs only at the actual target turn end')
        else:
            need(effect['recipe_key'] == 'hideous_laughter' and p['save_key'].startswith('damage_save.' + effect['effect_id'] + '.')
                 and p['selection'] == 'higher', 'COMMON_RULE_SOURCE', 'Only actual Laughter damage save has this advantage')
            damage_id = p['save_key'][len('damage_save.' + effect['effect_id'] + '.'):]
            need(any(r['damage_id'] == damage_id and r['target_id'] == p['target_id'] and r['amount'] > 0
                     and r['action_id'] == inp['action_id'] and next(e['seq'] for e in state['events'] if e['event_id'] == r['event_id']) < event['seq']
                     for r in state['damage_resolutions']), 'COMMON_RULE_SOURCE', 'Damage save requires the real preceding committed packet')
    body = current[p['target_id']]
    automatic = p['ability'] in ('str', 'dex') and 'paralyzed' in body['conditions']
    need(p['automatic'] is automatic, 'COMMON_RULE_SOURCE', 'Automatic failure must come from actual paralysis and STR/DEX')
    if automatic: need(p['roll_ref'] is None and p['success'] is False, 'COMMON_RULE_SOURCE', 'Automatic failure is not a fabricated die')
    else:
        fact = state['random_facts'].get(p['roll_ref'])
        spec = {'method': 'd20', 'modifier': body['save_modifiers'].get(p['ability'], body['abilities'][p['ability']])}
        if p['selection'] != 'single': spec['selection'] = p['selection']
        need(fact is not None and fact['action_id'] == inp['action_id'] and fact['key'] == p['save_key'] and exact(fact['spec'], spec)
             and p['success'] is (fact['outcome']['total'] >= p['dc']), 'COMMON_RULE_SOURCE', 'Save differs from the actual recorded die/source')
