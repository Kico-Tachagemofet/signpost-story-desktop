"""Relational v2 space with terminal partial movement; no hidden geometry."""
from copy import deepcopy

from service.combat_rules.validator import fingerprint
from .. import ABSTRACT_PROFILE
from ..contracts import need, closed, exact, uint, identity


def create(scope, pack, actors, controllers, *, positions=None, abstract_setup=None, scenario_id=None):
    need(positions is None and scenario_id is None, "SPATIAL_PROFILE_MISMATCH", "Relational mode consumes sourced relations, not map positions")
    need(len(actors) == 2 and type(abstract_setup) is dict, "COMMON_ABSTRACT_SOURCE_REQUIRED", "First route profile needs two actors and explicit source setup")
    closed(abstract_setup, {"source_ref", "distance_u", "known_by"}, "COMMON_ABSTRACT_SOURCE_REQUIRED")
    need(type(abstract_setup["source_ref"]) is str and abstract_setup["source_ref"] and uint(abstract_setup["distance_u"]), "COMMON_ABSTRACT_SOURCE_REQUIRED", "Source reference and exact distance required")
    ids = sorted(actors)
    entities = {aid: {"radius_u": actor["body"]["physical_template"]["radius_u"], "height_u": actor["body"]["physical_template"]["height_u"]} for aid, actor in actors.items()}
    need(abstract_setup["distance_u"] >= sum(e["radius_u"] for e in entities.values()), "COMMON_ABSTRACT_SOURCE_REQUIRED", "Initial bodies cannot overlap")
    relations = [{"entity_ids": ids, "minimum_u": abstract_setup["distance_u"], "maximum_u": abstract_setup["distance_u"]}]
    observers = {}
    need(set(abstract_setup["known_by"]) == set(ids), "COMMON_ABSTRACT_SOURCE_REQUIRED", "Explicit observer facts required")
    for aid in ids:
        current = sorted(abstract_setup["known_by"][aid])
        need(aid in current and set(current) <= set(ids) and len(current) == len(set(current)), "COMMON_ABSTRACT_SOURCE_REQUIRED", "Explicit current known actors required")
        observers[aid] = {"revision": 1, "current_ids": current, "relations": deepcopy(relations) if set(ids) <= set(current) else []}
    raw = {"version": ABSTRACT_PROFILE, "scope": deepcopy(scope), "revision": 1, "entities": entities,
           "relations": relations, "observers": observers, "regions": {}}
    declaration = {"setup": deepcopy(abstract_setup), "entities": deepcopy(entities)}
    return raw, None, {"kind": "relational_source", "source_ref": abstract_setup["source_ref"], "declaration": declaration, "source_fingerprint": fingerprint(declaration)}


def observed(spatial, observer_id, pack):
    a = spatial["authority"]
    need(observer_id in a["observers"], "OBSERVER_UNKNOWN", "Explicit observer required")
    return deepcopy(a["observers"][observer_id])


def range_result(spatial, actor_id, target_id, reach_u, pack):
    a = spatial["authority"]
    view = observed(spatial, actor_id, pack)
    pair = sorted((actor_id, target_id))
    relation = next((r for r in view["relations"] if r["entity_ids"] == pair), None)
    need(relation is not None, "DISTANCE_RULING_REQUIRED", "Current sourced distance is unknown")
    radii = a["entities"][actor_id]["radius_u"] + a["entities"][target_id]["radius_u"]
    lower, upper = max(0, relation["minimum_u"] - radii), max(0, relation["maximum_u"] - radii)
    return {"within_range": upper <= reach_u, "distance_u": upper, "minimum_u": lower, "maximum_u": upper, "clear": True}


def plan(before, actor_id, target_id, request_id, command, pack):
    spatial = before["spatial"]
    validate({**deepcopy(spatial), "movement_records": {}}, pack)
    a = spatial["authority"]
    need(len(a["entities"]) == 2 and not a["regions"], "MISSING_RESOLVER", "Multi-entity/region route rulings are pending")
    closed(command, {"direction", "displacement_u", "destination"}, "COMMON_MOVE_COMMAND")
    need(command["direction"] in ("approach", "withdraw") and command["destination"] is None
         and uint(command["displacement_u"]) and command["displacement_u"] > 0, "COMMON_MOVE_COMMAND", "Exact relational intention required")
    need(target_id in observed(spatial, actor_id, pack)["current_ids"], "INVALID_TARGET", "Target is not currently observed")
    pair = sorted((actor_id, target_id))
    actual = next(r for r in a["relations"] if r["entity_ids"] == pair)
    public = next((r for r in observed(spatial, actor_id, pack)["relations"] if r["entity_ids"] == pair), None)
    need(public is not None and exact(public, actual) and actual["minimum_u"] == actual["maximum_u"], "DISTANCE_RULING_REQUIRED", "Exact current sourced distance required before movement")
    start = actual["minimum_u"]
    displacement = command["displacement_u"]
    end = start + displacement * (-1 if command["direction"] == "approach" else 1)
    radii = sum(e["radius_u"] for e in a["entities"].values())
    need(radii <= end <= 10_000_000 and displacement <= before["movement_remaining_u"], "INSUFFICIENT_RESOURCE", "Source route must fit real movement and avoid overlap")
    boundaries = []
    if command["direction"] == "withdraw" and before["factions"][actor_id] != before["factions"][target_id]:
        from ..actors import weapon
        target = before["actors"][target_id]
        if target["body"]["hp"] > 0 and not target["body"]["death"]["dead"]:
            selected = next(w for w in target["body"]["equipment"] if w["equipped"])
            reach = weapon(target, selected["instance_id"], pack)["reach_u"]
            edge = max(0, start - radii)
            at = max(0, reach - edge)
            if edge <= reach and at < displacement:
                bid = identity("abstract.boundary", [before["spatial"], request_id, target_id, at])
                boundaries.append({"event_id": bid, "type": "opportunity", "subject_id": target_id, "distance_u": at})
    return {"distance_u": displacement, "movement_cost_u": displacement, "map_path": None, "boundaries": boundaries}


