# -*- coding: utf-8 -*-
"""D2 unified character instance contract.

Every source (a D1 custom template, an imported record/file, a built-in party
card, or a saved-game unit) is adapted into one snapshot shape. The instance is
game data: it carries identity, provenance, the original build/mechanics, and a
derived support report. It never mutates the source template or the installed
content package.

Contract first, binding later: this module does not write game state, allocate
game entity ids, or call the v3 runtime.
"""
from copy import deepcopy
import datetime
import json
import os
from functools import lru_cache
import uuid

import dnd_hub

from . import character_support
from .combat_rules.validator import fingerprint

INSTANCE_SCHEMA = "dnd.character-instance/1"
SOURCE_KINDS = {
    "custom_template", "imported_record", "existing_builtin", "existing_save", "import_file",
}
RULE_EDITIONS = {"2014", "2024", "unknown"}
LEVEL_BANDS = {"custom-1-3", "preserved"}

# The old cards use English race names. Keep this local table data-only; the
# v3 bridge remains the runtime owner of RACE_MAP.
LEGACY_RACE_MAP = {
    "Half-Elf": ("半精灵", None), "High Elf": ("精灵", "高等精灵"), "Human": ("人类", None),
    "Wood Elf": ("精灵", "木精灵"), "Drow": ("精灵", "黑暗精灵"), "Half-Orc": ("半兽人", None),
    "Tiefling": ("提夫林", None), "Halfling": ("半身人", None), "Dwarf": ("矮人", None),
    "Gnome": ("侏儒", None), "Dragonborn": ("龙裔", None),
}
_SIX_SCORES = {"力量", "敏捷", "体质", "智力", "感知", "魅力"}
_PC_BODY_PATH = os.path.join(
    os.path.dirname(os.path.abspath(__file__)),
    "combat_content", "source_recipes", "templates", "physical-profiles", "pc-race-body-v2.json",
)


class CharacterInstanceError(ValueError):
    def __init__(self, code, detail, *, fields=None):
        super().__init__(detail)
        self.code = code
        self.detail = detail
        self.fields = fields or [detail]


def _fail(code, detail, fields=None):
    raise CharacterInstanceError(code, detail, fields=fields or [detail])


def _now():
    return datetime.datetime.now().isoformat(timespec="seconds")


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _is_int(value):
    return type(value) is int and not isinstance(value, bool)


def _name_key(name):
    return " ".join(str(name or "").strip().casefold().split())


def _canonical_hash(value):
    return fingerprint(value)


def _deep(value):
    return deepcopy(value) if isinstance(value, (dict, list)) else value


@lru_cache(maxsize=1)
def _body_document():
    with open(_PC_BODY_PATH, encoding="utf-8-sig") as handle:
        return json.load(handle)


def _race_ids(build):
    race = build.get("race")
    subrace = build.get("subrace")
    if isinstance(race, str) and race in LEGACY_RACE_MAP:
        mapped_race, mapped_sub = LEGACY_RACE_MAP[race]
        return mapped_race, (subrace if isinstance(subrace, str) and subrace else mapped_sub)
    return race, subrace if isinstance(subrace, str) and subrace else None


def body_profile_status(build):
    """Read-only technical preflight against the approved PC standing document."""
    race, subrace = _race_ids(build or {})
    row = next((r for r in _body_document().get("selections", [])
                if r.get("source_race_id") == race), None)
    if row is None:
        return {"status": "missing_race", "race": race, "subrace": subrace}
    if subrace:
        selected = next((r for r in (row.get("subrace_selections") or [])
                         if r.get("source_subrace_id") == subrace), None)
        if selected is None:
            return {"status": "missing_subrace", "race": race, "subrace": subrace}
    standing = row.get("standing")
    if not (isinstance(standing, dict)
            and all(_is_int(standing.get(k)) and standing[k] > 0 for k in ("radius_u", "height_u"))):
        return {"status": "missing_standing", "race": race, "subrace": subrace}
    return {"status": "ready", "race": race, "subrace": subrace,
            "radius_u": standing["radius_u"], "height_u": standing["height_u"]}


