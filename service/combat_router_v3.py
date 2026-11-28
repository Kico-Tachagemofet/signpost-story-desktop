"""Fixed new-version routing; all older pins keep their original dispatcher."""
from pathlib import Path

from service import combat_router as older
from service.combat_rules.validator import strict_loads
from service.combat_common_v3 import RUNTIME_VERSION, EXECUTION_PROFILE, ABSTRACT_PROFILE, MAP_PROFILE
from service.combat_common_v3 import bridge as bridge_v3
from service.combat_common_v3.installation import verified
from service.combat_common_v3.contracts import need, closed, exact
from service.combat_runtime.common import RuntimeRule

RuntimeBinding = older.RuntimeBinding
APPROVAL_REGISTRY = Path(__file__).absolute().parent / 'data/combat-runtime-approvals-v3.json'
FILES = {'definitions.json', 'policies.json', 'operations.json', 'sources.json', 'profile.json', 'schema.json', 'closure.json', 'manifest.json'}


def _approved(pin, profile):
    need(APPROVAL_REGISTRY.is_file() and not APPROVAL_REGISTRY.is_symlink() and not APPROVAL_REGISTRY.is_junction(),
         'RUNTIME_PROFILE_UNAVAILABLE', 'This new runtime has no trusted application approval')
    data = strict_loads(APPROVAL_REGISTRY.read_text(encoding='utf-8'))
    closed(data, {'contract_version', 'approved'}, 'RUNTIME_APPROVAL_REGISTRY')
    need(data['contract_version'] == 'combat-runtime-approvals/3' and type(data['approved']) is list and len(data['approved']) <= 256,
         'RUNTIME_APPROVAL_REGISTRY', 'Exact new-version approval contract required')
    seen, match = set(), False
    for row in data['approved']:
        closed(row, {'runtime_version', 'execution_profile', 'content_pin', 'spatial_profiles'}, 'RUNTIME_APPROVAL_REGISTRY')
        value = row['content_pin']
        need(row['runtime_version'] == RUNTIME_VERSION and row['execution_profile'] == EXECUTION_PROFILE
             and type(value) is str and value.startswith('sha256:') and len(value) == 71 and value not in seen
             and type(row['spatial_profiles']) is list and row['spatial_profiles']
             and len(row['spatial_profiles']) == len(set(row['spatial_profiles']))
             and set(row['spatial_profiles']) <= {ABSTRACT_PROFILE, MAP_PROFILE},
             'RUNTIME_APPROVAL_REGISTRY', 'Only this fixed runtime and full pins may be approved')
        seen.add(value)
        if value == pin and profile in row['spatial_profiles']: match = True
    need(match, 'RUNTIME_PROFILE_UNAVAILABLE', 'Selected pin/spatial profile has no application approval')


def physical_material(pack):
    """Compatible admission name; installed data was checked by its reader."""
    return verified(pack)


def _binding(state, pack=None):
    need(type(state) is dict and state.get('format_version') == RUNTIME_VERSION
         and state.get('execution_profile') == EXECUTION_PROFILE and type(state.get('spatial')) is dict,
         'RUNTIME_VERSION_MISMATCH', 'Exact new saved state required')
    profile = state['spatial'].get('profile_id')
    need(profile in (ABSTRACT_PROFILE, MAP_PROFILE), 'SPATIAL_PROFILE_MISMATCH', 'Unknown new spatial profile')
    pin = state.get('rules', {}).get('content_fingerprint')
    _approved(pin, profile)
    pack = bridge_v3.installation(pin) if pack is None else physical_material(pack)
    need(pack.pin['content_fingerprint'] == pin, 'RUNTIME_CONTENT_MISMATCH', 'Saved state differs from selected physical pin')
    from service.combat_common_v3.integrity import validate_state
    validate_state(state, pack)
    return RuntimeBinding(bridge_v3, pack, {'runtime_version': RUNTIME_VERSION, 'execution_profile': EXECUTION_PROFILE,
        'content_pin': pin, 'spatial_profile': profile, 'execution_closure_pin': pack.descriptor['execution_closure_pin']})


