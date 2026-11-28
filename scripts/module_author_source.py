"""Local source handling for module-authoring/1 candidates.

The source snapshot and raw text stay inside the explicitly chosen candidate.
PDF text is captured in its existing extraction order, without typographic or
content repairs. Original-page review is separate from optional art exports.
"""
from __future__ import annotations

import json
import math
import os
import re
import shutil
import tempfile
from pathlib import Path


PROJECT_SCHEMA = "module-authoring/1"
ASSET_KINDS = ("map", "npc", "unique-monster")


class AuthoringError(ValueError):
    """An authoring input or candidate cannot support the requested operation."""


def project_path(project, relative) -> Path:
    """Resolve a file path within the explicit candidate directory."""
    root = Path(project).expanduser().resolve()
    candidate = Path(relative).expanduser()
    target = (candidate if candidate.is_absolute() else root / candidate).resolve()
    if target == root or not target.is_relative_to(root):
        raise AuthoringError(f"Path must name a file inside the candidate: {relative}")
    return target


def _write_bytes(path, data: bytes) -> None:
    """Replace a generated file atomically, preserving one previous version."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists() and not target.is_file():
        raise AuthoringError(f"Output is not a file: {target}")
    temporary = None
    backup_temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=target.parent, prefix=f".{target.name}.",
                                         suffix=".tmp", delete=False) as handle:
            temporary = Path(handle.name)
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        if target.exists():
            with tempfile.NamedTemporaryFile(dir=target.parent, prefix=f".{target.name}.",
                                             suffix=".bak.tmp", delete=False) as handle:
                backup_temporary = Path(handle.name)
                with target.open("rb") as previous:
                    shutil.copyfileobj(previous, handle)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(backup_temporary, target.with_name(target.name + ".bak"))
            backup_temporary = None
        os.replace(temporary, target)
        temporary = None
    finally:
        for leftover in (temporary, backup_temporary):
            if leftover is not None:
                leftover.unlink(missing_ok=True)


def write_text(path, text: str) -> None:
    """Write UTF-8 without changing the text's newline characters."""
    if not isinstance(text, str):
        raise AuthoringError("Text output must be a string.")
    _write_bytes(path, text.encode("utf-8"))


