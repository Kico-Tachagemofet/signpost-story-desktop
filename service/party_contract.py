# -*- coding: utf-8 -*-
"""D2 party composition and control contract.

The party is N members, not a fixed two-person shape. Every member has its own
control mode and permissions derived from that mode/controller identity; display
names never grant or remove control. Scenario roles (pc_a/pc_b) are content
roles assigned by seat, not permission or identity.
"""
from copy import deepcopy
import uuid

from . import character_instance

PARTY_SCHEMA = "dnd.party/1"
PARTY_SPEC_SCHEMA = "dnd.party-spec/1"
CONTROL_MODES = ("human", "autonomous", "scripted", "observe")
LEGACY_CONTROL = {"human": "player", "autonomous": "autonomous_player",
                  "scripted": "scripted", "observe": "view_only"}


class PartyContractError(ValueError):
    def __init__(self, code, detail, *, fields=None):
        super().__init__(detail)
        self.code = code
        self.detail = detail
        self.fields = fields or [detail]


def _fail(code, detail, fields=None):
    raise PartyContractError(code, detail, fields=fields or [detail])


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _is_int(value):
    return type(value) is int and not isinstance(value, bool)


def _name_key(name):
    return " ".join(str(name or "").strip().casefold().split())


def module_shape(module_id):
    return {"module_id": module_id, "party_shape": "open",
            "required_pcs": None, "roles": []}


MAX_PARTY_PCS = 4


def party_support(module_id, count):
    if count < 1:
        return {"supported": False, "shape": module_shape(module_id),
                "reason": "队伍至少需要一名 PC。"}
    if count > MAX_PARTY_PCS:
        return {"supported": False, "shape": module_shape(module_id),
                "reason": f"队伍最多支持 {MAX_PARTY_PCS} 名角色。"}
    return {"supported": True, "shape": module_shape(module_id), "reason": None}


def party_order(state):
    party = state.get("party") or {}
    saved = (state.get("party_source") or {}).get("order") or []
    return list(dict.fromkeys([name for name in saved if name in party] + list(party)))


def is_autonomous(state, name):
    unit = (state.get("party") or {}).get(name) or {}
    members = (state.get("party_source") or {}).get("members") or {}
    source = members.get(unit.get("entity_id")) or {}
    control = (source.get("control") or {}).get("mode") or unit.get("controller")
    if control:
        return control not in ("human", "player")
    if "auto" in unit:
        return bool(unit["auto"])
    return name != next(iter(party_order(state)), None)


def primary_actor(state):
    order = party_order(state)
    return next((name for name in order if not is_autonomous(state, name)), order[0] if order else None)


def derive_permissions(mode, controller_id, local_controller_id):
    if mode == "human":
        if controller_id == local_controller_id:
            return ["act", "move", "roll", "edit_sheet", "view_private"]
        return ["view_private"]
    if mode == "autonomous":
        return ["engine_act", "view_private"]
    if mode == "scripted":
        return ["scripted_act", "view_public"]
    return ["view_public"]


def normalize_control(control, *, local_controller_id="local-owner"):
    control = control or {}
    if not isinstance(control, dict):
        _fail("PARTY_CONTROL_INVALID", "控制方式必须是对象。")
    mode = control.get("mode") or control.get("controller")
    if mode not in CONTROL_MODES:
        _fail("PARTY_CONTROL_INVALID", f"控制模式必须是 {CONTROL_MODES}。",
              fields=[f"control.mode={mode!r}"])
    controller_id = control.get("controller_id")
    if not _text(controller_id):
        controller_id = {"human": local_controller_id, "autonomous": "engine",
                         "scripted": "module", "observe": "observer"}[mode]
    return {"mode": mode, "controller_id": controller_id,
            "permissions": derive_permissions(mode, controller_id, local_controller_id)}


def control_to_legacy(control):
    mode = (control or {}).get("mode")
    return LEGACY_CONTROL.get(mode, "view_only")


def _member_summary(member):
    instance = member["instance"]
    first = (instance.get("build") or {}).get("classes") or [{}]
    first = first[0]
    return {
        "instance_id": instance["instance_id"],
        "character_id": instance.get("character_id"),
        "name": instance["identity"]["name"],
        "level": first.get("level"),
        "class": first.get("class"),
        "subclass": first.get("subclass"),
        "race": (instance.get("build") or {}).get("race"),
        "summary": (instance.get("support") or {}).get("summary"),
        "technical": deepcopy((instance.get("support") or {}).get("technical") or {}),
        "control": deepcopy(member["control"]),
    }


def _scenario_roles(shape, count, role_map=None):
    roles = shape.get("roles") or []
    valid_seats = {f"seat-{index + 1}" for index in range(count)}
    mapping = {}
    if count == len(roles):
        for index, role in enumerate(roles):
            mapping[role] = f"seat-{index + 1}"
    if role_map:
        if not isinstance(role_map, dict):
            _fail("PARTY_SCENARIO_INVALID", "scenario.role_map 必须是对象。")
        used_seats = set()
        for role, seat_id in role_map.items():
            if role not in roles:
                _fail("PARTY_SCENARIO_INVALID", f"未知场景角色：{role!r}")
            if not _text(seat_id) or seat_id not in valid_seats:
                _fail("PARTY_SCENARIO_INVALID", f"role_map 的 seat_id 不存在：{seat_id!r}")
            if seat_id in used_seats:
                _fail("PARTY_SCENARIO_INVALID", f"多个场景角色不能映射到同一席位：{seat_id!r}")
            used_seats.add(seat_id)
            mapping[role] = seat_id
    return mapping


