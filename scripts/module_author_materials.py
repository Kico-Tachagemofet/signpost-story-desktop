"""Source-derived authoring materials and explicit, non-runtime read previews.

MA/1 author drafts supply references and annotations, never canonical prose.
This module keeps raw page units beside semantic units and does not evaluate
natural-language rules or claim that preview facts occurred in a game.
"""
from __future__ import annotations

import json
import math
from collections import deque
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
import module_author_v2 as v2


SCHEMA = "module-author-materials/1"
LIST_FIELDS = (
    "units", "entities", "relations", "mechanisms", "narrative", "knowledge",
    "visibility", "co_read_groups", "coverage", "assets", "decisions",
)
ENTITY_KINDS = {
    "location", "room", "npc", "object", "quest", "encounter", "creature",
    "item", "rule", "other",
}
MECHANISM_FIELDS = (
    "trigger", "prerequisite", "target", "check", "dc", "dice", "time", "cost",
    "success", "failure", "duration", "end", "reward", "repeat",
)
CONSUMER_STATUSES = {"automatic", "reference_only", "manual", "unsupported", "pending"}
ASSET_KINDS = {"map", "npc", "unique-monster"}


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise AuthoringError(f"Cannot read JSON {path}: {exc}") from exc


def _string(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _integer(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _enum(value: Any, choices: set[str]) -> bool:
    return isinstance(value, str) and value in choices


def _issue(target: list[dict], code: str, path: str, detail: str, **extra: Any) -> None:
    target.append({"code": code, "path": path, "detail": detail, **extra})


def _refs(
    value: Any, blocks: dict, path: str, errors: list[dict],
    pending: list[dict], *, required: bool = False,
) -> list[str]:
    if not isinstance(value, list):
        _issue(errors, "refs_type", path, "References must be a list.")
        return []
    if required and not value:
        _issue(pending, "source_refs_missing", path, "Add this record's original-source evidence.")
    texts = []
    for index, ref in enumerate(value):
        ref_path = f"{path}[{index}]"
        if not isinstance(ref, dict) or not _string(ref.get("block_id")):
            _issue(errors, "ref_shape", ref_path, "A reference needs an exact block_id.")
            continue
        block_id = ref["block_id"]
        if block_id not in blocks:
            _issue(errors, "unknown_block", ref_path, "Source block does not exist.", id=block_id)
            continue
        text = blocks[block_id]["text"]
        start, end = ref.get("start", 0), ref.get("end", len(text))
        if not (_integer(start) and _integer(end) and 0 <= start <= end <= len(text)):
            _issue(errors, "ref_range", ref_path, "Require Unicode offsets 0 <= start <= end <= block length.", id=block_id)
            continue
        if "bbox" in ref:
            _bbox(ref["bbox"], ref_path + ".bbox", errors)
        texts.append(text[start:end])
    return texts


def _bbox(value: Any, path: str, errors: list[dict]) -> None:
    valid = (
        isinstance(value, list) and len(value) == 4
        and all(isinstance(number, (int, float)) and not isinstance(number, bool) and math.isfinite(number) for number in value)
    )
    if valid:
        valid = 0 <= value[0] < value[2] and 0 <= value[1] < value[3]
    if not valid:
        _issue(errors, "bbox_range", path, "Use [x0,y0,x1,y1] PDF points with positive width and height.")


def _ids(value: Any, path: str, errors: list[dict]) -> list[str]:
    if not isinstance(value, list) or any(not _string(item) for item in value):
        _issue(errors, "ids_type", path, "Use a list of exact, nonempty string IDs.")
        return []
    if len(value) != len(set(value)):
        _issue(errors, "duplicate_reference", path, "The same exact ID occurs more than once.")
    return value


def _targets(value: Any, known: set[str], path: str, errors: list[dict]) -> list[str]:
    result = _ids(value, path, errors)
    for record_id in result:
        if record_id not in known:
            _issue(errors, "unknown_id", path, "Referenced ID does not exist in the required record type.", id=record_id)
    return result


def _draft_paths(materials_paths: Any) -> list[Path]:
    if isinstance(materials_paths, (str, Path)):
        materials_paths = [materials_paths]
    try:
        candidates = list(materials_paths)
    except TypeError as exc:
        raise AuthoringError("materials_paths must be a path or a list of paths.") from exc
    paths = []
    for candidate in candidates:
        path = Path(candidate).expanduser().resolve()
        if path.is_dir():
            paths.extend(sorted(path.glob("*.json"), key=lambda item: item.name))
        elif path.is_file():
            paths.append(path)
        else:
            raise AuthoringError(f"Materials path does not exist: {path}")
    paths = sorted(paths, key=lambda item: (item.name, str(item)))
    if not paths:
        raise AuthoringError("No chapter JSON files were supplied.")
    if len(paths) != len(set(paths)):
        raise AuthoringError("The same chapter JSON file was supplied more than once.")
    return paths


def _merge(project: Any, materials_paths: Any) -> tuple[dict, list[dict]]:
    module_id = load_project(project)["module_id"]
    merged: dict[str, Any] = {"schema": SCHEMA, "module_id": module_id, "chapters": []}
    merged.update({name: [] for name in LIST_FIELDS})
    errors: list[dict] = []
    chapters: set[str] = set()
    pack: dict = {}
    pack_owners: dict = {}
    conflicts: dict = {}
    for path in _draft_paths(materials_paths):
        draft = _read_json(path)
        if not isinstance(draft, dict):
            _issue(errors, "chapter_type", str(path), "A chapter draft must be a JSON object.")
            continue
        if draft.get("schema") != SCHEMA:
            _issue(errors, "chapter_schema", str(path), f"Expected schema {SCHEMA}.")
        if draft.get("module_id") != module_id:
            _issue(errors, "module_conflict", str(path), "Chapter module_id differs from project.json.")
        chapter_id = draft.get("chapter_id")
        if not _string(chapter_id):
            _issue(errors, "chapter_id_missing", str(path), "Each chapter needs a nonempty chapter_id.")
        elif chapter_id in chapters:
            _issue(errors, "chapter_duplicate", str(path), "chapter_id is already present.", id=chapter_id)
        else:
            chapters.add(chapter_id)
        counts = {}
        for name in LIST_FIELDS:
            rows = draft.get(name)
            if not isinstance(rows, list):
                _issue(errors, "chapter_list_missing", f"{path}:{name}", "Include this list explicitly; use [] while it is pending.")
                continue
            merged[name].extend(rows)
            counts[name] = len(rows)
        merged["chapters"].append({"chapter_id": chapter_id, "path": str(path), "counts": counts})
        if "pack" not in draft:
            continue
        if not isinstance(draft["pack"], dict):
            _issue(errors, "pack_type", str(path) + ":pack", "pack must be an explicit five-file mapping object.")
            continue
        for name, value in draft["pack"].items():
            entry = {"chapter_id": chapter_id, "value": value}
            if name in conflicts:
                conflicts[name].append(entry)
            elif name in pack and value != pack[name]:
                conflicts[name] = [pack_owners[name], entry]
                pack.pop(name)
            elif name not in pack:
                pack[name] = value
                pack_owners[name] = entry
    if pack:
        merged["pack"] = pack
    if conflicts:
        merged["pack_conflicts"] = [
            {"field": name, "reason": "conflicting_chapter_mappings", "candidates": entries}
            for name, entries in conflicts.items()
        ]
    return merged, errors


def _table(materials: dict, name: str, errors: list[dict]) -> tuple[list[dict], dict[str, dict]]:
    rows = materials.get(name)
    if not isinstance(rows, list):
        _issue(errors, "materials_list_missing", name, "This materials list is required.")
        return [], {}
    result, index = [], {}
    key = "unit_id" if name == "visibility" else "inventory_id" if name == "coverage" else "id"
    for position, row in enumerate(rows):
        path = f"{name}[{position}]"
        if not isinstance(row, dict) or not _string(row.get(key)):
            _issue(errors, "record_id_missing", path, f"A record needs a nonempty {key}.")
            continue
        record_id = row[key]
        if record_id in index:
            _issue(errors, "duplicate_id", path, "An exact ID occurs twice in this record type.", id=record_id)
            continue
        index[record_id] = row
        result.append(row)
    return result, index


def _correct(raw_text: str, value: Any, path: str, errors: list[dict]) -> str:
    if not isinstance(value, list):
        _issue(errors, "corrections_type", path, "Corrections must be a list.")
        return raw_text
    corrections = []
    for index, correction in enumerate(value):
        item_path = f"{path}[{index}]"
        if not isinstance(correction, dict):
            _issue(errors, "correction_shape", item_path, "A correction needs start/end/old/new/reason.")
            continue
        start, end = correction.get("start"), correction.get("end")
        if not (_integer(start) and _integer(end) and 0 <= start <= end <= len(raw_text)):
            _issue(errors, "correction_range", item_path, "Correction offsets address the original joined reference text.")
            continue
        if not isinstance(correction.get("old"), str) or not isinstance(correction.get("new"), str) or not _string(correction.get("reason")):
            _issue(errors, "correction_evidence", item_path, "State literal old text, literal new text and a nonempty reason.")
            continue
        if raw_text[start:end] != correction["old"]:
            _issue(errors, "correction_old_mismatch", item_path, "old does not match the original joined source range.")
            continue
        corrections.append(correction)
    corrections.sort(key=lambda item: (item["start"], item["end"]))
    previous = None
    for correction in corrections:
        if previous and (
            correction["start"] < previous["end"]
            or correction["start"] == previous["start"]
        ):
            _issue(errors, "correction_overlap", path, "Correction ranges must not overlap or share an insertion position.")
        previous = correction
    result = raw_text
    for correction in reversed(corrections):
        result = result[:correction["start"]] + correction["new"] + result[correction["end"]:]
    return result


def _compile(project: Any, materials: dict, initial_errors: Iterable[dict] = ()) -> dict:
    metadata, blocks = load_project(project), load_blocks(project)
    errors, warnings, pending = list(initial_errors), [], []
    if materials.get("schema") != SCHEMA or materials.get("module_id") != metadata["module_id"]:
        _issue(errors, "materials_identity", "materials", "Materials schema/module_id must match this project.")
    tables, indexes = {}, {}
    for name in LIST_FIELDS:
        tables[name], indexes[name] = _table(materials, name, errors)
    units: dict[str, dict] = {}
    for block_id, block in blocks.items():
        if not isinstance(block.get("text"), str):
            _issue(errors, "raw_text_missing", f"blocks.{block_id}", "Raw source block text is unavailable.")
            continue
        units[block_id] = {
            "id": block_id, "title": block_id, "kind": "raw", "refs": [{"block_id": block_id}],
            "text": block["text"], "source_chars": len(block["text"]), "chars": len(block["text"]),
            "corrections": [], "source_id": block.get("source_id"), "page": block.get("page"),
            "raw_path": block.get("path"), "proof": "raw_preserved_not_semantic_review",
            "source_metadata": {key: value for key, value in block.items() if key != "text"},
            "pending": ["semantic_organization", "visibility_review"],
        }
        if not block["text"].strip():
            units[block_id]["pending"].append("original_page_reading")
            _issue(pending, "raw_page_needs_view", f"units.{block_id}", "Empty text is retained; inspect the original page/image.", id=block_id)
    for row in tables["units"]:
        unit_id, path = row["id"], f"units.{row['id']}"
        if unit_id in blocks:
            _issue(errors, "raw_id_reserved", path, "Raw block IDs are reserved for unchanged base units.", id=unit_id)
            continue
        if "text" in row:
            _issue(errors, "canonical_text_override", path, "Supply source refs and explicit corrections; canonical text is derived by the tool.")
        if not _string(row.get("title")):
            _issue(errors, "unit_title_missing", path, "A semantic unit needs a title.")
        refs = row.get("refs")
        parts = _refs(refs, blocks, path + ".refs", errors, pending, required=True)
        if isinstance(refs, list) and not refs:
            _issue(errors, "unit_refs_empty", path, "A canonical semantic unit requires at least one original-source reference.")
        source_text = "\n".join(parts)
        corrections = row.get("corrections", [])
        text = _correct(source_text, corrections, path + ".corrections", errors)
        units[unit_id] = {
            "id": unit_id, "title": row.get("title"), "kind": "semantic", "refs": refs,
            "text": text, "chars": len(text), "source_chars": len(source_text),
            "corrections": corrections, "proof": "source_derived_review_pending",
            "pending": ["source_review", "visibility_adoption"],
        }
        if corrections:
            _issue(pending, "corrections_unreviewed", path, "Explicit source corrections still need independent original-page review.", id=unit_id)
    unit_ids, entity_ids = set(units), set(indexes["entities"])
    for name in ("entities", "relations", "mechanisms", "narrative", "knowledge", "co_read_groups", "decisions"):
        for row in tables[name]:
            _refs(row.get("source_refs"), blocks, f"{name}.{row['id']}.source_refs", errors, pending, required=True)
    for row in tables["entities"]:
        path = f"entities.{row['id']}"
        if not _enum(row.get("kind"), ENTITY_KINDS) or not _string(row.get("label")):
            _issue(errors, "entity_shape", path, "Use a declared entity kind and a nonempty label.")
        _ids(row.get("aliases"), path + ".aliases", errors)
        _targets(row.get("unit_ids"), unit_ids, path + ".unit_ids", errors)
        _targets(row.get("depends_on"), entity_ids, path + ".depends_on", errors)
        if not isinstance(row.get("data"), dict):
            _issue(errors, "entity_data", path + ".data", "Entity data must be an object; {} means not yet filled.")
        if not row.get("unit_ids"):
            _issue(pending, "entity_units_missing", path, "Assign source-derived units for entity previews.", id=row["id"])
    for row in tables["relations"]:
        path = f"relations.{row['id']}"
        _targets([row.get("from_id")], entity_ids, path + ".from_id", errors)
        _targets([row.get("to_id")], entity_ids, path + ".to_id", errors)
        if not _string(row.get("kind")) or not isinstance(row.get("note"), str):
            _issue(errors, "relation_shape", path, "A relation needs a kind and a note (which may be empty).")
    for row in tables["mechanisms"]:
        path = f"mechanisms.{row['id']}"
        _targets(row.get("entity_ids"), entity_ids, path + ".entity_ids", errors)
        fields = row.get("fields")
        if not isinstance(fields, dict):
            _issue(errors, "mechanism_fields", path, "fields must map mechanical field names to evidence objects.")
            fields = {}
        for name in MECHANISM_FIELDS:
            if name not in fields:
                _issue(pending, "mechanism_field_missing", path + ".fields." + name, "Record a supported value, an open item, or null with an inapplicability note.", id=row["id"])
        for name, field in fields.items():
            field_path = path + ".fields." + name
            if not isinstance(field, dict) or "value" not in field or not _enum(field.get("origin"), {"source", "authored", "inferred", "open"}):
                _issue(errors, "mechanism_field_shape", field_path, "Each field needs value and origin=source|authored|inferred|open.")
                continue
            _refs(field.get("refs"), blocks, field_path + ".refs", errors, pending, required=field["origin"] == "source")
            if field["value"] is None and not _string(field.get("note")):
                _issue(errors, "mechanism_null_note", field_path, "A null value needs a note explaining inapplicability or the unresolved question.")
            if field["origin"] in {"inferred", "open"}:
                _issue(pending, "mechanism_field_review", field_path, "This inferred/open field is not an adopted source fact.", id=row["id"])
        consumer = row.get("consumer")
        if not isinstance(consumer, dict) or not _enum(consumer.get("status"), CONSUMER_STATUSES):
            _issue(errors, "consumer_shape", path + ".consumer", "Supply an explicit supported consumer status.")
            continue
        if not _string(consumer.get("note")) or "verification" not in consumer:
            _issue(errors, "consumer_evidence", path + ".consumer", "Consumer needs a note and its verification scope/status.")
        if consumer["status"] == "automatic" and (not _string(consumer.get("path")) or not consumer.get("verification")):
            _issue(errors, "automatic_consumer_evidence", path + ".consumer", "An automatic claim needs the real entry path and nonempty verification scope.")
        if consumer["status"] != "reference_only":
            _issue(pending, "runtime_consumer_not_executed", path + ".consumer", "Authoring structure does not verify actual gameplay execution.", id=row["id"], consumer_status=consumer["status"])
    for row in tables["narrative"]:
        path = f"narrative.{row['id']}"
        _targets(row.get("entity_ids"), entity_ids, path + ".entity_ids", errors)
        _targets(row.get("depends_on"), entity_ids, path + ".depends_on", errors)
        if not _string(row.get("kind")) or not _string(row.get("summary")):
            _issue(errors, "narrative_shape", path, "Narrative needs a kind and a derived summary; summary is never canonical prose.")
    facts = set()
    for row in tables["knowledge"]:
        path = f"knowledge.{row['id']}"
        _targets(row.get("unit_ids"), unit_ids, path + ".unit_ids", errors)
        if not _string(row.get("condition")):
            _issue(errors, "knowledge_condition", path + ".condition", "Keep the acquisition condition as nonempty natural-language text.")
        if not _string(row.get("fact_id")):
            _issue(errors, "knowledge_fact", path + ".fact_id", "Supply an exact fact ID.")
        else:
            facts.add(row["fact_id"])
        recipients = _ids(row.get("recipients"), path + ".recipients", errors)
        if not recipients:
            _issue(pending, "knowledge_recipients_missing", path, "State the shared/public or exact personal recipients.", id=row["id"])
        producer = row.get("producer")
        if not isinstance(producer, dict) or not _enum(producer.get("status"), {"existing", "manual", "pending", "none"}) or not _string(producer.get("note")):
            _issue(errors, "knowledge_producer", path + ".producer", "Producer needs existing|manual|pending|none and a nonempty note.")
        elif producer["status"] == "existing" and not _string(producer.get("path")):
            _issue(errors, "knowledge_producer_path", path + ".producer", "An existing producer claim needs its actual entry path.")
        elif producer["status"] in {"manual", "pending", "none"}:
            _issue(pending, "knowledge_producer_pending", path + ".producer", "This acquisition is manual or has no connected producer.", id=row["id"])
    for row in tables["visibility"]:
        unit_id, path = row["unit_id"], f"visibility.{row['unit_id']}"
        if unit_id not in units:
            _issue(errors, "visibility_unknown_unit", path, "Visibility references an unknown unit.", id=unit_id)
            continue
        if not _enum(row.get("default"), {"public", "gm"}):
            _issue(errors, "visibility_default", path, "default must be public or gm.")
        segments = row.get("segments")
        if not isinstance(segments, list):
            _issue(errors, "visibility_segments", path, "Include segments explicitly; [] uses default for the whole unit.")
            continue
        spans = []
        for index, segment in enumerate(segments):
            segment_path = f"{path}.segments[{index}]"
            if not isinstance(segment, dict):
                _issue(errors, "visibility_segment_shape", segment_path, "A segment must be an object.")
                continue
            start, end = segment.get("start"), segment.get("end")
            if not (_integer(start) and _integer(end) and 0 <= start < end <= units[unit_id]["chars"]):
                _issue(errors, "visibility_range", segment_path, "Use nonempty Unicode ranges in the final canonical unit text.")
                continue
            spans.append((start, end))
            if not _enum(segment.get("audience"), {"public", "gm", "character"}):
                _issue(errors, "visibility_audience", segment_path, "audience must be public, gm or character.")
            if segment.get("audience") == "character" and not _string(segment.get("character_id")):
                _issue(errors, "visibility_character", segment_path, "Personal content needs the exact character ID.")
            if "gate_fact" in segment:
                if not _string(segment["gate_fact"]):
                    _issue(errors, "visibility_fact", segment_path, "gate_fact must be an exact nonempty fact ID.")
                elif segment["gate_fact"] not in facts:
                    _issue(pending, "gate_producer_missing", segment_path, "No knowledge record defines this exact fact's acquisition/producer.", id=segment["gate_fact"])
        spans.sort()
        if any(current[0] < previous[1] for previous, current in zip(spans, spans[1:])):
            _issue(errors, "visibility_overlap", path, "Visibility segment ranges must not overlap.")
    unprofiled = [unit_id for unit_id in units if unit_id not in indexes["visibility"]]
    semantic_unprofiled = [unit_id for unit_id in unprofiled if units[unit_id]["kind"] == "semantic"]
    if unprofiled:
        _issue(pending, "visibility_unsplit", "visibility", "Unprofiled units remain GM-only and are not an adopted split.", unit_ids=unprofiled, semantic_unit_ids=semantic_unprofiled)
    for row in tables["co_read_groups"]:
        path = f"co_read_groups.{row['id']}"
        ids = _targets(row.get("unit_ids"), unit_ids, path + ".unit_ids", errors)
        if not _string(row.get("reason")):
            _issue(errors, "co_read_shape", path, "A co-read group needs an explicit reason.")
        if not ids:
            _issue(pending, "co_read_units_missing", path, "Assign the required source-derived units to this group.", id=row["id"])
    for row in tables["coverage"]:
        path = f"coverage.{row['inventory_id']}"
        ids = _targets(row.get("unit_ids"), unit_ids, path + ".unit_ids", errors)
        if not _enum(row.get("status"), {"represented", "reference_only", "unresolved"}) or not _string(row.get("note")):
            _issue(errors, "coverage_shape", path, "Coverage needs represented|reference_only|unresolved and a nonempty note.")
        if row.get("status") == "represented" and (not ids or all(units.get(unit_id, {}).get("kind") == "raw" for unit_id in ids)):
            _issue(pending, "raw_is_not_semantic_coverage", path, "Base raw pages alone cannot establish represented semantic coverage.", id=row["inventory_id"])
        if row.get("status") == "unresolved":
            _issue(pending, "coverage_unresolved", path, "This inventory entry remains unresolved.", id=row["inventory_id"])
    sources = {row["id"]: row for row in metadata["sources"]}
    for row in tables["assets"]:
        path = f"assets.{row['id']}"
        if not _enum(row.get("kind"), ASSET_KINDS):
            _issue(errors, "asset_kind", path, "Asset kind must be map, npc or unique-monster.")
            continue
        if not metadata["asset_options"].get(row["kind"], False):
            _issue(warnings, "asset_not_selected", path, "This optional request is retained but is outside the selected export/review scope.", id=row["id"], kind=row["kind"])
            continue
        source = sources.get(row.get("source_id")) if isinstance(row.get("source_id"), str) else None
        page = row.get("page")
        if not source or not _integer(page) or not 1 <= page <= source.get("page_count", 0):
            _issue(errors, "asset_source_page", path, "Asset needs an existing source and a valid 1-based physical page.")
        if "bbox" in row:
            _bbox(row["bbox"], path + ".bbox", errors)
        if "xref" in row and (not _integer(row["xref"]) or row["xref"] <= 0):
            _issue(errors, "asset_xref", path, "xref must be a positive PDF object number.")
        _targets(row.get("entity_ids"), entity_ids, path + ".entity_ids", errors)
        if not isinstance(row.get("visibility"), (str, dict)) or not row.get("visibility"):
            _issue(errors, "asset_visibility", path, "Keep the explicit asset display/visibility identity.")
    for row in tables["decisions"]:
        if not _string(row.get("status")) or not _string(row.get("note")):
            _issue(errors, "decision_shape", f"decisions.{row['id']}", "A decision needs an explicit status and note.")
    for conflict in materials.get("pack_conflicts", []):
        _issue(pending, "pack_mapping_conflict", "pack", "Conflicting chapter mappings need an explicit author choice before packaging.", field=conflict.get("field"))
    if not tables["units"]:
        _issue(pending, "semantic_materials_empty", "units", "Only original raw units exist; semantic authoring has not been completed.")
    for name in LIST_FIELDS:
        if name == "assets" and not any(metadata["asset_options"].values()):
            continue
        if not tables[name]:
            _issue(pending, "materials_list_empty", name, "This empty list remains pending until source review establishes its scope or inapplicability.")
    counts = {name: len(rows) for name, rows in tables.items()}
    counts.update({"raw_units": len(blocks), "semantic_units": len(tables["units"]), "canonical_units": len(units), "chapters": len(materials.get("chapters", []))})
    report = {"ok": not errors, "errors": errors, "warnings": warnings, "counts": counts, "pending": pending}
    return {"report": report, "units": units, "indexes": indexes, "tables": tables}


def _assemble_v1(project: Any, materials_paths: Any) -> dict:
    """Merge explicit chapter drafts and write source-derived private candidates.

    Structural rejection writes review/structure.json and preserves the last
    successful materials/indexes. Input/read errors raise AuthoringError.
    """
    load_project(project)
    materials, merge_errors = _merge(project, materials_paths)
    compiled = _compile(project, materials, merge_errors)
    report = compiled["report"]
    report.update({"schema": "module-author-structure/1", "module_id": materials["module_id"], "assembly_state": "accepted_candidate" if report["ok"] else "rejected", "production_connected": False})
    if not report["ok"]:
        report["previous_materials_retained"] = project_path(project, "records/materials.json").is_file()
        write_json(project_path(project, "review/structure.json"), report)
        return {**report, "status": "invalid_materials", "output": {"structure": "review/structure.json"}, "next_actions": ["Correct the reported draft records and assemble again; prior successful candidates remain unchanged."]}
    rows = []
    for index, unit in enumerate(compiled["units"].values(), 1):
        relative = f"canonical-units/u{index:06d}.md"
        write_text(project_path(project, relative), unit["text"])
        rows.append({**{key: value for key, value in unit.items() if key != "text"}, "path": relative})
    write_json(project_path(project, "records/units.json"), {"schema": "module-author-units/1", "module_id": materials["module_id"], "units": rows})
    write_json(project_path(project, "records/entity-index.json"), {"schema": "module-author-entities/1", "module_id": materials["module_id"], "entities": materials["entities"]})
    write_json(project_path(project, "records/visibility.json"), {"schema": "module-author-visibility/1", "module_id": materials["module_id"], "profiles": materials["visibility"], "unprofiled": [row["id"] for row in rows if row["id"] not in compiled["indexes"]["visibility"]], "adoption": "pending"})
    write_json(project_path(project, "records/materials.json"), materials)
    write_json(project_path(project, "review/structure.json"), report)
    return {**report, "status": "materials_candidate", "output": {"materials": "records/materials.json", "units": "records/units.json", "entities": "records/entity-index.json", "visibility": "records/visibility.json", "canonical": "canonical-units/", "structure": "review/structure.json"}, "next_actions": ["Review source ranges/corrections and visibility against original pages.", "Run the independent inventory and source-based cases; candidate structure is not semantic or gameplay acceptance."]}


def _load_units_v1(project: Any) -> dict[str, dict]:
    """Load canonical bodies verbatim; files have no implicit frontmatter."""
    metadata = load_project(project)
    path = project_path(project, "records/units.json")
    document = _read_json(path)
    if not isinstance(document, dict) or document.get("schema") != "module-author-units/1" or document.get("module_id") != metadata["module_id"]:
        raise AuthoringError("records/units.json has a mismatched schema or module_id.")
    rows = document.get("units")
    if not isinstance(rows, list):
        raise AuthoringError("records/units.json needs a units list.")
    result = {}
    for row in rows:
        if not isinstance(row, dict) or not _string(row.get("id")) or not _string(row.get("path")):
            raise AuthoringError("A unit record needs an exact id and a canonical path.")
        if row["id"] in result:
            raise AuthoringError(f"Duplicate canonical unit ID: {row['id']}")
        try:
            with project_path(project, row["path"]).open("r", encoding="utf-8", newline="") as stream:
                text = stream.read()
        except (OSError, UnicodeError) as exc:
            raise AuthoringError(f"Cannot read canonical unit {row['id']}: {exc}") from exc
        result[row["id"]] = {**row, "text": text}
    return result


def _loaded_state(project: Any) -> tuple[dict, dict, dict]:
    materials = _read_json(project_path(project, "records/materials.json"))
    if not isinstance(materials, dict):
        raise AuthoringError("records/materials.json must be a materials object.")
    compiled = _compile(project, materials)
    units = load_units(project)
    errors = compiled["report"]["errors"]
    expected = compiled["units"]
    for unit_id in expected.keys() - units.keys():
        _issue(errors, "canonical_missing", "units", "Expected source-derived canonical unit is missing.", id=unit_id)
    for unit_id in units.keys() - expected.keys():
        _issue(errors, "canonical_unexpected", "units", "Canonical unit has no current source-derived record.", id=unit_id)
    for unit_id in expected.keys() & units.keys():
        actual, wanted = units[unit_id], expected[unit_id]
        if actual["text"] != wanted["text"] or actual.get("refs") != wanted["refs"] or actual.get("kind") != wanted["kind"] or actual.get("corrections", []) != wanted["corrections"]:
            _issue(errors, "canonical_source_mismatch", f"units.{unit_id}", "Canonical body/identity differs from its source refs and explicit corrections; reassemble the candidate.", id=unit_id)
    structure_path = project_path(project, "review/structure.json")
    if structure_path.is_file():
        structure = _read_json(structure_path)
        if isinstance(structure, dict) and structure.get("assembly_state") == "rejected":
            _issue(errors, "latest_assembly_rejected", "review/structure.json", "The latest assembly was rejected; retained older candidates are not a new valid result.")
    compiled["report"]["ok"] = not errors
    return materials, compiled, units


def _validate_materials_v1(project: Any) -> dict:
    """Check candidate structure and source derivation without claiming review."""
    load_project(project)
    if not project_path(project, "records/materials.json").is_file():
        return {"ok": False, "errors": [{"code": "materials_not_assembled", "path": "records/materials.json", "detail": "Assemble chapter drafts first."}], "warnings": [], "counts": {}, "pending": [{"code": "semantic_materials_pending", "path": "materials", "detail": "Source ingestion alone is not semantic authoring."}], "production_connected": False}
    _, compiled, _ = _loaded_state(project)
    return {**compiled["report"], "production_connected": False, "source_review": "pending", "visibility_adoption": "pending"}


def _request_ids(value: Any, name: str) -> list[str]:
    if isinstance(value, str):
        raise AuthoringError(f"{name} must be a list/tuple of exact IDs, not a string.")
    try:
        ids = list(value)
    except TypeError as exc:
        raise AuthoringError(f"{name} must be a list/tuple of exact IDs.") from exc
    if any(not _string(item) for item in ids):
        raise AuthoringError(f"{name} contains a non-string or empty ID.")
    return list(dict.fromkeys(ids))


def _known_facts(facts: Any, view: str, character_id: Any) -> set[str]:
    if facts is None:
        facts = {"shared": [], "by_character": {}}
    if not isinstance(facts, dict) or not isinstance(facts.get("shared", []), list) or not isinstance(facts.get("by_character", {}), dict):
        raise AuthoringError("facts must be {shared:[],by_character:{exact_character_id:[]}}.")
    known = set(_request_ids(facts.get("shared", []), "facts.shared"))
    for who, ids in facts.get("by_character", {}).items():
        if not _string(who):
            raise AuthoringError("facts.by_character keys must be exact nonempty character IDs.")
        if not isinstance(ids, list):
            raise AuthoringError(f"facts.by_character.{who} must be a list of exact fact IDs.")
        character_facts = _request_ids(ids, f"facts.by_character.{who}")
        if view == "character" and who == character_id:
            known.update(character_facts)
    return known


def _project_unit(unit: dict, profile: dict | None, view: str, character_id: Any, facts: set[str]) -> dict:
    text = unit["text"]
    if view == "gm":
        return {"id": unit["id"], "text": text, "ranges": [{"start": 0, "end": len(text), "output_start": 0, "output_end": len(text)}] if text else [], "withheld": [], "refs": unit["refs"], "kind": unit["kind"], "profile_status": "candidate" if profile else "unprofiled_gm_default"}
    parts, cursor = [], 0
    default = profile["default"] if profile else "gm"
    for segment in sorted(profile.get("segments", []) if profile else [], key=lambda item: item["start"]):
        if cursor < segment["start"]:
            parts.append({"start": cursor, "end": segment["start"], "audience": default})
        parts.append(segment)
        cursor = segment["end"]
    if cursor < len(text):
        parts.append({"start": cursor, "end": len(text), "audience": default})
    visible, withheld, pieces, offset, previous_visible_end = [], [], [], 0, None
    for part in parts:
        reason = None
        if profile is None:
            reason = "unprofiled_gm_default"
        elif part["audience"] == "gm":
            reason = "gm_only"
        elif part["audience"] == "character" and (view != "character" or part["character_id"] != character_id):
            reason = "other_character"
        elif part.get("gate_fact") and part["gate_fact"] not in facts:
            reason = "fact_not_known"
        if reason:
            withheld.append({"start": part["start"], "end": part["end"], "reason": reason})
            continue
        piece = text[part["start"]:part["end"]]
        separator = "\n" if previous_visible_end is not None and previous_visible_end != part["start"] else ""
        if separator:
            offset += 1
        visible.append({"start": part["start"], "end": part["end"], "output_start": offset, "output_end": offset + len(piece)})
        pieces.append(separator + piece)
        offset += len(piece)
        previous_visible_end = part["end"]
    return {"id": unit["id"], "text": "".join(pieces), "ranges": visible, "withheld": withheld, "refs": unit["refs"], "kind": unit["kind"], "profile_status": "candidate" if profile else "unprofiled_gm_default"}


def _preview_v1(
    project: Any, *, entity_ids: Iterable[str] = (), unit_ids: Iterable[str] = (),
    view: str = "public", character_id: str | None = None,
    facts: dict | None = None, max_chars: int = 60000,
) -> dict:
    """Preview exact IDs, explicit dependencies and indivisible co-read groups."""
    if not _enum(view, {"public", "gm", "character"}):
        raise AuthoringError("view must be public, gm or character.")
    if view == "character" and not _string(character_id):
        raise AuthoringError("character view requires an exact character_id.")
    if not _integer(max_chars) or max_chars < 0:
        raise AuthoringError("max_chars must be a nonnegative integer.")
    requested_entities = _request_ids(entity_ids, "entity_ids")
    requested_units = _request_ids(unit_ids, "unit_ids")
    known = _known_facts(facts, view, character_id)
    materials, compiled, units = _loaded_state(project)
    if not compiled["report"]["ok"]:
        raise AuthoringError("Materials are not structurally valid: " + json.dumps(compiled["report"]["errors"], ensure_ascii=False))
    base = {"schema": "module-author-preview/1", "ok": True, "view": view, "character_id": character_id if view == "character" else None, "identity": "author_preview", "facts_status": "supplied_for_preview_not_gameplay_evidence", "production_connected": False, "units": [], "missing": [], "excluded": [], "source_review": "pending", "visibility_adoption": "pending"}
    entities = compiled["indexes"]["entities"]
    if not requested_entities and not requested_units:
        return {**base, "status": "no_selection", "detail": "Select exact entity IDs or unit IDs; an empty selection does not expose the whole book.", "coverage": {"selected_units": 0, **compiled["report"]["counts"]}, "navigation": {"materials": "records/materials.json", "unit_index": "records/units.json", "entity_index": "records/entity-index.json", "entities": [{"id": row["id"], "kind": row["kind"], "label": row["label"]} for row in entities.values()]}}
    selected, selected_set, visited = [], set(), set()
    queue = deque(requested_entities)

    def select(unit_id: str) -> None:
        if unit_id not in selected_set:
            selected.append(unit_id)
            selected_set.add(unit_id)

    for unit_id in requested_units:
        if unit_id not in units:
            base["missing"].append({"id": unit_id, "kind": "unit", "reason": "unknown_unit", "unit_ids": [unit_id]})
        else:
            select(unit_id)
    while queue:
        entity_id = queue.popleft()
        if entity_id in visited:
            continue
        visited.add(entity_id)
        entity = entities.get(entity_id)
        if entity is None:
            base["missing"].append({"id": entity_id, "kind": "entity", "reason": "unknown_entity", "unit_ids": []})
            continue
        if not entity["unit_ids"]:
            base["missing"].append({"id": entity_id, "kind": "entity", "reason": "entity_has_no_units", "unit_ids": []})
        for unit_id in entity["unit_ids"]:
            select(unit_id)
        queue.extend(entity["depends_on"])
        for narrative in materials["narrative"]:
            if entity_id in narrative["entity_ids"]:
                queue.extend(narrative["depends_on"])
    groups_by_unit: dict[str, list[dict]] = {}
    for group in materials["co_read_groups"]:
        for unit_id in group["unit_ids"]:
            groups_by_unit.setdefault(unit_id, []).append(group)
    queue = deque(selected)
    while queue:
        unit_id = queue.popleft()
        for group in groups_by_unit.get(unit_id, []):
            for related in group["unit_ids"]:
                if related not in selected_set:
                    select(related)
                    queue.append(related)
    profiles, handled, used = compiled["indexes"]["visibility"], set(), 0
    for unit_id in selected:
        if unit_id in handled:
            continue
        component, group_ids, group_seen = [], [], set()
        queue = deque([unit_id])
        component_seen = {unit_id}
        while queue:
            current = queue.popleft()
            component.append(current)
            for group in groups_by_unit.get(current, []):
                if group["id"] not in group_seen:
                    group_seen.add(group["id"])
                    group_ids.append(group["id"])
                for related in group["unit_ids"]:
                    if related not in component_seen:
                        component_seen.add(related)
                        queue.append(related)
        handled.update(component)
        projected = [_project_unit(units[item], profiles.get(item), view, character_id, known) for item in component]
        needed = sum(len(row["text"]) for row in projected)
        if needed > max_chars - used:
            base["missing"].append({"id": group_ids[0] if group_ids else unit_id, "kind": "co_read_group" if group_ids else "unit", "reason": "budget", "unit_ids": component, "group_ids": group_ids, "needed_chars": needed, "remaining_chars": max_chars - used})
            continue
        for row in projected:
            if not row["ranges"] and units[row["id"]]["text"]:
                base["excluded"].append({"id": row["id"], "reason": "no_visible_content", "unit_ids": [row["id"]], "withheld": row["withheld"], "profile_status": row["profile_status"]})
            else:
                base["units"].append(row)
        used += needed
    base["status"] = "author_preview_with_missing" if base["missing"] else "author_preview"
    base["coverage"] = {"requested_entities": requested_entities, "requested_units": requested_units, "resolved_entities": [entity_id for entity_id in entities if entity_id in visited], "selected_unit_ids": selected, "returned_unit_ids": [row["id"] for row in base["units"]], "returned_raw_units": sum(row["kind"] == "raw" for row in base["units"]), "returned_semantic_units": sum(row["kind"] == "semantic" for row in base["units"]), "chars": used, "max_chars": max_chars, "visibility_pending": [unit_id for unit_id in selected if unit_id not in profiles], "author_inventory": [row for row in materials["coverage"] if selected_set.intersection(row["unit_ids"])], "semantic_review": "pending"}
    return base


def _detect_version(project: Any, version: int | None = None) -> int:
    """Read the candidate's declared material version; default to current v2."""
    if version not in (None, 1, 2):
        raise AuthoringError("version must be 1 or 2.")
    materials_path = project_path(project, "records/materials.json")
    inputs_path = project_path(project, "records/authoring-inputs.json")
    materials = _read_json(materials_path) if materials_path.is_file() else None
    inputs = _read_json(inputs_path) if inputs_path.is_file() else None
    detected = None
    if isinstance(materials, dict):
        if materials.get("schema") == SCHEMA:
            detected = 1
        elif (materials.get("schema") == v2.ASSEMBLED_SCHEMA
              or materials.get("materials_schema") == v2.MATERIALS_SCHEMA):
            detected = 2
    if (detected is None and isinstance(inputs, dict)
            and inputs.get("materials_schema") == v2.MATERIALS_SCHEMA):
        detected = 2
    if version is not None:
        if detected is not None and detected != version:
            raise AuthoringError(
                f"This candidate uses material version {detected}, not {version}.")
        return version
    return detected or 2


def assemble(project: Any, materials_paths: Any) -> dict:
    """Assemble either MA/1 chapters or a v2 draft set, detected from the inputs."""
    selectors = [materials_paths] if isinstance(materials_paths, (str, Path)) else list(materials_paths)
    drafts = v2.read_drafts(selectors)
    if v2.draft_version(drafts) == 2:
        return v2.assemble(project, selectors)
    return _assemble_v1(project, selectors)


def preview(
    project: Any, *, entity_ids: Iterable[str] = (), unit_ids: Iterable[str] = (),
    binding_ids: Iterable[str] = (), view: str = "public",
    character_id: str | None = None, facts: dict | None = None,
    max_chars: int = 60000, version: int | None = None,
) -> dict:
    """Preview either MA/1 units or the v2 binding/co-read layer."""
    selected = _detect_version(project, version)
    if selected == 2:
        return v2.preview(
            project, entity_ids=entity_ids, unit_ids=unit_ids,
            binding_ids=binding_ids, view=view, character_id=character_id,
            facts=facts, max_chars=max_chars, version=2,
        )
    if binding_ids:
        raise AuthoringError("binding_ids are only supported for v2 materials.")
    return _preview_v1(
        project, entity_ids=entity_ids, unit_ids=unit_ids, view=view,
        character_id=character_id, facts=facts, max_chars=max_chars,
    )


def load_units(project: Any, version: int | None = None) -> dict[str, dict]:
    selected = _detect_version(project, version)
    return v2.load_units(project) if selected == 2 else _load_units_v1(project)


def validate_materials(project: Any, version: int | None = None) -> dict:
    selected = _detect_version(project, version)
    return v2.validate_materials(project) if selected == 2 else _validate_materials_v1(project)
