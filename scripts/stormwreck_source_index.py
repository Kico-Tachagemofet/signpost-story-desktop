"""Build a deterministic entity -> source-unit index for the private Stormwreck layer.

The index contains IDs, paths, hashes and mappings only. It never copies book
text. It is regenerated from the private units ledger and the runtime catalog,
so a changed unit hash makes the stale mapping visible.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
from collections import defaultdict
from pathlib import Path

SCHEMA = "stormwreck-source-index/1"

CHAPTER_RANGES = {
    "dragons_rest": (39, 48),
    "drowned_sailors": (40, 40),
    "seagrow_caves": (49, 54),
    "cursed_shipwreck": (55, 60),
    "clifftop": (61, 68),
}
LOCATION_HEADINGS = {
    "dragons_rest": ["WELCOME TO DRAGON'S REST", "MEETING THE INHABITANTS",
                     "DRAGON'S REST LOCATIONS", "CLOISTER QUESTS", "EXPLORING THE ISLAND",
                     "ADDITIONAL ENCOUNTERS"],
    "drowned_sailors": ["DROWNED SAILORS"],
    "seagrow_caves": ["CAVES OVERVIEW", "SEAGROW CAVES FEATURES", "RUNNING THIS CHAPTER",
                      "APPROACHING AT SEA LEVEL", "APPROACHING FROM ABOVE", "ENTERING THE CAVES",
                      "INTERACTING WITH MYCONIDS", "SEAGROW CAVES LOCATIONS", "ENDING THIS CHAPTER"],
    "cursed_shipwreck": ["SHIPWRECK OVERVIEW", "SHIPWRECK FEATURES", "RUNNING THIS CHAPTER",
                         "SHIPWRECK LOCATIONS", "HARPY'S RETURN", "ENDING THIS CHAPTER"],
    "clifftop": ["OBSERVATORY OVERVIEW", "OBSERVATORY FEATURES", "RUNNING THIS CHAPTER",
                 "APPROACHING BY LAND", "APPROACHING BY WATER", "SPARKRENDER'S KOBOLD ALLIES",
                 "OBSERVATORY LOCATIONS", "SPARKRENDER'S RITUAL", "ENDING THE ADVENTURE"],
}
QUEST_RANGES = {
    "quest.seagrow": ("seagrow_caves", ["CAVES OVERVIEW", "SEAGROW CAVES FEATURES",
                                         "RUNNING THIS CHAPTER", "SEAGROW CAVES LOCATIONS",
                                         "ENDING THIS CHAPTER"]),
    "quest.shipwreck": ("cursed_shipwreck", ["SHIPWRECK OVERVIEW", "SHIPWRECK FEATURES",
                                              "RUNNING THIS CHAPTER", "SHIPWRECK LOCATIONS",
                                              "HARPY'S RETURN", "ENDING THIS CHAPTER"]),
    "quest.observatory": ("clifftop", ["OBSERVATORY OVERVIEW", "OBSERVATORY FEATURES",
                                        "RUNNING THIS CHAPTER", "OBSERVATORY LOCATIONS",
                                        "SPARKRENDER'S RITUAL", "ENDING THE ADVENTURE"]),
}
LOCATION_LABEL_TO_ID = {
    "dragon's rest": "dragons_rest",
    "seagrow caves": "seagrow_caves",
    "cursed shipwreck": "cursed_shipwreck",
    "clifftop observatory": "clifftop",
    "drowned sailors": "drowned_sailors",
}
SPECIAL_OBJECT_UNITS = {
    "object.grave.brastos": ["room.C9", "room.C6"],
    "object.D6.archive_contents": ["room.D6"],
    "object.observatory.rubble": ["room.D5", "room.D6"],
}
TOC_ENTRIES = [
    ("Running the Adventure", 35, 2), ("Overview", 35, 2), ("Getting Started", 35, 2),
    ("Number of Players", 35, 2), ("The Forgotten Realms", 35, 2),
    ("Adventure Background", 36, 3), ("Adventure Outline", 36, 3), ("Adventure Maps", 36, 3),
    ("The Dungeon Master", 37, 4), ("DM Tips", 37, 4),
    ("Ch. 1: Dragon's Rest", 39, 6), ("Welcome to Dragon's Rest", 39, 6),
    ("Drowned Sailors", 40, 7), ("Meeting the Inhabitants", 40, 7),
    ("Dragon's Rest Locations", 43, 10), ("Cloister Quests", 45, 12),
    ("Exploring the Island", 47, 14), ("Additional Encounters", 47, 14),
    ("Ch. 2: Seagrow Caves", 49, 16), ("Caves Overview", 49, 16),
    ("Seagrow Caves Features", 49, 16), ("Running This Chapter", 50, 17),
    ("Approaching at Sea Level", 50, 17), ("Approaching from Above", 50, 17),
    ("Entering the Caves", 50, 17), ("Interacting with Myconids", 50, 17),
    ("Seagrow Caves Locations", 51, 18), ("Ending This Chapter", 54, 21),
    ("Gain a Level", 54, 21),
    ("Ch. 3: Cursed Shipwreck", 55, 22), ("Shipwreck Overview", 55, 22),
    ("Shipwreck Features", 56, 23), ("Running This Chapter", 56, 23),
    ("Shipwreck Locations", 56, 23), ("Harpy's Return", 60, 27),
    ("Ending This Chapter", 60, 27), ("Gain a Level", 60, 27),
    ("Ch. 4: Clifftop Observatory", 61, 28), ("Observatory Overview", 61, 28),
    ("Observatory Features", 62, 29), ("Running This Chapter", 62, 29),
    ("Approaching by Land", 62, 29), ("Approaching by Water", 62, 29),
    ("Sparkrender's Kobold Allies", 62, 29), ("Observatory Locations", 63, 30),
    ("Sparkrender's Ritual", 67, 34), ("Ending the Adventure", 68, 35),
    ("Appendix A: Magic Items", 69, 36), ("Using a Magic Item", 69, 36),
    ("Item Descriptions", 69, 36), ("Appendix B: Creatures", 70, 37),
    ("Creature Stat Blocks", 70, 37), ("Creature Descriptions", 72, 39),
]
DEPENDENCIES = {
    "quest.seagrow": ["npc.tarak", "room.B2", "room.B6", "object.B2.heart_caps"],
    "quest.shipwreck": ["npc.varnoth", "room.C9", "object.C9.journal", "object.grave.brastos"],
    "quest.observatory": ["npc.runara", "room.D4", "room.D5", "room.D6", "npc.aidron"],
    "stormwreck.B2.violet_fungus": ["room.B2", "object.B2.heart_caps"],
    "stormwreck.B6.guards": ["room.B6"],
    "stormwreck.shipwreck.captain": ["room.C4", "object.C4.door"],
    "npc.myla": ["room.D6", "npc.sparkrender"],
    "npc.aidron": ["room.D6"],
    "object.B6.orange_crystal": ["room.B6"],
    "object.C9.journal": ["room.C9", "object.C9.chest"],
    "object.D4.scholar_journal": ["room.D4", "room.D5"],
    "object.D6.archive_contents": ["room.D6"],
    "object.grave.brastos": ["room.C9"],
}
TEMPLATE_HEADINGS = {
    "stormwreck_spore_servant_octopus": "SPORE SERVANT OCTOPUS",
    "stormwreck_violet_fungus": "VIOLET FUNGUS",
    "stormwreck_stirge": "STIRGE",
    "stormwreck_zombie_2014": "ZOMBIE",
    "stormwreck_harpy": "HARPY",
    "stormwreck_fire_snake": "FIRE SNAKE",
    "stormwreck_fume_drake": "FUME DRAKE",
    "stormwreck_ghoul": "GHOUL",
    "stormwreck_kobold": "KOBOLD",
    "stormwreck_blue_wyrmling": "BLUE DRAGON",
    "stormwreck_bronze_wyrmling": "BRONZE DRAGON",
}


def load(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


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


def pack_worldbook_uids(path: Path | None) -> dict:
    if path is None or not path.is_file():
        return {}
    entries = load(path).get("entries") or {}
    result = {}
    for uid, row in entries.items():
        comment = str(row.get("comment") or "")
        room = re.search(r"房间\s+([A-D][1-9])\b", comment)
        if room:
            result["room." + room.group(1)] = int(uid)
            continue
        npc = re.search(r"NPC\s+([A-Za-z']+)", comment)
        if npc:
            result["npc." + npc.group(1).lower()] = int(uid)
            continue
        loc = re.search(r"地点\s+(.+?)(?:\s*\(|$)", comment)
        if loc:
            label = loc.group(1).strip().lower()
            result[LOCATION_LABEL_TO_ID.get(label, "location." + re.sub(r"[^a-z0-9]+", "_", label).strip("_"))] = int(uid)
    return result


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", required=True, type=Path)
    parser.add_argument("--catalog", required=True, type=Path)
    parser.add_argument("--traversal", required=True, type=Path)
    parser.add_argument("--operations", required=True, type=Path)
    parser.add_argument("--worldbook", type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()

    units = load(args.source / "records" / "units.json")["units"]
    catalog = load(args.catalog)
    traversal = load(args.traversal)
    operations = load(args.operations)
    pack_uids = pack_worldbook_uids(args.worldbook)

    gaps = []
    by_id = {u["unit_id"]: u for u in units}
    for unit in units:
        unit["head"] = norm(unit.get("heading_normalized") or unit.get("heading"))

    def unit_ids(headings: list[str], page_range: tuple[int, int] | None = None) -> list[str]:
        wanted = {norm(h) for h in headings}
        rows = [u for u in units if u["head"] in wanted]
        if page_range:
            rows = [u for u in rows if page_range[0] <= u["page_start"] <= page_range[1]]
        return [u["unit_id"] for u in rows]

    def stat_units(template_key: str) -> list[str]:
        heading = TEMPLATE_HEADINGS.get(template_key)
        if not heading:
            return []
        wanted = norm(heading)
        rows = [u for u in units if u["head"] and (wanted in u["head"] or u["head"] in wanted)]
        return [u["unit_id"] for u in rows]

    entity = {}

    # Locations
    for location in catalog["locations"]:
        lid = location["id"]
        ids = unit_ids(LOCATION_HEADINGS.get(lid, []), CHAPTER_RANGES.get(lid))
        if not ids:
            gaps.append({"entity": lid, "kind": "location", "gap": "no source unit matched"})
        entity[lid] = {
            "kind": "location", "label": location.get("name"), "original_name": location.get("original_name"),
            "units": ids, "chapter_pages": list(CHAPTER_RANGES.get(lid, ())),
            "legacy_uid": (location.get("source") or {}).get("uid"),
            "pack_uid": pack_uids.get(lid),
        }

    # Rooms
    room_units = defaultdict(list)
    for unit in units:
        key = room_key(unit.get("heading"))
        if key:
            room_units["room." + key].append(unit["unit_id"])
    for room in catalog["rooms"]:
        rid = room["id"]
        ids = room_units.get(rid, [])
        if not ids:
            gaps.append({"entity": rid, "kind": "room", "gap": "no unit heading matched room key"})
        entity[rid] = {
            "kind": "room", "label": room.get("name"), "original_name": room.get("original_name"),
            "location_id": room.get("location_id"), "units": ids,
            "source_pages": sorted({p for uid in ids for p in range(by_id[uid]["page_start"], by_id[uid]["page_end"] + 1)}),
            "legacy_uid": (room.get("source") or {}).get("uid"),
            "pack_uid": pack_uids.get(rid),
        }

    # NPCs
    for npc in catalog["npcs"]:
        nid = npc["id"]
        name = re.split(r"\s+", str(npc.get("name") or ""))[0]
        wanted = norm(name)
        ids = [u["unit_id"] for u in units if u["head"] == wanted or (wanted and wanted in u["head"])]
        if not ids:
            # Fall back to units in the NPC's chapter whose text contains the
            # name; the runtime must select the relevant paragraph by anchor.
            chapter = CHAPTER_RANGES.get(npc.get("location_id"))
            for unit in units:
                if chapter and not (chapter[0] <= unit["page_start"] <= chapter[1]):
                    continue
                text = (args.source / unit["path"]).read_text(encoding="utf-8")
                if re.search(r"\b" + re.escape(name) + r"\b", text):
                    ids.append(unit["unit_id"])
            ids.extend(stat_units(name))
            if not ids:
                ids = unit_ids(["MEETING THE INHABITANTS"], chapter or (39, 48))
            if not ids:
                gaps.append({"entity": nid, "kind": "npc", "gap": "no name heading, body anchor, or inhabitant unit"})
        entity[nid] = {
            "kind": "npc", "label": npc.get("name"), "location_id": npc.get("location_id"),
            "units": ids, "anchor": name,
            "legacy_uid": (npc.get("source") or {}).get("uid"),
            "pack_uid": pack_uids.get(nid),
        }

    # Objects: the containing room is the primary source; mechanism rows add
    # the exact operation reference.
    operations_by_object = defaultdict(list)
    for row in operations.get("rows") or []:
        if row.get("object_id"):
            operations_by_object[row["object_id"]].append({
                "source_key": row.get("source_key"), "operation": row.get("operation_key"),
                "physical_page": (row.get("source") or {}).get("physical_page"),
                "fixed_consequence": row.get("fixed_consequence"),
                "duration_seconds": row.get("duration_seconds"),
                "duration_kind": row.get("duration_kind"),
            })
    for obj in catalog["objects"]:
        oid = obj["id"]
        rid = obj.get("room_id")
        ids = list(entity.get(rid, {}).get("units") or [])
        if not ids:
            for target in SPECIAL_OBJECT_UNITS.get(oid, []):
                ids.extend(entity.get(target, {}).get("units") or [])
        if not ids and rid:
            gaps.append({"entity": oid, "kind": "object", "gap": "containing room has no unit"})
        entity[oid] = {
            "kind": "object", "label": obj.get("name"), "room_id": rid,
            "location_id": obj.get("location_id"), "units": ids,
            "visibility": obj.get("visibility"), "condition": obj.get("condition"),
            "mechanisms": operations_by_object.get(oid, []),
            "legacy_uid": (obj.get("source") or {}).get("uid"),
        }

    # Operation-table objects that have no catalog row (for example the D6
    # archive contents).  Keep them as explicit source-only entities.
    for oid, mechanisms in operations_by_object.items():
        if oid in entity:
            continue
        ids = []
        for target in SPECIAL_OBJECT_UNITS.get(oid, []):
            ids.extend(entity.get(target, {}).get("units") or [])
        area = re.match(r"object\.([A-D][1-9])\b", oid)
        if area:
            ids.extend(entity.get("room." + area.group(1), {}).get("units") or [])
        entity[oid] = {
            "kind": "object", "label": oid, "room_id": None, "location_id": None,
            "units": list(dict.fromkeys(ids)), "visibility": "operation_table_only",
            "condition": None, "mechanisms": mechanisms, "legacy_uid": None,
        }
        if not ids:
            gaps.append({"entity": oid, "kind": "object", "gap": "operation-only object has no unit mapping"})

    # Quests
    for quest in catalog["quests"]:
        qid = quest["id"]
        chapter, headings = QUEST_RANGES.get(qid, (None, []))
        ids = unit_ids(headings, CHAPTER_RANGES.get(chapter)) if chapter else []
        if not ids:
            gaps.append({"entity": qid, "kind": "quest", "gap": "no chapter units matched"})
        entity[qid] = {
            "kind": "quest", "label": quest.get("name"), "giver": quest.get("giver"),
            "accept_location": quest.get("accept_location"), "conditions": quest.get("conditions"),
            "units": ids, "chapter": chapter,
            "legacy_uid": (quest.get("source") or {}).get("uid"),
        }

    # Encounters
    for enc in traversal.get("encounters") or []:
        eid = enc["id"]
        rid = enc.get("room_id")
        ids = list(entity.get(rid, {}).get("units") or [])
        templates = []
        for member in enc.get("roster") or []:
            key = member.get("template_key")
            templates.append(key)
            ids.extend(stat_units(key))
        ids = list(dict.fromkeys(ids))
        if not ids:
            gaps.append({"entity": eid, "kind": "encounter", "gap": "no room or stat-block unit"})
        source = enc.get("source")
        entity[eid] = {
            "kind": "encounter", "room_id": rid, "location_id": enc.get("location_id"),
            "units": ids, "templates": templates,
            "trigger": enc.get("trigger"),
            "legacy_uid": source.get("uid") if isinstance(source, dict) else None,
        }

    for key, row in entity.items():
        row["dependencies"] = list(DEPENDENCIES.get(key, []))

    # Independent denominator: the adventure booklet's own table of contents,
    # enumerated separately from the generated units.
    toc_rows = []
    for title, physical, printed in TOC_ENTRIES:
        wanted = norm(title)
        exact = [u for u in units if u["head"] == wanted]
        if exact:
            chosen = next((u for u in exact if u["page_start"] <= physical <= u["page_end"]), exact[0])
            status = "exact_heading"
        else:
            candidates = [u for u in units if u["page_start"] <= physical <= u["page_end"]]
            same_page = [u for u in candidates if u.get("page_start") == physical]
            # A subsection such as "Getting Started" often has no own heading;
            # prefer the same-page unit whose text actually contains it before
            # falling back to the first heading on the page.
            with_content = []
            for row in same_page:
                try:
                    body = (args.source / row["path"]).read_text(encoding="utf-8").lower()
                except OSError:
                    continue
                if title.lower() in body:
                    with_content.append(row)
            with_heading = ([u for u in same_page if u.get("heading")]
                            or [u for u in candidates if u.get("heading")])
            chosen = (with_content or with_heading or same_page or candidates or [None])[0]
            status = "page_range" if chosen else "missing"
        toc_rows.append({"title": title, "printed_page": printed, "physical_page": physical,
                         "unit_id": chosen["unit_id"] if chosen else None, "status": status})
        if not chosen:
            gaps.append({"entity": "toc:" + title, "kind": "toc_entry", "gap": "no unit on the TOC page"})
    toc_summary = {"schema": "stormwreck-toc-coverage/1", "entries": toc_rows,
                   "covered": sum(1 for row in toc_rows if row["unit_id"]),
                   "missing": [row for row in toc_rows if not row["unit_id"]]}

    # Reverse map
    reverse = defaultdict(list)
    for key, row in entity.items():
        for unit_id in row.get("units") or []:
            reverse[unit_id].append(key)

    revisions = {
        "source_manifest": sha(args.source / "source-manifest.json"),
        "units_ledger": sha(args.source / "records" / "units.json"),
        "catalog_data": sha(args.catalog),
        "traversal_data": sha(args.traversal),
        "world_operation_sources": sha(args.operations),
    }
    if args.worldbook and args.worldbook.is_file():
        revisions["worldbook"] = sha(args.worldbook)
    index = {
        "schema": SCHEMA,
        "source_id": "stormwreck.pdf.2022",
        "revisions": revisions,
        "units": {u["unit_id"]: {
            "path": u["path"], "heading": u.get("heading"),
            "page_start": u["page_start"], "page_end": u["page_end"],
            "chars": u["chars"], "text_sha256": u["text_sha256"],
            "entities": sorted(reverse.get(u["unit_id"], [])),
        } for u in units},
        "entities": entity,
        "gaps": gaps,
        "toc_coverage": {"entries": len(toc_rows), "covered": toc_summary["covered"],
                          "missing": len(toc_summary["missing"])},
    }
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "entity-index.json").write_text(
        json.dumps(index, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    (args.out / "index-gaps.json").write_text(
        json.dumps({"schema": SCHEMA, "gaps": gaps}, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    (args.out / "toc-coverage.json").write_text(
        json.dumps(toc_summary, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(json.dumps({"entities": len(entity), "units": len(units), "gaps": len(gaps),
                      "toc_entries": len(toc_rows), "toc_covered": toc_summary["covered"]},
                     ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
