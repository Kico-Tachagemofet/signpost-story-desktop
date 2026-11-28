"""Fixed new quote/identity facade around the original settlement code objects."""
from copy import deepcopy
from types import FunctionType

from service.combat_rules.bp_b import budget as original
from service.combat_rules.bp_b import resources as resources
from service.combat_rules.validator import fingerprint, definition_content_fingerprint
from .contracts import need, exact, closed, uint, document, make
from .installation import verified

ORIGINALS = {k: original.__dict__[k] for k in ("prepare_budget", "commit_budget", "resume_budget")}
ORIGINAL_GLOBALS = dict(original.__dict__)
RECORD_FIELDS = {"request_id", "intent_fingerprint", "context_fingerprint", "quote", "paid", "refunds", "operation_applied", "status", "last_stage", "movement_spent_u", "execution", "nested", "nested_budget_updates", "original_intent", "original_context", "original_basis", "after_budget_fingerprint", "path_cursor"}


def bind_nested_reaction(pack, projection, parent_request_id, window, response, child_intent, continuation_stack):
    """Common typed window port for the unchanged shared nested-commit loop."""
    check_projection(projection, pack)
    document(window, 'CommonReactionWindow'); document(response, 'CommonReactionResponse')
    parent = next((r for r in projection['budget_records'] if r['request_id'] == parent_request_id), None)
    need(parent is not None and parent['status'] == 'pending'
         and parent['after_budget_fingerprint'] == fingerprint(projection['budget']), 'NESTED_PARENT', 'Actual unchanged owned pending budget required')
    need(window['status'] == 'closed' and exact(window['selected_response'], response) and response['decision'] == 'accept'
         and response['window_id'] == window['window_id'] and response['root_action_id'] == window['root_action_id'] == parent['execution']['root_action_id'],
         'NESTED_WINDOW', 'Accepted actual common window must close this same root')
    need(response['responder_id'] == child_intent['actor_id'] == projection['budget']['actor_id']
         and response['response_id'] == child_intent['request_id'] != parent_request_id
         and response['expected_revision'] == child_intent['expected_revision'] and 'reaction' in pack.definition(child_intent['definition_id'])['timing'],
         'NESTED_REQUEST', 'Exact separately offered source reaction required')
    responder = next((r for r in window['responders'] if r['entity_id'] == response['responder_id']), None)
    option = next((o for o in responder['options'] if o['option_id'] == response['option_id']), None) if responder else None
    need(option is not None and option['policy'] == 'ask' and exact(option['action_intent'], child_intent)
         and option['definition_id'] == child_intent['definition_id'], 'NESTED_OPTION', 'Unchanged offered common option required')
    need(type(continuation_stack) is list and 0 < len(continuation_stack) <= 64, 'NESTED_STACK', 'Bounded actual continuation stack required')
    for frame in continuation_stack: document(frame, 'CommonContinuationFrame')
    frames = {f['frame_id']: f for f in continuation_stack}
    need(len(frames) == len(continuation_stack) and all(f['root_action_id'] == window['root_action_id'] for f in frames.values()), 'NESTED_STACK', 'Unique common root lineage required')
    ancestor = parent['execution']['frame_id']
    need(ancestor in frames and frames[ancestor]['action_id'] == parent['execution']['action_id'], 'NESTED_STACK', 'Owned pending ancestor frame required')
    current, seen = window['continuation_frame_id'], set()
    while current != ancestor:
        need(current in frames and current not in seen, 'NESTED_STACK', 'Window must descend from the actual owned pending frame')
        seen.add(current); current = frames[current]['parent_frame_id']
    need(not any(r.get('nested') and r['nested']['window_id'] == window['window_id'] for r in projection['budget_records']), 'NESTED_WINDOW_REUSE', 'Window can authorize only one child debit')
    return {'parent_request_id': parent_request_id, 'root_action_id': window['root_action_id'], 'window_id': window['window_id'],
        'response_id': response['response_id'], 'child_intent_fingerprint': fingerprint(child_intent), 'window_fingerprint': fingerprint(window),
        'response_fingerprint': fingerprint(response), 'stack_fingerprint': fingerprint(continuation_stack),
        'parent_checkpoint_fingerprint': fingerprint(projection['budget']), 'offered_quote_fingerprint': option['budget_quote']['quote_fingerprint']}


