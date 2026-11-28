"""Read-only, task-bound game materials. No models, state writes or prompt edits.

Directories are approved workspace boundaries, not per-document registrations.
Text ranges use Unicode code points and retain original text and line endings.
"""
from bisect import bisect_right
from copy import deepcopy
from dataclasses import asdict, dataclass, field
from functools import wraps
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit
import base64
import hashlib
import inspect
import json
import re

SCHEMA = "agent-materials/1"
TEXT_SUFFIXES = frozenset((".md", ".txt", ".json", ".yaml", ".yml", ".toml"))
IGNORED_PARTS = frozenset((".git", "__pycache__", "node_modules"))
PURPOSES = frozenset(("director", "director_light", "director_probe"))


def _digest(value):
    raw = value if isinstance(value, bytes) else json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


class MaterialError(ValueError):
    def __init__(self, code, detail, **context):
        super().__init__(detail)
        self.code, self.detail, self.context = code, detail, context

    def reply(self):
        return {"status": "error", "error": {"code": self.code, "detail": self.detail, **self.context}}


def _integer(value, name, minimum=0, maximum=None):
    if type(value) is not int or value < minimum or (maximum is not None and value > maximum):
        raise MaterialError("invalid_request", f"{name} 需要范围内的整数。")
    return value


@dataclass(frozen=True)
class FileRoot:
    name: str
    directory: object
    domain: str
    purpose: str
    exclude: tuple = ()


@dataclass(frozen=True)
class TaskScope:
    task_id: str
    purpose: str
    game_id: str
    branch_id: str
    module_id: str
    domains: tuple
    generation: int = 1
    allowed_refs: object = None
    baseline: dict = field(default_factory=dict)

    def binding(self):
        if self.purpose not in PURPOSES or not self.task_id or not self.game_id or not self.branch_id:
            raise MaterialError("invalid_scope", "资料会话需要真实任务、角色、局和分支。")
        _integer(self.generation, "generation", 1)
        if not isinstance(self.domains, (tuple, list)) or not all(isinstance(x, str) for x in self.domains):
            raise MaterialError("invalid_scope", "domains 需要任务已有的可读资料域。")
        if self.allowed_refs is not None and (not isinstance(self.allowed_refs, (tuple, list))
                                             or not all(isinstance(x, str) for x in self.allowed_refs)):
            raise MaterialError("invalid_scope", "allowed_refs 需要来源引用集合或 null。")
        return deepcopy(asdict(self))


@dataclass(frozen=True)
class RecordMaterial:
    ref: str
    domain: str
    title: str
    purpose: str
    text: str
    record: object = None
    related_refs: tuple = ()

    @property
    def version(self):
        return _digest(asdict(self))


@dataclass
class _Source:
    ref: str
    domain: str
    title: str
    purpose: str
    version: str
    total: int
    origin: str
    file: object = None
    root: object = None
    record: object = None

    def describe(self):
        return {"ref": self.ref, "domain": self.domain, "title": self.title,
                "purpose": self.purpose, "version": self.version,
                "total_characters": self.total, "unit": "unicode_codepoint",
                "source": {"kind": "file" if self.file is not None else "record", "origin": self.origin}}


def _operation(function):
    @wraps(function)
    def wrapped(self, *args, **kwargs):
        try:
            self._check_task()
            result = function(self, *args, **kwargs)
            self._check_task()
        except MaterialError as exc:
            result = exc.reply()
        return {"schema": SCHEMA, "task": deepcopy(self.binding), **result}
    return wrapped


def _metadata(text, fallback, purpose):
    title = next((line.lstrip("#").strip() for line in text.splitlines()
                  if re.match(r"^#{1,6}\s", line)), fallback)
    # Copy a declared description, never generate a summary of the document.
    front = re.match(r"\ufeff?---\s*\r?\n(.*?)\r?\n---", text, re.S)
    if front:
        description = re.search(r"^description:\s*(.+)$", front.group(1), re.M)
        if description and description.group(1).strip() not in (">", "|", ">-", "|-"):
            purpose = description.group(1).strip()
    return title, purpose


