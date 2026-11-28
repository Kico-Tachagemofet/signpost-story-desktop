"""Fixed-origin Cloud regions and one trigger ledger for both space strategies."""
from . import perception
from copy import deepcopy
from .contracts import need, closed, exact, identity, make, document
from .state import emit, roll
from . import areas, space, rule_effects


def active(state):
    return {rid: deepcopy(region) for rid, region in state['effect_regions'].items()
            if state['effects'][region['effect_instance_id']]['status'] == 'active'}


def at_seq(state, seq):
    running = set()
    for event in state['events'][:seq]:
        p = event['payload']
        if p['type'] == 'rule_effect_created': running.add(p['effect_id'])
        elif p['type']=='world_effect_imported' and identity('common.region',p['effect_id']) in state['effect_regions']:running.add(p['effect_id'])
        elif p['type'] == 'rule_effect_ended': running.discard(p['effect_id'])
    return {rid: deepcopy(region) for rid, region in state['effect_regions'].items() if region['effect_instance_id'] in running}


def bq_regions(regions):
    return [{'region_id': rid, 'effect_instance_id': value['effect_instance_id'], 'area': deepcopy(value['area_proof']['geometry']),
             'blocks_floor': True, 'terrain_cost_numerator': 1, 'terrain_cost_denominator': 1} for rid, value in sorted(regions.items())]


def create_cloud(state, receipt, frame, pack, provider):
    aid = frame['intent']['actor_id']; proof = frame['facts']['area']
    areas.require_proof(state, proof, pack)
    known_by = sorted(observer for observer in state['actors'] if perception.visible(state, observer, proof['anchor_id'], pack))
    old = state['actors'][aid]['body']['concentration_effect_id']
    if old is not None: rule_effects.end(state, receipt, frame, old, 'concentration_replaced')
    dice = str(4 + 2 * (frame['intent']['choices']['spell_slot']['level'] - 2)) + 'd4'
    effect_id = rule_effects.add(state, receipt, frame, aid, 'cloud_daggers', parameters={'area': deepcopy(proof), 'dice': dice, 'damage_type': 'slashing'}, concentration_owner_id=aid)
    state['actors'][aid]['body']['concentration_effect_id'] = effect_id
    rid = identity('common.region', effect_id)
    event = emit(state, receipt['action_id'], frame['intent']['request_id'], {'type': 'region_created', 'region_id': rid,
        'effect_id': effect_id, 'source_actor_id': aid, 'area_fingerprint': proof['proof_fingerprint']}, receipt=receipt, phase='effect_apply')
    state['effect_regions'][rid] = {'region_id': rid, 'effect_instance_id': effect_id, 'area_proof': deepcopy(proof),
                                  'known_by': known_by, 'created_event_id': event['event_id']}
    extended='world_spells_passives' in pack.source_material
    for target_id in proof['covered_entity_ids']:
        if not state['actors'][target_id]['body']['death']['dead'] and (extended or state['actors'][target_id]['body']['hp']>0):
            trigger(state, receipt, frame, rid, target_id, 'creation', None, pack, provider)


