"""Agent-facing CLI: discover, select an exact pack, check, then inspect/review."""
import argparse
import json
from pathlib import Path
import sys
import unittest

from ..validator import read_json
from . import BP_A_BASELINE
from .catalogue import OUTPUT, write_catalogue, build_catalogue
from .coverage import build_coverage, write_coverage
from .loader import build_pack, load_pack, PackError, HERE
from .resources import BudgetError

EVIDENCE = HERE.parent / "evidence/bp_b"


def emit(value):
    print(json.dumps(value, ensure_ascii=False, indent=2))


def parser():
    root = argparse.ArgumentParser(prog="python -B -m service.combat_rules.bp_b",
        description="Isolated rules/content/budget services. No Host, live bridge or model. Pack checks require an external content pin.")
    commands = root.add_subparsers(dest="command", required=True)
    commands.add_parser("build-pack", help="Development only: create/load an immutable content-addressed pack; never overwrites existing content")
    inv = commands.add_parser("catalogue", help="Read all ten explicit source libraries; names never deduplicate occurrences")
    inv.add_argument("--write", action="store_true", help="Write source-occurrences-v1.json and data-issues-v1.json inside BP-B data")
    for command, help_text in (("check", "Verify approved BP-A identity and real pack/implementation/source bytes"),
                               ("inspect", "Inspect installed definitions/status; no missing resolver becomes executable"),
                               ("fingerprint", "Read exact BP-B review-candidate files/content hash; never reseals BP-A"),
                               ("coverage", "Generate sole per-occurrence support ledger from catalogue + exact pack"),
                               ("review", "Run all base matrix budget cases and readable combination cards; not live verification")):
        sub = commands.add_parser(command, help=help_text)
        sub.add_argument("--pack", required=True, type=Path, help="Immutable pack directory returned by build-pack")
        sub.add_argument("--content-pin", required=True, help="Exact sha256 from approved selection/save; not directory self-signature or demo pin")
        if command == "inspect":
            sub.add_argument("--definition", help="Exact definition_id; omit to list actually implemented pure budget entries")
        if command in ("coverage", "review"):
            sub.add_argument("--write", action="store_true", help="Write generated BP-B-only evidence/data; never edits approved BP-A")
    commands.add_parser("selftest", help="Run BP-B isolated unittest only; external full repository/live tests are not invoked")
    return root


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        if args.command == "build-pack":
            pack = build_pack()
            emit({"status": "development_candidate_not_independent_approval", "pack": str(pack.directory), "rules": pack.pin,
                  "definition_count": len(pack.definitions), "bp_a_approved_baseline": BP_A_BASELINE})
        elif args.command == "catalogue":
            catalogue, issues = write_catalogue() if args.write else build_catalogue()
            emit({"catalogue_fingerprint": catalogue["catalogue_fingerprint"], "counts": catalogue["counts"],
                  "occurrences": len(catalogue["occurrences"]), "data_issues": len(issues["issues"]), "written": args.write,
                  "output": str(OUTPUT) if args.write else None})
        elif args.command == "selftest":
            suite = unittest.defaultTestLoader.loadTestsFromNames(("service.combat_rules.bp_b.tests.test_bp_b", "service.combat_rules.bp_b.tests.test_path_costs"))
            result = unittest.TextTestRunner(verbosity=1).run(suite)
            return 0 if result.wasSuccessful() else 1
        else:
            pack = load_pack(args.pack, expected_content_fingerprint=args.content_pin)
            if args.command == "check":
                emit({"ok": True, "rules": pack.pin, "bp_a_approved_baseline": BP_A_BASELINE,
                      "definitions": len(pack.definitions), "physical_artifacts": len(pack.installation["active"]["dependencies"])})
            elif args.command == "fingerprint":
                from .fingerprint import candidate_snapshot
                snapshot = candidate_snapshot(pack)
                emit({"candidate_fingerprint": snapshot["candidate_fingerprint"], "file_count": len(snapshot["files"]),
                      "rules": snapshot["rules"], "stage": snapshot["stage"]})
            elif args.command == "inspect":
                if args.definition:
                    emit({"definition": pack.definition(args.definition), "budget_policy": pack.policy(args.definition)})
                else:
                    emit({"pure_budget_available": [{"definition_id": k, "name": d["display_name"]} for k, d in pack.definitions.items() if d["status"]["entry"] == "available"],
                          "other_definitions": "Retained but unavailable; inspect exact ID or generated coverage"})
            elif args.command == "coverage":
                catalogue = read_json(OUTPUT / "source-occurrences-v1.json")
                coverage = write_coverage(catalogue, pack) if args.write else build_coverage(catalogue, pack)
                emit({"coverage_fingerprint": coverage["coverage_fingerprint"], "counts": coverage["counts"], "written": args.write})
            elif args.command == "review":
                from .verification import run_matrix, run_scenarios
                from .report import write_report
                matrix = run_matrix(pack); cards = run_scenarios(pack)
                output = None
                if args.write:
                    EVIDENCE.mkdir(parents=True, exist_ok=True)
                    (EVIDENCE / "matrix-results.json").write_text(json.dumps(matrix, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                    (EVIDENCE / "scenario-cards.json").write_text(json.dumps(cards, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                    output = write_report(pack, read_json(OUTPUT / "coverage-v1.json"), matrix, cards, EVIDENCE)
                emit({"ok": True, "matrix_cases": len(matrix["cases"]), "scenario_cards": len(cards),
                      "scope": matrix["scope"], "report": str(output) if output else None})
        return 0
    except (PackError, BudgetError) as exc:
        emit({"ok": False, "code": exc.code, "message": str(exc)})
        return 1
    except (OSError, ValueError, KeyError) as exc:
        emit({"ok": False, "code": "INVALID_INPUT_OR_MISSING_ARTIFACT", "message": str(exc), "help": "Use --help; build/select a pack and generate catalogue/coverage explicitly"})
        return 1


if __name__ == "__main__":
    sys.exit(main())
