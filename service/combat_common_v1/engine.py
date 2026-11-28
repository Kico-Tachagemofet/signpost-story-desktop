"""One shared move/attack/reaction executor; spaces only provide facts/progress."""
from copy import deepcopy

from service.combat_rules.validator import fingerprint
from service.combat_rules.costs import bound_costs, _eligible
from .contracts import need, exact, closed, uint, document, make, identity, RuntimeRule
from .installation import verified
from . import budget, space, effects
from .actors import weapon
from .state import emit, roll, record_debits, continuation, finish_proposal


def _grant_choices(definition, projection):
    grants = []
    for cost in definition["cost_templates"]:
        if cost["resource_selector"]["type"] != "selected_grant": continue
        index = cost["resource_selector"]["choice_index"]
        need(index == len(grants), "COMMON_QUOTE", "Installed source choices must be contiguous")
        selected = next((g for g in projection["budget"]["grants"] if g["kind"] == cost["kind"]
                         and g["remaining"] >= cost["amount"] and _eligible(g, definition)), None)
        need(selected is not None, "INSUFFICIENT_RESOURCE", "No eligible source grant remains")
        grants.append(selected["grant_id"])
    return grants


def make_intent(state, pack, command, request_id, *, actor_id=None):
    need(type(command) is dict, "COMMAND_SHAPE", "Action command required")
    closed(command, set(command) & {"action", "actor_id", "target_id", "direction", "displacement_u", "weapon_instance_id", "expected_revision"}, "COMMAND_SHAPE")
    action = command.get("action")
    need(action in ("move", "attack", "end_turn"), "MISSING_RESOLVER", "This common profile has no executor for that action")
    aid = actor_id or command.get("actor_id") or state["combat"]["selected_actor_id"]
    need(aid in state["actors"], "INVALID_TARGET", "Actor is not in this combat")
    p = state["actors"][aid]["projection"]
    did = {"move": "action.move", "attack": "action.attack.weapon", "end_turn": "action.end_turn"}[action]
    sequence = None
    if action == "attack" and not any(g["kind"] == "action" and g["remaining"] for g in p["budget"]["grants"]):
        sequence = next((s["sequence_id"] for s in p["budget"]["attack_sequences"] if s["remaining"]), None)
        if sequence is not None: did = "action.strike.weapon"
    d = pack.definition(did)
    grants = _grant_choices(d, p)
    target = {"type": "self"} if action == "end_turn" else {"type": "entities", "entity_ids": [command.get("target_id")]}
    chosen = command.get("weapon_instance_id")
    if action == "attack" and chosen is None:
        chosen = next((w["instance_id"] for w in state["actors"][aid]["body"]["equipment"] if w["equipped"]), None)
    move = {"direction": command.get("direction"), "displacement_u": command.get("displacement_u"), "destination": None} if action == "move" else None
    return make("CommonActionIntent", request_id=request_id, scope=state["scope"], rules=pack.pin, actor_id=aid,
        turn_token=p["budget"]["turn_token"], expected_revision=command.get("expected_revision", state["revision"]),
        scene_revision=state["spatial"]["revision"], definition_id=did, definition_version=d["definition_version"], target=target,
        choices={"weapon_instance_id": chosen, "item_instance_id": None, "spell_slot": None, "resource_grant_ids": grants, "attack_sequence_id": sequence},
        order={"plan_id": None, "step_index": 0, "previous_action_id": None}, movement=move)


