# -*- coding: utf-8 -*-
"""D1 character contract: validate, preview, and build a level 1-3 template.

The engine remains the mechanical authority. This module normalizes the
builder spec, validates rules legality and template persistence separately,
reuses dnd_hub on disposable scratch state, and returns a versioned template.

Rules legality, template persistence, and mechanical execution are three
separate axes; the core-spell table is a D3 priority list, not an allowlist.
"""
from copy import deepcopy
import datetime
import uuid

import dnd_hub
from . import character_support


TEMPLATE_SCHEMA = "dnd.character-template/1"
MAX_LEVEL = 3
DEFAULT_LEVEL = 3
MAX_TAG_LENGTH = 24
MAX_TAGS = 8
ALLOWED_SPEC_KEYS = {
    "name", "race", "subrace", "race_asi_choice", "background", "class", "subclass",
    "subclass_choice", "scores", "skill_choices", "feats", "equipment",
    "cantrips", "spells", "prepared", "spellbook", "expertise",
    "starting_level", "level_choices", "persona",
}
LEVEL_CHOICE_KEYS = {"spells", "cantrips", "prepared", "spellbook", "expertise", "subclass", "subclass_choice"}


def normalize_tags(raw_tags):
    if raw_tags is None:
        return []
    if not isinstance(raw_tags, list):
        _fail("CHARACTER_TAGS_INVALID", "版本标签必须是列表。", fields=["tags"])
    result = []
    for item in raw_tags:
        if not isinstance(item, str):
            _fail("CHARACTER_TAGS_INVALID", "版本标签每项必须是字符串。", fields=["tags"])
        tag = item.strip()
        if not tag:
            continue
        if len(tag) > MAX_TAG_LENGTH:
            _fail("CHARACTER_TAGS_INVALID", f"单个版本标签最多 {MAX_TAG_LENGTH} 个字。", fields=["tags"])
        if tag not in result:
            result.append(tag)
    if len(result) > MAX_TAGS:
        _fail("CHARACTER_TAGS_INVALID", f"版本标签最多 {MAX_TAGS} 个。", fields=["tags"])
    return result


def normalize_persona(raw_persona):
    if raw_persona is None:
        return {}
    if isinstance(raw_persona, str):
        return {"text": raw_persona} if raw_persona else {}
    if not isinstance(raw_persona, dict):
        _fail("CHARACTER_SPEC_INVALID", "persona 必须是对象或字符串。", fields=["persona"])
    return deepcopy(raw_persona)


class CharacterContractError(ValueError):
    def __init__(self, code, detail, *, fields=None):
        super().__init__(detail)
        self.code = code
        self.detail = detail
        self.fields = fields or []


def _fail(code, detail, fields=None):
    raise CharacterContractError(code, detail, fields=fields or [detail])


def _is_int(value):
    return type(value) is int and not isinstance(value, bool)


def _scratch():
    return {
        "meta": {"schema": dnd_hub.STATE_SCHEMA, "entity_seq": 0},
        "party": {}, "foes": {},
        "inventory": {"gold": 0, "items": {}, "xp": {}},
        "campaign": {}, "combat": {"active": False, "round": 0, "turn": 0, "order": []},
    }


def _dedupe(values):
    result = []
    for value in values or []:
        if value not in result:
            result.append(value)
    return result


