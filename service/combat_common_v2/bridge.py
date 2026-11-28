"""Stable Host-facing bridge. It creates proposals; Host alone saves them."""
from copy import deepcopy
from pathlib import Path

from service.combat_rules.validator import fingerprint
from service.combat_runtime.common import RuntimeRule
from service.combat_runtime import bridge as old_bridge
from . import RUNTIME_VERSION, EXECUTION_PROFILE, DTO_CONTRACT, ABSTRACT_PROFILE, MAP_PROFILE
from .contracts import need, exact, closed, uint, make, document, identity
from .installation import build_installation, load_installation, verified, HERE
from . import actors, space, engine, lifecycle, projection
from .integrity import validate_state, validate_proposal
from .validation_scope import entry as _validation_entry


def installation(saved_pin=None, *, directory=None, legacy_directory=None, base_directory=None):
    need(saved_pin is not None, 'CONTENT_SELECTION_REQUIRED', 'Select an installed common profile before starting a game')
    need(type(saved_pin) is str and saved_pin.startswith("sha256:") and len(saved_pin) == 71, "CONTENT_PIN", "Full common content pin required")
    path = Path(directory) if directory is not None else HERE / "data/packs" / RUNTIME_VERSION / saved_pin[7:]
    need(path.is_dir(), "RUNTIME_PROFILE_UNAVAILABLE", "Saved common installation is not available; no latest-version fallback")
    return load_installation(path, expected_content_fingerprint=saved_pin,
        legacy_directory=legacy_directory, base_directory=base_directory)


def record(host_state):
    value = host_state.get("combat_runtime")
    return value if type(value) is dict else None


def require_record(host_state, *, pack=None):
    value = record(host_state)
    need(value is not None, "NO_RUNTIME_COMBAT", "No common runtime record")
    closed(value, {"format_version", "runtime_version", "execution_profile", "dto_contract", "content_pin", "spatial_profile", "begin_request_id", "combat_id", "created_at", "state", "resource_ledger", "request_bindings"}, "COMMON_RECORD")
    need(value["format_version"] == value["runtime_version"] == RUNTIME_VERSION and value["execution_profile"] == EXECUTION_PROFILE
         and value["dto_contract"] == DTO_CONTRACT and value["spatial_profile"] == value["state"]["spatial"]["profile_id"], "RUNTIME_VERSION_MISMATCH", "Saved common identity/profile differs")
    selected = verified(pack) if pack is not None else installation(value["content_pin"])
    need(selected.pin["content_fingerprint"] == value["content_pin"] and value["combat_id"] == value["state"]["combat"]["combat_id"], "RUNTIME_CONTENT_MISMATCH", "Saved content/combat identity differs")
    validate_state(value["state"], selected)
    closed(value["resource_ledger"], {"party", "import", "written_back"}, "COMMON_RECORD")
    original = value["state"]["initial_resource_import"]
    need(exact(value["resource_ledger"]["party"], original["links"]) and exact(value["resource_ledger"]["import"], original["report"])
         and type(value["request_bindings"]) is dict and type(value["created_at"]) is str and len(value["created_at"]) <= 100
         and value["combat_id"] == identity("common.combat", [value["state"]["scope"], value["begin_request_id"]]), "COMMON_RECORD", "Outer record must retain its actual source/resource/combat identity")
    return value


def runtime_state(host_state): return require_record(host_state)["state"]
def active(host_state):
    value = record(host_state)
    return bool(value is not None and value.get("state", {}).get("combat", {}).get("phase") != "ended")


def observer(host_state, requested=None, *, pack=None):
    value = require_record(host_state, pack=pack)["state"]
    if requested is not None:
        need(requested in value["actors"], "OBSERVER_UNKNOWN", "Unknown observer")
        return requested
    return next(p["entity_id"] for p in value["combat"]["participants"] if p["controller"] == "player")


def provider(host): return old_bridge.provider(host)


def _resource_inputs(party, links):
    result = {}
    for name in links.values():
        unit = party[name]
        value = {k: deepcopy(unit[k]) for k in ("slots", "slots_max", "bardic", "reaction_used") if k in unit}
        for k in ("slots", "slots_max"):
            if k in value:
                need(type(value[k]) is dict and all(type(key) is str and key.isdigit() and 1 <= int(key) <= 9 and uint(n) for key, n in value[k].items()), "PARTY_RESOURCE", "Exact explicit slot resources required")
        if "reaction_used" in value: need(type(value["reaction_used"]) is bool, "PARTY_RESOURCE", "Reaction-use flag must be boolean")
        if "bardic" in value:
            need(type(value["bardic"]) is dict and all(type(n) is not bool for key, n in value["bardic"].items() if key in ("left", "max")), "PARTY_RESOURCE", "Exact bardic counters required")
        result[name] = value
    return result


