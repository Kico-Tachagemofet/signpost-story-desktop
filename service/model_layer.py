"""模型调用层（契约 3 §7.2 最小抽象、§7.3 失败 / 取消 / 超时；契约 5 §2 调用层归引擎进程）。

数据流：叙述服务把渲染好的系统提示词与用户消息装进 `ModelRequest` → 适配器调用 → 交回 `ModelResult`
（逐字原文、用量、耗时、状态、错误形态）。解析与结构校验在叙述服务里做，适配器只负责"把原文拿回来"。

四个适配器：
- `FakeAdapter`：从 `service/fixtures/narrator/*.json` 或程序给的回复列表取固定回复；按 `idempotency_key` 匹配，
  没匹配上就按顺序取。无头测试与演示用；可以模拟延迟、失败、取消。
- `ClaudeCliAdapter`：Ada 的 Claude Code 订阅。找 `claude` 可执行文件，`-p` 从 stdin 喂用户消息，
  `--system-prompt` 传系统提示词，`--output-format json` 拿单个 JSON 结果，`--tools ""` 关掉工具。
  密钥由命令行自己的登录态持有，本层只传提示词、收原文。超时与取消都是子进程 kill。
- `AnthropicAdapter`（棒 BR）：Messages API，`/v1/messages` 流式 SSE；system 分稳定前缀 / 可变尾巴两块各加一个缓存断点（决策 §10）。
- `OpenAICompatAdapter`（棒 BR）：`/chat/completions` 流式；base_url 必填；不做显式缓存标记。
  两者都用已装的 httpx（不引 SDK），SSE 解码自己写（`iter_sse`）；密钥按 `key_ref.name` 每次调用向宿主内存表取，值只在调用栈上。

取消：`CancelToken` 由叙述服务持有，适配器在等待循环里轮询它（HTTP 适配器取消即关闭流）。

两个 embedding 适配器（棒 BT · 记忆 M2，`roles.embedding`）：
- `OpenAICompatEmbeddingAdapter`：`POST {base_url}/embeddings {model, input: [...], dimensions?}`，非流式，每批 ≤ `config.EMBED_BATCH`；
  密钥 / 错误分类 / 本机直连 / 环境代理沿用 `_HttpAdapter`。
- `FakeEmbeddingAdapter`：确定性假向量（字符 n-gram 哈希 + 归一化），测试与演示用。
  两者的 `embed(texts)` 都交回 `EmbeddingResult`：向量按输入顺序 + usage + 每次请求一条 `calls` 记录（条数、各条文本 sha256、usage、耗时、模型、状态、错误），
  记忆服务据此写 `model.call_recorded(purpose="embedding")`，文本与向量都不进录制。
"""
import base64
import hashlib
import json
import math
import os
import queue
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
from copy import deepcopy
from dataclasses import dataclass, field
from urllib.parse import quote, urlsplit, urlunsplit

import httpx

from . import config, google_auth
from .model_roles import HTTP_KINDS, vertex_claude

HERE = os.path.dirname(os.path.abspath(__file__))
FIXTURES_DIR = os.path.join(HERE, "fixtures", "narrator")

ERROR_KINDS = ("transport", "rate_limit", "server", "auth", "schema", "timeout", "cancelled", "internal", "output_limit", "empty_output")
RETRYABLE_KINDS = ("transport", "rate_limit", "server", "timeout")


class CancelToken:
    def __init__(self):
        self._ev = threading.Event()

    def cancel(self):
        self._ev.set()

    @property
    def cancelled(self):
        return self._ev.is_set()

    def wait(self, seconds):
        """睡这么久，期间被取消就提前返回 True。"""
        return self._ev.wait(seconds)


class ModelRequestError(ValueError):
    """An explicit request parameter is invalid or required; nothing was sent."""


@dataclass
class ModelRequest:
    provider: str
    model: str
    system: str
    user: str
    idempotency_key: str
    attempt: int = 1
    purpose: str = "beat"
    stream: bool = True
    max_output_tokens: int | None = config.MODEL_MAX_OUTPUT_TOKENS  # None = 省略客户端输出上限；不是“无限”数值
    timeout_ms: int = config.MODEL_TIMEOUT_MS
    cancel_token: CancelToken = field(default_factory=CancelToken)
    response_schema: dict = None          # 明确请求 JSON；默认沿用提示词约束结构
    key_ref: dict = None                  # {store, name}：密钥引用（契约 3 §7.2）；值由适配器按 name 向宿主内存表取，这里只有名字
    system_stable_len: int = None         # system 里稳定前缀的字符数（场合块之前；PromptBundle.render 给）；Anthropic 据此切缓存块
    thinking: dict = None                 # 显式思考开关（例如 {"type": "enabled"}）；普通拍保持 None
    reasoning_effort: str = None          # 显式思考档位；只在请求方明确要求时发送
    output_config: dict = None            # Messages显式输出配置，不是OpenAI reasoning_effort
    messages: list = None                 # 原生多轮消息（非空时各 HTTP 适配器优先使用，None 时沿用 req.user）
    tools: list = None                    # 统一工具声明列表：[{"name", "description", "input_schema"}]

    def __post_init__(self):
        if self.max_output_tokens is not None and (type(self.max_output_tokens) is not int or self.max_output_tokens <= 0):
            raise ModelRequestError("输出 token 数必须是明确的正整数；未设置使用None，不使用0或其它替代数值。")


def prepare_request(adapter, request):
    """Bind only this selected connection/model's explicit option, before audit.

    No global configuration, key or environment lookup. The adapter captures the
    validated selection when it is created; retries keep their original request.
    """
    value = getattr(adapter, "request_max_output_tokens", None)
    binding = getattr(adapter, "request_output_binding", None)
    actual = (getattr(adapter, "provider", None), getattr(adapter, "base_url", None), request.model or None)
    if request.max_output_tokens is None and value is not None and binding == actual:
        if type(value) is not int or value <= 0:
            raise ModelRequestError("保存的输出 token 数无效；请在软件设置里明确填写正整数或清空。")
        request.max_output_tokens = value
    if binding == actual and not getattr(request, '_message_options_frozen', False):
        for name in ('thinking', 'output_config', 'reasoning_effort'):
            saved = getattr(adapter, 'request_message_options', {}).get(name)
            if saved is not None:
                setattr(request, name, deepcopy(saved))
        request._message_options_frozen = True
    return request


def _selected_adapter(adapter, selection):
    adapter.request_max_output_tokens = selection.get("max_output_tokens")
    adapter.request_message_options = {key: deepcopy(selection[key]) for key in ('thinking', 'output_config', 'reasoning_effort') if key in selection}
    adapter.request_output_binding = (adapter.provider, getattr(adapter, "base_url", None), getattr(adapter, "model", None) or None)
    return adapter


@dataclass
class ModelResult:
    status: str                           # ok / cancelled / failed / invalid_output
    raw_text: str = ""
    parsed: object = None
    provider_request_id: str = None
    usage: dict = None                    # None=供应商未报告；已报告键原样保留
    latency_ms: int = 0
    attempt: int = 1
    error: dict = None                    # {"kind", "detail"} 或 None
    model: str = None                     # 实际用到的模型名（命令行适配器从结果里读）
    provider_meta: dict = field(default_factory=dict)
    delivery: dict = None                 # model-delivery/1；执行结果与本地交付/错误类别分开
    tool_calls: list = field(default_factory=list)  # 标准工具调用项：{"id", "name", "arguments", "raw_arguments", "provider_meta"}

    def __post_init__(self):
        if self.tool_calls is None:
            self.tool_calls = []
        # A completed empty response is not a JSON/schema repair opportunity.
        # Keep raw text, usage and provider evidence intact, including reasoning
        # token accounting; reasoning content never becomes the final answer.
        if self.status != "ok" or self.parsed is not None or self.tool_calls or not isinstance(self.raw_text, str) or self.raw_text.strip():
            return
        meta = dict(self.provider_meta or {})
        reason = meta.get("stop_reason") or meta.get("finish_reason")
        limited = bool(meta.get("max_tokens_hit") or reason in ("length", "max_tokens"))
        meta["provider_result_status"] = self.status
        if self.error is not None:
            meta["provider_result_error"] = self.error
        self.provider_meta = meta
        self.status = "failed"
        self.error = {"kind": "output_limit" if limited else "empty_output",
            "detail": ("供应商本次输出额度已耗尽，未产出正文。" if limited else "供应商已结束响应，但正文为空。")
                + (f"结束原因：{reason}。" if reason else "供应商未报告结束原因。")
                + "原调用与用量已保留；未自动重试。"}
        if self.delivery is None:
            self.delivery = delivery_info("completed", "legacy_completed_empty_output", usage=self.usage,
                usage_complete=self.usage is not None)


DELIVERY_STATES = ("not_sent", "known_rejected", "completed", "outcome_unknown")


def delivery_info(state, evidence, *, retry_safe=False, usage=None, usage_complete=False):
    if state not in DELIVERY_STATES:
        raise ValueError("invalid model delivery state")
    return {"schema": "model-delivery/1", "state": state, "evidence": str(evidence),
            "retry_safe": bool(retry_safe and state in ("not_sent", "known_rejected")),
            "usage_complete": bool(usage_complete),
            "usage_observed_keys": sorted(usage) if isinstance(usage, dict) else []}


def delivery_of(result):
    """Legacy successes remain complete; a failure without proof is unknown."""
    get = result.get if isinstance(result, dict) else lambda name, default=None: getattr(result, name, default)
    value = get("delivery")
    if (isinstance(value, dict) and value.get("schema") == "model-delivery/1"
            and value.get("state") in DELIVERY_STATES):
        return dict(value)
    return delivery_info("completed" if get("status") in ("ok", "invalid_output") else "outcome_unknown",
                         "legacy_completed" if get("status") in ("ok", "invalid_output") else "unproven_failure",
                         usage=get("usage"), usage_complete=get("status") == "ok" and get("usage") is not None)


def can_retry(result):
    get = result.get if isinstance(result, dict) else lambda name, default=None: getattr(result, name, default)
    delivery = delivery_of(result)
    return (get("status") == "failed" and delivery["state"] in ("not_sent", "known_rejected")
            and delivery.get("retry_safe") is True and (get("error") or {}).get("kind") in RETRYABLE_KINDS)


def _notify(callback, args, warnings):
    if callback is not None:
        try:
            callback(*args)
        except Exception as exc:
            warnings.append({"callback": getattr(callback, "__name__", "observer"), "error_type": type(exc).__name__})


def _transport_delivery(exc, usage=None):
    if isinstance(exc, (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout)):
        return delivery_info("not_sent", type(exc).__name__, retry_safe=True, usage=usage)
    return delivery_info("outcome_unknown", type(exc).__name__ if exc is not None else "unconfirmed_response", usage=usage)


def _known_rejection(status, body_text):
    if status not in (400, 401, 403, 404, 413, 422, 429):
        return False
    try:
        data = json.loads(body_text)
    except (TypeError, ValueError):
        return False
    error = data.get("error") if isinstance(data, dict) else None
    if (not isinstance(error, dict) or any(data.get(k) or error.get(k) for k in
            ("usage", "choices", "content", "partial", "output", "result", "response", "accepted"))
            or data.get("status") in ("completed", "in_progress", "accepted")):
        return False
    allowed = {
        400: {"invalid_request_error", "invalid_request", "invalid_argument", "invalid_parameter", "unsupported_parameter", "unknown_parameter", "validation_error"},
        401: {"authentication_error", "invalid_api_key", "authentication_failed", "unauthenticated"},
        403: {"permission_error", "permission_denied"},
        404: {"not_found_error", "model_not_found", "not_found"},
        413: {"request_too_large", "request_too_large_error"},
        422: {"invalid_request_error", "validation_error", "invalid_argument"},
        429: {"rate_limit_exceeded", "rate_limit_error", "rate_limit", "insufficient_quota", "resource_exhausted"},
    }
    return any(str(error.get(k) or "").lower() in allowed.get(status, set()) for k in ("type", "code", "status"))


def _retryable_rejection(status, body_text):
    if status != 429 or not _known_rejection(status, body_text):
        return False
    error = json.loads(body_text)["error"]
    return not any(str(error.get(k) or "").lower() in ("insufficient_quota", "resource_exhausted") for k in ("type", "code", "status"))


def _dimensions_rejected(body_text):
    error = json.loads(body_text).get("error") or {}
    if error.get("param") == "dimensions":
        return True
    message = str(error.get("message") or "").lower()
    return bool(re.search(r"(?:unsupported|unknown|unrecognized|unexpected)\s+(?:parameter\s+)?['\"]?dimensions|"
                          r"dimensions.{0,40}(?:not supported|unsupported|not allowed|unknown|unrecognized|unexpected)", message))


def _decode(b):
    """utf-8 → gbk 回退（与 dnd_bridge.py:134-141 同一套）。"""
    if not b:
        return ""
    for enc in ("utf-8", "gbk"):
        try:
            return b.decode(enc)
        except Exception:
            pass
    return b.decode("utf-8", errors="replace")


