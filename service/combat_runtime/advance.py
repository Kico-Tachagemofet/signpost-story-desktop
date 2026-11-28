"""K3-B4: trusted minimal driver for autonomous seats.

The client only asks the host to advance; it never names an actor, an action
list or an authority.  This module implements the smallest ordinary-combat
policy needed to reach the next decision point:

* an autonomous/hostile actor attacks the nearest currently visible enemy that
  the real executor accepts;
* if the actor still has its action but cannot reach anyone, it steps toward the
  nearest enemy using the engine's own path preflight;
* otherwise it ends its personal turn;
* reaction windows that do not belong to the human seat are answered through
  `bridge.autonomous_response` (defensive reaction or decline).

It stops on: player turn, player reaction window, round-read gate, combat end.
No K6 tactical planner, no client-supplied actions and no rule math.
"""
from .common import RuntimeRule
from . import movement as movement_mod

AUTONOMOUS_SEATS = ("autonomous_player", "hostile_ai")
MAX_STEPS = 24
STOP_PLAYER_TURN = "player_turn"
STOP_PLAYER_REACTION = "player_reaction"
STOP_ROUND_READ = "round_read"
STOP_COMBAT_ENDED = "combat_ended"
STOP_OUTCOME = "outcome"
STOP_STEP_LIMIT = "step_limit"
STOP_AWAITING_REACTION = "awaiting_reaction"


def _participant(state, actor_id):
    return next((p for p in state["combat"]["participants"] if p["entity_id"] == actor_id), None)


def _seat(state, actor_id):
    participant = _participant(state, actor_id)
    return participant["controller"] if participant else None


def _faction(state, actor_id):
    participant = _participant(state, actor_id)
    return participant["faction_id"] if participant else None


def _down(actor):
    body = actor["body"]
    return bool(body["death"]["dead"] or body["hp"] == 0)


def _visible_entities(state, actor_id):
    known = next((k for k in state["scene"]["knowledge"] if k["observer_id"] == actor_id), None)
    if known is None:
        return set()
    return {e["entity_id"] for e in known["entity_observations"] if e["visibility"] == "current"}


def _position(state, actor_id):
    return movement_mod.entity(state["scene"], actor_id)["position"]


def _distance_squared(state, actor_id, target_id):
    a, b = _position(state, actor_id), _position(state, target_id)
    return (a["x_u"] - b["x_u"]) ** 2 + (a["y_u"] - b["y_u"]) ** 2


def _grant_remaining(state, actor_id, kind):
    grants = state["actors"][actor_id]["projection"]["budget"]["grants"]
    return sum(max(0, int(g["remaining"])) for g in grants if g["kind"] == kind)


def _enemies(state, actor_id):
    """Living, currently observed different-faction actors, nearest first for policy only."""
    faction = _faction(state, actor_id)
    visible = _visible_entities(state, actor_id)
    return sorted((p["entity_id"] for p in state["combat"]["participants"]
                   if p["entity_id"] != actor_id and p["entity_id"] in visible
                   and p["faction_id"] != faction
                   and p["entity_id"] in state["actors"]
                   and not _down(state["actors"][p["entity_id"]])),
                  key=lambda target_id: (_distance_squared(state, actor_id, target_id), target_id))


def _player_responder(state):
    seats = {p["entity_id"]: p["controller"] for p in state["combat"]["participants"]}
    pending = state["combat"]["pending_root_action_id"]
    if pending is None:
        return None
    receipt = state["receipts"][pending]
    for window_id in receipt["pending_window_ids"]:
        window = state["windows"][window_id]
        if window["status"] != "open":
            continue
        for responder in window["responders"]:
            if seats.get(responder["entity_id"]) == "player":
                return responder["entity_id"]
    return None


def _preview_legal(bridge, state, pack, command, request_id):
    try:
        return bool(bridge.preview(state, pack, command, request_id, authority="engine").get("legal"))
    except (RuntimeRule, ValueError):
        return False


def _attack_command(state, actor_id, targets, bridge, pack, request_id, counter):
    for target_id in targets:
        command = {"action": "attack", "actor_id": actor_id, "target_id": target_id}
        if _preview_legal(bridge, state, pack, command, "%s:preview:%d" % (request_id, counter)):
            return command, {"kind": "attack", "actor_id": actor_id, "target_id": target_id}
    return None, None


