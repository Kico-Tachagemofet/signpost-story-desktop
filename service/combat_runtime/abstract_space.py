"""Candidate relational spatial contract, independent of BQ geometry.

This is a trusted pure adapter, not an endpoint or a second combat executor.
It answers from recorded facts and prepares immutable movement proofs. Costs,
dice, reactions and HP must be executed by the common runtime after the
versioned budget/transaction integration is accepted.
"""
from copy import deepcopy

from service.combat_rules.validator import fingerprint
from .common import require

VERSION = "abstract_space/1"
MAX_U = 10_000_000


def _id(value):
    return isinstance(value, str) and 0 < len(value) <= 160 and not any(ord(c) < 32 for c in value)


def _integer(value, minimum=0):
    return type(value) is int and minimum <= value <= MAX_U


def _pair(a, b):
    return tuple(sorted((a, b)))


def relation(a, b, minimum_u, maximum_u=None):
    """Origin-to-origin distance interval; unknown distances have no record."""
    return {"entity_ids": sorted((a, b)), "minimum_u": minimum_u,
            "maximum_u": minimum_u if maximum_u is None else maximum_u}


def _relations(items, ids):
    require(isinstance(items, list) and len(items) <= len(ids) * max(0, len(ids)-1)//2,
            "ABSTRACT_RELATIONS", "Bounded relation list required")
    seen = set()
    for item in items:
        require(isinstance(item, dict) and set(item) == {"entity_ids", "minimum_u", "maximum_u"},
                "ABSTRACT_RELATIONS", "Closed distance interval required")
        pair = item["entity_ids"]
        require(isinstance(pair, list) and len(pair) == 2 and pair == sorted(set(pair)) and set(pair) <= ids,
                "ABSTRACT_RELATIONS", "Two distinct registered entities required")
        require(tuple(pair) not in seen and _integer(item["minimum_u"]) and _integer(item["maximum_u"])
                and item["minimum_u"] <= item["maximum_u"], "ABSTRACT_RELATIONS", "Unique bounded interval required")
        seen.add(tuple(pair))


def _validate_structure(scene):
    require(isinstance(scene, dict) and set(scene) == {"kind", "version", "scope", "revision", "entities", "relations", "observers", "environment", "regions", "movement_records"},
            "ABSTRACT_SCENE", "Closed abstract scene required")
    require(scene["kind"] == "AbstractSceneState" and scene["version"] == VERSION and _integer(scene["revision"]),
            "ABSTRACT_VERSION", "Explicit supported spatial version required")
    require(set(scene["scope"]) == {"game_id", "branch_id", "scene_id"} and all(_id(x) for x in scene["scope"].values()),
            "ABSTRACT_SCOPE", "One game/branch/scene scope required")
    require(isinstance(scene["entities"], dict) and 1 <= len(scene["entities"]) <= 64, "ABSTRACT_ENTITIES", "One to 64 trusted entity sizes required")
    ids = set(scene["entities"])
    for eid, body in scene["entities"].items():
        require(_id(eid) and set(body) == {"radius_u"} and _integer(body["radius_u"]), "ABSTRACT_BODY", "Source-backed radius required")
    _relations(scene["relations"], ids)
    require(set(scene["environment"]) == {"open_ground", "source_ref"} and type(scene["environment"]["open_ground"]) is bool
            and _id(scene["environment"]["source_ref"]), "ABSTRACT_ENVIRONMENT", "Explicit sourced open-ground declaration required")
    require(isinstance(scene["observers"], dict) and set(scene["observers"]) <= ids, "ABSTRACT_OBSERVERS", "Registered observers required")
    for observer, facts in scene["observers"].items():
        require(set(facts) == {"revision", "current_ids", "relations", "effect_lines", "cover"} and _integer(facts["revision"]),
                "ABSTRACT_OBSERVER", "Closed observer facts required")
        current = facts["current_ids"]
        require(isinstance(current, list) and len(current) == len(set(current)) and set(current) <= ids and observer in current,
                "ABSTRACT_OBSERVER", "Current observations cannot invent entities")
        _relations(facts["relations"], set(current))
        for key, vocabulary in (("effect_lines", {"clear", "blocked", "unknown"}), ("cover", {"none", "half", "three_quarters", "total", "unknown"})):
            require(isinstance(facts[key], dict) and set(facts[key]) <= set(current) and all(x in vocabulary for x in facts[key].values()),
                    "ABSTRACT_OBSERVER", "Closed observation values required")
    require(isinstance(scene["regions"], dict), "ABSTRACT_REGIONS", "Explicit region membership required")
    for rid, region in scene["regions"].items():
        require(_id(rid) and set(region) == {"shape", "source_ref", "members", "known_by"}
                and region["shape"] in ("circle", "cone", "line", "burst", "declared") and _id(region["source_ref"])
                and isinstance(region["members"], list) and set(region["members"]) <= ids and len(region["members"]) == len(set(region["members"]))
                and isinstance(region["known_by"], list) and set(region["known_by"]) <= set(scene["observers"]),
                "ABSTRACT_REGIONS", "Sourced area membership and observer disclosure required")
    require(isinstance(scene["movement_records"], dict), "ABSTRACT_MOVEMENT", "Movement replay ledger required")
    return scene


