"""Read-only GameDir authority and notification owners for inert materials.

No EventLog.open, engine load/normalize, snapshot creation, commit replay or
consumer invocation is used. Pending suffixes are views of original fixed
envelopes, never newly published authoritative files.
"""
from contextlib import contextmanager, ExitStack
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
import hashlib
import json
import os
import re

from atomic_io import path_lock
import dnd_hub
from . import config, events as ev, memory as mem, memory_calls, save_archive
from .gamestore import valid_game_id, valid_branch_id
from .host import Host, Session
from .index_save import _io_path
from .memory_facts import fact_ref
from .memory_history import SELECTED, PROCESS_STARTED, verify_group, selected_sources
from .memory_index import Embeddings, page_entries, constraint_entries
from .memory_knowledge import POLICY
from .memory_repair import repair_plans
from .model_attempts import ModelAttempts
from .save_materials import (FrozenObject, OwnerSpec, CaptureSource, CaptureLease, LIMITS,
    MaterialError, fail, _json)
from .save_materials_memory import memory_capture, report

AUTHORITY_SCHEMA = 'host-authority/1'
NOTIFICATIONS_SCHEMA = 'host-notifications/1'
MEMORY_NOTIFICATIONS_SCHEMA = 'host-notification-memory/1'
SNAPSHOT = re.compile(r'^([A-Za-z0-9][A-Za-z0-9_.-]{0,63})@(0|[1-9][0-9]*)\.json(\.tmp)?$')
NOTIFY_ACTIONS = {'memory': {'method': 'POST', 'path': '/memory/extract'},
    'voice': {'method': 'GET', 'path': '/speech/jobs/<existing_job_id>'},
    'event_stream': {'method': 'GET', 'path': '/events'}}


def _same(first, second):
    return save_archive.canonical(first) == save_archive.canonical(second)


def _state_same(first, second):
    # save_to adds only this display timestamp after Host froze pending.state.
    a, b = deepcopy(first), deepcopy(second)
    for value in (a, b):
        if isinstance(value, dict) and isinstance(value.get('meta'), dict):
            value['meta'].pop('updated', None)
    return _same(a, b)


def _meta_same(first, second):
    a, b = deepcopy(first), deepcopy(second)
    for value in (a, b):
        if isinstance(value, dict):
            value.pop('updated_at', None)
    return _same(a, b)


def _integer(value, minimum=0):
    return type(value) is int and value >= minimum


def _jsonl(data):
    if not isinstance(data, bytes) or data and not data.endswith(b'\n'):
        fail('AUTHORITY_LOG_TRUNCATED', '日志末行不完整；原字节保留，本次没有截断或恢复。')
    return [_json(line) for line in data.splitlines() if line.strip()]


def _branches(meta, game_id):
    table = meta.get('branches')
    if (meta.get('game_id') != game_id or not isinstance(table, dict) or not table
            or meta.get('branch_id') not in table or len({key.casefold() for key in table}) != len(table)
            or not _integer(meta.get('last_seq')) or not _integer(meta.get('revision'))
            or not _integer(meta.get('state_schema'), 1) or not isinstance(meta.get('module_id'), str)):
        fail('AUTHORITY_META', '原游戏元信息或分支表无效。')
    for branch, row in table.items():
        if (not valid_branch_id(branch) or not isinstance(row, dict) or row.get('parent') not in (None, *table)
                or row.get('parent') is not None and not _integer(row.get('fork_seq'))):
            fail('AUTHORITY_BRANCH', '原分支血缘字段无效。')
        seen, node = set(), branch
        while node is not None:
            if node in seen:
                fail('AUTHORITY_BRANCH', '原分支血缘含循环。')
            seen.add(node); node = table[node].get('parent')
    return table


def _events(rows, game_id, branches, *, whole_log=True):
    ids, seqs = {}, {}
    for event in rows:
        if (not isinstance(event, dict) or set(event) != set(ev.ENVELOPE_KEYS)
                or event.get('v') != config.EVENT_ENVELOPE_V or not _integer(event.get('payload_v'), 1)
                or event.get('game_id') != game_id or event.get('branch_id') not in branches
                or not isinstance(event.get('event_id'), str) or not event['event_id'] or event['event_id'] in ids
                or not _integer(event.get('seq'), 1) or not _integer(event.get('engine_revision'))
                or event.get('source') not in ev.SOURCES or not isinstance(event.get('type'), str)
                or not isinstance(event.get('payload'), dict) or not isinstance(event.get('ts'), str)):
            fail('AUTHORITY_EVENT', '原事件信封、身份或schema无效。')
        branch = event['branch_id']
        if event['seq'] in seqs.setdefault(branch, {}):
            fail('AUTHORITY_EVENT', '同分支原序号重复。')
        prior = next(reversed(seqs[branch].values()), None)
        if whole_log and prior is None and event['seq'] != (branches[branch].get('fork_seq') or 0) + 1:
            fail('AUTHORITY_EVENT', '原分支首序号与创建/分叉边界不同。')
        if prior is not None and event['seq'] != prior['seq'] + 1:
            fail('AUTHORITY_EVENT', '同分支原事件不是连续追加。')
        ids[event['event_id']] = event; seqs[branch][event['seq']] = event
    return ids, seqs