# ── 假模型 ──
class FakeAdapter:
    """固定回复。`responses` 每项可以是：
    - dict：{"idempotency_key"?: str, "status"?: "ok"|"failed"|"cancelled", "output"?: dict, "raw_text"?: str,
            "delay_ms"?: int, "error"?: {"kind", "detail"}, "usage"?: {...}}
    - str：直接当原文
    - callable(request) -> 上面两种之一
    没给 `responses` 时读 `fixtures_dir` 下的 *.json（按文件名排序）。"""

    provider = "fake"
    model = "fake-fixture"

    def __init__(self, fixtures_dir=None, responses=None, chunk_chars=48, poll_s=0.02):
        self.fixtures_dir = fixtures_dir or FIXTURES_DIR
        self.chunk_chars = chunk_chars
        self.poll_s = poll_s
        self.calls = []                   # 收到过的请求（测试断言用）
        self.cursor = 0
        if responses is None:
            responses = self._load_fixtures()
        self.responses = list(responses)
        self.by_key = {r["idempotency_key"]: r for r in self.responses
                       if isinstance(r, dict) and r.get("idempotency_key")}

    def _load_fixtures(self):
        out = []
        if os.path.isdir(self.fixtures_dir):
            for name in sorted(os.listdir(self.fixtures_dir)):
                if name.endswith(".json"):
                    with open(os.path.join(self.fixtures_dir, name), encoding="utf-8") as f:
                        spec = json.load(f)
                    spec.setdefault("_file", name)
                    out.append(spec)
        return out

    def _pick(self, req):
        spec = self.by_key.get(req.idempotency_key)
        if spec is None:
            seq = [r for r in self.responses if not (isinstance(r, dict) and r.get("idempotency_key"))]
            if self.cursor < len(seq):
                spec = seq[self.cursor]
                self.cursor += 1
            else:
                return {"status": "failed", "error": {"kind": "server", "detail": "假模型没有更多固定回复"}}
        if callable(spec):
            spec = spec(req)
        if isinstance(spec, str):
            spec = {"raw_text": spec}
        return spec

    def call(self, req, on_delta=None, on_progress=None, on_thought=None):
        prepare_request(self, req)
        self.calls.append(req)
        t0 = time.time()
        warnings = []
        spec = self._pick(req)
        status = spec.get("status", "ok")
        if "raw_text" in spec:
            raw = spec["raw_text"]
        elif "output" in spec:
            raw = json.dumps(spec["output"], ensure_ascii=False)     # 回显字段（call_id）由叙述服务校正为输入包的值
        else:
            raw = ""
        delay = float(spec.get("delay_ms") or 0) / 1000.0
        chunks = [raw[i:i + self.chunk_chars] for i in range(0, len(raw), self.chunk_chars)] or [""]
        per_chunk = delay / len(chunks)
        emitted = []
        last_progress = t0
        for ch in chunks:
            deadline = time.time() + per_chunk
            while True:
                if req.cancel_token.cancelled:
                    return ModelResult(status="cancelled", raw_text="".join(emitted), latency_ms=int((time.time() - t0) * 1000),
                                       attempt=req.attempt, error={"kind": "cancelled", "detail": "用户取消"}, model=self.model)
                if on_progress and time.time() - last_progress >= config.CALL_STATUS_INTERVAL_S:
                    last_progress = time.time()
                    _notify(on_progress, (int((time.time() - t0) * 1000),), warnings)
                remaining = deadline - time.time()
                if remaining <= 0:
                    break
                req.cancel_token.wait(min(self.poll_s, remaining))
            emitted.append(ch)
            if on_delta and ch:
                _notify(on_delta, (ch,), warnings)
        usage = spec.get("usage") or {"input_tokens": len(req.system) // 4 + len(req.user) // 4, "output_tokens": len(raw) // 4}
        return ModelResult(status=status, raw_text=raw, latency_ms=int((time.time() - t0) * 1000), attempt=req.attempt,
                           error=spec.get("error") if status != "ok" else None, usage=usage, model=self.model,
                           provider_request_id=spec.get("_file"), provider_meta={"observer_errors": warnings},
                           delivery=spec.get("delivery") or delivery_info(
                               "completed" if status == "ok" else "outcome_unknown", "fixed_adapter", usage=usage,
                               usage_complete=status == "ok"))


# ── Claude Code 命令行 ──
def resolve_claude_exe(explicit=None):
    """找可被子进程直接拉起的可执行文件：显式路径 → npm 全局目录里的 claude.exe → PATH 上的 claude.cmd / claude。"""
    if explicit and os.path.exists(explicit):
        return explicit
    cmd = shutil.which("claude.cmd") or shutil.which("claude")
    if cmd:
        exe = os.path.join(os.path.dirname(cmd), "node_modules", "@anthropic-ai", "claude-code", "bin", "claude.exe")
        if os.path.exists(exe):
            return exe
        return cmd
    return None


def _clean_env(isolate_model=True):
    """子进程环境：去掉当前进程若在 Claude Code 会话里才有的变量，让命令行当作一次独立的 -p 调用；代理与登录态照旧。"""
    env = dict(os.environ)
    for k in list(env):
        if k == "CLAUDECODE" or k.startswith("CLAUDE_CODE_") or k in ("CLAUDE_PID", "CLAUDE_EFFORT"):
            env.pop(k, None)
    if isolate_model:
        for k in (
            "ANTHROPIC_MODEL",
            "ANTHROPIC_SMALL_FAST_MODEL",
            "ANTHROPIC_DEFAULT_HAIKU_MODEL",
            "ANTHROPIC_DEFAULT_SONNET_MODEL",
            "ANTHROPIC_DEFAULT_OPUS_MODEL",
        ):
            env.pop(k, None)
    return env


def _classify_cli_error(returncode, text):
    low = (text or "").lower()
    if any(w in low for w in ("not logged in", "login", "unauthorized", "401", "403", "authentication", "api key")):
        return "auth"
    if "rate limit" in low or "429" in low or "overloaded" in low:
        return "rate_limit"
    if returncode in (None, 0):
        return "server"
    return "transport"


class ClaudeCliAdapter:
    provider = "claude_cli"

    def __init__(self, model=None, exe=None, cwd=None, extra_args=None, poll_s=0.25):
        self.model = model if model is not None else config.CLAUDE_CLI_MODEL
        self.exe = resolve_claude_exe(exe)
        self.cwd = cwd or tempfile.gettempdir()      # 临时目录：不在任何仓库 CLAUDE.md 的目录树下
        self.extra_args = list(extra_args if extra_args is not None else config.CLAUDE_CLI_EXTRA_ARGS)
        self.poll_s = poll_s
        self.last_command = None

    def _cmd(self, req):
        cmd = [self.exe, "-p", "--output-format", "json", "--tools", "", "--no-session-persistence",
               "--system-prompt", req.system]
        if self.model:
            cmd += ["--model", self.model]
        cmd += self.extra_args
        return cmd

    @staticmethod
    def unwrap(stdout_text):
        """`--output-format json` 的包装层 → (原文字符串, 元信息)。实测形状写在 README。"""
        data = None
        txt = (stdout_text or "").strip()
        try:
            data = json.loads(txt)
        except Exception:
            for line in reversed(txt.splitlines()):
                line = line.strip()
                if line.startswith("{"):
                    try:
                        data = json.loads(line)
                        break
                    except Exception:
                        continue
        if not isinstance(data, dict):
            return txt, {"wrapped": False}
        meta = {"wrapped": True, "subtype": data.get("subtype"), "is_error": bool(data.get("is_error")),
                "session_id": data.get("session_id"), "duration_ms": data.get("duration_ms"),
                "duration_api_ms": data.get("duration_api_ms"), "num_turns": data.get("num_turns"),
                "total_cost_usd": data.get("total_cost_usd"), "usage": data.get("usage") or {},
                "model": next(iter((data.get("modelUsage") or {}).keys()), None)}
        models = data.get('modelUsage')
        meta['reported_model'] = next(iter(models)) if isinstance(models, dict) and len(models) == 1 else None
        if isinstance(data.get("structured_output"), (dict, list)):
            return json.dumps(data["structured_output"], ensure_ascii=False), meta
        result = data.get("result")
        if isinstance(result, (dict, list)):
            return json.dumps(result, ensure_ascii=False), meta
        return (result if isinstance(result, str) else txt), meta

    def call(self, req, on_delta=None, on_progress=None, on_thought=None):
        t0, warnings = time.time(), []
        if req.cancel_token.cancelled:
            return ModelResult(status="cancelled", attempt=req.attempt, model=self.model,
                error={"kind": "cancelled", "detail": "调用前已取消"},
                delivery=delivery_info("not_sent", "cancelled_before_spawn"))
        if not self.exe:
            return ModelResult(status="failed", attempt=req.attempt, model=self.model,
                error={"kind": "transport", "detail": "找不到 claude 可执行文件（npm 全局安装的 Claude Code）"},
                delivery=delivery_info("not_sent", "executable_missing"))
        cmd = self._cmd(req)
        self.last_command = cmd
        flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
        try:
            proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                cwd=self.cwd, env=_clean_env(), creationflags=flags)
        except OSError as exc:
            return ModelResult(status="failed", attempt=req.attempt, model=self.model,
                error={"kind": "transport", "detail": f"拉起子进程失败：{exc}"},
                delivery=delivery_info("not_sent", "spawn_failed"))
        out_b = err_b = b""
        timed_out = cancelled = False
        call_error = None
        deadline, last_progress = t0 + req.timeout_ms / 1000.0, t0
        user_bytes = req.user.encode("utf-8")
        try:
            while True:
                try:
                    out_b, err_b = proc.communicate(input=user_bytes, timeout=self.poll_s)
                    break
                except subprocess.TimeoutExpired as pending:
                    out_b, err_b = pending.output or out_b, pending.stderr or err_b
                    user_bytes = None
                    now = time.time()
                    cancelled = req.cancel_token.cancelled
                    timed_out = not cancelled and now >= deadline
                    if cancelled or timed_out:
                        proc.kill()
                        try:
                            out_b, err_b = proc.communicate(timeout=5)
                        except Exception:
                            pass
                        break
                    if on_progress and now - last_progress >= config.CALL_STATUS_INTERVAL_S:
                        last_progress = now
                        _notify(on_progress, (int((now - t0) * 1000),), warnings)
                except Exception as exc:
                    call_error = exc
                    proc.kill()
                    try:
                        out_b, err_b = proc.communicate(timeout=5)
                    except Exception:
                        pass
                    break
        finally:
            try:
                if proc.poll() is None:
                    proc.kill()
            except Exception:
                pass
        latency = int((time.time() - t0) * 1000)
        out_s, err_s = _decode(out_b), _decode(err_b)
        raw, meta = self.unwrap(out_s)
        model = meta.get("model") or self.model or "claude-cli-default"
        usage = {k: v for k, v in (meta.get("usage") or {}).items()
                 if k in _USAGE_KEYS and isinstance(v, (int, float))} or None
        terminal = bool(meta.get("wrapped") and meta.get("subtype") == "success" and not meta.get("is_error"))
        delivery = delivery_info("completed" if terminal else "outcome_unknown",
            "cli_success_wrapper" if terminal else "cli_started_without_completion",
            usage=usage, usage_complete=terminal and usage is not None)
        meta["observer_errors"] = warnings
        common = dict(raw_text=out_s, latency_ms=latency, attempt=req.attempt, model=model, usage=usage,
                      provider_request_id=meta.get("session_id"), provider_meta=meta, delivery=delivery)
        if cancelled:
            return ModelResult(status="cancelled", error={"kind": "cancelled", "detail": "用户取消，子进程已结束"}, **common)
        if timed_out:
            return ModelResult(status="failed", error={"kind": "timeout", "detail": f"超过 {req.timeout_ms} ms，子进程已结束"}, **common)
        if call_error is not None:
            return ModelResult(status="failed", error={"kind": "transport", "detail": type(call_error).__name__}, **common)
        if (meta.get("wrapped") and meta.get("is_error")
                and re.search(r"\baccount\s+is\s+on\s+hold\b", raw, re.IGNORECASE)):
            # A complete explicit account rejection is different from a CLI
            # process whose response or model outcome could not be confirmed.
            detail = ("Your account is on hold and can't use Claude Code. "
                      "View details or appeal: https://claude.ai/restricted")
            meta["provider_error"] = {"type": "authentication_error", "code": "claude_account_on_hold",
                                      "message": detail}
            common["delivery"] = delivery_info("known_rejected", "claude_account_on_hold",
                retry_safe=False, usage=usage, usage_complete=False)
            return ModelResult(status="failed", error={"kind": "auth", "detail": detail}, **common)
        if proc.returncode != 0 or meta.get("is_error"):
            detail = (err_s.strip() or raw or "").strip()[:800]
            return ModelResult(status="failed", error={"kind": _classify_cli_error(proc.returncode, detail),
                "detail": f"exit={proc.returncode} {detail}"}, **common)
        _notify(on_delta, (raw,), warnings)
        common.update(raw_text=raw, delivery=delivery_info("completed", "cli_success_exit", usage=usage,
                                                        usage_complete=usage is not None))
        return ModelResult(status="ok", **common)


# ── HTTP 密钥适配器（棒 BR；契约 3 §7.2、契约 5 §6.3–6.4；决策 §10）──
# 数据流：适配器只持有 key_ref {store, name}；每次调用才按 name 向宿主内存表取值（secrets_lookup），值只在这次调用的栈上，
# 用完即丢：不挂到 self、不进 ModelResult、不进 provider_meta、不进录制。错误 detail 与异常文本都过 _scrub 再交回。
HTTP_ADAPTER_KINDS = HTTP_KINDS
REDACTED = "<redacted>"
_USAGE_KEYS = ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens", "reasoning_tokens")
_DONE = object()


def endpoint(base, suffix, **query):
    url = urlsplit(base)
    target = urlunsplit(url._replace(path=url.path.rstrip("/") + suffix))
    return str(httpx.URL(target).copy_merge_params(query)) if query else target


def reasoning_effort(req):
    return req.reasoning_effort or (req.output_config or {}).get("effort")


def thinking_effort(req):
    mode = (req.thinking or {}).get("type")
    return "none" if mode == "disabled" else reasoning_effort(req) or ("medium" if mode else None)


def _scrub(text, secret):
    """密钥值出现在任何要交出去的文字里都换成 <redacted>（契约 5 §6.4）。"""
    if text is None:
        return None
    text = str(text)
    return text.replace(secret, REDACTED) if secret else text


def _classify_http_status(status):
    """HTTP 状态码 → error.kind：401/403 认证；429 限流；5xx 服务端；其余 4xx 是请求体被供应商拒绝（模型名、字段、
    cache_control 用法……），归 schema——不重试，detail 带回供应商的说明，照它回修。"""
    if status in (401, 403):
        return "auth"
    if status == 429:
        return "rate_limit"
    if status >= 500:
        return "server"
    return "schema"


def local_http_setup_error(exc):
    """Recognize the known local SOCKS dependency failure without publishing it."""
    if isinstance(exc, ImportError) and "socksio" in str(exc).lower():
        from .model_diagnostics import LOCAL_SOCKS_SUPPORT_MISSING_DETAIL
        return {"kind": "transport", "code": "LOCAL_SOCKS_SUPPORT_MISSING",
                "detail": LOCAL_SOCKS_SUPPORT_MISSING_DETAIL}
    return None


def _classify_httpx_exc(exc):
    """连接 / 读 / 写 / 池超时 → timeout；其余 httpx 传输异常 → transport。"""
    return "timeout" if isinstance(exc, httpx.TimeoutException) else "transport"


def _classify_anthropic_error_type(typ):
    """流中 `error` 事件（或错误响应体）的 error.type → kind。依据：Messages API 错误类型表（authentication_error /
    permission_error / rate_limit_error / overloaded_error / api_error / invalid_request_error / not_found_error）。"""
    typ = str(typ or "")
    if typ in ("authentication_error", "permission_error"):
        return "auth"
    if typ == "rate_limit_error":
        return "rate_limit"
    if typ in ("overloaded_error", "api_error"):
        return "server"
    if typ in ("invalid_request_error", "not_found_error", "request_too_large"):
        return "schema"
    return "server"


def iter_sse(lines):
    """SSE 解码（自己写，约 20 行；不引 SDK）：按空行切事件，收 `event:` 与多行 `data:`（以换行相连），
    冒号开头的注释行跳过。`lines` 是去掉行尾的文本行（httpx `iter_lines()` 的产物）。生成 (event_name | None, data_text)。"""
    event, data = None, []
    for line in lines:
        if line is None:
            continue
        if line.endswith("\r"):
            line = line[:-1]
        if line == "":
            if data or event:
                yield event, "\n".join(data)
            event, data = None, []
            continue
        if line.startswith(":"):
            continue
        field, _, value = line.partition(":")
        if value.startswith(" "):
            value = value[1:]
        if field == "event":
            event = value
        elif field == "data":
            data.append(value)
    if data or event:
        yield event, "\n".join(data)


