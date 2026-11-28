"""Real BQ planning and immutable-path progress; never a replacement route."""
from copy import deepcopy

from service.combat_rules import CONTRACT_VERSION
from service.combat_rules.bp_b.budget import make_context
from service.combat_rules.validator import fingerprint, query_identity
from service.combat_space.engine import query_with_diagnostics, query
from service.combat_space.paths import prefix_at, next_boundaries, Threat
from service.combat_space.scene import compile_scene
from service.combat_space.trajectories import plan_selected_jump, first_collision, build_trajectory

from .common import require, identity
from .state import emit, record_debits
from .spatial_profiles import layered


def policies(state=None):
    from .map_adapter import spatial_policies
    return spatial_policies(state)


def entity(scene, actor_id):
    result = next((e for e in scene["entities"] if e["entity_id"] == actor_id), None)
    require(result is not None, "ACTOR_SCENE", "Actor has no authoritative scene position")
    return result


def profile(state, actor_id):
    actor = state["actors"][actor_id]
    template = actor["body"]["physical_template"]
    actual = entity(state["scene"], actor_id)
    require(actual["footprint"] == {"shape": "cylinder", "radius_u": template["radius_u"], "height_u": template["height_u"]},
            "PHYSICAL_SOURCE", "Scene body does not match the installed/trusted physical template")
    return {"revision": state["revision"], "remaining_movement_u": sum(g["remaining"] for g in actor["projection"]["budget"]["grants"] if g["kind"] == "movement"),
            "capability_ids": ["move." + m for m in actual["movement_modes"]], "maximum_jump_distance_u": template["maximum_jump_distance_u"],
            "maximum_jump_rise_u": template["maximum_jump_rise_u"], "maximum_safe_fall_u": template["maximum_safe_fall_u"], "selected_movement_actions": []}


def scene_query(state, actor_id, inp):
    return {"kind": "SceneQuery", "contract_version": CONTRACT_VERSION, "query_id": identity("query", [state["scope"], state["revision"], inp]),
            "identity": query_identity(state["scene"], actor_id), "input": deepcopy(inp)}


def answer(state, actor_id, inp, pack):
    if layered(state):
        from .layered2d import answer as layered_answer
        return layered_answer(state, actor_id, inp, pack)
    return query(state["scene"], scene_query(state, actor_id, inp), installed_content=pack.installation, policies=policies(state))["result"]


def authority_answer(state, inp, pack):
    if layered(state):
        from .layered2d import answer as layered_answer
        return layered_answer(state, None, inp, pack)
    return query(state["scene"], scene_query(state, None, inp), installed_content=pack.installation, policies=policies(state))["result"]


def perception(state, actor_id):
    known = next((k for k in state["scene"]["knowledge"] if k["observer_id"] == actor_id), None)
    require(known is not None, "OBSERVER_UNKNOWN", "Actor has no observed-world snapshot")
    return {"revision": known["revision"], **deepcopy(state["actors"][actor_id]["body"]["perception"]),
            "detected_entity_ids": [e["entity_id"] for e in known["entity_observations"] if e["visibility"] == "current"],
            "obscurement_rule_id": "runtime.obscurement.v1", "illumination_rule_id": "runtime.light.v1"}


def visible(state, actor_id, target_id, pack):
    if actor_id == target_id: return True
    return answer(state, actor_id, {"type": "visibility", "actor_id": actor_id, "target_id": target_id,
                  "perception_context": perception(state, actor_id)}, pack)["visibility"] == "visible"


def range_and_effect(state, actor_id, target_id, maximum_u, pack, *, melee=False):
    result = answer(state, actor_id, {"type": "range", "actor_id": actor_id, "target_id": target_id,
                    "measurement": "footprint_edge_3d" if melee else "origin_aim_3d", "maximum_u": maximum_u,
                    "maximum_height_delta_u": None}, pack)
    require(result["within_range"], "OUT_OF_RANGE", "Selected target is beyond this action's actual range")
    known = next(k for k in state["scene"]["knowledge"] if k["observer_id"] == actor_id)
    target = next(o for o in known["entity_observations"] if o["entity_id"] == target_id)
    point = deepcopy(target["last_known_position"])
    point["z_u"] += target["last_known_footprint"]["height_u"] // 2
    point["surface_id"] = None
    result = answer(state, actor_id, {"type": "line_of_effect", "actor_id": actor_id, "target": point,
                    "penetration_rule_id": "runtime.solid.v1"}, pack)
    require(result["clear"], "KNOWN_BLOCKED", "Known solid geometry blocks this effect")


