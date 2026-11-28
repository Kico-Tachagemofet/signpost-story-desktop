"""Closed runtime.damage-resolution.1.0.0 facts for true zero-HP replacement.

Unchanged hp_committed still means ordinary subtractive damage. Undead Fortitude
is a source-verified replacement before death, never a fictitious reduction/heal.
"""
from copy import deepcopy
from jsonschema import Draft202012Validator

from service.combat_rules.validator import ROOT, read_json, fingerprint
from .common import identity

ID = {"type": "string", "pattern": "^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$"}
UINT = {"type": "integer", "minimum": 0}
HASH = {"type": "string", "pattern": "^sha256:[0-9a-f]{64}$"}
NULL = {"type": "null"}
def obj(props): return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}
def nullable(s): return {"oneOf": [s, NULL]}
def array(s): return {"type": "array", "items": s, "uniqueItems": True}

SCHEMA = obj({"kind": {"const": "RuntimeDamageResolution"}, "version": {"const": "1.0.0"},
    "scope": {"$ref": "#/$defs/Scope"}, "rules": {"$ref": "#/$defs/RulesPin"}, "root_action_id": ID, "action_id": ID,
    "damage_id": ID, "target_id": ID, "damage_type": ID, "source_roll_refs": array(ID), "attack_roll_ref": nullable(ID),
    "packet_binding": {"oneOf": [obj({"type": {"const": "action_packet"}, "ordinal": UINT}), obj({"type": {"const": "region_trigger"}, "trigger_id": ID})]},
    "before": obj({"hp": UINT, "max_hp": UINT, "temp_hp": UINT, "resistances": array(ID), "immunities": array(ID), "vulnerabilities": array(ID),
        "template_key": nullable(ID), "template_fingerprint": nullable(HASH), "conditions": array(ID)}),
    "critical": {"type": "boolean"}, "save_half": nullable(obj({"roll_ref": ID, "dc": {"type": "integer"}, "success": {"type": "boolean"}})),
    "modifier_event_ids": array(ID), "reaction_adjusted_amount": UINT, "effective_damage": UINT, "temp_absorbed": UINT, "hp_after": UINT,
    "replacement": nullable(obj({"trait": {"const": "undead_fortitude"}, "template_key": {"const": "stormwreck_zombie_2014"},
        "template_fingerprint": HASH, "dc": {"type": "integer"}, "modifier": {"type": "integer"}, "roll_ref": ID, "applied": {"type": "boolean"}})),
    "commit_event_id": ID, "replacement_effect_id": nullable(ID)})


