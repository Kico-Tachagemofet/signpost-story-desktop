"""Pinned, bounded cost interpreter shared with BP-B. Pure quotes; never debits state.

The caller supplies BudgetContext from the authoritative state projection. Accepting
client-provided context as authority is an integration error, not authentication.
Only the six schema-listed rules run here. JSON cannot supply code or expressions.
"""
from __future__ import annotations

from collections import defaultdict
from copy import deepcopy
import hashlib
from pathlib import Path

from . import CONTRACT_VERSION, COST_INTERPRETER_VERSION
from .validator import (Issue, canonical_json, definition_content_fingerprint, fingerprint,
                        validate_document)
from .path_costs import path_prefix_cost


class CostError(ValueError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def interpreter_identity():
    return {"artifact_id": "combat.cost_interpreter", "version": COST_INTERPRETER_VERSION,
            "implementation_fingerprint": "sha256:"+hashlib.sha256(Path(__file__).read_bytes()).hexdigest()}


def interpreter_dependencies():
    """Actual direct+transitive numeric implementation units, not a self-hash."""
    return [interpreter_identity(), {"artifact_id": "combat.path_costs", "version": COST_INTERPRETER_VERSION,
            "implementation_fingerprint": "sha256:"+hashlib.sha256(Path(__file__).with_name("path_costs.py").read_bytes()).hexdigest()}]


def quote_fingerprint(quote):
    return fingerprint({key: value for key, value in quote.items() if key != "quote_fingerprint"})


def bound_costs(quote):
    """The actual positive Cost list. Zero movement has a zero binding, no paid cost."""
    keys = ("cost_id", "resource", "kind", "amount", "debit_phase", "interruption_policy", "rule_ref")
    return deepcopy([{key: binding[key] for key in keys} for binding in quote["bindings"] if binding["amount"]])


def payment_plan(quote):
    """Immutable debit instructions only; not payment events or an execution receipt."""
    return deepcopy([binding for binding in quote["bindings"] if binding["amount"]])


def _need(condition, code, message):
    if not condition:
        raise CostError(code, message)


def _eligible(grant, definition):
    rule = grant["eligibility"]
    if rule == "any_action":
        return True
    if rule == "defined_actions":
        return definition["definition_id"] in grant["allowed_action_ids"]
    if rule == "attack_only":
        return bool(set(definition["tags"]) & {"weapon_attack", "unarmed_attack", "throw_attack", "grapple_extension"})
    return "movement" in definition["tags"]


def _select_grant(grants, resource, kind, definition, selected_ids):
    candidates = [grant for grant in grants if grant["resource"] == resource and grant["kind"] == kind
                  and _eligible(grant, definition)]
    selected = [grant for grant in candidates if grant["grant_id"] in selected_ids]
    if selected:
        candidates = selected
    _need(len(candidates) == 1, "COST_RESOURCE_BINDING", "One eligible exact resource grant must be selected")
    return candidates[0]


def _movement_authorizations(path, profile, intent):
    if path is None:
        return
    actions = profile["selected_movement_actions"] if profile else []
    by_id = {action["authorization_id"]: action for action in actions}
    used = []
    for segment in path["segments"]:
        ids = segment["movement_authorization_ids"]
        _need(segment["connection_id"] is not None or not ids, "MOVEMENT_AUTHORIZATION", "Only a connection uses an action authorization")
        authorizations = [by_id.get(identity) for identity in ids]
        _need(all(authorizations), "MOVEMENT_AUTHORIZATION", "Path refers to an unselected action use")
        _need(len(authorizations) == len(segment["required_action_ids"])
              and {action["definition_id"] for action in authorizations} == set(segment["required_action_ids"]),
              "MOVEMENT_AUTHORIZATION", "Each required connection action needs its own authorization")
        for action in authorizations:
            _need(action["connection_id"] == segment["connection_id"]
                  and action["action_request_id"] == intent["request_id"]
                  and action["action_intent_fingerprint"] == fingerprint(intent)
                  and action["definition_id"] == intent["definition_id"],
                  "MOVEMENT_AUTHORIZATION", "Selected connection action belongs to a different exact intent")
        used.extend(ids)
    _need(len(used) == len(set(used)) and len(used) <= 1, "MOVEMENT_AUTHORIZATION_REUSE",
          "One action intent authorizes at most one connection use; split a multi-jump plan into actions")


def _path_request_binding(definition, intent, context):
    path, binding = context["path"], context["path_request"]
    _need((path is None) == (binding is None), "COST_PATH_BINDING", "A planned path needs its trusted original request and origin")
    if path is None:
        _need(intent["target"]["type"] != "path", "COST_PATH_BINDING", "Path-targeted action must be planned before quoting")
        return
    _need(binding["intent"] == intent and intent["target"]["type"] == "path"
          and path["identity"] == context["scene_identity"],
          "COST_PATH_BINDING", "Quoted path must belong to the unchanged original selected intent")
    origin, target = binding["origin"], intent["target"]
    if path["segments"]:
        _need(path["segments"][0]["start"] == origin and path["segments"][-1]["end"] == target["destination"],
              "COST_PATH_BINDING", "Quoted path start/end differ from the trusted origin or original destination")
        vertices = [origin, *[segment["end"] for segment in path["segments"]]]
        next_index = 0
        for waypoint in target["waypoints"]:
            found = next((index for index in range(next_index, len(vertices)) if vertices[index] == waypoint), None)
            _need(found is not None, "COST_PATH_BINDING", "Path must retain each original waypoint as an ordered segment vertex")
            next_index = found+1
    else:
        _need(origin == target["destination"] and not target["waypoints"],
              "COST_PATH_BINDING", "Empty no-op path requires the same full original Position and no waypoints")
    query = binding["navigation_query"]
    if binding["type"] == "navigation":
        _need(query is not None and query["input"]["type"] == "navigation", "COST_PATH_BINDING", "Navigation needs its actual original SceneQuery")
        request = query["input"]
        _need(query["identity"] == context["scene_identity"] and request["actor_id"] == intent["actor_id"]
              and request["start"] == origin and request["destination"] == target["destination"]
              and request["waypoints"] == target["waypoints"]
              and request["movement_profile"] == context["movement_profile"]
              and path["input_fingerprint"] == fingerprint(request),
              "COST_PATH_BINDING", "Navigation actor/origin/selection/profile/input must match the trusted original query")
    else:
        _need(query is None and "jump" in definition["tags"] and not target["waypoints"] and bool(path["segments"])
              and path["input_fingerprint"] == fingerprint(intent),
              "COST_PATH_BINDING", "Selected Jump binds one exact path-targeted intent, not a navigation input")


def _jump_cost_binding(definition, path, bindings):
    has_jump = path is not None and any(segment["movement_mode"] == "jump" for segment in path["segments"])
    if "jump" not in definition["tags"]:
        _need(not has_jump, "COST_JUMP_BINDING", "Jump traversal needs an explicitly selected Jump definition and fixed payment")
        return
    _need(path is not None and bool(path["segments"])
          and all(segment["movement_mode"] == "jump" and segment["movement_cost_u"] == 0 for segment in path["segments"]),
          "COST_JUMP_BINDING", "Quote a Jump separately from approach/departure walking; arc distance has no path-based movement fee")
    movement = [binding for binding in bindings if binding["kind"] == "movement"]
    bonus = [binding for binding in bindings if binding["kind"] == "bonus_action"]
    _need(len(movement) == len(bonus) == 1 and movement[0]["amount"] == 10000 and bonus[0]["amount"] == 1
          and all(binding["debit_phase"] == "cost_commit" and binding["interruption_policy"] == "retain_paid" for binding in movement+bonus),
          "COST_JUMP_BINDING", "Frozen Jump pays fixed 10ft movement plus one bonus at cost_commit, retained on interruption")


def make_budget_quote(definition, intent, context, *, installed_content=None):
    """Recompute from a trusted projection. Rejections never mutate inputs or spend anything.

    A serialized context or its hash does not establish where those facts came from.
    K3 must fetch it from the same engine revision; BP-B is its pure projection owner.
    """
    for document, kind in ((definition, "ActionDefinition"), (intent, "ActionIntent"), (context, "BudgetContext")):
        _need(isinstance(document, dict) and document.get("kind") == kind,
              "COST_INPUT", "A closed definition, intent and BudgetContext are required")
        issues = validate_document(document, installed_content=installed_content)
        _need(not issues, "COST_INPUT", "A quote input failed its DTO/pin validation")
    budget, identity, path = context["budget"], context["scene_identity"], context["path"]
    _need(definition["definition_id"] == intent["definition_id"]
          and definition["definition_version"] == intent["definition_version"]
          and definition["rules"] == intent["rules"] == context["rules"] == identity["rules"],
          "COST_DEFINITION_BINDING", "Cost inputs identify different pinned definitions/rules")
    _need(context["scope"] == intent["scope"] == identity["scope"]
          and budget["actor_id"] == intent["actor_id"]
          and budget["turn_token"] == intent["turn_token"]
          and context["based_on_revision"] == intent["expected_revision"]
          and identity["scene_revision"] == intent["scene_revision"],
          "COST_CONTEXT_BINDING", "Cost context is stale or belongs to a different actor/turn/scope")
    _need(budget["phase"] == "active" or "reaction" in definition["timing"],
          "COST_TURN_ENDED", "A spent/ended personal turn cannot pay own-turn action costs")
    runtime = interpreter_identity()
    if installed_content is not None:
        for unit in interpreter_dependencies():
            dependency = next((item for item in installed_content["active"]["dependencies"]
                               if item["artifact_id"] == unit["artifact_id"]), None)
            _need(dependency is not None and dependency["kind"] == "interpreter"
                  and dependency["version"] == unit["version"]
                  and dependency["content_fingerprint"] == unit["implementation_fingerprint"],
                  "COST_INTERPRETER_MISMATCH", "The exact whitelist interpreter and path-cost helper must be installed")
    _path_request_binding(definition, intent, context)
    if path:
        profile = context["movement_profile"]
        _need(profile is not None, "COST_PATH_BINDING", "Path costing needs the explicit movement profile")
        _need(path["movement_cost_u"] <= profile["remaining_movement_u"], "INSUFFICIENT_RESOURCE", "Path exceeds the projected movement budget")
        _movement_authorizations(path, profile, intent)
    grants = budget["grants"]
    grant_map = {grant["grant_id"]: grant for grant in grants}
    choices = intent["choices"]
    selected_ids = choices["resource_grant_ids"]
    _need(set(selected_ids) <= set(grant_map), "COST_RESOURCE_BINDING", "Selected resource grant does not belong to this actor budget")
    bindings = []
    for source_type, sources in (("fixed_cost", definition["costs"]), ("template", definition["cost_templates"])):
        for source in sources:
            sequence_id = None
            if source_type == "fixed_cost":
                amount, resource = source["amount"], source["resource"]
                grant = _select_grant(grants, resource, source["kind"], definition, selected_ids)
            else:
                selector, rule = source["resource_selector"], source["rule_ref"]
                stype = selector["type"]
                if stype == "attack_sequence":
                    sequence_id = choices["attack_sequence_id"]
                    sequence = next((item for item in budget["attack_sequences"] if item["sequence_id"] == sequence_id), None)
                    _need(sequence is not None and sequence["turn_token"] == budget["turn_token"]
                          and set(definition["tags"]) & set(sequence["eligible_action_tags"]),
                          "COST_ATTACK_SEQUENCE", "No eligible attack-count quota was selected")
                    grant = grant_map.get(sequence["source_action_grant_id"])
                    _need(grant is not None and grant["kind"] == "action", "COST_ATTACK_SEQUENCE", "Sequence must bind its original main-action source")
                    resource = grant["resource"]
                elif stype == "selected_grant":
                    index = selector["choice_index"]
                    _need(index < len(selected_ids), "COST_RESOURCE_BINDING", "Explicit resource-source selection is missing")
                    grant = grant_map[selected_ids[index]]
                    _need(grant["kind"] == source["kind"] and _eligible(grant, definition),
                          "COST_RESOURCE_BINDING", "Selected source cannot fund this kind of action")
                    resource = grant["resource"]
                else:
                    if stype == "actor":
                        resource = {"namespace": selector["namespace"], "resource_id": selector["resource_id"],
                                    "source_scope": "actor", "source_instance_id": intent["actor_id"]}
                    elif stype == "fixed":
                        resource = selector["resource"]
                    elif stype == "selected_slot":
                        slot = choices["spell_slot"]
                        _need(slot is not None and slot in context["slot_resources"], "COST_SLOT_BINDING", "Selected slot level/source is absent from the projected slot inventory")
                        resource = slot["resource"]
                    elif stype == "selected_item":
                        items = [item for item in context["item_resources"] if item["item_instance_id"] == choices["item_instance_id"]
                                 and definition["definition_id"] in item["allowed_definition_ids"]]
                        _need(len(items) == 1, "COST_ITEM_BINDING", "Selected item is absent, ambiguous, or cannot execute this definition")
                        resource = items[0]["resource"]
                    else:
                        raise CostError("COST_RULE_UNSUPPORTED", "Resource selector has no registered interpreter")
                    grant = _select_grant(grants, resource, source["kind"], definition, selected_ids)
                if source["calculation"] == "fixed":
                    amount = source["amount"]
                elif rule == "cost.path_movement.v1":
                    _need(path is not None, "COST_PATH_BINDING", "Actual immutable path is required, never a nominal move distance")
                    amount = path_prefix_cost(path, len(path["segments"]), 0)
                elif rule == "cost.stand_half_speed.v1":
                    _need(context["movement_speed_u"] > 0, "COST_SPEED_BINDING", "Standing needs a positive current movement speed")
                    amount = (context["movement_speed_u"]+1)//2
                elif rule in ("cost.selected_slot.v1", "cost.selected_item.v1", "cost.attack_sequence.v1"):
                    amount = 1
                else:
                    raise CostError("COST_RULE_UNSUPPORTED", "Cost rule has no registered interpreter")
            bindings.append({"cost_id": source["cost_id"], "source": source_type,
                "source_fingerprint": fingerprint(source), "resource": dict(resource), "kind": source["kind"],
                "grant_id": grant["grant_id"], "attack_sequence_id": sequence_id, "amount": amount,
                "debit_phase": source["debit_phase"], "interruption_policy": source["interruption_policy"],
                "rule_ref": source["rule_ref"]})
    _jump_cost_binding(definition, path, bindings)
    totals = defaultdict(int)
    for binding in bindings:
        key = ("sequence", binding["attack_sequence_id"]) if binding["attack_sequence_id"] else ("grant", binding["grant_id"])
        totals[key] += binding["amount"]
    for (kind, identity_key), amount in totals.items():
        resource = grant_map[identity_key] if kind == "grant" else next(item for item in budget["attack_sequences"] if item["sequence_id"] == identity_key)
        _need(amount <= resource["remaining"], "INSUFFICIENT_RESOURCE", "All costs on the same source must fit together")
    quote = {"kind": "BudgetQuote", "contract_version": CONTRACT_VERSION,
        "scope": dict(intent["scope"]), "rules": dict(intent["rules"]), "actor_id": intent["actor_id"],
        "turn_token": budget["turn_token"], "based_on_revision": context["based_on_revision"],
        "intent_fingerprint": fingerprint(intent), "definition_id": definition["definition_id"],
        "definition_version": definition["definition_version"],
        "definition_content_fingerprint": definition_content_fingerprint(definition),
        "budget_fingerprint": fingerprint(budget), "scene_identity": dict(context["scene_identity"]),
        "path_fingerprint": path["path_fingerprint"] if path is not None else None,
        "context_fingerprint": fingerprint(context), "interpreter": runtime, "bindings": bindings}
    quote["quote_id"] = "quote."+fingerprint(quote)[7:39]
    quote["quote_fingerprint"] = quote_fingerprint(quote)
    return deepcopy(quote)


def validate_budget_quote(quote, definition, intent, context, *, installed_content=None):
    try:
        expected = make_budget_quote(definition, intent, context, installed_content=installed_content)
    except CostError as exc:
        return [Issue(exc.code, "", str(exc))]
    return [] if quote == expected else [Issue("COST_QUOTE_MISMATCH", "", "Quote differs from an actual whitelist recomputation on the trusted inputs")]
