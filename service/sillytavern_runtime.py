"""Native plain-text acting and an explicitly requested, isolated director.

This service owns no DND session and installs no tools on the DND director.
Queries/imports/adoption never call a model. Only send/discuss launch a worker,
after freezing the exact input and assembly in the theater's durable record.
"""
from __future__ import annotations

from copy import copy, deepcopy
import hashlib
import inspect
import json
import os
from pathlib import Path
import random
import re
import sqlite3
import threading
import time

import httpx

from . import config, speech
from .agent_materials import (
    FileRoot,
    MaterialError,
    MaterialWorkspace,
    RecordMaterial,
    TaskScope,
    tool_definitions as material_tool_definitions,
)
from .agent_materials_host import discover_skills_root
from .director_agent import list_director_model_choices, resolve_director_adapter, run_director_agent
from .host import HostError
from .sillytavern_import import MAX_CHAT_MESSAGE_CHARACTERS, MAX_RECORD_CHARACTERS
from .sillytavern_memory import BranchMemory, summarise_pages
from .model_layer import (CancelToken, GeminiAdapter, ModelRequest, OpenAICompatAdapter, VertexGeminiAdapter,
                          adapter_from_config, local_http_setup_error, prepare_request)
from .sillytavern_signposts import (
    build_actor_signpost_messages,
    build_director_signpost_summary,
    consume_signposts_for_job,
    redact_trace_payload,
    restore_signposts_for_job,
)
from .sillytavern_store import (
    DEFAULT_TRANSLATION_CHAR_LIMIT,
    MAX_PARAGRAPH_CHARS,
    TRANSLATION_ENGINE,
    TRANSLATION_SAMPLE_TEXT,
    TRANSLATION_TARGETS,
    SillyTavernStore,
    author_note_metadata,
    build_glossary_regex,
    clean_glossary_entries,
    fail,
    glossary_signature,
    identity,
    memory_pages,
    merge_glossary_entries,
    new_id,
    now,
    prompt_privacy,
    safe_record,
    should_skip_paragraph,
    split_long_paragraph,
    translation_cache_key,
    unwrap_glossary_html,
    wrap_glossary_html,
    wrap_glossary_with_matches,
)


OPERATIONS = frozenset(("preview", "save", "read", "create", "open", "view", "outline", "sort_messages", "worldbook_debug", "adopt", "apply", "stop",
                        "cancel_request", "save_source_defaults",
                        "branch", "delete_branch", "preset_edit", "send", "discuss", "reroll", "retry_unsent", "accept_partial", "memory_extract", "memory_config", "memory_edit", "memory_delete", "memory_rebuild", "requests", "request", "adopt_arrangement", "archive_source", "speech_script",
                        "translation_status", "translation_glossary_save", "translation_test", "translate_paragraphs"))


def storage_failure(exc, *, stage=None, **extra):
    """Name local persistence failures without claiming that the model failed."""
    code = getattr(exc, "sqlite_errorcode", 0) or 0
    primary = code & 0xff
    stored_code = getattr(exc, "code", None)
    sqlite_name = (getattr(exc, "extra", {}) or {}).get("sqlite_code", "") or ""
    if primary in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED) or stored_code == "ST_STORAGE_BUSY":
        error_code, detail = "ST_STORAGE_BUSY", "小剧场存储正忙，这次保存尚未确认。"
    elif primary == sqlite3.SQLITE_FULL or sqlite_name.startswith("SQLITE_FULL"):
        error_code, detail = "ST_STORAGE_FULL", "存储空间不足，这次保存尚未完成。"
    else:
        error_code, detail = "ST_STORAGE_IO", "小剧场保存或原件读取暂未完成。"
    if stage == "registration":
        detail += "本次输入尚未登记，没有发送模型；请保留草稿后重试。"
    elif stage == "result":
        detail += "已收到的同一份模型结果仍保留在本次运行中；查询会重试保存，不会重调模型。请先保持程序打开。"
    else:
        detail += "请保留输入和原操作编号，查询结果后继续。"
    return HostError(error_code, 503, detail, reason=type(exc).__name__,
                     storage_stage=stage, **extra)


def _storage_error(exc):
    return isinstance(exc, (OSError, sqlite3.Error)) or (
        isinstance(exc, HostError) and exc.code.startswith("ST_STORAGE"))
def speech_script_instruction(mapping):
    """Voice-performance script prompt with the theater's real names and delivery directions."""
    names = [str((mapping or {}).get(key) or "").strip() for key in ("character_name", "user_name")]
    names = [name for name in names if name][:4]
    return (
        "【可选：语音表演稿】正文之后，另外输出一个 ```speech 代码块，内容是一个 JSON 对象："
        "{\"version\":\"speech/1\",\"segments\":[{\"speaker\":\"说话人\",\"source\":\"这一句在原正文中的原文，逐字照抄\","
        "\"text\":\"英文朗读稿，以 1 个 [delivery direction] 开头\"}]}。"
        "只收人物台词（引号里的对话），每句一条，按正文出现顺序；speaker 写这句的说话人（例如 "
        + "、".join(names or ["Leon", "Ada"]) + "）；旁白不要放进去；正文保持原样，不要在正文里重复这段 JSON。"
        "text 是直接交给 ElevenLabs 的英文。每条先用一个方括号 Delivery direction 定整体说法：里面放 2–5 个英文描述，"
        "例如 [casual, conversational, brisk natural pace, light emphasis]，或 [low, close, breathy, unhurried intimate tone]；"
        "需要时再在句中放短标签（[soft], [sighs], [laughs], [short pause]）。"
        "目标是自然说话，不是播音或宣告：短句之间用逗号、破折号或省略号连起来，语速轻快、重音少；"
        "不要把 “I refuse you. I pace you.” 这种排比一句一顿地砸，也不要把最后一句自动升成压轴金句。"
        "如果这场是明确的性爱或亲密场景：换成更低、更近、更慢、带呼吸的读法；"
        "加入必要的呼吸声和拟声词（例如 [breath hitches], [exhales], [soft moan], mm, ah），但不要发明原文没有的动作或台词。"
        "标签只指导发声，不改变原文事实；每个方括号内的描述不超过 12 个词，不要嵌套方括号。"
        "纯笑声或叹气可以只写标签（例如 \"[soft laugh]\"），不要为它编台词。"
        "没有人物台词时输出 {\"version\":\"speech/1\",\"segments\":[]}。"
    )
_SPEECH_FENCE = re.compile(r"```\s*speech\s*([\s\S]*?)```", re.IGNORECASE)
_ROLES = {0: "system", 1: "user", 2: "assistant", "0": "system", "1": "user", "2": "assistant",
          "system": "system", "user": "user", "assistant": "assistant"}
_MARKERS = ("worldInfoBefore", "worldInfoAfter", "charDescription", "charPersonality", "scenario",
            "personaDescription", "dialogueExamples", "chatHistory")
_POSITION = {0: "before", 1: "after", 2: "ANTop", 3: "ANBottom", 4: "atDepth", 5: "EMTop", 6: "EMBottom",
             "0": "before", "1": "after", "2": "ANTop", "3": "ANBottom", "4": "atDepth", "5": "EMTop", "6": "EMBottom",
             "before": "before", "after": "after", "before_char": "before", "after_char": "after",
             "ANTop": "ANTop", "ANBottom": "ANBottom", "atDepth": "atDepth", "EMTop": "EMTop", "EMBottom": "EMBottom"}
_MACRO = re.compile(r"\{\{([^{}]+)\}\}")
_DIRECTOR_AGENT_SYSTEM = """你是这个独立小剧场的场外导演兼创作搭档，只有玩家手动和你讨论时才工作。

## 对话风格与角色定位
- 像熟稔剧情、懂写作也懂配置的创作伙伴一样，用自然、真诚的中文 Markdown 直接聊天。
- **闲聊、吐槽、审美感言或单纯聊角色心情时**：顺着玩家的话题自然交流即可，绝不硬套「一、二、三、四」公文汇报体，也不要硬推销修改卡片或强行建议改配置。
- **玩家主动聊剧情走向、设定取舍、角色弧光或卡文求助时**：可先通过 `materials_discover(domain="methods")` / `materials_read` 按需翻阅 `methods` 域中的 `story-craft` 创作方法，再结合当下场面给出有依据的启发与建议。
- **需要核实旧剧情、角色卡原字段、世界书原文、触发状态或预设条目细节时**：不要凭空猜测或脑补，先调用 `materials_search` / `materials_read` / `materials_discover` / `inspect_theater_config` 取证（例如 `prose:*`、`char:*`、`wb:*`、`status:actor_worldbook`、`memory:*`、`catalog:overview`），核对原文和生效参数后再回答。
- **直接输出自然语言或 Markdown 正文**：绝不要把回复包装成 JSON 对象，也不要在回复里倾倒原始 JSON。

## 修改剧场设置的规则（仅在需要时调用工具）
- **只有当需要变更文风、预设条目、导演方向、分支硬规则、世界书挂载/知情层/深度覆盖或采用来源时**，才调用 `propose_theater_patch` 工具提交补丁候选。工具会即时校验并返回清晰 Diff 或报错，以便你当场修正并重新提交。
- 区分作者资料与人物知情（`author` / `actor` / `public`），保留玩家决定权，明确尚待确认的信息。
- 私人标记条目不能开启；保留来源原文、整包顺序与同读伙伴；只引用目录中真实存在的 ID 与版本。
- 若用户主动提到灵体、字卡、符号或资料包且灵体入口可用时，调用 `propose_spirit_management` 工具提交入口建议；只能指向现有管理入口，不能抽符号、启动解读或代写设置。
- 工具提交的候选只有用户明确点击采用后才会用于后续续写；**严禁声称已经替用户应用或已经修改设置**。"""
_DIRECTOR_SYSTEM = _DIRECTOR_AGENT_SYSTEM


def _next_is_object_key(text, index):
    while index < len(text) and text[index] in " \t\r\n":
        index += 1
    if index >= len(text) or text[index] != '"':
        return False
    index += 1
    escaped = False
    while index < len(text):
        char = text[index]
        if escaped:
            escaped = False
        elif char == "\\":
            escaped = True
        elif char == '"':
            index += 1
            while index < len(text) and text[index] in " \t\r\n":
                index += 1
            return index < len(text) and text[index] == ":"
        index += 1
    return False


def _repair_director_reply(text):
    """Escape unescaped quotes inside the top-level reply string.

    Local models sometimes put ASCII quotes around a phrase inside the reply
    without escaping them, e.g. 是"正在磨"还是"已经断了". Strict JSON rejects
    that, but the intended reply is still readable. Only the reply field is
    repaired; every other field must already be valid JSON.
    """
    match = re.search(r'"reply"\s*:\s*"', text)
    if match is None:
        return text
    start = match.end()
    index = start
    escaped = False
    while index < len(text):
        char = text[index]
        if escaped:
            escaped = False
        elif char == "\\":
            escaped = True
        elif char == '"':
            after = index + 1
            while after < len(text) and text[after] in " \t\r\n":
                after += 1
            closes = (after >= len(text) or text[after] in "}]"
                      or (text[after] == "," and _next_is_object_key(text, after + 1)))
            if closes:
                break
        index += 1
    if index >= len(text):
        return text
    body = text[start:index]
    fixed = []
    escaped = False
    for char in body:
        if escaped:
            fixed.append(char)
            escaped = False
        elif char == "\\":
            fixed.append(char)
            escaped = True
        elif char == '"':
            fixed.append('\\"')
        else:
            fixed.append(char)
    return text[:start] + "".join(fixed) + text[index:]


def _decode_director_output(raw):
    text = raw.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
        text = re.sub(r"\s*```$", "", text)
    try:
        return json.loads(text, strict=False)
    except json.JSONDecodeError as first_error:
        repaired = _repair_director_reply(text)
        if repaired == text:
            raise first_error
        try:
            return json.loads(repaired, strict=False)
        except json.JSONDecodeError:
            raise first_error


def _role(value, *, default="system"):
    if value is None:
        return default
    try:
        result = _ROLES.get(value)
    except TypeError:
        result = None
    if result is None or isinstance(value, bool):
        fail("ST_ROLE_UNSUPPORTED", "此来源包含尚未支持的消息岗位。")
    return result


def _ids(value, label):
    if not isinstance(value, list) or any(not isinstance(x, str) or not x for x in value):
        fail("ST_SELECTION_INVALID", label + "需要明确的ID列表；空列表表示没有选择。")
    if len(value) != len(set(value)):
        fail("ST_SELECTION_INVALID", label + "包含重复ID。")
    return list(value)


def _issue(code, detail, **extra):
    return {"code": code, "detail": detail, **extra}


def _unique_issues(items):
    result, seen = [], set()
    for item in items:
        key = json.dumps(item, ensure_ascii=False, sort_keys=True)
        if key not in seen:
            seen.add(key)
            result.append(item)
    return result


CHAT_MESSAGE_MAX = MAX_CHAT_MESSAGE_CHARACTERS
RECORD_MAX = MAX_RECORD_CHARACTERS


def _text(value, label, maximum=RECORD_MAX):
    if not isinstance(value, str):
        fail("ST_TEXT_INVALID", label + "不是可读取的文字。")
    if len(value) > maximum:
        fail("ST_RECORD_RANGE_REQUIRED", f"{label}超过{maximum}字，请选择较小范围或分组导出；原文未截断。")
    return value


def _params(parsed):
    """Map a small explicit OpenAI sampling surface; never import connections."""
    source = deepcopy(parsed.get("parameters", {})) if parsed else {}
    wire, mapping, unsupported = {}, [], []
    aliases = {"temperature": "temperature", "top_p": "top_p", "frequency_penalty": "frequency_penalty",
               "presence_penalty": "presence_penalty", "frequency_pen": "frequency_penalty",
               "presence_pen": "presence_penalty", "seed": "seed",
               "max_tokens": "max_tokens", "openai_max_tokens": "max_tokens"}
    # An explicit native OpenAI output limit takes precedence over aliases.
    ordered = sorted(source, key=lambda key: key == "openai_max_tokens")
    for key in ordered:
        value = source[key]
        target = aliases.get(key)
        reason = None
        if target in ("max_tokens", "seed"):
            if type(value) is not int or (target == "max_tokens" and value <= 0):
                reason = "需为明确整数；输出上限还需大于零"
        elif target:
            bounds = (0, 2) if target == "temperature" else (0, 1) if target == "top_p" else (-2, 2)
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not bounds[0] <= value <= bounds[1]:
                reason = "数值不在此兼容接口的支持范围"
        else:
            reason = "此参数尚未映射到原生兼容请求；未发送，也未用它暗截历史"
        if reason:
            code = "ST_PARAMETER_" + key.upper()
            unsupported.append(_issue(code, key + "：" + reason,
                                      severity="info" if target is None else "warning",
                                      parameter=key, source_value=value))
            mapping.append({"source": key, "value": value, "target": None, "executed": False, "detail": reason})
        else:
            wire[target] = value
            mapping.append({"source": key, "value": value, "target": target, "executed": True})
    return {"source": source, "wire": wire, "mapping": mapping}, unsupported


def _setting(raw, book, key, default=None, aliases=()):
    for parent in (raw, raw.get("extensions") or {}, book, book.get("extensions") or {}):
        if isinstance(parent, dict):
            for name in (key, *aliases):
                if name in parent and parent[name] is not None:
                    return parent[name], "source:" + name
    return default, "local_default"


def _is_record_disabled(record):
    raw = record.get("raw") if isinstance(record.get("raw"), dict) else {}
    settings = record.get("source_settings") or {}
    return (raw.get("disable") is True or raw.get("disabled") is True
            or raw.get("enabled") is False or settings.get("disable") is True
            or settings.get("enabled") is False)


def _prob_label(value):
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def _hash_fraction(seed_key):
    digest = hashlib.sha256(seed_key.encode("utf-8")).digest()
    return int.from_bytes(digest[:8], "big") / float(1 << 64)


def _book_semantics(record, book, overrides=None, book_disable_recursion=False):
    raw = record.get("raw") if isinstance(record.get("raw"), dict) else {}
    settings = record.get("source_settings") or {}
    overrides = overrides or {}
    position = overrides.get("position", settings.get("position", raw.get("position", "before")))
    try:
        position = _POSITION.get(position)
    except TypeError:
        position = None
    if "depth" in overrides and "position" not in overrides and position != "atDepth":
        position = "atDepth"
    issues = []
    if position is None:
        issues.append(_issue("ST_BOOK_POSITION_UNSUPPORTED", "所选书条目的插入位置未支持；此条未进入演员请求。",
                             record_id=record["record_id"]))
    try:
        role = _role(overrides.get("role", settings.get("role", raw.get("role"))))
    except HostError:
        role = None
        issues.append(_issue("ST_BOOK_ROLE_UNSUPPORTED", "所选书条目的消息岗位未支持；此条未进入演员请求。",
                             record_id=record["record_id"]))
    probability_raw, _ = _setting(raw, book, "probability", 100)
    probability = (float(probability_raw) if isinstance(probability_raw, (int, float))
                   and not isinstance(probability_raw, bool) else 100.0)
    use_probability, _ = _setting(raw, book, "useProbability", True, ("use_probability",))
    group_raw, _ = _setting(raw, book, "group", "")
    group = group_raw.strip() if isinstance(group_raw, str) else ""
    group_override, _ = _setting(raw, book, "groupOverride", False, ("group_override",))
    group_weight_raw, _ = _setting(raw, book, "groupWeight", 100, ("group_weight",))
    group_weight = (float(group_weight_raw) if isinstance(group_weight_raw, (int, float))
                    and not isinstance(group_weight_raw, bool) else 100.0)
    delay_recursion, _ = _setting(raw, book, "delayUntilRecursion", False, ("delay_until_recursion",))
    prevent_recursion, _ = _setting(raw, book, "preventRecursion", False, ("prevent_recursion",))
    exclude_recursion, _ = _setting(raw, book, "excludeRecursion", False, ("exclude_recursion",))
    if "prevent_recursion" in overrides:
        prevent_recursion = bool(overrides["prevent_recursion"])
    if "exclude_recursion" in overrides:
        exclude_recursion = bool(overrides["exclude_recursion"])
    if book_disable_recursion:
        prevent_recursion = True
        exclude_recursion = True
    match_persona, _ = _setting(raw, book, "matchPersonaDescription", False, ("match_persona_description",))
    match_char_desc, _ = _setting(raw, book, "matchCharacterDescription", False, ("match_character_description",))
    match_char_pers, _ = _setting(raw, book, "matchCharacterPersonality", False, ("match_character_personality",))
    match_scenario, _ = _setting(raw, book, "matchScenario", False, ("match_scenario",))
    for key in ("sticky", "cooldown", "delay", "automationId", "triggers", "outletName", "vectorized",
                "matchCharacterDepthPrompt", "matchCreatorNotes"):
        value, origin = _setting(raw, book, key)
        if value not in (None, False, 0, "", []):
            issues.append(_issue("ST_BOOK_" + key.upper(), key + "语义尚未执行；仅支持明示的基本关键词/常驻规则。",
                                 record_id=record["record_id"], source_setting=origin))
    scan, scan_origin = _setting(raw, book, "scanDepth", 8, ("scan_depth",))
    case, case_origin = _setting(raw, book, "caseSensitive", False, ("case_sensitive",))
    whole, whole_origin = _setting(raw, book, "matchWholeWords", False, ("match_whole_words",))
    if type(scan) is not int or scan < 0:
        issues.append(_issue("ST_BOOK_SCAN_DEPTH", "世界书scanDepth无效；该条不执行关键词触发。", record_id=record["record_id"]))
        scan = None
    depth, depth_origin = _setting(raw, book, "depth", 4)
    if "depth" in overrides:
        depth, depth_origin = overrides["depth"], "theater_override"
    if type(depth) is not int or depth < 0:
        issues.append(_issue("ST_BOOK_DEPTH", "世界书深度无效；该条不进入演员请求。", record_id=record["record_id"]))
        depth = None
    constant, _ = _setting(raw, book, "constant", False)
    vectorized, _ = _setting(raw, book, "vectorized", False)
    extensions = raw.get("extensions") if isinstance(raw.get("extensions"), dict) else {}
    keys = record.get("key") or []
    secondary = record.get("keysecondary") or []
    if isinstance(keys, str):
        keys = [keys]
    if isinstance(secondary, str):
        secondary = [secondary]
    selective = raw.get("selective", extensions.get("selective", bool(secondary)))
    logic = raw.get("selectiveLogic", extensions.get("selectiveLogic", 0))
    return {"position": position, "role": role, "depth": depth, "scanDepth": scan,
            "caseSensitive": bool(case), "matchWholeWords": bool(whole),
            "defaults": {"scanDepth": scan_origin, "caseSensitive": case_origin,
                         "matchWholeWords": whole_origin, "depth": depth_origin},
            "disabled": _is_record_disabled(record),
            "constant": constant is True, "vectorized": vectorized is True,
            "keys": deepcopy(keys) if isinstance(keys, list) else deepcopy(keys),
            "secondary": deepcopy(secondary) if isinstance(secondary, list) else deepcopy(secondary),
            "selective": bool(selective), "selectiveLogic": logic,
            "probability": probability, "useProbability": bool(use_probability),
            "group": group, "groupOverride": bool(group_override), "groupWeight": group_weight,
            "delayUntilRecursion": bool(delay_recursion),
            "preventRecursion": bool(prevent_recursion),
            "excludeRecursion": bool(exclude_recursion),
            "matchPersonaDescription": bool(match_persona),
            "matchCharacterDescription": bool(match_char_desc),
            "matchCharacterPersonality": bool(match_char_pers),
            "matchScenario": bool(match_scenario)}, issues


def _keyword(keyword, text, *, case_sensitive, whole_words):
    if not isinstance(keyword, str) or not keyword:
        return False, None
    # Explicit /regex/flags is a text matcher only; no scripts are evaluated.
    regex = re.fullmatch(r"/(.*)/([a-z]*)", keyword, flags=re.S)
    if regex:
        expression, flags_text = regex.groups()
        if set(flags_text) - set("gimsu"):
            return False, "正则包含未支持的标志"
        flags = (re.I if "i" in flags_text else 0) | (re.M if "m" in flags_text else 0) | (re.S if "s" in flags_text else 0)
        try:
            return bool(re.search(expression, text, flags)), None
        except re.error:
            return False, "正则形状未被此文本匹配器支持"
    if not case_sensitive:
        keyword, text = keyword.casefold(), text.casefold()
    if whole_words:
        return bool(re.search(r"(?<!\w)" + re.escape(keyword) + r"(?!\w)", text)), None
    return keyword in text, None


def _book_trigger(semantics):
    return {"constant": semantics.get("constant") is True,
            "vectorized": semantics.get("vectorized") is True,
            "keys": deepcopy(semantics.get("keys") or []),
            "secondary": deepcopy(semantics.get("secondary") or []),
            "selective": bool(semantics.get("selective")),
            "selectiveLogic": semantics.get("selectiveLogic"),
            "scanDepth": semantics.get("scanDepth"),
            "caseSensitive": semantics.get("caseSensitive"),
            "matchWholeWords": semantics.get("matchWholeWords"),
            "probability": semantics.get("probability", 100),
            "useProbability": bool(semantics.get("useProbability", True)),
            "group": semantics.get("group", ""),
            "groupOverride": bool(semantics.get("groupOverride")),
            "groupWeight": semantics.get("groupWeight", 100),
            "delayUntilRecursion": bool(semantics.get("delayUntilRecursion")),
            "preventRecursion": bool(semantics.get("preventRecursion")),
            "excludeRecursion": bool(semantics.get("excludeRecursion"))}


def _book_active(record, semantics, history, *, request_id=None, match_texts=None,
                 extra_scan_text="", recursion_round=0):
    if (semantics["disabled"] or semantics["position"] is None
            or semantics["role"] is None or semantics["depth"] is None):
        return False, "disabled_or_unsupported", []
    if recursion_round == 0 and semantics.get("delayUntilRecursion"):
        return False, "delay_until_recursion", []
    if recursion_round > 0 and semantics.get("excludeRecursion"):
        return False, "exclude_recursion", []
    errors = []
    if semantics["constant"]:
        base_reason = "constant"
    else:
        if semantics["scanDepth"] is None:
            return False, "unsupported_scan_depth", []
        keys = semantics.get("keys") or []
        secondary = semantics.get("secondary") or []
        if not isinstance(keys, list) or not isinstance(secondary, list):
            return False, "unsupported_keys", [_issue("ST_BOOK_KEY_SHAPE", "关键词需为字符串或字符串数组；此条未激活。",
                                                       record_id=record["record_id"])]
        scan = semantics["scanDepth"]
        scan_parts = []
        if scan:
            hist_text = "\n".join(x["content"] for x in history[-scan:])
            if hist_text:
                scan_parts.append(hist_text)
        if isinstance(match_texts, dict):
            for flag, key in (
                ("matchPersonaDescription", "persona"),
                ("matchCharacterDescription", "description"),
                ("matchCharacterPersonality", "personality"),
                ("matchScenario", "scenario"),
            ):
                if semantics.get(flag) and match_texts.get(key):
                    scan_parts.append(match_texts[key])
        if extra_scan_text:
            scan_parts.append(extra_scan_text)
        text = "\n".join(scan_parts)
        def matches(key):
            matched, error = _keyword(key, text, case_sensitive=semantics["caseSensitive"],
                                      whole_words=semantics["matchWholeWords"])
            if error:
                errors.append(_issue("ST_BOOK_REGEX_UNSUPPORTED", error + "；此关键词未匹配。", record_id=record["record_id"]))
            return matched
        primary = any(matches(key) for key in keys)
        if not primary:
            return False, "no_primary_match", errors
        selective = semantics.get("selective", False)
        if not selective or not secondary:
            base_reason = "recursion_match" if recursion_round > 0 else "primary_match"
        else:
            logic = semantics.get("selectiveLogic", 0)
            hits = [matches(key) for key in secondary]
            if logic == 0:
                active = any(hits)
            elif logic == 1:
                active = not all(hits)
            elif logic == 2:
                active = not any(hits)
            elif logic == 3:
                active = all(hits)
            else:
                return False, "unsupported_secondary_logic", errors + [_issue("ST_BOOK_SECONDARY_LOGIC",
                    "次关键词逻辑未支持；此条未激活。", record_id=record["record_id"])]
            if not active:
                return False, "primary_and_secondary_rule", errors
            base_reason = "primary_and_secondary_rule"
    if semantics.get("useProbability", True):
        prob = semantics.get("probability", 100)
        if prob <= 0:
            return False, f"probability_missed({_prob_label(prob)}%)", errors
        if prob < 100:
            label = _prob_label(prob)
            if isinstance(request_id, str) and request_id:
                roll = _hash_fraction(f"{request_id}:{record['record_id']}") * 100.0
                if roll < prob:
                    return True, f"probability_hit({label}%)", errors
                return False, f"probability_missed({label}%)", errors
            return (prob >= 50), f"probability_ready({label}%)", errors
    return True, base_reason, errors


def _resolve_group_winner(group_name, contenders, *, request_id=None):
    """Choose 1 winner among matched entries sharing a non-empty inclusion group."""
    overriders = [item for item in contenders if item["semantics"].get("groupOverride")]
    if overriders:
        return max(overriders, key=lambda item: (item["order"], -item["book_index"], -item["source_index"]))
    weights = [max(0.0, float(item["semantics"].get("groupWeight", 100))) for item in contenders]
    total = sum(weights)
    if total <= 0:
        return contenders[0]
    if isinstance(request_id, str) and request_id:
        pick = _hash_fraction(f"{request_id}:group:{group_name}") * total
        upto = 0.0
        for item, weight in zip(contenders, weights):
            upto += weight
            if pick < upto:
                return item
        return contenders[-1]
    return max(contenders, key=lambda item: (
        max(0.0, float(item["semantics"].get("groupWeight", 100))),
        -item["order"], -item["book_index"], -item["source_index"],
    ))


def _normalize_gemini_openai_messages(messages):
    """Normalize multi-system SillyTavern prompts for Gemini OpenAI-compatible endpoints.

    Google's OpenAI-compatible endpoint (and Gemini relays) only maps leading
    ``system`` messages to ``systemInstruction`` and silently drops any
    ``role: "system"`` messages appearing after the first ``user``/``assistant``
    message.  Merge leading ``system`` messages into one top ``system`` message,
    convert subsequent ``system`` messages to ``user`` (preserving relative depth
    and exact text), and merge consecutive same-role messages with ``\\n\\n``.
    """
    leading_system = []
    rest_start = 0
    for idx, item in enumerate(messages):
        if item["role"] == "system":
            text = item.get("content") or ""
            if text:
                leading_system.append(text)
            rest_start = idx + 1
        else:
            break
    normalized = []
    if leading_system:
        normalized.append({"role": "system", "content": "\n\n".join(leading_system)})
    for item in messages[rest_start:]:
        role = "user" if item["role"] == "system" else item["role"]
        content = item.get("content") if item.get("content") is not None else ""
        if normalized and normalized[-1]["role"] == role:
            prev = normalized[-1]["content"]
            if prev and content:
                normalized[-1]["content"] = prev + "\n\n" + content
            elif content:
                normalized[-1]["content"] = content
        else:
            normalized.append({"role": role, "content": content})
    return normalized


class NativeChatAdapter(OpenAICompatAdapter):
    """Retain the existing transport/auth/errors, replacing only native input."""
    def _body(self, req, model):
        body = super()._body(req, model)
        messages = getattr(req, "messages", None)
        if not isinstance(messages, list) or not messages:
            raise ValueError("native messages required")
        wire_messages = [{"role": _role(item["role"]), "content": item["content"]} for item in messages]
        allowed = {"temperature", "top_p", "frequency_penalty", "presence_penalty", "seed"}
        # Google's OpenAI-compatible endpoint rejects these two fields with
        # "Unknown name" (HTTP 400). They came from SillyTavern presets; omit
        # them for this provider instead of failing the whole request.
        is_google_openai = "generativelanguage.googleapis.com" in (self.base_url or "").lower()
        is_gemini_model = "gemini" in (model or "").lower()
        if is_google_openai:
            allowed -= {"frequency_penalty", "seed"}
        if is_google_openai or is_gemini_model:
            wire_messages = _normalize_gemini_openai_messages(wire_messages)
        body["messages"] = wire_messages
        body.update({key: deepcopy(value) for key, value in getattr(req, "native_parameters", {}).items() if key in allowed})
        return body


_GEMINI_NATIVE_SAFETY_SETTINGS = (
    {"category": "HARM_CATEGORY_HARASSMENT", "threshold": "BLOCK_NONE"},
    {"category": "HARM_CATEGORY_HATE_SPEECH", "threshold": "BLOCK_NONE"},
    {"category": "HARM_CATEGORY_SEXUALLY_EXPLICIT", "threshold": "BLOCK_NONE"},
    {"category": "HARM_CATEGORY_DANGEROUS_CONTENT", "threshold": "BLOCK_NONE"},
)


class _NativeGeminiBodyMixin:
    """Adapt native multi-turn SillyTavern messages to Google Gemini / Vertex SSE."""

    def _body(self, req, model):
        messages = getattr(req, "messages", None)
        if not isinstance(messages, list) or not messages:
            raise ValueError("native messages required")
        wire_messages = [{"role": _role(item["role"]), "content": item["content"]} for item in messages]
        normalized = _normalize_gemini_openai_messages(wire_messages)
        system_text = ""
        if normalized and normalized[0]["role"] == "system":
            system_text = normalized[0]["content"]
            turns = normalized[1:]
        else:
            turns = normalized
        # Gemini native generateContent expects `contents` to start with a `user` turn.
        if turns and turns[0]["role"] == "assistant":
            turns = [{"role": "user", "content": "[Scene Boot]"}] + turns
        elif not turns:
            turns = [{"role": "user", "content": ""}]
        cloned = copy(req)
        cloned.system = system_text
        cloned.messages = turns
        body = super()._body(cloned, model)
        generation = body.setdefault("generationConfig", {})
        native_params = getattr(req, "native_parameters", None) or {}
        if "temperature" in native_params and native_params["temperature"] is not None:
            generation["temperature"] = native_params["temperature"]
        if "top_p" in native_params and native_params["top_p"] is not None:
            generation["topP"] = native_params["top_p"]
        # Stream thought summaries over SSE so long-thinking Gemini turns stay alive
        # past upstream/proxy idle TTFB limits; GeminiAdapter._on_event filters them from prose.
        thought = req.thinking or {}
        effort = (req.reasoning_effort or (req.output_config or {}).get("effort") or "").lower()
        thinking_disabled = thought.get("type") == "disabled" or effort == "none"
        if not thinking_disabled and thought.get("display") != "omitted" and GeminiAdapter._supports_stream_thoughts(model):
            thinking_cfg = dict(generation.get("thinkingConfig") or {})
            thinking_cfg.setdefault("includeThoughts", True)
            generation["thinkingConfig"] = thinking_cfg
        body.setdefault("safetySettings", [dict(item) for item in _GEMINI_NATIVE_SAFETY_SETTINGS])
        return body


