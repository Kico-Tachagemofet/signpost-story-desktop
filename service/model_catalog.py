"""Explicit, inference-free model discovery. No settings or probe journal writes."""
from copy import deepcopy
import json
import re

import httpx

from .model_diagnostics import error_detail
from .model_roles import (NAME, PURPOSES, KIMI_PURPOSES, CLI_KINDS, HTTP_KINDS, EMBEDDING_KINDS,
                          connection_base, connection_options, provider_capabilities)
from .model_layer import CancelToken, make_adapter, local_http_setup_error, delivery_info

MAX_BYTES = 1024 * 1024
VERTEX_GEMINI = (
    ("gemini-2.5-pro", "Gemini 2.5 Pro"), ("gemini-2.5-flash", "Gemini 2.5 Flash"),
    ("gemini-3.1-pro-preview", "Gemini 3.1 Pro Preview"), ("gemini-3-flash-preview", "Gemini 3 Flash Preview"),
)
VERTEX_CLAUDE = (
    ("claude-sonnet-4-6", "Claude Sonnet 4.6"), ("claude-opus-4-6", "Claude Opus 4.6"),
    ("claude-sonnet-4-5@20250929", "Claude Sonnet 4.5"), ("claude-opus-4-5@20251101", "Claude Opus 4.5"),
)
VERTEX_EMBEDDINGS = (("gemini-embedding-001", "Gemini Embedding 001"), ("gemini-embedding-2", "Gemini Embedding 2"))


def _error(code, detail, status=422):
    from .host import HostError
    return HostError(code, status, detail)