def trigger(state, receipt, frame, rid, target_id, kind, boundary_event_id, pack, provider):
    region = state['effect_regions'][rid]; effect = state['effects'][region['effect_instance_id']]
    if effect['status'] != 'active': return False
    need(kind in ('creation', 'enter', 'turn_start'), 'COMMON_REGION', 'Closed actual source trigger required')
    logical = boundary_event_id if kind == 'enter' else state['actors'][target_id]['projection']['budget']['turn_token'] if kind == 'turn_start' else effect['effect_id']
    trigger_id = identity('common.region_trigger', [rid, target_id, kind, logical])
    if trigger_id in state['region_triggers']: return False
    if kind != 'enter': need(target_id in areas.covered(state, region['area_proof'], pack), 'COMMON_REGION', 'Actual current body must be inside the fixed source region')
    else:
        boundary = next((e for e in state['events'] if e['event_id'] == boundary_event_id), None)
        need(boundary is not None and boundary['payload']['type'] == 'spatial_boundary_reached' and boundary['payload']['boundary_type'] == 'enter'
             and boundary['payload']['subject_id'] == rid and boundary['payload']['actor_id'] == target_id,
             'COMMON_REGION', 'Actual original path entry boundary required')
    state['region_triggers'].append(trigger_id)
    damage_id = identity('common.region_damage', trigger_id)
    emit(state, receipt['action_id'], frame['intent']['request_id'], {'type': 'region_triggered', 'trigger_id': trigger_id, 'region_id': rid,
        'effect_id': effect['effect_id'], 'source_actor_id': effect['source_actor_id'], 'target_id': target_id, 'trigger_kind': kind,
        'boundary_event_id': boundary_event_id, 'damage_id': damage_id, 'scene_revision': state['spatial']['revision']}, receipt=receipt, phase='region_trigger')
    result, ref = roll(state, receipt, frame, 'region_damage.' + trigger_id, {'method': 'dice', 'notations': [effect['parameters']['dice']]}, provider, phase='damage_roll')
    frame['resolution']['packets'].append(make('CommonDamagePacket', damage_id=damage_id, source_actor_id=effect['source_actor_id'], target_id=target_id,
        amount=result['total'], raw_amount=result['total'], damage_type='slashing', critical=False, source_roll_refs=[ref], attack_roll_ref=None,
        damage_scale={'numerator': 1, 'denominator': 1}, reductions=[], packet_binding={'type': 'region_trigger', 'ordinal': len(frame['resolution']['packets']),
            'trigger_id': trigger_id, 'region_id': rid, 'trigger_kind': kind, 'boundary_event_id': boundary_event_id, 'scene_revision': state['spatial']['revision']}))
    return True


def start_turn(state, receipt, frame, pack, provider):
    aid = frame['intent']['actor_id']
    need(state['pending_turn_hooks'] and state['pending_turn_hooks'][0] == aid, 'PENDING_TURN_HOOK', 'Actual pending personal start hook required')
    for rid in active(state):
        if aid in areas.covered(state, state['effect_regions'][rid]['area_proof'], pack): trigger(state, receipt, frame, rid, aid, 'turn_start', None, pack, provider)
    from .harpy import needs_forced_move
    if needs_forced_move(state,aid) and frame['intent']['definition_id']!='action.harpy.hook_finish':return
    state['pending_turn_hooks'].pop(0)
    emit(state, receipt['action_id'], frame['intent']['request_id'], {'type': 'turn_hooks_settled', 'actor_id': aid,
        'turn_token': state['actors'][aid]['projection']['budget']['turn_token']}, receipt=receipt, phase='turn_start_effects')


