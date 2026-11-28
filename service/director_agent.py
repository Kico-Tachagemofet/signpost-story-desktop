"""Shared Claudian-style Director Agent runtime and cross-provider model routing.

Used by both DND (`director_dnd_agent.py`) and SillyTavern (`sillytavern_runtime.py`).
Supports native multi-turn `messages` / `tools` across HTTP adapter families and
falls back to `<tool_call>` / `<tool_result>` orchestration for CLI or stub adapters.
"""
from copy import deepcopy
from dataclasses import dataclass, field
import inspect
import json
import re
from urllib.parse import urlsplit

from . import config
from .model_layer import (
    CancelToken,
    ModelRequest,
    UnavailableAdapter,
    _selected_adapter,
    adapter_from_config,
    delivery_info,
    make_adapter,
    prepare_request,
)
from .model_roles import (
    CLI_KINDS,
    HTTP_KINDS,
    connection_base,
    connection_options,
    resolve_role,
    vertex_claude,
)

DEFAULT_ANTHROPIC_DIRECTOR_MAX_TOKENS = 8192

_TOOL_RUNNING_LABELS = {
    "materials_discover": "正在查看可用资料清单…",
    "materials_search": "正在检索相关资料…",
    "materials_read": "正在翻阅原文资料…",
    "materials_links": "正在检查资料关联引用…",
    "materials_follow": "正在跟进关联资料…",
    "inspect_game_state": "正在查看当前战局与队伍状态…",
    "inspect_theater_config": "正在查看当前剧场配置…",
    "propose_director_update": "正在整理导演指导建议…",
    "propose_theater_patch": "正在校验剧场调整方案…",
    "propose_spirit_management": "正在整理管理入口建议…",
    "prepare_sidequest_candidate": "正在后台生成单盲盖牌支线底稿…",
}

_TOOL_CALL_RE = re.compile(r"<tool_call\b[^>]*>\s*(.*?)\s*</tool_call>", re.DOTALL | re.IGNORECASE)
_UNCLOSED_TOOL_CALL_RE = re.compile(r"<tool_call\b.*$", re.DOTALL | re.IGNORECASE)
_STRAY_TOOL_TAG_RE = re.compile(r"</?tool_call\b[^>]*>", re.IGNORECASE)
_CODE_FENCE_RE = re.compile(r"^```(?:json)?\s*\r?\n?(.*?)\r?\n?```$", re.DOTALL | re.IGNORECASE)


def _strip_xml_tool_calls(text):
    """Remove paired, unclosed/truncated, or stray `<tool_call>` tags from prose."""
    cleaned = _TOOL_CALL_RE.sub("", text or "")
    cleaned = _UNCLOSED_TOOL_CALL_RE.sub("", cleaned)
    cleaned = _STRAY_TOOL_TAG_RE.sub("", cleaned)
    return cleaned.strip()

_NON_NATIVE_TOOL_GUIDE = (
    "\n\n## 可用工具与按需调用方式\n"
    "当前连接不支持原生工具协议。你可以按需使用以下只读/提案工具：\n"
    "{tool_list}\n\n"
    "调用规则：\n"
    "1. 闲聊、吐槽、直接感受或已掌握足够信息时，请**不要输出 `<tool_call>`**，直接用自然语言回复。\n"
    "2. 只有确实需要翻查资料或提交正式修改提案时，才输出一个或多个如下格式的块：\n"
    "<tool_call>{{\"name\": \"工具名\", \"arguments\": {{...}}}}</tool_call>\n"
    "3. 若本轮需要调用工具，请只输出 `<tool_call>...</tool_call>` 块，等待 `<tool_result>` 返回后再答复。"
)


@dataclass
class AgentRunResult:
    status: str
    reply_text: str = ""
    model: str | None = None
    usage: dict | None = None
    error: dict | None = None
    tool_traces: list = field(default_factory=list)
    raw_text: str = ""
    delivery: dict | None = None


def _role_order(fallback_purpose="director"):
    order = []
    for name in (fallback_purpose, "director", "director_light", "beat"):
        if name and name not in order:
            order.append(name)
    return order


def _all_role_search_order(fallback_purpose="director", roles=None):
    order = []
    base = (
        fallback_purpose,
        "director",
        "director_light",
        "beat",
        "reading",
        "memory",
        "combat_arbiter",
        "director_probe",
        "speech_translation",
        "scene",
        "event_gen",
        "sidequest_gen",
    )
    for name in base:
        if name and name not in order:
            order.append(name)
    if isinstance(roles, dict):
        for name in sorted(roles):
            if name not in order:
                order.append(name)
    return order