def _level_choice_lists(spec):
    choices = spec.get("level_choices") or {}
    if not isinstance(choices, dict):
        _fail("CHARACTER_SPEC_INVALID", "level_choices 必须是对象。")
    out = {"spells": [], "cantrips": [], "prepared": [], "spellbook": [],
           "expertise": [], "subclass": None, "subclass_choice": None}
    for key, row in choices.items():
        if key not in ("1", "2", "3"):
            _fail("CHARACTER_SPEC_INVALID", f"level_choices 只支持 1/2/3，收到 {key!r}。")
        if row is None:
            continue
        if not isinstance(row, dict):
            _fail("CHARACTER_SPEC_INVALID", f"level_choices[{key}] 必须是对象。")
        unknown = set(row) - LEVEL_CHOICE_KEYS
        if unknown:
            _fail("CHARACTER_SPEC_INVALID", f"level_choices[{key}] 有未知字段：{sorted(unknown)}")
        for field in ("spells", "cantrips", "prepared", "spellbook", "expertise"):
            out[field].extend(row.get(field) or [])
        for field in ("subclass", "subclass_choice"):
            if row.get(field):
                if out[field] and out[field] != row[field]:
                    _fail("CHARACTER_SPEC_INVALID", f"level_choices 里的 {field} 不一致。")
                out[field] = row[field]
    return out


def normalize_spec(spec, *, default_level=DEFAULT_LEVEL):
    if not isinstance(spec, dict):
        _fail("CHARACTER_SPEC_INVALID", "spec 必须是对象。")
    unknown = set(spec) - ALLOWED_SPEC_KEYS
    if unknown:
        _fail("CHARACTER_SPEC_INVALID", f"spec 有未知字段：{sorted(unknown)}")
    level = spec.get("starting_level", default_level)
    if level is None:
        level = default_level
    if not _is_int(level) or not 1 <= level <= MAX_LEVEL:
        _fail("CHARACTER_LEVEL_INVALID", f"starting_level 必须是 1/2/3 的整数（收到 {level!r}）。")
    if "name" not in spec or not isinstance(spec["name"], str) or not spec["name"].strip():
        _fail("CHARACTER_NAME_REQUIRED", "角色名不能为空。")
    for key in ("race", "background", "class"):
        if key not in spec or not isinstance(spec[key], str) or not spec[key].strip():
            _fail("CHARACTER_SPEC_INVALID", f"缺 {key}。")
    choices = _level_choice_lists(spec)
    final = {}
    for field in ("spells", "cantrips", "expertise"):
        final[field] = _dedupe(list(spec.get(field) or []) + choices[field])
    # Presence matters: absent prepared/spellbook falls back to spells for
    # prepared casters, while an explicit [] means "none".
    for field in ("prepared", "spellbook"):
        if field in spec or choices[field]:
            final[field] = _dedupe(list(spec.get(field) or []) + choices[field])
    subclass = spec.get("subclass") or choices["subclass"]
    subclass_choice = spec.get("subclass_choice") or choices["subclass_choice"]
    return {
        **deepcopy({k: v for k, v in spec.items()
                    if k not in ("spells", "cantrips", "prepared", "spellbook", "expertise",
                                 "level_choices", "subclass", "subclass_choice")}),
        "starting_level": level, "subclass": subclass, "subclass_choice": subclass_choice,
        **final, "level_choices": deepcopy(spec.get("level_choices") or {}),
        "persona": deepcopy(spec.get("persona") or {}),
    }


def _validate_subclass(spec, level):
    cls = spec["class"]
    cd = dnd_hub.class_lib().get(cls) or {}
    sub_level = character_support.subclass_level(cls)
    subclass = spec.get("subclass")
    if level >= sub_level:
        if not subclass:
            _fail("CHARACTER_SUBCLASS_REQUIRED", f"{cls} 从 L{sub_level} 起必须选子职。")
        if subclass not in (cd.get("subclasses") or {}):
            _fail("CHARACTER_SUBCLASS_INVALID", f"{cls} 没有子职「{subclass}」。")
    elif subclass:
        _fail("CHARACTER_SUBCLASS_INVALID", f"{cls} 的 {subclass} 要到 L{sub_level} 才获得；当前 L{level} 不接受子职。")
    return subclass if level >= sub_level else None


