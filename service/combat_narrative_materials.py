"""Read-only, observer-scoped additions to settled combat narration."""
from copy import deepcopy


SCHEMA = 'combat-narrative-materials/1'


def _input(state, event):
    request_id = event['request_id']
    action_id = event['payload'].get('action_id')
    if action_id in state['action_inputs']:
        return state['action_inputs'][action_id]
    return next((row for row in state['action_inputs'].values()
                 if row['intent']['request_id'] == request_id), None)


def _weapon(state, pack, actor_id, instance_id):
    actor = state['actors'].get(actor_id) or {}
    item = next((row for row in actor.get('body', {}).get('equipment', [])
                 if row['instance_id'] == instance_id), None)
    if item is None: return None
    if item.get('kind') == 'weapon':
        from .combat_runtime import weapons
        return {'instance_id': instance_id, 'name': weapons.facts(pack, item['source_pointer'])['name']}
    return {'instance_id': instance_id, 'name': '天生攻击'}


def _host_bounds(events, state, span, combat_id):
    """Map the two actual boundary events to their durable Host commits."""
    starts = [e for e in events if e['type'] == 'combat.runtime'
              and e.get('payload', {}).get('kind') == 'combat_start'
              and e['payload'].get('combat_id') == combat_id]
    if not starts: return None
    start = starts[-1]['seq']
    raw = [e for e in state['events'] if span['first_seq'] <= e['seq'] <= span['last_seq']]
    if not raw: return None
    def matches(boundary):
        return [e['seq'] for e in events if e['type'] == 'combat.runtime' and e['seq'] >= start
                and (e.get('request_id') == boundary['request_id']
                     or e.get('payload', {}).get('action_id') == boundary['root_action_id'])]
    first, last = matches(raw[0]), matches(raw[-1])
    if not first or not last: return None
    return max(start, min(first)), max(last)


def _communications(session, record, public, binding):
    state = record['state']; events = list(session.effective_view())
    bounds = _host_bounds(events, state, binding['event_range'], record['combat_id'])
    if bounds is None: return []
    names = {p['entity_id']: p['name'] for p in public['participants']}
    observer = names.get(public['observer_id'])
    row = (session.state.get('runtime_intents') or {}).get('combats', {}).get(record['combat_id']) or {}
    generations = row.get('generations') or {}
    by_id = {e['event_id']: e for e in events}
    result = []
    for event in events:
        if not bounds[0] < event['seq'] <= bounds[1]: continue
        payload = event.get('payload') or {}
        value = payload.get('text')
        if not isinstance(value, str) or not value: continue
        actor_id, actor_name, known_by = None, None, payload.get('known_by')
        if event['type'] == 'player.action':
            request = payload.get('runtime_request') or payload.get('runtime_window_material') or {}
            if request.get('combat_id') != record['combat_id']: continue
            if request.get('round') is not None and request['round'] != binding['round']: continue
            actor_name = payload.get('actor') or observer
            actor_id = next((aid for aid, name in names.items() if name == actor_name), None)
            if actor_id is None: continue
            known_by = known_by if isinstance(known_by, list) else [actor_name, payload.get('addressed_to')]
        elif event['type'] == 'npc.line':
            generation = generations.get(payload.get('companion_generation_id'))
            if generation is None: continue
            round_number = (generation.get('guard') or {}).get('round')
            if round_number is None: round_number = (generation.get('plan') or {}).get('valid_through_round')
            if round_number != binding['round']: continue
            actor_id = row.get('actor_id'); actor_name = names.get(actor_id)
            if actor_name is None: continue
            source = by_id.get(payload.get('source_request_id'))
            if source is None: continue
        else:
            continue
        if not isinstance(known_by, list) or observer not in known_by: continue
        item = {'event_id': event['event_id'], 'seq': event['seq'], 'host_seq': event['seq'],
                'seq_domain': 'host', 'combat_id': record['combat_id'], 'round': binding['round'],
                'host_interval': {'first_seq': bounds[0], 'last_seq': bounds[1]}, 'type': event['type'],
                'actor_id': actor_id, 'actor_name': actor_name, 'text': value,
                'source_request_id': event.get('request_id'),
                'known_by': [name for name in known_by if name in names.values()]}
        if payload.get('source_request_id'): item['reply_to_event_id'] = payload['source_request_id']
        result.append(item)
    result.sort(key=lambda item: item['host_seq'])
    return result