def damage_source(state, inp, packet, before_seq, pack):
    binding = packet['packet_binding']; region = state['effect_regions'].get(binding['region_id'])
    need(region is not None, 'COMMON_REGION', 'Actual source region required for damage')
    effect = state['effects'][region['effect_instance_id']]
    from .world_import import selected as imported_world
    world=imported_world(state);carried=world is not None and world.get('contract_version')=='common-world-begin-source/2' and effect['effect_id'] in world['effects']
    if carried:
        source=None;original=world['effects'][effect['effect_id']]
        dice=original['source_data']['parameters']['dice']
        need(original['status']=='active' and original['recipe_key']=='cloud_daggers' and binding['trigger_kind']!='creation',
             'COMMON_REGION','A carried Cloud keeps its paid source and is not created or damaged again on import')
    else:
        source = next(v for v in state['action_inputs'].values() if v['intent']['definition_id'] == effect['source_ref'] and v['intent']['actor_id'] == effect['source_actor_id']
                      and v['action_id'] == next(e['root_action_id'] for e in state['events'] if e['event_id'] == effect['applied_event_id']))
        dice = str(4 + 2 * (source['intent']['choices']['spell_slot']['level'] - 2)) + 'd4'
    need((carried or source['operation'] == 'cloud_daggers') and effect['recipe_key'] == 'cloud_daggers' and effect['parameters']['dice'] == dice,
         'COMMON_REGION', 'Only actual source Cloud dice may create this packet')
    events = [e for e in state['events'][:before_seq] if e['payload']['type'] == 'region_triggered' and e['payload']['trigger_id'] == binding['trigger_id']]
    need(len(events) == 1, 'COMMON_REGION', 'One actual logical source trigger required')
    event = events[0]; trigger = event['payload']
    need(event['root_action_id'] == inp['root_action_id'] and event['request_id'] == inp['intent']['request_id']
         and trigger['region_id'] == region['region_id'] and trigger['effect_id'] == effect['effect_id'] and trigger['damage_id'] == packet['damage_id']
         and trigger['source_actor_id'] == packet['source_actor_id'] == effect['source_actor_id']
         and trigger['target_id'] == packet['target_id'] and trigger['trigger_kind'] == binding['trigger_kind']
         and trigger['scene_revision'] == binding['scene_revision'], 'COMMON_REGION', 'Actual trigger/source/target binding differs')
    kind = binding['trigger_kind']; target = packet['target_id']
    if kind == 'creation':
        logical = effect['effect_id']
        need(inp['operation'] == 'cloud_daggers' and inp['action_id'] == source['action_id'] and target in region['area_proof']['covered_entity_ids'], 'COMMON_REGION', 'Creation damage belongs to the true cast coverage')
    elif kind == 'enter':
        logical = binding['boundary_event_id']
        boundary = next((e for e in state['events'][:event['seq']] if e['event_id'] == logical), None)
        need(inp['operation'] == 'move' and inp['intent']['actor_id'] == target and boundary is not None
             and boundary['payload']['type'] == 'spatial_boundary_reached' and boundary['payload']['boundary_type'] == 'enter'
             and boundary['payload']['subject_id'] == region['region_id'], 'COMMON_REGION', 'Actual original path entry required')
    else:
        need(kind == 'turn_start' and inp['operation'] == 'start_hooks' and inp['intent']['actor_id'] == target, 'COMMON_REGION', 'Actual target personal start hook required')
        logical = inp['intent']['turn_token']
    need(binding['trigger_id'] == identity('common.region_trigger', [region['region_id'], target, kind, logical])
         and packet['damage_id'] == identity('common.region_damage', binding['trigger_id']), 'COMMON_REGION', 'Actual stable source trigger identity required')
    if kind != 'enter':
        basis = {**state, 'spatial': space.historical(state['spatial'], binding['scene_revision'], pack)}
        need(target in areas.covered(basis, region['area_proof'], pack), 'COMMON_REGION', 'Current target body must intersect the fixed cast origin')
    fact = state['random_facts'][packet['source_roll_refs'][0]]
    need(fact['action_id'] == inp['action_id'] and fact['key'] == 'region_damage.' + binding['trigger_id']
         and exact(fact['spec'], {'method': 'dice', 'notations': [dice]}) and packet['attack_roll_ref'] is None and packet['critical'] is False,
         'COMMON_REGION', 'Actual source Cloud roll required, without invented attack/save')
    return {'dice': dice, 'attack_modifier': 0, 'damage_modifier': 0, 'damage_type': 'slashing', 'reach_u': 0, 'on_hit': None, 'disadvantage': False}, {'numerator': 1, 'denominator': 1}


