"""Public observer projection, separate from internal proof/authority snapshots."""
from . import perception
from copy import deepcopy

from service.combat_rules.validator import fingerprint
from service.combat_runtime.projection import actor_name
from . import MAP_PROFILE
from .contracts import need, make, identity, document
from . import space


def _roll_subjects(state, payload):
    """A source actor's public roll must not expose an unseen area subject."""
    ref = payload['roll_ref']; fact = state['random_facts'][ref]; subjects = set()
    for event in state['events']:
        p = event['payload']
        if p['type'] == 'source_save_resolved' and p['roll_ref'] == ref: subjects.add(p['target_id'])
    packets = [row['packet'] for row in state['damage_resolutions']]
    packets.extend(packet for frame in state['frames'] for packet in frame['resolution']['packets'])
    for packet in packets:
        if ref in packet['source_roll_refs'] or packet['attack_roll_ref'] == ref: subjects.update((packet['source_actor_id'], packet['target_id']))
    for row in state['damage_resolutions']:
        if fact['key'] in ('concentration.' + row['damage_id'], 'undead_fortitude.' + row['damage_id']): subjects.add(row['target_id'])
    inp = state['action_inputs'].get(payload['action_id'])
    if inp is None: return subjects
    # Areas bind each actual save/packet above, never the anchor as a hit list.
    if inp['operation'] in ('cloud_daggers', 'faerie_fire', 'minor_illusion', 'start_hooks', 'move'): return subjects
    seen = set()
    while inp is not None and inp['frame_id'] not in seen:
        seen.add(inp['frame_id']); subjects.update(inp['intent']['target'].get('entity_ids', []))
        inp = next((row for row in state['action_inputs'].values() if row['frame_id'] == inp['parent_frame_id']), None) if inp['parent_frame_id'] else None
    return subjects


def _map_display(spatial, observed, state=None, pack=None):
    if spatial["profile_id"] != MAP_PROFILE: return None
    if state is not None and pack is not None:
        from .map_actions import view as map_view
        from service.combat_runtime.map_adapter import display
        current = map_view(state, pack)
        current['scene']['knowledge'] = [deepcopy(observed['bq_snapshot'])]
        return display(current, observed['bq_snapshot']['observer_id'], pack)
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
    observed = perception.observed(state, observer_id, pack)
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
        r = perception.range_result(state, observer_id, tid, 0, pack)
        relations.append({"entity_ids": sorted((observer_id, tid)), "minimum_u": r.get("minimum_u", r["distance_u"]),
                          "maximum_u": r.get("maximum_u", r["distance_u"])})
    logs = []
    from . import regions, illusions
    known_regions = {rid for rid, value in state['effect_regions'].items() if observer_id in value['known_by']}
    request_actors = {inp["intent"]["request_id"]: inp["intent"]["actor_id"] for inp in state["action_inputs"].values()}
    for e in state["events"]:
        p = e["payload"]
        if p['type'] == 'world_effect_imported': continue
        source_actor = request_actors.get(e["request_id"])
        if source_actor is not None and source_actor not in current: continue
        if 'region_id' in p and p['region_id'] not in known_regions: continue
        if 'effect_id' in p:
            effect = state['effects'].get(p['effect_id'])
            if effect is not None and effect.get('recipe_key') == 'minor_illusion' and observer_id not in effect['parameters']['known_by']: continue
        subjects = [p[key] for key in ("actor_id", "target_id", "source_actor_id", "subject_id") if key in p]
        if p['type'] == 'roll_recorded': subjects.extend(_roll_subjects(state, p))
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
                        "operation": pack.operation(o["definition_id"]), "summary": {
                            'cutting_words': '对本次实际攻击、检定或伤害使用锋锐言辞。', 'uncanny_dodge': '对这次已命中的攻击使用诡谲闪避。',
                            'sneak_attack': '对本次合法命中追加偷袭；使用限次，不消耗反应。',
                            'bardic_use': '对这次已掷出的数值骰使用已获激励；仅耗这份激励，不消耗反应。'}.get(pack.operation(o['definition_id']), '离开接战范围触发的真实借机攻击。'),
                        "response_id": o["action_intent"]["request_id"], "uses_reaction_resource": o["uses_reaction_resource"], "costs": deepcopy(o["costs"])} for o in offered["options"]]
            subject = w["trigger"]["subject_id"]
            pending.append({"window_id": wid, "root_action_id": root["action_id"], "phase": w['trigger']['phase'], "trigger_subject_id": subject if subject in current else None,
                "trigger_subject_name": actor_name(subject, state["actors"][subject], names) if subject in current else None,
                "expected_revision": state["revision"], "decline_response_id": identity("common.decline", wid), "options": options})
    own = state["actors"][observer_id]
    from .selected_abilities import enabled, material
    own_body = {k:deepcopy(own['body'][k]) for k in ('hp','max_hp','temp_hp','conditions')}
    if enabled(pack): own_body['selected_abilities'] = material(state,pack,observer_id)
    b = deepcopy(own["projection"]["budget"])
    b.update(attacks_per_action=own["projection"]["attacks_per_action"], movement_speed_u=own["projection"]["movement_speed_u"])
    known = observed.get("bq_snapshot", observed)
    public = make("CommonPublicView", scope=state["scope"], revision=state["revision"], phase=state["combat"]["phase"], round=state["combat"]["round"],
        combat_id=state["combat"]["combat_id"], selected_actor_id=state["combat"]["selected_actor_id"] if state["combat"]["selected_actor_id"] in current else None,
        selection_authority=state["combat"]["selection_authority"] if state["combat"]["selected_actor_id"] in current else None,
        participants=participants, observer_id=observer_id, knowledge=known, spatial_profile=state["spatial"]["profile_id"],
        spatial={"profile_id": state["spatial"]["profile_id"], "revision": state["spatial"]["revision"], "relations": relations,
                 "regions": regions.public(state, observer_id, pack) + illusions.public(state, observer_id)},
        map_display=_map_display(state["spatial"], observed, state, pack), own_budget=b,
        own_body=own_body,
        known_spells=[{'definition_id': did, 'name': pack.definition(did)['display_name'],
                       'selection': 'point' if state['spatial']['profile_id'] == MAP_PROFILE and did in pack._data('operations.json') and pack.operation(did) in ('cloud_daggers','faerie_fire','minor_illusion') else 'entities',
                       'minimum_slot': pack.policy(did)['minimum_slot'] if did in pack._data('operations.json') else 0,
                       'available': did in pack._data('operations.json'),
                       'status': 'available' if did in pack._data('operations.json') else 'pending',
                       'reason': None if did in pack._data('operations.json') else '当前版本尚未接通这项法术。'}
                      for did in own['projection']['known_spell_ids']],
        known_features=_features(own, pack, state=state, actor_id=observer_id),
        read_gate=state["combat"]["round_read_gate"], pending_options=pending, mechanical_log=logs,
        stage="common_microchain_not_full_formal_application")
    need(fingerprint(state) == before, "PROJECTION_MUTATION", "Public view changed authority")
    return document(public, "CommonPublicView")


