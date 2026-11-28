"""Create a private authoring candidate for the current Stormwreck source chain.

This is a local wrapper around the existing source tools. It creates a fresh
envelope, snapshots its inputs, and leaves adoption and visual review to the
author. It does not mount a candidate or change the installed source or game.
"""
from __future__ import annotations

import argparse
import datetime as dt
import importlib.util
import json
import re
import shutil
import subprocess
import sys
import uuid
from collections import Counter
from pathlib import Path


VERSION = "stormwreck-author/1"
SOURCE_RELATIVE = Path("private/stormwreck-source")
SEED_FILES = (
    "manual-corrections.json",
    "source-manifest.json",
    "records/units.json",
    "records/visibility.json",
    "records/visibility-rules.json",
    "records/visibility-forbidden.json",
    "review/offline-cases.json",
    "review/leak-marker.txt",
)
RUNTIME_INPUTS = (
    "service/stormwreck_play/catalog_data.json",
    "service/stormwreck_play/traversal_data.json",
    "service/stormwreck_play/world_operation_sources.json",
    "service/stormwreck_play/provenance.json",
    "packs/stormwreck/manifest.json",
    "packs/stormwreck/worldbook.json",
)
AUTHOR_DOCS = (
    "docs/module-authoring/README.md",
    "docs/module-authoring/stormwreck-capabilities.md",
)
TOOLS = (
    "stormwreck_source_build.py",
    "stormwreck_source_index.py",
    "stormwreck_visibility_build.py",
    "stormwreck_source_assemble.py",
    "stormwreck_visibility_audit.py",
    "stormwreck_private_check.py",
)


class AuthorStop(Exception):
    """An author-visible stopping point, with partial output retained."""


def now() -> str:
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def new_run_id() -> str:
    return "stormwreck-" + dt.datetime.now().strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:8]


def load_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def copy_file(source: Path, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, destination)


def unit_file(source: Path, row: dict) -> Path:
    path = (source / row["path"]).resolve()
    if not path.is_relative_to((source / "canonical-units").resolve()) or not path.is_file():
        raise AuthorStop(f"种子单元文件缺失或路径不在 canonical-units：{row.get('unit_id')}")
    return path


def unit_body(path: Path) -> str:
    # Match the existing source reader; proof-status frontmatter is not prose.
    raw = path.read_text(encoding="utf-8")
    parts = raw.split("---\n", 2)
    body = parts[2] if len(parts) == 3 else raw
    return body[1:] if body.startswith("\n") else body


def preflight(release: Path, seed: Path, pdf: Path, report: dict) -> list[dict]:
    required = [pdf]
    required += [release / "scripts" / name for name in TOOLS]
    required += [release / name for name in (*RUNTIME_INPUTS, *AUTHOR_DOCS)]
    required += [seed / name for name in SEED_FILES]
    missing = [str(path) for path in required if not path.is_file()]
    if missing:
        raise AuthorStop("缺少必要输入或工具：\n" + "\n".join(missing))
    if pdf.suffix.lower() != ".pdf":
        raise AuthorStop("请明确选择当前 Stormwreck 版本的本机 PDF 文件。")
    if importlib.util.find_spec("fitz") is None:
        raise AuthorStop(
            "作者 Python 环境缺少 PyMuPDF。请用当前 Python 安装 "
            "scripts/requirements-source-build.txt，再重新生成新候选。"
        )
    if shutil.which("git") is None:
        raise AuthorStop("没有找到 Git；私有隔离检查需要本机 Git，请安装后重新打开入口。")

    units = load_json(seed / "records/units.json").get("units") or []
    cases = load_json(seed / "review/offline-cases.json").get("cases") or []
    terms = load_json(seed / "records/visibility-forbidden.json").get("terms") or []
    marker = (seed / "review/leak-marker.txt").read_text(encoding="utf-8").strip()
    profiles = load_json(seed / "records/visibility.json").get("units") or {}
    report["input_counts"] = {"seed_units": len(units), "seed_visibility_profiles": len(profiles),
                              "offline_cases": len(cases), "forbidden_terms": len(terms),
                              "isolation_marker_present": bool(marker)}
    for label, value in (("来源单元", units), ("离线装配用例", cases),
                         ("禁公开短语", terms), ("隔离 marker", marker), ("可见性种子", profiles)):
        if not value:
            raise AuthorStop(f"必要输入为空：{label}。保留停点，补齐输入后使用新候选目录。")
    if any(not isinstance(term, str) or not term.strip() for term in terms):
        raise AuthorStop("禁公开短语含空值；请先补正该私有输入，再生成新候选。")
    for name in ("manual-corrections.json", "records/visibility-rules.json", "source-manifest.json"):
        load_json(seed / name)
    for row in units:
        unit_file(seed, row)
    return units


