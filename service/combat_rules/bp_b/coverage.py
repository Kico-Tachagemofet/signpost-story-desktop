"""The sole per-occurrence status ledger, derived from inventory + actual pack.

K4 recipe materials may link sources; they do not alter availability here.
"""
from collections import Counter
from copy import deepcopy
import json

from ..validator import fingerprint
from .catalogue import OUTPUT, byte_fingerprint
from .loader import PackError


def build_coverage(catalogue, pack):
    for source in catalogue["sources"]:
        if source["file_fingerprint"] != byte_fingerprint(pack.source_bytes(source["source_id"])):
            raise PackError("CATALOGUE_SOURCE_STALE", "Catalogue and installed pack use different source snapshots")
    definitions = pack.definitions
    policies = {key: pack.policy(key) for key in definitions}
    mapped = {}
    for identity, policy in policies.items():
        for occurrence in policy["source_occurrence_ids"]:
            mapped.setdefault(occurrence, []).append(identity)
    records = []
    for occurrence in catalogue["occurrences"]:
        ids = mapped.get(occurrence["occurrence_id"], [])
        category, path = occurrence["category"], occurrence["pointer"]
        adapter = "none"
        if category in ("resource_declaration", "class_table_row", "class_parameter") and any(
                part in path for part in ("/resources", "/spell_slots", "/pact_slots", "/pact_slot_level", "/attacks_per_action", "/caster", "/bardic_die")):
            adapter = "supported_budget_only" if "/bardic_die" not in path else "pending_effect_recipe"
        if category in ("class", "subclass", "race"):
            adapter = "partial_see_derivation_scope"
        if path == "/Rogue/subclasses/Thief/features/17/0" and occurrence["source_id"] == "classes5e.json":
            adapter = "supported_extra_turn_permission_not_initiative_scheduler"
        definition_status = "pending" if not ids else "defined" if all(definitions[i]["status"]["definition"] == "defined" for i in ids) else "pending"
        family = "spell_recipe_unclassified" if category == "spell" else "resource_budget" if adapter.startswith("supported") else "world_geometry" if category.startswith("environment") else "equipment_item" if category.startswith("equipment") else "actor_feature" if category in ("class_feature", "subclass_feature", "race_feature", "subrace_feature", "background_feature", "feat", "feat_mechanic") else "source_container_or_parameter"
        record = {**{key: deepcopy(occurrence[key]) for key in ("occurrence_id", "source_id", "source_path", "pointer", "file_fingerprint", "value_fingerprint", "category", "label")},
                  "catalogue": "present", "action_definition_ids": ids, "definition": definition_status,
                  "resolver": "missing", "entry": "unavailable", "verification": "unverified",
                  "effect_families": [family], "family_status": "provisional_grouping_pending_K4_recipe",
                  "rule_dependencies": ["dnd.bg3.normal.1.0.0", "source_snapshot", "K4.effect_recipe"],
                  "target_dependencies": [definitions[i]["target"] for i in ids] if ids else ["pending_K4_recipe"],
                  "cost_dependencies": sorted({c["rule_ref"] for i in ids for c in definitions[i]["cost_templates"]}) if ids else ["pending_K4_recipe"],
                  "budget_adapter": adapter, "inventory_evidence": ["test_inventory_complete_and_recipe_freshness"],
                  "budget_evidence": ["test_all_class_subclass_levels_derive_without_granting_unselected_subclasses"] if adapter.startswith("supported") else [],
                  "effect_evidence": [],
                  "next_owner": "K4 recipe then K3 effect resolver; K5 entry after actual integration"}
        records.append(record)
    matrix = [{"definition_id": key, "display_name": d["display_name"], **deepcopy(d["status"]),
               "budget_supported": policies[key]["budget_supported"], "matrix_row": policies[key]["matrix_row"],
               "source_occurrence_ids": policies[key]["source_occurrence_ids"]} for key, d in definitions.items()]
    result = {"format_version": "1.0.0", "rules": pack.pin, "catalogue_fingerprint": catalogue["catalogue_fingerprint"],
              "role": "Source inventory, budget adaptation, effect resolver and application entry are separate axes",
              "owner_boundaries": {"K3": "authoritative effects, timing, transaction/CAS/recovery", "K4": "exact source recipes and map/content adapters",
                                   "K5": "full action menu/disabled reasons and actual UI/live smoke", "K6": "approved scoped temporary adjudication manifests",
                                   "K7": "AI/autonomous selection through identical budget/effect guards"},
              "counts": {"occurrences": len(records), "definitions": len(definitions),
                         "definition_status": dict(Counter(d["status"]["definition"] for d in definitions.values())),
                         "entry_status": dict(Counter(d["status"]["entry"] for d in definitions.values())),
                         "source_categories": catalogue["counts"]}, "occurrences": records, "definition_coverage": matrix}
    result["coverage_fingerprint"] = fingerprint(result)
    return result


def write_coverage(catalogue, pack, output=OUTPUT):
    result = build_coverage(catalogue, pack)
    output.mkdir(parents=True, exist_ok=True)
    (output / "coverage-v1.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return result
