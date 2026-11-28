"""Current selected abilities over the existing budget/effect/space owners."""
from copy import deepcopy

from service.combat_rules.validator import fingerprint
from service.combat_runtime import weapons
from .contracts import need, exact, identity, make


ACTION_OPERATIONS = {
    'action.bardic_inspiration': 'bardic_grant', 'action.bardic_use': 'bardic_use',
    'action.bardic_roll': 'bardic_roll',
    'action.dash.main': 'dash', 'action.dash.bonus': 'dash',
    'action.disengage.main': 'disengage', 'action.disengage.bonus': 'disengage',
    'action.hide.main': 'hide', 'action.hide.bonus': 'hide',
    'action.equip.free': 'equip', 'action.equip.main': 'equip',
    'action.offhand': 'offhand', 'action.offhand.jiaobei': 'offhand',
    'action.jump': 'jump',
}
WORLD_SOURCE_KEYS = {'bardic_grant': 'action.bardic_inspiration', 'song_of_rest': 'action.song_of_rest',
                     'equip': 'action.equip', 'bardic_roll': 'action.bardic_roll'}
LR_RECIPES = {'bardic_inspiration', 'song_of_rest_used'}


def enabled(pack):
    return 'selected_abilities' in pack.source_material


def class_level(actor, name):
    return sum(row['level'] for row in actor['source']['profile'].get('classes', []) if row['class_id'] == name)


def compile_definitions(legacy):
    """Fixed built-in actions; source JSON cannot name executable code."""
    definitions, policies = {}, {}
    def adopt(did, base, name, operation, *, self_target=False, costs=None, reaction=False):
        d = deepcopy(legacy.definition(base)); d.pop('rules', None)
        d.update(definition_id=did, display_name=name, timing=['reaction'] if reaction else ['own_turn'],
                 checks=[], precondition_rule_ids=[], costs=[],
                 tags=['weapon_attack', 'offhand'] if operation == 'offhand' else ['movement'] if operation == 'dash' else [])
        if self_target: d['target'] = {'selection': 'self', 'min_targets': 0, 'max_targets': 0, 'area_shapes': [], 'spatial_rule_ids': []}
        if costs is not None: d['cost_templates'] = deepcopy(costs)
        d['status'].update(entry='available', definition='defined', resolver='implemented', verification='isolated')
        d['effects'] = [{'effect_id': 'common.' + operation, 'resolver_id': 'common.' + operation + '.v2',
                         'lifetime_rule_id': 'runtime.lifetime.v1', 'end_rule_ids': ['runtime.end.v1']}]
        d['sources'].append({'source_id':'source.common.selected_abilities','kind':'data_correction',
            'reference':'service/combat_common_v3/data/sources/selected-abilities.json','observed_on':'2026-10-28',
            'adopted_revision':'root.selected-abilities.20261028','acceptance_case_ids':[did],
            'difference_summary':'Explicit current selected-ability adoption; inherited budget templates retain their original source.'})
        p = deepcopy(legacy.policy(base))
        p.update(operation='dash' if operation == 'dash' else 'simple_interaction' if did == 'action.equip.free'
                 else 'additional_interaction' if did == 'action.equip.main' else 'spend',
                 required_capability='cunning_action' if did.endswith('.bonus') and operation in ('dash', 'disengage', 'hide') else None,
                 first_attack=False, minimum_slot=0, known_spell_required=False)
        definitions[did], policies[did] = d, p
    bonus = deepcopy(legacy.definition('action.dash.bonus')['cost_templates'][0])
    pool = deepcopy(legacy.definition('action.cutting_words')['cost_templates'][1]); pool['resource_selector']['choice_index'] = 1
    adopt('action.bardic_inspiration', 'action.cutting_words', '吟游激励', 'bardic_grant', costs=[bonus, pool])
    policies['action.bardic_inspiration']['class_pool'] = ['class.Bard', 'bardic_inspiration']
    adopt('action.bardic_use', 'action.end_turn', '使用已获激励', 'bardic_use', costs=[], reaction=True, self_target=True)
    adopt('action.bardic_roll', 'action.end_turn', '检定激励开关', 'bardic_roll', costs=[], self_target=True)
    for action, title in (('dash', '疾走'), ('disengage', '撤离'), ('hide', '躲藏')):
        for mode in ('main', 'bonus'):
            base = 'action.dash.' + mode if action == 'dash' else 'action.disengage.' + mode
            adopt('action.' + action + '.' + mode, base, ('灵巧动作：' if mode == 'bonus' else '') + title, action, self_target=True)
    for mode, base in (('free', 'action.interact.free'), ('main', 'action.interact.main')):
        adopt('action.equip.' + mode, base, '换持装备', 'equip', self_target=True)
    for suffix in ('', '.jiaobei'):
        adopt('action.offhand' + suffix, 'action.offhand' + suffix, '副手攻击', 'offhand')
        definitions['action.offhand' + suffix]['checks'] = deepcopy(legacy.definition('action.offhand' + suffix)['checks'])
    adopt('action.jump','action.jump','跳跃','jump')
    definitions['action.jump']['target'].update(selection='entities',min_targets=1,max_targets=1)
    definitions['action.jump']['tags'] = ['movement','jump']
    return definitions, policies, dict(ACTION_OPERATIONS)


