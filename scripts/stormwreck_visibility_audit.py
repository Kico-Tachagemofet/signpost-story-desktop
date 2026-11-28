"""Audit every public source projection against a private forbidden-phrase list.

This is a regression guard for known secrets.  It does not replace visual review
of new source pages.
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
    parser.add_argument("--forbidden", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    terms = json.loads(args.forbidden.read_text(encoding="utf-8")).get("terms") or []
    loaded = source.load(args.repo_root)
    hits, public_units = [], 0
    for unit_id in loaded["units"]:
        text = source.project_unit(loaded, unit_id, audience="public", known_facts=set())["text"]
        if text:
            public_units += 1
        for term in terms:
            position = text.find(term)
            if position >= 0:
                hits.append({"unit_id": unit_id, "term": term, "position": position,
                             "context": text[max(0, position - 60):position + 90]})
    result = {"schema": "stormwreck-visibility-audit/2", "public_units": public_units,
              "forbidden_terms": len(terms), "hits": hits, "ok": not hits}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(json.dumps({"public_units": public_units, "hits": len(hits), "ok": not hits},
                     ensure_ascii=False))
    return 0 if not hits else 1


if __name__ == "__main__":
    raise SystemExit(main())