def begin(host_state, *, request_id, game_id, branch_id, scene_id, provider, enemies=None, positions=None, include_party=None,
          equipment=None, scenario_id=None, spatial_profile=None, abstract_setup=None, selection=None, pack=None):
    need(record(host_state) is None, "RUNTIME_UPGRADE_REQUIRED", "Existing runtime is preserved; second battle/migration needs its explicit lifecycle")
    if selection is not None:
        closed(selection, {"runtime_version", "execution_profile", "content_pin", "spatial_profile"}, "COMMON_SELECTION")
        need(selection["runtime_version"] == RUNTIME_VERSION and selection["execution_profile"] == EXECUTION_PROFILE, "RUNTIME_VERSION_MISMATCH", "Explicit common selection required")
        pack = pack or installation(selection["content_pin"])
        need(pack.pin["content_fingerprint"] == selection["content_pin"], "CONTENT_PIN", "Selected common content differs")
        need(spatial_profile in (None, selection["spatial_profile"]), "SPATIAL_PROFILE_MISMATCH", "Conflicting spatial selections")
        spatial_profile = selection["spatial_profile"]
    need(pack is not None and spatial_profile in (MAP_PROFILE, ABSTRACT_PROFILE), "COMMON_SELECTION", "Trusted new-game selection and physical installation required")
    verified(pack, physical=True)
    party = deepcopy(host_state.get("party") or {})
    chosen = list(include_party) if include_party is not None else list(party)
    need(chosen and len(chosen) == len(set(chosen)) and set(chosen) <= set(party), "PARTY_PROFILE", "Choose actual saved party profiles")
    need(enemies is not None and type(enemies) is list and bool(enemies), "COMMON_ENCOUNTER_SOURCE_REQUIRED", "An explicit sourced encounter is required")
    scope = {"game_id": game_id, "branch_id": branch_id, "scene_id": scene_id}
    cid = identity("common.combat", [scope, request_id])
    actual, controls, links, pos = {}, {}, {}, {}
    for name in chosen:
        unit = party[name]
        if equipment and name in equipment: unit["equipment"] = deepcopy(equipment[name])
        actor = actors.pc(name, unit, pack, scope, cid)
        aid = actor["source"]["profile"]["actor_id"]
        need(aid not in actual, "PARTY_PROFILE", "Actor identity is duplicated")
        actual[aid], links[aid] = actor, name
        controls[aid] = {"controller": "player" if name == "Ada" else "autonomous_player", "faction_id": "party"}
        if positions is not None:
            value = positions.get(name, positions.get(aid))
            need(type(value) is dict, "COMMON_MAP_SOURCE_REQUIRED", "Map actor needs a complete source position")
            pos[aid] = deepcopy(value)
    for index, foe in enumerate(enemies):
        need(type(foe) is dict and set(foe) <= {"actor_id", "statblock", "name", "position"}, "COMMON_ENCOUNTER_SOURCE_REQUIRED", "Closed source enemy choice required")
        need(foe.get('statblock') in ('/僵尸', '/食尸鬼'), 'MISSING_RESOLVER', 'Only actually bound source zombie/ghoul entries are installed')
        aid = foe.get("actor_id") or identity("common.foe", [cid, index])
        need(aid not in actual, "COMMON_ENCOUNTER_SOURCE_REQUIRED", "Enemy identity is duplicated")
        key = 'stormwreck_zombie_2014' if foe['statblock'] == '/僵尸' else 'stormwreck_ghoul'
        actual[aid] = actors.creature(aid, key, pack, scope, cid)
        controls[aid] = {"controller": "hostile_ai", "faction_id": "foes"}
        if positions is not None:
            value = foe.get("position") or positions.get(aid)
            need(type(value) is dict, "COMMON_MAP_SOURCE_REQUIRED", "Map enemy needs a complete source position")
            pos[aid] = deepcopy(value)
    imported_party = _resource_inputs(party, links)
    imported = old_bridge.import_resources(actual, imported_party, links, pack)
    spatial = space.create(spatial_profile, scope, pack, actual, controls, positions=pos if spatial_profile == MAP_PROFILE else None,
                           abstract_setup=abstract_setup, scenario_id=scenario_id)
    state = lifecycle.new_state(pack, spatial, actual, controls, provider, combat_id=cid, request_id=request_id,
        initial_resource_import={"party": imported_party, "links": links, "report": imported})
    return {"state": state, "content_pin": pack.pin["content_fingerprint"], "combat_id": cid, "runtime_version": RUNTIME_VERSION,
            "execution_profile": EXECUTION_PROFILE, "spatial_profile": spatial_profile, "begin_request_id": request_id,
            "party_links": links, "resource_import": imported, "participants": deepcopy(state["combat"]["participants"])}