def active_effect(state, actor_id, recipe):
    rows = [row for row in state.get('effects', {}).values() if row['status'] == 'active'
            and row['target_id'] == actor_id and row.get('recipe_key') == recipe]
    need(len(rows) <= 1, 'SELECTED_EFFECT_STACK', 'One active source per selected ability and recipient')
    return rows[0] if rows else None


def token(state, actor_id):
    return active_effect(state, actor_id, 'bardic_inspiration')


def roll_enabled(state, actor_id):
    setting = active_effect(state, actor_id, 'bardic_roll_setting')
    return bool(setting and setting['parameters']['enabled'])


def equipment_facts(actor, pack):
    rows = []
    for entry in actor['body']['equipment']:
        if entry.get('kind') != 'weapon': continue
        facts = weapons.facts(pack, entry['source_pointer'])
        band = facts['ammunition']
        rows.append({'instance_id': entry['instance_id'], 'name': facts['name'], 'equipped': entry['equipped'],
            'grip': entry.get('grip', 'one_handed'), 'ranged': bool(facts['ammunition']), 'light': facts['light'],
            'two_handed': facts['two_handed'], 'ammunition_policy': entry.get('ammunition_policy'),
            'ammunition_remaining': entry.get('ammunition_remaining'),
            'reach_u': facts['reach_u'],
            'executable_attack_mode': 'ranged' if band else 'melee',
            'supported_attack_modes': ['ranged'] if band else ['melee'],
            'ranged_source': deepcopy(band),
            'thrown_source': ({**deepcopy(facts['thrown']), 'executable': False,
                'reason': '当前attack命令没有投掷执行模式。'} if facts['thrown'] else None),
            'normal_range_u': band['normal_u'] if band else facts['reach_u'],
            'long_range_u': band['long_u'] if band else facts['reach_u']})
    return rows


def equip_selection(actor, ids, pack):
    need(type(ids) is list and 1 <= len(ids) <= 2 and len(ids) == len(set(ids))
         and all(type(value) is str for value in ids), 'EQUIPMENT_SELECTION', 'Select one actual weapon or two actual light weapons')
    rows = [row for row in equipment_facts(actor, pack) if row['instance_id'] in ids]
    need(len(rows) == len(ids), 'EQUIPMENT_SELECTION', 'The selected weapon is not actually carried')
    if len(rows) == 2:
        need(all(row['light'] and not row['ranged'] and not row['two_handed'] and row['grip'] == 'one_handed' for row in rows),
             'EQUIPMENT_HANDS', 'Dual wield requires two actually carried light one-handed weapons')
    need(sorted(row['instance_id'] for row in equipment_facts(actor, pack) if row['equipped']) != sorted(ids),
         'EQUIPMENT_UNCHANGED', 'Those weapons are already equipped')
    return sorted(ids)


def grant_facts(state, actor_id, target_id, pack):
    from . import perception, effects
    actor = state['actors'][actor_id]
    need(class_level(actor, 'Bard') >= 1, 'CAPABILITY_REQUIRED', 'Actual Bard source required')
    need(target_id in state['actors'] and target_id != actor_id, 'BARDIC_TARGET', 'Bardic Inspiration requires another actual ally')
    factions = {p['entity_id']: p['faction_id'] for p in state['combat']['participants']}
    need(factions.get(actor_id) == factions.get(target_id), 'BARDIC_TARGET', 'Recipient must belong to the actual allied faction')
    need(not effects.incapacitated(actor) and 'silenced' not in actor['body']['conditions']
         and 'deafened' not in state['actors'][target_id]['body']['conditions']
         and not state['actors'][target_id]['body']['death']['dead'], 'BARDIC_VERBAL', 'Actual giver speech and recipient hearing are required')
    need(token(state, target_id) is None, 'BARDIC_ALREADY_GRANTED', 'This recipient already holds actual Inspiration')
    reach = perception.range_result(state, actor_id, target_id, 60000, pack)
    need(reach['within_range'] and reach['clear'] and target_id in perception.ids(state, actor_id, pack),
         'OUT_OF_RANGE', 'Recipient needs actual observed range and effect line')
    level = class_level(actor, 'Bard'); die = 6 if level < 5 else 8 if level < 10 else 10 if level < 15 else 12
    return {'actor_id': actor_id, 'target_id': target_id, 'die_sides': die, 'range': reach,
            'adoption_id': pack.source_material['selected_abilities']['adoption_id']}


