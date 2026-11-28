"""Admitted packs and the Host's one current successfully validated record.

The installed reader checks mechanical data on load. Across Host requests the
existing session binding retains that immutable pack and a successful current
record proof. Replacement or changed contents still use the original checks.
"""
from dataclasses import dataclass
from copy import deepcopy
from contextlib import contextmanager
from contextvars import ContextVar
from threading import get_ident

from .combat_common_v1 import RUNTIME_VERSION, EXECUTION_PROFILE
from .combat_common_v1.contracts import exact, need
from .combat_rules.validator import strict_loads, fingerprint
from .combat_runtime.common import RuntimeRule


def _dispatch():
    from . import combat_dispatch
    return combat_dispatch


def _router():
    from . import combat_router_v3
    return combat_router_v3


def _v1_verified():
    from .combat_common_v1.installation import verified
    return verified


@dataclass(frozen=True)
class SavedBinding:
    identity: dict
    binding: object
    directory: str
    admission: object = None


@dataclass(frozen=True)
class _Admission:
    scope: tuple
    owners: tuple
    key: object
    state_success: object


_OPERATION = ContextVar('host_runtime_admission', default=None)


def _scope(session):
    return tuple(getattr(session, key, None) for key in ('game_id', 'branch_id', 'session_id'))


def _lease(session):
    active = _OPERATION.get()
    return active if (active is not None and not active['closed'] and active['thread'] == get_ident()
                      and active['session'] is session and active['scope'] == _scope(session)) else None


@contextmanager
def operation(session):
    """Only one lock-held Host operation; never retain its admission result."""
    outer = _lease(session)
    if outer is not None:
        yield
        return
    active = {'session': session, 'thread': get_ident(), 'scope': _scope(session),
              'entry': None, 'record_key': None, 'views': {}, 'closed': False,'confirmed':None}
    token = _OPERATION.set(active)
    try:
        from .combat_common_v3.validation_scope import _operation as validation_operation
        with validation_operation():yield
    finally:
        active.update(entry=None, record_key=None, views={}, closed=True,confirmed=None)
        _OPERATION.reset(token)


def _identity(record):
    return {key: record.get(key) for key in
            ("runtime_version", "execution_profile", "content_pin", "spatial_profile", "combat_id")}


def _common(record):
    return type(record) is dict and record.get("runtime_version") == RUNTIME_VERSION


def _v2(record):
    return type(record) is dict and record.get("runtime_version") in ("2.1.0", "2.2.0")


def _record_key(record, binding):
    # Strict integer JSON distinguishes bool/int and rejects non-JSON objects.
    # The complete outer record includes source/import/ledger/request bindings.
    try:
        return (id(binding), fingerprint(record))
    except (ValueError, TypeError, RecursionError) as exc:
        raise RuntimeRule('COMMON_RECORD', 'Current combat record must remain strict JSON') from exc


SOURCE_FIELDS=('common_world','combat_runtime_archive','party','world_clock')


def _current_key(session,record,binding):
    if record.get('runtime_version')!='2.2.0':return (),_record_key(record,binding)
    sources={name:session.state.get(name) for name in SOURCE_FIELDS}
    sources['author_initial_source']=(session.state.get('campaign') or {}).get('author_initial_source')
    owners=(session.state,record,record.get('state'),*sources.values())
    active=_lease(session);confirmed=active['confirmed'] if active is not None else None
    if confirmed is not None and confirmed[0] is binding and all(a is b for a,b in zip(confirmed[1],owners)):
        return owners,confirmed[2]
    try:key=(id(binding),fingerprint([record,sources]))
    except (ValueError,TypeError,RecursionError) as exc:
        raise RuntimeRule('COMMON_RECORD','Current combat and world sources must remain strict JSON') from exc
    if active is not None:active['confirmed']=(binding,owners,key)
    return owners,key