def make_record(built):
    return {"format_version": RUNTIME_VERSION, "runtime_version": RUNTIME_VERSION, "execution_profile": EXECUTION_PROFILE,
            "dto_contract": DTO_CONTRACT, "content_pin": built["content_pin"], "spatial_profile": built["spatial_profile"],
            "begin_request_id": built["begin_request_id"], "combat_id": built["combat_id"], "created_at": old_bridge._now(),
            "state": deepcopy(built["state"]), "resource_ledger": {"party": deepcopy(built["party_links"]), "import": deepcopy(built["resource_import"]), "written_back": None},
            "request_bindings": {}}


def preview(state, pack, command, request_id, *, authority="player"):
    validate_state(state, pack)
    intent = engine.make_intent(state, pack, command, request_id)
    return engine.preview(state, intent, pack, authority=authority)


def preview_with_feedback(state, pack, command, request_id, observer_id, *, unresolved=False, authority="player"):
    need(not unresolved, "NEEDS_CHOICE", "No implicit map support selection in this profile")
    result = preview(state, pack, command, request_id, authority=authority)
    return result, {"profile": EXECUTION_PROFILE, "legal": result["legal"], "reasons": []}


def _cached(state, command, request_id, kind, pack, *, engine_entry=False):
    validate_state(state, pack)
    row = state["command_records"].get(request_id)
    # submit/respond each admit the actual physical closure before execution.
    # Replay and lifecycle controls have no later engine gate, so check here.
    if row is not None or not engine_entry: verified(pack, physical=True)
    if row is None: return None
    need(row["kind"] == kind and row["fingerprint"] == fingerprint(command), "REQUEST_REUSE", "Same request changed command")
    receipt = state["receipts"].get(row["action_id"])
    return {"state": deepcopy(state), "events": [], "receipt": deepcopy(receipt), "transaction": None, "replayed": True}


@_validation_entry
def commit(state, pack, command, request_id, provider, *, authority="player"):
    cached = _cached(state, command, request_id, "action", pack, engine_entry=True)
    if cached is not None: return cached
    intent = engine.make_intent(state, pack, command, request_id)
    result = engine.submit(state, intent, pack, provider, authority=authority)
    # Command evidence is part of the same proposal, never a second save.
    after = result["state"]
    after["command_records"][request_id] = {"kind": "action", "fingerprint": fingerprint(command), "action_id": result["receipt"]["action_id"], "command": deepcopy(command), "input": None}
    from .state import finish_proposal
    return finish_proposal(state, after, pack, request_id, after["receipts"][result["receipt"]["action_id"]], len(state["events"]))


def end_turn(state, pack, request_id, provider, *, actor_id=None, authority="player"):
    return commit(state, pack, {"action": "end_turn", "actor_id": actor_id}, request_id, provider, authority=authority)


@_validation_entry
def response(state, pack, request, request_id, provider, *, authority="player"):
    cached = _cached(state, request, request_id, "response", pack, engine_entry=True)
    if cached is not None: return cached
    need(type(request) is dict and set(request) <= {"window_id", "responder_id", "decision", "option_id", "expected_revision"}, "RESPONSE_SHAPE", "Closed response body required")
    w = state["windows"].get(request.get("window_id"))
    need(w is not None, "RESPONSE_WINDOW", "Actual reaction window required")
    value = make("CommonReactionResponse", response_id=request_id, window_id=w["window_id"], root_action_id=w["root_action_id"],
        responder_id=request.get("responder_id"), expected_revision=request.get("expected_revision", state["revision"]),
        decision=request.get("decision"), option_id=request.get("option_id"))
    result = engine.respond(state, value, pack, provider, authority=authority)
    after = result["state"]
    after["command_records"][request_id] = {"kind": "response", "fingerprint": fingerprint(request), "action_id": w["root_action_id"], "command": deepcopy(request), "input": None}
    from .state import finish_proposal
    return finish_proposal(state, after, pack, request_id, after["receipts"][w["root_action_id"]], len(state["events"]))