def build_materials(session, record, pack, public, binding):
    """Only witnessed events in this settled span and actually spoken words."""
    result = {'schema': SCHEMA, 'facts': [], 'communications': []}
    state = record['state']; span = binding['event_range']
    if binding['combat_id'] != record['combat_id'] or public['combat_id'] != record['combat_id']:
        return result
    names = {p['entity_id']: p['name'] for p in public['participants']}
    public_rows = {row['seq']: row for row in public['mechanical_log'] if 'seq' in row}
    raw = [e for e in state['events'] if span['first_seq'] <= e['seq'] <= span['last_seq']
           and e['seq'] in public_rows]
    def add(event, payload):
        result['facts'].append({'event_id': event['event_id'], 'seq': event['seq'],
            'seq_domain': 'runtime', 'type': 'combat.runtime.fact', 'payload': payload})
    movement = {}
    for event in raw:
        payload = event['payload']; kind = payload['type']
        inp = _input(state, event)
        if kind == 'attack_resolved' and inp is not None:
            intent = inp['intent']; actor = payload['actor_id']; target = payload['target_id']
            if actor not in names or target not in names: continue
            weapon = _weapon(state, pack, actor, intent['choices'].get('weapon_instance_id'))
            if weapon is None: continue
            add(event, {'type': 'executed_weapon_action', 'actor_id': actor, 'actor_name': names[actor],
                'action_id': inp['action_id'], 'action_name': pack.definition(intent['definition_id'])['display_name'],
                'weapon_instance_id': weapon['instance_id'], 'weapon_name': weapon['name'],
                'hand': 'offhand' if 'offhand' in intent['definition_id'] else 'main',
                'target_id': target, 'target_name': names[target],
                'hit': payload['hit'], 'critical': payload['critical']})
        elif kind == 'movement_segment' and inp is not None:
            movement[payload['action_id']] = (event, inp)
        elif kind == 'damage_modified' and payload['target_id'] in names:
            did = payload['reason_ability_id']
            if did not in pack.definitions: continue
            add(event, {'type': 'named_reaction_effect', 'target_id': payload['target_id'],
                'target_name': names[payload['target_id']], 'reaction_name': pack.definition(did)['display_name'],
                'damage_before': payload['damage_before'], 'damage_after': payload['damage_after']})
    for event, inp in movement.values():
        payload = event['payload']; intent = inp['intent']; actor = intent['actor_id']
        targets = intent.get('target', {}).get('entity_ids') or []
        if actor not in names or any(target not in names for target in targets): continue
        move = intent.get('movement') or {}
        add(event, {'type': 'executed_movement', 'actor_id': actor, 'actor_name': names[actor],
            'action_id': inp['action_id'], 'action_name': pack.definition(intent['definition_id'])['display_name'],
            'target_ids': deepcopy(targets), 'target_names': [names[target] for target in targets],
            'requested_direction': move.get('direction'), 'requested_displacement_u': move.get('displacement_u'),
            'actual_distance_u': payload['distance_u'], 'distance_semantics': 'action_cumulative',
            'movement_spent_u': payload['movement_spent_u'], 'units_per_ft': 1000})
    by_id = {e['event_id']: e for e in raw}
    for receipt in state['responses'].values():
        response = receipt['response']; actor = response['responder_id']
        window = state['windows'][response['window_id']]
        closed = by_id.get(window.get('closed_event_id'))
        if receipt['status'] != 'completed' or actor not in names or closed is None: continue
        if response['decision'] != 'accept': continue
        responder = next((row for row in window['responders'] if row['entity_id'] == actor), None)
        option = next((row for row in (responder or {}).get('options', []) if row['option_id'] == response['option_id']), None)
        if option is None: continue
        targets = option['action_intent'].get('target', {}).get('entity_ids') or []
        subject = window['trigger'].get('subject_id')
        if any(target not in names for target in targets) or subject is not None and subject not in names: continue
        add(closed, {'type': 'completed_reaction_choice', 'actor_id': actor, 'actor_name': names[actor],
            'reaction_name': pack.definition(option['definition_id'])['display_name'], 'decision': 'accept',
            'target_names': [names[target] for target in targets], 'trigger_subject_name': names.get(subject),
            'outcome_source': 'separate_settled_events'})
    result['facts'].sort(key=lambda item: item['seq'])
    result['communications'] = _communications(session, record, public, binding)
    return result
