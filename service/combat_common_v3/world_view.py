"""Read-only observer projection. Private world proofs stay in C/Host."""
from copy import deepcopy
from service.combat_rules.validator import fingerprint
from service.combat_runtime.common import RuntimeRule
from .contracts import need, exact
from . import actors, perception, capability_rules, world_module_checks
from service.party_control import controller
from .world_authority import require_world
from .world_operations import preflight, query_context, WORD

PUBLIC_REASONS = {
    'WORLD_MAP_ANCHOR_REQUIRED': '地图终场位置已保留；这项一维锚点操作尚无地图对应，旅行请沿已知房间路线。',
    'WORLD_POSITION_REQUIRED': '尚未确认当前位置和相互距离，请先按已知路线重新集合。',
    'AUTONOMOUS_SEAT': '等待他本人的选择。',
    'INCAPACITATED': '当前状态无法使用这项能力。',
    'WORLD_STAND': '当前不需要起身。',
    'INSUFFICIENT_RESOURCE': '所选资源不足，请换一个可用选项。',
    'OUT_OF_RANGE': '目标超出实际范围，或中间有阻隔。',
    'WORLD_OPERATION_PENDING': '这项场外动作还未接通。',
    'CASTING_SILENCED': '沉默中无法满足这项施法的言语要求。',
    'SURVIVAL_NOT_PENDING': '当前没有需要被动结算的濒死或稳定恢复进程。',
    'CLIMB_HAZARD_UNSUPPORTED':'这段绳梯上的伤害或失能会涉及尚未开放的坠落后果，当前无法执行。',
    'WORLD_ITEM_ENCOUNTER_REQUIRED':'这次卷轴会影响外部生物，需先接通它的实际战斗物品入口。',
    'SURVIVAL_PENDING': '仍有人处于未稳定的濒死状态，请先救援或结算死亡豁免。',
    'MODULE_CHECK_PERMISSION': '这项尝试的位置或人物状态已经变化，请重新选择当前可用选项。',
    'MODULE_CHECK_MAP_REQUIRED': '这扇门的地图交互尚未开放。',
    'WORLD_CHECK_MODIFIER_REQUIRED': '这位人物尚未提供实际力量检定修正，当前无法掷骰。',
    'BARDIC_ALREADY_GRANTED':'对方已经持有一份吟游激励。',
    'BARDIC_VERBAL':'当前言语或听觉条件不满足吟游激励。',
    'SONG_OF_REST_USED':'休憩曲已经使用，完成长休后恢复。',
    'EQUIPMENT_UNCHANGED':'当前已经持用这套装备。',
}


def _identity(party, world, pack):
    return {'world_revision': world['revision'], 'world_fingerprint': fingerprint(world), 'party_fingerprint': fingerprint(party),
        'content_pin': pack.pin['content_fingerprint'], 'spatial_fingerprint': fingerprint(world['spatial']) if world['spatial'] is not None else None,
        'clock_seconds': world['settled_clock_seconds']}


def _preview(party, world, record, pack, scope, command, *, authority, module_permission=None,context=None):
    if context is None and world['scene_source'].get('kind')=='world_scene':context=query_context(party,world,record,pack,scope)
    plan, reasons = None, []
    try: plan = preflight(party, world, record, pack, scope, command, authority=authority, module_permission=module_permission,_context=context)
    except RuntimeRule as exc: reasons = [{'code': exc.code, 'detail': PUBLIC_REASONS.get(exc.code, '这项动作当前不能执行，请重新查看可用选项。')}]
    # Only public distance/line facts leave C. Rule source objects and private
    # spatial proof fingerprints are not part of this placement preview.
    spatial = None
    if plan is not None and plan['spatial'] is not None:
        raw = plan['spatial']; spatial = {key: deepcopy(raw[key]) for key in ('profile_id', 'actor_id', 'target_id', 'range')}
    coverage=[]
    if plan is not None and context is not None:
        visible=set(perception.ids(context,plan['actor_id'],pack));scene=context.get('world_scene',{})
        for tid in plan.get('coverage',[]):
            if tid not in visible:continue
            name=next((name for name,u in party.items() if u['entity_id']==tid),None)
            if name is None:name=next((p['name'] for p in scene.get('presences',{}).values() if p['entity_id']==tid),None)
            if name is None:
                template=context['actors'][tid]['source']['profile'].get('template_key')
                name={'stormwreck_zombie_2014':'僵尸','stormwreck_ghoul':'食尸鬼','stormwreck_harpy':'鹰身女妖','stormwreck_violet_fungus':'紫菌','stormwreck_kobold':'狗头人'}.get(template,'当前生物')
            coverage.append({'entity_id':tid,'name':name,'relation':'party' if tid in context.get('world_links',{}) else scene.get('factions',{}).get(tid,'current')})
    return {'contract_version': 'common-world-preview/1', 'scope': deepcopy(scope), 'identity': _identity(party, world, pack),
        'command_fingerprint': fingerprint(command), 'legal': plan is not None, 'costs': deepcopy(plan['costs']) if plan else [],
        'duration_seconds': plan['duration_seconds'] if plan else None, 'source_key': plan['source_key'] if plan else None,
        'spatial_plan': spatial, 'reasons': reasons,'disposition':plan.get('disposition','world') if plan else None,
        'input_mode':plan.get('input_mode') if plan else None,
        'coverage':coverage,
        'opening_pending_id':plan.get('opening_pending_id') if plan else None}