def _merge_usage(usage, incoming):
    """供应商 usage → 命令行适配器同一套键名；只写 incoming 里有的键（后到的覆盖先到的）。"""
    if not isinstance(incoming, dict):
        return
    for k in _USAGE_KEYS:
        if incoming.get(k) is not None:
            try:
                usage[k] = int(incoming[k])
            except (TypeError, ValueError):
                pass


def _parse_tool_arguments(raw_args):
    raw_str = raw_args if isinstance(raw_args, str) else ""
    stripped = raw_str.strip()
    if not stripped:
        return {}, raw_str
    try:
        parsed = json.loads(stripped)
        if isinstance(parsed, dict):
            return parsed, raw_str
        return {}, raw_str
    except (TypeError, ValueError):
        return {}, raw_str


def _tool_arguments_dict(tc):
    args = tc.get("arguments") if isinstance(tc, dict) else None
    if isinstance(args, dict):
        return deepcopy(args)
    if isinstance(args, str):
        return _parse_tool_arguments(args)[0]
    raw = tc.get("raw_arguments") if isinstance(tc, dict) else None
    if isinstance(raw, str):
        return _parse_tool_arguments(raw)[0]
    return {}


def _tool_arguments_str(tc):
    args = tc.get("arguments") if isinstance(tc, dict) else None
    if isinstance(args, str):
        return args
    if isinstance(args, dict):
        return json.dumps(args, ensure_ascii=False)
    raw = tc.get("raw_arguments") if isinstance(tc, dict) else None
    if isinstance(raw, str) and raw:
        return raw
    return "{}"


def _gemini_clean_schema(schema, *, _is_root=True):
    """递归去掉 Gemini functionDeclarations 不支持的 JSON Schema 字段（如 additionalProperties / $schema / anyOf / oneOf / 空 object）。"""
    if not isinstance(schema, dict):
        return deepcopy(schema)
    out = {}
    for k, v in schema.items():
        if k in ("additionalProperties", "$schema", "anyOf", "oneOf"):
            continue
        if k == "properties" and isinstance(v, dict):
            out["properties"] = {pk: _gemini_clean_schema(pv, _is_root=False) for pk, pv in v.items()}
        elif k == "items":
            if isinstance(v, dict):
                out["items"] = _gemini_clean_schema(v, _is_root=False)
            elif isinstance(v, list):
                out["items"] = [
                    _gemini_clean_schema(item, _is_root=False) if isinstance(item, dict) else deepcopy(item)
                    for item in v
                ]
            else:
                out["items"] = deepcopy(v)
        elif k == "prefixItems" and isinstance(v, list):
            out["prefixItems"] = [
                _gemini_clean_schema(item, _is_root=False) if isinstance(item, dict) else deepcopy(item)
                for item in v
            ]
        else:
            out[k] = deepcopy(v)
    for union_key in ("anyOf", "oneOf"):
        raw_union = schema.get(union_key)
        if not isinstance(raw_union, list):
            continue
        branches = [b for b in raw_union if isinstance(b, dict)]
        non_null = [b for b in branches if b.get("type") != "null"]
        if "type" not in out and non_null:
            merged = _gemini_clean_schema(non_null[0], _is_root=False)
            for key, val in merged.items():
                if key not in out:
                    out[key] = val
        for branch in non_null:
            b_clean = _gemini_clean_schema(branch, _is_root=False)
            if isinstance(b_clean.get("properties"), dict):
                props = out.setdefault("properties", {})
                for pk, pv in b_clean["properties"].items():
                    props.setdefault(pk, pv)
    if out.get("type") == "object" and not (isinstance(out.get("properties"), dict) and out["properties"]):
        if _is_root:
            out["properties"] = {}
        else:
            desc = str(out.get("description") or "").strip()
            suffix = "（JSON 对象字符串）" if "JSON" not in desc else ""
            cleaned = {"type": "string"}
            if desc or suffix:
                cleaned["description"] = f"{desc}{suffix}".strip()
            return cleaned
    return out


class _HttpAdapter:
    """HTTP 适配器的共用部分：密钥解析、httpx 客户端、流式读取循环（取消 / 截止 / 进度）、错误分类、结果组装。
    子类给：provider、kind、default_base_url、key_required、_url、_headers、_body、_on_event、_probe_request。

    流式读取放在一个读线程里（socket 上的阻塞读在那边），主循环每 `poll_s` 看一眼队列、取消令牌、截止时间与进度帧；
    取消 / 超时时从主线程关掉响应与客户端，读线程随之结束。`transport` 可注入 httpx.MockTransport（测试，0 次真网络）。"""

    provider = "http"
    kind = None
    default_base_url = None
    key_required = True
    supports_native_tools = False

    def __init__(self, model=None, base_url=None, key_ref=None, secrets_lookup=None, transport=None, poll_s=None, options=None):
        self.model = model or None
        self.options = deepcopy(options or {})
        self.base_url = (base_url or self.default_base_url or "").strip() or None
        if self.base_url and "?" not in self.base_url:
            self.base_url = self.base_url.rstrip("/")
        self.key_ref = dict(key_ref) if isinstance(key_ref, dict) and key_ref.get("name") else None
        self.secrets_lookup = secrets_lookup or (lambda name: None)
        self.transport = transport
        self.poll_s = config.HTTP_STREAM_POLL_S if poll_s is None else poll_s
        self.last_request_shape = None          # 最近一次请求体（鉴权头不在里面）；排障与测试看形状用

    # ── 说明 ──
    def describe(self):
        return {"adapter": self.provider, "model": self.model, "base_url": self.base_url}

    # ── 密钥：只在调用栈里 ──
    def _resolve_key(self, req=None):
        """→ (密钥值 | None, 错误 | None)。`req.key_ref` 优先，其次适配器自己的 key_ref；取不到 → auth / key_ref_missing:<name>。"""
        ref = getattr(req, "key_ref", None)
        if not (isinstance(ref, dict) and ref.get("name")):
            ref = self.key_ref
        name = (ref or {}).get("name")
        if ref and ref.get("store") == "env":
            return None, {"kind": "auth", "detail": "旧连接的API key尚未存入软件；请在设置里重新填写，不会读取系统变量。"}
        if not name:
            if self.key_required:
                return None, {"kind": "auth", "detail": "key_ref_missing:<unset>"}
            return None, None
        value = self.secrets_lookup(name)
        if not value:
            return None, {"kind": "auth", "detail": f"key_ref_missing:{name}"}
        return str(value), None

    def credential_status(self):
        key, error = self._resolve_key()
        return "missing" if error else "present" if key else "not_required"

    def _credentials(self, req=None, timeout_ms=None):
        key, error = self._resolve_key(req)
        return key, {}, error

    def _request_headers(self, key, auth):
        return self._headers(key)

    def _is_loopback(self):
        """base_url 指向本机（127.0.0.1 / localhost / ::1）→ 不走环境里的代理（本机 :8848 / :11434 这类服务）。"""
        try:
            host = (httpx.URL(self.base_url).host or "").lower()
        except Exception:
            return False
        return host in ("127.0.0.1", "localhost", "::1") or host.startswith("127.")

    def _client(self, timeout_ms):
        timeout = httpx.Timeout(connect=config.HTTP_CONNECT_TIMEOUT_S, read=max(1.0, float(timeout_ms) / 1000.0),
                                write=config.HTTP_CONNECT_TIMEOUT_S, pool=config.HTTP_CONNECT_TIMEOUT_S)
        # 外网供应商沿用系统代理环境（HTTPS_PROXY 等；SOCKS 代理需另装 socksio，缺了会以 transport 错误报出来）；本机地址直连
        trust_env = bool(config.HTTP_TRUST_ENV_PROXY) and not self._is_loopback()
        return httpx.Client(timeout=timeout, transport=self.transport, trust_env=trust_env)

    def _fail(self, req, kind, detail, key, latency, raw="", st=None, *, delivery=None, error_code=None):
        st = st or {}
        from .model_diagnostics import extract_provider_error, summarize_request, public_text
        if st.get('_provider_error_raw') is not None:
            st['provider_error'] = extract_provider_error(st['_provider_error_raw'], key)
        if 'request_summary' not in st:
            try:
                endpoint = self._url(req.model or self.model)
            except (TypeError, ValueError):
                endpoint = None
            st['request_summary'] = summarize_request(req, endpoint, secret=key)
        specific = st.get('provider_error')
        if isinstance(specific, dict):
            detail = specific['message']
        elif re.match(r'^http_\d{3}\s+', str(detail)):
            detail = str(detail).split(' ', 1)[0] + '：服务未提供可显示的错误说明。'
        else:
            detail = public_text(detail, key) or '本次请求未完成，未返回可显示的错误说明。'
        return ModelResult(status="failed", raw_text=raw, latency_ms=latency, attempt=req.attempt, model=st.get("model") or self.model,
                           usage=self._usage_out(st), provider_request_id=st.get("request_id"),
                           error={"kind": kind, "detail": _scrub(detail, key)[:800],
                                  **({"code": error_code} if error_code else {})}, provider_meta=self._meta(st),
                           delivery=delivery or delivery_info("outcome_unknown", "unconfirmed_failure", usage=self._usage_out(st)))

    @staticmethod
    def _usage_out(st):
        return dict((st or {}).get("usage") or {}) or None

    @staticmethod
    def _meta(st):
        meta = {"stop_reason": st.get("stop_reason"), "max_tokens_hit": st.get("stop_reason") in ("max_tokens", "length", "model_context_window_exceeded"),
                "events": st.get("events", 0), "http_status": st.get("http_status"), "completion_evidence": st.get("terminal"),
                "reported_model": st.get('model')}
        meta.update({key: deepcopy(st[key]) for key in ('provider_error', 'request_summary') if key in st})
        for name in ("usage_raw", "parse_warnings", "observer_errors", "transport_warning"):
            if st.get(name):
                meta[name] = st[name]
        return meta

    # ── 调用 ──
    def call(self, req, on_delta=None, on_progress=None, on_thought=None):
        t0 = time.time()
        try:
            prepare_request(self, req)
        except ModelRequestError as exc:
            return self._fail(req, "schema", str(exc), None, 0,
                delivery=delivery_info("not_sent", "request_parameter_invalid"))
        model = req.model or self.model
        if req.cancel_token.cancelled:
            return ModelResult(status="cancelled", attempt=req.attempt, model=model,
                error={"kind": "cancelled", "detail": "调用前已取消"},
                delivery=delivery_info("not_sent", "cancelled_before_send"))
        if not self.base_url:
            return self._fail(req, "transport", "供应商没有配置服务地址", None, 0,
                              delivery=delivery_info("not_sent", "base_url_missing"))
        if not model:
            return self._fail(req, "schema", "供应商没有配置模型名", None, 0,
                              delivery=delivery_info("not_sent", "model_missing"))
        key, auth, err = self._credentials(req, req.timeout_ms)
        if req.cancel_token.cancelled:
            return ModelResult(status="cancelled", attempt=req.attempt, model=model,
                error={"kind": "cancelled", "detail": "调用前已取消"},
                delivery=delivery_info("not_sent", "cancelled_before_send"))
        if err:
            return ModelResult(status="failed", attempt=req.attempt, model=model, error=err,
                               delivery=delivery_info("not_sent", "key_unavailable"))
        if (time.time() - t0) * 1000 >= req.timeout_ms:
            return self._fail(req, "timeout", "发送之前已达到连接超时。", key, req.timeout_ms,
                              delivery=delivery_info("not_sent", "timeout_before_send"))
        try:
            body, headers = self._body(req, model), self._request_headers(key, auth)
            url = self._url(model, auth.get("project_id"))
        except ModelRequestError as exc:
            return self._fail(req, "schema", str(exc), key, 0,
                              delivery=delivery_info("not_sent", "provider_parameter_required"))
        except Exception as exc:
            return self._fail(req, "schema", type(exc).__name__, key, 0,
                              delivery=delivery_info("not_sent", "request_build_failed"))
        self.last_request_shape = body
        st = {"text": [], "usage": {}, "request_id": None, "model": None, "stop_reason": None,
              "error": None, "events": 0, "terminal": None, "observer_errors": [], "tool_calls": [],
              "thought_chunks": 0, "thought_chars": 0, "_thought_delta": None}
        from .model_diagnostics import summarize_request
        summary = summarize_request(req, url, body, headers.keys(), secret=key)
        output_cap = next((body[field] for field in ('max_tokens', 'max_completion_tokens', 'max_output_tokens') if field in body),
                          (body.get('generationConfig') or {}).get('maxOutputTokens'))
        summary['max_tokens'] = output_cap
        st['request_summary'] = summary
        q, holder = queue.Queue(), {}

        def reader():
            try:
                with self._client(req.timeout_ms) as client:
                    holder["client"] = client
                    if req.cancel_token.cancelled:
                        holder["not_sent"] = True
                        return
                    holder["send_entered"] = True
                    st['request_summary']['sent'] = True
                    st['request_summary']['max_tokens_sent'] = output_cap is not None
                    with client.stream("POST", url, headers=headers, json=body) as resp:
                        holder.update(resp=resp, status=resp.status_code,
                                      request_id=resp.headers.get("request-id") or resp.headers.get("x-request-id"))
                        if resp.status_code != 200:
                            holder["body"] = resp.read()
                            holder["body_complete"] = True
                            return
                        for name, data in iter_sse(resp.iter_lines()):
                            q.put((name, data))
            except Exception as exc:
                holder["exc"] = exc
            finally:
                q.put(_DONE)

        th = threading.Thread(target=reader, name="model-http-reader", daemon=True)
        th.start()
        deadline, last_progress = t0 + float(req.timeout_ms) / 1000.0, t0
        cancelled = timed_out = False
        while True:
            try:
                item = q.get(timeout=self.poll_s)
            except queue.Empty:
                item = None
            if item is _DONE:
                break
            if item is not None:
                st["events"] += 1
                st["_thought_delta"] = None
                try:
                    piece = self._on_event(item[0], item[1], st)
                except Exception as exc:
                    piece = None
                    st.setdefault("parse_warnings", []).append(type(exc).__name__)
                thought_piece = st.get("_thought_delta")
                if thought_piece and on_thought:
                    _notify(on_thought, (thought_piece,), st["observer_errors"])
                if piece:
                    st["text"].append(piece)
                    _notify(on_delta, (piece,), st["observer_errors"])
            now = time.time()
            cancelled = req.cancel_token.cancelled
            timed_out = not cancelled and now >= deadline
            if cancelled or timed_out:
                for name in ("resp", "client"):
                    try:
                        if holder.get(name) is not None:
                            holder[name].close()
                    except Exception:
                        pass
                th.join(timeout=2.0)
                # Retain all already queued usage/terminal/raw events. The
                # socket may still be stopping; uncertainty never means retry.
                while True:
                    try:
                        pending = q.get_nowait()
                    except queue.Empty:
                        break
                    if pending is _DONE:
                        continue
                    try:
                        piece = self._on_event(pending[0], pending[1], st)
                        st["events"] += 1
                        if piece:
                            st["text"].append(piece)
                    except Exception as exc:
                        st.setdefault("parse_warnings", []).append(type(exc).__name__)
                break
            if on_progress and now - last_progress >= config.CALL_STATUS_INTERVAL_S:
                last_progress = now
                _notify(on_progress, (int((now - t0) * 1000),), st["observer_errors"])
        latency = int((time.time() - t0) * 1000)
        raw = "".join(st["text"])
        st["request_id"] = holder.get("request_id") or st.get("request_id")
        st["http_status"] = holder.get("status")
        usage = self._usage_out(st)
        terminal = st.get("terminal")
        delivery = delivery_info("completed" if terminal else "outcome_unknown",
                                 terminal or "stream_incomplete", usage=usage,
                                 usage_complete=bool(terminal and usage is not None))
        if holder.get("not_sent"):
            delivery = delivery_info("not_sent", "cancelled_before_send")
            cancelled = True
        if cancelled:
            return ModelResult(status="cancelled", raw_text=raw, latency_ms=latency, attempt=req.attempt,
                model=st.get("model") or model, usage=usage, provider_request_id=st.get("request_id"),
                provider_meta=self._meta(st), delivery=delivery,
                error={"kind": "cancelled", "detail": "用户取消，流已关闭"})
        if timed_out:
            return self._fail(req, "timeout", f"超过 {req.timeout_ms} ms，流已关闭", key, latency, raw, st, delivery=delivery)
        status, exc = holder.get("status"), holder.get("exc")
        if status is None:
            local_error = local_http_setup_error(exc) if not holder.get("send_entered") else None
            if local_error:
                return self._fail(req, local_error["kind"], local_error["detail"], key, latency, raw, st,
                    error_code=local_error["code"], delivery=delivery_info("not_sent", "local_socks_support_missing"))
            classified = _transport_delivery(exc, usage) if holder.get("send_entered") else delivery_info("not_sent", "client_setup_failed")
            return self._fail(req, _classify_httpx_exc(exc), type(exc).__name__ if exc else "没有拿到响应", key,
                              latency, raw, st, delivery=classified)
        if status != 200:
            body_text = _decode(holder.get("body") or b"").strip()
            from .model_diagnostics import extract_provider_error
            st['provider_error'] = extract_provider_error(body_text, key)
            kind = self._refine_error_kind(_classify_http_status(status), body_text)
            rejected = bool(holder.get("body_complete") and exc is None and _known_rejection(status, body_text))
            delivery = delivery_info("known_rejected" if rejected else "outcome_unknown",
                "http_rejection_complete" if rejected else "http_error_unconfirmed", retry_safe=rejected and _retryable_rejection(status, body_text))
            return self._fail(req, kind, f"http_{status} {body_text[:400]}", key, latency, raw, st, delivery=delivery)
        if st.get("error"):
            return self._fail(req, st["error"]["kind"], st["error"]["detail"], key, latency, raw, st, delivery=delivery)
        if exc is not None and not terminal:
            return self._fail(req, _classify_httpx_exc(exc), f"流中断：{type(exc).__name__}: {exc}", key,
                              latency, raw, st, delivery=delivery)
        if exc is not None:
            st["transport_warning"] = type(exc).__name__
        if not terminal:
            return self._fail(req, "transport", "响应提前结束，完成结果未知", key, latency, raw, st, delivery=delivery)
        return ModelResult(status="ok", raw_text=raw, latency_ms=latency, attempt=req.attempt,
            model=st.get("model") or model, usage=usage, provider_request_id=st.get("request_id"),
            provider_meta=self._meta(st), delivery=delivery,
            tool_calls=deepcopy(st.get("tool_calls") or []))

    def _refine_error_kind(self, kind, body_text):
        return kind

    # ── 探测（POST /model/probe）──
    def probe(self, model=None, timeout_ms=None):
        """一次最小请求 → {ok, provider, kind, model, base_url, latency_ms} 或 {ok: False, …, error: {kind ∈ auth / transport / key_ref_missing, detail}}。
        不写事件、不录制（契约 5 §2）。"""
        t0 = time.time()
        model = model or self.model
        out = {"ok": False, "provider": self.provider, "kind": self.kind, "model": model, "base_url": self.base_url, "latency_ms": 0}

        def fail(kind, detail, key=None):
            out["error"] = {"kind": kind, "detail": _scrub(detail, key)[:400]}
            out["latency_ms"] = int((time.time() - t0) * 1000)
            return out
        if not self.base_url:
            return fail("transport", f"{self.kind} 供应商没有 base_url")
        key, auth, err = self._credentials(timeout_ms=timeout_ms or config.MODEL_PROBE_TIMEOUT_MS)
        if err:
            return fail("key_ref_missing" if err["detail"].startswith("key_ref_missing") else err["kind"], err["detail"])
        try:
            method, url, body = self._probe_request(model, auth.get("project_id"))
        except ModelRequestError as exc:
            return fail("schema", str(exc), key)
        if method == "POST" and body is None:
            return fail("transport", f"{self.kind} 探测需要模型名（roles 里选用该供应商的角色，或请求体带 model）")
        try:
            client = self._client(timeout_ms or config.MODEL_PROBE_TIMEOUT_MS)
        except ImportError as exc:
            local_error = local_http_setup_error(exc)
            if not local_error:
                raise
            out = fail(local_error["kind"], local_error["detail"], key)
            out["error"]["code"] = local_error["code"]
            out["delivery"] = delivery_info("not_sent", "local_socks_support_missing")
            return out
        except httpx.HTTPError as exc:
            return fail("transport", f"{_classify_httpx_exc(exc)}: {type(exc).__name__}: {exc}", key)
        try:
            with client:
                resp = client.request(method, url, headers=self._request_headers(key, auth), json=body)
        except httpx.HTTPError as exc:
            return fail("transport", f"{_classify_httpx_exc(exc)}: {type(exc).__name__}: {exc}", key)
        out["latency_ms"] = int((time.time() - t0) * 1000)
        if resp.status_code == 200:
            out["ok"] = True
            out["request_id"] = resp.headers.get("request-id") or resp.headers.get("x-request-id")
            return out
        kind = _classify_http_status(resp.status_code)
        text = _decode(resp.content or b"").strip()
        return fail("auth" if kind == "auth" else "transport", f"{kind}: http_{resp.status_code} {text[:300]}", key)


