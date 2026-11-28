# -*- coding: utf-8 -*-
"""Local versioned character templates.

The library stores templates, their revision history, and request receipts in
one atomically replaced pack. It never writes game state and never allocates a
game entity id. D2 is responsible for instantiating a template into a game.
"""
from copy import deepcopy
import datetime
import json
from pathlib import Path
import uuid

from atomic_io import path_lock, read_bytes, write_bytes_atomic

import dnd_hub

from . import character_contract, character_import, character_instance, persona_resolver


SCHEMA = "dnd.character-library/1"


def _validate_tags(raw_tags):
    try:
        return character_contract.normalize_tags(raw_tags)
    except character_contract.CharacterContractError as exc:
        raise CharacterLibraryError("CHARACTER_EDIT_INVALID", exc.detail, status=422) from exc


def _racial_allowed_spells(build, spell_lib):
    allowed = set()
    race_cn, subrace_cn = character_instance._race_ids(build or {})
    race_lib = dnd_hub.race_lib()
    race_data = race_lib.get(race_cn) or {}
    sub_data = ((race_data.get("subraces") or {}).get(subrace_cn) or {}) if subrace_cn else {}
    features = list(race_data.get("features") or []) + list(sub_data.get("features") or [])
    if not features:
        return allowed
    combined = "\n".join(f"{f.get('name') or ''} {f.get('desc') or ''}"
                         for f in features if isinstance(f, dict))
    class_cantrip_hints = (
        ("法师法术列表中自选戏法", "Wizard"),
        ("德鲁伊法术列表中自选戏法", "Druid"),
        ("吟游诗人法术列表中自选戏法", "Bard"),
        ("牧师法术列表中自选戏法", "Cleric"),
        ("术士法术列表中自选戏法", "Sorcerer"),
        ("邪术师法术列表中自选戏法", "Warlock"),
    )
    for phrase, cls_name in class_cantrip_hints:
        if phrase in combined:
            for sp_name, sp_row in spell_lib.items():
                if (sp_row or {}).get("level") == 0 and cls_name in ((sp_row or {}).get("classes") or []):
                    allowed.add(sp_name)
    if "次级幻影" in combined and "小幻象" in spell_lib:
        allowed.add("小幻象")
    for sp_name in spell_lib:
        if len(sp_name) >= 2 and sp_name in combined:
            allowed.add(sp_name)
    return allowed


def _edit_spell_list(value, label):
    if not isinstance(value, list) or not all(isinstance(x, str) and x.strip() for x in value):
        raise CharacterLibraryError("CHARACTER_EDIT_INVALID", f"{label} 必须是法术名列表。")
    return list(dict.fromkeys(x.strip() for x in value))