def _format_label(provider_id, model, kind):
    if model:
        return f"{model} ({provider_id})" if provider_id else str(model)
    if provider_id:
        return f"{provider_id} ({kind})"
    if kind == "claude_cli":
        return "Claude CLI"
    return str(kind or "未配置模型")


def _default_anthropic_max_tokens(selection):
    thinking = selection.get("thinking") if isinstance(selection, dict) else None
    if isinstance(thinking, dict) and thinking.get("type") == "enabled":
        budget = thinking.get("budget_tokens")
        if type(budget) is int and budget >= DEFAULT_ANTHROPIC_DIRECTOR_MAX_TOKENS:
            return budget + 2048
    return DEFAULT_ANTHROPIC_DIRECTOR_MAX_TOKENS


def _is_anthropic_wire(kind, model):
    return kind == "anthropic" or (kind == "google_vertex" and vertex_claude(model))


def _resolve_default_selection(cfg, fallback_purpose="director"):
    for purpose in _role_order(fallback_purpose):
        sel = resolve_role(cfg, purpose)
        if sel["state"] == "ready":
            return sel
        if sel["state"] == "invalid":
            return sel
    return resolve_role(cfg, "beat")


def _provider_is_usable(prov):
    if not isinstance(prov, dict):
        return False
    pid = prov.get("id")
    kind = prov.get("kind")
    if not isinstance(pid, str) or not pid or kind not in (*CLI_KINDS, *HTTP_KINDS):
        return False
    if kind in HTTP_KINDS:
        try:
            options = connection_options(kind, prov.get("options", {}))
            connection_base(kind, prov.get("base_url"), options)
        except ValueError:
            return False
    return True


def list_director_model_choices(host_config):
    """Collect default director model + deduplicated selectable (provider_id, model) options."""
    cfg = host_config if isinstance(host_config, dict) else {}
    default_sel = _resolve_default_selection(cfg, fallback_purpose="director")
    if default_sel.get("state") == "ready":
        d_prov = default_sel.get("provider") or {}
        d_pid = None if default_sel.get("mode") == "default" else d_prov.get("id")
        d_kind = d_prov.get("kind") or "unavailable"
        d_model = default_sel.get("model")
        default_entry = {
            "option_id": "default",
            "provider_id": d_pid,
            "model": d_model,
            "kind": d_kind,
            "label": _format_label(d_pid, d_model, d_kind),
        }
    else:
        default_entry = {
            "option_id": "default",
            "provider_id": None,
            "model": None,
            "kind": "unavailable",
            "label": "未配置可用模型",
        }

    providers = cfg.get("providers") or []
    roles = cfg.get("roles") or {}
    usable_providers = {}
    for prov in providers:
        if _provider_is_usable(prov):
            usable_providers[prov["id"]] = prov

    role_purposes_by_pid = {}
    if isinstance(roles, dict):
        for purpose, role_cfg in roles.items():
            if isinstance(role_cfg, dict) and isinstance(role_cfg.get("provider"), str):
                role_purposes_by_pid.setdefault(role_cfg["provider"], set()).add(purpose)

    options = []
    seen_pairs = set()

    def add_option(pid, model, kind):
        key = (pid, model or "")
        if key in seen_pairs:
            return
        seen_pairs.add(key)
        options.append({
            "option_id": f"{pid}::{model or ''}",
            "provider_id": pid,
            "model": model,
            "kind": kind,
            "label": _format_label(pid, model, kind),
        })

    # 1. Collect (provider_id, model) pairs from non-embedding roles in priority order.
    if isinstance(roles, dict):
        for purpose in _all_role_search_order("director", roles):
            if purpose == "embedding":
                continue
            role_cfg = roles.get(purpose)
            if not isinstance(role_cfg, dict):
                continue
            pid = role_cfg.get("provider")
            prov = usable_providers.get(pid)
            if not prov:
                continue
            kind = prov["kind"]
            raw_model = role_cfg.get("model")
            model = raw_model.strip() if isinstance(raw_model, str) and raw_model.strip() else None
            if kind in HTTP_KINDS and model is None:
                continue
            add_option(pid, model, kind)

    # 2. Ensure usable CLI / fake providers (or HTTP providers carrying an explicit default model)
    # appear even if unassigned to any role. Never emit model-less HTTP options (`pid::`) since
    # HTTP adapters require an explicit model name and the dropdown has no freeform model input.
    for prov in providers:
        if not _provider_is_usable(prov):
            continue
        pid = prov["id"]
        kind = prov["kind"]
        purposes = role_purposes_by_pid.get(pid, set())
        if purposes == {"embedding"}:
            continue
        has_role_entry = any(pair_pid == pid for pair_pid, _ in seen_pairs)
        if has_role_entry:
            continue
        if kind in CLI_KINDS or kind == "fake":
            add_option(pid, None, kind)
        elif kind in HTTP_KINDS:
            fallback_model = prov.get("model")
            if isinstance(fallback_model, str) and fallback_model.strip():
                add_option(pid, fallback_model.strip(), kind)

    return {"default": default_entry, "options": options}


