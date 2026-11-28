# -*- coding: utf-8 -*-
"""D1 character option support registry.

This is a contract layer, not a second rules engine. It separates three
questions that used to be conflated:

  rules_legal           is the option legal under the declared rules/source?
  template_persistence  can it be saved into a character template?
  mechanical_execution  is there an actual executor today?

It also keeps combat_binding (D2) and level_band/source/optional_expansion.
The checked-in core-spell table is a D3 priority list, not an allowlist.
"""
import json
import os
from copy import deepcopy
from functools import lru_cache

import dnd_hub

SCHEMA = "dnd.character-support/1"
CORE_SPELLS_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "character-core-spells.json")
EXTRA_GRANTS_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "character-extra-grants.json")
CLASS_GUIDE_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "character-class-guide.json")
SELECTED_WEAPONS = {"刺剑", "短剑", "匕首", "短弓"}
SELECTED_FEATS = {"警觉", "演员"}
SELECTED_BACKGROUND = "骗子"
DEFAULT_RACES = {"半精灵", "精灵"}
DEFAULT_SUBRACES = {"高等精灵"}

LEGALITY = {"legal", "illegal", "unknown"}
PERSISTENCE = {"saveable", "blocked"}
EXECUTION = {"executable", "partial", "data_only", "unsupported"}
STATUSES = LEGALITY | PERSISTENCE | EXECUTION
PHB_SOURCES = {"PHB"}
KNOWN_2014_SOURCES = {"PHB", "XGE", "TCE", "SCAG", "EGtW", "AcqInc.", "FTD", "SCC", "GTR"}


def _load(path):
    with open(path, encoding="utf-8-sig") as handle:
        return json.load(handle)


@lru_cache(maxsize=1)
def core_spells():
    data = _load(CORE_SPELLS_PATH)
    if data.get("schema") != "dnd.character-core-spells/1" or not isinstance(data.get("classes"), dict):
        raise ValueError("character-core-spells.json schema 不受支持")
    return data


@lru_cache(maxsize=1)
def extra_grants():
    data = _load(EXTRA_GRANTS_PATH)
    if data.get("schema") != "dnd.character-extra-grants/1" or not isinstance(data.get("grants"), list):
        raise ValueError("character-extra-grants.json schema 不受支持")
    return data


@lru_cache(maxsize=1)
def class_guide():
    data = _load(CLASS_GUIDE_PATH)
    if data.get("schema") != "dnd.character-class-guide/1" or not isinstance(data.get("classes"), dict):
        raise ValueError("character-class-guide.json schema 不受支持")
    return data


@lru_cache(maxsize=1)
def _core_map():
    result = {}
    for cls, rows in core_spells()["classes"].items():
        for row in rows:
            result.setdefault(row["name"], {})[cls] = deepcopy(row)
    return result


def _subclass_level(cls, cd):
    levels = []
    for sd in (cd.get("subclasses") or {}).values():
        levels.extend(int(k) for k in (sd.get("features") or {}))
    return min(levels) if levels else 3


def _status(rules_legal, template_persistence, mechanical_execution, level_band, reason, *,
            source=None, rules_version=None, optional_expansion=False,
            combat_binding="unsupported", gaps=None):
    if rules_legal not in LEGALITY or template_persistence not in PERSISTENCE or mechanical_execution not in EXECUTION:
        raise ValueError((rules_legal, template_persistence, mechanical_execution))
    return {"rules_legal": rules_legal, "template_persistence": template_persistence,
            "mechanical_execution": mechanical_execution, "combat_binding": combat_binding,
            "level_band": level_band, "source": source, "rules_version": rules_version,
            "optional_expansion": bool(optional_expansion), "reason": reason,
            "gaps": deepcopy(gaps or [])}


def _class_status(name):
    # combat_binding now means "can enter v3 base action" (attack/move), not
    # "all class features execute". mechanical_execution remains the feature
    # executor axis.
    if name in ("Bard", "Rogue"):
        return _status("legal", "saveable", "partial", "1-3",
                       "建卡/升级交付可定位；v3 只对默认卡实际执行；桌面绑定在 D2。",
                       source="classes5e.json", rules_version="2014（六库，无逐条 src）",
                       combat_binding="partial")
    return _status("legal", "saveable", "data_only", "1-3",
                   "建卡/升级数据可定位；基础 v3 行动可进入，该职业特性无执行器。",
                   source="classes5e.json", rules_version="2014（六库，无逐条 src）",
                   combat_binding="partial")


