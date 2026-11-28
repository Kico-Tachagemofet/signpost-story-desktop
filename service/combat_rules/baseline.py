"""Explicit BP-A freeze domain. BP-B additions outside it do not invalidate BQ."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

from . import CONTRACT_VERSION
from .validator import ROOT, fingerprint, read_json

EXACT = ("__init__.py", "__main__.py", "validator.py", "baseline.py", "verify.py", "README.md", "SPEC.md",
         "data/ruleset-v1.json", "costs.py", "path_costs.py", "tests/build_fixtures.py", "tests/test_contracts.py", "tests/rework_probes.py",
         "tests/test_costs.py", "tests/build_cost_fixtures.py", "tests/test_path_costs.py", "tests/build_path_cost_fixtures.py")
DOMAINS = ("contracts/", "fixtures/bp_a/")


def is_frozen_path(path):
    name = str(path).replace("\\", "/")
    return name in EXACT or any(name.startswith(prefix) for prefix in DOMAINS)


def source_snapshot(root=ROOT):
    """Hash the explicit contract domain only, including new files within that domain."""
    root = Path(root)
    found = {}
    for path in root.rglob("*"):
        if not path.is_file() or "__pycache__" in path.parts or path.suffix == ".pyc":
            continue
        name = path.relative_to(root).as_posix()
        if is_frozen_path(name):
            found[name] = "sha256:"+hashlib.sha256(path.read_bytes()).hexdigest()
    return dict(sorted(found.items()))


def lock_for(files):
    return {"contract_version": CONTRACT_VERSION, "freeze_domains": list(DOMAINS), "exact_files": list(EXACT),
            "files": files, "baseline_fingerprint": fingerprint(files)}


def compare_lock(lock, files):
    expected = lock_for(files)
    if lock == expected:
        return []
    old = lock.get("files", {})
    errors = []
    for name in sorted(set(old) | set(files)):
        if name not in old:
            errors.append({"code": "BASELINE_NEW_FILE", "path": name})
        elif name not in files:
            errors.append({"code": "BASELINE_MISSING_FILE", "path": name})
        elif old[name] != files[name]:
            errors.append({"code": "BASELINE_CHANGED_FILE", "path": name})
    if not errors:
        errors.append({"code": "BASELINE_METADATA", "path": "baseline.lock.json"})
    return errors


def verify_baseline(root=ROOT, *, expected_fingerprint=None):
    root = Path(root)
    path = root / "baseline.lock.json"
    if not path.is_file():
        return {"ok": False, "baseline_fingerprint": None, "errors": [{"code": "BASELINE_UNSEALED", "path": "baseline.lock.json"}]}
    try:
        lock = read_json(path)
        errors = compare_lock(lock, source_snapshot(root))
        if expected_fingerprint is not None and lock["baseline_fingerprint"] != expected_fingerprint:
            errors.append({"code": "BASELINE_APPROVAL_MISMATCH", "path": "baseline.lock.json"})
        return {"ok": not errors, "baseline_fingerprint": lock["baseline_fingerprint"], "errors": errors}
    except (OSError, ValueError, KeyError, TypeError):
        return {"ok": False, "baseline_fingerprint": None, "errors": [{"code": "BASELINE_INVALID", "path": "baseline.lock.json"}]}


def main(argv=None):
    parser = argparse.ArgumentParser(description="Authoring only: create a review candidate lock; it does not grant independent approval.")
    parser.add_argument("operation", choices=("seal-candidate",))
    args = parser.parse_args(argv)
    if args.operation == "seal-candidate":
        lock = lock_for(source_snapshot())
        missing = sorted(set(EXACT)-set(lock["files"]))
        if missing:
            parser.error("Required BP-A files missing: "+", ".join(missing))
        (ROOT / "baseline.lock.json").write_text(json.dumps(lock, indent=2)+"\n", encoding="utf-8")
        print("Candidate baseline "+lock["baseline_fingerprint"]+f" ({len(lock['files'])} files; independent review still required)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
