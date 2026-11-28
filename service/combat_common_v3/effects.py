"""One source damage/rider/expiration path, independent of spatial mode."""
from copy import deepcopy

from service.combat_rules.validator import fingerprint
from service.combat_runtime.randomness import dice_spec
from .contracts import need, make, document, identity
from .state import emit, roll
from .actors import immune_to_ghoul
from . import survival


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
    conditions.update(e["condition"] for e in state["effects"].values() if e["target_id"] == target_id and e["status"] == "active" and e['condition'] is not None)
    if actor["body"]["hp"] == 0:
        conditions.update(("unconscious", "prone"))
    actor["body"]["conditions"] = sorted(conditions)


def damage(state, receipt, frame, target_id, weapon, attack_ref, *, critical, provider):
    notation = damage_notation(weapon["dice"], critical)
    result, damage_ref = roll(state, receipt, frame, "damage", {"method": "dice", "notations": [notation]}, provider, phase="damage_roll")
    target = state["actors"][target_id]["body"]
    raw = max(0, result["total"] + weapon["damage_modifier"])
    attack = state['random_facts'][attack_ref]['outcome']
    scale = attack['damage_scale'] if attack['method'] == 'jiaobei' else {'numerator': 1, 'denominator': 1}
    amount = raw * scale['numerator'] // scale['denominator']
    if weapon["damage_type"] in target["immunities"]:
        amount = 0
    else:
        if weapon["damage_type"] in target["resistances"]: amount //= 2
        if weapon["damage_type"] in target["vulnerabilities"]: amount *= 2
    hp_before, temp_before = target["hp"], target["temp_hp"]
    absorbed = min(temp_before, amount)
    hp_damage = amount - absorbed
    target["temp_hp"] -= absorbed
    target["hp"] = max(0, target["hp"] - hp_damage)
    replacement = None
    source = state['actors'][target_id]['source']
    trait = next((t for t in target['traits'] if t['key'] == 'undead_fortitude'), None)
    if trait is not None and target['hp'] == 0 and hp_before > 0 and amount > 0 and weapon['damage_type'] != 'radiant' and not critical:
        modifier = target['save_modifiers']['con']
        saved, save_ref = roll(state, receipt, frame, 'undead_fortitude.' + target_id,
            {'method': 'd20', 'modifier': modifier}, provider, phase='zero_hp_replacement')
        applied = saved['total'] >= 5 + amount
        replacement = {'trait': 'undead_fortitude', 'template_fingerprint': source['profile']['template_fingerprint'],
                       'dc': 5 + amount, 'modifier': modifier, 'roll_ref': save_ref, 'applied': applied}
        if applied: target['hp'] = 1
    survival.damage_at_zero(state, receipt, frame, target_id, hp_before=hp_before, hp_damage=hp_damage, critical=critical)
    did = identity("common.damage", [frame["action_id"], target_id])
    event = emit(state, receipt["action_id"], frame["intent"]["request_id"], {"type": "damage_committed", "damage_id": did,
        "source_actor_id": frame["intent"]["actor_id"], "target_id": target_id, "amount": amount, "damage_type": weapon["damage_type"],
        "hp_before": hp_before, "hp_after": target["hp"], "temp_before": temp_before, "temp_after": target["temp_hp"], "damage_roll_ref": damage_ref}, receipt=receipt, phase="hp_commit")
    resolution = make("CommonDamageResolution", damage_id=did, root_action_id=receipt["action_id"], action_id=frame["action_id"], request_id=frame["intent"]["request_id"],
        source_actor_id=frame["intent"]["actor_id"], target_id=target_id, attack_roll_ref=attack_ref, damage_roll_ref=damage_ref,
        weapon=weapon, critical=critical, raw_amount=raw, damage_type=weapon["damage_type"], hp_before=hp_before, hp_after=target["hp"],
        temp_before=temp_before, temp_after=target["temp_hp"], amount=amount, damage_scale=scale,
        zero_hp_replacement=replacement, event_id=event["event_id"])
    state["damage_resolutions"].append(resolution)
    _refresh_conditions(state, target_id)
    if weapon["on_hit"] == "ghoul_paralysis" and target["hp"] > 0:
        _ghoul_rider(state, receipt, frame, target_id, provider)


def _ghoul_rider(state, receipt, frame, target_id, provider, *, pack=None):
    target = state["actors"][target_id]
    source_ref = "stormwreck_ghoul#/actions/claw"
    if any(e['request_id'] == frame['intent']['request_id'] and e['payload']['type'] == 'condition_immune'
           and e['payload']['target_id'] == target_id for e in state['events']): return
    eid = identity('common.effect', [frame['action_id'], target_id, source_ref])
    if eid in state['effects']: return
    if immune_to_ghoul(target):
        emit(state, receipt["action_id"], frame["intent"]["request_id"], {"type": "condition_immune", "target_id": target_id,
             "condition": "paralyzed", "source_ref": source_ref}, receipt=receipt, phase="hit_rider")
        return
    modifier = target["body"]["save_modifiers"].get("con", target["body"]["abilities"]["con"])
    result, save_ref = roll(state, receipt, frame, "ghoul_save", {"method": "d20", "modifier": modifier}, provider, phase="hit_rider_save")
    from .selected_saves import total
    if total(state, receipt, frame, target_id, save_ref, 'con', 10, pack) >= 10 or "paralyzed" in target["body"]["condition_immunities"]:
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


def turn_end(state, receipt, frame, actor_id, provider, *, pack=None):
    from .rule_effects import turn_end as rule_turn_end
    rule_turn_end(state, receipt, frame, actor_id, provider, pack=pack)
    for effect in state["effects"].values():
        if effect["status"] != "active" or effect["target_id"] != actor_id: continue
        if effect['kind'] == 'CommonRuleEffect': continue
        if effect['effect_id'] in frame['resolution'].get('settled_end_effects', []): continue
        target = state["actors"][actor_id]["body"]
        result, save_ref = roll(state, receipt, frame, "saveends." + effect["effect_id"],
            {"method": "d20", "modifier": target["save_modifiers"].get("con", target["abilities"]["con"])}, provider, phase="turn_end_save")
        from .selected_saves import total
        adjusted = total(state, receipt, frame, actor_id, save_ref, 'con', 10, pack)
        effect["remaining_turns"] -= 1
        frame['resolution'].setdefault('settled_end_effects', []).append(effect['effect_id'])
        if adjusted >= 10:
            _remove(state, receipt, frame, effect, "save_ends", save_ref)
        elif effect["remaining_turns"] == 0:
            _remove(state, receipt, frame, effect, "duration_turn_cap", save_ref)


def expire_clock(state, receipt, frame):
    for effect in state["effects"].values():
        if effect['kind'] == 'CommonRuleEffect' and effect['expiry']['kind'] in ('permanent', 'until_long_rest'): continue
        if effect["status"] == "active" and state["clock"]["elapsed_ms"] >= effect["expires_elapsed_ms"]:
            if effect['kind'] == 'CommonRuleEffect':
                from .rule_effects import end
                end(state, receipt, frame, effect['effect_id'], 'source_clock_expiry')
            else: _remove(state, receipt, frame, effect, "duration_clock")


def heal(state, receipt, frame, target_id, amount):
    from .rule_effects import heal as apply_heal
    return apply_heal(state, receipt, frame, target_id, amount)
