"""Derive a personal budget from explicit actor facts and pinned rule data.

These returned JSON projections belong to the calling engine state. This module
does not read/write a save, choose a turn token, or claim a start/end hook ran.
"""
from __future__ import annotations

from copy import deepcopy
import re

from .. import CONTRACT_VERSION
from ..validator import fingerprint, validate_document


class BudgetError(ValueError):
    def __init__(self, code, message):
        self.code = code
        super().__init__(message)


def need(condition, code, message):
    if not condition:
        raise BudgetError(code, message)


def stable_id(prefix, value):
    return prefix + "." + fingerprint(value)[7:31]


def resource(namespace, resource_id, scope, source):
    return {"namespace": namespace, "resource_id": resource_id,
            "source_scope": scope, "source_instance_id": source}


def resource_key(ref):
    return tuple(ref[k] for k in ("namespace", "resource_id", "source_scope", "source_instance_id"))


def grant(ref, kind, capacity, refresh, owner, *, stacking=None, expires=False,
          eligibility="any_action", allowed=None, remaining=None):
    return {"grant_id": stable_id("grant", [ref, kind]), "resource": deepcopy(ref), "kind": kind,
            "stacking_key": stacking or stable_id("stack", [ref, kind]), "capacity": capacity,
            "remaining": capacity if remaining is None else remaining, "eligibility": eligibility,
            "allowed_action_ids": list(allowed or []), "refresh": {"on": refresh, "owner_id": owner},
            "expires_at_turn_end": expires}


def threshold(table, level, default=0):
    return next((table[str(n)] for n in sorted((int(k) for k in table), reverse=True) if n <= level), default)


def capacity_formula(formula, level):
    """Only the two formats actually present in the pinned legacy resource table."""
    if re.fullmatch(r"fixed:[0-9]+", formula):
        return int(formula.split(":")[1])
    if re.fullmatch(r"by_level:\{[0-9]+:[0-9]+(?:,[0-9]+:[0-9]+)*\}", formula):
        table = dict(item.split(":") for item in formula[10:-1].split(","))
        return int(threshold(table, level))
    raise BudgetError("RESOURCE_FORMULA", "Unknown resource formula; no eval or textual guessing")


def validate_profile(profile, rule_data):
    from .schema import check_profile
    check_profile(profile)
    classes = profile["classes"]
    need(1 <= sum(c["level"] for c in classes) <= 20, "PROFILE_LEVEL", "Total class levels must be 1..20")
    need(len({c["class_id"] for c in classes}) == len(classes), "PROFILE_CLASS", "Repeated class levels must be combined explicitly")
    need(len({c["source_instance_id"] for c in classes}) == len(classes), "PROFILE_SOURCE", "Class source instance IDs must be unique")
    for c in classes:
        need(c["class_id"] in rule_data["classes"], "PROFILE_CLASS", "Class is outside the pinned library")
        allowed = set(rule_data["classes"][c["class_id"]]["subclasses"])
        need(c["subclass_id"] is None or c["subclass_id"] in allowed, "PROFILE_SUBCLASS", "Subclass is outside its pinned class")
    race = rule_data["races"].get(profile["race_id"])
    need(race is not None, "PROFILE_RACE", "Race is outside the pinned library")
    need(profile["subrace_id"] is None or profile["subrace_id"] in race["subraces"], "PROFILE_SUBRACE", "Unknown subrace")
    need(len({i["item_instance_id"] for i in profile["items"]}) == len(profile["items"]), "PROFILE_ITEM", "Duplicate item instance")
    need(len({e["effect_instance_id"] for e in profile["effects"]}) == len(profile["effects"]), "PROFILE_EFFECT", "Duplicate effect instance")


def class_level(profile, name):
    return next((c["level"] for c in profile["classes"] if c["class_id"] == name), 0)


