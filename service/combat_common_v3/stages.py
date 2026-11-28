"""One saved stage stack for weapon/spell damage and actual source responses."""
from . import perception
from copy import deepcopy
from .contracts import need, exact, document, make, identity, RuntimeRule
from .state import emit, roll, continuation, finish_proposal
from . import budget, space, effects, rule_effects, capability_rules as rules, source_ports


def _options(state, parent, kind, pack):
    from . import engine
    source = parent['intent']['actor_id']; r = parent['resolution']
    packet = r['packets'][r['packet_index']] if r['packets'] and r['packet_index'] < len(r['packets']) else None
    if packet is not None and kind == 'damage': source = packet['source_actor_id']
    candidates = []
    for participant in state['combat']['participants']:
        aid = participant['entity_id']; actor = state['actors'][aid]
        if kind.startswith('bardic_'):
            from .selected_abilities import token
            expected = source if kind == 'bardic_attack' else r['pending_save']['target_id']
            raw_ref = r['roll_ids']['attack'] if kind == 'bardic_attack' else r['pending_save']['roll_ref']
            if aid != expected or token(state, aid) is None or actor['body']['death']['dead'] \
                    or state['random_facts'][raw_ref]['outcome']['method'] != 'd20': continue
            did = 'action.bardic_use'
        else:
            if effects.incapacitated(actor) or 'surprised' in actor['body']['conditions']: continue
            did = None
        numeric_check = kind != 'check' or state['random_facts'][r['roll_ids']['illusion_investigation']]['outcome']['method'] == 'd20'
        if kind in ('attack', 'damage', 'check') and numeric_check and 'cutting_words' in actor['projection']['capabilities'] and aid != source:
            body = state['actors'][source]['body']
            if 'deafened' not in body['conditions'] and 'charmed' not in body['condition_immunities'] and (kind != 'attack' or r['attack_result']['method'] == 'd20'):
                if perception.visible(state, aid, source, pack):
                    reach = perception.range_result(state, aid, source, 60000, pack)
                    if reach['within_range'] and reach['clear']: did = 'action.cutting_words'
        ids = [did] if did else []
        if kind == 'damage' and packet['amount'] > 0 and packet['target_id'] == aid and parent['operation'] in ('attack', 'opportunity', 'offhand') and 'uncanny_dodge' in actor['projection']['capabilities']:
            if perception.visible(state, aid, source, pack): ids.append('action.uncanny_dodge')
        if kind == 'sneak' and aid == source and rules.sneak_eligible(state, parent, pack): ids.append('action.sneak_attack')
        for did in ids:
            key = kind + '.' + str(r['packet_index']) + '.' + aid + '.' + did
            if kind == 'bardic_save': key += '.' + r['pending_save']['roll_ref']
            if key in r['opened_triggers'] or state['reaction_policies'].get(aid, {}).get(did, 'ask') == 'off': continue
            try:
                d = pack.definition(did); grants = engine._grant_choices(d, actor['projection'])
                rid = identity('common.response', [parent['action_id'], kind, r['packet_index'], aid, did,
                    r['pending_save']['roll_ref']] if kind == 'bardic_save' else [parent['action_id'], kind, r['packet_index'], aid, did])
                intent = make('CommonActionIntent', request_id=rid, scope=state['scope'], rules=pack.pin, actor_id=aid,
                    turn_token=actor['projection']['budget']['turn_token'], expected_revision=state['revision'], scene_revision=state['spatial']['revision'],
                    definition_id=did, definition_version=d['definition_version'], target={'type': 'self'} if did == 'action.bardic_use' else {'type': 'entities', 'entity_ids': [source if did == 'action.cutting_words' else aid]},
                    choices={'weapon_instance_id': None, 'item_instance_id': None, 'spell_slot': None, 'resource_grant_ids': grants, 'attack_sequence_id': None},
                    order={'plan_id': None, 'step_index': 0, 'previous_action_id': None}, movement=None)
                prepared = engine.preflight(state, intent, pack, authority='engine', reaction=True)
            except RuntimeRule as exc:
                if exc.code in ('INSUFFICIENT_RESOURCE', 'INCAPACITATED', 'CAPABILITY_REQUIRED', 'COST_TURN_ENDED'): continue
                raise
            candidates.append((0 if did == 'action.cutting_words' else 1, aid, did, key, intent, prepared))
    return sorted(candidates, key=lambda row: row[:3])


