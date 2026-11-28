"""Verified export:1 game archives and explicit migration materials.

The caller freezes an allowlist under the Host/resource-owner locks. This module
never discovers files, reads live settings, migrates IDs, or installs resources.
Restore validates the entire ZIP before creating an isolated data-root, then
publishes that root without replacing any existing destination.
"""
from contextlib import contextmanager
from dataclasses import dataclass
import copy
import ctypes
import hashlib
import io
import json
import os
from pathlib import Path
import re
import stat
import struct
import sys
import time
import unicodedata
import uuid
import zipfile
import zlib


CONTRACT = 'save-archive/1'
EXPORT_VERSION = 1
ROLES = {'game_meta', 'engine_state', 'events', 'snapshot', 'derived', 'blob', 'draft',
         'history_group', 'sidebar', 'profile', 'method_package', 'meaning_package', 'content', 'settings_refs'}
RESOURCE_ROLES = {'sidebar', 'profile', 'method_package', 'meaning_package', 'content', 'settings_refs'}
DEPENDENCY_KINDS = {'module', 'runtime', 'content', 'history_group', 'sidebar_session',
                    'profile', 'actor_card', 'method_package', 'meaning_package', 'key_reference'}
VERSION_KEYS = {'engine_version', 'api_contract', 'event_contract', 'narrator_contract', 'state_schema'}
ID_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$')
SHA_RE = re.compile(r'^[a-f0-9]{64}$')
FORBIDDEN_NAME = re.compile(r'(^|[-_.])(secrets?|credentials?|auth|(?:access|refresh|auth)[-_]?tokens?|password|private[-_]?key)([-_.]|$)', re.I)
AUTH_TOKEN_FILE = re.compile(r'^tokens?(?:$|\.(?:json|jsonl|bin|dat|pending|receipt)(?:[._-]|$))', re.I)
CREDENTIAL_KEYS = {'apikey', 'accesstoken', 'refreshtoken', 'clientsecret', 'password', 'privatekey', 'authorization'}
REPARSE = getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0x400)
WINDOWS_DEVICES = {'con', 'prn', 'aux', 'nul'} | {f'{p}{n}' for p in ('com', 'lpt') for n in range(1, 10)}


class ArchiveError(ValueError):
    def __init__(self, code, detail, **extra):
        super().__init__(detail)
        self.code, self.detail, self.extra = code, detail, extra

    def response(self):
        return {'ok': False, 'error': {'code': self.code, 'detail': self.detail, **copy.deepcopy(self.extra)}}


@dataclass(frozen=True)
class Limits:
    archive_bytes: int = 128 * 1024 * 1024
    total_bytes: int = 256 * 1024 * 1024
    file_bytes: int = 64 * 1024 * 1024
    manifest_bytes: int = 8 * 1024 * 1024
    files: int = 8192
    compression_ratio: int = 200


@dataclass(frozen=True)
class FrozenFile:
    path: str
    role: str
    data: bytes


@dataclass(frozen=True)
class VerifiedArchive:
    archive_sha256: str
    manifest_bytes: bytes
    files: tuple

    @property
    def manifest(self):
        return _json(self.manifest_bytes)


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('utf-8')


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def _fail(code, detail, **extra):
    raise ArchiveError(code, detail, **extra)


def _json(data):
    def pairs(rows):
        result = {}
        for key, value in rows:
            if key in result:
                _fail('ARCHIVE_SCHEMA', 'JSON contains duplicate keys')
            result[key] = value
        return result
    try:
        return json.loads(data.decode('utf-8'), object_pairs_hook=pairs,
                          parse_constant=lambda value: _fail('ARCHIVE_SCHEMA', 'Non-finite JSON number'))
    except ArchiveError:
        raise
    except (UnicodeError, ValueError, TypeError, RecursionError) as exc:
        _fail('ARCHIVE_SCHEMA', 'Invalid complete UTF-8 JSON', reason=type(exc).__name__)


def _id(value):
    if not isinstance(value, str) or not ID_RE.fullmatch(value) or value.lower().split('.')[0] in WINDOWS_DEVICES:
        _fail('ARCHIVE_SCHEMA', 'Invalid stable identifier')
    return value


def _path(value):
    if (not isinstance(value, str) or not value or len(value) > 240 or '\\' in value
            or '\x00' in value or value != unicodedata.normalize('NFC', value)):
        _fail('ARCHIVE_PATH', 'Archive paths must be canonical relative POSIX paths')
    parts = value.split('/')
    for part in parts:
        if (not part or part in ('.', '..') or len(part) > 128 or ':' in part
                or part.endswith(('.', ' ')) or any(ord(c) < 32 for c in part)
                or part.split('.')[0].casefold() in WINDOWS_DEVICES):
            _fail('ARCHIVE_PATH', 'Unsafe or ambiguous archive path', path=value)
    return value


def _credential_guard(path, value=None):
    parts = path.split('/')
    for index, component in enumerate(parts):
        # Logical game/resource IDs are identities, not authentication filenames.
        if index < len(parts) - 1 and ((index == 1 and parts[0] == 'games')
                                     or (index == 2 and parts[0] == 'attachments')):
            continue
        if (component.startswith('.') or (component.casefold().startswith('settings') and component != 'settings_refs')
                or FORBIDDEN_NAME.search(component) or AUTH_TOKEN_FILE.search(component)):
            _fail('ARCHIVE_CREDENTIAL', 'Credentials and their local pending/receipt files are excluded', path=path)
    def visit(node):
        if isinstance(node, dict):
            for key, child in node.items():
                normalized = re.sub(r'[-_\s]', '', str(key)).casefold()
                if normalized in CREDENTIAL_KEYS and child not in (None, '', {}, []):
                    _fail('ARCHIVE_CREDENTIAL', 'Credential values cannot be archived', path=path)
                visit(child)
        elif isinstance(node, list):
            for child in node:
                visit(child)
        elif isinstance(node, str) and re.search(r'-----BEGIN (?:[A-Z ]+ )?PRIVATE KEY-----', node):
            _fail('ARCHIVE_CREDENTIAL', 'Private key material cannot be archived', path=path)
    try:
        visit(value)
    except RecursionError:
        _fail('ARCHIVE_SCHEMA', 'JSON nesting exceeds the supported limit')


