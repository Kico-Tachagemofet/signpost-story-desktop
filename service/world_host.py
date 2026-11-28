"""One application transaction for current-world C mechanics and B time."""
from copy import deepcopy
from contextlib import contextmanager
from dataclasses import replace

from . import events as ev
from .world_choice_protocol import digest
from . import party_control


class WorldActions:
    def __init__(self, host):
        self.host = host
        from .world_intents import WorldIntents
        from .world_action_pending import WorldActionPending
        from .world_opening import WorldOpenings
        self.intents = WorldIntents(self)
        self.pending = WorldActionPending(self)
        self.openings = WorldOpenings(self)

    def error(self, code, detail, status=409, *, not_started=True):
        from .host import HostError
        raise HostError(code, status, detail, not_started=not_started)

    @contextmanager
    def locked(self, *, pending=False):
        from .runtime_bindings import operation
        with self.host.lock:
            if pending:
                self.host._require_ready(); s = self.host.session
                if s is None: self.error('NO_GAME_OPEN', '请先打开手札。')
            else: s = self.host._require_game()
            with operation(s): yield s

    @staticmethod
    def scope(s, *, read=False):
        return {'game_id': s.game_id, 'branch_id': s.branch_id,
                **({} if read else {'session_id': s.session_id})}

    def check_scope(self, s, value, *, read=False):
        if type(value) is not dict or value != self.scope(s, read=read):
            self.error('WORLD_SCOPE', '手札或打开会话已经改变，请重新查看。')

    def resolve_actor(self, s, actor_id=None, *, companion=False, controlled=False):
        selected = party_control.member(s.state, actor_id, companion=companion)
        if selected is None:
            self.error('WORLD_ACTOR', '请明确选择当前真实队伍中的角色。')
        if controlled and not selected['can_control']:
            self.error('AUTONOMOUS_SEAT', '查看角色不授予操作权；请从本人回应入口接回这位同伴的选择。')
        if companion and selected['control'] != 'autonomous_player':
            self.error('AUTONOMOUS_SEAT', '本人回应入口只绑定当前真实自主同伴。')
        return selected

    def actor(self, s, name=None):
        if name is None:
            return self.resolve_actor(s)['actor_id']
        value = (s.state.get('party') or {}).get(name) or {}
        actor = value.get('entity_id')
        if type(actor) is not str or not actor: self.error('WORLD_ACTOR', '当前手札缺少原已确认的人物身份。')
        return actor

    @staticmethod
    def cscope(s):
        return {'game_id': s.game_id, 'branch_id': s.branch_id, 'scene_id': s.scene['scene_id']}

    def binding(self, s):
        record = s.state.get('combat_runtime') or s.state.get('common_world') or {}
        if record.get('runtime_version') != '2.2.0' or record.get('execution_profile') != 'common.dual_space.v3':
            self.error('WORLD_VERSION_UNAVAILABLE', '这份手札保留原规则；当前场外动作需要对应的新规则记录。')
        record, pack = self.host._runtime_pack(s)
        return self.host._runtime_executor(s, pack), pack

    def public(self, s, actor, *, state=None):
        bridge, pack = self.binding(s)
        return bridge.world_view(s.state if state is None else state, pack, scope=self.cscope(s), observer_id=actor)

    def authority(self, s, b, actor):
        matches = [name for name, unit in s.state['party'].items() if unit.get('entity_id') == actor]
        if len(matches) != 1: self.error('WORLD_ACTOR', '当前人物身份已经变化，请重新查看。')
        return self.host.play._authority(s, b, actor_id=actor)

    def module_options(self, s, name):
        definition = (((s.state.get('campaign') or {}).get('author_initial_source') or {}).get('definition') or {}).get('definition') or {}
        if definition.get('module_interactions') is False: return {}, []
        actor = self.actor(s, name); bridge, pack = self.binding(s); b = self.host.play._lib()
        a = self.authority(s, b, actor)
        policy = bridge.world_operation_policy(pack)
        rows = self.host.play._call(b, 'world_operation_options', s.state, a, policy_revision=policy)
        found, public = {}, []
        for row in rows['options']:
            fixed = {'option_id': row['option_id'], 'label': row['display_label']}
            if not row['module_preflight_ready']:
                public.append(fixed | {'preview': {'legal': False, 'reasons': [deepcopy(row['block'])]}})
                continue
            try:
                selected = b.world_operation_preflight(s.state, a, option_id=row['option_id'], policy_revision=policy)
            except b.PlayError as exc:
                public.append(fixed | {'preview': {'legal': False, 'reasons': [{'code': exc.code, 'detail': exc.detail}]}})
                continue
            command = deepcopy(selected['command']) | {'expected_world_revision': s.state['common_world']['revision']}
            preview = bridge.world_preview(s.state, pack, scope=self.cscope(s), command=command,
                authority='player' if party_control.controller(s.state['party'], actor) == 'player' else 'engine', module_permission=selected['permission'])
            public.append(fixed | {'preview': preview})
            if preview['legal']:
                found[row['option_id']] = fixed | {'command': command,
                    'public_command': {'action': 'check', 'option_id': row['option_id']},
                    'module_permission': deepcopy(selected['permission'])}
        return found, public

    @staticmethod
    def ability_label(public, command):
        action = command['action']
        if action == 'bardic_grant':
            target = next((p['name'] for p in public['party'] if p['entity_id'] == command['target_id']), '当前盟友')
            return '给予' + target + '吟游激励'
        if action == 'song_of_rest': return '休憩曲'
        if action == 'bardic_roll': return '下次数值检定使用激励' if command['enabled'] else '下次数值检定不使用激励'
        if action == 'equip':
            material = (public.get('own_body') or {}).get('selected_abilities') or {}
            names = {row['instance_id']: row['name'] for row in material.get('equipment', [])}
            return '装备：' + '、'.join(names.get(key, '当前持有武器') for key in command['weapon_instance_ids'])
        return '当前能力'

    def options(self, s, name):
        actor = self.actor(s, name); public = self.public(s, actor); found = {}
        stand = public['options']['stand']
        if stand['preview']['legal']:
            found['action.stand'] = {'option_id': 'action.stand', 'label': '起身', 'command': deepcopy(stand['command'])}
        for row in public['options']['casts']:
            if row['preview']['legal']:
                command = row['command']; did = command['definition_id']
                spell = row.get('name') or next((item['name'] for item in public['known_spells'] if item['definition_id'] == did), '当前法术')
                targets = {item['entity_id']: item['name'] for item in public.get('targets', public['party'])}
                selected = command.get('target_ids') or ([command['target_id']] if command.get('target_id') else [])
                target = '、'.join(targets[key] for key in selected if key in targets)
                if command.get('anchor_id'):
                    target = next((item['label'] for item in public.get('anchors', []) if item['anchor_id'] == command['anchor_id']), '所选落点')
                found[row['key']] = {'option_id': row['key'], 'label': ('对' + target if target else '') + '施放' + spell, 'command': deepcopy(command)}
        if public['control'] == 'player':
            for row in public['options']['rest']:
                if row['preview']['legal']:
                    key = 'rest.' + row['kind']
                    found[key] = {'option_id': key, 'label': '短休' if row['kind'] == 'short' else '长休', 'command': deepcopy(row['command'])}
        for row in public['options'].get('abilities', []):
            # can_submit is C's direct-player flag. His actual engine preview
            # may instead enter the existing personal choice/continue path.
            if row['preview']['legal'] and (row.get('can_submit')
                    or public['control'] == 'autonomous_player'):
                command = deepcopy(row['command'])
                found[row['key']] = {'option_id': row['key'], 'label': self.ability_label(public, command), 'command': command}
        for row in public['options'].get('actions', []):
            if row['command'].get('action') == 'check': continue  # Fixed module attempts use the opaque B option below.
            if row['preview']['legal'] and (row.get('can_submit')
                    or public['control'] == 'autonomous_player'):
                found[row['key']] = {'option_id': row['key'], 'label': row['label'], 'command': deepcopy(row['command']),
                    **({'input_schema': deepcopy(row['input_schema'])} if row.get('input_schema') else {})}
        module, checks = self.module_options(s, name)
        found.update(module); public['options']['checks'] = checks
        return public, found

    @staticmethod
    def logical(command):
        return {k: deepcopy(v) for k, v in command.items() if k not in ('actor_id', 'expected_world_revision')}

    def option_command(self, option):
        return deepcopy(option.get('public_command')) if 'public_command' in option else self.logical(option['command'])

    def module_permission(self, s, command):
        if command['action'] != 'check': return None
        actor = command['actor_id']; b = self.host.play._lib(); a = self.authority(s, b, actor)
        options, _ = self.module_options(s, a.actor_name)
        chosen = next((row for row in options.values() if self.logical(row['command']) == self.logical(command)), None)
        if chosen is None: self.error('WORLD_OPTION_UNAVAILABLE', '这项尝试的位置或前提已经改变，请重新选择。')
        return deepcopy(chosen['module_permission'])

    def command(self, s, value, *, name=None):
        name = name or self.resolve_actor(s)['name']
        if type(value) is not dict or 'actor_id' in value or 'expected_world_revision' in value:
            self.error('WORLD_COMMAND', '请只选择当前页面提供的动作和对象。', 422)
        action = value.get('action')
        shapes = {'stand': ({'action'}, set()), 'survival_wait': ({'action'}, set()), 'rest': ({'action', 'kind'}, set()),
            'cast': ({'action', 'definition_id'}, {'target_id', 'target_ids', 'anchor_id', 'slot_level'}), 'check': ({'action', 'option_id'}, set()),
            'bardic_grant': ({'action', 'target_id'}, set()), 'song_of_rest': ({'action'}, set()),
            'equip': ({'action', 'weapon_instance_ids'}, set()), 'bardic_roll': ({'action', 'enabled'}, set()),
            'investigate_illusion': ({'action', 'effect_id'}, set()), 'end_concentration': ({'action'}, set()),
            'relocate': ({'action', 'anchor_id'}, {'mode'}), 'contact': ({'action', 'contact_id'}, set()),
            'listen_sample': ({'action', 'presence_id'}, set()), 'mimic': ({'action', 'sample_id', 'listener_id'}, {'purpose'}),
            'create_identity': ({'action', 'label'}, set()), 'prepare_disguise': ({'action', 'identity_id', 'tool_instance_id'}, set()),
            'wear_disguise': ({'action', 'disguise_id'}, set()),
            'forge': ({'action', 'exemplar_id', 'tool_instance_id', 'paper_instance_id', 'ink_instance_id'}, set()),
            'use_item': ({'action', 'item_instance_id', 'anchor_id'}, set())}
        if action not in shapes: self.error('WORLD_OPERATION_PENDING', '这项场外能力的真实执行入口仍在接通。')
        required, optional = shapes[action]
        if not required <= set(value) or not set(value) <= required | optional:
            self.error('WORLD_COMMAND', '动作包含未声明的字段。', 422)
        if action == 'check':
            if type(value['option_id']) is not str or not 0 < len(value['option_id']) <= 192:
                self.error('WORLD_COMMAND', '请选择当前人物已提供的尝试。', 422)
            _, options = self.options(s, name); selected = options.get(value['option_id'])
            if selected is None or 'module_permission' not in selected:
                self.error('WORLD_OPTION_UNAVAILABLE', '这项尝试当前不能执行，请重新查看。')
            return deepcopy(selected['command'])
        if action == 'rest' and value['kind'] not in ('short', 'long'): self.error('WORLD_COMMAND', '请选择短休或长休。', 422)
        if action == 'bardic_grant' and (type(value['target_id']) is not str or not 0 < len(value['target_id']) <= 192):
            self.error('WORLD_COMMAND', '请选择当前实际盟友。', 422)
        if action == 'bardic_roll' and type(value['enabled']) is not bool:
            self.error('WORLD_COMMAND', '请明确选择下次数值检定是否使用激励。', 422)
        if action == 'equip':
            ids = value['weapon_instance_ids']
            if (type(ids) is not list or not 1 <= len(ids) <= 2 or any(type(key) is not str or not 0 < len(key) <= 192 for key in ids)
                    or len(set(ids)) != len(ids)):
                self.error('WORLD_COMMAND', '请选择一至两件当前真实持有的武器。', 422)
        if action in ('bardic_grant', 'song_of_rest', 'equip', 'bardic_roll'):
            _, options = self.options(s, name)
            selected = next((row for row in options.values() if self.logical(row['command']) == value), None)
            if selected is None: self.error('WORLD_OPTION_UNAVAILABLE', '这项能力或装备选择当前不能执行，请重新查看。')
            return deepcopy(selected['command'])
        if action == 'cast':
            choices = set(value) & {'target_id', 'target_ids', 'anchor_id'}
            if len(choices) != 1: self.error('WORLD_COMMAND', '法术请选择一种实际目标或落点。', 422)
            for key in {'definition_id'} | (choices - {'target_ids'}):
                if type(value[key]) is not str or not 0 < len(value[key]) <= 192:
                    self.error('WORLD_COMMAND', '法术或对象身份不完整。', 422)
            if 'target_ids' in value:
                ids = value['target_ids']
                if (type(ids) is not list or not 1 <= len(ids) <= 16 or any(type(key) is not str or not 0 < len(key) <= 192 for key in ids)
                        or len(set(ids)) != len(ids)): self.error('WORLD_COMMAND', '请选择实际已知且不重复的法术目标。', 422)
            if 'slot_level' in value and (type(value['slot_level']) is not int or not 0 <= value['slot_level'] <= 9):
                self.error('WORLD_COMMAND', '请选择真实可用的法术环位。', 422)
        ids = {'effect_id', 'anchor_id', 'contact_id', 'presence_id', 'sample_id', 'listener_id', 'identity_id',
            'tool_instance_id', 'disguise_id', 'exemplar_id', 'paper_instance_id', 'ink_instance_id', 'item_instance_id'}
        if any(type(value[key]) is not str or not 0 < len(value[key]) <= 192 for key in set(value) & ids):
            self.error('WORLD_COMMAND', '请选择当前真实对象或本人持有实例。', 422)
        if 'mode' in value and value['mode'] not in ('walk', 'climb'): self.error('WORLD_COMMAND', '移动方式需对应原路线。', 422)
        if 'purpose' in value and value['purpose'] != 'voice_likeness': self.error('WORLD_COMMAND', '本次模仿仅判断实际声音相似。', 422)
        if action == 'create_identity' and (type(value['label']) is not str or not 0 < len(value['label']) <= 80
                or value['label'].strip() != value['label'] or '\x00' in value['label']):
            self.error('WORLD_COMMAND', '请给本人的假身份一个简短名称。', 422)
        return deepcopy(value) | {'actor_id': self.actor(s, name), 'expected_world_revision': s.state['common_world']['revision']}

    def _view(self, s):
        actors = [row for row in party_control.roster(s.state) if row['can_view']]
        primary = party_control.member(s.state)
        active = self.host.play._combat_active(s)
        public_by_actor, options_by_actor, owned = {}, {}, {}
        for row in actors:
            aid, name = row['actor_id'], row['name']; unit = s.state['party'][name]
            value = {'observer_id': aid, 'control': row['control'], 'own_body': party_control.public_body(unit),
                'own_resources': {key: deepcopy(unit[key]) for key in ('slots', 'slots_max', 'bardic', 'pools', 'pact') if key in unit},
                'own_equipment': deepcopy(unit.get('equipment') or []),
                'owned_items': [deepcopy(item) for item in unit.get('owned_items', []) if item.get('owner_id') == aid],
                'options': {}}
            available = {}
            if active:
                row.update(control='view_only', can_control=False, control_source='combat_runtime.unavailable')
            try:
                if active:
                    runtime = self.host._runtime_view(s, aid)
                    participant = next((p for p in runtime['participants'] if p['entity_id'] == aid), None)
                    if participant is None:
                        self.error('WORLD_ACTOR_NOT_IN_BATTLE', '此真实队员没有进入当前战斗；不能用旧开场切片代替当前参战状态。')
                    seat = participant.get('controller')
                    row.update(control=seat, can_control=seat == 'player', control_source='combat_runtime.participant.controller')
                    value['control'] = seat
                    value['own_body'] = {**deepcopy(runtime.get('own_body') or {}),
                        **{key: deepcopy(participant[key]) for key in ('hp', 'max_hp', 'temp_hp', 'conditions', 'down') if key in participant}}
                    value['own_resources'] = {'turn_budget': deepcopy(runtime.get('own_budget'))}
                else:
                    value, available = self.options(s, name)
            except Exception as exc:
                if getattr(exc, 'code', None) is None:
                    raise
                value['unavailable'] = {'code': exc.code, 'detail': '当前规则来源尚未提供此角色的可执行选项；已有资料仍可查看。'}
            material = (value.get('own_body') or {}).get('selected_abilities') or {}
            value['control'] = row['control']
            if 'equipment' in material:
                value['own_equipment'] = deepcopy(material['equipment'])
            if active and material:
                value['own_resources']['selected_abilities'] = {key: deepcopy(material[key])
                    for key in ('bardic_pool', 'bardic_token', 'song_of_rest', 'bardic_roll_enabled') if key in material}
            public_by_actor[aid] = value
            owned[aid] = deepcopy(value.get('owned_items') or [])
            options_by_actor[aid] = [{'option_id': key, 'label': option['label'], 'actor_id': aid,
                'command': self.option_command(option), 'can_control': row['can_control'],
                'route': {'kind': 'command' if row['can_control'] else 'companion_material', 'actor_id': aid},
                **({'input_schema': deepcopy(option['input_schema'])} if option.get('input_schema') else {})}
                for key, option in available.items() if row['control'] in ('player', 'autonomous_player')]
        default_id = (primary or {}).get('actor_id')
        if active and not any(row['actor_id'] == default_id and row['can_control'] for row in actors):
            default_id = next((row['actor_id'] for row in actors if row['can_control']), None)
        companions = [row['actor_id'] for row in actors if row['control'] == 'autonomous_player']
        shared = s.state.get('inventory') or {}
        return {'ok': True, 'scope': self.scope(s), 'revision': s.revision,
                'controlled_actor_id': default_id, 'actors': actors, 'public_by_actor': public_by_actor,
                'options_by_actor': options_by_actor, 'owned_items_by_actor': owned,
                'shared_inventory': {'ownership': 'shared', 'gold': shared.get('gold'), 'items': [
                    {'item_id': name, 'name': name, 'quantity': item.get('数量') if isinstance(item, dict) else item,
                     'ownership': 'shared'} for name, item in (shared.get('items') or {}).items()]},
                'public': None if active else public_by_actor.get(default_id),
                'options': options_by_actor.get(default_id, []), 'companion': self.intents.summary(s),
                'companion_options': options_by_actor.get(companions[0], []) if len(companions) == 1 else [],
                'pending': self.pending.view(s), 'openings': self.openings.list(s)}

    def view(self, scope):
        with self.locked() as s:
            self.check_scope(s, scope, read=True)
            return self._view(s)

    def preview(self, body):
        with self.locked() as s:
            if (type(body) is not dict or not {'scope', 'expected_revision', 'command'} <= set(body)
                    or set(body) - {'scope', 'expected_revision', 'command', 'actor_id'}):
                self.error('WORLD_INTENT', '预览只核本次已选择的动作。', 422)
            self.check_scope(s, body['scope']); self.revision(s, body)
            self.pending.require_idle(s)
            if self.host.play._combat_active(s): self.error('WORLD_COMBAT_ACTIVE', '当前人物由真实战斗掌权，请从战斗入口行动。')
            actor = self.resolve_actor(s, body.get('actor_id'), controlled=True)
            command = self.command(s, body['command'], name=actor['name']); bridge, pack = self.binding(s)
            return {'ok': True, 'scope': self.scope(s), 'revision': s.revision, 'actor_id': actor['actor_id'],
                    'preview': bridge.world_preview(s.state, pack, scope=self.cscope(s), command=command,
                        module_permission=self.module_permission(s, command))}

    def revision(self, s, body):
        if type(body.get('expected_revision')) is not int or body['expected_revision'] != s.revision:
            self.error('REVISION_MISMATCH', '手札已有变化，请重新查看后再确认。')

    @staticmethod
    def signature(body):
        return digest({k: v for k, v in body.items() if k not in ('scope', 'expected_revision', 'request_id')})

    def _owner(self, s, rid):
        return next((e for e in reversed(s.effective_view()) if e['type'] == 'world.runtime' and e.get('request_id') == rid
            and e.get('source') == 'engine' and (e.get('payload') or {}).get('application_request')), None)

    @staticmethod
    def public_outcome(mechanical):
        result = mechanical['result']
        if result.get('kind') != 'module_check':
            # Full C source events (including private save DC/source packets)
            # stay in the durable mechanical original, not the HTTP outcome.
            return {k: deepcopy(v) for k, v in result.items() if k not in ('roll_refs', 'events')}
        rolls = {row['roll_id']: row['outcome'] for row in mechanical['rolls']['operation']}
        checks = []
        for row in result['checks']:
            value = {k: deepcopy(row[k]) for k in ('check_id', 'actor_id', 'ability', 'skill', 'method', 'success', 'total')}
            value['rolls'] = [{k: deepcopy(v) for k, v in rolls[ref].items()
                if k in ('method', 'faces', 'selection', 'kept_index', 'modifier', 'total', 'code', 'success')}
                for ref in row['roll_refs']]
            checks.append(value)
        return {'kind': result['kind'], 'actor_id': result['actor_id'], 'target_id': result['target_id'], 'attempt_completed': result['attempt_completed'],
                'checks': checks}

    def _status(self, s, rid):
        base = {'ok': True, 'scope': self.scope(s), 'request_id': rid, 'committed': False}
        if getattr(s, 'storage_pending', None) is not None and s.storage_pending.get('request_id') == rid:
            return base | {'status': 'local_pending', 'models_required': False, 'recovery': 'game.open'}
        pending = self.pending.status(s, rid)
        if pending is not None: return pending
        opening = self.openings.status(s, rid)
        if opening is not None: return opening
        response = self.pending.response_status(s, rid)
        if response is not None: return response
        companion = self.intents.status(s, rid)
        if companion is not None: return companion
        event = self._owner(s, rid)
        if event is None: return base | {'status': 'not_found'}
        bridge, pack = self.binding(s)
        if self.host.play._combat_active(s):
            # An immutable old result is readable while the next real battle
            # owns the actors. It grants no authority for a world write.
            saved = [row for row in (s.state.get('common_world') or {}).get('receipts', []) if row.get('request_id') == rid]
            original = {'recorded': len(saved) == 1, 'receipt': saved[0] if len(saved) == 1 else None}
        else: original = bridge.world_result(s.state, pack, scope=self.cscope(s), request_id=rid)
        receipt = original['receipt']
        if not original['recorded'] or digest(receipt) != digest(event['payload'].get('receipt')):
            return base | {'status': 'unknown'}
        mechanical = event['payload']['mechanical_proposal']
        consequence = None
        if mechanical['command']['action'] == 'check':
            application = event['payload']['application_request']; b = self.host.play._lib()
            if self.host.play._combat_active(s):
                actor = mechanical['source_evidence']['actor_id']
                name = next(name for name, unit in s.state['party'].items() if unit['entity_id'] == actor)
                a = replace(self.host.play._authority(s, b, world=False), actor_id=actor, actor_name=name)
            else: a = self.authority(s, b, mechanical['source_evidence']['actor_id'])
            try: saved = b.request_status(s.state, a, rid)
            except b.PlayError: return base | {'status': 'unknown'}
            module_receipt = saved.get('receipt')
            if (not saved.get('found') or not module_receipt
                    or module_receipt.get('receipt_id') != application.get('module_receipt_id')
                    or digest(module_receipt) != application.get('module_receipt_sha256')
                    or self.host.play._anchor(s, rid, module_receipt) is None):
                return base | {'status': 'unknown'}
            consequence = {k: deepcopy(module_receipt['result'][k]) for k in ('kind', 'success', 'additional_seconds')}
        return base | {'status': 'committed', 'committed': True, 'mechanical_committed': True,
            'result': {'kind': 'world_action_completed', 'action': mechanical['command']['action'],
                'operation_key': mechanical['operation_key'], 'duration_seconds': mechanical['duration_seconds'],
                'outcome': self.public_outcome(mechanical),
                **({'module_consequence': consequence} if consequence is not None else {})},
            'event_id': event['event_id'], 'revision': s.revision}

    def request_status(self, scope, rid):
        with self.locked(pending=True) as s:
            self.check_scope(s, scope, read=True); self.host._require_request_id({'request_id': rid})
            return self._status(s, rid)

    def perform(self, s, body, command, *, authority='player', choice=None, continuation=None,
                response_body=None, response_choice=None, actor_context=None):
        if actor_context is None:
            self.host.action_story.require_idle(s)
        else:
            self.host.actor_actions.require_current(s, actor_context)
        public_context = self.host.action_story.public_context(s)
        bridge, pack = self.binding(s); b = self.host.play._lib(); a = self.authority(s, b, command['actor_id'])
        policy = bridge.world_operation_policy(pack)
        permission = self.module_permission(s, command)
        rest_source = None
        if command['action']=='rest' and pack.source_material.get('world_spells_passives') is not None:
            rest_source = self.host.play._call(b, 'world_rest_scene_source', s.state, a, kind=command['kind'])
        if continuation is None:
            pre = bridge.world_preview(s.state, pack, scope=self.cscope(s), command=command, authority=authority,
                module_permission=permission)
            if not pre['legal']:
                reason = pre['reasons'][0] if pre['reasons'] else {}
                self.error(reason.get('code', 'WORLD_ACTION_UNAVAILABLE'), reason.get('detail', '这项动作目前无法执行。'))
            if pre.get('disposition') == 'encounter':
                return self.openings.start(s, body, command, pre, choice=choice)
        self.host.play._call(b, 'world_operation_preflight_clock', s.state, a, request_id=body['request_id'])
        mechanical = bridge.propose_world_operation(s.state, pack, scope=self.cscope(s),
            request_id=body['request_id'] + ':owner', command=command,
            provider=self.host._runtime_modules()[0].provider(self.host), authority=authority, module_permission=permission,
            **({'rest_scene_source': rest_source} if rest_source is not None else {}),
            **({'continuation': continuation} if continuation is not None else {}))
        if mechanical.get('status') == 'pending':
            return self.pending.capture(s, body, mechanical['frame'], command=command, authority=authority,
                choice=choice, response_body=response_body, response_choice=response_choice)
        binding = self.host.play._call(b, 'world_operation_binding', s.state, a, request_id=body['request_id'], mechanical=mechanical, policy_revision=policy)
        source = self.host.play._call(b, 'world_source_from_c', bridge.world_operation_time_source(s.state, mechanical, pack, binding=binding))
        clock = self.host.play._call(b, 'propose_world_operation_time', s.state, a, source, mechanical=mechanical, policy_revision=policy)
        finished = bridge.finish_world_operation(s.state, mechanical, pack, clock_proposal=clock)
        if finished.get('replayed') or not finished['drafts']: self.error('WORLD_RESULT_RECORDED', '原结果已记录，请查询原操作。')
        drafts = list(clock['drafts']) + deepcopy(finished['drafts'])
        work = finished['state']; application = {'kind': body['kind'], 'input_sha256': self.signature(body)}
        if command['action'] == 'check':
            consequence = self.host.play._call(b, 'propose_world_operation_consequence', s.state, a,
                mechanical=mechanical, clock_proposal=clock, world_proposal=finished, module_permission=permission)
            if consequence.get('replayed') or not consequence.get('drafts'):
                self.error('WORLD_RESULT_RECORDED', '原物件结果已记录，请查询原操作。')
            work = consequence['state']; drafts += deepcopy(consequence['drafts'])
            application.update(module_receipt_id=consequence['receipt']['receipt_id'],
                module_receipt_sha256=digest(consequence['receipt']))
        elif mechanical['operation_key'] in ('rest.short', 'rest.long') and pack.source_material.get('world_spells_passives') is not None:
            consequence = self.host.play._call(b, 'propose_world_rest_consequence', s.state, a,
                mechanical=mechanical, clock_proposal=clock, world_proposal=finished)
            work = consequence['state']; drafts += deepcopy(consequence['drafts'])
        elif command['action'] == 'contact':
            consequence = self.host.play._call(b, 'propose_world_contact_consequence', s.state, a,
                mechanical=mechanical, clock_proposal=clock, world_proposal=finished)
            work = consequence['state']; drafts += deepcopy(consequence['drafts'])
        owner = next(d for d in drafts if d['type'] == 'world.runtime')
        owner['payload']['application_request'] = application
        owner['event_id'] = ev.new_ulid()
        owner['request_id'] = body['request_id']
        if choice is not None:
            self.intents.attach_execution(s, work, choice, body['request_id'], owner['event_id'])
        if response_body is not None:
            self.pending.attach_response(s, work, drafts, response_body, body['request_id'], response_choice)
        public_receipt = self.host.action_story.world_draft(s, owner, mechanical, command, public_context,
            self.host.action_story.public_context(s, state=work))
        if public_receipt is not None:
            drafts.append(public_receipt)
        work.pop('world_action_pending', None)
        s.state = work
        committed = self.host._commit(s, drafts, request_id=body['request_id'], state_changed=True)
        self.host.action_story.after_commit(s, committed)
        return self._status(s, response_body['request_id'] if response_body is not None else body['request_id'])

    def act(self, body):
        with self.locked() as s:
            if type(body) is not dict: self.error('WORLD_INTENT', '本次操作缺少固定身份。', 422)
            self.host._require_request_id(body); self.check_scope(s, body.get('scope'))
            response = self.pending.replay_response(s, body)
            if response is not None: return response
            response = self.openings.replay_continue(s, body)
            if response is not None: return response
            existing = self.pending.current(s)
            if existing is not None and existing['owner_request_id'] == body['request_id']:
                if existing['input_sha256'] != self.signature(body): self.error('REQUEST_REUSE', '原动作不能换成另一项内容。')
                return self.pending.status(s, body['request_id']) | {'replayed': True}
            if body['request_id'] in (s.state.get('world_openings') or {}):
                return self.openings.replay(s, body)
            old = self._owner(s, body['request_id'])
            if old is not None:
                if old['payload']['application_request']['input_sha256'] != self.signature(body):
                    self.error('REQUEST_REUSE', '原请求已经用于另一项内容，请查询原结果。')
                return self._status(s, body['request_id']) | {'replayed': True}
            if self.intents.recorded(s, body['request_id']): return self.intents.replay(s, body)
            self.host._runtime_guard_terminal_read(s)
            self.revision(s, body); kind = body.get('kind')
            if kind == 'pending_response': return self.pending.respond(s, body)
            if kind == 'opening_continue': return self.openings.continue_request(s, body)
            if self.host.play._combat_active(s): self.error('WORLD_COMBAT_ACTIVE', '当前人物由真实战斗掌权，请从战斗入口行动。')
            try: self.host.runtime_intents.require_decision_resolved(s)
            except Exception as exc:
                if getattr(exc, 'code', None): self.error(exc.code, getattr(exc, 'detail', str(exc)))
                raise
            if kind == 'command':
                self.pending.require_idle(s)
                if (not {'request_id', 'scope', 'expected_revision', 'kind', 'command'} <= set(body)
                        or set(body) - {'request_id', 'scope', 'expected_revision', 'kind', 'command', 'actor_id'}):
                    self.error('WORLD_INTENT', '本次动作字段不完整。', 422)
                actor = self.resolve_actor(s, body.get('actor_id'), controlled=True)
                return self.perform(s, body, self.command(s, body['command'], name=actor['name']))
            if kind == 'companion_material': return self.intents.save_material(s, body)
            if kind == 'companion_request': return self.intents.form(s, body)
            if kind == 'companion_continue': return self.intents.execute(s, body)
            self.error('WORLD_INTENT', '请选择明确的当前游玩操作。', 422)

    def recover(self, s):
        self.intents.recover(s)


def install_world_routes(app, host):
    from fastapi import Request
    from starlette.concurrency import run_in_threadpool
    from .app import _json_body
    @app.get('/play/world')
    def world_view(request: Request):
        q = request.query_params
        if set(q) != {'game_id', 'branch_id'} or any(len(q.getlist(k)) != 1 for k in q):
            host.world_actions.error('WORLD_SCOPE', '查看需要当前手札和分支。', 422)
        return host.world_actions.view(dict(q))
    @app.post('/play/world/preview')
    async def world_preview(request: Request):
        return await run_in_threadpool(host.world_actions.preview, await _json_body(request))
    @app.post('/play/world/act')
    async def world_act(request: Request):
        return await run_in_threadpool(host.world_actions.act, await _json_body(request))
    @app.get('/play/world/requests/{rid}')
    def world_status(rid: str, request: Request):
        q = request.query_params
        if set(q) != {'game_id', 'branch_id'} or any(len(q.getlist(k)) != 1 for k in q):
            host.world_actions.error('WORLD_SCOPE', '查询需要原手札和分支。', 422)
        return host.world_actions.request_status(dict(q), rid)
