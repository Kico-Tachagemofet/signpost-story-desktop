"""Frozen base action matrix -> closed definitions and bounded budget policies.

Descriptions without a resolver remain missing, including all legacy spells.
Only Dash and Action Surge are fully implemented *pure budget* effects here.
"""
from copy import deepcopy

from .. import CONTRACT_VERSION, DEFINITION_VERSION
from ..validator import fingerprint, rules_pin
from .catalogue import REPO, read_source, pointer, occurrence_id, value_fingerprint

DESIGN = "brainstorms/2026-10-19-独立文游软件研究/战斗模块完整设计草案.md"
SRD = "https://media.wizards.com/2023/downloads/dnd/SRD_CC_v5.1.pdf"


def source(kind="frozen_design", reference=DESIGN + " §3.4", difference="Adopted frozen BG3 normal matrix; effect integration is separate", case="matrix.base"):
    return {"source_id": "source." + kind, "kind": kind, "reference": reference,
            "adopted_revision": "T057-2026-10-21", "observed_on": "2026-10-21",
            "difference_summary": difference, "acceptance_case_ids": [case]}


def selected(kind, index=0, amount=1, *, cost_id=None, phase="cost_commit"):
    return {"cost_id": cost_id or "cost." + kind, "kind": kind,
            "resource_selector": {"type": "selected_grant", "choice_index": index},
            "calculation": "fixed", "amount": amount, "debit_phase": phase,
            "interruption_policy": "retain_paid", "rule_ref": "cost.fixed.v1"}


def dynamic(kind, rule, selector, *, cost_id=None, phase="cost_commit"):
    return {"cost_id": cost_id or "cost." + kind, "kind": kind, "resource_selector": selector,
            "calculation": "rule", "amount": None, "debit_phase": phase,
            "interruption_policy": "retain_paid", "rule_ref": "cost." + rule + ".v1"}


def actor_movement():
    return {"type": "actor", "namespace": "turn", "resource_id": "movement"}


def definition(identity, name, costs, *, target="self", tags=(), timing=("own_turn",),
               check=None, implemented=False, effect=None, sources=None):
    effect = effect or "effect." + identity
    return {"kind": "ActionDefinition", "contract_version": CONTRACT_VERSION,
            "definition_id": identity, "definition_version": DEFINITION_VERSION, "rules": rules_pin(),
            "display_name": name, "sources": sources or [source(case="matrix." + identity)],
            "status": {"catalogue": "present", "definition": "defined", "resolver": "implemented" if implemented else "missing",
                       "entry": "available" if implemented else "unavailable", "verification": "isolated" if implemented else "unverified"},
            "tags": list(tags), "precondition_rule_ids": ["precondition." + identity],
            "target": {"selection": target, "min_targets": 1 if target == "entities" else 0,
                       "max_targets": 1 if target == "entities" else 0, "area_shapes": [],
                       "spatial_rule_ids": ["spatial." + identity] if target in ("entities", "object", "path") else []},
            "timing": list(timing), "costs": [], "cost_templates": costs,
            "checks": [check] if check else [], "effects": [{"effect_id": effect,
                "resolver_id": "budget.dash.v1" if effect == "budget.dash" else "budget.action_surge.v1" if implemented else None,
                "lifetime_rule_id": "lifetime.turn" if implemented else "lifetime.pending_definition",
                "end_rule_ids": ["end.turn"] if implemented else ["end.pending_definition"]}],
            "interruptible_phases": ["cost_commit", "movement_boundary"] if "movement" in tags else ["cost_commit", "effect_apply"],
            "trigger_rule_ids": []}