class AuthoritySession:
    """A pure frozen view reuses the real branch and knowledge/repair semantics."""
    lineage = Session.lineage
    view = Session.view
    effective_view = Session.effective_view
    last_seq = Session.last_seq
    log_revision = Session.log_revision

    def __init__(self, graph, branch, *, before=None):
        self.game_id = graph.game_id
        self.meta = {**graph.target_meta, 'branch_id': branch}
        events = graph.events if before is None else [e for e in graph.events if e['seq'] < before]
        self.log = SimpleNamespace(events=events)
        self.state = graph.target_state

    @property
    def branch_id(self):
        return self.meta['branch_id']

    @property
    def revision(self):
        return (self.state.get('meta') or {}).get('host_revision')

    @property
    def scene(self):
        return self.meta.get('scene') or {}


class AuthorityGraph:
    def __init__(self, context):
        self.game_id = context['game_id']
        self.objects = context['objects_by_source']
        self.base = 'games/' + self.game_id + '/'
        self.authority = {path: obj for path, obj in self.objects.items() if obj.owner == 'authority'}
        self.unresolved = []
        self.dependencies = []
        self.pending, self.pending_prepared = None, False
        self.meta = self._required('game.json')
        self.state = self._required('engine_state.json')
        self.disk_events = _jsonl(self._raw_required('events.jsonl'))
        _branches(self.meta, self.game_id)
        published = self._optional('commit_pending.json')
        prepared = self._optional('commit_pending.json.tmp')
        if published is not None:
            self._pending_shape(published)
        if prepared is not None:
            self._pending_shape(prepared)
        if published is not None and prepared is not None and not _same(published, prepared):
            fail('AUTHORITY_PENDING_CONFLICT', 'published与prepared提交意图不同，原件保留。')
        self.pending = published if published is not None else prepared
        self.pending_prepared = published is None and prepared is not None
        self.target_meta = self.pending['meta'] if self.pending else self.meta
        self.restore_transition = bool(self.pending and self.target_meta.get('branch_id') != self.meta.get('branch_id'))
        _branches(self.target_meta, self.game_id)
        self.branches = self.target_meta['branches']
        if sorted(self.branches) != sorted(context['branches']) or not set(self.meta['branches']) <= set(self.branches):
            fail('AUTHORITY_SCOPE', '材料分支全集与原meta/固定pending不同。')
        for branch, row in self.meta['branches'].items():
            if not _same(row, self.branches[branch]):
                fail('AUTHORITY_BRANCH', 'pending不能悄改既有分支血缘。')
        self.ids, self.seqs = _events(self.disk_events, self.game_id, self.branches)
        self.events = list(self.disk_events)
        self.target_state = self.state
        self.log_prefix = 0
        if self.pending:
            self._pending_relations()
        else:
            if ((self.state.get('meta') or {}).get('host_revision') != self.meta['revision']
                    or AuthoritySession(self, self.meta['branch_id']).last_seq() != self.meta['last_seq']):
                fail('AUTHORITY_BOUNDARY', '原state/meta/日志边界不同，未执行源恢复。')
        self.ids, self.seqs = _events(self.events, self.game_id, self.branches)
        if any(event['payload_v'] != 1 for event in self.events):
            self.unresolved.append('event_payload_schema_unsupported')
        self._state(self.state, 'current')
        self._state(self.target_state, 'pending_target' if self.pending else 'current')
        if self.target_state.get('campaign', {}).get('module_id') not in (None, self.target_meta['module_id']):
            fail('AUTHORITY_MODULE', 'state中的原模组身份与meta不同。')
        self.snapshots = {}
        self._snapshots()
        self._restore_transition()
        self._references()
        self._temporaries()
        self.materialized = (not self.pending or self.log_prefix == len(self.pending['events'])
            and _meta_same(self.meta, self.target_meta)
            and (not self.pending['state_changed'] or _state_same(self.state, self.target_state)))
        if self.pending and self.pending['snapshot_label']:
            snapshot = self.snapshots.get(self.pending['branch_id'] + '@' + str(self.target_meta['last_seq']))
            self.materialized = bool(self.materialized and snapshot is not None
                and snapshot['label'] == self.pending['snapshot_label'] and _state_same(snapshot['state'], self.target_state))
        self.material_checks = self._materials()

    def _raw_required(self, relative):
        obj = self.authority.get(self.base + relative)
        if obj is None:
            fail('AUTHORITY_REQUIRED_BYTES_MISSING', '缺少明确权威原件。', source=relative)
        return obj.data

    def _required(self, relative):
        value = _json(self._raw_required(relative))
        if not isinstance(value, dict):
            fail('AUTHORITY_SCHEMA', '权威原件需要JSON对象。')
        return value

    def _optional(self, relative):
        return self._required(relative) if self.base + relative in self.authority else None

    def _pending_shape(self, pending):
        required = {'v', 'game_id', 'branch_id', 'request_id', 'before_revision', 'revision', 'state_changed', 'events', 'meta', 'snapshot_label', 'sha256'}
        if (not isinstance(pending, dict) or set(pending) != required | ({'state'} if pending.get('state_changed') is True else set())
                or pending.get('v') != 1 or pending.get('game_id') != self.game_id or not valid_branch_id(pending.get('branch_id'))
                or not isinstance(pending.get('events'), list) or type(pending.get('state_changed')) is not bool
                or not _integer(pending.get('before_revision')) or pending.get('revision') != pending['before_revision'] + int(pending['state_changed'])
                or pending.get('sha256') != Host._pending_digest(pending)
                or not isinstance(pending.get('meta'), dict) or pending['meta'].get('branch_id') != pending['branch_id']):
            fail('AUTHORITY_PENDING', '原提交意图的完整schema或SHA不同。')
        _branches(pending['meta'], self.game_id)
        _events(pending['events'], self.game_id, pending['meta']['branches'], whole_log=False)
        if (pending['meta']['revision'] != pending['revision']
                or any(e['branch_id'] != pending['branch_id'] or e['engine_revision'] != pending['revision']
                    or e.get('request_id') != pending.get('request_id') for e in pending['events'])
                or pending['snapshot_label'] is not None and not isinstance(pending['snapshot_label'], str)):
            fail('AUTHORITY_PENDING', '原提交信封、request/revision与target meta不同。')

    def _pending_relations(self):
        pending = self.pending
        envs = pending['events']; branch = pending['branch_id']
        by_seq = self.seqs.get(branch, {})
        missing = False
        for event in envs:
            actual = by_seq.get(event['seq'])
            if actual is None:
                missing = True
            elif missing or not _same(actual, event):
                fail('AUTHORITY_PENDING_LOG_CONFLICT', '原日志不是固定pending的完整前缀。')
            else:
                self.log_prefix += 1
        if envs and any(seq > envs[-1]['seq'] for seq in by_seq):
            fail('AUTHORITY_PENDING_LOG_CONFLICT', '固定pending之后存在额外原事件。')
        before = AuthoritySession(self, branch).last_seq()
        if self.log_prefix < len(envs) and envs[self.log_prefix]['seq'] != before + 1:
            fail('AUTHORITY_PENDING_LOG_CONFLICT', '固定后缀不接原日志边界。')
        self.events.extend(envs[self.log_prefix:])  # Read-only validation view; never a published log.
        if AuthoritySession(self, branch).last_seq() != pending['meta']['last_seq']:
            fail('AUTHORITY_PENDING', '固定target meta末序号与完整原意图不同。')
        current_rev = (self.state.get('meta') or {}).get('host_revision')
        if pending['state_changed']:
            fixed_state = pending['state']
            fixed_meta = fixed_state.get('meta') or {}
            fixed_last = fixed_meta.get('last_commit') or {}
            if (fixed_meta.get('host_revision') != pending['revision'] or fixed_last.get('request_id') != pending['request_id']
                    or fixed_last.get('revision') != pending['revision'] or not _same(fixed_last.get('events'), envs)):
                fail('AUTHORITY_PENDING_STATE', '固定state没有精确last_commit证明。')
            if current_rev == pending['revision']:
                last = (self.state.get('meta') or {}).get('last_commit') or {}
                if last != fixed_last or not _state_same(self.state, fixed_state):
                    fail('AUTHORITY_PENDING_STATE', '已发布state与固定target不同。')
            elif current_rev != pending['before_revision'] or self.log_prefix:
                fail('AUTHORITY_PENDING_STATE', '原state不是before，或事件已写而state尚未发布。')
            self.target_state = fixed_state
        elif current_rev != pending['revision']:
            fail('AUTHORITY_PENDING_STATE', '非机械提交的state revision已变化。')
        if self.meta['revision'] not in (pending['before_revision'], pending['revision']) and not self.restore_transition:
            fail('AUTHORITY_PENDING_STATE', '原meta不是固定提交的before/target代次。')

    def _restore_transition(self):
        if not self.restore_transition:
            return
        pending = self.pending; branch = pending['branch_id']; row = self.branches[branch]
        event = next(iter(pending['events']), {})
        payload = event.get('payload') or {}
        snap = self.snapshots.get(row.get('snapshot_id'))
        if (pending['state_changed'] or branch in self.meta['branches'] or event.get('type') != 'branch.forked'
                or payload.get('from_branch') != self.meta['branch_id'] or payload.get('new_branch') != branch
                or payload.get('snapshot_id') != row.get('snapshot_id') or payload.get('at_seq') != row.get('fork_seq')
                or payload.get('restored_revision') != pending['revision'] or snap is None
                or snap['engine_revision'] != pending['revision']):
            fail('AUTHORITY_RESTORE_PROOF', '降revision的branch过渡缺原branch.forked/快照证明。')
        original = deepcopy(snap['state'])
        original.setdefault('meta', {})['host_revision'] = snap['engine_revision']
        original['meta']['last_commit'] = None  # This is the explicit existing game_restore rule.
        if original['meta'].get('schema') != (self.state.get('meta') or {}).get('schema'):
            self.unresolved.append('restore_state_schema_requires_original_runtime')
        elif not _state_same(self.state, original):
            fail('AUTHORITY_RESTORE_PROOF', '已写state不是原快照的明确恢复结果。')

    def _state(self, state, kind):
        meta = state.get('meta') if isinstance(state, dict) else None
        if not isinstance(meta, dict) or not _integer(meta.get('schema'), 1) or not _integer(meta.get('host_revision')):
            fail('AUTHORITY_STATE', '原state缺明确schema或host_revision。')
        if meta['schema'] != self.target_meta['state_schema'] and kind in ('current', 'pending_target'):
            fail('AUTHORITY_STATE', '原state schema与游戏声明不同。')
        if meta['schema'] != dnd_hub.STATE_SCHEMA:
            self.unresolved.append('engine_state_schema_unsupported')
        if meta['schema'] != self.target_meta['state_schema']:
            self.unresolved.append('historical_state_schema_differs')
        last = meta.get('last_commit')
        if last is not None and (not isinstance(last, dict) or last.get('revision') != meta['host_revision']
                or not isinstance(last.get('events'), list)
                or any(event.get('event_id') not in self.ids or not _same(event, self.ids[event['event_id']]) for event in last['events'])):
            fail('AUTHORITY_STATE_COMMIT', 'state的last_commit不能回指原完整事件。')
        save_archive._credential_guard('games/' + self.game_id + '/engine_state.json', state)
        runtime = state.get('combat_runtime')
        if runtime is not None:
            self.unresolved.append('runtime_owner_required')
            if isinstance(runtime, dict):
                pin = runtime.get('content_pin')
                dependency = {'kind':'runtime','format_version':runtime.get('format_version'),
                    'runtime_version':runtime.get('runtime_version'),
                    'content_pin_sha256':memory_calls.digest(pin) if pin is not None else None,
                    'capability':'unresolved_original_owner'}
                if dependency not in self.dependencies:
                    self.dependencies.append(dependency)
        if self.target_meta.get('module_id'):
            self.unresolved.append('module_resource_owner_required')
            dependency = {'kind':'module','module_id':self.target_meta['module_id'],'capability':'unresolved_original_resource'}
            if dependency not in self.dependencies:
                self.dependencies.append(dependency)

    def _snapshots(self):
        for path, obj in self.authority.items():
            if not path.startswith(self.base + 'snapshots/'):
                continue
            name = path[len(self.base + 'snapshots/'):]
            match = SNAPSHOT.fullmatch(name)
            if match is None or match[1] not in self.branches:
                fail('AUTHORITY_SNAPSHOT', '快照名不属于原注册分支。')
            snap = _json(obj.data); branch, seq = match[1], int(match[2])
            if (not isinstance(snap, dict) or set(snap) != {'snapshot_id','branch_id','seq','engine_revision','label','ts','state'}
                    or snap['snapshot_id'] != branch + '@' + str(seq) or snap['branch_id'] != branch or snap['seq'] != seq
                    or not _integer(snap['engine_revision']) or not isinstance(snap['label'], str) or not isinstance(snap['ts'], str)
                    or (snap.get('state', {}).get('meta') or {}).get('host_revision') != snap['engine_revision']):
                fail('AUTHORITY_SNAPSHOT', '快照内容与文件ID/revision不同。')
            self._state(snap['state'], 'snapshot')
            session = AuthoritySession(self, branch, before=seq + 1)
            last = (snap['state'].get('meta') or {}).get('last_commit') or {}
            permitted = {event['event_id'] for event in session.view()}
            if any(event.get('event_id') not in permitted for event in last.get('events') or []):
                fail('AUTHORITY_SNAPSHOT', '快照last_commit引用了当时谱系之外的事件。')
            empty_commit = (snap['state'].get('meta') or {}).get('last_commit') or {}
            no_event_commit = empty_commit.get('events') == [] and empty_commit.get('revision') == snap['engine_revision']
            if session.last_seq() != seq or session.log_revision() != snap['engine_revision'] and not no_event_commit:
                fail('AUTHORITY_SNAPSHOT', '快照边界不在原分支谱系内。')
            if not match[3]:
                self.snapshots[snap['snapshot_id']] = snap
            else:
                current = self._optional('snapshots/' + name[:-4])
                target = self.pending and branch == self.pending['branch_id'] and seq == self.pending['meta']['last_seq']
                if current is not None and _same(current, snap):
                    continue
                if not (target and snap['label'] == self.pending['snapshot_label'] and _state_same(snap['state'], self.target_state)):
                    self.unresolved.append('unbound_snapshot_prepared_inspect_only')
        for branch, row in self.branches.items():
            reference = row.get('snapshot_id')
            if reference is not None:
                snap = self.snapshots.get(reference)
                if (snap is None or snap['branch_id'] != row.get('parent') or snap['seq'] != row.get('fork_seq')):
                    fail('AUTHORITY_SNAPSHOT_REFERENCE', '分支引用的原快照缺失或不符。')

    def _references(self):
        for event in self.events:
            payload = event['payload']
            visible = {e['event_id'] for e in AuthoritySession(self, event['branch_id'], before=event['seq'] + 1).view()}
            refs = list(payload.get('source_event_ids') or []) if event['payload_v'] == 1 else []
            if event['payload_v'] == 1 and event['type'] == 'record.voided':
                refs += list(payload.get('target_ids') or []) + list(payload.get('cascade') or [])
            if event.get('causation_id'):
                refs.append(event['causation_id'])
            source = payload.get('source') if event['payload_v'] == 1 else None
            if isinstance(source, dict) and source.get('type') == 'symbol.imported' and source.get('event_id') is not None:
                refs.append(source['event_id'])
            if any(not isinstance(ref, str) or ref not in visible for ref in refs):
                fail('AUTHORITY_SOURCE_REFERENCE', '事件来源不在当时的原分支谱系内。')
            if event['payload_v'] != 1:
                continue
            if event['type'] == SELECTED:
                groups = payload.get('groups') or []
                for group in groups:
                    verify_group(group)
                selected_sources(groups, strict=False)  # Old conflicts stay explicit; never first-wins.
                ids = sorted(group['group_id'] for group in groups)
                receipt = payload.get('receipt') or {}
                if (payload.get('binding') != memory_calls.digest(ids) or receipt.get('selection_event_id') != event['event_id']
                        or sorted(receipt.get('group_ids') or []) != ids
                        or (receipt.get('scope') or {}).get('game_id') != self.game_id
                        or (receipt.get('scope') or {}).get('branch_id') != event['branch_id']):
                    fail('AUTHORITY_HISTORY_REFERENCE', '历史选择原像、事件及回执身份不同。')
            if event['type'] == PROCESS_STARTED:
                gid = payload.get('group_id')
                source_obj = self.objects.get('history/groups/' + str(gid) + '.json')
                if source_obj is None or verify_group(_json(source_obj.data))['group_id'] != gid:
                    fail('AUTHORITY_HISTORY_REFERENCE', '原历史处理引用组缺失。')

    def _temporaries(self):
        for name, target in (('game.json.tmp', self.target_meta), ('engine_state.json.tmp', self.target_state)):
            value = self._optional(name)
            if value is None:
                continue
            current = self.meta if name.startswith('game') else self.state
            equivalent = _meta_same if name.startswith('game') else _state_same
            if not (equivalent(value, current) or self.pending and equivalent(value, target)):
                self.unresolved.append('unbound_' + name.replace('.', '_') + '_inspect_only')
        backup = self._optional('engine_state.json.bak')
        if backup is not None:
            self._state(backup, 'backup')

    def _materials(self):
        if 'event_payload_schema_unsupported' in self.unresolved:
            self.unresolved.append('producer_check_requires_original_event_schema')
            return []
        return _inspect_memory(self)


