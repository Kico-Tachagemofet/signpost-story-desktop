#!/usr/bin/env python3
"""MA/1 independent checks, private author report, and explicit pack export.

This module imports only the author tools.  It never mounts a pack, runs the
legacy validator, calls a model, or turns an author-supplied fact into game state.
All generated reports, including case previews containing source text, stay in
the explicitly selected author project.
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import re
from urllib.parse import quote

import module_author_source as source
import module_author_materials as materials
import module_author_v2 as v2


PACK_FILES = ("manifest", "map", "encounters", "statblocks", "worldbook")
ASSET_KINDS = ("map", "npc", "unique-monster")
LAYERS = (
    ("source_ingested", "原件摄入"),
    ("materials_candidate", "整本材料候选"),
    ("source_review", "原文与内容复核"),
    ("visibility_adoption", "知情切分采用"),
    ("independent_checks", "独立结构与视角检查"),
    ("pack_structure", "基础包结构验证"),
    ("runtime_reading", "演员／导演实际读材"),
    ("human_acceptance", "真人验收"),
)
WORKFLOW = "docs/module-authoring/new-module-workflow.md"
STATUS_LABELS = {
    "complete": "已完成所列范围", "passed": "所列检查通过", "pending": "待完成",
    "partial": "部分完成", "not_connected": "尚未接入游戏", "connected": "已接入，见实际证据",
    "adopted": "已采用，见记录", "not_applicable": "本范围不适用", "pending_evidence": "待补责任人与证据",
    "incomplete": "原页记录尚缺", "in_progress": "整理中", "pending_chapter_production": "待逐章制作",
    "candidate_for_review": "材料候选，待独立复核", "candidate_for_declared_scope": "所列范围候选已通过自动检查",
    "not_run": "尚未运行检查", "pending_recheck": "材料已变，待复查",
    "passed_for_declared_scope": "所列独立分母与用例通过", "failed": "检查失败，见具体项",
    "pending_repackage": "材料已变，待更新包候选", "pending_mapping": "待补有据映射",
    "candidate_not_validated": "已写候选，待独立结构验证", "represented": "已对应语义材料",
    "reference_only": "仅作参考", "unresolved": "尚未解决", "raw_only": "仅保原始页，待语义整理",
    "source_range_gap": "来源范围尚缺", "unmatched": "尚无对应材料", "unknown_units": "对应单元不存在",
    "not_selected": "本次未选", "asset_saved": "图像已保存，待内容复核", "asset_pending": "图像待提取或身份待核",
    "asset_file_missing": "图像文件缺失", "invalid_disposition": "处置状态需修订", "checked": "本类用例已核",
    "uncovered": "本类尚未覆盖", "not_established": "本批未确立适用或检查范围",
    "not_applicable_declared": "已附不适用声明，见原件依据", "automatic": "声明有自动入口，执行证据另核",
    "manual": "人工处理", "unsupported": "当前不支持", "existing": "已有产生入口，实际结果另核",
    "none": "尚无产生路径", "exported": "已保存，待制作／接入",
    "not_registered": "尚无登记草稿", "drafts_unassembled": "草稿已有，待装配",
    "assembled": "已装配，后续证据分层查看", "drafts_changed": "草稿变动，待重装配",
    "assembly_failed": "本次装配失败；上一版另列",
    "handled": "已处理", "open": "未解决", "reference": "仅参考",
    "error": "输入错误", "missing_prerequisite": "前置缺失",
}


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _issue(code, path, detail, **extra):
    return {"code": code, "path": str(path), "detail": detail, **extra}


def _read_json(path, default=None):
    path = Path(path)
    if not path.exists():
        return default
    duplicates = []

    def pairs(rows):
        result = {}
        for key, value in rows:
            if key in result:
                duplicates.append(key)
            result[key] = value
        return result

    try:
        result = json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=pairs)
    except (OSError, ValueError) as exc:
        raise source.AuthoringError(f"无法读取 JSON {path}: {exc}") from exc
    if duplicates:
        raise source.AuthoringError(f"JSON 有重复字段，先保留并修订原文件 {path}: {duplicates}")
    return result


def _record(project, relative, default=None):
    return _read_json(source.project_path(project, relative), default)


def _rows(document, key):
    value = document.get(key, []) if isinstance(document, dict) else []
    return value if isinstance(value, list) else []


def _strings(value):
    return isinstance(value, list) and all(isinstance(x, str) and x.strip() for x in value)


def _is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _input_state(project, meta):
    """Record what was checked, without a content fingerprint or a runtime lock."""
    records = {}
    for relative in ("records/source-blocks.json", "records/materials.json", "records/units.json",
                     "records/assets.json", "review/structure.json"):
        path = source.project_path(project, relative)
        if path.exists():
            stat = path.stat()
            records[relative] = {"modified_ns": stat.st_mtime_ns, "size": stat.st_size}
    return {"module_id": meta["module_id"], "asset_options": meta.get("asset_options", {}),
            "records": records}


def _current(project, meta, result):
    return bool(result) and result.get("inputs") == _input_state(project, meta)


def _ref_span(ref, blocks):
    block = blocks.get(ref.get("block_id"))
    if block is None:
        raise source.AuthoringError(f"不存在的来源块: {ref.get('block_id')}")
    return (ref["block_id"], ref.get("start", 0), ref.get("end", len(block["text"])))


def _checked_refs(project, value, path, blocks, errors):
    if not isinstance(value, list) or not value:
        errors.append(_issue("source_refs_required", path, "填写直接指向原件的非空来源范围。"))
        return []
    valid = []
    for index, ref in enumerate(value):
        try:
            if not isinstance(ref, dict):
                raise source.AuthoringError("来源引用须为对象")
            source.resolve_ref(project, ref)
            valid.append(_ref_span(ref, blocks))
        except (ValueError, KeyError, TypeError, OSError) as exc:
            errors.append(_issue("invalid_source_ref", f"{path}[{index}]", str(exc)))
    return valid


def _unit_spans(unit_ids, units, blocks):
    spans = []
    for unit_id in unit_ids:
        for ref in units.get(unit_id, {}).get("refs", []):
            try:
                spans.append(_ref_span(ref, blocks))
            except (ValueError, KeyError, TypeError):
                # validate_materials reports malformed producer references separately.
                pass
    return spans


def _covers(expected, actual):
    block_id, start, end = expected
    if end == start:
        return any(b == block_id and s <= start <= e for b, s, e in actual)
    cursor = start
    for left, right in sorted((s, e) for b, s, e in actual if b == block_id):
        if right <= cursor:
            continue
        if left > cursor:
            break
        cursor = right
        if cursor >= end:
            return True
    return False


def _overlaps(left, right):
    return any(a == b and max(s, x) < min(e, y)
               for a, s, e in left for b, x, y in right)


def _raw_audit(meta, blocks):
    result = {"sources": [], "missing_pages": [], "quality_review": [], "ok": True}
    for item in meta.get("sources", []):
        declared = item.get("page_count")
        pages = {row.get("page") for row in blocks.values() if row.get("source_id") == item.get("id")}
        expected = set(range(1, declared + 1)) if _is_int(declared) and declared > 0 else set()
        missing = sorted(expected - pages)
        extra = sorted((page for page in pages if page not in expected), key=str)
        valid = bool(expected) and not missing and not extra
        result["ok"] = result["ok"] and valid
        result["sources"].append({"source_id": item.get("id"), "declared_pages": declared,
                                  "recorded_pages": len(pages), "missing_pages": missing,
                                  "unexpected_pages": extra, "ok": valid})
        result["missing_pages"].extend({"source_id": item.get("id"), "page": p} for p in missing)
    if not result["sources"]:
        result["ok"] = False
    for block_id, row in blocks.items():
        quality = row.get("quality", {})
        if quality.get("status") == "needs_review" or quality.get("flags"):
            result["quality_review"].append({"block_id": block_id, "quality": quality})
    return result


def _outline_audit(meta, inventory, blocks):
    matches, missing = [], []
    for item in meta.get("sources", []):
        for entry in item.get("outline", []):
            normalized = " ".join(str(entry.get("title", "")).split()).casefold()
            found = []
            for row in inventory:
                if " ".join(str(row.get("label", "")).split()).casefold() != normalized:
                    continue
                if any(blocks.get(ref.get("block_id"), {}).get("source_id") == item.get("id")
                       and blocks.get(ref.get("block_id"), {}).get("page") == entry.get("page")
                       for ref in (row.get("source_refs") or []) if isinstance(ref, dict)):
                    found.append(row["id"])
            record = {"source_id": item.get("id"), **entry, "inventory_ids": found}
            (matches if found else missing).append(record)
    return {"available": len(matches) + len(missing), "matched": len(matches),
            "missing": missing, "matches": matches,
            "scope": "只核原件内嵌目录的标题及物理页；印刷目录与内容语义由独立盘点确认。"}


def _case_ids(items):
    found = set()
    for item in items:
        if isinstance(item, str):
            found.add(item)
        elif isinstance(item, dict):
            members = item.get("unit_ids", [])
            if not members and isinstance(item.get("id"), str):
                found.add(item["id"])
            found.update(x for x in members if isinstance(x, str))
    return found


def _run_case(project, case, index, units, blocks):
    errors, assertions = [], []
    base = f"cases[{index}]"
    spans = _checked_refs(project, case.get("source_refs"), base + ".source_refs", blocks, errors)
    for key in ("entity_ids", "unit_ids", "expect_contains", "expect_absent"):
        if not _strings(case.get(key, [])):
            errors.append(_issue("case_list", base + "." + key, "填写非空字符串数组；无项时用 []。"))
    for key in ("expected_units", "expected_missing"):
        if key in case and not _strings(case[key]):
            errors.append(_issue("case_list", base + "." + key, "填写精确 ID 数组。"))
    real_assertion = any(bool(case.get(key)) for key in
                         ("expect_contains", "expect_absent", "expected_units", "expected_missing"))
    if not real_assertion:
        errors.append(_issue("case_empty", base, "至少填写一个原件支持的实际文字或 ID 断言。"))
    if not case.get("entity_ids") and not case.get("unit_ids"):
        errors.append(_issue("case_request_empty", base, "用例须明确选择实体或正文单元。"))
    view = case.get("view")
    if view not in ("public", "gm", "character"):
        errors.append(_issue("case_view", base + ".view", "视角须为 public、gm 或 character。"))
    if view == "character" and not str(case.get("character_id", "")).strip():
        errors.append(_issue("case_character", base + ".character_id", "个人视角填写精确角色 ID。"))
    budget = case.get("max_chars", 60000)
    if not _is_int(budget) or budget < 1:
        errors.append(_issue("case_budget", base + ".max_chars", "预算须为正整数。"))
    facts = case.get("facts", {"shared": [], "by_character": {}})
    if not isinstance(facts, dict) or not _strings(facts.get("shared", [])):
        errors.append(_issue("case_facts", base + ".facts", "facts 使用 shared 与 by_character。"))
    elif not isinstance(facts.get("by_character", {}), dict) or any(
        not _strings(value) for value in facts.get("by_character", {}).values()
    ):
        errors.append(_issue("case_facts", base + ".facts.by_character", "每名角色对应精确 fact ID 数组。"))
    output = {"id": case.get("id"), "view": view, "errors": errors,
              "assertions": assertions, "ok": False, "source_spans": spans}
    if errors:
        return output
    original = "\n".join(source.resolve_ref(project, ref) for ref in case["source_refs"])
    for mode in ("expect_contains", "expect_absent"):
        for text in case.get(mode, []):
            if text not in original:
                errors.append(_issue("assertion_not_in_source", base + "." + mode,
                                     "断言文字未在该例的原件范围内定位；补正确范围或回原页核校订。", text=text))
    try:
        actual = materials.preview(project, entity_ids=case.get("entity_ids", []),
                                   unit_ids=case.get("unit_ids", []), view=view,
                                   character_id=case.get("character_id"), facts=facts,
                                   max_chars=budget)
    except (ValueError, KeyError, TypeError, OSError) as exc:
        errors.append(_issue("preview_failed", base, str(exc)))
        return output
    output["preview"] = actual
    output["selected_unit_ids"] = actual.get("coverage", {}).get("selected_unit_ids", [])
    # Do not put unit labels, withheld prose, or diagnostics in the text-under-test.
    text = "\n".join(row.get("text", "") for row in actual.get("units", []))
    hidden = []
    for row in actual.get("units", []) + actual.get("excluded", []):
        original_unit = units.get(row.get("id"), {}).get("text", "")
        hidden.extend((row["id"], original_unit[part["start"]:part["end"]]) for part in row.get("withheld", []))
    budget_missing = any(row.get("reason") == "budget" for row in actual.get("missing", []))
    output["budget_missing"] = budget_missing
    for mode, present in (("expect_contains", True), ("expect_absent", False)):
        for expected in case.get(mode, []):
            hidden_ids = [unit_id for unit_id, part in hidden if expected in part]
            hidden_basis = mode == "expect_absent" and bool(hidden_ids)
            matching_ids = ([row["id"] for row in actual.get("units", []) if expected in row.get("text", "")]
                            if present else hidden_ids)
            assertions.append({"kind": mode, "expected": expected,
                               "ok": (expected in text) is present, "withheld_from_selected": hidden_basis,
                               "matching_unit_ids": matching_ids})
            if mode == "expect_absent" and not hidden_basis and not budget_missing:
                errors.append(_issue("negative_has_no_withheld_basis", base + ".expect_absent",
                                     "反例短句没有对应本次请求中实际被扣留的范围；选择含该秘密的真实单元。", text=expected))
    if "expected_units" in case:
        actual_ids = {row["id"] for row in actual.get("units", [])}
        assertions.append({"kind": "expected_units", "expected": sorted(set(case["expected_units"])),
                           "actual": sorted(actual_ids), "ok": actual_ids == set(case["expected_units"])})
    if "expected_missing" in case:
        actual_ids = _case_ids(actual.get("missing", []))
        assertions.append({"kind": "expected_missing", "expected": sorted(set(case["expected_missing"])),
                           "actual": sorted(actual_ids), "ok": actual_ids == set(case["expected_missing"])})
    produced_spans = _unit_spans([row["id"] for row in actual.get("units", [])], units, blocks)
    requested_spans = _unit_spans(case.get("unit_ids", []), units, blocks)
    if spans and produced_spans and not _overlaps(spans, produced_spans):
        errors.append(_issue("case_source_mismatch", base,
                             "实际预览单元与本例原件范围没有交集。"))
    elif spans and requested_spans and not _overlaps(spans, requested_spans):
        errors.append(_issue("case_source_mismatch", base, "请求单元与本例原件范围没有交集。"))
    output["ok"] = not errors and bool(assertions) and all(row["ok"] for row in assertions)
    return output


def _case_coverage(project, expectations, cases, units, blocks, data):
    """Inspect applicable cases; optional categories remain uncovered, not invented."""
    errors, pending, declarations = [], [], {}
    applicability = expectations.get("applicability", {})
    if not isinstance(applicability, dict):
        errors.append(_issue("applicability_type", "applicability", "适用说明须为对象。"))
        applicability = {}
    for key, row in applicability.items():
        if key not in ("public_content", "secret_content", "personal_content", "budget", "cross_chapter"):
            errors.append(_issue("applicability_key", f"applicability.{key}", "未知的适用类型。"))
            continue
        if not isinstance(row, dict) or row.get("status") not in ("applicable", "not_applicable"):
            errors.append(_issue("applicability_status", f"applicability.{key}", "填写适用或不适用及原件依据。"))
            continue
        _checked_refs(project, row.get("source_refs"), f"applicability.{key}.source_refs", blocks, errors)
        if not isinstance(row.get("note"), str) or not row["note"].strip():
            errors.append(_issue("applicability_note", f"applicability.{key}", "说明本书为何适用或不适用。"))
        declarations[key] = row
    public_units, secret_units, personal_units = set(), set(), set()
    for profile in data.get("visibility", []):
        unit_id = profile.get("unit_id")
        if unit_id not in units or units[unit_id].get("kind") == "raw":
            continue
        segments = profile.get("segments", [])
        size = len(units[unit_id].get("text", ""))
        covered = sum(seg.get("end", 0) - seg.get("start", 0) for seg in segments)
        if profile.get("default") == "public" and covered < size:
            public_units.add(unit_id)
        if profile.get("default") == "gm" and covered < size:
            secret_units.add(unit_id)
        for seg in segments:
            if seg.get("audience") == "public" and not seg.get("gate_fact"):
                public_units.add(unit_id)
            if seg.get("audience") in ("gm", "character") or seg.get("gate_fact"):
                secret_units.add(unit_id)
            if seg.get("audience") == "character":
                personal_units.add(unit_id)
    succeeded = [row for row in cases if row.get("ok")]
    by_id = {case.get("id"): case for case in expectations.get("cases", []) if isinstance(case, dict)}
    positive = [row["id"] for row in succeeded if row.get("view") == "public" and any(
        a["kind"] == "expect_contains" and a["ok"] for a in row["assertions"])]
    negative = [row["id"] for row in succeeded if row.get("view") in ("public", "character") and any(
        a["kind"] == "expect_absent" and a["ok"] and a.get("withheld_from_selected")
        for a in row["assertions"])]
    personal = [row["id"] for row in succeeded if row.get("view") == "character" and any(
        personal_units.intersection(assertion.get("matching_unit_ids", [])) for assertion in row["assertions"])]
    budget = [row["id"] for row in succeeded if "max_chars" in by_id.get(row["id"], {})
              and by_id[row["id"]].get("expected_missing") and row.get("budget_missing")]
    unit_chapters = {}
    for chapter in _rows(data, "chapters"):
        path = chapter.get("path")
        if path and Path(path).is_file():
            draft = _read_json(path, {})
            for unit in _rows(draft, "units"):
                unit_chapters[unit.get("id")] = chapter.get("chapter_id")
    cross = [row["id"] for row in succeeded if len({unit_chapters[unit_id]
             for unit_id in row.get("selected_unit_ids", []) if unit_id in unit_chapters}) > 1]
    observed = {"public_content": bool(public_units), "secret_content": bool(secret_units),
                "personal_content": bool(personal_units), "budget": False, "cross_chapter": False}
    examples = {"public_content": positive, "secret_content": negative,
                "personal_content": personal, "budget": budget, "cross_chapter": cross}
    result = {}
    for key, ids in examples.items():
        declaration = declarations.get(key, {})
        applicable = observed[key] or declaration.get("status") == "applicable"
        if observed[key] and declaration.get("status") == "not_applicable":
            errors.append(_issue("applicability_conflict", f"applicability.{key}",
                                 "候选材料中实际存在该类内容，先核原件并修订范围。"))
        status = "checked" if ids else ("uncovered" if applicable else "not_established")
        if declaration.get("status") == "not_applicable" and not observed[key]:
            status = "not_applicable_declared"
        if applicable and not ids:
            # Public/secret checks are essential when those contents actually exist.
            # Other categories become required only when this batch declares them.
            if key in ("public_content", "secret_content") or declaration.get("status") == "applicable":
                pending.append(_issue("applicable_cases_missing", f"cases.{key}",
                                      "补原件支持的本类实际预览用例。"))
        result[key] = {"status": status, "case_ids": ids, "observed_in_materials": observed[key],
                       "declaration": declaration or None}
    if not positive and "public_content" not in declarations:
        pending.append(_issue("public_positive_missing", "cases", "补公开材料应见的原文正例，或附本批不适用的原件依据。"))
    return result, errors, pending


def _check_v1(project, expectations_path):
    """Compare independent original-source inventory and actual preview cases."""
    project = Path(project).resolve()
    meta = source.load_project(project)
    expectations = _read_json(expectations_path)
    if not isinstance(expectations, dict):
        raise source.AuthoringError("独立预期文件须为 JSON 对象。")
    blocks = source.load_blocks(project)
    data = _record(project, "records/materials.json", {})
    if not isinstance(data, dict):
        raise source.AuthoringError("records/materials.json 须为材料对象。")
    units = materials.load_units(project, version=1) if (project / "records/units.json").exists() else {}
    structural = materials.validate_materials(project, version=1)
    errors, pending, warnings = [], [], []
    for field, expected in (("schema", "module-author-expectations/1"),
                            ("module_id", meta["module_id"]), ("basis", "original_source")):
        if expectations.get(field) != expected:
            errors.append(_issue("expectations_identity", field, f"应为 {expected!r}。"))
    if not isinstance(expectations.get("prepared_by"), str) or not expectations["prepared_by"].strip():
        errors.append(_issue("independent_preparer_missing", "prepared_by", "填写独立盘点者身份；工具不代签独立性。"))
    inventory = expectations.get("inventory", [])
    cases = expectations.get("cases", [])
    if not isinstance(inventory, list) or not isinstance(cases, list):
        raise source.AuthoringError("inventory 与 cases 须为数组。")
    if not inventory:
        pending.append(_issue("inventory_empty", "inventory", "先从原件建立独立分母。"))
    if not cases:
        pending.append(_issue("cases_empty", "cases", "先从原件写出真实预览期望。"))
    if not structural.get("ok"):
        errors.extend(structural.get("errors", []))
    if not any(row.get("kind") != "raw" for row in units.values()):
        pending.append(_issue("semantic_materials_empty", "records/units.json", "基础原始页已留存；逐章语义材料仍待制作。"))
    coverage = {}
    for row in _rows(data, "coverage"):
        if isinstance(row, dict):
            coverage.setdefault(row.get("inventory_id"), []).append(row)
    options = meta.get("asset_options", {})
    asset_data = _record(project, "records/assets.json", {})
    asset_rows = {row.get("id"): row for row in _rows(asset_data, "assets") if isinstance(row, dict)}
    audited, seen = [], set()
    for index, item in enumerate(inventory):
        path = f"inventory[{index}]"
        if not isinstance(item, dict):
            errors.append(_issue("inventory_row", path, "清单项须为对象。"))
            continue
        identity = item.get("id")
        if not isinstance(identity, str) or not identity.strip() or identity in seen:
            errors.append(_issue("inventory_id", path, "清单 ID 须非空且唯一。"))
            continue
        seen.add(identity)
        if not isinstance(item.get("required", True), bool):
            errors.append(_issue("inventory_required", path + ".required", "required 须为布尔值。"))
        for key in ("kind", "label"):
            if not isinstance(item.get(key), str) or not item[key].strip():
                errors.append(_issue("inventory_field", path + "." + key, "填写该项在原件中的种类与名称。"))
        row = {"id": identity, "kind": item.get("kind"), "label": item.get("label"),
               "required": item.get("required", True), "unit_ids": [], "status": "unmatched"}
        asset_kind = item.get("asset_kind")
        if asset_kind is not None and asset_kind not in ASSET_KINDS:
            errors.append(_issue("inventory_asset_kind", path, "未知图像类别。"))
        if asset_kind in ASSET_KINDS and not options.get(asset_kind, False):
            row["status"] = "not_selected"
            audited.append(row)
            continue
        spans = _checked_refs(project, item.get("source_refs"), path + ".source_refs", blocks, errors)
        rows = coverage.get(identity, [])
        row["dispositions"] = rows
        row["unit_ids"] = list(dict.fromkeys(uid for x in rows for uid in (x.get("unit_ids") or [])
                                              if isinstance(uid, str)))
        semantic = [uid for uid in row["unit_ids"] if uid in units and units[uid].get("kind") != "raw"]
        unknown = [uid for uid in row["unit_ids"] if uid not in units]
        actual_spans = _unit_spans(semantic, units, blocks)
        uncovered = [span for span in spans if not _covers(span, actual_spans)]
        row["uncovered_source_spans"] = uncovered
        if asset_kind in ASSET_KINDS:
            asset = asset_rows.get(identity)
            source_pages = {(blocks[b].get("source_id"), blocks[b].get("page")) for b, _, _ in spans}
            identity_matches = (asset and asset.get("kind") == asset_kind
                                and (asset.get("source_id"), asset.get("page")) in source_pages)
            if identity_matches and asset.get("exported") is True and asset.get("path"):
                try:
                    exists = source.project_path(project, asset["path"]).is_file()
                except ValueError:
                    exists = False
                row["status"] = "asset_saved" if exists else "asset_file_missing"
                row["asset_path"] = asset.get("path")
            else:
                row["status"] = "asset_pending"
        elif unknown:
            row["status"] = "unknown_units"
        elif not rows:
            row["status"] = "unmatched"
        elif any(x.get("status") == "unresolved" for x in rows):
            row["status"] = "unresolved"
        elif any(x.get("status") == "reference_only" for x in rows):
            row["status"] = "reference_only"
        elif not semantic:
            row["status"] = "raw_only"
        elif uncovered or not spans:
            row["status"] = "source_range_gap"
        elif all(x.get("status") == "represented" for x in rows):
            row["status"] = "represented"
        else:
            row["status"] = "invalid_disposition"
        if row["required"] and row["status"] not in ("represented", "asset_saved"):
            pending.append(_issue("required_inventory_pending", identity,
                                  f"独立原件项尚未完整对应：{row['status']}。", unit_ids=row["unit_ids"]))
        audited.append(row)
    active_inventory = [row for row in audited if row["status"] != "not_selected"]
    if not active_inventory:
        pending.append(_issue("inventory_no_active_scope", "inventory", "本次独立分母没有已选范围；补实际内容清单。"))
    profiled = {row.get("unit_id") for row in _rows(data, "visibility") if isinstance(row, dict)}
    scope_units = {uid for row in active_inventory for uid in row["unit_ids"]
                   if uid in units and units[uid].get("kind") != "raw"}
    unsplit = sorted(scope_units - profiled)
    if unsplit:
        pending.append(_issue("visibility_scope_unsplit", "visibility", "受检语义单元仍无首次知情切分；raw 默认GM另列。", unit_ids=unsplit))
    extra = sorted(str(key) for key in coverage if key not in seen)
    if extra:
        warnings.append(_issue("coverage_without_inventory", "coverage", "这些生产记录未进入本次独立分母。", ids=extra))
    raw = _raw_audit(meta, blocks)
    if not raw["ok"]:
        pending.append(_issue("raw_pages_missing", "records/source-blocks.json", "原件物理页记录不完整，见逐页检查。"))
    outline = _outline_audit(meta, [x for x in inventory if isinstance(x, dict)], blocks)
    if outline["missing"]:
        pending.append(_issue("outline_unmatched", "inventory", "原件内嵌目录有未对应项；按原目录补独立盘点。"))
    case_results, case_ids = [], set()
    for index, case in enumerate(cases):
        if not isinstance(case, dict) or not isinstance(case.get("id"), str) or not case["id"].strip():
            errors.append(_issue("case_id", f"cases[{index}]", "用例须为有非空 ID 的对象。"))
            continue
        if case["id"] in case_ids:
            errors.append(_issue("case_id_duplicate", f"cases[{index}]", "用例 ID 重复。"))
            continue
        case_ids.add(case["id"])
        actual = _run_case(project, case, index, units, blocks)
        relative = f"review/cases/{index + 1:04d}.json"
        source.write_json(source.project_path(project, relative), actual)
        readable = f"review/cases/{index + 1:04d}.md"
        _write_case_report(project, actual, readable)
        case_results.append({key: value for key, value in actual.items() if key != "preview"})
        case_results[-1]["path"] = relative
        case_results[-1]["readable_path"] = readable
        if not actual["ok"]:
            errors.append(_issue("case_failed", case["id"], "实际视角预览未满足原件期望，见用例报告。", report=relative))
    if structural.get("ok"):
        case_coverage, case_errors, case_pending = _case_coverage(project, expectations, case_results, units, blocks, data)
    else:
        case_coverage, case_errors, case_pending = {}, [], []
    errors.extend(case_errors)
    pending.extend(case_pending)
    ok = not errors and not pending and bool(audited) and bool(case_results)
    result = {"schema": "module-author-check/1", "module_id": meta["module_id"], "checked_at": _now(),
              "ok": ok, "status": "passed_for_declared_scope" if ok else ("failed" if errors else "pending"),
              "exit_code": 0 if ok else 3, "inputs": _input_state(project, meta),
              "prepared_by": expectations.get("prepared_by"), "expectations": "review/expectations.json",
              "raw_pages": raw, "original_outline": outline, "inventory": audited,
              "counts": {"inventory": len(audited), "active_inventory": len(active_inventory),
                         "required": sum(x["required"] for x in audited if x["status"] != "not_selected"),
                         "represented": sum(x["status"] == "represented" for x in audited),
                         "cases": len(case_results), "cases_passed": sum(x["ok"] for x in case_results)},
              "structure": structural, "cases": case_results, "case_coverage": case_coverage,
              "errors": errors, "pending": pending, "warnings": warnings,
              "not_selected": [kind for kind in ASSET_KINDS if not options.get(kind, False)],
              "semantic_review": "pending_independent_original_source_review",
              "production_connected": False,
              "limits": ["程序核来源范围、结构和实际预览；原文理解、清单是否穷尽及盘点者独立性由原件复核确认。",
                         "通过范围仅为独立文件声明的范围；未覆盖类型另列，不代签全书语义或玩家采用。"],
              "output": "review/independent-check.json",
              "next_actions": [f"{WORKFLOW}#阶段7独立复核", f"{WORKFLOW}#阶段8交付与采用"]}
    source.write_json(source.project_path(project, "review/expectations.json"), expectations)
    source.write_json(source.project_path(project, result["output"]), result)
    return result


def _pack_gaps(meta, pack):
    gaps = []

    def gap(field, detail, action=None):
        gaps.append(_issue("pack_mapping_gap", field, detail,
                           action=action or "回原件及本书实体／机制候选补有据映射；原书未给的作者采用值交 root 集中决策。"))

    for name in PACK_FILES:
        if not isinstance(pack.get(name), dict):
            gap(f"pack.{name}", f"缺 {name}.json 的显式对象映射。")
    manifest, map_data = pack.get("manifest", {}), pack.get("map", {})
    encounters, statblocks, worldbook = (pack.get(key, {}) for key in ("encounters", "statblocks", "worldbook"))
    if not all(isinstance(x, dict) for x in (manifest, map_data, encounters, statblocks, worldbook)):
        return gaps
    for name in ("id", "schema_version", "engine_min", "srd_basis", "name", "name_zh", "worldview_value",
                 "level_range", "language", "start", "pack", "worldbook"):
        if manifest.get(name) in (None, "", {}):
            gap("pack.manifest." + name, "旧基础包消费者所需字段缺失。")
    if manifest.get("id") != meta["module_id"]:
        gap("pack.manifest.id", "须与本候选 module_id、输出目录一致。")
    if manifest.get("schema_version") != 4:
        gap("pack.manifest.schema_version", "当前基础包接口为 4；显式记录格式采用。")
    if not _is_int(manifest.get("engine_min")) or manifest.get("engine_min", 0) < 1:
        gap("pack.manifest.engine_min", "须给真实兼容性核对后的正整数。")
    for name in ("name", "name_zh", "worldview_value", "level_range", "language", "srd_basis", "pack"):
        if not isinstance(manifest.get(name), str) or not manifest[name].strip():
            gap("pack.manifest." + name, "须为明确的非空文本；版本、标题和身份按原件及采用记录填写。")
    expected_files = {"map": "map.json", "encounters": "encounters.json", "statblocks": "statblocks.json"}
    engine = manifest.get("engine", {})
    if engine and not isinstance(engine, dict):
        gap("pack.manifest.engine", "旧 engine 字段须为对象。")
    elif isinstance(engine, dict):
        for key, name in expected_files.items():
            if key in engine and engine[key] != name:
                gap("pack.manifest.engine." + key, f"MA/1 五文件导出只写 {name}；需明确修订映射或安排附属文件接线。")
    if isinstance(manifest.get("pack"), str) and (Path(manifest["pack"]).is_absolute()
            or re.match(r"^[A-Za-z]:|^[\\/]", manifest["pack"])):
        gap("pack.manifest.pack", "安装目标须为相对路径；本工具只写候选目录。")
    for optional in ("spatial", "scene_view"):
        if optional in manifest:
            gap("pack.manifest." + optional, "映射声明了五文件以外的真实几何／展示文件。",
                "保留该采用意图并开附属文件接线任务；按对应 consumer 制作文件后另行验收，MA/1 不生成假几何。")
    locations = map_data.get("locations")
    if not isinstance(locations, dict) or not locations:
        gap("pack.map.locations", "至少映射一个有来源的真实地点；空地图不能构成候选。")
        locations = {}
    start = manifest.get("start", {})
    start_id = start.get("location") if isinstance(start, dict) else None
    if not start_id or start_id not in locations:
        gap("pack.manifest.start.location", "起点须指向已映射地点；原书多入口时由作者明确本次采用。")
    if not map_data.get("start") or map_data.get("start") != start_id:
        gap("pack.map.start", "地图起点与 manifest.start.location 须有据一致。")
    for location_id, row in locations.items():
        base = f"pack.map.locations.{location_id}"
        if not isinstance(location_id, str) or not location_id:
            gap(base, "地点 ID 须为非空文本。")
        if not isinstance(row, dict) or not str(row.get("name") or row.get("名") or "").strip():
            gap(base + ".name", "地点须有原件对应名称。")
            continue
        if "exits" in row and (not _strings(row["exits"]) or any(x not in locations for x in row["exits"])):
            gap(base + ".exits", "通路须为本地图内的精确地点 ID；真实距离另留空间需求。")
    referenced = set()
    for location_id, rows in encounters.items():
        if str(location_id).startswith("_"):
            continue
        base = f"pack.encounters.{location_id}"
        if location_id not in locations:
            gap(base, "遭遇地点未映射到地图。")
        if not isinstance(rows, list):
            gap(base, "场景名册须为数组。")
            continue
        for index, row in enumerate(rows):
            field = f"{base}[{index}]"
            if not isinstance(row, dict):
                gap(field, "名册项须为对象。")
                continue
            disposition = row.get("disposition", "敌对")
            if disposition not in ("友善", "中立", "可转化", "敌对"):
                gap(field + ".disposition", "名册立场不被当前消费者支持。")
            if "mode" in row and row["mode"] not in ("可避", "强制"):
                gap(field + ".mode", "遭遇模式须为可避或强制。")
            creatures = row.get("foes") or row.get("怪") or [row]
            if not isinstance(creatures, list):
                gap(field, "旧怪物组须为数组。")
                continue
            for creature in creatures:
                if not isinstance(creature, dict) or not isinstance(creature.get("name"), str) or not creature["name"].strip():
                    gap(field + ".name", "名册须指向真实对象；空怪物不作补位。")
                    continue
                if "count" in creature and (not _is_int(creature["count"]) or creature["count"] < 1):
                    gap(field + ".count", "确定数量须为正整数；数量骰保机制需求，待真实消费者接线。")
                name = creature["name"]
                key = name if name in statblocks else name.rstrip("ABCDEFGHIJKL")
                if disposition == "敌对" and key not in statblocks:
                    gap(field + ".statblock", f"敌对对象 {name!r} 缺完整模板。")
                elif key in statblocks:
                    referenced.add(key)
    for key, row in statblocks.items():
        if str(key).startswith("_"):
            continue
        base = f"pack.statblocks.{key}"
        if not isinstance(row, dict) or not row:
            gap(base, "空模板不能代表已整理的生物规则。")
            continue
        if key in referenced:
            for field in ("cr", "hp", "ac", "init", "attack"):
                if row.get(field) in (None, "", {}):
                    gap(base + "." + field, "真实遭遇模板缺消费者所需字段。")
            attack = row.get("attack")
            if not isinstance(attack, dict) or not _is_int(attack.get("bonus")) or not isinstance(attack.get("weapon"), str):
                gap(base + ".attack", "现基础战斗消费者需 bonus 整数及 weapon 骰式；复合动作须另列能力差距。")
        if not isinstance(row.get("ai"), dict) or not row["ai"]:
            gap(base + ".ai", "旧 validator 要求 canonical ai1。",
                "对照 dnd_hub.ai_profile_error 建立明确的战术采用及来源，未定时保缺项；不补默认战术假装来源已有。")
    descriptor = manifest.get("worldbook", {})
    if not isinstance(descriptor, dict) or descriptor.get("file") != "worldbook.json":
        gap("pack.manifest.worldbook.file", "MA/1 导出文件名为 worldbook.json。")
    entries = worldbook.get("entries")
    if not isinstance(entries, dict) or not entries:
        gap("pack.worldbook.entries", "须有本书有据条目；空世界书不能代替内容材料。")
        entries = {}
    if isinstance(descriptor, dict) and descriptor.get("entries") != len(entries):
        gap("pack.manifest.worldbook.entries", "声明数须与显式条目数一致。")
    original = worldbook.get("originalData", {})
    if isinstance(original, dict) and isinstance(original.get("entries"), (dict, list)) and len(original["entries"]) != len(entries):
        gap("pack.worldbook.originalData.entries", "兼容副本的条目数与正文条目不一致。")
    for key, entry in entries.items():
        base = f"pack.worldbook.entries.{key}"
        if not isinstance(entry, dict) or not isinstance(entry.get("content"), str) or not entry["content"].strip():
            gap(base + ".content", "条目须有来源明确的内容；原文与摘要层身份分别保留。")
            continue
        constant = entry.get("constant") is True or entry.get("constant") == "True"
        keys = entry.get("key", []) + entry.get("keysecondary", []) if (
            isinstance(entry.get("key", []), list) and isinstance(entry.get("keysecondary", []), list)) else []
        if not constant and not (any(re.search(r"[一-鿿]", str(x)) for x in keys)
                                 and any(re.search(r"[A-Za-z]", str(x)) for x in keys)):
            gap(base + ".key", "旧 worldbook validator 要求中英 key，本映射未满足。",
                "查本书真实别名；确实仅单语时开 validator／读材接口适配任务，由 root 决定，保留缺项而不造假 key。")
        if not constant and entry.get("preventRecursion") not in (True, "True"):
            gap(base + ".preventRecursion", "旧世界书消费者要求明确递归控制采用。")
        for match in re.finditer(r"getvar\([^)]*世界观[^)]*\)\s*\|\|\s*'([^']*)'", entry["content"]):
            if match.group(1):
                gap(base + ".content", "旧世界书门控仍带非空回退。", "按实际来源身份修订本条门控；保留旧成品原文，运行提示词变化另行获准。")
        targets = re.findall(r"\.includes\('([^']*)'\)", entry["content"])
        if any(target not in str(manifest.get("worldview_value", "")) for target in targets if target):
            gap(base + ".content", "世界书门控目标与本书 worldview_value 不对应。")
    return gaps


def _integration_tasks(data, gaps):
    tasks = [
        {"id": "reading-adapter", "status": "pending", "owner": "后续接线实施／独立检查",
         "consumer": "service/stormwreck_source.py → service/agent_materials.py / service/director_v2.py",
         "action": "为本书 module_id、候选源根、精确实体与 fact 命名空间接实际读材；保留按需装配、共同读取和角色知情范围。",
         "acceptance": "演员／导演真实请求读到本候选的原文，收到所选／扣留／缺失回执；离线 preview 另记。"},
        {"id": "host-lifecycle", "status": "pending", "owner": "后续 Host 实施／独立检查",
         "consumer": "service/host.py / service/world_host.py / dnd_hub.py",
         "action": "接本书起点、场景、合法动作、唯一保存与重开；将选定代表短链的固定后果落真实状态。",
         "acceptance": "操作→实际结果→资源／时间／门态等固定后果→保存重开有独立技术证据。"},
        {"id": "human-smoke", "status": "pending", "owner": "root 编制，使用者执行",
         "consumer": "实际游戏入口",
         "action": "接线完成后补具体按钮与代表短链真人 SOP，由使用者执行。",
         "acceptance": "明确打开什么、做什么、应看到什么、不应发生什么；实际证据与材料抽查分开。"},
    ]
    for index, gap in enumerate(gaps):
        tasks.append({"id": f"pack-field-{index + 1:04d}", "status": "pending", "owner": "材料制作／root 采用决策",
                      "consumer": gap["path"], "action": gap["action"], "detail": gap["detail"],
                      "acceptance": "该字段有来源或明确作者采用；独立窗口再验候选。"})
    for mechanism in _rows(data, "mechanisms"):
        consumer = mechanism.get("consumer", {})
        if consumer.get("status") != "automatic" or consumer.get("verification") not in ("verified", "complete"):
            tasks.append({"id": "mechanism:" + str(mechanism.get("id")), "status": "pending",
                          "owner": "后续机制接线／人工裁决采用", "consumer": consumer.get("path") or "尚无实际消费者",
                          "action": "对照触发、前提、对象、数值和成败后果确认本条如何执行。",
                          "detail": consumer.get("note", ""), "mechanism_id": mechanism.get("id"),
                          "entity_ids": mechanism.get("entity_ids", []), "source_refs": mechanism.get("source_refs", []),
                          "declared_status": consumer.get("status", "pending"),
                          "acceptance": "按原件关键前提/结果核实际入口；人工或不支持范围显式采用。"})
    for knowledge in _rows(data, "knowledge"):
        producer = knowledge.get("producer", {})
        if producer.get("status") != "existing" or not producer.get("path"):
            tasks.append({"id": "knowledge:" + str(knowledge.get("id")), "status": "pending",
                          "owner": "后续事实产生路径接线／root 人工采用", "consumer": producer.get("path") or "尚无事实产生入口",
                          "action": "接取得动作／条件→精确 fact ID→指定 recipients→原文读取范围。",
                          "detail": producer.get("note", ""), "fact_id": knowledge.get("fact_id"),
                          "source_refs": knowledge.get("source_refs", []),
                          "acceptance": "操作实际产生对应 fact，指定读者获得材料；他人和条件前仍扣留。"})
    return tasks


def _package_v1(project):
    """Write only an explicitly mapped five-file candidate, otherwise field gaps."""
    project = Path(project).resolve()
    meta = source.load_project(project)
    data = _record(project, "records/materials.json", {})
    pack = data.get("pack", {}) if isinstance(data, dict) else {}
    if not isinstance(pack, dict):
        pack = {}
    gaps = _pack_gaps(meta, pack)
    for conflict in data.get("pack_conflicts", []):
        gaps.append(_issue("pack_mapping_conflict", "pack", "多章的同类显式映射冲突，先由作者合并。",
                           conflict=conflict, action="回各章 pack 映射保留有据差异，指定唯一整合稿后重新 assemble。"))
    structural = materials.validate_materials(project, version=1)
    if not structural.get("ok"):
        for error in structural.get("errors", []):
            gaps.append(_issue("materials_invalid", "records/materials.json", str(error),
                               action="先修本条材料结构／引用，再重新 assemble；保留其它章节。"))
    candidate = f"pack-candidate/{meta['module_id']}"
    output_files = []
    # Invalid later edits leave the previous files recoverable, but the new report
    # explicitly marks them stale.  No partial file set is presented as ready.
    if not gaps:
        for name in PACK_FILES:
            relative = f"{candidate}/{name}.json"
            source.write_json(source.project_path(project, relative), pack[name])
            output_files.append(relative)
    tasks = _integration_tasks(data, gaps)
    result = {"schema": "module-author-package/1", "module_id": meta["module_id"], "generated_at": _now(),
              "ok": not gaps, "status": "candidate_not_validated" if not gaps else "pending_mapping",
              "exit_code": 0 if not gaps else 3, "inputs": _input_state(project, meta),
              "candidate": candidate if not gaps else None, "output_files": output_files,
              "previous_candidate": candidate if source.project_path(project, candidate).exists() and gaps else None,
              "previous_candidate_status": "stale_do_not_install" if gaps else None,
              "validator": {"status": "not_run", "command": f'python -X utf8 validate_pack.py "<project>/{candidate}"',
                            "owner": "独立检查窗口"}, "gaps": gaps, "integration_tasks": tasks,
              "production_connected": False, "installed": False,
              "output": "pack-gaps.json", "next_actions": [f"{WORKFLOW}#阶段6基础包与能力接线清单",
                                                                f"{WORKFLOW}#阶段7独立复核"]}
    source.write_json(source.project_path(project, "review/pack-mapping.json"), pack)
    source.write_json(source.project_path(project, "pack-gaps.json"), result)
    source.write_json(source.project_path(project, "review/package.json"), result)
    return result


def _md(value):
    return str(value if value is not None else "未知").replace("|", "\\|").replace("\n", "<br>")


def _json_text(value):
    try:
        return json.dumps(value, ensure_ascii=False)
    except (TypeError, ValueError):
        return str(value)


def _status(value):
    return STATUS_LABELS.get(str(value), str(value))


def _write_case_report(project, case, relative):
    lines = [f"# 用例 {_md(case.get('id'))}", "", f"实际结果：{'本例通过' if case.get('ok') else '本例失败／待补'}。视角：{_md(case.get('view'))}。", "",
             "本页正文来自本次实际 author preview；facts 由检查者提供，游戏事实产生另验。", "",
             "| 断言 | 预期 | 结果 |", "|---|---|---|"]
    for assertion in case.get("assertions", []):
        kind = {"expect_contains": "应出现", "expect_absent": "应扣留", "expected_units": "返回单元精确集合", "expected_missing": "缺失成员精确集合"}.get(assertion["kind"], assertion["kind"])
        lines.append(f"| {kind} | {_md(assertion['expected'])} | {'通过' if assertion['ok'] else '失败'} |")
    for error in case.get("errors", []):
        lines.extend(["", f"- {_md(error.get('path'))}：{_md(error.get('detail'))}"])
    actual = case.get("preview", {})
    lines.extend(["", "## 实际可见正文", ""])
    for unit in actual.get("units", []):
        body = unit.get("text", "")
        fence = "`" * max(3, max((len(x) for x in re.findall(r"`+", body)), default=0) + 1)
        lines.extend([f"### {_md(unit['id'])}", "", fence + "text", body, fence, ""])
    if not actual.get("units"):
        lines.append("本视角没有返回正文；应见内容是否缺失以本例断言和 missing 回执为准。")
    lines.extend(["", "## 扣留与缺失回执", "", "| 类型 | 对象 | 原因／范围 |", "|---|---|---|"])
    for kind in ("excluded", "missing"):
        for row in actual.get(kind, []):
            lines.append(f"| {'扣留' if kind == 'excluded' else '缺失'} | {_md(row.get('id'))} | {_md(row.get('reason'))}；{_md(row.get('unit_ids', []))} |")
    for unit in actual.get("units", []):
        if unit.get("withheld"):
            lines.append(f"| 部分扣留 | {_md(unit['id'])} | {_md(unit['withheld'])} |")
    source.write_text(source.project_path(project, relative), "\n".join(lines) + "\n")


def _link(label, relative):
    return f"[{_md(label)}]({quote(str(relative).replace(chr(92), '/'), safe='/#.-_')})"


def _source_links(refs, blocks, prefix="../"):
    links = []
    for ref in refs:
        block = blocks.get(ref.get("block_id"), {})
        if block.get("path"):
            label = f"{ref['block_id']} [{ref.get('start', 0)}:{ref.get('end', block.get('chars', '?'))}]"
            links.append(_link(label, prefix + block["path"]))
    return "、".join(dict.fromkeys(links)) or "来源待补"


def _external_layer(project, meta, name, default="pending"):
    claim = meta.get("status", {}).get(name, default)
    if isinstance(claim, str):
        return {"status": claim if claim in ("pending", "not_connected", "partial", "not_applicable") else "pending_evidence",
                "detail": "独立复核／实际运行证据另行登记。", "evidence": [], "declared_status": claim}
    if not isinstance(claim, dict):
        return {"status": default, "detail": "尚无该层证据。", "evidence": []}
    evidence, invalid = [], []
    for relative in claim.get("evidence", []):
        try:
            if source.project_path(project, relative).is_file():
                evidence.append(relative)
            else:
                invalid.append(relative)
        except (ValueError, TypeError):
            invalid.append(relative)
    signed = bool(claim.get("by") or claim.get("reviewer"))
    status = claim.get("status", default)
    if status in ("complete", "passed", "connected", "adopted") and not (evidence and signed and not invalid):
        status = "pending_evidence"
    return {"status": status, "detail": claim.get("note", ""), "evidence": evidence,
            "invalid_evidence": invalid, "by": claim.get("by") or claim.get("reviewer"),
            "scope": claim.get("scope", "所附证据声明范围；报告只核文件存在，签核内容由责任人负责。")}


def _copy_guide(project):
    docs = Path(__file__).resolve().parent.parent / "docs" / "module-authoring"
    for name in ("new-module-workflow.md", "materials-format.json"):
        original = docs / name
        if original.is_file():
            source.write_text(source.project_path(project, "docs/module-authoring/" + name),
                              original.read_text(encoding="utf-8-sig"))


def _report_v1(project):
    """Build a readable, private single-page entry, with truthful separate layers."""
    project = Path(project).resolve()
    meta = source.load_project(project)
    blocks = source.load_blocks(project)
    data = _record(project, "records/materials.json", {})
    units = materials.load_units(project, version=1) if source.project_path(project, "records/units.json").exists() else {}
    structure = materials.validate_materials(project, version=1)
    checked = _record(project, "review/independent-check.json", {})
    packaged = _record(project, "review/package.json", {})
    pack_gaps_exists = source.project_path(project, "pack-gaps.json").is_file()
    pack_gaps_navigation = (_link("pack-gaps", "pack-gaps.json") if pack_gaps_exists else
                            "尚未生成；下一步运行 `package --project <本候选>`")
    assets = _record(project, "records/assets.json", {})
    raw = _raw_audit(meta, blocks)
    semantic_count = sum(row.get("kind") != "raw" for row in units.values())
    check_current = _current(project, meta, checked) and structure.get("ok", False)
    package_current = _current(project, meta, packaged) and structure.get("ok", False)
    layers = {name: _external_layer(project, meta, name, "not_connected" if name == "runtime_reading" else "pending")
              for name, _ in LAYERS}
    layers["source_ingested"] = {"status": "complete" if raw["ok"] else "incomplete",
                                 "detail": "逐页原文已留存；阅读顺序、图表和内容质量另核。", "evidence": ["records/source-blocks.json"]}
    candidate_status = "candidate_for_review" if semantic_count and structure.get("ok") else "in_progress"
    if not data or not semantic_count:
        candidate_status = "pending_chapter_production"
    if checked and check_current and checked.get("ok"):
        candidate_status = "candidate_for_declared_scope"
    layers["materials_candidate"] = {"status": candidate_status,
                                      "detail": f"原始页单元 {len(units) - semantic_count}；语义单元 {semantic_count}。整本处理范围见独立清单。",
                                      "evidence": ["records/materials.json", "review/materials-index.md"] if data else []}
    layers["independent_checks"] = {"status": checked.get("status", "not_run") if check_current else ("pending_recheck" if checked else "not_run"),
                                      "detail": "结构、独立分母和实际视角用例；语义复核另列。",
                                      "evidence": ["review/independent-check.json"] if checked else []}
    if packaged and not package_current:
        layers["pack_structure"] = {"status": "pending_repackage", "detail": "材料已变化；现有候选仅为上一版。", "evidence": ["review/package.json"]}
    elif not packaged or not packaged.get("ok"):
        layers["pack_structure"] = {"status": "pending_mapping",
                                    "detail": "缺字段或兼容能力见 pack-gaps。" if pack_gaps_exists else "包缺项报告尚未生成；下一步运行 package。",
                                    "evidence": ["pack-gaps.json"] if pack_gaps_exists else []}
    elif layers["pack_structure"]["status"] not in ("complete", "passed"):
        layers["pack_structure"] = {"status": "candidate_not_validated", "detail": "显式五文件候选已写；旧 validator 由独立窗口执行。", "evidence": ["review/package.json"]}
    tasks = _integration_tasks(data, packaged.get("gaps", []))
    counts = {name: len(_rows(data, name)) for name in
              ("entities", "relations", "mechanisms", "narrative", "knowledge", "visibility", "co_read_groups", "coverage", "assets", "decisions")}
    counts.update(raw_blocks=len(blocks), raw_units=len(units) - semantic_count, semantic_units=semantic_count,
                  chapters=len(_rows(data, "chapters")))
    next_actions = []
    if not semantic_count:
        next_actions.append({"stage": "阶段2—5", "action": "逐章通读原件并制作有来源的实体、叙事、机制与知情候选。", "guide": WORKFLOW + "#阶段2逐章通读并保留原文"})
    if not checked or not check_current or not checked.get("ok"):
        next_actions.append({"stage": "阶段7", "action": "由独立窗口从原件补分母／用例，运行 check 并回原页复核失败项。", "guide": WORKFLOW + "#阶段7独立复核"})
    if not packaged or not package_current or not packaged.get("ok"):
        next_actions.append({"stage": "阶段6", "action": "据实填写五文件映射；缺字段与消费者能力保留具体接线任务。", "guide": WORKFLOW + "#阶段6基础包与能力接线清单"})
    next_actions.append({"stage": "阶段8—9", "action": "root 收候选与采用；实际读材、Host 和使用者真人入口按接线任务继续。", "guide": WORKFLOW + "#阶段8交付与采用"})
    result = {"schema": "module-author-report/1", "module_id": meta["module_id"], "title": meta.get("title"),
              "generated_at": _now(), "ok": True, "exit_code": 0, "status": "author_candidate_report",
              "identity": {key: meta.get(key, "unknown") for key in ("module_id", "title", "language", "rules_version", "source_version")},
              "sources": meta.get("sources", []), "layers": layers, "counts": counts,
              "asset_options": meta.get("asset_options", {}), "raw_pages": raw,
              "check_current": check_current, "package_current": package_current,
              "integration_tasks": tasks, "next_actions": next_actions,
              "output": "author-report.md", "production_connected": False,
              "evidence_note": "author preview 的 facts 是本次离线输入；实际游戏事实产生与真人体验各自留证。"}
    _copy_guide(project)
    source_lines = ["# 原件与逐页入口", "", "物理页从 1 起；字符范围 end 不含。空／异常页仍需回原页阅读。", "",
                    "## 原件身份与本机快照", "",
                    "原件快照保留本次摄入版本，逐页 raw 是其文字层。两者可分别打开核对；原始文件身份留在此私有索引中。", "",
                    "| 来源 ID | 候选内原件快照 | 原始文件身份 | 类型／物理页数 |", "|---|---|---|---|"]
    for item in meta.get("sources", []):
        snapshot = source.project_path(project, item["snapshot_path"])
        snapshot_relative = snapshot.relative_to(project).as_posix()
        snapshot_link = (_link("打开原件快照", "../" + snapshot_relative) if snapshot.is_file()
                         else "快照文件缺失：" + _md(snapshot_relative))
        source_lines.append(f"| {_md(item.get('id'))} | {snapshot_link} | {_md(item.get('path'))} | {_md(item.get('kind'))}／{_md(item.get('page_count'))} |")
    source_lines.extend(["", "## 逐页 raw 文字", "",
                         "| 来源块 | 原文 | 字符 | 质量／版面状态 |", "|---|---|---:|---|"])
    for block_id, row in blocks.items():
        quality = row.get("quality", {})
        source_lines.append(f"| {_md(block_id)} | {_link('打开原文', '../' + row['path'])} | {row.get('chars', len(row.get('text', '')))} | {_md(quality)} |")
    source.write_text(source.project_path(project, "review/source-index.md"), "\n".join(source_lines) + "\n")
    index_lines = ["# 章节、实体与规则入口", "", "原文链接回到候选中的真实单元；摘要与说明始终是派生整理。", "", "## 章节", "",
                   "| 章节 | 草稿 | 制作计数 |", "|---|---|---|"]
    for chapter in _rows(data, "chapters"):
        path = chapter.get("path")
        try:
            safe = source.project_path(project, path) if path else None
            relative = safe.relative_to(project).as_posix() if safe else None
        except (ValueError, TypeError):
            relative = None
        chapter_link = _link("打开草稿", "../" + relative) if relative else _md(path or "位置待补")
        index_lines.append(f"| {_md(chapter.get('chapter_id'))} | {chapter_link} | {_md(chapter.get('counts', {}))} |")
    for table, label in (("entities", "实体与别名"), ("narrative", "叙事与跨章关系"), ("mechanisms", "机制与消费者"),
                         ("knowledge", "知情与取得路径"), ("co_read_groups", "共同读取"), ("decisions", "采用与开放项")):
        index_lines.extend(["", f"## {label}", "", "| ID／名称 | 内容／状态 | 原文／来源 |", "|---|---|---|"])
        for row in _rows(data, table):
            unit_links = [_link(uid, "../" + units[uid]["path"]) for uid in row.get("unit_ids", []) if uid in units]
            detail = (row.get("consumer") or row.get("producer") or row.get("summary") or row.get("reason")
                      or row.get("note") or row.get("data") or row.get("kind", ""))
            links = "、".join(unit_links) or _source_links(row.get("source_refs", []), blocks)
            index_lines.append(f"| {_md(row.get('id'))} {_md(row.get('label', ''))} | {_md(detail)} | {links} |")
    index_lines.extend(["", "## 原文单元", "", "| 单元 | 岗位 | 正文 | 来源 |", "|---|---|---|---|"])
    for unit_id, row in units.items():
        index_lines.append(f"| {_md(unit_id)} | {_md(row.get('kind', 'semantic'))} | {_link(row.get('title', unit_id), '../' + row['path'])} | {_source_links(row.get('refs', []), blocks)} |")
    source.write_text(source.project_path(project, "review/materials-index.md"), "\n".join(index_lines) + "\n")
    asset_lines = ["# 所选图像资产", "", "| 类别 | 本次状态 |", "|---|---|"]
    for kind in ASSET_KINDS:
        asset_lines.append(f"| {kind} | {'已选；按独立清单核去向' if meta.get('asset_options', {}).get(kind) else '本次未选'} |")
    asset_lines.extend(["", "| ID／类别 | 文件／状态 | 对应实体 | 展示范围 |", "|---|---|---|---|"])
    for row in _rows(assets, "assets"):
        if not meta.get("asset_options", {}).get(row.get("kind"), False):
            continue
        file_link = _link("打开文件", "../" + row["path"]) if row.get("path") else "文件待提取"
        asset_lines.append(f"| {_md(row.get('id'))} / {_md(row.get('kind'))} | {file_link}；{_md(row.get('status'))} | {_md(row.get('entity_ids', []))} | {_md(row.get('visibility'))} |")
    source.write_text(source.project_path(project, "review/asset-index.md"), "\n".join(asset_lines) + "\n")
    coverage_lines = ["# 独立分母与用例", "", "| 原件项 | 处置 | 对应单元 |", "|---|---|---|"]
    for row in checked.get("inventory", []):
        coverage_lines.append(f"| {_md(row.get('id'))} · {_md(row.get('label'))} | {_md(_status(row.get('status')))} | {_md(row.get('unit_ids', []))} |")
    coverage_lines.extend(["", "| 用例 | 实际结果 | 报告 |", "|---|---|---|"])
    for row in checked.get("cases", []):
        coverage_lines.append(f"| {_md(row.get('id'))} | {'本例通过' if row.get('ok') else '本例失败／待补'} | {_link('实际预览与断言', '../' + row.get('readable_path', row['path']))} |")
    coverage_lines.extend(["", "## 未完成与未覆盖", ""])
    for row in checked.get("errors", []) + checked.get("pending", []):
        coverage_lines.append(f"- {_md(row)}")
    for kind, value in checked.get("case_coverage", {}).items():
        coverage_lines.append(f"- {_md(kind)}：{_md(_status(value.get('status')))}；本例 {_md(value.get('case_ids', []))}。")
    if not checked:
        coverage_lines.append("尚无独立预期及实际检查记录。由独立盘点者从原件建立分母，空表保持待制作。")
    source.write_text(source.project_path(project, "review/coverage.md"), "\n".join(coverage_lines) + "\n")
    handoff_lines = ["# 游戏接线交接", "", "本次保留材料候选。以下任务的完成需要实际消费者证据及单独验收。", "",
                     "| 任务 | 责任／消费者 | 要做什么 | 完成证据 |", "|---|---|---|---|"]
    for task in tasks:
        handoff_lines.append(f"| {_md(task['id'])} | {_md(task['owner'])}<br>{_md(task['consumer'])} | {_md(task['action'])}<br>{_md(task.get('detail', ''))} | {_md(task['acceptance'])} |")
    source.write_text(source.project_path(project, "integration-handoff.md"), "\n".join(handoff_lines) + "\n")
    lines = [f"# {_md(meta.get('title') or meta['module_id'])} · 作者候选", "",
             "从本页查看原件、各章整理、独立检查和接线缺项。使用者主要审可见材料与采用取舍，JSON 由制作代理维护。", "",
             f"模组：`{_md(meta['module_id'])}`；语言：{_md(meta.get('language'))}；规则：{_md(meta.get('rules_version'))}；原件版本：{_md(meta.get('source_version'))}。", "",
             "## 当前分层状态", "", "| 层 | 当前状态 | 说明／证据 |", "|---|---|---|"]
    for key, label in LAYERS:
        row = layers[key]
        links = "、".join(_link("查看证据", path) for path in row.get("evidence", []))
        lines.append(f"| {label} | {_md(_status(row['status']))} | {_md(row.get('detail', ''))} {links} |")
    lines.extend(["", "## 去哪里看", "", "| 内容 | 打开 | 本次内容量 |", "|---|---|---|",
                  f"| 原件与逐页 raw | {_link('来源／逐页索引', 'review/source-index.md')} | {len(blocks)} 个来源块；待回页质量项 {len(raw['quality_review'])} |",
                  f"| 章节／实体／叙事／机制／知情 | {_link('材料导航', 'review/materials-index.md')} | 语义单元 {semantic_count}；实体 {counts['entities']}；叙事 {counts['narrative']}；机制 {counts['mechanisms']}；知情 {counts['knowledge']} |",
                  f"| 独立分母与真实预览 | {_link('覆盖与用例', 'review/coverage.md')} | 清单 {checked.get('counts', {}).get('inventory', 0)}；用例 {checked.get('counts', {}).get('cases', 0)} |",
                  f"| 可选图像 | {_link('可浏览图像索引', 'review/asset-index.md')} | 三类分别记录；未选类别不计缺漏 |",
                  f"| 基础包／字段缺口 | {pack_gaps_navigation} | {len(packaged.get('gaps', [])) if packaged else '尚未运行 package'} |",
                  f"| 实际游戏接线 | {_link('具体任务与验收', 'integration-handoff.md')} | {len(tasks)} 项待交接 |",
                  f"| 制作规程／字段说明 | {_link('操作规程', WORKFLOW)}；{_link('格式与自写示例', 'docs/module-authoring/materials-format.json')} | 由代理执行 |",
                  "", "## 下一步", ""])
    for action in next_actions:
        lines.append(f"- **{action['stage']}**：{action['action']} {_link('具体操作', action['guide'])}")
    lines.extend(["", "## 使用者可见抽查", "",
                  "1. 打开本页的来源索引及原件同一物理页，再打开一个已整理单元。应能回到完整上下文、表头和脚注；不应只有摘要替代原文。",
                  "2. 打开同一段公开、条件前后和适用的个人用例报告。应看到真实预览正文及断言结果；不应拿作者输入的 fact 冒称游戏已实际产生。",
                  "3. 打开机制和接线交接。应区分资料已有、人工、未支持、待接线与有实际证据的执行范围；不应因存在包文件就显示已可玩。",
                  "4. 图像只看本次已选类别。应可从实体找到文件并回原页；未选类别应显示“本次未选”，不应弹出缺图失败。",
                  "", "## 恢复与证据范围", "",
                  "查失败或待补项后只修对应章节，再 assemble、复查受影响用例、更新 package 与本页。原子写保留上一版 .bak；恢复时先保留当前候选，按制作规程选择备份。",
                  "本页重建成功表示报告可读。独立检查只覆盖明示分母与用例；原文语义、知情采用、运行接线和真人验收分别由对应责任人签核。", ""])
    source.write_text(source.project_path(project, "author-report.md"), "\n".join(lines))
    source.write_json(source.project_path(project, "author-report.json"), result)
    readme = [f"# {_md(meta.get('title') or meta['module_id'])} · 作者入口", "",
              "打开作者报告，沿来源、章节和真实视角用例审查本次候选；下一步与游戏接线缺项均在同页。", "",
              f"- {_link('打开可读作者报告', 'author-report.md')}",
              f"- {_link('代理制作规程', WORKFLOW)}",
              f"- {_link('游戏接线任务与真人验收责任', 'integration-handoff.md')}", "",
              "| 层 | 本次状态 |", "|---|---|"]
    readme.extend(f"| {label} | {_md(_status(layers[key]['status']))} |" for key, label in LAYERS)
    readme.extend(["", "含原文与原件路径的材料仅留本机候选。来源保留、内容复核、软件结构与实际游玩按各自证据记录。", ""])
    source.write_text(source.project_path(project, "README.md"), "\n".join(readme))
    return result


# ---------------------------------------------------------------------------
# v2 check, optional package and current report
# ---------------------------------------------------------------------------

def _file_stat(path):
    path = Path(path)
    if not path.is_file():
        return None
    stat = path.stat()
    return {"path": str(path.resolve()), "modified_ns": stat.st_mtime_ns, "size": stat.st_size}


def _check_input_state_v2(project, expectations_path, assembled):
    return {
        "expectations": _file_stat(expectations_path),
        "assembly_id": assembled.get("id") if isinstance(assembled, dict) else None,
        "assembly_inputs": assembled.get("inputs") if isinstance(assembled, dict) else None,
        "materials": _file_stat(source.project_path(project, "records/materials.json")),
        "units": _file_stat(source.project_path(project, "records/units.json")),
        "assets": _file_stat(source.project_path(project, "records/assets.json")),
    }


def _check_current_v2(project, checked, assembled):
    if not isinstance(checked, dict) or not isinstance(checked.get("inputs"), dict):
        return False
    if not isinstance(assembled, dict):
        return False
    structure = _record(project, "review/structure.json", {})
    if not v2.assembly_current(project, assembled, structure):
        return False
    expectations = checked["inputs"].get("expectations")
    if not isinstance(expectations, dict) or not expectations.get("path"):
        return False
    return checked["inputs"] == _check_input_state_v2(project, expectations["path"], assembled)


def _package_input_state_v2(project, mapping_path, assembled):
    return {
        "mapping": _file_stat(mapping_path) if mapping_path else None,
        "assembly_id": assembled.get("id") if isinstance(assembled, dict) else None,
        "assembly_inputs": assembled.get("inputs") if isinstance(assembled, dict) else None,
        "materials": _file_stat(source.project_path(project, "records/materials.json")),
        "units": _file_stat(source.project_path(project, "records/units.json")),
    }


def _package_current_v2(project, packaged, assembled):
    if not isinstance(packaged, dict) or not isinstance(packaged.get("inputs"), dict):
        return False
    if not isinstance(assembled, dict):
        return False
    structure = _record(project, "review/structure.json", {})
    if not v2.assembly_current(project, assembled, structure):
        return False
    return packaged["inputs"] == _package_input_state_v2(
        project, packaged.get("mapping_path"), assembled)


def _run_case_v2(project, case, index, units, blocks):
    """Run one v2 acceptance case against the actual preview layer."""
    format_errors, errors, assertions = [], [], []
    base = f"cases[{index}]"
    spans = _checked_refs(project, case.get("source_refs"), base + ".source_refs",
                          blocks, format_errors)
    request = case.get("request")
    expect = case.get("expect")
    if not isinstance(request, dict):
        format_errors.append(_issue("case_request", base + ".request", "request 须为对象。"))
        request = {}
    if not isinstance(expect, dict):
        format_errors.append(_issue("case_expect", base + ".expect", "expect 须为对象。"))
        expect = {}
    view = request.get("view")
    if view not in ("public", "gm", "character"):
        format_errors.append(_issue("case_view", base + ".request.view",
                                    "视角须为 public、gm 或 character。"))
    if view == "character" and not str(request.get("character_id", "")).strip():
        format_errors.append(_issue("case_character", base + ".request.character_id",
                                    "个人视角填写精确角色 ID。"))
    for key in ("entity_ids", "binding_ids", "unit_ids"):
        value = request.get(key, [])
        if not _strings(value):
            format_errors.append(_issue("case_request_list", base + ".request." + key,
                                        "填写精确 ID 数组；无项时用 []。"))
    if not any(request.get(key) for key in ("entity_ids", "binding_ids", "unit_ids")):
        format_errors.append(_issue("case_request_empty", base,
                                    "用例须明确选择实体、绑定或 GM 单元。"))
    facts = request.get("facts", {"shared": [], "by_character": {}})
    if not isinstance(facts, dict) or not _strings(facts.get("shared", [])):
        format_errors.append(_issue("case_facts", base + ".request.facts",
                                    "facts 使用 shared 与 by_character。"))
    elif not isinstance(facts.get("by_character", {}), dict) or any(
            not _strings(value) for value in facts.get("by_character", {}).values()):
        format_errors.append(_issue("case_facts", base + ".request.facts.by_character",
                                    "每名角色对应精确 fact ID 数组。"))
    budget = request.get("max_chars", 60000)
    if not _is_int(budget) or budget < 1:
        format_errors.append(_issue("case_budget", base + ".request.max_chars",
                                    "预算须为正整数。"))
    list_keys = ("contains", "absent", "included_unit_ids", "excluded_unit_ids",
                 "missing_binding_ids", "fulfilled_binding_ids")
    for key in list_keys:
        if key in expect and not _strings(expect[key]):
            format_errors.append(_issue("case_expect_list", base + ".expect." + key,
                                        "填写字符串数组；无项时用 []。"))
    if "exact_text" in expect and not isinstance(expect["exact_text"], str):
        format_errors.append(_issue("case_exact_text", base + ".expect.exact_text",
                                    "exact_text 须为字符串。"))
    for key in ("returned_chars", "missing_count"):
        if key in expect and (not _is_int(expect[key]) or expect[key] < 0):
            format_errors.append(_issue("case_expect_int", base + ".expect." + key,
                                        "须为非负整数。"))
    actual_keys = [key for key in list_keys if expect.get(key)]
    if "exact_text" in expect or "returned_chars" in expect or "missing_count" in expect:
        actual_keys.append("scalar")
    if not actual_keys:
        format_errors.append(_issue("case_empty", base,
                                    "至少填写一个实际比较条件。"))
    if spans:
        original = "\n".join(source.resolve_ref(project, ref) for ref in case["source_refs"])
        corrected_parts = []
        for unit in units.values():
            unit_spans = []
            for ref in unit.get("refs", []):
                block = blocks.get(ref.get("block_id"))
                if block is not None:
                    unit_spans.append((
                        ref["block_id"], ref.get("start", 0),
                        ref.get("end", len(block.get("text", ""))),
                    ))
            if unit_spans and _overlaps(spans, unit_spans):
                corrected_parts.append(unit.get("text", ""))
        corrected = "\n".join(corrected_parts)
        for key in ("contains", "absent"):
            for text_value in expect.get(key, []):
                if text_value not in original and text_value not in corrected:
                    format_errors.append(_issue(
                        "assertion_not_in_source", base + ".expect." + key,
                        "断言文字未在该例的原件范围或对应校订正文中定位；"
                        "补正确范围或回原页核校订。",
                        text=text_value))
    output = {
        "id": case.get("id"), "view": view, "format_errors": format_errors,
        "errors": errors, "assertions": assertions, "ok": False,
        "source_spans": spans,
    }
    if format_errors:
        return output
    try:
        actual = materials.preview(
            project, entity_ids=request.get("entity_ids", []),
            binding_ids=request.get("binding_ids", []),
            unit_ids=request.get("unit_ids", []), view=view,
            character_id=request.get("character_id"), facts=facts,
            max_chars=budget,
        )
    except (ValueError, KeyError, TypeError, OSError) as exc:
        format_errors.append(_issue("preview_failed", base, str(exc)))
        output["format_errors"] = format_errors
        return output
    output["preview"] = actual
    if actual.get("exit_code") == 3:
        format_errors.append(_issue("preview_prerequisite", base,
                                    "预览前置未满足。", detail=actual.get("status")))
        output["format_errors"] = format_errors
        return output
    text = actual.get("text", "")
    returned_ids = {row.get("id") for row in actual.get("units", [])}
    selected_units = actual.get("coverage", {}).get("selected_unit_ids", [])
    produced_spans = _unit_spans(selected_units, units, blocks)
    if spans and produced_spans and not _overlaps(spans, produced_spans):
        errors.append(_issue("case_source_mismatch", base,
                             "实际预览单元与本例原件范围没有交集。"))
    actual_missing_bindings = set()
    for row in actual.get("missing", []):
        for binding_id in row.get("binding_ids", []) or []:
            actual_missing_bindings.add(binding_id)
    for mode, present in (("contains", True), ("absent", False)):
        for expected in expect.get(mode, []):
            ok = (expected in text) is present
            assertions.append({"kind": mode, "expected": expected, "ok": ok})
            if not ok:
                errors.append(_issue("assertion_failed", base + ".expect." + mode,
                                     "实际预览正文未满足该断言。", text=expected))
    if "exact_text" in expect:
        ok = text == expect["exact_text"]
        assertions.append({"kind": "exact_text", "expected": expect["exact_text"],
                           "actual": text, "ok": ok})
        if not ok:
            errors.append(_issue("assertion_failed", base + ".expect.exact_text",
                                 "实际正文与 exact_text 不完全相等。"))
    if "returned_chars" in expect:
        actual_chars = actual.get("coverage", {}).get("returned_chars")
        ok = actual_chars == expect["returned_chars"]
        assertions.append({"kind": "returned_chars", "expected": expect["returned_chars"],
                           "actual": actual_chars, "ok": ok})
        if not ok:
            errors.append(_issue("assertion_failed", base + ".expect.returned_chars",
                                 "returned_chars 不等于预期。"))
    if "included_unit_ids" in expect:
        wanted = set(expect["included_unit_ids"])
        ok = wanted <= returned_ids
        assertions.append({"kind": "included_unit_ids", "expected": sorted(wanted),
                           "actual": sorted(returned_ids), "ok": ok})
        if not ok:
            errors.append(_issue("assertion_failed", base + ".expect.included_unit_ids",
                                 "返回单元未包含预期集合。"))
    if "excluded_unit_ids" in expect:
        wanted = set(expect["excluded_unit_ids"])
        ok = wanted.isdisjoint(returned_ids)
        assertions.append({"kind": "excluded_unit_ids", "expected": sorted(wanted),
                           "actual": sorted(returned_ids), "ok": ok})
        if not ok:
            errors.append(_issue("assertion_failed", base + ".expect.excluded_unit_ids",
                                 "返回单元与预期排除集合相交。"))
    if "missing_binding_ids" in expect:
        wanted = set(expect["missing_binding_ids"])
        ok = wanted == actual_missing_bindings
        assertions.append({"kind": "missing_binding_ids", "expected": sorted(wanted),
                           "actual": sorted(actual_missing_bindings), "ok": ok})
        if not ok:
            errors.append(_issue("assertion_failed", base + ".expect.missing_binding_ids",
                                 "missing 绑定集合不等于预期。"))
    if "missing_count" in expect:
        actual_count = len(actual.get("missing", []))
        ok = actual_count == expect["missing_count"]
        assertions.append({"kind": "missing_count", "expected": expect["missing_count"],
                           "actual": actual_count, "ok": ok})
        if not ok:
            errors.append(_issue("assertion_failed", base + ".expect.missing_count",
                                 "missing 条目数不等于预期。"))
    if "fulfilled_binding_ids" in expect:
        for binding_id in expect["fulfilled_binding_ids"]:
            receipt = next((row for row in actual.get("receipts", [])
                            if row.get("kind") == "binding"
                            and row.get("id") == binding_id), None)
            ok = bool(receipt and not receipt.get("missing")
                      and any(item.get("binding_id") == binding_id
                              for item in receipt.get("fulfilled", [])))
            assertions.append({"kind": "fulfilled_binding_ids",
                               "expected": binding_id, "ok": ok})
            if not ok:
                errors.append(_issue(
                    "assertion_failed", base + ".expect.fulfilled_binding_ids",
                    "直接绑定回执缺失、仍标 missing 或未含本绑定。",
                    binding_id=binding_id))
    output["ok"] = (not format_errors and not errors and bool(assertions)
                    and all(row["ok"] for row in assertions))
    return output


def _write_case_report_v2(project, case, relative):
    lines = [f"# 用例 {_md(case.get('id'))}", "",
             f"实际结果：{'本例通过' if case.get('ok') else '本例失败／待补'}。视角：{_md(case.get('view'))}。", "",
             "本页正文来自本次实际 author preview；facts 是作者预览输入，游戏事实产生另验。", "",
             "| 断言 | 预期 | 结果 |", "|---|---|---|"]
    for assertion in case.get("assertions", []):
        lines.append(f"| {_md(assertion.get('kind'))} | {_md(assertion.get('expected'))} | "
                     f"{'通过' if assertion.get('ok') else '失败'} |")
    for error in case.get("format_errors", []) + case.get("errors", []):
        lines.extend(["", f"- {_md(error.get('path'))}：{_md(error.get('detail'))}"])
    actual = case.get("preview", {})
    lines.extend(["", "## 实际正文", ""])
    body = actual.get("text", "")
    fence = "`" * max(3, max((len(x) for x in re.findall(r"`+", body)), default=0) + 1)
    lines.extend([fence + "text", body, fence, ""])
    lines.extend(["## 单元与范围", "", "| 单元 | 规范区间 | 输出区间 |", "|---|---|---|"])
    for unit in actual.get("units", []):
        for row in unit.get("ranges", []):
            lines.append(f"| {_md(unit.get('id'))} | {row.get('start')}..{row.get('end')} | "
                         f"{row.get('output_start')}..{row.get('output_end')} |")
    if not actual.get("units"):
        lines.append("本次没有返回正文；见 missing／withheld 回执。")
    lines.extend(["", "## 扣留与缺失", "", "| 类型 | 对象 | 原因／范围 |", "|---|---|---|"])
    for row in actual.get("withheld", []):
        lines.append(f"| 扣留 | {_md(row.get('unit_id'))} | {_md(row.get('reason'))}；"
                     f"{row.get('start')}..{row.get('end')} |")
    for row in actual.get("missing", []):
        lines.append(f"| 缺失 | {_md(row.get('id'))} | {_md(row.get('kind'))}；"
                     f"binding {_md(row.get('binding_ids'))}；unit {_md(row.get('unit_ids'))} |")
    source.write_text(source.project_path(project, relative), "\n".join(lines) + "\n")


def _check_v2(project, expectations_path):
    """Run a v2 independent acceptance file against the actual preview layer."""
    project = Path(project).resolve()
    meta = source.load_project(project)
    expectations = _read_json(expectations_path)
    if not isinstance(expectations, dict):
        raise source.AuthoringError("独立预期文件须为 JSON 对象。")
    if expectations.get("schema") != v2.ACCEPTANCE_SCHEMA:
        raise source.AuthoringError(f"独立预期 schema 须为 {v2.ACCEPTANCE_SCHEMA}。")
    assembled = v2.load_assembled(project)
    if assembled is None:
        return v2.refresh_report(project, v2._missing_prerequisite(
            "materials_not_assembled", "records/materials.json",
            "Assemble the declared draft set first."))
    if assembled.get("materials_schema") != v2.MATERIALS_SCHEMA:
        raise source.AuthoringError("This candidate is not a v2 material candidate.")
    structural = v2.validate_materials(project)
    if not structural.get("ok"):
        return v2.refresh_report(project, v2._missing_prerequisite(
            "materials_invalid", "records/materials.json",
            "The assembled materials are not structurally valid.",
            errors=structural.get("errors", [])))
    structure = _record(project, "review/structure.json", {})
    if not v2.assembly_current(project, assembled, structure):
        return v2.refresh_report(project, v2._missing_prerequisite(
            "assembly_stale", "records/authoring-inputs.json",
            "The registered draft set or related source changed; assemble again."))
    blocks = source.load_blocks(project)
    units = v2.load_units(project)
    format_errors, assertion_errors = [], []
    for field, expected in (("module_id", meta["module_id"]), ("basis", "original_source")):
        if expectations.get(field) != expected:
            format_errors.append(_issue("expectations_identity", field,
                                        f"应为 {expected!r}。"))
    if (not isinstance(expectations.get("prepared_by"), str)
            or not expectations["prepared_by"].strip()):
        format_errors.append(_issue("independent_preparer_missing", "prepared_by",
                                    "填写独立盘点者身份；工具不代签独立性。"))
    scope = expectations.get("scope")
    if not isinstance(scope, dict):
        format_errors.append(_issue("scope_shape", "scope", "scope 须为对象。"))
    else:
        if scope.get("mode") not in ("sample", "module"):
            format_errors.append(_issue("scope_mode", "scope.mode",
                                        "scope.mode 须为 sample 或 module。"))
        if not isinstance(scope.get("purpose"), str) or not scope["purpose"].strip():
            format_errors.append(_issue("scope_purpose", "scope.purpose",
                                        "scope.purpose 须非空。"))
        _checked_refs(project, scope.get("source_refs"), "scope.source_refs",
                      blocks, format_errors)
        assembled_scope = assembled.get("scope")
        if (isinstance(assembled_scope, dict)
                and scope.get("mode") != assembled_scope.get("mode")):
            format_errors.append(_issue(
                "scope_mode_mismatch", "scope.mode",
                "独立预期的 scope.mode 必须与本次装配一致。"))
    inventory = expectations.get("inventory", [])
    cases = expectations.get("cases", [])
    if not isinstance(inventory, list) or not isinstance(cases, list):
        raise source.AuthoringError("inventory 与 cases 须为数组。")
    coverage = {}
    for row in assembled.get("coverage", []):
        if isinstance(row, dict):
            coverage.setdefault(row.get("item_id"), []).append(row)
    audited, pending, seen = [], [], set()
    for index, item in enumerate(inventory):
        path = f"inventory[{index}]"
        if not isinstance(item, dict):
            format_errors.append(_issue("inventory_row", path, "清单项须为对象。"))
            continue
        identity = item.get("id")
        if not isinstance(identity, str) or not identity.strip() or identity in seen:
            format_errors.append(_issue("inventory_id", path, "清单 ID 须非空且唯一。"))
            continue
        seen.add(identity)
        if not isinstance(item.get("required", True), bool):
            format_errors.append(_issue("inventory_required", path + ".required",
                                        "required 须为布尔值。"))
        if not isinstance(item.get("label"), str) or not item["label"].strip():
            format_errors.append(_issue("inventory_label", path + ".label",
                                        "填写该项在原件中的名称。"))
        spans = _checked_refs(project, item.get("source_refs"),
                              path + ".source_refs", blocks, format_errors)
        rows = coverage.get(identity, [])
        unit_ids = list(dict.fromkeys(
            uid for row in rows for uid in (row.get("unit_ids") or [])
            if isinstance(uid, str)))
        semantic = [uid for uid in unit_ids if uid in units]
        unknown = [uid for uid in unit_ids if uid not in units]
        actual_spans = _unit_spans(semantic, units, blocks)
        uncovered = [span for span in spans if not _covers(span, actual_spans)]
        row = {
            "id": identity, "label": item.get("label"),
            "required": item.get("required", True), "unit_ids": unit_ids,
            "uncovered_source_spans": uncovered, "dispositions": rows,
        }
        if unknown:
            row["status"] = "unknown_units"
        elif not rows:
            row["status"] = "unmatched"
        elif any(x.get("status") == "open" for x in rows):
            row["status"] = "open"
        elif any(x.get("status") == "reference" for x in rows):
            row["status"] = "reference"
        elif not semantic:
            row["status"] = "raw_only"
        elif uncovered or not spans:
            row["status"] = "source_range_gap"
        elif all(x.get("status") == "handled" for x in rows):
            row["status"] = "handled"
        else:
            row["status"] = "invalid_disposition"
        if row["required"] and row["status"] != "handled":
            pending.append(_issue("required_inventory_pending", identity,
                                  f"独立原件项尚未完整对应：{row['status']}。",
                                  unit_ids=unit_ids))
        audited.append(row)
    if not audited:
        pending.append(_issue("inventory_empty", "inventory",
                              "先从原件建立独立分母。"))
    warnings = []
    extra = sorted(str(key) for key in coverage if key not in seen)
    if extra:
        warnings.append(_issue("coverage_without_inventory", "coverage",
                               "这些生产记录未进入本次独立分母。", ids=extra))
    case_results, case_ids = [], set()
    for index, case in enumerate(cases):
        if (not isinstance(case, dict)
                or not isinstance(case.get("id"), str)
                or not case["id"].strip()):
            format_errors.append(_issue("case_id", f"cases[{index}]",
                                        "用例须为有非空 ID 的对象。"))
            continue
        if case["id"] in case_ids:
            format_errors.append(_issue("case_id_duplicate", f"cases[{index}]",
                                        "用例 ID 重复。"))
            continue
        case_ids.add(case["id"])
        actual = _run_case_v2(project, case, index, units, blocks)
        relative = f"review/cases/{index + 1:04d}.json"
        source.write_json(source.project_path(project, relative), actual)
        readable = f"review/cases/{index + 1:04d}.md"
        _write_case_report_v2(project, actual, readable)
        format_errors.extend(actual.get("format_errors", []))
        assertion_errors.extend(actual.get("errors", []))
        case_results.append({
            "id": actual.get("id"), "view": actual.get("view"),
            "ok": actual.get("ok"), "assertions": actual.get("assertions", []),
            "errors": actual.get("errors", []),
            "format_errors": actual.get("format_errors", []),
            "path": relative, "readable_path": readable,
            "selected_unit_ids": actual.get("preview", {}).get("coverage", {}).get(
                "selected_unit_ids", []),
        })
    if not cases:
        pending.append(_issue("cases_empty", "cases",
                              "先从原件写出真实预览期望。"))
    raw = _raw_audit(meta, blocks)
    if not raw["ok"]:
        pending.append(_issue("raw_pages_missing", "records/source-blocks.json",
                              "原件物理页记录不完整，见逐页检查。"))
    outline = _outline_audit(meta, [x for x in audited if isinstance(x, dict)], blocks)
    if outline["missing"]:
        pending.append(_issue("outline_unmatched", "inventory",
                              "原件内嵌目录有未对应项；按原目录补独立盘点。"))
    open_items = [row for row in structural.get("pending", [])
                  if row.get("code") in ("open_item", "coverage_open",
                                          "mechanism_field_review",
                                          "corrections_unreviewed",
                                          "semantic_materials_empty")]
    if format_errors:
        status, exit_code = "error", 2
    elif assertion_errors or any(not row.get("ok") for row in case_results):
        status, exit_code = "failed", 3
    elif pending:
        status, exit_code = "pending", 3
    else:
        status, exit_code = "passed_for_declared_scope", 0
    result = {
        "schema": v2.CHECK_SCHEMA,
        "module_id": meta["module_id"],
        "checked_at": _now(),
        "ok": status == "passed_for_declared_scope",
        "status": status,
        "exit_code": exit_code,
        "inputs": _check_input_state_v2(project, expectations_path, assembled),
        "prepared_by": expectations.get("prepared_by"),
        "expectations": "review/expectations.json",
        "raw_pages": raw,
        "original_outline": outline,
        "inventory": audited,
        "counts": {
            "inventory": len(audited),
            "required": sum(row["required"] for row in audited),
            "handled": sum(row["status"] == "handled" for row in audited),
            "cases": len(case_results),
            "cases_passed": sum(bool(row.get("ok")) for row in case_results),
        },
        "structure": structural,
        "cases": case_results,
        "errors": format_errors + assertion_errors,
        "pending": pending,
        "withheld": [],
        "missing": [],
        "open_items": open_items,
        "warnings": warnings,
        "not_selected": [kind for kind in ASSET_KINDS
                         if not meta.get("asset_options", {}).get(kind, False)],
        "semantic_review": "pending_independent_original_source_review",
        "production_connected": False,
        "limits": [
            "程序核来源范围、结构和实际预览；原文理解、清单是否穷尽及盘点者独立性由原件复核确认。",
            "通过范围仅为独立文件声明的范围；open_items 另列，不因声明范围通过而视为已解决。",
        ],
        "output": {"check": "review/independent-check.json", "cases": "review/cases/"},
        "next_actions": [
            "docs/module-authoring/v2/acceptance.md#2-按实际职责验收",
            "docs/module-authoring/v2/implementation-contract.md#6-独立检查与可选包",
        ],
    }
    source.write_json(source.project_path(project, "review/expectations.json"), expectations)
    source.write_json(source.project_path(project, "review/independent-check.json"), result)
    return v2.refresh_report(project, result)


def _v2_integration_tasks(assembled, gaps):
    tasks = [
        {"id": "reading-adapter", "status": "pending",
         "owner": "后续接线实施／独立检查",
         "consumer": "演员／导演读材层",
         "action": "接本候选的 module_id、源根、精确实体与 fact 命名空间；保留视图、绑定、共读和预算回执。",
         "acceptance": "真实请求读到本候选原文；所选／扣留／缺失回执可核；离线 preview 另记。"},
        {"id": "host-lifecycle", "status": "pending",
         "owner": "后续 Host 实施／独立检查",
         "consumer": "Host / 存档层",
         "action": "接起点、场景、合法动作、唯一保存与重开。",
         "acceptance": "操作→实际结果→固定后果→保存重开有独立证据。"},
        {"id": "human-smoke", "status": "pending",
         "owner": "root 编制，使用者执行",
         "consumer": "实际游戏入口",
         "action": "接线完成后补具体按钮与代表短链真人 SOP。",
         "acceptance": "明确打开什么、做什么、应看到什么、不应发生什么。"},
    ]
    for index, gap in enumerate(gaps):
        tasks.append({
            "id": f"pack-field-{index + 1:04d}", "status": "pending",
            "owner": "材料制作／root 采用决策", "consumer": gap.get("path"),
            "action": gap.get("action", ""), "detail": gap.get("detail", ""),
            "acceptance": "该字段有来源或明确作者采用；独立窗口再验候选。",
        })
    for mechanism in assembled.get("mechanisms", []) if assembled else []:
        for index, item in enumerate(mechanism.get("open_items", []) or []):
            tasks.append({
                "id": f"open:{mechanism.get('id')}:{index}", "status": "pending",
                "owner": "材料制作／root 采用决策",
                "consumer": f"mechanisms.{mechanism.get('id')}",
                "action": item.get("question", ""), "detail": item.get("impact", ""),
                "acceptance": "该开放项有来源结论或被明确移出范围。",
            })
    for index, item in enumerate(assembled.get("open_items", []) if assembled else []):
        tasks.append({
            "id": f"open:top:{index}", "status": "pending",
            "owner": "材料制作／root 采用决策", "consumer": "open_items",
            "action": item.get("question", ""), "detail": item.get("impact", ""),
            "acceptance": "该开放项有来源结论或被明确移出范围。",
        })
    return tasks


def _package_v2(project, mapping_path=None):
    """Write only an explicitly mapped five-file candidate for a v2 assembly."""
    project = Path(project).resolve()
    meta = source.load_project(project)
    assembled = v2.load_assembled(project)
    if assembled is None:
        return v2.refresh_report(project, v2._missing_prerequisite(
            "materials_not_assembled", "records/materials.json",
            "Assemble the declared draft set first."))
    structural = v2.validate_materials(project)
    if not structural.get("ok"):
        return v2.refresh_report(project, v2._missing_prerequisite(
            "materials_invalid", "records/materials.json",
            "The assembled materials are not structurally valid.",
            errors=structural.get("errors", [])))
    structure = _record(project, "review/structure.json", {})
    if not v2.assembly_current(project, assembled, structure):
        return v2.refresh_report(project, v2._missing_prerequisite(
            "assembly_stale", "records/authoring-inputs.json",
            "The registered draft set or related source changed; assemble again."))
    candidate = f"pack-candidate/{meta['module_id']}"
    mapping = None
    if mapping_path is not None:
        mapping = _read_json(mapping_path)
        if not isinstance(mapping, dict):
            raise source.AuthoringError("映射文件须为 JSON 对象。")
    pack = mapping.get("pack") if isinstance(mapping, dict) and isinstance(mapping.get("pack"), dict) else mapping
    if mapping_path is None:
        gaps = [_issue("mapping_required", "package.mapping",
                       "Provide an explicit five-file mapping with --mapping.")]
    else:
        gaps = _pack_gaps(meta, pack if isinstance(pack, dict) else {})
    output_files = []
    if not gaps and isinstance(pack, dict):
        for name in PACK_FILES:
            relative = f"{candidate}/{name}.json"
            source.write_json(source.project_path(project, relative), pack[name])
            output_files.append(relative)
    result = {
        "schema": v2.PACKAGE_SCHEMA,
        "module_id": meta["module_id"],
        "generated_at": _now(),
        "ok": not gaps,
        "status": "candidate_not_validated" if not gaps else "pending_mapping",
        "exit_code": 0 if not gaps else 3,
        "inputs": _package_input_state_v2(project, mapping_path, assembled),
        "mapping_path": str(Path(mapping_path).resolve()) if mapping_path else None,
        "candidate": candidate if not gaps else None,
        "output_files": output_files,
        "previous_candidate": (candidate if source.project_path(project, candidate).exists()
                               and gaps else None),
        "previous_candidate_status": "stale_do_not_install" if gaps else None,
        "validator": {
            "status": "not_run",
            "command": f'python -X utf8 validate_pack.py "<project>/{candidate}"',
            "owner": "独立检查窗口",
        },
        "errors": [],
        "pending": [],
        "withheld": [],
        "missing": gaps,
        "gaps": gaps,
        "integration_tasks": _v2_integration_tasks(assembled, gaps),
        "production_connected": False,
        "installed": False,
        "output": {"package": "review/package.json", "gaps": "pack-gaps.json"},
        "next_actions": [
            "docs/module-authoring/v2/implementation-contract.md#6-独立检查与可选包",
            "docs/module-authoring/v2/acceptance.md#2-按实际职责验收",
        ],
    }
    if mapping is not None:
        source.write_json(source.project_path(project, "review/pack-mapping.json"),
                          pack if isinstance(pack, dict) else {})
    source.write_json(source.project_path(project, "pack-gaps.json"), result)
    source.write_json(source.project_path(project, "review/package.json"), result)
    return v2.refresh_report(project, result)


def _copy_guide_v2(project):
    root = Path(__file__).resolve().parent.parent / "docs" / "module-authoring" / "v2"
    names = (
        "workflow.md", "information-processing.md", "materials.md",
        "mechanism-vocabulary.md", "acceptance.md",
        "implementation-contract.md", "materials-format.schema.json",
    )
    for name in names:
        original = root / name
        if not original.is_file():
            raise source.AuthoringError(f"Missing v2 guide: {original}")
        source.write_text(
            source.project_path(project, "docs/module-authoring/v2/" + name),
            original.read_text(encoding="utf-8"),
        )
    examples = root / "examples"
    if not examples.is_dir():
        raise source.AuthoringError(f"Missing v2 examples: {examples}")
    for original in sorted(examples.rglob("*")):
        if original.is_file():
            relative = original.relative_to(root).as_posix()
            source.write_text(
                source.project_path(project, "docs/module-authoring/v2/" + relative),
                original.read_text(encoding="utf-8"),
            )


def _write_source_index_v2(project, meta, blocks):
    lines = ["# 原件与逐页入口", "", "物理页从 1 起；字符范围 end 不含。", "",
             "| 来源 ID | 候选内原件快照 | 原始文件身份 | 类型／物理页数 |", "|---|---|---|---|"]
    for item in meta.get("sources", []):
        snapshot = source.project_path(project, item["snapshot_path"])
        relative = snapshot.relative_to(project).as_posix()
        snapshot_link = (_link("打开原件快照", "../" + relative) if snapshot.is_file()
                         else "快照文件缺失：" + _md(relative))
        lines.append(f"| {_md(item.get('id'))} | {snapshot_link} | {_md(item.get('path'))} | "
                     f"{_md(item.get('kind'))}／{_md(item.get('page_count'))} |")
    lines.extend(["", "## 逐页 raw 文字", "", "| 来源块 | 原文 | 字符 | 质量／版面状态 |",
                  "|---|---|---:|---|"])
    for block_id, row in blocks.items():
        lines.append(f"| {_md(block_id)} | {_link('打开原文', '../' + row['path'])} | "
                     f"{row.get('chars', len(row.get('text', '')))} | {_md(row.get('quality', {}))} |")
    source.write_text(source.project_path(project, "review/source-index.md"),
                      "\n".join(lines) + "\n")


def _write_materials_index_v2(project, assembled, units, blocks, inputs=None):
    lines = ["# 单元、读取与机制入口", "",
             "源单元只存一份正文；视图与绑定只选择区间。", ""]
    drafts = []
    if assembled:
        drafts = assembled.get("drafts", [])
    elif inputs:
        drafts = inputs.get("files", [])
    if drafts:
        lines += ["## 已登记草稿", "", "| 文件 | draft_id | 单元数 | 范围 |",
                  "|---|---|---|---|"]
        for row in drafts:
            path = row.get("path")
            count = ""
            if path and Path(path).is_file():
                try:
                    draft = _read_json(path)
                    if isinstance(draft, dict) and isinstance(draft.get("units"), list):
                        count = len(draft["units"])
                    else:
                        count = "?"
                except source.AuthoringError:
                    count = "?"
            lines.append(f"| {_md(path)} | {_md(row.get('draft_id'))} | {count} | "
                         f"{_md(_json_text(row.get('scope')))} |")
        lines += [""]
    lines += ["## 单元", "", "| 单元 | 标题 | 正文 | 来源 |", "|---|---|---|---|"]
    for unit_id, row in units.items():
        link = _link("打开正文", "../" + row["path"]) if row.get("path") else "正文待补"
        lines.append(f"| {_md(unit_id)} | {_md(row.get('title'))} | {link} | "
                     f"{_source_links(row.get('refs', []), blocks)} |")
    lines += ["", "## 视图与绑定", "", "| 视图 | 单元 | default | 段数 |", "|---|---|---|---|"]
    for row in assembled.get("views", []) or []:
        lines.append(f"| {_md(row.get('id'))} | {_md(row.get('unit_id'))} | "
                     f"{_md(row.get('default'))} | {len(row.get('segments', []) or [])} |")
    lines += ["", "| 绑定 | 单元 | 视图 |", "|---|---|---|"]
    for row in assembled.get("read_bindings", []) or []:
        lines.append(f"| {_md(row.get('id'))} | {_md(row.get('unit_id'))} | "
                     f"{_md(row.get('view_id') or 'GM 全文')} |")
    lines += ["", "## 实体与关系", "", "| 实体 | 类型 | 名称 | 读取绑定 |", "|---|---|---|---|"]
    for row in assembled.get("entities", []) or []:
        lines.append(f"| {_md(row.get('id'))} | {_md(row.get('kind'))} | "
                     f"{_md(row.get('label'))} | {_md(row.get('reads', []))} |")
    lines += ["", "| 关系 | 从 | 到 | 类型 |", "|---|---|---|---|"]
    for row in assembled.get("relations", []) or []:
        lines.append(f"| {_md(row.get('id'))} | {_md(row.get('from_id'))} | "
                     f"{_md(row.get('to_id'))} | {_md(row.get('kind'))} |")
    lines += ["", "## 机制与知情", "", "| 机制 | 名称 | 字段 | 未定项 | 来源 |",
              "|---|---|---|---|---|"]
    for row in assembled.get("mechanisms", []) or []:
        field_names = ", ".join((row.get("fields") or {}).keys())
        open_count = len(row.get("open_items", []) or [])
        lines.append(f"| {_md(row.get('id'))} | {_md(row.get('label'))} | {_md(field_names)} | "
                     f"{open_count} | {_source_links(row.get('source_refs', []), blocks)} |")
    lines += ["", "| fact | 条件 | 范围 | 接收者 | 来源 |", "|---|---|---|---|---|"]
    for row in assembled.get("knowledge", []) or []:
        lines.append(f"| {_md(row.get('fact_id'))} | {_md(row.get('condition'))} | "
                     f"{_md(row.get('scope'))} | {_md(row.get('recipient_ids', []))} | "
                     f"{_source_links(row.get('source_refs', []), blocks)} |")
    lines += ["", "## 定向共读与覆盖", "", "| 共读组 | 触发 | 必需 | 原因 |", "|---|---|---|---|"]
    for row in assembled.get("co_reads", []) or []:
        lines.append(f"| {_md(row.get('id'))} | {_md(row.get('trigger_bindings', []))} | "
                     f"{_md(row.get('required_bindings', []))} | {_md(row.get('reason'))} |")
    lines += ["", "| 覆盖项 | 状态 | 单元 | 说明 |", "|---|---|---|---|"]
    for row in assembled.get("coverage", []) or []:
        lines.append(f"| {_md(row.get('item_id'))} | {_md(_status(row.get('status')))} | "
                     f"{_md(row.get('unit_ids', []))} | {_md(row.get('note', ''))} |")
    source.write_text(source.project_path(project, "review/materials-index.md"),
                      "\n".join(lines) + "\n")


def _write_coverage_v2(project, checked, check_current=True):
    lines = ["# 独立分母与用例", ""]
    if not checked:
        lines.append("尚无独立预期及实际检查记录。由独立盘点者从原件建立分母，空表保持待制作。")
    else:
        if not check_current:
            lines += ["> 本页检查结果对应上一版；当前材料或独立预期已变，待重查。", ""]
        lines += ["| 原件项 | 状态 | 单元 |", "|---|---|---|"]
        for row in checked.get("inventory", []):
            lines.append(f"| {_md(row.get('id'))} · {_md(row.get('label'))} | "
                         f"{_md(_status(row.get('status')))} | {_md(row.get('unit_ids', []))} |")
        lines += ["", "| 用例 | 实际结果 | 报告 |", "|---|---|---|"]
        for row in checked.get("cases", []):
            lines.append(f"| {_md(row.get('id'))} | "
                         f"{'本例通过' if row.get('ok') else '本例失败／待补'} | "
                         f"{_link('实际预览与断言', '../' + row.get('readable_path', row.get('path', '')))} |")
        lines += ["", "## 未完成与开放项", ""]
        for row in (checked.get("errors", []) + checked.get("pending", [])
                    + checked.get("open_items", [])):
            if isinstance(row, dict):
                detail = row.get("detail") or row.get("question") or row
                lines.append(f"- {_md(row.get('path', ''))}：{_md(detail)}")
            else:
                lines.append(f"- {_md(row)}")
    source.write_text(source.project_path(project, "review/coverage.md"),
                      "\n".join(lines) + "\n")


def _write_asset_index_v2(project, meta, assembled, assets):
    lines = ["# 所选图像资产", "", "| 类别 | 本次状态 |", "|---|---|"]
    for kind in ASSET_KINDS:
        lines.append(f"| {kind} | "
                     f"{'已选；按独立清单核去向' if meta.get('asset_options', {}).get(kind) else '本次未选'} |")
    lines += ["", "| ID／类别 | 文件／状态 | 对应实体 | 展示范围 |", "|---|---|---|---|"]
    exported = {row.get("id"): row for row in _rows(assets, "assets") if isinstance(row, dict)}
    for row in assembled.get("assets", []) if assembled else []:
        if not meta.get("asset_options", {}).get(row.get("kind"), False):
            continue
        export = exported.get(row.get("id"), {})
        path = export.get("path")
        file_link = _link("打开文件", "../" + path) if path else "文件待提取"
        lines.append(f"| {_md(row.get('id'))} / {_md(row.get('kind'))} | "
                     f"{file_link}；{_md(export.get('status', '仅请求'))} | "
                     f"{_md(row.get('entity_ids', []))} | {_md(row.get('visibility'))} |")
    source.write_text(source.project_path(project, "review/asset-index.md"),
                      "\n".join(lines) + "\n")


def _write_integration_handoff_v2(project, tasks):
    lines = ["# 游戏接线交接", "",
             "本次保留材料候选。以下任务的完成需要实际消费者证据及单独验收。", "",
             "| 任务 | 责任／消费者 | 要做什么 | 完成证据 |", "|---|---|---|---|"]
    for task in tasks:
        lines.append(f"| {_md(task['id'])} | {_md(task['owner'])}<br>{_md(task['consumer'])} | "
                     f"{_md(task['action'])}<br>{_md(task.get('detail', ''))} | "
                     f"{_md(task['acceptance'])} |")
    source.write_text(source.project_path(project, "integration-handoff.md"),
                      "\n".join(lines) + "\n")


def _report_v2(project, materials_paths=None):
    """Build the v2 author report with draft, assembly and evidence layers."""
    project = Path(project).resolve()
    meta = source.load_project(project)
    blocks = source.load_blocks(project)
    if materials_paths is not None:
        inputs = v2.observe_inputs(project, materials_paths, write=True)
    else:
        inputs_path = source.project_path(project, "records/authoring-inputs.json")
        inputs = _read_json(inputs_path) if inputs_path.is_file() else None
    assembled = v2.load_assembled(project)
    if inputs is None and assembled:
        draft_paths = [row.get("path") for row in assembled.get("drafts", [])
                       if isinstance(row, dict) and row.get("path")]
        if draft_paths:
            try:
                inputs = v2.observe_inputs(project, draft_paths, write=True)
            except source.AuthoringError:
                inputs = None
    input_errors = []
    if isinstance(inputs, dict):
        for row in inputs.get("files", []):
            if not isinstance(row, dict):
                continue
            if not row.get("exists"):
                input_errors.append(_issue("draft_file_missing", row.get("path"),
                                           "Registered draft file is missing."))
            elif row.get("error"):
                input_errors.append(_issue("draft_input_error", row.get("path"), row["error"]))
            elif row.get("schema") != v2.MATERIALS_SCHEMA:
                input_errors.append(_issue("draft_schema", row.get("path"),
                                           "Draft schema is not the v2 materials schema."))
            elif row.get("module_id") != meta["module_id"]:
                input_errors.append(_issue("draft_module_conflict", row.get("path"),
                                           "Draft module_id differs from project.json."))
            elif not row.get("draft_id"):
                input_errors.append(_issue("draft_id_missing", row.get("path"),
                                           "Draft has no nonempty draft_id."))
    structure = _record(project, "review/structure.json", {})
    state = v2.authoring_state(project, inputs, assembled, structure)
    structural = v2.validate_materials(project) if assembled else {
        "ok": False, "errors": [], "warnings": [], "pending": [], "counts": {},
    }
    if assembled and not structural.get("ok") and state == "assembled":
        state = "drafts_changed"
    units = {}
    unit_error = None
    if assembled:
        try:
            units = v2.load_units(project)
        except source.AuthoringError as exc:
            unit_error = str(exc)
    draft_units = v2.draft_unit_count(inputs)
    assembled_units = len(units) if assembled and unit_error is None else None
    checked = _record(project, "review/independent-check.json", {})
    check_current = _check_current_v2(project, checked, assembled)
    packaged = _record(project, "review/package.json", {})
    package_current = _package_current_v2(project, packaged, assembled)
    raw = _raw_audit(meta, blocks)
    assets = _record(project, "records/assets.json", {})
    layers = {}
    for name, _label in LAYERS:
        layer = _external_layer(project, meta, name,
                                "not_connected" if name == "runtime_reading" else "pending")
        layer["current"] = bool(layer.get("evidence")) and layer.get("status") not in (
            "pending", "pending_evidence", "not_connected")
        layers[name] = layer
    layers["source_ingested"] = {
        "status": "complete" if raw["ok"] else "incomplete", "current": True,
        "detail": "逐页原文已留存；阅读顺序、图表和内容质量另核。",
        "evidence": ["records/source-blocks.json"],
    }
    layers["materials_candidate"] = {
        "status": state, "current": state == "assembled",
        "detail": f"草稿：{draft_units if draft_units is not None else '无法完整统计'}；"
                  f"已装配：{assembled_units if assembled_units is not None else '尚无'}。"
                  + (f" 单元记录问题：{unit_error}" if unit_error else ""),
        "evidence": (["records/materials.json", "review/materials-index.md"]
                     if assembled else (["records/authoring-inputs.json"] if inputs else [])),
    }
    if not checked:
        layers["independent_checks"] = {
            "status": "not_run", "current": False,
            "detail": "尚无独立预期及实际检查记录。", "evidence": [],
        }
    elif check_current:
        layer_status = checked.get("status", "pending")
        if layer_status == "error":
            layer_status = "failed"
        layers["independent_checks"] = {
            "status": layer_status, "current": True,
            "detail": "结构、独立分母和实际视角用例；语义复核另列。",
            "evidence": ["review/independent-check.json"],
        }
    else:
        layers["independent_checks"] = {
            "status": "pending_recheck", "current": False,
            "detail": "材料或独立预期已变；旧检查只对应上一版。",
            "evidence": ["review/independent-check.json"],
        }
    if not packaged:
        layers["pack_structure"] = {
            "status": "not_selected", "current": True,
            "detail": "本次未请求导出。", "evidence": [],
        }
    elif not package_current:
        layers["pack_structure"] = {
            "status": "pending_repackage", "current": False,
            "detail": "映射或材料已变；现有包候选仅为上一版。",
            "evidence": ["review/package.json"],
        }
    elif packaged.get("status") == "pending_mapping":
        layers["pack_structure"] = {
            "status": "pending_mapping", "current": True,
            "detail": "缺映射或字段见 pack-gaps。",
            "evidence": ["pack-gaps.json", "review/package.json"],
        }
    elif packaged.get("status") == "candidate_not_validated":
        layers["pack_structure"] = {
            "status": "candidate_not_validated", "current": True,
            "detail": "显式五文件候选已写；旧 validator 未运行。",
            "evidence": ["review/package.json"],
        }
    else:
        layers["pack_structure"] = {
            "status": "failed", "current": True,
            "detail": "包检查失败，见 package 证据。",
            "evidence": ["review/package.json"],
        }
    counts = {
        "draft_units": draft_units,
        "assembled_units": assembled_units,
        "units": len(units) if assembled else 0,
        "drafts": len(inputs.get("files", [])) if inputs else 0,
        "views": len(assembled.get("views", [])) if assembled else 0,
        "read_bindings": len(assembled.get("read_bindings", [])) if assembled else 0,
        "entities": len(assembled.get("entities", [])) if assembled else 0,
        "mechanisms": len(assembled.get("mechanisms", [])) if assembled else 0,
        "knowledge": len(assembled.get("knowledge", [])) if assembled else 0,
        "co_reads": len(assembled.get("co_reads", [])) if assembled else 0,
        "coverage": len(assembled.get("coverage", [])) if assembled else 0,
        "open_items": (
            len(assembled.get("open_items", []) or []) if assembled else 0
        ) + sum(len(row.get("open_items", []) or [])
                for row in (assembled.get("mechanisms", []) if assembled else [])),
    }
    assembly = {
        "status": "not_assembled" if not assembled else (
            "current" if state == "assembled" else "retained_previous"),
        "id": assembled.get("id") if assembled else None,
        "assembled_at": assembled.get("assembled_at") if assembled else None,
        "inputs": assembled.get("inputs") if assembled else None,
        "output": {
            "materials": "records/materials.json",
            "units": "records/units.json",
            "entity_index": "records/entity-index.json",
            "read_index": "records/read-index.json",
            "structure": "review/structure.json",
        } if assembled else None,
        "latest_attempt": structure.get("latest_attempt") if isinstance(structure, dict) else None,
    }
    draft_set = {
        "selectors": inputs.get("selectors", []) if inputs else [],
        "files": inputs.get("files", []) if inputs else [],
        "observed_at": inputs.get("observed_at") if inputs else None,
    }
    pending = list(structural.get("pending", []))
    if checked and check_current:
        pending.extend(checked.get("pending", []))
    if unit_error:
        pending.append({"code": "canonical_missing", "path": "records/units.json",
                        "detail": unit_error})
    errors = list(input_errors) + list(structural.get("errors", []))
    if state == "assembly_failed" and isinstance(structure, dict):
        latest = structure.get("latest_attempt")
        if isinstance(latest, dict):
            errors.extend(latest.get("errors", []))
    if checked and check_current:
        errors.extend(checked.get("errors", []))
    missing = list(packaged.get("gaps", [])) if packaged else []
    next_actions = []
    if input_errors:
        next_actions.append({"stage": "修复草稿输入",
                             "action": "按“输入与结构问题”修正草稿或重新声明集合。",
                             "guide": "docs/module-authoring/v2/workflow.md"})
    if state == "not_registered":
        next_actions.append({"stage": "草稿登记",
                             "action": "用 report --materials 声明草稿集合。",
                             "guide": "docs/module-authoring/v2/workflow.md"})
    elif state == "drafts_unassembled":
        next_actions.append({"stage": "装配",
                             "action": "运行 assemble --materials 装配已登记草稿。",
                             "guide": "docs/module-authoring/v2/workflow.md"})
    elif state == "assembly_failed":
        next_actions.append({"stage": "修复装配",
                             "action": "按 review/structure.json 的错误修草稿后重装配。",
                             "guide": "docs/module-authoring/v2/workflow.md"})
    elif state == "drafts_changed":
        next_actions.append({"stage": "重装配",
                             "action": "草稿或来源已变；重新运行 assemble。",
                             "guide": "docs/module-authoring/v2/workflow.md"})
    else:
        if not checked or not check_current or checked.get("status") != "passed_for_declared_scope":
            next_actions.append({"stage": "独立检查",
                                 "action": "用独立 acceptance 文件运行 check。",
                                 "guide": "docs/module-authoring/v2/acceptance.md"})
        if not packaged or not package_current or packaged.get("status") == "pending_mapping":
            next_actions.append({"stage": "可选导出",
                                 "action": "如需要包候选，提供显式五文件映射；未请求时保持未选。",
                                 "guide": "docs/module-authoring/v2/implementation-contract.md"})
    next_actions.append({"stage": "运行接线",
                         "action": "作者预览不等于游戏执行；Host/演员/存档接线另列。",
                         "guide": "docs/module-authoring/v2/implementation-contract.md"})
    output = {
        "report_json": "author-report.json",
        "report_markdown": "author-report.md",
        "readme": "README.md",
        "source_index": "review/source-index.md",
        "materials_index": "review/materials-index.md",
        "coverage": "review/coverage.md",
        "asset_index": "review/asset-index.md",
        "integration": "integration-handoff.md",
        "guide": "docs/module-authoring/v2/workflow.md",
    }
    result = {
        "schema": v2.REPORT_SCHEMA,
        "module_id": meta["module_id"],
        "materials_schema": v2.MATERIALS_SCHEMA,
        "generated_at": _now(),
        "ok": True,
        "status": "author_candidate_report",
        "exit_code": 0,
        "identity": {key: meta.get(key, "unknown")
                     for key in ("module_id", "title", "language",
                                 "rules_version", "source_version")},
        "sources": meta.get("sources", []),
        "authoring_state": state,
        "draft_set": draft_set,
        "assembly": assembly,
        "counts": counts,
        "layers": layers,
        "pending": pending,
        "errors": errors,
        "withheld": [],
        "missing": missing,
        "next_actions": next_actions,
        "check_current": check_current,
        "package_current": package_current,
        "asset_options": meta.get("asset_options", {}),
        "raw_pages": raw,
        "output": output,
        "production_connected": False,
        "evidence_note": ("author preview 的 facts 是本次离线输入；"
                          "实际游戏事实产生与真人体验各自留证。"),
    }
    _copy_guide_v2(project)
    _write_source_index_v2(project, meta, blocks)
    _write_materials_index_v2(project, assembled or {}, units, blocks, inputs)
    _write_coverage_v2(project, checked, check_current)
    _write_asset_index_v2(project, meta, assembled, assets)
    tasks = _v2_integration_tasks(assembled, packaged.get("gaps", []) if packaged else [])
    _write_integration_handoff_v2(project, tasks)
    v2_labels = dict(LAYERS)
    v2_labels["materials_candidate"] = "材料候选"
    lines = [
        f"# {_md(meta.get('title') or meta['module_id'])} · 作者候选", "",
        "本页只汇总实际产物与证据；独立检查只覆盖声明分母与用例，",
        "原文语义、运行接线和真人验收分别签核。", "",
        f"模组：`{_md(meta['module_id'])}`；材料版本：v2；"
        f"语言：{_md(meta.get('language'))}；规则：{_md(meta.get('rules_version'))}；"
        f"原件版本：{_md(meta.get('source_version'))}。", "",
        "## 当前状态", "",
        f"- 草稿：{draft_units if draft_units is not None else '尚无／无法完整统计'}",
        f"- 已装配：{assembled_units if assembled_units is not None else '尚无'}",
        f"- authoring_state：`{_md(state)}`", "",
        "## 分层状态", "", "| 层 | 状态 | 当前证据 | 说明 |", "|---|---|---|---|",
    ]
    for key, label in v2_labels.items():
        row = layers[key]
        links = "、".join(_link("查看证据", path) for path in row.get("evidence", []))
        lines.append(f"| {label} | {_md(_status(row['status']))} | "
                     f"{'是' if row.get('current') else '否'} | {_md(row.get('detail', ''))} {links} |")
    if errors:
        lines += ["", "## 输入与结构问题", ""]
        for row in errors:
            lines.append(f"- {_md(row.get('path', ''))}：{_md(row.get('detail', row))}")
    lines += [
        "", "## 去哪里看", "",
        "| 内容 | 打开 |", "|---|---|",
        f"| 原件与逐页 raw | {_link('来源／逐页索引', 'review/source-index.md')} |",
        f"| 单元／视图／绑定／机制 | {_link('材料导航', 'review/materials-index.md')} |",
        f"| 独立分母与真实预览 | {_link('覆盖与用例', 'review/coverage.md')} |",
        f"| 可选图像 | {_link('图像索引', 'review/asset-index.md')} |",
        f"| 游戏接线 | {_link('具体任务与验收', 'integration-handoff.md')} |",
        f"| 制作规程 | {_link('v2 工作流', 'docs/module-authoring/v2/workflow.md')}；"
        f"{_link('材料格式', 'docs/module-authoring/v2/materials.md')}；"
        f"{_link('实现合同', 'docs/module-authoring/v2/implementation-contract.md')} |",
        "", "## 下一步", "",
    ]
    for action in next_actions:
        lines.append(f"- **{action['stage']}**：{action['action']} "
                     f"{_link('具体操作', action['guide'])}")
    lines += [
        "", "## 使用者可见抽查", "",
        "1. 打开同源两个入口（房间与人物）的实际预览。应看到同一份原文只出现一次，"
        "不同入口有各自回执；不应出现为换入口复制正文。",
        "2. 打开独立用例报告。应看到实际 text、范围、扣留与缺失回执，"
        "以及真实未定项；不应把教学例或格式通过当成真实模组验收。",
        "3. 打开机制与接线交接。应区分资料、开放项、未接线和实际执行证据；"
        "不应因报告生成成功就显示可玩。",
        "4. 打开可选导出层。未请求时应显示“本次未选”；"
        "缺映射时应列具体字段，不应把空包当候选。",
        "", "## 恢复与证据范围", "",
        "失败或待补项只修对应草稿，再 assemble、复查受影响用例、更新报告。",
        "原子写保留上一版 .bak；恢复时先保留当前候选，按 v2 工作流选择备份。",
        "报告重建成功只表示报告可读；工具实现、原文语义、运行接线和真人验收分别签核。", "",
    ]
    source.write_text(source.project_path(project, "author-report.md"),
                      "\n".join(lines))
    source.write_json(source.project_path(project, "author-report.json"), result)
    readme = [
        f"# {_md(meta.get('title') or meta['module_id'])} · 作者入口", "",
        "打开作者报告，沿来源、单元、真实视角用例和开放项审查本次候选。", "",
        f"- {_link('打开可读作者报告', 'author-report.md')}",
        f"- {_link('v2 制作规程', 'docs/module-authoring/v2/workflow.md')}",
        f"- {_link('实现合同', 'docs/module-authoring/v2/implementation-contract.md')}",
        f"- {_link('游戏接线任务与真人验收责任', 'integration-handoff.md')}", "",
        "| 层 | 本次状态 |", "|---|---|",
    ]
    readme.extend(f"| {label} | {_md(_status(layers[key]['status']))} |"
                  for key, label in v2_labels.items())
    readme.extend(["", "含原文与原件路径的材料仅留本机候选。"
                        "来源保留、内容复核、软件结构与实际游玩按各自证据记录。", ""])
    source.write_text(source.project_path(project, "README.md"), "\n".join(readme))
    return result


def check(project, expectations_path):
    """Dispatch to the acceptance version declared by the expectations file."""
    expectations = _read_json(expectations_path)
    if isinstance(expectations, dict) and expectations.get("schema") == v2.ACCEPTANCE_SCHEMA:
        return _check_v2(project, expectations_path)
    return _check_v1(project, expectations_path)


def package(project, mapping_path=None):
    """Dispatch to MA/1 or v2 package handling without changing MA/1 defaults."""
    assembled = v2.load_assembled(project)
    if assembled is not None and assembled.get("materials_schema") == v2.MATERIALS_SCHEMA:
        return _package_v2(project, mapping_path)
    inputs_path = source.project_path(project, "records/authoring-inputs.json")
    if inputs_path.is_file():
        record = _read_json(inputs_path)
        if isinstance(record, dict) and record.get("materials_schema") == v2.MATERIALS_SCHEMA:
            return _package_v2(project, mapping_path)
    if mapping_path is not None:
        raise source.AuthoringError("--mapping is only supported for v2 candidates.")
    return _package_v1(project)


def report(project, materials_paths=None):
    """Dispatch to the v2 report when the candidate or drafts declare v2."""
    if materials_paths is not None:
        selectors = ([materials_paths] if isinstance(materials_paths, (str, Path))
                     else list(materials_paths))
        try:
            drafts = v2.read_drafts(selectors)
        except source.AuthoringError:
            assembled = v2.load_assembled(project)
            if isinstance(assembled, dict) and assembled.get("schema") == "module-author-materials/1":
                raise source.AuthoringError("--materials is only supported for v2 candidates.")
            return _report_v2(project, selectors)
        if v2.draft_version(drafts) == 2:
            return _report_v2(project, selectors)
        raise source.AuthoringError("--materials is only supported for v2 candidates.")
    assembled = v2.load_assembled(project)
    if assembled is not None and assembled.get("materials_schema") == v2.MATERIALS_SCHEMA:
        return _report_v2(project)
    inputs_path = source.project_path(project, "records/authoring-inputs.json")
    if inputs_path.is_file():
        record = _read_json(inputs_path)
        if isinstance(record, dict) and record.get("materials_schema") == v2.MATERIALS_SCHEMA:
            return _report_v2(project)
    return _report_v1(project)
