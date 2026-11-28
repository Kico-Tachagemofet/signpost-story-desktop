"""Original effect helper calling convention over the common event authority."""
from .. import state as common


def roll(state, receipt, frame, key, phase_name, spec, provider):
    result, ref = common.roll(state, receipt, frame, key, spec, provider, phase=phase_name)
    frame['roll_ids'][key] = ref
    return result


def phase(state, receipt, frame, name):
    common.emit(state, receipt['action_id'], frame['intent']['request_id'], {
        'type': 'phase_completed', 'actor_id': frame['intent']['actor_id'], 'action_id': frame['action_id'], 'phase': name}, receipt=receipt, phase=name)
