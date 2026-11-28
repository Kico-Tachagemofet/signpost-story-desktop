"""Small observer-only K5 view; never serialize the authority/receipt wholesale.

The public HTTP surface always asks for the human player seat (Ada).  This
module only knows how to redact one observer's snapshot; host callers may ask a
trusted internal question about another seat (probes/fixtures), but no client
supplied observer reaches the projection.
"""
from copy import deepcopy

from .common import require
from .common import identity
from .map_adapter import display as map_display

# Player-facing effect summaries for the reactions the executor actually offers.
# They describe the installed operation, not a second rules table.
REACTION_SUMMARIES = {
    "uncanny_dodge": "将这次攻击造成的伤害减半",
    "cutting_words": "削减这次攻击的伤害或命中",
    "shield": "直到你下回合开始，AC +5",
    "counterspell": "反制这次施法",
    "opportunity": "对离开触及范围的敌人进行一次攻击",
    "sneak_attack": "为这次命中追加偷袭伤害",
}


def reaction_summary(pack, definition_id):
    try:
        operation = pack.operation(definition_id)
    except Exception:
        operation = None
    if operation in REACTION_SUMMARIES:
        return REACTION_SUMMARIES[operation]
    return pack.definition(definition_id)["display_name"] + "（反应）"


def actor_name(actor_id, actor, names=None):
    """Stable display name from the host party ledger or the pinned statblock pointer."""
    if names and actor_id in names:
        return names[actor_id]
    source = actor.get("source") or {}
    if source.get("kind") == "creature":
        pointer = (source.get("profile") or {}).get("pointer") or ""
        parts = [part for part in pointer.split("/") if part]
        if parts:
            return parts[-1]
        return "敌人"
    return "同伴"


def _participant(participant, actor, names):
    body = actor["body"]
    return {"entity_id": participant["entity_id"], "controller": participant["controller"],
            "faction_id": participant["faction_id"], "initiative_total": participant["initiative_total"],
            "name": actor_name(participant["entity_id"], actor, names),
            "hp": body["hp"], "max_hp": body["max_hp"], "temp_hp": body["temp_hp"], "ac": body["ac"],
            "attacks_per_action": int(actor["projection"].get("attacks_per_action") or 1),
            "conditions": list(body["conditions"]),
            "down": bool(body["death"]["dead"] or body["hp"] == 0)}


def _known_spells(actor, pack):
    result = []
    for definition_id in actor["projection"].get("known_spell_ids") or []:
        definition = pack.definition(definition_id)
        try:
            operation = pack.operation(definition_id)
            executable = True
        except Exception:
            operation, executable = None, False
        try:
            minimum_slot = int(pack.policy(definition_id)["minimum_slot"] or 0)
        except Exception:
            minimum_slot = 0
        result.append({"definition_id": definition_id, "name": definition["display_name"],
                       "operation": operation, "minimum_slot": minimum_slot,
                       "selection": definition["target"]["selection"], "executable": executable})
    result.sort(key=lambda item: (item["minimum_slot"], item["name"], item["definition_id"]))
    return result


def _log_payload(event, state, observer_id, current):
    """Closed per-event projection: no raw fallback, nested grants or ID arrays."""
    p, kind = event["payload"], event["payload"]["type"]
    if kind == "combat_started": return {"type": kind, "message": "战斗开始", "participant_ids": [x for x in p["participant_ids"] if x in current]}
    if kind == "combat_ended": return {"type": kind, "reason": p["reason"]}
    if kind == "initiative_set": return {"type": kind, "order": [{"entity_id": x["entity_id"], "total": x["total"]} for x in p["order"] if x["entity_id"] in current]}
    if kind in ("hp_committed", "healing_committed", "temp_hp_changed"):
        if p["target_id"] not in current: return None
        if p["target_id"] != observer_id: return {"type": kind, "target_id": p["target_id"], "message": "受到伤害" if kind == "hp_committed" else "生命状态改变"}
        fields = ("hp_before", "hp_after", "damage") if kind == "hp_committed" else ("hp_before", "hp_after", "healing") if kind == "healing_committed" else ("before", "after", "operation")
        return {"type": kind, "target_id": observer_id, **{k: p[k] for k in fields}}
    if kind == "effect_applied":
        targets = [x for x in p["subject_ids"] if x in current]
        return {"type": kind, "effect_id": p["effect_id"], "subject_ids": targets} if targets else None
    if kind == "condition_changed":
        return {"type": kind, "entity_id": p["entity_id"], "condition_id": p["condition_id"], "operation": p["operation"]} if p["entity_id"] in current else None
    if kind == "movement_segment":
        return {"type": kind, "actor_id": p["actor_id"], "message": "移动"} if p["actor_id"] in current else None
    if kind == "door_changed":
        known = next(k for k in state["scene"]["knowledge"] if k["observer_id"] == observer_id)
        return {k: p[k] for k in ("type", "door_id", "before", "after")} if any(o["door_id"] == p["door_id"] for o in known["door_observations"]) else None
    if kind in ("turn_started", "turn_ended"):
        return {"type": kind, "actor_id": p["actor_id"], "round": p["round"]} if p["actor_id"] in current else None
    if kind == "resource_granted":
        return {"type": kind, "actor_id": observer_id, "kind": p["grant"]["kind"], "remaining": p["grant"]["remaining"]} if p["actor_id"] == observer_id else None
    if kind == "cost_paid":
        own_grants = {g["grant_id"] for g in state["actors"][observer_id]["projection"]["budget"]["grants"]}
        return {"type": kind, "amount": p["amount"], "cost_id": p["cost_id"]} if p["grant_id"] in own_grants else None
    if kind in ("round_read_opened", "round_read_acknowledged"): return {"type": kind, "completed_round": p["gate"]["completed_round"], "presentation": p["gate"]["presentation"]}
    if kind == "clock_advanced": return {"type": kind, "duration_ms": p["slice"]["duration_ms"]}
    # Private rolls, request/root IDs, responders, discovery truth, effect source
    # instances, lifetime fingerprints and unrecognized future event types stay
    # out until a concrete observer projection is implemented.
    return None


