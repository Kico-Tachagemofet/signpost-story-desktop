"""Finite installed connections and lever-to-door actions, never data code."""
from copy import deepcopy
from math import dist
from shapely.geometry import Point
from service.combat_space.geometry import xy

from .common import require, RuntimeRule, identity
from .spatial_profiles import layered, require_same_layer


def recipe(state, pack):
    require(layered(state), "SPATIAL_PROFILE", "这个场景未启用分层交互")
    scenario = state["map_runtime"]["scenario_id"]
    declarations = pack.spatial_recipes
    if scenario == 'compass_rose_layered_2d_story':
        from service.combat_common_v3.ship_story import recipe as story_recipe
        return story_recipe(pack, scenario)
    require(scenario in declarations, "SPATIAL_SOURCE", "场景没有已安装的交互声明")
    return declarations[scenario]


def _known(state, actor_id):
    return next(k for k in state["scene"]["knowledge"] if k["observer_id"] == actor_id)


def connection(state, actor_id, connection_id, pack, *, actual=False):
    from .movement import entity
    from .layered2d import landing, compile_layer
    from service.combat_space.navigation import segment_legal
    known = _known(state, actor_id)
    surface_ids = {s["surface_id"] for s in known["geometry_snapshot"]["surfaces"]}
    row = next((c for c in recipe(state, pack)["connections"] if c["connection_id"] == connection_id
        and c["from_position"]["surface_id"] in surface_ids and c["to_position"]["surface_id"] in surface_ids), None)
    require(row is not None, "UNKNOWN_INTERACTION", "这个连接点尚不可用")
    source = entity(state["scene"], actor_id)["position"]
    require_same_layer(state, source, row["from_position"])
    require(dist(xy(source), xy(row["from_position"])) <= row["activation_radius_u"], "CONNECTION_OUT_OF_REACH", "请先走到连接点入口")
    require(row["required_mode"] in entity(state["scene"], actor_id)["movement_modes"], "CAPABILITY_REQUIRED", "当前尚不能使用这类连接点")
    approach = compile_layer(state, pack, source["layer_id"], None if actual else actor_id)
    body = entity(state["scene"], actor_id)
    require(segment_legal(approach, source, row["from_position"], actor_id, body["footprint"], body["movement_modes"]),
        "CONNECTION_ENTRY_BLOCKED", "障碍挡住了连接点入口，请先走到可进入的位置")
    require(landing(state, actor_id, row["to_position"], pack, observer_id=None if actual else actor_id), "CONNECTION_EXIT_BLOCKED", "连接点出口当前不能落脚")
    require(not set(state["actors"][actor_id]["body"]["conditions"]) & {"grappled", "restrained", "frightened_frozen"}, "MOVEMENT_DISABLED", "当前状态阻止移动")
    return {**deepcopy(row), "source_position": deepcopy(source)}


def interaction(state, actor_id, interaction_id, pack):
    from .movement import entity, answer
    known = _known(state, actor_id)
    rows = {o["object_id"]: o for o in known["object_observations"] if o["visibility"] == "current"}
    row = next((r for r in recipe(state, pack)["interactions"] if r["interaction_id"] == interaction_id and r["object_id"] in rows), None)
    require(row is not None, "UNKNOWN_INTERACTION", "这个机关尚不可用")
    observed = rows[row["object_id"]]["last_known_state"]
    actor = entity(state["scene"], actor_id)
    require_same_layer(state, actor["position"], observed["position"])
    require(dist(xy(actor["position"]), xy(observed["position"])) - actor["footprint"]["radius_u"] - observed["footprint"]["radius_u"] <= row["reach_u"],
        "OUT_OF_RANGE", "机关超出当前交互距离")
    point = deepcopy(observed["position"])
    point["z_u"] += observed["footprint"]["height_u"] // 2; point["surface_id"] = None
    clear = answer(state, actor_id, {"type": "line_of_effect", "actor_id": actor_id, "target": point, "penetration_rule_id": "runtime.solid.v1"}, pack)
    require(clear["clear"], "KNOWN_BLOCKED", "墙壁挡住了这次交互")
    door = next((d["last_known_state"] for d in known["door_observations"] if d["visibility"] == "current" and d["door_id"] == row["door_id"]), None)
    require(door is not None, "UNKNOWN_INTERACTION", "这个机关的当前状态尚不可知")
    require(door["state"] == "closed" and row["desired_state"] == "open", "INTERACTION_ALREADY_APPLIED", "栅门已经打开，不需要再次消耗交互")
    return deepcopy(row)


def interaction_for_object(state, actor_id, object_id, pack):
    row = next((r for r in recipe(state, pack)["interactions"] if r["object_id"] == object_id), None)
    require(row is not None, "UNKNOWN_INTERACTION", "这个机关尚不可用")
    return interaction(state, actor_id, row["interaction_id"], pack)


