"""记忆索引（棒 BT · 记忆 M2 · 混合检索；《记忆系统设计v1.md》§2 第四层、§3 ③；契约 2 §5 派生侧文件、契约 3 §2.1 `retrieved`）。

索引是派生侧文件：可从事件日志整份重建，不进事件流。
  <局目录>/derived/memory_index/<index_version>.jsonl
  第一行头 {kind: "header", index_version, model, dimensions, text_template, created_at}；之后每行一个条目
  {id, kind ∈ fact|summary|past_constraint, page_id, fact_n, event_id, seq, branch_id, source_event_ids, text_sha256, dims, vec}。
  条目 id：fact `<page_id>#<n>`（n 从 1 起，对应 facts 下标 + 1）、摘要 `<page_id>#summary`、过期约束 `pc:<constraint.expired 的 event_id>`。
  index_version = sha256(模型名 · 维度 · 条目文本模板版本) 前 16 位：换其中任何一个 → 换文件名、整份重建；旧文件留着不读。

数据流（T-058 · M2a 已接进 MemoryService；本棒不接语义检索）：
  边界 pass（换场 / 重要事件 / 字数阈值 / POST /memory/pass）在提取提交页之后调 Embeddings.run_backfill：
    宿主锁内取当前分支谱系里应在、还没进索引（或文本变了）的条目（含已停用页与过期约束，去重，cap MEMORY_PASS_BACKFILL_MAX）
    → 锁外调 embedding（每批 ≤ EMBED_BATCH）→ 写回前核对局 / 分支 → MemoryIndex.add（遇到已存在的 id 跳过）
    → 报告 embedded / pending / index_version。旧账多时第一次补不完，报告留 pending，下一次 pass 继续。
  POST /memory/reindex → 同一单飞槽里的 reindex 任务：当前分支谱系里全部页（含已停用的）与过期约束整份重算，
    写临时文件后原子替换；中途失败保留旧文件。reindex 与补索引串行（同一个任务槽 + MemoryIndex 自己的写锁）。
  组包 memory.retrieve() → Embeddings.similarities()：查询文本 sha256 缓存命中就不调 → 余弦（M2b 才接进 narrator）。
  作废的页不删条目，查询时只认未停用页的条目（同分支、未作废、最近 N 拍、standing 去重都在 memory.retrieve 里筛）。启动不自动重建。
退化：没配 roles.embedding / 密钥取不到 / 调用失败（之后冷却 EMBED_COOLDOWN_S）/ 索引里没有条目 → 检索只走精确匹配，引擎日志一行，
`label()` 报 `unavailable(<原因>)`；叙述拍不因此失败。
"""
import hashlib
import json
import math
import operator
import os
import re
import threading
import time
from collections import OrderedDict
from copy import deepcopy
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from . import config, events as ev, memory_calls
from .model_layer import EmbeddingResult, embedding_adapter_from_config, text_sha256, delivery_of, delivery_info
from .model_roles import EMBEDDING_KINDS, SECRET_QUERY_KEYS
from .index_save import IndexSave, IndexSaveError
from atomic_io import read_bytes, path_lock

PAGE_TYPE = "memory.page_written"
EXPIRED_TYPE = "constraint.expired"
INDEX_DIRNAME = "memory_index"
KIND_LABELS = {"promise": "承诺", "secret": "秘密", "conflict": "冲突", "relation": "关系", "open_question": "未解的问题", "event": "事件"}


def index_version(model, dimensions):
    raw = f"{model or ''}\n{dimensions or 'native'}\n{config.MEMORY_INDEX_TEXT_TEMPLATE}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _canonical_endpoint(value):
    if not isinstance(value, str):
        raise ValueError('embedding space needs the actual request endpoint')
    parts = urlsplit(value)
    if (parts.scheme.lower() not in ('http', 'https') or not parts.hostname
            or parts.username or parts.password or parts.fragment):
        raise ValueError('invalid embedding request endpoint')
    params = parse_qsl(parts.query, keep_blank_values=True)
    if any(re.sub(r'[-_]', '', key.lower()) in SECRET_QUERY_KEYS for key, _ in params):
        raise ValueError('invalid embedding request endpoint')
    scheme, host, port = parts.scheme.lower(), parts.hostname.lower(), parts.port
    authority = '[' + host + ']' if ':' in host else host
    if port is not None and (scheme, port) not in (('http', 80), ('https', 443)):
        authority += ':' + str(port)
    return urlunsplit((scheme, authority, parts.path or '/', urlencode(sorted(params)), ''))


def embedding_space_info(adapter, info):
    """Read the same pure URL method used by the actual embedding request."""
    enriched = deepcopy(info or {})
    if adapter is None:
        return enriched
    kind = enriched.get('kind')
    if kind in EMBEDDING_KINDS and kind != 'fake':
        request_url = getattr(adapter, '_url', None)
        if not callable(request_url):
            raise ValueError('embedding adapter has no actual request endpoint')
        if kind == 'google_vertex':
            project = ((getattr(adapter, 'options', None) or {}).get('project_id')
                       or (adapter.project_hint() if callable(getattr(adapter, 'project_hint', None)) else None)
                       or 'project')
            raw_url = request_url(project=project)
        else:
            raw_url = request_url()
        enriched['endpoint'] = _canonical_endpoint(raw_url)
    else:
        enriched['endpoint'] = None
    embedding_space(enriched)
    return enriched


def embedding_space(info):
    """Mathematical identity, separate from credential/configuration identity."""
    source, kind = info.get('source'), info.get('kind')
    if info.get('reason') or not isinstance(source, str) or not source or kind not in EMBEDDING_KINDS:
        raise ValueError('embedding space is not configured')
    dims = info.get('dimensions')
    if dims is not None and (type(dims) is not int or dims <= 0):
        raise ValueError('invalid embedding space dimensions')
    return {'schema': 'memory-embedding-space/2', 'provider_id': source, 'kind': kind,
            'endpoint': _canonical_endpoint(info.get('endpoint')) if kind != 'fake' else None,
            'model': info.get('model'), 'dimensions': dims, 'text_template': config.MEMORY_INDEX_TEXT_TEMPLATE}


def index_version_for(info):
    if not info or info.get('reason') or info.get('kind') not in EMBEDDING_KINDS:
        return None
    return memory_calls.digest(embedding_space(info))[:16]


def index_path(gdir, version):
    return os.path.join(gdir.derived_dir, INDEX_DIRNAME, f"{version}.jsonl")


def normalize(v):
    n = math.sqrt(sum(x * x for x in v))
    return [x / n for x in v] if n else [float(x) for x in v]


def dot(a, b):
    return sum(map(operator.mul, a, b))


# ══ 条目：页 / 过期约束 → 要进索引的文本（模板 mi-text/1）══
def fact_text(f):
    """一条 fact 进 embedding 的文本：`<类别>：<原文>[；条件：<条件>]`。"""
    label = KIND_LABELS.get(f.get("kind"), f.get("kind") or "")
    text = f"{label}：{str(f.get('text') or '').strip()}"
    cond = str(f.get("conditions") or "").strip()
    return text + (f"；条件：{cond}" if cond else "")


def page_entries(page):
    """一页（memory.pages() 的一项）→ 每条 fact 一个条目 + 摘要一个条目。"""
    base = {"page_id": page.get("page_id"), "event_id": page.get("event_id"), "seq": int(page.get("seq") or 0),
            "branch_id": page.get("branch_id"), "source_event_ids": list(page.get("source_event_ids") or [])}
    out = []
    for n, f in enumerate(page.get("facts") or [], 1):
        text = str(f.get("text") or "").strip()
        if not text:
            continue
        et = fact_text(f)
        revision = f"@{f['_revision_event_id']}" if f.get('_revision_event_id') else ""
        out.append({**base, "id": f"{page.get('page_id')}#{n}{revision}", "kind": "fact", "fact_n": n, "text": text,
                    "embed_text": et, "text_sha256": text_sha256(et)})
    summary = str(page.get("summary") or "").strip()
    if summary:
        out.append({**base, "id": f"{page.get('page_id')}#summary", "kind": "summary", "fact_n": None, "text": summary,
                    "embed_text": summary, "text_sha256": text_sha256(summary)})
    return out


def constraint_entries(expired, by_id):
    """`view_constraints(include="expired")["expired"]` → 每条过期约束一个条目（文本 = record.text）；`by_id` 是 event_id → 事件（取 seq / 分支）。"""
    out = []
    for x in expired or []:
        rec = x.get("record") or {}
        text = str(rec.get("text") or "").strip()
        eid = x.get("expired_event_id")
        if not text or not eid:
            continue
        xe = by_id.get(eid) or {}
        out.append({"id": f"pc:{eid}", "kind": "past_constraint", "page_id": None, "fact_n": None, "event_id": eid,
                    "seq": int(xe.get("seq") or 0), "branch_id": xe.get("branch_id"),
                    "source_event_ids": [i for i in (x.get("activated_event_id"), eid) if i],
                    "text": text, "embed_text": text, "text_sha256": text_sha256(text), "past": x})
    return out


def expected_entries(host, s):
    """当前分支谱系里应在索引里的全部条目：每一页（含已停用的——作废不删条目）的 facts 与摘要 + 每条过期约束。调用方持宿主锁。"""
    from . import memory as mem                       # 函数内引入：memory 在模块级引用本模块
    out = []
    for p in mem.pages(s):
        out += page_entries(p)
    by_id = {e.get("event_id"): e for e in s.view()}
    out += constraint_entries(host.view_constraints(include="expired").get("expired") or [], by_id)
    return out


