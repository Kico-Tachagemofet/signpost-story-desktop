"""One damage/healing/condition/concentration and lifetime pipeline."""
from copy import deepcopy

from service.combat_rules import CONTRACT_VERSION
from service.combat_rules.validator import fingerprint

from .common import require, identity
from .state import emit, roll


def incapacitated(actor):
    b = actor["body"]
    return b["hp"] == 0 or b["death"]["dead"] or bool(set(b["conditions"]) & {"incapacitated", "unconscious", "paralyzed", "stunned"})


def add_effect(state, receipt, frame, *, effect_id, owner_id, subjects, expiry, condition=None,
               concentration=False, parameters=None, dependent_on=None, instance_key=None):
    eid = identity("effect", [receipt["action_id"], frame["action_id"], effect_id, subjects, instance_key])
    require(eid not in state["effects"], "EFFECT_REPLAY", "Effect instance was already applied")
    lifetime = {"kind": "EffectLifetime", "contract_version": CONTRACT_VERSION, "effect_instance_id": eid,
        "state_scope": deepcopy(state["scope"]), "rules": deepcopy(state["rules"]), "source_action_id": frame["action_id"],
        "owner_id": owner_id, "subject_ids": list(subjects), "scope": "scene", "concentration_owner_id": owner_id if concentration else None,
        "expiry": deepcopy(expiry), "end_conditions": ["expired", "dispelled", "concentration_broken", "combat_end", "source_ended", "removed", "death"],
        "dependent_effect_ids": [], "triggers": [], "ended": None}
    if condition == "sneak_quota":
        lifetime["triggers"] = [{"on": "actor_turn_end", "actor_id": owner_id, "rule_ref": "runtime.sneak.end.v1"}]
    if concentration:
        old = state["actors"][owner_id]["body"]["concentration_effect_id"]
        if old is not None: end_effect(state, receipt, frame, old, "concentration_broken")
        state["actors"][owner_id]["body"]["concentration_effect_id"] = eid
    state["effects"][eid] = {"effect_id": effect_id, "lifetime": lifetime, "condition": condition, "parameters": deepcopy(parameters or {})}
    if dependent_on is not None:
        state["effects"][dependent_on]["lifetime"]["dependent_effect_ids"].append(eid)
    emit(state, receipt["action_id"], frame["intent"]["request_id"], {"type": "effect_applied", "effect_instance_id": eid,
        "effect_id": effect_id, "owner_id": owner_id, "subject_ids": list(subjects), "lifetime_fingerprint": fingerprint(lifetime)}, receipt=receipt, phase="effect_apply")
    if condition is not None and condition != "sneak_quota":
        for target in subjects: change_condition(state, receipt, frame, target, condition, "added", eid)
    return eid


def change_condition(state, receipt, frame, target, condition, operation, eid):
    if operation == "added" and condition in state["actors"][target]["body"]["condition_immunities"]: return
    conditions = state["actors"][target]["body"]["conditions"]
    if operation == "added" and condition not in conditions: conditions.append(condition)
    elif operation == "removed" and condition in conditions: conditions.remove(condition)
    else: return
    emit(state, receipt["action_id"], frame["intent"]["request_id"], {"type": "condition_changed", "entity_id": target,
        "condition_id": condition, "operation": operation, "effect_instance_id": eid, "rule_ref": "runtime.condition.v1"}, receipt=receipt, phase="effect_apply")


