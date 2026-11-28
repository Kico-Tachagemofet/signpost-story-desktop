# -*- coding: utf-8 -*-
"""D2 canonical character import/export payload.

The file is self-contained and local. It preserves the original identity,
build, mechanics, persona and source metadata; support is a derived snapshot
for the exporter's current executor set, not a rewrite of the source.
"""
from copy import deepcopy
import datetime
import uuid

from . import character_instance

IMPORT_SCHEMA = "dnd.character-import/1"
RECORD_FIELDS = {"record_id", "revision", "created_at", "updated_at"}


def _now():
    return datetime.datetime.now().isoformat(timespec="seconds")


def export_instance(instance, *, exported_at=None):
    instance = character_instance.normalize_instance(instance)
    return {
        "schema": IMPORT_SCHEMA,
        "exported_at": exported_at or _now(),
        "identity": deepcopy(instance["identity"]),
        "source": deepcopy(instance["source"]),
        "rules": deepcopy(instance["rules"]),
        "build": deepcopy(instance["build"]),
        "mechanics": deepcopy(instance["mechanics"]),
        "persona": deepcopy(instance["persona"]),
        "tags": deepcopy(instance.get("tags") or []),
        "support_snapshot": deepcopy(instance["support"]),
    }


def validate_payload(payload):
    if not isinstance(payload, dict) or payload.get("schema") != IMPORT_SCHEMA:
        raise character_instance.CharacterInstanceError(
            "CHARACTER_IMPORT_INVALID", "导入文件 schema 必须是 dnd.character-import/1。")
    # Reuse the instance normalizer so malformed imports fail before they reach
    # the library or a game.
    normalized = character_instance.from_import(payload, source_kind="import_file")
    out = deepcopy(payload)
    out["tags"] = deepcopy(normalized.get("tags") or [])
    return out


def payload_from_record(record):
    if not isinstance(record, dict):
        raise character_instance.CharacterInstanceError(
            "CHARACTER_IMPORT_INVALID", "导入记录必须是对象。")
    payload = {k: deepcopy(v) for k, v in record.items() if k not in RECORD_FIELDS}
    payload["schema"] = IMPORT_SCHEMA
    return validate_payload(payload)


def record_from_payload(payload, *, record_id=None, revision=1, created_at=None):
    payload = validate_payload(payload)
    payload = {k: v for k, v in payload.items() if k != "request_id"}
    record_id = record_id or ("imp-" + uuid.uuid4().hex)
    now = created_at or _now()
    record = deepcopy(payload)
    record.update({"record_id": record_id, "revision": int(revision),
                   "created_at": now, "updated_at": now})
    # The source provenance of a stored import is the record itself.
    record.setdefault("source", {})
    record["source"].setdefault("kind", "imported_record")
    record["source"].setdefault("record_id", record_id)
    record["source"].setdefault("revision", int(revision))
    record["source"]["preserved"] = True
    record["source"]["imported_at"] = record["source"].get("imported_at") or now
    return record


def from_existing_instance(instance, *, record_id=None, revision=1, created_at=None):
    """Turn an existing/default unit instance into a stored import record."""
    payload = export_instance(instance)
    return record_from_payload(payload, record_id=record_id, revision=revision,
                               created_at=created_at)
