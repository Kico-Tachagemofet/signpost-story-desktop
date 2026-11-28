# -*- coding: utf-8 -*-
"""D2 source adapters.

Four sources enter the same instance contract:
  * a D1 custom template from the character library;
  * an imported record/file;
  * an existing built-in party unit/card;
  * an existing saved-game party unit.

This module is read-only. It enumerates and adapts; it never writes the library
or game state. Names are data here, never permission or branch keys.
"""
from copy import deepcopy
import json
import os
import re

import dnd_hub

from . import character_instance, config, persona_resolver
from .gamestore import GameDir, read_json

STATIC_CARDS_PATH = os.path.join(
    os.path.dirname(os.path.abspath(__file__)),
    "combat_common_v3", "data", "sources", "selected-party.json",
)


def _static_document():
    with open(STATIC_CARDS_PATH, encoding="utf-8-sig") as handle:
        return json.load(handle)


def _static_cards():
    return (_static_document().get("party") or {})


def _static_rule_adoption():
    return _static_document().get("rule_adoption")


def _first_class(build):
    classes = (build or {}).get("classes") or []
    return classes[0] if classes else {}


def _unit_weapon_names(unit):
    names = []
    for item in (unit or {}).get("equipment") or []:
        if isinstance(item, str):
            names.append(item)
        elif isinstance(item, dict) and isinstance(item.get("weapon"), str):
            names.append(item["weapon"])
    return list(dict.fromkeys(names))


def _card_from_unit_only(unit, name=None):
    """Build a card from actual saved fields; never fill from static content."""
    build = unit.get("build") or {}
    first = _first_class(build)
    card = {
        "name": name or unit.get("name"),
        "race": build.get("race"),
        "class": first.get("class"),
        "subclass": first.get("subclass"),
        "spells": list(unit.get("spells") or []),
        "weapons": _unit_weapon_names(unit),
        "armor": [],
        "gear": [row.get("label") for row in (unit.get("owned_items") or [])
                 if isinstance(row, dict) and row.get("label")],
        "feats": list(build.get("feats") or []),
    }
    return card, _missing_card_fields(card)


def _missing_card_fields(card):
    missing = []
    if not card.get("armor"):
        missing.append("armor")
    if not card.get("gear"):
        missing.append("gear")
    if not card.get("weapons"):
        missing.append("weapons")
    return missing


def _card_for_unit(unit, static_cards=None):
    static_cards = static_cards or _static_cards()
    card = next((c for eid, c in static_cards.items()
                 if eid == unit.get("entity_id")), None)
    if card is None:
        name = unit.get("name")
        card = next((c for c in static_cards.values() if c.get("name") == name), None)
    result = deepcopy(card or {})
    build = unit.get("build") or {}
    first = _first_class(build)
    result.setdefault("name", unit.get("name"))
    result.setdefault("race", build.get("race"))
    result.setdefault("class", first.get("class"))
    result.setdefault("subclass", first.get("subclass"))
    result.setdefault("spells", list(unit.get("spells") or []))
    weapons = _unit_weapon_names(unit)
    result.setdefault("weapons", weapons)
    result.setdefault("armor", [])
    result.setdefault("gear", [])
    result.setdefault("feats", list((build.get("feats") or [])))
    return result


def _source_pack(state=None):
    runtime = (state or {}).get("combat_runtime") or {}
    if not isinstance(runtime, dict):
        return {"runtime_version": "2.2.0", "content_pin": None,
                "source": "selected-party.json"}
    return {"runtime_version": runtime.get("runtime_version") or "2.2.0",
            "content_pin": runtime.get("content_pin"),
            "source": "saved-game"}


def _source_for_unit(unit, *, kind, game_id=None, state=None, state_revision=None,
                     static_rule_adoption=None, missing_fields=None):
    build = unit.get("build") or {}
    first = _first_class(build)
    snapshot_kind = "save_snapshot" if kind == "existing_save" else "builtin_start"
    return {
        "kind": kind,
        "record_id": None,
        "revision": None,
        "record_hash": character_instance._canonical_hash({"unit": unit}),
        "source_game_id": game_id,
        "source_entity_id": unit.get("entity_id"),
        "source_pack": _source_pack(state),
        "rules_edition": "2014" if static_rule_adoption else "unknown",
        "rules_version": static_rule_adoption or None,
        "imported_at": None,
        "preserved": True,
        "snapshot_kind": snapshot_kind,
        "state_exact": kind == "existing_save",
        "missing_fields": list(missing_fields or []),
        "conversion_notes": [],
        "source_state_revision": state_revision,
        "source_name": unit.get("name"),
        "source_class": first.get("class"),
        "source_subclass": first.get("subclass"),
    }


