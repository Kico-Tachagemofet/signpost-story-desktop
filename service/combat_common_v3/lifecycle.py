"""Personal turns and the same explicit settled-round reading barrier."""
from copy import deepcopy

from service.combat_rules.validator import fingerprint
from . import RUNTIME_VERSION, EXECUTION_PROFILE
from .contracts import need, make, exact, closed, identity, document
from .state import emit, roll, sync, finish_proposal
from . import budget, effects


def read_gate():
    return {"status": "not_required", "completed_round": 0, "narrative_event_id": None, "ack_request_id": None,
            "presentation": "none", "settled_event_range": None, "narrative_failure_event_id": None, "log_only_choice_request_id": None}


def _open_read(state, root, request_id, *, receipt=None, terminal=False):
    c = state["combat"]
    first = state["round_first_seq"]
    if terminal:
        # A round may already have been presented before its explicit end.
        # Keep that text consumed while including the actual terminal/effect facts.
        for row in state["presentations"]:
            if row["operation"] in ("narrative_ready", "choose_log_only"):
                first = max(first, row["data"]["event_range"]["last_seq"] + 1)
    span = {"first_seq": first, "last_seq": len(state["events"])}
    generation = identity("common.narrative", [c["combat_id"], c["round"], span])
    state["narrative_generation_id"] = generation
    gate = read_gate()
    gate.update(status="awaiting", completed_round=c["round"], presentation="generating", settled_event_range=span)
    c.update(selected_actor_id=None, active_group_id=None, selection_authority=None, round_read_gate=gate)
    if not terminal:
        c["phase"] = "awaiting_round_read"
    emit(state, root, request_id, {"type": "round_read_opened", "completed_round": c["round"],
        "generation_id": generation, "event_range": span}, receipt=receipt, phase="round_read")


def _start(state, actor_id, pack, root, request_id, provider, receipt=None):
    token = identity("common.turn", [state["combat"]["combat_id"], state["combat"]["round"], actor_id])
    event = emit(state, root, request_id, {"type": "turn_started", "actor_id": actor_id, "turn_token": token, "round": state["combat"]["round"]})
    budget.turn(state, pack, actor_id, operation="turn_start", token=token, round_number=state["combat"]["round"], event_id=event["event_id"])
    state["combat"].update(selected_actor_id=actor_id, active_group_id=identity("common.group", [state["combat"]["combat_id"], actor_id]),
                            selection_authority="player" if next(p["controller"] for p in state["combat"]["participants"] if p["entity_id"] == actor_id) == "player" else "engine")
    # Survival is a direct turn-start fact, not a fabricated pending region hook.
    from . import survival
    from .selected_abilities import enabled
    if not enabled(pack): survival.death_save(state, receipt, survival.turn_frame(root, request_id, actor_id), actor_id, provider)
    from .rule_effects import end
    carrier = {'root_action_id': root, 'intent': {'request_id': request_id}}
    for effect in list(state['effects'].values()):
        if effect['status'] == 'active' and effect.get('recipe_key') == 'disengage' and effect['target_id'] == actor_id:
            end(state, receipt, carrier, effect['effect_id'], 'personal_start_expiry')
    from .regions import active
    from .harpy import charm
    if active(state) or charm(state,actor_id) is not None or enabled(pack) and survival.needs_death_save(state['actors'][actor_id]): state['pending_turn_hooks'].append(actor_id)