def _norm_feat(entry):
    if isinstance(entry, str):
        return {"name": entry, "choice": {}}
    if isinstance(entry, dict):
        name = entry.get("name")
        choice = entry.get("choice") or {}
        if not isinstance(name, str) or not name.strip():
            _fail("CHARACTER_FEATS_INVALID", "专长条目缺 name。")
        if not isinstance(choice, dict):
            _fail("CHARACTER_FEATS_INVALID", f"专长「{name}」的 choice 必须是对象。")
        return {"name": name, "choice": deepcopy(choice)}
    _fail("CHARACTER_FEATS_INVALID", "专长条目必须是名称或 {name, choice}。")


def _validate_feats(spec):
    race, subrace = spec.get("race"), spec.get("subrace")
    entries = [_norm_feat(x) for x in (spec.get("feats") or [])]
    names = [x["name"] for x in entries]
    if len(set(names)) != len(names):
        _fail("CHARACTER_FEATS_INVALID", "专长不能重复。")
    variant_human = race == "人类" and subrace == "人类变体"
    if variant_human:
        if len(entries) != 1:
            _fail("CHARACTER_FEATS_INVALID", "2014 变体人类在 L1 必须恰好选 1 个专长。")
    elif entries:
        _fail("CHARACTER_FEATS_INVALID", "1–3 级只有 2014 变体人类能在 L1 拿专长。")
    create_feats, deferred, gaps = [], [], []
    for entry in entries:
        fd = dnd_hub.feat_lib().get(entry["name"])
        if not fd:
            _fail("CHARACTER_FEATS_INVALID", f"未知专长：{entry['name']}")
        status = character_support.support_for("feats", entry["name"])
        if status and status["rules_legal"] != "legal":
            _fail("CHARACTER_FEATS_INVALID", f"专长「{entry['name']}」规则状态不是 legal：{status['reason']}")
        half = (fd.get("mech") or {}).get("half_asi")
        if half and len(half) != 1:
            # Multi-candidate half-feat: save it, but do not pretend the
            # attribute/save parts are executed. 韧性 is the current example.
            deferred.append(entry)
            gaps.append({"feat": entry["name"], "gaps": ["attribute_choice", "attribute_increase", "save_proficiency"],
                         "detail": {"choice_received": bool(entry.get("choice")),
                                    "attribute_choice": "模板可保存 choice，但建卡 UI/校验尚未把它作为必填结构。",
                                    "attribute_increase": "create_character 只支持恰 1 个候选的 half_asi；多候选未应用 +1。",
                                    "save_proficiency": "create_character/apply_levelup 未应用该专长的豁免熟练。"}})
        else:
            create_feats.append(entry["name"])
    return create_feats, deferred, gaps


def _allowed_spells(cls):
    result = {}
    for name, spell in dnd_hub.spell_lib().items():
        if cls in (spell.get("classes") or []):
            result[name] = spell
    return result


def _check_spell_list(names, label, allowed, *, level_min, level_max, cap):
    rows = _dedupe(names)
    if cap is not None and len(rows) > int(cap):
        _fail("CHARACTER_SPELLS_INVALID", f"{label}最多 {cap} 个（收到 {len(rows)}）。")
    for name in rows:
        spell = allowed.get(name)
        if spell is None:
            _fail("CHARACTER_SPELLS_INVALID", f"「{name}」不是该职业在当前规则下的合法法术。")
        level = int(spell.get("level", -1))
        if not level_min <= level <= level_max:
            _fail("CHARACTER_SPELLS_INVALID",
                  f"「{name}」是 {level} 环，不在 {label} 的 {level_min}–{level_max} 环范围。")
    return rows


