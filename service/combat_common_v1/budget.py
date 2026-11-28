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
        if kind == "movement":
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
    cg = dict(original.__dict__); cg.update(prepare_budget=prepare, check_projection=check_projection)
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


def settle(state, pack, actor_id, intent, context, *, stage="cost_commit", outcome="succeeded", movement_spent_u=0, execution_binding=None):
    projection = state["actors"][actor_id]["projection"]
    before = fingerprint(projection)
    result = _cores(pack)[1](pack, projection, intent, context, stage=stage, outcome=outcome,
                           movement_spent_u=movement_spent_u, execution_binding=execution_binding)
    state["actors"][actor_id]["projection"] = result["projection"]
    state["budget_history"].append({"operation": "settle", "actor_id": actor_id, "before_fingerprint": before,
        "at_event_seq": len(state["events"]),
        "after_fingerprint": fingerprint(result["projection"]), "input": {"intent": deepcopy(intent), "context": deepcopy(context),
        "stage": stage, "outcome": outcome, "movement_spent_u": movement_spent_u, "execution_binding": deepcopy(execution_binding)}})
    return result


def turn(state, pack, actor_id, *, operation, token=None, round_number=None, event_id):
    from .actors import start_turn
    actor = state["actors"][actor_id]
    before = fingerprint(actor["projection"])
    if operation == "turn_start":
        actor["projection"] = start_turn(actor, pack, token, round_number, event_id)
    else:
        need(operation == "turn_end", "COMMON_TURN", "Known budget refresh operation required")
        actor["projection"] = resources.end_turn(actor["projection"], pack, hook_event_id=event_id)
    state["budget_history"].append({"operation": operation, "actor_id": actor_id, "before_fingerprint": before,
        "at_event_seq": len(state["events"]),
        "after_fingerprint": fingerprint(actor["projection"]), "input": {"token": token, "round_number": round_number, "event_id": event_id}})


def replay(state, pack, *, upto_seq=None):
    from .actors import start_turn
    projections = deepcopy(state["budget_origins"])
    prepare_fn, commit_fn, _ = _cores(pack)
    previous_seq = -1
    for row in state["budget_history"]:
        closed(row, {"operation", "actor_id", "before_fingerprint", "after_fingerprint", "at_event_seq", "input"}, "COMMON_BUDGET_HISTORY")
        need(uint(row["at_event_seq"]) and previous_seq <= row["at_event_seq"] <= len(state["events"]), "COMMON_BUDGET_HISTORY", "Ordered real event checkpoints required")
        previous_seq = row["at_event_seq"]
        if upto_seq is not None and row["at_event_seq"] > upto_seq:
            break
        aid = row["actor_id"]
        need(aid in projections and fingerprint(projections[aid]) == row["before_fingerprint"], "COMMON_BUDGET_HISTORY", "Mixed ledger order/checkpoint changed")
        inp = row["input"]
        if row["operation"] == "settle":
            closed(inp, {"intent", "context", "stage", "outcome", "movement_spent_u", "execution_binding"}, "COMMON_BUDGET_HISTORY")
            result = commit_fn(pack, projections[aid], inp["intent"], inp["context"], stage=inp["stage"], outcome=inp["outcome"],
                               movement_spent_u=inp["movement_spent_u"], execution_binding=inp["execution_binding"])
            projections[aid] = result["projection"]
        else:
            closed(inp, {"token", "round_number", "event_id"}, "COMMON_BUDGET_HISTORY")
            if row["operation"] == "turn_start":
                actor = {**state["actor_origins"][aid], "projection": projections[aid]}
                projections[aid] = start_turn(actor, pack, inp["token"], inp["round_number"], inp["event_id"])
            else:
                need(row["operation"] == "turn_end", "COMMON_BUDGET_HISTORY", "Unknown mixed ledger operation")
                projections[aid] = resources.end_turn(projections[aid], pack, hook_event_id=inp["event_id"])
        need(fingerprint(projections[aid]) == row["after_fingerprint"], "COMMON_BUDGET_HISTORY", "Settlement result differs from original shared code")
    return projections


def validate_history(state, pack):
    projections = replay(state, pack)
    for aid, projection in projections.items():
        check_projection(state["actors"][aid]["projection"], pack)
        need(exact(projection, state["actors"][aid]["projection"]), "COMMON_BUDGET_HISTORY", "Current projection differs from complete mixed ledger replay")