def _open(state, receipt, frame, kind, phase, pack):
    options = _options(state, frame, kind, pack)
    if not options: return False
    _, aid, did, key, intent, prepared = options[0]
    frame['resolution']['opened_triggers'].append(key)
    packet = frame['resolution']['packets'][frame['resolution']['packet_index']] if kind == 'damage' else None
    subject = frame['resolution']['pending_save']['target_id'] if kind == 'bardic_save' else frame['intent']['actor_id'] if kind in ('check', 'bardic_attack') else packet['target_id'] if packet is not None else frame['intent']['target']['entity_ids'][0]
    trigger = emit(state, receipt['action_id'], frame['intent']['request_id'], {'type': 'reaction_triggered', 'actor_id': frame['intent']['actor_id'],
        'action_id': frame['action_id'], 'trigger_kind': kind, 'subject_id': subject, 'phase': phase,
        'damage_id': packet['damage_id'] if packet else None}, receipt=receipt, phase=phase)
    wid = identity('common.window', [frame['frame_id'], trigger['event_id'], key])
    opened = emit(state, receipt['action_id'], frame['intent']['request_id'], {'type': 'reaction_opened', 'window_id': wid, 'subject_id': aid}, receipt=receipt, phase=phase)
    option = {'option_id': identity('common.option', intent['request_id']), 'definition_id': did, 'policy': 'ask', 'action_intent': intent,
        'context': prepared['context'], 'facts': prepared['facts'], 'budget_quote': prepared['prepared']['quote'], 'costs': prepared['prepared']['costs'],
        'uses_reaction_resource': did not in ('action.sneak_attack', 'action.bardic_use')}
    state['windows'][wid] = make('CommonReactionWindow', window_id=wid, scope=state['scope'], rules=pack.pin, root_action_id=receipt['action_id'],
        continuation_frame_id=frame['frame_id'], trigger={'event_id': trigger['event_id'], 'phase': phase, 'kind': kind, 'subject_id': subject},
        responders=[{'entity_id': aid, 'options': [option]}], status='open', selected_response=None, opened_event_id=opened['event_id'], closed_event_id=None)
    frame['phase'] = phase
    receipt.update(status='pending', continuation_stack=[continuation(f) for f in state['frames']], pending_window_ids=[wid])
    state['combat'].update(phase='awaiting_reaction', pending_root_action_id=receipt['action_id'])
    return True


def _roll_attack(state, receipt, frame, pack, provider):
    aid, tid = frame['intent']['actor_id'], frame['intent']['target']['entity_ids'][0]
    actor = state['actors'][aid]; w = frame['facts']['weapon']; r = frame['resolution']
    r['attack_selection'] = rules.attack_selection(state, aid, tid, w,pack)
    method = actor['projection']['attack_roll_method']
    spec = {'method': 'jiaobei', 'purpose': 'attack_hit'} if method == 'jiaobei' else {'method': 'd20', 'modifier': w['attack_modifier'], 'selection': r['attack_selection']}
    r['attack_result'], ref = roll(state, receipt, frame, 'attack', spec, provider)
    r['roll_ids']['attack'] = ref
    entry = next(w for w in actor['body']['equipment'] if w['instance_id'] == frame['intent']['choices']['weapon_instance_id'])
    if entry.get('ranged') and type(entry.get('ammunition_remaining')) is int:
        before = entry['ammunition_remaining']; need(before > 0, 'AMMUNITION_EMPTY', 'Actual ammunition is empty')
        entry['ammunition_remaining'] -= 1
        emit(state, receipt['action_id'], frame['intent']['request_id'], {'type': 'ammunition_spent', 'actor_id': aid,
            'instance_id': entry['instance_id'], 'before_remaining': before, 'after_remaining': before - 1,
            'attack_roll_ref': ref}, receipt=receipt, phase='attack_roll')