def view(state, observer_id, pack=None, names=None):
    known = next((k for k in state["scene"]["knowledge"] if k["observer_id"] == observer_id), None)
    require(known is not None, "OBSERVER_UNKNOWN", "No registered observer snapshot")
    current = {e["entity_id"] for e in known["entity_observations"] if e["visibility"] == "current"} | {observer_id}
    logs = []
    for event in state["events"]:
        payload = _log_payload(event, state, observer_id, current)
        if payload is not None: logs.append({"public_id": identity("public.log", [state["scope"], observer_id, event["seq"], payload]), "seq": event["seq"], "payload": payload})
    for r in state.get("damage_resolutions", []):
        if r["target_id"] not in current or not r["replacement"]: continue
        fact = state["random_facts"][r["replacement"]["roll_ref"]]["outcome"]
        payload = {"type": "zero_hp_replacement", "target_id": r["target_id"], "received_damage": r["effective_damage"],
                   "dc": r["replacement"]["dc"], "save_total": fact["total"], "remaining_hp": r["hp_after"], "applied": r["replacement"]["applied"]}
        logs.append({"public_id": identity("public.damage", [state["scope"], observer_id, payload]), "payload": payload})
    c = state["combat"]
    observer_actor = state["actors"][observer_id]
    budget = deepcopy(observer_actor["projection"]["budget"])
    budget["attacks_per_action"] = int(observer_actor["projection"].get("attacks_per_action") or 1)
    budget["movement_speed_u"] = int(observer_actor["projection"].get("movement_speed_u") or 0)
    pending = []
    if c["pending_root_action_id"]:
        r = state["receipts"][c["pending_root_action_id"]]
        for wid in r["pending_window_ids"]:
            w = state["windows"][wid]
            offered = next((x for x in w["responders"] if x["entity_id"] == observer_id), None)
            if offered:
                subject_id = w["trigger"].get("subject_id")
                options = []
                for o in offered["options"]:
                    definition_id = o["definition_id"]
                    definition = pack.definition(definition_id) if pack is not None else None
                    operation = None
                    if pack is not None:
                        try:
                            operation = pack.operation(definition_id)
                        except Exception:
                            operation = None
                    options.append({"option_id": o["option_id"], "definition_id": definition_id,
                                    "name": definition["display_name"] if definition else definition_id,
                                    "operation": operation,
                                    "summary": reaction_summary(pack, definition_id) if pack is not None else "",
                                    "response_id": o["action_intent"]["request_id"],
                                    "uses_reaction_resource": bool(o.get("uses_reaction_resource")),
                                    "costs": deepcopy(o["costs"])})
                pending.append({"window_id": wid, "root_action_id": r["action_id"], "phase": w["trigger"]["phase"],
                    "trigger_subject_id": subject_id,
                    "trigger_subject_name": actor_name(subject_id, state["actors"][subject_id], names) if subject_id in current and subject_id in state["actors"] else None,
                    "expected_revision": state["revision"], "decline_response_id": identity("decline", wid),
                    "options": options})
    result = {"format_version": "1.0.0", "scope": deepcopy(state["scope"]), "revision": state["revision"], "phase": c["phase"], "round": c["round"],
            "combat_id": c["combat_id"], "selected_actor_id": c["selected_actor_id"],
            "selection_authority": c["selection_authority"],
            "participants": [_participant(p, state["actors"][p["entity_id"]], names)
                             for p in c["participants"] if p["entity_id"] in current],
            "observer_id": observer_id, "knowledge": deepcopy(known), "own_budget": budget,
            "own_body": {k: deepcopy(state["actors"][observer_id]["body"][k]) for k in ("hp", "max_hp", "temp_hp", "conditions")},
            "known_spells": _known_spells(observer_actor, pack) if pack is not None else [],
            "read_gate": deepcopy(c["round_read_gate"]), "pending_options": pending, "mechanical_log": logs,
            "stage": "isolated_runtime_not_formal_application"}
    display = map_display(state, observer_id, pack)
    if display is not None:
        result["map_display"] = display
    return result
