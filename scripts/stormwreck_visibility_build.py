"""Draft full-book visibility profiles from conservative room/NPC/section rules.

The rules file is private and contains only short anchor phrases.  Units without
a confident anchor fall back to all-GM and are listed for review; they are never
widened silently.
"""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path


def norm(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip()).upper()


def room_key(heading: str | None) -> str | None:
    if not heading:
        return None
    match = re.match(r"^([A-D])\s*([1-9lI])\s*:", heading)
    if not match:
        return None
    digit = "1" if match.group(2) in "lI" else match.group(2)
    return match.group(1) + digit


def body(path: Path) -> str:
    raw = path.read_text(encoding="utf-8")
    parts = raw.split("---\n", 2)
    value = parts[2] if len(parts) == 3 else raw
    return value[1:] if value.startswith("\n") else value


def first_anchor(text: str, anchors: list[str]) -> tuple[str | None, int]:
    hits = [(text.find(anchor), anchor) for anchor in anchors if text.find(anchor) >= 0]
    if not hits:
        return None, -1
    hits.sort()
    return hits[0][1], hits[0][0]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", required=True, type=Path)
    parser.add_argument("--rules", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--audit", required=True, type=Path)
    args = parser.parse_args()
    units = json.loads((args.source / "records" / "units.json").read_text(encoding="utf-8"))["units"]
    existing = json.loads((args.source / "records" / "visibility.json").read_text(encoding="utf-8"))
    rules = json.loads(args.rules.read_text(encoding="utf-8"))
    current_ids = {unit["unit_id"] for unit in units}
    # Keep reviewed profiles only for units that still exist; a rebuild that
    # changes segmentation must not leave stale profiles from old unit ids.
    profiles = {key: value for key, value in (existing.get("units") or {}).items()
                if key in current_ids}
    audit = []

    for unit in units:
        unit_id = unit["unit_id"]
        heading = unit.get("heading") or ""
        part = unit.get("part")
        key = room_key(heading)
        text = body(args.source / unit["path"])
        if key and key in (rules.get("room_overrides") or {}):
            profiles[unit_id] = rules["room_overrides"][key]
            audit.append({"unit_id": unit_id, "status": "room_override", "detail": key,
                          "heading": heading, "public_chars": 0, "public_head": "", "public_tail": ""})
            continue
        if unit_id in profiles:
            audit.append({"unit_id": unit_id, "status": "existing"})
            continue
        profile, status, detail = None, "all_gm", ""
        if part != "adventure":
            profile = {"all": "gm", "reason": "reference-only or rulebook page"}
            status = "reference_gm"
        elif re.search(r"\bArmor Class\b|\bHit Points\b", text):
            profile = {"all": "gm", "reason": "stat block"}
            status = "stat_block_gm"
        else:
            key = room_key(heading)
            npc = norm(heading)
            if key:
                if key in (rules.get("room_overrides") or {}):
                    profile = rules["room_overrides"][key]
                    status = "room_override"
                elif key in (rules.get("public_rooms") or []):
                    profile = {"all": "public", "reason": "room description has no ruled secret"}
                    status = "room_public"
                elif key in (rules.get("room_markers") or {}):
                    anchor, pos = first_anchor(text, rules["room_markers"][key])
                    if anchor:
                        profile = {"all": "gm", "segments": [
                            {"anchor": heading, "visibility": "public"},
                            {"anchor": anchor, "visibility": "gm", "reason": "room mechanics/secret marker"}]}
                        status, detail = "room_gated", anchor
                    else:
                        profile = {"all": "gm", "reason": "room rule has no matching anchor; kept GM"}
                        status, detail = "room_fallback_gm", "no anchor"
                else:
                    profile = {"all": "gm", "reason": "no room visibility rule; kept GM"}
                    status = "room_fallback_gm"
            elif npc in (rules.get("public_npcs") or []):
                profile = {"all": "public", "reason": "NPC public description"}
                status = "npc_public"
            elif npc in (rules.get("npc_markers") or {}):
                anchor, pos = first_anchor(text, rules["npc_markers"][npc])
                if anchor:
                    profile = {"all": "gm", "segments": [
                        {"anchor": heading, "visibility": "public"},
                        {"anchor": anchor, "visibility": "gm", "reason": "NPC hidden/mechanical marker"}]}
                    status, detail = "npc_gated", anchor
                else:
                    profile = {"all": "gm", "reason": "NPC rule has no matching anchor; kept GM"}
                    status, detail = "npc_fallback_gm", "no anchor"
            elif npc in (rules.get("public_sections") or []):
                anchor, pos = first_anchor(text, (rules.get("section_markers") or {}).get(npc, []))
                if anchor:
                    profile = {"all": "gm", "segments": [
                        {"anchor": heading, "visibility": "public"},
                        {"anchor": anchor, "visibility": "gm", "reason": "section GM marker"}]}
                    status, detail = "section_gated", anchor
                else:
                    profile = {"all": "public", "reason": "public section"}
                    status = "section_public"
            else:
                profile = {"all": "gm", "reason": "GM section or unclassified adventure unit"}
                status = "section_gm"
        profiles[unit_id] = profile
        public_text = ""
        if profile.get("all") == "public":
            public_text = text
        elif profile.get("segments"):
            # Compute the public prefix up to the first GM anchor.
            gm_anchor = next((row["anchor"] for row in profile["segments"] if row["visibility"] == "gm"), None)
            if gm_anchor:
                pos = text.find(gm_anchor)
                public_text = text[:pos] if pos >= 0 else ""
        audit.append({"unit_id": unit_id, "status": status, "detail": detail,
                      "heading": heading, "public_chars": len(public_text),
                      "public_head": public_text[:100].replace("\n", " "),
                      "public_tail": public_text[-100:].replace("\n", " ")})

    draft = {"schema": existing.get("schema") or "stormwreck-visibility/1",
             "default": existing.get("default") or "gm",
             "note": existing.get("note") or "",
             "units": profiles}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(draft, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    args.audit.parent.mkdir(parents=True, exist_ok=True)
    args.audit.write_text(json.dumps({"schema": "stormwreck-visibility-audit/1", "units": audit},
                                     ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    from collections import Counter
    print(json.dumps({"units": len(units), "profiles": len(profiles),
                      "status": dict(Counter(row["status"] for row in audit))}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
