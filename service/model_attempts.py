"""Durable, game-local upstream claims. Recovery publishes audits only, never models.

The caller owns the Host lock. Path locks also coordinate journal readers/writers;
each upstream attempt has one immutable input and at most one immutable result.
"""
from copy import deepcopy
from dataclasses import asdict, is_dataclass
import hashlib
import json
import os
import re
import uuid

from atomic_io import _bounded_fs, path_lock, read_bytes, write_bytes_atomic
from . import events as ev

SCHEMA = "model-attempts/1"
MAX_PART = 8 * 1024 * 1024
MAX_FILE = 32 * 1024 * 1024
MAX_ATTEMPTS = 16
_OWNER = re.compile(r"^[a-z][a-z0-9_.-]{0,63}$")
_BRANCH = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
_HEX = re.compile(r"^[a-f0-9]{64}$")


class ModelAttemptError(Exception):
    def __init__(self, code, detail, **extra):
        super().__init__(detail)
        self.code, self.status, self.detail, self.extra = code, 409, detail, extra


def _bytes(value, limit=MAX_FILE):
    try:
        raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    except (TypeError, ValueError, OverflowError) as exc:
        raise ModelAttemptError("MODEL_ATTEMPT_INVALID", "调用记录无法保存为固定本地内容。") from exc
    if len(raw) > limit:
        raise ModelAttemptError("MODEL_ATTEMPT_TOO_LARGE", "本次调用记录超过本地保存上限。")
    return raw


def _sha(value):
    return hashlib.sha256(_bytes(value)).hexdigest()


def _plain(result):
    if is_dataclass(result):
        return asdict(result)
    if isinstance(result, dict):
        return deepcopy(result)
    raise ModelAttemptError("MODEL_ATTEMPT_INVALID", "模型结果类型无效。")