def new_state(pack, spatial, actors, controllers, provider, *, combat_id, request_id, initial_resource_import=None):
    from .actors import validate
    from .integrity import validate_state
    scope = spatial["scope"]
    need(set(actors) == set(controllers), "COMMON_ACTOR", "Every actor needs an explicit controller")
    for a in actors.values(): validate(a, pack)
    state = make("CommonCombatState", format_version=RUNTIME_VERSION, execution_profile=EXECUTION_PROFILE,
        scope=scope, rules=pack.pin, revision=0, spatial=spatial, actors=actors, actor_origins=deepcopy(actors),
        budget_origins=deepcopy({aid: a["projection"] for aid, a in actors.items()}), budget_history=[],
        initial_resource_import=initial_resource_import or {"party": {}, "links": {}, "report": {}}, effects={}, effect_regions={}, region_triggers=[], events=[], random_facts={},
        damage_resolutions=[], action_inputs={}, receipts={}, windows={}, responses={}, frames=[], frame_history={}, cost_contexts={},
        command_records={}, reaction_policies={}, combat={}, clock=make("CommonClockState", scope=scope, rules=pack.pin, elapsed_ms=0,
        round_duration_ms=6000, slices=[]), pending_turn_hooks=[], narrative_generation_id=None, presentations=[], round_first_seq=1, recovery_status="ready")
    for aid in actors:
        effects._refresh_conditions(state, aid)
    root = identity("common.start", [scope, combat_id])
    from .world_import import install as install_world_sources
    install_world_sources(state, root, request_id, pack)
    from .world_passives import install_contact,initiative_spec,initiative_value
    install_contact(state,root,request_id,pack)
    participants = []
    for aid in actors:
        controller = controllers[aid]
        closed(controller, {"controller", "faction_id"}, "COMMON_CONTROLLER")
        need(controller["controller"] in ("player", "autonomous_player", "hostile_ai"), "COMMON_CONTROLLER", "Unknown actor control seat")
        frame = {"root_action_id": root, "action_id": root, "intent": {"request_id": request_id, "actor_id": aid}}
        spec=initiative_spec(actors[aid],state['initial_resource_import']['report'].get('contact_source'))
        result, ref = roll(state, None, frame, "initiative." + aid, spec, provider, phase="initiative")
        participants.append({"entity_id": aid, "initiative_roll_ref": ref, "initiative_total": initiative_value(result) + actors[aid]["body"]["initiative_modifier"], **deepcopy(controller)})
    participants.sort(key=lambda p: (-p["initiative_total"], p["entity_id"]))
    state["combat"] = make("CommonTurnState", scope=scope, rules=pack.pin, combat_id=combat_id, round=1, phase="active_turn", participants=participants,
        shared_groups=[{"group_id": identity("common.group", [combat_id, p["entity_id"]]), "member_ids": [p["entity_id"]]} for p in participants],
        active_group_id=None, selected_actor_id=None, selection_authority=None, budgets=[], pending_root_action_id=None, round_read_gate=read_gate())
    emit(state, root, request_id, {"type": "combat_started", "combat_id": combat_id, "participant_ids": [p["entity_id"] for p in participants]})
    _start(state, participants[0]["entity_id"], pack, root, request_id, provider)
    sync(state)
    validate_state(state, pack)
    return state


def end_turn(state, receipt, frame, pack, provider):
    aid, c = frame["intent"]["actor_id"], state["combat"]
    from .harpy import end_turn as harpy_end
    harpy_end(state,receipt,frame,aid,provider,pack)
    effects.turn_end(state, receipt, frame, aid, provider, pack=pack)
    token = state["actors"][aid]["projection"]["budget"]["turn_token"]
    event = emit(state, receipt["action_id"], frame["intent"]["request_id"], {"type": "turn_ended", "actor_id": aid,
        "turn_token": token, "round": c["round"]}, receipt=receipt, phase="turn_end")
    budget.turn(state, pack, aid, operation="turn_end", event_id=event["event_id"])
    order = [p["entity_id"] for p in c["participants"]]
    index = order.index(aid) + 1
    if index < len(order):
        _start(state, order[index], pack, receipt["action_id"], frame["intent"]["request_id"], provider, receipt)
        return
    state["clock"]["elapsed_ms"] += state["clock"]["round_duration_ms"]
    state["clock"]["slices"].append({"round": c["round"], "delta_ms": state["clock"]["round_duration_ms"], "event_id": event["event_id"]})
    effects.expire_clock(state, receipt, frame)
    _open_read(state, receipt["action_id"], frame["intent"]["request_id"], receipt=receipt)


