"""Read SillyTavern artifacts as data, without saving or activating them.

``parse_native`` consumes bytes supplied by its caller.  ``filename`` is a
display label, never a path to open.  The result is an internal backend object:
original_bytes, snapshot, raw records and card copies can contain private text
and are not a summary-panel or IPC DTO.

For chat, snapshot holds each successfully parsed nonblank line unchanged;
source_lines aligns those values with their original line numbers.  The extra
line_snapshots collection also retains malformed and blank source lines.
For JSON artifacts, snapshot is the complete parsed JSON value.  For PNG cards,
snapshot is the preferred card JSON and card_copies retains all readable copies.

All preview records preserve their source values.  They do not resolve macros,
run scripts or regexes, load URLs/assets, implement ST activation, or assign
model roles to chat is_system flags.  Each call has no filesystem, network,
model, or application dependencies or side effects.
"""

from __future__ import annotations

import base64
import binascii
import json
import re
from typing import Any


SCHEMA = "sillytavern-native-preview/1"
MAX_SOURCE_BYTES = 32 * 1024 * 1024
MAX_RECORD_CHARACTERS = 524288
MAX_CHAT_MESSAGE_CHARACTERS = 131072
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
SUPPORTED_KINDS = frozenset(("chat", "worldbook", "character", "preset"))
SYSTEM_SLOT_MARKERS = frozenset(
    (
        "worldInfoBefore",
        "worldInfoAfter",
        "charDescription",
        "charPersonality",
        "scenario",
        "personaDescription",
        "dialogueExamples",
        "chatHistory",
    )
)

_CHAT_HEADER_KEYS = frozenset(
    ("chat_metadata", "user_name", "character_name", "create_date", "chat_create_date")
)
_CHAT_MESSAGE_KEYS = frozenset(("mes", "is_user", "is_system", "send_date"))
_CHARACTER_KEYS = frozenset(
    (
        "description", "personality", "scenario", "first_mes", "mes_example",
        "system_prompt", "post_history_instructions", "character_book",
        "char_name", "char_persona", "world_scenario", "char_greeting",
        "example_dialogue",
    )
)
_MEMORY_METADATA_KEYS = frozenset(
    (
        "memory", "memories", "summary", "chat_summary", "summarizer",
        "long_term_memory", "smart_context", "chromadb", "qdrant", "vectors",
        "memorymanager", "memory_manager", "pages",
    )
)
_SCRIPT_METADATA_KEYS = frozenset(
    (
        "script", "scripts", "javascript", "js_script", "script_list",
        "regex_scripts", "regexscripts",
    )
)
_PARAMETER_KEYS = (
    "temperature", "top_p", "top_k", "top_a", "min_p", "typical_p",
    "tfs", "tfs_z", "epsilon_cutoff", "eta_cutoff", "repetition_penalty",
    "rep_pen", "rep_pen_range", "rep_pen_decay", "frequency_penalty",
    "presence_penalty", "frequency_pen", "presence_pen", "seed", "n",
    "max_tokens", "max_new_tokens", "max_length", "max_context",
    "context_length", "openai_max_tokens", "openai_max_context",
)
_CONNECTION_KEYS = frozenset(
    (
        "api_key", "api_url", "api_server", "api_server_textgenerationwebui",
        "server_url", "base_url", "reverse_proxy", "proxy_password",
        "custom_url", "custom_model", "chat_completion_source", "openai_model",
        "claude_model", "google_model", "connection_profile", "connection_id",
    )
)
_CHARACTER_FIELDS = (
    ("name", ("name", "char_name"), "identity"),
    ("description", ("description", "char_persona"), "description"),
    ("personality", ("personality",), "personality"),
    ("scenario", ("scenario", "world_scenario"), "scenario"),
    ("first_mes", ("first_mes", "char_greeting"), "first_message"),
    ("mes_example", ("mes_example", "example_dialogue"), "example_dialogue"),
    ("system_prompt", ("system_prompt",), "system_prompt"),
    (
        "post_history_instructions", ("post_history_instructions",),
        "post_history_instructions",
    ),
    ("creator_notes", ("creator_notes",), "creator_notes"),
)


class NativeImportError(ValueError):
    """An expected format/input error with a safe, human-readable explanation."""

    def __init__(
        self,
        code: str,
        detail: str,
        *,
        line: int | None = None,
        column: int | None = None,
    ) -> None:
        self.code = code
        self.detail = detail
        self.line = line
        self.column = column
        super().__init__(detail)


def _base_result(
    raw: bytes, filename: str, kind: str, snapshot: Any
) -> dict[str, Any]:
    return {
        "schema": SCHEMA,
        "kind": kind,
        "filename": filename,
        "original_bytes": raw,
        "snapshot": snapshot,
        "records": [],
        "summary": {
            "status": "已解析、未保存、未应用、未执行",
            "states": {
                "parsed": True,
                "saved": False,
                "applied": False,
                "executed": False,
            },
            "source_bytes": len(raw),
        },
        "issues": [],
        "requires_selection": False,
    }


def _issue(
    result: dict[str, Any],
    code: str,
    detail: str,
    *,
    line: int | None = None,
    record_id: str | None = None,
    requires_selection: bool = False,
    severity: str = "warning",
    **location: Any,
) -> None:
    item = {"code": code, "detail": detail, "severity": severity}
    if line is not None:
        item["line"] = line
    if record_id is not None:
        item["record_id"] = record_id
    item.update(location)
    result["issues"].append(item)
    if requires_selection:
        result["requires_selection"] = True


def _decode_utf8(raw: bytes) -> str:
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise NativeImportError(
            "invalid_encoding", "文件不是可读取的 UTF-8；请以 UTF-8 导出后重试。"
        ) from None


def _reject_json_constant(_value: str) -> None:
    raise NativeImportError("invalid_json", "JSON 含有非标准数字值，当前无法解析。")


