"""Application-owned fixed combat routing. Content never selects Python code."""
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path

from service.combat_rules.validator import fingerprint, strict_loads
from service.combat_runtime import bridge as legacy_bridge, installation as legacy_loader
from service.combat_runtime.integrity import assert_valid as legacy_validate
from service.combat_runtime.common import RuntimeRule
from service.combat_common_v1 import bridge as common_bridge
from service.combat_common_v1 import RUNTIME_VERSION, EXECUTION_PROFILE, ABSTRACT_PROFILE, MAP_PROFILE
from service.combat_common_v1.installation import LEGACY_PIN, verified
from service.combat_common_v1.contracts import need, closed, exact

LEGACY_VERSION = "1.1.0"
LEGACY_PROFILE = "legacy.runtime_27.v1"
LEGACY_SPACE = "legacy.scene.v1"
# Separate application approval data is a trust input, not part of the content
# being approved. Absence means no new common selection is enabled.
APPROVAL_REGISTRY = Path(__file__).absolute().parent / "data/combat-runtime-approvals-v1.json"


@dataclass(frozen=True)
class RuntimeBinding:
    bridge: object
    pack: object
    _descriptor: dict

    @property
    def descriptor(self): return deepcopy(self._descriptor)


def _registry():
    if not APPROVAL_REGISTRY.is_file(): return []
    need(not APPROVAL_REGISTRY.is_symlink() and not APPROVAL_REGISTRY.is_junction(), "RUNTIME_PROFILE_UNAVAILABLE", "Runtime approval registry cannot be a link")
    data = strict_loads(APPROVAL_REGISTRY.read_text(encoding="utf8"))
    closed(data, {"contract_version", "approved"}, "RUNTIME_APPROVAL_REGISTRY")
    need(data["contract_version"] == "combat-runtime-approvals/1" and type(data["approved"]) is list and len(data["approved"]) <= 256,
         "RUNTIME_APPROVAL_REGISTRY", "Exact bounded application approval registry required")
    seen = set()
    for row in data["approved"]:
        closed(row, {"runtime_version", "execution_profile", "content_pin", "spatial_profiles"}, "RUNTIME_APPROVAL_REGISTRY")
        need(row["runtime_version"] == RUNTIME_VERSION and row["execution_profile"] == EXECUTION_PROFILE
             and type(row["content_pin"]) is str and row["content_pin"].startswith("sha256:") and len(row["content_pin"]) == 71
             and row["content_pin"] != LEGACY_PIN and row["content_pin"] not in seen
             and type(row["spatial_profiles"]) is list and bool(row["spatial_profiles"])
             and set(row["spatial_profiles"]) <= {ABSTRACT_PROFILE, MAP_PROFILE} and len(row["spatial_profiles"]) == len(set(row["spatial_profiles"])),
             "RUNTIME_APPROVAL_REGISTRY", "Only known fixed runtime profiles and full pins can be approved")
        seen.add(row["content_pin"])
    return data["approved"]


def _approved(pin, spatial_profile=None):
    match = next((r for r in _registry() if r["content_pin"] == pin), None)
    need(match is not None and (spatial_profile is None or spatial_profile in match["spatial_profiles"]),
         "RUNTIME_PROFILE_UNAVAILABLE", "This common installation/profile has not passed application approval")


def _legacy_installation():
    pack = legacy_bridge.installation(LEGACY_PIN)
    return legacy_loader.load_installation(pack.directory, expected_content_fingerprint=LEGACY_PIN)


def _common_installation(pin): return common_bridge.installation(pin)