def _graph(context):
    # The context belongs to one manifest validation and is never a global cache.
    graph = context.get('_host_authority_graph')
    if graph is None:
        graph = AuthorityGraph(context)
        context['_host_authority_graph'] = graph
    return graph


def _expected_entries(session):
    entries = [entry for page in mem.pages(session) for entry in page_entries(page)]
    expired = []
    for row in Host._constraint_index(None, session).values():
        if row['expired'] is not None:
            expired.append({'record': row['expired']['payload'].get('record'), 'expired_event_id': row['expired']['event_id'],
                'activated_event_id': row['activated']['event_id']})
    return entries + constraint_entries(expired, {e['event_id']: e for e in session.view()})


def _inspect_memory(graph):
    checks = []
    for obj in graph.objects.values():
        if obj.owner != 'models' or obj.source_path.endswith('.tmp'):
            continue
        row = _json(obj.data)
        for item in row['attempts']:
            material = (item.get('result') or {}).get('producer_material')
            if not isinstance(material, dict):
                continue
            branch = row['binding']['scope']['branch_id']
            claim = ModelAttempts._claim(row['binding'], item)
            present = [graph.ids.get(audit['event_id']) for audit in item.get('audits') or []]
            present = [event for event in present if event is not None]
            cutoff = min((event['seq'] for event in present), default=None)
            original = AuthoritySession(graph, branch, before=cutoff)
            actual_view = {e['event_id']: e for e in original.view()}
            sources = material.get('sources') or []
            for source in sources:
                event = actual_view.get(source.get('event_id'))
                if event is None or source.get('sha256') is not None and memory_calls.digest(event) != source['sha256']:
                    fail('AUTHORITY_PRODUCER_SOURCE', '固定producer原来源与权威事件/分支/SHA不同。')
            status = 'current_source_verified'
            now = AuthoritySession(graph, branch)
            if material.get('schema') == 'memory-page-material/1':
                draft = material['page_draft']; payload = draft['payload']
                existing = graph.ids.get(draft['event_id'])
                if existing is not None:
                    if existing['type'] != draft['type'] or existing['branch_id'] != branch or not _same(existing['payload'], payload):
                        fail('AUTHORITY_PAGE_ID_CONFLICT', '固定PAGE编号已有不同权威内容。')
                    status = 'already_written' if draft['event_id'] in {e['event_id'] for e in now.effective_view()} else 'already_written_inactive'
                elif (material.get('business_signature') != mem.MemoryService._material_business_signature(now)
                        or any(source['event_id'] not in {e['event_id'] for e in now.effective_view()} for source in sources)):
                    status = 'page_source_or_business_changed'
                else:
                    repair = material.get('repair_binding') or {}
                    if repair.get('repair_key'):
                        plans = repair_plans(mem.pages(now), now.view(), mem.voided_ids(now.view()))
                        if not any(plan['repair_key'] == repair['repair_key'] and sorted(plan['page_ids']) == sorted(repair.get('page_ids') or []) for plan in plans):
                            status = 'page_repair_changed'
                    if set(payload.get('source_event_ids') or []) & mem.covered_source_ids(now):
                        status = 'page_sources_superseded'
            elif material.get('schema') == 'memory-index-material/1':
                expected = {entry['id']: entry for entry in _expected_entries(original)}
                if any(ref['id'] not in expected or Embeddings._entry_refs([expected[ref['id']]])[0] != ref for ref in material.get('entries') or []):
                    if cutoff is not None:
                        fail('AUTHORITY_INDEX_REFERENCE', '索引producer引用与原时点权威条目不同。')
                    status = 'index_current_source_changed'
                if status == 'current_source_verified':
                    ordered = [expected[ref['id']] for ref in material.get('entries') or []]
                    if Embeddings._source_refs(original, ordered) != material.get('sources'):
                        fail('AUTHORITY_INDEX_REFERENCE', '索引producer来源摘要与原有效事件不同。')
            checks.append({'operation_id': claim['operation_id'], 'attempt_id': claim['attempt_id'],
                'branch_id': branch, 'status': status, 'can_publish': False})
    return checks