def end_effect(state, receipt, frame, effect_instance_id, reason):
    effect = state["effects"].get(effect_instance_id)
    require(effect is not None, "EFFECT_UNKNOWN", "Cannot end an absent source instance")
    if effect["lifetime"]["ended"] is not None: return
    for child in list(effect["lifetime"]["dependent_effect_ids"]): end_effect(state, receipt, frame, child, "source_ended")
    lifetime = effect["lifetime"]
    event = emit(state, receipt["action_id"], frame["intent"]["request_id"], {"type": "effect_ended", "effect_instance_id": effect_instance_id, "reason": reason}, receipt=receipt, phase="effect_apply")
    lifetime["ended"] = {"reason": reason, "event_id": event["event_id"], "at_game_ms": state["clock"]["elapsed_ms"]}
    condition = effect["condition"]
    if condition is not None and condition != "sneak_quota":
        for target in lifetime["subject_ids"]:
            still_active = any(e is not effect and e["condition"] == condition and e["lifetime"]["ended"] is None and target in e["lifetime"]["subject_ids"] for e in state["effects"].values())
            if not still_active: change_condition(state, receipt, frame, target, condition, "removed", effect_instance_id)
    owner = state["actors"].get(lifetime["owner_id"])
    if owner and owner["body"]["concentration_effect_id"] == effect_instance_id: owner["body"]["concentration_effect_id"] = None
    regions = [r for r in state["scene"]["regions"] if r["effect_instance_id"] != effect_instance_id]
    if len(regions) != len(state["scene"]["regions"]):
        removed = {r["region_id"] for r in state["scene"]["regions"] if r["effect_instance_id"] == effect_instance_id}
        state["scene"]["regions"] = regions
        state["scene"]["revision"] += 1
        # A removed region cannot stay a *current* observation: keep the last
        # known snapshot as remembered so the scene/knowledge pair stays valid.
        for known in state["scene"]["knowledge"]:
            changed = False
            for observation in known["region_observations"]:
                if observation["region_id"] in removed and observation["visibility"] == "current":
                    observation["visibility"] = "remembered"
                    changed = True
            if changed: known["revision"] += 1


def active_effects(state, target, effect_id):
    return [e for e in state["effects"].values() if e["effect_id"] == effect_id and e["lifetime"]["ended"] is None and target in e["lifetime"]["subject_ids"]]


