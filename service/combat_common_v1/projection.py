"""Public observer projection, separate from internal proof/authority snapshots."""
from copy import deepcopy

from service.combat_rules.validator import fingerprint
from service.combat_runtime.projection import actor_name
from . import MAP_PROFILE
from .contracts import need, make, identity, document
from . import space


def _map_display(spatial, observed):
    if spatial["profile_id"] != MAP_PROFILE: return None
    metadata = spatial["map_runtime"]
    known = observed["bq_snapshot"]
    geometry = known["geometry_snapshot"]
    layers = []
    for layer in sorted({s["layer_id"] for s in geometry["surfaces"]}):
        surfaces = [s["surface_id"] for s in geometry["surfaces"] if s["layer_id"] == layer]
        obstacles = [o["obstacle_id"] for o in geometry["obstacles"] if metadata["obstacle_layers"].get(o["obstacle_id"]) == layer]
        layers.append({"layer_id": layer, "label": layer, "surface_ids": surfaces, "obstacle_ids": obstacles, "region_ids": []})
    own = next(o for o in known["entity_observations"] if o["entity_id"] == known["observer_id"])
    return {"profile_id": MAP_PROFILE, "title": metadata["title"], "layers": layers,
            "surface_labels": {s["surface_id"]: metadata.get("surface_labels", {}).get(s["surface_id"], s["surface_id"]) for s in geometry["surfaces"]},
            "current_layer_id": own["last_known_position"]["layer_id"], "public_options": []}


def view(state, observer_id, pack, names=None):
    before = fingerprint(state)
    observed = space.strategy(state["spatial"]["profile_id"]).observed(state["spatial"], observer_id, pack)
    current = set(observed["current_ids"])
    need(observer_id in current, "OBSERVER_UNKNOWN", "Observer cannot read another seat")
    participants = []
    for p in state["combat"]["participants"]:
        if p["entity_id"] not in current: continue
        a, body = state["actors"][p["entity_id"]], state["actors"][p["entity_id"]]["body"]
        participants.append({"entity_id": p["entity_id"], "controller": p["controller"], "faction_id": p["faction_id"],
            "initiative_total": p["initiative_total"], "name": actor_name(p["entity_id"], a, names), "hp": body["hp"], "max_hp": body["max_hp"],
            "temp_hp": body["temp_hp"], "ac": body["ac"], "conditions": deepcopy(body["conditions"]),
            "attacks_per_action": a["projection"]["attacks_per_action"], "down": body["hp"] <= 0 or body["death"]["dead"]})
    relations = []
    for tid in sorted(current - {observer_id}):
        r = space.range_result(state["spatial"], observer_id, tid, 0, pack)
        relations.append({"entity_ids": sorted((observer_id, tid)), "minimum_u": r.get("minimum_u", r["distance_u"]),
                          "maximum_u": r.get("maximum_u", r["distance_u"])})
    logs = []
    request_actors = {inp["intent"]["request_id"]: inp["intent"]["actor_id"] for inp in state["action_inputs"].values()}
    for e in state["events"]:
        p = e["payload"]
        source_actor = request_actors.get(e["request_id"])
        if source_actor is not None and source_actor not in current: continue
        subjects = [p[key] for key in ("actor_id", "target_id", "source_actor_id", "subject_id") if key in p]
        if any(s not in current for s in subjects): continue
        visible_payload = deepcopy(p)
        if p["type"] == "combat_started":
            visible_payload["participant_ids"] = [aid for aid in p["participant_ids"] if aid in current]
        logs.append({"public_id": identity("common.public", [state["scope"], observer_id, e["event_id"]]), "seq": e["seq"], "payload": visible_payload})
    pending = []
    if state["combat"]["pending_root_action_id"] is not None:
        root = state["receipts"][state["combat"]["pending_root_action_id"]]
        for wid in root["pending_window_ids"]:
            w = state["windows"][wid]
            offered = next((r for r in w["responders"] if r["entity_id"] == observer_id), None)
            if offered is None: continue
            options = [{"option_id": o["option_id"], "definition_id": o["definition_id"], "name": pack.definition(o["definition_id"])["display_name"],
                        "operation": pack.operation(o["definition_id"]), "summary": "离开接战范围触发的真实借机攻击。",
                        "response_id": o["action_intent"]["request_id"], "uses_reaction_resource": o["uses_reaction_resource"], "costs": deepcopy(o["costs"])} for o in offered["options"]]
            subject = w["trigger"]["subject_id"]
            pending.append({"window_id": wid, "root_action_id": root["action_id"], "phase": "movement_boundary", "trigger_subject_id": subject if subject in current else None,
                "trigger_subject_name": actor_name(subject, state["actors"][subject], names) if subject in current else None,
                "expected_revision": state["revision"], "decline_response_id": identity("common.decline", wid), "options": options})
    own = state["actors"][observer_id]
    b = deepcopy(own["projection"]["budget"])
    b.update(attacks_per_action=own["projection"]["attacks_per_action"], movement_speed_u=own["projection"]["movement_speed_u"])
    known = observed.get("bq_snapshot", observed)
    public = make("CommonPublicView", scope=state["scope"], revision=state["revision"], phase=state["combat"]["phase"], round=state["combat"]["round"],
        combat_id=state["combat"]["combat_id"], selected_actor_id=state["combat"]["selected_actor_id"] if state["combat"]["selected_actor_id"] in current else None,
        selection_authority=state["combat"]["selection_authority"] if state["combat"]["selected_actor_id"] in current else None,
        participants=participants, observer_id=observer_id, knowledge=known, spatial_profile=state["spatial"]["profile_id"],
        spatial={"profile_id": state["spatial"]["profile_id"], "revision": state["spatial"]["revision"], "relations": relations, "regions": []},
        map_display=_map_display(state["spatial"], observed), own_budget=b,
        own_body={k: deepcopy(own["body"][k]) for k in ("hp", "max_hp", "temp_hp", "conditions")}, known_spells=[],
        read_gate=state["combat"]["round_read_gate"], pending_options=pending, mechanical_log=logs,
        stage="common_microchain_not_full_formal_application")
    need(fingerprint(state) == before, "PROJECTION_MUTATION", "Public view changed authority")
    return document(public, "CommonPublicView")


def narrative_space(public):
    document(public, "CommonPublicView")
    result = make("CommonNarrativeSpatialFacts", observer_id=public["observer_id"], profile_id=public["spatial_profile"],
        knowledge_revision=public["knowledge"]["revision"], units_per_ft=1000,
        entities=[{"entity_id": p["entity_id"], "name": p["name"]} for p in public["participants"]],
        relations=public["spatial"]["relations"], regions=public["spatial"]["regions"], geometry_omitted=True)
    return document(result, "CommonNarrativeSpatialFacts")
