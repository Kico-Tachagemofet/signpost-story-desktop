"""Source-backed PC/creature adapters to the same approved budget ledger."""
from copy import deepcopy

from service.combat_rules import CONTRACT_VERSION
from service.combat_rules.bp_b import resources as bp
from service.combat_rules.bp_b.catalogue import resolve_pointer, value_fingerprint
from service.combat_rules.validator import fingerprint

from .common import require, identity
from .content import read_source_bytes


def _replace_pool(params, actor_id, namespace, name, source, capacity, refresh):
    ref = bp.resource(namespace, name, "class", source)
    params["grants"] = [g for g in params["grants"] if g["resource"] != ref]
    params["grants"].append(bp.grant(ref, "class_resource", capacity, refresh, actor_id))


def pc_parameters(profile, pack):
    """Keep original sources; apply only the installed/root-adopted corrections."""
    params = bp.derive_parameters(profile, pack.rule_data)
    actor_id = profile["actor_id"]
    for c in profile["classes"]:
        name, level, source = c["class_id"], c["level"], c["source_instance_id"]
        if name == "Bard":
            _replace_pool(params, actor_id, "class.Bard", "bardic_inspiration", source,
                          3 if level < 5 else 4 if level < 8 else 5, "short_rest" if level >= 5 else "long_rest")
        if name == "Monk":
            _replace_pool(params, actor_id, "class.Monk", "ki", source, level + 1 if level <= 12 else level, "short_rest")
        if name == "Paladin":
            _replace_pool(params, actor_id, "class.Paladin", "lay_on_hands", source, 3 if level < 4 else 4 if level < 10 else 5, "long_rest")
            _replace_pool(params, actor_id, "class.Paladin", "channel_divinity", source, 1, "short_rest")
        if name == "Rogue":
            params["capabilities"].append("sneak_attack")
            params["grants"].append(bp.grant(bp.resource("class.Rogue", "sneak_attack", "class", source), "limited_use", 1, "never", actor_id,
                stacking="rogue.sneak_attack", eligibility="defined_actions", allowed=["action.sneak_attack"]))
            if level >= 5: params["capabilities"].append("uncanny_dodge")
    params["capabilities"] = sorted(set(params["capabilities"]))
    params["derivation_scope"] = "approved BP-B budget features plus explicitly pinned K4 Bard/Monk/Paladin/Sneak source adapters; other passives remain unsupported"
    return params


def _projection(params, profile, pack, scope, combat_id, token, round_number):
    return {"format_version": "1.0.0", "rules": pack.pin, "profile_fingerprint": fingerprint(profile),
            "scope": deepcopy(scope), "combat_id": combat_id, **{k: deepcopy(v) for k, v in params.items() if k != "grants"},
            "budget": {"kind": "TurnBudget", "contract_version": CONTRACT_VERSION, "actor_id": profile["actor_id"], "turn_token": token,
                       "round": round_number, "phase": "not_started", "start_hook_event_id": None, "end_hook_event_id": None,
                       "grants": params["grants"], "attack_sequences": [], "limits": []}, "budget_records": [], "refresh_records": []}


def pc_actor(profile, pack, *, scope, combat_id, turn_token, body):
    params = pc_parameters(profile, pack)
    projection = _projection(params, profile, pack, scope, combat_id, turn_token, 1)
    bp.check_projection(projection, pack)
    return {"source": {"kind": "pc", "profile": deepcopy(profile)}, "projection": projection, "body": _body(body)}