def validate(scene):
    _validate_structure(scene)
    _validate_movement_records(scene)
    return scene


def create_scene(scope, entities, relations, observers, *, open_ground=False, source_ref, regions=None):
    scene = {"kind": "AbstractSceneState", "version": VERSION, "scope": deepcopy(scope), "revision": 1,
             "entities": deepcopy(entities), "relations": deepcopy(relations), "observers": deepcopy(observers),
             "environment": {"open_ground": open_ground, "source_ref": source_ref},
             "regions": deepcopy(regions or {}), "movement_records": {}}
    validate(scene)
    return scene


def _observer_view(scene, observer_id):
    require(observer_id in scene["observers"], "OBSERVER_UNKNOWN", "No recorded observer facts")
    observed = scene["observers"][observer_id]
    current = set(observed["current_ids"])
    return {"version": VERSION, "scope": deepcopy(scene["scope"]), "revision": scene["revision"],
            "observer_id": observer_id, "facts": deepcopy(observed),
            "entities": {x: deepcopy(scene["entities"][x]) for x in observed["current_ids"]},
            "regions": {rid: {"shape": region["shape"], "source_ref": region["source_ref"],
                              "members": sorted(set(region["members"]) & current)}
                        for rid, region in scene["regions"].items() if observer_id in region["known_by"]}}


def observer_view(scene, observer_id):
    validate(scene)
    return _observer_view(scene, observer_id)


def _identity(scene, observer_id):
    view = _observer_view(scene, observer_id)
    return {"version": VERSION, "scope": deepcopy(scene["scope"]), "scene_revision": scene["revision"],
            "observer_id": observer_id, "knowledge_revision": view["facts"]["revision"], "spatial_fingerprint": fingerprint(view)}


def identity(scene, observer_id):
    validate(scene)
    return _identity(scene, observer_id)


def _distance(scene, actor_id, target_id, *, measurement="origin", authority=False):
    require(actor_id in scene["entities"] and target_id in scene["entities"], "INVALID_TARGET", "Registered spatial entities required")
    require(measurement in ("origin", "edge"), "ABSTRACT_MEASUREMENT", "Origin or footprint edge measurement required")
    if actor_id == target_id:
        return {"status": "known", "minimum_u": 0, "maximum_u": 0}
    if authority:
        records = scene["relations"]
    else:
        view = _observer_view(scene, actor_id)
        if target_id not in view["facts"]["current_ids"]:
            return {"status": "unknown", "reason": "TARGET_NOT_CURRENT"}
        records = view["facts"]["relations"]
    pair = _pair(actor_id, target_id)
    value = next((r for r in records if tuple(r["entity_ids"]) == pair), None)
    if value is None:
        return {"status": "unknown", "reason": "DISTANCE_UNKNOWN"}
    offset = sum(scene["entities"][x]["radius_u"] for x in pair) if measurement == "edge" else 0
    return {"status": "known", "minimum_u": max(0, value["minimum_u"]-offset), "maximum_u": max(0, value["maximum_u"]-offset)}


