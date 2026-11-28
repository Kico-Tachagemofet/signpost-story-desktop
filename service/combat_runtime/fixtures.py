"""Explicitly isolated source-backed PCs/geometry; no private party or save data."""
from copy import deepcopy

from service.combat_rules import CONTRACT_VERSION, SPATIAL_CONTRACT_VERSION
from service.combat_rules.bp_b.examples import profile as bp_profile
from service.combat_rules.bp_b.budget import make_intent
from service.combat_rules.bp_b.catalogue import resolve_pointer, value_fingerprint
from service.combat_rules.validator import ROOT, read_json, fingerprint

from .actors import pc_actor
from .common import identity
from .content import read_source_bytes
from .lifecycle import new_state
from .randomness import FixedRandom

SCOPE = {"game_id": "runtime.isolated", "branch_id": "test", "scene_id": "training.room"}


def position(x, y=20000, z=0, surface="ground", layer="lower"):
    return {"x_u": x, "y_u": y, "z_u": z, "surface_id": surface, "layer_id": layer}


def physical():
    return {"template_id": "isolated.cylinder.probe", "source_reference": "Synthetic geometry probe, not an approved production body",
            "radius_u": 1500, "height_u": 6000, "maximum_jump_distance_u": 30000, "maximum_jump_rise_u": 10000, "maximum_safe_fall_u": 10000}