def _load_json(text: str) -> Any:
    try:
        return json.loads(text, parse_constant=_reject_json_constant)
    except NativeImportError:
        raise
    except json.JSONDecodeError as exc:
        raise NativeImportError(
            "invalid_json",
            f"JSON 格式不完整或有误（第 {exc.lineno} 行，第 {exc.colno} 列）。",
            line=exc.lineno,
            column=exc.colno,
        ) from None
    except (ValueError, RecursionError):
        raise NativeImportError(
            "invalid_json", "JSON 的数值或嵌套结构超出当前可读取范围。"
        ) from None


def _is_chat_header(value: Any) -> bool:
    return (
        isinstance(value, dict)
        and "mes" not in value
        and bool(_CHAT_HEADER_KEYS.intersection(value))
    )


def _is_chat_message(value: Any) -> bool:
    return isinstance(value, dict) and bool(_CHAT_MESSAGE_KEYS.intersection(value))


def _looks_like_character(value: Any) -> bool:
    return isinstance(value, dict) and (
        value.get("spec") in ("chara_card_v2", "chara_card_v3")
        or bool(_CHARACTER_KEYS.intersection(value))
        or (
            isinstance(value.get("data"), dict)
            and bool(_CHARACTER_KEYS.intersection(value["data"]))
        )
    )


def _infer_json_kind(value: Any) -> str | None:
    if isinstance(value, dict):
        if "prompts" in value or "prompt_order" in value:
            return "preset"
        if _looks_like_character(value):
            return "character"
        if "entries" in value:
            return "worldbook"
        if _is_chat_message(value) or _is_chat_header(value):
            return "chat"
        if "identifier" in value and ("content" in value or "role" in value):
            return "preset"
    if isinstance(value, list) and any(
        isinstance(item, dict)
        and "identifier" in item
        and ("content" in item or "role" in item)
        for item in value
    ):
        return "preset"
    return None


def _metadata_counts(value: Any, names: frozenset[str]) -> dict[str, Any]:
    """Count named metadata containers without parsing any strings as content."""
    field_count = 0
    item_count = 0
    keys: list[str] = []
    pending = [value]
    while pending:
        current = pending.pop()
        if isinstance(current, dict):
            for key, child in current.items():
                normalized = key.casefold().replace("-", "_")
                if normalized in names:
                    field_count += 1
                    if key not in keys:
                        keys.append(key)
                    if isinstance(child, (dict, list)):
                        item_count += len(child)
                    elif child is not None:
                        item_count += 1
                if isinstance(child, (dict, list)):
                    pending.append(child)
        elif isinstance(current, list):
            pending.extend(item for item in current if isinstance(item, (dict, list)))
    return {"field_count": field_count, "item_count": item_count, "keys": keys}


def _check_text(
    result: dict[str, Any],
    text: Any,
    *,
    record_id: str,
    field: str,
    line: int | None = None,
    empty_is_issue: bool = False,
    maximum: int = MAX_RECORD_CHARACTERS,
) -> None:
    if not isinstance(text, str):
        _issue(
            result,
            "non_string_text",
            "正文位置的原值不是字符串；已保留原值，采用前需处理。",
            line=line,
            record_id=record_id,
            field=field,
            requires_selection=True,
        )
        return
    if empty_is_issue and not text.strip():
        _issue(
            result,
            "empty_message_text",
            "消息的 mes 为空或只有空白；原值与首尾空白均已保留。",
            line=line,
            record_id=record_id,
            requires_selection=True,
        )
    if len(text) > maximum:
        _issue(
            result,
            "record_too_long",
            f"单条正文超过 {maximum} 字符；原文和预览完整保留，采用时需选择范围或分组。",
            line=line,
            record_id=record_id,
            field=field,
            characters=len(text),
            requires_selection=True,
        )


