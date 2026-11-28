"""Narrow provider-free source checks for selected spell/reaction facts."""
from copy import deepcopy
from service.combat_rules.validator import fingerprint
from .contracts import need, exact, document, identity
from . import capability_rules as rules
from .selected_abilities import adjustment


def fact(state, action_id, key):
    values = [v for v in state['random_facts'].values() if v['action_id'] == action_id and v['key'] == key]
    need(len(values) == 1, 'COMMON_RULE_SOURCE', 'One actual recorded source roll required: ' + key)
    return values[0]


def children(state, parent_action, operation, *, before_seq):
    parent = state['action_inputs'][parent_action]
    rows = []
    for inp in state['action_inputs'].values():
        if inp['parent_frame_id'] != parent['frame_id'] or inp['operation'] != operation: continue
        window = state['windows'].get(inp['parent_window_id'])
        need(window is not None and window['status'] == 'closed' and window['selected_response']['decision'] == 'accept'
             and window['selected_response']['response_id'] == inp['intent']['request_id'], 'COMMON_RULE_SOURCE', 'Actual accepted source child required')
        event = next(e for e in state['events'] if e['event_id'] == window['closed_event_id'])
        if event['seq'] < before_seq: rows.append((event['seq'], inp, window))
    return sorted(rows, key=lambda row: row[0])


def cutting_value(state, child):
    actor = state['actor_origins'][child['intent']['actor_id']]
    level = rules.class_level(actor, 'Bard'); sides = 6 if level < 5 else 8 if level < 10 else 10 if level < 15 else 12
    value = fact(state, child['action_id'], 'cutting_words')
    need('cutting_words' in actor['projection']['capabilities'] and exact(value['spec'], {'method': 'dice', 'notations': ['1d' + str(sides)]}),
         'COMMON_RULE_SOURCE', 'Actual Bard source die/capability required')
    return value['outcome']['total']


def attack_adjustment(state, action_id, before_seq):
    return sum(cutting_value(state, child) for _, child, window in children(state, action_id, 'cutting_words', before_seq=before_seq)
               if window['trigger']['kind'] in ('attack', 'check'))


def sneak(state, action_id, critical, before_seq):
    total, refs = 0, []
    for _, child, window in children(state, action_id, 'sneak_attack', before_seq=before_seq):
        actor = state['actor_origins'][child['intent']['actor_id']]
        count = (rules.class_level(actor, 'Rogue') + 1) // 2 * (2 if critical else 1)
        value = fact(state, child['action_id'], 'sneak')
        need(window['trigger']['kind'] == 'sneak' and 'sneak_attack' in actor['projection']['capabilities']
             and exact(value['spec'], {'method': 'dice', 'notations': [str(count) + 'd6']}), 'COMMON_RULE_SOURCE', 'Actual lawful Sneak source dice required')
        ref = next(k for k, v in state['random_facts'].items() if v is value)
        refs.append(ref); total += value['outcome']['total']
    return total, refs