def resolve_director_adapter(
    host_config,
    *,
    secrets_lookup=None,
    model_override=None,
    fallback_purpose="director",
    transport=None,
):
    """Resolve the Director adapter and normalized model metadata."""
    from .host import HostError

    cfg = host_config if isinstance(host_config, dict) else {}

    has_override = False
    if model_override is not None:
        if not isinstance(model_override, dict):
            raise HostError("MODEL_OVERRIDE_INVALID", 422, "model_override 需要包含 provider_id 的对象。")
        raw_pid = model_override.get("provider_id")
        raw_model = model_override.get("model")
        if raw_pid in (None, "") and raw_model in (None, ""):
            has_override = False
        else:
            has_override = True

    if not has_override:
        sel = _resolve_default_selection(cfg, fallback_purpose=fallback_purpose)
        if sel["state"] != "ready":
            detail = (sel.get("issues") or [{}])[0].get("detail") or "请先配置导演或叙述模型连接。"
            return UnavailableAdapter("configuration", sel.get("model"), detail=detail), {
                "provider": "unavailable",
                "provider_id": None,
                "model": sel.get("model"),
                "kind": "unavailable",
                "effective_role": sel.get("effective_role", fallback_purpose),
                "overridden": False,
            }
        purpose = sel["purpose"]
        adapter, info = adapter_from_config(
            cfg,
            secrets_lookup=secrets_lookup,
            purpose=purpose,
            transport=transport,
        )
        prov = sel.get("provider") or {}
        kind = info.get("kind") or prov.get("kind") or "unavailable"
        model = getattr(adapter, "model", None) or sel.get("model")
        if _is_anthropic_wire(kind, model) and getattr(adapter, "request_max_output_tokens", None) is None:
            adapter.request_max_output_tokens = _default_anthropic_max_tokens(sel)
        provider_id = None if sel.get("mode") == "default" else prov.get("id")
        return adapter, {
            "provider": getattr(adapter, "provider", kind),
            "provider_id": provider_id,
            "model": model,
            "kind": kind,
            "effective_role": sel.get("effective_role", purpose),
            "overridden": False,
        }

    provider_id = model_override.get("provider_id")
    if not isinstance(provider_id, str) or not provider_id.strip():
        raise HostError("MODEL_OVERRIDE_NOT_FOUND", 404, "未指定有效的模型连接 ID。")
    provider_id = provider_id.strip()

    providers = cfg.get("providers") or []
    matches = [p for p in providers if isinstance(p, dict) and p.get("id") == provider_id]
    if len(matches) != 1:
        raise HostError("MODEL_OVERRIDE_NOT_FOUND", 404, f"找不到指定的模型连接：{provider_id}")

    prov = deepcopy(matches[0])
    kind = prov.get("kind")
    if kind not in (*CLI_KINDS, *HTTP_KINDS, "fake"):
        raise HostError("MODEL_OVERRIDE_UNSUPPORTED", 422, f"不支持的模型连接类型：{kind}")

    override_model = model_override.get("model")
    if override_model is not None:
        if not isinstance(override_model, str):
            raise HostError("MODEL_OVERRIDE_INVALID", 422, "model_override.model 需要字符串或 null。")
        override_model = override_model.strip() or None

    roles = cfg.get("roles") or {}
    exact_sel = None
    provider_sel = None
    for role_name in _all_role_search_order(fallback_purpose, roles):
        if role_name == "embedding" or role_name not in roles:
            continue
        cand = resolve_role(cfg, role_name)
        if cand.get("state") != "ready":
            continue
        if (cand.get("provider") or {}).get("id") != provider_id:
            continue
        if provider_sel is None:
            provider_sel = cand
        if override_model is None or cand.get("model") == override_model:
            exact_sel = cand
            break

    matched_sel = exact_sel or provider_sel
    chosen_model = override_model
    if chosen_model is None and matched_sel is not None:
        chosen_model = matched_sel.get("model")

    effective_role = (matched_sel or {}).get("effective_role") or fallback_purpose or "director"
    selection = {"provider": prov, "model": chosen_model, "max_output_tokens": None}
    if exact_sel is not None:
        selection["max_output_tokens"] = exact_sel.get("max_output_tokens")
        for key in ("thinking", "output_config", "reasoning_effort"):
            if key in exact_sel:
                selection[key] = deepcopy(exact_sel[key])
    elif provider_sel is not None and provider_sel.get("max_output_tokens") is not None:
        selection["max_output_tokens"] = provider_sel.get("max_output_tokens")

    if kind in HTTP_KINDS:
        try:
            options = connection_options(kind, prov.get("options", {}))
            base_url = connection_base(kind, prov.get("base_url"), options)
        except ValueError as exc:
            raise HostError("MODEL_OVERRIDE_INVALID", 422, str(exc) or "模型连接地址或选项无效。") from None
        if not chosen_model:
            raise HostError("MODEL_OVERRIDE_MODEL_REQUIRED", 422, f"连接 {provider_id} 需要指定模型名称。")
        if _is_anthropic_wire(kind, chosen_model) and selection.get("max_output_tokens") is None:
            selection["max_output_tokens"] = _default_anthropic_max_tokens(selection)
        adapter = make_adapter(
            kind,
            model=chosen_model,
            base_url=base_url,
            key_ref=prov.get("key_ref"),
            options=options or None,
            secrets_lookup=secrets_lookup,
            transport=transport,
        )
    elif kind == "claude_cli":
        adapter = make_adapter("claude_cli", model=chosen_model)
        selection = {"provider": prov, "model": chosen_model}
    elif kind == "codex_cli":
        adapter = make_adapter("codex_cli", model=chosen_model, purpose="director")
        selection = {"provider": prov, "model": chosen_model}
        if exact_sel is not None and "reasoning_effort" in exact_sel:
            selection["reasoning_effort"] = exact_sel["reasoning_effort"]
    elif kind == "kimi_cli":
        adapter = make_adapter("kimi_cli", model=chosen_model, purpose="director")
        selection = {"provider": prov, "model": chosen_model}
        if exact_sel is not None and "reasoning_effort" in exact_sel:
            selection["reasoning_effort"] = exact_sel["reasoning_effort"]
    else:
        adapter = make_adapter("fake", fixtures_dir=prov.get("fixtures") or None)
        if chosen_model:
            adapter.model = chosen_model

    _selected_adapter(adapter, selection)
    return adapter, {
        "provider": getattr(adapter, "provider", kind),
        "provider_id": provider_id,
        "model": chosen_model or getattr(adapter, "model", None),
        "kind": kind,
        "effective_role": effective_role,
        "overridden": True,
    }


