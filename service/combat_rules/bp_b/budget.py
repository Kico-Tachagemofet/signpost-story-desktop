"""Pure, recoverable resource ledger transformations; never combat effect results.

prepare_budget is read-only. commit_budget returns a replacement engine-owned
projection and debit instructions. Only execute_pure_budget_action claims full
execution, and only for the actually implemented Dash/Action Surge resolvers.
K3 owns CAS, single pending root/child stack, events, HP and atomic persistence.
"""
from __future__ import annotations

from copy import deepcopy

from .. import CONTRACT_VERSION
from ..costs import CostError, bound_costs, make_budget_quote
from ..validator import ROOT, fingerprint, read_json, validate_document, load_schema
from ..path_costs import cursor_cost, PathCostError
from .resources import BudgetError, check_projection, grant, need, resource, stable_id

STAGES = ("cost_commit", "movement_boundary", "effect_apply", "finalize")
OUTCOMES = ("succeeded", "countered", "interrupted")


def bind_nested_reaction(pack, projection, parent_request_id, window, response, child_intent, continuation_stack):
    """Verify a K3-provided accepted window/stack before permitting same-actor debit.

    K3 must already validate the authoritative receipt/window/events bundle. This
    additionally binds the budget lineage; a serialized hash is not authority.
    A window may be in an enemy counterspell frame descended from our own root.
    """
    from jsonschema import Draft202012Validator
    check_projection(projection, pack)
    parent = next((r for r in projection["budget_records"] if r["request_id"] == parent_request_id), None)
    need(parent is not None and parent["status"] == "pending", "NESTED_PARENT", "Nested reaction requires a pending owned parent budget")
    need(parent["after_budget_fingerprint"] == fingerprint(projection["budget"]), "BUDGET_INTERLEAVE", "Parent checkpoint changed outside an authorized child")
    for doc in (window, response):
        issues = validate_document(doc, installed_content=pack.installation)
        need(not issues, "NESTED_WINDOW", "; ".join(i.code for i in issues))
    need(window["kind"] == "ReactionWindow" and response["kind"] == "ReactionResponse"
         and window["status"] == "closed" and window["selected_response"] == response
         and response["decision"] == "accept" and response["window_id"] == window["window_id"]
         and response["root_action_id"] == window["root_action_id"] == parent["execution"]["root_action_id"],
         "NESTED_WINDOW", "Accepted response must close this root's actual window")
    need(response["responder_id"] == child_intent["actor_id"] == projection["budget"]["actor_id"]
         and response["response_id"] == child_intent["request_id"] != parent_request_id
         and response["expected_revision"] == child_intent["expected_revision"], "NESTED_REQUEST", "Child reaction has its own exact responder/request/revision")
    need("reaction" in pack.definition(child_intent["definition_id"])["timing"], "NESTED_REACTION", "Only an actual reaction may interrupt the same actor's pending action")
    responder = next((r for r in window["responders"] if r["entity_id"] == response["responder_id"]), None)
    option = next((o for o in responder["options"] if o["option_id"] == response["option_id"]), None) if responder else None
    need(option is not None and option["policy"] != "off" and option["action_intent"] == child_intent
         and option["definition_id"] == child_intent["definition_id"] and option["budget_quote"] is not None,
         "NESTED_OPTION", "Accepted offered option must bind the unchanged child intent and actual quote")
    schema = load_schema()
    checker = Draft202012Validator({"$defs": schema["$defs"], "$ref": "#/$defs/ContinuationFrame"})
    need(isinstance(continuation_stack, list) and bool(continuation_stack)
         and all(not list(checker.iter_errors(f)) for f in continuation_stack), "NESTED_STACK", "Closed continuation frame shapes required")
    frames = {f["frame_id"]: f for f in continuation_stack}
    need(len(frames) == len(continuation_stack) and all(f["root_action_id"] == window["root_action_id"] for f in frames.values()), "NESTED_STACK", "Unique frames must belong to this root")
    ancestor = parent["execution"]["frame_id"]
    need(ancestor in frames and frames[ancestor]["action_id"] == parent["execution"]["action_id"], "NESTED_STACK", "Owned parent budget frame is absent")
    current, seen = window["continuation_frame_id"], set()
    while current != ancestor:
        need(current in frames and current not in seen, "NESTED_STACK", "Window frame must descend from this actor's pending parent")
        seen.add(current); current = frames[current]["parent_frame_id"]
    need(not any(r.get("nested") and r["nested"]["window_id"] == window["window_id"] for r in projection["budget_records"]), "NESTED_WINDOW_REUSE", "Window response was already consumed")
    return {"parent_request_id": parent_request_id, "root_action_id": window["root_action_id"],
            "window_id": window["window_id"], "response_id": response["response_id"],
            "child_intent_fingerprint": fingerprint(child_intent), "window_fingerprint": fingerprint(window),
            "response_fingerprint": fingerprint(response), "stack_fingerprint": fingerprint(continuation_stack),
            "parent_checkpoint_fingerprint": fingerprint(projection["budget"]),
            "offered_quote_fingerprint": option["budget_quote"]["quote_fingerprint"]}