def prepare_inputs(release: Path, seed: Path, candidate: Path, units: list[dict], report: dict) -> None:
    source = candidate / SOURCE_RELATIVE
    snapshot = candidate / "inputs/source-seed"
    for name in SEED_FILES:
        copy_file(seed / name, snapshot / name)
    for row in units:
        copy_file(unit_file(seed, row), snapshot / row["path"])
    for name in ("manual-corrections.json", "records/visibility-rules.json",
                 "records/visibility-forbidden.json", "review/offline-cases.json", "review/leak-marker.txt"):
        copy_file(snapshot / name, source / name)
    # Keep the inherited split separate. Only a matching rebuild may expose it
    # as visibility.json for candidate checks. The draft is never promoted.
    copy_file(snapshot / "records/visibility.json", source / "records/visibility.seed.json")
    for name in RUNTIME_INPUTS:
        copy_file(release / name, candidate / "inputs/runtime" / name)
    for name in AUTHOR_DOCS:
        copy_file(release / name, candidate / name)
    history = load_json(snapshot / "source-manifest.json")
    report["historical_visual_review"] = {
        "origin": "inputs/source-seed/source-manifest.json",
        "status": "historical_only_not_current_review",
        **(history.get("visual_review") or {}),
    }
    report["input_snapshot"] = {
        "source_seed": "inputs/source-seed",
        "runtime": "inputs/runtime",
        "documents": list(AUTHOR_DOCS),
        "pdf": "explicit_local_input_not_copied",
    }
    revision = subprocess.run(["git", "rev-parse", "HEAD"], cwd=release,
                              capture_output=True, text=True, encoding="utf-8", errors="replace")
    report["identity"]["release_head"] = revision.stdout.strip() if revision.returncode == 0 else None
    write_json(candidate / "inputs/identity.json", report["identity"])


def run_tool(release: Path, candidate: Path, report: dict, name: str, tool: str,
             arguments: list[str], *, stdout_json: Path | None = None) -> None:
    command = [sys.executable, "-X", "utf8", str(release / "scripts" / tool), *map(str, arguments)]
    ordinal = len(report["steps"]) + 1
    relative = f"logs/{ordinal:02d}-{name}.log"
    row = {"name": name, "status": "running", "command": command,
           "started": now(), "log": relative}
    report["steps"].append(row)
    print(f"[{ordinal}] {name}", flush=True)
    write_reports(candidate, report)
    log = candidate / relative
    log.parent.mkdir(parents=True, exist_ok=True)
    try:
        completed = subprocess.run(command, cwd=release, capture_output=True, text=True,
                                   encoding="utf-8", errors="replace")
    except OSError as exc:
        row.update(status="failed", finished=now())
        log.write_text(str(exc) + "\n", encoding="utf-8")
        raise AuthorStop(f"{name} 未能启动；请查看 {relative}。") from exc
    log.write_text("STDOUT\n" + completed.stdout + "\nSTDERR\n" + completed.stderr,
                   encoding="utf-8")
    row.update({"returncode": completed.returncode, "finished": now(),
                "status": "passed" if completed.returncode == 0 else "failed"})
    if stdout_json is not None:
        try:
            write_json(stdout_json, json.loads(completed.stdout))
        except json.JSONDecodeError:
            row["status"] = "failed"
            raise AuthorStop(f"{name} 没有返回可读检查报告；请查看 {relative}。")
    if completed.returncode != 0:
        raise AuthorStop(f"{name} 返回失败（{completed.returncode}）；请查看 {relative}。")


def compare_seed(candidate: Path, report: dict) -> None:
    source = candidate / SOURCE_RELATIVE
    snapshot = candidate / "inputs/source-seed"
    previous = {row["unit_id"]: row for row in load_json(snapshot / "records/units.json")["units"]}
    current = {row["unit_id"]: row for row in load_json(source / "records/units.json")["units"]}
    added, removed = sorted(current.keys() - previous.keys()), sorted(previous.keys() - current.keys())
    changed = []
    for uid in sorted(previous.keys() & current.keys()):
        old, new = previous[uid], current[uid]
        same_segmentation = all(old.get(key) == new.get(key) for key in
                                ("path", "heading", "heading_normalized", "page_start", "page_end", "part"))
        if not same_segmentation or unit_body(unit_file(snapshot, old)) != unit_body(unit_file(source, new)):
            changed.append(uid)
    report["seed_compatibility"] = {
        "status": "matches_rebuilt_prose_and_segmentation" if not (added or removed or changed)
        else "pending_author_review",
        "comparison": "direct_prose_and_segmentation_comparison_no_runtime_hash_lock",
        "added_units": added, "removed_units": removed, "changed_units": changed,
        "inherited_visibility": "private/stormwreck-source/records/visibility.seed.json",
        "draft_adopted": False,
    }
    write_json(source / "review/seed-compatibility.json", report["seed_compatibility"])
    if added or removed or changed:
        raise AuthorStop("新正文或分段与沿用种子不一致，需人工审定；已停止依赖旧切分的草稿、装配和公开投影检查。")
    copy_file(source / "records/visibility.seed.json", source / "records/visibility.json")


