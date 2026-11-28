"""Personal turns, shared selection and an explicit round-reading barrier."""
from copy import deepcopy

from service.combat_rules import CONTRACT_VERSION
from service.combat_rules.bp_b import resources as bp
from service.combat_rules.validator import fingerprint, validate_document

from .actors import start_actor_turn
from .common import require, identity, shared
from .effects import expire_boundary, expire_game_time, end_effect
from .state import emit, sync_combat, state_issues
from .randomness import outcome


def read_gate():
    return {"status": "not_required", "completed_round": 0, "narrative_event_id": None, "ack_request_id": None,
            "presentation": "none", "settled_event_range": None, "narrative_failure_event_id": None, "log_only_choice_request_id": None}


def new_state(pack, scene, actors, controllers, provider, *, combat_id, surprised=(), isolated=False, ordinary_door_ids=(), persistent=None):
    """Trusted engine/source factory, not an HTTP body or client state import."""
    shared(scene, pack)
    require(set(actors) == set(controllers) == {e["entity_id"] for e in scene["entities"]}, "PARTICIPANT_SCENE", "Every scene participant needs a real actor source/controller")
    scope = scene["scope"]
    for actor_id, actor in actors.items():
        bp.check_projection(actor["projection"], pack)
        require(actor["projection"]["scope"] == scope and actor["projection"]["combat_id"] == combat_id,
                "ACTOR_SCOPE", "Factory actor ledger belongs to a different combat/scope")
        template = actor["body"]["physical_template"]
        require(isolated, "PHYSICAL_ADAPTER_REQUIRED", "Production body templates have no approved installation yet; a string flag cannot grant production status")
    root_id, request_id = identity("combat.start", [scope, combat_id]), identity("request.start", [scope, combat_id])
    state = {"format_version": "1.0.0", "scope": deepcopy(scope), "rules": pack.pin, "revision": 0, "scene": deepcopy(scene),
             "actors": deepcopy(actors), "effects": {}, "events": [], "random_facts": {}, "damage_resolutions": [], "action_inputs": {}, "receipts": {}, "windows": {}, "responses": {},
             "frames": [], "frame_history": {}, "cost_contexts": {}, "hook_records": [], "trigger_ledger": [], "command_records": {}, "reaction_policies": {},
             "observed_threats": {}, "ordinary_door_ids": list(ordinary_door_ids), "pending_turn_hooks": [], "narrative_generation_id": None,
             "settlement_records": [], "presentations": [], "round_first_seq": 1, "recovery_status": "ready", "usage": "isolated" if isolated else "production",
             "weapon_usage": {},
             "clock": {"kind": "ClockState", "contract_version": CONTRACT_VERSION, "scope": deepcopy(scope), "rules": pack.pin,
                       "elapsed_ms": 0, "round_duration_ms": 6000, "slices": []}}
    if persistent is not None:
        require(persistent["combat"]["phase"] == "ended" and persistent["scope"] == scope and persistent["rules"] == pack.pin,
                "COMBAT_REENTRY", "Same authoritative world/scope/content and a settled old combat required")
        for key in ("effects", "events", "random_facts", "damage_resolutions", "action_inputs", "receipts", "windows", "responses", "frame_history", "cost_contexts", "hook_records", "trigger_ledger", "command_records", "reaction_policies", "observed_threats", "clock", "settlement_records", "presentations"):
            state[key] = deepcopy(persistent[key])
        state["revision"] = persistent["revision"] + 1
        state["round_first_seq"] = len(state["events"]) + 1
    participants = []
    for actor_id in actors:
        require(controllers[actor_id]["controller"] in ("player", "autonomous_player", "hostile_ai"), "CONTROLLER", "Unknown controller seat")
        result = outcome(provider, {"method": "dice", "notations": ["1d4"]})
        total = result["total"] + actors[actor_id]["body"]["initiative_modifier"]
        rid = identity("initiative", [scope, combat_id, actor_id])
        event = emit(state, root_id, request_id, {"type": "roll_recorded", "roll_ref": rid, "action_id": root_id, "method": "dice",
            "phase": "ability_check", "result": result, "result_fingerprint": fingerprint(result), "producer": "engine.dice"})
        state["random_facts"][rid] = {"spec": {"method": "dice", "notations": ["1d4"]}, "outcome": result, "event_id": event["event_id"]}
        participants.append({"entity_id": actor_id, "initiative_roll_ref": rid, "initiative_total": total, **deepcopy(controllers[actor_id])})
    participants.sort(key=lambda p: (-p["initiative_total"], p["entity_id"]))
    groups = []
    for p in participants:
        if groups and p["controller"] == "player" and all(controllers[x]["controller"] == "player" and controllers[x]["faction_id"] == p["faction_id"] for x in groups[-1]["member_ids"]):
            groups[-1]["member_ids"].append(p["entity_id"])
        else: groups.append({"group_id": identity("group", [combat_id, p["entity_id"]]), "member_ids": [p["entity_id"]]})
    state["combat"] = {"kind": "CombatState", "contract_version": CONTRACT_VERSION, "scope": deepcopy(scope), "combat_id": combat_id,
        "rules": pack.pin, "round": 1, "phase": "active_turn", "participants": participants, "shared_groups": groups,
        "active_group_id": None, "selected_actor_id": None, "selection_authority": None, "budgets": [], "pending_root_action_id": None, "round_read_gate": read_gate()}
    start = emit(state, root_id, request_id, {"type": "combat_started", "combat_id": combat_id, "participant_ids": [p["entity_id"] for p in participants]})
    emit(state, root_id, request_id, {"type": "initiative_set", "combat_id": combat_id,
        "order": [{"entity_id": p["entity_id"], "roll_ref": p["initiative_roll_ref"], "total": p["initiative_total"]} for p in participants]})
    state["scheduler"] = {"combat_start_event_id": start["event_id"], "surprised": list(surprised), "queue": [], "index": 0}
    _queue(state)
    _start_group(state, pack, root_id, request_id, queue_hooks=persistent is not None)
    sync_combat(state)
    require(not state_issues(state, pack), "INITIAL_STATE", "Generated combat state failed shared validation")
    return state