def _parse_chat(raw: bytes, filename: str, text: str) -> dict[str, Any]:
    result = _base_result(raw, filename, "chat", [])
    result["source_lines"] = []
    result["line_snapshots"] = []
    metadata_keys: list[str] = []
    names: list[str] = []
    hidden_count = 0
    swipe_messages = 0
    swipe_count = 0
    alternatives = 0
    text_characters = 0
    max_text_characters = 0
    invalid_lines = 0
    blank_lines = 0
    unknown_records = 0
    recognizable = 0
    first_value = True

    # LF/CRLF are native JSONL line endings.  str.splitlines would also split
    # valid U+2028/U+2029 characters inside JSON strings.
    source_lines = text.split("\n")
    if text.endswith("\n"):
        source_lines.pop()
    for line_number, source in enumerate(source_lines, start=1):
        row: dict[str, Any] = {
            "source_line": line_number, "raw_line": source, "parsed": False,
        }
        result["line_snapshots"].append(row)
        if not source.strip():
            blank_lines += 1
            continue
        record_id = f"line:{line_number}"
        try:
            value = _load_json(source)
        except NativeImportError as exc:
            invalid_lines += 1
            row["error_code"] = exc.code
            _issue(
                result,
                "invalid_chat_line",
                "该行 JSON 无法解析；其余可读记录仍可预览，此文件需要选择处理范围。",
                line=line_number,
                record_id=record_id,
                column=exc.column,
                requires_selection=True,
            )
            first_value = False
            continue
        row["parsed"] = True
        row["value"] = value
        result["snapshot"].append(value)
        result["source_lines"].append(line_number)

        if first_value and isinstance(value, dict) and not _is_chat_message(value):
            metadata_keys = list(value)
            if _is_chat_header(value):
                recognizable += 1
            else:
                unknown_records += 1
                _issue(
                    result,
                    "unknown_chat_header",
                    "首条对象不是已知聊天 metadata；原对象保留，尚未当作消息正文。",
                    line=line_number,
                    record_id=record_id,
                    requires_selection=True,
                )
            first_value = False
            continue
        first_value = False
        if not _is_chat_message(value):
            unknown_records += 1
            _issue(
                result,
                "unknown_chat_record",
                "此行不是已知消息记录；原值保留，尚未当作消息正文。",
                line=line_number,
                record_id=record_id,
                requires_selection=True,
            )
            continue

        recognizable += 1
        message = {
            "record_type": "chat_message",
            "source_line": line_number,
            "record_id": record_id,
            "name": value.get("name"),
            "is_user": value.get("is_user"),
            "is_system": value.get("is_system"),
            "send_date": value.get("send_date"),
            "text": value.get("mes"),
            "raw": value,
        }
        result["records"].append(message)
        if "mes" not in value:
            _issue(
                result,
                "missing_message_text",
                "消息记录缺少 mes；原记录保留，没有用 swipe 或 reasoning 补正文。",
                line=line_number,
                record_id=record_id,
                requires_selection=True,
            )
        else:
            _check_text(
                result, value["mes"], record_id=record_id, field="mes",
                line=line_number, empty_is_issue=True, maximum=MAX_CHAT_MESSAGE_CHARACTERS,
            )
        if isinstance(value.get("mes"), str):
            text_characters += len(value["mes"])
            max_text_characters = max(max_text_characters, len(value["mes"]))
        name = value.get("name")
        if isinstance(name, str) and name not in names:
            names.append(name)
        if value.get("is_system") is True:
            hidden_count += 1
        if "swipes" in value:
            if isinstance(value["swipes"], list):
                swipe_messages += 1
                swipe_count += len(value["swipes"])
                alternatives += max(0, len(value["swipes"]) - 1)
            else:
                _issue(
                    result,
                    "unknown_swipes_shape",
                    "swipes 不是数组；保留原值，仅以 mes 作为活动正文。",
                    line=line_number,
                    record_id=record_id,
                )

    memory = _metadata_counts(result["snapshot"], _MEMORY_METADATA_KEYS)
    if memory["field_count"]:
        _issue(
            result,
            "memory_metadata_present",
            "发现记忆或摘要扩展字段；仅保留并计数，尚未提取为事实或消息正文。",
            record_id="chat",
            severity="info",
        )
    result["summary"].update(
        {
            "message_count": len(result["records"]),
            "hidden_count": hidden_count,
            "message_with_swipes_count": swipe_messages,
            "swipe_count": swipe_count,
            "alternative_count": alternatives,
            "alternative_count_basis": "每条 swipes 数组长度减一，最小为零；活动正文仍为 mes",
            "names": names,
            "text_characters": text_characters,
            "max_text_characters": max_text_characters,
            "metadata_keys": metadata_keys,
            "invalid_line_count": invalid_lines,
            "blank_line_count": blank_lines,
            "unknown_record_count": unknown_records,
            "memory_extensions": memory,
            "recognizable_record_count": recognizable,
        }
    )
    return result


def _pointer_part(value: str) -> str:
    return value.replace("~", "~0").replace("/", "~1")


def _entry_settings(entry: dict[str, Any], *, embedded: bool) -> dict[str, Any]:
    keys = (
        "enabled", "disable", "constant", "selective", "selectiveLogic", "vectorized",
        "position", "depth", "role", "order", "probability", "useProbability",
    )
    settings = {key: entry[key] for key in keys if key in entry}
    extensions = entry.get("extensions")
    if isinstance(extensions, dict):
        settings["extensions"] = {
            key: extensions[key] for key in keys if key in extensions
        }
    if embedded and isinstance(extensions, dict) and "position" in extensions:
        settings["position"] = extensions["position"]
        settings["position_source"] = "extensions.position"
    elif "position" in entry:
        settings["position_source"] = "position"
    elif isinstance(extensions, dict) and "position" in extensions:
        settings["position"] = extensions["position"]
        settings["position_source"] = "extensions.position"
    for key in ("depth", "role"):
        if key in entry:
            settings[f"{key}_source"] = key
        elif isinstance(extensions, dict) and key in extensions:
            settings[key] = extensions[key]
            settings[f"{key}_source"] = f"extensions.{key}"
    return settings


def _list_entries_to_pairs(entries: list[Any]) -> list[tuple[str, Any]]:
    raw_uids: list[str | None] = []
    uid_counts: dict[str, int] = {}
    for entry in entries:
        uid = entry.get("uid") if isinstance(entry, dict) else None
        if not isinstance(uid, bool) and isinstance(uid, (str, int)) and str(uid) != "":
            key = str(uid)
            raw_uids.append(key)
            uid_counts[key] = uid_counts.get(key, 0) + 1
        else:
            raw_uids.append(None)
    chosen: list[str | None] = [
        uid_key if (uid_key is not None and uid_counts[uid_key] == 1) else None
        for uid_key in raw_uids
    ]
    while True:
        used = {key for key in chosen if key is not None}
        conflict = False
        for idx, key in enumerate(chosen):
            if key is None:
                fallback = str(idx)
                if fallback in used:
                    for j, other in enumerate(chosen):
                        if other == fallback:
                            chosen[j] = None
                            conflict = True
        if not conflict:
            break
    return [
        (chosen[idx] if chosen[idx] is not None else str(idx), entry)
        for idx, entry in enumerate(entries)
    ]