def _validate_spells(spec, level, caps):
    cls = spec["class"]
    mode = caps["mode"]
    allowed = _allowed_spells(cls)
    max_level = int(caps["max_spell_level"])
    cantrips = _check_spell_list(spec.get("cantrips") or [], f"{cls} 戏法", allowed,
                                 level_min=0, level_max=0, cap=caps.get("cantrips_known"))
    if mode == "none":
        for field in ("spells", "prepared", "spellbook"):
            if spec.get(field):
                _fail("CHARACTER_SPELLS_INVALID", f"{cls} 在 L{level} 不是施法职业，不能带 {field}。")
        return cantrips, [], [], [], []
    if mode in ("known", "pact"):
        known = _check_spell_list(spec.get("spells") or [], f"{cls} 已知法术", allowed,
                                  level_min=1, level_max=max_level, cap=caps.get("spells_known"))
        if spec.get("prepared") or spec.get("spellbook"):
            _fail("CHARACTER_SPELLS_INVALID", f"{cls} 是已知制，不应填 prepared/spellbook。")
        return cantrips, known, [], [], []
    prepared = _check_spell_list(spec.get("prepared") if spec.get("prepared") is not None else spec.get("spells") or [],
                                 f"{cls} 准备法术", allowed,
                                 level_min=1, level_max=max_level, cap=caps.get("prepared_max"))
    if mode != "prepared" or caps.get("spellbook_max") is None:
        if spec.get("spellbook"):
            _fail("CHARACTER_SPELLS_INVALID", f"{cls} 不是法术书职业，不应填 spellbook。")
        return cantrips, [], prepared, [], []
    # Wizard: spellbook and prepared are separate; prepared must be a subset.
    spellbook = _check_spell_list(spec.get("spellbook") if spec.get("spellbook") is not None else prepared,
                                  f"{cls} 法术书", allowed,
                                  level_min=1, level_max=max_level, cap=caps.get("spellbook_max"))
    not_in_book = [name for name in prepared if name not in spellbook]
    if not_in_book:
        _fail("CHARACTER_SPELLS_INVALID", f"准备法术必须来自法术书：{not_in_book}")
    if not spellbook and prepared:
        _fail("CHARACTER_SPELLS_INVALID", "法师准备法术必须来自法术书。")
    return cantrips, [], prepared, spellbook, []


def _validate_expertise(spec, unit, level):
    cd = dnd_hub.class_lib().get(spec["class"]) or {}
    total = sum(int((cd.get("expertise_levels") or {}).get(str(lv), 0)) for lv in range(1, level + 1))
    picks = _dedupe(spec.get("expertise") or [])
    if len(picks) != total:
        _fail("CHARACTER_EXPERTISE_INVALID", f"{spec['class']} 在 L{level} 需要恰好 {total} 个专精（收到 {len(picks)}）。")
    prof = set((unit.get("build") or {}).get("skill_prof") or [])
    bad = [name for name in picks if name not in prof]
    if bad:
        _fail("CHARACTER_EXPERTISE_INVALID", f"专精必须是已熟练技能：{bad}")
    return picks