def build_matrix(repo=REPO):
    definitions, policies = {}, {}

    def add(identity, name, costs, *, operation="spend", required=None, minimum_slot=0,
            class_pool=None, first_attack=False, matrix_row=None, **kwargs):
        d = definition(identity, name, costs, **kwargs)
        definitions[identity] = d
        policies[identity] = {"operation": operation, "required_capability": required,
                              "minimum_slot": minimum_slot, "class_pool": class_pool,
                              "first_attack": first_attack, "matrix_row": matrix_row or identity,
                              "known_spell_required": False, "roll_method": "d20" if d["checks"] else None,
                              "budget_supported": True, "source_occurrence_ids": []}

    d20 = {"stage": "attack_roll", "method": "d20", "modifier_policy": "normal", "rule_ref": "check.attack.d20"}
    ability = {"stage": "ability_check", "method": "d20", "modifier_policy": "normal", "rule_ref": "check.ability.d20"}
    add("action.move", "分段移动", [dynamic("movement", "path_movement", actor_movement(), phase="movement_boundary")], target="path", tags=("movement",), matrix_row="move")
    for identity, name, tag in (("weapon", "主手／远程攻击", "weapon_attack"), ("unarmed", "徒手攻击", "unarmed_attack"), ("throw", "投掷", "throw_attack")):
        add("action.attack." + identity, name, [selected("action")], target="entities", tags=(tag,), check=d20, first_attack=True, operation="begin_attack", matrix_row="attack" if identity != "throw" else "throw")
        add("action.strike." + identity, name + "（剩余击数）", [dynamic("attack", "attack_sequence", {"type": "attack_sequence"})], target="entities", tags=(tag,), timing=("attack_sequence",), check=d20, matrix_row="extra_attack")
    add("action.offhand", "副手攻击", [selected("bonus_action")], target="entities", tags=("weapon_attack", "offhand"), check=d20, matrix_row="offhand")
    for base, label in (("dash", "疾跑"), ("disengage", "脱离"), ("hide", "隐匿")):
        for suffix, kind in (("main", "action"), ("bonus", "bonus_action")):
            add("action." + base + "." + suffix, label + ("（主动作）" if suffix == "main" else "（灵巧动作）"),
                [selected(kind)], operation="dash" if base == "dash" else "spend",
                required="cunning_action" if suffix == "bonus" else None,
                tags=("movement",) if base == "dash" else (), check=ability if base == "hide" else None,
                implemented=base == "dash", effect="budget.dash" if base == "dash" else None, matrix_row=base)
    add("action.jump", "跳跃", [selected("bonus_action"), {**selected("movement", index=1, amount=10000), "resource_selector": actor_movement()}], target="path", tags=("movement", "jump"), matrix_row="jump")
    add("action.shove", "推撞", [selected("bonus_action")], target="entities", check=ability, matrix_row="shove")
    for identity, name, kind, target in (("drink", "喝药", "bonus_action", "self"), ("feed", "给人喂药", "action", "entities"), ("scroll", "使用卷轴", "action", "entities"), ("coat", "涂层／附魔物品", "bonus_action", "self")):
        add("action.item." + identity, name, [selected(kind), dynamic("item", "selected_item", {"type": "selected_item"})], target=target, matrix_row=identity,
            sources=[source(kind="5e_extension" if identity == "feed" else "frozen_design", difference="Feed uses action+item; scroll consumes item, never a spell slot; selected item carries actual effect", case="matrix.item." + identity)])
    add("action.weapon_set.switch", "切换已装备武器组", [], matrix_row="weapon_switch", timing=("free",))
    add("action.equip", "从背包重新装备", [selected("action")], target="object", matrix_row="equip")
    add("action.interact.free", "本回合简单交互", [selected("interaction")], target="object", matrix_row="interaction", operation="simple_interaction")
    add("action.interact.main", "额外交互", [selected("action")], target="object", matrix_row="interaction", operation="additional_interaction")
    for identity, label in (("help", "援助"), ("search", "搜索")):
        add("action." + identity, label, [selected("action")], target="entities" if identity == "help" else "none", check=ability if identity == "search" else None, matrix_row=identity)
    add("action.stand", "起身", [dynamic("movement", "stand_half_speed", actor_movement())], tags=("movement",), matrix_row="stand")
    extension = [source(kind="5e_extension", difference="Explicit software extension, not a native BG3 action; Ready trigger requires another reaction", case="matrix.extensions")]
    for identity, label in (("dodge", "闪避"), ("ready", "预备"), ("escape", "挣脱")):
        add("action." + identity, label, [selected("action")], target="self", sources=extension, check=ability if identity == "escape" else None, matrix_row=identity)
    add("action.grapple", "擒抱", [selected("action")], target="entities", tags=("grapple_extension",), check=ability, sources=extension, operation="begin_attack", first_attack=True, matrix_row="grapple")
    add("action.strike.grapple", "擒抱（剩余击数）", [dynamic("attack", "attack_sequence", {"type": "attack_sequence"})], target="entities", tags=("grapple_extension",), timing=("attack_sequence",), check=ability, sources=extension, matrix_row="grapple")
    add("action.ready.respond", "预备动作触发", [selected("reaction")], target="entities", timing=("reaction",), sources=extension, matrix_row="reaction")
    add("action.opportunity", "借机攻击", [selected("reaction")], target="entities", tags=("weapon_attack",), timing=("reaction",), check=d20, matrix_row="reaction")
    add("action.cutting_words", "锋锐言辞（尖刻话语）", [selected("reaction"), selected("class_resource", index=1)], target="entities", timing=("reaction",), required="cutting_words", class_pool=["class.Bard", "bardic_inspiration"], matrix_row="reaction",
        sources=[source(kind="legacy_custom", reference=DESIGN + " §3.3; classes5e.json#/Bard/subclasses/Lore/features/3/1", difference="Explicit alias: 尖刻话语=锋锐言辞; reduce attack/ability check/damage, never save; reaction plus Bardic Inspiration", case="matrix.cutting_words")])
    add("action.action_surge", "动作如潮", [selected("class_resource")], operation="action_surge", class_pool=["class.Fighter", "action_surge"], implemented=True, effect="budget.action_surge", matrix_row="action_surge")
    add("action.rage", "狂暴（有限次数）", [selected("bonus_action"), selected("class_resource", index=1)], class_pool=["class.Barbarian", "rages"], matrix_row="class_resource")
    add("action.rage.unlimited", "狂暴（20级无限）", [selected("bonus_action")], required="rage.unlimited", matrix_row="class_resource")
    for name, pool in (("Cleric", "channel_divinity"), ("Paladin", "channel_divinity"), ("Monk", "ki"), ("Druid", "wild_shape")):
        label, required = {"Cleric": ("维持生命（生命领域）", "cleric.life.preserve_life"),
                           "Paladin": ("神圣武器（奉献之誓）", "paladin.devotion.sacred_weapon"),
                           "Monk": ("疾风连击", "monk.flurry_of_blows"), "Druid": ("野性变形", "druid.wild_shape")}[name]
        add("action.class." + name.lower(), label, [selected("bonus_action" if name == "Monk" else "action"), selected("class_resource", index=1)],
            class_pool=["class." + name, pool], required=required, matrix_row="class_resource")
    definitions["action.cutting_words"]["trigger_rule_ids"] = ["trigger.after_attack_roll", "trigger.after_ability_check", "trigger.after_damage_roll"]
    add("action.end_turn", "结束个人回合", [], operation="end_turn", matrix_row="end_turn")

    # The same physical costs, distinct immutable check definition; never turn a
    # numeric buff into cup odds or let a d20 override the explicit method.
    for identity in list(definitions):
        if "attack_roll" not in [c["stage"] for c in definitions[identity]["checks"]]:
            continue
        alternate = identity + ".jiaobei"
        d = deepcopy(definitions[identity]); d["definition_id"] = alternate
        d["checks"] = [{"stage": "attack_roll", "method": "jiaobei", "modifier_policy": "no_probability_conversion", "rule_ref": "check.attack.jiaobei"}]
        definitions[alternate] = d
        policies[alternate] = {**deepcopy(policies[identity]), "roll_method": "jiaobei"}

    spells, _ = read_source(repo / "spells5e.json")
    for name, raw in spells.items():
        if name.startswith("_"):
            continue
        identity = "spell." + fingerprint({"name": name})[7:31]
        cast = raw.get("cast", "")
        timing = "reaction" if cast.startswith("1反应") else "own_turn" if cast in ("1动作", "1附赠动作") else "out_of_combat"
        kind = "reaction" if timing == "reaction" else "bonus_action" if cast == "1附赠动作" else "action"
        costs = [selected(kind)] if timing != "out_of_combat" else []
        if raw["level"] > 0:
            costs.append(dynamic("spell_slot", "selected_slot", {"type": "selected_slot"}))
        d = definition(identity, name, costs, tags=("spell", "spell_level." + str(raw["level"])), target="entities", timing=(timing,),
                       sources=[source(kind="bg3_reference" if name == "不谐低语" else "5e_extension", reference="spells5e.json#" + pointer(name),
                                       difference="Frozen BG3 Dissonant Whispers: frightened+cannot_move, no forced reaction flee" if name == "不谐低语" else "Legacy library entry retained; no inferred zero effect from missing type; missing effect recipe/resolver", case="spell.inventory")])
        d["status"]["definition"] = "pending"
        definitions[identity] = d
        policies[identity] = {"operation": "spend", "required_capability": None, "minimum_slot": raw["level"], "class_pool": None,
                              "first_attack": False, "matrix_row": "spell", "known_spell_required": True, "roll_method": None,
                              "budget_supported": timing != "out_of_combat", "source_occurrence_ids": [occurrence_id("spells5e.json", pointer(name))]}
    return list(definitions.values()), policies