def _builtin_persona(name, party_dir=None):
    pdir = party_dir if party_dir is not None else config.PARTY_DIR
    seed_text = persona_resolver.read_seed_persona(pdir, name)
    if seed_text:
        return {"text": seed_text, "notes": "", "base_source": f"party/{str(name).strip().lower()}.md"}
    return {}


def _game_display_info(game_id, meta):
    meta = meta if isinstance(meta, dict) else {}
    saved_at = meta.get("updated_at") or meta.get("created_at") or None
    if not saved_at and isinstance(game_id, str):
        m = re.search(r"(\d{4})(\d{2})(\d{2})-(\d{2})(\d{2})(\d{2})", game_id)
        if m:
            saved_at = f"{m.group(1)}-{m.group(2)}-{m.group(3)}T{m.group(4)}:{m.group(5)}:{m.group(6)}"
    raw_title = meta.get("title") or meta.get("label") or meta.get("name")
    if isinstance(raw_title, str) and raw_title.strip():
        return raw_title.strip(), saved_at
    module_id = meta.get("module_id") or ""
    mod_label = "风暴残骸岛" if module_id == "stormwreck" else (module_id or "历史存档")
    return mod_label, saved_at


def seed_defaults_for_record(record, *, party_dir=None):
    if not isinstance(record, dict):
        return None
    persona = record.get("persona") if isinstance(record.get("persona"), dict) else {}
    source = record.get("source") if isinstance(record.get("source"), dict) else {}
    defaults_party = dnd_hub.DEFAULTS.get("party") or {}
    matched_name = None
    matched_unit = None
    base_src = persona.get("base_source")
    if isinstance(base_src, str) and base_src.strip():
        fname = persona_resolver._normalize_seed_filename(base_src)
        if fname:
            stem = fname[:-3].lower()
            for cand, u in defaults_party.items():
                if cand.lower() == stem:
                    matched_name, matched_unit = cand, u
                    break
    if matched_unit is None and source.get("source_entity_id"):
        for cand, u in defaults_party.items():
            if u.get("entity_id") == source.get("source_entity_id"):
                matched_name, matched_unit = cand, u
                break
    if matched_unit is None and isinstance(source.get("source_name"), str) and source["source_name"].strip():
        wanted = source["source_name"].strip().lower()
        for cand, u in defaults_party.items():
            if cand.lower() == wanted:
                matched_name, matched_unit = cand, u
                break
    if matched_unit is None:
        rec_name = ((record.get("identity") or {}).get("name")
                    if isinstance(record.get("identity"), dict) else record.get("name"))
        if isinstance(rec_name, str) and rec_name.strip():
            wanted = rec_name.strip().lower()
            for cand, u in defaults_party.items():
                if cand.lower() == wanted:
                    matched_name, matched_unit = cand, u
                    break
    if matched_unit is None or not matched_name:
        return None
    card = _card_for_unit(matched_unit, _static_cards())
    weapons = []
    for item in list(card.get("weapons") or []) + _unit_weapon_names(matched_unit):
        w_name = item.get("weapon") if isinstance(item, dict) else item
        if isinstance(w_name, str) and w_name.strip() and w_name.strip() not in weapons:
            weapons.append(w_name.strip())
    raw_armor = card.get("armor")
    if isinstance(raw_armor, str) and raw_armor.strip():
        armor = [raw_armor.strip()]
    elif isinstance(raw_armor, list):
        armor = list(dict.fromkeys(a.strip() for a in raw_armor if isinstance(a, str) and a.strip()))
    else:
        armor = []
    gear = list(dict.fromkeys(
        g.strip() for g in (card.get("gear") or [])
        if isinstance(g, str) and g.strip() and "数量未另指定" not in g
    ))
    all_spells = list(dict.fromkeys(
        s.strip() for s in list(matched_unit.get("spells") or []) + list(card.get("spells") or [])
        if isinstance(s, str) and s.strip()
    ))
    spell_lib = dnd_hub.spell_lib()
    cantrips = [s for s in all_spells if (spell_lib.get(s) or {}).get("level") == 0]
    known_spells = [s for s in all_spells if (spell_lib.get(s) or {}).get("level", 0) > 0]
    pdir = party_dir if party_dir is not None else config.PARTY_DIR
    persona_text = persona_resolver.read_seed_persona(pdir, matched_name)
    return {
        "has_seed": True,
        "seed_name": matched_name,
        "base_source": f"party/{matched_name.lower()}.md",
        "persona_text": persona_text,
        "weapons": weapons,
        "armor": armor,
        "gear": gear,
        "cantrips": cantrips,
        "known_spells": known_spells,
        "spells": all_spells,
    }