def _build_unit(spec, level):
    cls = spec["class"]
    subclass = _validate_subclass(spec, level)
    create_feats, deferred, feat_gaps = _validate_feats(spec)
    # Level 1 is created without spells/feats that the engine cannot apply.
    # Final lists are validated after race/feat scores are known.
    l1_spec = {
        "name": spec["name"], "race": spec["race"], "background": spec["background"],
        "class": cls, "scores": spec.get("scores"), "skill_choices": spec.get("skill_choices") or [],
        "equipment": spec.get("equipment") or {}, "feats": create_feats,
        "cantrips": [], "spells": [],
    }
    for key in ("subrace", "race_asi_choice"):
        if spec.get(key) is not None:
            l1_spec[key] = spec[key]
    if subclass:
        l1_spec["subclass"] = subclass
    scratch = _scratch()
    result = dnd_hub.create_character(scratch, l1_spec)
    if not result.get("ok"):
        raise CharacterContractError("CHARACTER_BUILD_INVALID", result.get("error") or "建卡校验失败。")
    name = spec["name"]
    for lv in range(2, level + 1):
        scratch.setdefault("inventory", {}).setdefault("xp", {})[name] = dnd_hub.level_xp(lv)
        opt = dnd_hub.levelup_options(scratch, name, cls=cls)
        if not opt.get("ok"):
            raise CharacterContractError("CHARACTER_LEVELUP_INVALID", opt.get("error") or f"L{lv} 升级选项失败。")
        if opt.get("asi", {}).get("need"):
            raise CharacterContractError("CHARACTER_LEVELUP_INVALID", "1–3 级不应出现 ASI 级。")
        stepped = dnd_hub.apply_levelup(scratch, name, {"class": cls})
        if not stepped.get("ok"):
            raise CharacterContractError("CHARACTER_LEVELUP_INVALID", stepped.get("error") or f"L{lv} 升级失败。")
    unit = scratch["party"][name]
    if deferred:
        feats_list = unit.setdefault("build", {}).setdefault("feats", [])
        for entry in deferred:
            if not any((x.get("name") if isinstance(x, dict) else x) == entry["name"] for x in feats_list):
                feats_list.append(deepcopy(entry))
    caps = character_support.caps(cls, level, (unit.get("build") or {}).get("scores") or {})
    cantrips, known, prepared, spellbook, spell_warnings = _validate_spells(spec, level, caps)
    final_spells = _dedupe(list(cantrips) + (list(known) if known else list(prepared)))
    unit["spells"] = final_spells
    unit.setdefault("build", {})["skill_expertise"] = _validate_expertise(spec, unit, level)
    dnd_hub.apply_build(scratch, name)
    unit["hp"] = unit["max"]
    if isinstance(unit.get("slots_max"), dict):
        unit["slots"] = dict(unit["slots_max"])
    if isinstance(unit.get("pact"), dict):
        unit["pact"]["left"] = unit["pact"].get("max", 0)
    for pool in (unit.get("pools") or {}).values():
        if isinstance(pool, dict):
            pool["left"] = pool.get("max", 0)
    if isinstance(unit.get("bardic"), dict):
        unit["bardic"]["left"] = unit["bardic"].get("max", 0)
    unit.pop("entity_id", None)
    return unit, subclass, cantrips, known, prepared, spellbook, feat_gaps, caps, spell_warnings


def _support_for_selection(spec, subclass, feats, cantrips, known, prepared, spellbook):
    cls = spec["class"]
    support = {"class": character_support.support_for("classes", cls),
               "subclass": character_support.support_for("subclasses", f"{cls}/{subclass}") if subclass else None,
               "race": character_support.support_for("races", spec["race"]),
               "subrace": character_support.support_for("subraces", f"{spec['race']}/{spec['subrace']}") if spec.get("subrace") else None,
               "background": character_support.support_for("backgrounds", spec["background"]),
               "feats": {name: character_support.support_for("feats", name) for name in feats},
               "spells": {name: character_support.support_for("spells", name)
                          for name in list(cantrips) + list(known) + list(prepared) + list(spellbook)},
               "equipment": {}}
    eq = spec.get("equipment") or {}
    for kind, key in (("weapon", "weapons"), ("armor", "armor")):
        if eq.get(kind):
            support["equipment"][f"{key}/{eq[kind]}"] = character_support.support_for("equipment", f"{key}/{eq[kind]}")
    return support


def _warnings(support):
    rows = []
    for kind, value in support.items():
        if isinstance(value, dict) and "rules_legal" in value:
            for axis in ("rules_legal", "template_persistence", "mechanical_execution"):
                if (axis == "rules_legal" and value.get(axis) != "legal") or \
                   (axis == "template_persistence" and value.get(axis) != "saveable") or \
                   (axis == "mechanical_execution" and value.get(axis) != "executable"):
                    rows.append({"kind": kind, "axis": axis, "status": value.get(axis), "reason": value.get("reason")})
        elif isinstance(value, dict):
            for key, row in value.items():
                if isinstance(row, dict) and "rules_legal" in row:
                    for axis in ("rules_legal", "template_persistence", "mechanical_execution"):
                        if (axis == "rules_legal" and row.get(axis) != "legal") or \
                           (axis == "template_persistence" and row.get(axis) != "saveable") or \
                           (axis == "mechanical_execution" and row.get(axis) != "executable"):
                            rows.append({"kind": kind, "key": key, "axis": axis,
                                         "status": row.get(axis), "reason": row.get("reason")})
    return rows


