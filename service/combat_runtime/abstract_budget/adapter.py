"""New proof-derived quote, same pinned prepare/commit/resume code objects.

The fixed private binding table never mutates the original module. No API
accepts an arbitrary quote, a payment amount, code or a function selector.
"""
from copy import deepcopy
from types import FunctionType

from service.combat_rules.bp_b import budget as legacy
from service.combat_rules.costs import quote_fingerprint
from service.combat_rules.validator import definition_content_fingerprint, fingerprint

from . import ACTION, PROFILE, RULE
from .contracts import (BINDING, QUOTE, RECORD, check_projection, checked_fingerprint, closed,
                        context_projection, exact, need, uint)
from .installation import verified
from .proofs import (make_context, make_cursor, make_intent, source_scene, validate_context, validate_cursor)

_SHARED_KEYS = ("prepare_budget", "commit_budget", "resume_budget", "make_budget_quote", "check_projection", "_preconditions",
                "_apply_operation", "_cursor_progress", "bind_nested_reaction", "STAGES", "OUTCOMES", "need", "fingerprint", "deepcopy", "bound_costs")
_SHARED_OBJECTS = {name: legacy.__dict__[name] for name in _SHARED_KEYS}
_SHARED_CODES = {name: value.__code__ for name, value in _SHARED_OBJECTS.items() if hasattr(value, "__code__")}


def shared_identity():
    need(all(legacy.__dict__.get(name) is value for name, value in _SHARED_OBJECTS.items())
         and all(legacy.__dict__[name].__code__ is code for name, code in _SHARED_CODES.items()),
         "ABSTRACT_SHARED_BINDING", "Original shared globals/code identity changed")
    return {"module_globals_unchanged": True, "functions": sorted(_SHARED_CODES)}


def _quote(pack, definition, intent, context, *, installed_content):
    verified(pack); shared_identity(); validate_context(pack, intent, context)
    need(exact(installed_content, pack.installation) and exact(definition, pack.definition(ACTION)),
         "ABSTRACT_INSTALLATION", "Quote must use the selected physical profile definition")
    budget = context["budget"]
    need(budget["phase"] == "active", "COST_TURN_ENDED", "Active personal turn required")
    resource = {"namespace": "turn", "resource_id": "movement", "source_scope": "actor", "source_instance_id": intent["actor_id"]}
    grants = [g for g in budget["grants"] if exact(g["resource"], resource) and g["kind"] == "movement" and g["eligibility"] in ("movement_only", "any_action")]
    need(len(grants) == 1, "COST_RESOURCE_BINDING", "One real actor movement grant required")
    amount = context["proof"]["movement_cost_u"]
    need(uint(amount) and 0 < amount <= grants[0]["remaining"], "INSUFFICIENT_RESOURCE", "The entire proof must fit the original movement grant")
    template = definition["cost_templates"][0]
    binding = {"cost_id": template["cost_id"], "source": "template", "source_fingerprint": fingerprint(template), "resource": resource,
               "kind": "movement", "grant_id": grants[0]["grant_id"], "attack_sequence_id": None, "amount": amount,
               "debit_phase": "movement_boundary", "interruption_policy": "retain_paid", "rule_ref": RULE}
    closed(binding, BINDING, "ABSTRACT_QUOTE")
    value = {"kind": "AbstractBudgetQuote", "contract_version": PROFILE, "scope": deepcopy(intent["scope"]), "rules": pack.pin,
             "actor_id": intent["actor_id"], "turn_token": intent["turn_token"], "based_on_revision": context["based_on_revision"],
             "intent_fingerprint": fingerprint(intent), "definition_id": ACTION, "definition_version": "1.0.0",
             "definition_content_fingerprint": definition_content_fingerprint(definition), "budget_fingerprint": fingerprint(budget),
             "scene_identity": deepcopy(context["scene_identity"]), "path_fingerprint": None, "context_fingerprint": fingerprint(context),
             "interpreter": {"artifact_id": "abstract.adapter.py", "version": PROFILE,
                             "implementation_fingerprint": pack.installation["artifacts"]["abstract.adapter.py"]},
             "bindings": [binding], "proof_fingerprint": context["proof"]["proof_fingerprint"]}
    value["quote_id"] = "abstract.quote." + fingerprint(value)[7:39]
    value["quote_fingerprint"] = quote_fingerprint(value)
    closed(value, QUOTE, "ABSTRACT_QUOTE")
    return value


