"""Module-independent rules operations on the Host's detached engine state."""

from copy import deepcopy
import re

import dice
import dnd5e
import dnd_hub

from . import config, party_contract


class EngineRule(Exception):
    def __init__(self, rule_code, detail):
        super().__init__(detail)
        self.rule_code = rule_code
        self.detail = detail


def block(lines):
    return "<DND_SYS>\n" + "\n".join(f"〔{line}〕" for line in lines if line) + "\n</DND_SYS>"


def _text(value, field):
    if not isinstance(value, str) or not value.strip():
        raise EngineRule("ARGS", f"{field} 需要非空文字")
    return value.strip()


def _integer(value, field, minimum=None):
    if type(value) is not int or (minimum is not None and value < minimum):
        raise EngineRule("ARGS", f"{field} 需要整数" + (f"（至少 {minimum}）" if minimum is not None else ""))
    return value


def _id(value, field):
    return _text(value, field) if value is not None else None


def replay(data, kind, identity):
    if identity is not None:
        result = data.get("ledger_receipts", {}).get(kind, {}).get(identity)
        if result is not None:
            return {**deepcopy(result), "replayed": True}
    return None


def remember(data, kind, identity, result):
    if identity is not None:
        data.setdefault("ledger_receipts", {}).setdefault(kind, {})[identity] = deepcopy(result)
    return result


def _unit(data, value, *, party_only=False):
    name = _text(value, "角色名")
    sides = ("party",) if party_only else ("party", "foes")
    for side in sides:
        if name in (data.get(side) or {}):
            return side, name, data[side][name]
    matches = [(side, key, unit) for side in sides for key, unit in (data.get(side) or {}).items()
               if key.casefold() == name.casefold()]
    if len(matches) != 1:
        raise EngineRule("ACTOR_UNKNOWN", f"角色名不存在或不唯一：{name}")
    return matches[0]


_ABILITY_NAMES = dict(zip(("strength", "dexterity", "constitution", "intelligence", "wisdom", "charisma"),
                          dnd5e.ABILITIES))
_ABILITY_NAMES.update({key.casefold(): value for key, value in dnd5e.SAVE_EN2CN.items()})
_ABILITY_NAMES.update({key: key for key in dnd5e.ABILITIES})
_SKILL_NAMES = {
    "acrobatics": "体操", "animal handling": "驯兽", "arcana": "奥秘", "athletics": "运动",
    "deception": "欺瞒", "history": "历史", "insight": "洞悉", "intimidation": "威吓",
    "investigation": "调查", "medicine": "医药", "nature": "自然", "perception": "察觉",
    "performance": "表演", "persuasion": "游说", "religion": "宗教", "sleight of hand": "巧手",
    "stealth": "隐匿", "survival": "求生",
}
_SKILL_NAMES.update({key: key for key in dnd_hub.SKILL_ABILITY})
_SKILL_NAMES.update(dnd5e.CHECK_ALIAS)


def check_spec(key, kind="check"):
    key = " ".join(_text(key, "检定项").casefold().replace("_", " ").split())
    if kind not in ("check", "save"):
        raise EngineRule("CHECK_KIND", "检定类型需要 check 或 save")
    for prefix in ("save:", "saving throw:"):
        if key.startswith(prefix):
            kind, key = "save", key.removeprefix(prefix).strip()
            break
    for suffix in (" saving throw", " save", "豁免"):
        if key.endswith(suffix):
            kind, key = "save", key.removesuffix(suffix).strip()
            break
    canonical = _ABILITY_NAMES.get(key) or (_SKILL_NAMES.get(key) if kind == "check" else None)
    if canonical is None:
        raise EngineRule("CHECK_KEY", f"未知{('豁免' if kind == 'save' else '检定')}项：{key}")
    return canonical, kind


def check_mode(value):
    value = "normal" if value is None else _text(value, "mode").casefold()
    modes = {"normal": "normal", "d20": "normal", "advantage": "advantage", "adv": "advantage",
             "disadvantage": "disadvantage", "dis": "disadvantage"}
    if value not in modes:
        raise EngineRule("CHECK_MODE", "mode 需要 normal / advantage / disadvantage")
    return modes[value]


def _save_modifier(unit, ability):
    saves = unit.get("saves") or {}
    for key, bonus in saves.items():
        if _ABILITY_NAMES.get(key.casefold()) == ability:
            return int(bonus)
    if ability == "体质" and unit.get("con_save") is not None:
        return int(unit["con_save"])
    score = ((unit.get("build") or {}).get("scores") or {}).get(ability)
    if score is not None:
        return (int(score) - 10) // 2
    return int((unit.get("abilities") or {}).get(ability, 0))