def _check_intent(intent, state, pack):
    document(intent, "CommonActionIntent")
    need(exact(intent["scope"], state["scope"]) and exact(intent["rules"], pack.pin), "VERSION_MISMATCH", "Exact saved scope/content required")
    need(intent["actor_id"] in state["actors"] and uint(intent["expected_revision"]) and intent["expected_revision"] == state["revision"]
         and intent["scene_revision"] == state["spatial"]["revision"], "STALE_REVISION", "Action uses a stale state/space revision")
    closed(intent["choices"], {"weapon_instance_id", "item_instance_id", "spell_slot", "resource_grant_ids", "attack_sequence_id"}, "COMMAND_SHAPE")
    grants = intent["choices"]["resource_grant_ids"]
    need(intent["choices"]["item_instance_id"] is intent["choices"]["spell_slot"] is None, "MISSING_RESOLVER", "Unimplemented item/spell selection")
    need(type(grants) is list and all(type(g) is str for g in grants) and len(grants) == len(set(grants)), "COMMAND_SHAPE", "Exact unique source grant IDs required")
    need(exact(intent["order"], {"plan_id": None, "step_index": 0, "previous_action_id": None}), "MISSING_RESOLVER", "K6 multi-step plans are not this initial executor")
    d = pack.definition(intent["definition_id"])
    need(intent["definition_version"] == d["definition_version"] and intent["turn_token"] == state["actors"][intent["actor_id"]]["projection"]["budget"]["turn_token"], "NOT_YOUR_TURN", "Source definition/personal turn changed")
    return d


def preflight(state, intent, pack, *, authority="player", reaction=False):
    d = _check_intent(intent, state, pack)
    aid, actor, c = intent["actor_id"], state["actors"][intent["actor_id"]], state["combat"]
    op = pack.operation(intent["definition_id"])
    need(state["recovery_status"] == "ready", "NEEDS_RECOVERY", "Uncertain state cannot execute")
    if reaction:
        need(authority == "engine" and op == "opportunity" and "reaction" in d["timing"], "REACTION_TRIGGER_REQUIRED", "Only an actual engine-offered reaction can execute")
    else:
        need(c["pending_root_action_id"] is None and c["phase"] == "active_turn", "PENDING_ROOT", "Finish/read the existing pending root first")
        need(c["selected_actor_id"] == aid and actor["projection"]["budget"]["phase"] == "active", "NOT_YOUR_TURN", "Selected active personal turn required")
        seat = next(p["controller"] for p in c["participants"] if p["entity_id"] == aid)
        need(authority == "engine" or seat == "player", "AUTONOMOUS_SEAT", "Player cannot choose an autonomous actor's actions")
        need("own_turn" in d["timing"] or "attack_sequence" in d["timing"], "REACTION_TRIGGER_REQUIRED", "Reaction needs its offered window")
    need(op == "end_turn" or not effects.incapacitated(actor), "INCAPACITATED", "Current condition prevents action")
    need(not set(actor["body"]["conditions"]) - {"paralyzed", "incapacitated", "unconscious", "stunned", "prone", "blinded", "poisoned"}, "MISSING_RESOLVER", "Source condition needs an implemented common modifier")
    target = intent["target"]
    facts = {}
    if op == "end_turn":
        need(exact(target, {"type": "self"}) and intent["movement"] is None, "INVALID_TARGET", "End turn is a self operation")
        proof = None
    else:
        closed(target, {"type", "entity_ids"}, "INVALID_TARGET")
        need(target["type"] == "entities" and type(target["entity_ids"]) is list and len(target["entity_ids"]) == 1, "INVALID_TARGET", "One source target required")
        tid = target["entity_ids"][0]
        need(tid in state["actors"] and tid != aid and tid in space.observed_ids(state["spatial"], aid, pack), "INVALID_TARGET", "Target must be currently observed")
        need(state["actors"][tid]["body"]["hp"] > 0 and not state["actors"][tid]["body"]["death"]["dead"], "INVALID_TARGET", "Target must be a living active participant")
        if op == "move":
            need("prone" not in actor["body"]["conditions"] and not set(actor["body"]["conditions"]) & {"grappled", "restrained"}, "MISSING_RESOLVER", "Standing/disabled movement needs its actual resolver")
            proof = space.plan(state, aid, tid, intent["request_id"], intent["movement"], pack)
        else:
            need(intent["movement"] is None and op in ("attack", "opportunity"), "MISSING_RESOLVER", "Unsupported operation")
            facts["weapon"] = weapon(actor, intent["choices"]["weapon_instance_id"], pack)
            r = space.range_result(state["spatial"], aid, tid, facts["weapon"]["reach_u"], pack)
            need(r["within_range"] and r["clear"], "OUT_OF_RANGE", "Real known range/effect line cannot reach target")
            proof = None
    context = budget.make_context(state, aid, intent, pack, proof=proof)
    prepared = budget.prepare(pack, actor["projection"], intent, context)
    need(prepared["can_execute_whole_action"], "MISSING_RESOLVER", "Missing execution cannot consume costs")
    return {"operation": op, "context": context, "prepared": prepared, "facts": facts}


