"""Run offline source-assembly cases and write a private receipt report.

The cases file is private because it carries the expected source phrases.  The
script itself contains no book text.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from service import stormwreck_source as source


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo-root", default=".", type=Path)
    parser.add_argument("--cases", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    cases = json.loads(args.cases.read_text(encoding="utf-8")).get("cases") or []
    rows = []
    for case in cases:
        result = source.assemble(
            args.repo_root,
            location_id=case.get("location_id"),
            room_id=case.get("room_id"),
            entity_ids=case.get("entity_ids") or [],
            cast_names=case.get("cast_names") or [],
            known_facts=set(case.get("facts") or []),
            audience=case.get("audience") or "public",
            character=case.get("character"),
            max_chars=int(case.get("max_chars") or 60000),
        )
        text = "\n".join(unit["text"] for unit in result["units"])
        checks = []
        for phrase in case.get("expect_contains") or []:
            checks.append({"kind": "contains", "phrase": phrase, "ok": phrase in text})
        for phrase in case.get("expect_absent") or []:
            checks.append({"kind": "absent", "phrase": phrase, "ok": phrase not in text})
        rows.append({
            "name": case["name"],
            "audience": result["audience"],
            "character": result["character"],
            "facts": sorted(case.get("facts") or []),
            "selected": [{"unit_id": unit["unit_id"], "chars": len(unit["text"]),
                          "ranges": unit["ranges"], "withheld": unit["withheld"]}
                         for unit in result["units"]],
            "excluded": result["excluded"],
            "missing": result["missing"],
            "coverage": result["coverage"],
            "receipt_sha256": result["receipt"]["receipt_sha256"],
            "checks": checks,
            "ok": all(check["ok"] for check in checks),
        })
    report = {"schema": "stormwreck-offline-assembly/1", "cases": rows,
              "all_checks_pass": all(row["ok"] for row in rows)}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(json.dumps({"cases": len(rows), "all_checks_pass": report["all_checks_pass"]}, ensure_ascii=False))
    return 0 if report["all_checks_pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