def _needs_anthropic_max_tokens(adapter, model):
    if getattr(adapter, "kind", None) == "anthropic" or getattr(adapter, "provider", None) == "anthropic":
        return True
    if getattr(adapter, "provider", None) == "google_vertex" and vertex_claude(model):
        return True
    return False


def _is_cli_adapter(adapter):
    return getattr(adapter, "provider", None) in CLI_KINDS


def _safe_notify(callback, payload):
    if callback is not None:
        try:
            callback(payload)
        except Exception:
            pass


def _call_adapter(adapter, req, *, on_delta=None):
    accepts_delta = False
    try:
        sig = inspect.signature(adapter.call)
        params = sig.parameters
        accepts_delta = (
            "on_delta" in params
            or any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
        )
    except (TypeError, ValueError):
        accepts_delta = False
    if accepts_delta and on_delta is not None:
        return adapter.call(req, on_delta=on_delta)
    return adapter.call(req)


def _accumulate_usage(total, incoming):
    if not isinstance(incoming, dict):
        return total
    out = dict(total) if total is not None else {}
    for key, val in incoming.items():
        if isinstance(val, (int, float)) and not isinstance(val, bool):
            out[key] = out.get(key, 0) + int(val)
    return out or None


def _normalize_history(history):
    out = []
    for item in history or []:
        if not isinstance(item, dict):
            continue
        role = item.get("role")
        if role not in ("user", "assistant"):
            continue
        content = item.get("content") if "content" in item else item.get("text")
        text = content if isinstance(content, str) else ("" if content is None else str(content))
        tcs = item.get("tool_calls") if role == "assistant" and isinstance(item.get("tool_calls"), list) else None
        if not text and not tcs:
            continue
        entry = {"role": role, "content": text}
        if tcs:
            entry["tool_calls"] = deepcopy(tcs)
        out.append(entry)
    return out


def _serialize_tool_result(value):
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False)


