"""Only common effect ports used by the selected original source helpers."""
from .. import effects as common


def heal(state, receipt, frame, target, amount):
    return common.heal(state, receipt, frame, target, amount)


def active_effects(state, target, effect_id):
    return [effect for effect in state['effects'].values() if effect['status'] == 'active'
            and effect['target_id'] == target and effect.get('recipe_key') == effect_id]