def reaction_amount(state, packet, initial_amount, before_seq):
    amount = initial_amount
    for row in packet['reductions']:
        child = state['action_inputs'].get(row['child_action_id'])
        need(child is not None and child['intent']['definition_id'] == row['definition_id'], 'COMMON_RULE_SOURCE', 'Reduction requires its actual source child')
        window = state['windows'].get(child['parent_window_id'])
        need(window is not None and window['status'] == 'closed' and window['selected_response']['decision'] == 'accept'
             and window['trigger']['kind'] == 'damage', 'COMMON_RULE_SOURCE', 'Actual before-damage response required')
        event = next(e for e in state['events'] if e['event_id'] == window['closed_event_id'])
        trigger = next(e for e in state['events'] if e['event_id'] == window['trigger']['event_id'])
        need(event['seq'] < before_seq and trigger['payload']['damage_id'] == packet['damage_id'] and row['before'] == amount,
             'COMMON_RULE_SOURCE', 'Reduction must precede this exact HP packet')
        if child['operation'] == 'cutting_words':
            amount = max(0, amount - cutting_value(state, child))
            value = fact(state, child['action_id'], 'cutting_words')
            need(row['roll_ref'] == next(k for k, v in state['random_facts'].items() if v is value), 'COMMON_RULE_SOURCE', 'Actual CW die reference required')
        else:
            need(child['operation'] == 'uncanny_dodge' and child['intent']['actor_id'] == packet['target_id'] and row['roll_ref'] is None,
                 'COMMON_RULE_SOURCE', 'Only actual victim Uncanny Dodge can halve attack damage')
            need('uncanny_dodge' in state['actor_origins'][packet['target_id']]['projection']['capabilities'] and packet['attack_roll_ref'] is not None,
                 'COMMON_RULE_SOURCE', 'UD requires actual seen attack damage')
            amount //= 2
        need(row['after'] == amount, 'COMMON_RULE_SOURCE', 'Actual source reduction result differs')
    need(packet['amount'] == amount, 'COMMON_RULE_SOURCE', 'Packet amount differs from actual ordered reductions')
    return amount


def spell_damage(state, inp, current, packet=None, before_seq=None, pack=None):
    if packet is not None and packet['packet_binding']['type'] == 'region_trigger':
        from .regions import damage_source
        return damage_source(state, inp, packet, before_seq, pack)
    need(inp['operation'] in ('dissonant_whispers', 'vicious_mockery'), 'MISSING_RESOLVER', 'Only currently staged source save damage is accepted')
    aid = inp['intent']['actor_id']; tid = inp['intent']['target']['entity_ids'][0]
    if inp['operation'] == 'vicious_mockery':
        from .source_saves import initial_event
        saved = initial_event(state, inp, tid)
        need(saved['payload']['success'] is False, 'COMMON_RULE_SOURCE', 'Mockery success never creates damage')
        level = sum(c['level'] for c in state['actor_origins'][aid]['source']['profile']['classes'])
        count = 4 if level >= 17 else 3 if level >= 10 else 2 if level >= 5 else 1
        return {'dice': str(count) + 'd4', 'attack_modifier': 0, 'damage_modifier': 0, 'damage_type': 'psychic', 'reach_u': 60000,
                'on_hit': None, 'disadvantage': False}, {'numerator': 1, 'denominator': 1}
    level = inp['intent']['choices']['spell_slot']['level']
    target = current[tid]; caster = state['actor_origins'][aid]
    saved = fact(state, inp['action_id'], 'save')
    need(exact(saved['spec'], {'method': 'd20', 'modifier': target['save_modifiers'].get('wis', target['abilities']['wis'])}), 'COMMON_RULE_SOURCE', 'Actual target WIS save required')
    dc = caster['body']['spell_save_dc']
    ref = next(key for key, value in state['random_facts'].items() if value is saved)
    success = saved['outcome']['total'] + adjustment(state, ref, before_seq) >= dc or 'deafened' in target['conditions']
    dice = str(level + 2) + 'd6'
    return {'dice': dice, 'attack_modifier': 0, 'damage_modifier': 0, 'damage_type': 'psychic', 'reach_u': 60000, 'on_hit': None, 'disadvantage': False}, {'numerator': 1, 'denominator': 2 if success else 1}


