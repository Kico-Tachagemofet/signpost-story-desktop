"""Read-only display evidence from the exact effect query used by a preview.

The original spatial result remains the sole legality authority. No diagnostic
query, hidden-world lookup, saved state, or visibility-center approximation is
used to produce a marker. An unprovable diagnostic produces no marker.
"""
from contextlib import contextmanager
from contextvars import ContextVar
from copy import deepcopy
from inspect import signature

from service.combat_space.engine import center, effect_result
from service.combat_space.geometry import rounded


_ACTIVE = ContextVar("runtime_preview_feedback", default=None)


@contextmanager
def collect(observer_id):
    collected = {"observer_id": observer_id, "trace": None}
    token = _ACTIVE.set(collected)
    try:
        yield collected
    finally:
        _ACTIVE.reset(token)


class _RayEvidence:
    def __init__(self, compiled):
        self.compiled = compiled
        self.calls = []
        self.failed = False

    def __getattr__(self, name):
        return getattr(self.compiled, name)

    def ray_hits(self, *args, **kwargs):
        # Do not catch, replace, reorder, or repeat the actual rule query.
        hits = self.compiled.ray_hits(*args, **kwargs)
        try:
            bound = signature(self.compiled.ray_hits).bind(*args, **kwargs)
            bound.apply_defaults()
            self.calls.append({"a": tuple(bound.arguments["a"]),
                               "b": tuple(bound.arguments["b"]),
                               "channel": bound.arguments["channel"],
                               "hits": deepcopy(hits)})
        except Exception:
            self.failed = True
        return hits


def effect_query(compiled, request):
    collected = _ACTIVE.get()
    if collected is None:
        return effect_result(compiled, request)
    collected["trace"] = None
    proxy = _RayEvidence(compiled)
    result = effect_result(proxy, request)
    try:
        if not proxy.failed and len(proxy.calls) == 1:
            collected["trace"] = {"compiled": compiled, "identity": deepcopy(compiled.identity),
                                  "request": deepcopy(request), "result": deepcopy(result),
                                  "ray": proxy.calls[0]}
    except Exception:
        collected["trace"] = None
    return result


def _observation(known, entity_id):
    return next((o for o in known["entity_observations"] if o["entity_id"] == entity_id), None)


def _point2(position):
    return {key: position[key] for key in ("x_u", "y_u", "layer_id")}


def _selection(state, pack, command, preview, observer_id):
    actor_id = command.get("actor_id") or state["combat"]["selected_actor_id"]
    if actor_id != observer_id:
        return None
    known = next(k for k in state["scene"]["knowledge"] if k["observer_id"] == observer_id)
    own = _observation(known, actor_id)
    if own is None or own["visibility"] != "current":
        return None
    origin = own["last_known_position"]
    action = command.get("action")
    target_current = True
    if action == "move":
        purpose, target = "move_intent", command.get("destination")
    elif action in ("cast", "spell"):
        purpose = ("teleport_destination" if pack.operation(preview["definition_id"]) == "misty_step"
                   else "spell_aim")
        target = command.get("point") or command.get("destination")
        if target is None:
            observed = _observation(known, command.get("target_id"))
            if observed is None:
                return None
            target_current = observed["visibility"] == "current"
            target = deepcopy(observed["last_known_position"])
            target["z_u"] += observed["last_known_footprint"]["height_u"] // 2
            target["surface_id"] = None
    else:
        return None
    if not target or origin["layer_id"] != target.get("layer_id"):
        return None
    return {"known": known, "own": own, "target": target, "target_current": target_current,
            "line": {"purpose": purpose, "origin": _point2(origin), "target": _point2(target)}}


def _blocker(state, preview, selection, collected, observer_id):
    trace = collected.get("trace") if collected else None
    if (not trace or preview["legal"] or not preview["reasons"] or
            preview["reasons"][0]["code"] != "KNOWN_BLOCKED" or
            selection["line"]["purpose"] != "spell_aim" or not selection["target_current"]):
        return None
    compiled, ray = trace["compiled"], trace["ray"]
    expected = {"type": "line_of_effect", "actor_id": observer_id,
                "target": selection["target"], "penetration_rule_id": "runtime.solid.v1"}
    own = selection["own"]
    own_entity = {"position": own["last_known_position"], "footprint": own["last_known_footprint"]}
    if (compiled.observer_id != observer_id or trace["identity"] != preview["identity"] or
            trace["request"] != expected or trace["result"] != {"type": "line_of_effect", "clear": False} or
            ray["channel"] != "effect" or ray["a"] != center(own_entity) or
            ray["b"] != tuple(selection["target"][k] for k in ("x_u", "y_u", "z_u")) or not ray["hits"]):
        return None
    t, object_id, kind = ray["hits"][0]
    if not 0 <= t <= 1:
        return None
    metadata, known = state.get("map_runtime") or {}, selection["known"]
    knowledge = "known_map"
    if kind == "obstacle":
        if object_id not in compiled.obstacles:
            return None
        labels, fallback = metadata.get("obstacle_labels", {}), "已知障碍"
        door = next((d for d in compiled.world["doors"] if d["obstacle_id"] == object_id), None)
        if door is not None:
            observed = next((o for o in known["door_observations"]
                             if o["door_id"] == door["door_id"] and o["last_known_state"] == door), None)
            if observed is None or observed["visibility"] not in ("current", "remembered"):
                return None
            kind, knowledge, fallback = "door", observed["visibility"], "已知门"
    elif kind == "object":
        observed = next((o for o in known["object_observations"] if o["object_id"] == object_id), None)
        if (object_id not in compiled.objects or observed is None or
                observed["last_known_state"] != compiled.objects[object_id] or
                observed["visibility"] not in ("current", "remembered")):
            return None
        knowledge = observed["visibility"]
        labels, fallback = metadata.get("object_labels", {}), "已知物件"
    elif kind == "floor":
        if object_id not in compiled.surfaces:
            return None
        labels, fallback = metadata.get("surface_labels", {}), "已知楼板"
    else:
        return None
    label = labels.get(object_id)
    label = label if isinstance(label, str) and label.strip() else fallback
    a, b = ray["a"], ray["b"]
    return {"point": {"x_u": rounded(a[0] + t * (b[0] - a[0])),
                      "y_u": rounded(a[1] + t * (b[1] - a[1])),
                      "layer_id": selection["line"]["origin"]["layer_id"]},
            "kind": kind, "label": label, "knowledge": knowledge}


def render(state, pack, command, request_id, observer_id, preview, collected=None):
    """Display-only envelope. Diagnostic failures cannot change the preview."""
    result = {"format_version": "1.0.0", "request_id": request_id, "scope": deepcopy(state["scope"]),
              "combat_id": state["combat"]["combat_id"], "observer_id": observer_id,
              "based_on_revision": preview["based_on_revision"], "preview_id": preview["preview_id"],
              "intent_fingerprint": preview["intent_fingerprint"], "line": None, "blocker": None,
              "explanation": None}
    if not preview["legal"] and preview["reasons"]:
        reason = preview["reasons"][0]
        result["explanation"] = {"code": reason["code"], "message": reason["message"]}
    try:
        selection = _selection(state, pack, command, preview, observer_id)
        if selection is not None:
            result["line"] = selection["line"]
            result["blocker"] = _blocker(state, preview, selection, collected, observer_id)
            if result["blocker"] is not None:
                result["explanation"]["message"] = "按已知地图，这条效果线被「%s」挡住。" % result["blocker"]["label"]
    except Exception:
        result["blocker"] = None
    return result