def validate_resolution(record, state, pack):
    """Recompute every numeric/identity fact; return stable diagnostic strings."""
    schema = {**SCHEMA, "$defs": read_json(ROOT / "contracts/v1_2/schema.json")["$defs"]}
    shape = list(Draft202012Validator(schema).iter_errors(record))
    if shape: return ["DAMAGE_RESOLUTION_SHAPE:" + "/".join(str(x) for x in e.path) for e in shape[:5]]
    errors = []
    def check(ok, code):
        if not ok: errors.append(code)
    event_map = {e["event_id"]: e for e in state["events"]}
    def event_for_roll(ref):
        fact = state["random_facts"].get(ref)
        event = event_map.get(fact["event_id"]) if fact else None
        if event is None or event["payload"].get("roll_ref") != ref: return None
        if event["payload"].get("result") != fact["outcome"]: return None
        if event["scope"] != record["scope"] or event["rules"] != record["rules"] or event["root_action_id"] != record["root_action_id"]: return None
        return event
    check(record["scope"] == state["scope"] and record["rules"] == state["rules"] == pack.pin, "DAMAGE_SCOPE")
    root = state["receipts"].get(record["root_action_id"])
    check(root is not None and root["intent"]["scope"] == record["scope"], "DAMAGE_ROOT")
    binding = record["packet_binding"]
    expected_id = identity("damage", [record["action_id"], record["target_id"], binding["ordinal"]]) if binding["type"] == "action_packet" else identity("damage", binding["trigger_id"])
    check(record["damage_id"] == expected_id, "DAMAGE_ID_BINDING")
    source = [event_for_roll(ref) for ref in record["source_roll_refs"]]
    check(bool(source) and all(e is not None and e["payload"]["phase"] == "damage_roll" and e["payload"]["method"] == "dice" for e in source), "DAMAGE_ROLL_BINDING")
    if not source or any(e is None for e in source): return errors
    action = state["action_inputs"].get(record["action_id"])
    check(action is not None and action["root_action_id"] == record["root_action_id"] and action["intent"]["scope"] == record["scope"], "DAMAGE_ACTION_INPUT")
    if action is None: return errors
    check(all(e["payload"]["action_id"] == record["action_id"] or (
        state["action_inputs"].get(e["payload"]["action_id"], {}).get("operation") == "sneak_attack"
        and state["action_inputs"][e["payload"]["action_id"]]["parent_frame_id"] == action["frame_id"])
        for e in source), "DAMAGE_SOURCE_ACTION")
    if binding["type"] == "action_packet":
        check(record["target_id"] in action["intent"]["target"].get("entity_ids", []), "DAMAGE_TARGET_INPUT")
        op = action["operation"]
        expected_type = "fire" if op == "fire_bolt" else "force" if op == "magic_missile" else "psychic" if op == "dissonant_whispers" else action["facts"].get("weapon", {}).get("damage_type")
        check(record["damage_type"] == expected_type, "DAMAGE_TYPE_SOURCE")
    else:
        check(binding["trigger_id"] in state["trigger_ledger"], "DAMAGE_REGION_TRIGGER")
    amount = max(0, sum(e["payload"]["result"]["total"] for e in source))
    attack = event_for_roll(record["attack_roll_ref"]) if record["attack_roll_ref"] else None
    expected_critical = bool(attack and attack["payload"]["method"] == "d20" and attack["payload"]["result"]["faces"][attack["payload"]["result"]["kept_index"]] == 20)
    check(record["critical"] == expected_critical, "DAMAGE_CRITICAL_BINDING")
    if attack and attack["payload"]["method"] == "jiaobei":
        scale = attack["payload"]["result"]["damage_scale"]
        amount = amount * scale["numerator"] // scale["denominator"]
    if attack:
        check(attack["payload"]["action_id"] == record["action_id"] and attack["payload"]["phase"] == "attack_roll", "DAMAGE_ATTACK_ACTION")
    if record["save_half"]:
        save = event_for_roll(record["save_half"]["roll_ref"])
        check(save is not None and save["payload"]["method"] == "d20" and save["payload"]["phase"] == "save_roll", "DAMAGE_SAVE_BINDING")
        if save:
            check(record["save_half"]["success"] == (save["payload"]["result"]["total"] >= record["save_half"]["dc"] or "deafened" in record["before"]["conditions"]), "DAMAGE_SAVE_TOTAL")
            if record["save_half"]["success"]: amount //= 2
    seq = max(e["seq"] for e in source)
    for event_id in record["modifier_event_ids"]:
        event = event_map.get(event_id)
        check(event is not None and event["scope"] == record["scope"] and event["rules"] == record["rules"] and event["root_action_id"] == record["root_action_id"], "DAMAGE_MODIFIER_BINDING")
        if event is None: continue
        p = event["payload"]
        check(p.get("type") == "damage_modified" and p.get("damage_id") == record["damage_id"] and p.get("target_id") == record["target_id"]
              and p.get("damage_before") == amount and event["seq"] > seq, "DAMAGE_MODIFIER_ORDER")
        if p.get("reason_ability_id") == "runtime.damage.type.v1":
            b = record["before"]
            expected = 0 if record["damage_type"] in b["immunities"] else amount
            if record["damage_type"] not in b["immunities"]:
                if record["damage_type"] in b["resistances"]: expected //= 2
                if record["damage_type"] in b["vulnerabilities"]: expected *= 2
            check(p.get("damage_after") == expected, "DAMAGE_MITIGATION_EVENT")
            seq = event["seq"]
            continue
        if p.get("reason_ability_id") == "action.uncanny_dodge": next_amount = amount // 2
        elif p.get("reason_ability_id") == "action.cutting_words":
            candidates = [e for e in state["events"] if e["request_id"] == event["request_id"] and e["payload"].get("type") == "roll_recorded" and e["payload"]["phase"] == "damage_roll" and e["seq"] < event["seq"]]
            check(len(candidates) == 1, "DAMAGE_CUTTING_WORDS_ROLL")
            next_amount = max(0, amount - candidates[0]["payload"]["result"]["total"]) if candidates else amount
        else: next_amount = amount; check(False, "DAMAGE_MODIFIER_RULE")
        check(p.get("damage_after") == next_amount, "DAMAGE_MODIFIER_TOTAL")
        amount, seq = next_amount, event["seq"]
    check(amount == record["reaction_adjusted_amount"], "DAMAGE_REACTION_TOTAL")
    before = record["before"]
    mitigated = 0 if record["damage_type"] in before["immunities"] else amount
    if record["damage_type"] not in before["immunities"]:
        if record["damage_type"] in before["resistances"]: mitigated //= 2
        if record["damage_type"] in before["vulnerabilities"]: mitigated *= 2
    check(record["effective_damage"] == mitigated and record["temp_absorbed"] == min(before["temp_hp"], mitigated), "DAMAGE_MITIGATION")
    after_hp = max(0, before["hp"] - (mitigated - record["temp_absorbed"]))
    template = pack.adopted["templates"].get(before["template_key"])
    eligible = bool(template and before["template_key"] == "stormwreck_zombie_2014" and after_hp == 0 and before["hp"] > 0
                    and mitigated > 0 and record["damage_type"] != "radiant" and not record["critical"])
    check((record["replacement"] is not None) == eligible, "ZERO_HP_ELIGIBILITY")
    applied = False
    if template:
        check(before["template_fingerprint"] == fingerprint(template), "DAMAGE_TEMPLATE_PIN")
        check(before["immunities"] == template["defenses"]["damage_immunities"] and before["resistances"] == template["defenses"]["damage_resistances"] and before["vulnerabilities"] == template["defenses"]["damage_vulnerabilities"], "DAMAGE_TEMPLATE_DEFENSES")
    if record["replacement"] is not None:
        replacement = record["replacement"]
        check(template is not None and replacement["template_fingerprint"] == fingerprint(template), "ZERO_HP_TEMPLATE")
        modifier = template["reference_statistics"]["saving_throw_totals"]["CON"] if template else None
        check(replacement["modifier"] == modifier and replacement["dc"] == 5 + mitigated, "ZERO_HP_DC")
        save = event_for_roll(replacement["roll_ref"])
        check(save is not None and save["payload"]["phase"] == "save_roll" and save["payload"]["result"]["modifier"] == modifier
              and save["payload"]["action_id"] == record["action_id"] and save["seq"] > seq
              and replacement["roll_ref"] == identity("roll", [record["root_action_id"], record["action_id"], "undead_fortitude." + record["damage_id"]]), "ZERO_HP_ROLL")
        applied = bool(save and save["payload"]["result"]["total"] >= replacement["dc"] and eligible)
        check(replacement["applied"] == applied, "ZERO_HP_RESULT")
        if applied: after_hp = 1
    check(record["hp_after"] == after_hp, "DAMAGE_HP_RESULT")
    commit = event_map.get(record["commit_event_id"])
    check(commit is not None and commit["root_action_id"] == record["root_action_id"] and commit["scope"] == record["scope"] and commit["rules"] == record["rules"], "DAMAGE_COMMIT_BINDING")
    if applied:
        effect = state["effects"].get(record["replacement_effect_id"])
        expected_effect_id = identity("effect", [record["root_action_id"], record["action_id"], "runtime.zero_hp_replacement", [record["target_id"]], record["damage_id"]])
        check(record["replacement_effect_id"] == expected_effect_id and effect is not None and effect["effect_id"] == "runtime.zero_hp_replacement" and effect["lifetime"]["ended"] is not None
              and effect["parameters"] == {"damage_id": record["damage_id"], "effective_damage": mitigated, "hp_before": before["hp"], "hp_after": 1,
                    "dc": record["replacement"]["dc"], "roll_ref": record["replacement"]["roll_ref"]}, "ZERO_HP_EFFECT_BINDING")
        if effect is not None:
            life = effect["lifetime"]
            applied_events = [e for e in state["events"] if e["payload"].get("type") == "effect_applied" and e["payload"].get("effect_instance_id") == expected_effect_id]
            ended = event_map.get(life["ended"]["event_id"]) if life["ended"] else None
            check(life["owner_id"] == record["target_id"] and life["subject_ids"] == [record["target_id"]] and life["source_action_id"] == record["action_id"]
                  and life["state_scope"] == record["scope"] and life["rules"] == record["rules"] and len(applied_events) == 1
                  and ended is not None and ended["payload"] == {"type": "effect_ended", "effect_instance_id": expected_effect_id, "reason": "removed"}
                  and commit is not None and save is not None and save["seq"] < applied_events[0]["seq"] < commit["seq"] < ended["seq"], "ZERO_HP_EFFECT_SEQUENCE")
        check(commit is not None and commit["payload"] == {"type": "phase_completed", "phase": "hp_commit"}, "ZERO_HP_PHASE")
    else:
        check(record["replacement_effect_id"] is None, "ZERO_HP_FALSE_EFFECT")
        check(commit is not None and commit["payload"] == {"type": "hp_committed", "damage_id": record["damage_id"], "target_id": record["target_id"],
            "hp_before": before["hp"], "hp_after": after_hp, "damage": mitigated - record["temp_absorbed"]}, "DAMAGE_COMMIT_FACT")
    return errors


