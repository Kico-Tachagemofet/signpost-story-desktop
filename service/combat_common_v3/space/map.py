"""Genuine layered_2d/BQ planning adapter; never used by relational mode."""
from copy import deepcopy
from math import hypot

from service.combat_rules.validator import fingerprint, query_identity, validate_document
from service.combat_space.paths import Threat, prefix_at
from service.combat_space.trajectories import first_collision
from service.combat_runtime import layered2d, map_adapter, movement as legacy_movement
from service.combat_content.maps.stormwreck_v1.layered2d import SHIP, TRAINING, FORMAL_SHIP
from ..contracts import need, exact, closed, uint, identity


def _view(spatial, actors, factions):
    return {"scene": deepcopy(spatial["authority"]), "map_runtime": deepcopy(spatial["map_runtime"]),
            "actors": deepcopy(actors), "observed_threats": {},
            "combat": {"participants": [{"entity_id": aid, "faction_id": faction} for aid, faction in factions.items()]}}


def create(scope, pack, actors, controllers, *, positions=None, abstract_setup=None, scenario_id=None):
    need(abstract_setup is None and scenario_id in (SHIP, TRAINING, FORMAL_SHIP) and type(positions) is dict and set(positions) == set(actors),
         "COMMON_MAP_SOURCE_REQUIRED", "Choose a real installed layered scenario and its source-backed actor positions")
    scene, metadata = map_adapter.layered_scene(scenario_id, scope, pack, actors, positions)
    factions = {aid: c["faction_id"] for aid, c in controllers.items()}
    view = {"scene": scene, "map_runtime": metadata, "actors": actors, "observed_threats": {},
            "combat": {"participants": [{"entity_id": a, "faction_id": f} for a, f in factions.items()]}}
    map_adapter.refresh_observations(view, pack)
    from ..ship_story import recipe
    declaration = {"scenario_id": scenario_id, "scenario_fingerprint": fingerprint(recipe(pack, scenario_id)),
                   "geometry_fingerprint": scene["geometry_fingerprint"],
                   "bodies": {e["entity_id"]: e["footprint"] for e in scene["entities"]}}
    return scene, metadata, {"kind": "map_source", "source_ref": scenario_id, "declaration": declaration, "source_fingerprint": fingerprint(declaration)}


def observed(spatial, observer_id, pack):
    known = next((k for k in spatial["authority"]["knowledge"] if k["observer_id"] == observer_id), None)
    need(known is not None, "OBSERVER_UNKNOWN", "Actual BQ observer snapshot required")
    return {"revision": known["revision"], "current_ids": sorted(e["entity_id"] for e in known["entity_observations"] if e["visibility"] == "current"),
            "bq_snapshot": deepcopy(known)}


def range_result(spatial, actor_id, target_id, reach_u, pack):
    view = _view(spatial, {}, {})
    result = layered2d.answer(view, actor_id, {"type": "range", "actor_id": actor_id, "target_id": target_id,
                    "measurement": "footprint_edge_3d", "maximum_u": reach_u, "maximum_height_delta_u": None}, pack)
    known = observed(spatial, actor_id, pack)["bq_snapshot"]
    target = next(o for o in known["entity_observations"] if o["entity_id"] == target_id and o["visibility"] == "current")
    point = deepcopy(target["last_known_position"])
    point["z_u"] += target["last_known_footprint"]["height_u"] // 2
    point["surface_id"] = None
    line = layered2d.answer(view, actor_id, {"type": "line_of_effect", "actor_id": actor_id, "target": point,
                            "penetration_rule_id": "runtime.solid.v1"}, pack)
    return {**result, "clear": line["clear"]}


