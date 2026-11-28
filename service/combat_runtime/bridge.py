"""K3-B：把隔离执行器接到宿主存档边界（服务层，不碰 K5 前端）。

宿主仍是唯一存档权威：运行态完整挂在 `state["combat_runtime"]["state"]` 里，
随 `dnd_hub.save_to`、快照、分支恢复一起走同一条 `_commit` 管线。本模块只做三件事：

1. 用真实 BP-A/BP-B/BQ 指纹加载不可变运行安装，并把版本显式钉进记录；
2. 从宿主 `party`（现用两人）与真实 statblock 构造运行态角色、几何和初始快照；
3. 把 HTTP 的封闭动作描述翻译成 `ActionIntent`，交同一个执行入口 preview/submit/respond。

旧局没有 `combat_runtime` 记录，仍走旧的 engine_ops 战斗；本模块不读也不写旧战斗字段。
"""
from copy import deepcopy
from datetime import datetime
import threading

from service.combat_rules import CONTRACT_VERSION, SPATIAL_CONTRACT_VERSION
from service.combat_rules.bp_b import resources as bp
from service.combat_rules.bp_b.budget import make_intent
from service.combat_rules.validator import fingerprint
from service.combat_rules.validator import read_json, ROOT, query_identity
from service.engine_ops import PLAYER_NAME

from . import RUNTIME_VERSION, weapons
from .actors import creature_actor, pc_actor
from .common import require, identity, RuntimeRule
from .engine import drain_start_hooks, respond as engine_respond, submit as engine_submit, preview as engine_preview
from .installation import build_installation
from .lifecycle import control as lifecycle_control, new_state
from .movement import entity
from .projection import reaction_summary, view as project_view
from .randomness import EngineRandom
from .state import current_receipt
from .map_adapter import resolve_command, SHIP_SCENARIO, surveyed_scene, layered_scene, refresh_observations
from service.combat_content.maps.stormwreck_v1.layered2d import SHIP as LAYERED_SHIP, TRAINING as MECHANISM_TRAINING
from .physical_profiles import pc_template, creature_template

# 现用两人的属性键在旧卡里是中文；映射到闭合 profile 的英文键。
ABILITY_KEYS = {"力量": "str", "敏捷": "dex", "体质": "con", "智力": "int", "感知": "wis", "魅力": "cha"}
SAVE_KEYS = ABILITY_KEYS
RACE_MAP = {"Half-Elf": ("半精灵", None), "High Elf": ("精灵", "高等精灵"), "Human": ("人类", None),
            "Wood Elf": ("精灵", "木精灵"), "Drow": ("精灵", "黑暗精灵"), "Half-Orc": ("半兽人", None),
            "Tiefling": ("提夫林", None), "Halfling": ("半身人", None), "Dwarf": ("矮人", None),
            "Gnome": ("侏儒", None), "Dragonborn": ("龙裔", None)}
ENGLISH_SUBRACE = {english: translated for english, (_, translated) in RACE_MAP.items() if translated}
CASTING_ABILITY = {"魅力": "cha", "智力": "int", "感知": "wis", "力量": "str", "敏捷": "dex", "体质": "con",
                   "cha": "cha", "int": "int", "wis": "wis", "str": "str", "dex": "dex", "con": "con"}
CLASS_CASTING = {"Bard": "cha", "Sorcerer": "cha", "Warlock": "cha", "Paladin": "cha",
                 "Wizard": "int", "Artificer": "int", "Cleric": "wis", "Druid": "wis", "Ranger": "wis"}
CONDITION_KEYS = {"中毒": "poisoned", "恐慌": "frightened", "倒地": "prone", "失能": "incapacitated",
                  "昏迷": "unconscious", "麻痹": "paralyzed", "目盲": "blinded", "耳聋": "deafened",
                  "擒抱": "grappled", "束缚": "restrained", "震慑": "stunned"}
# 服务层 B1 的隔离训练场（真实地图由 K4C/K5 接）；坐标单位 = 1/1000 ft。
DEFAULT_POSITIONS = {"Ada": (5000, 20000, 0), "Leon": (5000, 30000, 0)}
DEFAULT_ENEMY_POSITION = (40000, 20000, 0)
ARENA_POLYGON = ((0, 0), (90000, 0), (90000, 50000), (0, 50000))

_PACK = None
_PACK_LOCK = threading.Lock()


def installation(saved_pin=None):
    """加载本进程唯一的不可变运行安装；saved_pin 与当前安装不符时明确拒绝。"""
    global _PACK
    with _PACK_LOCK:
        if _PACK is None:
            _PACK = build_installation()
        pack = _PACK
    if saved_pin is not None and saved_pin != pack.pin["content_fingerprint"]:
        raise RuntimeRule("RUNTIME_CONTENT_MISMATCH",
                          "这局保存的运行内容版本 %s 与当前安装 %s 不同；旧运行局不偷偷换版本"
                          % (saved_pin, pack.pin["content_fingerprint"]))
    return pack


def provider(host):
    """宿主可注入固定随机源（隔离冒烟）；生产走现有骰子/茭杯子进程。"""
    return getattr(host, "runtime_random", None) or EngineRandom()


def record(state):
    value = state.get("combat_runtime")
    return value if isinstance(value, dict) else None


def require_record(state):
    value = record(state)
    require(value is not None, "NO_RUNTIME_COMBAT", "这一局没有按新版本开的战斗；旧局继续走 legacy 引擎")
    require(value["runtime_version"] == RUNTIME_VERSION, "RUNTIME_VERSION_MISMATCH",
            "保存的运行版本 %s 与当前 %s 不同" % (value["runtime_version"], RUNTIME_VERSION))
    installation(value["content_pin"])
    return value


def runtime_state(state):
    return require_record(state)["state"]


def active(state):
    value = record(state)
    return bool(value is not None and value["state"]["combat"]["phase"] != "ended")