def _allowed(path, role, game_id, kind):
    _path(path)
    _credential_guard(path)
    if role not in ROLES:
        _fail('ARCHIVE_ROLE', 'File role is not on the export allowlist', path=path)
    prefix = f'games/{game_id}/'
    relative = path[len(prefix):] if path.startswith(prefix) else None
    exact = {'game_meta': 'game.json', 'engine_state': 'engine_state.json', 'events': 'events.jsonl'}
    if role in exact:
        allowed = relative == exact[role]
    elif role in ('snapshot', 'derived', 'blob', 'draft'):
        folder = {'snapshot': 'snapshots/', 'derived': 'derived/', 'blob': 'blobs/', 'draft': 'drafts/'}[role]
        allowed = relative is not None and relative.startswith(folder) and len(relative) > len(folder)
        if role in ('snapshot', 'derived', 'draft'):
            allowed = allowed and relative.endswith(('.json', '.jsonl'))
    elif role == 'history_group':
        allowed = bool(re.fullmatch(r'history/groups/hg-[a-f0-9]{64}\.json', path))
    else:
        allowed = kind == 'migration' and path.startswith(f'attachments/{role}/')
    if not allowed or any(part in ('lock', 'commit_pending.json') or part.endswith(('.tmp', '.bak')) for part in path.split('/')):
        _fail('ARCHIVE_ROLE', 'Path does not match its explicit role or contains transient save files', path=path)


def _regular(path):
    info = os.lstat(path)
    if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & REPARSE:
        _fail('ARCHIVE_LINK', 'Symbolic links and reparse points are excluded', path=str(path))
    return info


def _ancestors(path):
    path = Path(os.path.abspath(path))
    for component in list(reversed(path.parents)) + [path]:
        info = _regular(component)
        if not stat.S_ISDIR(info.st_mode):
            _fail('ARCHIVE_PATH', 'Expected an existing plain directory', path=str(component))
    return path


@contextmanager
def _pin_directories(path):
    """On Windows deny ancestor deletion while preserving child-file writes."""
    path = _ancestors(path)
    handles = []
    if sys.platform == 'win32':
        from ctypes import wintypes
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
            wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
        kernel.CreateFileW.restype = wintypes.HANDLE
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        try:
            for component in list(reversed(path.parents)) + [path]:
                handle = kernel.CreateFileW(str(component), 0x80, 3, None, 3, 0x02200000, None)
                if handle == ctypes.c_void_p(-1).value:
                    raise ctypes.WinError(ctypes.get_last_error())
                handles.append(handle)
                _regular(component)
            yield path
        finally:
            for handle in reversed(handles):
                kernel.CloseHandle(handle)
    else:
        yield path


def freeze_files(root, specs, *, limits=Limits()):
    """Read only explicit {path, role} entries; the caller holds Host/resource locks.

    Specs contain data-root-relative paths. They cannot rename a credential file
    into an attachment. No directory walk or wildcard expansion is performed.
    """
    if not isinstance(specs, (list, tuple)) or len(specs) > limits.files:
        _fail('ARCHIVE_SIZE', 'Explicit file allowlist exceeds the file limit')
    frozen, seen, total = [], set(), 0
    with _pin_directories(root) as root:
        for spec in specs:
            if not isinstance(spec, dict) or set(spec) != {'path', 'role'}:
                _fail('ARCHIVE_SCHEMA', 'Each frozen file needs exactly path and role')
            name = _path(spec['path'])
            _credential_guard(name)
            if spec['role'] == 'game_meta':
                pending = root.joinpath(*name.split('/')).parent / 'commit_pending.json'
                if os.path.lexists(pending):
                    _fail('ARCHIVE_SAVE_PENDING', 'Finish the original local commit before freezing an archive',
                          next='recover_authoritative_save_locally', models_required=False)
            key = name.casefold()
            if key in seen:
                _fail('ARCHIVE_PATH_COLLISION', 'Duplicate or case-colliding source path', path=name)
            seen.add(key)
            path = root.joinpath(*name.split('/'))
            with _pin_directories(path.parent):
                info = _regular(path)
                if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                    _fail('ARCHIVE_LINK', 'Only plain, single-link source files are allowed', path=name)
                if info.st_size > limits.file_bytes:
                    _fail('ARCHIVE_SIZE', 'Source file exceeds size limit', path=name)
                flags = os.O_RDONLY | getattr(os, 'O_BINARY', 0) | getattr(os, 'O_NOFOLLOW', 0)
                fd = os.open(path, flags)
                with os.fdopen(fd, 'rb') as stream:
                    opened = os.fstat(stream.fileno())
                    if (opened.st_ino, opened.st_dev) != (info.st_ino, info.st_dev) or opened.st_nlink != 1:
                        _fail('ARCHIVE_SOURCE_CHANGED', 'Source identity changed during freeze', path=name)
                    data = stream.read(limits.file_bytes + 1)
                    after = os.fstat(stream.fileno())
                current = _regular(path)
                if (len(data) != info.st_size or len(data) > limits.file_bytes
                        or (after.st_size, after.st_mtime_ns, current.st_ino) != (info.st_size, info.st_mtime_ns, info.st_ino)):
                    _fail('ARCHIVE_SOURCE_CHANGED', 'Source changed during freeze', path=name)
            total += len(data)
            if total > limits.total_bytes:
                _fail('ARCHIVE_SIZE', 'Frozen total exceeds size limit')
            frozen.append(FrozenFile(name, spec['role'], data))
    return tuple(frozen)


def _versions(raw):
    if not isinstance(raw, dict) or set(raw) != VERSION_KEYS:
        _fail('ARCHIVE_VERSION', 'An explicit complete version tuple is required')
    if type(raw['state_schema']) is not int or raw['state_schema'] < 1:
        _fail('ARCHIVE_VERSION', 'Invalid state schema version')
    if any(not isinstance(raw[key], str) or not raw[key] or len(raw[key]) > 128 for key in VERSION_KEYS - {'state_schema'}):
        _fail('ARCHIVE_VERSION', 'Invalid contract or engine version')
    return copy.deepcopy(raw)


def _dependency(raw):
    allowed = {'kind', 'id', 'version', 'sha256', 'purpose', 'files'}
    if (not isinstance(raw, dict) or set(raw) - allowed or raw.get('kind') not in DEPENDENCY_KINDS
            or not isinstance(raw.get('id'), str) or not raw['id']
            or not isinstance(raw.get('version'), str) or not raw['version']
            or raw.get('purpose') not in ('play', 'source_lookup', 'optional')
            or (raw.get('sha256') is not None and not SHA_RE.fullmatch(str(raw['sha256'])))):
        _fail('ARCHIVE_DEPENDENCY', 'Invalid typed resource dependency')
    files = raw.get('files', [])
    if not isinstance(files, list) or any(not isinstance(path, str) for path in files) or len(files) != len(set(files)):
        _fail('ARCHIVE_DEPENDENCY', 'Resource files must be an explicit unique list')
    return {**copy.deepcopy(raw), 'sha256': raw.get('sha256'), 'files': [_path(path) for path in files]}


