"""Read-only Memory owner adapters for save-materials/1, with original identities.

Only the open synthetic/authorized game's owned namespaces and explicit history
IDs are enumerated. Capture does no recovery, promotion, cancellation or calls.
"""
from contextlib import contextmanager, ExitStack
import base64
import copy
import json
import os
from pathlib import Path
import re

from atomic_io import path_lock
from . import config, memory_calls, save_archive
from .memory_knowledge import POLICY
from .index_save import IndexSave, MAX_BYTES, _sha, _digest, _json_bytes, _io_path, OP, HASH
from .memory_history import verify_group, PROCESS_STARTED, SELECTED, digest
from .memory_index import MemoryIndex
from .model_attempts import ModelAttempts
from .model_layer import delivery_of
from .save_materials import (FrozenObject, OwnerSpec, CaptureSource, CaptureLease, LIMITS, fail, _json)

VERSION = re.compile(r'^[a-f0-9]{16}$')
MODEL_FILE = re.compile(r'^([a-f0-9]{64})\.json(\.tmp)?$')
INDEX_FILE = re.compile(r'^([a-f0-9]{16})\.jsonl(?:(\.tmp)|\.save-(attempt|pending|receipt)\.json(\.tmp)?)?$')
PROOF_FILE = re.compile(r'^[a-f0-9]{64}\.json(?:\.completed)?(?:\.prepared(?:\.tmp)?)?$')


def report(state='settled', actions=(), unresolved=()):
    return {'state': state, 'local_actions': list(actions), 'unresolved': list(unresolved)}


def _scope(scope, context):
    if (not isinstance(scope, dict) or set(scope) != {'game_id', 'branch_id'}
            or scope['game_id'] != context['game_id'] or scope['branch_id'] not in context['branches']):
        fail('MATERIAL_SCOPE', '原对象不属于被冻结的局或分支全集。')


def _peer(context, path):
    obj = context['objects_by_source'].get(path)
    return obj.data if obj is not None else None


def _shared_material(material, context):
    claim = material['claim']
    path = 'games/' + context['game_id'] + '/model_calls/' + claim['operation_id'] + '.json'
    raw = _peer(context, path + '.tmp') or _peer(context, path)
    if raw is None:
        return False
    row = _json(raw)
    ModelAttempts._validate(row)
    item = next((item for item in row['attempts'] if item['attempt_id'] == claim['attempt_id']), None)
    if (item is None or ModelAttempts._claim(row['binding'], item) != claim or item['phase'] == 'claimed'
            or delivery_of(item.get('result') or {})['state'] != 'completed'
            or (item.get('result') or {}).get('status') != 'ok'
            or (item.get('result') or {}).get('producer_material') != material):
        fail('MATERIAL_PRODUCER_IDENTITY', '固定材料没有同次completed shared证明。')
    return True