def propose_check(data, args, ctx, *, allow_raw=False, allow_npc=False):
    proposal_id = _id(args.get("proposal_id"), "proposal_id")
    prior = replay(data, "checks", proposal_id)
    if prior is not None:
        return prior
    actor, unit = "", {}
    if args.get("actor") or not allow_raw:
        _, actor, unit = _unit(data, args.get("actor"), party_only=not (allow_raw or allow_npc))
    key, kind = args.get("key"), args.get("kind", "check")
    mod = args.get("mod") if allow_raw else None
    if allow_raw and (not actor or (mod is not None and kind == "check")):
        try:
            key, kind = check_spec(key, kind)
        except EngineRule:
            key = _text(key, "检定项") if key else ""
    else:
        key, kind = check_spec(key, kind)
    dc = args.get("dc")
    if dc is not None:
        if allow_raw and isinstance(dc, str) and dc.strip().lstrip("+").isdigit():
            dc = int(dc)
        dc = _integer(dc, "dc", 0)
    origin = args.get("origin") or "engine"
    if origin not in ("module", "engine", "narrator_proposal"):
        raise EngineRule("ORIGIN_INVALID", "origin 必须是 module / engine / narrator_proposal")
    mode = check_mode(args.get("mode"))
    adv = mode == "advantage" or bool(args.get("adv"))
    dis = mode == "disadvantage" or bool(args.get("dis"))
    if mod is None and kind == "save":
        mod = _save_modifier(unit, key)
    if mod is None and key in dnd_hub.SKILL_ABILITY and key not in (unit.get("skills") or {}):
        mod = (unit.get("abilities") or {}).get(dnd_hub.SKILL_ABILITY[key], 0)
    if kind == "check" and unit.get("check_mode") == "jiaobei" and not dnd5e.uses_jiaobei(unit):
        cup, success, _ = dnd5e.jiaobei_check()
        result = {"actor": actor, "key": key, "kind": kind, "dc": dc,
                  "mode": "jiaobei", "jiaobei": cup, "success": success}
    else:
        result = dnd5e.resolve_check(data, actor, key, mod=mod, dc=dc, adv=adv and not dis,
                                     dis=dis and not adv, kind=kind)
    result.update(check_id=ctx.next_id("ck"), origin=origin, proposal_id=proposal_id,
                  context=args.get("context"), bardic=None)
    label = args.get("label") or key + ("豁免" if kind == "save" else "检定")
    title = f"{actor} {label}".strip()
    if result["mode"] == "jiaobei":
        cup, ok = result["jiaobei"], result["success"]
        code = next((code for code, name in dnd5e.CUPS.items() if name == cup), cup)
        ctx.emit("jiaobei.cast", {"context": "check", "ref": result["check_id"], "actor": actor,
                                  "code": code, "cup": cup, "success": ok, "uncertain": False})
        lines = [f"{title}（茭杯）", f"难度：{dc}（仅参考）" if dc is not None else None,
                 f"{cup} → {'成功' if ok else '失败'}"]
    else:
        detail = result["detail"]
        pair = re.search(r"d20\((\d+),(\d+)\)", detail)
        result["d20_pair"] = [int(value) for value in pair.groups()] if pair else None
        if args.get("bardic"):
            total, bardic = dnd5e._bardic_add(data, args["bardic"], result["total"])
            result.update(total=total, bardic=bardic, success=None if dc is None else total >= dc)
            if bardic and "roll" in bardic:
                detail += f" + 激励{bardic['roll']}"
        lines = [title, f"{detail} {result['mod']:+d} = {result['total']}",
                 f"难度 {dc} → {'成功' if result['success'] else '失败'}" if dc is not None else None]
    result["block_text"] = block(lines)
    ctx.emit("engine.check", dict(result))
    ctx.emit("check.resolved", dict(result))
    return remember(data, "checks", proposal_id, result)


BANDS = ("melee", "near", "far")
BAND_LABELS = dict(zip(BANDS, ("近身", "近距", "远距")))
_BAND_POS = (0, dnd_hub.SPAWN_NEAR, dnd_hub.SPAWN_FAR)
_BAND_NAMES = dict(zip(BAND_LABELS.values(), BANDS))


