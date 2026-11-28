"""One original input: actor proposal -> existing rules -> actor continuation.

Only public current projections enter prompts. Durable request/result events
reuse Host sources and request IDs; this owner never accepts a replacement save.
"""
from copy import deepcopy
import re

from . import events as ev

REQUEST = 'actor.action_requested'
RESULT = 'actor.action_result'
CONTINUE = 'actor.action_continue'
ID = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.:-]{0,47}$')
# A finite per-input model continuation budget, not a D&D turn/time rule.
MAX_AUTOMATIC_ACTIONS = 8


def validate_proposal(value, packet):
    from .narrator import InvalidOutput
    def need(ok, text):
        if not ok:
            raise InvalidOutput(text)
    port = packet.get('actor_actions') or {}
    need(port.get('enabled') is True, '本输入没有可执行的自然行动入口。')
    need(not port.get('must_stop'), '本次已到实际事件／选择停点；先呈现结果并交还玩家。')
    fields = {'proposal_id', 'actor_id', 'kind'}
    need(type(value) is dict and fields <= set(value)
         and not set(value) - fields - {'command', 'intent', 'requested_seconds', 'stop', 'reason'}, '行动提议字段不完整。')
    need(type(value['proposal_id']) is str and ID.fullmatch(value['proposal_id']), '行动提议需要本输入内稳定的 proposal_id。')
    need(value['actor_id'] == packet['input'].get('actor_id'), '提议须属于本次实际主控角色；查看同伴不授予操作权。')
    kind = value['kind']; key = 'command' if kind == 'world' else 'intent'
    need(kind in ('world', 'play', 'journey') and type(value.get(key)) is dict
         and ('intent' if key == 'command' else 'command') not in value, '请选择原 world／play／journey 结构。')
    need(not set(value[key]) & {'request_id', 'actor_id', 'expected_revision', 'expected_world_revision', 'state'},
         '宿主绑定行动身份与当前修订；演员只提出原动作参数。')
    requested = value.get('requested_seconds')
    need(requested is None or type(requested) is int and 1 <= requested <= 86400, '请求时长需要实际整数秒。')
    seconds = value[key].get('seconds') if kind == 'journey' else None
    if seconds is not None:
        need(type(seconds) is int and 1 <= seconds <= 86400 and (requested is None or seconds <= requested), '实际推进不得超出本次请求时长。')
    if kind == 'play':
        offered = ((packet.get('current_authority') or {}).get('play') or {}).get('actions') or []
        intent = value['intent']
        need(any(all(row.get(key, {}) == intent.get(key, {}) for key in ('action_id', 'target_id', 'parameters'))
                 for row in offered), '只提出当前实际场景规则提供的操作与对象；没有规则来源的操作请保留为语义。')
    stop = value.get('stop')
    if stop is not None:
        need(type(stop) is dict and set(stop) == {'kind', 'detail', 'source_refs'}
             and stop['kind'] in ('complete', 'event', 'player_choice') and type(stop['detail']) is str
             and 0 < len(stop['detail']) <= 1000 and type(stop['source_refs']) is list, '停点须说明已知事件或玩家选择。')
        allowed = set((packet.get('director_request_port') or {}).get('allowed_refs') or [])
        allowed.update(row.get('event_id') for row in packet.get('pending_engine_results') or [])
        allowed.add(packet['input'].get('event_id'))
        need(all(type(ref) is str and (ref in allowed or ref.startswith('event:') and ref[6:] in allowed)
                 for ref in stop['source_refs']), '停点只能引用本输入实际提供的来源。')
        need(stop['kind'] != 'event' or bool(stop['source_refs']), '事件停点需要实际来源，不能凭空补事件。')
    need(not (requested is not None and seconds is not None and seconds < requested)
         or stop is not None and stop['kind'] != 'complete', '少于原愿望的实际时间须保留中断／选择口径。')
    for old in port.get('history') or []:
        proposal = old.get('proposal') or {}
        need(proposal.get('proposal_id') != value['proposal_id']
             and not (proposal.get('kind') == kind and proposal.get(key) == value[key]),
             '本输入已经处理过同一行动；只承接已记录结果，不重复执行。')
    return deepcopy(value)