def make_context(projection, pack, *, scope, revision, scene_identity, path=None,
                 path_request=None, movement_profile=None, context_id=None):
    """K3 calls with one trusted state revision + BQ result/original request.

    This function checks coherence, not authority/authentication. Never forward a
    client-submitted BudgetContext as if this function had fetched its facts.
    """
    check_projection(projection, pack)
    need(scope == projection["scope"], "CONTEXT_SCOPE", "Context cannot move an actor ledger to a foreign game/branch/scene")
    result = {"kind": "BudgetContext", "contract_version": CONTRACT_VERSION,
              "context_id": context_id or stable_id("context", [scope, revision, projection["budget"], scene_identity, path]),
              "scope": deepcopy(scope), "rules": deepcopy(pack.pin), "based_on_revision": revision,
              "budget": deepcopy(projection["budget"]), "scene_identity": deepcopy(scene_identity),
              "path": deepcopy(path), "path_request": deepcopy(path_request),
              "movement_speed_u": projection["movement_speed_u"], "slot_resources": deepcopy(projection["slot_resources"]),
              "item_resources": deepcopy(projection["item_resources"]), "movement_profile": deepcopy(movement_profile)}
    from ..validator import validate_document
    issues = validate_document(result, installed_content=pack.installation)
    need(not issues, "CONTEXT_SHAPE", "; ".join(i.code for i in issues))
    return result


def make_intent(pack, definition_id, projection, *, request_id, scope, revision,
                scene_revision, target=None, grant_ids=(), item_instance_id=None,
                spell_slot=None, attack_sequence_id=None, weapon_instance_id=None):
    d = pack.definition(definition_id)
    return {"kind": "ActionIntent", "contract_version": CONTRACT_VERSION, "request_id": request_id,
            "scope": deepcopy(scope), "actor_id": projection["budget"]["actor_id"],
            "turn_token": projection["budget"]["turn_token"], "expected_revision": revision,
            "scene_revision": scene_revision, "rules": deepcopy(pack.pin),
            "definition_id": definition_id, "definition_version": d["definition_version"],
            "target": deepcopy(target or {"type": d["target"]["selection"]}),
            "choices": {"weapon_instance_id": weapon_instance_id, "item_instance_id": item_instance_id,
                        "spell_slot": deepcopy(spell_slot), "resource_grant_ids": list(grant_ids),
                        "attack_sequence_id": attack_sequence_id},
            "order": {"plan_id": None, "step_index": 0, "previous_action_id": None}}


def _preconditions(projection, definition, intent, context, policy):
    need(policy["budget_supported"], "BUDGET_UNSUPPORTED", "Casting time needs a K3 clock/action recipe; no guessed cost")
    need(intent["target"]["type"] == definition["target"]["selection"], "INVALID_TARGET", "Target selection differs from the pinned action")
    if intent["target"]["type"] == "entities":
        count = len(intent["target"]["entity_ids"])
        need(definition["target"]["min_targets"] <= count <= definition["target"]["max_targets"], "INVALID_TARGET", "Target count differs")
    required = policy["required_capability"]
    need(required is None or required in projection["capabilities"], "CAPABILITY_REQUIRED", "Missing explicit class/feature capability")
    need(not policy["known_spell_required"] or definition["definition_id"] in projection["known_spell_ids"], "SPELL_NOT_KNOWN", "Spell is not in the trusted known/prepared/granted list")
    if policy["minimum_slot"]:
        slot = intent["choices"]["spell_slot"]
        need(slot is not None and slot["level"] >= policy["minimum_slot"], "SPELL_SLOT_LEVEL", "Selected slot is below the spell's base level")
    if policy["roll_method"] and any(c["stage"] == "attack_roll" for c in definition["checks"]):
        need(policy["roll_method"] == projection["attack_roll_method"], "ROLL_METHOD", "Explicit cup/d20 authority cannot be replaced by another check definition")
    if policy["operation"] == "additional_interaction":
        need(not any(g["kind"] == "interaction" and g["remaining"] for g in projection["budget"]["grants"]), "INTERACTION_CHOICE", "Use the remaining simple interaction before choosing the extra main-action interaction")
    if policy["operation"] == "action_surge":
        need(any(l["limit_id"] == "action_surge.once_per_turn" and l["remaining"] for l in projection["budget"]["limits"]), "TURN_LIMIT", "Action Surge is once per personal turn, even at level17")