def _class_technical(build):
    classes = dnd_hub_classes()
    reasons = []
    for entry in build.get("classes") or []:
        cls = entry.get("class") if isinstance(entry, dict) else None
        level = entry.get("level") if isinstance(entry, dict) else None
        if cls not in classes:
            reasons.append(f"unknown_class:{cls}")
            continue
        if not _is_int(level) or not 1 <= level <= 20:
            reasons.append(f"invalid_level:{cls}")
        subclass = entry.get("subclass")
        if subclass and subclass not in (classes[cls].get("subclasses") or {}):
            reasons.append(f"unknown_subclass:{cls}/{subclass}")
    return reasons


def dnd_hub_classes():
    import dnd_hub
    return dnd_hub.class_lib()


def _weapon_names(mechanics):
    names = []
    for item in mechanics.get("weapons") or []:
        if isinstance(item, str):
            names.append(item)
        elif isinstance(item, dict) and isinstance(item.get("weapon"), str):
            names.append(item["weapon"])
    if not names:
        for item in mechanics.get("equipment") or []:
            if isinstance(item, str):
                names.append(item)
            elif isinstance(item, dict) and isinstance(item.get("weapon"), str):
                names.append(item["weapon"])
    return list(dict.fromkeys(names))


def technical_preflight(instance):
    build = instance.get("build") or {}
    mechanics = instance.get("mechanics") or {}
    body = body_profile_status(build)
    reasons = _class_technical(build)
    if body["status"] != "ready":
        reasons.append("body:" + body["status"])
    weapons = _weapon_names(mechanics)
    import dnd_hub
    weapon_lib = dnd_hub.equipment_lib().get("weapons") or {}
    for name in weapons:
        if name not in weapon_lib:
            reasons.append(f"unknown_weapon:{name}")
    if not weapons and "徒手打击" not in weapon_lib:
        reasons.append("no_weapon")
    return {"ok": not reasons, "reasons": reasons, "body": body, "weapons": weapons}


def _unknown_row(reason, source_kind):
    return {
        "rules_legal": "unknown", "template_persistence": "saveable",
        "mechanical_execution": "data_only", "combat_binding": "unsupported",
        "level_band": "preserved" if source_kind != "custom_template" else "custom-1-3",
        "source": None, "rules_version": None, "optional_expansion": False,
        "reason": reason, "gaps": [],
    }


def _adjust_row(row, source_kind, *, spell_level=None):
    result = deepcopy(row or {})
    for key, value in _unknown_row("来源条目不在当前支持表", source_kind).items():
        result.setdefault(key, deepcopy(value))
    if source_kind != "custom_template":
        # Imported characters were already persisted elsewhere. D1's template
        # storage caps (level 3, spell level 0-2) must not be reported as
        # "blocked" for a preserved level-5 character.
        result["template_persistence"] = "saveable"
        result["level_band"] = "preserved"
    if spell_level is not None and spell_level > 2 and source_kind != "custom_template":
        result["template_persistence"] = "saveable"
        result["level_band"] = "preserved"
    return result


def _class_support(build, support_data, source_kind):
    rows = {}
    for entry in build.get("classes") or []:
        cls = entry.get("class")
        row = support_data.get("classes", {}).get(cls)
        rows[cls] = _adjust_row(row, source_kind)
        subclass = entry.get("subclass")
        if subclass:
            key = f"{cls}/{subclass}"
            rows[key] = _adjust_row(support_data.get("subclasses", {}).get(key), source_kind)
    return rows


def _spell_support(mechanics, support_data, source_kind):
    rows = {}
    names = []
    for key in ("cantrips", "known", "prepared", "spellbook", "spells"):
        for name in mechanics.get(key) or []:
            if isinstance(name, str):
                names.append(name)
    import dnd_hub
    lib = dnd_hub.spell_lib()
    for name in list(dict.fromkeys(names)):
        spell = lib.get(name) or {}
        level = spell.get("level") if _is_int(spell.get("level")) else None
        rows[name] = _adjust_row(support_data.get("spells", {}).get(name), source_kind,
                                 spell_level=level)
    return rows