def material(state, pack, actor_id):
    actor = state['actors'][actor_id]; inspiration = token(state, actor_id)
    pool = next((g for g in actor['projection']['budget']['grants'] if g['kind'] == 'class_resource'
                 and g['resource']['resource_id'] == 'bardic_inspiration'), None)
    bard = class_level(actor, 'Bard'); die = 6 if bard < 5 else 8 if bard < 10 else 10 if bard < 15 else 12
    features = []
    for did, operation in ACTION_OPERATIONS.items():
        if did not in pack._data('operations.json'): continue
        if operation == 'bardic_grant' and not bard: continue
        if did.endswith('.bonus') and class_level(actor, 'Rogue') < 2: continue
        if operation == 'bardic_use' and inspiration is None: continue
        features.append({'definition_id': did, 'action': 'attack' if operation == 'offhand' else operation, 'available': True, 'trigger_only': operation == 'bardic_use'})
    result={'actor_id': actor_id,
        'bardic_pool': {'remaining': pool['remaining'], 'capacity': pool['capacity'], 'die_sides': die} if pool else None,
        'bardic_token': {'token_id': inspiration['effect_id'], 'source_actor_id': inspiration['source_actor_id'],
            'die_sides': inspiration['parameters']['die_sides'], 'expires': 'long_rest'} if inspiration else None,
        'bardic_roll_enabled': roll_enabled(state, actor_id),
        'song_of_rest': {'remaining': 0 if active_effect(state, actor_id, 'song_of_rest_used') else 1, 'capacity': 1} if bard >= 2 else None,
        'equipment': equipment_facts(actor, pack), 'features': features}
    if 'world_spells_passives' in pack.source_material:
        setup=state.get('spatial',{}).get('source',{}).get('declaration',{}).get('setup',{})
        from .perception import visible
        result['known_anchors']=[{'anchor_id':key,'label':value['label']} for key,value in setup.get('world_scene',{}).get('anchors',{}).items()
            if visible(state,actor_id,key,pack)]
        from .world_passives import selected,fey,normal_climb
        result['passive_sources']={'alert':selected(actor,'警觉'),'fey_ancestry':fey(actor),'actor_phb':selected(actor,'演员'),
            'second_story_normal_climb':normal_climb(actor,pack),'fall_resistance':False,'saved_skill_totals':deepcopy(actor['source'].get('skills',{})),
            'known_languages':['Common','Elvish']+(['ThievesCant'] if class_level(actor,'Rogue') else [])}
    return result


