"""Selected historical exports become immutable source groups, inherited by game events.

An external page keeps its own origin identity. Local event IDs prove the user's
selection and processing; they never stand in for historical story sequence numbers.
Unprocessed prose stays in the author-facing source view until explicit extraction.
"""
import copy
import hashlib
import json
import os
import re
from contextlib import nullcontext

from . import config, events as ev, memory_ui, memory_calls
from .gamestore import read_json, write_json_atomic
from .model_layer import ModelRequest, delivery_of, prepare_request

CONTRACT = 'memory-history/1'
SELECTED = 'memory.history_selected'
PROCESS_STARTED = 'memory.history_process_started'
PROCESS_FINISHED = 'memory.history_process_finished'
HISTORY_TYPES = (SELECTED, PROCESS_STARTED, PROCESS_FINISHED)
MAX_BYTES = 4 * 1024 * 1024
MAX_PAGES = 2048
MAX_PAGE_CHARS = 65536
GROUP_RE = re.compile(r'^hg-[a-f0-9]{64}$')


def _error(code, detail, status=422, **extra):
    from .host import HostError
    raise HostError(code, status, detail, **extra)


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf-8')


def digest(value):
    return hashlib.sha256(canonical(value)).hexdigest()


def _text(value, name, limit=MAX_PAGE_CHARS, *, empty=False):
    if not isinstance(value, str) or (not empty and not value.strip()) or len(value) > limit:
        _error('HISTORY_FORMAT', f'{name}需要非空文本，最多{limit}字')
    return value if empty else value.strip()


def _names(raw):
    if raw is None:
        return []
    if not isinstance(raw, list) or any(not isinstance(x, str) or not x.strip() or len(x) > 200 for x in raw):
        _error('HISTORY_FORMAT', '人物知情名单需要姓名数组')
    return list(dict.fromkeys(x.strip() for x in raw))


def normalize_fact(raw, origin):
    if not isinstance(raw, dict):
        _error('HISTORY_FORMAT', '事实条目需要对象')
    kind = raw.get('kind', 'event')
    status = raw.get('status', 'open')
    if kind not in config.MEMORY_FACT_KINDS or status not in config.MEMORY_FACT_STATUSES:
        _error('HISTORY_FORMAT', '事实类别或兑现状态不在支持范围')
    out = {'text': _text(raw.get('text'), '事实'), 'kind': kind, 'status': status,
           'conditions': _text(raw.get('conditions', ''), '条件', empty=True),
           'subjects': _names(raw.get('subjects')), 'known_by': _names(raw.get('known_by')),
           'source_seqs': [], 'origin_refs': [copy.deepcopy(origin)]}
    knowledge = raw.get('knowledge')
    if knowledge is not None:
        if not isinstance(knowledge, dict):
            _error('HISTORY_FORMAT', '知情详情需要按人物列出的对象')
        out['knowledge'] = {}
        for who, row in knowledge.items():
            if not isinstance(who, str) or not who.strip() or not isinstance(row, dict):
                _error('HISTORY_FORMAT', '知情详情需要姓名与状态')
            level = row.get('level')
            if level not in ('known', 'reported', 'suspected', 'unknown'):
                _error('HISTORY_FORMAT', '知情状态需要确知、转述、怀疑或未知')
            out['knowledge'][who.strip()] = {'level': level, 'basis': str(row.get('basis') or ''),
                                           'attributed_to': str(row.get('attributed_to') or ''),
                                           'origin_refs': [copy.deepcopy(origin)]}
    return out


def make_group(label, system, group_key, pages):
    core = {'contract': CONTRACT, 'label': label, 'system': system, 'group_key': group_key,
            'pages': copy.deepcopy(pages)}
    return {**core, 'group_id': 'hg-' + digest(core)}


