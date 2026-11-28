"""Trusted source actors and the first fully bound ghoul claw recipe."""
from copy import deepcopy

from service.combat_rules.bp_b import resources as bp
from service.combat_rules.validator import fingerprint
from service.combat_runtime import actors as old_actors, bridge as old_bridge, weapons
from service.combat_runtime.physical_profiles import pc_template
from .contracts import need, closed, exact, uint, identity


def pc(name, unit, pack, scope, combat_id):
    need(type(unit) is dict and all(type(unit.get(k)) is int for k in ("hp", "ac"))
         and all(type(unit[k]) is int for k in ("max", "temp_hp", "init", "spell_dc", "spell_mod") if k in unit),
         "PARTY_PROFILE", "Exact saved integer body facts required; no implicit numeric conversion")
    build = unit.get("build")
    need(type(build) is dict and type(build.get("classes")) is list and bool(build["classes"])
         and all(type(c) is dict and type(c.get("level")) is int and 1 <= c["level"] <= 20 for c in build["classes"]),
         "PARTY_PROFILE", "Exact source class levels required")
    scores = build.get("scores")
    need(type(scores) is dict and set(scores) == set(old_bridge.ABILITY_KEYS)
         and all(type(v) is int and 1 <= v <= 30 for v in scores.values()), "PARTY_PROFILE", "All six exact source ability scores required")
    need(type(unit.get("saves", {})) is dict and all(k in old_bridge.SAVE_KEYS and type(v) is int for k, v in unit.get("saves", {}).items()),
         "PARTY_PROFILE", "Typed source save modifiers required")
    need(build.get("attack_mode", "d20") == "d20", "MISSING_RESOLVER", "This initial common profile only implements d20 source attacks")
    profile = old_bridge.pc_profile(name, unit, pack)
    template = pc_template(profile, pack)
    body = old_bridge.pc_body(unit, profile, pack, unit.get("equipment"), template)
    return old_actors.pc_actor(profile, pack, scope=scope, combat_id=combat_id,
        turn_token=identity("common.turn", [combat_id, 1, profile["actor_id"]]), body=body)


def ghoul(actor_id, pack, scope, combat_id):
    source = pack.source_material["ghoul"]
    stats, defenses, physical = source["reference_statistics"], source["defenses"], source["physical_body"]
    profile = {"actor_id": actor_id, "source_id": "packs/stormwreck/statblocks.json", "pointer": "/食尸鬼",
               "template_key": source["editorial_template_key"], "template_fingerprint": fingerprint(source),
               "value_fingerprint": source["source_refs"][0]["value_fingerprint"]}
    speed = stats["speed_ft"]["walk"] * 1000
    grants = [bp.grant(bp.resource("turn", name, "actor", actor_id), kind, capacity, "turn_start", actor_id,
              expires=kind != "reaction", eligibility="movement_only" if kind == "movement" else "any_action",
              remaining=capacity if kind == "reaction" else 0)
              for name, kind, capacity in (("main", "action", 1), ("bonus", "bonus_action", 1), ("reaction", "reaction", 1),
                                           ("movement", "movement", speed), ("interaction", "interaction", 1))]
    params = {"grants": grants, "movement_speed_u": speed, "attacks_per_action": 1, "capabilities": ["budget.basic", "creature.statblock"],
              "slot_resources": [], "item_resources": [], "unlimited_resources": [], "known_spell_ids": [], "attack_roll_method": "d20",
              "derivation_scope": "verified Stormwreck ghoul full template; no PC class/race inference"}
    projection = old_actors._projection(params, profile, pack, scope, combat_id, identity("common.turn", [combat_id, 1, actor_id]), 1)
    template = {"template_id": "common.body.ghoul.standing", "source_reference": "stormwreck_ghoul#/physical_body",
                "source_fingerprint": fingerprint(physical), "radius_u": physical["radius_u"], "height_u": physical["height_u"],
                "maximum_jump_distance_u": 0, "maximum_jump_rise_u": 0, "maximum_safe_fall_u": 0,
                "capability_scope": "standing only"}
    body = {"hp": stats["hit_points"], "max_hp": stats["hit_points"], "temp_hp": 0, "ac": stats["armor_class"],
            "initiative_modifier": stats["initiative_modifier"], "creature_type": source["identity"]["creature_type"],
            "abilities": {k.lower(): v for k, v in stats["ability_modifiers"].items()},
            "save_modifiers": {k.lower(): v for k, v in stats["saving_throw_totals"].items()},
            "spell_ability": None, "spell_save_dc": None, "spell_attack_modifier": None,
            "conditions": [], "resistances": deepcopy(defenses["damage_resistances"]), "immunities": deepcopy(defenses["damage_immunities"]),
            "condition_immunities": deepcopy(defenses["condition_immunities"]), "vulnerabilities": deepcopy(defenses["damage_vulnerabilities"]),
            "traits": [], "death": {"successes": 0, "failures": 0, "stable": False, "dead": False}, "concentration_effect_id": None,
            "equipment": [{"instance_id": actor_id + ".claw", "kind": "natural", "equipped": True,
                "source_id": "common.source.ghoul", "source_pointer": "/actions/claw", "source_value_fingerprint": fingerprint(source),
                "dice": "2d4+2", "attack_modifier": 4, "damage_type": "slashing", "reach_u": 5000, "finesse": False, "ranged": False}],
            "perception": {"sight_range_u": 120000, "darkvision_range_u": source["senses"]["darkvision_ft"] * 1000,
                           "blindsight_range_u": 0, "see_invisibility": False}, "physical_template": template, "monster_multiattack": None}
    bp.check_projection(projection, pack)
    return {"source": {"kind": "creature", "profile": profile}, "projection": projection, "body": old_actors._body(body)}


