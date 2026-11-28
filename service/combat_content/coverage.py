"""Read-only source -> installed effect -> grant/entry/recovery coverage audit.

The ledger records missing links explicitly. Source presence, a semantic recipe,
and a menu branch each remain separate from a demonstrated executable ability.
Run with a new --output directory; normal game data is never opened.
"""
from collections import Counter, defaultdict
from pathlib import Path
import argparse
import json

from service.combat_rules.bp_b.catalogue import (SOURCES, byte_fingerprint, occurrence_id, read_source,
    resolve_pointer, source_canonical, value_fingerprint)
from service.combat_rules.validator import canonical_json, fingerprint, read_json
from service.combat_runtime.content import read_source_bytes
from service.combat_runtime.installation import build_installation


ROOT = Path(__file__).resolve().parents[2]
MATERIALS = Path(__file__).resolve().parent / "source_recipes/materials"
CATALOGUE = ROOT / "service/combat_rules/data/bp_b/catalogue/source-occurrences-v1.json"


def _require(value, detail):
    if not value:
        raise ValueError(detail)


def load_inventory():
    """Catalogue is the primary set; material references supplement, not filter it."""
    raw_catalogue = CATALOGUE.read_bytes()
    catalogue = read_json(CATALOGUE)
    _require(byte_fingerprint(CATALOGUE.read_bytes()) == byte_fingerprint(raw_catalogue), "CATALOGUE_CHANGED_DURING_READ")
    _require(catalogue["catalogue_fingerprint"] == fingerprint({k: v for k, v in catalogue.items() if k != "catalogue_fingerprint"}),
             "CATALOGUE_FINGERPRINT")
    materials, inputs = [], []
    for path in sorted(MATERIALS.glob("*.jsonl")):
        raw = path.read_bytes()
        relative = str(path.relative_to(ROOT)).replace("\\", "/")
        for line in raw.decode("utf-8-sig").splitlines():
            if line.strip():
                materials.append((json.loads(line), relative))
        _require(path.read_bytes() == raw, "MATERIAL_CHANGED_DURING_READ: " + relative)
        inputs.append({"path": relative, "file_fingerprint": byte_fingerprint(raw)})
    return catalogue, materials, {"catalogue_path": str(CATALOGUE.relative_to(ROOT)).replace("\\", "/"),
        "catalogue_file_fingerprint": byte_fingerprint(raw_catalogue), "material_files": inputs}


def join_inventory(catalogue, materials):
    """Retain even material-only rows explicitly, rejecting stale or aliased refs."""
    sources = {source["source_id"]: source for source in catalogue["sources"]}
    _require(len(sources) == len(catalogue["sources"]) and set(sources) == set(SOURCES), "CATALOGUE_SOURCE_INVENTORY")
    inventory = {}
    for row in catalogue["occurrences"]:
        oid, sid = row["occurrence_id"], row["source_id"]
        _require(sid in sources and row["source_path"] == sources[sid]["source_path"] == sid
                 and row["file_fingerprint"] == sources[sid]["file_fingerprint"]
                 and oid == occurrence_id(sid, row["pointer"]) and oid not in inventory, "CATALOGUE_OCCURRENCE_IDENTITY")
        inventory[oid] = {"catalogue": row, "material": None, "material_file": None, "catalogue_member": True}
    _require(canonical_json(dict(sorted(Counter(v["catalogue"]["category"] for v in inventory.values()).items()))) == canonical_json(catalogue["counts"]), "CATALOGUE_COUNTS")
    seen = set()
    for raw, path in materials:
        ref = raw["source_ref"]
        oid, sid = ref["bp_b_occurrence_id"], ref["source_path"]
        _require(sid in sources and oid == occurrence_id(sid, ref["pointer"]) and oid not in seen, "MATERIAL_OCCURRENCE_IDENTITY")
        seen.add(oid)
        if oid not in inventory:
            row = {"occurrence_id": oid, "source_id": sid, "source_path": sid, "pointer": ref["pointer"],
                   "file_fingerprint": ref["file_fingerprint"], "value_fingerprint": ref["value_fingerprint"],
                   "category": raw["category_from_bp_b"], "label": raw["label"], "context": raw["context_from_bp_b"]}
            inventory[oid] = {"catalogue": row, "material": None, "material_file": None, "catalogue_member": False}
        item = inventory[oid]
        row = item["catalogue"]
        _require(all(ref[k] == row[k] for k in ("source_path", "pointer", "file_fingerprint", "value_fingerprint"))
                 and ref["file_fingerprint"] == sources[sid]["file_fingerprint"]
                 and raw["category_from_bp_b"] == row["category"] and raw["label"] == row["label"]
                 and canonical_json(raw["context_from_bp_b"]) == canonical_json(row["context"]), "MATERIAL_CATALOGUE_MISMATCH")
        item.update(material=raw, material_file=path)
    return sorted(inventory.values(), key=lambda item: (item["catalogue"]["source_id"], item["catalogue"]["pointer"]))