def preview(state, intent, pack, *, authority="player"):
    before = fingerprint(state)
    try:
        prepared = preflight(state, intent, pack, authority=authority)
        proof = prepared["context"]["proof"]
        result = make("CommonActionPreview", preview_id=identity("common.preview", intent), intent_fingerprint=fingerprint(intent),
            based_on_revision=state["revision"], identity=prepared["context"]["scene_identity"], definition_id=intent["definition_id"],
            legal=True, costs=prepared["prepared"]["costs"], budget_quote=prepared["prepared"]["quote"],
            legal_target_ids=intent["target"].get("entity_ids", []), legal_object_ids=[], spatial_plan=space.public_plan(proof) if proof else None, area=None,
            known_risks=[{"type": b["type"], "distance_u": b["distance_u"]} for b in proof["boundaries"]] if proof else [],
            missing_choices=[], reasons=[], check_methods=pack.definition(intent["definition_id"])["checks"],
            side_effects={"dice_rolled": 0, "resources_spent": 0, "state_writes": 0})
        return document(result, "CommonActionPreview")
    finally:
        need(fingerprint(state) == before, "PREVIEW_MUTATION", "Preview mutated authority")


def frame(intent, prepared, root_id, *, parent=None, window_id=None):
    action_id = root_id if parent is None else identity("common.child", [root_id, intent["request_id"]])
    return make("CommonActionFrame", frame_id=identity("common.frame", action_id), action_id=action_id, root_action_id=root_id,
        parent_frame_id=parent["frame_id"] if parent else None, parent_window_id=window_id, intent=intent, context=prepared["context"],
        operation=prepared["operation"], facts=prepared["facts"], step="resolve", phase="cost_commit", cursor=None,
        processed_event_ids=[], paid_costs=[], outcome="succeeded", waiting_boundary=None)


def _pay(state, receipt, f, pack):
    need(f["action_id"] not in state["action_inputs"], "ACTION_INPUT_REUSE", "One fixed input per execution frame")
    state["action_inputs"][f["action_id"]] = {k: deepcopy(f[k]) for k in ("frame_id", "action_id", "root_action_id", "parent_frame_id", "parent_window_id", "intent", "context", "operation", "facts")}
    state["frame_history"].setdefault(receipt["action_id"], {"frames": {}})["frames"][f["frame_id"]] = {
        k: deepcopy(f[k]) for k in ("frame_id", "action_id", "root_action_id", "parent_frame_id", "parent_window_id")}
    if f["operation"] != "end_turn":
        result = budget.settle(state, pack, f["intent"]["actor_id"], f["intent"], f["context"], execution_binding={k: f[k] for k in ("root_action_id", "action_id", "frame_id")})
        record_debits(state, receipt, f, result["debits"])
    state["cost_contexts"][fingerprint(f["context"])] = deepcopy(f["context"])
    emit(state, receipt["action_id"], f["intent"]["request_id"], {"type": "phase_completed", "actor_id": f["intent"]["actor_id"], "action_id": f["action_id"], "phase": "cost_commit"}, receipt=receipt, phase="cost_commit")


def _attack(state, receipt, f, pack, provider):
    aid, tid = f["intent"]["actor_id"], f["intent"]["target"]["entity_ids"][0]
    actor, target, w = state["actors"][aid], state["actors"][tid], f["facts"]["weapon"]
    lower = w["disadvantage"] or bool(set(actor["body"]["conditions"]) & {"prone", "poisoned", "blinded"})
    higher = bool(set(target["body"]["conditions"]) & {"prone", "paralyzed", "blinded", "unconscious"})
    selection = "single" if lower == higher else "lower" if lower else "higher"
    result, attack_ref = roll(state, receipt, f, "attack", {"method": "d20", "modifier": w["attack_modifier"], "selection": selection}, provider)
    face = result["faces"][result["kept_index"]]
    hit = face == 20 or face != 1 and result["total"] >= target["body"]["ac"]
    critical = hit and (face == 20 or "paralyzed" in target["body"]["conditions"] and space.range_result(state["spatial"], aid, tid, 5000, pack)["within_range"])
    emit(state, receipt["action_id"], f["intent"]["request_id"], {"type": "attack_resolved", "actor_id": aid,
        "target_id": tid, "hit": hit, "critical": critical, "attack_roll_ref": attack_ref}, receipt=receipt, phase="attack_result")
    if hit:
        effects.damage(state, receipt, f, tid, w, attack_ref, critical=critical, provider=provider)