def _band(value):
    if type(value) is int and 0 <= value < len(BANDS):
        return BANDS[value]
    if isinstance(value, str):
        value = _BAND_NAMES.get(value, value)
        if value in BANDS:
            return value
    raise EngineRule("DISTANCE_BAND", "距离档需要 melee / near / far（近身 / 近距 / 远距）")


def sync_distance_bands(data):
    combat = data.get("combat") or {}
    if not combat.get("active"):
        combat.pop("distance_bands", None)
        for side in ("party", "foes"):
            for unit in (data.get(side) or {}).values():
                unit.pop("distance_band", None)
                unit.pop("dist_band", None)
        return
    if not combat.get("theater"):
        return
    party = data.get("party") or {}
    primary = party_contract.primary_actor(data)
    if primary is not None and dnd_hub.is_dead(party[primary]):
        primary = next((name for name in party_contract.party_order(data) if not dnd_hub.is_dead(party[name])), primary)
    anchor = (party.get(primary) or {}).get("entity_id")
    bands = {}
    for side in ("party", "foes"):
        for name, unit in (data.get(side) or {}).items():
            distance = dnd_hub.distance_packet(data, anchor, unit.get("entity_id"))
            index = distance.get("band")
            if index is None:
                unit.pop("distance_band", None)
                unit.pop("dist_band", None)
                continue
            unit["distance_band"] = bands[name] = BANDS[index]
            unit["dist_band"] = index
    combat["distance_bands"] = bands


def _encounter_identity(location, index, raw):
    return raw.get("encounter_id") or raw.get("id") or f"{location}#{index}"


def potential_encounters(data):
    location = (data.get("campaign") or {}).get("location") or ""
    rows = dnd_hub.load_encounters(data).get(location) or []
    return [{**group, "encounter_id": _encounter_identity(location, group["index"], rows[group["index"]])}
            for group in dnd_hub.potential_foes(data, location)]


def _authored_foes(data, location, args):
    raw_rows = dnd_hub.load_encounters(data).get(location) or []
    if not raw_rows:
        raise EngineRule("NO_ENCOUNTER", f"当前地点（{location or '未定位'}）无遭遇数据")
    index = args.get("foe_index", args.get("index"))
    encounter_id = args.get("encounter_id")
    if encounter_id is not None:
        encounter_id = _text(encounter_id, "encounter_id")
        matches = [i for i, row in enumerate(raw_rows) if _encounter_identity(location, i, row) == encounter_id]
        if len(matches) != 1 or (index is not None and index != matches[0]):
            raise EngineRule("ENCOUNTER_ID", f"当前地点找不到唯一对应的遭遇：{encounter_id}")
        index = matches[0]
    index = _integer(0 if index is None else index, "foe_index", 0)
    if index >= len(raw_rows):
        raise EngineRule("ENCOUNTER_INDEX", f"遭遇序号越界：{index}（{location} 共 {len(raw_rows)} 组）")
    if f"{location}#{index}" in ((data.get("campaign") or {}).get("engaged") or []):
        raise EngineRule("ENCOUNTER_ENGAGED", "这项遭遇已经开战")
    row = raw_rows[index]
    group = dnd_hub._normalize_entity(row)
    entries = row.get("foes") or row.get("怪") or [row]
    book = dnd_hub.load_statblocks(data)
    cards = []
    for entry in entries:
        name = _text(entry.get("name"), "遭遇敌人名")
        source = name if name in book else name.rstrip("ABCDEFGHIJKL")
        statblock = book.get(source)
        if statblock is None:
            raise EngineRule("STATBLOCK_MISSING", f"缺少怪物数据：{name}")
        card = {**statblock, "name": name, "count": entry.get("count", 1),
                "source_statblock": source}
        distance = entry.get("distance_band", row.get("distance_band", statblock.get("distance_band")))
        if distance is not None:
            card["distance_band"] = distance
        cards.append(card)
    return index, _encounter_identity(location, index, row), group, cards


def _dice_expr(value, field):
    value = _text(value, field)
    match = dice._SPEC.fullmatch(value)
    if (not match or len(value) > 32 or not 1 <= int(match[1] or 1) <= 100
            or not 2 <= int(match[2]) <= 1000):
        raise EngineRule("DICE", f"{field} 需要骰式，例如 2d6+1")
    return value