def observer(state, requested=None):
    """Default: the single human seat (`controller == player`), never the currently
    selected companion.  `requested` exists only for trusted in-process callers
    (probes, fixtures); the HTTP surface never forwards a client observer."""
    value = runtime_state(state)
    if requested:
        require(requested in value["actors"], "OBSERVER_UNKNOWN", "观察者必须是场上角色的 entity_id")
        return requested
    for participant in value["combat"]["participants"]:
        if participant["controller"] == "player":
            return participant["entity_id"]
    for actor_id, actor in value["actors"].items():
        if actor["source"]["kind"] == "pc":
            return actor_id
    raise RuntimeRule("OBSERVER_UNKNOWN", "这场战斗没有玩家角色")


def battle_outcome(state):
    """Ordinary victory/defeat from authoritative bodies; policy, not REST."""
    c = state["combat"]
    if c["phase"] == "ended":
        return None
    party, foes = [], []
    for participant in c["participants"]:
        (party if participant["faction_id"] == "party" else foes).append(participant["entity_id"])

    def down(actor_id):
        body = state["actors"][actor_id]["body"]
        return bool(body["death"]["dead"] or body["hp"] == 0)

    if foes and all(down(actor_id) for actor_id in foes):
        return "victory"
    if party and all(down(actor_id) for actor_id in party):
        return "defeat"
    return None


def _now():
    return datetime.now().strftime("%Y-%m-%dT%H:%M:%S")


def _position(value):
    return {"x_u": int(value[0]), "y_u": int(value[1]), "z_u": int(value[2]),
            "surface_id": "ground", "layer_id": "lower"}


def _physical():
    return {"template_id": "isolated.cylinder.probe",
            "source_reference": "Synthetic geometry probe, not an approved production body",
            "radius_u": 1500, "height_u": 6000, "maximum_jump_distance_u": 30000,
            "maximum_jump_rise_u": 10000, "maximum_safe_fall_u": 10000}


def _scores(unit):
    build = unit.get("build") or {}
    scores = build.get("scores") or {}
    result = {key: scores.get(name) for name, key in ABILITY_KEYS.items()}
    if not all(isinstance(v, int) for v in result.values()):
        derived = {SAVE_KEYS.get(k, k): v for k, v in (unit.get("abilities") or {}).items()}
        result = {k: 10 + 2 * int(derived.get(k, 0)) for k in ("str", "dex", "con", "int", "wis", "cha")}
    return result


def _saves(unit, scores):
    saves = unit.get("saves") or {}
    mapped = {SAVE_KEYS.get(k, k): v for k, v in saves.items()}
    return {k: int(mapped[k]) if isinstance(mapped.get(k), int) else (scores[k] - 10) // 2
            for k in ("str", "dex", "con", "int", "wis", "cha")}


def _known_spells(unit, pack):
    names = unit.get("spells") or []
    return sorted(d["definition_id"] for d in pack.definitions.values() if d["display_name"] in names)


def resolve_race(race, subrace=None):
    """Accept the old English card label and the character library's Chinese pair."""
    if not isinstance(race, str) or not race.strip():
        raise RuntimeRule("PARTY_PROFILE", "角色缺少可用种族。")
    if race in RACE_MAP:
        parent, implied = RACE_MAP[race]
        return parent, subrace or implied
    import dnd_hub
    library = dnd_hub.race_lib()
    if race not in library:
        raise RuntimeRule("PARTY_PROFILE", "种族 %r 没有已钉映射。" % (race,))
    parent = race
    chosen = subrace
    if isinstance(chosen, str):
        chosen = ENGLISH_SUBRACE.get(chosen, chosen)
        if chosen not in (library[parent].get("subraces") or {}):
            raise RuntimeRule("PARTY_PROFILE", "「%s」没有亚种族「%s」。" % (parent, chosen))
    return parent, chosen


def race_darkvision(parent, subrace=None):
    """Installed race traits decide sight range; no blanket 60ft for everyone."""
    import dnd_hub
    document = dnd_hub.race_lib().get(parent) or {}
    names = {row.get("name") for row in document.get("features") or []}
    if subrace:
        names |= {row.get("name") for row in (document.get("subraces") or {}).get(subrace, {}).get("features") or []}
    if "增强黑暗视觉" in names:
        return 120000
    if "黑暗视觉" in names:
        return 60000
    return 0


def _casting_ability(unit):
    build = unit.get("build") or {}
    direct = CASTING_ABILITY.get(build.get("casting_ability"))
    if direct is not None:
        return direct
    for row in build.get("classes") or []:
        if row.get("class") in CLASS_CASTING:
            return CLASS_CASTING[row["class"]]
    return None


def pc_profile(name, unit, pack):
    build = unit.get("build") or {}
    classes = build.get("classes") or []
    require(bool(classes), "PARTY_PROFILE", "%s 缺少 build.classes，不能按正式人物建运行角色" % name)
    parent, subrace = resolve_race(build.get("race"), build.get("subrace"))
    actor_id = unit.get("entity_id") or identity("actor", [name])
    return {"actor_id": actor_id,
            "classes": [{"class_id": c["class"], "level": int(c["level"]),
                         "subclass_id": c.get("subclass") or None,
                         "source_instance_id": actor_id + "." + c["class"]} for c in classes],
            "race_id": parent, "subrace_id": subrace, "abilities": _scores(unit),
            "heavy_armor": False, "wearing_armor": bool(unit.get("armor")),
            "using_shield": unit.get("shield") is True,
            "legacy_thief_extra_bonus": False, "effects": [],
            "items": [], "known_spell_ids": _known_spells(unit, pack),
            "attack_roll_method": build.get("attack_mode") or "d20"}


# Current source-backed loadout.  Names are equipment5e.json pointers, not a
# second weapon table; every die/range is read from the installed source.
DEFAULT_LOADOUT = {"Ada": ["刺剑"], "Leon": ["短剑", "匕首", "短弓"]}
FALLBACK_LOADOUT = ["匕首"]


def loadout_specs(loadout):
    specs = []
    for item in loadout:
        if isinstance(item, str): item = {"weapon": item}
        require(isinstance(item, dict) and isinstance(item.get("weapon"), str), "LOADOUT_SHAPE",
                "装备选择必须是武器名或 {weapon, grip, ammunition_remaining}")
        specs.append({"weapon": item["weapon"], "grip": item.get("grip") or "one_handed",
                      "ammunition_remaining": item.get("ammunition_remaining")})
    return specs


