"""One actual action executor: preflight, costs, random facts, effects and stack.

Only trusted engine-owned state and a physically verified RuntimePack enter this
boundary. Public callers submit intentions/responses, never costs or HP patches.
"""
from copy import deepcopy

from service.combat_rules import CONTRACT_VERSION
from service.combat_rules.bp_b.budget import make_context, make_intent, prepare_budget, commit_budget, resume_budget
from service.combat_rules.costs import bound_costs
from service.combat_rules.validator import fingerprint, query_identity, validate_document
from service.combat_space.paths import prefix_at

from . import TRANSACTION_POLICY_VERSION
from .common import require, identity, shared, RuntimeRule
from .installation import RuntimePack
from . import movement, effects, lifecycle, weapons
from .map_adapter import cloud_area
from .spatial_profiles import layered, require_same_layer
from .state import emit, phase, roll, record_debits, pause, sync_combat, finish_proposal, continuation_frame

ATTACKS = {"attack", "offhand", "opportunity", "monster_attack", "fire_bolt"}
SPELLS = {"fire_bolt", "magic_missile", "healing_word", "cure_wounds", "dissonant_whispers", "counterspell", "shield", "cloud_daggers", "misty_step"}


def _actor(state, actor_id):
    require(actor_id in state["actors"], "INVALID_TARGET", "Actor is outside this combat")
    return state["actors"][actor_id]


def _usage_key(actor_id, turn_token):
    return actor_id + "|" + turn_token


def _within(state, actor_id, target_id, maximum_u, pack, *, melee):
    result = movement.answer(state, actor_id, {"type": "range", "actor_id": actor_id, "target_id": target_id,
        "measurement": "footprint_edge_3d" if melee else "origin_aim_3d", "maximum_u": maximum_u,
        "maximum_height_delta_u": None}, pack)
    return result["within_range"]


def _attack_mode(state, actor_id, target_id, value, pack):
    """Melee/thrown/ranged from source bands and the actual target distance."""
    if value["special_kind"] == "net": return "thrown"
    if value["ammunition"] is not None: return "ranged"
    if value["thrown"] is not None:
        return "melee" if _within(state, actor_id, target_id, value["reach_u"], pack, melee=True) else "thrown"
    return "melee"


def _is_light(pack, weapon):
    return weapon.get("kind") == "weapon" and weapons.facts(pack, weapon["source_pointer"])["light"]


def _weapon(state, actor, intent, pack, operation):
    """Source-driven weapon facts, ability/proficiency and actual range gates.

    Every damage die, damage type and range band is re-read from the installed
    equipment5e.json bytes.  Materialized loadout facts are cross-checked, not
    trusted.  Missing proficiency removes the proficiency bonus; it never
    rejects the attack.
    """
    selected = intent["choices"]["weapon_instance_id"]
    weapon = next((w for w in actor["body"]["equipment"] if w["instance_id"] == selected and w["equipped"]), None)
    require(weapon is not None, "ITEM_REQUIRED", "Choose a currently equipped source weapon")
    if actor["source"]["kind"] != "pc": return deepcopy(weapon)
    require(weapon.get("source_id") == weapons.SOURCE_ID, "WEAPON_SOURCE", "PC weapon needs an installed equipment source")
    value = weapons.facts(pack, weapon["source_pointer"])
    require(weapon.get("source_value_fingerprint") == value["source_value_fingerprint"], "WEAPON_SOURCE",
            "Weapon facts do not match actual installed source bytes")
    materialized = {"dice": value["dice"] or "", "damage_type": value["damage_type"] or "", "reach_u": value["reach_u"],
                    "finesse": value["finesse"], "ranged": value["ammunition"] is not None}
    for key, expected in materialized.items():
        if key in weapon:
            actual = str(weapon[key]).lower() if key == "dice" else weapon[key]
            require(actual == expected, "WEAPON_SOURCE", "Materialized weapon fact differs from installed source: " + key)
    grip = weapon.get("grip") or "one_handed"
    require(grip in ("one_handed", "two_handed"), "WEAPON_GRIP", "Grip must be one_handed or two_handed")
    if grip == "two_handed":
        require(operation != "offhand", "OFFHAND_TWO_HANDED", "A two-handed grip cannot make an offhand attack")
        require(value["versatile_dice"] is not None or value["two_handed"], "WEAPON_GRIP",
                "This source weapon has no two-handed grip")
    if value["two_handed"]:
        require(operation != "offhand", "OFFHAND_TWO_HANDED", "A two-handed weapon cannot make an offhand attack")
    targets = intent["target"].get("entity_ids") or []
    require(len(targets) == 1, "INVALID_TARGET", "Weapon attack needs exactly one currently observed target")
    target_id = targets[0]
    profile = actor["source"]["profile"]
    mode = _attack_mode(state, intent["actor_id"], target_id, value, pack)
    if operation == "offhand":
        require(value["light"], "OFFHAND_LIGHT_REQUIRED", "Offhand attack requires a light weapon")
        others = [w for w in actor["body"]["equipment"]
                  if w["instance_id"] != selected and w.get("equipped") and w.get("kind") == "weapon"]
        require(any(_is_light(pack, w) for w in others), "OFFHAND_LIGHT_REQUIRED",
                "Two-weapon fighting needs another light weapon in the other hand")
    if mode == "ranged":
        ammunition = weapon.get("ammunition_remaining")
        require(ammunition is None or (type(ammunition) is int and ammunition > 0), "AMMUNITION_EMPTY",
                "This weapon has no ammunition left")
        if value["loading"]:
            used = state.get("weapon_usage", {}).get(_usage_key(intent["actor_id"], intent["turn_token"]), [])
            require(selected not in used, "WEAPON_LOADING", "This loading weapon already fired in this turn")
    if mode == "melee":
        movement.range_and_effect(state, intent["actor_id"], target_id, value["reach_u"], pack, melee=True)
    else:
        band = value["ammunition"] or value["thrown"]
        movement.range_and_effect(state, intent["actor_id"], target_id, band["long_u"], pack, melee=False)
    disadvantage = weapons.heavy_disadvantage(profile, value, mode)
    if value["special_kind"] == "lance" and mode == "melee" and _within(state, intent["actor_id"], target_id, 5000, pack, melee=True):
        disadvantage = True  # Unmounted lance is awkward against a target within 5 ft.
    if mode != "melee":
        if _within(state, intent["actor_id"], target_id, 5000, pack, melee=False): disadvantage = True
        band = value["ammunition"] or value["thrown"]
        if not _within(state, intent["actor_id"], target_id, band["normal_u"], pack, melee=False): disadvantage = True
    ability = weapons.attack_ability(value, actor["body"])
    proficient = weapons.proficient(profile, pack, value["name"])
    attack_modifier = ability + (weapons.proficiency_bonus(profile) if proficient else 0)
    if isinstance(weapon.get("attack_modifier"), int):
        require(weapon["attack_modifier"] == attack_modifier, "WEAPON_SOURCE",
                "Materialized attack modifier differs from installed source/profile")
    damage_modifier = (min(0, ability) if operation == "offhand" and "two_weapon_fighting" not in actor["projection"]["capabilities"]
                       else ability)
    dice = value["versatile_dice"] if grip == "two_handed" and value["versatile_dice"] else value["dice"]
    require(dice is not None or value["special_kind"] == "net", "WEAPON_SOURCE", "Weapon has no source damage die")
    return {**deepcopy(value), "attack_mode": mode, "attack_modifier": attack_modifier,
            "damage_modifier": damage_modifier, "damage_dice": dice, "proficient": proficient,
            "disadvantage": disadvantage, "grip": grip, "ranged": value["ammunition"] is not None}