def healing(state, payload, current):
    ref = state['random_facts'][payload['roll_ref']]; inp = state['action_inputs'][ref['action_id']]
    actor = state['actor_origins'][inp['intent']['actor_id']]
    recipe = inp['facts'].get('family_recipe')
    need(inp['operation'] == 'family.restore_hp' and recipe is not None and payload['target_id'] in inp['intent']['target']['entity_ids'], 'COMMON_RULE_SOURCE', 'Actual selected restore-HP source required')
    count = inp['intent']['choices']['spell_slot']['level'] if recipe['count'] == 'selected_slot_level' else recipe['count']
    modifier = recipe['flat_modifier'] + (actor['body']['abilities'][actor['body']['spell_ability']] if recipe['modifier'] == 'spell_ability' else 0)
    spec = {'method': 'dice', 'notations': [f"{count}d{recipe['sides']}{modifier:+d}"]}
    need(ref['key'] == 'family.restore_hp.' + payload['target_id'] and exact(ref['spec'], spec)
         and payload['source_actor_id'] == inp['intent']['actor_id'] and payload['healing'] == max(0, ref['outcome']['total']), 'COMMON_RULE_SOURCE', 'Recorded healing differs from source dice/ability')
    body = current[payload['target_id']]
    need(not body['death']['dead'] and body['creature_type'] not in recipe['excludes_types'] and payload['hp_before'] == body['hp']
         and payload['hp_after'] == min(body['max_hp'], body['hp'] + payload['healing']), 'COMMON_RULE_SOURCE', 'Actual healing source/HP differs')
    if body['hp'] == 0 and payload['hp_after'] > 0: body['death'].update(successes=0, failures=0, stable=False)
    body['hp'] = payload['hp_after']


