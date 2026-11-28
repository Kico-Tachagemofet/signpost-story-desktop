"""One event, random-fact, payment and transaction authority for both spaces."""
from copy import deepcopy

from service.combat_rules.validator import fingerprint
from service.combat_runtime.randomness import outcome
from .contracts import need, closed, exact, uint, make, document, identity

EVENT_FIELDS = {
    "combat_started": "combat_id participant_ids",
    "turn_started": "actor_id turn_token round",
    "turn_ended": "actor_id turn_token round",
    "phase_completed": "actor_id action_id phase",
    "cost_paid": "actor_id action_id cost_id grant_id kind amount",
    "roll_recorded": "actor_id action_id roll_ref spec result result_fingerprint phase",
    "movement_segment": "actor_id action_id plan_fingerprint distance_u movement_spent_u delta_cost_u spatial_profile checkpoint_fingerprint",
    "spatial_boundary_reached": "actor_id action_id plan_fingerprint boundary_type subject_id distance_u",
    "spatial_boundary_consumed": "actor_id boundary_event_id",
    "reaction_opened": "window_id subject_id",
    "reaction_responded": "window_id response_id decision",
    "attack_resolved": "actor_id target_id hit critical attack_roll_ref",
    "damage_committed": "damage_id source_actor_id target_id amount damage_type hp_before hp_after temp_before temp_after damage_roll_ref",
    "condition_applied": "effect_id target_id condition save_roll_ref source_ref",
    "condition_immune": "target_id condition source_ref",
    "condition_removed": "effect_id target_id condition reason save_roll_ref",
    "action_completed": "action_id outcome",
    "round_read_opened": "completed_round generation_id event_range",
    "round_read_choice": "operation completed_round narrative_event_id",
    "round_read_acknowledged": "completed_round",
    "combat_ended": "reason",
    "reaction_policy_changed": "actor_id definition_id policy",
    'reaction_triggered': 'actor_id action_id trigger_kind subject_id phase damage_id',
    'damage_modified': 'damage_id target_id damage_before damage_after reason_ability_id child_action_id roll_ref',
    'healing_committed': 'source_actor_id target_id hp_before hp_after healing roll_ref',
    'rule_effect_created': 'effect_id source_actor_id target_id recipe_key',
    'rule_effect_ended': 'effect_id target_id reason roll_ref',
    'rule_effect_advanced': 'effect_id target_id before_remaining after_remaining boundary',
    'region_created': 'region_id effect_id source_actor_id area_fingerprint',
    'region_triggered': 'trigger_id region_id effect_id source_actor_id target_id trigger_kind boundary_event_id damage_id scene_revision',
    'turn_hooks_settled': 'actor_id turn_token',
    'source_save_resolved': 'actor_id target_id source_definition_id ability dc success roll_ref automatic effect_id save_key selection',
    'illusion_investigated': 'actor_id effect_id roll_ref success',
    'world_effect_imported': 'effect_id target_id source_world_fingerprint',
    'death_save_resolved': 'actor_id turn_token face success crit fumble successes failures stable dead roll_ref hp_before hp_after',
    'equipment_changed': 'actor_id before_instance_ids after_instance_ids',
    'ammunition_spent': 'actor_id instance_id before_remaining after_remaining attack_roll_ref',
    'bardic_used': 'actor_id token_id original_roll_ref bardic_roll_ref amount trigger_kind',
    'hide_resolved': 'actor_id roll_ref success observer_ids dc source_ref',
    'world_stable_recovery_scheduled': 'actor_id source_id started_at_seconds recovery_at_seconds hours roll_ref',
    'world_stable_recovered': 'actor_id source_id recovered_at_seconds hp_before hp_after',
    'contact_resolved': 'source_ref surprised_actor_ids approach',
    'harpy_song_maintained': 'actor_id effect_id round',
}
EVENT_FIELDS = {k: set(v.split()) | {"type"} for k, v in EVENT_FIELDS.items()}


def check_payload(payload):
    need(type(payload) is dict and payload.get("type") in EVENT_FIELDS, "COMMON_EVENT_KIND", "Unimplemented event type")
    closed(payload, EVENT_FIELDS[payload["type"]], "COMMON_EVENT_SHAPE")
    for key in ("amount", "hp_before", "hp_after", "temp_before", "temp_after", "distance_u", "movement_spent_u", "delta_cost_u", "round", "completed_round", 'healing', 'damage_before', 'damage_after', 'before_remaining', 'after_remaining', 'dc', 'face', 'successes', 'failures'):
        if key in payload:
            need(uint(payload[key]), "COMMON_EVENT_INTEGER", "Exact integer event fact required")
    for key in ("hit", "critical", 'success', 'automatic', 'crit', 'fumble', 'stable', 'dead'):
        if key in payload:
            need(type(payload[key]) is bool, "COMMON_EVENT_BOOLEAN", "Exact boolean event fact required")


