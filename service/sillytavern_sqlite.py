"""Record storage and explicit maintenance tools for the local small theater.

Normal reads select one branch, one job, or a page.  Only migration and
export_state reconstruct the legacy document.  Text and JSON snapshots are
immutable; their lookup digests are indexes, and equality decides reuse.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import time
import uuid

from atomic_io import path_lock, read_bytes, write_bytes_atomic
from .host import HostError


LEGACY_SCHEMA = "sillytavern-store/1"
DATABASE_SCHEMA = "sillytavern-sqlite/1"
DATABASE_NAME = "sillytavern.sqlite3"
_MARKER = "\x00st.sqlite"
_BRANCH_PARTS = frozenset(("messages", "director_messages", "receipts", "memory",
                           "materials", "arrangement_snapshot"))
_JOB_PARTS = frozenset(("assembly", "result", "candidate_snapshot", "candidate_preview",
                        "baseline_configuration"))
_ORDER_INDEXES = (
    "CREATE INDEX IF NOT EXISTS state_meta_order ON state_meta(ordinal)",
    "CREATE INDEX IF NOT EXISTS sources_order ON sources(ordinal)",
    "CREATE INDEX IF NOT EXISTS theaters_order ON theaters(ordinal)",
    "CREATE INDEX IF NOT EXISTS branches_order ON branches(theater_key,ordinal)",
    "CREATE INDEX IF NOT EXISTS jobs_order ON jobs(theater_key,ordinal)",
    "CREATE INDEX IF NOT EXISTS jobs_active_order ON jobs(theater_key,ordinal) WHERE status IN ('queued','running')",
    "CREATE INDEX IF NOT EXISTS requests_order ON requests(ordinal)",
)
_TRANSLATION_TABLES = (
    """CREATE TABLE IF NOT EXISTS translation_cache (
 cache_key TEXT PRIMARY KEY,
 engine TEXT NOT NULL,
 target_lang TEXT NOT NULL,
 source_text TEXT NOT NULL,
 translated_text TEXT NOT NULL,
 char_count INTEGER NOT NULL DEFAULT 0,
 created_at TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS translation_usage (
 year_month TEXT PRIMARY KEY,
 char_count INTEGER NOT NULL DEFAULT 0,
 updated_at TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS translation_glossary (
 scope_key TEXT NOT NULL,
 norm_source TEXT NOT NULL,
 source_term TEXT NOT NULL,
 target_term TEXT NOT NULL,
 updated_at TEXT NOT NULL,
 PRIMARY KEY (scope_key, norm_source))""",
)


def _json(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def _now():
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


def _fail(code, detail, status=409, **extra):
    raise HostError(code, status, detail, **extra)


def _storage_failure(exc):
    number = getattr(exc, "sqlite_errorcode", None)
    base = (number & 255) if isinstance(number, int) else None
    busy = base in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED)
    _fail("ST_STORAGE_BUSY" if busy else "ST_STORAGE_WRITE_FAILED",
          "小剧场存储正忙，请稍后查询原操作。" if busy else "小剧场记录未能完成保存；已有记录保留。",
          503, reason=type(exc).__name__, sqlite_code=getattr(exc, "sqlite_errorname", None))


_DDL = """
CREATE TABLE db_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE state_meta (key TEXT PRIMARY KEY, ordinal INTEGER NOT NULL, data_json TEXT NOT NULL);
CREATE TABLE immutable_contents (
 content_id INTEGER PRIMARY KEY, lookup_key TEXT NOT NULL, character_count INTEGER NOT NULL,
 text_value TEXT NOT NULL);
CREATE INDEX contents_lookup ON immutable_contents(lookup_key, character_count);
CREATE TABLE immutable_snapshots (
 snapshot_id INTEGER PRIMARY KEY, lookup_key TEXT NOT NULL, data_json TEXT NOT NULL);
CREATE INDEX snapshots_lookup ON immutable_snapshots(lookup_key);
CREATE TABLE sources (source_key TEXT PRIMARY KEY, ordinal INTEGER NOT NULL, data_json TEXT NOT NULL);
CREATE TABLE theaters (theater_key TEXT PRIMARY KEY, ordinal INTEGER NOT NULL, data_json TEXT NOT NULL);
CREATE TABLE branches (
 theater_key TEXT NOT NULL REFERENCES theaters(theater_key) ON DELETE CASCADE,
 branch_key TEXT NOT NULL, ordinal INTEGER NOT NULL, data_json TEXT NOT NULL,
 PRIMARY KEY(theater_key, branch_key));
CREATE TABLE branch_parts (
 theater_key TEXT NOT NULL, branch_key TEXT NOT NULL, field TEXT NOT NULL,
 layout INTEGER NOT NULL, data_json TEXT NOT NULL,
 PRIMARY KEY(theater_key, branch_key, field),
 FOREIGN KEY(theater_key, branch_key) REFERENCES branches(theater_key, branch_key) ON DELETE CASCADE);
CREATE TABLE branch_items (
 theater_key TEXT NOT NULL, branch_key TEXT NOT NULL, kind TEXT NOT NULL, position INTEGER NOT NULL,
 snapshot_id INTEGER NOT NULL REFERENCES immutable_snapshots(snapshot_id),
 text_id INTEGER REFERENCES immutable_contents(content_id), message_id TEXT, role TEXT,
 request_id TEXT, outline_json TEXT,
 PRIMARY KEY(theater_key, branch_key, kind, position),
 FOREIGN KEY(theater_key, branch_key) REFERENCES branches(theater_key, branch_key) ON DELETE CASCADE);
CREATE INDEX branch_reply ON branch_items(theater_key, branch_key, kind, request_id, role);
CREATE TABLE branch_source_refs (
 theater_key TEXT NOT NULL, branch_key TEXT NOT NULL, source_key TEXT NOT NULL,
 PRIMARY KEY(theater_key, branch_key, source_key),
 FOREIGN KEY(theater_key, branch_key) REFERENCES branches(theater_key, branch_key) ON DELETE CASCADE);
CREATE INDEX refs_source ON branch_source_refs(source_key);
CREATE TABLE jobs (
 theater_key TEXT NOT NULL REFERENCES theaters(theater_key) ON DELETE CASCADE,
 job_key TEXT NOT NULL, ordinal INTEGER NOT NULL, branch_key TEXT, status TEXT, owner TEXT,
 data_json TEXT NOT NULL, PRIMARY KEY(theater_key, job_key));
CREATE INDEX jobs_status ON jobs(status, theater_key, branch_key);
CREATE INDEX jobs_branch ON jobs(theater_key, branch_key, ordinal);
CREATE TABLE job_parts (
 theater_key TEXT NOT NULL, job_key TEXT NOT NULL, field TEXT NOT NULL,
 snapshot_id INTEGER NOT NULL REFERENCES immutable_snapshots(snapshot_id),
 PRIMARY KEY(theater_key, job_key, field),
 FOREIGN KEY(theater_key, job_key) REFERENCES jobs(theater_key, job_key) ON DELETE CASCADE);
CREATE TABLE requests (
 request_key TEXT PRIMARY KEY, ordinal INTEGER NOT NULL, operation TEXT,
 payload_id INTEGER REFERENCES immutable_snapshots(snapshot_id),
 result_id INTEGER REFERENCES immutable_snapshots(snapshot_id), data_json TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS translation_cache (
 cache_key TEXT PRIMARY KEY,
 engine TEXT NOT NULL,
 target_lang TEXT NOT NULL,
 source_text TEXT NOT NULL,
 translated_text TEXT NOT NULL,
 char_count INTEGER NOT NULL DEFAULT 0,
 created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS translation_usage (
 year_month TEXT PRIMARY KEY,
 char_count INTEGER NOT NULL DEFAULT 0,
 updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS translation_glossary (
 scope_key TEXT NOT NULL,
 norm_source TEXT NOT NULL,
 source_term TEXT NOT NULL,
 target_term TEXT NOT NULL,
 updated_at TEXT NOT NULL,
 PRIMARY KEY (scope_key, norm_source));
"""


class Codec:
    def __init__(self, conn):
        self.conn = conn
        self.texts = {}
        self.snapshots = {}

    def content(self, value):
        key = hashlib.sha256(value.encode("utf-8", "surrogatepass")).hexdigest()
        for row in self.conn.execute(
                "SELECT content_id,text_value FROM immutable_contents WHERE lookup_key=? AND character_count=?",
                (key, len(value))):
            if row["text_value"] == value:
                return row["content_id"]
        cursor = self.conn.execute(
            "INSERT INTO immutable_contents(lookup_key,character_count,text_value) VALUES(?,?,?)",
            (key, len(value), value))
        return cursor.lastrowid

    def text(self, content_id):
        if content_id not in self.texts:
            row = self.conn.execute("SELECT text_value FROM immutable_contents WHERE content_id=?",
                                    (content_id,)).fetchone()
            if row is None:
                _fail("ST_STORAGE_REFERENCE_MISSING", "小剧场文本引用不存在；请从完整备份恢复。")
            self.texts[content_id] = row["text_value"]
        return self.texts[content_id]

    def encode(self, value):
        if isinstance(value, str) and len(value) >= 128:
            return {_MARKER: "text", "id": self.content(value)}
        if isinstance(value, dict):
            if _MARKER in value:
                return {_MARKER: "literal", "items": [[key, self.encode(item)] for key, item in value.items()]}
            return {key: self.encode(item) for key, item in value.items()}
        if isinstance(value, list):
            return [self.encode(item) for item in value]
        return value

    def decode(self, value):
        if isinstance(value, dict):
            if value.get(_MARKER) == "text":
                return self.text(value["id"])
            if value.get(_MARKER) == "literal":
                return {key: self.decode(item) for key, item in value["items"]}
            return {key: self.decode(item) for key, item in value.items()}
        if isinstance(value, list):
            return [self.decode(item) for item in value]
        return value

    def dumps(self, value):
        return _json(self.encode(value))

    def loads(self, value):
        return self.decode(json.loads(value))

    def freeze(self, value):
        encoded = self.dumps(value)
        key = hashlib.sha256(encoded.encode("utf-8", "surrogatepass")).hexdigest()
        for row in self.conn.execute("SELECT snapshot_id,data_json FROM immutable_snapshots WHERE lookup_key=?", (key,)):
            if row["data_json"] == encoded:
                return row["snapshot_id"]
        return self.conn.execute("INSERT INTO immutable_snapshots(lookup_key,data_json) VALUES(?,?)",
                                 (key, encoded)).lastrowid

    def thaw(self, snapshot_id):
        if snapshot_id not in self.snapshots:
            row = self.conn.execute("SELECT data_json FROM immutable_snapshots WHERE snapshot_id=?",
                                    (snapshot_id,)).fetchone()
            if row is None:
                _fail("ST_STORAGE_REFERENCE_MISSING", "小剧场历史快照引用不存在；请从完整备份恢复。")
            self.snapshots[snapshot_id] = self.loads(row["data_json"])
        # Multiple branches/receipts may reference this same immutable value.
        return deepcopy(self.snapshots[snapshot_id])


def _meta(conn, key, default=None):
    row = conn.execute("SELECT value FROM db_meta WHERE key=?", (key,)).fetchone()
    return json.loads(row[0]) if row else default


def _set_meta(conn, key, value):
    conn.execute("INSERT INTO db_meta(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                 (key, _json(value)))


def _ordinal(conn, table, where="", values=()):
    row = conn.execute("SELECT COALESCE(MAX(ordinal),-1)+1 FROM " + table + where, values).fetchone()
    return row[0]


def _outline_item(message):
    if not isinstance(message, dict):
        return {"title": "", "heading": False, "character_count": 0}
    # Imported here at use time, after the store module has finished loading.
    from .sillytavern_store import _outline_title_parts, _message_line
    text = message.get("text") if isinstance(message.get("text"), str) else ""
    title, heading = _outline_title_parts(text)
    return {"message_id": message.get("message_id"), "role": message.get("role"),
            "origin": message.get("origin"), "name": message.get("name") or "",
            "title": title, "heading": heading, "line": _message_line(message),
            "send_date": message.get("send_date"), "hidden": message.get("hidden") is True,
            "character_count": len(text)}


class ScopedState(dict):
    """Loaded records plus a baseline; unloaded fields are never deleted on save."""
    def __init__(self, value, repository, codec, *, writable=False):
        super().__init__(value)
        self.repository, self.codec, self.writable = repository, codec, writable
        self.connection = codec.conn
        self.branch_modes = {}
        self.full_branches = set()
        self.full_jobs = set()
        self.baseline = None

    def checkpoint(self):
        self.baseline = deepcopy(dict(self))

    def flush(self):
        if not self.writable:
            _fail("ST_STORAGE_SCOPE_READ_ONLY", "这个存储读取不能写入；请使用局部写事务。")
        self.repository._save_scope(self)


class SillyTavernRepository:
    def __init__(self, root, *, database=None, initialize=True, daily_backup=True):
        self.root = Path(root).resolve()
        self.path = Path(database).resolve() if database else self.root / DATABASE_NAME
        self.backup_status = {"ok": True, "status": "not_due"}
        if initialize:
            self.root.mkdir(parents=True, exist_ok=True)
            if not self.path.exists():
                if (self.root / "state.json").exists():
                    _fail("ST_STORAGE_MIGRATION_REQUIRED",
                          "现有小剧场需要先完成存储迁移；原存档保留，尚未切换。")
                create_database(self.path)
                with self.connection(write=True, require_complete=False) as conn:
                    self._import(conn, {"schema": LEGACY_SCHEMA, "sources": {}, "theaters": {},
                                        "requests": {}, "saved_at": None})
            with self.connection() as conn:
                if _meta(conn, "schema") != DATABASE_SCHEMA:
                    _fail("ST_STORAGE_INVALID", "小剧场数据库版本无法解释；原文件保留。")
            with self.connection(write=True) as conn:
                for statement in _TRANSLATION_TABLES:
                    conn.execute(statement)
                for statement in _ORDER_INDEXES:
                    conn.execute(statement)
            if daily_backup:
                self.daily_backup()

    @contextmanager
    def connection(self, *, write=False, require_complete=True):
        conn = None
        try:
            # mode=rw never creates a replacement for a missing published database.
            conn = sqlite3.connect(self.path.as_uri() + "?mode=rw", uri=True,
                                   timeout=1.5, isolation_level=None)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys=ON")
            conn.execute("PRAGMA synchronous=FULL")
            conn.execute("PRAGMA busy_timeout=1500")
            conn.create_function("st_casefold", 1, lambda value: value.casefold() if isinstance(value, str) else "")
            conn.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            if require_complete and _meta(conn, "migration_complete") is not True:
                _fail("ST_STORAGE_MIGRATION_INCOMPLETE", "小剧场候选数据库尚未完成迁移核对；原件保留。")
            yield conn
            conn.commit()
        except (sqlite3.Error, OSError) as exc:
            if conn is not None:
                conn.rollback()
            _storage_failure(exc)
        except BaseException:
            if conn is not None:
                conn.rollback()
            raise
        finally:
            if conn is not None:
                conn.close()

    @staticmethod
    def _source_rows(conn, codec):
        return {row["source_key"]: codec.loads(row["data_json"])
                for row in conn.execute("SELECT source_key,data_json FROM sources ORDER BY ordinal")}

    def _branch(self, conn, codec, theater_id, branch_id, *, messages=True, memory=True,
                director=True, materials=True, receipts="append", all_parts=False):
        row = conn.execute("SELECT data_json FROM branches WHERE theater_key=? AND branch_key=?",
                           (theater_id, branch_id)).fetchone()
        if row is None:
            return None
        branch = codec.loads(row["data_json"])
        modes = {"messages": messages, "director_messages": director, "receipts": receipts,
                 "memory": memory, "materials": materials, "arrangement_snapshot": materials}
        fields = list(_BRANCH_PARTS) if all_parts else [field for field, mode in modes.items() if mode is not False]
        if not fields:
            return branch
        for part in conn.execute("SELECT field,layout,data_json FROM branch_parts WHERE theater_key=? AND branch_key=? "
                                 "AND field IN (" + ",".join("?" for _ in fields) + ")",
                                 (theater_id, branch_id, *fields)):
            field = part["field"]
            mode = True if all_parts else modes.get(field, True)
            if mode is False:
                continue
            if part["layout"] == 1:
                branch[field] = [] if mode == "append" else self._items(conn, codec, theater_id, branch_id, field)
            elif part["layout"] == 2:
                branch[field] = codec.loads(part["data_json"])
                branch[field]["pages"] = self._items(conn, codec, theater_id, branch_id, "memory_pages")
            else:
                branch[field] = codec.loads(part["data_json"])
        return branch

    @staticmethod
    def _items(conn, codec, theater_id, branch_id, kind, *, offset=0, limit=None):
        sql = "SELECT snapshot_id FROM branch_items WHERE theater_key=? AND branch_key=? AND kind=? ORDER BY position"
        values = [theater_id, branch_id, kind]
        if limit is not None:
            sql += " LIMIT ? OFFSET ?"
            values += [limit, offset]
        return [codec.thaw(row[0]) for row in conn.execute(sql, values)]

    @staticmethod
    def _job(conn, codec, theater_id, job_id, *, detail=True):
        row = conn.execute("SELECT data_json FROM jobs WHERE theater_key=? AND job_key=?",
                           (theater_id, job_id)).fetchone()
        if row is None:
            return None
        job = codec.loads(row[0])
        if detail:
            for part in conn.execute("SELECT field,snapshot_id FROM job_parts WHERE theater_key=? AND job_key=?",
                                     (theater_id, job_id)):
                job[part["field"]] = codec.thaw(part["snapshot_id"])
        return job

    def _load_scope(self, conn, scope=None, *, theater_id=None, branch_id=None, job_ids=(),
                    messages=True, memory=True, director=True, materials=True, receipts="append",
                    sources=True, jobs="active", job_details=True, writable=False):
        scope = scope if isinstance(scope, dict) else {}
        theater_id = theater_id or scope.get("theater_id")
        branch_id = branch_id or scope.get("branch_id")
        codec = Codec(conn)
        value = {row["key"]: codec.loads(row["data_json"])
                 for row in conn.execute("SELECT key,data_json FROM state_meta ORDER BY ordinal")}
        value.update(sources=self._source_rows(conn, codec) if sources else {}, theaters={}, requests={})
        state = ScopedState(value, self, codec, writable=writable)
        if theater_id:
            row = conn.execute("SELECT data_json FROM theaters WHERE theater_key=?", (theater_id,)).fetchone()
            if row:
                theater = codec.loads(row[0])
                theater.update(branches={}, jobs={})
                value["theaters"][theater_id] = theater
                for item in conn.execute("SELECT branch_key,data_json FROM branches WHERE theater_key=? ORDER BY ordinal",
                                         (theater_id,)):
                    theater["branches"][item["branch_key"]] = codec.loads(item["data_json"])
                if branch_id is not None and branch_id in theater["branches"]:
                    theater["branches"][branch_id] = self._branch(
                        conn, codec, theater_id, branch_id, messages=messages, memory=memory,
                        director=director, materials=materials, receipts=receipts)
                    state.branch_modes[(theater_id, branch_id)] = {
                        "messages": messages, "director_messages": director, "receipts": receipts,
                        "memory": memory, "materials": materials, "arrangement_snapshot": materials}
                    state.full_branches.add((theater_id, branch_id))
                if jobs == "active":
                    for job in conn.execute("SELECT job_key,data_json FROM jobs INDEXED BY jobs_active_order WHERE theater_key=? AND status IN ('queued','running') ORDER BY ordinal",
                                            (theater_id,)):
                        theater["jobs"][job["job_key"]] = codec.loads(job["data_json"])
                elif jobs not in ("none", None, False):
                    _fail("ST_STORAGE_SCOPE_INVALID", "任务读取范围需要明确为 active 或 none。")
                for job_id in dict.fromkeys(job_ids or ()):
                    job = self._job(conn, codec, theater_id, job_id, detail=job_details)
                    if job is not None:
                        theater["jobs"][job_id] = job
                        if job_details:
                            state.full_jobs.add((theater_id, job_id))
        state.checkpoint()
        return state

    def read_scope(self, scope=None, **options):
        with self.connection() as conn:
            return self._load_scope(conn, scope, **options)

    @contextmanager
    def edit_scope(self, scope=None, **options):
        with self.connection(write=True) as conn:
            state = self._load_scope(conn, scope, writable=True, **options)
            yield state
            state.flush()

    @staticmethod
    def _upsert_entity(conn, table, key_name, key, data_json):
        existing = conn.execute("SELECT ordinal FROM " + table + " WHERE " + key_name + "=?", (key,)).fetchone()
        ordinal = existing[0] if existing else _ordinal(conn, table)
        conn.execute("INSERT INTO " + table + "(" + key_name + ",ordinal,data_json) VALUES(?,?,?) "
                     "ON CONFLICT(" + key_name + ") DO UPDATE SET data_json=excluded.data_json",
                     (key, ordinal, data_json))

    def _put_item(self, conn, codec, theater_id, branch_id, kind, position, item):
        is_message = kind in ("messages", "director_messages") and isinstance(item, dict)
        text = item.get("text") if is_message else None
        conn.execute("INSERT INTO branch_items(theater_key,branch_key,kind,position,snapshot_id,text_id,"
                     "message_id,role,request_id,outline_json) VALUES(?,?,?,?,?,?,?,?,?,?) "
                     "ON CONFLICT(theater_key,branch_key,kind,position) DO UPDATE SET "
                     "snapshot_id=excluded.snapshot_id,text_id=excluded.text_id,message_id=excluded.message_id,"
                     "role=excluded.role,request_id=excluded.request_id,outline_json=excluded.outline_json",
                     (theater_id, branch_id, kind, position, codec.freeze(item),
                      codec.content(text) if isinstance(text, str) else None,
                      item.get("message_id") if is_message else None, item.get("role") if is_message else None,
                      item.get("request_id") if is_message else None, _json(_outline_item(item)) if is_message else None))

    def _put_items(self, conn, codec, theater_id, branch_id, kind, values, before=None, *, append=False):
        if append:
            start = conn.execute("SELECT COALESCE(MAX(position),-1)+1 FROM branch_items WHERE theater_key=? AND branch_key=? AND kind=?",
                                 (theater_id, branch_id, kind)).fetchone()[0]
            for index, item in enumerate(values):
                self._put_item(conn, codec, theater_id, branch_id, kind, start + index, item)
            return
        prior = before if isinstance(before, list) else []
        for index, item in enumerate(values):
            if index >= len(prior) or item != prior[index]:
                self._put_item(conn, codec, theater_id, branch_id, kind, index, item)
        conn.execute("DELETE FROM branch_items WHERE theater_key=? AND branch_key=? AND kind=? AND position>=?",
                     (theater_id, branch_id, kind, len(values)))

    def _put_part(self, conn, codec, theater_id, branch_id, field, value, before=None, *, append=False):
        layout, metadata = 0, value
        if field in ("messages", "director_messages", "receipts") and isinstance(value, list):
            layout, metadata = 1, None
            self._put_items(conn, codec, theater_id, branch_id, field, value, before, append=append)
        elif field == "memory" and isinstance(value, dict) and isinstance(value.get("pages"), list):
            layout, metadata = 2, {key: item for key, item in value.items() if key != "pages"}
            self._put_items(conn, codec, theater_id, branch_id, "memory_pages", value["pages"],
                            before.get("pages") if isinstance(before, dict) else None)
        else:
            kind = "memory_pages" if field == "memory" else field
            conn.execute("DELETE FROM branch_items WHERE theater_key=? AND branch_key=? AND kind=?",
                         (theater_id, branch_id, kind))
        conn.execute("INSERT INTO branch_parts(theater_key,branch_key,field,layout,data_json) VALUES(?,?,?,?,?) "
                     "ON CONFLICT(theater_key,branch_key,field) DO UPDATE SET layout=excluded.layout,data_json=excluded.data_json",
                     (theater_id, branch_id, field, layout, codec.dumps(metadata)))

    def _put_branch(self, conn, codec, theater_id, branch_id, branch, before=None, modes=None):
        old = before if isinstance(before, dict) else {}
        metadata = {key: value for key, value in branch.items() if key not in _BRANCH_PARTS}
        old_metadata = {key: value for key, value in old.items() if key not in _BRANCH_PARTS}
        if before is None or metadata != old_metadata:
            existing = conn.execute("SELECT ordinal FROM branches WHERE theater_key=? AND branch_key=?",
                                    (theater_id, branch_id)).fetchone()
            conn.execute("INSERT INTO branches(theater_key,branch_key,ordinal,data_json) VALUES(?,?,?,?) "
                         "ON CONFLICT(theater_key,branch_key) DO UPDATE SET data_json=excluded.data_json",
                         (theater_id, branch_id, existing[0] if existing else _ordinal(conn, "branches", " WHERE theater_key=?", (theater_id,)),
                          codec.dumps(metadata)))
        for field in _BRANCH_PARTS:
            mode = (modes or {}).get(field, True)
            if mode is False:
                # An explicitly assigned field is a write even when it was not read.
                if field not in branch:
                    continue
            if field not in branch:
                if field in old:
                    conn.execute("DELETE FROM branch_parts WHERE theater_key=? AND branch_key=? AND field=?",
                                 (theater_id, branch_id, field))
                    conn.execute("DELETE FROM branch_items WHERE theater_key=? AND branch_key=? AND kind=?",
                                 (theater_id, branch_id, "memory_pages" if field == "memory" else field))
                continue
            value = branch[field]
            if mode == "append":
                if value:
                    # The append buffer is consumed after each flush so view() can flush safely.
                    self._put_part(conn, codec, theater_id, branch_id, field, value, append=True)
                continue
            if field not in old or value != old[field]:
                self._put_part(conn, codec, theater_id, branch_id, field, value, old.get(field))
        if any(field in branch and (field not in old or branch[field] != old.get(field))
               for field in ("materials", "arrangement_snapshot")):
            refs = set()
            # Include the other current part when only one part was loaded/assigned.
            for field in ("materials", "arrangement_snapshot"):
                value = branch.get(field)
                if field not in branch:
                    part = conn.execute("SELECT data_json FROM branch_parts WHERE theater_key=? AND branch_key=? AND field=?",
                                        (theater_id, branch_id, field)).fetchone()
                    value = codec.loads(part[0]) if part else None
                if isinstance(value, dict):
                    refs.update(item.get("source_id") for item in value.get("source_refs", [])
                                if isinstance(item, dict) and isinstance(item.get("source_id"), str))
            conn.execute("DELETE FROM branch_source_refs WHERE theater_key=? AND branch_key=?", (theater_id, branch_id))
            conn.executemany("INSERT INTO branch_source_refs(theater_key,branch_key,source_key) VALUES(?,?,?)",
                             [(theater_id, branch_id, source_id) for source_id in refs])

    def _put_job(self, conn, codec, theater_id, job_id, job, before=None, *, full=True):
        metadata = {key: item for key, item in job.items() if key not in _JOB_PARTS}
        old = before if isinstance(before, dict) else {}
        old_metadata = {key: item for key, item in old.items() if key not in _JOB_PARTS}
        if before is None or metadata != old_metadata:
            scope = metadata.get("scope") or {}
            existing = conn.execute("SELECT ordinal FROM jobs WHERE theater_key=? AND job_key=?",
                                    (theater_id, job_id)).fetchone()
            conn.execute("INSERT INTO jobs(theater_key,job_key,ordinal,branch_key,status,owner,data_json) VALUES(?,?,?,?,?,?,?) "
                         "ON CONFLICT(theater_key,job_key) DO UPDATE SET branch_key=excluded.branch_key,status=excluded.status,"
                         "owner=excluded.owner,data_json=excluded.data_json",
                         (theater_id, job_id, existing[0] if existing else _ordinal(conn, "jobs", " WHERE theater_key=?", (theater_id,)),
                          scope.get("branch_id"), metadata.get("status"), metadata.get("owner"), codec.dumps(metadata)))
        for field in _JOB_PARTS:
            if field in job and (field not in old or job[field] != old[field]):
                conn.execute("INSERT INTO job_parts(theater_key,job_key,field,snapshot_id) VALUES(?,?,?,?) "
                             "ON CONFLICT(theater_key,job_key,field) DO UPDATE SET snapshot_id=excluded.snapshot_id",
                             (theater_id, job_id, field, codec.freeze(job[field])))
            elif full and field in old and field not in job:
                conn.execute("DELETE FROM job_parts WHERE theater_key=? AND job_key=? AND field=?", (theater_id, job_id, field))

    def _put_request(self, conn, codec, request_id, request):
        metadata = {key: item for key, item in request.items() if key not in ("payload", "result")}
        # Presence is recorded separately from SQL NULL so explicit JSON null round-trips.
        metadata_json = codec.dumps({"fields": metadata, "payload_present": "payload" in request,
                                     "result_present": "result" in request})
        conn.execute("INSERT INTO requests(request_key,ordinal,operation,payload_id,result_id,data_json) VALUES(?,?,?,?,?,?) "
                     "ON CONFLICT(request_key) DO UPDATE SET operation=excluded.operation,payload_id=excluded.payload_id,"
                     "result_id=excluded.result_id,data_json=excluded.data_json",
                     (request_id, _ordinal(conn, "requests"), request.get("operation"),
                      codec.freeze(request["payload"]) if "payload" in request else None,
                      codec.freeze(request["result"]) if "result" in request else None, metadata_json))

    @staticmethod
    def _request(conn, codec, request_id):
        row = conn.execute("SELECT * FROM requests WHERE request_key=?", (request_id,)).fetchone()
        if row is None:
            return None
        wrapped = codec.loads(row["data_json"])
        request = wrapped["fields"]
        if wrapped["payload_present"]:
            request["payload"] = codec.thaw(row["payload_id"])
        if wrapped["result_present"]:
            request["result"] = codec.thaw(row["result_id"])
        return request

    def request(self, request_id):
        with self.connection() as conn:
            return self._request(conn, Codec(conn), request_id)

    def _save_scope(self, state):
        conn, codec, before = state.connection, state.codec, state.baseline
        changed = False
        for key in set(before) | set(state):
            if key in ("sources", "theaters", "requests", "saved_at"):
                continue
            if key not in state:
                conn.execute("DELETE FROM state_meta WHERE key=?", (key,))
                changed = True
            elif key not in before or state[key] != before[key]:
                self._upsert_entity(conn, "state_meta", "key", key, codec.dumps(state[key]))
                changed = True
        for key in set(before["sources"]) - set(state["sources"]):
            conn.execute("DELETE FROM sources WHERE source_key=?", (key,))
            changed = True
        for key, value in state["sources"].items():
            if key not in before["sources"] or value != before["sources"][key]:
                self._upsert_entity(conn, "sources", "source_key", key, codec.dumps(value))
                changed = True
        for theater_id in set(before["theaters"]) - set(state["theaters"]):
            conn.execute("DELETE FROM theaters WHERE theater_key=?", (theater_id,))
            conn.execute("DELETE FROM translation_glossary WHERE scope_key=?", ("theater:" + theater_id,))
            changed = True
        for theater_id, theater in state["theaters"].items():
            old = before["theaters"].get(theater_id)
            if old is not None and theater == old:
                continue
            changed = True
            metadata = {key: item for key, item in theater.items() if key not in ("branches", "jobs")}
            old_metadata = {key: item for key, item in (old or {}).items() if key not in ("branches", "jobs")}
            if old is None or metadata != old_metadata:
                self._upsert_entity(conn, "theaters", "theater_key", theater_id, codec.dumps(metadata))
            old_branches = (old or {}).get("branches", {})
            for branch_id in set(old_branches) - set(theater["branches"]):
                conn.execute("DELETE FROM jobs WHERE theater_key=? AND branch_key=?", (theater_id, branch_id))
                conn.execute("DELETE FROM branches WHERE theater_key=? AND branch_key=?", (theater_id, branch_id))
            for branch_id, branch in theater["branches"].items():
                prior = old_branches.get(branch_id)
                if prior is None or branch != prior:
                    self._put_branch(conn, codec, theater_id, branch_id, branch, prior,
                                     state.branch_modes.get((theater_id, branch_id)))
            old_jobs = (old or {}).get("jobs", {})
            for job_id in set(old_jobs) - set(theater["jobs"]):
                conn.execute("DELETE FROM jobs WHERE theater_key=? AND job_key=?", (theater_id, job_id))
            for job_id, job in theater["jobs"].items():
                if job_id not in old_jobs or job != old_jobs[job_id]:
                    self._put_job(conn, codec, theater_id, job_id, job, old_jobs.get(job_id),
                                  full=(theater_id, job_id) in state.full_jobs or job_id not in old_jobs)
        for request_id in set(before["requests"]) - set(state["requests"]):
            conn.execute("DELETE FROM requests WHERE request_key=?", (request_id,))
            changed = True
        for request_id, request in state["requests"].items():
            if request_id not in before["requests"] or request != before["requests"][request_id]:
                self._put_request(conn, codec, request_id, request)
                changed = True
        if changed:
            state["saved_at"] = _now()
            self._upsert_entity(conn, "state_meta", "key", "saved_at", codec.dumps(state["saved_at"]))
            _set_meta(conn, "change_sequence", int(_meta(conn, "change_sequence", 0)) + 1)
        for (theater_id, branch_id), modes in state.branch_modes.items():
            branch = state.get("theaters", {}).get(theater_id, {}).get("branches", {}).get(branch_id)
            if branch:
                for field, mode in modes.items():
                    if mode == "append" and isinstance(branch.get(field), list):
                        branch[field] = []
        state.checkpoint()

    def list_jobs(self, scope=None, *, statuses=(), owner=None):
        scope = scope if isinstance(scope, dict) else {}
        clauses, values = [], []
        for field, column in (("theater_id", "theater_key"), ("branch_id", "branch_key")):
            if scope.get(field):
                clauses.append(column + "=?")
                values.append(scope[field])
        if statuses:
            clauses.append("status IN (" + ",".join("?" for _ in statuses) + ")")
            values.extend(statuses)
        if owner is not None:
            clauses.append("owner=?")
            values.append(owner)
        sql = "SELECT data_json FROM jobs" + (" WHERE " + " AND ".join(clauses) if clauses else "") + " ORDER BY theater_key,ordinal"
        with self.connection() as conn:
            codec = Codec(conn)
            return [codec.loads(row[0]) for row in conn.execute(sql, values)]

    def get_job(self, scope, request_id, *, detail=False):
        with self.connection() as conn:
            job = self._job(conn, Codec(conn), (scope or {}).get("theater_id"), request_id, detail=detail)
            return job if job and (job.get("scope") or {}).get("branch_id") == (scope or {}).get("branch_id") else None

    def request_page(self, scope, *, offset=0, limit=20):
        with self.connection() as conn:
            codec = Codec(conn)
            values = ((scope or {}).get("theater_id"), (scope or {}).get("branch_id"))
            total = conn.execute("SELECT COUNT(*) FROM jobs WHERE theater_key=? AND branch_key=?", values).fetchone()[0]
            items = [codec.loads(row[0]) for row in conn.execute(
                "SELECT data_json FROM jobs WHERE theater_key=? AND branch_key=? ORDER BY ordinal DESC LIMIT ? OFFSET ?",
                (*values, limit, offset))]
            return {"items": items, "total": total, "offset": offset, "limit": limit}

    def has_reply(self, scope, request_id, *, kind="actor"):
        with self.connection() as conn:
            return conn.execute("SELECT 1 FROM branch_items WHERE theater_key=? AND branch_key=? AND kind=? AND request_id=? AND role='assistant' LIMIT 1",
                                ((scope or {}).get("theater_id"), (scope or {}).get("branch_id"),
                                 "director_messages" if kind == "director" else "messages", request_id)).fetchone() is not None

    def dependencies(self, source_id, *, conn=None):
        if conn is None:
            with self.connection() as opened:
                return self.dependencies(source_id, conn=opened)
        codec = Codec(conn)
        result = []
        for row in conn.execute("SELECT r.theater_key,r.branch_key,t.data_json AS theater_json,b.data_json AS branch_json "
                                "FROM branch_source_refs r JOIN theaters t ON t.theater_key=r.theater_key "
                                "JOIN branches b ON b.theater_key=r.theater_key AND b.branch_key=r.branch_key "
                                "WHERE r.source_key=? ORDER BY t.ordinal,b.ordinal", (source_id,)):
            theater, branch = codec.loads(row["theater_json"]), codec.loads(row["branch_json"])
            result.append({"theater_id": row["theater_key"], "title": theater.get("title"),
                           "branch_id": row["branch_key"], "branch_title": branch.get("title")})
        return result

    def catalog(self):
        with self.connection() as conn:
            codec = Codec(conn)
            result = {"sources": list(self._source_rows(conn, codec).values()), "theaters": []}
            for row in conn.execute("SELECT theater_key,data_json FROM theaters ORDER BY ordinal"):
                theater = codec.loads(row["data_json"])
                theater["branches"] = {item["branch_key"]: codec.loads(item["data_json"])
                                       for item in conn.execute("SELECT branch_key,data_json FROM branches WHERE theater_key=? ORDER BY ordinal",
                                                                (row["theater_key"],))}
                result["theaters"].append(theater)
            return result

    def page(self, conn, codec, scope, *, offset=None, limit=20, query=None):
        theater_id, branch_id = (scope or {}).get("theater_id"), (scope or {}).get("branch_id")
        limit = max(1, min(100, limit if type(limit) is int else 20))
        base = " FROM branch_items WHERE theater_key=? AND branch_key=? AND kind='messages'"
        values = [theater_id, branch_id]
        total = conn.execute("SELECT COUNT(*)" + base, values).fetchone()[0]
        searched = isinstance(query, str) and bool(query)
        # Search may inspect the selected branch's current body; unrelated history is never joined.
        if searched:
            base = (" FROM branch_items i JOIN immutable_contents c ON c.content_id=i.text_id "
                    "WHERE i.theater_key=? AND i.branch_key=? AND i.kind='messages' "
                    "AND instr(st_casefold(c.text_value),?)>0")
            values.append(query.casefold())
        matched = conn.execute("SELECT COUNT(*)" + base, values).fetchone()[0]
        if type(offset) is not int or offset < 0:
            offset = max(0, matched - limit)
        prefix = "i." if searched else ""
        rows = conn.execute("SELECT " + prefix + "snapshot_id" + base + " ORDER BY " + prefix + "position LIMIT ? OFFSET ?",
                            values + [limit, offset])
        return {"messages": [codec.thaw(row[0]) for row in rows], "message_total": total,
                "matched_total": matched, "offset": offset, "limit": limit}

    def outline(self, scope):
        with self.connection() as conn:
            rows = conn.execute("SELECT outline_json FROM branch_items WHERE theater_key=? AND branch_key=? AND kind='messages' ORDER BY position",
                                ((scope or {}).get("theater_id"), (scope or {}).get("branch_id")))
            return [{"index": index, **json.loads(row[0])} for index, row in enumerate(rows)]

    def export_state(self, *, conn=None):
        if conn is None:
            with self.connection() as opened:
                return self.export_state(conn=opened)
        codec = Codec(conn)
        state = {row["key"]: codec.loads(row["data_json"])
                 for row in conn.execute("SELECT key,data_json FROM state_meta ORDER BY ordinal")}
        state.update(sources=self._source_rows(conn, codec), theaters={}, requests={})
        for row in conn.execute("SELECT theater_key,data_json FROM theaters ORDER BY ordinal"):
            theater_id = row["theater_key"]
            theater = codec.loads(row["data_json"])
            theater.update(branches={}, jobs={})
            for branch in conn.execute("SELECT branch_key FROM branches WHERE theater_key=? ORDER BY ordinal", (theater_id,)):
                theater["branches"][branch[0]] = self._branch(conn, codec, theater_id, branch[0], all_parts=True)
            for job in conn.execute("SELECT job_key FROM jobs WHERE theater_key=? ORDER BY ordinal", (theater_id,)):
                theater["jobs"][job[0]] = self._job(conn, codec, theater_id, job[0])
            state["theaters"][theater_id] = theater
        for row in conn.execute("SELECT request_key FROM requests ORDER BY ordinal"):
            state["requests"][row[0]] = self._request(conn, codec, row[0])
        return state

    def _import(self, conn, state):
        if (not isinstance(state, dict) or state.get("schema") != LEGACY_SCHEMA
                or any(not isinstance(state.get(key), dict) for key in ("sources", "theaters", "requests"))):
            _fail("ST_STORAGE_INVALID", "旧小剧场存档结构无法解释；原件保留。")
        codec = Codec(conn)
        for ordinal, (key, value) in enumerate(state.items()):
            if key not in ("sources", "theaters", "requests"):
                conn.execute("INSERT INTO state_meta(key,ordinal,data_json) VALUES(?,?,?)", (key, ordinal, codec.dumps(value)))
        for key, source in state["sources"].items():
            self._upsert_entity(conn, "sources", "source_key", key, codec.dumps(source))
        for theater_id, theater in state["theaters"].items():
            self._upsert_entity(conn, "theaters", "theater_key", theater_id,
                                codec.dumps({key: item for key, item in theater.items() if key not in ("branches", "jobs")}))
            for branch_id, branch in theater.get("branches", {}).items():
                self._put_branch(conn, codec, theater_id, branch_id, branch)
            for job_id, job in theater.get("jobs", {}).items():
                self._put_job(conn, codec, theater_id, job_id, job)
        for request_id, request in state["requests"].items():
            self._put_request(conn, codec, request_id, request)
        _set_meta(conn, "schema", DATABASE_SCHEMA)
        _set_meta(conn, "migration_complete", True)
        _set_meta(conn, "created_at", _now())
        _set_meta(conn, "change_sequence", 1 if state["theaters"] or state["sources"] else 0)

    def theater_exists(self, theater_id):
        if not isinstance(theater_id, str) or not theater_id:
            return False
        with self.connection() as conn:
            return conn.execute("SELECT 1 FROM theaters WHERE theater_key=? LIMIT 1", (theater_id,)).fetchone() is not None

    def get_translation_glossary(self, theater_id=None):
        with self.connection() as conn:
            global_rows = [
                {"source": row["source_term"], "target": row["target_term"]}
                for row in conn.execute(
                    "SELECT source_term, target_term FROM translation_glossary "
                    "WHERE scope_key='global' ORDER BY rowid ASC, norm_source ASC"
                )
            ]
            theater_rows = []
            if isinstance(theater_id, str) and theater_id:
                theater_rows = [
                    {"source": row["source_term"], "target": row["target_term"]}
                    for row in conn.execute(
                        "SELECT source_term, target_term FROM translation_glossary "
                        "WHERE scope_key=? ORDER BY rowid ASC, norm_source ASC",
                        ("theater:" + theater_id,),
                    )
                ]
            return global_rows, theater_rows

    def save_translation_glossary(self, scope_key, entries, now=None):
        stamp = now or _now()
        with self.connection(write=True) as conn:
            conn.execute("DELETE FROM translation_glossary WHERE scope_key=?", (scope_key,))
            for entry in entries or ():
                source_term = entry["source"]
                target_term = entry["target"]
                conn.execute(
                    "INSERT INTO translation_glossary(scope_key, norm_source, source_term, target_term, updated_at) "
                    "VALUES(?,?,?,?,?)",
                    (scope_key, source_term.strip().lower(), source_term, target_term, stamp),
                )
            _set_meta(conn, "change_sequence", int(_meta(conn, "change_sequence", 0)) + 1)

    def get_translation_usage(self, year_month):
        with self.connection() as conn:
            row = conn.execute(
                "SELECT char_count FROM translation_usage WHERE year_month=?",
                (year_month,),
            ).fetchone()
            return int(row["char_count"]) if row is not None else 0

    def get_cached_translations(self, cache_keys):
        keys = [key for key in dict.fromkeys(cache_keys or ()) if isinstance(key, str) and key]
        if not keys:
            return {}
        with self.connection() as conn:
            found = {}
            for idx in range(0, len(keys), 200):
                batch = keys[idx:idx + 200]
                placeholders = ",".join("?" for _ in batch)
                for row in conn.execute(
                    "SELECT cache_key, translated_text FROM translation_cache WHERE cache_key IN (" + placeholders + ")",
                    batch,
                ):
                    found[row["cache_key"]] = row["translated_text"]
            return found

    def reserve_translation_chars(self, year_month, add_chars, limit_chars, now=None):
        amount = int(add_chars or 0)
        limit = int(limit_chars or 0)
        stamp = now or _now()
        with self.connection(write=True) as conn:
            row = conn.execute(
                "SELECT char_count FROM translation_usage WHERE year_month=?",
                (year_month,),
            ).fetchone()
            current = int(row["char_count"]) if row is not None else 0
            if amount <= 0:
                return current
            if limit > 0 and current + amount > limit:
                _fail(
                    "ST_TRANSLATION_BUDGET_LIMIT",
                    f"本月翻译字符数将超过保护上限（已用 {current} / 上限 {limit}，本次需 {amount} 字符）；未发起翻译请求。",
                    409,
                    year_month=year_month,
                    used_chars=current,
                    required_chars=amount,
                    monthly_char_limit=limit,
                )
            updated = current + amount
            conn.execute(
                "INSERT INTO translation_usage(year_month, char_count, updated_at) VALUES(?,?,?) "
                "ON CONFLICT(year_month) DO UPDATE SET char_count=excluded.char_count, updated_at=excluded.updated_at",
                (year_month, updated, stamp),
            )
            return updated

    def refund_translation_chars(self, year_month, refund_chars, now=None):
        amount = int(refund_chars or 0)
        if amount <= 0:
            return self.get_translation_usage(year_month)
        stamp = now or _now()
        with self.connection(write=True) as conn:
            row = conn.execute(
                "SELECT char_count FROM translation_usage WHERE year_month=?",
                (year_month,),
            ).fetchone()
            current = int(row["char_count"]) if row is not None else 0
            updated = max(0, current - amount)
            conn.execute(
                "INSERT INTO translation_usage(year_month, char_count, updated_at) VALUES(?,?,?) "
                "ON CONFLICT(year_month) DO UPDATE SET char_count=excluded.char_count, updated_at=excluded.updated_at",
                (year_month, updated, stamp),
            )
            return updated

    def delete_theater_glossary(self, theater_id):
        if not isinstance(theater_id, str) or not theater_id:
            return
        with self.connection(write=True) as conn:
            conn.execute("DELETE FROM translation_glossary WHERE scope_key=?", ("theater:" + theater_id,))

    def save_cached_translations(self, rows, *, max_rows=20000):
        if not rows:
            return 0
        stamp = _now()
        with self.connection(write=True) as conn:
            saved = 0
            for item in rows:
                if isinstance(item, dict):
                    values = (
                        item["cache_key"],
                        item.get("engine", "google_v2"),
                        item["target_lang"],
                        item["source_text"],
                        item["translated_text"],
                        int(item.get("char_count", 0)),
                        item.get("created_at") or stamp,
                    )
                else:
                    values = tuple(item)
                conn.execute(
                    "INSERT INTO translation_cache(cache_key, engine, target_lang, source_text, translated_text, char_count, created_at) "
                    "VALUES(?,?,?,?,?,?,?) "
                    "ON CONFLICT(cache_key) DO UPDATE SET "
                    "translated_text=excluded.translated_text, char_count=excluded.char_count, created_at=excluded.created_at",
                    values,
                )
                saved += 1
            if max_rows and max_rows > 0:
                total = conn.execute("SELECT COUNT(*) FROM translation_cache").fetchone()[0]
                if total > max_rows:
                    conn.execute(
                        "DELETE FROM translation_cache WHERE rowid IN ("
                        "SELECT rowid FROM translation_cache ORDER BY rowid ASC LIMIT ?"
                        ")",
                        (total - max_rows,),
                    )
            return saved

    def integrity(self):
        with self.connection() as conn:
            integrity = [row[0] for row in conn.execute("PRAGMA integrity_check")]
            foreign = [tuple(row) for row in conn.execute("PRAGMA foreign_key_check")]
            return {"ok": integrity == ["ok"] and not foreign, "integrity": integrity,
                    "foreign_key_errors": len(foreign)}

    def backup(self, destination, *, include_sources=True):
        destination = Path(destination).resolve()
        if destination.exists():
            _fail("ST_STORAGE_BACKUP_EXISTS", "备份目标已存在；请换一个新目录。")
        stage = destination.with_name(destination.name + ".pending-" + uuid.uuid4().hex)
        stage.mkdir(parents=True)
        try:
            source = sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True, timeout=1.5)
            target = sqlite3.connect(stage / DATABASE_NAME)
            try:
                busy_since = [None]
                def progress(status, _remaining, _total):
                    if status in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                        if busy_since[0] is None:
                            busy_since[0] = time.monotonic()
                        elif time.monotonic() - busy_since[0] > 1.5:
                            raise sqlite3.OperationalError("backup source busy")
                    else:
                        busy_since[0] = None
                source.backup(target, pages=256, progress=progress, sleep=0.05)
                target.commit()
            finally:
                target.close()
                source.close()
            if include_sources and (self.root / "sources").exists():
                shutil.copytree(self.root / "sources", stage / "sources")
            report = {"schema": "sillytavern-backup/1", "ok": True, "created_at": _now(),
                      "database": DATABASE_NAME, "sources_included": bool(include_sources),
                      "legacy_source_is_not_live": True}
            write_bytes_atomic(stage / "backup.json", _json(report).encode("utf-8"))
            os.replace(stage, destination)
            return {**report, "directory": str(destination)}
        except (OSError, sqlite3.Error) as exc:
            # Pending output remains distinguishable and never rotates a successful backup.
            _fail("ST_STORAGE_BACKUP_FAILED", "小剧场备份未完成；上一份成功备份保留。", 503,
                  reason=type(exc).__name__, pending_directory=str(stage))

    def daily_backup(self):
        today = time.strftime("%Y-%m-%d")
        try:
            with self.connection() as conn:
                sequence = int(_meta(conn, "change_sequence", 0))
                last_sequence = int(_meta(conn, "daily_backup_sequence", 0))
                last_day = _meta(conn, "daily_backup_day")
            if last_day == today or sequence <= last_sequence:
                return self.backup_status
            backup_root = self.root / "backups" / "daily"
            destination = backup_root / today
            if destination.exists():
                # A process can stop after publication but before the small bookkeeping commit.
                manifest = destination / "backup.json"
                if not manifest.exists():
                    _fail("ST_STORAGE_BACKUP_FAILED", "当日备份目录不完整；上一份成功备份保留。", 503)
            else:
                self.backup(destination, include_sources=False)
            with self.connection(write=True) as conn:
                _set_meta(conn, "daily_backup_sequence", sequence)
                _set_meta(conn, "daily_backup_day", today)
            successful = sorted(path for path in backup_root.iterdir()
                                if path.is_dir() and re.fullmatch(r"\d{4}-\d{2}-\d{2}", path.name)
                                and (path / "backup.json").exists())
            for old in successful[:-7]:
                # Every resolved deletion is a direct child of this explicit backup directory.
                if old.resolve().parent != backup_root.resolve():
                    _fail("ST_STORAGE_BACKUP_FAILED", "日备份目录范围异常；保留已有备份。", 503)
                shutil.rmtree(old)
            self.backup_status = {"ok": True, "status": "saved", "day": today, "directory": str(destination)}
        except (HostError, OSError) as exc:
            self.backup_status = {"ok": False, "status": "failed", "code": "ST_STORAGE_BACKUP_FAILED",
                                  "detail": "当日日备份未完成；游戏存档仍保留，上一份成功备份未覆盖。",
                                  "reason": getattr(exc, "code", type(exc).__name__)}
        return self.backup_status


def create_database(path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        _fail("ST_STORAGE_DATABASE_EXISTS", "候选数据库已存在；没有覆盖。")
    conn = sqlite3.connect(path, isolation_level=None)
    try:
        conn.execute("PRAGMA journal_mode=DELETE")
        conn.execute("PRAGMA synchronous=FULL")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.executescript(_DDL)
        for statement in _ORDER_INDEXES:
            conn.execute(statement)
        _set_meta(conn, "schema", DATABASE_SCHEMA)
        _set_meta(conn, "migration_complete", False)
    finally:
        conn.close()


def _counts(state):
    theaters = state.get("theaters", {})
    branches = [branch for theater in theaters.values() for branch in theater.get("branches", {}).values()]
    return {"sources": len(state.get("sources", {})), "theaters": len(theaters), "branches": len(branches),
            "messages": sum(len(branch.get("messages") or []) for branch in branches),
            "director_messages": sum(len(branch.get("director_messages") or []) for branch in branches),
            "memory_pages": sum(len((branch.get("memory") or {}).get("pages") or []) for branch in branches),
            "jobs": sum(len(theater.get("jobs", {})) for theater in theaters.values()),
            "requests": len(state.get("requests", {}))}


def migrate(root, *, database=None, legacy=None):
    """Build, verify, and atomically publish a new database without changing JSON."""
    root = Path(root).resolve()
    path = Path(database).resolve() if database else root / DATABASE_NAME
    legacy = Path(legacy).resolve() if legacy else root / "state.json"
    with path_lock(path):
        if path.exists():
            repository = SillyTavernRepository(root, database=path, daily_backup=False)
            report = repository.integrity()
            return {**report, "status": "already_migrated", "database": str(path), "legacy_unchanged": True}
        original = read_bytes(legacy)
        try:
            state = json.loads(original.decode("utf-8"))
        except (ValueError, UnicodeError):
            _fail("ST_STORAGE_INVALID", "旧小剧场存档不能解析；原件保留。")
        backup_root = root / "backups" / "migration"
        backup_root.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:8]
        backup = backup_root / ("state-" + stamp + ".json")
        write_bytes_atomic(backup, original)
        candidate = path.with_name(path.name + ".candidate-" + stamp)
        create_database(candidate)
        repository = SillyTavernRepository(root, database=candidate, initialize=False)
        with repository.connection(write=True, require_complete=False) as conn:
            repository._import(conn, state)
            _set_meta(conn, "migration_source", {"filename": legacy.name, "byte_count": len(original), "backup": str(backup)})
        exported = repository.export_state()
        integrity = repository.integrity()
        if exported != state or not integrity["ok"]:
            _fail("ST_STORAGE_MIGRATION_MISMATCH", "候选迁移核对未通过；原件和候选均保留，尚未切换。",
                  candidate=str(candidate), round_trip_equal=exported == state, integrity=integrity)
        # Detect a writer during migration; no timestamp/hash pin becomes a runtime prerequisite.
        if read_bytes(legacy) != original:
            _fail("ST_STORAGE_MIGRATION_SOURCE_CHANGED", "迁移期间原存档发生变化；候选保留，尚未切换。",
                  candidate=str(candidate))
        if path.exists():
            _fail("ST_STORAGE_DATABASE_EXISTS", "目标数据库已被另一次迁移创建；本候选保留。", candidate=str(candidate))
        os.replace(candidate, path)
        report = {"ok": True, "status": "migrated", "database": str(path), "legacy_backup": str(backup),
                  "legacy_unchanged": True, "round_trip_equal": True, "counts": _counts(state), **integrity}
        write_bytes_atomic(backup_root / ("migration-" + stamp + ".json"), _json(report).encode("utf-8"))
        return report


def export_legacy(root, destination, *, database=None):
    root, destination = Path(root).resolve(), Path(destination).resolve()
    if destination == root / "state.json":
        _fail("ST_STORAGE_EXPORT_TARGET", "请先导出到新的文件，在副本核对后再切旧入口。")
    repository = SillyTavernRepository(root, database=database, daily_backup=False)
    state = repository.export_state()
    write_bytes_atomic(destination, _json(state).encode("utf-8"), backup=True)
    return {"ok": True, "destination": str(destination), "counts": _counts(state), "contains_current_progress": True}


def main(argv=None):
    parser = argparse.ArgumentParser(description="Small-theater storage maintenance (stop the app before migration/rollback).")
    parser.add_argument("action", choices=("migrate", "export", "backup", "verify"))
    parser.add_argument("--root", required=True, help="The existing sillytavern data directory, preferably a copy for rehearsal.")
    parser.add_argument("--database", help="Optional database path for a separate candidate/rehearsal.")
    parser.add_argument("--legacy", help="Optional legacy state.json path for migrate or verify.")
    parser.add_argument("--output", help="New export file or backup directory.")
    args = parser.parse_args(argv)
    try:
        if args.action == "migrate":
            report = migrate(args.root, database=args.database, legacy=args.legacy)
        elif args.action == "export":
            if not args.output:
                parser.error("export requires --output")
            report = export_legacy(args.root, args.output, database=args.database)
        else:
            repository = SillyTavernRepository(args.root, database=args.database, daily_backup=False)
            if args.action == "backup":
                if not args.output:
                    parser.error("backup requires --output")
                report = repository.backup(args.output)
            else:
                report = repository.integrity()
                if args.legacy:
                    state = json.loads(read_bytes(args.legacy).decode("utf-8"))
                    report["round_trip_equal"] = repository.export_state() == state
                    report["ok"] = report["ok"] and report["round_trip_equal"]
        print(_json(report))
        return 0 if report.get("ok") else 1
    except HostError as exc:
        print(_json({"ok": False, "code": exc.code, "detail": exc.detail}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