def _legacy_binding(state=None, pack=None):
    need(pack is None or type(pack) is legacy_loader.RuntimePack, "RUNTIME_CONTENT_MISMATCH", "Legacy state requires its legacy installation")
    selected = _legacy_installation()
    if pack is not None: need(exact(pack.installation, selected.installation), "RUNTIME_CONTENT_MISMATCH", "Exact old installation required")
    profile = LEGACY_SPACE
    if state is not None:
        need(type(state) is dict and state.get("format_version") == "1.0.0" and "spatial" not in state
             and exact(state.get("rules"), selected.pin), "RUNTIME_VERSION_MISMATCH", "State is not the saved legacy contract")
        legacy_validate(state, selected)
        profile = (state.get("map_runtime") or {}).get("profile_id") or LEGACY_SPACE
    return RuntimeBinding(legacy_bridge, selected, {"runtime_version": LEGACY_VERSION, "execution_profile": LEGACY_PROFILE,
        "content_pin": LEGACY_PIN, "spatial_profile": profile, "execution_closure_pin": LEGACY_PIN})


def _common_binding(state, pack=None):
    need(type(state) is dict and state.get("format_version") == RUNTIME_VERSION and state.get("execution_profile") == EXECUTION_PROFILE
         and type(state.get("spatial")) is dict and state["spatial"].get("profile_id") in (ABSTRACT_PROFILE, MAP_PROFILE),
         "RUNTIME_VERSION_MISMATCH", "Exact saved common runtime and spatial identity required")
    pin, profile = state.get("rules", {}).get("content_fingerprint"), state["spatial"]["profile_id"]
    need(pin != LEGACY_PIN, "RUNTIME_CONTENT_MISMATCH", "Common runtime cannot use a legacy content pin")
    _approved(pin, profile)
    selected = _common_installation(pin) if pack is None else verified(pack, physical=True)
    need(selected.pin["content_fingerprint"] == pin, "RUNTIME_CONTENT_MISMATCH", "Saved common content differs from selected installation")
    from service.combat_common_v1.integrity import validate_state
    validate_state(state, selected)
    return RuntimeBinding(common_bridge, selected, {"runtime_version": RUNTIME_VERSION, "execution_profile": EXECUTION_PROFILE,
        "content_pin": pin, "spatial_profile": profile, "execution_closure_pin": selected.descriptor["execution_closure_pin"]})


def resolve_runtime_state(runtime_state, pack=None):
    need(type(runtime_state) is dict, "RUNTIME_VERSION_MISMATCH", "Saved runtime state required")
    if runtime_state.get("format_version") == RUNTIME_VERSION: return _common_binding(runtime_state, pack)
    if runtime_state.get("format_version") == "1.0.0": return _legacy_binding(runtime_state, pack)
    raise RuntimeRule("RUNTIME_VERSION_MISMATCH", "No fixed interpreter is registered for this saved runtime version")


def record(host_state):
    value = host_state.get("combat_runtime")
    need(value is None or type(value) is dict, "RUNTIME_VERSION_MISMATCH", "Saved combat record must be an object")
    return value


def resolve_saved_record(host_state):
    saved = record(host_state)
    if saved is None: return None
    version, pin = saved.get("runtime_version"), saved.get("content_pin")
    if version == LEGACY_VERSION:
        need(pin == LEGACY_PIN, "RUNTIME_CONTENT_MISMATCH", "Version 1 requires its exact frozen old pin")
        fields = {"format_version", "runtime_version", "content_pin", "begin_request_id", "combat_id", "created_at", "state", "resource_ledger"}
        if "request_bindings" in saved: fields.add("request_bindings")
        if "updated_at" in saved:
            fields.add("updated_at")
            need(type(saved["updated_at"]) is str and 0 < len(saved["updated_at"]) <= 100,
                 "RUNTIME_RECORD", "Legacy Host update metadata must keep its saved text type")
        closed(saved, fields, "RUNTIME_RECORD")
        need(saved["format_version"] == "1.0.0", "RUNTIME_VERSION_MISMATCH", "Exact old outer record required")
        binding = _legacy_binding(saved["state"])
    elif version == RUNTIME_VERSION:
        need(pin != LEGACY_PIN and saved.get("execution_profile") == EXECUTION_PROFILE, "RUNTIME_CONTENT_MISMATCH", "Version 2 cannot borrow a legacy content pin")
        binding = _common_binding(saved.get("state"))
        common_bridge.validate_record(saved, binding.pack)
    else: raise RuntimeRule("RUNTIME_VERSION_MISMATCH", "Saved runtime version has no registered interpreter")
    need(saved["combat_id"] == saved["state"]["combat"]["combat_id"] and saved["state"]["rules"]["content_fingerprint"] == pin,
         "RUNTIME_CONTENT_MISMATCH", "Outer record and inner state disagree")
    return binding