def _merge_dependency(by_identity, raw):
    """Combine declarations and source requirements without weakening either."""
    row = _dependency(raw)
    key = tuple(row[name] for name in ('kind', 'id', 'version'))
    previous = by_identity.get(key)
    if previous is None:
        by_identity[key] = row
        return
    digests = {value for value in (previous['sha256'], row['sha256']) if value is not None}
    if len(digests) > 1:
        _fail('ARCHIVE_DEPENDENCY_CONFLICT', 'The same resource identity has conflicting SHA256 requirements',
              resource={name: row[name] for name in ('kind', 'id', 'version')}, sha256s=sorted(digests))
    previous['sha256'] = previous['sha256'] or row['sha256']
    strength = {'optional': 0, 'source_lookup': 1, 'play': 2}
    if strength[row['purpose']] > strength[previous['purpose']]:
        previous['purpose'] = row['purpose']
    previous['files'] = list(dict.fromkeys(previous['files'] + row['files']))


def _group(group):
    if not isinstance(group, dict) or group.get('contract') != 'memory-history/1':
        _fail('ARCHIVE_IDENTITY', 'Unknown inherited history group contract')
    core = {key: group[key] for key in ('contract', 'label', 'system', 'group_key', 'pages') if key in group}
    if 'pages' not in core or group.get('group_id') != 'hg-' + sha256(canonical(core)):
        _fail('ARCHIVE_IDENTITY', 'Inherited history group hash does not match')
    return group['group_id']


def _inventory(files, game_id, kind, frozen, versions):
    by_path = {file.path: file for file in files}
    base = f'games/{game_id}/'
    required = {'game_meta': base + 'game.json', 'engine_state': base + 'engine_state.json', 'events': base + 'events.jsonl'}
    for role, path in required.items():
        if path not in by_path or by_path[path].role != role:
            _fail('ARCHIVE_INCOMPLETE', 'Game metadata, engine state and event log are required', missing=path)
    parsed = {}
    for file in files:
        _allowed(file.path, file.role, game_id, kind)
        if file.path.endswith('.json'):
            parsed[file.path] = _json(file.data)
            _credential_guard(file.path, parsed[file.path])
        elif file.path.endswith('.jsonl'):
            if file.data and not file.data.endswith(b'\n'):
                _fail('ARCHIVE_TRUNCATED', 'JSONL must end at a complete frozen line', path=file.path)
            parsed[file.path] = [_json(line) for line in file.data.splitlines() if line.strip()]
            _credential_guard(file.path, parsed[file.path])
        elif b'PRIVATE KEY-----' in file.data:
            _fail('ARCHIVE_CREDENTIAL', 'Private key material is excluded', path=file.path)
        if file.role == 'settings_refs':
            refs = parsed.get(file.path)
            if not isinstance(refs, dict) or set(refs) - {'providers', 'roles'}:
                _fail('ARCHIVE_CREDENTIAL', 'Only cleaned provider and purpose references may be selected')
            providers = refs.get('providers') or []
            if not isinstance(providers, list) or any(not isinstance(p, dict) or set(p) - {'id', 'kind', 'base_url', 'key_ref'} for p in providers):
                _fail('ARCHIVE_CREDENTIAL', 'Provider references contain unsupported settings')
            for provider in providers:
                key = provider.get('key_ref')
                if key is not None and (not isinstance(key, dict) or set(key) - {'store', 'name'}
                                        or not isinstance(key.get('name'), str)):
                    _fail('ARCHIVE_CREDENTIAL', 'Only key reference names may be selected')
            roles = refs.get('roles') or {}
            if not isinstance(roles, dict) or any(not isinstance(row, dict) or set(row) - {'provider', 'model'} for row in roles.values()):
                _fail('ARCHIVE_CREDENTIAL', 'Only purpose-to-provider/model references may be selected')
    meta, state, events = (parsed[required[key]] for key in ('game_meta', 'engine_state', 'events'))
    if not isinstance(meta, dict) or not isinstance(state, dict) or not isinstance(events, list):
        _fail('ARCHIVE_SCHEMA', 'Invalid core save shapes')
    if (meta.get('game_id') != game_id or meta.get('state_schema') != versions['state_schema']
            or (state.get('meta') or {}).get('schema') != versions['state_schema']):
        _fail('ARCHIVE_IDENTITY', 'Game identity or engine state schema differs from the frozen manifest')
    branches = meta.get('branches')
    if not isinstance(branches, dict) or not branches or meta.get('branch_id') not in branches:
        _fail('ARCHIVE_IDENTITY', 'Current branch is missing from the branch table')
    for branch, row in branches.items():
        _id(branch)
        if not isinstance(row, dict) or row.get('parent') not in (None, *branches):
            _fail('ARCHIVE_IDENTITY', 'Invalid branch parent')
        if row.get('parent') is not None and (type(row.get('fork_seq')) is not int or row['fork_seq'] < 0):
            _fail('ARCHIVE_IDENTITY', 'Child branch needs an explicit fork sequence')
    checked = set()
    for branch in branches:
        seen, node = set(), branch
        while node is not None and node not in checked:
            if node in seen:
                _fail('ARCHIVE_IDENTITY', 'Branch ancestry contains a cycle')
            seen.add(node)
            row_at = branches[node]
            node = row_at.get('parent')
        checked.update(seen)
    event_ids, event_rows, branch_seqs, symbols, pages, groups, runtime_pins = set(), [], {}, [], [], set(), []
    for event in events:
        if (not isinstance(event, dict) or event.get('v') != 1 or type(event.get('payload_v')) is not int
                or event['payload_v'] < 1 or event.get('game_id') != game_id or event.get('branch_id') not in branches
                or not isinstance(event.get('event_id'), str) or not event['event_id'] or event['event_id'] in event_ids
                or type(event.get('seq')) is not int or event['seq'] <= branch_seqs.get(event['branch_id'], -1)
                or not isinstance(event.get('type'), str) or not isinstance(event.get('payload'), dict)):
            _fail('ARCHIVE_IDENTITY', 'Event identity, branch sequence or envelope is invalid')
        event_ids.add(event['event_id'])
        branch_seqs[event['branch_id']] = event['seq']
        event_rows.append({key: event[key] for key in ('event_id', 'branch_id', 'seq', 'type', 'payload_v')})
    snapshots = []
    for file in files:
        if file.role == 'snapshot':
            snap = parsed.get(file.path)
            if (not isinstance(snap, dict) or snap.get('branch_id') not in branches or type(snap.get('seq')) is not int
                    or snap.get('snapshot_id') != f"{snap['branch_id']}@{snap['seq']}"
                    or file.path != base + 'snapshots/' + snap['snapshot_id'] + '.json'
                    or ((snap.get('state') or {}).get('meta') or {}).get('schema') != versions['state_schema']):
                _fail('ARCHIVE_IDENTITY', 'Snapshot identity or schema mismatch', path=file.path)
            snapshots.append({key: snap.get(key) for key in ('snapshot_id', 'branch_id', 'seq', 'engine_revision')})
        if file.role == 'history_group':
            group = parsed.get(file.path)
            if file.path != 'history/groups/' + _group(group) + '.json':
                _fail('ARCHIVE_IDENTITY', 'History attachment identity mismatch')
    snapshot_ids = {row['snapshot_id'] for row in snapshots}
    if any(row.get('snapshot_id') and row['snapshot_id'] not in snapshot_ids for row in branches.values()):
        _fail('ARCHIVE_INCOMPLETE', 'A branch references a missing snapshot')
    if not isinstance(frozen, dict) or set(frozen) != {'branch_id', 'last_seq', 'revision', 'snapshot_id'}:
        _fail('ARCHIVE_SCHEMA', 'Explicit frozen Host boundary is required')
    snap = next((row for row in snapshots if row['snapshot_id'] == frozen['snapshot_id']), None)
    if (frozen['branch_id'] != meta['branch_id'] or frozen['last_seq'] != meta.get('last_seq')
            or frozen['revision'] != meta.get('revision') or snap is None
            or snap['branch_id'] != frozen['branch_id'] or snap['seq'] != frozen['last_seq']
            or snap['engine_revision'] != frozen['revision']
            or (state.get('meta') or {}).get('host_revision') != frozen['revision']):
        _fail('ARCHIVE_SOURCE_CHANGED', 'Snapshot, event boundary, metadata and state are not the same freeze')
    caps, branch, cap = {}, meta['branch_id'], None
    while branch is not None:
        caps[branch] = cap
        row = branches[branch]
        fork = row.get('fork_seq')
        cap = fork if cap is None else (min(cap, fork) if fork is not None else cap)
        branch = row.get('parent')
    current_seqs = [e['seq'] for e in events if e['branch_id'] in caps and (caps[e['branch_id']] is None or e['seq'] <= caps[e['branch_id']])]
    if frozen['last_seq'] != max(current_seqs, default=0):
        _fail('ARCHIVE_SOURCE_CHANGED', 'Frozen sequence does not match the selected branch lineage')
    frozen_state = parsed[base + 'snapshots/' + frozen['snapshot_id'] + '.json']['state']
    if canonical(frozen_state) != canonical(state):
        _fail('ARCHIVE_SOURCE_CHANGED', 'Engine state and the explicit export snapshot are different')
    for event in events:
        payload = event['payload']
        refs = list(payload.get('source_event_ids') or [])
        if event['type'] == 'record.voided':
            refs += list(payload.get('target_ids') or []) + list(payload.get('cascade') or [])
        if event.get('causation_id'):
            refs.append(event['causation_id'])
        source = payload.get('source')
        if isinstance(source, dict) and source.get('type') == 'symbol.imported' and source.get('event_id'):
            refs.append(source['event_id'])
        if any(ref not in event_ids for ref in refs):
            _fail('ARCHIVE_INCOMPLETE', 'An event references a missing source', event_id=event['event_id'])
        if event['type'] == 'memory.page_written':
            pages.append({'page_id': payload.get('page_id'), 'event_id': event['event_id'],
                          'source_event_ids': copy.deepcopy(payload.get('source_event_ids') or [])})
        elif event['type'] == 'memory.history_selected':
            selected = [_group(group) for group in payload.get('groups') or []]
            receipt = payload.get('receipt') or {}
            if (sorted(selected) != sorted(receipt.get('group_ids') or [])
                    or payload.get('binding') != sha256(canonical(sorted(selected)))
                    or receipt.get('selection_event_id') != event['event_id']
                    or (receipt.get('scope') or {}).get('game_id') != game_id
                    or (receipt.get('scope') or {}).get('branch_id') != event['branch_id']):
                _fail('ARCHIVE_IDENTITY', 'Selected history IDs differ from the frozen group snapshots')
            groups.update(selected)
        elif event['type'] == 'symbol.imported':
            symbols.append({'event_id': event['event_id'], **{key: copy.deepcopy(payload.get(key)) for key in
                ('sidebar_session_id', 'draw_id', 'subject', 'reading', 'subject_identity', 'subject_binding')}})
    for engine in [state] + [parsed[file.path]['state'] for file in files if file.role == 'snapshot']:
        runtime = engine.get('combat_runtime')
        if isinstance(runtime, dict):
            pin = {key: copy.deepcopy(runtime.get(key)) for key in ('format_version', 'runtime_version', 'content_pin')}
            if not pin['runtime_version'] or not pin['content_pin']:
                _fail('ARCHIVE_IDENTITY', 'Runtime state is missing its immutable version or content pin')
            if pin not in runtime_pins:
                runtime_pins.append(pin)
    return {'game_id': game_id, 'module_id': meta.get('module_id'), 'branch_id': meta['branch_id'],
            'branches': copy.deepcopy(branches), 'events': event_rows, 'snapshots': snapshots,
            'memory_pages': pages, 'history_group_ids': sorted(groups), 'symbols': symbols, 'runtime_pins': runtime_pins}