def _queue(state):
    c = state["combat"]
    by_id = {p["entity_id"]: p for p in c["participants"]}
    queue = [{"group_id": g["group_id"], "member_ids": list(g["member_ids"]), "initiative": max(by_id[x]["initiative_total"] for x in g["member_ids"]), "extra": False} for g in c["shared_groups"]]
    if c["round"] == 1:
        for actor_id, actor in state["actors"].items():
            if "thief.reflexes" in actor["projection"]["capabilities"] and actor_id not in state["scheduler"]["surprised"]:
                group = next(g for g in c["shared_groups"] if actor_id in g["member_ids"])
                queue.append({"group_id": group["group_id"], "member_ids": [actor_id], "initiative": by_id[actor_id]["initiative_total"] - 10, "extra": True})
    queue.sort(key=lambda q: (-q["initiative"], q["member_ids"]))
    state["scheduler"].update(queue=queue, index=0)


def _start_group(state, pack, root_id, request_id, *, receipt=None, frame=None, queue_hooks=True):
    entry = state["scheduler"]["queue"][state["scheduler"]["index"]]
    c = state["combat"]
    for actor_id in entry["member_ids"]:
        actor = state["actors"][actor_id]
        token = identity("turn", [c["combat_id"], c["round"], actor_id, entry["extra"]])
        hook = identity("turn.start", [token])
        extra = None
        if entry["extra"]:
            normal = next(p["initiative_total"] for p in c["participants"] if p["entity_id"] == actor_id)
            extra = bp.authorize_thief_reflexes(actor["projection"], actor["source"]["profile"], pack,
                authorization_id=identity("extra", [c["combat_id"], actor_id]), combat_start_event_id=state["scheduler"]["combat_start_event_id"],
                surprised=False, normal_initiative_total=normal)
        state["actors"][actor_id] = start_actor_turn(actor, pack, turn_token=token, round_number=c["round"], hook_event_id=hook, extra_turn_authorization=extra)
        if queue_hooks: state["pending_turn_hooks"].append(actor_id)
        emit(state, root_id, request_id, {"type": "turn_started", "actor_id": actor_id, "turn_token": token, "round": c["round"], "hook_event_id": hook}, receipt=receipt, phase="effect_apply" if receipt else None, event_id=hook)
    selected = entry["member_ids"][0]
    controller = next(p["controller"] for p in c["participants"] if p["entity_id"] == selected)
    c.update(active_group_id=entry["group_id"], selected_actor_id=selected, selection_authority="player" if controller == "player" else "engine")