def _model_validate(obj, context):
    match = re.fullmatch(r'games/([^/]+)/model_calls/([a-f0-9]{64})\.json(\.tmp)?', obj.source_path)
    if match is None or match[1] != context['game_id']:
        fail('MATERIAL_MODEL_PATH', '模型原件不在本局owner命名空间。')
    row = _json(obj.data)
    ModelAttempts._validate(row)
    binding = row['binding']
    _scope(binding.get('scope'), context)
    journal = ModelAttempts('.', context['game_id'])
    actual = journal._binding(**binding)
    if (memory_calls.digest(actual) != match[2] or obj.logical_scope != binding['scope']
            or obj.identity != {'operation_id': match[2], 'prepared': bool(match[3])}):
        fail('MATERIAL_MODEL_IDENTITY', '模型claim、原分支与文件身份不同。')
    if match[3]:
        current = _peer(context, obj.source_path[:-4])
        if obj.data != current and row.get('base_sha256') != (_sha(current) if current is not None else None):
            fail('MATERIAL_PREPARED_BASE', '模型prepared原件与原基底不符。')
    latest = row['attempts'][-1]
    if latest['phase'] == 'claimed' or delivery_of(latest.get('result') or {})['state'] == 'outcome_unknown':
        return report('remote_unknown', ('inspect_original',), ('automatic_retry_blocked',))
    material = (latest.get('result') or {}).get('producer_material')
    if material:
        body = copy.deepcopy(material); checksum = body.pop('sha256', None)
        claim = ModelAttempts._claim(binding, latest)
        if memory_calls.digest(body) != checksum or material.get('claim') != claim or material.get('scope') != claim['scope']:
            fail('MATERIAL_PRODUCER_IDENTITY', '固定producer与原claim或摘要不同。')
        if material.get('schema') == 'memory-index-material/1':
            IndexSave('unused', material.get('index_version'))._check_material(material)
            identity = latest['input_identity']
            if (material.get('entries') != identity.get('producer_entries') or material.get('sources') != identity.get('producer_sources')
                    or material.get('embedding_space') != identity.get('embedding_space')
                    or material.get('index_version') != identity.get('index_version') or material.get('operation_id') != identity.get('index_operation_id')):
                fail('MATERIAL_PRODUCER_IDENTITY', '索引ref与原输入/来源/空间不同。')
            root = 'games/' + context['game_id'] + '/derived/memory_index/' + material['index_version'] + '.jsonl'
            published = root + '.save-materials/' + _sha(material['operation_id'].encode('utf8')) + '.json'
            proofs = (root + '.save-pending.json', root + '.save-pending.json.tmp', published, published + '.prepared', published + '.prepared.tmp')
            if not any(_peer(context, path) is not None for path in proofs):
                return report('missing_fixed_bytes', ('inspect_original',), ('fixed_index_reference_missing',))
        elif material.get('schema') == 'memory-page-material/1':
            draft = material.get('page_draft') or {}
            payload = draft.get('payload') or {}
            sources = material.get('sources')
            if (material.get('type') != 'memory_page' or material.get('version') != 1
                    or material.get('contracts') != {'memory': config.MEMORY_CONTRACT, 'knowledge': POLICY}
                    or payload.get('knowledge_policy') != POLICY or draft.get('type') != 'memory.page_written'
                    or not isinstance(draft.get('event_id'), str) or not draft['event_id']
                    or draft.get('call_id') != (latest.get('audit_base') or {}).get('call_id')
                    or payload.get('model_call_id') != draft.get('call_id')
                    or not re.fullmatch(r'mp-\d+', str(payload.get('page_id') or '')) or payload.get('branch_id') != binding['scope']['branch_id']
                    or not isinstance(sources, list) or not sources
                    or any(not isinstance(source, dict) or not isinstance(source.get('event_id'), str)
                        or not HASH.fullmatch(source.get('sha256') or '') for source in sources)
                    or sorted(source['event_id'] for source in sources) != sorted(set(payload.get('source_event_ids') or []))):
                fail('MATERIAL_PAGE_SCHEMA', '固定PAGE draft/契约/来源集合无效。')
        else:
            fail('MATERIAL_PRODUCER_VERSION', '尚未支持该固定producer版本。')
        return report('local_pending', ('inspect_original', 'validate_with_original_owner'), ('authority_source_validation_required',))
    if match[3] or latest['phase'] == 'result_ready':
        return report('local_pending', ('inspect_original', 'restore_fixed_audit'), ('audit_or_prepared_local_pending',))
    if binding['owner'] == memory_calls.EXTRACT and delivery_of(latest.get('result') or {})['state'] == 'completed':
        return report('missing_fixed_bytes', ('inspect_original',), ('raw_only_no_cold_page_reparse',))
    return report()


def _index_payload(data, version, context):
    if not isinstance(data, bytes) or len(data) > MAX_BYTES or not data.endswith(b'\n'):
        fail('MATERIAL_INDEX_SIZE', '固定索引bytes缺失、截断或超过64MiB。')
    header = _json(data.split(b'\n', 1)[0])
    if not isinstance(header, dict) or header.get('kind') != 'header' or header.get('index_version') != version:
        fail('MATERIAL_INDEX_IDENTITY', '固定索引header与原16hex身份不符。')
    space = header.get('embedding_space')
    if space is not None and (space.get('schema') != 'memory-embedding-space/2' or memory_calls.digest(space)[:16] != version):
        fail('MATERIAL_INDEX_SPACE', '新数学空间与原版本摘要不同。')
    idx = MemoryIndex('unused', version, header.get('model'), header.get('dimensions'), space=space)
    rows, bad = idx._loaded_bytes(data)
    if bad or not idx.identity_valid:
        fail('MATERIAL_INDEX_ROWS', '原索引含不可认证行；保原件并由原owner核对。')
    for row in rows.values():
        if row.get('branch_id') not in context['branches']:
            fail('MATERIAL_SCOPE', '索引含未冻结分支的原行。')
    return rows