def _feature_support(build, mechanics, source_kind):
    rows = {}
    for entry in build.get("classes") or []:
        cls = entry.get("class")
        level = entry.get("level")
        if not _is_int(level):
            continue
        for feature in character_support.class_features(cls, entry.get("subclass"), level):
            key = f"{cls}:{feature.get('level')}:{feature.get('name')}"
            rows[key] = {
                "name": feature.get("name"), "level": feature.get("level"),
                "feature_source": feature.get("source"),
                "rules_legal": "legal", "template_persistence": "saveable",
                "mechanical_execution": "data_only", "combat_binding": "unsupported",
                "level_band": "preserved" if source_kind != "custom_template" else "custom-1-3",
                "source": "classes5e.json", "rules_version": "2014",
                "optional_expansion": False,
                "reason": "职业/子职特性文本；D3 前无执行器。" if source_kind != "custom_template"
                          else "职业/子职特性文本；当前无执行器。",
                "gaps": [],
            }
    return rows


def _equipment_support(mechanics, support_data, source_kind):
    rows = {}
    for name in _weapon_names(mechanics):
        rows[f"weapons/{name}"] = _adjust_row(support_data.get("equipment", {}).get("weapons", {}).get(name),
                                              source_kind)
    for category in ("armor",):
        for name in mechanics.get(category) or []:
            if isinstance(name, str):
                rows[f"{category}/{name}"] = _adjust_row(
                    support_data.get("equipment", {}).get(category, {}).get(name), source_kind)
    return rows


def _summary(items):
    statuses = []
    for group in items.values():
        if isinstance(group, dict):
            for row in group.values():
                if isinstance(row, dict):
                    statuses.append(row.get("mechanical_execution"))
    if not statuses:
        return "unsupported"
    if all(s == "executable" for s in statuses):
        return "fully_supported"
    if any(s == "executable" for s in statuses):
        return "partial"
    if any(s == "data_only" for s in statuses):
        return "data_only"
    return "unsupported"


def build_support(instance):
    import dnd_hub
    support_data = character_support.build_support()
    source_kind = (instance.get("source") or {}).get("kind")
    build = instance.get("build") or {}
    mechanics = instance.get("mechanics") or {}
    items = {
        "classes": _class_support(build, support_data, source_kind),
        "subclasses": {k: v for k, v in _class_support(build, support_data, source_kind).items() if "/" in k},
        "races": {build.get("race"): _adjust_row(
            support_data.get("races", {}).get(build.get("race")), source_kind)}
        if build.get("race") else {},
        "subraces": {f"{build.get('race')}/{build.get('subrace')}": _adjust_row(
            support_data.get("subraces", {}).get(f"{build.get('race')}/{build.get('subrace')}"), source_kind)}
        if build.get("subrace") else {},
        "backgrounds": {build.get("background"): _adjust_row(
            support_data.get("backgrounds", {}).get(build.get("background")), source_kind)}
        if build.get("background") else {},
        "feats": {name: _adjust_row(support_data.get("feats", {}).get(name), source_kind)
                  for name in (mechanics.get("feats") or []) if isinstance(name, str)},
        "spells": _spell_support(mechanics, support_data, source_kind),
        "equipment": _equipment_support(mechanics, support_data, source_kind),
        "features": _feature_support(build, mechanics, source_kind),
    }
    gaps = []
    for group_name, group in items.items():
        for key, row in group.items():
            if not isinstance(row, dict):
                continue
            if row.get("mechanical_execution") != "executable":
                gaps.append({"kind": group_name, "key": key,
                             "status": row.get("mechanical_execution"),
                             "reason": row.get("reason")})
    technical = technical_preflight(instance)
    summary = _summary(items)
    if not technical["ok"] and summary == "fully_supported":
        summary = "partial"
    return {"summary": summary, "items": items, "gaps": gaps, "technical": technical}