def end_personal_turn(state, pack, receipt, frame):
    actor_id = frame["intent"]["actor_id"]
    actor = state["actors"][actor_id]
    hook = identity("turn.end", actor["projection"]["budget"]["turn_token"])
    actor["projection"] = bp.end_turn(actor["projection"], pack, hook_event_id=hook)
    emit(state, receipt["action_id"], frame["intent"]["request_id"], {"type": "turn_ended", "actor_id": actor_id,
        "turn_token": actor["projection"]["budget"]["turn_token"], "round": state["combat"]["round"], "hook_event_id": hook}, receipt=receipt, phase="effect_apply", event_id=hook)
    expire_boundary(state, receipt, frame, actor_id, "end")
    entry = state["scheduler"]["queue"][state["scheduler"]["index"]]
    active = [x for x in entry["member_ids"] if state["actors"][x]["projection"]["budget"]["phase"] == "active"]
    if active:
        selected = active[0]
        c = next(p["controller"] for p in state["combat"]["participants"] if p["entity_id"] == selected)
        state["combat"].update(selected_actor_id=selected, selection_authority="player" if c == "player" else "engine")
        return
    state["scheduler"]["index"] += 1
    if state["scheduler"]["index"] < len(state["scheduler"]["queue"]):
        _start_group(state, pack, receipt["action_id"], frame["intent"]["request_id"], receipt=receipt, frame=frame)
        return
    c = state["combat"]
    slice_ = {"slice_id": identity("clock", [c["combat_id"], c["round"]]), "reason": "combat_round", "duration_ms": 6000,
              "combat_id": c["combat_id"], "round": c["round"], "event_id": identity("clock.event", [c["combat_id"], c["round"]])}
    if not any(s["slice_id"] == slice_["slice_id"] for s in state["clock"]["slices"]):
        state["clock"]["slices"].append(slice_)
        state["clock"]["elapsed_ms"] += 6000
        emit(state, receipt["action_id"], frame["intent"]["request_id"], {"type": "clock_advanced", "slice": slice_}, receipt=receipt, phase="effect_apply", event_id=slice_["event_id"])
    expire_game_time(state, receipt, frame)
    gate = {**read_gate(), "status": "awaiting", "completed_round": c["round"], "presentation": "generating",
            "settled_event_range": {"first_seq": state["round_first_seq"], "last_seq": len(state["events"]) + 2}}
    c.update(phase="awaiting_round_read", active_group_id=None, selected_actor_id=None, selection_authority=None, round_read_gate=gate)
    state["narrative_generation_id"] = identity("narrative.generation", [c["combat_id"], c["round"], gate["settled_event_range"], 0])
    emit(state, receipt["action_id"], frame["intent"]["request_id"], {"type": "round_read_opened", "combat_id": c["combat_id"], "gate": gate}, receipt=receipt, phase="effect_apply")


def _control(state, pack, command):
    require(set(command) == {"request_id", "scope", "expected_revision", "operation", "data"}, "CONTROL_SHAPE", "Closed runtime control command required")
    require(command["scope"] == state["scope"], "SCOPE_MISMATCH", "Control belongs to another game/branch/scene")
    old = state["command_records"].get(command["request_id"])
    if old is not None:
        require(old["fingerprint"] == fingerprint(command), "REQUEST_REUSE", "Same request ID changed payload")
        return None, {"state": deepcopy(state), "events": [], "replayed": True, "result": deepcopy(old["result"])}
    require(command["expected_revision"] == state["revision"], "STALE_REVISION", "Control used an outdated state revision")
    require(state["combat"]["pending_root_action_id"] is None, "PENDING_ROOT", "Only the current offered response may mutate during a pending action")
    after = deepcopy(state)
    after["revision"] += 1
    return after, None