def _extract_book_entries(
    result: dict[str, Any],
    book: Any,
    *,
    prefix: str,
    embedded: bool,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    records: list[dict[str, Any]] = []
    summary = {
        "entry_count": 0,
        "valid_entry_count": 0,
        "missing_uid_count": 0,
        "duplicate_uid_count": 0,
        "activation_semantics": "source_settings_only",
    }
    if not isinstance(book, dict):
        _issue(
            result, "unknown_worldbook_shape", "世界书不是对象；原值已保留。",
            record_id=prefix, requires_selection=True,
        )
        return records, summary
    entries = book.get("entries")
    if isinstance(entries, dict):
        source_entries = list(entries.items())
    elif isinstance(entries, list):
        source_entries = _list_entries_to_pairs(entries)
    else:
        _issue(
            result,
            "unknown_worldbook_entries_shape",
            "世界书需要 entries 对象或 entries 数组；原值已保留。",
            record_id=prefix,
            requires_selection=True,
        )
        return records, summary

    seen_uids: set[tuple[type, Any]] = set()
    for source_index, (source_key, entry) in enumerate(source_entries):
        record_id = f"{prefix}/entries/{_pointer_part(str(source_key))}"
        record: dict[str, Any] = {
            "record_type": "worldbook_entry",
            "record_id": record_id,
            "source_key": source_key,
            "source_index": source_index,
            "uid": None,
            "content": None,
            "text": None,
            "comment": None,
            "key": None,
            "keysecondary": None,
            "source_settings": {},
            "raw": entry,
        }
        records.append(record)
        if not isinstance(entry, dict):
            _issue(
                result, "unknown_worldbook_entry", "此世界书条目不是对象；原值已保留。",
                record_id=record_id, requires_selection=True,
            )
            continue
        summary["valid_entry_count"] += 1
        uid = entry.get("uid")
        record.update(
            {
                "uid": uid,
                "content": entry.get("content"),
                "text": entry.get("content"),
                "comment": entry.get("comment"),
                "key": entry.get("key", entry.get("keys")),
                "keysecondary": entry.get("keysecondary", entry.get("secondary_keys")),
                "source_settings": _entry_settings(entry, embedded=embedded),
            }
        )
        if uid is None or uid == "":
            summary["missing_uid_count"] += 1
            _issue(
                result,
                "missing_entry_uid",
                "条目缺少 uid；以原键或序号定位，未与其它条目合并。",
                record_id=record_id,
            )
        elif isinstance(uid, bool) or not isinstance(uid, (str, int)):
            _issue(
                result, "unknown_entry_uid", "uid 不是字符串或整数；保留原值与原位置。",
                record_id=record_id, requires_selection=True,
            )
        else:
            identity = (type(uid), uid)
            if identity in seen_uids:
                summary["duplicate_uid_count"] += 1
                _issue(
                    result,
                    "duplicate_entry_uid",
                    "本世界书内有重复 uid；各原位置独立保留，采用前需确认。",
                    record_id=record_id,
                    requires_selection=True,
                )
            seen_uids.add(identity)
        if "content" not in entry:
            _issue(
                result, "missing_entry_content", "条目缺少 content；原对象已保留。",
                record_id=record_id, requires_selection=True,
            )
        else:
            _check_text(result, entry["content"], record_id=record_id, field="content")
    summary["entry_count"] = len(records)
    return records, summary


def _parse_worldbook(raw: bytes, filename: str, snapshot: Any) -> dict[str, Any]:
    result = _base_result(raw, filename, "worldbook", snapshot)
    records, summary = _extract_book_entries(
        result, snapshot, prefix="worldbook", embedded=False
    )
    result["records"] = records
    result["summary"].update(summary)
    return result


def _parse_character_into(result: dict[str, Any], card: Any) -> dict[str, Any]:
    result["character_fields"] = {}
    result["character_field_sources"] = {}
    result["embedded_worldbook"] = None
    if not isinstance(card, dict):
        _issue(
            result, "unknown_character_shape", "人物卡 JSON 不是对象；原值已保留。",
            record_id="character", requires_selection=True,
        )
        result["summary"]["character_variant"] = "unsupported"
        return result

    spec = card.get("spec")
    if spec in ("chara_card_v2", "chara_card_v3"):
        variant = "v2" if spec == "chara_card_v2" else "v3"
        data = card.get("data")
        source_prefix = "data."
        if not isinstance(data, dict):
            _issue(
                result, "unknown_character_data", "v2/v3 人物卡缺少可读取的 data 对象。",
                record_id="character", requires_selection=True,
            )
            result["summary"].update(
                {"character_variant": variant, "card_spec": spec}
            )
            return result
    elif isinstance(card.get("data"), dict):
        data = card["data"]
        source_prefix = "data."
        variant = "unknown_envelope"
        _issue(
            result,
            "unknown_character_spec",
            "人物卡含 data，但不是已知 v2/v3 标记；原卡保留，当前仅按字段预览。",
            record_id="character",
            requires_selection=True,
        )
    else:
        data = card
        source_prefix = ""
        variant = "legacy"
        if spec is not None:
            _issue(
                result, "unknown_character_spec", "人物卡标记未识别；原卡保留，当前按旧字段预览。",
                record_id="character", requires_selection=True,
            )

    for field, aliases, slot in _CHARACTER_FIELDS:
        source_field = next((key for key in aliases if key in data), None)
        if source_field is None:
            continue
        value = data[source_field]
        record_id = f"character:{field}"
        result["character_fields"][field] = value
        result["character_field_sources"][field] = source_prefix + source_field
        result["records"].append(
            {
                "record_type": "character_field",
                "record_id": record_id,
                "field": field,
                "source_field": source_prefix + source_field,
                "slot": slot,
                "text": value,
                "raw": value,
            }
        )
        _check_text(result, value, record_id=record_id, field=field)
    if "name" not in result["character_fields"]:
        _issue(
            result, "missing_character_name", "人物卡缺少姓名字段；原卡已保留。",
            record_id="character", requires_selection=True,
        )

    for field in ("alternate_greetings", "group_only_greetings"):
        if field not in data:
            continue
        greetings = data[field]
        result["character_fields"][field] = greetings
        result["character_field_sources"][field] = source_prefix + field
        if not isinstance(greetings, list):
            _issue(
                result, "unknown_greetings_shape", "备选开场不是数组；原值已保留。",
                record_id=f"character:{field}", requires_selection=True,
            )
            continue
        for index, greeting in enumerate(greetings):
            record_id = f"character:{field}:{index}"
            result["records"].append(
                {
                    "record_type": "character_field",
                    "record_id": record_id,
                    "field": field,
                    "source_field": f"{source_prefix}{field}[{index}]",
                    "slot": "alternate_greeting" if field == "alternate_greetings" else "group_greeting",
                    "text": greeting,
                    "raw": greeting,
                }
            )
            _check_text(result, greeting, record_id=record_id, field=field)

    embedded_count = 0
    if "character_book" in data:
        book = data["character_book"]
        book_records, book_summary = _extract_book_entries(
            result, book, prefix="character_book", embedded=True
        )
        result["embedded_worldbook"] = {
            "source_field": source_prefix + "character_book",
            "raw": book,
            "records": book_records,
            "summary": book_summary,
        }
        result["records"].extend(book_records)
        embedded_count = len(book_records)

    scripts = _metadata_counts(card, _SCRIPT_METADATA_KEYS)
    if scripts["field_count"]:
        _issue(
            result,
            "script_metadata_present",
            "发现脚本或正则元数据；仅保留并计数，尚未执行或应用。",
            record_id="character",
            severity="info",
        )
    result["summary"].update(
        {
            "character_variant": variant,
            "card_spec": spec,
            "field_count": len(result["character_fields"]),
            "embedded_entry_count": embedded_count,
            "script_metadata": scripts,
        }
    )
    return result


def _parse_character(raw: bytes, filename: str, snapshot: Any) -> dict[str, Any]:
    result = _base_result(raw, filename, "character", snapshot)
    result["summary"]["container"] = "json"
    return _parse_character_into(result, snapshot)


_PNG_CARD_SPEC_VERSIONS = {
    "chara_card_v2": frozenset(("2.0", 2.0, 2)),
    "chara_card_v3": frozenset(("3.0", 3.0, 3)),
}


def _normalize_png_card_copy_for_compare(raw: Any) -> Any:
    """Ignore standard V2/V3 envelope metadata when checking PNG copy equivalence.

    SillyTavern writes both a ``chara`` (chara_card_v2 / 2.0) and a ``ccv3``
    (chara_card_v3 / 3.0) chunk for V3 PNG cards.  Does not mutate ``raw``; any
    difference outside valid v2/v3 ``spec`` and ``spec_version`` fields still
    counts as distinct.
    """
    if not isinstance(raw, dict):
        return raw
    valid_versions = _PNG_CARD_SPEC_VERSIONS.get(raw.get("spec"))
    if valid_versions is None:
        return raw
    if "spec_version" in raw and raw["spec_version"] not in valid_versions:
        return raw
    return {k: v for k, v in raw.items() if k not in ("spec", "spec_version")}


def _canonical_json(value: Any) -> str:
    # This comparison does not rewrite the original card or its text.  Object
    # key order is insignificant; array order and string contents remain exact.
    try:
        return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    except (ValueError, RecursionError):
        raise NativeImportError(
            "invalid_png_card_payload", "PNG 人物卡的嵌套结构超出当前可比较范围。"
        ) from None


def _parse_png_character(raw: bytes, filename: str) -> dict[str, Any]:
    if not raw.startswith(PNG_SIGNATURE):
        raise NativeImportError("invalid_png", "PNG 文件签名不完整或不正确。")
    result = _base_result(raw, filename, "character", None)
    result["png_chunks"] = []
    result["card_copies"] = []
    result["summary"]["container"] = "png"
    offset = len(PNG_SIGNATURE)
    chunk_index = 0
    ended = False
    unsupported_card_text = False
    card_payload_errors = 0
    unsupported_text_count = 0

    while offset < len(raw):
        if len(raw) - offset < 12:
            raise NativeImportError("invalid_png", "PNG 块头或校验字节被截断，无法读取。")
        size = int.from_bytes(raw[offset:offset + 4], "big")
        chunk_type = raw[offset + 4:offset + 8]
        data_start = offset + 8
        data_end = data_start + size
        next_offset = data_end + 4
        if next_offset > len(raw):
            raise NativeImportError("invalid_png", "PNG 块长度超出文件边界，文件可能被截断。")
        if chunk_index == 0 and (chunk_type != b"IHDR" or size != 13):
            raise NativeImportError("invalid_png", "PNG 缺少位于首块的标准 IHDR 头。")
        label = chunk_type.decode("latin-1")
        info: dict[str, Any] = {
            "chunk_index": chunk_index,
            "offset": offset,
            "type": label,
            "length": size,
        }
        result["png_chunks"].append(info)

        if chunk_type in (b"tEXt", b"iTXt", b"zTXt"):
            payload = raw[data_start:data_end]
            separator = payload.find(b"\x00")
            if separator < 1:
                raise NativeImportError("invalid_png", "PNG 文本块缺少合法的关键字边界。")
            keyword = payload[:separator].decode("latin-1")
            info["keyword"] = keyword
            if chunk_type != b"tEXt":
                unsupported_text_count += 1
                is_card_text = keyword in ("chara", "ccv3")
                unsupported_card_text = unsupported_card_text or is_card_text
                _issue(
                    result,
                    "unsupported_png_text_chunk",
                    "此 PNG 文本块形式尚未支持；当前仅支持 tEXt 内的 chara/ccv3 卡数据。",
                    record_id=f"png:chunk:{chunk_index}",
                    chunk_index=chunk_index,
                    chunk_type=label,
                    requires_selection=is_card_text,
                )
            elif keyword in ("chara", "ccv3"):
                try:
                    encoded = b"".join(payload[separator + 1:].split())
                    decoded = base64.b64decode(encoded, validate=True)
                    card = _load_json(_decode_utf8(decoded))
                except (binascii.Error, ValueError) as exc:
                    card_payload_errors += 1
                    _issue(
                        result,
                        "invalid_png_card_payload",
                        "人物卡文本块的 base64、UTF-8 或 JSON 无法读取；其它副本仍可预览。",
                        record_id=f"png:chunk:{chunk_index}",
                        chunk_index=chunk_index,
                        reason_code=exc.code if isinstance(exc, NativeImportError) else "invalid_base64",
                        requires_selection=True,
                    )
                else:
                    result["card_copies"].append(
                        {
                            "record_id": f"png:chunk:{chunk_index}",
                            "chunk_index": chunk_index,
                            "keyword": keyword,
                            "raw": card,
                            "selected": False,
                        }
                    )
        if chunk_type == b"IEND":
            if size != 0:
                raise NativeImportError("invalid_png", "PNG 的 IEND 结束块长度不正确。")
            ended = True
            if next_offset != len(raw):
                _issue(
                    result,
                    "png_trailing_data",
                    "PNG 结束块后仍有额外字节；全部原字节已保留，采用前需确认。",
                    record_id=f"png:chunk:{chunk_index}",
                    requires_selection=True,
                )
            break
        offset = next_offset
        chunk_index += 1

    if not ended:
        raise NativeImportError("invalid_png", "PNG 缺少完整的 IEND 结束块，文件可能被截断。")
    copies = result["card_copies"]
    result["summary"].update(
        {"card_copy_count": len(copies), "unsupported_text_chunk_count": unsupported_text_count}
    )
    if not copies:
        if unsupported_card_text:
            result["character_fields"] = {}
            result["character_field_sources"] = {}
            result["embedded_worldbook"] = None
            result["summary"]["character_variant"] = "unsupported_png_text"
            return result
        if card_payload_errors:
            raise NativeImportError(
                "invalid_png_card_payload", "PNG 中的人物卡文本均无法解析；请重新导出原生人物卡。"
            )
        raise NativeImportError(
            "unrecognized_png_character", "此 PNG 没有可读取的 chara/ccv3 人物卡文本。"
        )

    preferred = next((copy for copy in copies if copy["keyword"] == "ccv3"), copies[0])
    preferred["selected"] = True
    canonical_copies = {
        _canonical_json(_normalize_png_card_copy_for_compare(copy["raw"]))
        for copy in copies
    }
    result["summary"].update(
        {
            "selected_card_keyword": preferred["keyword"],
            "selected_card_chunk": preferred["chunk_index"],
            "distinct_card_copy_count": len(canonical_copies),
            "identical_copy_count": len(copies) - len(canonical_copies),
        }
    )
    if len(canonical_copies) > 1:
        _issue(
            result,
            "png_card_copies_differ",
            "PNG 内人物卡副本内容不同；当前预览优先 ccv3，全部副本保留，采用前需选择。",
            record_id=preferred["record_id"],
            requires_selection=True,
        )
    result["snapshot"] = preferred["raw"]
    return _parse_character_into(result, preferred["raw"])


_DIVIDER_PREFIXES = ("airp_group_", "group_", "divider_")
_DIVIDER_EDGE_CHARS = "—─-= \t\r\n\u3000"
_DIVIDER_PAIRS = (("(", ")"), ("（", "）"), ("[", "]"), ("【", "】"))
_DIVIDER_OPEN_TO_CLOSE = dict(_DIVIDER_PAIRS)
_DIVIDER_CLOSE_TO_OPEN = {right: left for left, right in _DIVIDER_PAIRS}
_EXCLUSIVE_SECTION_RE = re.compile(r"选一|单选|互斥|choose\s*one", re.I)


def resolve_preset_order_group(prompt_order: Any) -> dict[str, Any] | None:
    """Resolve the active prompt_order slot: unique 100000 -> unique 100001 -> single valid group."""
    if not isinstance(prompt_order, list):
        return None
    valid = [
        group
        for group in prompt_order
        if isinstance(group, dict) and isinstance(group.get("order"), list)
    ]
    groups_100000 = [
        group
        for group in valid
        if not isinstance(group.get("character_id"), bool)
        and group.get("character_id") in (100000, "100000")
    ]
    if len(groups_100000) == 1:
        return groups_100000[0]
    if len(groups_100000) > 1:
        return None
    groups_100001 = [
        group
        for group in valid
        if not isinstance(group.get("character_id"), bool)
        and group.get("character_id") in (100001, "100001")
    ]
    if len(groups_100001) == 1:
        return groups_100001[0]
    if len(groups_100001) > 1:
        return None
    if len(valid) == 1:
        return valid[0]
    return None


def _clean_section_title(raw_name: Any, fallback: str) -> str:
    title = raw_name.strip() if isinstance(raw_name, str) else ""
    while title:
        stripped = title.strip(_DIVIDER_EDGE_CHARS)
        changed = stripped != title
        title = stripped
        for left, right in _DIVIDER_PAIRS:
            if len(title) >= 2 and title.startswith(left) and title.endswith(right):
                inner = title[1:-1]
                depth = 0
                balanced = True
                for ch in inner:
                    if ch == left:
                        depth += 1
                    elif ch == right:
                        depth -= 1
                        if depth < 0:
                            balanced = False
                            break
                if balanced and depth == 0:
                    title = inner
                    changed = True
        if title and title[0] in _DIVIDER_OPEN_TO_CLOSE and _DIVIDER_OPEN_TO_CLOSE[title[0]] not in title[1:]:
            title = title[1:]
            changed = True
        if title and title[-1] in _DIVIDER_CLOSE_TO_OPEN and _DIVIDER_CLOSE_TO_OPEN[title[-1]] not in title[:-1]:
            title = title[:-1]
            changed = True
        if not changed:
            break
    title = title.strip(_DIVIDER_EDGE_CHARS)
    return title or fallback


def _is_divider_record(record: dict[str, Any]) -> bool:
    identifier = record.get("identifier")
    text = record.get("text")
    text_blank = (text is None) or (isinstance(text, str) and not text.strip())
    if not text_blank:
        return False
    if record.get("marker") is True and identifier not in SYSTEM_SLOT_MARKERS:
        return True
    if isinstance(identifier, str) and identifier.startswith(_DIVIDER_PREFIXES):
        return True
    return False


def _annotate_preset_sections(records: list[dict[str, Any]]) -> None:
    section_id = "core"
    section_title = "基础与系统槽位"
    section_exclusive = False
    seen_sections = {"core"}
    for idx, record in enumerate(records):
        is_divider = _is_divider_record(record)
        if is_divider:
            identifier = record.get("identifier")
            fallback_id = (
                identifier.strip()
                if isinstance(identifier, str) and identifier.strip()
                else (record.get("record_id") or f"section:{idx}")
            )
            section_id = fallback_id if fallback_id not in seen_sections else f"{fallback_id}:{idx}"
            seen_sections.add(section_id)
            section_title = _clean_section_title(record.get("name"), fallback_id)
            section_exclusive = bool(_EXCLUSIVE_SECTION_RE.search(section_title))
        record["is_divider"] = is_divider
        record["section_id"] = section_id
        record["section_title"] = section_title
        record["section_exclusive"] = section_exclusive


def _prompt_value(prompt: dict[str, Any], native: str, alternative: str) -> Any:
    return prompt[native] if native in prompt else prompt.get(alternative)


def _project_prompt(
    prompt: dict[str, Any], *, record_id: str, source_index: int
) -> dict[str, Any]:
    return {
        "record_type": "preset_prompt",
        "record_id": record_id,
        "source_prompt_index": source_index,
        "identifier": prompt.get("identifier"),
        "name": prompt.get("name"),
        "role": prompt.get("role"),
        "marker": prompt.get("marker"),
        "enabled": prompt.get("enabled"),
        "position": _prompt_value(prompt, "injection_position", "position"),
        "depth": _prompt_value(prompt, "injection_depth", "depth"),
        "order": _prompt_value(prompt, "injection_order", "order"),
        "trigger": _prompt_value(prompt, "injection_trigger", "trigger"),
        "text": prompt.get("content"),
        "content": prompt.get("content"),
        "raw": prompt,
    }


def _parse_preset(raw: bytes, filename: str, snapshot: Any) -> dict[str, Any]:
    result = _base_result(raw, filename, "preset", snapshot)
    result["prompt_definitions"] = []
    result["prompt_groups"] = []
    result["parameters"] = {}
    result["summary"].update(
        {
            "format_variant": "unsupported",
            "prompt_count": 0,
            "group_count": 0,
            "preview_group_id": None,
            "preview_order_count": 0,
            "enabled_count": 0,
            "disabled_count": 0,
            "connection_field_count": 0,
        }
    )
    if not isinstance(snapshot, dict) or not isinstance(snapshot.get("prompts"), list):
        _issue(
            result,
            "unsupported_preset_variant",
            "当前支持含 prompts 数组与 prompt_order 分组的完整聊天补全预设；此 Prompts 导出或其它层次变体保留原件，尚未解释为生效顺序。",
            record_id="preset",
            requires_selection=True,
        )
        return result

    result["parameters"] = {
        key: snapshot[key] for key in _PARAMETER_KEYS if key in snapshot
    }
    result["summary"]["parameters"] = dict(result["parameters"])
    result["summary"]["connection_field_count"] = sum(
        1 for key in _CONNECTION_KEYS if key in snapshot
    )
    prompts = snapshot["prompts"]
    definitions: dict[str, list[dict[str, Any]]] = {}
    for index, prompt in enumerate(prompts):
        record_id = f"prompt:{index}"
        if not isinstance(prompt, dict):
            result["prompt_definitions"].append(
                {
                    "record_type": "preset_prompt",
                    "record_id": record_id,
                    "source_prompt_index": index,
                    "raw": prompt,
                }
            )
            _issue(
                result, "unknown_prompt_shape", "此提示词定义不是对象；原值已保留。",
                record_id=record_id, requires_selection=True,
            )
            continue
        projection = _project_prompt(prompt, record_id=record_id, source_index=index)
        result["prompt_definitions"].append(projection)
        identifier = prompt.get("identifier")
        if not isinstance(identifier, str) or not identifier:
            _issue(
                result, "missing_prompt_identifier", "提示词缺少有效 identifier；原定义已保留。",
                record_id=record_id, requires_selection=True,
            )
        else:
            prior = definitions.setdefault(identifier, [])
            if prior:
                _issue(
                    result,
                    "duplicate_prompt_identifier",
                    "多个提示词定义共用 identifier；全部定义保留，排序引用需要选择。",
                    record_id=record_id,
                    requires_selection=True,
                )
            prior.append(projection)
        if "content" in prompt:
            _check_text(result, prompt["content"], record_id=record_id, field="content")

    result["summary"]["prompt_count"] = len(prompts)
    prompt_order = snapshot.get("prompt_order")
    if not isinstance(prompt_order, list):
        _issue(
            result,
            "unsupported_preset_variant",
            "预设缺少原生 prompt_order 分组；仅 Prompts 导出与嵌套变体保留原件，尚未解释为生效顺序。",
            record_id="preset",
            requires_selection=True,
        )
        return result
    result["summary"]["format_variant"] = "chat_completion_preset"
    seen_group_ids: set[tuple[type, Any]] = set()
    groups_100000: list[dict[str, Any]] = []
    groups_100001: list[dict[str, Any]] = []
    for group_index, group in enumerate(prompt_order):
        group_id = f"prompt_group:{group_index}"
        group_preview: dict[str, Any] = {
            "record_id": group_id,
            "source_group_index": group_index,
            "character_id": group.get("character_id") if isinstance(group, dict) else None,
            "raw": group,
            "records": [],
            "selected_for_preview": False,
        }
        result["prompt_groups"].append(group_preview)
        if not isinstance(group, dict) or not isinstance(group.get("order"), list):
            _issue(
                result, "unknown_prompt_order_group", "提示词分组缺少 order 数组；原值已保留。",
                record_id=group_id, requires_selection=True,
            )
            continue
        character_id = group.get("character_id")
        if isinstance(character_id, bool) or not isinstance(character_id, (int, str)):
            _issue(
                result, "missing_prompt_group_id", "排序分组缺少可识别的 character_id；原值已保留。",
                record_id=group_id, requires_selection=True,
            )
        else:
            identity = (type(character_id), character_id)
            if identity in seen_group_ids:
                _issue(
                    result, "duplicate_prompt_group", "同一 character_id 出现多个分组；全部分组独立保留。",
                    record_id=group_id, requires_selection=True,
                )
            seen_group_ids.add(identity)
            if character_id in (100000, "100000"):
                groups_100000.append(group_preview)
            elif character_id in (100001, "100001"):
                groups_100001.append(group_preview)
        seen_order_identifiers: set[str] = set()
        for order_index, item in enumerate(group["order"]):
            record_id = f"prompt_order:{group_index}:{order_index}"
            identifier = item.get("identifier") if isinstance(item, dict) else None
            candidates = definitions.get(identifier, []) if isinstance(identifier, str) else []
            if len(candidates) == 1:
                ordered = dict(candidates[0])
                ordered["record_id"] = record_id
            else:
                ordered = {
                    "record_type": "preset_prompt",
                    "record_id": record_id,
                    "source_prompt_index": None,
                    "identifier": identifier,
                    "name": None,
                    "role": None,
                    "marker": None,
                    "enabled": None,
                    "position": None,
                    "depth": None,
                    "order": None,
                    "trigger": None,
                    "text": None,
                    "content": None,
                    "raw": None,
                }
            ordered.update(
                {
                    "source_group_index": group_index,
                    "group_character_id": character_id,
                    "prompt_order_index": order_index,
                    "order_raw": item,
                }
            )
            if isinstance(item, dict) and "enabled" in item:
                ordered["enabled"] = item["enabled"]
            group_preview["records"].append(ordered)
            if not isinstance(identifier, str) or not identifier:
                _issue(
                    result, "missing_prompt_order_identifier", "排序项缺少有效 identifier；原排序项已保留。",
                    record_id=record_id, requires_selection=True,
                )
                continue
            if identifier in seen_order_identifiers:
                _issue(
                    result, "duplicate_prompt_order_item", "此分组的排序重复引用同一 identifier；各位置均保留。",
                    record_id=record_id, requires_selection=True,
                )
            seen_order_identifiers.add(identifier)
            if not candidates:
                _issue(
                    result, "missing_prompt_reference", "排序引用在 prompts 中没有对应定义；原引用已保留。",
                    record_id=record_id, requires_selection=True,
                )
            elif len(candidates) > 1:
                ordered["definition_candidates"] = [candidate["raw"] for candidate in candidates]
                ordered["definition_candidate_indices"] = [
                    candidate["source_prompt_index"] for candidate in candidates
                ]
                _issue(
                    result, "ambiguous_prompt_reference", "排序引用对应多个定义；尚未选择其中一条作为正文。",
                    record_id=record_id, requires_selection=True,
                )
        _annotate_preset_sections(group_preview["records"])

    result["summary"]["group_count"] = len(result["prompt_groups"])
    resolved_group = resolve_preset_order_group(prompt_order)
    selected = (
        next((g for g in result["prompt_groups"] if g["raw"] is resolved_group), None)
        if resolved_group is not None
        else None
    )
    if selected is not None:
        selected["selected_for_preview"] = True
        result["records"] = list(selected["records"])
        result["summary"]["preview_group_id"] = selected["character_id"]
    else:
        ambiguous = len(groups_100000) > 1 or (not groups_100000 and len(groups_100001) > 1)
        _issue(
            result,
            "ambiguous_preset_group" if ambiguous else "missing_preset_preview_group",
            "存在多个同编号标准提示词分组；全部分组已保留，需确认预览组。"
            if ambiguous
            else "没有唯一的 100000/100001 主顺序组，也无法唯一确定生效分组；全部分组已保留，需选择预览组。",
            record_id="preset",
            requires_selection=True,
        )
    result["summary"].update(
        {
            "preview_order_count": len(result["records"]),
            "enabled_count": sum(1 for record in result["records"] if record.get("enabled") is True),
            "disabled_count": sum(1 for record in result["records"] if record.get("enabled") is False),
        }
    )
    return result


def parse_native(
    raw: bytes, *, filename: str, kind: str | None = None
) -> dict[str, Any]:
    """Return an unadopted, loss-preserving native-format preview.

    Expected input/format failures raise NativeImportError (a ValueError) with
    code/detail.  Recoverable row, field and compatibility issues are returned
    in issues.  requires_selection marks an unresolved source/format choice,
    never a completed save, application, execution, or ST-equivalent request.
    """
    if not isinstance(raw, bytes):
        raise NativeImportError("invalid_input", "请传入原始 bytes 文件内容。")
    if not isinstance(filename, str):
        raise NativeImportError("invalid_filename", "文件显示名需要是字符串。")
    if kind is not None and (not isinstance(kind, str) or kind not in SUPPORTED_KINDS):
        raise NativeImportError(
            "unsupported_kind", "请选择 chat、worldbook、character 或 preset 格式。"
        )
    if len(raw) > MAX_SOURCE_BYTES:
        raise NativeImportError(
            "source_too_large", "原件超过 32 MiB；请选择需要的范围或按组导出后再预览。"
        )
    if raw.startswith(PNG_SIGNATURE):
        if kind is not None and kind != "character":
            raise NativeImportError("kind_mismatch", "传入的是 PNG 人物卡，请按 character 格式预览。")
        return _parse_png_character(raw, filename)
    if raw.startswith(b"\x89PNG"):
        raise NativeImportError("invalid_png", "PNG 文件签名不完整或不正确。")

    text = _decode_utf8(raw)
    if not text.strip():
        raise NativeImportError("empty_source", "文件没有可读取的原生记录。")
    if kind == "chat":
        return _parse_chat(raw, filename, text)
    try:
        snapshot = _load_json(text)
    except NativeImportError as exc:
        if kind is not None:
            raise
        candidate = _parse_chat(raw, filename, text)
        if candidate["summary"]["recognizable_record_count"]:
            return candidate
        raise NativeImportError(
            "unrecognized_format", "无法识别原生 ST 格式；请提供 JSONL 聊天、世界书、人物卡或完整预设。",
            line=exc.line, column=exc.column,
        ) from None
    selected_kind = kind or _infer_json_kind(snapshot)
    if selected_kind == "chat":
        return _parse_chat(raw, filename, text)
    if selected_kind == "worldbook":
        return _parse_worldbook(raw, filename, snapshot)
    if selected_kind == "character":
        return _parse_character(raw, filename, snapshot)
    if selected_kind == "preset":
        return _parse_preset(raw, filename, snapshot)
    raise NativeImportError(
        "unrecognized_format", "JSON 已读取，但形状无法识别；请明确选择 chat、worldbook、character 或 preset。"
    )