def _normalize_tags(raw_tags):
    if raw_tags is None:
        return []
    if not isinstance(raw_tags, list):
        _fail("CHARACTER_TAGS_INVALID", "tags 必须是字符串列表。", fields=["tags"])
    result = []
    for item in raw_tags:
        if not isinstance(item, str):
            _fail("CHARACTER_TAGS_INVALID", "tags 每项必须是字符串。", fields=["tags"])
        tag = item.strip()
        if not tag:
            continue
        if len(tag) > 24:
            _fail("CHARACTER_TAGS_INVALID", "单个版本标签最多 24 个字。", fields=["tags"])
        if tag not in result:
            result.append(tag)
    if len(result) > 8:
        _fail("CHARACTER_TAGS_INVALID", "版本标签最多 8 个。", fields=["tags"])
    return result


def normalize_instance(value, *, instance_id=None):
    if not isinstance(value, dict):
        _fail("CHARACTER_INSTANCE_INVALID", "角色实例必须是对象。")
    source = value.get("source")
    if not isinstance(source, dict) or source.get("kind") not in SOURCE_KINDS:
        _fail("CHARACTER_SOURCE_INVALID", "角色来源 kind 不受支持。")
    identity = value.get("identity")
    if not isinstance(identity, dict) or not _text(identity.get("name")):
        _fail("CHARACTER_IDENTITY_INVALID", "角色实例缺 identity.name。")
    build = value.get("build")
    if not isinstance(build, dict) or not isinstance(build.get("classes"), list) or not build["classes"]:
        _fail("CHARACTER_BUILD_INVALID", "角色实例缺 build.classes。")
    for entry in build["classes"]:
        if not isinstance(entry, dict) or not _text(entry.get("class")) or not _is_int(entry.get("level")):
            _fail("CHARACTER_BUILD_INVALID", "build.classes 每项需要 class/level。")
        if not 1 <= entry["level"] <= 20:
            _fail("CHARACTER_BUILD_INVALID", "职业等级必须在 1–20。")
    scores = build.get("scores")
    if scores is not None and (not isinstance(scores, dict) or set(scores) != _SIX_SCORES):
        _fail("CHARACTER_BUILD_INVALID", "build.scores 必须是六个属性。")
    mechanics = value.get("mechanics")
    if not isinstance(mechanics, dict):
        _fail("CHARACTER_MECHANICS_INVALID", "角色实例缺 mechanics。")
    for key in ("hp", "max", "ac"):
        if not _is_int(mechanics.get(key)):
            _fail("CHARACTER_MECHANICS_INVALID", f"mechanics.{key} 必须是整数。")
    rules = deepcopy(value.get("rules") or {})
    edition = rules.get("edition") if rules.get("edition") in RULE_EDITIONS else "unknown"
    rules["edition"] = edition
    rules.setdefault("sources", [])
    rules.setdefault("optional_expansion", [])
    level_band = rules.get("level_band")
    if level_band not in LEVEL_BANDS:
        level_band = "custom-1-3" if source.get("kind") == "custom_template" else "preserved"
    rules["level_band"] = level_band
    rules["multiclass"] = bool(rules.get("multiclass") if "multiclass" in rules
                               else len(build["classes"]) > 1)
    persona = value.get("persona") or {}
    if isinstance(persona, str):
        persona = {"text": persona}
    if not isinstance(persona, dict):
        persona = {}
    tags = _normalize_tags(value.get("tags"))
    result = deepcopy(value)
    result["schema"] = INSTANCE_SCHEMA
    result["instance_id"] = instance_id or value.get("instance_id") or ("local-" + uuid.uuid4().hex)
    result["character_id"] = value.get("character_id") or source.get("record_id")
    result["identity"] = deepcopy(identity)
    result["identity"]["name_key"] = identity.get("name_key") or _name_key(identity["name"])
    result["identity"].setdefault("aliases", [])
    source = deepcopy(source)
    source.setdefault("snapshot_kind", "custom_template" if source.get("kind") == "custom_template"
                      else "adventure_template")
    source.setdefault("state_exact", source.get("snapshot_kind") == "save_snapshot")
    source.setdefault("missing_fields", [])
    result["source"] = source
    result["rules"] = rules
    result["build"] = deepcopy(build)
    result["mechanics"] = deepcopy(mechanics)
    result["persona"] = deepcopy(persona)
    result["tags"] = tags
    result["support"] = build_support(result)
    return result