def start_turn(actor, pack, token, round_number, event_id):
    if actor["source"]["kind"] == "pc":
        return old_actors.start_actor_turn(actor, pack, turn_token=token, round_number=round_number, hook_event_id=event_id)["projection"]
    p = deepcopy(actor["projection"])
    bp.check_projection(p, pack)
    old = p["budget"]
    need(old["phase"] in ("not_started", "ended") and type(round_number) is int and round_number >= old["round"], "TURN_ORDER", "Actual later personal turn required")
    need(not any(r["status"] == "pending" for r in p["budget_records"]), "PENDING_ROOT", "Settle child/root before refresh")
    need(not any(r["turn_token"] == token for r in p["refresh_records"]), "TURN_TOKEN_REUSE", "Personal turn token already consumed")
    for g in p["budget"]["grants"]:
        if g["refresh"]["on"] == "turn_start":
            g["remaining"] = g["capacity"]
    p["budget"].update(turn_token=token, round=round_number, phase="active", start_hook_event_id=event_id,
                       end_hook_event_id=None, attack_sequences=[], limits=[])
    p["refresh_records"].append({"type": "turn_start", "turn_token": token, "round": round_number, "combat_id": p["combat_id"],
        "event_id": event_id, "extra_turn_authorization_id": None, "extra_turn_source_occurrence_id": None, "extra_turn_authorization_fingerprint": None})
    bp.check_projection(p, pack)
    return p


def weapon(actor, instance_id, pack):
    selected = next((w for w in actor["body"]["equipment"] if w["instance_id"] == instance_id and w["equipped"]), None)
    need(selected is not None, "ITEM_REQUIRED", "Select an actually equipped source weapon")
    if actor["source"]["kind"] == "creature":
        template = pack.source_material["ghoul"]
        claw = next(a for a in template["actions"] if a["editorial_action_key"] == "claw")
        need(actor["source"]["profile"]["template_fingerprint"] == fingerprint(template)
             and selected["source_id"] == "common.source.ghoul" and selected["source_pointer"] == "/actions/claw"
             and selected["source_value_fingerprint"] == fingerprint(template)
             and selected["attack_modifier"] == claw["attack_bonus"] and selected["dice"] == claw["damage_parts"][0]["dice"]
             and selected["damage_type"] == claw["damage_parts"][0]["damage_type"] and selected["reach_u"] == claw["reach_ft"] * 1000,
             "COMMON_SOURCE", "Claw identity/facts differ from full installed source")
        return {"dice": selected["dice"], "attack_modifier": selected["attack_modifier"], "damage_modifier": 0,
                "damage_type": selected["damage_type"], "reach_u": selected["reach_u"], "on_hit": "ghoul_paralysis", "disadvantage": False}
    value = weapons.facts(pack, selected["source_pointer"])
    need(selected.get("source_value_fingerprint") == value["source_value_fingerprint"], "WEAPON_SOURCE", "Actual equipment source changed")
    need(value["ammunition"] is None and value["special_kind"] is None, "MISSING_RESOLVER", "First shared profile exposes ordinary melee weapons only")
    profile, body = actor["source"]["profile"], actor["body"]
    ability = weapons.attack_ability(value, body)
    proficiency = weapons.proficiency_bonus(profile) if weapons.proficient(profile, pack, value["name"]) else 0
    need(selected["attack_modifier"] == ability + proficiency, "WEAPON_SOURCE", "Materialized attack modifier differs from real source/build")
    return {"dice": value["versatile_dice"] if selected.get("grip") == "two_handed" and value["versatile_dice"] else value["dice"],
            "attack_modifier": ability + proficiency, "damage_modifier": ability, "damage_type": value["damage_type"],
            "reach_u": value["reach_u"], "on_hit": None, "disadvantage": weapons.heavy_disadvantage(profile, value, "melee")}