def creature_actor(pack, *, source_id, pointer, actor_id, scope, combat_id, turn_token, physical_template):
    """A real pinned statblock; missing speed/attack is an explicit adapter gap.

    Monster Multiattack is a separately stored source recipe. No PC class/race is
    invented, and prose is never parsed into an invented count or extra effect.
    """
    source = resolve_pointer(read_source_bytes(pack.source_bytes(source_id)), pointer)
    require(source_id == "packs/stormwreck/statblocks.json" and pointer == "/僵尸", "STATBLOCK_RECIPE_REQUIRED", "Only the source-approved zombie template is installed")
    template = pack.adopted["templates"]["stormwreck_zombie_2014"]
    stats = template["reference_statistics"]
    require(all(k in source for k in ("ac", "hp", "init", "speed", "attack")), "STATBLOCK_ADAPTER_REQUIRED", "Statblock lacks a pinned structural speed/attack fact")
    require(type(source["speed"]) is int and source["speed"] >= 0, "STATBLOCK_SPEED", "No guessed/default creature speed")
    speed = stats["speed_ft"]["walk"] * 1000
    grants = [bp.grant(bp.resource("turn", name, "actor", actor_id), kind, count, "turn_start", actor_id,
                      expires=kind != "reaction", eligibility="movement_only" if kind == "movement" else "any_action",
                      remaining=count if kind == "reaction" else 0)
              for name, kind, count in (("main", "action", 1), ("bonus", "bonus_action", 1), ("reaction", "reaction", 1),
                                       ("movement", "movement", speed), ("interaction", "interaction", 1))]
    profile = {"actor_id": actor_id, "source_id": source_id, "pointer": pointer, "value_fingerprint": value_fingerprint(source),
               "template_key": "stormwreck_zombie_2014", "template_fingerprint": fingerprint(template)}
    params = {"grants": grants, "movement_speed_u": speed, "attacks_per_action": 1,
              "capabilities": ["budget.basic", "creature.statblock"], "slot_resources": [], "item_resources": [],
              "unlimited_resources": [], "known_spell_ids": [], "attack_roll_method": "d20",
              "derivation_scope": "pinned statblock structural facts; no class/race or prose multiattack inference"}
    projection = _projection(params, profile, pack, scope, combat_id, turn_token, 1)
    body = {"hp": stats["hit_points"], "max_hp": stats["hit_points"], "temp_hp": 0, "ac": stats["armor_class"], "initiative_modifier": stats["initiative_modifier"], "creature_type": "undead",
            "abilities": {k.lower(): v for k, v in stats["ability_modifiers"].items()}, "save_modifiers": {k.lower(): v for k, v in stats["saving_throw_totals"].items()}, "spell_ability": None,
            "spell_save_dc": None, "spell_attack_modifier": None, "conditions": [], "resistances": template["defenses"]["damage_resistances"],
            "immunities": template["defenses"]["damage_immunities"], "condition_immunities": template["defenses"]["condition_immunities"],
            "vulnerabilities": template["defenses"]["damage_vulnerabilities"], "traits": deepcopy(template["traits"]),
            "death": {"successes": 0, "failures": 0, "stable": False, "dead": False}, "concentration_effect_id": None,
            "equipment": [{"instance_id": identity("natural", profile), "kind": "natural", "equipped": True, "source_id": source_id,
                           "source_pointer": pointer + "/attack", "dice": source["attack"]["weapon"], "attack_modifier": source["attack"]["bonus"],
                           "damage_type": "bludgeoning", "reach_u": 5000, "finesse": False, "ranged": False}],
            "perception": {"sight_range_u": 120000, "darkvision_range_u": template["senses"]["darkvision_ft"] * 1000, "blindsight_range_u": 0, "see_invisibility": False},
            "physical_template": deepcopy(physical_template), "monster_multiattack": None}
    # This adapter currently supports the explicit zombie Slam recipe only. Other
    # natural damage types/reaches require K4 material, never inferred from names.
    bp.check_projection(projection, pack)
    return {"source": {"kind": "creature", "profile": profile}, "projection": projection, "body": _body(body)}


def _body(body):
    require(set(body) == {"hp", "max_hp", "temp_hp", "ac", "initiative_modifier", "creature_type", "abilities", "save_modifiers", "spell_ability", "spell_save_dc",
                         "spell_attack_modifier", "conditions", "resistances", "immunities", "condition_immunities", "vulnerabilities", "traits", "death", "concentration_effect_id", "equipment", "perception", "physical_template", "monster_multiattack"},
            "ACTOR_BODY", "Closed trusted actor body required")
    require(all(type(body[k]) is int for k in ("hp", "max_hp", "temp_hp", "ac", "initiative_modifier"))
            and 0 <= body["hp"] <= body["max_hp"] and body["temp_hp"] >= 0, "ACTOR_BODY", "Invalid HP/AC facts")
    return deepcopy(body)