def preflight(state, intent, pack, *, authority="player", reaction=False):
    require(isinstance(pack, RuntimePack), "INSTALLATION_REQUIRED", "Only a physically verified runtime installation is executable")
    require(state["recovery_status"] == "ready", "NEEDS_RECOVERY", "Uncertain state cannot execute")
    shared(intent, pack)
    require(intent["rules"] == state["rules"] == pack.pin and intent["scope"] == state["scope"], "VERSION_MISMATCH", "Action belongs to another scope/content selection")
    require(intent["expected_revision"] == state["revision"] and intent["scene_revision"] == state["scene"]["revision"], "STALE_REVISION", "Action was selected at a different state/scene revision")
    actor = _actor(state, intent["actor_id"])
    require(intent["turn_token"] == actor["projection"]["budget"]["turn_token"], "NOT_YOUR_TURN", "Personal turn token changed")
    definition, operation = pack.definition(intent["definition_id"]), pack.operation(intent["definition_id"])
    if "engine_only" in definition["tags"]: require(authority == "engine", "ENGINE_HOOK_ONLY", "Only the trusted scheduler may execute a lifecycle effect action")
    require(intent["definition_version"] == definition["definition_version"], "VERSION_MISMATCH", "Definition version differs")
    c = state["combat"]
    if not reaction:
        require(c["pending_root_action_id"] is None, "PENDING_ROOT", "Only the offered reaction may write during a pending root")
        require(c["phase"] != "awaiting_round_read", "ROUND_READ_REQUIRED", "Read/ack the settled round before opening the next")
        hook = operation == "start_hooks" and authority == "engine" and state["pending_turn_hooks"] and state["pending_turn_hooks"][0] == intent["actor_id"]
        require(not state["pending_turn_hooks"] or hook, "PENDING_TURN_HOOK", "Complete the actual current start hooks before any ordinary action")
        require(c["phase"] == "active_turn" and (c["selected_actor_id"] == intent["actor_id"] or hook) and actor["projection"]["budget"]["phase"] == "active",
                "NOT_YOUR_TURN", "Select this actor's active personal turn first")
        seat = next(p["controller"] for p in c["participants"] if p["entity_id"] == intent["actor_id"])
        require(authority == "engine" or seat == "player", "AUTONOMOUS_SEAT", "A player cannot take over an autonomous seat")
        require("own_turn" in definition["timing"], "REACTION_TRIGGER_REQUIRED", "A reaction needs its actual offered window")
    else: require("reaction" in definition["timing"], "REACTION_TRIGGER_REQUIRED", "Window cannot authorize an ordinary action")
    require(operation in ("end_turn", "start_hooks") or not effects.incapacitated(actor), "INCAPACITATED", "Actor cannot perform this action")
    known = next((k for k in state["scene"]["knowledge"] if k["observer_id"] == intent["actor_id"]), None)
    require(known is not None, "OBSERVER_UNKNOWN", "Trusted observer snapshot is missing")
    target = intent["target"]
    targets = target.get("entity_ids", [])
    current_ids = {e["entity_id"] for e in known["entity_observations"] if e["visibility"] == "current"} | {intent["actor_id"]}
    require(set(targets) <= current_ids, "INVALID_TARGET", "Selected entity is not currently observed")
    for tid in targets:
        require(tid in state["actors"] and not state["actors"][tid]["body"]["death"]["dead"], "INVALID_TARGET", "Target is not a valid living participant")
    facts = {}
    family = pack.family_recipe(intent["definition_id"])
    if family is not None: facts["family_recipe"] = family
    if operation in ATTACKS - {"fire_bolt"}:
        weapon = _weapon(state, actor, intent, pack, operation)
        facts["weapon"] = deepcopy(weapon)
        if actor["source"]["kind"] != "pc":
            facts["weapon"]["damage_modifier"] = 0
            for tid in targets: movement.range_and_effect(state, intent["actor_id"], tid, weapon["reach_u"], pack, melee=True)
    if operation in SPELLS or family is not None and family["delivery"] == "spell":
        require("silenced" not in actor["body"]["conditions"] or operation == "counterspell", "CASTING_SILENCED", "This source spell requires verbal components")
        for tid in targets:
            maximum = family["maximum_range_u"] if family is not None else 60000 if operation != "magic_missile" else 120000
            movement.range_and_effect(state, intent["actor_id"], tid, maximum, pack, melee=maximum == 5000)
            require(movement.visible(state, intent["actor_id"], tid, pack), "INVALID_TARGET", "Required current visibility is absent")
    if family is not None:
        require(all(state["actors"][tid]["body"]["creature_type"] not in family["excludes_types"] for tid in targets), "INVALID_TARGET", "Source excludes this creature type")
        require(family["modifier"] == "none" or actor["body"]["spell_ability"] is not None, "SPELL_ABILITY", "Real source spellcasting ability is absent")
    if operation == "dissonant_whispers":
        require(all(type(state["actors"][tid]["body"]["save_modifiers"].get("wis", state["actors"][tid]["body"]["abilities"]["wis"])) is int for tid in targets),
                "STATBLOCK_ADAPTER_REQUIRED", "Target's real source WIS save is missing; no guessed modifier")
    if operation == "stand": require("prone" in actor["body"]["conditions"], "INVALID_TARGET", "Actor is already standing")
    if operation in ("move", "jump"):
        require(not set(actor["body"]["conditions"]) & {"frightened_frozen", "grappled", "restrained"}, "MOVEMENT_DISABLED", "Current condition prevents voluntary movement")
        context = movement.plan(state, intent, definition, pack)
    else:
        context = make_context(actor["projection"], pack, scope=state["scope"], revision=state["revision"], scene_identity=query_identity(state["scene"], intent["actor_id"]))
    if family is not None and family["delivery"] == "item":
        item = next((i for i in actor["projection"]["item_resources"] if i["item_instance_id"] == intent["choices"]["item_instance_id"]), None)
        equipment = next((i for i in actor["body"]["equipment"] if i["instance_id"] == intent["choices"]["item_instance_id"]), None)
        require(item is not None and equipment is not None and equipment["source_id"] == "equipment5e.json" and equipment["source_pointer"] == "/gear/治疗药水",
                "ITEM_REQUIRED", "Only the actually held installed healing potion recipe is executable")
        if targets: movement.range_and_effect(state, intent["actor_id"], targets[0], 5000, pack, melee=True)
    if operation == "door":
        oid = target.get("object_id")
        observation = next((o for o in known["door_observations"] if o["door_id"] == oid and o["visibility"] == "current"), None)
        require(observation is not None, "INVALID_TARGET", "Door is not currently observed")
        require(oid in state["ordinary_door_ids"], "DOOR_RECIPE_REQUIRED", "Only an explicitly authored ordinary unlocked door uses simple interaction")
        from shapely.geometry import Point
        from service.combat_space.geometry import polygon
        obstacle = next((o for o in known["geometry_snapshot"]["obstacles"] if o["obstacle_id"] == observation["last_known_state"]["obstacle_id"]), None)
        position = movement.entity(state["scene"], intent["actor_id"])["position"]
        radius = movement.entity(state["scene"], intent["actor_id"])["footprint"]["radius_u"]
        require(obstacle is not None and polygon(obstacle["polygon"]).distance(Point(position["x_u"], position["y_u"])) - radius <= 5000
                and position["z_u"] <= obstacle["z_max_u"] + 5000 and position["z_u"] + actor["body"]["physical_template"]["height_u"] >= obstacle["z_min_u"] - 5000,
                "OUT_OF_RANGE", "Ordinary door is outside actual interaction reach")
        facts["door_id"] = oid
    if operation == "layer_connection":
        from .scene_interactions import connection
        facts["connection"] = connection(state, intent["actor_id"], intent["definition_id"].removeprefix("action.connection."), pack)
    if operation == "scene_interaction":
        from .scene_interactions import interaction_for_object
        facts["scene_interaction"] = interaction_for_object(state, intent["actor_id"], target["object_id"], pack)
    if operation in ("cloud_daggers", "misty_step"):
        # Exact point/landing legality is checked by BQ in the effect plan before
        # initial payment. A spell's path-shaped intent is not a walking quote.
        require(target["type"] == "point", "INVALID_TARGET", "Use the installed explicit point selection")
        point = target["position"]
        origin = movement.entity(state["scene"], intent["actor_id"])["position"]
        require_same_layer(state, origin, point)
        from service.combat_space.geometry import distance_3d
        require(distance_3d(origin, point) <= 60000, "OUT_OF_RANGE", "Source spell range is60ft")
        if operation == "cloud_daggers":
            clear = movement.answer(state, intent["actor_id"], {"type": "line_of_effect", "actor_id": intent["actor_id"],
                "target": point, "penetration_rule_id": "runtime.solid.v1"}, pack)
            require(clear["clear"], "KNOWN_BLOCKED", "已知墙壁或楼板挡住了法术落点")
            facts["area"] = cloud_area(point)
        if operation == "misty_step":
            from service.combat_space.scene import compile_scene
            from service.combat_space.trajectories import build_trajectory
            from service.combat_space.navigation import point_legal
            if layered(state):
                from .layered2d import compile_layer, point_visible
                compiled = compile_layer(state, pack, origin["layer_id"], intent["actor_id"])
                require(point_visible(state, intent["actor_id"], point, pack, compiled=compiled), "KNOWN_BLOCKED", "迷踪步需要同层可见落点")
            else:
                compiled = compile_scene(state["scene"], intent["actor_id"], installed_content=pack.installation, policies=movement.policies(state))
            actual = compiled.entity(intent["actor_id"])
            require(point_legal(compiled, point, intent["actor_id"], actual["footprint"], actual.get("movement_modes", ["walk"])), "KNOWN_BLOCKED", "迷踪步落点不能容纳当前身体")
            facts["trajectory"] = build_trajectory(compiled, intent["actor_id"], [origin, point], mode="teleport", source_id=identity("teleport", intent))
    prepared = prepare_budget(pack, actor["projection"], intent, context)
    require(prepared["can_execute_whole_action"], "MISSING_RESOLVER", "Missing mechanics may not be paid/executed")
    return {"definition": definition, "operation": operation, "context": context, "prepared": prepared, "facts": facts}


