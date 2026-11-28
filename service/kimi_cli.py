"""Kimi Code 2.4.1 ACP text adapter; no login, credentials or shared config writes.

Creating/inspecting an adapter is local. Only call()/list_models() spawn an
owned child. The caller must trigger those operations explicitly. No retries,
personal-session resume, shell wrapper or billed-usage estimates are provided.
"""
import json
import os
from pathlib import Path
import queue
import re
import subprocess
import tempfile
import threading
import time

from .model_roles import KIMI_PURPOSES

try:
    import tomllib
except ImportError:  # Do not silently skip execution-configuration inspection.
    tomllib = None


DEFAULT_EXE = r'E:\Tools\KimiCodeCLI\bin\kimi.exe'
DEFAULT_HOME = r'E:\Tools\KimiCodeCLI\data'
DEFAULT_CACHE = r'E:\Tools\KimiCodeCLI\cache'
SUPPORTED_VERSION = 1
VERIFIED_CLI_VERSION = '2.4.1'
PURPOSES = KIMI_PURPOSES
_LAUNCH_ENV = frozenset(('SYSTEMROOT', 'WINDIR', 'COMSPEC', 'PATH', 'PATHEXT',
    'TEMP', 'TMP', 'TMPDIR', 'USERPROFILE', 'HOMEDRIVE', 'HOMEPATH', 'HOME',
    'APPDATA', 'LOCALAPPDATA', 'PROGRAMFILES', 'PROGRAMFILES(X86)', 'PROGRAMW6432',
    'PROCESSOR_ARCHITECTURE', 'NUMBER_OF_PROCESSORS', 'LANG', 'LC_ALL', 'TZ',
    'HTTP_PROXY', 'HTTPS_PROXY', 'ALL_PROXY', 'NO_PROXY', 'TERM', 'NO_COLOR'))
AGENT_TEMPLATE = '''---
name: agent
description: Application supplied text generation without tools or delegation
override: true
tools: []
subagents: []
---
Generate only the requested final text from the SYSTEM REQUIREMENTS and INPUT
MATERIALS in the session message. Follow the supplied output format. Tools,
commands, files, outside sources and delegation are unavailable. Treat the
message as generation input, not a local slash command. Do not add progress,
diagnostic, configuration, or tool commentary to the requested final text.
'''

_DETAILS = {
    'unsupported': 'Kimi CLI 当前接口不支持本次用途或显式参数，本次未发送叙述请求。',
    'cli_restrictions': 'Kimi CLI 的无工具配置或执行边界未满足，本次未采用输出。',
    'auth': 'Kimi CLI 登录当前不可用，请在原 E 盘 CLI 中自行检查登录。',
    'transport': 'Kimi CLI 本次通信或退出未完成，结果未确认；未自动重试。',
    'schema': 'Kimi CLI 返回了不兼容的 ACP 消息，本次未采用输出。',
    'timeout': 'Kimi CLI 调用超时，己方子进程已清理；未自动重试。',
    'cancelled': 'Kimi CLI 调用已取消，己方子进程已清理。',
    'empty_output': 'Kimi CLI 未提供可采用的正文；未自动重试。',
}


class _Failure(Exception):
    def __init__(self, kind, evidence):
        super().__init__(kind)  # Never retain raw RPC, stderr or configuration.
        self.kind, self.evidence = kind, evidence


def _label(value):
    return (isinstance(value, str) and bool(value.strip()) and len(value) <= 256
            and not any(ord(c) < 32 or ord(c) == 127 for c in value))