def _execute_single_tool(tc, tool_executor, on_tool_event, tool_traces):
    tool_id = str(tc.get("id") or f"tool_{len(tool_traces) + 1}")
    name = str(tc.get("name") or "")
    arguments = tc.get("arguments") if isinstance(tc.get("arguments"), dict) else {}
    running_label = _TOOL_RUNNING_LABELS.get(name, f"正在执行 {name}…")
    _safe_notify(on_tool_event, {
        "tool_id": tool_id,
        "name": name,
        "label": running_label,
        "status": "running",
        "summary": "",
    })
    try:
        raw_out = tool_executor(name, arguments)
        if isinstance(raw_out, dict):
            result_val = raw_out.get("result") if "result" in raw_out else raw_out
            label = str(raw_out.get("label") or name)
            summary = str(raw_out.get("summary") or "")
            is_err = raw_out.get("status") == "error" or (isinstance(result_val, dict) and result_val.get("status") == "error")
            final_status = "error" if is_err else "done"
        else:
            result_val = "" if raw_out is None else str(raw_out)
            label = name
            summary = ""
            final_status = "done"
    except Exception as exc:
        result_val = {"status": "error", "error": {"kind": "tool_error", "detail": str(exc) or type(exc).__name__}}
        label = f"{name}（执行失败）"
        summary = str(exc) or type(exc).__name__
        final_status = "error"

    event_row = {
        "tool_id": tool_id,
        "name": name,
        "label": label,
        "status": final_status,
        "summary": summary,
    }
    tool_traces.append(deepcopy(event_row))
    _safe_notify(on_tool_event, deepcopy(event_row))
    return _serialize_tool_result(result_val)


def _format_tool_catalog(tools):
    lines = []
    for t in tools or []:
        if not isinstance(t, dict) or not t.get("name"):
            continue
        schema = t.get("input_schema") if isinstance(t.get("input_schema"), dict) else {}
        props = schema.get("properties") if isinstance(schema.get("properties"), dict) else {}
        req = set(schema.get("required") or [])
        args_desc = ", ".join(
            f"{k}{'*' if k in req else ''}"
            for k in props
        )
        desc = str(t.get("description") or "").strip()
        lines.append(f"- `{t['name']}({args_desc})`: {desc}")
    return "\n".join(lines)


def _parse_xml_tool_calls(text, step_idx):
    """Extract `<tool_call>...</tool_call>` blocks; returns (parsed_calls, parse_errors)."""
    raw = text or ""
    calls = []
    errors = []
    for idx, match in enumerate(_TOOL_CALL_RE.finditer(raw)):
        body = match.group(1).strip()
        fence = _CODE_FENCE_RE.match(body)
        if fence:
            body = fence.group(1).strip()
        try:
            obj = json.loads(body)
        except (TypeError, ValueError) as exc:
            errors.append(f"工具调用 JSON 解析失败：{exc}")
            continue
        if not isinstance(obj, dict) or not isinstance(obj.get("name"), str) or not obj["name"].strip():
            errors.append("工具调用缺少有效 name 字段。")
            continue
        args = obj.get("arguments")
        if args is None:
            args = {}
        elif not isinstance(args, dict):
            errors.append(f"工具 {obj['name']} 的 arguments 必须是 JSON 对象。")
            continue
        calls.append({
            "id": f"xml_call_{step_idx}_{idx}",
            "name": obj["name"].strip(),
            "arguments": args,
            "raw_arguments": body,
            "provider_meta": {},
        })
    remainder = _TOOL_CALL_RE.sub("", raw)
    if "<tool_call" in remainder.lower():
        errors.append("工具调用标签未闭合（缺少 </tool_call>），请重新输出完整闭合的 <tool_call>{...}</tool_call>，或直接输出纯文本回复。")
    elif "</tool_call" in remainder.lower():
        errors.append("检测到孤立的 </tool_call> 标签，请改用完整 <tool_call>{...}</tool_call> 或直接输出纯文本回复。")
    return calls, errors


def _format_non_native_prompt(history, user_text, tool_exchanges):
    parts = []
    if history:
        hist_lines = []
        for msg in history:
            role_label = "用户" if msg["role"] == "user" else "导演"
            hist_lines.append(f"{role_label}：{msg['content']}")
        parts.append("[近期对话]\n" + "\n\n".join(hist_lines))
    parts.append("[当前用户消息]\n" + str(user_text or "") if history or tool_exchanges else str(user_text or ""))
    if tool_exchanges:
        parts.append("[本轮已执行的工具与结果]\n" + "\n\n".join(tool_exchanges)
                     + "\n\n请基于以上工具结果继续；若信息已充分，请直接输出最终自然语言回复（不要再输出 <tool_call>）。")
    return "\n\n".join(parts)