@_validation_entry
def control(state, pack, request, request_id, *, authority="player"):
    cached = _cached(state, request, request_id, "control", pack)
    if cached is not None: return cached
    need(type(request) is dict and set(request) <= {"operation", "data", "expected_revision"}, "CONTROL_SHAPE", "Closed control request required")
    allowed = {"reaction_policy", "retry_narrative", "choose_log_only", "ack_round"}
    need(request.get("operation") in allowed, "CONTROL_OPERATION", "Unimplemented/player-ineligible control")
    command = {"request_id": request_id, "scope": state["scope"], "expected_revision": request.get("expected_revision", state["revision"]),
               "operation": request["operation"], "data": deepcopy(request.get("data") or {})}
    result = lifecycle.control(state, pack, command, authority=authority)
    result["state"]["command_records"][request_id] = {"kind": "control", "fingerprint": fingerprint(request), "action_id": None, "command": deepcopy(request), "input": deepcopy(command)}
    from .state import finish_proposal
    return finish_proposal(state, result["state"], pack, request_id, None, len(state["events"]))


@_validation_entry
def narrative(state, pack, request, request_id):
    cached = _cached(state, request, request_id, "control", pack)
    if cached is not None: return cached
    need(type(request) is dict and set(request) <= {"operation", "data", "expected_revision"}, "CONTROL_SHAPE", "Closed trusted narrative request required")
    command = {"request_id": request_id, "scope": state["scope"], "expected_revision": request.get("expected_revision", state["revision"]),
               "operation": request.get("operation"), "data": deepcopy(request.get("data") or {})}
    need(command["operation"] in ("narrative_ready", "narrative_failed", "retry_narrative"), "CONTROL_OPERATION", "Trusted narrative fact required")
    result = lifecycle.control(state, pack, command, authority="engine")
    result["state"]["command_records"][request_id] = {"kind": "control", "fingerprint": fingerprint(request), "action_id": None, "command": deepcopy(request), "input": deepcopy(command)}
    from .state import finish_proposal
    return finish_proposal(state, result["state"], pack, request_id, None, len(state["events"]))


@_validation_entry
def end_combat(state, pack, reason, request_id):
    request = {"operation": "end_combat", "data": {"reason": reason}}
    cached = _cached(state, request, request_id, "control", pack)
    if cached is not None: return cached
    command = {"request_id": request_id, "scope": state["scope"], "expected_revision": state["revision"], **request}
    result = lifecycle.control(state, pack, command, authority="engine")
    result["state"]["command_records"][request_id] = {"kind": "control", "fingerprint": fingerprint(request), "action_id": None, "command": deepcopy(request), "input": deepcopy(command)}
    from .state import finish_proposal
    return finish_proposal(state, result["state"], pack, request_id, None, len(state["events"]))


def battle_outcome(state):
    alive = {p["faction_id"] for p in state["combat"]["participants"] if state["actors"][p["entity_id"]]["body"]["hp"] > 0}
    return "victory" if "foes" not in alive else "defeat" if "party" not in alive else None


def settle_hooks(state, pack, provider):
    current, proposals = state, []
    while current['pending_turn_hooks'] and current['combat']['pending_root_action_id'] is None:
        aid = current['pending_turn_hooks'][0]
        rid = identity('common.start_effects', current['actors'][aid]['projection']['budget']['turn_token'])
        proposal = commit(current, pack, {'action': 'start_hooks', 'actor_id': aid}, rid, provider, authority='engine')
        proposals.append(proposal); current = proposal['state']
        if proposal['receipt']['status'] == 'pending': break
    return {'state': current, 'proposals': proposals}