def _move_command(state, actor_id, targets, bridge, pack, request_id, counter):
    remaining = _grant_remaining(state, actor_id, "movement")
    if remaining <= 0 or not targets:
        return None, None
    origin, target = _position(state, actor_id), _position(state, targets[0])
    dx, dy = target["x_u"] - origin["x_u"], target["y_u"] - origin["y_u"]
    distance = int(round((dx * dx + dy * dy) ** 0.5))
    if distance <= 0:
        return None, None
    # Aim just inside the 5ft melee edge (footprints ~1500u each), then let the
    # real path preflight decide walls, cost and stop boundaries.
    desired = max(0, distance - 8000)
    cap = min(remaining, desired)
    for step in (cap, cap // 2, cap // 4):
        if step <= 0:
            continue
        destination = {"x_u": origin["x_u"] + int(round(dx * step / distance)),
                       "y_u": origin["y_u"] + int(round(dy * step / distance)),
                       "z_u": origin["z_u"]}
        command = {"action": "move", "actor_id": actor_id, "destination": destination}
        if _preview_legal(bridge, state, pack, command, "%s:preview:m%d" % (request_id, counter)):
            return command, {"kind": "move", "actor_id": actor_id, "destination": destination}
    return None, None


def _reaction_choices(pack, choices):
    result = []
    for choice in choices:
        result.append({"responder_id": choice["responder_id"],
                       "decision": choice["decision"],
                       "definition_id": choice.get("definition_id"),
                       "name": choice.get("name"),
                       "summary": choice.get("summary"),
                       "reason": choice.get("reason")})
    return result


def drive(bridge, pack, provider, request_id, *, current, commit):
    """Drive autonomous seats until a human decision point.

    `current()` returns the latest authoritative runtime state after the host
    persisted previous proposals.  `commit(proposal, index)` writes one proposal
    through the host's normal durable commit and settles start hooks.
    """
    from .bridge import autonomous_response

    steps, reactions = [], []
    for index in range(MAX_STEPS):
        state = current()
        c = state["combat"]
        if c["phase"] == "ended":
            return {"state": state, "stop": STOP_COMBAT_ENDED, "steps": steps, "reactions": reactions}
        outcome = bridge.battle_outcome(state)
        if outcome is not None and c["pending_root_action_id"] is None:
            return {"state": state, "stop": STOP_OUTCOME, "outcome": outcome,
                    "steps": steps, "reactions": reactions}
        if c["phase"] == "awaiting_round_read":
            return {"state": state, "stop": STOP_ROUND_READ, "steps": steps, "reactions": reactions}
        if c["phase"] == "awaiting_reaction":
            if _player_responder(state) is not None:
                return {"state": state, "stop": STOP_PLAYER_REACTION, "steps": steps, "reactions": reactions}
            out = autonomous_response(state, pack, provider, seats=AUTONOMOUS_SEATS)
            if not out["proposals"]:
                return {"state": state, "stop": STOP_AWAITING_REACTION, "steps": steps, "reactions": reactions}
            for offset, proposal in enumerate(out["proposals"]):
                commit(proposal, index * 16 + offset)
            reactions.extend(_reaction_choices(pack, out["choices"]))
            continue
        if c["phase"] != "active_turn":
            return {"state": state, "stop": c["phase"], "steps": steps, "reactions": reactions}
        selected = c["selected_actor_id"]
        if selected is None or selected not in state["actors"]:
            return {"state": state, "stop": "no_selected_actor", "steps": steps, "reactions": reactions}
        if _seat(state, selected) not in AUTONOMOUS_SEATS:
            return {"state": state, "stop": STOP_PLAYER_TURN, "steps": steps, "reactions": reactions}
        if _down(state["actors"][selected]):
            proposal = bridge.end_turn(state, pack, "%s:end:%d" % (request_id, index), provider,
                                       actor_id=selected, authority="engine")
            commit(proposal, index * 16 + 15)
            steps.append({"kind": "end_turn", "actor_id": selected})
            continue
        targets = _enemies(state, selected)
        action_remaining = _grant_remaining(state, selected, "action")
        command = step = None
        if action_remaining > 0 and targets:
            command, step = _attack_command(state, selected, targets, bridge, pack, request_id, index)
            if command is None:
                command, step = _move_command(state, selected, targets, bridge, pack, request_id, index)
        if command is not None:
            proposal = bridge.commit(state, pack, command, "%s:action:%d" % (request_id, index),
                                     provider, authority="engine")
            if not (proposal.get("replayed") or proposal.get("noop")):
                commit(proposal, index * 16)
                steps.append(step)
                continue
        proposal = bridge.end_turn(state, pack, "%s:end:%d" % (request_id, index), provider,
                                   actor_id=selected, authority="engine")
        commit(proposal, index * 16 + 15)
        steps.append({"kind": "end_turn", "actor_id": selected})
    return {"state": current(), "stop": STOP_STEP_LIMIT, "steps": steps, "reactions": reactions}