def _source(kind, *, record_id=None, revision=None, record=None, **extra):
    return {
        "kind": kind, "record_id": record_id, "revision": revision,
        "record_hash": _canonical_hash(record) if record is not None else None,
        "source_game_id": None, "source_entity_id": None,
        "source_pack": None, "rules_edition": "unknown", "rules_version": None,
        "imported_at": None, "preserved": kind != "custom_template",
        "snapshot_kind": "custom_template" if kind == "custom_template" else "adventure_template",
        "state_exact": False, "missing_fields": [],
        "conversion_notes": [], **extra,
    }


def _mechanics_from_sheet(sheet):
    mechanics = {key: deepcopy(sheet.get(key)) for key in (
        "hp", "max", "ac", "attack", "spell_dc", "spell_mod", "slots", "slots_max",
        "pact", "pools", "bardic", "saves", "abilities", "skills", "con_save", "init",
        "cantrips", "known", "prepared", "spellbook", "spells", "features",
        "extra_grants", "feat_gaps",
    ) if key in sheet}
    mechanics["speed"] = 30
    mechanics["equipment"] = []
    mechanics["weapons"] = []
    mechanics["armor"] = []
    mechanics["gear"] = []
    mechanics["feats"] = deepcopy(sheet.get("feats") or [])
    return mechanics


def from_template(template, *, instance_id=None):
    if not isinstance(template, dict) or template.get("schema") != "dnd.character-template/1":
        _fail("CHARACTER_TEMPLATE_INVALID", "不是 character-template/1。")
    source = template.get("source") or {}
    rules_edition = source.get("rules_edition") or "unknown"
    if rules_edition not in RULE_EDITIONS:
        rules_edition = "unknown"
    mechanics = _mechanics_from_sheet(template.get("sheet") or {})
    build = deepcopy(template.get("build") or {})
    spec_equipment = (template.get("spec") or {}).get("equipment") or {}
    if spec_equipment.get("weapon"):
        mechanics["weapons"] = [spec_equipment["weapon"]]
        mechanics["equipment"] = [{"weapon": spec_equipment["weapon"], "grip": "one_handed",
                                   "ammunition_remaining": None}]
    if spec_equipment.get("armor"):
        mechanics["armor"] = [spec_equipment["armor"]]
    if spec_equipment.get("shield") is True:
        mechanics["shield"] = True
    gear = spec_equipment.get("gear")
    if isinstance(gear, list) and gear:
        mechanics["gear"] = [name for name in gear if isinstance(name, str) and name]
    source_obj = _source("custom_template", record_id=template.get("character_id"),
                         revision=template.get("revision"), record=template,
                         rules_edition=rules_edition,
                         rules_version=source.get("adopted_version"),
                         preserved=False)
    instance = {
        "schema": INSTANCE_SCHEMA, "instance_id": instance_id, "character_id": template.get("character_id"),
        "identity": {"name": template.get("name"), "name_key": _name_key(template.get("name")),
                     "aliases": [], "pronouns": None},
        "source": source_obj,
        "rules": {"edition": rules_edition, "sources": [source.get("adopted_version")] if source.get("adopted_version") else [],
                  "optional_expansion": [], "level_band": "custom-1-3",
                  "multiclass": len(build.get("classes") or []) > 1},
        "build": build, "mechanics": mechanics,
        "persona": deepcopy(template.get("persona") or {}),
        "tags": deepcopy(template.get("tags") or []),
    }
    return normalize_instance(instance, instance_id=instance_id)