class AnthropicAdapter(_HttpAdapter):
    """Messages API：POST {base_url}/v1/messages，`stream: true`，SSE。
    system 以 blocks 数组发送：稳定前缀（底层提示词 + 人物资料，`req.system_stable_len` 之前）一块 + 可变尾巴（场合块 / 长度 / 氛围）一块，
    两块都带 `cache_control: {"type": "ephemeral"}` → 两个缓存断点：前一个整局命中，后一个在同场合同长度的连续拍命中。user 消息不加。
    SSE 事件名与字段按 Messages API 流式格式（anthropic-version 2023-06-01）：message_start（message.id / model / usage）→
    content_block_start → content_block_delta（delta.type = text_delta, delta.text）→ content_block_stop →
    message_delta（delta.stop_reason, usage.output_tokens）→ message_stop；另有 ping 与 error（error.type / message）。
    本棒 0 次真调用，形状未经本机实测；首次真调用若 400，按 error.detail 回修。"""

    provider = "anthropic"
    kind = "anthropic"
    default_base_url = config.ANTHROPIC_DEFAULT_BASE_URL
    key_required = True
    supports_native_tools = True

    def _url(self, model=None, project=None):
        base = self.base_url
        return base + ("/messages" if base.endswith("/v1") else "/v1/messages")

    def _headers(self, key):
        h = {"anthropic-version": config.ANTHROPIC_API_VERSION, "content-type": "application/json", "accept": "application/json, text/event-stream"}
        if key:
            h["x-api-key"] = key
        return h

    @staticmethod
    def system_blocks(system, stable_len):
        """稳定前缀 / 可变尾巴两块（切分点来自 PromptBundle.render 的 `stable_prefix_chars`）；没有切分点就整份一块。
        两块拼起来逐字等于渲染出的 system（切在 `## 本拍场合` 之前，分隔的空行留在前一块里）。"""
        cc_tail = {"type": "ephemeral"}
        cc_head = {"type": "ephemeral"}
        if config.ANTHROPIC_CACHE_TTL:
            cc_head["ttl"] = config.ANTHROPIC_CACHE_TTL
        n = stable_len if isinstance(stable_len, int) and 0 < stable_len < len(system) else None
        if n is None:
            return [{"type": "text", "text": system, "cache_control": cc_head}]
        return [{"type": "text", "text": system[:n], "cache_control": cc_head},
                {"type": "text", "text": system[n:], "cache_control": cc_tail}]

    @staticmethod
    def _convert_messages(messages):
        out = []
        for msg in messages:
            role = msg.get("role")
            if role == "tool":
                content = msg.get("content")
                if not isinstance(content, str):
                    content = json.dumps(content, ensure_ascii=False)
                block = {"type": "tool_result", "tool_use_id": msg.get("tool_call_id") or "", "content": content}
                if out and out[-1]["role"] == "user" and isinstance(out[-1]["content"], list):
                    out[-1]["content"].append(block)
                elif out and out[-1]["role"] == "user":
                    prev_text = out[-1]["content"]
                    blocks = [{"type": "text", "text": prev_text}] if prev_text else []
                    blocks.append(block)
                    out[-1]["content"] = blocks
                else:
                    out.append({"role": "user", "content": [block]})
            elif role == "assistant":
                tcs = msg.get("tool_calls") or []
                text = msg.get("content")
                if tcs:
                    blocks = []
                    if isinstance(text, str) and text:
                        blocks.append({"type": "text", "text": text})
                    for tc in tcs:
                        blocks.append({
                            "type": "tool_use",
                            "id": tc.get("id") or "",
                            "name": tc.get("name") or "",
                            "input": _tool_arguments_dict(tc),
                        })
                    out.append({"role": "assistant", "content": blocks})
                else:
                    out.append({"role": "assistant", "content": text if isinstance(text, str) else ""})
            elif role == "user":
                text = msg.get("content") if isinstance(msg.get("content"), str) else ""
                if out and out[-1]["role"] == "user" and isinstance(out[-1]["content"], list):
                    if text:
                        out[-1]["content"].append({"type": "text", "text": text})
                elif out and out[-1]["role"] == "user":
                    if text:
                        out[-1]["content"] = (out[-1]["content"] + "\n\n" + text) if out[-1]["content"] else text
                else:
                    out.append({"role": "user", "content": text})
        return out

    def _body(self, req, model):
        if req.stream is not True:
            raise ModelRequestError('当前Messages通路使用流式SSE；尚未接入非流式Message解析，本次未发送。')
        if req.max_output_tokens is None and (urlsplit(self.base_url or "").hostname or "").lower() == "api.anthropic.com":
            raise ModelRequestError("Anthropic Messages API 必须显式提供 max_tokens；当前请求未设置，尚未发送。应用不会代填输出上限。")
        messages = self._convert_messages(req.messages) if req.messages else [{"role": "user", "content": req.user}]
        body = {"model": model, "stream": True}
        if req.system or not req.messages:
            body["system"] = self.system_blocks(req.system, req.system_stable_len)
        body["messages"] = messages
        if req.tools:
            body["tools"] = [
                {
                    "name": t["name"],
                    "description": t.get("description", ""),
                    "input_schema": deepcopy(t.get("input_schema") or {"type": "object", "properties": {}}),
                }
                for t in req.tools
            ]
        if req.max_output_tokens is not None:
            body["max_tokens"] = int(req.max_output_tokens)
        if isinstance(req.thinking, dict) and req.thinking:
            body["thinking"] = dict(req.thinking)
        if isinstance(req.reasoning_effort, str) and req.reasoning_effort:
            if not req.output_config:
                if (urlsplit(self.base_url or '').hostname or '').lower() == 'api.anthropic.com':
                    raise ModelRequestError('原生Messages接口请显式保存output_config.effort；不发送顶层reasoning_effort。')
                # Preserve explicit legacy extensions on compatible relays.
                body['reasoning_effort'] = req.reasoning_effort
        if isinstance(req.output_config, dict) and req.output_config:
            body['output_config'] = deepcopy(req.output_config)
        return body

    def call(self, req, on_delta=None, on_progress=None, on_thought=None):
        result = super().call(req, on_delta=on_delta, on_progress=on_progress)
        if result.status != 'ok':
            return result
        reason = (result.provider_meta or {}).get('stop_reason')
        if reason in ('end_turn', 'stop_sequence', 'tool_use'):
            return result
        limited = reason in ('max_tokens', 'model_context_window_exceeded')
        result.status = 'failed'
        result.error = {'kind': 'output_limit' if limited else 'schema',
            'detail': ('供应商报告输出截断' if limited else '供应商未完成本次纯文本回答')
                + f'（stop_reason={reason or "未报告"}）；原正文与用量已保留，未自动续写或重试。'}
        return result

    @staticmethod
    def _protocol_error(st, detail):
        st.setdefault('error', None)
        if st['error'] is None:
            st['error'] = {'kind': 'schema', 'detail': detail}

    def _on_event(self, name, data, st):
        obj = json.loads(data) if data else {}
        typ = name or obj.get("type")
        known = {'message_start', 'content_block_start', 'content_block_delta',
                 'content_block_stop', 'message_delta', 'message_stop', 'error', 'ping'}
        if typ in known and name and obj.get('type') and name != obj['type']:
            self._protocol_error(st, 'Messages事件名称与数据type不一致。')
            return None
        if typ == "message_start":
            msg = obj.get("message") or {}
            if not isinstance(msg, dict) or st.get('_message_started'):
                self._protocol_error(st, 'Messages响应的message_start结构或顺序无效。')
                return None
            st['_message_started'], st['_content_blocks'] = True, {}
            st["request_id"] = st.get("request_id") or msg.get("id")
            st["model"] = msg.get("model") or st.get("model")
            _merge_usage(st["usage"], msg.get("usage"))
        elif typ == 'content_block_start':
            index, block = obj.get('index'), obj.get('content_block')
            blocks = st.setdefault('_content_blocks', {})
            if (not st.get('_message_started') or type(index) is not int or index < 0
                    or index in blocks or not isinstance(block, dict) or not isinstance(block.get('type'), str)):
                self._protocol_error(st, 'Messages内容块起点缺少有效index或类型。')
                return None
            blocks[index] = {'type': block['type'], 'closed': False}
            if block['type'] == 'text':
                text = block.get('text', '')
                if not isinstance(text, str):
                    self._protocol_error(st, 'Messages文本内容块不是字符串。')
                else:
                    return text or None
            elif block['type'] == 'tool_use':
                if not isinstance(block.get('name'), str) or not block['name']:
                    self._protocol_error(st, 'Messages工具块缺少有效name。')
                else:
                    blocks[index].update({
                        'id': block.get('id') if isinstance(block.get('id'), str) else '',
                        'name': block['name'],
                        'partial_json': [],
                        'initial_input': deepcopy(block.get('input')) if isinstance(block.get('input'), dict) else None,
                    })
        elif typ == "content_block_delta":
            d = obj.get("delta") or {}
            index = obj.get('index')
            block = (st.get('_content_blocks') or {}).get(index) if type(index) is int else None
            if not block or block['closed'] or not isinstance(d, dict):
                self._protocol_error(st, 'Messages增量未对应一个打开的内容块index。')
                return None
            if d.get("type") == "text_delta":
                if block['type'] != 'text' or not isinstance(d.get('text'), str):
                    self._protocol_error(st, 'Messages文本增量与内容块类型不匹配。')
                else:
                    return d['text'] or None
            elif d.get("type") == "input_json_delta":
                if block['type'] != 'tool_use' or not isinstance(d.get('partial_json'), str):
                    self._protocol_error(st, 'Messages工具增量与内容块类型不匹配。')
                else:
                    block['partial_json'].append(d['partial_json'])
        elif typ == 'content_block_stop':
            index = obj.get('index')
            block = (st.get('_content_blocks') or {}).get(index) if type(index) is int else None
            if not block or block['closed']:
                self._protocol_error(st, 'Messages内容块结束未对应打开的index。')
            else:
                block['closed'] = True
                if block['type'] == 'tool_use':
                    raw_parts = block.get('partial_json') or []
                    if raw_parts:
                        raw_args = "".join(raw_parts)
                        args, raw_str = _parse_tool_arguments(raw_args)
                    elif isinstance(block.get('initial_input'), dict):
                        args = deepcopy(block['initial_input'])
                        raw_str = json.dumps(args, ensure_ascii=False) if args else ""
                    else:
                        args, raw_str = {}, ""
                    st.setdefault("tool_calls", []).append({
                        "id": block.get("id") or f"toolu_{index}",
                        "name": block["name"],
                        "arguments": args,
                        "raw_arguments": raw_str,
                        "provider_meta": {},
                    })
        elif typ == "message_delta":
            d = obj.get("delta") or {}
            if d.get("stop_reason"):
                st["stop_reason"] = d["stop_reason"]
            _merge_usage(st["usage"], obj.get("usage"))
        elif typ == "error":
            err = obj.get("error") or {}
            st['_provider_error_raw'] = err
            st["error"] = {"kind": _classify_anthropic_error_type(err.get("type")), "detail": f"{err.get('type')}: {err.get('message')}"}
        elif typ == "message_stop":
            st["terminal"] = "anthropic_message_stop"
            if not st.get('_message_started') or any(not block['closed'] for block in st.get('_content_blocks', {}).values()):
                self._protocol_error(st, 'Messages在内容块闭合前结束，正文未作为完整回答接受。')
        return None

    def _refine_error_kind(self, kind, body_text):
        """错误响应体 {"type":"error","error":{"type":…}} 里的类型比状态码更准（例如 529 overloaded）。"""
        try:
            typ = (json.loads(body_text).get("error") or {}).get("type")
        except Exception:
            return kind
        return _classify_anthropic_error_type(typ) if typ else kind

    def _probe_request(self, model, project=None):
        # Connection/authentication only; no generated ping or invented token cap.
        return "GET", self.base_url + ("/models" if self.base_url.endswith("/v1") else "/v1/models"), None


