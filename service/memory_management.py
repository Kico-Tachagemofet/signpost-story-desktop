"""Closed, scoped author management. Rendering and model knowledge stay separate."""
from contextlib import contextmanager
import copy
import hashlib
import json
import os
import re

from . import memory_ui, memory_verify
from .gamestore import read_json
from .memory_facts import fact_ref
from .memory_history import (SELECTED, PROCESS_STARTED, PROCESS_FINISHED, MAX_BYTES,
    GROUP_RE, canonical, digest, make_group, selected_sources)
from .memory_knowledge import DECLARED, REVISED, LEVELS, knowledge_for

CONTRACT = 'memory-management/1'
READS = frozenset(('view', 'page', 'history.group', 'history.source', 'history.status', 'request.status'))
FIELDS = {
    'view': ((), ()), 'page': (('page_id',), ()),
    'history.preview': (('document',), ()),
    'history.import': (('request_id', 'document', 'expected_digest', 'selected_group_ids'), ('allow_partial',)),
    'history.group': (('group_id',), ()),
    'history.inherit': (('request_id', 'selections'), ()),
    'history.source': (('page_id',), ()),
    'history.process': (('request_id', 'group_id', 'page_keys', 'confirm_model_use'), ()),
    'history.status': ((), ('job_id', 'original_request_id')),
    'history.recover': (('request_id', 'job_id'), ()),
    'fact.revise': (('request_id', 'fact_ref', 'expected_fact_version', 'changes', 'reason', 'source_event_ids'), ()),
    'knowledge.declare': (('request_id', 'fact_ref', 'expected_fact_version', 'expected_knowledge_version',
        'character', 'level', 'source_event_ids', 'basis'), ('attributed_to',)),
    'request.status': (('original_request_id',), ()),
}
HEX = re.compile(r'^[a-f0-9]{64}$')


def _error(code='VALIDATION', detail='管理请求需要重新读取后再提交。', status=422):
    from .host import HostError
    raise HostError(code, status, detail)


def _id(value, limit=256):
    if (not isinstance(value, str) or not value.strip() or len(value) > limit
            or any(ord(c) < 32 or ord(c) == 127 for c in value)):
        _error()
    return value


def _hex(value):
    if not isinstance(value, str) or not HEX.fullmatch(value):
        _error()
    return value


def validate_body(body):
    if not isinstance(body, dict) or body.get('operation') not in FIELDS:
        _error()
    op = body['operation']
    required, optional = FIELDS[op]
    base = {'operation', 'scope'}
    if not (base | set(required)).issubset(body) or set(body) - base - set(required) - set(optional):
        _error()
    scope = body.get('scope')
    if not isinstance(scope, dict) or set(scope) != {'game_id', 'branch_id', 'session_id'}:
        _error()
    for value in scope.values():
        _id(value)
    for key in ('request_id', 'page_id', 'job_id', 'original_request_id', 'fact_ref', 'character'):
        if key in body:
            _id(body[key], 200 if key == 'character' else 256)
    if op == 'history.status' and (('job_id' in body) == ('original_request_id' in body)):
        _error()
    if 'group_id' in body and not GROUP_RE.fullmatch(str(body['group_id'])):
        _error()
    if 'document' in body and (not isinstance(body['document'], str) or len(body['document'].encode('utf-8')) > MAX_BYTES):
        _error('HISTORY_TOO_LARGE', '请选择最多4MiB的JSON历史导出文本。')
    for key in ('expected_digest', 'expected_fact_version', 'expected_knowledge_version'):
        if key in body:
            _hex(body[key])
    if 'source_event_ids' in body:
        ids = body['source_event_ids']
        if not isinstance(ids, list) or len(ids) > 2048:
            _error()
        for value in ids:
            _id(value)
    if op == 'history.import':
        groups = body['selected_group_ids']
        if not isinstance(groups, list) or not groups or len(groups) > 128 or any(not isinstance(g, str) or not GROUP_RE.fullmatch(g) for g in groups):
            _error()
        if 'allow_partial' in body and not isinstance(body['allow_partial'], bool):
            _error()
    if op == 'history.process' and body['confirm_model_use'] is not True:
        _error('HISTORY_MODEL_CONFIRM', '请明确确认处理所选原页会调用记忆模型。')
    if op == 'knowledge.declare' and (body['level'] not in LEVELS or not isinstance(body['basis'], str)
            or len(body['basis']) > 65536 or ('attributed_to' in body and (not isinstance(body['attributed_to'], str)
            or len(body['attributed_to']) > 200))):
        _error()
    if op == 'fact.revise':
        changes = body['changes']
        if (not isinstance(changes, dict) or not changes or set(changes) - {'text', 'kind', 'status', 'conditions'}
                or not isinstance(body['reason'], str) or not body['reason'].strip() or len(body['reason']) > 65536):
            _error()
        for key in ('text', 'conditions'):
            if key in changes and (not isinstance(changes[key], str) or len(changes[key]) > 65536):
                _error()
    return op