def normalize_party(party, *, module_id=None, local_controller_id="local-owner",
                    party_id=None):
    if not isinstance(party, dict):
        _fail("PARTY_INVALID", "队伍必须是对象。")
    members = party.get("members")
    if not isinstance(members, list) or not members:
        _fail("PARTY_INVALID", "队伍至少需要一名成员。")
    scenario = party.get("scenario")
    if scenario is None:
        scenario = {}
    if not isinstance(scenario, dict):
        _fail("PARTY_SCENARIO_INVALID", "scenario 必须是对象。")
    module_id = module_id or scenario.get("module_id")
    shape = module_shape(module_id)
    normalized = []
    seen_instances = set()
    seen_names = set()
    for index, member in enumerate(members):
        if not isinstance(member, dict):
            _fail("PARTY_INVALID", f"members[{index}] 必须是对象。")
        instance = member.get("instance")
        try:
            instance = character_instance.normalize_instance(instance)
        except character_instance.CharacterInstanceError as exc:
            _fail(exc.code, exc.detail, fields=exc.fields)
        instance_id = instance["instance_id"]
        name_key = _name_key(instance["identity"]["name"])
        if instance_id in seen_instances:
            _fail("PARTY_DUPLICATE_INSTANCE", f"队伍里有重复实例：{instance_id}")
        if name_key in seen_names:
            _fail("PARTY_DUPLICATE_NAME", f"队伍里有重名角色：{instance['identity']['name']}")
        seen_instances.add(instance_id)
        seen_names.add(name_key)
        control = normalize_control(member.get("control"), local_controller_id=local_controller_id)
        normalized.append({"instance": instance, "control": control})
    count = len(normalized)
    support = party_support(module_id, count)
    seats = []
    for index, member in enumerate(normalized):
        role = None
        if shape.get("roles") and count == len(shape["roles"]):
            role = shape["roles"][index]
        seats.append({"seat_id": f"seat-{index + 1}",
                      "instance_id": member["instance"]["instance_id"],
                      "order": index, "scenario_role": role})
    role_map = _scenario_roles(shape, count, scenario.get("role_map") if shape["roles"] else None)
    if role_map:
        for seat in seats:
            seat["scenario_role"] = next((role for role, seat_id in role_map.items()
                                          if seat_id == seat["seat_id"]), None)
    return {
        "schema": PARTY_SCHEMA,
        "party_id": party_id or party.get("party_id") or ("party-" + uuid.uuid4().hex),
        "members": normalized,
        "seats": seats,
        "scenario": {"module_id": module_id, "party_shape": shape["party_shape"],
                     "role_map": role_map},
        "support": {
            "supported": support["supported"], "reason": support["reason"],
            "module": shape,
            "members": [_member_summary(member) for member in normalized],
        },
        "provenance": deepcopy(party.get("provenance") or {"source": "party-composer"}),
    }


def preview(spec, resolver, *, module_id=None, local_controller_id="local-owner"):
    """Resolve source descriptors and return a party preview without writing."""
    if not isinstance(spec, dict):
        return {"ok": False, "code": "PARTY_SPEC_INVALID", "error": "队伍选择必须是对象。",
                "fields": ["party"]}
    members = spec.get("members")
    if not isinstance(members, list) or not members:
        return {"ok": False, "code": "PARTY_SPEC_INVALID", "error": "队伍至少需要一名成员。",
                "fields": ["members"]}
    module_id = module_id or spec.get("module_id")
    resolved = []
    try:
        for index, member in enumerate(members):
            if not isinstance(member, dict):
                _fail("PARTY_SPEC_INVALID", f"members[{index}] 必须是对象。")
            source = member.get("source")
            if not isinstance(source, dict):
                _fail("PARTY_SPEC_INVALID", f"members[{index}] 缺 source。")
            instance = resolver(source)
            resolved.append({"instance": instance, "control": member.get("control")})
        party = normalize_party({"members": resolved, "scenario": spec.get("scenario") or {}},
                                module_id=module_id,
                                local_controller_id=local_controller_id)
        return {"ok": True, "party": party, "support": party["support"],
                "schema": "dnd.party-preview/1"}
    except PartyContractError as exc:
        return {"ok": False, "code": exc.code, "error": exc.detail, "fields": exc.fields}
    except ValueError as exc:
        code = getattr(exc, "code", "PARTY_PREVIEW_INVALID")
        detail = getattr(exc, "detail", str(exc))
        return {"ok": False, "code": code, "error": detail,
                "fields": getattr(exc, "fields", [detail])}


def legacy_spec(value):
    """Old clients sent None/{"note":...}; only a real party spec is new."""
    if value is None:
        return None
    if not isinstance(value, dict):
        _fail("PARTY_SPEC_INVALID", "party_spec 必须是对象或空。")
    if value.get("schema") == PARTY_SPEC_SCHEMA or value.get("members"):
        return value
    return None