class OpenAICompatAdapter(_HttpAdapter):
    """Chat Completions：POST {base_url}/chat/completions（base_url 自带 /v1，如 http://127.0.0.1:11434/v1），`stream: true`。
    流里每行 `data: {…}`，末尾 `data: [DONE]`；增量在 choices[0].delta.content，结束原因在 choices[0].finish_reason（length ≈ max_tokens）；
    usage 在最后一帧（要 stream_options.include_usage，原版 OpenAI 的做法；各家兼容服务不一，照录有的字段）。
    不做显式缓存标记；prompt_tokens_details.cached_tokens 有就记成 cache_read_input_tokens。`key_ref` 为空时不带 Authorization（本机服务）。"""

    provider = "openai-compatible"
    kind = "openai-compatible"
    default_base_url = None
    key_required = False
    supports_native_tools = True

    def _url(self, model=None, project=None):
        return endpoint(self.base_url, "/chat/completions")

    def _headers(self, key):
        h = {"content-type": "application/json", "accept": "application/json, text/event-stream"}
        if key:
            h["authorization"] = "Bearer " + key
        return h

    def _body(self, req, model):
        compat = self.options.get("compat", {})
        sys_role = "developer" if compat.get("developer_role") else "system"
        if req.messages:
            messages = []
            if req.system:
                messages.append({"role": sys_role, "content": req.system})
            for msg in req.messages:
                role = msg.get("role")
                if role == "user":
                    messages.append({"role": "user", "content": msg.get("content") if msg.get("content") is not None else ""})
                elif role == "assistant":
                    item = {"role": "assistant", "content": msg.get("content") if msg.get("content") is not None else ""}
                    tcs = msg.get("tool_calls") or []
                    if tcs:
                        item["tool_calls"] = [
                            {
                                "id": tc.get("id") or "",
                                "type": "function",
                                "function": {
                                    "name": tc.get("name") or "",
                                    "arguments": _tool_arguments_str(tc),
                                },
                            }
                            for tc in tcs
                        ]
                    messages.append(item)
                elif role == "tool":
                    content = msg.get("content")
                    if not isinstance(content, str):
                        content = json.dumps(content, ensure_ascii=False)
                    messages.append({
                        "role": "tool",
                        "tool_call_id": msg.get("tool_call_id") or "",
                        "content": content,
                    })
                elif role == "system":
                    messages.append({"role": sys_role, "content": msg.get("content") if msg.get("content") is not None else ""})
        else:
            messages = [{"role": sys_role, "content": req.system},
                        {"role": "user", "content": req.user}]
        body = {"model": model, "stream": True, "messages": messages}
        if req.tools:
            body["tools"] = [
                {
                    "type": "function",
                    "function": {
                        "name": t["name"],
                        "description": t.get("description", ""),
                        "parameters": deepcopy(t.get("input_schema") or {"type": "object", "properties": {}}),
                    },
                }
                for t in req.tools
            ]
        if req.max_output_tokens is not None:
            body[compat.get("max_tokens_field", "max_tokens")] = req.max_output_tokens
        self._apply_thinking(body, req, compat.get("thinking_format"))
        if config.OPENAI_STREAM_USAGE:
            body["stream_options"] = {"include_usage": True}
        return body

    @staticmethod
    def _apply_thinking(body, req, format_):
        if format_ is None:
            # Preserve the Messages-shaped extension used by existing compatible relays.
            if req.thinking:
                body["thinking"] = dict(req.thinking)
            if reasoning_effort(req):
                body["reasoning_effort"] = reasoning_effort(req)
            return
        effort = thinking_effort(req)
        if effort is None:
            return
        enabled = effort != "none"
        if format_ == "openrouter":
            body["reasoning"] = {"effort": effort}
        elif format_ in ("deepseek", "zai"):
            body["thinking"] = {"type": "enabled" if enabled else "disabled"}
            if format_ == "deepseek" and enabled and reasoning_effort(req):
                body["reasoning_effort"] = {"minimal": "low", "medium": "high", "xhigh": "high"}.get(effort, effort)
        elif format_ == "qwen":
            body["enable_thinking"] = enabled
        elif format_ == "openai":
            body["reasoning_effort"] = effort

    @staticmethod
    def _finalize_tool_calls(st):
        acc = st.get("_oai_tool_calls")
        if not acc:
            return
        result = []
        for idx in sorted(acc):
            entry = acc[idx]
            raw_args = "".join(entry["arg_parts"])
            args, raw_str = _parse_tool_arguments(raw_args)
            result.append({
                "id": entry["id"] or f"call_{idx}",
                "name": entry["name"],
                "arguments": args,
                "raw_arguments": raw_str,
                "provider_meta": {},
            })
        st["tool_calls"] = result

    def _on_event(self, name, data, st):
        if data and data.strip() == "[DONE]":
            self._finalize_tool_calls(st)
            st["terminal"] = "openai_done"
            return None
        if not data:
            return None
        obj = json.loads(data)
        if obj.get("error"):
            err = obj["error"] if isinstance(obj["error"], dict) else {"message": obj["error"]}
            st['_provider_error_raw'] = err
            st["error"] = {"kind": "server", "detail": f"{err.get('type') or 'error'}: {err.get('message')}"}
            return None
        st["request_id"] = st.get("request_id") or obj.get("id")
        st["model"] = obj.get("model") or st.get("model")
        if isinstance(obj.get("usage"), dict):
            u = obj["usage"]
            st["usage_raw"] = u
            mapped = {"input_tokens": u.get("prompt_tokens"), "output_tokens": u.get("completion_tokens")}
            details = u.get("prompt_tokens_details")
            if isinstance(details, dict) and details.get("cached_tokens") is not None:
                mapped["cache_read_input_tokens"] = details["cached_tokens"]
            _merge_usage(st["usage"], mapped)
        choices = obj.get("choices") or []
        if choices:
            c0 = choices[0] or {}
            d = c0.get("delta") or {}
            for tc_delta in d.get("tool_calls") or []:
                if not isinstance(tc_delta, dict):
                    continue
                idx = tc_delta.get("index")
                if type(idx) is not int:
                    idx = 0
                acc = st.setdefault("_oai_tool_calls", {})
                entry = acc.setdefault(idx, {"id": "", "name": "", "arg_parts": []})
                if tc_delta.get("id"):
                    entry["id"] = str(tc_delta["id"])
                fn = tc_delta.get("function") or {}
                if isinstance(fn.get("name"), str) and fn["name"] and not entry["name"]:
                    entry["name"] = fn["name"]
                if isinstance(fn.get("arguments"), str) and fn["arguments"]:
                    entry["arg_parts"].append(fn["arguments"])
            if c0.get("finish_reason"):
                st["stop_reason"] = c0["finish_reason"]
                st["terminal"] = "openai_finish_reason"
                self._finalize_tool_calls(st)
            if isinstance(d.get("content"), str) and d["content"]:
                return d["content"]
        return None

    def _probe_request(self, model, project=None):
        return "GET", endpoint(self.base_url, "/models"), None


class OpenAIResponsesAdapter(OpenAICompatAdapter):
    provider = kind = "openai_responses"
    key_required = False  # Also used by local /responses compatible servers.
    supports_native_tools = True

    def __init__(self, *args, **kw):
        super().__init__(*args, **kw)
        self.key_required = httpx.URL(self.base_url).host == "api.openai.com" if self.base_url else False

    def _url(self, model=None, project=None):
        return endpoint(self.base_url, "/responses")

    def _body(self, req, model):
        if req.messages:
            input_val = []
            for msg in req.messages:
                role = msg.get("role")
                if role == "user":
                    input_val.append({"type": "message", "role": "user", "content": msg.get("content") if msg.get("content") is not None else ""})
                elif role == "assistant":
                    text = msg.get("content")
                    if isinstance(text, str) and text:
                        input_val.append({"type": "message", "role": "assistant", "content": text})
                    for tc in msg.get("tool_calls") or []:
                        input_val.append({
                            "type": "function_call",
                            "call_id": tc.get("id") or "",
                            "name": tc.get("name") or "",
                            "arguments": _tool_arguments_str(tc),
                        })
                elif role == "tool":
                    content = msg.get("content")
                    if not isinstance(content, str):
                        content = json.dumps(content, ensure_ascii=False)
                    input_val.append({
                        "type": "function_call_output",
                        "call_id": msg.get("tool_call_id") or "",
                        "output": content,
                    })
                elif role == "system":
                    input_val.append({"type": "message", "role": "developer", "content": msg.get("content") if msg.get("content") is not None else ""})
        else:
            input_val = req.user
        body = {"model": model, "instructions": req.system, "input": input_val, "stream": True, "store": False}
        if req.tools:
            body["tools"] = [
                {
                    "type": "function",
                    "name": t["name"],
                    "description": t.get("description", ""),
                    "parameters": deepcopy(t.get("input_schema") or {"type": "object", "properties": {}}),
                }
                for t in req.tools
            ]
        if req.max_output_tokens is not None:
            body["max_output_tokens"] = req.max_output_tokens
        effort = thinking_effort(req)
        if effort:
            body["reasoning"] = {"effort": effort}
        return body

    @staticmethod
    def _record_function_call(item, st):
        if not isinstance(item, dict) or item.get("type") != "function_call" or not item.get("name"):
            return
        call_id = item.get("call_id") or item.get("id") or f"resp_call_{len(st.setdefault('tool_calls', []))}"
        seen = st.setdefault("_resp_tool_ids", set())
        if call_id in seen:
            return
        seen.add(call_id)
        raw_args = item.get("arguments") if isinstance(item.get("arguments"), str) else ""
        args, raw_str = _parse_tool_arguments(raw_args)
        st.setdefault("tool_calls", []).append({
            "id": call_id,
            "name": str(item["name"]),
            "arguments": args,
            "raw_arguments": raw_str,
            "provider_meta": {},
        })

    def _on_event(self, name, data, st):
        if not data or data == "[DONE]":
            return None
        obj = json.loads(data)
        typ = obj.get("type") or name
        if typ == "response.output_text.delta":
            delta = obj.get("delta")
            return delta if isinstance(delta, str) else None
        if typ == "response.output_item.done":
            self._record_function_call(obj.get("item"), st)
            return None
        response = obj.get("response") or {}
        st["request_id"] = response.get("id") or st.get("request_id")
        st["model"] = response.get("model") or st.get("model")
        usage = response.get("usage")
        if isinstance(usage, dict):
            st["usage_raw"] = usage
            _merge_usage(st["usage"], {**usage,
                "cache_read_input_tokens": (usage.get("input_tokens_details") or {}).get("cached_tokens"),
                "reasoning_tokens": (usage.get("output_tokens_details") or {}).get("reasoning_tokens")})
        if typ == "response.completed":
            st["terminal"], st["stop_reason"] = "openai_response_completed", "stop"
            for item in response.get("output") or []:
                self._record_function_call(item, st)
            if not st["text"]:
                return "".join(part["text"] for item in response.get("output") or [] if item.get("type") == "message"
                               for part in item.get("content") or [] if part.get("type") == "output_text")
        elif typ in ("response.failed", "response.incomplete", "error"):
            if typ != "error":
                st["terminal"] = typ.replace(".", "_")
            reason = (response.get("incomplete_details") or {}).get("reason")
            if reason == "max_output_tokens":
                st["stop_reason"] = "length"
                st["error"] = {"kind": "output_limit", "detail": "响应达到最大输出 token 数。"}
            else:
                st["_provider_error_raw"] = response.get("error") or obj.get("error") or obj
                st["error"] = {"kind": "schema" if typ == "response.incomplete" else "server",
                               "detail": "Responses 未完成本次回答。"}
        return None