def body(pack, facts, *, hp=30, ac=13, initiative=2):
    source = resolve_pointer(read_source_bytes(pack.source_bytes("equipment5e.json")), "/weapons/匕首")
    mods = {k: (v - 10) // 2 for k, v in facts["abilities"].items()}
    level = sum(c["level"] for c in facts["classes"])
    weapon = {"instance_id": facts["actor_id"] + ".dagger", "kind": "weapon", "equipped": True,
              "source_id": "equipment5e.json", "source_pointer": "/weapons/匕首", "source_value_fingerprint": value_fingerprint(source),
              "dice": source["dice"], "attack_modifier": max(mods["str"], mods["dex"]) + 2 + (level - 1) // 4,
              "damage_type": "piercing", "reach_u": 5000, "finesse": True, "ranged": False}
    equipment = [weapon]
    for item in facts["items"]:
        equipment.append({"instance_id": item["item_instance_id"], "kind": "item", "equipped": False,
                          "source_id": "equipment5e.json", "source_pointer": "/gear/治疗药水"})
    return {"hp": hp, "max_hp": hp, "temp_hp": 0, "ac": ac, "initiative_modifier": initiative, "creature_type": "humanoid",
            "abilities": mods, "save_modifiers": {}, "spell_ability": "cha", "spell_save_dc": 8 + 2 + (level - 1) // 4 + mods["cha"],
            "spell_attack_modifier": 2 + (level - 1) // 4 + mods["cha"], "conditions": [], "resistances": [], "immunities": [], "condition_immunities": [], "vulnerabilities": [], "traits": [],
            "death": {"successes": 0, "failures": 0, "stable": False, "dead": False}, "concentration_effect_id": None,
            "equipment": equipment, "perception": {"sight_range_u": 120000, "darkvision_range_u": 0, "blindsight_range_u": 0, "see_invisibility": False},
            "physical_template": physical(), "monster_multiattack": None}


def scene(pack, actor_positions):
    precision = deepcopy(read_json(ROOT / "fixtures/bp_a/valid.json")["scene.free_xy_height_hole_and_memory"]["geometry"]["precision"])
    geometry = {"precision": precision, "spatial_contract_version": SPATIAL_CONTRACT_VERSION,
        "surfaces": [{"surface_id": "ground", "layer_id": "lower", "polygon": [{"x_u": x, "y_u": y} for x, y in ((0, 0), (90000, 0), (90000, 50000), (0, 50000))],
                      "holes": [], "height_plane": {"a_num": 0, "b_num": 0, "c_num": 0, "denominator": 1}, "walkable": True,
                      "traversal_modes": ["walk"], "floor_blocks": ["movement", "vision", "effect"]}], "obstacles": [], "connections": []}
    entities = [{"entity_id": aid, "position": deepcopy(p), "footprint": {"shape": "cylinder", "radius_u": 1500, "height_u": 6000}, "movement_modes": ["walk", "jump"]} for aid, p in actor_positions.items()]
    value = {"kind": "SceneState", "contract_version": CONTRACT_VERSION, "scope": deepcopy(SCOPE), "rules": pack.pin, "revision": 1,
             "geometry": geometry, "geometry_fingerprint": fingerprint(geometry), "entities": entities,
             "objects": [], "doors": [], "regions": [], "lights": [], "ambient_light": "bright", "knowledge": []}
    for aid in actor_positions:
        value["knowledge"].append({"observer_id": aid, "revision": 1, "geometry_snapshot": deepcopy(geometry),
            "entity_observations": [{"entity_id": e["entity_id"], "visibility": "current", "last_known_position": deepcopy(e["position"]), "last_known_footprint": deepcopy(e["footprint"])} for e in entities],
            "object_observations": [], "door_observations": [], "region_observations": [], "light_observations": [], "ambient_light_snapshot": "bright"})
    return value


def combat(pack, *, profiles=None, positions=None, factions=None, init_faces=None, controller_seats=None):
    profiles = profiles or [bp_profile(("Fighter", 5, "Champion"), actor_id="hero"), bp_profile(("Fighter", 1, "Champion"), actor_id="foe")]
    positions = positions or {p["actor_id"]: position(5000 + i * 8000) for i, p in enumerate(profiles)}
    actors = {p["actor_id"]: pc_actor(p, pack, scope=SCOPE, combat_id="combat.training", turn_token=identity("turn", ["combat.training", 1, p["actor_id"], False]), body=body(pack, p)) for p in profiles}
    controllers = {p["actor_id"]: {"controller": (controller_seats or {}).get(p["actor_id"], "player" if p["actor_id"] == "hero" else "hostile_ai"), "faction_id": (factions or {}).get(p["actor_id"], p["actor_id"])} for p in profiles}
    return new_state(pack, scene(pack, positions), actors, controllers, FixedRandom(init_faces or [4] + [1] * (len(profiles) - 1)), combat_id="combat.training", isolated=True)


def spell_id(pack, name):
    return next(d["definition_id"] for d in pack.definitions.values() if d["display_name"] == name)


def intent(state, pack, definition_id, request_id, *, actor_id=None, target=None, slot=None, item=None, sequence=None, grants=None):
    actor_id = actor_id or state["combat"]["selected_actor_id"]
    actor = state["actors"][actor_id]
    d = pack.definition(definition_id)
    if grants is None:
        grants = []
        for cost in d["cost_templates"]:
            if cost["resource_selector"]["type"] == "selected_grant":
                pool = pack.policy(definition_id)["class_pool"] if cost["kind"] == "class_resource" else None
                g = next(g for g in actor["projection"]["budget"]["grants"] if g["kind"] == cost["kind"] and g["remaining"]
                         and (not pool or (g["resource"]["namespace"], g["resource"]["resource_id"]) == tuple(pool)))
                grants.append(g["grant_id"])
    selected = target or {"type": d["target"]["selection"]}
    if selected["type"] == "entities" and "entity_ids" not in selected: selected["entity_ids"] = [next(x for x in state["actors"] if x != actor_id)]
    weapon = actor["body"]["equipment"][0]["instance_id"] if "weapon_attack" in d["tags"] else None
    return make_intent(pack, definition_id, actor["projection"], request_id=request_id, scope=state["scope"], revision=state["revision"],
        scene_revision=state["scene"]["revision"], target=selected, grant_ids=grants, weapon_instance_id=weapon, spell_slot=slot, item_instance_id=item, attack_sequence_id=sequence)


def response(state, *, definition_id=None, accept=True, responder_id=None):
    r = state["receipts"][state["combat"]["pending_root_action_id"]]
    w = state["windows"][r["pending_window_ids"][0]]
    responder = next(x for x in w["responders"] if responder_id is None or x["entity_id"] == responder_id)
    option = next(o for o in responder["options"] if definition_id is None or o["definition_id"] == definition_id)
    return {"kind": "ReactionResponse", "contract_version": CONTRACT_VERSION, "response_id": option["action_intent"]["request_id"] if accept else identity("decline", w["window_id"]),
        "window_id": w["window_id"], "root_action_id": r["action_id"], "responder_id": responder["entity_id"], "expected_revision": state["revision"],
        "decision": "accept" if accept else "decline", "option_id": option["option_id"] if accept else None}