def damage(state, receipt, frame, packet, provider):
    """Packet amount is an already recorded roll, never a client-provided patch."""
    target, amount, kind = packet["target_id"], packet["amount"], packet["damage_type"]
    body = state["actors"][target]["body"]
    require(not any(r["damage_id"] == packet["damage_id"] for r in state["damage_resolutions"]), "DUPLICATE_DAMAGE", "Same damage identity cannot apply a second time")
    require(type(amount) is int and amount >= 0 and not body["death"]["dead"], "DAMAGE_TARGET", "Invalid damage packet/dead target")
    source = state["actors"][target]["source"]
    basis = {k: deepcopy(body[k]) for k in ("hp", "max_hp", "temp_hp", "resistances", "immunities", "vulnerabilities", "conditions")}
    basis.update(template_key=source["profile"].get("template_key"), template_fingerprint=source["profile"].get("template_fingerprint"))
    record = {"kind": "RuntimeDamageResolution", "version": "1.0.0", "scope": deepcopy(state["scope"]), "rules": deepcopy(state["rules"]),
        "root_action_id": receipt["action_id"], "action_id": frame["action_id"], "damage_id": packet["damage_id"], "target_id": target, "damage_type": kind,
        "source_roll_refs": list(packet["source_roll_refs"]), "attack_roll_ref": packet.get("attack_roll_ref"), "packet_binding": deepcopy(packet["packet_binding"]),
        "before": basis, "critical": packet.get("critical", False), "save_half": deepcopy(packet.get("save_half")), "modifier_event_ids": [],
        "reaction_adjusted_amount": amount, "effective_damage": 0, "temp_absorbed": 0, "hp_after": 0,
        "replacement": None, "commit_event_id": None, "replacement_effect_id": None}
    before = amount
    if kind in body["immunities"]: amount = 0
    else:
        if kind in body["resistances"]: amount //= 2
        if kind in body["vulnerabilities"]: amount *= 2
    if amount != before:
        emit(state, receipt["action_id"], frame["intent"]["request_id"], {"type": "damage_modified", "damage_id": packet["damage_id"],
            "target_id": target, "damage_before": before, "damage_after": amount, "reason_ability_id": "runtime.damage.type.v1"}, receipt=receipt, phase="before_hp_commit")
    effective, temp = amount, body["temp_hp"]
    absorbed = min(temp, amount)
    if absorbed:
        body["temp_hp"] -= absorbed
        amount -= absorbed
        emit(state, receipt["action_id"], frame["intent"]["request_id"], {"type": "temp_hp_changed", "target_id": target,
            "before": temp, "after": body["temp_hp"], "operation": "absorbed", "rule_ref": "runtime.temp_hp.v1"}, receipt=receipt, phase="hp_commit")
    hp_before = body["hp"]
    body["hp"] = max(0, hp_before - amount)
    trait = next((t for t in body["traits"] if t["key"] == "undead_fortitude"), None)
    if trait is not None and body["hp"] == 0 and hp_before > 0 and effective > 0 and kind != "radiant" and not packet.get("critical", False):
        modifier = body["save_modifiers"]["con"]
        save = roll(state, receipt, frame, "undead_fortitude." + packet["damage_id"], "save_roll", {"method": "d20", "modifier": modifier}, provider)
        applied = save["total"] >= 5 + effective
        rid = frame["roll_ids"]["undead_fortitude." + packet["damage_id"]]
        record["replacement"] = {"trait": "undead_fortitude", "template_key": source["profile"]["template_key"],
            "template_fingerprint": source["profile"]["template_fingerprint"], "dc": 5 + effective, "modifier": modifier, "roll_ref": rid, "applied": applied}
        if applied:
            body["hp"] = 1
            eid = add_effect(state, receipt, frame, effect_id="runtime.zero_hp_replacement", owner_id=target, subjects=[target],
                expiry={"kind": "permanent"}, instance_key=packet["damage_id"], parameters={"damage_id": packet["damage_id"], "effective_damage": effective, "hp_before": hp_before,
                    "hp_after": 1, "dc": 5 + effective, "roll_ref": rid})
            record["replacement_effect_id"] = eid
            commit = emit(state, receipt["action_id"], frame["intent"]["request_id"], {"type": "phase_completed", "phase": "hp_commit"}, receipt=receipt, phase="hp_commit")
            end_effect(state, receipt, frame, eid, "removed")
        else: commit = None
    else: commit = None
    if commit is None:
        commit = emit(state, receipt["action_id"], frame["intent"]["request_id"], {"type": "hp_committed", "damage_id": packet["damage_id"], "target_id": target,
            "hp_before": hp_before, "hp_after": body["hp"], "damage": amount}, receipt=receipt, phase="hp_commit")
    record.update(effective_damage=effective, temp_absorbed=absorbed, hp_after=body["hp"], commit_event_id=commit["event_id"],
                  modifier_event_ids=[e["event_id"] for e in state["events"] if e["root_action_id"] == receipt["action_id"] and e["payload"]["type"] == "damage_modified" and e["payload"]["damage_id"] == packet["damage_id"]])
    state["damage_resolutions"].append(record)
    if body["hp"] == 0 and effective:
        is_creature = state["actors"][target]["source"]["kind"] == "creature"
        if is_creature or amount - hp_before >= body["max_hp"]:
            body["death"]["dead"] = True
            change_condition(state, receipt, frame, target, "dead", "added", identity("survival", target))
        else:
            if hp_before == 0:
                body["death"]["failures"] = min(3, body["death"]["failures"] + (2 if packet.get("critical", False) else 1))
                body["death"]["stable"] = False
                body["death"]["dead"] = body["death"]["failures"] >= 3
            change_condition(state, receipt, frame, target, "unconscious", "added", identity("survival", target))
            change_condition(state, receipt, frame, target, "prone", "added", identity("survival", target))
    concentration = body["concentration_effect_id"]
    if concentration is not None and effective:
        if incapacitated(state["actors"][target]): end_effect(state, receipt, frame, concentration, "concentration_broken")
        else:
            result = roll(state, receipt, frame, "concentration." + packet["damage_id"], "save_roll",
                          {"method": "d20", "modifier": body["save_modifiers"].get("con", body["abilities"]["con"])}, provider)
            if result["total"] < max(10, effective // 2): end_effect(state, receipt, frame, concentration, "concentration_broken")
    return effective


def heal(state, receipt, frame, target, amount):
    body = state["actors"][target]["body"]
    require(not body["death"]["dead"], "HEALING_DEAD", "Ordinary healing cannot resurrect")
    before = body["hp"]
    body["hp"] = min(body["max_hp"], before + max(0, amount))
    emit(state, receipt["action_id"], frame["intent"]["request_id"], {"type": "healing_committed", "target_id": target, "hp_before": before,
        "hp_after": body["hp"], "healing": max(0, amount), "rule_ref": "runtime.healing.v1"}, receipt=receipt, phase="effect_apply")
    if body["hp"] > 0 and before == 0:
        body["death"].update(successes=0, failures=0, stable=False)
        change_condition(state, receipt, frame, target, "unconscious", "removed", identity("survival", target))


def grant_temp_hp(state, receipt, frame, target, amount):
    body = state["actors"][target]["body"]
    before = body["temp_hp"]
    body["temp_hp"] = max(before, amount)
    emit(state, receipt["action_id"], frame["intent"]["request_id"], {"type": "temp_hp_changed", "target_id": target,
        "before": before, "after": body["temp_hp"], "operation": "granted", "rule_ref": "runtime.temp_hp.v1"}, receipt=receipt, phase="effect_apply")


def expire_boundary(state, receipt, frame, actor_id, boundary):
    key = [actor_id, boundary, state["actors"][actor_id]["projection"]["budget"]["turn_token"]]
    hook = identity("effecthook", key)
    if hook in state["hook_records"]: return
    for eid, effect in list(state["effects"].items()):
        life = effect["lifetime"]
        if life["ended"] is not None: continue
        expiry = life["expiry"]
        if expiry["kind"] == "turn_boundary" and expiry["actor_id"] == actor_id and expiry["boundary"] == boundary:
            if expiry["remaining_count"] == 1: end_effect(state, receipt, frame, eid, "expired")
            else: expiry["remaining_count"] -= 1
    if boundary == "end":
        for g in state["actors"][actor_id]["projection"]["budget"]["grants"]:
            if g["stacking_key"] == "rogue.sneak_attack":
                g["remaining"] = g["capacity"]
                emit(state, receipt["action_id"], frame["intent"]["request_id"], {"type": "resource_granted", "actor_id": actor_id,
                     "grant": deepcopy(g), "rule_ref": "runtime.sneak.actor_turn_end.v1"}, receipt=receipt, phase="effect_apply")
    state["hook_records"].append(hook)


def expire_game_time(state, receipt, frame):
    for eid, effect in list(state["effects"].items()):
        life = effect["lifetime"]
        if life["ended"] is None and life["expiry"]["kind"] == "game_time" and life["expiry"]["at_ms"] <= state["clock"]["elapsed_ms"]:
            end_effect(state, receipt, frame, eid, "expired")


def death_save(state, receipt, frame, actor_id, provider):
    actor, token = state["actors"][actor_id], state["actors"][actor_id]["projection"]["budget"]["turn_token"]
    body = actor["body"]
    if actor["source"]["kind"] != "pc" or body["hp"] > 0 or body["death"]["stable"] or body["death"]["dead"]: return
    result = roll(state, receipt, frame, "death_save." + token, "save_roll", {"method": "d20", "modifier": 0}, provider)
    face = result["faces"][result["kept_index"]]
    if face == 20:
        heal(state, receipt, frame, actor_id, 1)
        return
    death = body["death"]
    if face >= 10: death["successes"] = min(3, death["successes"] + 1)
    else: death["failures"] = min(3, death["failures"] + (2 if face == 1 else 1))
    if death["successes"] == 3: death["stable"] = True
    if death["failures"] == 3:
        death["dead"] = True
        change_condition(state, receipt, frame, actor_id, "dead", "added", identity("survival", actor_id))
