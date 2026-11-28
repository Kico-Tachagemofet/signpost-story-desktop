"""Production NarratorService adapter for settled runtime round reading.

No polling service, no engine operations from prose. Host owns dispatch and the
same state/events commit writes both the text and its lifecycle presentation.
"""
from copy import deepcopy
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import threading
import time

from . import config, events as ev
from .model_layer import CancelToken, ModelRequest, can_retry, delivery_of, delivery_info, prepare_request


@contextmanager
def _locked(host, session):
    """Fresh admission lease for one actual lock segment, never model I/O."""
    from .runtime_bindings import operation
    with host.lock:
        with operation(session):
            yield


def candidate(s):
    record = (s.state.get("combat_runtime") or {})
    state = record.get("state") or {}
    combat = state.get("combat") or {}
    gate = combat.get("round_read_gate") or {}
    readable = (combat.get("phase") == "awaiting_round_read"
                or combat.get("phase") == "ended" and record.get("execution_profile") == "common.dual_space.v3")
    if (not readable or gate.get("status") != "awaiting"
            or gate.get("presentation") != "generating"):
        return None
    span = gate.get("settled_event_range")
    if not span or not state.get("narrative_generation_id"):
        return None
    settled = [e for e in state["events"] if span["first_seq"] <= e["seq"] <= span["last_seq"]]
    return {"game_id": s.game_id, "branch_id": s.branch_id, "scope": deepcopy(state["scope"]),
            "combat_id": combat["combat_id"], "round": combat["round"], "event_range": deepcopy(span),
            "generation_id": state["narrative_generation_id"],
            "settled_sha256": hashlib.sha256(json.dumps(settled, sort_keys=True).encode()).hexdigest()}


def matches(host, s, binding):
    return host.session is s and candidate(s) == binding


def _data(binding, event_id):
    return {k: deepcopy(binding[k]) for k in ("combat_id", "round", "event_range", "generation_id")} | {"event_id": event_id}


def commit_result(service, s, binding, drafts, event, *, ready, call_id=None, beat_id=None):
    # Also covers explicit local open/recover callers, which have no worker
    # lease. Nested callers inherit only this same lock-held operation.
    with _locked(service.host, s):
        return _commit_result(service, s, binding, drafts, event, ready=ready,
                              call_id=call_id, beat_id=beat_id)


def _commit_result(service, s, binding, drafts, event, *, ready, call_id=None, beat_id=None):
    """Caller holds Host.lock. Validate before changing either text or gate."""
    host = service.host
    if not matches(host, s, binding):
        return []
    event["event_id"] = event.get("event_id") or ev.new_ulid()
    bridge, _, _ = host._runtime_modules()
    record, pack = host._runtime_pack(s)
    request_id = "runtime-narrative:" + binding["generation_id"]
    executor = host._runtime_executor(s, pack) if record.get('runtime_version') in ('2.1.0', '2.2.0') else bridge
    proposal = executor.narrative(record["state"], pack,
        {"operation": "narrative_ready" if ready else "narrative_failed", "data": _data(binding, event["event_id"])}, request_id)
    return host._runtime_commit_proposal(s, proposal, request_id, "narrative",
        extra_drafts=drafts + [event], beat_id=beat_id)


def recover(service, s):
    binding = candidate(s)
    if binding is None:
        return
    upstream = getattr(service.host, "director_v2", None)
    if upstream is not None and upstream.runtime_task_for(s, binding) is not None:
        # The settled round is waiting for a director decision. Opening the
        # game only restores that work; it never fails the gate or re-rolls.
        return
    current = service.current or {}
    if current.get("runtime_binding") == binding and current.get("session") is s:
        return
    attempts = service.host.model_attempt_status(s, owner="narrator", operation_key="runtime:" + binding["generation_id"])
    delivery = attempts[-1]["delivery"] if attempts else delivery_info("not_sent", "generation_interrupted_before_claim")
    unknown = delivery["state"] == "outcome_unknown"
    event = ev.draft("beat.failed", {"call_id": None, "error_kind": "outcome_unknown" if unknown else "interrupted",
        "detail": ("上次战斗正文调用结果未知，可能已计费；可查原请求。重新生成会另开请求，或只看战斗记录继续。" if unknown else
                   "上次战斗正文生成已中断；可查原请求，明确重新生成，或只看战斗记录继续。"),
        "ui_state": "error", "derived_by": "host", "runtime_round": binding, "delivery": delivery,
        "request_id": "runtime-narrative:" + binding["generation_id"]}, source="narrator")
    return commit_result(service, s, binding, [], event, ready=False)


