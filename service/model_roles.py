"""Pure effective role selection shared by callers and purpose diagnostics."""
from copy import deepcopy
import hashlib
import json
import re
from urllib.parse import parse_qsl, urlsplit, urlunsplit

PURPOSES = ("beat", "memory", "embedding", "reading", "speech_translation", "scene", "event_gen", "sidequest_gen",
            "director", "director_light", "director_probe")
CONFIGURATION_ONLY = frozenset(("scene", "event_gen"))
NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,95}$")
SCHEMA = "model-purpose/1"
KIMI_PURPOSES = ('beat', 'memory', 'director', 'director_light', 'reading', 'director_probe', 'speech_translation', 'combat_arbiter', 'sidequest_gen')
CODEX_PURPOSES = ('beat', 'memory', 'director', 'director_light', 'reading', 'director_probe', 'speech_translation', 'combat_arbiter', 'sidequest_gen')
CLI_KINDS = ("claude_cli", "codex_cli", "kimi_cli")
HTTP_KINDS = ("anthropic", "openai-compatible", "google_vertex", "google_gemini", "openai_responses", "azure_openai")
EMBEDDING_KINDS = ("openai-compatible", "azure_openai", "google_gemini", "google_vertex", "fake")
HTTP_REASONING_KINDS = frozenset(HTTP_KINDS) - {"anthropic"}
QUERY_KINDS = ("openai-compatible", "openai_responses", "azure_openai")
HTTP_EFFORTS = ("none", "minimal", "low", "medium", "high", "xhigh", "max")
AUTH_MODES = {
    "google_vertex": ("api_key", "sa_json", "adc"), "google_gemini": ("api_key",),
    "azure_openai": ("azure_api_key", "bearer"),
    "anthropic": ("api_key",), "openai-compatible": ("bearer", "api_key"),
    "openai_responses": ("bearer", "api_key"),
}
COMPAT_OPTIONS = {
    "max_tokens_field": ("max_tokens", "max_completion_tokens"),
    "thinking_format": ("openai", "deepseek", "openrouter", "qwen", "zai"),
}
SECRET_QUERY_KEYS = {"key", "apikey", "token", "accesstoken", "refreshtoken", "authorization", "password", "signature", "sig"}


def connection_options(kind, value):
    if not isinstance(value, dict) or set(value) - {"preset", "auth_mode", "project_id", "location", "api_version", "compat"}:
        raise ValueError("连接选项需要检查。")
    if value and kind not in HTTP_KINDS:
        raise ValueError("CLI 连接无需 HTTP 选项。")
    for key, limit in (("preset", 96), ("project_id", 256), ("location", 128), ("api_version", 64)):
        if key in value and (not isinstance(value[key], str) or not value[key] or len(value[key]) > limit
                             or re.search(r"[\s\x00-\x1f\x7f]", value[key])):
            raise ValueError(f"请检查连接的 {key}。")
    if "auth_mode" in value and value["auth_mode"] not in AUTH_MODES.get(kind, ()):
        raise ValueError("请选择当前接口支持的认证方式。")
    if "location" in value and not re.fullmatch(r"[a-z0-9][a-z0-9-]*", value["location"]):
        raise ValueError("Location 请输入 Google Cloud 的区域 ID。")
    if "project_id" in value and not re.fullmatch(r"[A-Za-z0-9._:-]+", value["project_id"]):
        raise ValueError("Project ID 格式需要检查。")
    if "api_version" in value and not re.fullmatch(r"[A-Za-z0-9._-]+", value["api_version"]):
        raise ValueError("API 版本格式需要检查。")
    if kind == "google_vertex" and value.get("auth_mode") == "adc" and not value.get("project_id"):
        raise ValueError("使用 gcloud ADC 需要填写 Project ID。")
    out = deepcopy(value)
    if "compat" in value:
        compat = value["compat"]
        if (not isinstance(compat, dict) or set(compat) - (COMPAT_OPTIONS.keys() | {"developer_role"})
                or ("developer_role" in compat and type(compat["developer_role"]) is not bool)
                or any(key in compat and compat[key] not in allowed for key, allowed in COMPAT_OPTIONS.items())):
            raise ValueError("Chat Completions 兼容选项需要检查。")
        if not compat:
            del out["compat"]
    return out