def end_actor_turn(projection, pack, event_id):
    result = resources.end_turn(projection, pack, hook_event_id=event_id)
    # Source runtime.effects.expire_boundary already adopts this personal-turn
    # quota. Keep it in the replayed ledger, not in an untracked body mutation.
    for grant in result['budget']['grants']:
        if grant['stacking_key'] == 'rogue.sneak_attack':
            need('sneak_attack' in result['capabilities'] and grant['kind'] == 'limited_use'
                 and grant['allowed_action_ids'] == ['action.sneak_attack'] and grant['capacity'] == 1,
                 'COMMON_SOURCE', 'Only the actual adopted Sneak source grant may refresh here')
            grant['remaining'] = grant['capacity']
    return result


def check_projection(value, pack):
    resources.check_projection(value, pack)
    need(type(value["budget_records"]) is list and type(value["refresh_records"]) is list, "COMMON_BUDGET_RECORD", "Record arrays required")
    for record in value["budget_records"]:
        closed(record, RECORD_FIELDS, "COMMON_BUDGET_RECORD")
        need(type(record["operation_applied"]) is bool and uint(record["movement_spent_u"]), "COMMON_BUDGET_RECORD", "Exact operation/progress types required")
        for field in ("paid", "refunds"):
            need(type(record[field]) is dict and all(type(k) is str and uint(v) for k, v in record[field].items()), "COMMON_BUDGET_RECORD", "Exact paid integer map required")
        document(record["quote"], "CommonBudgetQuote")
        need(record["quote"]["quote_fingerprint"] == fingerprint({k: v for k, v in record["quote"].items() if k != "quote_fingerprint"}), "COMMON_BUDGET_RECORD", "Quote fingerprint differs")
        need(record["path_cursor"] is None, "COMMON_BUDGET_RECORD", "Versioned spatial cursor is kept by the common frame, not a fabricated legacy path")


def make_context(state, actor_id, intent, pack, *, proof=None):
    from .space import identity
    projection = state["actors"][actor_id]["projection"]
    return make("CommonBudgetContext", context_id="common.context." + fingerprint([intent, proof, projection["budget"]])[7:39],
        scope=state["scope"], rules=pack.pin, based_on_revision=state["revision"], budget=projection["budget"],
        scene_identity=identity(state["spatial"], actor_id, pack), path=None, path_request=None,
        movement_speed_u=projection["movement_speed_u"], slot_resources=projection["slot_resources"],
        item_resources=projection["item_resources"], movement_profile=None, proof=proof)