def start_if_ready(service, s):
    if (getattr(s, "storage_pending", None) is not None or service.host.shutting_down
            or service.host.closing):
        return None
    binding = candidate(s)
    if binding is None or service.host.session is not s:
        return None
    upstream = getattr(service.host, "director_v2", None)
    if upstream is not None and upstream.runtime_task_for(s, binding) is not None:
        return None
    if service.host.model_attempt_status(s, owner="narrator", operation_key="runtime:" + binding["generation_id"]):
        recover(service, s)
        return None
    with service._lock:
        if service.current is not None:
            return None
        call_id, beat_id = s.next_id("call"), s.next_id("b")
        token = CancelToken()
        service.current = {"call_id": call_id, "beat_id": beat_id, "token": token,
            "started_at": time.time(), "thread": None, "session": s, "runtime_binding": binding,
            "branch_id": s.branch_id, "request_id": "runtime-narrative:" + binding["generation_id"],
            "operation_key": "runtime:" + binding["generation_id"]}
        worker = threading.Thread(target=run, args=(service, s, binding, call_id, beat_id, token),
                                  name="narrator-runtime-" + call_id, daemon=True)
        service.current["thread"] = worker
    service.host._push_frame({"frame": "call.status", "call_id": call_id, "status": "running", "elapsed_ms": 0})
    worker.start()
    return call_id


def resume_after_director(service, s, binding):
    """Continue the same settled round's text after a director answer.

    Only prose is regenerated; the combat generation, round-read gate and every
    settled action stay exactly as they were.
    """
    if (service.host.session is not s or service.host.closing or service.host.shutting_down
            or candidate(s) != binding):
        return None
    if any(e.get("type") == "narration.rendered" and (e.get("payload") or {}).get("runtime_round") == binding
           for e in s.effective_view()):
        return None
    with service._lock:
        if service.current is not None:
            return None
        call_id, beat_id = s.next_id("call"), s.next_id("b")
        token = CancelToken()
        service.current = {"call_id": call_id, "beat_id": beat_id, "token": token,
            "started_at": time.time(), "thread": None, "session": s, "runtime_binding": binding,
            "branch_id": s.branch_id, "request_id": "runtime-narrative:" + binding["generation_id"],
            "operation_key": "runtime:" + binding["generation_id"] + ":director-continuation:" + call_id,
            "resume_after_director": True}
        worker = threading.Thread(target=run, args=(service, s, binding, call_id, beat_id, token),
                                  name="narrator-runtime-resume-" + call_id, daemon=True)
        service.current["thread"] = worker
    service.host._push_frame({"frame": "call.status", "call_id": call_id, "status": "running", "elapsed_ms": 0})
    worker.start()
    return call_id


def supplemental_facts(state, pack, public, span):
    """Closed observer projection for completed reactions and survival facts.

    A reaction is a child frame, so it has no root ActionReceipt of its own.
    Neither an accepted offer nor a completed root alone proves its effect.
    Effect facts below come from the actual damage-modification events.
    """
    visible = {p["entity_id"]: p for p in public["participants"]}
    by_id = {e["event_id"]: e for e in state["events"]}
    in_range = lambda e: e is not None and span["first_seq"] <= e["seq"] <= span["last_seq"]
    out, accepted = [], {}
    for response_receipt in state["responses"].values():
        response = response_receipt["response"]
        actor_id = response["responder_id"]
        window = state["windows"][response["window_id"]]
        closed = by_id.get(window.get("closed_event_id"))
        subject = (window.get("trigger") or {}).get("subject_id")
        if response_receipt["status"] != "completed" or actor_id not in visible or not in_range(closed):
            continue
        if subject is not None and subject not in visible:
            continue
        # Declining an offered capability does not publicly reveal what that
        # capability was. Keep declines out; no hidden option list is exported.
        if response["decision"] != "accept":
            continue
        responder = next((r for r in window["responders"] if r["entity_id"] == actor_id), None)
        option = next((o for o in (responder or {}).get("options", []) if o["option_id"] == response["option_id"]), None)
        if option is None:
            continue
        target = option["action_intent"]["target"]
        targets = target.get("entity_ids", [actor_id] if target["type"] == "self" else [])
        if any(t not in visible for t in targets):
            continue
        definition_id = option["definition_id"]
        name = pack.definition(definition_id)["display_name"]
        accepted.setdefault(closed["root_action_id"], {})[definition_id] = name
        payload = {"type": "reaction_accepted", "actor_name": visible[actor_id]["name"],
                   "reaction_name": name, "target_names": [visible[t]["name"] for t in targets],
                   "trigger_subject_name": visible[subject]["name"] if subject in visible else None,
                   "decision": "accept"}
        out.append({"event_id": closed["event_id"], "seq": closed["seq"], "type": "combat.runtime.fact", "payload": payload})
    for event in state["events"]:
        payload = event["payload"]
        if payload["type"] != "damage_modified" or not in_range(event) or payload["target_id"] not in visible:
            continue
        # Only an actually accepted visible reaction explains these values.
        # Hidden resistance tables and unrecognized future modifiers stay out.
        name = accepted.get(event["root_action_id"], {}).get(payload["reason_ability_id"])
        if not name:
            continue
        out.append({"event_id": event["event_id"], "seq": event["seq"], "type": "combat.runtime.fact", "payload": {
            "type": "reaction_damage_changed", "target_name": visible[payload["target_id"]]["name"],
            "reaction_name": name, "damage_before": payload["damage_before"], "damage_after": payload["damage_after"]}})
    for resolution in state.get("damage_resolutions", []):
        replacement = resolution.get("replacement")
        committed = by_id.get(resolution.get("commit_event_id"))
        if not replacement or resolution["target_id"] not in visible or not in_range(committed):
            continue
        # These exact fields already belong to the ordinary public projection.
        # Give its otherwise unsequenced survival fact the actual HP-commit
        # sequence, instead of dropping it or mixing it into another round.
        public_payload = {"type": "zero_hp_replacement", "target_id": resolution["target_id"],
            "received_damage": resolution["effective_damage"], "dc": replacement["dc"],
            "save_total": state["random_facts"][replacement["roll_ref"]]["outcome"]["total"],
            "remaining_hp": resolution["hp_after"], "applied": replacement["applied"]}
        if not any(e["payload"] == public_payload for e in public["mechanical_log"]):
            continue
        if replacement["trait"] == "undead_fortitude":
            public_payload["ability_name"] = "亡者坚韧"
        public_payload["target_name"] = visible[resolution["target_id"]]["name"]
        out.append({"event_id": committed["event_id"], "seq": committed["seq"],
                    "type": "combat.runtime.fact", "payload": public_payload})
    return out


