"""Layer-isolated queries over the existing exact planar/low-cover kernel.

The scene and stored observations remain authoritative. Private selected worlds
keep their original query identity and contain only the requested floor. Height
within a floor describes body/low cover; it never grants cross-floor access.
"""
from copy import deepcopy
from math import dist

from service.combat_space.scene import compile_scene, CompiledScene
from service.combat_space.engine import visibility_result, coverage_result, illumination, center
from service.combat_space.navigation import navigate, point_legal
from service.combat_space.paths import make_path
from service.combat_space.geometry import rounded, xy

from .common import require
from .spatial_profiles import require_same_layer
from .preview_feedback import effect_query


def area_layer(area):
    return area.get("layer_id") or area.get("center", {}).get("layer_id")


def compile_layer(state, pack, layer, observer_id=None):
    from service.combat_common_v3.validation_scope import derive
    inputs=[state['scene'],state['map_runtime'],layer,observer_id,pack.installation]
    # This private compiled snapshot stays inside the rules kernels. Their
    # derived navigation/support caches do not alter its actual world inputs.
    return derive(inputs,pack,lambda:_compile_layer(state,pack,layer,observer_id),
        domain='common3.layered.compile',detach=False)


def _compile_layer(state, pack, layer, observer_id=None):
    from .map_adapter import spatial_policies
    from service.combat_content.maps.stormwreck_v1.geometry_compile import FloorBook
    full = compile_scene(state["scene"], observer_id, installed_content=pack.installation, policies=spatial_policies(state))
    world = deepcopy(full.world)
    obstacle_layers = state["map_runtime"]["obstacle_layers"]
    world["geometry"]["surfaces"] = [s for s in world["geometry"]["surfaces"] if s["layer_id"] == layer]
    world["geometry"]["obstacles"] = [o for o in world["geometry"]["obstacles"] if obstacle_layers.get(o["obstacle_id"]) == layer]
    # Reuse the authored shared-edge rule on this selected floor only. These
    # flat walk seams join support identities; navigation still admits each
    # endpoint and swept body against the actual known walls, doors and actors.
    # Slopes, other movement modes and paid cross-floor links stay outside it.
    floors = FloorBook("layered")
    floors.surfaces = [s for s in world["geometry"]["surfaces"] if "walk" in s["traversal_modes"]
                       and not s["height_plane"]["a_num"] and not s["height_plane"]["b_num"]]
    floors.shapes = {s["surface_id"]: full.surface_shapes[s["surface_id"]] for s in floors.surfaces}
    world["geometry"]["connections"] = [c for c in floors.adjacency() if c["movement_mode"] == "walk"
        and c["from_position"]["layer_id"] == c["to_position"]["layer_id"] == layer
        and c["from_position"]["z_u"] == c["to_position"]["z_u"]]
    for field in ("entities", "objects", "lights"):
        world[field] = [v for v in world[field] if v["position"]["layer_id"] == layer]
    oids = {o["obstacle_id"] for o in world["geometry"]["obstacles"]}
    world["doors"] = [d for d in world["doors"] if d["obstacle_id"] in oids]
    world["regions"] = [r for r in world["regions"] if area_layer(r["area"]) == layer]
    return CompiledScene(world, {k: v for k, v in full.visibility.items() if k in {e["entity_id"] for e in world["entities"]}},
                         full.identity, full.policies, observer_id)


def selected_entity(state, actor_id, target_id, observer_id):
    if observer_id is None:
        row = next((e for e in state["scene"]["entities"] if e["entity_id"] == target_id), None)
    else:
        known = next(k for k in state["scene"]["knowledge"] if k["observer_id"] == observer_id)
        observation = next((e for e in known["entity_observations"] if e["entity_id"] == target_id), None)
        row = None if observation is None else {"entity_id": target_id, "position": observation["last_known_position"], "footprint": observation["last_known_footprint"]}
    require(row is not None, "INVALID_TARGET", "目标不在当前已知空间中")
    return row