def resolve_new(selection, *, host_state):
    previous = record(host_state)
    if selection is None:
        need(previous is None or previous.get("runtime_version") == LEGACY_VERSION, "RUNTIME_UPGRADE_REQUIRED", "A saved common battle needs its explicit lifecycle, never a legacy default")
        return _legacy_binding()
    closed(selection, {"runtime_version", "execution_profile", "content_pin", "spatial_profile"}, "COMMON_SELECTION")
    need(selection["runtime_version"] == RUNTIME_VERSION and selection["execution_profile"] == EXECUTION_PROFILE,
         "RUNTIME_VERSION_MISMATCH", "Only the fixed new common selection is supported here")
    need(previous is None, "RUNTIME_UPGRADE_REQUIRED", "Existing combat records keep their saved interpreter; migration/reentry needs its explicit lifecycle")
    need(selection["spatial_profile"] in (ABSTRACT_PROFILE, MAP_PROFILE), "SPATIAL_PROFILE_MISMATCH", "Unknown selected spatial profile")
    need(selection["content_pin"] != LEGACY_PIN, "RUNTIME_CONTENT_MISMATCH", "A common selection cannot use the old pin")
    _approved(selection["content_pin"], selection["spatial_profile"])
    pack = _common_installation(selection["content_pin"])
    verified(pack, physical=True)
    need(pack.pin["content_fingerprint"] == selection["content_pin"], "RUNTIME_CONTENT_MISMATCH", "Approval must select the exact physical installation")
    return RuntimeBinding(common_bridge, pack, {"runtime_version": RUNTIME_VERSION, "execution_profile": EXECUTION_PROFILE,
        "content_pin": selection["content_pin"], "spatial_profile": selection["spatial_profile"], "execution_closure_pin": pack.descriptor["execution_closure_pin"]})


def installation(saved_pin=None, *, selection=None):
    need(saved_pin is None or selection is None, "COMMON_SELECTION", "Choose saved identity or an explicit new selection")
    if selection is not None: return resolve_new(selection, host_state={}).pack
    if saved_pin in (None, LEGACY_PIN): return _legacy_installation()
    _approved(saved_pin); return _common_installation(saved_pin)


def require_record(host_state):
    need(resolve_saved_record(host_state) is not None, "NO_RUNTIME_COMBAT", "This save has no versioned combat")
    return record(host_state)


def runtime_state(host_state): return require_record(host_state)["state"]
def active(host_state):
    binding = resolve_saved_record(host_state)
    return binding is not None and binding.bridge.active(host_state)


def observer(host_state, requested=None):
    binding = resolve_saved_record(host_state)
    need(binding is not None, "NO_RUNTIME_COMBAT", "This save has no versioned combat")
    if binding.bridge is common_bridge: return common_bridge.observer(host_state, requested, pack=binding.pack)
    return legacy_bridge.observer(host_state, requested)


def provider(host): return legacy_bridge.provider(host)


def begin(host_state, *, selection=None, **kwargs):
    need("pack" not in kwargs, "COMMON_SELECTION", "The fixed router selects installations; callers supply no pack object")
    binding = resolve_new(selection, host_state=host_state)
    if binding.bridge is common_bridge: return common_bridge.begin(host_state, selection=selection, pack=binding.pack, **kwargs)
    need(not {"pack", "spatial_profile", "abstract_setup"} & set(kwargs), "COMMON_SELECTION", "Legacy begin cannot accept new runtime fields")
    return legacy_bridge.begin(host_state, **kwargs)


