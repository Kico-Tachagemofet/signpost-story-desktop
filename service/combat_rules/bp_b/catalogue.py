"""One source occurrence catalogue; names and content hashes never define identity.

Raw legacy libraries contain decimal prices/coordinates. Parse those as Decimal,
then canonicalize numbers as plain normalized JSON numbers (no binary floats).
Contract DTOs retain their stricter integer-only canonicalization.
"""
from __future__ import annotations

from collections import Counter
from decimal import Decimal
import hashlib
import json
from pathlib import Path

from ..validator import canonical_json, fingerprint

REPO = Path(__file__).resolve().parents[3]
OUTPUT = REPO / "service/combat_rules/data/bp_b/catalogue"
SOURCES = (
    "classes5e.json", "spells5e.json", "races5e.json", "backgrounds5e.json",
    "feats5e.json", "equipment5e.json", "packs/stormwreck/statblocks.json",
    "packs/stormwreck/spatial.json", "packs/stormwreck/encounters.json",
    "packs/stormwreck/map.json",
)


def byte_fingerprint(data):
    return "sha256:" + hashlib.sha256(data).hexdigest()


def source_canonical(value):
    """Sorted UTF-8 JSON; Decimal plain notation, trailing zeroes/-0 normalized."""
    if value is None or isinstance(value, (str, bool, int)):
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise ValueError("Nonfinite source number")
        if not value:
            return "0"
        text = format(value, "f")
        return text.rstrip("0").rstrip(".") if "." in text else text
    if isinstance(value, list):
        return "[" + ",".join(source_canonical(x) for x in value) + "]"
    if isinstance(value, dict) and all(isinstance(k, str) for k in value):
        return "{" + ",".join(source_canonical(k) + ":" + source_canonical(value[k]) for k in sorted(value)) + "}"
    raise ValueError("Unsupported source value (parse decimals, never binary floats)")


def value_fingerprint(value):
    return byte_fingerprint(source_canonical(value).encode("utf-8"))


def escape(token):
    return str(token).replace("~", "~0").replace("/", "~1")


def pointer(*tokens):
    return "".join("/" + escape(token) for token in tokens)


def resolve_pointer(document, path):
    if path == "":
        return document
    if not path.startswith("/"):
        raise ValueError("RFC6901 pointer must be empty or start with /")
    value = document
    for token in path[1:].split("/"):
        # Reject malformed escapes rather than aliasing two pointer spellings.
        if "~" in token.replace("~0", "").replace("~1", ""):
            raise ValueError("Malformed RFC6901 escape")
        token = token.replace("~1", "/").replace("~0", "~")
        if isinstance(value, list):
            if not token.isdigit() or str(int(token)) != token:
                raise ValueError("Canonical array index required")
            value = value[int(token)]
        else:
            value = value[token]
    return value


def occurrence_id(source_id, path):
    return "occ." + fingerprint({"source_id": source_id, "pointer": path})[7:]


def read_source(path):
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError("Duplicate source key: " + key)
            result[key] = value
        return result
    raw = path.read_bytes()
    return json.loads(raw.decode("utf-8-sig"), parse_float=Decimal, object_pairs_hook=pairs), byte_fingerprint(raw)