def _weapon_packet(state, receipt, frame, provider):
    r = frame['resolution']; w = frame['facts']['weapon']; tid = frame['intent']['target']['entity_ids'][0]
    result, ref = roll(state, receipt, frame, 'damage', {'method': 'dice', 'notations': [effects.damage_notation(w['dice'], r['critical'])]}, provider, phase='damage_roll')
    r['roll_ids']['damage'] = ref
    raw = max(0, result['total'] + w['damage_modifier'] + r['extra_damage'])
    scale = r['attack_result']['damage_scale'] if r['attack_result']['method'] == 'jiaobei' else {'numerator': 1, 'denominator': 1}
    r['packets'] = [make('CommonDamagePacket', damage_id=identity('common.damage', [frame['action_id'], tid]), source_actor_id=frame['intent']['actor_id'], target_id=tid,
        amount=raw * scale['numerator'] // scale['denominator'], raw_amount=raw, damage_type=w['damage_type'], critical=r['critical'],
        source_roll_refs=[ref, *r['extra_roll_refs']], attack_roll_ref=r['roll_ids']['attack'], damage_scale=scale, packet_binding={'type': 'action_packet', 'ordinal': 0}, reductions=[])]


def _finish_child(state, receipt, child, parent, pack):
    from . import engine
    op, r, p = child['operation'], child['resolution'], parent['resolution']
    if op == 'cutting_words' and parent['step'] in ('attack_reactions', 'check_reactions'): p['check_adjustment'] += r['reduction']
    elif op in ('cutting_words', 'uncanny_dodge'):
        packet = p['packets'][p['packet_index']]; before = packet['amount']
        packet['amount'] = max(0, before - r['reduction']) if op == 'cutting_words' else before // 2
        ref = r['roll_ids'].get('cutting_words')
        packet['reductions'].append({'child_action_id': child['action_id'], 'definition_id': child['intent']['definition_id'], 'before': before, 'after': packet['amount'], 'roll_ref': ref})
        emit(state, receipt['action_id'], child['intent']['request_id'], {'type': 'damage_modified', 'damage_id': packet['damage_id'], 'target_id': packet['target_id'],
             'damage_before': before, 'damage_after': packet['amount'], 'reason_ability_id': child['intent']['definition_id'], 'child_action_id': child['action_id'], 'roll_ref': ref}, receipt=receipt, phase='before_hp_commit')
    elif op == 'sneak_attack':
        p['extra_damage'] += r['extra_damage']; p['extra_roll_refs'].append(r['roll_ids']['sneak'])
    engine._finish_frame(state, receipt, child, pack, root=False)
    state['frames'].pop()