def _line_starts(text):
    starts, total = [0], 0
    for line in text.splitlines(keepends=True):
        total += len(line)
        if line.endswith(("\n", "\r", "\x85", "\u2028", "\u2029")):
            starts.append(total)
    return starts


def _location(text, offset, starts=None):
    starts = _line_starts(text) if starts is None else starts
    index = bisect_right(starts, offset) - 1
    return {"line": index + 1, "column": offset - starts[index] + 1}


def _anchors(text):
    result, counts, offset = {}, {}, 0
    for line in text.splitlines(keepends=True):
        match = re.match(r"^#{1,6}\s+(.+?)\s*#*\s*$", line.rstrip("\r\n"))
        if match:
            base = re.sub(r"[^\w\- ]", "", re.sub(r"[`*]", "", match.group(1)).lower()).replace(" ", "-")
            n = counts.get(base, 0)
            counts[base] = n + 1
            result[base + ("-" + str(n) if n else "")] = offset
        for html in re.finditer(r"<(?:a|span)\s+[^>]*id=['\"]([^'\"]+)['\"]", line):
            result[html.group(1)] = offset + html.start()
        offset += len(line)
    return result


def _markdown_links(text):
    for match in re.finditer(r"\]\(", text):
        i, begin = match.end(), match.end()
        if i < len(text) and text[i] == "<":
            stop = text.find(">", i + 1)
            if stop < 0:
                continue
            target, end = text[i + 1:stop], text.find(")", stop + 1)
            if end < 0:
                continue
        else:
            depth, escaped = 1, False
            while i < len(text) and depth:
                char = text[i]
                if escaped:
                    escaped = False
                elif char == "\\":
                    escaped = True
                elif char == "(":
                    depth += 1
                elif char == ")":
                    depth -= 1
                i += 1
            if depth:
                continue
            end = i - 1
            target = text[begin:end].strip().split(maxsplit=1)[0] if text[begin:end].strip() else ""
        if target:
            yield {"link_id": "md:" + str(match.start()), "target": target,
                   "source_range": {"start": match.start(), "end": end + 1},
                   "location": _location(text, match.start())}