def _reuse_current(session,entry,record):
    proof=entry.admission;active=_lease(session)
    if active is None or type(proof) is not _Admission or proof.scope!=_scope(session):return False
    owners,key=_current_key(session,record,entry.binding)
    if proof.key!=key or not all(a is b for a,b in zip(proof.owners,owners)):return False
    from .combat_common_v3.validation_scope import _restore_success
    if not _restore_success(proof.state_success,record['state'],entry.binding.pack):return False
    if active['record_key']!=key:active.update(record_key=key,views={})
    active['entry']=entry
    return True


def _remember_current(session, binding, record):
    active = _lease(session)
    if type(record) is dict and record.get('runtime_version')=='2.2.0':
        owners,key=_current_key(session,record,binding)
        from .combat_common_v3.validation_scope import _capture_success
        success=_capture_success(record['state'],binding.pack,domain='common3.integrity.full_state')
        admitted=_Admission(_scope(session),owners,key,success) if success is not None else None
        entry=SavedBinding(_identity(record),binding,str(binding.pack.directory),admitted)
        session._runtime_binding_cache=entry
        if active is not None:
            if active['record_key']!=key:active.update(record_key=key,views={})
            active['entry']=entry
        return
    if active is not None:
        key = _record_key(record, binding)
        if active['record_key'] != key:
            active.update(record_key=key, views={})


def _require_current(session, binding):
    record = _dispatch().record(session.state)
    active = _lease(session)
    if type(record) is dict and record.get('runtime_version')=='2.2.0':
        entry=getattr(session,'_runtime_binding_cache',None)
        if type(entry) is SavedBinding and entry.binding is binding and _reuse_current(session,entry,record):return record
        record=binding.bridge.require_record(session.state,pack=binding.pack)
        _remember_current(session,binding,record)
        return record
    key = _record_key(record, binding)
    if active is None or active['record_key'] != key:
        # A changed record is always replay-validated, even at the same revision.
        record = binding.bridge.require_record(session.state, pack=binding.pack)
        _remember_current(session, binding, record)
    return record


def _check_files(entry):
    """Retain the admitted identity; cold load owns filesystem/material checks."""
    if entry.binding.descriptor.get("runtime_version") == "2.2.0":
        from .combat_common_v3.installation import verified as verify
    elif entry.binding.descriptor.get("runtime_version") == "2.1.0":
        from .combat_common_v2.installation import verified as verify
    else:
        verify = _v1_verified()
    pack = verify(entry.binding.pack)
    need(str(pack.directory) == entry.directory
         and entry.binding.descriptor['content_pin'] == pack.pin['content_fingerprint'],
         'RUNTIME_CONTENT_MISMATCH', 'The admitted installation identity changed')


def prime(session, binding):
    """Only after a real resolve_new/begin; the next use still revalidates all."""
    record = _dispatch().record(session.state)
    need((_common(record) and binding.descriptor["execution_profile"] == EXECUTION_PROFILE)
         or (_v2(record) and binding.descriptor["execution_profile"] in ("common.dual_space.v2", "common.dual_space.v3")),
         "RUNTIME_CONTENT_MISMATCH", "Only a selected common installation may be retained")
    session._runtime_binding_cache = SavedBinding(_identity(record), binding, str(binding.pack.directory))
    active = _lease(session)
    if _v2(record) and active is not None:
        # The new selection has already passed its real router/physical gate;
        # begin's current result is still checked before each nested use.
        active['entry'] = session._runtime_binding_cache


