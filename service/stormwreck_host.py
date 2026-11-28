"""Scoped application adapter for the pure ordinary-play owner.

Host alone commits. A B receipt in memory is not a durable result: status also
requires the matching engine.play envelope in the fsynced effective event log.
"""
from copy import deepcopy
from dataclasses import replace
import hashlib
import importlib
import json


def _json(value):
    return json.loads(json.dumps(value, ensure_ascii=False, allow_nan=False))


def _sha(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
        separators=(",", ":"), allow_nan=False).encode('utf8')).hexdigest()


class StormwreckHost:
    def __init__(self, host): self.host = host

    def _error(self, code, detail, status=409, **extra):
        from .host import HostError
        raise HostError(code, status, detail, **extra)

    def _lib(self):
        try: return importlib.import_module('service.stormwreck_play')
        except (ImportError, OSError, RuntimeError) as exc:
            self._error('PLAY_UNAVAILABLE', '本章的玩法资料暂未准备好，请保留当前手札。', 503)

    def consume_battle_result(self, s):
        """Finish only an actual durable C4 victory; opening may resume this tail."""
        with self.host.lock:
            record = s.state.get('combat_runtime') or {}; runtime = record.get('state') or {}
            if (record.get('execution_profile') != 'common.dual_space.v3'
                    or runtime.get('combat', {}).get('phase') != 'ended'
                    or (s.state.get('campaign') or {}).get('module_id') != 'stormwreck'):
                return None
        from .runtime_bindings import operation
        with self.host.lock, operation(s):
            record = s.state.get('combat_runtime') or {}; runtime = record.get('state') or {}
            if (record.get('execution_profile') != 'common.dual_space.v3'
                    or runtime.get('combat', {}).get('phase') != 'ended'
                    or (s.state.get('campaign') or {}).get('module_id') != 'stormwreck'):
                return None
            events = s.effective_view(); combat_id = record['combat_id']; current = runtime['scope']
            starts = [e for e in events if e.get('source') == 'engine' and e['type'] == 'combat.runtime'
                and e.get('payload', {}).get('kind') == 'combat_start'
                and e['payload'].get('combat_id') == combat_id
                and e['payload'].get('module_encounter', {}).get('encounter_id') in (
                    'stormwreck.shipwreck.captain', 'stormwreck.shipwreck.lower', 'stormwreck.shipwreck.harpy')]
            if not starts: return None
            terminal = [e for e in runtime['events'] if e.get('payload', {}).get('type') == 'combat_ended']
            if len(terminal) == 1 and terminal[0]['payload'].get('reason') not in ('victory', 'foes_down', 'enemies_defeated'):
                return None
            rid = None
            try:
                if len(starts) != 1 or len(terminal) != 1:
                    self._error('BATTLE_RESULT_REQUIRED', '原开战和实际终局来源需要核对。')
                world = s.state.get('common_world') or {}
                anchor = world.get('origin_source') if world.get('contract_version') == 'common-world/3' else world.get('transfer_anchor') or {}
                binding_key = 'origin_source_id' if world.get('contract_version') == 'common-world/3' else 'transfer_id'
                anchor_id = anchor.get('source_id') if binding_key == 'origin_source_id' else anchor.get('transfer_id')
                ends = [e for e in events if e.get('source') == 'engine' and e['type'] == 'combat.runtime'
                    and e.get('request_id') == terminal[0]['request_id'] and e.get('payload', {}).get('kind') == 'combat_end'
                    and e['payload'].get('world_binding', {}).get(binding_key) == anchor_id
                    and all(e.get(key) == current[key] for key in ('game_id', 'branch_id', 'scene_id'))]
                if len(ends) != 1:
                    self._error('BATTLE_SOURCE_REQUIRED', '实际胜利尚缺同次耐久结束与世界转移来源。')
                start, end = starts[0], ends[0]
                rid = 'battle-consume.' + end['event_id']
                self.host._require_game()
                b = self._lib(); authority = self._authority(s, b)
                intent = {'request_id': rid, 'action_id': 'battle.consume',
                    'target_id': start['payload']['module_encounter']['id'], 'parameters': {'event_id': end['event_id']}}
                original = self._call(b, 'request_status', s.state, authority, rid)
                if original.get('found'):
                    receipt = original['receipt']
                    if receipt.get('intent_sha256') != _sha(intent) or self._anchor(s, rid, receipt) is None:
                        self._error('PLAY_RESULT_UNCONFIRMED', '原固定战果仍待本地对账。')
                    return {'request_id': rid, 'replayed': True, 'result': deepcopy(receipt['result'])}
                _, pack = self.host._runtime_pack(s); selected = self.host._runtime_executor(s, pack)
                summary = selected.final_battle(runtime, pack)
                if (summary.get('phase') != 'ended' or summary.get('fully_resolved') is not True
                        or summary.get('outcome') != 'victory'):
                    self._error('BATTLE_RESULT_REQUIRED', '实际战斗尚未形成完整胜利结果。')
                authority = replace(authority, battle_bindings=(b.BattleBinding(start['event_id'], end['event_id'], summary),))
                proposal = self._call(b, 'propose', s.state, authority, intent)
                if proposal.get('replayed') or not proposal.get('drafts'):
                    self._error('PLAY_RESULT_UNCONFIRMED', '新固定战果缺少同次保存草稿。')
                s.state = proposal['state']
                self.host._commit(s, proposal['drafts'], request_id=rid, state_changed=True)
                status = self._status(s, rid, b)
                if status.get('status') != 'committed':
                    self._error('PLAY_RESULT_UNCONFIRMED', '固定战果已提交，仍待本地确认。')
                return {'request_id': rid, 'replayed': False, 'result': deepcopy(status['result'])}
            except Exception as exc:
                self.host.log.exception('durable C4 victory consequence pending combat=%s request=%s', combat_id, rid)
                self._error('BATTLE_CONSEQUENCE_PENDING', '胜利和人物结果已经保存；本地战果尚未补齐，请重新打开当前手札恢复。',
                    503, request_id=rid, mechanical_committed=True, recovery='game.open', models_required=False,
                    cause_code=getattr(exc, 'code', type(exc).__name__))

    def _scope(self, s):
        return {'game_id': s.game_id, 'branch_id': s.branch_id, 'session_id': s.session_id}

    def _read_scope(self, s, value):
        if type(value) is not dict or value != {'game_id': s.game_id, 'branch_id': s.branch_id}:
            self._error('PLAY_SCOPE', '这次查看属于另一份手札或分支。')

    def _write_scope(self, s, value):
        if type(value) is not dict or value != self._scope(s):
            self._error('PLAY_SCOPE', '手札或打开会话已经改变，请重新查看后再操作。')

    def _authority(self, s, lib, *, world=True, actor_id=None):
        scene = (s.scene or {}).get('scene_id')
        if not scene: self._error('PLAY_SCENE_REQUIRED', '当前手札缺少实际场景，请先核对保存记录。')
        actors = []
        for name, unit in (s.state.get('party') or {}).items():
            level = sum(c.get('level', 0) for c in (unit.get('build') or {}).get('classes') or [])
            actors.append(lib.Actor(actor_id=unit.get('entity_id'), name=name, level=level))
        from .party_control import member
        selected_actor = member(s.state, actor_id)
        me = next((p for p in actors if p.actor_id == (selected_actor or {}).get('actor_id')), None)
        if me is None: self._error('PLAY_PARTY', '当前队伍没有已确认的玩家角色。')
        material = None
        if world and s.state.get('common_world') is not None:
            _, pack = self.host._runtime_pack(s)
            selected = self.host._runtime_executor(s, pack)
            try:
                material = selected.world_material(s.state, pack, {
                    'game_id': s.game_id, 'branch_id': s.branch_id, 'scene_id': scene})
            except self.host._runtime_modules()[1] as exc:
                self.host._runtime_rule_error(exc, None)
        authority = lib.Authority(game_id=s.game_id, branch_id=s.branch_id, revision=s.revision,
            scene_id=scene, location_id=(s.state.get('campaign') or {}).get('location'), room_id=None,
            actor_id=me.actor_id, actor_name=me.name, party=tuple(actors),
            effective_events=tuple(deepcopy(s.effective_view())),
            party_capabilities=tuple(material['capabilities']) if material else (),
            traversal_capabilities=tuple(material['traversals']) if material else (),
            world_parties=(material['world_party'],) if material else ())
        if hasattr(lib, 'resident_presences'):
            authority = replace(authority, npc_presences=lib.resident_presences(s.state, authority))
        return authority

    def begin_clock_options(self, s):
        value = self._journey_call(s, 'view')
        return {'required': value['clock'] is None,
                'declarations': [{'id': row['id'], 'name': row['name'],
                    'detail': '采用本模组的开局时间制作约定；这次开战不会额外增加时间。'}
                    for row in value['clock_declarations']]}

    def begin_clock_preflight(self, s, body):
        lib, declaration = self._lib(), body.get('clock_declaration_id')
        authority = self._authority(s, lib, world=False)
        if 'world_clock' in s.state:
            if declaration is not None:
                self._error('CLOCK_ALREADY_SET', '本手札已有时间记录；本场沿用当前时间。')
            return None
        if type(declaration) is not str or not declaration:
            self._error('CLOCK_DECLARATION_REQUIRED', '请先明确采用开局时间，再确认开战。')
        self._call(lib, 'declaration_preflight', s.state, authority,
            request_id=body['request_id'], declaration_id=declaration)
        return declaration

    def prepare_begin_clock(self, s, body, record, declaration):
        if declaration is None: return None
        lib = self._lib(); authority = self._authority(s, lib, world=False)
        source = self._call(lib, 'begin_source', authority, body['request_id'], record)
        return self._call(lib, 'declare_clock', s.state, authority,
            request_id=body['request_id'], declaration_id=declaration, begin=source, record=record)

    @staticmethod
    def begin_clock_binding(proposal):
        receipt = proposal['receipt']; proof = receipt['begin_proof']
        return {'clock_operation_id': receipt['owned_source']['op_id'],
                'clock_receipt_id': receipt['receipt_id'],
                'runtime_begin_event_id': proof['runtime_begin_event_id'],
                'runtime_begin_fingerprint': proof['runtime_begin_fingerprint'],
                'content_pin': proof['content_pin']}

    def combat_clock_preflight(self, s, request_id):
        record = s.state.get('combat_runtime') or {}
        if (record.get('runtime_version') not in ('2.1.0', '2.2.0')
                or (s.state.get('campaign') or {}).get('module_id') != 'stormwreck'):
            return
        lib = self._lib()
        self._call(lib, 'combat_preflight', s.state, self._authority(s, lib, world=False), request_id)

    def runtime_time(self, s, before_record, proposal, request_id, selected, pack):
        """Compose actual C round/end, B clock and C transfer before one commit."""
        if (before_record.get('runtime_version') not in ('2.1.0', '2.2.0')
                or (s.state.get('campaign') or {}).get('module_id') != 'stormwreck'):
            return None
        own = proposal.get('events') or []
        ids = {row['event_id'] for row in own}
        after = proposal['state']
        terminal = any((row.get('payload') or {}).get('type') == 'combat_ended' for row in own)
        completed_round = any(row['event_id'] in ids for row in after['clock']['slices'])
        if not terminal and not completed_round: return None
        lib = self._lib(); authority = self._authority(s, lib, world=False)
        binding = self._call(lib, 'combat_binding', s.state, authority,
            request_id=request_id, transaction=proposal['transaction'], runtime=after)
        consumed = self._call(lib, 'consumed_combat_segments', s.state, authority, before_record['combat_id'])
        source = self._call(lib, 'source_from_c', selected.combat_time_source(
            before_record['state'], proposal, pack, binding=binding, consumed_segments=consumed))
        clock = self._call(lib, 'propose_combat_time', s.state, authority, source,
            transaction=proposal['transaction'], runtime=after)
        if clock.get('continuation_authorized') is not True or clock.get('replayed'):
            self._error('CLOCK_RESULT_RECORDED', '原时间结果已经保存，不能借它再次提交机械结果。')
        record = deepcopy(before_record); record['state'] = deepcopy(after)
        work = deepcopy(clock['state']); work['combat_runtime'] = record
        payload = {'clock_binding': deepcopy(clock['owner_binding'])}
        drafts = list(clock['drafts'])
        if terminal:
            transfer = selected.propose_world_transfer(s.state, before_record['state'], proposal, pack,
                record=record, clock_proposal=clock, consumed_segments=consumed)
            work = transfer['state']; payload['world_binding'] = deepcopy(transfer['world_binding'])
            drafts += transfer['drafts']
        return {'state': work, 'drafts': drafts, 'payload': payload}

    def _world_tick(self, s, proposal, request_id, *, scene_id=None, continuation=None):
        if s.state.get('common_world') is None: return proposal
        if not any(row.get('type') == 'engine.journey' for row in proposal.get('drafts') or []):
            return proposal
        _, pack = self.host._runtime_pack(s)
        selected = self.host._runtime_executor(s, pack)
        scope = {'game_id': s.game_id, 'branch_id': s.branch_id,
                 'scene_id': scene_id or s.scene['scene_id']}
        receipt = proposal.get('receipt') or {}; position = None
        action = receipt.get('action_id') or (receipt.get('intent') or {}).get('action_id')
        kind = 'room' if action == 'room.enter' else 'journey' if action == 'journey.travel' and proposal.get('scene_transition') else None
        if kind is not None and (s.state.get('common_world') or {}).get('execution_profile') == 'common.dual_space.v3':
            position = {'contract_version': 'common-world-position-source/1', 'kind': kind,
                'receipt': deepcopy(receipt),
                'participants': sorted(unit['entity_id'] for unit in s.state['party'].values())}
        try:
            tick = selected.propose_world_tick(s.state, pack, scope=scope, request_id=request_id,
                clock_proposal=proposal, provider=self.host._runtime_modules()[0].provider(self.host),
                **({'position_source': position} if position is not None else {}),
                **({'continuation': continuation} if continuation is not None else {}))
        except self.host._runtime_modules()[1] as exc:
            self.host._runtime_rule_error(exc, request_id)
        if tick.get('replayed'): self._error('WORLD_RESULT_RECORDED', '原世界结果已经保存，请查询原操作。')
        if tick.get('status') == 'pending':
            return {'world_pending': deepcopy(tick['pending']), 'state': deepcopy(s.state), 'drafts': []}
        return {**proposal, 'state': tick['state'], 'drafts': list(proposal['drafts']) + list(tick['drafts']),
                'world_receipt': tick['receipt']}

    def _call(self, lib, function, *args, **kwargs):
        try: return getattr(lib, function)(*args, **kwargs)
        except lib.PlayError as exc:
            self._error(exc.code, exc.detail, 422 if exc.code in ('PLAY_INTENT', 'PLAY_PARAMETERS', 'PLAY_ACTION') else 409, **exc.data)

    def _safe_view(self, value):
        out = deepcopy(value)
        # Source originals/catalogue and private provenance remain server-owned.
        for item in out.get('objects') or []: item.pop('source', None)
        if isinstance(out.get('materials'), dict): out['materials'].pop('gm', None)
        visible = {item.get('id') for key in ('objects', 'quests') for item in out.get(key) or []}
        visible |= {item.get('target_id') for item in out.get('actions') or []}
        if 'pending' in out: out['pending'] = [item for item in out['pending'] if item.get('id') in visible]
        return out

    def _view(self, s, lib=None, *, actor_id=None):
        lib = lib or self._lib()
        value = self._call(lib, 'view', s.state, self._authority(s, lib, actor_id=actor_id))
        if self._combat_active(s):
            for action in value.get('actions') or []:
                action.update(executable=False, block={'code': 'PLAY_COMBAT_ACTIVE', 'detail': '先完成当前战斗，再进行普通探索操作。'})
        return {'ok': True, 'scope': self._scope(s), 'revision': s.revision, 'view': self._safe_view(value)}

    @staticmethod
    def _combat_active(s):
        runtime = (s.state.get('combat_runtime') or {}).get('state') or {}
        return bool((s.state.get('combat') or {}).get('active')
                    or runtime and (runtime.get('combat') or {}).get('phase') != 'ended')

    def view(self, scope):
        with self.host.lock:
            s = self.host._require_game(); self._read_scope(s, scope)
            return self._view(s)

    def _intent(self, value):
        if (type(value) is not dict or not {'request_id', 'action_id', 'target_id'} <= set(value)
                or not set(value) <= {'request_id', 'action_id', 'target_id', 'parameters'}):
            self._error('PLAY_INTENT', '只选择已返回的操作、对象和参数。', 422)
        self.host._require_request_id(value)
        if (any(type(value.get(k)) is not str or not 0 < len(value[k]) <= 128 for k in ('request_id', 'action_id', 'target_id'))
                or type(value.get('parameters', {})) is not dict
                or any(type(k) is not str or type(v) is not str or not 0 < len(v) <= 128 for k, v in value.get('parameters', {}).items())):
            self._error('PLAY_PARAMETERS', '操作身份或参数不完整。', 422)
        return {k: value[k] for k in ('request_id', 'action_id', 'target_id')} | {'parameters': deepcopy(value.get('parameters') or {})}

    def _body(self, s, body):
        if (type(body) is not dict or not {'scope', 'expected_revision', 'intent'} <= set(body)
                or set(body) - {'scope', 'expected_revision', 'intent', 'actor_id'}):
            self._error('PLAY_INTENT', '请从当前页面选择操作，不接收额外场景结果。', 422)
        self._write_scope(s, body['scope'])
        if type(body['expected_revision']) is not int:
            self._error('VALIDATION', '手札修订必须是整数。', 422)
        self.host.world_actions.resolve_actor(s, body.get('actor_id'), controlled=True)
        return self._intent(body['intent'])

    def _request_actor(self, s, rid):
        requested = self.host.actor_actions.request_for(s, rid)
        if requested is not None:
            return requested['payload']['actor_id']
        for event in reversed(s.effective_view()):
            if event.get('request_id') == rid and event.get('type') in ('engine.play', 'engine.journey'):
                return event['payload'].get('actor_id') or (event['payload'].get('receipt') or {}).get('actor_id')
        return None

    def _same_actor(self, s, rid, actor_id):
        original = self._request_actor(s, rid)
        if original is not None and original != actor_id:
            self._error('PLAY_REQUEST_CONFLICT', '原请求已绑定另一位实际行动者。')

    def _admit(self, s, actor_context):
        if actor_context is None:
            self.host.action_story.require_idle(s)
        else:
            self.host.actor_actions.require_current(s, actor_context)

    def _play_receipt(self, s, drafts, rid, actor_id, before_view, before_inventory):
        source = next(row for row in drafts if row['type'] == 'engine.play')
        source['request_id'] = rid; source['payload']['actor_id'] = actor_id
        duration = next(((row.get('payload') or {}).get('receipt', {}).get('duration_seconds')
                         for row in drafts if row['type'] == 'engine.journey'), None)
        return self.host.action_story.play_draft(s, source, before_view, before_inventory, duration)

    def _anchor(self, s, rid, receipt, event_type='engine.play'):
        signature = _sha(receipt)
        for event in reversed(s.effective_view()):
            payload = event.get('payload') or {}
            if (event.get('source') == 'engine' and event.get('type') == event_type
                    and event.get('game_id') == s.game_id and event.get('request_id') == rid
                    and payload.get('receipt_id') == receipt.get('receipt_id')
                    and payload.get('receipt_sha256') == signature and _sha(payload.get('receipt')) == signature):
                # effective_view is assembled only from EventLog's fsynced rows.
                return event
        return None

    def _status(self, s, rid, lib):
        pending = self.host.world_actions.pending.current(s)
        if pending is not None and pending['entry_kind'] == 'play' and pending['owner_request_id'] == rid:
            return self.host.world_actions.pending.status(s, rid)
        pending = getattr(s, 'storage_pending', None)
        if pending is not None and pending.get('request_id') == rid:
            return {'ok': True, 'scope': self._scope(s), 'request_id': rid, 'status': 'local_pending',
                    'committed': False, 'models_required': False, 'recovery': 'game.open'}
        try:
            result = lib.request_status(s.state, self._authority(s, lib, actor_id=self._request_actor(s, rid)), rid)
        except lib.PlayError:
            return {'ok': True, 'scope': self._scope(s), 'request_id': rid, 'status': 'unknown', 'committed': False}
        receipt = result.get('receipt')
        if not result.get('found'):
            return {'ok': True, 'scope': self._scope(s), 'request_id': rid, 'status': 'not_found', 'committed': False}
        anchor = self._anchor(s, rid, receipt)
        if anchor is None:
            return {'ok': True, 'scope': self._scope(s), 'request_id': rid, 'status': 'unknown', 'committed': False}
        return {'ok': True, 'scope': self._scope(s), 'request_id': rid, 'status': 'committed', 'committed': True,
                'receipt': deepcopy(receipt), 'result': deepcopy(receipt.get('result')), 'event_id': anchor['event_id'],
                'revision': s.revision}

    def request_status(self, scope, rid):
        with self.host.lock:
            self.host._require_ready()
            s = self.host.session
            if s is None: self._error('NO_GAME_OPEN', '没有打开的手札。')
            self._read_scope(s, scope); self.host._require_request_id({'request_id': rid})
            return self._status(s, rid, self._lib())

    def preview(self, body):
        with self.host.lock:
            s = self.host._require_game(); intent = self._body(s, body)
            if body['expected_revision'] != s.revision: self._error('REVISION_MISMATCH', '手札已有变化，请重新查看。')
            if self._combat_active(s): self._error('PLAY_COMBAT_ACTIVE', '先完成当前战斗，再进行普通探索操作。')
            lib = self._lib()
            return {'ok': True, 'scope': self._scope(s), 'revision': s.revision,
                    'preview': self._call(lib, 'preview', s.state, self._authority(s, lib, actor_id=body.get('actor_id')), intent)}

    def act(self, body, *, actor_context=None):
        with self.host.lock:
            s = self.host._require_game(); intent = self._body(s, body)
            lib, rid = self._lib(), intent['request_id']
            actor = self.host.world_actions.resolve_actor(s, body.get('actor_id'), controlled=True)
            self._same_actor(s, rid, actor['actor_id'])
            authority = self._authority(s, lib, actor_id=actor['actor_id'])
            pending = self.host.world_actions.pending.current(s)
            if pending is not None and pending['owner_request_id'] == rid:
                if pending['input_sha256'] != self.host.world_actions.signature(body):
                    self._error('PLAY_REQUEST_CONFLICT', '原动作不能换成另一项内容。')
                return self._status(s, rid, lib) | {'replayed': True}
            self.host.world_actions.pending.require_idle(s)
            old = self._call(lib, 'request_status', s.state, authority, rid)
            if old.get('found'):
                if old['receipt'].get('intent_sha256') != _sha(intent):
                    self._error('PLAY_REQUEST_CONFLICT', '原操作号已经用于另一项内容，请查询原结果。')
                result = self._status(s, rid, lib)
                if result['status'] != 'committed': self._error('PLAY_RESULT_UNCONFIRMED', '原结果仍待本地确认，请查询原操作。')
                return {**result, 'replayed': True, 'view': self._view(s, lib, actor_id=actor['actor_id'])['view']}
            if body['expected_revision'] != s.revision: self._error('REVISION_MISMATCH', '手札已有变化，请重新预览。')
            if self._combat_active(s): self._error('PLAY_COMBAT_ACTIVE', '先完成当前战斗，再进行普通探索操作。')
            self._admit(s, actor_context)
            self.host._runtime_guard_legacy(s, '普通探索/物件操作')
            before_view = self._view(s, lib, actor_id=actor['actor_id'])['view']
            before_inventory = deepcopy((s.state.get('inventory') or {}).get('items') or {})
            proposal = self._call(lib, 'propose', s.state, authority, intent)
            receipt = _json(proposal['receipt'])
            if receipt.get('intent_sha256') != _sha(intent): self._error('PLAY_RECEIPT_INVALID', '玩法回执未绑定本次操作。')
            if proposal.get('replayed'):
                if proposal['state'] != s.state or proposal['drafts']:
                    self._error('PLAY_RECEIPT_INVALID', '原操作重放包含新的状态变化。')
                return {**self._status(s, rid, lib), 'replayed': True, 'view': self._view(s, lib, actor_id=actor['actor_id'])['view']}
            if proposal['state'] == s.state or not proposal['drafts']:
                self._error('PLAY_RECEIPT_INVALID', '新操作缺少同次保存的状态与来源事件。')
            proposal = self._world_tick(s, proposal, rid)
            if proposal.get('world_pending') is not None:
                return self.host.world_actions.pending.capture(s, {**deepcopy(body), 'request_id': rid},
                    proposal['world_pending'], entry_kind='play')
            s.state = proposal['state']
            public_receipt = self._play_receipt(s, proposal['drafts'], rid, actor['actor_id'], before_view, before_inventory)
            committed = self.host._commit(s, proposal['drafts'] + [public_receipt], request_id=rid, state_changed=True)
            self.host.action_story.after_commit(s, committed)
            result = self._status(s, rid, lib)
            if result['status'] != 'committed': self._error('PLAY_RESULT_UNCONFIRMED', '本次结果仍待本地确认，请查询原操作。')
            try: view = self._view(s, lib, actor_id=actor['actor_id'])['view']
            except Exception: view = None
            return {**result, 'replayed': False, 'view': view, 'view_pending': view is None}

    def materials(self, s):
        """Only already-known factual material, never director/author instructions."""
        lib = self._lib()
        source = (s.state.get('campaign') or {}).get('author_initial_source') or {}
        definition = (source.get('definition') or {}).get('definition') or {}
        if definition.get('module_interactions') is False:
            names = list(s.state['party'])
            return {'schema': lib.service.SCHEMA, 'catalog_sha256': lib.service.CATALOG_SHA256,
                'position': {'location_id': (s.state.get('campaign') or {}).get('location'),
                    'current_room_id': definition['room_id'], 'scene_id': s.scene['scene_id']},
                'knowledge_contract': 'stormwreck-module-materials/1', 'known_by': names,
                'player': {'fixed_facts': [], 'facts': []},
                'by_character': {name: {'actor_id': unit['entity_id'], 'known_by': [name], 'fixed_facts': [], 'facts': []}
                    for name, unit in s.state['party'].items()},
                'author_sample': {'fixture_id': source['fixture_id'], 'scene_key': definition['scene_key'],
                    'label': '独立作者规则样本；地点标识是技术承载，不采用原书A1剧情事实。'}}
        value = self._call(lib, 'module_materials', s.state, self._authority(s, lib, world=not self._combat_active(s)))
        return {'schema': value['schema'], 'catalog_sha256': value['catalog_sha256'],
                'position': deepcopy(value['position']),
                'knowledge_contract': 'stormwreck-module-materials/1',
                'known_by': list(value['known_by']), 'player': deepcopy(value['shared']),
                'by_character': deepcopy(value['by_character'])}

    def _journey(self):
        try: return importlib.import_module('service.stormwreck_play.journey')
        except (ImportError, OSError, RuntimeError):
            self._error('JOURNEY_UNAVAILABLE', '这份旅程的路线与时间资料暂未准备好。', 503)

    def clock(self, s):
        if 'world_clock' not in s.state and 'stormwreck_journey' not in s.state:
            return {'tracked': False, 'day': 0, 'minute': 0, 'schema': 'world-clock/1'}
        lib = self._lib()
        value = self._journey_call(s, 'view', authority=self._authority(s, lib, world=not self._combat_active(s)))
        clock = value['clock']
        if clock is None: return {'tracked': False, 'schema': 'world-clock/1'}
        return {'tracked': True, 'schema': 'world-clock/1', **deepcopy(clock),
                'minute': clock['hour'] * 60 + clock['minute'], 'minute_in_hour': clock['minute']}

    def _journey_call(self, s, method, *args, authority=None, **kwargs):
        lib, journey = self._lib(), self._journey()
        try: return getattr(journey, method)(s.state, authority or self._authority(s, lib), *args, **kwargs)
        except lib.PlayError as exc: self._error(exc.code, exc.detail, 409, **exc.data)

    def _journey_view(self, s, *, actor_id=None):
        lib = self._lib(); authority = self._authority(s, lib, actor_id=actor_id)
        value = self._journey_call(s, 'view', authority=authority)
        # The read above obtains fresh C authority and B's actual durable owner
        # bindings. This public label is not a replacement mechanical proof.
        value['world_effects_state'] = 'settled' if s.state.get('common_world') is not None else 'not_connected'
        value['position'] = deepcopy(self._call(lib, 'view', s.state, authority)['position'])
        # Show declared duration/adoption; private original source paragraphs
        # are not needed by the travel chooser or narrative input.
        locations = {row['id']: row['name'].split(' ', 1)[0] for row in self._lib().catalog()['locations']}
        installed_routes = self._journey().ROUTES
        for row in value.get('clock_declarations') or ():
            row.pop('source', None)
            row.pop('tide_period_source', None)
        for row in value['routes']:
            row.pop('source', None)
            destination = installed_routes[row['route_id']]['to']
            label = locations[destination]
            row.update(destination_id=destination, destination_name=label,
                destination_aliases=list(dict.fromkeys([label] + {'drowned_sailors': ['海滩'],
                    'clifftop': ['崖顶入口', '崖顶观测所']}.get(destination, []))))
        return {'ok': True, 'scope': self._scope(s), 'revision': s.revision, 'view': value}

    def journey_view(self, scope):
        with self.host.lock:
            s = self.host._require_game(); self._read_scope(s, scope)
            return self._journey_view(s)

    def _journey_body(self, s, body):
        if (type(body) is not dict or not {'scope', 'expected_revision', 'intent'} <= set(body)
                or set(body) - {'scope', 'expected_revision', 'intent', 'actor_id'}):
            self._error('JOURNEY_INTENT', '请从当前路线和等待选项选择。', 422)
        self._write_scope(s, body['scope'])
        if type(body['expected_revision']) is not int or body['expected_revision'] < 0:
            self._error('VALIDATION', '手札修订必须是整数。', 422)
        self.host.world_actions.resolve_actor(s, body.get('actor_id'), controlled=True)
        value = body['intent']
        if type(value) is not dict: self._error('JOURNEY_INTENT', '旅行操作需要完整身份。', 422)
        self.host._require_request_id(value)
        action = value.get('action_id')
        fields = {'request_id', 'action_id'} | ({'route_id'} if action == 'journey.travel' else {'seconds'} if action == 'journey.wait' else set())
        if (action not in ('journey.travel', 'journey.wait') or not fields <= set(value)
                or not set(value) <= fields | {'clock_declaration_id'}):
            self._error('JOURNEY_INTENT', '只选择已返回的路线或有界等待时长。', 422)
        if action == 'journey.wait' and (type(value['seconds']) is not int or not 1 <= value['seconds'] <= 86400):
            self._error('WAIT_RANGE', '等待时长须在1秒至24小时内。', 422)
        if any(type(v) is not str or not 0 < len(v) <= 128 for k, v in value.items() if k != 'seconds'):
            self._error('JOURNEY_INTENT', '旅程身份或时钟声明不完整。', 422)
        return deepcopy(value)

    def _journey_status(self, s, rid):
        pending = self.host.world_actions.pending.current(s)
        if pending is not None and pending['entry_kind'] == 'journey' and pending['owner_request_id'] == rid:
            return self.host.world_actions.pending.status(s, rid)
        pending = getattr(s, 'storage_pending', None)
        base = {'ok': True, 'scope': self._scope(s), 'request_id': rid, 'committed': False}
        if pending is not None and pending.get('request_id') == rid:
            return {**base, 'status': 'local_pending', 'models_required': False, 'recovery': 'game.open'}
        try: row = self._journey_call(s, 'status', rid)
        except Exception: return {**base, 'status': 'unknown'}
        if not row['found']: return {**base, 'status': 'not_found'}
        receipt = row['receipt']; anchor = self._anchor(s, rid, receipt, 'engine.journey')
        if anchor is None: return {**base, 'status': 'unknown'}
        return {**base, 'status': 'committed', 'committed': True, 'receipt': receipt,
                'result': deepcopy(receipt['result']), 'event_id': anchor['event_id'], 'revision': s.revision}

    def journey_status(self, scope, rid):
        with self.host.lock:
            self.host._require_ready(); s = self.host.session
            if s is None: self._error('NO_GAME_OPEN', '没有打开的手札。')
            self._read_scope(s, scope); self.host._require_request_id({'request_id': rid})
            return self._journey_status(s, rid)

    def journey_preview(self, body):
        with self.host.lock:
            s = self.host._require_game(); intent = self._journey_body(s, body)
            if body['expected_revision'] != s.revision: self._error('REVISION_MISMATCH', '手札已有变化，请重新查看。')
            authority = self._authority(s, self._lib(), actor_id=body.get('actor_id'))
            return {'ok': True, 'scope': self._scope(s), 'revision': s.revision,
                    'preview': self._journey_call(s, 'preview', intent, authority=authority)}

    def journey_act(self, body, *, actor_context=None):
        with self.host.lock:
            s = self.host._require_game(); intent = self._journey_body(s, body); rid = intent['request_id']
            actor = self.host.world_actions.resolve_actor(s, body.get('actor_id'), controlled=True)
            self._same_actor(s, rid, actor['actor_id'])
            pending = self.host.world_actions.pending.current(s)
            if pending is not None and pending['owner_request_id'] == rid:
                if pending['input_sha256'] != self.host.world_actions.signature(body):
                    self._error('JOURNEY_REQUEST_CONFLICT', '原行程不能换成另一条路线。')
                return self._journey_status(s, rid) | {'replayed': True}
            self.host.world_actions.pending.require_idle(s)
            old = self._journey_call(s, 'status', rid)
            if old['found']:
                if old['receipt']['intent_sha256'] != _sha(intent):
                    self._error('JOURNEY_REQUEST_CONFLICT', '原请求已经用于另一项旅程，请查询原结果。')
                result = self._journey_status(s, rid)
                if not result['committed']: self._error('PLAY_RESULT_UNCONFIRMED', '原旅程仍待本地确认。')
                return {**result, 'replayed': True, 'view': self._journey_view(s, actor_id=actor['actor_id'])['view']}
            if body['expected_revision'] != s.revision: self._error('REVISION_MISMATCH', '手札已有变化，请重新预览。')
            self._admit(s, actor_context)
            self.host._runtime_guard_legacy(s, '旅行/等待')
            lib = self._lib(); authority = self._authority(s, lib, actor_id=actor['actor_id'])
            preview = self._journey_call(s, 'preview', intent, authority=authority)
            if not preview['executable']:
                error = preview.get('error') or {}; self._error(error.get('code') or 'JOURNEY_UNAVAILABLE', error.get('detail') or '这项行程目前不能执行。')
            public_context = self.host.action_story.public_context(s)
            meta_before = deepcopy(s.meta); ctx = None
            try:
                arrival = None
                if intent['action_id'] == 'journey.travel':
                    ctx = self.host._op_context(s)
                    ctx.scene_leave(authority.location_id, cause='journey')
                    arrival = ctx.scene_enter(preview['result']['arrival_location_id'], cause='journey')
                proposal = self._journey_call(s, 'propose', intent, authority=authority, arrival_scene_id=arrival)
                if proposal['replayed'] or not proposal['drafts']: self._error('JOURNEY_RECEIPT_INVALID', '新行程缺少同次结果。')
                proposal = self._world_tick(s, proposal, rid, scene_id=arrival)
                if proposal.get('world_pending') is not None:
                    s.meta = meta_before
                    return self.host.world_actions.pending.capture(s, {**deepcopy(body), 'request_id': rid},
                        proposal['world_pending'], entry_kind='journey', arrival_scene_id=arrival)
            except Exception:
                s.meta = meta_before
                raise
            s.state = proposal['state']
            source = next(row for row in proposal['drafts'] if row['type'] == 'engine.journey')
            source['request_id'] = rid; source['payload']['actor_id'] = actor['actor_id']
            public_receipt = self.host.action_story.journey_draft(s, source, public_context,
                self.host.action_story.public_context(s, state=proposal['state']))
            committed = self.host._commit(s, list(ctx.events if ctx is not None else []) + proposal['drafts']
                + ([public_receipt] if public_receipt is not None else []),
                request_id=rid, state_changed=True)
            self.host.action_story.after_commit(s, committed)
            result = self._journey_status(s, rid)
            if not result['committed']: self._error('PLAY_RESULT_UNCONFIRMED', '本次旅程仍待本地确认，请查询原操作。')
            try: value = self._journey_view(s, actor_id=actor['actor_id'])['view']
            except Exception: value = None
            return {**result, 'replayed': False, 'view': value, 'view_pending': value is None}

    def resume_world_pending(self, s, pending, frame, response_body, *, response_choice=None):
        """Re-propose only the original B intent, then replay C's saved prefix."""
        rid = pending['owner_request_id']; intent = deepcopy(pending['body']['intent'])
        public_context = self.host.action_story.public_context(s) if pending['entry_kind'] == 'journey' else None
        actor = self.host.world_actions.resolve_actor(s, pending['body'].get('actor_id'), controlled=True)
        lib = self._lib(); authority = self._authority(s, lib, actor_id=actor['actor_id']); ctx = None
        before_view = self._view(s, lib, actor_id=actor['actor_id'])['view'] if pending['entry_kind'] == 'play' else None
        before_inventory = deepcopy((s.state.get('inventory') or {}).get('items') or {})
        meta_before = deepcopy(s.meta); arrival = None
        try:
            if pending['entry_kind'] == 'journey':
                preview = self._journey_call(s, 'preview', intent, authority=authority)
                if not preview['executable']:
                    self._error('WORLD_PENDING_ROUTE', '原行程的真实来源已变化，请保留待完成原件核对。')
                if intent['action_id'] == 'journey.travel':
                    ctx = self.host._op_context(s)
                    ctx.scene_leave(authority.location_id, cause='journey')
                    arrival = ctx.scene_enter(preview['result']['arrival_location_id'], cause='journey')
                    if arrival != pending['arrival_scene_id']:
                        self._error('WORLD_PENDING_ROUTE', '原到达场景身份已经变化，不能另造新到达续接。')
                proposal = self._journey_call(s, 'propose', intent, authority=authority, arrival_scene_id=arrival)
            else: proposal = self._call(lib, 'propose', s.state, authority, intent)
            proposal = self._world_tick(s, proposal, rid, scene_id=arrival, continuation=frame)
            if proposal.get('world_pending') is not None:
                s.meta = meta_before
                return self.host.world_actions.pending.capture(s, pending['body'], proposal['world_pending'],
                    response_body=response_body, response_choice=response_choice)
        except Exception:
            s.meta = meta_before
            raise
        work = proposal['state']; work.pop('world_action_pending', None)
        drafts = list(ctx.events if ctx is not None else []) + proposal['drafts']
        self.host.world_actions.pending.attach_response(s, work, drafts, response_body, rid, response_choice)
        if pending['entry_kind'] == 'journey':
            source = next(row for row in drafts if row['type'] == 'engine.journey')
            source['request_id'] = rid; source['payload']['actor_id'] = actor['actor_id']
            public_receipt = self.host.action_story.journey_draft(s, source, public_context,
                self.host.action_story.public_context(s, state=work))
            if public_receipt is not None:
                drafts.append(public_receipt)
        s.state = work
        if pending['entry_kind'] == 'play':
            drafts.append(self._play_receipt(s, drafts, rid, actor['actor_id'], before_view, before_inventory))
        committed = self.host._commit(s, drafts, request_id=rid, state_changed=True)
        self.host.action_story.after_commit(s, committed)
        return self.host.world_actions.pending.response_status(s, response_body['request_id'])