def _row(instance, *, source_kind, game_id=None, entity_id=None, state_revision=None,
         game_label=None, saved_at=None):
    mechanics = instance.get("mechanics") or {}
    build = instance.get("build") or {}
    first = _first_class(build)
    return {
        "source_kind": source_kind,
        "source_game_id": game_id,
        "source_entity_id": entity_id,
        "source_state_revision": state_revision,
        "game_label": game_label,
        "saved_at": saved_at,
        "name": instance["identity"]["name"],
        "level": first.get("level"),
        "class": first.get("class"),
        "subclass": first.get("subclass"),
        "race": build.get("race"),
        "subrace": build.get("subrace"),
        "hp": mechanics.get("hp"), "max": mechanics.get("max"), "ac": mechanics.get("ac"),
        "has_persona": persona_resolver.has_persona_content(instance.get("persona")),
        "summary": instance["support"]["summary"],
        "technical": deepcopy(instance["support"].get("technical") or {}),
        "gaps_count": len(instance["support"].get("gaps") or []),
        "snapshot_kind": (instance.get("source") or {}).get("snapshot_kind"),
        "state_exact": (instance.get("source") or {}).get("state_exact"),
        "missing_fields": deepcopy((instance.get("source") or {}).get("missing_fields") or []),
        "usage_options": (["save_snapshot", "adventure_template"]
                          if source_kind == "existing_save" else ["adventure_template"]),
        "selectable": True,
    }


def list_builtin(party_dir=None):
    cards = _static_cards()
    rows = []
    for name, unit in (dnd_hub.DEFAULTS.get("party") or {}).items():
        card = _card_for_unit(unit, cards)
        source = _source_for_unit(unit, kind="existing_builtin",
                                  static_rule_adoption=_static_rule_adoption())
        persona = _builtin_persona(card.get("name") or name, party_dir=party_dir)
        instance = character_instance.from_unit(unit, card, source=source, persona=persona)
        rows.append(_row(instance, source_kind="existing_builtin",
                         entity_id=unit.get("entity_id")))
    return rows


def list_saved(host, game_id=None):
    rows = []
    root = getattr(host, "games_root", None)
    if not root or not os.path.isdir(root):
        return rows
    names = [game_id] if game_id else sorted(os.listdir(root))
    for name in names:
        gdir = GameDir(root, name)
        if not gdir.exists() or not os.path.isfile(gdir.state_path):
            continue
        try:
            state = read_json(gdir.state_path)
            meta = gdir.read_meta()
        except Exception:
            continue
        game_label, saved_at = _game_display_info(name, meta)
        party = state.get("party") or {}
        party_source = state.get("party_source") or {}
        source_members = party_source.get("members") if isinstance(party_source, dict) else {}
        if not isinstance(source_members, dict):
            source_members = {}
        for party_name, unit in party.items():
            if not isinstance(unit, dict) or not isinstance(unit.get("entity_id"), str):
                continue
            source_member = (source_members or {}).get(unit["entity_id"]) or {}
            card = source_member.get("combat_card") if isinstance(source_member, dict) else None
            missing = []
            if not isinstance(card, dict):
                card, missing = _card_from_unit_only(unit, party_name)
            else:
                card.setdefault("name", party_name)
                missing = _missing_card_fields(card)
            source = _source_for_unit(
                unit, kind="existing_save", game_id=name, state=state,
                state_revision=meta.get("revision"), missing_fields=missing,
            )
            persona = source_member.get("persona") if isinstance(source_member, dict) else None
            instance = character_instance.from_unit(unit, card, source=source, persona=persona)
            rows.append(_row(instance, source_kind="existing_save", game_id=name,
                             entity_id=unit.get("entity_id"),
                             state_revision=meta.get("revision"),
                             game_label=game_label, saved_at=saved_at))
    return rows


def list_existing(host, game_id=None):
    pdir = host.party_dir() if host is not None and hasattr(host, "party_dir") else config.PARTY_DIR
    rows = list_builtin(party_dir=pdir) + list_saved(host, game_id=game_id)
    return {"ok": True, "schema": "dnd.character-existing/1",
            "records": rows}