def for_session(session):
    dispatch = _dispatch()
    record = dispatch.record(session.state)
    world = session.state.get('common_world') or {}
    if record is None and world.get('contract_version') == 'common-world/3':
        selection = {key: world[key] for key in ('runtime_version', 'execution_profile', 'content_pin')}
        selection['spatial_profile'] = 'abstract_space/3'
        active = _lease(session)
        entry = active['entry'] if active is not None else None
        if type(entry) is not SavedBinding or entry.identity != selection:
            entry = getattr(session, '_world_binding_cache', None)
            if type(entry) is SavedBinding and entry.identity == selection:
                _check_files(entry)
                binding = entry.binding
            else:
                binding = _router().resolve_new(selection, host_state=session.state)
                entry = SavedBinding(selection, binding, str(binding.pack.directory))
            session._world_binding_cache = entry
            if active is not None: active['entry'] = entry
        return entry.binding
    if type(record) is dict and record.get('runtime_version')=='2.2.0':
        active=_lease(session)
        entry=(active['entry'] if active is not None else None) or getattr(session,'_runtime_binding_cache',None)
        if type(entry) is SavedBinding and exact(entry.identity,_identity(record)):
            _check_files(entry)
            if _reuse_current(session,entry,record):return entry.binding
            binding=_router().resolve_saved_record(session.state,pack=entry.binding.pack)
        else:binding=_router().resolve_saved_record(session.state)
        _remember_current(session,binding,record)
        return binding
    if _v2(record):
        active = _lease(session)
        local = active is not None
        admitted = active['entry'] if local else None
        if type(admitted) is SavedBinding and exact(admitted.identity, _identity(record)):
            _require_current(session, admitted.binding)
            return admitted.binding
        entry = getattr(session, "_runtime_binding_cache", None)
        if type(entry) is SavedBinding and exact(entry.identity, _identity(record)):
            _check_files(entry)
            binding = _router().resolve_saved_record(session.state, pack=entry.binding.pack)
        else:
            binding = _router().resolve_saved_record(session.state)
            _check_files(SavedBinding(_identity(record), binding, str(binding.pack.directory)))
        session._runtime_binding_cache = SavedBinding(_identity(record), binding, str(binding.pack.directory))
        if local:
            active['entry'] = session._runtime_binding_cache
            # resolve_saved_record just validated this exact outer record.
            _remember_current(session, binding, record)
        return binding
    if not _common(record):
        # Includes absent/unknown/legacy: let the original fixed router decide.
        return dispatch.resolve_saved_record(session.state)
    entry = getattr(session, "_runtime_binding_cache", None)
    if type(entry) is SavedBinding and exact(entry.identity, _identity(record)):
        _check_files(entry)
        binding = dispatch.resolve_runtime_state(record.get("state"), pack=entry.binding.pack)
        # The dispatcher state gate above checks registry, physical closure and
        # current state; the selected bridge also checks the complete outer record.
        binding.bridge.validate_record(record, binding.pack)
    else:
        binding = dispatch.resolve_saved_record(session.state)
        entry = SavedBinding(_identity(record), binding, str(binding.pack.directory))
        _check_files(entry)
    session._runtime_binding_cache = SavedBinding(_identity(record), binding, str(binding.pack.directory))
    return binding


def current_record(session):
    """Reuse successful replay validation only for this exact lock-held record."""
    binding = for_session(session)
    if _v2(_dispatch().record(session.state)):
        return _require_current(session, binding)
    return binding.bridge.require_record(session.state, pack=binding.pack)


def public_view(session, observer=None):
    """Original bridge projection, reused only at one exact record/observer."""
    binding = for_session(session)
    record = _require_current(session, binding)
    state = record['state']
    if observer is not None:
        need(observer in state['actors'], 'OBSERVER_UNKNOWN', 'Unknown observer')
    else:
        observer = next(p['entity_id'] for p in state['combat']['participants'] if p['controller'] == 'player')
    names = (record.get('resource_ledger') or {}).get('party') or {}
    active = _lease(session)
    key = (_current_key(session,record,binding)[1], observer, fingerprint(names))
    if active is not None and key in active['views']:
        return deepcopy(active['views'][key])
    value = binding.bridge.view(state, observer, pack=binding.pack, names=names)
    if active is not None:
        active['views'][key] = deepcopy(value)
    return value


def selected(session, pack):
    """Reuse only the binding this locked Host operation has already admitted."""
    entry = getattr(session, "_runtime_binding_cache", None)
    need(type(entry) is SavedBinding and entry.binding.pack is pack
         and exact(entry.identity, _identity(_dispatch().record(session.state) or {})),
         "RUNTIME_CONTENT_MISMATCH", "Current selected installation does not match the saved battle")
    return entry.binding