def connection_base(kind, base, options):
    if base is not None and not isinstance(base, str):
        raise ValueError()
    base = (base or "").strip()
    if not base:
        if kind == "google_vertex":
            return None
        if kind == "anthropic":
            return "https://api.anthropic.com"
        if kind == "google_gemini":
            return "https://generativelanguage.googleapis.com/" + options.get("api_version", "v1beta")
        raise ValueError()
    parts = urlsplit(base)
    if (len(base) > 2048 or parts.scheme not in (("https",) if kind == "google_vertex" else ("http", "https"))
            or not parts.hostname or re.search(r"\s", parts.hostname) or re.search(r"[\x00-\x1f\x7f]", base)
            or parts.username is not None or parts.password is not None or "#" in base
            or ("?" in base and kind not in QUERY_KINDS)
            or any(re.sub(r"[-_]", "", key.lower()) in SECRET_QUERY_KEYS for key, _ in parse_qsl(parts.query, keep_blank_values=True))):
        raise ValueError()
    _ = parts.port
    # Preserve the legacy serialized base (including host case) in existing hashes.
    return urlunsplit(parts._replace(path=parts.path.rstrip("/"))) if parts.query else base.rstrip("/")


def vertex_claude(model):
    model = model or ""
    return model.startswith(("claude-", "publishers/anthropic/")) or "/publishers/anthropic/" in model


def provider_capabilities(kind):
    if kind != 'kimi_cli':
        return None
    return {'model_discovery': True, 'output_token_limit': False, 'thinking_object': False,
            'output_config': False, 'reasoning_effort': {'source': 'session_config', 'dynamic': True},
            'supported_purposes': list(KIMI_PURPOSES)}


def message_options(role, kind):
    """Validate the saved thinking object and effort; adapters map them to the wire."""
    result = {}
    if not any(key in role for key in ('thinking', 'output_config')):
        return result
    if kind not in (*HTTP_KINDS, 'fake'):
        raise ValueError('此接口不支持 thinking 或 output_config。')
    maximum = role.get('max_output_tokens')
    if maximum is not None and (type(maximum) is not int or not 0 < maximum <= 9007199254740991):
        raise ValueError('输出token数需为明确正整数；未设置请移除字段。')
    if 'thinking' in role:
        value = role['thinking']
        if not isinstance(value, dict) or value.get('type') not in ('adaptive', 'enabled', 'disabled'):
            raise ValueError('thinking需要明确的adaptive、enabled或disabled对象；留空移除字段。')
        allowed = {'type'} | ({'budget_tokens', 'display'} if value['type'] == 'enabled' else
                              {'display'} if value['type'] == 'adaptive' else set())
        if set(value) - allowed or ('display' in value and value['display'] not in ('summarized', 'omitted')):
            raise ValueError('thinking含不支持的字段或display。')
        if value['type'] == 'enabled':
            budget = value.get('budget_tokens')
            if type(budget) is not int or not 1024 <= budget <= 9007199254740991:
                raise ValueError('enabled思考预算须明确填写至少1024的整数。')
            if maximum is not None and budget >= maximum:
                raise ValueError('思考预算须小于已明确填写的输出token数。')
        result['thinking'] = deepcopy(value)
    if 'output_config' in role:
        value = role['output_config']
        efforts = HTTP_EFFORTS if kind != 'anthropic' else HTTP_EFFORTS[2:]
        if (not isinstance(value, dict) or set(value) != {'effort'}
                or value['effort'] not in efforts):
            raise ValueError('output_config只收明确的effort档位；留空移除字段。')
        result['output_config'] = deepcopy(value)
    return result


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
        separators=(",", ":"), allow_nan=False).encode("utf-8")).hexdigest()


