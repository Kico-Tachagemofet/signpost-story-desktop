"""Closed continuation/random-fact checks over the one engine-owned subobject."""
from service.combat_rules.validator import fingerprint
from .common import require, identity
from .randomness import FixedRandom, outcome


def errors(state, pack):
    result = []
    def check(ok, code):
        if not ok: result.append(code)
    events = {e["event_id"]: e for e in state["events"]}
    check(len(events) == len(state["events"]) and [e["seq"] for e in state["events"]] == list(range(1, len(events)+1)), "EVENT_SEQUENCE")
    check(all(e["scope"] == state["scope"] and e["rules"] == state["rules"] for e in state["events"]), "EVENT_SCOPE")
    roll_events = {e["payload"]["roll_ref"]: e for e in state["events"] if e["payload"]["type"] == "roll_recorded"}
    check(len(roll_events) == sum(e["payload"]["type"] == "roll_recorded" for e in state["events"]), "ROLL_DUPLICATE")
    check(set(roll_events) == set(state["random_facts"]), "ROLL_INVENTORY")
    for ref, fact in state["random_facts"].items():
        event = events.get(fact["event_id"])
        check(event is not None and event["payload"].get("roll_ref") == ref and event["payload"].get("result") == fact["outcome"], "ROLL_FACT_BINDING")
        value = fact["outcome"]
        faces = value.get("faces", []) if value["method"] == "d20" else [f for g in value.get("groups", []) for f in g["faces"]]
        try:
            reconstructed = outcome(FixedRandom(faces, [value["code"]] if value["method"] == "jiaobei" else []), fact["spec"])
            check(reconstructed == value, "ROLL_RECOMPUTE")
        except (KeyError, TypeError, ValueError, RuntimeError): check(False, "ROLL_RECOMPUTE")
        if "key" in fact:
            check(ref == identity("roll", [fact["root_action_id"], fact["action_id"], fact["key"]]), "ROLL_STABLE_ID")
            check(event is not None and event["payload"].get("action_id") == fact["action_id"] and event["root_action_id"] == fact["root_action_id"], "ROLL_ACTION_BINDING")
    root = state["combat"]["pending_root_action_id"]
    frames = state["frames"]
    if root is None:
        check(not frames, "ORPHAN_CONTINUATION")
        return result
    receipt = state["receipts"].get(root)
    check(receipt is not None and receipt["status"] == "pending" and bool(frames), "PENDING_CONTINUATION")
    if receipt is None or not frames: return result
    from .state import continuation_frame
    check(receipt["continuation_stack"] == [continuation_frame(f, receipt, frames[i-1]["frame_id"] if i else None) for i, f in enumerate(frames)], "CONTINUATION_COPY")
    for i, f in enumerate(frames):
        original = state["action_inputs"].get(f["action_id"])
        check(original is not None and all(f.get(k) == v for k, v in original.items()), "CONTINUATION_INPUT")
        check(f["root_action_id"] == root and f["parent_frame_id"] == (frames[i-1]["frame_id"] if i else None), "CONTINUATION_CHAIN")
        check(f["operation"] == pack.operation(f["intent"]["definition_id"]), "CONTINUATION_RESOLVER")
        records = [r for r in state["actors"][f["intent"]["actor_id"]]["projection"]["budget_records"] if r["request_id"] == f["intent"]["request_id"]]
        if f["operation"] != "end_turn":
            check(len(records) == 1 and records[0]["status"] == "pending" and records[0]["original_intent"] == f["intent"] and records[0]["original_context"] == f["context"], "CONTINUATION_BUDGET")
        check(state["cost_contexts"].get(fingerprint(f["context"])) == f["context"], "CONTINUATION_CONTEXT")
        own_paid = [p for p in receipt["paid_costs"] if events.get(p["event_id"], {}).get("request_id") == f["intent"]["request_id"]]
        check(own_paid == f["paid_costs"], "CONTINUATION_PAID")
        for key, ref in f.get("roll_ids", {}).items():
            fact = state["random_facts"].get(ref)
            check(fact is not None and fact.get("key") == key and fact.get("action_id") == f["action_id"], "CONTINUATION_ROLL")
        if f.get("attack_result") is not None:
            fact = state["random_facts"].get(f.get("roll_ids", {}).get("attack"))
            check(fact is not None and fact["outcome"] == f["attack_result"], "CONTINUATION_ATTACK")
    wids = receipt["pending_window_ids"]
    check(len(wids) == 1, "CONTINUATION_WINDOW")
    w = state["windows"].get(wids[0]) if wids else None
    check(w is not None and w["status"] == "open" and w["continuation_frame_id"] == frames[-1]["frame_id"], "CONTINUATION_WINDOW")
    if w is not None:
        top = frames[-1]
        check(top["trigger_event_id"] == w["trigger"]["event_id"] and top["phase"] == w["trigger"]["phase"], "CONTINUATION_PHASE")
        stages = {"cast": ("cost_commit", "cast_reactions"), "attack": ("after_attack_roll", "attack_result"),
                  "shield": ("after_attack_roll", "post_shield"), "sneak": ("before_damage_roll", "weapon_damage"),
                  "missile_shield": ("before_damage_roll", "resolve"), "damage": ("before_hp_commit", "damage_reactions"),
                  "opportunity": ("movement_boundary", "moving"), "ability": ("after_ability_check", "counter_result")}
        allowed_connection = top.get("waiting_trigger") == "opportunity" and top["operation"] == "layer_connection" and (top["phase"], top["step"]) == ("movement_boundary", "connection_departure")
        check(allowed_connection or stages.get(top.get("waiting_trigger")) == (top["phase"], top["step"]), "CONTINUATION_STAGE")
        check(top["outcome"] == "succeeded", "CONTINUATION_OUTCOME")
    return result


def assert_valid(state, pack):
    from .state import state_issues
    from .damage_resolution import validate_all
    found = [i.code for i in state_issues(state, pack)] + errors(state, pack) + validate_all(state, pack)
    require(not found, "NEEDS_RECOVERY", "; ".join(found[:10]))