def control(state, pack, command, *, authority="player", provider=None):
    from .integrity import validate_state
    validate_state(state, pack)
    closed(command, {"request_id", "scope", "expected_revision", "operation", "data"}, "CONTROL_SHAPE")
    need(exact(command["scope"], state["scope"]) and command["expected_revision"] == state["revision"], "STALE_REVISION", "Actual current control scope/revision required")
    need(state["combat"]["pending_root_action_id"] is None, "PENDING_ROOT", "Only the offered response can mutate a pending root")
    op, data, rid = command["operation"], command["data"], command["request_id"]
    old = state["command_records"].get(rid)
    if old is not None:
        need(old["fingerprint"] == fingerprint(command), "REQUEST_REUSE", "Control request changed")
        return {"state": deepcopy(state), "events": [], "receipt": None, "transaction": None, "replayed": True}
    after = deepcopy(state); after["revision"] += 1
    c = after["combat"]
    root = identity("common.control", [state["scope"], rid])
    if op == "reaction_policy":
        closed(data, {"actor_id", "definition_id", "policy", "auto_policy_rule_id"}, "CONTROL_DATA")
        seat = next((p["controller"] for p in c["participants"] if p["entity_id"] == data["actor_id"]), None)
        need(seat is not None and (authority == "engine" or seat == "player"), "AUTONOMOUS_SEAT", "Only owning controller may change policy")
        need(data["definition_id"] == "action.opportunity" and data["policy"] in ("ask", "off") and data["auto_policy_rule_id"] is None,
             "MISSING_RESOLVER", "This profile only has explicit ask/off opportunity policy")
        after["reaction_policies"].setdefault(data["actor_id"], {})[data["definition_id"]] = data["policy"]
        emit(after, root, rid, {"type": "reaction_policy_changed", "actor_id": data["actor_id"], "definition_id": data["definition_id"], "policy": data["policy"]})
    elif op == "end_combat":
        closed(data, {"reason"}, "CONTROL_DATA")
        need(authority == "engine" and data["reason"] in ("victory", "defeat", "escape", "peace", "manual") and c["phase"] != "ended", "COMBAT_ENDED", "Trusted unique combat settlement required")
        need(not after['pending_turn_hooks'], 'PENDING_TURN_HOOK', 'Settle the actual personal start root before terminal transfer')
        c.update(phase="ended", selected_actor_id=None, active_group_id=None, selection_authority=None)
        emit(after, root, rid, {"type": "combat_ended", "reason": data["reason"]})
        from .rule_effects import end as end_effect
        carrier = {'root_action_id': root, 'intent': {'request_id': rid}}
        for effect in list(after['effects'].values()):
            if effect['status'] == 'active' and (effect.get('concentration_owner_id') is not None or effect.get('recipe_key') in ('hidden', 'disengage')):
                end_effect(after, None, carrier, effect['effect_id'], 'combat_ended')
        _open_read(after, root, rid, terminal=True)
    else:
        need(op in ("narrative_ready", "narrative_failed", "retry_narrative", "choose_log_only", "ack_round")
             and c["phase"] in ("awaiting_round_read", "ended") and c["round_read_gate"]["status"] == "awaiting",
             "ROUND_READ_REQUIRED", "Exact settled round read gate required")
        gate = c["round_read_gate"]
        base = {"combat_id", "round", "event_range"}
        extra = {"generation_id", "event_id"} if op in ("narrative_ready", "narrative_failed") else set()
        closed(data, base | extra, "CONTROL_DATA")
        need(data["combat_id"] == c["combat_id"] and data["round"] == c["round"] and exact(data["event_range"], gate["settled_event_range"]), "READ_RANGE_MISMATCH", "Original settled event range required")
        if op in ("narrative_ready", "narrative_failed"):
            need(authority == "engine" and data["generation_id"] == after["narrative_generation_id"] and gate["presentation"] == "generating"
                 and type(data["event_id"]) is str and data["event_id"], "NARRATIVE_AUTHORITY", "Only currently bound trusted generation may report")
            gate.update(presentation=op, narrative_event_id=data["event_id"] if op == "narrative_ready" else None,
                        narrative_failure_event_id=data["event_id"] if op == "narrative_failed" else None)
            emit(after, root, rid, {"type": "round_read_choice", "operation": op, "completed_round": c["round"], "narrative_event_id": data["event_id"]})
        elif op == "retry_narrative":
            need(gate["presentation"] == "narrative_failed", "NARRATIVE_PHASE", "Explicit retry only after recorded failure")
            gate.update(presentation="generating", narrative_failure_event_id=None)
            after["narrative_generation_id"] = identity("common.narrative", [c["combat_id"], c["round"], rid])
            emit(after, root, rid, {"type": "round_read_choice", "operation": op, "completed_round": c["round"], "narrative_event_id": None})
        elif op == "choose_log_only":
            need(gate["presentation"] == "narrative_failed", "NARRATIVE_PHASE", "Explicit log-only choice follows a failure")
            gate.update(presentation="combat_log_selected", log_only_choice_request_id=rid)
            emit(after, root, rid, {"type": "round_read_choice", "operation": op, "completed_round": c["round"], "narrative_event_id": None})
        else:
            need(gate["presentation"] in ("narrative_ready", "combat_log_selected"), "READ_NOT_PRESENTED", "Missing/generating narrative cannot auto-ack")
            gate.update(status="acknowledged", ack_request_id=rid)
            emit(after, root, rid, {"type": "round_read_acknowledged", "completed_round": c["round"]})
            if c["phase"] != "ended":
                c.update(round=c["round"] + 1, phase="active_turn")
                after["round_first_seq"] = len(after["events"]) + 1
                _start(after, c["participants"][0]["entity_id"], pack, root, rid, provider)
        after["presentations"].append({"request_id": rid, "scope": deepcopy(command["scope"]), "operation": op, "data": deepcopy(data)})
    after["command_records"][rid] = {"kind": "control", "fingerprint": fingerprint(command), "action_id": None, "command": deepcopy(command), "input": deepcopy(command)}
    return finish_proposal(state, after, pack, rid, None, len(state["events"]))