def _authority_validate(obj, context):
    graph = _graph(context)
    if obj.source_path not in graph.authority or obj.role != 'authority' or obj.schema != AUTHORITY_SCHEMA:
        fail('AUTHORITY_OBJECT', '权威原件的owner/role/schema不符。')
    relative = obj.source_path[len(graph.base):]
    expected = _kind(relative)
    if expected is None or obj.identity != {'kind': expected}:
        fail('AUTHORITY_OBJECT', '权威原件身份与固定路径不符。')
    unresolved = sorted(set(graph.unresolved))
    if any(row['status'] not in ('current_source_verified', 'already_written', 'already_written_inactive') for row in graph.material_checks):
        unresolved.append('producer_current_context_unresolved')
    local = graph.pending is not None or relative.endswith('.tmp')
    if graph.pending_prepared:
        unresolved.append('commit_intent_prepared_not_published')
    unsupported = any(reason in unresolved for reason in ('event_payload_schema_unsupported', 'engine_state_schema_unsupported'))
    return report('unsupported_schema' if unsupported else 'local_pending' if local else 'settled', ('inspect_original',), unresolved)


def _notification_rows(rows, graph):
    if not isinstance(rows, dict):
        fail('NOTIFICATION_SCHEMA', '通知rows需要明确字典。')
    for key, row in rows.items():
        if (not isinstance(row, dict) or row.get('consumer') not in NOTIFY_ACTIONS
                or row.get('status') != 'pending_review' or row.get('consumer_started') is not True
                or row.get('work_outcome') != 'unknown' or row.get('retry_automatically') is not False
                or row.get('next_action') != NOTIFY_ACTIONS[row['consumer']]
                or not isinstance(row.get('event_ids'), list) or not row['event_ids']
                or key != row['consumer'] + ':' + row['event_ids'][-1]
                or any(eid not in {e['event_id'] for e in graph.disk_events} for eid in row['event_ids'])
                or any(graph.ids[eid].get('request_id') != row.get('request_id') for eid in row['event_ids'])
                or graph.pending and row.get('request_id') == graph.pending['request_id'] and not graph.materialized):
            fail('NOTIFICATION_SOURCE', '通知consumer或已提交event/request依据不同。')
        branches = {graph.ids[eid]['branch_id'] for eid in row['event_ids']}
        if len(branches) != 1:
            fail('NOTIFICATION_SOURCE', '一次通知不能混入其它分支。')


