"""Known-map display, trusted point resolution and isolated surveyed ship.

No review Knowledge helper is imported here. The surveyed training scenario is
an explicit host declaration of known geometry; entities still use actual BQ
visibility. Story-game first-arrival discovery is a separate pending feature.
"""
from copy import deepcopy
from pathlib import Path

from service.combat_space.geometry import height, polygon
from service.combat_space.policies import Policies, PenetrationPolicy, SightPolicy, RegionalAmbient, RegionPropagation
from shapely.geometry import Point

from .common import require
from .spatial_profiles import layered


SHIP_SCENARIO = "compass_rose_surveyed_training"
SHIP_TITLE = "已勘查沉船训练局 · 罗盘玫瑰号"
LAYER_LABELS = {"main": "主甲板", "lower": "下舱", "hold": "浸没货舱", "sea": "海面",
                "upper": "上甲板", "nest": "桅顶巢", "main_lower_stair": "主甲板与下舱之间的舱梯",
                "lower_hold_stair": "通往货舱的水下舱梯", "upper_access": "上甲板阶梯"}


def knowledge(state, observer_id):
    known = next((k for k in state["scene"]["knowledge"] if k["observer_id"] == observer_id), None)
    require(known is not None, "OBSERVER_UNKNOWN", "Actor has no persisted known-map snapshot")
    return known


def spatial_policies(state=None):
    metadata = ((state or {}).get("map_runtime") or {}).get("policy_metadata") or {}
    if not metadata:
        return Policies((PenetrationPolicy("runtime.solid.v1"),),
                        (SightPolicy("runtime.light.v1", "runtime.obscurement.v1"),))
    ambient = tuple(RegionalAmbient(**row) for row in metadata.get("regional_ambient", []))
    regions = tuple(RegionPropagation(**{**row, "support_surface_ids": frozenset(row["support_surface_ids"])})
                    for row in metadata.get("region_propagation", []))
    return Policies((PenetrationPolicy("runtime.solid.v1"), PenetrationPolicy("stormwreck.solid")),
                    (SightPolicy("runtime.light.v1", "runtime.obscurement.v1", regional_ambient=ambient),
                     SightPolicy("stormwreck.illumination", "stormwreck.obscurement", regional_ambient=ambient)), regions)


def _register_runtime_asset(artifacts, artifact_id, path, kind):
    require(artifact_id not in artifacts, "MAP_ARTIFACT_ID_COLLISION",
            "Map source/data artifact IDs must be unique: " + artifact_id)
    artifacts[artifact_id] = (path, kind)


def runtime_assets():
    """Closed physical input inventory, not a manifest-directed import list."""
    root = Path(__file__).resolve().parents[1] / "combat_content/maps/stormwreck_v1"
    author = root.parents[3] / "authoring/stormwreck/combat_v1"
    modules = ("__init__.py", "api.py", "inputs.py", "compiler.py", "geometry_compile.py", "dto.py",
               "structures.py", "profile_joins.py", "mechanisms.py", "ship_stairs.py", "cave_stairs.py", "layered2d.py")
    artifacts = {}
    for name in modules:
        _register_runtime_asset(artifacts, "runtime.map." + name.removesuffix(".py"), root / name, "resolver")
    declarations = (
        ("runtime.map.author_choices", root / "author-decisions.json"),
        ("runtime.map.ship_geometry", author / "geometry/compass_rose.author.json"),
        ("runtime.map.ship_proposal", author / "author-proposed/compass_rose.json"),
        ("runtime.map.author_inputs", author / "evidence/deliverable-fingerprints.json"),
        ("runtime.map.source_inputs", author / "source/input-fingerprints.json"),
        ("runtime.map.layered2d_declaration", root / "layered2d-v1.json"),
        ("runtime.map.interaction_training", root / "interaction-training-v1.json"),
    )
    for artifact_id, path in declarations:
        _register_runtime_asset(artifacts, artifact_id, path, "rule_data")
    return artifacts


def _selectable(surface):
    return bool(surface["traversal_modes"]) and not surface["layer_id"].startswith("ceiling")


def _surface_band(surface):
    zs = [height(surface["height_plane"], p["x_u"], p["y_u"]) for p in surface["polygon"]]
    return min(zs), max(zs)


