"""Small source-backed initial capability set, compiled by fixed code only."""
from copy import deepcopy
import json
from pathlib import Path

from service.combat_rules.bp_b.catalogue import resolve_pointer, value_fingerprint
from service.combat_rules.validator import definition_content_fingerprint, fingerprint
from .contracts import need

ROOT = Path(__file__).absolute().parents[2]
GHOUL_PATH = ROOT / "service/combat_content/source_recipes/templates/stormwreck/stormwreck_ghoul.json"
ACTIONS = {"action.move": "move", "action.attack.weapon": "attack", "action.strike.weapon": "attack",
           "action.opportunity": "opportunity", "action.end_turn": "end_turn"}


def source_material(base):
    ghoul = json.loads(GHOUL_PATH.read_text(encoding="utf8"))
    need(ghoul["editorial_template_key"] == "stormwreck_ghoul", "COMMON_SOURCE", "Exact approved ghoul source required")
    for ref in ghoul["source_refs"]:
        raw = base.source_bytes(ref["source_path"])
        need("sha256:" + __import__("hashlib").sha256(raw).hexdigest() == ref["file_fingerprint"], "COMMON_SOURCE", "Ghoul source bytes differ")
        need(value_fingerprint(resolve_pointer(json.loads(raw), ref["pointer"])) == ref["value_fingerprint"], "COMMON_SOURCE", "Ghoul original occurrence differs")
    claw = next(a for a in ghoul["actions"] if a["editorial_action_key"] == "claw")
    need(claw["attack_bonus"] == 4 and claw["damage_parts"] == [{"dice": "2d4+2", "damage_type": "slashing"}]
         and ghoul["reference_statistics"]["speed_ft"]["walk"] == 30, "COMMON_SOURCE", "Closed approved claw recipe differs")
    return {"ghoul": ghoul, "ghoul_fingerprint": fingerprint(ghoul)}


def compile_content(legacy):
    definitions, policies = {}, {}
    for did, operation in ACTIONS.items():
        d, p = legacy.definition(did), legacy.policy(did)
        d.pop("rules", None)
        if did == "action.move":
            d["target"].update(selection="entities", min_targets=1, max_targets=1)
            d["cost_templates"][0]["rule_ref"] = "cost.common_movement.v1"
        d["status"].update(entry="available")
        d["effects"] = [{**e, "resolver_id": "common." + operation + ".v1"} for e in d["effects"]]
        definitions[did], policies[did] = d, p
    return definitions, policies, deepcopy(ACTIONS)