def source_snapshot(pack, source):
    """Audit an absent catalogue revision without adding it to a selected pin."""
    sid, expected = source["source_id"], source["file_fingerprint"]
    _require(sid in SOURCES and source["source_path"] == sid, "SOURCE_ALLOWLIST")
    installed_fingerprint = None
    try:
        raw = pack.source_bytes(sid)
    except ValueError as error:
        if getattr(error, "code", None) != "UNKNOWN_SOURCE":
            raise
    else:
        installed_fingerprint = byte_fingerprint(raw)
        if installed_fingerprint == expected:
            return read_source_bytes(raw), {"source_id": sid, "source_path": sid, "file_fingerprint": expected,
                "runtime_status": "installed_verified", "runtime_installed": True, "value_authority": "selected_runtime_pinned_source_bytes"}
    path = ROOT / sid
    document, actual = read_source(path)
    _require(actual == expected and byte_fingerprint(path.read_bytes()) == expected, "SOURCE_CATALOGUE_REVISION_CHANGED: " + sid)
    return document, {"source_id": sid, "source_path": sid, "file_fingerprint": expected, "runtime_status": "not_installed",
        "runtime_installed": False, "installed_file_fingerprint": installed_fingerprint,
        "gap": "source_missing_from_pin" if installed_fingerprint is None else "catalogue_revision_not_in_pin",
        "value_authority": "verified_repository_catalogue_source_only"}


def _bindings(pack, category, row, ids, source_installed):
    executable = []
    if not source_installed:
        return executable
    for did in ids:
        try:
            op = pack.operation(did)
        except ValueError:
            continue
        executable.append({"definition_id": did, "operation": op})
    # These are explicit implemented source adapters, not label-keyword matches.
    if category == "equipment_weapons":
        executable.append({"definition_id": "action.attack.weapon", "operation": pack.operation("action.attack.weapon")})
    if category in ("monster", "monster_attack") and row["pointer"].split("/")[1] == "僵尸":
        executable.append({"definition_id": "action.monster.attack", "operation": pack.operation("action.monster.attack")})
    if category == "equipment_gear" and row["pointer"] == "/gear/治疗药水":
        executable += [{"definition_id": did, "operation": pack.operation(did)} for did in ("action.item.drink", "action.item.feed")]
    return list({x["definition_id"]: x for x in executable}.values())


