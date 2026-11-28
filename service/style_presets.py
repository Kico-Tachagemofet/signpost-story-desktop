"""Local, versioned writing presets; no model calls and no implicit migration.

The HTTP/Host owner supplies the application data directory.  Catalog snapshots
are internal records; only ``director_catalog`` summaries go to the director.
Previously frozen requests remain the responsibility of their original reader.
"""
from copy import deepcopy
import json
from pathlib import Path
import re
import uuid

from atomic_io import path_lock, read_bytes, write_bytes_atomic


PACK_SCHEMA = "style-presets-personal/1"
CATALOG_SCHEMA = "style-preset-catalog/1"
SELECTION_SCHEMA = "style-preset-selection/1"
PRESENTATION_SCHEMA = "actor-presentation/1"
EDITABLE_KINDS = ("style", "scene_technique")
DRAFT_FIELDS = ("name", "kind", "description", "when_to_use", "guide", "examples")
SCENE_NAMES = {
    "place_arrival": "首次到达",
    "place_revisit": "重访与在场更新",
    "anomaly_recognition": "异常辨认与认知变化",
    "investigation": "主动调查",
    "relationship_interaction": "关系与情感互动",
    "travel_transition": "旅行与过程过渡",
}


class StylePresetError(ValueError):
    def __init__(self, code, detail, *, current_version=None):
        super().__init__(detail)
        self.code = code
        self.detail = detail
        self.current_version = current_version


def compatibility_policy(legacy_mode):
    """Translate settings for NEW requests, without rewriting settings/history."""
    if legacy_mode not in (None, "default", "sultan", "modular", "unified_scene"):
        raise StylePresetError("STYLE_MODE_UNKNOWN", "无法解释此文风设置。")
    return {
        "mode": "unified_scene", "previous_setting": legacy_mode,
        "legacy_style_injection": False, "write_settings": False,
        "history": "use_original_frozen_request",
    }


def _draft(value):
    if not isinstance(value, dict):
        raise StylePresetError("INVALID_DRAFT", "预设草稿需要一个对象。")
    result = {}
    for field in DRAFT_FIELDS:
        item = value.get(field, "" if field != "kind" else "style")
        if not isinstance(item, str):
            raise StylePresetError("INVALID_DRAFT", f"{field} 必须是文本。")
        result[field] = item  # Writing text is not stripped or rewritten.
    if result["kind"] not in EDITABLE_KINDS:
        raise StylePresetError("READ_ONLY_KIND", "基础协议与适配块只读。")
    for field in ("name", "when_to_use", "guide"):
        if not result[field].strip():
            raise StylePresetError("INVALID_DRAFT", f"请填写 {field}。")
    return result


def _summary(entry):
    return {k: deepcopy(v) for k, v in entry.items() if k not in ("guide", "examples")}


def _section(text, heading):
    marker = "\n## " + heading + "\n"
    if marker not in text:
        return ""
    return text.split(marker, 1)[1].split("\n## ", 1)[0].strip()


def _empty_pack():
    return {"schema": PACK_SCHEMA, "revision": 0, "presets": {},
            "builtin_activation": {}, "requests": {}}