def distance(scene, actor_id, target_id, *, measurement="origin", authority=False):
    validate(scene)
    return _distance(scene, actor_id, target_id, measurement=measurement, authority=authority)


def range_query(scene, actor_id, target_id, maximum_u, *, measurement="origin"):
    require(_integer(maximum_u), "ABSTRACT_RANGE", "Bounded source range required")
    value = distance(scene, actor_id, target_id, measurement=measurement)
    if value["status"] == "unknown":
        return {**value, "within_range": False}
    lo, hi = value["minimum_u"], value["maximum_u"]
    return {**value, "status": "ambiguous" if lo <= maximum_u < hi else "known", "within_range": hi <= maximum_u,
            "reason": "DISTANCE_AMBIGUOUS" if lo <= maximum_u < hi else None if hi <= maximum_u else "OUT_OF_RANGE"}


def effect_line(scene, actor_id, target_id):
    facts = observer_view(scene, actor_id)["facts"]
    if actor_id == target_id:
        return "clear"
    if target_id not in facts["current_ids"]:
        return "unknown"
    return facts["effect_lines"].get(target_id, "unknown")


def area_members(scene, observer_id, region_id):
    view = observer_view(scene, observer_id)
    require(region_id in view["regions"], "AREA_RULING_REQUIRED", "This observer has no current sourced area membership")
    region = view["regions"][region_id]
    return {"region_id": region_id, "shape": region["shape"], "source_ref": region["source_ref"],
            "entity_ids": sorted(set(region["members"]) & set(view["facts"]["current_ids"]))}


def _make_proof(scene, actor_id, target_id, displacement_u, *, direction, request_id):
    require(_id(request_id) and actor_id != target_id and direction in ("approach", "withdraw") and _integer(displacement_u, 1),
            "ABSTRACT_MOVE", "Closed movement intent required")
    require(scene["environment"]["open_ground"], "SPATIAL_RULING_REQUIRED", "Non-open movement needs an explicit route ruling before any payment")
    require(len(scene["entities"]) == 2, "MULTI_ENTITY_ROUTE_RULING_REQUIRED", "Additional bodies need a sourced route/occupancy ruling before movement")
    require(not scene["regions"], "REGION_TRANSITION_RULING_REQUIRED", "Active region entry/exit must be supplied as ordered route boundaries")
    observed = _distance(scene, actor_id, target_id)
    actual = _distance(scene, actor_id, target_id, authority=True)
    require(observed["status"] == actual["status"] == "known" and observed["minimum_u"] == observed["maximum_u"] == actual["minimum_u"] == actual["maximum_u"],
            "DISTANCE_RULING_REQUIRED", "Movement target requires a current exact origin distance")
    start = actual["minimum_u"]
    end = start + displacement_u * (-1 if direction == "approach" else 1)
    radii = scene["entities"][actor_id]["radius_u"] + scene["entities"][target_id]["radius_u"]
    require(radii <= end <= MAX_U, "ABSTRACT_MOVE", "Movement cannot overlap target bodies or exceed the bounded scene")
    proof = {"kind": "AbstractMovementProof", "version": VERSION, "scope": deepcopy(scene["scope"]), "request_id": request_id,
             "actor_id": actor_id, "target_id": target_id, "direction": direction, "displacement_u": displacement_u,
             "movement_cost_u": displacement_u, "start_distance_u": start, "end_distance_u": end,
             "scene_before_fingerprint": fingerprint(scene), "observer_identity": _identity(scene, actor_id),
             "source_ref": scene["environment"]["source_ref"]}
    proof["proof_fingerprint"] = fingerprint(proof)
    return proof