def make_record(built):
    if built.get("runtime_version") == RUNTIME_VERSION:
        _approved(built.get("content_pin"), built.get("spatial_profile")); return common_bridge.make_record(built)
    need(built.get("runtime_version") == LEGACY_VERSION and built.get("content_pin") == LEGACY_PIN, "RUNTIME_CONTENT_MISMATCH", "Unknown built runtime identity")
    return legacy_bridge.make_record(built)


def _invoke(method, state, pack, *args, **kwargs):
    binding = resolve_runtime_state(state, pack)
    return getattr(binding.bridge, method)(state, binding.pack, *args, **kwargs)


def preview(state, pack, command, request_id, **kw): return _invoke("preview", state, pack, command, request_id, **kw)
def preview_with_feedback(state, pack, command, request_id, observer_id, **kw): return _invoke("preview_with_feedback", state, pack, command, request_id, observer_id, **kw)
def commit(state, pack, command, request_id, provider, **kw): return _invoke("commit", state, pack, command, request_id, provider, **kw)
def end_turn(state, pack, request_id, provider, **kw): return _invoke("end_turn", state, pack, request_id, provider, **kw)
def response(state, pack, request, request_id, provider, **kw): return _invoke("response", state, pack, request, request_id, provider, **kw)
def control(state, pack, request, request_id, **kw): return _invoke("control", state, pack, request, request_id, **kw)
def narrative(state, pack, request, request_id): return _invoke("narrative", state, pack, request, request_id)
def end_combat(state, pack, reason, request_id): return _invoke("end_combat", state, pack, reason, request_id)
def settle_hooks(state, pack, provider): return _invoke("settle_hooks", state, pack, provider)
def autonomous_response(state, pack, provider, **kw): return _invoke("autonomous_response", state, pack, provider, **kw)
def engine_actions(state, pack, provider, actions, request_id): return _invoke("engine_actions", state, pack, provider, actions, request_id)


def view(state, observer_id, pack=None, names=None):
    binding = resolve_runtime_state(state, pack)
    return binding.bridge.view(state, observer_id, binding.pack, names)


def advance(state, pack, provider, request_id, *, current, commit):
    binding = resolve_runtime_state(state, pack)
    if binding.bridge is common_bridge:
        return common_bridge.advance(state, binding.pack, provider, request_id, current=current, commit=commit)
    from service.combat_runtime.advance import drive
    return drive(legacy_bridge, binding.pack, provider, request_id, current=current, commit=commit)


def state_summary(state): return resolve_runtime_state(state).bridge.state_summary(state)
def receipt_summary(receipt): return legacy_bridge.receipt_summary(receipt)
def battle_outcome(state): return resolve_runtime_state(state).bridge.battle_outcome(state)
def write_back_resources(runtime, host_state, ledger): return resolve_runtime_state(runtime).bridge.write_back_resources(runtime, host_state, ledger)


def narrative_space(public):
    need(type(public) is dict and public.get("kind") == "CommonPublicView", "RUNTIME_VERSION_MISMATCH", "Legacy narrator keeps its existing local helper")
    return common_bridge.narrative_space(public)


def supplemental_facts(state, pack, public, span):
    binding = resolve_runtime_state(state, pack)
    need(binding.bridge is common_bridge, "RUNTIME_VERSION_MISMATCH", "Legacy narrator keeps its existing local helper")
    return common_bridge.supplemental_facts(state, binding.pack, public, span)


def validate_proposal(before, proposal, pack):
    binding = resolve_runtime_state(before, pack)
    if binding.bridge is common_bridge: return common_bridge.validate_proposal(before, proposal, binding.pack)
    legacy_validate(proposal["state"], binding.pack)