def _required_choices(spec, level, caps, subclass, cantrips, known, prepared, spellbook, expertise, extra_grants):
    required = []
    if level >= caps["subclass_level"] and not subclass:
        required.append({"kind": "subclass", "level": caps["subclass_level"]})
    if caps.get("cantrips_known") is not None and len(cantrips) < int(caps["cantrips_known"]):
        required.append({"kind": "cantrips", "pick": int(caps["cantrips_known"]) - len(cantrips)})
    if caps["mode"] in ("known", "pact"):
        cap = caps.get("spells_known")
        if cap is not None and len(known) < int(cap):
            required.append({"kind": "known_spells", "pick": int(cap) - len(known)})
    elif caps.get("prepared_max") is not None and len(prepared) < int(caps["prepared_max"]):
        required.append({"kind": "prepared_spells", "pick": int(caps["prepared_max"]) - len(prepared)})
    if caps.get("spellbook_max") is not None and len(spellbook) < int(caps["spellbook_max"]):
        required.append({"kind": "spellbook", "pick": int(caps["spellbook_max"]) - len(spellbook)})
    cd = dnd_hub.class_lib().get(spec["class"]) or {}
    expected_expertise = sum(int((cd.get("expertise_levels") or {}).get(str(lv), 0)) for lv in range(1, level + 1))
    if len(expertise) < expected_expertise:
        required.append({"kind": "expertise", "pick": expected_expertise - len(expertise)})
    for grant in extra_grants:
        if grant.get("missing"):
            required.append({"kind": "subclass_choice", "choice": grant.get("requires_choice"),
                             "detail": grant["missing"]})
    return required


def _source_map(spec, subclass, cantrips, known, prepared, spellbook):
    spells_lib = dnd_hub.spell_lib()
    sources = {"class": {"file": "classes5e.json", "pointer": f"/{spec['class']}"},
               "race": {"file": "races5e.json", "pointer": f"/{spec['race']}"},
               "background": {"file": "backgrounds5e.json", "pointer": f"/{spec['background']}"}}
    if subclass:
        sources["subclass"] = {"file": "classes5e.json", "pointer": f"/{spec['class']}/subclasses/{subclass}"}
    if spec.get("subrace"):
        sources["subrace"] = {"file": "races5e.json", "pointer": f"/{spec['race']}/subraces/{spec['subrace']}"}
    sources["spells"] = {}
    for name in list(cantrips) + list(known) + list(prepared) + list(spellbook):
        spell = spells_lib.get(name) or {}
        src = spell.get("src")
        sources["spells"][name] = {"file": "spells5e.json", "pointer": f"/{name}",
                                   "src": src,
                                   "rules_version": "2014" if src in character_support.KNOWN_2014_SOURCES else "未确认",
                                   "optional_expansion": bool(src and src not in character_support.PHB_SOURCES
                                                              and src in character_support.KNOWN_2014_SOURCES)}
    sources["equipment"] = {}
    for key, value in (spec.get("equipment") or {}).items():
        if isinstance(value, str):
            folder = {"weapon": "weapons", "armor": "armor"}.get(key, key)
            sources["equipment"][key] = {"file": "equipment5e.json", "pointer": f"/{folder}/{value}"}
    return sources