def plan_movement(scene, actor_id, target_id, displacement_u, *, direction, request_id):
    validate(scene)
    records = scene["movement_records"]
    old = records.get(request_id)
    if old is not None:
        proof = old["proof"]
        require((actor_id, target_id, displacement_u, direction) ==
                (proof["actor_id"], proof["target_id"], proof["displacement_u"], proof["direction"]),
                "ABSTRACT_REPLAY", "Same movement request cannot change its original intent")
        return deepcopy(proof)
    require(all(r["reached_u"] == r["proof"]["displacement_u"] for r in records.values()),
            "ABSTRACT_PENDING_MOVEMENT", "Finish or settle the original movement before starting another")
    return _make_proof(scene, actor_id, target_id, displacement_u, direction=direction, request_id=request_id)


def _flat(scene):
    return {k: deepcopy(v) for k, v in scene.items() if k != "movement_records"}


def _spatial_prefix(before, proof, prefixes):
    """Recompute the exact spatial checkpoint from original facts + prefixes."""
    after = deepcopy(before)
    aid, tid = proof["actor_id"], proof["target_id"]
    old_reached = 0
    for reached in prefixes:
        delta = reached - old_reached
        exact = proof["start_distance_u"] + reached * (-1 if proof["direction"] == "approach" else 1)
        def update(records):
            for rel in records:
                pair = rel["entity_ids"]
                if pair == sorted((aid, tid)):
                    rel.update(minimum_u=exact, maximum_u=exact)
                elif aid in pair:
                    rel["minimum_u"] = max(0, rel["minimum_u"]-delta)
                    rel["maximum_u"] = min(MAX_U, rel["maximum_u"]+delta)
        update(after["relations"])
        for facts in after["observers"].values():
            if aid in facts["current_ids"]:
                update(facts["relations"])
                facts["revision"] += 1
            else:
                facts["relations"] = [r for r in facts["relations"] if aid not in r["entity_ids"]]
        after["revision"] += 1
        old_reached = reached
    return after


def _validate_movement_records(scene):
    records = scene["movement_records"]
    if not records:
        return
    fields = {"kind", "version", "ordinal", "proof", "proof_fingerprint", "scene_before", "prefixes", "reached_u", "scene_after_fingerprint"}
    for request_id, record in records.items():
        require(_id(request_id) and isinstance(record, dict) and set(record) == fields,
                "ABSTRACT_MOVEMENT_LEDGER", "Closed original proof/checkpoint record required")
        require(record["kind"] == "AbstractMovementRecord" and record["version"] == VERSION
                and _integer(record["ordinal"], 1), "ABSTRACT_MOVEMENT_LEDGER", "Versioned ordered movement record required")
    ordered = sorted(records.items(), key=lambda item: item[1]["ordinal"])
    require([r["ordinal"] for _, r in ordered] == list(range(1, len(records)+1)),
            "ABSTRACT_MOVEMENT_LEDGER", "Movement history order must be unique and contiguous")
    prior, last_after, last_record = {}, None, None
    for request_id, record in ordered:
        proof = record["proof"]
        proof_fields = {"kind", "version", "scope", "request_id", "actor_id", "target_id", "direction", "displacement_u",
                        "movement_cost_u", "start_distance_u", "end_distance_u", "scene_before_fingerprint", "observer_identity", "source_ref", "proof_fingerprint"}
        require(isinstance(proof, dict) and set(proof) == proof_fields and proof["request_id"] == request_id
                and _integer(proof["displacement_u"], 1), "ABSTRACT_MOVEMENT_LEDGER", "Original closed scoped proof required")
        prefixes = record["prefixes"]
        require(isinstance(prefixes, list) and prefixes and all(_integer(p, 1) and p <= proof["displacement_u"] for p in prefixes)
                and all(a < b for a, b in zip(prefixes, prefixes[1:]))
                and _integer(record["reached_u"], 1) and record["reached_u"] == prefixes[-1],
                "ABSTRACT_MOVEMENT_LEDGER", "Saved progress must equal its monotonic original prefix history")
        base = record["scene_before"]
        require(isinstance(base, dict) and "movement_records" not in base, "ABSTRACT_MOVEMENT_LEDGER", "Original spatial checkpoint required")
        original = {**deepcopy(base), "movement_records": deepcopy(prior)}
        _validate_structure(original)
        require(original["scope"] == scene["scope"], "ABSTRACT_MOVEMENT_LEDGER", "History cannot cross a saved scope")
        if last_after is not None:
            require(last_record["reached_u"] == last_record["proof"]["displacement_u"] and base == last_after,
                    "ABSTRACT_MOVEMENT_LEDGER", "A new movement begins after the complete previous checkpoint only")
        expected = _make_proof(original, proof["actor_id"], proof["target_id"], proof["displacement_u"],
                               direction=proof["direction"], request_id=request_id)
        require(proof == expected and record["proof_fingerprint"] == proof["proof_fingerprint"],
                "ABSTRACT_MOVEMENT_LEDGER", "Saved proof must bind the original intent, source, scope and checkpoint")
        computed = _spatial_prefix(base, proof, prefixes)
        require(record["scene_after_fingerprint"] == fingerprint(computed), "ABSTRACT_MOVEMENT_LEDGER", "Saved progress and resulting spatial checkpoint differ")
        last_after, last_record = computed, record
        prior[request_id] = deepcopy(record)
    require(_flat(scene) == last_after, "STALE_REVISION", "Current relations/observations must match the last verified movement checkpoint")


