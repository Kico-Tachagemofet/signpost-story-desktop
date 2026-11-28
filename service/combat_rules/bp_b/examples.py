"""Synthetic, isolated actor/query inputs. No party sheets, saves or live bridge.

The path helper is a contract-shaped straight segment, not evidence of BQ's
geometry correctness. Consumers replace it with actual BQ NavigationPath output.
"""
from copy import deepcopy

from .. import CONTRACT_VERSION
from .. import SPATIAL_CONTRACT_VERSION
from ..validator import fingerprint
from .budget import make_context, make_intent
from .resources import create_actor, start_turn, stable_id

SCOPE = {"game_id": "bp_b.synthetic", "branch_id": "isolated", "scene_id": "scene.synthetic"}


def profile(*classes, actor_id="actor.synthetic", legacy_thief=False, haste=False,
            items=None, known_spells=(), method="d20"):
    return {"actor_id": actor_id, "classes": [{"class_id": name, "level": level, "subclass_id": sub,
              "source_instance_id": actor_id + "." + name} for name, level, sub in (classes or (("Fighter", 5, "Champion"),))],
            "race_id": "人类", "subrace_id": None, "abilities": {k: 16 if k == "cha" else 14 for k in ("str", "dex", "con", "int", "wis", "cha")},
            "heavy_armor": False, "wearing_armor": False, "using_shield": False,
            "legacy_thief_extra_bonus": legacy_thief, "effects": [{"kind": "haste", "effect_instance_id": "effect.synthetic.haste"}] if haste else [],
            "items": deepcopy(items or []), "known_spell_ids": list(known_spells), "attack_roll_method": method}


def active_actor(pack, facts=None):
    facts = facts or profile()
    token = stable_id("turn", [facts["actor_id"], 1])
    p = create_actor(facts, pack, scope=SCOPE, combat_id="combat.synthetic.1", turn_token=token)
    return start_turn(p, facts, pack, turn_token=token, round_number=1, hook_event_id="hook.start.1")


def identity(pack, revision=1):
    return {"scope": deepcopy(SCOPE), "scene_revision": revision, "geometry_fingerprint": fingerprint({"geometry": "synthetic"}),
            "rules": deepcopy(pack.pin), "spatial_contract_version": SPATIAL_CONTRACT_VERSION, "audience": "authority", "observer": None}


def find_grant(projection, kind, *, namespace=None, resource_id=None, remaining=True):
    return next(g for g in projection["budget"]["grants"] if g["kind"] == kind
                and (not remaining or g["remaining"] > 0)
                and (namespace is None or g["resource"]["namespace"] == namespace)
                and (resource_id is None or g["resource"]["resource_id"] == resource_id))


def inputs(pack, projection, definition_id, request_id, *, grants=None, target=None,
           slot=None, item=None, sequence=None, revision=1):
    d = pack.definition(definition_id)
    if grants is None:
        grants = []
        for cost in d["cost_templates"]:
            if cost["resource_selector"]["type"] == "selected_grant":
                pool = pack.policy(definition_id)["class_pool"] if cost["kind"] == "class_resource" else None
                grants.append(find_grant(projection, cost["kind"], namespace=pool[0] if pool else None,
                                         resource_id=pool[1] if pool else None)["grant_id"])
    if target is None:
        selection = d["target"]["selection"]
        target = {"type": selection}
        if selection == "entities":
            target["entity_ids"] = ["actor.target"]
        elif selection == "object":
            target["object_id"] = "object.synthetic"
    i = make_intent(pack, definition_id, projection, request_id=request_id, scope=SCOPE,
                    revision=revision, scene_revision=1, grant_ids=grants, target=target,
                    spell_slot=slot, item_instance_id=item, attack_sequence_id=sequence)
    c = make_context(projection, pack, scope=SCOPE, revision=revision, scene_identity=identity(pack))
    return i, c


def position(x=0, *, surface="floor.synthetic"):
    return {"x_u": x, "y_u": 0, "z_u": 0, "surface_id": surface, "layer_id": "layer.synthetic"}


def path_inputs(pack, projection, request_id, *, distance=10000, origin=None,
                destination=None, jump=False, arc_distance=None, seam=False, revision=1):
    origin = deepcopy(origin or position())
    end = deepcopy(destination or position(distance))
    if seam:
        end = {**origin, "surface_id": "floor.other"}
        distance = 0
    definition_id = "action.jump" if jump else "action.move"
    grants = [find_grant(projection, "bonus_action")["grant_id"]] if jump else []
    i = make_intent(pack, definition_id, projection, request_id=request_id, scope=SCOPE, revision=revision,
                    scene_revision=1, target={"type": "path", "destination": end, "waypoints": []}, grant_ids=grants)
    ident = identity(pack)
    movement = find_grant(projection, "movement", remaining=False)
    profile = {"revision": revision, "remaining_movement_u": movement["remaining"], "capability_ids": ["move.walk", "move.jump"],
               "maximum_jump_distance_u": 30000, "maximum_jump_rise_u": 10000, "maximum_safe_fall_u": 10000, "selected_movement_actions": []}
    nav = {"kind": "SceneQuery", "contract_version": CONTRACT_VERSION, "query_id": "query." + request_id, "identity": ident,
           "input": {"type": "navigation", "actor_id": i["actor_id"], "start": origin, "destination": end,
                     "waypoints": [], "allowed_movement_modes": ["walk"], "allow_extra_action_costs": False, "movement_profile": profile}}
    length = distance if arc_distance is None else arc_distance
    segments = [] if origin == end else [{"segment_id": "segment." + request_id, "start": origin, "end": end,
                 "distance_u": length, "movement_cost_u": 0 if jump or seam else length, "movement_mode": "jump" if jump else "walk",
                 "cost_spans": [] if length == 0 else [{"start_offset_u": 0, "end_offset_u": length, "cost_numerator": 0 if jump else 1, "cost_denominator": 1}],
                 "required_capabilities": [], "required_action_ids": [], "connection_id": "connection.seam" if seam else None,
                 "movement_authorization_ids": [], "boundaries": []}]
    path = {"path_id": "path." + request_id, "input_fingerprint": fingerprint(i) if jump else fingerprint(nav["input"]),
            "path_fingerprint": "sha256:" + "0" * 64, "identity": ident, "segments": segments,
            "distance_u": sum(s["distance_u"] for s in segments), "movement_cost_u": sum(s["movement_cost_u"] for s in segments)}
    path["path_fingerprint"] = fingerprint({k: v for k, v in path.items() if k != "path_fingerprint"})
    binding = {"type": "selected_jump" if jump else "navigation", "intent": deepcopy(i), "origin": origin, "navigation_query": None if jump else nav}
    c = make_context(projection, pack, scope=SCOPE, revision=revision, scene_identity=ident, path=path, path_request=binding, movement_profile=profile)
    return i, c