def from_import(payload, *, instance_id=None, source_kind="imported_record"):
    if not isinstance(payload, dict):
        _fail("CHARACTER_IMPORT_INVALID", "导入记录必须是对象。")
    if payload.get("schema") not in ("dnd.character-import/1", "dnd.character-record/1"):
        _fail("CHARACTER_IMPORT_INVALID", "导入记录 schema 不受支持。")
    source = deepcopy(payload.get("source") or {})
    source["kind"] = source_kind
    # The nested origin may predate this record (its own record_id/revision are
    # null); the selected library version is the actual import provenance.
    if source.get("record_id") is None and payload.get("record_id") is not None:
        source["record_id"] = payload.get("record_id")
    if source.get("revision") is None and payload.get("revision") is not None:
        source["revision"] = payload.get("revision")
    source.setdefault("record_hash", _canonical_hash(payload))
    source.setdefault("preserved", True)
    source.setdefault("conversion_notes", [])
    if source.get("rules_edition") not in RULE_EDITIONS:
        source["rules_edition"] = "unknown"
    rules = deepcopy(payload.get("rules") or {})
    rules.setdefault("edition", source.get("rules_edition") or "unknown")
    rules["level_band"] = "preserved"
    instance = {
        "schema": INSTANCE_SCHEMA, "instance_id": instance_id,
        "character_id": payload.get("record_id") or source.get("record_id"),
        "identity": deepcopy(payload.get("identity") or {}),
        "source": source,
        "rules": rules,
        "build": deepcopy(payload.get("build") or {}),
        "mechanics": deepcopy(payload.get("mechanics") or {}),
        "persona": deepcopy(payload.get("persona") or {}),
        "tags": deepcopy(payload.get("tags") or []),
    }
    return normalize_instance(instance, instance_id=instance_id)


def from_unit(unit, card, *, source, persona=None, tags=None, instance_id=None):
    if not isinstance(unit, dict) or not isinstance(unit.get("build"), dict):
        _fail("CHARACTER_UNIT_INVALID", "既有角色缺 unit.build。")
    card = deepcopy(card or {})
    name = card.get("name") or unit.get("name")
    if not _text(name):
        _fail("CHARACTER_IDENTITY_INVALID", "既有角色缺名字。")
    mechanics = {key: deepcopy(unit.get(key)) for key in (
        "hp", "max", "ac", "attack", "spell_dc", "spell_mod", "slots", "slots_max",
        "pact", "pools", "bardic", "saves", "abilities", "skills", "con_save", "init",
        "spells", "equipment", "active_weapons",
    ) if key in unit}
    mechanics["speed"] = unit.get("speed") or (unit.get("build") or {}).get("speed") or 30
    mechanics["spells"] = list(dict.fromkeys(list(unit.get("spells") or []) + list(card.get("spells") or [])))
    mechanics["weapons"] = list(card.get("weapons") or [])
    armor = card.get("armor")
    mechanics["armor"] = [armor] if isinstance(armor, str) and armor else (list(armor or []) if isinstance(armor, list) else [])
    if not mechanics["armor"] and isinstance(unit.get("armor"), list):
        mechanics["armor"] = [name for name in unit["armor"] if isinstance(name, str) and name]
    mechanics["shield"] = bool(card.get("shield") or unit.get("shield") is True)
    mechanics["gear"] = list(card.get("gear") or [])
    mechanics["feats"] = list(card.get("feats") or (unit.get("build") or {}).get("feats") or [])
    if not mechanics["weapons"]:
        for item in unit.get("equipment") or []:
            if isinstance(item, str):
                mechanics["weapons"].append(item)
            elif isinstance(item, dict) and isinstance(item.get("weapon"), str):
                mechanics["weapons"].append(item["weapon"])
    source_obj = deepcopy(source) if isinstance(source, dict) else _source("existing_builtin")
    source_obj.setdefault("kind", "existing_builtin")
    source_obj.setdefault("preserved", True)
    source_obj.setdefault("snapshot_kind",
                          "save_snapshot" if source_obj.get("kind") == "existing_save"
                          else "builtin_start")
    source_obj.setdefault("state_exact", source_obj.get("snapshot_kind") == "save_snapshot")
    source_obj.setdefault("missing_fields", [])
    # The hash covers both the saved unit and its selected card; a unit-only
    # hash would miss a card change with the same combat body.
    source_obj["record_hash"] = _canonical_hash({"unit": unit, "card": card})
    source_obj.setdefault("rules_edition", "unknown")
    if source_obj["rules_edition"] not in RULE_EDITIONS:
        source_obj["rules_edition"] = "unknown"
    build = deepcopy(unit.get("build") or {})
    instance = {
        "schema": INSTANCE_SCHEMA, "instance_id": instance_id,
        "character_id": source_obj.get("record_id"),
        "identity": {"name": name, "name_key": _name_key(name), "aliases": [], "pronouns": None},
        "source": source_obj,
        "rules": {"edition": source_obj.get("rules_edition") or "unknown",
                  "sources": [], "optional_expansion": [], "level_band": "preserved",
                  "multiclass": len(build.get("classes") or []) > 1},
        "build": build, "mechanics": mechanics,
        "persona": deepcopy(persona or {}),
        "tags": deepcopy(tags or []),
    }
    return normalize_instance(instance, instance_id=instance_id)