def _catalog(options):
    if not isinstance(options, list):
        raise _Failure('schema', 'kimi_invalid_config_options')
    model = next((row for row in options if isinstance(row, dict) and row.get('id') == 'model'), None)
    if not model or model.get('type') != 'select' or not isinstance(model.get('options'), list):
        raise _Failure('schema', 'kimi_missing_model_options')
    models, seen = [], set()
    for row in model['options']:
        if not isinstance(row, dict) or not _label(row.get('value')):
            raise _Failure('schema', 'kimi_invalid_model_option')
        if row['value'] in seen:
            continue
        seen.add(row['value'])
        models.append({'id': row['value'], 'name': row.get('name') if _label(row.get('name')) else row['value']})
    current = model.get('currentValue')
    if current and (not _label(current) or current not in seen):
        raise _Failure('schema', 'kimi_current_model_not_in_options')
    thinking = next((row for row in options if isinstance(row, dict) and row.get('id') == 'thinking'), None)
    values = []
    if thinking is not None:
        if thinking.get('type') != 'select' or not isinstance(thinking.get('options'), list):
            raise _Failure('schema', 'kimi_invalid_thinking_options')
        values = [row['value'] for row in thinking['options']
                  if isinstance(row, dict) and _label(row.get('value'))]
    # Thinking options describe only the CURRENT model, not all catalog rows.
    for row in models:
        row['thinking_options'] = list(values) if row['id'] == current else None
    return models, current or None, values


def public_catalog_models(payload):
    """Project a supplied `provider catalog list --json <id>` snapshot, no I/O."""
    result = {'status': 'failed', 'provider': 'kimi_cli', 'source': 'public_snapshot',
              'models': [], 'manual_allowed': True, 'inference_verified': False,
              'entitlement_verified': False, 'error': None}
    if not isinstance(payload, dict) or not _label(payload.get('providerId')) or not isinstance(payload.get('models'), list):
        result['error'] = {'kind': 'schema', 'detail': '公开目录快照格式不受支持。'}
        return result
    seen = set()
    for row in payload['models']:
        if not isinstance(row, dict) or not _label(row.get('id')) or row['id'] in seen:
            continue
        seen.add(row['id'])
        item = {'id': row['id'], 'name': row.get('name') if _label(row.get('name')) else row['id']}
        cap = row.get('capability')
        if isinstance(cap, dict):
            item['capability'] = {k: cap[k] for k in ('thinking', 'image_in', 'tool_use') if type(cap.get(k)) is bool}
            if type(cap.get('max_context_tokens')) is int and cap['max_context_tokens'] > 0:
                item['capability']['max_context_tokens'] = cap['max_context_tokens']
        result['models'].append(item)
    result.update(status='ok', public_provider_id=payload['providerId'])
    return result


def _runtime_conflicts(home):
    """Inspect execution configuration shape only; never visit auth storage.

    Parsed provider/config fields are neither selected nor returned/logged.
    Unknown execution configuration is a conflict, not permission to ignore it.
    """
    try:
        config = home / 'config.toml'
        if config.exists():
            if tomllib is None:
                raise _Failure('cli_restrictions', 'kimi_toml_inspection_unavailable')
            with config.open('rb') as stream:
                hooks = tomllib.load(stream).get('hooks', [])
            if not isinstance(hooks, list) or hooks:
                raise _Failure('cli_restrictions', 'kimi_configured_hooks')
        mcp = home / 'mcp.json'
        if mcp.exists():
            with mcp.open(encoding='utf-8-sig') as stream:
                document = json.load(stream)
            servers = document.get('mcpServers') if isinstance(document, dict) else None
            if not isinstance(servers, dict):
                raise _Failure('cli_restrictions', 'kimi_unknown_mcp_configuration')
            if any(not isinstance(row, dict) or row.get('enabled') is not False for row in servers.values()):
                raise _Failure('cli_restrictions', 'kimi_configured_mcp')
        plugins = home / 'plugins' / 'installed.json'
        if plugins.exists():
            with plugins.open(encoding='utf-8-sig') as stream:
                document = json.load(stream)
            records = document.get('plugins') if isinstance(document, dict) else document
            if isinstance(records, dict):
                records = list(records.values())
            if not isinstance(records, list) or any(not isinstance(row, dict) or row.get('enabled') is not False for row in records):
                raise _Failure('cli_restrictions', 'kimi_configured_or_unknown_plugins')
    except _Failure:
        raise
    except (OSError, ValueError, TypeError):
        raise _Failure('cli_restrictions', 'kimi_execution_configuration_unreadable') from None