def _finish_frame(state, receipt, f, pack, *, root=True):
    spent = f["cursor"]["movement_spent_u"] if f["cursor"] is not None else 0
    if f["operation"] != "end_turn":
        result = budget.settle(state, pack, f["intent"]["actor_id"], f["intent"], f["context"], stage="finalize", outcome=f["outcome"], movement_spent_u=spent)
        record_debits(state, receipt, f, result["debits"])
    event = emit(state, receipt["action_id"], f["intent"]["request_id"], {"type": "action_completed", "action_id": f["action_id"], "outcome": f["outcome"]}, receipt=receipt, phase="finalize")
    if f["operation"] == "move":
        state["spatial"] = space.finalize(state["spatial"], f["context"]["proof"], f["outcome"], event["event_id"], pack)
    if root:
        receipt.update(status="completed", continuation_stack=[], pending_window_ids=[],
            outcome={"status": f["outcome"], "reason_rule_id": None if f["outcome"] == "succeeded" else "common.interruption.v1", "final_event_id": event["event_id"]})
        state["frames"] = []
        state["combat"]["pending_root_action_id"] = None
        if state["combat"]["phase"] == "awaiting_reaction": state["combat"]["phase"] = "active_turn"


def _offer(state, receipt, f, boundary, pack):
    aid, responder_id = f["intent"]["actor_id"], boundary["subject_id"]
    responder = state["actors"][responder_id]
    if effects.incapacitated(responder): return False
    wid = identity("common.window", [receipt["action_id"], boundary["event_id"]])
    response_id = identity("common.response", [wid, responder_id, "action.opportunity"])
    selected = next(w["instance_id"] for w in responder["body"]["equipment"] if w["equipped"])
    try:
        grants = _grant_choices(pack.definition("action.opportunity"), responder["projection"])
    except RuntimeRule as exc:
        if exc.code == "INSUFFICIENT_RESOURCE": return False
        raise
    intent = make("CommonActionIntent", request_id=response_id, scope=state["scope"], rules=pack.pin, actor_id=responder_id,
        turn_token=responder["projection"]["budget"]["turn_token"], expected_revision=state["revision"], scene_revision=state["spatial"]["revision"],
        definition_id="action.opportunity", definition_version=pack.definition("action.opportunity")["definition_version"],
        target={"type": "entities", "entity_ids": [aid]}, choices={"weapon_instance_id": selected, "item_instance_id": None,
        "spell_slot": None, "resource_grant_ids": grants, "attack_sequence_id": None}, order={"plan_id": None, "step_index": 0, "previous_action_id": None}, movement=None)
    try:
        prepared = preflight(state, intent, pack, authority="engine", reaction=True)
    except RuntimeRule as exc:
        if exc.code in ("INSUFFICIENT_RESOURCE", "OUT_OF_RANGE", "INVALID_TARGET", "INCAPACITATED", "COST_TURN_ENDED"):
            return False
        raise
    policy = state["reaction_policies"].get(responder_id, {}).get("action.opportunity", "ask")
    if policy == "off": return False
    opened = emit(state, receipt["action_id"], f["intent"]["request_id"], {"type": "reaction_opened", "window_id": wid, "subject_id": responder_id}, receipt=receipt, phase="movement_boundary")
    option = {"option_id": identity("common.option", response_id), "definition_id": "action.opportunity", "policy": policy,
              "action_intent": intent, "context": prepared["context"], "facts": prepared["facts"], "budget_quote": prepared["prepared"]["quote"],
              "costs": prepared["prepared"]["costs"], "uses_reaction_resource": True}
    window = make("CommonReactionWindow", window_id=wid, scope=state["scope"], rules=pack.pin, root_action_id=receipt["action_id"],
        continuation_frame_id=f["frame_id"], trigger={"event_id": boundary["event_id"], "phase": "movement_boundary", "kind": "opportunity", "subject_id": aid},
        responders=[{"entity_id": responder_id, "options": [option]}], status="open", selected_response=None,
        opened_event_id=opened["event_id"], closed_event_id=None)
    state["windows"][wid] = window
    state["frames"] = [deepcopy(f)]
    receipt.update(status="pending", continuation_stack=[continuation(f)], pending_window_ids=[wid])
    state["combat"].update(phase="awaiting_reaction", pending_root_action_id=receipt["action_id"])
    return True


