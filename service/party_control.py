"""Saved actor control and authored-seat mapping.

Explicit saved control wins. Old games without ``party_source`` keep the
engine's established auto projection for seeded/boolean-auto units while
rejecting forged unassigned units as ``view_only``; opening an existing save
never changes who acts. Authored world data uses fixed seat names; this module
maps an actual party's seat order to those names without granting anything by
display name.
"""
from copy import deepcopy

CONTROLLERS = frozenset(("player", "autonomous_player", "hostile_ai", "view_only"))
V3_CONTROLLERS = frozenset(("player", "autonomous_player", "hostile_ai"))
PLAYER_NAME = "Ada"
CANONICAL_NAMES = ("Ada", "Leon")
CONTROL_TO_ENGINE = {"human": "player", "autonomous": "autonomous_player"}


def _party(state):
    return state.get("party") if isinstance(state, dict) else None


def _members(state):
    source = (state or {}).get("party_source") if isinstance(state, dict) else None
    return (source or {}).get("members") or {}


def _control_mode(value):
    if isinstance(value, dict):
        value = value.get("mode") or value.get("controller")
    return value if value in ("human", "autonomous", "scripted", "observe") else None


def roster(state):
    """Saved actor rows in seat order; no action is granted by a display name."""
    from . import engine_ops
    party = _party(state) or {}
    members = _members(state)
    seeded = engine_ops.dnd_hub.DEFAULTS["party"]
    legacy = None
    rows = []
    for index, (name, unit) in enumerate(party.items()):
        if not isinstance(unit, dict) or not isinstance(unit.get("entity_id"), str):
            continue
        member = members.get(unit["entity_id"]) or {}
        if "controller" in unit or "control" in unit:
            raw = unit["controller"] if "controller" in unit else unit["control"]
            if isinstance(raw, dict):
                raw = raw.get("controller") or raw.get("mode")
            if isinstance(raw, str) and raw in CONTROLLERS:
                control = raw
                source = "party.controller" if "controller" in unit else "party.control"
            else:
                control, source = "view_only", "party.control_unresolved"
        elif members:
            mode = _control_mode(member.get("control"))
            mapped = CONTROL_TO_ENGINE.get(mode) if mode is not None else None
            if mapped is not None:
                control, source = mapped, "party_source.control"
            else:
                control, source = "view_only", "party_source.unresolved"
        else:
            if type(unit.get("auto")) is bool:
                control = "autonomous_player" if unit["auto"] else "player"
                source = "legacy.auto"
            elif name in seeded and unit.get("entity_id") == seeded[name].get("entity_id"):
                if legacy is None:
                    compatible = {k: v for k, v in party.items() if isinstance(v, dict)
                                  and k in seeded and v.get("entity_id") == seeded[k].get("entity_id")}
                    legacy = {row.get("entity_id"): row for row in engine_ops.state_slice(
                        {"party": compatible}, ("party",), revision=0, scene=None)["party"]}
                resolved = legacy.get(unit["entity_id"])
                if resolved is not None:
                    control = "autonomous_player" if bool(resolved.get("auto")) else "player"
                    source = "legacy.auto"
                else:
                    control, source = "view_only", "unassigned"
            else:
                control, source = "view_only", "unassigned"
        rows.append({"actor_id": unit["entity_id"], "name": name,
                     "seat": member.get("seat") or f"seat-{index + 1}",
                     "control": control, "can_control": control == "player",
                     "can_view": unit.get("public_view") is not False,
                     "control_source": source})
    return rows


def controller(party, actor_id, *, state=None):
    """Engine controller for one saved actor, preserving old saved semantics."""
    if state is None:
        state = {"party": party}
    return next((row["control"] for row in roster(state) if row["actor_id"] == actor_id), "view_only")


def member(state, actor_id=None, *, companion=False):
    rows = roster(state)
    if actor_id is None:
        wanted = "autonomous_player" if companion else "player"
        candidates = [row for row in rows if row["control"] == wanted]
        # Old default-player calls keep their first authoritative manual seat.
        # A companion request must identify its actor when several can answer.
        if candidates and (not companion or len(candidates) == 1):
            return candidates[0]
        return None
    return next((row for row in rows if row["actor_id"] == actor_id), None)


def autonomous_actors(state, links=None):
    """Actual engine-controlled companions in ledger order.

    ``links`` is the runtime ledger's entity_id -> party-name map. When absent,
    saved party units are inspected directly.
    """
    rows = roster(state)
    if links:
        order = {actor_id: name for actor_id, name in links.items()}
        rows = [row for row in rows if row["actor_id"] in order]
    return [row for row in rows if row["control"] == "autonomous_player"]


def v3_controller(mode_or_control):
    """The closed v3 vocabulary; unsupported control never becomes autonomy."""
    if mode_or_control in V3_CONTROLLERS:
        return mode_or_control
    mode = _control_mode(mode_or_control)
    if mode in CONTROL_TO_ENGINE:
        return CONTROL_TO_ENGINE[mode]
    raise ValueError("v3 不支持的控制方式：%r" % (mode_or_control,))


def canonical_names(keys):
    """Authored names in the fixed seat order (Ada then Leon), rest sorted."""
    keys = [str(key) for key in (keys or [])]
    known = [name for name in CANONICAL_NAMES if name in keys]
    return known + sorted(key for key in keys if key not in CANONICAL_NAMES)


def canonical_map(actual_names, canonical):
    """Pair actual seats to authored seats by order, never by display name."""
    actual = [str(name) for name in (actual_names or [])]
    canonical = list(canonical or [])
    return {name: canonical[index] for index, name in enumerate(actual[:len(canonical)])}


def canonical_for(name, mapping):
    return (mapping or {}).get(name, name)


def clear_party(state):
    """New-game default party removal; only used before the first commit."""
    if not isinstance(state, dict):
        return state
    state["party"] = {}
    inventory = state.setdefault("inventory", {})
    inventory["gold"] = 0
    inventory["items"] = {}
    inventory["xp"] = {}
    meta = state.setdefault("meta", {})
    meta["entity_seq"] = 0
    return state


def install_party(state, party, party_source):
    """Replace the default party with one already-instantiated authored party."""
    state["party"] = deepcopy(party)
    state["party_source"] = deepcopy(party_source)
    state.setdefault("inventory", {})["xp"] = {
        name: int((unit.get("xp") if isinstance(unit, dict) else 0) or 0)
        for name, unit in party.items()}
    return state


def public_body(unit):
    conditions = unit.get("conditions") or {}
    return {"hp": unit.get("hp"), "max_hp": unit.get("max"), "temp_hp": unit.get("temp_hp", 0),
            "conditions": list(conditions) if isinstance(conditions, (dict, list)) else [],
            **{key: deepcopy(unit[key]) for key in ("down", "dead") if key in unit}}