def display(state, observer_id, pack=None):
    metadata = state.get("map_runtime")
    if metadata is None:
        return None
    known = knowledge(state, observer_id)
    geometry = known["geometry_snapshot"]
    surfaces = [s for s in geometry["surfaces"] if _selectable(s)]
    labels = {sid: text for sid, text in metadata["surface_labels"].items()
              if sid in {s["surface_id"] for s in surfaces}}
    layers = []
    for layer_id in dict.fromkeys(s["layer_id"] for s in surfaces):
        selected = [s for s in surfaces if s["layer_id"] == layer_id]
        bands = [_surface_band(s) for s in selected]
        lo, hi = min(a for a, _ in bands), max(b for _, b in bands) + state["actors"][observer_id]["body"]["physical_template"]["height_u"]
        shapes = [polygon(s["polygon"], s["holes"]) for s in selected]
        obstacles = ([o["obstacle_id"] for o in geometry["obstacles"] if metadata["obstacle_layers"].get(o["obstacle_id"]) == layer_id]
                     if layered(state) else [o["obstacle_id"] for o in geometry["obstacles"]
                         if o["z_max_u"] > lo and o["z_min_u"] < hi and any(polygon(o["polygon"]).intersects(shape) for shape in shapes)])
        region_ids = []
        for observation in known["region_observations"]:
            region = observation["last_known_state"]
            area = region["area"]
            area_layer = area.get("layer_id") or (area.get("center") or {}).get("layer_id")
            if area_layer == layer_id:
                region_ids.append(region["region_id"])
        layers.append({"layer_id": layer_id, "label": LAYER_LABELS.get(layer_id, layer_id),
                       "surface_ids": [s["surface_id"] for s in selected],
                       "obstacle_ids": obstacles, "region_ids": region_ids})
    result = {"title": metadata["title"], "layers": layers, "surface_labels": labels}
    if layered(state):
        from .scene_interactions import public_options
        own = next(o for o in known["entity_observations"] if o["entity_id"] == observer_id)
        ids = {"obstacle": {o["obstacle_id"] for o in geometry["obstacles"]},
            "object": {o["object_id"] for o in known["object_observations"]}, "region": {o["region_id"] for o in known["region_observations"]}}
        result.update(profile_id=metadata["profile_id"], current_layer_id=own["last_known_position"]["layer_id"])
        result["obstacle_states"] = {o["last_known_state"]["obstacle_id"]: o["last_known_state"]["state"]
            for o in known["door_observations"] if o["last_known_state"]["obstacle_id"] in ids["obstacle"]}
        for key, known_ids in ids.items():
            result[key + "_labels"] = {k: v for k, v in metadata.get(key + "_labels", {}).items() if k in known_ids}
        result.update(public_options(state, observer_id, pack))
    return result


def resolve_point(state, actor_id, value):
    """Resolve a click only against known supports, never nearest authority."""
    require(isinstance(value, dict) and all(type(value.get(k)) is int for k in ("x_u", "y_u")),
            "COMMAND_SHAPE", "Map point needs integer x_u and y_u")
    current = next(e["position"] for e in state["scene"]["entities"] if e["entity_id"] == actor_id)
    layer = value.get("layer_id", current["layer_id"])
    require(isinstance(layer, str), "COMMAND_SHAPE", "Map point needs a selected known layer")
    chosen = value.get("surface_id")
    known = knowledge(state, actor_id)
    candidates = [s for s in known["geometry_snapshot"]["surfaces"]
                  if _selectable(s) and s["layer_id"] == layer and (chosen is None or s["surface_id"] == chosen)
                  and polygon(s["polygon"], s["holes"]).covers(Point(value["x_u"], value["y_u"]))]
    require(bool(candidates), "POINT_NOT_KNOWN", "所选位置没有已知的支撑面，请在已知地面上点选")
    labels = (state.get("map_runtime") or {}).get("surface_labels") or {}
    options = [{"x_u": value["x_u"], "y_u": value["y_u"],
                "z_u": height(s["height_plane"], value["x_u"], value["y_u"]),
                "surface_id": s["surface_id"], "layer_id": layer,
                "label": labels.get(s["surface_id"], s["surface_id"])} for s in candidates]
    if len(options) > 1:
        return None, options
    point = {k: v for k, v in options[0].items() if k != "label"}
    if "z_u" in value:
        require(type(value["z_u"]) is int and value["z_u"] == point["z_u"], "POINT_HEIGHT_MISMATCH",
                "落点高度与已知支撑面不一致，请重新预览")
    return point, []


def resolve_command(state, command, *, authority="player"):
    require(isinstance(command, dict), "COMMAND_SHAPE", "command must be an object")
    resolved = deepcopy(command)
    field = "destination" if command.get("action") == "move" or "destination" in command else "point" if "point" in command else None
    if field is None:
        return resolved, []
    actor_id = command.get("actor_id") or state["combat"]["selected_actor_id"]
    require(actor_id in state["actors"], "INVALID_TARGET", "No current actor can select a map point")
    seat = next(p["controller"] for p in state["combat"]["participants"] if p["entity_id"] == actor_id)
    require(authority == "engine" or seat == "player", "AUTONOMOUS_SEAT",
            "玩家点选不能读取或替代同伴／敌人的观察席位")
    point, supports = resolve_point(state, actor_id, command.get(field))
    if supports:
        return None, supports
    resolved[field] = point
    return resolved, []


