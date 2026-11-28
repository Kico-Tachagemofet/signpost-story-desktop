"""Generic module-authoring v2 materials, assembly and author preview.

v2 keeps one canonical source body and exposes several read views over it.
This module implements the generic material path only: it never evaluates
natural-language rules, invents game facts, or claims runtime integration.
"""
from __future__ import annotations

import json
import math
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from module_author_source import (
    AuthoringError,
    load_blocks,
    load_project,
    project_path,
    write_json,
    write_text,
)


MATERIALS_SCHEMA = "module-author-materials/2"
ACCEPTANCE_SCHEMA = "module-author-acceptance/2"
ASSEMBLED_SCHEMA = "module-author-assembled/2"
UNITS_SCHEMA = "module-author-units/2"
INPUTS_SCHEMA = "module-author-inputs/2"
PREVIEW_SCHEMA = "module-author-preview/2"
STRUCTURE_SCHEMA = "module-author-structure/2"
CHECK_SCHEMA = "module-author-check/2"
PACKAGE_SCHEMA = "module-author-package/2"
REPORT_SCHEMA = "module-author-report/2"

LIST_FIELDS = (
    "units", "views", "read_bindings", "entities", "relations",
    "mechanisms", "knowledge", "co_reads", "coverage", "assets",
)
ID_KEYS = {
    "units": "id",
    "views": "id",
    "read_bindings": "id",
    "entities": "id",
    "relations": "id",
    "mechanisms": "id",
    "knowledge": "fact_id",
    "co_reads": "id",
    "coverage": "item_id",
    "assets": "id",
}
ENTITY_KINDS = {
    "location", "room", "npc", "object", "item", "quest", "encounter",
    "creature", "rule", "other",
}
FIELD_NAMES = (
    "trigger", "prerequisite", "target", "check", "dc", "passive_threshold",
    "dice", "quantity", "time", "interval", "duration", "range", "area",
    "cost", "success", "failure", "end", "reward", "repeat",
)
EXT_RE = re.compile(r"^ext\.[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*$")
ASSET_KINDS = ("map", "npc", "unique-monster")


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def read_json(path) -> Any:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise AuthoringError(f"Cannot read JSON {path}: {exc}") from exc


def issue(target: list[dict], code: str, path: str, detail: str, **extra: Any) -> None:
    target.append({"code": code, "path": str(path), "detail": detail, **extra})


