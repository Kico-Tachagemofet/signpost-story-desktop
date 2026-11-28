"""Saved C world frames. Host owns transport; C alone replays the prefix."""
from copy import deepcopy

from . import events as ev
from .world_choice_protocol import digest

KEY = 'world_action_pending'


class WorldActionPending:
    def __init__(self, gateway): self.gateway, self.host = gateway, gateway.host

    def current(self, s):
        value = s.state.get(KEY)
        if value is None: return None
        if (type(value) is not dict or value.get('schema') != 'host-world-action-pending/1'
                or value.get('origin_scope') != self.gateway.cscope(s)):
            self.gateway.error('WORLD_PENDING_SOURCE', '原待回应动作的场景来源需要核对。')
        event = next((e for e in s.effective_view() if e['event_id'] == value.get('source_event_id')
            and e.get('source') == 'engine' and e.get('type') == 'world.action_pending'), None)
        if event is None or event['payload'].get('pending') != {k: v for k, v in value.items() if k != 'source_event_id'}:
            self.gateway.error('WORLD_PENDING_SOURCE', '原待回应动作尚缺实际保存的前缀来源。')
        return deepcopy(value)

    def require_idle(self, s):
        if s.state.get(KEY) is not None:
            self.gateway.error('WORLD_RESPONSE_REQUIRED', '先接回当前真实数值回应，再继续原动作。')

    def projection(self, s, *, actor=None):
        pending = self.current(s)
        if pending is None: return None
        bridge, pack = self.gateway.binding(s)
        actor = actor or pending['frame']['window']['responder_id']
        value = bridge.world_pending_view(s.state, pack, scope=pending['frame']['scope'],
            pending=pending['frame'], observer_id=actor)
        return value

    def view(self, s, *, actor=None):
        pending = self.current(s)
        if pending is None: return None
        value = self.projection(s, actor=actor)
        window = deepcopy(value.get('pending_window'))
        return {'owner_request_id': pending['owner_request_id'], 'entry_request_id': pending['owner_request_id'],
            'entry_kind': pending['entry_kind'],
            'stage': value['stage'], 'pending_window': window,
            'pending_facts': deepcopy(value.get('pending_facts')),
            'actor_id': window['responder_id'] if window else None,
            'can_respond': bool(window and self.gateway.resolve_actor(s, window['responder_id'])['can_control']),
            'companion': self.gateway.intents.summary(s)}

    def status(self, s, rid):
        pending = self.current(s)
        if pending is None or rid != pending['owner_request_id']: return None
        return {'ok': True, 'scope': self.gateway.scope(s), 'revision': s.revision,
            'request_id': rid, 'status': 'pending', 'committed': False, 'mechanical_committed': False,
            'prefix_recorded': True, 'models_required': False, 'pending': self.view(s)}

    def capture(self, s, body, frame, *, command=None, authority='player', choice=None,
                entry_kind='world', arrival_scene_id=None, response_body=None, response_choice=None):
        if frame.get('status') != 'pending' or frame.get('window') is None:
            self.gateway.error('WORLD_PENDING_SOURCE', 'C待回应提议缺少当前真实窗口。')
        previous = s.state.get(KEY)
        row = deepcopy(previous) if previous is not None else {
            'schema': 'host-world-action-pending/1', 'owner_request_id': body['request_id'],
            'entry_kind': entry_kind, 'origin_scope': self.gateway.cscope(s), 'body': deepcopy(body),
            'input_sha256': self.gateway.signature(body), 'command': deepcopy(command), 'authority': authority,
            'choice_request_id': choice['request_id'] if choice else None, 'arrival_scene_id': arrival_scene_id}
        row.pop('source_event_id', None); row['frame'] = deepcopy(frame)
        event = ev.draft('world.action_pending', {'pending': deepcopy(row)}, source='engine')
        event['event_id'] = ev.new_ulid(); row['source_event_id'] = event['event_id']
        work = deepcopy(s.state); work[KEY] = row
        if choice is not None:
            self.gateway.intents.attach_execution(s, work, choice, body['request_id'], event['event_id'])
        if response_body is not None:
            self.attach_response(s, work, [event], response_body, row['owner_request_id'], response_choice)
        s.state = work
        self.host._commit(s, [event], request_id=row['owner_request_id'], state_changed=True)
        return (self.response_status(s, response_body['request_id']) if response_body is not None
            else self.status(s, row['owner_request_id']))

    def attach_response(self, s, work, drafts, body, owner_rid, choice=None):
        owner = next((d for d in drafts if d.get('type') == 'world.runtime'), drafts[-1])
        owner.setdefault('event_id', ev.new_ulid())
        owner['payload']['world_response_request'] = {'request_id': body['request_id'],
            'input_sha256': self.gateway.signature(body), 'owner_request_id': owner_rid,
            'entry_kind': (s.state.get(KEY) or {}).get('entry_kind', 'world')}
        if choice is not None:
            self.gateway.intents.attach_execution(s, work, choice, body['request_id'], owner['event_id'])

    def response_status(self, s, rid):
        for event in reversed(s.effective_view()):
            value = (event.get('payload') or {}).get('world_response_request') or {}
            if event.get('source') != 'engine' or value.get('request_id') != rid: continue
            if event['type'] == 'world.action_pending':
                result = self.status(s, value['owner_request_id'])
            else: result = None
            if result is None:
                if value.get('entry_kind') == 'play':
                    result = self.host.play._status(s, value['owner_request_id'], self.host.play._lib())
                elif value.get('entry_kind') == 'journey':
                    result = self.host.play._journey_status(s, value['owner_request_id'])
                else: result = self.gateway._status(s, value['owner_request_id'])
            return {**result, 'request_id': rid, 'owner_request_id': value['owner_request_id'],
                'mechanical_committed': result.get('mechanical_committed', result.get('committed') is True)}
        return None

    def replay_response(self, s, body):
        for event in reversed(s.effective_view()):
            value = (event.get('payload') or {}).get('world_response_request') or {}
            if value.get('request_id') == body['request_id']:
                if value['input_sha256'] != self.gateway.signature(body):
                    self.gateway.error('REQUEST_REUSE', '原回应请求已经用于另一项选择。')
                return self.response_status(s, body['request_id']) | {'replayed': True}
        return None

    def respond(self, s, body, *, choice=None):
        row = self.current(s)
        if row is None: self.gateway.error('WORLD_RESPONSE_REQUIRED', '当前没有尚待回应的世界动作。')
        actor = (self.gateway.intents.actor(s, choice, body)['actor_id'] if choice is not None
                 else self.gateway.resolve_actor(s, body.get('actor_id'), controlled=True)['actor_id'])
        if row['frame']['window']['responder_id'] != actor:
            self.gateway.error('AUTONOMOUS_SEAT', '这个真实回应须由所属人物本人选择。')
        public = self.view(s, actor=actor); window = public['pending_window']
        if window is None or window['responder_id'] != actor:
            self.gateway.error('AUTONOMOUS_SEAT', '这个真实回应须由所属人物本人选择。')
        if choice is None:
            if (not {'request_id', 'scope', 'expected_revision', 'kind', 'window_id', 'decision', 'option_id'} <= set(body)
                    or set(body) - {'request_id', 'scope', 'expected_revision', 'kind', 'window_id', 'decision', 'option_id', 'actor_id'}):
                self.gateway.error('WORLD_RESPONSE', '回应只选择当前窗口的实际选项。', 422)
            selected = {key: deepcopy(body[key]) for key in ('window_id', 'decision', 'option_id')}
        else: selected = {key: deepcopy(choice['choice'][key]) for key in ('window_id', 'decision', 'option_id')}
        if selected['window_id'] != window['window_id'] or selected['decision'] not in ('accept', 'decline'):
            self.gateway.error('WORLD_RESPONSE', '请先接回这个窗口的明确选择。')
        if not (selected['decision'] == 'decline' and selected['option_id'] is None
                or selected['decision'] == 'accept' and type(selected['option_id']) is str
                and selected['option_id'] in {o['option_id'] for o in window['options']}):
            self.gateway.error('WORLD_RESPONSE', '回应选项不属于当前真实窗口。', 422)
        bridge, pack = self.gateway.binding(s)
        frame = bridge.continue_world_action(s.state, pack, scope=row['frame']['scope'], pending=row['frame'],
            response={**selected, 'responder_id': actor}, request_id=body['request_id'],
            authority='engine' if choice is not None else 'player')
        if row['entry_kind'] == 'world':
            return self.gateway.perform(s, row['body'], row['command'], authority=row['authority'],
                continuation=frame, response_body=body, response_choice=choice)
        return self.host.play.resume_world_pending(s, row, frame, body, response_choice=choice)
