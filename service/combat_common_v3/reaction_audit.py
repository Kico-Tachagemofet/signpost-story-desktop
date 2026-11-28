"""Actual trigger, ownership and saved-stage checks for source responses."""
from . import perception
from .contracts import need, exact, document
from . import space, actors, capability_rules as rules, rule_audit


def state_at(state, pack, bodies, seq, revision):
    from .selected_abilities import effects_at
    return {**perception.at_seq(state,seq), 'spatial': space.historical(state['spatial'], revision, pack),
            'effects': effects_at(state, seq),
            'actors': {aid: {**state['actor_origins'][aid], 'body': body} for aid, body in bodies[seq].items()}}


def option(state, window, responder, value, opened, bodies, pack):
    kind = window['trigger']['kind']; intent = value['action_intent']; aid = responder['entity_id']; did = value['definition_id']
    need(intent['actor_id'] == aid and value['uses_reaction_resource'] is (did not in ('action.sneak_attack','action.bardic_use')), 'COMMON_WINDOW', 'Owned source response/resource kind required')
    parent = next((v for v in state['action_inputs'].values() if v['frame_id'] == window['continuation_frame_id']), None)
    need(parent is not None and parent['root_action_id'] == window['root_action_id'], 'COMMON_WINDOW', 'Actual parent input for source window required')
    before = state_at(state, pack, bodies, opened['seq'], intent['scene_revision'])
    actor = before['actors'][aid]; source = parent['intent']['actor_id']; tid = parent['intent']['target'].get('entity_ids', [source])[0]
    need(did == 'action.bardic_use' or not set(actor['body']['conditions']) & {'incapacitated', 'paralyzed', 'unconscious', 'stunned'} and actor['body']['hp'] > 0,
         'COMMON_WINDOW', 'Actual eligible source responder required')
    if did == 'action.bardic_use':
        from .selected_abilities import preflight
        need(kind in ('bardic_attack','bardic_save') and window['trigger']['subject_id'] == aid,
             'COMMON_WINDOW', 'Bardic use belongs to the actual recipient roll')
        expected = preflight(before,intent,'bardic_use',pack,reaction=True)
        need(exact(expected,value['facts']) and not actor['body']['death']['dead'], 'COMMON_WINDOW', 'Actual recipient token source required')
        candidates = [f for f in state['random_facts'].values() if f['action_id'] == parent['action_id']
            and f['outcome']['method'] == 'd20' and next(e['seq'] for e in state['events'] if e['event_id'] == f['event_id']) < opened['seq']]
        need(candidates and (kind != 'bardic_attack' or aid == source and any(f['key'] == 'attack' for f in candidates)),
             'COMMON_WINDOW', 'A real preceding numerical roll is required before offering its token')
    elif kind == 'opportunity':
        expected = 'action.opportunity.jiaobei' if actor['projection']['attack_roll_method'] == 'jiaobei' else 'action.opportunity'
        need(did == expected and parent['operation'] in ('move','jump') and intent['target']['entity_ids'] == [source], 'COMMON_WINDOW', 'Actual opportunity method/target required')
        weapon = actors.weapon(actor, intent['choices']['weapon_instance_id'], pack)
        expected_facts={'weapon':weapon}
        from .world_passives import enabled,attack_reasons
        if enabled(pack):expected_facts['attack_reasons']=attack_reasons(before,aid,source,weapon,pack)
        need(exact(value['facts'], expected_facts) and perception.range_result(before, aid, source, weapon['reach_u'], pack)['within_range'], 'COMMON_WINDOW', 'Actual source threat reach required')
    elif did == 'action.cutting_words':
        body = before['actors'][source]['body']
        need(kind in ('attack', 'damage', 'check') and aid != source and 'cutting_words' in actor['projection']['capabilities']
             and 'deafened' not in body['conditions'] and 'charmed' not in body['condition_immunities']
             and perception.visible(before, aid, source, pack), 'COMMON_WINDOW', 'Actual audible/visible CW source required')
        reach = perception.range_result(before, aid, source, 60000, pack)
        need(reach['within_range'] and reach['clear'] and intent['target']['entity_ids'] == [source] and value['facts'] == {}, 'COMMON_WINDOW', 'CW actual source target/effect line required')
        if kind == 'attack': need(rule_audit.fact(state, parent['action_id'], 'attack')['outcome']['method'] == 'd20', 'COMMON_WINDOW', 'CW cannot alter source cup hit probability')
        if kind == 'check': need(parent['operation'] == 'investigate_illusion' and rule_audit.fact(state, parent['action_id'], 'illusion_investigation')['outcome']['method'] == 'd20',
                                  'COMMON_WINDOW', 'CW only reduces an actual numerical source check')
    elif did == 'action.uncanny_dodge':
        need(kind == 'damage' and aid == tid and parent['operation'] in ('attack', 'opportunity','offhand')
             and 'uncanny_dodge' in actor['projection']['capabilities'] and intent['target']['entity_ids'] == [aid]
             and perception.visible(before, aid, source, pack) and value['facts'] == {}, 'COMMON_WINDOW', 'Actual visible attack on this UD victim required')
    else:
        need(did == 'action.sneak_attack' and kind == 'sneak' and aid == source and value['facts'] == {}, 'COMMON_WINDOW', 'Only actual source Sneak window admitted')
        w = actors.attack_facts(before, aid, tid, parent['intent']['choices']['weapon_instance_id'], pack, operation=parent['operation'],require_ammunition=False)
        selection = rules.attack_selection(before, aid, tid, w,pack)
        frame = {'intent': parent['intent'], 'facts': {'weapon': w}, 'resolution': {'attack_selection': selection}}
        need(intent['target']['entity_ids'] == [aid] and rules.sneak_eligible(before, frame, pack), 'COMMON_WINDOW', 'Actual finesse/ally/advantage Sneak eligibility required')
    return parent