def build_catalogue(repo=REPO):
    records, issues, sources = [], [], []
    level_matrix = []
    spell_type_counts = {}
    for source in SOURCES:
        document, file_hash = read_source(repo / source)
        sources.append({"source_id": source, "source_path": source, "file_fingerprint": file_hash})
        seen = set()

        def add(tokens, category, label=None, **context):
            path = pointer(*tokens)
            if path in seen:
                raise ValueError("Duplicate catalogue pointer: " + source + path)
            seen.add(path)
            value = resolve_pointer(document, path)
            records.append({"occurrence_id": occurrence_id(source, path), "source_id": source,
                            "source_path": source, "pointer": path, "file_fingerprint": file_hash,
                            "value_fingerprint": value_fingerprint(value), "category": category,
                            "label": str(label if label is not None else tokens[-1]), "context": context})

        def features(tokens, table, category, **context):
            if isinstance(table, dict):
                for level, values in table.items():
                    add((*tokens, level), category + "_level", level, level=int(level), **context)
                    for index, value in enumerate(values):
                        add((*tokens, level, index), category, value, level=int(level), **context)
            else:
                for index, value in enumerate(table):
                    add((*tokens, index), category, value.get("name", str(index)), **context)

        if source == "classes5e.json":
            for name, data in document.items():
                if name.startswith("_"):
                    continue
                add((name,), "class", name)
                features((name, "features"), data.get("features", {}), "class_feature", class_id=name)
                for field, value in data.items():
                    if field in ("features", "subclasses"):
                        continue
                    add((name, field), "class_parameter", field, class_id=name)
                    if isinstance(value, dict):
                        for key in value:
                            add((name, field, key), "resource_declaration" if field == "resources" else "class_table_row", key, class_id=name)
                for sub, subdata in data.get("subclasses", {}).items():
                    add((name, "subclasses", sub), "subclass", sub, class_id=name)
                    features((name, "subclasses", sub, "features"), subdata.get("features", {}), "subclass_feature", class_id=name, subclass_id=sub)
                for level in range(1, 21):
                    refs = [r["occurrence_id"] for r in records if r["source_id"] == source
                            and r["context"].get("class_id") == name and r["context"].get("level", 21) <= level
                            and r["category"] in ("class_feature", "subclass_feature")]
                    level_matrix.append({"class_id": name, "level": level, "coverage_feature_occurrences": refs})
        elif source == "races5e.json":
            for name, data in document.items():
                if name.startswith("_"):
                    continue
                add((name,), "race")
                features((name, "features"), data.get("features", []), "race_feature", race_id=name)
                for sub, subdata in data.get("subraces", {}).items():
                    add((name, "subraces", sub), "subrace", sub, race_id=name)
                    features((name, "subraces", sub, "features"), subdata.get("features", []), "subrace_feature", race_id=name, subrace_id=sub)
        elif source == "backgrounds5e.json":
            for name, data in document.items():
                if not name.startswith("_"):
                    add((name,), "background")
                    if "feature" in data:
                        add((name, "feature"), "background_feature", data["feature"]["name"], background_id=name)
        elif source == "equipment5e.json":
            for group, entries in document.items():
                for name, data in entries.items():
                    if group == "gear" and name == "名称":
                        issues.append({"code": "EQUIPMENT_HEADER_ROW", "source_path": source,
                                       "pointer": pointer(group, name), "value_fingerprint": value_fingerprint(data),
                                       "disposition": "data_issue_not_item"})
                        continue
                    add((group, name), "equipment_" + group, name)
        elif source.endswith("spatial.json"):
            for scene, data in document.get("scenes", {}).items():
                add(("scenes", scene), "environment_scene", scene)
                for field, value in data.items():
                    add(("scenes", scene, field), "environment_section", field, scene_id=scene)
                    if isinstance(value, dict):
                        for key, children in value.items():
                            add(("scenes", scene, field, key), "environment_parameter", key, scene_id=scene)
                            if isinstance(children, (dict, list)):
                                for child in (children if isinstance(children, dict) else range(len(children))):
                                    add(("scenes", scene, field, key, child), "environment_element", child, scene_id=scene)
        elif source.endswith("encounters.json"):
            for place, entries in document.items():
                if not place.startswith("_"):
                    for index, entry in enumerate(entries):
                        add((place, index), "encounter_entity", entry.get("name", place), location_id=place)
                        for fi, foe in enumerate(entry.get("foes", [])):
                            add((place, index, "foes", fi), "encounter_foe", foe["name"], location_id=place)
        elif source.endswith("map.json"):
            for place, data in document["locations"].items():
                add(("locations", place), "environment_location", data["name"])
        else:
            category = {"spells5e.json": "spell", "feats5e.json": "feat"}.get(source, "monster")
            if category == "spell":
                spell_type_counts = dict(Counter("missing_type" if "type" not in value else str(value["type"])
                    for key, value in document.items() if not key.startswith("_")))
            for name, data in document.items():
                if name.startswith("_"):
                    continue
                add((name,), category, name)
                if category == "feat" and data.get("mech"):
                    for field in data["mech"]:
                        add((name, "mech", field), "feat_mechanic", field, feat_id=name)
                if category == "monster":
                    for field in ("attack", "note", "ai"):
                        if field in data:
                            add((name, field), "monster_" + field, field, monster_id=name)
    for code, source, path, disposition in (
        ("LEGACY_UNTYPED_SPELLS", "spells5e.json", "", str(spell_type_counts.get("missing_type", 0)) + " spells lack type; preserve descriptions, pending recipe/resolver, never infer zero effects"),
        ("BARD_FONT_OF_INSPIRATION", "classes5e.json", "/Bard/features/5", "level 5 short/long rest per source feature and SRD5.1; old _schema long-only is rejected"),
        ("RAGE_99_SENTINEL", "classes5e.json", "/Barbarian/resources/rages/max", "level20 means unlimited per SRD5.1, not a finite 99-use pool"),
        ("CHANNEL_DIVINITY_COLLISION", "classes5e.json", "", "Cleric and Paladin retain separate class source namespaces"),
        ("FIGHTER_ATTACK_TEXT_CONFLICT", "classes5e.json", "/Fighter/features/11", "structured attacks_per_action table=3 takes precedence over stale feature wording"),
    ):
        issues.append({"code": code, "source_path": source, "pointer": path, "disposition": disposition})
    records.sort(key=lambda r: (r["source_id"], r["pointer"]))
    result = {"format_version": "1.0.0", "identity_algorithm": "sha256(canonical_json({source_id,pointer})); all 64 hex; occ. prefix",
              "value_algorithm": "sorted UTF8 JSON; Decimal plain numeric notation; trailing decimal zeros and negative zero normalized",
              "sources": sources, "counts": dict(sorted(Counter(r["category"] for r in records).items())),
              "spell_type_counts": spell_type_counts,
              "class_level_matrix_role": "coverage of all subclass source branches, not selected-character grants",
              "class_level_matrix": level_matrix, "occurrences": records}
    result["catalogue_fingerprint"] = fingerprint(result)
    return result, {"format_version": "1.0.0", "issues": issues}


def write_catalogue(output=OUTPUT):
    catalogue, issues = build_catalogue()
    output.mkdir(parents=True, exist_ok=True)
    for name, data in (("source-occurrences-v1.json", catalogue), ("data-issues-v1.json", issues)):
        (output / name).write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return catalogue, issues


def match_recipe(catalogue, *, source_path, pointer, value_fingerprint):
    matches = [r for r in catalogue["occurrences"] if r["source_path"] == source_path and r["pointer"] == pointer]
    if len(matches) != 1 or matches[0]["value_fingerprint"] != value_fingerprint:
        raise ValueError("Unknown/stale recipe source occurrence; re-read the exact source value")
    return matches[0]["occurrence_id"]