def verify_group(group):
    if not isinstance(group, dict) or not GROUP_RE.fullmatch(str(group.get('group_id') or '')):
        _error('HISTORY_INTEGRITY', '历史组身份无效', 409)
    core = {k: group[k] for k in ('contract', 'label', 'system', 'group_key', 'pages') if k in group}
    if core.get('contract') != CONTRACT or 'pages' not in core or 'hg-' + digest(core) != group['group_id']:
        _error('HISTORY_INTEGRITY', '历史组内容校验未过，原件保留', 409)
    return group


def _page_content(page):
    """Version all source/derived fields; ordinal and title are group presentation only."""
    return {k: v for k, v in page.items() if k not in ('position', 'title')}


def selected_sources(groups, *, strict=True):
    """Resolve exact duplicate pages; conflicting derivations require an explicit selection."""
    sources = {}
    for group in groups:
        verify_group(group)
        for page in group['pages']:
            origin = page['origin']
            source = sources.setdefault(digest(origin), {'origin': origin, 'versions': {}})
            version = source['versions'].setdefault(digest(_page_content(page)), {'page': page, 'groups': []})
            identity = {'group_id': group['group_id'], 'label': group['label']}
            if identity not in version['groups']:
                version['groups'].append(identity)
    resolved, conflicts = [], []
    for identity, source in sources.items():
        versions = source['versions']
        if len(versions) > 1:
            conflicts.append({'page_id': 'ext-' + identity, 'origin': copy.deepcopy(source['origin']),
                'versions': [{'content_sha256': version_id, 'groups': copy.deepcopy(row['groups']),
                              'processing': row['page'].get('processing'), 'facts': len(row['page'].get('facts') or [])}
                             for version_id, row in sorted(versions.items())]})
        else:
            row = next(iter(versions.values()))
            resolved.append({'page_id': 'ext-' + identity, 'page': row['page'],
                             'group_ids': sorted(x['group_id'] for x in row['groups'])})
    if strict and conflicts:
        _error('HISTORY_SOURCE_CONFLICT', '同一原页有不同事实或知情版本，请为每条来源选择一版后再继承', 409,
               conflicts=conflicts, resolution='select_one_source_version')
    return {'pages': resolved, 'conflicts': conflicts}


