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
from . import rule_audit, capability_rules, perception, survival
from . import selected_abilities
from . import selected_audit

MUTABLE_BODY = {"hp", "temp_hp", "conditions", 'death', 'concentration_effect_id'}


def _origins(state, pack):
    need(set(state["actors"]) == set(state["actor_origins"]) == set(state["budget_origins"]), "COMMON_ACTOR_ORIGIN", "Complete fixed actor origins required")
    expected_actors = {}
    for aid, origin in state["actor_origins"].items():
        actors.validate(origin, pack); actors.validate(state["actors"][aid], pack)
        need(exact(origin["source"], state["actors"][aid]["source"])
             and exact(origin["projection"], state["budget_origins"][aid]), "COMMON_ACTOR_ORIGIN", "Actor/budget source origin changed")
        mutable = MUTABLE_BODY | ({'equipment'} if selected_abilities.enabled(pack) else set())
        need(exact({k: v for k, v in origin["body"].items() if k not in mutable},
                   {k: v for k, v in state["actors"][aid]["body"].items() if k not in mutable}), "COMMON_ACTOR_ORIGIN", "Immutable source body facts changed")
        if origin["source"]["kind"] == "creature":
            expected = actors.creature(aid, origin['source']['profile']['template_key'], pack, state["scope"], state["combat"]["combat_id"])
        else:
            p = origin["source"]["profile"]
            need(p["actor_id"] == aid and exact(origin["body"]["abilities"], {k: (v - 10)//2 for k, v in p["abilities"].items()}), "COMMON_ACTOR_ORIGIN", "PC ability source differs")
            expected = old_actors.pc_actor(p, pack, scope=state["scope"], combat_id=state["combat"]["combat_id"],
                turn_token=identity("common.turn", [state["combat"]["combat_id"], 1, aid]), body=origin["body"])
            expected['source']['selection'] = deepcopy(origin['source']['selection'])
            expected['source']['skills'] = deepcopy(origin['source']['skills'])
        expected_actors[aid] = expected
    imported = state["initial_resource_import"]
    closed(imported, {"party", "links", "report"}, "COMMON_RESOURCE_IMPORT")
    report = old_bridge.import_resources(expected_actors, imported["party"], imported["links"], pack)
    from .world_import import selected as imported_world, validate_origins
    source = imported_world(state)
    if source is not None:
        validate_origins(state, pack)
        report['world_import'] = deepcopy(source)
        contact = (source.get('scene_source') or {}).get('scene', {}).get('contact_source')
        if contact is not None: report['contact_source'] = deepcopy(contact)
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
        need(spec.get("method") in ("d20", "dice", "jiaobei"), "COMMON_RANDOM", "Explicit source numerical/symbolic method required")
        if spec["method"] == "d20":
            closed(spec, {"method", "modifier"} | ({"selection"} if "selection" in spec else set()), "COMMON_RANDOM")
            need(type(spec["modifier"]) is int and -100 <= spec["modifier"] <= 100, "COMMON_RANDOM", "Exact source modifier required")
            faces = result["faces"]
        elif spec['method'] == 'dice':
            closed(spec, {"method", "notations"}, "COMMON_RANDOM")
            faces = [f for g in result["groups"] for f in g["faces"]]
        else:
            closed(spec, {'method', 'purpose'}, 'COMMON_RANDOM')
            need(spec['purpose'] in ('attack_hit', 'ability_check'), 'COMMON_RANDOM', 'Actual selected symbolic attack or ability-check purpose required')
            faces = []
        reconstructed = outcome(FixedRandom(faces, cups=[result['code']] if spec['method'] == 'jiaobei' else ()), spec)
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
        from .world_passives import initiative_spec,initiative_value
        spec=initiative_spec(state['actor_origins'][p['entity_id']],state['initial_resource_import']['report'].get('contact_source'))
        need(exact(f["spec"],spec) and f["key"] == "initiative." + p["entity_id"]
             and type(p["initiative_total"]) is int and p["initiative_total"] == initiative_value(f["outcome"]) + state["actor_origins"][p["entity_id"]]["body"]["initiative_modifier"], "COMMON_TURN", "Initiative must use actual source/result")
    need(c["participants"] == sorted(c["participants"], key=lambda p: (-p["initiative_total"], p["entity_id"])), "COMMON_TURN", "Actual initiative order changed")
    index, round_number, active, waiting, ended = 0, 1, None, False, False
    for e in state["events"]:
        p = e["payload"]
        if p["type"] == "turn_started":
            need(not ended and not waiting and active is None and p["actor_id"] == order[index] and p["round"] == round_number
                 and p["turn_token"] == identity("common.turn", [c["combat_id"], round_number, p["actor_id"]]), "COMMON_TURN_ORDER", "A personal turn cannot be invented/refreshed outside real order")
            active = p["actor_id"]
        elif p["type"] == "turn_ended":
            need(p["actor_id"] == active and p["round"] == round_number, "COMMON_TURN_ORDER", "End belongs to actual active personal turn")
            active = None; index += 1
            if index == len(order): index = 0; waiting = True
        elif p["type"] == "round_read_acknowledged":
            need((waiting or ended) and p["completed_round"] == round_number, "COMMON_TURN_ORDER", "Round cannot advance before explicit read ack")
            if not ended:
                waiting = False; round_number += 1
        elif p["type"] == "combat_ended":
            ended = True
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
    rule_effects = {}; carried_initial = {}
    turn_actor = turn_token = None; death_saves_seen = set()
    for e in state["events"]:
        p = e["payload"]
        if p['type'] == 'world_effect_imported':
            from .world_import import selected as imported_world, effect as imported_effect
            source = imported_world(state)
            need(source is not None and p['source_world_fingerprint'] == source['world_fingerprint']
                 and e['request_id'] == state['events'][0]['request_id'] and p['effect_id'] not in effects_seen,
                 'WORLD_CARRIED_SOURCE', 'One real initial world source is required per effect')
            initial = imported_effect(source, p['effect_id'], e['event_id'])
            need(initial['target_id'] == p['target_id'] and initial['target_id'] in current, 'WORLD_CARRIED_SOURCE', 'Actual imported party target required')
            carried_initial[p['effect_id']] = deepcopy(initial); effects_seen.add(p['effect_id'])
            if initial['kind'] == 'CommonRuleEffect': rule_effects[p['effect_id']] = initial
            if initial['condition'] is not None: active[p['effect_id']] = (initial['target_id'], initial['condition'])
            if initial.get('concentration_owner_id') is not None:current[initial['concentration_owner_id']]['concentration_effect_id']=initial['effect_id']
        elif p['type']=='contact_resolved':
            from .world_passives import contact_effect,contact_candidates
            need('contact_source' in state['initial_resource_import']['report'],'CONTACT_SOURCE','Actual retained approach required')
            contact=state['initial_resource_import']['report']['contact_source']
            need(p['surprised_actor_ids']==contact_candidates(contact,state['actor_origins']) and exact(p['approach'],contact['approach'])
                 and p['source_ref']==contact['fixture_id'],'CONTACT_SOURCE','Initial surprise must equal this actual contact and observer knowledge')
            for aid in p['surprised_actor_ids']:
                expected=contact_effect(state,e,aid,pack);eid=expected['effect_id']
                need(eid not in effects_seen and eid in state['effects'],'CONTACT_SOURCE','One actual initial surprise effect per eligible observer')
                effects_seen.add(eid);rule_effects[eid]=expected;active[eid]=(aid,'surprised')
        elif selected_audit.body_event(state, e, current, pack): pass
        elif p["type"] == "attack_resolved":
            fact = state["random_facts"][p["attack_roll_ref"]]
            inp = state["action_inputs"].get(fact["action_id"])
            need(inp is not None and inp["intent"]["actor_id"] == p["actor_id"] and inp["intent"]["target"]["entity_ids"] == [p["target_id"]], "COMMON_DAMAGE", "Attack belongs to exact action input")
            historical = space.historical(state['spatial'], inp['intent']['scene_revision'], pack)
            basis = {**perception.at_seq(state,e['seq']), 'spatial': historical, 'effects': selected_abilities.effects_at(state, e['seq'] - 1),
                'actors': {aid: {**state['actor_origins'][aid], 'body': body} for aid, body in current.items()}}
            w = actors.attack_facts(basis, p['actor_id'], p['target_id'], inp['intent']['choices']['weapon_instance_id'], pack,
                operation=inp['operation'], require_ammunition=False)
            selection = capability_rules.attack_selection(basis, p['actor_id'], p['target_id'], w,pack)
            method = state['actor_origins'][p['actor_id']]['projection']['attack_roll_method']
            spec = {'method': 'jiaobei', 'purpose': 'attack_hit'} if method == 'jiaobei' else {"method": "d20", "modifier": w["attack_modifier"], "selection": selection}
            need(exact(fact["spec"], spec), "COMMON_DAMAGE", "Attack roll method/modifier/advantage differs from actual source/conditions")
            result = fact['outcome']
            face = None if method == 'jiaobei' else result['faces'][result['kept_index']]
            adjustment = rule_audit.attack_adjustment(state, inp['action_id'], e['seq'])
            need(method != 'jiaobei' or adjustment == 0, 'COMMON_RULE_SOURCE', 'CW cannot alter an actual cup hit result')
            held = any(effect['status'] == 'active' and effect['target_id'] == p['target_id'] and effect['recipe_key'] == 'hold_person' for effect in rule_effects.values())
            addition = selected_abilities.adjustment(state, p['attack_roll_ref'], e['seq'])
            hit = result['success'] if method == 'jiaobei' else held or face == 20 or face != 1 and result['total'] + addition - adjustment >= current[p['target_id']]['ac']
            critical = hit and (method == 'd20' and face == 20 or "paralyzed" in current[p["target_id"]]["conditions"] and perception.range_result(basis, p["actor_id"], p["target_id"], 10000 if held else 5000, pack)["within_range"])
            need(type(p["hit"]) is bool and p["hit"] == hit and type(p["critical"]) is bool and p["critical"] == critical, "COMMON_DAMAGE", "Hit/critical fact differs from actual roll/AC/range")
        elif p["type"] == "damage_committed":
            r = resolutions.get(p["damage_id"])
            need(r is not None and r["damage_id"] not in damage_seen, "COMMON_DAMAGE", "Damage needs one real resolution")
            document(r, "CommonDamageResolution"); damage_seen.add(r["damage_id"])
            target = current[r["target_id"]]
            inp = state["action_inputs"][r["action_id"]]
            region_damage = r['packet']['packet_binding']['type'] == 'region_trigger'
            spell = inp['operation'] in ('dissonant_whispers', 'vicious_mockery') or region_damage
            if spell:
                w, scale = rule_audit.spell_damage(state, inp, current, r['packet'], e['seq'], pack)
                need(r['weapon'] is None and r['attack_roll_ref'] is None and r['critical'] is False, 'COMMON_DAMAGE', 'Source save damage is not a weapon attack')
            else:
                w = inp['facts']['weapon']
                attack = next((a for a in state["events"][:e["seq"]-1] if a["payload"]["type"] == "attack_resolved" and a["payload"]["attack_roll_ref"] == r["attack_roll_ref"]), None)
                need(attack is not None and attack["payload"]["hit"] and attack["payload"]["critical"] is r["critical"] and exact(w, r["weapon"]), "COMMON_DAMAGE", "Damage cannot detach from actual hit/source weapon")
                hit_result = state['random_facts'][r['attack_roll_ref']]['outcome']
                scale = hit_result['damage_scale'] if hit_result['method'] == 'jiaobei' else {'numerator': 1, 'denominator': 1}
            fact = state["random_facts"][r["damage_roll_ref"]]
            need(exact(fact["spec"], {"method": "dice", "notations": [damage_notation(w["dice"], r["critical"])]}), "COMMON_DAMAGE", "Damage dice differ from actual source/critical rule")
            extra, refs = (0, []) if spell else rule_audit.sneak(state, inp['action_id'], r['critical'], e['seq'])
            raw = max(0, fact["outcome"]["total"] + w["damage_modifier"] + extra)
            need(exact(r['damage_scale'], scale), 'COMMON_DAMAGE', 'Symbolic full/half source scale differs')
            packet = r['packet']
            need(packet['raw_amount'] == raw and exact(packet['damage_scale'], scale) and packet['damage_id'] == r['damage_id']
                 and packet['source_actor_id'] == r['source_actor_id'] and (region_damage or r['source_actor_id'] == inp['intent']['actor_id']) and packet['target_id'] == r['target_id']
                 and packet['damage_type'] == r['damage_type'] == w['damage_type'] and (region_damage or packet['packet_binding'] == {'type': 'action_packet', 'ordinal': 0})
                 and exact(packet['source_roll_refs'], [r['damage_roll_ref'], *refs]) and packet['critical'] is r['critical']
                 and packet['attack_roll_ref'] == r['attack_roll_ref'], 'COMMON_RULE_SOURCE', 'Actual packet must retain its source rolls/actor/critical/target')
            reaction_amount = rule_audit.reaction_amount(state, packet, raw * scale['numerator'] // scale['denominator'], e['seq'])
            amount = 0 if w["damage_type"] in target["immunities"] else reaction_amount
            if w["damage_type"] not in target["immunities"]:
                if w["damage_type"] in target["resistances"]: amount //= 2
                if w["damage_type"] in target["vulnerabilities"]: amount *= 2
            temp_after = max(0, target["temp_hp"] - amount)
            hp_after = max(0, target["hp"] - max(0, amount - target["temp_hp"]))
            hp_damage = max(0, amount - target["temp_hp"])
            trait = next((t for t in target['traits'] if t['key'] == 'undead_fortitude'), None)
            replacement = r['zero_hp_replacement']
            required = trait is not None and hp_after == 0 and target['hp'] > 0 and amount > 0 and w['damage_type'] != 'radiant' and not r['critical']
            if required:
                need(replacement is not None, 'COMMON_DAMAGE', 'Actual source zombie cannot omit its zero-HP replacement')
                saved = state['random_facts'][replacement['roll_ref']]
                expected = {'trait': 'undead_fortitude', 'template_fingerprint': state['actor_origins'][r['target_id']]['source']['profile']['template_fingerprint'],
                    'dc': 5 + amount, 'modifier': target['save_modifiers']['con'], 'roll_ref': replacement['roll_ref'], 'applied': saved['outcome']['total'] >= 5 + amount}
                need(exact(replacement, expected) and saved['key'] == 'undead_fortitude.' + r['damage_id']
                     and saved['action_id'] == r['action_id'] and exact(saved['spec'], {'method': 'd20', 'modifier': expected['modifier']}),
                     'COMMON_DAMAGE', 'Actual source replacement save/DC differs')
                if replacement['applied']: hp_after = 1
            else:
                need(replacement is None, 'COMMON_DAMAGE', 'Unexpected zero-HP replacement')
            need(r["event_id"] == e["event_id"] and r["root_action_id"] == e["root_action_id"] and r["request_id"] == e["request_id"]
                 and r["raw_amount"] == raw and r["amount"] == amount and r["hp_before"] == target["hp"] and r["temp_before"] == target["temp_hp"]
                 and r["hp_after"] == hp_after and r["temp_after"] == temp_after
                 and all(exact(p[k], r[k]) for k in ("damage_id", "source_actor_id", "target_id", "amount", "damage_type", "hp_before", "hp_after", "temp_before", "temp_after", "damage_roll_ref")), "COMMON_DAMAGE", "HP/temporary HP differs from single source replay")
            target.update(hp=hp_after, temp_hp=temp_after)
            if hp_after == 0 and hp_damage > 0 and not target['death']['dead']:
                survival.zero_hp_effect(target, state['actor_origins'][r['target_id']]['source']['kind'],
                    hp_before=r['hp_before'], hp_damage=hp_damage, critical=r['critical'],reset_stable=pack.source_material.get('world_spells_passives',{}).get('features',{}).get('world_survival') is True)
            if w["on_hit"] == "ghoul_paralysis" and hp_after > 0:
                riders.append((r["action_id"], r["target_id"], e["seq"]))
        elif p['type'] == 'turn_started':
            turn_actor, turn_token = p['actor_id'], p['turn_token']
        elif p['type'] == 'turn_ended':
            turn_actor = turn_token = None
        elif p['type'] == 'death_save_resolved':
            origin = state['actor_origins'][p['actor_id']]
            need(origin['source']['kind'] == 'pc' and p['actor_id'] == turn_actor and p['turn_token'] == turn_token
                 and p['turn_token'] not in death_saves_seen, 'COMMON_SURVIVAL', 'Death save belongs to one actual unstable PC turn start')
            body = current[p['actor_id']]
            need(body['hp'] == p['hp_before'] == 0 and not body['death']['stable'] and not body['death']['dead'],
                 'COMMON_SURVIVAL', 'Death save requires an actually unstable zero-HP body')
            fact = state['random_facts'].get(p['roll_ref'])
            need(fact is not None and fact['actor_id'] == p['actor_id'] and fact['key'] == 'death_save.' + p['turn_token']
                 and exact(fact['spec'], {'method': 'd20', 'modifier': 0}), 'COMMON_SURVIVAL', 'Death save requires its actual d20+0 random fact')
            if not selected_abilities.enabled(pack): need(e['seq'] >= 3 and state['events'][e['seq'] - 2]['payload']['type'] == 'roll_recorded'
                 and state['events'][e['seq'] - 2]['payload']['roll_ref'] == p['roll_ref']
                 and state['events'][e['seq'] - 3]['payload']['type'] == 'turn_started'
                 and state['events'][e['seq'] - 3]['payload']['actor_id'] == p['actor_id']
                 and state['events'][e['seq'] - 3]['payload']['turn_token'] == p['turn_token'],
                 'COMMON_SURVIVAL', 'Death save must immediately follow its actual turn-start roll')
            outcome = fact['outcome']; face = outcome['faces'][outcome['kept_index']]
            if selected_abilities.enabled(pack):
                inp = state['action_inputs'].get(fact['action_id'])
                need(inp is not None and inp['operation'] == 'start_hooks' and inp['intent']['actor_id'] == p['actor_id']
                     and inp['intent']['turn_token'] == p['turn_token'], 'COMMON_SURVIVAL', 'Death save must belong to its actual personal start frame')
            bonus = selected_abilities.adjustment(state, p['roll_ref'], e['seq'])
            expected, hp_after = survival.death_save_effect(body['death'], face, bonus)
            need(p['face'] == face and p['success'] is (face != 1 and face + bonus >= 10) and p['crit'] is (face == 20) and p['fumble'] is (face == 1)
                 and p['successes'] == expected['successes'] and p['failures'] == expected['failures']
                 and p['stable'] is expected['stable'] and p['dead'] is expected['dead'] and p['hp_after'] == hp_after,
                 'COMMON_SURVIVAL', 'Recorded death-save face/counters/HP differ from the actual random fact')
            death_saves_seen.add(p['turn_token'])
            body['hp'] = hp_after; body['death'] = expected
        elif p["type"] == "condition_immune":
            origin = state["actor_origins"][p["target_id"]]
            need(actors.immune_to_ghoul(origin), "COMMON_EFFECT", "Source category immunity is not present")
        elif p["type"] == "condition_applied":
            effect = state["effects"].get(p["effect_id"])
            need(effect is not None and p["effect_id"] not in effects_seen, "COMMON_EFFECT", "Effect needs one exact application")
            document(effect, "CommonEffect"); effects_seen.add(p["effect_id"])
            save = state["random_facts"][p["save_roll_ref"]]
            target = state["actor_origins"][p["target_id"]]
            need(not actors.immune_to_ghoul(target) and save["key"] == "ghoul_save" and save["outcome"]["total"] + selected_abilities.adjustment(state, p['save_roll_ref'], e['seq']) < 10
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
                need(fact is not None and fact["key"] == "saveends." + p["effect_id"] and fact["actor_id"] == p["target_id"] and fact["outcome"]["total"] + selected_abilities.adjustment(state, p['save_roll_ref'], e['seq']) >= 10
                     and exact(fact["spec"], {"method": "d20", "modifier": target["body"]["save_modifiers"].get("con", target["body"]["abilities"]["con"])}), "COMMON_EFFECT", "Real successful target end-turn save required")
            else:
                need(p["reason"] in ("duration_turn_cap", "duration_clock"), "COMMON_EFFECT", "Closed source expiry reason required")
            removed[p["effect_id"]] = e
            active.pop(p["effect_id"])
        elif p['type']=='harpy_song_maintained':
            inp=next((v for v in state['action_inputs'].values() if v['intent']['request_id']==e['request_id']),None)
            need(inp is not None and inp['operation']=='harpy_continue' and inp['intent']['actor_id']==p['actor_id']
                 and inp['facts']['source_action']['song_effect_id']==p['effect_id'] and rule_effects[p['effect_id']]['status']=='active',
                 'HARPY_SOURCE','The actual paid bonus action maintains this same active song')
        elif p['type'] == 'source_save_resolved':
            from .source_saves import validate as validate_source_save
            validate_source_save(state, e, current, rule_effects)
        elif p['type'] == 'illusion_investigated':
            expected = rule_effects.get(p['effect_id'])
            inp = next((v for v in state['action_inputs'].values() if v['intent']['request_id'] == e['request_id']), None)
            fact = state['random_facts'].get(p['roll_ref'])
            adjustment = rule_audit.attack_adjustment(state, inp['action_id'], e['seq']) if inp is not None else 0
            symbolic = state['actor_origins'][p['actor_id']]['projection']['attack_roll_method'] == 'jiaobei'
            spec = {'method': 'jiaobei', 'purpose': 'ability_check'} if symbolic else {'method': 'd20', 'modifier': inp['facts']['illusion']['modifier']}
            if not symbolic and set(current[p['actor_id']]['conditions']) & {'poisoned', 'frightened', 'frightened_frozen'}: spec['selection'] = 'lower'
            success = fact['outcome']['success'] if symbolic and fact is not None else fact['outcome']['total'] + selected_abilities.adjustment(state, p['roll_ref'], e['seq']) - adjustment >= expected['parameters']['save_dc'] if fact is not None and expected is not None else None
            need(expected is not None and expected['status'] == 'active' and expected['recipe_key'] == 'minor_illusion' and inp is not None
                 and inp['operation'] == 'investigate_illusion' and inp['intent']['actor_id'] == p['actor_id']
                 and inp['facts']['illusion']['effect_id'] == p['effect_id'] and p['actor_id'] in expected['parameters']['known_by']
                 and p['actor_id'] not in expected['parameters']['disbelieved_by'] and fact is not None and fact['action_id'] == inp['action_id']
                 and fact['key'] == 'illusion_investigation' and exact(fact['spec'], spec) and (not symbolic or adjustment == 0)
                 and p['success'] is success, 'COMMON_RULE_SOURCE', 'Actual observed source Investigation result required')
            if p['success']: expected['parameters']['disbelieved_by'].append(p['actor_id'])
        elif p['type'] == 'healing_committed':
            rule_audit.healing(state, p, current)
        elif p['type'] == 'rule_effect_created':
            effect = state['effects'].get(p['effect_id'])
            need(effect is not None and p['effect_id'] not in effects_seen, 'COMMON_EFFECT', 'Actual source rule effect required once')
            elapsed = sum(row['delta_ms'] for row in state['clock']['slices'] if events[row['event_id']]['seq'] < e['seq'])
            expected = rule_audit.initial_rule_effect(state, effect, e, elapsed, current, pack)
            need(p['target_id'] == effect['target_id'] and p['recipe_key'] == effect['recipe_key'], 'COMMON_EFFECT', 'Rule effect application identity differs')
            if effect['recipe_key'] == 'dissonant_whispers':
                need('deafened' not in current[p['target_id']]['conditions'] and 'frightened' not in current[p['target_id']]['condition_immunities'], 'COMMON_EFFECT', 'Deafness/immunity cannot gain this source fear')
            effects_seen.add(p['effect_id']); rule_effects[p['effect_id']] = expected
            if effect['concentration_owner_id'] is not None:
                current[effect['concentration_owner_id']]['concentration_effect_id'] = effect['effect_id']
            if effect['condition'] is not None: active[p['effect_id']] = (effect['target_id'], effect['condition'])
        elif p['type'] == 'rule_effect_advanced':
            expected = rule_effects.get(p['effect_id'])
            inp = next((v for v in state['action_inputs'].values() if v['intent']['request_id'] == e['request_id']), None)
            need(expected is not None and expected['status'] == 'active' and inp is not None and inp['operation'] == 'end_turn'
                 and inp['intent']['actor_id'] == p['target_id'] == expected['expiry']['actor_id'] and expected['expiry']['boundary'] == 'end'
                 and p['boundary'] == 'turn_end' and p['before_remaining'] == expected['expiry']['remaining_count']
                 and p['after_remaining'] == p['before_remaining'] - 1, 'COMMON_EFFECT', 'Source duration changes only at actual target end turn')
            expected['expiry']['remaining_count'] = p['after_remaining']; expected['remaining_turns'] = p['after_remaining']
        elif p['type'] == 'rule_effect_ended':
            expected = rule_effects.get(p['effect_id'])
            need(expected is not None and expected['status'] == 'active' and p['target_id'] == expected['target_id'], 'COMMON_EFFECT', 'Only actual live source effect can end')
            valid = p['reason'] == 'source_turn_expiry' and expected['expiry']['remaining_count'] == 0 or p['reason'] == 'source_clock_expiry' and expected['expiry']['kind'] not in ('permanent','until_long_rest') \
                 and sum(row['delta_ms'] for row in state['clock']['slices'] if events[row['event_id']]['seq'] <= e['seq']) >= expected['expires_elapsed_ms']
            if p['reason'] == 'concentration_broken':
                owner = expected['concentration_owner_id']; body = current.get(owner)
                need(body is not None and body['concentration_effect_id'] == expected['effect_id'], 'COMMON_EFFECT', 'Only actual active source concentration may break')
                if body['hp'] == 0 or set(body['conditions']) & {'incapacitated', 'paralyzed', 'stunned', 'unconscious'}:
                    valid = p['roll_ref'] is None
                else:
                    saved = state['random_facts'].get(p['roll_ref'])
                    damage = next((r for r in state['damage_resolutions'] if saved is not None and saved['key'] == 'concentration.' + r['damage_id']), None)
                    valid = damage is not None and damage['damage_id'] in damage_seen and damage['target_id'] == owner and damage['amount'] > 0 \
                        and saved['action_id'] == damage['action_id'] and exact(saved['spec'], {'method': 'd20', 'modifier': body['save_modifiers'].get('con', body['abilities']['con'])}) \
                        and saved['outcome']['total'] + selected_abilities.adjustment(state, p['roll_ref'], e['seq']) < max(10, damage['amount'] // 2)
            elif p['reason']=='harpy_save_ends':
                valid=expected['recipe_key']=='harpy_charmed' and any(row['payload']['type']=='source_save_resolved'
                    and row['payload']['effect_id']==p['effect_id'] and row['payload']['success'] is True
                    and row['payload']['roll_ref']==p['roll_ref'] and row['request_id']==e['request_id'] for row in state['events'][:e['seq']-1])
            elif p['reason'] in ('harpy_stopped','harpy_not_maintained','harpy_source_incapacitated'):
                owner=expected['target_id'];inp=next((v for v in state['action_inputs'].values() if v['intent']['request_id']==e['request_id']),None)
                valid=expected['recipe_key']=='harpy_song' and (p['reason']=='harpy_source_incapacitated'
                    and (current[owner]['hp']==0 or bool(set(current[owner]['conditions'])&{'incapacitated','paralyzed','unconscious','stunned'}))
                    or inp is not None and inp['intent']['actor_id']==owner and inp['operation']==('harpy_stop' if p['reason']=='harpy_stopped' else 'end_turn'))
            elif p['reason'] == 'concentration_replaced':
                source = next((v for v in state['action_inputs'].values() if v['intent']['request_id'] == e['request_id']), None)
                valid = source is not None and source['operation'] in ('cloud_daggers', 'faerie_fire', 'hideous_laughter', 'hold_person') and source['intent']['actor_id'] == expected['concentration_owner_id']
            elif p['reason'] == 'source_ended':
                parent = rule_effects.get(expected['dependent_on'])
                valid = parent is not None and parent['status'] == 'ended'
            elif p['reason'] in ('source_save_ends', 'source_damage_save_ends'):
                saves = [row for row in state['events'][:e['seq'] - 1] if row['request_id'] == e['request_id'] and row['payload']['type'] == 'source_save_resolved'
                         and row['payload']['effect_id'] == p['effect_id'] and row['payload']['roll_ref'] == p['roll_ref'] and row['payload']['success'] is True]
                valid = len(saves) == 1 and expected['recipe_key'] in ('hold_person', 'hideous_laughter')
                if valid: valid = saves[0]['payload']['save_key'].startswith('damage_save.') == (p['reason'] == 'source_damage_save_ends')
            elif p['reason'] == 'next_attack_consumed':
                fact = state['random_facts'].get(p['roll_ref'])
                valid = expected['recipe_key'] == 'vicious_mockery' and fact is not None and fact['key'] == 'attack' and fact['actor_id'] == expected['target_id'] \
                    and any(row['payload']['type'] == 'attack_resolved' and row['payload']['attack_roll_ref'] == p['roll_ref'] for row in state['events'][:e['seq'] - 1])
            elif p['reason'] in ('illusion_recast', 'stood_up'):
                inp = next((v for v in state['action_inputs'].values() if v['intent']['request_id'] == e['request_id']), None)
                valid = inp is not None and inp['intent']['actor_id'] == expected['target_id'] and (
                    p['reason'] == 'illusion_recast' and expected['recipe_key'] == 'minor_illusion' and inp['operation'] == 'minor_illusion' or
                    p['reason'] == 'stood_up' and expected['recipe_key'] == 'survival.prone' and inp['operation'] == 'stand')
            elif p['reason'] == 'combat_ended':
                valid = (expected['concentration_owner_id'] is not None or expected['recipe_key'] in ('disengage','hidden')) and any(row['payload']['type'] == 'combat_ended' and row['request_id'] == e['request_id'] for row in state['events'][:e['seq'] - 1])
            elif p['reason'] == 'bardic_consumed':
                raw = state['random_facts'].get(p['roll_ref'])
                valid = expected['recipe_key'] == 'bardic_inspiration' and raw is not None and raw['key'].startswith('bardic_inspiration.') and raw['actor_id'] == expected['target_id']
            elif p['reason'] == 'configuration_changed':
                inp = next((v for v in state['action_inputs'].values() if v['intent']['request_id'] == e['request_id']), None)
                valid = inp is not None and inp['intent']['actor_id'] == expected['target_id'] and (expected['recipe_key'],inp['operation']) in {
                    ('bardic_roll_setting','bardic_roll'),('hidden','hide'),('disengage','disengage')}
            elif p['reason'] == 'personal_start_expiry':
                valid = expected['recipe_key'] == 'disengage' and any(row['payload']['type'] == 'turn_started' and row['request_id'] == e['request_id']
                    and row['payload']['actor_id'] == expected['target_id'] for row in state['events'][:e['seq'] - 1])
            elif p['reason'] == 'hidden_attack':
                raw = state['random_facts'].get(p['roll_ref'])
                valid = expected['recipe_key'] == 'hidden' and raw is not None and raw['key'] == 'attack' and raw['actor_id'] == expected['target_id']
            elif p['reason'] == 'left_concealment':
                inp = next((v for v in state['action_inputs'].values() if v['intent']['request_id'] == e['request_id']), None)
                valid = expected['recipe_key'] == 'hidden' and inp is not None and inp['operation'] in ('move','jump') and inp['intent']['actor_id'] == expected['target_id']
            need(valid, 'COMMON_EFFECT', 'Actual source expiry, damage save or replacement required to end an effect')
            expected.update(status='ended', removed_event_id=e['event_id']); active.pop(p['effect_id'], None)
            if expected['concentration_owner_id'] is not None and current[expected['concentration_owner_id']]['concentration_effect_id'] == expected['effect_id']:
                current[expected['concentration_owner_id']]['concentration_effect_id'] = None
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
            ref = next(key for key, value in state['random_facts'].items() if value is saves[0])
            pending = any(f['resolution'].get('pending_save', {}).get('roll_ref') == ref for f in state['frames'])
            if not pending and saves[0]["outcome"]["total"] + selected_abilities.adjustment(state, ref) < 10 and "paralyzed" not in target["body"]["condition_immunities"]:
                eid = identity("common.effect", [action_id, target_id, "stormwreck_ghoul#/actions/claw"])
                need(eid in state["effects"] and state["effects"][eid]["target_id"] == target_id, "COMMON_EFFECT", "Actual failed ghoul save cannot omit its source effect")
    for eid, effect in state["effects"].items():
        if effect['kind'] == 'CommonRuleEffect':
            need(exact(rule_effects.get(eid), effect), 'COMMON_EFFECT', 'Rule effect final state differs from actual source history')
            continue
        pending_refs = {f['resolution']['pending_save']['roll_ref'] for f in state['frames'] if 'pending_save' in f['resolution']}
        saves = [f for ref, f in state["random_facts"].items() if f["key"] == "saveends." + eid and ref not in pending_refs]
        initial_count = carried_initial[eid]['remaining_turns'] if eid in carried_initial else 10
        need(uint(effect["remaining_turns"]) and effect["remaining_turns"] == initial_count - len(saves)
             and effect["status"] == ("ended" if eid in removed else "active"), "COMMON_EFFECT", "Actual source duration/save history differs")
        if eid in carried_initial:
            expected = deepcopy(carried_initial[eid]); expected.update(remaining_turns=initial_count - len(saves),
                status='ended' if eid in removed else 'active', removed_event_id=removed[eid]['event_id'] if eid in removed else None)
            need(exact(expected, effect), 'WORLD_CARRIED_SOURCE', 'Imported independent effect must retain actual initial source and later removals')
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
        if inp["operation"] in ('move','jump'):
            plan = c["proof"]
            space.validate_plan(plan, pack)
            before = plan["authority_before"]
            from .regions import at_seq
            need(exact(before['effect_regions'], at_seq(state, before['at_event_seq'])), 'COMMON_ACTION_INPUT', 'Movement must bind actual source regions at its planning checkpoint')
            need(uint(before["at_event_seq"]) and before["at_event_seq"] < len(bodies), "COMMON_ACTION_INPUT", "Original source event checkpoint required")
            for aid, actor in before["actors"].items():
                need(aid in bodies[before["at_event_seq"]] and exact(actor["source"], state["actor_origins"][aid]["source"])
                     and exact(actor["body"], bodies[before["at_event_seq"]][aid]), "COMMON_ACTION_INPUT", "Movement proof changes actual source actor facts")
            if inp['operation'] == 'jump':
                from .jumps import facts as jump_facts
                need(exact(inp['facts'],{'jump':jump_facts(before,i['actor_id'],i['target']['entity_ids'][0],i['movement'],pack)}),
                     'COMMON_ACTION_INPUT','Actual jump must retain its selected Strength, support and author model')
        elif inp["operation"] in ("attack", "opportunity", 'offhand'):
            row = next(row for row in state['budget_history'] if row['operation'] == 'settle' and row['input']['intent']['request_id'] == i['request_id'] and row['input']['stage'] == 'cost_commit')
            basis = {**state, 'spatial': historical, 'effects':selected_abilities.effects_at(state,row['at_event_seq']), 'actors': {aid: {**state['actor_origins'][aid], 'body': body} for aid, body in bodies[row['at_event_seq']].items()}}
            tid = i['target']['entity_ids'][0]
            basis=perception.at_seq(basis,row['at_event_seq'])
            expected = actors.attack_facts(basis, i['actor_id'], tid, i['choices']['weapon_instance_id'], pack, operation=inp['operation'])
            expected_facts={'weapon':expected}
            from .world_passives import enabled as passives_enabled,attack_reasons
            if passives_enabled(pack):expected_facts['attack_reasons']=attack_reasons(basis,i['actor_id'],tid,expected,pack)
            need(exact(inp['facts'], expected_facts) and c['proof'] is None, 'COMMON_ACTION_INPUT', 'Actual carried weapon/range/effect line differs')
        elif inp['operation'] in ('harpy_song','harpy_continue','harpy_stop'):
            from .harpy import preflight as source_preflight
            row=next(row for row in state['budget_history'] if row['operation']=='settle' and row['input']['intent']['request_id']==i['request_id'] and row['input']['stage']=='cost_commit')
            basis={**state,'spatial':historical,'effects':selected_abilities.effects_at(state,row['at_event_seq']),
                'actors':{aid:{**state['actor_origins'][aid],'body':body} for aid,body in bodies[row['at_event_seq']].items()}}
            basis=perception.at_seq(basis,row['at_event_seq'])
            need(exact(source_preflight(basis,i,inp['operation'],pack),inp['facts']) and c['proof'] is None,
                 'HARPY_SOURCE','The actual source song action must retain current hearing/eligibility and source body')
        elif inp['operation'] in {'bardic_grant','bardic_roll','bardic_use','dash','disengage','hide','equip'}:
            row = next(row for row in state['budget_history'] if row['operation'] == 'settle' and row['input']['intent']['request_id'] == i['request_id'] and row['input']['stage'] == 'cost_commit')
            basis = {**state, 'spatial':historical, 'effects':selected_abilities.effects_at(state,row['at_event_seq']),
                'actors':{aid:{**state['actor_origins'][aid],'body':body} for aid,body in bodies[row['at_event_seq']].items()}}
            basis=perception.at_seq(basis,row['at_event_seq'])
            need(exact(selected_abilities.preflight(basis,i,inp['operation'],pack,reaction=inp['parent_window_id'] is not None),inp['facts'])
                 and c['proof'] is None, 'COMMON_ACTION_INPUT', 'Actual selected-ability source/target differs')
        elif inp['operation'] in capability_rules.SPELL_OPERATIONS:
            from .capability_rules import spell_facts
            row = next(row for row in state['budget_history'] if row['operation'] == 'settle' and row['input']['intent']['request_id'] == i['request_id'] and row['input']['stage'] == 'cost_commit')
            basis = {**state, 'spatial': historical, 'effects':selected_abilities.effects_at(state,row['at_event_seq']), 'actors': {aid: {**state['actor_origins'][aid], 'body': body} for aid, body in bodies[row['at_event_seq']].items()}}
            basis=perception.at_seq(basis,row['at_event_seq'])
            need(exact(spell_facts(basis, i, inp['operation'], pack), inp['facts']) and c['proof'] is None, 'COMMON_ACTION_INPUT', 'Actual selected spell source/range/eligibility differs')
        elif inp['operation'] == 'investigate_illusion':
            from .illusions import facts as illusion_facts
            row = next(row for row in state['budget_history'] if row['operation'] == 'settle' and row['input']['intent']['request_id'] == i['request_id'] and row['input']['stage'] == 'cost_commit')
            basis = {**state, 'spatial': historical, 'effects': deepcopy(state['effects']), 'actors': {aid: {**state['actor_origins'][aid], 'body': body} for aid, body in bodies[row['at_event_seq']].items()}}
            # Observer disbelief is replayed separately; preflight occurred
            # before this action's successful investigation.
            for effect in basis['effects'].values():
                if effect.get('recipe_key') != 'minor_illusion': continue
                effect['status'] = 'active' if events[effect['applied_event_id']]['seq'] <= row['at_event_seq'] and (effect['removed_event_id'] is None or events[effect['removed_event_id']]['seq'] > row['at_event_seq']) else 'ended'
                effect['parameters']['disbelieved_by'] = [event['payload']['actor_id'] for event in state['events'][:row['at_event_seq']] if event['payload']['type'] == 'illusion_investigated' and event['payload']['effect_id'] == effect['effect_id'] and event['payload']['success']]
            basis=perception.at_seq(basis,row['at_event_seq'])
            need(exact(illusion_facts(basis, i['actor_id'], i['target']['object_id'], pack), inp['facts']) and c['proof'] is None, 'COMMON_ACTION_INPUT', 'Actual observed image and saved Investigation source required')
        else:
            need(inp['operation'] in ('end_turn', 'start_hooks', 'cutting_words', 'uncanny_dodge', 'sneak_attack', 'stand') and inp['facts'] == {} and c['proof'] is None,
                 'MISSING_RESOLVER', 'Unimplemented operation cannot enter a saved action input')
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


def _window_budget_checkpoints(state, events):
    """Collect only the historical responder bases used by actual windows."""
    checkpoints = {}
    for wid, window in state["windows"].items():
        document(window, "CommonReactionWindow")
        need(wid == window["window_id"] and window["root_action_id"] in state["receipts"], "COMMON_WINDOW", "Actual root window required")
        trigger, opened = events.get(window["trigger"]["event_id"]), events.get(window["opened_event_id"])
        required_type = 'spatial_boundary_reached' if window['trigger']['kind'] == 'opportunity' else 'reaction_triggered'
        need(trigger is not None and trigger["payload"]["type"] == required_type and opened is not None
             and opened["payload"]["type"] == "reaction_opened" and trigger["seq"] < opened["seq"], "COMMON_WINDOW", "Real reached boundary must precede actual offered window")
        if required_type == 'reaction_triggered':
            need(trigger['payload']['trigger_kind'] == window['trigger']['kind'] and trigger['payload']['phase'] == window['trigger']['phase']
                 and trigger['payload']['subject_id'] == window['trigger']['subject_id'], 'COMMON_WINDOW', 'Actual source trigger/phase differs')
        for responder in window["responders"]:
            closed(responder, {"entity_id", "options"}, "COMMON_WINDOW")
            need(responder['entity_id'] in state['actors'], 'COMMON_WINDOW', 'A source responder must be an actual participant')
            checkpoints[(opened['seq'], responder['entity_id'])] = None
    return checkpoints


def _windows_frames(state, pack, events, bodies, checkpoints):
    from . import reaction_audit
    for wid, window in state['windows'].items():
        opened = events[window['opened_event_id']]
        for responder in window['responders']:
            basis = checkpoints[(opened['seq'], responder['entity_id'])]
            for option in responder["options"]:
                closed(option, {"option_id", "definition_id", "policy", "action_intent", "context", "facts", "budget_quote", "costs", "uses_reaction_resource"}, "COMMON_WINDOW")
                reaction_audit.option(state, window, responder, option, opened, bodies, pack)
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
        need(0 < len(state["frames"]) <= 64 and root_id in state["receipts"], "COMMON_CONTINUATION", "Bounded actual pending source stack required")
        r = state["receipts"][root_id]
        need(r["status"] == "pending" and exact(r["continuation_stack"], [continuation(f) for f in state['frames']]) and len(r["pending_window_ids"]) == 1,
             "COMMON_CONTINUATION", "Saved continuation copy differs from real frame")
        previous = None
        for frame in state['frames']:
            inp = state['action_inputs'].get(frame['action_id'])
            need(inp is not None and all(exact(frame[k], v) for k, v in inp.items()) and frame['root_action_id'] == root_id
                 and frame['parent_frame_id'] == previous, 'COMMON_CONTINUATION', 'Immutable source input/root/ancestry changed')
            reaction_audit.pending_frame(state, frame, bodies, pack); previous = frame['frame_id']
        top = state['frames'][-1]; window = state['windows'][r['pending_window_ids'][0]]
        step = {'attack': 'attack_reactions', 'bardic_attack':'attack_reactions', 'check': 'check_reactions', 'sneak': 'sneak', 'damage': 'damage_reactions', 'opportunity': 'resolve'}.get(window['trigger']['kind'], top['step'] if window['trigger']['kind'] == 'bardic_save' and 'pending_save' in top['resolution'] else None)
        need(window['continuation_frame_id'] == top['frame_id'] and top['step'] == step, 'COMMON_CONTINUATION', 'Saved stage must match actual current top window')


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


def _commands(state, pack):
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
            action = raw.get("action")
            extras={'destination'} if action=='move' else {'point'} if action=='cast' else {'connection_id'} if action=='use_connection' else set()
            closed(raw, set(raw) & ({"action", "actor_id", "target_id", 'target_ids', 'anchor_id', 'illusion_id', 'spell', 'definition_id', 'slot_level', "direction", "displacement_u", "weapon_instance_id", "expected_revision",'hand','bonus','enabled','weapon_instance_ids'}|extras), "COMMON_COMMAND_RECORD")
            expected = 'cast' if 'spell' in pack.definition(i['definition_id'])['tags'] else {'action.turn_start_hook': 'start_hooks', 'action.move': 'move',
                'action.end_turn': 'end_turn', 'action.stand': 'stand', 'action.investigate_illusion': 'investigate_illusion','action.jump':'jump','action.harpy.song':'harpy_song','action.harpy.continue':'harpy_continue',
                'action.harpy.stop':'harpy_stop','action.harpy.forced_move':'harpy_forced_move','action.harpy.hook_finish':'start_hooks'}.get(i['definition_id'], 'attack')
            operation = pack.operation(i['definition_id'])
            if operation in {'bardic_grant','bardic_roll','dash','disengage','hide','equip'}: expected = operation
            if i['definition_id']=='action.move' and i['movement'].get('connection_id') is not None:expected='use_connection'
            need(action == expected and raw.get("actor_id") in (None, i["actor_id"]), "COMMON_COMMAND_RECORD", "Cached actor/operation differs from actual action")
            if "expected_revision" in raw: need(exact(raw["expected_revision"], i["expected_revision"]), "COMMON_COMMAND_RECORD", "Original revision differs")
            if action == 'investigate_illusion': need(exact(i['target'], {'type': 'object', 'object_id': raw.get('illusion_id')}), 'COMMON_COMMAND_RECORD', 'Cached image object differs')
            elif action=='use_connection' or action=='move' and 'destination' in raw:
                need(not {'target_id','target_ids','anchor_id','direction','displacement_u'}&set(raw)
                    and exact(i['target'],{'type':'entities','entity_ids':[i['actor_id']]}),
                    'COMMON_COMMAND_RECORD','A map movement retains its own actual actor target')
            elif action=='cast' and 'point' in raw:
                from .validation import bp
                from .map_actions import point_anchor
                bp(raw['point'],'Position')
                need(operation in ('cloud_daggers','faerie_fire','minor_illusion') and not {'anchor_id','target_id','target_ids'}&set(raw)
                    and exact(i['target'],{'type':'entities','entity_ids':[point_anchor(raw['point'])]}),
                    'COMMON_COMMAND_RECORD','Cached selected point differs from the canonical source spell origin')
            elif action not in ('end_turn', 'start_hooks', 'stand','bardic_roll','dash','disengage','hide','equip','harpy_song','harpy_continue','harpy_stop'): need(exact(i["target"]["entity_ids"], [raw['anchor_id']] if 'anchor_id' in raw else raw.get('target_ids') or [raw.get("target_id")]), "COMMON_COMMAND_RECORD", "Cached target differs")
            if action == 'bardic_roll': need(raw.get('enabled') is i['choices']['enabled'], 'COMMON_COMMAND_RECORD', 'Cached configuration differs')
            if action == 'equip': need(exact(raw.get('weapon_instance_ids'),i['choices']['weapon_instance_ids']), 'COMMON_COMMAND_RECORD', 'Cached weapon set differs')
            if action == 'attack': need((raw.get('hand','main') == 'offhand') == (operation == 'offhand'), 'COMMON_COMMAND_RECORD', 'Cached attack hand differs')
            if action in ('dash','disengage','hide') and 'bonus' in raw: need(type(raw['bonus']) is bool and i['definition_id'].endswith('.bonus' if raw['bonus'] else '.main'), 'COMMON_COMMAND_RECORD', 'Cached bonus selection differs')
            if action == 'cast':
                need(raw.get('definition_id', i['definition_id']) == i['definition_id']
                     and raw.get('spell', pack.definition(i['definition_id'])['display_name']) == pack.definition(i['definition_id'])['display_name'], 'COMMON_COMMAND_RECORD', 'Cached spell source differs')
                slot = i['choices']['spell_slot']
                if slot is not None: need(type(raw.get('slot_level', pack.policy(i['definition_id'])['minimum_slot'])) is int
                    and raw.get('slot_level', pack.policy(i['definition_id'])['minimum_slot']) == slot['level'], 'COMMON_COMMAND_RECORD', 'Cached selected slot differs')
            if action=='use_connection':
                need(exact(i['movement'],{'direction':'connection','displacement_u':None,'destination':None,'connection_id':raw.get('connection_id')}),
                    'COMMON_COMMAND_RECORD','Cached actual stair differs from the paid connection proof')
            elif action=='move' and 'destination' in raw:
                from .validation import bp
                bp(raw['destination'],'Position')
                need(exact(i['movement'],{'direction':None,'displacement_u':None,'destination':raw['destination']}),
                    'COMMON_COMMAND_RECORD','Cached supported destination differs from the paid movement proof')
            elif action in ('move','jump','harpy_forced_move'): need(exact(i["movement"], {"direction": raw.get("direction"), "displacement_u": raw.get("displacement_u"), "destination": None, **({'mode':'jump'} if action == 'jump' else {})}), "COMMON_COMMAND_RECORD", "Cached movement differs from paid proof")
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
    expected_first, presented_through, ended = 1, 0, False
    for e in state["events"]:
        p = e["payload"]
        if p["type"] == "round_read_opened":
            first = max(expected_first, presented_through + 1) if ended else expected_first
            need(exact(p["event_range"], {"first_seq": first, "last_seq": e["seq"] - 1}), "COMMON_READ_GATE", "Settled range must contain precisely the unpresented actual events")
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
                ended = True
                continue
            extras = {"generation_id", "event_id"} if op in ("narrative_ready", "narrative_failed") else set()
            closed(data, {"combat_id", "round", "event_range"} | extras)
            need(data["combat_id"] == state["combat"]["combat_id"] and data["round"] == gate["completed_round"]
                 and exact(data["event_range"], gate["settled_event_range"]) and gate["status"] == "awaiting", "COMMON_READ_GATE", "Control belongs to the actual pending settled round")
            presentations.append({"request_id": e["request_id"], "scope": deepcopy(command["scope"]), "operation": op, "data": deepcopy(data)})
            if p["type"] == "round_read_acknowledged":
                need(op == "ack_round" and gate["presentation"] in ("narrative_ready", "combat_log_selected"), "COMMON_READ_GATE", "Only presented actual read material can be acknowledged")
                gate.update(status="acknowledged", ack_request_id=e["request_id"])
                if not ended:
                    expected_first = e["seq"] + 1
            else:
                need(op == p["operation"], "COMMON_READ_GATE", "Read event differs from original control")
                if op in ("narrative_ready", "narrative_failed"):
                    need(gate["presentation"] == "generating" and data["generation_id"] == generation and p["narrative_event_id"] == data["event_id"], "COMMON_READ_GATE", "Actual active generation fact required")
                    gate.update(presentation=op, narrative_event_id=data["event_id"] if op == "narrative_ready" else None,
                                narrative_failure_event_id=data["event_id"] if op == "narrative_failed" else None)
                    if op == "narrative_ready":
                        presented_through = max(presented_through, data["event_range"]["last_seq"])
                elif op == "retry_narrative":
                    need(gate["presentation"] == "narrative_failed", "COMMON_READ_GATE", "Retry requires its recorded failure")
                    gate.update(presentation="generating", narrative_failure_event_id=None)
                    generation = identity("common.narrative", [state["combat"]["combat_id"], gate["completed_round"], e["request_id"]])
                else:
                    need(op == "choose_log_only" and gate["presentation"] == "narrative_failed", "COMMON_READ_GATE", "Log-only selection requires its recorded failure")
                    gate.update(presentation="combat_log_selected", log_only_choice_request_id=e["request_id"])
                    presented_through = max(presented_through, data["event_range"]["last_seq"])
    need(exact(gate, state["combat"]["round_read_gate"]) and generation == state["narrative_generation_id"]
         and exact(presentations, state["presentations"]) and exact(policies, state["reaction_policies"])
         and state["round_first_seq"] == expected_first, "COMMON_READ_GATE", "Stored gate/controls must equal actual event replay")


def validate_state(state, pack):
    from .validation_scope import validate
    verified(pack)
    return validate(state, pack, _validate_state_full, domain='common3.integrity.full_state')


def _validate_state_full(state, pack):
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
    window_budgets = _window_budget_checkpoints(state, events)
    budget.validate_history(state, pack, checkpoints=window_budgets)
    space.validate(state["spatial"], pack)
    bodies = _bodies(state, pack, events)
    from .regions import validate as validate_regions
    validate_regions(state, pack, events, bodies)
    _actions(state, pack, events, bodies)
    _windows_frames(state, pack, events, bodies, window_budgets)
    _receipts(state, events)
    _commands(state, pack)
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