def _manifest(files, context, limits):
    required = {'kind', 'game_id', 'app_version', 'versions', 'exported_at', 'frozen', 'dependencies', 'save_state'}
    if not isinstance(context, dict) or set(context) != required or context.get('kind') not in ('game', 'migration'):
        _fail('ARCHIVE_SCHEMA', 'An explicit frozen archive context is required')
    save_state = context['save_state']
    if (not isinstance(save_state, dict) or set(save_state) != {'authoritative', 'index'}
            or save_state['authoritative'] not in ('committed', 'pending', 'unknown')
            or save_state['index'] not in ('settled', 'pending', 'unknown')):
        _fail('ARCHIVE_SCHEMA', 'Only typed authoritative/index save states are accepted')
    if save_state != {'authoritative': 'committed', 'index': 'settled'}:
        next_step = ('recover_authoritative_save_locally' if save_state['authoritative'] != 'committed' else
                     ('review_unknown_index_attempt_no_automatic_retry' if save_state['index'] == 'unknown' else 'recover_paid_index_bytes_locally'))
        _fail('ARCHIVE_SAVE_PENDING', 'Resolve pending local save bytes before export',
              state=copy.deepcopy(save_state), next=next_step, models_required=False)
    game_id = _id(context['game_id'])
    versions = _versions(context['versions'])
    for key in ('app_version', 'exported_at'):
        if not isinstance(context[key], str) or not context[key] or len(context[key]) > 128:
            _fail('ARCHIVE_SCHEMA', 'Explicit application version and export time are required')
    if not isinstance(files, (tuple, list)) or len(files) > limits.files:
        _fail('ARCHIVE_SIZE', 'Frozen file count exceeds the configured limit')
    seen, total, rows = set(), 0, []
    for file in files:
        if not isinstance(file, FrozenFile) or not isinstance(file.data, bytes):
            _fail('ARCHIVE_SCHEMA', 'Archive input must already be frozen bytes')
        name = _path(file.path)
        if name.casefold() in seen:
            _fail('ARCHIVE_PATH_COLLISION', 'Duplicate or case-colliding archive files', path=name)
        seen.add(name.casefold())
        total += len(file.data)
        if len(file.data) > limits.file_bytes or total > limits.total_bytes:
            _fail('ARCHIVE_SIZE', 'Frozen file bytes exceed configured limits', path=name)
        rows.append({'path': name, 'role': file.role, 'size': len(file.data), 'sha256': sha256(file.data)})
    files = tuple(sorted(files, key=lambda file: file.path))
    rows.sort(key=lambda row: row['path'])
    identity = _inventory(files, game_id, context['kind'], context['frozen'], versions)
    raw_deps = context['dependencies']
    if not isinstance(raw_deps, list):
        _fail('ARCHIVE_DEPENDENCY', 'Dependencies must be an explicit typed list')
    by_identity = {}
    for row in raw_deps:
        _merge_dependency(by_identity, row)
    if not any(row['kind'] == 'module' and row['id'] == identity['module_id'] and row['purpose'] == 'play'
               and row['sha256'] for row in by_identity.values()):
        _fail('ARCHIVE_DEPENDENCY', 'The selected module needs a pinned play dependency')
    def add(kind, id_, version, digest, purpose):
        _merge_dependency(by_identity, {'kind': kind, 'id': id_, 'version': version, 'sha256': digest, 'purpose': purpose})
    sidebar_ids = sorted({row['sidebar_session_id'] for row in identity['symbols'] if row.get('sidebar_session_id')})
    for sid in sidebar_ids:
        add('sidebar_session', sid, 'spirit/1', None, 'source_lookup')
    for symbol in identity['symbols']:
        binding = symbol.get('subject_binding') or {}
        if binding.get('card_sha256'):
            add('actor_card', binding.get('actor_ref'), binding.get('schema'), binding['card_sha256'], 'play')
    for pin in identity['runtime_pins']:
        content_sha = str(pin['content_pin']).removeprefix('sha256:')
        if not SHA_RE.fullmatch(content_sha):
            _fail('ARCHIVE_IDENTITY', 'Runtime content pin must be a complete SHA256')
        add('runtime', 'combat-runtime', pin['runtime_version'], content_sha, 'play')
    for file in files:
        if file.role == 'settings_refs':
            refs = _json(file.data)
            for provider in refs.get('providers') or []:
                key = (provider.get('key_ref') or {}).get('name')
                if key:
                    add('key_reference', key, 'local-key-reference/1', None, 'source_lookup')
    by_path = {file.path: file for file in files}
    deps, owners = list(by_identity.values()), {}
    for dep in deps:
        key = (dep['kind'], dep['id'], dep['version'], dep['sha256'])
        for path in dep['files']:
            if path not in by_path or path in owners:
                _fail('ARCHIVE_DEPENDENCY', 'Embedded resources must name present, uniquely owned files', path=path)
            file = by_path[path]
            expected_role = {'sidebar_session': 'sidebar', 'key_reference': 'settings_refs'}.get(dep['kind'], dep['kind'])
            if file.role != expected_role:
                _fail('ARCHIVE_DEPENDENCY', 'Embedded resource kind and file role differ', path=path)
            owners[path] = key
    if any(file.role in RESOURCE_ROLES and file.path not in owners for file in files):
        _fail('ARCHIVE_DEPENDENCY', 'Every selected resource file needs a typed dependency owner')
    deps.sort(key=lambda row: (row['kind'], row['id'], row['version'], row['sha256'] or ''))
    manifest = {'export': EXPORT_VERSION, 'archive_contract': CONTRACT, 'layout': 'data-root/1', 'kind': context['kind'],
                'app_version': context['app_version'], 'api_contract': versions['api_contract'],
                'event_contract': versions['event_contract'], 'narrator_contract': versions['narrator_contract'],
                'state_schema': versions['state_schema'], 'module_id': identity['module_id'], 'game_id': game_id,
                'exported_at': context['exported_at'], 'versions': versions, 'frozen': copy.deepcopy(context['frozen']),
                'save_state': copy.deepcopy(context['save_state']), 'referenced_sidebar_sessions': sidebar_ids,
                'files': rows, 'identity': identity, 'dependencies': deps}
    _credential_guard('manifest.json', manifest)
    manifest['manifest_sha256'] = sha256(canonical(manifest))
    if len(canonical(manifest)) > limits.manifest_bytes:
        _fail('ARCHIVE_SIZE', 'Manifest exceeds configured size limit')
    return manifest


