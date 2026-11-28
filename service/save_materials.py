"""Owner-certified fixed bytes in an inert quarantine, never a playable save root.

Registry and capture sources are service-owned capabilities. No renderer path,
client readiness assertion, model call, ID migration, or activation API exists.
The earlier save-archive/1 implementation remains an independent format.
"""
from contextlib import contextmanager
from dataclasses import dataclass
import copy
import io
import os
from pathlib import Path
import re
import stat
import struct
import threading
import time
import uuid
import zipfile
import zlib

from . import save_archive as archive
from .index_save import _io_path

CONTRACT = 'save-materials/1'
LAYOUT = 'owner-objects-quarantine/1'
MIB = 1024 * 1024
ROLE_LIMITS = {
    'authority': 64 * MIB, 'notification': 64 * MIB,
    'model_journal': 32 * MIB, 'page_material': 32 * MIB,
    'index_jsonl': 64 * MIB, 'index_pending': 128 * MIB,
    'index_attempt': 64 * MIB, 'index_receipt': 64 * MIB,
    'index_handoff': 64 * MIB, 'index_completion': 64 * MIB, 'index_material_receipt': 64 * MIB,
    'history_group': 4 * MIB, 'history_receipt': 4 * MIB,
    'symbol_resource': 64 * MIB, 'content_resource': 64 * MIB,
    'selected_sidebar': 64 * MIB, 'selected_profile': 64 * MIB,
    'selected_methods': 64 * MIB, 'selected_meanings': 64 * MIB, 'settings_refs': 64 * MIB,
}
REQUIRED_OWNERS = ('authority', 'notifications', 'models', 'memory_indexes', 'memory_history', 'symbols', 'runtime', 'resources')
STATES = frozenset(('settled', 'local_pending', 'remote_unknown', 'unlinked_legacy_unknown',
    'missing_fixed_bytes', 'unsupported_schema', 'conflict'))
OWNER_RE = re.compile(r'^[a-z][a-z0-9_]{0,47}$')
SHA_RE = re.compile(r'^[a-f0-9]{64}$')
LIMITS = archive.Limits(archive_bytes=256 * MIB, total_bytes=512 * MIB,
    file_bytes=128 * MIB, manifest_bytes=8 * MIB, files=8192, compression_ratio=200)


class MaterialError(ValueError):
    def __init__(self, code, detail, **extra):
        super().__init__(detail)
        self.code, self.detail, self.extra = code, detail, extra

    def response(self):
        return {'ok': False, 'error': {'code': self.code, 'detail': self.detail, **copy.deepcopy(self.extra)}}


def fail(code, detail, **extra):
    raise MaterialError(code, detail, **extra)


def _json(data):
    try:
        return archive._json(data)
    except archive.ArchiveError as error:
        fail('MATERIAL_SCHEMA', error.detail)


def _path(path):
    try:
        return archive._path(path)
    except archive.ArchiveError as error:
        fail('MATERIAL_PATH', error.detail)


def _id(value):
    try:
        return archive._id(value)
    except archive.ArchiveError:
        fail('MATERIAL_ID', '需要稳定的本地或逻辑身份。')


def _sha(data):
    return archive.sha256(data)


def _digest(value):
    return _sha(archive.canonical(value))


@dataclass(frozen=True)
class FrozenObject:
    owner: str
    role: str
    source_path: str
    schema: str
    logical_scope: dict
    identity: dict
    data: bytes


@dataclass(frozen=True)
class OwnerSpec:
    owner: str
    version: str
    schemas: frozenset
    roles: frozenset
    validate: object  # Pure (FrozenObject, context) -> {state, local_actions, unresolved}.


@dataclass(frozen=True)
class CaptureSource:
    produce: object  # Called while the coordinating writer lease is held.


@dataclass(frozen=True)
class FrozenCapture:
    manifest_bytes: bytes
    objects: tuple
    owners: tuple


@dataclass(frozen=True)
class VerifiedMaterials:
    archive_sha256: str
    manifest_bytes: bytes
    objects: tuple

    @property
    def manifest(self):
        return _json(self.manifest_bytes)