def _foe_units(data, cards):
    if not isinstance(cards, list) or not cards:
        raise EngineRule("NO_FOES", "需要至少一个敌人薄卡")
    names = {name.casefold() for name in data.get("party") or {}}
    units = {}
    for card in cards:
        if not isinstance(card, dict):
            raise EngineRule("ARGS", "敌人薄卡需要对象")
        name = _text(card.get("name"), "敌人名")
        count = _integer(card.get("count", 1), "count", 1)
        if len(units) + count > dnd_hub.MAX_AI_RUNTIME_ACTORS:
            raise EngineRule("ENCOUNTER_SIZE", "本场敌人数超过引擎可处理上限")
        hp = _integer(card.get("hp"), "hp", 1)
        ac = _integer(card.get("ac"), "ac", 0)
        init = _integer(card.get("init_bonus", card.get("init", 0)), "init_bonus")
        distance = card.get("distance_band")
        if distance is None:
            distance = "far" if card.get("spawn") == "远" else "near"
        position = _BAND_POS[BANDS.index(_band(distance))]
        attack = deepcopy(card.get("attack") or {})
        if attack:
            if not isinstance(attack, dict):
                raise EngineRule("ARGS", "attack 需要对象")
            attack["weapon"] = _dice_expr(attack.get("damage", attack.get("weapon", "1d4")), "attack.damage")
            attack["bonus"] = _integer(attack.get("bonus", 0), "attack.bonus")
        behavior, ai = dnd_hub.statblock_ai_fields(card)
        template = {"hp": hp, "max": hp, "temp_hp": 0, "ac": ac, "init": init, "pos": position,
                    "attack": attack, "conditions": {}, "cr": card.get("cr"), "behavior": behavior, "ai": ai,
                    "speed": int(card.get("speed", dnd_hub.DEFAULT_SPEED)), "reaction_used": False}
        for field in ("source_statblock", "abilities", "saves", "con_save", "on_hit", "note",
                      "traits", "specials", "special_abilities", "actions", "resources", "pools", "slots"):
            if field in card:
                template[field] = card[field]
        suffix = 0
        for _ in range(count):
            key = name if count == 1 else ""
            while not key or key.casefold() in names:
                key = name + (chr(65 + suffix) if suffix < 26 else f" {suffix + 1}")
                suffix += 1
            names.add(key.casefold())
            units[key] = deepcopy(template)
    return units


def propose_encounter(data, args, ctx):
    proposal_id = _id(args.get("proposal_id"), "proposal_id")
    prior = replay(data, "encounters", proposal_id)
    if prior is not None:
        return prior
    if (data.get("combat") or {}).get("active"):
        raise EngineRule("ALREADY_IN_COMBAT", "已在战斗中（先结束当前战斗再开新的）")
    if not any(not dnd_hub.is_dead(u) for u in (data.get("party") or {}).values()):
        raise EngineRule("NO_PARTY", "至少需要一名未死亡的队员参战")
    location = args.get("loc") or (data.get("campaign") or {}).get("location") or ""
    cards = args.get("foes")
    index, encounter_id = None, None
    group = {"label": args.get("label") or "即兴遭遇", "mode": "可避"}
    if cards is None:
        index, encounter_id, group, cards = _authored_foes(data, location, args)
    elif any(args.get(key) is not None for key in ("foe_index", "index", "encounter_id")):
        raise EngineRule("ARGS", "请提供一组即兴薄卡，或选择一个模组遭遇")
    foes = _foe_units(data, cards)
    for unit in foes.values():
        unit["entity_id"] = dnd_hub.allocate_entity_id(data)
    data["foes"] = foes
    scene = {"model": "lane"}
    if args.get("scene_id"):
        scene = dnd_hub.resolve_spatial_scene(data, explicit_scene_id=args["scene_id"],
                                              encounter=group, location=location)
    order = dnd5e.initiative(data, scene_selection=scene)
    first = order[0] if order else {}
    first_name = first.get("name")
    awaiting = (first_name if first.get("side") == "party" and not party_contract.is_autonomous(data, first_name)
                and dnd_hub.can_act(data["party"][first_name]) else None)
    data["combat"].update(awaiting=awaiting, xp_awarded=False, theater=scene["model"] == "lane",
                          encounter_id=encounter_id, foe_index=index)
    sync_distance_bands(data)
    if index is not None:
        dnd_hub.mark_engaged(data, location, index)
        dnd_hub.set_disposition(data, location, index, "敌对")
    label, mode = group.get("label") or group.get("name") or "遭遇", group.get("mode")
    initiative_line = "先攻：" + " → ".join(f"{row['name']}({row['total']})" for row in order)
    result = {"location_id": location, "index": index, "encounter_id": encounter_id, "proposal_id": proposal_id,
              "label": label, "mode": mode, "added": list(foes), "missing": [], "order": order,
              "distance_bands": deepcopy(data["combat"].get("distance_bands") or {})}
    result["block_text"] = block([f"遭遇：{label}", "敌方：" + "、".join(foes), initiative_line])
    ctx.combat("encounter_started", block_text=result["block_text"], data={**result, "foes_added": list(foes)})
    if proposal_id is not None:
        ctx.events[-1]["payload"]["proposal_id"] = proposal_id
    ctx.combat("initiative", [initiative_line], data={"order": order, "spatial_model": scene["model"]})
    return remember(data, "encounters", proposal_id, result)