def preview(state, intent, pack, *, authority="player"):
    snapshot = fingerprint(state)
    try:
        result = preflight(state, intent, pack, authority=authority)
        d, q, context = result["definition"], result["prepared"]["quote"], result["context"]
        document = {"kind": "ActionPreview", "contract_version": CONTRACT_VERSION, "preview_id": identity("preview", intent),
            "intent_fingerprint": fingerprint(intent), "based_on_revision": state["revision"], "identity": query_identity(state["scene"], intent["actor_id"]),
            "definition_id": d["definition_id"], "legal": True, "costs": bound_costs(q), "budget_quote": q,
            "legal_target_ids": list(intent["target"].get("entity_ids", [])), "legal_object_ids": [intent["target"]["object_id"]] if intent["target"]["type"] == "object" else [],
            "path": deepcopy(context["path"]), "area": deepcopy(result["facts"].get("area")), "known_risks": [], "missing_choices": [], "reasons": [], "check_methods": deepcopy(d["checks"]),
            "side_effects": {"dice_rolled": 0, "resources_spent": 0, "state_writes": 0}}
        shared(document, pack)
        return document
    finally: require(fingerprint(state) == snapshot, "PREVIEW_MUTATION", "Read-only preview altered its input")


def _frame(intent, prepared, root_id, parent=None, window_id=None):
    action_id = root_id if parent is None else identity("child", [root_id, intent["request_id"]])
    return {"frame_id": identity("frame", action_id), "action_id": action_id, "root_action_id": root_id,
            "parent_frame_id": parent["frame_id"] if parent else None, "parent_window_id": window_id,
            "intent": deepcopy(intent), "context": deepcopy(prepared["context"]), "operation": prepared["operation"], "facts": deepcopy(prepared["facts"]),
            "step": "declare", "phase": "cost_commit", "trigger_event_id": None, "processed_event_ids": [], "paid_costs": [],
            "path_cursor": None, "opened_triggers": [], "check_adjustment": 0, "packets": [], "packet_index": 0,
            "extra_damage": 0, "outcome": "succeeded", "waiting_boundary": None}


def _pay(state, receipt, frame, pack, *, nested=None):
    aid = frame["intent"]["actor_id"]
    require(frame["action_id"] not in state["action_inputs"], "ACTION_INPUT_REUSE", "One immutable input record per actual root/child execution")
    state["action_inputs"][frame["action_id"]] = {k: deepcopy(frame[k]) for k in
        ("action_id", "root_action_id", "frame_id", "parent_frame_id", "parent_window_id", "intent", "context", "operation", "facts")}
    if frame["operation"] == "end_turn": result = None
    else:
        result = commit_budget(pack, state["actors"][aid]["projection"], frame["intent"], frame["context"], stage="cost_commit",
            execution_binding={"root_action_id": receipt["action_id"], "action_id": frame["action_id"], "frame_id": frame["frame_id"]}, nested_reaction=nested)
        state["actors"][aid]["projection"] = result["projection"]
        record_debits(state, receipt, frame, result["debits"])
    event = phase(state, receipt, frame, "cost_commit")
    frame["trigger_event_id"] = event["event_id"]
    state["cost_contexts"][fingerprint(frame["context"])] = deepcopy(frame["context"])
    state["frame_history"][receipt["action_id"]]["frames"][frame["frame_id"]] = {k: deepcopy(frame[k]) for k in ("frame_id", "action_id", "root_action_id", "parent_frame_id", "parent_window_id")} | {"request_id": frame["intent"]["request_id"]}


def submit(state, intent, pack, provider, *, authority="player"):
    require(isinstance(pack, RuntimePack) and state["rules"] == pack.pin and state["recovery_status"] == "ready", "VERSION_MISMATCH", "Exact active installation/recovery state required")
    from .integrity import assert_valid
    assert_valid(state, pack)
    old = next((r for r in state["receipts"].values() if r["intent"]["request_id"] == intent.get("request_id")), None)
    if old is not None:
        require(old["request_fingerprint"] == fingerprint(intent), "REQUEST_REUSE", "Same action request changed its payload")
        return {"state": deepcopy(state), "events": [], "receipt": deepcopy(old), "transaction": None, "replayed": True}
    require(intent.get("request_id") not in state["command_records"], "REQUEST_REUSE", "Request ID already belongs to another command")
    prepared = preflight(state, intent, pack, authority=authority)
    path = prepared["context"]["path"]
    if path is not None and not path["segments"]:
        return {"state": deepcopy(state), "events": [], "receipt": None, "transaction": None, "replayed": False, "noop": True}
    after = deepcopy(state)
    after["revision"] += 1
    action_id = identity("action", [intent["scope"], intent["request_id"]])
    receipt = {"kind": "ActionReceipt", "contract_version": CONTRACT_VERSION, "action_id": action_id, "intent": deepcopy(intent),
        "request_fingerprint": fingerprint(intent), "budget_quote": deepcopy(prepared["prepared"]["quote"]), "status": "pending", "revision": after["revision"],
        "executed_phases": [], "paid_costs": [], "roll_refs": [], "event_range": {"first_seq": len(after["events"]) + 1, "last_seq": len(after["events"]) + 1},
        "continuation_stack": [], "pending_window_ids": [], "path_snapshot": deepcopy(path), "outcome": None}
    after["receipts"][action_id] = receipt
    after["frame_history"][action_id] = {"policy_version": TRANSACTION_POLICY_VERSION, "frames": {}}
    frame = _frame(intent, prepared, action_id)
    _pay(after, receipt, frame, pack)
    _drive(after, receipt, [frame], pack, provider)
    return finish_proposal(state, after, pack, intent["request_id"], receipt, len(state["events"]))