def _apply_import_edits(record, edits):
    if not isinstance(edits, dict):
        raise CharacterLibraryError("CHARACTER_EDIT_INVALID", "edits 必须是对象。")
    unknown = set(edits) - IMPORT_EDITABLE_FIELDS
    if unknown:
        raise CharacterLibraryError(
            "CHARACTER_FIELD_NOT_EDITABLE",
            "这些字段不能直接编辑；要改职业/等级/种族/属性请创建可编辑副本。",
            status=422)
    result = deepcopy(record)
    if "name" in edits:
        name = edits["name"]
        if not isinstance(name, str) or not name.strip():
            raise CharacterLibraryError("CHARACTER_EDIT_INVALID", "显示名不能为空。")
        result.setdefault("identity", {})["name"] = name.strip()
        result["identity"]["name_key"] = character_instance._name_key(name)
    if "persona" in edits:
        persona = edits["persona"]
        if isinstance(persona, str):
            persona = {"text": persona}
        if not isinstance(persona, dict):
            raise CharacterLibraryError("CHARACTER_EDIT_INVALID", "persona 必须是对象或字符串。")
        result["persona"] = deepcopy(persona)
    if "tags" in edits:
        result["tags"] = _validate_tags(edits["tags"])
    else:
        result.setdefault("tags", [])
    old_mechanics = record.get("mechanics") or {}
    existing_spells = set()
    for sk in ("spells", "cantrips", "known", "prepared", "spellbook"):
        for item in old_mechanics.get(sk) or []:
            if isinstance(item, str) and item.strip():
                existing_spells.add(item.strip())
    mechanics = result.setdefault("mechanics", {})
    spell_lib = dnd_hub.spell_lib()
    racial_spells = _racial_allowed_spells(result.get("build"), spell_lib)
    for key in IMPORT_EDITABLE_MECHANICS:
        if key not in edits:
            continue
        value = edits[key]
        if key in ("spells", "cantrips", "known", "prepared", "spellbook"):
            value = _edit_spell_list(value, key)
            build_classes = {c.get("class") for c in (result.get("build") or {}).get("classes") or []}
            for name in value:
                spell = spell_lib.get(name)
                if spell is None:
                    raise CharacterLibraryError("CHARACTER_SPELL_UNKNOWN", f"法术库没有 {name!r}。")
                tags = spell.get("classes") or []
                if (name not in existing_spells
                        and name not in racial_spells
                        and tags and "special" not in tags
                        and build_classes and not (set(tags) & build_classes)):
                    raise CharacterLibraryError("CHARACTER_SPELL_ILLEGAL", f"{name} 不属于该角色可用的法术列表。")
        elif key == "weapons":
            if isinstance(value, str):
                value = [value]
            if not isinstance(value, list):
                raise CharacterLibraryError("CHARACTER_EDIT_INVALID", "weapons 必须是名称列表。")
            cleaned_weapons = []
            for item in value:
                if isinstance(item, str) and item.strip():
                    w_name = item.strip()
                elif isinstance(item, dict) and isinstance(item.get("weapon"), str) and item["weapon"].strip():
                    w_name = item["weapon"].strip()
                else:
                    raise CharacterLibraryError("CHARACTER_EDIT_INVALID", "weapons 每项必须是武器名称。")
                if w_name not in cleaned_weapons:
                    cleaned_weapons.append(w_name)
            value = cleaned_weapons
        elif key in ("armor", "gear"):
            if isinstance(value, str):
                value = [value]
            if not isinstance(value, list) or not all(isinstance(x, str) and x.strip() for x in value):
                raise CharacterLibraryError("CHARACTER_EDIT_INVALID", f"{key} 必须是名称列表。")
            value = list(dict.fromkeys(x.strip() for x in value))
        elif key == "equipment":
            if not isinstance(value, (list, dict)):
                raise CharacterLibraryError("CHARACTER_EDIT_INVALID", "equipment 必须是列表或对象。")
        mechanics[key] = deepcopy(value)
    if "spells" not in edits and any(k in edits for k in ("cantrips", "known", "prepared")):
        synced = list(dict.fromkeys(
            list(mechanics.get("cantrips") or [])
            + list(mechanics.get("known") or [])
            + list(mechanics.get("prepared") or [])
        ))
        mechanics["spells"] = synced
    if isinstance(result.get("source"), dict) and isinstance(result["source"].get("missing_fields"), list):
        filled = {k for k in ("weapons", "armor", "gear") if mechanics.get(k)}
        result["source"]["missing_fields"] = [
            f for f in result["source"]["missing_fields"] if f not in filled
        ]
    built = character_instance.from_import(result)
    result["support_snapshot"] = deepcopy(built["support"])
    result.setdefault("source", {})["record_hash"] = character_instance._canonical_hash(
        {k: v for k, v in result.items() if k not in ("support_snapshot",)})
    return result


class CharacterLibraryError(ValueError):
    def __init__(self, code, detail, *, status=422, current_revision=None):
        super().__init__(detail)
        self.code = code
        self.detail = detail
        self.status = status
        self.current_revision = current_revision