def _notifications_validate(obj, context):
    graph = _graph(context)
    value = _json(obj.data)
    if obj.source_path in (graph.base + 'derived/notification_pending.json', graph.base + 'derived/notification_pending.json.tmp'):
        if obj.schema != NOTIFICATIONS_SCHEMA or set(value) != {'v', 'rows'} or value['v'] != 1:
            fail('NOTIFICATION_SCHEMA', '磁盘通知原件schema不同。')
        _notification_rows(value['rows'], graph)
        if obj.identity != {'kind':'disk','prepared':obj.source_path.endswith('.tmp')}:
            fail('NOTIFICATION_SCHEMA', '通知磁盘原件身份不同。')
        return report('local_pending' if value['rows'] or obj.source_path.endswith('.tmp') else 'settled',
            ('inspect_original',), ('consumer_outcome_unknown_no_automatic_retry',) if value['rows'] else ())
    expected = graph.base + 'derived/notification_pending.memory.json'
    if (obj.source_path != expected or obj.schema != MEMORY_NOTIFICATIONS_SCHEMA
            or set(value) != {'schema','source_session_id','branch_id','persistence','rows'}
            or value['schema'] != MEMORY_NOTIFICATIONS_SCHEMA or value['branch_id'] not in graph.branches
            or not isinstance(value['source_session_id'], str) or not value['source_session_id']
            or value['persistence'] not in ('durable', 'unknown')
            or obj.identity != {'kind': 'session_overlay', 'source_session_id': value['source_session_id'], 'persistence': 'memory_only'}):
        fail('NOTIFICATION_SCHEMA', 'RAM通知原件身份不同。')
    _notification_rows(value['rows'], graph)
    return report('local_pending' if value['rows'] or value['persistence'] != 'durable' else 'settled',
        ('inspect_original',), ('memory_only_notification_overlay',) if value['rows'] else
        ('notification_status_nondurable',) if value['persistence'] != 'durable' else ())


