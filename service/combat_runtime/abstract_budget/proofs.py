"""Source-bound proofs/context/cursors; never accept a client payment amount."""
from copy import deepcopy
import re

from service.combat_rules.bp_b.resources import stable_id
from service.combat_rules.validator import fingerprint, validate_document
from service.combat_runtime import abstract_space as space

from . import ACTION, PROFILE
from .contracts import (CHOICES, CONTEXT, CURSOR, INTENT, PROOF, check_projection, checked_fingerprint,
                        closed, cost_parameters, exact, need, uint)
from .installation import verified


def _spatial_integrity(proof):
    need(type(proof) is dict, "ABSTRACT_PROOF", "Original spatial proof required")
    checked_fingerprint(proof, "proof_fingerprint", "ABSTRACT_PROOF")
    need(all(uint(proof.get(k)) for k in ("displacement_u", "movement_cost_u", "start_distance_u", "end_distance_u")),
         "ABSTRACT_PROOF", "Exact integer spatial quantities required")


def source_scene(pack, scene):
    space.validate(scene)
    for record in scene["movement_records"].values():
        _spatial_integrity(record["proof"])
        need(uint(record["ordinal"]) and uint(record["reached_u"]) and type(record["prefixes"]) is list
             and all(uint(v) for v in record["prefixes"]), "ABSTRACT_CHECKPOINT", "Exact integer spatial history required")
    author = pack.source_declaration
    need(scene["scope"]["scene_id"] == author["scene_id"] and exact(scene["environment"], {"open_ground": True, "source_ref": author["source_ref"]})
         and exact({k: v["radius_u"] for k, v in scene["entities"].items()}, author["entity_radii_u"]),
         "ABSTRACT_SOURCE", "Scene facts must match the installed author declaration")
    need(author["valid_from_revision"] <= scene["revision"] <= author["valid_until_revision"],
         "ABSTRACT_SOURCE_EXPIRED", "Source declaration is not effective at this checkpoint")
    return scene