def prepare_budget(pack, projection, intent, context):
    """Feasibility/actual quote only. Missing effect resolvers remain unavailable."""
    check_projection(projection, pack)
    need(isinstance(intent, dict) and isinstance(intent.get("definition_id"), str), "COST_INPUT", "Closed ActionIntent required")
    definition = pack.definition(intent["definition_id"])
    policy = pack.policy(intent["definition_id"])
    try:
        quote = make_budget_quote(definition, intent, context, installed_content=pack.installation)
    except CostError as exc:
        raise BudgetError(exc.code, str(exc)) from exc
    need(context["scope"] == intent["scope"] == projection["scope"], "CONTEXT_SCOPE", "Preview cannot cross its actor ledger's game/branch/scene")
    need(context["budget"] == projection["budget"], "STALE_BUDGET", "Preview must use the current trusted budget")
    need(context["movement_speed_u"] == projection["movement_speed_u"]
         and context["slot_resources"] == projection["slot_resources"] and context["item_resources"] == projection["item_resources"],
         "CONTEXT_PROJECTION", "Context costs must come from this same actor projection")
    if any(r["status"] == "pending" for r in projection["budget_records"]) and not any(r["request_id"] == intent["request_id"] for r in projection["budget_records"]):
        need("reaction" in definition["timing"], "PENDING_ROOT", "Only a separately bound reaction may interrupt a pending own action")
    _preconditions(projection, definition, intent, context, policy)
    if policy["class_pool"]:
        namespace, name = policy["class_pool"]
        costs = [c for c in quote["bindings"] if c["kind"] == "class_resource"]
        need(len(costs) == 1 and costs[0]["resource"]["namespace"] == namespace
             and costs[0]["resource"]["resource_id"] == name, "RESOURCE_SOURCE", "Selected pool is from the wrong class/source")
    executable = definition["status"]["entry"] == "available"
    return {"format_version": "1.0.0", "stage": "budget_only_not_combat_execution", "budget_feasible": True,
            "can_execute_whole_action": executable, "definition_status": deepcopy(definition["status"]),
            "missing_resolver_ids": [e["effect_id"] for e in definition["effects"] if e["resolver_id"] is None],
            "quote": quote, "costs": bound_costs(quote),
            "side_effects": {"dice_rolled": 0, "resources_spent": 0, "state_writes": 0}}


def preview_budget(pack, projection, intent, context):
    """UI-friendly rejection. No amount is deducted on any rejected input."""
    from .loader import PackError
    try:
        return prepare_budget(pack, projection, intent, context)
    except (BudgetError, CostError, PackError) as exc:
        return {"format_version": "1.0.0", "stage": "budget_only_not_combat_execution", "budget_feasible": False,
                "can_execute_whole_action": False, "reason": {"code": exc.code, "message": str(exc)},
                "quote": None, "costs": [], "side_effects": {"dice_rolled": 0, "resources_spent": 0, "state_writes": 0}}


def available_actions(pack, projection, selections):
    """K5 projection from explicit selections. No registry/stub can enable an entry.

    selections maps definition ID to {intent, context} fetched/prepared by K3.
    Missing resolver and missing choice are visible; only actually implemented,
    feasible pure actions enter `available`. This is not the future full K5 menu.
    """
    check_projection(projection, pack)
    available, unavailable = [], []
    for identity, definition in pack.definitions.items():
        if definition["status"]["entry"] != "available":
            unavailable.append({"definition_id": identity, "reason": "MISSING_RESOLVER"})
            continue
        selection = selections.get(identity)
        if selection is None:
            unavailable.append({"definition_id": identity, "reason": "NEEDS_CHOICE"})
            continue
        need(selection["intent"]["definition_id"] == identity, "DEFINITION_SELECTION", "Availability selection identifies a different definition")
        result = preview_budget(pack, projection, selection["intent"], selection["context"])
        if result["budget_feasible"] and result["can_execute_whole_action"]:
            available.append({"definition_id": identity, "quote": result["quote"], "costs": result["costs"]})
        else:
            unavailable.append({"definition_id": identity, "reason": result.get("reason", {}).get("code", "MISSING_RESOLVER")})
    return {"stage": "pure_budget_actions_only", "available": available, "unavailable": unavailable}


