"""One discoverable CLI for local module-authoring/1 candidates."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import module_author_source as source


class _ArgumentParser(argparse.ArgumentParser):
    def error(self, message):
        raise source.AuthoringError(f"{message}; use the command's --help for its parameters.")


def _csv(value: str) -> tuple:
    return tuple(part.strip() for part in value.split(",") if part.strip())


def _assets(value: str) -> tuple:
    selected = _csv(value)
    if any(kind not in source.ASSET_KINDS for kind in selected):
        raise argparse.ArgumentTypeError("Choose comma-separated map,npc,unique-monster categories.")
    return selected


def _parser() -> argparse.ArgumentParser:
    parser = _ArgumentParser(
        description="Create and inspect local module candidates from explicit originals; no models or game calls."
    )
    commands = parser.add_subparsers(dest="command", required=True)

    ingest = commands.add_parser("ingest", help="Capture PDF/UTF-8 originals in a new candidate directory.")
    ingest.add_argument("--source", action="append", required=True, help="Original PDF, .md or .txt; repeat for multiple originals.")
    ingest.add_argument("--module-id", required=True, help="Lowercase, hyphen-separated module identity.")
    ingest.add_argument("--out", required=True, help="New candidate directory; an existing directory is refused.")
    for name in ("title", "language", "rules-version", "source-version"):
        ingest.add_argument(f"--{name}", help="Explicit metadata; omitted values remain unknown.")
    ingest.add_argument("--assets", type=_assets, default=(),
                        help="Independent export categories: map,npc,unique-monster. All default to unselected.")

    read = commands.add_parser("read", help="Navigate raw originals, read physical pages, or locate an exact phrase.")
    read.add_argument("--project", required=True)
    read.add_argument("--source-id", help="Exact source id; required for page reads with multiple sources.")
    selection = read.add_mutually_exclusive_group()
    selection.add_argument("--pages", help="Physical pages, such as 1-8 or 1,3-5; UTF-8 files use page 1.")
    selection.add_argument("--find", help="Exact phrase; returns source character ranges and raw context.")
    read.add_argument("--max-chars", type=int, default=24000, help="Returned raw-text budget.")
    read.add_argument("--cursor", help="Returned block_id:offset; preserve the same source/pages/find selection.")

    render = commands.add_parser("render", help="Render one original PDF page for review, with any art options.")
    render.add_argument("--project", required=True)
    render.add_argument("--source-id", required=True)
    render.add_argument("--page", type=int, required=True)
    render.add_argument("--out", help="PNG path inside the candidate; defaults to review/page-images/.")

    assemble = commands.add_parser("assemble", help="Assemble MA/1 chapter drafts or a v2 draft set from source refs.")
    assemble.add_argument("--project", required=True)
    assemble.add_argument("--materials", action="append", required=True,
                          help="Chapter JSON or directory of chapter JSON files; repeat to combine inputs.")

    preview = commands.add_parser("preview", help="Preview exact units/entities/bindings through public, GM or personal visibility.")
    preview.add_argument("--project", required=True)
    preview.add_argument("--entities", type=_csv, default=(), help="Comma-separated exact entity IDs.")
    preview.add_argument("--bindings", type=_csv, default=(), help="Comma-separated exact read-binding IDs.")
    preview.add_argument("--units", type=_csv, default=(), help="Comma-separated exact GM unit IDs.")
    preview.add_argument("--view", required=True, choices=("public", "gm", "character"))
    preview.add_argument("--character-id", help="Exact character ID for the character view.")
    preview.add_argument("--facts", help="Local JSON file or JSON object containing shared/by_character fact IDs.")
    preview.add_argument("--max-chars", type=int, default=60000, help="Whole-group text budget; required groups are not cut in half.")
    preview.add_argument("--version", type=int, choices=(1, 2), help="Assert the material version; omitted means detect.")

    assets = commands.add_parser("assets", help="Export explicit assembled asset requests in selected categories only.")
    assets.add_argument("--project", required=True)

    check = commands.add_parser("check", help="Compare materials with independently authored source inventory and cases.")
    check.add_argument("--project", required=True)
    check.add_argument("--expectations", required=True, help="Independent module-author-expectations/1 JSON file.")

    package = commands.add_parser("package", help="Build a source-backed pack candidate or concrete pack gaps; does not install.")
    package.add_argument("--project", required=True)
    package.add_argument("--mapping", help="Explicit five-file mapping for a v2 candidate.")

    report = commands.add_parser("report", help="Rebuild the author entry with separate source, material and runtime states.")
    report.add_argument("--project", required=True)
    report.add_argument("--materials", action="append",
                        help="Declare the current draft set; repeat to combine files or directories.")

    schema = commands.add_parser("schema", help="Read the materials format and locate the agent authoring workflow.")
    schema.add_argument("--version", type=int, choices=(1, 2), default=2,
                        help="Material contract version; defaults to current v2.")
    return parser


def _facts(argument):
    if argument is None:
        return None
    text = argument if argument.lstrip().startswith("{") else Path(argument).expanduser().read_bytes().decode("utf-8")
    value = json.loads(text)
    if not isinstance(value, dict):
        raise source.AuthoringError("facts must be a JSON object with shared/by_character lists.")
    return value


def _dispatch(args) -> dict:
    if args.command == "ingest":
        return source.ingest(
            args.source, args.module_id, args.out, title=args.title, language=args.language,
            rules_version=args.rules_version, source_version=args.source_version, assets=args.assets,
        )
    if args.command == "read":
        return source.read_source(args.project, source_id=args.source_id, pages=args.pages,
                                  find=args.find, max_chars=args.max_chars, cursor=args.cursor)
    if args.command == "render":
        return source.render_page(args.project, args.source_id, args.page, out=args.out)
    if args.command in ("assemble", "preview"):
        import module_author_materials as materials
        if args.command == "assemble":
            return materials.assemble(args.project, args.materials)
        return materials.preview(args.project, entity_ids=args.entities, unit_ids=args.units,
                                 binding_ids=args.bindings, view=args.view,
                                 character_id=args.character_id,
                                 facts=_facts(args.facts), max_chars=args.max_chars,
                                 version=args.version)
    if args.command == "assets":
        metadata = source.load_project(args.project)
        if not any(metadata["asset_options"].values()):
            return source.export_assets(args.project, [])
        path = source.project_path(args.project, "records/materials.json")
        requests = []
        if path.is_file():
            value = json.loads(path.read_bytes().decode("utf-8"))
            if not isinstance(value, dict):
                raise source.AuthoringError("Assembled materials must be a JSON object.")
            requests = value.get("assets", [])
        return source.export_assets(args.project, requests)
    if args.command in ("check", "package", "report"):
        import module_author_delivery as delivery
        if args.command == "check":
            return delivery.check(args.project, args.expectations)
        if args.command == "package":
            return delivery.package(args.project, mapping_path=args.mapping)
        return delivery.report(args.project, materials_paths=args.materials)
    if args.command == "schema":
        docs = Path(__file__).resolve().parents[1] / "docs" / "module-authoring"
        if args.version == 2:
            root = docs / "v2"
            path = root / "materials-format.schema.json"
            return {
                "ok": True, "status": "schema", "version": 2, "exit_code": 0,
                "errors": [], "pending": [], "withheld": [], "missing": [],
                "schema": json.loads(path.read_bytes().decode("utf-8")),
                "output": {
                    "schema": str(path),
                    "workflow": str(root / "workflow.md"),
                    "information_processing": str(root / "information-processing.md"),
                    "materials": str(root / "materials.md"),
                    "mechanism_vocabulary": str(root / "mechanism-vocabulary.md"),
                    "acceptance": str(root / "acceptance.md"),
                    "implementation_contract": str(root / "implementation-contract.md"),
                    "examples": str(root / "examples"),
                },
                "next_actions": [
                    "Read information-processing.md and workflow.md before authoring a selected sample.",
                    "Use the implementation contract for command and receipt behavior.",
                ],
            }
        path = docs / "materials-format.json"
        return {
            "ok": True, "status": "schema", "version": 1, "exit_code": 0,
            "errors": [], "pending": [], "withheld": [], "missing": [],
            "schema": json.loads(path.read_bytes().decode("utf-8")),
            "output": {"schema": str(path), "workflow": str(docs / "new-module-workflow.md")},
            "next_actions": ["Read the workflow before authoring source-backed chapter materials."],
        }
    raise source.AuthoringError(f"Unknown command: {args.command}")


def main(argv=None) -> int:
    args = None
    try:
        args = _parser().parse_args(argv)
        result = _dispatch(args)
        if not isinstance(result, dict):
            raise source.AuthoringError("Authoring operation did not return its JSON result.")
        exit_code = result.get("exit_code")
        if exit_code not in (0, 2, 3):
            if args.command in ("check", "package"):
                exit_code = 0 if result.get("ok") and not result.get("pending") else 3
            else:
                exit_code = 0 if result.get("ok", True) else 2
    except Exception as exc:
        command = args.command if args else None
        result = {
            "ok": False, "status": "error", "command": command,
            "detail": str(exc),
            "errors": [{"code": "input_error", "path": command or "command",
                        "detail": str(exc)}],
            "pending": [], "withheld": [], "missing": [],
            "next_actions": ["Correct the named input or missing prerequisite, then repeat this operation."],
        }
        exit_code = 2
    result["exit_code"] = exit_code
    result.setdefault("output", {})
    result.setdefault("errors", [])
    result.setdefault("missing", [])
    result.setdefault("pending", [])
    result.setdefault("withheld", [])
    result.setdefault("next_actions", [])
    print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
    return exit_code


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