def is_string(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def is_enum(value: Any, choices: Iterable[str]) -> bool:
    return isinstance(value, str) and value in choices


def _bbox(value: Any, path: str, errors: list[dict]) -> None:
    valid = (
        isinstance(value, list) and len(value) == 4
        and all(isinstance(number, (int, float)) and not isinstance(number, bool)
                and math.isfinite(number) for number in value)
    )
    if valid:
        valid = 0 <= value[0] < value[2] and 0 <= value[1] < value[3]
    if not valid:
        issue(errors, "bbox_range", path, "Use [x0,y0,x1,y1] PDF points with positive width and height.")


def refs(value: Any, blocks: dict, path: str, errors: list[dict], *, required: bool = False) -> list[dict]:
    """Validate source references and return resolved refs with sliced text."""
    if value is None:
        value = []
    if not isinstance(value, list):
        issue(errors, "refs_type", path, "References must be a list.")
        return []
    if required and not value:
        issue(errors, "source_refs_missing", path, "Add at least one original-source reference.")
    result = []
    for index, ref in enumerate(value):
        ref_path = f"{path}[{index}]"
        if not isinstance(ref, dict) or not is_string(ref.get("block_id")):
            issue(errors, "ref_shape", ref_path, "A reference needs an exact block_id.")
            continue
        block_id = ref["block_id"]
        block = blocks.get(block_id)
        if block is None:
            issue(errors, "unknown_block", ref_path, "Source block does not exist.", id=block_id)
            continue
        text = block.get("text", "")
        start = ref.get("start", 0)
        end = ref.get("end", len(text))
        if not (is_int(start) and is_int(end) and 0 <= start <= end <= len(text)):
            issue(errors, "ref_range", ref_path,
                  "Require Unicode offsets 0 <= start <= end <= block length.", id=block_id)
            continue
        if "bbox" in ref:
            _bbox(ref["bbox"], ref_path + ".bbox", errors)
        result.append({"block_id": block_id, "start": start, "end": end, "text": text[start:end]})
    return result


def ref_spans(rows: Iterable[dict]) -> list[tuple[str, int, int]]:
    return [(row["block_id"], row["start"], row["end"]) for row in rows]


def merge_ranges(ranges: Iterable[tuple[int, int]]) -> list[tuple[int, int]]:
    rows = sorted((int(start), int(end)) for start, end in ranges if end > start)
    result: list[tuple[int, int]] = []
    for start, end in rows:
        if result and start <= result[-1][1]:
            result[-1] = (result[-1][0], max(result[-1][1], end))
        else:
            result.append((start, end))
    return result


def union_refs(refs_rows: Iterable[dict], blocks: dict) -> list[dict]:
    grouped: dict[str, list[tuple[int, int]]] = {}
    for row in refs_rows:
        block_id = row["block_id"]
        block = blocks[block_id]
        grouped.setdefault(block_id, []).append(
            (row.get("start", 0), row.get("end", len(block.get("text", ""))))
        )
    result = []
    for block_id, ranges in grouped.items():
        for start, end in merge_ranges(ranges):
            result.append({"block_id": block_id, "start": start, "end": end})
    result.sort(key=lambda row: (row["block_id"], row["start"], row["end"]))
    return result


def apply_corrections(raw_text: str, value: Any, path: str, errors: list[dict]) -> str:
    if value is None:
        return raw_text
    if not isinstance(value, list):
        issue(errors, "corrections_type", path, "Corrections must be a list.")
        return raw_text
    corrections = []
    for index, correction in enumerate(value):
        item_path = f"{path}[{index}]"
        if not isinstance(correction, dict):
            issue(errors, "correction_shape", item_path, "A correction needs start/end/old/new/reason.")
            continue
        start, end = correction.get("start"), correction.get("end")
        if not (is_int(start) and is_int(end) and 0 <= start <= end <= len(raw_text)):
            issue(errors, "correction_range", item_path,
                  "Correction offsets address the original joined reference text.")
            continue
        if (not isinstance(correction.get("old"), str)
                or not isinstance(correction.get("new"), str)
                or not is_string(correction.get("reason"))):
            issue(errors, "correction_evidence", item_path,
                  "State literal old text, literal new text and a nonempty reason.")
            continue
        if raw_text[start:end] != correction["old"]:
            issue(errors, "correction_old_mismatch", item_path,
                  "old does not match the original joined source range.")
            continue
        corrections.append(correction)
    corrections.sort(key=lambda item: (item["start"], item["end"]))
    previous = None
    for correction in corrections:
        if previous and (
            correction["start"] < previous["end"]
            or correction["start"] == previous["start"]
        ):
            issue(errors, "correction_overlap", path,
                  "Correction ranges must not overlap or share an insertion position.")
        previous = correction
    result = raw_text
    for correction in reversed(corrections):
        result = result[:correction["start"]] + correction["new"] + result[correction["end"]:]
    return result


def draft_paths(materials_paths: Any) -> list[Path]:
    if isinstance(materials_paths, (str, Path)):
        materials_paths = [materials_paths]
    try:
        candidates = list(materials_paths)
    except TypeError as exc:
        raise AuthoringError("materials_paths must be a path or a list of paths.") from exc
    paths: list[Path] = []
    for candidate in candidates:
        path = Path(candidate).expanduser().resolve()
        if path.is_dir():
            paths.extend(sorted(path.glob("*.json"), key=lambda item: (item.name, str(item))))
        elif path.is_file():
            paths.append(path)
        else:
            raise AuthoringError(f"Materials path does not exist: {path}")
    paths = sorted(paths, key=lambda item: (item.name, str(item)))
    if not paths:
        raise AuthoringError("No material JSON files were supplied.")
    if len(paths) != len(set(paths)):
        raise AuthoringError("The same material JSON file was supplied more than once.")
    return paths


def read_drafts(materials_paths: Any) -> list[tuple[Path, dict]]:
    result = []
    for path in draft_paths(materials_paths):
        draft = read_json(path)
        if not isinstance(draft, dict):
            raise AuthoringError(f"A material draft must be a JSON object: {path}")
        result.append((path, draft))
    return result


def draft_version(drafts: Iterable[tuple[Path, dict]]) -> int:
    schemas = {draft.get("schema") for _, draft in drafts}
    if MATERIALS_SCHEMA in schemas:
        other = schemas - {MATERIALS_SCHEMA}
        if other:
            raise AuthoringError(
                "Mixed material versions are not allowed: " + ", ".join(sorted(str(x) for x in schemas))
            )
        return 2
    return 1


def _stat(path) -> dict | None:
    path = Path(path)
    if not path.is_file():
        return None
    value = path.stat()
    return {"path": str(path.resolve()), "modified_ns": value.st_mtime_ns, "size": value.st_size}


def _file_signature(rows: Any) -> list[tuple]:
    if not isinstance(rows, list):
        return []
    return [
        (str(row.get("path", "")), row.get("modified_ns"), row.get("size"))
        for row in rows if isinstance(row, dict)
    ]


def observe_inputs(project: Any, selectors: Any, *, write: bool = False) -> dict:
    """Observe the declared draft selectors without assembling them."""
    metadata = load_project(project)
    if isinstance(selectors, (str, Path)):
        selectors = [selectors]
    try:
        selectors = list(selectors)
    except TypeError as exc:
        raise AuthoringError("Draft selectors must be a path or a list of paths.") from exc
    paths: list[Path] = []
    for selector in selectors:
        path = Path(selector).expanduser().resolve()
        if path.is_dir():
            paths.extend(sorted(path.glob("*.json"), key=lambda item: (item.name, str(item))))
        else:
            paths.append(path)
    paths = sorted(paths, key=lambda item: (item.name, str(item)))
    if len(paths) != len(set(paths)):
        raise AuthoringError("The same draft JSON file was selected more than once.")
    files = []
    for path in paths:
        row: dict[str, Any] = {"path": str(path), "exists": path.is_file()}
        if row["exists"]:
            stat = path.stat()
            row.update({"modified_ns": stat.st_mtime_ns, "size": stat.st_size})
            try:
                draft = read_json(path)
            except AuthoringError as exc:
                row.update({"draft_id": None, "scope": None, "error": str(exc)})
            else:
                if isinstance(draft, dict):
                    row.update({
                        "draft_id": draft.get("draft_id"),
                        "scope": draft.get("scope"),
                        "schema": draft.get("schema"),
                        "module_id": draft.get("module_id"),
                    })
                else:
                    row.update({"draft_id": None, "scope": None,
                                "error": "Draft is not a JSON object."})
        else:
            row.update({"modified_ns": None, "size": None, "draft_id": None, "scope": None})
        files.append(row)
    record = {
        "schema": INPUTS_SCHEMA,
        "module_id": metadata["module_id"],
        "materials_schema": MATERIALS_SCHEMA,
        "selectors": [str(selector) for selector in selectors],
        "files": files,
        "observed_at": now(),
    }
    if write:
        write_json(project_path(project, "records/authoring-inputs.json"), record)
    return record


def draft_unit_count(inputs: dict | None) -> int | None:
    if not isinstance(inputs, dict) or not isinstance(inputs.get("files"), list) or not inputs["files"]:
        return None
    total = 0
    for row in inputs["files"]:
        if not isinstance(row, dict) or not row.get("exists"):
            return None
        path = Path(row.get("path", ""))
        if not path.is_file():
            return None
        try:
            draft = read_json(path)
        except AuthoringError:
            return None
        if not isinstance(draft, dict) or not isinstance(draft.get("units"), list):
            return None
        total += len(draft["units"])
    return total


def table(assembled: dict, name: str, errors: list[dict]) -> tuple[list[dict], dict[str, dict]]:
    rows = assembled.get(name, [])
    if not isinstance(rows, list):
        issue(errors, "materials_list_type", name, "This materials list must be an array.")
        return [], {}
    key = ID_KEYS[name]
    result, index = [], {}
    for position, row in enumerate(rows):
        path = f"{name}[{position}]"
        if not isinstance(row, dict) or not is_string(row.get(key)):
            issue(errors, "record_id_missing", path, f"A record needs a nonempty {key}.")
            continue
        record_id = row[key]
        if record_id in index:
            issue(errors, "duplicate_id", path, "This ID occurs twice in the same list.", id=record_id)
            continue
        index[record_id] = row
        result.append(row)
    return result, index


def _scope(value: Any, blocks: dict, path: str, errors: list[dict]) -> list[dict]:
    if not isinstance(value, dict):
        issue(errors, "scope_shape", path, "Scope must be an object.")
        return []
    if not is_enum(value.get("mode"), {"sample", "module"}):
        issue(errors, "scope_mode", path + ".mode", "mode must be sample or module.")
    if not is_string(value.get("purpose")):
        issue(errors, "scope_purpose", path + ".purpose", "Purpose must be nonempty.")
    return refs(value.get("source_refs"), blocks, path + ".source_refs", errors, required=True)


def _field(field: Any, path: str, blocks: dict, errors: list[dict],
           pending: list[dict]) -> None:
    if not isinstance(field, dict):
        issue(errors, "mechanism_field_shape", path, "A field must be an object with value and origin.")
        return
    if "value" not in field or field.get("value") is None:
        issue(errors, "mechanism_field_value", path + ".value", "A field needs a non-null value.")
    if "refs" in field:
        refs(field["refs"], blocks, path + ".refs", errors)
    origin = field.get("origin")
    if not is_enum(origin, {"source", "adopted", "inferred"}):
        issue(errors, "mechanism_field_origin", path + ".origin",
              "origin must be source, adopted or inferred.")
        return
    if origin == "adopted":
        if not is_string(field.get("reason")) or not is_string(field.get("decided_by")):
            issue(errors, "mechanism_field_adopted", path,
                  "adopted fields need reason and decided_by.")
    elif origin == "inferred":
        if not is_string(field.get("reason")):
            issue(errors, "mechanism_field_inferred", path,
                  "inferred fields need a nonempty reason.")
    if origin in {"adopted", "inferred"}:
        issue(pending, "mechanism_field_review", path,
              "This adopted/inferred field is not an adopted source fact.")


def _open_items(value: Any, blocks: dict, path: str, errors: list[dict], pending: list[dict]) -> list[dict]:
    if value is None:
        return []
    if not isinstance(value, list):
        issue(errors, "open_items_type", path, "open_items must be an array.")
        return []
    result = []
    for index, row in enumerate(value):
        item_path = f"{path}[{index}]"
        if not isinstance(row, dict):
            issue(errors, "open_item_shape", item_path, "An open item must be an object.")
            continue
        if not is_string(row.get("question")) or not is_string(row.get("impact")):
            issue(errors, "open_item_shape", item_path,
                  "An open item needs question and impact.")
            continue
        if "source_refs" in row:
            refs(row["source_refs"], blocks, item_path + ".source_refs", errors)
        result.append(row)
        issue(pending, "open_item", item_path, row["question"], impact=row["impact"])
    return result


def _asset(row: dict, path: str, metadata: dict, entities: set[str], blocks: dict,
           errors: list[dict], warnings: list[dict]) -> None:
    kind = row.get("kind")
    if not is_enum(kind, ASSET_KINDS):
        issue(errors, "asset_kind", path, "Asset kind must be map, npc or unique-monster.")
        return
    if not metadata["asset_options"].get(kind, False):
        issue(warnings, "asset_not_selected", path,
              "This optional request is retained but outside the selected export scope.",
              id=row.get("id"), kind=kind)
        return
    sources = {source["id"]: source for source in metadata["sources"]}
    source = sources.get(row.get("source_id")) if isinstance(row.get("source_id"), str) else None
    page = row.get("page")
    if not source or not is_int(page) or not 1 <= page <= source.get("page_count", 0):
        issue(errors, "asset_source_page", path,
              "Asset needs an existing source and a valid 1-based physical page.")
    if "bbox" in row:
        _bbox(row["bbox"], path + ".bbox", errors)
    if "xref" in row and (not is_int(row["xref"]) or row["xref"] <= 0):
        issue(errors, "asset_xref", path, "xref must be a positive PDF object number.")
    entities_ids = row.get("entity_ids")
    if entities_ids is not None:
        if not isinstance(entities_ids, list) or any(not is_string(item) for item in entities_ids):
            issue(errors, "asset_entity_ids", path + ".entity_ids",
                  "entity_ids must be a list of exact IDs.")
        else:
            for entity_id in entities_ids:
                if entity_id not in entities:
                    issue(errors, "unknown_id", path + ".entity_ids",
                          "Referenced entity does not exist.", id=entity_id)
    if not isinstance(row.get("visibility"), str) or not row["visibility"].strip():
        issue(errors, "asset_visibility", path,
              "Keep the explicit asset display/visibility identity.")


def compile_materials(project: Any, assembled: dict) -> dict:
    """Validate an assembled v2 record and derive canonical units."""
    metadata, blocks = load_project(project), load_blocks(project)
    errors: list[dict] = []
    warnings: list[dict] = []
    pending: list[dict] = []
    if assembled.get("schema") != ASSEMBLED_SCHEMA:
        issue(errors, "materials_identity", "materials",
              f"Expected {ASSEMBLED_SCHEMA}.")
    if assembled.get("materials_schema") != MATERIALS_SCHEMA:
        issue(errors, "materials_version", "materials",
              f"Expected materials_schema {MATERIALS_SCHEMA}.")
    if assembled.get("module_id") != metadata["module_id"]:
        issue(errors, "materials_identity", "materials",
              "module_id must match project.json.")
    scope = assembled.get("scope")
    if not isinstance(scope, dict):
        issue(errors, "scope_shape", "scope", "Scope must be an object.")
    else:
        if not is_enum(scope.get("mode"), {"sample", "module"}):
            issue(errors, "scope_mode", "scope.mode", "mode must be sample or module.")
        refs(scope.get("source_refs"), blocks, "scope.source_refs", errors, required=True)

    tables, indexes = {}, {}
    for name in LIST_FIELDS:
        tables[name], indexes[name] = table(assembled, name, errors)

    units: dict[str, dict] = {}
    for row in tables["units"]:
        unit_id, path = row["id"], f"units.{row['id']}"
        if unit_id in blocks:
            issue(errors, "raw_id_reserved", path,
                  "Raw block IDs are reserved for unchanged source blocks.", id=unit_id)
            continue
        if "text" in row:
            issue(errors, "canonical_text_override", path,
                  "Supply source refs and explicit corrections; canonical text is derived.")
        if not is_string(row.get("title")):
            issue(errors, "unit_title_missing", path, "A unit needs a title.")
        unit_refs = refs(row.get("refs"), blocks, path + ".refs", errors, required=True)
        if isinstance(row.get("refs"), list) and not row["refs"]:
            issue(errors, "unit_refs_empty", path,
                  "A canonical unit requires at least one original-source reference.")
        source_text = "\n".join(part["text"] for part in unit_refs)
        corrections = row.get("corrections", [])
        text = apply_corrections(source_text, corrections, path + ".corrections", errors)
        units[unit_id] = {
            "id": unit_id, "title": row.get("title"), "kind": "semantic",
            "refs": [{"block_id": part["block_id"], "start": part["start"], "end": part["end"]}
                     for part in unit_refs],
            "corrections": corrections, "text": text, "chars": len(text),
            "source_chars": len(source_text),
        }
        if corrections:
            issue(pending, "corrections_unreviewed", path,
                  "Explicit source corrections still need independent original-page review.",
                  id=unit_id)

    for row in tables["views"]:
        path = f"views.{row['id']}"
        unit_id = row.get("unit_id")
        if unit_id not in units:
            issue(errors, "view_unknown_unit", path, "View references an unknown unit.", id=unit_id)
            continue
        if not is_enum(row.get("default"), {"gm", "public"}):
            issue(errors, "view_default", path, "default must be gm or public.")
        segments = row.get("segments")
        if segments is None:
            segments = []
        if not isinstance(segments, list):
            issue(errors, "view_segments", path, "segments must be an array.")
            continue
        spans = []
        for index, segment in enumerate(segments):
            segment_path = f"{path}.segments[{index}]"
            if not isinstance(segment, dict):
                issue(errors, "segment_shape", segment_path, "A segment must be an object.")
                continue
            start, end = segment.get("start"), segment.get("end")
            if not (is_int(start) and is_int(end) and 0 <= start < end <= units[unit_id]["chars"]):
                issue(errors, "segment_range", segment_path,
                      "Use nonempty Unicode ranges in the canonical unit text.")
                continue
            spans.append((start, end))
            if not is_enum(segment.get("audience"), {"public", "gm", "character"}):
                issue(errors, "segment_audience", segment_path,
                      "audience must be public, gm or character.")
            if segment.get("audience") == "character" and not is_string(segment.get("character_id")):
                issue(errors, "segment_character", segment_path,
                      "Personal content needs the exact character ID.")
            if "gate_fact" in segment and not is_string(segment["gate_fact"]):
                issue(errors, "segment_fact", segment_path,
                      "gate_fact must be an exact nonempty fact ID.")
        spans.sort()
        if any(current[0] < previous[1] for previous, current in zip(spans, spans[1:])):
            issue(errors, "segment_overlap", path, "View segment ranges must not overlap.")

    for row in tables["read_bindings"]:
        path = f"read_bindings.{row['id']}"
        unit_id = row.get("unit_id")
        if unit_id not in units:
            issue(errors, "binding_unknown_unit", path,
                  "Binding references an unknown unit.", id=unit_id)
        view_id = row.get("view_id")
        if view_id is not None:
            view = indexes["views"].get(view_id)
            if view is None:
                issue(errors, "binding_unknown_view", path,
                      "Binding references an unknown view.", id=view_id)
            elif view.get("unit_id") != unit_id:
                issue(errors, "binding_view_unit", path,
                      "Binding and view must reference the same unit.", view_id=view_id)

    for row in tables["entities"]:
        path = f"entities.{row['id']}"
        if not is_enum(row.get("kind"), ENTITY_KINDS) or not is_string(row.get("label")):
            issue(errors, "entity_shape", path,
                  "Use a declared entity kind and a nonempty label.")
        refs(row.get("source_refs"), blocks, path + ".source_refs", errors, required=True)
        reads = row.get("reads", [])
        if reads is None:
            reads = []
        if not isinstance(reads, list) or any(not is_string(item) for item in reads):
            issue(errors, "entity_reads", path + ".reads",
                  "reads must be a list of exact binding IDs.")
        else:
            for binding_id in reads:
                if binding_id not in indexes["read_bindings"]:
                    issue(errors, "unknown_id", path + ".reads",
                          "Referenced binding does not exist.", id=binding_id)
        aliases = row.get("aliases", [])
        if aliases is not None and (not isinstance(aliases, list)
                                    or any(not is_string(item) for item in aliases)):
            issue(errors, "entity_aliases", path + ".aliases",
                  "aliases must be a list of exact IDs.")
        if "summary" in row and not isinstance(row["summary"], str):
            issue(errors, "entity_summary", path + ".summary", "summary must be text.")

    entity_ids = set(indexes["entities"])
    for row in tables["relations"]:
        path = f"relations.{row['id']}"
        for key in ("from_id", "to_id"):
            if row.get(key) not in entity_ids:
                issue(errors, "unknown_id", path + "." + key,
                      "Referenced entity does not exist.", id=row.get(key))
        if not is_string(row.get("kind")):
            issue(errors, "relation_kind", path, "A relation needs a nonempty kind.")
        refs(row.get("source_refs"), blocks, path + ".source_refs", errors, required=True)
        if "note" in row and not isinstance(row["note"], str):
            issue(errors, "relation_note", path + ".note", "note must be text.")

    for row in tables["mechanisms"]:
        path = f"mechanisms.{row['id']}"
        if not is_string(row.get("label")):
            issue(errors, "mechanism_label", path, "A mechanism needs a nonempty label.")
        refs(row.get("source_refs"), blocks, path + ".source_refs", errors, required=True)
        entity_refs = row.get("entity_ids", [])
        if entity_refs is not None:
            if not isinstance(entity_refs, list) or any(not is_string(item) for item in entity_refs):
                issue(errors, "mechanism_entities", path + ".entity_ids",
                      "entity_ids must be a list of exact IDs.")
            else:
                for entity_id in entity_refs:
                    if entity_id not in entity_ids:
                        issue(errors, "unknown_id", path + ".entity_ids",
                              "Referenced entity does not exist.", id=entity_id)
        fields = row.get("fields")
        if fields is None:
            fields = {}
        if not isinstance(fields, dict):
            issue(errors, "mechanism_fields", path,
                  "fields must map canonical names to evidence objects.")
            fields = {}
        for name in fields:
            field_path = path + ".fields." + name
            if name not in FIELD_NAMES and not EXT_RE.fullmatch(name):
                issue(errors, "mechanism_field_name", field_path,
                      "Use a canonical field name or ext.<namespace>.<name>.")
                continue
            _field(fields[name], field_path, blocks, errors, pending)
            if (name.startswith("ext.") and isinstance(fields[name], dict)
                    and not is_string(fields[name].get("reason"))):
                issue(errors, "mechanism_ext_reason", field_path,
                      "An extension field needs a reason.")
        open_items = _open_items(row.get("open_items"), blocks,
                                 path + ".open_items", errors, pending)
        if not fields and not open_items:
            issue(errors, "mechanism_empty", path,
                  "A mechanism needs nonempty fields or nonempty open_items.")

    facts: set[str] = set()
    for row in tables["knowledge"]:
        path = f"knowledge.{row['fact_id']}"
        if row["fact_id"] in facts:
            issue(errors, "duplicate_fact", path, "fact_id occurs twice.")
        facts.add(row["fact_id"])
        if not is_string(row.get("condition")):
            issue(errors, "knowledge_condition", path,
                  "Keep the acquisition condition as nonempty text.")
        scope = row.get("scope")
        if not is_enum(scope, {"shared", "personal"}):
            issue(errors, "knowledge_scope", path, "scope must be shared or personal.")
        recipients = row.get("recipient_ids", [])
        if recipients is None:
            recipients = []
        if not isinstance(recipients, list) or any(not is_string(item) for item in recipients):
            issue(errors, "knowledge_recipients", path + ".recipient_ids",
                  "recipient_ids must be a list of exact IDs.")
        elif scope == "personal" and not recipients:
            issue(errors, "knowledge_personal_recipients", path,
                  "Personal knowledge needs at least one exact recipient.")
        refs(row.get("source_refs"), blocks, path + ".source_refs", errors, required=True)

    binding_ids = set(indexes["read_bindings"])
    for row in tables["co_reads"]:
        path = f"co_reads.{row['id']}"
        triggers = row.get("trigger_bindings")
        required = row.get("required_bindings", [])
        if not isinstance(triggers, list) or not triggers or any(not is_string(item) for item in triggers):
            issue(errors, "co_read_triggers", path,
                  "trigger_bindings must be a nonempty list of exact IDs.")
            triggers = []
        if not isinstance(required, list) or any(not is_string(item) for item in required):
            issue(errors, "co_read_required", path,
                  "required_bindings must be a list of exact IDs.")
            required = []
        for binding_id in list(triggers) + list(required):
            if binding_id not in binding_ids:
                issue(errors, "unknown_id", path,
                      "Co-read references an unknown binding.", id=binding_id)
        if not is_string(row.get("reason")):
            issue(errors, "co_read_reason", path, "A co-read group needs a reason.")
        if "source_refs" in row:
            refs(row["source_refs"], blocks, path + ".source_refs", errors)

    for row in tables["coverage"]:
        path = f"coverage.{row['item_id']}"
        unit_ids = row.get("unit_ids", [])
        if not isinstance(unit_ids, list) or any(not is_string(item) for item in unit_ids):
            issue(errors, "coverage_units", path, "unit_ids must be a list of exact IDs.")
        else:
            for unit_id in unit_ids:
                if unit_id not in units:
                    issue(errors, "unknown_id", path, "Coverage references an unknown unit.", id=unit_id)
        status = row.get("status")
        if not is_enum(status, {"handled", "reference", "open"}):
            issue(errors, "coverage_status", path, "status must be handled, reference or open.")
        if status in {"reference", "open"} and not is_string(row.get("note")):
            issue(errors, "coverage_note", path,
                  "reference/open coverage needs a nonempty note.")
        if status == "open":
            issue(pending, "coverage_open", path, "This inventory item remains open.",
                  item_id=row["item_id"])

    for row in tables["assets"]:
        _asset(row, f"assets.{row['id']}", metadata, entity_ids, blocks, errors, warnings)

    top_open = _open_items(assembled.get("open_items"), blocks,
                           "open_items", errors, pending)
    if not tables["units"]:
        issue(pending, "semantic_materials_empty", "units",
              "The draft set has no semantic units yet.")

    counts = {name: len(rows) for name, rows in tables.items()}
    counts.update({
        "raw_units": len(blocks),
        "semantic_units": len(units),
        "canonical_units": len(units),
        "drafts": len(assembled.get("drafts", [])) if isinstance(assembled.get("drafts"), list) else 0,
        "open_items": len(top_open) + sum(
            len(row.get("open_items", []) or []) for row in tables["mechanisms"]),
    })
    report = {
        "ok": not errors,
        "errors": errors,
        "warnings": warnings,
        "pending": pending,
        "counts": counts,
    }
    return {
        "report": report,
        "units": units,
        "views": indexes["views"],
        "bindings": indexes["read_bindings"],
        "entities": indexes["entities"],
        "relations": tables["relations"],
        "mechanisms": indexes["mechanisms"],
        "knowledge": tables["knowledge"],
        "co_reads": tables["co_reads"],
        "coverage": tables["coverage"],
        "assets": tables["assets"],
    }


def _inputs_snapshot(project: Any, paths: Iterable[Path]) -> dict:
    rows = []
    for path in paths:
        stat = path.stat()
        rows.append({"path": str(path), "modified_ns": stat.st_mtime_ns, "size": stat.st_size})
    return {
        "draft_files": rows,
        "source_blocks": _stat(project_path(project, "records/source-blocks.json")),
        "project": _stat(project_path(project, "project.json")),
    }


def _merge_drafts(project: Any, drafts: list[tuple[Path, dict]]) -> tuple[dict, list[dict], list[dict], list[dict]]:
    metadata, blocks = load_project(project), load_blocks(project)
    errors: list[dict] = []
    warnings: list[dict] = []
    pending: list[dict] = []
    merged: dict[str, Any] = {
        "schema": ASSEMBLED_SCHEMA,
        "materials_schema": MATERIALS_SCHEMA,
        "module_id": metadata["module_id"],
        "drafts": [],
        "scope": {},
    }
    for name in LIST_FIELDS:
        merged[name] = []
    merged["open_items"] = []
    seen_drafts: set[str] = set()
    mode = None
    scope_refs: list[dict] = []
    seen_ids: dict[str, dict[str, str]] = {name: {} for name in LIST_FIELDS}
    for path, draft in drafts:
        draft_path = str(path)
        if draft.get("schema") != MATERIALS_SCHEMA:
            issue(errors, "draft_schema", draft_path,
                  f"Each draft must declare {MATERIALS_SCHEMA}.")
            continue
        if draft.get("module_id") != metadata["module_id"]:
            issue(errors, "module_conflict", draft_path,
                  "Draft module_id differs from project.json.")
        draft_id = draft.get("draft_id")
        if not is_string(draft_id):
            issue(errors, "draft_id_missing", draft_path,
                  "Each draft needs a nonempty draft_id.")
        elif draft_id in seen_drafts:
            issue(errors, "draft_duplicate", draft_path,
                  "draft_id is already present.", id=draft_id)
        else:
            seen_drafts.add(draft_id)
        scope = draft.get("scope")
        scope_rows = _scope(scope, blocks, draft_path + ".scope", errors)
        if isinstance(scope, dict):
            if mode is None:
                mode = scope.get("mode")
            elif scope.get("mode") != mode:
                issue(errors, "scope_mode_conflict", draft_path + ".scope.mode",
                      "All drafts in one assembly need the same scope.mode.")
        scope_refs.extend(scope_rows)
        for name in LIST_FIELDS:
            rows = draft.get(name, [])
            if rows is None:
                rows = []
            if name == "units" and "units" not in draft:
                issue(errors, "draft_units_missing", f"{draft_path}.units",
                      "Every draft needs a units list, even when it is empty.")
            if not isinstance(rows, list):
                issue(errors, "draft_list_type", f"{draft_path}.{name}",
                      "Material lists must be arrays when present.")
                continue
            for row in rows:
                key = ID_KEYS[name]
                if not isinstance(row, dict) or not is_string(row.get(key)):
                    issue(errors, "record_id_missing", f"{draft_path}.{name}",
                          f"Each record needs a nonempty {key}.")
                    continue
                record_id = row[key]
                if record_id in seen_ids[name]:
                    issue(errors, "duplicate_id", f"{draft_path}.{name}",
                          "This ID is already defined in another draft.",
                          id=record_id, first=seen_ids[name][record_id])
                else:
                    seen_ids[name][record_id] = draft_path
                merged[name].append(row)
        for item in draft.get("open_items", []) or []:
            if isinstance(item, dict):
                merged["open_items"].append(item)
            else:
                issue(errors, "open_item_shape", draft_path + ".open_items",
                      "An open item must be an object.")
        merged["drafts"].append({
            "draft_id": draft_id,
            "path": draft_path,
            "scope": scope,
            "purpose": scope.get("purpose") if isinstance(scope, dict) else None,
        })
    merged["scope"] = {
        "mode": mode,
        "source_refs": union_refs(scope_refs, blocks),
    }
    assembled_at = now()
    merged.update({
        "id": "asm-" + assembled_at,
        "assembled_at": assembled_at,
        "inputs": _inputs_snapshot(project, [path for path, _ in drafts]),
    })
    return merged, errors, warnings, pending


def _write_success(project: Any, assembled: dict, compiled: dict) -> dict:
    rows = []
    for index, unit in enumerate(compiled["units"].values(), 1):
        relative = f"canonical-units/u{index:06d}.md"
        write_text(project_path(project, relative), unit["text"])
        rows.append({
            key: value for key, value in unit.items() if key != "text"
        } | {"path": relative})
    write_json(project_path(project, "records/units.json"), {
        "schema": UNITS_SCHEMA,
        "module_id": assembled["module_id"],
        "assembly_id": assembled["id"],
        "assembled_at": assembled["assembled_at"],
        "units": rows,
    })
    write_json(project_path(project, "records/entity-index.json"), {
        "schema": "module-author-entities/2",
        "module_id": assembled["module_id"],
        "assembly_id": assembled["id"],
        "entities": assembled.get("entities", []),
    })
    write_json(project_path(project, "records/read-index.json"), {
        "schema": "module-author-reads/2",
        "module_id": assembled["module_id"],
        "assembly_id": assembled["id"],
        "views": assembled.get("views", []),
        "read_bindings": assembled.get("read_bindings", []),
        "co_reads": assembled.get("co_reads", []),
    })
    write_json(project_path(project, "records/materials.json"), assembled)
    return {
        "materials": "records/materials.json",
        "units": "records/units.json",
        "entity_index": "records/entity-index.json",
        "read_index": "records/read-index.json",
        "canonical": "canonical-units/",
        "structure": "review/structure.json",
    }


def _refresh_reference(project: Any) -> dict:
    try:
        path = project_path(project, "author-report.json")
        if not path.is_file():
            return {}
        previous = read_json(path)
    except Exception:
        return {}
    return previous if isinstance(previous, dict) else {}


def refresh_report(project: Any, result: dict) -> dict:
    """Refresh the shared author report without changing the command verdict."""
    previous = _refresh_reference(project)
    try:
        from module_author_delivery import report as report_command
        report_result = report_command(project)
    except Exception as exc:  # Report refresh is separate from the command result.
        result["report_refreshed"] = False
        result["report_refresh_error"] = str(exc)
        result["previous_report_at"] = previous.get("generated_at")
    else:
        result["report_refreshed"] = True
        result["report_output"] = report_result.get("output")
    return result


def assemble(project: Any, materials_paths: Any) -> dict:
    """Assemble one explicit v2 draft set and write derived material records."""
    selectors = [materials_paths] if isinstance(materials_paths, (str, Path)) else list(materials_paths)
    drafts = read_drafts(selectors)
    if draft_version(drafts) != 2:
        raise AuthoringError("This is not a v2 draft set.")
    assembled, errors, warnings, pending = _merge_drafts(project, drafts)
    if errors:
        attempt = {"attempted_at": now(), "ok": False, "inputs": assembled.get("inputs"),
                   "errors": errors}
        structure = {
            "schema": STRUCTURE_SCHEMA, "module_id": assembled["module_id"],
            "ok": False, "errors": errors, "warnings": warnings, "pending": pending,
            "counts": {}, "assembly_state": "rejected",
            "latest_attempt": attempt,
        }
        write_json(project_path(project, "review/structure.json"), structure)
        result = {**structure, "status": "invalid_materials", "exit_code": 2,
                  "withheld": [], "missing": [],
                  "output": {"structure": "review/structure.json"},
                  "next_actions": ["Correct the reported draft records and assemble again; "
                                   "the previous successful candidate remains unchanged."]}
        return refresh_report(project, result)
    compiled = compile_materials(project, assembled)
    report = compiled["report"]
    if not report["ok"]:
        attempt = {"attempted_at": now(), "ok": False, "inputs": assembled.get("inputs"),
                   "errors": report["errors"]}
        structure = {
            "schema": STRUCTURE_SCHEMA, "module_id": assembled["module_id"],
            "ok": False, "errors": report["errors"], "warnings": report["warnings"],
            "pending": report["pending"], "counts": report["counts"],
            "assembly_state": "rejected", "latest_attempt": attempt,
        }
        write_json(project_path(project, "review/structure.json"), structure)
        result = {**structure, "status": "invalid_materials", "exit_code": 2,
                  "withheld": [], "missing": [],
                  "output": {"structure": "review/structure.json"},
                  "next_actions": ["Correct the reported material records and assemble again; "
                                   "the previous successful candidate remains unchanged."]}
        return refresh_report(project, result)
    output = _write_success(project, assembled, compiled)
    observe_inputs(project, selectors, write=True)
    structure = {
        "schema": STRUCTURE_SCHEMA, "module_id": assembled["module_id"],
        "ok": True, "errors": [], "warnings": report["warnings"],
        "pending": report["pending"], "counts": report["counts"],
        "assembly_state": "accepted_candidate", "assembly_id": assembled["id"],
        "assembled_at": assembled["assembled_at"], "inputs": assembled["inputs"],
        "output": output,
        "latest_attempt": {"attempted_at": assembled["assembled_at"], "ok": True,
                           "inputs": assembled["inputs"], "errors": []},
    }
    write_json(project_path(project, "review/structure.json"), structure)
    result = {
        **structure, "status": "materials_candidate", "exit_code": 0,
        "withheld": [], "missing": [],
        "output": output,
        "next_actions": [
            "Review source ranges/corrections and views against original pages.",
            "Run check with an independent acceptance file; structure is not semantic or gameplay acceptance.",
        ],
    }
    return refresh_report(project, result)


def load_assembled(project: Any) -> dict | None:
    path = project_path(project, "records/materials.json")
    if not path.is_file():
        return None
    value = read_json(path)
    if not isinstance(value, dict):
        raise AuthoringError("records/materials.json must be a materials object.")
    return value


def load_units(project: Any, version: int = 2) -> dict[str, dict]:
    metadata = load_project(project)
    path = project_path(project, "records/units.json")
    if not path.is_file():
        raise AuthoringError("records/units.json is missing; assemble the draft set first.")
    document = read_json(path)
    if (not isinstance(document, dict) or document.get("schema") != UNITS_SCHEMA
            or document.get("module_id") != metadata["module_id"]):
        raise AuthoringError("records/units.json has a mismatched schema or module_id.")
    rows = document.get("units")
    if not isinstance(rows, list):
        raise AuthoringError("records/units.json needs a units list.")
    result = {}
    for row in rows:
        if not isinstance(row, dict) or not is_string(row.get("id")) or not is_string(row.get("path")):
            raise AuthoringError("A unit record needs an exact id and canonical path.")
        if row["id"] in result:
            raise AuthoringError(f"Duplicate canonical unit ID: {row['id']}")
        try:
            with project_path(project, row["path"]).open("r", encoding="utf-8", newline="") as stream:
                text = stream.read()
        except (OSError, UnicodeError) as exc:
            raise AuthoringError(f"Cannot read canonical unit {row['id']}: {exc}") from exc
        result[row["id"]] = {**row, "text": text}
    return result


def _missing_prerequisite(code: str, path: str, detail: str, **extra: Any) -> dict:
    result = {
        "ok": False,
        "status": "missing_prerequisite",
        "exit_code": 3,
        "errors": [{"code": code, "path": path, "detail": detail, **extra}],
        "warnings": [],
        "pending": [],
        "missing": [],
        "withheld": [],
        "output": {},
        "next_actions": ["Assemble the declared draft set, then repeat this operation."],
    }
    return result


def validate_materials(project: Any, version: int = 2) -> dict:
    assembled = load_assembled(project)
    if assembled is None:
        return _missing_prerequisite(
            "materials_not_assembled", "records/materials.json",
            "Assemble the declared draft set first.")
    compiled = compile_materials(project, assembled)
    errors = list(compiled["report"]["errors"])
    try:
        units = load_units(project)
    except AuthoringError as exc:
        units = {}
        issue(errors, "canonical_missing", "records/units.json", str(exc))
    expected = compiled["units"]
    for unit_id in expected.keys() - units.keys():
        issue(errors, "canonical_missing", "units",
              "Expected source-derived canonical unit is missing.", id=unit_id)
    for unit_id in units.keys() - expected.keys():
        issue(errors, "canonical_unexpected", "units",
              "Canonical unit has no current source-derived record.", id=unit_id)
    for unit_id in expected.keys() & units.keys():
        actual, wanted = units[unit_id], expected[unit_id]
        if (actual.get("text") != wanted.get("text")
                or actual.get("refs") != wanted.get("refs")
                or actual.get("corrections", []) != wanted.get("corrections", [])
                or actual.get("kind") != wanted.get("kind")):
            issue(errors, "canonical_source_mismatch", f"units.{unit_id}",
                  "Canonical body/identity differs from its source refs and corrections; reassemble.",
                  id=unit_id)
    report = {**compiled["report"], "errors": errors, "ok": not errors}
    return {
        **report,
        "status": "materials_candidate" if report["ok"] else "invalid_materials",
        "exit_code": 0 if report["ok"] else 3,
        "production_connected": False,
        "source_review": "pending",
        "visibility_adoption": "pending",
        "assembly_id": assembled.get("id"),
        "assembled_at": assembled.get("assembled_at"),
    }


def assembly_current(project: Any, assembled: dict | None,
                     structure: dict | None = None) -> bool:
    if not isinstance(assembled, dict):
        return False
    inputs = assembled.get("inputs")
    if not isinstance(inputs, dict):
        return False
    for row in inputs.get("draft_files", []):
        path = Path(row.get("path", ""))
        if not path.is_file():
            return False
        stat = path.stat()
        if stat.st_mtime_ns != row.get("modified_ns") or stat.st_size != row.get("size"):
            return False
    if _stat(project_path(project, "records/source-blocks.json")) != inputs.get("source_blocks"):
        return False
    if _stat(project_path(project, "project.json")) != inputs.get("project"):
        return False
    registration = project_path(project, "records/authoring-inputs.json")
    if registration.is_file():
        record = read_json(registration)
        selectors = record.get("selectors") if isinstance(record, dict) else None
        if isinstance(selectors, list) and selectors:
            current = observe_inputs(project, selectors, write=False)
            if _file_signature(current.get("files", [])) != _file_signature(inputs.get("draft_files", [])):
                return False
    if isinstance(structure, dict):
        if structure.get("assembly_id") and structure.get("assembly_id") != assembled.get("id"):
            return False
        latest = structure.get("latest_attempt")
        if isinstance(latest, dict) and latest.get("ok") is False:
            if str(latest.get("attempted_at", "")) > str(assembled.get("assembled_at", "")):
                return False
    return True


def authoring_state(project: Any, inputs: dict | None, assembled: dict | None,
                    structure: dict | None) -> str:
    registered = bool(isinstance(inputs, dict) and inputs.get("files"))
    has_success = isinstance(assembled, dict)
    latest = structure.get("latest_attempt") if isinstance(structure, dict) else None
    latest_failed = isinstance(latest, dict) and latest.get("ok") is False
    success_after_failure = bool(
        has_success and (not latest_failed
                         or str(assembled.get("assembled_at", "")) > str(latest.get("attempted_at", "")))
    )
    if not registered and not has_success:
        return "not_registered"
    if latest_failed and not success_after_failure:
        return "assembly_failed"
    if not has_success:
        return "drafts_unassembled"
    if assembly_current(project, assembled, structure):
        return "assembled"
    return "drafts_changed"


def _request_ids(value: Any, name: str) -> list[str]:
    if isinstance(value, str):
        raise AuthoringError(f"{name} must be a list/tuple of exact IDs, not a string.")
    try:
        ids = list(value)
    except TypeError as exc:
        raise AuthoringError(f"{name} must be a list/tuple of exact IDs.") from exc
    if any(not is_string(item) for item in ids):
        raise AuthoringError(f"{name} contains a non-string or empty ID.")
    return list(dict.fromkeys(ids))


def _facts_sets(facts: Any, view: str, character_id: Any) -> set[str]:
    if facts is None:
        facts = {"shared": [], "by_character": {}}
    if not isinstance(facts, dict):
        raise AuthoringError("facts must be {shared:[],by_character:{exact_character_id:[]}}.")
    shared = facts.get("shared", [])
    if not isinstance(shared, list) or any(not is_string(item) for item in shared):
        raise AuthoringError("facts.shared must be a list of exact fact IDs.")
    by_character = facts.get("by_character", {})
    if not isinstance(by_character, dict):
        raise AuthoringError("facts.by_character must be an object.")
    known = set(shared)
    for who, ids in by_character.items():
        if not is_string(who):
            raise AuthoringError("facts.by_character keys must be exact character IDs.")
        if not isinstance(ids, list) or any(not is_string(item) for item in ids):
            raise AuthoringError(f"facts.by_character.{who} must be a list of exact fact IDs.")
        if view == "character" and who == character_id:
            known.update(ids)
    return known


def _project_binding(binding: dict, unit: dict, view_row: dict | None,
                     view: str, character_id: str | None, known: set[str]) -> dict:
    text = unit["text"]
    if view == "gm":
        return {
            "binding_id": binding["id"], "unit_id": binding["unit_id"],
            "view_id": binding.get("view_id"),
            "visible": [(0, len(text))] if text else [],
            "withheld": [],
        }
    profile = view_row or {"default": "gm", "segments": []}
    default = profile.get("default", "gm")
    parts = []
    cursor = 0
    for segment in sorted(profile.get("segments", []), key=lambda item: item["start"]):
        if cursor < segment["start"]:
            parts.append({"start": cursor, "end": segment["start"], "audience": default})
        parts.append(segment)
        cursor = segment["end"]
    if cursor < len(text):
        parts.append({"start": cursor, "end": len(text), "audience": default})
    visible, withheld = [], []
    for part in parts:
        start, end = part["start"], part["end"]
        reason = None
        if part["audience"] == "gm":
            reason = "gm_only"
        elif part["audience"] == "character" and (
                view != "character" or part.get("character_id") != character_id):
            reason = "other_character"
        elif part.get("gate_fact") and part["gate_fact"] not in known:
            reason = "fact_not_known"
        if reason:
            withheld.append({"start": start, "end": end, "reason": reason})
        elif end > start:
            visible.append((start, end))
    return {
        "binding_id": binding["id"], "unit_id": binding["unit_id"],
        "view_id": binding.get("view_id"),
        "visible": visible, "withheld": withheld,
    }


def _render(units: dict[str, dict], order: list[str],
            ranges: dict[str, list[tuple[int, int]]]) -> tuple[str, list[dict]]:
    parts: list[str] = []
    out_units: list[dict] = []
    offset = 0
    first_unit = True
    for unit_id in order:
        merged = merge_ranges(ranges.get(unit_id, []))
        if not merged:
            continue
        if not first_unit:
            parts.append("\n\n")
            offset += 2
        first_unit = False
        out_ranges = []
        first_range = True
        for start, end in merged:
            if not first_range:
                parts.append("\n")
                offset += 1
            first_range = False
            piece = units[unit_id]["text"][start:end]
            output_start = offset
            offset += len(piece)
            parts.append(piece)
            out_ranges.append({
                "start": start, "end": end,
                "output_start": output_start, "output_end": offset,
            })
        unit = units[unit_id]
        out_units.append({
            "id": unit_id,
            "title": unit.get("title", unit_id),
            "kind": unit.get("kind", "semantic"),
            "refs": unit.get("refs", []),
            "ranges": out_ranges,
        })
    return "".join(parts), out_units


def preview(project: Any, *, entity_ids: Iterable[str] = (), unit_ids: Iterable[str] = (),
            binding_ids: Iterable[str] = (), view: str = "public",
            character_id: str | None = None, facts: dict | None = None,
            max_chars: int = 60000, version: int | None = None) -> dict:
    """Preview direct selections through the v2 read layer."""
    if not is_enum(view, {"public", "gm", "character"}):
        raise AuthoringError("view must be public, gm or character.")
    if view == "character" and not is_string(character_id):
        raise AuthoringError("character view requires an exact character_id.")
    if not is_int(max_chars) or max_chars < 1:
        raise AuthoringError("max_chars must be a positive integer.")
    requested_entities = _request_ids(entity_ids, "entity_ids")
    requested_bindings = _request_ids(binding_ids, "binding_ids")
    requested_units = _request_ids(unit_ids, "unit_ids")
    if requested_units and view != "gm":
        raise AuthoringError("unit_ids are GM-only; use binding_ids for public or character views.")
    known = _facts_sets(facts, view, character_id)
    assembled = load_assembled(project)
    if assembled is None:
        return _missing_prerequisite("materials_not_assembled", "records/materials.json",
                                     "Assemble the declared draft set first.")
    if assembled.get("materials_schema") != MATERIALS_SCHEMA:
        raise AuthoringError("This candidate is not a v2 material candidate.")
    structural = validate_materials(project)
    if not structural.get("ok"):
        return _missing_prerequisite(
            "materials_invalid", "records/materials.json",
            "The assembled materials are not structurally valid.",
            errors=structural.get("errors", []))
    structure = read_json(project_path(project, "review/structure.json")) if project_path(
        project, "review/structure.json").is_file() else {}
    if not assembly_current(project, assembled, structure if isinstance(structure, dict) else None):
        return _missing_prerequisite(
            "assembly_stale", "records/authoring-inputs.json",
            "The registered draft set or related source changed; assemble again.")
    units = load_units(project)
    views = {row["id"]: row for row in assembled.get("views", [])}
    bindings = {row["id"]: row for row in assembled.get("read_bindings", [])}
    entities = {row["id"]: row for row in assembled.get("entities", [])}
    co_reads = assembled.get("co_reads", [])
    if not (requested_entities or requested_bindings or requested_units):
        navigation = {
            "materials": "records/materials.json",
            "unit_index": "records/units.json",
            "entity_index": "records/entity-index.json",
            "entities": [
                {"id": row["id"], "kind": row.get("kind"), "label": row.get("label")}
                for row in entities.values()
            ],
        }
        return {
            "schema": PREVIEW_SCHEMA, "ok": True, "status": "no_selection",
            "exit_code": 0, "view": view, "character_id": character_id if view == "character" else None,
            "identity": "author_preview",
            "facts_status": "supplied_for_preview_not_gameplay_evidence",
            "production_connected": False, "text": "", "units": [],
            "errors": [], "pending": [], "missing": [], "withheld": [],
            "excluded": [], "receipts": [],
            "coverage": {"requested_entities": [], "requested_bindings": [], "requested_units": [],
                         "returned_chars": 0, "max_chars": max_chars},
            "navigation": navigation,
            "next_actions": ["Select exact entity IDs, binding IDs or GM unit IDs."],
        }

    requests = []
    for entity_id in requested_entities:
        entity = entities.get(entity_id)
        if entity is None:
            raise AuthoringError(f"Unknown entity ID: {entity_id}")
        reads = entity.get("reads", []) or []
        groups, necessary = _necessary_for_bindings(reads, co_reads)
        requests.append({
            "kind": "entity", "id": entity_id,
            "group_ids": [group["id"] for group in groups],
            "required_binding_ids": necessary,
            "required_unit_ids": [],
        })
    for binding_id in requested_bindings:
        if binding_id not in bindings:
            raise AuthoringError(f"Unknown binding ID: {binding_id}")
        groups, necessary = _necessary_for_bindings([binding_id], co_reads)
        requests.append({
            "kind": "binding", "id": binding_id,
            "group_ids": [group["id"] for group in groups],
            "required_binding_ids": necessary,
            "required_unit_ids": [],
        })
    for unit_id in requested_units:
        if unit_id not in units:
            raise AuthoringError(f"Unknown unit ID: {unit_id}")
        requests.append({
            "kind": "unit", "id": unit_id,
            "group_ids": [], "required_binding_ids": [], "required_unit_ids": [unit_id],
        })

    selected_ranges: dict[str, list[tuple[int, int]]] = {}
    unit_order: list[str] = []
    text = ""
    receipts: list[dict] = []
    missing: list[dict] = []
    top_withheld: list[dict] = []
    selected_unit_ids: list[str] = []
    returned_units: list[dict] = []
    for request in requests:
        bindings_for_request = []
        for binding_id in request["required_binding_ids"]:
            binding = bindings[binding_id]
            bindings_for_request.append(_project_binding(
                binding, units[binding["unit_id"]], views.get(binding.get("view_id")),
                view, character_id, known))
        unit_projections = []
        for unit_id in request["required_unit_ids"]:
            unit = units[unit_id]
            unit_projections.append({
                "unit_id": unit_id,
                "visible": [(0, len(unit["text"]))] if unit["text"] else [],
                "withheld": [],
            })
        candidate_ranges = {unit_id: list(ranges) for unit_id, ranges in selected_ranges.items()}
        candidate_order = list(unit_order)
        request_withheld = []
        for projection in bindings_for_request:
            unit_id = projection["unit_id"]
            candidate_ranges.setdefault(unit_id, [])
            if projection["visible"]:
                candidate_ranges[unit_id].extend(projection["visible"])
                if unit_id not in candidate_order:
                    candidate_order.append(unit_id)
            for withheld in projection["withheld"]:
                request_withheld.append({
                    "binding_id": projection["binding_id"],
                    "unit_id": unit_id,
                    **withheld,
                })
        for projection in unit_projections:
            unit_id = projection["unit_id"]
            candidate_ranges.setdefault(unit_id, [])
            if projection["visible"]:
                candidate_ranges[unit_id].extend(projection["visible"])
                if unit_id not in candidate_order:
                    candidate_order.append(unit_id)
        candidate_text, candidate_units = _render(units, candidate_order, candidate_ranges)
        delta = len(candidate_text) - len(text)
        remaining = max_chars - len(text)
        if delta <= remaining:
            selected_ranges = candidate_ranges
            unit_order = candidate_order
            text = candidate_text
            returned_units = candidate_units
            fulfilled = []
            for projection in bindings_for_request:
                if projection["visible"]:
                    fulfilled.append({
                        "binding_id": projection["binding_id"],
                        "unit_id": projection["unit_id"],
                        "ranges": [{"start": start, "end": end}
                                   for start, end in merge_ranges(projection["visible"])],
                    })
            for projection in unit_projections:
                if projection["visible"]:
                    fulfilled.append({
                        "unit_id": projection["unit_id"],
                        "ranges": [{"start": start, "end": end}
                                   for start, end in merge_ranges(projection["visible"])],
                    })
            receipts.append({
                **request, "fulfilled": fulfilled,
                "withheld": request_withheld, "missing": [],
            })
        else:
            request_units = list(dict.fromkeys(
                [projection["unit_id"] for projection in bindings_for_request]
                + request["required_unit_ids"]
            ))
            missing.append({
                "kind": request["kind"], "id": request["id"],
                "group_ids": request["group_ids"],
                "binding_ids": request["required_binding_ids"],
                "unit_ids": request_units,
                "needed_chars": delta,
                "remaining_chars": remaining,
            })
            receipts.append({
                **request, "fulfilled": [],
                "withheld": request_withheld,
                "missing": request["required_binding_ids"] or request["required_unit_ids"],
            })
        top_withheld.extend(request_withheld)
        for unit_id in ([projection["unit_id"] for projection in bindings_for_request]
                        + request["required_unit_ids"]):
            if unit_id not in selected_unit_ids:
                selected_unit_ids.append(unit_id)

    returned_ids = {row["id"] for row in returned_units}
    missing_unit_ids = {
        unit_id for row in missing for unit_id in (row.get("unit_ids") or [])
    }
    excluded = []
    for unit_id in selected_unit_ids:
        if unit_id in returned_ids:
            continue
        withheld = [row for row in top_withheld if row.get("unit_id") == unit_id]
        if unit_id in missing_unit_ids:
            reason = "budget_missing"
        elif withheld:
            reason = "no_visible_content"
        else:
            reason = "not_returned"
        excluded.append({
            "id": unit_id,
            "reason": reason,
            "unit_ids": [unit_id],
            "withheld": withheld,
        })
    deduped_withheld = []
    seen_withheld = set()
    for row in top_withheld:
        key = (row.get("binding_id"), row.get("unit_id"), row.get("start"),
               row.get("end"), row.get("reason"))
        if key not in seen_withheld:
            seen_withheld.add(key)
            deduped_withheld.append(row)
    pending = []
    for index, item in enumerate(assembled.get("open_items", []) or []):
        if isinstance(item, dict):
            pending.append({"path": f"open_items[{index}]", **item})
    for mechanism in assembled.get("mechanisms", []) or []:
        for index, item in enumerate(mechanism.get("open_items", []) or []):
            if isinstance(item, dict):
                pending.append({
                    "path": f"mechanisms.{mechanism.get('id')}.open_items[{index}]",
                    **item,
                })
    status = "author_preview_with_missing" if missing else "author_preview"
    return {
        "schema": PREVIEW_SCHEMA, "ok": True, "status": status, "exit_code": 0,
        "view": view, "character_id": character_id if view == "character" else None,
        "identity": "author_preview",
        "facts_status": "supplied_for_preview_not_gameplay_evidence",
        "production_connected": False,
        "text": text, "units": returned_units,
        "errors": [], "missing": missing, "withheld": deduped_withheld,
        "excluded": excluded, "receipts": receipts, "pending": pending,
        "coverage": {
            "requested_entities": requested_entities,
            "requested_bindings": requested_bindings,
            "requested_units": requested_units,
            "resolved_entities": [entity_id for entity_id in requested_entities if entity_id in entities],
            "selected_unit_ids": selected_unit_ids,
            "returned_unit_ids": [row["id"] for row in returned_units],
            "returned_chars": len(text),
            "max_chars": max_chars,
        },
        "output": {"materials": "records/materials.json", "units": "records/units.json"},
        "next_actions": (
            ["Increase max_chars or select fewer bindings; shared text is not charged twice."]
            if missing else
            ["Run check with an independent acceptance file."]
        ),
    }


def _necessary_for_bindings(binding_ids: Iterable[str], co_reads: list[dict]) -> tuple[list[dict], list[str]]:
    direct = list(dict.fromkeys(binding_ids))
    groups = []
    seen_groups = set()
    for binding_id in direct:
        for group in co_reads:
            if binding_id in group.get("trigger_bindings", []) and group["id"] not in seen_groups:
                seen_groups.add(group["id"])
                groups.append(group)
    necessary = list(direct)
    for group in groups:
        for member in group.get("trigger_bindings", []) + group.get("required_bindings", []):
            if member not in necessary:
                necessary.append(member)
    return groups, necessary