def _apply_operation(projection, policy, definition, intent, quote):
    budget = projection["budget"]
    operation = policy["operation"]
    if operation == "begin_attack":
        source = next(c["grant_id"] for c in quote["bindings"] if c["kind"] == "action")
        capacity = projection["attacks_per_action"]
        budget["attack_sequences"].append({"sequence_id": stable_id("sequence", [budget["turn_token"], intent["request_id"]]),
            "attack_action_id": stable_id("action", intent["request_id"]), "source_action_grant_id": source,
            "turn_token": budget["turn_token"], "capacity": capacity, "remaining": capacity - 1,
            "eligible_action_tags": ["weapon_attack", "unarmed_attack", "throw_attack", "grapple_extension"]})
    elif operation == "dash":
        movement = next(g for g in budget["grants"] if g["resource"] == resource("turn", "movement", "actor", budget["actor_id"]))
        movement["capacity"] += projection["movement_speed_u"]
        movement["remaining"] += projection["movement_speed_u"]
    elif operation == "action_surge":
        pool = next(c["resource"] for c in quote["bindings"] if c["kind"] == "class_resource")
        ref = resource("class.Fighter.action_surge", "main", "class", stable_id("surge", [pool, intent["request_id"]]))
        budget["grants"].append(grant(ref, "action", 1, "never", budget["actor_id"], expires=True,
                                      stacking=stable_id("surge", intent["request_id"])))
    return operation


def _cursor_progress(context, quote, path_cursor, movement_spent_u):
    """Validate this optional command input before every replay/no-op return."""
    if path_cursor is None: return movement_spent_u
    path = context["path"]
    need(path is not None, "MOVEMENT_PROGRESS", "A movement cursor needs the original path")
    try: reached = cursor_cost(path, path_cursor)
    except PathCostError as error: raise BudgetError(error.code, str(error)) from error
    need(movement_spent_u is None or movement_spent_u == reached, "PATH_CURSOR_COST", "Explicit spend differs from the exact reached spans")
    path_payment = any(c["kind"] == "movement" and c["debit_phase"] == "movement_boundary" for c in quote["bindings"])
    return reached if path_payment else 0