def _features(actor, pack, *, state=None, actor_id=None):
    caps = actor['projection']['capabilities']; rows = []
    melee = any(w.get('equipped') and not w.get('ranged') and w.get('kind') in ('weapon', 'natural') for w in actor['body']['equipment'])
    reaction_source = any(g['kind'] == 'reaction' and g['capacity'] > 0 for g in actor['projection']['budget']['grants'])
    if melee and reaction_source:
        did = 'action.opportunity'; available = did in pack._data('operations.json')
        rows.append({'feature_id': 'opportunity', 'definition_id': did, 'name': pack.definition(did)['display_name'], 'available': available,
            'status': 'available' if available else 'pending', 'activation': 'trigger_only',
            'reason': '已装备近战武器；实际机会取决于当时的目标、观察和反应余量。'})
    for cap, did in (('cutting_words', 'action.cutting_words'), ('uncanny_dodge', 'action.uncanny_dodge'), ('sneak_attack', 'action.sneak_attack')):
        if cap not in caps: continue
        available = did in pack._data('operations.json')
        rows.append({'feature_id': cap, 'definition_id': did, 'name': pack.definition(did)['display_name'], 'available': available,
                     'status': 'available' if available else 'pending', 'activation': 'trigger_only',
                     'reason': '由真实触发窗口选择，费用以当次预览为准。' if available else '当前版本尚未接通这项能力。'})
    if actor['source']['kind'] == 'pc':
        classes = {c['class_id'] for c in actor['source']['profile']['classes']}
        from .selected_abilities import enabled, material
        pending = ([('bardic_inspiration', '吟游激励')] if 'Bard' in classes else [('cunning_action', '灵巧动作'), ('offhand', '副手攻击'), ('shortbow', '短弓'), ('jump_climb', '跳跃／攀爬')]) if not enabled(pack) else [('jump_climb.vertical_map','地图攀爬／高低台跳跃')]
        for key, name in pending: rows.append({'feature_id': key, 'definition_id': None, 'name': name, 'available': False,
            'status': 'pending', 'activation': 'own_turn', 'reason': '已保留本局选择来源，当前版本尚未接通。'})
        if 'Rogue' in classes and sum(g['capacity'] for g in actor['projection']['budget']['grants'] if g['kind'] == 'bonus_action') == 2:
            rows.append({'feature_id': 'thief.fast_hands', 'definition_id': None, 'name': '双附赠动作', 'available': True,
                'status': 'available', 'activation': 'budget', 'reason': '真实双附赠容量；相关动作逐项接通。'})
        if enabled(pack) and state is not None:
            for row in material(state,pack,actor_id)['features']:
                did = row['definition_id']
                rows.append({'feature_id':did,'definition_id':did,'name':pack.definition(did)['display_name'],
                    'available':row['available'],'status':'available','activation':'trigger_only' if row['trigger_only'] else 'own_turn',
                    'reason':'实际可用性、费用与场景资格以当前预览为准。'})
    return rows


def narrative_space(public):
    document(public, "CommonPublicView")
    result = make("CommonNarrativeSpatialFacts", observer_id=public["observer_id"], profile_id=public["spatial_profile"],
        knowledge_revision=public["knowledge"]["revision"], units_per_ft=1000,
        entities=[{"entity_id": p["entity_id"], "name": p["name"]} for p in public["participants"]],
        relations=public["spatial"]["relations"], regions=public["spatial"]["regions"], geometry_omitted=True)
    return document(result, "CommonNarrativeSpatialFacts")