EFFECT_FIELDS = frozenset(("actor", "targets", "label", "attack_bonus", "save_ability", "save_dc",
                           "half_on_save", "damage_dice", "damage_type", "heal_dice", "temp_hp",
                           "conditions_add", "conditions_remove", "distance_shift", "slot_level_cost",
                           "resource_cost", "effect_id"))


def replay_check(data, proposal_id):
    return replay(data, "checks", _id(proposal_id, "proposal_id"))


def replay_encounter(data, proposal_id):
    return replay(data, "encounters", _id(proposal_id, "proposal_id"))


def replay_effect(data, effect_id):
    return replay(data, "effects", _id(effect_id, "effect_id"))


def replay_fact(data, fact_id):
    return replay(data, "facts", _id(fact_id, "fact_id"))


def _labels(value, field):
    if not isinstance(value, list):
        raise EngineRule("ARGS", f"{field} 需要文字数组")
    return list(dict.fromkeys(_text(item, field) for item in value))


_CONDITIONS = {"blinded": "致盲", "frightened": "恐惧", "incapacitated": "失能",
               "paralyzed": "麻痹", "poisoned": "中毒", "prone": "倒地", "unconscious": "昏迷",
               "stunned": "震慑", "grappled": "擒抱", "petrified": "石化"}


def _conditions(value, field):
    return list(dict.fromkeys(_CONDITIONS.get(key.casefold(), key) for key in _labels(value, field)))


def _resource_charge(unit, cost):
    if not isinstance(cost, dict):
        raise EngineRule("RESOURCE_COST", "resource_cost 需要 {name, amount}")
    name = _text(cost.get("name") or cost.get("resource"), "resource_cost.name")
    amount = _integer(cost.get("amount", 1), "resource_cost.amount", 1)
    for pool in (unit.get("pools") or {}, unit.get("resources") or {}, unit):
        if name not in pool or (pool is unit and name not in ("bardic", "pact")):
            continue
        value = pool[name]
        holder, key = pool, name
        if isinstance(value, dict):
            holder = value
            key = next((key for key in ("left", "current", "remaining") if key in value), "left")
        remaining = holder.get(key)
        if type(remaining) is int and remaining >= amount:
            return holder, key, {"name": name, "amount": amount, "remaining": remaining - amount}
        break
    raise EngineRule("RESOURCE_UNAVAILABLE", f"资源不足：{name}（需要 {amount}）")


def _shift_band(data, actor, target, shift):
    actor_pos = dnd_hub.unit_pos(actor, data)
    target_pos = dnd_hub.unit_pos(target, data)
    old = dnd_hub.dist_band(abs(target_pos - actor_pos))
    index = (max(0, min(2, old + shift)) if type(shift) is int else BANDS.index(shift))
    if old != index:
        direction = -1 if target_pos < actor_pos else 1
        dnd_hub.set_unit_pos(data, target, actor_pos + direction * _BAND_POS[index])
    return {"from": BANDS[old], "to": BANDS[index]}


def _effect_gate(target, bonus, ability, dc):
    if bonus is None and ability is None:
        return True, None
    die = dice.roll("1d20")["total"]
    if ability is not None:
        mod = _save_modifier(target, ability)
        total = die + mod
        success = total >= dc
        return not success, {"kind": "save", "ability": ability, "d20": die, "mod": mod,
                             "total": total, "dc": dc, "success": success}
    ac = int(target.get("ac", 10))
    total = die + bonus
    hit = die == 20 or (die != 1 and total >= ac)
    return hit, {"kind": "attack", "d20": die, "mod": bonus, "total": total,
                 "ac": ac, "hit": hit, "critical": die == 20}


def _damage_roll(expression, critical):
    rolled = dice.roll(expression)
    if critical:
        extra = dice.roll(expression)
        rolled["rolls"] += extra["rolls"]
        rolled["total"] += extra["total"] - extra["modifier"]
        rolled["critical"] = True
    return rolled