def _move(state, receipt, f, pack, provider):
    aid, proof = f["intent"]["actor_id"], f["context"]["proof"]
    if f["cursor"] is None:
        state["spatial"], f["cursor"] = space.begin(state["spatial"], proof, pack)
    while True:
        if f["waiting_boundary"] is not None:
            emit(state, receipt["action_id"], f["intent"]["request_id"], {"type": "spatial_boundary_consumed", "actor_id": aid,
                 "boundary_event_id": f["waiting_boundary"]["event_id"]}, receipt=receipt, phase="movement_boundary")
            state["spatial"], f["cursor"] = space.consume(state["spatial"], proof, f["waiting_boundary"], pack)
            f["processed_event_ids"].append(f["waiting_boundary"]["event_id"])
            f["waiting_boundary"] = None
        if effects.incapacitated(state["actors"][aid]):
            f["outcome"] = "interrupted"
            _finish_frame(state, receipt, f, pack)
            return
        at, boundary = space.next_stop(proof, f["cursor"])
        state["spatial"], f["cursor"] = space.advance(state["spatial"], proof, at, pack)
        result = budget.settle(state, pack, aid, f["intent"], f["context"], stage="movement_boundary", movement_spent_u=f["cursor"]["movement_spent_u"])
        record_debits(state, receipt, f, result["debits"])
        emit(state, receipt["action_id"], f["intent"]["request_id"], {"type": "movement_segment", "actor_id": aid, "action_id": f["action_id"],
            "plan_fingerprint": proof["plan_fingerprint"], "distance_u": f["cursor"]["distance_u"], "movement_spent_u": f["cursor"]["movement_spent_u"],
            "delta_cost_u": sum(d["amount"] for d in result["debits"] if d["kind"] == "movement"), "spatial_profile": proof["profile_id"],
            "checkpoint_fingerprint": f["cursor"]["checkpoint_fingerprint"]}, receipt=receipt, phase="movement_boundary")
        if boundary is None:
            _finish_frame(state, receipt, f, pack)
            return
        f["waiting_boundary"] = boundary
        f["phase"] = "movement_boundary"
        emit(state, receipt["action_id"], f["intent"]["request_id"], {"type": "spatial_boundary_reached", "actor_id": aid,
             "action_id": f["action_id"], "plan_fingerprint": proof["plan_fingerprint"], "boundary_type": boundary["type"],
             "subject_id": boundary["subject_id"], "distance_u": at}, receipt=receipt, phase="movement_boundary", event_id=boundary["event_id"])
        if _offer(state, receipt, f, boundary, pack): return