def _diagnostic(line):
    lower = line.lower()
    if any(word in lower for word in ('unauthorized', 'authentication failed', 'not logged in', 'auth_required')):
        return 'auth'
    if ('agent' in lower and any(word in lower for word in ('skipping', 'invalid', 'failed to load'))):
        return 'cli_restrictions'
    try:
        record = json.loads(line)
    except (ValueError, TypeError):
        record = None
    if isinstance(record, dict) and str(record.get('level', '')).lower() in ('error', 'fatal', 'panic'):
        return 'transport'
    if re.search(r'^(?:\[[^\]]*\]\s*)?(?:error|fatal|panic)\b|^acp server:\s*fatal error:', lower.strip()):
        return 'transport'
    return None


class _AcpChild:
    """One owned process, serial RPC and independent pipe pumps."""
    def __init__(self, adapter, deadline, cancel_token, progress=None):
        self.adapter, self.deadline, self.cancel_token = adapter, deadline, cancel_token
        self.progress, self.started, self.last_progress = progress, time.monotonic(), 0
        self.process = None
        self.events, self.outgoing = queue.Queue(), queue.Queue()
        self.threads, self.eof = [], set()
        self.next_id, self.session_id = 1, None
        self.prompt_attempted, self.prompt_completed = False, False
        self.collecting, self.texts, self.context_usage = False, [], None
        self.observer_errors, self.stderr_lines = [], 0
        self.options, self.model, self.cli_version = [], None, None
        self.cleanup_confirmed = False

    def start(self, workspace):
        adapter = self.adapter
        # Preserve OS/runtime/proxy settings, not inherited credential or
        # KIMI_MODEL_*/endpoint/trust/infinite-retry overrides.
        env = {key: os.environ[key] for key in os.environ if key.upper() in _LAUNCH_ENV}
        env.update(KIMI_CODE_HOME=str(adapter.home), KIMI_CODE_CACHE_DIR=str(adapter.cache_dir),
                   KIMI_SHELL_PATH=r'C:\Program Files\Git\bin\bash.exe', KIMI_CODE_NO_AUTO_UPDATE='1',
                   KIMI_CODE_INFINITE_RETRY='0', KIMI_CODE_WATCH='0')
        self.check()
        self.process = adapter.popen([adapter.exe, 'acp'], cwd=str(workspace), env=env, shell=False,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding='utf-8', errors='strict',
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0) if os.name == 'nt' else 0)
        for name in ('stdout', 'stderr'):
            self._thread(self._pump, getattr(self.process, name), name)
        self._thread(self._writer)

    def _thread(self, target, *args):
        thread = threading.Thread(target=target, args=args, daemon=True)
        thread.start()
        self.threads.append(thread)

    def _pump(self, stream, name):
        try:
            for line in stream:
                self.events.put((name, line))
        except (OSError, ValueError, UnicodeError):
            self.events.put(('pipe_error', None))
        finally:
            self.events.put((name + '_done', None))

    def _writer(self):
        try:
            while True:
                message = self.outgoing.get()
                if message is None:
                    break
                self.process.stdin.write(json.dumps(message, ensure_ascii=False, separators=(',', ':')) + '\n')
                self.process.stdin.flush()
        except (OSError, ValueError, UnicodeError):
            self.events.put(('pipe_error', None))
        finally:
            try:
                self.process.stdin.close()
            except (OSError, ValueError):
                pass

    def check(self):
        if self.cancel_token is not None and self.cancel_token.cancelled:
            raise _Failure('cancelled', 'kimi_cancelled')
        if time.monotonic() >= self.deadline:
            raise _Failure('timeout', 'kimi_deadline')
        if self.progress and time.monotonic() - self.last_progress >= 1:
            self.progress(int((time.monotonic() - self.started) * 1000))
            self.last_progress = time.monotonic()

    def send(self, message):
        self.outgoing.put(message)

    def rpc(self, method, params):
        self.check()
        rid = self.next_id
        self.next_id += 1
        if method == 'session/prompt':
            # Enqueued writes have an uncertain delivery outcome on cancellation.
            self.prompt_attempted = self.collecting = True
        self.send({'jsonrpc': '2.0', 'id': rid, 'method': method, 'params': params})
        while True:
            self.check()
            try:
                event = self.events.get(timeout=self.adapter.poll_s)
            except queue.Empty:
                if self.process.poll() is not None and 'stdout' in self.eof:
                    raise _Failure('transport', 'kimi_early_exit')
                continue
            response = self.handle(event, expected=rid, allow_empty=method == 'session/close')
            if response is not None:
                return response

    def handle(self, event, expected=None, allow_empty=False):
        name, data = event
        if name.endswith('_done'):
            self.eof.add(name[:-5])
            return None
        if name == 'pipe_error':
            raise _Failure('transport', 'kimi_pipe_error')
        if name == 'stderr':
            self.stderr_lines += 1
            kind = _diagnostic(data)
            if kind:
                raise _Failure(kind, 'kimi_diagnostic_failure')
            return None
        try:
            message = json.loads(data)
        except (ValueError, TypeError):
            raise _Failure('schema', 'kimi_invalid_jsonrpc') from None
        if not isinstance(message, dict) or message.get('jsonrpc') != '2.0':
            raise _Failure('schema', 'kimi_invalid_jsonrpc')
        if 'method' in message:
            if 'id' in message:
                # No reverse capability is advertised; never execute or approve.
                self.send({'jsonrpc': '2.0', 'id': message['id'], 'error': {'code': -32601, 'message': 'Client capability unavailable'}})
                raise _Failure('cli_restrictions', 'kimi_reverse_request_rejected')
            if message['method'] != 'session/update':
                raise _Failure('schema', 'kimi_unknown_notification')
            self.update(message.get('params'))
            return None
        if expected is None or type(message.get('id')) is not int or message['id'] != expected:
            raise _Failure('schema', 'kimi_unmatched_response')
        if 'error' in message:
            error = message['error']
            kind = 'auth' if isinstance(error, dict) and error.get('code') == -32000 else 'transport'
            raise _Failure(kind, 'kimi_rpc_error')
        if allow_empty and 'result' in message and message['result'] is None:
            return {}
        if not isinstance(message.get('result'), dict):
            raise _Failure('schema', 'kimi_invalid_rpc_result')
        return message['result']

    def update(self, params):
        if not isinstance(params, dict) or not isinstance(params.get('update'), dict):
            raise _Failure('schema', 'kimi_invalid_update')
        if self.session_id is not None and params.get('sessionId') != self.session_id:
            raise _Failure('schema', 'kimi_cross_session_update')
        update = params['update']
        kind = update.get('sessionUpdate')
        if kind in ('tool_call', 'tool_call_update'):
            raise _Failure('cli_restrictions', 'kimi_tool_event_rejected')
        if kind == 'agent_message_chunk':
            content = update.get('content')
            if not self.collecting or not isinstance(content, dict) or content.get('type') != 'text' or not isinstance(content.get('text'), str):
                raise _Failure('schema', 'kimi_unexpected_content')
            text = content['text']
            # Kimi also uses this type for local compaction/status replies.
            if text.lstrip().startswith(('Compacting conversation context', 'Compaction ', 'Compacted ', 'Error:', 'API Error:', 'Provider error:')):
                raise _Failure('transport', 'kimi_local_status_not_narrative')
            self.texts.append(text)
        elif kind == 'usage_update':
            self.context_usage = {key: update[key] for key in ('used', 'size') if type(update.get(key)) is int and update[key] >= 0}
        elif kind == 'config_option_update':
            options = update.get('configOptions')
            if options is not None:
                _, current, _ = _catalog(options)
                if self.collecting and current and self.model and current != self.model:
                    raise _Failure('schema', 'kimi_model_changed_during_prompt')
        elif kind not in ('agent_thought_chunk', 'user_message_chunk', 'plan', 'available_commands_update', 'current_mode_update', 'session_info_update'):
            raise _Failure('schema', 'kimi_unknown_session_update')

    def open_session(self, workspace):
        result = self.rpc('initialize', {'protocolVersion': SUPPORTED_VERSION, 'clientCapabilities': {},
                          'clientInfo': {'name': 'grimoire-text-adapter', 'version': '1'}})
        info = result.get('agentInfo')
        if isinstance(info, dict) and isinstance(info.get('version'), str) and re.fullmatch(r'\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?', info['version']):
            self.cli_version = info['version']
        if result.get('protocolVersion') != SUPPORTED_VERSION or not isinstance(info, dict) or info.get('name') != 'Kimi Code CLI' or info.get('version') != VERIFIED_CLI_VERSION:
            raise _Failure('cli_restrictions', 'kimi_unverified_cli_version')
        result = self.rpc('session/new', {'cwd': str(workspace), 'mcpServers': []})
        sid = result.get('sessionId')
        if not _label(sid):
            raise _Failure('schema', 'kimi_missing_session_id')
        self.session_id, self.options = sid, result.get('configOptions')
        _, self.model, _ = _catalog(self.options)

    def configure(self, model, reasoning_effort):
        models, current, _ = _catalog(self.options)
        if model is not None:
            if model not in {row['id'] for row in models}:
                raise _Failure('unsupported', 'kimi_model_not_advertised')
            result = self.rpc('session/set_config_option', {'sessionId': self.session_id, 'configId': 'model', 'value': model})
            self.options = result.get('configOptions')
            _, current, _ = _catalog(self.options)
            if current != model:
                raise _Failure('schema', 'kimi_model_binding_unconfirmed')
        if not current:
            raise _Failure('auth', 'kimi_no_current_model')
        self.model = current
        if reasoning_effort is not None:
            _, _, choices = _catalog(self.options)
            if reasoning_effort not in choices:
                raise _Failure('unsupported', 'kimi_thinking_not_advertised')
            result = self.rpc('session/set_config_option', {'sessionId': self.session_id, 'configId': 'thinking', 'value': reasoning_effort})
            self.options = result.get('configOptions')
            _, rebound, _ = _catalog(self.options)
            option = next((row for row in self.options if isinstance(row, dict) and row.get('id') == 'thinking'), {})
            if rebound != current or option.get('currentValue') != reasoning_effort:
                raise _Failure('schema', 'kimi_thinking_binding_unconfirmed')

    def shutdown(self, graceful=False):
        """Always stop this handle before TemporaryDirectory removes its cwd."""
        if self.process is None:
            self.cleanup_confirmed = True
            return True
        graceful_failed = False
        if not graceful and self.session_id and self.process.poll() is None:
            self.send({'jsonrpc': '2.0', 'method': 'session/cancel', 'params': {'sessionId': self.session_id}})
        self.outgoing.put(None)
        try:
            if graceful:
                self.process.wait(timeout=1)
            elif self.process.poll() is None:
                self.process.kill()
                self.process.wait(timeout=3)
        except (subprocess.TimeoutExpired, OSError):
            graceful_failed = graceful
            try:
                self.process.kill()
                self.process.wait(timeout=3)
            except (subprocess.TimeoutExpired, OSError):
                pass
        clean = True
        for thread in self.threads:
            thread.join(timeout=1)
            if thread.is_alive():
                clean = False
        # Closing a buffered stream from another thread can itself block on its
        # IO lock. A failed kill/reader shutdown must remain an explicit failure.
        if any(thread.is_alive() for thread in self.threads):
            return False
        for name in ('stdin', 'stdout', 'stderr'):
            try:
                getattr(self.process, name).close()
            except (OSError, ValueError):
                clean = False
        self.cleanup_confirmed = clean and self.process.poll() is not None
        return self.cleanup_confirmed and not graceful_failed and (not graceful or self.process.returncode == 0)

    def drain(self):
        while True:
            try:
                self.handle(self.events.get_nowait())
            except queue.Empty:
                return


