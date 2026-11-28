"""Existing bounded pure-validator cache, keyed by input and loaded contract data.

Only require_mechanical_content is replaced, once at runtime initialization. The
original validator runs on every miss, including invalid contexts. Source files
and external installation metadata are not runtime admission inputs.
"""
from collections import OrderedDict
from contextlib import contextmanager
from hashlib import sha256
from threading import RLock

from service.combat_rules import validator as v

POLICY_VERSION = "runtime.installation-pure-cache.1.0.0"
MAX_ENTRIES = 16
MAX_BYTES = 8 * 1024 * 1024
_ORIGINAL = v.require_mechanical_content
_DEPENDENCIES = tuple(getattr(v, n) for n in ("validate_document", "rules_pin", "_schema", "_local", "canonical_json"))
_LOCK = RLock()
_ENTRIES = OrderedDict()
_BYTES = 0
_ENABLED = True
_COUNTS = {"hits": 0, "misses": 0, "bypasses": 0, "evictions": 0}


def _key(value):
    # Unsupported input follows the original path, including its exceptions.
    if type(value) is not dict or value.get("kind") != "ContentInstallation":
        return None
    if tuple(getattr(v, n) for n in ("validate_document", "rules_pin", "_schema", "_local", "canonical_json")) != _DEPENDENCIES:
        return None
    raw = v.canonical_json(value).encode("utf-8")
    # Existing bounded pure-input cache only. Current loaded schema and semantic
    # metadata affect validation; Python/source bytes and install metadata do not.
    loaded_schema = sha256(v.canonical_json(v._schema()).encode("utf-8")).digest()
    metadata = v.canonical_json(v.rules_pin())
    return (POLICY_VERSION, _ORIGINAL.__code__, metadata, loaded_schema, raw)


def require_mechanical_content(value):
    global _BYTES
    try:
        key = _key(value) if _ENABLED else None
    except (ValueError, TypeError, RecursionError, UnicodeError, OSError):
        key = None
    if key is None:
        with _LOCK: _COUNTS["bypasses"] += 1
        return _ORIGINAL(value)
    with _LOCK:
        if key in _ENTRIES:
            result, size = _ENTRIES.pop(key)
            _ENTRIES[key] = (result, size)
            _COUNTS["hits"] += 1
            return [v.Issue(*fields) for fields in result]
        _COUNTS["misses"] += 1
    # Validate the exact strict snapshot used by the key. No shared mutable
    # input/Issue list survives in the cache. Concurrent misses may both compute.
    result = tuple((i.code, i.path, i.message) for i in _ORIGINAL(v.strict_loads(key[-1].decode("utf-8"))))
    size = len(key[-1]) + sum(sum(len(s.encode("utf-8")) for s in item) for item in result) + 512
    with _LOCK:
        if size <= MAX_BYTES:
            if key in _ENTRIES:
                _, previous = _ENTRIES.pop(key)
                _BYTES -= previous
            _ENTRIES[key] = (result, size)
            _BYTES += size
            while len(_ENTRIES) > MAX_ENTRIES or _BYTES > MAX_BYTES:
                _, (_, previous) = _ENTRIES.popitem(last=False)
                _BYTES -= previous
                _COUNTS["evictions"] += 1
    return [v.Issue(*fields) for fields in result]


def install():
    """Called once by the runtime package initializer, never per request."""
    with _LOCK:
        if v.require_mechanical_content is require_mechanical_content:
            return
        if (v.require_mechanical_content is not _ORIGINAL or _ORIGINAL.__module__ != v.__name__
                or _ORIGINAL.__name__ != "require_mechanical_content"):
            raise RuntimeError("Unknown mechanical validator adapter; runtime cache is not installed")
        v.require_mechanical_content = require_mechanical_content


def stats():
    with _LOCK:
        return {**_COUNTS, "entries": len(_ENTRIES), "bytes": _BYTES,
                "max_entries": MAX_ENTRIES, "max_bytes": MAX_BYTES, "policy": POLICY_VERSION}


def reset_for_tests():
    global _BYTES
    with _LOCK:
        _ENTRIES.clear()
        _BYTES = 0
        for k in _COUNTS: _COUNTS[k] = 0


@contextmanager
def uncached_for_tests():
    """Serial verification only. The installed function is never repatched."""
    global _ENABLED
    with _LOCK:
        previous, _ENABLED = _ENABLED, False
    try:
        yield
    finally:
        with _LOCK: _ENABLED = previous