def submit(state, intent, pack, provider, *, authority="player"):
    from .integrity import validate_state
    verified(pack, physical=True); validate_state(state, pack)
    previous = next((r for r in state["receipts"].values() if r["intent"]["request_id"] == intent.get("request_id")), None)
    if previous is not None:
        need(exact(previous["intent"], intent), "REQUEST_REUSE", "Same request changed its original intention")
        return {"state": deepcopy(state), "events": [], "receipt": deepcopy(previous), "transaction": None, "replayed": True}
    prepared = preflight(state, intent, pack, authority=authority)
    after = deepcopy(state); after["revision"] += 1
    root = identity("common.action", [state["scope"], intent["request_id"]])
    receipt = make("CommonActionReceipt", action_id=root, intent=intent, request_fingerprint=fingerprint(intent),
        budget_quote=prepared["prepared"]["quote"], status="pending", revision=after["revision"], executed_phases=[], paid_costs=[], roll_refs=[],
        event_range={"first_seq": len(state["events"]) + 1, "last_seq": len(state["events"]) + 1}, continuation_stack=[], pending_window_ids=[],
        spatial_plan=prepared["context"]["proof"], outcome=None)
    after["receipts"][root] = receipt
    f = frame(intent, prepared, root)
    _pay(after, receipt, f, pack)
    if f["operation"] == "move": _move(after, receipt, f, pack, provider)
    elif f["operation"] in ("attack", "opportunity"):
        _attack(after, receipt, f, pack, provider)
        _finish_frame(after, receipt, f, pack)
    else:
        from .lifecycle import end_turn
        end_turn(after, receipt, f, pack, provider)
        _finish_frame(after, receipt, f, pack)
    return finish_proposal(state, after, pack, intent["request_id"], receipt, len(state["events"]))


def respond(state, response, pack, provider, *, authority="player"):
    from .integrity import validate_state
    verified(pack, physical=True); validate_state(state, pack); document(response, "CommonReactionResponse")
    old = state["responses"].get(response["response_id"])
    if old is not None:
        need(exact(old["response"], response), "REQUEST_REUSE", "Original response changed")
        return {"state": deepcopy(state), "events": [], "receipt": deepcopy(state["receipts"][response["root_action_id"]]), "transaction": None, "replayed": True}
    need(response["window_id"] in state["windows"] and response["expected_revision"] == state["revision"], "STALE_REVISION", "Actual current offered window required")
    window = state["windows"][response["window_id"]]
    need(window["status"] == "open" and window["root_action_id"] == response["root_action_id"], "RESPONSE_WINDOW", "Original open root window required")
    offered = next((r for r in window["responders"] if r["entity_id"] == response["responder_id"]), None)
    need(offered is not None, "RESPONSE_RESPONDER", "Actor was not offered this reaction")
    controller = next(p["controller"] for p in state["combat"]["participants"] if p["entity_id"] == response["responder_id"])
    need(authority == "engine" or controller == "player", "AUTONOMOUS_SEAT", "Player cannot answer an autonomous actor's reaction")
    option = next((o for o in offered["options"] if o["option_id"] == response["option_id"]), None)
    if response["decision"] == "accept":
        need(option is not None and option["action_intent"]["request_id"] == response["response_id"], "RESPONSE_OPTION", "Original offered option/response ID required")
        prepared = preflight(state, option["action_intent"], pack, authority="engine", reaction=True)
        need(exact(prepared["context"], option["context"]) and exact(prepared["prepared"]["quote"], option["budget_quote"]), "RESPONSE_OPTION", "Offered context/quote changed")
    else:
        need(response["decision"] == "decline" and response["option_id"] is None and response["response_id"] == identity("common.decline", window["window_id"]), "RESPONSE_OPTION", "Exact decline response required")
        prepared = None
    after = deepcopy(state); after["revision"] += 1
    r = after["receipts"][window["root_action_id"]]
    w = after["windows"][window["window_id"]]
    closed_event = emit(after, r["action_id"], response["response_id"], {"type": "reaction_responded", "window_id": w["window_id"],
        "response_id": response["response_id"], "decision": response["decision"]}, receipt=r, phase="movement_boundary")
    w.update(status="closed", selected_response=deepcopy(response), closed_event_id=closed_event["event_id"])
    parent = after["frames"][0]
    child_id = None
    if prepared is not None:
        child = frame(option["action_intent"], prepared, r["action_id"], parent=parent, window_id=w["window_id"])
        child_id = child["action_id"]
        _pay(after, r, child, pack)
        _attack(after, r, child, pack, provider)
        _finish_frame(after, r, child, pack, root=False)
    after["responses"][response["response_id"]] = make("CommonReactionResponseReceipt", response=response, status="completed", event_id=closed_event["event_id"], child_action_id=child_id)
    r["pending_window_ids"] = []
    after["combat"]["phase"] = "active_turn"
    _move(after, r, parent, pack, provider)
    return finish_proposal(state, after, pack, response["response_id"], r, len(state["events"]))
