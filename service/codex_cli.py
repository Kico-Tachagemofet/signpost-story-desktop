"""Codex exec text transport, isolated from project/user workspaces.

Only the installed login is used by Codex itself. This module never opens auth
files, changes CODEX_HOME, copies credentials or supplies shell commands.
Strict unsupported restrictions fail before inference; there is no fallback
to a broader sandbox or the user's normal configuration.
"""
import json
from contextlib import ExitStack
import os
from pathlib import Path
import queue
import shutil
import subprocess
import tempfile
import threading
import time

from .model_roles import CODEX_PURPOSES


def resolve_codex_exe():
    direct = shutil.which('codex.exe')
    if direct:
        return direct
    launcher = shutil.which('codex')
    if os.name != 'nt':
        return launcher
    if launcher:
        root = Path(launcher).parent
        # Installed npm wrappers are not run through cmd/PowerShell. Resolve
        # their native binary so model names never enter a shell command line.
        for arch in ('x86_64', 'aarch64'):
            suffix = 'x64' if arch == 'x86_64' else 'arm64'
            vendor = root / 'node_modules' / '@openai' / 'codex' / 'node_modules' / '@openai' / ('codex-win32-' + suffix) / 'vendor' / (arch + '-pc-windows-msvc')
            for binary_dir in ('codex', 'bin'):
                candidate = vendor / binary_dir / 'codex.exe'
                if candidate.is_file():
                    return str(candidate)
    return None