def summarize_public_space(public):
    """Small narrative context, exclusively from the existing observer view.

    No authority lookup or geometry serialization. Coordinates retain their
    observation status; bounds describe a known area, never a walkable route.
    Labels are used only when this public view supplies them.
    """
    known = public.get("knowledge") or {}
    display = public.get("map_display") or {}
    labels = {row["layer_id"]: row.get("label") for row in display.get("layers", [])}
    surfaces = display.get("surface_labels") or {}
    names = {row["entity_id"]: row.get("name") for row in public.get("participants", [])}
    scale = ((known.get("geometry_snapshot") or {}).get("precision") or {}).get("units_per_ft", 1000)
    used_layers = set()

    def position(value):
        if not isinstance(value, dict):
            return None
        layer = value.get("layer_id")
        if layer is not None:
            used_layers.add(layer)
        result = {"x_ft": value["x_u"] / scale, "y_ft": value["y_u"] / scale,
                  "height_ft": value["z_u"] / scale, "layer_id": layer}
        if labels.get(layer):
            result["layer_label"] = labels[layer]
        surface = value.get("surface_id")
        if surfaces.get(surface):
            result["support_label"] = surfaces[surface]
        return result

    def area(value):
        result = {"shape": value["shape"]}
        for field in ("center", "origin", "start", "end"):
            if field in value:
                result[field] = position(value[field])
        for field in ("radius_u", "length_u", "width_u", "edge_u", "z_min_u", "z_max_u"):
            if field in value:
                result[field.removesuffix("_u") + "_ft"] = value[field] / scale
        for field in ("direction_mdeg", "angle_mdeg"):
            if field in value:
                result[field.removesuffix("_mdeg") + "_degrees"] = value[field] / 1000
        if value.get("layer_id") is not None:
            result["layer_id"] = value["layer_id"]
            used_layers.add(value["layer_id"])
        if value.get("vertices"):
            vertices = value["vertices"]
            result["bounds_ft"] = {"x_min": min(p["x_u"] for p in vertices) / scale,
                                   "x_max": max(p["x_u"] for p in vertices) / scale,
                                   "y_min": min(p["y_u"] for p in vertices) / scale,
                                   "y_max": max(p["y_u"] for p in vertices) / scale}
            result["bounds_only"] = True
        return result

    observations = []
    for row in known.get("entity_observations", []):
        item = {"entity_id": row["entity_id"], "visibility": row["visibility"],
                "position": position(row["last_known_position"])}
        if names.get(row["entity_id"]):
            item["name"] = names[row["entity_id"]]
        observations.append(item)
    regions = []
    for row in known.get("region_observations", []):
        state = row["last_known_state"]
        regions.append({"region_id": row["region_id"], "visibility": row["visibility"], "area": area(state["area"]),
                        "blocks_floor": state["blocks_floor"], "movement_cost_multiplier": {
                            "numerator": state["terrain_cost_numerator"], "denominator": state["terrain_cost_denominator"]}})
    objects = [{"object_id": row["object_id"], "visibility": row["visibility"],
                "position": position(row["last_known_state"]["position"]),
                "movable": row["last_known_state"]["movable"], "destructible": row["last_known_state"]["destructible"]}
               for row in known.get("object_observations", [])]
    doors = [{"door_id": row["door_id"], "visibility": row["visibility"], "state": row["last_known_state"]["state"]}
             for row in known.get("door_observations", [])]
    lights = [{"light_id": row["light_id"], "visibility": row["visibility"], "active": row["last_known_state"]["active"],
               "position": position(row["last_known_state"]["position"])} for row in known.get("light_observations", [])]
    return {"format": "narrative_space/1", "observer_id": public.get("observer_id", known.get("observer_id")),
            "knowledge_revision": known.get("revision"), "map_title": display.get("title"),
            "ambient_light": known.get("ambient_light_snapshot"),
            "layers": [{"layer_id": layer, "label": labels.get(layer)} for layer in sorted(used_layers)],
            "entities": observations, "regions": regions, "objects": objects, "doors": doors, "lights": lights,
            "geometry_omitted": True}