def _subclass_status(cls, sn):
    if (cls, sn) in (("Bard", "Lore"), ("Rogue", "Thief")):
        return _status("legal", "saveable", "partial", "1-3",
                       "默认卡实际进入 v3；其余子职特性未执行。",
                       source="classes5e.json subclasses[].src", rules_version="2014（PHB）",
                       combat_binding="partial")
    if (cls, sn) == ("Wizard", "Abjuration"):
        return _status("legal", "saveable", "data_only", "1-3",
                       "子职特性仅文本；Abjuration 不在 SRD 2014/2024 清单，来源映射待核。",
                       source="classes5e.json subclasses[].src", rules_version="2014（PHB；SRD 清单无此项）")
    return _status("legal", "saveable", "data_only", "1-3",
                   "子职选择/文本可交付；无 v3 执行器。",
                   source="classes5e.json subclasses[].src", rules_version="2014（PHB）")


def _race_status(name, sub=False):
    default = (name in DEFAULT_SUBRACES) if sub else (name in DEFAULT_RACES)
    return _status("legal", "saveable", "partial", "1-3",
                   "建卡可应用 ASI/速度；特性仅文本；v3 RACE_MAP/selected_party 只覆盖默认卡。",
                   source="races5e.json", rules_version="未确认（src=needs_source）",
                   combat_binding="partial" if default else "unsupported")


def _background_status(name, supported):
    if not supported:
        return _status("legal", "blocked", "data_only", "1-3",
                       "规则上合法，但 skills 为复合散文、未结构化；模板无法保存该技能选择。",
                       source="backgrounds5e.json", rules_version="未确认（src=needs_source）")
    if name == SELECTED_BACKGROUND:
        return _status("legal", "saveable", "partial", "1-3",
                       "技能并入 skill_prof；骗子另有 world_social 来源；feature 文本仅展示。",
                       source="backgrounds5e.json", rules_version="未确认（src=needs_source）",
                       combat_binding="partial")
    return _status("legal", "saveable", "partial", "1-3",
                   "技能并入 skill_prof；feature/tools/languages 未消费。",
                   source="backgrounds5e.json", rules_version="未确认（src=needs_source）")


def _equipment_status(cat, name):
    if cat == "weapons":
        selected = name in SELECTED_WEAPONS
        return _status("legal", "saveable", "partial", "1-3",
                       "建卡可派生 attack；v3 只对默认卡武器真实执行；不校验熟练/背包。",
                       source="equipment5e.json", rules_version="未确认（无 src）",
                       combat_binding="partial" if selected else "unsupported")
    if cat == "armor":
        return _status("legal", "saveable", "partial", "1-3",
                       "建卡可派生 AC；力量/隐匿/熟练未消费；无运行时装备实例。",
                       source="equipment5e.json", rules_version="未确认（无 src）")
    return _status("legal", "blocked", "data_only", "1-3",
                   "规则数据存在；D1 模板只保存 weapon/armor/shield，gear/tools 尚无字段。",
                   source="equipment5e.json", rules_version="未确认（无 src）")


def _feat_status(name, feat):
    mech = feat.get("mech") or {}
    if name == "韧性":
        return _status("legal", "saveable", "partial", "1-3",
                       "规则合法、可保存；属性选择/属性加值/豁免熟练三处尚未执行。",
                       source="feats5e.json", rules_version="2014（PHB）",
                       gaps=["attribute_choice", "attribute_increase", "save_proficiency"])
    if mech:
        return _status("legal", "saveable", "partial", "1-3",
                       "mech 被 derive_character 消费；不校验前置/等级/重复。",
                       source="feats5e.json", rules_version="2014（PHB）",
                       combat_binding="partial" if name in SELECTED_FEATS else "unsupported")
    return _status("legal", "saveable", "data_only", "1-3",
                   "规则合法、可保存；只有 desc 文本，无 mech。",
                   source="feats5e.json", rules_version="2014（PHB）")


def _spell_meta(spell):
    src = spell.get("src")
    known = src in KNOWN_2014_SOURCES
    return {"source": "spells5e.json", "rules_version": "2014" if known else "未确认",
            "optional_expansion": bool(src and src not in PHB_SOURCES and src in KNOWN_2014_SOURCES)}


