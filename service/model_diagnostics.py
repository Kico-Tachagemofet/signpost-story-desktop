"""Bounded public provider errors and request shapes, without credentials."""
from copy import deepcopy
import json
import re
from urllib.parse import urlsplit

LOCAL_SOCKS_SUPPORT_MISSING_DETAIL = '本地 SOCKS 代理支持未安装，尚未发送请求。'


def public_text(value, secret=None, limit=600):
    if not isinstance(value, (str, int, float)) or isinstance(value, bool):
        return None
    text = str(value)
    if secret:
        text = text.replace(secret, '<redacted>')
    text = re.sub(r'(?i)\bBearer\s+[A-Za-z0-9_./+\-=]+', 'Bearer <redacted>', text)
    text = re.sub(r'''(?ix)\b(api[_-]?key|x-api-key|access[_-]?token|refresh[_-]?token|authorization|password|signature)
                      (["']?\s*[=:]\s*)["']?[^\s,"'}]+''', r'\1\2<redacted>', text)
    text = re.sub(r'\b(?:sk-[A-Za-z0-9_-]{10,}|AIza[A-Za-z0-9_-]{20,})\b', '<redacted>', text)
    def safe_url(match):
        try:
            url = urlsplit(match.group(0))
            host = url.hostname or ''
            if url.port:
                host += ':' + str(url.port)
            return url.scheme + '://' + host + url.path
        except ValueError:
            return '<redacted-url>'
    text = re.sub(r'https?://[^\s<>"\']+', safe_url, text)
    text = re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]', '', text).strip()
    if not text or re.search(r'(?i)<(?:!doctype|html|head|body|script)\b', text):
        return None
    return text[:limit]


def extract_provider_error(body, secret=None):
    """Only fields from structured JSON errors cross this boundary, never dumps."""
    if isinstance(body, str):
        body = re.sub(r'^http_\d{3}\s+', '', body.strip())
        if not body or len(body) > 65536:
            return None
        try:
            body = json.loads(body)
        except ValueError:
            # Gateways can echo the whole prompt in a plain-text error body.
            # Redacting credentials alone does not make that body public.
            return None
    if isinstance(body, dict):
        error = body.get('error', body)
        if isinstance(error, str):
            error = {'message': error}
        if not isinstance(error, dict):
            return None
        if isinstance(error.get('detail'), list) and not error.get('message'):
            row = next((row for row in error['detail'] if isinstance(row, dict) and isinstance(row.get('msg'), str)), None)
            if row:
                location = row.get('loc') or []
                return extract_provider_error({'type': row.get('type'), 'message': row['msg'],
                    'param': '.'.join(str(part) for part in location if type(part) in (str, int))
                    if isinstance(location, list) else None}, secret)
        message = public_text(error.get('message') or error.get('detail'), secret)
        error_type = public_text(error.get('type'), secret, 100)
        code = error.get('code')
        code = code if type(code) is int else public_text(code, secret, 100)
        param = public_text(error.get('param') or error.get('parameter'), secret, 160)
        if not message:
            return None
        return {'type': error_type, 'code': code, 'param': param, 'message': message}
    return None


def provider_error(result):
    saved = result.get('provider_error') or (result.get('provider_meta') or {}).get('provider_error')
    if isinstance(saved, dict):
        return extract_provider_error(saved)
    detail = (result.get('error') or {}).get('detail')
    if isinstance(detail, str) and re.match(r'^http_\d{3}\s+', detail):
        return extract_provider_error(detail)
    return None


def request_summary(result):
    saved = result.get('request_summary') or (result.get('provider_meta') or {}).get('request_summary')
    return deepcopy(saved) if isinstance(saved, dict) else None