def build_archive(files, context, *, limits=Limits()):
    """Build export:1 from frozen bytes. No live reads, model calls or file writes."""
    context = _json(canonical(context))
    manifest = _manifest(files, context, limits)
    payloads = [('manifest.json', canonical(manifest))] + [(file.path, file.data) for file in sorted(files, key=lambda file: file.path)]
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, 'w', allowZip64=False) as archive:
        for name, data in payloads:
            info = zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
            info.create_system = 3
            info.external_attr = (stat.S_IFREG | 0o600) << 16
            compressed = zlib.compress(data)
            info.compress_type = (zipfile.ZIP_DEFLATED if len(data) <= max(1, len(compressed) - 6) * limits.compression_ratio
                                  else zipfile.ZIP_STORED)
            archive.writestr(info, data)
    blob = stream.getvalue()
    verify_archive(blob, limits=limits)
    return blob


def _zip_entries(blob, limits):
    if not isinstance(blob, bytes) or len(blob) > limits.archive_bytes or len(blob) < 22:
        _fail('ARCHIVE_SIZE', 'Archive bytes are absent, truncated or exceed the configured limit')
    try:
        end = struct.unpack('<4s4H2LH', blob[-22:])
        if (end[0] != b'PK\x05\x06' or end[1] != 0 or end[2] != 0 or end[3] != end[4]
                or end[7] != 0 or end[5] + end[6] != len(blob) - 22):
            _fail('ARCHIVE_CONTAINER', 'Expected a complete single-disk ZIP without extra trailing bytes')
        archive = zipfile.ZipFile(io.BytesIO(blob), 'r')
        entries = archive.infolist()
        if len(entries) != end[4] or len(entries) > limits.files + 1:
            _fail('ARCHIVE_SIZE', 'ZIP file count exceeds the configured limit')
        names, total, position = set(), 0, 0
        for entry in sorted(entries, key=lambda item: item.header_offset):
            name = _path(entry.orig_filename)
            if name != entry.filename:
                _fail('ARCHIVE_PATH', 'ZIP filename normalization would change its identity')
            key = name.casefold()
            if key in names:
                _fail('ARCHIVE_PATH_COLLISION', 'ZIP contains duplicate or case-colliding paths', path=name)
            names.add(key)
            mode = entry.external_attr >> 16
            if (entry.is_dir() or stat.S_IFMT(mode) not in (0, stat.S_IFREG)
                    or (entry.external_attr & 0xffff) & (REPARSE | 0x10)):
                _fail('ARCHIVE_LINK', 'ZIP links, directories and reparse entries are excluded', path=name)
            if (entry.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)
                    or entry.flag_bits & ~0x800 or entry.extra or entry.comment or entry.header_offset != position):
                _fail('ARCHIVE_CONTAINER', 'Unsupported ZIP flags, extra fields, methods or non-file bytes')
            maximum = limits.manifest_bytes if name == 'manifest.json' else limits.file_bytes
            total += entry.file_size
            if (entry.file_size > maximum or total > limits.total_bytes + limits.manifest_bytes
                    or entry.file_size > max(1, entry.compress_size) * limits.compression_ratio):
                _fail('ARCHIVE_SIZE', 'ZIP inflated size or compression ratio exceeds the configured limit', path=name)
            local = struct.unpack('<4s5H3L2H', blob[position:position + 30])
            if (local[0] != b'PK\x03\x04' or local[2] != entry.flag_bits or local[3] != entry.compress_type
                    or local[6] != entry.CRC or local[7] != entry.compress_size or local[8] != entry.file_size or local[10] != 0):
                _fail('ARCHIVE_CONTAINER', 'Local and central ZIP headers differ')
            raw_name = blob[position + 30:position + 30 + local[9]]
            codec = 'utf-8' if entry.flag_bits & 0x800 else 'cp437'
            if raw_name.decode(codec) != name:
                _fail('ARCHIVE_CONTAINER', 'Local ZIP filename differs from the manifest path')
            position += 30 + local[9] + entry.compress_size
        if position != end[6]:
            _fail('ARCHIVE_CONTAINER', 'ZIP has unvalidated gaps or payload bytes')
        if 'manifest.json' not in names:
            _fail('ARCHIVE_SCHEMA', 'ZIP is missing its root manifest')
        return archive, entries
    except ArchiveError:
        raise
    except (zipfile.BadZipFile, UnicodeError, ValueError, struct.error, OverflowError) as exc:
        _fail('ARCHIVE_CONTAINER', 'Invalid or truncated ZIP structure', reason=type(exc).__name__)