def plan(before, actor_id, target_id, request_id, command, pack):
    spatial = before["spatial"]
    if command.get('connection_id') is not None:
        from ..map_connections import plan as connection_plan
        return connection_plan(before, actor_id, target_id, request_id, command, pack)
    closed(command, {"direction", "displacement_u", "destination"}, "COMMON_MOVE_COMMAND")
    point_move = command['destination'] is not None
    need(point_move and command['direction'] is command['displacement_u'] is None
         or command["direction"] in ("approach", "withdraw") and uint(command["displacement_u"]) and command["displacement_u"] > 0,
         "COMMON_MOVE_COMMAND", "Select an actual known map destination or source-relative movement")
    need(target_id in observed(spatial, actor_id, pack)["current_ids"], "INVALID_TARGET", "Target is not currently observed")
    view = _view(spatial, before["actors"], before["factions"])
    from ..regions import bq_regions
    view['scene']['regions'].extend(bq_regions(before['effect_regions']))
    for known in view['scene']['knowledge']:
        for rid, region in before['effect_regions'].items():
            if known['observer_id'] in region['known_by']:
                native = next(r for r in view['scene']['regions'] if r['region_id'] == rid)
                known['region_observations'].append({'region_id': rid, 'visibility': 'current', 'last_known_state': deepcopy(native)})
    from ..perception import illuminate
    illuminate(view, pack)
    if 'observer_entities' in before:
        next(k for k in view['scene']['knowledge'] if k['observer_id']==actor_id)['entity_observations']=deepcopy(before['observer_entities'])
    source = layered2d.selected_entity(view, actor_id, actor_id, actor_id)
    start, dest = deepcopy(source["position"]), deepcopy(source["position"])
    if point_move:
        dest, choices = map_adapter.resolve_point(view, actor_id, command['destination'])
        need(not choices and dest == command['destination'], 'NEEDS_CHOICE', 'Choose the actual supported destination')
        need(dest['layer_id'] == start['layer_id'], 'LAYER_CONNECTION_REQUIRED', 'Use a real known connection for another layer')
    else:
        target = layered2d.selected_entity(view, actor_id, target_id, actor_id)
        need(start["layer_id"] == target["position"]["layer_id"], "LAYER_CONNECTION_REQUIRED", "Relative movement needs a same-layer target")
        dx, dy = target["position"]["x_u"] - start["x_u"], target["position"]["y_u"] - start["y_u"]
        length = hypot(dx, dy)
        need(length > 0, "COMMON_MOVE_COMMAND", "Direction requires distinct known positions")
        factor = command["displacement_u"] / length * (1 if command["direction"] == "approach" else -1)
        dest["x_u"] += round(dx * factor); dest["y_u"] += round(dy * factor)
    profile = {"revision": before["state_revision"], "remaining_movement_u": before["movement_remaining_u"],
               "capability_ids": ["move.walk"], "maximum_jump_distance_u": 0, "maximum_jump_rise_u": 0,
               "maximum_safe_fall_u": 0, "selected_movement_actions": []}
    query = {"kind": "SceneQuery", "contract_version": "1.2.0", "query_id": identity("query", [spatial["scope"], request_id, command]),
             "identity": query_identity(view['scene'], actor_id),
             "input": {"type": "navigation", "actor_id": actor_id, "start": start, "destination": dest, "waypoints": [],
                "allowed_movement_modes": ["walk"], "allow_extra_action_costs": False, "movement_profile": profile}}
    from ..actors import weapon
    threats = []
    current = observed({**spatial, 'authority': view['scene']}, actor_id, pack)['current_ids']
    for aid, actor in before["actors"].items():
        if aid == actor_id or aid not in current or before["factions"][aid] == before["factions"][actor_id]: continue
        if actor["body"]["hp"] <= 0 or actor["body"]["death"]["dead"]: continue
        selected = next(w for w in actor["body"]["equipment"] if w["equipped"])
        threats.append(Threat(aid, weapon(actor, selected["instance_id"], pack)["reach_u"]))
    path = layered2d.plan(view, actor_id, query, pack, threats)
    need(path['distance_u'] > 0, 'COMMON_MOVE_COMMAND', 'Choose a different actual destination')
    authority = layered2d.compile_layer(view, pack, start["layer_id"])
    need(first_collision(authority, path, actor_id) is None, "COMMON_ROUTE_DISCOVERY_PENDING", "Current profile requires a fully source-clear route before payment")
    boundaries, offset = [], 0
    for segment in path["segments"]:
        for b in segment["boundaries"]:
            need(b['type'] in ('opportunity', 'enter', 'exit'), 'MISSING_RESOLVER', 'Only source opportunity/region boundaries are currently bound')
            boundaries.append({"event_id": b["event_id"], "type": b["type"], "subject_id": b["subject_id"], "distance_u": offset + b["offset_u"]})
        offset += segment["distance_u"]
    return {"distance_u": path["distance_u"], "movement_cost_u": path["movement_cost_u"], "map_path": path, "boundaries": boundaries}