def register_authority_owners(registry):
    registry.register(OwnerSpec('authority', 'host-authority-materials/1', frozenset((AUTHORITY_SCHEMA,)), frozenset(('authority',)), _authority_validate))
    registry.register(OwnerSpec('notifications', 'host-notifications-materials/1', frozenset((NOTIFICATIONS_SCHEMA, MEMORY_NOTIFICATIONS_SCHEMA)),
        frozenset(('notification',)), _notifications_validate))
    return registry


def _kind(relative):
    exact = {'game.json':'meta', 'game.json.tmp':'meta_prepared', 'engine_state.json':'state',
        'engine_state.json.tmp':'state_prepared', 'engine_state.json.bak':'state_backup', 'events.jsonl':'events',
        'commit_pending.json':'commit_pending', 'commit_pending.json.tmp':'commit_pending_prepared'}
    if relative in exact:
        return exact[relative]
    if relative.startswith('snapshots/') and SNAPSHOT.fullmatch(relative[len('snapshots/'):]):
        return 'snapshot_prepared' if relative.endswith('.tmp') else 'snapshot'
    return None


def _inventory(host):
    s = host.session; base = 'games/' + s.game_id + '/'
    required = ('game.json','engine_state.json','events.jsonl')
    optional = ('game.json.tmp','engine_state.json.tmp','engine_state.json.bak','commit_pending.json','commit_pending.json.tmp')
    rows = [(base + name, 'authority', 'authority', AUTHORITY_SCHEMA) for name in required]
    for name in optional:
        if os.path.lexists(_io_path(Path(s.gdir.dir) / name)):
            rows.append((base + name, 'authority', 'authority', AUTHORITY_SCHEMA))
    with save_archive._pin_directories(_io_path(s.gdir.snapshots_dir)):
        for name in sorted(os.listdir(_io_path(s.gdir.snapshots_dir))):
            if not SNAPSHOT.fullmatch(name):
                fail('AUTHORITY_SNAPSHOT_FILE_UNSUPPORTED', '快照owner目录含未注册文件。')
            rows.append((base + 'snapshots/' + name, 'authority', 'authority', AUTHORITY_SCHEMA))
    for suffix in ('', '.tmp'):
        if os.path.lexists(_io_path(s.gdir.notifications_path + suffix)):
            rows.append((base + 'derived/notification_pending.json' + suffix, 'notifications', 'notification', NOTIFICATIONS_SCHEMA))
    return tuple(rows)