def verify_archive(blob, *, limits=Limits()):
    """Read/validate every byte and reference before any restore filesystem mutation."""
    archive, entries = _zip_entries(blob, limits)
    try:
        data = {}
        for entry in entries:
            maximum = limits.manifest_bytes if entry.filename == 'manifest.json' else limits.file_bytes
            name_length = struct.unpack_from('<H', blob, entry.header_offset + 26)[0]
            start = entry.header_offset + 30 + name_length
            compressed = blob[start:start + entry.compress_size]
            if entry.compress_type == zipfile.ZIP_STORED:
                value = compressed
            else:
                decoder = zlib.decompressobj(-15)
                value = decoder.decompress(compressed, min(maximum, entry.file_size) + 1)
                if len(value) > entry.file_size:
                    _fail('ARCHIVE_SIZE', 'Deflate output exceeds its bounded declared size')
                if not decoder.eof or decoder.unused_data or decoder.unconsumed_tail:
                    _fail('ARCHIVE_CONTAINER', 'Deflate stream is truncated or leaves unvalidated input bytes')
            if len(value) != entry.file_size or len(value) > maximum:
                _fail('ARCHIVE_SIZE', 'Inflated ZIP file differs from its declared bounded size')
            if zlib.crc32(value) & 0xffffffff != entry.CRC:
                _fail('ARCHIVE_HASH', 'ZIP payload CRC differs from its complete frozen bytes')
            data[entry.filename] = value
        manifest = _json(data.pop('manifest.json'))
        if not isinstance(manifest, dict):
            _fail('ARCHIVE_SCHEMA', 'Root manifest must be an object')
        if manifest.get('export') == 1 and 'archive_contract' not in manifest:
            _fail('ARCHIVE_LEGACY_UNVERIFIED', 'This export:1 predates per-file integrity checks; retain the original and re-export with its original app',
                  preview_only=True, original_game_id=manifest.get('game_id'))
        if manifest.get('export') != EXPORT_VERSION or manifest.get('archive_contract') != CONTRACT:
            _fail('ARCHIVE_VERSION', 'Unknown export or archive contract version')
        rows = manifest.get('files')
        if not isinstance(rows, list) or len(rows) != len(data):
            _fail('ARCHIVE_INCOMPLETE', 'ZIP and manifest file sets differ')
        files = []
        for row in rows:
            if (not isinstance(row, dict) or set(row) != {'path', 'role', 'size', 'sha256'}
                    or row.get('path') not in data or type(row.get('size')) is not int
                    or not SHA_RE.fullmatch(str(row.get('sha256') or ''))):
                _fail('ARCHIVE_SCHEMA', 'Invalid file integrity row')
            value = data[row['path']]
            if len(value) != row['size'] or sha256(value) != row['sha256']:
                _fail('ARCHIVE_HASH', 'File size/hash does not match its frozen manifest', path=row['path'])
            files.append(FrozenFile(row['path'], row['role'], value))
        context = {key: copy.deepcopy(manifest.get(key)) for key in
                   ('kind', 'game_id', 'app_version', 'versions', 'exported_at', 'frozen', 'dependencies', 'save_state')}
        expected = _manifest(tuple(files), context, limits)
        if canonical(manifest) != canonical(expected):
            _fail('ARCHIVE_IDENTITY', 'Manifest identity, reference inventory or version fields do not match the saved bytes')
        return VerifiedArchive(sha256(blob), canonical(manifest), tuple(files))
    except ArchiveError:
        raise
    except (zipfile.BadZipFile, RuntimeError, OSError, zlib.error, KeyError, TypeError, ValueError, AttributeError, RecursionError) as exc:
        _fail('ARCHIVE_CONTAINER', 'Failed to validate complete archive bytes', reason=type(exc).__name__)
    finally:
        archive.close()