class _SafeXmlStreamRelay:
    """Forward non-XML text deltas to `on_delta` while holding back `<tool_call>` / `</tool_call>` tags."""

    _TAG_PREFIXES = ("<tool_call", "</tool_call")

    def __init__(self, on_delta):
        self._on_delta = on_delta
        self._buf = ""
        self._emitted_idx = 0
        self._suppressed = False
        self.emitted_any = False

    def _emit(self, piece):
        if not piece:
            return
        self.emitted_any = True
        if self._on_delta is not None:
            _safe_notify(self._on_delta, piece)

    def feed(self, chunk):
        if not isinstance(chunk, str) or not chunk:
            return
        self._buf += chunk
        if self._suppressed or self._on_delta is None:
            return
        scan = self._emitted_idx
        while True:
            lt = self._buf.find("<", scan)
            if lt < 0:
                if len(self._buf) > self._emitted_idx:
                    piece = self._buf[self._emitted_idx:]
                    self._emitted_idx = len(self._buf)
                    self._emit(piece)
                return
            if lt > self._emitted_idx:
                piece = self._buf[self._emitted_idx:lt]
                self._emitted_idx = lt
                self._emit(piece)
            rest_lower = self._buf[lt:].lower()
            if any(rest_lower.startswith(p) for p in self._TAG_PREFIXES):
                self._suppressed = True
                return
            if any(p.startswith(rest_lower) for p in self._TAG_PREFIXES):
                # Could still complete into "<tool_call" or "</tool_call"; wait for more characters.
                return
            scan = lt + 1

    def flush_final(self):
        if self._suppressed or self._on_delta is None:
            return
        if self._emitted_idx < len(self._buf):
            piece = self._buf[self._emitted_idx:]
            self._emitted_idx = len(self._buf)
            self._emit(piece)


