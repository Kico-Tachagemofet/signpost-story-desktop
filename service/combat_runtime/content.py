"""Closed trusted resolver bindings and explicit adopted source recipes.

JSON never chooses an import, expression or state patch. An enabled definition
has one operation implemented by this version's executor and pinned source data.
"""
from copy import deepcopy
import json

from service.combat_rules.bp_b.catalogue import read_source, resolve_pointer, value_fingerprint
from service.combat_rules.validator import fingerprint

from .common import require

BASE_OPERATIONS = {
    "action.move": "move", "action.jump": "jump", "action.stand": "stand",
    "action.attack.weapon": "attack", "action.strike.weapon": "attack",
    "action.attack.weapon.jiaobei": "attack", "action.strike.weapon.jiaobei": "attack",
    "action.offhand": "offhand", "action.offhand.jiaobei": "offhand",
    "action.opportunity": "opportunity", "action.opportunity.jiaobei": "opportunity",
    "action.dash.main": "budget", "action.dash.bonus": "budget", "action.action_surge": "budget",
    "action.disengage.main": "disengage", "action.disengage.bonus": "disengage",
    "action.item.drink": "family.restore_hp", "action.item.feed": "family.restore_hp",
    "action.interact.free": "door", "action.interact.main": "door",
    "action.cutting_words": "cutting_words", "action.end_turn": "end_turn",
}
SPELL_OPERATIONS = {
    "魔法飞弹": "magic_missile", "治疗真言": "family.restore_hp", "疗伤术": "family.restore_hp",
    "不谐低语": "dissonant_whispers", "法术反制": "counterspell", "护盾术": "shield",
    "火焰箭": "fire_bolt", "迷踪步": "misty_step", "匕首之云": "cloud_daggers",
}
RECIPE_KEYS = {
    "dagger_attack", "healing_word", "fire_bolt_bg3", "magic_missile_bg3",
    "dissonant_whispers_bg3", "ghoul_claw", "cutting_words_legacy", "uncanny_dodge",
    "counterspell", "shield_bg3", "sneak_attack_bg3_quota", "misty_step", "cloud_daggers",
    "thief_reflexes_17", "thief_bonus_merge", "bard_font", "channel_namespaces",
    "monk_ki_bg3", "healing_potion", "haste_bg3_normal", "lay_on_hands_bg3",
}


def capture_recipes(directory, base):
    """Development-only copy of explicit author decisions, never a live catalogue."""
    chosen = {}
    for path in sorted((directory / "recipes").glob("*.json")):
        document = json.loads(path.read_text(encoding="utf-8"))
        for recipe in document["recipes"]:
            if recipe["editorial_key"] in RECIPE_KEYS:
                require(recipe["editorial_key"] not in chosen, "RECIPE_DUPLICATE", "Duplicate editorial recipe")
                for ref in recipe["source_refs"]:
                    source = read_source_bytes(base.source_bytes(ref["source_path"]))
                    require(value_fingerprint(resolve_pointer(source, ref["pointer"])) == ref["value_fingerprint"],
                            "RECIPE_STALE", "Adopted recipe no longer matches the actually installed source")
                chosen[recipe["editorial_key"]] = deepcopy(recipe)
    require(set(chosen) == RECIPE_KEYS, "RECIPE_MISSING", "Required adopted source recipe is absent")
    decisions = json.loads((directory / "decisions/high-level-resource-proposals.json").read_text(encoding="utf-8"))
    require(decisions["review_state"] == "ROOT_APPROVED_AUTHOR_EXTENSION_NOT_MECHANICALLY_TESTED",
            "RECIPE_APPROVAL", "High-level resource adoption requires the explicit author approval")
    template = json.loads((directory / "templates/stormwreck/stormwreck_zombie_2014.json").read_text(encoding="utf-8"))
    require(template["editorial_template_key"] == "stormwreck_zombie_2014", "TEMPLATE_REQUIRED", "Only the independently source-approved zombie template is installed in this version")
    for ref in template["source_refs"]:
        source = read_source_bytes(base.source_bytes(ref["source_path"]))
        require(value_fingerprint(resolve_pointer(source, ref["pointer"])) == ref["value_fingerprint"], "TEMPLATE_STALE", "Template lost its pinned original source relation")
    return {"format_version": "1.0.0", "recipes": chosen, "resource_adoption": decisions, "templates": {"stormwreck_zombie_2014": template}}


def read_source_bytes(raw):
    from decimal import Decimal
    return json.loads(raw.decode("utf-8-sig"), parse_float=Decimal)


def source_adoption(recipe_key):
    return {"source_id": "source.runtime." + recipe_key, "kind": "data_correction",
            "reference": "service/combat_runtime/data/adopted-recipes.json#" + recipe_key,
            "adopted_revision": "T057-K3-B-1.1.0", "observed_on": "2026-10-21",
            "difference_summary": "Explicit adopted source recipe; resolver and checks are versioned in the same physical installation",
            "acceptance_case_ids": ["runtime." + recipe_key]}