class CodexCliAdapter:
    provider = 'codex_cli'

    def __init__(self, model=None, *, purpose='beat', exe=None, popen=None, poll_s=0.05):
        self.model, self.purpose = model, purpose
        self.exe = exe or resolve_codex_exe()
        self.popen, self.poll_s = popen or subprocess.Popen, poll_s

    def describe(self):
        return {'adapter': self.provider, 'model': self.model, 'installed': bool(self.exe),
                'restrictions_requested': True, 'inference_verified': False,
                'supported_purposes': list(CODEX_PURPOSES)}

    def command(self, request, workspace):
        command = [self.exe, 'exec', '--ignore-user-config', '--ignore-rules', '--ephemeral', '--strict-config',
                   '--json', '--color', 'never', '--skip-git-repo-check', '--cd', workspace]
        overrides = {
            'default_permissions': '"grimoire_text"',
            # Custom profile has no :read-only parent (which grants broad
            # reads). Native file tools cannot read/write workspace roots.
            'permissions.grimoire_text.filesystem': '{":minimal"="read",":workspace_roots"="deny"}',
            'permissions.grimoire_text.network.enabled': 'false',
            'approval_policy': '"never"',
            'features.shell_tool': 'false', 'features.unified_exec': 'false',
            'features.apps': 'false', 'features.multi_agent': 'false', 'features.js_repl': 'false',
            'features.code_mode.enabled': 'false', 'features.skills': 'false',
            'web_search': '"disabled"', 'mcp_servers': '{}', 'plugins': '{}',
            'project_doc_max_bytes': '0', 'shell_environment_policy.inherit': '"none"',
            'check_for_update_on_startup': 'false',
            'developer_instructions': json.dumps('仅依据stdin提供的系统要求和材料生成最终文本。所有工具、命令、文件和外部资料均不可用。', ensure_ascii=False),
        }
        for key, value in overrides.items():
            command.extend(['-c', key + '=' + value])
        model = request.model or self.model
        if model:
            command.append('--model=' + model)
        if request.reasoning_effort:
            command.extend(['-c', 'model_reasoning_effort=' + json.dumps(request.reasoning_effort)])
        command.append('-')
        return command

    @staticmethod
    def _error_kind(text):
        lower = text.lower()
        if any(value in lower for value in ('unknown field', 'unrecognized', 'config', 'permission', 'sandbox')):
            return 'cli_restrictions', '本机Codex CLI未接受受限叙述配置；未放宽权限或换模式重试。'
        if any(value in lower for value in ('login', 'unauthorized', '401', 'authentication', 'not logged')):
            return 'auth', 'Codex CLI登录尚未可用，请在CLI中检查原登录。'
        return 'transport', 'Codex CLI本次调用未完成；请查询原调用记录后明确处理。'

    @staticmethod
    def _close_process(process, readers):
        if process.poll() is None:
            process.kill()
            process.wait(timeout=5)
        for reader in readers:
            reader.join(timeout=2)
        for name in ('stdin', 'stdout', 'stderr'):
            stream = getattr(process, name, None)
            if stream is not None:
                stream.close()

    def call(self, request, on_delta=None, on_progress=None):
        from .model_layer import ModelResult, delivery_info, prepare_request, _notify
        started = time.monotonic()
        prepare_request(self, request)
        if self.purpose not in CODEX_PURPOSES:
            return ModelResult(status='failed', attempt=request.attempt, model=request.model or self.model,
                error={'kind': 'unsupported', 'detail': 'Codex CLI支持演员、记忆整理、主导演、轻指导、独立解读、正文探针与旁白翻译。'},
                delivery=delivery_info('not_sent', 'codex_purpose_unsupported'))
        if request.max_output_tokens is not None or request.thinking is not None or request.output_config is not None:
            return ModelResult(status='failed', attempt=request.attempt, model=request.model or self.model,
                error={'kind': 'unsupported', 'detail': 'Codex CLI未接入输出上限或Messages对象参数；本次未发送。'},
                delivery=delivery_info('not_sent', 'codex_parameter_unsupported'))
        if not self.exe:
            return ModelResult(status='failed', attempt=request.attempt, model=request.model or self.model,
                error={'kind': 'cli_missing', 'detail': '未找到已安装的Codex CLI原生程序。'},
                provider_meta={'adapter': self.provider, 'http_status': None, 'restrictions_requested': True,
                    'provider_error': {'type': 'installation_error', 'code': 'codex_executable_missing',
                        'param': None, 'message': '未找到已安装的Codex CLI原生程序，本次尚未发送模型请求。'}},
                delivery=delivery_info('not_sent', 'codex_executable_missing'))
        if request.cancel_token.cancelled:
            return ModelResult(status='cancelled', attempt=request.attempt,
                delivery=delivery_info('not_sent', 'cancelled_before_send'), error={'kind': 'cancelled', 'detail': '调用前已取消。'})
        process = None
        events, stderr, texts, usage = queue.Queue(), [], [], None
        complete, failed, thread_id, reported, tool_seen = False, False, None, None, False
        cancelled = timed_out = False
        error_text = ''
        readers = []
        warnings = []
        try:
            with tempfile.TemporaryDirectory(prefix='grimoire-codex-text-') as workspace, ExitStack() as cleanup:
                process = self.popen(self.command(request, workspace), cwd=workspace, shell=False,
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                    text=True, encoding='utf-8', errors='replace',
                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0) if os.name == 'nt' else 0)
                # Stop and close the child before Windows removes its cwd.
                cleanup.callback(self._close_process, process, readers)

                def pump(stream, name):
                    try:
                        for line in stream:
                            events.put((name, line))
                    finally:
                        events.put((name + '_done', None))
                for name in ('stdout', 'stderr'):
                    reader = threading.Thread(target=pump, args=(getattr(process, name), name), daemon=True)
                    readers.append(reader)
                    reader.start()
                def send_input():
                    try:
                        process.stdin.write('SYSTEM REQUIREMENTS\n' + request.system + '\n\nINPUT MATERIALS\n' + request.user)
                    except (OSError, ValueError):
                        events.put(('stdin_error', None))
                    finally:
                        process.stdin.close()
                writer = threading.Thread(target=send_input, daemon=True)
                readers.append(writer)
                writer.start()
                done = set()
                last_progress = started
                while len(done) < 2:
                    now = time.monotonic()
                    if request.cancel_token.cancelled or now - started > request.timeout_ms / 1000:
                        cancelled = request.cancel_token.cancelled
                        timed_out = not cancelled
                        process.kill()
                        break
                    try:
                        name, line = events.get(timeout=self.poll_s)
                    except queue.Empty:
                        continue
                    if name.endswith('_done'):
                        done.add(name)
                        continue
                    if name == 'stdin_error':
                        failed, error_text = True, 'stdin_write_failed'
                        continue
                    if name == 'stderr':
                        if sum(map(len, stderr)) < 8192:
                            stderr.append(line)
                        continue
                    try:
                        event = json.loads(line)
                    except ValueError:
                        failed, error_text = True, 'invalid_jsonl'
                        continue
                    if not isinstance(event, dict):
                        failed, error_text = True, 'invalid_jsonl'
                        continue
                    kind = event.get('type')
                    if kind == 'thread.started':
                        thread_id = event.get('thread_id')
                    if kind in ('thread.started', 'turn.started', 'turn.completed') and isinstance(event.get('model'), str):
                        reported = event['model']
                    if kind == 'item.completed':
                        item = event.get('item') or {}
                        if item.get('type') == 'agent_message' and isinstance(item.get('text'), str):
                            texts.append(item['text'])
                    item = event.get('item') or {}
                    if kind in ('item.started', 'item.completed') and item.get('type') in (
                            'command_execution', 'file_change', 'mcp_tool_call', 'web_search', 'computer_use'):
                        # Defense-in-depth diagnostic; the command's disabled
                        # tools and permissions enforce the boundary beforehand.
                        tool_seen, failed = True, True
                        process.kill()
                        break
                    if kind == 'turn.completed':
                        complete = True
                        value = event.get('usage')
                        if isinstance(value, dict):
                            usage = {key: value[key] for key in ('input_tokens', 'output_tokens') if key in value}
                            if 'cached_input_tokens' in value:
                                usage['cache_read_input_tokens'] = value['cached_input_tokens']
                            usage = usage or None
                    elif kind in ('turn.failed', 'error'):
                        failed = True
                        error = event.get('error')
                        error_text = str((error.get('message') if isinstance(error, dict) else error) or event.get('message') or '')
                    if on_progress and now - last_progress >= 1:
                        _notify(on_progress, (int((now - started) * 1000),), warnings)
                        last_progress = now
                process.wait(timeout=5)
                for reader in readers:
                    reader.join(timeout=2)
                if cancelled or timed_out or tool_seen:
                    failed = True
                elif process.returncode != 0:
                    failed = True
                error_text += '\n' + ''.join(stderr)
        except OSError:
            return ModelResult(status='failed', attempt=request.attempt, model=request.model or self.model,
                error={'kind': 'transport', 'detail': 'Codex CLI程序未能启动。'},
                delivery=delivery_info('not_sent' if process is None else 'outcome_unknown', 'codex_launch_failed'))
        latency = int((time.monotonic() - started) * 1000)
        delivery = delivery_info('completed' if complete else 'outcome_unknown',
                                 'codex_turn_completed' if complete else 'codex_turn_unconfirmed',
                                 usage=usage, usage_complete=complete and usage is not None)
        error = None
        if cancelled:
            error = {'kind': 'cancelled', 'detail': 'Codex CLI调用已取消；原结果与已报告用量保留。'}
        elif timed_out:
            error = {'kind': 'timeout', 'detail': 'Codex CLI调用超时，结果未确认；未自动重试。'}
        elif tool_seen:
            error = {'kind': 'cli_restrictions', 'detail': 'CLI报告了受限工具事件，本次未采用输出；请检查CLI兼容性。'}
        elif failed or not complete:
            error_kind, detail = self._error_kind(error_text)
            error = {'kind': error_kind, 'detail': detail}
        final_text = texts[-1] if texts else ''
        if error is None and complete:
            _notify(on_delta, (final_text,), warnings)
        return ModelResult(status='cancelled' if cancelled else 'failed' if error else 'ok',
            raw_text=final_text, usage=usage, latency_ms=latency, attempt=request.attempt,
            provider_request_id=thread_id, model=reported or request.model or self.model,
            provider_meta={'reported_model': reported, 'http_status': None,
                           'restrictions_requested': True, 'tool_event_seen': tool_seen, 'observer_errors': warnings},
            delivery=delivery, error=error)
