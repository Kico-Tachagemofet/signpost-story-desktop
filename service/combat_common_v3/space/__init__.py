"""Versioned space strategies; every mechanical effect stays in one executor."""
from copy import deepcopy

from service.combat_rules.validator import fingerprint
from .. import ABSTRACT_PROFILE, MAP_PROFILE
from ..contracts import need, exact, closed, uint, make, document, checked_hash

RECORD = {"plan", "cursor", "prefixes", "status", "terminal_event_id", "ordinal", "after_fingerprint"}
SNAPSHOT = {"spatial", "actors", "factions", 'effect_regions', "movement_remaining_u", "state_revision", "at_event_seq"}


def strategy(profile):
    if profile == ABSTRACT_PROFILE:
        from . import abstract
        return abstract
    need(profile == MAP_PROFILE, "SPATIAL_PROFILE_MISMATCH", "Unknown saved spatial profile")
    from . import map as map_strategy
    return map_strategy


def flat(spatial):
    return {k: deepcopy(v) for k, v in spatial.items() if k != "movement_records"}


def create(profile, scope, pack, actors, controllers, *, positions=None, abstract_setup=None, scenario_id=None):
    raw, metadata, source = strategy(profile).create(scope, pack, actors, controllers, positions=positions,
                                                    abstract_setup=abstract_setup, scenario_id=scenario_id)
    return make("CommonSpatialState", profile_id=profile, scope=scope, revision=raw["revision"], authority=raw,
                map_runtime=metadata, movement_records={}, source=source)


def identity(spatial, observer_id, pack):
    view = strategy(spatial["profile_id"]).observed(spatial, observer_id, pack)
    return make("CommonSpatialIdentity", profile_id=spatial["profile_id"], scope=spatial["scope"], rules=pack.pin,
        scene_revision=spatial["revision"], observer_id=observer_id, knowledge_revision=view["revision"],
        spatial_fingerprint=fingerprint(view), source_fingerprint=spatial["source"]["source_fingerprint"])


def observed_ids(spatial, observer_id, pack):
    return strategy(spatial["profile_id"]).observed(spatial, observer_id, pack)["current_ids"]


def range_result(spatial, actor_id, target_id, reach_u, pack):
    need(target_id in observed_ids(spatial, actor_id, pack), "INVALID_TARGET", "Target is not currently observed")
    return strategy(spatial["profile_id"]).range_result(spatial, actor_id, target_id, reach_u, pack)


def visible(spatial, actor_id, target_id, pack):
    return target_id in observed_ids(spatial, actor_id, pack)


def snapshot(state, actor_id, pack):
    from ..regions import active
    remaining = sum(g["remaining"] for g in state["actors"][actor_id]["projection"]["budget"]["grants"] if g["kind"] == "movement")
    result = {"spatial": flat(state["spatial"]), "actors": {k: {"source": deepcopy(v["source"]), "body": deepcopy(v["body"])} for k, v in state["actors"].items()},
            "factions": {p["entity_id"]: p["faction_id"] for p in state["combat"]["participants"]},
            'effect_regions': active(state),
            "movement_remaining_u": remaining, "state_revision": state["revision"], "at_event_seq": len(state["events"])}
    if state['spatial']['profile_id']==MAP_PROFILE:
        from ..perception import observed
        result['observer_entities']=deepcopy(observed(state,actor_id,pack)['bq_snapshot']['entity_observations'])
    return result


def _plan_from(before, actor_id, target_id, request_id, command, pack):
    closed(before, SNAPSHOT | (set(before) & {'observer_entities'}), "COMMON_SPATIAL_SNAPSHOT")
    spatial = {**deepcopy(before["spatial"]), "movement_records": {}}
    data = strategy(spatial["profile_id"]).plan(before, actor_id, target_id, request_id, command, pack)
    value = make("CommonSpatialPlan", profile_id=spatial["profile_id"], scope=spatial["scope"], actor_id=actor_id,
        target_id=target_id, request_id=request_id, scene_revision=spatial["revision"], public_identity=identity(spatial, actor_id, pack),
        source_fingerprint=spatial["source"]["source_fingerprint"], command=command, authority_before=before,
        distance_u=data["distance_u"], movement_cost_u=data["movement_cost_u"], map_path=data["map_path"], boundaries=data["boundaries"], plan_fingerprint="pending")
    value["plan_fingerprint"] = fingerprint({k: v for k, v in value.items() if k != "plan_fingerprint"})
    return value


def plan(state, actor_id, target_id, request_id, command, pack):
    need(not any(r["status"] == "pending" for r in state["spatial"]["movement_records"].values()), "PENDING_ROOT", "Settle original movement before another")
    return _plan_from(snapshot(state, actor_id, pack), actor_id, target_id, request_id, command, pack)