class MaterialWorkspace:
    """An explicitly approved project workspace; never a filesystem-wide reader.

    record_loader returns current branch records using existing read projections.
    guard returns the caller's current task/fact identity; its changes are stale.
    """
    def __init__(self, repo_root, roots=(), *, record_loader=None, guard=None, aliases=None):
        self.repo_root = Path(repo_root).resolve()
        self.roots, names = [], set()
        for root in roots:
            directory = Path(root.directory).resolve()
            if (not re.fullmatch(r"[a-z][a-z0-9_]*", root.name) or root.name in names
                    or not directory.is_relative_to(self.repo_root)):
                raise MaterialError("invalid_workspace", "资料根需要项目内唯一命名的已批准目录。")
            names.add(root.name)
            self.roots.append(FileRoot(root.name, directory, root.domain, root.purpose, tuple(root.exclude)))
        self.record_loader, self.guard = record_loader, guard
        self.aliases = dict(aliases or {})

    def _safe_path(self, path, root):
        resolved = Path(path).resolve()
        if not resolved.is_relative_to(root.directory) or not resolved.is_relative_to(self.repo_root):
            raise MaterialError("outside_scope", "该来源超出已批准的资料工作区。")
        relative = resolved.relative_to(root.directory)
        if any(part in IGNORED_PARTS for part in relative.parts):
            raise MaterialError("outside_scope", "该目录不属于资料工作区。")
        if any(relative.as_posix() == x.rstrip("/") or relative.as_posix().startswith(x.rstrip("/") + "/")
               for x in root.exclude):
            raise MaterialError("outside_scope", "该来源不在本次批准的资料范围。")
        return resolved

    def _file_text(self, path, root):
        path = self._safe_path(path, root)
        try:
            before = path.stat()
            data = path.read_bytes()
            after = path.stat()
            self._safe_path(path, root)
        except OSError:
            raise MaterialError("source_missing", "原文件暂不可读，请回查来源。") from None
        if (before.st_mtime_ns, before.st_size) != (after.st_mtime_ns, after.st_size):
            raise MaterialError("source_changed", "文件在读取中发生变化，请重新核对来源版本。")
        try:
            return data.decode("utf-8"), _digest(data)
        except UnicodeDecodeError:
            raise MaterialError("unsupported_encoding", "此资料不是有效 UTF-8，未猜测编码或改写正文。") from None

    def _records(self):
        rows = list(self.record_loader() if self.record_loader else ())
        records = {}
        for row in rows:
            if (not isinstance(row, RecordMaterial) or not isinstance(row.text, str)
                    or not isinstance(row.ref, str) or not row.ref
                    or not isinstance(row.related_refs, (list, tuple))
                    or not all(isinstance(ref, str) for ref in row.related_refs)):
                raise MaterialError("invalid_source", "结构化资料需要原文、来源身份及版本依据。")
            try:
                row.version
            except (TypeError, ValueError, UnicodeError):
                raise MaterialError("invalid_source", "结构化原资料需要可追溯的 UTF-8 文本及 JSON 记录。") from None
            if row.ref in records:
                raise MaterialError("invalid_source", "结构化来源引用重复。", ref=row.ref)
            records[row.ref] = deepcopy(row)
        return records

    def scan(self):
        sources, warnings = {}, []
        for root in self.roots:
            if not root.directory.is_dir():
                warnings.append({"root": root.name, "code": "root_missing"})
                continue
            try:
                paths = sorted(root.directory.rglob("*"))
            except OSError:
                warnings.append({"root": root.name, "code": "root_unreadable"})
                continue
            for path in paths:
                if not path.is_file() or path.suffix.lower() not in TEXT_SUFFIXES:
                    continue
                try:
                    resolved = self._safe_path(path, root)
                    text, version = self._file_text(resolved, root)
                except MaterialError as exc:
                    if exc.code != "outside_scope":
                        warnings.append({"root": root.name, "source": path.relative_to(root.directory).as_posix(), "code": exc.code})
                    continue
                relative = path.relative_to(root.directory).as_posix()
                ref = "file:" + root.name + "/" + quote(relative, safe="/-._~")
                title, purpose = _metadata(text, path.stem, root.purpose)
                sources[ref] = _Source(ref, root.domain, title, purpose, version, len(text),
                    path.relative_to(self.repo_root).as_posix(), resolved, root)
        for record in self._records().values():
            if record.ref in sources:
                raise MaterialError("invalid_source", "文件和结构化来源引用重复。")
            sources[record.ref] = _Source(record.ref, record.domain, record.title, record.purpose,
                record.version, len(record.text), record.ref, record=record)
        return sources, warnings

    def open_task(self, scope, state=None):
        return MaterialSession(self, scope, state)