def _quote(pack, definition, intent, context, *, installed_content=None):
    from service.combat_rules.costs import _eligible
    verified(pack)
    document(intent, "CommonActionIntent"); document(context, "CommonBudgetContext")
    need(exact(installed_content, pack.installation) and exact(definition, pack.definition(intent["definition_id"])), "COMMON_QUOTE", "Exact installed definition required")
    need(exact(intent["rules"], pack.pin) and exact(context["rules"], pack.pin)
         and exact(context["scope"], intent["scope"])
         and context["budget"]["actor_id"] == intent["actor_id"]
         and context["budget"]["turn_token"] == intent["turn_token"]
         and context["based_on_revision"] == intent["expected_revision"], "COMMON_QUOTE", "Exact actor/turn/context binding required")
    need(context["path"] is context["path_request"] is context["movement_profile"] is None, "COMMON_QUOTE", "No fake legacy path context")
    need(context["budget"]["phase"] == "active" or "reaction" in definition["timing"], "COST_TURN_ENDED", "Own turn or actual offered reaction required")
    chosen = intent["choices"]["resource_grant_ids"]
    indexes = [c["resource_selector"]["choice_index"] for c in definition["cost_templates"] if c["resource_selector"]["type"] == "selected_grant"]
    need(type(chosen) is list and len(chosen) == len(indexes) and indexes == list(range(len(indexes)))
         and all(type(g) is str for g in chosen) and len(chosen) == len(set(chosen)), "COMMON_QUOTE", "Exact installed source grant choices required")
    bindings = []
    for template in definition["cost_templates"]:
        kind = template["kind"]
        if kind == 'movement' and pack.operation(intent['definition_id']) == 'jump':
            amount = 10000
        elif kind == 'movement' and pack.operation(intent['definition_id']) == 'stand':
            amount = context['movement_speed_u'] // 2
        elif kind == "movement":
            from .space import validate_plan
            proof = context["proof"]
            need(proof is not None, "COMMON_MOVE_PROOF", "Source-bound movement proof required")
            validate_plan(proof, pack)
            need(proof["request_id"] == intent["request_id"] and proof["actor_id"] == intent["actor_id"]
                 and proof["target_id"] == intent["target"]["entity_ids"][0]
                 and proof["authority_before"]["state_revision"] == intent["expected_revision"]
                 and proof["authority_before"]["movement_remaining_u"] == sum(g["remaining"] for g in context["budget"]["grants"] if g["kind"] == "movement")
                 and exact(proof["public_identity"], context["scene_identity"])
                 and exact(proof["command"], intent["movement"]), "COMMON_MOVE_PROOF", "Movement proof belongs to this original intent and real budget")
            amount = proof["movement_cost_u"]
        elif kind == "attack":
            amount = 1
        elif kind == 'spell_slot':
            amount = 1
        else:
            amount = template["amount"]
        need(uint(amount), "COMMON_QUOTE", "Source-derived bounded integer amount required")
        if kind == "attack":
            sequence_id = intent["choices"]["attack_sequence_id"]
            sequence = next((s for s in context["budget"]["attack_sequences"] if s["sequence_id"] == sequence_id), None)
            need(sequence is not None and sequence["remaining"] >= amount, "INSUFFICIENT_RESOURCE", "Select the real remaining attack sequence")
            grant = next((g for g in context["budget"]["grants"] if g["grant_id"] == sequence["source_action_grant_id"]), None)
            need(grant is not None and grant["kind"] == "action" and sequence["turn_token"] == context["budget"]["turn_token"], "COMMON_QUOTE", "Attack quota must retain its real main-action source")
            resource, grant_id = deepcopy(grant["resource"]), grant["grant_id"]
        else:
            selector = template["resource_selector"]
            if selector["type"] == "selected_grant":
                grant = next((g for g in context["budget"]["grants"] if g["grant_id"] == chosen[selector["choice_index"]]), None)
                need(grant is not None and grant["kind"] == kind and _eligible(grant, definition), "COMMON_QUOTE", "Selected source grant cannot fund this action")
                resource = deepcopy(grant["resource"])
            elif selector['type'] == 'selected_slot':
                slot = intent['choices']['spell_slot']
                need(type(slot) is dict and any(exact(slot, {'level': s['level'], 'resource': s['resource']}) for s in context['slot_resources']),
                     'SPELL_SLOT_LEVEL', 'Select an actual source slot resource')
                resource = deepcopy(slot['resource'])
                grant = next((g for g in context['budget']['grants'] if exact(g['resource'], resource) and g['kind'] == 'spell_slot'), None)
            else:
                need(selector["type"] == "actor", "COMMON_QUOTE", "This capability set only uses source actor resources or an exact selected grant")
                resource = resources.resource(selector["namespace"], selector["resource_id"], "actor", intent["actor_id"])
                grant = next((g for g in context["budget"]["grants"] if exact(g["resource"], resource) and g["kind"] == kind), None)
            need(grant is not None and grant["remaining"] >= amount, "INSUFFICIENT_RESOURCE", "Real grant cannot pay selected action")
            grant_id, sequence_id = grant["grant_id"], None
        bindings.append({"cost_id": template["cost_id"], "source": "template", "source_fingerprint": fingerprint(template),
            "resource": resource, "kind": kind, "grant_id": grant_id, "attack_sequence_id": sequence_id,
            "amount": amount, "debit_phase": template["debit_phase"], "interruption_policy": template["interruption_policy"], "rule_ref": template["rule_ref"]})
    q = make("CommonBudgetQuote", scope=intent["scope"], rules=pack.pin, actor_id=intent["actor_id"], turn_token=intent["turn_token"],
        based_on_revision=context["based_on_revision"], intent_fingerprint=fingerprint(intent), definition_id=intent["definition_id"],
        definition_version=intent["definition_version"], definition_content_fingerprint=definition_content_fingerprint(definition),
        budget_fingerprint=fingerprint(context["budget"]), scene_identity=context["scene_identity"], path_fingerprint=None,
        context_fingerprint=fingerprint(context), interpreter={"artifact_id": "common.budget", "version": "common.budget.v1"},
        bindings=bindings, quote_id="common.quote." + fingerprint([intent, context, bindings])[7:39], quote_fingerprint="pending")
    q["quote_fingerprint"] = fingerprint({k: v for k, v in q.items() if k != "quote_fingerprint"})
    return q