def _reaction_intents(state, receipt, frame, trigger, pack):
    """Each exact source/slot choice is a separately quoted offered option."""
    result = []
    source = frame["intent"]["actor_id"]
    if trigger == "damage" and frame["packets"] and frame["packet_index"] < len(frame["packets"]): source = frame["packets"][frame["packet_index"]].get("source_actor_id", source)
    packet_target = frame["packets"][frame["packet_index"]]["target_id"] if frame["packets"] and frame["packet_index"] < len(frame["packets"]) else None
    for actor_id, actor in state["actors"].items():
        if effects.incapacitated(actor): continue
        candidates = []
        if trigger == "cast" and actor_id != source:
            candidates += [d["definition_id"] for d in pack.definitions.values() if d["display_name"] == "法术反制" and d["definition_id"] in actor["projection"]["known_spell_ids"]]
        if trigger in ("attack", "ability", "damage") and "cutting_words" in actor["projection"]["capabilities"]:
            target_body = state["actors"][source]["body"]
            # 自己的持续效果（例如匕首之云）开始/进入伤害时不能对自己尖刻话语。
            if actor_id != source and "deafened" not in target_body["conditions"] and "charmed" not in target_body["condition_immunities"]:
                candidates.append("action.cutting_words")
        if trigger in ("shield", "missile_shield") and actor_id == (frame["intent"]["target"].get("entity_ids") or [None])[0] and not effects.active_effects(state, actor_id, "runtime.shield"):
            candidates += [d["definition_id"] for d in pack.definitions.values() if d["display_name"] == "护盾术" and d["definition_id"] in actor["projection"]["known_spell_ids"]]
        if trigger == "damage" and packet_target == actor_id and frame["operation"] in ATTACKS and "uncanny_dodge" in actor["projection"]["capabilities"]:
            candidates.append("action.uncanny_dodge")
        if trigger == "sneak" and actor_id == source and _sneak_eligible(state, frame): candidates.append("action.sneak_attack")
        if trigger == "opportunity" and frame["waiting_boundary"] and actor_id == frame["waiting_boundary"]["subject_id"]:
            candidates.append("action.opportunity.jiaobei" if actor["projection"]["attack_roll_method"] == "jiaobei" else "action.opportunity")
        for did in candidates:
            policy = state["reaction_policies"].get(actor_id, {}).get(did, {"policy": "ask", "auto_policy_rule_id": None})
            if policy["policy"] == "off": continue
            d = pack.definition(did)
            # CW is deliberately absent from saves and cup-hit modification.
            if did == "action.cutting_words" and trigger == "attack" and frame.get("attack_result", {}).get("method") == "jiaobei": continue
            grants = []
            possible = True
            for cost in d["cost_templates"]:
                if cost["resource_selector"]["type"] == "selected_grant":
                    pool = pack.policy(did)["class_pool"] if cost["kind"] == "class_resource" else None
                    g = next((g for g in actor["projection"]["budget"]["grants"] if g["kind"] == cost["kind"] and g["remaining"] >= (cost["amount"] or 1)
                              and (not pool or (g["resource"]["namespace"], g["resource"]["resource_id"]) == tuple(pool))
                              and (cost["kind"] != "limited_use" or did in g["allowed_action_ids"])), None)
                    if g is None: possible = False; break
                    grants.append(g["grant_id"])
            if not possible: continue
            slots = [None]
            if pack.policy(did)["minimum_slot"]:
                slots = [{"level": x["level"], "resource": x["resource"]} for x in actor["projection"]["slot_resources"] if x["level"] >= pack.policy(did)["minimum_slot"]]
            for slot in slots:
                rid = identity("response", [receipt["action_id"], frame["frame_id"], trigger, frame["packet_index"], actor_id, did, slot])
                tid = source if did == "action.cutting_words" or pack.operation(did) == "counterspell" else source if trigger == "opportunity" else actor_id
                target = {"type": d["target"]["selection"]}
                if target["type"] == "entities": target["entity_ids"] = [tid]
                weapon = next((w["instance_id"] for w in actor["body"]["equipment"] if w.get("equipped")), None) if trigger == "opportunity" else None
                intent = make_intent(pack, did, actor["projection"], request_id=rid, scope=state["scope"], revision=state["revision"], scene_revision=state["scene"]["revision"],
                                     target=target, grant_ids=grants, spell_slot=slot, weapon_instance_id=weapon)
                try:
                    if did == "action.cutting_words" or pack.operation(did) == "counterspell":
                        movement.range_and_effect(state, actor_id, source, 60000, pack)
                        require(movement.visible(state, actor_id, source, pack), "INVALID_TARGET", "Reaction requires seeing the actual source")
                    prepared = preflight(state, intent, pack, authority="engine", reaction=True)
                except (ValueError, KeyError): continue
                result.append({"actor_id": actor_id, "prepared": prepared, "intent": intent, "policy": policy})
    return result


def _sneak_eligible(state, frame):
    actor_id = frame["intent"]["actor_id"]
    actor = state["actors"][actor_id]
    weapon = frame["facts"].get("weapon")
    if "sneak_attack" not in actor["projection"]["capabilities"] or weapon is None or not (weapon["finesse"] or weapon["ranged"]): return False
    target = frame["intent"]["target"]["entity_ids"][0]
    if frame.get("attack_selection") == "lower": return False
    if frame.get("attack_selection") == "higher": return True
    faction = next(p["faction_id"] for p in state["combat"]["participants"] if p["entity_id"] == actor_id)
    from service.combat_space.geometry import cylinder_distance
    for p in state["combat"]["participants"]:
        ally = p["entity_id"]
        if ally not in (actor_id, target) and p["faction_id"] == faction and not effects.incapacitated(state["actors"][ally]):
            a, b = movement.entity(state["scene"], ally), movement.entity(state["scene"], target)
            if layered(state):
                from .layered2d import distance
                if distance(a, b, edges=True) <= 5000: return True
            elif cylinder_distance(a, b) <= 5000: return True
    return False


def _open(state, receipt, frames, trigger, phase_name, pack):
    frame = frames[-1]
    options = _reaction_intents(state, receipt, frame, trigger, pack)
    group_key = lambda o: trigger + "." + str(frame["packet_index"]) + "." + o["actor_id"] + "." + o["intent"]["definition_id"]
    options = [o for o in options if group_key(o) not in frame["opened_triggers"]]
    if not options: return False
    # Sequential deterministic windows: the full CW decision precedes the
    # victim's independent UD decision; an Ask does not swallow other abilities.
    order = {p["entity_id"]: i for i, p in enumerate(state["combat"]["participants"])}
    options.sort(key=lambda o: (0 if o["intent"]["definition_id"] == "action.cutting_words" else 1, order[o["actor_id"]], o["intent"]["definition_id"]))
    key = group_key(options[0])
    options = [o for o in options if group_key(o) == key]
    frame["opened_triggers"].append(key)
    wid = identity("window", [receipt["action_id"], frame["frame_id"], key])
    event = emit(state, receipt["action_id"], frame["intent"]["request_id"], {"type": "reaction_opened", "window_id": wid, "phase": phase_name}, receipt=receipt)
    responders = {}
    for option in options:
        actor_id = option["actor_id"]
        quote = option["prepared"]["prepared"]["quote"]
        state["cost_contexts"][fingerprint(option["prepared"]["context"])] = deepcopy(option["prepared"]["context"])
        responders.setdefault(actor_id, []).append({"option_id": identity("option", option["intent"]), "definition_id": option["intent"]["definition_id"],
            "costs": bound_costs(quote), "uses_reaction_resource": any(c["kind"] == "reaction" for c in quote["bindings"]),
            **deepcopy(option["policy"]), "action_intent": deepcopy(option["intent"]), "budget_quote": deepcopy(quote)})
    window = {"kind": "ReactionWindow", "contract_version": CONTRACT_VERSION, "window_id": wid, "root_action_id": receipt["action_id"],
        "trigger": {"phase": phase_name, "event_id": event["event_id"], "subject_id": frame["intent"]["actor_id"]},
        "responders": [{"entity_id": aid, "options": opts} for aid, opts in responders.items()], "status": "open", "selected_response": None,
        "continuation_frame_id": frame["frame_id"], "opened_seq": event["seq"], "closed_event_id": None}
    frame["phase"] = phase_name
    frame["trigger_event_id"] = event["event_id"]
    frame["waiting_trigger"] = trigger
    state["windows"][wid] = window
    pause(state, receipt, frames, window)
    return True


