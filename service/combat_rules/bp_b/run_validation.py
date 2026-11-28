"""Reproduce the BP-B isolated candidate checks and retain actual process output.

Writes only BP-B data/evidence; no Host/server/save/model or deployment calls.
"""
import json
from datetime import datetime, timezone
from pathlib import Path
import subprocess
import sys
import time

from ..baseline import verify_baseline
from ..validator import read_json
from . import BP_A_BASELINE
from .catalogue import OUTPUT, REPO
from .loader import DATA, HERE

EVIDENCE = HERE.parent / "evidence/bp_b"


def main():
    records = []
    result = {"status": "running", "scope": "BP-B isolated code-complete checks, not independent/live approval", "commands": records}
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")

    def run(arguments):
        command = [sys.executable, "-B", "-X", "utf8", *arguments]
        started = time.perf_counter()
        process = subprocess.run(command, cwd=REPO, capture_output=True, encoding="utf-8", errors="strict")
        record = {"argv": command, "exit_code": process.returncode, "elapsed_ms": int((time.perf_counter() - started) * 1000),
                  "stdout": process.stdout, "stderr": process.stderr}
        records.append(record)
        print(json.dumps({"command": arguments, "exit_code": process.returncode, "elapsed_ms": record["elapsed_ms"]}, ensure_ascii=False), flush=True)
        if process.returncode:
            raise RuntimeError("Validation process failed; original stdout/stderr retained")
        return process.stdout

    cli = ["-m", "service.combat_rules.bp_b"]
    try:
        run([*cli, "--help"])
        run([*cli, "selftest"])
        run(["-m", "unittest", "service.combat_rules.tests.test_contracts", "service.combat_rules.tests.test_costs", "-q"])
        selected = json.loads(run([*cli, "build-pack"]))
        directory, pin = selected["pack"], selected["rules"]["content_fingerprint"]
        args = ["--pack", directory, "--content-pin", pin]
        run([*cli, "catalogue", "--write"])
        run([*cli, "coverage", *args, "--write"])
        run([*cli, "check", *args])
        run([*cli, "inspect", *args])
        run([*cli, "review", *args, "--write"])
        baseline = verify_baseline(expected_fingerprint=BP_A_BASELINE)
        if not baseline["ok"]:
            raise RuntimeError("Approved BP-A identity changed")
        result.update(status="PASS_code_complete_pending_independent_review", rules=selected["rules"], pack=directory,
                      bp_a=baseline, catalogue_fingerprint=read_json(OUTPUT / "source-occurrences-v1.json")["catalogue_fingerprint"],
                      coverage_fingerprint=read_json(OUTPUT / "coverage-v1.json")["coverage_fingerprint"])
        selection = {"status": "candidate_not_automatic_new_game_default", "pack_relative_to_combat_rules": Path(directory).relative_to(HERE.parent).as_posix(),
                     "rules": selected["rules"], "bp_a_approved_baseline": BP_A_BASELINE,
                     "catalogue_fingerprint": result["catalogue_fingerprint"], "coverage_fingerprint": result["coverage_fingerprint"]}
        (DATA / "release-candidate.json").write_text(json.dumps(selection, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    except Exception as exc:
        result.update(status="FAIL", error=str(exc))
    result["recorded_at_utc"] = datetime.now(timezone.utc).isoformat()
    raw = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    (EVIDENCE / ("run-" + stamp + ".json")).write_text(raw, encoding="utf-8")
    (EVIDENCE / "validation-results.json").write_text(raw, encoding="utf-8")
    print(json.dumps({key: value for key, value in result.items() if key != "commands"}, ensure_ascii=False, indent=2))
    return 0 if result["status"].startswith("PASS") else 1


if __name__ == "__main__":
    raise SystemExit(main())