def _cores(pack):
    need(all(original.__dict__.get(k) is v for k, v in ORIGINAL_GLOBALS.items()) and set(original.__dict__) == set(ORIGINAL_GLOBALS),
         "COMMON_SHARED_CODE", "Original budget module globals changed")
    def quote(d, i, c, *, installed_content=None): return _quote(pack, d, i, c, installed_content=installed_content)
    pg = dict(original.__dict__); pg.update(make_budget_quote=quote, check_projection=check_projection)
    prepare = FunctionType(ORIGINALS["prepare_budget"].__code__, pg, "common_prepare", ORIGINALS["prepare_budget"].__defaults__)
    prepare.__kwdefaults__ = deepcopy(ORIGINALS["prepare_budget"].__kwdefaults__)
    cg = dict(original.__dict__); cg.update(prepare_budget=prepare, check_projection=check_projection, bind_nested_reaction=bind_nested_reaction)
    commit = FunctionType(ORIGINALS["commit_budget"].__code__, cg, "common_commit", ORIGINALS["commit_budget"].__defaults__)
    commit.__kwdefaults__ = deepcopy(ORIGINALS["commit_budget"].__kwdefaults__)
    rg = dict(original.__dict__); rg.update(commit_budget=commit)
    resume = FunctionType(ORIGINALS["resume_budget"].__code__, rg, "common_resume", ORIGINALS["resume_budget"].__defaults__)
    resume.__kwdefaults__ = deepcopy(ORIGINALS["resume_budget"].__kwdefaults__)
    return prepare, commit, resume


def code_identity(pack):
    cores = _cores(pack)
    return {name: fn.__code__ is ORIGINALS[name + "_budget"].__code__ for name, fn in zip(("prepare", "commit", "resume"), cores)}


def prepare(pack, projection, intent, context):
    return _cores(pack)[0](pack, projection, intent, context)


def settle(state, pack, actor_id, intent, context, *, stage="cost_commit", outcome="succeeded", movement_spent_u=0, execution_binding=None, nested_reaction=None):
    projection = state["actors"][actor_id]["projection"]
    before = fingerprint(projection)
    result = _cores(pack)[1](pack, projection, intent, context, stage=stage, outcome=outcome,
                           movement_spent_u=movement_spent_u, execution_binding=execution_binding, nested_reaction=nested_reaction)
    state["actors"][actor_id]["projection"] = result["projection"]
    state["budget_history"].append({"operation": "settle", "actor_id": actor_id, "before_fingerprint": before,
        "at_event_seq": len(state["events"]),
        "after_fingerprint": fingerprint(result["projection"]), "input": {"intent": deepcopy(intent), "context": deepcopy(context),
        "stage": stage, "outcome": outcome, "movement_spent_u": movement_spent_u, "execution_binding": deepcopy(execution_binding), 'nested_reaction': deepcopy(nested_reaction)}})
    return result