def prefix(plan, distance, processed, pack):
    path = plan["map_path"]
    if path and path.get('kind') == 'common.connection-path/1':
        from ..map_connections import prefix as connection_prefix
        return connection_prefix(plan, distance, processed, pack)
    need(path is not None, "SPATIAL_PROFILE_MISMATCH", "Map prefix requires its actual BQ path")
    terminal = distance == path["distance_u"] and len(processed) == len(plan["boundaries"])
    value = prefix_at(path, distance, consume_stop_boundaries=terminal)
    cursor = value.cursor
    need(cursor is not None, "COMMON_SPATIAL_CURSOR", "A nonzero map route needs an actual BQ cursor")
    cursor["processed_boundary_event_ids"] = deepcopy(processed)
    prefix_at(path, distance, cursor=cursor)
    return {"movement_spent_u": cursor["movement_spent_u"], "map_cursor": cursor}


def apply_prefixes(plan, prefixes, pack):
    if plan['map_path'] and plan['map_path'].get('kind') == 'common.connection-path/1':
        from ..map_connections import apply_prefixes as connection_apply
        return connection_apply(plan, prefixes, pack)
    result = deepcopy(plan["authority_before"]["spatial"])
    view = _view(result, plan["authority_before"]["actors"], plan["authority_before"]["factions"])
    for distance in prefixes:
        pos = prefix_at(plan["map_path"], distance).position
        legacy_movement.set_position(view, plan["actor_id"], pos, pack)
        from ..perception import illuminate
        query_view = illuminate(deepcopy(view), pack)
        view['scene']['knowledge'] = query_view['scene']['knowledge']
    result["authority"] = view["scene"]
    result["revision"] = view["scene"]["revision"]
    return result


def validate(spatial, pack):
    from ..validation_scope import validate as validate_once
    return validate_once(spatial,pack,_validate,domain='common3.map.full_spatial')


def _validate(spatial, pack):
    scene, source = spatial["authority"], spatial["source"]
    need(spatial["map_runtime"] is not None and spatial["map_runtime"].get("profile_id") == "layered_2d.v1", "SPATIAL_PROFILE_MISMATCH", "Actual layered map metadata required")
    issues = validate_document(scene, installed_content=pack.installation)
    need(not issues, "COMMON_MAP_STATE", "; ".join(i.code for i in issues[:8]))
    closed(source, {"kind", "source_ref", "declaration", "source_fingerprint"}, "COMMON_MAP_SOURCE_REQUIRED")
    declaration = source["declaration"]
    closed(declaration, {"scenario_id", "scenario_fingerprint", "geometry_fingerprint", "bodies"} | (set(declaration) & {'story_source'}), "COMMON_MAP_SOURCE_REQUIRED")
    from ..ship_story import recipe
    need(source["kind"] == "map_source" and declaration["scenario_id"] in (SHIP, TRAINING, FORMAL_SHIP)
         and declaration["scenario_fingerprint"] == fingerprint(recipe(pack, declaration["scenario_id"]))
         and declaration["geometry_fingerprint"] == scene["geometry_fingerprint"]
         and source["source_fingerprint"] == fingerprint(declaration)
         and exact(declaration["bodies"], {e["entity_id"]: e["footprint"] for e in scene["entities"]}), "COMMON_MAP_SOURCE_REQUIRED", "Actual installed map/body source differs")
    from ..validation_scope import derive
    original_scene,original_metadata=derive([declaration,spatial['scope']],pack,
        lambda:_source_map(declaration,spatial['scope'],spatial['profile_id'],pack),domain='common3.map.source_build')
    need(exact(spatial["map_runtime"], original_metadata) and exact(scene["geometry"], original_scene["geometry"])
         and all(exact(scene[k], original_scene[k]) for k in ("objects", "doors", "regions", "lights", "ambient_light")),
         "COMMON_MAP_SOURCE_REQUIRED", "Actual map authority/metadata must retain exact installed source until its real interaction resolver exists")


def _source_map(declaration,scope,profile_id,pack):
    from service.combat_content.maps.stormwreck_v1.layered2d import build
    original_scene,original_metadata=build(declaration['scenario_id'],scope,pack.installation,pack.pin)
    if declaration['scenario_id'] == FORMAL_SHIP:
        from ..ship_story import apply_source
        expected = apply_source({'profile_id': profile_id, 'authority': original_scene,
            'map_runtime': original_metadata, 'source': {'declaration': deepcopy(declaration)}}, declaration.get('story_source'), pack)
        original_scene, original_metadata = expected['authority'], expected['map_runtime']
    return original_scene,original_metadata