class _AzureEndpoint:
    provider = kind = "azure_openai"
    key_required = True

    def _headers(self, key):
        headers = super()._headers(key)
        if self.options.get("auth_mode") != "bearer" and key:
            headers.pop("authorization", None)
            headers["api-key"] = key
        return headers

    def _azure_url(self, action, model=None):
        url = urlsplit(self.base_url)
        has_version = "api-version" in httpx.QueryParams(url.query)
        path = url.path.rstrip("/")
        if path.endswith("/openai/v1"):
            version = self.options.get("api_version")
            return endpoint(self.base_url, "/" + action, **({"api-version": version}
                if version and not has_version else {}))
        if not path.endswith("/openai") and "/openai/deployments/" not in path:
            path += "/openai"
        if action != "models" and "/openai/deployments/" not in path:
            if not model:
                raise ModelRequestError("Azure OpenAI 需要填写部署名称作为模型 ID。")
            path += "/deployments/" + quote(model, safe="")
        if action == "models":
            path = path.split("/deployments/", 1)[0]
        return endpoint(urlunsplit(url._replace(path=path)), "/" + action,
                        **({} if has_version else
                           {"api-version": self.options.get("api_version", "2024-10-21")}))

    def _probe_request(self, model, project=None):
        return "GET", self._azure_url("models"), None


class AzureOpenAIAdapter(_AzureEndpoint, OpenAICompatAdapter):
    def _url(self, model=None, project=None):
        return self._azure_url("chat/completions", model or self.model)


def _model_id(model):
    # Accept short IDs as well as manually entered publisher resource names.
    identity = (model or "").rsplit("/", 1)[-1]
    if not identity:
        raise ModelRequestError("请填写模型 ID。")
    return quote(identity, safe="@")


def vertex_base_url(location):
    if location == "global":
        return "https://aiplatform.googleapis.com"
    if location in ("us", "eu"):
        return f"https://aiplatform.{location}.rep.googleapis.com"
    return f"https://{location}-aiplatform.googleapis.com"


class _GoogleKey:
    def _credentials(self, req=None, timeout_ms=None):
        key, auth, error = super()._credentials(req, timeout_ms)
        if not error and key and (key.lstrip().startswith("{") or re.search(r"\s", key)):
            error = {"kind": "auth", "detail": "请为此连接选择 Google API Key。"}
        return key, auth, error

    def _headers(self, key):
        return {"x-goog-api-key": key, "content-type": "application/json", "accept": "text/event-stream, application/json"}


class GeminiAdapter(_GoogleKey, _HttpAdapter):
    provider = kind = "google_gemini"
    supports_native_tools = True

    def __init__(self, *args, base_url=None, options=None, **kw):
        base_url = base_url or "https://generativelanguage.googleapis.com/" + (options or {}).get("api_version", "v1beta")
        super().__init__(*args, base_url=base_url, options=options, **kw)

    def _resource(self, model, project=None):
        return "/models/" + _model_id(model)

    def _url(self, model=None, project=None):
        return endpoint(self.base_url, self._resource(model or self.model, project) + ":streamGenerateContent", alt="sse")

    @staticmethod
    def _supports_stream_thoughts(model):
        name = _model_id(model).lower()
        if not name or any(tag in name for tag in ("embed", "imagen", "veo", "tts", "audio", "image-generation")):
            return False
        return name.startswith(("gemini-2.5", "gemini-3", "gemini-4")) or "thinking" in name

    @staticmethod
    def _thinking(req, model):
        thought = req.thinking or {}
        effort = reasoning_effort(req)
        if not thought and not effort:
            # Default streaming thought summaries act as SSE keep-alive heartbeats
            # for thinking-capable Gemini models; _on_event filters thought parts out of prose.
            if req.stream and GeminiAdapter._supports_stream_thoughts(model):
                return {"includeThoughts": True}
            return None
        settings = {}
        disabled = thought.get("type") == "disabled" or effort == "none"
        name = _model_id(model)
        if name.startswith("gemini-3"):
            if disabled:
                effort = "minimal"
            elif effort is None and thought.get("type") == "enabled":
                raise ModelRequestError("Gemini 3 使用思考档位，请将预算模式改为自适应并选择档位。")
            if effort:
                level = {"max": "high", "xhigh": "high"}.get(effort, effort)
                if "pro" in name and level == "minimal":
                    level = "low"
                if name.startswith("gemini-3-pro") and level == "medium":
                    level = "high"
                settings["thinkingLevel"] = level.upper()
        else:
            budgets = {"minimal": 128, "low": 1024, "medium": 4096, "high": 8192, "xhigh": 16384, "max": 24576}
            off_budget = 128 if name.startswith("gemini-2.5-pro") else 0
            settings["thinkingBudget"] = off_budget if disabled else thought.get("budget_tokens", budgets.get(effort, -1))
        if thought.get("display") and not disabled:
            settings["includeThoughts"] = thought["display"] == "summarized"
        return settings or None

    def _body(self, req, model):
        if req.messages:
            native_call_ids = {}
            for msg in req.messages:
                if msg.get("role") == "assistant":
                    for tc in msg.get("tool_calls") or []:
                        tc_id = tc.get("id")
                        call_id = (tc.get("provider_meta") or {}).get("call_id")
                        if tc_id and call_id:
                            native_call_ids[tc_id] = call_id
            contents = []
            for msg in req.messages:
                role = msg.get("role")
                if role == "user":
                    part = {"text": msg.get("content") if msg.get("content") is not None else ""}
                    if contents and contents[-1]["role"] == "user":
                        contents[-1]["parts"].append(part)
                    else:
                        contents.append({"role": "user", "parts": [part]})
                elif role == "assistant":
                    parts = []
                    text = msg.get("content")
                    if isinstance(text, str) and text:
                        parts.append({"text": text})
                    for tc in msg.get("tool_calls") or []:
                        fc_obj = {"name": tc.get("name") or "", "args": _tool_arguments_dict(tc)}
                        call_id = (tc.get("provider_meta") or {}).get("call_id")
                        if call_id:
                            fc_obj["id"] = call_id
                        part = {"functionCall": fc_obj}
                        sig = (tc.get("provider_meta") or {}).get("thoughtSignature")
                        if sig:
                            part["thoughtSignature"] = sig
                        parts.append(part)
                    if not parts:
                        parts.append({"text": ""})
                    contents.append({"role": "model", "parts": parts})
                elif role == "tool":
                    content = msg.get("content")
                    if isinstance(content, dict):
                        resp_obj = content
                    elif isinstance(content, str):
                        try:
                            parsed = json.loads(content)
                            resp_obj = parsed if isinstance(parsed, dict) else {"result": parsed}
                        except (TypeError, ValueError):
                            resp_obj = {"result": content}
                    else:
                        resp_obj = {"result": content}
                    fr_obj = {"name": msg.get("name") or "", "response": resp_obj}
                    call_id = native_call_ids.get(msg.get("tool_call_id"))
                    if call_id:
                        fr_obj["id"] = call_id
                    part = {"functionResponse": fr_obj}
                    if contents and contents[-1]["role"] == "user":
                        contents[-1]["parts"].append(part)
                    else:
                        contents.append({"role": "user", "parts": [part]})
        else:
            contents = [{"role": "user", "parts": [{"text": req.user}]}]
        body = {"contents": contents}
        if req.system:
            body["system_instruction"] = {"parts": [{"text": req.system}]}
        if req.tools:
            declarations = []
            for t in req.tools:
                decl = {
                    "name": t["name"],
                    "description": t.get("description", ""),
                }
                raw_schema = t.get("input_schema")
                if isinstance(raw_schema, dict):
                    cleaned_schema = _gemini_clean_schema(raw_schema, _is_root=True)
                    if cleaned_schema.get("properties"):
                        decl["parameters"] = cleaned_schema
                declarations.append(decl)
            body["tools"] = [{"functionDeclarations": declarations}]
        generation = {}
        if req.max_output_tokens is not None:
            generation["maxOutputTokens"] = req.max_output_tokens
        thinking = self._thinking(req, model)
        if thinking is not None:
            generation["thinkingConfig"] = thinking
        if req.response_schema is not None:
            generation["responseMimeType"] = "application/json"
        if generation:
            body["generationConfig"] = generation
        return body

    def _on_event(self, name, data, st):
        if not data:
            return None
        obj = json.loads(data)
        if obj.get("error"):
            error = obj["error"]
            st["_provider_error_raw"] = error
            status = error.get("code") if isinstance(error, dict) else None
            st["error"] = {"kind": _classify_http_status(status) if type(status) is int else "server",
                           "detail": "Gemini 流返回错误。"}
            return None
        st["model"] = obj.get("modelVersion") or st.get("model")
        st["request_id"] = obj.get("responseId") or st.get("request_id")
        u = obj.get("usageMetadata")
        if isinstance(u, dict):
            st["usage_raw"] = u
            output, thoughts = u.get("candidatesTokenCount"), u.get("thoughtsTokenCount")
            if type(thoughts) is int:
                output = (output or 0) + thoughts
            _merge_usage(st["usage"], {"input_tokens": u.get("promptTokenCount"), "output_tokens": output,
                "cache_read_input_tokens": u.get("cachedContentTokenCount"), "reasoning_tokens": thoughts})
        blocked = (obj.get("promptFeedback") or {}).get("blockReason")
        choices = obj.get("candidates") or []
        candidate = (choices[0] or {}) if choices else {}
        reason = candidate.get("finishReason") or blocked
        if reason and reason != "FINISH_REASON_UNSPECIFIED":
            st["terminal"] = "gemini_finish_reason"
            st["stop_reason"] = "length" if reason == "MAX_TOKENS" else reason
            if reason != "STOP":
                st["error"] = {"kind": "output_limit" if reason == "MAX_TOKENS" else "schema",
                               "detail": f"Gemini 未完成本次回答（{reason}）。"}
        parts = (candidate.get("content") or {}).get("parts", [])
        texts = []
        thought_texts = []
        for p in parts:
            if not isinstance(p, dict):
                continue
            if p.get("thought"):
                if isinstance(p.get("text"), str) and p["text"]:
                    thought_texts.append(p["text"])
            elif isinstance(p.get("text"), str):
                texts.append(p["text"])
            fc = p.get("functionCall")
            if isinstance(fc, dict) and fc.get("name"):
                args = fc.get("args") if isinstance(fc.get("args"), dict) else {}
                meta = {}
                native_id = fc.get("id")
                if native_id:
                    meta["call_id"] = str(native_id)
                if p.get("thoughtSignature"):
                    meta["thoughtSignature"] = p["thoughtSignature"]
                tc_idx = len(st.setdefault("tool_calls", []))
                st["tool_calls"].append({
                    "id": str(native_id) if native_id else f"gemini_call_{tc_idx}",
                    "name": str(fc["name"]),
                    "arguments": deepcopy(args),
                    "raw_arguments": json.dumps(args, ensure_ascii=False),
                    "provider_meta": meta,
                })
        if thought_texts:
            thought_piece = "".join(thought_texts)
            st["thought_chunks"] = st.get("thought_chunks", 0) + 1
            st["thought_chars"] = st.get("thought_chars", 0) + len(thought_piece)
            st["_thought_delta"] = thought_piece
        return "".join(texts)

    def _probe_request(self, model, project=None):
        return "GET", endpoint(self.base_url, "/models", pageSize=1000), None


class _VertexEndpoint:
    provider = kind = "google_vertex"

    def __init__(self, *args, base_url=None, options=None, **kw):
        options = options or {}
        self.auth_mode = options.get("auth_mode", "api_key")
        self.location = options.get("location", "global")
        # Derive Vertex's host instead of inheriting the Gemini API default.
        super().__init__(*args, base_url=base_url or vertex_base_url(self.location), options=options, **kw)

    def credential_status(self):
        if self.auth_mode == "adc":
            return "present" if google_auth.adc_present() else "missing"
        return super().credential_status()

    def project_hint(self):
        if self.auth_mode != "sa_json":
            return None
        key, error = self._resolve_key()
        if error:
            return None
        try:
            value = google_auth.service_account(key).get("project_id")
            return value if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9._:-]{1,256}", value) else None
        except google_auth.GoogleAuthError:
            return None

    def _credentials(self, req=None, timeout_ms=None):
        if self.auth_mode == "api_key":
            return super()._credentials(req, timeout_ms)
        if self.auth_mode not in ("sa_json", "adc"):
            return None, None, {"kind": "auth", "detail": "请选择 Vertex 支持的认证方式。"}
        project = self.options.get("project_id")
        try:
            if self.auth_mode == "sa_json":
                secret, error = self._resolve_key(req)
                if error:
                    return None, None, error
                credential = google_auth.service_account(secret)
                project = project or credential.get("project_id")
            else:
                credential = google_auth.load_adc()
            if not isinstance(project, str) or not re.fullmatch(r"[A-Za-z0-9._:-]{1,256}", project):
                raise google_auth.GoogleAuthError("请填写 Project ID，或选用含 project_id 的服务账号 JSON。", "schema")
            auth = {"project_id": project}
            if credential.get("type") == "authorized_user":
                quota = credential.get("quota_project_id", project)
                auth["quota_project"] = quota if isinstance(quota, str) and re.fullmatch(r"[A-Za-z0-9._:-]{1,256}", quota) else project
            token = google_auth.access_token(credential, client_factory=lambda: self._client(
                min(timeout_ms or config.MODEL_PROBE_TIMEOUT_MS, config.MODEL_PROBE_TIMEOUT_MS)))
        except google_auth.GoogleAuthError as exc:
            return None, None, {"kind": exc.kind, "detail": str(exc)}
        return token, auth, None

    def _vertex_resource(self, publisher, model, project):
        path = "" if httpx.URL(self.base_url).path.rstrip("/").endswith("/v1") else "/v1"
        if self.auth_mode != "api_key":
            project = project or self.options.get("project_id")
            if not project:
                raise ModelRequestError("Vertex AI 需要 Project ID。")
            path += f"/projects/{quote(project, safe='')}/locations/{self.location}"
        return f"{path}/publishers/{publisher}/models/{_model_id(model)}"

    def _request_headers(self, key, auth):
        if self.auth_mode == "api_key":
            return super()._request_headers(key, auth)
        headers = {"authorization": "Bearer " + key, "content-type": "application/json", "accept": "text/event-stream, application/json"}
        if auth.get("quota_project"):
            headers["x-goog-user-project"] = auth["quota_project"]
        return headers


