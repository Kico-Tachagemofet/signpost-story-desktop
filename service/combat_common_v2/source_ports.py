"""Small fixed adapters around the existing selected-spell/reaction algorithms."""
from types import FunctionType
from copy import deepcopy
from service.combat_runtime import engine as source
from .ports import state as state_port, effects as effect_port
from .contracts import need

_globals = dict(source.__dict__)
_globals.update(__package__='service.combat_common_v2.ports', __spec__=None, roll=state_port.roll,
                phase=state_port.phase, effects=effect_port)
_simple = FunctionType(source._simple_effect.__code__, _globals, 'selected_simple_effect', source._simple_effect.__defaults__)
_hit = FunctionType(source._hit.__code__, _globals, 'selected_attack_hit', source._hit.__defaults__)
assert _simple.__code__ is source._simple_effect.__code__ and _hit.__code__ is source._hit.__code__


def view(frame):
    return {**frame, **frame['resolution'], 'step': frame['step']}


def simple(state, receipt, frame, frames, pack, provider):
    need(frame['operation'] in ('family.restore_hp', 'dissonant_whispers', 'cutting_words', 'uncanny_dodge'),
         'MISSING_RESOLVER', 'Only these installed original source helper branches are admitted')
    value = view(frame)
    _simple(state, receipt, value, [view(f) for f in frames[:-1]] + [value], pack, provider)
    frame['step'] = value['step']
    frame['resolution'].update({key: deepcopy(value[key]) for key in frame['resolution']})


def hit(state, frame):
    from .capability_rules import held
    if frame['resolution']['attack_result']['method'] == 'd20' and held(state, frame['intent']['target']['entity_ids'][0]):
        return True
    return _hit(state, view(frame))


def source_code_identity():
    from .ports.families import execute_restore_hp
    from service.combat_runtime.families import execute_restore_hp as original
    return {'simple_effect': _simple.__code__ is source._simple_effect.__code__,
            'attack_hit': _hit.__code__ is source._hit.__code__, 'restore_hp': execute_restore_hp.__code__ is original.__code__}
