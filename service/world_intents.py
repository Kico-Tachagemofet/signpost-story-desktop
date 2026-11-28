"""Actor-owned world choices; mechanics/time stay in the C/B world gateway."""
from copy import deepcopy
from dataclasses import asdict
from pathlib import Path
import json
import threading
import time

from . import events as ev, config
from .model_layer import CancelToken, ModelRequest, can_retry, delivery_of, delivery_info, prepare_request
from .world_choice_protocol import SCHEMA, validate_choice, ChoiceError, digest

SYSTEM = ('你是输入包 actor_name 指定的同伴，只根据自己的当前可知材料回应玩家这次表达。'
    '从给出的合法option_id选择接受、拒绝、另一项替代或需补充；接受只选原请求option，替代选另一项。'
    '不要把回应说成骰子、时间、费用或动作已发生。重要决定和已有明确承诺优先，缺依据先问清。'
    '只输出JSON，完整字段schema=companion-world-choice/1、actor_id、source_event_id、'
    'disposition(accept/decline/alternative/clarify)、reply、option_id；拒绝/补问时option_id=null。'
    '仅所选create_identity选项有input_schema时可附inputs:{label:你本人采用的身份名}，其他动作不加inputs。')
KEY = 'world_intents'


class WorldIntents:
    def __init__(self, gateway): self.gateway, self.host = gateway, gateway.host

    def actor(self, s, source=None, body=None):
        source = source or {}
        actor_id = source.get('actor_id') or (source.get('binding') or {}).get('actor_id')
        if actor_id is None and source.get('source_request_id'):
            material = self.table(s)['materials'].get(source['source_request_id']) or {}
            actor_id = (material.get('binding') or {}).get('actor_id')
        if body is not None and body.get('actor_id') is not None:
            if actor_id is not None and body['actor_id'] != actor_id:
                self.gateway.error('WORLD_ACTOR', '原回应绑定的本人不能换成另一个角色。')
            actor_id = body['actor_id']
        return self.gateway.resolve_actor(s, actor_id, companion=True)

    def profile(self, s, actor):
        from .persona_resolver import resolve_member_persona
        party_source = s.state.get('party_source')
        members = party_source.get('members') if isinstance(party_source, dict) else None
        if isinstance(members, dict):
            member = members.get(actor.get('actor_id'))
            if member is None:
                member = next((m for m in members.values()
                               if isinstance(m, dict) and m.get('name') == actor.get('name')), None)
            if isinstance(member, dict):
                persona_obj = member.get('persona')
                if not persona_obj:
                    src_info = member.get('source') or {}
                    seed_hint = src_info.get('source_name') or (
                        'Ada' if src_info.get('source_entity_id') == 'entity-000001'
                        else 'Leon' if src_info.get('source_entity_id') == 'entity-000002' else '')
                    if seed_hint:
                        persona_obj = {'base_source': f'party/{str(seed_hint).lower()}.md'}
                resolved = resolve_member_persona(
                    self.host.party_dir(),
                    name=actor.get('name') or str(member.get('name') or ''),
                    persona_obj=persona_obj,
                )
                if resolved:
                    return resolved[:65536]
        root = Path(self.host.party_dir()).resolve()
        path = (root / (actor['name'].lower() + '.md')).resolve()
        return path.read_text(encoding='utf8')[:65536] if path.is_relative_to(root) and path.is_file() else ''

    def table(self, s):
        value = deepcopy(s.state.get(KEY) or {'schema': 'world-intents/1', 'materials': {}, 'jobs': {}})
        if type(value) is not dict or set(value) != {'schema', 'materials', 'jobs'} or value['schema'] != 'world-intents/1':
            self.gateway.error('WORLD_CHOICE_STATE', '原场外选择记录需要核对。')
        return value

    def recorded(self, s, rid):
        value = self.table(s); return rid in value['materials'] or rid in value['jobs']

    def source_valid(self, s, material):
        if material.get('scope') != self.gateway.cscope(s) or material.get('superseded_by'):
            return False
        try:
            actor = self.actor(s, material)['actor_id']
        except Exception as exc:
            if getattr(exc, 'code', None) in ('WORLD_ACTOR', 'AUTONOMOUS_SEAT'): return False
            raise
        if material['binding']['actor_id'] != actor: return False
        if material.get('window_id') is not None:
            original = self.gateway.pending.current(s)
            if (original is None or original['frame']['window']['window_id'] != material['window_id']
                    or original['frame']['window']['responder_id'] != actor):
                return False
            pending = self.gateway.pending.projection(s, actor=actor)
            window = (pending or {}).get('pending_window')
            if not window or window['window_id'] != material['window_id'] or window['responder_id'] != actor:
                return False
        return any(e['event_id'] == material['source_event_id'] and e.get('request_id') == material['request_id']
            and digest((e.get('payload') or {}).get('world_companion_material')) == digest(material['binding'])
            for e in s.effective_view())

    def _save(self, s, table, drafts, rid):
        work = deepcopy(s.state); work[KEY] = table; s.state = work
        previous = self.host.model_recovering
        self.host.model_recovering = True
        try:
            return self.host._commit(s, drafts, request_id=rid, state_changed=True, snapshot=False)
        finally:
            self.host.model_recovering = previous

    def replay(self, s, body):
        table = self.table(s); old = table['materials'].get(body['request_id']) or table['jobs'].get(body['request_id'])
        if old['input_sha256'] != self.gateway.signature(body): self.gateway.error('REQUEST_REUSE', '原请求不能换成另一句话或用途。')
        return self.status(s, body['request_id']) | {'replayed': True}

    def status(self, s, rid):
        table = self.table(s); material = table['materials'].get(rid); job = table['jobs'].get(rid)
        if material is None and job is None: return None
        base = {'ok': True, 'scope': self.gateway.scope(s), 'request_id': rid, 'mechanical_committed': False, 'revision': s.revision}
        original = material or job
        try:
            actor = self.actor(s, original)
        except Exception as exc:
            if getattr(exc, 'code', None) not in ('WORLD_ACTOR', 'AUTONOMOUS_SEAT'): raise
            return base | {'status': 'unknown', 'committed': False,
                'actor_id': original.get('actor_id') or (original.get('binding') or {}).get('actor_id'),
                'result': {'phase': 'context_changed', 'can_continue': False}}
        base.update(actor_id=actor['actor_id'], actor_name=actor['name'])
        anchor = original['source_event_id']
        if not any(e['event_id'] == anchor for e in s.log.events):
            return base | {'status': 'unknown', 'committed': False}
        if material is not None:
            return base | {'status': 'committed', 'committed': True,
                'result': {'kind': 'companion_material_saved', 'text': material['text'],
                    'requested_option_id': material['requested_option_id'], 'source_request_id': rid,
                    'window_id': material.get('window_id'),
                    'source_effective': self.source_valid(s, material)}}
        attempts = self.host.model_attempt_status(s, owner='narrator', operation_key=job['operation_key'])
        last = attempts[-1] if attempts else None
        phase = job['phase']
        if phase in ('generating', 'local_pending'):
            live = self.host.narrator is not None and (self.host.narrator.current or {}).get('request_id') == rid
            if last and last['phase'] == 'result_ready': phase = 'local_pending'
            elif not live: phase = 'outcome_unknown' if last and last['model_outcome'] == 'outcome_unknown' else 'interrupted'
        complete = phase in ('ready', 'declined', 'clarification_required', 'executed', 'context_changed', 'cancelled', 'failed', 'invalid_output')
        if complete:
            settled = next((e for e in s.log.events if e['event_id'] == job.get('result_event_id')
                and e.get('request_id') == rid and e.get('call_id') == job['call_id']), None)
            valid = bool(settled and (settled.get('payload') or {}).get('generation_id') == job['generation_id'])
            if job.get('choice') is not None:
                valid = valid and settled['type'] == 'world.companion_ready' and settled['payload'].get('choice_sha256') == digest(job['choice'])
            else:
                valid = valid and settled['type'] == 'world.companion_stopped' and settled['payload'].get('phase') == phase
            if not valid:
                complete = False
                phase = 'local_pending' if job.get('material') or last and last['phase'] == 'result_ready' else 'interrupted'
        chosen = (job.get('choice') or {}).get('option_id')
        selected = ((job.get('material') or {}).get('options') or {}).get(chosen) or {}
        command = deepcopy(selected.get('command'))
        if command is not None and (job.get('choice') or {}).get('inputs'):
            command.update(deepcopy(job['choice']['inputs']))
        return base | {'status': 'committed' if complete else 'local_pending' if phase == 'local_pending' else 'unknown' if phase in ('outcome_unknown', 'interrupted') else 'pending',
            'committed': complete, 'model_outcome': 'running_or_unrecorded' if phase == 'generating' else last['model_outcome'] if last else None,
            'model_attempts': attempts, 'result': {'kind': 'companion_world_choice', 'phase': phase,
                'choice_request_id': rid, 'source_request_id': job['source_request_id'], 'call_id': job['call_id'],
                'window_id': (table['materials'].get(job['source_request_id']) or {}).get('window_id'),
                'reply': (job.get('choice') or {}).get('reply'), 'disposition': (job.get('choice') or {}).get('disposition'),
                'decision': (job.get('choice') or {}).get('decision'),
                'chosen_label': (command or {}).get('label') or selected.get('label'),
                'command': self.gateway.logical(command) if command is not None else None,
                'inputs': deepcopy((job.get('choice') or {}).get('inputs')),
                'execution_request_id': (job.get('executed') or {}).get('request_id'),
                'can_continue': phase == 'ready' and self.source_valid(s, table['materials'][job['source_request_id']])}}

    def summary(self, s):
        table = self.table(s)
        material = next(reversed(table['materials'].values()), None) if table['materials'] else None
        job = next(reversed(table['jobs'].values()), None) if table['jobs'] else None
        return {'material': self.status(s, material['request_id']) if material else None,
                'choice': self.status(s, job['request_id']) if job else None}

    def save_material(self, s, body):
        required = {'request_id', 'scope', 'expected_revision', 'kind', 'text', 'requested_option_id'}
        if not required <= set(body) or not set(body) <= required | {'replaces_request_id', 'window_id', 'actor_id'}:
            self.gateway.error('WORLD_REQUEST', '请保存原话并选择这一项已知动作。', 422)
        text = body.get('text')
        actor = self.actor(s, body=body)
        if type(text) is not str or not text or text.strip() != text or len(text) > 3000 or '\x00' in text:
            self.gateway.error('WORLD_REQUEST', '请保留完整请求原话。', 422)
        window_id = body.get('window_id')
        if window_id is not None:
            original = self.gateway.pending.current(s)
            if original is None or original['frame']['window']['responder_id'] != actor['actor_id']:
                self.gateway.error('AUTONOMOUS_SEAT', '当前回应窗口不属于这位同伴本人。')
            pending = self.gateway.pending.projection(s, actor=actor['actor_id'])
            window = (pending or {}).get('pending_window')
            if (not window or window['window_id'] != window_id or window['responder_id'] != actor['actor_id']
                    or body['requested_option_id'] is not None):
                self.gateway.error('WORLD_RESPONSE', '原话只绑定他本人当前的真实回应窗口。')
        else:
            self.gateway.pending.require_idle(s)
            _, options = self.gateway.options(s, actor['name'])
            option = options.get(body.get('requested_option_id'))
            if option is None: self.gateway.error('WORLD_OPTION_UNAVAILABLE', '这项请求还没有他当前可用的真实动作。')
        table = self.table(s)
        binding = {'scope': self.gateway.cscope(s), 'actor_id': actor['actor_id'],
            'requested_option_id': body['requested_option_id'], 'input_sha256': self.gateway.signature(body)}
        if window_id is not None: binding['window_id'] = window_id
        draft = ev.draft('player.action', {'kind': 'request', 'text': text, 'addressed_to': actor['name'],
            'world_companion_material': binding}, source='player'); draft['event_id'] = ev.new_ulid()
        row = {'request_id': body['request_id'], 'source_event_id': draft['event_id'], 'text': text,
            'scope': self.gateway.cscope(s), 'binding': binding, 'requested_option_id': body['requested_option_id'],
            'input_sha256': self.gateway.signature(body), 'superseded_by': None}
        if window_id is not None: row['window_id'] = window_id
        previous = body.get('replaces_request_id')
        if previous is not None:
            old = table['materials'].get(previous)
            if old is None or old['scope'] != row['scope']: self.gateway.error('WORLD_REQUEST', '这不是当前可以更新的原请求。')
            old['superseded_by'] = draft['event_id']
        table['materials'][body['request_id']] = row
        gate = self.host.model_recovering; self.host.model_recovering = True
        try: self._save(s, table, [draft], body['request_id'])
        finally: self.host.model_recovering = gate
        return self.status(s, body['request_id'])

    def guard(self, s, actor=None):
        helper = self.host.runtime_intents
        actor = actor or self.actor(s)
        by_id = {event['event_id']: event for event in s.effective_view()}
        own = []
        for rec in self.host._constraint_index(s).values():
            event = rec['activated']; payload = event.get('payload') or {}
            if rec['expired'] is not None or payload.get('kind') != 'attitude_intent': continue
            symbol = by_id.get((payload.get('source') or {}).get('event_id'))
            resolved = self.host.resolve_constraint_subject(s, event, symbol=symbol)
            if not resolved or resolved['actor_name'] != actor['name']: continue
            own.append({'source_event_id': event['event_id'], 'content': deepcopy(payload.get('content') or {}),
                        'anchored_field': (symbol or {}).get('payload', {}).get('anchored_field')})
        combat_owner = helper._combat_row(s) or {}
        return {'profile_sha256': digest(self.profile(s, actor)),
            'self_intents': own,
            'commitments': helper._commitments(s, {'generation_id': None})
                if combat_owner.get('actor_id') == actor['actor_id'] else []}

    def packet(self, s, job):
        table = self.table(s); source = table['materials'][job['source_request_id']]
        actor = self.actor(s, source)
        if source.get('window_id') is not None:
            public = self.gateway.public(s, actor['actor_id'])
            pending_public = self.gateway.pending.projection(s, actor=actor['actor_id'])
            offered = pending_public['pending_window']
            options = {row['option_id']: deepcopy(row) for row in offered['options']}
        else:
            public, options = self.gateway.options(s, actor['name']); offered = None
            if source['requested_option_id'] not in options: self.gateway.error('WORLD_OPTION_UNAVAILABLE', '原请求的动作目前不能进行。')
        trigger = {'event_id': source['source_event_id'], 'request_id': job['request_id'],
            'beat_id': job['beat_id'], 'payload': {'kind': 'request', 'text': source['text']}}
        ordinary = self.host.narrator.packets.build(s, trigger, job['call_id'])
        packet = {'schema': 'companion-world-input/1', 'actor_id': public['observer_id'], 'actor_name': actor['name'],
            'generation_id': job['generation_id'], 'scope': deepcopy(job['scope']), 'world': public,
            'request': {'source_event_id': source['source_event_id'], 'text': source['text'],
                'requested_option_id': source['requested_option_id']},
            'options': [{'option_id': k, 'label': v['label'],
                **({'command': self.gateway.option_command(v)} if v.get('command') else {}),
                **({'input_schema': deepcopy(v['input_schema'])} if v.get('input_schema') else {})} for k, v in options.items()],
            'own_profile': self.profile(s, actor),
            'memory': deepcopy((ordinary.get('memory_by_character') or {}).get(actor['name']) or {}),
            'module_materials': deepcopy(((ordinary.get('module_play') or {}).get('by_character') or {}).get(actor['name']) or {}),
            'self_intents': self.guard(s, actor)['self_intents'], 'commitments': self.guard(s, actor)['commitments'],
            'important_decision_list': list(config.BIG_DECISION_LIST), 'idempotency_key': job['operation_key']}
        if offered is not None:
            packet.update(schema='companion-world-response-input/1', response_window=deepcopy(offered),
                window_materials=[{'source_event_id': source['source_event_id'], 'text': source['text']}],
                accepted_plan=None, pending_facts=deepcopy(pending_public.get('pending_facts')),
                pending_status='本次动作待结清；自己的已发生前缀以pending_facts为准，world是正式保存的动作前记录。')
        return packet, options

    def form(self, s, body):
        required = {'request_id', 'scope', 'expected_revision', 'kind', 'source_request_id'}
        if not required <= set(body) or not set(body) <= required | {'confirm_unknown', 'actor_id'}:
            self.gateway.error('WORLD_CHOICE', '本人考虑只绑定已保存的这次请求。', 422)
        if 'confirm_unknown' in body and type(body['confirm_unknown']) is not bool: self.gateway.error('WORLD_CHOICE', '未知结果确认需要明确选择。', 422)
        table = self.table(s); source = table['materials'].get(body['source_request_id'])
        if source is None or not self.source_valid(s, source): self.gateway.error('WORLD_REQUEST_CHANGED', '原话来源已变化，请保存当前这次意思。')
        actor = self.actor(s, source, body)
        service = self.host.narrator
        if service is None: self.gateway.error('NOT_IMPLEMENTED', '请先配置当前叙述用途，再让他考虑。')
        if service.busy(): self.gateway.error('BEAT_IN_PROGRESS', '上一项模型调用仍在进行，请先等待或取消。')
        if source.get('window_id') is None:
            _, options = self.gateway.options(s, actor['name'])
            if source['requested_option_id'] not in options: self.gateway.error('WORLD_OPTION_UNAVAILABLE', '这项能力目前没有真实可执行入口。')
        for previous in table['jobs'].values():
            if previous['source_request_id'] == body['source_request_id']:
                old = self.status(s, previous['request_id'])
                if (old['status'] == 'unknown' or old.get('model_outcome') == 'outcome_unknown') and not body.get('confirm_unknown'):
                    self.gateway.error('MODEL_OUTCOME_UNKNOWN', '原选择结果未知；先查原请求。另一次考虑会新调用模型。')
        gid = digest([s.game_id, s.branch_id, s.scene['scene_id'], body['request_id']])[:32]
        event = ev.draft('world.companion_requested', {'generation_id': gid,
            'source_event_id': source['source_event_id'], 'actor_id': actor['actor_id']}, source='engine')
        event['event_id'] = ev.new_ulid()
        bridge, pack = self.gateway.binding(s)
        job = {'request_id': body['request_id'], 'source_request_id': body['source_request_id'], 'source_event_id': event['event_id'],
            'actor_id': actor['actor_id'],
            'input_sha256': self.gateway.signature(body), 'generation_id': gid, 'phase': 'generating',
            'scope': self.gateway.cscope(s), 'content_pin': pack.pin['content_fingerprint'],
            'operation_key': 'world-companion:' + gid, 'call_id': s.next_id('call'), 'beat_id': s.next_id('b'),
            'choice': None, 'result_event_id': None, 'executed': None}
        table['jobs'][body['request_id']] = job; self._save(s, table, [event], body['request_id'])
        token = CancelToken(); binding = {'kind': 'world', 'game_id': s.game_id, 'branch_id': s.branch_id,
            'scope': deepcopy(job['scope']), 'generation_id': gid, 'content_pin': job['content_pin']}
        with service._lock:
            service.current = {'call_id': job['call_id'], 'beat_id': job['beat_id'], 'token': token, 'session': s,
                'branch_id': s.branch_id, 'request_id': job['request_id'], 'operation_key': job['operation_key'],
                'companion_binding': binding, 'started_at': time.time(), 'thread': None}
            worker = threading.Thread(target=self._run, args=(s, deepcopy(job), token), name='world-choice-' + job['call_id'], daemon=True)
            service.current['thread'] = worker
        worker.start(); return self.status(s, job['request_id'])

    def current(self, s, job, material=None):
        if self.host.session is not s or self.gateway.cscope(s) != job['scope'] or self.host.closing or self.host.shutting_down: return False
        if (s.state.get('common_world') or {}).get('content_pin') != job['content_pin']: return False
        table = self.table(s); source = table['materials'].get(job['source_request_id'])
        if source is None or not self.source_valid(s, source): return False
        try: self.host.runtime_intents.require_decision_resolved(s)
        except Exception as exc:
            if getattr(exc, 'code', None): return False
            raise
        if material is not None:
            actor = self.actor(s, job)
            if digest(material['guard']) != digest(self.guard(s, actor)): return False
            if source.get('window_id') is not None:
                offered = self.gateway.pending.projection(s, actor=actor['actor_id'])['pending_window']
                return offered == material.get('response_window')
            _, options = self.gateway.options(s, actor['name'])
            choice = material['choice']; chosen = choice['option_id']
            if chosen is not None:
                return chosen in options and digest(self.gateway.logical(options[chosen]['command'])) == digest(self.gateway.logical(material['options'][chosen]['command']))
        return True

    def publish(self, s, job, material, audits=()):
        table = self.table(s); target = table['jobs'][job['request_id']]; choice = material['choice']
        disposition = choice.get('disposition')
        target.update(phase='clarification_required' if choice.get('decision') == 'ask' or disposition == 'clarify'
            else 'declined' if disposition == 'decline' else 'ready',
            choice=deepcopy(choice), material=deepcopy(material), result_event_id=material['event']['event_id'])
        existing = {e['event_id']: e for e in s.log.events}; fresh = []
        for draft in [*audits, material['reply'], material['event']]:
            old = existing.get(draft['event_id'])
            if old is not None:
                if any(digest(old.get(k)) != digest(draft.get(k)) for k in ('type', 'source', 'payload', 'causation_id', 'call_id')):
                    self.gateway.error('WORLD_CHOICE_MATERIAL', '原选择固定事件与已保存记录不一致。')
            else: fresh.append(deepcopy(draft))
        if not fresh and digest(table) == digest(self.table(s)): return []
        return self._save(s, table, fresh, job['request_id'])

    def failed(self, s, job, phase, audits):
        table = self.table(s)
        event = ev.draft('world.companion_stopped', {'generation_id': job['generation_id'], 'phase': phase},
            source='engine', call_id=job['call_id']); event['event_id'] = ev.new_ulid()
        table['jobs'][job['request_id']].update(phase=phase, result_event_id=event['event_id'])
        return self._save(s, table, [*audits, event], job['request_id'])

    @staticmethod
    def not_started(job, packet, phase, detail):
        return ev.draft('model.call_recorded', {'call_id': job['call_id'], 'purpose': 'beat',
            'operation_kind': 'world_companion_choice', 'attempt': 0, 'not_started': True,
            'status': phase, 'provider_status': 'not_started', 'provider_error': None,
            'usage': None, 'raw_output': '', 'input_packet': packet,
            'error': {'kind': phase, 'detail': detail},
            'delivery': delivery_info('not_sent', 'world_choice_stopped_before_adapter')},
            source='narrator', call_id=job['call_id'], causation_id=job['source_event_id'])

    def _run(self, s, job, token):
        service = self.host.narrator; host = self.host; audits, attempts, out = [], [], []
        phase, error, published, previous, retry = 'failed', None, False, None, None
        packet, adapter_started = None, False
        try:
            with self.gateway.locked():
                if not self.current(s, job):
                    if host.session is s and self.gateway.cscope(s) == job['scope']:
                        phase = 'context_changed'
                        out = self.failed(s, job, phase, [self.not_started(job, None, phase, '原请求已变化，本次尚未调用模型。')])
                    return
                actor = self.actor(s, job)
                packet, options = self.packet(s, job); guard = self.guard(s, actor); adapter = service.current_adapter()
                binding = deepcopy(service.current['companion_binding'])
            from .runtime_intents import validate_response, IntentError
            response_job = packet['schema'] == 'companion-world-response-input/1'
            system = (SYSTEM + '\n本次是 actor_name 本人当前的真实回应窗口；保留原已执行前缀与费用。'
                '只输出JSON：{schema:"companion-response/1",window_id:原窗口,decision:"accept"|"decline"|"ask",'
                'option_id:本窗口实际选项ID或null}。accept只选原offered选项；decline/ask为null。'
                '采用本段回应结构，不输出一般选择结构。') if response_job else SYSTEM
            user = json.dumps(packet, ensure_ascii=False, sort_keys=True, allow_nan=False); user_now = user
            repairs, transports, attempt = service.repair_retries, service.transport_retries, 0
            while True:
                attempt += 1
                request = ModelRequest(provider=adapter.provider, model=getattr(adapter, 'model', '') or '', system=system,
                    user=user_now, idempotency_key=job['operation_key'], attempt=attempt, purpose='beat', cancel_token=token,
                    key_ref=getattr(adapter, 'key_ref', None))
                prepare_request(adapter, request)
                audit_base = {'call_id': job['call_id'], 'request_id': job['request_id'], 'companion_binding': binding}
                if attempt > 1:
                    with self.gateway.locked():
                        if not service._claim_attempt(job['call_id'], token, attempt):
                            phase = 'cancelled'; break
                        if not self.current(s, job) or digest(self.guard(s, actor)) != digest(guard):
                            if host.session is s and self.gateway.cscope(s) == job['scope']:
                                phase = 'context_changed'
                                out = self.failed(s, job, phase, deepcopy(audits))
                                published = bool(out)
                                if out: service._mark_model_calls(s, attempts, out)
                            break
                        claim = service._reserve_model_call(s, job['call_id'], token, request, packet, audit_base, previous, retry)
                else:
                    if not service._claim_attempt(job['call_id'], token, attempt):
                        phase = 'cancelled'; break
                    claim = service._reserve_model_call(s, job['call_id'], token, request, packet, audit_base, previous, retry)
                adapter_started = True
                result = service._adapter_call(adapter, request)
                record = {'call_id': job['call_id'], 'purpose': 'beat', 'operation_kind': 'world_companion_choice',
                    'provider': adapter.provider, 'model': result.model or request.model, 'attempt': attempt,
                    'input_packet': packet, 'idempotency_key': job['operation_key'], 'raw_output': result.raw_text,
                    'status': result.status, 'provider_status': result.status, 'provider_error': deepcopy(result.error),
                    'provider_request_id': result.provider_request_id, 'provider_meta': deepcopy(result.provider_meta),
                    'usage': result.usage, 'latency_ms': result.latency_ms, 'error': deepcopy(result.error),
                    'delivery': delivery_of(result), 'parsed_ok': False,
                    'prompt_rendered_sha256': digest(system + '\n' + user_now)}
                material = None
                if result.status == 'ok' and not token.cancelled:
                    try:
                        choice = validate_response(result.raw_text, packet['response_window']) if response_job else validate_choice(result.raw_text, packet)
                        ready = ev.draft('world.companion_ready', {'generation_id': job['generation_id'],
                            'choice_sha256': digest(choice)}, source='narrator', call_id=job['call_id'], causation_id=job['source_event_id'])
                        ready['event_id'] = ev.new_ulid()
                        reply = ev.draft('world.companion_response_selected' if response_job else 'npc.line',
                            {'window_id': choice['window_id'], 'decision': choice['decision'], 'option_id': choice['option_id']} if response_job else
                            {'npc_ref': 'npc:' + actor['name'], 'text': choice['reply'], 'prose_span': None,
                            'known_by': [self.gateway.resolve_actor(s)['name'], actor['name']], 'source_request_id': packet['request']['source_event_id']},
                            source='narrator', call_id=job['call_id'], causation_id=packet['request']['source_event_id'])
                        reply['event_id'] = ev.new_ulid()
                        material = {'schema': 'companion-world-material/1', 'choice': choice, 'guard': guard,
                            'options': deepcopy(options), 'event': ready, 'reply': reply}
                        if response_job: material['response_window'] = deepcopy(packet['response_window'])
                        material['sha256'] = digest(material); record['parsed_ok'] = True
                    except (ChoiceError, IntentError) as exc:
                        record.update(status='invalid_output', error={'kind': 'invalid_output', 'detail': exc.detail})
                draft = ev.draft('model.call_recorded', record, source='narrator', call_id=job['call_id'], causation_id=job['source_event_id'])
                audits.append(draft); fixed = asdict(result)
                if material is not None: fixed['world_choice_material'] = material
                item = {'claim': claim, 'result': fixed, 'index': len(audits) - 1}; attempts.append(item)
                service._store_model_call(s, item, audits)
                phase = record['status']; error = record['error']
                if phase == 'invalid_output' and repairs and not token.cancelled:
                    repairs -= 1; previous, retry = claim, 'repair'
                    user_now = user + '\n仅修正本次JSON：' + error['detail']; continue
                if phase == 'failed' and transports and can_retry(result) and not token.cancelled:
                    transports -= 1; previous, retry = claim, 'transport_retry'
                    if not token.wait(config.MODEL_RETRY_BACKOFF_S): continue
                with self.gateway.locked():
                    cancelled = service._claim_settlement(job['call_id'], token)
                    if self.current(s, job, material) and material is not None and not cancelled:
                        out = self.publish(s, job, material, deepcopy(audits)); phase = 'ok'
                    elif host.session is s and s.branch_id == binding['branch_id']:
                        phase = 'cancelled' if cancelled else 'context_changed' if material else 'outcome_unknown' if delivery_of(result)['state'] == 'outcome_unknown' else phase
                        out = self.failed(s, job, phase, deepcopy(audits))
                    published = bool(out)
                    if out: service._mark_model_calls(s, attempts, out)
                break
            if phase == 'cancelled' and not audits:
                with self.gateway.locked():
                    service._cancel_record(audits, job['call_id'], {'event_id': job['source_event_id']}, packet)
                    out = self.failed(s, job, 'cancelled', audits)
        except Exception as exc:
            if getattr(exc, 'code', None) in ('SAVE_PENDING', 'MODEL_ATTEMPT_SAVE_PENDING', 'MODEL_AUDIT_PENDING'):
                phase, error = 'local_pending', {'kind': 'save_pending', 'detail': str(exc)}
            elif not published:
                phase, error = 'failed', {'kind': getattr(exc, 'code', type(exc).__name__), 'detail': str(exc)}
                host.log.exception('world companion request stopped request=%s', job['request_id'])
                if not adapter_started and not attempts and host.session is s and self.gateway.cscope(s) == job['scope']:
                    with self.gateway.locked():
                        out = self.failed(s, job, phase, [self.not_started(job, packet, phase, str(exc))])
        finally:
            service._finish(job['call_id'], phase, error, out)

    def execute(self, s, body):
        if (not {'request_id', 'scope', 'expected_revision', 'kind', 'choice_request_id'} <= set(body)
                or set(body) - {'request_id', 'scope', 'expected_revision', 'kind', 'choice_request_id', 'actor_id'}):
            self.gateway.error('WORLD_CHOICE', '继续只使用他已保存的原选择。', 422)
        job = self.table(s)['jobs'].get(body['choice_request_id'])
        recorded = self.status(s, body['choice_request_id']) if job is not None else None
        if (job is None or job['phase'] != 'ready' or not job.get('material')
                or recorded['status'] != 'committed' or recorded['result']['phase'] != 'ready'):
            self.gateway.error('WORLD_CHOICE_REQUIRED', '先接回本人明确选择，再继续。')
        if not self.current(s, job, job['material']): self.gateway.error('WORLD_CHOICE_CHANGED', '原选择的来源或前提已经改变。')
        actor = self.actor(s, job, body)
        if job['choice'].get('schema') == 'companion-response/1':
            return self.gateway.pending.respond(s, body, choice=job)
        chosen = job['choice']['option_id']; _, options = self.gateway.options(s, actor['name'])
        if chosen not in options: self.gateway.error('WORLD_OPTION_UNAVAILABLE', '他选择的动作目前不能进行。')
        logical = self.gateway.option_command(options[chosen])
        if job['choice'].get('inputs'): logical.update(deepcopy(job['choice']['inputs']))
        command = self.gateway.command(s, logical, name=actor['name'])
        return self.gateway.perform(s, body, command, authority='engine', choice=job)

    def attach_execution(self, s, work, job, rid, event_id):
        table = deepcopy(work.get(KEY)) if work.get(KEY) is not None else self.table(s)
        target = table['jobs'][job['request_id']]
        if target.get('executed') is not None: self.gateway.error('WORLD_CHOICE_EXECUTED', '原选择已经执行，请查询原动作。')
        target.update(phase='executed', executed={'request_id': rid, 'event_id': event_id})
        work[KEY] = table

    def recover(self, s):
        from .model_attempts import ModelAttempts
        for job in self.table(s)['jobs'].values():
            if job['phase'] not in ('generating', 'local_pending') and self.status(s, job['request_id'])['status'] != 'local_pending': continue
            if self.host.narrator is not None and (self.host.narrator.current or {}).get('request_id') == job['request_id']: continue
            for row in self.host.model_attempt_entries(s, owner='narrator', operation_key=job['operation_key']):
                item = row['attempts'][-1]; material = (item.get('result') or {}).get('world_choice_material')
                if material is None: continue
                if digest({k: v for k, v in material.items() if k != 'sha256'}) != material['sha256']:
                    self.gateway.error('WORLD_CHOICE_MATERIAL', '原选择固定材料校验不一致。')
                audits = deepcopy(item.get('audits') or [])
                if self.current(s, job, material): out = self.publish(s, job, material, audits)
                else: out = self.failed(s, job, 'context_changed', audits)
                self.host.model_attempt_mark_committed(s, ModelAttempts._claim(row['binding'], item), s.log.events)