def apply_movement_prefix(scene, proof, reached_u):
    """Pure spatial progress; transact the SAME paid prefix in the common runtime.

    The common executor still has to authorize/pay this prefix and order all
    reactions. This function cannot itself be used as a paid combat action.
    """
    validate(scene)
    require(_integer(reached_u) and reached_u <= proof.get("displacement_u", -1), "ABSTRACT_PROGRESS", "Bounded monotonic movement prefix required")
    original = {k: v for k, v in proof.items() if k != "proof_fingerprint"}
    require(proof.get("proof_fingerprint") == fingerprint(original) and proof.get("version") == VERSION and proof.get("scope") == scene["scope"],
            "ABSTRACT_PROOF", "Original scoped immutable proof required")
    old = scene["movement_records"].get(proof["request_id"])
    if old:
        require(old["proof"] == proof and reached_u >= old["reached_u"], "ABSTRACT_REPLAY", "Replay cannot change the movement or unpay progress")
        if reached_u == old["reached_u"]:
            return deepcopy(scene)
        require(old["ordinal"] == len(scene["movement_records"]), "ABSTRACT_REPLAY", "Only the current movement can advance")
    else:
        require(fingerprint(scene) == proof["scene_before_fingerprint"], "STALE_REVISION", "Movement proof belongs to the original scene only")
        expected = plan_movement(scene, proof["actor_id"], proof["target_id"], proof["displacement_u"], direction=proof["direction"], request_id=proof["request_id"])
        require(proof == expected, "ABSTRACT_PROOF", "Proof must equal the recomputed trusted route and cost")
    if reached_u == 0:
        return deepcopy(scene)
    base = deepcopy(old["scene_before"]) if old else _flat(scene)
    prefixes = [*old["prefixes"], reached_u] if old else [reached_u]
    computed = _spatial_prefix(base, proof, prefixes)
    after = {**computed, "movement_records": deepcopy(scene["movement_records"])}
    after["movement_records"][proof["request_id"]] = {"kind": "AbstractMovementRecord", "version": VERSION,
        "ordinal": old["ordinal"] if old else len(scene["movement_records"])+1, "proof": deepcopy(proof),
        "proof_fingerprint": proof["proof_fingerprint"], "scene_before": base, "prefixes": prefixes,
        "reached_u": reached_u, "scene_after_fingerprint": fingerprint(computed)}
    validate(after)
    return after
