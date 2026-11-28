"""One source damage/rider/expiration path, independent of spatial mode."""
from copy import deepcopy

from service.combat_rules.validator import fingerprint
from service.combat_runtime.randomness import dice_spec
from .contracts import need, make, document, identity
from .state import emit, roll
from .actors import immune_to_ghoul


def incapacitated(actor):
    return actor["body"]["hp"] <= 0 or actor["body"]["death"]["dead"] or bool(set(actor["body"]["conditions"]) & {"paralyzed", "incapacitated", "unconscious", "stunned"})


def damage_notation(notation, critical):
    count, sides, modifier = dice_spec(notation)
    if not critical:
        return notation
    return f"{count*2}d{sides}" + (f"{modifier:+d}" if modifier else "")


def _refresh_conditions(state, target_id):
    actor = state["actors"][target_id]
    conditions = set(state["actor_origins"][target_id]["body"]["conditions"])
    conditions.update(e["condition"] for e in state["effects"].values() if e["target_id"] == target_id and e["status"] == "active")
    if actor["body"]["hp"] == 0:
        conditions.update(("unconscious", "prone"))
    actor["body"]["conditions"] = sorted(conditions)


def damage(state, receipt, frame, target_id, weapon, attack_ref, *, critical, provider):
    notation = damage_notation(weapon["dice"], critical)
    result, damage_ref = roll(state, receipt, frame, "damage", {"method": "dice", "notations": [notation]}, provider, phase="damage_roll")
    target = state["actors"][target_id]["body"]
    raw = max(0, result["total"] + weapon["damage_modifier"])
    amount = raw
    if weapon["damage_type"] in target["immunities"]:
        amount = 0
    else:
        if weapon["damage_type"] in target["resistances"]: amount //= 2
        if weapon["damage_type"] in target["vulnerabilities"]: amount *= 2
    hp_before, temp_before = target["hp"], target["temp_hp"]
    absorbed = min(temp_before, amount)
    target["temp_hp"] -= absorbed
    target["hp"] = max(0, target["hp"] - (amount - absorbed))
    did = identity("common.damage", [frame["action_id"], target_id])
    event = emit(state, receipt["action_id"], frame["intent"]["request_id"], {"type": "damage_committed", "damage_id": did,
        "source_actor_id": frame["intent"]["actor_id"], "target_id": target_id, "amount": amount, "damage_type": weapon["damage_type"],
        "hp_before": hp_before, "hp_after": target["hp"], "temp_before": temp_before, "temp_after": target["temp_hp"], "damage_roll_ref": damage_ref}, receipt=receipt, phase="hp_commit")
    resolution = make("CommonDamageResolution", damage_id=did, root_action_id=receipt["action_id"], action_id=frame["action_id"], request_id=frame["intent"]["request_id"],
        source_actor_id=frame["intent"]["actor_id"], target_id=target_id, attack_roll_ref=attack_ref, damage_roll_ref=damage_ref,
        weapon=weapon, critical=critical, raw_amount=raw, damage_type=weapon["damage_type"], hp_before=hp_before, hp_after=target["hp"],
        temp_before=temp_before, temp_after=target["temp_hp"], amount=amount, event_id=event["event_id"])
    state["damage_resolutions"].append(resolution)
    _refresh_conditions(state, target_id)
    if weapon["on_hit"] == "ghoul_paralysis" and target["hp"] > 0:
        _ghoul_rider(state, receipt, frame, target_id, provider)


def _ghoul_rider(state, receipt, frame, target_id, provider):
    target = state["actors"][target_id]
    source_ref = "stormwreck_ghoul#/actions/claw"
    if immune_to_ghoul(target):
        emit(state, receipt["action_id"], frame["intent"]["request_id"], {"type": "condition_immune", "target_id": target_id,
             "condition": "paralyzed", "source_ref": source_ref}, receipt=receipt, phase="hit_rider")
        return
    modifier = target["body"]["save_modifiers"].get("con", target["body"]["abilities"]["con"])
    result, save_ref = roll(state, receipt, frame, "ghoul_save", {"method": "d20", "modifier": modifier}, provider, phase="hit_rider_save")
    if result["total"] >= 10 or "paralyzed" in target["body"]["condition_immunities"]:
        return
    eid = identity("common.effect", [frame["action_id"], target_id, source_ref])
    event = emit(state, receipt["action_id"], frame["intent"]["request_id"], {"type": "condition_applied", "effect_id": eid,
        "target_id": target_id, "condition": "paralyzed", "save_roll_ref": save_ref, "source_ref": source_ref}, receipt=receipt, phase="hit_rider")
    state["effects"][eid] = make("CommonEffect", effect_id=eid, source_actor_id=frame["intent"]["actor_id"], target_id=target_id,
        condition="paralyzed", source_ref=source_ref, source_fingerprint=state["actor_origins"][frame["intent"]["actor_id"]]["source"]["profile"]["template_fingerprint"],
        applied_event_id=event["event_id"], removed_event_id=None, status="active", remaining_turns=10, expires_elapsed_ms=state["clock"]["elapsed_ms"] + 60000)
    _refresh_conditions(state, target_id)


def _remove(state, receipt, frame, effect, reason, save_ref=None):
    event = emit(state, frame["root_action_id"], frame["intent"]["request_id"], {"type": "condition_removed", "effect_id": effect["effect_id"],
        "target_id": effect["target_id"], "condition": effect["condition"], "reason": reason, "save_roll_ref": save_ref}, receipt=receipt, phase="effect_end")
    effect.update(status="ended", removed_event_id=event["event_id"])
    _refresh_conditions(state, effect["target_id"])


def turn_end(state, receipt, frame, actor_id, provider):
    for effect in state["effects"].values():
        if effect["status"] != "active" or effect["target_id"] != actor_id: continue
        target = state["actors"][actor_id]["body"]
        result, save_ref = roll(state, receipt, frame, "saveends." + effect["effect_id"],
            {"method": "d20", "modifier": target["save_modifiers"].get("con", target["abilities"]["con"])}, provider, phase="turn_end_save")
        effect["remaining_turns"] -= 1
        if result["total"] >= 10:
            _remove(state, receipt, frame, effect, "save_ends", save_ref)
        elif effect["remaining_turns"] == 0:
            _remove(state, receipt, frame, effect, "duration_turn_cap", save_ref)


def expire_clock(state, receipt, frame):
    for effect in state["effects"].values():
        if effect["status"] == "active" and state["clock"]["elapsed_ms"] >= effect["expires_elapsed_ms"]:
            _remove(state, receipt, frame, effect, "duration_clock")