def plan(state, intent, definition, pack):
    actor_id, scene = intent["actor_id"], state["scene"]
    origin = deepcopy(entity(scene, actor_id)["position"])
    movement = profile(state, actor_id)
    if "jump" in definition["tags"]:
        compiled = compile_scene(scene, actor_id, installed_content=pack.installation, policies=policies(state))
        path = plan_selected_jump(compiled, intent, definition, movement, installed_content=pack.installation)
        request = {"type": "selected_jump", "intent": deepcopy(intent), "origin": origin, "navigation_query": None}
    else:
        inp = {"type": "navigation", "actor_id": actor_id, "start": origin, "destination": deepcopy(intent["target"]["destination"]),
               "waypoints": deepcopy(intent["target"]["waypoints"]), "allowed_movement_modes": [m for m in entity(scene, actor_id)["movement_modes"] if m != "jump"],
               "allow_extra_action_costs": False, "movement_profile": movement}
        q = scene_query(state, actor_id, inp)
        threat_list = [Threat(t["entity_id"], t["reach_u"]) for t in state["observed_threats"].get(actor_id, [])]
        if layered(state):
            from .layered2d import plan as layered_plan
            path = layered_plan(state, actor_id, q, pack, threat_list)
        else:
            result = query_with_diagnostics(scene, q, installed_content=pack.installation, policies=policies(state), threats=threat_list)
            require(result.document["result"]["status"] == "route", result.reasons[0]["code"] if result.reasons else "KNOWN_BLOCKED", "Selected observed route is not executable")
            path = result.document["result"]["path"]
        request = {"type": "navigation", "intent": deepcopy(intent), "origin": origin, "navigation_query": q}
    context = make_context(state["actors"][actor_id]["projection"], pack, scope=state["scope"], revision=state["revision"],
        scene_identity=path["identity"], path=path, path_request=request, movement_profile=movement)
    return context


def set_position(state, actor_id, position, pack=None):
    e = entity(state["scene"], actor_id)
    if e["position"] == position: return
    e["position"] = deepcopy(position)
    state["scene"]["revision"] += 1
    if "map_runtime" in state:
        require(pack is not None, "MAP_OBSERVATION", "A map move needs its installed observer adapter")
        from .map_adapter import refresh_observations
        refresh_observations(state, pack)
        return
    # Update only observations already current. Remembered/unknown objects never
    # dereference current authority through this movement helper.
    for known in state["scene"]["knowledge"]:
        for observation in known["entity_observations"]:
            if observation["entity_id"] == actor_id and observation["visibility"] == "current":
                observation["last_known_position"] = deepcopy(position)
                known["revision"] += 1


def next_stop(state, frame, pack):
    path, cursor, actor_id = frame["context"]["path"], frame["path_cursor"], frame["intent"]["actor_id"]
    if layered(state):
        from .layered2d import compile_layer
        authority = compile_layer(state, pack, entity(state["scene"], actor_id)["position"]["layer_id"])
    else:
        authority = compile_scene(state["scene"], installed_content=pack.installation, policies=policies(state))
    collision = first_collision(authority, path, actor_id, cursor=cursor)
    boundaries = next_boundaries(path, cursor)
    distance, boundary = boundaries[0] if boundaries else (path["distance_u"], None)
    if collision is not None and collision.distance_u <= distance:
        return {"kind": "collision", "distance_u": collision.distance_u, "collision": collision, "boundary": None}
    return {"kind": "boundary" if boundary else "complete", "distance_u": distance, "boundary": boundary, "collision": None}


def move_to_stop(state, receipt, frame, stop, pack):
    from service.combat_rules.bp_b.budget import resume_budget
    path, actor_id = frame["context"]["path"], frame["intent"]["actor_id"]
    at = stop["distance_u"]
    idx = next((i for i, s in enumerate(path["segments"]) if stop["boundary"] and any(b["event_id"] == stop["boundary"]["event_id"] for b in s["boundaries"])), None)
    prefix = prefix_at(path, at, cursor=frame["path_cursor"], segment_index=idx)
    result = resume_budget(pack, state["actors"][actor_id]["projection"], frame["intent"]["request_id"], stage="movement_boundary",
                           movement_spent_u=prefix.cursor["movement_spent_u"])
    state["actors"][actor_id]["projection"] = result["projection"]
    record_debits(state, receipt, frame, result["debits"])
    set_position(state, actor_id, prefix.position, pack)
    frame["path_cursor"] = prefix.cursor
    event = emit(state, receipt["action_id"], frame["intent"]["request_id"], {"type": "movement_segment", "actor_id": actor_id,
        "path_id": path["path_id"], "segment_index": prefix.cursor["segment_index"], "offset_u": prefix.cursor["offset_u"],
        "position": prefix.position, "movement_cost_u": sum(d["amount"] for d in result["debits"] if d["kind"] == "movement")}, receipt=receipt, phase="movement_boundary")
    frame["processed_event_ids"].append(event["event_id"])
    return prefix


def consume_boundary(state, receipt, frame, boundary):
    event = emit(state, receipt["action_id"], frame["intent"]["request_id"], {"type": "phase_completed", "phase": "movement_boundary"},
                 receipt=receipt, phase="movement_boundary", event_id=boundary["event_id"])
    frame["processed_event_ids"].append(event["event_id"])
    frame["path_cursor"]["processed_boundary_event_ids"].append(boundary["event_id"])
    # An exact end with no unprocessed siblings advances through zero seams.
    path = frame["context"]["path"]
    current = frame["path_cursor"]
    pending = next_boundaries(path, current)
    if not pending or pending[0][0] > current["distance_travelled_u"]:
        p = prefix_at(path, current["distance_travelled_u"], cursor=current, consume_stop_boundaries=True)
        require(not p.newly_reached_boundaries, "BOUNDARY_ORDER", "Cannot consume an unexecuted sibling boundary")
        frame["path_cursor"] = p.cursor