def collect_counts(candidate: Path, report: dict) -> None:
    source = candidate / SOURCE_RELATIVE
    counts = {}
    manifest = source / "source-manifest.json"
    if manifest.is_file():
        data = load_json(manifest)
        counts.update(data.get("counts") or {})
        counts["current_visual_reviewed_pages"] = len((data.get("visual_review") or {}).get("pages") or [])
        counts["current_visual_reviewed_units"] = (data.get("visual_review") or {}).get("units", 0)
    ledger = source / "records/units.json"
    if ledger.is_file():
        units = load_json(ledger).get("units") or []
        counts["units"] = len(units)
        counts["proof_status"] = dict(Counter(row.get("proof_status", "unknown") for row in units))
        counts["units_with_quality_flags"] = sum(bool(row.get("quality_flags")) for row in units)
    for filename, key in (("records/index-gaps.json", "index_gaps"),
                          ("manual-unapplied.json", "manual_unapplied_rules")):
        path = source / filename
        if path.is_file():
            data = load_json(path)
            counts[key] = len(data.get("gaps" if key == "index_gaps" else "rules") or [])
    toc = source / "records/toc-coverage.json"
    if toc.is_file():
        data = load_json(toc)
        counts["toc_entries"] = len(data.get("entries") or [])
        counts["toc_covered"] = data.get("covered")
        counts["toc_missing"] = len(data.get("missing") or [])
    assembled = source / "review/offline-assembly.json"
    if assembled.is_file():
        cases = load_json(assembled).get("cases") or []
        counts["assembly_cases"] = len(cases)
        counts["assembly_cases_passed"] = sum(row.get("ok") is True for row in cases)
    visibility = source / "review/visibility-audit.json"
    if visibility.is_file():
        data = load_json(visibility)
        counts["public_projection_units"] = data.get("public_units")
        counts["public_projection_forbidden_hits"] = len(data.get("hits") or [])
    report["current_counts"] = counts


