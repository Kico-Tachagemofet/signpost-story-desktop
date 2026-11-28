"""Closed C6 scene recipes: authored planar floors and explicit connections."""
from copy import deepcopy
from pathlib import Path
import json

from service.combat_rules import CONTRACT_VERSION, SPATIAL_CONTRACT_VERSION
from service.combat_rules.validator import fingerprint

ROOT = Path(__file__).resolve().parent
PROFILE = "layered_2d.v1"
SHIP = "compass_rose_layered_2d_training"
TRAINING = "layered_2d_mechanism_training"
FORMAL_SHIP = 'compass_rose_layered_2d_story'
FILES = {SHIP: "layered2d-v1.json", TRAINING: "interaction-training-v1.json"}


def declarations():
    return {key: json.loads((ROOT / name).read_text(encoding="utf-8")) for key, name in FILES.items()}


def _ring(values):
    return [{"x_u": x, "y_u": y} for x, y in values]


def _rect(x0, y0, x1, y1):
    return _ring([(x0, y0), (x1, y0), (x1, y1), (x0, y1)])


def _position(x, y, layer, heights, surface=None):
    return {"x_u": x, "y_u": y, "z_u": heights[layer], "surface_id": surface or "training." + layer, "layer_id": layer}


def _training(scope, pin, declaration):
    precision = {"unit": "ft", "units_per_ft": 1000, "coordinate_quantum_u": 1, "rounding": "half_away_from_zero",
        "comparison_tolerance_u": 1, "curve_max_error_u": 1, "boundary_inclusion": "closed", "position_grid": "none"}
    heights = declaration["layer_heights"]
    geometry = {"precision": deepcopy(precision), "spatial_contract_version": SPATIAL_CONTRACT_VERSION,
        "surfaces": [{"surface_id": "training." + layer, "layer_id": layer, "polygon": _rect(0, 0, 24000, 16000), "holes": [],
            "height_plane": {"a_num": 0, "b_num": 0, "c_num": z, "denominator": 1}, "walkable": True,
            "traversal_modes": ["walk"], "floor_blocks": ["movement", "vision", "effect"]} for layer, z in heights.items()],
        "obstacles": [], "connections": []}
    for oid, bounds in [("training.wall.south", (11750, 0, 12250, 3000)),
                        ("training.wall.north", (11750, 7000, 12250, 16000)),
                        ("training.gate.obstacle", (11750, 3000, 12250, 7000)),
                        ("training.wall.lever", (0, 7500, 9000, 8000))]:
        geometry["obstacles"].append({"obstacle_id": oid, "polygon": _rect(*bounds), "z_min_u": 0, "z_max_u": 7000,
            "blocks": ["movement", "vision", "effect"], "vision_opacity": "opaque"})
    objects = []
    for oid, x, y, layer in [("training.lever", 5000, 5000, "lower"), ("training.far_lever", 22000, 14000, "lower"),
                              ("training.blocked_lever", 5000, 10500, "lower"), ("training.upper_lever", 5000, 5000, "upper"),
                              ("training.hidden_lever", 6000, 8000, "lower")]:
        objects.append({"object_id": oid, "position": _position(x, y, layer, heights),
            "footprint": {"shape": "cylinder", "radius_u": 250, "height_u": 2000},
            "blocks": [], "weight_millilb": 10000, "movable": False, "destructible": False})
    scene = {"kind": "SceneState", "contract_version": CONTRACT_VERSION, "scope": deepcopy(scope), "rules": deepcopy(pin),
        "revision": 1, "geometry": geometry, "geometry_fingerprint": fingerprint(geometry), "entities": [], "objects": objects,
        "doors": [{"door_id": "training.gate", "obstacle_id": "training.gate.obstacle", "state": "closed", "destructible": False}],
        "regions": [], "lights": [], "ambient_light": "bright", "knowledge": []}
    return scene, {"surface_labels": {"training.lower": "机关训练地面", "training.upper": "机关训练上层"},
        "obstacle_layers": {o["obstacle_id"]: "lower" for o in geometry["obstacles"]},
        "obstacle_labels": {o["obstacle_id"]: "栅门" if o["obstacle_id"] == "training.gate.obstacle" else "训练场墙壁" for o in geometry["obstacles"]},
        "object_labels": {i["object_id"]: i["label"] for i in declaration["interactions"]},
        "region_labels": {}, "policy_metadata": {}, "hidden_object_ids": ["training.hidden_lever"]}