class VertexGeminiAdapter(_VertexEndpoint, GeminiAdapter):
    def _resource(self, model, project=None):
        return self._vertex_resource("google", model, project)

    def _probe_request(self, model, project=None):
        if not model:
            raise ModelRequestError("Vertex 不提供已授权模型目录；请填写模型 ID 或在设置中使用候选列表。")
        return "POST", endpoint(self.base_url, self._resource(model, project) + ":countTokens"), {
            "contents": [{"role": "user", "parts": [{"text": "Connection check."}]}]}


class VertexAnthropicAdapter(_VertexEndpoint, AnthropicAdapter):
    def _credentials(self, req=None, timeout_ms=None):
        if self.auth_mode == "api_key":
            return None, None, {"kind": "auth", "detail": "Vertex Claude 需要服务账号 JSON 或 gcloud ADC。"}
        return super()._credentials(req, timeout_ms)

    def _url(self, model=None, project=None):
        return endpoint(self.base_url, self._vertex_resource("anthropic", model or self.model, project) + ":streamRawPredict")

    def _body(self, req, model):
        if req.max_output_tokens is None:
            raise ModelRequestError("Vertex Claude 需要明确填写最大输出 token 数。")
        body = super()._body(req, model)
        body.pop("model")
        body.pop("reasoning_effort", None)
        body["anthropic_version"] = "vertex-2023-10-16"
        if req.reasoning_effort and "output_config" not in body and req.reasoning_effort in ("low", "medium", "high", "xhigh", "max"):
            body["output_config"] = {"effort": req.reasoning_effort}
        return body

    def _probe_request(self, model, project=None):
        if not model:
            raise ModelRequestError("请先填写 Vertex Claude 模型 ID。")
        return "POST", endpoint(self.base_url, self._vertex_resource("anthropic", "count-tokens", project) + ":rawPredict"), {
            "model": model.rsplit("/", 1)[-1], "anthropic_version": "vertex-2023-10-16",
            "messages": [{"role": "user", "content": "Connection check."}]}


# ── Embedding（棒 BT · 记忆 M2；《记忆系统设计v1.md》§3 ③）──
# 数据流：记忆服务（memory_index.Embeddings）把要算向量的文本交给 `embed(texts)` → 每 config.EMBED_BATCH 条一次请求 →
# EmbeddingResult（向量按输入顺序、usage、每次请求一条 `calls`）。`calls` 只有条数、各条文本 sha256、usage、耗时、模型、状态、错误，
# 记忆服务原样写成 model.call_recorded(purpose="embedding")。密钥同棒 BR：只在这次调用的栈上，错误文本过 _scrub。
def text_sha256(text):
    return hashlib.sha256(str(text).encode("utf-8")).hexdigest()


@dataclass
class EmbeddingResult:
    status: str                                   # ok / failed / cancelled
    vectors: list = field(default_factory=list)   # 与输入同序（失败时只有已成功的那几批，调用方不用）
    usage: dict = None
    latency_ms: int = 0
    model: str = None
    dimensions: int = None                        # 返回向量的实际维度（服务端没按 dimensions 返回时与配置不同）
    error: dict = None                            # {"kind", "detail"} 或 None
    calls: list = field(default_factory=list)     # 每次 HTTP 请求一条：{input_count, input_sha256[], usage, latency_ms, model, status, error}
    provider_request_id: str = None
    meta: dict = field(default_factory=dict)      # dimensions_dropped：供应商不认 dimensions 参数，这一次起不再带
    delivery: dict = None


def _embed_call_record(texts, status, usage, latency_ms, model, error):
    return {"input_count": len(texts), "input_sha256": [text_sha256(t) for t in texts],
            "usage": dict(usage) if usage is not None else None, "latency_ms": int(latency_ms), "model": model,
            "status": status, "error": error, "provider_request_id": None,
            "delivery": delivery_info("completed" if status == "ok" else "outcome_unknown", "fixed_embedding_call",
                                      usage=usage, usage_complete=status == "ok" and usage is not None)}


def _add_embed_usage(total, usage):
    for k, value in (usage or {}).items():
        total[k] = int(total.get(k) or 0) + int(value)


def _b64_floats(text):
    """`encoding_format=base64` 形状的向量（小端 float32）→ 浮点列表。本适配器不要求这种格式，兼容服务若这样给也认。"""
    raw = base64.b64decode(text)
    n = len(raw) // 4
    return list(struct.unpack(f"<{n}f", raw[:n * 4]))


_CJK_RUN = re.compile(r"[\u3400-\u9fff\uf900-\ufaff]+")
_WORD_RUN = re.compile(r"[A-Za-z0-9]+")


