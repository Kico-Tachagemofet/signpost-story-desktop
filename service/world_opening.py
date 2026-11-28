"""Original hostile world intent followed by actual begin and normal C cast."""
from copy import deepcopy

from . import events as ev
from .world_choice_protocol import digest

KEY = 'world_openings'


class WorldOpenings:
    def __init__(self, gateway): self.gateway, self.host = gateway, gateway.host

    @staticmethod
    def _record(s, row):
        records = [s.state.get('combat_runtime'), *(s.state.get('combat_runtime_archive') or {}).values()]
        return next((r for r in records if type(r) is dict and r.get('begin_request_id') == row['begin_request_id']), None)

    def _row(self, s, rid):
        row = (s.state.get(KEY) or {}).get(rid)
        if row is None: return None
        source = next((e for e in s.effective_view() if e['event_id'] == row['source_event_id']
            and e['type'] == 'world.opening_intent' and e.get('request_id') == rid), None)
        if source is None or source['payload'].get('intent') != row['intent']:
            self.gateway.error('WORLD_OPENING_SOURCE', '原敌对起手意图缺少实际保存的来源。')
        return row

    def status(self, s, rid):
        row = self._row(s, rid)
        if row is None:
            for owner, value in (s.state.get(KEY) or {}).items():
                if rid not in value['continues']: continue
                event = next((e for e in s.effective_view() if e.get('source') == 'engine'
                    and e['type'] == 'world.opening_progress' and e.get('request_id') == rid
                    and e['payload'].get('owner_request_id') == owner), None)
                if event is not None: return {**self.status(s, owner), 'request_id': rid, 'owner_request_id': owner}
            return None
        record = self._record(s, row); raw = (record or {}).get('state') or {}
        cast = (raw.get('command_records') or {}).get(row['cast_request_id'])
        phase = 'executed' if cast is not None else 'waiting_turn'
        if record is not None and cast is None:
            combat = raw['combat']; current = s.state.get('combat_runtime') or {}
            if (record['combat_id'] != current.get('combat_id') or combat['phase'] == 'ended'
                    or combat.get('round', 1) > 1 or row.get('needs_reselect')):
                phase = 'needs_reselect'
        elif row.get('needs_reselect'): phase = 'needs_reselect'
        opening = {'request_id': rid, 'combat_id': (record or {}).get('combat_id'), 'status': phase,
            'command': deepcopy(row['intent']['command']), 'can_continue': phase == 'waiting_turn'}
        return {'ok': True, 'scope': self.gateway.scope(s), 'revision': s.revision, 'request_id': rid,
            'status': 'committed' if phase in ('executed', 'needs_reselect') else 'pending',
            'committed': record is not None, 'mechanical_committed': cast is not None,
            'opening': opening, 'result': {'kind': 'world_encounter_opening', 'opening': deepcopy(opening)}}

    def list(self, s):
        return [self.status(s, rid)['opening'] for rid in (s.state.get(KEY) or {})
            if self._row(s, rid)['intent']['scope']['game_id'] == s.game_id
            and self._row(s, rid)['intent']['scope']['branch_id'] == s.branch_id]

    def replay(self, s, body):
        row = self._row(s, body['request_id'])
        if row['intent']['input_sha256'] != self.gateway.signature(body):
            self.gateway.error('REQUEST_REUSE', '原起手请求已绑定它最初的法术和对象。')
        return self.status(s, body['request_id']) | {'replayed': True}

    def replay_continue(self, s, body):
        for row in (s.state.get(KEY) or {}).values():
            previous = row['continues'].get(body['request_id'])
            if previous is None: continue
            if previous != self.gateway.signature(body): self.gateway.error('REQUEST_REUSE', '原继续请求不能改成另一项内容。')
            return self.status(s, body['request_id']) | {'replayed': True}
        return None

    def start(self, s, body, command, preview, *, choice=None):
        self.gateway.pending.require_idle(s)
        if command['action'] not in ('cast', 'use_item') or not preview.get('opening_pending_id'):
            self.gateway.error('WORLD_ENCOUNTER_SOURCE', '敌对起手需要当前真实待处理遭遇来源。')
        from . import runtime_encounters
        rows, _ = runtime_encounters._sources(self.host, s)
        source = next((r for r in rows if (r.get('next_begin_source') or {}).get('module_encounter', {}).get('id')
            == preview['opening_pending_id']), None)
        if source is None: self.gateway.error('WORLD_ENCOUNTER_SOURCE', '这项敌对动作当前没有真实可开战的遭遇。')
        rid = body['request_id']; identity = digest([s.game_id, s.branch_id, rid])[:32]
        intent = {'scope': self.gateway.cscope(s), 'command': self.gateway.logical(command),
            'actor_id': command['actor_id'], 'input_sha256': self.gateway.signature(body),
            'pending_id': preview['opening_pending_id'], 'choice_request_id': choice['request_id'] if choice else None}
        event = ev.draft('world.opening_intent', {'intent': deepcopy(intent)}, source='engine')
        event['event_id'] = ev.new_ulid()
        row = {'intent': intent, 'source_event_id': event['event_id'],
            'begin_request_id': 'world-opening-begin.' + identity, 'cast_request_id': 'world-opening-cast.' + identity,
            'source': deepcopy(source), 'needs_reselect': False, 'continues': {}}
        work = deepcopy(s.state); work.setdefault(KEY, {})[rid] = row
        if choice is not None: self.gateway.intents.attach_execution(s, work, choice, rid, event['event_id'])
        s.state = work; self.host._commit(s, [event], request_id=rid, state_changed=True)
        return self._execute(s, rid)

    def _execute(self, s, rid):
        row = self._row(s, rid); record = self._record(s, row)
        if record is None:
            source = row['source']
            self.host.runtime_begin({'request_id': row['begin_request_id'], 'scope': self.gateway.scope(s),
                **{key: deepcopy(source[key]) for key in ('selection', 'encounter_id', 'source_sha256')}},
                _defer_intents=True)
            record = self._record(s, row)
        self._ensure_other_intent(s, row)
        result = self.status(s, rid)
        if result['opening']['status'] != 'waiting_turn': return result
        raw = record['state']; combat = raw['combat']
        actor = row['intent']['actor_id']
        current = combat['selected_actor_id']
        if (combat.get('phase') != 'active_turn' or current != actor
                or combat.get('pending_root_action_id') is not None or raw.get('pending_turn_hooks')):
            return result
        command = {**deepcopy(row['intent']['command']), 'actor_id': actor}
        bridge, pack = self.gateway.binding(s)
        authority = 'player' if self.gateway.resolve_actor(s, actor)['can_control'] else 'engine'
        preview = bridge.preview(raw, pack, command, row['cast_request_id'], authority=authority)
        if not preview.get('legal'):
            work = deepcopy(s.state); work[KEY][rid]['needs_reselect'] = True; s.state = work
            self.host._commit(s, [ev.draft('world.opening_reselect', {'owner_request_id': rid,
                'reasons': deepcopy(preview.get('reasons') or [])})], request_id=rid, state_changed=True)
            self._ensure_other_intent(s, row)
            return self.status(s, rid)
        self.host._runtime_commit({'request_id': row['cast_request_id'], 'scope': self.gateway.scope(s),
            'expected_revision': raw['revision'], 'command': command}, _authority=authority)
        self._ensure_other_intent(s, row)
        return self.status(s, rid)

    def _ensure_other_intent(self, s, row):
        if not self.gateway.resolve_actor(s, row['intent']['actor_id'])['can_control']: return
        try:
            self.host.runtime_intents.on_begin(s, row['begin_request_id'])
        except Exception:
            self.host.log.exception('normal companion intent after hostile opening needs explicit consideration')

    def continue_request(self, s, body):
        if (not {'request_id', 'scope', 'expected_revision', 'kind', 'opening_request_id'} <= set(body)
                or set(body) - {'request_id', 'scope', 'expected_revision', 'kind', 'opening_request_id', 'actor_id'}):
            self.gateway.error('WORLD_OPENING', '继续只绑定这次起手的原请求。', 422)
        if type(body['opening_request_id']) is not str or not 0 < len(body['opening_request_id']) <= 192:
            self.gateway.error('WORLD_OPENING', '继续需要原起手请求身份。', 422)
        row = self._row(s, body['opening_request_id'])
        if row is None: self.gateway.error('WORLD_OPENING', '这不是当前手札已保存的起手请求。')
        if body.get('actor_id') is not None and body['actor_id'] != row['intent']['actor_id']:
            self.gateway.error('WORLD_ACTOR', '原起手继续只属于原实际行动者。')
        old = row['continues'].get(body['request_id'])
        if old is not None:
            if old != self.gateway.signature(body): self.gateway.error('REQUEST_REUSE', '原继续请求已用于另一项内容。')
            return self.status(s, body['opening_request_id']) | {'request_id': body['request_id'], 'replayed': True}
        result = self._execute(s, body['opening_request_id'])
        work = deepcopy(s.state); work[KEY][body['opening_request_id']]['continues'][body['request_id']] = self.gateway.signature(body)
        s.state = work
        self.host._commit(s, [ev.draft('world.opening_progress', {'owner_request_id': body['opening_request_id'],
            'opening': deepcopy(result['opening'])})], request_id=body['request_id'], state_changed=True)
        return self.status(s, body['request_id'])