def _public_status(value):
    """Provider failures become safe categories; authored source text stays intact."""
    if isinstance(value, list):
        return [_public_status(row) for row in value]
    if not isinstance(value, dict):
        return copy.deepcopy(value)
    result = {}
    for key, item in value.items():
        if key == 'error' and item is not None:
            result[key] = {k: item[k] for k in ('kind', 'code') if isinstance(item, dict) and isinstance(item.get(k), str)}
            result[key]['detail'] = '这次处理尚未完成；原记录保留，请查询原请求。'
        elif key not in ('provider_meta', 'raw_output', 'stack'):
            result[key] = _public_status(item)
    return result


class MemoryManagement:
    def __init__(self, memory):
        self.memory, self.host, self.history = memory, memory.host, memory.history

    @contextmanager
    def local_author_commit(self):
        """Reuse the automatic scheduler gate, under Host.lock, without skipping notifications."""
        with self.host.lock:
            prior = self.memory._recovering_material
            self.memory._recovering_material = True
            try:
                yield
            finally:
                self.memory._recovering_material = prior

    def execute(self, body, *, read_only=None):
        op = validate_body(body)
        if read_only is not None and ((op in READS) != read_only):
            _error('METHOD_NOT_ALLOWED', '请使用该管理动作的固定入口。', 405)
        with self.host.lock:
            s = self.host._require_game()
            memory_ui.validate_scope(s, body['scope'], body.get('request_id'))
            if op not in READS and op != 'history.preview':
                memory_ui.require_writable(s, body.get('request_id'))
            args = {k: copy.deepcopy(v) for k, v in body.items() if k != 'operation'}
            if op == 'view':
                result = self._view(s)
            elif op == 'page':
                result = self._page(s, body['page_id'])
            elif op == 'history.preview':
                result = self.history.preview(args)
            elif op == 'history.import':
                with self.local_author_commit():
                    result = self.history.install(args)
            elif op == 'history.group':
                result = self._group(body['group_id'])
            elif op == 'history.source':
                result = self.history.source(body['page_id'])
            elif op == 'history.inherit':
                groups = self._selections(body['selections'])
                selected_sources(groups)  # Fail before saving any subgroup or selection event.
                if sum(len(canonical(g)) for g in groups) > MAX_BYTES:
                    _error('HISTORY_TOO_LARGE', '本次继承超过4MiB，请缩小所选页。')
                with self.local_author_commit():
                    for group in groups:
                        self.history._save(group)
                    result = self.history.inherit({**args, 'group_ids': [g['group_id'] for g in groups]})
            elif op == 'history.process':
                group = self._subset(body['group_id'], body['page_keys'])
                if any(p.get('facts') for p in group['pages']):
                    _error('HISTORY_NOTHING_TO_PROCESS', '请选择尚未提取事实的原页。')
                self.history._save(group)
                result = self.history.process({**args, 'group_id': group['group_id'],
                    'page_keys': None}, commit_context=self.local_author_commit)
            elif op == 'history.status':
                result = self.history.process_status(self._job(s, body))
            elif op == 'history.recover':
                with self.local_author_commit():
                    result = self.history.recover(args)
            elif op in ('fact.revise', 'knowledge.declare'):
                type_ = REVISED if op == 'fact.revise' else DECLARED
                old = next((e for e in reversed(s.view()) if e.get('type') == type_ and e.get('request_id') == body['request_id']), None)
                if old is None:
                    page, n, fact = self.memory.knowledge._target(s, body['fact_ref'])
                    if body['expected_fact_version'] != self._fact_version(s, page, n):
                        _error('MEMORY_FACT_CHANGED', '这条事实已变化，请重新读取再修订。', 409)
                    if op == 'knowledge.declare' and body['expected_knowledge_version'] != self._knowledge_version(s, page, n, body['character']):
                        _error('MEMORY_KNOWLEDGE_CHANGED', '该人物的知情状态已变化，请重新读取。', 409)
                with self.local_author_commit():
                    result = (self.memory.knowledge.revise(args) if op == 'fact.revise' else self.memory.knowledge.declare(args))
            else:
                result = self._request_status(s, body['original_request_id'])
            response = {**_public_status(result), 'contract': CONTRACT, 'scope': memory_ui.scope_of(s)}
            if 'request_id' in body:
                if response.get('request_id') not in (None, body['request_id']):
                    response['original_request_id'] = response['request_id']
                response['request_id'] = body['request_id']
            return response

    def _group(self, group_id):
        group = self.history.load(group_id)
        return {'ok': True, 'group': group, 'selection_keys': [digest(p) for p in group['pages']]}

    def _subset(self, group_id, keys):
        if not isinstance(keys, list) or not keys or len(keys) > 2048:
            _error('HISTORY_PAGE_SELECTION', '请明确选择至少一页原件。')
        for key in keys:
            _hex(key)
        group = self.history.load(group_id)
        wanted = set(keys)
        found = [p for p in group['pages'] if digest(p) in wanted]
        if {digest(p) for p in found} != wanted:
            _error('HISTORY_PAGE_SELECTION', '所选原页已变化，请重新读取组。', 409)
        if len(found) == len(group['pages']):
            return group
        return make_group(group['label'], group['system'], group['group_key'], found)

    def _selections(self, selections):
        if not isinstance(selections, list) or len(selections) > 128:
            _error()
        groups = []
        for selection in selections:
            if not isinstance(selection, dict) or set(selection) != {'group_id', 'page_keys'}:
                _error()
            group = self._subset(selection['group_id'], selection['page_keys'])
            if group['group_id'] not in {g['group_id'] for g in groups}:
                groups.append(group)
        return groups

    def _fact_version(self, s, page, n):
        return digest({'game_id': s.game_id, 'branch_id': s.branch_id,
            'page_event_id': page.get('event_id'), 'selection_event_id': page.get('source_selection_id'),
            'active': page.get('active'), 'fact_ref': fact_ref(page['page_id'], n), 'fact': page['facts'][n - 1]})

    def _knowledge_version(self, s, page, n, who):
        return digest({'fact_version': self._fact_version(s, page, n), 'character': who,
            'knowledge': knowledge_for(s, page, n, who)})

    def _characters(self, s):
        from .memory import present_names
        return list(dict.fromkeys(present_names(s)))

    def _page(self, s, page_id):
        result = self.memory.view_memory_page(page_id)
        page = result['page']
        people = self._characters(s)
        result['author_source_view'] = True
        result['fact_rows'] = [{'fact_ref': fact_ref(page_id, n), 'fact_version': self._fact_version(s, page, n),
            'fact': copy.deepcopy(f), 'knowledge': {who: {**knowledge_for(s, page, n, who),
                'knowledge_version': self._knowledge_version(s, page, n, who)} for who in people}}
            for n, f in enumerate(page.get('facts') or [], 1)]
        return result

    def _job(self, s, body):
        if 'job_id' in body:
            return body['job_id']
        event = next((e for e in reversed(s.view()) if e.get('type') == PROCESS_STARTED
                      and e.get('request_id') == body['original_request_id']), None)
        if event is None:
            _error('HISTORY_JOB_UNKNOWN', '本分支没有这次历史处理记录。', 404)
        return event['payload']['job_id']

    def _view(self, s):
        groups = self.history.groups()
        # Old conflicting selections remain explicit and editable. No arbitrary
        # version is projected just to make an author overview render.
        conflict = groups['selection_status'] == 'conflict'
        records = [] if conflict else memory_verify.page_records(s)
        groups['errors'] = [{'group_id': row.get('group_id'), 'detail': '本组完整性校验未过，请保留原件并重新导入。'}
                            for row in groups.get('errors') or []]
        jobs = []
        seen = set()
        for event in reversed(s.view()):
            if event.get('type') == PROCESS_STARTED and event['payload']['job_id'] not in seen:
                seen.add(event['payload']['job_id'])
                jobs.append(_public_status(self.history.process_status(event['payload']['job_id'])))
        ctx = memory_verify.context(s)
        sources = [memory_verify.source_view(e, ctx) for e in s.effective_view()
                   if e.get('type') in ('narration.rendered', 'npc.line', 'player.action')][-100:]
        return {'ok': True, 'read_only': memory_ui.read_only(s), 'busy': self.memory.busy(),
            'pages': [{k: copy.deepcopy(p.get(k)) for k in ('page_id', 'summary', 'active', 'origin', 'deactivated', 'seq', 'date')}
                      | {'facts': len(p.get('facts') or [])} for p in records],
            'pages_blocked_reason': 'history_conflict' if conflict else None,
            'characters': self._characters(s), 'library': groups, 'history_jobs': jobs,
            'evidence': sources, 'evidence_window': 100,
            'model': self.memory.describe(), 'index': None if conflict else self.memory.view_memory().get('index')}

    def _request_status(self, s, rid):
        for event in reversed(s.view()):
            if event.get('request_id') != rid:
                continue
            if event.get('type') == PROCESS_STARTED:
                return {'ok': True, 'request_id': rid, 'status': 'recorded', 'result': self.history.process_status(event['payload']['job_id'])}
            if event.get('type') in (SELECTED, DECLARED, REVISED) and isinstance(event.get('payload', {}).get('receipt'), dict):
                return {'ok': True, 'request_id': rid, 'status': 'recorded', 'result': copy.deepcopy(event['payload']['receipt'])}
            if event.get('type') == PROCESS_FINISHED:
                return {'ok': True, 'request_id': rid, 'status': 'recorded', 'result': copy.deepcopy(event['payload']['receipt'])}
        path = os.path.join(self.history.root, 'requests', hashlib.sha256(rid.encode('utf-8')).hexdigest() + '.json')
        if os.path.isfile(path):
            row = read_json(path)
            return {'ok': True, 'request_id': rid, 'status': 'recorded', 'library_only': True, 'result': copy.deepcopy(row['response'])}
        return {'ok': True, 'request_id': rid, 'status': 'not_recorded', 'retry_automatically': False}
