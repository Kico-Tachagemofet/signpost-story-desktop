"""Separate BP-B review-candidate inventory; never reseals the approved BP-A lock."""
from pathlib import Path

from ..validator import fingerprint
from . import BP_A_BASELINE
from .catalogue import OUTPUT, byte_fingerprint
from .loader import HERE


def candidate_snapshot(pack):
    root = HERE.parent
    paths = [p for p in HERE.rglob("*") if p.is_file() and p.suffix in (".py", ".md") and "__pycache__" not in p.parts]
    paths += [p for p in pack.directory.iterdir() if p.is_file()]
    paths += [OUTPUT / name for name in ("source-occurrences-v1.json", "data-issues-v1.json", "coverage-v1.json")]
    files = {p.absolute().relative_to(root).as_posix(): byte_fingerprint(p.read_bytes()) for p in paths}
    result = {"stage": "BP-B_code_complete_candidate_not_independent_approval", "bp_a_approved_baseline": BP_A_BASELINE,
              "rules": pack.pin, "files": dict(sorted(files.items()))}
    result["candidate_fingerprint"] = fingerprint(result)
    return result