def preview_export(document):
    """Parse explicit JSON export data only. No directory discovery, model or writes."""
    if isinstance(document, str):
        if len(document.encode('utf-8')) > MAX_BYTES:
            _error('HISTORY_TOO_LARGE', '历史导出超过4MiB，请分组选取')
        try:
            document = json.loads(document)
        except (TypeError, ValueError):
            _error('HISTORY_FORMAT', '需要JSON历史导出：groups/pages或单组pages数组')
    try:
        raw_bytes = canonical(document)
    except (TypeError, ValueError):
        _error('HISTORY_FORMAT', '历史导出需要JSON资料')
    if len(raw_bytes) > MAX_BYTES:
        _error('HISTORY_TOO_LARGE', '历史导出超过4MiB，请分组选取')
    system = 'st_mmpea'
    if isinstance(document, dict):
        system = str(document.get('source') or 'st_mmpea')
        if isinstance(document.get('groups'), list):
            groups = document['groups']
        elif isinstance(document.get('pages'), list):
            groups = [document]
        elif isinstance(document.get('memories'), list):
            groups = [{**document, 'pages': document['memories']}]
        else:
            _error('HISTORY_FORMAT', '未识别该导出结构：请选择groups/pages或memories的JSON导出')
    elif isinstance(document, list):
        groups = [{'name': '选定历史', 'pages': document}]
    else:
        _error('HISTORY_FORMAT', '历史导出需要对象或页数组')
    if not groups or len(groups) > 128:
        _error('HISTORY_FORMAT', '每次需要1至128个历史组')
    output, errors, total = [], [], 0
    for gi, raw_group in enumerate(groups):
        try:
            if not isinstance(raw_group, dict) or not isinstance(raw_group.get('pages'), list):
                _error('HISTORY_FORMAT', '组需要pages数组')
            label = _text(raw_group.get('name') or raw_group.get('label') or f'历史组{gi + 1}', '组名', 200)
            group_key = str(raw_group.get('id') or raw_group.get('group_id') or digest(raw_group['pages']))
            group_system = str(raw_group.get('source') or system)
            normalized, seen = [], set()
            for pi, raw in enumerate(raw_group['pages']):
                total += 1
                if total > MAX_PAGES:
                    _error('HISTORY_TOO_LARGE', f'每次最多{MAX_PAGES}页')
                try:
                    raw = {'text': raw} if isinstance(raw, str) else raw
                    if not isinstance(raw, dict):
                        _error('HISTORY_FORMAT', '历史页需要文本或对象')
                    body = _text(raw.get('raw') or raw.get('text') or raw.get('content') or raw.get('summary'), '原页')
                    key = str(raw.get('id') or raw.get('page_id') or hashlib.sha256(body.encode('utf-8')).hexdigest())
                    origin = {'system': group_system, 'group_key': group_key, 'page_key': key,
                              'content_sha256': hashlib.sha256(body.encode('utf-8')).hexdigest()}
                    facts_raw = raw.get('facts') or []
                    if not isinstance(facts_raw, list):
                        _error('HISTORY_FORMAT', 'facts需要数组')
                    facts = [normalize_fact(f, origin) for f in facts_raw]
                    page = {'origin': origin, 'raw': body, 'facts': facts,
                            'title': str(raw.get('title') or f'第{pi + 1}页')[:200],
                            'date': copy.deepcopy(raw.get('date')), 'position': pi,
                            'processing': 'ready' if facts else 'source_only'}
                    identity = digest(_page_content(page))
                    if identity in seen:
                        continue
                    normalized.append(page)
                    seen.add(identity)
                except Exception as exc:
                    if getattr(exc, 'code', '') == 'HISTORY_TOO_LARGE':
                        raise
                    errors.append({'group': gi, 'page': pi, 'detail': getattr(exc, 'detail', str(exc))})
            if not normalized:
                _error('HISTORY_FORMAT', '本组没有可用历史页')
            output.append(make_group(label, group_system, group_key, normalized))
        except Exception as exc:
            if getattr(exc, 'code', '') == 'HISTORY_TOO_LARGE':
                raise
            errors.append({'group': gi, 'page': None, 'detail': getattr(exc, 'detail', str(exc))})
    return {'ok': True, 'contract': CONTRACT, 'digest': hashlib.sha256(raw_bytes).hexdigest(),
            'groups': output, 'errors': errors, 'partial': bool(errors),
            'conflicts': selected_sources(output, strict=False)['conflicts'],
            'pages': sum(len(g['pages']) for g in output),
            'source_only': sum(p['processing'] == 'source_only' for g in output for p in g['pages'])}


def selected_event(s):
    return next((e for e in reversed(s.effective_view()) if e.get('type') == SELECTED), None)


def inherited_pages(s):
    """Materialized imported facts from the selected snapshot in this effective branch."""
    event = selected_event(s)
    if event is None:
        return []
    out = []
    for resolved in selected_sources((event.get('payload') or {}).get('groups') or [])['pages']:
        page, group_ids = resolved['page'], resolved['group_ids']
        origin = page['origin']
        facts = copy.deepcopy(page['facts'])
        out.append({'page_id': resolved['page_id'], 'scene_id': None, 'branch_id': event['branch_id'],
                    'event_id': event['event_id'], 'seq': event['seq'], 'ts': event['ts'],
                    'source': 'st_mmpea', 'origin': copy.deepcopy(origin), 'group_id': group_ids[0], 'group_ids': group_ids,
                    'source_event_ids': [event['event_id']], 'date': copy.deepcopy(page.get('date')),
                    'summary': '；'.join(f['text'] for f in facts), 'facts': facts,
                    'active': True, 'deactivated': None, 'processing': page['processing'],
                    'entities': list(dict.fromkeys(n for f in facts for n in f.get('subjects') or [])),
                    'present': [], 'source_selection_id': event['event_id']})
    return out