# ══ 索引文件 ══
def _line(obj):
    return (json.dumps(obj, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")


def _decode_rows(data):
    rows, bad = {}, 0
    for raw in data.split(b"\n"):
        if not raw.strip():
            continue
        try:
            row = json.loads(raw.decode("utf-8"))
        except Exception:
            bad += 1
            continue
        if not isinstance(row, dict) or row.get("kind") == "header":
            continue
        if not row.get("id") or not isinstance(row.get("vec"), list):
            bad += 1
            continue
        rows[row["id"]] = row
    return rows, bad


class MemoryIndex:
    """一个版本的索引文件 + 内存里的条目表（id → 行，含归一化向量）。追加与整份替换都在自己的锁里；坏行跳过并记日志。"""

    def __init__(self, path, version, model, dimensions, log=None, *, space=None):
        self.path = path
        self.version = version
        self.model = model
        self.dimensions = dimensions
        self.log = log
        self._lock = threading.Lock()
        self.rows = {}
        self.loaded = False
        self.bad_lines = 0
        self.storage = IndexSave(path, version)
        self.space, self.header, self.identity_valid = deepcopy(space), None, space is None

    def _loaded_bytes(self, data):
        try:
            header = json.loads(data.split(b'\n', 1)[0])
        except (ValueError, UnicodeError):
            header = None
        self.header = header if isinstance(header, dict) and header.get('kind') == 'header' else None
        self.identity_valid = self.space is None or (self.header is not None
            and self.header.get('index_version') == self.version and self.header.get('embedding_space') == self.space)
        rows, bad = _decode_rows(data)
        return (rows, bad) if self.identity_valid else ({}, bad + 1)

    def load(self):
        rows, bad = {}, 0
        with self._lock:
            if os.path.isfile(self.path):
                rows, bad = self._loaded_bytes(read_bytes(self.path))
            self.rows, self.bad_lines, self.loaded = rows, bad, True
        if bad and self.log is not None:
            self.log.warning("记忆索引 %s 有 %d 行读不出，已跳过（POST /memory/reindex 可整份重建）", os.path.basename(self.path), bad)
        return self

    def _header(self):
        out = {"kind": "header", "index_version": self.version, "model": self.model, "dimensions": self.dimensions,
               "text_template": config.MEMORY_INDEX_TEXT_TEMPLATE, "created_at": ev.now_iso()}
        if self.space is not None:
            out['embedding_space'] = deepcopy(self.space)
        return out

    @staticmethod
    def row(entry, vec):
        v = normalize(vec)
        return {"id": entry["id"], "kind": entry["kind"], "page_id": entry.get("page_id"), "fact_n": entry.get("fact_n"),
                "event_id": entry.get("event_id"), "seq": entry.get("seq"), "branch_id": entry.get("branch_id"),
                "source_event_ids": list(entry.get("source_event_ids") or []), "text_sha256": entry["text_sha256"],
                "dims": len(v), "vec": [round(x, 6) for x in v]}

    def add(self, entries, vectors, *, save_scope=None, save_attempt=None):
        """追加条目；已存在的 id 跳过（replace_all 之后旧任务补重复、同一段被跑两次都不会产生重复行）。"""
        rows = [self.row(e, v) for e, v in zip(entries, vectors)]
        with self._lock:
            fresh = [r for r in rows if r["id"] not in self.rows]
            if not fresh:
                return 0
            all_rows = list(self.rows.values()) + fresh
            header = self._header()
            self.storage.save(_line(header) + b"".join(_line(r) for r in all_rows), save_scope, save_attempt)
            self.header, self.identity_valid = header, True
            for r in fresh:
                self.rows[r["id"]] = r
        return len(fresh)

    def replace_all(self, entries, vectors, *, save_scope=None, save_attempt=None):
        rows = [self.row(e, v) for e, v in zip(entries, vectors)]
        with self._lock:
            header = self._header()
            self.storage.save(_line(header) + b"".join(_line(r) for r in rows), save_scope, save_attempt)
            self.header, self.identity_valid = header, True
            self.rows = {r["id"]: r for r in rows}
        return len(rows)

    def merge(self, entries, vectors, *, save_scope=None, save_attempt=None):
        """按 id 原子合并：本次生成的条目覆盖同 id 旧行（完整字段 / 向量），其他 id 的行逐值保留。
        在 _lock 下读取最新 self.rows，避免用模型调用前的旧快照覆盖期间新增条目；先写临时文件，
        os.replace 成功后才更新内存 rows。写失败时旧文件字节与旧内存行都保持。返回本次重算的唯一 id 数。"""
        fresh = {}
        for e, v in zip(entries, vectors):
            r = self.row(e, v)
            fresh[r["id"]] = r
        if not fresh:
            return 0
        with self._lock:
            merged = dict(self.rows)
            merged.update(fresh)
            header = self._header()
            self.storage.save(_line(header) + b"".join(_line(r) for r in merged.values()), save_scope, save_attempt)
            self.header, self.identity_valid = header, True
            self.rows = merged
        return len(fresh)

    def prepare_result(self, entries, vectors, *, mode, scope, attempt, producer_binding):
        """The live producer normalizes once and freezes the whole final file."""
        if mode not in ('add', 'merge') or len(entries) != len(vectors):
            raise ValueError('incomplete embedding result for fixed index material')
        generated = [self.row(entry, vector) for entry, vector in zip(entries, vectors)]
        with self._lock:
            rows = dict(self.rows)
            if mode == 'add':
                fresh = [row for row in generated if row['id'] not in rows]
                for row in fresh:
                    rows[row['id']] = row
                embedded = len(fresh)
            else:
                fresh = {row['id']: row for row in generated}
                rows.update(fresh)
                embedded = len(fresh)
            payload = _line(self._header()) + b''.join(_line(row) for row in rows.values())
            return self.storage.prepare(payload, scope, attempt,
                {**producer_binding, 'mode': mode, 'embedded': embedded})

    def publish_result(self, material, scope):
        """Publish only prepared bytes; recovery never rebuilds rows or header."""
        self.recover_save(material['operation_id'], scope, producer_material=material)
        return material['embedded']

    def recover_save(self, operation_id, scope, *, producer_material=None):
        with self._lock, path_lock(self.path):
            pending, _ = self.storage._pending()
            attempt = self.storage._attempt()
            receipt = self.storage._receipt()
            record = pending if pending and pending.get("operation_id") == operation_id else receipt
            expected = record.get("new_sha256") if record and record.get("operation_id") == operation_id else None
            def verified_bytes():
                state = self.storage.status()
                try:
                    data = read_bytes(self.path)
                except FileNotFoundError as exc:
                    raise IndexSaveError({**state, "status": "conflict", "reason": "INDEX_SAVE_BASE_CHANGED"}) from exc
                except OSError as exc:
                    raise IndexSaveError({**state, "status": "unknown", "reason": "INDEX_SAVE_STATE_UNREADABLE"}) from exc
                if expected is None or hashlib.sha256(data).hexdigest() != expected:
                    raise IndexSaveError({**state, "status": "conflict", "reason": "INDEX_SAVE_BASE_CHANGED"})
                return data
            state = self.storage.status()
            owns = state.get("operation_id") == operation_id and state.get("scope") == scope
            if state["status"] == "committed" and owns:
                verified_bytes()  # reject a lost/changed target before clearing its evidence
            if (state["status"] == "not_committed" and owns and attempt is not None
                    and attempt.get("base_sha256") is not None and not os.path.isfile(self.path)):
                raise IndexSaveError({**state, "status": "conflict", "reason": "INDEX_SAVE_BASE_CHANGED"})
            result = self.storage.recover(operation_id, scope, producer_material=producer_material)
            if result["status"] == "not_committed":
                try:
                    data = read_bytes(self.path)
                except FileNotFoundError:
                    if self.rows:
                        raise IndexSaveError({**state, "status": "conflict", "reason": "INDEX_SAVE_BASE_CHANGED"}) from None
                    data = b""
            else:
                data = verified_bytes()
            self.rows, self.bad_lines = self._loaded_bytes(data)
            self.loaded = True
            return result

    def get(self, entry_id, text_sha=None):
        with self._lock:
            r = self.rows.get(entry_id)
        if r is None or (text_sha is not None and r.get("text_sha256") != text_sha):
            return None
        return r

    def count(self):
        with self._lock:
            return len(self.rows)


# ══ embedding 一侧（挂在 MemoryService 上：service.embeddings）══
class Embeddings:
    """选适配器（`roles.embedding`，或构造时显式给）、失败冷却、查询向量缓存、录制、补索引 / 重建任务、视图。
    锁的次序：宿主锁 → 本对象的锁（本对象的锁里不调宿主、不发请求）。"""

    def __init__(self, service, adapter=None):
        self.svc = service
        self.host = service.host
        self.log = service.log
        self.explicit = adapter
        self._lock = threading.Lock()
        self._write_lock = threading.Lock()    # 补索引的 add 与 reindex 的 replace_all 不交叉写
        self._cfg_sig = None
        self._cfg_adapter = None
        self._cfg_info = None
        self.cooldown_until = 0.0
        self.last_error = None                 # {"kind", "detail", "at", "where"}（detail 已抹密钥）
        self.observed_dimensions = None        # 最近一次成功调用返回的维度
        self._indexes = OrderedDict()          # 文件路径 → MemoryIndex
        self._cache = OrderedDict()            # (index_version, 文本 sha256) → 归一化查询向量
        self._noted = None                     # 上一次写进日志的检索状态（变了才再写）
        self.last_task = None
        self.last_retrieval = None

    # ── 适配器与可用性 ──
    def adapter(self):
        """→ (适配器 | None, 说明 {source, kind, model, dimensions, reason})；配置没变就复用同一个实例。"""
        if self.explicit is not None:
            ad = self.explicit
            info = {"source": "explicit", "kind": getattr(ad, "kind", None),
                    "model": getattr(ad, "model", None), "dimensions": getattr(ad, "dimensions", None), "reason": None}
            try:
                return ad, embedding_space_info(ad, info)
            except (ValueError, TypeError):
                return None, {**info, 'reason': 'embedding_space_invalid'}
        cfg = self.host.host_config or {}
        roles = cfg.get("roles") if isinstance(cfg.get("roles"), dict) else {}
        sig = json.dumps({"providers": cfg.get("providers"), "embedding": roles.get("embedding")}, sort_keys=True, ensure_ascii=False, default=str)
        with self._lock:
            if sig != self._cfg_sig:
                lookup = getattr(self.host, "secret_lookup", None)
                self._cfg_adapter, self._cfg_info = embedding_adapter_from_config(cfg, log=self.log, secrets_lookup=lookup if callable(lookup) else None)
                self._cfg_sig = sig
                self.observed_dimensions = None
            try:
                return self._cfg_adapter, embedding_space_info(self._cfg_adapter, self._cfg_info or {})
            except (ValueError, TypeError):
                return None, {**(self._cfg_info or {}), 'reason': 'embedding_space_invalid'}

    def config_reason(self, ad, info, *, ignore_cooldown=False):
        """配置层面能不能调：None = 能；否则 not_configured / provider_unknown:<id> / unsupported_kind:<kind> / key_ref_missing:<name> / cooldown:<kind>。"""
        if ad is None:
            return (info or {}).get("reason") or "not_configured"
        ks = ad.key_status() if callable(getattr(ad, "key_status", None)) else None
        if ks:
            return ks
        if not ignore_cooldown and time.time() < self.cooldown_until:
            return f"cooldown:{(self.last_error or {}).get('kind') or 'failed'}"
        return None

    def available(self):
        ad, info = self.adapter()
        return self.config_reason(ad, info) is None

    def label(self, s=None):
        """`/health.embedding` 与 `describe()["embedding"]`：`<模型> · <维度>` 或 `unavailable(<原因>)`。
        给了 s（当前局）且索引一条也没有、局里却已有页或过期约束 → `unavailable(index_missing)`（POST /memory/reindex 补）。"""
        ad, info = self.adapter()
        reason = self.config_reason(ad, info)
        if reason:
            return f"unavailable({reason})"
        if s is not None:
            host = self.host
            with host.lock:
                if host.session is s and self.index_for(s, info).count() == 0 and self._has_material(s):
                    return "unavailable(index_missing)"
        dims = self.observed_dimensions or info.get("dimensions") or "native"
        return f"{info.get('model') or getattr(ad, 'model', None)} · {dims}"

    def _has_material(self, s):
        from . import memory as mem
        if mem.pages(s):
            return True
        return bool(self.host.view_constraints(include="expired").get("expired"))

    def index_for(self, s, info):
        version = index_version_for(info)
        path = index_path(s.gdir, version)
        with self._lock:
            idx = self._indexes.get(path)
            if idx is None:
                idx = MemoryIndex(path, version, info.get("model"), info.get("dimensions"), log=self.log, space=embedding_space(info))
                self._indexes[path] = idx
                while len(self._indexes) > 4:
                    self._indexes.popitem(last=False)
        if not idx.loaded or getattr(idx, "session_id", None) != getattr(s, "session_id", None):
            idx.load()
            idx.session_id = getattr(s, "session_id", None)
        return idx

    @staticmethod
    def _save_failure(idx):
        return {"error": {"kind": "local_save", "detail": "原索引调用或本地保存状态待查；请查询原操作，不重复调用模型。"},
                "save": idx.storage.status(), "embedded": 0, "index_version": idx.version}

    @staticmethod
    def _reserve_index_save(s, idx, entries, *, branch_id, request_id=None, causation_id=None, operation_key=None):
        identity = {"request_id": request_id, "causation_id": causation_id,
                    "entries": [{"id": row["id"], "text_sha256": row["text_sha256"],
                                 "source_event_ids": list(row.get("source_event_ids") or [])} for row in entries],
                    "input_sha256": [text_sha256(row["embed_text"]) for row in entries],
                    'model_owner': memory_calls.INDEX, 'model_operation_key': operation_key}
        return idx.storage.reserve({"game_id": s.game_id, "branch_id": branch_id}, identity)

    @staticmethod
    def _entry_refs(entries):
        keys = ('id', 'kind', 'page_id', 'fact_n', 'event_id', 'seq', 'branch_id', 'text_sha256', 'source_event_ids')
        return [{key: deepcopy(entry.get(key)) for key in keys} for entry in entries]

    @staticmethod
    def _source_refs(s, entries):
        by_id = {event['event_id']: event for event in s.effective_view()}
        wanted = sorted({eid for entry in entries for eid in
                         [entry.get('event_id'), *(entry.get('source_event_ids') or [])] if eid})
        return [{'event_id': eid, 'sha256': memory_calls.digest(by_id[eid]) if eid in by_id else None}
                for eid in wanted]

    def _current_material_sources(self, s, entries):
        current = {entry['id']: entry for entry in expected_entries(self.host, s)}
        ordered = []
        for reference in entries:
            entry = current.get(reference['id'])
            if entry is None or self._entry_refs([entry])[0] != reference:
                raise ValueError('index entry source changed')
            ordered.append(entry)
        return self._source_refs(s, ordered)

    def _checked_material(self, s, storage, operation_id):
        """Verify local bytes against the real completed shared result and sources."""
        from .model_attempts import ModelAttempts
        scope = {'game_id': s.game_id, 'branch_id': s.branch_id}
        state = storage.status()
        if state.get('operation_id') == operation_id and state.get('scope') != scope:
            raise IndexSaveError({**state, 'reason': 'INDEX_SAVE_SCOPE_CHANGED'})
        rows = self.host.model_attempt_entries(s, owner=memory_calls.INDEX)
        match = [(row, item) for row in rows for item in row['attempts']
                 if item['input_identity'].get('index_operation_id') == operation_id
                 and item['input_identity'].get('index_version') == storage.version]
        pending, _ = storage._pending()
        local = storage.material_reference(operation_id, scope)
        if not match and local is None:
            return None  # Original W1 local-only fixed-file recovery remains valid.
        if len(match) != 1:
            raise IndexSaveError({**storage.status(), 'reason': 'INDEX_PRODUCER_RESULT_MISSING'})
        row, item = match[0]
        result = item.get('result') or {}
        if item['phase'] == 'claimed' or result.get('status') != 'ok' or delivery_of(result)['state'] != 'completed':
            raise IndexSaveError({**storage.status(), 'reason': 'INDEX_PRODUCER_COMPLETION_UNCONFIRMED'})
        material = result.get('producer_material')
        if (material is None or material != local or material.get('claim') != ModelAttempts._claim(row['binding'], item)
                or material.get('scope') != scope or material.get('operation_id') != operation_id
                or material.get('entries') != item['input_identity'].get('producer_entries')
                or material.get('sources') != item['input_identity'].get('producer_sources')
                or material.get('embedding_space') != item['input_identity'].get('embedding_space')):
            raise IndexSaveError({**storage.status(), 'reason': 'INDEX_PRODUCER_REFERENCE_INVALID'})
        storage._check_material(material, pending if pending and pending['operation_id'] == operation_id else None)
        try:
            if self._current_material_sources(s, material['entries']) != material['sources']:
                raise ValueError('index source events changed')
        except (ValueError, TypeError, KeyError) as exc:
            raise IndexSaveError({**storage.status(), 'reason': 'INDEX_PRODUCER_SOURCE_CHANGED'}) from exc
        return material

    def local_save_status(self, s, version=None, operation_id=None):
        directory = os.path.join(s.gdir.derived_dir, INDEX_DIRNAME)
        if version is not None and not re.fullmatch(r"[a-f0-9]{16}", version):
            raise ValueError("invalid index version")
        versions = {version} if version else set()
        if version is None:
            if os.path.isdir(directory):
                for name in os.listdir(directory):
                    prefix = name.split(".jsonl", 1)[0]
                    if re.fullmatch(r"[a-f0-9]{16}", prefix) and name.startswith(prefix + ".jsonl.save-"):
                        versions.add(prefix)
            with self._lock:
                versions.update(idx.version for path, idx in self._indexes.items()
                                if os.path.dirname(path) == directory)
        result = []
        for item in sorted(versions):
            path = index_path(s.gdir, item)
            with self._lock:
                idx = self._indexes.get(path)
            storage = idx.storage if idx else IndexSave(path, item)
            state = storage.status()
            handoffs = storage.handoff_status({'game_id': s.game_id, 'branch_id': s.branch_id}, operation_id)
            if operation_id and state.get("operation_id") != operation_id:
                if handoffs:
                    result.extend(handoffs)
                    continue
                state = {"status": "unknown", "operation_id": operation_id, "index_version": item,
                         "reason": "operation_not_recorded", "cleanup_pending": False}
            if version or state["status"] not in ("idle", "committed", "not_committed") or state.get("cleanup_pending"):
                result.append(state)
            result.extend(handoffs)
        return self._decorate_save_status(s, result)

    def _decorate_save_status(self, s, saves):
        """Safe UI actions derived from real local and shared records; pure read."""
        states = self.host.model_attempt_status(s, owner=memory_calls.INDEX)
        entries = self.host.model_attempt_entries(s, owner=memory_calls.INDEX)
        by_model = {state['operation_id']: state for state in states}
        by_request = {row['binding']['operation_key']: row for row in entries}
        history_models = {row['model_operation_id'] for row in saves if row.get('status') == 'remote_unknown_handed_off'}
        unhanded = [state for state in states if state['model_outcome'] == 'outcome_unknown' and state['operation_id'] not in history_models]
        busy = self.svc.busy()
        local_pending = any(row.get('status') in ('pending', 'conflict', 'unknown') or row.get('cleanup_pending') for row in saves)
        for save in saves:
            save['can_start_new'] = False
            save['local_recovery'] = None
            model = next((state for state in states if state.get('correlation', {}).get('index_operation_id') == save.get('operation_id')
                          and state.get('correlation', {}).get('index_version') == save.get('index_version')), None)
            if model:
                save['model_operation_id'] = model['operation_id']
                save['model_outcome'] = model['model_outcome']
                target = self._storage_for_version(s, save['index_version'])
                if save.get('status') == 'unknown' and model['model_outcome'] == 'outcome_unknown':
                    try:
                        pending, _ = target._pending()
                        save['can_start_new'] = (pending is None and not busy and save.get('scope') ==
                                                {'game_id': s.game_id, 'branch_id': s.branch_id})
                    except (OSError, ValueError, TypeError, KeyError):
                        pass
                if model['model_outcome'] == 'completed' and model['model_status'] == 'ok':
                    try:
                        material = self._checked_material(s, target, save['operation_id'])
                        if material is not None and save['status'] in ('pending', 'committed'):
                            save['local_recovery'] = {'index_version': save['index_version'], 'operation_id': save['operation_id']}
                    except IndexSaveError as exc:
                        save['reason'] = exc.save_state['reason']
                    except (OSError, ValueError, TypeError, KeyError):
                        save['reason'] = 'INDEX_PRODUCER_REFERENCE_INVALID'
                elif save.get('persistence') and model['model_outcome'] == 'outcome_unknown':
                    save['reason'] = 'INDEX_PRODUCER_COMPLETION_UNCONFIRMED'
            if save.get('status') != 'remote_unknown_handed_off':
                continue
            for candidate in states:
                row = by_request.get(candidate['operation_key'])
                if row is None or candidate['model_outcome'] != 'completed' or candidate['model_status'] != 'ok':
                    continue
                identity = row['attempts'][-1]['input_identity']
                if not any(ref.get('operation_id') == save['operation_id'] and ref.get('index_version') == save['index_version']
                           and ref.get('model_operation_id') == save['model_operation_id'] for ref in identity.get('handoff_refs') or []):
                    continue
                target = self._storage_for_version(s, identity['index_version'])
                state = target.status()
                if not save.get('completion') and state.get('operation_id') == identity.get('index_operation_id'):
                    try:
                        material = self._checked_material(s, target, identity['index_operation_id'])
                        if material is not None and state['status'] in ('pending', 'committed'):
                            save['local_recovery'] = {'index_version': identity['index_version'], 'operation_id': identity['index_operation_id']}
                    except (IndexSaveError, OSError, ValueError, TypeError, KeyError):
                        pass
            save['can_start_new'] = not busy and not local_pending and not unhanded and not save['local_recovery']
        return saves

    def confirm_new_index(self, s, body):
        """Explicit POST-only handoff, using actual shared-journal evidence."""
        from .host import HostError
        from .memory_ui import validate_scope, require_writable
        confirm = body.get('confirm_unknown')
        if (not isinstance(confirm, dict) or set(confirm) != {'index_version', 'operation_id', 'model_operation_id'}
                or not re.fullmatch(r'[a-f0-9]{16}', str(confirm.get('index_version') or ''))
                or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,159}', str(confirm.get('operation_id') or ''))
                or not re.fullmatch(r'[a-f0-9]{64}', str(confirm.get('model_operation_id') or ''))):
            raise HostError('VALIDATION', 422, '明确重新索引需要原未知操作、模型记录与索引版本。')
        validate_scope(s, body.get('scope'), body.get('request_id'))
        require_writable(s)
        if self.svc.busy():
            raise HostError('MEMORY_IN_PROGRESS', 409, '原记忆任务仍在工作，暂不交接。')
        self.require_index_handoff(s, except_model=confirm['model_operation_id'])
        remote = next((row for row in self.host.model_attempt_status(s, owner=memory_calls.INDEX)
                       if row['operation_id'] == confirm['model_operation_id']), None)
        if remote is None:
            raise HostError('INDEX_REMOTE_UNKNOWN_UNPROVEN', 409, '请先查回原分支的未知模型操作。')
        entries = self.host.model_attempt_entries(s, owner=memory_calls.INDEX, operation_key=remote['operation_key'])
        if len(entries) != 1:
            raise HostError('INDEX_REMOTE_UNKNOWN_UNPROVEN', 409, '原未知来源无法核对，当前未改动。')
        path = index_path(s.gdir, confirm['index_version'])
        with self._lock:
            idx = self._indexes.get(path)
        storage = idx.storage if idx else IndexSave(path, confirm['index_version'])
        with self._write_lock:
            try:
                return storage.handoff_remote_unknown(confirm['operation_id'],
                    {'game_id': s.game_id, 'branch_id': s.branch_id}, request_id=body['request_id'],
                    remote_status=remote, remote_entry=entries[0])
            except IndexSaveError as exc:
                raise HostError(exc.save_state.get('reason') or 'INDEX_SAVE_PENDING', 409,
                    '原索引操作尚未完成交接；请查询原记录，本次没有调用模型。', save=exc.save_state) from None
            except OSError:
                raise HostError('INDEX_HANDOFF_SAVE_PENDING', 503,
                    '原未知操作原件仍待本地保存；请用同一次确认查回，不会自动重发。') from None
            except (ValueError, TypeError, KeyError):
                raise HostError('INDEX_HANDOFF_UNREADABLE', 409,
                    '原未知操作交接记录需要核对；本次没有调用模型。') from None

    def _storage_for_version(self, s, version):
        path = index_path(s.gdir, version)
        with self._lock:
            idx = self._indexes.get(path)
        return idx.storage if idx else IndexSave(path, version)

    def handoff_refs(self, s):
        return [{key: row[key] for key in ('operation_id', 'index_version', 'model_operation_id',
                    'original_attempt_sha256', 'scope')}
                for row in self.local_save_status(s) if row.get('status') == 'remote_unknown_handed_off']

    def acknowledged_index_models(self, s):
        states = self.host.model_attempt_status(s, owner=memory_calls.INDEX)
        result = set()
        for row in self.local_save_status(s):
            proof = row.get('completion') or {}
            if proof and any(state['operation_id'] == proof.get('new_model_operation_id')
                    and state['attempt_id'] == proof.get('new_model_attempt_id')
                    and state['model_outcome'] == 'completed' and state['model_status'] == 'ok'
                    and state.get('correlation', {}).get('index_operation_id') == proof.get('new_index_operation_id')
                    for state in states):
                result.add(row['model_operation_id'])
        return result

    def require_index_handoff(self, s, *, except_model=None):
        """An old remote outcome is never cleared by a read or a new version."""
        from .host import HostError
        _, current_info = self.adapter()
        self._require_index_results_settled(s, blocked_version=index_version_for(current_info))
        proofs = {row['model_operation_id']: row for row in self.local_save_status(s)
                  if row.get('status') == 'remote_unknown_handed_off'}
        acknowledged = self.acknowledged_index_models(s)
        states = self.host.model_attempt_status(s, owner=memory_calls.INDEX)
        for state in states:
            if state['model_outcome'] != 'outcome_unknown' or state['operation_id'] in acknowledged or state['operation_id'] == except_model:
                continue
            proof = proofs.get(state['operation_id'])
            if proof is not None:
                storage = self._storage_for_version(s, proof['index_version'])
                local = storage.status()
                if local.get('operation_id') != proof['operation_id'] or local['status'] not in ('unknown', 'pending', 'conflict'):
                    continue  # Explicit new work can follow a cleared, immutable handoff.
            raise HostError('MODEL_OUTCOME_UNKNOWN', 409,
                '原索引调用仍需明确交接，请查询当前未交接操作后再选择。',
                query_original=True, model_attempts=[state], retry_automatically=False)

    def _require_index_results_settled(self, s, *, blocked_version=None):
        """A completed producer needing local I/O cannot become permission to pay again."""
        from .host import HostError
        for row in self.host.model_attempt_entries(s, owner=memory_calls.INDEX):
            item = row['attempts'][-1]
            result, identity = item.get('result') or {}, item['input_identity']
            if result.get('status') != 'ok' or delivery_of(result)['state'] != 'completed':
                continue
            version, operation_id = identity.get('index_version'), identity.get('index_operation_id')
            if not version or not operation_id:
                continue
            target = self._storage_for_version(s, version)
            try:
                published = target._material_receipt(operation_id)
                material = result.get('producer_material')
                if published is not None and material == published['producer_material']:
                    continue
                if result.get('index_local_status') in ('dropped', 'cancelled') and material is None:
                    continue
                state, receipt = target.status(), target._receipt()
                if version == blocked_version and target.blocked():
                    continue  # The existing task returns its local-save failure without entering an adapter.
                if (material is None and 'vector_storage' not in result and
                        (state.get('operation_id') != operation_id or state['status'] == 'not_committed'
                         or receipt is not None and receipt.get('operation_id') == operation_id and state['status'] == 'committed')):
                    continue  # Existing settled records are projected without rewriting old bytes.
            except (OSError, ValueError, TypeError, KeyError):
                pass
            raise HostError('MODEL_RESULT_PENDING', 409,
                '原索引调用已返回，本地固定材料仍待核对；请恢复原文件，本次没有重新调用模型。',
                retry_automatically=False, query_original=True)

    def complete_handoffs(self, s, trig, idx):
        refs = trig.get('handoff_refs') or []
        if not refs:
            return {'status': 'not_needed', 'receipts': []}
        scope = {'game_id': s.game_id, 'branch_id': s.branch_id}
        state = idx.storage.status()
        receipt = idx.storage._receipt()
        if (state['status'] != 'committed' or state.get('cleanup_pending') or receipt is None
                or receipt.get('scope') != scope):
            return {'status': 'pending', 'reason': 'index_save_pending', 'receipts': []}
        states = self.host.model_attempt_status(s, owner=memory_calls.INDEX, request_id=trig.get('request_id'))
        model = next((row for row in states if row.get('correlation', {}).get('index_operation_id') == receipt['operation_id']
                      and row['model_outcome'] == 'completed' and row['model_status'] == 'ok'), None)
        if model is None:
            return {'status': 'pending', 'reason': 'replacement_not_completed', 'receipts': []}
        entries = self.host.model_attempt_entries(s, owner=memory_calls.INDEX, operation_key=model['operation_key'])
        output_sha = hashlib.sha256(read_bytes(idx.path)).hexdigest()
        if output_sha != receipt.get('new_sha256'):
            return {'status': 'pending', 'reason': 'replacement_hash_changed', 'receipts': []}
        result = []
        try:
            for ref in refs:
                if ref.get('scope') != scope:
                    raise ValueError('handoff scope changed')
                storage = self._storage_for_version(s, ref['index_version'])
                result.append(storage.complete_handoff(ref['operation_id'], scope, model_status=model,
                    model_entry=entries[0], receipt=receipt, output_sha256=output_sha))
        except (OSError, ValueError, TypeError, KeyError):
            return {'status': 'pending', 'reason': 'completion_receipt_pending', 'receipts': result}
        return {'status': 'completed', 'receipts': result}

    def recover_local_save(self, s, version, operation_id):
        if not re.fullmatch(r"[a-f0-9]{16}", version or ""):
            raise ValueError("invalid index version")
        path = index_path(s.gdir, version)
        with self._lock:
            idx = self._indexes.get(path)
        idx = idx or MemoryIndex(path, version, None, None, self.log)
        with self._write_lock:
            material = self._checked_material(s, idx.storage, operation_id)
            result = idx.recover_save(operation_id, {"game_id": s.game_id, "branch_id": s.branch_id},
                                      producer_material=material)
            model = next((row for row in self.host.model_attempt_entries(s, owner=memory_calls.INDEX)
                          if row['attempts'][-1]['input_identity'].get('index_operation_id') == operation_id), None)
            if model:
                identity = model['attempts'][-1]['input_identity']
                result['handoff_completion'] = self.complete_handoffs(s,
                    {'request_id': identity.get('request_id'), 'handoff_refs': identity.get('handoff_refs')}, idx)
            return result

    # ── 失败、维度、检索状态：各写一行日志 ──
    def _failed(self, error, where):
        err = dict(error or {"kind": "internal", "detail": "未知失败"})
        err.update(at=ev.now_iso(), where=where)
        self.last_error = err
        if err.get("kind") == "cancelled":
            return
        self.cooldown_until = time.time() + config.EMBED_COOLDOWN_S
        self.log.warning("embedding 调用失败（%s · %s）：%s；%d 秒内检索只走精确匹配、补索引暂停", where, err.get("kind"),
                         str(err.get("detail") or "")[:200], config.EMBED_COOLDOWN_S)

    def _check_dims(self, res, info):
        d = getattr(res, "dimensions", None)
        if (getattr(res, "meta", None) or {}).get("dimensions_dropped"):
            self.log.warning("embedding 供应商不认 dimensions 参数：已去掉重发，之后的请求都不带")
        if d and d != self.observed_dimensions:
            self.observed_dimensions = d
            want = info.get("dimensions")
            if want and d != want:
                self.log.warning("embedding 服务返回 %d 维，配置是 %s 维（服务端没按 dimensions 返回）；按 %d 维记", d, want, d)

    def note_retrieval(self, mode, reason, at_seq):
        """组包检索走了哪条路：变了才写一行日志。调用失败与冷却已由 _failed 写过，这里不重复。"""
        self.last_retrieval = {"mode": mode, "reason": reason, "at_seq": at_seq, "at": ev.now_iso()}
        key = (mode, reason)
        if key == self._noted:
            return
        prev, self._noted = self._noted, key
        if reason and (reason.startswith("call_failed") or reason.startswith("cooldown") or reason == "cancelled"):
            return
        if mode == "exact" and reason:
            self.log.warning("记忆检索退回精确匹配：embedding unavailable(%s)", reason)
        elif mode == "hybrid" and prev is not None:
            self.log.info("记忆检索：精确匹配 + 语义（embedding 可用）")

    # ── 录制：每次 HTTP 请求一条 model.call_recorded(purpose="embedding")，不存文本、不存向量 ──
    def record(self, s, res, causation_id, binding=None, claim=None, local_status='received', journal_result=None):
        calls = list(getattr(res, "calls", None) or [])
        host = self.host
        drafts = []
        for c in calls:
            payload = {'purpose': 'embedding', 'input_count': int(c['input_count']), 'input_sha256': list(c['input_sha256']),
                       'usage': None if c.get('usage') is None else dict(c['usage']), 'latency_ms': int(c['latency_ms']),
                       'model': c['model'], 'status': c['status'], 'provider_status': c.get('provider_status', c['status']),
                       'delivery_status': local_status,
                       'error': c['error'], 'provider_request_id': c.get('provider_request_id'), 'delivery': delivery_of(c)}
            drafts.append(ev.draft('model.call_recorded', payload, source='narrator', call_id=s.next_id('ec'), causation_id=causation_id))
        if claim is not None:
            drafts = memory_calls.store(host, s, claim, res if journal_result is None else journal_result, drafts)
        with host.lock:
            if host.session is not s:
                self.log.warning("embedding 录制 %d 条没入账：局已关闭", len(calls))
                return []
            if binding is not None and (s.game_id != binding.get("game_id") or s.branch_id != binding.get("branch_id")):
                self.log.warning("embedding 录制 %d 条没入账：查询所属局/分支已变（%s/%s → %s/%s）",
                                 len(calls), binding.get("game_id"), binding.get("branch_id"), s.game_id, s.branch_id)
                return []
            envs = host._commit(s, drafts, request_id=f"embedding:{drafts[0]['call_id']}" if drafts else None,
                                state_changed=False, snapshot=False) if drafts else []
            if claim is not None:
                memory_calls.mark(host, s, [claim], envs)
            return envs

    def _call_embedding(self, s, ad, info, texts, token, *, owner, operation_key, source_ids=None,
                        causation=None, causation_id=None, binding=None, trig=None, idx=None, save_attempt=None,
                        index_entries=None, index_mode=None):
        trig = trig or {}
        identity = {'request_id': trig.get('request_id'), 'causation_id': causation_id, 'causation': causation,
            'source_event_ids': sorted(set(source_ids or [])), 'input_sha256': [text_sha256(text) for text in texts],
            'actual_input_sha': memory_calls.digest(texts), 'model': memory_calls.model_identity(ad, info),
            'index_operation_id': (save_attempt or {}).get('operation_id'), 'index_version': idx.version if idx else None,
            'texts': list(texts), 'entries': (save_attempt or {}).get('input_identity', {}).get('entries') or [],
            'handoff_refs': deepcopy(trig.get('handoff_refs') or []), 'embedding_space': embedding_space(info)}
        try:
            with self.host.lock:
                if (self.host.session is not s or binding is not None and s.branch_id != binding.get('branch_id')
                        or getattr(self.host, 'model_recovering', False)):
                    from .host import HostError
                    raise HostError('MODEL_CONTEXT_CHANGED', 409, '原索引调用上下文已变化，本次没有发送。')
                if trig.get('expected_index_version') is not None and index_version_for(self.adapter()[1]) != trig['expected_index_version']:
                    from .host import HostError
                    raise HostError('MEMORY_PLAN_CHANGED', 409, '检索空间已变化，本次没有发送原重建。')
                if (binding is not None and 'expected_index_version' in binding
                        and index_version_for(self.adapter()[1]) != binding['expected_index_version']):
                    from .host import HostError
                    raise HostError('MODEL_INDEX_SPACE_CHANGED', 409, '原检索计划的空间已变化，本次没有发送查询。')
                memory_calls.sync_counters(self.host, s)
                if owner == memory_calls.INDEX:
                    self._require_index_results_settled(s)
                    identity['producer_entries'] = self._entry_refs(index_entries or [])
                    identity['producer_sources'] = self._current_material_sources(s, identity['producer_entries'])
                claim = memory_calls.reserve(self.host, s, owner, operation_key, identity,
                    automatic=not memory_calls.explicit(trig), source_ids=source_ids, causation=causation,
                    entire_lane=owner == memory_calls.INDEX and not source_ids,
                    acknowledged=self.acknowledged_index_models(s) if owner == memory_calls.INDEX else (),
                    audit_base={'purpose': 'embedding'})
        except Exception:
            if idx is not None and save_attempt is not None:
                idx.storage.finish_attempt(save_attempt, 'not_started')
            raise
        if token is not None and token.cancelled:
            res = EmbeddingResult(status='cancelled', usage=None,
                delivery=delivery_info('not_sent', 'cancelled_before_adapter'),
                error={'kind': 'cancelled', 'detail': '调用前已取消'})
        else:
            res = ad.embed(texts, cancel_token=token, timeout_ms=config.EMBED_TIMEOUT_MS)
        with self.host.lock:
            dropped = self.host.session is not s or binding is not None and s.branch_id != binding.get('branch_id')
            local_status = 'dropped' if dropped else 'cancelled' if token is not None and token.cancelled else 'received'
            journal_result = None
            if owner == memory_calls.INDEX:
                material, prepare_error = None, None
                if res.status == 'ok' and delivery_of(res)['state'] == 'completed' and local_status == 'received':
                    try:
                        self._check_dims(res, info)
                        if self._current_material_sources(s, identity['producer_entries']) != identity['producer_sources']:
                            raise ValueError('index source events changed while embedding')
                        with self._write_lock:
                            material = idx.prepare_result(index_entries, res.vectors, mode=index_mode,
                                scope=claim['scope'], attempt=save_attempt, producer_binding={
                                    'claim': claim, 'entries': identity['producer_entries'], 'sources': identity['producer_sources'],
                                    'embedding_space': identity['embedding_space']})
                    except Exception as exc:
                        prepare_error = exc
                        try:
                            material = idx.storage.material_reference(save_attempt['operation_id'], claim['scope'])
                        except (OSError, ValueError, TypeError, KeyError):
                            material = None
                # Large index vectors live in the bounded fixed JSONL. This
                # summary preserves upstream delivery and calls, not raw precision.
                journal_result = {key: deepcopy(value) for key, value in vars(res).items() if key != 'vectors'}
                journal_result.update(vectors=[], vector_count=len(res.vectors),
                    vectors_sha256=memory_calls.digest(res.vectors),
                    vector_storage='derived-normalized-round6-jsonl' if material else 'not_frozen',
                    index_local_status=local_status, producer_material=material)
                res._index_material, res._index_prepare_error = material, prepare_error
            self.record(s, res, causation_id, binding=binding, claim=claim,
                        local_status=local_status, journal_result=journal_result)
        return res

    def _publish_index_result(self, s, idx, res, attempt):
        with self.host.lock, self._write_lock:
            material = getattr(res, '_index_material', None)
            if self.host.session is not s or material is not None and material['scope'] != {
                    'game_id': s.game_id, 'branch_id': s.branch_id}:
                raise IndexSaveError({**idx.storage.status(), 'reason': 'INDEX_SAVE_SCOPE_CHANGED'})
            if material is None or getattr(res, '_index_prepare_error', None) is not None:
                raise IndexSaveError({**idx.storage.status(), 'reason': 'INDEX_PRODUCER_PREPARE_PENDING'})
            checked = self._checked_material(s, idx.storage, attempt['operation_id'])
            if checked != material:
                raise IndexSaveError({**idx.storage.status(), 'reason': 'INDEX_PRODUCER_REFERENCE_INVALID'})
            return idx.publish_result(material, {'game_id': s.game_id, 'branch_id': s.branch_id})

    @staticmethod
    def _discard_completed(idx, attempt, res, outcome):
        # A result already frozen for local publication remains recoverable;
        # a later cancellation/branch switch cannot rewrite its saved audit.
        if getattr(res, '_index_material', None) is None:
            idx.storage.finish_attempt(attempt, outcome)

    @staticmethod
    def _finish_without_vectors(idx, attempt, res):
        if delivery_of(res)['state'] != 'outcome_unknown':
            idx.storage.finish_attempt(attempt, 'cancelled' if res.status == 'cancelled' else 'failed')

    # ── 组包时：查询向量（缓存）与相似度 ──
    def query_vectors(self, s, texts, *, causation_id=None, cancel_token=None, binding=None, diagnostics=None):
        """→ (与 texts 同序的归一化向量 | None, 原因 | None)。缓存键 = (index_version, 适配器配置签名, 文本 sha256)，命中就不调。
        可在宿主锁外调用；录制在内部取宿主锁并核对 binding（局/分支）。"""
        ad, info = self.adapter()
        reason = self.config_reason(ad, info)
        if reason:
            return None, reason
        space = embedding_space(info)
        version = index_version_for(info)
        sig = memory_calls.digest(space)
        keys = [(version, sig, text_sha256(t)) for t in texts]
        with self._lock:
            have = {}
            for k in keys:
                if k in self._cache:
                    self._cache.move_to_end(k)
                    have[k] = self._cache[k]
        need, seen = [], set()
        for t, k in zip(texts, keys):
            if k not in have and k not in seen:
                seen.add(k)
                need.append(t)
        if diagnostics is not None:
            diagnostics.update(cache_hits=sum(1 for key in keys if key in have), requested_queries=0,
                               query_count_unit='query_texts')
        if need:
            causation = (binding or {}).get('causation') or (
                {'event_id': causation_id} if causation_id else {'unbound_query': True})
            operation_key = 'causation:' + memory_calls.digest(causation) + ':space:' + memory_calls.digest(space)
            if causation == {'unbound_query': True}:
                operation_key += ':input:' + memory_calls.digest(need)
            with self.host.lock:
                records = self.host.model_attempt_entries(s, owner=memory_calls.QUERY, operation_key=operation_key)
                for row in records:
                    for item in row['attempts']:
                        old, result = item['input_identity'], item.get('result') or {}
                        vectors = result.get('vectors') or []
                        if old.get('embedding_space') != space or result.get('status') != 'ok' or delivery_of(result)['state'] != 'completed':
                            continue
                        hashes = old.get('input_sha256') or []
                        if len(hashes) == len(vectors):
                            for text_hash, vector in zip(hashes, vectors):
                                have[(version, sig, text_hash)] = normalize(vector)
            need = [text for text in need if (version, sig, text_sha256(text)) not in have]
            if not need:
                if diagnostics is not None:
                    diagnostics.update(cache_hits=len(keys), query_state='cache_hit', provider_calls=0)
                return [have[key] for key in keys], None
            if diagnostics is not None:
                diagnostics.update(query_state='queried', requested_queries=len(need))
            try:
                res = self._call_embedding(s, ad, info, need, cancel_token, owner=memory_calls.QUERY,
                    operation_key=operation_key, causation=causation, causation_id=causation_id, binding=binding)
            except Exception as exc:
                error = memory_calls.failure(exc)
                if error['code'] == 'MODEL_INDEX_SPACE_CHANGED':
                    return None, 'index_space_changed'
                self._failed(error, '检索')
                return None, error['code']
            if diagnostics is not None and isinstance(getattr(res, 'calls', None), list):
                diagnostics['provider_calls'] = len(res.calls)
            if cancel_token is not None and cancel_token.cancelled:
                return None, 'cancelled'
            if res.status != "ok":
                self._failed(res.error, "检索")
                return None, ("cancelled" if res.status == "cancelled" else f"call_failed:{(res.error or {}).get('kind')}")
            self._check_dims(res, info)
            with self._lock:
                for t, v in zip(need, res.vectors):
                    k = (version, sig, text_sha256(t))
                    self._cache[k] = have[k] = normalize(v)
                while len(self._cache) > config.EMBED_QUERY_CACHE_MAX:
                    self._cache.popitem(last=False)
        elif diagnostics is not None:
            diagnostics['query_state'] = 'cache_hit'
            diagnostics['provider_calls'] = 0
        return [have[k] for k in keys], None

    def similarities(self, s, entries, texts, *, causation_id=None, cancel_token=None, binding=None, diagnostics=None):
        """`entries`（已筛过的候选条目）× 查询向量 → ({条目 id: 语义分}, None) 或 (None, 原因)。
        语义分 = 各条查询向量与条目向量余弦的最大值。索引里一条也没有 → (None, "index_missing")；
        有索引但这些候选都还没进索引 → ({}, None)，不调 embedding。可在宿主锁外调用。"""
        ad, info = self.adapter()
        reason = self.config_reason(ad, info)
        if reason:
            return None, reason
        idx = self.index_for(s, info)
        if idx.count() == 0:
            return None, "index_missing"
        usable = []
        for e in entries:
            row = idx.get(e["id"], e.get("text_sha256"))
            if row is not None:
                usable.append((e["id"], row["vec"]))
        if diagnostics is not None:
            diagnostics['indexed_candidates'] = len(usable)
        if not usable:
            if diagnostics is not None:
                diagnostics.update(query_state='no_candidates', query_skip_reason='no_indexed_candidates',
                                   cache_hits=0, requested_queries=0, query_count_unit='query_texts', provider_calls=0)
            return {}, None
        qv, reason = self.query_vectors(s, [t for t in texts if t], causation_id=causation_id,
                                        cancel_token=cancel_token, binding=binding, diagnostics=diagnostics)
        if qv is None:
            return None, reason
        sims = {}
        for eid, vec in usable:
            vals = [dot(q, vec) for q in qv if len(q) == len(vec)]
            if vals:
                sims[eid] = max(vals)
        if not sims:
            return None, "dimensions_mismatch"
        return sims, None

    def query_semantic(self, s, entries, texts, *, binding=None, causation_id=None, cancel_token=None):
        """M2b 查询支路：返回 {scores, reason, info, version}；不读/写候选以外的状态。
        没有可用候选时 similarities 返回 ({}, None)，不会发起 embedding。"""
        ad, info = self.adapter()
        version = index_version_for(info)
        diagnostics = {}
        if binding is not None and 'expected_index_version' in binding and binding['expected_index_version'] != version:
            return {'scores': None, 'reason': 'index_space_changed', 'query_state': 'degraded',
                    'info': dict(info or {}), 'version': version}
        sims, reason = self.similarities(s, entries, texts, causation_id=causation_id,
                                         cancel_token=cancel_token, binding=binding, diagnostics=diagnostics)
        if reason:
            diagnostics['query_state'] = 'cancelled' if reason == 'cancelled' else 'degraded'
        return {"scores": sims, "reason": reason, "info": dict(info or {}), "version": version,
                **diagnostics}

    # ── 后台任务（在 MemoryService 的任务队列里跑，不持宿主锁调 embedding）──
    def _candidates(self, s, idx):
        """当前分支谱系里应在、还没进索引（或文本变了）的条目，按 id 去重。调用方持宿主锁。"""
        expected = expected_entries(self.host, s)
        seen, todo = set(), []
        for e in expected:
            if e["id"] in seen:
                continue
            seen.add(e["id"])
            if idx.get(e["id"], e["text_sha256"]) is None:
                todo.append(e)
        return todo

    def _published_merge_admission(self, s, idx):
        """Reuse actual explicit completion, without a second authorization marker."""
        from .model_attempts import ModelAttempts
        if not idx.identity_valid or not os.path.isfile(idx.path):
            return False
        scope = {'game_id': s.game_id, 'branch_id': s.branch_id}
        try:
            receipt = idx.storage._receipt()
            if (receipt is None or receipt.get('status') != 'committed'
                    or hashlib.sha256(read_bytes(idx.path)).hexdigest() != receipt.get('new_sha256')):
                return False
            for row in self.host.model_attempt_entries(s, owner=memory_calls.INDEX):
                item = row['attempts'][-1]
                result, identity = item.get('result') or {}, item['input_identity']
                material = result.get('producer_material') or {}
                if (result.get('status') != 'ok' or delivery_of(result)['state'] != 'completed'
                        or not identity.get('request_id') or not row['binding']['operation_key'].startswith('request:')
                        or material.get('mode') != 'merge' or material.get('scope') != scope
                        or material.get('index_version') != idx.version or material.get('embedding_space') != idx.space
                        or material.get('claim') != ModelAttempts._claim(row['binding'], item)):
                    continue
                published = idx.storage._material_receipt(material['operation_id'])
                if published is not None and published['producer_material'] == material:
                    return True
        except (OSError, ValueError, TypeError, KeyError):
            return False
        return False

    def _incremental_sources(self, s, trig, causation_id=None):
        """Only the actual live worker and server-created on_commit provenance."""
        with self.svc._lock:
            cur = self.svc.current
            if (cur is None or cur.get('session') is not s or cur.get('trigger') is not trig
                    or cur.get('game_id') != s.game_id or cur.get('branch_id') != s.branch_id
                    or cur.get('token') is None or cur['token'].cancelled):
                return set()
            call_id = cur.get('call_id')
        view = {event['event_id']: event for event in s.effective_view()}
        allowed = set()
        page = view.get(causation_id)
        if (page and page.get('type') == PAGE_TYPE and page.get('call_id') == call_id
                and page.get('payload', {}).get('model_call_id') == call_id and page.get('branch_id') == s.branch_id):
            allowed.add(page['event_id'])
        if trig.get('_index_commit_token') is self.svc._index_commit_token:
            for event_id in trig.get('index_event_ids') or []:
                event = view.get(event_id)
                if event and event.get('type') == EXPIRED_TYPE and event.get('branch_id') == s.branch_id:
                    allowed.add(event_id)
        return allowed

    def _admitted_candidates(self, s, idx, todo, trig, causation_id=None):
        if self._published_merge_admission(s, idx):
            return todo, False
        allowed = self._incremental_sources(s, trig, causation_id)
        selected = [entry for entry in todo if entry.get('event_id') in allowed]
        return selected, len(selected) != len(todo)

    def run_backfill(self, s, token, *, cap=None, causation_id=None, trigger=None):
        """边界 pass 的补索引：当前分支谱系里应在、还没进索引的条目，最多 `cap` 条（缺省 config.MEMORY_PASS_BACKFILL_MAX）。
        → (status, {embedded, pending, index_version?, reason?, error?})。embedding 在宿主锁外跑；写回前核对局 / 分支。"""
        cap = config.MEMORY_PASS_BACKFILL_MAX if cap is None else max(0, int(cap))
        ad, info = self.adapter()
        reason = self.config_reason(ad, info)
        host = self.host
        with host.lock:
            if host.session is not s:
                return "dropped", {"reason": "session_closed", "embedded": 0, "pending": 0}
            branch0 = s.branch_id
            if reason:
                seen, total = set(), 0
                for e in expected_entries(host, s):
                    if e["id"] not in seen:
                        seen.add(e["id"])
                        total += 1
                return "skipped", {"reason": reason, "embedded": 0, "pending": total, "index_version": None}
            idx = self.index_for(s, info)
            if idx.storage.blocked():
                return "failed", self._save_failure(idx)
            all_todo = self._candidates(s, idx)
            todo, requires_reindex = self._admitted_candidates(s, idx, all_todo, trigger or {}, causation_id)
        total = len(all_todo)
        batch = todo[:cap]
        pending = total - len(batch)
        if not batch:
            return ('skipped' if requires_reindex else 'ok'), {
                'embedded': 0, 'pending': total, 'index_version': idx.version, 'requires_reindex': requires_reindex,
                'reason': 'history_reindex_confirmation_required' if requires_reindex else None}
        index_trigger = trigger or {}
        operation_key = memory_calls.index_key(index_trigger, batch, version=idx.version)
        try:
            attempt = self._reserve_index_save(s, idx, batch, branch_id=branch0, causation_id=causation_id,
                                                operation_key=operation_key, request_id=index_trigger.get('request_id'))
        except IndexSaveError:
            return "failed", self._save_failure(idx)
        try:
            res = self._call_embedding(s, ad, info, [e['embed_text'] for e in batch], token,
                owner=memory_calls.INDEX, operation_key=operation_key,
                trig=index_trigger,
                source_ids=[eid for entry in batch for eid in entry.get('source_event_ids') or []],
                causation_id=causation_id or batch[0].get('event_id'), idx=idx, save_attempt=attempt,
                index_entries=batch, index_mode='add',
                binding={'game_id': s.game_id, 'branch_id': branch0})
        except Exception as exc:
            if not getattr(exc, 'code', '').startswith('MODEL_'):
                raise
            return 'failed', {'error': memory_calls.failure(exc), 'embedded': 0, 'save': idx.storage.status()}
        if res.status != "ok":
            self._finish_without_vectors(idx, attempt, res)
            self._failed(res.error, "补索引")
            kind = (res.error or {}).get("kind") or res.status
            status = "cancelled" if res.status == "cancelled" or token is not None and token.cancelled else "skipped"
            return status, {"embedded": 0, "pending": total, "reason": f"embedding_unavailable:{kind}",
                            "error": res.error, "index_version": idx.version, 'model_delivery': delivery_of(res),
                            'model_outcome': delivery_of(res)['state']}
        if token is not None and token.cancelled:
            self._discard_completed(idx, attempt, res, 'dropped')
            return 'cancelled', {'reason': 'cancelled', 'model_delivery': delivery_of(res), 'embedded': 0, 'pending': total}
        self._check_dims(res, info)
        with host.lock:
            if host.session is not s:
                self._discard_completed(idx, attempt, res, 'dropped')
                return "dropped", {"reason": "session_closed", "embedded": 0, "pending": total, 'model_delivery': delivery_of(res)}
            if s.branch_id != branch0:
                self._discard_completed(idx, attempt, res, 'dropped')
                return "dropped", {"reason": "branch_changed", "embedded": 0, "pending": total, 'model_delivery': delivery_of(res)}
        try:
            n = self._publish_index_result(s, idx, res, attempt)
        except IndexSaveError:
            return "failed", self._save_failure(idx)
        return "ok", {"embedded": n, "pending": pending, "index_version": idx.version, 'requires_reindex': requires_reindex}

    def run_index_task(self, s, trig, token):
        """页写入 / 约束过期之后补索引（旧入口，保留）：这一页的条目 + 还没进索引的过期约束。→ (status, detail)。"""
        ad, info = self.adapter()
        reason = self.config_reason(ad, info)
        if reason:
            return "skipped", {"reason": reason}
        host = self.host
        with host.lock:
            if host.session is not s:
                return "dropped", {"reason": "session_closed"}
            branch0 = s.branch_id
            idx = self.index_for(s, info)
            if idx.storage.blocked():
                return "failed", self._save_failure(idx)
            todo = []
            if trig.get("event_type") == PAGE_TYPE:
                from . import memory as mem
                page = next((p for p in mem.pages(s) if p.get("event_id") == trig.get("event_id")), None)
                if page is not None:
                    todo += page_entries(page)
            by_id = {e.get("event_id"): e for e in s.view()}
            todo += constraint_entries(host.view_constraints(include="expired").get("expired") or [], by_id)
            todo = [e for e in todo if idx.get(e["id"], e["text_sha256"]) is None]
            todo, requires_reindex = self._admitted_candidates(s, idx, todo, trig,
                trig.get('event_id') if trig.get('event_type') == PAGE_TYPE else None)
        if not todo:
            return ('skipped' if requires_reindex else 'ok'), {'embedded': 0,
                'requires_reindex': requires_reindex, 'reason': 'history_reindex_confirmation_required' if requires_reindex else None}
        operation_key = memory_calls.index_key(trig, todo, version=idx.version)
        try:
            attempt = self._reserve_index_save(s, idx, todo, branch_id=branch0, request_id=trig.get("request_id"), causation_id=trig.get("event_id"),
                                                operation_key=operation_key)
        except IndexSaveError:
            return "failed", self._save_failure(idx)
        try:
            res = self._call_embedding(s, ad, info, [e['embed_text'] for e in todo], token,
                owner=memory_calls.INDEX, operation_key=operation_key, trig=trig,
                source_ids=[eid for entry in todo for eid in entry.get('source_event_ids') or []],
                causation_id=trig.get('event_id'), idx=idx, save_attempt=attempt,
                index_entries=todo, index_mode='add',
                binding={'game_id': s.game_id, 'branch_id': branch0})
        except Exception as exc:
            return 'failed', {'error': memory_calls.failure(exc), 'save': idx.storage.status()}
        if res.status != "ok":
            self._finish_without_vectors(idx, attempt, res)
            self._failed(res.error, "补索引")
            return ('cancelled' if token is not None and token.cancelled else res.status), {
                **(res.error or {}), 'model_delivery': delivery_of(res), 'model_outcome': delivery_of(res)['state']}
        if token is not None and token.cancelled:
            self._discard_completed(idx, attempt, res, 'dropped')
            return 'cancelled', {'reason': 'cancelled', 'model_delivery': delivery_of(res)}
        self._check_dims(res, info)
        with host.lock:
            if host.session is not s:
                self._discard_completed(idx, attempt, res, 'dropped')
                return "dropped", {"reason": "session_closed"}
            if s.branch_id != branch0:
                self._discard_completed(idx, attempt, res, 'dropped')
                return "dropped", {"reason": "branch_changed"}
        try:
            n = self._publish_index_result(s, idx, res, attempt)
        except IndexSaveError:
            return "failed", self._save_failure(idx)
        return "ok", {"embedded": n, "index_version": idx.version}

    def run_reindex_task(self, s, trig, token):
        """POST /memory/reindex：重算当前分支谱系里的全部条目，按 id 原子合并进共享索引；
        其他分支已有的行逐值保留；空谱系不清空文件、不新增 embedding 调用。手动重建不受冷却管。"""
        host = self.host
        with host.lock:
            if host.session is not s:
                return "dropped", {"reason": "session_closed"}
            ad, info = self.adapter()
            reason = self.config_reason(ad, info, ignore_cooldown=True)
            if reason:
                return 'skipped', {'reason': reason}
            branch0 = s.branch_id
            idx = self.index_for(s, info)
            if trig.get('expected_index_version') is not None and idx.version != trig['expected_index_version']:
                return 'dropped', {'reason': 'index_space_changed', 'embedded': 0, 'index_version': idx.version}
            if idx.storage.blocked():
                return "failed", self._save_failure(idx)
            todo = expected_entries(host, s)
        if not todo:
            return "ok", {"embedded": 0, "index_version": idx.version}
        operation_key = memory_calls.index_key(trig, todo, version=idx.version)
        try:
            attempt = self._reserve_index_save(s, idx, todo, branch_id=branch0, request_id=trig.get("request_id"),
                                                operation_key=operation_key)
        except IndexSaveError:
            return "failed", self._save_failure(idx)
        try:
            res = self._call_embedding(s, ad, info, [e['embed_text'] for e in todo], token,
                owner=memory_calls.INDEX, operation_key=operation_key, trig=trig,
                source_ids=[eid for entry in todo for eid in entry.get('source_event_ids') or []],
                idx=idx, save_attempt=attempt, index_entries=todo, index_mode='merge',
                binding={'game_id': s.game_id, 'branch_id': branch0})
        except Exception as exc:
            return 'failed', {'error': memory_calls.failure(exc), 'save': idx.storage.status()}
        if res.status != "ok":
            self._finish_without_vectors(idx, attempt, res)
            self._failed(res.error, "重建索引")
            return ('cancelled' if token is not None and token.cancelled else res.status), {
                **(res.error or {}), 'model_delivery': delivery_of(res), 'model_outcome': delivery_of(res)['state']}
        self._check_dims(res, info)
        with host.lock:
            if host.session is not s:
                self._discard_completed(idx, attempt, res, 'dropped')
                return "dropped", {"reason": "session_closed"}
            if s.branch_id != branch0:
                self._discard_completed(idx, attempt, res, 'dropped')
                return "dropped", {"reason": "branch_changed"}
            if token is not None and getattr(token, "cancelled", False):
                self._discard_completed(idx, attempt, res, 'cancelled')
                return "cancelled", {"reason": "cancelled"}
            # 身份核对与提交在同一个宿主锁边界内；_write_lock 只串行索引文件写，不回调宿主
            try:
                n = self._publish_index_result(s, idx, res, attempt)
            except IndexSaveError:
                return "failed", self._save_failure(idx)
            completion = self.complete_handoffs(s, trig, idx)
        self.cooldown_until = 0.0
        try:
            self.log.info("记忆索引已合并：%s · 本次重算 %d 条 · 文件共 %d 条（%s · %s）",
                          idx.version, n, idx.count(), info.get("model"), self.observed_dimensions or info.get("dimensions"))
        except OSError:
            self.last_error = {"kind": "local_log", "detail": "索引已保存，日志待处理。"}
        return "ok", {"embedded": n, "index_version": idx.version, 'handoff_completion': completion,
                       'partial': completion['status'] == 'pending'}

    # ── GET /view/memory/index ──
    def _reindex_availability(self, s, idx, ad, info):
        from .memory_ui import read_only
        if read_only(s):
            return False, 'read_only'
        if self.svc.busy():
            return False, 'MEMORY_IN_PROGRESS'
        if self.config_reason(ad, info, ignore_cooldown=True):
            return False, 'embedding_unavailable'
        if idx.storage.blocked():
            return False, 'INDEX_SAVE_PENDING'
        try:
            self.require_index_handoff(s)
        except Exception as exc:
            return False, getattr(exc, 'code', 'INDEX_SAVE_PENDING')
        return True, None

    def view(self, s):
        """调用方持宿主锁。entries = 当前版本文件里的条目数（含已停用页的）；pending = 当前分支谱系里应在、还没进（或文本变了）的条目数。"""
        ad, info = self.adapter()
        reason = self.config_reason(ad, info)
        expected = expected_entries(self.host, s)
        out = {"index_version": None, "entries": 0, "pending": len(expected), "expected": len(expected),
               "model": info.get("model"), "dimensions": info.get("dimensions"), "observed_dimensions": self.observed_dimensions,
               "provider": info.get("source"), "status": self.label(s), "last_error": self.last_error,
               "cooldown_s": max(0, int(self.cooldown_until - time.time())), "last_task": self.last_task, "last_retrieval": self.last_retrieval,
               'requires_reindex': False, 'can_reindex': False, 'block_reason': 'embedding_unavailable', 'embedding_space': None}
        if ad is not None and not (reason or "").startswith(("not_configured", "provider_unknown", "unsupported_kind")):
            idx = self.index_for(s, info)
            out["index_version"] = idx.version
            out["entries"] = idx.count()
            out["pending"] = len([e for e in expected if idx.get(e["id"], e["text_sha256"]) is None])
            out["path"] = os.path.relpath(idx.path, s.gdir.dir)
            out["save"] = idx.storage.status()
            out['embedding_space'] = embedding_space(info)
            out['requires_reindex'] = out['pending'] > 0 and not self._published_merge_admission(s, idx)
            out['reindex_reason'] = 'history_reindex_confirmation_required' if out['requires_reindex'] else None
            out['can_reindex'], out['block_reason'] = self._reindex_availability(s, idx, ad, info)
        return out