def summarize_request(request, endpoint, body=None, header_names=(), secret=None):
    try:
        parsed = urlsplit(endpoint or '')
        host = parsed.hostname or ''
        if parsed.port:
            host += ':' + str(parsed.port)
        safe_endpoint = {'host': public_text(host, secret, 300), 'path': public_text(parsed.path, secret, 1200) or '/'} if host else None
    except ValueError:
        safe_endpoint = None
    wire = body if isinstance(body, dict) else {}
    def format_of(content):
        return 'text_blocks' if isinstance(content, list) else 'string' if isinstance(content, str) else 'none'
    system = wire.get('system')
    if system is None:
        system = next((row.get('content') for row in wire.get('messages', [])
                       if isinstance(row, dict) and row.get('role') == 'system'), None)
    return {'endpoint': safe_endpoint, 'model': public_text(wire.get('model', request.model), limit=200),
        'max_tokens': wire.get('max_tokens'), 'max_tokens_sent': False,
        'thinking': ({k: v for k, v in wire['thinking'].items() if k in ('type', 'display', 'budget_tokens')
                      and type(v) in (str, int)} if isinstance(wire.get('thinking'), dict) else None),
        'output_config': ({'effort': wire['output_config']['effort']} if isinstance(wire.get('output_config'), dict)
                          and isinstance(wire['output_config'].get('effort'), str) else None),
        'reasoning_effort': wire.get('reasoning_effort'), 'stream': wire.get('stream', request.stream) is True,
        'system_format': format_of(system), 'system_block_count': len(system) if isinstance(system, list) else 0,
        'system_cache_control_types': [public_text(row['cache_control'].get('type'), limit=40)
            for row in system if isinstance(row, dict) and isinstance(row.get('cache_control'), dict)] if isinstance(system, list) else [],
        'message_shapes': [{'role': row.get('role'), 'content_format': format_of(row.get('content')),
                            'block_count': len(row['content']) if isinstance(row.get('content'), list) else None}
                           for row in wire.get('messages', []) if isinstance(row, dict)],
        'header_names': sorted(str(name).lower() for name in header_names),
        'prepared': body is not None, 'sent': False}


def reported_model(result):
    value = result.get('reported_model') or (result.get('provider_meta') or {}).get('reported_model')
    if not value:
        calls = result.get('calls') or []
        value = next((row.get('reported_model') for row in reversed(calls) if row.get('reported_model')), None)
    return value if isinstance(value, str) and value.strip() and len(value) <= 200 and not any(ord(ch) < 32 for ch in value) else None


def http_status(result):
    value = result.get('http_status') or (result.get('provider_meta') or {}).get('http_status')
    if value is None:
        value = next((row.get('http_status') for row in reversed(result.get('calls') or []) if row.get('http_status')), None)
    return value if type(value) is int and 100 <= value <= 599 else None


def error_detail(result):
    if not result.get('status') and not result.get('probe_error'):
        return None
    if result.get('status') == 'ok' and not result.get('probe_error'):
        return None
    status = http_status(result)
    specific = provider_error(result)
    if specific:
        return (f'HTTP {status}：' if status is not None else '') + specific['message']
    if ((result.get('error') or {}).get('code') == 'LOCAL_SOCKS_SUPPORT_MISSING'
            and (result.get('delivery') or {}).get('state') == 'not_sent'):
        return LOCAL_SOCKS_SUPPORT_MISSING_DETAIL
    if (result.get('delivery') or {}).get('state') == 'not_sent' and (result.get('error') or {}).get('kind') == 'schema':
        return public_text((result.get('error') or {}).get('detail')) or '请求参数需要明确填写，本次尚未发送。'
    if status == 404:
        return 'HTTP 404：服务未找到接口或模型，请检查已保存地址与模型名称。'
    if status in (401, 403):
        return f'HTTP {status}：服务拒绝访问，请检查已保存密钥及账号权限。'
    if status == 429:
        return 'HTTP 429：服务限流或额度不足，请查询供应商状态后明确重试。'
    if status in (400, 405, 415, 422):
        return f'HTTP {status}：服务拒绝请求格式或参数，请检查接口类型与模型配置。'
    if status is not None:
        return f'HTTP {status}：本次请求未成功，请检查服务状态。'
    kind = (result.get('error') or {}).get('kind') or result.get('probe_error')
    return {'auth': '连接凭据或已安装CLI登录尚未可用。',
            'timeout': '连接请求超时；原结果可能尚未确认，请先查询。',
            'cancelled': '本次请求已取消，保留原结果与已报告用量。',
            'empty_output': '服务已结束响应，但未返回正文。',
            'output_limit': '服务报告输出额度耗尽，未返回正文。',
            'schema': '服务返回的数据不符合本次用途协议。',
            'unsupported': '当前连接不支持这项能力。',
            'DIMENSIONS_MISMATCH': '返回向量维度或条数不符合已保存配置。',
            'cli_restrictions': '本机CLI无法接受受限叙述模式；未放宽工具或工作区权限。'}.get(kind,
            '本次连接请求失败；请检查服务地址、连接状态与用途配置。')
