"""Read-only verification runner for the sealed BP-A contract domain."""
from __future__ import annotations

from jsonschema import Draft202012Validator
from . import CONTRACT_VERSION

from .validator import ROOT, Issue, load_schema, read_json, rules_pin, validate_bundle, validate_document


def verify_fixtures():
    valid = read_json(ROOT / "fixtures/bp_a/valid.json")
    invalid = read_json(ROOT / "fixtures/bp_a/invalid.json")
    bundles = read_json(ROOT / "fixtures/bp_a/bundles.json")
    content_cases = read_json(ROOT / "fixtures/bp_a/content-contexts.json")
    failures = []
    for case_id, document in valid.items():
        issues = validate_document(document)
        if issues:
            failures.append({"case_id": case_id, "issues": [i.as_dict() for i in issues]})
    for case in invalid:
        issues = validate_document(case["document"])
        if not set(case["expected_codes"]) <= {i.code for i in issues}:
            failures.append({"case_id": case["case_id"], "expected_codes": case["expected_codes"], "issues": [i.as_dict() for i in issues]})
    for case in bundles:
        issues = validate_bundle(case["documents"])
        if (not case["expected_codes"] and issues) or not set(case["expected_codes"]) <= {i.code for i in issues}:
            failures.append({"case_id": case["case_id"], "expected_codes": case["expected_codes"], "issues": [i.as_dict() for i in issues]})
    for case in content_cases:
        issues = validate_bundle(case["documents"], installed_content=case["installed_content"])
        if (not case["expected_codes"] and issues) or not set(case["expected_codes"]) <= {i.code for i in issues}:
            failures.append({"case_id": case["case_id"], "expected_codes": case["expected_codes"], "issues": [i.as_dict() for i in issues]})
    cards = read_json(ROOT / "fixtures/bp_a/cards.json")
    for card in cards.values():
        if not isinstance(card, dict):
            continue
        docs = card.get("budget_snapshots", [])+card.get("event_snapshots", [])
        if "snapshot" in card:
            docs.append(card["snapshot"])
        for document in docs:
            failures.extend({"case_id": "stage_card", "issues": [i.as_dict()]} for i in validate_document(document))
    cost_cases = read_json(ROOT / "fixtures/bp_a/costs.json")
    span_cases = read_json(ROOT / "fixtures/bp_a/path-costs.json")
    for case in [*cost_cases, *span_cases]:
        issues = validate_bundle(case["documents"], installed_content=case["installed_content"], cost_contexts=case["cost_contexts"])
        if (not case["expected_codes"] and issues) or not set(case["expected_codes"]) <= {i.code for i in issues}:
            failures.append({"case_id": case["case_id"], "expected_codes": case["expected_codes"], "issues": [i.as_dict() for i in issues]})
    return {"ok": not failures, "valid_documents": len(valid), "invalid_documents_rejected": len(invalid),
            "bundle_cases": len(bundles), "cost_bundle_cases": len(cost_cases), "span_bundle_cases": len(span_cases), "content_context_cases": len(content_cases), "stage_cards": 3, "failures": failures}


def check_contract():
    from .baseline import verify_baseline

    schema = load_schema()
    Draft202012Validator.check_schema(schema)
    fixtures = verify_fixtures()
    baseline = verify_baseline()
    return {"ok": fixtures["ok"] and baseline["ok"], "contract_version": CONTRACT_VERSION,
            "document_kinds": len(schema["oneOf"]), "rules_pin": rules_pin(),
            "rules_pin_role": "contract_demo_only_not_for_new_game",
            "fixtures": fixtures, "baseline": baseline,
            "limits": "Contract/serialization validation only; no budget engine, geometry, Host integration or live proof."}