class NativeGeminiChatAdapter(_NativeGeminiBodyMixin, GeminiAdapter):
    """Native multi-turn SillyTavern adapter over Google Gemini SSE."""


class NativeVertexGeminiChatAdapter(_NativeGeminiBodyMixin, VertexGeminiAdapter):
    """Native multi-turn SillyTavern adapter over Vertex AI Gemini SSE."""


def _native_clone(adapter):
    if isinstance(adapter, VertexGeminiAdapter):
        native = NativeVertexGeminiChatAdapter(
            model=adapter.model, base_url=adapter.base_url, key_ref=adapter.key_ref,
            options=deepcopy(getattr(adapter, "options", None)),
            secrets_lookup=adapter.secrets_lookup, transport=adapter.transport, poll_s=adapter.poll_s,
        )
    elif isinstance(adapter, GeminiAdapter):
        native = NativeGeminiChatAdapter(
            model=adapter.model, base_url=adapter.base_url, key_ref=adapter.key_ref,
            options=deepcopy(getattr(adapter, "options", None)),
            secrets_lookup=adapter.secrets_lookup, transport=adapter.transport, poll_s=adapter.poll_s,
        )
    else:
        native = NativeChatAdapter(model=adapter.model, base_url=adapter.base_url, key_ref=adapter.key_ref,
                                   secrets_lookup=adapter.secrets_lookup, transport=adapter.transport,
                                   poll_s=adapter.poll_s)
    for name in ("request_max_output_tokens", "request_message_options", "request_output_binding"):
        if hasattr(adapter, name):
            setattr(native, name, deepcopy(getattr(adapter, name)))
    return native