def _regeneration_packet(service, s, binding, call_id):
    """Reuse an attempt's frozen materials for the same settled round.

    A director continuation deliberately consumes the new answered guidance;
    ordinary text retries keep their original guidance and presentation.
    """
    if (service.current or {}).get("resume_after_director"):
        return None
    for event in reversed(s.effective_view()):
        if event.get("type") != "model.call_recorded":
            continue
        record = event.get("payload") or {}
        if record.get("purpose") != "beat":
            continue
        old = record.get("input_packet") or {}
        previous = old.get("runtime_round")
        if not isinstance(previous, dict) or old.get("branch_id") != s.branch_id:
            continue
        if any(previous.get(key) != binding.get(key)
               for key in ("game_id", "branch_id", "scope", "combat_id", "round", "event_range")):
            continue
        packet = deepcopy(old)
        if getattr(service.host, "sidequest", None) is not None:
            packet = service.host.sidequest.rehydrate_packet(s, packet)
        from . import narrative_style
        packet['style_replay'] = narrative_style.restore_historical(service.host, s, record, packet)
        packet.update(call_id=call_id, runtime_round=deepcopy(binding),
                      idempotency_key=f"{s.game_id}:{s.branch_id}:runtime:{binding['generation_id']}")
        return packet
    return None


def build_packet(service, s, binding, call_id, beat_id):
    """Reuse context/memory collection, replace every legacy combat fact."""
    host = service.host
    trigger = {"event_id": None, "beat_id": beat_id, "request_id": binding["generation_id"],
               "payload": {"text": "叙述本轮已结算的战斗事实", "kind": "runtime_round"}}
    packet = service.packets.build(s, trigger, call_id)
    record, pack = host._runtime_pack(s)
    state, public = record["state"], host._runtime_view(s)
    from .runtime_bindings import selected
    runtime_binding = selected(s, pack) if record.get("execution_profile") in ("common.dual_space.v1", "common.dual_space.v2", "common.dual_space.v3") else host._runtime_modules()[0].resolve_runtime_state(state, pack)
    common = runtime_binding.descriptor["execution_profile"] in ("common.dual_space.v1", "common.dual_space.v2", "common.dual_space.v3")
    public_space = runtime_binding.bridge.narrative_space(public) if common else summarize_public_space(public)
    visible = {p["entity_id"]: p for p in public["participants"]}
    original_party = {p["name"]: p for p in packet["state_slice"]["party"]}
    party = []
    for participant in visible.values():
        if participant["name"] not in original_party:
            continue
        item = deepcopy(original_party[participant["name"]])
        item.update(hp=participant["hp"], max=participant["max_hp"], conditions=participant["conditions"],
                    down=participant["down"], dead=state["actors"][participant["entity_id"]]["body"]["death"]["dead"])
        party.append(item)
    packet["state_slice"].update(party=party, potential_foes=[], cast_present=[], combat={
        "active": public["phase"] != "ended", "runtime": True, "combat_id": binding["combat_id"], "round": binding["round"],
        "phase": public["phase"], "participants": deepcopy(public["participants"]),
        "observer_id": public["observer_id"], "knowledge": public_space})
    span = binding["event_range"]
    pending = [{"event_id": e["public_id"], "seq": e["seq"], "type": "combat.runtime.fact", "payload": deepcopy(e["payload"])}
               for e in public["mechanical_log"] if "seq" in e and span["first_seq"] <= e["seq"] <= span["last_seq"]]
    pending.extend(runtime_binding.bridge.supplemental_facts(state, pack, public, span)
                   if common else supplemental_facts(state, pack, public, span))
    # Actions and their public names are distinct from mechanical success. A
    # completed attack can miss; never convert outcome=succeeded into a hit.
    for receipt in state["receipts"].values():
        intent, rspan = receipt["intent"], receipt["event_range"]
        actor_id, targets = intent["actor_id"], (intent.get("target") or {}).get("entity_ids", [])
        if (receipt["status"] != "completed" or actor_id not in visible or any(t not in visible for t in targets)
                or not span["first_seq"] <= rspan["last_seq"] <= span["last_seq"]):
            continue
        fact = {"type": "completed_action", "actor_id": actor_id, "actor_name": visible[actor_id]["name"],
                "action_name": pack.definition(intent["definition_id"])["display_name"],
                "target_names": [visible[t]["name"] for t in targets],
                "completion": (receipt.get("outcome") or {}).get("status")}
        pending.append({"event_id": (receipt.get("outcome") or {}).get("final_event_id"),
                        "seq": rspan["last_seq"], "type": "combat.runtime.fact", "payload": fact})
        # The established companion attack contract makes the real cup result
        # available to this round narrator. Other private random rolls stay out.
        if visible[actor_id]["controller"] in ("player", "autonomous_player"):
            for ref in receipt["roll_refs"]:
                if ref["method"] != "jiaobei" or ref["action_id"] != receipt["action_id"]:
                    continue
                roll = state["random_facts"][ref["roll_ref"]]
                pending.append({"event_id": roll["event_id"], "seq": rspan["last_seq"], "type": "jiaobei.cast",
                    "payload": {"actor_name": visible[actor_id]["name"], "result": deepcopy(roll["outcome"])}})
    materials = {"facts": [], "communications": []}
    if record.get("execution_profile") == "common.dual_space.v3":
        from .combat_narrative_materials import build_materials
        materials = build_materials(s, record, pack, public, binding)
        pending.extend(deepcopy(materials["facts"]))
    pending.sort(key=lambda e: e["seq"])
    for row in pending:
        row["seq_domain"] = "combat_runtime"
    # Host speech events have their own sequence domain. Keep their actual
    # words in the original permitted fact pool without pretending that Host
    # and combat sequence numbers share one timeline.
    for row in materials["communications"]:
        pending.append({"event_id": row["event_id"], "seq": row["seq"], "seq_domain": "host",
                        "type": "combat.runtime.fact", "payload": {
                            "type": "combat_communication", "source_type": row["type"],
                            **{key: deepcopy(value) for key, value in row.items()
                               if key not in ("event_id", "seq", "type")}}})
    packet.update(runtime_round=deepcopy(binding), pending_engine_results=pending,
                  register={"occasion": "combat", "length": "short", "mood_hint": None, "decided_by": "engine"},
                  idempotency_key=f"{s.game_id}:{s.branch_id}:runtime:{binding['generation_id']}",
                  input={"kind": "runtime_round", "text": trigger["payload"]["text"], "event_id": None})
    packet["rules"].update(check_proposal_cap_remaining=0, runtime_render_only=True)
    # 公开投影之后重建精确 retrieved：只用公开参与者名字 / 地点 / 最近公开拍，
    # 不把正常 build 里 social cast / potential foes 的名字带进 runtime 检索。
    from . import memory as mem
    public_names = [p["name"] for p in public["participants"] if p.get("name")]
    packet["retrieved"] = service.packets.retrieved(
        s.effective_view(), recent_beat_ids={b["beat_id"] for b in packet["recent_beats"]},
        cast_names=public_names, location_id=packet["state_slice"]["presence"]["location_id"],
        engine_names=public_names, input_text=(packet.get("input") or {}).get("text") or "",
        pages=mem.active_pages(s))
    if common:
        # The generic packet's individual retrieval pools were built before
        # the observer projection. Rebuild from this public packet, never merge
        # those old combat/entity-derived candidates back into the wire.
        packet.pop("memory_by_character", None)
    from .memory_knowledge import project_packet
    project_packet(service.host, s, packet)
    upstream = getattr(service.host, "director_v2", None)
    if upstream is not None:
        packet = upstream.decorate_packet(packet, s, {"event_id": None, "beat_id": beat_id})
    from . import narrative_style
    # The runtime binding is known only after public projection above. Freeze
    # against its actual guidance, rather than the generic builder's context.
    applied = host.prompt_toolbox.get_applied_config(s)
    narrative_style.freeze(packet, host.rule('narrative_style'), host.style_presets, applied=applied)
    return narrative_style.bind_guidance(packet)