class ModelCatalog:
    def __init__(self, host, transport=None, adapter_factory=None):
        self.host, self.transport, self.results = host, transport, {}
        self.adapter_factory = adapter_factory or make_adapter
        self.active, self.pending_cancellations = {}, set()

    @staticmethod
    def _rid(rid):
        if not isinstance(rid, str) or not NAME.fullmatch(rid) or '..' in rid:
            raise _error('CATALOG_REQUEST_INVALID', '目录请求编号需要检查。')
        return rid

    def status(self, rid):
        rid = self._rid(rid)
        with self.host.lock:
            row = self.results.get(rid)
            if row is None:
                raise _error('CATALOG_NOT_FOUND', '本Host没有这次目录记录；不会自动重新读取。', 404)
            if row.get('result') is None:
                raise _error('CATALOG_IN_PROGRESS', '原目录请求尚在进行，请保留RID查询。', 409)
            return deepcopy(row['result'])

    def cancel(self, rid):
        rid = self._rid(rid)
        with self.host.lock:
            token, row = self.active.get(rid), self.results.get(rid)
            if token is not None:
                token.cancel()
            elif row is None:
                # Cancellation may reach the Host before its already issued start.
                if len(self.pending_cancellations) >= 128 and rid not in self.pending_cancellations:
                    raise _error('CATALOG_CANCEL_LIMIT', '待关联的目录取消已满，请先查询原请求。', 409)
                self.pending_cancellations.add(rid)
            return {'ok': True, 'request_id': rid,
                    'cancellation_requested': token is not None or row is None,
                    'running': token is not None, 'result': deepcopy(row.get('result')) if row else None}

    def cancel_all(self):
        with self.host.lock:
            for token in self.active.values():
                token.cancel()

    @staticmethod
    def _cancelled(result):
        result.update(status='failed', error={'code': 'CATALOG_CANCELLED', 'kind': 'cancelled',
                      'detail': '本次目录读取已取消，未启动推理；保留原RID查询。', 'http_status': None})
        return result

    @staticmethod
    def connection(value):
        if not isinstance(value, dict) or set(value) - {'kind', 'base_url', 'key_ref', 'options'}:
            raise _error('CATALOG_CONNECTION_INVALID', '连接只接受类型、地址、选项及已保存密钥引用。')
        kind = value.get('kind')
        if kind not in (*CLI_KINDS, *HTTP_KINDS, 'fake'):
            raise _error('CATALOG_CONNECTION_INVALID', '请选择已支持的连接类型。')
        base, ref = value.get('base_url'), value.get('key_ref')
        try:
            options = connection_options(kind, value.get('options', {}))
        except ValueError as exc:
            raise _error('CATALOG_CONNECTION_INVALID', str(exc)) from None
        if kind in (*CLI_KINDS, 'fake'):
            if base is not None or ref is not None:
                raise _error('CATALOG_CONNECTION_INVALID', '命令行连接使用已安装登录，无需地址或API Key。')
            return {'kind': kind, 'base_url': None, 'key_ref': None}
        try:
            base = connection_base(kind, base, options)
        except ValueError:
            raise _error('CATALOG_CONNECTION_INVALID', '请填写当前接口支持的地址；密钥请使用软件密钥库。') from None
        if kind == 'google_vertex' and options.get('auth_mode') == 'adc':
            ref = None
        if ref is not None and (not isinstance(ref, dict) or set(ref) != {'store', 'name'}
                or ref.get('store') != 'os_keychain' or not isinstance(ref.get('name'), str) or not NAME.fullmatch(ref['name'])):
            raise _error('CATALOG_CONNECTION_INVALID', '请使用软件中已保存的密钥引用，不传原始Key或系统变量。')
        return {'kind': kind, 'base_url': base, 'key_ref': deepcopy(ref), **({'options': options} if options else {})}

    def read(self, body):
        if (not isinstance(body, dict) or set(body) not in
                ({'request_id', 'purpose', 'provider_id'}, {'request_id', 'purpose', 'connection'})
                or body.get('purpose') not in PURPOSES):
            raise _error('CATALOG_REQUEST_INVALID', '请选择用途及一个连接来源。')
        rid = self._rid(self.host._require_request_id(body))
        with self.host.lock:
            prior = self.results.get(rid)
            if prior:
                if prior['request'] != body:
                    raise _error('CATALOG_REQUEST_REUSED', '这个RID已用于另一份模型目录请求。', 409)
                if prior.get('result') is None:
                    raise _error('CATALOG_IN_PROGRESS', '原目录请求尚在进行，请保留RID查询。', 409)
                return deepcopy(prior['result'])
            if getattr(self.host, 'shutting_down', False):
                raise _error('HOST_CLOSING', 'Host正在关闭，本次没有开始目录读取。', 409)
            provider_id = body.get('provider_id')
            if 'provider_id' in body:
                if not isinstance(provider_id, str) or not NAME.fullmatch(provider_id):
                    raise _error('CATALOG_REQUEST_INVALID', '请选择实际已保存连接ID。')
                providers = [row for row in (self.host.host_config or {}).get('providers') or []
                             if isinstance(row, dict) and row.get('id') == provider_id]
                if len(providers) != 1:
                    raise _error('CATALOG_PROVIDER_UNKNOWN', '这个已保存连接不存在或标识重复。', 409)
                selected = {key: providers[0].get(key) for key in ('kind', 'base_url', 'key_ref')}
                if 'options' in providers[0]:
                    selected['options'] = providers[0]['options']
            else:
                selected = body['connection']
            conn = self.connection(selected)
            binding = {'purpose': body['purpose'], 'source': 'saved_provider' if 'provider_id' in body else 'connection',
                       'provider_id': provider_id, **deepcopy(conn)}
            result = {'request_id': rid, 'status': 'unsupported', 'models': [], 'binding': binding,
                      'manual_allowed': True, 'inference_verified': False, 'error': None}
            ref = conn.get('key_ref') or {}
            key = self.host.secret_lookup(ref.get('name')) if ref else None
            self.results[rid] = {'request': deepcopy(body), 'result': None}
            token = CancelToken()
            if rid in self.pending_cancellations:
                token.cancel()
                self.pending_cancellations.discard(rid)
            self.active[rid] = token
        try:
            if token.cancelled:
                result = self._cancelled(result)
            elif conn['kind'] == 'kimi_cli':
                result = self._fetch_kimi(result, token)
            elif conn['kind'] == 'google_vertex':
                result = self._vertex(conn, key, result)
            elif conn['kind'] not in HTTP_KINDS or body['purpose'] == 'embedding' and conn['kind'] not in EMBEDDING_KINDS:
                result['error'] = {'code': 'CATALOG_UNSUPPORTED', 'detail': '此连接没有可读取的HTTP模型目录，可直接手填模型。', 'http_status': None}
            else:
                result = self._fetch(conn, key, result, token)
        except Exception:
            result.update(status='failed', error={'code': 'CATALOG_CONNECTION_FAILED', 'detail': '本次模型目录读取失败，请检查连接状态。', 'http_status': None})
        with self.host.lock:
            self.active.pop(rid, None)
            self.results[rid]['result'] = deepcopy(result)
            for old in list(self.results):
                if len(self.results) <= 128:
                    break
                if old != rid and self.results[old].get('result') is not None:
                    del self.results[old]
        return result

    def _fetch_kimi(self, result, token):
        result.update(source='session_config', provider='kimi_cli', current_model=None,
                      entitlement_verified=False, capabilities=provider_capabilities('kimi_cli'))
        purpose = result['binding']['purpose']
        if purpose not in KIMI_PURPOSES:
            result['error'] = {'code': 'CATALOG_PURPOSE_UNSUPPORTED', 'kind': 'unsupported',
                              'detail': 'Kimi Code CLI目录只用于演员、主导演或轻指导。', 'http_status': None}
            return result
        adapter = self.adapter_factory('kimi_cli', purpose=purpose)
        payload = adapter.list_models(timeout_ms=15000, cancel_token=token)
        if payload.get('status') != 'ok':
            failure = payload.get('error') or {}
            from .model_diagnostics import public_text
            result.update(status='failed', error={'code': 'CATALOG_KIMI_FAILED',
                'kind': failure.get('kind') if isinstance(failure.get('kind'), str) else 'transport',
                'detail': public_text(failure.get('detail')) or 'Kimi目录未完成，未启动推理；请查询原RID。',
                'http_status': None})
            return result
        models = []
        for item in payload.get('models') or []:
            models.append({'id': item['id'], 'label': item.get('name') or item['id'],
                           'thinking_options': deepcopy(item.get('thinking_options'))})
        result.update(status='available', models=models, current_model=payload.get('current_model'), error=None)
        return result

    def _fetch(self, conn, key, result, token):
        kind = conn['kind']
        adapter = self.adapter_factory(kind, base_url=conn['base_url'], key_ref=conn['key_ref'],
            options=conn.get('options'), secrets_lookup=lambda name: key)
        key, auth, error = adapter._credentials()
        if error:
            result.update(status='failed', error={'code': 'CATALOG_KEY_UNAVAILABLE',
                'detail': '请先选择可用的软件密钥。', 'http_status': None})
            return result
        _, url, _ = adapter._probe_request(None)
        headers = {**adapter._request_headers(key, auth), 'accept': 'application/json'}
        loopback = adapter._is_loopback()
        from .config import HTTP_TRUST_ENV_PROXY
        if token.cancelled:
            return self._cancelled(result)
        try:
            client = httpx.Client(timeout=httpx.Timeout(20, connect=10), transport=self.transport,
                                 trust_env=bool(HTTP_TRUST_ENV_PROXY) and not loopback, follow_redirects=False)
        except ImportError as exc:
            local_error = local_http_setup_error(exc)
            if not local_error:
                raise
            result.update(status='failed', error={**local_error, 'http_status': None},
                          delivery=delivery_info('not_sent', 'local_socks_support_missing'))
            return result
        with client:
            with client.stream('GET', url, headers=headers) as response:
                status = response.status_code
                if not 200 <= status < 300:
                    detail = error_detail({'status': 'failed', 'http_status': status})
                    result.update(status='failed', error={'code': 'CATALOG_HTTP_FAILED', 'detail': detail, 'http_status': status})
                    return result
                chunks, size = [], 0
                for chunk in response.iter_bytes():
                    if token.cancelled:
                        return self._cancelled(result)
                    size += len(chunk)
                    if size > MAX_BYTES:
                        result.update(status='failed', error={'code': 'CATALOG_RESPONSE_INVALID', 'detail': '模型目录响应过大，请手填或检查地址。', 'http_status': status})
                        return result
                    chunks.append(chunk)
        try:
            data = json.loads(b''.join(chunks))
            gemini = kind == 'google_gemini'
            rows = data.get('models' if gemini else 'data') if isinstance(data, dict) else None
            if not isinstance(rows, list):
                raise ValueError()
            models, seen = [], set()
            for row in rows:
                if not isinstance(row, dict):
                    continue
                identity = row.get('name' if gemini else 'id')
                if gemini:
                    methods = row.get('supportedGenerationMethods') or []
                    method = 'embedContent' if result['binding']['purpose'] == 'embedding' else 'generateContent'
                    if not isinstance(methods, list) or method not in methods:
                        continue
                    if isinstance(identity, str):
                        identity = identity.removeprefix('models/')
                if not isinstance(identity, str) or not identity.strip() or len(identity) > 200 or re.search(r'[\x00-\x1f]', identity):
                    continue
                if identity in seen:
                    continue
                seen.add(identity)
                label = row.get('displayName') or row.get('display_name') or (identity if gemini else row.get('name')) or identity
                models.append({'id': identity, 'label': label[:200] if isinstance(label, str) else identity})
            result.update(status='available', models=models[:500], error=None,
                          has_more=bool(data.get('has_more') or data.get('nextPageToken') or len(models) > 500))
        except (ValueError, TypeError):
            result.update(status='failed', error={'code': 'CATALOG_RESPONSE_INVALID', 'detail': '服务未返回有效的模型目录，请检查地址或手填模型。', 'http_status': status})
        return result

    def _vertex(self, conn, key, result):
        options = conn.get('options') or {}
        if result['binding']['purpose'] == 'embedding':
            models = VERTEX_EMBEDDINGS
        else:
            models = VERTEX_GEMINI + (VERTEX_CLAUDE if options.get('auth_mode') in ('sa_json', 'adc') else ())
        adapter = self.adapter_factory('google_vertex', base_url=conn['base_url'], key_ref=conn['key_ref'],
            options=options, secrets_lookup=lambda name: key)
        result.update(status='available', source='curated', entitlement_verified=False,
                      models=[{'id': model, 'label': label} for model, label in models], error=None)
        hint = adapter.project_hint()
        if hint and not options.get('project_id'):
            result['project_id_hint'] = hint
        return result