def immune_to_ghoul(actor):
    return actor["body"]["creature_type"] == "undead" or (actor["source"]["kind"] == "pc" and actor["source"]["profile"]["race_id"] == "精灵")


def validate(actor, pack):
    closed(actor, {"source", "projection", "body"}, "COMMON_ACTOR")
    closed(actor["source"], {"kind", "profile"}, "COMMON_ACTOR")
    old_actors._body(actor["body"])
    need(actor["source"]["kind"] in ("pc", "creature"), "COMMON_ACTOR", "Source category required")
    body = actor["body"]
    need(type(body["abilities"]) is dict and set(body["abilities"]) == {"str", "dex", "con", "int", "wis", "cha"}
         and all(type(v) is int for v in body["abilities"].values())
         and type(body["save_modifiers"]) is dict and set(body["save_modifiers"]) <= set(body["abilities"])
         and all(type(v) is int for v in body["save_modifiers"].values()), "COMMON_ACTOR", "Exact body ability/save maps required")
    closed(body["death"], {"successes", "failures", "stable", "dead"}, "COMMON_ACTOR")
    need(all(uint(body["death"][k], 3) for k in ("successes", "failures")) and all(type(body["death"][k]) is bool for k in ("stable", "dead")), "COMMON_ACTOR", "Exact death counters/flags required")
    closed(body["perception"], {"sight_range_u", "darkvision_range_u", "blindsight_range_u", "see_invisibility"}, "COMMON_ACTOR")
    need(all(uint(body["perception"][k]) for k in ("sight_range_u", "darkvision_range_u", "blindsight_range_u"))
         and type(body["perception"]["see_invisibility"]) is bool, "COMMON_ACTOR", "Exact source perception required")
    for key in ("conditions", "resistances", "immunities", "condition_immunities", "vulnerabilities"):
        need(type(body[key]) is list and all(type(v) is str for v in body[key]) and len(body[key]) == len(set(body[key])), "COMMON_ACTOR", "Unique typed body facts required")
    need(body["traits"] == [] and body["monster_multiattack"] is None and body["concentration_effect_id"] is None, "MISSING_RESOLVER", "Passive/monster/concentration semantics require their implemented common resolver")
    if actor["source"]["kind"] == "pc":
        need(exact(body["physical_template"], pc_template(actor["source"]["profile"], pack)), "COMMON_ACTOR", "Physical body must equal actual installed source template")
    need(type(body["equipment"]) is list and bool(body["equipment"]), "COMMON_ACTOR", "Actual source equipment required")
    for w in actor["body"]["equipment"]:
        need(type(w) is dict and type(w.get("equipped")) is bool, "COMMON_ACTOR", "Exact equipment flag required")
        if w["equipped"]:
            weapon(actor, w["instance_id"], pack)
            if actor["source"]["kind"] == "pc":
                expected = weapons.equipment_entry(pack, w["source_pointer"], w["instance_id"], grip=w["grip"],
                    ammunition_remaining=w["ammunition_remaining"], attack_modifier=w["attack_modifier"])
                need(exact(expected, w), "COMMON_ACTOR", "Equipment must equal actual source materialization")