def record(host_state): return older.record(host_state)


def resolve_runtime_state(state, pack=None):
    if type(state) is dict and state.get('format_version') == RUNTIME_VERSION: return _binding(state, pack)
    return older.resolve_runtime_state(state, pack)


def resolve_saved_record(host_state, pack=None):
    saved = record(host_state)
    if saved is None or saved.get('runtime_version') != RUNTIME_VERSION: return older.resolve_saved_record(host_state)
    binding = _binding(saved.get('state'), pack)
    binding.bridge.require_record(host_state, pack=binding.pack)
    return binding


def resolve_new(selection, *, host_state):
    if type(selection) is not dict or selection.get('runtime_version') != RUNTIME_VERSION:
        return older.resolve_new(selection, host_state=host_state)
    need(record(host_state) is None, 'RUNTIME_UPGRADE_REQUIRED', 'Existing saved interpreter needs explicit lifecycle; no automatic migration')
    closed(selection, {'runtime_version', 'execution_profile', 'content_pin', 'spatial_profile'}, 'COMMON_SELECTION')
    need(selection['execution_profile'] == EXECUTION_PROFILE, 'RUNTIME_VERSION_MISMATCH', 'Exact new execution profile required')
    _approved(selection['content_pin'], selection['spatial_profile'])
    pack = physical_material(bridge_v3.installation(selection['content_pin']))
    need(pack.pin['content_fingerprint'] == selection['content_pin'], 'RUNTIME_CONTENT_MISMATCH', 'Exact physical selection required')
    return RuntimeBinding(bridge_v3, pack, {'runtime_version': RUNTIME_VERSION, 'execution_profile': EXECUTION_PROFILE,
        'content_pin': selection['content_pin'], 'spatial_profile': selection['spatial_profile'],
        'execution_closure_pin': pack.descriptor['execution_closure_pin']})


def require_record(host_state, *, pack=None):
    need(resolve_saved_record(host_state, pack) is not None, 'NO_RUNTIME_COMBAT', 'No saved versioned combat')
    return record(host_state)


def resolve_next(selection, *, host_state, pack=None):
    """Approve the actual same C3 world pin and the next spatial choice."""
    closed(selection, {'runtime_version', 'execution_profile', 'content_pin', 'spatial_profile'}, 'COMMON_SELECTION')
    need(selection['runtime_version'] == RUNTIME_VERSION and selection['execution_profile'] == EXECUTION_PROFILE,
         'RUNTIME_UPGRADE_REQUIRED', 'Older saved interpreters keep their original lifecycle; no automatic migration')
    saved = record(host_state)
    need(saved is not None and saved.get('runtime_version') == RUNTIME_VERSION, 'WORLD_NEXT_BEGIN_REQUIRED', 'Actual retained C3 world combat source required')
    binding = resolve_saved_record(host_state, pack)
    need(binding.bridge is bridge_v3 and binding.descriptor['content_pin'] == selection['content_pin'],
         'WORLD_BEGIN_PIN', 'Current world pin must be retained exactly')
    _approved(selection['content_pin'], selection['spatial_profile'])
    return RuntimeBinding(bridge_v3, binding.pack, {**binding.descriptor, 'spatial_profile': selection['spatial_profile']})


def installation(saved_pin=None, *, selection=None):
    if selection is not None: return resolve_new(selection, host_state={}).pack
    return older.installation(saved_pin)


def runtime_state(host_state): return require_record(host_state)['state']
def provider(host): return older.provider(host)
def active(host_state):
    binding = resolve_saved_record(host_state)
    return binding is not None and binding.bridge.active(host_state)


def observer(host_state, requested=None, *, pack=None):
    binding = resolve_saved_record(host_state, pack)
    need(binding is not None, 'NO_RUNTIME_COMBAT', 'No saved combat observer')
    if binding.bridge is bridge_v3: return bridge_v3.observer(host_state, requested, pack=binding.pack)
    return older.observer(host_state, requested)