def _ship(scope, installation, declaration):
    from .inputs import verify_inputs, author_data
    from .compiler import MapCompiler
    if declaration['scenario_id'] != FORMAL_SHIP: verify_inputs()
    scene, original = MapCompiler("compass_rose").build(installed_content=installation, scope=scope)
    heights = declaration["layer_heights"]
    geometry = scene["geometry"]
    entrances = {row["source_surface_id"]: row for row in declaration.get("planar_entrance_surfaces", [])}
    floors = []
    for surface in geometry["surfaces"]:
        entrance = entrances.get(surface["surface_id"])
        if entrance is not None:
            if surface["polygon"] != _ring(entrance["source_footprint_u"]):
                raise ValueError("PLANAR_ENTRANCE_SOURCE_FOOTPRINT_CHANGED")
            surface["height_plane"] = {"a_num": 0, "b_num": 0, "c_num": heights[entrance["layer_id"]], "denominator": 1}
            surface["layer_id"] = entrance["layer_id"]
        plane = surface["height_plane"]
        if plane["a_num"] or plane["b_num"] or surface["layer_id"].startswith("ceiling"): continue
        if ".stairs." in surface["surface_id"]:
            matching = [layer for layer, z in heights.items() if plane["c_num"] == z * plane["denominator"]]
            if len(matching) != 1: continue
            surface["layer_id"] = matching[0]  # Keep actual flat landing support.
        if surface["layer_id"] in heights and not surface["surface_id"].endswith("hold_floor"):
            floors.append(surface)
    geometry["surfaces"] = floors
    # A flat landing and its adjoining deck are one planar support. Preserve
    # only their exact union (including remaining holes), avoiding duplicate
    # same-height choices at a single click in the layered profile.
    from service.combat_space.geometry import polygon
    from .geometry_compile import coords
    landing_parents = {"main_lower_stair.top": "main_deck", "main_lower_stair.bottom": "lower_floor",
        "lower_hold_stair.top": "lower_floor", "lower_hold_stair.bottom": "hold_swimming_stratum",
        "aft_steps.low": "main_deck", "aft_steps.high": "quarterdeck", "fore_steps.low": "main_deck", "fore_steps.high": "forecastle"}
    by_id = {s["surface_id"]: s for s in floors}
    merged_ids = set()
    for ending, parent in landing_parents.items():
        landing_id, parent_id = "compass_rose.stairs." + ending, "compass_rose." + parent
        if landing_id not in by_id or parent_id not in by_id: continue
        landing, floor = by_id[landing_id], by_id[parent_id]
        shape = polygon(floor["polygon"], floor["holes"]).union(polygon(landing["polygon"], landing["holes"]))
        if shape.geom_type != "Polygon": continue
        floor["polygon"] = _ring(coords(shape.exterior))
        floor["holes"] = [_ring(coords(ring)) for ring in shape.interiors]
        merged_ids.add(landing_id)
    geometry["surfaces"] = [s for s in floors if s["surface_id"] not in merged_ids]
    geometry["connections"] = []
    obstacles, layers = [], {}
    for obstacle in geometry["obstacles"]:
        if "mast" in obstacle["obstacle_id"]: continue
        matching = [layer for layer, z in heights.items() if obstacle["z_min_u"] == z]
        if len(matching) != 1: continue  # upper lintel bands are outside planar play
        obstacles.append(obstacle); layers[obstacle["obstacle_id"]] = matching[0]
    author, _ = author_data("compass_rose")
    for row in author["objects"]:
        if row["id"] not in ("lower_mast", "main_mast"): continue
        layer = "lower" if row["id"] == "lower_mast" else "main"
        oid = "compass_rose.planar." + row["id"]
        obstacles.append({"obstacle_id": oid, "polygon": _ring(row["world_ring_mft"]), "z_min_u": heights[layer],
            "z_max_u": heights[layer] + 8000, "blocks": ["movement", "vision", "effect"], "vision_opacity": "opaque"})
        layers[oid] = layer
    geometry["obstacles"] = obstacles
    scene["geometry_fingerprint"] = fingerprint(geometry)
    surface_ids = {s["surface_id"] for s in geometry["surfaces"]}
    scene["objects"] = [o for o in scene["objects"] if o["position"]["surface_id"] in surface_ids]
    scene["lights"] = [o for o in scene["lights"] if o["position"]["surface_id"] in surface_ids]
    scene["regions"] = [r for r in scene["regions"] if (r["area"].get("layer_id") or r["area"].get("center", {}).get("layer_id")) in heights]
    labels = {sid: feature["label"] for feature in original["features"].values() for sid in feature["surface_ids"] if sid in surface_ids}
    labels.update({sid: row["label"] for sid, row in entrances.items() if sid in surface_ids})
    return scene, {"surface_labels": labels, "obstacle_layers": layers,
        "obstacle_labels": {o["obstacle_id"]: "桅杆" if "mast" in o["obstacle_id"] else "货箱" if "crate" in o["obstacle_id"] else "桶堆" if "barrel" in o["obstacle_id"] else "桌子" if "table" in o["obstacle_id"] else "舱门" if ".door." in o["obstacle_id"] else "船体边界" for o in obstacles},
        "region_labels": {r["region_id"]: "积水与杂物（困难地形）" if r["terrain_cost_numerator"] > r["terrain_cost_denominator"] else "环境区域" for r in scene["regions"]},
        "object_labels": {}, "hidden_object_ids": [],
        "policy_metadata": {"regional_ambient": deepcopy(original["regional_ambient"]), "region_propagation": []}}


def build(scenario_id, scope, installation, pin):
    if scenario_id == FORMAL_SHIP:
        from service.combat_common_v3.ship_story import declaration as story_declaration
        source = story_declaration(); declaration = deepcopy(declarations()[SHIP])
        declaration.update(scenario_id=FORMAL_SHIP, title=source['title'], source=source['adoption'])
    else: declaration = declarations()[scenario_id]
    scene, metadata = (_training(scope, pin, declaration) if scenario_id == TRAINING else _ship(scope, installation, declaration))
    metadata.update(deepcopy(declaration))
    metadata.update(knowledge_source='current_room_and_actual_arrival' if scenario_id == FORMAL_SHIP else "host_declared_already_surveyed_training_map",
                    story_first_arrival_discovery='source_bound' if scenario_id == FORMAL_SHIP else "pending")
    return scene, metadata