def _index_validate(obj, context):
    base = 'games/' + context['game_id'] + '/derived/memory_index/'
    if not obj.source_path.startswith(base):
        fail('MATERIAL_INDEX_PATH', '索引原件不在本局owner命名空间。')
    relative = obj.source_path[len(base):]
    version = relative[:16]
    if not VERSION.fullmatch(version) or obj.identity.get('index_version') != version:
        fail('MATERIAL_INDEX_IDENTITY', '原索引空间身份无效。')
    root = base + version + '.jsonl'
    storage = IndexSave('unused', version)
    if obj.role == 'index_jsonl':
        if obj.source_path not in (root, root + '.tmp'):
            fail('MATERIAL_INDEX_PATH', '固定JSONL文件身份无效。')
        _index_payload(obj.data, version, context)
        if obj.source_path.endswith('.tmp'):
            pending = _peer(context, root + '.save-pending.json') or _peer(context, root + '.save-pending.json.tmp')
            if pending is None or _json(pending).get('new_sha256') != _sha(obj.data):
                fail('MATERIAL_INDEX_TEMP_UNPROVEN', '索引临时bytes没有同源固定pending证明。')
            return report('local_pending', ('inspect_original',), ('index_temp_local_pending',))
        return report()
    row = _json(obj.data)
    _scope(row.get('scope'), context)
    if obj.logical_scope != row['scope']:
        fail('MATERIAL_SCOPE', '索引旁文件的原scope不同。')
    plain = obj.source_path.removesuffix('.tmp')
    prepared = plain.endswith('.prepared')
    canonical_path = plain.removesuffix('.prepared')
    if obj.role in ('index_pending', 'index_attempt', 'index_receipt'):
        suffix = {'index_pending': 'pending', 'index_attempt': 'attempt', 'index_receipt': 'receipt'}[obj.role]
        if canonical_path != root + '.save-' + suffix + '.json' or row.get('v') != 1 or row.get('index_version') != version or not OP.fullmatch(row.get('operation_id') or ''):
            fail('MATERIAL_INDEX_IDENTITY', '索引旁文件schema或operation不符。')
        if obj.role == 'index_pending':
            if not (row.get('base_sha256') is None or HASH.fullmatch(row.get('base_sha256') or '')):
                fail('MATERIAL_INDEX_IDENTITY', 'pending基底SHA格式无效。')
            payload = base64.b64decode(row.get('payload_b64', ''), validate=True)
            if len(payload) > MAX_BYTES or _sha(payload) != row.get('new_sha256'):
                fail('MATERIAL_INDEX_HASH', 'pending内固定JSONL超过64MiB或SHA不同。')
            _index_payload(payload, version, context)
            if 'producer_material' in row:
                storage._check_material(row['producer_material'], row)
                if not _shared_material(row['producer_material'], context):
                    return report('local_pending', ('inspect_original',), ('completed_shared_claim_missing',))
            current = _peer(context, root)
            current_sha = _sha(current) if current is not None else None
            if current_sha not in (row.get('base_sha256'), row.get('new_sha256')):
                return report('conflict', ('inspect_original',), ('index_base_changed',))
            # Source/current scope/completed shared proof are rechecked by the
            # real producer before any local recovery is exposed by a mount.
            return report('local_pending', ('inspect_original', 'validate_with_original_owner'), ('index_producer_source_validation_required',))
        if obj.role == 'index_attempt':
            if not isinstance(row.get('input_identity'), dict) or not (row.get('base_sha256') is None or HASH.fullmatch(row['base_sha256'])):
                fail('MATERIAL_INDEX_IDENTITY', '索引attempt输入或基底无效。')
            identity = row['input_identity']
            if identity.get('model_owner') != memory_calls.INDEX or not isinstance(identity.get('model_operation_key'), str):
                return report('unlinked_legacy_unknown', ('inspect_original',), ('original_shared_claim_unlinked',))
            binding = {'scope': row['scope'], 'owner': identity['model_owner'], 'operation_key': identity['model_operation_key']}
            model_path = 'games/' + context['game_id'] + '/model_calls/' + memory_calls.digest(binding) + '.json'
            raw_model = _peer(context, model_path + '.tmp') or _peer(context, model_path)
            if raw_model is None:
                return report('unlinked_legacy_unknown', ('inspect_original',), ('original_shared_claim_missing',))
            model = _json(raw_model); ModelAttempts._validate(model)
            item = model['attempts'][-1]
            if (model.get('binding') != binding or item['input_identity'].get('index_operation_id') != row['operation_id']
                    or item['input_identity'].get('index_version') != version):
                fail('MATERIAL_INDEX_SOURCE', '索引marker与shared原输入不同。')
            delivery = delivery_of(item.get('result') or {})['state']
            if item['phase'] != 'claimed' and delivery == 'completed':
                if not (item.get('result') or {}).get('producer_material'):
                    return report('missing_fixed_bytes', ('inspect_original',), ('completed_index_no_fixed_material',))
                return report('local_pending', ('inspect_original', 'validate_with_original_owner'), ('index_fixed_result_local_pending',))
            if item['phase'] != 'claimed' and delivery in ('not_sent', 'known_rejected'):
                return report('local_pending', ('inspect_original',), ('safe_local_attempt_cleanup_required',))
            return report('remote_unknown', ('inspect_original',), ('automatic_retry_blocked',))
        if row.get('status', 'committed') not in ('committed', 'not_committed'):
            fail('MATERIAL_INDEX_IDENTITY', '索引receipt状态无效。')
        return report('local_pending' if prepared or obj.source_path.endswith('.tmp') else 'settled')
    if obj.role == 'index_material_receipt':
        checksum = row.get('sha256'); body = dict(row); body.pop('sha256', None)
        material = storage._check_material(row.get('producer_material'))
        if (row.get('schema') != 'index-material-commit/1' or _digest(body) != checksum
                or row.get('new_sha256') != material['new_sha256'] or row.get('status') != 'committed'
                or row.get('operation_id') != material['operation_id'] or row.get('scope') != material['scope']
                or canonical_path != root + '.save-materials/' + _sha(row['operation_id'].encode('utf8')) + '.json'):
            fail('MATERIAL_INDEX_PROOF', '固定索引材料发布证明不符。')
        if not _shared_material(material, context):
            return report('missing_fixed_bytes', ('inspect_original',), ('completed_shared_claim_missing',))
        return report('local_pending' if prepared or obj.source_path.endswith('.tmp') else 'settled')
    if obj.role == 'index_handoff':
        original = base64.b64decode(row.get('original_attempt_b64', ''), validate=True)
        original_row = _json(original)
        integrity = dict(row); integrity.pop('handoff_sha256', None)
        if (row.get('schema') != 'index-remote-handoff/1' or _sha(_json_bytes(integrity)) != row.get('handoff_sha256')
                or _sha(original) != row.get('original_attempt_sha256') or row.get('model_outcome') != 'outcome_unknown'
                or original_row.get('operation_id') != row.get('operation_id') or original_row.get('scope') != row.get('scope')
                or original_row.get('index_version') != version or row.get('index_version') != version
                or not HASH.fullmatch(row.get('model_operation_id') or '')
                or canonical_path != root + '.save-handoffs/' + _sha(row['operation_id'].encode('utf8')) + '.json'):
            fail('MATERIAL_INDEX_HANDOFF', '原unknown交接原件不符。')
        return report('remote_unknown', ('inspect_original',), ('original_unknown_preserved',))
    if obj.role == 'index_completion':
        body = dict(row); checksum = body.pop('sha256', None)
        if (row.get('schema') != 'index-handoff-completion/1' or _sha(_json_bytes(body)) != checksum
                or canonical_path != root + '.save-handoffs/' + _sha(row['operation_id'].encode('utf8')) + '.json.completed'):
            fail('MATERIAL_INDEX_COMPLETION', '交接completion原件不符。')
        original = _peer(context, canonical_path.removesuffix('.completed'))
        if original is None:
            return report('missing_fixed_bytes', ('inspect_original',), ('original_handoff_missing',))
        prior = _json(original)
        if prior.get('handoff_sha256') != row.get('original_handoff_sha256') or row.get('old_model_outcome') != 'outcome_unknown':
            fail('MATERIAL_INDEX_COMPLETION', 'completion不能更换原unknown证明。')
        return report('local_pending', ('inspect_original', 'validate_with_original_owner'), ('completed_replacement_proof_validation_required',))
    fail('MATERIAL_OWNER_UNSUPPORTED', '未适配该索引对象角色。')