def control(state, pack, command, *, authority="player"):
    require(state["rules"] == pack.pin and state["recovery_status"] == "ready", "VERSION_MISMATCH", "Exact active content/recovery state required")
    after, replay = _control(state, pack, command)
    if replay is not None: return replay
    c, op, data = after["combat"], command["operation"], command["data"]
    root_id = identity("control", [command["scope"], command["request_id"]])
    req = command["request_id"]
    # Internal event sink for non-action lifecycle facts; it is never exposed as
    # an ActionReceipt or used to bypass a reaction/paid action.
    sink = {"action_id": root_id, "event_range": {"first_seq": len(after["events"])+1, "last_seq": len(after["events"])+1}, "executed_phases": []}
    frame = {"action_id": root_id, "intent": {"request_id": req}}
    if op == "select_actor":
        require(set(data) == {"actor_id", "authority"} and data["authority"] in ("player", "engine"), "CONTROL_DATA", "Explicit seat selection required")
        require(data["authority"] == authority, "AUTONOMOUS_SEAT", "Client data cannot grant engine selection authority")
        after["combat"] = bp.select_actor(c, data["actor_id"], installed_content=pack.installation, selection_authority=data["authority"])
    elif op == "reaction_policy":
        require(set(data) == {"actor_id", "definition_id", "policy", "auto_policy_rule_id"}, "CONTROL_DATA", "Closed per-ability reaction policy required")
        actor_id = data["actor_id"]
        seat = next((p["controller"] for p in c["participants"] if p["entity_id"] == actor_id), None)
        require(seat is not None and (authority == "engine" or seat == "player"), "AUTONOMOUS_SEAT", "Only the owning seat may set a reaction policy")
        d = pack.definition(data["definition_id"]); pack.operation(data["definition_id"])
        require("reaction" in d["timing"] and data["policy"] in ("ask", "off", "auto"), "REACTION_POLICY", "Only an installed reaction ability has this policy")
        rule = data["auto_policy_rule_id"]
        require((data["policy"] != "auto" and rule is None) or (data["policy"] == "auto" and rule in
                ("runtime.auto.eligible.v1", "runtime.auto.positive_damage.v1", "runtime.auto.prevent_hit.v1")), "REACTION_POLICY", "Automatic behavior needs an installed closed predicate")
        require(rule != "runtime.auto.prevent_hit.v1" or pack.operation(data["definition_id"]) == "shield", "REACTION_POLICY", "Prevent-hit is the installed AC Shield predicate")
        require(rule != "runtime.auto.positive_damage.v1" or pack.operation(data["definition_id"]) in ("uncanny_dodge", "cutting_words"), "REACTION_POLICY", "Positive-damage is restricted to installed damage reducers")
        after["reaction_policies"].setdefault(actor_id, {})[data["definition_id"]] = {"policy": data["policy"], "auto_policy_rule_id": rule}
    elif op in ("narrative_ready", "narrative_failed", "retry_narrative", "choose_log_only", "ack_round"):
        require(c["phase"] == "awaiting_round_read", "ROUND_READ_REQUIRED", "No matching completed-round read gate")
        g = c["round_read_gate"]
        require(data.get("combat_id") == c["combat_id"] and data.get("round") == c["round"] and data.get("event_range") == g["settled_event_range"],
                "READ_RANGE_MISMATCH", "Presentation/ack must bind the exact combat/round/event range")
        if op == "narrative_ready":
            require(authority == "engine" and data.get("generation_id") == after["narrative_generation_id"], "NARRATIVE_AUTHORITY", "Only the currently bound generation service can supply narrative facts")
            require(g["presentation"] == "generating" and isinstance(data.get("event_id"), str), "NARRATIVE_PHASE", "Only the currently generating range may accept its trusted narrative event")
            g.update(presentation="narrative_ready", narrative_event_id=data["event_id"], narrative_failure_event_id=None)
        elif op == "narrative_failed":
            require(authority == "engine" and data.get("generation_id") == after["narrative_generation_id"], "NARRATIVE_AUTHORITY", "Only the currently bound generation service can report failure")
            require(g["presentation"] == "generating" and isinstance(data.get("event_id"), str), "NARRATIVE_PHASE", "Only current generation can fail")
            g.update(presentation="narrative_failed", narrative_failure_event_id=data["event_id"], narrative_event_id=None)
        elif op == "retry_narrative":
            require(g["presentation"] == "narrative_failed", "NARRATIVE_PHASE", "Retry only the same failed settled range")
            g.update(presentation="generating", narrative_failure_event_id=None)
            after["narrative_generation_id"] = identity("narrative.generation", [c["combat_id"], c["round"], req])
        elif op == "choose_log_only":
            require(g["presentation"] == "narrative_failed", "NARRATIVE_PHASE", "Log-only requires an explicit choice after failure")
            g.update(presentation="combat_log_selected", log_only_choice_request_id=req)
        else:
            require(g["presentation"] in ("narrative_ready", "combat_log_selected"), "READ_NOT_PRESENTED", "No automatic ack for missing/failed/generating narrative")
            g.update(status="acknowledged", ack_request_id=req)
            emit(after, root_id, req, {"type": "round_read_acknowledged", "combat_id": c["combat_id"], "gate": deepcopy(g)})
            c["round"] += 1
            c["phase"] = "active_turn"
            after["round_first_seq"] = len(after["events"]) + 1
            for actor_id, actor in after["actors"].items():
                b = actor["projection"]["budget"]
                b.update(round=c["round"], phase="not_started", turn_token=identity("turn", [c["combat_id"], c["round"], actor_id, False]),
                         start_hook_event_id=None, end_hook_event_id=None, attack_sequences=[], limits=[])
            _queue(after)
            _start_group(after, pack, root_id, req)
        after["presentations"].append({"request_id": req, "scope": deepcopy(command["scope"]), "operation": op, "data": deepcopy(data)})
    elif op == "end_combat":
        require(authority == "engine" and set(data) == {"reason"} and data["reason"] in ("victory", "defeat", "escape", "peace", "manual"), "CONTROL_DATA", "Only the trusted combat outcome may end this session")
        require(c["phase"] != "ended", "COMBAT_ENDED", "A different request cannot settle this combat twice")
        for actor_id, actor in after["actors"].items():
            if actor["projection"]["budget"]["phase"] == "active":
                token = actor["projection"]["budget"]["turn_token"]
                hook = identity("turn.end", token)
                actor["projection"] = bp.end_turn(actor["projection"], pack, hook_event_id=hook)
                emit(after, root_id, req, {"type": "turn_ended", "actor_id": actor_id, "turn_token": token, "round": c["round"], "hook_event_id": hook}, event_id=hook)
                expire_boundary(after, sink, frame, actor_id, "end")
            elif actor["projection"]["budget"]["phase"] == "not_started":
                # A never-started turn still needs a closed, valid turn ledger:
                # use explicit combat-stop boundary identities, not personal
                # start/end hooks that never happened.
                b = actor["projection"]["budget"]
                b.update(phase="ended", start_hook_event_id=identity("combat.stop.start", [c["combat_id"], actor_id]),
                         end_hook_event_id=identity("combat.stop", [c["combat_id"], actor_id]))
                for g in b["grants"]:
                    if g["expires_at_turn_end"]: g["remaining"] = 0
        slice_id = identity("clock", [c["combat_id"], c["round"]])
        if not any(s["slice_id"] == slice_id for s in after["clock"]["slices"]):
            slice_ = {"slice_id": slice_id, "reason": "combat_partial", "duration_ms": 6000, "combat_id": c["combat_id"], "round": c["round"], "event_id": identity("clock.event", [c["combat_id"], c["round"]])}
            after["clock"]["slices"].append(slice_); after["clock"]["elapsed_ms"] += 6000
            emit(after, root_id, req, {"type": "clock_advanced", "slice": slice_}, event_id=slice_["event_id"])
        expire_game_time(after, sink, frame)
        ended = []
        for eid, e in list(after["effects"].items()):
            if e["lifetime"]["ended"] is None and e["lifetime"]["concentration_owner_id"] is not None:
                end_effect(after, sink, frame, eid, "combat_end"); ended.append(eid)
        c.update(phase="ended", pending_root_action_id=None, selected_actor_id=None, active_group_id=None, selection_authority=None)
        after["pending_turn_hooks"] = []
        emit(after, root_id, req, {"type": "combat_ended", "combat_id": c["combat_id"], "reason": data["reason"], "ended_effect_ids": ended})
    elif op in ("advance_time", "rest"):
        require(authority == "engine" and c["phase"] == "ended", "CONTROL_DATA", "Only the trusted exploration scheduler may advance explicit game time/rest")
        require(type(data.get("duration_ms")) is int and 0 < data["duration_ms"] <= 31*86400000, "CONTROL_DATA", "Explicit bounded game-time duration required; waiting is never time advancement")
        reason = data.get("reason") if op == "advance_time" else data.get("rest_type")
        require(reason in (("action", "travel") if op == "advance_time" else ("short_rest", "long_rest")), "CONTROL_DATA", "Explicit supported time source required")
        require(set(data) == {"duration_ms", "reason" if op == "advance_time" else "rest_type"}, "CONTROL_DATA", "Closed time/rest input required")
        slice_ = {"slice_id": identity("clock", [after["scope"], req]), "reason": reason, "duration_ms": data["duration_ms"], "combat_id": None, "round": None, "event_id": identity("clock.event", [after["scope"], req])}
        after["clock"]["slices"].append(slice_); after["clock"]["elapsed_ms"] += data["duration_ms"]
        emit(after, root_id, req, {"type": "clock_advanced", "slice": slice_}, event_id=slice_["event_id"])
        expire_game_time(after, sink, frame)
        if op == "rest":
            for actor_id, actor in after["actors"].items():
                old = {g["grant_id"]: g["remaining"] for g in actor["projection"]["budget"]["grants"]}
                actor["projection"] = bp.refresh_rest(actor["projection"], pack, rest_type=reason, request_id=req)
                for g in actor["projection"]["budget"]["grants"]:
                    if g["remaining"] != old[g["grant_id"]]: emit(after, root_id, req, {"type": "resource_granted", "actor_id": actor_id, "grant": g, "rule_ref": "runtime.rest.v1"})
    else: require(False, "CONTROL_OPERATION", "Unknown control operation")
    if len(after["events"]) == len(state["events"]): emit(after, root_id, req, {"type": "phase_completed", "phase": "effect_apply"})
    sync_combat(after)
    issues = state_issues(after, pack)
    require(not issues, "CONTROL_CONTRACT", "Control result violates the shared lifecycle: "
            + "; ".join(i.code + ":" + i.path for i in issues[:10]))
    result = {"operation": op, "revision": after["revision"], "round": c["round"], "gate": deepcopy(c["round_read_gate"])}
    after["command_records"][req] = {"fingerprint": fingerprint(command), "result": result}
    return {"state": after, "events": deepcopy(after["events"][len(state["events"]):]), "replayed": False, "result": result,
            "stage": "isolated_control_proposal_not_saved", "pending_turn_hooks": list(after["pending_turn_hooks"])}