def _now():
    return datetime.datetime.now().isoformat(timespec="seconds")


def _canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


IMPORT_EDITABLE_FIELDS = {
    "name", "persona", "tags", "weapons", "armor", "gear", "equipment",
    "spells", "cantrips", "known", "prepared", "spellbook",
}
TEMPLATE_EDITABLE_FIELDS = {"name", "persona", "tags"}
IMPORT_EDITABLE_MECHANICS = {"weapons", "armor", "gear", "equipment",
                             "spells", "cantrips", "known", "prepared", "spellbook"}


def _empty():
    return {"schema": SCHEMA, "revision": 0, "templates": {}, "imports": {}, "requests": {}}


class CharacterLibraryStore:
    def __init__(self, data_dir):
        self.path = Path(data_dir) / "characters" / "personal.pack.json"

    def _pack(self):
        try:
            raw = read_bytes(self.path)
        except FileNotFoundError:
            return _empty()
        try:
            pack = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeError) as exc:
            raise CharacterLibraryError("CHARACTER_LIBRARY_INVALID",
                                        "角色库无法读取；原文件未改动。", status=500) from exc
        if (not isinstance(pack, dict) or pack.get("schema") != SCHEMA
                or type(pack.get("revision")) is not int
                or not isinstance(pack.get("templates"), dict)
                or not isinstance(pack.get("requests"), dict)):
            raise CharacterLibraryError("CHARACTER_LIBRARY_INVALID",
                                        "角色库结构不受支持；原文件未改动。", status=500)
        if "imports" not in pack:
            pack["imports"] = {}
        if not isinstance(pack["imports"], dict):
            raise CharacterLibraryError("CHARACTER_LIBRARY_INVALID",
                                        "角色库导入区结构不受支持；原文件未改动。", status=500)
        return pack

    def _write(self, operation, payload, edit):
        rid = payload.get("request_id") if isinstance(payload, dict) else None
        if not isinstance(rid, str) or not rid.strip():
            raise CharacterLibraryError("REQUEST_ID_REQUIRED", "显式创建/升级需要 request_id。")
        rid = rid.strip()
        with path_lock(self.path):
            pack = self._pack()
            previous = pack["requests"].get(rid)
            if previous is not None:
                if previous.get("operation") != operation or _canonical(previous.get("payload")) != _canonical(payload):
                    raise CharacterLibraryError("REQUEST_ID_CONFLICT",
                                                "此 request_id 已用于其他操作，请先查询原结果。", status=409)
                return deepcopy(previous["result"])
            result = edit(pack)
            pack["revision"] += 1
            result = {"ok": True, "request_id": rid, "library_revision": pack["revision"], **result}
            pack["requests"][rid] = {"operation": operation, "payload": deepcopy(payload),
                                     "result": deepcopy(result)}
            frozen = (json.dumps(pack, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
            self.path.parent.mkdir(parents=True, exist_ok=True)
            write_bytes_atomic(self.path, frozen, backup=True)
            return result

    @staticmethod
    def _latest(pack, character_id):
        saved = pack["templates"].get(character_id)
        if not saved or not isinstance(saved.get("versions"), list) or not saved["versions"]:
            raise CharacterLibraryError("CHARACTER_NOT_FOUND", "没有这个角色模板。", status=404)
        return saved, saved["versions"][-1]

    @staticmethod
    def _summary(template):
        support = template.get("support_snapshot") or {}
        build = template.get("build") or {}
        persona = template.get("persona")
        return {"character_id": template["character_id"], "name": template.get("name"),
                "starting_level": template.get("starting_level"),
                "level": template.get("starting_level"),
                "revision": template.get("revision"),
                "class": ((build.get("classes") or [{}])[0]).get("class"),
                "subclass": ((build.get("classes") or [{}])[0]).get("subclass"),
                "race": build.get("race"),
                "subrace": build.get("subrace"),
                "tags": list(template.get("tags") or []),
                "has_persona": persona_resolver.has_persona_content(persona),
                "has_notes": persona_resolver.has_persona_notes(persona),
                "summary": support.get("summary"),
                "technical": deepcopy(support.get("technical") or {}),
                "gaps_count": len(support.get("gaps") or []),
                "snapshot_kind": "custom_template", "state_exact": False, "missing_fields": [],
                "editable_scope": sorted(TEMPLATE_EDITABLE_FIELDS) + ["custom-builder-1-3"],
                "updated_at": template.get("updated_at"), "record_kind": "custom_template"}

    @staticmethod
    def _import_summary(record):
        build = record.get("build") or {}
        first = (build.get("classes") or [{}])[0]
        support = record.get("support_snapshot") or {}
        persona = record.get("persona")
        return {"record_id": record.get("record_id"), "name": (record.get("identity") or {}).get("name"),
                "level": first.get("level"), "revision": record.get("revision"),
                "class": first.get("class"), "subclass": first.get("subclass"),
                "race": build.get("race"),
                "subrace": build.get("subrace"),
                "tags": list(record.get("tags") or []),
                "has_persona": persona_resolver.has_persona_content(persona),
                "has_notes": persona_resolver.has_persona_notes(persona),
                "summary": support.get("summary"),
                "technical": deepcopy(support.get("technical") or {}),
                "gaps_count": len(support.get("gaps") or []),
                "source_kind": (record.get("source") or {}).get("kind"),
                "snapshot_kind": (record.get("source") or {}).get("snapshot_kind"),
                "state_exact": (record.get("source") or {}).get("state_exact"),
                "missing_fields": deepcopy((record.get("source") or {}).get("missing_fields") or []),
                "editable_scope": sorted(IMPORT_EDITABLE_FIELDS),
                "preserved": True, "updated_at": record.get("updated_at"),
                "record_kind": "imported_record"}

    def list_templates(self):
        pack = self._pack()
        rows = []
        for character_id, saved in pack["templates"].items():
            versions = saved.get("versions") or []
            if versions:
                rows.append(self._summary(versions[-1]))
        imports = []
        for record_id, saved in pack.get("imports", {}).items():
            versions = saved.get("versions") or []
            if versions:
                imports.append(self._import_summary(versions[-1]))
        return {"ok": True, "schema": "dnd.character-library-list/1",
                "revision": pack["revision"], "characters": rows, "imports": imports,
                "records": rows + imports}

    def get_template(self, character_id, revision=None):
        pack = self._pack()
        saved, latest = self._latest(pack, character_id)
        if revision is None:
            return deepcopy(latest)
        try:
            revision = int(revision)
        except (TypeError, ValueError) as exc:
            raise CharacterLibraryError("CHARACTER_REVISION_INVALID", "revision 必须是整数。") from exc
        found = next((row for row in saved["versions"] if int(row.get("revision", 0)) == revision), None)
        if found is None:
            raise CharacterLibraryError("CHARACTER_REVISION_NOT_FOUND", "没有这个角色版本。", status=404)
        return deepcopy(found)

    @staticmethod
    def _latest_import(pack, record_id):
        saved = pack.get("imports", {}).get(record_id)
        if not saved or not isinstance(saved.get("versions"), list) or not saved["versions"]:
            raise CharacterLibraryError("CHARACTER_NOT_FOUND", "没有这个导入角色记录。", status=404)
        return saved, saved["versions"][-1]

    def get_import(self, record_id, revision=None):
        pack = self._pack()
        saved, latest = self._latest_import(pack, record_id)
        if revision is None:
            return deepcopy(latest)
        try:
            revision = int(revision)
        except (TypeError, ValueError) as exc:
            raise CharacterLibraryError("CHARACTER_REVISION_INVALID", "revision 必须是整数。") from exc
        found = next((row for row in saved["versions"] if int(row.get("revision", 0)) == revision), None)
        if found is None:
            raise CharacterLibraryError("CHARACTER_REVISION_NOT_FOUND", "没有这个导入角色版本。", status=404)
        return deepcopy(found)

    def get_record(self, record_id, revision=None):
        pack = self._pack()
        if record_id in pack.get("templates", {}):
            return self.get_template(record_id, revision)
        return self.get_import(record_id, revision)

    def create_import(self, payload):
        payload = payload or {}
        file_payload = payload.get("import")
        if not isinstance(file_payload, dict):
            raise CharacterLibraryError("CHARACTER_IMPORT_INVALID", "导入请求缺 import 内容。")
        requested_id = payload.get("record_id")
        if requested_id is not None and (not isinstance(requested_id, str) or not requested_id.strip()):
            raise CharacterLibraryError("CHARACTER_ID_INVALID", "record_id 必须是非空字符串。")
        def edit(pack):
            record = character_import.record_from_payload(
                file_payload, record_id=requested_id)
            record_id = record["record_id"]
            if record_id in pack.get("imports", {}):
                raise CharacterLibraryError("CHARACTER_ID_CONFLICT", "导入角色 id 已存在。", status=409)
            pack.setdefault("imports", {})[record_id] = {"versions": [record]}
            return {"record_id": record_id, "revision": 1, "import": deepcopy(record),
                    "support": deepcopy(record.get("support_snapshot") or {})}
        return self._write("import_create", {"request_id": payload.get("request_id"),
                                              "import": file_payload,
                                              "record_id": payload.get("record_id")}, edit)

    def update_import(self, payload):
        payload = payload or {}
        record_id = payload.get("record_id")
        expected = payload.get("expected_revision")
        edits = payload.get("edits")
        if not isinstance(record_id, str) or not record_id.strip():
            raise CharacterLibraryError("CHARACTER_NOT_FOUND", "缺 record_id。", status=404)
        if not isinstance(edits, dict) or not edits:
            raise CharacterLibraryError("CHARACTER_EDIT_INVALID", "edits 不能为空。")
        if expected is not None:
            try:
                expected = int(expected)
            except (TypeError, ValueError) as exc:
                raise CharacterLibraryError("CHARACTER_REVISION_INVALID", "expected_revision 必须是整数。") from exc
        def edit(pack):
            saved, latest = self._latest_import(pack, record_id)
            if expected is not None and int(expected) != int(latest.get("revision", 0)):
                raise CharacterLibraryError("CHARACTER_REVISION_CONFLICT",
                                            "角色记录已更新，请重新读取。", status=409,
                                            current_revision=latest.get("revision"))
            updated = _apply_import_edits(latest, edits)
            updated["record_id"] = record_id
            updated["revision"] = int(latest.get("revision", 0)) + 1
            updated["created_at"] = latest.get("created_at") or _now()
            updated["updated_at"] = _now()
            saved["versions"].append(updated)
            return {"record_id": record_id, "revision": updated["revision"],
                    "import": deepcopy(updated),
                    "support": deepcopy(updated.get("support_snapshot") or {})}
        return self._write("import_update", {"request_id": payload.get("request_id"),
                                              "record_id": record_id,
                                              "expected_revision": expected,
                                              "edits": edits}, edit)

    def update_template(self, payload):
        payload = payload or {}
        character_id = payload.get("character_id") or payload.get("record_id")
        expected = payload.get("expected_revision")
        edits = payload.get("edits")
        if not isinstance(character_id, str) or not character_id.strip():
            raise CharacterLibraryError("CHARACTER_NOT_FOUND", "缺 character_id。", status=404)
        if not isinstance(edits, dict) or not edits:
            raise CharacterLibraryError("CHARACTER_EDIT_INVALID", "edits 不能为空。")
        unknown = set(edits) - TEMPLATE_EDITABLE_FIELDS
        if unknown:
            raise CharacterLibraryError(
                "CHARACTER_FIELD_NOT_EDITABLE",
                "自定义角色当前仅支持直接修改显示名、角色设定与版本标签。",
                status=422)
        if expected is not None:
            try:
                expected = int(expected)
            except (TypeError, ValueError) as exc:
                raise CharacterLibraryError("CHARACTER_REVISION_INVALID", "expected_revision 必须是整数。") from exc
        def edit(pack):
            saved, latest = self._latest(pack, character_id)
            if expected is not None and int(expected) != int(latest.get("revision", 0)):
                raise CharacterLibraryError("CHARACTER_REVISION_CONFLICT",
                                            "角色模板已更新，请重新读取。", status=409,
                                            current_revision=latest.get("revision"))
            updated = deepcopy(latest)
            if "name" in edits:
                name = edits["name"]
                if not isinstance(name, str) or not name.strip():
                    raise CharacterLibraryError("CHARACTER_EDIT_INVALID", "显示名不能为空。")
                clean_name = name.strip()
                updated["name"] = clean_name
                if isinstance(updated.get("spec"), dict):
                    updated["spec"]["name"] = clean_name
                if isinstance(updated.get("sheet"), dict):
                    updated["sheet"]["name"] = clean_name
            if "persona" in edits:
                persona = edits["persona"]
                if isinstance(persona, str):
                    persona = {"text": persona}
                if not isinstance(persona, dict):
                    raise CharacterLibraryError("CHARACTER_EDIT_INVALID", "persona 必须是对象或字符串。")
                updated["persona"] = deepcopy(persona)
            if "tags" in edits:
                updated["tags"] = _validate_tags(edits["tags"])
            else:
                updated.setdefault("tags", [])
            updated["character_id"] = character_id
            updated["revision"] = int(latest.get("revision", 0)) + 1
            updated["created_at"] = latest.get("created_at") or _now()
            updated["updated_at"] = _now()
            saved["versions"].append(updated)
            return {"character_id": character_id, "record_id": character_id,
                    "revision": updated["revision"],
                    "template": deepcopy(updated),
                    "sheet": deepcopy(updated.get("sheet") or {})}
        return self._write("template_update", {"request_id": payload.get("request_id"),
                                                "character_id": character_id,
                                                "expected_revision": expected,
                                                "edits": edits}, edit)

    def update_record(self, payload):
        payload = payload or {}
        target_id = payload.get("record_id") or payload.get("character_id")
        if isinstance(target_id, str) and target_id.strip():
            pack = self._pack()
            if target_id in pack.get("templates", {}) or (
                    target_id.startswith("char-") and target_id not in pack.get("imports", {})):
                return self.update_template(payload)
        return self.update_import(payload)

    def copy_import(self, payload):
        payload = payload or {}
        record_id = payload.get("record_id")
        revision = payload.get("revision")
        new_name = payload.get("name")
        has_tags = "tags" in payload
        raw_tags = payload.get("tags")
        if not isinstance(record_id, str) or not record_id.strip():
            raise CharacterLibraryError("CHARACTER_NOT_FOUND", "缺 record_id。", status=404)
        def edit(pack):
            saved, latest = self._latest_import(pack, record_id)
            source = latest
            if revision is not None:
                try:
                    wanted = int(revision)
                except (TypeError, ValueError) as exc:
                    raise CharacterLibraryError("CHARACTER_REVISION_INVALID", "revision 必须是整数。") from exc
                source = next((row for row in saved["versions"]
                               if int(row.get("revision", 0)) == wanted), None)
                if source is None:
                    raise CharacterLibraryError("CHARACTER_REVISION_NOT_FOUND",
                                                "没有这个导入角色版本。", status=404)
            copy = deepcopy(source)
            new_id = "imp-" + uuid.uuid4().hex
            copy["record_id"] = new_id
            copy["revision"] = 1
            copy["created_at"] = _now()
            copy["updated_at"] = copy["created_at"]
            if new_name is not None:
                if not isinstance(new_name, str) or not new_name.strip():
                    raise CharacterLibraryError("CHARACTER_EDIT_INVALID", "副本显示名不能为空。")
                copy.setdefault("identity", {})["name"] = new_name.strip()
                copy["identity"]["name_key"] = character_instance._name_key(new_name)
            if has_tags and raw_tags is not None:
                copy["tags"] = _validate_tags(raw_tags)
            else:
                copy["tags"] = list(source.get("tags") or [])
            copy.setdefault("source", {})["preserved"] = True
            copy["source"]["record_id"] = new_id
            copy["source"]["copied_from"] = {"record_id": record_id,
                                             "revision": source.get("revision")}
            built = character_instance.from_import(copy)
            copy["support_snapshot"] = deepcopy(built["support"])
            pack.setdefault("imports", {})[new_id] = {"versions": [copy]}
            return {"record_id": new_id, "revision": 1, "import": deepcopy(copy),
                    "support": deepcopy(copy.get("support_snapshot") or {})}
        write_payload = {"request_id": payload.get("request_id"),
                         "record_id": record_id, "revision": revision,
                         "name": new_name}
        if has_tags:
            write_payload["tags"] = raw_tags
        return self._write("import_copy", write_payload, edit)

    def copy_template(self, payload):
        payload = payload or {}
        character_id = payload.get("character_id") or payload.get("record_id")
        revision = payload.get("revision")
        new_name = payload.get("name")
        has_tags = "tags" in payload
        raw_tags = payload.get("tags")
        if not isinstance(character_id, str) or not character_id.strip():
            raise CharacterLibraryError("CHARACTER_NOT_FOUND", "缺 character_id。", status=404)
        def edit(pack):
            saved, latest = self._latest(pack, character_id)
            source = latest
            if revision is not None:
                try:
                    wanted = int(revision)
                except (TypeError, ValueError) as exc:
                    raise CharacterLibraryError("CHARACTER_REVISION_INVALID", "revision 必须是整数。") from exc
                source = next((row for row in saved["versions"]
                               if int(row.get("revision", 0)) == wanted), None)
                if source is None:
                    raise CharacterLibraryError("CHARACTER_REVISION_NOT_FOUND",
                                                "没有这个角色版本。", status=404)
            copy = deepcopy(source)
            new_id = "char-" + uuid.uuid4().hex
            copy["character_id"] = new_id
            copy["revision"] = 1
            copy["created_at"] = _now()
            copy["updated_at"] = copy["created_at"]
            if new_name is not None:
                if not isinstance(new_name, str) or not new_name.strip():
                    raise CharacterLibraryError("CHARACTER_EDIT_INVALID", "副本显示名不能为空。")
                clean_name = new_name.strip()
                copy["name"] = clean_name
                if isinstance(copy.get("spec"), dict):
                    copy["spec"]["name"] = clean_name
                if isinstance(copy.get("sheet"), dict):
                    copy["sheet"]["name"] = clean_name
            if has_tags and raw_tags is not None:
                copy["tags"] = _validate_tags(raw_tags)
            else:
                copy["tags"] = list(source.get("tags") or [])
            copy.setdefault("source", {})["copied_from"] = {
                "character_id": character_id, "revision": source.get("revision"),
            }
            pack.setdefault("templates", {})[new_id] = {"versions": [copy]}
            return {"character_id": new_id, "record_id": new_id, "revision": 1,
                    "template": deepcopy(copy),
                    "sheet": deepcopy(copy.get("sheet") or {})}
        write_payload = {"request_id": payload.get("request_id"),
                         "character_id": character_id, "revision": revision,
                         "name": new_name}
        if has_tags:
            write_payload["tags"] = raw_tags
        return self._write("template_copy", write_payload, edit)

    def copy_record(self, payload):
        payload = payload or {}
        target_id = payload.get("record_id") or payload.get("character_id")
        if isinstance(target_id, str) and target_id.strip():
            pack = self._pack()
            if target_id in pack.get("templates", {}) or (
                    target_id.startswith("char-") and target_id not in pack.get("imports", {})):
                return self.copy_template(payload)
        return self.copy_import(payload)

    def delete_record(self, payload):
        payload = payload or {}
        target_id = payload.get("record_id") or payload.get("character_id")
        if not isinstance(target_id, str) or not target_id.strip():
            raise CharacterLibraryError("CHARACTER_NOT_FOUND", "缺要删除的角色 id。", status=404)
        target_id = target_id.strip()
        def edit(pack):
            if target_id in pack.get("templates", {}):
                del pack["templates"][target_id]
                return {"deleted_id": target_id, "record_kind": "custom_template"}
            if target_id in pack.get("imports", {}):
                del pack["imports"][target_id]
                return {"deleted_id": target_id, "record_kind": "imported_record"}
            raise CharacterLibraryError("CHARACTER_NOT_FOUND", "没有找到要删除的角色记录。", status=404)
        return self._write("character_delete", {"request_id": payload.get("request_id"),
                                                 "target_id": target_id}, edit)

    def create(self, payload, *, builder=None):
        builder = builder or character_contract.create_template
        spec = payload.get("spec")
        persona = payload.get("persona") or {}
        has_tags = "tags" in payload
        raw_tags = payload.get("tags")
        def edit(pack):
            built = builder(spec)
            template = deepcopy(built["template"])
            if persona and not template.get("persona"):
                template["persona"] = character_contract.normalize_persona(persona)
            if has_tags and raw_tags is not None:
                template["tags"] = _validate_tags(raw_tags)
            else:
                template.setdefault("tags", [])
            character_id = template.get("character_id") or ("char-" + uuid.uuid4().hex)
            template["character_id"] = character_id
            template["revision"] = 1
            template["created_at"] = template.get("created_at") or _now()
            template["updated_at"] = template["created_at"]
            pack["templates"][character_id] = {"versions": [template]}
            return {"character_id": character_id, "revision": 1,
                    "sheet": deepcopy(built["sheet"]),
                    "required_choices": deepcopy(built.get("required_choices") or []),
                    "warnings": deepcopy(built.get("warnings") or [])}
        write_payload = {"request_id": payload.get("request_id"),
                         "spec": spec, "persona": persona}
        if has_tags:
            write_payload["tags"] = raw_tags
        return self._write("create", write_payload, edit)

    def levelup(self, payload, *, builder=None):
        builder = builder or character_contract.levelup_preview
        character_id = payload.get("character_id")
        target = payload.get("target_level")
        choices = payload.get("choices") or {}
        expected = payload.get("expected_revision")
        def edit(pack):
            saved, latest = self._latest(pack, character_id)
            if expected is not None and int(expected) != int(latest.get("revision", 0)):
                raise CharacterLibraryError("CHARACTER_REVISION_CONFLICT",
                                            "角色模板已更新，请重新读取。", status=409,
                                            current_revision=latest.get("revision"))
            built = builder(latest, target, choices)
            if not built.get("ok"):
                raise CharacterLibraryError(built.get("code") or "CHARACTER_LEVELUP_INVALID",
                                            built.get("error") or "升级校验失败。", status=422)
            template = deepcopy(built["template"])
            template["character_id"] = character_id
            template["revision"] = int(latest.get("revision", 0)) + 1
            template["created_at"] = latest.get("created_at") or _now()
            template["updated_at"] = _now()
            saved["versions"].append(template)
            return {"character_id": character_id, "revision": template["revision"],
                    "sheet": deepcopy(built["sheet"]),
                    "required_choices": deepcopy(built.get("required_choices") or []),
                    "warnings": deepcopy(built.get("warnings") or [])}
        return self._write("levelup", {"request_id": payload.get("request_id"),
                                       "character_id": character_id, "target_level": target,
                                       "choices": choices, "expected_revision": expected}, edit)