def _history_validate(obj, context):
    row = _json(obj.data)
    if obj.role == 'history_group':
        group = verify_group(row)
        if obj.source_path != 'history/groups/' + group['group_id'] + '.json' or obj.identity != {'group_id': group['group_id']}:
            fail('MATERIAL_HISTORY_IDENTITY', '历史组原件身份不符。')
    elif obj.role == 'history_receipt':
        rid = obj.identity.get('request_id')
        if (not isinstance(rid, str) or obj.source_path != 'history/requests/' + _sha(rid.encode('utf8')) + '.json'
                or not isinstance(row.get('response'), dict) or row['response'].get('request_id') != rid):
            fail('MATERIAL_HISTORY_IDENTITY', '历史导入回执身份不符。')
    else:
        fail('MATERIAL_OWNER_UNSUPPORTED', '未适配该历史对象角色。')
    return report()


def register_memory_owners(registry):
    registry.register(OwnerSpec('models', 'model-attempts-materials/1', frozenset(('model-attempts/1',)),
        frozenset(('model_journal',)), _model_validate))
    registry.register(OwnerSpec('memory_indexes', 'memory-index-materials/1', frozenset(('memory-index-owner/1',)),
        frozenset(('index_jsonl', 'index_pending', 'index_attempt', 'index_receipt', 'index_handoff', 'index_completion', 'index_material_receipt')), _index_validate))
    registry.register(OwnerSpec('memory_history', 'memory-history-materials/1', frozenset(('memory-history/1',)),
        frozenset(('history_group', 'history_receipt')), _history_validate))
    return registry