def world_preview(host_state, pack, *, scope, command, authority='player', module_permission=None):
    world, record = require_world(host_state, pack, scope)
    context=None
    if world['scene_source'].get('kind')=='world_scene':
        context=query_context(host_state['party'],world,record,pack,scope)
        from .world_scenes import project_pending
        project_pending(context,host_state)
    if type(command) is dict and command.get('action') == 'check':
        try: world_module_checks.current_permission(host_state, module_permission)
        except RuntimeRule as exc:
            return {'contract_version': 'common-world-preview/1', 'scope': deepcopy(scope), 'identity': _identity(host_state['party'], world, pack),
                'command_fingerprint': fingerprint(command), 'legal': False, 'costs': [], 'duration_seconds': None, 'source_key': None,
                'spatial_plan': None, 'reasons': [{'code': exc.code, 'detail': PUBLIC_REASONS.get(exc.code, '请重新查看当前可用选项。')}]}
    return _preview(host_state['party'], world, record, pack, scope, command, authority=authority, module_permission=module_permission,context=context)


def world_view(host_state, pack, *, scope, observer_id):
    before = fingerprint(host_state); world, record = require_world(host_state, pack, scope); party = host_state['party']
    if world['scene_source'].get('kind')=='world_scene':
        need(observer_id in {u['entity_id'] for u in party.values()},'OBSERVER_UNKNOWN','One actual party observer required')
        from .world_public import view
        context=query_context(party,world,record,pack,scope)
        from .world_scenes import project_pending
        project_pending(context,host_state)
        value=view(party,world,record,pack,scope,observer_id,context)
        need(fingerprint(host_state)==before,'PROJECTION_MUTATION','World read changed actual authority')
        return value
    matches = [(name, unit) for name, unit in party.items() if unit.get('entity_id') == observer_id]
    need(len(matches) == 1, 'OBSERVER_UNKNOWN', 'One actual party observer is required')
    from .world_start import context_id
    name, unit = matches[0]; actor = actors.pc(name, unit, pack, scope, context_id(world,record))
    ids, context, position_reason = {observer_id}, None, None
    try:
        context = query_context(party, world, record, pack, scope)
        ids = set(perception.ids(context, observer_id, pack))
    except RuntimeRule as exc:
        if exc.code != 'WORLD_POSITION_REQUIRED': raise
        position_reason = {'code': exc.code, 'detail': PUBLIC_REASONS[exc.code]}
    visible_party = []
    for other_name, other in party.items():
        target = other['entity_id']
        if target not in ids: continue
        visible_party.append({'entity_id': target, 'name': other_name,
            'body': {'hp': other['hp'], 'max_hp': other['max'], 'temp_hp': other.get('temp_hp', 0),
                'dead': other.get('dead', False), 'down': other.get('down', False),
                'conditions': sorted(context['actors'][target]['body']['conditions']) if context else sorted(actor['body']['conditions'])}})
    known = []
    for did in actor['projection']['known_spell_ids']:
        available = did == WORD
        known.append({'definition_id': did, 'name': pack.definition(did)['display_name'], 'world_available': available,
            'combat_available': did in pack._data('operations.json'), 'input_mode': 'single_target' if available else None,
            'reason': None if available else '当前场外端口仍在接通；战斗使用已安装的真实执行器。'})
    own_control = controller(party, observer_id)
    options = []
    for target in visible_party:
        if WORD not in actor['projection']['known_spell_ids']: break
        for level, count in sorted(unit.get('slots', {}).items(), key=lambda x: int(x[0])):
            if int(level) < 1 or type(count) is not int or count <= 0: continue
            command = {'action': 'cast', 'actor_id': observer_id, 'definition_id': WORD, 'target_id': target['entity_id'], 'slot_level': int(level),
                'expected_world_revision': world['revision']}
            preview = _preview(party, world, record, pack, scope, command, authority='player' if own_control == 'player' else 'engine')
            options.append({'key': 'cast.' + WORD + '.' + target['entity_id'] + '.' + level, 'command': command, 'preview': preview,
                'can_submit': own_control == 'player' and preview['legal']})
    rest = []
    for kind in ('short', 'long'):
        command = {'action': 'rest', 'kind': kind, 'actor_id': observer_id, 'expected_world_revision': world['revision']}
        preview = _preview(party, world, record, pack, scope, command, authority='player' if own_control == 'player' else 'engine')
        rest.append({'kind': kind, 'duration_seconds': 3600 if kind == 'short' else 28800, 'command': command, 'preview': preview,
            'can_submit': own_control == 'player' and preview['legal']})
    stand_command = {'action': 'stand', 'actor_id': observer_id, 'expected_world_revision': world['revision']}
    stand = _preview(party, world, record, pack, scope, stand_command, authority='player' if own_control == 'player' else 'engine')
    from .projection import _features
    from .selected_abilities import enabled, material
    from .world_selected import state as ability_state
    selected_state = ability_state(party,world,record,pack,scope) if enabled(pack) else None
    abilities = []
    if selected_state is not None:
        from itertools import combinations
        commands = [{'action':'bardic_roll','enabled':not material(selected_state,pack,observer_id)['bardic_roll_enabled']}]
        if any(c['class_id'] == 'Bard' for c in actor['source']['profile']['classes']):
            commands += [{'action':'bardic_grant','target_id':u['entity_id']} for u in visible_party if u['entity_id'] != observer_id]
            commands.append({'action':'song_of_rest'})
        equipment = material(selected_state,pack,observer_id)['equipment']
        commands += [{'action':'equip','weapon_instance_ids':[w['instance_id'] for w in combo]}
            for count in (1,2) for combo in combinations(equipment,count)]
        for index, command in enumerate(commands):
            command.update(actor_id=observer_id,expected_world_revision=world['revision'])
            preview = _preview(party,world,record,pack,scope,command,authority='player' if own_control == 'player' else 'engine')
            abilities.append({'key':'ability.'+str(index),'command':command,'preview':preview,'can_submit':own_control == 'player' and preview['legal']})
    value = {'contract_version': 'common-world-view/1', 'scope': deepcopy(scope), 'observer_id': observer_id,
        'world_revision': world['revision'], 'identity': _identity(party, world, pack), 'control': own_control,
        'own_body': {'hp': unit['hp'], 'max_hp': unit['max'], 'temp_hp': unit.get('temp_hp', 0),
            'dead': unit.get('dead', False), 'down': unit.get('down', False), 'conditions': sorted(actor['body']['conditions'])},
        'own_resources': {key: deepcopy(unit[key]) for key in ('slots', 'slots_max', 'bardic', 'pools', 'pact') if key in unit},
        'known_spells': known, 'known_features': _features(actor, pack, state=selected_state,actor_id=observer_id), 'party': visible_party,
        'spatial': {'profile_id': world['spatial']['profile_id'] if world['spatial'] else None,
            'position_status': 'sourced' if context is not None else 'requires_position', 'reason': position_reason,
            'placement_anchors': [], 'regroup_required': context is None},
        'options': {'casts': options, 'rest': rest, 'checks': [], 'stand': {'command': stand_command, 'preview': stand,
            'can_submit': own_control == 'player' and stand['legal']}}, 'stage': 'world_read_only'}
    if selected_state is not None:
        value['own_body']['selected_abilities'] = material(selected_state,pack,observer_id)
        value['options']['abilities'] = abilities
    from .world_survival import enabled as survival_enabled
    if survival_enabled(pack) and 'retained_scene_source' in world['scene_source'] and any(u['hp']==0 and not u.get('dead',False) for u in party.values()):
        command={'action':'survival_wait','actor_id':observer_id,'expected_world_revision':world['revision']}
        checked=_preview(party,world,record,pack,scope,command,authority='player' if own_control=='player' else 'engine')
        value['options']['actions']=[{'key':'survival_wait','label':'等待自然恢复（先实际掷1d4小时确定期限）' if checked['duration_seconds'] is None else '等待下一个生存边界','command':command,'preview':checked,'can_submit':own_control=='player' and checked['legal']}]
    need(fingerprint(host_state) == before, 'PROJECTION_MUTATION', 'World read changed the actual authority')
    return value