def _loadout(mechanics):
    raw = mechanics.get("weapons")
    if not raw:
        raw = _weapon_names(mechanics)
    specs = []
    for item in raw or []:
        if isinstance(item, str):
            specs.append({"weapon": item, "grip": "one_handed", "ammunition_remaining": None})
        elif isinstance(item, dict) and isinstance(item.get("weapon"), str):
            specs.append({"weapon": item["weapon"],
                          "grip": item.get("grip") or "one_handed",
                          "ammunition_remaining": item.get("ammunition_remaining")})
    if not specs:
        import dnd_hub
        if "徒手打击" in (dnd_hub.equipment_lib().get("weapons") or {}):
            specs = [{"weapon": "徒手打击", "grip": "one_handed", "ammunition_remaining": None}]
        else:
            _fail("CHARACTER_LOADOUT_INVALID", "角色没有可用武器，且没有徒手打击来源。")
    return specs


def as_adventure_template(instance):
    """Keep build/persona/equipment; reset transient state for a new adventure."""
    result = deepcopy(normalize_instance(instance))
    mechanics = result["mechanics"]
    max_hp = mechanics.get("max") if _is_int(mechanics.get("max")) else mechanics["hp"]
    mechanics["hp"] = max_hp
    mechanics["temp_hp"] = 0
    if isinstance(mechanics.get("slots_max"), dict):
        mechanics["slots"] = deepcopy(mechanics["slots_max"])
    if isinstance(mechanics.get("pact"), dict):
        mechanics["pact"]["left"] = mechanics["pact"].get("max", 0)
    for pool in (mechanics.get("pools") or {}).values():
        if isinstance(pool, dict):
            pool["left"] = pool.get("max", 0)
    if isinstance(mechanics.get("bardic"), dict):
        mechanics["bardic"]["left"] = mechanics["bardic"].get("max", 0)
    mechanics["conditions"] = []
    mechanics["death"] = {"successes": 0, "failures": 0, "stable": False, "dead": False}
    result["source"]["snapshot_kind"] = "adventure_template"
    result["source"]["state_exact"] = False
    result["support"] = build_support(result)
    return result


def as_save_snapshot(instance):
    """Mark an exact saved state without changing its mechanical values."""
    result = deepcopy(normalize_instance(instance))
    result["source"]["snapshot_kind"] = "save_snapshot"
    result["source"]["state_exact"] = True
    result["support"] = build_support(result)
    return result