def _directory_names(path):
    try:
        path = _io_path(path)
        with save_archive._pin_directories(path):
            if not os.path.isdir(path):
                fail('MATERIAL_OWNER_PATH', '所有者容器不是普通目录。')
            return sorted(os.listdir(path))
    except FileNotFoundError:
        return []


def _inventory(host, selected_groups, selected_requests):
    """Exact owner namespace names; no recursive source-root walk or private discovery."""
    s = host.session
    game = 'games/' + s.game_id + '/'
    specs = []
    for name in _directory_names(s.model_attempts.root):
        if not MODEL_FILE.fullmatch(name):
            fail('MATERIAL_MODEL_FILE_UNSUPPORTED', 'model_calls存在未注册文件，需由原owner核对。')
        specs.append((game + 'model_calls/' + name, 'models', 'model_journal', 'model-attempts/1'))
    index_dir = Path(s.gdir.derived_dir) / 'memory_index'
    for name in _directory_names(index_dir):
        match = INDEX_FILE.fullmatch(name)
        if match:
            role = 'index_jsonl' if match[3] is None else {'attempt': 'index_attempt', 'pending': 'index_pending', 'receipt': 'index_receipt'}[match[3]]
            specs.append((game + 'derived/memory_index/' + name, 'memory_indexes', role, 'memory-index-owner/1'))
            continue
        folder = re.fullmatch(r'([a-f0-9]{16})\.jsonl\.save-(handoffs|materials)', name)
        if folder:
            for child in _directory_names(index_dir / name):
                if not PROOF_FILE.fullmatch(child) or folder[2] == 'materials' and '.completed' in child:
                    fail('MATERIAL_INDEX_FILE_UNSUPPORTED', '索引证明目录含未注册原件。')
                role = 'index_material_receipt' if folder[2] == 'materials' else 'index_completion' if '.completed' in child else 'index_handoff'
                specs.append((game + 'derived/memory_index/' + name + '/' + child, 'memory_indexes', role, 'memory-index-owner/1'))
            continue
        fail('MATERIAL_INDEX_FILE_UNSUPPORTED', '索引目录含未注册原件；本次未忽略它。')
    groups = set(selected_groups)
    for event in s.log.events:  # All original branches, not just the current effective view.
        if event.get('type') == PROCESS_STARTED:
            groups.add(event['payload']['group_id'])
    for gid in sorted(groups):
        if not re.fullmatch(r'hg-[a-f0-9]{64}', str(gid)):
            fail('MATERIAL_HISTORY_IDENTITY', '需要明确的历史组身份。')
        specs.append(('history/groups/' + gid + '.json', 'memory_history', 'history_group', 'memory-history/1'))
    for rid in sorted(set(selected_requests)):
        if not isinstance(rid, str) or not rid or len(rid) > 256:
            fail('MATERIAL_HISTORY_IDENTITY', '需要明确的历史导入请求身份。')
        specs.append(('history/requests/' + _sha(rid.encode('utf8')) + '.json', 'memory_history', 'history_receipt', 'memory-history/1'))
    return tuple(specs)