class SillyTavernService:
    def __init__(self, host, *, actor_adapter=None, director_adapter=None, memory_adapter=None,
                 translate_transport=None, allow_env_key=True):
        self.host = host
        self.store = SillyTavernStore(host.data_dir)
        self.actor_adapter = actor_adapter
        self.director_adapter = director_adapter
        self.memory_adapter = memory_adapter
        self._translate_transport = translate_transport
        self._allow_env_key = bool(allow_env_key)
        self.instance_id = new_id("runtime-")
        self._workers = set()
        self._worker_lock = threading.Lock()
        self._active_requests = {}
        self._memory_threads = set()
        self._memory_lock = threading.Lock()
        self._pending_lock = threading.RLock()
        self._pending_results = {}
        self._pending_memory = {}
        self._live_streams = {}
        self._cancelled_requests = set()
        self._deleted_memory_branches = set()
        self._start_errors = {}
        self._closing = False
        self.store.recover_jobs()
        host.log.info("sillytavern backend=sqlite database=%s", self.store.path)
        host.sillytavern = self

    def _library(self):
        try:
            return self.host.prompt_toolbox.view({"kind": "new_game_defaults"})
        except Exception as exc:
            fail("ST_STYLE_LIBRARY_UNAVAILABLE", "文风资料库当前无法只读打开；未修改共用配置。", 409,
                 reason=type(exc).__name__)

    def _style_catalog(self, library=None):
        view = library if library is not None else self._library()
        available = set(view["saved_config"]["available_packages"])
        return [{"id": item["package_id"], "name": item.get("name", item["package_id"]),
                 "version": item["revision"], "source_ids": deepcopy(item["source_ids"])}
                for item in view["packages"] if item["package_id"] in available]

    def _host_config_copy(self):
        host_lock = getattr(self.host, "lock", None)
        if host_lock is not None:
            with host_lock:
                return deepcopy(getattr(self.host, "host_config", None) or {})
        return deepcopy(getattr(self.host, "host_config", None) or {})

    def catalog(self):
        result = self.store.catalog()
        style_error = None
        try:
            styles = self._style_catalog()
        except HostError as exc:
            styles, style_error = [], {"code": exc.code, "detail": exc.detail}
        director_models = list_director_model_choices(self._host_config_copy())
        result.update(ok=True, style_packages=styles, director_models=director_models, capabilities={
            "native_actor_providers": ["openai-compatible", "google_gemini", "google_vertex"], "test_adapter_injection": True,
            "actor_output": "plain_text", "manual_director_only": True,
            "automatic_director": False, "max_source_bytes": 32 * 1024 * 1024,
            "supported_kinds": ["chat", "worldbook", "character", "preset"],
            "memory": "selected_memoryManager_v4_pages_only", "style_library_read_only": True,
            "style_library_error": style_error, "operations": sorted(OPERATIONS)})
        return result

    @staticmethod
    def _job_options(request_id, *, detail=True):
        return {"job_ids": (request_id,), "job_details": detail, "jobs": "none",
                "messages": False, "memory": False, "director": False,
                "materials": False, "sources": False}

    def _job_dto(self, job):
        dto = self.store.job_dto(job)
        for key in ("candidate_diff", "applied_at", "applied_revision", "persisted_defaults",
                    "partial", "has_partial", "partial_char_count", "partial_accepted",
                    "tool_traces", "model"):
            if key in job and key not in dto:
                dto[key] = deepcopy(job[key])
        return dto

    def _decorate_view(self, value):
        if not isinstance(value, dict) or not value.get("scope"):
            return value
        active = value.get("active_job")
        if isinstance(active, dict) and active.get("request_id"):
            req_id = active["request_id"]
            with self._pending_lock:
                pending = self._pending_results.get(req_id)
                live_stream = deepcopy(self._live_streams.get(req_id)) if active.get("status") == "running" else None
            if pending:
                value["active_job"] = {**active, "status": "save_pending", "error": deepcopy(pending.get("error"))}
            elif active.get("status") == "running":
                stream_info = live_stream or {
                    "preview_text": "", "char_count": 0, "chunks": 0,
                    "active_tool": None, "tool_traces": [], "updated_at": None,
                }
                value["active_job"] = {**active, "live_stream": stream_info}
                value["live_stream"] = deepcopy(stream_info)
        with self._pending_lock:
            memory_pending = self._pending_memory.get(self._memory_key(value["scope"]))
            if memory_pending and "memory" in value:
                value["memory"] = {**value["memory"], "status": "save_pending",
                                   "error": (memory_pending.get("error") or {}).get("detail"),
                                   "result_received": True, "result_saved": False}
        return value

    def operate(self, payload):
        if isinstance(payload, dict) and payload.get("operation") in ("view", "memory_extract", "memory_rebuild"):
            self._retry_pending(payload.get("scope"))
        return self._decorate_view(self._operate(payload))

    def _operate(self, payload):
        if not isinstance(payload, dict) or payload.get("operation") not in OPERATIONS:
            fail("ST_OPERATION_UNSUPPORTED", "请选择小剧场提供的明确操作。")
        operation = payload["operation"]
        if operation == "preview":
            return self.store.preview(payload)
        if operation == "save":
            return self.store.save_preview(payload)
        if operation == "read":
            return self.store.read_source(payload)
        if operation == "create":
            return self.store.create(payload)
        if operation == "open":
            return self.store.open(payload)
        if operation == "view":
            return self.store.get_view(payload)
        if operation == "outline":
            return self.store.get_outline(payload)
        if operation == "requests":
            return self.store.list_requests(payload)
        if operation == "sort_messages":
            return self.store.sort_messages(payload)
        if operation == "worldbook_debug":
            return self.worldbook_debug(payload)
        if operation == "branch":
            return self.store.fork(payload)
        if operation == "delete_branch":
            result = self.store.delete_branch(payload)
            if result.get("deleted_branch_id"):
                key = ((payload.get("scope") or {}).get("theater_id"), result["deleted_branch_id"])
                with self._pending_lock:
                    self._deleted_memory_branches.add(key)
                    self._pending_memory.pop(key, None)
            return result
        if operation == "preset_edit":
            return self.store.preset_edit(payload)
        if operation == "archive_source":
            return self.store.archive(payload)
        if operation == "save_source_defaults":
            return self.save_source_defaults(payload)
        if operation == "adopt":
            return self.adopt(payload)
        if operation in ("apply", "adopt_arrangement"):
            return self.apply(payload)
        if operation == "stop":
            return self.stop(payload)
        if operation == "cancel_request":
            return self.cancel_request(payload)
        if operation == "speech_script":
            return self.set_speech_script(payload)
        if operation == "reroll":
            return self.reroll(payload)
        if operation == "retry_unsent":
            return self.retry_unsent(payload)
        if operation == "accept_partial":
            return self.accept_partial(payload)
        if operation == "memory_extract":
            return self.extract_memory(payload)
        if operation == "memory_config":
            return self.set_memory_config(payload)
        if operation == "memory_edit":
            return self.edit_memory_page(payload)
        if operation == "memory_delete":
            return self.delete_memory_page(payload)
        if operation == "memory_rebuild":
            return self.rebuild_memory(payload)
        if operation == "translation_status":
            return self.translation_status(payload)
        if operation == "translation_glossary_save":
            return self.translation_glossary_save(payload)
        if operation == "translation_test":
            return self.translation_test(payload)
        if operation == "translate_paragraphs":
            return self.translate_paragraphs(payload)
        if operation in ("send", "discuss"):
            return self.submit(payload)
        return self.request(payload)

    def _secret_value(self, name):
        if not isinstance(name, str) or not name.strip():
            return None
        key_name = name.strip()
        host_lock = getattr(self.host, "lock", None)

        def _lookup():
            fn = getattr(self.host, "secret_lookup", None)
            if callable(fn):
                val = fn(key_name)
                if val is not None:
                    return val
            secrets_map = getattr(self.host, "secrets", None)
            if isinstance(secrets_map, dict):
                return secrets_map.get(key_name)
            return None

        raw = None
        if host_lock is not None:
            with host_lock:
                raw = _lookup()
        else:
            raw = _lookup()
        if isinstance(raw, str) and raw.strip():
            return raw.strip()
        return None

    def _resolve_translation_settings(self):
        cfg = self._host_config_copy()
        trans_cfg = cfg.get("translation") if isinstance(cfg.get("translation"), dict) else {}
        raw_limit = trans_cfg.get("monthly_char_limit")
        if type(raw_limit) is int and 0 <= raw_limit <= 50_000_000:
            limit = raw_limit
        else:
            limit = DEFAULT_TRANSLATION_CHAR_LIMIT
        key_ref = trans_cfg.get("key_ref")
        if (isinstance(key_ref, dict)
                and key_ref.get("store") == "os_keychain"
                and isinstance(key_ref.get("name"), str)
                and key_ref["name"].strip()):
            secret_val = self._secret_value(key_ref["name"])
            if secret_val:
                return secret_val, "keychain", limit, True
            return None, None, limit, True
        if self._allow_env_key:
            env_val = os.environ.get("GOOGLE_TRANSLATE_API_KEY", "").strip()
            if env_val:
                return env_val, "env", limit, False
        return None, None, limit, False

    @staticmethod
    def _validate_target_lang(raw_target):
        if raw_target is None or raw_target == "":
            return "zh-CN"
        if not isinstance(raw_target, str) or raw_target not in TRANSLATION_TARGETS:
            fail("ST_TRANSLATION_TARGET_INVALID", "翻译目标语言仅支持 zh-CN 或 zh-TW。", 422)
        return raw_target

    @staticmethod
    def _optional_theater_id(raw_tid):
        if raw_tid is None or raw_tid == "":
            return None
        return identity(raw_tid, "小剧场")

    def _google_translate_client(self):
        trust_env = bool(config.HTTP_TRUST_ENV_PROXY) and self._translate_transport is None
        return httpx.Client(
            timeout=20.0,
            follow_redirects=False,
            trust_env=trust_env,
            transport=self._translate_transport,
        )

    def _google_translate_chunk(self, client, api_key, chunk_wrapped_list, target_lang):
        if any(ch in api_key for ch in ("\r", "\n", "\x00")):
            fail("ST_TRANSLATION_AUTH_FAILED", "Google Cloud Translation API 密钥格式无效。", 502)
        body_bytes = json.dumps(
            {"q": chunk_wrapped_list, "target": target_lang, "format": "html"},
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode("utf-8")
        try:
            response = client.post(
                "https://translation.googleapis.com/language/translate/v2",
                headers={
                    "X-goog-api-key": api_key,
                    "Content-Type": "application/json; charset=utf-8",
                },
                content=body_bytes,
            )
        except Exception as exc:
            local_err = local_http_setup_error(exc)
            if local_err:
                fail(local_err["code"], local_err["detail"], 503)
            fail("ST_TRANSLATION_NETWORK_ERROR", "连接 Google Cloud Translation 服务失败，请检查本机网络或代理设置。", 503)
        status = response.status_code
        if status in (400, 401, 403):
            fail("ST_TRANSLATION_AUTH_FAILED", "Google Cloud Translation API 密钥无效、未开启 Cloud Translation API 或无访问权限。", 502)
        if status == 429:
            fail("ST_TRANSLATION_RATE_LIMITED", "Google Cloud Translation 请求触发限流，请稍后再试。", 429)
        if status != 200:
            fail("ST_TRANSLATION_UPSTREAM_ERROR", f"Google Cloud Translation 服务返回异常状态（HTTP {status}）。", 502)
        try:
            data = response.json()
        except Exception:
            fail("ST_TRANSLATION_UPSTREAM_ERROR", "Google Cloud Translation 返回内容不是有效 JSON。", 502)
        rows = ((data.get("data") or {}) if isinstance(data, dict) else {}).get("translations")
        if not isinstance(rows, list) or len(rows) != len(chunk_wrapped_list):
            fail("ST_TRANSLATION_UPSTREAM_ERROR", "Google Cloud Translation 返回段落数量与请求不一致。", 502)
        results = []
        for item in rows:
            if not isinstance(item, dict) or not isinstance(item.get("translatedText"), str):
                fail("ST_TRANSLATION_UPSTREAM_ERROR", "Google Cloud Translation 返回缺少 translatedText 字段。", 502)
            results.append(item["translatedText"])
        return results

    def translation_status(self, payload):
        theater_id = self._optional_theater_id(payload.get("theater_id"))
        api_key, key_source, limit, _has_ref = self._resolve_translation_settings()
        ym = time.strftime("%Y-%m")
        used = self.store.get_translation_usage(ym)
        global_rows, theater_rows = self.store.get_translation_glossary(theater_id)
        return {
            "ok": True,
            "configured": bool(api_key),
            "key_source": key_source,
            "year_month": ym,
            "used_chars": used,
            "monthly_char_limit": limit,
            "global_glossary": global_rows,
            "theater_glossary": theater_rows,
        }

    def translation_glossary_save(self, payload):
        glossary_scope = payload.get("glossary_scope")
        if glossary_scope not in ("global", "theater"):
            fail("ST_GLOSSARY_SCOPE_INVALID", "词表保存范围请选择 global 或 theater。", 422)
        if glossary_scope == "theater":
            theater_id = identity(payload.get("theater_id"), "小剧场")
            if not self.store.theater_exists(theater_id):
                fail("ST_THEATER_NOT_FOUND", "找不到这个小剧场。", 404)
            scope_key = "theater:" + theater_id
        else:
            theater_id = self._optional_theater_id(payload.get("theater_id"))
            scope_key = "global"
        cleaned = clean_glossary_entries(payload.get("entries"))
        self.store.save_translation_glossary(scope_key, cleaned, now())
        status_dto = self.translation_status({"theater_id": theater_id})
        status_dto["saved"] = True
        return status_dto

    def translation_test(self, payload):
        target_lang = self._validate_target_lang(payload.get("target_lang"))
        api_key, _key_source, limit, has_ref = self._resolve_translation_settings()
        if not api_key:
            detail = (
                "所选翻译密钥在系统钥匙串中不存在，请在「设置 → 翻译与对照」重新粘贴保存。"
                if has_ref
                else "尚未配置 Google Cloud Translation API Key；请先在「设置 → 翻译与对照」中保存密钥。"
            )
            fail("ST_TRANSLATION_KEY_MISSING", detail, 409)
        ym = time.strftime("%Y-%m")
        wrapped_sample, sample_matches = wrap_glossary_with_matches(TRANSLATION_SAMPLE_TEXT, ())
        sample_chars = len(wrapped_sample)
        self.store.reserve_translation_chars(ym, sample_chars, limit, now())
        try:
            with self._google_translate_client() as client:
                raw_list = self._google_translate_chunk(
                    client, api_key, [wrapped_sample], target_lang
                )
            sample_translation = unwrap_glossary_html(raw_list[0], (), sample_matches)
        except BaseException:
            self.store.refund_translation_chars(ym, sample_chars, now())
            raise
        used = self.store.get_translation_usage(ym)
        return {
            "ok": True,
            "sample_source": TRANSLATION_SAMPLE_TEXT,
            "sample_translation": sample_translation,
            "year_month": ym,
            "used_chars": used,
            "monthly_char_limit": limit,
        }

    def translate_paragraphs(self, payload):
        target_lang = self._validate_target_lang(payload.get("target_lang"))
        theater_id = self._optional_theater_id(payload.get("theater_id"))
        items = payload.get("items")
        if not isinstance(items, list) or len(items) > 80:
            fail("ST_TRANSLATION_ITEMS_INVALID", "单次翻译请求需提供不超过 80 段的段落列表。", 422)
        for item in items:
            if (not isinstance(item, dict)
                    or not isinstance(item.get("id"), str)
                    or not item["id"].strip()
                    or len(item["id"]) > 256
                    or not isinstance(item.get("text"), str)
                    or len(item["text"]) > MAX_PARAGRAPH_CHARS):
                fail("ST_TRANSLATION_ITEMS_INVALID", f"每个翻译项须包含非空字符串 id 与不超过 {MAX_PARAGRAPH_CHARS} 字符的 text。", 422)
        global_rows, theater_rows = self.store.get_translation_glossary(theater_id)
        merged_entries = merge_glossary_entries(global_rows, theater_rows)
        sig = glossary_signature(merged_entries)

        skipped_ids = []
        active_items = []
        unique_paragraphs = {}
        for item in items:
            item_id = item["id"]
            raw_text = item["text"]
            if should_skip_paragraph(raw_text):
                skipped_ids.append(item_id)
                continue
            norm = raw_text.strip()
            ck = translation_cache_key(target_lang, sig, norm)
            active_items.append({"id": item_id, "cache_key": ck})
            if ck not in unique_paragraphs:
                unique_paragraphs[ck] = {"cache_key": ck, "norm": norm}

        cached_map = self.store.get_cached_translations(list(unique_paragraphs.keys()))
        uncached_paragraphs = [p for ck, p in unique_paragraphs.items() if ck not in cached_map]
        ym = time.strftime("%Y-%m")
        api_key, _key_source, limit, has_ref = self._resolve_translation_settings()

        if not uncached_paragraphs:
            used = self.store.get_translation_usage(ym)
            return {
                "ok": True,
                "translations": {it["id"]: cached_map[it["cache_key"]] for it in active_items},
                "skipped_ids": skipped_ids,
                "cached_count": len(active_items),
                "translated_count": 0,
                "year_month": ym,
                "used_chars": used,
                "monthly_char_limit": limit,
            }

        wrap_regex = build_glossary_regex(merged_entries)
        paragraph_plans = []
        subpiece_by_key = {}
        for para in uncached_paragraphs:
            raw_pieces = split_long_paragraph(para["norm"])
            plan_steps = []
            for piece_text, sep_after in raw_pieces:
                if should_skip_paragraph(piece_text):
                    plan_steps.append({"literal": piece_text, "sep": sep_after})
                    continue
                wrapped, matches = wrap_glossary_with_matches(piece_text, merged_entries, wrap_regex)
                if len(wrapped) > 12000 and len(piece_text) > 1:
                    sub_splits = split_long_paragraph(piece_text, threshold=0, max_piece=1200)
                    for idx_sub, (sub_txt, sub_sep) in enumerate(sub_splits):
                        eff_sep = sep_after if idx_sub == len(sub_splits) - 1 else sub_sep
                        if should_skip_paragraph(sub_txt):
                            plan_steps.append({"literal": sub_txt, "sep": eff_sep})
                            continue
                        sub_ck = translation_cache_key(target_lang, sig, sub_txt)
                        sub_wrapped, sub_matches = wrap_glossary_with_matches(sub_txt, merged_entries, wrap_regex)
                        if sub_ck not in subpiece_by_key:
                            subpiece_by_key[sub_ck] = {
                                "cache_key": sub_ck,
                                "norm": sub_txt,
                                "wrapped": sub_wrapped,
                                "matched_originals": sub_matches,
                                "char_count": len(sub_wrapped),
                            }
                        plan_steps.append({"cache_key": sub_ck, "sep": eff_sep})
                else:
                    piece_ck = translation_cache_key(target_lang, sig, piece_text)
                    if piece_ck not in subpiece_by_key:
                        subpiece_by_key[piece_ck] = {
                            "cache_key": piece_ck,
                            "norm": piece_text,
                            "wrapped": wrapped,
                            "matched_originals": matches,
                            "char_count": len(wrapped),
                        }
                    plan_steps.append({"cache_key": piece_ck, "sep": sep_after})
            paragraph_plans.append({
                "whole_ck": para["cache_key"],
                "whole_norm": para["norm"],
                "steps": plan_steps,
                "is_multi": len(plan_steps) > 1 or any("literal" in s for s in plan_steps),
            })

        extra_keys = [ck for ck in subpiece_by_key if ck not in cached_map]
        if extra_keys:
            cached_map.update(self.store.get_cached_translations(extra_keys))
        uncached_entries = [entry for ck, entry in subpiece_by_key.items() if ck not in cached_map]

        if uncached_entries:
            if not api_key:
                detail = (
                    "所选翻译密钥在系统钥匙串中不存在，请在「设置 → 翻译与对照」重新粘贴保存。"
                    if has_ref
                    else "尚未配置 Google Cloud Translation API Key；请先在「设置 → 翻译与对照」中保存密钥。"
                )
                fail("ST_TRANSLATION_KEY_MISSING", detail, 409)

            chunks = []
            cur_chunk = []
            cur_chars = 0
            for entry in uncached_entries:
                w_len = entry["char_count"]
                if cur_chunk and (len(cur_chunk) >= 50 or cur_chars + w_len > 12000):
                    chunks.append(cur_chunk)
                    cur_chunk = [entry]
                    cur_chars = w_len
                else:
                    cur_chunk.append(entry)
                    cur_chars += w_len
            if cur_chunk:
                chunks.append(cur_chunk)

            reserved_chars = sum(entry["char_count"] for entry in uncached_entries)
            self.store.reserve_translation_chars(ym, reserved_chars, limit, now())

            newly_translated_pieces = {}
            cache_rows_to_save = []
            consumed_chars = 0
            caught_error = None
            stamp = now()
            try:
                with self._google_translate_client() as client:
                    for chunk in chunks:
                        chunk_chars = sum(entry["char_count"] for entry in chunk)
                        raw_outputs = self._google_translate_chunk(
                            client, api_key, [entry["wrapped"] for entry in chunk], target_lang
                        )
                        for entry, raw_html in zip(chunk, raw_outputs):
                            zh_text = unwrap_glossary_html(
                                raw_html, merged_entries, entry.get("matched_originals")
                            )
                            newly_translated_pieces[entry["cache_key"]] = zh_text
                            cache_rows_to_save.append({
                                "cache_key": entry["cache_key"],
                                "engine": TRANSLATION_ENGINE,
                                "target_lang": target_lang,
                                "source_text": entry["norm"],
                                "translated_text": zh_text,
                                "char_count": entry["char_count"],
                                "created_at": stamp,
                            })
                        consumed_chars += chunk_chars
            except BaseException as exc:
                caught_error = exc
            finally:
                try:
                    if cache_rows_to_save:
                        self.store.save_cached_translations(cache_rows_to_save)
                finally:
                    refund_chars = max(0, reserved_chars - consumed_chars)
                    if refund_chars > 0:
                        self.store.refund_translation_chars(ym, refund_chars, now())

            if caught_error is not None:
                raise caught_error
        else:
            newly_translated_pieces = {}

        piece_lookup = {**cached_map, **newly_translated_pieces}
        whole_cache_rows = []
        newly_resolved_whole = {}
        stamp = now()
        for plan in paragraph_plans:
            parts = []
            total_char_cost = 0
            for step in plan["steps"]:
                if "literal" in step:
                    parts.append(step["literal"] + step["sep"])
                else:
                    zh_part = piece_lookup[step["cache_key"]]
                    parts.append(zh_part + step["sep"])
                    if step["cache_key"] in subpiece_by_key:
                        total_char_cost += subpiece_by_key[step["cache_key"]]["char_count"]
            assembled = "".join(parts).strip()
            newly_resolved_whole[plan["whole_ck"]] = assembled
            if plan["is_multi"]:
                whole_cache_rows.append({
                    "cache_key": plan["whole_ck"],
                    "engine": TRANSLATION_ENGINE,
                    "target_lang": target_lang,
                    "source_text": plan["whole_norm"],
                    "translated_text": assembled,
                    "char_count": total_char_cost,
                    "created_at": stamp,
                })
        if whole_cache_rows:
            self.store.save_cached_translations(whole_cache_rows)

        initial_whole_cached_keys = set(unique_paragraphs.keys()) - {p["cache_key"] for p in uncached_paragraphs}
        if not uncached_entries:
            initial_whole_cached_keys = set(unique_paragraphs.keys())
        resolved_map = {**cached_map, **newly_resolved_whole}
        translations = {it["id"]: resolved_map[it["cache_key"]] for it in active_items}
        cached_count = sum(1 for it in active_items if it["cache_key"] in initial_whole_cached_keys)
        translated_count = sum(1 for it in active_items if it["cache_key"] not in initial_whole_cached_keys)
        used = self.store.get_translation_usage(ym)
        return {
            "ok": True,
            "translations": translations,
            "skipped_ids": skipped_ids,
            "cached_count": cached_count,
            "translated_count": translated_count,
            "year_month": ym,
            "used_chars": used,
            "monthly_char_limit": limit,
        }

    def worldbook_debug(self, payload):
        """Read-only assembly of the current branch: which book entries would fire and why."""
        state = self.store.read_scope(payload.get("scope"), sources=False, jobs="none")
        _theater, branch = self.store.branch(state, payload.get("scope"))
        assembly = self._assemble(branch)
        return {"ok": True, "scope": deepcopy(payload["scope"]),
                "worldbook": assembly.get("worldbook", []),
                "warnings": assembly.get("unsupported", []),
                "character_count": assembly.get("character_count", 0),
                "message_count": len(assembly.get("messages", []))}

    def _selection(self, state, selection):
        if not isinstance(selection, dict):
            fail("ST_SELECTION_REQUIRED", "请明确选择小剧场要采用的来源、范围与知情层。")
        mapping = deepcopy(selection.get("mapping") or {})
        if not isinstance(mapping, dict) or any(not isinstance(mapping.get(key, ""), str)
                                                for key in ("user_name", "character_name", "persona")):
            fail("ST_MAPPING_INVALID", "姓名与persona映射需要明确的文字。")
        normalized = {"chat": None, "character": None, "books": [], "memory": None,
                      "mapping": {key: mapping.get(key, "") for key in ("user_name", "character_name", "persona")},
                      "context_messages": selection.get("context_messages", 12)}
        count = normalized["context_messages"]
        if type(count) is not int or not 0 <= count <= 2000:
            fail("ST_CONTEXT_COUNT", "请选择明确的近期消息数量（0至2000）；正文不会按字符暗截。")
        materials = {"source_refs": [], "chat_messages": [], "character_fields": {}, "books": [],
                     "memory_pages": [], "warnings": []}
        def source(ref, kinds):
            parsed, resolved = self.store.parsed(state, ref, new_adoption=True)
            if parsed["kind"] not in kinds:
                fail("ST_SOURCE_KIND_CONFLICT", "所选来源种类与用途不符。")
            if resolved not in materials["source_refs"]:
                materials["source_refs"].append(resolved)
            return parsed, resolved
        chat = selection.get("chat")
        if chat is not None:
            parsed, resolved = source(chat, ("chat",))
            records = [item for item in parsed["records"] if item.get("record_type") == "chat_message"]
            start, end = chat.get("start_line"), chat.get("end_line")
            if type(start) is not int or type(end) is not int or start < 1 or end < start:
                fail("ST_CHAT_RANGE_REQUIRED", "请明确选择聊天起止原行号。")
            include_hidden = chat.get("include_hidden", False)
            if type(include_hidden) is not bool:
                fail("ST_CHAT_HIDDEN_CONFIRMATION", "隐藏历史需要明确勾选后才供演员使用。")
            normalized["chat"] = {**resolved, "start_line": start, "end_line": end, "include_hidden": include_hidden}
            materials["author_note"] = {**author_note_metadata(parsed),
                                         "source_ref": {**resolved, "metadata_path": "chat_metadata.note_*"}}
            for record in records:
                if not start <= record["source_line"] <= end:
                    continue
                text = record.get("text")
                if not isinstance(text, str):
                    fail("ST_CHAT_RANGE_INVALID", "选定聊天范围包含非文字正文，请排除该行后再采用。")
                _text(text, "所选聊天消息", maximum=CHAT_MESSAGE_MAX)
                role = "user" if record.get("is_user") is True else "assistant" if record.get("is_user") is False else None
                if role is None:
                    materials["warnings"].append(_issue("ST_CHAT_ROLE_UNKNOWN", "某条聊天没有明确is_user；可回看，未作为模型消息。",
                                                           record_id=record["record_id"]))
                message = {"message_id": resolved["source_id"] + ":" + str(resolved["version"]) + ":" + record["record_id"],
                           "role": role, "name": record.get("name"), "text": text,
                           "hidden": record.get("is_system") is True,
                           "source_ref": {**resolved, "record_id": record["record_id"], "line": record["source_line"]},
                           "send_date": record.get("send_date"), "origin": "import"}
                materials["chat_messages"].append(message)
            if not materials["chat_messages"]:
                fail("ST_CHAT_RANGE_EMPTY", "这个原行范围没有可读聊天消息。")
            for issue in parsed.get("issues", []):
                line = issue.get("line")
                if type(line) is not int or not start <= line <= end:
                    continue
                if issue.get("code") == "record_too_long":
                    record = next((item for item in records if item.get("source_line") == line), None)
                    if record is not None and len(record.get("text") or "") <= CHAT_MESSAGE_MAX:
                        # Older snapshots were parsed with the 64 KiB cap; a message
                        # under the current chat cap no longer blocks adoption.
                        continue
                if issue.get("code") in {"invalid_chat_line", "unknown_chat_record", "unknown_chat_header", "missing_message_text",
                                          "non_string_text", "empty_message_text", "record_too_long"}:
                    fail("ST_CHAT_RANGE_UNRESOLVED", "选定范围含尚未解决的原生格式问题，请调整范围或重新导出。",
                         issues=[issue])
            header = (parsed.get("snapshot") or [{}])[0]
            if isinstance(header, dict):
                for key in ("user_name", "character_name"):
                    if not normalized["mapping"][key] and isinstance(header.get(key), str):
                        normalized["mapping"][key] = header[key]
        character = selection.get("character")
        char_parsed = char_resolved = None
        if character is not None:
            char_parsed, char_resolved = source(character, ("character",))
            unresolved = [item for item in char_parsed.get("issues", []) if item.get("code") in
                          ("png_card_copies_differ", "unknown_character_data", "unknown_character_spec")]
            if char_parsed.get("summary", {}).get("character_variant") == "unsupported_png_text":
                unresolved.extend(char_parsed.get("issues", []))
            if unresolved:
                fail("ST_CHARACTER_SELECTION_UNRESOLVED", "人物卡副本或格式仍需选择；请先导出明确的一份人物卡。", issues=unresolved)
            normalized["character"] = char_resolved
            fields = char_parsed.get("character_fields", {})
            materials["character_fields"] = {key: _text(value, "人物卡" + key) for key, value in fields.items()
                                               if isinstance(value, str)}
            materials["character_ref"] = char_resolved
            if not normalized["mapping"]["character_name"]:
                normalized["mapping"]["character_name"] = materials["character_fields"].get("name", "")
        has_explicit_books = "books" in selection
        raw_books = selection.get("books", [])
        if not isinstance(raw_books, list):
            fail("ST_SELECTION_INVALID", "世界书选择需要列表。")
        books = list(raw_books)
        if (char_resolved is not None and char_parsed is not None
                and selection.get("exclude_character_book") is not True
                and (selection.get("auto_mount_character_book") is True or not has_explicit_books)):
            char_id = char_resolved["source_id"]
            already_mounted = any(isinstance(item, dict) and item.get("source_id") == char_id for item in books)
            has_embedded = any(item.get("record_type") == "worldbook_entry" for item in char_parsed.get("records", []))
            char_defaults = (state.get("sources", {}).get(char_id, {}).get("defaults") or {})
            if not already_mounted and has_embedded and not (
                    not has_explicit_books and selection.get("auto_mount_character_book") is not True
                    and char_defaults.get("auto_character_book") is False):
                books.append({"source_id": char_id, "version": char_resolved["version"],
                              "audience": "public", "record_ids": "auto", "apply_source_defaults": True})
        for book in books:
            if not isinstance(book, dict):
                fail("ST_SELECTION_INVALID", "世界书条目需要对象。")
            parsed, resolved = source(book, ("worldbook", "character"))
            src_defaults = (state.get("sources", {}).get(resolved["source_id"], {}).get("defaults") or {})
            all_records = [item for item in parsed.get("records", []) if item.get("record_type") == "worldbook_entry"]
            by_id = {item["record_id"]: item for item in all_records}
            raw_record_ids = book.get("record_ids", [])
            auto_expand = raw_record_ids == "auto" or book.get("auto_select_enabled") is True
            if auto_expand:
                disabled_defaults = set(src_defaults.get("disabled_record_ids") or [])
                ids = [item["record_id"] for item in all_records
                       if not _is_record_disabled(item) and item["record_id"] not in disabled_defaults]
            else:
                ids = _ids(raw_record_ids, "世界书条目")
            if "audience" in book and book["audience"] is not None:
                audience = book["audience"]
            elif src_defaults.get("audience") in ("author", "actor", "public"):
                audience = src_defaults["audience"]
            else:
                audience = "public"
            if audience not in ("author", "actor", "public"):
                fail("ST_AUDIENCE_INVALID", "请选择作者、演员或公开知情层。")
            if "disable_recursion" in book and book["disable_recursion"] is not None:
                if not isinstance(book["disable_recursion"], bool):
                    fail("ST_SELECTION_INVALID", "世界书 disable_recursion 需要布尔值。")
                disable_recursion = book["disable_recursion"]
            elif book.get("apply_source_defaults") or auto_expand:
                disable_recursion = bool(src_defaults.get("disable_recursion"))
            else:
                disable_recursion = False
            if any(item not in by_id for item in ids):
                fail("ST_BOOK_RECORD_NOT_FOUND", "所选世界书条目不在该保存版本中。")
            book_raw = ((parsed.get("embedded_worldbook") or {}).get("raw") if parsed["kind"] == "character"
                        else parsed.get("snapshot")) or {}
            if not isinstance(book_raw, dict):
                fail("ST_BOOK_FORMAT_INVALID", "此书还没有可执行的原生设置。")
            default_ov = {k: deepcopy(v) for k, v in (src_defaults.get("entry_overrides") or {}).items()
                          if k in ids and isinstance(v, dict)}
            if book.get("apply_source_defaults"):
                explicit_ov = book.get("entry_overrides") or {}
                if not isinstance(explicit_ov, dict):
                    fail("ST_BOOK_OVERRIDE_SELECTION", "条目覆盖只能属于本次明确选中的世界书条目。")
                overrides = {**default_ov, **explicit_ov}
            elif "entry_overrides" not in book and auto_expand:
                overrides = default_ov
            else:
                overrides = book.get("entry_overrides", {})
            if not isinstance(overrides, dict) or any(key not in ids for key in overrides):
                fail("ST_BOOK_OVERRIDE_SELECTION", "条目覆盖只能属于本次明确选中的世界书条目。")
            normalized_overrides = {}
            for record_id, values in overrides.items():
                if not isinstance(values, dict) or set(values) - {"position", "depth", "role", "order", "prevent_recursion", "exclude_recursion"}:
                    fail("ST_BOOK_OVERRIDE_INVALID", "本剧场覆盖只接受position、depth、role、order、prevent_recursion与exclude_recursion。")
                if "position" in values and (type(values["position"]) is not int or not 0 <= values["position"] <= 6):
                    fail("ST_BOOK_OVERRIDE_INVALID", "覆盖位置需要0至6的整数。")
                if "depth" in values and (type(values["depth"]) is not int or values["depth"] < 0):
                    fail("ST_BOOK_OVERRIDE_INVALID", "覆盖深度需要非负整数。")
                if "role" in values and values["role"] not in ("system", "user", "assistant"):
                    fail("ST_BOOK_OVERRIDE_INVALID", "覆盖岗位请选择system、user或assistant。")
                if "order" in values and type(values["order"]) is not int:
                    fail("ST_BOOK_OVERRIDE_INVALID", "覆盖顺序需要整数。")
                if "prevent_recursion" in values and not isinstance(values["prevent_recursion"], bool):
                    fail("ST_BOOK_OVERRIDE_INVALID", "覆盖防递归需要布尔值。")
                if "exclude_recursion" in values and not isinstance(values["exclude_recursion"], bool):
                    fail("ST_BOOK_OVERRIDE_INVALID", "覆盖不被递归需要布尔值。")
                if values:
                    normalized_overrides[record_id] = deepcopy(values)
            selected = []
            for record_id in ids:
                record = deepcopy(by_id[record_id])
                _text(record.get("text"), "世界书条目")
                source_semantics, _source_issues = _book_semantics(record, book_raw)
                entry_override = normalized_overrides.get(record_id, {})
                semantics, issues = _book_semantics(record, book_raw, entry_override, book_disable_recursion=disable_recursion)
                source_depth, _depth_origin = _setting(record["raw"], book_raw, "depth", 4)
                source_values = {"position": (record.get("source_settings") or {}).get("position", record["raw"].get("position", "before")),
                                 "depth": source_depth,
                                 "role": (record.get("source_settings") or {}).get("role", record["raw"].get("role", "system")),
                                 "order": record["raw"].get("order", record["raw"].get("insertion_order", 100))}
                effective_values = {"position": semantics["position"], "depth": semantics["depth"], "role": semantics["role"],
                                    "order": entry_override.get("order", source_values["order"])}
                selected.append({"record": record, "semantics": semantics, "source_semantics": source_semantics,
                                 "semantics_issues": deepcopy(issues),
                                 "source_values": source_values, "effective_values": effective_values,
                                 "entry_overrides": entry_override})
                if audience in ("actor", "public"):
                    materials["warnings"].extend({**item, "source_id": resolved["source_id"]} for item in issues)
            normalized["books"].append({**resolved, "record_ids": ids, "audience": audience,
                                        "disable_recursion": disable_recursion,
                                        "entry_overrides": normalized_overrides})
            materials["books"].append({"source_ref": resolved, "audience": audience,
                                       "disable_recursion": disable_recursion, "entries": selected})
        memory = selection.get("memory")
        if memory is not None:
            parsed, resolved = source(memory, ("chat",))
            ids = _ids(memory.get("page_ids", []), "旧记忆页")
            all_pages = memory_pages(parsed)
            by_id = {item["page_id"]: item for item in all_pages}
            if len(by_id) != len(all_pages):
                fail("ST_MEMORY_PAGE_AMBIGUOUS", "旧记忆有重复页ID，请先导出明确页再采用。")
            if any(item not in by_id for item in ids):
                fail("ST_MEMORY_PAGE_NOT_FOUND", "所选页不在此memoryManager v4来源中；其它记忆格式未自动提取。")
            normalized["memory"] = {**resolved, "page_ids": ids}
            for page_id in ids:
                page = deepcopy(by_id[page_id])
                _text(page["text"], "旧记忆摘要页")
                materials["memory_pages"].append({**page, "source_ref": {**resolved, "page_id": page_id}})
            materials["warnings"].append(_issue("ST_MEMORY_SUMMARY_ONLY", "只采用明确选中的旧摘要页；embedding、recall和未选页没有读取，摘要不等于完整隐藏原文。",
                                                    severity="info"))
        materials["mapping"] = deepcopy(normalized["mapping"])
        materials["context_messages"] = count
        materials["warnings"] = _unique_issues(materials["warnings"])
        return normalized, materials

    @staticmethod
    def _acknowledge(payload, issues):
        required = {item["code"] for item in issues if item.get("severity") != "info"}
        accepted = payload.get("acknowledged_unsupported", [])
        if not isinstance(accepted, list) or any(not isinstance(x, str) for x in accepted):
            fail("ST_ACKNOWLEDGEMENT_INVALID", "未执行项目的确认需要code列表。")
        if required - set(accepted):
            fail("ST_UNSUPPORTED_ACK_REQUIRED", "请先查看这些来源语义的未执行说明，再明确确认采用。", 409,
                 unsupported=issues, required_codes=sorted(required))

    @staticmethod
    def _receipt(branch, payload, operation, **extra):
        branch["revision"] += 1
        branch["saved_at"] = now()
        receipt = {"operation": operation, "request_id": payload["request_id"],
                   "revision": branch["revision"], "created_at": now(),
                   "effective_from": "subsequent_new_requests", **deepcopy(extra)}
        branch["receipts"].append(receipt)
        return receipt

    def adopt(self, payload):
        if payload.get("preview_only") is not True:
            previous = self.store.replay("adopt", payload)
            if previous is not None:
                return previous[0]
        state = self.store.read_scope(payload.get("scope"))
        _theater, prepared_branch = self.store.writable(state, payload)
        previous_chat = deepcopy((prepared_branch.get("selection") or {}).get("chat"))
        selection, materials = self._selection(state, payload.get("selection"))
        sample = deepcopy(prepared_branch)
        sample.update(selection=selection, materials=materials)
        self._attach_chat(sample, materials, selection, previous_chat=previous_chat)
        assembly = self._assemble(sample)
        if payload.get("preview_only") is True:
            return {"ok": True, "scope": deepcopy(payload["scope"]), "revision": prepared_branch["revision"],
                    "preview": {"selection": selection, "previous_selection": deepcopy(prepared_branch.get("selection")),
                                "unsupported": assembly["unsupported"], "assembly": assembly, "status": "not_adopted"}}
        issues = assembly["unsupported"]
        self._acknowledge(payload, issues)
        def edit(state):
            _theater, branch = self.store.writable(state, payload)
            if branch.get("memory") != prepared_branch.get("memory"):
                fail("ST_MEMORY_BUSY", "记忆在预览期间发生变化，请刷新后再采用。", 409)
            live_previous_chat = deepcopy((branch.get("selection") or {}).get("chat"))
            branch["selection"], branch["materials"] = selection, materials
            self._attach_chat(branch, materials, selection, previous_chat=live_previous_chat)
            branch["warnings"] = deepcopy(issues)
            receipt = self._receipt(branch, payload, "adopt", selection=selection,
                                    source_refs=materials["source_refs"], unsupported=issues)
            result = self.store.view(state, payload["scope"])
            result["receipt"] = receipt
            return result
        return self.store.transact("adopt", payload, edit)[0]

    @staticmethod
    def _attach_chat(branch, materials, selection, *, previous_chat=None):
        chat_changed = selection.get("chat") != previous_chat
        if chat_changed or not branch["messages"]:
            existing = {item["message_id"] for item in branch["messages"]}
            for message in materials["chat_messages"]:
                if message["message_id"] not in existing:
                    branch["messages"].append(deepcopy(message))
                    existing.add(message["message_id"])
        if not branch["messages"] and materials["character_fields"].get("first_mes"):
            ref = materials["character_ref"]
            branch["messages"].append({"message_id": new_id("msg-"), "role": "assistant",
                "name": selection["mapping"]["character_name"], "text": materials["character_fields"]["first_mes"],
                "hidden": False, "origin": "greeting", "send_date": None,
                "source_ref": {**ref, "record_id": "character:first_mes"}})

    def _arrangement(self, state, value):
        if not isinstance(value, dict) or value.get("mode") not in ("preset", "literary"):
            fail("ST_ARRANGEMENT_REQUIRED", "请选择预设模式或文游文风模式。")
        mode = value["mode"]
        enabled = _ids(value.get("enabled_prompt_ids", []), "预设条目")
        private = _ids(value.get("private_prompt_ids", []), "待核私人条目")
        packages = _ids(value.get("package_ids", []), "文风整包")
        direction = value.get("direction", "")
        _text(direction, "本次编排方向")
        hard_rules = value.get("hard_rules", "")
        _text(hard_rules, "本分支硬规则")
        arrangement = {"mode": mode, "preset": None, "enabled_prompt_ids": enabled,
                       "private_prompt_ids": private, "package_ids": packages, "direction": direction,
                       "hard_rules": hard_rules}
        snapshot = {"mode": mode, "source_refs": [], "sections": [], "unsupported": [], "private_items": []}
        if mode == "preset":
            if packages:
                fail("ST_MODES_EXCLUSIVE", "预设模式不叠加文游常驻或文风整包。")
            parsed, ref = self.store.parsed(state, value.get("preset"), new_adoption=True)
            if parsed["kind"] != "preset":
                fail("ST_PRESET_REQUIRED", "预设模式需要一个已保存的完整preset。")
            unresolved_group = any(
                issue.get("code") in ("ambiguous_preset_group", "missing_preset_preview_group")
                for issue in parsed.get("issues", [])
            )
            if parsed.get("summary", {}).get("preview_group_id") is None or unresolved_group:
                fail("ST_PRESET_ORDER_UNRESOLVED", "预设没有唯一可用顺序，暂不能应用。")
            records = parsed.get("records", [])
            ids = [item.get("identifier") for item in records]
            if any(item not in ids for item in enabled + private):
                fail("ST_PROMPT_NOT_FOUND", "所选条目不在此预设的当前顺序中。")
            if any(ids.count(item) != 1 for item in enabled + private):
                fail("ST_PROMPT_AMBIGUOUS", "所选预设ID在顺序中不唯一，暂不能应用。")
            arrangement["preset"] = ref
            snapshot["source_refs"].append(ref)
            snapshot["private_items"] = [safe_record(record) for record in records if prompt_privacy(record)["private_candidate"]]
            selected = []
            for record in records:
                if record.get("identifier") not in enabled:
                    continue
                if record.get("is_divider"):
                    continue
                if record.get("raw") is None:
                    fail("ST_PROMPT_UNRESOLVED", "所选提示词引用缺失或含多个定义。")
                identifier = record.get("identifier")
                marker = bool(record.get("marker"))
                if marker and identifier in ("main", "nsfw", "jailbreak", "enhanceDefinitions"):
                    body = record.get("text")
                    if not isinstance(body, str) or not body.strip():
                        continue
                    _text(body, "预设条目")
                    _role(record.get("role"))
                    selected.append(deepcopy(record))
                else:
                    selected.append(deepcopy(record))
                    if marker and identifier not in _MARKERS:
                        empty = not (isinstance(record.get("text"), str) and record["text"].strip())
                        snapshot["unsupported"].append(_issue("ST_MARKER_UNSUPPORTED", "此marker未支持，将保留未执行记录。",
                                                                   severity="info" if empty else "warning",
                                                                   prompt_id=identifier))
                    if not marker:
                        _text(record.get("text"), "预设条目")
                        _role(record.get("role"))
                position = record.get("position")
                depth = record.get("depth")
                if position not in (None, 0, 1, "relative", "absolute"):
                    snapshot["unsupported"].append(_issue("ST_PROMPT_POSITION", "此提示词插入位置未支持；条目不会执行。",
                                                               prompt_id=record.get("identifier")))
                if position in (1, "absolute") and (type(depth) is not int or depth < 0):
                    snapshot["unsupported"].append(_issue("ST_PROMPT_DEPTH", "绝对插入需要明确非负深度；条目不会执行。",
                                                               prompt_id=record.get("identifier")))
                trigger = record.get("trigger")
                if trigger not in (None, [], ["normal"], "normal"):
                    snapshot["unsupported"].append(_issue("ST_PROMPT_TRIGGER", "扩展生成触发尚未执行；本入口只处理普通手动接戏。",
                                                               prompt_id=record.get("identifier")))
                if isinstance(record.get("text"), str):
                    supported_macros = {"char", "user", "lastusermessage", "persona", "description",
                                        "personality", "scenario", "exampledialogue", "mesexamples"}
                    for macro in _MACRO.findall(record["text"]):
                        name = macro.strip().lower()
                        if name in supported_macros or name.startswith("random::"):
                            continue
                        snapshot["unsupported"].append(_issue("ST_MACRO_UNSUPPORTED", "此宏保留原文而未求值：{{" + macro + "}}",
                                                               prompt_id=record.get("identifier")))
            snapshot["prompts"] = selected
            parameters, issues = _params(parsed)
            snapshot["parameters"] = parameters
            snapshot["unsupported"].extend(issues)
        else:
            if value.get("preset") is not None or enabled or private:
                fail("ST_MODES_EXCLUSIVE", "文游文风模式使用完整原文包，不叠加preset常驻条目。")
            library = self._library()
            config_view = library["saved_config"]
            source_by_id = {item["source_id"]: item for item in library["sources"]}
            package_by_id = {item["package_id"]: item for item in library["packages"]}
            available = set(config_view["available_packages"])
            if any(item not in available or item not in package_by_id for item in packages):
                fail("ST_STYLE_PACKAGE_NOT_FOUND", "文风整包不在当前只读目录中。")
            technical = set(config_view.get("technical_sources", []))
            def add(source_id, kind, package_id=None):
                if source_id in technical:
                    return
                item = deepcopy(source_by_id.get(source_id))
                if item is None or not isinstance(item.get("text"), str):
                    fail("ST_STYLE_SOURCE_NOT_FOUND", "完整文风包的原文来源不完整；未应用半包。")
                _text(item["text"], "文风原文")
                ref = {"source_id": source_id, "version": str(item["revision"]), "kind": "style_source",
                       "name": item.get("name", source_id), "provenance": deepcopy(item.get("provenance"))}
                snapshot["sections"].append({"source_ref": ref, "text": item["text"], "kind": kind,
                                              "package_id": package_id})
                snapshot["source_refs"].append(ref)
            for source_id in config_view["resident_sources"]:
                add(source_id, "resident")
            for package_id in packages:
                for source_id in package_by_id[package_id]["source_ids"]:
                    add(source_id, "package", package_id)
            snapshot["style_library_revision"] = library["library_revision"]
            snapshot["style_config_revision"] = config_view["revision"]
            snapshot["packages"] = [deepcopy(package_by_id[item]) for item in packages]
            snapshot["excluded_technical_sources"] = sorted(technical)
            snapshot["parameters"] = {"source": {}, "wire": {}, "mapping": []}
        snapshot["unsupported"] = _unique_issues(snapshot["unsupported"])
        return arrangement, snapshot

    @staticmethod
    def _baseline(branch):
        return {"selection": deepcopy(branch.get("selection")), "arrangement": deepcopy(branch.get("arrangement")),
                "material_refs": deepcopy((branch.get("materials") or {}).get("source_refs", [])),
                "arrangement_refs": deepcopy((branch.get("arrangement_snapshot") or {}).get("source_refs", []))}

    def _candidate_job(self, state, branch, payload):
        theater, _branch = self.store.branch(state, payload["scope"])
        request_id = identity(payload.get("director_request_id"), "导演请求")
        job = theater["jobs"].get(request_id)
        if (not job or job["operation"] != "discuss" or job["status"] != "succeeded"
                or job["scope"]["branch_id"] != branch["branch_id"]):
            fail("ST_DIRECTOR_CANDIDATE_NOT_FOUND", "这条导演候选不属于当前小剧场分支，或尚未成功保存。", 409)
        if job.get("baseline_configuration") != self._baseline(branch):
            fail("ST_DIRECTOR_BASELINE_CHANGED", "提出候选后，采用来源或编排已变化；请重新和导演讨论。", 409)
        if job.get("candidate") is None and job.get("candidate_selection") is None and not job.get("management"):
            fail("ST_DIRECTOR_NO_ARRANGEMENT", "这次是普通讨论，没有可采用的材料或编排候选。")
        return job

    def _prepared_change(self, state, branch, payload):
        sample = deepcopy(branch)
        management = []
        job = None
        if payload["operation"] == "adopt_arrangement":
            job = self._candidate_job(state, branch, payload)
            selected_value, arranged_value = job.get("candidate_selection"), job.get("candidate")
            management = deepcopy(job.get("management", []))
        else:
            selected_value, arranged_value = None, payload.get("arrangement")
        if selected_value is not None:
            previous_chat = deepcopy((branch.get("selection") or {}).get("chat"))
            selection, materials = self._selection(state, selected_value)
            sample.update(selection=selection, materials=materials)
            self._attach_chat(sample, materials, selection, previous_chat=previous_chat)
        if arranged_value is not None:
            if isinstance(arranged_value, dict) and "hard_rules" not in arranged_value:
                arranged_value = {**arranged_value,
                                  "hard_rules": (branch.get("arrangement") or {}).get("hard_rules", "")}
            arrangement, snapshot = self._arrangement(state, arranged_value)
            if job and job.get("candidate_snapshot") is not None and snapshot != job["candidate_snapshot"]:
                fail("ST_DIRECTOR_SOURCE_BASELINE_CHANGED", "导演候选引用的来源版本或文风库已变化，请重新讨论或手动编排。", 409)
            sample.update(arrangement=arrangement, arrangement_snapshot=snapshot)
        elif payload["operation"] == "apply":
            fail("ST_ARRANGEMENT_REQUIRED", "请明确选择要应用的编排。")
        snapshot = sample.get("arrangement_snapshot") or {"source_refs": [], "private_items": [],
                    "parameters": {"source": {}, "wire": {}, "mapping": []}}
        assembly = self._assemble(sample)
        preview = {"from_mode": (branch.get("arrangement") or {}).get("mode"),
                   "to_mode": (sample.get("arrangement") or {}).get("mode"),
                   "arrangement": deepcopy(sample.get("arrangement")),
                   "selection": deepcopy(sample.get("selection")),
                   "previous_selection": deepcopy(branch.get("selection")),
                   "selection_changed": selected_value is not None,
                   "source_refs": deepcopy(snapshot["source_refs"]) + deepcopy((sample.get("materials") or {}).get("source_refs", [])),
                   "unsupported": assembly["unsupported"], "private_items": snapshot["private_items"],
                   "parameters": snapshot["parameters"], "assembly": redact_trace_payload(sample, assembly),
                   "management": management, "status": "not_applied"}
        return sample, preview

    def _persist_branch_defaults(self, state, branch):
        arrangement = branch.get("arrangement") or {}
        selection = branch.get("selection") or {}
        sources = state.get("sources") or {}
        if arrangement.get("mode") == "preset" and isinstance(arrangement.get("preset"), dict):
            preset_id = arrangement["preset"].get("source_id")
            if preset_id and preset_id in sources:
                self.store.update_source_defaults(state, preset_id, {
                    "enabled_prompt_ids": list(arrangement.get("enabled_prompt_ids") or []),
                    "direction": arrangement.get("direction") or "",
                    "hard_rules": arrangement.get("hard_rules") or "",
                })
        char_ref = selection.get("character")
        char_id = char_ref.get("source_id") if isinstance(char_ref, dict) else None
        books = selection.get("books") or []
        char_book = next((b for b in books if isinstance(b, dict) and b.get("source_id") == char_id), None) if char_id else None
        if char_id and char_id in sources and sources[char_id].get("kind") == "character":
            char_patch = {
                "auto_character_book": char_book is not None,
                "default_direction": arrangement.get("direction") or "",
                "default_hard_rules": arrangement.get("hard_rules") or "",
            }
            if arrangement.get("mode") == "preset" and arrangement.get("preset"):
                char_patch["preferred_preset"] = deepcopy(arrangement["preset"])
            if char_book is not None:
                parsed, _ = self.store.parsed(state, char_book)
                all_wb = [r for r in parsed.get("records", []) if r.get("record_type") == "worldbook_entry"]
                selected_ids = set(char_book.get("record_ids") or [])
                char_patch["disable_recursion"] = bool(char_book.get("disable_recursion"))
                char_patch["disabled_record_ids"] = [
                    r["record_id"] for r in all_wb if not _is_record_disabled(r) and r["record_id"] not in selected_ids
                ]
                char_patch["entry_overrides"] = deepcopy(char_book.get("entry_overrides") or {})
            self.store.update_source_defaults(state, char_id, char_patch)
        for book in books:
            if not isinstance(book, dict):
                continue
            bid = book.get("source_id")
            if not bid or bid == char_id or bid not in sources:
                continue
            kind = sources[bid].get("kind")
            if kind not in ("worldbook", "character"):
                continue
            parsed, _ = self.store.parsed(state, book)
            all_wb = [r for r in parsed.get("records", []) if r.get("record_type") == "worldbook_entry"]
            selected_ids = set(book.get("record_ids") or [])
            disabled_ids = [
                r["record_id"] for r in all_wb if not _is_record_disabled(r) and r["record_id"] not in selected_ids
            ]
            if kind == "worldbook":
                self.store.update_source_defaults(state, bid, {
                    "audience": book.get("audience") or "public",
                    "disable_recursion": bool(book.get("disable_recursion")),
                    "disabled_record_ids": disabled_ids,
                    "entry_overrides": deepcopy(book.get("entry_overrides") or {}),
                })
            else:
                self.store.update_source_defaults(state, bid, {
                    "auto_character_book": True,
                    "disable_recursion": bool(book.get("disable_recursion")),
                    "disabled_record_ids": disabled_ids,
                    "entry_overrides": deepcopy(book.get("entry_overrides") or {}),
                })

    def save_source_defaults(self, payload):
        source_id = identity(payload.get("source_id"), "来源")
        if "defaults" in payload:
            if not isinstance(payload["defaults"], dict):
                fail("ST_SOURCE_DEFAULTS_INVALID", "来源默认配置需要对象格式。")
            patch_dict = deepcopy(payload["defaults"])
        else:
            envelope = {"operation", "scope", "request_id", "source_id", "version", "expected_revision"}
            patch_dict = {key: deepcopy(val) for key, val in payload.items() if key not in envelope}
        def edit(state):
            saved = self.store.update_source_defaults(state, source_id, patch_dict)
            return {"ok": True, "source_id": source_id, "defaults": saved}
        if payload.get("request_id") is not None:
            return self.store.transact("save_source_defaults", payload, edit,
                                       scope=None, messages=False, memory=False,
                                       director=False, materials=False, receipts=False, jobs="none")[0]
        with self.store.edit_scope(None, messages=False, memory=False, director=False,
                                   materials=False, receipts=False, jobs="none", sources=True) as state:
            return edit(state)

    def apply(self, payload):
        if payload.get("preview_only") is not True:
            previous = self.store.replay(payload["operation"], payload)
            if previous is not None:
                return previous[0]
        state = self.store.read_scope(payload.get("scope"),
                                      job_ids=(payload["director_request_id"],) if payload.get("director_request_id") else ())
        _theater, prepared_branch = self.store.writable(state, payload)
        sample, preview = self._prepared_change(state, prepared_branch, payload)
        if payload.get("preview_only") is True:
            return {"ok": True, "scope": deepcopy(payload["scope"]), "revision": prepared_branch["revision"],
                    "preview": preview}
        issues = preview["unsupported"]
        ack_payload = payload
        if payload.get("acknowledge_all") is True:
            required_codes = sorted({item["code"] for item in issues if item.get("severity") != "info"})
            ack_payload = {**payload, "acknowledged_unsupported": required_codes}
        self._acknowledge(ack_payload, issues)
        persist_defaults = payload.get("persist_defaults") is True
        def edit(state):
            _theater, branch = self.store.writable(state, payload)
            if branch.get("memory") != prepared_branch.get("memory"):
                fail("ST_MEMORY_BUSY", "记忆在预览期间发生变化，请刷新后再应用。", 409)
            cand_job = None
            if payload["operation"] == "adopt_arrangement":
                cand_job = self._candidate_job(state, branch, payload)
            previous = (branch.get("arrangement") or {}).get("mode")
            for key in ("arrangement", "arrangement_snapshot", "selection", "materials", "messages"):
                branch[key] = sample[key]
            branch["warnings"] = issues
            if persist_defaults:
                self._persist_branch_defaults(state, branch)
            receipt = self._receipt(branch, payload, payload["operation"], from_mode=previous,
                                    to_mode=preview["to_mode"], source_refs=preview["source_refs"],
                                    arrangement=branch["arrangement"], selection=branch["selection"], unsupported=issues,
                                    director_request_id=payload.get("director_request_id"),
                                    persisted_defaults=persist_defaults,
                                    management=preview["management"], management_actions_executed=False)
            if cand_job is not None:
                applied_time = receipt["created_at"]
                applied_rev = branch["revision"]
                cand_job["applied_at"] = applied_time
                cand_job["applied_revision"] = applied_rev
                cand_job["persisted_defaults"] = persist_defaults
                dir_req_id = payload.get("director_request_id")
                for msg in branch.get("director_messages") or []:
                    if msg.get("request_id") == dir_req_id and msg.get("role") == "assistant":
                        msg["applied_at"] = applied_time
                        msg["applied_revision"] = applied_rev
                        msg["persisted_defaults"] = persist_defaults
            result = self.store.view(state, payload["scope"])
            result["receipt"] = receipt
            return result
        return self.store.transact(payload["operation"], payload, edit,
                                   job_ids=(payload["director_request_id"],) if payload.get("director_request_id") else ())[0]

    def stop(self, payload):
        def edit(state):
            _theater, branch = self.store.writable(state, payload)
            prior = self._baseline(branch)
            branch.update(selection=None, arrangement=None, materials=None, arrangement_snapshot=None, warnings=[])
            receipt = self._receipt(branch, payload, "stop", previous=prior, originals_retained=True,
                                    existing_prose_retained=True)
            result = self.store.view(state, payload["scope"])
            result["receipt"] = receipt
            return result
        return self.store.transact("stop", payload, edit)[0]

    def set_speech_script(self, payload):
        def edit(state):
            _theater, branch = self.store.writable(state, payload)
            enabled = payload.get("enabled")
            if type(enabled) is not bool:
                fail("ST_SPEECH_SCRIPT", "朗读稿开关需要明确的 true 或 false。")
            branch["speech_script"] = enabled
            branch["revision"] += 1
            branch["saved_at"] = now()
            return self.store.view(state, payload["scope"])
        return self.store.transact("speech_script", payload, edit, messages=False, director=False,
                                   memory=False, materials=False, sources=False)[0]

    @staticmethod
    def _split_speech(text):
        """Pull the optional ```speech block out of a reply; never fail the send."""
        match = _SPEECH_FENCE.search(text)
        if not match:
            return text, None
        try:
            data = json.loads(match.group(1).strip())
        except ValueError:
            return text, None
        segments = data.get("segments") if isinstance(data, dict) else None
        if not isinstance(segments, list):
            return text, None
        cleaned = []
        for item in segments:
            if not isinstance(item, dict):
                continue
            source, spoken = item.get("source"), item.get("text")
            if not (isinstance(source, str) and isinstance(spoken, str) and source.strip() and spoken.strip()):
                continue
            # An untagged line is no better than translation, which now adds
            # performance directions itself; let that path handle it.
            parsed = speech.audio_text_loose(spoken)
            if not parsed or not parsed[1]:
                continue
            cleaned.append({"speaker": str(item.get("speaker") or "")[:80],
                            "source": source.strip()[:2000], "text": spoken.strip()[:4000]})
        cleaned = cleaned[:200]
        return (text[:match.start()] + text[match.end():]).strip(), (cleaned or None)

    def _assemble(self, branch, *, text=None, request_id=None):
        materials = branch.get("materials") or {}
        selected = branch.get("selection") or {}
        arrangement = branch.get("arrangement") or {}
        arranged = branch.get("arrangement_snapshot") or {}
        fields = materials.get("character_fields", {})
        mapping = materials.get("mapping", {})
        refs = deepcopy(materials.get("source_refs", [])) + deepcopy(arranged.get("source_refs", []))
        unsupported = deepcopy(materials.get("warnings", [])) + deepcopy(arranged.get("unsupported", []))
        selected_chat = {item["message_id"] for item in materials.get("chat_messages", [])}
        include_hidden = (selected.get("chat") or {}).get("include_hidden", False)
        history = []
        for message in branch["messages"]:
            if message.get("origin") == "import" and message["message_id"] not in selected_chat:
                continue
            if message.get("origin") == "greeting" and not materials:
                continue
            if message.get("hidden") and not include_hidden:
                continue
            if message.get("role") not in ("system", "user", "assistant"):
                continue
            history.append({"role": message["role"], "content": message["text"],
                            "sources": [deepcopy(message.get("source_ref") or {"message_id": message["message_id"]})],
                            "slot": "chatHistory", "message_id": message["message_id"]})
        count = selected.get("context_messages", 12)
        # The explicit count describes previous messages. The new user input
        # is always visible separately, even when zero history was selected.
        history = history[-count:] if count else []
        prior_count = len(history)
        if text is not None:
            history.append({"role": "user", "content": text,
                            "sources": [{"request_id": request_id, "kind": "current_user_input"}], "slot": "chatHistory",
                            "current_input": True})
        last_user = next((item["content"] for item in reversed(history) if item["role"] == "user"), "")
        values = {"char": mapping.get("character_name") or fields.get("name", ""),
                  "user": mapping.get("user_name", ""), "lastusermessage": last_user,
                  "persona": mapping.get("persona", ""), "description": fields.get("description", ""),
                  "personality": fields.get("personality", ""), "scenario": fields.get("scenario", ""),
                  "exampledialogue": fields.get("mes_example", ""),
                  "mesexamples": fields.get("mes_example", "")}
        replacements = []
        def expand(content, source, slot):
            _text(content, slot, maximum=CHAT_MESSAGE_MAX if slot == "chatHistory" else RECORD_MAX)
            seen = []
            def replace(match):
                raw_name = match.group(1).strip()
                name = raw_name.lower()
                if name.startswith("random::") or name == "random":
                    options = [part for part in raw_name.split("::")[1:] if part != ""]
                    if options:
                        chosen = random.choice(options)
                        seen.append({"macro": match.group(0), "resolved": True, "empty": chosen == ""})
                        return chosen
                if name in values:
                    seen.append({"macro": match.group(0), "resolved": True, "empty": values[name] == ""})
                    return values[name]
                seen.append({"macro": match.group(0), "resolved": False})
                unsupported.append(_issue("ST_MACRO_UNSUPPORTED", "宏未求值并保留原文：" + match.group(0), source=source, slot=slot))
                return match.group(0)
            after = _MACRO.sub(replace, content)
            if seen:
                replacements.append({"source": deepcopy(source), "slot": slot, "before": content, "after": after,
                                     "macros": seen})
            return after
        def fragment(content, role="system", source=None, slot="source", depth=None):
            source = source or {}
            result = {"role": role, "content": expand(content, source, slot),
                      "sources": [deepcopy(source)], "slot": slot}
            if depth is not None:
                result["depth"] = depth
            return result
        for item in history:
            item["content"] = expand(item["content"], item["sources"][0], "chatHistory")
        def _quiet_expand(raw_value):
            if not isinstance(raw_value, str) or not raw_value:
                return ""
            return _MACRO.sub(lambda m: values.get(m.group(1).strip().lower(), m.group(0)), raw_value)
        match_texts = {
            "persona": _quiet_expand(values["persona"]),
            "description": _quiet_expand(values["description"]),
            "personality": _quiet_expand(values["personality"]),
            "scenario": _quiet_expand(values["scenario"]),
        }
        note_anchor = deepcopy(materials.get("author_note") or author_note_metadata(None))
        active_books = {"before": [], "after": [], "ANTop": [], "ANBottom": [], "atDepth": [], "EMTop": [], "EMBottom": []}
        book_status = []
        entries = []
        for book_index, book in enumerate(materials.get("books", [])):
            if book["audience"] not in ("actor", "public"):
                for selected_entry in book["entries"]:
                    record = selected_entry["record"]
                    semantics = selected_entry.get("source_semantics") or selected_entry.get("semantics") or {}
                    book_status.append({"source": book["source_ref"], "record_id": record["record_id"],
                                        "name": record.get("name") or record.get("comment") or record["record_id"],
                                        "character_count": len(record.get("text") or ""),
                                        "trigger": _book_trigger(semantics),
                                        "audience": "author", "executed": False, "reason": "author_only",
                                        "issues": deepcopy(selected_entry.get("semantics_issues", [])),
                                        "source_values": deepcopy(selected_entry.get("source_values")),
                                        "effective_values": deepcopy(selected_entry.get("effective_values")),
                                        "entry_overrides": deepcopy(selected_entry.get("entry_overrides", {}))})
                continue
            for source_index, entry in enumerate(book["entries"]):
                raw_entry = entry["record"].get("raw") or {}
                raw_order = entry.get("entry_overrides", {}).get("order", raw_entry.get("order", raw_entry.get("insertion_order", 100)))
                order = raw_order if isinstance(raw_order, (int, float)) and not isinstance(raw_order, bool) else 100
                entries.append((order, book_index, source_index, book, entry))
        eval_entries = []
        for order, book_index, source_index, book, selected_entry in sorted(entries, key=lambda row: row[:3]):
            record, semantics = selected_entry["record"], deepcopy(selected_entry["semantics"])
            if book.get("disable_recursion"):
                semantics["preventRecursion"] = True
                semantics["excludeRecursion"] = True
            effective_values = deepcopy(selected_entry.get("effective_values", {}))
            overrides = selected_entry.get("entry_overrides", {})
            if semantics["position"] in ("ANTop", "ANBottom"):
                try:
                    anchor_role = _role(note_anchor["note_role"])
                except HostError:
                    anchor_role = None
                anchor_depth = note_anchor["note_depth"]
                effective_values.update(role=anchor_role, depth=anchor_depth,
                                        anchor_source=deepcopy(note_anchor.get("source_ref")),
                                        anchor_position=note_anchor["note_position"])
                if "role" in overrides and overrides["role"] != anchor_role:
                    unsupported.append(_issue("ST_BOOK_AN_ROLE_OVERRIDE_NOT_EXECUTED",
                        "ANTop/ANBottom沿所选聊天作者注释岗位，本条role覆盖未执行；需要独立岗位时请选择position4（按深度）。",
                        record_id=record["record_id"], requested=overrides["role"], effective=anchor_role))
                if "depth" in overrides and overrides["depth"] != anchor_depth:
                    unsupported.append(_issue("ST_BOOK_AN_DEPTH_OVERRIDE_NOT_EXECUTED",
                        "ANTop/ANBottom沿所选聊天作者注释深度，本条depth覆盖未执行；需要独立深度时请选择position4（按深度）。",
                        record_id=record["record_id"], requested=overrides["depth"], effective=anchor_depth))
                semantics.update(role=anchor_role, depth=anchor_depth)
                semantics["defaults"]["depth"] = "selected_chat_author_note" if note_anchor.get("source_ref") else "local_default_author_note"
            eval_entries.append({"order": order, "book_index": book_index, "source_index": source_index,
                                 "book": book, "selected_entry": selected_entry, "record": record,
                                 "semantics": semantics, "effective_values": effective_values,
                                 "overrides": overrides})
        matched_flag = [False] * len(eval_entries)
        active_flag = [False] * len(eval_entries)
        reasons = ["no_primary_match"] * len(eval_entries)
        match_reasons = ["no_primary_match"] * len(eval_entries)
        entry_issues = [[] for _ in eval_entries]
        fed_to_recursion = set()
        all_recursion_texts = []
        round_recursion_texts = []
        for round_num in range(4):
            if round_num > 0 and not round_recursion_texts:
                break
            accumulated_rec = "\n".join(all_recursion_texts)
            round_candidates = []
            for idx, item in enumerate(eval_entries):
                if matched_flag[idx]:
                    continue
                semantics = item["semantics"]
                if round_num > 0 and semantics.get("excludeRecursion"):
                    continue
                act, rsn, iss = _book_active(
                    item["record"], semantics, history,
                    request_id=request_id, match_texts=match_texts,
                    extra_scan_text=accumulated_rec, recursion_round=round_num,
                )
                entry_issues[idx] = iss
                reasons[idx] = rsn
                if act:
                    matched_flag[idx] = True
                    active_flag[idx] = True
                    match_reasons[idx] = rsn
                    round_candidates.append(idx)
            touched_groups = {
                eval_entries[idx]["semantics"]["group"]
                for idx in round_candidates if eval_entries[idx]["semantics"].get("group")
            }
            for gname in touched_groups:
                contenders = [
                    {**eval_entries[i], "idx": i}
                    for i in range(len(eval_entries))
                    if matched_flag[i] and eval_entries[i]["semantics"].get("group") == gname
                ]
                if len(contenders) <= 1:
                    continue
                winner = _resolve_group_winner(gname, contenders, request_id=request_id)
                winner_idx = winner["idx"]
                for contender in contenders:
                    i = contender["idx"]
                    if i == winner_idx:
                        active_flag[i] = True
                        reasons[i] = match_reasons[i]
                    else:
                        active_flag[i] = False
                        reasons[i] = "group_not_chosen"
            new_fed = []
            for idx, item in enumerate(eval_entries):
                if active_flag[idx] and idx not in fed_to_recursion:
                    fed_to_recursion.add(idx)
                    if not item["semantics"].get("preventRecursion"):
                        body = _quiet_expand(item["record"].get("text") or "")
                        if body:
                            new_fed.append(body)
            round_recursion_texts = new_fed
            all_recursion_texts.extend(new_fed)
        for idx, item in enumerate(eval_entries):
            book, selected_entry = item["book"], item["selected_entry"]
            record, semantics = item["record"], item["semantics"]
            effective_values, overrides = item["effective_values"], item["overrides"]
            active, reason, issues = active_flag[idx], reasons[idx], entry_issues[idx]
            unsupported.extend(issues)
            source = {**book["source_ref"], "record_id": record["record_id"], "audience": book["audience"]}
            book_status.append({"source": source, "record_id": record["record_id"],
                                "name": record.get("name") or record.get("comment") or record["record_id"],
                                "character_count": len(record.get("text") or ""),
                                "trigger": _book_trigger(semantics),
                                "audience": book["audience"],
                                "executed": active, "reason": reason,
                                "issues": deepcopy(selected_entry.get("semantics_issues", [])) + deepcopy(issues),
                                "semantics": deepcopy(semantics),
                                "source_values": deepcopy(selected_entry.get("source_values")),
                                "effective_values": effective_values,
                                "entry_overrides": deepcopy(overrides)})
            if active:
                frag = fragment(record["text"], semantics["role"], source,
                                "worldbook:" + semantics["position"], semantics["depth"])
                if semantics["position"] == "atDepth":
                    frag["order"] = item["order"]
                active_books[semantics["position"]].append(frag)
        char_ref = materials.get("character_ref", {})
        def char(field, role="system", slot=None):
            value = fields.get(field, "")
            return ([fragment(value, role, {**char_ref, "record_id": "character:" + field}, slot or field)]
                    if value else [])
        def examples(role):
            value = fields.get("mes_example", "")
            if not value:
                return []
            source = {**char_ref, "record_id": "character:mes_example"}
            expanded = expand(value, source, "dialogueExamples")
            user, character = values["user"], values["char"]
            labels = [(name, kind) for name, kind in ((user, "user"), (character, "assistant")) if name]
            if not labels:
                return [{"role": role, "content": expanded, "sources": [source], "slot": "dialogueExamples"}]
            pattern = re.compile(r"(?m)^(" + "|".join(re.escape(name) for name, _kind in labels) + r"): ?")
            matches = list(pattern.finditer(expanded))
            # A source with another format stays a verbatim example. We do not
            # guess speakers from arbitrary prose or turn tags into commands.
            prefix = expanded[:matches[0].start()] if matches else expanded
            if not matches or prefix.replace("<START>", "").strip():
                return [{"role": role, "content": expanded, "sources": [source], "slot": "dialogueExamples",
                         "example_format": "verbatim"}]
            roles = dict(labels)
            result = []
            for index, match in enumerate(matches):
                end = matches[index + 1].start() if index + 1 < len(matches) else len(expanded)
                body = expanded[match.end():end]
                body = re.sub(r"(?m)^<START>\r?\n?", "", body)
                result.append({"role": roles[match.group(1)], "content": body, "sources": [source],
                               "slot": "dialogueExamples", "example_format": "native_speaker_lines",
                               "source_span": [match.start(), end]})
            return result
        marker_values = {
            "worldInfoBefore": lambda role: deepcopy(active_books["before"]),
            "worldInfoAfter": lambda role: deepcopy(active_books["after"]),
            "charDescription": lambda role: char("description", role, "charDescription"),
            "charPersonality": lambda role: char("personality", role, "charPersonality"),
            "scenario": lambda role: char("scenario", role, "scenario"),
            "personaDescription": lambda role: [fragment(values["persona"], role, {"kind": "mapping", "field": "persona"},
                                                            "personaDescription")] if values["persona"] else [],
            "dialogueExamples": lambda role: deepcopy(active_books["EMTop"]) + examples(role) + deepcopy(active_books["EMBottom"]),
            "chatHistory": lambda role: deepcopy(history),
        }
        marker_status = [{"identifier": name, "included": False, "reason": "marker_not_enabled"} for name in _MARKERS]
        status_by_id = {item["identifier"]: item for item in marker_status}
        messages, absolute = [], []
        # These are the card's explicit original prompt fields, kept in their
        # distinct source slots. They do not borrow a DND narrator contract.
        messages.extend(char("system_prompt", "system", "character_system_prompt"))
        history_start, history_end = None, None
        def _update_marker_status(identifier_value, parts):
            if identifier_value in ("worldInfoBefore", "worldInfoAfter") and not parts and active_books["atDepth"]:
                status_by_id[identifier_value].update(
                    included=False, reason="injected_at_depth", message_count=0,
                    at_depth_count=len(active_books["atDepth"]),
                )
            else:
                status_by_id[identifier_value].update(
                    included=bool(parts),
                    reason="selected_source" if parts else "source_not_selected_or_empty",
                    message_count=len(parts),
                )
        if arrangement.get("mode") == "preset":
            for index, prompt in enumerate(arranged.get("prompts", [])):
                if prompt.get("is_divider"):
                    continue
                identifier_value = prompt.get("identifier")
                position, depth = prompt.get("position"), prompt.get("depth")
                if position not in (None, 0, 1, "relative", "absolute"):
                    continue
                if position in (1, "absolute") and (type(depth) is not int or depth < 0):
                    continue
                trigger = prompt.get("trigger")
                if trigger not in (None, [], "normal") and not (isinstance(trigger, list) and "normal" in trigger):
                    continue
                role = _role(prompt.get("role"))
                if prompt.get("marker"):
                    if identifier_value in marker_values:
                        parts = marker_values[identifier_value](role)
                        _update_marker_status(identifier_value, parts)
                    elif identifier_value in ("main", "nsfw", "jailbreak", "enhanceDefinitions"):
                        body = prompt.get("text")
                        if not isinstance(body, str) or not body.strip():
                            continue
                        source = {**(arrangement.get("preset") or {}), "record_id": prompt["record_id"],
                                  "prompt_id": identifier_value}
                        parts = [fragment(body, role, source, "preset_prompt")]
                    else:
                        continue
                else:
                    source = {**(arrangement.get("preset") or {}), "record_id": prompt["record_id"],
                              "prompt_id": identifier_value}
                    parts = [fragment(prompt["text"], role, source, "preset_prompt")]
                if position in (1, "absolute"):
                    prompt_order = prompt.get("order")
                    prompt_order = prompt_order if isinstance(prompt_order, (int, float)) and not isinstance(prompt_order, bool) else 100
                    absolute.append((depth, 100, prompt_order, index, parts))
                else:
                    if identifier_value == "chatHistory" and prompt.get("marker"):
                        history_start = len(messages)
                    messages.extend(parts)
                    if identifier_value == "chatHistory" and prompt.get("marker"):
                        history_end = len(messages)
        else:
            for section in arranged.get("sections", []):
                messages.append(fragment(section["text"], "system", section["source_ref"],
                                         "literary:" + section["kind"]))
            for identifier_value in ("worldInfoBefore", "charDescription", "charPersonality", "scenario",
                                     "personaDescription", "worldInfoAfter", "dialogueExamples"):
                parts = marker_values[identifier_value]("system")
                messages.extend(parts)
                _update_marker_status(identifier_value, parts)
            history_start = len(messages)
            messages.extend(history)
            history_end = len(messages)
            status_by_id["chatHistory"].update(included=bool(history), reason="selected_source", message_count=len(history))
        # Current input must have an actual native user message even if the
        # preset's history marker was disabled. Prior history remains omitted.
        if history_end is None:
            history_start = len(messages)
            if text is not None:
                messages.append(deepcopy(history[-1]))
            history_end = len(messages)
            status_by_id["chatHistory"]["reason"] = "history_marker_disabled_current_input_only"
        assembly_memory = self._assembly_memory_pages(branch, text)
        for page in assembly_memory:
            content = str(page.get("title") or "记忆") + "\n" + str(page.get("text") or "")
            absolute.append((0, 40, 0, len(absolute), [fragment(
                content, "system", {"kind": "branch_memory", "page_id": page.get("page_id")},
                "branch_memory", 0)]))
        for page in materials.get("memory_pages", []):
            absolute.append((0, 50, 0, len(absolute), [fragment(page["text"], "system", page["source_ref"], "selected_memory_page", 0)]))
        an_parts = deepcopy(active_books["ANTop"]) + deepcopy(active_books["ANBottom"])
        an_relative = None
        if an_parts:
            note_depth, note_position, note_interval = (note_anchor["note_depth"], note_anchor["note_position"], note_anchor["note_interval"])
            valid_note = (type(note_depth) is int and note_depth >= 0 and type(note_position) is int
                          and note_position in (-1, 0, 1, 2) and type(note_interval) is int and note_interval in (0, 1))
            try:
                note_role = _role(note_anchor["note_role"])
            except HostError:
                valid_note, note_role = False, None
            if note_anchor.get("note_prompt_present"):
                unsupported.append(_issue("ST_NOTE_PROMPT_NOT_ADOPTED", "原聊天含非空作者注释，但本批没有选择其正文；只保位置/岗位，AN条目围绕空槽插入。需要该正文时请另行明确导出/选择。",
                                          source=note_anchor.get("source_ref")))
            if any(origin == "local_default" for origin in note_anchor["origins"].values()):
                unsupported.append(_issue("ST_NOTE_ANCHOR_LOCAL_DEFAULT", "作者注释位置/岗位元数据不完整；缺项采用已列出的本地默认，原文没有暗注入。",
                                          severity="info", author_note=deepcopy(note_anchor)))
            if not valid_note:
                unsupported.append(_issue("ST_NOTE_ANCHOR_UNSUPPORTED", "作者注释锚点无效或使用了未实现的间隔；ANTop/ANBottom未执行。",
                                          author_note=deepcopy(note_anchor)))
            if not valid_note or note_position == -1 or note_interval == 0:
                for item in book_status:
                    if item.get("semantics", {}).get("position") in ("ANTop", "ANBottom"):
                        item.update(executed=False, reason="author_note_disabled_or_unsupported")
                an_parts = []
            else:
                for part in an_parts:
                    part.update(source_role=part["role"], role=note_role, author_note_anchor=deepcopy(note_anchor))
                    if note_anchor.get("source_ref"):
                        part["sources"].append(deepcopy(note_anchor["source_ref"]))
                if note_position == 1:
                    absolute.append((note_depth, 80, 0, len(absolute), an_parts))
                else:
                    an_relative = (0 if note_position == 2 else history_start, an_parts)
        for index, part in enumerate(active_books["atDepth"]):
            part_order = part.get("order")
            part_order = part_order if isinstance(part_order, (int, float)) and not isinstance(part_order, bool) else 100
            absolute.append((part["depth"], 100, part_order, len(absolute) + index, [part]))
        post = char("post_history_instructions", "system", "post_history_instructions")
        if post:
            absolute.append((0, 200, 0, len(absolute), post))
        signpost_msg, active_signpost_ids, sidequest_msg = build_actor_signpost_messages(branch)
        if signpost_msg is not None:
            absolute.append((0, 208, 0, len(absolute), [signpost_msg]))
        if sidequest_msg is not None:
            absolute.append((0, 209, 0, len(absolute), [sidequest_msg]))
        direction = arrangement.get("direction")
        if direction:
            absolute.append((0, 210, 0, len(absolute), [fragment(direction, "system", {"kind": "user_arrangement_direction"}, "direction", 0)]))
        insertions = {}
        if an_relative:
            at, parts = an_relative
            insertions.setdefault(at, []).append((0, 80, -1, -1, parts, None))
        for depth, priority, order, source_index, parts in absolute:
            if not parts:
                continue
            at = max(history_start, history_end - depth)
            insertions.setdefault(at, []).append((-depth, priority, order, source_index, parts, depth))
        final = []
        for index in range(len(messages) + 1):
            for _neg_depth, _priority, _order, _source_index, parts, depth in sorted(insertions.get(index, []), key=lambda row: row[:4]):
                for part in parts:
                    if depth is not None:
                        part["depth"] = depth
                    final.append(part)
            if index < len(messages):
                final.append(messages[index])
        if branch.get("speech_script") and text is not None:
            instruction = {"role": "system", "content": speech_script_instruction(mapping),
                           "sources": [{"kind": "speech_script_instruction"}], "slot": "speechScript"}
            at = next((index for index, item in enumerate(final) if item.get("current_input")), None)
            if at is None:
                final.append(instruction)
            else:
                final.insert(at, instruction)
                final[at + 1].pop("current_input", None)
        hard_rules = arrangement.get("hard_rules") or ""
        if hard_rules:
            text = hard_rules.strip()
            block = text if text.startswith("【") else "【最后生效 · 高于以上所有设定】\n" + text
            hard_source = {"kind": "user_arrangement_hard_rules"}
            if final and final[-1].get("role") == "user":
                final[-1]["content"] = (final[-1].get("content") or "").rstrip() + "\n\n" + block
                final[-1].setdefault("sources", []).append(hard_source)
                final[-1]["hard_rules"] = True
            else:
                final.append(fragment(block, "system", hard_source, "hard_rules"))
        for index, item in enumerate(final):
            item["index"] = index
        return {"schema": "sillytavern-native-assembly/1", "messages": final, "sources": refs,
                "macro_replacements": replacements, "marker_status": marker_status,
                "worldbook": book_status, "parameters": deepcopy(arranged.get("parameters") or {"source": {}, "wire": {}, "mapping": []}),
                "author_note": note_anchor,
                "unsupported": _unique_issues(unsupported), "character_count": sum(len(item["content"]) for item in final),
                "branch_memory": [{"page_id": item.get("page_id"), "title": item.get("title")}
                                  for item in assembly_memory],
                "previous_message_count": prior_count, "context_messages": count,
                "current_input_included": text is not None, "actor_output": "plain_text",
                "hard_rules": hard_rules, "active_signpost_ids": active_signpost_ids,
                "author_only_materials_excluded": True, "hidden_history_included": bool(include_hidden)}

    def _count_unmounted_char_book(self, state, branch):
        sel = branch.get("selection") or {}
        char_ref = sel.get("character")
        mounted_ids = {b.get("source_id") for b in (sel.get("books") or []) if isinstance(b, dict)}
        if not (isinstance(char_ref, dict) and char_ref.get("source_id") and char_ref.get("source_id") not in mounted_ids):
            return 0
        try:
            parsed, _ = self.store.parsed(state, char_ref)
        except HostError:
            return 0
        return sum(1 for rec in (parsed.get("records") or []) if rec.get("record_type") == "worldbook_entry")

    @staticmethod
    def _actor_worldbook_status(actor_eval):
        return [
            {
                "source_id": (wb.get("source") or {}).get("source_id"),
                "record_id": wb.get("record_id"),
                "name": wb.get("name"),
                "audience": wb.get("audience") or (wb.get("source") or {}).get("audience"),
                "executed": bool(wb.get("executed")),
                "reason": wb.get("reason"),
                "source_values": deepcopy(wb.get("source_values")),
                "effective_values": deepcopy(wb.get("effective_values")),
                "keys": deepcopy((wb.get("trigger") or {}).get("keys") or []),
            }
            for wb in (actor_eval or {}).get("worldbook", [])
        ]

    def _build_director_context_brief(self, state, theater, branch, actor_eval, unmounted_count, library, spirit_catalog):
        materials = branch.get("materials") or {}
        sel = branch.get("selection") or {}
        arr = branch.get("arrangement") or {}
        mapping = materials.get("mapping") or sel.get("mapping") or {}
        theater_title = (theater or {}).get("title") or "未命名剧场"
        branch_title = branch.get("title") or "主线"
        all_msgs = branch.get("messages") or []
        user_name = mapping.get("user_name") or "未指定"
        char_name = mapping.get("character_name") or (materials.get("character_fields") or {}).get("name") or "未指定"
        char_ref = sel.get("character")
        char_label = (char_ref.get("filename") or char_ref.get("source_id")) if isinstance(char_ref, dict) else "未选角色卡"
        lines = [
            f"剧场：{theater_title} | 分支：{branch_title} | 正文消息共 {len(all_msgs)} 条",
            f"双方名字：用户「{user_name}」 · 角色「{char_name}」（角色卡：{char_label}）",
        ]
        if mapping.get("persona"):
            lines.append(f"用户人设（persona）：已配置 {len(mapping['persona'])} 字（详情可查 char:persona）")
        mode = arr.get("mode")
        if mode == "preset":
            preset_ref = arr.get("preset") or {}
            preset_label = preset_ref.get("filename") or preset_ref.get("source_id") or "未选预设"
            enabled_ids = list(arr.get("enabled_prompt_ids") or [])
            enabled_titles = []
            if preset_ref.get("source_id") and preset_ref.get("version"):
                try:
                    parsed_p, _ = self.store.parsed(state, preset_ref)
                    title_by_id = {
                        rec.get("identifier"): (rec.get("name") or rec.get("identifier"))
                        for rec in (parsed_p.get("records") or [])
                        if rec.get("identifier") and not rec.get("is_divider")
                    }
                    enabled_titles = [title_by_id[pid] for pid in enabled_ids if pid in title_by_id]
                except HostError:
                    enabled_titles = []
            titles_text = "、".join(enabled_titles[:16])
            if len(enabled_titles) > 16:
                titles_text += f" 等共 {len(enabled_titles)} 项"
            if len(titles_text) > 360:
                titles_text = titles_text[:357] + "…"
            lines.append(f"编排模式：预设模式 | 当前预设：{preset_label} | 开启条目（{len(enabled_ids)}）：{titles_text or '无'}")
        elif mode == "literary":
            pkg_ids = list(arr.get("package_ids") or [])
            pkg_map = {item["id"]: item["name"] for item in self._style_catalog(library)}
            pkg_names = [f"{pkg_map.get(pid, pid)}({pid})" for pid in pkg_ids]
            lines.append(f"编排模式：文游文风模式 | 已选文风包（{len(pkg_ids)}）：{'、'.join(pkg_names) or '仅常驻底色'}")
        else:
            lines.append("编排模式：尚未配置")
        direction = (arr.get("direction") or "").strip()
        hard_rules = (arr.get("hard_rules") or "").strip()
        if direction:
            lines.append("导演方向：" + (direction[:160] + "…" if len(direction) > 160 else direction))
        if hard_rules:
            lines.append("分支硬规则：" + (hard_rules[:160] + "…" if len(hard_rules) > 160 else hard_rules))
        lines.append(f"前文携带条数：{sel.get('context_messages', 12)} | 朗读稿：{'开启' if branch.get('speech_script') else '关闭'}")

        wb_rows = (actor_eval or {}).get("worldbook", [])
        executed_count = sum(1 for row in wb_rows if row.get("executed"))
        author_only_count = sum(1 for row in wb_rows if row.get("audience") == "author")
        inactive_count = max(0, len(wb_rows) - executed_count - author_only_count)
        mounted_books = materials.get("books") or []
        lines.append(
            f"世界书统计：已挂载 {len(mounted_books)} 本（共 {len(wb_rows)} 条选中；"
            f"当前可激活 {executed_count} 条，未触发 {inactive_count} 条，仅导演可见 {author_only_count} 条）"
        )
        for book in mounted_books[:6]:
            sref = book.get("source_ref") or {}
            bname = sref.get("filename") or sref.get("source_id") or "世界书"
            entries_n = len(book.get("entries") or [])
            lines.append(f"  - {bname} ({sref.get('source_id')}, 知情层={book.get('audience')}, {entries_n} 条)")
        if len(mounted_books) > 6:
            lines.append(f"  - …其余 {len(mounted_books) - 6} 本详见 status:actor_worldbook / inspect_theater_config")
        if unmounted_count > 0:
            lines.append(f"提示：当前角色卡还包含 {unmounted_count} 条内嵌世界书条目尚未挂载（可查 wb:* 或用 mount_character_book=true 挂载）。")

        ready_mem = [p for p in (self._memory(branch).get("pages") or []) if p.get("status") == "ready"]
        imported_mem = materials.get("memory_pages") or []
        lines.append(f"记忆页：分支就绪 {len(ready_mem)} 页 | 已选导入摘要 {len(imported_mem)} 页")
        lines.extend(build_director_signpost_summary(branch))
        if spirit_catalog is not None:
            avail = "可用" if spirit_catalog.get("available") else "暂不可用"
            lines.append(f"灵体管理目录：{avail}（仅用户询问入口时调用 propose_spirit_management）")

        if all_msgs:
            lines.append("最近正文尾段摘录：")
            start_idx = max(0, len(all_msgs) - 2)
            for idx, msg in enumerate(all_msgs[start_idx:], start=start_idx):
                speaker = msg.get("name") or ("用户" if msg.get("role") == "user" else char_name)
                body = (msg.get("text") or "").strip()
                excerpt = ("…" + body[-300:]) if len(body) > 300 else body
                lines.append(f"  - [prose:{idx}] {speaker}：{excerpt}")
        else:
            lines.append("最近正文尾段摘录：（尚无正文消息）")

        lines.append("按需工具提示：可用 materials_discover / materials_search / materials_read / inspect_theater_config 查阅 prose:*、char:*、wb:*、status:actor_worldbook、memory:*、catalog:overview 与 methods 域（story-craft）。")
        brief = "\n".join(lines)
        if len(brief) > 3600:
            brief = brief[:3597] + "…"
        return brief

    def _director_assembly(self, state, branch, text, *, theater=None):
        materials = branch.get("materials") or {}
        library = self._library()
        actor_eval = self._assemble(branch)
        unmounted_count = self._count_unmounted_char_book(state, branch)
        spirit_catalog = self._spirit_catalog(text)
        if theater is None:
            theater = (state.get("theaters") or {}).get(branch.get("theater_id"))
        context_brief = self._build_director_context_brief(
            state, theater, branch, actor_eval, unmounted_count, library, spirit_catalog
        )
        history = [
            {"role": item["role"], "content": item["text"]}
            for item in (branch.get("director_messages") or [])[-20:]
            if isinstance(item, dict)
            and item.get("role") in ("user", "assistant")
            and isinstance(item.get("text"), str)
            and item["text"].strip()
        ]
        wb_rows = actor_eval.get("worldbook", [])
        wb_executed = sum(1 for row in wb_rows if row.get("executed"))
        wb_author = sum(1 for row in wb_rows if row.get("audience") == "author")
        compact_messages = [
            {"role": "system", "content": _DIRECTOR_AGENT_SYSTEM, "slot": "isolated_manual_director"},
            {"role": "user", "content": context_brief + "\n\n[当前讨论]\n" + text, "slot": "director_context_brief"},
        ]
        result = {
            "schema": "sillytavern-director-assembly/2",
            "messages": compact_messages,
            "context_brief": context_brief,
            "user_text": text,
            "history": history,
            "sources": deepcopy(materials.get("source_refs", [])),
            "macro_replacements": [],
            "parameters": {"source": {}, "wire": {}, "mapping": []},
            "unsupported": [],
            "character_count": len(_DIRECTOR_AGENT_SYSTEM) + len(context_brief) + len(text),
            "style_library_revision": library["library_revision"],
            "unmounted_character_book_count": unmounted_count,
            "actor_worldbook_summary": {
                "total": len(wb_rows),
                "executed": wb_executed,
                "author_only": wb_author,
                "inactive": max(0, len(wb_rows) - wb_executed - wb_author),
            },
            "purpose": "manual_discussion_only",
        }
        if spirit_catalog is not None:
            result["spirit_catalog"] = spirit_catalog
        return result

    def _build_director_records(self, state, branch, *, actor_eval=None, library=None, spirit_catalog=None):
        records = []
        materials = branch.get("materials") or {}
        sel = branch.get("selection") or {}
        mapping = materials.get("mapping") or sel.get("mapping") or {}

        # 1. Character card fields (`char:<field>`)
        char_fields = materials.get("character_fields") or {}
        char_ref = materials.get("character_ref") or sel.get("character") or {}
        for field_name in sorted(char_fields):
            val = char_fields[field_name]
            if isinstance(val, str) and val:
                records.append(RecordMaterial(
                    ref=f"char:{field_name}",
                    domain="character",
                    title=f"角色卡 · {field_name}",
                    purpose="当前采用角色卡原字段正文",
                    text=val,
                    record={"field": field_name, "character": deepcopy(char_ref)},
                ))
        if isinstance(mapping.get("persona"), str) and mapping["persona"] and "persona" not in char_fields:
            records.append(RecordMaterial(
                ref="char:persona",
                domain="character",
                title="用户人设 · persona",
                purpose="当前剧场用户 persona 原文",
                text=mapping["persona"],
                record={"field": "persona"},
            ))

        # 2. Worldbook entries (`wb:<source_id>:<record_id>`) - selected & unselected + unmounted character book
        seen_wb = set()
        for book in materials.get("books") or []:
            src_ref = book.get("source_ref") or {}
            sid = src_ref.get("source_id") or ""
            fname = src_ref.get("filename") or sid
            audience = book.get("audience") or "public"
            for item in book.get("entries") or []:
                rec = item.get("record") or {}
                rid = rec.get("record_id") or ""
                ref = f"wb:{sid}:{rid}"
                if not sid or not rid or ref in seen_wb:
                    continue
                seen_wb.add(ref)
                entry_name = rec.get("comment") or rec.get("name") or rid
                keys = rec.get("key") or []
                body = rec.get("text") or ""
                header = f"[世界书: {fname} ({sid}) | 条目: {rid} ({entry_name}) | 状态: 已选中 | 知情层: {audience} | 触发词: {keys}]\n"
                records.append(RecordMaterial(
                    ref=ref,
                    domain="worldbook",
                    title=f"世界书 · {fname} · {entry_name}",
                    purpose="当前分支已选世界书条目原文",
                    text=header + body,
                    record={
                        "source_id": sid, "record_id": rid, "audience": audience,
                        "selected": True, "mounted": True,
                        "source_values": deepcopy(item.get("source_values")),
                        "effective_values": deepcopy(item.get("effective_values")),
                        "entry_overrides": deepcopy(item.get("entry_overrides")),
                    },
                ))
            if sid and src_ref.get("version"):
                try:
                    parsed_book, _ = self.store.parsed(state, src_ref)
                except HostError:
                    parsed_book = None
                if parsed_book:
                    for rec in parsed_book.get("records") or []:
                        if rec.get("record_type") != "worldbook_entry":
                            continue
                        rid = rec.get("record_id") or ""
                        ref = f"wb:{sid}:{rid}"
                        if not rid or ref in seen_wb:
                            continue
                        seen_wb.add(ref)
                        entry_name = rec.get("comment") or rec.get("name") or rid
                        keys = rec.get("key") or []
                        body = rec.get("text") or ""
                        header = f"[世界书: {fname} ({sid}) | 条目: {rid} ({entry_name}) | 状态: 未选中 | 知情层: {audience} | 触发词: {keys}]\n"
                        records.append(RecordMaterial(
                            ref=ref,
                            domain="worldbook",
                            title=f"世界书(未选) · {fname} · {entry_name}",
                            purpose="已挂载世界书中当前未选中条目的原文",
                            text=header + body,
                            record={"source_id": sid, "record_id": rid, "audience": audience, "selected": False, "mounted": True},
                        ))

        if isinstance(char_ref, dict) and char_ref.get("source_id") and char_ref.get("version"):
            try:
                char_parsed, char_resolved = self.store.parsed(state, char_ref)
            except HostError:
                char_parsed, char_resolved = None, None
            if char_parsed and char_resolved:
                csid = char_resolved["source_id"]
                cfname = char_resolved.get("filename") or csid
                mounted_ids = {b.get("source_id") for b in (sel.get("books") or []) if isinstance(b, dict)}
                char_mounted = csid in mounted_ids
                for rec in char_parsed.get("records") or []:
                    if rec.get("record_type") != "worldbook_entry":
                        continue
                    rid = rec.get("record_id") or ""
                    ref = f"wb:{csid}:{rid}"
                    if not rid or ref in seen_wb:
                        continue
                    seen_wb.add(ref)
                    entry_name = rec.get("comment") or rec.get("name") or rid
                    keys = rec.get("key") or []
                    body = rec.get("text") or ""
                    status_lbl = "未选中" if char_mounted else "未挂载角色内嵌书"
                    header = f"[角色内嵌世界书: {cfname} ({csid}) | 条目: {rid} ({entry_name}) | 状态: {status_lbl} | 触发词: {keys}]\n"
                    records.append(RecordMaterial(
                        ref=ref,
                        domain="worldbook",
                        title=f"角色内嵌书 · {entry_name}",
                        purpose="角色卡内嵌世界书条目原文",
                        text=header + body,
                        record={"source_id": csid, "record_id": rid, "selected": False, "mounted": char_mounted},
                    ))

        # 3. Actor worldbook trigger diagnostics (`status:actor_worldbook`)
        if actor_eval is None:
            actor_eval = self._assemble(branch)
        wb_status = self._actor_worldbook_status(actor_eval)
        unmounted_count = self._count_unmounted_char_book(state, branch)
        status_payload = {"unmounted_character_book_count": unmounted_count, "entries": wb_status}
        records.append(RecordMaterial(
            ref="status:actor_worldbook",
            domain="status",
            title="演员世界书触发诊断表",
            purpose="当前分支世界书激活状态、触发原因与生效覆盖参数",
            text=json.dumps(status_payload, ensure_ascii=False, indent=2),
            record=status_payload,
        ))

        # 4. All prose messages (`prose:<idx>`)
        for idx, msg in enumerate(branch.get("messages") or []):
            role = msg.get("role") or ""
            speaker = msg.get("name") or ("用户" if role == "user" else "角色" if role == "assistant" else role)
            origin = msg.get("origin") or ""
            hidden = bool(msg.get("hidden"))
            body = msg.get("text") if isinstance(msg.get("text"), str) else ""
            header = f"[第 {idx + 1} 条 (prose:{idx}) | 说话人: {speaker} | role={role} | origin={origin}{' | 隐藏' if hidden else ''}]\n"
            records.append(RecordMaterial(
                ref=f"prose:{idx}",
                domain="prose",
                title=f"正文第 {idx + 1} 条 · {speaker}",
                purpose="当前分支正文原段",
                text=header + body,
                record={"index": idx, "message_id": msg.get("message_id"), "role": role,
                        "name": msg.get("name"), "origin": origin, "hidden": hidden},
            ))

        # 5. Ready memory pages + selected imported memory pages (`memory:<page_id>`)
        seen_mem = set()
        for idx, page in enumerate(self._memory(branch).get("pages") or []):
            if page.get("status") != "ready":
                continue
            pid = str(page.get("page_id") or f"ready-{idx}")
            ref = f"memory:{pid}"
            if ref in seen_mem:
                continue
            seen_mem.add(ref)
            title = page.get("title") or pid
            body = page.get("text") or ""
            records.append(RecordMaterial(
                ref=ref,
                domain="memory",
                title=f"记忆页 · {title}",
                purpose="当前分支已就绪记忆页",
                text=f"[记忆页: {title} ({pid})]\n{body}",
                record=deepcopy(page),
            ))
        for idx, page in enumerate(materials.get("memory_pages") or []):
            pid = str(page.get("page_id") or f"imported-{idx}")
            ref = f"memory:{pid}" if f"memory:{pid}" not in seen_mem else f"memory:imported:{pid}"
            if ref in seen_mem:
                continue
            seen_mem.add(ref)
            title = page.get("title") or pid
            body = page.get("text") or ""
            records.append(RecordMaterial(
                ref=ref,
                domain="memory",
                title=f"导入记忆页 · {title}",
                purpose="当前选用的旧聊天记忆摘要页",
                text=f"[导入记忆页: {title} ({pid})]\n{body}",
                record=deepcopy(page),
            ))

        # 6. Catalog overview (`catalog:overview`)
        if library is None:
            library = self._library()
        presets_index = []
        seen_presets = set()
        for source in (state.get("sources") or {}).values():
            if source.get("kind") != "preset" or source.get("archived"):
                continue
            ver = source["versions"][-1]["version"]
            try:
                parsed, ref = self.store.parsed(state, {"source_id": source["source_id"], "version": ver})
            except HostError:
                continue
            seen_presets.add((ref["source_id"], ref["version"]))
            presets_index.append({
                "source": ref,
                "prompts": [safe_record(item, include_text=False) for item in (parsed.get("records") or [])],
            })
        curr_preset = (branch.get("arrangement") or {}).get("preset")
        if (isinstance(curr_preset, dict) and curr_preset.get("source_id")
                and (curr_preset.get("source_id"), curr_preset.get("version")) not in seen_presets):
            try:
                parsed, ref = self.store.parsed(state, curr_preset)
                presets_index.append({
                    "source": ref,
                    "prompts": [safe_record(item, include_text=False) for item in (parsed.get("records") or [])],
                })
            except HostError:
                pass
        source_index = []
        for source in (state.get("sources") or {}).values():
            if source.get("archived"):
                continue
            latest = source["versions"][-1]
            try:
                parsed, ref = self.store.parsed(state, {"source_id": source["source_id"], "version": latest["version"]})
            except HostError:
                continue
            entry = {
                "source": ref,
                "versions": [v["version"] for v in source["versions"]],
                "summary": deepcopy(parsed.get("summary", {})),
            }
            if source["kind"] in ("worldbook", "character"):
                entry["worldbook_entries"] = [
                    {
                        "record_id": r["record_id"],
                        "uid": r.get("uid"),
                        "comment": r.get("comment"),
                        "name": r.get("name"),
                        "key": r.get("key"),
                        "enabled": not _is_record_disabled(r),
                    }
                    for r in (parsed.get("records") or [])
                    if r.get("record_type") == "worldbook_entry"
                ]
            elif source["kind"] == "chat":
                entry["memory_pages"] = [
                    {k: deepcopy(v) for k, v in p.items() if k not in ("text", "raw")}
                    for p in memory_pages(parsed)
                ]
            source_index.append(entry)
        overview = {
            "current_selection": deepcopy(branch.get("selection")),
            "current_arrangement": deepcopy(branch.get("arrangement")),
            "style_library_revision": library["library_revision"],
            "style_packages": self._style_catalog(library),
            "presets": presets_index,
            "sources": source_index,
        }
        if spirit_catalog is not None:
            overview["spirit_catalog"] = spirit_catalog
        records.append(RecordMaterial(
            ref="catalog:overview",
            domain="catalog",
            title="可用预设与资料目录概览",
            purpose="剧场当前选择、可用预设条目索引、文风包与来源目录概览",
            text=json.dumps(overview, ensure_ascii=False, indent=2),
            record=overview,
        ))
        return records

    def _open_director_materials(self, state, theater, branch, request_id, *, spirit_catalog=None):
        repo_root = Path(config.REPO_DIR).resolve()
        skills_root = discover_skills_root(repo_root)
        story_craft_dir = None
        if skills_root is not None and (Path(skills_root) / "story-craft").is_dir():
            story_craft_dir = Path(skills_root) / "story-craft"
        else:
            for cand in (repo_root / ".agents" / "skills" / "story-craft", repo_root / "runtime-methods" / "story-craft"):
                if cand.is_dir():
                    story_craft_dir = cand
                    break
        roots = []
        if story_craft_dir is not None and story_craft_dir.resolve().is_relative_to(repo_root):
            roots.append(FileRoot("story_craft", story_craft_dir, "methods", "创作与剧情方法参考（story-craft）"))

        records = self._build_director_records(state, branch, spirit_catalog=spirit_catalog)
        branch_id = branch["branch_id"]
        theater_id = (theater or {}).get("theater_id") or branch.get("theater_id") or "theater"
        scope_dict = {"theater_id": theater_id, "branch_id": branch_id, "session_id": branch.get("session_id") or ""}
        expected_rev = branch.get("revision")

        def guard():
            cur_state = self.store.read_scope(
                scope_dict, messages=False, memory=False, director=False,
                materials=False, sources=False, jobs="none", receipts=False,
            )
            _, cur_branch = self.store.branch(cur_state, scope_dict, strict=False)
            return cur_branch.get("revision")

        workspace = MaterialWorkspace(repo_root, roots, record_loader=lambda: records, guard=guard)
        task_scope = TaskScope(
            task_id=request_id,
            purpose="director",
            game_id=theater_id,
            branch_id=branch_id,
            module_id="sillytavern",
            domains=("methods", "character", "worldbook", "status", "prose", "memory", "catalog"),
        )
        return workspace.open_task(task_scope)

    def _inspect_theater_config(self, state, branch, *, section="current", source_id=None, prompt_id=None):
        sec = (section or "current").strip().lower()
        if sec not in ("current", "preset", "worldbooks", "styles", "spirit", "all"):
            return {"status": "error", "error": {"code": "ST_INVALID_SECTION", "detail": f"未知配置分区：{section}"}}
        out = {}
        if sec in ("current", "all"):
            actor_eval = self._assemble(branch)
            wb_rows = actor_eval.get("worldbook", [])
            out["current"] = {
                "branch_title": branch.get("title"),
                "revision": branch.get("revision"),
                "selection": deepcopy(branch.get("selection")),
                "arrangement": deepcopy(branch.get("arrangement")),
                "speech_script": bool(branch.get("speech_script")),
                "unmounted_character_book_count": self._count_unmounted_char_book(state, branch),
                "worldbook_counts": {
                    "total": len(wb_rows),
                    "executed": sum(1 for r in wb_rows if r.get("executed")),
                    "author_only": sum(1 for r in wb_rows if r.get("audience") == "author"),
                },
            }
        if sec in ("preset", "all") or prompt_id:
            arr = branch.get("arrangement") or {}
            target_ref = None
            if source_id:
                src = (state.get("sources") or {}).get(source_id)
                if src is None or src.get("kind") != "preset":
                    return {"status": "error", "error": {"code": "ST_SOURCE_NOT_FOUND", "detail": f"找不到预设来源：{source_id}"}}
                target_ref = {"source_id": source_id, "version": src["versions"][-1]["version"]}
            elif isinstance(arr.get("preset"), dict) and arr["preset"].get("source_id"):
                target_ref = arr["preset"]
            if target_ref is None:
                out["preset"] = None
            else:
                parsed, resolved = self.store.parsed(state, target_ref)
                recs = parsed.get("records") or []
                if prompt_id:
                    matched = [safe_record(r, include_text=True) for r in recs if r.get("identifier") == prompt_id]
                    if not matched:
                        return {"status": "error", "error": {"code": "ST_PROMPT_NOT_FOUND", "detail": f"该预设中找不到条目：{prompt_id}"}}
                    out["preset"] = {"source": resolved, "matched_prompts": matched}
                else:
                    out["preset"] = {
                        "source": resolved,
                        "enabled_prompt_ids": deepcopy(arr.get("enabled_prompt_ids") or []),
                        "prompts": [safe_record(r, include_text=False) for r in recs],
                    }
        if sec in ("worldbooks", "all"):
            actor_eval = self._assemble(branch)
            out["worldbooks"] = {
                "unmounted_character_book_count": self._count_unmounted_char_book(state, branch),
                "actor_worldbook_status": self._actor_worldbook_status(actor_eval),
                "mounted_books": deepcopy((branch.get("selection") or {}).get("books") or []),
            }
        if sec in ("styles", "all"):
            lib = self._library()
            out["styles"] = {
                "style_library_revision": lib["library_revision"],
                "style_packages": self._style_catalog(lib),
            }
        if sec in ("spirit", "all"):
            out["spirit"] = self._spirit_catalog("", force=True) or {"available": False, "entries": []}
        return {"status": "ok", **out}

    def _resolve_director_candidate(self, state, branch, *, patch=None, raw_arrangement=None,
                                    raw_selection=None, style_library_revision=None):
        allowed_source_catalog = [
            {"source": {"source_id": source["source_id"], "version": ver["version"]}}
            for source in (state.get("sources") or {}).values()
            if not source.get("archived")
            for ver in source["versions"]
        ]
        if raw_selection is not None:
            self._validate_director_sources(raw_selection, allowed_source_catalog)
        if patch is not None:
            patched_arrangement, patched_selection = self._apply_director_patch(
                state, branch, patch,
                base_arrangement=raw_arrangement,
                base_selection=raw_selection,
            )
        else:
            patched_arrangement, patched_selection = raw_arrangement, raw_selection
        candidate_selection = None
        if patched_selection is not None:
            self._validate_director_sources(patched_selection, allowed_source_catalog)
            candidate_selection, _candidate_materials = self._selection(state, patched_selection)
        candidate, candidate_snapshot = None, None
        if patched_arrangement is not None:
            raw_candidate = patched_arrangement
            if not isinstance(raw_candidate, dict):
                fail("ST_DIRECTOR_ARRANGEMENT_INVALID", "导演编排候选需要明确对象。")
            if raw_candidate.get("mode") == "preset":
                ref = raw_candidate.get("preset") or {}
                allowed_presets = {
                    (source["source_id"], source["versions"][-1]["version"])
                    for source in (state.get("sources") or {}).values()
                    if source.get("kind") == "preset" and not source.get("archived")
                }
                curr_preset = (branch.get("arrangement") or {}).get("preset")
                if isinstance(curr_preset, dict) and curr_preset.get("source_id"):
                    allowed_presets.add((curr_preset.get("source_id"), curr_preset.get("version")))
                if (ref.get("source_id"), ref.get("version")) not in allowed_presets:
                    fail("ST_DIRECTOR_SOURCE_OUTSIDE_CATALOG", "导演预设候选不在本次目录中。")
            elif raw_candidate.get("mode") == "literary":
                allowed_styles = {item["id"] for item in self._style_catalog()}
                if any(item not in allowed_styles for item in raw_candidate.get("package_ids", [])):
                    fail("ST_DIRECTOR_SOURCE_OUTSIDE_CATALOG", "导演文风候选不在本次目录中。")
                if style_library_revision is not None and self._library()["library_revision"] != style_library_revision:
                    fail("ST_DIRECTOR_SOURCE_BASELINE_CHANGED", "本次讨论期间文风库已变化，请重新讨论。")
            if "hard_rules" not in raw_candidate:
                raw_candidate = {**raw_candidate, "hard_rules": (branch.get("arrangement") or {}).get("hard_rules", "")}
            candidate, candidate_snapshot = self._arrangement(state, raw_candidate)
        candidate_diff = self._compute_candidate_diff(state, branch, candidate, candidate_selection)
        return candidate, candidate_snapshot, candidate_selection, candidate_diff

    @staticmethod
    def _director_tools(spirit_catalog=None):
        tools = list(material_tool_definitions())
        tools.append({
            "name": "inspect_theater_config",
            "description": "查看当前小剧场编排设置、预设条目列表（指定 prompt_id 可读该条目全文）、世界书激活状态或文风包目录。",
            "input_schema": {
                "type": "object",
                "properties": {
                    "section": {
                        "type": "string",
                        "enum": ["current", "preset", "worldbooks", "styles", "spirit", "all"],
                        "description": "要查看的分区，默认 current。",
                    },
                    "source_id": {"type": "string", "description": "可选：指定预设或世界书的 source_id。"},
                    "prompt_id": {"type": "string", "description": "可选：指定预设条目的 identifier 以查看全文。"},
                },
                "additionalProperties": False,
            },
        })
        tools.append({
            "name": "propose_theater_patch",
            "description": (
                "提交小剧场配置修改候选（仅当确实需要改文风、预设、方向、硬规则、世界书或采用来源时调用；"
                "普通闲聊/吐槽/纯剧情讨论绝不调用）。会即时校验并返回 Diff 或错误信息以便自愈修正；候选不会自动生效。"
            ),
            "input_schema": {
                "type": "object",
                "properties": {
                    "patch": {
                        "type": "object",
                        "description": (
                            "增量补丁对象，支持：mode('preset'|'literary'), preset({'source_id','version'}), "
                            "enable_prompts(string[]), disable_prompts(string[]), package_ids(string[]), "
                            "direction(string), hard_rules(string), mount_character_book(boolean), "
                            "books([{'source_id','version'?,'audience'?,'record_ids'?,'enable_records'?,'disable_records'?,'entry_overrides'?}])。"
                        ),
                        "properties": {
                            "mode": {"type": "string", "enum": ["preset", "literary"]},
                            "preset": {
                                "type": "object",
                                "description": "指定切换预设（可传入 null 清空）。",
                                "properties": {
                                    "source_id": {"type": "string"},
                                    "version": {"type": "integer"},
                                },
                            },
                            "enable_prompts": {"type": "array", "items": {"type": "string"}},
                            "disable_prompts": {"type": "array", "items": {"type": "string"}},
                            "package_ids": {"type": "array", "items": {"type": "string"}},
                            "direction": {"type": "string"},
                            "hard_rules": {"type": "string"},
                            "mount_character_book": {"type": "boolean"},
                            "books": {
                                "type": "array",
                                "items": {
                                    "type": "object",
                                    "properties": {
                                        "source_id": {"type": "string"},
                                        "version": {"type": "integer"},
                                        "audience": {"type": "string", "enum": ["author", "actor", "public"]},
                                        "record_ids": {"type": "array", "items": {"type": "string"}},
                                        "enable_records": {"type": "array", "items": {"type": "string"}},
                                        "disable_records": {"type": "array", "items": {"type": "string"}},
                                        "entry_overrides": {
                                            "type": "array",
                                            "description": "可选条目深度/顺序覆盖列表；也兼容按 record_id 为键的对象。",
                                            "items": {
                                                "type": "object",
                                                "properties": {
                                                    "record_id": {"type": "string"},
                                                    "depth": {"type": "integer"},
                                                    "order": {"type": "integer"},
                                                    "position": {"type": "integer"},
                                                },
                                                "required": ["record_id"],
                                            },
                                        },
                                    },
                                    "required": ["source_id"],
                                },
                            },
                        },
                    },
                    "arrangement": {
                        "type": "object",
                        "description": "可选：完整替换编排对象（通常优先用 patch）。",
                        "properties": {
                            "mode": {"type": "string", "enum": ["preset", "literary"]},
                            "preset": {
                                "type": "object",
                                "properties": {
                                    "source_id": {"type": "string"},
                                    "version": {"type": "integer"},
                                },
                            },
                            "enabled_prompt_ids": {"type": "array", "items": {"type": "string"}},
                            "private_prompt_ids": {"type": "array", "items": {"type": "string"}},
                            "package_ids": {"type": "array", "items": {"type": "string"}},
                            "direction": {"type": "string"},
                            "hard_rules": {"type": "string"},
                        },
                    },
                    "selection": {
                        "type": "object",
                        "description": "可选：完整替换或调整 selection。",
                        "properties": {
                            "character": {
                                "type": "object",
                                "properties": {
                                    "source_id": {"type": "string"},
                                    "version": {"type": "integer"},
                                },
                            },
                            "chat": {
                                "type": "object",
                                "properties": {
                                    "source_id": {"type": "string"},
                                    "version": {"type": "integer"},
                                },
                            },
                            "books": {
                                "type": "array",
                                "items": {
                                    "type": "object",
                                    "properties": {
                                        "source_id": {"type": "string"},
                                        "version": {"type": "integer"},
                                        "audience": {"type": "string", "enum": ["author", "actor", "public"]},
                                    },
                                },
                            },
                            "context_messages": {"type": "integer"},
                            "mapping": {
                                "type": "object",
                                "properties": {
                                    "user_name": {"type": "string"},
                                    "character_name": {"type": "string"},
                                    "persona": {"type": "string"},
                                },
                            },
                        },
                    },
                },
                "additionalProperties": False,
            },
        })
        if isinstance(spirit_catalog, dict) and spirit_catalog.get("available"):
            tools.append({
                "name": "propose_spirit_management",
                "description": "仅当玩家主动询问灵体、字卡、符号或资料包管理入口时，提交指向现有管理入口的只读建议。",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "entries": {
                            "type": "array",
                            "items": {
                                "type": "object",
                                "properties": {
                                    "entry_id": {"type": "string", "enum": ["spirit.subjects", "spirit.packages", "spirit.wordcards"]},
                                    "reason": {"type": "string"},
                                },
                                "required": ["entry_id", "reason"],
                            },
                        },
                    },
                    "required": ["entries"],
                    "additionalProperties": False,
                },
            })
        return tools

    def _make_director_tool_executor(self, scope, material_session, *, expected_baseline,
                                     style_library_revision, spirit_catalog, proposal_holder):
        material_ops = {"materials_discover", "materials_search", "materials_read", "materials_links", "materials_follow"}

        def execute(name, arguments):
            args = arguments if isinstance(arguments, dict) else {}
            if name in material_ops:
                res = material_session.dispatch(name, args)
                if res.get("status") == "error":
                    err = res.get("error") or {}
                    return {
                        "status": "error",
                        "result": res,
                        "label": f"查阅资料未果（{name}）",
                        "summary": str(err.get("detail") or err.get("code") or "资料错误")[:120],
                    }
                if name == "materials_discover":
                    dom = args.get("domain") or "全部"
                    return {"result": res, "label": f"查看资料目录（{dom}）", "summary": f"共 {res.get('total_sources', 0)} 项"}
                if name == "materials_search":
                    q = str(args.get("query") or "")[:24]
                    return {"result": res, "label": f"检索资料「{q}」", "summary": f"命中 {res.get('total_matches', 0)} 处"}
                if name == "materials_read":
                    title = res.get("title") or args.get("ref") or "续页"
                    return {"result": res, "label": f"翻阅 {title}", "summary": f"{len(res.get('text') or '')} 字"}
                if name == "materials_links":
                    return {"result": res, "label": f"检查引用 {args.get('ref') or ''}", "summary": f"共 {res.get('total_links', 0)} 条"}
                return {"result": res, "label": f"跟进引用 {args.get('link_id') or ''}", "summary": f"{len(res.get('text') or '')} 字"}

            if name == "inspect_theater_config":
                state = self.store.read_scope(scope, sources=True)
                _, branch = self.store.branch(state, scope, strict=False)
                res = self._inspect_theater_config(
                    state, branch,
                    section=args.get("section") or "current",
                    source_id=args.get("source_id"),
                    prompt_id=args.get("prompt_id"),
                )
                if res.get("status") == "error":
                    err = res.get("error") or {}
                    return {"status": "error", "result": res, "label": "查看剧场配置失败", "summary": str(err.get("detail") or "")[:120]}
                sec = args.get("section") or "current"
                return {"result": res, "label": f"查看剧场配置（{sec}）", "summary": "已获取最新配置"}

            if name == "propose_theater_patch":
                def _maybe_parse_json_obj(val, field_label):
                    if isinstance(val, str):
                        try:
                            parsed_val = json.loads(val)
                        except (TypeError, ValueError) as exc:
                            fail("ST_DIRECTOR_ARRANGEMENT_INVALID", f"{field_label} JSON 解析失败：{exc}")
                        if not isinstance(parsed_val, dict):
                            fail("ST_DIRECTOR_ARRANGEMENT_INVALID", f"{field_label} 需要 JSON 对象。")
                        return parsed_val
                    return val

                try:
                    patch = _maybe_parse_json_obj(args.get("patch"), "patch")
                    raw_arr = _maybe_parse_json_obj(args.get("arrangement"), "arrangement")
                    raw_sel = _maybe_parse_json_obj(args.get("selection"), "selection")
                except HostError as exc:
                    return {
                        "status": "error",
                        "result": {"ok": False, "code": exc.code, "detail": exc.detail},
                        "label": "剧场补丁校验未通过",
                        "summary": str(exc.detail)[:120],
                    }
                if patch is None and raw_arr is None and raw_sel is None:
                    patch_keys = {"enable_prompts", "disable_prompts", "mode", "preset", "package_ids",
                                  "direction", "hard_rules", "mount_character_book", "books"}
                    inferred = {k: v for k, v in args.items() if k in patch_keys}
                    if inferred:
                        patch = inferred
                if patch is None and raw_arr is None and raw_sel is None:
                    return {
                        "status": "error",
                        "result": {"ok": False, "code": "ST_NO_CHANGES", "detail": "未提供 patch、arrangement 或 selection 变更内容。"},
                        "label": "剧场补丁参数为空",
                        "summary": "未提供变更字段",
                    }
                try:
                    state = self.store.read_scope(scope, sources=True)
                    _, branch = self.store.branch(state, scope, strict=False)
                    if expected_baseline is not None and self._baseline(branch) != expected_baseline:
                        fail("ST_DIRECTOR_BASELINE_CHANGED", "讨论期间剧场设置已变化，无法基于旧基线生成补丁。", 409)
                    candidate, candidate_snapshot, candidate_selection, candidate_diff = self._resolve_director_candidate(
                        state, branch, patch=patch, raw_arrangement=raw_arr, raw_selection=raw_sel,
                        style_library_revision=style_library_revision,
                    )
                except (HostError, ValueError, TypeError, AttributeError) as exc:
                    detail = getattr(exc, "detail", str(exc))
                    code = getattr(exc, "code", type(exc).__name__)
                    return {
                        "status": "error",
                        "result": {"ok": False, "code": code, "detail": detail,
                                   "hint": "请核对 catalog:overview / inspect_theater_config 中的 ID 与字段要求后重新提交。"},
                        "label": "剧场补丁校验未通过",
                        "summary": str(detail)[:120],
                    }
                if (candidate is None and candidate_selection is None) or not candidate_diff:
                    return {
                        "status": "error",
                        "result": {"ok": False, "code": "ST_NO_CHANGES", "detail": "此补丁与当前生效配置一致，未产生有效变更。"},
                        "label": "补丁无实际变更",
                        "summary": "与当前配置一致",
                    }
                proposal_holder["candidate"] = candidate
                proposal_holder["candidate_snapshot"] = candidate_snapshot
                proposal_holder["candidate_selection"] = candidate_selection
                proposal_holder["candidate_diff"] = candidate_diff
                return {
                    "result": {
                        "ok": True,
                        "candidate_diff": candidate_diff,
                        "note": "候选已验证并通过（尚未应用），等待用户点击确认；请向用户说明改动，勿声称已应用。",
                    },
                    "label": f"已拟定剧场调整候选（{len(candidate_diff)} 项）",
                    "summary": "；".join(item["label"] for item in candidate_diff[:3]),
                }

            if name == "propose_spirit_management":
                if not (isinstance(spirit_catalog, dict) and spirit_catalog.get("available")):
                    return {
                        "status": "error",
                        "result": {"ok": False, "code": "ST_DIRECTOR_MANAGEMENT_UNAVAILABLE", "detail": "当前未提到灵体资料或灵体管理目录不可用。"},
                        "label": "灵体管理入口不可用",
                        "summary": "当前无可用入口",
                    }
                try:
                    entries = self._management(args.get("entries"), {"spirit_catalog": spirit_catalog})
                except (HostError, ValueError, TypeError) as exc:
                    detail = getattr(exc, "detail", str(exc))
                    return {
                        "status": "error",
                        "result": {"ok": False, "code": getattr(exc, "code", type(exc).__name__), "detail": detail},
                        "label": "管理建议参数有误",
                        "summary": str(detail)[:120],
                    }
                proposal_holder["management"] = entries
                return {
                    "result": {"ok": True, "entries": entries},
                    "label": f"已整理管理入口建议（{len(entries)} 项）",
                    "summary": "仅作入口提醒",
                }

            return {
                "status": "error",
                "result": {"ok": False, "code": "UNKNOWN_TOOL", "detail": f"未知工具：{name}"},
                "label": f"未知工具 {name}",
                "summary": "工具不存在",
            }

        return execute

    def _spirit_catalog(self, text, *, force=False):
        if not force and not re.search(r"灵体|字卡|符号|资料包|spirit|wordcards?", text or "", flags=re.I):
            return None
        spirit = getattr(self.host, "spirit", None)
        if spirit is None:
            return None
        try:
            status = spirit.status()
        except Exception as exc:
            return {"available": False, "reason": type(exc).__name__, "entries": []}
        wordcards = status.get("wordcards") or {}
        package_state = status.get("packages") or {}
        packages = []
        for package_id, package in (package_state.get("packages") or {}).items():
            packages.append({"id": package_id, "version": package.get("version") or package.get("digest"),
                             "subscription_enabled": bool((package.get("subscription") or {}).get("enabled"))})
        subjects = []
        for subject in status.get("response_subjects", []):
            if isinstance(subject, dict):
                subjects.append({key: deepcopy(subject[key]) for key in ("subject_id", "display_name", "available") if key in subject})
        return {"available": True, "subject": {key: deepcopy(status.get("subject", {}).get(key))
                                                    for key in ("subject_id", "display_name")},
                "response_subjects": subjects, "packages": packages,
                "wordcards": {key: deepcopy(wordcards[key]) for key in ("subject_id", "count", "version", "revision") if key in wordcards},
                "entries": [{"entry_id": "spirit.subjects", "label": "对象绑定管理", "requires_user_action": True},
                            {"entry_id": "spirit.packages", "label": "资料包管理", "requires_user_action": True},
                            {"entry_id": "spirit.wordcards", "label": "字卡管理", "requires_user_action": True}],
                "automatic_actions": False, "draw_or_reading_started": False}

    def _apply_director_patch(self, state, branch, patch, *, base_arrangement=None, base_selection=None):
        if patch is None:
            return deepcopy(base_arrangement), deepcopy(base_selection)
        if not isinstance(patch, dict):
            fail("ST_DIRECTOR_ARRANGEMENT_INVALID", "导演增量补丁需要对象格式。")
        allowed_keys = {"enable_prompts", "disable_prompts", "mode", "preset", "package_ids",
                        "direction", "hard_rules", "mount_character_book", "books"}
        unknown = set(patch) - allowed_keys
        if unknown:
            fail("ST_DIRECTOR_ARRANGEMENT_INVALID", "导演补丁包含未支持字段：" + ", ".join(sorted(unknown)))
        arr_keys = {"enable_prompts", "disable_prompts", "mode", "preset", "package_ids", "direction", "hard_rules"}
        cand_arr = deepcopy(base_arrangement) if base_arrangement is not None else None
        if cand_arr is not None or any(key in patch and patch[key] is not None for key in arr_keys) or "preset" in patch:
            if cand_arr is None:
                cand_arr = deepcopy(branch.get("arrangement")) or {
                    "mode": "preset", "preset": None, "enabled_prompt_ids": [],
                    "private_prompt_ids": [], "package_ids": [], "direction": "", "hard_rules": "",
                }
            prev_preset = cand_arr.get("preset")
            if patch.get("mode") is not None:
                cand_arr["mode"] = patch["mode"]
            if "preset" in patch:
                cand_arr["preset"] = deepcopy(patch["preset"])
            if patch.get("package_ids") is not None:
                cand_arr["package_ids"] = list(patch["package_ids"])
            if patch.get("direction") is not None:
                cand_arr["direction"] = patch["direction"]
            if patch.get("hard_rules") is not None:
                cand_arr["hard_rules"] = patch["hard_rules"]
            if cand_arr.get("mode") == "literary":
                cand_arr["preset"] = None
                cand_arr["enabled_prompt_ids"] = []
                cand_arr["private_prompt_ids"] = []
            else:
                cand_arr["package_ids"] = []
                enable_raw = patch.get("enable_prompts")
                disable_raw = patch.get("disable_prompts")
                if enable_raw is not None and (not isinstance(enable_raw, list) or any(not isinstance(x, str) or not x for x in enable_raw)):
                    fail("ST_DIRECTOR_ARRANGEMENT_INVALID", "enable_prompts需要字符串ID列表。")
                if disable_raw is not None and (not isinstance(disable_raw, list) or any(not isinstance(x, str) or not x for x in disable_raw)):
                    fail("ST_DIRECTOR_ARRANGEMENT_INVALID", "disable_prompts需要字符串ID列表。")
                enable_list = list(enable_raw or [])
                disable_set = set(disable_raw or [])
                by_ident = {}
                if isinstance(cand_arr.get("preset"), dict) and cand_arr["preset"].get("source_id"):
                    parsed, resolved_preset = self.store.parsed(state, cand_arr["preset"], new_adoption=True)
                    cand_arr["preset"] = resolved_preset
                    records = parsed.get("records", [])
                    by_ident = {rec.get("identifier"): rec for rec in records if rec.get("identifier")}
                    preset_switched = (
                        not isinstance(prev_preset, dict)
                        or prev_preset.get("source_id") != resolved_preset.get("source_id")
                        or prev_preset.get("version") != resolved_preset.get("version")
                    )
                    if preset_switched and (
                        "preset" in patch
                        or (not cand_arr.get("enabled_prompt_ids") and not enable_list)
                    ):
                        preset_defaults = (state.get("sources", {}).get(resolved_preset["source_id"], {}).get("defaults") or {})
                        default_ids = preset_defaults.get("enabled_prompt_ids")
                        if isinstance(default_ids, list):
                            cand_arr["enabled_prompt_ids"] = [pid for pid in default_ids if pid in by_ident]
                        else:
                            cand_arr["enabled_prompt_ids"] = [
                                rec["identifier"] for rec in records
                                if rec.get("identifier") and rec.get("enabled") is True
                                and not rec.get("is_divider")
                                and not prompt_privacy(rec)["private_candidate"]
                            ]
                        cand_arr["private_prompt_ids"] = []
                enable_set = set(enable_list)
                exclusive_sections = {
                    by_ident[pid]["section_id"] for pid in enable_list
                    if pid in by_ident and by_ident[pid].get("section_exclusive") is True and by_ident[pid].get("section_id")
                }
                existing_enabled = list(cand_arr.get("enabled_prompt_ids") or [])
                next_enabled = []
                for pid in existing_enabled:
                    if pid in disable_set:
                        continue
                    rec = by_ident.get(pid)
                    if rec and rec.get("section_id") in exclusive_sections and pid not in enable_set:
                        continue
                    if pid not in next_enabled:
                        next_enabled.append(pid)
                for pid in enable_list:
                    if pid not in disable_set and pid not in next_enabled:
                        next_enabled.append(pid)
                cand_arr["enabled_prompt_ids"] = next_enabled
                cand_arr["private_prompt_ids"] = [
                    pid for pid in (cand_arr.get("private_prompt_ids") or []) if pid not in disable_set
                ]
        sel_keys = {"mount_character_book", "books"}
        cand_sel = deepcopy(base_selection) if base_selection is not None else None
        if cand_sel is not None or any(key in patch and patch[key] is not None for key in sel_keys):
            if cand_sel is None:
                cand_sel = deepcopy(branch.get("selection")) or {
                    "chat": None, "character": None, "books": [], "memory": None,
                    "mapping": {"user_name": "", "character_name": "", "persona": ""}, "context_messages": 12,
                }
            cand_sel.setdefault("books", [])
            if patch.get("mount_character_book") is True:
                char_ref = cand_sel.get("character")
                if not isinstance(char_ref, dict) or not char_ref.get("source_id"):
                    fail("ST_DIRECTOR_SELECTION_INVALID", "当前没有选定角色卡，无法挂载内嵌世界书。")
                char_id = char_ref["source_id"]
                if not any(isinstance(b, dict) and b.get("source_id") == char_id for b in cand_sel["books"]):
                    char_parsed, char_resolved = self.store.parsed(state, char_ref, new_adoption=True)
                    char_defaults = (state.get("sources", {}).get(char_id, {}).get("defaults") or {})
                    disabled_def = set(char_defaults.get("disabled_record_ids") or [])
                    all_wb = [r for r in char_parsed.get("records", []) if r.get("record_type") == "worldbook_entry"]
                    rec_ids = [r["record_id"] for r in all_wb if not _is_record_disabled(r) and r["record_id"] not in disabled_def]
                    ov = {k: deepcopy(v) for k, v in (char_defaults.get("entry_overrides") or {}).items()
                          if k in rec_ids and isinstance(v, dict)}
                    cand_sel["books"].append({**char_resolved, "record_ids": rec_ids, "audience": "public",
                                              "disable_recursion": bool(char_defaults.get("disable_recursion")),
                                              "entry_overrides": ov})
            elif patch.get("mount_character_book") is False:
                char_ref = cand_sel.get("character")
                if isinstance(char_ref, dict) and char_ref.get("source_id"):
                    cand_sel["books"] = [b for b in cand_sel["books"] if b.get("source_id") != char_ref["source_id"]]
            if patch.get("books") is not None:
                if not isinstance(patch["books"], list):
                    fail("ST_DIRECTOR_SELECTION_INVALID", "世界书补丁需要列表。")
                for bpatch in patch["books"]:
                    if not isinstance(bpatch, dict) or not isinstance(bpatch.get("source_id"), str) or not bpatch["source_id"]:
                        fail("ST_DIRECTOR_SELECTION_INVALID", "世界书补丁每项需要 source_id。")
                    sid = bpatch["source_id"]
                    existing_idx = next(
                        (i for i, b in enumerate(cand_sel["books"]) if isinstance(b, dict) and b.get("source_id") == sid),
                        None,
                    )
                    if existing_idx is not None:
                        target_book = deepcopy(cand_sel["books"][existing_idx])
                        if bpatch.get("version") is not None:
                            target_book["version"] = bpatch["version"]
                    else:
                        src = (state.get("sources") or {}).get(sid)
                        if not src:
                            fail("ST_DIRECTOR_SOURCE_OUTSIDE_CATALOG", "导演候选引用了目录之外的世界书。")
                        ver = bpatch.get("version") or src["versions"][-1]["version"]
                        src_def = src.get("defaults") or {}
                        target_book = {"source_id": sid, "version": ver,
                                       "audience": bpatch.get("audience") or src_def.get("audience") or "public",
                                       "disable_recursion": bool(src_def.get("disable_recursion")),
                                       "record_ids": [], "entry_overrides": {}}
                    parsed, resolved = self.store.parsed(state, target_book, new_adoption=True)
                    target_book.update(resolved)
                    all_wb = [r for r in parsed.get("records", []) if r.get("record_type") == "worldbook_entry"]
                    valid_set = {r["record_id"] for r in all_wb}
                    prefix = "character_book/entries/" if parsed["kind"] == "character" else "worldbook/entries/"
                    def _norm_rid(raw_rid):
                        text_id = raw_rid if isinstance(raw_rid, str) else str(raw_rid)
                        if text_id in valid_set:
                            return text_id
                        cleaned = text_id.lstrip("/")
                        if cleaned.startswith("entries/"):
                            cand = ("character_book/" if parsed["kind"] == "character" else "worldbook/") + cleaned
                            if cand in valid_set:
                                return cand
                        cand2 = prefix + cleaned
                        if cand2 in valid_set:
                            return cand2
                        matches = [r["record_id"] for r in all_wb
                                   if str(r.get("uid")) == cleaned or str(r.get("source_key")) == cleaned]
                        if len(matches) == 1:
                            return matches[0]
                        return raw_rid
                    if "audience" in bpatch and bpatch["audience"] is not None:
                        if bpatch["audience"] not in ("author", "actor", "public"):
                            fail("ST_AUDIENCE_INVALID", "请选择作者、演员或公开知情层。")
                        target_book["audience"] = bpatch["audience"]
                    elif not target_book.get("audience"):
                        target_book["audience"] = "public"
                    if "disable_recursion" in bpatch and bpatch["disable_recursion"] is not None:
                        if not isinstance(bpatch["disable_recursion"], bool):
                            fail("ST_DIRECTOR_SELECTION_INVALID", "世界书 disable_recursion 需要布尔值。")
                        target_book["disable_recursion"] = bpatch["disable_recursion"]
                    cur_ids = list(target_book.get("record_ids") or [])
                    if "record_ids" in bpatch and bpatch["record_ids"] is not None:
                        if bpatch["record_ids"] == "auto":
                            cur_ids = [r["record_id"] for r in all_wb if not _is_record_disabled(r)]
                        elif isinstance(bpatch["record_ids"], list):
                            cur_ids = list(dict.fromkeys(_norm_rid(x) for x in bpatch["record_ids"]))
                        else:
                            fail("ST_DIRECTOR_SELECTION_INVALID", "record_ids格式无效。")
                    if "enable_records" in bpatch and bpatch["enable_records"] is not None:
                        if bpatch["enable_records"] == "auto":
                            for r in all_wb:
                                if not _is_record_disabled(r) and r["record_id"] not in cur_ids:
                                    cur_ids.append(r["record_id"])
                        elif isinstance(bpatch["enable_records"], list):
                            for raw_rid in bpatch["enable_records"]:
                                nid = _norm_rid(raw_rid)
                                if nid not in cur_ids:
                                    cur_ids.append(nid)
                        else:
                            fail("ST_DIRECTOR_SELECTION_INVALID", "enable_records需要列表。")
                    cur_overrides = dict(target_book.get("entry_overrides") or {})
                    if "disable_records" in bpatch and bpatch["disable_records"] is not None:
                        if not isinstance(bpatch["disable_records"], list):
                            fail("ST_DIRECTOR_SELECTION_INVALID", "disable_records需要列表。")
                        disabled_set = {_norm_rid(x) for x in bpatch["disable_records"]}
                        cur_ids = [x for x in cur_ids if x not in disabled_set]
                        for rid in disabled_set:
                            cur_overrides.pop(rid, None)
                    cur_id_set = set(cur_ids)
                    raw_entry_overrides = bpatch.get("entry_overrides")
                    if raw_entry_overrides is not None:
                        if isinstance(raw_entry_overrides, str):
                            try:
                                raw_entry_overrides = json.loads(raw_entry_overrides)
                            except (TypeError, ValueError) as exc:
                                fail("ST_DIRECTOR_SELECTION_INVALID", f"entry_overrides JSON 无效：{exc}")
                        if isinstance(raw_entry_overrides, list):
                            ov_pairs = []
                            for item in raw_entry_overrides:
                                if not isinstance(item, dict) or not item.get("record_id"):
                                    fail("ST_DIRECTOR_SELECTION_INVALID", "entry_overrides列表项需包含record_id。")
                                rid_val = item["record_id"]
                                ov_body = item.get("override") if isinstance(item.get("override"), dict) else {
                                    k: v for k, v in item.items() if k != "record_id"
                                }
                                ov_pairs.append((rid_val, ov_body))
                        elif isinstance(raw_entry_overrides, dict):
                            ov_pairs = list(raw_entry_overrides.items())
                        else:
                            fail("ST_DIRECTOR_SELECTION_INVALID", "entry_overrides需要对象或条目列表。")
                        for raw_rid, ov in ov_pairs:
                            nid = _norm_rid(raw_rid)
                            if nid not in cur_id_set:
                                continue
                            if ov is None:
                                cur_overrides.pop(nid, None)
                                continue
                            if not isinstance(ov, dict):
                                fail("ST_BOOK_OVERRIDE_INVALID", "条目覆盖需要对象格式。")
                            merged_ov = {**(cur_overrides.get(nid) or {}), **ov}
                            if "depth" in ov and "position" not in ov:
                                merged_ov["position"] = 4
                            cur_overrides[nid] = merged_ov
                    target_book["record_ids"] = cur_ids
                    target_book["entry_overrides"] = {k: v for k, v in cur_overrides.items() if k in cur_id_set}
                    if existing_idx is not None:
                        cand_sel["books"][existing_idx] = target_book
                    else:
                        cand_sel["books"].append(target_book)
        return cand_arr, cand_sel

    def _compute_candidate_diff(self, state, branch, candidate_arrangement, candidate_selection):
        diff = []
        curr_arr = branch.get("arrangement") or {}
        if candidate_arrangement is not None:
            cand_mode = candidate_arrangement.get("mode")
            if cand_mode != curr_arr.get("mode"):
                mode_name = "预设模式" if cand_mode == "preset" else "文游文风模式"
                diff.append({"kind": "mode", "label": f"切换编排模式：{mode_name}"})
            if cand_mode == "preset":
                cand_preset = candidate_arrangement.get("preset")
                curr_preset = curr_arr.get("preset")
                preset_labels = {}
                if isinstance(cand_preset, dict) and cand_preset.get("source_id"):
                    try:
                        parsed, resolved = self.store.parsed(state, cand_preset)
                        for rec in parsed.get("records", []):
                            if rec.get("identifier"):
                                preset_labels[rec["identifier"]] = rec.get("name") or rec["identifier"]
                        if cand_preset != curr_preset:
                            diff.append({"kind": "preset", "label": f"选用预设：{resolved.get('filename', cand_preset['source_id'])} v{resolved['version']}"})
                    except Exception:
                        if cand_preset != curr_preset:
                            diff.append({"kind": "preset", "label": "切换预设版本"})
                curr_enabled = list(curr_arr.get("enabled_prompt_ids") or []) if curr_arr.get("mode") == "preset" and curr_preset == cand_preset else []
                cand_enabled = list(candidate_arrangement.get("enabled_prompt_ids") or [])
                curr_set, cand_set = set(curr_enabled), set(cand_enabled)
                if curr_arr.get("mode") == "preset" and curr_preset == cand_preset:
                    for pid in cand_enabled:
                        if pid not in curr_set:
                            diff.append({"kind": "prompt_enable", "label": f"开启预设条目：{preset_labels.get(pid, pid)}"})
                    for pid in curr_enabled:
                        if pid not in cand_set:
                            diff.append({"kind": "prompt_disable", "label": f"关闭预设条目：{preset_labels.get(pid, pid)}"})
                elif cand_enabled:
                    diff.append({"kind": "prompt_enable", "label": f"启用 {len(cand_enabled)} 条预设条目"})
            elif cand_mode == "literary":
                pkg_names = {}
                try:
                    pkg_names = {item["id"]: item["name"] for item in self._style_catalog()}
                except Exception:
                    pass
                curr_pkgs = set(curr_arr.get("package_ids") or []) if curr_arr.get("mode") == "literary" else set()
                cand_pkgs = list(candidate_arrangement.get("package_ids") or [])
                cand_pkg_set = set(cand_pkgs)
                for pid in cand_pkgs:
                    if pid not in curr_pkgs:
                        diff.append({"kind": "package_add", "label": f"启用文风包：{pkg_names.get(pid, pid)}"})
                for pid in (curr_arr.get("package_ids") or []):
                    if pid not in cand_pkg_set and curr_arr.get("mode") == "literary":
                        diff.append({"kind": "package_remove", "label": f"取消文风包：{pkg_names.get(pid, pid)}"})
            if (candidate_arrangement.get("direction") or "") != (curr_arr.get("direction") or ""):
                text_val = (candidate_arrangement.get("direction") or "").strip()
                preview_txt = (text_val[:80] + "…") if len(text_val) > 80 else (text_val or "（清空）")
                diff.append({"kind": "direction", "label": f"更新导演方向：{preview_txt}"})
            if (candidate_arrangement.get("hard_rules") or "") != (curr_arr.get("hard_rules") or ""):
                text_val = (candidate_arrangement.get("hard_rules") or "").strip()
                preview_txt = (text_val[:80] + "…") if len(text_val) > 80 else (text_val or "（清空）")
                diff.append({"kind": "hard_rules", "label": f"更新分支硬规则：{preview_txt}"})
        if candidate_selection is not None:
            curr_sel = branch.get("selection") or {}
            aud_labels = {"author": "仅导演", "actor": "演员可见", "public": "公开"}
            pos_labels = {0: "角色前", 1: "角色后", 2: "作者注前", 3: "作者注后", 4: "按深度 @D", 5: "对话示例前", 6: "对话示例后"}
            role_labels = {"system": "系统", "user": "用户", "assistant": "演员"}
            if candidate_selection.get("context_messages") != curr_sel.get("context_messages"):
                diff.append({"kind": "context_messages", "label": f"前文携带条数：{curr_sel.get('context_messages', 12)} → {candidate_selection.get('context_messages')}"})
            if candidate_selection.get("chat") != curr_sel.get("chat"):
                diff.append({"kind": "chat", "label": "调整聊天记录接续范围"})
            if candidate_selection.get("character") != curr_sel.get("character"):
                diff.append({"kind": "character", "label": "更换选定角色卡"})
            if candidate_selection.get("memory") != curr_sel.get("memory"):
                diff.append({"kind": "memory", "label": "调整选定旧记忆页"})
            if candidate_selection.get("mapping") != curr_sel.get("mapping"):
                diff.append({"kind": "mapping", "label": "更新角色/用户名称与设定映射"})
            curr_books = {b["source_id"]: b for b in (curr_sel.get("books") or []) if isinstance(b, dict) and b.get("source_id")}
            cand_books = {b["source_id"]: b for b in (candidate_selection.get("books") or []) if isinstance(b, dict) and b.get("source_id")}
            def _book_meta(book):
                name = book.get("filename") or book.get("source_id")
                entry_names = {}
                try:
                    parsed, resolved = self.store.parsed(state, book)
                    name = resolved.get("filename") or name
                    for rec in parsed.get("records", []):
                        if rec.get("record_type") == "worldbook_entry":
                            entry_names[rec["record_id"]] = rec.get("comment") or rec.get("name") or rec["record_id"]
                except Exception:
                    pass
                return name, entry_names
            for sid, cbook in cand_books.items():
                book_name, entry_names = _book_meta(cbook)
                if sid not in curr_books:
                    aud = aud_labels.get(cbook.get("audience"), cbook.get("audience"))
                    diff.append({"kind": "book_mount", "label": f"挂载世界书「{book_name}」（{aud} · {len(cbook.get('record_ids') or [])} 条）"})
                    continue
                obook = curr_books[sid]
                if cbook.get("audience") != obook.get("audience"):
                    old_aud = aud_labels.get(obook.get("audience"), obook.get("audience"))
                    new_aud = aud_labels.get(cbook.get("audience"), cbook.get("audience"))
                    diff.append({"kind": "book_audience", "label": f"「{book_name}」知情层：{old_aud} → {new_aud}"})
                if bool(cbook.get("disable_recursion")) != bool(obook.get("disable_recursion")):
                    diff.append({"kind": "book_recursion", "label": f"「{book_name}」{'关闭全书递归' if cbook.get('disable_recursion') else '恢复全书递归'}"})
                old_ids = list(obook.get("record_ids") or [])
                new_ids = list(cbook.get("record_ids") or [])
                old_set, new_set = set(old_ids), set(new_ids)
                for rid in new_ids:
                    if rid not in old_set:
                        diff.append({"kind": "book_entry_enable", "label": f"「{book_name}」启用条目：{entry_names.get(rid, rid)}"})
                for rid in old_ids:
                    if rid not in new_set:
                        diff.append({"kind": "book_entry_disable", "label": f"「{book_name}」停用条目：{entry_names.get(rid, rid)}"})
                old_ovs = obook.get("entry_overrides") or {}
                new_ovs = cbook.get("entry_overrides") or {}
                for rid in sorted(set(old_ovs) | set(new_ovs)):
                    if rid not in new_set:
                        continue
                    o_ov, n_ov = old_ovs.get(rid) or {}, new_ovs.get(rid) or {}
                    if o_ov != n_ov:
                        parts = []
                        if "position" in n_ov and n_ov["position"] != o_ov.get("position"):
                            parts.append(f"位置 {pos_labels.get(n_ov['position'], n_ov['position'])}")
                        if "depth" in n_ov and n_ov["depth"] != o_ov.get("depth"):
                            parts.append(f"深度 @D{n_ov['depth']}")
                        if "role" in n_ov and n_ov["role"] != o_ov.get("role"):
                            parts.append(f"岗位 {role_labels.get(n_ov['role'], n_ov['role'])}")
                        if "order" in n_ov and n_ov["order"] != o_ov.get("order"):
                            parts.append(f"顺序 {n_ov['order']}")
                        if "prevent_recursion" in n_ov and n_ov["prevent_recursion"] != o_ov.get("prevent_recursion"):
                            parts.append(f"防递归 {'是' if n_ov['prevent_recursion'] else '否'}")
                        if "exclude_recursion" in n_ov and n_ov["exclude_recursion"] != o_ov.get("exclude_recursion"):
                            parts.append(f"不被递归 {'是' if n_ov['exclude_recursion'] else '否'}")
                        if not parts and o_ov and not n_ov:
                            parts.append("恢复来源默认设置")
                        detail = "，".join(parts) or "调整覆盖设置"
                        diff.append({"kind": "book_override", "label": f"「{book_name}」调整「{entry_names.get(rid, rid)}」：{detail}"})
            for sid, obook in curr_books.items():
                if sid not in cand_books:
                    book_name, _ = _book_meta(obook)
                    diff.append({"kind": "book_unmount", "label": f"移出世界书「{book_name}」"})
        return diff

    @staticmethod
    def _validate_director_sources(value, catalog):
        if value is None:
            return
        if not isinstance(value, dict):
            fail("ST_DIRECTOR_SELECTION_INVALID", "导演材料候选需要明确的selection对象。")
        allowed = {(row["source"]["source_id"], row["source"]["version"]) for row in catalog}
        refs = [value.get("chat"), value.get("character"), value.get("memory")]
        books = value.get("books", [])
        if not isinstance(books, list):
            fail("ST_DIRECTOR_SELECTION_INVALID", "导演书目录候选需要列表。")
        refs.extend(books)
        for ref in refs:
            if ref is not None and (not isinstance(ref, dict) or (ref.get("source_id"), ref.get("version")) not in allowed):
                fail("ST_DIRECTOR_SOURCE_OUTSIDE_CATALOG", "导演候选引用了本次目录之外的来源版本。")

    @staticmethod
    def _management(value, input_value):
        if value is None:
            return []
        if not isinstance(value, list):
            fail("ST_DIRECTOR_MANAGEMENT_INVALID", "管理建议需要有限入口列表。")
        allowed = {item["entry_id"] for item in (input_value.get("spirit_catalog") or {}).get("entries", [])}
        result = []
        for item in value:
            if (not isinstance(item, dict) or set(item) != {"entry_id", "reason"}
                    or item.get("entry_id") not in allowed or not isinstance(item.get("reason"), str)):
                fail("ST_DIRECTOR_MANAGEMENT_INVALID", "导演管理建议只能指向本次可用目录中的入口。")
            result.append(deepcopy(item))
        return result

    def _adapter(self, operation, model_override=None):
        actor = operation in ("send", "reroll")
        injected = self.actor_adapter if actor else self.director_adapter
        if injected is not None:
            return injected, {
                "provider": getattr(injected, "provider", "fake"),
                "provider_id": None,
                "model": getattr(injected, "model", None),
                "kind": getattr(injected, "provider", "fake"),
                "overridden": False,
                "injected": True,
            }
        if actor:
            with self.host.lock:
                adapter, info = adapter_from_config(
                    deepcopy(self.host.host_config),
                    secrets_lookup=self.host.secret_lookup,
                    purpose="beat",
                )
            kind = info.get("kind")
            if not isinstance(adapter, (OpenAICompatAdapter, GeminiAdapter)):
                fail("ST_NATIVE_PROVIDER_UNSUPPORTED", "小剧场原生多消息目前支持 OpenAI 兼容、Google Gemini 与 Vertex Gemini 连接。请在设置的叙述用途中选择该连接；此操作未发送模型请求。", 409,
                     provider_kind=kind)
            adapter = _native_clone(adapter)
            return adapter, {
                "provider": adapter.provider, "model": adapter.model, "kind": kind,
                "effective_role": (info.get("selection") or {}).get("effective_role", "beat"),
                "injected": False,
            }
        host_cfg = self._host_config_copy()
        secrets_lookup = getattr(self.host, "secret_lookup", None)
        adapter, model_info = resolve_director_adapter(
            host_cfg,
            secrets_lookup=secrets_lookup,
            model_override=model_override,
            fallback_purpose="director",
        )
        if model_info.get("kind") == "unavailable" or getattr(adapter, "provider", None) == "unavailable":
            fail("ST_DIRECTOR_NOT_CONFIGURED", "请先在设置配置导演、轻指导或叙述连接。", 409)
        return adapter, {**model_info, "injected": False}

    @staticmethod
    def _model_request(adapter, model_info, assembly, operation, request_id):
        native_params = assembly["parameters"]["wire"]
        system = assembly["messages"][0]["content"] if operation == "discuss" else ""
        user = assembly["messages"][1]["content"] if operation == "discuss" else ""
        req = ModelRequest(provider=getattr(adapter, "provider", "fake"), model=model_info.get("model"),
                           system=system, user=user, idempotency_key=request_id,
                           purpose="director_light" if operation == "discuss" else "beat",
                           max_output_tokens=native_params.get("max_tokens"),
                           # Small-theater chapters with heavy thinking can run long;
                           # give streaming turns a generous 15-minute ceiling.
                           timeout_ms=max(config.MODEL_TIMEOUT_MS, 900000))
        req.messages = [{"role": item["role"], "content": item["content"]} for item in assembly["messages"]]
        req.native_parameters = deepcopy(native_params)
        prepare_request(adapter, req)
        assembly["parameters"]["effective_max_output_tokens"] = req.max_output_tokens
        assembly["parameters"]["connection_message_options"] = {key: deepcopy(getattr(req, key)) for key in
            ("thinking", "reasoning_effort", "output_config") if getattr(req, key) is not None}
        return req

    def reroll(self, payload):
        """Branch from the latest model exchange and regenerate that user turn."""
        previous = self.store.replay("reroll", payload)
        if previous is not None:
            return previous[0]
        holder = {}
        def prepare(state):
            theater, parent = self.store.writable(state, payload)
            if self._memory(parent).get("status") in ("running", "rebuilding"):
                fail("ST_MEMORY_BUSY", "记忆正在整理；等这一页完成后再重 Roll。", 409)
            if self.store.has_active_job(theater, parent["branch_id"]):
                fail("ST_JOB_RUNNING", "这个分支还在等上一条请求，请先查询它的结果。", 409)
            if any(job.get("parent_branch_id") == parent["branch_id"]
                   and job.get("status") in ("queued", "running")
                   for job in theater["jobs"].values()):
                fail("ST_JOB_RUNNING", "这个分支已经有一次重 Roll 在等结果。", 409)
            messages = parent.get("messages") or []
            if len(messages) < 2:
                fail("ST_REROLL_NOT_AVAILABLE", "这个分支还没有可重 Roll 的模型回复。")
            assistant, user = messages[-1], messages[-2]
            reply_id = payload.get("reply_message_id")
            if not isinstance(reply_id, str) or not reply_id:
                fail("ST_REROLL_NOT_AVAILABLE", "请指定要重 Roll 的那条回复。")
            if (assistant.get("message_id") != reply_id or assistant.get("role") != "assistant"
                    or assistant.get("origin") != "model" or assistant.get("hidden")
                    or (assistant.get("source_ref") or {}).get("kind") != "model_result"):
                fail("ST_REROLL_NOT_AVAILABLE", "最后一条不是这个应用生成的模型回复；旧回复不能重 Roll，可以改用从消息分支。")
            if (user.get("role") != "user" or user.get("origin") != "user" or user.get("hidden")
                    or (user.get("source_ref") or {}).get("kind") != "user_input"
                    or not assistant.get("request_id")
                    or assistant.get("request_id") != user.get("request_id")):
                fail("ST_REROLL_NOT_AVAILABLE", "这条回复前面没有对应的你的输入，不能重 Roll。")
            user_text = user.get("text")
            if not isinstance(user_text, str) or not user_text.strip():
                fail("ST_REROLL_NOT_AVAILABLE", "这条回复前面没有可重发的输入。")
            request_id = payload["request_id"]
            child = self.store.fork_child(
                theater, parent, title="重 Roll · " + parent.get("title", ""),
                keep_before=len(messages) - 2, request_id=request_id, operation="reroll",
                replaced_message_id=assistant["message_id"], parent_revision=parent["revision"])
            restore_signposts_for_job(child, assistant.get("job_id") or assistant.get("request_id"))
            assembly = self._assemble(child, text=user_text, request_id=request_id)
            adapter, model_info = self._adapter("reroll")
            req = self._model_request(adapter, model_info, assembly, "reroll", request_id)
            baseline = self._baseline(child)
            mapping = (child.get("selection") or {}).get("mapping") or {}
            message = {"message_id": new_id("msg-"), "role": "user", "text": user_text,
                       "name": mapping.get("user_name", ""), "hidden": False, "origin": "user",
                       "request_id": request_id, "send_date": now(),
                       "source_ref": {"request_id": request_id, "kind": "user_input"}}
            child["messages"].append(message)
            child["revision"] += 1
            child["saved_at"] = now()
            scope = {"theater_id": theater["theater_id"], "branch_id": child["branch_id"],
                     "session_id": child["session_id"]}
            job = {"request_id": request_id, "operation": "reroll", "scope": deepcopy(scope),
                   "status": "queued", "created_at": now(), "base_revision": child["revision"],
                   "owner": self.instance_id, "assembly": assembly, "model": model_info,
                   "baseline_configuration": baseline, "input_message_id": message["message_id"],
                   "parent_branch_id": parent["branch_id"], "parent_revision": parent["revision"],
                   "replaced_message_id": assistant["message_id"],
                   "active_signpost_ids": list(assembly.get("active_signpost_ids") or []),
                   "actor_name": mapping.get("character_name", ""), "result": None, "candidate": None}
            theater["jobs"][request_id] = job
            holder.update(adapter=adapter, req=req, scope=deepcopy(scope), child=child, job=job,
                          memory=deepcopy(parent.get("memory")))
        def edit(state):
            theater, parent = self.store.writable(state, payload)
            if self._memory(parent).get("status") in ("running", "rebuilding") or parent.get("memory") != holder["memory"]:
                fail("ST_MEMORY_BUSY", "记忆在准备请求期间发生变化；请刷新后再重 Roll，本次未发送。", 409)
            if self.store.has_active_job(theater, parent["branch_id"]) or any(
                    job.get("parent_branch_id") == parent["branch_id"] and job.get("status") in ("queued", "running")
                    for job in theater["jobs"].values()):
                fail("ST_JOB_RUNNING", "这个分支已有请求在等结果，请先查询它。", 409)
            theater["branches"][holder["child"]["branch_id"]] = holder["child"]
            theater["jobs"][payload["request_id"]] = holder["job"]
            scope, job = holder["scope"], holder["job"]
            view = self.store.view(state, scope)
            view["job"] = self._job_dto(job)
            return view
        with self._worker_lock:
            try:
                prepare(self.store.read_scope(payload.get("scope"), receipts=True))
                if self._closing or getattr(self.host, "shutting_down", False):
                    fail("ST_SERVICE_CLOSING", "小剧场正在保存并退出；请重开后查询原请求，未接受新的模型调用。", 409)
                try:
                    result, created = self.store.transact("reroll", payload, edit, messages=False,
                        director=False, materials=False, sources=False)
                except Exception as exc:
                    if _storage_error(exc):
                        raise storage_failure(exc, stage="registration", registered=False, model_sent=False, result_saved=False) from exc
                    raise
            except HostError as exc:
                exc.extra.setdefault("registered", False)
                exc.extra.setdefault("model_sent", False)
                raise
            if created:
                thread = threading.Thread(target=self._run, args=(payload["request_id"], holder["scope"],
                                          holder["adapter"], holder["req"]), name="small-theater-reroll", daemon=True)
                self._workers.add(thread)
                self._active_requests[payload["request_id"]] = {"token": holder["req"].cancel_token,
                    "scope": holder["scope"], "thread": thread}
                try:
                    thread.start()
                except Exception:
                    self._workers.discard(thread)
                    self._active_requests.pop(payload["request_id"], None)
                    self._fail_queued_job(holder["job"], "排队请求未能启动；本次没有发送模型请求。")
        return result

    def submit(self, payload):
        operation = payload["operation"]
        previous = self.store.replay(operation, payload)
        if previous is not None:
            return previous[0]
        holder = {}
        try:
            raw_override = payload.get("model_override")
            model_override = None
            if operation == "discuss" and raw_override is not None:
                if (not isinstance(raw_override, dict)
                        or not isinstance(raw_override.get("provider_id"), str)
                        or not raw_override["provider_id"].strip()):
                    fail("ST_MODEL_OVERRIDE_INVALID", "导演模型切换参数需要包含 provider_id 的对象。")
                raw_model = raw_override.get("model")
                if raw_model is not None and not isinstance(raw_model, str):
                    fail("ST_MODEL_OVERRIDE_INVALID", "导演模型切换参数的 model 需要字符串或 null。")
                model_override = {
                    "provider_id": raw_override["provider_id"].strip(),
                    "model": (raw_model.strip() or None) if isinstance(raw_model, str) else None,
                }
            prepared = self.store.read_scope(payload.get("scope"), sources=operation == "discuss")
            theater, prepared_branch = self.store.writable(prepared, payload)
            if self._memory(prepared_branch).get("status") in ("running", "rebuilding"):
                fail("ST_MEMORY_BUSY", "记忆正在整理；等这一页完成后再发送。", 409)
            if self.store.has_active_job(theater, prepared_branch["branch_id"]):
                fail("ST_JOB_RUNNING", "这个分支还在等上一条请求，请先查询它的结果。", 409)
            text = _text(payload.get("text"), "输入", maximum=CHAT_MESSAGE_MAX)
            if not text.strip():
                fail("ST_INPUT_REQUIRED", "请先写下接戏内容或想和导演讨论的事。")
            adapter, model_info = self._adapter(operation, model_override=model_override)
            if operation == "send":
                assembly = self._assemble(prepared_branch, text=text, request_id=payload["request_id"])
                req = self._model_request(adapter, model_info, assembly, operation, payload["request_id"])
                cancel_token = req.cancel_token
            else:
                assembly = self._director_assembly(prepared, prepared_branch, text, theater=theater)
                req = None
                cancel_token = CancelToken()

            def edit(state):
                theater, branch = self.store.writable(state, payload)
                if self._memory(branch).get("status") in ("running", "rebuilding") or branch.get("memory") != prepared_branch.get("memory"):
                    fail("ST_MEMORY_BUSY", "记忆在准备请求期间发生变化；请刷新后再发送，本次未发送。", 409)
                if any(job["scope"]["branch_id"] == branch["branch_id"] and job["status"] in ("queued", "running")
                       for job in theater["jobs"].values()):
                    fail("ST_JOB_RUNNING", "这个分支还在等上一条请求，请先查询它的结果。", 409)
                message = {"message_id": new_id("msg-"), "role": "user", "text": text,
                           "name": ((branch.get("selection") or {}).get("mapping") or {}).get("user_name", ""),
                           "hidden": False, "origin": "user", "request_id": payload["request_id"],
                           "send_date": now(), "source_ref": {"request_id": payload["request_id"], "kind": "user_input"}}
                baseline = self._baseline(prepared_branch)
                target = branch["messages"] if operation == "send" else branch["director_messages"]
                target.append(message)
                branch["revision"] += 1
                branch["saved_at"] = now()
                job = {"request_id": payload["request_id"], "operation": operation, "scope": deepcopy(payload["scope"]),
                       "status": "queued", "created_at": now(), "base_revision": branch["revision"],
                       "owner": self.instance_id, "assembly": assembly, "model": model_info,
                       "baseline_configuration": baseline, "input_message_id": message["message_id"],
                       "actor_name": ((branch.get("selection") or {}).get("mapping") or {}).get("character_name", ""),
                       "result": None, "candidate": None}
                if operation == "send":
                    job["active_signpost_ids"] = list(assembly.get("active_signpost_ids") or [])
                if operation == "discuss":
                    job["context_brief"] = assembly.get("context_brief", "")
                    job["source_refs"] = deepcopy(assembly.get("sources", []))
                    job["model_override"] = deepcopy(model_override)
                    job["tool_traces"] = []
                theater["jobs"][payload["request_id"]] = job
                holder.update(
                    adapter=adapter, req=req, cancel_token=cancel_token,
                    model_info=model_info, assembly=assembly, baseline=baseline,
                    scope=deepcopy(payload["scope"]),
                )
                return {"ok": True, "scope": deepcopy(payload["scope"]), "revision": branch["revision"],
                        "user_message_id": message["message_id"], "message": deepcopy(message),
                        "job": self._job_dto(job)}

            # Admission and worker registration share the shutdown lock, closing
            # the gap between durable queuing and cancellation ownership.
            with self._worker_lock:
                if self._closing or getattr(self.host, "shutting_down", False):
                    fail("ST_SERVICE_CLOSING", "小剧场正在保存并退出；请重开后查询原请求，未接受新的模型调用。", 409)
                try:
                    result, created = self.store.transact(operation, payload, edit, messages="append",
                        director="append", materials=False, sources=False)
                except Exception as exc:
                    if _storage_error(exc):
                        raise storage_failure(exc, stage="registration", registered=False, model_sent=False, result_saved=False) from exc
                    raise
                if created:
                    thread = threading.Thread(
                        target=self._run,
                        args=(payload["request_id"], holder["scope"], holder["adapter"], holder["req"]),
                        kwargs={
                            "cancel_token": holder["cancel_token"],
                            "model_info": holder["model_info"],
                            "assembly": holder["assembly"],
                            "baseline": holder["baseline"],
                        },
                        name="small-theater-" + operation,
                        daemon=True,
                    )
                    self._workers.add(thread)
                    self._active_requests[payload["request_id"]] = {
                        "token": holder["cancel_token"],
                        "scope": holder["scope"],
                        "thread": thread,
                    }
                    try:
                        thread.start()
                    except Exception:
                        self._workers.discard(thread)
                        self._active_requests.pop(payload["request_id"], None)
                        self._fail_queued_job({"request_id": payload["request_id"], "scope": holder["scope"]},
                                              "排队请求未能启动；本次没有发送模型请求。")
        except HostError as exc:
            exc.extra.setdefault("registered", False)
            exc.extra.setdefault("model_sent", False)
            raise
        return result

    def shutdown(self, wait_s=None):
        """Cancel work, retry received results, and report any unsaved data."""
        with self._worker_lock:
            self._closing = True
            active = dict(self._active_requests)
        for request in active.values():
            request["token"].cancel()
        budget = config.SHUTDOWN_WRITE_WAIT_S if wait_s is None else max(0, float(wait_s))
        deadline = time.monotonic() + budget
        self._retry_pending(deadline=deadline)
        with self._pending_lock:
            received_unsaved = bool(self._pending_results or self._pending_memory)
        if received_unsaved:
            return self._shutdown_report({request_id: request for request_id, request in active.items()
                                          if request["thread"].is_alive()})
        with self._memory_lock:
            memory_threads = list(self._memory_threads)
        threads = [request["thread"] for request in active.values()] + memory_threads
        for thread in threads:
            if thread is not threading.current_thread():
                thread.join(timeout=max(0, deadline - time.monotonic()))
        self._retry_pending(deadline=deadline)
        remaining = {request_id: request for request_id, request in active.items() if request["thread"].is_alive()}
        with self._pending_lock:
            received_unsaved = bool(self._pending_results or self._pending_memory)
        if received_unsaved:
            return self._shutdown_report(remaining)
        for request_id, request in remaining.items():
            if time.monotonic() >= deadline:
                break
            try:
                with self.store.edit_scope(request["scope"], **self._job_options(request_id, detail=False)) as state:
                    theater, branch = self.store.branch(state, request["scope"], strict=False)
                    job = theater["jobs"].get(request_id)
                    if not job or job.get("owner") != self.instance_id or job["status"] not in ("queued", "running"):
                        continue
                    was_queued = job["status"] == "queued"
                    job.update(status="interrupted", completed_at=now(), shutdown_pending_result=True,
                               error={"code": "ST_SHUTDOWN_RESULT_PENDING",
                                      "detail": "退出时已请求取消，尚未保存最终返回；结果按已知发送状态保留，未自动重发。"},
                               delivery={"state": "not_sent" if was_queued else "outcome_unknown", "retry_safe": False})
                    branch["revision"] += 1
                    branch["saved_at"] = now()
                    branch["receipts"].append({"operation": job["operation"], "request_id": request_id,
                        "revision": branch["revision"], "status": "interrupted", "created_at": now(),
                        "assembly_stored": True, "result_stored": False, "shutdown_requested": True})
            except Exception:
                self.host.log.exception("sillytavern shutdown state remains unsaved request_id=%s", request_id)
        return self._shutdown_report(remaining)

    def _shutdown_report(self, remaining):
        with self._pending_lock:
            unsaved = list(self._pending_results)
            unsaved_memory = [entry["request_id"] for entry in self._pending_memory.values()]
        if unsaved or unsaved_memory:
            self.host.log.error("sillytavern shutdown has unsaved received results requests=%s memory=%s", unsaved, unsaved_memory)
        return {"ok": not (unsaved or unsaved_memory), "closing": True,
                "pending_request_ids": list(remaining), "unsaved_result_request_ids": unsaved,
                "unsaved_memory_request_ids": unsaved_memory, "automatic_retry": False,
                "detail": "仍有已收到但未保存的结果；请先保持程序打开并查询原请求。" if unsaved or unsaved_memory else None}

    def resume_after_shutdown(self):
        """Keep the original package available when unsaved results block exit."""
        with self._worker_lock:
            self._closing = False

    def retry_unsent(self, payload):
        """Put an unsent failed job back in the queue without adding a message."""
        scope = payload.get("scope")
        identity(payload.get("request_id"), "操作")
        request_id = identity(payload.get("source_request_id"), "请求")
        def edit(state):
            theater, branch = self.store.writable(state, payload)
            job = theater["jobs"].get(request_id)
            if job is None or job["scope"]["branch_id"] != branch["branch_id"]:
                fail("ST_REQUEST_NOT_FOUND", "这个分支没有该请求。", 404)
            if any(item["scope"]["branch_id"] == branch["branch_id"]
                   and item["status"] in ("queued", "running") and item["request_id"] != request_id
                   for item in theater["jobs"].values()):
                fail("ST_JOB_RUNNING", "这个分支还有请求在处理，请先等它结束。", 409)
            if job["status"] not in ("failed", "interrupted"):
                fail("ST_JOB_NOT_RETRYABLE", "只有失败或中断、且没有模型返回的请求可以重试。", 409)
            error = job.get("error") or {}
            if error.get("code") not in ("ST_JOB_START_FAILED", "ST_JOB_RESUME_FAILED",
                                         "ST_WORKER_LOST", "ST_RESULT_UNKNOWN", "ST_MODEL_FAILED",
                                         "ST_CANCELLED_BY_USER"):
                fail("ST_JOB_NOT_RETRYABLE", "这条请求已经进入模型或结果不明，不能安全重试。", 409)
            result = job.get("result") or {}
            if error.get("code") == "ST_MODEL_FAILED" and (result.get("error") or {}).get("kind") not in ("transport", "timeout"):
                fail("ST_JOB_NOT_RETRYABLE", "这条请求不是连接中断，不能直接重试。", 409)
            if isinstance(result.get("raw_text"), str) and result["raw_text"].strip():
                fail("ST_JOB_NOT_RETRYABLE", "这条请求已经有模型返回，不能重试。", 409)
            delivery = job.get("delivery") or {}
            if delivery.get("state") not in (None, "not_sent", "outcome_unknown"):
                fail("ST_JOB_NOT_RETRYABLE", "这条请求的发送状态不明，不能自动重试。", 409)
            job.update(status="queued", owner=None, result=None, delivery=None, error=None,
                       completed_at=None, partial=False, has_partial=False, partial_char_count=0,
                       retry_count=int(job.get("retry_count", 0)) + 1)
            branch["saved_at"] = now()
            return {"ok": True, "scope": deepcopy(scope), "revision": branch["revision"],
                    "job": self._job_dto(job)}
        return self.store.transact("retry_unsent", payload, edit)[0]

    @staticmethod
    def _memory_default():
        return {"pages": [], "last_message_count": 0, "status": "idle", "error": None,
                "updated_at": None, "interval": 2, "top_k": 10, "recent": 12}

    def _memory(self, branch):
        memory = branch.get("memory")
        if not isinstance(memory, dict):
            memory = self._memory_default()
        merged = {**self._memory_default(), **memory}
        if not isinstance(merged.get("pages"), list):
            merged["pages"] = []
        try:
            merged["interval"] = max(1, min(20, int(merged.get("interval", 2))))
        except (TypeError, ValueError):
            merged["interval"] = 2
        try:
            merged["top_k"] = max(1, min(50, int(merged.get("top_k", 10))))
        except (TypeError, ValueError):
            merged["top_k"] = 10
        return merged

    def _memory_slice(self, branch, manual):
        messages = branch.get("messages") or []
        memory = self._memory(branch)
        end = len(messages)
        # In this theater one beat is one message; interval is a message count.
        per_page = memory["interval"]
        start = int(memory.get("last_message_count") or 0)
        if start < 0 or start > end:
            start = 0
        if start >= end or end - start < per_page:
            return None
        page_end = min(end, start + per_page)
        return start, page_end, messages[start:page_end], memory["interval"]

    def _memory_failed(self, scope, request_id, reason):
        with self._pending_lock:
            if self._memory_key(scope) in self._deleted_memory_branches:
                return
        try:
            with self.store.edit_scope(scope, messages=False, director=False, materials=False, sources=False, jobs="none") as state:
                _theater, branch = self.store.branch(state, scope, strict=False)
                memory = self._memory(branch)
                memory.update(status="failed", error=str(reason or "memory_failed"),
                              updated_at=now(), last_request_id=request_id)
                branch["memory"] = memory
                branch["saved_at"] = now()
        except Exception:
            self.host.log.exception("sillytavern memory failure could not be saved request_id=%s", request_id)

    @staticmethod
    def _memory_key(scope):
        return ((scope or {}).get("theater_id"), (scope or {}).get("branch_id"))

    def _retry_pending(self, scope=None, *, deadline=None):
        key = self._memory_key(scope) if scope else None
        with self._pending_lock:
            requests = [request_id for request_id, entry in self._pending_results.items()
                        if key is None or self._memory_key(entry["scope"]) == key]
            memories = [entry_key for entry_key in self._pending_memory if key is None or entry_key == key]
        for request_id in requests:
            if deadline is not None and time.monotonic() >= deadline:
                break
            self._persist_received(request_id)
        for entry_key in memories:
            if deadline is not None and time.monotonic() >= deadline:
                break
            with self._memory_lock:
                if any(getattr(thread, "memory_key", None) == entry_key and thread.is_alive()
                       for thread in self._memory_threads):
                    continue
            self._persist_memory(entry_key, resume=True)

    def _persist_memory(self, key, *, resume=False):
        """Keep a generated memory page until its authority record commits."""
        branch = None
        continuation = None
        with self._pending_lock:
            pending = self._pending_memory.get(key)
            if pending is None:
                return True
            if key in self._deleted_memory_branches:
                self._pending_memory.pop(key, None)
                return True
            scope, request_id = pending["scope"], pending["request_id"]
            try:
                with self.store.edit_scope(scope, messages=False, director=False, materials=False,
                                           sources=False, jobs="none") as state:
                    theater = state["theaters"].get(scope["theater_id"])
                    if theater and any(item.get("branch_id") == scope["branch_id"]
                                       for item in theater.get("deleted_branches", [])):
                        self._deleted_memory_branches.add(key)
                        self._pending_memory.pop(key, None)
                        return True
                    _theater, branch = self.store.branch(state, scope, strict=False)
                    memory = self._memory(branch)
                    if memory.get("last_request_id") != request_id:
                        fail("ST_MEMORY_SAVE_SCOPE", "已收到记忆页的整理任务已变化；原页仍保留，请先查询原任务。", 409)
                    message_ids = pending["page"]["message_ids"]
                    duplicate = next((page for page in memory["pages"] if page.get("message_ids") == message_ids), None)
                    if duplicate is None:
                        memory["pages"].append(deepcopy(pending["page"]))
                    memory["last_message_count"] = max(int(memory.get("last_message_count") or 0), pending["end"])
                    continuation = pending.get("continuation")
                    incomplete = continuation is not None and pending["end"] < len(continuation["messages"])
                    memory.update(status="failed" if incomplete and self._closing else "rebuilding" if incomplete else "ready",
                                  error="memory_rebuild_interrupted" if incomplete and self._closing else None,
                                  updated_at=now())
                    if continuation is not None:
                        per_page, total = continuation["per_page"], len(continuation["messages"])
                        memory["progress"] = {"done": (pending["end"] + per_page - 1) // per_page,
                                              "total": max(1, (total + per_page - 1) // per_page)}
                    branch["memory"] = memory
                    branch["saved_at"] = now()
            except Exception as exc:
                pending["error"] = {"code": "ST_MEMORY_SAVE_PENDING",
                    "detail": "已收到记忆页，但保存尚未完成；刷新会重试保存同一页，不会重复整理。请先保持程序打开。"}
                self.host.log.exception("sillytavern received memory page remains unsaved request_id=%s", request_id)
                return False
            self._pending_memory.pop(key, None)
        if not self._closing and (continuation is None or pending["end"] >= len(continuation["messages"])):
            self._sync_memory_index(branch, request_id)
        if resume and continuation is not None and pending["end"] < len(continuation["messages"]) and not self._closing:
            self._start_rebuild(scope, request_id, continuation=continuation)
        return True

    def _memory_worker(self, scope, request_id, manual):
        key = self._memory_key(scope)
        try:
            with self.store.edit_scope(scope, director=False, materials=False, sources=False, jobs="none") as state:
                _theater, branch = self.store.branch(state, scope, strict=False)
                memory = self._memory(branch)
                if memory.get("status") in ("running", "rebuilding") or memory.get("last_request_id") == request_id:
                    return
                selected = self._memory_slice(branch, manual)
                if selected is None:
                    return
                start, end, messages, interval = selected
                memory.update(status="running", error=None, updated_at=now(), last_request_id=request_id)
                branch["memory"] = memory
                branch["saved_at"] = now()
            result = summarise_pages(self.host, messages, existing_pages=memory.get("pages") or [],
                                     interval=interval, request_id="st-memory-" + str(request_id),
                                     adapter=self.memory_adapter)
            if not result.get("ok"):
                self._memory_failed(scope, request_id, result.get("reason"))
                return
            page = result.get("page") or {}
            title = str(page.get("title") or "记忆").strip()[:80]
            text = str(page.get("text") or "").strip()
            if not text:
                self._memory_failed(scope, request_id, "empty_summary")
                return
            entry = {"scope": deepcopy(scope), "request_id": request_id, "end": end, "error": None,
                     "page": {"page_id": new_id("mp-"), "title": title, "text": text,
                              "message_ids": [item.get("message_id") for item in messages if item.get("message_id")],
                              "message_start": start, "message_end": end, "created_at": now(),
                              "status": "ready", "request_id": request_id}}
            with self._pending_lock:
                if key in self._deleted_memory_branches:
                    return
                self._pending_memory[key] = entry
            self._persist_memory(key)
        except Exception:
            self.host.log.exception("sillytavern memory worker failed request_id=%s", request_id)
            self._memory_failed(scope, request_id, "memory_worker_failed")
        finally:
            with self._memory_lock:
                self._memory_threads.discard(threading.current_thread())

    def _sync_memory_index(self, branch, request_id=None):
        try:
            pages = self._memory(branch).get("pages") or []
            entries = [{"id": item["page_id"], "text": item["title"] + "\n" + item["text"],
                        "kind": "memory_page",
                        "meta": {"message_start": item.get("message_start"),
                                 "message_end": item.get("message_end")}}
                       for item in pages if item.get("status") == "ready"]
            BranchMemory(self.store.root, branch.get("theater_id") or "unknown",
                         branch["branch_id"]).sync(self.host, entries)
        except Exception:
            self.host.log.exception("sillytavern memory indexing failed request_id=%s", request_id)

    def edit_memory_page(self, payload):
        scope = payload.get("scope")
        page_id = payload.get("page_id")
        title = payload.get("title")
        text = payload.get("text")
        if not isinstance(page_id, str) or not page_id:
            fail("ST_MEMORY_PAGE_REQUIRED", "请选择要编辑的记忆页。")
        if not isinstance(title, str) or not title.strip() or len(title) > 160:
            fail("ST_MEMORY_TITLE", "记忆标题需要 1–160 字。")
        if not isinstance(text, str) or not text.strip() or len(text) > 8000:
            fail("ST_MEMORY_TEXT", "记忆正文需要 1–8000 字。")
        with self.store.edit_scope(scope, messages=False, director=False, materials=False, sources=False) as state:
            _theater, branch = self.store.branch(state, scope, strict=False)
            memory = self._memory(branch)
            page = next((item for item in memory["pages"] if item.get("page_id") == page_id), None)
            if page is None:
                fail("ST_MEMORY_PAGE_NOT_FOUND", "找不到这条记忆页。", 404)
            page.update(title=title.strip(), text=text.strip(), updated_at=now(),
                        edited=True)
            memory["updated_at"] = now()
            branch["memory"] = memory
            branch["saved_at"] = now()
            view = self.store.view(state, scope)
        self._sync_memory_index(branch, payload.get("request_id"))
        return view

    def delete_memory_page(self, payload):
        scope = payload.get("scope")
        page_id = payload.get("page_id")
        if not isinstance(page_id, str) or not page_id:
            fail("ST_MEMORY_PAGE_REQUIRED", "请选择要删除的记忆页。")
        with self.store.edit_scope(scope, messages=False, director=False, materials=False, sources=False) as state:
            _theater, branch = self.store.branch(state, scope, strict=False)
            memory = self._memory(branch)
            page = next((item for item in memory["pages"] if item.get("page_id") == page_id), None)
            if page is None:
                fail("ST_MEMORY_PAGE_NOT_FOUND", "找不到这条记忆页。", 404)
            memory["pages"] = [item for item in memory["pages"] if item.get("page_id") != page_id]
            memory["last_message_count"] = max(
                [int(item.get("message_end") or 0) for item in memory["pages"]] or [0])
            memory["updated_at"] = now()
            branch["memory"] = memory
            branch["saved_at"] = now()
            view = self.store.view(state, scope)
        try:
            BranchMemory(self.store.root, branch.get("theater_id") or "unknown",
                         branch["branch_id"]).forget([page_id])
            self._sync_memory_index(branch, payload.get("request_id"))
        except Exception:
            self.host.log.exception("sillytavern memory delete index failed page_id=%s", page_id)
        return view

    def rebuild_memory(self, payload):
        scope = payload.get("scope")
        request_id = identity(payload.get("request_id"), "操作")
        self.store.branch(self.store.read_scope(scope, messages=False, director=False, materials=False, sources=False, jobs="none"), scope)
        self._start_rebuild(scope, request_id)
        return self.store.get_view(payload)

    def _start_rebuild(self, scope, request_id, *, continuation=None):
        key = self._memory_key(scope)
        with self._pending_lock:
            if key in self._deleted_memory_branches:
                return False
        with self._memory_lock:
            self._memory_threads = {thread for thread in self._memory_threads if thread.is_alive()}
            if any(getattr(thread, "memory_key", None) == key for thread in self._memory_threads):
                return False
            if self._closing:
                return False
            thread = threading.Thread(target=self._rebuild_memory_worker,
                                      args=(deepcopy(scope), request_id, continuation),
                                      name="small-theater-memory-rebuild", daemon=True)
            thread.memory_key = key
            self._memory_threads.add(thread)
            thread.start()
            return True

    def _rebuild_memory_worker(self, scope, request_id, continuation=None):
        key = self._memory_key(scope)
        try:
            if continuation is None:
                with self.store.edit_scope(scope, director=False, materials=False, sources=False, jobs="none") as state:
                    _theater, branch = self.store.branch(state, scope, strict=False)
                    messages = branch.get("messages") or []
                    memory = self._memory(branch)
                    if memory.get("status") in ("running", "rebuilding") or memory.get("last_request_id") == request_id:
                        return
                    memory.update(status="rebuilding" if messages else "ready", error=None, pages=[], last_message_count=0,
                                  updated_at=now(), progress={"done": 0,
                                  "total": max(1, (len(messages) + memory["interval"] - 1) // memory["interval"])},
                                  last_request_id=request_id)
                    branch["memory"] = memory
                    branch["saved_at"] = now()
                per_page, begin = memory["interval"], 0
            else:
                messages, per_page, begin = continuation["messages"], continuation["per_page"], continuation["next"]
            total = len(messages)
            for start in range(begin, total, per_page):
                with self._pending_lock:
                    if key in self._deleted_memory_branches:
                        return
                if self._closing:
                    self._memory_failed(scope, request_id, "memory_rebuild_interrupted")
                    return
                end = min(total, start + per_page)
                chunk = messages[start:end]
                result = summarise_pages(self.host, chunk, existing_pages=[], interval=per_page,
                                         request_id="st-memory-rebuild-" + str(request_id) + "-" + str(start),
                                         adapter=self.memory_adapter)
                if not result.get("ok"):
                    self._memory_failed(scope, request_id, result.get("reason"))
                    return
                page = result.get("page") or {}
                title = str(page.get("title") or "记忆").strip()[:80]
                text = str(page.get("text") or "").strip()
                if not text:
                    self._memory_failed(scope, request_id, "empty_summary")
                    return
                with self._pending_lock:
                    if key in self._deleted_memory_branches:
                        return
                    self._pending_memory[key] = {"scope": deepcopy(scope), "request_id": request_id,
                        "end": end, "error": None,
                        "continuation": {"messages": messages, "per_page": per_page, "next": end},
                        "page": {"page_id": new_id("mp-"), "title": title, "text": text,
                                 "message_ids": [item.get("message_id") for item in chunk if item.get("message_id")],
                                 "message_start": start, "message_end": end, "created_at": now(),
                                 "status": "ready", "request_id": request_id}}
                if not self._persist_memory(key):
                    return
            if not messages:
                self._sync_memory_index(branch, request_id)
        except Exception:
            self.host.log.exception("sillytavern memory rebuild failed request_id=%s", request_id)
            self._memory_failed(scope, request_id, "memory_rebuild_failed")
        finally:
            with self._memory_lock:
                self._memory_threads.discard(threading.current_thread())

    def _reap_orphan_running(self, job):
        """A running job without a worker cannot ever advance; close it honestly."""
        if not isinstance(job, dict) or job.get("status") != "running":
            return
        request_id = job.get("request_id")
        with self._pending_lock:
            if request_id in self._pending_results:
                return
        with self._worker_lock:
            active = self._active_requests.get(request_id)
            if active and active["thread"].is_alive():
                return
            self._active_requests.pop(request_id, None)
        try:
            with self.store.edit_scope(job["scope"], **self._job_options(request_id, detail=False)) as state:
                theater, branch = self.store.branch(state, job["scope"], strict=False)
                current = theater["jobs"].get(request_id)
                if current is None or current["status"] != "running":
                    return
                current.update(status="interrupted", completed_at=now(),
                               error={"code": "ST_WORKER_LOST",
                                      "detail": "发送线程已丢失；模型结果未知，没有自动重发。"},
                               delivery={"state": "outcome_unknown", "retry_safe": False})
                branch["revision"] += 1
                branch["saved_at"] = now()
                branch["receipts"].append({"operation": current["operation"],
                    "request_id": request_id, "revision": branch["revision"],
                    "status": "interrupted", "created_at": now(),
                    "result_stored": False, "assembly_stored": True,
                    "candidate_applied": False})
        except Exception:
            self.host.log.exception("sillytavern orphaned running job could not be closed request_id=%s",
                                    request_id)

    def _start_memory(self, scope, request_id, *, manual=False):
        key = (scope.get("theater_id"), scope.get("branch_id"))
        with self._pending_lock:
            if key in self._pending_memory or key in self._deleted_memory_branches:
                return False
        with self._memory_lock:
            if self._closing:
                return False
            self._memory_threads = {thread for thread in self._memory_threads if thread.is_alive()}
            if any(getattr(thread, "memory_key", None) == key for thread in self._memory_threads):
                return False
            thread = threading.Thread(target=self._memory_worker,
                                      args=(deepcopy(scope), request_id, manual),
                                      name="small-theater-memory", daemon=True)
            thread.memory_key = key
            self._memory_threads.add(thread)
            thread.start()
            return True

    def extract_memory(self, payload):
        scope = payload.get("scope")
        request_id = identity(payload.get("request_id"), "操作")
        self.store.branch(self.store.read_scope(scope, messages=False, director=False, materials=False, sources=False, jobs="none"), scope)
        self._start_memory(scope, request_id, manual=True)
        return self.store.get_view(payload)

    def set_memory_config(self, payload):
        scope = payload.get("scope")
        interval = payload.get("interval")
        if type(interval) is not int or not 1 <= interval <= 20:
            fail("ST_MEMORY_INTERVAL", "记忆整理间隔需要是 1 到 20 条正文。")
        with self.store.edit_scope(scope, messages=False, director=False, materials=False, sources=False) as state:
            _theater, branch = self.store.branch(state, scope, strict=False)
            memory = self._memory(branch)
            memory["interval"] = interval
            memory["updated_at"] = now()
            branch["memory"] = memory
            branch["saved_at"] = now()
            return self.store.view(state, scope)

    def _assembly_memory_pages(self, branch, text):
        memory = self._memory(branch)
        pages = [page for page in (memory.get("pages") or []) if page.get("status") == "ready"]
        if not pages:
            return []
        query = "\n".join([str(text or "")] + [str(item.get("text") or "") for item in (branch.get("messages") or [])[-2:]])
        selected = []
        try:
            result = BranchMemory(self.store.root, branch.get("theater_id") or "unknown",
                                  branch["branch_id"]).search(self.host, query, top_k=memory["top_k"])
            by_id = {page["page_id"]: page for page in pages}
            selected = [by_id[item["id"]] for item in result.get("items", []) if item.get("id") in by_id]
        except Exception:
            self.host.log.exception("sillytavern memory retrieval failed branch_id=%s", branch.get("branch_id"))
        if not selected:
            selected = pages[-min(3, len(pages)):]
        return selected

    def cancel_request(self, payload):
        scope = payload.get("scope")
        request_id = identity(payload.get("request_id"), "请求")
        state = self.store.read_scope(scope, **self._job_options(request_id, detail=False))
        theater, branch = self.store.branch(state, scope, strict=False)
        job = theater["jobs"].get(request_id)
        if job is None or job["scope"]["branch_id"] != branch["branch_id"]:
            fail("ST_REQUEST_NOT_FOUND", "这个小剧场分支没有该请求。", 404)
        if scope["session_id"] not in (job["scope"]["session_id"], branch.get("session_id")):
            fail("ST_STALE_SESSION", "请用请求的原会话或当前打开会话取消。", 409)
        if job["status"] not in ("queued", "running"):
            return {"ok": True, "scope": deepcopy(job["scope"]), "request_id": request_id,
                    "cancelled": False, "already_finished": True, "job": self._job_dto(job), "live_stream": None}
        thread = None
        stream_snapshot = None
        with self._worker_lock:
            active = self._active_requests.get(request_id)
            if active:
                with self._pending_lock:
                    self._cancelled_requests.add(request_id)
                    stream_snapshot = deepcopy(self._live_streams.get(request_id))
                active["token"].cancel()
                thread = active.get("thread")
        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=0.5)
        if thread is None:
            with self.store.edit_scope(scope, **self._job_options(request_id, detail=False)) as wstate:
                wtheater, wbranch = self.store.branch(wstate, scope, strict=False)
                wjob = wtheater["jobs"].get(request_id)
                if wjob and wjob["status"] == "queued":
                    wjob.update(
                        status="interrupted", completed_at=now(),
                        error={"code": "ST_CANCELLED_BY_USER", "detail": "已取消排队请求；没有发送给模型。"},
                        delivery={"state": "not_sent", "retry_safe": False},
                    )
                    wbranch["revision"] += 1
                    wbranch["saved_at"] = now()
                    wbranch["receipts"].append({
                        "operation": wjob["operation"], "request_id": request_id,
                        "revision": wbranch["revision"], "status": "interrupted",
                        "created_at": now(), "result_stored": False, "assembly_stored": True,
                        "candidate_applied": False, "user_cancelled": True,
                    })
            self._reap_orphan_running(job)
        state = self.store.read_scope(scope, **self._job_options(request_id, detail=True))
        theater, branch = self.store.branch(state, scope, strict=False)
        job = theater["jobs"][request_id]
        if job["status"] in ("succeeded", "completed"):
            return {"ok": True, "scope": deepcopy(job["scope"]), "request_id": request_id,
                    "cancelled": False, "already_finished": True, "revision": branch["revision"],
                    "job": self._job_dto(job), "live_stream": None}
        with self._pending_lock:
            live_stream = deepcopy(self._live_streams.get(request_id)) or stream_snapshot
        allow_partial = job.get("operation") != "discuss"
        raw_text = (job.get("result") or {}).get("raw_text") or ""
        partial_chars = int(job.get("partial_char_count") or len(raw_text.strip()) or ((live_stream or {}).get("char_count") or 0)) if allow_partial else 0
        has_partial = allow_partial and bool(job.get("has_partial") or raw_text.strip() or partial_chars > 0)
        job_dto = self._job_dto(job)
        if job["status"] == "running" and live_stream:
            job_dto["live_stream"] = live_stream
        return {
            "ok": True,
            "scope": deepcopy(job["scope"]),
            "request_id": request_id,
            "cancelled": True,
            "job": job_dto,
            "revision": branch["revision"],
            "live_stream": live_stream,
            "partial": has_partial,
            "has_partial": has_partial,
            "partial_char_count": partial_chars,
        }

    def accept_partial(self, payload):
        """Accept already-streamed text when the terminal event never arrived."""
        scope = payload.get("scope")
        request_id = identity(payload.get("request_id"), "请求")
        with self.store.edit_scope(scope, job_ids=(request_id,), jobs="none", messages="append", director=False, memory=False, materials=False, sources=False) as state:
            theater, branch = self.store.branch(state, scope, strict=False)
            job = theater["jobs"].get(request_id)
            if job is None or job["scope"]["branch_id"] != branch["branch_id"]:
                fail("ST_REQUEST_NOT_FOUND", "这个分支没有该请求。", 404)
            if job.get("operation") == "discuss":
                fail("ST_JOB_NOT_PARTIAL", "导演讨论的半截 JSON 回复不能直接保存为剧场正文；请重试或重新向导演提问。", 409)
            if job["status"] not in ("failed", "interrupted"):
                fail("ST_JOB_NOT_PARTIAL", "只有失败或中断的请求可以保存部分回复。", 409)
            raw = (job.get("result") or {}).get("raw_text")
            if not isinstance(raw, str) or not raw.strip():
                fail("ST_PARTIAL_EMPTY", "这次请求没有可保存的部分回复。", 409)
            if self.store.has_reply(scope, request_id, kind="actor"):
                fail("ST_PARTIAL_ALREADY_SAVED", "这次回复已经保存过了。", 409)
            message = {"message_id": new_id("msg-"), "role": "assistant", "text": raw,
                       "name": job.get("actor_name", ""), "hidden": False, "origin": "model",
                       "request_id": request_id, "job_id": request_id, "send_date": now(), "partial": True,
                       "source_ref": {"request_id": request_id, "kind": "model_partial"}}
            branch["messages"].append(message)
            consumed_signpost_ids = consume_signposts_for_job(
                branch, request_id, job.get("active_signpost_ids") or []
            )
            branch["revision"] += 1
            branch["saved_at"] = now()
            job["status"] = "succeeded"
            job["partial"] = True
            job["partial_accepted"] = True
            job["error"] = None
            job["result"]["status"] = "ok_partial"
            job["delivery"] = {"schema": "model-delivery/1", "state": "completed_partial",
                               "evidence": "partial_stream_accepted", "retry_safe": False,
                               "usage_complete": False, "usage_observed_keys": []}
            job["completed_at"] = now()
            job["result_revision"] = branch["revision"]
            branch["receipts"].append({"operation": job["operation"], "request_id": request_id,
                "job_id": request_id, "consumed_signpost_ids": consumed_signpost_ids,
                "revision": branch["revision"], "status": "succeeded_partial",
                "created_at": now(), "result_stored": True, "assembly_stored": True,
                "candidate_applied": False, "partial": True})
            view = self.store.view(state, scope)
        with self._pending_lock:
            self._pending_results.pop(request_id, None)
            self._cancelled_requests.discard(request_id)
            self._live_streams.pop(request_id, None)
        return view

    def _fail_queued_job(self, job, detail, *, code="ST_JOB_START_FAILED"):
        """A queued job that cannot get a worker must not look active forever."""
        try:
            with self.store.edit_scope(job["scope"], **self._job_options(job["request_id"], detail=False)) as state:
                theater, branch = self.store.branch(state, job["scope"], strict=False)
                current = theater["jobs"].get(job["request_id"])
                if current is None or current["status"] != "queued":
                    return
                current.update(status="failed", completed_at=now(),
                               error={"code": code, "detail": detail},
                               delivery={"state": "not_sent", "retry_safe": False})
                branch["revision"] += 1
                branch["saved_at"] = now()
                branch["receipts"].append({"operation": current["operation"],
                    "request_id": current["request_id"], "revision": branch["revision"],
                    "status": "failed", "created_at": now(), "result_stored": False,
                    "assembly_stored": True, "candidate_applied": False})
        except Exception:
            self.host.log.exception("sillytavern queued job failure could not be saved request_id=%s",
                                    job.get("request_id"))

    def _resume_queued(self, job):
        """Restart a queued job whose worker thread disappeared.

        A queued job has not sent a model request yet, so resuming it is safe.
        The frozen assembly is reused; a new adapter/request is built from the
        current configuration because the original holder died with the thread.
        """
        if not isinstance(job, dict) or job.get("status") != "queued":
            return
        request_id = job.get("request_id")
        if not isinstance(request_id, str) or not request_id:
            return
        with self._worker_lock:
            if self._closing or getattr(self.host, "shutting_down", False):
                return
            active = self._active_requests.get(request_id)
            if active and active["thread"].is_alive():
                return
            self._active_requests.pop(request_id, None)
            try:
                if "assembly" not in job:
                    job = self.store.get_job(job["scope"], request_id, detail=True)
                    if not job or job.get("status") != "queued":
                        return
                adapter, model_info = self._adapter(job["operation"], model_override=job.get("model_override"))
                if job["operation"] == "discuss":
                    req = None
                    cancel_token = CancelToken()
                    assembly = deepcopy(job["assembly"])
                    baseline = deepcopy(job.get("baseline_configuration"))
                else:
                    req = self._model_request(adapter, model_info, deepcopy(job["assembly"]),
                                              job["operation"], request_id)
                    cancel_token = req.cancel_token
                    assembly = None
                    baseline = None
            except Exception as exc:
                if _storage_error(exc):
                    with self._pending_lock:
                        self._start_errors[request_id] = {"code": "ST_STORAGE_IO",
                            "detail": "请求已登记，恢复资料暂未读取；没有调用模型，查询原请求会继续。"}
                    return
                detail = exc.detail if isinstance(exc, HostError) else type(exc).__name__
                self._fail_queued_job(job, "排队请求未能恢复：" + detail + "；本次没有发送模型请求。")
                return
            try:
                with self.store.edit_scope(job["scope"], **self._job_options(request_id, detail=False)) as state:
                    theater, _branch = self.store.branch(state, job["scope"], strict=False)
                    current = theater["jobs"].get(request_id)
                    if current is None or current["status"] != "queued":
                        return
                    current["owner"] = self.instance_id
                    current["model"] = deepcopy(model_info)
            except Exception as exc:
                self.host.log.exception("sillytavern queued job could not be adopted request_id=%s", request_id)
                if _storage_error(exc):
                    with self._pending_lock:
                        self._start_errors[request_id] = {"code": "ST_STORAGE_IO",
                            "detail": "请求已登记，领取任务暂未保存；没有调用模型，查询原请求会继续。"}
                else:
                    self._fail_queued_job(job, "排队请求未能恢复；本次没有发送模型请求。")
                return
            thread = threading.Thread(
                target=self._run,
                args=(request_id, job["scope"], adapter, req),
                kwargs={
                    "cancel_token": cancel_token,
                    "model_info": model_info,
                    "assembly": assembly,
                    "baseline": baseline,
                },
                name="small-theater-resume-" + str(job.get("operation") or ""),
                daemon=True,
            )
            self._workers.add(thread)
            self._active_requests[request_id] = {"token": cancel_token,
                "scope": deepcopy(job["scope"]), "thread": thread}
            try:
                thread.start()
            except Exception:
                self._workers.discard(thread)
                self._active_requests.pop(request_id, None)
                self.host.log.exception("sillytavern queued job thread could not start request_id=%s", request_id)
                self._fail_queued_job(job, "排队请求未能启动；本次没有发送模型请求。")

    def _persist_received(self, request_id):
        """Commit the already received result and its prose together, once."""
        start_memory = False
        with self._pending_lock:
            pending = self._pending_results.get(request_id)
            if pending is None:
                return True
            scope, frozen_result = pending["scope"], pending["result"]
            try:
                with self.store.edit_scope(scope, job_ids=(request_id,), jobs="none",
                        job_details=pending["operation"] == "discuss", messages="append", director="append",
                        memory=False, materials=False, sources=pending["operation"] == "discuss") as state:
                    theater, branch = self.store.branch(state, scope, strict=False)
                    job = theater["jobs"].get(request_id)
                    if not job or job.get("owner") != self.instance_id:
                        fail("ST_RESULT_SAVE_SCOPE", "已收到结果的原请求暂时无法对应；结果仍保留，未重新调用模型。", 409)
                    if job["status"] not in ("running", "interrupted") or (
                            job["status"] == "interrupted" and not job.get("shutdown_pending_result")):
                        if job.get("result_revision") is not None:
                            self._pending_results.pop(request_id, None)
                            return True
                        fail("ST_RESULT_SAVE_SCOPE", "原请求状态已变化；已收到结果仍保留，未重新调用模型。", 409)
                    job.pop("shutdown_pending_result", None)
                    job.pop("error", None)
                    job["result"] = frozen_result
                    job["delivery"] = deepcopy(frozen_result.get("delivery"))
                    job["completed_at"] = now()
                    tool_traces = deepcopy(frozen_result.get("tool_traces") or [])
                    if job["operation"] == "discuss":
                        job["tool_traces"] = deepcopy(tool_traces)
                    actual_model = frozen_result.get("model") or (job.get("model") or {}).get("model")
                    if job["operation"] == "discuss" and isinstance(job.get("model"), dict) and frozen_result.get("model"):
                        job["model"] = {**job["model"], "model": frozen_result["model"]}
                    raw_reply = frozen_result.get("reply_text")
                    raw = (raw_reply if isinstance(raw_reply, str) and raw_reply.strip()
                           else frozen_result.get("raw_text"))
                    success = frozen_result.get("status") == "ok" and isinstance(raw, str) and bool(raw.strip())
                    reply, candidate, candidate_selection, management, candidate_diff = raw, None, None, [], []
                    if success and job["operation"] == "discuss":
                        proposal = frozen_result.get("proposal")
                        has_tool_proposal = isinstance(proposal, dict) and (
                            proposal.get("candidate") is not None
                            or proposal.get("candidate_selection") is not None
                            or bool(proposal.get("management"))
                        )
                        if has_tool_proposal:
                            reply = raw
                            candidate = deepcopy(proposal.get("candidate"))
                            candidate_selection = deepcopy(proposal.get("candidate_selection"))
                            candidate_diff = deepcopy(proposal.get("candidate_diff") or [])
                            management = deepcopy(proposal.get("management") or [])
                            snapshot = proposal.get("candidate_snapshot")
                            if snapshot is not None:
                                job["candidate_snapshot"] = deepcopy(snapshot)
                            job["candidate_diff"] = deepcopy(candidate_diff)
                            job["candidate_preview"] = {
                                "arrangement": candidate,
                                "selection": candidate_selection,
                                "management": management,
                                "candidate_diff": candidate_diff,
                                "source_refs": (snapshot or {}).get("source_refs", []),
                                "unsupported": (snapshot or {}).get("unsupported", []),
                            }
                        else:
                            decoded = None
                            if not tool_traces:
                                try:
                                    maybe = _decode_director_output(raw)
                                    if (isinstance(maybe, dict) and "reply" in maybe
                                            and not (set(maybe) - {"reply", "arrangement", "selection", "management", "patch"})
                                            and isinstance(maybe["reply"], str) and maybe["reply"].strip()):
                                        decoded = maybe
                                except (ValueError, TypeError):
                                    decoded = None
                            if decoded is not None:
                                try:
                                    reply = decoded["reply"]
                                    candidate, candidate_snapshot, candidate_selection, candidate_diff = (
                                        self._resolve_director_candidate(
                                            state, branch,
                                            patch=decoded.get("patch"),
                                            raw_arrangement=decoded.get("arrangement"),
                                            raw_selection=decoded.get("selection"),
                                            style_library_revision=(job.get("assembly") or {}).get("style_library_revision"),
                                        )
                                    )
                                    management = self._management(
                                        decoded.get("management"),
                                        {"spirit_catalog": (job.get("assembly") or {}).get("spirit_catalog")},
                                    )
                                    if candidate_snapshot is not None:
                                        job["candidate_snapshot"] = candidate_snapshot
                                    job["candidate_diff"] = candidate_diff
                                    job["candidate_preview"] = {
                                        "arrangement": candidate,
                                        "selection": candidate_selection,
                                        "management": management,
                                        "candidate_diff": candidate_diff,
                                        "source_refs": (candidate_snapshot or {}).get("source_refs", []),
                                        "unsupported": (candidate_snapshot or {}).get("unsupported", []),
                                    }
                                except (ValueError, TypeError, AttributeError, HostError) as exc:
                                    success = False
                                    reason = exc.code if isinstance(exc, HostError) else type(exc).__name__
                                    job["error"] = {
                                        "code": "ST_DIRECTOR_OUTPUT_INVALID",
                                        "detail": "导演答复或候选编排未满足管理合同；原始结果已保存，未采用。",
                                        "reason": reason,
                                    }
                            else:
                                reply = raw
                                job["candidate_diff"] = []
                                job["candidate_preview"] = {
                                    "arrangement": None,
                                    "selection": None,
                                    "management": [],
                                    "candidate_diff": [],
                                    "unsupported": [],
                                }
                    consumed_signpost_ids = []
                    if success:
                        job["status"], job["candidate"] = "succeeded", candidate
                        job["candidate_selection"], job["management"] = candidate_selection, management
                        job["candidate_diff"] = candidate_diff
                        speech = None
                        if job["operation"] in ("send", "reroll") and branch.get("speech_script"):
                            reply, speech = self._split_speech(reply)
                        message = {"message_id": pending["message_id"], "role": "assistant", "text": reply,
                                   "name": "导演" if job["operation"] == "discuss" else job.get("actor_name", ""),
                                   "hidden": False, "origin": "model", "request_id": request_id, "job_id": request_id,
                                   "send_date": pending["received_at"], "source_ref": {"request_id": request_id, "kind": "model_result"}}
                        if speech:
                            message["speech"] = speech
                        if job["operation"] == "discuss":
                            message["model"] = actual_model
                            message["tool_traces"] = deepcopy(tool_traces)
                            message["arrangement"] = deepcopy(candidate)
                            message["selection"] = deepcopy(candidate_selection)
                            message["candidate_diff"] = deepcopy(candidate_diff)
                            message["management"] = deepcopy(management) if management else None
                            branch["director_messages"].append(message)
                        else:
                            branch["messages"].append(message)
                            consumed_signpost_ids = consume_signposts_for_job(
                                branch,
                                request_id,
                                job.get("active_signpost_ids")
                                or (job.get("assembly") or {}).get("active_signpost_ids")
                                or [],
                            )
                    else:
                        user_cancelled = request_id in self._cancelled_requests
                        interrupted = (self._closing or user_cancelled) and frozen_result.get("status") == "cancelled"
                        job["status"] = "interrupted" if interrupted else "failed"
                        has_partial = job.get("operation") != "discuss" and isinstance(raw, str) and bool(raw.strip())
                        if has_partial:
                            job["has_partial"] = True
                            job["partial_char_count"] = len(raw)
                        failure_detail = (frozen_result.get("error") or {}).get("detail")
                        if failure_detail in ("RemoteProtocolError", "ReadError", "ConnectError"):
                            failure_detail = "模型连接被远端提前断开，没有收到完整回复；可以重试，但可能重复计费。"
                        if interrupted and not self._closing:
                            err_code = "ST_CANCELLED_BY_USER"
                            err_detail = (f"已停止生成，已收到 {len(raw)} 字；可保留已生成的正文或重试。"
                                          if has_partial else (failure_detail or "已停止生成，原输入已保留。"))
                        else:
                            err_code = "ST_CANCELLED_ON_SHUTDOWN" if interrupted else "ST_MODEL_FAILED"
                            err_detail = failure_detail or "本次请求未产出可保存的正文；没有伪造新内容。"
                        job.setdefault("error", {"code": err_code, "detail": err_detail})
                    branch["revision"] += 1
                    branch["saved_at"] = now()
                    job["result_revision"] = branch["revision"]
                    receipt_entry = {"operation": job["operation"], "request_id": request_id,
                                     "job_id": request_id,
                                     "revision": branch["revision"], "status": job["status"],
                                     "created_at": now(), "result_stored": True,
                                     "assembly_stored": True, "candidate_applied": False}
                    if consumed_signpost_ids:
                        receipt_entry["consumed_signpost_ids"] = consumed_signpost_ids
                    branch["receipts"].append(receipt_entry)
                    start_memory = success and job["operation"] in ("send", "reroll")
            except Exception as exc:
                error = storage_failure(exc, stage="result", registered=True, model_sent=True, result_saved=False) if _storage_error(exc) else exc
                pending["error"] = {"code": getattr(error, "code", "ST_RESULT_SAVE_FAILED"),
                                    "detail": getattr(error, "detail", "已收到模型结果，但保存尚未完成；查询会重试同一份结果，请先保持程序打开。")}
                self.host.log.exception("sillytavern received result remains unsaved request_id=%s", request_id)
                return False
            self._pending_results.pop(request_id, None)
            self._cancelled_requests.discard(request_id)
        if start_memory:
            self._start_memory(scope, request_id, manual=False)
        return True

    def _run(self, request_id, scope, adapter, req=None, *, cancel_token=None, model_info=None, assembly=None, baseline=None):
        token = cancel_token if cancel_token is not None else getattr(req, "cancel_token", None) or CancelToken()
        acc_chunks = []
        chunk_count = 0
        thought_chunks = 0
        thought_chars = 0
        def on_thought(chunk):
            nonlocal thought_chunks, thought_chars
            if not isinstance(chunk, str) or not chunk:
                return
            thought_chunks += 1
            thought_chars += len(chunk)
            with self._pending_lock:
                cur = self._live_streams.setdefault(request_id, {
                    "preview_text": "", "char_count": 0, "chunks": 0,
                    "active_tool": None, "tool_traces": [],
                })
                cur.update({
                    "thinking": True,
                    "thought_chunks": thought_chunks,
                    "thought_chars": thought_chars,
                    "updated_at": now(),
                })
        def on_delta(chunk):
            nonlocal chunk_count
            if not isinstance(chunk, str) or not chunk:
                return
            acc_chunks.append(chunk)
            chunk_count += 1
            acc_text = "".join(acc_chunks)
            with self._pending_lock:
                cur = self._live_streams.setdefault(request_id, {
                    "preview_text": "", "char_count": 0, "chunks": 0,
                    "active_tool": None, "tool_traces": [],
                })
                cur.update({
                    "preview_text": acc_text[-2000:],
                    "char_count": len(acc_text),
                    "chunks": chunk_count,
                    "thinking": False,
                    "updated_at": now(),
                })
        def on_tool_event(event):
            if not isinstance(event, dict):
                return
            with self._pending_lock:
                cur = self._live_streams.setdefault(request_id, {
                    "preview_text": "", "char_count": 0, "chunks": 0,
                    "active_tool": None, "tool_traces": [],
                })
                if event.get("status") == "running":
                    cur["active_tool"] = event.get("label") or event.get("name")
                else:
                    cur["active_tool"] = None
                    traces = list(cur.get("tool_traces") or [])
                    traces.append(deepcopy(event))
                    cur["tool_traces"] = traces
                cur["updated_at"] = now()
        try:
            try:
                with self.store.edit_scope(scope, **self._job_options(request_id, detail=False)) as state:
                    theater, _branch = self.store.branch(state, scope, strict=False)
                    job = theater["jobs"].get(request_id)
                    if not job or job.get("owner") != self.instance_id or job["status"] != "queued":
                        return
                    operation = job["operation"]
                    if model_info is None:
                        model_info = deepcopy(job.get("model"))
                    if baseline is None:
                        baseline = deepcopy(job.get("baseline_configuration"))
                    job.update(status="running", started_at=now())
                with self._pending_lock:
                    self._start_errors.pop(request_id, None)
                    if operation == "discuss":
                        self._live_streams[request_id] = {
                            "preview_text": "", "char_count": 0, "chunks": 0,
                            "active_tool": None, "tool_traces": [], "updated_at": now(),
                        }
            except Exception as exc:
                if _storage_error(exc):
                    error = storage_failure(exc, registered=True, model_sent=False, result_saved=False)
                    with self._pending_lock:
                        self._start_errors[request_id] = {"code": error.code,
                            "detail": "请求已登记，领取任务暂未保存；没有调用模型，查询原请求会继续。"}
                    self.host.log.exception("sillytavern worker claim could not be saved request_id=%s", request_id)
                    return
                self.host.log.exception("sillytavern worker start failed request_id=%s", request_id)
                self._fail_queued_job({"request_id": request_id, "scope": scope},
                                      "排队请求的工作线程未能启动；本次没有发送模型请求。")
                return
            try:
                if token.cancelled:
                    frozen_result = {"status": "cancelled", "raw_text": "", "error": {"kind": "cancelled", "detail": "退出前已取消，未发送。"},
                                     "delivery": {"state": "not_sent", "retry_safe": False}}
                elif operation == "discuss":
                    started_mono = time.monotonic()
                    if assembly is None:
                        loaded_job = self.store.get_job(scope, request_id, detail=True) or {}
                        assembly = deepcopy(loaded_job.get("assembly"))
                        if baseline is None:
                            baseline = deepcopy(loaded_job.get("baseline_configuration"))
                    mat_state = self.store.read_scope(scope, sources=True)
                    mat_theater, mat_branch = self.store.branch(mat_state, scope, strict=False)
                    asm = assembly or {}
                    spirit_catalog = asm.get("spirit_catalog")
                    material_session = self._open_director_materials(
                        mat_state, mat_theater, mat_branch, request_id, spirit_catalog=spirit_catalog
                    )
                    proposal_holder = {}
                    tools = self._director_tools(spirit_catalog)
                    executor = self._make_director_tool_executor(
                        scope, material_session,
                        expected_baseline=baseline,
                        style_library_revision=asm.get("style_library_revision"),
                        spirit_catalog=spirit_catalog,
                        proposal_holder=proposal_holder,
                    )
                    agent_result = run_director_agent(
                        adapter,
                        model_info or {},
                        _DIRECTOR_AGENT_SYSTEM,
                        asm.get("context_brief") or "",
                        asm.get("history") or [],
                        asm.get("user_text") or "",
                        tools,
                        executor,
                        token,
                        on_delta=on_delta,
                        on_tool_event=on_tool_event,
                    )
                    frozen_result = {
                        "status": agent_result.status,
                        "raw_text": agent_result.raw_text,
                        "reply_text": agent_result.reply_text,
                        "usage": deepcopy(agent_result.usage),
                        "latency_ms": int((time.monotonic() - started_mono) * 1000),
                        "error": deepcopy(agent_result.error),
                        "model": agent_result.model or (model_info or {}).get("model"),
                        "provider_request_id": None,
                        "provider_meta": None,
                        "delivery": deepcopy(agent_result.delivery),
                        "tool_traces": deepcopy(agent_result.tool_traces or []),
                        "proposal": deepcopy(proposal_holder) if proposal_holder else None,
                    }
                else:
                    call_kwargs = {}
                    try:
                        sig = inspect.signature(adapter.call)
                        has_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values())
                        if has_var_kw or "on_delta" in sig.parameters:
                            call_kwargs["on_delta"] = on_delta
                        if has_var_kw or "on_thought" in sig.parameters:
                            call_kwargs["on_thought"] = on_thought
                    except (TypeError, ValueError):
                        call_kwargs = {}
                    result = adapter.call(req, **call_kwargs)
                    frozen_result = {key: deepcopy(getattr(result, key, None)) for key in
                        ("status", "raw_text", "usage", "latency_ms", "error", "model", "provider_request_id", "provider_meta", "delivery")}
            except Exception as exc:
                acc_text = "".join(acc_chunks)
                with self._pending_lock:
                    cur_traces = deepcopy((self._live_streams.get(request_id) or {}).get("tool_traces") or [])
                if token.cancelled:
                    frozen_result = {"status": "cancelled", "raw_text": acc_text if acc_text.strip() else "",
                                     "error": {"kind": "cancelled", "detail": "已停止生成。"},
                                     "delivery": {"state": "outcome_unknown", "retry_safe": False},
                                     "tool_traces": cur_traces}
                else:
                    frozen_result = {"status": "failed", "raw_text": acc_text if acc_text.strip() else "",
                                     "error": {"kind": "internal", "detail": "模型调用未能完成：" + type(exc).__name__},
                                     "delivery": {"state": "outcome_unknown", "retry_safe": False},
                                     "tool_traces": cur_traces}
            acc_text = "".join(acc_chunks)
            if token.cancelled or frozen_result.get("status") == "cancelled":
                frozen_result["status"] = "cancelled"
                if acc_text.strip() and len(acc_text) >= len(frozen_result.get("raw_text") or ""):
                    frozen_result["raw_text"] = acc_text
                if frozen_result.get("error") is None:
                    frozen_result["error"] = {"kind": "cancelled", "detail": "已停止生成。"}
            with self._pending_lock:
                self._pending_results[request_id] = {"scope": deepcopy(scope), "operation": operation,
                    "result": frozen_result, "received_at": now(), "message_id": new_id("msg-"), "error": None}
            self._persist_received(request_id)
        finally:
            with self._pending_lock:
                self._live_streams.pop(request_id, None)
            with self._worker_lock:
                self._workers.discard(threading.current_thread())
                self._active_requests.pop(request_id, None)

    def request(self, payload):
        scope = payload.get("scope")
        request_id = identity(payload.get("request_id"), "请求")
        detail = payload.get("summary_only") is not True
        options = self._job_options(request_id, detail=detail)
        state = self.store.read_scope(scope, **options)
        theater, branch = self.store.branch(state, scope, strict=False)
        job = theater["jobs"].get(request_id)
        if job is None or job["scope"]["branch_id"] != branch["branch_id"]:
            fail("ST_REQUEST_NOT_FOUND", "这个小剧场分支没有该请求；查询不会重新调用模型。", 404)
        if scope["session_id"] not in (job["scope"]["session_id"], branch.get("session_id")):
            fail("ST_STALE_SESSION", "请用请求的原会话或当前打开会话查询。", 409)
        # Validate the caller before allowing a query to retry any save.
        self._persist_received(request_id)
        self._resume_queued(job)
        self._reap_orphan_running(job)
        state = self.store.read_scope(scope, **options)
        theater, branch = self.store.branch(state, scope, strict=False)
        job = theater["jobs"][request_id]
        response = {"ok": True, "scope": deepcopy(job["scope"]), "job": self._job_dto(job),
                    "revision": branch["revision"], "query_only": True, "summary_only": not detail,
                    "persistence": {"state": "saved", "result_saved": job.get("result_revision") is not None}}
        if detail:
            response.update(assembly=redact_trace_payload(branch, job.get("assembly")),
                            model=deepcopy(job.get("model")),
                            result=deepcopy(job.get("result")), candidate_preview=deepcopy(job.get("candidate_preview")))
        if job.get("operation") != "discuss" and job["status"] in ("failed", "interrupted") and job.get("has_partial"):
            response["partial"] = True
            response["has_partial"] = True
            response["partial_char_count"] = int(job.get("partial_char_count") or 0)
        with self._pending_lock:
            pending = self._pending_results.get(request_id)
            start_error = self._start_errors.get(request_id)
            live_stream = deepcopy(self._live_streams.get(request_id)) if job["status"] == "running" else None
            if pending:
                response["job"].update(status="save_pending", error=deepcopy(pending.get("error")))
                response["persistence"] = {"state": "pending", "registered": True,
                    "result_received": True, "result_saved": False, "retry_model": False,
                    "detail": "模型结果已收到，正在等待保存；查询只会重试保存，请先保持程序打开。"}
                if detail:
                    response["result"] = deepcopy(pending["result"])
            elif start_error and job["status"] == "queued":
                response["job"]["error"] = deepcopy(start_error)
                response["persistence"] = {"state": "queued", "registered": True,
                    "model_sent": False, "result_saved": False, "detail": start_error["detail"]}
            elif job["status"] == "running":
                stream_info = live_stream or {
                    "preview_text": "", "char_count": 0, "chunks": 0,
                    "active_tool": None, "tool_traces": [], "updated_at": None,
                }
                response["live_stream"] = stream_info
                response["job"]["live_stream"] = deepcopy(stream_info)
        return response