def public_options(state, actor_id, pack):
    result = {"connections": [], "interactions": []}
    if pack is None: return result
    known = _known(state, actor_id)
    surfaces = {s["surface_id"] for s in known["geometry_snapshot"]["surfaces"]}
    objects = {o["object_id"]: o for o in known["object_observations"]}
    from .map_adapter import LAYER_LABELS
    for row in recipe(state, pack)["connections"]:
        if row["from_position"]["surface_id"] not in surfaces or row["to_position"]["surface_id"] not in surfaces: continue
        reason = None
        try:
            connection(state, actor_id, row["connection_id"], pack)
            require(sum(g["remaining"] for g in state["actors"][actor_id]["projection"]["budget"]["grants"] if g["kind"] == "movement") >= row["movement_cost_u"], "INSUFFICIENT_RESOURCE", "当前移动额度不足")
        except RuntimeRule as exc: reason = str(exc)
        result["connections"].append({"connection_id": row["connection_id"], "label": row["label"], "entry_position": deepcopy(row["from_position"]),
            "to_layer_id": row["to_position"]["layer_id"], "to_layer_label": LAYER_LABELS.get(row["to_position"]["layer_id"], row["to_position"]["layer_id"]),
            "movement_cost_u": row["movement_cost_u"], "available": reason is None, "unavailable_reason": reason})
    for row in recipe(state, pack)["interactions"]:
        if row["object_id"] not in objects: continue
        reason = None
        try: interaction(state, actor_id, row["interaction_id"], pack)
        except RuntimeRule as exc: reason = str(exc)
        result["interactions"].append({"interaction_id": row["interaction_id"], "label": row["label"],
            "position": deepcopy(objects[row["object_id"]]["last_known_state"]["position"]), "available": reason is None, "unavailable_reason": reason})
    return result


def action_summary(state, command, preview, pack):
    if not layered(state) or not preview["legal"]: return None
    actor_id = command.get("actor_id") or state["combat"]["selected_actor_id"]
    from .movement import entity
    origin = entity(state["scene"], actor_id)["position"]
    cost = sum(c["amount"] for c in preview["costs"] if c["kind"] == "movement")
    left = sum(g["remaining"] for g in state["actors"][actor_id]["projection"]["budget"]["grants"] if g["kind"] == "movement")
    target_layer = origin["layer_id"]
    label = pack.definition(preview["definition_id"])["display_name"]
    if command["action"] == "use_connection":
        row = connection(state, actor_id, command["connection_id"], pack)
        target_layer = row["to_position"]["layer_id"];label=row['label']
    elif command["action"] == "move" and command.get('destination') is not None: target_layer = command["destination"]["layer_id"]
    elif command["action"] == "interact": label = interaction(state, actor_id, command["interaction_id"], pack)["label"]
    return {"label": label, "origin_layer_id": origin["layer_id"], "destination_layer_id": target_layer,
        "movement_cost_u": cost, "movement_remaining_u": left - cost}


def apply_interaction(state, receipt, frame, pack):
    from .state import emit
    from .map_adapter import refresh_observations
    row = frame["facts"]["scene_interaction"]
    fresh = interaction_for_object(state, frame["intent"]["actor_id"], frame["intent"]["target"]["object_id"], pack)
    require(fresh == row, "INTERACTION_CHANGED", "机关声明在提交过程中改变")
    door = next(d for d in state["scene"]["doors"] if d["door_id"] == row["door_id"])
    require(door["state"] == "closed", "INTERACTION_CHANGED", "机关状态已改变")
    before = door["state"]; door["state"] = row["desired_state"]
    state["scene"]["revision"] += 1
    for known in state["scene"]["knowledge"]:
        for observation in known["door_observations"]:
            if observation["door_id"] == door["door_id"] and observation["visibility"] == "current":
                observation["last_known_state"] = deepcopy(door); known["revision"] += 1
    emit(state, receipt["action_id"], frame["intent"]["request_id"], {"type": "door_changed", "door_id": door["door_id"],
        "before": before, "after": door["state"], "rule_ref": "runtime.scene_interaction.v1"}, receipt=receipt, phase="effect_apply")
    refresh_observations(state, pack)


def connection_step(state, receipt, frame, frames, pack, provider):
    """One paid connection, source OA windows, then atomic layer/position change."""
    from . import engine, movement, effects
    from .state import phase
    aid = frame["intent"]["actor_id"]
    row = frame["facts"]["connection"]
    if effects.incapacitated(state["actors"][aid]): frame.update(step="finalize", outcome="interrupted"); return False
    if frame["waiting_boundary"] is not None:
        # Re-entering after a response keeps the original source position and
        # pays nothing again. The offered enemy is processed exactly once.
        frame.setdefault("connection_processed", []).append(frame["waiting_boundary"]["subject_id"])
        frame["waiting_boundary"] = None
    if not effects.active_effects(state, aid, "runtime.disengage"):
        for threat in state["observed_threats"].get(aid, []):
            if threat["entity_id"] in frame.get("connection_processed", []): continue
            if not engine._within(state, aid, threat["entity_id"], threat["reach_u"], pack, melee=True): continue
            frame["waiting_boundary"] = {"subject_id": threat["entity_id"], "event_id": identity("connection.oa", [frame["action_id"], threat["entity_id"]])}
            if engine._open(state, receipt, frames, "opportunity", "movement_boundary", pack): return True
            frame.setdefault("connection_processed", []).append(threat["entity_id"])
            frame["waiting_boundary"] = None
    try:
        fresh = connection(state, aid, row["connection_id"], pack, actual=True)
        require(fresh == row, "CONNECTION_CHANGED", "连接点或起点已改变")
    except RuntimeRule:
        frame.update(step="finalize", outcome="interrupted"); return False
    movement.set_position(state, aid, row["to_position"], pack)
    phase(state, receipt, frame, "effect_apply")
    packets = []
    for region in state["scene"]["regions"]:
        if region["effect_instance_id"] not in state["effects"]: continue
        covered = movement.authority_answer(state, {"type": "coverage", "area": region["area"], "candidate_entity_ids": [aid],
            "propagation": {"origin": region["area"].get("center", row["to_position"]), "requires_line_of_effect": True,
                "penetration_rule_id": "runtime.solid.v1", "floor_policy": "blocked_by_floor"}}, pack)
        if aid in covered["covered_entity_ids"]:
            packet = engine._region_packet(state, receipt, frame, region["region_id"], provider)
            if packet is not None: packets.append(packet)
    frame.update(packets=packets, packet_index=0, step="damage_reactions" if packets else "finalize")
    return False