def _cores(pack):
    """Fixed table only: no function/selector parameter and no global patch."""
    verified(pack); shared_identity()
    def quote(definition, intent, context, *, installed_content=None):
        return _quote(pack, definition, intent, context, installed_content=installed_content)
    prepare_globals = dict(legacy.__dict__)
    prepare_globals["make_budget_quote"] = quote
    prepare = FunctionType(_SHARED_CODES["prepare_budget"], prepare_globals, "prepare_abstract_budget",
                           _SHARED_OBJECTS["prepare_budget"].__defaults__)
    prepare.__kwdefaults__ = deepcopy(_SHARED_OBJECTS["prepare_budget"].__kwdefaults__)
    commit_globals = dict(legacy.__dict__)
    commit_globals["prepare_budget"] = prepare
    commit = FunctionType(_SHARED_CODES["commit_budget"], commit_globals, "commit_abstract_budget",
                          _SHARED_OBJECTS["commit_budget"].__defaults__)
    commit.__kwdefaults__ = deepcopy(_SHARED_OBJECTS["commit_budget"].__kwdefaults__)
    resume_globals = dict(legacy.__dict__)
    resume_globals["commit_budget"] = commit
    resume = FunctionType(_SHARED_CODES["resume_budget"], resume_globals, "resume_abstract_budget",
                          _SHARED_OBJECTS["resume_budget"].__defaults__)
    resume.__kwdefaults__ = deepcopy(_SHARED_OBJECTS["resume_budget"].__kwdefaults__)
    need(prepare.__code__ is legacy.prepare_budget.__code__ and commit.__code__ is legacy.commit_budget.__code__
         and resume.__code__ is legacy.resume_budget.__code__, "ABSTRACT_SHARED_BINDING", "Actual settlement code objects must be shared")
    return {"prepare": prepare, "commit": commit, "resume": resume}


def binding_audit(pack):
    one, two = _cores(pack), _cores(pack)
    return {"shared_identity": shared_identity(),
            "same_code_objects": {k: one[k].__code__ is getattr(legacy, k+"_budget").__code__ for k in one},
            "private_globals_distinct": all(one[k].__globals__ is not two[k].__globals__ and one[k].__globals__ is not legacy.__dict__ for k in one),
            "fixed_prepare_bindings": sorted(k for k in _SHARED_KEYS if one["prepare"].__globals__[k] is not legacy.__dict__[k]),
            "fixed_commit_bindings": sorted(k for k in _SHARED_KEYS if one["commit"].__globals__[k] is not legacy.__dict__[k]),
            "fixed_resume_bindings": sorted(k for k in _SHARED_KEYS if one["resume"].__globals__[k] is not legacy.__dict__[k])}