def enter_again(state, pack, provider, *, combat_id, controllers, surprised=(), authority="player"):
    """New scheduler identity over the same persistent world, never create_actor."""
    require(authority == "engine" and state["combat"]["phase"] == "ended" and state["combat"]["pending_root_action_id"] is None, "COMBAT_REENTRY", "A trusted settled combat transition is required")
    require(combat_id != state["combat"]["combat_id"] and not any(e["payload"].get("combat_id") == combat_id for e in state["events"] if e["payload"]["type"] == "combat_started"), "COMBAT_REENTRY", "Each scheduler session has a fresh persistent identity")
    actors = deepcopy(state["actors"])
    for actor_id, actor in actors.items():
        actor["projection"] = bp.enter_combat(actor["projection"], pack, combat_id=combat_id, turn_token=identity("turn", [combat_id, 1, actor_id, False]))
    after = new_state(pack, state["scene"], actors, controllers, provider, combat_id=combat_id, surprised=surprised,
        isolated=state["usage"] == "isolated", ordinary_door_ids=state["ordinary_door_ids"], persistent=state)
    return {"state": after, "events": deepcopy(after["events"][len(state["events"]):]), "replayed": False,
            "stage": "isolated_combat_transition_not_saved", "pending_turn_hooks": list(after["pending_turn_hooks"])}