class MaterialSession:
    def __init__(self, workspace, scope, state=None):
        self.workspace, self.scope = workspace, deepcopy(scope)
        self.binding = scope.binding()
        self.baseline_id = _digest(self.binding)
        self._guard_baseline = deepcopy(workspace.guard()) if workspace.guard else None
        self._sources, self._current, self._versions, self._ranges = {}, {}, {}, {}
        self._warnings = []
        self._refresh()
        self._check_task()
        if state is not None:
            if not isinstance(state, dict):
                raise MaterialError("invalid_cursor", "保存的资料会话需要元数据对象。")
            if (state.get("schema") != SCHEMA or state.get("baseline_id") != self.baseline_id
                    or state.get("guard_baseline") != self._guard_baseline):
                raise MaterialError("task_stale", "资料会话不属于当前任务或事实基线。")
            versions, ranges = state.get("bound_versions"), state.get("read_ranges")
            if not isinstance(versions, dict) or not isinstance(ranges, dict):
                raise MaterialError("invalid_cursor", "保存的资料会话结构不完整。")
            if not all(isinstance(k, str) and isinstance(v, str) for k, v in versions.items()):
                raise MaterialError("invalid_cursor", "保存的来源版本结构不完整。")
            self._versions.update(versions)
            for ref, spans in ranges.items():
                if (not isinstance(ref, str) or ref not in versions or not isinstance(spans, list)
                        or any(not isinstance(x, list) or len(x) != 2 or type(x[0]) is not int
                               or type(x[1]) is not int or x[0] < 0 or x[1] < x[0] for x in spans)):
                    raise MaterialError("invalid_cursor", "保存的阅读范围不完整。")
                if any(a[1] >= b[0] for a, b in zip(spans, spans[1:])):
                    raise MaterialError("invalid_cursor", "保存的阅读范围需要有序、互不重叠。")
                source = self._sources.get(ref)
                if source and source.version == versions[ref] and any(b > source.total for a, b in spans):
                    raise MaterialError("invalid_cursor", "保存的阅读范围超出该版本原文。")
            self._ranges = deepcopy(ranges)

    def _check_task(self):
        if self.workspace.guard and self.workspace.guard() != self._guard_baseline:
            raise MaterialError("task_stale", "局、分支或任务事实基线已变化，请恢复或重新建立相应任务。")

    def _visible(self, source):
        if source.domain == "skills" and self.scope.purpose == "director":
            return True
        return (source.domain in self.scope.domains and
                (self.scope.allowed_refs is None or source.ref in self.scope.allowed_refs))

    def _refresh(self):
        self._current, self._warnings = self.workspace.scan()
        for ref, source in self._current.items():
            if ref not in self._sources:
                self._sources[ref], self._versions[ref] = source, source.version

    def _resolve(self, ref):
        if not isinstance(ref, str):
            raise MaterialError("invalid_request", "ref 需要发现结果中的来源引用。")
        ref = self.workspace.aliases.get(ref, ref)
        if ref.startswith("module_source:"):
            target = (self.workspace.repo_root / ref.split(":", 1)[1]).resolve()
            ref = next((r for r, item in self._sources.items() if item.file == target), ref)
        source = self._sources.get(ref)
        if source is None:
            raise MaterialError("not_found", "本资料工作区没有该来源；可先发现或搜索。", ref=ref)
        if not self._visible(source):
            raise MaterialError("outside_scope", "该来源不在此 Agent 当前任务的可读资料域。")
        return source

    def _text(self, source, *, cursor=False):
        if source.file is not None:
            text, version = self.workspace._file_text(source.file, source.root)
        else:
            record = self.workspace._records().get(source.ref)
            if record is None:
                raise MaterialError("source_missing", "该结构化来源已不在当前有效资料中。", ref=source.ref)
            text, version = record.text, record.version
        expected = self._versions[source.ref]
        if version != expected:
            raise MaterialError("cursor_stale" if cursor else "source_changed",
                "来源版本已变化，未拼接旧页与新正文；请核对后建立新的任务资料基线。",
                ref=source.ref, expected_version=expected, current_version=version)
        return text

    def _cursor(self, operation, **data):
        value = {"operation": operation, "baseline_id": self.baseline_id, **data}
        return base64.urlsafe_b64encode(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()).decode().rstrip("=")

    def _decode_cursor(self, value, operation):
        try:
            if not isinstance(value, str) or len(value) > 16384:
                raise ValueError()
            item = json.loads(base64.urlsafe_b64decode(value + "=" * (-len(value) % 4)))
            if not isinstance(item, dict) or item.get("operation") != operation:
                raise ValueError()
        except (ValueError, UnicodeError, TypeError):
            raise MaterialError("invalid_cursor", "续读标记不完整或用途不符。") from None
        if item.get("baseline_id") != self.baseline_id:
            raise MaterialError("cursor_stale", "续读标记不属于当前任务与权限范围。")
        return item

    def _offset(self, cursor, operation, fingerprint):
        if not cursor:
            return 0
        value = self._decode_cursor(cursor, operation)
        if value.get("fingerprint") != fingerprint:
            raise MaterialError("catalog_changed", "资料集合或查询结果已变化，请从首页重新发现／搜索。")
        return _integer(value.get("offset"), "cursor.offset")

    def _describe(self, source):
        row = source.describe()
        row["version"] = self._versions[source.ref]
        current = self._current.get(source.ref)
        row["source_status"] = "missing" if current is None else "unchanged" if current.version == row["version"] else "source_changed"
        if current and current.version != row["version"]:
            row["current_version"] = current.version
        return row

    def _visible_warnings(self):
        roots = {root.name: root for root in self.workspace.roots}
        result = []
        for warning in self._warnings:
            root = roots.get(warning.get("root"))
            if root is None:
                continue
            if root.domain == "skills" and self.scope.purpose == "director":
                result.append(deepcopy(warning))
            elif root.domain in self.scope.domains:
                allowed = self.scope.allowed_refs
                prefix = "file:" + root.name + "/"
                ref = prefix + quote(warning["source"], safe="/-._~") if "source" in warning else None
                if allowed is None or (ref in allowed if ref else any(x.startswith(prefix) for x in allowed)):
                    result.append(deepcopy(warning))
        return result

    @_operation
    def discover(self, *, domain=None, prefix="", limit=50, cursor=None):
        _integer(limit, "limit", 1, 250)
        if not isinstance(prefix, str) or (domain is not None and not isinstance(domain, str)):
            raise MaterialError("invalid_request", "domain/prefix 需要文本。")
        self._refresh()
        sources = [self._sources[ref] for ref in sorted(self._current)
                   if self._visible(self._sources[ref]) and (domain is None or self._sources[ref].domain == domain)
                   and (not prefix or ref.startswith(prefix) or self._sources[ref].origin.startswith(prefix))]
        rows = [self._describe(source) for source in sources]
        fingerprint = _digest({"domain": domain, "prefix": prefix, "rows": rows})
        start = self._offset(cursor, "discover", fingerprint)
        end = min(len(rows), start + limit)
        return {"status": "ok", "sources": rows[start:end], "total_sources": len(rows),
                "next_cursor": self._cursor("discover", fingerprint=fingerprint, offset=end) if end < len(rows) else None,
                "coverage": {"warnings": self._visible_warnings(), "catalog_version": fingerprint}}

    @_operation
    def search(self, query, *, ref=None, domain=None, match_case=False, limit=20, cursor=None, context_chars=80):
        _integer(limit, "limit", 1, 100)
        _integer(context_chars, "context_chars", 0, 1000)
        if not isinstance(query, str) or not query or len(query) > 4000 or type(match_case) is not bool:
            raise MaterialError("invalid_request", "query 需要非空原文；match_case 需要布尔值。")
        if domain is not None and not isinstance(domain, str):
            raise MaterialError("invalid_request", "domain 需要资料域文本。")
        self._refresh()
        sources = [self._resolve(ref)] if ref is not None else [self._sources[r] for r in sorted(self._current)
                  if self._visible(self._sources[r]) and (domain is None or self._sources[r].domain == domain)]
        hits, unread, versions = [], [], []
        pattern = re.compile(re.escape(query), 0 if match_case else re.I)
        for source in sources:
            try:
                text = self._text(source)
            except MaterialError as exc:
                unread.append({"ref": source.ref, **exc.reply()["error"]})
                continue
            versions.append((source.ref, self._versions[source.ref]))
            line_starts = _line_starts(text)
            for match in pattern.finditer(text):
                a, b = max(0, match.start() - context_chars), min(len(text), match.end() + context_chars)
                hits.append({"ref": source.ref, "version": self._versions[source.ref], "title": source.title,
                    "match": text[match.start():match.end()], "range": {"start": match.start(), "end": match.end()},
                    "location": _location(text, match.start(), line_starts), "context": text[a:b],
                    "context_range": {"start": a, "end": b}, "source": source.describe()["source"]})
        fingerprint = _digest({"query": query, "ref": ref, "domain": domain, "match_case": match_case,
                               "context_chars": context_chars, "sources": versions, "unread": unread})
        start = self._offset(cursor, "search", fingerprint)
        end = min(len(hits), start + limit)
        return {"status": "ok", "matches": hits[start:end], "total_matches": len(hits),
                "next_cursor": self._cursor("search", fingerprint=fingerprint, offset=end) if end < len(hits) else None,
                "coverage": {"searched_sources": len(versions), "unread_sources": unread, "warnings": self._visible_warnings()}}

    def _coverage(self, ref, start, end, total):
        prior = self._ranges.get(ref, [])
        before = sum(b - a for a, b in prior)
        combined = sorted(prior + ([[start, end]] if end > start else []))
        merged = []
        for a, b in combined:
            if merged and a <= merged[-1][1]:
                merged[-1][1] = max(merged[-1][1], b)
            else:
                merged.append([a, b])
        self._ranges[ref] = merged
        unread, offset = [], 0
        for a, b in merged:
            if offset < a:
                unread.append([offset, a])
            offset = max(offset, b)
        if offset < total:
            unread.append([offset, total])
        return {"read_ranges": deepcopy(merged), "unread_ranges": unread, "complete": not unread}, sum(b - a for a, b in merged) > before

    @_operation
    def read(self, ref=None, *, start=None, end=None, page_chars=6000, cursor=None):
        _integer(page_chars, "page_chars", 1, 50000)
        if ref is not None and not isinstance(ref, str):
            raise MaterialError("invalid_request", "ref 需要来源引用文本。")
        token = self._decode_cursor(cursor, "read") if cursor else None
        if token:
            if not isinstance(token.get("ref"), str) or not isinstance(token.get("version"), str):
                raise MaterialError("invalid_cursor", "续读标记缺少来源或版本。")
            _integer(token.get("offset"), "cursor.offset")
            _integer(token.get("end"), "cursor.end", token["offset"])
            resolved = self._resolve(ref).ref if ref is not None else None
            if start is not None or end is not None or (resolved is not None and resolved != token.get("ref")):
                raise MaterialError("invalid_request", "使用续读标记时保持原来源，不另给 start/end。")
            ref, start, end = token.get("ref"), token.get("offset"), token.get("end")
        if ref not in self._sources:
            self._refresh()
        source = self._resolve(ref)
        if token and token.get("version") != self._versions[source.ref]:
            raise MaterialError("cursor_stale", "续读标记的来源版本已不属于此资料会话。")
        text = self._text(source, cursor=bool(token))
        start = 0 if start is None else _integer(start, "start", 0, len(text))
        end = len(text) if end is None else _integer(end, "end", start, len(text))
        stop = min(end, start + page_chars)
        coverage, new_material = self._coverage(source.ref, start, stop, len(text))
        version = self._versions[source.ref]
        return {"status": "ok", "ref": source.ref, "version": version, "text": text[start:stop],
                "source": source.describe()["source"], "title": source.title, "purpose": source.purpose,
                "range": {"start": start, "end": stop, "requested_end": end, "total": len(text), "unit": "unicode_codepoint"},
                "location": {"start": _location(text, start), "end": _location(text, stop)},
                "next_cursor": self._cursor("read", ref=source.ref, version=version, offset=stop, end=end) if stop < end else None,
                "read_id": f"{source.ref}@{version}:{start}:{stop}", "new_material": new_material, "coverage": coverage}

    def _target(self, source, link):
        raw_file, _, raw_anchor = link["target"].partition("#")
        file_part, anchor = unquote(raw_file), unquote(raw_anchor)
        try:
            if not file_part:
                target = source
            elif raw_file in self._sources or raw_file in self.workspace.aliases or raw_file.startswith("module_source:"):
                target = self._resolve(raw_file)
            elif urlsplit(file_part).scheme and not re.match(r"^[A-Za-z]:[\\/]", file_part):
                return {**link, "status": "outside_scope", "detail": "外部链接只保留出处，本工具不联网。"}
            elif source.file is not None:
                path = (source.file.parent / file_part).resolve()
                candidate = next((item for item in self._current.values()
                                  if item.file == path and self._visible(item)), None)
                if candidate is None:
                    inside = False
                    for root in self.workspace.roots:
                        try:
                            self.workspace._safe_path(path, root)
                            inside = True
                            break
                        except MaterialError:
                            continue
                    return {**link, "status": "missing" if inside else "outside_scope",
                            "detail": "引用目标尚不可读；未改写链接或扩大资料域。"}
                target = self._resolve(candidate.ref)
            else:
                return {**link, "status": "missing", "detail": "该结构化来源未提供相对文件工作目录。"}
            target_text = self._text(target)
            start = _anchors(target_text).get(anchor) if anchor else 0
            if start is None:
                return {**link, "status": "anchor_missing", "target_ref": target.ref, "detail": "原引用的标题锚点未找到。"}
            return {**link, "status": "available", "target_ref": target.ref,
                    "target_version": self._versions[target.ref], "target_start": start, "anchor": anchor or None}
        except MaterialError as exc:
            return {**link, "status": exc.code, "detail": exc.detail}
        except ValueError:
            return {**link, "status": "invalid_reference", "detail": "原引用格式无法解析，未修订或替换其目标。"}

    def _links(self, source):
        self._refresh()
        text = self._text(source)
        links = list(_markdown_links(text))
        if source.record is not None:
            links.extend({"link_id": "ref:" + str(i), "target": ref, "source_range": None}
                         for i, ref in enumerate(source.record.related_refs))
        return [self._target(source, row) for row in links]

    @_operation
    def links(self, ref, *, limit=50, cursor=None):
        _integer(limit, "limit", 1, 250)
        if not isinstance(ref, str):
            raise MaterialError("invalid_request", "ref 需要来源引用文本。")
        if ref not in self._sources:
            self._refresh()
        source = self._resolve(ref)
        rows = self._links(source)
        fingerprint = _digest({"ref": source.ref, "version": self._versions[source.ref], "links": rows})
        start = self._offset(cursor, "links", fingerprint)
        stop = min(len(rows), start + limit)
        return {"status": "ok", "ref": source.ref, "version": self._versions[source.ref], "links": rows[start:stop],
                "total_links": len(rows), "next_cursor": self._cursor("links", fingerprint=fingerprint, offset=stop) if stop < len(rows) else None}

    @_operation
    def follow(self, ref, link_id, *, page_chars=6000):
        if not isinstance(ref, str) or not isinstance(link_id, str):
            raise MaterialError("invalid_request", "ref 和 link_id 需要原引用文本。")
        if ref not in self._sources:
            self._refresh()
        source = self._resolve(ref)
        link = next((row for row in self._links(source) if row["link_id"] == link_id), None)
        if link is None:
            raise MaterialError("not_found", "此版本中没有该引用位置。")
        if link["status"] != "available":
            raise MaterialError(link["status"], link.get("detail") or "该引用暂不可跟进。")
        result = self.read(link["target_ref"], start=link["target_start"], page_chars=page_chars)
        return {**result, "via": {"ref": source.ref, "version": self._versions[source.ref], **link}}

    def export_state(self):
        self._check_task()
        return {"schema": SCHEMA, "baseline_id": self.baseline_id,
                "guard_baseline": deepcopy(self._guard_baseline), "binding": deepcopy(self.binding),
                "bound_versions": deepcopy(self._versions), "read_ranges": deepcopy(self._ranges)}

    def dispatch(self, operation, arguments):
        if not isinstance(operation, str):
            return {"schema": SCHEMA, **MaterialError("invalid_request", "工具名需要文本。").reply()}
        method = {"materials_discover": self.discover, "materials_search": self.search,
                  "materials_read": self.read, "materials_links": self.links, "materials_follow": self.follow}.get(operation)
        if method is None or not isinstance(arguments, dict):
            return {"schema": SCHEMA, **MaterialError("invalid_request", "请选择已提供的只读资料工具与参数对象。").reply()}
        try:
            inspect.signature(method).bind(**arguments)
        except TypeError:
            return {"schema": SCHEMA, **MaterialError("invalid_request", "资料工具参数不符合此操作的接口。").reply()}
        return method(**arguments)


