"""Closed replay checks over events, shared budgets, spatial progress and sources."""
from copy import deepcopy

from service.combat_rules.validator import fingerprint
from service.combat_runtime.randomness import outcome, FixedRandom
from service.combat_runtime import actors as old_actors, bridge as old_bridge
from . import RUNTIME_VERSION, EXECUTION_PROFILE, ABSTRACT_PROFILE
from .contracts import need, exact, closed, uint, document, identity
from .installation import verified
from . import budget, space, actors
from .state import check_payload, continuation
from .effects import damage_notation

MUTABLE_BODY = {"hp", "temp_hp", "conditions"}


def _origins(state, pack):
    need(set(state["actors"]) == set(state["actor_origins"]) == set(state["budget_origins"]), "COMMON_ACTOR_ORIGIN", "Complete fixed actor origins required")
    expected_actors = {}
    for aid, origin in state["actor_origins"].items():
        actors.validate(origin, pack); actors.validate(state["actors"][aid], pack)
        need(exact(origin["source"], state["actors"][aid]["source"])
             and exact(origin["projection"], state["budget_origins"][aid]), "COMMON_ACTOR_ORIGIN", "Actor/budget source origin changed")
        need(exact({k: v for k, v in origin["body"].items() if k not in MUTABLE_BODY},
                   {k: v for k, v in state["actors"][aid]["body"].items() if k not in MUTABLE_BODY}), "COMMON_ACTOR_ORIGIN", "Immutable source body/equipment changed")
        if origin["source"]["kind"] == "creature":
            expected = actors.ghoul(aid, pack, state["scope"], state["combat"]["combat_id"])
        else:
            p = origin["source"]["profile"]
            need(p["actor_id"] == aid and exact(origin["body"]["abilities"], {k: (v - 10)//2 for k, v in p["abilities"].items()}), "COMMON_ACTOR_ORIGIN", "PC ability source differs")
            expected = old_actors.pc_actor(p, pack, scope=state["scope"], combat_id=state["combat"]["combat_id"],
                turn_token=identity("common.turn", [state["combat"]["combat_id"], 1, aid]), body=origin["body"])
        expected_actors[aid] = expected
    imported = state["initial_resource_import"]
    closed(imported, {"party", "links", "report"}, "COMMON_RESOURCE_IMPORT")
    report = old_bridge.import_resources(expected_actors, imported["party"], imported["links"], pack)
    need(exact(report, imported["report"]) and exact(expected_actors, state["actor_origins"]), "COMMON_ACTOR_ORIGIN", "Initial source/resource import differs from explicit frozen host inputs")


def _events(state, pack):
    events = {}
    for index, event in enumerate(state["events"], 1):
        document(event, "CommonCombatEvent"); check_payload(event["payload"])
        need(event["seq"] == index and event["event_id"] not in events and exact(event["scope"], state["scope"])
             and exact(event["rules"], pack.pin), "COMMON_EVENT_SEQUENCE", "Exact unique event sequence/scope required")
        events[event["event_id"]] = event
    return events


def _random(state, events):
    rolled = {e["payload"]["roll_ref"]: e for e in events.values() if e["payload"]["type"] == "roll_recorded"}
    need(set(rolled) == set(state["random_facts"]), "COMMON_RANDOM", "Exact random-fact/event inventory required")
    for ref, fact in state["random_facts"].items():
        closed(fact, {"spec", "outcome", "event_id", "actor_id", "action_id", "root_action_id", "key"}, "COMMON_RANDOM")
        spec, result = fact["spec"], fact["outcome"]
        need(spec.get("method") in ("d20", "dice"), "COMMON_RANDOM", "First profile only executes explicit fixed/engine dice")
        if spec["method"] == "d20":
            closed(spec, {"method", "modifier"} | ({"selection"} if "selection" in spec else set()), "COMMON_RANDOM")
            need(type(spec["modifier"]) is int and -100 <= spec["modifier"] <= 100, "COMMON_RANDOM", "Exact source modifier required")
            faces = result["faces"]
        else:
            closed(spec, {"method", "notations"}, "COMMON_RANDOM")
            faces = [f for g in result["groups"] for f in g["faces"]]
        reconstructed = outcome(FixedRandom(faces), spec)
        event = rolled[ref]
        need(exact(reconstructed, result) and fact["event_id"] == event["event_id"]
             and ref == identity("common.roll", [fact["root_action_id"], fact["action_id"], fact["key"]])
             and exact(event["payload"]["spec"], spec) and exact(event["payload"]["result"], result)
             and event["payload"]["result_fingerprint"] == fingerprint(result)
             and event["payload"]["actor_id"] == fact["actor_id"] and event["payload"]["action_id"] == fact["action_id"], "COMMON_RANDOM", "Actual recorded random input/result binding differs")


def _turns(state, events):
    c = state["combat"]
    document(c, "CommonTurnState"); document(state["clock"], "CommonClockState")
    need(exact(c["scope"], state["scope"]) and exact(c["rules"], state["rules"]) and uint(c["round"]) and c["round"] > 0, "COMMON_TURN", "Exact combat scope/round required")
    order = [p["entity_id"] for p in c["participants"]]
    need(set(order) == set(state["actors"]) and len(order) == len(set(order)), "COMMON_TURN", "Participant set differs from actual actors")
    for p in c["participants"]:
        closed(p, {"entity_id", "initiative_roll_ref", "initiative_total", "controller", "faction_id"}, "COMMON_TURN")
        f = state["random_facts"][p["initiative_roll_ref"]]
        need(exact(f["spec"], {"method": "dice", "notations": ["1d4"]}) and f["key"] == "initiative." + p["entity_id"]
             and type(p["initiative_total"]) is int and p["initiative_total"] == f["outcome"]["total"] + state["actor_origins"][p["entity_id"]]["body"]["initiative_modifier"], "COMMON_TURN", "Initiative must use actual source/result")
    need(c["participants"] == sorted(c["participants"], key=lambda p: (-p["initiative_total"], p["entity_id"])), "COMMON_TURN", "Actual initiative order changed")
    index, round_number, active, waiting = 0, 1, None, False
    for e in state["events"]:
        p = e["payload"]
        if p["type"] == "turn_started":
            need(not waiting and active is None and p["actor_id"] == order[index] and p["round"] == round_number
                 and p["turn_token"] == identity("common.turn", [c["combat_id"], round_number, p["actor_id"]]), "COMMON_TURN_ORDER", "A personal turn cannot be invented/refreshed outside real order")
            active = p["actor_id"]
        elif p["type"] == "turn_ended":
            need(p["actor_id"] == active and p["round"] == round_number, "COMMON_TURN_ORDER", "End belongs to actual active personal turn")
            active = None; index += 1
            if index == len(order): index = 0; waiting = True
        elif p["type"] == "round_read_acknowledged":
            need(waiting and p["completed_round"] == round_number, "COMMON_TURN_ORDER", "Round cannot advance before explicit read ack")
            waiting = False; round_number += 1
    need(c["round"] == round_number and c["phase"] in ("active_turn", "awaiting_reaction", "awaiting_round_read", "ended"), "COMMON_TURN_ORDER", "Current combat phase/round differs from actual timeline")
    if c["phase"] in ("active_turn", "awaiting_reaction"):
        need(c["selected_actor_id"] == active and active is not None and not waiting, "COMMON_TURN_ORDER", "Selected seat differs from actual current turn")
    elif c["phase"] == "awaiting_round_read":
        need(waiting and active is None and c["selected_actor_id"] is None, "COMMON_TURN_ORDER", "Reading gate must follow complete actual round")
    expected = [state["actors"][p["entity_id"]]["projection"]["budget"] for p in c["participants"]]
    need(exact(c["budgets"], expected), "COMMON_BUDGET_PROJECTION", "Public combat budgets must mirror actual actor ledgers")
    need(exact(c["shared_groups"], [{"group_id": identity("common.group", [c["combat_id"], aid]), "member_ids": [aid]} for aid in order]),
         "COMMON_TURN", "Exact implemented personal groups required")
    if c["phase"] in ("active_turn", "awaiting_reaction"):
        seat = next(p["controller"] for p in c["participants"] if p["entity_id"] == c["selected_actor_id"])
        need(c["active_group_id"] == identity("common.group", [c["combat_id"], c["selected_actor_id"]])
             and c["selection_authority"] == ("player" if seat == "player" else "engine"), "COMMON_TURN", "Actual selected group/control authority differs")
    else:
        need(c["active_group_id"] is c["selection_authority"] is c["selected_actor_id"] is None, "COMMON_TURN", "No selected seat outside an actual active turn")
    clock = state["clock"]
    need(clock["round_duration_ms"] == 6000 and uint(clock["elapsed_ms"]) and exact(clock["scope"], state["scope"])
         and exact(clock["rules"], state["rules"]), "COMMON_CLOCK", "Frozen round duration/scope/elapsed required")
    total, seen = 0, set()
    for i, row in enumerate(clock["slices"], 1):
        closed(row, {"round", "delta_ms", "event_id"}, "COMMON_CLOCK")
        need(type(row["round"]) is int and row["round"] == i and row["delta_ms"] == 6000 and row["event_id"] not in seen
             and row["event_id"] in events and events[row["event_id"]]["payload"]["type"] == "turn_ended"
             and events[row["event_id"]]["payload"]["actor_id"] == order[-1], "COMMON_CLOCK", "Clock only advances at real completed round")
        seen.add(row["event_id"]); total += row["delta_ms"]
    need(clock["elapsed_ms"] == total and len(clock["slices"]) in (round_number - 1, round_number), "COMMON_CLOCK", "Elapsed clock differs from real round slices")
    for row in state["budget_history"]:
        if row["operation"] not in ("turn_start", "turn_end"): continue
        e = events.get(row["input"]["event_id"])
        need(e is not None and e["seq"] == row["at_event_seq"] and e["payload"]["actor_id"] == row["actor_id"]
             and e["payload"]["type"] == ("turn_started" if row["operation"] == "turn_start" else "turn_ended"), "COMMON_TURN_ORDER", "Budget refresh requires its exact real hook event")


def _bodies(state, pack, events):
    snapshots = [deepcopy({aid: a["body"] for aid, a in state["actor_origins"].items()})]
    current = deepcopy(snapshots[0]); active = {}
    resolutions = {r["damage_id"]: r for r in state["damage_resolutions"]}
    need(len(resolutions) == len(state["damage_resolutions"]), "COMMON_DAMAGE", "Duplicate damage resolution")
    damage_seen, effects_seen, removed, riders = set(), set(), {}, []
    for e in state["events"]:
        p = e["payload"]
        if p["type"] == "attack_resolved":
            fact = state["random_facts"][p["attack_roll_ref"]]
            inp = state["action_inputs"].get(fact["action_id"])
            need(inp is not None and inp["intent"]["actor_id"] == p["actor_id"] and inp["intent"]["target"]["entity_ids"] == [p["target_id"]], "COMMON_DAMAGE", "Attack belongs to exact action input")
            w = actors.weapon(state["actor_origins"][p["actor_id"]], inp["intent"]["choices"]["weapon_instance_id"], pack)
            lower = w["disadvantage"] or bool(set(current[p["actor_id"]]["conditions"]) & {"prone", "poisoned", "blinded"})
            higher = bool(set(current[p["target_id"]]["conditions"]) & {"prone", "paralyzed", "blinded", "unconscious"})
            selection = "single" if lower == higher else "lower" if lower else "higher"
            need(exact(fact["spec"], {"method": "d20", "modifier": w["attack_modifier"], "selection": selection}), "COMMON_DAMAGE", "Attack roll modifier/advantage differs from actual source/conditions")
            result = fact["outcome"]; face = result["faces"][result["kept_index"]]
            hit = face == 20 or face != 1 and result["total"] >= current[p["target_id"]]["ac"]
            historical = space.historical(state["spatial"], inp["intent"]["scene_revision"], pack)
            critical = hit and (face == 20 or "paralyzed" in current[p["target_id"]]["conditions"] and space.range_result(historical, p["actor_id"], p["target_id"], 5000, pack)["within_range"])
            need(type(p["hit"]) is bool and p["hit"] == hit and type(p["critical"]) is bool and p["critical"] == critical, "COMMON_DAMAGE", "Hit/critical fact differs from actual roll/AC/range")
        elif p["type"] == "damage_committed":
            r = resolutions.get(p["damage_id"])
            need(r is not None and r["damage_id"] not in damage_seen, "COMMON_DAMAGE", "Damage needs one real resolution")
            document(r, "CommonDamageResolution"); damage_seen.add(r["damage_id"])
            target = current[r["target_id"]]
            inp = state["action_inputs"][r["action_id"]]
            w = actors.weapon(state["actor_origins"][r["source_actor_id"]], inp["intent"]["choices"]["weapon_instance_id"], pack)
            attack = next((a for a in state["events"][:e["seq"]-1] if a["payload"]["type"] == "attack_resolved" and a["payload"]["attack_roll_ref"] == r["attack_roll_ref"]), None)
            need(attack is not None and attack["payload"]["hit"] and attack["payload"]["critical"] is r["critical"] and exact(w, r["weapon"]), "COMMON_DAMAGE", "Damage cannot detach from actual hit/source weapon")
            fact = state["random_facts"][r["damage_roll_ref"]]
            need(exact(fact["spec"], {"method": "dice", "notations": [damage_notation(w["dice"], r["critical"])]}), "COMMON_DAMAGE", "Damage dice differ from actual source/critical rule")
            raw = max(0, fact["outcome"]["total"] + w["damage_modifier"])
            amount = 0 if w["damage_type"] in target["immunities"] else raw
            if w["damage_type"] not in target["immunities"]:
                if w["damage_type"] in target["resistances"]: amount //= 2
                if w["damage_type"] in target["vulnerabilities"]: amount *= 2
            temp_after = max(0, target["temp_hp"] - amount)
            hp_after = max(0, target["hp"] - max(0, amount - target["temp_hp"]))
            need(r["event_id"] == e["event_id"] and r["root_action_id"] == e["root_action_id"] and r["request_id"] == e["request_id"]
                 and r["raw_amount"] == raw and r["amount"] == amount and r["hp_before"] == target["hp"] and r["temp_before"] == target["temp_hp"]
                 and r["hp_after"] == hp_after and r["temp_after"] == temp_after
                 and all(exact(p[k], r[k]) for k in ("damage_id", "source_actor_id", "target_id", "amount", "damage_type", "hp_before", "hp_after", "temp_before", "temp_after", "damage_roll_ref")), "COMMON_DAMAGE", "HP/temporary HP differs from single source replay")
            target.update(hp=hp_after, temp_hp=temp_after)
            if w["on_hit"] == "ghoul_paralysis" and hp_after > 0:
                riders.append((r["action_id"], r["target_id"], e["seq"]))
        elif p["type"] == "condition_immune":
            origin = state["actor_origins"][p["target_id"]]
            need(actors.immune_to_ghoul(origin), "COMMON_EFFECT", "Source category immunity is not present")
        elif p["type"] == "condition_applied":
            effect = state["effects"].get(p["effect_id"])
            need(effect is not None and p["effect_id"] not in effects_seen, "COMMON_EFFECT", "Effect needs one exact application")
            document(effect, "CommonEffect"); effects_seen.add(p["effect_id"])
            save = state["random_facts"][p["save_roll_ref"]]
            target = state["actor_origins"][p["target_id"]]
            need(not actors.immune_to_ghoul(target) and save["key"] == "ghoul_save" and save["outcome"]["total"] < 10
                 and exact(save["spec"], {"method": "d20", "modifier": target["body"]["save_modifiers"].get("con", target["body"]["abilities"]["con"])})
                 and effect["applied_event_id"] == e["event_id"] and effect["condition"] == p["condition"] == "paralyzed"
                 and effect["source_fingerprint"] == pack.source_material["ghoul_fingerprint"], "COMMON_EFFECT", "Actual ghoul failed-save source required")
            elapsed = sum(row["delta_ms"] for row in state["clock"]["slices"] if events[row["event_id"]]["seq"] < e["seq"])
            need(effect["expires_elapsed_ms"] == elapsed + 60000, "COMMON_EFFECT", "One-minute real clock expiry required")
            active[p["effect_id"]] = (p["target_id"], "paralyzed")
        elif p["type"] == "condition_removed":
            effect = state["effects"].get(p["effect_id"])
            need(effect is not None and p["effect_id"] in active and effect["removed_event_id"] == e["event_id"], "COMMON_EFFECT", "Only actual active source effect may end")
            if p["reason"] == "save_ends":
                fact = state["random_facts"].get(p["save_roll_ref"])
                target = state["actor_origins"][p["target_id"]]
                need(fact is not None and fact["key"] == "saveends." + p["effect_id"] and fact["actor_id"] == p["target_id"] and fact["outcome"]["total"] >= 10
                     and exact(fact["spec"], {"method": "d20", "modifier": target["body"]["save_modifiers"].get("con", target["body"]["abilities"]["con"])}), "COMMON_EFFECT", "Real successful target end-turn save required")
            else:
                need(p["reason"] in ("duration_turn_cap", "duration_clock"), "COMMON_EFFECT", "Closed source expiry reason required")
            removed[p["effect_id"]] = e
            active.pop(p["effect_id"])
        for aid, body in current.items():
            conditions = set(state["actor_origins"][aid]["body"]["conditions"])
            conditions.update(condition for target, condition in active.values() if target == aid)
            if body["hp"] == 0: conditions.update(("unconscious", "prone"))
            body["conditions"] = sorted(conditions)
        snapshots.append(deepcopy(current))
    need(damage_seen == set(resolutions) and effects_seen == set(state["effects"]), "COMMON_EFFECT", "No orphan damage/effect records")
    for action_id, target_id, after_seq in riders:
        target = state["actor_origins"][target_id]
        child_events = [e for e in state["events"] if e["seq"] > after_seq and e["request_id"] == state["action_inputs"][action_id]["intent"]["request_id"]]
        if actors.immune_to_ghoul(target):
            need(any(e["payload"]["type"] == "condition_immune" and e["payload"]["target_id"] == target_id
                     and e["payload"]["condition"] == "paralyzed" and e["payload"]["source_ref"] == "stormwreck_ghoul#/actions/claw" for e in child_events),
                 "COMMON_EFFECT", "A real ghoul hit on an immune source requires its actual immunity fact")
        else:
            saves = [f for f in state["random_facts"].values() if f["action_id"] == action_id and f["key"] == "ghoul_save"]
            need(len(saves) == 1 and exact(saves[0]["spec"], {"method": "d20", "modifier": target["body"]["save_modifiers"].get("con", target["body"]["abilities"]["con"])}),
                 "COMMON_EFFECT", "A real nonimmune ghoul hit cannot omit its source Constitution save")
            if saves[0]["outcome"]["total"] < 10 and "paralyzed" not in target["body"]["condition_immunities"]:
                eid = identity("common.effect", [action_id, target_id, "stormwreck_ghoul#/actions/claw"])
                need(eid in state["effects"] and state["effects"][eid]["target_id"] == target_id, "COMMON_EFFECT", "Actual failed ghoul save cannot omit its source effect")
    for eid, effect in state["effects"].items():
        saves = [f for f in state["random_facts"].values() if f["key"] == "saveends." + eid]
        need(uint(effect["remaining_turns"]) and effect["remaining_turns"] == 10 - len(saves)
             and effect["status"] == ("ended" if eid in removed else "active"), "COMMON_EFFECT", "Actual source duration/save history differs")
        for fact in saves:
            inp = state["action_inputs"].get(fact["action_id"])
            need(inp is not None and inp["operation"] == "end_turn" and inp["intent"]["actor_id"] == effect["target_id"], "COMMON_EFFECT", "Save-ends cannot be invented outside target's actual end turn")
    for aid, body in current.items():
        need(exact(body, state["actors"][aid]["body"]), "COMMON_BODY_REPLAY", "Current body differs from actual damage/effect history")
    return snapshots


def _actions(state, pack, events, bodies):
    for action_id, inp in state["action_inputs"].items():
        closed(inp, {"frame_id", "action_id", "root_action_id", "parent_frame_id", "parent_window_id", "intent", "context", "operation", "facts"}, "COMMON_ACTION_INPUT")
        i, c = inp["intent"], inp["context"]
        document(i, "CommonActionIntent"); document(c, "CommonBudgetContext")
        need(inp["action_id"] == action_id and pack.operation(i["definition_id"]) == inp["operation"]
             and exact(i["rules"], pack.pin) and exact(i["scope"], state["scope"])
             and exact(c["rules"], pack.pin) and exact(c["scope"], state["scope"]), "COMMON_ACTION_INPUT", "Action identity/resolver differs")
        historical = space.historical(state["spatial"], i["scene_revision"], pack)
        need(exact(c["scene_identity"], space.identity(historical, i["actor_id"], pack)), "COMMON_ACTION_INPUT", "Cost context claims another public spatial checkpoint")
        if inp["operation"] == "move":
            plan = c["proof"]
            space.validate_plan(plan, pack)
            before = plan["authority_before"]
            need(uint(before["at_event_seq"]) and before["at_event_seq"] < len(bodies), "COMMON_ACTION_INPUT", "Original source event checkpoint required")
            for aid, actor in before["actors"].items():
                need(aid in bodies[before["at_event_seq"]] and exact(actor["source"], state["actor_origins"][aid]["source"])
                     and exact(actor["body"], bodies[before["at_event_seq"]][aid]), "COMMON_ACTION_INPUT", "Movement proof changes actual source actor facts")
        elif inp["operation"] in ("attack", "opportunity"):
            expected = actors.weapon(state["actor_origins"][i["actor_id"]], i["choices"]["weapon_instance_id"], pack)
            need(exact(inp["facts"], {"weapon": expected}) and c["proof"] is None, "COMMON_ACTION_INPUT", "Attack must retain actual installed source weapon")
    for row in state["spatial"]["movement_records"].values():
        p, cursor = row["plan"], row["cursor"]
        root = next((r for r in state["receipts"].values() if r["intent"]["request_id"] == p["request_id"]), None)
        need(root is not None and exact(root["spatial_plan"], p), "COMMON_SPATIAL_RECORD", "Spatial payment belongs to exact root receipt")
        projection = state["actors"][p["actor_id"]]["projection"]
        paid = next((r for r in projection["budget_records"] if r["request_id"] == p["request_id"]), None)
        need(paid is not None and paid["movement_spent_u"] == cursor["movement_spent_u"], "COMMON_SPATIAL_PAYMENT", "Actual spatial prefix and shared payment differ")
        if row["status"] != "pending":
            end = events.get(row["terminal_event_id"])
            need(root["status"] == "completed" and end is not None and end["payload"]["type"] == "action_completed"
                 and end["payload"]["action_id"] == root["action_id"] and end["root_action_id"] == root["action_id"]
                 and end["payload"]["outcome"] == ("succeeded" if row["status"] == "completed" else "interrupted")
                 and paid["status"] == end["payload"]["outcome"], "COMMON_SPATIAL_TERMINAL", "Both space and budget must settle at same real root final event")


def _windows_frames(state, pack, events):
    for wid, window in state["windows"].items():
        document(window, "CommonReactionWindow")
        need(wid == window["window_id"] and window["root_action_id"] in state["receipts"], "COMMON_WINDOW", "Actual root window required")
        trigger, opened = events.get(window["trigger"]["event_id"]), events.get(window["opened_event_id"])
        need(trigger is not None and trigger["payload"]["type"] == "spatial_boundary_reached" and opened is not None
             and opened["payload"]["type"] == "reaction_opened" and trigger["seq"] < opened["seq"], "COMMON_WINDOW", "Real reached boundary must precede actual offered window")
        for responder in window["responders"]:
            closed(responder, {"entity_id", "options"}, "COMMON_WINDOW")
            basis = budget.replay(state, pack, upto_seq=opened["seq"])[responder["entity_id"]]
            for option in responder["options"]:
                closed(option, {"option_id", "definition_id", "policy", "action_intent", "context", "facts", "budget_quote", "costs", "uses_reaction_resource"}, "COMMON_WINDOW")
                need(option["action_intent"]["actor_id"] == responder["entity_id"] and option["definition_id"] == "action.opportunity"
                     and type(option["uses_reaction_resource"]) is bool and option["uses_reaction_resource"], "COMMON_WINDOW", "Exact owned opportunity option required")
                prepared = budget.prepare(pack, basis, option["action_intent"], option["context"])
                need(exact(prepared["quote"], option["budget_quote"]) and exact(prepared["costs"], option["costs"]), "COMMON_WINDOW", "Actual shared offered quote differs")
        if window["status"] == "closed":
            response = window["selected_response"]
            document(response, "CommonReactionResponse")
            closed_event = events.get(window["closed_event_id"])
            rr = state["responses"].get(response["response_id"])
            need(rr is not None and exact(rr["response"], response) and closed_event is not None and closed_event["seq"] > opened["seq"]
                 and closed_event["payload"]["type"] == "reaction_responded" and closed_event["request_id"] == response["response_id"], "COMMON_WINDOW", "Original accepted/declined response needs real close fact")
            if response["decision"] == "decline": need(rr["child_action_id"] is None, "COMMON_WINDOW", "Decline cannot execute child")
            else:
                child = state["action_inputs"].get(rr["child_action_id"])
                need(child is not None and child["parent_window_id"] == wid and child["root_action_id"] == window["root_action_id"]
                     and child["intent"]["request_id"] == response["response_id"], "COMMON_WINDOW", "Accepted response needs its exact child input")
        else:
            need(window["status"] == "open" and window["selected_response"] is None and window["closed_event_id"] is None, "COMMON_WINDOW", "Closed window state required")
    for response in state["responses"].values(): document(response, "CommonReactionResponseReceipt")
    root_id = state["combat"]["pending_root_action_id"]
    if root_id is None:
        need(not state["frames"] and not any(w["status"] == "open" for w in state["windows"].values()), "COMMON_CONTINUATION", "No orphan pending frames/windows")
    else:
        need(len(state["frames"]) == 1 and root_id in state["receipts"], "COMMON_CONTINUATION", "Exact pending root frame required")
        frame = state["frames"][0]; document(frame, "CommonActionFrame")
        r = state["receipts"][root_id]
        need(r["status"] == "pending" and exact(r["continuation_stack"], [continuation(frame)]) and len(r["pending_window_ids"]) == 1,
             "COMMON_CONTINUATION", "Saved continuation copy differs from real frame")
        inp = state["action_inputs"].get(frame["action_id"])
        need(inp is not None and all(exact(frame[k], v) for k, v in inp.items()), "COMMON_CONTINUATION", "Immutable action input changed")
        row = state["spatial"]["movement_records"].get(frame["intent"]["request_id"])
        need(row is not None and row["status"] == "pending" and exact(row["cursor"], frame["cursor"]), "COMMON_CONTINUATION", "Actual spatial prefix/cursor differs from pending frame")


def _receipts(state, events):
    for action_id, receipt in state["receipts"].items():
        document(receipt, "CommonActionReceipt")
        need(action_id == receipt["action_id"] and receipt["request_fingerprint"] == fingerprint(receipt["intent"]), "COMMON_RECEIPT", "Original receipt/request identity changed")
        own_events = [e for e in state["events"] if e["root_action_id"] == action_id]
        need(bool(own_events) and exact(receipt["event_range"], {"first_seq": own_events[0]["seq"], "last_seq": own_events[-1]["seq"]}), "COMMON_RECEIPT", "Receipt span differs from real root facts")
        paid_events = [e for e in own_events if e["payload"]["type"] == "cost_paid"]
        need(len(paid_events) == len(receipt["paid_costs"]), "COMMON_RECEIPT", "Exact payment-event inventory required")
        for paid, event in zip(receipt["paid_costs"], paid_events):
            closed(paid, {"cost_id", "grant_id", "amount", "refunded_amount", "paid_phase", "event_id"}, "COMMON_RECEIPT")
            need(paid["event_id"] == event["event_id"] and paid["cost_id"] == event["payload"]["cost_id"]
                 and paid["grant_id"] == event["payload"]["grant_id"] and type(paid["amount"]) is int and paid["amount"] == event["payload"]["amount"]
                 and paid["refunded_amount"] == 0, "COMMON_RECEIPT", "Payment differs from real debit")
        actual_rolls = [e for e in own_events if e["payload"]["type"] == "roll_recorded"]
        need([r["event_id"] for r in receipt["roll_refs"]] == [e["event_id"] for e in actual_rolls], "COMMON_RECEIPT", "Exact random-event references required")
        if receipt["status"] == "completed":
            end = events.get((receipt["outcome"] or {}).get("final_event_id"))
            need(end is not None and end["payload"]["type"] == "action_completed" and end["payload"]["action_id"] == action_id
                 and end["payload"]["outcome"] == receipt["outcome"]["status"] and receipt["continuation_stack"] == receipt["pending_window_ids"] == [], "COMMON_RECEIPT", "Completed receipt needs its actual terminal fact")
        else:
            need(receipt["status"] == "pending" and state["combat"]["pending_root_action_id"] == action_id, "COMMON_RECEIPT", "Only the actual pending root may be pending")
    for aid, actor in state["actors"].items():
        for record in actor["projection"]["budget_records"]:
            amounts = {}
            for e in state["events"]:
                p = e["payload"]
                if p["type"] == "cost_paid" and e["request_id"] == record["request_id"] and p["actor_id"] == aid:
                    amounts[p["cost_id"]] = amounts.get(p["cost_id"], 0) + p["amount"]
            need(exact({k: v for k, v in record["paid"].items() if v}, amounts), "COMMON_RECEIPT", "Actor payment differs from actual event totals")


def _commands(state):
    """A replay cache is evidence about an executed request, not an authority."""
    for rid, row in state["command_records"].items():
        closed(row, {"kind", "fingerprint", "action_id", "command", "input"}, "COMMON_COMMAND_RECORD")
        raw = row["command"]
        need(type(raw) is dict and row["fingerprint"] == fingerprint(raw), "COMMON_COMMAND_RECORD", "Original typed command fingerprint differs")
        own = [e for e in state["events"] if e["request_id"] == rid]
        need(bool(own), "COMMON_COMMAND_RECORD", "A cache entry needs real executed request facts")
        if row["kind"] == "action":
            r = state["receipts"].get(row["action_id"])
            need(r is not None and r["intent"]["request_id"] == rid and row["input"] is None, "COMMON_COMMAND_RECORD", "Action cache must bind its original root")
            i = r["intent"]
            closed(raw, set(raw) & {"action", "actor_id", "target_id", "direction", "displacement_u", "weapon_instance_id", "expected_revision"}, "COMMON_COMMAND_RECORD")
            action = raw.get("action")
            expected = "move" if i["definition_id"] == "action.move" else "end_turn" if i["definition_id"] == "action.end_turn" else "attack"
            need(action == expected and raw.get("actor_id") in (None, i["actor_id"]), "COMMON_COMMAND_RECORD", "Cached actor/operation differs from actual action")
            if "expected_revision" in raw: need(exact(raw["expected_revision"], i["expected_revision"]), "COMMON_COMMAND_RECORD", "Original revision differs")
            if action != "end_turn": need(i["target"]["entity_ids"] == [raw.get("target_id")], "COMMON_COMMAND_RECORD", "Cached target differs")
            if action == "move": need(exact(i["movement"], {"direction": raw.get("direction"), "displacement_u": raw.get("displacement_u"), "destination": None}), "COMMON_COMMAND_RECORD", "Cached movement differs from paid proof")
            elif "weapon_instance_id" in raw: need(raw["weapon_instance_id"] == i["choices"]["weapon_instance_id"], "COMMON_COMMAND_RECORD", "Cached source weapon differs")
        elif row["kind"] == "response":
            rr = state["responses"].get(rid)
            need(rr is not None and row["input"] is None, "COMMON_COMMAND_RECORD", "Response cache requires its actual closed response")
            response = rr["response"]
            closed(raw, set(raw) & {"window_id", "responder_id", "decision", "option_id", "expected_revision"}, "COMMON_COMMAND_RECORD")
            need(all(exact(response[k], v) for k, v in raw.items()) and {"window_id", "responder_id", "decision"} <= set(raw)
                 and state["windows"][response["window_id"]]["root_action_id"] == row["action_id"], "COMMON_COMMAND_RECORD", "Cached response differs from real selected option")
        else:
            need(row["kind"] == "control" and row["action_id"] is None, "COMMON_COMMAND_RECORD", "Unknown cache kind")
            canonical = row["input"]
            closed(canonical, {"request_id", "scope", "expected_revision", "operation", "data"}, "COMMON_COMMAND_RECORD")
            allowed = {"operation", "data", "expected_revision"} if "request_id" not in raw else set(canonical)
            closed(raw, set(raw) & allowed, "COMMON_COMMAND_RECORD")
            need(canonical["request_id"] == rid and exact(canonical["scope"], state["scope"]) and uint(canonical["expected_revision"])
                 and all(exact(canonical[k], v) for k, v in raw.items()) and {"operation", "data"} <= set(raw), "COMMON_COMMAND_RECORD", "Original control command differs")
            root = identity("common.control", [state["scope"], rid])
            need(all(e["root_action_id"] == root for e in own), "COMMON_COMMAND_RECORD", "Control cache points to another actual transaction")


def _controls(state):
    from .lifecycle import read_gate
    gate, generation, presentations, policies = read_gate(), None, [], {}
    expected_first = 1
    for e in state["events"]:
        p = e["payload"]
        if p["type"] == "round_read_opened":
            need(exact(p["event_range"], {"first_seq": expected_first, "last_seq": e["seq"] - 1}), "COMMON_READ_GATE", "Settled range must contain precisely this real completed round")
            generation = identity("common.narrative", [state["combat"]["combat_id"], p["completed_round"], p["event_range"]])
            need(p["generation_id"] == generation, "COMMON_READ_GATE", "Exact initial generation identity required")
            gate = read_gate(); gate.update(status="awaiting", completed_round=p["completed_round"], presentation="generating", settled_event_range=deepcopy(p["event_range"]))
        elif p["type"] in ("round_read_choice", "round_read_acknowledged", "reaction_policy_changed", "combat_ended"):
            row = state["command_records"].get(e["request_id"])
            need(row is not None and row["kind"] == "control", "COMMON_CONTROL_SOURCE", "Control event requires its exact original input")
            command = row["input"]; op, data = command["operation"], command["data"]
            if p["type"] == "reaction_policy_changed":
                closed(data, {"actor_id", "definition_id", "policy", "auto_policy_rule_id"})
                need(op == "reaction_policy" and data["auto_policy_rule_id"] is None and data["policy"] in ("ask", "off")
                     and data["definition_id"] == "action.opportunity" and all(exact(data[k], p[k]) for k in ("actor_id", "definition_id", "policy")), "COMMON_CONTROL_SOURCE", "Actual reaction policy input differs")
                policies.setdefault(data["actor_id"], {})[data["definition_id"]] = data["policy"]
                continue
            if p["type"] == "combat_ended":
                closed(data, {"reason"})
                need(op == "end_combat" and data["reason"] == p["reason"], "COMMON_CONTROL_SOURCE", "Actual combat end input differs")
                continue
            extras = {"generation_id", "event_id"} if op in ("narrative_ready", "narrative_failed") else set()
            closed(data, {"combat_id", "round", "event_range"} | extras)
            need(data["combat_id"] == state["combat"]["combat_id"] and data["round"] == gate["completed_round"]
                 and exact(data["event_range"], gate["settled_event_range"]) and gate["status"] == "awaiting", "COMMON_READ_GATE", "Control belongs to the actual pending settled round")
            presentations.append({"request_id": e["request_id"], "scope": deepcopy(command["scope"]), "operation": op, "data": deepcopy(data)})
            if p["type"] == "round_read_acknowledged":
                need(op == "ack_round" and gate["presentation"] in ("narrative_ready", "combat_log_selected"), "COMMON_READ_GATE", "Only presented actual read material can be acknowledged")
                gate.update(status="acknowledged", ack_request_id=e["request_id"]); expected_first = e["seq"] + 1
            else:
                need(op == p["operation"], "COMMON_READ_GATE", "Read event differs from original control")
                if op in ("narrative_ready", "narrative_failed"):
                    need(gate["presentation"] == "generating" and data["generation_id"] == generation and p["narrative_event_id"] == data["event_id"], "COMMON_READ_GATE", "Actual active generation fact required")
                    gate.update(presentation=op, narrative_event_id=data["event_id"] if op == "narrative_ready" else None,
                                narrative_failure_event_id=data["event_id"] if op == "narrative_failed" else None)
                elif op == "retry_narrative":
                    need(gate["presentation"] == "narrative_failed", "COMMON_READ_GATE", "Retry requires its recorded failure")
                    gate.update(presentation="generating", narrative_failure_event_id=None)
                    generation = identity("common.narrative", [state["combat"]["combat_id"], gate["completed_round"], e["request_id"]])
                else:
                    need(op == "choose_log_only" and gate["presentation"] == "narrative_failed", "COMMON_READ_GATE", "Log-only selection requires its recorded failure")
                    gate.update(presentation="combat_log_selected", log_only_choice_request_id=e["request_id"])
    need(exact(gate, state["combat"]["round_read_gate"]) and generation == state["narrative_generation_id"]
         and exact(presentations, state["presentations"]) and exact(policies, state["reaction_policies"])
         and state["round_first_seq"] == expected_first and state["pending_turn_hooks"] == [], "COMMON_READ_GATE", "Stored gate/controls must equal actual event replay")


def validate_state(state, pack):
    verified(pack); document(state, "CommonCombatState")
    need(state["format_version"] == RUNTIME_VERSION and state["execution_profile"] == EXECUTION_PROFILE
         and exact(state["rules"], pack.pin) and state["recovery_status"] == "ready"
         and exact(state["scope"], state["spatial"]["scope"]), "COMMON_STATE_IDENTITY", "Exact common version/scope/pin required")
    _origins(state, pack)
    shapes = {aid: {"radius_u": a["body"]["physical_template"]["radius_u"], "height_u": a["body"]["physical_template"]["height_u"]} for aid, a in state["actors"].items()}
    actual = state["spatial"]["authority"]["entities"]
    if state["spatial"]["profile_id"] != ABSTRACT_PROFILE:
        actual = {e["entity_id"]: {k: e["footprint"][k] for k in ("radius_u", "height_u")} for e in actual}
    need(exact(actual, shapes), "COMMON_ACTOR_SPACE", "Spatial bodies must be the actual sourced actor bodies")
    events = _events(state, pack)
    _random(state, events)
    _turns(state, events)
    budget.validate_history(state, pack)
    space.validate(state["spatial"], pack)
    bodies = _bodies(state, pack, events)
    _actions(state, pack, events, bodies)
    _windows_frames(state, pack, events)
    _receipts(state, events)
    _commands(state)
    _controls(state)
    return None


def validate_proposal(before, proposal, pack):
    closed(proposal, {"state", "events", "receipt", "transaction", "replayed", "stage"}, "COMMON_PROPOSAL")
    after, tx = proposal["state"], proposal["transaction"]
    document(tx, "CommonEventTransaction")
    need(type(proposal["replayed"]) is bool and not proposal["replayed"] and after["revision"] == before["revision"] + 1
         and exact(before["events"], after["events"][:len(before["events"])])
         and exact(proposal["events"], after["events"][len(before["events"]):])
         and tx["before_fingerprint"] == fingerprint(before) and tx["after_fingerprint"] == fingerprint(after)
         and tx["expected_revision"] == before["revision"] and tx["committed_revision"] == after["revision"]
         and tx["spatial_fingerprint"] == fingerprint(after["spatial"])
         and exact(tx["budget_fingerprints"], {aid: fingerprint(a["projection"]) for aid, a in after["actors"].items()})
         and exact(tx["events"], proposal["events"]) and exact(tx["receipt_after"], proposal["receipt"]), "COMMON_TRANSACTION", "Actual atomic before/after/events/space/budget/receipt binding differs")
    root = tx["root_action_id"]
    legal_requests = {tx["request_id"]}
    if proposal["receipt"] is not None:
        legal_requests.add(proposal["receipt"]["intent"]["request_id"])
        legal_requests.update(w["selected_response"]["response_id"] for w in after["windows"].values()
                              if w["root_action_id"] == root and w["status"] == "closed")
    need(all(e["root_action_id"] == root and e["request_id"] in legal_requests and exact(e["scope"], tx["scope"])
             and exact(e["rules"], tx["rules"]) for e in proposal["events"]), "COMMON_TRANSACTION", "Mixed requests require original root/real closed response identity")
    validate_state(after, pack)