def build_rule_data(repo=REPO):
    classes, class_hash = read_source(repo / "classes5e.json")
    races, race_hash = read_source(repo / "races5e.json")
    return {"format_version": "1.0.0", "rules_variant": "BG3_normal_frozen_T057",
            "level_scope": "Open source levels1..20 retained; levels13..20 are explicit 5e extensions, not native BG3 level-cap behavior",
            "classes": {k: v for k, v in classes.items() if not k.startswith("_")},
            "races": {k: {"speed_u": v["speed"] * 1000, "subraces": list(v.get("subraces", {}))} for k, v in races.items() if not k.startswith("_")},
            "full_slots": classes["Bard"]["spell_slots"],
            "monk_speed_bonus_u": {"2": 10000, "6": 15000, "10": 20000, "14": 25000, "18": 30000},
            "source_bytes": {"classes5e.json": class_hash, "races5e.json": race_hash},
            "extra_turn_sources": {"thief.reflexes": {
                "source_occurrence_id": occurrence_id("classes5e.json", "/Rogue/subclasses/Thief/features/17/0"),
                "source_value_fingerprint": value_fingerprint(classes["Rogue"]["subclasses"]["Thief"]["features"]["17"][0]),
                "source_path": "classes5e.json", "pointer": "/Rogue/subclasses/Thief/features/17/0",
                "kind": "5e_extension", "reference": "https://www.dndbeyond.com/sources/dnd/basic-rules-2014/classes#ThiefsReflexes",
                "minimum_level": 17, "first_round_only": True, "uses_per_combat": 1, "initiative_offset": -10, "surprised_allowed": False}},
            "sources": [source(), source(kind="data_correction", reference=SRD + " p8,p13,p58", difference="Rage20 unlimited, Bard5 short rest, multiclass ordinary/pact pools; old sentinel/schema bugs are not house rules", case="resources.corrections"),
                        source(kind="bg3_reference", reference="https://bg3.wiki/w/index.php?title=Spells&oldid=433193#Spellcasting",
                               difference="Adopted fixed revision: sum supported full/half caster fractions then floor once for multiclass ESL; single Spellcasting class retains its own table; Pact Magic remains independent",
                               case="resources.multiclass_fraction_sum")],
            "policies": {"extra_attack": "maximum_not_sum", "haste": "normal_extra_action_full_attack_sequence", "surge": "once_per_turn_short_rest_uses",
                         "bonus_spell": "multiple_leveled_spells_allowed_when_separate_costs_paid", "thief": "fast_hands_and_legacy_same_stacking_key",
                         "jump": "bonus1_movement10000_cost_commit_retain_paid_separate_from_arc_length", "cutting_words": "attack_check_damage_not_save",
                         "dissonant_whispers": "frightened_cannot_move_no_reaction_flee", "combat_end": "end_all_concentration_preserve_other_scene_state"}}