def respond(state, response, pack, provider, *, authority="player"):
    require(isinstance(pack, RuntimePack) and state["rules"] == pack.pin and state["recovery_status"] == "ready", "VERSION_MISMATCH", "Exact active installation/recovery state required")
    from .integrity import assert_valid
    assert_valid(state, pack)
    shared(response, pack)
    old = state["responses"].get(response["response_id"])
    if old is not None:
        require(old["response_fingerprint"] == fingerprint(response), "REQUEST_REUSE", "Same response request changed its payload")
        return {"state": deepcopy(state), "events": [], "receipt": deepcopy(state["receipts"][response["root_action_id"]]), "response_receipt": deepcopy(old), "transaction": None, "replayed": True}
    require(state["combat"]["phase"] == "awaiting_reaction" and state["combat"]["pending_root_action_id"] == response["root_action_id"], "PENDING_ROOT", "Response does not own the current pending root")
    require(response["expected_revision"] == state["revision"], "STALE_REVISION", "Response used an outdated pending revision")
    seat = next(p["controller"] for p in state["combat"]["participants"] if p["entity_id"] == response["responder_id"])
    require(authority == "engine" or seat == "player", "AUTONOMOUS_SEAT", "A player cannot answer for an autonomous/hostile seat")
    window = state["windows"].get(response["window_id"])
    require(window is not None and window["status"] == "open" and window["window_id"] in state["receipts"][response["root_action_id"]]["pending_window_ids"], "RESPONSE_WINDOW", "Window is not currently answerable")
    offered = next((r for r in window["responders"] if r["entity_id"] == response["responder_id"]), None)
    require(offered is not None, "RESPONSE_RESPONDER", "Responder was not offered this window")
    option = next((o for o in offered["options"] if o["option_id"] == response["option_id"]), None) if response["decision"] == "accept" else None
    if response["decision"] == "accept":
        require(option is not None and option["action_intent"]["request_id"] == response["response_id"], "RESPONSE_OPTION", "Accept must use the precise independently quoted offered request")
        prepared = preflight(state, option["action_intent"], pack, authority="engine", reaction=True)
        require(prepared["prepared"]["quote"] == option["budget_quote"], "QUOTE_CHANGED", "Offered reaction cost/context changed")
    else: require(response["decision"] == "decline" and response["option_id"] is None, "RESPONSE_OPTION", "Decline selects no option")
    after = deepcopy(state)
    after["revision"] += 1
    receipt = after["receipts"][response["root_action_id"]]
    frames = after["frames"]
    window = after["windows"][response["window_id"]]
    window.update(status="closed", selected_response=deepcopy(response))
    close = emit(after, receipt["action_id"], response["response_id"], {"type": "reaction_responded", "window_id": window["window_id"], "response_id": response["response_id"], "decision": response["decision"]}, receipt=receipt)
    window["closed_event_id"] = close["event_id"]
    rr = {"kind": "ReactionResponseReceipt", "contract_version": CONTRACT_VERSION, "response": deepcopy(response), "response_fingerprint": fingerprint(response),
          "status": "completed", "paid_costs": [], "event_range": {"first_seq": close["seq"], "last_seq": close["seq"]}}
    after["responses"][response["response_id"]] = rr
    receipt["pending_window_ids"] = []
    receipt["continuation_stack"] = []
    if option is not None:
        child = _frame(option["action_intent"], prepared, receipt["action_id"], frames[-1], window["window_id"])
        child["trigger_kind"] = frames[-1]["waiting_trigger"]
        actor = after["actors"][child["intent"]["actor_id"]]
        own_pending = [r for r in actor["projection"]["budget_records"] if r["status"] == "pending"]
        nested = None
        if own_pending:
            parent = next((r for r in reversed(own_pending) if any(f["action_id"] == r["execution"]["action_id"] for f in frames)), None)
            require(parent is not None, "BUDGET_INTERLEAVE", "Reaction cannot use an unrelated actor pending budget")
            nested = {"parent_request_id": parent["request_id"], "window": deepcopy(window), "response": deepcopy(response),
                      "continuation_stack": [continuation_frame(f, receipt, frames[i-1]["frame_id"] if i else None) for i, f in enumerate(frames)]}
        _pay(after, receipt, child, pack, nested=nested)
        rr["paid_costs"] = deepcopy(child["paid_costs"])
        frames.append(child)
    _drive(after, receipt, frames, pack, provider)
    rr["event_range"]["last_seq"] = len(after["events"])
    result = finish_proposal(state, after, pack, response["response_id"], receipt, len(state["events"]))
    result["response_receipt"] = deepcopy(rr)
    return result


def _finish_frame(state, receipt, frames, pack):
    frame = frames[-1]
    if frame["operation"] != "end_turn":
        spent = frame["path_cursor"]["movement_spent_u"] if frame["path_cursor"] is not None else None
        result = resume_budget(pack, state["actors"][frame["intent"]["actor_id"]]["projection"], frame["intent"]["request_id"],
                               outcome=frame["outcome"], movement_spent_u=spent)
        state["actors"][frame["intent"]["actor_id"]]["projection"] = result["projection"]
        record_debits(state, receipt, frame, result["debits"])
    frames.pop()
    if frame["operation"] == "start_hooks":
        require(state["pending_turn_hooks"] and state["pending_turn_hooks"][0] == frame["intent"]["actor_id"], "TURN_HOOK_ORDER", "Start hooks may settle only their exact queued personal token")
        state["pending_turn_hooks"].pop(0)
    if frames:
        parent = frames[-1]
        # Child effects address their exact suspended parent, never a new root.
        if frame["outcome"] == "succeeded":
            op = frame["operation"]
            if op == "counterspell" and frame.get("counter_success", False): parent["outcome"] = "countered"; parent["step"] = "finalize"
            elif op == "cutting_words":
                if frame["trigger_kind"] == "damage":
                    packet = parent["packets"][parent["packet_index"]]
                    before = packet["amount"]
                    packet["amount"] = max(0, before - frame["reduction"])
                    emit(state, receipt["action_id"], frame["intent"]["request_id"], {"type": "damage_modified", "damage_id": packet["damage_id"], "target_id": packet["target_id"],
                        "damage_before": before, "damage_after": packet["amount"], "reason_ability_id": "action.cutting_words"}, receipt=receipt, phase="before_hp_commit")
                else: parent["check_adjustment"] += frame["reduction"]
            elif op == "uncanny_dodge":
                packet = parent["packets"][parent["packet_index"]]
                before = packet["amount"]
                packet["amount"] //= 2
                emit(state, receipt["action_id"], frame["intent"]["request_id"], {"type": "damage_modified", "damage_id": packet["damage_id"], "target_id": packet["target_id"],
                    "damage_before": before, "damage_after": packet["amount"], "reason_ability_id": "action.uncanny_dodge"}, receipt=receipt, phase="before_hp_commit")
            elif op == "sneak_attack":
                parent["extra_damage"] += frame["extra_damage"]
                parent.setdefault("extra_roll_refs", []).append(frame["roll_ids"]["sneak"])
        return
    event = emit(state, receipt["action_id"], receipt["intent"]["request_id"], {"type": "action_completed", "outcome": frame["outcome"]}, receipt=receipt, phase="finalize")
    receipt.update(status="completed", continuation_stack=[], pending_window_ids=[], outcome={"status": frame["outcome"], "reason_rule_id": None if frame["outcome"] == "succeeded" else "runtime.continuation.v1", "final_event_id": event["event_id"]})
    state["frames"] = []
    state["combat"]["pending_root_action_id"] = None
    if state["combat"]["phase"] == "awaiting_reaction": state["combat"]["phase"] = "active_turn"