def _read_context(host):
    """Host lock and owner lease held; strict bytes only, no source healing."""
    s = host.session
    def read(path):
        relative = Path(path).relative_to(Path(host.data_dir)).as_posix()
        frozen = save_archive.freeze_files(_io_path(host.data_dir), [{'path':relative,'role':'authority'}],
            limits=save_archive.Limits(archive_bytes=LIMITS.archive_bytes,total_bytes=LIMITS.total_bytes,
                file_bytes=64*1024*1024,manifest_bytes=LIMITS.manifest_bytes,files=LIMITS.files,compression_ratio=LIMITS.compression_ratio))
        return frozen[0].data
    meta = _json(read(s.gdir.game_json))
    pending = None
    for name in (s.gdir.pending_path, s.gdir.pending_path + '.tmp'):
        if os.path.lexists(_io_path(name)):
            pending = _json(read(name)); break
    target = pending.get('meta') if isinstance(pending, dict) else meta
    if not isinstance(target, dict) or not isinstance(target.get('branches'), dict):
        fail('AUTHORITY_META', '缺固定target分支表。')
    disk = _jsonl(read(s.gdir.events_path))
    groups = {e.get('payload', {}).get('group_id') for e in disk + ((pending or {}).get('events') or []) if e.get('type') == PROCESS_STARTED}
    return {'game_id': s.game_id, 'branches': sorted(target['branches'])}, tuple(sorted(g for g in groups if isinstance(g, str)))