def _effect_line(row, damage_type):
    parts = []
    roll = row.get("gate")
    if roll:
        name = f"{roll['ability']}豁免" if roll["kind"] == "save" else "攻击"
        threshold = f"DC {roll['dc']}" if roll["kind"] == "save" else f"AC {roll['ac']}"
        success = ("通过" if roll["success"] else "失败") if roll["kind"] == "save" else (
            "暴击" if roll["critical"] else "命中" if roll["hit"] else "未命中")
        parts.append(f"{name} d20={roll['d20']} {roll['mod']:+d} = {roll['total']} 对 {threshold} → {success}")
    if "damage" in row:
        parts.append(f"{row['damage']} 点{damage_type or ''}伤害" + ("（豁免减半）" if row.get("half") else ""))
    if "healed" in row:
        parts.append(f"恢复 {row['healed']} HP")
    if row.get("conditions_added"):
        parts.append("获得 " + "、".join(row["conditions_added"]))
    if row.get("conditions_removed"):
        parts.append("解除 " + "、".join(row["conditions_removed"]))
    if row.get("distance"):
        parts.append("距离 " + BAND_LABELS[row["distance"]["to"]])
    event = row.get("damage_event") or {}
    if event.get("dead"):
        parts.append("死亡")
    elif event.get("downed"):
        parts.append("濒死，进入死亡豁免")
    elif event.get("death_fail"):
        parts.append(f"死亡豁免失败 +{event['death_fail']}")
    if row.get("conc_save"):
        save = row["conc_save"]
        parts.append(f"专注豁免 {save['total']} 对 DC {save['dc']} → " + ("保持" if save["success"] else "中断"))
    if row.get("woke"):
        parts.append("恢复意识，清除死亡豁免")
    hp = f"HP {row['hp_before']} → {row['hp']}/{row['max_hp']}"
    if row["temp_hp"] or row["temp_hp_before"]:
        hp += f"（临时 HP {row['temp_hp_before']} → {row['temp_hp']}）"
    return f"{row['name']}：" + "，".join([*parts, hp])


def _restore_in_place(current, snapshot):
    if isinstance(current, dict) and isinstance(snapshot, dict):
        for key in list(current):
            if key not in snapshot:
                del current[key]
        for key, value in snapshot.items():
            if key in current and isinstance(current[key], (dict, list)) and type(current[key]) is type(value):
                _restore_in_place(current[key], value)
            else:
                current[key] = deepcopy(value)
    elif isinstance(current, list) and isinstance(snapshot, list):
        current[:] = deepcopy(snapshot)