def _preview(verified, environment):
    manifest = verified.manifest
    if not isinstance(environment, dict) or set(environment) - {'versions', 'dependencies', 'upgrade_matrix'}:
        _fail('ARCHIVE_ENVIRONMENT', 'The caller must declare available versions and verified resource identities')
    available_versions = [_versions(row) for row in environment.get('versions', [])]
    available = [_dependency({**row, 'purpose': row.get('purpose', 'optional')})
                 for row in environment.get('dependencies', [])]
    matrix = []
    for row in environment.get('upgrade_matrix', []):
        if not isinstance(row, dict) or set(row) != {'id', 'from', 'to'} or not isinstance(row['id'], str) or not row['id']:
            _fail('ARCHIVE_ENVIRONMENT', 'Upgrade entries need an explicit ID and complete from/to versions')
        matrix.append({'id': row['id'], 'from': _versions(row['from']), 'to': _versions(row['to'])})
    original = manifest['versions'] in available_versions
    upgrades = [row for row in matrix if row['from'] == manifest['versions'] and row['to'] in available_versions]
    version_status = 'original_ready' if original else ('explicit_upgrade_available' if upgrades else 'unsupported_original_version')
    resources, blocking, unresolved = [], False, []
    for dep in manifest['dependencies']:
        match = any(all(row.get(key) == dep.get(key) for key in ('kind', 'id', 'version', 'sha256')) for row in available)
        if dep['sha256'] is None and dep['kind'] != 'key_reference':
            match = False
        status = ('available_verified' if match else ('embedded_unactivated' if dep['files'] else
                  ('missing_reference' if dep['kind'] == 'key_reference' else 'external_unresolved')))
        row = {**copy.deepcopy(dep), 'status': status, 'blocking': not match and dep['purpose'] == 'play'}
        resources.append(row)
        if not match:
            unresolved.append(row)
        blocking = blocking or row['blocking']
    return {'ok': True, 'integrity': 'verified', 'archive_sha256': verified.archive_sha256,
            'manifest_sha256': manifest['manifest_sha256'], 'kind': manifest['kind'],
            'game_id': manifest['game_id'], 'branch_id': manifest['frozen']['branch_id'],
            'last_seq': manifest['frozen']['last_seq'], 'revision': manifest['frozen']['revision'],
            'file_count': len(manifest['files']), 'total_bytes': sum(row['size'] for row in manifest['files']),
            'identity': copy.deepcopy(manifest['identity']), 'versions': copy.deepcopy(manifest['versions']),
            'version_status': version_status, 'upgrade_options': upgrades, 'dependencies': resources,
            'unresolved': unresolved, 'complete': not unresolved, 'play_ready': original and not blocking,
            'restore_ready': original and not blocking,
            'next': ('restore_original' if original and not blocking else
                     ('explicit_upgrade_branch_preview' if upgrades else
                      ('resolve_dependencies_or_restore_materials' if original else 'use_original_runtime')))}


def preview_archive(blob, environment, *, limits=Limits()):
    """Pure, full-byte preview; missing resources never become an unqualified ready."""
    try:
        return _preview(verify_archive(blob, limits=limits), environment)
    except ArchiveError as exc:
        result = exc.response()
        result.update(integrity='unverifiable_legacy' if exc.code == 'ARCHIVE_LEGACY_UNVERIFIED' else 'failed',
                      restore_ready=False, play_ready=False, complete=False)
        return result