def sheet_from_unit(unit, name, spec, subclass, cantrips, known, prepared, spellbook,
                    feat_gaps, extra_grants, support, caps):
    level = int(spec["starting_level"])
    feats = deepcopy((unit.get("build") or {}).get("feats") or [])
    return {
        "name": name, "level": level, "role": unit.get("role"),
        "build": deepcopy(unit.get("build")),
        "hp": unit.get("hp"), "max": unit.get("max"), "ac": unit.get("ac"),
        "attack": deepcopy(unit.get("attack")),
        "spell_dc": unit.get("spell_dc"), "spell_mod": unit.get("spell_mod"),
        "slots": deepcopy(unit.get("slots")), "slots_max": deepcopy(unit.get("slots_max")),
        "pact": deepcopy(unit.get("pact")), "pools": deepcopy(unit.get("pools")),
        "bardic": deepcopy(unit.get("bardic")), "prepared_max": unit.get("prepared_max"),
        "spellbook_max": caps.get("spellbook_max"),
        "cantrips": list(cantrips), "known": list(known), "prepared": list(prepared),
        "spellbook": list(spellbook), "spells": list(unit.get("spells") or []),
        "feats": feats, "feat_gaps": deepcopy(feat_gaps),
        "features": character_support.class_features(spec["class"], subclass, level),
        "extra_grants": deepcopy(extra_grants),
        "skills": deepcopy(unit.get("skills")), "saves": deepcopy(unit.get("saves")),
        "abilities": deepcopy(unit.get("abilities")), "con_save": unit.get("con_save"), "init": unit.get("init"),
        "support": support, "warnings": _warnings(support),
        "required_choices": _required_choices(spec, level, caps, subclass, cantrips, known,
                                              prepared, spellbook, spec.get("expertise") or [], extra_grants),
        "caps": caps,
        "core_spells": character_support.core_spells_for(spec["class"]),
    }


def build_character_at_level(spec, *, default_level=DEFAULT_LEVEL, persona=None, tags=None):
    if not isinstance(spec, dict):
        _fail("CHARACTER_SPEC_INVALID", "spec 必须是对象。")
    raw_persona = persona if persona is not None else spec.get("persona")
    raw_tags = tags if tags is not None else spec.get("tags")
    clean_input = {k: v for k, v in spec.items() if k not in ("persona", "tags")}
    norm_persona = normalize_persona(raw_persona)
    norm_tags = normalize_tags(raw_tags)
    normalized = normalize_spec(clean_input, default_level=default_level)
    level = normalized["starting_level"]
    unit, subclass, cantrips, known, prepared, spellbook, feat_gaps, caps, _w = _build_unit(normalized, level)
    extra = character_support.extra_grants_for(normalized["class"], subclass, level,
                                               normalized.get("subclass_choice"))
    feats = [x.get("name") if isinstance(x, dict) else x for x in ((unit.get("build") or {}).get("feats") or [])]
    support = _support_for_selection(normalized, subclass, feats, cantrips, known, prepared, spellbook)
    sheet = sheet_from_unit(unit, normalized["name"], normalized, subclass, cantrips, known,
                            prepared, spellbook, feat_gaps, extra, support, caps)
    source = {"rules_edition": "2014", "adopted_version": "six-lib@2026-11-11",
              "option_sources": _source_map(normalized, subclass, cantrips, known, prepared, spellbook)}
    template = {
        "schema": TEMPLATE_SCHEMA, "name": normalized["name"],
        "starting_level": level,
        "spec": deepcopy({k: v for k, v in normalized.items() if k not in ("persona", "tags")}),
        "build": deepcopy(unit.get("build")),
        "persona": norm_persona,
        "tags": norm_tags,
        "source": source, "support_snapshot": deepcopy(support),
        "extra_grants": deepcopy(extra), "feat_gaps": deepcopy(feat_gaps),
        "sheet": deepcopy(sheet),
    }
    return {"ok": True, "sheet": sheet, "template": template,
            "required_choices": sheet["required_choices"], "warnings": sheet["warnings"]}


def create_template(spec, *, default_level=DEFAULT_LEVEL, persona=None, tags=None):
    built = build_character_at_level(spec, default_level=default_level, persona=persona, tags=tags)
    template = built["template"]
    template["character_id"] = "char-" + uuid.uuid4().hex
    template["revision"] = 1
    template["created_at"] = datetime.datetime.now().isoformat(timespec="seconds")
    template["updated_at"] = template["created_at"]
    return {"template": template, "sheet": built["sheet"],
            "required_choices": built["required_choices"], "warnings": built["warnings"]}