class CaptureLease:
    """An owner supplies a real writer barrier, not a one-time busy assertion.

    The host adapter must hold Host -> short Memory metadata -> embedding write
    -> per-index -> original path locks as appropriate, until every byte and the
    final generation check complete. No registered callback takes Host backwards.
    """
    def __init__(self, hold, generation):
        if not callable(hold) or not callable(generation):
            raise TypeError('lease requires trusted owner callbacks')
        self._hold, self._generation = hold, generation
        self._active = False
        self._lock = threading.Lock()

    @contextmanager
    def freeze(self):
        if not self._lock.acquire(blocking=False):
            fail('MATERIAL_ACTIVE_CAPTURE', '已有材料捕获持有该租约。')
        try:
            try:
                with self._hold():
                    first = archive.canonical(self._generation())
                    self._active = True
                    try:
                        yield
                        if archive.canonical(self._generation()) != first:
                            fail('MATERIAL_GENERATION_CHANGED', '捕获期间所有者状态已变化；未生成材料包。')
                    finally:
                        self._active = False
            except FileNotFoundError:
                fail('MATERIAL_REQUIRED_BYTES_MISSING', '所选或被引用的原件不在本机，保留现有资料并补齐原件。')
            except archive.ArchiveError as error:
                fail('MATERIAL_SOURCE_INVALID', error.detail, archive_code=error.code)
        finally:
            self._lock.release()


def _guard_payload(obj):
    try:
        archive._credential_guard(obj.source_path)
        if obj.source_path.endswith(('.json', '.json.tmp', '.prepared', '.prepared.tmp', '.completed', '.completed.prepared', '.completed.prepared.tmp')):
            parsed = _json(obj.data)
            archive._credential_guard(obj.source_path, parsed)
        elif obj.source_path.endswith('.jsonl'):
            if obj.data and not obj.data.endswith(b'\n'):
                fail('MATERIAL_TRUNCATED', 'JSONL原件不是完整的固定行。')
            for line in obj.data.splitlines():
                if line.strip():
                    archive._credential_guard(obj.source_path, _json(line))
        elif b'PRIVATE KEY-----' in obj.data:
            fail('MATERIAL_CREDENTIAL', '凭据不能进入普通恢复材料。')
    except archive.ArchiveError as error:
        fail('MATERIAL_CREDENTIAL', error.detail)