def validate_intent(pack, intent):
    closed(intent, INTENT, "ABSTRACT_INTENT")
    need(intent["kind"] == "AbstractActionIntent" and intent["contract_version"] == PROFILE
         and exact(intent["rules"], pack.pin) and intent["definition_id"] == ACTION and intent["definition_version"] == "1.0.0",
         "ABSTRACT_VERSION", "Exact installed action/profile required")
    for key in ("request_id", "actor_id", "turn_token"):
        need(isinstance(intent[key], str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}", intent[key]), "ABSTRACT_INTENT", "Stable bounded identity required")
    need(uint(intent["expected_revision"]) and uint(intent["scene_revision"]), "ABSTRACT_INTENT", "Integer revisions required")
    closed(intent["target"], {"type", "entity_ids"}, "ABSTRACT_TARGET")
    need(intent["target"]["type"] == "entities" and isinstance(intent["target"]["entity_ids"], list)
         and len(intent["target"]["entity_ids"]) == 1 and isinstance(intent["target"]["entity_ids"][0], str)
         and intent["target"]["entity_ids"][0] != intent["actor_id"], "ABSTRACT_TARGET", "One other source-backed target required")
    closed(intent["choices"], CHOICES, "ABSTRACT_CHOICES")
    need(all(v is None for k, v in intent["choices"].items() if k != "resource_grant_ids") and exact(intent["choices"]["resource_grant_ids"], []),
         "ABSTRACT_CHOICES", "Movement resource is selected from the actor, not client grants or amounts")
    need(exact(intent["order"], {"plan_id": None, "step_index": 0, "previous_action_id": None}), "ABSTRACT_INTENT", "One root movement required")
    closed(intent["movement"], {"direction", "displacement_u"}, "ABSTRACT_CLIENT_AMOUNT")
    need(intent["movement"]["direction"] in ("approach", "withdraw") and uint(intent["movement"]["displacement_u"])
         and intent["movement"]["displacement_u"] > 0, "ABSTRACT_INTENT", "Bounded positive movement intention required")


def make_intent(pack, projection, scene, *, request_id, actor_id, target_id, direction, displacement_u, state_revision):
    verified(pack); check_projection(projection, pack); source_scene(pack, scene)
    value = {"kind": "AbstractActionIntent", "contract_version": PROFILE, "request_id": request_id, "scope": deepcopy(scene["scope"]),
             "actor_id": actor_id, "turn_token": projection["budget"]["turn_token"], "expected_revision": state_revision,
             "scene_revision": scene["revision"], "rules": pack.pin, "definition_id": ACTION, "definition_version": "1.0.0",
             "target": {"type": "entities", "entity_ids": [target_id]},
             "choices": {"weapon_instance_id": None, "item_instance_id": None, "spell_slot": None, "resource_grant_ids": [], "attack_sequence_id": None},
             "order": {"plan_id": None, "step_index": 0, "previous_action_id": None},
             "movement": {"direction": direction, "displacement_u": displacement_u}}
    validate_intent(pack, value)
    need(actor_id == projection["budget"]["actor_id"] and exact(projection["scope"], scene["scope"]), "ABSTRACT_SCOPE", "Actor ledger scope must match")
    return value


def cost_proof(pack, scene, intent):
    validate_intent(pack, intent); source_scene(pack, scene)
    need(exact(scene["scope"], intent["scope"]) and scene["revision"] == intent["scene_revision"], "ABSTRACT_STALE", "Original source scope/revision differs")
    need(intent["request_id"] not in scene["movement_records"], "ABSTRACT_REPLAY", "Prepare from the original request/context, not a fresh plan after execution")
    target = intent["target"]["entity_ids"][0]
    spatial = space.plan_movement(scene, intent["actor_id"], target, intent["movement"]["displacement_u"],
                                  direction=intent["movement"]["direction"], request_id=intent["request_id"])
    public = {**space.identity(scene, intent["actor_id"]), "rules": pack.pin}
    total = spatial["movement_cost_u"]
    proof = {"kind": "AbstractCostProof", "contract_version": PROFILE, "rules": pack.pin, "scope": deepcopy(scene["scope"]),
             "intent_fingerprint": fingerprint(intent), "actor_id": intent["actor_id"], "target_id": target,
             "authority_before_fingerprint": fingerprint(scene), "public_identity": public,
             "source_declaration_fingerprint": fingerprint(pack.source_declaration), "spatial_proof": spatial,
             "segments": [{"segment_id": "open.segment.0", "distance_u": spatial["displacement_u"], "cost_u": total, "boundaries": []}],
             "distance_u": spatial["displacement_u"], "movement_cost_u": total}
    proof["proof_fingerprint"] = fingerprint(proof)
    return proof


def make_context(pack, projection, intent, scene):
    verified(pack); check_projection(projection, pack)
    proof = cost_proof(pack, scene, intent)
    value = {"kind": "AbstractBudgetContext", "contract_version": PROFILE,
             "context_id": stable_id("abstract.context", [intent["scope"], intent["expected_revision"], projection["budget"], proof]),
             "scope": deepcopy(intent["scope"]), "rules": pack.pin, "based_on_revision": intent["expected_revision"],
             "budget": deepcopy(projection["budget"]), "scene_identity": deepcopy(proof["public_identity"]),
             "path": None, "path_request": None, "movement_speed_u": projection["movement_speed_u"],
             "slot_resources": deepcopy(projection["slot_resources"]), "item_resources": deepcopy(projection["item_resources"]),
             "movement_profile": None, "authority_scene": deepcopy(scene), "proof": proof}
    validate_context(pack, intent, value)
    return value


def validate_context(pack, intent, context):
    validate_intent(pack, intent)
    closed(context, CONTEXT, "ABSTRACT_CONTEXT")
    cost_parameters(context, "ABSTRACT_CONTEXT")
    need(context["kind"] == "AbstractBudgetContext" and context["contract_version"] == PROFILE and exact(context["rules"], pack.pin)
         and exact(context["scope"], intent["scope"]) and uint(context["based_on_revision"])
         and context["based_on_revision"] == intent["expected_revision"],
         "ABSTRACT_CONTEXT", "One exact source/profile/revision context required")
    need(context["path"] is context["path_request"] is context["movement_profile"] is None,
         "ABSTRACT_GEOMETRY", "Abstract proof cannot claim BQ geometry/path")
    need(not validate_document(context["budget"]) and context["budget"]["actor_id"] == intent["actor_id"]
         and context["budget"]["turn_token"] == intent["turn_token"], "ABSTRACT_CONTEXT", "Real actor budget identity required")
    closed(context["proof"], PROOF, "ABSTRACT_PROOF")
    proof = context["proof"]
    checked_fingerprint(proof, "proof_fingerprint", "ABSTRACT_PROOF")
    _spatial_integrity(proof["spatial_proof"])
    need(uint(proof["distance_u"]) and uint(proof["movement_cost_u"]) and type(proof["segments"]) is list
         and all(type(segment) is dict and uint(segment.get("distance_u")) and uint(segment.get("cost_u")) for segment in proof["segments"]),
         "ABSTRACT_PROOF", "Exact integer proof distances and segment costs required")
    expected = cost_proof(pack, context["authority_scene"], intent)
    need(exact(proof, expected) and exact(context["scene_identity"], expected["public_identity"]),
         "ABSTRACT_PROOF", "Quote requires a recomputed installed-source movement proof")
    need(context["context_id"] == stable_id("abstract.context", [intent["scope"], intent["expected_revision"], context["budget"], expected]),
         "ABSTRACT_CONTEXT", "Context identity differs from original proof/budget")
    return context


def _checkpoint(context, prefixes):
    result = deepcopy(context["authority_scene"])
    for reached in prefixes:
        result = space.apply_movement_prefix(result, context["proof"]["spatial_proof"], reached)
    return result


def _cursor_value(pack, intent, context, prefixes):
    proof = context["proof"]
    need(isinstance(prefixes, list) and all(uint(v) and 0 < v <= proof["distance_u"] for v in prefixes)
         and all(a < b for a, b in zip(prefixes, prefixes[1:])), "ABSTRACT_CURSOR", "Monotonic reached prefixes required")
    checkpoint = _checkpoint(context, prefixes)
    reached = prefixes[-1] if prefixes else 0
    spatial_record = checkpoint["movement_records"].get(intent["request_id"])
    value = {"kind": "AbstractMovementCursor", "contract_version": PROFILE, "rules": pack.pin, "scope": deepcopy(intent["scope"]),
             "request_id": intent["request_id"], "proof_fingerprint": proof["proof_fingerprint"], "prefixes": deepcopy(prefixes),
             "segment_index": 1 if reached == proof["distance_u"] else 0, "offset_u": 0 if reached == proof["distance_u"] else reached,
             "distance_u": reached, "movement_spent_u": reached, "processed_boundary_event_ids": [],
             "spatial_record_fingerprint": fingerprint(spatial_record) if spatial_record else None,
             "authority_checkpoint_fingerprint": fingerprint(checkpoint)}
    value["cursor_fingerprint"] = fingerprint(value)
    return value


def validate_cursor(pack, intent, context, cursor, current_scene, *, exact_current):
    closed(cursor, CURSOR, "ABSTRACT_CURSOR")
    checked_fingerprint(cursor, "cursor_fingerprint", "ABSTRACT_CURSOR")
    need(all(uint(cursor[k]) for k in ("segment_index", "offset_u", "distance_u", "movement_spent_u")),
         "ABSTRACT_CURSOR", "Exact integer cursor position and payment required")
    source_scene(pack, current_scene)
    need(exact(current_scene["scope"], intent["scope"]), "ABSTRACT_SCOPE", "Current authority belongs to this exact scope")
    expected = _cursor_value(pack, intent, context, cursor["prefixes"])
    need(exact(cursor, expected), "ABSTRACT_CURSOR", "Cursor must bind the exact proof, reached position, fee and checkpoint")
    current = current_scene["movement_records"].get(intent["request_id"])
    if current is None:
        need(not cursor["prefixes"] and exact(current_scene, context["authority_scene"]), "ABSTRACT_CHECKPOINT", "Original authority required before movement")
    else:
        prefixes = current["prefixes"]
        need(exact(current["proof"], context["proof"]["spatial_proof"])
             and exact(prefixes[:len(cursor["prefixes"])], cursor["prefixes"]), "ABSTRACT_CHECKPOINT", "Current authority must retain this exact original progress")
        if exact_current:
            need(exact(prefixes, cursor["prefixes"]), "ABSTRACT_CHECKPOINT", "Current movement checkpoint and claimed cursor differ")
    return cursor


def make_cursor(pack, intent, context, current_scene):
    verified(pack); validate_context(pack, intent, context); source_scene(pack, current_scene)
    record = current_scene["movement_records"].get(intent["request_id"])
    cursor = _cursor_value(pack, intent, context, record["prefixes"] if record else [])
    return validate_cursor(pack, intent, context, cursor, current_scene, exact_current=True)