def preview(spec, *, default_level=DEFAULT_LEVEL, persona=None, tags=None):
    try:
        built = build_character_at_level(spec, default_level=default_level, persona=persona, tags=tags)
        return {"ok": True, **built}
    except CharacterContractError as exc:
        return {"ok": False, "error": exc.detail, "fields": exc.fields, "code": exc.code}


def levelup_preview(template, target_level, choices=None):
    if not _is_int(target_level) or not 2 <= target_level <= MAX_LEVEL:
        _fail("CHARACTER_LEVEL_INVALID", "目标等级必须是 2 或 3。")
    if target_level <= int(template.get("starting_level", 1)):
        _fail("CHARACTER_LEVEL_INVALID", "目标等级必须高于当前模板等级。")
    spec = deepcopy(template.get("spec") or {})
    if template.get("name"):
        spec["name"] = template["name"]
    spec["starting_level"] = target_level
    inherited_persona = deepcopy(template.get("persona") or {})
    inherited_tags = list(template.get("tags") or [])
    choices = choices or {}
    if choices:
        if not isinstance(choices, dict):
            _fail("CHARACTER_SPEC_INVALID", "choices 必须是对象。")
        for key in ("spells", "cantrips", "prepared", "spellbook", "expertise"):
            if choices.get(key):
                spec[key] = _dedupe(list(spec.get(key) or []) + list(choices[key]))
        if choices.get("subclass"):
            spec["subclass"] = choices["subclass"]
        if choices.get("subclass_choice"):
            spec["subclass_choice"] = choices["subclass_choice"]
        if choices.get("level_choices"):
            merged = deepcopy(spec.get("level_choices") or {})
            for lv, row in choices["level_choices"].items():
                merged[lv] = row
            spec["level_choices"] = merged
        if "persona" in choices:
            inherited_persona = choices["persona"]
        if "tags" in choices:
            inherited_tags = choices["tags"]
    try:
        return {"ok": True, **build_character_at_level(
            spec, default_level=target_level, persona=inherited_persona, tags=inherited_tags)}
    except CharacterContractError as exc:
        return {"ok": False, "error": exc.detail, "fields": exc.fields, "code": exc.code}


def options():
    base = dnd_hub.character_options()
    support = character_support.build_support()
    core = character_support.core_spells()
    classes = {}
    guides = character_support.class_guide()["classes"]
    for cls, row in base.get("classes", {}).items():
        cd = dnd_hub.class_lib().get(cls) or {}
        expertise_levels = deepcopy(cd.get("expertise_levels") or {})
        classes[cls] = {
            **deepcopy(row), "support": support["classes"].get(cls),
            "guide": deepcopy(guides.get(cls) or {}),
            "subclass_level": character_support.subclass_level(cls),
            "spell_mode": character_support.spell_mode(cls),
            "level_caps": {str(lv): character_support.caps(cls, lv) for lv in (1, 2, 3)},
            "core_spells": deepcopy(core["classes"].get(cls, [])),
            "spell_choices": character_support.class_spell_choices(cls),
            "expertise_levels": expertise_levels,
            "expertise_required": sum(int(expertise_levels.get(str(lv), 0)) for lv in (1, 2, 3)),
        }
    feats = {}
    for name, feat in dnd_hub.feat_lib().items():
        feats[name] = {**deepcopy(feat), "support": deepcopy(support["feats"].get(name))}
    return {"ok": True, "schema": "dnd.character-options/1",
            "classes": classes, "races": base.get("races"), "backgrounds": base.get("backgrounds"),
            "equipment": base.get("equipment"), "scores_rules": base.get("scores_rules"),
            "abilities": base.get("abilities"), "feats": feats, "support": deepcopy(support),
            "core_spells": deepcopy(core), "extra_grants": deepcopy(character_support.extra_grants()["grants"]),
            "default_level": DEFAULT_LEVEL, "max_level": MAX_LEVEL}