def validate(raw, packet):
    from .narrator import InvalidOutput, Validator, parse_output
    parsed = parse_output(raw)
    request = parsed.get("director_request")
    suspended = isinstance(request, dict) and request.get("timing") == "before_current"
    for name in ("check_proposals", "time_skip_proposal", "encounter_proposal", "options", "new_facts",
                 "sidequest_signal", "sidequest_trigger"):
        if parsed.get(name):
            raise InvalidOutput("已结算轮次不接收 " + name)
    suggestions = parsed.get("action_suggestions") or {}
    if not isinstance(suggestions, dict) or any(suggestions.values()):
        raise InvalidOutput("已结算轮次不接收新行动建议")
    if any(e.get("mechanical") for e in parsed.get("env_changes") or [] if isinstance(e, dict)):
        raise InvalidOutput("已结算轮次不接收机械环境变更")
    if not suspended and (parsed.get("stop") or {}).get("reason") != "none":
        raise InvalidOutput("已结算轮次停在阅读，stop.reason 应为 none")
    validator = Validator(packet)
    clean = validator.run(parsed)
    if clean.get("suspended"):
        clean["runtime_suspended"] = True
        return clean, validator.report
    clean["stop"] = {"reason": "none", "detail": "本轮已结算，等你阅读后继续", "awaiting": "ada"}
    return clean, validator.report