class StylePresetStore:
    def __init__(self, data_dir, prompts_dir=None, legacy_mode="modular"):
        self.path = Path(data_dir) / "style-presets" / "personal.pack.json"
        self.prompts_dir = (Path(prompts_dir) if prompts_dir is not None
                            else Path(__file__).parent / "prompts")
        self.compatibility = compatibility_policy(legacy_mode)

    def _pack(self):
        try:
            pack = json.loads(read_bytes(self.path).decode("utf-8"))
        except FileNotFoundError:
            return _empty_pack()
        except (ValueError, UnicodeError) as exc:
            raise StylePresetError("PRESET_PACK_INVALID", "个人预设包无法读取；原文件未改动。") from exc
        if (not isinstance(pack, dict) or pack.get("schema") != PACK_SCHEMA
                or type(pack.get("revision")) is not int
                or not all(isinstance(pack.get(k), dict)
                           for k in ("presets", "builtin_activation", "requests"))):
            raise StylePresetError("PRESET_PACK_INVALID", "个人预设包结构不受支持；原文件未改动。")
        return pack

    def _builtins(self):
        # Historical modular readers keep their original style-module assets.
        # Fresh registry requests use this separately versioned resource family.
        root = self.prompts_dir / "style-fidelity"
        try:
            manifest = json.loads((root / "routing_manifest.json").read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise StylePresetError("BUILTIN_SOURCE_MISSING", "场景化文风清单缺失或不可读。") from exc
        if manifest.get("schema") != "style-module-manifest/1":
            raise StylePresetError("BUILTIN_SOURCE_INVALID", "场景化文风清单格式不受支持。")
        version = str(manifest["version"])
        if manifest.get("assembly_policy") == "source-fidelity/1":
            for band in manifest["length_bands"].values():
                if (not isinstance(band.get("guidance"), str) or not band["guidance"].strip()
                        or "hanzi_approx" in band or "paragraphs_approx" in band):
                    raise StylePresetError("BUILTIN_SOURCE_INVALID", "恢复版篇幅说明需要原文指导。")

        def read_resource(file):
            path = (root / file).resolve()
            if not path.is_relative_to(root.resolve()):
                raise StylePresetError("BUILTIN_SOURCE_INVALID", "场景化清单引用不在编译素材目录。")
            try:
                return path.read_text(encoding="utf-8")
            except OSError as exc:
                raise StylePresetError("BUILTIN_SOURCE_MISSING", f"文风运行素材缺失：{file}") from exc

        def load(preset_id, name, kind, file, description, *, copyable=False,
                 examples_file=None, **extra):
            text = read_resource(file)
            examples = read_resource(examples_file) if examples_file else ""
            # Method paragraphs and their examples remain separate full fields.
            return {
                "id": preset_id, "version": version, "name": name, "kind": kind,
                "origin": "builtin", "derived_from": None,
                "description": description, "when_to_use": _section(text, "何时使用"),
                "guide": text, "examples": examples, "read_only": True,
                "copyable": copyable, "latest_version": version,
                "enabled_version": version if kind in EDITABLE_KINDS else None,
                "source": "service/prompts/style-fidelity/" + file,
                **({"examples_source": "service/prompts/style-fidelity/" + examples_file}
                   if examples_file else {}),
                **extra,
            }

        entries = []
        for block in manifest["scene_blocks"]:
            block_id = block["id"]
            entries.append(load(
                block_id, SCENE_NAMES.get(block_id, block_id), "scene_technique", block["file"],
                "由导演按本轮场景选择；不会每拍全部装入。", copyable=True,
                exclusive_group=block.get("exclusive_group"),
            ))
        for block in manifest.get("technique_blocks", []):
            entries.append(load(
                block["id"], block["name"], "scene_technique", block["file"],
                block["description"], copyable=True, examples_file=block["examples_file"],
                when_to_use=block["when_to_use"], source_unit=block["source_unit"],
            ))
        entries.extend([
            load("system.actor_base", "演员常驻表达基底", "base", manifest["base_file"],
                 "统一表达基底；人物决定权、机械事实与输出协议仍由核心合同负责。"),
            load("system.director_routing", "导演场景路由说明", "routing_policy",
                 manifest["director_prompt_file"], "只读路由说明，不是可选文风。"),
            load("system.output_contract", "表达输出合同（源文档）", "protocol", "output_contract.md",
                 "只读合同源文档；旧模式兼容段落由统一新请求策略替代，不作为演员正文指导整段注入。"),
        ])
        for adapter in manifest["model_adapters"]:
            entries.append(load(
                "system." + adapter["id"], adapter["id"], "adapter", adapter["file"],
                "程序按实际模型和用途选择，导演与编辑器不能关闭输出协议。",
                purposes=adapter["purposes"], model_family=adapter["model_family"],
            ))
        return entries, manifest

    def _entries(self, pack):
        entries, manifest = self._builtins()
        for entry in entries:
            if entry["kind"] in EDITABLE_KINDS:
                enabled = pack["builtin_activation"].get(entry["id"], entry["version"])
                # Builtin activation is an on/off preference, not an installation
                # version gate. Old requests already carry their full snapshot.
                entry["enabled_version"] = None if enabled is None else entry["version"]
        for preset_id, saved in pack["presets"].items():
            if not isinstance(saved, dict) or not isinstance(saved.get("versions"), list) or not saved["versions"]:
                raise StylePresetError("PRESET_PACK_INVALID", "个人预设缺少版本记录。")
            latest = saved["versions"][-1]
            entries.append(self._personal_entry(preset_id, saved, latest))
        return entries, manifest

    @staticmethod
    def _personal_entry(preset_id, saved, version):
        return {
            **deepcopy(version), "id": preset_id, "origin": "personal",
            "derived_from": deepcopy(saved.get("derived_from")), "read_only": False,
            "copyable": True, "latest_version": saved["versions"][-1]["version"],
            "enabled_version": saved.get("enabled_version"),
            "exclusive_group": saved.get("exclusive_group"),
        }

    def _get(self, pack, preset_id, version=None):
        builtins, _ = self._builtins()
        builtin = next((x for x in builtins if x["id"] == preset_id), None)
        if builtin is not None:
            if version is not None and str(version) != builtin["version"]:
                raise StylePresetError("VERSION_NOT_FOUND", "此内置版本不在当前安装素材中；旧请求使用原冻结快照。")
            enabled = pack["builtin_activation"].get(preset_id, builtin["enabled_version"])
            builtin["enabled_version"] = None if enabled is None else builtin["enabled_version"]
            return builtin
        saved = pack["presets"].get(preset_id)
        if saved is None:
            raise StylePresetError("PRESET_NOT_FOUND", "没有这份文风预设。")
        versions = saved["versions"]
        found = versions[-1] if version is None else next((v for v in versions if v["version"] == str(version)), None)
        if found is None:
            raise StylePresetError("VERSION_NOT_FOUND", "没有这个个人版本。")
        result = self._personal_entry(preset_id, saved, found)
        result["versions"] = [v["version"] for v in versions]
        return result

    def list_presets(self):
        pack = self._pack()
        entries, manifest = self._entries(pack)
        return {"schema": CATALOG_SCHEMA, "revision": pack["revision"],
                "entries": [_summary(x) for x in entries],
                "compatibility": deepcopy(self.compatibility),
                "selection": {**deepcopy(manifest["selection"]), "max_blocks": 2}}

    def get_preset(self, preset_id, version=None):
        return self._get(self._pack(), preset_id, version)

    def _write(self, operation, payload, edit):
        rid = payload.get("request_id") if isinstance(payload, dict) else None
        if not isinstance(rid, str) or not rid.strip():
            raise StylePresetError("REQUEST_ID_REQUIRED", "显式保存／启用需要 request_id。")
        with path_lock(self.path):
            pack = self._pack()
            previous = pack["requests"].get(rid)
            if previous is not None:
                if previous["operation"] != operation or previous["payload"] != payload:
                    raise StylePresetError("REQUEST_ID_CONFLICT", "此 request_id 已用于其他操作，请先查询原结果。")
                return deepcopy(previous["result"])
            result = edit(pack)
            pack["revision"] += 1
            result = {"request_id": rid, "revision": pack["revision"], **result}
            pack["requests"][rid] = {"operation": operation, "payload": deepcopy(payload), "result": deepcopy(result)}
            frozen = (json.dumps(pack, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
            self.path.parent.mkdir(parents=True, exist_ok=True)
            write_bytes_atomic(self.path, frozen, backup=True)
            return result

    def save(self, payload):
        draft = _draft(payload.get("draft") if isinstance(payload, dict) else None)

        def edit(pack):
            preset_id, copy_from = payload.get("preset_id"), payload.get("copy_from")
            expected = payload.get("expected_version")
            if preset_id is None:
                if expected is not None:
                    raise StylePresetError("VERSION_CONFLICT", "新预设的 expected_version 应为空。")
                source = None
                if copy_from is not None:
                    if not isinstance(copy_from, dict) or not copy_from.get("version"):
                        raise StylePresetError("INVALID_COPY_SOURCE", "复制需要明确原件 ID 与版本。")
                    source = self._get(pack, copy_from.get("id"), copy_from["version"])
                    if not source["copyable"]:
                        raise StylePresetError("READ_ONLY_KIND", "基础协议／适配块只读，不能作为可编辑文风复制。")
                    if source["kind"] != draft["kind"]:
                        raise StylePresetError("INVALID_DRAFT", "复制保留原件类别。")
                preset_id = "user." + uuid.uuid4().hex
                saved = {"derived_from": ({"id": source["id"], "version": source["version"]} if source else None),
                         "versions": [], "enabled_version": None,
                         "exclusive_group": source.get("exclusive_group") if source else None}
                pack["presets"][preset_id] = saved
            else:
                if preset_id not in pack["presets"]:
                    raise StylePresetError("READ_ONLY_PRESET", "内置原件不能覆盖；请先复制为个人版本。")
                saved = pack["presets"][preset_id]
                latest = saved["versions"][-1]
                if str(expected) != latest["version"]:
                    raise StylePresetError("VERSION_CONFLICT", "个人预设已更新，请保留草稿并重新读取。", current_version=latest["version"])
                if copy_from is not None or draft["kind"] != latest["kind"]:
                    raise StylePresetError("INVALID_DRAFT", "编辑版本保留原件关联与类别；更换类别请新建。")
            version = str(len(saved["versions"]) + 1)
            saved["versions"].append({"version": version, **deepcopy(draft)})
            entry = self._personal_entry(preset_id, saved, saved["versions"][-1])
            return {"preset_id": preset_id, "version": version, "latest_version": version,
                    "enabled_version": saved["enabled_version"], "preset": entry}
        return self._write("save", payload, edit)

    def activate(self, payload):
        def edit(pack):
            if type(payload.get("enabled")) is not bool or payload.get("version") is None:
                raise StylePresetError("INVALID_ACTIVATION", "启用／停用需要明确版本和布尔 enabled。")
            entry = self._get(pack, payload.get("preset_id"), payload["version"])
            if entry["kind"] not in EDITABLE_KINDS:
                raise StylePresetError("READ_ONLY_KIND", "基础协议与模型适配由程序管理。")
            enabled = payload["enabled"]
            if not enabled and entry["enabled_version"] != entry["version"]:
                raise StylePresetError("VERSION_CONFLICT", "启用版本已经改变，请重新读取后停用。", current_version=entry["enabled_version"])
            target = entry["version"] if enabled else None
            if entry["origin"] == "builtin":
                pack["builtin_activation"][entry["id"]] = target
            else:
                pack["presets"][entry["id"]]["enabled_version"] = target
            return {"preset_id": entry["id"], "version": entry["version"], "enabled_version": target}
        return self._write("activation", payload, edit)

    def freeze_catalog(self):
        pack = self._pack()
        entries, manifest = self._entries(pack)
        eligible = []
        for entry in entries:
            if entry["kind"] not in EDITABLE_KINDS or entry["enabled_version"] is None:
                continue
            # A newly saved draft does not replace an enabled older version.
            eligible.append(deepcopy(entry) if entry["origin"] == "builtin"
                            else self._get(pack, entry["id"], entry["enabled_version"]))
        return {
            "schema": CATALOG_SCHEMA, "revision": pack["revision"], "entries": eligible,
            "bases": [deepcopy(e) for e in entries if e["kind"] == "base"],
            "adapters": [deepcopy(e) for e in entries if e["kind"] == "adapter"],
            "routing": next(deepcopy(e) for e in entries if e["kind"] == "routing_policy"),
            "selection": {**deepcopy(manifest["selection"]), "max_blocks": 2},
            "scales": deepcopy(manifest["scales"]), "length_bands": deepcopy(manifest["length_bands"]),
            "assembly_policy": manifest.get("assembly_policy", "legacy-numeric/1"),
            "model_matching": deepcopy(manifest["model_matching"]),
            "compatibility": deepcopy(self.compatibility),
        }

    def preview(self, payload):
        if not isinstance(payload, dict) or not isinstance(payload.get("selected", []), list):
            raise StylePresetError("INVALID_PREVIEW", "预览需要有序的所选版本列表。")
        catalog = self.freeze_catalog()
        pack = self._pack()
        selected = []
        for ref in payload.get("selected", []):
            if not isinstance(ref, dict) or ref.get("version") is None:
                raise StylePresetError("INVALID_PREVIEW", "预览选块需要明确 ID 与版本。")
            entry = self._get(pack, ref.get("id"), ref["version"])
            if entry["kind"] not in EDITABLE_KINDS:
                raise StylePresetError("INVALID_PREVIEW", "只读协议不作为选块。")
            selected.append(entry)
        if payload.get("draft") is not None:
            draft_source = payload.get("draft_source")
            group = None
            if draft_source is not None:
                if not isinstance(draft_source, dict) or draft_source.get("version") is None:
                    raise StylePresetError("INVALID_PREVIEW", "草稿来源需要明确 ID 与版本。")
                source = self._get(pack, draft_source.get("id"), draft_source["version"])
                group = source.get("exclusive_group")
            selected.append({**_draft(payload["draft"]), "id": "preview.draft", "version": "unsaved",
                             "origin": "preview", "source": None, "exclusive_group": group})
        catalog["entries"] = deepcopy(selected)  # Preview may inspect disabled/older versions; never activates them.
        presentation = payload.get("presentation")
        if presentation is None:
            presentation = {"schema": PRESENTATION_SCHEMA, "blocks": [x["id"] for x in selected],
                            "scale": "scene", "length": "standard", "narrative_stop": "示意：写到本轮实际决定点。"}
        elif not isinstance(presentation, dict) or presentation.get("blocks") != [x["id"] for x in selected]:
            raise StylePresetError("INVALID_PREVIEW", "预览 presentation.blocks 应与所选版本顺序相同。")
        frozen = freeze_selection(presentation, catalog)
        sections, audit = _actor_sections(frozen, payload.get("model", ""), "beat")
        return {"illustrative": True, "sections": sections, "selection": audit,
                "director_summary": director_catalog(catalog),
                "notes": ["纯本地示意，不调用模型、不保存、不启用。",
                          "此处展示表达部分；真实请求还由宿主装配核心合同、人物与事实输入。",
                          "旧默认／苏丹整包不会出现在新请求装配中。"]}


def director_catalog(catalog):
    return [{k: deepcopy(e.get(k)) for k in ("id", "version", "name", "kind", "description", "when_to_use", "exclusive_group")}
            for e in catalog["entries"]]


def director_parts(catalog, model, purpose="director"):
    """Existing routing method plus the request's actual summary-only menu."""
    if purpose not in ("director", "director_light") or not isinstance(model, str):
        raise StylePresetError("SELECTION_INVALID", "导演装配需要实际用途与模型名。")
    summaries = director_catalog(catalog)
    parts = [catalog["routing"]["guide"],
             "本次冻结的可选表达目录如下。上文内置表是场景示例；可选 ID 以本目录为准。"
             "按场景选择零至两个 ID；空选择合法。沿用有效指导时保留原选择。\n"
             + json.dumps(summaries, ensure_ascii=False, indent=2)]
    matching = catalog["model_matching"]
    matched = re.search(matching["model_name_regex"], model, re.I if matching.get("case_insensitive") else 0) is not None
    adapters = []
    if matched:
        for entry in catalog["adapters"]:
            if entry.get("model_family") == "gpt" and purpose in entry.get("purposes", []):
                parts.append(entry["guide"])
                adapters.append(entry["id"])
    return parts, {"mode": "unified_scene", "catalog_revision": catalog["revision"],
                   "purpose": purpose, "model": model, "model_match": matched, "adapter_ids": adapters}


def validate_presentation(value, catalog):
    fields = {"schema", "blocks", "scale", "length", "narrative_stop"}
    if not isinstance(value, dict) or set(value) != fields or value.get("schema") != PRESENTATION_SCHEMA:
        raise StylePresetError("PRESENTATION_INVALID", "presentation 需要现有 actor-presentation/1 字段。")
    blocks = value["blocks"]
    available = {x["id"]: x for x in catalog["entries"]}
    if (not isinstance(blocks, list) or len(blocks) > 2 or not all(isinstance(x, str) for x in blocks)
            or len(set(blocks)) != len(blocks) or any(x not in available for x in blocks)):
        raise StylePresetError("PRESENTATION_INVALID", "请从请求冻结目录选择零至两个不同块。")
    groups = [available[x].get("exclusive_group") for x in blocks if available[x].get("exclusive_group")]
    if len(groups) != len(set(groups)):
        raise StylePresetError("PRESENTATION_INVALID", "所选场景块互斥。")
    if (not isinstance(value["scale"], str) or not isinstance(value["length"], str)
            or value["scale"] not in catalog["scales"] or value["length"] not in catalog["length_bands"]):
        raise StylePresetError("PRESENTATION_INVALID", "规模或篇幅不在当前目录。")
    if not isinstance(value["narrative_stop"], str) or not value["narrative_stop"].strip():
        raise StylePresetError("PRESENTATION_INVALID", "请给出演绎停点。")
    return deepcopy(value)


def freeze_selection(presentation, catalog):
    presentation = None if presentation is None else validate_presentation(presentation, catalog)
    entries = {x["id"]: x for x in catalog["entries"]}
    return {"schema": SELECTION_SCHEMA, "catalog_revision": catalog["revision"],
            "presentation": presentation,
            "selected": [deepcopy(entries[x]) for x in (presentation["blocks"] if presentation else [])],
            "bases": deepcopy(catalog["bases"]), "adapters": deepcopy(catalog["adapters"]),
            "model_matching": deepcopy(catalog["model_matching"]),
            "scales": deepcopy(catalog["scales"]), "length_bands": deepcopy(catalog["length_bands"]),
            "assembly_policy": catalog.get("assembly_policy", "legacy-numeric/1")}


def _actor_sections(frozen, model, purpose):
    if frozen.get("schema") != SELECTION_SCHEMA:
        raise StylePresetError("SELECTION_INVALID", "需要原请求冻结的文风选择。")
    if purpose not in ("beat", "runtime") or not isinstance(model, str):
        raise StylePresetError("SELECTION_INVALID", "演员装配需要实际用途与模型名。")
    sections = []

    def add(entry):
        sections.append({"id": entry["id"], "version": entry["version"], "kind": entry["kind"],
                         "title": entry["name"], "text": entry["guide"], "source": entry.get("source")})
        if entry.get("examples"):
            sections.append({"id": entry["id"] + ".examples", "version": entry["version"], "kind": "examples",
                             "title": entry["name"] + " · 示例", "text": entry["examples"],
                             "source": entry.get("examples_source", entry.get("source"))})
    for entry in frozen["bases"]:
        add(entry)
    matching = frozen["model_matching"]
    flags = re.I if matching.get("case_insensitive") else 0
    matched = re.search(matching["model_name_regex"], model, flags) is not None
    adapter_ids = []
    if matched:
        for entry in frozen["adapters"]:
            if entry.get("model_family") == "gpt" and "beat" in entry.get("purposes", []):
                add(entry)
                adapter_ids.append(entry["id"])
    for entry in frozen["selected"]:
        add(entry)
    presentation = frozen["presentation"]
    if presentation is not None:
        band = frozen["length_bands"][presentation["length"]]
        text = "本轮规模：" + frozen["scales"][presentation["scale"]] + "。\n"
        if frozen.get("assembly_policy") == "source-fidelity/1":
            text += band["guidance"] + "\n"
        else:
            # Older frozen selections retain the wording they actually saved.
            text += ("篇幅倾向：" + presentation["length"] + "；汉字约 " + str(band["hanzi_approx"])
                     + "、段落约 " + str(band["paragraphs_approx"]) + "，是软提示，完成焦点即可停。\n")
        text += "叙事停点：" + presentation["narrative_stop"]
        sections.append({"id": "presentation", "version": PRESENTATION_SCHEMA, "kind": "routing",
                         "title": "本轮表达安排", "text": text, "source": None})
    audit = {"mode": "unified_scene", "catalog_revision": frozen["catalog_revision"],
             "assembly_policy": frozen.get("assembly_policy", "legacy-numeric/1"),
             "presentation": deepcopy(presentation), "model": model, "purpose": purpose,
             "model_match": matched, "adapter_ids": adapter_ids,
             "selected": [{"id": x["id"], "version": x["version"]} for x in frozen["selected"]]}
    return sections, audit


def actor_parts(frozen_selection, model, purpose="beat"):
    """Expression parts only; no latest lookup, core replacement, or model call."""
    sections, audit = _actor_sections(frozen_selection, model, purpose)
    return [s["text"] for s in sections], audit