def planning_material(state, pack, actor_id):
    """Installed command facts and current grants, without virtual turn refresh."""
    actor = state['actors'][actor_id]
    budget = actor['projection']['budget']
    combat = state['combat']
    compiled = pack._data('operations.json')
    suffix = '.jiaobei' if actor['projection']['attack_roll_method'] == 'jiaobei' else ''
    candidates = [('move', 'action.move'), ('attack', 'action.attack.weapon' + suffix),
                  ('end_turn', 'action.end_turn'), ('stand', 'action.stand'),
                  ('investigate_illusion', 'action.investigate_illusion')]
    for did, operation in ACTION_OPERATIONS.items():
        if did.endswith('.bonus') and class_level(actor, 'Rogue') < 2: continue
        if operation == 'bardic_grant' and not class_level(actor, 'Bard'): continue
        if operation == 'bardic_use': continue  # Offered reactions retain their own window.
        candidates.append(('attack' if operation == 'offhand' else operation, did))
    candidates.extend(('cast', did) for did in actor['projection']['known_spell_ids'])
    actions, rules, seen = [], [], set()
    for action, did in candidates:
        if did in seen or did not in compiled: continue
        seen.add(did)
        definition, policy = pack.definition(did), pack.policy(did)
        if policy.get('required_capability') and policy['required_capability'] not in actor['projection']['capabilities']:
            continue
        actions.append({'action': action, 'definition_id': did})
        rules.append({'action': action, 'definition_id': did, 'name': definition['display_name'],
            'operation': pack.operation(did), 'timing': deepcopy(definition.get('timing', [])),
            'costs': deepcopy(definition['cost_templates']), 'target': deepcopy(definition.get('target')),
            'precondition_rule_ids': deepcopy(definition.get('precondition_rule_ids', [])),
            'required_capability': policy.get('required_capability'),
            'minimum_slot': policy.get('minimum_slot', 0),
            'known_spell_required': bool(policy.get('known_spell_required')),
            'first_attack': bool(policy.get('first_attack')), 'requires_current_preview': True})
    own_turn = combat['phase'] == 'active_turn' and combat['selected_actor_id'] == actor_id
    ready = own_turn and combat['pending_root_action_id'] is None and not state.get('pending_turn_hooks')
    return {'schema': 'companion-executable-rules/1', 'units_per_ft': 1000,
        'known_actions': actions, 'action_rules': rules,
        'budget_semantics': {'phase': budget['phase'], 'is_current_actor_turn': own_turn,
            'remaining_is_current': True, 'pending_action': combat['pending_root_action_id'] is not None,
            'turn_start_refresh': [{'grant_id': grant['grant_id'], 'kind': grant['kind'],
                'capacity': grant['capacity'], 'remaining': grant['remaining'],
                'refresh': deepcopy(grant['refresh'])} for grant in budget['grants']
                if (grant.get('refresh') or {}).get('on') == 'turn_start'],
            'movement_speed_u': actor['projection']['movement_speed_u']},
        'first_step_preflight': {'status': 'available_on_return' if ready else 'deferred',
            'reason': None if ready else '当前尚未轮到本人或原动作/回合起点仍待结算。',
            'checks_only_first_step': True, 'rolls_dice': False},
        'movement_command': {'direction': ['approach', 'withdraw'], 'distance_field': 'displacement_u',
            'units_per_ft': 1000, 'costs_from_actual_preview': True},
        'attack_command': {'hands': ['main', 'offhand'], 'throw_mode_supported': False}}


def preflight(state, intent, operation, pack, *, reaction=False):
    need(enabled(pack) and operation in set(ACTION_OPERATIONS.values()), 'MISSING_RESOLVER', 'Installed selected-ability source required')
    aid = intent['actor_id']; actor = state['actors'][aid]
    need(intent['movement'] is None, 'COMMAND_SHAPE', 'This selected ability does not accept a movement proof')
    if operation == 'bardic_grant':
        target = intent['target']
        need(target.get('type') == 'entities' and len(target.get('entity_ids', [])) == 1, 'BARDIC_TARGET', 'One actual recipient required')
        facts = grant_facts(state, aid, target['entity_ids'][0], pack)
    else:
        need(exact(intent['target'], {'type': 'self'}), 'INVALID_TARGET', 'This selected ability is personally owned')
        facts = {'actor_id': aid}
    if operation in ('dash', 'disengage', 'hide') and intent['definition_id'].endswith('.bonus'):
        need(class_level(actor, 'Rogue') >= 2 and 'cunning_action' in actor['projection']['capabilities'],
             'CAPABILITY_REQUIRED', 'Actual Rogue2 Cunning Action source required')
    if operation == 'bardic_roll':
        need(type(intent['choices']['enabled']) is bool, 'COMMAND_SHAPE', 'Bardic Roll requires a real boolean configuration')
        facts['enabled'] = intent['choices']['enabled']
    elif operation == 'equip':
        facts['weapon_instance_ids'] = equip_selection(actor, intent['choices']['weapon_instance_ids'], pack)
    elif operation == 'hide':
        from .hiding import qualification
        facts.update(qualification(state, aid, pack))
    elif operation == 'bardic_use':
        need(reaction and token(state, aid) is not None, 'BARDIC_TOKEN_REQUIRED', 'Only the actual offered recipient token may be used')
        inspiration = token(state, aid)
        facts.update(token_id=inspiration['effect_id'], die_sides=inspiration['parameters']['die_sides'])
    return {'selected_ability': facts}


def long_rest_expiry():
    return {'kind': 'until_long_rest', 'actor_id': None, 'boundary': None, 'remaining_count': 0}


