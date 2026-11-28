"""Self-describing, read-only contract inspection and validation CLI."""
from __future__ import annotations

import argparse
import json
import sys


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -B -m service.combat_rules",
        description="Read-only BP-A contract tools. No game, model, server or dice are started; success=0, invalid=2.")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("check", help="Check schemas, fixtures and the exact frozen BP-A baseline.")
    commands.add_parser("fixtures", help="Validate legal/illegal and cross-object fixtures; no production I/O.")
    fingerprint_command = commands.add_parser("fingerprint", help="Verify and print the sealed baseline plus rule-content identity.")
    fingerprint_command.add_argument("--expected-baseline", help="Exact commander-approved sha256 identity; reject a different resealed package.")
    validate = commands.add_parser("validate", help="Validate one JSON document or a coherent bundle; unknown fields are errors.")
    validate.add_argument("path", help="UTF-8 JSON file containing one DTO (or an array with --bundle).")
    validate.add_argument("--bundle", action="store_true", help="Require cross-object identity, knowledge, continuation and ledger consistency.")
    validate.add_argument("--content-installation", help="Closed ContentInstallation JSON; required for installed mechanical-pack pins (default is fixture/demo context).")
    validate.add_argument("--trusted-cost-contexts", help="JSON array of BudgetContext projections from trusted engine/test inputs. Bundle-only; never accept this file from an action client.")
    costs = commands.add_parser("cost-cases", help="Run recomputed cost and one-use connection fixtures, optionally print one complete review case.")
    costs.add_argument("--case", help="Exact synthetic case ID (no --case lists names and expected results).")
    path_costs = commands.add_parser("path-cost-cases", help="Exact reached-cost examples: 20ft connection/middle6ft difficult. This is pricing proof, not geometry.")
    path_costs.add_argument("--case", default="connection.middle_difficult", help="Synthetic case ID; default connection.middle_difficult")
    path_costs.add_argument("--offset-u", type=int, help="Actual offset along its single segment, 1000u=1ft; default prints the stage examples")
    examples = commands.add_parser("examples", help="List available synthetic examples, optionally restricted to a DTO kind.")
    examples.add_argument("--kind", help="Exact DTO kind, such as SceneState or ActionReceipt.")
    example = commands.add_parser("example", help="Print one canonical synthetic DTO; use examples to discover case IDs.")
    example.add_argument("case_id")
    args = parser.parse_args(argv)
    from .validator import ROOT, read_json, rules_pin, validate_bundle, validate_document
    try:
        if args.command == "check":
            from .verify import check_contract
            output = check_contract()
        elif args.command == "fixtures":
            from .verify import verify_fixtures
            output = verify_fixtures()
        elif args.command == "fingerprint":
            from .baseline import verify_baseline
            output = verify_baseline(expected_fingerprint=args.expected_baseline) | {"rules_pin": rules_pin(), "rules_pin_role": "contract_demo_only_not_for_new_game"}
        elif args.command == "validate":
            document = read_json(args.path)
            installed = read_json(args.content_installation) if args.content_installation else None
            if args.trusted_cost_contexts and not args.bundle:
                parser.error("--trusted-cost-contexts requires --bundle; local shape checks cannot verify dynamic calculation")
            contexts = read_json(args.trusted_cost_contexts) if args.trusted_cost_contexts else None
            issues = validate_bundle(document, installed_content=installed, cost_contexts=contexts) if args.bundle else validate_document(document, installed_content=installed)
            output = {"ok": not issues, "issues": [i.as_dict() for i in issues]}
        elif args.command == "path-cost-cases":
            from .path_costs import path_prefix_cost
            cases = read_json(ROOT / "fixtures/bp_a/path-costs.json")
            selected = next((c for c in cases if c["case_id"] == args.case), None)
            if selected is None: parser.error("Unknown case; available: " + ", ".join(c["case_id"] for c in cases))
            path = next(d for d in selected["documents"] if d["kind"] == "BudgetContext")["path"]
            samples = selected["prefix_examples"] if args.offset_u is None else [{"offset_u": args.offset_u}]
            output = {"ok": True, "case_id": selected["case_id"], "role": selected["role"], "distance_u": path["distance_u"], "full_cost_u": path["movement_cost_u"],
                      "prefixes": [{"offset_u": sample["offset_u"], "paid_u": path_prefix_cost(path, 0, sample["offset_u"])} for sample in samples],
                      "rounding": "exact rational span sum then half away from zero, once per original segment"}
        elif args.command == "cost-cases":
            cases = read_json(ROOT / "fixtures/bp_a/costs.json")
            if args.case:
                selected = next((case for case in cases if case["case_id"] == args.case), None)
                if selected is None:
                    parser.error("Unknown cost case; run cost-cases to list names")
                output = selected
            else:
                results = []
                for case in cases:
                    issues = validate_bundle(case["documents"], cost_contexts=case["cost_contexts"], installed_content=case["installed_content"])
                    codes = sorted({issue.code for issue in issues})
                    results.append({"case_id": case["case_id"], "ok": (not issues if not case["expected_codes"] else set(case["expected_codes"]) <= set(codes)), "expected_codes": case["expected_codes"], "actual_codes": codes})
                output = {"ok": all(result["ok"] for result in results), "context_role": "synthetic_trusted_projection_only_not_game_authority", "cases": results}
        else:
            fixtures = read_json(ROOT / "fixtures/bp_a/valid.json")
            if args.command == "examples":
                kinds = sorted({d["kind"] for d in fixtures.values()})
                if args.kind is not None and args.kind not in kinds:
                    parser.error("--kind must be one of: "+", ".join(kinds))
                output = {"ok": True, "kinds": kinds, "case_ids": [key for key, doc in fixtures.items() if args.kind is None or doc["kind"] == args.kind]}
            else:
                if args.case_id not in fixtures:
                    parser.error("Unknown case_id; use examples to list valid names")
                output = fixtures[args.case_id]
        print(json.dumps(output, ensure_ascii=False, indent=2))
        return 0 if output.get("ok", True) else 2
    except (OSError, ValueError, TypeError, KeyError) as exc:
        print(json.dumps({"ok": False, "issues": [{"code": "INPUT_ERROR", "message": type(exc).__name__+": invalid or unreadable contract input"}]}))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