def prefix(plan, distance, processed, pack):
    need(plan["map_path"] is None, "SPATIAL_PROFILE_MISMATCH", "Relational cursor cannot carry BQ path")
    return {"movement_spent_u": distance, "map_cursor": None}


def apply_prefixes(plan, prefixes, pack):
    result = deepcopy(plan["authority_before"]["spatial"])
    a = result["authority"]
    pair = sorted((plan["actor_id"], plan["target_id"]))
    original = next(r for r in a["relations"] if r["entity_ids"] == pair)["minimum_u"]
    for distance in prefixes:
        need(uint(distance) and distance <= plan["distance_u"], "COMMON_SPATIAL_CURSOR", "Bounded route prefix required")
        exact_distance = original + distance * (-1 if plan["command"]["direction"] == "approach" else 1)
        for r in a["relations"]:
            if r["entity_ids"] == pair:
                r.update(minimum_u=exact_distance, maximum_u=exact_distance)
        for facts in a["observers"].values():
            if set(pair) <= set(facts["current_ids"]):
                for r in facts["relations"]:
                    if r["entity_ids"] == pair:
                        r.update(minimum_u=exact_distance, maximum_u=exact_distance)
                facts["revision"] += 1
        a["revision"] += 1
    result["revision"] = a["revision"]
    return result


def validate(spatial, pack):
    a = spatial["authority"]
    closed(a, {"version", "scope", "revision", "entities", "relations", "observers", "regions"}, "COMMON_ABSTRACT_STATE")
    need(a["version"] == ABSTRACT_PROFILE and exact(a["scope"], spatial["scope"]) and uint(a["revision"]), "COMMON_ABSTRACT_STATE", "Exact relational scope/version required")
    need(type(a["entities"]) is dict and len(a["entities"]) == 2 and a["regions"] == {}, "MISSING_RESOLVER", "Current abstract route capability is two-entity open ground")
    for entity in a["entities"].values():
        closed(entity, {"radius_u", "height_u"}, "COMMON_ABSTRACT_STATE")
        need(uint(entity["radius_u"]) and entity["radius_u"] > 0 and uint(entity["height_u"]) and entity["height_u"] > 0, "COMMON_ABSTRACT_STATE", "Exact positive bodies required")
    need(len(a["relations"]) == 1, "COMMON_ABSTRACT_STATE", "One complete sourced pair required")
    for r in a["relations"]:
        closed(r, {"entity_ids", "minimum_u", "maximum_u"}, "COMMON_ABSTRACT_STATE")
        need(r["entity_ids"] == sorted(a["entities"]) and uint(r["minimum_u"]) and uint(r["maximum_u"]) and r["minimum_u"] <= r["maximum_u"], "COMMON_ABSTRACT_STATE", "Exact ordered distance interval required")
    need(set(a["observers"]) == set(a["entities"]), "COMMON_ABSTRACT_STATE", "Every observer must have explicit knowledge")
    for aid, facts in a["observers"].items():
        closed(facts, {"revision", "current_ids", "relations"}, "COMMON_ABSTRACT_STATE")
        need(uint(facts["revision"]) and type(facts["current_ids"]) is list and facts["current_ids"] == sorted(set(facts["current_ids"]))
             and aid in facts["current_ids"] and set(facts["current_ids"]) <= set(a["entities"]), "COMMON_ABSTRACT_STATE", "Closed observed identities required")
        need(all(r["entity_ids"] == sorted(set(r["entity_ids"])) and set(r["entity_ids"]) <= set(facts["current_ids"]) for r in facts["relations"]), "COMMON_ABSTRACT_STATE", "Unknown identities cannot leak through relations")
        need(type(facts["relations"]) is list and len(facts["relations"]) == (1 if len(facts["current_ids"]) == 2 else 0), "COMMON_ABSTRACT_STATE", "Exact current observed pair required")
        for relation in facts["relations"]:
            closed(relation, {"entity_ids", "minimum_u", "maximum_u"}, "COMMON_ABSTRACT_STATE")
            need(exact(relation, a["relations"][0]), "COMMON_ABSTRACT_STATE", "Current observed distance must equal its sourced current relation")
    source = spatial["source"]
    closed(source, {"kind", "source_ref", "declaration", "source_fingerprint"}, "COMMON_ABSTRACT_SOURCE_REQUIRED")
    closed(source["declaration"], {"setup", "entities"}, "COMMON_ABSTRACT_SOURCE_REQUIRED")
    setup = source["declaration"]["setup"]
    closed(setup, {"source_ref", "distance_u", "known_by"}, "COMMON_ABSTRACT_SOURCE_REQUIRED")
    need(setup["source_ref"] == source["source_ref"] and uint(setup["distance_u"]) and type(setup["known_by"]) is dict
         and set(setup["known_by"]) == set(a["observers"])
         and all(type(ids) is list and all(type(x) is str for x in ids) and len(ids) == len(set(ids))
                 and sorted(ids) == a["observers"][aid]["current_ids"] for aid, ids in setup["known_by"].items()),
         "COMMON_ABSTRACT_SOURCE_REQUIRED", "Source knowledge declaration must remain the original explicit knowledge")
    need(source["kind"] == "relational_source" and source["source_fingerprint"] == fingerprint(source["declaration"])
         and exact(source["declaration"]["entities"], a["entities"]), "COMMON_ABSTRACT_SOURCE_REQUIRED", "Actual source declaration/body binding required")