def resolve_role(config, purpose):
    cfg = config if isinstance(config, dict) else {}
    out = {"purpose": purpose, "effective_role": purpose, "mode": "explicit", "state": "ready",
        "provider": None, "model": None, "dimensions": None, "max_output_tokens": None, "configuration_sha": None,
        "issues": [], "runtime_consumer": "configuration_only" if purpose in CONFIGURATION_ONLY else "active",
        "recommendation": None}
    if purpose == "director_probe":
        from . import config as service_config
        out["recommendation"] = {"model": service_config.DIRECTOR_PROBE_RECOMMENDED_MODEL,
                                 "thinking": service_config.DIRECTOR_PROBE_THINKING,
                                 "reasoning_effort": service_config.DIRECTOR_PROBE_REASONING_EFFORT,
                                 "max_output_tokens": None,
                                 "timeout_ms": service_config.DIRECTOR_PROBE_TIMEOUT_MS,
                                 "note": "探针默认关闭；开启后推荐 DeepSeek Flash 显式 Max。必须显式保存 director_probe 用途，不借用叙述或导演连接。"}
    def issue(code, field, detail):
        out.update(state="invalid", mode="invalid")
        out["issues"].append({"code": code, "field": field, "detail": detail})
        return out
    if purpose != "combat_arbiter" and purpose not in PURPOSES:
        return issue("PURPOSE_UNKNOWN", "purpose", "请选择已支持的模型用途。")
    roles = cfg.get("roles", {})
    if not isinstance(roles, dict):
        return issue("ROLES_INVALID", "roles", "模型用途配置需要检查。")
    effective = purpose
    if purpose == "combat_arbiter" and "combat_arbiter" not in roles:
        if "beat" in roles:
            out.update(effective_role="beat", mode="inherited")
        effective = "beat"
    if purpose == "memory" and "memory" not in roles:
        out.update(effective_role="beat", mode="inherited")
        effective = "beat"
        if effective not in roles:
            out.update(state="not_configured")
            out["issues"] = [{"code": "NOT_CONFIGURED", "field": "roles.beat", "detail": "记忆整理沿用叙述，请先保存叙述连接。"}]
            return out
    if purpose == "director_light" and "director_light" not in roles:
        out.update(effective_role="director", mode="inherited")
        effective = "director"
        if effective not in roles:
            out.update(state="not_configured")
            out["issues"] = [{"code": "NOT_CONFIGURED", "field": "roles.director",
                              "detail": "轻指导沿用导演，请先保存导演连接；不会借用叙述连接。"}]
            return out
    if purpose == "sidequest_gen" and "sidequest_gen" not in roles:
        out.update(effective_role="director", mode="inherited")
        effective = "director"
        if effective not in roles:
            out.update(state="not_configured")
            out["issues"] = [{"code": "NOT_CONFIGURED", "field": "roles.director",
                              "detail": "支线生成沿用主导演，请先保存导演连接；不会借用叙述连接。"}]
            return out
    if effective not in roles:
        if purpose in ("beat", "reading", "combat_arbiter"):
            out.update(mode="default", provider={"id": "implicit-cli", "kind": "claude_cli", "base_url": None, "key_ref": None})
        else:
            out.update(mode="unconfigured", state="not_configured")
            out["issues"] = [{"code": "NOT_CONFIGURED", "field": "roles." + purpose, "detail": "这个用途尚未选择连接。"}]
            return out
    else:
        role = roles[effective]
        allowed = ({"provider", "model", "dimensions"} if purpose == "embedding" else
                   {"provider", "model", "max_output_tokens", "thinking", "output_config", "reasoning_effort"})
        if not isinstance(role, dict) or set(role) - allowed or not isinstance(role.get("provider"), str) or not NAME.fullmatch(role["provider"]):
            return issue("ROLE_INVALID", "roles." + effective, "这个用途的供应商与模型配置不完整。")
        providers = cfg.get("providers", [])
        if not isinstance(providers, list):
            return issue("PROVIDERS_INVALID", "providers", "连接列表需要检查。")
        matches = [p for p in providers if isinstance(p, dict) and p.get("id") == role["provider"]]
        if len(matches) != 1:
            return issue("PROVIDER_UNKNOWN", "roles." + effective, "这个用途的连接不存在或名称重复。")
        prov = deepcopy(matches[0])
        kind = prov.get("kind")
        allowed_provider = {"id", "kind", "base_url", "key_ref", "options"} | ({"fixtures"} if kind == "fake" else set())
        if set(prov) - allowed_provider:
            return issue("PROVIDER_FIELDS_INVALID", "providers." + role["provider"], "这个连接含有尚未支持的字段，请只保留配置与密钥引用。")
        if kind not in (*CLI_KINDS, *HTTP_KINDS, "fake"):
            return issue("PROVIDER_UNSUPPORTED", "providers." + role["provider"], "这个连接类型尚未支持。")
        try:
            options = connection_options(kind, prov.pop("options", {}))
        except ValueError as exc:
            return issue("PROVIDER_OPTIONS_INVALID", "providers." + prov["id"] + ".options", str(exc))
        if options:
            prov["options"] = options
        if kind == 'codex_cli' and (purpose not in CODEX_PURPOSES
                or prov.get('base_url') is not None or prov.get('key_ref') is not None):
            return issue('CODEX_CLI_PURPOSE_UNSUPPORTED', 'roles.' + effective,
                         'Codex CLI支持演员、记忆整理、主导演、轻指导、独立解读、正文探针与旁白翻译，使用CLI登录且不接受地址或API Key；其他用途请独立配置。')
        if kind == 'kimi_cli' and (purpose not in KIMI_PURPOSES
                or prov.get('base_url') is not None or prov.get('key_ref') is not None):
            return issue('KIMI_CLI_PURPOSE_UNSUPPORTED', 'roles.' + effective,
                         'Kimi Code CLI支持演员、记忆整理、主导演、轻指导、独立解读、正文探针与旁白翻译，使用本机登录且不接受地址或API Key；其他用途请独立配置。')
        if purpose == "embedding" and kind not in EMBEDDING_KINDS:
            return issue("EMBEDDING_UNSUPPORTED", "roles.embedding", "语义检索需要支持向量的兼容接口。")
        model = role.get("model")
        if kind == "fake" and (model is None or isinstance(model, str) and not model.strip()):
            model = "fake-embed" if purpose == "embedding" else "fake"
        elif kind in ("claude_cli", "codex_cli", "kimi_cli") and (model is None or isinstance(model, str) and not model.strip()):
            model = None
        elif not isinstance(model, str) or not model.strip() or len(model) > (256 if kind == 'kimi_cli' else 200) or re.search(r"[\x00-\x1f]", model):
            return issue("MODEL_REQUIRED", "roles." + effective + ".model", "请为这个用途填写模型名称。")
        else:
            model = model if kind == 'kimi_cli' else model.strip()
        base = prov.get("base_url")
        if purpose == "embedding" and kind == "google_vertex" and vertex_claude(model):
            return issue("EMBEDDING_UNSUPPORTED", "roles.embedding.model", "请选择 Vertex 的向量模型。")
        if kind in (*CLI_KINDS, "fake"):
            base, prov["key_ref"] = None, None
        else:
            try:
                base = connection_base(kind, base, options)
            except ValueError:
                return issue("BASE_URL_INVALID", "providers." + prov["id"] + ".base_url", "请填写这个连接的有效HTTP地址。")
            ref = prov.get("key_ref")
            if kind == "google_vertex" and options.get("auth_mode") == "adc":
                ref = prov["key_ref"] = None
            if ref is not None and (not isinstance(ref, dict) or set(ref) != {"store", "name"} or ref.get("store") not in ("env", "os_keychain") or not isinstance(ref.get("name"), str) or not NAME.fullmatch(ref["name"])):
                return issue("KEY_REFERENCE_INVALID", "providers." + prov["id"] + ".key_ref", "这个连接的密钥引用需要检查。")
            if ref is not None and ref.get("store") == "env":
                return issue("SOFTWARE_KEY_REQUIRED", "providers." + prov["id"] + ".key_ref", "旧连接的API key尚未存入软件；请在设置里重新填写并保存，不会读取系统变量。")
        prov["base_url"] = base
        out.update(provider=prov, model=model)
        if kind == 'kimi_cli':
            out['capabilities'] = provider_capabilities(kind)
        if 'reasoning_effort' in role:
            value = role['reasoning_effort']
            if (not isinstance(value, str) or (value not in HTTP_EFFORTS if kind in HTTP_REASONING_KINDS else
                    kind not in ('kimi_cli', 'codex_cli') or not value.strip() or len(value) > 256
                    or value != value.strip() or re.search(r'[\x00-\x1f\x7f]', value))):
                return issue('REASONING_PARAMETER_INVALID', 'roles.' + effective + '.reasoning_effort',
                             '请填写当前接口支持的明确思考档位，或留空。')
            out['reasoning_effort'] = value
        if "max_output_tokens" in role:
            value = role["max_output_tokens"]
            if kind not in (*HTTP_KINDS, "fake") or type(value) is not int or not 0 < value <= 9007199254740991:
                return issue("OUTPUT_PARAMETER_INVALID", "roles." + effective + ".max_output_tokens", "输出 token 数需为明确正整数；留空时移除此字段，不能填写0或null。")
            out["max_output_tokens"] = value
        try:
            out.update(message_options(role, kind))
        except ValueError as exc:
            return issue('MESSAGES_PARAMETER_INVALID', 'roles.' + effective, str(exc))
        if purpose == "embedding":
            dimensions = role.get("dimensions", 256)
            if dimensions is not None and (type(dimensions) is not int or not 0 <= dimensions <= 65536):
                return issue("DIMENSIONS_INVALID", "roles.embedding.dimensions", "向量维度需要正整数或自动。")
            out["dimensions"] = dimensions or None
    safe = {k: out["provider"].get(k) for k in ("id", "kind", "base_url", "key_ref")}
    if out["provider"].get("options"):
        safe["options"] = out["provider"]["options"]
    material = {"schema": SCHEMA, "purpose": purpose, "effective_role": effective,
        "mode": out["mode"], "provider": safe, "model": out["model"], "dimensions": out["dimensions"], "max_output_tokens": out["max_output_tokens"]}
    material.update({key: deepcopy(out[key]) for key in ('thinking', 'output_config', 'reasoning_effort') if key in out})
    out["configuration_sha"] = digest(material)
    return out


def as_adapter_config(selection):
    if selection.get("state") != "ready":
        raise ValueError("model role is not ready")
    provider = deepcopy(selection["provider"])
    role = {"provider": provider["id"], "model": selection["model"]}
    if selection.get("max_output_tokens") is not None:
        role["max_output_tokens"] = selection["max_output_tokens"]
    role.update({key: deepcopy(selection[key]) for key in ('thinking', 'output_config', 'reasoning_effort') if key in selection})
    return {"providers": [provider], "roles": {"beat": role}}