@_validation_entry
def autonomous_response(state, pack, provider, *, seats=("autonomous_player", "hostile_ai"), response_decider=None):
    root = state["combat"]["pending_root_action_id"]
    if root is None: return {"state": deepcopy(state), "proposals": [], "choices": []}
    w = state["windows"][state["receipts"][root]["pending_window_ids"][0]]
    responder = w["responders"][0]
    seat = next(p["controller"] for p in state["combat"]["participants"] if p["entity_id"] == responder["entity_id"])
    if seat not in seats: return {"state": deepcopy(state), "proposals": [], "choices": []}
    if seat == 'autonomous_player':
        public = view(state, responder['entity_id'], pack)
        offered = next(row for row in public['pending_options'] if row['window_id'] == w['window_id'])
        choice = response_decider(deepcopy(public), deepcopy(offered)) if response_decider is not None else None
        if choice is None:
            return {'state': deepcopy(state), 'proposals': [], 'choices': [], 'stop': 'autonomous_reaction_choice_required'}
        closed(choice, {'decision', 'option_id'}, 'AUTONOMOUS_RESPONSE')
        need(choice['decision'] in ('accept', 'decline'), 'AUTONOMOUS_RESPONSE', 'Companion must explicitly accept or decline the actual offered response')
        option = next((o for o in responder['options'] if o['option_id'] == choice['option_id']), None)
        need(choice['decision'] == 'accept' and option is not None or choice['decision'] == 'decline' and choice['option_id'] is None,
             'AUTONOMOUS_RESPONSE', 'Choice must retain one actual option or the exact decline')
    else:
        option = responder['options'][0]; choice = {'decision': 'accept', 'option_id': option['option_id']}
    req = {'window_id': w['window_id'], 'responder_id': responder['entity_id'], **choice}
    rid = option['action_intent']['request_id'] if choice['decision'] == 'accept' else identity('common.decline', w['window_id'])
    proposal = response(state, pack, req, rid, provider, authority='engine')
    return {'state': proposal['state'], 'proposals': [proposal], 'choices': [{'responder_id': responder['entity_id'], 'decision': choice['decision']}]}


def engine_actions(state, pack, provider, actions, request_id):
    current, proposals = state, []
    for index, command in enumerate(actions):
        proposal = commit(current, pack, command, f"{request_id}:{index}", provider, authority="engine")
        proposals.append(proposal); current = proposal["state"]
        if current["combat"]["pending_root_action_id"] is not None: break
    return {"state": current, "proposals": proposals}


def view(state, observer_id, pack=None, names=None):
    need(pack is not None, "INSTALLATION_REQUIRED", "Selected common pack required for view")
    validate_state(state, pack)
    return projection.view(state, observer_id, pack, names)


def narrative_space(public): return projection.narrative_space(public)
def supplemental_facts(state, pack, public, span):
    need(type(span) is dict and set(span) == {"first_seq", "last_seq"} and 1 <= span["first_seq"] <= span["last_seq"] <= len(state["events"]), "READ_RANGE_MISMATCH", "Actual settled range required")
    return []
def write_back_resources(runtime, host_state, ledger): return old_bridge.write_back_resources(runtime, host_state, ledger)


def party_capability(host_state, pack, scope, entity_id):
    from .world_ports import party_capability as produce
    return produce(host_state, pack, scope, entity_id)


def elapsed_segments(runtime, pack):
    from .world_time import elapsed_segments as produce
    return produce(runtime, pack)


def combat_time_source(before, proposal, pack, *, binding, consumed_segments):
    from .world_time import combat_time_source as produce
    return produce(before, proposal, pack, binding=binding, consumed_segments=consumed_segments)


def propose_world_transfer(host_state, before, proposal, pack, *, record, clock_proposal, consumed_segments):
    from .world_authority import propose_world_transfer as produce
    return produce(host_state, before, proposal, pack, record=record, clock_proposal=clock_proposal, consumed_segments=consumed_segments)


def propose_world_tick(host_state, pack, *, scope, request_id, clock_proposal, provider=None):
    from .world_authority import propose_world_tick as produce
    return produce(host_state, pack, scope=scope, request_id=request_id, clock_proposal=clock_proposal, provider=provider)


def world_material(host_state, pack, scope):
    from .world_ports import world_material as produce
    return produce(host_state, pack, scope)


def party_traversal(host_state, pack, scope, entity_id):
    from .world_ports import party_traversal as produce
    return produce(host_state, pack, scope, entity_id)


def final_battle(runtime, pack):
    from .world_ports import final_battle as produce
    return produce(runtime, pack)
def receipt_summary(receipt): return old_bridge.receipt_summary(receipt)
def state_summary(state): return old_bridge.state_summary(state)
def validate_record(record, pack): return require_record({"combat_runtime": record}, pack=pack)


@_validation_entry
def advance(state, pack, provider, request_id, *, current=None, commit=None, autonomous_intent=None, response_decider=None):
    from .advance import drive
    import sys
    holder, proposals = [deepcopy(state)], []
    def local_current(): return holder[0]
    def local_commit(proposal, index):
        proposals.append(proposal); holder[0] = proposal["state"]
    out = drive(sys.modules[__name__], pack, provider, request_id, current=current or local_current, commit=commit or local_commit,
                autonomous_intent=autonomous_intent, response_decider=response_decider)
    if commit is None: out["proposals"] = proposals
    return out
