"""Independent native-artifact library and durable small-theater records.

All writes stay below data_dir/sillytavern. Imported bytes are immutable source
versions; adopting a version changes only a theater branch. No DND session,
prompt-library binding, model connection, or source file is edited here.
"""
from __future__ import annotations

import base64
import binascii
from copy import deepcopy
import hashlib
import html
import json
from pathlib import Path
import re
import time
import uuid

from atomic_io import path_lock, read_bytes, write_bytes_atomic

from .host import HostError
from .sillytavern_import import (
    MAX_RECORD_CHARACTERS,
    MAX_SOURCE_BYTES,
    NativeImportError,
    parse_native,
    resolve_preset_order_group,
)
from .sillytavern_sqlite import SillyTavernRepository, ScopedState, Codec


SCHEMA = "sillytavern-store/1"
_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,159}$")
_PRIVATE = re.compile(r"(?:\bnsfw\b|\bprivate\b|\bexplicit\b|成人|色情|私密|私人)", re.I)
# Source identifiers reviewed by root on 2026-11-03. These are metadata
# mappings for the ordinary adaptation layer, not content classification.
_CHIMERA_REVIEWED_PRIVATE_IDS = frozenset((
    "nsfw",
    "5a3c3f41-0aa5-4c39-ab7a-648e7dced139",
    "7958a071-ba1a-4709-8ede-8308256ebc17",
    "bc60ff7f-9a47-4856-98b3-0c0e9f0af9f2",
    "97d7530b-c623-4726-908f-61c7910d2b2f",
    "6fd2126c-4620-43c6-b5a2-61e63556e952",
    "dd1a34d1-e1ca-43bb-bea6-418a76e574ac",
    "425f2151-6cbb-4313-837c-6bb86e27691f",
))
_CHIMERA_REVIEWED_JAILBREAK_TITLE = "⚙️ 核心：叙事纪律（勿软化勿回避）"


def now():
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


def new_id(prefix):
    return prefix + uuid.uuid4().hex


def fail(code, detail, status=422, **extra):
    raise HostError(code, status, detail, **extra)


def identity(value, label="身份"):
    if not isinstance(value, str) or not _ID.fullmatch(value):
        fail("ST_INVALID_ID", label + "不是有效的本地记录编号。")
    return value


