"""Engine-owned execution subobject and shared event/receipt construction."""
from copy import deepcopy

from service.combat_rules import CONTRACT_VERSION
from service.combat_rules.bp_b.resources import check_projection
from service.combat_rules.validator import fingerprint

from .common import require, identity, shared
from .randomness import outcome
from .transactions import validate_runtime_bundle


def emit(state, root_id, request_id, payload, *, receipt=None, phase=None, event_id=None):
    seq = len(state["events"]) + 1
    event = {"kind": "CombatEvent", "contract_version": CONTRACT_VERSION,
             "event_id": event_id or identity("event", [state["scope"], root_id, request_id, seq, payload]), "seq": seq,
             "scope": deepcopy(state["scope"]), "rules": deepcopy(state["rules"]), "root_action_id": root_id,
             "request_id": request_id, "causation_event_id": None, "payload": deepcopy(payload)}
    state["events"].append(event)
    if receipt is not None:
        receipt["event_range"]["last_seq"] = seq
        if phase is not None: receipt["executed_phases"].append({"phase": phase, "event_id": event["event_id"]})
    return event


def phase(state, receipt, frame, name):
    return emit(state, receipt["action_id"], frame["intent"]["request_id"], {"type": "phase_completed", "phase": name}, receipt=receipt, phase=name)


def roll(state, receipt, frame, key, phase_name, spec, provider):
    fact_id = identity("roll", [receipt["action_id"], frame["action_id"], key])
    old = state["random_facts"].get(fact_id)
    if old is not None:
        require(old["spec"] == spec, "ROLL_REUSE_CONFLICT", "Stable random fact changed its original input")
        frame.setdefault("roll_ids", {})[key] = fact_id
        return deepcopy(old["outcome"])
    result = outcome(provider, spec)
    payload = {"type": "roll_recorded", "roll_ref": fact_id, "action_id": frame["action_id"], "method": result["method"],
               "phase": phase_name, "result": result, "result_fingerprint": fingerprint(result),
               "producer": "engine.jiaobei" if result["method"] == "jiaobei" else "deterministic" if result["method"] == "deterministic" else "engine.dice"}
    event = emit(state, receipt["action_id"], frame["intent"]["request_id"], payload, receipt=receipt, phase=phase_name)
    receipt["roll_refs"].append({k: payload[k] for k in ("roll_ref", "action_id", "method", "phase", "result_fingerprint")} | {"event_id": event["event_id"]})
    state["random_facts"][fact_id] = {"spec": deepcopy(spec), "outcome": deepcopy(result), "event_id": event["event_id"],
                                      "key": key, "action_id": frame["action_id"], "root_action_id": receipt["action_id"]}
    frame.setdefault("roll_ids", {})[key] = fact_id
    return result


def record_debits(state, receipt, frame, debits):
    result = []
    for debit in debits:
        event = emit(state, receipt["action_id"], frame["intent"]["request_id"],
            {"type": "cost_paid", "cost_id": debit["cost_id"], "grant_id": debit["grant_id"], "amount": debit["amount"]},
            receipt=receipt, phase=debit["debit_phase"])
        paid = {"cost_id": debit["cost_id"], "grant_id": debit["grant_id"], "amount": debit["amount"],
                "refunded_amount": 0, "paid_phase": debit["debit_phase"], "event_id": event["event_id"]}
        receipt["paid_costs"].append(paid)
        frame["paid_costs"].append(deepcopy(paid))
        result.append(paid)
    return result


def sync_combat(state):
    state["combat"]["budgets"] = [deepcopy(state["actors"][p["entity_id"]]["projection"]["budget"]) for p in state["combat"]["participants"]]


def current_receipt(state):
    root = state["combat"]["pending_root_action_id"]
    return state["receipts"][root] if root is not None else None


def continuation_frame(frame, receipt, parent_id):
    return {"frame_id": frame["frame_id"], "root_action_id": receipt["action_id"], "parent_frame_id": parent_id,
            "action_id": frame["action_id"], "phase": frame["phase"], "trigger_event_id": frame["trigger_event_id"],
            "path_cursor": deepcopy(frame.get("path_cursor")), "processed_event_ids": list(frame["processed_event_ids"])}


def pause(state, receipt, frames, window):
    state["frames"] = deepcopy(frames)
    receipt["continuation_stack"] = [continuation_frame(f, receipt, frames[i-1]["frame_id"] if i else None) for i, f in enumerate(frames)]
    receipt["pending_window_ids"] = [window["window_id"]]
    receipt.update(status="pending", outcome=None, revision=state["revision"])
    state["combat"].update(phase="awaiting_reaction", pending_root_action_id=receipt["action_id"])