def _drive(state, receipt, pack, provider):
    from . import engine, lifecycle
    while state['frames']:
        f = state['frames'][-1]; r = f['resolution']; op = f['operation']
        if op in ('move','jump') and f['step'] == 'resolve':
            engine._move(state, receipt, f, pack, provider)
            if state['combat']['phase'] == 'awaiting_reaction': return
            if not state['frames'] or f['step'] == 'resolve': continue
        if f['step'] == 'resolve':
            if op in ('attack', 'opportunity', 'offhand'):
                _roll_attack(state, receipt, f, pack, provider); f['step'] = 'attack_reactions'
            elif op in ('harpy_song','harpy_continue','harpy_stop'):
                from .harpy import execute
                execute(state,receipt,f,pack,provider)
            elif op == 'end_turn':
                lifecycle.end_turn(state, receipt, f, pack, provider); f['step'] = 'finalize'
            elif op in ('vicious_mockery', 'faerie_fire', 'hideous_laughter', 'hold_person', 'minor_illusion', 'investigate_illusion', 'stand'):
                from .selected_spells import execute
                execute(state, receipt, f, pack, provider)
            elif op in ('cloud_daggers', 'start_hooks'):
                from . import regions
                if op == 'cloud_daggers': regions.create_cloud(state, receipt, f, pack, provider)
                else:
                    from . import survival
                    survival.death_save(state, receipt, f, f['intent']['actor_id'], provider, pack=pack)
                    regions.start_turn(state, receipt, f, pack, provider)
                f['step'] = 'damage_reactions' if r['packet_index'] < len(r['packets']) else 'finalize'
            elif op in ('bardic_grant', 'bardic_roll', 'bardic_use', 'dash', 'disengage', 'hide', 'equip'):
                from .selected_abilities import execute
                execute(state, receipt, f, pack, provider)
            elif op == 'sneak_attack':
                parent = state['frames'][-2]
                count = (rules.class_level(state['actors'][f['intent']['actor_id']], 'Rogue') + 1) // 2
                if parent['resolution']['critical']: count *= 2
                result, ref = roll(state, receipt, f, 'sneak', {'method': 'dice', 'notations': [str(count) + 'd6']}, provider, phase='damage_roll')
                r['extra_damage'] = result['total']; r['roll_ids']['sneak'] = ref; f['step'] = 'finalize'
            else:
                source_ports.simple(state, receipt, f, state['frames'], pack, provider)
                if f['step'] == 'damage_reactions':
                    # Preserve the original source save/dice, then admit its
                    # packet through the common typed damage/reaction port.
                    for index, packet in enumerate(r['packets']):
                        raw = state['random_facts'][packet['source_roll_refs'][0]]['outcome']['total']
                        scale = {'numerator': 1, 'denominator': 2 if r['save_success'] else 1}
                        r['packets'][index] = make('CommonDamagePacket', damage_id=packet['damage_id'], source_actor_id=f['intent']['actor_id'], target_id=packet['target_id'],
                            amount=packet['amount'], raw_amount=raw, damage_type=packet['damage_type'], critical=False, source_roll_refs=packet['source_roll_refs'],
                            attack_roll_ref=None, damage_scale=scale, packet_binding=packet['packet_binding'], reductions=[])
        if f['step'] == 'check_reactions':
            if _open(state, receipt, f, 'check', 'before_check_result', pack): return
            from .illusions import investigate
            investigate(state, receipt, f, pack)
            f['step'] = 'finalize'
        if f['step'] == 'attack_reactions':
            if _open(state, receipt, f, 'attack', 'before_attack_result', pack): return
            if _open(state, receipt, f, 'bardic_attack', 'before_attack_result', pack): return
            aid, tid = f['intent']['actor_id'], f['intent']['target']['entity_ids'][0]
            hit = source_ports.hit(state, f)
            r['critical'] = bool(hit and rules.critical(state, aid, tid, r['attack_result'], pack))
            emit(state, receipt['action_id'], f['intent']['request_id'], {'type': 'attack_resolved', 'actor_id': aid, 'target_id': tid,
                'hit': hit, 'critical': r['critical'], 'attack_roll_ref': r['roll_ids']['attack']}, receipt=receipt, phase='attack_result')
            for effect in list(state['effects'].values()):
                if effect['status'] == 'active' and effect['target_id'] == aid and effect.get('recipe_key') in ('vicious_mockery', 'hidden'):
                    rule_effects.end(state, receipt, f, effect['effect_id'], 'next_attack_consumed' if effect['recipe_key'] == 'vicious_mockery' else 'hidden_attack', r['roll_ids']['attack'])
            f['step'] = 'sneak' if hit else 'finalize'
        if f['step'] == 'sneak':
            if _open(state, receipt, f, 'sneak', 'before_damage_roll', pack): return
            _weapon_packet(state, receipt, f, provider); f['step'] = 'damage_reactions'
        if f['step'] == 'damage_reactions':
            if _open(state, receipt, f, 'damage', 'before_hp_commit', pack): return
            packet = r['packets'][r['packet_index']]
            rule_effects.commit_packet(state, receipt, f, packet, provider, pack=pack)
            r['packet_index'] += 1
            if r['packet_index'] < len(r['packets']): continue
            if op == 'dissonant_whispers' and not r['save_success']:
                tid = f['intent']['target']['entity_ids'][0]
                if 'frightened' not in state['actors'][tid]['body']['condition_immunities']:
                    rule_effects.add(state, receipt, f, tid, 'dissonant_whispers', condition='frightened_frozen', parameters={},
                        expiry={'kind': 'turn_boundary', 'actor_id': tid, 'boundary': 'end', 'remaining_count': 2})
            elif op == 'vicious_mockery' and not r['save_success']:
                tid = f['intent']['target']['entity_ids'][0]
                if state['actors'][tid]['body']['hp'] > 0 and 'mockery_disadvantage' not in state['actors'][tid]['body']['condition_immunities']:
                    rule_effects.add(state, receipt, f, tid, 'vicious_mockery', condition='mockery_disadvantage', parameters={},
                        expiry={'kind': 'turn_boundary', 'actor_id': tid, 'boundary': 'end', 'remaining_count': 1})
            f['step'] = 'resolve' if op == 'move' else 'finalize'
        if f['step'] == 'finalize':
            if f['parent_frame_id'] is None: engine._finish_frame(state, receipt, f, pack)
            else: _finish_child(state, receipt, f, state['frames'][-2], pack)