class OwnerRegistry:
    def __init__(self):
        self._owners, self._sealed = {}, False

    def register(self, spec):
        if self._sealed:
            fail('MATERIAL_REGISTRY_SEALED', '本次注册表已固定。')
        if (not isinstance(spec, OwnerSpec) or not OWNER_RE.fullmatch(spec.owner)
                or not isinstance(spec.version, str) or not spec.version or len(spec.version) > 128
                or not isinstance(spec.roles, frozenset) or not spec.roles or not spec.roles <= ROLE_LIMITS.keys()
                or not isinstance(spec.schemas, frozenset) or not spec.schemas or any(not isinstance(s, str) or not s for s in spec.schemas)
                or not callable(spec.validate) or spec.owner in self._owners):
            fail('MATERIAL_OWNER_INVALID', '所有者注册无效或重复。')
        self._owners[spec.owner] = spec
        return self

    def _object(self, obj, context):
        if not isinstance(obj, FrozenObject) or not isinstance(obj.data, bytes):
            fail('MATERIAL_NOT_FROZEN', '所有者必须提供固定bytes原件。')
        spec = self._owners.get(obj.owner)
        if spec is None or obj.role not in spec.roles or obj.schema not in spec.schemas:
            fail('MATERIAL_OWNER_UNSUPPORTED', '当前安装没有该对象的所有者验证能力。', owner=obj.owner)
        if len(obj.data) > ROLE_LIMITS[obj.role]:
            fail('MATERIAL_ROLE_SIZE', '对象超过其所有者角色上限。', owner=obj.owner, role=obj.role)
        _path(obj.source_path)
        if (not isinstance(obj.logical_scope, dict) or set(obj.logical_scope) - {'game_id', 'branch_id'}
                or obj.logical_scope.get('game_id') != context['game_id']
                or obj.logical_scope.get('branch_id') not in (None, *context['branches'])
                or not isinstance(obj.identity, dict)):
            fail('MATERIAL_SCOPE', '对象的原局或分支身份不符。')
        archive.canonical(obj.identity)
        try:
            archive._credential_guard(obj.source_path, obj.identity)
        except archive.ArchiveError as error:
            fail('MATERIAL_CREDENTIAL', error.detail)
        _guard_payload(obj)
        try:
            report = spec.validate(obj, context)
        except MaterialError:
            raise
        except Exception as error:
            fail('MATERIAL_OWNER_INVALID', '原件未通过所有者校验；原件保留。', owner=obj.owner, reason=type(error).__name__)
        if (not isinstance(report, dict) or set(report) != {'state', 'local_actions', 'unresolved'}
                or report['state'] not in STATES or not isinstance(report['local_actions'], list)
                or not isinstance(report['unresolved'], list) or any(not isinstance(x, str) for x in report['local_actions'])):
            fail('MATERIAL_OWNER_INVALID', '所有者状态报告无效。', owner=obj.owner)
        meta = {'owner': obj.owner, 'owner_version': spec.version, 'role': obj.role, 'source_path': obj.source_path,
            'schema': obj.schema, 'logical_scope': copy.deepcopy(obj.logical_scope), 'identity': copy.deepcopy(obj.identity),
            'bytes': len(obj.data), 'sha256': _sha(obj.data), 'status': copy.deepcopy(report)}
        object_id = _digest({k: meta[k] for k in ('owner', 'role', 'source_path', 'schema', 'logical_scope', 'identity')})
        meta['object_id'] = object_id
        meta['path'] = 'objects/' + obj.owner + '/' + object_id
        return meta

    @staticmethod
    def _context(game_id, branches, installation_id, captured_at):
        _id(game_id)
        if (not isinstance(branches, (list, tuple)) or not branches or len(branches) > 8192
                or any(not isinstance(branch, str) for branch in branches)
                or len(set(branches)) != len(branches) or not SHA_RE.fullmatch(str(installation_id or ''))
                or not isinstance(captured_at, str) or not captured_at or len(captured_at) > 128):
            fail('MATERIAL_CONTEXT', '需要原分支全集与服务端固定安装产物身份。')
        for branch in branches:
            _id(branch)
        return {'game_id': game_id, 'branches': sorted(branches), 'installation_id': installation_id, 'captured_at': captured_at}

    def _manifest(self, context, objects, owners):
        self._sealed = True
        context = self._context(**context)
        if not isinstance(objects, tuple) or len(objects) > LIMITS.files:
            fail('MATERIAL_SIZE', '固定对象数量超过上限。')
        checked_context = {**context, 'objects_by_source': {obj.source_path: obj for obj in objects if isinstance(obj, FrozenObject)}}
        total, paths, sources, rows = 0, set(), set(), []
        for obj in objects:
            row = self._object(obj, checked_context)
            source = row['source_path'].casefold()
            if row['path'] in paths or source in sources:
                fail('MATERIAL_PATH_COLLISION', '材料含重复或大小写冲突的原件身份。')
            total += row['bytes']
            if total > LIMITS.total_bytes:
                fail('MATERIAL_SIZE', '材料总字节超过上限。')
            paths.add(row['path']); sources.add(source); rows.append(row)
        if (not isinstance(owners, tuple) or len(set(owners)) != len(owners)
                or any(owner not in self._owners for owner in owners)
                or any(row['owner'] not in owners for row in rows)):
            fail('MATERIAL_OWNER_INVALID', '固定所有者清单无效。')
        present = set(owners)
        missing = [owner for owner in REQUIRED_OWNERS if owner not in present]
        # Even a fully populated materials bundle has no activation capability.
        return {'contract': CONTRACT, 'layout': LAYOUT, **context,
            'owners': {owner: self._owners[owner].version for owner in sorted(present)},
            'objects': sorted(rows, key=lambda row: row['path']), 'total_bytes': total,
            'unsupported_owners': missing, 'complete_owner_coverage': not missing,
            'play_ready': False, 'activation_supported': False, 'models_required': False,
            'logical_ids_preserved': True}

    def capture(self, *, game_id, branches, installation_id, captured_at, sources, lease):
        if not isinstance(lease, CaptureLease) or not isinstance(sources, dict):
            fail('MATERIAL_LEASE_REQUIRED', '捕获需要服务端所有者租约。')
        context = self._context(game_id, branches, installation_id, captured_at)
        objects = []
        with lease.freeze():
            for owner, source in sorted(sources.items()):
                if owner not in self._owners or not isinstance(source, CaptureSource) or not callable(source.produce):
                    fail('MATERIAL_OWNER_UNSUPPORTED', '缺少明确的固定原件所有者。', owner=owner)
                fixed = source.produce()
                if not isinstance(fixed, (tuple, list)) or any(not isinstance(obj, FrozenObject) or obj.owner != owner for obj in fixed):
                    fail('MATERIAL_OWNER_INVALID', '所有者不能冒领另一类对象。')
                objects.extend(fixed)
            # Validators and bytes finish while the writer barrier is still held.
            owners = tuple(sorted(sources))
            manifest = self._manifest(context, tuple(objects), owners)
            raw = archive.canonical(manifest)
            if len(raw) > LIMITS.manifest_bytes:
                fail('MATERIAL_SIZE', '材料清单超过上限。')
        return FrozenCapture(raw, tuple(objects), owners)

    def build(self, captured):
        if not isinstance(captured, FrozenCapture):
            fail('MATERIAL_NOT_FROZEN', '请先在所有者租约内捕获原件。')
        manifest = _json(captured.manifest_bytes)
        context = {k: manifest.get(k) for k in ('game_id', 'branches', 'installation_id', 'captured_at')}
        expected = self._manifest(context, captured.objects, captured.owners)
        if archive.canonical(expected) != captured.manifest_bytes:
            fail('MATERIAL_IDENTITY', '捕获后的身份或原字节发生变化。')
        by_source = {obj.source_path: obj.data for obj in captured.objects}
        by_id = {row['path']: by_source[row['source_path']] for row in expected['objects']}
        payloads = [('manifest.json', captured.manifest_bytes), *sorted(by_id.items())]
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, 'w', allowZip64=False) as output:
            for name, data in payloads:
                info = zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
                info.create_system = 3; info.external_attr = (stat.S_IFREG | 0o600) << 16
                compressed = zlib.compress(data)
                info.compress_type = zipfile.ZIP_DEFLATED if len(data) <= max(1, len(compressed) - 6) * LIMITS.compression_ratio else zipfile.ZIP_STORED
                output.writestr(info, data)
                if stream.tell() > LIMITS.archive_bytes:
                    fail('MATERIAL_SIZE', '材料包超过归档总大小上限。')
        result = stream.getvalue()
        self.verify(result)
        return result

    @staticmethod
    def _inflate(blob, entry, maximum):
        if entry.file_size > maximum:
            fail('MATERIAL_ROLE_SIZE', '对象的展开大小超过其角色上限。')
        name_length = struct.unpack_from('<H', blob, entry.header_offset + 26)[0]
        start = entry.header_offset + 30 + name_length
        compressed = blob[start:start + entry.compress_size]
        if entry.compress_type == zipfile.ZIP_STORED:
            data = compressed
        else:
            decoder = zlib.decompressobj(-15)
            data = decoder.decompress(compressed, min(maximum, entry.file_size) + 1)
            if not decoder.eof or decoder.unused_data or decoder.unconsumed_tail:
                fail('MATERIAL_CONTAINER', '压缩流不完整或含未校验尾字节。')
        if len(data) != entry.file_size or len(data) > maximum or zlib.crc32(data) & 0xffffffff != entry.CRC:
            fail('MATERIAL_HASH', '原件展开大小或CRC与完整清单不同。')
        return data

    def verify(self, blob):
        try:
            container, entries = archive._zip_entries(blob, LIMITS)
        except archive.ArchiveError as error:
            fail('MATERIAL_CONTAINER', error.detail, archive_code=error.code)
        try:
            entry_by_path = {entry.filename: entry for entry in entries}
            raw = self._inflate(blob, entry_by_path['manifest.json'], LIMITS.manifest_bytes)
            manifest = _json(raw)
            if (not isinstance(manifest, dict) or manifest.get('contract') != CONTRACT or manifest.get('layout') != LAYOUT):
                fail('MATERIAL_VERSION', '该材料格式只可在原版能力中核对。')
            context = {k: manifest.get(k) for k in ('game_id', 'branches', 'installation_id', 'captured_at')}
            rows = manifest.get('objects')
            if not isinstance(rows, list) or len(rows) + 1 != len(entries):
                fail('MATERIAL_INCOMPLETE', '容器与对象清单不同。')
            objects, seen = [], set()
            for row in rows:
                if (not isinstance(row, dict) or row.get('owner') not in self._owners
                        or self._owners[row['owner']].version != row.get('owner_version')):
                    fail('MATERIAL_OWNER_UNSUPPORTED', '当前安装不支持该原版所有者。')
                name, role = row.get('path'), row.get('role')
                spec = self._owners[row['owner']]
                if role not in spec.roles or row.get('schema') not in spec.schemas:
                    fail('MATERIAL_OWNER_UNSUPPORTED', '原对象角色或schema不在安装能力中。')
                if role not in ROLE_LIMITS or name not in entry_by_path or name == 'manifest.json' or name in seen:
                    fail('MATERIAL_INCOMPLETE', '对象身份或角色清单无效。')
                data = self._inflate(blob, entry_by_path[name], ROLE_LIMITS[role])
                if len(data) != row.get('bytes') or _sha(data) != row.get('sha256'):
                    fail('MATERIAL_HASH', '完整对象与固定SHA不同。')
                obj = FrozenObject(row['owner'], role, row.get('source_path'), row.get('schema'),
                    row.get('logical_scope'), row.get('identity'), data)
                seen.add(name); objects.append(obj)
            owner_versions = manifest.get('owners')
            if (not isinstance(owner_versions, dict) or any(owner not in self._owners
                    or self._owners[owner].version != version for owner, version in owner_versions.items())):
                fail('MATERIAL_OWNER_UNSUPPORTED', '原包的所有者版本能力不在当前安装中。')
            expected = self._manifest(context, tuple(objects), tuple(sorted(owner_versions)))
            if archive.canonical(expected) != raw:
                fail('MATERIAL_IDENTITY', '材料清单含未验证字段或状态。')
            return VerifiedMaterials(_sha(blob), raw, tuple(objects))
        except MaterialError:
            raise
        except (KeyError, TypeError, ValueError, OSError, zlib.error, RecursionError) as error:
            fail('MATERIAL_CONTAINER', '材料未通过完整校验；原包保留。', reason=type(error).__name__)
        finally:
            container.close()

    def preview(self, blob, *, installed_artifacts):
        verified = self.verify(blob)
        if not isinstance(installed_artifacts, frozenset) or any(not SHA_RE.fullmatch(str(v)) for v in installed_artifacts):
            fail('MATERIAL_ENVIRONMENT', '安装能力必须由服务端固定产物注册表提供。')
        manifest = verified.manifest
        unresolved = [{'owner': owner, 'reason': 'owner_not_frozen'} for owner in manifest['unsupported_owners']]
        for row in manifest['objects']:
            unresolved.extend({'owner': row['owner'], 'object_id': row['object_id'], 'reason': reason} for reason in row['status']['unresolved'])
            if row['status']['state'] != 'settled':
                unresolved.append({'owner': row['owner'], 'object_id': row['object_id'], 'reason': row['status']['state']})
        known = manifest['installation_id'] in installed_artifacts
        if not known:
            unresolved.append({'reason': 'original_installation_unavailable', 'installation_id': manifest['installation_id']})
        return {'ok': True, 'contract': CONTRACT, 'archive_sha256': verified.archive_sha256,
            'manifest_sha256': _sha(verified.manifest_bytes), 'game_id': manifest['game_id'], 'branches': manifest['branches'],
            'complete_owner_coverage': manifest['complete_owner_coverage'], 'unresolved': unresolved,
            'materials_restore_ready': known, 'play_ready': False, 'activation_supported': False,
            'models_required': False, 'logical_ids_preserved': True}