def _spell_status(name, spell, cmap):
    core = cmap.get(name)
    selected = any(row.get("status") == "executable" for row in (core or {}).values())
    meta = _spell_meta(spell)
    classes = set(spell.get("classes") or [])
    level = int(spell.get("level", -1))
    if classes == {"special"}:
        return _status("illegal", "blocked", "data_only", "1-20",
                       "classes 仅 special，12 基础职业不可学。",
                       source=meta["source"], rules_version=meta["rules_version"],
                       optional_expansion=meta["optional_expansion"])
    if spell.get("src") == "needs_source":
        return _status("unknown", "saveable", "data_only", "1-3" if level <= 2 else "1-20",
                       "src=needs_source；来源未确认；可保存但无执行器。",
                       source=meta["source"], rules_version=meta["rules_version"],
                       optional_expansion=False)
    if level > 2:
        return _status("legal", "blocked", "data_only", "1-20",
                       "规则上合法，但超出 1–3 模板可保存环阶；D3 不在首发。",
                       source=meta["source"], rules_version=meta["rules_version"],
                       optional_expansion=meta["optional_expansion"])
    if selected:
        return _status("legal", "saveable", "executable", "1-3",
                       "8 个已选法术之一；v3 有执行器。",
                       source=meta["source"], rules_version=meta["rules_version"],
                       optional_expansion=meta["optional_expansion"], combat_binding="executable")
    return _status("legal", "saveable", "data_only", "1-3",
                   "规则合法、可保存；当前无执行器（D3 核心优先清单可覆盖）。",
                   source=meta["source"], rules_version=meta["rules_version"],
                   optional_expansion=meta["optional_expansion"])


@lru_cache(maxsize=1)
def _all_class_spells():
    return {name: deepcopy(spell) for name, spell in dnd_hub.spell_lib().items()}


def class_spell_choices(cls):
    result = {}
    core_names = {row["name"] for row in core_spells()["classes"].get(cls, [])}
    for name, spell in _all_class_spells().items():
        if cls not in (spell.get("classes") or []):
            continue
        level = int(spell.get("level", -1))
        if level < 0 or level > 2:
            continue
        meta = _spell_meta(spell)
        result.setdefault(str(level), []).append({
            "name": name, "level": level, "core_priority": name in core_names,
            "src": spell.get("src"), "rules_version": meta["rules_version"],
            "optional_expansion": meta["optional_expansion"],
        })
    for rows in result.values():
        rows.sort(key=lambda row: (not row["core_priority"], row["name"]))
    return result


@lru_cache(maxsize=1)
def build_support():
    classes = dnd_hub.class_lib()
    races = dnd_hub.race_lib()
    backgrounds = dnd_hub.background_lib()
    equipment = dnd_hub.equipment_lib()
    feats = dnd_hub.feat_lib()
    spells = dnd_hub.spell_lib()
    cmap = _core_map()
    out = {"schema": SCHEMA, "version": "2026-11-11", "classes": {}, "subclasses": {},
           "races": {}, "subraces": {}, "backgrounds": {}, "feats": {}, "spells": {},
           "equipment": {}, "core_spells": core_spells()["classes"],
           "extra_grants": extra_grants()["grants"],
           "status_vocabulary": {"rules_legal": sorted(LEGALITY),
                                 "template_persistence": sorted(PERSISTENCE),
                                 "mechanical_execution": sorted(EXECUTION),
                                 "combat_binding": ["partial", "executable", "unsupported"]}}
    for cls, cd in classes.items():
        out["classes"][cls] = _class_status(cls)
        for sn in (cd.get("subclasses") or {}):
            out["subclasses"][f"{cls}/{sn}"] = _subclass_status(cls, sn)
    for rn, race in races.items():
        out["races"][rn] = _race_status(rn)
        for sn in (race.get("subraces") or {}):
            out["subraces"][f"{rn}/{sn}"] = _race_status(sn, sub=True)
    for bn, bg in backgrounds.items():
        skills = list(bg.get("skills") or [])
        supported = all(s in dnd_hub.SKILL_ABILITY for s in skills)
        out["backgrounds"][bn] = _background_status(bn, supported)
    for cat in ("weapons", "armor", "gear", "tools"):
        out["equipment"][cat] = {}
        for name in (equipment.get(cat) or {}):
            out["equipment"][cat][name] = _equipment_status(cat, name)
    for fn, feat in feats.items():
        out["feats"][fn] = _feat_status(fn, feat)
    for sn, spell in spells.items():
        out["spells"][sn] = _spell_status(sn, spell, cmap)
    return out