def write_reports(candidate: Path, report: dict) -> None:
    report["updated"] = now()
    write_json(candidate / "author-report.json", report)
    counts = report.get("current_counts") or {}
    historical = report.get("historical_visual_review") or {}
    lines = ["# Stormwreck 作者候选 · 本轮报告", "", f"- 状态：`{report['status']}`",
             f"- 生成：`{report['generation_status']}`", f"- 候选：`{candidate}`",
             f"- 输入 PDF：`{report['identity']['selected_pdf']}`",
             f"- 沿用种子：`{report['identity']['source_seed']}`",
             f"- 发行版本／根：`{report['identity'].get('release_head') or '尚未读取版本'}`／`{report['identity']['release_root']}`",
             "- 原文目检：待完成；真人验收：待完成。", "- 本入口只生成候选；采用与现用接入另行进行。", "",
             "## 本轮实读结果", ""]
    for key, label in (("pages", "提取页数"), ("units", "原文单元"), ("index_gaps", "索引缺口"),
                       ("toc_missing", "目录定位缺口"), ("corrections", "校订记录"),
                       ("manual_unapplied_rules", "未匹配的沿用校订规则"),
                       ("current_visual_reviewed_pages", "本轮已目检页数"),
                       ("current_visual_reviewed_units", "本轮已目检单元数"),
                       ("assembly_cases", "实际装配用例"), ("assembly_cases_passed", "通过的装配用例"),
                       ("public_projection_forbidden_hits", "公开投影中命中的禁公开短语")):
        lines.append(f"- {label}：{counts.get(key, '尚未产生')}。")
    historical_pages = len(historical["pages"]) if "pages" in historical else "未读取"
    lines += ["",
             "## 沿用输入与历史目检", "", "- 历史记录只供追溯，不计为本轮目检。",
             f"- 历史已目检页数：{historical_pages}；单元数：{historical.get('units', '未读取')}。",
             "- 原可见性种子：`private/stormwreck-source/records/visibility.seed.json`。",
             "- 正文与分段对照通过后，`visibility.json` 才供候选检查；草稿 `visibility.draft.json` 单独保存。",
             f"- 种子状态：`{(report.get('seed_compatibility') or {}).get('status', 'not_run')}`。", "",
             "## 本轮自动检查", "", "| 检查 | 结果 |", "|---|---|"]
    labels = {"assembly": "离线装配", "visibility_audit": "公开投影审计",
              "isolation_candidate": "候选隔离", "isolation_release": "实际发行隔离",
              "source_wiring_tests": "来源与接线测试", "pack_validator": "现有模组包校验"}
    states = {"not_run": "未执行", "not_run_by_wrapper": "由独立窗口执行", "running": "执行中",
              "passed": "通过", "failed": "失败"}
    for name, status in report["automatic_checks"].items():
        lines.append(f"| {labels.get(name, name)} | {states.get(status, status)} |")
    lines += ["", "来源/接线测试与 pack validator 由独立检查窗口执行，本入口不把它们记为已通过。", "",
              "## 私有隔离范围", ""]
    for scope, data in report.get("isolation", {}).items():
        lines.append(f"- {scope}：`{data['app_dist_status']}`；检查报告 `{data['report']}`。")
    lines += ["", "候选没有 app/dist 时，该项只说明未有产物；实际发行根的隔离结果单列。", "",
              "## 停点与日志", ""]
    lines.append(report.get("failure") or "本轮尚无失败停点。请按逐步状态判断已完成范围。")
    for row in report["steps"]:
        lines.append(f"- `{row['name']}`：`{row['status']}`；日志 `{row['log']}`。")
    lines += ["", "完整输入、数量、身份、命令和状态见 `author-report.json`。", ""]
    (candidate / "author-report.md").write_text("\n".join(lines), encoding="utf-8")
    (candidate / "README.md").write_text(
        "# Stormwreck 本机作者候选\n\n"
        "先打开 [本轮报告](author-report.md)，再看 [作者入口说明](docs/module-authoring/README.md)"
        "与 [能力与缺项](docs/module-authoring/stormwreck-capabilities.md)。\n\n"
        "本候选用于保真来源与可见性复核，保留在 private 中。正式来源与存档继续使用原位置。\n\n"
        "- `private/stormwreck-source/`：本轮 raw、canonical、coverage、校订、索引与检查输出。\n"
        "- `inputs/source-seed/`：旧种子与历史目检快照；不是本轮检查结果。\n"
        "- `inputs/runtime/`：本轮索引采用的现有内容/身份快照。\n"
        "- `logs/`：本轮原工具输出；失败停点也保留。\n\n"
        "原文目检、独立检查与真人验收的状态各自记录。候选文档中的代码路径相对发行仓；"
        "本封套不含完整游戏程序，也不会自动采用草稿或挂载候选。\n",
        encoding="utf-8",
    )