def json_bytes(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")


def prompt_privacy(record):
    raw = record.get("raw") or {}
    identifier_value, name = record.get("identifier"), record.get("name")
    reviewed = isinstance(identifier_value, str) and (
        identifier_value in _CHIMERA_REVIEWED_PRIVATE_IDS
        or (identifier_value == "jailbreak" and name == _CHIMERA_REVIEWED_JAILBREAK_TITLE))
    marked = bool(isinstance(raw, dict) and raw.get("nsfw") is True)
    labels = [identifier_value, name]
    marked = reviewed or marked or any(isinstance(x, str) and _PRIVATE.search(x) for x in labels)
    return {"private_candidate": bool(marked),
            "classification": "private_pending_review" if marked else "needs_manual_review",
            "classification_basis": ("reviewed Chimera identifier/exact-title metadata mapping (2026-11-03); content not classified"
                                     if reviewed else "identifier/name/nsfw metadata only; content not classified")}


def memory_pages(parsed):
    """Only memoryManager v4 pages are understood, without embeddings/recalls."""
    if parsed.get("kind") != "chat":
        return []
    snapshots = parsed.get("snapshot") or []
    if not snapshots or not isinstance(snapshots[0], dict):
        return []
    metadata = snapshots[0].get("chat_metadata")
    manager = metadata.get("memoryManager") if isinstance(metadata, dict) else None
    if not isinstance(manager, dict) or manager.get("version") != 4:
        return []
    pages = manager.get("pages")
    if not isinstance(pages, list):
        return []
    result = []
    for index, page in enumerate(pages):
        if not isinstance(page, dict) or not isinstance(page.get("content"), str):
            continue
        native_id = page.get("id")
        page_id = native_id if isinstance(native_id, str) and native_id else "memory-page:" + str(index)
        result.append({"page_id": page_id, "source_index": index,
                       "title": page.get("title"), "date": page.get("date"),
                       "text": page["content"], "character_count": len(page["content"]),
                       "sourceMessages": deepcopy(page.get("sourceMessages", [])),
                       "sourceDates": deepcopy(page.get("sourceDates", [])),
                       "raw": deepcopy(page)})
    return result


def author_note_metadata(parsed):
    """Project only the native note anchor, never its unselected prose."""
    rows = (parsed or {}).get("snapshot") or []
    header = rows[0] if isinstance(rows, list) and rows and isinstance(rows[0], dict) else {}
    metadata = header.get("chat_metadata") if isinstance(header.get("chat_metadata"), dict) else {}
    defaults = {"note_interval": 1, "note_position": 1, "note_depth": 4, "note_role": 0}
    result = {key: deepcopy(metadata.get(key, default)) for key, default in defaults.items()}
    result["origins"] = {key: "chat_metadata." + key if key in metadata else "local_default" for key in defaults}
    prompt = metadata.get("note_prompt")
    result.update(note_prompt_present=isinstance(prompt, str) and bool(prompt),
                  note_prompt_character_count=len(prompt) if isinstance(prompt, str) else 0,
                  note_prompt_adopted=False, slot_content="empty",
                  detail="只采用位置/岗位元数据；未选择的note_prompt正文没有注入。")
    return result


def safe_record(record, *, include_text=True):
    keys = ("record_type", "record_id", "source_line", "name", "is_user", "is_system", "send_date",
            "field", "slot", "source_field", "uid", "comment", "key", "keysecondary", "source_settings",
            "identifier", "role", "marker", "enabled", "position", "depth", "order", "trigger",
            "prompt_order_index", "group_character_id", "source_prompt_index",
            "is_divider", "section_id", "section_title", "section_exclusive")
    dto = {key: deepcopy(record[key]) for key in keys if key in record}
    text = record.get("text")
    dto["character_count"] = len(text) if isinstance(text, str) else 0
    if record.get("record_type") == "preset_prompt":
        dto.update(prompt_privacy(record))
        dto["text_available_on_read"] = isinstance(text, str)
        if include_text and isinstance(text, str):
            # The preset copy editor needs every prompt body; this is the same
            # local read surface already used for chat/worldbook records.
            dto["text"] = text
            dto["content"] = text
    elif include_text and isinstance(text, str):
        dto["text"] = text
    if record.get("record_type") == "worldbook_entry":
        raw = record.get("raw") if isinstance(record.get("raw"), dict) else {}
        extensions = raw.get("extensions") if isinstance(raw.get("extensions"), dict) else {}
        dto["vectorized"] = raw.get("vectorized", extensions.get("vectorized")) is True
    return dto


_HEADING = re.compile(r"^#{1,6}\s+(.+)$")
_MARKUP = re.compile(r"[*_`~]+")
_TAGS = re.compile(r"<[^>]+>")


def _outline_title_parts(text):
    """(label, has_heading): first Markdown heading, else the first non-empty line."""
    if not isinstance(text, str):
        return "", False
    lines = text.splitlines()
    fenced = False
    for line in lines[:80]:
        stripped = line.strip()
        if stripped.startswith("```"):
            fenced = not fenced
            continue
        if fenced or not stripped or stripped.startswith("<!--"):
            continue
        heading = _HEADING.match(stripped)
        if heading:
            return _clean_title(heading.group(1)), True
    fenced = False
    for line in lines[:40]:
        stripped = line.strip()
        if stripped.startswith("```"):
            fenced = not fenced
            continue
        if fenced or not stripped or stripped.startswith("<!--"):
            continue
        return _clean_title(stripped), False
    return "", False


def outline_title(text):
    return _outline_title_parts(text)[0]


def _message_line(message):
    ref = message.get("source_ref") or {}
    value = ref.get("source_line")
    if isinstance(value, int):
        return value
    match = re.match(r"line:(\d+)$", str(ref.get("record_id") or ""))
    return int(match.group(1)) if match else None


def sorted_by_source_line(messages):
    """Original-file order; messages without a source line stay at the end."""
    decorated = [(_message_line(message), index, message) for index, message in enumerate(messages)]
    decorated.sort(key=lambda row: (row[0] is None, row[0] if row[0] is not None else row[1], row[1]))
    return [message for _, _, message in decorated]


def _clean_title(value):
    value = _TAGS.sub("", _MARKUP.sub("", value))
    return re.sub(r"\s+", " ", value).strip()[:80]


def unique_branch_title(theater, base):
    """Keep branch labels distinct without changing the parent branch."""
    base = _clean_title(base) if isinstance(base, str) else ""
    base = base or "分支"
    titles = {item.get("title") for item in (theater.get("branches") or {}).values()}
    if base not in titles:
        return base[:200]
    stem = base[:190]
    index = 2
    while f"{stem} · {index}" in titles:
        index += 1
    return f"{stem} · {index}"[:200]


def source_ref(source, version):
    return {"source_id": source["source_id"], "version": version["version"],
            "kind": source["kind"], "filename": version["filename"]}


_NONBLOCKING_ISSUE_CODES = frozenset((
    "memory_metadata_present",
    "script_metadata_present",
    "missing_entry_uid",
    "unknown_swipes_shape",
))


def _optional_int(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        stripped = value.strip()
        if stripped and (stripped.isdigit() or (stripped.startswith("-") and stripped[1:].isdigit())):
            try:
                return int(stripped)
            except ValueError:
                return None
    return None


def _extract_display_regex_scripts(snapshot):
    """Extract enabled markdownOnly display regex rules from a character card snapshot.

    Read-only passthrough: never forwards TavernHelper_scripts, JS, or promptOnly
    rules, and never mutates stored card or message text.
    """
    if not isinstance(snapshot, dict):
        return []
    candidates = []
    data = snapshot.get("data")
    if isinstance(data, dict):
        ext = data.get("extensions")
        if isinstance(ext, dict) and isinstance(ext.get("regex_scripts"), list):
            candidates = ext["regex_scripts"]
    if not candidates:
        ext = snapshot.get("extensions")
        if isinstance(ext, dict) and isinstance(ext.get("regex_scripts"), list):
            candidates = ext["regex_scripts"]
    result = []
    for item in candidates:
        if not isinstance(item, dict):
            continue
        if item.get("disabled") is True:
            continue
        if item.get("markdownOnly") is not True:
            continue
        if item.get("promptOnly") is True:
            continue
        find_regex = item.get("findRegex")
        if not isinstance(find_regex, str) or not find_regex:
            continue
        replace_string = item.get("replaceString")
        if replace_string is None:
            replace_string = ""
        elif not isinstance(replace_string, str):
            continue
        raw_trim = item.get("trimStrings")
        trim_strings = [s for s in raw_trim if isinstance(s, str) and s] if isinstance(raw_trim, list) else []
        raw_placement = item.get("placement")
        if raw_placement is None:
            placement = None
        elif isinstance(raw_placement, list):
            placement = []
            for entry in raw_placement:
                num = _optional_int(entry)
                if num is not None:
                    placement.append(num)
        else:
            placement = []
        sub_regex = _optional_int(item.get("substituteRegex"))
        result.append({
            "id": item.get("id") if isinstance(item.get("id"), str) else "",
            "scriptName": item.get("scriptName") if isinstance(item.get("scriptName"), str) else "",
            "findRegex": find_regex,
            "replaceString": replace_string,
            "trimStrings": trim_strings,
            "placement": placement,
            "minDepth": _optional_int(item.get("minDepth")),
            "maxDepth": _optional_int(item.get("maxDepth")),
            "substituteRegex": sub_regex if sub_regex is not None else 0,
        })
    return result
_DEFAULTS_FIELDS_BY_KIND = {
    "character": frozenset((
        "auto_character_book", "disable_recursion", "disabled_record_ids", "entry_overrides",
        "default_direction", "default_hard_rules", "preferred_preset",
    )),
    "worldbook": frozenset(("audience", "disable_recursion", "disabled_record_ids", "entry_overrides")),
    "preset": frozenset(("enabled_prompt_ids", "direction", "hard_rules")),
    "chat": frozenset(),
}


def _recompute_requires_selection(parsed):
    png_chunks = {
        chunk.get("chunk_index"): chunk
        for chunk in (parsed.get("png_chunks") or [])
        if isinstance(chunk, dict)
    }
    for issue in parsed.get("issues") or []:
        if not isinstance(issue, dict):
            continue
        code = issue.get("code")
        if code in _NONBLOCKING_ISSUE_CODES:
            continue
        if code == "unsupported_png_text_chunk":
            chunk = png_chunks.get(issue.get("chunk_index")) or {}
            if chunk.get("keyword") not in ("chara", "ccv3"):
                continue
        return True
    return False


def _clean_defaults_id_list(value, label):
    if not isinstance(value, list) or any(not isinstance(item, str) or not item.strip() for item in value):
        fail("ST_SOURCE_DEFAULTS_INVALID", label + "需要非空字符串列表。")
    return list(dict.fromkeys(value))


def _clean_defaults_entry_overrides(value):
    if not isinstance(value, dict):
        fail("ST_SOURCE_DEFAULTS_INVALID", "条目默认覆盖需要对象映射。")
    cleaned = {}
    for record_id, values in value.items():
        if not isinstance(record_id, str) or not record_id.strip():
            fail("ST_SOURCE_DEFAULTS_INVALID", "条目默认覆盖的记录编号无效。")
        if values is None:
            continue
        if not isinstance(values, dict) or set(values) - {"position", "depth", "role", "order", "prevent_recursion", "exclude_recursion"}:
            fail("ST_SOURCE_DEFAULTS_INVALID", "条目默认覆盖只接受 position、depth、role、order、prevent_recursion 与 exclude_recursion。")
        item = {}
        if "position" in values:
            if type(values["position"]) is not int or not 0 <= values["position"] <= 6:
                fail("ST_SOURCE_DEFAULTS_INVALID", "默认覆盖位置需要 0 至 6 的整数。")
            item["position"] = values["position"]
        if "depth" in values:
            if type(values["depth"]) is not int or values["depth"] < 0:
                fail("ST_SOURCE_DEFAULTS_INVALID", "默认覆盖深度需要非负整数。")
            item["depth"] = values["depth"]
        if "role" in values:
            if values["role"] not in ("system", "user", "assistant"):
                fail("ST_SOURCE_DEFAULTS_INVALID", "默认覆盖岗位请选择 system、user 或 assistant。")
            item["role"] = values["role"]
        if "order" in values:
            if type(values["order"]) is not int:
                fail("ST_SOURCE_DEFAULTS_INVALID", "默认覆盖顺序需要整数。")
            item["order"] = values["order"]
        if "prevent_recursion" in values:
            if not isinstance(values["prevent_recursion"], bool):
                fail("ST_SOURCE_DEFAULTS_INVALID", "默认覆盖防递归需要布尔值。")
            item["prevent_recursion"] = values["prevent_recursion"]
        if "exclude_recursion" in values:
            if not isinstance(values["exclude_recursion"], bool):
                fail("ST_SOURCE_DEFAULTS_INVALID", "默认覆盖不被递归需要布尔值。")
            item["exclude_recursion"] = values["exclude_recursion"]
        if item:
            cleaned[record_id] = item
    return cleaned


def _clean_defaults_preferred_preset(value):
    if isinstance(value, str):
        return identity(value, "默认预设来源")
    if not isinstance(value, dict):
        fail("ST_SOURCE_DEFAULTS_INVALID", "默认预设需要来源编号或来源引用对象。")
    if set(value) - {"source_id", "version", "kind", "filename"}:
        fail("ST_SOURCE_DEFAULTS_INVALID", "默认预设引用包含不支持的字段。")
    cleaned = {"source_id": identity(value.get("source_id"), "默认预设来源")}
    if value.get("version") is not None:
        if type(value["version"]) is not int or value["version"] < 1:
            fail("ST_SOURCE_DEFAULTS_INVALID", "默认预设版本需要正整数。")
        cleaned["version"] = value["version"]
    if value.get("kind") is not None:
        if value["kind"] != "preset":
            fail("ST_SOURCE_DEFAULTS_INVALID", "默认预设的来源类型必须是 preset。")
        cleaned["kind"] = "preset"
    if value.get("filename") is not None:
        if not isinstance(value["filename"], str):
            fail("ST_SOURCE_DEFAULTS_INVALID", "默认预设文件名需要字符串。")
        cleaned["filename"] = value["filename"]
    return cleaned


class SillyTavernStore:
    def __init__(self, data_dir):
        self.root = Path(data_dir).resolve() / "sillytavern"
        self.root.mkdir(parents=True, exist_ok=True)
        self.repository = SillyTavernRepository(self.root)
        self.path = self.repository.path
        self.previews = {}

    def _state(self):
        fail("ST_STORAGE_SCOPE_REQUIRED", "请使用局部读取接口；完整存档仅通过显式导出读取。")

    def _save(self, state):
        fail("ST_STORAGE_SCOPE_REQUIRED", "请使用局部写事务；完整存档不再整体重写。")

    def read_state(self):
        fail("ST_STORAGE_SCOPE_REQUIRED", "请使用 read_scope；维护核对请显式调用 export_state。")

    def export_state(self):
        """Explicit maintenance-only legacy export; normal application code uses scopes."""
        return self.repository.export_state()

    def read_scope(self, scope=None, **options):
        return self.repository.read_scope(scope, **options)

    def edit_scope(self, scope=None, **options):
        return self.repository.edit_scope(scope, **options)

    def list_jobs(self, scope=None, *, statuses=(), owner=None):
        return self.repository.list_jobs(scope, statuses=statuses, owner=owner)

    def get_job(self, scope, request_id, *, detail=False):
        return self.repository.get_job(scope, request_id, detail=detail)

    def list_requests(self, payload):
        scope, offset, limit = payload.get("scope"), payload.get("offset", 0), payload.get("limit", 20)
        if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 20:
            fail("ST_INVALID_PAGE", "发送记录每页请选择1至20条，起始位置需要是非负整数。")
        state = self.read_scope(scope, messages=False, memory=False, director=False,
                                materials=False, receipts=False, sources=False, jobs="none")
        self.branch(state, scope)
        page = self.repository.request_page(scope, offset=offset, limit=limit)
        return {"ok": True, "scope": deepcopy(scope), **page,
                "items": [self.job_dto(job) for job in page["items"]]}

    def has_reply(self, scope, request_id, *, kind="actor"):
        return self.repository.has_reply(scope, request_id, kind=kind)

    @staticmethod
    def _replayed(previous, operation, payload):
        if previous is None:
            return None
        if previous["operation"] != operation or previous["payload"] != payload:
            fail("ST_REQUEST_ID_CONFLICT", "此操作编号已经用于另一份输入；请查询原操作或使用新编号。", 409,
                 request_id=payload["request_id"])
        return deepcopy(previous["result"]), False

    def replay(self, operation, payload):
        request_id = identity(payload.get("request_id"), "操作")
        return self._replayed(self.repository.request(request_id), operation, payload)

    def transact(self, operation, payload, edit, **options):
        request_id = identity(payload.get("request_id"), "操作")
        scope = options.pop("scope", None) or payload.get("scope") or payload.get("copy_from")
        job_ids = list(options.pop("job_ids", ()) or ())
        for key in ("source_request_id", "director_request_id"):
            if payload.get(key) and payload[key] not in job_ids:
                job_ids.append(payload[key])
        if operation in ("branch", "reroll"):
            options.setdefault("receipts", True)
        with self.repository.connection(write=True) as conn:
            replayed = self._replayed(self.repository._request(conn, Codec(conn), request_id), operation, payload)
            if replayed is not None:
                return replayed
            state = self.repository._load_scope(conn, scope, job_ids=job_ids, writable=True, **options)
            result = edit(state)
            state["requests"][request_id] = {"operation": operation, "payload": deepcopy(payload),
                                              "result": deepcopy(result), "saved_at": now()}
            state.flush()
            return result, True

    def _source(self, state, source_id, version=None, *, new_adoption=False):
        source_id = identity(source_id, "来源")
        source = state["sources"].get(source_id)
        if source is None:
            fail("ST_SOURCE_NOT_FOUND", "找不到这份小剧场来源。", 404)
        if new_adoption and source.get("archived"):
            fail("ST_SOURCE_ARCHIVED", "这份来源已归档；已有正文保留，不能再新采用。", 409)
        if type(version) is not int or version < 1:
            fail("ST_VERSION_REQUIRED", "请明确选择来源的保存版本。")
        found = next((item for item in source["versions"] if item["version"] == version), None)
        if found is None:
            fail("ST_VERSION_NOT_FOUND", "找不到这个来源版本。", 404)
        return source, found

    def _upgrade_snapshot_in_memory(self, parsed, source, version):
        kind = parsed.get("kind")
        filename = parsed.get("filename") or version.get("filename") or ""
        original_path = self._original(source["source_id"], version["version"])
        if kind == "preset":
            records = parsed.get("records") or []
            summary = parsed.get("summary") or {}
            issues = parsed.get("issues") or []
            needs_upgrade = (
                any(isinstance(rec, dict) and "section_id" not in rec for rec in records)
                or summary.get("preview_group_id") in (100001, "100001")
                or (
                    not records
                    and any(isinstance(i, dict) and i.get("code") == "missing_preset_preview_group" for i in issues)
                )
            )
            if needs_upgrade and original_path.is_file():
                try:
                    return parse_native(read_bytes(original_path), filename=filename or "preset.json", kind="preset")
                except (OSError, NativeImportError):
                    pass
            return parsed
        if kind in ("worldbook", "character"):
            issues = parsed.get("issues") or []
            if (
                kind == "worldbook"
                and any(isinstance(i, dict) and i.get("code") == "unknown_worldbook_entries_shape" for i in issues)
                and original_path.is_file()
            ):
                try:
                    parsed = parse_native(
                        read_bytes(original_path), filename=filename or "worldbook.json", kind="worldbook"
                    )
                    issues = parsed.get("issues") or []
                except (OSError, NativeImportError):
                    pass
            if (
                kind == "character"
                and any(isinstance(i, dict) and i.get("code") == "png_card_copies_differ" for i in issues)
                and original_path.is_file()
            ):
                try:
                    parsed = parse_native(
                        read_bytes(original_path), filename=filename or "character.png", kind="character"
                    )
                    issues = parsed.get("issues") or []
                except (OSError, NativeImportError):
                    pass
            if any(isinstance(i, dict) and i.get("code") == "record_too_long" for i in issues):
                by_id = {
                    rec.get("record_id"): rec
                    for rec in (parsed.get("records") or [])
                    if isinstance(rec, dict) and rec.get("record_id")
                }
                kept = []
                removed = False
                for issue in issues:
                    if isinstance(issue, dict) and issue.get("code") == "record_too_long":
                        rec = by_id.get(issue.get("record_id"))
                        text = rec.get("text") if isinstance(rec, dict) else None
                        if isinstance(text, str) and len(text) <= MAX_RECORD_CHARACTERS:
                            removed = True
                            continue
                        if (
                            rec is None
                            and isinstance(issue.get("characters"), int)
                            and issue["characters"] <= MAX_RECORD_CHARACTERS
                        ):
                            removed = True
                            continue
                    kept.append(issue)
                if removed:
                    parsed["issues"] = kept
                    parsed["requires_selection"] = _recompute_requires_selection(parsed)
        return parsed

    def parsed(self, state, ref, *, new_adoption=False):
        if not isinstance(ref, dict):
            fail("ST_SOURCE_REQUIRED", "请选择已保存的来源与版本。")
        source, version = self._source(state, ref.get("source_id"), ref.get("version"),
                                       new_adoption=new_adoption)
        path = self.root / "sources" / source["source_id"] / str(version["version"]) / "snapshot.json"
        try:
            parsed = json.loads(read_bytes(path).decode("utf-8"))
        except (OSError, ValueError, UnicodeError):
            fail("ST_SOURCE_SNAPSHOT_UNREADABLE", "这份来源的解析快照无法读取；原件保留。", 409)
        parsed = self._upgrade_snapshot_in_memory(parsed, source, version)
        return parsed, source_ref(source, version)

    def _original(self, source_id, version):
        return self.root / "sources" / source_id / str(version) / "original.bin"

    def _diff(self, old, new, base_version=None):
        prior = {x.get("record_id"): x for x in old.get("records", [])} if old else {}
        current = {x.get("record_id"): x for x in new.get("records", [])}
        def item(key, value):
            return {"record_id": key, "name": value.get("name") or value.get("comment"),
                    "source_line": value.get("source_line")}
        return {"base_version": base_version,
                "added": [item(key, value) for key, value in current.items() if key not in prior],
                "changed": [item(key, value) for key, value in current.items()
                            if key in prior and value != prior[key]],
                "removed": [item(key, value) for key, value in prior.items() if key not in current],
                "snapshot_changed": old is not None and old.get("snapshot") != new.get("snapshot")}

    def preview(self, payload):
        filename = payload.get("filename")
        encoded = payload.get("content_base64")
        if not isinstance(filename, str) or not filename or not isinstance(encoded, str):
            fail("ST_PREVIEW_INPUT", "请从文件选择器选择 JSONL、JSON 或 PNG 原件。")
        filename = filename.replace("\\", "/").rsplit("/", 1)[-1]
        if len(encoded) > ((MAX_SOURCE_BYTES + 2) // 3) * 4 + 8:
            fail("ST_SOURCE_TOO_LARGE", "原件超过32 MiB；请选择范围或分组导出。")
        try:
            raw = base64.b64decode(encoded, validate=True)
        except (binascii.Error, ValueError):
            fail("ST_INVALID_BASE64", "所选原件的传输内容不完整，请重新选择。")
        try:
            parsed = parse_native(raw, filename=filename, kind=payload.get("kind") or None)
        except NativeImportError as exc:
            fail("ST_" + exc.code.upper(), exc.detail)
        target = payload.get("source_id")
        old = None
        base_version = None
        reused = None
        with path_lock(self.path):
            state = self.read_scope()
            if target is not None:
                target = identity(target, "来源")
                source = state["sources"].get(target)
                if source is None or source.get("kind") != parsed["kind"]:
                    fail("ST_SOURCE_KIND_CONFLICT", "重导来源不存在或种类不同，请选择对应来源。")
                if source.get("archived"):
                    fail("ST_SOURCE_ARCHIVED", "该来源已归档，不能再保存新版本。", 409)
                base_version = source["versions"][-1]["version"]
                old, _ = self.parsed(state, {"source_id": target, "version": base_version})
                candidates = [source]
            else:
                candidates = [source for source in state["sources"].values()
                              if not source.get("archived") and source["kind"] == parsed["kind"]
                              and any(v["filename"] == filename for v in source["versions"])]
            for source in candidates:
                for version in source["versions"]:
                    if (target is not None or version["filename"] == filename):
                        try:
                            same = read_bytes(self._original(source["source_id"], version["version"])) == raw
                        except OSError:
                            same = False
                        if same:
                            reused = source_ref(source, version)
                            break
                if reused:
                    break
            if target is None and reused is None and len(candidates) == 1:
                comparison = candidates[0]
                base_version = comparison["versions"][-1]["version"]
                old, _ = self.parsed(state, {"source_id": comparison["source_id"], "version": base_version})
        preview_id = new_id("pv-")
        with path_lock(self.path):
            self.previews[preview_id] = {"parsed": parsed, "target": target, "reused": reused,
                                         "base_version": base_version, "created_at": now()}
        issues = deepcopy(parsed.get("issues", []))
        pages = memory_pages(parsed)
        return {"ok": True, "preview_id": preview_id, "kind": parsed["kind"],
                "summary": deepcopy(parsed.get("summary", {})), "issues": issues,
                "records": [safe_record(x) for x in parsed.get("records", [])],
                "memory_pages": [{k: deepcopy(v) for k, v in page.items() if k not in ("text", "raw")}
                                 for page in pages],
                "diff": self._diff(old, parsed, base_version),
                "reused_source": reused, "requires_selection": bool(parsed.get("requires_selection")),
                "author_note": author_note_metadata(parsed) if parsed["kind"] == "chat" else None,
                "status": "preview_not_saved", "original": {"byte_count": len(raw), "stored": False}}

    def save_preview(self, payload):
        def edit(state):
            preview = self.previews.get(payload.get("preview_id"))
            if preview is None:
                fail("ST_PREVIEW_EXPIRED", "这个预览不在当前进程中，请重新选择原件；旧保存仍在。", 409)
            parsed = preview["parsed"]
            if preview["reused"]:
                source, version = self._source(state, preview["reused"]["source_id"],
                                               preview["reused"]["version"], new_adoption=True)
                return {"ok": True, "source": source_ref(source, version), "reused": True,
                        "status": "saved_not_adopted"}
            target = preview["target"]
            if target:
                source = state["sources"][target]
                if source.get("archived"):
                    fail("ST_SOURCE_ARCHIVED", "该来源已归档，不能再保存新版本。", 409)
                if source["versions"][-1]["version"] != preview["base_version"]:
                    fail("ST_SOURCE_VERSION_CONFLICT", "该来源已经保存了新版，请重新预览差异。", 409)
                version_number = source["versions"][-1]["version"] + 1
            else:
                target = new_id("src-")
                source = {"source_id": target, "kind": parsed["kind"], "archived": False, "versions": []}
                state["sources"][target] = source
                version_number = 1
            location = self.root / "sources" / target / str(version_number)
            location.mkdir(parents=True, exist_ok=True)
            frozen = {key: deepcopy(value) for key, value in parsed.items() if key != "original_bytes"}
            write_bytes_atomic(location / "original.bin", parsed["original_bytes"])
            write_bytes_atomic(location / "snapshot.json", json_bytes(frozen))
            version = {"version": version_number, "filename": parsed["filename"],
                       "summary": deepcopy(parsed.get("summary", {})), "issues": deepcopy(parsed.get("issues", [])),
                       "byte_count": len(parsed["original_bytes"]), "saved_at": now(),
                       "requires_selection": bool(parsed.get("requires_selection"))}
            source["versions"].append(version)
            return {"ok": True, "source": source_ref(source, version), "reused": False,
                    "status": "saved_not_adopted"}
        return self.transact("save", payload, edit)[0]

    def preset_edit(self, payload):
        """Save an edited copy of a standard preset as a new source version."""
        def edit(state):
            source_id = identity(payload.get("source_id"), "预设来源")
            source = state["sources"].get(source_id)
            if source is None:
                fail("ST_SOURCE_NOT_FOUND", "找不到这份预设。", 404)
            if source.get("kind") != "preset":
                fail("ST_PRESET_REQUIRED", "只有预设来源可以编辑。")
            if source.get("archived"):
                fail("ST_SOURCE_ARCHIVED", "这份预设已归档，不能编辑新版本。", 409)
            base_version = payload.get("base_version")
            if type(base_version) is not int or base_version < 1:
                fail("ST_VERSION_REQUIRED", "请明确选择要编辑的预设版本。")
            version = next((item for item in source["versions"] if item["version"] == base_version), None)
            if version is None:
                fail("ST_VERSION_NOT_FOUND", "找不到这个预设版本。", 404)
            if source["versions"][-1]["version"] != base_version:
                fail("ST_SOURCE_VERSION_CONFLICT", "预设已经保存了新版，请重新打开后再编辑。", 409)
            try:
                original = json.loads(read_bytes(self._original(source_id, base_version)).decode("utf-8"))
            except (OSError, ValueError, UnicodeError):
                fail("ST_PRESET_UNREADABLE", "预设原件无法读取；未写入新版本。", 409)
            if (not isinstance(original, dict) or not isinstance(original.get("prompts"), list)
                    or not isinstance(original.get("prompt_order"), list)):
                fail("ST_PRESET_VARIANT_UNSUPPORTED", "这个预设不是标准 prompts + prompt_order 结构，暂不能编辑。", 409)
            target = resolve_preset_order_group(original["prompt_order"])
            if target is None or not isinstance(target.get("order"), list):
                fail("ST_PRESET_GROUP_UNRESOLVED", "预设没有可唯一确定的主顺序组，暂不能编辑。", 409)
            target_order_snapshot = deepcopy(target["order"])
            target_cid = target.get("character_id")
            standard_ids = (100000, "100000", 100001, "100001")
            target_is_standard = not isinstance(target_cid, bool) and target_cid in standard_ids
            sync_group_indices = []
            for idx, group in enumerate(original["prompt_order"]):
                if not isinstance(group, dict) or not isinstance(group.get("order"), list):
                    continue
                cid = group.get("character_id")
                group_is_standard = not isinstance(cid, bool) and cid in standard_ids
                if (
                    group is target
                    or (target_is_standard and group_is_standard)
                    or group.get("order") == target_order_snapshot
                ):
                    sync_group_indices.append(idx)
            prompts = original["prompts"]
            definitions = {}
            for index, prompt in enumerate(prompts):
                if not isinstance(prompt, dict):
                    fail("ST_PRESET_VARIANT_UNSUPPORTED", "预设含非对象提示词，暂不能编辑。", 409)
                identifier = prompt.get("identifier")
                if not isinstance(identifier, str) or not identifier:
                    fail("ST_PRESET_IDENTIFIER_MISSING", "预设里有提示词缺少 identifier，暂不能编辑。", 409)
                if identifier in definitions:
                    fail("ST_PRESET_AMBIGUOUS", "预设里有重复 identifier，暂不能安全编辑。", 409)
                definitions[identifier] = (index, prompt)
            target_ids = []
            for item in target["order"]:
                if not isinstance(item, dict) or not isinstance(item.get("identifier"), str):
                    fail("ST_PRESET_ORDER_INVALID", "预设顺序项不完整，暂不能编辑。", 409)
                if item["identifier"] in target_ids:
                    fail("ST_PRESET_ORDER_AMBIGUOUS", "预设顺序里有重复条目，暂不能编辑。", 409)
                target_ids.append(item["identifier"])
            entries = payload.get("entries")
            if not isinstance(entries, list) or not entries:
                fail("ST_PRESET_EDIT_EMPTY", "请至少保留一条提示词。")
            seen = set()
            incoming = []
            added = []
            for entry in entries:
                if not isinstance(entry, dict):
                    fail("ST_PRESET_EDIT_INVALID", "提示词条目格式不正确。")
                identifier = entry.get("identifier")
                if not isinstance(identifier, str) or not identifier:
                    identifier = new_id("custom-")
                if identifier in seen:
                    fail("ST_PRESET_EDIT_DUPLICATE", "新增或编辑后的 identifier 重复：" + identifier)
                seen.add(identifier)
                original_def = definitions.get(identifier)
                if identifier not in target_ids and original_def is None:
                    added.append(identifier)
                incoming.append((identifier, entry, original_def))
            if not any(identifier in target_ids for identifier, _entry, _def in incoming):
                fail("ST_PRESET_EDIT_EMPTY", "请至少保留一条原有提示词。")
            deleted = [identifier for identifier in target_ids if identifier not in seen]
            for identifier in deleted:
                definition = definitions.get(identifier)
                if definition and definition[1].get("marker") is True:
                    fail("ST_PRESET_MARKER_PROTECTED", "系统标记不能删除：" + identifier)
            deleted_set = set(deleted)
            for identifier, entry, original_def in incoming:
                if identifier in target_ids and original_def is None:
                    fail("ST_PRESET_PROMPT_UNRESOLVED", "预设顺序引用了不存在的提示词：" + identifier)
                prompt = original_def[1] if original_def else None
                if prompt is not None and prompt.get("marker") is True:
                    if entry.get("content") not in (None, prompt.get("content")):
                        fail("ST_PRESET_MARKER_PROTECTED", "系统标记不能改正文：" + identifier)
                    prompt["enabled"] = entry.get("enabled") is not False
                    continue
                if prompt is None:
                    prompt = {"identifier": identifier, "name": entry.get("name") or "新条目",
                              "content": entry.get("content") or "", "role": entry.get("role") or "system",
                              "marker": False, "enabled": entry.get("enabled") is not False,
                              "injection_position": 0, "injection_depth": 4, "injection_order": 100}
                    prompts.append(prompt)
                    definitions[identifier] = (len(prompts) - 1, prompt)
                else:
                    if "name" in entry:
                        prompt["name"] = entry.get("name")
                    if "content" in entry:
                        prompt["content"] = entry.get("content")
                    if "role" in entry:
                        prompt["role"] = entry.get("role")
                    if entry.get("enabled") is not None:
                        prompt["enabled"] = entry.get("enabled") is not False
                    prompt_key = "injection_position" if "injection_position" in prompt else (
                        "position" if "position" in prompt else "injection_position")
                    if entry.get("position") is not None:
                        prompt[prompt_key] = entry.get("position")
                    depth_key = "injection_depth" if "injection_depth" in prompt else (
                        "depth" if "depth" in prompt else "injection_depth")
                    if entry.get("depth") is not None:
                        prompt[depth_key] = entry.get("depth")
                    order_key = "injection_order" if "injection_order" in prompt else (
                        "order" if "order" in prompt else "injection_order")
                    if entry.get("order") is not None:
                        prompt[order_key] = entry.get("order")
            if deleted:
                original["prompts"] = [prompt for prompt in prompts
                                       if not (isinstance(prompt, dict) and prompt.get("identifier") in deleted_set)]
                for group in original["prompt_order"]:
                    if isinstance(group, dict) and isinstance(group.get("order"), list):
                        group["order"] = [item for item in group["order"]
                                          if not (isinstance(item, dict) and item.get("identifier") in deleted_set)]
            old_order = {item.get("identifier"): deepcopy(item) for item in target["order"] if isinstance(item, dict)}
            new_order = []
            for identifier, entry, _original_def in incoming:
                item = deepcopy(old_order.get(identifier)) or {}
                item["identifier"] = identifier
                item["enabled"] = entry.get("enabled") is not False
                new_order.append(item)
            for idx in sync_group_indices:
                original["prompt_order"][idx]["order"] = deepcopy(new_order)
            raw = json.dumps(original, ensure_ascii=False, indent=2, allow_nan=False).encode("utf-8")
            try:
                parsed = parse_native(raw, filename=version["filename"], kind="preset")
            except NativeImportError as exc:
                fail("ST_PRESET_EDIT_INVALID", "编辑后的预设无法重新解析：" + exc.detail)
            if resolve_preset_order_group(original["prompt_order"]) is None:
                fail("ST_PRESET_GROUP_UNRESOLVED", "编辑后没有可唯一确定的主顺序组。", 409)
            version_number = source["versions"][-1]["version"] + 1
            location = self.root / "sources" / source_id / str(version_number)
            location.mkdir(parents=True, exist_ok=True)
            frozen = {key: deepcopy(value) for key, value in parsed.items() if key != "original_bytes"}
            write_bytes_atomic(location / "original.bin", raw)
            write_bytes_atomic(location / "snapshot.json", json_bytes(frozen))
            saved = {"version": version_number, "filename": version["filename"],
                     "summary": deepcopy(parsed.get("summary", {})), "issues": deepcopy(parsed.get("issues", [])),
                     "byte_count": len(raw), "saved_at": now(),
                     "requires_selection": bool(parsed.get("requires_selection"))}
            source["versions"].append(saved)
            return {"ok": True, "source": source_ref(source, saved), "version": version_number,
                    "summary": deepcopy(parsed.get("summary", {})), "issues": deepcopy(parsed.get("issues", [])),
                    "added": added, "deleted": deleted}
        return self.transact("preset_edit", payload, edit)[0]

    def read_source(self, payload):
        state = self.read_scope()
        parsed, ref = self.parsed(state, payload)
        source, version = self._source(state, ref["source_id"], ref["version"])
        record_id = payload.get("record_id")
        page = next((x for x in memory_pages(parsed) if x["page_id"] == record_id), None)
        record = next((x for x in parsed.get("records", []) if x.get("record_id") == record_id
                       or x.get("identifier") == record_id), None)
        if record_id is not None and record is None and page is None:
            fail("ST_RECORD_NOT_FOUND", "这份来源中没有所选记录或摘要页。", 404)
        raw = (page or record or {}).get("raw", parsed.get("snapshot"))
        text = (page or record or {}).get("text")
        if not isinstance(text, str):
            text = json.dumps(raw, ensure_ascii=False, indent=2, allow_nan=False)
        result = {"ok": True, "source": ref, "record_id": record_id,
                "records": [safe_record(x) for x in parsed.get("records", [])],
                "memory_pages": [{k: deepcopy(v) for k, v in x.items() if k not in ("text", "raw")}
                                 for x in memory_pages(parsed)],
                "author_note": author_note_metadata(parsed) if parsed["kind"] == "chat" else None,
                "original": {"byte_count": version["byte_count"], "stored": True,
                             "format": "PNG bytes + decoded character snapshot" if version["filename"].lower().endswith(".png")
                             else "original bytes + complete parsed snapshot",
                             "detail": "原件独立保存；此处显示原解析数据，未执行脚本、连接或附件。"}}
        if payload.get("metadata_only") is not True:
            result.update(text=text, raw=deepcopy(raw))
        return result

    @staticmethod
    def branch(state, scope, *, strict=True):
        if not isinstance(scope, dict) or set(scope) != {"theater_id", "branch_id", "session_id"}:
            fail("ST_SCOPE_REQUIRED", "请先打开一个小剧场分支。")
        for key in scope:
            identity(scope[key], key)
        theater = state["theaters"].get(scope["theater_id"])
        branch = theater.get("branches", {}).get(scope["branch_id"]) if theater else None
        if branch is None:
            fail("ST_BRANCH_NOT_FOUND", "这个小剧场分支不存在。", 404)
        if strict and branch.get("session_id") != scope["session_id"]:
            fail("ST_STALE_SESSION", "此页面的打开会话已变化，请重新打开；原请求仍可按编号查询。", 409)
        return theater, branch

    @classmethod
    def writable(cls, state, payload):
        theater, branch = cls.branch(state, payload.get("scope"))
        if type(payload.get("expected_revision")) is not int or payload["expected_revision"] != branch["revision"]:
            fail("ST_REVISION_CONFLICT", "这个分支已有新保存，请刷新后继续；当前输入保留。", 409,
                 current_revision=branch["revision"])
        return theater, branch

    def _branch_list(self, theater, *, conn=None):
        if conn is None:
            with self.repository.connection() as opened:
                return self._branch_list(theater, conn=opened)
        counts = {row["branch_key"]: row["total"] for row in conn.execute(
            "SELECT branch_key,COUNT(*) AS total FROM branch_items WHERE theater_key=? AND kind='messages' GROUP BY branch_key",
            (theater["theater_id"],))}
        return [{"branch_id": item["branch_id"], "title": item["title"], "revision": item["revision"],
                 "parent_branch_id": item.get("parent_branch_id"), "message_total": counts.get(item["branch_id"], 0)}
                for item in theater["branches"].values()]

    def view(self, state, scope, *, offset=None, limit=20, query=None, strict=True):
        self.branch(state, scope, strict=strict)
        if type(limit) is not int or not 1 <= limit <= 20:
            fail("ST_INVALID_PAGE", "正文每页请选择1至20条。")
        if query is not None and not isinstance(query, str):
            fail("ST_INVALID_QUERY", "正文定位词需要是文字。")
        if offset is not None and (type(offset) is not int or offset < 0):
            fail("ST_INVALID_PAGE", "正文起始位置需要是非负整数。")
        if isinstance(state, ScopedState) and state.writable:
            # UI responses must reflect the same uncommitted records as the operation.
            # This is still inside its short transaction; a later error rolls it all back.
            state.flush()
            return self._database_view(state.connection, scope, offset=offset, limit=limit, query=query, strict=strict)
        with self.repository.connection() as conn:
            return self._database_view(conn, scope, offset=offset, limit=limit, query=query, strict=strict)

    def _display_regex_scripts(self, conn, codec, character_ref):
        if not isinstance(character_ref, dict):
            return []
        source_id = character_ref.get("source_id")
        version = character_ref.get("version")
        if not isinstance(source_id, str) or not _ID.match(source_id):
            return []
        if type(version) is not int or version < 1:
            return []
        row = conn.execute("SELECT data_json FROM sources WHERE source_key=?", (source_id,)).fetchone()
        if row is None:
            return []
        try:
            source = codec.loads(row[0])
        except (ValueError, TypeError):
            return []
        if not isinstance(source, dict) or source.get("kind") != "character":
            return []
        found = next((item for item in (source.get("versions") or []) if item.get("version") == version), None)
        if found is None:
            return []
        path = self.root / "sources" / source["source_id"] / str(found["version"]) / "snapshot.json"
        try:
            parsed = json.loads(read_bytes(path).decode("utf-8"))
        except (OSError, ValueError, UnicodeError):
            return []
        if not isinstance(parsed, dict):
            return []
        parsed = self._upgrade_snapshot_in_memory(parsed, source, found)
        return _extract_display_regex_scripts(parsed.get("snapshot"))

    def _database_view(self, conn, scope, *, offset=None, limit=20, query=None, strict=True):
        from .sillytavern_signposts import project_public_signposts
        state = self.repository._load_scope(conn, scope, messages=False, memory=True, director=True,
                                            materials=False, receipts=False, sources=False)
        theater, branch = self.branch(state, scope, strict=strict)
        jobs = [job for job in theater["jobs"].values() if job["scope"]["branch_id"] == branch["branch_id"]
                and job["status"] in ("queued", "running")]
        total_receipts = conn.execute("SELECT COUNT(*) FROM branch_items WHERE theater_key=? AND branch_key=? AND kind='receipts'",
                                      (scope["theater_id"], scope["branch_id"])).fetchone()[0]
        receipts = self.repository._items(conn, state.codec, scope["theater_id"], scope["branch_id"],
                                          "receipts", offset=max(0, total_receipts - 30), limit=30)
        return {"ok": True, "scope": deepcopy(scope), "revision": branch["revision"],
                "title": theater["title"], "branch_title": branch["title"],
                "branches": self._branch_list(theater, conn=conn), "selection": deepcopy(branch["selection"]),
                "arrangement": deepcopy(branch["arrangement"]),
                "display_regex_scripts": self._display_regex_scripts(
                    conn, state.codec, (branch.get("selection") or {}).get("character")
                ),
                **self.repository.page(conn, state.codec, scope, offset=offset, limit=limit, query=query),
                "director_messages": deepcopy(branch["director_messages"]),
                "active_job": self.job_dto(jobs[-1]) if jobs else None,
                "receipts": receipts, "warnings": deepcopy(branch["warnings"]),
                "memory": deepcopy(branch.get("memory") or {
                    "pages": [], "last_message_count": 0, "status": "idle", "error": None,
                    "updated_at": None, "interval": 2, "top_k": 10, "recent": 12}),
                "signposts": project_public_signposts(branch),
                "saved_at": branch.get("saved_at"), "effective_from": "subsequent_new_requests",
                "speech_script": branch.get("speech_script") is True}

    @classmethod
    def outline(cls, state, scope):
        """Lightweight chapter index for the reader rail; never sends body text."""
        _theater, branch = cls.branch(state, scope)
        items = []
        for index, message in enumerate(branch["messages"]):
            text = message.get("text") if isinstance(message.get("text"), str) else ""
            title, heading = _outline_title_parts(text)
            items.append({"index": index, "message_id": message.get("message_id"),
                          "role": message.get("role"), "origin": message.get("origin"),
                          "name": message.get("name") or "",
                          "title": title, "heading": heading, "line": _message_line(message),
                          "send_date": message.get("send_date"),
                          "hidden": message.get("hidden") is True, "character_count": len(text)})
        return {"ok": True, "scope": deepcopy(scope), "revision": branch["revision"],
                "message_total": len(items), "items": items}

    def get_outline(self, payload):
        scope = payload.get("scope")
        state = self.read_scope(scope, messages=False, memory=False, director=False,
                                materials=False, sources=False, jobs="none", receipts=False)
        _theater, branch = self.branch(state, scope)
        items = self.repository.outline(scope)
        return {"ok": True, "scope": deepcopy(scope), "revision": branch["revision"],
                "message_total": len(items), "items": items}

    def sort_messages(self, payload):
        """Reorder one branch by the original chat's line numbers; never drops a message."""
        def edit(state):
            _theater, branch = self.writable(state, payload)
            before = [message.get("message_id") for message in branch["messages"]]
            branch["messages"] = sorted_by_source_line(branch["messages"])
            changed = [message.get("message_id") for message in branch["messages"]] != before
            if changed:
                branch["revision"] += 1
                branch["saved_at"] = now()
                branch["receipts"].append({"operation": "sort_messages", "request_id": payload.get("request_id"),
                                           "revision": branch["revision"], "created_at": now(),
                                           "message_count": len(branch["messages"]), "sorted": True})
            offset = payload.get("offset")
            if type(offset) is not int or offset < 0:
                offset = None
            result = self.view(state, payload["scope"], offset=offset)
            result["sorted"] = changed
            return result
        return self.transact("sort_messages", payload, edit)[0]

    def update_source_defaults(self, state, source_id, patch_dict):
        """Safely validate and merge per-source global defaults inside a writable state."""
        if isinstance(state, ScopedState) and not state.writable:
            fail("ST_STORAGE_SCOPE_READ_ONLY", "修改来源全局默认需要使用可写事务。", 409)
        if not isinstance(state, dict) or not isinstance(state.get("sources"), dict):
            fail("ST_STORAGE_SCOPE_REQUIRED", "修改来源全局默认需要加载 sources 状态。", 409)
        source_id = identity(source_id, "来源")
        source = state["sources"].get(source_id)
        if source is None:
            fail("ST_SOURCE_NOT_FOUND", "找不到这份小剧场来源。", 404)
        if not isinstance(patch_dict, dict):
            fail("ST_SOURCE_DEFAULTS_INVALID", "来源默认配置需要对象格式。")
        kind = source.get("kind")
        allowed = _DEFAULTS_FIELDS_BY_KIND.get(kind)
        if allowed is None:
            fail("ST_SOURCE_DEFAULTS_INVALID", "未知来源类型，无法保存全局默认。")
        unknown = set(patch_dict) - allowed
        if unknown:
            fail("ST_SOURCE_DEFAULTS_INVALID", f"{kind} 来源不支持默认字段：{', '.join(sorted(unknown))}")
        merged = deepcopy(source.get("defaults") or {})
        if not isinstance(merged, dict):
            merged = {}
        for key, value in patch_dict.items():
            if value is None:
                merged.pop(key, None)
                continue
            if key in ("auto_character_book", "disable_recursion"):
                if not isinstance(value, bool):
                    fail("ST_SOURCE_DEFAULTS_INVALID", f"{key} 需要布尔值。")
                merged[key] = value
            elif key == "audience":
                if value not in ("author", "actor", "public"):
                    fail("ST_SOURCE_DEFAULTS_INVALID", "默认知情层请选择 author、actor 或 public。")
                merged[key] = value
            elif key in ("disabled_record_ids", "enabled_prompt_ids"):
                merged[key] = _clean_defaults_id_list(value, key)
            elif key == "entry_overrides":
                merged[key] = _clean_defaults_entry_overrides(value)
            elif key in ("default_direction", "default_hard_rules", "direction", "hard_rules"):
                if not isinstance(value, str) or len(value) > MAX_RECORD_CHARACTERS:
                    fail("ST_SOURCE_DEFAULTS_INVALID", f"{key} 需要不超过 {MAX_RECORD_CHARACTERS} 字符的文本。")
                merged[key] = value
            elif key == "preferred_preset":
                merged[key] = _clean_defaults_preferred_preset(value)
        source["defaults"] = merged
        return deepcopy(merged)

    @staticmethod
    def job_dto(job):
        return {key: deepcopy(job.get(key)) for key in
                ("request_id", "operation", "status", "scope", "created_at", "started_at", "completed_at",
                 "error", "model", "model_override", "tool_traces",
                 "candidate", "candidate_selection", "candidate_diff", "management",
                 "applied_at", "applied_revision", "persisted_defaults",
                 "base_revision", "result_revision",
                 "input_message_id", "parent_branch_id", "parent_revision", "replaced_message_id") if key in job}

    def catalog(self):
        records = self.repository.catalog()
        return {"sources": [{"source_id": source["source_id"], "kind": source["kind"],
                              "filename": source["versions"][-1]["filename"], "archived": source["archived"],
                              "latest_version": source["versions"][-1]["version"],
                              "versions": deepcopy(source["versions"]),
                              "summary": deepcopy(source["versions"][-1].get("summary") or {}),
                              "defaults": deepcopy(source.get("defaults") or {})}
                             for source in records["sources"]],
                "theaters": [{"theater_id": item["theater_id"], "title": item["title"],
                              "branches": self._branch_list(item), "saved_at": item.get("saved_at")}
                             for item in records["theaters"]],
                "storage_backup": deepcopy(self.repository.backup_status)}

    @staticmethod
    def has_active_job(theater, branch_id):
        return any((job.get("scope") or {}).get("branch_id") == branch_id
                   and job.get("status") in ("queued", "running")
                   for job in (theater.get("jobs") or {}).values())

    def create(self, payload):
        def edit(state):
            title = payload.get("title")
            if not isinstance(title, str) or not title.strip() or len(title) > 200:
                fail("ST_TITLE_REQUIRED", "请填写小剧场标题（最多200字）。")
            copy_from = payload.get("copy_from")
            copy_messages = payload.get("copy_messages") is True
            source_theater = source = None
            if copy_from is not None:
                if type(payload.get("expected_revision")) is not int:
                    fail("ST_REVISION_CONFLICT", "复制当前设置需要来源分支的版本。", 409)
                source_theater, source = self.writable(state, {
                    "scope": copy_from, "expected_revision": payload["expected_revision"]})
                if copy_messages and self.has_active_job(source_theater, source["branch_id"]):
                    fail("ST_JOB_RUNNING", "当前分支还在等上一条请求，完成后才能连正文复制。", 409)
            theater_id, branch_id = new_id("th-"), new_id("br-")
            branch = self.new_branch(branch_id, "主线")
            branch["theater_id"] = theater_id
            if source is not None:
                from .sillytavern_signposts import reconcile_signposts_for_messages
                for key in ("selection", "arrangement", "materials", "arrangement_snapshot",
                            "warnings", "speech_script", "signposts", "signposts_vault"):
                    if key in source:
                        branch[key] = deepcopy(source[key])
                if copy_messages:
                    branch["messages"] = deepcopy(source.get("messages") or [])
                elif isinstance(branch.get("materials"), dict):
                    # Settings-only must not retain selected chat prose as dead weight.
                    branch["materials"]["chat_messages"] = []
                if "signposts" in branch:
                    reconcile_signposts_for_messages(branch)
                branch["receipts"].append({
                    "operation": "create", "request_id": payload.get("request_id"),
                    "from_theater_id": source_theater["theater_id"],
                    "from_branch_id": source["branch_id"], "from_revision": source["revision"],
                    "copy_messages": copy_messages, "created_at": now()})
                branch["copied_from"] = {
                    "theater_id": source_theater["theater_id"], "branch_id": source["branch_id"],
                    "revision": source["revision"], "copy_messages": copy_messages}
            theater = {"theater_id": theater_id, "title": title, "branches": {branch_id: branch},
                       "jobs": {}, "saved_at": now()}
            state["theaters"][theater_id] = theater
            return self.view(state, {"theater_id": theater_id, "branch_id": branch_id,
                                     "session_id": branch["session_id"]})
        return self.transact("create", payload, edit)[0]

    def delete_branch(self, payload):
        def edit(state):
            theater, branch = self.writable(state, payload)
            branch_id = branch["branch_id"]
            if len(theater["branches"]) <= 1:
                fail("ST_LAST_BRANCH", "至少保留一条分支；最后一条不能删除。", 409)
            active = [job for job in theater["jobs"].values()
                      if job.get("status") in ("queued", "running")
                      and ((job.get("scope") or {}).get("branch_id") == branch_id
                           or job.get("parent_branch_id") == branch_id)]
            if active:
                fail("ST_JOB_RUNNING", "这个分支还有请求在处理，完成后才能删除。", 409)
            deleted = theater["branches"].pop(branch_id)
            for request_id in [item for item, job in theater["jobs"].items()
                               if (job.get("scope") or {}).get("branch_id") == branch_id]:
                theater["jobs"].pop(request_id, None)
            for child in theater["branches"].values():
                if child.get("parent_branch_id") == branch_id:
                    if deleted.get("parent_branch_id"):
                        child["parent_branch_id"] = deleted["parent_branch_id"]
                        child["parent_revision"] = deleted.get("parent_revision")
                    else:
                        child.pop("parent_branch_id", None)
                        child.pop("parent_revision", None)
            fallback = (theater["branches"].get(deleted.get("parent_branch_id"))
                        or next(iter(theater["branches"].values())))
            fallback["session_id"] = new_id("ss-")
            theater.setdefault("deleted_branches", []).append({
                "branch_id": branch_id, "title": deleted.get("title"),
                "parent_branch_id": deleted.get("parent_branch_id"),
                "message_count": len(deleted.get("messages") or []),
                "deleted_at": now(), "request_id": payload.get("request_id")})
            theater["saved_at"] = now()
            scope = {"theater_id": theater["theater_id"], "branch_id": fallback["branch_id"],
                     "session_id": fallback["session_id"]}
            result = self.view(state, scope)
            result["deleted_branch_id"] = branch_id
            result["deleted_branch_title"] = deleted.get("title")
            return result
        return self.transact("delete_branch", payload, edit)[0]

    @staticmethod
    def new_branch(branch_id, title):
        return {"branch_id": branch_id, "title": title, "revision": 0, "session_id": new_id("ss-"),
                "selection": None, "arrangement": None, "materials": None, "arrangement_snapshot": None,
                "messages": [], "director_messages": [], "receipts": [], "warnings": [], "saved_at": now(),
                "memory": {"pages": [], "last_message_count": 0, "status": "idle", "error": None,
                           "updated_at": None, "interval": 2, "top_k": 10, "recent": 12}}

    def open(self, payload):
        theater_id = identity(payload.get("theater_id"), "小剧场")
        with self.edit_scope(theater_id=theater_id, messages=False, memory=False,
                             director=False, materials=False, sources=False, receipts=False) as state:
            theater = state["theaters"].get(theater_id)
            if theater is None:
                fail("ST_THEATER_NOT_FOUND", "找不到这个小剧场。", 404)
            branch_id = payload.get("branch_id") or next(iter(theater["branches"]))
            branch = theater["branches"].get(branch_id)
            if branch is None:
                fail("ST_BRANCH_NOT_FOUND", "找不到这个小剧场分支。", 404)
            branch["session_id"] = new_id("ss-")
            return self.view(state, {"theater_id": theater_id, "branch_id": branch_id,
                                     "session_id": branch["session_id"]})

    def get_view(self, payload):
        return self.view(self.read_scope(payload.get("scope"), messages=False, memory=False,
                                         director=False, materials=False, sources=False, receipts=False),
                         payload.get("scope"), offset=payload.get("offset"),
                         limit=payload.get("limit", 20), query=payload.get("query"))

    @classmethod
    def fork_child(cls, theater, parent, *, title, keep_before=None, request_id,
                   operation="branch", **receipt_extra):
        """Mutate the in-memory state: add a copied child branch; never call transact here."""
        total = len(parent.get("messages") or [])
        if keep_before is None:
            keep_before = total
        if type(keep_before) is not int or keep_before < 0 or keep_before > total:
            fail("ST_BRANCH_POINT_INVALID", "分支位置超出当前正文范围。")
        child = deepcopy(parent)
        child.update(branch_id=new_id("br-"), title=unique_branch_title(theater, title),
                     session_id=new_id("ss-"), revision=0, theater_id=theater.get("theater_id"),
                     parent_branch_id=parent["branch_id"], parent_revision=parent["revision"], saved_at=now())
        child["messages"] = child["messages"][:keep_before]
        memory = child.get("memory") or {}
        kept_ids = {message.get("message_id") for message in child["messages"]}
        memory["pages"] = [page for page in (memory.get("pages") or [])
                           if all(message_id in kept_ids for message_id in page.get("message_ids", []))]
        memory["last_message_count"] = min(int(memory.get("last_message_count") or 0), keep_before)
        child["memory"] = memory
        if "signposts" in child:
            from .sillytavern_signposts import reconcile_signposts_for_messages
            reconcile_signposts_for_messages(child)
        receipt = {"operation": operation, "request_id": request_id,
                   "from_branch_id": parent["branch_id"], "created_at": now(),
                   "kept_messages": len(child["messages"])}
        receipt.update(receipt_extra)
        child["receipts"].append(receipt)
        theater["branches"][child["branch_id"]] = child
        return child

    def fork(self, payload):
        def edit(state):
            theater, parent = self.writable(state, payload)
            keep_before = payload.get("keep_before")
            through = payload.get("through_message_id")
            if through is not None:
                if not isinstance(through, str) or not through:
                    fail("ST_BRANCH_POINT_INVALID", "请提供要保留到的消息。")
                if keep_before is not None:
                    fail("ST_BRANCH_POINT_INVALID", "保留位置和消息编号只能选一个。")
                index = next((number for number, message in enumerate(parent["messages"])
                              if message.get("message_id") == through), None)
                if index is None:
                    fail("ST_BRANCH_POINT_NOT_FOUND", "这条消息不在当前分支里，请刷新后再试。", 404)
                keep_before = index + 1
            title = payload.get("title")
            if not isinstance(title, str) or not title.strip() or len(title) > 200:
                fail("ST_TITLE_REQUIRED", "请填写分支标题（最多200字）。")
            child = self.fork_child(theater, parent, title=title, keep_before=keep_before,
                                    request_id=payload["request_id"], operation="branch")
            return self.view(state, {"theater_id": theater["theater_id"], "branch_id": child["branch_id"],
                                     "session_id": child["session_id"]})
        return self.transact("branch", payload, edit)[0]

    def dependencies(self, state, source_id):
        return self.repository.dependencies(source_id,
                                            conn=state.connection if isinstance(state, ScopedState) and state.writable else None)

    def archive(self, payload):
        def edit(state):
            source_id = identity(payload.get("source_id"), "来源")
            source = state["sources"].get(source_id)
            if source is None:
                fail("ST_SOURCE_NOT_FOUND", "找不到这份来源。", 404)
            deps = self.dependencies(state, source_id)
            if deps and payload.get("confirmed") is not True:
                return {"ok": True, "source_id": source_id, "dependencies": deps,
                        "requires_confirmation": True, "archived": bool(source.get("archived"))}
            source["archived"] = True
            source["archived_at"] = now()
            return {"ok": True, "source_id": source_id, "dependencies": deps,
                    "requires_confirmation": False, "archived": True, "original_retained": True}
        # The dependency preview does not consume the idempotency key; the
        # confirmed operation may use that same UI request id.
        if payload.get("confirmed") is not True:
            state = self.read_scope()
            deps = self.dependencies(state, identity(payload.get("source_id"), "来源"))
            if deps:
                return {"ok": True, "source_id": payload["source_id"], "dependencies": deps,
                        "requires_confirmation": True, "archived": False}
        return self.transact("archive_source", payload, edit)[0]

    def recover_jobs(self):
        minimal = {"messages": False, "memory": False, "director": False,
                   "materials": False, "sources": False, "receipts": False,
                   "jobs": "none", "job_details": False}
        for previous in self.list_jobs(statuses=("queued", "running")):
            scope = previous.get("scope") or {}
            with self.edit_scope(scope, job_ids=[previous["request_id"]], **minimal) as state:
                theater = state["theaters"].get(scope.get("theater_id"))
                job = (theater or {}).get("jobs", {}).get(previous["request_id"])
                if not job:
                    continue
                if job["status"] == "running":
                    job.update(status="interrupted", completed_at=now(), error={"code": "ST_RESULT_UNKNOWN",
                               "detail": "上次进程在拿到并保存最终结果前结束；结果未知，未自动重发。"})
                    job["delivery"] = {"state": "outcome_unknown", "retry_safe": False}
                elif job["status"] == "queued":
                    job["owner"] = None
                    job["recovered_at"] = now()
        # Recovery inspects only memory control metadata, never old job inputs/body.
        with self.repository.connection() as conn:
            codec = Codec(conn)
            scopes = []
            for row in conn.execute("SELECT p.theater_key,p.branch_key,p.data_json,b.data_json AS branch_json "
                                    "FROM branch_parts p JOIN branches b ON b.theater_key=p.theater_key AND b.branch_key=p.branch_key "
                                    "WHERE p.field='memory'"):
                memory = codec.loads(row["data_json"])
                if isinstance(memory, dict) and memory.get("status") in ("running", "rebuilding"):
                    branch = codec.loads(row["branch_json"])
                    scopes.append({"theater_id": row["theater_key"], "branch_id": row["branch_key"],
                                   "session_id": branch["session_id"]})
        for scope in scopes:
            with self.edit_scope(scope, **{**minimal, "memory": True}) as state:
                _theater, branch = self.branch(state, scope, strict=False)
                memory = branch.get("memory")
                if isinstance(memory, dict) and memory.get("status") in ("running", "rebuilding"):
                    memory.update(status="failed", updated_at=now(),
                                  error="上次记忆整理在保存前中断；可以重新整理。")

    def theater_exists(self, theater_id):
        return self.repository.theater_exists(theater_id)

    def get_translation_glossary(self, theater_id=None):
        return self.repository.get_translation_glossary(theater_id)

    def save_translation_glossary(self, scope_key, entries, stamp=None):
        return self.repository.save_translation_glossary(scope_key, entries, stamp or now())

    def get_translation_usage(self, year_month):
        return self.repository.get_translation_usage(year_month)

    def get_cached_translations(self, cache_keys):
        return self.repository.get_cached_translations(cache_keys)

    def reserve_translation_chars(self, year_month, add_chars, limit_chars, stamp=None):
        return self.repository.reserve_translation_chars(year_month, add_chars, limit_chars, stamp or now())

    def refund_translation_chars(self, year_month, refund_chars, stamp=None):
        return self.repository.refund_translation_chars(year_month, refund_chars, stamp or now())

    def save_cached_translations(self, rows):
        return self.repository.save_cached_translations(rows)


TRANSLATION_ENGINE = "google_v2"
TRANSLATION_TARGETS = frozenset(("zh-CN", "zh-TW"))
DEFAULT_TRANSLATION_CHAR_LIMIT = 450000
TRANSLATION_SAMPLE_TEXT = "Hello, traveler."
MAX_PARAGRAPH_CHARS = 32000
SPLIT_PARAGRAPH_THRESHOLD = 6000
SPLIT_PIECE_MAX_CHARS = 4500
_ASCII_ALPHA_RE = re.compile(r"[A-Za-z]")
_CJK_CHAR_RE = re.compile(r"[\u4e00-\u9fff]")
_CTRL_CHAR_RE = re.compile(r"[\x00-\x1f\x7f]")
_WORD_CHAR_RE = re.compile(r"[A-Za-z0-9_]")
_INNER_SPAN_RE = re.compile(r"<span\b([^>]*)>((?:(?!<span\b)[\s\S])*)</span>", re.IGNORECASE)
_ATTR_DATA_G_RE = re.compile(r"\bdata-g=[\"']?(\d+)[\"']?", re.IGNORECASE)
_ATTR_DATA_M_RE = re.compile(r"\bdata-m=[\"']?(\d+)[\"']?", re.IGNORECASE)
_ANY_HTML_TAG_RE = re.compile(r"<[^>]+>")
_SENTENCE_BREAK_RE = re.compile(r"(?:[.!?。！？；;]+[\"'”’)\]]*\s+|[。！？；;])")


def should_skip_paragraph(text):
    """Skip empty, non-English, or predominantly Chinese paragraphs (0 quota cost)."""
    if not isinstance(text, str):
        return True
    norm = text.strip()
    if not norm:
        return True
    ascii_count = len(_ASCII_ALPHA_RE.findall(norm))
    if ascii_count == 0:
        return True
    cjk_count = len(_CJK_CHAR_RE.findall(norm))
    if cjk_count >= 2 * ascii_count and ascii_count < 16:
        return True
    return False


def clean_glossary_entries(entries):
    """Validate, filter blank rows, and deduplicate glossary entries (later wins)."""
    if not isinstance(entries, list):
        fail("ST_GLOSSARY_INVALID", "专有名词词表需要列表格式。")
    if len(entries) > 1000:
        fail("ST_GLOSSARY_LIMIT_EXCEEDED", "专有名词词表最多保存 200 条。")
    dedup = {}
    for item in entries:
        if (not isinstance(item, dict)
                or not isinstance(item.get("source"), str)
                or not isinstance(item.get("target"), str)):
            fail("ST_GLOSSARY_INVALID", "每条专有名词需包含字符串 source 与 target。")
        raw_source, raw_target = item["source"], item["target"]
        if _CTRL_CHAR_RE.search(raw_source) or _CTRL_CHAR_RE.search(raw_target):
            fail("ST_GLOSSARY_INVALID", "专有名词词条不能包含换行或控制字符。")
        source_term = raw_source.strip()
        if source_term == "":
            continue
        target_term = raw_target.strip()
        if len(source_term) > 120 or len(target_term) > 120:
            fail("ST_GLOSSARY_INVALID", "单条专有名词原文与译名长度均不能超过 120 个字符。")
        norm_key = source_term.lower()
        dedup[norm_key] = {"source": source_term, "target": target_term}
    cleaned = list(dedup.values())
    if len(cleaned) > 200:
        fail("ST_GLOSSARY_LIMIT_EXCEEDED", "专有名词词表最多保存 200 条。")
    return cleaned


def merge_glossary_entries(global_rows, theater_rows):
    """Merge global + theater glossary (theater overrides global), sorted longest-first."""
    merged = {}
    for row in global_rows or ():
        if not isinstance(row, dict):
            continue
        source_term = str(row.get("source") or "").strip()
        if source_term:
            merged[source_term.lower()] = {
                "source": source_term,
                "target": str(row.get("target") or "").strip(),
            }
    for row in theater_rows or ():
        if not isinstance(row, dict):
            continue
        source_term = str(row.get("source") or "").strip()
        if source_term:
            merged[source_term.lower()] = {
                "source": source_term,
                "target": str(row.get("target") or "").strip(),
            }
    return sorted(merged.values(), key=lambda item: (-len(item["source"]), item["source"].lower()))


def glossary_signature(entries):
    if not entries:
        return "none"
    canonical = [[item["source"].lower(), item["target"]] for item in entries]
    raw = json.dumps(canonical, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def build_glossary_regex(entries):
    if not entries:
        return None
    parts = []
    for idx, entry in enumerate(entries):
        src = entry["source"]
        esc_src = html.escape(src, quote=False)
        pat = re.escape(esc_src)
        if _WORD_CHAR_RE.match(src[0]):
            pat = r"(?<![A-Za-z0-9_])" + pat
        if _WORD_CHAR_RE.match(src[-1]):
            pat = pat + r"(?![A-Za-z0-9_])"
        if esc_src.lower() in ("amp", "lt", "gt"):
            pat = r"(?<!&)" + pat + r"(?!;)"
        parts.append(f"(?P<g{idx}>{pat})")
    return re.compile("|".join(parts), re.IGNORECASE)


def split_long_paragraph(norm_text, *, threshold=SPLIT_PARAGRAPH_THRESHOLD, max_piece=SPLIT_PIECE_MAX_CHARS):
    """Split >threshold paragraph into <=max_piece pieces along newline or sentence boundaries."""
    if len(norm_text) <= threshold:
        return [(norm_text, "")]
    pieces = []
    remaining = norm_text
    min_cut = max(1, max_piece // 3)
    while len(remaining) > max_piece:
        window = remaining[:max_piece]
        nl_idx = window.rfind("\n")
        if nl_idx >= min_cut:
            head = remaining[:nl_idx].strip()
            remaining = remaining[nl_idx + 1:].lstrip(" \t")
            if head:
                pieces.append((head, "\n"))
            continue
        sent_matches = [m for m in _SENTENCE_BREAK_RE.finditer(window) if m.end() >= min_cut]
        if sent_matches:
            cut = sent_matches[-1].end()
            raw_slice = remaining[:cut]
            sep = "\n" if "\n" in raw_slice[sent_matches[-1].start():] else ""
            head = raw_slice.strip()
            remaining = remaining[cut:].lstrip(" \t")
            if head:
                pieces.append((head, sep))
            continue
        sp_idx = window.rfind(" ")
        if sp_idx >= min_cut:
            head = remaining[:sp_idx].strip()
            remaining = remaining[sp_idx + 1:].lstrip(" \t")
            if head:
                pieces.append((head, ""))
            continue
        head = remaining[:max_piece].strip()
        remaining = remaining[max_piece:].lstrip(" \t")
        if head:
            pieces.append((head, ""))
    tail = remaining.strip()
    if tail:
        pieces.append((tail, ""))
    elif pieces:
        pieces[-1] = (pieces[-1][0], "")
    return pieces or [(norm_text[:max_piece], "")]


def wrap_glossary_with_matches(norm_text, entries, compiled_regex=None):
    escaped = html.escape(norm_text, quote=False)
    if not entries:
        return escaped, []
    regex = compiled_regex if compiled_regex is not None else build_glossary_regex(entries)
    if regex is None:
        return escaped, []
    matched_originals = []

    def _replace(match):
        group_name = match.lastgroup
        entry_idx = int(group_name[1:])
        occ_idx = len(matched_originals)
        matched_raw = match.group(0)
        matched_originals.append(html.unescape(matched_raw))
        return f'<span translate="no" data-g="{entry_idx}" data-m="{occ_idx}">{matched_raw}</span>'

    return regex.sub(_replace, escaped), matched_originals


def wrap_glossary_html(norm_text, entries, compiled_regex=None):
    return wrap_glossary_with_matches(norm_text, entries, compiled_regex)[0]


def unwrap_glossary_html(translated_html, entries, matched_originals=None):
    text = translated_html if isinstance(translated_html, str) else ""
    safe_entries = entries or ()
    safe_matches = matched_originals if isinstance(matched_originals, (list, tuple)) else None

    def _replace_span(match):
        attrs, inner_text = match.group(1), match.group(2)
        g_match = _ATTR_DATA_G_RE.search(attrs)
        if g_match is None:
            return inner_text
        idx = int(g_match.group(1))
        m_match = _ATTR_DATA_M_RE.search(attrs)
        occ_idx = int(m_match.group(1)) if m_match is not None else None
        if 0 <= idx < len(safe_entries):
            target_term = safe_entries[idx]["target"]
            if target_term != "":
                return html.escape(target_term, quote=False)
            if safe_matches is not None and occ_idx is not None and 0 <= occ_idx < len(safe_matches):
                return html.escape(safe_matches[occ_idx], quote=False)
            if not inner_text.strip():
                return html.escape(safe_entries[idx]["source"], quote=False)
            return inner_text
        return inner_text

    for _ in range(4):
        text, replaced = _INNER_SPAN_RE.subn(_replace_span, text)
        if replaced == 0:
            break
    stripped = _ANY_HTML_TAG_RE.sub("", text)
    unescaped = html.unescape(stripped)
    lines = [
        re.sub(r"[ \t\u00a0]+", " ", line).strip()
        for line in unescaped.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    ]
    return "\n".join(line for line in lines if line != "").strip()


def translation_cache_key(target_lang, glossary_sig, norm_text):
    raw = f"{TRANSLATION_ENGINE}|{target_lang}|{glossary_sig}|{norm_text}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


