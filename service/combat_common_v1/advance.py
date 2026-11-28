"""Trusted ordinary-combat driver using only the selected space strategy."""
from .contracts import need, RuntimeRule
from . import space, effects

MAX_STEPS = 24


def _seat(state, aid):
    return next(p["controller"] for p in state["combat"]["participants"] if p["entity_id"] == aid)


def _targets(state, aid, pack):
    factions = {p["entity_id"]: p["faction_id"] for p in state["combat"]["participants"]}
    candidates = [tid for tid in space.observed_ids(state["spatial"], aid, pack)
                  if tid != aid and factions[tid] != factions[aid] and state["actors"][tid]["body"]["hp"] > 0]
    return sorted(candidates, key=lambda tid: (space.range_result(state["spatial"], aid, tid, 0, pack)["distance_u"], tid))


def drive(bridge, pack, provider, request_id, *, current, commit):
    steps, reactions = [], []
    for index in range(MAX_STEPS):
        state = current()
        combat = state["combat"]
        if combat["phase"] == "ended": return {"state": state, "stop": "combat_ended", "steps": steps, "reactions": reactions}
        result = bridge.battle_outcome(state)
        if result is not None and combat["pending_root_action_id"] is None:
            return {"state": state, "stop": "outcome", "outcome": result, "steps": steps, "reactions": reactions}
        if combat["phase"] == "awaiting_round_read": return {"state": state, "stop": "round_read", "steps": steps, "reactions": reactions}
        if combat["phase"] == "awaiting_reaction":
            r = state["receipts"][combat["pending_root_action_id"]]
            w = state["windows"][r["pending_window_ids"][0]]
            if any(_seat(state, x["entity_id"]) == "player" for x in w["responders"]):
                return {"state": state, "stop": "player_reaction", "steps": steps, "reactions": reactions}
            out = bridge.autonomous_response(state, pack, provider)
            if not out["proposals"]: return {"state": state, "stop": "awaiting_reaction", "steps": steps, "reactions": reactions}
            for offset, proposal in enumerate(out["proposals"]): commit(proposal, index * 16 + offset)
            reactions.extend(out["choices"])
            continue
        aid = combat["selected_actor_id"]
        need(combat["phase"] == "active_turn" and aid in state["actors"], "COMMON_TURN", "Actual active selected actor required")
        if _seat(state, aid) == "player": return {"state": state, "stop": "player_turn", "steps": steps, "reactions": reactions}
        actor = state["actors"][aid]
        command = None
        if not effects.incapacitated(actor):
            budget = actor["projection"]["budget"]
            can_attack = any(g["kind"] == "action" and g["remaining"] for g in budget["grants"]) or any(s["remaining"] for s in budget["attack_sequences"])
            targets = _targets(state, aid, pack)
            if can_attack:
                for tid in targets:
                    candidate = {"action": "attack", "actor_id": aid, "target_id": tid}
                    try:
                        bridge.preview(state, pack, candidate, f"{request_id}:preview:{index}:{tid}", authority="engine")
                        command = candidate; break
                    except RuntimeRule as exc:
                        if exc.code not in ("OUT_OF_RANGE", "INSUFFICIENT_RESOURCE", "MISSING_RESOLVER", "ROLL_METHOD"): raise
                if command is None and targets:
                    tid = targets[0]
                    remaining = sum(g["remaining"] for g in budget["grants"] if g["kind"] == "movement")
                    from .actors import weapon
                    selected = next(w["instance_id"] for w in actor["body"]["equipment"] if w["equipped"])
                    reach = weapon(actor, selected, pack)["reach_u"]
                    distance = space.range_result(state["spatial"], aid, tid, reach, pack)["distance_u"]
                    amount = min(remaining, max(0, distance - reach))
                    if amount > 0:
                        candidate = {"action": "move", "actor_id": aid, "target_id": tid, "direction": "approach", "displacement_u": amount}
                        try:
                            bridge.preview(state, pack, candidate, f"{request_id}:move-preview:{index}", authority="engine")
                            command = candidate
                        except RuntimeRule as exc:
                            if exc.code not in ("OUT_OF_RANGE", "INSUFFICIENT_RESOURCE", "MISSING_RESOLVER", "KNOWN_BLOCKED", "COMMON_ROUTE_DISCOVERY_PENDING"): raise
        if command is None:
            proposal = bridge.end_turn(state, pack, f"{request_id}:end:{index}", provider, actor_id=aid, authority="engine")
            kind = "end_turn"
        else:
            proposal = bridge.commit(state, pack, command, f"{request_id}:action:{index}", provider, authority="engine")
            kind = command["action"]
        commit(proposal, index * 16 + 15)
        steps.append({"kind": kind, "actor_id": aid})
    return {"state": current(), "stop": "step_limit", "steps": steps, "reactions": reactions}