class FakeEmbeddingAdapter:
    """确定性假 embedding（测试与演示）：汉字逐字（权 0.5）+ 相邻两字（权 1，不跨标点）+ 拉丁字母数字整词小写（权 1）
    → sha1 哈希到 `dimensions` 维、带正负号 → 归一化。没有语义：两段文本共享的字词越多，余弦越高。
    `fail`：{"kind", "detail"}（每批都失败）或 callable(texts) → 那样的 dict / None（None = 这一批成功）；`return_dimensions` 模拟服务端不按 dimensions 返回；
    `calls` 记每次请求收到的文本（测试断言用；不进任何录制）。"""

    provider = "fake"
    kind = "fake"
    key_ref = None

    def __init__(self, model="fake-embed", dimensions=None, batch=None, fail=None, delay_ms=0, return_dimensions=None):
        self.model = model or "fake-embed"
        self.dimensions = int(dimensions) if dimensions else config.EMBED_DIMENSIONS_DEFAULT
        self.batch = int(batch or config.EMBED_BATCH)
        self.fail = fail
        self.delay_ms = delay_ms
        self.return_dimensions = return_dimensions
        self.calls = []

    def describe(self):
        return {"adapter": self.provider, "model": self.model, "dimensions": self.dimensions}

    def key_status(self):
        return None

    @staticmethod
    def features(text):
        t = str(text or "")
        out = []
        for run in _CJK_RUN.findall(t):
            out += [(ch, 0.5) for ch in run]
            out += [(run[i:i + 2], 1.0) for i in range(len(run) - 1)]
        out += [(w.lower(), 1.0) for w in _WORD_RUN.findall(t)]
        return out

    @classmethod
    def vector(cls, text, dims):
        v = [0.0] * int(dims)
        for feat, w in cls.features(text):
            h = hashlib.sha1(feat.encode("utf-8")).digest()
            v[int.from_bytes(h[:4], "big") % len(v)] += w if h[4] & 1 else -w
        n = math.sqrt(sum(x * x for x in v))
        return [x / n for x in v] if n else v

    def embed(self, texts, *, cancel_token=None, timeout_ms=None):
        t0 = time.time()
        texts = [str(t) for t in texts]
        out = EmbeddingResult(status="ok", model=self.model, usage={})
        for i in range(0, len(texts), self.batch):
            if cancel_token is not None and cancel_token.cancelled:
                out.status, out.error = "cancelled", {"kind": "cancelled", "detail": "取消"}
                break
            chunk = texts[i:i + self.batch]
            self.calls.append(list(chunk))
            t1 = time.time()
            if self.delay_ms:
                time.sleep(float(self.delay_ms) / 1000.0)
            err = self.fail(chunk) if callable(self.fail) else self.fail
            ms = int((time.time() - t1) * 1000)
            if err:
                out.calls.append(_embed_call_record(chunk, "failed", None, ms, self.model, dict(err)))
                out.status, out.error = "failed", dict(err)
                break
            dims = int(self.return_dimensions or self.dimensions)
            usage = {"input_tokens": sum(max(1, len(t) // 2) for t in chunk), "output_tokens": 0}
            out.vectors.extend(self.vector(t, dims) for t in chunk)
            out.dimensions = dims
            _add_embed_usage(out.usage, usage)
            out.calls.append(_embed_call_record(chunk, "ok", usage, ms, self.model, None))
        out.latency_ms = int((time.time() - t0) * 1000)
        out.usage = out.usage or None
        out.delivery = (delivery_of(out.calls[-1]) if out.status == "failed" and out.calls else
                        delivery_info("completed" if out.status == "ok" else "not_sent", "fixed_embedding_result",
                                      usage=out.usage, usage_complete=out.status == "ok"))
        return out


class OpenAICompatEmbeddingAdapter(_HttpAdapter):
    """OpenAI 兼容 embedding：POST {base_url}/embeddings，体 `{model, input: [...], dimensions?}`，非流式；每批 ≤ `batch`（缺省 config.EMBED_BATCH）。
    响应 `data[].embedding`（按 `index` 排；base64 字符串也认）+ `usage.prompt_tokens`（缺就记 0）。
    `dimensions`：缺省 config.EMBED_DIMENSIONS_DEFAULT（roles.embedding 显式 null / 0 → 不带）；供应商 400 且说明里提到 dimension（不认这个参数）→
    这一批去掉 dimensions 重发一次、之后都不带（`meta.dimensions_dropped`）；服务端忽略它、返回别的长度 → 照实记 `dimensions`，由调用方写日志。
    密钥 / 错误分类（401·403 auth、429 rate_limit、5xx server、其余 4xx schema、超时 timeout、其余传输 transport）/ 本机直连 / 环境代理同棒 BR。"""

    provider = "openai-compatible"
    kind = "openai-compatible"
    default_base_url = None
    key_required = False

    def __init__(self, model=None, base_url=None, key_ref=None, secrets_lookup=None, transport=None, dimensions=None, batch=None, options=None):
        super().__init__(model=model, base_url=base_url, key_ref=key_ref, secrets_lookup=secrets_lookup, transport=transport, options=options)
        self.dimensions = int(dimensions) if dimensions else None
        self.batch = int(batch or config.EMBED_BATCH)
        self.send_dimensions = self.dimensions is not None
        self.dimensions_dropped = False

    def describe(self):
        return {"adapter": self.provider, "model": self.model, "base_url": self.base_url, "dimensions": self.dimensions}

    def _url(self, model=None, project=None):
        return endpoint(self.base_url, "/embeddings")

    def _headers(self, key):
        h = {"content-type": "application/json", "accept": "application/json"}
        if key:
            h["authorization"] = "Bearer " + key
        return h

    def _body(self, texts, model):
        body = {"model": model, "input": list(texts)}
        if self.send_dimensions and self.dimensions:
            body["dimensions"] = self.dimensions
        return body

    def _probe_request(self, model, project=None):
        return "GET", endpoint(self.base_url, "/models"), None

    def key_status(self):
        """不发请求，只看密钥取不取得到：None = 取得到（或这条供应商不需要）；否则 `key_ref_missing:<name>`。值不出这个函数。"""
        if getattr(self, "auth_mode", None) == "adc":
            return None if self.credential_status() == "present" else "gcloud_adc_missing"
        _, error = self._resolve_key()
        return error["detail"] if error else None

    def _parse_embedding(self, data):
        items = data.get("data")
        u = data.get("usage") or {}
        usage = {}
        if isinstance(u, dict):
            _merge_usage(usage, {"input_tokens": u.get("prompt_tokens", u.get("total_tokens"))})
        return items, usage or None, data.get("model"), data.get("id")

    def _client_for(self, timeout_ms):
        total = max(1.0, float(timeout_ms or config.EMBED_TIMEOUT_MS) / 1000.0)
        timeout = httpx.Timeout(total, connect=min(float(config.HTTP_CONNECT_TIMEOUT_S), total))
        trust_env = bool(config.HTTP_TRUST_ENV_PROXY) and not self._is_loopback()
        return httpx.Client(timeout=timeout, transport=self.transport, trust_env=trust_env)

    def _post(self, client, headers, key, chunk, url):
        body = self._body(chunk, self.model)
        self.last_request_shape = body
        t1, rid, status, chunks = time.time(), None, None, []

        def done(call_status, error=None, usage=None, model=None, delivery=None, **extra):
            rec = _embed_call_record(chunk, call_status, usage, int((time.time() - t1) * 1000), model or self.model, error)
            rec.update(provider_request_id=rid, http_status=status, reported_model=model, delivery=delivery or delivery_info(
                "completed" if status == 200 and call_status == "ok" else "outcome_unknown",
                "embedding_response_complete" if status == 200 else "embedding_unconfirmed", usage=usage,
                usage_complete=call_status == "ok" and usage is not None))
            return {"rec": rec, "request_id": rid, **extra}

        def fail(kind, detail, delivery=None, **extra):
            return done("failed", {"kind": kind, "detail": _scrub(detail, key)[:800]}, delivery=delivery, **extra)
        try:
            with client.stream("POST", url, headers=headers, json=body) as resp:
                rid = resp.headers.get("x-request-id") or resp.headers.get("request-id")
                status = resp.status_code
                for piece in resp.iter_bytes():
                    chunks.append(piece)
        except Exception as exc:
            delivery = (_transport_delivery(exc) if status is None else
                        delivery_info("outcome_unknown", "embedding_response_interrupted"))
            return fail(_classify_httpx_exc(exc), type(exc).__name__, delivery=delivery,
                        raw_partial=_scrub(_decode(b"".join(chunks)), key))
        text = _decode(b"".join(chunks)).strip()
        if status != 200:
            rejected = _known_rejection(status, text)
            delivery = delivery_info("known_rejected" if rejected else "outcome_unknown",
                "http_rejection_complete" if rejected else "http_error_unconfirmed", retry_safe=rejected and _retryable_rejection(status, text))
            dims_rejected = bool(rejected and status == 400 and "dimensions" in body and _dimensions_rejected(text))
            return fail(_classify_http_status(status), f"http_{status} {text[:400]}", delivery=delivery, dims_rejected=dims_rejected)
        complete = delivery_info("completed", "embedding_response_complete")
        try:
            data = json.loads(text)
        except ValueError as exc:
            return fail("schema", f"响应不是 JSON：{exc}", delivery=complete, raw_partial=_scrub(text, key))
        try:
            items, usage, reported_model, response_id = self._parse_embedding(data) if isinstance(data, dict) else (None, None, None, None)
        except (AttributeError, KeyError, TypeError, ValueError):
            items, usage, reported_model, response_id = None, None, None, None
        complete = delivery_info("completed", "embedding_response_complete", usage=usage, usage_complete=usage is not None)
        if not isinstance(items, list):
            return done("failed", {"kind": "schema", "detail": "响应里没有 data 数组"}, usage=usage, delivery=complete)
        if all(isinstance(it, dict) and isinstance(it.get("index"), int) for it in items):
            items = sorted(items, key=lambda it: it["index"])
        vecs = []
        for n, it in enumerate(items):
            emb = it.get("embedding") if isinstance(it, dict) else None
            try:
                if isinstance(emb, str):
                    emb = _b64_floats(emb)
                vec = [float(x) for x in emb] if isinstance(emb, list) else []
            except (TypeError, ValueError, OverflowError):
                vec = []
            if not vec or not all(math.isfinite(x) for x in vec):
                return done("failed", {"kind": "schema", "detail": f"第 {n} 条没有有效 embedding"}, usage=usage, delivery=complete)
            vecs.append(vec)
        if len(vecs) != len(chunk) or any(len(v) != len(vecs[0]) for v in vecs):
            return done("failed", {"kind": "schema", "detail": "返回向量条数或维度不一致"}, usage=usage, delivery=complete)
        rid = rid or response_id
        return done("ok", usage=usage, model=reported_model, delivery=complete,
                    vectors=vecs, dims=len(vecs[0]))

    def embed(self, texts, *, cancel_token=None, timeout_ms=None):
        t0 = time.time()
        texts = [str(t) for t in texts]
        out = EmbeddingResult(status="ok", model=self.model, usage={})
        if not self.base_url or not self.model:
            out.status, out.error = "failed", {"kind": "schema", "detail": "没有配置 embedding 地址或模型名"}
            out.delivery = delivery_info("not_sent", "embedding_unconfigured")
            out.usage = None
            return out
        if cancel_token is not None and cancel_token.cancelled:
            return EmbeddingResult(status="cancelled", model=self.model, error={"kind": "cancelled", "detail": "取消"},
                                   delivery=delivery_info("not_sent", "cancelled_before_send"))
        key, auth, err = self._credentials(timeout_ms=timeout_ms or config.EMBED_TIMEOUT_MS)
        if err:
            out.status, out.error, out.usage = "failed", err, None
            out.delivery = delivery_info("not_sent", "key_unavailable")
            return out
        headers = self._request_headers(key, auth)
        try:
            url = self._url(self.model, auth.get("project_id"))
            with self._client_for(timeout_ms) as client:
                for i in range(0, len(texts), self.batch):
                    if cancel_token is not None and cancel_token.cancelled:
                        out.status, out.error = "cancelled", {"kind": "cancelled", "detail": "取消"}
                        out.delivery = delivery_info("not_sent" if not out.calls else "completed",
                                                     "cancelled_before_next_batch", usage=out.usage)
                        break
                    chunk = texts[i:i + self.batch]
                    r = self._post(client, headers, key, chunk, url)
                    out.calls.append(r["rec"])
                    _add_embed_usage(out.usage, r["rec"]["usage"])
                    if (r.get("dims_rejected") and self.send_dimensions
                            and delivery_of(r["rec"])["state"] == "known_rejected"
                            and not (cancel_token is not None and cancel_token.cancelled)):
                        self.send_dimensions, self.dimensions_dropped = False, True
                        out.meta["dimensions_dropped"] = True
                        r = self._post(client, headers, key, chunk, url)
                        out.calls.append(r["rec"])
                        _add_embed_usage(out.usage, r["rec"]["usage"])
                    out.provider_request_id = r.get("request_id") or out.provider_request_id
                    if r["rec"]["status"] != "ok":
                        out.status, out.error = "failed", r["rec"]["error"]
                        out.delivery = delivery_of(r["rec"])
                        if r.get("raw_partial"):
                            out.meta["raw_partial"] = r["raw_partial"]
                        break
                    out.vectors.extend(r["vectors"])
                    out.dimensions, out.model = r["dims"], r["rec"]["model"] or out.model
        except Exception as exc:
            local_error = local_http_setup_error(exc) if not out.calls else None
            out.status, out.error = "failed", local_error or {"kind": "transport", "detail": _scrub(type(exc).__name__, key)}
            out.delivery = delivery_info("not_sent" if not out.calls else "outcome_unknown",
                "local_socks_support_missing" if local_error else "embedding_client_failed", usage=out.usage)
        out.usage = out.usage or None
        if out.delivery is None:
            out.delivery = delivery_info("completed", "embedding_batches_complete", usage=out.usage,
                                         usage_complete=all(delivery_of(c).get("usage_complete") for c in out.calls))
        else:
            out.delivery["usage_observed_keys"] = sorted(out.usage) if out.usage is not None else []
            out.delivery["usage_complete"] = False
        out.latency_ms = int((time.time() - t0) * 1000)
        return out


class AzureOpenAIEmbeddingAdapter(_AzureEndpoint, OpenAICompatEmbeddingAdapter):
    def _url(self, model=None, project=None):
        return self._azure_url("embeddings", model or self.model)


class GeminiEmbeddingAdapter(_GoogleKey, OpenAICompatEmbeddingAdapter):
    provider = kind = "google_gemini"
    key_required = True

    def __init__(self, *args, base_url=None, options=None, **kw):
        base_url = base_url or "https://generativelanguage.googleapis.com/" + (options or {}).get("api_version", "v1beta")
        kw["batch"] = 1
        super().__init__(*args, base_url=base_url, options=options, **kw)

    def _url(self, model=None, project=None):
        return endpoint(self.base_url, "/models/" + _model_id(model or self.model) + ":embedContent")

    def _body(self, texts, model):
        body = {"model": "models/" + model.rsplit("/", 1)[-1], "content": {"parts": [{"text": texts[0]}]}}
        if self.send_dimensions:
            body["outputDimensionality"] = self.dimensions
        return body

    def _parse_embedding(self, data):
        embedding = data.get("embedding") or {}
        return [{"embedding": embedding.get("values")}], None, None, None


class VertexGeminiEmbeddingAdapter(_VertexEndpoint, GeminiEmbeddingAdapter):
    def _use_embed_content(self, model):
        return self.auth_mode == "api_key" or _model_id(model).startswith("gemini-embedding-2")

    def _url(self, model=None, project=None):
        model = model or self.model
        method = ":embedContent" if self._use_embed_content(model) else ":predict"
        return endpoint(self.base_url, self._vertex_resource("google", model, project) + method)

    def _body(self, texts, model):
        if self._use_embed_content(model):
            body = {"content": {"parts": [{"text": texts[0]}]}}
            if self.send_dimensions:
                body["embedContentConfig"] = {"outputDimensionality": self.dimensions}
            return body
        body = {"instances": [{"content": text} for text in texts]}
        if self.send_dimensions:
            body["parameters"] = {"outputDimensionality": self.dimensions}
        return body

    def _parse_embedding(self, data):
        predictions = data.get("predictions")
        if not isinstance(predictions, list):
            items, _, model, rid = super()._parse_embedding(data)
            tokens = (data.get("usageMetadata") or {}).get("promptTokenCount")
            return items, {"input_tokens": tokens} if type(tokens) is int else None, model, rid
        embeddings = [row["embeddings"] for row in predictions]
        tokens = [(row.get("statistics") or {}).get("token_count") for row in embeddings]
        usage = {"input_tokens": sum(tokens)} if tokens and all(type(n) is int for n in tokens) else None
        return [{"embedding": row.get("values")} for row in embeddings], usage, data.get("model"), None


def embedding_dimensions(role):
    """roles.embedding.dimensions：没写 → config.EMBED_DIMENSIONS_DEFAULT；显式 null / 0 / 负数 → None（请求里不带）；写坏了按缺省。"""
    role = role if isinstance(role, dict) else {}
    if "dimensions" not in role:
        return config.EMBED_DIMENSIONS_DEFAULT
    d = role.get("dimensions")
    if d is None:
        return None
    try:
        d = int(d)
    except (TypeError, ValueError):
        return config.EMBED_DIMENSIONS_DEFAULT
    return d if d > 0 else None


def embedding_adapter_from_config(host_config, log=None, secrets_lookup=None, transport=None):
    """`roles.embedding {provider, model, dimensions}`（形状照 roles.beat）→ (适配器 | None, 说明)。
    openai-compatible → OpenAICompatEmbeddingAdapter；fake → FakeEmbeddingAdapter；没配 / provider 找不到 / 这种 kind 没有 embedding 接口
    （anthropic、claude_cli）→ (None, {reason})——调用方退回精确匹配，不落到任何缺省供应商。"""
    from .model_roles import resolve_role
    selected = resolve_role(host_config, "embedding")
    prov = selected["provider"] or {}
    kind = prov.get("kind")
    info = {"source": prov.get("id"), "kind": kind, "model": selected["model"],
        "dimensions": selected["dimensions"], "reason": None, "selection": selected}
    if selected["state"] != "ready":
        issue = selected["issues"][0]
        info["reason"] = "not_configured" if selected["state"] == "not_configured" else issue["code"].lower()
        return None, info
    if kind == "fake":
        return FakeEmbeddingAdapter(model=info["model"] or "fake-embed", dimensions=info["dimensions"]), info
    if kind in HTTP_EMBEDDING_ADAPTERS:
        return HTTP_EMBEDDING_ADAPTERS[kind](model=info["model"], base_url=prov.get("base_url"), key_ref=prov.get("key_ref"),
            options=prov.get("options"), secrets_lookup=secrets_lookup, dimensions=info["dimensions"], transport=transport), info
    info["reason"] = f"unsupported_kind:{kind}"
    return None, info


def probe_provider(prov, model=None, secrets_lookup=None, transport=None, timeout_ms=None):
    """`POST /model/probe {provider_id}` 的实现：一条 providers[] → 建对应适配器 → 一次最小请求。
    kind 没有适配器 → {ok: false, error: {kind: transport}}。密钥只经 secrets_lookup 在栈上取用。"""
    prov = prov if isinstance(prov, dict) else {}
    kind = prov.get("kind")
    base = {"ok": False, "provider": prov.get("id"), "kind": kind, "model": model, "latency_ms": 0}
    if kind in HTTP_ADAPTER_KINDS:
        ad = make_adapter(kind, model=model, base_url=prov.get("base_url"), key_ref=prov.get("key_ref"),
                          options=prov.get("options"), secrets_lookup=secrets_lookup, transport=transport)
    elif kind in ("claude_cli", "fake"):
        base.update({"ok": True, "detail": f"{kind} 不经 HTTP，无需探测"})
        return base
    else:
        base["error"] = {"kind": "transport", "detail": f"未知的 provider kind：{kind!r}"}
        return base
    out = ad.probe(model=model, timeout_ms=timeout_ms)
    out["provider"] = prov.get("id")
    return out


HTTP_TEXT_ADAPTERS = {
    "anthropic": AnthropicAdapter, "openai-compatible": OpenAICompatAdapter, "google_gemini": GeminiAdapter,
    "azure_openai": AzureOpenAIAdapter, "openai_responses": OpenAIResponsesAdapter,
}
HTTP_EMBEDDING_ADAPTERS = {
    "openai-compatible": OpenAICompatEmbeddingAdapter, "azure_openai": AzureOpenAIEmbeddingAdapter,
    "google_gemini": GeminiEmbeddingAdapter, "google_vertex": VertexGeminiEmbeddingAdapter,
}


def make_adapter(name, **kw):
    if name == "fake":
        return FakeAdapter(**kw)
    if name == "claude_cli":
        return ClaudeCliAdapter(**kw)
    if name == 'codex_cli':
        from .codex_cli import CodexCliAdapter
        return CodexCliAdapter(**kw)
    if name == 'kimi_cli':
        from .kimi_cli import KimiCliAdapter
        return KimiCliAdapter(**kw)
    if name == "google_vertex":
        return (VertexAnthropicAdapter if vertex_claude(kw.get("model")) else VertexGeminiAdapter)(**kw)
    if name in HTTP_TEXT_ADAPTERS:
        return HTTP_TEXT_ADAPTERS[name](**kw)
    raise ValueError(f"未知模型适配器：{name}")


# ── 配置里出现了没有适配器的 kind ──
class UnavailableAdapter:
    """连接类型或用途配置不可用时的占位：每次调用直接交回 auth 失败，
    叙述服务据此写 `beat.failed(error_kind=auth)`，进程不崩；`/health.narrator.adapter` 报 `unavailable`。"""

    provider = "unavailable"

    def __init__(self, kind, model=None, detail=None):
        self.kind = kind
        self.model = model
        self.detail = detail or f"未知的 provider kind：{kind!r}"

    def call(self, req, on_delta=None, on_progress=None, on_thought=None):
        return ModelResult(status="failed", attempt=req.attempt, model=self.model,
                           error={"kind": "auth", "detail": self.detail},
                           delivery=delivery_info("not_sent", "adapter_unavailable"))


def adapter_from_config(host_config, log=None, secrets_lookup=None, purpose="beat", transport=None):
    """启动包 / `POST /host/config` 的 `config` → (适配器, 说明)。
    `purpose="embedding"`（棒 BT）：读 `roles.embedding`，交给 `embedding_adapter_from_config`（没配时回 (None, {reason})，不落到命令行缺省）。

    数据流：`roles.beat.provider` 指向 `providers[]` 里的一条 → 按它的 `kind` 建适配器，`roles.beat.model` 透传。
    未配置的beat/reading各用自身CLI默认；显式坏引用不可用，不退到其它连接。
    `kind` 为 fake 时可带 `fixtures`（固定回复目录，缺省 `service/fixtures/narrator/`）。
    anthropic / openai-compatible：`base_url` 与 `key_ref` 原样交给适配器；密钥值由 `secrets_lookup(name)` 在每次调用时取
    （宿主给 `Host.secret_lookup`，`POST /host/secrets` 换表后下一拍即用，适配器实例不用重建）。"""
    if purpose == "embedding":
        return embedding_adapter_from_config(host_config, log=log, secrets_lookup=secrets_lookup, transport=transport)
    from .model_roles import resolve_role
    selected = resolve_role(host_config, purpose)
    prov = selected["provider"] or {}
    model = selected["model"]
    if selected["state"] != "ready":
        detail = selected["issues"][0]["detail"]
        return UnavailableAdapter("configuration", model, detail=detail), {"source": None, "kind": "unavailable",
            "reason": selected["issues"][0]["code"], "selection": selected}
    kind = prov.get("kind")
    info = {"source": "default" if selected["mode"] == "default" else prov["id"], "kind": kind,
        "reason": None, "selection": selected}
    if kind == "claude_cli":
        return _selected_adapter(ClaudeCliAdapter(model=model), selected), info
    if kind == 'codex_cli':
        from .codex_cli import CodexCliAdapter
        return _selected_adapter(CodexCliAdapter(model=model, purpose=purpose), selected), info
    if kind == 'kimi_cli':
        from .kimi_cli import KimiCliAdapter
        return _selected_adapter(KimiCliAdapter(model=model, purpose=purpose), selected), info
    if kind == "fake":
        return _selected_adapter(FakeAdapter(fixtures_dir=prov.get("fixtures") or None), selected), info
    if kind in HTTP_ADAPTER_KINDS:
        adapter = make_adapter(kind, model=model, base_url=prov.get("base_url"), key_ref=prov.get("key_ref"),
                               options=prov.get("options"), secrets_lookup=secrets_lookup, transport=transport)
        return _selected_adapter(adapter, selected), info
    info["reason"] = f"未知的 provider kind：{kind!r}"
    return UnavailableAdapter(kind, model, detail=info["reason"]), info