def _find_builtin(selection, party_dir=None):
    name = selection.get("name")
    entity_id = selection.get("entity_id")
    cards = _static_cards()
    for candidate_name, unit in (dnd_hub.DEFAULTS.get("party") or {}).items():
        if entity_id and unit.get("entity_id") != entity_id:
            continue
        if name and candidate_name != name:
            continue
        card = _card_for_unit(unit, cards)
        source = _source_for_unit(unit, kind="existing_builtin",
                                  static_rule_adoption=_static_rule_adoption())
        persona = _builtin_persona(card.get("name") or candidate_name, party_dir=party_dir)
        return character_instance.from_unit(unit, card, source=source, persona=persona)
    return None


def _find_saved(host, selection):
    game_id = selection.get("game_id")
    entity_id = selection.get("entity_id")
    name = selection.get("name")
    if not game_id:
        return None
    gdir = GameDir(host.games_root, game_id)
    if not gdir.exists() or not os.path.isfile(gdir.state_path):
        return None
    state = read_json(gdir.state_path)
    meta = gdir.read_meta()
    party = state.get("party") or {}
    for party_name, unit in party.items():
        if not isinstance(unit, dict):
            continue
        if entity_id and unit.get("entity_id") != entity_id:
            continue
        if name and party_name != name:
            continue
        party_source = state.get("party_source") or {}
        members = party_source.get("members") if isinstance(party_source, dict) else {}
        source_member = (members or {}).get(unit.get("entity_id")) if isinstance(members, dict) else {}
        card = source_member.get("combat_card") if isinstance(source_member, dict) else None
        missing = []
        if not isinstance(card, dict):
            card, missing = _card_from_unit_only(unit, party_name)
        else:
            card.setdefault("name", party_name)
            missing = _missing_card_fields(card)
        source = _source_for_unit(unit, kind="existing_save", game_id=game_id, state=state,
                                  state_revision=meta.get("revision"), missing_fields=missing)
        persona = source_member.get("persona") if isinstance(source_member, dict) else None
        return character_instance.from_unit(unit, card, source=source, persona=persona)
    return None


def existing_instance(host, selection):
    if not isinstance(selection, dict):
        raise character_instance.CharacterInstanceError(
            "CHARACTER_SOURCE_INVALID", "既有角色选择必须是对象。")
    kind = selection.get("source_kind") or selection.get("kind")
    usage = selection.get("usage")
    if kind in ("existing_builtin", "builtin"):
        pdir = host.party_dir() if host is not None and hasattr(host, "party_dir") else config.PARTY_DIR
        instance = _find_builtin(selection, party_dir=pdir)
        if usage == "save_snapshot":
            raise character_instance.CharacterInstanceError(
                "CHARACTER_SNAPSHOT_REQUIRED", "默认队伍不是已保存游戏的存档快照。")
        if instance is not None:
            instance = character_instance.as_adventure_template(instance)
    elif kind in ("existing_save", "saved"):
        instance = _find_saved(host, selection)
        if instance is not None and usage == "adventure_template":
            instance = character_instance.as_adventure_template(instance)
        elif instance is not None and usage in (None, "save_snapshot"):
            instance = character_instance.as_save_snapshot(instance)
    else:
        raise character_instance.CharacterInstanceError(
            "CHARACTER_SOURCE_INVALID", "既有角色来源不受支持。")
    if instance is None:
        raise character_instance.CharacterInstanceError(
            "CHARACTER_NOT_FOUND", "没有找到这个既有角色。", fields=[kind])
    return instance


def instance_for_source(host, source):
    """Resolve one party member source to a normalized instance."""
    if not isinstance(source, dict):
        raise character_instance.CharacterInstanceError(
            "CHARACTER_SOURCE_INVALID", "成员来源必须是对象。")
    kind = source.get("kind")
    if kind == "custom_template":
        template = host.characters.get_template(source.get("character_id"), source.get("revision"))
        return character_instance.from_template(template)
    if kind == "imported_record":
        record = host.characters.get_import(source.get("record_id"), source.get("revision"))
        return character_instance.from_import(record)
    if kind in ("existing_builtin", "existing_save", "builtin", "saved"):
        return existing_instance(host, {**source, "source_kind": kind,
                                        "usage": source.get("usage")})
    if kind == "import_file":
        payload = source.get("import") or source.get("payload")
        return character_instance.from_import(payload, source_kind="import_file")
    raise character_instance.CharacterInstanceError(
        "CHARACTER_SOURCE_INVALID", f"未知角色来源：{kind!r}")