def validate_all(state, pack, *, before=None):
    errors, seen = [], set()
    used_replacement_rolls = set()
    for r in state["damage_resolutions"]:
        if r["damage_id"] in seen: errors.append("DUPLICATE_DAMAGE_RESOLUTION")
        seen.add(r["damage_id"])
        if r["replacement"] is not None:
            ref = r["replacement"]["roll_ref"]
            if ref in used_replacement_rolls: errors.append("ZERO_HP_DUPLICATE_ROLL")
            used_replacement_rolls.add(ref)
        errors.extend(validate_resolution(r, state, pack))
    if before is not None:
        old_ids = {r["damage_id"] for r in before["damage_resolutions"]}
        hp = {k: {"hp": a["body"]["hp"], "temp_hp": a["body"]["temp_hp"]} for k, a in before["actors"].items()}
        commits = {r["commit_event_id"]: r for r in state["damage_resolutions"] if r["damage_id"] not in old_ids}
        for event in state["events"][len(before["events"]):]:
            p = event["payload"]
            if event["event_id"] in commits:
                r = commits[event["event_id"]]; b = hp[r["target_id"]]
                if b["hp"] != r["before"]["hp"]: errors.append("DAMAGE_BEFORE_AUTHORITY")
                b["hp"] = r["hp_after"]
            elif p["type"] == "healing_committed": hp[p["target_id"]]["hp"] = p["hp_after"]
            elif p["type"] == "temp_hp_changed":
                if hp[p["target_id"]]["temp_hp"] != p["before"]: errors.append("TEMP_HP_BEFORE_AUTHORITY")
                hp[p["target_id"]]["temp_hp"] = p["after"]
        if any(hp[k] != {"hp": a["body"]["hp"], "temp_hp": a["body"]["temp_hp"]} for k, a in state["actors"].items()): errors.append("DAMAGE_AFTER_AUTHORITY")
    return errors