def drive(state, receipt, pack, provider):
    from .selected_saves import PendingSave
    try: _drive(state, receipt, pack, provider)
    except PendingSave:
        need(state['combat']['phase'] == 'awaiting_reaction' and bool(receipt['pending_window_ids']),
             'COMMON_CONTINUATION', 'An actual post-roll window must own the suspended original frame')


def respond(state, response, pack, provider, *, authority='player'):
    from . import engine
    from .integrity import validate_state
    engine.verified(pack, physical=True); validate_state(state, pack); document(response, 'CommonReactionResponse')
    old = state['responses'].get(response['response_id'])
    if old is not None:
        need(exact(old['response'], response), 'REQUEST_REUSE', 'Original response cannot change')
        return {'state': deepcopy(state), 'events': [], 'receipt': deepcopy(state['receipts'][response['root_action_id']]), 'transaction': None, 'replayed': True}
    w = state['windows'].get(response['window_id'])
    need(w is not None and w['status'] == 'open' and response['expected_revision'] == state['revision'] and response['root_action_id'] == w['root_action_id'], 'RESPONSE_WINDOW', 'Actual current root window required')
    offered = next((x for x in w['responders'] if x['entity_id'] == response['responder_id']), None)
    need(offered is not None, 'RESPONSE_RESPONDER', 'Actor was not actually offered this response')
    seat = next(p['controller'] for p in state['combat']['participants'] if p['entity_id'] == response['responder_id'])
    need(authority == 'engine' or seat == 'player', 'AUTONOMOUS_SEAT', 'Player cannot answer the companion seat')
    option = next((o for o in offered['options'] if o['option_id'] == response['option_id']), None)
    prepared = None
    if response['decision'] == 'accept':
        need(option is not None and option['action_intent']['request_id'] == response['response_id'], 'RESPONSE_OPTION', 'Original offered option identity required')
        prepared = engine.preflight(state, option['action_intent'], pack, authority='engine', reaction=True)
        need(exact(prepared['context'], option['context']) and exact(prepared['prepared']['quote'], option['budget_quote']), 'RESPONSE_OPTION', 'Actual offered context/quote changed')
    else: need(response['decision'] == 'decline' and response['option_id'] is None and response['response_id'] == identity('common.decline', w['window_id']), 'RESPONSE_OPTION', 'Exact source window decline required')
    after = deepcopy(state); after['revision'] += 1; w = after['windows'][w['window_id']]; receipt = after['receipts'][w['root_action_id']]
    event = emit(after, receipt['action_id'], response['response_id'], {'type': 'reaction_responded', 'window_id': w['window_id'], 'response_id': response['response_id'], 'decision': response['decision']}, receipt=receipt, phase=w['trigger']['phase'])
    w.update(status='closed', selected_response=deepcopy(response), closed_event_id=event['event_id'])
    need(after['frames'] and after['frames'][-1]['frame_id'] == w['continuation_frame_id'], 'COMMON_CONTINUATION', 'Window belongs to the actual saved top frame')
    child_id = None
    if prepared is not None:
        child = engine.frame(option['action_intent'], prepared, receipt['action_id'], parent=after['frames'][-1], window_id=w['window_id'])
        child_id = child['action_id']; after['frames'].append(child); engine._pay(after, receipt, child, pack)
    after['responses'][response['response_id']] = make('CommonReactionResponseReceipt', response=response, status='completed', event_id=event['event_id'], child_action_id=child_id)
    receipt['pending_window_ids'] = []; after['combat']['phase'] = 'active_turn'
    drive(after, receipt, pack, provider)
    return finish_proposal(state, after, pack, response['response_id'], receipt, len(state['events']))