def cloud_area(point):
    """One installed effect shape shared by preview and execution."""
    return {"shape": "circle", "center": deepcopy(point), "radius_u": 7000,
            "z_min_u": point["z_u"], "z_max_u": point["z_u"] + 5000}


def surveyed_scene(scope, pack, actors, positions):
    """Explicit already-surveyed *training* scenario, not story discovery."""
    from service.combat_content.maps.stormwreck_v1.api import load_map
    from service.combat_space.scene import compile_scene
    from service.combat_space.navigation import point_legal

    candidate = load_map("compass_rose", installed_content=pack.installation, scope=scope)
    scene = deepcopy(candidate.scene)
    scene["entities"] = [{"entity_id": aid, "position": deepcopy(positions[aid]),
        "footprint": {"shape": "cylinder", "radius_u": actor["body"]["physical_template"]["radius_u"],
                      "height_u": actor["body"]["physical_template"]["height_u"]},
        "movement_modes": ["walk"]} for aid, actor in actors.items()]
    scene["knowledge"] = [{"observer_id": aid, "revision": 1,
        "geometry_snapshot": deepcopy(scene["geometry"]),
        "entity_observations": [{"entity_id": aid, "visibility": "current",
            "last_known_position": deepcopy(positions[aid]),
            "last_known_footprint": deepcopy(next(e["footprint"] for e in scene["entities"] if e["entity_id"] == aid))}],
        "object_observations": [{"object_id": obj["object_id"], "visibility": "current", "last_known_state": deepcopy(obj)} for obj in scene["objects"]],
        "door_observations": [{"door_id": obj["door_id"], "visibility": "current", "last_known_state": deepcopy(obj)} for obj in scene["doors"]],
        "region_observations": [{"region_id": obj["region_id"], "visibility": "current", "last_known_state": deepcopy(obj)} for obj in scene["regions"]],
        "light_observations": [{"light_id": obj["light_id"], "visibility": "current", "last_known_state": deepcopy(obj)} for obj in scene["lights"]],
        "ambient_light_snapshot": scene["ambient_light"]} for aid in actors]
    metadata = {"scenario_id": SHIP_SCENARIO, "map_id": "compass_rose", "title": SHIP_TITLE,
        "knowledge_source": "host_declared_already_surveyed_training_map",
        "story_first_arrival_discovery": "pending",
        "surface_labels": {sid: feature["label"] for feature in candidate.metadata["features"].values() for sid in feature["surface_ids"]},
        "policy_metadata": {"regional_ambient": deepcopy(candidate.metadata["regional_ambient"]),
            "region_propagation": deepcopy(candidate.metadata.get("extra_models", {}).get("region_propagation", []))}}
    compiled = compile_scene(scene, installed_content=pack.installation, policies=candidate.policies)
    for aid, pos in positions.items():
        # Stationary validation checks the actual whole body and support. It
        # never shifts a spawn, shrinks the body or charges a movement action.
        entity = compiled.entity(aid)
        require(point_legal(compiled, pos, aid, entity["footprint"], entity["movement_modes"]),
                "TRAINING_SPAWN_BLOCKED", "训练场初始位置无法容纳已安装的真实身体：" + aid)
    return scene, metadata