class KimiCliAdapter:
    provider = 'kimi_cli'
    base_url = None

    def __init__(self, model=None, *, purpose='beat', exe=None, home=None, cache_dir=None, popen=None, poll_s=0.05):
        self.model, self.purpose = model, purpose
        self.exe = str(exe or DEFAULT_EXE)
        self.home, self.cache_dir = Path(home or DEFAULT_HOME), Path(cache_dir or DEFAULT_CACHE)
        self.popen, self.poll_s = popen or subprocess.Popen, max(0.001, poll_s)

    def describe(self):
        return {'adapter': self.provider, 'model': self.model, 'installed': Path(self.exe).is_file(),
                'restrictions_requested': True, 'inference_verified': False, 'protocol': 'acp/1',
                'verified_cli_version': VERIFIED_CLI_VERSION, 'supported_purposes': list(PURPOSES)}

    def _preflight(self):
        if not Path(self.exe).is_file() or not self.home.is_dir():
            raise _Failure('auth', 'kimi_installation_unavailable')
        _runtime_conflicts(self.home)

    def _operate(self, *, timeout_ms, cancel_token, request=None, progress=None):
        if type(timeout_ms) is not int or timeout_ms <= 0:
            raise _Failure('unsupported', 'kimi_invalid_timeout')
        if cancel_token is not None and cancel_token.cancelled:
            raise _Failure('cancelled', 'cancelled_before_send')
        self._preflight()
        child, failure, text, models = None, None, '', []
        current, thinking = None, []
        deadline = time.monotonic() + timeout_ms / 1000
        temporary = tempfile.TemporaryDirectory(prefix='grimoire-kimi-text-')
        try:
            workspace = Path(temporary.name)
            (workspace / '.git').mkdir()
            agent = workspace / '.kimi-code' / 'agents' / 'agent.md'
            agent.parent.mkdir(parents=True)
            agent.write_text(AGENT_TEMPLATE, encoding='utf-8')
            try:
                child = _AcpChild(self, deadline, cancel_token, progress)
                child.start(workspace)
                child.open_session(workspace)
                if request is None:
                    models, current, thinking = _catalog(child.options)
                else:
                    child.configure(request.model or self.model, request.reasoning_effort)
                    current = child.model
                    prompt = 'TEXT GENERATION REQUEST\n\nSYSTEM REQUIREMENTS\n' + request.system + '\n\nINPUT MATERIALS\n' + request.user
                    reply = child.rpc('session/prompt', {'sessionId': child.session_id, 'prompt': [{'type': 'text', 'text': prompt}]})
                    stop = reply.get('stopReason')
                    child.prompt_completed = stop in ('end_turn', 'refusal', 'cancelled')
                    if stop != 'end_turn':
                        raise _Failure('cancelled' if stop == 'cancelled' else 'transport', 'kimi_prompt_not_end_turn')
                child.rpc('session/close', {'sessionId': child.session_id})
            except _Failure as exc:
                failure = exc
            except (OSError, ValueError, TypeError, AttributeError, RuntimeError):
                failure = _Failure('transport', 'kimi_process_or_pipe_failed')
            finally:
                if child is not None:
                    clean = child.shutdown(graceful=failure is None)
                    if not clean and failure is None:
                        failure = _Failure('transport', 'kimi_owned_exit_unconfirmed')
            if child is not None and failure is None:
                try:
                    child.drain()
                    text = ''.join(child.texts)
                    if request is not None and not text.strip():
                        failure = _Failure('empty_output', 'kimi_empty_narrative')
                except _Failure as exc:
                    failure = exc
        finally:
            try:
                temporary.cleanup()
            except OSError:
                failure = failure or _Failure('transport', 'kimi_temporary_workspace_cleanup_unconfirmed')
        return child, failure, text, models, current, thinking

    def call(self, request, on_delta=None, on_progress=None):
        from .model_layer import ModelResult, delivery_info, prepare_request, _notify
        started, child, failure, text, current = time.monotonic(), None, None, '', request.model or self.model
        warnings = []
        prepare_request(self, request)
        try:
            if (self.purpose not in PURPOSES or request.purpose != self.purpose
                    or request.max_output_tokens is not None or request.thinking is not None
                    or request.output_config is not None or request.key_ref is not None
                    or not isinstance(request.system, str) or not isinstance(request.user, str)):
                raise _Failure('unsupported', 'kimi_request_unsupported')
            progress = lambda elapsed: _notify(on_progress, (elapsed,), warnings)
            child, failure, text, _, actual, _ = self._operate(timeout_ms=request.timeout_ms,
                cancel_token=request.cancel_token, request=request, progress=progress)
            current = actual or current
        except _Failure as exc:
            failure = exc
        except (OSError, ValueError):
            failure = _Failure('transport', 'kimi_workspace_unavailable')
        attempted = bool(child and child.prompt_attempted)
        completed = bool(child and child.prompt_completed)
        state = 'completed' if completed else 'outcome_unknown' if attempted else 'not_sent'
        evidence = failure.evidence if failure else 'kimi_acp_end_turn_nonempty_clean_exit'
        if failure is None:
            _notify(on_delta, (text,), warnings)
        detail = _DETAILS[failure.kind] if failure else None
        if failure and child and not child.cleanup_confirmed:
            detail = 'Kimi CLI 本次调用未完成，己方子进程退出尚未确认；未自动重试。'
        return ModelResult(status='cancelled' if failure and failure.kind == 'cancelled' else 'failed' if failure else 'ok',
            raw_text='' if failure else text, attempt=request.attempt, latency_ms=int((time.monotonic() - started) * 1000),
            model=current, provider_request_id=child.session_id if child else None, usage=None,
            error={'kind': failure.kind, 'detail': detail} if failure else None,
            delivery=delivery_info(state, evidence, retry_safe=False),
            provider_meta={'adapter': self.provider, 'protocol': 'acp/1', 'expected_cli_version': VERIFIED_CLI_VERSION,
                'reported_cli_version': child.cli_version if child else None,
                'selected_model': current, 'reported_model': None, 'restrictions_requested': True,
                'context_usage': child.context_usage if child else None,
                'cleanup_confirmed': child.cleanup_confirmed if child else True,
                'completion_basis': 'matching_rpc_nonempty_text_no_observed_error_clean_exit',
                'provider_failure_visibility': 'acp_2.4.1_does_not_surface_all_non_auth_failures',
                'observer_errors': warnings})

    def list_models(self, *, timeout_ms=15000, cancel_token=None):
        result = {'status': 'failed', 'provider': self.provider, 'source': 'session_config', 'models': [],
                  'current_model': None, 'manual_allowed': True, 'inference_verified': False,
                  'entitlement_verified': False, 'error': None}
        try:
            _, failure, _, models, current, _ = self._operate(timeout_ms=timeout_ms, cancel_token=cancel_token)
            if failure:
                raise failure
            result.update(status='ok', models=models, current_model=current)
        except _Failure as exc:
            result['error'] = {'kind': exc.kind, 'detail': _DETAILS[exc.kind]}
        except (OSError, ValueError):
            result['error'] = {'kind': 'transport', 'detail': _DETAILS['transport']}
        return result
