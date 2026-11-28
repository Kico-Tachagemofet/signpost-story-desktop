"""Known map selections and display evidence for the common executor."""
from copy import deepcopy
import json
from service.combat_rules.validator import query_identity
from . import MAP_PROFILE
from .contracts import need

POINT_PREFIX = 'common.map-point:'


def view(state, pack):
    from .perception import layered_view
    return {**layered_view(state, pack), 'scope': state['scope'], 'revision': state['revision']}


def resolve_command(state, pack, command):
    from service.combat_runtime.map_adapter import resolve_point
    result = deepcopy(command)
    field = 'destination' if command.get('action') == 'move' and 'destination' in command else 'point' if 'point' in command else None
    if field is None: return result, []
    need(state['spatial']['profile_id'] == MAP_PROFILE, 'SPATIAL_PROFILE_MISMATCH', 'Point selection requires the actual map mode')
    aid = command.get('actor_id') or state['combat']['selected_actor_id']
    point, supports = resolve_point(view(state, pack), aid, command[field])
    if supports: return None, supports
    result[field] = point
    return result, []


def point_anchor(point):
    return POINT_PREFIX + json.dumps(point, sort_keys=True, separators=(',', ':'), ensure_ascii=True)


def anchor_point(anchor):
    if not isinstance(anchor, str) or not anchor.startswith(POINT_PREFIX): return None
    try: point = json.loads(anchor[len(POINT_PREFIX):])
    except (ValueError, TypeError): return None
    return point if type(point) is dict else None


def point_visible(state, observer_id, point, pack):
    from service.combat_runtime import layered2d, map_adapter
    from service.combat_runtime.common import RuntimeRule
    current = view(state, pack)
    try:
        actual, choices = map_adapter.resolve_point(current, observer_id, point)
        return not choices and actual == point and layered2d.point_visible(current, observer_id, point, pack)
    except RuntimeRule: return False


def feedback(state, pack, command, request_id, observer_id, preview, collected):
    from service.combat_runtime.preview_feedback import render
    current = view(state, pack)
    native = {**preview, 'identity': query_identity(current['scene'], observer_id)}
    return render(current, pack, command, request_id, observer_id, native, collected)
