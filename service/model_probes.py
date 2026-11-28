"""Host-local, single-operation connection probes with durable unknown outcomes."""
from copy import deepcopy
from dataclasses import asdict
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re

from atomic_io import _bounded_fs, path_lock, read_bytes, write_bytes_atomic
from . import config, model_layer
from .model_roles import PURPOSES, digest, message_options, resolve_role

MAX_FILE = 256 * 1024
MAX_RECORDS = 2048
RID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,95}$")
HEX = re.compile(r"^[a-f0-9]{64}$")
FIXED_INPUT = "Connection check. Reply OK."


def _credentials(adapter):
    describe = getattr(adapter, "credential_status", None)
    if callable(describe):
        return describe()
    lookup = getattr(adapter, "_resolve_key", None)
    key, error = lookup() if callable(lookup) else (None, None)
    return "missing" if error else "present" if key else "not_required"


class ProbeError(Exception):
    def __init__(self, code, detail, status=409):
        self.code, self.detail, self.status = code, detail, status
        super().__init__(detail)


def raw(value):
    try:
        result = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise ProbeError("PROBE_RECORD_INVALID", "连接测试记录需要核对。") from exc
    if len(result) > MAX_FILE:
        raise ProbeError("PROBE_RECORD_LIMIT", "连接测试记录超过本地上限，原调用保持待查。")
    return result


def fs_path(path):
    value = os.path.abspath(os.fspath(path))
    if os.name == "nt" and not value.startswith("\\\\?\\"):
        return "\\\\?\\UNC\\" + value[2:] if value.startswith("\\\\") else "\\\\?\\" + value
    return value