def initial_rule_effect(state, effect, event, elapsed, current, pack):
    document(effect, 'CommonRuleEffect')
    if effect['recipe_key'] in ('harpy_song','harpy_charmed','harpy_incapacitated','harpy_immunity'):
        from .harpy import validate_initial_effect
        return validate_initial_effect(state,effect,event,current,pack,elapsed)
    death = next((row for row in state['events'] if row['seq'] < event['seq'] and row['request_id'] == event['request_id']
                  and row['payload']['type'] == 'death_save_resolved' and row['payload']['crit'] is True
                  and row['payload']['actor_id'] == effect['target_id']), None)
    if death is not None and effect['recipe_key'] == 'survival.prone' and effect['source_ref'] == 'survival.death_save':
        from . import survival
        payload, source = death['payload'], survival.source()
        need(payload['success'] is True and payload['hp_before'] == 0 and payload['hp_after'] == 1 and payload['dead'] is False
             and death['seq'] == event['seq'] - 1
             and effect['condition'] == 'prone' and effect['source_ref'] == survival.SOURCE_DEFINITION
             and effect['source_actor_id'] == effect['target_id'] == payload['actor_id']
             and effect['source_fingerprint'] == fingerprint(source)
             and effect['effect_id'] == identity('common.rule_effect', [death['root_action_id'], effect['target_id'], 'survival.prone'])
             and effect['applied_event_id'] == event['event_id']
             and effect['concentration_owner_id'] is None and effect['dependent_on'] is None
             and exact(effect['parameters'], {}), 'COMMON_RULE_SOURCE',
             'Natural-20 death save is the only death-save prone source')
        expiry = {'kind': 'permanent', 'actor_id': None, 'boundary': None, 'remaining_count': 0}
        need(effect['expires_elapsed_ms'] == elapsed + 60000, 'COMMON_RULE_SOURCE', 'Exact source lifetime required')
        return {**deepcopy(effect), 'status': 'active', 'removed_event_id': None, 'remaining_turns': 0,
                'expiry': expiry, 'parameters': {}}
    inp = next((v for v in state['action_inputs'].values() if v['intent']['request_id'] == event['request_id']), None)
    need(inp is not None and effect['source_ref'] == inp['intent']['definition_id'] and effect['source_actor_id'] == inp['intent']['actor_id']
         and effect['applied_event_id'] == event['event_id'], 'COMMON_RULE_SOURCE', 'Rule effect must retain actual source action')
    source = inp['facts'].get('spell') or {'operation': inp['operation'], 'definition_id': inp['intent']['definition_id']}
    need(effect['source_fingerprint'] == fingerprint(source) and effect['effect_id'] == identity('common.rule_effect',
         [inp['action_id'], effect['target_id'], effect['recipe_key']]), 'COMMON_RULE_SOURCE', 'Exact currently staged effect source required')
    parameters = deepcopy(effect['parameters'])
    if effect['recipe_key'] in ('bardic_inspiration','bardic_roll_setting','disengage','hidden'):
        from .selected_audit import initial_effect
        expiry = initial_effect(state, effect, inp, current, pack); count = expiry['remaining_count']
    elif effect['recipe_key'] == 'cloud_daggers':
        count = 10; expiry = {'kind': 'clock', 'actor_id': None, 'boundary': None, 'remaining_count': 10}
        dice = str(4 + 2 * (inp['intent']['choices']['spell_slot']['level'] - 2)) + 'd4'
        need(inp['operation'] == 'cloud_daggers' and effect['target_id'] == effect['concentration_owner_id'] == inp['intent']['actor_id']
             and effect['condition'] is None and exact(effect['parameters'], {'area': inp['facts']['area'], 'dice': dice, 'damage_type': 'slashing'}),
             'COMMON_RULE_SOURCE', 'Actual source Cloud placement/slot/concentration required')
    elif effect['recipe_key'].endswith('.concentration'):
        op = inp['operation']; count = 10; expiry = {'kind': 'clock', 'actor_id': None, 'boundary': None, 'remaining_count': count}
        need(op in ('faerie_fire', 'hideous_laughter', 'hold_person') and effect['recipe_key'] == op + '.concentration'
             and effect['condition'] is None and effect['target_id'] == effect['concentration_owner_id'] == inp['intent']['actor_id']
             and effect['dependent_on'] is None and exact(parameters, {'spell_operation': op}), 'COMMON_RULE_SOURCE', 'Actual selected spell concentration root required')
    elif effect['recipe_key'] in ('faerie_fire', 'hideous_laughter', 'hold_person'):
        from .source_saves import initial_event
        op = inp['operation']; saved = initial_event(state, inp, effect['target_id'])
        condition = {'faerie_fire': 'faerie_fire', 'hideous_laughter': 'incapacitated', 'hold_person': 'paralyzed'}[op]
        root = identity('common.rule_effect', [inp['action_id'], inp['intent']['actor_id'], op + '.concentration'])
        need(effect['recipe_key'] == op and effect['condition'] == condition and effect['dependent_on'] == root and effect['concentration_owner_id'] is None
             and saved['seq'] < event['seq'] and saved['payload']['success'] is False and condition not in current[effect['target_id']]['condition_immunities']
             and exact(parameters, {'save_dc': inp['facts']['spell']['casting']['save_dc'], 'initial_save_event_id': saved['event_id']}),
             'COMMON_RULE_SOURCE', 'Actual failed independent target save and shared concentration lineage required')
        count = 10; expiry = {'kind': 'clock', 'actor_id': None, 'boundary': None, 'remaining_count': count} if op == 'faerie_fire' else \
            {'kind': 'turn_boundary', 'actor_id': effect['target_id'], 'boundary': 'end', 'remaining_count': count}
    elif effect['recipe_key'] == 'minor_illusion':
        from . import space, perception
        historical = space.historical(state['spatial'], inp['intent']['scene_revision'], pack)
        basis = {**state, 'spatial': historical, 'actors': {aid: {**state['actor_origins'][aid], 'body': body} for aid, body in current.items()}}
        basis=perception.at_seq(basis,event['seq'])
        known = sorted(observer for observer in state['actors'] if perception.visible(basis, observer, inp['facts']['area']['anchor_id'], pack))
        prior = [state['effects'][e['payload']['effect_id']] for e in state['events'][:event['seq'] - 1] if e['request_id'] == event['request_id']
                 and e['payload']['type'] == 'rule_effect_ended' and e['payload']['reason'] == 'illusion_recast']
        token = prior[-1]['parameters']['interest_token'] if prior else inp['action_id']
        expected_parameters = {'area': inp['facts']['area'], 'proxy': {'form': 'cat', 'hp': 1, 'ac': 10, 'speed_u': 0,
            'ability_scores': {k: 0 for k in ('str', 'dex', 'con', 'int', 'wis', 'cha')}, 'solid': False, 'emits_light': False, 'has_mass': False},
            'save_dc': inp['facts']['spell']['casting']['save_dc'], 'known_by': known, 'disbelieved_by': parameters.get('disbelieved_by'), 'interest_token': token}
        need(inp['operation'] == 'minor_illusion' and effect['target_id'] == inp['intent']['actor_id'] and effect['condition'] is None
             and effect['concentration_owner_id'] is None and effect['dependent_on'] is None and exact(parameters, expected_parameters),
             'COMMON_RULE_SOURCE', 'Actual selected non-solid cat, source Int/DC and fixed origin required')
        parameters['disbelieved_by'] = []
        count = 10; expiry = {'kind': 'clock', 'actor_id': None, 'boundary': None, 'remaining_count': count}
    elif effect['recipe_key'] == 'vicious_mockery':
        from .source_saves import initial_event
        saved = initial_event(state, inp, effect['target_id'])
        need(inp['operation'] == 'vicious_mockery' and effect['condition'] == 'mockery_disadvantage' and saved['payload']['success'] is False
             and effect['target_id'] in inp['intent']['target']['entity_ids'] and parameters == {}, 'COMMON_RULE_SOURCE', 'Actual failed source Mockery save required')
        count = 1; expiry = {'kind': 'turn_boundary', 'actor_id': effect['target_id'], 'boundary': 'end', 'remaining_count': count}
    elif effect['recipe_key'] == 'dissonant_whispers':
        need(effect['concentration_owner_id'] is None, 'COMMON_RULE_SOURCE', 'Dissonant is not concentration')
        saved = fact(state, inp['action_id'], 'save')
        ref = next(key for key, value in state['random_facts'].items() if value is saved)
        need(inp['operation'] == 'dissonant_whispers' and saved['outcome']['total'] + adjustment(state, ref, event['seq']) < state['actor_origins'][inp['intent']['actor_id']]['body']['spell_save_dc']
             and effect['target_id'] in inp['intent']['target']['entity_ids'] and effect['condition'] == 'frightened_frozen', 'COMMON_RULE_SOURCE', 'Actual failed Dissonant save required for adopted fear')
        count = 2; expiry = {'kind': 'turn_boundary', 'actor_id': effect['target_id'], 'boundary': 'end', 'remaining_count': count}
    else:
        need(effect['recipe_key'] == 'survival.prone' and inp['operation'] in ('family.restore_hp', 'hideous_laughter', 'start_hooks') and effect['condition'] == 'prone'
             and effect['concentration_owner_id'] is None and effect['dependent_on'] is None and parameters == {}, 'MISSING_RESOLVER', 'Unimplemented source effect cannot enter this slice')
        if inp['operation'] == 'hideous_laughter':
            from .source_saves import initial_event
            need(initial_event(state, inp, effect['target_id'])['payload']['success'] is False, 'COMMON_RULE_SOURCE', 'Prone requires the actual failed Laughter save')
        if inp['operation'] == 'start_hooks': need(death is not None and death['payload']['crit'] is True and death['payload']['actor_id'] == effect['target_id'],
             'COMMON_RULE_SOURCE', 'Personal start prone source requires the actual natural20 death save')
        count = 0; expiry = {'kind': 'permanent', 'actor_id': None, 'boundary': None, 'remaining_count': 0}
    if effect['recipe_key'] in ('cloud_daggers', 'dissonant_whispers', 'vicious_mockery'):
        need(effect['dependent_on'] is None, 'COMMON_RULE_SOURCE', 'This source effect is independent')
    expected = {**deepcopy(effect), 'status': 'active', 'removed_event_id': None, 'remaining_turns': count, 'expiry': expiry, 'parameters': parameters}
    need(effect['expires_elapsed_ms'] == elapsed + 60000, 'COMMON_RULE_SOURCE', 'Exact source lifetime required')
    return expected