def support_for(kind, key):
    data = build_support()
    if kind == "subclass":
        row = data["subclasses"].get(key)
    elif kind == "subrace":
        row = data["subraces"].get(key)
    elif kind == "equipment":
        cat, _, name = key.partition("/")
        row = (data["equipment"].get(cat) or {}).get(name)
    else:
        row = (data.get(kind) or {}).get(key)
    return deepcopy(row)


def subclass_level(cls):
    cd = dnd_hub.class_lib().get(cls) or {}
    return _subclass_level(cls, cd)


def spell_mode(cls):
    cd = dnd_hub.class_lib().get(cls) or {}
    if cd.get("caster") == "pact":
        return "pact"
    if "spells_known" in cd:
        return "known"
    if cd.get("prepare_formula"):
        return "prepared"
    return "none"


def max_spell_level(cls, level):
    cd = dnd_hub.class_lib().get(cls) or {}
    caster = cd.get("caster")
    if caster == "pact":
        return int((cd.get("pact_slot_level") or {}).get(str(level), 0) or 0)
    if caster not in ("full", "half"):
        return 0
    slots = (cd.get("spell_slots") or {}).get(str(level)) or {}
    return max((int(k) for k, v in slots.items() if int(v) > 0), default=0)


def caps(cls, level, scores=None):
    cd = dnd_hub.class_lib().get(cls) or {}
    mode = spell_mode(cls)
    scores = scores or {}
    max_level = max_spell_level(cls, level)
    known = (cd.get("spells_known") or {}).get(str(level))
    cantrips = (cd.get("cantrips_known") or {}).get(str(level))
    prepared = None
    if mode == "prepared":
        formula = cd.get("prepare_formula")
        ability = cd.get("casting_ability")
        mod = dnd_hub._amod(scores.get(ability, 10)) if ability else 0
        base = level // 2 if formula == "half_level+mod" else level
        prepared = max(1, base + mod) if max_level > 0 else None
    if max_level <= 0:
        if known is not None:
            known = 0
        if cantrips is not None:
            cantrips = 0
    spellbook_max = None
    if cd.get("spellbook_gain_per_level") is not None:
        spellbook_max = 6 + int(cd["spellbook_gain_per_level"]) * max(0, int(level) - 1)
    return {"mode": mode, "max_spell_level": max_level,
            "spells_known": int(known) if known is not None else None,
            "cantrips_known": int(cantrips) if cantrips is not None else None,
            "prepared_max": prepared, "spellbook_max": spellbook_max,
            "subclass_level": subclass_level(cls),
            "caster": cd.get("caster"), "casting_ability": cd.get("casting_ability")}


def class_features(cls, subclass, level):
    cd = dnd_hub.class_lib().get(cls) or {}
    rows = []
    for lv in range(1, int(level) + 1):
        for name in (cd.get("features") or {}).get(str(lv), []):
            rows.append({"level": lv, "name": name, "source": "class"})
        if subclass:
            for name in (((cd.get("subclasses") or {}).get(subclass) or {}).get("features") or {}).get(str(lv), []):
                rows.append({"level": lv, "name": name, "source": "subclass"})
    return rows


def extra_grants_for(cls, subclass, level, choice=None):
    rows = []
    for grant in extra_grants()["grants"]:
        if grant.get("class") != cls or grant.get("subclass") != subclass:
            continue
        if int(grant.get("level", 0)) > int(level):
            continue
        row = {k: deepcopy(v) for k, v in grant.items() if k != "choices"}
        if grant.get("requires_choice"):
            chosen = choice if choice in (grant.get("choices") or {}) else None
            row["choice"] = chosen
            row["spells"] = deepcopy((grant.get("choices") or {}).get(chosen) or [])
            if chosen is None:
                row["missing"] = f"需要选择 {grant['requires_choice']}"
        else:
            row["spells"] = deepcopy(grant.get("spells") or [])
        row["rules_legal"] = "legal"
        row["rules_version"] = "2014"
        row["source"] = grant.get("source")
        row["optional_expansion"] = bool(grant.get("optional_expansion"))
        row["combat_binding"] = "unsupported"
        row["mechanical_execution"] = "data_only"
        row["template_persistence"] = "saveable" if not row.get("missing") else "blocked"
        row["count"] = len(row.get("spells") or [])
        rows.append(row)
    return rows


def core_spells_for(cls):
    return core_spells()["classes"].get(cls, [])


def all_core_spells():
    names = []
    for rows in core_spells()["classes"].values():
        names.extend(row["name"] for row in rows)
    return sorted(set(names))
