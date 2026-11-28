"""Small source checks for the selected abilities' actual events and effects."""
from copy import deepcopy
from service.combat_rules.validator import fingerprint
from .contracts import need, exact
from . import selected_abilities as selected


def initial_effect(state, effect, inp, current, pack):
    op = inp['operation']; aid = inp['intent']['actor_id']; recipe = effect['recipe_key']
    facts = inp['facts']['selected_ability']
    need(effect['target_id'] == (facts['target_id'] if op == 'bardic_grant' else aid)
         and effect['concentration_owner_id'] is None and effect['dependent_on'] is None,
         'COMMON_RULE_SOURCE', 'Actual independent selected-ability recipient required')
    if recipe == 'bardic_inspiration':
        need(op == 'bardic_grant' and effect['condition'] is None
             and exact(effect['parameters'], {'die_sides': facts['die_sides'], 'grant_action_id': inp['action_id']}),
             'COMMON_RULE_SOURCE', 'Actual paid Bardic grant and source die required')
        expiry = selected.long_rest_expiry()
    elif recipe == 'bardic_roll_setting':
        need(op == 'bardic_roll' and effect['condition'] is None and exact(effect['parameters'], {'enabled': inp['intent']['choices']['enabled']}),
             'COMMON_RULE_SOURCE', 'Actual owned Bardic Roll configuration required')
        expiry = {'kind':'permanent','actor_id':None,'boundary':None,'remaining_count':0}
    elif recipe == 'disengage':
        need(op == 'disengage' and effect['condition'] is None and effect['parameters'] == {}, 'COMMON_RULE_SOURCE', 'Actual paid Disengage source required')
        expiry = {'kind':'turn_boundary','actor_id':aid,'boundary':'start','remaining_count':1}
    else:
        need(recipe == 'hidden' and op == 'hide' and effect['condition'] == 'hidden', 'COMMON_RULE_SOURCE', 'Actual source hiding required')
        row = next((e for e in state['events'] if e['request_id'] == inp['intent']['request_id'] and e['payload']['type'] == 'hide_resolved'), None)
        need(row is not None and row['payload']['success'] is True and exact(effect['parameters'],
            {'observer_ids':facts['observer_ids'],'source':facts['source'],'roll_ref':row['payload']['roll_ref']}),
            'COMMON_RULE_SOURCE', 'Hidden condition requires the actual qualifying successful check')
        expiry = {'kind':'permanent','actor_id':None,'boundary':None,'remaining_count':0}
    return expiry