def emit(state, root_id, request_id, payload, *, receipt=None, phase=None, event_id=None):
    check_payload(payload)
    seq = len(state["events"]) + 1
    event = make("CommonCombatEvent", event_id=event_id or identity("common.event", [state["scope"], root_id, request_id, seq, payload]),
                 seq=seq, scope=state["scope"], rules=state["rules"], root_action_id=root_id, request_id=request_id, payload=payload)
    state["events"].append(event)
    if receipt is not None:
        receipt["event_range"]["last_seq"] = seq
        if phase is not None:
            receipt["executed_phases"].append({"phase": phase, "event_id": event["event_id"]})
    return event


def roll(state, receipt, frame, key, spec, provider, *, phase="attack_roll"):
    if state.get('_world_owner'):
        from .world_frames import world_roll
        return world_roll(state,receipt,frame,key,spec,provider,phase)
    need(provider is not None and callable(getattr(provider, "die", None)), "RANDOM_PROVIDER_REQUIRED", "Explicit engine/fixed random producer required")
    rid = identity("common.roll", [frame["root_action_id"], frame["action_id"], key])
    previous = state["random_facts"].get(rid)
    if previous is not None:
        need(exact(previous["spec"], spec), "ROLL_REUSE_CONFLICT", "Original random input cannot change")
        return deepcopy(previous["outcome"]), rid
    result = outcome(provider, spec)
    event = emit(state, frame["root_action_id"], frame["intent"]["request_id"], {"type": "roll_recorded", "actor_id": frame["intent"]["actor_id"],
        "action_id": frame["action_id"], "roll_ref": rid, "spec": deepcopy(spec), "result": result,
        "result_fingerprint": fingerprint(result), "phase": phase}, receipt=receipt, phase=phase)
    fact = {"spec": deepcopy(spec), "outcome": result, "event_id": event["event_id"], "actor_id": frame["intent"]["actor_id"],
            "action_id": frame["action_id"], "root_action_id": frame["root_action_id"], "key": key}
    state["random_facts"][rid] = fact
    if 'resolution' in frame: frame['resolution']['roll_ids'][key] = rid
    if receipt is not None:
        receipt["roll_refs"].append({"roll_ref": rid, "action_id": frame["action_id"], "method": result["method"],
                                     "phase": phase, "result_fingerprint": fingerprint(result), "event_id": event["event_id"]})
    return deepcopy(result), rid


def record_debits(state, receipt, frame, debits):
    for debit in debits:
        event = emit(state, receipt["action_id"], frame["intent"]["request_id"], {"type": "cost_paid", "actor_id": frame["intent"]["actor_id"],
            "action_id": frame["action_id"], "cost_id": debit["cost_id"], "grant_id": debit["grant_id"], "kind": debit["kind"], "amount": debit["amount"]}, receipt=receipt, phase=debit["debit_phase"])
        value = {"cost_id": debit["cost_id"], "grant_id": debit["grant_id"], "amount": debit["amount"], "refunded_amount": 0,
                 "paid_phase": debit["debit_phase"], "event_id": event["event_id"]}
        receipt["paid_costs"].append(value)
        frame["paid_costs"].append(deepcopy(value))


def sync(state):
    state["combat"]["budgets"] = [deepcopy(state["actors"][p["entity_id"]]["projection"]["budget"]) for p in state["combat"]["participants"]]


def continuation(frame):
    return make("CommonContinuationFrame", frame_id=frame["frame_id"], action_id=frame["action_id"], root_action_id=frame["root_action_id"],
                parent_frame_id=frame["parent_frame_id"], phase=frame["phase"], cursor=frame["cursor"], processed_event_ids=frame["processed_event_ids"])


def finish_proposal(before, after, pack, request_id, receipt, event_start):
    sync(after)
    if receipt is not None:
        receipt["revision"] = after["revision"]
        receipt["event_range"]["last_seq"] = len(after["events"])
    events = deepcopy(after["events"][event_start:])
    root = receipt["action_id"] if receipt is not None else identity("common.control", [after["scope"], request_id])
    tx = make("CommonEventTransaction", transaction_id=identity("common.tx", [after["scope"], request_id, after["revision"]]),
        scope=after["scope"], rules=pack.pin, expected_revision=before["revision"], committed_revision=after["revision"],
        root_action_id=root, request_id=request_id, before_fingerprint=fingerprint(before), after_fingerprint=fingerprint(after),
        spatial_fingerprint=fingerprint(after["spatial"]), budget_fingerprints={aid: fingerprint(a["projection"]) for aid, a in after["actors"].items()},
        events=events, receipt_after=receipt)
    proposal = {"state": after, "events": events, "receipt": deepcopy(receipt), "transaction": tx, "replayed": False,
                "stage": "common_execution_proposal_not_saved"}
    from .integrity import validate_proposal
    validate_proposal(before, proposal, pack)
    return proposal