def authority_capture(host, *, selected_groups=(), selected_requests=()):
    """Combine the frozen Memory lease with only new authority/notification sources.

    Returns sources, lease, context_reader. Call context_reader inside the lease;
    it never calls game_open/load/recovery and never creates a snapshot.
    """
    if (host.memory is None or not hasattr(host.memory, 'embeddings') or not hasattr(host.memory, '_lock')):
        fail('AUTHORITY_MEMORY_LEASE_UNAVAILABLE', '当前宿主缺已注册的Memory冻结租约。')
    memory_sources, memory_lease = memory_capture(host, selected_groups=selected_groups, selected_requests=selected_requests)
    def produce(owner):
        s = host.session; specs = [row for row in _inventory(host) if row[1] == owner]
        frozen = save_archive.freeze_files(_io_path(host.data_dir), [{'path': row[0], 'role': row[2]} for row in specs], limits=LIMITS)
        objects = []
        for file, spec in zip(frozen, specs):
            relative = file.path[len('games/' + s.game_id + '/'):]
            identity = {'kind': _kind(relative)} if owner == 'authority' else {'kind': 'disk', 'prepared': relative.endswith('.tmp')}
            objects.append(FrozenObject(owner, file.role, file.path, spec[3], {'game_id': s.game_id}, identity, file.data))
        if owner == 'notifications':
            value = {'schema': MEMORY_NOTIFICATIONS_SCHEMA, 'source_session_id': s.session_id, 'branch_id': s.branch_id,
                'persistence': s.notification_persistence, 'rows': deepcopy(s.notification_pending)}
            objects.append(FrozenObject(owner, 'notification', 'games/' + s.game_id + '/derived/notification_pending.memory.json', MEMORY_NOTIFICATIONS_SCHEMA,
                {'game_id': s.game_id}, {'kind':'session_overlay','source_session_id':s.session_id,'persistence':'memory_only'}, save_archive.canonical(value)))
        return tuple(objects)

    def history():
        _, refs = _read_context(host)
        extra = tuple(sorted(set(selected_groups) | set(refs)))
        sources, _unused = memory_capture(host, selected_groups=extra, selected_requests=selected_requests)
        return sources['memory_history'].produce()

    sources = {**memory_sources, 'memory_history': CaptureSource(history),
        **{owner: CaptureSource(lambda owner=owner: produce(owner)) for owner in ('authority', 'notifications')}}
    @contextmanager
    def hold():
        with memory_lease.freeze(), ExitStack() as stack:
            for path, *_ in sorted(_inventory(host)):
                stack.enter_context(path_lock(os.path.join(host.data_dir, *path.split('/'))))
            if host.session.storage_pending is not None and not any(os.path.isfile(_io_path(p)) for p in
                    (host.session.gdir.pending_path, host.session.gdir.pending_path + '.tmp')):
                fail('AUTHORITY_VOLATILE_PENDING_UNAVAILABLE', '原提交待存但没有完整固定意图；保当前进程与原件。')
            yield

    def generation():
        s = host.session; rows = []
        for relative, *_ in _inventory(host):
            path = Path(_io_path(host.data_dir)).joinpath(*relative.split('/'))
            save_archive._ancestors(path.parent); info = save_archive._regular(path)
            rows.append((relative, info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns))
        return {'session_id': s.session_id, 'branch_id': s.branch_id, 'files': rows,
            'notification_rows': memory_calls.digest(s.notification_pending), 'notification_persistence': s.notification_persistence}
    return sources, CaptureLease(hold, generation), lambda: _read_context(host)[0]


def inspect_authority(captured):
    """Pure DTO for A's later local-only facade; never publishes a producer."""
    manifest = _json(captured.manifest_bytes)
    context = {key: manifest[key] for key in ('game_id','branches','installation_id','captured_at')}
    context['objects_by_source'] = {obj.source_path: obj for obj in captured.objects}
    graph = _graph(context)
    return {'game_id': graph.game_id, 'branches': sorted(graph.branches),
        'state': 'local_pending' if graph.pending else 'committed', 'pending_log_prefix': graph.log_prefix,
        'pending_prepared': graph.pending_prepared, 'events': len(graph.disk_events), 'snapshots': len(graph.snapshots),
        'producer_checks': graph.material_checks, 'unresolved': sorted(set(graph.unresolved)),
        'dependencies': deepcopy(graph.dependencies),
        'models_required': False, 'can_publish': False, 'activation_supported': False}


def capture_host_materials(registry, host, *, installation_id, captured_at, selected_groups=(), selected_requests=()):
    """Minimal A facade seam. Current Host lock protects context through capture."""
    with host.lock:
        if host.session is None:
            fail('AUTHORITY_NO_SESSION', '先明确打开原手札，再捕获当前受控来源。')
        sources, lease, context_reader = authority_capture(host, selected_groups=selected_groups, selected_requests=selected_requests)
        context = context_reader()
        return registry.capture(**context, installation_id=installation_id, captured_at=captured_at, sources=sources, lease=lease)