def pc_body(unit, profile, pack, loadout=None, physical_template=None):
    actor_id = profile["actor_id"]
    mods = {k: (v - 10) // 2 for k, v in profile["abilities"].items()}
    specs = loadout_specs(loadout or unit.get("equipment") or FALLBACK_LOADOUT)
    require(bool(specs), "LOADOUT_SHAPE", "至少装备一件来源武器")
    equipment = []
    for index, spec in enumerate(specs):
        name = spec["weapon"]
        pointer = weapons.SOURCE_PREFIX + name
        value = weapons.facts(pack, pointer)
        ability = weapons.attack_ability(value, {"abilities": mods})
        proficiency = weapons.proficiency_bonus(profile) if weapons.proficient(profile, pack, name) else 0
        equipment.append(weapons.equipment_entry(pack, pointer, "%s.weapon.%d" % (actor_id, index + 1),
            grip=spec["grip"], ammunition_remaining=spec["ammunition_remaining"], attack_modifier=ability + proficiency))
    spell_ability = _casting_ability(unit)
    return {"hp": int(unit.get("hp")), "max_hp": int(unit.get("max", unit.get("hp"))),
            "temp_hp": int(unit.get("temp_hp") or 0), "ac": int(unit.get("ac")),
            "initiative_modifier": int(unit.get("init") or 0), "creature_type": "humanoid",
            "abilities": mods, "save_modifiers": _saves(unit, profile["abilities"]),
            "spell_ability": spell_ability,
            "spell_save_dc": int(unit["spell_dc"]) if isinstance(unit.get("spell_dc"), int) else None,
            "spell_attack_modifier": int(unit["spell_mod"]) if isinstance(unit.get("spell_mod"), int) else None,
            "conditions": sorted(CONDITION_KEYS.get(k, k) for k in (unit.get("conditions") or {})),
            "resistances": [], "immunities": [],
            "condition_immunities": [], "vulnerabilities": [], "traits": [],
            "death": {"successes": 0, "failures": 0, "stable": False, "dead": False},
            "concentration_effect_id": None, "equipment": equipment,
            "perception": {"sight_range_u": 120000,
                           "darkvision_range_u": race_darkvision(profile.get("race_id"), profile.get("subrace_id")),
                           "blindsight_range_u": 0, "see_invisibility": False},
            "physical_template": deepcopy(physical_template) if physical_template is not None else _physical(), "monster_multiattack": None}


def _scene(scope, pack, positions, footprints):
    precision = read_json(ROOT / "fixtures/bp_a/valid.json")["scene.free_xy_height_hole_and_memory"]["geometry"]["precision"]
    geometry = {"precision": deepcopy(precision), "spatial_contract_version": SPATIAL_CONTRACT_VERSION,
                "surfaces": [{"surface_id": "ground", "layer_id": "lower",
                              "polygon": [{"x_u": x, "y_u": y} for x, y in ARENA_POLYGON],
                              "holes": [], "height_plane": {"a_num": 0, "b_num": 0, "c_num": 0, "denominator": 1},
                              "walkable": True, "traversal_modes": ["walk"],
                              "floor_blocks": ["movement", "vision", "effect"]}],
                "obstacles": [], "connections": []}
    entities = [{"entity_id": actor_id, "position": deepcopy(positions[actor_id]),
                 "footprint": {"shape": "cylinder", "radius_u": footprints[actor_id][0],
                               "height_u": footprints[actor_id][1]},
                 "movement_modes": ["walk", "jump"]} for actor_id in positions]
    value = {"kind": "SceneState", "contract_version": CONTRACT_VERSION, "scope": deepcopy(scope),
             "rules": pack.pin, "revision": 1, "geometry": geometry, "geometry_fingerprint": fingerprint(geometry),
             "entities": entities, "objects": [], "doors": [], "regions": [], "lights": [],
             "ambient_light": "bright", "knowledge": []}
    for actor_id in positions:
        value["knowledge"].append({"observer_id": actor_id, "revision": 1, "geometry_snapshot": deepcopy(geometry),
            "entity_observations": [{"entity_id": e["entity_id"], "visibility": "current",
                                     "last_known_position": deepcopy(e["position"]),
                                     "last_known_footprint": deepcopy(e["footprint"])} for e in entities],
            "object_observations": [], "door_observations": [], "region_observations": [],
            "light_observations": [], "ambient_light_snapshot": "bright"})
    return value


def _slot_level(grant):
    return int(grant["resource"]["resource_id"].split(".")[-1])


def _slot_grant(actor, level):
    return next((g for g in actor["projection"]["budget"]["grants"]
                 if g["kind"] == "spell_slot" and _slot_level(g) == level), None)


def _ensure_slot(actor, actor_id, level, capacity, remaining):
    """Minimal mapping extension when the live hub carries a slot the derived
    profile did not produce.  Capacity comes from the hub's slots_max."""
    if _slot_grant(actor, level) is not None: return
    ref = bp.resource("casting", "slot.%d" % level, "actor", actor_id)
    actor["projection"]["slot_resources"].append({"resource": deepcopy(ref), "level": level})
    actor["projection"]["slot_resources"].sort(key=lambda x: x["level"])
    actor["projection"]["budget"]["grants"].append(
        bp.grant(ref, "spell_slot", capacity, "long_rest", actor_id, remaining=remaining))


def import_resources(actors, party, links, pack):
    """Import the live hub spend into the fresh runtime ledger.

    Only values actually present in the hub are imported; a new game's absent
    fields keep the derived (full) values.  Nothing is fabricated or reset.
    """
    report = {}
    for actor_id, name in links.items():
        actor, unit = actors[actor_id], party.get(name) or {}
        entry = {"party_name": name, "slots": {}, "slots_max": {}, "bardic_left": None, "reaction_used": None}
        report[actor_id] = entry
        if actor["source"]["kind"] != "pc": continue
        slots, maxima = unit.get("slots") or {}, unit.get("slots_max") or {}
        require(set(slots) <= set(maxima), "PARTY_RESOURCE", "%s 的 slots 有 slots_max 之外的法位等级" % name)
        for level in sorted({int(k) for k in maxima}):
            capacity = maxima[str(level)]
            require(type(capacity) is int and capacity >= 0, "PARTY_RESOURCE",
                    "%s 的 slots_max[%d] 不是整数" % (name, level))
            grant = _slot_grant(actor, level)
            if grant is None:
                _ensure_slot(actor, actor_id, level, capacity, capacity)
                grant = _slot_grant(actor, level)
            require(grant["capacity"] == capacity, "PARTY_RESOURCE",
                    "%s 的 %d 环位上限 %d 与运行器派生 %d 不同；不偷偷改正式人物" % (name, level, capacity, grant["capacity"]))
            if str(level) in slots:
                remaining = slots[str(level)]
                require(type(remaining) is int and 0 <= remaining <= capacity, "PARTY_RESOURCE",
                        "%s 的 slots[%d]=%r 越界" % (name, level, remaining))
                grant["remaining"] = remaining
                entry["slots"][str(level)] = remaining
            entry["slots_max"][str(level)] = capacity
        bardic = unit.get("bardic")
        if isinstance(bardic, dict) and isinstance(bardic.get("left"), int):
            left = bardic["left"]
            grant = next((g for g in actor["projection"]["budget"]["grants"]
                          if g["kind"] == "class_resource" and g["resource"]["resource_id"] == "bardic_inspiration"), None)
            if grant is None:
                require(isinstance(bardic.get("max"), int) and bardic["max"] >= 0, "PARTY_RESOURCE",
                        "%s 的 bardic 没有可映射上限" % name)
                level = sum(int(c["level"]) for c in actor["source"]["profile"]["classes"])
                ref = bp.resource("class.Bard", "bardic_inspiration", "class", actor_id)
                grant = bp.grant(ref, "class_resource", bardic["max"], "short_rest" if level >= 5 else "long_rest",
                                 actor_id, remaining=left)
                actor["projection"]["budget"]["grants"].append(grant)
            require(0 <= left <= grant["capacity"], "PARTY_RESOURCE", "%s 的 bardic.left=%r 越界" % (name, left))
            grant["remaining"] = left
            entry["bardic_left"] = left
        if isinstance(unit.get("reaction_used"), bool):
            grant = next((g for g in actor["projection"]["budget"]["grants"] if g["kind"] == "reaction"), None)
            if grant is not None:
                grant["remaining"] = 0 if unit["reaction_used"] else grant["capacity"]
                entry["reaction_used"] = unit["reaction_used"]
        bp.check_projection(actor["projection"], pack)
    return report


def write_back_resources(runtime, host_state, ledger):
    """Write body HP and spent slots/bardic/reaction into the host party once.

    Host owns the existing written_back gate. These values are final engine
    facts, not healing or a new rest; repeat settlement cannot refresh them.
    """
    party = host_state.get("party") or {}
    links = ledger.get("party") or {}
    report = {}
    for actor_id, name in links.items():
        actor, unit = runtime["actors"].get(actor_id), party.get(name)
        if actor is None or unit is None or actor["source"]["kind"] != "pc": continue
        slots, bardic_left, reaction_used = {}, None, None
        for grant in actor["projection"]["budget"]["grants"]:
            if grant["kind"] == "spell_slot":
                slots[str(_slot_level(grant))] = grant["remaining"]
            elif grant["kind"] == "class_resource" and grant["resource"]["resource_id"] == "bardic_inspiration":
                bardic_left = grant["remaining"]
            elif grant["kind"] == "reaction":
                reaction_used = grant["remaining"] <= 0
        if slots: unit["slots"] = slots
        if bardic_left is not None and isinstance(unit.get("bardic"), dict): unit["bardic"]["left"] = bardic_left
        if reaction_used is not None: unit["reaction_used"] = reaction_used
        unit["hp"] = actor["body"]["hp"]
        unit["temp_hp"] = actor["body"]["temp_hp"]
        report[name] = {"slots": slots, "bardic_left": bardic_left, "reaction_used": reaction_used,
                        "hp": unit["hp"], "temp_hp": unit["temp_hp"]}
    return report


def begin(host_state, *, request_id, game_id, branch_id, scene_id, provider, enemies=None,
          positions=None, include_party=None, equipment=None, scenario_id=None):
    """新局显式钉版本；从宿主 party 与真实 statblock 构造运行态，返回待提交记录。"""
    pack = installation()
    require(scenario_id in (None, SHIP_SCENARIO, LAYERED_SHIP, MECHANISM_TRAINING), "RUNTIME_SCENARIO", "未接入的隔离战斗场景")
    surveyed_ship = scenario_id in (SHIP_SCENARIO, LAYERED_SHIP)
    source_bodies = scenario_id is not None
    party = host_state.get("party") or {}
    include = set(include_party or party)
    chosen = [(name, unit) for name, unit in party.items()
              if name in include and (unit.get("build") or {}).get("classes")]
    require(bool(chosen), "PARTY_PROFILE", "当前 party 没有可建运行角色的正式人物")
    scope = {"game_id": game_id, "branch_id": branch_id, "scene_id": scene_id}
    cid = identity("combat", [scope, request_id])
    pcs = {name: (pc_profile(name, unit, pack), unit) for name, unit in chosen}
    actors, controllers, pos, footprints, links = {}, {}, {}, {}, {}
    overrides = equipment or {}
    for name, (profile, unit) in pcs.items():
        aid = profile["actor_id"]
        links[aid] = name
        chosen_position = (positions or {}).get(name)
        if surveyed_ship:
            chosen_position = chosen_position or ((39000, 22000, 0) if name == PLAYER_NAME else ((45000, 25000, 0) if scenario_id == LAYERED_SHIP else (35000, 25000, 0)))
            pos[aid] = (deepcopy(chosen_position) if isinstance(chosen_position, dict) else
                        {**_position(chosen_position), "surface_id": "compass_rose.lower_floor", "layer_id": "lower"})
        elif scenario_id == MECHANISM_TRAINING:
            chosen_position = chosen_position or ((2500, 5000, 0) if name == PLAYER_NAME else (2500, 11000, 0))
            pos[aid] = (deepcopy(chosen_position) if isinstance(chosen_position, dict) else {**_position(chosen_position), "surface_id": "training.lower"})
        else:
            pos[aid] = _position(chosen_position or DEFAULT_POSITIONS.get(name, (5000, 20000, 0)))
        loadout = overrides.get(name) or unit.get("equipment") or DEFAULT_LOADOUT.get(name) or FALLBACK_LOADOUT
        body = pc_body(unit, profile, pack, loadout, pc_template(profile, pack) if source_bodies else None)
        actors[aid] = pc_actor(profile, pack, scope=scope, combat_id=cid,
                               turn_token=identity("turn", [cid, 1, aid, False]), body=body)
        # 操作权（不是新增 K6）：Ada 是唯一人类席位；其他 party 成员（Leon）是自主席位。
        # 与旧引擎一致（旧引擎把 Leon 当 auto）：玩家不能替他选动作/回应，他的回合走
        # bridge.engine_actions（authority=engine），常规战术自动执行，反应窗仍会停住。
        controllers[aid] = {"controller": "player" if name == PLAYER_NAME else "autonomous_player",
                            "faction_id": "party"}
        footprints[aid] = (body["physical_template"]["radius_u"], body["physical_template"]["height_u"])
    imported = import_resources(actors, party, links, pack)
    enemies = enemies if enemies is not None else [{"name": "僵尸", "actor_id": "entity-runtime-zombie"}]
    for index, foe in enumerate(enemies):
        aid = foe.get("actor_id") or identity("foe", [cid, index])
        if surveyed_ship:
            chosen_position = foe.get("position") or (53000, 22000 + index * 4000, 0)
            pos[aid] = (deepcopy(chosen_position) if isinstance(chosen_position, dict) else
                        {**_position(chosen_position), "surface_id": "compass_rose.lower_floor", "layer_id": "lower"})
            template = creature_template((foe.get("statblock") or "/僵尸").removeprefix("/"), pack)
        elif scenario_id == MECHANISM_TRAINING:
            chosen_position = foe.get("position") or (21000, 11000, 0)
            pos[aid] = (deepcopy(chosen_position) if isinstance(chosen_position, dict) else {**_position(chosen_position), "surface_id": "training.lower"})
            template = creature_template((foe.get("statblock") or "/僵尸").removeprefix("/"), pack)
        else:
            pos[aid] = _position(foe.get("position") or (DEFAULT_ENEMY_POSITION[0] + index * 10000,
                                                         DEFAULT_ENEMY_POSITION[1], DEFAULT_ENEMY_POSITION[2]))
            template = _physical()
        actors[aid] = creature_actor(pack, source_id="packs/stormwreck/statblocks.json",
                                     pointer=foe.get("statblock") or "/僵尸", actor_id=aid,
                                     scope=scope, combat_id=cid,
                                     turn_token=identity("turn", [cid, 1, aid, False]), physical_template=template)
        controllers[aid] = {"controller": "hostile_ai", "faction_id": "foes"}
        footprints[aid] = (template["radius_u"], template["height_u"])
    if scenario_id in (LAYERED_SHIP, MECHANISM_TRAINING):
        scene, map_runtime = layered_scene(scenario_id, scope, pack, actors, pos)
    elif surveyed_ship:
        scene, map_runtime = surveyed_scene(scope, pack, actors, pos)
    else:
        scene, map_runtime = _scene(scope, pack, pos, footprints), None
    state = new_state(pack, scene, actors, controllers, provider, combat_id=cid, isolated=True)
    if map_runtime is not None:
        state["map_runtime"] = map_runtime
        refresh_observations(state, pack)
    return {"state": state, "content_pin": pack.pin["content_fingerprint"], "combat_id": cid,
            "runtime_version": RUNTIME_VERSION, "begin_request_id": request_id,
            "party_links": links, "resource_import": imported,
            "participants": [{"entity_id": p["entity_id"], "controller": p["controller"],
                              "faction_id": p["faction_id"]} for p in state["combat"]["participants"]]}


def make_record(built):
    return {"format_version": "1.0.0", "runtime_version": built["runtime_version"],
            "content_pin": built["content_pin"], "begin_request_id": built["begin_request_id"],
            "combat_id": built["combat_id"], "created_at": _now(), "state": built["state"],
            "resource_ledger": {"party": deepcopy(built.get("party_links") or {}),
                                "import": deepcopy(built.get("resource_import") or {}),
                                "written_back": None}}


def _grants(actor, pack, definition_id):
    definition = pack.definition(definition_id)
    grants = []
    for cost in definition["cost_templates"]:
        if cost["resource_selector"]["type"] != "selected_grant": continue
        pool = pack.policy(definition_id)["class_pool"] if cost["kind"] == "class_resource" else None
        amount = cost["amount"] or 1
        grant = next((g for g in actor["projection"]["budget"]["grants"]
                      if g["kind"] == cost["kind"] and g["remaining"] >= amount
                      and (not pool or (g["resource"]["namespace"], g["resource"]["resource_id"]) == tuple(pool))
                      and (cost["kind"] != "limited_use" or definition_id in g["allowed_action_ids"])), None)
        require(grant is not None, "RESOURCE_REQUIRED",
                "%s 没有可支付的 %s 资源" % (definition_id, cost["kind"]))
        grants.append(grant["grant_id"])
    return grants


def _slot(actor, level):
    slot = next((x for x in actor["projection"]["slot_resources"] if x["level"] == level), None)
    require(slot is not None, "SPELL_SLOT_REQUIRED", "这个角色没有 %d 环法术位" % level)
    grant = next((g for g in actor["projection"]["budget"]["grants"]
                  if g["resource"] == slot["resource"] and g["remaining"] > 0), None)
    require(grant is not None, "SPELL_SLOT_REQUIRED", "%d 环法术位已用完" % level)
    return {"resource": deepcopy(slot["resource"]), "level": slot["level"]}


def _spell_definition(pack, command):
    if command.get("spell_id"):
        did = command["spell_id"]
        require(did in pack.definitions, "UNKNOWN_DEFINITION", "法术不在当前安装")
        return did
    name = command.get("spell_name")
    require(isinstance(name, str) and name.strip(), "COMMAND_SHAPE", "施法要给 spell_id 或 spell_name")
    found = [d["definition_id"] for d in pack.definitions.values() if d["display_name"] == name.strip()]
    require(len(found) == 1, "UNKNOWN_DEFINITION", "法术名在安装里不唯一或不存在：%s" % name)
    return found[0]


def command_intent(state, pack, command, request_id, *, authority="player"):
    """封闭动作描述 → ActionIntent；客户端不提供费用、骰子或资源账。"""
    require(isinstance(command, dict) and isinstance(command.get("action"), str),
            "COMMAND_SHAPE", "command 必须是 {action: ...} 对象")
    command, supports = resolve_command(state, command, authority=authority)
    require(not supports, "SUPPORT_CHOICE_REQUIRED", "同一位置有多个已知支撑面，请先选定落点")
    require(request_id not in state["command_records"], "REQUEST_REUSE", "请求号已属于别的控制命令")
    actor_id = command.get("actor_id") or state["combat"]["selected_actor_id"]
    require(actor_id in state["actors"], "INVALID_TARGET", "动作角色不在场上")
    require(authority == "engine" or next(p["controller"] for p in state["combat"]["participants"] if p["entity_id"] == actor_id) == "player",
        "AUTONOMOUS_SEAT", "玩家不能读取或替代同伴／敌人的交互席位")
    actor = state["actors"][actor_id]
    action = command["action"]
    target, grants, slot, weapon, did = None, [], None, None, None
    if action == "attack":
        require(isinstance(command.get("target_id"), str), "COMMAND_SHAPE", "攻击要给 target_id")
        hand = command.get("hand") or "main"
        require(hand in ("main", "offhand"), "COMMAND_SHAPE", "hand 只能是 main 或 offhand")
        if actor["source"]["kind"] != "pc":
            require(hand == "main", "COMMAND_SHAPE", "生物自然武器没有副手槽")
            did = "action.monster.attack"
        else:
            method = actor["projection"]["attack_roll_method"]
            did = ("action.offhand" if hand == "offhand" else "action.attack.weapon") + (".jiaobei" if method == "jiaobei" else "")
        target = {"type": "entities", "entity_ids": [command["target_id"]]}
        chosen = command.get("weapon_instance_id")
        if chosen is not None:
            require(any(w["instance_id"] == chosen and w.get("equipped") for w in actor["body"]["equipment"]),
                    "ITEM_REQUIRED", "选择的手持武器不在装备里")
            weapon = chosen
        elif hand == "offhand":
            # Default offhand to the last light weapon (the usual second hand).
            weapon = next((w["instance_id"] for w in reversed(actor["body"]["equipment"])
                           if w.get("equipped") and w.get("kind") == "weapon"
                           and weapons.facts(pack, w["source_pointer"])["light"]), None)
        else:
            weapon = next((w["instance_id"] for w in actor["body"]["equipment"] if w.get("equipped")), None)
        require(weapon is not None, "ITEM_REQUIRED", "没有已装备的武器")
    elif action == "move":
        destination = command.get("destination")
        require(isinstance(destination, dict) and all(k in destination for k in ("x_u", "y_u", "z_u")),
                "COMMAND_SHAPE", "移动要给 destination {x_u,y_u,z_u}")
        current = entity(state["scene"], actor_id)["position"]
        target = {"type": "path", "waypoints": [],
                  "destination": {"x_u": int(destination["x_u"]), "y_u": int(destination["y_u"]),
                                  "z_u": int(destination.get("z_u", 0)),
                                  "surface_id": destination.get("surface_id", current["surface_id"]),
                                  "layer_id": destination.get("layer_id", current["layer_id"])}}
        did = "action.move"
    elif action == "end_turn":
        did, target = "action.end_turn", {"type": "self"}
    elif action == "use_connection":
        from .scene_interactions import connection
        row = connection(state, actor_id, command.get("connection_id"), pack)
        did, target = "action.connection." + row["connection_id"], {"type": "self"}
    elif action == "interact":
        from .scene_interactions import interaction
        row = interaction(state, actor_id, command.get("interaction_id"), pack)
        did, target = "action.scene_interaction", {"type": "object", "object_id": row["object_id"]}
    elif action in ("cast", "spell"):
        did = _spell_definition(pack, command)
        definition = pack.definition(did)
        selection = definition["target"]["selection"]
        if selection == "point":
            point = command.get("point")
            require(isinstance(point, dict), "COMMAND_SHAPE", "点选法术要给 point")
            target = {"type": "point", "position": {"x_u": int(point["x_u"]), "y_u": int(point["y_u"]),
                                                     "z_u": int(point.get("z_u", 0)),
                                                     "surface_id": point.get("surface_id", "ground"),
                                                     "layer_id": point.get("layer_id", "lower")}}
        elif selection == "entities":
            require(isinstance(command.get("target_id"), str), "COMMAND_SHAPE", "指向法术要给 target_id")
            target = {"type": "entities", "entity_ids": [command["target_id"]]}
        elif selection == "path":
            destination = command.get("destination")
            require(isinstance(destination, dict), "COMMAND_SHAPE", "路径法术要给 destination")
            target = {"type": "path", "waypoints": [],
                      "destination": {"x_u": int(destination["x_u"]), "y_u": int(destination["y_u"]),
                                      "z_u": int(destination.get("z_u", 0)),
                                      "surface_id": destination.get("surface_id", "ground"),
                                      "layer_id": destination.get("layer_id", "lower")}}
        else:
            require(False, "COMMAND_SHAPE", "这个法术的目标选择尚未接线")
        if pack.policy(did)["minimum_slot"]:
            slot = _slot(actor, int(command.get("slot_level") or pack.policy(did)["minimum_slot"]))
    else:
        require(False, "COMMAND_SHAPE", "服务层 B1 只接 attack / move / end_turn / cast")
    grants = _grants(actor, pack, did)
    return make_intent(pack, did, actor["projection"], request_id=request_id, scope=state["scope"],
                       revision=state["revision"], scene_revision=state["scene"]["revision"],
                       target=target, grant_ids=grants, spell_slot=slot, weapon_instance_id=weapon)


def preview(state, pack, command, request_id, *, authority="player"):
    intent = command_intent(state, pack, command, request_id, authority=authority)
    try:
        return engine_preview(state, intent, pack, authority=authority)
    except RuntimeRule as exc:
        return {"kind": "ActionPreview", "contract_version": CONTRACT_VERSION,
                "preview_id": identity("preview", intent), "intent_fingerprint": fingerprint(intent),
                "identity": query_identity(state["scene"], intent["actor_id"]),
                "based_on_revision": state["revision"], "definition_id": intent["definition_id"],
                "legal": False, "costs": [], "budget_quote": None, "legal_target_ids": [],
                "legal_object_ids": [], "path": None, "area": None, "known_risks": [],
                "missing_choices": [], "reasons": [{"code": exc.code, "message": str(exc), "subject_id": None}],
                "check_methods": [], "side_effects": {"dice_rolled": 0, "resources_spent": 0, "state_writes": 0}}


def preview_with_feedback(state, pack, command, request_id, observer_id, *, unresolved=False, authority="player"):
    from .preview_feedback import collect, render
    with collect(observer_id) as collected:
        result = (unresolved_point_preview(state, pack, command) if unresolved else
                  preview(state, pack, command, request_id, authority=authority))
    return result, render(state, pack, command, request_id, observer_id, result, collected)


def unresolved_point_preview(state, pack, command):
    """An actual missing-support choice, without a fabricated executable quote."""
    did = "action.move" if command.get("action") == "move" else _spell_definition(pack, command)
    return {"kind": "ActionPreview", "contract_version": CONTRACT_VERSION,
            "preview_id": identity("preview.point-choice", [state["scope"], state["revision"], command]),
            "intent_fingerprint": fingerprint(command), "based_on_revision": state["revision"],
            "identity": query_identity(state["scene"], command.get("actor_id") or state["combat"]["selected_actor_id"]),
            "definition_id": did, "legal": False, "costs": [], "budget_quote": None,
            "legal_target_ids": [], "legal_object_ids": [], "path": None, "area": None,
            "known_risks": [], "missing_choices": ["path" if command.get("action") == "move" else "target"],
            "reasons": [{"code": "NEEDS_CHOICE", "message": "同一位置有多处已知落点，请选择支撑面", "subject_id": None}],
            "check_methods": [], "side_effects": {"dice_rolled": 0, "resources_spent": 0, "state_writes": 0}}


def commit(state, pack, command, request_id, provider, *, authority="player"):
    intent = command_intent(state, pack, command, request_id, authority=authority)
    return engine_submit(state, intent, pack, provider, authority=authority)


def end_turn(state, pack, request_id, provider, *, actor_id=None, authority="player"):
    return commit(state, pack, {"action": "end_turn", "actor_id": actor_id}, request_id, provider,
                  authority=authority)


def response(state, pack, request, request_id, provider, *, authority="player"):
    require(isinstance(request, dict), "RESPONSE_SHAPE", "response 必须是对象")
    window_id = request.get("window_id")
    window = state["windows"].get(window_id)
    require(window is not None and window["status"] == "open", "RESPONSE_WINDOW", "回应窗口不存在或已关闭")
    offered = next((r for r in window["responders"] if r["entity_id"] == request.get("responder_id")), None)
    require(offered is not None, "RESPONSE_RESPONDER", "这个角色没有收到该窗口")
    decision = request.get("decision")
    if decision == "accept":
        option = next((o for o in offered["options"] if o["option_id"] == request.get("option_id")), None)
        require(option is not None, "RESPONSE_OPTION", "选中的回应不在窗口里")
        response_id = option["action_intent"]["request_id"]
        require(request_id == response_id, "REQUEST_ID_MISMATCH",
                "接受回应必须用窗口给出的 response_id 作为请求号：%s" % response_id)
        option_id = option["option_id"]
    else:
        require(decision == "decline" and request.get("option_id") is None, "RESPONSE_OPTION", "拒绝回应不选选项")
        response_id = identity("decline", window_id)
        require(request_id == response_id, "REQUEST_ID_MISMATCH",
                "拒绝回应必须用窗口给出的 decline_response_id：%s" % response_id)
        option_id = None
    body = {"kind": "ReactionResponse", "contract_version": CONTRACT_VERSION, "response_id": response_id,
            "window_id": window_id, "root_action_id": window["root_action_id"],
            "responder_id": request["responder_id"], "expected_revision": state["revision"],
            "decision": decision, "option_id": option_id}
    return engine_respond(state, body, pack, provider, authority=authority)


# 最小自主反应策略（K6 之前的服务层补口）：只接受已报价的防御性反应，
# 其余一律拒绝。不是完整自主战术，也不读取请求方声明的权限。
DEFENSIVE_REACTIONS = ("uncanny_dodge", "shield")


def autonomous_response(state, pack, provider, *, seats=("autonomous_player",)):
    """宿主内部：只回应当前自主/敌方席位的反应窗。

    窗口与选项都由引擎生成；这里不接受调用方声明 authority，不替 `player`
    席位回答，也不选进攻性反应（留给 K6）。重复调用时若窗口已关闭/已无待答根，
    返回空提议的 no-op，不重掷、不重复扣费。"""
    seats = tuple(seats)
    current, proposals, choices = state, [], []
    while True:
        pending = current["combat"]["pending_root_action_id"]
        if pending is None:
            break
        receipt = current["receipts"][pending]
        window = next((current["windows"][wid] for wid in receipt["pending_window_ids"]
                       if current["windows"][wid]["status"] == "open"), None)
        if window is None:
            break
        controllers = {p["entity_id"]: p["controller"] for p in current["combat"]["participants"]}
        responder = next((r for r in window["responders"]
                          if controllers.get(r["entity_id"]) in seats), None)
        if responder is None:
            break
        options = sorted(responder["options"], key=lambda o: (
            o["action_intent"]["choices"]["spell_slot"]["level"]
            if o["action_intent"]["choices"]["spell_slot"] else 0, o["option_id"]))
        chosen = next((o for o in options
                       if pack.operation(o["definition_id"]) in DEFENSIVE_REACTIONS), None)
        decision = "accept" if chosen is not None else "decline"
        response_id = (chosen["action_intent"]["request_id"] if chosen is not None
                       else identity("decline", window["window_id"]))
        request = {"window_id": window["window_id"], "responder_id": responder["entity_id"],
                   "decision": decision,
                   "option_id": chosen["option_id"] if chosen is not None else None}
        proposal = response(current, pack, request, response_id, provider, authority="engine")
        proposals.append(proposal)
        definition_id = chosen["definition_id"] if chosen is not None else None
        choices.append({"responder_id": responder["entity_id"], "window_id": window["window_id"],
                        "decision": decision, "response_id": response_id,
                        "definition_id": definition_id,
                        "name": pack.definition(definition_id)["display_name"] if definition_id else None,
                        "summary": reaction_summary(pack, definition_id) if definition_id else None,
                        "option_id": chosen["option_id"] if chosen is not None else None,
                        "reason": "defensive_reaction" if chosen is not None else "no_defensive_reaction",
                        "paid_costs": deepcopy(proposal["response_receipt"]["paid_costs"])})
        current = proposal["state"]
        # 已回应的窗口不会再次打开；停止以免在异常重放时循环。
        if proposal.get("replayed"):
            break
    return {"state": current, "proposals": proposals, "choices": choices}


def control(state, pack, request, request_id, *, authority="player"):
    """玩家侧控制：选人、反应策略、阅读门确认。引擎侧叙述事实不走 HTTP。"""
    require(isinstance(request, dict) and isinstance(request.get("operation"), str),
            "CONTROL_SHAPE", "控制命令要给 operation")
    allowed = ("select_actor", "reaction_policy", "retry_narrative", "choose_log_only", "ack_round")
    require(request["operation"] in allowed, "CONTROL_OPERATION", "该端点不接这个控制操作")
    data = deepcopy(request.get("data") or {})
    if request["operation"] == "select_actor":
        require(data.get("authority") in (None, "player"), "AUTONOMOUS_SEAT", "客户端不能声明引擎选择权")
        data["authority"] = "player"
    command = {"request_id": request_id, "scope": state["scope"],
               "expected_revision": request.get("expected_revision", state["revision"]),
               "operation": request["operation"], "data": data}
    return lifecycle_control(state, pack, command, authority=authority)


def end_combat(state, pack, reason, request_id):
    """Trusted engine-side combat settlement (not a player HTTP intention)."""
    require(reason in ("victory", "defeat", "escape", "peace", "manual"), "CONTROL_DATA",
            "结束原因必须是 victory/defeat/escape/peace/manual")
    command = {"request_id": request_id, "scope": state["scope"],
               "expected_revision": state["revision"], "operation": "end_combat",
               "data": {"reason": reason}}
    return lifecycle_control(state, pack, command, authority="engine")


def narrative(state, pack, request, request_id):
    """引擎侧叙述事实（narrator 服务调用，不经客户端）：成功 / 失败 / 重试。"""
    require(isinstance(request, dict) and request.get("operation") in
            ("narrative_ready", "narrative_failed", "retry_narrative"), "CONTROL_OPERATION",
            "只接叙述生成事实")
    data = deepcopy(request.get("data") or {})
    command = {"request_id": request_id, "scope": state["scope"],
               "expected_revision": request.get("expected_revision", state["revision"]),
               "operation": request["operation"], "data": data}
    return lifecycle_control(state, pack, command, authority="engine")


def settle_hooks(state, pack, provider):
    """把起点效果根逐个变成宿主可提交的提议；遇反应窗就停在第一个待答根。"""
    drained = drain_start_hooks(state, pack, provider)
    return {"state": drained["state"], "proposals": drained["proposals"]}


def engine_actions(state, pack, provider, actions, request_id):
    """自主席位（K6 前的最小驱动）：只接受明确列出的引擎动作，不解锁玩家入口。"""
    require(actions, "COMMAND_SHAPE", "自主席动作不能为空")
    current, proposals = state, []
    for index, command in enumerate(actions):
        actor_id = command.get("actor_id") or current["combat"]["selected_actor_id"]
        controller = next((p["controller"] for p in current["combat"]["participants"]
                           if p["entity_id"] == actor_id), None)
        require(controller in ("hostile_ai", "autonomous_player"), "AUTONOMOUS_SEAT",
                "自主驱动只能操作非玩家席位")
        proposal = commit(current, pack, command, "%s:%d" % (request_id, index), provider, authority="engine")
        proposals.append(proposal)
        current = proposal["state"]
        if proposal["receipt"] is not None and proposal["receipt"]["status"] == "pending":
            break
    return {"state": current, "proposals": proposals}


def view(state, observer_id, pack=None, names=None):
    return project_view(state, observer_id, pack=pack, names=names)


def receipt_summary(receipt):
    if receipt is None: return None
    return {"action_id": receipt["action_id"], "status": receipt["status"],
            "outcome": deepcopy(receipt["outcome"]), "revision": receipt["revision"],
            "event_range": deepcopy(receipt["event_range"]),
            "paid": [{"cost_id": p["cost_id"], "amount": p["amount"]} for p in receipt["paid_costs"]]}


def state_summary(state):
    c = state["combat"]
    require_ = current_receipt(state)
    return {"revision": state["revision"], "combat_id": c["combat_id"], "phase": c["phase"],
            "round": c["round"], "selected_actor_id": c["selected_actor_id"],
            "pending_action_id": c["pending_root_action_id"],
            "pending_action": None if require_ is None else {"action_id": require_["action_id"],
                                                            "status": require_["status"]},
            "read_gate": deepcopy(c["round_read_gate"]),
            "actors": [{"entity_id": aid, "controller": next(p["controller"] for p in c["participants"]
                                                              if p["entity_id"] == aid),
                        "hp": a["body"]["hp"], "max_hp": a["body"]["max_hp"],
                        "temp_hp": a["body"]["temp_hp"], "ac": a["body"]["ac"],
                        "conditions": list(a["body"]["conditions"]),
                        "concentrating": a["body"]["concentration_effect_id"] is not None}
                       for aid, a in state["actors"].items()]}