class MemoryHistory:
    def __init__(self, memory):
        self.memory, self.host = memory, memory.host
        self.root = os.path.join(self.host.data_dir, 'history')
        self._jobs = {}

    def _group_path(self, group_id):
        if not isinstance(group_id, str) or not GROUP_RE.fullmatch(group_id):
            _error('HISTORY_GROUP_INVALID', '请选择有效历史组')
        return os.path.join(self.root, 'groups', group_id + '.json')

    def load(self, group_id):
        path = self._group_path(group_id)
        if not os.path.isfile(path):
            _error('HISTORY_GROUP_MISSING', '历史组文件不在本机；请重新导入原件', 404)
        group = verify_group(read_json(path))
        if group['group_id'] != group_id:
            _error('HISTORY_INTEGRITY', '历史组文件名与内容不一致', 409)
        return group

    def _save(self, group):
        verify_group(group)
        path = self._group_path(group['group_id'])
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if os.path.exists(path):
            self.load(group['group_id'])
            return False
        write_json_atomic(path, group)
        return True

    def preview(self, body):
        return preview_export((body or {}).get('document'))

    def install(self, body):
        """Explicit preview confirmation. Partially installed immutable groups are safe to retry."""
        request_id = self.host._require_request_id(body)
        preview = self.preview(body)
        if body.get('expected_digest') != preview['digest']:
            _error('HISTORY_PREVIEW_CHANGED', '导入材料与预览不同，请重新预览', 409)
        if preview['errors'] and body.get('allow_partial') is not True:
            _error('HISTORY_PARTIAL_CONFIRM', '有页无法转换，请先查看并明确选择导入可用页', 409, errors=preview['errors'])
        selected = body.get('selected_group_ids')
        available = {g['group_id']: g for g in preview['groups']}
        if not isinstance(selected, list) or not selected or any(x not in available for x in selected):
            _error('HISTORY_GROUP_INVALID', '需要从预览中选择至少一个完整历史组')
        selected = sorted(set(selected))
        binding = digest({'digest': preview['digest'], 'groups': selected, 'allow_partial': body.get('allow_partial') is True})
        receipt_path = os.path.join(self.root, 'requests', hashlib.sha256(request_id.encode('utf-8')).hexdigest() + '.json')
        with self.host.lock:
            if os.path.isfile(receipt_path):
                old = read_json(receipt_path)
                if old.get('binding') != binding:
                    _error('HISTORY_REQUEST_CONFLICT', '同一导入请求不能更换材料或组', 409)
                return copy.deepcopy(old['response'])
            added = sum(self._save(available[g]) for g in selected)
            response = {'ok': True, 'request_id': request_id, 'group_ids': selected,
                        'installed': added, 'existing': len(selected) - added, 'errors': preview['errors'],
                        'inherited': False}
            os.makedirs(os.path.dirname(receipt_path), exist_ok=True)
            write_json_atomic(receipt_path, {'binding': binding, 'response': response})
            return response

    def groups(self):
        with self.host.lock:
            directory = os.path.join(self.root, 'groups')
            out, errors = [], []
            for name in sorted(os.listdir(directory)) if os.path.isdir(directory) else []:
                if not name.endswith('.json') or not GROUP_RE.fullmatch(name[:-5]):
                    continue
                try:
                    g = self.load(name[:-5])
                    out.append({'group_id': g['group_id'], 'label': g['label'], 'pages': len(g['pages']),
                                'ready': sum(p['processing'] == 'ready' for p in g['pages'])})
                except Exception as exc:
                    errors.append({'group_id': name[:-5], 'detail': getattr(exc, 'detail', str(exc))})
            s = self.host.session
            selection = selected_event(s) if s else None
            selection_groups = (selection or {}).get('payload', {}).get('groups') or []
            selection_conflicts = selected_sources(selection_groups, strict=False)['conflicts']
            return {'ok': True, 'contract': CONTRACT, 'groups': out, 'errors': errors,
                    'selected_group_ids': [g['group_id'] for g in selection_groups],
                    'selection_status': 'conflict' if selection_conflicts else ('ready' if selection_groups else 'empty'),
                    'conflicts': selection_conflicts,
                    'resolution': 'select_one_source_version' if selection_conflicts else None,
                    'scope': memory_ui.scope_of(s) if s else None}

    def inherit(self, body):
        with self.host.lock:
            s = self.host._require_game()
            rid = self.host._require_request_id(body)
            memory_ui.validate_scope(s, body.get('scope'), rid)
            memory_ui.require_writable(s, rid)
            ids = body.get('group_ids')
            if not isinstance(ids, list) or len(ids) > 128 or any(not isinstance(g, str) for g in ids):
                _error('HISTORY_GROUP_INVALID', '需要历史组数组，空数组表示停止继承')
            ids = sorted(set(ids))
            binding = digest(ids)
            for e in reversed(s.view()):
                if e.get('type') == SELECTED and e.get('request_id') == rid:
                    payload = e.get('payload') or {}
                    if payload.get('binding') != binding:
                        _error('HISTORY_REQUEST_CONFLICT', '同一继承请求不能更换组', 409)
                    selected_sources(payload.get('groups') or [])
                    return copy.deepcopy(payload['receipt'])
            groups = [self.load(g) for g in ids]
            if sum(len(canonical(g)) for g in groups) > MAX_BYTES:
                _error('HISTORY_TOO_LARGE', '本局一次继承最多4MiB，请分组合并后导入')
            selected_sources(groups)
            event_id = ev.new_ulid()
            response = {'ok': True, 'request_id': rid, 'group_ids': ids, 'selection_event_id': event_id,
                        'scope': memory_ui.scope_of(s)}
            draft = ev.draft(SELECTED, {'groups': groups, 'binding': binding, 'receipt': response}, source='author')
            draft['event_id'] = event_id
            self.host._commit(s, [draft], request_id=rid, state_changed=False, snapshot=False)
            self.host._remember(s, rid, response)
            return response

    def source(self, page_id):
        with self.host.lock:
            s = self.host._require_game()
            event = selected_event(s)
            for row in selected_sources((event or {}).get('payload', {}).get('groups', []))['pages']:
                if row['page_id'] == page_id:
                    p, group_ids = row['page'], row['group_ids']
                    return {'ok': True, 'page_id': page_id, 'origin': copy.deepcopy(p['origin']),
                            'group_id': group_ids[0], 'group_ids': group_ids, 'raw': p['raw'], 'facts': copy.deepcopy(p['facts']),
                            'author_source_view': True, 'selection_event_id': event['event_id']}
            _error('HISTORY_PAGE_MISSING', '本分支没有继承该历史页', 404)

    def process(self, body, *, commit_context=None):
        """Explicit one-call-per-page extraction, using the existing memory single-flight slot."""
        with self.host.lock:
            s = self.host._require_game()
            rid = self.host._require_request_id(body)
            memory_ui.validate_scope(s, body.get('scope'), rid)
            memory_ui.require_writable(s, rid)
            group = self.load(body.get('group_id'))
            wanted = body.get('page_keys')
            if wanted is not None and (not isinstance(wanted, list) or any(not isinstance(x, str) for x in wanted)):
                _error('HISTORY_FORMAT', '需选择原始页身份')
            selected = [p for p in group['pages'] if not p['facts'] and (wanted is None or p['origin']['page_key'] in wanted)]
            if not selected:
                _error('HISTORY_NOTHING_TO_PROCESS', '没有待提取的选定页')
            binding = digest({'group_id': group['group_id'], 'page_keys': sorted(p['origin']['page_key'] for p in selected)})
            for e in reversed(s.view()):
                if e.get('type') == PROCESS_STARTED and e.get('request_id') == rid:
                    if e['payload'].get('binding') != binding:
                        _error('HISTORY_REQUEST_CONFLICT', '同一次提取不能更换历史页', 409)
                    return self.process_status(e['payload']['job_id'])
            adapter = self.memory.current_adapter()
            if adapter is None:
                _error('MEMORY_NO_MODEL', '历史事实提取需要记忆模型；原页已保留，可稍后再做', 409)
            if self.memory.busy():
                _error('MEMORY_IN_PROGRESS', '已有记忆任务，请等完成后再提取历史页', 409)
            job_id = 'mh-' + ev.new_ulid()
            self._jobs[job_id] = {'status': 'queued', 'call_id': None, 'group': group,
                                  'selected': selected, 'adapter': adapter, 'commit_context': commit_context}
            # Internal author-management seam: notifications still run, while the
            # local start receipt alone grants no unrelated automatic model work.
            with commit_context() if commit_context is not None else nullcontext():
                self.host._commit(s, [ev.draft(PROCESS_STARTED, {'job_id': job_id, 'binding': binding,
                    'group_id': group['group_id'], 'page_keys': [p['origin']['page_key'] for p in selected],
                    'session_id': s.session_id}, source='author')], request_id=rid, state_changed=False, snapshot=False)
            trig = {'kind': 'history', 'request_id': rid, 'job_id': job_id,
                    'branch_id': s.branch_id, 'game_id': s.game_id}
            call_id = self.memory._start_task(s, trig, self._run_process)
            if call_id is None:
                self._jobs[job_id]['status'] = 'interrupted'
            else:
                self._jobs[job_id]['call_id'] = call_id
            return self.process_status(job_id)

    def process_status(self, job_id):
        with self.host.lock:
            s = self.host._require_game()
            events = s.view()
            start = next((e for e in events if e.get('type') == PROCESS_STARTED and e.get('payload', {}).get('job_id') == job_id), None)
            if start is None:
                _error('HISTORY_JOB_UNKNOWN', '本分支没有这次历史提取', 404)
            done = next((e for e in reversed(events) if e.get('type') == PROCESS_FINISHED and e.get('payload', {}).get('job_id') == job_id), None)
            if done:
                response = copy.deepcopy(done['payload']['receipt'])
                response['model_attempts'] = self.host.model_attempt_status(s, owner=memory_calls.HISTORY,
                    request_id=start.get('request_id'))
                return response
            state = (self._jobs.get(job_id) or {}).get('status') if start['payload'].get('session_id') == s.session_id else None
            saved = [e for e in s.effective_view() if e.get('type') == 'model.call_recorded'
                     and e.get('payload', {}).get('history_job_id') == job_id
                     and e.get('payload', {}).get('status') == 'ok' and e.get('payload', {}).get('parsed_ok')]
            return {'ok': True, 'job_id': job_id, 'request_id': start.get('request_id'),
                    'status': state or 'interrupted', 'group_id': start['payload']['group_id'],
                    'retry_automatically': False, 'saved_successes': len(saved),
                    'model_attempts': self.host.model_attempt_status(s, owner=memory_calls.HISTORY,
                        request_id=start.get('request_id')),
                    'can_recover_locally': bool(saved) and state not in ('queued', 'running', 'cancelled')}

    def recover(self, body):
        """Rebuild a derived group from saved successful replies, with no model invocation."""
        with self.host.lock:
            s = self.host._require_game()
            rid = self.host._require_request_id(body)
            memory_ui.validate_scope(s, body.get('scope'), rid)
            memory_ui.require_writable(s, rid)
            job_id = body.get('job_id')
            status = self.process_status(job_id)
            if status['status'] in ('ok', 'partial', 'outcome_unknown'):
                return status
            if not status.get('can_recover_locally'):
                _error('HISTORY_RECOVERY_UNAVAILABLE', '没有可本地恢复的成功回复；不会自动重发模型请求', 409)
            view = s.effective_view()
            start = next(e for e in view if e.get('type') == PROCESS_STARTED and e.get('payload', {}).get('job_id') == job_id)
            group = self.load(start['payload']['group_id'])
            pages = {digest(p['origin']): p for p in group['pages']}
            changed = {}
            for e in view:
                rec = e.get('payload') or {}
                if e.get('type') != 'model.call_recorded' or rec.get('history_job_id') != job_id or rec.get('status') != 'ok' or not rec.get('parsed_ok'):
                    continue
                packet = rec.get('input_packet') or {}
                origin = packet.get('origin') or {}
                page = pages.get(digest(origin))
                if page is None or page['raw'] != packet.get('raw'):
                    _error('HISTORY_INTEGRITY', '保存回复与原历史页身份不一致', 409)
                parsed = json.loads(rec['raw_output'])
                facts = [normalize_fact(f, origin) for f in parsed['facts']]
                changed[digest(origin)] = {**copy.deepcopy(page), 'facts': facts, 'processing': 'ready'}
            updated = make_group(group['label'], group['system'], group['group_key'],
                                 [changed.get(digest(p['origin']), p) for p in group['pages']])
            self._save(updated)
            missing = [key for key in start['payload']['page_keys'] if not any(p['origin']['page_key'] == key for p in changed.values())]
            response = {'ok': not missing, 'job_id': job_id, 'request_id': start.get('request_id'),
                        'status': 'partial' if missing else 'ok', 'group_id': updated['group_id'],
                        'processed': len(changed), 'errors': [{'page_key': key, 'error': {'kind': 'no_saved_success'}} for key in missing],
                        'inherited': False, 'recovered_locally': True}
            self.host._commit(s, [ev.draft(PROCESS_FINISHED, {'job_id': job_id, 'receipt': response}, source='author')],
                              request_id=rid, state_changed=False, snapshot=False)
            return response

    def _run_process(self, s, trig, call_id, token):
        status, errors, changed = 'ok', [], {}
        job_id = trig['job_id']
        job = self._jobs[job_id]
        adapter = job['adapter']
        commit_context = job.get('commit_context')
        self._jobs[job_id]['status'] = 'running'
        try:
            for page in job['selected']:
                if token.cancelled or self.host.session is not s or s.branch_id != trig['branch_id']:
                    status = 'cancelled'
                    break
                packet = {'contract': CONTRACT, 'origin': page['origin'], 'raw': page['raw']}
                system = ('只从所给历史原页提取事实，不模仿旧文风，不把一次行为固化为人格。保留否定、条件、承诺兑现与必要原话。'
                          '原页外的人物知情保持未知。回复JSON：facts数组，每项text,kind,subjects,conditions,status,known_by；'
                          'kind只取promise/secret/conflict/relation/open_question/event；source_seqs不使用。')
                request = ModelRequest(provider=adapter.provider, model=getattr(adapter, 'model', '') or '',
                    system=system, user=canonical(packet).decode('utf-8'), purpose='memory',
                    idempotency_key=f'{s.game_id}:{trig["branch_id"]}:{job_id}:{digest(page["origin"])}', cancel_token=token)
                prepare_request(adapter, request)
                claim = memory_calls.reserve(self.host, s, memory_calls.HISTORY,
                    'request:' + trig['request_id'] + ':page:' + digest(page['origin']),
                    {'request_id': trig['request_id'], 'origin': page['origin'], 'raw_sha256': digest(page['raw']),
                     'actual_input_sha': digest({'system': system, 'user': request.user}),
                     'request_parameters': {'max_output_tokens': request.max_output_tokens},
                     'model': memory_calls.model_identity(adapter), 'input_packet': packet},
                    audit_base={'purpose': 'memory', 'call_id': call_id, 'history_job_id': job_id})
                result = adapter.call(request)
                facts = None
                error = result.error
                recorded_status = result.status
                if result.status == 'ok' and delivery_of(result)['state'] == 'completed':
                    try:
                        parsed = json.loads(result.raw_text)
                        if not isinstance(parsed, dict) or not isinstance(parsed.get('facts'), list):
                            _error('HISTORY_FORMAT', '历史提取缺少facts数组')
                        facts = [normalize_fact(f, page['origin']) for f in parsed['facts']]
                    except Exception as exc:
                        error = {'kind': 'schema', 'detail': getattr(exc, 'detail', str(exc))}
                        recorded_status = 'invalid_output'
                rec = {'call_id': call_id, 'purpose': 'memory', 'provider': adapter.provider, 'model': result.model,
                       'idempotency_key': request.idempotency_key, 'attempt': 1, 'input_packet': packet,
                       'request_parameters': {'max_output_tokens': request.max_output_tokens},
                       'raw_output': result.raw_text, 'status': recorded_status,
                       'provider_status': result.status, 'delivery': delivery_of(result),
                       'provider_request_id': result.provider_request_id, 'provider_meta': copy.deepcopy(result.provider_meta),
                       'usage': result.usage, 'latency_ms': result.latency_ms, 'error': error,
                       'history_job_id': job_id, 'parsed_ok': facts is not None}
                audits = memory_calls.store(self.host, s, claim, result,
                    [ev.draft('model.call_recorded', rec, source='narrator', call_id=call_id)])
                with self.host.lock:
                    if self.host.session is not s or s.branch_id != trig['branch_id']:
                        status = 'cancelled'
                        break
                    with commit_context() if commit_context is not None else nullcontext():
                        envs = self.host._commit(s, audits,
                                          request_id=trig['request_id'] + ':' + digest(page['origin']), state_changed=False, snapshot=False)
                    memory_calls.mark(self.host, s, [claim], envs)
                if token.cancelled:
                    status = 'cancelled'
                    break
                if facts is None:
                    errors.append({'origin': page['origin'], 'error': error or {'kind': result.status}})
                    if delivery_of(result)['state'] == 'outcome_unknown':
                        status = 'outcome_unknown'
                        break
                else:
                    changed[digest(page['origin'])] = {**copy.deepcopy(page), 'facts': facts, 'processing': 'ready'}
            with self.host.lock:
                if self.host.session is s and s.branch_id == trig['branch_id']:
                    group = job['group']
                    updated = make_group(group['label'], group['system'], group['group_key'],
                        [changed.get(digest(p['origin']), p) for p in group['pages']])
                    self._save(updated)
                    if status not in ('cancelled', 'outcome_unknown'):
                        status = 'partial' if errors else 'ok'
                    receipt = {'ok': status == 'ok', 'job_id': job_id, 'request_id': trig['request_id'], 'status': status,
                               'group_id': updated['group_id'], 'processed': len(changed), 'errors': errors, 'inherited': False}
                    with commit_context() if commit_context is not None else nullcontext():
                        self.host._commit(s, [ev.draft(PROCESS_FINISHED, {'job_id': job_id, 'receipt': receipt}, source='author')],
                                          request_id=trig['request_id'] + ':finished', state_changed=False, snapshot=False)
        except Exception as exc:
            status = 'failed'
            self._jobs[job_id]['error'] = {'kind': 'internal', 'detail': str(exc)}
            self.host.log.exception('历史提取任务失败，原页保留')
        finally:
            self._jobs[job_id]['status'] = status
            self.memory._finish(s, call_id, 'cancelled' if status == 'cancelled' else ('failed' if status in ('failed', 'outcome_unknown') else 'ok'),
                                kind='history', cancelled=status == 'cancelled', automatic_tail=commit_context is None)