def build_ledger(pack):
    catalogue, materials, provenance = load_inventory()
    inventory = join_inventory(catalogue, materials)
    source_cache, source_status = {}, {}
    for source in catalogue["sources"]:
        source_cache[source["source_id"]], status = source_snapshot(pack, source)
        source_status[source["source_id"]] = status
    definitions = pack.definitions
    mapping = defaultdict(list)
    for did in definitions:
        for occurrence in pack.policy(did)["source_occurrence_ids"]:
            mapping[occurrence].append(did)
    records = []
    for item in inventory:
        row, raw = item["catalogue"], item["material"]
        sid, category, oid = row["source_id"], row["category"], row["occurrence_id"]
        actual = resolve_pointer(source_cache[sid], row["pointer"])
        value = source_canonical(actual)
        _require(value_fingerprint(actual) == row["value_fingerprint"], "SOURCE_VALUE_CHANGED: " + sid + "#" + row["pointer"])
        if raw:
            _require(raw["source_value_canonical"] == value, "MATERIAL_VALUE_CHANGED: " + oid)
        installed = source_status[sid]["runtime_installed"]
        ids = sorted(mapping[oid])
        executable = _bindings(pack, category, row, ids, installed)
        monster = category in ("monster", "monster_attack")
        environment = category.startswith("environment_") or category.startswith("encounter_")
        budget_only = category in ("class_parameter", "class_table_row", "resource_declaration")
        grant = ("missing_scene_or_encounter_instantiation" if environment else
                 "pc_known_spell_selection_required" if category == "spell" and executable else
                 "equipped_source_weapon_required" if category == "equipment_weapons" else
                 "zombie_source_adapter_only" if monster and executable else
                 "held_item_resource_required" if category == "equipment_gear" and executable else
                 "partial_budget_derivation_only" if budget_only else "missing_or_not_yet_audited")
        definition_ids = sorted(set(ids) | {b["definition_id"] for b in executable})
        record = {
            "occurrence_id": oid, "category": category, "label": row["label"], "context": row["context"],
            "inventory": {"catalogue_member": item["catalogue_member"], "material_present": raw is not None,
                          "origin": "catalogue_and_material" if raw and item["catalogue_member"] else "catalogue_only" if item["catalogue_member"] else "material_only"},
            "source": {"source_id": sid, "source_path": sid, "pointer": row["pointer"], "file_fingerprint": row["file_fingerprint"],
                "value_fingerprint": row["value_fingerprint"], "bp_b_occurrence_id": oid, "material_file": item["material_file"],
                "value_verified": True, "value_canonical_json": value, **source_status[sid]},
            "authored_recipes": raw["authored_recipe_references"] if raw else [],
            "installed_definition_ids": ids,
            "definition": {"status": "installed" if definition_ids else "missing", "ids": definition_ids,
                           "policy_occurrence_binding_ids": ids, "source_adapter_ids": sorted({b["definition_id"] for b in executable} - set(ids))},
            "executable_bindings": executable,
            "resolver": {"status": "installed_binding_pending_occurrence_case" if executable else "missing", "bindings": executable,
                         "per_occurrence_execution_evidence": []},
            "grant": {"status": grant, "evidence": [] if environment else ["service/combat_runtime/actors.py", "service/combat_rules/bp_b/resources.py"],
                      "per_occurrence_grant_evidence": []},
            "entry": {"service": "closed_command_dispatch_present" if executable else "unavailable",
                      "native_ui": "unavailable_no_occurrence_binding" if environment and not executable else "not_verified_per_occurrence",
                      "normal_game": "unavailable_no_occurrence_binding" if environment and not executable else "not_verified_per_occurrence"},
            "recovery": {"status": "missing_per_occurrence_restore_evidence",
                         "common_transaction": "installed" if executable else "not_applicable_until_executable",
                         "per_occurrence_restart_evidence": []},
            "modes": {mode: {"coverage_class": "direct_binding" if mode == "map" and executable else "missing",
                "status": "direct_binding_needs_entry_and_case_evidence" if mode == "map" and executable else "missing_runtime_integration" if mode == "abstract" else "missing_execution",
                "real_abstract_adjudication": False, "fully_demonstrated": False, "per_occurrence_case_evidence": []} for mode in ("map", "abstract")},
            "completion": "incomplete",
            "gaps": (["abstract_spatial_execution", "normal_game_entry_evidence", "per_occurrence_recovery"] if executable else
                     ["executable_semantic_recipe", "resolver", "grant_and_entry", "mode_execution", "recovery_evidence"]),
        }
        if raw is None:
            record["gaps"].append("source_material_and_authored_semantic_recipe")
        if not installed:
            record["gaps"].append("catalogue_source_revision_not_installed")
        if not item["catalogue_member"]:
            record["gaps"].append("missing_catalogue_occurrence")
        records.append(record)
    assert len({x["occurrence_id"] for x in records}) == len(records), "Duplicate source occurrence"
    counts = Counter(x["category"] for x in records)
    assert counts["spell"] == 515 and counts["monster"] == 11, "Required source scope was changed"
    maps = []
    dependencies = pack.installation["active"]["dependencies"]
    for mid in ("compass_rose", "seagrow", "observatory", "dragons_rest"):
        author = ROOT / "authoring/stormwreck/combat_v1/geometry" / (mid + ".author.json")
        maps.append({"map_id": mid, "author_source": str(author.relative_to(ROOT)).replace("\\", "/"),
                     "source_present": author.is_file(), "source_fingerprint": byte_fingerprint(author.read_bytes()),
                     "author_source_runtime_status": "installed_verified" if any(d["content_fingerprint"] == byte_fingerprint(author.read_bytes()) for d in dependencies) else "not_installed",
                     "compiler": "service/combat_content/maps/stormwreck_v1/api.py:load_map",
                     "map_runtime": "layered_training_only" if mid == "compass_rose" else "compiler_present_formal_runtime_pending",
                     "abstract_runtime": "missing", "normal_discovery_entry": "pending", "completion": "incomplete",
                     "scope": "Author/compiler summary only; does not replace any catalogue occurrence or demonstrate formal entry/recovery"})
    catalogue_only = [r for r in records if r["inventory"]["origin"] == "catalogue_only"]
    result = {"schema": "t064.content-coverage/2", "content_pin": pack.pin,
              "method": "Full BP-B catalogue primary set joined with all material references, verified actual pinned/repository source bytes and values, exact policy IDs and explicit code adapters. No label/GM inference or map-summary substitution.",
              "inputs": {**provenance, "catalogue_fingerprint": catalogue["catalogue_fingerprint"], "sources": list(source_status.values())},
              "inventory": {"catalogue_occurrences": len(catalogue["occurrences"]), "material_occurrences": len(materials),
                  "catalogue_without_material": len(catalogue_only), "catalogue_without_material_categories": dict(sorted(Counter(r["category"] for r in catalogue_only).items())),
                  "material_only_occurrences": sum(not r["inventory"]["catalogue_member"] for r in records),
                  "missing_catalogue_occurrence_ids": sorted(set(r["occurrence_id"] for r in catalogue["occurrences"]) - {r["occurrence_id"] for r in records})},
              "counts": {"occurrences": len(records), "source_categories": dict(sorted(counts.items())),
                         "spells_with_installed_executor": sum(bool(x["executable_bindings"]) for x in records if x["category"] == "spell"),
                         "creatures_with_installed_executor": sum(bool(x["executable_bindings"]) for x in records if x["category"] == "monster"),
                         "weapons_with_source_driven_executor": sum(bool(x["executable_bindings"]) for x in records if x["category"] == "equipment_weapons"),
                         "mode_coverage": {mode: {"direct_binding": sum(r["modes"][mode]["coverage_class"] == "direct_binding" for r in records),
                             "real_abstract_adjudication": 0, "missing_execution": sum(r["modes"][mode]["coverage_class"] == "missing" for r in records),
                             "fully_demonstrated": 0} for mode in ("map", "abstract")},
                         "fully_demonstrated_occurrences": 0}, "records": records, "maps": maps}
    result["ledger_fingerprint"] = fingerprint(result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="New isolated evidence directory; existing output is refused")
    args = parser.parse_args()
    output = args.output.resolve()
    if not output.is_relative_to(ROOT) or output.exists():
        parser.error("Use a new output directory inside this repository")
    output.mkdir(parents=True)
    pack = build_installation(output_root=output / "packs")
    ledger = build_ledger(pack)
    (output / "coverage.json").write_text(json.dumps(ledger, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (output / "catalogue-only.json").write_text(json.dumps([r for r in ledger["records"] if r["inventory"]["origin"] == "catalogue_only"], ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    summary = {"content_pin": pack.pin, "counts": ledger["counts"], "inventory": ledger["inventory"], "maps": ledger["maps"], "ledger_fingerprint": ledger["ledger_fingerprint"]}
    (output / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"output": str(output), **{k: summary[k] for k in ("counts", "inventory", "ledger_fingerprint")}}, ensure_ascii=False))


if __name__ == "__main__":
    main()