def begin(host_state, *, selection=None, **kwargs):
    need('pack' not in kwargs, 'COMMON_SELECTION', 'Router chooses a trusted physical pack')
    binding = resolve_new(selection, host_state=host_state)
    if binding.bridge is bridge_v3: return bridge_v3.begin(host_state, selection=selection, pack=binding.pack, **kwargs)
    return older.begin(host_state, selection=selection, **kwargs)


def make_record(built):
    if built.get('runtime_version') == RUNTIME_VERSION:
        _approved(built['content_pin'], built['spatial_profile'])
        return bridge_v3.make_record(built)
    return older.make_record(built)


def _invoke(method, state, pack, *args, **kwargs):
    binding = resolve_runtime_state(state, pack)
    return getattr(binding.bridge, method)(state, binding.pack, *args, **kwargs)


def preview(state, pack, command, request_id, **kw): return _invoke('preview', state, pack, command, request_id, **kw)
def preview_with_feedback(state, pack, command, request_id, observer_id, **kw): return _invoke('preview_with_feedback', state, pack, command, request_id, observer_id, **kw)
def commit(state, pack, command, request_id, provider, **kw): return _invoke('commit', state, pack, command, request_id, provider, **kw)
def response(state, pack, request, request_id, provider, **kw): return _invoke('response', state, pack, request, request_id, provider, **kw)
submit = commit
respond = response
def end_turn(state, pack, request_id, provider, **kw): return _invoke('end_turn', state, pack, request_id, provider, **kw)
def control(state, pack, request, request_id, **kw): return _invoke('control', state, pack, request, request_id, **kw)
def narrative(state, pack, request, request_id): return _invoke('narrative', state, pack, request, request_id)
def end_combat(state, pack, reason, request_id): return _invoke('end_combat', state, pack, reason, request_id)
def settle_hooks(state, pack, provider): return _invoke('settle_hooks', state, pack, provider)
def autonomous_response(state, pack, provider, **kw): return _invoke('autonomous_response', state, pack, provider, **kw)
def engine_actions(state, pack, provider, actions, request_id): return _invoke('engine_actions', state, pack, provider, actions, request_id)
def view(state, observer_id, pack=None, names=None):
    binding = resolve_runtime_state(state, pack)
    return binding.bridge.view(state, observer_id, binding.pack, names)
def advance(state, pack, provider, request_id, *, current, commit, autonomous_intent=None, response_decider=None):
    binding = resolve_runtime_state(state, pack)
    if binding.bridge is bridge_v3: return bridge_v3.advance(state, binding.pack, provider, request_id, current=current, commit=commit,
        autonomous_intent=autonomous_intent, response_decider=response_decider)
    need(response_decider is None, 'RUNTIME_BRIDGE_SURFACE', 'The new companion response surface requires its actual v2 binding')
    return older.advance(state, binding.pack, provider, request_id, current=current, commit=commit)
def validate_proposal(before, proposal, pack):
    binding = resolve_runtime_state(before, pack)
    if binding.bridge is bridge_v3: return bridge_v3.validate_proposal(before, proposal, binding.pack)
    return older.validate_proposal(before, proposal, binding.pack)
def state_summary(state): return resolve_runtime_state(state).bridge.state_summary(state)
def battle_outcome(state): return resolve_runtime_state(state).bridge.battle_outcome(state)
def write_back_resources(runtime, host_state, ledger): return resolve_runtime_state(runtime).bridge.write_back_resources(runtime, host_state, ledger)
def receipt_summary(receipt): return older.receipt_summary(receipt)
def narrative_space(public):
    if public.get('contract_version') == 'common-combat/2': return bridge_v3.narrative_space(public)
    return older.narrative_space(public)
def supplemental_facts(state, pack, public, span): return _invoke('supplemental_facts', state, pack, public, span)