class ProbeJournal:
    def __init__(self, data_dir):
        self.root = os.path.join(os.path.abspath(data_dir), "settings", "model-probes")

    def path(self, rid):
        if not isinstance(rid, str) or not RID.fullmatch(rid) or ".." in rid:
            raise ProbeError("PROBE_REQUEST_INVALID", "连接测试编号需要检查。", 422)
        return os.path.join(self.root, hashlib.sha256(rid.encode()).hexdigest() + ".json")

    def _decode(self, data, path):
        try:
            if len(data) > MAX_FILE:
                raise ValueError()
            row = json.loads(data)
            if (row.get("schema") != "host-model-probe/1" or self.path(row["request_id"]) != path
                    or row.get("phase") not in ("claimed", "result_ready") or not isinstance(row.get("identity"), dict)
                    or digest(row["identity"]) != row.get("identity_sha256")):
                raise ValueError()
            identity = row["identity"]
            fields = {"purpose", "configuration_sha", "credential_epoch", "model", "dimensions", "fixed_input_sha256"}
            # Old identities stay byte-for-byte meaningful: do not add a missing
            # parameter field or change the original identity digest on read.
            if (set(identity) not in (fields, fields | {"request_parameters"})
                    or identity["purpose"] not in PURPOSES or not HEX.fullmatch(str(identity["configuration_sha"]))
                    or not re.fullmatch(r"[a-f0-9]{32}", str(identity["credential_epoch"]))
                    or identity["fixed_input_sha256"] != hashlib.sha256(FIXED_INPUT.encode()).hexdigest()
                    or not isinstance(row.get("claimed_at"), str)):
                raise ValueError()
            if "request_parameters" in identity:
                parameters = identity["request_parameters"]
                if not isinstance(parameters, dict):
                    raise ValueError()
                if identity["purpose"] == "embedding":
                    if parameters:
                        raise ValueError()
                else:
                    if 'max_output_tokens' not in parameters or set(parameters) - {'max_output_tokens', 'thinking', 'output_config', 'reasoning_effort'}:
                        raise ValueError()
                    value = parameters["max_output_tokens"]
                    # None records an omitted wire parameter, not a null saved
                    # role option. Explicit values follow the role contract.
                    if value is not None and (type(value) is not int or not 0 < value <= 9007199254740991):
                        raise ValueError()
                    # Request parameters can use the HTTP effort vocabulary;
                    # the selected adapter applies its own protocol mapping.
                    message_options({k: v for k, v in parameters.items() if v is not None}, 'google_vertex')
                    if 'reasoning_effort' in parameters:
                        effort = parameters['reasoning_effort']
                        if (not isinstance(effort, str) or not effort.strip() or effort != effort.strip()
                                or len(effort) > 256 or re.search(r'[\x00-\x1f\x7f]', effort)):
                            raise ValueError()
            if row["phase"] == "result_ready" and (not isinstance(row.get("result"), dict) or digest(row["result"]) != row.get("material_sha256")):
                raise ValueError()
            return row
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            raise ProbeError("PROBE_RECORD_UNREADABLE", "原连接测试记录需要核对，本次不会重新测试。") from exc

    def read(self, rid):
        path = self.path(rid)
        with path_lock(path):
            try:
                previous = read_bytes(fs_path(path))
            except FileNotFoundError:
                previous = None
            row = self._decode(previous, path) if previous is not None else None
            try:
                prepared = read_bytes(fs_path(path + ".tmp"))
            except FileNotFoundError:
                prepared = None
            if prepared is not None:
                candidate = self._decode(prepared, path)
                if candidate.get("base_sha256") != (hashlib.sha256(previous).hexdigest() if previous is not None else None):
                    raise ProbeError("PROBE_BASE_CHANGED", "原测试文件已变化，请保留材料核对。")
                if row is not None and candidate["identity"] != row["identity"]:
                    raise ProbeError("PROBE_RECORD_CONFLICT", "原测试身份不同，已有记录保持。")
                row = candidate
                row = {**row, "prepared_temp": True}
            return row

    def claim(self, rid, identity):
        path = self.path(rid)
        with path_lock(path):
            prior = self.read(rid)
            if prior is not None:
                return prior, False
            os.makedirs(fs_path(self.root), exist_ok=True)
            names = {name.removesuffix(".tmp") for name in os.listdir(fs_path(self.root)) if name.endswith((".json", ".json.tmp"))}
            if len(names) >= MAX_RECORDS:
                raise ProbeError("PROBE_HISTORY_FULL", "连接测试记录已满，请先保留并核对本地记录；本次没有发送。")
            row = {"schema": "host-model-probe/1", "request_id": rid, "phase": "claimed", "identity": deepcopy(identity),
                "identity_sha256": digest(identity), "claimed_at": datetime.now(timezone.utc).isoformat()}
            encoded = raw(row)
            self._decode(encoded, path)  # The writer must satisfy its reader before any upstream call.
            # Exclusive creation prevents another Host process from claiming this ID.
            try:
                with open(fs_path(path), "xb") as stream:
                    stream.write(encoded); stream.flush(); os.fsync(stream.fileno())
            except FileExistsError:
                return self.read(rid), False
            except OSError as exc:
                raise ProbeError("PROBE_CLAIM_PENDING", "测试认领未可靠保存，本次没有发送；请先查询原编号。", 503) from exc
            return row, True

    def store(self, rid, identity_sha, result):
        path = self.path(rid)
        with path_lock(path):
            row = self.read(rid)
            if not row or row["identity_sha256"] != identity_sha:
                raise ProbeError("PROBE_RECORD_CONFLICT", "原测试身份不同，已有记录保持。")
            if row["phase"] != "claimed":
                if row["material_sha256"] != digest(result):
                    raise ProbeError("PROBE_RECORD_CONFLICT", "原测试已有不同结果，已有记录保持。")
                return row
            previous = read_bytes(fs_path(path))
            row = {**row, "phase": "result_ready", "result": deepcopy(result), "material_sha256": digest(result),
                "base_sha256": hashlib.sha256(previous).hexdigest()}
            row.pop("prepared_temp", None)
            try:
                write_bytes_atomic(fs_path(path), raw(row))
            except OSError as exc:
                raise ProbeError("PROBE_RESULT_SAVE_PENDING", "测试已经返回，本地记录待收好；请查询原编号，不会重新测试。", 503) from exc
            return row

    def recover(self, rid, expected):
        path = self.path(rid)
        with path_lock(path):
            row = self.read(rid)
            if row is None or row["phase"] != "result_ready" or row.get("material_sha256") != expected:
                raise ProbeError("PROBE_MATERIAL_UNAVAILABLE", "没有匹配的固定结果可恢复；原调用继续保留待查。")
            if row.get("prepared_temp"):
                _bounded_fs(lambda: os.replace(fs_path(path + ".tmp"), fs_path(path)))
            return self.read(rid)

    def latest(self):
        try:
            names = {name.removesuffix(".tmp") for name in os.listdir(fs_path(self.root)) if name.endswith((".json", ".json.tmp"))}
        except FileNotFoundError:
            return {}
        rows = []
        for name in names:
            path = os.path.join(self.root, name)
            try:
                data = read_bytes(fs_path(path))
                row = self._decode(data, path)
            except FileNotFoundError:
                data = read_bytes(fs_path(path + ".tmp"))
                row = self._decode(data, path)
            rows.append(self.read(row["request_id"]))
        latest = {}
        for row in sorted(rows, key=lambda x: x["claimed_at"]):
            latest[row["identity"]["purpose"]] = row
        return latest