def tool_definitions():
    """Transport-neutral definitions; exposing them requires the task's Agent runtime."""
    definitions = [
        ("materials_discover", "列出当前任务可读资料的标题、用途、来源和版本；新合法 skill 文件自动发现。", {
            "domain": {"type": "string", "description": "按发现结果中的 domain 筛选；省略则列任务全部可读域。"},
            "prefix": {"type": "string", "description": "来源 ref 或项目相对来源路径的前缀。"},
            "limit": {"type": "integer", "minimum": 1, "maximum": 250},
            "cursor": {"type": "string", "description": "上次相同发现条件返回的 next_cursor。"}}, []),
        ("materials_search", "在可读原文中作字面搜索，返回来源版本、码点范围与行列；从定位继续读原文。", {
            "query": {"type": "string", "minLength": 1, "maxLength": 4000, "description": "要查找的原文字面片段，不是正则表达式。"},
            "ref": {"type": "string", "description": "限定一个已发现来源；省略时搜索 domain 或任务全部可读域。"},
            "domain": {"type": "string"},
            "match_case": {"type": "boolean"}, "limit": {"type": "integer", "minimum": 1, "maximum": 100},
            "context_chars": {"type": "integer", "minimum": 0, "maximum": 1000, "description": "命中两侧保留的原文码点数。"},
            "cursor": {"type": "string", "description": "上次搜索的 next_cursor；保持 query/ref/domain/match_case/context_chars。"}}, ["query"]),
        ("materials_read", "读取完整原文的一个范围；next_cursor 续同版本后文。范围单位为 Unicode 码点，正文及换行保持原样。", {
            "ref": {"type": "string", "description": "发现／搜索／引用返回的来源 ref；续读时可省略。"},
            "start": {"type": "integer", "minimum": 0, "description": "起始码点，含此位置；省略为 0。"},
            "end": {"type": "integer", "minimum": 0, "description": "结束码点，不含此位置；省略为原文总长。"},
            "page_chars": {"type": "integer", "minimum": 1, "maximum": 50000, "description": "本次页长，默认 6000；总原文长度不受单页限制。"},
            "cursor": {"type": "string", "description": "前页 next_cursor；续读时不另给 start/end，也不更换来源。"}}, []),
        ("materials_links", "列出原文引用及其可达性、原位置和目标版本；不自动扩域或联网。", {
            "ref": {"type": "string", "description": "要检查引用的原文来源。"}, "limit": {"type": "integer", "minimum": 1, "maximum": 250},
            "cursor": {"type": "string", "description": "同一来源的引用列表 next_cursor。"}}, ["ref"]),
        ("materials_follow", "跟进同版本原文中的 link_id，从目标标题或开头按页读取。", {
            "ref": {"type": "string", "description": "materials_links 返回的原文来源。"},
            "link_id": {"type": "string", "description": "原文引用列表中的 link_id；返回页的 next_cursor 用 materials_read 续读。"},
            "page_chars": {"type": "integer", "minimum": 1, "maximum": 50000}}, ["ref", "link_id"]),
    ]
    result = []
    for name, description, properties, required in definitions:
        schema = {"type": "object", "properties": properties, "required": required, "additionalProperties": False}
        if name == "materials_read":
            schema["anyOf"] = [{"required": ["ref"]}, {"required": ["cursor"]}]
        result.append({"name": name, "description": description, "input_schema": schema})
    return result