def validate_plan(value, pack):
    document(value, "CommonSpatialPlan"); checked_hash(value, "plan_fingerprint")
    expected = _plan_from(value["authority_before"], value["actor_id"], value["target_id"], value["request_id"], value["command"], pack)
    need(exact(value, expected), "COMMON_MOVE_PROOF", "Plan must equal the actual source/observed-space recomputation")
    return value


def public_plan(value, pack):
    known = set(observed_ids(value['authority_before']['spatial'], value['actor_id'], pack))
    known.update(rid for rid, region in value['authority_before']['effect_regions'].items() if value['actor_id'] in region['known_by'])
    return make("CommonPublicSpatialPlan", profile_id=value["profile_id"], identity=value["public_identity"],
        distance_u=value["distance_u"], movement_cost_u=value["movement_cost_u"], map_path=value["map_path"],
        known_boundaries=[{"type": b["type"], "subject_id": b["subject_id"], "distance_u": b["distance_u"]} for b in value["boundaries"] if b['subject_id'] in known],
        plan_fingerprint=value["plan_fingerprint"])


def _cursor(plan, distance, processed, checkpoint, pack):
    need(uint(distance) and distance <= plan["distance_u"], "COMMON_SPATIAL_CURSOR", "Bounded actual prefix required")
    amounts = strategy(plan["profile_id"]).prefix(plan, distance, processed, pack)
    value = make("CommonSpatialCursor", profile_id=plan["profile_id"], scope=plan["scope"], request_id=plan["request_id"],
        plan_fingerprint=plan["plan_fingerprint"], distance_u=distance, movement_spent_u=amounts["movement_spent_u"],
        processed_boundary_event_ids=processed, map_cursor=amounts["map_cursor"], checkpoint_fingerprint=fingerprint(checkpoint), cursor_fingerprint="pending")
    value["cursor_fingerprint"] = fingerprint({k: v for k, v in value.items() if k != "cursor_fingerprint"})
    return value


def begin(spatial, plan, pack):
    need(plan["request_id"] not in spatial["movement_records"] and exact(flat(spatial), plan["authority_before"]["spatial"]), "COMMON_MOVE_PROOF", "Original current authority required")
    validate_plan(plan, pack)
    result = deepcopy(spatial)
    cursor = _cursor(plan, 0, [], flat(spatial), pack)
    result["movement_records"][plan["request_id"]] = {"plan": deepcopy(plan), "cursor": cursor, "prefixes": [], "status": "pending",
        "terminal_event_id": None, "ordinal": len(result["movement_records"]) + 1, "after_fingerprint": fingerprint(flat(result))}
    return result, cursor


def next_stop(plan, cursor):
    processed = cursor["processed_boundary_event_ids"]
    boundary = next((b for b in plan["boundaries"] if b["event_id"] not in processed), None)
    if boundary is not None:
        need(boundary["distance_u"] >= cursor["distance_u"], "COMMON_BOUNDARY_ORDER", "Cannot skip an earlier boundary")
        return boundary["distance_u"], deepcopy(boundary)
    return plan["distance_u"], None


def advance(spatial, plan, distance, pack):
    row = spatial["movement_records"][plan["request_id"]]
    need(row["status"] == "pending" and exact(row["plan"], plan) and distance >= row["cursor"]["distance_u"], "COMMON_SPATIAL_CURSOR", "Only original pending movement may advance")
    processed = row["cursor"]["processed_boundary_event_ids"]
    pending = [b for b in plan["boundaries"] if b["event_id"] not in processed]
    need(not pending or distance <= pending[0]["distance_u"], "COMMON_BOUNDARY_ORDER", "Cannot move through an unhandled reaction/region boundary")
    prefixes = [*row["prefixes"], distance] if distance > row["cursor"]["distance_u"] else row["prefixes"]
    checkpoint = strategy(plan["profile_id"]).apply_prefixes(plan, prefixes, pack)
    result = {**checkpoint, "movement_records": deepcopy(spatial["movement_records"])}
    cursor = _cursor(plan, distance, processed, checkpoint, pack)
    result["movement_records"][plan["request_id"]].update(prefixes=prefixes, cursor=cursor, after_fingerprint=fingerprint(checkpoint))
    return result, cursor


def consume(spatial, plan, boundary, pack):
    result = deepcopy(spatial)
    row = result["movement_records"][plan["request_id"]]
    distance, expected = next_stop(plan, row["cursor"])
    need(exact(expected, boundary) and distance == row["cursor"]["distance_u"], "COMMON_BOUNDARY_ORDER", "Consume exact reached boundary once")
    done = [*row["cursor"]["processed_boundary_event_ids"], boundary["event_id"]]
    row["cursor"] = _cursor(plan, distance, done, flat(result), pack)
    return result, row["cursor"]