def turn(state, pack, actor_id, *, operation, token=None, round_number=None, event_id):
    from .actors import start_turn
    actor = state["actors"][actor_id]
    before = fingerprint(actor["projection"])
    if operation == "turn_start":
        actor["projection"] = start_turn(actor, pack, token, round_number, event_id)
    else:
        need(operation == "turn_end", "COMMON_TURN", "Known budget refresh operation required")
        actor["projection"] = end_actor_turn(actor["projection"], pack, event_id)
    state["budget_history"].append({"operation": operation, "actor_id": actor_id, "before_fingerprint": before,
        "at_event_seq": len(state["events"]),
        "after_fingerprint": fingerprint(actor["projection"]), "input": {"token": token, "round_number": round_number, "event_id": event_id}})


def replay(state, pack, *, upto_seq=None, checkpoints=None):
    """Replay once; optionally copy requested inclusive (seq, actor) bases.

    The caller owns this temporary mapping. A checkpoint is captured only
    before a strictly later history row, after every row at its own seq.
    """
    from .actors import start_turn
    projections = deepcopy(state["budget_origins"])
    prepare_fn, commit_fn, _ = _cores(pack)
    requested = sorted(checkpoints) if checkpoints is not None else []
    checkpoint_index = 0

    def capture_before(next_seq):
        nonlocal checkpoint_index
        while checkpoint_index < len(requested) and requested[checkpoint_index][0] < next_seq:
            key = requested[checkpoint_index]
            checkpoints[key] = deepcopy(projections[key[1]])
            checkpoint_index += 1

    previous_seq = -1
    for row in state["budget_history"]:
        closed(row, {"operation", "actor_id", "before_fingerprint", "after_fingerprint", "at_event_seq", "input"}, "COMMON_BUDGET_HISTORY")
        need(uint(row["at_event_seq"]) and previous_seq <= row["at_event_seq"] <= len(state["events"]), "COMMON_BUDGET_HISTORY", "Ordered real event checkpoints required")
        previous_seq = row["at_event_seq"]
        if upto_seq is not None and row["at_event_seq"] > upto_seq:
            break
        capture_before(row['at_event_seq'])
        aid = row["actor_id"]
        need(aid in projections and fingerprint(projections[aid]) == row["before_fingerprint"], "COMMON_BUDGET_HISTORY", "Mixed ledger order/checkpoint changed")
        inp = row["input"]
        if row["operation"] == "settle":
            closed(inp, {"intent", "context", "stage", "outcome", "movement_spent_u", "execution_binding", 'nested_reaction'}, "COMMON_BUDGET_HISTORY")
            result = commit_fn(pack, projections[aid], inp["intent"], inp["context"], stage=inp["stage"], outcome=inp["outcome"],
                               movement_spent_u=inp["movement_spent_u"], execution_binding=inp["execution_binding"], nested_reaction=inp['nested_reaction'])
            projections[aid] = result["projection"]
        else:
            closed(inp, {"token", "round_number", "event_id"}, "COMMON_BUDGET_HISTORY")
            if row["operation"] == "turn_start":
                actor = {**state["actor_origins"][aid], "projection": projections[aid]}
                projections[aid] = start_turn(actor, pack, inp["token"], inp["round_number"], inp["event_id"])
            else:
                need(row["operation"] == "turn_end", "COMMON_BUDGET_HISTORY", "Unknown mixed ledger operation")
                projections[aid] = end_actor_turn(projections[aid], pack, inp["event_id"])
        need(fingerprint(projections[aid]) == row["after_fingerprint"], "COMMON_BUDGET_HISTORY", "Settlement result differs from original shared code")
    capture_before((len(state['events']) if upto_seq is None else upto_seq) + 1)
    return projections


def validate_history(state, pack, *, checkpoints=None):
    projections = replay(state, pack, checkpoints=checkpoints)
    for aid, projection in projections.items():
        check_projection(state["actors"][aid]["projection"], pack)
        need(exact(projection, state["actors"][aid]["projection"]), "COMMON_BUDGET_HISTORY", "Current projection differs from complete mixed ledger replay")