def validate(state, pack, events, bodies):
    expected_triggers = [e['payload']['trigger_id'] for e in state['events'] if e['payload']['type'] == 'region_triggered']
    need(len(expected_triggers) == len(set(expected_triggers)) and exact(state['region_triggers'], expected_triggers), 'COMMON_REGION', 'Actual region ledger must equal unique trigger events')
    for rid, value in state['effect_regions'].items():
        closed(value, {'region_id', 'effect_instance_id', 'area_proof', 'known_by', 'created_event_id'}, 'COMMON_REGION')
        effect = state['effects'].get(value['effect_instance_id']); created = events.get(value['created_event_id'])
        if created is not None and created['payload']['type']=='world_effect_imported':
            from .world_import import selected as imported_world,effect as imported_effect
            origin=imported_world(state);initial=imported_effect(origin,value['effect_instance_id'],created['event_id'])
            need(origin['contract_version']=='common-world-begin-source/2'
                 and rid==identity('common.region',value['effect_instance_id']) and initial.get('recipe_key')=='cloud_daggers'
                 and exact(value['area_proof'],initial['parameters']['area'])
                 and initial['parameters'].get('world_scene_instance_id')==origin['scene_source']['scene']['instance_id'],
                 'COMMON_REGION','A carried region must retain the real paid world cast and fixed current-scene origin')
            proof=value['area_proof'];basis={**state,'spatial':space.historical(state['spatial'],1,pack),'actors':state['actor_origins']}
            from . import MAP_PROFILE
            if basis['spatial']['profile_id']==MAP_PROFILE:
                retained=origin['scene_source']['scene'].get('retained_map_spatial')
                need(retained is not None and proof['origin']['kind']=='layered_supported_origin'
                    and proof['profile_id']==MAP_PROFILE
                    and retained['authority']['geometry_fingerprint']==basis['spatial']['authority']['geometry_fingerprint'],
                    'COMMON_REGION','Imported map Cloud keeps its actual fixed geometry and current-scene source')
            else:need(proof['origin']['route_id']==basis['spatial']['authority']['route']['route_id'],
                'COMMON_REGION','Imported Cloud must retain its actual source route')
            need(exact(value['known_by'],sorted(observer for observer in state['actors'] if perception.visible(basis,observer,proof['anchor_id'],pack))),
                 'COMMON_REGION','Imported Cloud observations use the same actual current origin')
            continue
        need(rid == value['region_id'] == identity('common.region', value['effect_instance_id']) and effect is not None and effect.get('recipe_key') == 'cloud_daggers'
             and created is not None and created['payload']['type'] == 'region_created' and created['payload']['effect_id'] == effect['effect_id']
             and created['payload']['area_fingerprint'] == value['area_proof']['proof_fingerprint']
             and exact(value['area_proof'], effect['parameters']['area']), 'COMMON_REGION', 'Actual fixed-origin source region required')
        proof = value['area_proof']
        source = next(inp for inp in state['action_inputs'].values() if inp['action_id'] == created['root_action_id'])
        row = next(row for row in state['budget_history'] if row['operation'] == 'settle' and row['input']['intent']['request_id'] == source['intent']['request_id'] and row['input']['stage'] == 'cost_commit')
        basis = {**state, 'spatial': space.historical(state['spatial'], proof['scene_revision'], pack),
                 'actors': {aid: {**state['actor_origins'][aid], 'body': body} for aid, body in bodies[row['at_event_seq']].items()}}
        basis=perception.at_seq(basis,row['at_event_seq'])
        areas.require_proof(basis, proof, pack)
        expected_known = sorted(observer for observer in state['actors'] if perception.visible(basis, observer, proof['anchor_id'], pack))
        need(exact(expected_known, value['known_by']), 'COMMON_REGION', 'Actual source observed region membership required')
    pending = []
    for event in state['events']:
        p = event['payload']
        if p['type'] == 'turn_started':
            from .selected_abilities import enabled
            from .survival import needs_death_save
            actor = {**state['actor_origins'][p['actor_id']], 'body': bodies[event['seq']][p['actor_id']]}
            from .selected_abilities import effects_at
            charmed=any(row['status']=='active' and row.get('recipe_key')=='harpy_charmed' and row['target_id']==p['actor_id'] for row in effects_at(state,event['seq']).values())
            if at_seq(state, event['seq']) or charmed or enabled(pack) and needs_death_save(actor): pending.append(p['actor_id'])
        elif p['type'] == 'turn_hooks_settled':
            need(pending and pending[0] == p['actor_id'], 'PENDING_TURN_HOOK', 'Actual personal turn hook can settle once')
            pending.pop(0)
    need(exact(pending, state['pending_turn_hooks']), 'PENDING_TURN_HOOK', 'Saved personal hook queue differs from actual source timeline')


def public(state, observer_id, pack):
    observed = set(perception.ids(state, observer_id, pack)); rows = []
    for rid, value in active(state).items():
        if observer_id not in value['known_by']: continue
        proof = value['area_proof']
        rows.append({'region_id': rid, 'name': '匕首之云', 'shape': 'circle', 'dimensions': deepcopy(proof['dimensions']),
            'known_covered_entity_ids': [aid for aid in areas.covered(state, proof, pack) if aid in observed]})
    return rows