def finalize(spatial, plan, outcome, event_id, pack):
    result = deepcopy(spatial)
    row = result["movement_records"][plan["request_id"]]
    need(row["status"] == "pending" and outcome in ("succeeded", "interrupted"), "COMMON_SPATIAL_TERMINAL", "One original movement terminal required")
    need(outcome != "succeeded" or row["cursor"]["distance_u"] == plan["distance_u"] and len(row["cursor"]["processed_boundary_event_ids"]) == len(plan["boundaries"]), "COMMON_SPATIAL_TERMINAL", "Successful movement must reach and consume entire route")
    row.update(status="completed" if outcome == "succeeded" else "interrupted", terminal_event_id=event_id)
    return result


def validate(spatial, pack):
    document(spatial, "CommonSpatialState")
    strategy(spatial["profile_id"]).validate(spatial, pack)
    need(spatial["revision"] == spatial["authority"]["revision"], "COMMON_SPATIAL_CURSOR", "Outer/inner spatial revision differs")
    rows = sorted(spatial["movement_records"].values(), key=lambda r: r["ordinal"])
    if spatial['profile_id'] == ABSTRACT_PROFILE:
        origin = rows[0]['plan']['authority_before']['spatial'] if rows else spatial
        strategy(ABSTRACT_PROFILE).validate_origin(origin, pack)
    last = None
    for index, row in enumerate(rows):
        closed(row, RECORD, "COMMON_SPATIAL_RECORD")
        need(type(row["ordinal"]) is int and row["ordinal"] == index + 1, "COMMON_SPATIAL_RECORD", "Contiguous exact movement order required")
        p, c = row["plan"], row["cursor"]
        validate_plan(p, pack); document(c, "CommonSpatialCursor"); checked_hash(c, "cursor_fingerprint")
        need(p["request_id"] in spatial["movement_records"] and exact(spatial["movement_records"][p["request_id"]], row), "COMMON_SPATIAL_RECORD", "Original record key differs")
        if last is not None:
            need(last["status"] != "pending" and exact(last["checkpoint"], p["authority_before"]["spatial"]), "COMMON_SPATIAL_TERMINAL", "New movement must follow exact settled current position")
        need(type(row["prefixes"]) is list and all(uint(x) and x > 0 for x in row["prefixes"])
             and all(a < b for a, b in zip(row["prefixes"], row["prefixes"][1:])), "COMMON_SPATIAL_CURSOR", "Monotonic exact prefixes required")
        distance = row["prefixes"][-1] if row["prefixes"] else 0
        checkpoint = strategy(p["profile_id"]).apply_prefixes(p, row["prefixes"], pack)
        done = c["processed_boundary_event_ids"]
        reached = [b["event_id"] for b in p["boundaries"] if b["distance_u"] <= distance]
        required = [b["event_id"] for b in p["boundaries"] if b["distance_u"] < distance]
        need(type(done) is list and done == reached[:len(done)] and set(required) <= set(done), "COMMON_BOUNDARY_ORDER", "Reached boundary prefix required")
        expected = _cursor(p, distance, done, checkpoint, pack)
        need(exact(c, expected) and row["after_fingerprint"] == fingerprint(checkpoint), "COMMON_SPATIAL_CURSOR", "Spatial cursor/checkpoint differs from actual route prefix")
        need(row["status"] in ("pending", "completed", "interrupted") and (row["terminal_event_id"] is None) == (row["status"] == "pending"), "COMMON_SPATIAL_TERMINAL", "Exact terminal state/event binding required")
        need(row["status"] != "completed" or distance == p["distance_u"] and len(done) == len(p["boundaries"]), "COMMON_SPATIAL_TERMINAL", "Completed route is incomplete")
        last = {"checkpoint": checkpoint, "status": row["status"]}
    if last is not None:
        need(exact(flat(spatial), last["checkpoint"]), "COMMON_SPATIAL_CURSOR", "Current authority differs from final verified spatial checkpoint")
    return spatial


def historical(spatial, revision, pack):
    if spatial["revision"] == revision:
        return deepcopy(spatial)
    for row in sorted(spatial["movement_records"].values(), key=lambda r: r["ordinal"]):
        p = row["plan"]
        base = p["authority_before"]["spatial"]
        if base["revision"] == revision:
            return {**deepcopy(base), "movement_records": {}}
        for index in range(1, len(row["prefixes"]) + 1):
            candidate = strategy(p["profile_id"]).apply_prefixes(p, row["prefixes"][:index], pack)
            if candidate["revision"] == revision:
                return {**candidate, "movement_records": {}}
    need(False, "COMMON_SPATIAL_HISTORY", "Original spatial checkpoint is absent")
