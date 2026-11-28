"""Suspend the existing action frame after its real save, before its result."""
from .contracts import need


class PendingSave(Exception):
    """Internal control transfer; the original action frame remains authority."""


def total(state, receipt, frame, target_id, roll_ref, ability, dc, pack=None):
    if state.get('_world_owner'):
        from .world_frames import save_total
        return save_total(state,receipt,frame,target_id,roll_ref,ability,dc,pack)
    from . import selected_abilities
    raw = state['random_facts'][roll_ref]['outcome']
    need(raw['method'] == 'd20', 'ROLL_METHOD', 'A saving throw retains its real numerical d20')
    # Older installations have no grant producer and keep their original path.
    if selected_abilities.token(state, target_id) is not None:
        frame['resolution']['pending_save'] = {'target_id': target_id, 'roll_ref': roll_ref,
            'ability': ability, 'dc': dc}
        from .stages import _open
        # The pack is supplied by drive while this original kernel executes.
        need(pack is not None, 'INSTALLATION_REQUIRED', 'The actual save kernel must pass its installed pack')
        if _open(state, receipt, frame, 'bardic_save', 'before_save_result', pack): raise PendingSave()
    frame['resolution'].pop('pending_save', None)
    return raw['total'] + selected_abilities.adjustment(state, roll_ref)