def memory_capture(host, *, selected_groups=(), selected_requests=()):
    """Return trusted source/lease callbacks; the caller adds other owner captures.

    Does not create a snapshot or modify an opened game. A supplies authority and
    runtime/symbol/resource capture separately before any catalog activation.
    """
    if not isinstance(selected_groups, tuple) or not isinstance(selected_requests, tuple):
        fail('MATERIAL_SELECTION', '历史资源须由服务端明确选择ID元组。')
    def produce(owner):
        s = host.session
        specs = [row for row in _inventory(host, selected_groups, selected_requests) if row[1] == owner]
        frozen = save_archive.freeze_files(_io_path(host.data_dir), [{'path': row[0], 'role': row[2]} for row in specs],
            limits=LIMITS)
        output = []
        for file, spec in zip(frozen, specs):
            scope = {'game_id': s.game_id}
            if owner == 'models':
                row = _json(file.data); scope = row['binding']['scope']
                match = MODEL_FILE.fullmatch(file.path.rsplit('/', 1)[-1])
                identity = {'operation_id': match[1], 'prepared': bool(match[2])}
            elif owner == 'memory_indexes':
                name = file.path.split('derived/memory_index/', 1)[1]
                identity = {'index_version': name[:16]}
                if file.role != 'index_jsonl':
                    scope = _json(file.data)['scope']
            elif file.role == 'history_group':
                identity = {'group_id': _json(file.data)['group_id']}
            else:
                identity = {'request_id': _json(file.data)['response']['request_id']}
            output.append(FrozenObject(owner, file.role, file.path, spec[3], copy.deepcopy(scope), identity, file.data))
        return tuple(output)

    @contextmanager
    def hold():
        with host.lock:
            if host.session is None or host.shutting_down or host.closing or getattr(host, 'model_recovering', False):
                fail('MATERIAL_ACTIVE_WORK', '请等待当前手札收尾后再捕获。')
            if host.narrator is not None and host.narrator.busy():
                fail('MATERIAL_ACTIVE_WORK', '叙述调用仍在运行，本次不捕获。')
            memory = host.memory
            with memory._lock:
                if memory.current is not None or memory._chaining or memory._queued:
                    fail('MATERIAL_ACTIVE_WORK', '记忆worker或队列仍能写入，本次不捕获。')
            with memory.embeddings._write_lock, ExitStack() as stack:
                base = os.path.abspath(host.session.gdir.dir)
                with memory.embeddings._lock:
                    indexes = sorted((idx for path, idx in memory.embeddings._indexes.items()
                        if os.path.commonpath((base, os.path.abspath(path))) == base), key=lambda idx: idx.path)
                for idx in indexes:
                    stack.enter_context(idx._lock)
                    if idx.storage.volatile is not None and not any(os.path.isfile(path) for path in
                            (idx.storage.pending_path, idx.storage.pending_path + '.tmp')):
                        fail('MATERIAL_VOLATILE_UNCAPTURED', '尚有仅RAM中的固定索引材料；保留当前进程并先只恢复本地保存。',
                            models_required=False)
                versions = sorted({row[0].split('derived/memory_index/', 1)[1][:16]
                    for row in _inventory(host, selected_groups, selected_requests) if row[1] == 'memory_indexes'})
                for version in versions:
                    stack.enter_context(path_lock(os.path.join(host.session.gdir.derived_dir, 'memory_index', version + '.jsonl')))
                yield

    def generation():
        s = host.session
        specs = _inventory(host, selected_groups, selected_requests)
        files = []
        for source, *_ in specs:
            path = Path(_io_path(host.data_dir)).joinpath(*source.split('/'))
            save_archive._ancestors(path.parent)
            info = save_archive._regular(path)
            files.append((source, info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns))
        return {'session_id': s.session_id, 'game_id': s.game_id, 'branch_id': s.branch_id,
            'revision': s.revision, 'last_seq': s.last_seq(), 'event_count': len(s.log.events), 'files': files}
    return ({owner: CaptureSource(lambda owner=owner: produce(owner)) for owner in ('models', 'memory_indexes', 'memory_history')},
            CaptureLease(hold, generation))