def compile_content(base, adopted):
    definitions, policies = base.definitions, {k: base.policy(k) for k in base.definitions}
    operations = dict(BASE_OPERATIONS)
    for definition in definitions.values():
        if definition["display_name"] in SPELL_OPERATIONS:
            operations[definition["definition_id"]] = SPELL_OPERATIONS[definition["display_name"]]
    # A reaction window is not itself a reaction cost. Sneak uses one source quota.
    for name, operation, kind, capability in (("action.uncanny_dodge", "uncanny_dodge", "reaction", "uncanny_dodge"),
                                             ("action.sneak_attack", "sneak_attack", "limited_use", "sneak_attack")):
        d = deepcopy(definitions["action.cutting_words"])
        d.update(definition_id=name, display_name="诡谲闪避" if operation == "uncanny_dodge" else "偷袭追加",
                 definition_version="1.0.0", cost_templates=[deepcopy(d["cost_templates"][0])])
        d["cost_templates"][0].update(cost_id="cost." + kind, kind=kind)
        d["cost_templates"][0]["resource_selector"] = {"type": "selected_grant", "choice_index": 0}
        d["checks"] = []
        definitions[name] = d
        policies[name] = {**deepcopy(policies["action.cutting_words"]), "required_capability": capability, "class_pool": None}
        operations[name] = operation
    # Monster Multiattack is a separately named statblock recipe, never PC Extra Attack.
    d = deepcopy(definitions["action.attack.weapon"])
    d.update(definition_id="action.monster.attack", display_name="生物来源攻击", definition_version="1.0.0")
    definitions[d["definition_id"]] = d
    policies[d["definition_id"]] = {**deepcopy(policies["action.attack.weapon"]), "operation": "spend", "first_attack": False}
    operations[d["definition_id"]] = "monster_attack"
    d = deepcopy(definitions["action.end_turn"])
    d.update(definition_id="action.turn_start_hook", display_name="本人回合开始效果", tags=["engine_only"])
    definitions[d["definition_id"]] = d
    policies[d["definition_id"]] = {**deepcopy(policies["action.end_turn"]), "operation": "spend"}
    operations[d["definition_id"]] = "start_hooks"
    # C6 uses closed installed actions with ordinary fixed movement/interaction
    # CostTemplates. No charged zero-length PathSegment or arbitrary patch.
    from service.combat_content.maps.stormwreck_v1.layered2d import declarations
    for scenario in declarations().values():
        for connection in scenario["connections"]:
            d = deepcopy(definitions["action.end_turn"])
            d.update(definition_id="action.connection." + connection["connection_id"], display_name=connection["label"],
                tags=["movement", "layer_connection"], precondition_rule_ids=["runtime.connection.v1"],
                cost_templates=[{**deepcopy(next(c for c in definitions["action.jump"]["cost_templates"] if c["kind"] == "movement")),
                                 "amount": connection["movement_cost_u"]}])
            definitions[d["definition_id"]] = d
            policies[d["definition_id"]] = {**deepcopy(policies["action.move"]), "operation": "spend"}
            operations[d["definition_id"]] = "layer_connection"
    d = deepcopy(definitions["action.interact.free"])
    d.update(definition_id="action.scene_interaction", display_name="场景简单交互", precondition_rule_ids=["runtime.scene_interaction.v1"])
    definitions[d["definition_id"]] = d
    policies[d["definition_id"]] = {**deepcopy(policies["action.interact.free"]), "operation": "spend"}
    operations[d["definition_id"]] = "scene_interaction"
    # Schema v1.1 remains the single shape authority. Implemented definitions get
    # explicit checks/timings before their content fingerprint is computed.
    for name, operation in operations.items():
        d = definitions[name]
        # The approved definition wire/semantic vocabulary remains1.0.0. Actual
        # implementation/body changes are selected by the full content pin and
        # definition body digest; old immutable content is never overwritten.
        d["definition_version"] = "1.0.0"
        d["status"] = {"catalogue": "present", "definition": "defined", "resolver": "implemented",
                       "entry": "available", "verification": "isolated"}
        d["effects"] = [{"effect_id": "runtime." + operation, "resolver_id": "runtime." + operation + ".v1",
                         "lifetime_rule_id": "runtime.lifetime.v1", "end_rule_ids": ["runtime.end.v1"]}]
        d["interruptible_phases"] = ["cost_commit", "after_attack_roll", "after_damage_roll", "before_hp_commit", "movement_boundary", "effect_apply"]
        if operation in ("magic_missile", "fire_bolt", "dissonant_whispers", "family.restore_hp", "cloud_daggers"):
            d["checks"] = [{"stage": "damage_roll", "method": "dice", "modifier_policy": "normal", "rule_ref": "runtime.damage.v1"}]
        if operation == "fire_bolt":
            d["checks"].insert(0, {"stage": "attack_roll", "method": "d20", "modifier_policy": "normal", "rule_ref": "runtime.spell_attack.v1"})
        if operation == "dissonant_whispers":
            d["checks"].insert(0, {"stage": "save_roll", "method": "d20", "modifier_policy": "normal", "rule_ref": "runtime.save.v1"})
        if operation in ("cutting_words", "sneak_attack"):
            d["checks"] = [{"stage": "damage_roll", "method": "dice", "modifier_policy": "normal", "rule_ref": "runtime." + operation + ".v1"}]
        if operation == "counterspell":
            d["checks"] = [{"stage": "ability_check", "method": "d20", "modifier_policy": "normal", "rule_ref": "runtime.counterspell.v1"}]
        if operation == "start_hooks":
            d["checks"] = [{"stage": "save_roll", "method": "d20", "modifier_policy": "normal", "rule_ref": "runtime.turnstart.survival.v1"},
                           {"stage": "damage_roll", "method": "dice", "modifier_policy": "normal", "rule_ref": "runtime.turnstart.area.v1"}]
        if operation in ("misty_step", "cloud_daggers"):
            d["target"] = {**d["target"], "selection": "point", "min_targets": 0, "max_targets": 0}
        if operation in ("counterspell", "shield", "uncanny_dodge", "cutting_words", "sneak_attack", "opportunity"):
            d["timing"] = ["reaction"]
        d["sources"].append(source_adoption(operation))
    # Runtime policies are data, but operation dispatch is this closed code table.
    return definitions, policies, operations