def pending_packet(state, inp, packet, before_seq, current, pack):
    document(packet, 'CommonDamagePacket')
    if packet['packet_binding']['type']=='region_trigger':
        from .regions import damage_source
        damage_source(state,inp,packet,before_seq,pack)
        fact=state['random_facts'][packet['source_roll_refs'][0]]
        need(packet['raw_amount']==fact['outcome']['total'] and packet['critical'] is False and packet['attack_roll_ref'] is None,
             'COMMON_CONTINUATION','The pending regional HP/save tail retains its actual Cloud roll')
        rule_audit.reaction_amount(state,packet,packet['raw_amount'],before_seq)
        return
    if inp['operation'] in ('attack', 'opportunity','offhand'):
        attack_ref = next(ref for ref, f in state['random_facts'].items() if f['action_id'] == inp['action_id'] and f['key'] == 'attack')
        attack = next((e['payload'] for e in state['events'][:before_seq] if e['payload']['type'] == 'attack_resolved' and e['payload']['attack_roll_ref'] == attack_ref), None)
        need(attack is not None and attack['hit'], 'COMMON_CONTINUATION', 'Pending damage needs its actual hit')
        w = inp['facts']['weapon']
        bonus, extras = rule_audit.sneak(state, inp['action_id'], attack['critical'], before_seq)
        outcome = state['random_facts'][attack_ref]['outcome']
        scale = outcome['damage_scale'] if outcome['method'] == 'jiaobei' else {'numerator': 1, 'denominator': 1}
        critical = attack['critical']
    else:
        w, scale = rule_audit.spell_damage(state, inp, current); bonus, extras, attack_ref, critical = 0, [], None, False
    fact = rule_audit.fact(state, inp['action_id'], 'damage')
    ref = next(k for k, v in state['random_facts'].items() if v is fact)
    from .effects import damage_notation
    raw = max(0, fact['outcome']['total'] + w['damage_modifier'] + bonus)
    need(exact(fact['spec'], {'method': 'dice', 'notations': [damage_notation(w['dice'], critical)]})
         and packet['raw_amount'] == raw and packet['source_actor_id'] == inp['intent']['actor_id']
         and packet['target_id'] in inp['intent']['target']['entity_ids'] and packet['damage_type'] == w['damage_type']
         and packet['attack_roll_ref'] == attack_ref and packet['critical'] is critical
         and exact(packet['damage_scale'], scale) and exact(packet['source_roll_refs'], [ref, *extras]), 'COMMON_CONTINUATION', 'Pending packet must derive from actual source stage facts')
    rule_audit.reaction_amount(state, packet, raw * scale['numerator'] // scale['denominator'], before_seq)


def pending_frame(state, frame, bodies, pack):
    document(frame, 'CommonActionFrame')
    inp = state['action_inputs'][frame['action_id']]; r = frame['resolution']
    expected_rolls = {f['key']: ref for ref, f in state['random_facts'].items() if f['action_id'] == frame['action_id']}
    need(exact(r['roll_ids'], expected_rolls), 'COMMON_CONTINUATION', 'Saved stage roll map must equal actual source facts')
    if frame['operation'] in ('move','jump'):
        row = state['spatial']['movement_records'].get(frame['intent']['request_id'])
        need(row is not None and row['status'] == 'pending' and exact(row['cursor'], frame['cursor']), 'COMMON_CONTINUATION', 'Actual pending spatial prefix required')
        if 'pending_save' not in r: return
    need(frame['step'] in ('attack_reactions', 'check_reactions', 'sneak', 'damage_reactions') or 'pending_save' in r and frame['step'] == 'resolve', 'COMMON_CONTINUATION', 'Only an actually offered saved stage can be pending')
    if 'pending_save' in r:
        saved = r['pending_save']; raw = state['random_facts'].get(saved['roll_ref'])
        need(raw is not None and raw['action_id'] == frame['action_id'] and raw['outcome']['method'] == 'd20'
             and saved['target_id'] in state['actors'], 'COMMON_CONTINUATION', 'Pending save retains the original parent die and actual target')
    if frame['operation'] in ('attack', 'opportunity','offhand'):
        need(exact(r['attack_result'], rule_audit.fact(state, frame['action_id'], 'attack')['outcome']), 'COMMON_CONTINUATION', 'Saved attack stage result differs')
    need(r['check_adjustment'] == rule_audit.attack_adjustment(state, frame['action_id'], len(state['events']) + 1), 'COMMON_CONTINUATION', 'Saved CW adjustment differs')
    extra, refs = rule_audit.sneak(state, frame['action_id'], r['critical'], len(state['events']) + 1)
    need(r['extra_damage'] == extra and exact(r['extra_roll_refs'], refs), 'COMMON_CONTINUATION', 'Saved Sneak stage differs from real child')
    committed = [v for v in state['damage_resolutions'] if v['action_id'] == frame['action_id']]
    partially_settled = 'pending_save' in r and frame['step'] == 'damage_reactions' and r['packet_index'] < len(r['packets']) \
        and any(row['damage_id'] == r['packets'][r['packet_index']]['damage_id'] for row in committed)
    need(r['packet_index'] == len(committed) - int(partially_settled), 'COMMON_CONTINUATION', 'Saved packet cursor must equal actual HP commits or its post-HP save continuation')
    for packet in r['packets']: pending_packet(state, inp, packet, len(state['events']) + 1, bodies[-1], pack)