def apply_combat_effect(data, args, ctx):
    effect_id = _id(args.get("effect_id"), "effect_id")
    replay = replay_effect(data, effect_id)
    if replay is not None:
        return replay
    _, actor_name, actor = _unit(data, args.get("actor"))
    label = _text(args.get("label"), "label")
    if not dnd_hub.can_act(actor):
        raise EngineRule("ACTOR_CANNOT_ACT", f"{actor_name} 现在无法行动")
    targets = {}
    for name in _labels(args.get("targets"), "targets"):
        _, name, target = _unit(data, name)
        if dnd_hub.is_dead(target):
            raise EngineRule("TARGET_INVALID", f"{name} 已死亡")
        if type(target.get("hp")) is not int:
            raise EngineRule("TARGET_INVALID", f"{name} 缺少有效 HP")
        targets[name] = target
    if not targets:
        raise EngineRule("TARGET_INVALID", "至少需要一个目标")
    bonus, ability, dc = (args.get(field) for field in ("attack_bonus", "save_ability", "save_dc"))
    if bonus is not None:
        bonus = _integer(bonus, "attack_bonus")
    if ability is not None:
        ability, _ = check_spec(ability, "save")
        dc = _integer(dc, "save_dc", 0)
    elif dc is not None:
        raise EngineRule("SAVE_ABILITY", "提供 save_dc 时也需要 save_ability")
    half = args.get("half_on_save", False)
    if type(half) is not bool or (half and ability is None) or (bonus is not None and ability is not None):
        raise EngineRule("EFFECT_GATE", "请选择攻击或豁免；只有豁免可减半")
    for unit in targets.values():
        if bonus is not None:
            int(unit.get("ac", 10))
        elif ability is not None:
            _save_modifier(unit, ability)
    damage, heal = (_dice_expr(args[key], key) if args.get(key) is not None else None
                    for key in ("damage_dice", "heal_dice"))
    damage_type = _id(args.get("damage_type"), "damage_type")
    temp = args.get("temp_hp")
    if temp is not None:
        temp = _dice_expr(temp, "temp_hp") if isinstance(temp, str) else _integer(temp, "temp_hp", 0)
    add = _conditions(args.get("conditions_add", []), "conditions_add")
    remove = _conditions(args.get("conditions_remove", []), "conditions_remove")
    shift = args.get("distance_shift")
    if shift is not None:
        if type(shift) is not int or not -2 <= shift <= 2:
            shift = _band(shift)
        spatial = data.get("spatial") or {}
        if (not spatial.get("active") or spatial.get("model") != "lane" or actor_name in targets
                or any(dnd_hub.unit_pos(unit, data) is None for unit in (actor, *targets.values()))):
            raise EngineRule("DISTANCE_SHIFT", "距离变更需要距离档战斗中的两个不同单位")
    slot = args.get("slot_level_cost")
    slots = actor.get("slots")
    if slot is not None:
        slot = _integer(slot, "slot_level_cost", 0)
        if slot > 9:
            raise EngineRule("SLOT_LEVEL", "法术位等级需要 0 至 9")
        slot = str(slot) if slot else None
    if slot is not None:
        if not isinstance(slots, dict) or int(slots.get(slot, 0)) < 1:
            raise EngineRule("SLOT_UNAVAILABLE", f"{actor_name} 没有 {slot} 环法术位")
    cost = args.get("resource_cost")
    charge = _resource_charge(actor, cost) if cost is not None else None
    if not any((damage, heal, temp is not None, add, remove, shift is not None)):
        raise EngineRule("EMPTY_EFFECT", "结算至少需要一个伤害、治疗、临时 HP、状态或距离效果")
    dnd_hub.assert_graph_write_ready(data)
    saved = deepcopy(data)
    try:
        lines = [f"{actor_name} · {label}"]
        slot_remaining = None
        if slot is not None:
            slot_remaining = int(slots[slot]) - 1
            lines.append(f"消耗 {slot} 环法术位 ×1，剩余 {slot_remaining}")
        if charge is not None:
            holder, key, cost = charge
            lines.append(f"消耗 {cost['name']} ×{cost['amount']}，剩余 {cost['remaining']}")
        shared_damage = None
        rows = []
        for name, unit in targets.items():
            applies, gate = _effect_gate(unit, bonus, ability, dc)
            row = {"name": name, "gate": gate, "hp_before": unit["hp"], "temp_hp_before": unit.get("temp_hp", 0)}
            if damage and (applies or half):
                critical = bool(gate and gate.get("critical"))
                if bonus is not None:
                    rolled = _damage_roll(damage, critical)
                else:
                    if shared_damage is None:
                        shared_damage = dice.roll(damage)
                    rolled = shared_damage
                row["damage_roll"] = rolled
                row["half"] = not applies
                row["damage"] = max(0, rolled["total"]) // (2 if row["half"] else 1)
                if row["damage"]:
                    followup = dnd5e.apply_damage_with_followup(data, name, row["damage"], crit=critical,
                                                              target_entity_id=unit.get("entity_id"))
                    row["damage_event"] = followup.pop("event")
                    row.update(followup)
            elif damage:
                row["damage"] = 0
            if applies and not dnd_hub.is_dead(unit):
                if heal:
                    row["heal_roll"] = dice.roll(heal)
                    amount = max(0, row["heal_roll"]["total"])
                    previous = unit["hp"]
                    if amount:
                        dnd_hub.heal(data, name, amount)
                    if previous <= 0 < unit["hp"]:
                        unit.pop("death", None)
                        row["woke"] = True
                    row["healed"] = unit["hp"] - previous
                if temp is not None:
                    if isinstance(temp, str):
                        row["temp_hp_roll"] = dice.roll(temp)
                    dnd_hub.add_temp(data, name, temp if type(temp) is int else max(0, row["temp_hp_roll"]["total"]))
                present = unit.get("conditions") or {}
                row["conditions_removed"] = [condition for condition in remove if condition in present]
                for condition in row["conditions_removed"]:
                    dnd_hub.clear_condition(unit, condition)
                for condition in add:
                    dnd_hub.set_condition(unit, condition, src=label, by=actor_name, by_entity_id=actor.get("entity_id"))
                row["conditions_added"] = add
                if shift is not None:
                    row["distance"] = _shift_band(data, actor, unit, shift)
            row.update(hp=unit["hp"], max_hp=unit.get("max", unit["hp"]), temp_hp=unit.get("temp_hp", 0))
            lines.append(_effect_line(row, damage_type))
            rows.append(row)
        if slot is not None:
            slots[slot] = slot_remaining
        if charge is not None:
            holder[key] = cost["remaining"]
        sync_distance_bands(data)
        result = {"effect_id": effect_id, "actor": actor_name, "label": label, "targets": rows,
                  "damage_type": damage_type, "slot_level_cost": int(slot) if slot is not None else None,
                  "slots_remaining": slots.get(slot) if isinstance(slots, dict) else None,
                  "resource_cost": cost, "block_text": block(lines)}
        ctx.combat("effect_applied", actor=actor_name, target=next(iter(targets)) if len(targets) == 1 else None,
                   data=result, block_text=result["block_text"])
        return remember(data, "effects", effect_id, result)
    except BaseException:
        _restore_in_place(data, saved)
        raise