def _publish_windows(stage, destination):
    """Real no-replace rename by source handle; caller pins all parent directories."""
    from ctypes import wintypes
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
        wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    kernel.CreateFileW.restype = wintypes.HANDLE
    kernel.SetFileInformationByHandle.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD]
    kernel.SetFileInformationByHandle.restype = wintypes.BOOL
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel.CreateFileW(str(stage), 0x10080, 3, None, 3, 0x02200000, None)
    if handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        name = str(destination)
        encoded_name = name.encode('utf-16-le')
        class RenameInfo(ctypes.Structure):
            _fields_ = [('ReplaceIfExists', ctypes.c_ubyte), ('RootDirectory', wintypes.HANDLE),
                        ('FileNameLength', wintypes.DWORD), ('FileName', wintypes.WCHAR * (len(encoded_name) // 2 + 1))]
        info = RenameInfo()
        info.ReplaceIfExists = 0
        info.RootDirectory = None
        info.FileNameLength = len(encoded_name)
        info.FileName = name
        if not kernel.SetFileInformationByHandle(handle, 3, ctypes.byref(info), ctypes.sizeof(info)):
            raise ctypes.WinError(ctypes.get_last_error())
    finally:
        kernel.CloseHandle(handle)


def _publish_no_replace(stage, destination):
    if os.path.lexists(destination):
        _fail('ARCHIVE_TARGET_EXISTS', 'Choose an explicit new destination; existing data is preserved')
    for attempt, pause in enumerate((0, .01, .03, .07, .15, .25)):
        if pause:
            time.sleep(pause)
        try:
            if sys.platform == 'win32':
                _publish_windows(stage, destination)
            elif sys.platform.startswith('linux'):
                libc = ctypes.CDLL(None, use_errno=True)
                rename = getattr(libc, 'renameat2', None)
                if rename is None:
                    _fail('ARCHIVE_PLATFORM', 'Atomic no-replace directory publication is unavailable')
                rename.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
                rename.restype = ctypes.c_int
                if rename(-100, os.fsencode(stage), -100, os.fsencode(destination), 1) != 0:
                    number = ctypes.get_errno()
                    raise OSError(number, os.strerror(number), str(destination))
            else:
                _fail('ARCHIVE_PLATFORM', 'This platform has no verified atomic no-replace publisher')
            return
        except OSError as exc:
            if os.path.lexists(destination) or getattr(exc, 'winerror', None) in (80, 183):
                _fail('ARCHIVE_TARGET_EXISTS', 'Destination appeared during publication; no overwrite occurred')
            if getattr(exc, 'winerror', None) not in (5, 32, 33) or attempt == 5:
                raise


def _new_file(path, data):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_BINARY', 0) | getattr(os, 'O_NOFOLLOW', 0), 0o600)
    info = os.fstat(fd)
    owned = (info.st_dev, info.st_ino, stat.S_IFMT(info.st_mode))
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
    except OSError:
        try:
            current = _regular(path)
            if (current.st_dev, current.st_ino, stat.S_IFMT(current.st_mode)) == owned and current.st_nlink == 1:
                os.unlink(path)
        except (OSError, ArchiveError):
            pass
        raise
    return owned


def _clean_owned(stage, parent, stage_identity, created):
    """Remove only recorded files/directories belonging to this fresh staging root."""
    if not os.path.lexists(stage):
        return True
    try:
        if stage.parent != parent or not stage.name.startswith('.archive-stage-'):
            return False
        _ancestors(parent)
        current = _regular(stage)
        if (current.st_dev, current.st_ino, stat.S_IFMT(current.st_mode)) != stage_identity:
            return False
        for path, identity in reversed(created):
            if not path.is_relative_to(stage):
                return False
            _ancestors(path.parent)
            info = _regular(path)
            if (info.st_dev, info.st_ino, stat.S_IFMT(info.st_mode)) != identity:
                return False
            if stat.S_ISDIR(info.st_mode):
                os.rmdir(path)
            elif stat.S_ISREG(info.st_mode) and info.st_nlink == 1:
                os.unlink(path)
            else:
                return False
        os.rmdir(stage)
        return True
    except (OSError, ArchiveError):
        return False


def restore_archive(blob, destination_parent, destination_name, *, expected_sha256, environment,
                    intent='play', limits=Limits()):
    """Validate all bytes, then publish a new data-root with unchanged logical IDs.

    intent=materials allows an explicitly known original/upgrade source with
    unresolved resources to be quarantined. It never installs/activates them.
    Unknown versions and implicit upgrades are rejected before creating files.
    """
    verified = verify_archive(blob, limits=limits)
    if expected_sha256 != verified.archive_sha256:
        _fail('ARCHIVE_PREVIEW_STALE', 'Archive bytes differ from the explicitly reviewed preview')
    preview = _preview(verified, environment)
    if intent not in ('play', 'materials'):
        _fail('ARCHIVE_UPGRADE_REQUIRED', 'Upgrades require their own explicit mapping, new branch and validated output')
    if preview['version_status'] == 'unsupported_original_version':
        _fail('ARCHIVE_VERSION_UNSUPPORTED', 'Keep the original archive and use its original runtime; no migration was performed')
    if intent == 'play' and not preview['play_ready']:
        _fail('ARCHIVE_NOT_READY', 'Resolve the listed versions/resources or explicitly restore isolated materials',
              unresolved=preview['unresolved'], version_status=preview['version_status'])
    _id(destination_name)
    created = []
    stage = None
    stage_identity = None
    parent = None
    try:
        with _pin_directories(destination_parent) as parent:
            destination = parent / destination_name
            if os.path.lexists(destination):
                _fail('ARCHIVE_TARGET_EXISTS', 'Choose an explicit new destination; the old root is unchanged')
            stage = parent / ('.archive-stage-' + uuid.uuid4().hex)
            os.mkdir(stage, 0o700)
            info = _regular(stage)
            stage_identity = (info.st_dev, info.st_ino, stat.S_IFMT(info.st_mode))
            known_dirs = {stage}
            data_root = stage / 'unactivated' if intent == 'materials' else stage
            for file in verified.files:
                target = data_root.joinpath(*file.path.split('/'))
                for directory in reversed(target.parent.parents):
                    if directory != stage and directory.is_relative_to(stage) and directory not in known_dirs:
                        os.mkdir(directory, 0o700)
                        known_dirs.add(directory)
                        info = _regular(directory)
                        created.append((directory, (info.st_dev, info.st_ino, stat.S_IFMT(info.st_mode))))
                if target.parent not in known_dirs:
                    os.mkdir(target.parent, 0o700)
                    known_dirs.add(target.parent)
                    info = _regular(target.parent)
                    created.append((target.parent, (info.st_dev, info.st_ino, stat.S_IFMT(info.st_mode))))
                with _pin_directories(target.parent):
                    identity = _new_file(target, file.data)
                created.append((target, identity))
            # Check the actual staged files again before the one publication point.
            readback = freeze_files(data_root, [{'path': file.path, 'role': file.role} for file in verified.files], limits=limits)
            if [(row.path, sha256(row.data)) for row in readback] != [(row.path, sha256(row.data)) for row in verified.files]:
                _fail('ARCHIVE_WRITE_VERIFY', 'Staged restore bytes failed readback verification')
            receipt = {key: copy.deepcopy(preview[key]) for key in
                       ('archive_sha256', 'manifest_sha256', 'game_id', 'branch_id', 'last_seq', 'revision',
                        'versions', 'version_status', 'dependencies', 'unresolved', 'complete', 'play_ready')}
            receipt.update(schema='isolated-restore/1', logical_ids_preserved=True, intent=intent,
                           resource_activation='explicit_only', imported_from=verified.archive_sha256,
                           materialization='unactivated-subtree' if intent == 'materials' else 'game-data-root')
            if intent == 'materials':
                receipt['play_ready'] = False
            receipt_path = stage / 'restore-manifest.json'
            identity = _new_file(receipt_path, canonical(receipt))
            created.append((receipt_path, identity))
            result = {'ok': True, 'destination': str(destination),
                      'files_root': str(destination / 'unactivated' if intent == 'materials' else destination), **receipt}
            _publish_no_replace(stage, destination)
            return result
    except ArchiveError as exc:
        if stage_identity is not None and not _clean_owned(stage, parent, stage_identity, created):
            exc.extra['quarantine_path'] = str(stage)
        stage_identity = None
        raise
    except OSError as exc:
        cleaned = stage_identity is None or _clean_owned(stage, parent, stage_identity, created)
        stage_identity = None
        _fail('ARCHIVE_IO', 'Restore did not publish; existing data and archive are preserved',
              reason=type(exc).__name__, winerror=getattr(exc, 'winerror', None),
              quarantine_path=None if cleaned else str(stage))
    finally:
        if stage_identity is not None:
            _clean_owned(stage, parent, stage_identity, created)


def write_archive(blob, destination, *, expected_sha256, limits=Limits()):
    """Optional exclusive ZIP-file publication; output selection belongs to the UI."""
    verified = verify_archive(blob, limits=limits)
    if verified.archive_sha256 != expected_sha256:
        _fail('ARCHIVE_PREVIEW_STALE', 'Archive bytes differ from the reviewed export')
    destination = Path(os.path.abspath(destination))
    if '/' in _path(destination.name):
        _fail('ARCHIVE_PATH', 'Expected a single output filename')
    stage = None
    owned = None
    try:
        with _pin_directories(destination.parent):
            if os.path.lexists(destination):
                _fail('ARCHIVE_TARGET_EXISTS', 'An export with this name already exists; choose another name')
            stage = destination.parent / ('.archive-file-' + uuid.uuid4().hex)
            owned = _new_file(stage, blob)
            _publish_no_replace(stage, destination)
            return {'ok': True, 'path': str(destination), 'archive_sha256': verified.archive_sha256, 'bytes': len(blob)}
    except ArchiveError:
        raise
    except OSError as exc:
        _fail('ARCHIVE_IO', 'Export was not published; choose another destination or retry the same frozen bytes', reason=type(exc).__name__)
    finally:
        if owned is not None and stage is not None and os.path.lexists(stage):
            info = _regular(stage)
            if (info.st_dev, info.st_ino, stat.S_IFMT(info.st_mode)) == owned and info.st_nlink == 1:
                os.unlink(stage)