class ModelAttempts:
    def __init__(self, game_dir, game_id):
        self.game_id = game_id
        self.root = os.path.join(os.path.abspath(game_dir), "model_calls")

    def _binding(self, scope, owner, operation_key):
        if (not isinstance(scope, dict) or set(scope) != {"game_id", "branch_id"}
                or scope.get("game_id") != self.game_id
                or not isinstance(scope.get("branch_id"), str) or not _BRANCH.fullmatch(scope["branch_id"])
                or not isinstance(owner, str) or not _OWNER.fullmatch(owner)
                or not isinstance(operation_key, str) or not operation_key.strip() or len(operation_key) > 512):
            raise ModelAttemptError("MODEL_ATTEMPT_INVALID", "调用身份或原手札范围无效。")
        return {"scope": dict(scope), "owner": owner, "operation_key": operation_key}

    def _path(self, binding):
        return os.path.join(self.root, _sha(binding) + ".json")

    @staticmethod
    def _validate(row):
        if (not isinstance(row, dict) or row.get("schema") != SCHEMA or not isinstance(row.get("binding"), dict)
                or not isinstance(row.get("attempts"), list) or not 1 <= len(row["attempts"]) <= MAX_ATTEMPTS):
            raise ValueError("invalid journal")
        for n, item in enumerate(row["attempts"], 1):
            if (not isinstance(item, dict) or item.get("attempt") != n or not isinstance(item.get("attempt_id"), str)
                    or not re.fullmatch(r"[a-f0-9]{32}", item["attempt_id"])
                    or item.get("phase") not in ("claimed", "result_ready", "audit_committed")
                    or _sha(item.get("input_identity")) != item.get("input_sha256")):
                raise ValueError("invalid attempt")
            if item["phase"] != "claimed":
                if (_sha({"result": item.get("result"), "audits": item.get("audits")}) != item.get("result_sha256")
                        or not isinstance(item.get("audits"), list)
                        or any(a.get("type") != "model.call_recorded" for a in item["audits"])):
                    raise ValueError("invalid frozen result")

    def _decode(self, raw, path, binding=None):
        try:
            if len(raw) > MAX_FILE:
                raise ValueError("oversized journal")
            row = json.loads(raw)
            self._validate(row)
            real = self._binding(**row["binding"])
            if self._path(real) != path or (binding is not None and real != binding):
                raise ValueError("journal identity mismatch")
            return row
        except Exception as exc:
            if isinstance(exc, ModelAttemptError) and exc.code == "MODEL_ATTEMPT_INVALID":
                pass
            raise ModelAttemptError("MODEL_ATTEMPT_UNREADABLE", "原调用记录需要核对；本次不会重新调用模型。") from exc

    def _read(self, path, binding=None):
        try:
            raw = read_bytes(path)
        except FileNotFoundError:
            raw = None
        except OSError as exc:
            raise ModelAttemptError("MODEL_ATTEMPT_UNREADABLE", "原调用记录暂时无法读取；本次不会重新调用模型。") from exc
        row = self._decode(raw, path, binding) if raw is not None else None
        try:
            prepared_raw = read_bytes(path + ".tmp")
        except FileNotFoundError:
            return row
        except OSError as exc:
            raise ModelAttemptError("MODEL_ATTEMPT_UNREADABLE", "原调用临时记录暂时无法读取；本次不会重新调用模型。") from exc
        if prepared_raw == raw:
            return row
        prepared = self._decode(prepared_raw, path, binding)
        base_sha = hashlib.sha256(raw).hexdigest() if raw is not None else None
        if prepared.get("base_sha256") != base_sha:
            raise ModelAttemptError("MODEL_ATTEMPT_CONFLICT", "原调用的固定临时记录与当前基底不同，已保留待核对。")
        prepared["_prepared"] = True
        return prepared

    def _write(self, path, row):
        row.pop("_prepared", None)
        try:
            previous = read_bytes(path)
        except FileNotFoundError:
            previous = None
        row["base_sha256"] = hashlib.sha256(previous).hexdigest() if previous is not None else None
        raw = _bytes(row)
        try:
            os.makedirs(self.root, exist_ok=True)
            write_bytes_atomic(path, raw)
        except OSError as exc:
            raise ModelAttemptError("MODEL_ATTEMPT_SAVE_PENDING", "调用记录仍待本地保存；本次不会重新调用模型。",
                                    operation_id=os.path.basename(path)[:-5]) from exc

    @staticmethod
    def _claim(binding, item):
        return {**deepcopy(binding), "operation_id": _sha(binding), "attempt_id": item["attempt_id"], "attempt": item["attempt"]}

    def _claimed(self, claim):
        if not isinstance(claim, dict):
            raise ModelAttemptError("MODEL_ATTEMPT_INVALID", "缺原调用认领。")
        binding = self._binding(claim.get("scope"), claim.get("owner"), claim.get("operation_key"))
        if claim.get("operation_id") != _sha(binding):
            raise ModelAttemptError("MODEL_ATTEMPT_INVALID", "原调用认领身份不一致。")
        path = self._path(binding)
        row = self._read(path, binding)
        item = next((x for x in (row or {}).get("attempts", []) if self._claim(binding, x) == claim), None)
        if item is None:
            raise ModelAttemptError("MODEL_ATTEMPT_NOT_FOUND", "找不到这次原调用认领。")
        return path, row, item

    def reserve(self, scope, *, owner, operation_key, input_identity, audit_base=None, previous_claim=None, retry_reason=None):
        from .model_layer import can_retry, delivery_of
        binding = self._binding(scope, owner, operation_key)
        if not isinstance(input_identity, dict) or not isinstance(audit_base or {}, dict):
            raise ModelAttemptError("MODEL_ATTEMPT_INVALID", "原调用输入身份无效。")
        _bytes(input_identity, MAX_PART)
        _bytes(audit_base or {}, MAX_PART)
        path = self._path(binding)
        with path_lock(path):
            row = self._read(path, binding)
            if row is not None:
                if row.get("_prepared"):
                    raise ModelAttemptError("MODEL_AUDIT_PENDING", "原调用已有固定临时结果，请先只补本地文件。",
                                            query_original=True, save=self._public(row))
                if previous_claim is None:
                    raise ModelAttemptError("MODEL_REQUEST_RECORDED", "这次请求已有记录。请查询原结果；新的生成需明确另开请求。",
                                            query_original=True, save=self._public(row))
                _, _, previous = self._claimed(previous_claim)
                if (previous_claim.get("operation_id") != _sha(binding) or previous is not row["attempts"][-1]
                        and previous.get("attempt_id") != row["attempts"][-1]["attempt_id"]):
                    raise ModelAttemptError("MODEL_ATTEMPT_CONFLICT", "重试认领不是本次最后的原调用。")
                result = previous.get("result") or {}
                is_repair = (retry_reason == "repair" and delivery_of(result)["state"] == "completed"
                             and any((a.get("payload") or {}).get("status") == "invalid_output" for a in previous.get("audits", [])))
                if (previous.get("phase") == "claimed" or
                        not (retry_reason == "transport_retry" and can_retry(result) or is_repair)):
                    raise ModelAttemptError("MODEL_OUTCOME_UNKNOWN", "原调用不具备安全重试证据，请先查询原结果。")
            elif previous_claim is not None or retry_reason is not None:
                raise ModelAttemptError("MODEL_ATTEMPT_NOT_FOUND", "缺少原调用，不能认领其自动重试。")
            else:
                row = {"schema": SCHEMA, "binding": binding, "attempts": []}
            if len(row["attempts"]) >= MAX_ATTEMPTS:
                raise ModelAttemptError("MODEL_ATTEMPT_LIMIT", "本次调用已达到有界尝试上限。")
            item = {"attempt_id": uuid.uuid4().hex, "attempt": len(row["attempts"]) + 1,
                    "phase": "claimed", "input_identity": deepcopy(input_identity),
                    "input_sha256": _sha(input_identity), "audit_base": deepcopy(audit_base or {})}
            row["attempts"].append(item)
            self._write(path, row)
            return self._claim(binding, item)

    def store_result(self, claim, result, audits):
        from .model_layer import delivery_of
        binding = self._binding(claim.get("scope"), claim.get("owner"), claim.get("operation_key"))
        path = self._path(binding)
        with path_lock(path):
            _, row, item = self._claimed(claim)
            frozen = _plain(result)
            frozen["delivery"] = delivery_of(frozen)
            # Return the same JSON value that a cold reader will load, so the
            # event log and its fixed audit keep identical payload shapes.
            frozen = json.loads(_bytes(frozen))
            if not isinstance(audits, list) or any(not isinstance(a, dict) or a.get("type") != "model.call_recorded" for a in audits):
                raise ModelAttemptError("MODEL_ATTEMPT_INVALID", "本地调用恢复只接受实际模型审计。")
            saved = json.loads(_bytes(audits, MAX_PART))
            previous = item.get("audits") or []
            for n, audit in enumerate(saved):
                audit.setdefault("event_id", previous[n]["event_id"] if n < len(previous) else ev.new_ulid())
                payload = audit.setdefault("payload", {})
                payload.update(model_attempt_id=item["attempt_id"], model_attempt_call_index=n)
            _bytes(saved, MAX_PART)
            result_sha = _sha({"result": frozen, "audits": saved})
            if item["phase"] != "claimed":
                if item["result_sha256"] != result_sha:
                    raise ModelAttemptError("MODEL_ATTEMPT_CONFLICT", "原调用已有不同的固定结果，已保留原记录。")
            else:
                item.update(phase="result_ready", result=frozen, audits=saved, result_sha256=result_sha)
                self._write(path, row)
            return {"claim": deepcopy(claim), "audits": deepcopy(item["audits"]),
                    "delivery": deepcopy(frozen["delivery"]), "save": self._public(row)}

    def mark_committed(self, claim, events):
        path = self._path(self._binding(claim.get("scope"), claim.get("owner"), claim.get("operation_key")))
        with path_lock(path):
            self.publish_prepared(claim)
            _, row, item = self._claimed(claim)
            if item["phase"] == "claimed":
                raise ModelAttemptError("MODEL_OUTCOME_UNKNOWN", "这次调用还没有可核对的固定结果。")
            actual = {e.get("event_id"): e for e in events if isinstance(e, dict)}
            for audit in item["audits"]:
                event = actual.get(audit["event_id"])
                if (event is None or event.get("type") != "model.call_recorded"
                        or event.get("payload") != audit.get("payload")
                        or event.get("branch_id") != claim["scope"]["branch_id"]):
                    raise ModelAttemptError("MODEL_AUDIT_PENDING", "原调用审计仍待本地保存。")
            if item["phase"] != "audit_committed":
                item.update(phase="audit_committed", audit_event_ids=[a["event_id"] for a in item["audits"]])
                self._write(path, row)
            return self._public(row)

    def publish_prepared(self, claim):
        """Validate the frozen temporary against its exact base, then rename it."""
        path = self._path(self._binding(claim.get("scope"), claim.get("owner"), claim.get("operation_key")))
        with path_lock(path):
            _, row, _ = self._claimed(claim)
            if row.get("_prepared"):
                try:
                    _bounded_fs(lambda: os.replace(path + ".tmp", path))
                except OSError as exc:
                    raise ModelAttemptError("MODEL_ATTEMPT_SAVE_PENDING", "原调用结果仍待本地恢复；本次不调用模型。") from exc
            return self._public(self._read(path))

    @staticmethod
    def _public(row):
        from .model_layer import delivery_of
        item = row["attempts"][-1]
        delivery = delivery_of(item.get("result") or {"status": "failed"})
        identity = item.get("input_identity") or {}
        correlation = {key: identity[key] for key in ("request_id", "causation_id", "index_operation_id", "index_version")
                       if isinstance(identity.get(key), str) and len(identity[key]) <= 512}
        return {**deepcopy(row["binding"]), "operation_id": _sha(row["binding"]),
                "attempt_id": item["attempt_id"], "attempt": item["attempt"], "phase": item["phase"],
                "model_outcome": delivery["state"], "delivery": delivery,
                "model_status": (item.get("result") or {}).get("status"),
                "model_started": None if item["phase"] == "claimed" else delivery["state"] != "not_sent",
                "audit_pending": item["phase"] == "result_ready", "correlation": correlation,
                "persistence": "prepared_temp" if row.get("_prepared") else "durable",
                "cleanup_pending": bool(row.get("_prepared")),
                "retry_automatically": False}

    def entries(self, scope, *, owner=None, operation_key=None, request_id=None):
        if scope.get("game_id") != self.game_id:
            raise ModelAttemptError("MODEL_ATTEMPT_INVALID", "原调用属于另一份手札。")
        if owner is not None and operation_key is not None:
            binding = self._binding(scope, owner, operation_key)
            paths = [self._path(binding)]
        else:
            try:
                names = {name[:-4] if name.endswith(".json.tmp") else name for name in os.listdir(self.root)}
                paths = [os.path.join(self.root, name) for name in names
                         if name.endswith(".json") and _HEX.fullmatch(name[:-5])]
            except FileNotFoundError:
                paths = []
        rows = []
        for path in sorted(paths):
            with path_lock(path):
                row = self._read(path)
            if row is None:
                continue
            binding = row["binding"]
            if (binding["scope"] != scope or owner is not None and binding["owner"] != owner
                    or operation_key is not None and binding["operation_key"] != operation_key):
                continue
            if request_id is not None and not any(
                    (a.get("input_identity") or {}).get("request_id") == request_id for a in row["attempts"]):
                continue
            rows.append(row)
        return deepcopy(rows)

    def status(self, scope, *, owner=None, operation_key=None, request_id=None):
        return [self._public(row) for row in self.entries(scope, owner=owner, operation_key=operation_key, request_id=request_id)]
