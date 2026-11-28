"""Trusted ordinary-combat driver using only the selected space strategy."""
from . import perception
from .contracts import need, RuntimeRule
from . import space, effects

MAX_STEPS = 24


def _seat(state, aid):
    return next(p["controller"] for p in state["combat"]["participants"] if p["entity_id"] == aid)


def _targets(state, aid, pack):
    factions = {p["entity_id"]: p["faction_id"] for p in state["combat"]["participants"]}
    candidates = [tid for tid in perception.ids(state, aid, pack)
                  if tid != aid and factions[tid] != factions[aid] and state["actors"][tid]["body"]["hp"] > 0]
    return sorted(candidates, key=lambda tid: (perception.range_result(state, aid, tid, 0, pack)["distance_u"], tid))


def drive(bridge, pack, provider, request_id, *, current, commit, autonomous_intent=None, response_decider=None):
    steps, reactions = [], []
    for index in range(MAX_STEPS):
        state = current()
        combat = state["combat"]
        if state['pending_turn_hooks'] and combat['pending_root_action_id'] is None:
            out = bridge.settle_hooks(state, pack, provider)
            for offset, proposal in enumerate(out['proposals']): commit(proposal, index * 16 + offset)
            continue
        if combat["phase"] == "ended": return {"state": state, "stop": "combat_ended", "steps": steps, "reactions": reactions}
        result = bridge.battle_outcome(state)
        if result is not None and combat["pending_root_action_id"] is None:
            return {"state": state, "stop": "outcome", "outcome": result, "steps": steps, "reactions": reactions}
        if combat["phase"] == "awaiting_round_read": return {"state": state, "stop": "round_read", "steps": steps, "reactions": reactions}
        if combat["phase"] == "awaiting_reaction":
            r = state["receipts"][combat["pending_root_action_id"]]
            w = state["windows"][r["pending_window_ids"][0]]
            if any(_seat(state, x["entity_id"]) == "player" for x in w["responders"]):
                return {"state": state, "stop": "player_reaction", "steps": steps, "reactions": reactions}
            out = bridge.autonomous_response(state, pack, provider, response_decider=response_decider)
            if not out["proposals"]: return {"state": state, "stop": out.get('stop', "awaiting_reaction"), "steps": steps, "reactions": reactions}
            for offset, proposal in enumerate(out["proposals"]): commit(proposal, index * 16 + offset)
            reactions.extend(out["choices"])
            continue
        aid = combat["selected_actor_id"]
        need(combat["phase"] == "active_turn" and aid in state["actors"], "COMMON_TURN", "Actual active selected actor required")
        if _seat(state, aid) == "player": return {"state": state, "stop": "player_turn", "steps": steps, "reactions": reactions}
        if _seat(state, aid) == 'autonomous_player':
            # The companion's selected intent comes from its trusted owner;
            # ordinary enemy policy must not silently choose for this seat.
            command = autonomous_intent(state, aid) if autonomous_intent is not None else None
            if command is None:
                return {'state': state, 'stop': 'autonomous_choice_required', 'steps': steps, 'reactions': reactions}
            need(type(command) is dict and command.get('actor_id') == aid,
                 'AUTONOMOUS_INTENT', 'Trusted intent must belong to the actual autonomous seat')
            proposal = bridge.commit(state, pack, command, f'{request_id}:autonomous:{index}', provider, authority='engine')
            commit(proposal, index * 16 + 15)
            steps.append({'kind': command['action'], 'actor_id': aid})
            continue
        actor = state["actors"][aid]
        # A prone hostile that is no longer incapacitated must use the actual
        # standing port before attack/move. Tasha's independent survival.prone
        # outlives the spell; without this it stays down and skips every turn.
        if 'prone' in actor['body']['conditions'] and not effects.incapacitated(actor):
            candidate = {"action": "stand", "actor_id": aid}
            try:
                checked = bridge.preview(state, pack, candidate, f"{request_id}:stand-preview:{index}", authority="engine")
                if checked['legal']:
                    proposal = bridge.commit(state, pack, candidate, f"{request_id}:stand:{index}", provider, authority="engine")
                    commit(proposal, index * 16 + 15)
                    steps.append({"kind": "stand", "actor_id": aid})
                    continue
            except RuntimeRule as exc:
                if exc.code not in ("INSUFFICIENT_RESOURCE", "MISSING_RESOLVER", "INVALID_TARGET"):
                    raise
        from .harpy import enemy_command
        command = enemy_command(state,aid,pack) if 'world_spells_passives' in pack.source_material else None
        if command is not None:
            try:
                if not bridge.preview(state,pack,command,f'{request_id}:source-preview:{index}',authority='engine')['legal']:command=None
            except RuntimeRule as exc:
                if exc.code not in ('CLIMB_HAZARD_UNSUPPORTED','CASTING_SILENCED'):raise
                command=None
        if command is None and not effects.incapacitated(actor):
            budget = actor["projection"]["budget"]
            can_attack = any(g["kind"] == "action" and g["remaining"] for g in budget["grants"]) or any(s["remaining"] for s in budget["attack_sequences"])
            targets = _targets(state, aid, pack)
            if can_attack:
                for tid in targets:
                    candidate = {"action": "attack", "actor_id": aid, "target_id": tid}
                    if actor["source"]["profile"].get("template_key")=="stormwreck_harpy":
                        main=any(g["kind"]=="action" and g["remaining"] for g in budget["grants"])
                        candidate["weapon_instance_id"]=aid+(".claw" if main else ".club")
                    try:
                        checked = bridge.preview(state, pack, candidate, f"{request_id}:preview:{index}:{tid}", authority="engine")
                        if checked['legal']:
                            command = candidate; break
                    except RuntimeRule as exc:
                        if exc.code not in ("OUT_OF_RANGE", "INSUFFICIENT_RESOURCE", "MISSING_RESOLVER", "ROLL_METHOD", "CLIMB_HAZARD_UNSUPPORTED"): raise
                if (command is None and targets and actor['source']['profile'].get('template_key')!='stormwreck_harpy'
                        and not set(actor['body']['conditions'])&{'frightened_frozen','prone','grappled','restrained'}):
                    tid = targets[0]
                    remaining = sum(g["remaining"] for g in budget["grants"] if g["kind"] == "movement")
                    from .actors import weapon
                    selected = next(w["instance_id"] for w in actor["body"]["equipment"] if w["equipped"])
                    reach = weapon(actor, selected, pack)["reach_u"]
                    distance = perception.range_result(state, aid, tid, reach, pack)["distance_u"]
                    amount = min(remaining, max(0, distance - reach))
                    route=state['spatial']['authority'].get('route')
                    if route is not None:
                        from .support_geometry import cost
                        meta=state['spatial']['source']['declaration']['setup'].get('world_scene',{})
                        start=route['offsets_u'][aid];sign=1 if route['offsets_u'][tid]>start else -1
                        lo=0;hi=amount
                        while lo<hi:
                            mid=(lo+hi+1)//2
                            if cost(start,start+sign*mid,meta,actor,pack)<=remaining:lo=mid
                            else:hi=mid-1
                        amount=lo
                    if amount > 0:
                        candidate = {"action": "move", "actor_id": aid, "target_id": tid, "direction": "approach", "displacement_u": amount}
                        try:
                            checked = bridge.preview(state, pack, candidate, f"{request_id}:move-preview:{index}", authority="engine")
                            if checked['legal']: command = candidate
                        except RuntimeRule as exc:
                            if exc.code not in ("OUT_OF_RANGE", "INSUFFICIENT_RESOURCE", "MISSING_RESOLVER", "KNOWN_BLOCKED", "COMMON_ROUTE_DISCOVERY_PENDING"): raise
        if command is None:
            proposal = bridge.end_turn(state, pack, f"{request_id}:end:{index}", provider, actor_id=aid, authority="engine")
            kind = "end_turn"
        else:
            proposal = bridge.commit(state, pack, command, f"{request_id}:action:{index}", provider, authority="engine")
            kind = command["action"]
        commit(proposal, index * 16 + 15)
        steps.append({"kind": kind, "actor_id": aid})
    return {"state": current(), "stop": "step_limit", "steps": steps, "reactions": reactions}
