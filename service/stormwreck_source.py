"""Private, source-faithful Stormwreck material assembly.

The module reads only the explicitly mounted private source directory
(``<repo>/private/stormwreck-source``).  It never scans the filesystem, calls a
model, writes game state, rolls dice, or rewrites source text.

The public layer is a projection of the private canonical units:
  * GM/director receives the whole unit;
  * actor/player receives only segments marked public and whose gate is known;
  * a gated segment is withheld and reported, never replaced by a summary.

Text ranges use Unicode code points and retain the unit's original line
endings.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from copy import deepcopy
from pathlib import Path

SCHEMA = "stormwreck-source-assembly/1"
SOURCE_ID = "stormwreck.pdf.2022"
SOURCE_RELATIVE = Path("private") / "stormwreck-source"

GATE_ALIASES = {
    "D4.journal_open": ("D4.journal_open", "object.D4.scholar_journal.open"),
    "captain_chest_open": ("captain_chest_open", "object.C9.chest.open", "object.C9.chest.opened"),
    "knowledge.D4.cache_found": ("knowledge.D4.cache_found", "object.D4.hidden_cache.found"),
    "search_heart_caps": ("search_heart_caps", "object.B2.heart_caps.found", "B2.heart_caps_found"),
    "knowledge.D6.treasure_found": ("knowledge.D6.treasure_found", "object.D6.archive_contents.found"),
    "observatory.rubble_cleared": ("observatory.rubble_cleared", "D6_wall_cleared"),
}

_CACHE = {}


def _sha(value) -> str:
    raw = value if isinstance(value, bytes) else json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _text_sha(text: str) -> str:
    return _sha(text.encode("utf-8"))


def source_root(repo_root) -> Path:
    return Path(repo_root).resolve() / SOURCE_RELATIVE


def available(repo_root) -> bool:
    root = source_root(repo_root)
    return all((root / "records" / name).is_file()
               for name in ("entity-index.json", "units.json", "visibility.json"))


def _load_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def load(repo_root):
    root = source_root(repo_root)
    index_path = root / "records" / "entity-index.json"
    units_path = root / "records" / "units.json"
    visibility_path = root / "records" / "visibility.json"
    manifest_path = root / "source-manifest.json"
    if not index_path.is_file() or not units_path.is_file() or not visibility_path.is_file():
        raise FileNotFoundError(f"private source layer is not mounted: {root}")
    key = (str(root), index_path.stat().st_mtime_ns, units_path.stat().st_mtime_ns,
           visibility_path.stat().st_mtime_ns)
    cached = _CACHE.get(key)
    if cached is not None:
        return cached
    index = _load_json(index_path)
    units = {row["unit_id"]: row for row in _load_json(units_path).get("units") or []}
    visibility = _load_json(visibility_path)
    value = {
        "root": root,
        "index": index,
        "units": units,
        "visibility": visibility,
        "manifest_sha256": _sha(manifest_path.read_bytes()) if manifest_path.is_file() else None,
        "index_sha256": _sha(index_path.read_bytes()),
        "units_sha256": _sha(units_path.read_bytes()),
        "visibility_sha256": _sha(visibility_path.read_bytes()),
    }
    _CACHE.clear()
    _CACHE[key] = value
    return value


def _unit_text(loaded, unit_id: str) -> str:
    row = loaded["units"].get(unit_id)
    if row is None:
        raise KeyError(unit_id)
    path = (loaded["root"] / row["path"]).resolve()
    canonical = (loaded["root"] / "canonical-units").resolve()
    if not path.is_relative_to(canonical) or not path.is_file():
        raise ValueError(f"unit path outside the private source root: {unit_id}")
    raw = path.read_text(encoding="utf-8")
    # The unit file is JSON frontmatter + blank line + body.
    parts = raw.split("---\n", 2)
    body = parts[2] if len(parts) == 3 else raw
    if body.startswith("\n"):
        body = body[1:]
    expected = row.get("text_sha256")
    if expected and _text_sha(body) != expected:
        raise ValueError(f"unit text hash changed: {unit_id}")
    return body


def _gate_satisfied(gate: str, known_facts: set[str]) -> bool:
    if not gate:
        return True
    names = GATE_ALIASES.get(gate, (gate,))
    if any(name in known_facts for name in names):
        return True
    # Fact ids in the play state may be namespaced (e.g. object.X.open).
    for fact in known_facts:
        if any(fact == name or fact.endswith("." + name) or name.endswith("." + fact)
               for name in names):
            return True
    return False


def _segments(text: str, profile: dict) -> list[dict]:
    """Return ordered segments with start/end code-point ranges.

    A segment starts at its anchor and ends at the next anchor.  Text before the
    first anchor uses the profile default.
    """
    default = profile.get("all") or "gm"
    anchors = []
    for spec in profile.get("segments") or []:
        anchor = spec.get("anchor")
        if not isinstance(anchor, str) or not anchor:
            continue
        start = text.find(anchor)
        if start < 0:
            anchors.append({"missing": anchor, "start": None, "visibility": spec.get("visibility") or default,
                            "gate_fact": spec.get("gate_fact"), "character": spec.get("character"),
                            "reason": spec.get("reason")})
            continue
        anchors.append({"start": start, "visibility": spec.get("visibility") or default,
                        "gate_fact": spec.get("gate_fact"), "character": spec.get("character"),
                        "reason": spec.get("reason")})
    anchors.sort(key=lambda row: row["start"] if row["start"] is not None else len(text) + 1)
    ordered = [{"start": 0, "end": len(text), "visibility": default, "gate_fact": None,
                "reason": "unit default"}]
    for row in anchors:
        if row.get("start") is None:
            continue
        # Split the preceding segment at this anchor.
        prev = ordered[-1]
        prev_end = row["start"]
        if prev_end <= prev["start"]:
            if prev_end == prev["start"]:
                prev["visibility"] = row["visibility"]
                prev["gate_fact"] = row.get("gate_fact")
                prev["character"] = row.get("character")
                prev["reason"] = row.get("reason") or "visibility anchor"
            continue
        tail = {**prev, "start": prev_end, "end": prev["end"]}
        prev["end"] = prev_end
        tail["visibility"] = row["visibility"]
        tail["gate_fact"] = row.get("gate_fact")
        tail["character"] = row.get("character")
        tail["reason"] = row.get("reason") or "visibility anchor"
        ordered.append(tail)
    return ordered


def project_unit(loaded, unit_id: str, *, audience: str, known_facts=(), character: str | None = None):
    text = _unit_text(loaded, unit_id)
    profile = (loaded["visibility"].get("units") or {}).get(unit_id)
    if not profile:
        profile = {"all": "gm", "reason": "no visibility profile; default internal"}
    segments = _segments(text, profile)
    facts = set(known_facts or ())
    ranges, withheld = [], []
    if audience == "gm":
        ranges.append({"start": 0, "end": len(text), "visibility": "gm", "reason": "GM full unit"})
    else:
        for row in segments:
            visibility = row["visibility"]
            gate = row.get("gate_fact") or ""
            gate_ok = not gate or _gate_satisfied(gate, facts)
            allowed = (visibility == "public" and gate_ok) \
                or (visibility == "character" and character and row.get("character") == character and gate_ok) \
                or (visibility != "character" and bool(gate) and gate_ok)
            if allowed:
                ranges.append({"start": row["start"], "end": row["end"], "visibility": visibility,
                               "reason": row.get("reason")})
            elif row["end"] > row["start"]:
                withheld.append({"start": row["start"], "end": row["end"], "gate_fact": row.get("gate_fact"),
                                 "reason": row.get("reason") or "not public"})
    # Merge adjacent ranges to keep the receipt compact.
    merged = []
    for row in sorted(ranges, key=lambda r: (r["start"], r["end"])):
        if merged and row["start"] <= merged[-1]["end"] and row["visibility"] == merged[-1]["visibility"]:
            merged[-1]["end"] = max(merged[-1]["end"], row["end"])
        else:
            merged.append(row)
    selected = "".join(text[r["start"]:r["end"]] for r in merged)
    return {
        "unit_id": unit_id, "heading": loaded["units"][unit_id].get("heading"),
        "page_start": loaded["units"][unit_id].get("page_start"),
        "page_end": loaded["units"][unit_id].get("page_end"),
        "text_sha256": loaded["units"][unit_id].get("text_sha256"),
        "audience": audience, "character": character,
        "text": selected, "ranges": merged, "withheld": withheld,
        "complete": all(r["end"] - r["start"] == len(text) for r in merged) if audience == "gm" else None,
    }


def _entity_units(loaded, entity_id: str, seen=None, depth: int = 0) -> list[str]:
    row = (loaded["index"].get("entities") or {}).get(entity_id)
    if not row:
        return []
    seen = set(seen or ())
    if entity_id in seen or depth > 3:
        return []
    seen.add(entity_id)
    result = list(row.get("units") or [])
    for dependency in row.get("dependencies") or []:
        result.extend(_entity_units(loaded, dependency, seen, depth + 1))
    return list(dict.fromkeys(result))


def _npc_for_name(loaded, name: str) -> str | None:
    for entity_id, row in (loaded["index"].get("entities") or {}).items():
        if row.get("kind") != "npc":
            continue
        labels = [str(row.get("label") or ""), str(row.get("anchor") or "")]
        if any(name.lower() == re.split(r"\s+", label)[0].lower() for label in labels if label):
            return entity_id
    return None


def assemble(repo_root, *, location_id=None, room_id=None, entity_ids=(), cast_names=(),
             known_facts=(), audience="public", character=None, max_chars=60000, context=None):
    loaded = load(repo_root)
    requested = []
    for value in [location_id, room_id, *entity_ids]:
        if value and value not in requested:
            requested.append(value)
    for name in cast_names:
        npc = _npc_for_name(loaded, str(name))
        if npc and npc not in requested:
            requested.append(npc)
    unit_ids = []
    for entity_id in requested:
        for unit_id in _entity_units(loaded, entity_id):
            if unit_id not in unit_ids:
                unit_ids.append(unit_id)
    selected, missing, excluded, total = [], [], [], 0
    for unit_id in unit_ids:
        try:
            row = project_unit(loaded, unit_id, audience=audience, known_facts=known_facts,
                               character=character)
        except (KeyError, ValueError) as exc:
            missing.append({"unit_id": unit_id, "reason": str(exc)})
            continue
        if audience != "gm" and not row["text"]:
            excluded.append({"unit_id": unit_id, "reason": "no_public_segments"})
            continue
        cost = len(row["text"])
        if total + cost > max_chars:
            missing.append({"unit_id": unit_id, "reason": "budget", "chars": cost})
            continue
        total += cost
        selected.append(row)
    receipt = {
        "schema": SCHEMA, "source_id": SOURCE_ID,
        "context": deepcopy(context or {}),
        "content_revision": {"source_manifest": loaded["manifest_sha256"],
                             "index": loaded["index_sha256"], "units": loaded["units_sha256"],
                             "visibility": loaded["visibility_sha256"]},
        "requested_entities": requested, "requested_units": unit_ids,
        "audience": audience, "character": character,
        "selected": [{"unit_id": r["unit_id"], "text_sha256": r["text_sha256"],
                      "ranges": r["ranges"], "chars": len(r["text"])} for r in selected],
        "withheld": [{"unit_id": r["unit_id"], "ranges": r["withheld"]} for r in selected if r["withheld"]],
        "excluded": excluded,
        "missing": missing,
        "coverage": {"status": "complete" if not missing else "partial",
                     "selected_units": len(selected), "requested_units": len(unit_ids),
                     "excluded_units": len(excluded), "chars": total, "max_chars": max_chars},
    }
    receipt["receipt_sha256"] = _sha(receipt)
    return {"schema": SCHEMA, "source_id": SOURCE_ID, "audience": audience, "character": character,
            "units": selected, "excluded": excluded, "missing": missing, "coverage": receipt["coverage"],
            "receipt": receipt}


def known_facts_from_module_play(module_play: dict) -> set[str]:
    facts = set()
    # The production packet from stormwreck_host calls the shared block
    # "player"; older fixtures used "shared".  Accept both so the production
    # shape is authoritative without silently dropping gates.
    blocks = [module_play.get("player") or module_play.get("shared") or {}]
    blocks.extend((module_play.get("by_character") or {}).values())
    for block in blocks:
        for row in block.get("facts") or []:
            fact_id = row.get("fact_id")
            if isinstance(fact_id, str):
                facts.add(fact_id)
                if fact_id.startswith("fact."):
                    facts.add(fact_id[5:])
    return facts


def assemble_for_packet(packet: dict, repo_root, *, context=None) -> dict:
    module_play = packet.get("module_play") or {}
    position = module_play.get("position") or (packet.get("state_slice") or {}).get("presence") or {}
    location_id = position.get("location_id")
    room_id = position.get("current_room_id") or position.get("room_id")
    cast = [row.get("name") for row in (packet.get("state_slice") or {}).get("cast_present") or []
            if isinstance(row, dict) and row.get("name")]
    # Public material uses only facts every character knows. A personal
    # discovery must not become common knowledge through this projection.
    shared_block = module_play.get("player") or module_play.get("shared") or {}
    shared_facts = known_facts_from_module_play({"player": shared_block, "by_character": {}})
    public = assemble(repo_root, location_id=location_id, room_id=room_id,
                      cast_names=cast, known_facts=shared_facts, audience="public", context=context)
    by_character = {}
    for name, block in (module_play.get("by_character") or {}).items():
        personal = set(shared_facts)
        for row in block.get("facts") or []:
            fact_id = row.get("fact_id")
            if isinstance(fact_id, str):
                personal.add(fact_id)
                if fact_id.startswith("fact."):
                    personal.add(fact_id[5:])
        by_character[name] = assemble(repo_root, location_id=location_id, room_id=room_id,
                                      cast_names=cast, known_facts=personal,
                                      audience="public", character=name, context=context)
    return {"public": public, "by_character": by_character,
            "gm": assemble(repo_root, location_id=location_id, room_id=room_id,
                           cast_names=cast, known_facts=shared_facts, audience="gm", context=context)}


def assemble_for_session(session, repo_root, *, context=None) -> dict:
    state = getattr(session, "state", {}) or {}
    play = state.get("stormwreck_play") or {}
    position = play.get("position") or {}
    location_id = position.get("location_id") or (state.get("campaign") or {}).get("location")
    room_id = position.get("room_id")
    facts = set((play.get("facts") or {}).keys())
    return assemble(repo_root, location_id=location_id, room_id=room_id,
                    known_facts=facts, audience="gm", context=context)


def attach_to_packet(packet: dict, repo_root) -> dict:
    """Attach public/per-character source units to a narrator packet.

    GM text is deliberately not attached here; it goes to the director packet
    and the director read port only.
    """
    if not available(repo_root):
        return {"status": "unavailable", "missing": [str(source_root(repo_root))]}
    presence = (packet.get("state_slice") or {}).get("presence") or {}
    context = {"game_id": packet.get("game_id"), "branch_id": packet.get("branch_id"),
               "scene_id": presence.get("scene_id"), "beat_id": packet.get("idempotency_key"),
               "call_id": packet.get("call_id")}
    try:
        assembled = assemble_for_packet(packet, repo_root, context=context)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        return {"status": "unavailable", "missing": [str(source_root(repo_root))],
                "error": type(exc).__name__}
    module_play = packet.setdefault("module_play", {})
    public = assembled["public"]
    module_play["source_units"] = public["units"]
    module_play["source_receipt"] = public["receipt"]
    module_play["source_coverage"] = public["coverage"]
    for name, row in assembled["by_character"].items():
        block = (module_play.get("by_character") or {}).get(name)
        if isinstance(block, dict):
            block["source_units"] = row["units"]
            block["source_receipt"] = row["receipt"]
    return {"status": public["coverage"]["status"], "receipt_sha256": public["receipt"]["receipt_sha256"],
            "selected_units": len(public["units"]), "missing": public["missing"]}


def attach_to_director_packet(packet: dict, session, repo_root) -> dict:
    """Attach the current GM full-unit view to a director packet."""
    if not available(repo_root):
        return {"status": "unavailable", "missing": [str(source_root(repo_root))]}
    identity = packet.get("identity") or {}
    task = packet.get("task") or {}
    context = {"game_id": identity.get("game_id"), "branch_id": identity.get("branch_id"),
               "scene_id": task.get("scene_id") or identity.get("scene_id"),
               "task_id": task.get("task_id"), "generation": task.get("generation"),
               "beat_id": task.get("beat_id")}
    try:
        assembled = assemble_for_session(session, repo_root, context=context)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        return {"status": "unavailable", "missing": [str(source_root(repo_root))],
                "error": type(exc).__name__}
    packet.setdefault("materials", {})["module_source"] = assembled
    return {"status": assembled["coverage"]["status"],
            "receipt_sha256": assembled["receipt"]["receipt_sha256"],
            "selected_units": len(assembled["units"]), "missing": assembled["missing"]}


def source_status(repo_root) -> dict:
    root = source_root(repo_root)
    result = {"schema": "stormwreck-source-status/1", "root": str(root), "mounted": available(repo_root)}
    if result["mounted"]:
        try:
            loaded = load(repo_root)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            result["mounted"] = False
            result["error"] = type(exc).__name__
            result["missing"] = [str(root / "records" / name)
                                 for name in ("entity-index.json", "units.json", "visibility.json")
                                 if not (root / "records" / name).is_file()]
            return result
        result.update({"source_id": SOURCE_ID, "units": len(loaded["units"]),
                       "content_revision": {"source_manifest": loaded["manifest_sha256"],
                                            "index": loaded["index_sha256"], "units": loaded["units_sha256"],
                                            "visibility": loaded["visibility_sha256"]}})
    else:
        result["missing"] = [str(root / "records" / name)
                             for name in ("entity-index.json", "units.json", "visibility.json")
                             if not (root / "records" / name).is_file()]
    return result
