"""Branch memory for 小剧场: embedding index, retrieval, and page summarising.

Two independent pieces:
- `BranchMemory` keeps one embedding index per branch (messages + memory pages)
  and answers "which older items are relevant to this scene".
- `summarise_pages` turns a slice of branch messages into one memory page with
  the memory model (roles.memory, falling back to roles.beat).

No background threads here: the caller decides when to index and when to
summarise, so the runtime can keep its explicit-call discipline.
"""
from __future__ import annotations

import hashlib
import json
import threading
from pathlib import Path

from atomic_io import path_lock, write_bytes_atomic
from .model_layer import ModelRequest, adapter_from_config, embedding_adapter_from_config

SCHEMA = "st-branch-memory/1"
EMBED_BATCH = 32


def _normalize(vec):
    total = sum(float(x) * float(x) for x in vec) ** 0.5
    return [float(x) / total for x in vec] if total else [float(x) for x in vec]


def _dot(a, b):
    return sum(x * y for x, y in zip(a, b))


class BranchMemory:
    def __init__(self, root, theater_id, branch_id, log=None):
        self.dir = Path(root) / "memory"
        self.path = self.dir / f"{theater_id}.{branch_id}.json"
        self.log = log
        self._lock = threading.RLock()

    # ── storage ────────────────────────────────────────────────
    def _read(self):
        try:
            data = json.loads(self.path.read_bytes().decode("utf-8"))
            if isinstance(data, dict) and data.get("schema") == SCHEMA and isinstance(data.get("entries"), dict):
                return data
        except (OSError, ValueError, UnicodeError):
            pass
        return {"schema": SCHEMA, "model": None, "dimensions": None, "entries": {}}

    def _write(self, data):
        self.dir.mkdir(parents=True, exist_ok=True)
        with path_lock(self.path):
            write_bytes_atomic(self.path, json.dumps(data, ensure_ascii=False).encode("utf-8"))

    # ── embedding ──────────────────────────────────────────────
    def _adapter(self, host):
        return embedding_adapter_from_config(host.host_config or {}, log=self.log,
                                             secrets_lookup=getattr(host, "secret_lookup", None))

    def sync(self, host, entries):
        """entries: [{id, text, kind, meta}] — embeds only new or changed texts."""
        entries = [item for item in entries if isinstance(item, dict) and item.get("id") and item.get("text")]
        if not entries:
            return {"indexed": 0, "reason": None}
        adapter, info = self._adapter(host)
        if adapter is None:
            return {"indexed": 0, "reason": (info or {}).get("reason") or "not_configured"}
        with self._lock:
            data = self._read()
            pending = []
            for item in entries:
                text = str(item["text"])
                sha = hashlib.sha256(text.encode("utf-8")).hexdigest()
                old = data["entries"].get(item["id"])
                if old and old.get("sha") == sha:
                    continue
                pending.append((item, sha))
            if not pending:
                return {"indexed": 0, "reason": None}
            fresh = []
            for start in range(0, len(pending), EMBED_BATCH):
                batch = pending[start:start + EMBED_BATCH]
                result = adapter.embed([str(item["text"]) for item, _ in batch])
                if result.status != "ok" or len(result.vectors) != len(batch):
                    return {"indexed": 0, "reason": (result.error or {}).get("kind") or "embedding_failed"}
                fresh.extend(zip(batch, result.vectors))
            for (item, sha), vec in fresh:
                data["entries"][item["id"]] = {"sha": sha, "text": str(item["text"]),
                                               "vec": _normalize(vec), "kind": item.get("kind") or "message",
                                               "meta": item.get("meta") or {}}
            data["model"] = getattr(adapter, "model", None)
            data["dimensions"] = len(fresh[0][1]) if fresh else data.get("dimensions")
            self._write(data)
            return {"indexed": len(fresh), "reason": None}

    def search(self, host, query, top_k=10, min_score=0.15):
        query = str(query or "").strip()
        if not query:
            return {"items": [], "reason": None}
        with self._lock:
            data = self._read()
            entries = data.get("entries") or {}
            if not entries:
                return {"items": [], "reason": None}
        adapter, info = self._adapter(host)
        if adapter is None:
            return {"items": [], "reason": (info or {}).get("reason") or "not_configured"}
        result = adapter.embed([query])
        if result.status != "ok" or not result.vectors:
            return {"items": [], "reason": (result.error or {}).get("kind") or "embedding_failed"}
        vec = _normalize(result.vectors[0])
        scored = [{"id": key, "score": _dot(vec, item.get("vec") or []), "kind": item.get("kind"),
                   "meta": item.get("meta") or {}} for key, item in entries.items()]
        scored.sort(key=lambda item: item["score"], reverse=True)
        return {"items": [item for item in scored if item["score"] >= min_score][:max(1, int(top_k))], "reason": None}

    def forget(self, ids):
        with self._lock:
            data = self._read()
            for key in list(ids):
                data["entries"].pop(key, None)
            self._write(data)


def summarise_pages(host, messages, *, existing_pages=(), interval=5, request_id=None, adapter=None):
    """Turn `messages` into one memory page using roles.memory → roles.beat.

    Returns {"ok": True, "page": {...}} or {"ok": False, "reason": ...}.
    The caller writes the page; this function never mutates the branch.
    """
    if adapter is None:
        mapping = {"providers": (host.host_config or {}).get("providers"),
                   "roles": {"memory": ((host.host_config or {}).get("roles") or {}).get("memory")
                             or ((host.host_config or {}).get("roles") or {}).get("beat")}}
        adapter, info = adapter_from_config(mapping, log=getattr(host, "log", None),
                                            secrets_lookup=getattr(host, "secret_lookup", None), purpose="memory")
        if adapter is None:
            return {"ok": False, "reason": (info or {}).get("reason") or "not_configured"}
    transcript = "\n\n".join(f"{item.get('name') or item.get('role')}: {item.get('text', '')}" for item in messages)
    system = ("你是长篇小说的剧情记忆整理器。把用户给的一段正文整理成一页可长期检索的记忆。"
              "只写这一段里确实发生的事、人物状态变化、承诺与线索；不编造、不评论、不续写。"
              "输出格式：第一行是 4-12 字的标题；空一行后写 400-800 字正文。"
              "正文按事件分段，每段尽量写清：时间/地点（原文有才写）、起因→经过→结果、"
              "关系或态度变化、承诺/秘密/冲突/未决问题、重要物品或身体/环境状态；"
              "可以保留 1-2 句关键原话，用引号标出。不要只写结果，不要压成一句摘要。")
    request = ModelRequest(provider=getattr(adapter, "provider", "memory"), model=getattr(adapter, "model", ""),
                           system=system, user=transcript, idempotency_key=request_id or f"st-memory-{interval}",
                           purpose="memory", stream=False, max_output_tokens=None)
    try:
        result = adapter.call(request)
    except Exception as error:  # noqa: BLE001 - surfaced as a reason, never swallowed silently
        return {"ok": False, "reason": getattr(error, "code", None) or type(error).__name__}
    if getattr(result, "status", None) != "ok" or not (result.raw_text or "").strip():
        return {"ok": False, "reason": (getattr(result, "error", None) or {}).get("kind") or "summary_failed"}
    lines = [line.strip() for line in result.raw_text.strip().splitlines() if line.strip()]
    title = lines[0][:40] if lines else "未命名记忆"
    body = "\n".join(lines[1:]).strip() or lines[0]
    return {"ok": True, "page": {"title": title, "text": body}}
