"""Explicit first-scene rendering from a real system event; never player input."""
from copy import deepcopy

from . import events as ev
from .model_diagnostics import error_detail, http_status, public_text

REQUEST = 'scene.opening_requested'
COMMAND = 'scene.opening_command'
PROGRESS = 'scene.opening_progress'
ACTOR_TRIGGERS = ('player.action', 'action.narration_requested', REQUEST)
CUE = '载入已经保存的首场景：呈现当前位置、已在场人物与眼前可感知的局面，把下一步选择留给玩家。没有玩家行动需要代演，不执行动作、检定、扣费、旅行或时间推进。'


def _error(code, detail, status=409):
    from .host import HostError
    return HostError(code, status, detail)


class SceneOpening:
    def __init__(self, host):
        self.host = host

    @staticmethod
    def _scene(s):
        return (s.scene or {}).get('scene_id')

    def source(self, s):
        entered = next((row for row in s.effective_view() if row.get('type') == 'scene.entered'
                        and (row.get('payload') or {}).get('cause') == 'game_create'), None)
        return {'game_id': s.game_id, 'branch_id': s.branch_id, 'scene_id': self._scene(s),
                'engine_revision': s.revision,
                'scene_entered_event_id': entered.get('event_id') if entered else None, 'opening_event_id': None}

    def _roots(self, s):
        return [row for row in s.effective_view() if row.get('type') == REQUEST]

    def _commands(self, s, root):
        rid = root['payload']['opening_request_id']
        return [row for row in s.effective_view() if row.get('type') == COMMAND
                and (row.get('payload') or {}).get('opening_request_id') == rid]

    def _find(self, s, rid=None):
        roots = self._roots(s)
        if rid:
            root = next((row for row in roots if row['payload']['opening_request_id'] == rid), None)
            if root:
                return root
            command = next((row for row in s.effective_view() if row.get('type') == COMMAND
                            and (row.get('payload') or {}).get('request_id') == rid), None)
            if command:
                return next((row for row in roots if row['payload']['opening_request_id'] == command['payload']['opening_request_id']), None)
            return None
        return next((row for row in reversed(roots) if (row['payload'].get('source') or {}).get('branch_id') == s.branch_id), None)

    def _why_stale(self, s, root):
        source = root['payload']['source']
        if self.host.session is not s or any(source.get(key) != value for key, value in
                (('game_id', s.game_id), ('branch_id', s.branch_id), ('scene_id', self._scene(s)), ('engine_revision', s.revision))):
            return '开场原局、分支、场景或权威状态已变化。'
        view = s.effective_view()
        ids = {row['event_id'] for row in view}
        if root['event_id'] not in ids or source.get('scene_entered_event_id') not in ids:
            return '原开场或初始进场事件已失效。'
        if any(row.get('type') in ('player.action', 'action.narration_requested') and row['seq'] > root['seq'] for row in view):
            return '开场之后已有玩家输入或新的已结算行动；原开场不会抢写正文。'
        return None

    def _actor(self, s, root):
        current = (getattr(self.host.narrator, 'current', None) or {})
        prefix = 'beat:' + root['event_id'] + ':g:'
        return current if current.get('session') is s and str(current.get('operation_key') or '').startswith(prefix) else None

    def _task(self, s, root):
        director = self.host.director_v2
        if director is None:
            return None
        rows = [row for row in director.project(s).tasks.values() if row.get('trigger_event_id') == root['event_id']]
        return max(rows, key=lambda row: (int(row.get('opened_seq') or 0), int(row.get('generation') or 0))) if rows else None

    def _waiting(self, root):
        return any(thread.is_alive() and thread.name.endswith(str(root.get('beat_id'))) for thread in self.host._director_threads)

    @staticmethod
    def _director_error(task):
        if not task:
            return None
        error = task.get('error') if isinstance(task.get('error'), dict) else {}
        status = task.get('status')
        if not error and status not in ('failed', 'invalid_output', 'cancelled', 'interrupted', 'outcome_unknown',
                                        'insufficient_context', 'awaiting_main_director', 'unconfigured', 'stale'):
            return None
        code = public_text(error.get('code'), limit=100)
        malformed = status == 'invalid_output' or code == 'DIRECTOR_CONTRACT_INVALID'
        kind = public_text(error.get('kind'), limit=100) or ('schema' if malformed else status)
        summary = ('导演回复格式不正确' if malformed else {
            'failed': '导演调用失败', 'cancelled': '导演任务已取消', 'interrupted': '导演任务已中断',
            'outcome_unknown': '导演调用结果尚未确认', 'insufficient_context': '导演所需材料尚不完整',
            'awaiting_main_director': '等待主导演处理', 'unconfigured': '导演连接尚未配置',
            'stale': '原导演任务的依据已变化',
        }.get(status, '导演任务尚未给出可采用结果'))
        return {'code': code, 'kind': kind, 'summary': summary,
                'detail': public_text(error.get('detail'), limit=1000)}

    def trigger_allowed(self, s, trigger):
        if trigger.get('type') != REQUEST:
            return True
        if self.host.closing or self.host.shutting_down or self._why_stale(s, trigger):
            return False
        commands = self._commands(s, trigger)
        if commands and commands[-1]['payload']['operation'] == 'cancel':
            return False
        return not any(row.get('type') == 'narration.rendered' and row.get('causation_id') == trigger['event_id']
                       for row in s.effective_view())

    def _view(self, s, root=None):
        source = self.source(s)
        result = {'status': 'unavailable', 'can_start': False, 'opening_request_id': None, 'source': source,
                  'call_id': None, 'director_task_id': None, 'narration_event_id': None,
                  'allowed_actions': [], 'continuation_kind': None, 'error': None,
                  'director_task_status': None, 'director_task_error': None, 'busy': False,
                  'actor_busy': False, 'director_busy': False, 'waiting_for_continuation': False}
        view = s.effective_view()
        if root is None:
            prose = next((row for row in view if row.get('type') == 'narration.rendered'), None)
            if prose:
                result.update(status='completed', narration_event_id=prose['event_id'])
                return result
            entered = next((row for row in view if row['event_id'] == source['scene_entered_event_id']), None)
            if (entered is not None and entered.get('scene_id') == source['scene_id']
                    and not any(row.get('type') in ('player.action', 'action.narration_requested') for row in view)
                    and not (s.state.get('combat') or {}).get('active') and not s.state.get('combat_runtime')):
                result.update(status='not_started', can_start=True, allowed_actions=['start'])
            return result
        rid = root['payload']['opening_request_id']
        saved_source = root['payload']['source']
        result.update(opening_request_id=rid, source={**deepcopy(saved_source), 'engine_revision': s.revision},
                      opening_source_revision=saved_source['engine_revision'])
        progress = [row for row in view if row.get('type') == PROGRESS and row.get('causation_id') == root['event_id']]
        audits = [row for row in view if row.get('type') == 'model.call_recorded' and row.get('causation_id') == root['event_id']
                  and (row.get('payload') or {}).get('purpose') == 'beat']
        if progress:
            result['call_id'] = progress[-1]['payload'].get('call_id')
        if audits:
            result['call_id'] = audits[-1].get('call_id') or audits[-1]['payload'].get('call_id') or result['call_id']
        task = self._task(s, root)
        result['director_task_id'] = (task or {}).get('task_id')
        result['director_task_status'] = (task or {}).get('status')
        result['director_task_error'] = self._director_error(task)
        actor = self._actor(s, root)
        director_current = getattr(self.host.director_v2, 'task_current', None) or {}
        director_busy = director_current.get('trigger_event_id') == root['event_id'] and not director_current.get('settled')
        waiting = self._waiting(root)
        busy = bool(actor or director_busy or waiting)
        result.update(busy=busy, actor_busy=bool(actor), director_busy=bool(director_busy),
                      waiting_for_continuation=waiting)
        prose = next((row for row in view if row.get('type') == 'narration.rendered' and row.get('causation_id') == root['event_id']), None)
        if prose:
            result.update(status='completed', narration_event_id=prose['event_id'], call_id=prose.get('call_id'))
            return result
        why = self._why_stale(s, root)
        if why:
            result.update(status='stale', error={'code': 'OPENING_SOURCE_STALE', 'detail': why})
            return result
        commands = self._commands(s, root)
        cancelled = bool(commands and commands[-1]['payload']['operation'] == 'cancel')
        if cancelled:
            continuation = ('resume_after_director' if (task or {}).get('status') == 'answered'
                            else 'continue_without_direction' if task else 'actor_retry')
            if (task or {}).get('continuation_request_id') or (task or {}).get('status') == 'continued_without_direction':
                continuation = 'actor_retry'
            result.update(status='cancelling' if busy else 'cancelled', allowed_actions=[] if busy else ['continue'], continuation_kind=continuation)
            return result
        if actor:
            result.update(status='running', call_id=actor.get('call_id'), allowed_actions=['cancel'])
            return result
        if director_busy or self._waiting(root):
            result.update(status='awaiting_director', allowed_actions=['cancel'])
            return result
        if task and task.get('status') != 'continued_without_direction' and not task.get('continuation_request_id'):
            status = task.get('status')
            allowed = status == 'answered' or status in ('failed', 'invalid_output', 'cancelled', 'interrupted',
                'outcome_unknown', 'insufficient_context', 'awaiting_main_director')
            if task.get('user_target'):
                allowed = bool(self.host.director_v2.task(task['task_id'])['task'].get('allowed_actor_actions'))
            result.update(status='awaiting_director', allowed_actions=['continue', 'cancel'] if allowed else ['cancel'],
                continuation_kind='resume_after_director' if status == 'answered' else 'continue_without_direction',
                error=None if status == 'answered' else {'code': 'OPENING_DIRECTOR_PENDING', 'detail': '原导演任务尚未给出可采用结果；可查看任务，或明确沿当前有效指导继续。'})
            return result
        failures = [row for row in view if row.get('type') in ('beat.failed', 'beat.cancelled') and row.get('causation_id') == root['event_id']]
        error = {'code': 'OPENING_ACTOR_FAILED', 'detail': '首场景正文尚未发布；原调用记录保留，可查询后明确继续。'}
        if failures:
            last = failures[-1]['payload']
            result['call_id'] = failures[-1].get('call_id') or last.get('call_id') or result['call_id']
            if (last.get('delivery') or {}).get('state') == 'outcome_unknown':
                error = {'code': 'OPENING_OUTCOME_UNKNOWN', 'detail': '上次首场景调用结果未确认，可能已计费；请先查询原调用。'}
        if audits and error['code'] != 'OPENING_OUTCOME_UNKNOWN':
            public = audits[-1]['payload']
            if error_detail(public):
                error.update(detail=error_detail(public), http_status=http_status(public))
        result.update(status='failed', allowed_actions=['continue', 'cancel'], continuation_kind='actor_retry', error=error)
        return result

    def get(self, request_id=None):
        with self.host.lock:
            s = self.host._require_game()
            if request_id:
                self.host._require_request_id({'request_id': request_id})
            root = self._find(s, request_id)
            if request_id and root is None:
                raise _error('OPENING_REQUEST_NOT_FOUND', '没有找到这个开场请求。', 404)
            return self._view(s, root)

    def _scope(self, s, body):
        expected = {'game_id': s.game_id, 'branch_id': s.branch_id, 'expected_scene_id': self._scene(s), 'expected_revision': s.revision}
        if any(body.get(key) != value for key, value in expected.items()) or type(body.get('expected_revision')) is not int:
            raise _error('OPENING_SOURCE_STALE', '局、分支、场景或revision已变化，请查询原开场状态。')

    def act(self, body):
        keys = {'request_id', 'operation', 'game_id', 'branch_id', 'expected_scene_id', 'expected_revision'}
        if isinstance(body, dict) and body.get('operation') in ('continue', 'cancel'):
            keys.add('opening_request_id')
        if not isinstance(body, dict) or set(body) != keys or body.get('operation') not in ('start', 'continue', 'cancel'):
            raise _error('OPENING_REQUEST_INVALID', '首场景只接受明确start、continue或cancel及实际来源。', 422)
        rid = self.host._require_request_id(body)
        with self.host.lock:
            s = self.host._require_game()
            prior = self._find(s, rid)
            if prior:
                records = [prior] + self._commands(s, prior)
                original = next((row['payload'].get('body') for row in records
                                 if row['payload'].get('request_id', row['payload'].get('opening_request_id')) == rid), None)
                if original != body:
                    raise _error('OPENING_REQUEST_REUSED', '此RID已用于另一份开场操作；请查询原请求。')
                return self._view(s, prior)
            self._scope(s, body)
            if body['operation'] == 'start':
                root = self._find(s)
                if root is not None:
                    return self._view(s, root)
                current = self._view(s)
                if not current['can_start']:
                    raise _error('OPENING_ALREADY_PRESENT', '首场景已呈现或当前已有输入；不会另起系统开场。')
                if self.host.narrator is None:
                    raise _error('OPENING_NOT_CONTINUABLE', '演员服务尚未就绪。')
                if self.host.narrator.busy() or self.host.director_v2 is not None and self.host.director_v2.busy():
                    raise _error('OPENING_BUSY', '当前已有演员或导演工作，请先查询。')
                source = self.source(s)
                draft = ev.draft(REQUEST, {'opening_request_id': rid, 'body': deepcopy(body), 'source': source,
                    'text': CUE, 'kind': 'system', 'system_origin': True}, source='engine', causation_id=source['scene_entered_event_id'])
                draft['event_id'] = ev.new_ulid()
                source['opening_event_id'] = draft['event_id']
                beat = s.next_id('b')
                s.meta['current_beat'] = beat
                root = self.host._commit(s, [draft], request_id=rid, state_changed=False, beat_id=beat, snapshot=False)[0]
                self._launch(s, root, rid)
                return self._view(s, root)
            self.host._require_request_id({'request_id': body['opening_request_id']})
            root = self._find(s, body['opening_request_id'])
            if root is None:
                raise _error('OPENING_REQUEST_NOT_FOUND', '没有找到原开场请求。', 404)
            current = self._view(s, root)
            if body['operation'] not in current['allowed_actions']:
                raise _error('OPENING_BUSY' if current['status'] in ('running', 'cancelling') else 'OPENING_NOT_CONTINUABLE',
                             '该开场当前没有这个动作；请保留原请求并查询状态。')
            if body['operation'] == 'continue' and (self.host.narrator is None or self.host.narrator.busy() or self._waiting(root)):
                raise _error('OPENING_BUSY', '原工作尚未停止，请先查询。')
            self.host._commit(s, [ev.draft(COMMAND, {'request_id': rid, 'opening_request_id': root['payload']['opening_request_id'],
                'operation': body['operation'], 'body': deepcopy(body)}, source='author', causation_id=root['event_id'])],
                request_id=rid, state_changed=False, beat_id=root.get('beat_id'), snapshot=False)
            if body['operation'] == 'cancel':
                actor = self._actor(s, root)
                if actor:
                    self.host.narrator.cancel(actor['call_id'])
                director = self.host.director_v2
                if director is not None:
                    with director._lock:
                        cur = director.task_current
                        if cur and cur.get('trigger_event_id') == root['event_id']:
                            cur['token'].cancel()
            else:
                self._launch(s, root, rid, current['continuation_kind'])
            return self._view(s, root)

    def _launch(self, s, root, operation_id, continuation=None):
        try:
            task = self._task(s, root)
            if continuation in ('resume_after_director', 'continue_without_direction') and task:
                outcome = self.host.director_v2.continue_task(task['task_id'], {'request_id': operation_id + '.actor'})
            elif continuation == 'actor_retry':
                outcome = {'call_id': self.host.narrator.continue_beat(root, frozen_retry=True)}
            else:
                outcome = self.host.schedule_opening_actor(s, root)
            # Actual current/audit/task records already expose IDs. Adding a
            # post-launch progress event would invalidate legacy frozen context.
            return outcome
        except Exception as exc:
            if getattr(exc, 'code', None) in ('SAVE_PENDING', 'MODEL_ATTEMPT_SAVE_PENDING', 'MODEL_AUDIT_PENDING'):
                raise
            self.host._commit(s, [ev.draft(PROGRESS, {'opening_request_id': root['payload']['opening_request_id'],
                'operation_request_id': operation_id, 'call_id': None, 'error': {'code': 'OPENING_PREPARATION_FAILED',
                    'detail': '首场景尚未启动或完成；请查询原请求后明确继续。'}}, source='author', causation_id=root['event_id'])],
                request_id=operation_id + '.failed', state_changed=False, beat_id=root.get('beat_id'), snapshot=False)