def commit_budget(pack, projection, intent, context, *, stage="finalize", outcome="succeeded", movement_spent_u=None,
                  execution_binding=None, nested_reaction=None, path_cursor=None):
    """K3 budget-stage primitive, NOT permission to execute a missing effect.

    Returns replacement JSON + ordered debit instructions. K3 persists both in
    its one state/events transaction. For an interrupt, cumulative movement paid
    is explicit; initial costs remain paid. Retry identities and original quote
    are retained, including after serialization. No dice/HP/scene patch occurs.
    """
    check_projection(projection, pack)
    need(stage in STAGES and outcome in OUTCOMES, "BUDGET_STAGE", "Unknown stage/outcome")
    need(stage == "finalize" or outcome == "succeeded", "BUDGET_STAGE", "Only finalize records a terminal interruption/counter")
    old = next((r for r in projection["budget_records"] if r["request_id"] == intent["request_id"]), None)
    before_budget_fp = fingerprint(projection["budget"])
    if old:
        need(old["intent_fingerprint"] == fingerprint(intent) and old["context_fingerprint"] == fingerprint(context), "REQUEST_REUSE", "Request ID reused with changed original intent/context")
        if execution_binding is not None:
            need(old["execution"] == execution_binding, "REQUEST_REUSE", "Replay changed action/frame/root binding")
        # Historical facts are rechecked even when returning a completed replay.
        original = deepcopy(old["original_basis"])
        original.update(budget_records=[], refresh_records=[])
        prepared = prepare_budget(pack, original, intent, context)
        need(prepared["quote"] == old["quote"], "QUOTE_REPLAY", "Pinned original quote changed")
        movement_spent_u = _cursor_progress(context, prepared["quote"], path_cursor, movement_spent_u)
        recorded_cursor = old.get("path_cursor")
        if recorded_cursor is not None:
            _cursor_progress(context, prepared["quote"], recorded_cursor, old["movement_spent_u"])
        bindings = {c["cost_id"]: c for c in prepared["quote"]["bindings"]}
        need(set(old["paid"]) == set(bindings) and not old["refunds"], "COST_RECORD", "Exact paid-cost keys required; this pack has retain-paid policies only")
        for key, cost in bindings.items():
            paid = old["paid"][key]
            need(type(paid) is int and 0 <= paid <= cost["amount"]
                 and (cost["debit_phase"] != "cost_commit" or paid == cost["amount"])
                 and (old["status"] != "succeeded" or paid == cost["amount"]), "COST_RECORD", "Historical initial/success payment is incomplete or invalid")
        need(sum(old["paid"][c["cost_id"]] for c in bindings.values() if c["kind"] == "movement" and c["debit_phase"] == "movement_boundary") == old["movement_spent_u"],
             "COST_RECORD", "Historical movement progress and payment differ")
        if old["status"] != "pending":
            need(stage == "finalize" and old["status"] == outcome
                 and (movement_spent_u is None or old["movement_spent_u"] == movement_spent_u), "REQUEST_REUSE", "Terminal budget replay changed outcome/progress")
            if path_cursor is not None:
                recorded = recorded_cursor
                if recorded is not None:
                    need(path_cursor == recorded, "REQUEST_REUSE", "Terminal replay changed its recorded original cursor, including zero-cost progress")
                else:
                    path = context["path"]
                    need(old["status"] == "succeeded" and path_cursor["segment_index"] == len(path["segments"])
                         and path_cursor["offset_u"] == 0 and path_cursor["distance_travelled_u"] == path["distance_u"],
                         "REQUEST_REUSE", "An amount-only terminal record cannot authenticate an added partial/interrupted cursor")
            return {"projection": deepcopy(projection), "record": deepcopy(old), "debits": [], "replayed": True, "mechanical_commit_required": False}
        if recorded_cursor is not None:
            if path_cursor is None:
                need(movement_spent_u is None or movement_spent_u == old["movement_spent_u"],
                     "PATH_CURSOR_REQUIRED", "Cursor-bound progress cannot advance its payment without its original-path cursor")
                # An amount-only retry may retain a known checkpoint, never
                # erase it or infer a new position from an equal price.
                path_cursor = recorded_cursor
                movement_spent_u = old["movement_spent_u"]
            else:
                previous_position = (recorded_cursor["segment_index"], recorded_cursor["offset_u"])
                current_position = (path_cursor["segment_index"], path_cursor["offset_u"])
                previous_boundaries = recorded_cursor["processed_boundary_event_ids"]
                need(current_position >= previous_position
                     and path_cursor["distance_travelled_u"] >= recorded_cursor["distance_travelled_u"]
                     and path_cursor["processed_boundary_event_ids"][:len(previous_boundaries)] == previous_boundaries,
                     "PATH_CURSOR_REGRESSION", "Original-path position and consumed boundary order cannot move backwards, even at equal cost")
        # Recompute using the preserved original trusted projection, not a
        # caller-forged quote or this already-debited budget.
        need(old["after_budget_fingerprint"] == fingerprint(projection["budget"]), "BUDGET_INTERLEAVE", "Same-actor pending budget changed outside this continuation")
        need(not any(r.get("nested") and r["nested"]["parent_request_id"] == intent["request_id"] and r["status"] == "pending" for r in projection["budget_records"]),
             "NESTED_CHILD_PENDING", "Finish the bound child budget before continuing its parent")
    else:
        prepared = prepare_budget(pack, projection, intent, context)
        movement_spent_u = _cursor_progress(context, prepared["quote"], path_cursor, movement_spent_u)
    quote = prepared["quote"]
    need(all(c["debit_phase"] in STAGES for c in quote["bindings"]), "BUDGET_PHASE_UNSUPPORTED", "This BP-B pack only commits its explicitly implemented debit stages")
    policy, definition = pack.policy(intent["definition_id"]), pack.definition(intent["definition_id"])
    nested = old.get("nested") if old else None
    if not old and nested_reaction is not None:
        need(isinstance(nested_reaction, dict) and set(nested_reaction) == {"parent_request_id", "window", "response", "continuation_stack"}, "NESTED_SHAPE", "Explicit nested reaction proof fields required")
        nested = bind_nested_reaction(pack, projection, nested_reaction["parent_request_id"], nested_reaction["window"],
                                      nested_reaction["response"], intent, nested_reaction["continuation_stack"])
        need(nested["offered_quote_fingerprint"] == quote["quote_fingerprint"], "NESTED_QUOTE", "Offered reaction quote differs from actual recomputation")
    if not old and any(r["status"] == "pending" for r in projection["budget_records"]):
        need(nested is not None, "BUDGET_INTERLEAVE", "An unrelated same-actor action cannot insert into a pending budget")
    execution = old["execution"] if old else execution_binding or {
        "root_action_id": nested["root_action_id"] if nested else stable_id("action", intent["request_id"]),
        "action_id": stable_id("action", intent["request_id"]), "frame_id": stable_id("frame", intent["request_id"])}
    need(isinstance(execution, dict) and set(execution) == {"root_action_id", "action_id", "frame_id"}
         and all(isinstance(v, str) and v for v in execution.values()), "EXECUTION_BINDING", "K3 action/root/frame identities required")
    if old and execution_binding is not None:
        need(execution == execution_binding, "REQUEST_REUSE", "Continuation frame binding changed")
    need(nested is None or execution["root_action_id"] == nested["root_action_id"], "NESTED_STACK", "Child execution must retain the original root")
    need(policy["operation"] != "end_turn", "USE_END_TURN", "Use end_turn with its explicit hook identity")
    path = context["path"]
    noop = path is not None and not path["segments"] and not any(c["amount"] for c in quote["bindings"])
    if noop:
        return {"projection": deepcopy(projection), "record": None, "debits": [], "replayed": False, "mechanical_commit_required": False}
    total_movement = sum(c["amount"] for c in quote["bindings"] if c["kind"] == "movement" and c["debit_phase"] == "movement_boundary")
    if path_cursor is not None:
        if stage == "cost_commit":
            need(path_cursor["segment_index"] == path_cursor["offset_u"] == path_cursor["distance_travelled_u"] == 0
                 and not path_cursor["processed_boundary_event_ids"], "MOVEMENT_PROGRESS", "Initial payment cannot claim already executed path progress")
        if stage == "finalize" and outcome == "succeeded":
            need(path_cursor["segment_index"] == len(path["segments"]) and path_cursor["offset_u"] == 0
                 and path_cursor["distance_travelled_u"] == path["distance_u"], "MOVEMENT_PROGRESS", "Successful cursor-bound execution reaches the actual path end, including zero-cost tails")
    if movement_spent_u is None:
        movement_spent_u = total_movement if stage == "finalize" and outcome == "succeeded" else old["movement_spent_u"] if old else 0
    need(type(movement_spent_u) is int and 0 <= movement_spent_u <= total_movement, "MOVEMENT_PROGRESS", "Movement spend must be a bounded integer cumulative amount")
    need(not old or movement_spent_u >= old["movement_spent_u"], "MOVEMENT_PROGRESS", "A continuation cannot unpay earlier movement")
    need(stage != "cost_commit" or movement_spent_u == 0, "BUDGET_STAGE", "Path progress follows initial payment")
    need(not (stage == "finalize" and outcome == "succeeded") or movement_spent_u == total_movement, "COST_INCOMPLETE", "Success must fully pay the path cost")
    result = deepcopy(projection)
    record = deepcopy(old) if old else {"request_id": intent["request_id"], "intent_fingerprint": fingerprint(intent),
            "context_fingerprint": fingerprint(context), "quote": deepcopy(quote), "paid": {}, "refunds": {},
            "operation_applied": False, "status": "pending", "last_stage": "cost_commit", "movement_spent_u": 0,
            "execution": deepcopy(execution), "nested": deepcopy(nested), "nested_budget_updates": [],
            "original_intent": deepcopy(intent), "original_context": deepcopy(context),
            "original_basis": {k: deepcopy(v) for k, v in projection.items() if k not in ("budget_records", "refresh_records")}}
    if old:
        need(STAGES.index(stage) >= STAGES.index(old["last_stage"]), "BUDGET_STAGE", "Continuation cannot move backwards")
    grants = {g["grant_id"]: g for g in result["budget"]["grants"]}
    sequences = {s["sequence_id"]: s for s in result["budget"]["attack_sequences"]}
    debits = []
    if not old and policy["operation"] == "action_surge":
        next(l for l in result["budget"]["limits"] if l["limit_id"] == "action_surge.once_per_turn")["remaining"] -= 1
    movement_left = movement_spent_u
    for cost in sorted(quote["bindings"], key=lambda c: (STAGES.index(c["debit_phase"]), c["cost_id"])):
        if cost["debit_phase"] == "cost_commit":
            target_paid = cost["amount"]
        elif cost["debit_phase"] == "movement_boundary":
            target_paid = min(cost["amount"], movement_left); movement_left -= target_paid
        else:
            target_paid = cost["amount"] if STAGES.index(stage) >= STAGES.index(cost["debit_phase"]) else 0
        delta = target_paid - record["paid"].get(cost["cost_id"], 0)
        need(delta >= 0, "COST_REPLAY", "Payment cannot decrease")
        if delta:
            account = sequences[cost["attack_sequence_id"]] if cost["kind"] == "attack" else grants[cost["grant_id"]]
            need(account["remaining"] >= delta, "INSUFFICIENT_RESOURCE", "Changed budget cannot pay the preserved quote")
            account["remaining"] -= delta
            debits.append({**deepcopy(cost), "amount": delta})
        record["paid"][cost["cost_id"]] = target_paid
    if not record["operation_applied"] and ((stage in ("effect_apply", "finalize") and outcome == "succeeded") or policy["operation"] == "begin_attack"):
        _apply_operation(result, policy, definition, intent, quote)
        record["operation_applied"] = True
    record.update(last_stage=stage, movement_spent_u=movement_spent_u,
                  status=outcome if stage == "finalize" else "pending", after_budget_fingerprint=fingerprint(result["budget"]))
    # This is command/recovery evidence inside the same ledger, not another
    # spatial authority. Amount-only compatibility calls make no cursor claim.
    record["path_cursor"] = deepcopy(path_cursor)
    if old:
        result["budget_records"][result["budget_records"].index(next(r for r in result["budget_records"] if r["request_id"] == intent["request_id"]))] = record
    else:
        result["budget_records"].append(record)
    lineage, visited = nested, set()
    while lineage is not None:
        parent_id = lineage["parent_request_id"]
        need(parent_id not in visited, "NESTED_PARENT", "Budget lineage cycle")
        visited.add(parent_id)
        parent = next((r for r in result["budget_records"] if r["request_id"] == parent_id), None)
        need(parent is not None and parent["status"] == "pending" and parent["after_budget_fingerprint"] == before_budget_fp,
             "BUDGET_INTERLEAVE", "Nested debit must advance an unchanged pending ancestor checkpoint")
        parent["after_budget_fingerprint"] = fingerprint(result["budget"])
        parent["nested_budget_updates"].append({"child_request_id": intent["request_id"], "window_id": nested["window_id"],
            "response_id": nested["response_id"], "before_budget_fingerprint": before_budget_fp,
            "after_budget_fingerprint": parent["after_budget_fingerprint"], "debit_fingerprint": fingerprint(debits)})
        lineage = parent.get("nested")
    check_projection(result, pack)
    return {"projection": result, "record": deepcopy(record), "debits": debits, "replayed": bool(old and not debits and result == projection), "mechanical_commit_required": result != projection}


def execute_pure_budget_action(pack, projection, intent, context):
    """Fully runs only pinned Dash/ActionSurge budget resolvers, never a stub registry."""
    definition = pack.definition(intent["definition_id"])
    need(definition["status"]["entry"] == "available" and intent["definition_id"] in ("action.dash.main", "action.dash.bonus", "action.action_surge"),
         "MISSING_RESOLVER", "Full action execution is unavailable; K3 must implement the actual effect")
    return commit_budget(pack, projection, intent, context)


def resume_budget(pack, projection, request_id, *, stage="finalize", outcome="succeeded", movement_spent_u=None, path_cursor=None):
    """Restore the original serialized basis, never re-plan or invent a fresh quote.

    This only resumes resource accounting. K3 still restores the authoritative
    action/window/roll/path cursor and commits events/state atomically.
    """
    record = next((r for r in projection["budget_records"] if r["request_id"] == request_id), None)
    need(record is not None, "UNKNOWN_BUDGET_REQUEST", "No serialized budget continuation for this request")
    return commit_budget(pack, projection, record["original_intent"], record["original_context"], stage=stage,
                         outcome=outcome, movement_spent_u=movement_spent_u, path_cursor=path_cursor)