def state_issues(state, pack, receipt=None, transaction=None):
    require(state["format_version"] == "1.0.0" and state["rules"] == pack.pin and state["scope"] == state["scene"]["scope"] == state["combat"]["scope"],
            "RUNTIME_STATE_IDENTITY", "One engine-owned scope/version is required")
    require(state["recovery_status"] == "ready", "NEEDS_RECOVERY", "Cannot execute uncertain partial persistence")
    for actor in state["actors"].values(): check_projection(actor["projection"], pack)
    expected_budgets = [state["actors"][p["entity_id"]]["projection"]["budget"] for p in state["combat"]["participants"]]
    require(state["combat"]["budgets"] == expected_budgets, "BUDGET_PROJECTION", "Combat view must equal the single actor ledger authority")
    docs = [state["scene"], state["combat"], state["clock"], *[e["lifetime"] for e in state["effects"].values()]]
    current_issues = []
    if receipt is None: receipt = current_receipt(state)
    contexts = []
    if receipt is not None:
        # A completed end-turn intent is historical evidence, not a new request
        # to act through the round-reading barrier. Validate current lifecycle
        # separately and retain the complete state fingerprint in its transaction.
        if receipt["status"] == "completed" and state["combat"]["phase"] == "awaiting_round_read":
            current_issues = validate_runtime_bundle(docs, installed_content=pack.installation)
            docs = [d for d in docs if d["kind"] != "CombatState"]
        root = receipt["action_id"]
        windows = [w for w in state["windows"].values() if w["root_action_id"] == root]
        responses = [r for r in state["responses"].values() if r["response"]["root_action_id"] == root]
        ids = {receipt["intent"]["definition_id"]} | {o["definition_id"] for w in windows for r in w["responders"] for o in r["options"]}
        docs += [receipt, *windows, *responses, *[pack.definition(d) for d in sorted(ids)], *[e for e in state["events"] if e["root_action_id"] == root]]
        contexts = [c for c in state["cost_contexts"].values() if c["scope"] == state["scope"]]
        if transaction is not None: docs.append(transaction)
    return current_issues + validate_runtime_bundle(docs, installed_content=pack.installation, cost_contexts=contexts, continuation_history=state.get("frame_history"))


def finish_proposal(before, state, pack, request_id, receipt, event_start):
    """Return a host-ready state/events proposal; performs no persistence itself."""
    sync_combat(state)
    receipt["revision"] = state["revision"]
    new_events = state["events"][event_start:]
    receipt["event_range"]["last_seq"] = state["events"][-1]["seq"]
    bindings = [{"kind": "ActionReceipt", "object_id": receipt["action_id"], "fingerprint": fingerprint(receipt)},
                {"kind": "SceneState", "object_id": state["scope"]["scene_id"], "fingerprint": fingerprint(state["scene"])},
                {"kind": "CombatState", "object_id": state["combat"]["combat_id"], "fingerprint": fingerprint(state["combat"])},
                {"kind": "ClockState", "object_id": state["scope"]["scene_id"], "fingerprint": fingerprint(state["clock"])}]
    if receipt["status"] == "completed" and state["combat"]["phase"] == "awaiting_round_read":
        bindings = [b for b in bindings if b["kind"] != "CombatState"]
    transaction = {"kind": "EventTransaction", "contract_version": CONTRACT_VERSION,
        "transaction_id": identity("tx", [state["scope"], state["revision"], request_id]), "scope": deepcopy(state["scope"]), "rules": pack.pin,
        "expected_revision": before["revision"], "committed_revision": state["revision"], "root_action_id": receipt["action_id"], "request_id": request_id,
        "state": {"authority": "engine_state", "outer_state_schema": 7, "before_fingerprint": fingerprint(before), "after_fingerprint": fingerprint(state), "subobjects": bindings},
        "events": deepcopy(new_events), "receipt_after": deepcopy(receipt)}
    issues = state_issues(state, pack, receipt, transaction)
    require(not issues, "EXECUTION_CONTRACT", "; ".join(i.code + ":" + i.path for i in issues[:10]))
    from .damage_resolution import validate_all
    resolution_errors = validate_all(state, pack, before=before)
    require(not resolution_errors, "DAMAGE_RESOLUTION", "; ".join(resolution_errors[:10]))
    return {"state": state, "events": deepcopy(new_events), "transaction": transaction, "receipt": deepcopy(receipt), "replayed": False,
            "stage": "isolated_execution_proposal_not_saved"}