def _combat_card(instance, mechanics, specs):
    """Per-unit authored card for non-builtin sources.

    The static selected-party card stays the exact source for the two default
    builtins; everything else carries its own resolved identity/spells/gear so
    the v3 actor builder never substitutes Ada or Leon.
    """
    source = instance.get("source") or {}
    if source.get("kind") == "existing_builtin":
        return None
    build = instance.get("build") or {}
    first = (build.get("classes") or [{}])[0]
    return {
        "custom": True,
        "source_kind": source.get("kind"),
        "character_id": instance.get("character_id"),
        "revision": source.get("revision"),
        "name": instance["identity"]["name"],
        "race": build.get("race"),
        "subrace": build.get("subrace"),
        "class": first.get("class"),
        "subclass": first.get("subclass"),
        "level": first.get("level"),
        "spells": list(mechanics.get("spells") or []),
        "weapons": [spec["weapon"] for spec in specs],
        "gear": list(mechanics.get("gear") or []),
        "feats": list(mechanics.get("feats") or []),
        "armor": list(mechanics.get("armor") or []),
        "shield": bool(mechanics.get("shield")),
        "casting_ability": build.get("casting_ability"),
    }


def instance_to_unit(instance, *, entity_id, controller=None, role=None, auto=None):
    """Build the complete legacy game unit. Caller still owns state/commit."""
    instance = normalize_instance(instance)
    mechanics = instance["mechanics"]
    build = instance["build"]
    classes = build.get("classes") or []
    first = classes[0] if classes else {}
    specs = _loadout(mechanics)
    max_hp = mechanics.get("max") if _is_int(mechanics.get("max")) else mechanics.get("hp")
    unit = {
        "entity_id": entity_id,
        "role": role or (f"{first.get('class', '冒险者')} {first.get('level', 1)}"
                         + (f" ({first['subclass']})" if first.get("subclass") else "")),
        "hp": mechanics.get("hp", max_hp), "max": max_hp,
        "temp_hp": mechanics.get("temp_hp", 0), "ac": mechanics["ac"],
        "init": mechanics.get("init", 0), "con_save": mechanics.get("con_save", 0),
        "speed": mechanics.get("speed", 30),
        "attack": deepcopy(mechanics.get("attack") or {}),
        "spell_dc": mechanics.get("spell_dc"), "spell_mod": mechanics.get("spell_mod"),
        "slots": deepcopy(mechanics.get("slots")), "slots_max": deepcopy(mechanics.get("slots_max")),
        "pact": deepcopy(mechanics.get("pact")), "pools": deepcopy(mechanics.get("pools")),
        "bardic": deepcopy(mechanics.get("bardic")),
        "saves": deepcopy(mechanics.get("saves") or {}),
        "abilities": deepcopy(mechanics.get("abilities") or {}),
        "skills": deepcopy(mechanics.get("skills") or {}),
        "conditions": {}, "notes": "", "behavior": "战术",
        "ai": dnd_hub.default_ai_profile(),
        "build": deepcopy(build),
        "spells": list(mechanics.get("spells") or []),
        "equipment": deepcopy(specs),
        "active_weapons": [f"{entity_id}.weapon.{i + 1}" for i in range(min(2, len(specs)))],
    }
    # Non-casters have no source-backed spell facts; an explicit None would be
    # indistinguishable from a numeric field to the v3 closed party profile.
    for key in ("spell_dc", "spell_mod"):
        if not isinstance(unit.get(key), int):
            unit.pop(key, None)
    armor = [name for name in (mechanics.get("armor") or []) if isinstance(name, str) and name]
    if armor:
        unit["armor"] = armor
    if mechanics.get("shield") is True:
        unit["shield"] = True
    gear = [name for name in (mechanics.get("gear") or []) if isinstance(name, str) and name]
    if gear:
        unit["gear"] = gear
    persona = deepcopy(instance.get("persona") or {})
    if persona:
        unit["persona"] = persona
    card = _combat_card(instance, mechanics, specs)
    if card is not None:
        unit["combat_card"] = card
    if controller is not None:
        unit["controller"] = controller
    if auto is not None:
        unit["auto"] = bool(auto)
    return unit