class QuarantineStore:
    """The root comes from host configuration; no source path is written as a path."""
    def __init__(self, root, registry):
        self.root, self.registry = Path(_io_path(root)), registry

    def restore(self, blob, save_id, *, expected_sha256, installed_artifacts):
        _id(save_id)
        verified = self.registry.verify(blob)  # Before mkdir, every byte/schema/hash/role validates.
        if verified.archive_sha256 != expected_sha256:
            fail('MATERIAL_PREVIEW_CHANGED', '原包与已确认预览不同。')
        preview = self.registry.preview(blob, installed_artifacts=installed_artifacts)
        if not preview['materials_restore_ready']:
            fail('MATERIAL_VERSION_UNSUPPORTED', '当前缺原安装能力，保留材料包并用原版核对。')
        created, stage, identity, parent = [], None, None, None
        try:
            with archive._pin_directories(self.root) as parent:
                target = parent / save_id
                if os.path.lexists(target):
                    fail('MATERIAL_TARGET_EXISTS', '同名材料已存在，请明确另存。')
                stage = parent / ('.archive-stage-' + uuid.uuid4().hex)
                os.mkdir(stage, 0o700)
                info = archive._regular(stage)
                identity = (info.st_dev, info.st_ino, stat.S_IFMT(info.st_mode))
                directories = {stage}
                by_source = {obj.source_path: obj.data for obj in verified.objects}
                mapping = {row['path']: by_source[row['source_path']] for row in verified.manifest['objects']}
                mapping['materials-manifest.json'] = verified.manifest_bytes
                receipt = {**preview, 'schema': 'owner-material-quarantine/1', 'save_id': save_id,
                    'original_logical_game_id': verified.manifest['game_id'], 'layout': LAYOUT,
                    'catalog_registered': False, 'normal_game_root': False, 'local_actions_only': True}
                mapping['restore-receipt.json'] = archive.canonical(receipt)
                for name, data in sorted(mapping.items()):
                    destination = stage.joinpath(*_path(name).split('/'))
                    for directory in reversed(destination.parent.parents):
                        if directory.is_relative_to(stage) and directory not in directories:
                            os.mkdir(directory, 0o700); directories.add(directory)
                            item = archive._regular(directory)
                            created.append((directory, (item.st_dev, item.st_ino, stat.S_IFMT(item.st_mode))))
                    if destination.parent not in directories:
                        os.mkdir(destination.parent, 0o700); directories.add(destination.parent)
                        item = archive._regular(destination.parent)
                        created.append((destination.parent, (item.st_dev, item.st_ino, stat.S_IFMT(item.st_mode))))
                    with archive._pin_directories(destination.parent):
                        owned = archive._new_file(destination, data)
                    created.append((destination, owned))
                    with archive._pin_directories(destination.parent):
                        before = archive._regular(destination)
                        if (before.st_dev, before.st_ino, stat.S_IFMT(before.st_mode)) != owned or before.st_nlink != 1:
                            fail('MATERIAL_WRITE_VERIFY', '隔离原件身份已变化。')
                        with destination.open('rb') as stream:
                            opened = os.fstat(stream.fileno())
                            actual = stream.read(len(data) + 1)
                        after = archive._regular(destination)
                        if (actual != data or (opened.st_dev, opened.st_ino, stat.S_IFMT(opened.st_mode)) != owned
                                or (after.st_dev, after.st_ino, stat.S_IFMT(after.st_mode)) != owned or after.st_nlink != 1):
                            fail('MATERIAL_WRITE_VERIFY', '隔离原件写后校验未过。')
                archive._publish_no_replace(stage, target)
                identity = None
                return {'ok': True, **receipt, 'destination': str(target)}
        except MaterialError as error:
            if identity is not None:
                if not archive._clean_owned(stage, parent, identity, created):
                    error.extra['quarantine_path'] = str(stage)
                identity = None
            raise
        except archive.ArchiveError as error:
            fail('MATERIAL_IO', error.detail, archive_code=error.code)
        except OSError as error:
            fail('MATERIAL_IO', '隔离材料尚未发布；原包与已有资料保留。', reason=type(error).__name__)
        finally:
            if identity is not None:
                archive._clean_owned(stage, parent, identity, created)
