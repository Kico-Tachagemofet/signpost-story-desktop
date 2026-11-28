"""Local publication of frozen index bytes; no model, events or business retry."""
import base64
import hashlib
import json
import os
import re
import uuid
from copy import deepcopy

import atomic_io


MAX_BYTES = 64 * 1024 * 1024
HASH = re.compile(r"[a-f0-9]{64}\Z")
OP = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,159}\Z")


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _digest(value):
    return _sha(json.dumps(value, ensure_ascii=False, sort_keys=True,
        separators=(",", ":"), allow_nan=False).encode("utf8"))


def _io_path(path):
    """Keep controlled Windows sidecars usable past MAX_PATH, including .tmp."""
    value = os.path.abspath(os.fspath(path))
    if os.name != 'nt' or value.startswith('\\\\?\\'):
        return value
    return '\\\\?\\UNC\\' + value[2:] if value.startswith('\\\\') else '\\\\?\\' + value


def _read(path):
    try:
        data = atomic_io.read_bytes(_io_path(path))
    except FileNotFoundError:
        return None
    if len(data) > MAX_BYTES * 2:
        raise ValueError("index save state too large")
    return data


def _json_bytes(value):
    return (json.dumps(value, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf8")


class IndexSaveError(OSError):
    def __init__(self, state):
        super().__init__("索引已生成，本地保存尚未完成；请查原保存操作并只恢复本地文件。")
        self.save_state = state


class IndexSave:
    def __init__(self, path, version):
        self.path = os.fspath(path)
        self.version = version
        self.pending_path = self.path + ".save-pending.json"
        self.receipt_path = self.path + ".save-receipt.json"
        self.attempt_path = self.path + ".save-attempt.json"
        self.volatile = None
        self.last = None
        self.attempt_memory = None
        self.handoff_dir = self.path + '.save-handoffs'
        self.material_dir = self.path + '.save-materials'

    def _material_path(self, operation_id):
        if not isinstance(operation_id, str) or not OP.fullmatch(operation_id):
            raise ValueError('invalid index material operation')
        return os.path.join(self.material_dir, _sha(operation_id.encode('utf8')) + '.json')

    def _check_material(self, material, row=None):
        if not isinstance(material, dict):
            raise ValueError('missing frozen index material reference')
        body = deepcopy(material)
        checksum = body.pop('sha256', None)
        claim = material.get('claim') or {}
        if (material.get('schema') != 'memory-index-material/1' or material.get('type') != 'index_pending_reference'
                or material.get('version') != 1 or _digest(body) != checksum
                or material.get('index_version') != self.version
                or not OP.fullmatch(material.get('operation_id') or '')
                or not HASH.fullmatch(material.get('new_sha256') or '')
                or not (material.get('base_sha256') is None or HASH.fullmatch(material.get('base_sha256') or ''))
                or not isinstance(material.get('payload_bytes'), int) or not 0 < material['payload_bytes'] <= MAX_BYTES
                or not isinstance(material.get('scope'), dict) or claim.get('scope') != material['scope']
                or claim.get('owner') != 'memory.embedding.index'
                or not HASH.fullmatch(claim.get('operation_id') or '')
                or not re.fullmatch(r'[a-f0-9]{32}', claim.get('attempt_id') or '')
                or material.get('representation') != 'mi-jsonl-normalized-round6/1'
                or material.get('mode') not in ('add', 'merge')
                or not isinstance(material.get('embedded'), int) or material['embedded'] < 0
                or not isinstance(material.get('entries'), list) or not isinstance(material.get('sources'), list)):
            raise ValueError('invalid frozen index material reference')
        if row is not None and (any(material.get(key) != row.get(key) for key in
                ('operation_id', 'index_version', 'scope', 'base_sha256', 'new_sha256'))
                or len(base64.b64decode(row['payload_b64'], validate=True)) != material['payload_bytes']):
            raise ValueError('frozen index material does not match pending bytes')
        return material

    def _material_receipt(self, operation_id):
        raw = _read(self._material_path(operation_id))
        if raw is None:
            return None
        row = json.loads(raw)
        body = deepcopy(row)
        checksum = body.pop('sha256', None)
        material = self._check_material(row.get('producer_material'))
        if (row.get('schema') != 'index-material-commit/1' or _digest(body) != checksum
                or row.get('operation_id') != operation_id or row.get('scope') != material['scope']
                or row.get('new_sha256') != material['new_sha256'] or row.get('status') != 'committed'):
            raise ValueError('invalid published index material receipt')
        return row

    def material_reference(self, operation_id, scope):
        """Controlled operation lookup, with no client-supplied path or vectors."""
        with atomic_io.path_lock(self.path):
            pending, _ = self._pending()
            if pending is not None and pending['operation_id'] == operation_id:
                material = pending.get('producer_material')
            else:
                receipt = self._material_receipt(operation_id)
                material = receipt.get('producer_material') if receipt else None
            if material is not None:
                self._check_material(material)
                if material['scope'] != scope:
                    raise ValueError('index material scope changed')
            return deepcopy(material)

    def _handoff_path(self, operation_id):
        if not isinstance(operation_id, str) or not OP.fullmatch(operation_id):
            raise ValueError('invalid original index operation')
        return os.path.join(self.handoff_dir, _sha(operation_id.encode('utf8')) + '.json')

    def _handoff(self, operation_id):
        raw = _read(self._handoff_path(operation_id))
        if raw is None:
            return None
        row = json.loads(raw)
        integrity = dict(row)
        recorded_hash = integrity.pop('handoff_sha256', None)
        original = base64.b64decode(row.get('original_attempt_b64', ''), validate=True)
        attempt = json.loads(original)
        if (_sha(_json_bytes(integrity)) != recorded_hash
                or row.get('schema') != 'index-remote-handoff/1' or row.get('operation_id') != operation_id
                or row.get('index_version') != self.version or _sha(original) != row.get('original_attempt_sha256')
                or attempt.get('operation_id') != operation_id or attempt.get('scope') != row.get('scope')
                or attempt.get('index_version') != self.version or not isinstance(row.get('request_id'), str)
                or not HASH.fullmatch(row.get('model_operation_id') or '') or row.get('model_outcome') != 'outcome_unknown'):
            raise ValueError('invalid immutable index handoff')
        return row

    @staticmethod
    def _handoff_public(row):
        return {key: row[key] for key in ('operation_id', 'index_version', 'scope', 'request_id',
            'model_operation_id', 'model_outcome', 'original_attempt_sha256')} | {
            'status': 'remote_unknown_handed_off', 'retry_automatically': False, 'can_recover_locally': False}

    def _completion(self, operation_id):
        raw = _read(self._handoff_path(operation_id) + '.completed')
        if raw is None:
            return None
        row = json.loads(raw)
        body = dict(row)
        digest = body.pop('sha256', None)
        original = self._handoff(operation_id)
        if (original is None or _sha(_json_bytes(body)) != digest or row.get('schema') != 'index-handoff-completion/1'
                or row.get('scope') != original['scope'] or row.get('operation_id') != operation_id
                or row.get('original_handoff_sha256') != original['handoff_sha256']
                or row.get('old_model_operation_id') != original['model_operation_id']
                or row.get('old_model_outcome') != 'outcome_unknown'):
            raise ValueError('invalid immutable handoff completion')
        return row

    @staticmethod
    def _publish_immutable(target, payload):
        # Use one namespace for mkdir/write/link/read/remove. The caller still
        # owns the original index lock and the controlled target keeps its name.
        target = _io_path(target)
        previous = _read(target)
        if previous is not None:
            if previous != payload:
                raise ValueError('different immutable handoff receipt')
            return
        os.makedirs(os.path.dirname(target), exist_ok=True)
        temporary = target + '.prepared'
        atomic_io.write_bytes_atomic(temporary, payload)
        try:
            os.link(temporary, target)
        except FileExistsError:
            if _read(target) != payload:
                raise ValueError('different immutable handoff receipt')
        if _read(target) != payload or _read(temporary) != payload:
            raise ValueError('handoff publication changed')
        atomic_io.remove_file(temporary)

    def complete_handoff(self, operation_id, scope, *, model_status, model_entry, receipt, output_sha256):
        """Producer-only attestation of the explicitly requested replacement."""
        with atomic_io.path_lock(self.path):
            old = self._handoff(operation_id)
            if old is None or old['scope'] != scope:
                raise ValueError('missing original handoff')
            existing = self._completion(operation_id)
            if existing is not None:
                return existing
            item = model_entry['attempts'][-1]
            identity = item['input_identity']
            refs = identity.get('handoff_refs') or []
            if (model_status.get('scope') != scope or model_status.get('model_outcome') != 'completed'
                    or model_status.get('model_status') != 'ok'
                    or model_status.get('attempt_id') != item.get('attempt_id')
                    or model_entry.get('binding', {}).get('scope') != scope
                    or model_entry.get('binding', {}).get('owner') != 'memory.embedding.index'
                    or not identity.get('request_id') or receipt.get('scope') != scope
                    or receipt.get('status', 'committed') != 'committed' or receipt.get('new_sha256') != output_sha256
                    or identity.get('index_operation_id') != receipt.get('operation_id')
                    or not any(ref.get('operation_id') == operation_id and ref.get('index_version') == self.version
                               and ref.get('model_operation_id') == old['model_operation_id']
                               and ref.get('original_attempt_sha256') == old['original_attempt_sha256'] for ref in refs)):
                raise ValueError('replacement is not a fully committed explicit operation')
            original_attempt = json.loads(base64.b64decode(old['original_attempt_b64']))
            row = {'schema': 'index-handoff-completion/1', 'operation_id': operation_id, 'scope': dict(scope),
                'old_model_operation_id': old['model_operation_id'], 'old_model_outcome': 'outcome_unknown',
                'original_handoff_sha256': old['handoff_sha256'], 'request_id': identity['request_id'],
                'new_model_operation_id': model_status['operation_id'], 'new_model_attempt_id': model_status['attempt_id'],
                'new_index_operation_id': receipt['operation_id'], 'new_index_version': identity['index_version'],
                'output_sha256': output_sha256,
                'old_source_sha256': _sha(_json_bytes(original_attempt.get('input_identity') or {})),
                'new_source_sha256': _sha(_json_bytes(identity.get('entries') or []))}
            row['sha256'] = _sha(_json_bytes(row))
            self._publish_immutable(self._handoff_path(operation_id) + '.completed', _json_bytes(row))
            return row

    def handoff_status(self, scope, operation_id=None):
        """Read original and next-operation links without clearing any marker."""
        with atomic_io.path_lock(self.path):
            if operation_id is not None:
                row = self._handoff(operation_id)
                return [self._handoff_public(row) | {'completion': self._completion(operation_id)}] if row and row['scope'] == scope else []
            try:
                names = sorted(os.listdir(self.handoff_dir))
            except FileNotFoundError:
                return []
            result = []
            for name in names:
                if not re.fullmatch(r'[a-f0-9]{64}\.json', name):
                    continue
                row = json.loads(_read(os.path.join(self.handoff_dir, name)))
                checked = self._handoff(row.get('operation_id'))
                if checked and checked['scope'] == scope:
                    result.append(self._handoff_public(checked) | {'completion': self._completion(checked['operation_id'])})
            return result

    def handoff_remote_unknown(self, operation_id, scope, *, request_id, remote_status, remote_entry):
        """Explicit owner-only handoff; Host lock and idle worker are preconditions.

        remote_status/remote_entry come from the shared Host journal wrappers,
        never from an HTTP body. The old upstream outcome stays unknown.
        """
        from .model_layer import delivery_of
        with atomic_io.path_lock(self.path):
            existing = self._handoff(operation_id)
            raw = _read(self.attempt_path)
            original = json.loads(raw) if raw is not None else None
            if existing is not None:
                if (existing['model_operation_id'] != remote_status.get('operation_id')
                        or remote_status.get('model_outcome') != 'outcome_unknown'
                        or remote_status.get('scope') != scope
                        or (remote_entry.get('attempts') or [{}])[-1].get('input_identity', {}).get('index_operation_id') != operation_id):
                    raise IndexSaveError({'status': 'unknown', 'reason': 'INDEX_REMOTE_UNKNOWN_UNPROVEN',
                                          'operation_id': operation_id, 'index_version': self.version})
                if existing['scope'] != scope or existing['request_id'] != request_id and original is not None:
                    raise IndexSaveError({'status': 'conflict', 'reason': 'INDEX_HANDOFF_CONFLICT',
                                          'operation_id': operation_id, 'index_version': self.version})
                if original is None or original.get('operation_id') != operation_id:
                    return self._handoff_public(existing) | {'request_id': request_id,
                        'handoff_request_id': existing['request_id']}
            if (not isinstance(request_id, str) or not request_id.strip() or len(request_id) > 256
                    or original is None or original.get('operation_id') != operation_id
                    or original.get('scope') != scope or original.get('index_version') != self.version):
                raise IndexSaveError({'status': 'unknown', 'reason': 'INDEX_SAVE_SCOPE_CHANGED',
                                      'operation_id': operation_id, 'index_version': self.version})
            pending, _ = self._pending()
            if pending is not None:
                raise IndexSaveError(self.status())
            identity = original.get('input_identity') or {}
            binding = remote_entry.get('binding') or {}
            item = (remote_entry.get('attempts') or [{}])[-1]
            if (binding.get('scope') != scope or binding.get('owner') != identity.get('model_owner')
                    or binding.get('operation_key') != identity.get('model_operation_key')
                    or remote_status.get('scope') != scope or remote_status.get('owner') != binding.get('owner')
                    or remote_status.get('operation_key') != binding.get('operation_key')
                    or remote_status.get('model_outcome') != 'outcome_unknown'
                    or remote_status.get('attempt_id') != item.get('attempt_id')
                    or not HASH.fullmatch(remote_status.get('operation_id') or '')
                    or (item.get('input_identity') or {}).get('index_operation_id') != operation_id
                    or item.get('phase') != 'claimed' and delivery_of(item.get('result') or {})['state'] != 'outcome_unknown'):
                raise IndexSaveError({'status': 'unknown', 'reason': 'INDEX_REMOTE_UNKNOWN_UNPROVEN',
                                      'operation_id': operation_id, 'index_version': self.version})
            current = _read(self.path)
            if (_sha(current) if current is not None else None) != original.get('base_sha256'):
                raise IndexSaveError({'status': 'conflict', 'reason': 'INDEX_SAVE_BASE_CHANGED',
                                      'operation_id': operation_id, 'index_version': self.version})
            row = {'schema': 'index-remote-handoff/1', 'operation_id': operation_id, 'index_version': self.version,
                'scope': dict(scope), 'request_id': request_id, 'model_operation_id': remote_status['operation_id'],
                'model_outcome': 'outcome_unknown', 'original_attempt_sha256': _sha(raw),
                'original_attempt_b64': base64.b64encode(raw).decode('ascii')}
            row['handoff_sha256'] = _sha(_json_bytes(row))
            payload = _json_bytes(row)
            target = self._handoff_path(operation_id)
            temporary = target + '.prepared'
            if existing is None:
                os.makedirs(self.handoff_dir, exist_ok=True)
                atomic_io.write_bytes_atomic(temporary, payload)
                # Hard-link publication is exclusive on this filesystem. The
                # prepared bytes remain available after a process interruption.
                try:
                    os.link(temporary, target)
                except FileExistsError:
                    if _read(target) != payload:
                        raise IndexSaveError({'status': 'conflict', 'reason': 'INDEX_HANDOFF_CONFLICT',
                                              'operation_id': operation_id, 'index_version': self.version})
            prepared = _read(temporary)
            if prepared is not None:
                if prepared != payload:
                    raise IndexSaveError({'status': 'conflict', 'reason': 'INDEX_HANDOFF_CONFLICT',
                                          'operation_id': operation_id, 'index_version': self.version})
                atomic_io.remove_file(temporary)
            if _read(target) != payload or _read(self.attempt_path) != raw:
                raise IndexSaveError({'status': 'conflict', 'reason': 'INDEX_HANDOFF_CONFLICT',
                                      'operation_id': operation_id, 'index_version': self.version})
            # History is complete and read back before deleting this exact
            # marker. No not_committed receipt is fabricated for the old call.
            self._remove_attempt(operation_id, expected_raw=raw)
            return self._handoff_public(row)

    def _attempt(self):
        raw = _read(self.attempt_path)
        row = json.loads(raw) if raw is not None else self.attempt_memory
        if row is not None and (not isinstance(row, dict) or row.get("v") != 1
                or row.get("index_version") != self.version or not OP.fullmatch(row.get("operation_id") or "")
                or not isinstance(row.get("scope"), dict) or not isinstance(row.get("input_identity"), dict)
                or not (row.get("base_sha256") is None or HASH.fullmatch(row.get("base_sha256") or ""))):
            raise ValueError("invalid index attempt")
        return row

    def _receipt(self):
        raw = _read(self.receipt_path)
        row = json.loads(raw) if raw is not None else self.last
        if row is not None and (not isinstance(row, dict) or row.get("v") != 1
                or row.get("index_version") != self.version or not OP.fullmatch(row.get("operation_id") or "")
                or row.get("status", "committed") not in ("committed", "not_committed")
                or not isinstance(row.get("scope"), dict)):
            raise ValueError("invalid index receipt")
        return row

    def _pending(self):
        raw = _read(self.pending_path)
        persistence = "journal"
        if raw is None:
            # atomic_io leaves its single fsynced temporary on a failed rename.
            # Treat only a complete, hash-validated intent as recoverable.
            raw = _read(self.pending_path + ".tmp")
            persistence = "prepared_temp"
        if raw is None:
            receipt = self._receipt() if self.volatile else None
            if (receipt is not None and receipt["operation_id"] == self.volatile["operation_id"]
                    and receipt.get("status", "committed") == "committed"):
                return None, None
            return self.volatile, "memory_only" if self.volatile else None
        row = json.loads(raw)
        if (not isinstance(row, dict) or row.get("v") != 1 or row.get("index_version") != self.version
                or not OP.fullmatch(row.get("operation_id") or "")
                or not (row.get("base_sha256") is None or HASH.fullmatch(row.get("base_sha256") or ""))
                or not HASH.fullmatch(row.get("new_sha256") or "") or not isinstance(row.get("scope"), dict)):
            raise ValueError("invalid index save intent")
        payload = base64.b64decode(row.get("payload_b64", ""), validate=True)
        if len(payload) > MAX_BYTES or _sha(payload) != row["new_sha256"]:
            raise ValueError("invalid frozen index bytes")
        if 'producer_material' in row:
            self._check_material(row['producer_material'], row)
        return row, persistence

    def status(self):
        with atomic_io.path_lock(self.path):
            known = self.volatile or self.attempt_memory or {}
            try:
                row, persistence = self._pending()
                if row:
                    raw = _read(self.path)
                    current = _sha(raw) if raw is not None else None
                    status = "committed" if current == row["new_sha256"] else "pending" if current == row["base_sha256"] else "conflict"
                    return {"status": status, "operation_id": row["operation_id"], "index_version": self.version,
                            "scope": dict(row["scope"]), "persistence": persistence, "cleanup_pending": status == "committed",
                            "reason": "INDEX_SAVE_BASE_CHANGED" if status == "conflict" else "INDEX_SAVE_PENDING"}
                attempt = self._attempt()
                known = attempt or known
                receipt = self._receipt()
                if attempt:
                    known = receipt is not None and receipt["operation_id"] == attempt["operation_id"]
                    return {"status": receipt.get("status", "committed") if known else "unknown",
                            "operation_id": attempt["operation_id"], "index_version": self.version,
                            "scope": dict(attempt["scope"]), "cleanup_pending": known,
                            "reason": "INDEX_SAVE_STATUS_PENDING" if known else "INDEX_RESULT_UNCONFIRMED"}
                if receipt:
                    return {"status": receipt.get("status", "committed"), "operation_id": receipt["operation_id"], "index_version": self.version,
                            "scope": dict(receipt.get("scope") or {}), "cleanup_pending": False}
                return {"status": "idle", "operation_id": None, "index_version": self.version, "cleanup_pending": False}
            except (OSError, ValueError, TypeError, KeyError):
                return {"status": "unknown", "operation_id": known.get("operation_id"),
                        "index_version": self.version, "scope": dict(known.get("scope") or {}),
                        "reason": "INDEX_SAVE_STATE_UNREADABLE", "cleanup_pending": False}

    def blocked(self):
        state = self.status()
        return state["status"] not in ("idle", "committed", "not_committed") or state.get("cleanup_pending", False)

    def reserve(self, scope, input_identity):
        """Persist the original input identity before entering a paid adapter."""
        with atomic_io.path_lock(self.path):
            if self.blocked():
                raise IndexSaveError(self.status())
            current = _read(self.path)
            row = {"v": 1, "operation_id": "index-save-" + uuid.uuid4().hex, "index_version": self.version,
                   "scope": dict(scope), "input_identity": input_identity,
                   "base_sha256": _sha(current) if current is not None else None}
            self.attempt_memory = row
            try:
                os.makedirs(os.path.dirname(self.path), exist_ok=True)
                atomic_io.write_bytes_atomic(self.attempt_path, _json_bytes(row))
            except OSError as exc:
                self.finish_attempt(row, "not_started")
                raise IndexSaveError(self.status()) from exc
            return row

    def _remove_attempt(self, operation_id, expected_raw=None):
        if expected_raw is not None and _read(self.attempt_path) != expected_raw:
            raise IndexSaveError({'status': 'conflict', 'reason': 'INDEX_HANDOFF_CONFLICT',
                                  'operation_id': operation_id, 'index_version': self.version})
        attempt = self._attempt()
        if attempt is not None and attempt["operation_id"] != operation_id:
            raise ValueError("different index attempt")
        atomic_io.remove_file(self.attempt_path)
        atomic_io.remove_file(self.attempt_path + ".tmp")
        self.attempt_memory = None

    def finish_attempt(self, attempt, outcome):
        """Only the original worker can attest not-started/failed/drop outcomes."""
        with atomic_io.path_lock(self.path):
            actual = self._attempt()
            if actual != attempt or outcome not in ("not_started", "failed", "dropped", "cancelled"):
                raise IndexSaveError(self.status())
            receipt = {"v": 1, "operation_id": attempt["operation_id"], "index_version": self.version,
                       "scope": dict(attempt["scope"]), "status": "not_committed", "outcome": outcome}
            self.last = receipt
            try:
                atomic_io.write_bytes_atomic(self.receipt_path, _json_bytes(receipt))
                self._remove_attempt(attempt["operation_id"])
            except (OSError, ValueError, TypeError):
                return {"status": "not_committed", "warning": "INDEX_SAVE_STATUS_PENDING"}
            return {"status": "not_committed", "outcome": outcome}

    def _finish(self, row):
        receipt = {"v": 1, "operation_id": row["operation_id"], "index_version": self.version,
                   "scope": dict(row["scope"]), "new_sha256": row["new_sha256"], "status": "committed"}
        self.last = receipt
        warning = None
        try:
            if row.get('producer_material') is not None:
                material = self._check_material(row['producer_material'], row)
                published = {'schema': 'index-material-commit/1', 'operation_id': row['operation_id'],
                    'scope': dict(row['scope']), 'new_sha256': row['new_sha256'], 'status': 'committed',
                    'producer_material': material}
                published['sha256'] = _digest(published)
                self._publish_immutable(self._material_path(row['operation_id']), _json_bytes(published))
            atomic_io.write_bytes_atomic(self.receipt_path, _json_bytes(receipt))
            atomic_io.remove_file(self.pending_path)
            atomic_io.remove_file(self.pending_path + ".tmp")
            self._remove_attempt(row["operation_id"])
            self.volatile = None
        except (OSError, ValueError, TypeError):
            warning = "INDEX_SAVE_STATUS_PENDING"
        return {"status": "committed", "operation_id": row["operation_id"], "index_version": self.version,
                "scope": dict(row["scope"]), "warning": warning}

    def _publish(self, row):
        current = _read(self.path)
        digest = _sha(current) if current is not None else None
        if digest not in (row["base_sha256"], row["new_sha256"]):
            raise IndexSaveError(self.status())
        if digest != row["new_sha256"]:
            try:
                atomic_io.write_bytes_atomic(self.path, base64.b64decode(row["payload_b64"]))
            except OSError as exc:
                # A primitive may have published before its caller observed an
                # error. Inspect bytes before declaring the result unresolved.
                if self.status()["status"] != "committed":
                    raise IndexSaveError(self.status()) from exc
        return self._finish(row)

    def _prepare(self, payload, scope=None, attempt=None, producer_binding=None):
        if not isinstance(payload, bytes) or len(payload) > MAX_BYTES:
            raise ValueError("index bytes must be frozen and within size limit")
        with atomic_io.path_lock(self.path):
            if attempt is not None:
                if self._attempt() != attempt or attempt["scope"] != (scope or {}):
                    raise IndexSaveError(self.status())
                pending, _ = self._pending()
                if pending is not None:
                    raise IndexSaveError(self.status())
            elif self.blocked():
                raise IndexSaveError(self.status())
            current = _read(self.path) if attempt is None else None
            row = {"v": 1, "operation_id": attempt["operation_id"] if attempt else "index-save-" + uuid.uuid4().hex, "index_version": self.version,
                   "scope": dict(scope or {}), "base_sha256": attempt["base_sha256"] if attempt else _sha(current) if current is not None else None,
                   "new_sha256": _sha(payload), "payload_b64": base64.b64encode(payload).decode("ascii")}
            if producer_binding is not None:
                material = deepcopy(producer_binding)
                material.update({'schema': 'memory-index-material/1', 'type': 'index_pending_reference', 'version': 1,
                    'operation_id': row['operation_id'], 'index_version': self.version, 'scope': dict(row['scope']),
                    'base_sha256': row['base_sha256'], 'new_sha256': row['new_sha256'], 'payload_bytes': len(payload),
                    'representation': 'mi-jsonl-normalized-round6/1'})
                material['sha256'] = _digest(material)
                self._check_material(material, row)
                row['producer_material'] = material
            self.volatile = row
            try:
                os.makedirs(os.path.dirname(self.path), exist_ok=True)
                atomic_io.write_bytes_atomic(self.pending_path, _json_bytes(row))
            except OSError as exc:
                raise IndexSaveError(self.status()) from exc
            return row

    def prepare(self, payload, scope, attempt, producer_binding):
        """Freeze final bounded bytes before the shared completed result; no publication."""
        return deepcopy(self._prepare(payload, scope, attempt, producer_binding)['producer_material'])

    def publish_prepared(self, material, scope):
        self._check_material(material)
        return self.recover(material['operation_id'], scope, producer_material=material)

    def save(self, payload, scope=None, attempt=None):
        # Existing direct/local callers keep their original one-call contract.
        with atomic_io.path_lock(self.path):
            return self._publish(self._prepare(payload, scope, attempt))

    def recover(self, operation_id, scope, *, producer_material=None):
        with atomic_io.path_lock(self.path):
            row, _ = self._pending()
            if not row:
                state = self.status()
                if state.get("operation_id") and state.get("scope") != scope:
                    raise IndexSaveError({**state, "reason": "INDEX_SAVE_SCOPE_CHANGED"})
                if (state.get("operation_id") != operation_id or state["status"] not in ("committed", "not_committed")
                        or state.get("scope") != scope):
                    raise IndexSaveError({**state, "status": "unknown"})
                if state.get("cleanup_pending"):
                    self._remove_attempt(operation_id)
                return {**state, "cleanup_pending": False}
            if row["operation_id"] != operation_id or row["scope"] != scope:
                raise IndexSaveError({**self.status(), "reason": "INDEX_SAVE_SCOPE_CHANGED"})
            if row.get('producer_material') is not None:
                if producer_material != row['producer_material']:
                    raise IndexSaveError({**self.status(), 'reason': 'INDEX_PRODUCER_PROOF_REQUIRED'})
                self._check_material(producer_material, row)
            # If only a prepared temporary/in-memory intent survived, make its
            # exact bytes durable before touching the active index.
            try:
                os.makedirs(os.path.dirname(self.path), exist_ok=True)
                atomic_io.write_bytes_atomic(self.pending_path, _json_bytes(row))
            except OSError as exc:
                raise IndexSaveError(self.status()) from exc
            return self._publish(row)