def _drive(state, receipt, frames, pack, provider):
    while frames:
        f = frames[-1]
        op, aid = f["operation"], f["intent"]["actor_id"]
        if f["step"] == "declare":
            f["step"] = "cast_reactions" if op in SPELLS or f["facts"].get("family_recipe", {}).get("delivery") == "spell" else "resolve"
        if f["step"] == "cast_reactions":
            if _open(state, receipt, frames, "cast", "cost_commit", pack): return
            f["step"] = "resolve"
        if f["step"] == "resolve":
            if op in ATTACKS:
                _attack_roll(state, receipt, f, provider)
                f["step"] = "attack_result"
                if _open(state, receipt, frames, "attack", "after_attack_roll", pack): return
            elif op in ("move", "jump"):
                f["step"] = "moving"
            elif op == "layer_connection":
                f["step"] = "connection_departure"
            elif op == "counterspell":
                parent = frames[-2]
                level = f["intent"]["choices"]["spell_slot"]["level"]
                original_level = parent["intent"]["choices"]["spell_slot"]["level"] if parent["intent"]["choices"]["spell_slot"] else 0
                f["counter_success"] = level >= original_level
                f["counter_dc"] = 10 + original_level
                f["step"] = "counter_result"
                if not f["counter_success"]:
                    body = state["actors"][aid]["body"]
                    require(body["spell_ability"] is not None, "SPELL_ABILITY", "Trusted spellcasting ability is missing")
                    f["counter_result"] = roll(state, receipt, f, "countercheck", "ability_check", {"method": "d20", "modifier": body["abilities"][body["spell_ability"]]}, provider)
                    if _open(state, receipt, frames, "ability", "after_ability_check", pack): return
            else:
                if _simple_effect(state, receipt, f, frames, pack, provider): return
        if f["step"] == "connection_departure":
            from .scene_interactions import connection_step
            if connection_step(state, receipt, f, frames, pack, provider): return
        if f["step"] == "counter_result":
            if not f["counter_success"]: f["counter_success"] = f["counter_result"]["total"] - f["check_adjustment"] >= f["counter_dc"]
            f["step"] = "finalize"
        if f["step"] == "attack_result":
            if _open(state, receipt, frames, "attack", "after_attack_roll", pack): return
            if not _hit(state, f): f["step"] = "finalize"
            else:
                f["step"] = "post_shield"
                if _open(state, receipt, frames, "shield", "after_attack_roll", pack): return
        if f["step"] == "post_shield":
            if not _hit(state, f): f["step"] = "finalize"
            else:
                f["step"] = "weapon_damage"
                if op != "fire_bolt" and _open(state, receipt, frames, "sneak", "before_damage_roll", pack): return
        if f["step"] == "weapon_damage":
            _weapon_damage(state, receipt, f, provider)
            f["step"] = "damage_reactions" if f["packets"] else "finalize"
        if f["step"] == "damage_reactions":
            if _open(state, receipt, frames, "damage", "before_hp_commit", pack): return
            f["step"] = "damage_commit"
        if f["step"] == "damage_commit":
            packet = f["packets"][f["packet_index"]]
            effects.damage(state, receipt, f, packet, provider)
            f["packet_index"] += 1
            if f["packet_index"] < len(f["packets"]): f["step"] = "damage_reactions"; continue
            if op == "dissonant_whispers" and not f["save_success"]:
                target = f["intent"]["target"]["entity_ids"][0]
                if "frightened" not in state["actors"][target]["body"]["condition_immunities"]:
                    effects.add_effect(state, receipt, f, effect_id="runtime.dissonant_whispers", owner_id=aid, subjects=[target],
                        expiry={"kind": "turn_boundary", "actor_id": target, "boundary": "end", "remaining_count": 2}, condition="frightened_frozen")
            f["step"] = "moving" if f.get("resume_movement") else "finalize"
        if f["step"] == "moving":
            if effects.incapacitated(state["actors"][aid]): f.update(step="finalize", outcome="interrupted"); continue
            if f["waiting_boundary"] is not None:
                movement.consume_boundary(state, receipt, f, f["waiting_boundary"])
                f["waiting_boundary"] = None
            stop = movement.next_stop(state, f, pack)
            movement.move_to_stop(state, receipt, f, stop, pack)
            if stop["kind"] == "collision":
                c = stop["collision"]
                if c.subject_kind != "support_loss":
                    emit(state, receipt["action_id"], f["intent"]["request_id"], {"type": "discovery", "observer_id": aid,
                        "subject_id": c.subject_id, "subject_type": "object" if c.subject_kind == "object" else "entity" if c.subject_kind == "entity" else "obstacle", "stop_reason": "unknown_obstacle"}, receipt=receipt, phase="movement_boundary")
                f.update(step="finalize", outcome="interrupted"); continue
            if stop["kind"] == "complete":
                p = prefix_at(f["context"]["path"], f["context"]["path"]["distance_u"], cursor=f["path_cursor"], consume_stop_boundaries=True)
                require(not p.newly_reached_boundaries, "BOUNDARY_ORDER", "Cannot skip unexecuted path boundaries")
                f["path_cursor"] = p.cursor
                movement.set_position(state, aid, p.position, pack)
                f["step"] = "finalize"; continue
            b = stop["boundary"]
            f["waiting_boundary"] = b
            if b["type"] == "opportunity" and not effects.active_effects(state, aid, "runtime.disengage"):
                if _open(state, receipt, frames, "opportunity", "movement_boundary", pack): return
            if b["type"] == "enter":
                packet = _region_packet(state, receipt, f, b["subject_id"], provider)
                if packet is not None:
                    f["packets"] = [packet]; f["packet_index"] = 0; f["resume_movement"] = True; f["step"] = "damage_reactions"; continue
            continue
        if f["step"] == "finalize": _finish_frame(state, receipt, frames, pack)


def _attack_roll(state, receipt, frame, provider):
    actor = state["actors"][frame["intent"]["actor_id"]]
    target = state["actors"][frame["intent"]["target"]["entity_ids"][0]]
    advantage = bool(set(target["body"]["conditions"]) & {"restrained", "paralyzed", "unconscious"})
    disadvantage = bool(set(actor["body"]["conditions"]) & {"blinded", "frightened", "frightened_frozen", "poisoned", "prone", "restrained"})
    if frame["operation"] != "fire_bolt" and frame["facts"].get("weapon", {}).get("disadvantage"):
        disadvantage = True
    if "prone" in target["body"]["conditions"]:
        if frame["operation"] == "fire_bolt": disadvantage = True
        else: advantage = True
    selection = "single" if advantage == disadvantage else "higher" if advantage else "lower"
    frame["attack_selection"] = selection
    if frame["operation"] == "fire_bolt": method, modifier = "d20", actor["body"]["spell_attack_modifier"]
    else: method, modifier = actor["projection"]["attack_roll_method"], frame["facts"]["weapon"]["attack_modifier"]
    require(type(modifier) is int, "ATTACK_SOURCE", "Trusted attack modifier is absent")
    spec = {"method": "jiaobei", "purpose": "attack_hit"} if method == "jiaobei" else {"method": "d20", "modifier": modifier, "selection": selection}
    frame["attack_result"] = roll(state, receipt, frame, "attack", "attack_roll", spec, provider)
    _materialize_attack_use(state, frame)


def _materialize_attack_use(state, frame):
    """Persist the actual release/consumption facts of one fired weapon."""
    if frame["operation"] == "fire_bolt" or frame["facts"].get("weapon", {}).get("source_id") != weapons.SOURCE_ID:
        return
    actor = state["actors"][frame["intent"]["actor_id"]]
    selected = frame["intent"]["choices"]["weapon_instance_id"]
    entry = next((w for w in actor["body"]["equipment"] if w["instance_id"] == selected), None)
    if entry is None: return
    value = frame["facts"]["weapon"]
    if value.get("attack_mode") == "thrown":
        entry["equipped"] = False
    elif value.get("attack_mode") == "ranged":
        ammunition = entry.get("ammunition_remaining")
        if isinstance(ammunition, int):
            require(ammunition > 0, "AMMUNITION_EMPTY", "No ammunition remains")
            entry["ammunition_remaining"] = ammunition - 1
    if value.get("loading"):
        key = _usage_key(frame["intent"]["actor_id"], frame["intent"]["turn_token"])
        state.setdefault("weapon_usage", {}).setdefault(key, []).append(selected)


def _hit(state, frame):
    result = frame["attack_result"]
    if result["method"] == "jiaobei": return result["success"]
    face = result["faces"][result["kept_index"]]
    target = frame["intent"]["target"]["entity_ids"][0]
    ac = state["actors"][target]["body"]["ac"] + (5 if effects.active_effects(state, target, "runtime.shield") else 0)
    return face == 20 or face != 1 and result["total"] - frame["check_adjustment"] >= ac


