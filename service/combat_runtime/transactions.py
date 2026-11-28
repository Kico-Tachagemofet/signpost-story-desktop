"""Approved runtime.transaction.1.0.0 semantics over unchanged wire v1.1.

All original shape/semantic checks still run. Only the blanket transaction
request-equality predicate is replaced, after independently proving the complete
root/response/ordered-continuation identity. Root/child payments stay distinct.
"""
from service.combat_rules import CONTRACT_VERSION
from service.combat_rules.validator import Issue, validate_bundle

from . import TRANSACTION_POLICY_VERSION


def _walk(value):
    if isinstance(value, dict):
        yield value
        for v in value.values(): yield from _walk(v)
    elif isinstance(value, list):
        for v in value: yield from _walk(v)


def validate_runtime_bundle(documents, *, installed_content, cost_contexts=None, continuation_history=None):
    issues = validate_bundle(documents, installed_content=installed_content, cost_contexts=cost_contexts)
    rejected = [i for i in issues if i.code == "TRANSACTION_EVENT_IDENTITY"]
    if not rejected: return issues
    extra = []
    nodes = [x for x in _walk(documents) if x.get("contract_version") == CONTRACT_VERSION]
    receipts = {x["action_id"]: x for x in nodes if x.get("kind") == "ActionReceipt"}
    windows = {x["window_id"]: x for x in nodes if x.get("kind") == "ReactionWindow"}
    responses = {x["response"]["response_id"]: x for x in nodes if x.get("kind") == "ReactionResponseReceipt"}
    events = {x["event_id"]: x for x in nodes if x.get("kind") == "CombatEvent"}
    history = continuation_history or {}

    def check(condition, message):
        if not condition: extra.append(Issue("TRANSACTION_EVENT_IDENTITY", "/runtime_transaction_policy", message))

    for tx in (x for x in documents if x.get("kind") == "EventTransaction"):
        owner = receipts.get(tx["root_action_id"])
        check(owner is not None, "Mixed request transaction needs its exact original root receipt")
        if owner is None: continue
        root_request = owner["intent"]["request_id"]
        root_history = history.get(owner["action_id"])
        check(isinstance(root_history, dict) and root_history.get("policy_version") == TRANSACTION_POLICY_VERSION,
              "Mixed request execution needs the pinned continuation policy/history")
        if not isinstance(root_history, dict): continue
        frames = root_history.get("frames", {})
        root_frames = [f for f in frames.values() if f.get("parent_frame_id") is None]
        check(len(root_frames) == 1 and root_frames[0].get("request_id") == root_request
              and root_frames[0].get("action_id") == owner["action_id"], "Exactly one original root frame required")
        legal = {root_request: None}
        for wid, window in windows.items():
            if window["root_action_id"] != owner["action_id"] or window["status"] != "closed": continue
            response = window["selected_response"]
            rid = response["response_id"]
            close = events.get(window["closed_event_id"])
            rr = responses.get(rid)
            valid = (rr is not None and rr["response"] == response and close is not None
                     and close["request_id"] == rid and close["root_action_id"] == owner["action_id"]
                     and close["scope"] == tx["scope"] and close["rules"] == tx["rules"]
                     and close["seq"] > window["opened_seq"]
                     and close["payload"] == {"type": "reaction_responded", "window_id": wid, "response_id": rid, "decision": response["decision"]})
            check(valid, "Nonroot request needs its actual independently receipted closing event")
            if valid: legal[rid] = window
        check(tx["request_id"] in legal, "Outer command is neither this root request nor a real closed response")
        if tx["request_id"] != root_request and tx["request_id"] in legal:
            own_window = legal[tx["request_id"]]
            check(own_window["closed_event_id"] in {e["event_id"] for e in tx["events"]},
                  "Response command transaction must actually close its matching window in this batch")
        for frame_id, f in frames.items():
            check(f.get("frame_id") == frame_id and f.get("root_action_id") == owner["action_id"], "Continuation frame escaped this root")
            parent = f.get("parent_frame_id")
            if parent is None: continue
            seen, current = {frame_id}, parent
            while current is not None and current in frames and current not in seen:
                seen.add(current)
                current = frames[current].get("parent_frame_id")
            check(current is None, "Continuation history is cyclic or has a missing ancestor")
            w = windows.get(f.get("parent_window_id"))
            check(w is not None and parent in frames and w["continuation_frame_id"] == parent
                  and w["status"] == "closed" and w["selected_response"]["decision"] == "accept"
                  and w["selected_response"]["response_id"] == f.get("request_id"), "Child frame needs its exact accepted parent window")
        for event in tx["events"]:
            check(all(event[k] == tx[k] for k in ("scope", "rules", "root_action_id")), "Scope/rules/root equality is never relaxed")
            rid = event["request_id"]
            check(rid in legal, "Foreign request ID is not a continuation credential")
            if rid not in legal: continue
            window = legal[rid]
            if window is not None:
                close = events[window["closed_event_id"]]
                check(event["seq"] > window["opened_seq"], "Response facts cannot predate their opening")
                if event["payload"]["type"] not in ("cost_paid", "reaction_responded"):
                    check(event["seq"] > close["seq"], "A child cannot roll/apply effects before its actual accepted close")
                if event["payload"]["type"] != "reaction_responded":
                    check(window["selected_response"]["decision"] == "accept", "Declined response cannot execute mechanics")
            for blocked in windows.values():
                if blocked["root_action_id"] != owner["action_id"]: continue
                parent = frames.get(blocked["continuation_frame_id"])
                if parent is None: check(False, "Window has no real continuation frame"); continue
                if parent.get("request_id") != rid: continue
                end = events.get(blocked.get("closed_event_id"))
                if event["seq"] > blocked["opened_seq"]:
                    check(end is not None and event["seq"] > end["seq"], "Paused parent cannot resume before its corresponding window closes")
    if extra: return issues + extra
    return [i for i in issues if i.code != "TRANSACTION_EVENT_IDENTITY"]