def _items(value, field):
    if not isinstance(value, list):
        raise EngineRule("ARGS", f"{field} 需要物品数组")
    items = {}
    for entry in value:
        if isinstance(entry, dict):
            name = _text(entry.get("name") or entry.get("item"), field)
            count = _integer(entry.get("qty", entry.get("count", entry.get("quantity", 1))), field, 1)
        else:
            name, count = _text(entry, field), 1
        items[name] = items.get(name, 0) + count
    return items


def fact_fields(args):
    known_by = args.get("known_by")
    if isinstance(known_by, str):
        known_by = [known_by]
    if known_by is not None:
        known_by = _labels(known_by, "known_by")
    conditions = args.get("conditions")
    if conditions is not None and not isinstance(conditions, (str, list, dict)):
        raise EngineRule("ARGS", "conditions 需要文字、数组或对象")
    return {"text": _text(args.get("text"), "text"), "kind": _text(args.get("kind", "fact"), "kind"),
            "known_by": known_by, "conditions": deepcopy(conditions)}


def record_fact(data, args, ctx):
    fact_id = _id(args.get("fact_id"), "fact_id")
    prior = replay(data, "facts", fact_id)
    if prior is not None:
        return prior
    fact = fact_fields(args)
    location = _id(args.get("location_id"), "location_id")
    delta = _integer(args.get("gold_delta", 0), "gold_delta")
    add = _items(args.get("items_add", []), "items_add")
    remove = _items(args.get("items_remove", []), "items_remove")
    inventory = data.get("inventory") or {}
    gold = int(inventory.get("gold", 0)) + delta
    if gold < 0:
        raise EngineRule("GOLD_UNAVAILABLE", "金币不足")
    existing = inventory.get("items") or {}
    for name, count in remove.items():
        if dnd_hub._item_count(existing.get(name, 0)) + add.get(name, 0) < count:
            raise EngineRule("ITEM_UNAVAILABLE", f"物品不足：{name}")
    dnd_hub.assert_graph_write_ready(data)
    campaign = data.setdefault("campaign", {})
    previous = campaign.get("location")
    if location is not None and location != previous:
        if (data.get("combat") or {}).get("active"):
            raise EngineRule("IN_COMBAT", "战斗进行中不能切换场景")
        try:
            dnd_hub.move(data, location)
        except KeyError as exc:
            raise EngineRule("LOCATION_UNKNOWN", str(exc).strip("'")) from exc
        if previous and ctx.scene_leave:
            ctx.scene_leave(previous, cause="record_fact")
        if ctx.scene_enter:
            ctx.scene_enter(location, cause="record_fact")
        else:
            ctx.emit("scene.entered", {"location_id": location, "cause": "record_fact"})
    if fact_id is None:
        used = {row.get("fact_id") for row in campaign.get("facts") or [] if isinstance(row, dict)}
        fact_id = ctx.next_id("ft")
        while fact_id in used:
            fact_id = ctx.next_id("ft")
    fact.update(fact_id=fact_id, location_id=location or campaign.get("location"))
    campaign.setdefault("facts", []).append(fact)
    if fact["kind"] in (*config.STANDING_KINDS, "standing"):
        campaign.setdefault("standing", []).append(deepcopy(fact))
    data.setdefault("inventory", {})["gold"] = gold
    for name, count in add.items():
        dnd_hub.add_item(data, name, count)
    for name, count in remove.items():
        dnd_hub.remove_item(data, name, count)
    result = {**fact, "gold_delta": delta, "gold": gold, "items_add": add, "items_remove": remove}
    ctx.emit("engine.fact", result)
    return remember(data, "facts", fact_id, result)