def _packet(frame, target, amount, kind, ordinal=0):
    return {"damage_id": identity("damage", [frame["action_id"], target, ordinal]), "target_id": target, "amount": amount, "damage_type": kind,
            "critical": frame.get("critical", False), "source_roll_refs": [frame["roll_ids"]["missile." + str(ordinal) if frame["operation"] == "magic_missile" else "damage"]] + frame.get("extra_roll_refs", []),
            "attack_roll_ref": frame.get("roll_ids", {}).get("attack"), "packet_binding": {"type": "action_packet", "ordinal": ordinal}}


def _weapon_damage(state, receipt, frame, provider):
    actor = state["actors"][frame["intent"]["actor_id"]]
    if frame["operation"] == "fire_bolt":
        level = sum(c["level"] for c in actor["source"]["profile"].get("classes", []))
        notation, kind = str(1 + (level >= 5) + (level >= 10) + (level >= 17)) + "d10", "fire"
    else:
        value = frame["facts"]["weapon"]
        if value.get("special_kind") == "net":
            # Source net: no damage; a hit restrains the target.  Escape/size
            # gates are not implemented yet and are reported as a known limit.
            target = frame["intent"]["target"]["entity_ids"][0]
            effects.add_effect(state, receipt, frame, effect_id="runtime.net_restrained", owner_id=frame["intent"]["actor_id"],
                subjects=[target], expiry={"kind": "permanent"}, condition="restrained",
                parameters={"weapon": value["name"], "escape_dc": 10, "escape_action": None})
            frame["packets"] = []
            return
        notation, kind = value.get("damage_dice") or value["dice"], value["damage_type"]
    result = frame["attack_result"]
    frame["critical"] = result["method"] == "d20" and result["faces"][result["kept_index"]] == 20
    from .randomness import dice_spec
    if notation.isdigit(): notation = notation + "d1"  # Source fixed 1 damage stays a real recorded die.
    count, sides, modifier = dice_spec(notation)
    modifier += frame["facts"].get("weapon", {}).get("damage_modifier", 0)
    if frame["critical"]: count *= 2
    notation = f"{count}d{sides}{modifier:+d}"
    damage_roll = roll(state, receipt, frame, "damage", "damage_roll", {"method": "dice", "notations": [notation]}, provider)
    amount = max(0, damage_roll["total"] + frame["extra_damage"])
    if result["method"] == "jiaobei": amount = amount * result["damage_scale"]["numerator"] // result["damage_scale"]["denominator"]
    frame["packets"] = [_packet(frame, frame["intent"]["target"]["entity_ids"][0], amount, kind)]