def body_event(state, event, current, pack):
    p = event['payload']; kind = p['type']
    if kind not in ('equipment_changed', 'ammunition_spent', 'bardic_used', 'hide_resolved'): return False
    need(selected.enabled(pack), 'COMMON_RULE_SOURCE', 'Installed selected-ability source required')
    inp = next((v for v in state['action_inputs'].values() if v['intent']['request_id'] == event['request_id']), None)
    need(inp is not None and inp['intent']['actor_id'] == p['actor_id'], 'COMMON_RULE_SOURCE', 'Actual owned selected-ability action required')
    if kind == 'equipment_changed':
        body = current[p['actor_id']]
        need(inp['operation'] == 'equip' and p['before_instance_ids'] == sorted(w['instance_id'] for w in body['equipment'] if w['equipped'])
             and exact(p['after_instance_ids'], inp['facts']['selected_ability']['weapon_instance_ids']), 'EQUIPMENT_SOURCE', 'Equipment change must retain actual prior and selected carried weapons')
        for entry in body['equipment']: entry['equipped'] = entry['instance_id'] in p['after_instance_ids']
    elif kind == 'ammunition_spent':
        entry = next((w for w in current[p['actor_id']]['equipment'] if w['instance_id'] == p['instance_id']), None)
        raw = state['random_facts'].get(p['attack_roll_ref'])
        need(entry is not None and entry.get('ranged') and entry['equipped'] and type(entry['ammunition_remaining']) is int
             and entry['ammunition_remaining'] == p['before_remaining'] > 0 and p['after_remaining'] == p['before_remaining'] - 1
             and inp['operation'] in ('attack','offhand','opportunity') and inp['intent']['choices']['weapon_instance_id'] == p['instance_id']
             and raw is not None and raw['action_id'] == inp['action_id'] and raw['key'] == 'attack',
             'AMMUNITION_SOURCE', 'One real numerical or cup attack consumes one actual tracked arrow')
        entry['ammunition_remaining'] = p['after_remaining']
    elif kind == 'bardic_used':
        effect = state['effects'].get(p['token_id']); raw = state['random_facts'].get(p['original_roll_ref']); die = state['random_facts'].get(p['bardic_roll_ref'])
        need(effect is not None and effect['target_id'] == p['actor_id'] and effect.get('recipe_key') == 'bardic_inspiration'
             and raw is not None and raw['outcome']['method'] == 'd20' and die is not None and die['action_id'] == inp['action_id']
             and die['key'] == 'bardic_inspiration.' + p['original_roll_ref'] and exact(die['spec'],
                 {'method':'dice','notations':['1d' + str(effect['parameters']['die_sides'])]}) and p['amount'] == die['outcome']['total']
             and not any(e['payload']['type'] == 'bardic_used' and e['payload']['token_id'] == p['token_id'] for e in state['events'][:event['seq'] - 1]),
             'BARDIC_SOURCE', 'Actual unique recipient token and source die required')
        ended = next((e for e in state['events'][:event['seq'] - 1] if e['event_id'] == effect['removed_event_id']), None)
        need(ended is not None and ended['payload']['reason'] == 'bardic_consumed' and ended['payload']['roll_ref'] == p['bardic_roll_ref']
             and ended['request_id'] == event['request_id'], 'BARDIC_SOURCE', 'The original token must be consumed by this actual use')
        if p['trigger_kind'] == 'ability_check':
            before = {**state, 'effects': selected.effects_at(state, die_event_seq(state, p['bardic_roll_ref']) - 1)}
            need(inp['operation'] in ('hide','investigate_illusion') and raw['action_id'] == inp['action_id']
                 and selected.roll_enabled(before, p['actor_id']), 'BARDIC_SOURCE', 'An actual saved pre-check toggle must authorize automatic check use')
        else:
            window = state['windows'].get(inp['parent_window_id'])
            parent = state['action_inputs'].get(raw['action_id'])
            need(inp['operation'] == 'bardic_use' and window is not None and window['trigger']['kind'] == p['trigger_kind']
                 and p['trigger_kind'] in ('bardic_attack','bardic_save') and window['trigger']['subject_id'] == p['actor_id']
                 and parent is not None and parent['frame_id'] == window['continuation_frame_id'],
                 'BARDIC_SOURCE', 'Only the original recipient post-roll source window authorizes this use')
    else:
        facts = inp['facts']['selected_ability']; raw = state['random_facts'].get(p['roll_ref'])
        method = state['actor_origins'][p['actor_id']]['projection']['attack_roll_method']
        spec = {'method':'jiaobei','purpose':'ability_check'} if method == 'jiaobei' else {'method':'d20','modifier':facts['modifier']}
        if method == 'd20' and set(current[p['actor_id']]['conditions']) & {'poisoned','frightened','frightened_frozen'}: spec['selection'] = 'lower'
        need(inp['operation'] == 'hide' and raw is not None and raw['action_id'] == inp['action_id'] and raw['key'] == 'hide'
             and exact(raw['spec'], spec) and p['observer_ids'] == facts['observer_ids'] and p['dc'] == facts['dc']
             and p['source_ref'] == facts['source']['source_ref'] and p['success'] is (raw['outcome']['success'] if method == 'jiaobei'
                 else raw['outcome']['total'] + selected.adjustment(state, p['roll_ref'], event['seq']) >= p['dc']),
             'HIDE_SOURCE_REQUIRED', 'Actual qualified source Stealth result required')
    return True


def die_event_seq(state, ref):
    return next(e['seq'] for e in state['events'] if e['event_id'] == state['random_facts'][ref]['event_id'])