def _check_records(pack, projection, current_scene, cores):
    """Validate every new record, including replay no-ops and historical facts."""
    check_projection(projection, pack)
    previous_budget = None
    for record in projection["budget_records"]:
        closed(record, RECORD, "ABSTRACT_RECORD")
        original_context, intent = record["original_context"], record["original_intent"]
        validate_context(pack, intent, original_context)
        need(record["intent_fingerprint"] == fingerprint(intent) and record["context_fingerprint"] == fingerprint(original_context),
             "ABSTRACT_RECORD", "Saved identities must hash the actual typed original payloads")
        need(type(record["operation_applied"]) is bool and uint(record["movement_spent_u"])
             and all(type(record[k]) is dict and all(type(key) is str and uint(value) for key, value in record[k].items())
                     for k in ("paid", "refunds")), "ABSTRACT_RECORD", "Exact boolean operation and integer payment fields required")
        quote = record["quote"]
        closed(quote, QUOTE, "ABSTRACT_QUOTE")
        checked_fingerprint(quote, "quote_fingerprint", "ABSTRACT_QUOTE")
        need(type(quote["bindings"]) is list and len(quote["bindings"]) == 1, "ABSTRACT_QUOTE", "One source-derived cost binding required")
        for binding in quote["bindings"]:
            closed(binding, BINDING, "ABSTRACT_QUOTE")
            need(uint(binding["amount"]) and binding["amount"] > 0, "ABSTRACT_QUOTE", "Exact positive integer binding amount required")
        basis = deepcopy(record["original_basis"])
        expected_basis = set(projection) - {"budget_records", "refresh_records"}
        closed(basis, expected_basis, "ABSTRACT_RECORD")
        basis.update(budget_records=[], refresh_records=[])
        check_projection(basis, pack)
        context_projection(original_context, basis)
        need(exact(basis["scope"], projection["scope"])
             and record["request_id"] == intent["request_id"] and record["path_cursor"] is None
             and record["nested"] is None and exact(record["nested_budget_updates"], []), "ABSTRACT_RECORD", "Original exact basis and this profile's movement-only record required")
        if previous_budget is not None:
            need(exact(basis["budget"], previous_budget), "ABSTRACT_RECORD", "Movement record basis skipped or changed an earlier paid budget")
        closed(record["execution"], {"root_action_id", "action_id", "frame_id"}, "ABSTRACT_RECORD")
        need(all(isinstance(v, str) and v for v in record["execution"].values()), "ABSTRACT_RECORD", "Stable execution identities required")
        progress = record["abstract_progress"]
        closed(progress, {"profile", "cursor", "steps"}, "ABSTRACT_RECORD")
        need(progress["profile"] == PROFILE and isinstance(progress["steps"], list) and progress["steps"], "ABSTRACT_RECORD", "Original settlement stages required")
        validate_cursor(pack, intent, original_context, progress["cursor"], current_scene, exact_current=False)
        replay = {"projection": basis}
        prefixes = []
        for index, step in enumerate(progress["steps"]):
            closed(step, {"stage", "outcome", "cursor"}, "ABSTRACT_RECORD")
            need(step["stage"] in legacy.STAGES and step["outcome"] in legacy.OUTCOMES, "ABSTRACT_RECORD", "Known common settlement stages required")
            cursor = validate_cursor(pack, intent, original_context, step["cursor"], current_scene, exact_current=False)
            need(exact(cursor["prefixes"][:len(prefixes)], prefixes), "ABSTRACT_RECORD", "Historical progress cannot regress or change its consumed prefixes")
            if index == 0:
                need(step["stage"] == "cost_commit" and not cursor["prefixes"], "ABSTRACT_RECORD", "Movement begins with zero-progress cost_commit")
            replay = cores["commit"](pack, replay["projection"], intent, original_context, stage=step["stage"], outcome=step["outcome"],
                                     movement_spent_u=cursor["movement_spent_u"], execution_binding=record["execution"])
            prefixes = cursor["prefixes"]
        expected = replay["record"]
        need(exact({k: v for k, v in record.items() if k != "abstract_progress"}, expected)
             and exact(progress["cursor"], progress["steps"][-1]["cursor"]), "ABSTRACT_RECORD", "Saved record differs from exact common-loop recomputation")
        previous_budget = replay["projection"]["budget"]
    if previous_budget is not None:
        need(exact(projection["budget"], previous_budget), "ABSTRACT_RECORD", "Current budget differs from its last verified settlement")