def world_options(host_state, pack, *, scope, observer_id):
    view = world_view(host_state, pack, scope=scope, observer_id=observer_id)
    return {'contract_version': 'common-world-options/1', 'scope': view['scope'], 'observer_id': observer_id,
        'world_revision': view['world_revision'], 'identity': view['identity'], 'control': view['control'], 'options': view['options']}


def world_public_result(host_state, pack, *, scope, observer_id, request_id):
    """Original own result for UI; private receipts stay at the Host boundary."""
    from .world_operations import world_result
    value = world_result(host_state, pack, scope=scope, request_id=request_id)
    receipt = value['receipt']; result, costs, duration, operation = None, [], None, None
    need(observer_id in {u.get('entity_id') for u in host_state['party'].values()}, 'OBSERVER_UNKNOWN', 'Actual party observer required')
    if receipt is not None:
        operation = receipt['operation']; duration = receipt['source']['clock_receipt']['duration_seconds']
        if operation == 'operation':
            mechanical = receipt['source']['mechanical']
            need(mechanical['source_evidence']['actor_id'] == observer_id, 'WORLD_RESULT_OBSERVER', 'Original result belongs to that actor own choice')
            result, costs = deepcopy(mechanical['result']), deepcopy(mechanical['costs'])
    return {'contract_version': 'common-world-public-result/1', 'scope': deepcopy(scope), 'observer_id': observer_id,
        'recorded': receipt is not None, 'world_revision': value['world_revision'], 'operation': operation, 'duration_seconds': duration,
        'result': result, 'costs': costs, 'continuation_authorized': False}