def _simple_effect(state, receipt, f, frames, pack, provider):
    op, aid = f["operation"], f["intent"]["actor_id"]
    actor = state["actors"][aid]
    targets = f["intent"]["target"].get("entity_ids", [])
    slot = f["intent"]["choices"]["spell_slot"]
    if op in ("budget", "uncanny_dodge"):
        phase(state, receipt, f, "effect_apply")
        f["step"] = "finalize"
    elif op == "end_turn":
        lifecycle.end_personal_turn(state, pack, receipt, f)
        f["step"] = "finalize"
    elif op == "start_hooks":
        effects.expire_boundary(state, receipt, f, aid, "start")
        effects.death_save(state, receipt, f, aid, provider)
        f["packets"] = []
        from service.combat_space.engine import query
        for region in state["scene"]["regions"]:
            if region["effect_instance_id"] not in state["effects"]: continue
            q = {"kind": "SceneQuery", "contract_version": CONTRACT_VERSION, "query_id": identity("start.coverage", [f["action_id"], region["region_id"]]),
                "identity": query_identity(state["scene"]), "input": {"type": "coverage", "area": region["area"], "candidate_entity_ids": [aid],
                    "propagation": {"origin": region["area"].get("center", movement.entity(state["scene"], aid)["position"]), "requires_line_of_effect": True,
                        "penetration_rule_id": "runtime.solid.v1", "floor_policy": "blocked_by_floor"}}}
            covered = movement.authority_answer(state, q["input"], pack)["covered_entity_ids"]
            if aid in covered:
                packet = _region_packet(state, receipt, f, region["region_id"], provider, target_id=aid, trigger="turn_start")
                if packet is not None: f["packets"].append(packet)
        f["step"] = "damage_reactions" if f["packets"] else "finalize"
    elif op == "stand":
        effects.change_condition(state, receipt, f, aid, "prone", "removed", identity("survival", aid))
        f["step"] = "finalize"
    elif op == "disengage":
        effects.add_effect(state, receipt, f, effect_id="runtime.disengage", owner_id=aid, subjects=[aid],
            expiry={"kind": "turn_boundary", "actor_id": aid, "boundary": "end", "remaining_count": 1})
        f["step"] = "finalize"
    elif op == "shield":
        effects.add_effect(state, receipt, f, effect_id="runtime.shield", owner_id=aid, subjects=[aid],
            expiry={"kind": "turn_boundary", "actor_id": aid, "boundary": "start", "remaining_count": 1}, parameters={"ac_bonus": 5, "magic_missile_immunity": True})
        f["step"] = "finalize"
    elif op == "cutting_words":
        level = next(c["level"] for c in actor["source"]["profile"]["classes"] if c["class_id"] == "Bard")
        sides = 6 if level < 5 else 8 if level < 10 else 10 if level < 15 else 12
        result = roll(state, receipt, f, "cutting_words", "damage_roll", {"method": "dice", "notations": ["1d" + str(sides)]}, provider)
        f.update(reduction=result["total"], step="finalize")
    elif op == "sneak_attack":
        parent = frames[-2]
        level = next(c["level"] for c in actor["source"]["profile"]["classes"] if c["class_id"] == "Rogue")
        attack = parent["attack_result"]
        crit = attack["method"] == "d20" and attack["faces"][attack["kept_index"]] == 20
        count = ((level + 1) // 2) * (2 if crit else 1)
        result = roll(state, receipt, f, "sneak", "damage_roll", {"method": "dice", "notations": [str(count) + "d6"]}, provider)
        f.update(extra_damage=result["total"], step="finalize")
    elif op == "door":
        door = next(d for d in state["scene"]["doors"] if d["door_id"] == f["facts"]["door_id"])
        require(door["state"] in ("open", "closed"), "DOOR_CHANGED", "Door cannot be toggled in its changed condition")
        door["state"] = "closed" if door["state"] == "open" else "open"
        state["scene"]["revision"] += 1
        for known in state["scene"]["knowledge"]:
            for observation in known["door_observations"]:
                if observation["door_id"] == door["door_id"] and observation["visibility"] == "current":
                    observation["last_known_state"] = deepcopy(door); known["revision"] += 1
        phase(state, receipt, f, "effect_apply")
        f["step"] = "finalize"
    elif op == "scene_interaction":
        from .scene_interactions import apply_interaction
        apply_interaction(state, receipt, f, pack)
        f["step"] = "finalize"
    elif op == "family.restore_hp":
        from .families import execute_restore_hp
        execute_restore_hp(state, receipt, f, f["facts"]["family_recipe"], provider)
        f["step"] = "finalize"
    elif op == "dissonant_whispers":
        target = targets[0]
        body = state["actors"][target]["body"]
        require(type(actor["body"]["spell_save_dc"]) is int, "SPELL_ABILITY", "Trusted spell DC is absent")
        save = roll(state, receipt, f, "save", "save_roll", {"method": "d20", "modifier": body["save_modifiers"].get("wis", body["abilities"]["wis"])}, provider)
        f["save_success"] = save["total"] >= actor["body"]["spell_save_dc"] or "deafened" in body["conditions"]
        result = roll(state, receipt, f, "damage", "damage_roll", {"method": "dice", "notations": [str(slot["level"] + 2) + "d6"]}, provider)
        f["packets"] = [_packet(f, target, result["total"] // (2 if f["save_success"] else 1), "psychic")]
        f["packets"][0]["save_half"] = {"roll_ref": f["roll_ids"]["save"], "dc": actor["body"]["spell_save_dc"], "success": f["save_success"]}
        f["step"] = "damage_reactions"
    elif op == "magic_missile":
        target = targets[0]
        if "missile_shield.0" not in f["opened_triggers"]:
            f["step"] = "resolve"
            if _open(state, receipt, frames, "missile_shield", "before_damage_roll", pack): return True
        if effects.active_effects(state, target, "runtime.shield"):
            f["step"] = "finalize"
        else:
            f["packets"] = []
            for n in range(slot["level"] + 2):
                result = roll(state, receipt, f, "missile." + str(n), "damage_roll", {"method": "dice", "notations": ["1d4+1"]}, provider)
                f["packets"].append(_packet(f, target, result["total"], "force", n))
            f["step"] = "damage_reactions"
    elif op == "cloud_daggers":
        point = deepcopy(f["intent"]["target"]["position"])
        eid = effects.add_effect(state, receipt, f, effect_id="runtime.cloud_daggers", owner_id=aid, subjects=[aid],
            expiry={"kind": "game_time", "at_ms": state["clock"]["elapsed_ms"] + 60000}, concentration=True,
            parameters={"dice": str(4 + (slot["level"] - 2) * 2) + "d4", "damage_type": "slashing"})
        region = {"region_id": identity("region", eid), "effect_instance_id": eid, "area": cloud_area(point), "blocks_floor": True,
            "terrain_cost_numerator": 1, "terrain_cost_denominator": 1}
        state["scene"]["regions"].append(region); state["scene"]["revision"] += 1
        own = next(k for k in state["scene"]["knowledge"] if k["observer_id"] == aid)
        own["region_observations"].append({"region_id": region["region_id"], "visibility": "current", "last_known_state": deepcopy(region)}); own["revision"] += 1
        from service.combat_space.engine import query
        request = {"kind": "SceneQuery", "contract_version": CONTRACT_VERSION, "query_id": identity("coverage", eid), "identity": query_identity(state["scene"]),
            "input": {"type": "coverage", "area": region["area"], "candidate_entity_ids": list(state["actors"]),
                      "propagation": {"origin": point, "requires_line_of_effect": True, "penetration_rule_id": "runtime.solid.v1", "floor_policy": "blocked_by_floor"}}}
        result = movement.authority_answer(state, request["input"], pack)
        f["packets"] = []
        for tid in result["covered_entity_ids"]:
            p = _region_packet(state, receipt, f, region["region_id"], provider, target_id=tid, trigger="creation")
            if p is not None: f["packets"].append(p)
        f["step"] = "damage_reactions" if f["packets"] else "finalize"
    elif op == "misty_step":
        from service.combat_space.scene import compile_scene
        from service.combat_space.trajectories import build_trajectory
        source, destination = movement.entity(state["scene"], aid)["position"], f["intent"]["target"]["position"]
        if layered(state):
            from .layered2d import compile_layer
            actual = compile_layer(state, pack, source["layer_id"])
        else: actual = compile_scene(state["scene"], installed_content=pack.installation, policies=movement.policies(state))
        try:
            from service.combat_space.navigation import point_legal
            entity = actual.entity(aid)
            require_same_layer(state, source, destination)
            require(point_legal(actual, destination, aid, entity["footprint"], entity["movement_modes"]), "TELEPORT_LANDING_BLOCKED", "落点已不能容纳身体")
            build_trajectory(actual, aid, [source, destination], mode="teleport", source_id=f["facts"]["trajectory"]["path_id"])
        except ValueError: f.update(step="finalize", outcome="interrupted"); return False
        movement.set_position(state, aid, destination, pack)
        phase(state, receipt, f, "effect_apply")
        f["step"] = "finalize"
    else: require(False, "MISSING_RESOLVER", "No effect implementation exists for this installed operation")
    return False


def _region_packet(state, receipt, frame, region_id, provider, *, target_id=None, trigger="enter"):
    region = next((r for r in state["scene"]["regions"] if r["region_id"] == region_id), None)
    if region is None: return None
    effect = state["effects"].get(region["effect_instance_id"])
    if effect is None or effect["lifetime"]["ended"] is not None or effect["effect_id"] != "runtime.cloud_daggers": return None
    target = target_id or frame["intent"]["actor_id"]
    key = identity("trigger", [region["effect_instance_id"], target, trigger, frame["waiting_boundary"]["event_id"] if frame["waiting_boundary"] else frame["action_id"]])
    if key in state["trigger_ledger"]: return None
    state["trigger_ledger"].append(key)
    result = roll(state, receipt, frame, key, "damage_roll", {"method": "dice", "notations": [effect["parameters"]["dice"]]}, provider)
    return {"damage_id": identity("damage", key), "target_id": target, "source_actor_id": effect["lifetime"]["owner_id"], "amount": result["total"], "damage_type": effect["parameters"]["damage_type"], "critical": False,
            "source_roll_refs": [frame["roll_ids"][key]], "attack_roll_ref": None, "packet_binding": {"type": "region_trigger", "trigger_id": key}}


def drain_start_hooks(state, pack, provider):
    """Host performs each returned proposal through its normal durable commit.

    Never expose a next-turn action before these zero-cost real effect roots
    settle. A reaction stops the drain at its actual pending ActionReceipt.
    """
    current, proposals = state, []
    while current["pending_turn_hooks"] and current["combat"]["pending_root_action_id"] is None:
        aid = current["pending_turn_hooks"][0]
        projection = current["actors"][aid]["projection"]
        intent = make_intent(pack, "action.turn_start_hook", projection, request_id=identity("start.effects", projection["budget"]["turn_token"]),
            scope=current["scope"], revision=current["revision"], scene_revision=current["scene"]["revision"], target={"type": "self"})
        proposal = submit(current, intent, pack, provider, authority="engine")
        proposals.append(proposal); current = proposal["state"]
        if proposal["receipt"]["status"] == "pending": break
    return {"state": current, "proposals": proposals}


def drain_automatic_reactions(state, pack, provider, *, authority="player"):
    """Persist each returned independent response proposal before the next.

    Ask remains a real stop. Automatic behavior uses only the saved, installed
    white-listed policy; no request-supplied expression or silently paid option.
    """
    require(authority == "engine", "ENGINE_HOOK_ONLY", "Only the trusted scheduler applies saved automatic policies")
    current, proposals = state, []
    while current["combat"]["pending_root_action_id"] is not None:
        receipt = current["receipts"][current["combat"]["pending_root_action_id"]]
        window = current["windows"][receipt["pending_window_ids"][0]]
        responder = window["responders"][0]
        options = responder["options"]
        if any(o["policy"] == "ask" for o in options): break
        require(all(o["policy"] == "auto" for o in options), "REACTION_POLICY", "Off reactions never open a window")
        options = sorted(options, key=lambda o: (o["action_intent"]["choices"]["spell_slot"]["level"] if o["action_intent"]["choices"]["spell_slot"] else 0, o["option_id"]))
        option = options[0]; rule = option["auto_policy_rule_id"]
        frame = current["frames"][-1]
        accept = rule == "runtime.auto.eligible.v1"
        if rule == "runtime.auto.positive_damage.v1":
            accept = bool(frame["packets"] and frame["packets"][frame["packet_index"]]["amount"] > 0)
        elif rule == "runtime.auto.prevent_hit.v1":
            attack = frame.get("attack_result")
            target = responder["entity_id"]
            ac = current["actors"][target]["body"]["ac"]
            accept = bool(attack and attack["method"] == "d20" and attack["faces"][attack["kept_index"]] not in (1, 20) and
                          ac <= attack["total"] - frame["check_adjustment"] < ac + 5)
        require(rule in ("runtime.auto.eligible.v1", "runtime.auto.positive_damage.v1", "runtime.auto.prevent_hit.v1"), "REACTION_POLICY", "Unknown installed automatic predicate")
        response = {"kind": "ReactionResponse", "contract_version": CONTRACT_VERSION,
            "response_id": option["action_intent"]["request_id"] if accept else identity("auto.decline", window["window_id"]),
            "window_id": window["window_id"], "root_action_id": receipt["action_id"], "responder_id": responder["entity_id"], "expected_revision": current["revision"],
            "decision": "accept" if accept else "decline", "option_id": option["option_id"] if accept else None}
        proposal = respond(current, response, pack, provider, authority="engine")
        proposals.append(proposal); current = proposal["state"]
    return {"state": current, "proposals": proposals}