def derive_parameters(profile, rule_data):
    validate_profile(profile, rule_data)
    actor = profile["actor_id"]
    speed = rule_data["races"][profile["race_id"]]["speed_u"]
    if class_level(profile, "Barbarian") >= 5 and not profile["heavy_armor"]:
        speed += 10000
    monk = class_level(profile, "Monk")
    if monk >= 2 and not profile["wearing_armor"] and not profile["using_shield"]:
        speed += threshold(rule_data["monk_speed_bonus_u"], monk)
    haste = next((e for e in profile["effects"] if e["kind"] == "haste"), None)
    if haste:
        speed *= 2
    attacks = max([1] + [threshold(rule_data["classes"][c["class_id"]].get("attacks_per_action", {}), c["level"], 1) for c in profile["classes"]])
    caps = ["budget.basic"]
    if class_level(profile, "Rogue") >= 2:
        caps.append("cunning_action")
    thief = next((c for c in profile["classes"] if c["class_id"] == "Rogue" and c["subclass_id"] == "Thief" and c["level"] >= 3), None)
    grants = [grant(resource("turn", name, "actor", actor), kind, cap, "turn_start", actor,
                    stacking="turn." + name, expires=kind != "reaction", eligibility="movement_only" if kind == "movement" else "any_action", remaining=0 if kind != "reaction" else cap)
              for name, kind, cap in (("main", "action", 1), ("bonus", "bonus_action", 1), ("reaction", "reaction", 1), ("movement", "movement", speed), ("interaction", "interaction", 1))]
    if thief or profile["legacy_thief_extra_bonus"]:
        ref = resource("subclass.Rogue.Thief", "fast_hands", "subclass", thief["source_instance_id"] if thief else actor)
        grants.append(grant(ref, "bonus_action", 1, "turn_start", actor, stacking="thief.fast_hands", expires=True, remaining=0))
        caps.append("thief.fast_hands")
    if thief and thief["level"] >= 17:
        caps.append("thief.reflexes")
    if haste:
        grants.append(grant(resource("effect.haste", "main", "effect", haste["effect_instance_id"]), "action", 1, "turn_start", actor,
                            stacking="haste.main", expires=True, remaining=0))
    slots, items, unlimited = [], [], []
    for cls in profile["classes"]:
        name, level, source = cls["class_id"], cls["level"], cls["source_instance_id"]
        table = rule_data["classes"][name]
        for key, spec in table.get("resources", {}).items():
            ref = resource("class." + name, key, "class", source)
            if key == "rages" and level == 20:
                unlimited.append(ref)
                caps.append("rage.unlimited")
                continue
            capacity = capacity_formula(spec["max"], level)
            if capacity:
                grants.append(grant(ref, "class_resource", capacity, "short_rest" if spec["recover"] == "short" else "long_rest", actor))
        if name == "Bard":
            cap = max(1, (profile["abilities"]["cha"] - 10) // 2)
            grants.append(grant(resource("class.Bard", "bardic_inspiration", "class", source), "class_resource", cap,
                                "short_rest" if level >= 5 else "long_rest", actor))
            if cls["subclass_id"] == "Lore" and level >= 3:
                caps.append("cutting_words")
        if name == "Cleric" and cls["subclass_id"] == "Life" and level >= 2:
            caps.append("cleric.life.preserve_life")
        if name == "Paladin" and cls["subclass_id"] == "Devotion" and level >= 3:
            caps.append("paladin.devotion.sacred_weapon")
        if name == "Monk" and level >= 2:
            caps.append("monk.flurry_of_blows")
        if name == "Druid" and level >= 2:
            caps.append("druid.wild_shape")
        if name == "Sorcerer" and level >= 2:
            grants.append(grant(resource("class.Sorcerer", "sorcery_points", "class", source), "class_resource", level, "long_rest", actor))
        if name == "Paladin":
            grants.append(grant(resource("class.Paladin", "lay_on_hands", "class", source), "class_resource", 5 * level, "long_rest", actor))
        if name == "Warlock":
            ref = resource("class.Warlock", "pact_slot", "class", source)
            grants.append(grant(ref, "spell_slot", threshold(table["pact_slots"], level), "short_rest", actor))
            slots.append({"resource": ref, "level": threshold(table["pact_slot_level"], level)})
    casters = [c for c in profile["classes"] if rule_data["classes"][c["class_id"]]["caster"] in ("full", "half")]
    if len(casters) == 1:
        cls = casters[0]
        slot_table = rule_data["classes"][cls["class_id"]]["spell_slots"].get(str(cls["level"]), {})
    else:
        # Sum supported full/half fractions first, then floor once. Rounding
        # each half class separately loses one ESL for two odd class levels.
        caster_numerator = sum(c["level"] * 2 if rule_data["classes"][c["class_id"]]["caster"] == "full" else c["level"] for c in casters)
        caster_level = caster_numerator // 2
        slot_table = rule_data["full_slots"].get(str(caster_level), {})
    for level, count in slot_table.items():
        ref = resource("casting", "slot." + level, "actor", actor)
        grants.append(grant(ref, "spell_slot", count, "long_rest", actor))
        slots.append({"resource": ref, "level": int(level)})
    for item in profile["items"]:
        ref = resource("inventory", "quantity", "item", item["item_instance_id"])
        grants.append(grant(ref, "item", item["quantity"], "never", actor))
        items.append({"resource": ref, "item_instance_id": item["item_instance_id"], "allowed_definition_ids": item["allowed_definition_ids"]})
    return {"grants": grants, "movement_speed_u": speed, "attacks_per_action": attacks,
            "capabilities": sorted(caps), "slot_resources": slots, "item_resources": items,
            "unlimited_resources": unlimited, "known_spell_ids": deepcopy(profile["known_spell_ids"]),
            "attack_roll_method": profile["attack_roll_method"],
            "derivation_scope": "base speed, supported class budget features and explicit haste only; other racial/subclass/feat effects require K3/K4 adapters"}


def create_actor(profile, pack, *, scope, combat_id, turn_token, round_number=1):
    """Initialize a genuinely new actor ledger, never an existing actor's new fight."""
    parameters = derive_parameters(profile, pack.rule_data)
    result = {"format_version": "1.0.0", "rules": deepcopy(pack.pin), "profile_fingerprint": fingerprint(profile),
              "scope": deepcopy(scope), "combat_id": combat_id,
              **{k: deepcopy(v) for k, v in parameters.items() if k != "grants"}, "budget": {
                  "kind": "TurnBudget", "contract_version": CONTRACT_VERSION, "actor_id": profile["actor_id"],
                  "turn_token": turn_token, "round": round_number, "phase": "not_started", "start_hook_event_id": None,
                  "end_hook_event_id": None, "grants": parameters["grants"], "attack_sequences": [], "limits": []},
              "budget_records": [], "refresh_records": []}
    check_projection(result, pack)
    return result


def check_projection(projection, pack):
    need(projection.get("format_version") == "1.0.0", "PROJECTION_VERSION", "Exact BP-B projection format required")
    expected = {"format_version", "rules", "profile_fingerprint", "scope", "combat_id", "movement_speed_u", "attacks_per_action",
                "capabilities", "slot_resources", "item_resources", "unlimited_resources", "known_spell_ids", "attack_roll_method",
                "derivation_scope", "budget", "budget_records", "refresh_records"}
    need(set(projection) == expected, "PROJECTION_SHAPE", "Closed actor budget projection required")
    need(isinstance(projection.get("scope"), dict) and set(projection["scope"]) == {"game_id", "branch_id", "scene_id"}
         and all(isinstance(x, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}", x) for x in projection["scope"].values()), "PROJECTION_SCOPE", "Engine scope required")
    need(projection["rules"] == pack.pin, "VERSION_MISMATCH", "Budget projection must use this exact installed pack")
    # TurnBudget has no rules/definition references. The enclosing pin is
    # checked above; its closed local validation needs no repeated manifest.
    issues = validate_document(projection["budget"])
    need(not issues, "INVALID_BUDGET", "; ".join(i.code for i in issues))
    need(len({r["request_id"] for r in projection["budget_records"]}) == len(projection["budget_records"]), "BUDGET_RECORD", "Duplicate budget request record")


def authorize_thief_reflexes(projection, profile, pack, *, authorization_id, combat_start_event_id,
                            surprised, normal_initiative_total):
    """Pure K3 scheduling permission: one extra first-round turn, initiative -10.

    Surprised/initiative/start-event are trusted scheduler facts, not client knobs.
    The source occurrence and qualification are fixed in this installed pack.
    """
    check_projection(projection, pack)
    need(all(isinstance(x, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}", x) for x in (authorization_id, combat_start_event_id)),
         "EXTRA_TURN_BINDING", "Typed extra-turn authorization and start event IDs required")
    params = derive_parameters(profile, pack.rule_data)
    need("thief.reflexes" in params["capabilities"], "EXTRA_TURN_SOURCE", "Selected Thief17 source is required")
    need(type(surprised) is bool and not surprised and type(normal_initiative_total) is int, "EXTRA_TURN_SURPRISE", "Surprised actors cannot use Thief's Reflexes")
    budget = projection["budget"]
    turns = [r for r in projection["refresh_records"] if r["type"] == "turn_start" and r.get("combat_id") == projection["combat_id"] and r["round"] == 1]
    need(budget["phase"] == "ended" and budget["round"] == 1 and len(turns) == 1, "EXTRA_TURN_LIMIT", "Exactly one completed normal first-round turn required")
    spec = pack.rule_data["extra_turn_sources"]["thief.reflexes"]
    return {"authorization_id": authorization_id, "rule_id": "thief.reflexes", "source_occurrence_id": spec["source_occurrence_id"],
            "source_value_fingerprint": spec["source_value_fingerprint"], "combat_id": projection["combat_id"],
            "combat_start_event_id": combat_start_event_id, "actor_id": budget["actor_id"], "round": 1,
            "parent_turn_token": budget["turn_token"], "budget_fingerprint": fingerprint(budget),
            "profile_fingerprint": fingerprint(profile), "surprised": False, "normal_initiative_total": normal_initiative_total,
            "scheduled_initiative_total": normal_initiative_total - 10, "uses": 1}


def start_turn(projection, profile, pack, *, turn_token, round_number, hook_event_id, extra_turn_authorization=None):
    check_projection(projection, pack)
    old = projection["budget"]
    if old["phase"] == "active" and old["turn_token"] == turn_token:
        need(old["start_hook_event_id"] == hook_event_id and old["round"] == round_number
             and projection["profile_fingerprint"] == fingerprint(profile), "TURN_REPLAY_CONFLICT", "Changed start-hook retry")
        if extra_turn_authorization is not None:
            history = next(r for r in projection["refresh_records"] if r["type"] == "turn_start" and r["turn_token"] == turn_token)
            need(history["extra_turn_authorization_fingerprint"] == fingerprint(extra_turn_authorization), "TURN_REPLAY_CONFLICT", "Extra-turn retry changed its source permission")
        return deepcopy(projection)
    need(not any(r["status"] == "pending" for r in projection["budget_records"]),
         "PENDING_ROOT", "Settle the actor's pending budget before refreshing a new personal turn")
    need(old["phase"] in ("not_started", "ended"), "TURN_ACTIVE", "End the personal turn before starting another")
    need(not any(r["turn_token"] == turn_token for r in projection["refresh_records"] if r["type"] == "turn_start"), "TURN_TOKEN_REUSE", "Personal turn token may refresh only once")
    extra = extra_turn_authorization
    if extra is not None:
        expected = authorize_thief_reflexes(projection, profile, pack, authorization_id=extra.get("authorization_id"),
                        combat_start_event_id=extra.get("combat_start_event_id"), surprised=extra.get("surprised"),
                        normal_initiative_total=extra.get("normal_initiative_total"))
        need(extra == expected and bool(extra["authorization_id"]) and bool(extra["combat_start_event_id"]), "EXTRA_TURN_BINDING", "Exact trusted source authorization required")
        need(not any(r.get("extra_turn_authorization_id") == extra["authorization_id"] for r in projection["refresh_records"]), "EXTRA_TURN_REPLAY", "Extra-turn permission was already consumed")
    need((old["phase"] == "not_started" and old["turn_token"] == turn_token and old["round"] == round_number)
         or (old["phase"] == "ended" and turn_token != old["turn_token"] and (round_number > old["round"] if extra is None else round_number == old["round"] == 1)), "TURN_ORDER", "A new personal turn needs a later round or one source-bound limited extra-turn permission")
    need(profile["actor_id"] == old["actor_id"], "PROFILE_ACTOR", "Profile actor changed")
    params = derive_parameters(profile, pack.rule_data)
    previous = {resource_key(g["resource"]): g for g in old["grants"]}
    for g in params["grants"]:
        prior = previous.get(resource_key(g["resource"]))
        if g["refresh"]["on"] == "turn_start":
            g["remaining"] = g["capacity"]
        else:
            # A class/profile change cannot refill a pool at a turn boundary.
            need(prior is not None, "RESOURCE_REBASE_REQUIRED", "New persistent resources require an explicit level/inventory migration")
            need(g["capacity"] == prior["capacity"], "RESOURCE_REBASE_REQUIRED", "Changed persistent capacity requires explicit migration")
            g["remaining"] = prior["remaining"]
    result = deepcopy(projection)
    result.update({k: deepcopy(v) for k, v in params.items() if k != "grants"})
    result["profile_fingerprint"] = fingerprint(profile)
    result["budget"].update(turn_token=turn_token, round=round_number, phase="active", start_hook_event_id=hook_event_id,
                            end_hook_event_id=None, grants=params["grants"], attack_sequences=[], limits=[])
    fighter = next((c for c in profile["classes"] if c["class_id"] == "Fighter" and c["level"] >= 2), None)
    if fighter:
        result["budget"]["limits"].append({"limit_id": "action_surge.once_per_turn", "scope": "turn", "source": resource("class.Fighter", "action_surge", "class", fighter["source_instance_id"]), "capacity": 1, "remaining": 1})
    result["refresh_records"].append({"type": "turn_start", "turn_token": turn_token, "round": round_number,
        "combat_id": result["combat_id"], "event_id": hook_event_id, "extra_turn_authorization_id": extra["authorization_id"] if extra else None,
        "extra_turn_source_occurrence_id": extra["source_occurrence_id"] if extra else None,
        "extra_turn_authorization_fingerprint": fingerprint(extra) if extra else None})
    check_projection(result, pack)
    return result


def enter_combat(projection, pack, *, combat_id, turn_token):
    """Explicit new scheduler session; preserve persistent pools and reaction.

    K3 separately owns concentration cleanup, clock/effect expiry and scene state.
    This transition never calls create_actor or resets class/slot/item resources.
    """
    check_projection(projection, pack)
    need(projection["budget"]["phase"] == "ended", "COMBAT_REENTRY", "End the former personal turn before a new combat session")
    need(combat_id != projection["combat_id"] and isinstance(combat_id, str) and combat_id, "COMBAT_REENTRY", "New combat identity required")
    need(not any(r["status"] == "pending" for r in projection["budget_records"]), "PENDING_ROOT", "Cannot abandon a pending action")
    need(not any(r.get("turn_token") == turn_token for r in projection["refresh_records"]), "TURN_TOKEN_REUSE", "Fresh personal token required")
    result = deepcopy(projection)
    result["combat_id"] = combat_id
    result["budget"].update(turn_token=turn_token, round=1, phase="not_started", start_hook_event_id=None,
                            end_hook_event_id=None, attack_sequences=[], limits=[])
    check_projection(result, pack)
    return result


def end_turn(projection, pack, *, hook_event_id):
    check_projection(projection, pack)
    budget = projection["budget"]
    if budget["phase"] == "ended":
        need(budget["end_hook_event_id"] == hook_event_id, "TURN_REPLAY_CONFLICT", "End-hook retry changed identity")
        return deepcopy(projection)
    need(budget["phase"] == "active", "TURN_NOT_ACTIVE", "Only an active personal turn may end")
    need(not any(r["status"] == "pending" for r in projection["budget_records"]), "PENDING_ROOT", "Finish/interruption-settle the budget request before ending turn")
    result = deepcopy(projection)
    for g in result["budget"]["grants"]:
        if g["expires_at_turn_end"]:
            g["remaining"] = 0
    for sequence in result["budget"]["attack_sequences"]:
        sequence["remaining"] = 0
    result["budget"].update(phase="ended", end_hook_event_id=hook_event_id)
    check_projection(result, pack)
    return result


def refresh_rest(projection, pack, *, rest_type, request_id):
    check_projection(projection, pack)
    need(rest_type in ("short_rest", "long_rest"), "REST_TYPE", "Choose short_rest or long_rest")
    old = next((r for r in projection["refresh_records"] if r.get("request_id") == request_id), None)
    if old:
        need(old["type"] == rest_type, "REST_REPLAY_CONFLICT", "Rest request ID reused for a different rest")
        return deepcopy(projection)
    need(projection["budget"]["phase"] != "active" and not any(r["status"] == "pending" for r in projection["budget_records"]), "REST_DURING_TURN", "Rest cannot refresh an active or suspended personal action")
    result = deepcopy(projection)
    for g in result["budget"]["grants"]:
        if g["refresh"]["on"] == rest_type or (rest_type == "long_rest" and g["refresh"]["on"] == "short_rest"):
            g["remaining"] = g["capacity"]
    for limit in result["budget"]["limits"]:
        if limit["scope"] == rest_type or (rest_type == "long_rest" and limit["scope"] == "short_rest"):
            limit["remaining"] = limit["capacity"]
    result["refresh_records"].append({"type": rest_type, "request_id": request_id})
    check_projection(result, pack)
    return result


def select_actor(combat_state, actor_id, *, installed_content, selection_authority="player"):
    """Selection only. Never calls start_turn or refreshes any hook/grant/token."""
    from ..validator import validate_shared_selection
    result = deepcopy(combat_state)
    result["selected_actor_id"] = actor_id
    result["selection_authority"] = selection_authority
    issues = validate_shared_selection(combat_state, result, installed_content=installed_content)
    need(not issues, "SHARED_SELECTION", "; ".join(i.code for i in issues))
    return result