def parameters(actor, pack):
    if actor["source"]["kind"] == "pc": return pc_parameters(actor["source"]["profile"], pack)
    p = actor["projection"]
    return {**{k: deepcopy(v) for k, v in p.items() if k in ("movement_speed_u", "attacks_per_action", "capabilities", "slot_resources", "item_resources", "unlimited_resources", "known_spell_ids", "attack_roll_method", "derivation_scope")},
            "grants": [{**deepcopy(g), "capacity": p["movement_speed_u"] if g["kind"] == "movement" else g["capacity"]} for g in p["budget"]["grants"]]}


def start_actor_turn(actor, pack, *, turn_token, round_number, hook_event_id, extra_turn_authorization=None):
    p, profile = actor["projection"], actor["source"]["profile"]
    bp.check_projection(p, pack)
    old = p["budget"]
    if old["phase"] == "active" and old["turn_token"] == turn_token:
        require(old["round"] == round_number and old["start_hook_event_id"] == hook_event_id, "TURN_REPLAY_CONFLICT", "Changed personal hook replay")
        return deepcopy(actor)
    require(not any(r["status"] == "pending" for r in p["budget_records"]), "PENDING_ROOT", "Pending payment/response must settle before personal refresh")
    require(old["phase"] in ("not_started", "ended"), "TURN_ACTIVE", "Cannot restart an active personal turn")
    require(not any(r.get("turn_token") == turn_token for r in p["refresh_records"]), "TURN_TOKEN_REUSE", "Turn token was consumed")
    if extra_turn_authorization is not None:
        require(actor["source"]["kind"] == "pc", "EXTRA_TURN_SOURCE", "No invented creature extra turn")
        extra = extra_turn_authorization
        expected = bp.authorize_thief_reflexes(p, profile, pack, authorization_id=extra.get("authorization_id"),
            combat_start_event_id=extra.get("combat_start_event_id"), surprised=extra.get("surprised"), normal_initiative_total=extra.get("normal_initiative_total"))
        require(extra == expected and not any(r.get("extra_turn_authorization_id") == extra["authorization_id"] for r in p["refresh_records"]), "EXTRA_TURN_SOURCE", "Exact unused source authorization required")
    else: extra = None
    require((old["phase"] == "not_started" and old["turn_token"] == turn_token and old["round"] == round_number) or
            (old["phase"] == "ended" and turn_token != old["turn_token"] and (round_number > old["round"] if extra is None else round_number == old["round"] == 1)),
            "TURN_ORDER", "New turn requires a later round or source-authorized extra turn")
    params = parameters(actor, pack)
    previous = {bp.resource_key(g["resource"]): g for g in old["grants"]}
    for g in params["grants"]:
        prior = previous.get(bp.resource_key(g["resource"]))
        if g["refresh"]["on"] == "turn_start": g["remaining"] = g["capacity"]
        else:
            require(prior is not None and prior["capacity"] == g["capacity"], "RESOURCE_REBASE_REQUIRED", "Persistent resource change requires migration")
            g["remaining"] = prior["remaining"]
    result = deepcopy(actor)
    q = result["projection"]
    q.update({k: deepcopy(v) for k, v in params.items() if k != "grants"})
    q["budget"].update(turn_token=turn_token, round=round_number, phase="active", start_hook_event_id=hook_event_id,
                       end_hook_event_id=None, grants=params["grants"], attack_sequences=[], limits=[])
    if "action_surge" in [g["resource"]["resource_id"] for g in params["grants"]]:
        source = next(g["resource"] for g in params["grants"] if g["resource"]["resource_id"] == "action_surge")
        q["budget"]["limits"].append({"limit_id": "action_surge.once_per_turn", "scope": "turn", "source": source, "capacity": 1, "remaining": 1})
    q["refresh_records"].append({"type": "turn_start", "turn_token": turn_token, "round": round_number, "combat_id": q["combat_id"],
        "event_id": hook_event_id, "extra_turn_authorization_id": extra["authorization_id"] if extra else None,
        "extra_turn_source_occurrence_id": extra["source_occurrence_id"] if extra else None,
        "extra_turn_authorization_fingerprint": fingerprint(extra) if extra else None})
    bp.check_projection(q, pack)
    return result