def answer(state, observer_id, inp, pack):
    kind = inp["type"]
    if kind == "coverage":
        layer = area_layer(inp["area"])
        if inp["propagation"]["origin"]["layer_id"] != layer:
            return {"type": "coverage", "covered_entity_ids": []}
        compiled = compile_layer(state, pack, layer, observer_id)
        request = deepcopy(inp)
        request["candidate_entity_ids"] = [eid for eid in inp["candidate_entity_ids"] if eid in compiled.entities]
        return coverage_result(compiled, request)
    actor = selected_entity(state, inp["actor_id"], inp["actor_id"], observer_id)
    layer = actor["position"]["layer_id"]
    if kind in ("range", "visibility"):
        target = selected_entity(state, inp["actor_id"], inp["target_id"], observer_id)
        same = layer == target["position"]["layer_id"]
        if kind == "range":
            distance = dist(xy(actor["position"]), xy(target["position"]))
            if inp["measurement"].startswith("footprint_edge"):
                distance = max(0, distance - actor["footprint"]["radius_u"] - target["footprint"]["radius_u"])
            return {"type": "range", "distance_u": rounded(distance), "within_range": same and distance <= inp["maximum_u"] + 1}
        if not same: return {"type": "visibility", "visibility": "not_visible", "lighting": "unknown"}
    elif kind == "line_of_effect":
        if layer != inp["target"]["layer_id"]: return {"type": "line_of_effect", "clear": False}
    compiled = compile_layer(state, pack, layer, observer_id)
    if kind == "visibility": return visibility_result(compiled, inp)
    if kind == "line_of_effect": return effect_query(compiled, inp)
    require(False, "SPATIAL_QUERY", "Unsupported layered query")


def plan(state, actor_id, request, pack, threats):
    inp = request["input"]
    for position in [inp["destination"], *inp["waypoints"]]:
        require_same_layer(state, inp["start"], position)
    compiled = compile_layer(state, pack, inp["start"]["layer_id"], actor_id)
    raw, diagnostic = navigate(compiled, inp)
    require(raw is not None, (diagnostic or {}).get("code", "KNOWN_BLOCKED"), "所选楼层内没有可执行的已知路线")
    path = make_path(compiled, request, raw, threats=[t for t in threats if t.entity_id in compiled.entities])
    require(path["movement_cost_u"] <= inp["movement_profile"]["remaining_movement_u"], "INSUFFICIENT_RESOURCE", "完整路线超过当前移动额度")
    return path


def landing(state, actor_id, point, pack, *, observer_id=None):
    compiled = compile_layer(state, pack, point["layer_id"], observer_id)
    actor = next(e for e in state["scene"]["entities"] if e["entity_id"] == actor_id)
    return point_legal(compiled, point, actor_id, actor["footprint"], actor["movement_modes"])


def distance(a, b, *, edges=False):
    if a["position"]["layer_id"] != b["position"]["layer_id"]: return float("inf")
    value = dist(xy(a["position"]), xy(b["position"]))
    return max(0, value - a["footprint"]["radius_u"] - b["footprint"]["radius_u"]) if edges else value


def point_visible(state, actor_id, point, pack, *, compiled=None):
    from .movement import perception
    actor = selected_entity(state, actor_id, actor_id, actor_id)
    if actor["position"]["layer_id"] != point["layer_id"]: return False
    compiled = compiled or compile_layer(state, pack, point["layer_id"], actor_id)
    context = perception(state, actor_id)
    policy = compiled.policies.sight(context)
    target = (point["x_u"], point["y_u"], point["z_u"] + actor["footprint"]["height_u"] / 2)
    lighting = illumination(compiled, target, policy, layer_id=point["layer_id"])
    limit = context["darkvision_range_u"] if lighting == "dark" else context["sight_range_u"]
    return lighting != "unknown" and dist(xy(actor["position"]), xy(point)) <= limit + 1 and not compiled.ray_hits(center(actor, eye=True), target, "vision", partial_blocks=policy.partial_blocks)