def write_json(path, value) -> None:
    """Write UTF-8 JSON atomically, retaining one .bak for an existing file."""
    write_text(path, json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n")


def _read_json(path):
    try:
        return json.loads(Path(path).read_bytes().decode("utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise AuthoringError(f"Cannot read JSON {path}: {exc}") from exc


def _fitz():
    try:
        import fitz
    except ImportError as exc:
        raise AuthoringError(
            "PDF operations require PyMuPDF; use scripts/requirements-source-build.txt."
        ) from exc
    return fitz


def _positive_int(value, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise AuthoringError(f"{label} must be a positive integer.")
    return value


def _asset_options(assets) -> dict:
    if isinstance(assets, str):
        assets = [part.strip() for part in assets.split(",") if part.strip()]
    selected = set(assets or ())
    unknown = selected.difference(ASSET_KINDS)
    if unknown:
        raise AuthoringError(f"Unknown asset categories: {', '.join(sorted(unknown))}")
    return {kind: kind in selected for kind in ASSET_KINDS}


def _quality(text: str, *, pdf: bool) -> dict:
    flags = ["reading_order_unreviewed"] if pdf else []
    if not text.strip():
        flags.append("empty_text_requires_original_review")
    if "\ufffd" in text:
        flags.append("replacement_characters_require_original_review")
    if any((ord(char) < 32 and char not in "\t\n\r\f\v") or ord(char) == 127 for char in text):
        flags.append("control_characters_require_original_review")
    if pdf and text.strip() and all(char.isdecimal() or char.isspace() for char in text):
        flags.append("numeric_only_pdf_requires_original_review")
    needs_review = any(flag != "reading_order_unreviewed" for flag in flags)
    return {
        "status": "needs_review" if needs_review else "extracted",
        "flags": flags,
        "note": (
            "Text layer captured without repairs. Review the original for reading order, "
            "tables, image-only information and glyph accuracy; OCR is not provided."
            if pdf else "UTF-8 decoded without newline, spelling or content changes."
        ),
    }


def _extract_pdf(snapshot: Path, source_id: str, staging: Path) -> tuple[dict, list]:
    fitz = _fitz()
    blocks = []
    with fitz.open(str(snapshot)) as document:
        if document.needs_pass:
            raise AuthoringError("The PDF is password-protected; provide a readable local copy.")
        if len(document) < 1:
            raise AuthoringError("The PDF has no physical pages.")
        outline = [
            {"level": row[0], "title": row[1], "page": row[2]}
            for row in document.get_toc(simple=True)
        ]
        for index in range(len(document)):
            page = document[index]
            text = page.get_text("text", sort=False)
            path = f"raw/{source_id}/p{index + 1:04d}.txt"
            write_text(project_path(staging, path), text)
            text_boxes = [
                [float(value) for value in item[:4]]
                for item in page.get_text("blocks", sort=False) if item[6] == 0
            ]
            blocks.append({
                "id": f"{source_id}.p{index + 1:04d}", "source_id": source_id,
                "page": index + 1, "path": path, "chars": len(text),
                "quality": _quality(text, pdf=True),
                "layout": {
                    "width": float(page.rect.width), "height": float(page.rect.height),
                    "rotation": page.rotation, "text_blocks": len(text_boxes),
                    "text_block_bboxes": text_boxes,
                    "reading_order": "pdf_text_layer_unreviewed",
                    "coordinate_space": "pymupdf_page_points",
                },
            })
        metadata = {
            "kind": "pdf", "page_count": len(document), "pagination": "physical_pages",
            "outline": outline,
            "extractor": {
                "name": "PyMuPDF", "version": getattr(fitz, "VersionBind", "unknown"),
                "text_mode": "get_text('text', sort=False); unmodified",
            },
        }
    return metadata, blocks


def _extract_utf8(snapshot: Path, source_id: str, staging: Path) -> tuple[dict, list]:
    try:
        text = snapshot.read_bytes().decode("utf-8")
    except UnicodeDecodeError as exc:
        raise AuthoringError("The text source must be UTF-8; convert a separate copy first.") from exc
    path = f"raw/{source_id}/p0001.txt"
    write_text(project_path(staging, path), text)
    block = {
        "id": f"{source_id}.p0001", "source_id": source_id, "page": 1,
        "path": path, "chars": len(text), "line_start": 1,
        "line_end": len(text.splitlines()), "quality": _quality(text, pdf=False),
        "layout": {"reading_order": "original_file_order", "pagination": "whole_file"},
    }
    return {
        "kind": "utf8", "format": "markdown" if snapshot.suffix == ".md" else "text",
        "page_count": 1, "pagination": "whole_file", "outline": [], "encoding": "utf-8",
    }, [block]


def ingest(sources, module_id, project, *, title=None, language=None,
           rules_version=None, source_version=None, assets=()) -> dict:
    """Capture explicit PDF/UTF-8 originals in a new, independent candidate."""
    if not isinstance(module_id, str) or not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", module_id):
        raise AuthoringError("module_id must be a lowercase, hyphen-separated slug.")
    options = _asset_options(assets)
    inputs = [sources] if isinstance(sources, (str, Path)) else list(sources)
    if not inputs:
        raise AuthoringError("Provide at least one PDF, .md or .txt source.")
    originals = [Path(path).expanduser().resolve() for path in inputs]
    if len(set(originals)) != len(originals):
        raise AuthoringError("The source list contains the same original more than once.")
    for original in originals:
        if not original.is_file() or original.suffix.lower() not in (".pdf", ".md", ".txt"):
            raise AuthoringError(f"Source must be an existing PDF, .md or .txt file: {original}")
    root = Path(project).expanduser().resolve()
    if root.exists():
        raise AuthoringError(f"Candidate already exists; choose a new --out directory: {root}")
    root.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=f".{root.name}.ingest-", dir=root.parent))
    try:
        rows = []
        all_blocks = []
        for index, original in enumerate(originals, 1):
            source_id = f"s{index:03d}"
            snapshot_path = f"sources/{source_id}{original.suffix.lower()}"
            snapshot = project_path(staging, snapshot_path)
            snapshot.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(original, snapshot)
            try:
                metadata, blocks = (
                    _extract_pdf(snapshot, source_id, staging) if snapshot.suffix == ".pdf"
                    else _extract_utf8(snapshot, source_id, staging)
                )
            except Exception as exc:
                raise AuthoringError(f"Cannot ingest source {source_id} ({original.name}): {exc}") from exc
            rows.append({
                "id": source_id, "path": str(original), "snapshot_path": snapshot_path,
                "filename": original.name, **metadata,
            })
            all_blocks.extend(blocks)
        statuses = {
            "source_ingested": "complete", "materials_candidate": "pending",
            "source_review": "pending", "visibility_adoption": "pending",
            "independent_checks": "pending", "pack_structure": "pending",
            "runtime_reading": "not_connected", "human_acceptance": "pending",
        }
        metadata = {
            "schema": PROJECT_SCHEMA, "module_id": module_id,
            "title": title if title is not None else "unknown",
            "language": language if language is not None else "unknown",
            "rules_version": rules_version if rules_version is not None else "unknown",
            "source_version": source_version if source_version is not None else "unknown",
            "sources": rows, "asset_options": options, "status": statuses,
        }
        write_json(project_path(staging, "records/source-blocks.json"), {
            "schema": "module-author-source-blocks/1", "blocks": all_blocks,
        })
        write_json(project_path(staging, "project.json"), metadata)
        if root.exists():
            raise AuthoringError(f"Candidate appeared during ingestion; choose a new directory: {root}")
        staging.rename(root)
    except Exception:
        shutil.rmtree(staging)
        raise
    review_pages = [row["id"] for row in all_blocks if row["quality"]["status"] == "needs_review"]
    return {
        "ok": True, "status": "source_ingested", "project": str(root),
        "output": {"project": str(root / "project.json"),
                   "blocks": str(root / "records/source-blocks.json")},
        "counts": {"sources": len(rows), "blocks": len(all_blocks),
                   "chars": sum(row["chars"] for row in all_blocks)},
        "asset_options": options, "needs_original_review": review_pages,
        "pending": ["materials_candidate", "source_review", "visibility_adoption",
                    "independent_checks", "pack_structure", "runtime_reading", "human_acceptance"],
        "next_actions": ["read: inspect source navigation, then read each assigned page range",
                         "render: inspect empty, suspect, multi-column or image-dependent pages",
                         "report: create the author entry and its separate pending states"],
    }


def load_project(project) -> dict:
    """Read candidate identity; source versions remain trace data, not locks."""
    metadata = _read_json(project_path(project, "project.json"))
    if not isinstance(metadata, dict) or metadata.get("schema") != PROJECT_SCHEMA:
        raise AuthoringError("This directory is not a module-authoring/1 candidate.")
    if not isinstance(metadata.get("module_id"), str) or not metadata["module_id"]:
        raise AuthoringError("Candidate project.json has no module_id.")
    sources = metadata.get("sources")
    if not isinstance(sources, list) or not sources:
        raise AuthoringError("Candidate project.json has no source list.")
    seen = set()
    for source in sources:
        if not isinstance(source, dict) or not isinstance(source.get("id"), str) or not source["id"]:
            raise AuthoringError("Every source needs an exact source id.")
        if source["id"] in seen:
            raise AuthoringError(f"Duplicate source id: {source['id']}")
        seen.add(source["id"])
        _positive_int(source.get("page_count"), f"{source['id']} page_count")
        if not isinstance(source.get("snapshot_path"), str):
            raise AuthoringError(f"Source {source['id']} needs a local snapshot_path.")
        project_path(project, source["snapshot_path"])
    options = metadata.get("asset_options", {})
    if not isinstance(options, dict) or any(not isinstance(options.get(kind, False), bool)
                                             for kind in ASSET_KINDS):
        raise AuthoringError("asset_options must contain independent boolean categories.")
    metadata["asset_options"] = {kind: options.get(kind, False) for kind in ASSET_KINDS}
    return metadata


def load_blocks(project) -> dict:
    """Return raw blocks with their current UTF-8 text for same-operation reuse."""
    metadata = load_project(project)
    source_ids = {source["id"] for source in metadata["sources"]}
    record = _read_json(project_path(project, "records/source-blocks.json"))
    rows = record.get("blocks") if isinstance(record, dict) else None
    if not isinstance(rows, list):
        raise AuthoringError("records/source-blocks.json must contain a blocks list.")
    result = {}
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("id"), str) or not row["id"]:
            raise AuthoringError("Every source block needs an exact id.")
        block_id = row["id"]
        if block_id in result:
            raise AuthoringError(f"Duplicate raw block id: {block_id}")
        if row.get("source_id") not in source_ids:
            raise AuthoringError(f"Raw block {block_id} refers to an unknown source.")
        _positive_int(row.get("page"), f"{block_id} page")
        if not isinstance(row.get("path"), str):
            raise AuthoringError(f"Raw block {block_id} has no path.")
        try:
            text = project_path(project, row["path"]).read_bytes().decode("utf-8")
        except (OSError, UnicodeError) as exc:
            raise AuthoringError(f"Cannot read raw block {block_id}: {exc}") from exc
        result[block_id] = {**row, "chars": len(text), "text": text}
    return result


def _ref_range(block: dict, ref: dict) -> tuple[int, int]:
    start, end = ref.get("start", 0), ref.get("end", len(block["text"]))
    if any(isinstance(value, bool) or not isinstance(value, int) for value in (start, end)):
        raise AuthoringError("Reference start/end must be Unicode character integers.")
    if not 0 <= start <= end <= len(block["text"]):
        raise AuthoringError(f"Reference range is outside raw block {block['id']}.")
    return start, end


def resolve_ref(project, ref) -> str:
    """Resolve an exact raw character range, with an exclusive end offset."""
    if not isinstance(ref, dict) or not isinstance(ref.get("block_id"), str):
        raise AuthoringError("A source reference needs block_id and optional start/end.")
    metadata = load_project(project)
    record = _read_json(project_path(project, "records/source-blocks.json"))
    rows = record.get("blocks") if isinstance(record, dict) else None
    if not isinstance(rows, list):
        raise AuthoringError("records/source-blocks.json must contain a blocks list.")
    matches = [row for row in rows if isinstance(row, dict) and row.get("id") == ref["block_id"]]
    if not matches:
        raise AuthoringError(f"Unknown source block: {ref['block_id']}")
    if len(matches) > 1:
        raise AuthoringError(f"Duplicate raw block id: {ref['block_id']}")
    row = matches[0]
    if row.get("source_id") not in {source["id"] for source in metadata["sources"]}:
        raise AuthoringError(f"Raw block {ref['block_id']} refers to an unknown source.")
    if not isinstance(row.get("path"), str):
        raise AuthoringError(f"Raw block {ref['block_id']} has no path.")
    try:
        text = project_path(project, row["path"]).read_bytes().decode("utf-8")
    except (OSError, UnicodeError) as exc:
        raise AuthoringError(f"Cannot read raw block {ref['block_id']}: {exc}") from exc
    block = {**row, "text": text}
    start, end = _ref_range(block, ref)
    return block["text"][start:end]


def _pages(pages, page_count: int) -> set:
    if isinstance(pages, str):
        selected = set()
        for part in pages.split(","):
            match = re.fullmatch(r"\s*(\d+)(?:\s*-\s*(\d+))?\s*", part)
            if not match:
                raise AuthoringError("pages must be physical page numbers or ranges, such as 1-8.")
            first = int(match[1])
            last = int(match[2]) if match[2] else first
            if not 1 <= first <= last <= page_count:
                raise AuthoringError(f"Page range must stay inside 1-{page_count}.")
            selected.update(range(first, last + 1))
    elif isinstance(pages, int) and not isinstance(pages, bool):
        selected = {pages}
    else:
        try:
            selected = set(pages)
        except TypeError as exc:
            raise AuthoringError("pages must be page numbers or a page-range string.") from exc
    if not selected or any(isinstance(page, bool) or not isinstance(page, int)
                           or not 1 <= page <= page_count for page in selected):
        raise AuthoringError(f"Page numbers must stay inside 1-{page_count}.")
    return selected


def _cursor_position(rows: list, cursor) -> tuple[int, int]:
    if cursor is None:
        return 0, 0
    match = re.fullmatch(r"(.+):(\d+)", str(cursor))
    if not match:
        raise AuthoringError("cursor must be the returned block_id:offset continuation.")
    for index, row in enumerate(rows):
        if row["id"] == match[1]:
            offset = int(match[2])
            if offset > len(row["text"]):
                raise AuthoringError("Cursor offset is outside its raw block.")
            return index, offset
    raise AuthoringError("Cursor block is outside this read's source/page selection.")


def read_source(project, *, source_id=None, pages=None, find=None, max_chars=24000,
                cursor=None) -> dict:
    """Navigate, read raw pages, or locate an exact phrase; continue with cursor."""
    _positive_int(max_chars, "max_chars")
    if pages is not None and find is not None:
        raise AuthoringError("Choose pages or find for one read operation.")
    metadata = load_project(project)
    sources = [source for source in metadata["sources"]
               if source_id is None or source["id"] == source_id]
    if not sources:
        raise AuthoringError(f"Unknown source_id: {source_id}")
    if pages is None and find is None and cursor is None:
        return {
            "ok": True, "status": "source_navigation", "sources": sources,
            "asset_options": metadata["asset_options"], "project_status": metadata.get("status", {}),
            "next_actions": ["read --source-id <id> --pages <physical-first-physical-last>",
                             "read --find <exact phrase> to obtain ready-to-use source references"],
        }
    if pages is not None and len(sources) != 1:
        raise AuthoringError("Choose --source-id when reading page ranges from multiple sources.")
    selected_ids = {source["id"] for source in sources}
    selected_pages = _pages(pages, sources[0]["page_count"]) if pages is not None else None
    source_order = {source["id"]: index for index, source in enumerate(metadata["sources"])}
    rows = [block for block in load_blocks(project).values()
            if block["source_id"] in selected_ids
            and (selected_pages is None or block["page"] in selected_pages)]
    rows.sort(key=lambda row: (source_order[row["source_id"]], row["page"], row["id"]))
    start_index, start_offset = _cursor_position(rows, cursor)
    next_cursor = None
    budget = max_chars
    delivered = []
    if find is not None:
        if not isinstance(find, str) or not find:
            raise AuthoringError("find must be a nonempty exact phrase.")
        if len(find) > max_chars:
            raise AuthoringError("max_chars must fit the exact find phrase.")
        for index in range(start_index, len(rows)):
            row = rows[index]
            position = start_offset if index == start_index else 0
            while True:
                position = row["text"].find(find, position)
                if position < 0:
                    break
                if budget < len(find):
                    next_cursor = f"{row['id']}:{position}"
                    break
                margin = min(160, (budget - len(find)) // 2)
                first, last = max(0, position - margin), min(len(row["text"]), position + len(find) + margin)
                text = row["text"][first:last]
                delivered.append({
                    "block_id": row["id"], "source_id": row["source_id"], "page": row["page"],
                    "ref": {"block_id": row["id"], "start": position, "end": position + len(find)},
                    "context_ref": {"block_id": row["id"], "start": first, "end": last},
                    "text": text, "quality": row.get("quality", {}),
                })
                budget -= len(text)
                position += 1  # Include overlapping occurrences as exact locations.
            if next_cursor:
                break
        mode = "source_find"
        payload = {"find": find, "matches": delivered, "search_complete": next_cursor is None}
    else:
        for index in range(start_index, len(rows)):
            row = rows[index]
            first = start_offset if index == start_index else 0
            if budget == 0 and (first < len(row["text"]) or index > start_index):
                next_cursor = f"{row['id']}:{first}"
                break
            last = min(len(row["text"]), first + budget)
            text = row["text"][first:last]
            delivered.append({
                "id": row["id"], "source_id": row["source_id"], "page": row["page"],
                "ref": {"block_id": row["id"], "start": first, "end": last},
                "text": text, "chars": len(row["text"]),
                "quality": row.get("quality", {}), "layout": row.get("layout", {}),
            })
            budget -= len(text)
            if last < len(row["text"]):
                next_cursor = f"{row['id']}:{last}"
                break
        mode = "source_read"
        payload = {"blocks": delivered, "selected_blocks": len(rows),
                   "reading_complete": next_cursor is None,
                   "response_covers_selection": cursor is None and next_cursor is None}
    continuation = None
    if next_cursor:
        continuation = {"command": "read", "project": str(Path(project).resolve()),
                        "source_id": source_id, "pages": pages, "find": find,
                        "max_chars": max_chars, "cursor": next_cursor}
    return {
        "ok": True, "status": mode, **payload, "returned_chars": max_chars - budget,
        "truncated": next_cursor is not None, "next_cursor": next_cursor,
        "next_action": continuation,
        "note": "Raw source access only; this result does not certify semantic review or adoption.",
    }


def _pdf_source(project, metadata: dict, source_id: str, page: int) -> tuple[Path, dict]:
    _positive_int(page, "page")
    source = next((row for row in metadata["sources"] if row["id"] == source_id), None)
    if source is None:
        raise AuthoringError(f"Unknown source_id: {source_id}")
    if source.get("kind") != "pdf":
        raise AuthoringError(f"Source {source_id} is UTF-8 text; read it without page rendering.")
    if page > source["page_count"]:
        raise AuthoringError(f"Page must stay inside 1-{source['page_count']} for {source_id}.")
    snapshot = project_path(project, source["snapshot_path"])
    if not snapshot.is_file():
        raise AuthoringError(f"Local source snapshot is missing: {source['snapshot_path']}")
    return snapshot, source


def render_page(project, source_id, page, out=None) -> dict:
    """Render one original page for source review, independently of art options."""
    metadata = load_project(project)
    snapshot, _ = _pdf_source(project, metadata, source_id, page)
    target = project_path(project, out or f"review/page-images/{source_id}-p{page:04d}.png")
    if target.suffix.lower() != ".png":
        raise AuthoringError("Original-page review output must have a .png extension.")
    fitz = _fitz()
    with fitz.open(str(snapshot)) as document:
        pixmap = document[page - 1].get_pixmap(dpi=144, alpha=False)
        _write_bytes(target, pixmap.tobytes("png"))
    return {
        "ok": True, "status": "original_page_rendered", "source_id": source_id, "page": page,
        "path": target.relative_to(Path(project).expanduser().resolve()).as_posix(),
        "output": {"path": str(target)}, "purpose": "original_page_review",
        "independent_of_asset_options": True,
        "next_actions": ["Compare the rendered original page with its raw block and source refs."],
    }


def _asset_png(document, page, request: dict, fitz) -> tuple[bytes, dict]:
    bbox = request.get("bbox")
    xref = request.get("xref")
    image_row = None
    if xref is not None:
        _positive_int(xref, "asset xref")
        image_row = next((row for row in page.get_images(full=True) if row[0] == xref), None)
        if image_row is None:
            raise AuthoringError("Requested xref is not an embedded image on the specified page.")
    if bbox is not None:
        if not isinstance(bbox, (list, tuple)) or len(bbox) != 4 or any(
            isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value)
            for value in bbox
        ):
            raise AuthoringError("Asset bbox must contain four finite PDF point coordinates.")
        clip = fitz.Rect(*bbox)
        if clip.is_empty or clip.is_infinite or not page.rect.contains(clip):
            raise AuthoringError("Asset bbox must be a nonempty rectangle inside the page.")
        pixmap = page.get_pixmap(dpi=144, clip=clip, alpha=True)
        method = "page_crop"
    elif image_row is not None:
        pixmap = fitz.Pixmap(document, xref)
        if pixmap.colorspace is not None and pixmap.colorspace.n > 3:
            pixmap = fitz.Pixmap(fitz.csRGB, pixmap)
        if image_row[1] > 0:
            mask = fitz.Pixmap(document, image_row[1])
            pixmap = fitz.Pixmap(pixmap, mask)
        method = "embedded_image"
    else:
        pixmap = page.get_pixmap(dpi=144, alpha=False)
        method = "page_render"
    details = {
        "method": method, "width": pixmap.width, "height": pixmap.height,
        "format": "png", "has_alpha": bool(pixmap.alpha),
        "render_dpi": 144 if method in ("page_crop", "page_render") else None,
    }
    return pixmap.tobytes("png"), details


def export_assets(project, requests) -> dict:
    """Export only explicit requests in independently selected art categories."""
    metadata = load_project(project)
    options = metadata["asset_options"]
    selected = [kind for kind in ASSET_KINDS if options[kind]]
    not_selected = [kind for kind in ASSET_KINDS if not options[kind]]
    if not selected:
        result = {
            "schema": "module-author-assets/1", "ok": True, "status": "not_selected",
            "asset_options": options, "selected": [], "not_selected": not_selected,
            "assets": [], "missing": [], "pending": [], "next_actions": [],
        }
        index_path = project_path(project, "records/assets.json")
        write_json(index_path, result)
        return {**result, "output": {"index": str(index_path)}}
    if not isinstance(requests, (list, tuple)):
        raise AuthoringError("Asset requests must be an assembled assets list.")
    exported, missing = [], []
    seen = set()
    for index, request in enumerate(requests, 1):
        if not isinstance(request, dict):
            raise AuthoringError("Every asset request must be an object.")
        kind = request.get("kind")
        if kind not in ASSET_KINDS:
            raise AuthoringError("Asset kind must be map, npc or unique-monster.")
        if not options[kind]:
            continue  # Unselected categories are neither inventoried nor missing.
        asset_id = request.get("id")
        try:
            if not isinstance(asset_id, str) or not asset_id or asset_id in seen:
                raise AuthoringError("Every selected asset needs a unique exact id.")
            seen.add(asset_id)
            if not isinstance(request.get("entity_ids"), list) or not request["entity_ids"]:
                raise AuthoringError("A selected asset needs its associated entity_ids.")
            if not request.get("visibility"):
                raise AuthoringError("A selected asset needs its display visibility identity.")
            snapshot, _ = _pdf_source(project, metadata, request.get("source_id"), request.get("page"))
            fitz = _fitz()
            with fitz.open(str(snapshot)) as document:
                data, details = _asset_png(document, document[request["page"] - 1], request, fitz)
            path = f"assets/{kind}/a{index:04d}.png"
            _write_bytes(project_path(project, path), data)
            exported.append({
                **request, "status": "exported", "exported": True, "path": path, **details,
                "note_export": (
                    "Embedded image pixels preserved; exported as PNG."
                    if details["method"] == "embedded_image" else
                    "Page rasterized at 144 DPI; pixel size is not native image resolution."
                ),
            })
        except Exception as exc:
            missing.append({**request, "id": asset_id, "kind": kind, "status": "failed", "detail": str(exc),
                            "next_action": "Correct this explicit asset request and run assets again."})
    result = {
        "schema": "module-author-assets/1", "ok": not missing,
        "status": "partial" if missing else "assets_candidate",
        "asset_options": options, "selected": selected, "not_selected": not_selected,
        "assets": exported, "missing": missing,
        "pending": ["explicit_asset_requests"] if selected and not exported and not missing else [],
        "next_actions": (["Add source-backed asset requests for selected categories, then assemble and run assets."]
                         if selected and not exported and not missing else []),
    }
    index_path = project_path(project, "records/assets.json")
    write_json(index_path, result)
    return {**result, "output": {"index": str(index_path)}}