def execute(state, receipt, frame, pack, provider):
    from . import rule_effects
    from .state import emit, roll
    op, aid = frame['operation'], frame['intent']['actor_id']
    facts = frame['facts']['selected_ability']
    if op == 'bardic_grant':
        rule_effects.add(state, receipt, frame, facts['target_id'], 'bardic_inspiration',
            parameters={'die_sides': facts['die_sides'], 'grant_action_id': frame['action_id']}, expiry=long_rest_expiry())
    elif op == 'bardic_roll':
        previous = active_effect(state, aid, 'bardic_roll_setting')
        if previous is not None: rule_effects.end(state, receipt, frame, previous['effect_id'], 'configuration_changed')
        rule_effects.add(state, receipt, frame, aid, 'bardic_roll_setting', parameters={'enabled': facts['enabled']},
            expiry={'kind': 'permanent', 'actor_id': None, 'boundary': None, 'remaining_count': 0})
    elif op == 'disengage':
        old = active_effect(state, aid, 'disengage')
        if old is not None: rule_effects.end(state, receipt, frame, old['effect_id'], 'configuration_changed')
        rule_effects.add(state, receipt, frame, aid, 'disengage', parameters={},
            expiry={'kind': 'turn_boundary', 'actor_id': aid, 'boundary': 'start', 'remaining_count': 1})
    elif op == 'hide':
        from .hiding import execute as hide
        hide(state, receipt, frame, pack, provider)
    elif op == 'equip':
        before = sorted(w['instance_id'] for w in state['actors'][aid]['body']['equipment'] if w['equipped'])
        for entry in state['actors'][aid]['body']['equipment']: entry['equipped'] = entry['instance_id'] in facts['weapon_instance_ids']
        emit(state, receipt['action_id'], frame['intent']['request_id'], {'type': 'equipment_changed', 'actor_id': aid,
            'before_instance_ids': before, 'after_instance_ids': facts['weapon_instance_ids']}, receipt=receipt, phase='effect_apply')
    elif op == 'bardic_use':
        parent = state['frames'][-2]; kind = state['windows'][frame['parent_window_id']]['trigger']['kind']
        raw_ref = parent['resolution']['roll_ids']['attack'] if kind == 'bardic_attack' else parent['resolution']['pending_save']['roll_ref']
        use(state, receipt, frame, aid, raw_ref, kind, provider)
    else: need(op == 'dash', 'MISSING_RESOLVER', 'Selected ability needs its real executor')
    frame['step'] = 'finalize'


def use(state, receipt, frame, actor_id, original_roll_ref, trigger_kind, provider):
    from . import rule_effects
    from .state import emit, roll
    inspiration = token(state, actor_id)
    need(inspiration is not None and state['random_facts'][original_roll_ref]['outcome']['method'] == 'd20',
         'BARDIC_TOKEN_REQUIRED', 'Bardic use requires the actual held token and original numerical roll')
    value, ref = roll(state, receipt, frame, 'bardic_inspiration.' + original_roll_ref,
        {'method': 'dice', 'notations': ['1d' + str(inspiration['parameters']['die_sides'])]}, provider, phase='bardic_use')
    rule_effects.end(state, receipt, frame, inspiration['effect_id'], 'bardic_consumed', ref)
    emit(state, receipt['action_id'], frame['intent']['request_id'], {'type': 'bardic_used', 'actor_id': actor_id,
        'token_id': inspiration['effect_id'], 'original_roll_ref': original_roll_ref, 'bardic_roll_ref': ref,
        'amount': value['total'], 'trigger_kind': trigger_kind}, receipt=receipt, phase='bardic_use')
    return value['total']


def adjustment(state, original_roll_ref, before_seq=None):
    return sum(e['payload']['amount'] for e in state['events'] if e['payload']['type'] == 'bardic_used'
        and e['payload']['original_roll_ref'] == original_roll_ref and (before_seq is None or e['seq'] < before_seq))


def auto_check(state, receipt, frame, actor_id, original_roll_ref, pack, provider):
    if enabled(pack) and roll_enabled(state, actor_id) and token(state, actor_id) is not None \
            and state['random_facts'][original_roll_ref]['outcome']['method'] == 'd20':
        use(state, receipt, frame, actor_id, original_roll_ref, 'ability_check', provider)
    return adjustment(state, original_roll_ref)


def effects_at(state, seq):
    events = {e['event_id']: e['seq'] for e in state['events']}
    result = {}
    for eid, row in state['effects'].items():
        if events[row['applied_event_id']] > seq: continue
        value = deepcopy(row)
        value['status'] = 'ended' if row['removed_event_id'] is not None and events[row['removed_event_id']] <= seq else 'active'
        result[eid] = value
    return result