def generate(release: Path, seed: Path, pdf: Path, candidate: Path, report: dict) -> None:
    units = preflight(release, seed, pdf, report)
    prepare_inputs(release, seed, candidate, units, report)
    source = candidate / SOURCE_RELATIVE
    records, review = source / "records", source / "review"
    inputs = candidate / "inputs/runtime"
    run_tool(release, candidate, report, "build", "stormwreck_source_build.py",
             ["--pdf", pdf, "--out", source])
    collect_counts(candidate, report)
    run_tool(release, candidate, report, "index", "stormwreck_source_index.py", [
        "--source", source, "--catalog", inputs / RUNTIME_INPUTS[0],
        "--traversal", inputs / RUNTIME_INPUTS[1], "--operations", inputs / RUNTIME_INPUTS[2],
        "--worldbook", inputs / RUNTIME_INPUTS[5], "--out", records,
    ])
    collect_counts(candidate, report)
    compare_seed(candidate, report)
    run_tool(release, candidate, report, "visibility-draft", "stormwreck_visibility_build.py", [
        "--source", source, "--rules", records / "visibility-rules.json",
        "--out", records / "visibility.draft.json", "--audit", records / "visibility-draft-audit.json",
    ])
    for name, script, arguments in (
        ("assembly", "stormwreck_source_assemble.py", ["--repo-root", candidate,
         "--cases", review / "offline-cases.json", "--out", review / "offline-assembly.json"]),
        ("visibility_audit", "stormwreck_visibility_audit.py", ["--repo-root", candidate,
         "--forbidden", records / "visibility-forbidden.json", "--out", review / "visibility-audit.json"]),
    ):
        report["automatic_checks"][name] = "running"
        try:
            run_tool(release, candidate, report, name, script, arguments)
        except (AuthorStop, OSError):
            report["automatic_checks"][name] = "failed"
            raise
        report["automatic_checks"][name] = "passed"
    for scope, checked_root in (("candidate", candidate), ("release", release)):
        relative = f"private/stormwreck-source/review/private-isolation-{scope}.json"
        dist_present = (checked_root / "app/dist").is_dir()
        report["isolation"][scope] = {
            "repo_root": str(checked_root), "app_dist_present": dist_present,
            "app_dist_status": "present_check_pending" if dist_present else "not_present_not_covered",
            "report": relative,
        }
        name = "isolation_" + scope
        report["automatic_checks"][name] = "running"
        try:
            run_tool(release, candidate, report, name, "stormwreck_private_check.py", [
                "--repo-root", checked_root, "--marker-file", review / "leak-marker.txt",
            ], stdout_json=candidate / relative)
        except (AuthorStop, OSError):
            report["automatic_checks"][name] = "failed"
            if dist_present:
                report["isolation"][scope]["app_dist_status"] = "present_check_failed_or_incomplete"
            raise
        report["automatic_checks"][name] = "passed"
        if dist_present:
            report["isolation"][scope]["app_dist_status"] = "present_marker_scan_passed"
    collect_counts(candidate, report)
    report.update(status="generated_pending_review", generation_status="complete")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="为当前 Stormwreck 版本生成独立私有作者候选；原目录保持只读。")
    parser.add_argument("--pdf", type=Path, required=True, help="明确选择的本机 Stormwreck PDF")
    parser.add_argument("--run-id", help="新候选目录名；省略时自动生成")
    parser.add_argument("--seed-source", type=Path, help="明确指定作者种子；默认是发行根 private/stormwreck-source")
    args = parser.parse_args(argv)
    release = Path(__file__).resolve().parents[1]
    seed = (args.seed_source or release / SOURCE_RELATIVE).resolve()
    pdf = args.pdf.resolve()
    requested_id = args.run_id or new_run_id()
    candidate_parent = release / "private/module-authoring-candidates"
    problem = None
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}", requested_id):
        problem = "候选名称请用 1–80 个英文字母、数字、点、下划线或连字符，并以字母或数字开头。"
        run_id = new_run_id() + "-stopped"
    else:
        run_id = requested_id
    candidate = candidate_parent / run_id
    if candidate.exists():
        problem = f"候选目录已存在，保留原文件并拒绝覆盖：{candidate}"
        candidate = candidate_parent / (run_id + "-stopped-" + uuid.uuid4().hex[:8])
    report = {
        "schema": VERSION, "status": "running", "generation_status": "incomplete", "started": now(),
        "identity": {"release_root": str(release), "wrapper": VERSION, "python": sys.version,
                     "python_executable": sys.executable, "selected_pdf": str(pdf), "source_seed": str(seed),
                     "requested_run_id": requested_id, "candidate_root": str(candidate)},
        "automatic_checks": {"assembly": "not_run", "visibility_audit": "not_run",
                             "isolation_candidate": "not_run", "isolation_release": "not_run",
                             "source_wiring_tests": "not_run_by_wrapper", "pack_validator": "not_run_by_wrapper"},
        "human_review": {"source_visual_review": "pending", "human_acceptance": "pending"},
        "current_counts": {}, "historical_visual_review": {}, "seed_compatibility": {"status": "not_run"},
        "isolation": {}, "steps": [], "failure": None,
    }
    candidate_created = False
    try:
        candidate.mkdir(parents=True, exist_ok=False)
        candidate_created = True
        write_reports(candidate, report)
        if problem:
            raise AuthorStop(problem)
        generate(release, seed, pdf, candidate, report)
    except (AuthorStop, OSError, ValueError, KeyError, TypeError, AttributeError, ImportError) as exc:
        report.update(status="stopped_pending_author_review", failure=str(exc), finished=now())
        if candidate_created:
            try:
                collect_counts(candidate, report)
                write_reports(candidate, report)
            except (OSError, ValueError, KeyError, TypeError):
                print("报告保存未完成，请保留终端中的停点和候选路径。", file=sys.stderr)
        print(f"作者流程已停止：{exc}", file=sys.stderr)
        if candidate_created:
            print(f"请打开 {candidate / 'author-report.md'}", file=sys.stderr)
        else:
            print(f"候选目录未能创建，停点保留在本终端：{candidate}", file=sys.stderr)
        return 1
    report["finished"] = now()
    write_reports(candidate, report)
    print("候选材料已生成；自动检查完成，原文目检／真人验收待完成。")
    print(f"请打开 {candidate / 'author-report.md'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