def settle_abort(service, s, binding, call_id, beat_id, error, drafts=()):
    """取消 / 上下文失效时，若原 runtime binding 仍有效，用既有失败协议收口阅读门；
    binding 已换新 generation / 新局时什么都不做，避免污染新门。
    `drafts` 交回已经发生的模型调用录制：正文模型返回后的失效出口必须带上它，
    不能用空 draft 把已发生调用从审计里丢掉。"""
    host = service.host
    with _locked(host, s):
        if not matches(host, s, binding):
            return []
        return commit_result(service, s, binding, list(drafts), failure(call_id, binding, error),
                             ready=False, call_id=call_id, beat_id=beat_id)


def run(service, s, binding, call_id, beat_id, token):
    from .narrator import InvalidOutput, REPAIR_HINT, rendered_sha256, sha256_text
    host, started = service.host, time.time()
    drafts, out_events = [], []
    status, error, packet, plan, retrieval = "failed", None, None, None, None
    source_binding = None
    attempts, previous_claim, retry_reason = [], None, None
    clean = report = None
    suspended_request = None
    runtime_task_id = None
    director_trigger = {"event_id": None, "beat_id": beat_id}
    try:
        with _locked(host, s):
            if not matches(host, s, binding):
                status = "dropped"
                return
            upstream = getattr(host, "director_v2", None)
            if upstream is not None and not (service.current or {}).get("resume_after_director"):
                direction = upstream.prepare_input(s, director_trigger, runtime_binding=binding)
                if direction.get("action") != "proceed":
                    # The same settled generation waits without sending an
                    # actor request. Release its slot before the usual waiter.
                    runtime_task_id = direction.get("director_task_id")
                    status = "suspended"
                    return
            adapter = service.current_adapter()
            service.prompts.load_party(host.party_dir())
            packet = _regeneration_packet(service, s, binding, call_id)
            from . import memory_retrieval
            if packet is None:
                packet = build_packet(service, s, binding, call_id, beat_id)
                plan = memory_retrieval.prepare(host, s, packet, runtime=True)
            # Frozen retries have no retrieval work, but still retain the same
            # existing source-event binding check across the model call.
            source_binding = plan if plan is not None else {
                "game_id": s.game_id, "branch_id": s.branch_id,
                "signature": memory_retrieval.context_signature(s)}
        qres = memory_retrieval.query(plan, token) if plan is not None else None
        with _locked(host, s):
            if token.cancelled:
                status, error = "cancelled", {"kind": "cancelled",
                                              "detail": "本轮记忆检索已取消；可重试这一轮，或只看战斗记录继续。"}
                service._claim_settlement(call_id, token)
                error = service._cancel_record(drafts, call_id, {}, packet)
                out_events = settle_abort(service, s, binding, call_id, beat_id, error, drafts=drafts)
                return
            if not matches(host, s, binding):
                status = "dropped"
                return
            outcome = (memory_retrieval.finalize(host, s, packet, plan, qres) if plan is not None
                       else {"ok": True, "reused_input_packet": True, "query_state": "reused_input_packet",
                             "items": len(packet.get("retrieved") or [])})
            if not outcome.get("ok"):
                status = "cancelled" if outcome.get("reason") == "cancelled" else "dropped"
                error = {"kind": outcome.get("reason") or "context_changed",
                         "detail": "记忆检索上下文已失效，本轮不写；可重试这一轮，或只看战斗记录继续。"}
                if status == "cancelled":
                    service._claim_settlement(call_id, token)
                    error = service._cancel_record(drafts, call_id, {}, packet)
                out_events = settle_abort(service, s, binding, call_id, beat_id, error, drafts=drafts)
                return
            retrieval = outcome
            system, user, blocks = service.prompts.render(packet, model=getattr(adapter, "model", None))
        from . import narrative_style
        if not packet.get('_historical_prompt'):
            supplement = narrative_style.runtime_supplement(
                (Path(service.prompts.dir) / "runtime_round.md").read_text(encoding="utf-8").strip(), packet)
            from .prompt_snapshots import section_metadata
            supplement_start = len(system) + 2
            system += "\n\n" + supplement
            blocks["runtime_round"] = sha256_text(supplement)
            blocks.setdefault('sections', []).append(section_metadata('战斗轮末叙事', '本轮已结算战斗的叙事承接规则',
                origin={'kind': 'prompt_file', 'path': str(Path(service.prompts.dir) / 'runtime_round.md')},
                assembly='narrative_style.runtime_supplement', message_index=0,
                start=supplement_start, end=len(system), character_count=len(supplement)))
        user_now, attempt = user, 0
        repair_left, transport_left = service.repair_retries, service.transport_retries
        backoff = config.MODEL_RETRY_BACKOFF_S
        clean = report = None
        while True:
            if not service._claim_attempt(call_id, token, attempt + 1):
                status = "cancelled"
                error = service._cancel_record(drafts, call_id, {}, packet)
                break
            attempt += 1
            request = ModelRequest(provider=adapter.provider, model=getattr(adapter, "model", None) or "",
                system=system, user=user_now, idempotency_key=packet["idempotency_key"], attempt=attempt,
                cancel_token=token, key_ref=getattr(adapter, "key_ref", None),
                system_stable_len=blocks.get("stable_prefix_chars"))
            prepare_request(adapter, request)
            from .sidequest_service import redact_sidequest_packet
            safe_packet = redact_sidequest_packet(packet)
            claim = service._reserve_model_call(s, call_id, token, request, packet,
                {"call_id": call_id, "input_packet": safe_packet, "prompt_rendered_sha256": rendered_sha256(system, user_now),
                 "prompt_blocks": blocks},
                previous_claim, retry_reason)
            result = service._adapter_call(adapter, request,
                on_progress=lambda ms: host._push_frame({"frame": "call.status", "call_id": call_id,
                                                        "status": "running", "elapsed_ms": ms}))
            rec = {"call_id": call_id, "purpose": "beat", "provider": adapter.provider,
                "model": result.model or getattr(adapter, "model", None) or "", "attempt": attempt,
                "idempotency_key": packet["idempotency_key"], "input_packet": safe_packet,
                "prompt_rendered_sha256": rendered_sha256(system, user_now), "prompt_blocks": blocks,
                "raw_output": result.raw_text, "status": result.status, "parsed_ok": False, "validation": None,
                "usage": result.usage, "latency_ms": result.latency_ms, "provider_request_id": result.provider_request_id,
                "error": result.error, "narrator_contract": packet.get("narrator_contract") or config.NARRATOR_CONTRACT,
                "delivery": delivery_of(result), "provider_status": result.status,
                "provider_error": deepcopy(result.error), "provider_meta": deepcopy(result.provider_meta)}
            if retrieval is not None:
                rec["retrieval"] = retrieval
            status, error = result.status, result.error
            if token.cancelled:
                status, error = "cancelled", {"kind": "cancelled", "detail": "本轮正文生成已取消，可以重试。"}
                rec.update(status=status, error=error)
            elif status == "ok":
                try:
                    clean, report = validate(result.raw_text, packet)
                    rec.update(parsed_ok=True, validation=report)
                    if clean.get("suspended"):
                        status = "suspended"
                        error = None
                        rec["suspended"] = {"director_request": deepcopy(clean.get("director_request")),
                                            "runtime_round": deepcopy(binding)}
                except InvalidOutput as exc:
                    status, error = "invalid_output", {"kind": "invalid_output", "detail": str(exc)}
                    rec.update(status=status, error=error, validation={"passed": False, "errors": [str(exc)]})
            drafts.append(ev.draft("model.call_recorded", rec, source="narrator", call_id=call_id))
            item = {"claim": claim, "result": result, "index": len(drafts) - 1}
            attempts.append(item)
            if status == "invalid_output" and repair_left > 0:
                service._store_model_call(s, item, drafts)
                previous_claim, retry_reason = claim, "repair"
                repair_left -= 1
                user_now = user + "\n\n" + REPAIR_HINT.format(exc=error["detail"])
                continue
            if status == "failed" and can_retry(result) and transport_left > 0:
                service._store_model_call(s, item, drafts)
                previous_claim, retry_reason = claim, "transport_retry"
                transport_left -= 1
                if not token.wait(backoff):
                    backoff *= 2
                    continue
            if status == "failed" and delivery_of(result)["state"] == "outcome_unknown":
                error = {"kind": "outcome_unknown", "detail": "本轮模型结果未知，可能已计费。可查原请求；重新生成会另开请求。"}
            break
        with _locked(host, s):
            cancelled = service._claim_settlement(call_id, token)
            if cancelled:
                status, error = "cancelled", {"kind": "cancelled", "detail": "本轮正文生成已取消，可以重试。"}
                for draft in drafts:
                    if draft.get("type") == "model.call_recorded":
                        rec = draft["payload"]
                        if not rec.get("model_attempt_id"):
                            rec.setdefault("provider_status", rec.get("status"))
                            rec.setdefault("provider_error", deepcopy(rec.get("error")))
                            rec.update(status="cancelled", error=error)
            if not matches(host, s, binding):
                for item in attempts:
                    if not item.get("stored"):
                        drafts[item["index"]]["payload"]["delivery_status"] = "context_changed"
                    service._store_model_call(s, item, drafts)
                status = "dropped"
            elif not memory_retrieval.binding_valid(host, s, source_binding):
                # 正文模型已经实际执行；保留调用录制，只把仍有效的 generating 门
                # 沿既有失败协议收口，避免 _finish 自动重开同一 generation。
                status, error = "dropped", {"kind": "context_changed",
                    "detail": "记忆检索上下文在正文生成期间失效，本轮不写；可重试这一轮，或只看战斗记录继续。"}
                for item in attempts:
                    if not item.get("stored"):
                        drafts[item["index"]]["payload"]["delivery_status"] = "context_changed"
                    service._store_model_call(s, item, drafts)
                out_events = settle_abort(service, s, binding, call_id, beat_id, error, drafts=drafts)
            elif status == "suspended":
                # Only the text is suspended. Combat generation, the round-read
                # gate and every settled result stay exactly where they are.
                for item in attempts:
                    service._store_model_call(s, item, drafts)
                request_draft = service._director_request_draft(
                    s, packet, clean.get("director_request"),
                    {"event_id": None, "beat_id": beat_id}, call_id, None)
                if request_draft is not None:
                    suspended_request = deepcopy(request_draft["payload"])
                suspend_drafts = list(drafts) + ([request_draft] if request_draft else [])
                out_events = host._commit(s, suspend_drafts,
                    request_id="runtime-narrative:" + binding["generation_id"] + ":suspended",
                    state_changed=False, beat_id=beat_id, snapshot=False)
                service._mark_model_calls(s, attempts, out_events)
            elif status == "ok":
                for item in attempts:
                    service._store_model_call(s, item, drafts)
                # This function emits prose/NPC/nonmechanical descriptions only:
                # validation above disallows every old-engine proposal.
                render_drafts = service._narration_drafts(s, packet, clean, report, call_id,
                    {"event_id": None, "beat_id": beat_id}, director_request=clean.get("director_request"))
                rendered = render_drafts[0]
                rendered["payload"]["runtime_round"] = deepcopy(binding)
                side_text = [d for d in render_drafts[1:] if d["type"] in ("npc.line", "env.changed")]
                # Lifecycle events (saved actor request, probe follow-up) are not
                # filtered out of the runtime commit path.
                lifecycle = [d for d in render_drafts[1:]
                             if d["type"] in ("director.request_saved",)]
                out_events = commit_result(service, s, binding, drafts + side_text + lifecycle, rendered,
                                           ready=True, call_id=call_id, beat_id=beat_id)
                upstream = getattr(host, "director_v2", None)
                if upstream is not None and out_events:
                    narration = next((e for e in out_events
                                      if e.get("type") == "narration.rendered"), None)
                    if narration is not None:
                        try:
                            upstream.note_formal_beat(s, {"event_id": None, "beat_id": beat_id},
                                                      packet, narration, runtime_binding=binding)
                        except Exception:
                            service.log.warning("runtime probe scheduling failed", exc_info=True)
            else:
                for item in attempts:
                    service._store_model_call(s, item, drafts)
                error = error or {"kind": status, "detail": "本轮正文未生成，可重试或只看记录。"}
                out_events = commit_result(service, s, binding, drafts, failure(call_id, binding, error),
                                           ready=False, call_id=call_id, beat_id=beat_id)
            if out_events:
                service._mark_model_calls(s, attempts, out_events)
    except Exception as exc:
        if getattr(exc, "code", None) in ("SAVE_PENDING", "MODEL_ATTEMPT_SAVE_PENDING", "MODEL_AUDIT_PENDING"):
            status, error = "save_pending", {"kind": "save_pending", "detail": str(exc)}
            return
        status, error = ("cancelled", {"kind": "cancelled", "detail": "调用前已取消或上下文变化"}) if getattr(exc, "code", None) == "MODEL_CALL_CANCELLED" else (
            "failed", {"kind": "internal", "detail": f"{type(exc).__name__}: {exc}"})
        service.log.exception("runtime narrator call %s failed", call_id)
        with _locked(host, s):
            for item in attempts:
                service._store_model_call(s, item, drafts)
            if matches(host, s, binding):
                out_events = commit_result(service, s, binding, drafts, failure(call_id, binding, error),
                                           ready=False, call_id=call_id, beat_id=beat_id)
                service._mark_model_calls(s, attempts, out_events)
    finally:
        host._push_frame({"frame": "call.status", "call_id": call_id,
            "status": "done" if status == "ok" else "suspended" if status == "suspended"
            else "cancelled" if status == "cancelled" else "failed",
            "elapsed_ms": int((time.time() - started) * 1000), "error": error})
        upstream = getattr(host, "director_v2", None)
        if status == "suspended" and upstream is not None and isinstance(suspended_request, dict):
            try:
                runtime_task_id = upstream.on_runtime_suspended(
                    service, s, binding, {"event_id": None, "beat_id": beat_id},
                    suspended_request, launch=False)
            except Exception:
                service.log.exception("runtime director suspension handoff failed")
        service._finish(call_id, status, error, out_events)
        if runtime_task_id is not None:
            try:
                upstream.launch_runtime_task(service, s, binding,
                                             {"event_id": None, "beat_id": beat_id}, runtime_task_id)
            except Exception:
                service.log.exception("runtime director task launch failed")


def failure(call_id, binding, error):
    return ev.draft("beat.failed", {"call_id": call_id, "error_kind": error.get("kind"),
        "detail": error.get("detail"), "ui_state": "error", "derived_by": "host", "runtime_round": deepcopy(binding),
        "request_id": "runtime-narrative:" + binding["generation_id"],
        "delivery": error.get("delivery") or (delivery_info("outcome_unknown", "runtime_result_unconfirmed")
                                               if error.get("kind") == "outcome_unknown" else None)},
        source="narrator", call_id=call_id)