def layered_scene(scenario_id, scope, pack, actors, positions):
    from service.combat_content.maps.stormwreck_v1.layered2d import build
    from service.combat_space.scene import compile_scene
    from service.combat_space.navigation import point_legal
    scene, metadata = build(scenario_id, scope, pack.installation, pack.pin)
    from service.combat_common_v3.ship_story import recipe as spatial_recipe
    declared = spatial_recipe(pack, scenario_id)
    require({key: metadata[key] for key in declared} == declared,
        "SPATIAL_SOURCE", "Scenario compiler and physical installation differ")
    scene["entities"] = [{"entity_id": aid, "position": deepcopy(positions[aid]),
        "footprint": {"shape": "cylinder", "radius_u": actor["body"]["physical_template"]["radius_u"],
            "height_u": actor["body"]["physical_template"]["height_u"]}, "movement_modes": ["walk"]} for aid, actor in actors.items()]
    hidden = set(metadata["hidden_object_ids"])
    scene["knowledge"] = [{"observer_id": aid, "revision": 1, "geometry_snapshot": deepcopy(scene["geometry"]),
        "entity_observations": [{"entity_id": aid, "visibility": "current", "last_known_position": deepcopy(positions[aid]),
            "last_known_footprint": deepcopy(next(e["footprint"] for e in scene["entities"] if e["entity_id"] == aid))}],
        **{field + "_observations": [{singular + "_id": obj[singular + "_id"], "visibility": "current", "last_known_state": deepcopy(obj)}
            for obj in scene[plural] if singular != "object" or obj["object_id"] not in hidden]
            for field, singular, plural in [("object", "object", "objects"), ("door", "door", "doors"), ("region", "region", "regions"), ("light", "light", "lights")]},
        "ambient_light_snapshot": scene["ambient_light"]} for aid in actors]
    compiled = compile_scene(scene, installed_content=pack.installation, policies=spatial_policies({"map_runtime": metadata}))
    for aid, pos in positions.items():
        entity = compiled.entity(aid)
        formal=scenario_id=='compass_rose_layered_2d_story'
        require(point_legal(compiled, pos, aid, entity["footprint"], entity["movement_modes"]),
            "MAP_ARRIVAL_BLOCKED" if formal else "TRAINING_SPAWN_BLOCKED",
            ("当前沉船声明落点无法容纳实际角色身体，请保留当前场景并核对到达摆位：" if formal else "训练场不能容纳实际角色身体：") + aid)
    return scene, metadata


def refresh_observations(state, pack):
    """Update normal entity sight after a real move; preserve old memories."""
    if "map_runtime" not in state:
        return
    from service.combat_space.scene import compile_scene
    from service.combat_space.engine import visibility_result

    scene = state["scene"]
    # Between the authoritative move and its observation update, former
    # "current" positions are necessarily old. Sight is an authority query:
    # validate/compile its observer-free snapshot, then replace all stored
    # observations before the enclosing action validates and commits state.
    authority = deepcopy(scene)
    authority["knowledge"] = []
    if layered(state):
        from .layered2d import compile_layer
        snapshot = {**state, "scene": authority}
        compiled_layers = {layer: compile_layer(snapshot, pack, layer) for layer in {e["position"]["layer_id"] for e in scene["entities"]}}
    else:
        compiled = compile_scene(authority, installed_content=pack.installation, policies=spatial_policies(state))
    entities = {e["entity_id"]: e for e in scene["entities"]}
    for known in scene["knowledge"]:
        aid = known["observer_id"]
        body = state["actors"][aid]["body"]
        senses = body["perception"]
        # No stealth subsystem is implied. Undetected invisibility stays out;
        # ordinary candidates still have to pass actual light/floor/wall rays.
        detected = [tid for tid in entities if "invisible" not in state["actors"][tid]["body"]["conditions"] or senses["see_invisibility"]]
        context = {"revision": scene["revision"], **deepcopy(senses), "detected_entity_ids": detected,
                   "obscurement_rule_id": "runtime.obscurement.v1", "illumination_rule_id": "runtime.light.v1"}
        old = {e["entity_id"]: e for e in known["entity_observations"]}
        observed = []
        for tid, ent in entities.items():
            layer = entities[aid]["position"]["layer_id"]
            same = not layered(state) or ent["position"]["layer_id"] == layer
            selected = compiled_layers[layer] if layered(state) else compiled
            visible = tid == aid or same and visibility_result(selected, {"actor_id": aid, "target_id": tid,
                "perception_context": context})["visibility"] == "visible"
            if visible:
                observed.append({"entity_id": tid, "visibility": "current", "last_known_position": deepcopy(ent["position"]),
                                 "last_known_footprint": deepcopy(ent["footprint"])})
            elif tid in old:
                observed.append({**deepcopy(old[tid]), "visibility": "remembered"})
        if observed != known["entity_observations"]:
            known["entity_observations"] = observed
            known["revision"] += 1
    if layered(state):
        factions = {p["entity_id"]: p["faction_id"] for p in state["combat"]["participants"]}
        for known in scene["knowledge"]:
            aid = known["observer_id"]
            threats = []
            for observation in known["entity_observations"]:
                tid = observation["entity_id"]
                if observation["visibility"] != "current" or factions[aid] == factions[tid]: continue
                enemy = state["actors"][tid]
                if enemy["body"]["death"]["dead"] or enemy["body"]["hp"] <= 0: continue
                reach = max((w.get("reach_u", 0) for w in enemy["body"]["equipment"] if w.get("equipped") and not w.get("ranged")), default=0)
                if reach: threats.append({"entity_id": tid, "reach_u": reach})
            state["observed_threats"][aid] = threats