class PurposeProbes:
    def __init__(self, host, adapter_factory=None):
        self.host, self.journal = host, ProbeJournal(host.data_dir)
        self.adapter_factory = adapter_factory or model_layer.adapter_from_config
        self.active, self.pending_cancellations = {}, set()

    def _public(self, row):
        from .model_diagnostics import reported_model, http_status, error_detail, provider_error, request_summary, public_text
        identity = row["identity"]
        current = resolve_role(self.host.host_config, identity["purpose"])
        result = row.get("result") or {}
        meta = result.get('provider_meta') or {}
        kimi = meta.get('adapter') == 'kimi_cli' or result.get('provider') == 'kimi_cli'
        cli_meta = {key: deepcopy(meta[key]) for key in ('adapter', 'protocol', 'expected_cli_version',
            'reported_cli_version', 'selected_model', 'reported_model', 'restrictions_requested',
            'context_usage', 'cleanup_confirmed', 'completion_basis', 'provider_failure_visibility')
                    if key in meta} if kimi else None
        detail = (public_text((result.get('error') or {}).get('detail')) if kimi and result.get('error')
                  else error_detail(result))
        delivery = model_layer.delivery_of(result or {"status": "failed"})
        credential_scope = result.get('credential_scope', 'host_key_store')
        return {"request_id": row["request_id"], "purpose": identity["purpose"], "phase": row["phase"],
            "configuration_sha": identity["configuration_sha"], "configuration_matches_current": identity["configuration_sha"] == current["configuration_sha"],
            "credentials_match_current": identity["credential_epoch"] == self.host.credential_epoch,
            "delivery": delivery, "provider_status": result.get("status"), "provider_request_id": result.get("provider_request_id"),
            "usage": deepcopy(result.get("usage")), "latency_ms": result.get("latency_ms"), "probe_ok": result.get("probe_ok", False),
            'provider': result.get('provider') or meta.get('adapter'),
            'selected_model': meta.get('selected_model') if kimi else None, 'provider_meta': cli_meta,
            'credential_scope': credential_scope, 'cli_login_verified': False if kimi else None,
            "requested_model": identity["model"], "reported_model": reported_model(result),
            "observed_model": reported_model(result), "http_status": http_status(result), "error_detail": detail,
            'provider_error': provider_error(result), 'request_summary': request_summary(result),
            "requested_dimensions": identity["dimensions"], "observed_dimensions": result.get("dimensions"),
            "error_code": result.get("probe_error") or (result.get("error") or {}).get("code") or (result.get("error") or {}).get("kind"),
            "local_recovery": {"material_sha256": row["material_sha256"]} if row.get("prepared_temp") and row["phase"] == "result_ready" else None,
            "retry_automatically": False}

    def describe(self):
        with self.host.lock:
            latest = self.journal.latest()
            purposes = []
            for purpose in PURPOSES:
                selected = resolve_role(self.host.host_config, purpose)
                provider = selected.get("provider") or {}
                credentials = "unavailable"
                public = {k: deepcopy(provider.get(k)) for k in ("id", "kind", "base_url", "key_ref")} if provider else None
                if public is not None and provider.get("options"):
                    public["options"] = deepcopy(provider["options"])
                if selected["state"] == "ready":
                    adapter, _ = self.adapter_factory(self.host.host_config, purpose=purpose, secrets_lookup=self.host.secret_lookup)
                    credentials = _credentials(adapter)
                    hint = getattr(adapter, "project_hint", None)
                    if callable(hint) and not provider.get("options", {}).get("project_id"):
                        value = hint()
                        if value:
                            selected["project_id_hint"] = value
                purposes.append({**{k: deepcopy(v) for k, v in selected.items() if k != "provider"},
                    "provider": public,
                    "credentials": credentials, "latest_probe": self._public(latest[purpose]) if purpose in latest else None})
            return {"ok": True, "purposes": purposes}

    def status(self, rid):
        with self.host.lock:
            row = self.journal.read(rid)
            if row is None:
                raise ProbeError("PROBE_NOT_FOUND", "没有找到这次连接测试。", 404)
            return {"ok": True, "probe": self._public(row)}

    def cancel(self, rid):
        # journal.path validates the RID without starting a model or creating a file.
        self.journal.path(rid)
        with self.host.lock:
            row, token = self.journal.read(rid), self.active.get(rid)
            if token is not None:
                token.cancel()
            elif row is None:
                if len(self.pending_cancellations) >= 128 and rid not in self.pending_cancellations:
                    raise ProbeError('PROBE_CANCEL_LIMIT', '待关联的测试取消已满，请先查询原请求。')
                self.pending_cancellations.add(rid)
            return {'ok': True, 'request_id': rid,
                    'cancellation_requested': token is not None or row is None, 'running': token is not None,
                    'probe': self._public(row) if row is not None else None}

    def cancel_all(self):
        with self.host.lock:
            for token in self.active.values():
                token.cancel()

    def start(self, body):
        if not isinstance(body, dict) or set(body) != {"request_id", "purpose", "configuration_sha"} or body.get("purpose") not in PURPOSES or not HEX.fullmatch(str(body.get("configuration_sha") or "")):
            raise ProbeError("PROBE_REQUEST_INVALID", "请从已保存的用途配置发起测试。", 422)
        rid = body["request_id"]
        with self.host.lock:
            prior = self.journal.read(rid)
            if prior is not None:
                if any(prior["identity"].get(k) != body[k] for k in ("purpose", "configuration_sha")):
                    raise ProbeError("PROBE_REQUEST_RECORDED", "这个编号已用于原配置，请查原结果；新测试需要新编号。")
                return {"ok": True, "recorded": True, "probe": self._public(prior)}
            if getattr(self.host, "shutting_down", False):
                raise ProbeError("HOST_CLOSING", "应用正在关闭，本次没有开始连接测试。")
            selected = resolve_role(self.host.host_config, body["purpose"])
            if selected["state"] != "ready":
                raise ProbeError("PURPOSE_CONFIG_INVALID", "这个用途的配置尚未就绪，请先保存并检查缺项。")
            if selected["configuration_sha"] != body["configuration_sha"]:
                raise ProbeError("PROBE_CONFIG_CHANGED", "这个用途的配置已经变化，请刷新后再明确测试。")
            ref = (selected.get("provider") or {}).get("key_ref") or {}
            key = self.host.secret_lookup(ref.get("name"))
            adapter, _ = self.adapter_factory(deepcopy(self.host.host_config), purpose=body["purpose"],
                secrets_lookup=lambda name: key if name == ref.get("name") else None)
            if adapter is None or _credentials(adapter) == "missing":
                raise ProbeError("PROBE_KEY_UNAVAILABLE", "这个连接的密钥尚未可用，本次没有发送。")
            token = model_layer.CancelToken()
            if rid in self.pending_cancellations:
                token.cancel()
            request = None if body["purpose"] == "embedding" else model_layer.prepare_request(adapter,
                model_layer.ModelRequest(provider=getattr(adapter, "provider", "unknown"), model=selected["model"],
                    system="Connection diagnostic only.", user=FIXED_INPUT,
                    purpose=body['purpose'] if getattr(adapter, 'provider', None) == 'kimi_cli' else 'connection_probe',
                    idempotency_key=rid, stream=True, timeout_ms=config.MODEL_PROBE_TIMEOUT_MS, cancel_token=token))
            parameters = ({'max_output_tokens': request.max_output_tokens,
                           **{name: deepcopy(getattr(request, name)) for name in ('thinking', 'output_config', 'reasoning_effort')
                              if getattr(request, name) is not None}} if request is not None else {})
            identity = {"purpose": body["purpose"], "configuration_sha": selected["configuration_sha"],
                "credential_epoch": self.host.credential_epoch, "model": selected["model"], "dimensions": selected["dimensions"],
                "request_parameters": parameters,
                "fixed_input_sha256": hashlib.sha256(FIXED_INPUT.encode()).hexdigest()}
            row, created = self.journal.claim(rid, identity)
            if not created:
                return {"ok": True, "recorded": True, "probe": self._public(row)}
            self.active[rid] = token
            self.pending_cancellations.discard(rid)
        try:
            if token.cancelled:
                result = model_layer.ModelResult(status='cancelled', model=selected['model'],
                    error={'kind': 'cancelled', 'detail': '本次测试在发送前取消，未调用模型。'},
                    delivery=model_layer.delivery_info('not_sent', 'probe_cancelled_before_send'))
                saved, valid = asdict(result), False
            elif body["purpose"] == "embedding":
                result = adapter.embed([FIXED_INPUT], cancel_token=token, timeout_ms=config.MODEL_PROBE_TIMEOUT_MS)
                saved = asdict(result)
                vectors = saved.pop("vectors", [])
                valid = len(vectors) == 1 and bool(vectors[0]) and all(type(v) in (float, int) and math.isfinite(v) for v in vectors[0])
                valid = valid and (selected["dimensions"] is None or result.dimensions == selected["dimensions"])
                saved.update(vector_count=len(vectors), vectors_sha256=digest(vectors))
                saved["probe_error"] = "DIMENSIONS_MISMATCH" if result.status == "ok" and not valid else None
            else:
                result = adapter.call(request)
                saved, valid = asdict(result), True
                saved["request_parameters"] = deepcopy(parameters)
            saved["delivery"] = model_layer.delivery_of(result)
            saved["probe_ok"] = valid and result.status == "ok" and saved["delivery"]["state"] == "completed"
        except Exception as exc:
            saved = {"status": "failed", "delivery": model_layer.delivery_info("outcome_unknown", "probe_adapter_exception"),
                "error": {"kind": "transport", "detail": type(exc).__name__}, "probe_ok": False}
        saved['provider'] = getattr(adapter, 'provider', 'unknown')
        if getattr(adapter, 'auth_mode', None) == 'adc':
            saved['credential_scope'] = 'gcloud_adc'
        with self.host.lock:
            self.active.pop(rid, None)
            frozen = self.journal.store(rid, row["identity_sha256"], saved)
            return {"ok": True, "probe": self._public(frozen)}

    def recover(self, rid, body):
        if not isinstance(body, dict) or set(body) != {"expected_material_sha256"} or not HEX.fullmatch(str(body.get("expected_material_sha256") or "")):
            raise ProbeError("PROBE_REQUEST_INVALID", "固定测试材料的标识需要检查。", 422)
        with self.host.lock:
            row = self.journal.recover(rid, body["expected_material_sha256"])
            return {"ok": True, "local_only": True, "model_calls": 0, "probe": self._public(row)}
