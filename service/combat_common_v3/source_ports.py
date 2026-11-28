"""Small fixed adapters around the existing selected-spell/reaction algorithms."""
from types import FunctionType
from copy import deepcopy
from service.combat_runtime import engine as source
from .ports import state as state_port, effects as effect_port
from .contracts import need

_globals = dict(source.__dict__)
_globals.update(__package__='service.combat_common_v3.ports', __spec__=None, roll=state_port.roll,
                phase=state_port.phase, effects=effect_port)
_simple = FunctionType(source._simple_effect.__code__, _globals, 'selected_simple_effect', source._simple_effect.__defaults__)
_hit = FunctionType(source._hit.__code__, _globals, 'selected_attack_hit', source._hit.__defaults__)
assert _simple.__code__ is source._simple_effect.__code__ and _hit.__code__ is source._hit.__code__


def view(frame):
    return {**frame, **frame['resolution'], 'step': frame['step']}


def simple(state, receipt, frame, frames, pack, provider):
    need(frame['operation'] in ('family.restore_hp', 'dissonant_whispers', 'cutting_words', 'uncanny_dodge'),
         'MISSING_RESOLVER', 'Only these installed original source helper branches are admitted')
    from .selected_abilities import enabled
    if frame['operation'] == 'dissonant_whispers' and enabled(pack):
        from .state import roll
        from .selected_saves import total
        from .contracts import make, identity
        aid, tid = frame['intent']['actor_id'], frame['intent']['target']['entity_ids'][0]
        body = state['actors'][tid]['body']; dc = state['actors'][aid]['body']['spell_save_dc']
        value, ref = roll(state, receipt, frame, 'save', {'method': 'd20', 'modifier': body['save_modifiers'].get('wis', body['abilities']['wis'])}, provider, phase='source_save')
        success = total(state, receipt, frame, tid, ref, 'wis', dc, pack) >= dc or 'deafened' in body['conditions']
        damage, damage_ref = roll(state, receipt, frame, 'damage', {'method': 'dice', 'notations': [str(frame['intent']['choices']['spell_slot']['level'] + 2) + 'd6']}, provider, phase='damage_roll')
        frame['resolution']['save_success'] = success
        frame['resolution']['packets'] = [make('CommonDamagePacket', damage_id=identity('common.damage', [frame['action_id'], tid]),
            source_actor_id=aid, target_id=tid, amount=damage['total'] // (2 if success else 1), raw_amount=damage['total'],
            damage_type='psychic', critical=False, source_roll_refs=[damage_ref], attack_roll_ref=None,
            damage_scale={'numerator': 1, 'denominator': 2 if success else 1}, packet_binding={'type': 'action_packet', 'ordinal': 0}, reductions=[])]
        frame['step'] = 'damage_reactions'
        return
    value = view(frame)
    _simple(state, receipt, value, [view(f) for f in frames[:-1]] + [value], pack, provider)
    frame['step'] = value['step']
    frame['resolution'].update({key: deepcopy(value[key]) for key in frame['resolution']})


def hit(state, frame):
    from .capability_rules import held
    if frame['resolution']['attack_result']['method'] == 'd20' and held(state, frame['intent']['target']['entity_ids'][0]):
        return True
    value = view(frame)
    if value['attack_result']['method'] == 'd20':
        from .selected_abilities import adjustment
        value['attack_result'] = {**value['attack_result'], 'total': value['attack_result']['total'] + adjustment(state, value['roll_ids']['attack'])}
    return _hit(state, value)


def source_code_identity():
    from .ports.families import execute_restore_hp
    from service.combat_runtime.families import execute_restore_hp as original
    return {'simple_effect': _simple.__code__ is source._simple_effect.__code__,
            'attack_hit': _hit.__code__ is source._hit.__code__, 'restore_hp': execute_restore_hp.__code__ is original.__code__}