def _entry(pack, projection, intent, context, current_scene, current_state_revision):
    verified(pack); shared_identity(); check_projection(projection, pack)
    validate_context(pack, intent, context); source_scene(pack, current_scene)
    need(uint(current_state_revision) and current_state_revision >= intent["expected_revision"], "ABSTRACT_STALE", "Current engine revision cannot predate the original request")
    need(exact(projection["scope"], current_scene["scope"]) and exact(current_scene["scope"], intent["scope"])
         and projection["budget"]["actor_id"] == intent["actor_id"],
         "ABSTRACT_SCOPE", "Actual actor/authority scope required")
    old = next((r for r in projection["budget_records"] if r["request_id"] == intent["request_id"]), None)
    if old is None:
        context_projection(context, projection)
        need(current_state_revision == intent["expected_revision"] and exact(current_scene, context["authority_scene"]),
             "ABSTRACT_STALE", "New action must be prepared from the same current authority/revision")
    cores = _cores(pack)
    _check_records(pack, projection, current_scene, cores)
    return cores, old


def prepare(pack, projection, intent, context, *, current_scene, current_state_revision):
    cores, old = _entry(pack, projection, intent, context, current_scene, current_state_revision)
    need(old is None, "ABSTRACT_REPLAY", "Known requests use their original receipt/continuation")
    return cores["prepare"](pack, projection, intent, context)


def _settle(pack, projection, intent, context, *, cursor, current_scene, current_state_revision,
            stage="cost_commit", outcome="succeeded", execution_binding=None, resuming=False):
    cores, old = _entry(pack, projection, intent, context, current_scene, current_state_revision)
    validate_cursor(pack, intent, context, cursor, current_scene, exact_current=True)
    if old is None:
        need(stage == "cost_commit" and cursor["distance_u"] == 0, "ABSTRACT_STAGE", "New movement starts with its zero checkpoint")
    else:
        old_cursor = old["abstract_progress"]["cursor"]
        need(exact(cursor["prefixes"][:len(old_cursor["prefixes"])], old_cursor["prefixes"]), "ABSTRACT_CURSOR", "Preserve previously reached/paid spatial prefixes")
    need(stage != "cost_commit" or cursor["distance_u"] == 0, "ABSTRACT_STAGE", "Initial stage cannot claim movement progress")
    need(not (stage == "finalize" and outcome == "succeeded") or cursor["distance_u"] == context["proof"]["distance_u"],
         "ABSTRACT_STAGE", "Successful movement reaches its exact source-proved end")
    if resuming:
        result = cores["resume"](pack, projection, intent["request_id"], stage=stage, outcome=outcome,
                                 movement_spent_u=cursor["movement_spent_u"])
    else:
        result = cores["commit"](pack, projection, intent, context, stage=stage, outcome=outcome,
                                 movement_spent_u=cursor["movement_spent_u"], execution_binding=execution_binding)
    if result["mechanical_commit_required"]:
        record = next(r for r in result["projection"]["budget_records"] if r["request_id"] == intent["request_id"])
        steps = deepcopy(old["abstract_progress"]["steps"]) if old else []
        steps.append({"stage": stage, "outcome": outcome, "cursor": deepcopy(cursor)})
        record["abstract_progress"] = {"profile": PROFILE, "cursor": deepcopy(cursor), "steps": steps}
        result["record"] = deepcopy(record)
    _check_records(pack, result["projection"], current_scene, cores)
    shared_identity()
    return result


def commit(pack, projection, intent, context, *, cursor, current_scene, current_state_revision,
           stage="cost_commit", outcome="succeeded", execution_binding=None):
    return _settle(pack, projection, intent, context, cursor=cursor, current_scene=current_scene,
                   current_state_revision=current_state_revision, stage=stage, outcome=outcome, execution_binding=execution_binding)


def resume(pack, projection, request_id, *, cursor, current_scene, current_state_revision,
           stage="movement_boundary", outcome="succeeded"):
    verified(pack); shared_identity(); check_projection(projection, pack)
    record = next((r for r in projection["budget_records"] if r["request_id"] == request_id), None)
    need(record is not None, "UNKNOWN_BUDGET_REQUEST", "Persisted original request required")
    closed(record, RECORD, "ABSTRACT_RECORD")
    return _settle(pack, projection, record["original_intent"], record["original_context"], cursor=cursor,
                   current_scene=current_scene, current_state_revision=current_state_revision, stage=stage, outcome=outcome, resuming=True)
