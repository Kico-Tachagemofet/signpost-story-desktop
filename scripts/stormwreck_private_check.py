"""Check that the private Stormwreck source tree is not in Git or build output.

The marker is self-authored and lives only in the private tree.  This is a
repeatable isolation check, not a substitute for a full release audit.
"""
from __future__ import annotations

import argparse
import json
import subprocess
from pathlib import Path


def _run(args, cwd):
    return subprocess.run(args, cwd=cwd, capture_output=True, text=True)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo-root", default=".", type=Path)
    parser.add_argument("--marker-file", default="private/stormwreck-source/review/leak-marker.txt", type=Path)
    args = parser.parse_args()
    root = args.repo_root.resolve()
    marker_path = (root / args.marker_file).resolve()
    marker = marker_path.read_text(encoding="utf-8").strip() if marker_path.is_file() else ""
    private_rel = "private/stormwreck-source/"
    checks = []

    tracked = _run(["git", "ls-files", private_rel], root)
    checks.append({"name": "git_tracks_no_private_files", "ok": tracked.returncode == 0 and not tracked.stdout.strip(),
                   "detail": tracked.stdout.strip()[:400]})

    ignored = _run(["git", "check-ignore", "-v", "private/stormwreck-source/source-manifest.json"], root)
    checks.append({"name": "private_tree_is_gitignored", "ok": ignored.returncode == 0,
                   "detail": ignored.stdout.strip()[:400]})

    hits = []
    if marker:
        files = _run(["git", "ls-files"], root).stdout.splitlines()
        for relative in files:
            path = root / relative
            try:
                if path.is_file() and path.stat().st_size <= 2_000_000:
                    if marker in path.read_text(encoding="utf-8", errors="ignore"):
                        hits.append(relative)
            except OSError:
                continue
    checks.append({"name": "marker_absent_from_tracked_files", "ok": not hits, "detail": hits[:20]})

    dist_hits = []
    dist = root / "app" / "dist"
    if dist.is_dir() and marker:
        for path in dist.rglob("*"):
            if path.is_file() and path.stat().st_size <= 2_000_000:
                try:
                    if marker in path.read_text(encoding="utf-8", errors="ignore"):
                        dist_hits.append(path.relative_to(root).as_posix())
                except OSError:
                    continue
    checks.append({"name": "marker_absent_from_app_dist", "ok": not dist_hits, "detail": dist_hits[:20]})

    private_files = sorted(path.relative_to(root).as_posix() for path in (root / "private" / "stormwreck-source").rglob("*") if path.is_file())
    checks.append({"name": "private_tree_present", "ok": bool(private_files), "detail": len(private_files)})

    result = {"schema": "stormwreck-private-isolation/1", "marker": bool(marker),
              "checks": checks, "ok": all(check["ok"] for check in checks)}
    print(json.dumps(result, ensure_ascii=False, indent=1))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