def run_director_agent(
    adapter,
    model_info,
    system_prompt,
    context_brief,
    history,
    user_text,
    tools,
    tool_executor,
    cancel_token,
    on_delta=None,
    on_tool_event=None,
    max_steps=6,
    initial_max_output_tokens=None,
):
    """Run one Director Agent user turn across native-tool or text-tool adapters."""
    token = cancel_token if cancel_token is not None else CancelToken()
    info = model_info if isinstance(model_info, dict) else {}
    provider_name = info.get("provider") or getattr(adapter, "provider", "fake")
    actual_model = info.get("model") or getattr(adapter, "model", None)
    tool_traces = []
    total_usage = None
    last_delivery = None
    steps_limit = max(1, int(max_steps or 6))

    if token.cancelled:
        return AgentRunResult(
            status="cancelled",
            reply_text="",
            model=actual_model,
            usage=None,
            error={"kind": "cancelled", "detail": "调用前已取消"},
            tool_traces=[],
            raw_text="",
            delivery=delivery_info("not_sent", "cancelled_before_send"),
        )

    base_system = str(system_prompt or "")
    brief = str(context_brief or "").strip()
    if brief:
        if base_system.strip():
            effective_system = base_system.rstrip() + "\n\n## 当前参考场况\n" + brief
            stable_len = len(base_system.rstrip()) + 2
        else:
            effective_system = brief
            stable_len = None
    else:
        effective_system = base_system
        stable_len = None

    clean_history = _normalize_history(history)
    has_tools = bool(tools)
    native_tools = bool(getattr(adapter, "supports_native_tools", False))

    if native_tools:
        cur_messages = [*clean_history, {"role": "user", "content": str(user_text or "")}]
        emitted_any_delta = False
        prefix_segments = []
        for step_idx in range(steps_limit):
            if token.cancelled:
                return AgentRunResult(
                    status="cancelled",
                    reply_text="",
                    model=actual_model,
                    usage=total_usage,
                    error={"kind": "cancelled", "detail": "已取消生成"},
                    tool_traces=deepcopy(tool_traces),
                    raw_text="",
                    delivery=last_delivery or delivery_info("not_sent", "cancelled_before_step"),
                )

            req = ModelRequest(
                provider=provider_name,
                model=actual_model,
                system=effective_system,
                user="",
                idempotency_key=f"director-agent:{id(token)}:{step_idx}",
                purpose="director",
                messages=deepcopy(cur_messages),
                tools=deepcopy(tools) if has_tools else None,
                timeout_ms=max(config.MODEL_TIMEOUT_MS, 600000),
                cancel_token=token,
                system_stable_len=stable_len,
            )
            if initial_max_output_tokens is not None and not _is_cli_adapter(adapter):
                req.max_output_tokens = initial_max_output_tokens
            prepare_request(adapter, req)
            if _needs_anthropic_max_tokens(adapter, req.model) and req.max_output_tokens is None:
                req.max_output_tokens = initial_max_output_tokens or DEFAULT_ANTHROPIC_DIRECTOR_MAX_TOKENS

            step_emitted = False

            def step_delta(chunk):
                nonlocal step_emitted, emitted_any_delta
                if not isinstance(chunk, str) or not chunk:
                    return
                if not step_emitted and emitted_any_delta:
                    _safe_notify(on_delta, "\n\n")
                step_emitted = True
                emitted_any_delta = True
                _safe_notify(on_delta, chunk)

            res = _call_adapter(adapter, req, on_delta=step_delta if on_delta is not None else None)
            total_usage = _accumulate_usage(total_usage, getattr(res, "usage", None))
            actual_model = getattr(res, "model", None) or actual_model
            last_delivery = getattr(res, "delivery", None)
            raw_text = getattr(res, "raw_text", "") or ""

            if getattr(res, "status", None) != "ok":
                return AgentRunResult(
                    status=getattr(res, "status", "failed") or "failed",
                    reply_text=raw_text,
                    model=actual_model,
                    usage=total_usage,
                    error=getattr(res, "error", None),
                    tool_traces=deepcopy(tool_traces),
                    raw_text=raw_text,
                    delivery=last_delivery,
                )

            tool_calls = list(getattr(res, "tool_calls", None) or [])
            if not tool_calls:
                if on_delta is not None and not step_emitted and raw_text:
                    step_delta(raw_text)
                final_reply = (
                    "\n\n".join([*prefix_segments, raw_text.strip()]).strip()
                    if prefix_segments
                    else raw_text
                )
                return AgentRunResult(
                    status="ok",
                    reply_text=final_reply,
                    model=actual_model,
                    usage=total_usage,
                    error=None,
                    tool_traces=deepcopy(tool_traces),
                    raw_text=raw_text,
                    delivery=last_delivery,
                )

            if raw_text.strip():
                if on_delta is not None and not step_emitted:
                    step_delta(raw_text)
                prefix_segments.append(raw_text.strip())

            cur_messages.append({
                "role": "assistant",
                "content": raw_text,
                "tool_calls": deepcopy(tool_calls),
            })
            for tc in tool_calls:
                if token.cancelled:
                    return AgentRunResult(
                        status="cancelled",
                        reply_text="",
                        model=actual_model,
                        usage=total_usage,
                        error={"kind": "cancelled", "detail": "已取消生成"},
                        tool_traces=deepcopy(tool_traces),
                        raw_text="",
                        delivery=last_delivery,
                    )
                result_content = _execute_single_tool(tc, tool_executor, on_tool_event, tool_traces)
                cur_messages.append({
                    "role": "tool",
                    "tool_call_id": str(tc.get("id") or ""),
                    "name": str(tc.get("name") or ""),
                    "content": result_content,
                })

        return AgentRunResult(
            status="failed",
            reply_text="\n\n".join(prefix_segments) if prefix_segments else "",
            model=actual_model,
            usage=total_usage,
            error={"kind": "max_steps", "detail": f"工具调用已达最大步数上限（{steps_limit} 步），尚未完成答复。"},
            tool_traces=deepcopy(tool_traces),
            raw_text="",
            delivery=last_delivery,
        )

    # Non-native tools fallback (CLI adapters, FakeAdapter, single-arg test stubs)
    if has_tools:
        non_native_system = effective_system + _NON_NATIVE_TOOL_GUIDE.format(tool_list=_format_tool_catalog(tools))
    else:
        non_native_system = effective_system

    tool_exchanges = []
    emitted_any_delta = False
    prefix_segments = []
    for step_idx in range(steps_limit):
        if token.cancelled:
            return AgentRunResult(
                status="cancelled",
                reply_text="",
                model=actual_model,
                usage=total_usage,
                error={"kind": "cancelled", "detail": "已取消生成"},
                tool_traces=deepcopy(tool_traces),
                raw_text="",
                delivery=last_delivery or delivery_info("not_sent", "cancelled_before_step"),
            )

        prompt_user = _format_non_native_prompt(clean_history, user_text, tool_exchanges)
        req = ModelRequest(
            provider=provider_name,
            model=actual_model,
            system=non_native_system,
            user=prompt_user,
            idempotency_key=f"director-agent-cli:{id(token)}:{step_idx}",
            purpose="director",
            timeout_ms=max(config.MODEL_TIMEOUT_MS, 600000),
            cancel_token=token,
            system_stable_len=stable_len,
        )
        if initial_max_output_tokens is not None and not _is_cli_adapter(adapter):
            req.max_output_tokens = initial_max_output_tokens
        prepare_request(adapter, req)
        if _needs_anthropic_max_tokens(adapter, req.model) and req.max_output_tokens is None:
            req.max_output_tokens = initial_max_output_tokens or DEFAULT_ANTHROPIC_DIRECTOR_MAX_TOKENS

        step_emitted = False

        def step_delta(chunk):
            nonlocal step_emitted, emitted_any_delta
            if not isinstance(chunk, str) or not chunk:
                return
            if not step_emitted and emitted_any_delta:
                _safe_notify(on_delta, "\n\n")
            step_emitted = True
            emitted_any_delta = True
            _safe_notify(on_delta, chunk)

        relay = _SafeXmlStreamRelay(step_delta if on_delta is not None else None)
        res = _call_adapter(adapter, req, on_delta=relay.feed if on_delta is not None else None)
        total_usage = _accumulate_usage(total_usage, getattr(res, "usage", None))
        actual_model = getattr(res, "model", None) or actual_model
        last_delivery = getattr(res, "delivery", None)
        raw_text = getattr(res, "raw_text", "") or ""

        if getattr(res, "status", None) != "ok":
            return AgentRunResult(
                status=getattr(res, "status", "failed") or "failed",
                reply_text=_strip_xml_tool_calls(raw_text),
                model=actual_model,
                usage=total_usage,
                error=getattr(res, "error", None),
                tool_traces=deepcopy(tool_traces),
                raw_text=raw_text,
                delivery=last_delivery,
            )

        lower_raw = raw_text.lower()
        has_xml_marker = "<tool_call" in lower_raw or "</tool_call" in lower_raw
        if has_tools and has_xml_marker:
            parsed_calls, parse_errors = _parse_xml_tool_calls(raw_text, step_idx)
            clean_step = _strip_xml_tool_calls(raw_text)
            if parsed_calls or parse_errors:
                if clean_step:
                    if on_delta is not None and not step_emitted:
                        step_delta(clean_step)
                    prefix_segments.append(clean_step)
                if not parsed_calls and step_idx >= steps_limit - 1:
                    return AgentRunResult(
                        status="failed",
                        reply_text="\n\n".join(prefix_segments) if prefix_segments else "",
                        model=actual_model,
                        usage=total_usage,
                        error={"kind": "invalid_tool_call", "detail": parse_errors[0]},
                        tool_traces=deepcopy(tool_traces),
                        raw_text=raw_text,
                        delivery=last_delivery,
                    )
                step_blocks = [raw_text]
                for tc in parsed_calls:
                    if token.cancelled:
                        return AgentRunResult(
                            status="cancelled",
                            reply_text="",
                            model=actual_model,
                            usage=total_usage,
                            error={"kind": "cancelled", "detail": "已取消生成"},
                            tool_traces=deepcopy(tool_traces),
                            raw_text="",
                            delivery=last_delivery,
                        )
                    result_content = _execute_single_tool(tc, tool_executor, on_tool_event, tool_traces)
                    step_blocks.append(f'<tool_result name="{tc["name"]}">{result_content}</tool_result>')
                for err_msg in parse_errors:
                    step_blocks.append(f'<tool_result name="error">{err_msg}</tool_result>')
                tool_exchanges.append("\n".join(step_blocks))
                continue

        clean_final = _strip_xml_tool_calls(raw_text) if has_xml_marker else raw_text
        if has_xml_marker and not clean_final and not prefix_segments:
            return AgentRunResult(
                status="failed",
                reply_text="",
                model=actual_model,
                usage=total_usage,
                error={"kind": "invalid_tool_call", "detail": "模型输出了未闭合或无效的 <tool_call> 标签。"},
                tool_traces=deepcopy(tool_traces),
                raw_text=raw_text,
                delivery=last_delivery,
            )

        if on_delta is not None:
            if relay._buf:
                relay.flush_final()
            elif clean_final:
                step_delta(clean_final)

        final_reply = (
            "\n\n".join([*prefix_segments, clean_final.strip()]).strip()
            if prefix_segments
            else clean_final
        )
        return AgentRunResult(
            status="ok",
            reply_text=final_reply,
            model=actual_model,
            usage=total_usage,
            error=None,
            tool_traces=deepcopy(tool_traces),
            raw_text=raw_text,
            delivery=last_delivery,
        )

    return AgentRunResult(
        status="failed",
        reply_text="\n\n".join(prefix_segments) if prefix_segments else "",
        model=actual_model,
        usage=total_usage,
        error={"kind": "max_steps", "detail": f"工具调用已达最大步数上限（{steps_limit} 步），尚未完成答复。"},
        tool_traces=deepcopy(tool_traces),
        raw_text="",
        delivery=last_delivery,
    )