class ActorActions:
    def __init__(self, host):
        self.host = host

    def original(self, s, input_id):
        return next((row for row in s.effective_view() if row['event_id'] == input_id
                     and row.get('type') == 'player.action' and row.get('branch_id') == s.branch_id), None)

    def enabled(self, s, trigger):
        return (trigger.get('type') == 'player.action' and (trigger.get('payload') or {}).get('kind') in ('act', 'say', 'request')
                and self.original(s, trigger.get('event_id')) is not None and not self.host.play._combat_active(s))

    def history(self, s, input_id):
        requests, results = [], {}
        for row in s.effective_view():
            if row['payload'].get('input_event_id') != input_id:
                continue
            if row.get('type') == REQUEST:
                requests.append(row['payload'])
            elif row.get('type') == RESULT:
                results[row['payload']['request_id']] = row['payload']
        return [deepcopy(results.get(row['request_id']) or {**row, 'status': 'unknown', 'must_stop': True,
            'detail': '原请求结果尚待查询；不另建请求重做行动。'}) for row in requests]

    def request_for(self, s, request_id):
        return next((row for row in s.effective_view() if row.get('type') == REQUEST
                     and row['payload'].get('request_id') == request_id), None)

    def binding(self, s, request_id):
        row = self.request_for(s, request_id)
        source = self.original(s, row['payload']['input_event_id']) if row is not None else None
        if source is None:
            return None
        return {'input_event_id': source['event_id'], 'input_text': source['payload'].get('text'),
                'actor_id': row['payload']['actor_id'],
                'input_clarification': '只承接本次正式结果；原愿望尚未落实的部分不写成成功。'}

    def boundary(self, s):
        """Read existing rule deadlines; do not invent a six-second text clock."""
        if s.state.get('common_world') is None:
            return None
        bridge, pack = self.host.world_actions.binding(s)
        from .combat_common_v3.world_operations import query_context
        from .combat_common_v3.world_survival import boundaries, _effect_boundaries
        context = query_context(s.state['party'], s.state['common_world'], s.state.get('combat_runtime'),
                                pack, self.host.world_actions.cscope(s))
        now = context.get('_world_epoch_seconds')
        if type(now) is not int:
            return None
        rows = boundaries(context, now + 86400) + _effect_boundaries(context)
        due = [max(0, row['at_seconds'] - now) for row in rows if type(row.get('at_seconds')) is int]
        return min(due) if due else None

    def journey_intent(self, s, intent, actor_id):
        """Bound elapsed time without inventing route progress or rest recovery."""
        from .host import HostError
        result = deepcopy(intent); boundary = self.boundary(s)
        if boundary == 0:
            raise HostError('ACTOR_WORLD_EVENT_DUE', 409, '当前已有到点规则事件；本次不先推进后续时间。')
        if result.get('action_id') == 'journey.wait':
            if boundary is not None:
                result['seconds'] = min(result['seconds'], boundary)
        elif result.get('action_id') == 'journey.travel' and boundary is not None:
            view = self.host.play._journey_view(s, actor_id=actor_id)['view']
            route = next((row for row in view.get('routes') or [] if row['route_id'] == result.get('route_id')), None)
            if route is not None and route.get('duration_seconds', 0) > boundary:
                raise HostError('ACTOR_PARTIAL_ROUTE_UNSUPPORTED', 409,
                    '现有路线规则只支持完整到达，途中已有更早规则边界；本次未出发、未到达，也未预加整段时间。')
        return result

    def journey_stop_reasons(self, s, proposal, result):
        """Read the actual B result and C events; a completed trip is not a stop.

        B supplies duration_seconds and arrival_encounters/pending_encounters.
        C supplies any save/effect/survival events in its completed tick frame.
        A pending clock choice is temporary and is recomputed after settlement.
        """
        reasons = []
        stop = (proposal.get('stop') or {}).get('kind')
        if stop in ('event', 'player_choice'):
            reasons.append('declared_' + stop)
        if not result.get('committed'):
            return reasons + ['awaiting_result']
        receipt = result.get('receipt') or {}
        completed = receipt.get('result') or result.get('result') or {}
        actual = receipt.get('duration_seconds', completed.get('duration_seconds'))
        requested = proposal.get('requested_seconds')
        if requested is None and proposal.get('kind') == 'journey':
            requested = (proposal.get('intent') or {}).get('seconds')
        if type(requested) is int and type(actual) is int and actual < requested:
            reasons.append('shortened_duration')
        if proposal.get('kind') == 'world' and (proposal.get('command') or {}).get('action') == 'rest':
            reasons.append('interrupted_rest')  # This owner executed wait, never rest recovery.
        if receipt.get('arrival_encounters') or completed.get('pending_encounters'):
            reasons.append('arrival_encounter')
        rid = result.get('request_id') or receipt.get('request_id')
        if rid is not None:
            for event in s.effective_view():
                payload = event.get('payload') or {}
                if (event.get('type') == 'world.action_pending'
                        and (payload.get('pending') or {}).get('owner_request_id') == rid):
                    reasons.append('world_response')
                if event.get('type') != 'world.runtime' or event.get('request_id') != rid or payload.get('kind') not in ('tick', 'transit'):
                    continue
                world = payload.get('receipt') or {}
                frame = (world.get('source') or {}).get('frame') or {}
                events = ((frame.get('checkpoint') or {}).get('result_prefix') or {}).get('events') or []
                if events or world.get('rolls') or frame.get('responses'):
                    reasons.append('world_event')
        return sorted(set(reasons))

    def decorate_packet(self, s, trigger, packet):
        from .runtime_bindings import operation
        with operation(s):
            return self._decorate_packet(s, trigger, packet)

    def _decorate_packet(self, s, trigger, packet):
        if not self.enabled(s, trigger):
            return packet
        actor = self.host.world_actions.resolve_actor(s, (trigger.get('payload') or {}).get('actor_id'), controlled=True)
        packet['input']['actor_id'] = actor['actor_id']
        view = self.host.world_actions._view(s)
        current = {'scope': view['scope'], 'revision': view['revision'], 'actor_id': actor['actor_id'],
            **{key: deepcopy(view[key]) for key in ('actors', 'public_by_actor', 'options_by_actor',
                'owned_items_by_actor', 'shared_inventory')}}
        try:
            current['journey'] = self.host.play._journey_view(s, actor_id=actor['actor_id'])['view']
        except Exception as exc:
            if getattr(exc, 'code', None) is None: raise
            current['journey'] = {'unavailable': {'code': exc.code, 'detail': str(exc)}}
        definition = (((s.state.get('campaign') or {}).get('author_initial_source') or {}).get('definition') or {}).get('definition') or {}
        if definition.get('module_interactions') is not False:
            try: current['play'] = self.host.play._view(s, actor_id=actor['actor_id'])['view']
            except Exception as exc:
                if getattr(exc, 'code', None) is None: raise
                current['play'] = {'unavailable': {'code': exc.code, 'detail': str(exc)}}
        history = self.history(s, trigger['event_id'])
        packet['current_authority'] = current
        packet['actor_actions'] = {'schema': 'actor-actions/1', 'enabled': True, 'history': history,
            'must_stop': any(row.get('must_stop') for row in history) or len(history) >= MAX_AUTOMATIC_ACTIONS}
        return packet

    def require_current(self, s, context):
        current = (self.host.narrator.current if self.host.narrator is not None else None) or {}
        if (self.host.session is not s or self.host.closing or self.host.shutting_down
                or current.get('session') is not s or current.get('branch_id') != s.branch_id
                or current.get('call_id') != context.get('call_id') or current.get('token').cancelled
                or self.original(s, context.get('input_event_id')) is None):
            from .host import HostError
            raise HostError('ACTOR_ACTION_SOURCE_CHANGED', 409, '原输入或演员调用已经变化，本次不执行行动。')

    def sources_valid(self, s, trigger, packet):
        if not (packet.get('actor_actions') or {}).get('enabled'):
            return True
        current = packet.get('current_authority') or {}
        return (self.enabled(s, trigger) and current.get('revision') == s.revision
                and current.get('scope') == self.host.world_actions.scope(s))

    def request_draft(self, s, trigger, proposal, call_id):
        context = {'input_event_id': trigger['event_id'], 'call_id': call_id}
        self.require_current(s, context)
        rid = 'actor-action:' + trigger['event_id'] + ':' + proposal['proposal_id']
        return ev.draft(REQUEST, {'input_event_id': trigger['event_id'], 'actor_id': proposal['actor_id'],
            'request_id': rid, 'proposal': deepcopy(proposal)}, source='narrator', call_id=call_id,
            causation_id=trigger['event_id'])

    def execute(self, s, trigger, requested, call_id):
        from .runtime_bindings import operation
        with operation(s):
            return self._execute(s, trigger, requested, call_id)

    def _execute(self, s, trigger, requested, call_id):
        row = requested['payload']; rid = row['request_id']; proposal = row['proposal']
        context = {'call_id': call_id, 'input_event_id': trigger['event_id']}
        self.require_current(s, context)
        actor = self.host.world_actions.resolve_actor(s, proposal['actor_id'], controlled=True)
        kind = proposal['kind']; must_stop = (proposal.get('stop') or {}).get('kind') in ('event', 'player_choice')
        try:
            if kind == 'world':
                command = self.host.world_actions.command(s, proposal['command'], name=actor['name'])
                bridge, pack = self.host.world_actions.binding(s)
                preview = bridge.world_preview(s.state, pack, scope=self.host.world_actions.cscope(s), command=command,
                    module_permission=self.host.world_actions.module_permission(s, command))
                if preview.get('disposition') == 'encounter':
                    from .host import HostError
                    raise HostError('ACTOR_ENCOUNTER_REQUIRED', 409,
                        '这项起手需要真实遭遇流程；本次未施放或扣费。请沿已有 encounter_proposal 与原战斗确认入口继续。')
                boundary = self.boundary(s); duration = preview.get('duration_seconds')
                if type(duration) is int and boundary is not None and boundary < duration:
                    from .host import HostError
                    if boundary == 0:
                        raise HostError('ACTOR_WORLD_EVENT_DUE', 409, '现有规则事件已经到点；本次未开始新的耗时行为。')
                    if command.get('action') != 'rest':
                        raise HostError('ACTOR_PARTIAL_OPERATION_UNSUPPORTED', 409,
                            '本规则操作不支持途中结算，且已有更早规则边界；本次未支付、未完成，也未预加整段时间。')
                    intent = {'request_id': rid, 'action_id': 'journey.wait', 'seconds': boundary}
                    result = self._journey(s, trigger, intent, actor['actor_id'], context)
                    must_stop = True
                else:
                    result = self.host.world_actions.perform(s, {'request_id': rid, 'scope': self.host.world_actions.scope(s),
                        'expected_revision': s.revision, 'kind': 'command', 'actor_id': actor['actor_id'],
                        'command': deepcopy(proposal['command'])}, command, actor_context=context)
            else:
                intent = deepcopy(proposal['intent']); intent['request_id'] = rid
                if kind == 'journey':
                    intent = self.journey_intent(s, intent, actor['actor_id'])
                    result = self._journey(s, trigger, intent, actor['actor_id'], context)
                else:
                    body = {'scope': self.host.world_actions.scope(s), 'expected_revision': s.revision,
                            'actor_id': actor['actor_id'], 'intent': intent}
                    preview = self.host.play.preview(body)['preview']
                    duration = (preview.get('result') or {}).get('duration_seconds'); boundary = self.boundary(s)
                    if type(duration) is int and boundary is not None and boundary < duration:
                        from .host import HostError
                        raise HostError('ACTOR_PARTIAL_OPERATION_UNSUPPORTED', 409,
                            '场景规则不支持这项操作的中途状态，且已有更早规则边界；本次没有先结算整段行为。')
                    result = self.host.play.act(body, actor_context=context)
            stop_reasons = self.journey_stop_reasons(s, proposal, result) if (
                kind == 'journey' or kind == 'world' and must_stop
                and ((result.get('receipt') or {}).get('intent') or {}).get('action_id') == 'journey.wait') else []
            must_stop = must_stop or bool(stop_reasons)
            if len(self.history(s, trigger['event_id'])) >= MAX_AUTOMATIC_ACTIONS:
                must_stop = True; stop_reasons.append('continuation_limit')
            status = 'committed' if result.get('committed') else 'pending'
            outcome = {'input_event_id': trigger['event_id'], 'request_id': rid, 'proposal': deepcopy(proposal),
                'status': status, 'event_id': result.get('event_id'), 'must_stop': must_stop,
                'stop_reasons': stop_reasons,
                'detail': '本次已有实际停点或需要玩家继续确认；保留原文与已完成结果，交回下一步。' if must_stop else '原规则结果已返回，可沿原文中尚未完成的明确意图继续。'}
        except Exception as exc:
            if getattr(exc, 'code', None) in ('SAVE_PENDING', 'MODEL_ATTEMPT_SAVE_PENDING', 'MODEL_AUDIT_PENDING'):
                raise
            if getattr(exc, 'code', None) is None:
                raise
            original = self.status(s, rid)
            status = 'committed' if original.get('committed') else 'not_started' if original.get('status') == 'not_found' else 'pending'
            outcome = {'input_event_id': trigger['event_id'], 'request_id': rid, 'proposal': deepcopy(proposal),
                'status': status, 'event_id': original.get('event_id'), 'must_stop': True,
                'error': {'code': exc.code, 'detail': str(exc)}}
        self.host._commit(s, [ev.draft(RESULT, outcome, source='engine', causation_id=requested['event_id'])],
                          request_id=rid + ':actor-result', state_changed=False, beat_id=trigger.get('beat_id'))
        return outcome

    def _journey(self, s, trigger, intent, actor_id, context):
        view = self.host.play._journey_view(s, actor_id=actor_id)['view']
        if view.get('requires_clock_declaration'):
            return self.host.journey_input.actor_proposal(s, trigger, intent['request_id'], intent, actor_id)
        intent.pop('clock_declaration_id', None)
        return self.host.play.journey_act({'scope': self.host.world_actions.scope(s), 'expected_revision': s.revision,
            'actor_id': actor_id, 'intent': intent}, actor_context=context)

    def status(self, s, rid):
        """Query actual owners after an exception; an error does not imply no cost."""
        results = []
        for query in (lambda: self.host.world_actions._status(s, rid), lambda: self.host.play._journey_status(s, rid),
                      lambda: self.host.play._status(s, rid, self.host.play._lib())):
            try:
                results.append(query())
            except Exception as exc:
                if getattr(exc, 'code', None) is None: raise
                if exc.code in ('SAVE_PENDING', 'MODEL_ATTEMPT_SAVE_PENDING', 'MODEL_AUDIT_PENDING'): raise
                results.append({'status': 'unknown', 'committed': False})
        return next((row for row in results if row.get('committed')), None) or next(
            (row for row in results if row.get('status') != 'not_found'), results[0])

    def confirmation_cancelled(self, s, trigger, rid, detail):
        requested = self.request_for(s, rid)
        if requested is None or self.original(s, trigger['event_id']) is None:
            return
        outcome = {'input_event_id': trigger['event_id'], 'request_id': rid,
            'proposal': deepcopy(requested['payload']['proposal']), 'status': 'not_started', 'must_stop': True,
            'error': {'code': 'ACTOR_CONFIRMATION_CANCELLED', 'detail': detail}}
        saved = self.host._commit(s, [ev.draft(RESULT, outcome, source='engine', causation_id=requested['event_id'])],
            request_id=rid + ':cancelled', state_changed=False, beat_id=trigger.get('beat_id'))[0]
        if not self.host.play._combat_active(s) and self.continuation(s, trigger, saved['event_id']) is not None:
            self.host.narrator.continue_beat(trigger)

    def continued(self, s, input_id):
        result = set()
        for row in s.effective_view():
            if row.get('type') == CONTINUE and row['payload'].get('input_event_id') == input_id:
                result.add(row['payload'].get('result_event_id'))
                result.update(row['payload'].get('receipt_event_ids') or [])
        return result

    def continuation(self, s, trigger, result_id):
        if self.host.session is not s or self.original(s, trigger.get('event_id')) is None:
            return None
        if result_id in self.continued(s, trigger['event_id']):
            return None
        from .action_story import receipts
        receipt_ids = [row['event_id'] for row in receipts(s) if row['payload'].get('input_event_id') == trigger['event_id']]
        self.host._commit(s, [ev.draft(CONTINUE, {'input_event_id': trigger['event_id'], 'result_event_id': result_id,
            'receipt_event_ids': receipt_ids},
            source='engine', causation_id=result_id)], request_id='actor-continue:' + result_id,
            state_changed=False, beat_id=trigger.get('beat_id'), snapshot=False)
        return {'session': s, 'trigger': deepcopy(trigger)}

    def after_commit(self, s, envs):
        linked = [row for row in envs if row.get('type') == 'action.receipt'
                  and row['payload'].get('actor_action_owned')
                  and self.original(s, (row.get('payload') or {}).get('input_event_id')) is not None]
        if not linked:
            return False
        for receipt in linked:
            # While the proposing actor still owns the slot, execute() records
            # its result. Later responses/reopening reconcile that exact owner.
            if not (self.host.narrator is not None and self.host.narrator.busy()):
                self.record_settled(s, receipt)
        narrator = self.host.narrator
        if narrator is not None and not narrator.busy() and not self.host.model_recovering:
            self.start_pending(s)
        return True

    def record_settled(self, s, receipt):
        source = next((row for row in s.effective_view() if row['event_id'] == receipt['payload']['source_event_id']), None)
        requested = self.request_for(s, source.get('request_id')) if source is not None else None
        if requested is None:
            return
        rid = requested['payload']['request_id']; proposal = requested['payload']['proposal']
        old = next((row for row in reversed(s.effective_view()) if row.get('type') == RESULT
                    and row['payload'].get('request_id') == rid), None)
        if old is not None and old['payload'].get('status') == 'committed':
            return
        updated = deepcopy(old['payload']) if old is not None else {
            'input_event_id': requested['payload']['input_event_id'], 'request_id': rid, 'proposal': deepcopy(proposal)}
        reasons = self.journey_stop_reasons(s, proposal, {'committed': True, 'request_id': rid,
            'receipt': (source.get('payload') or {}).get('receipt') or {}}) if source['type'] == 'engine.journey' else (
                ['declared_' + proposal['stop']['kind']] if (proposal.get('stop') or {}).get('kind') in ('event', 'player_choice') else [])
        if updated.get('error'):
            reasons.append('previous_error')
        if len(self.history(s, requested['payload']['input_event_id'])) >= MAX_AUTOMATIC_ACTIONS:
            reasons.append('continuation_limit')
        updated.update(must_stop=bool(reasons), stop_reasons=reasons,
            detail='原规则结果已保存；按实际停点判断是否继续原输入中的明确意图。')
        updated.update(status='committed', event_id=source['event_id'])
        self.host._commit(s, [ev.draft(RESULT, updated, source='engine', causation_id=source['event_id'])],
            request_id=rid + ':actor-settled', state_changed=False,
            beat_id=self.original(s, receipt['payload']['input_event_id']).get('beat_id'), snapshot=False)

    def retry_narration(self, s, receipt, request_id):
        trigger = self.original(s, receipt['payload'].get('input_event_id'))
        if trigger is None:
            from .host import HostError
            raise HostError('ACTOR_ACTION_SOURCE_CHANGED', 409, '原输入已不在当前分支，不能另造一次承接。')
        self.record_settled(s, receipt)
        self.host._commit(s, [ev.draft(CONTINUE, {'input_event_id': trigger['event_id'],
            'result_event_id': receipt['event_id'], 'receipt_event_ids': [receipt['event_id']], 'retry': True},
            source='engine', causation_id=receipt['event_id'])], request_id=request_id,
            state_changed=False, beat_id=trigger.get('beat_id'), snapshot=False)
        call_id = self.host.narrator.continue_beat(trigger)
        return {'ok': True, 'request_id': request_id, 'call_id': call_id,
                'event_id': trigger['event_id'], 'beat_id': trigger.get('beat_id')}

    def start_pending(self, s):
        from .action_story import receipts, consumed_ids
        if self.host.session is not s or self.host.model_recovering or self.host.closing or self.host.shutting_down:
            return None
        narrator = self.host.narrator
        if (narrator is None or narrator.busy() or s.state.get('world_action_pending') is not None
                or self.host.play._combat_active(s)):
            return None
        consumed = consumed_ids(s)
        for receipt in receipts(s):
            if receipt['event_id'] in consumed:
                continue
            if not receipt['payload'].get('actor_action_owned'):
                continue
            trigger = self.original(s, receipt['payload'].get('input_event_id'))
            if trigger is None or receipt['event_id'] in self.continued(s, trigger['event_id']):
                continue
            self.record_settled(s, receipt)
            ready = self.continuation(s, trigger, receipt['event_id'])
            if ready is not None:
                return narrator.continue_beat(trigger)
        return None
