#!/usr/bin/env python3
"""validate_pack.py — read-only cross-validator for D&D module packs (v4·T-039).

CLI usage (unchanged contract from Handoff L + extended):
    python validate_pack.py packs/<name>      e.g.  python validate_pack.py packs/stormwreck
    python validate_pack.py                   NEW: no arg → validate every packs/*/ (repo-root convention)

Cross-checks a pack's {manifest,map,encounters,statblocks,worldbook}.json against each other.
Stdlib only, PLUS `dnd_hub` (itself stdlib-only — see its own imports) for shared legal-value
constants (ALL_DISPOSITIONS/ENCOUNTER_MODES) and the current engine schema — single source of
truth instead of hand-copied literals. dnd_hub's top level never imports this module back
(that would be a circular-import red line — see Handoff R Known Risks); any hub-side caller
(bridge endpoint, hub CLI `mount`) does a function-local lazy `import validate_pack` instead.

READ-ONLY: never writes/modifies any pack or engine file; only reads and prints a per-check
✓/✗ report. Exit 0 = all pass (WARN allowed), non-zero = one or more ✗ (ERROR).

Programmatic entry point (for dnd_bridge.py's mount endpoint / dnd_hub.py CLI `mount`):
    ok, errors, warnings = validate_pack.validate(pack_dir)
`validate()` still prints the full report (callers that want it silent may redirect stdout);
it never raises on a bad pack — a bad pack is reported via `errors`, not an exception.

Field conventions below MIRROR dnd_hub.py's loaders — they are NOT invented here:
  * load_map (L722)           : map.json = {"start": id, "locations": {id: {name/名, desc, exits}}}
  * load_encounters (L770)    : encounters.json keyed by map loc id; _-prefixed keys are comments
  * _normalize_entity (L780)  : flat {name,disposition,...} OR legacy group {foes:[{name}]}/{怪};
                                disposition defaults to "敌对"; foe-capable = 敌对|可转化
  * load_statblocks (L730)    : dict keyed BY monster's Chinese name; _-prefixed = comments;
                                the KEY is the display name (no separate name field)
  * statblock match law (L410): book.get(name) or book.get(name.rstrip("ABCDEFGHIJKL"))
  * list_modules (L892)       : packs/*/manifest.json v4 shape — id/schema_version/engine_min/
                                name/name_zh/worldview_value/level_range/start.location required
"""

import hashlib
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import dnd_hub                    # stdlib-only (see dnd_hub.py imports) — shared legal-value constants
import spatial_graph              # shared strict optional graph parser/compiler (T-054E)
import spatial_view               # optional scene-view (map image + token UI, T-054F)

# ── constants mirrored from dnd_hub.py ───────────────────────────────────────
SUFFIX = "ABCDEFGHIJKL"          # statblock match: strip trailing A–L (dnd_hub.py L409)
DEFAULT_DISP = "敌对"            # _normalize_entity default when disposition absent (L794)
SOCIAL_NO_SB = {"友善", "中立"}  # pure social NPCs — no statblock expected (skip in check 3)
VALID_DISPOSITIONS = dnd_hub.ALL_DISPOSITIONS    # {"友善","中立","可转化","敌对"} — single source (T-039)
VALID_MODES = dnd_hub.ENCOUNTER_MODES            # {"可避","强制"} — single source (T-039)
# 可转化 = optional statblock (info only, never ✗); 敌对 = statblock REQUIRED (✗ if missing).

# ── output glyphs ────────────────────────────────────────────────────────────
OK = "✓"    # ✓
BAD = "✗"   # ✗
INFO = "ℹ"  # ℹ
WARN = "⚠"  # ⚠


def _is_absolute(p):
    """OS-independent absolute-path test.

    A public tool may lint a Windows-authored pack on Linux (where os.path.isabs
    misses 'E:/...' and '\\\\unc'), so detect drive-letter / UNC / rooted forms
    explicitly rather than trusting os.path.isabs alone.
    """
    if not isinstance(p, str) or not p:
        return False
    if os.path.isabs(p):
        return True
    if re.match(r"^[A-Za-z]:[\\/]", p):      # Windows drive:  E:/  D:\
        return True
    if p[:2] in ("\\\\", "//"):              # UNC
        return True
    if p[0] in ("/", "\\"):                  # rooted
        return True
    return False


def _has_cjk(s):
    return isinstance(s, str) and bool(re.search(r"[一-鿿]", s))


def _has_ascii_word(s):
    return isinstance(s, str) and bool(re.search(r"[A-Za-z]", s))


def _sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        h.update(f.read())
    return h.hexdigest()


def _disp_name(node):
    """Location / entity display name: 'name' key, with '名' accepted as an alias."""
    if not isinstance(node, dict):
        return None
    return node.get("name") or node.get("名")


def _resolve_statblock(name, book):
    """Mirror dnd_hub.py L410: exact key, else strip a trailing A–L suffix and match base.

    Returns (matched_key, how) or (None, None). No fuzzy/substring fallback is added on
    purpose: a loose fallback would let a 敌对 entity 'resolve' to the wrong statblock and
    mask a genuinely-missing one — exactly the defect this validator exists to catch.
    """
    if not isinstance(name, str) or not name:
        return None, None
    if name in book:
        return name, "exact"
    base = name.rstrip(SUFFIX)
    if base != name and base in book:
        return base, "suffix-strip(A–L)"
    return None, None


def _entities(enc_list):
    """Expand one location's encounter list into (name, disposition, idx, raw) tuples.

    Mirrors _normalize_entity: flat {name,disposition} OR legacy group
    {foes:[{name,count}]} / {怪:[...]}; a legacy group can carry several monsters
    (each resolved separately). disposition defaults to 敌对 when absent. `raw` is the
    original group dict (for count/mode access by the caller).
    """
    out = []
    for idx, g in enumerate(enc_list):
        if not isinstance(g, dict):
            out.append((None, DEFAULT_DISP, idx, {}))
            continue
        disp = g.get("disposition") or DEFAULT_DISP
        legacy = g.get("foes") or g.get("怪")   # 怪
        named = False
        if isinstance(legacy, list):
            for f in legacy:
                if isinstance(f, dict) and f.get("name"):
                    out.append((f.get("name"), disp, idx, g))
                    named = True
        if not named:
            out.append((g.get("name"), disp, idx, g))
    return out


def _load_json(path, errors, label, dupcheck=False):
    """Read + parse a JSON file. On miss/parse-error append to `errors` and return None.

    dupcheck=True collects keys that appear more than once in ANY object of the file
    (used so a duplicate location/encounter/statblock key is caught despite dict de-dup).
    Returns (data, dup_keys) when dupcheck else data.
    """
    dups = []

    def hook(pairs):
        seen = set()
        for k, _ in pairs:
            if k in seen:
                dups.append(k)
            seen.add(k)
        return dict(pairs)

    if not os.path.exists(path):
        errors.append(f"{label}: file not found ({path})")
        return (None, dups) if dupcheck else None
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f, object_pairs_hook=hook) if dupcheck else json.load(f)
    except Exception as e:  # noqa: BLE001 — surface any parse failure to the user
        errors.append(f"{label}: JSON parse error — {e}")
        return (None, dups) if dupcheck else None
    return (data, dups) if dupcheck else data


def _filter_comments(d):
    """Drop _-prefixed comment keys (engine does this in every loader)."""
    if not isinstance(d, dict):
        return {}
    return {k: v for k, v in d.items() if not str(k).startswith("_")}


def _resolve_content_path(pack_dir, ref, default_name):
    """Where to actually READ a content file from.

    Prefer a manifest-declared ref (legacy v3 'engine.<x>' block) when it's a relative,
    existing file; otherwise fall back to the conventional <default_name> in the pack dir
    (v4 convention — no manifest override needed). This decouples content loading from a
    possibly-broken manifest ref (the ref's sanity is judged in check 4).
    """
    if isinstance(ref, str) and ref and not _is_absolute(ref):
        cand = os.path.join(pack_dir, ref)
        if os.path.exists(cand):
            return cand
    return os.path.join(pack_dir, default_name)


def validate_one(pack_dir, display=None):
    """Run every check against one pack directory. Prints the full report as it goes
    (unchanged from Handoff L's behavior for checks 1-5; new checks 6-13 follow the same
    print-as-you-go style). Returns (errors, warnings) — both plain str lists, errors
    already de-duplicated in encounter order. Never raises on a malformed pack.
    """
    display = display or pack_dir
    errors = []     # any entry => exit non-zero / mount 拒
    warnings = []   # informational — never affects exit code, but rides along in the mount card

    print(f"Validating pack: {display}")
    print("=" * 60)

    # ── load the four engine-side files + manifest ───────────────────────────
    manifest = _load_json(os.path.join(pack_dir, "manifest.json"), errors, "manifest.json")
    map_data, map_dups = _load_json(
        os.path.join(pack_dir, "map.json"), errors, "map.json", dupcheck=True
    )

    engine = manifest.get("engine") if isinstance(manifest, dict) else None
    if not isinstance(engine, dict):
        engine = {}                      # v4: no 'engine' block needed — conventional filenames + top-level 'start'

    enc_path = _resolve_content_path(pack_dir, engine.get("encounters"), "encounters.json")
    sb_path = _resolve_content_path(pack_dir, engine.get("statblocks"), "statblocks.json")
    enc_data, enc_dups = _load_json(enc_path, errors, "encounters.json", dupcheck=True)
    sb_raw, sb_dups = _load_json(sb_path, errors, "statblocks.json", dupcheck=True)

    book = _filter_comments(sb_raw) if isinstance(sb_raw, dict) else {}
    encounters = _filter_comments(enc_data) if isinstance(enc_data, dict) else {}
    locations = map_data.get("locations") if isinstance(map_data, dict) else None
    if not isinstance(locations, dict):
        locations = {}
        if isinstance(map_data, dict):
            errors.append("map.json: missing/!dict 'locations'")

    for lbl, ok_ in (
        ("manifest.json", isinstance(manifest, dict)),
        ("map.json", isinstance(map_data, dict)),
        ("encounters.json", isinstance(enc_data, dict)),
        ("statblocks.json", isinstance(sb_raw, dict)),
    ):
        print(f"  {OK if ok_ else BAD} loaded {lbl}")
    print()

    # ── check 1 — locations: unique non-empty ids + non-empty display name ───
    print("[1] Locations — unique non-empty ids, non-empty display name")
    c1 = []
    for did in map_dups:
        c1.append(("bad", f"duplicate key in map.json: {did!r}"))
        errors.append(f"[locations] duplicate key in map.json: {did!r}")
    if "" in locations:
        c1.append(("bad", "empty-string location id present"))
        errors.append("[locations] empty-string location id present")
    for lid, node in locations.items():
        if lid == "":
            continue
        nm = _disp_name(node)
        if not (isinstance(nm, str) and nm.strip()):
            c1.append(("bad", f"location '{lid}' has empty/missing display name"))
            errors.append(f"[locations] '{lid}' missing display name")
    if not c1:
        print(f"  {OK} {len(locations)} location(s): ids unique & non-empty, all named")
    else:
        for _, msg in c1:
            print(f"  {BAD} {msg}")
    print()

    # ── check 1b — map connectivity: exits ⊆ locations (NEW·C4) ─────────────
    print("[1b] Map connectivity — exits ⊆ locations")
    c1b = []
    for lid, node in locations.items():
        exits = node.get("exits") if isinstance(node, dict) else None
        if exits is None:
            continue
        if not isinstance(exits, list):
            c1b.append(f"location '{lid}' exits is not a list")
            continue
        for ex in exits:
            if ex not in locations:
                c1b.append(f"location '{lid}' exits → '{ex}' (NOT in map.locations)")
    if not c1b:
        print(f"  {OK} all exits resolve to a real location")
    else:
        for msg in c1b:
            print(f"  {BAD} {msg}")
            errors.append(f"[exits] {msg}")
    print()

    # ── check 2 — start locations exist ──────────────────────────────────────
    print("[2] Start locations — must exist in map.locations")
    starts = []
    v4_start = manifest.get("start") if isinstance(manifest, dict) else None
    if isinstance(v4_start, dict) and isinstance(v4_start.get("location"), str) and v4_start.get("location"):
        starts.append(("manifest.start.location", v4_start["location"]))
    if isinstance(engine.get("start_location"), str) and engine.get("start_location"):
        starts.append(("manifest.engine.start_location", engine["start_location"]))   # legacy v3
    if isinstance(map_data, dict) and isinstance(map_data.get("start"), str) and map_data.get("start"):
        starts.append(("map.start", map_data["start"]))
    if not starts:
        print(f"  {INFO} no start id declared (manifest.start.location / map.start both absent)")
    for src, sid in starts:
        if sid in locations:
            print(f"  {OK} {src} = {sid}  (exists)")
        else:
            print(f"  {BAD} {src} = {sid}  (NOT in map.locations)")
            errors.append(f"[start] {src}={sid} not in map.locations")
    print()

    # ── check 3 — encounter <-> statblock (disposition-aware) ────────────────
    print("[3] Encounter ↔ statblock — disposition-aware")
    print("    (敌对 require | 可转化 optional | 友善/中立 skip)")
    referenced = {}   # resolved statblock key -> set of source names (for completeness check)
    social_count = 0
    # encounter loc keys that aren't real map locations — v4: hard error (C3), was WARN pre-T-039
    for loc in encounters:
        if locations and loc not in locations:
            print(f"  {BAD} [encounters] location id '{loc}' not in map.locations")
            errors.append(f"[encounters] location id '{loc}' not in map.locations")
    for loc, enc_list in encounters.items():
        if not isinstance(enc_list, list):
            print(f"  {BAD} [{loc}] encounter value is not a list")
            errors.append(f"[encounters] '{loc}' value not a list")
            continue
        for name, disp, idx, raw in _entities(enc_list):
            if disp in SOCIAL_NO_SB:
                social_count += 1
                continue
            key, how = _resolve_statblock(name, book) if name else (None, None)
            if disp == "可转化":   # 可转化 — statblock OPTIONAL
                if key:
                    referenced.setdefault(key, set()).add(name)
                    print(f"  {OK} [{loc}] {name} (可转化) → '{key}' ({how})")
                else:
                    print(f"  {INFO} [{loc}] {name} (可转化) no statblock "
                          f"(optional; GM hand-spawns via /dnd/foe)")
            else:                                # 敌对 (or default) — statblock REQUIRED
                if key:
                    referenced.setdefault(key, set()).add(name)
                    print(f"  {OK} [{loc}] {name} (敌对) → '{key}' ({how})")
                else:
                    shown = name if name else "<empty name>"
                    print(f"  {BAD} [{loc}] {shown} (敌对) → NO statblock")
                    errors.append(f"[encounter] {loc}: 敌对 '{shown}' has no statblock")
    if social_count:
        print(f"  {INFO} {social_count} 友善/中立 social NPC(s) skipped (no statblock expected)")

    # referenced statblocks must carry cr / hp / ac
    for key in sorted(referenced):
        sb = book.get(key, {})
        miss = [f for f in ("cr", "hp", "ac")
                if not (isinstance(sb, dict) and sb.get(f) not in (None, ""))]
        if miss:
            who = ", ".join(sorted(referenced[key]))
            print(f"  {BAD} statblock '{key}' (ref by {who}) missing field(s): {', '.join(miss)}")
            errors.append(f"[statblock] '{key}' missing {', '.join(miss)}")
    if referenced and not any(
        e.startswith("[statblock]") for e in errors
    ):
        print(f"  {OK} all {len(referenced)} referenced statblock(s) carry cr/hp/ac")
    print()

    # ── check 3b — encounter fields: disposition / mode / count (NEW·C5,C6,C10) ─
    print("[3b] Encounter fields — disposition ∈ legal set / mode ∈ {强制,可避} / count ≥ 1")
    c3b = []
    for loc, enc_list in encounters.items():
        if not isinstance(enc_list, list):
            continue
        for idx, g in enumerate(enc_list):
            if not isinstance(g, dict):
                continue
            disp = g.get("disposition")
            if disp is not None and disp not in VALID_DISPOSITIONS:
                c3b.append(f"[{loc}#{idx}] disposition {disp!r} not in {sorted(VALID_DISPOSITIONS)}")
            mode = g.get("mode")
            if mode is not None and mode not in VALID_MODES:
                c3b.append(f"[{loc}#{idx}] mode {mode!r} not in {sorted(VALID_MODES)}")
            count = g.get("count")
            if count is not None:
                try:
                    if int(count) < 1:
                        c3b.append(f"[{loc}#{idx}] count {count!r} < 1")
                except (TypeError, ValueError):
                    c3b.append(f"[{loc}#{idx}] count {count!r} not an integer")
            for f in (g.get("foes") or g.get("怪") or []):
                if isinstance(f, dict) and f.get("count") is not None:
                    try:
                        if int(f["count"]) < 1:
                            c3b.append(f"[{loc}#{idx}] foes[{f.get('name')!r}].count {f['count']!r} < 1")
                    except (TypeError, ValueError):
                        c3b.append(f"[{loc}#{idx}] foes[{f.get('name')!r}].count {f['count']!r} not an integer")
    if not c3b:
        print(f"  {OK} all encounter disposition/mode/count fields legal")
    else:
        for msg in c3b:
            print(f"  {BAD} {msg}")
            errors.append(f"[encounter-fields] {msg}")
    print()

    # ── check 3c — statblock required fields + types (NEW·C7,C8) ─────────────
    print("[3c] Statblock fields — ac/hp/init/cr + attack{bonus,weapon} present & typed")
    c3c = []
    for key in sorted(referenced):
        sb = book.get(key, {})
        if not isinstance(sb, dict):
            continue
        for f in ("ac", "hp", "init"):
            v = sb.get(f)
            if v is None:
                continue          # already flagged as missing by check 3 (cr/hp/ac) — avoid double-report for hp/ac
            if not isinstance(v, int) and not (isinstance(v, float) and v == int(v)):
                c3c.append(f"statblock '{key}'.{f} = {v!r} (not a number)")
        atk = sb.get("attack")
        if not isinstance(atk, dict) or "bonus" not in atk or "weapon" not in atk:
            c3c.append(f"statblock '{key}'.attack missing bonus/weapon: {atk!r}")
        else:
            if not isinstance(atk.get("bonus"), int):
                c3c.append(f"statblock '{key}'.attack.bonus = {atk.get('bonus')!r} (not int)")
            if not (isinstance(atk.get("weapon"), str) and re.match(r"^\s*\d*d\d+", atk.get("weapon") or "", re.I)):
                c3c.append(f"statblock '{key}'.attack.weapon = {atk.get('weapon')!r} (not dice notation)")
    if not c3c:
        print(f"  {OK} all referenced statblocks: ac/hp/init numeric, attack.bonus/weapon well-typed")
    else:
        for msg in c3c:
            print(f"  {BAD} {msg}")
            errors.append(f"[statblock-type] {msg}")
    print()

    # ── check 3d — duplicate keys in encounters.json / statblocks.json (NEW·C9) ─
    print("[3d] Duplicate keys — encounters.json / statblocks.json (map.json covered in [1])")
    c3d = []
    for did in enc_dups:
        c3d.append(f"duplicate key in encounters.json: {did!r}")
    for did in sb_dups:
        c3d.append(f"duplicate key in statblocks.json: {did!r}")
    if not c3d:
        print(f"  {OK} no duplicate keys")
    else:
        for msg in c3d:
            print(f"  {BAD} {msg}")
            errors.append(f"[dupkey] {msg}")
    print()

    # ── check 3e — every production statblock carries canonical ai1 ─────────
    print("[3e] Statblock AI — all non-comment entries carry canonical ai1 + mirror")
    c3e = []
    for key, sb in sorted(book.items()):
        if not isinstance(sb, dict):
            c3e.append(f"statblock '{key}' is not an object")
            continue
        err = dnd_hub.ai_profile_error(sb)
        if err:
            c3e.append(f"statblock '{key}' AI invalid: {err}")
    if not c3e:
        print(f"  {OK} all {len(book)} non-comment statblocks carry canonical ai1")
    else:
        for msg in c3e:
            print(f"  {BAD} {msg}")
            errors.append(f"[statblock-ai] {msg}")
    print()

    # ── check 4 — paths (engine refs + pack field only; worldbook path handled in [8]) ─
    print("[4] Paths — engine refs relative & on disk; pack field relative")
    if isinstance(manifest, dict):
        for fkey, default_name in (
            ("encounters", "encounters.json"),
            ("statblocks", "statblocks.json"),
            ("map", "map.json"),
        ):
            ref = engine.get(fkey)
            if ref is None:
                print(f"  {INFO} engine.{fkey} not declared (v4: conventional filename used)")
                continue
            if _is_absolute(ref):
                print(f"  {BAD} engine.{fkey} = {ref}  (absolute — must be pack-relative)")
                errors.append(f"[path] engine.{fkey} is absolute: {ref}")
                continue
            exists = os.path.exists(os.path.join(pack_dir, ref))
            if exists:
                print(f"  {OK} engine.{fkey} = {ref}  (relative, exists)")
            else:
                print(f"  {BAD} engine.{fkey} = {ref}  (relative but file missing)")
                errors.append(f"[path] engine.{fkey} file missing: {ref}")

        pack_field = manifest.get("pack")
        if not (isinstance(pack_field, str) and pack_field):
            print(f"  {BAD} 'pack' field missing/empty")
            errors.append("[path] 'pack' field missing/empty")
        elif _is_absolute(pack_field):
            print(f"  {BAD} 'pack' = {pack_field}  (absolute — must be relative)")
            errors.append(f"[path] 'pack' is absolute: {pack_field}")
        else:
            # existence is cwd-dependent: confirm it names the dir we're validating,
            # else try relative to cwd; warn (non-fatal) rather than falsely fail.
            norm = os.path.normpath(pack_field).replace("\\", "/").split("/")
            tail = os.path.normpath(pack_dir).replace("\\", "/").split("/")
            if tail[-len(norm):] == norm or os.path.isdir(os.path.abspath(pack_field)):
                print(f"  {OK} 'pack' = {pack_field}  (relative, resolves)")
            else:
                print(f"  {WARN} 'pack' = {pack_field}  (relative; not found from cwd "
                      f"— run from repo root)")
                warnings.append(f"[path] 'pack'={pack_field} not found from cwd")

    print()

    # ── check 5 — display names non-empty (locations + referenced entities) ──
    print("[5] Display names non-empty (locations + entity names)")
    c5 = []
    for lid, node in locations.items():
        nm = _disp_name(node)
        if not (isinstance(nm, str) and nm.strip()):
            c5.append(f"location '{lid}' display name empty")
    for loc, enc_list in encounters.items():
        if not isinstance(enc_list, list):
            continue
        for name, disp, idx, raw in _entities(enc_list):
            if not (isinstance(name, str) and name.strip()):
                c5.append(f"encounter {loc}#{idx} entity name empty")
    if not c5:
        print(f"  {OK} all location & entity display names non-empty")
    else:
        for msg in c5:
            print(f"  {BAD} {msg}")
            errors.append(f"[names] {msg}")
    print()

    # ── check 6 — manifest v4: required fields / id==dirname / schema_version==4 ─
    print("[6] manifest v4 — required fields / id==目录名 / schema_version==4")
    c6 = []
    pack_id = os.path.basename(os.path.normpath(pack_dir))
    if isinstance(manifest, dict):
        mid = manifest.get("id")
        if mid != pack_id:
            c6.append(f"id({mid!r}) != 目录名({pack_id!r})")
        if manifest.get("schema_version") != 4:
            c6.append(f"schema_version({manifest.get('schema_version')!r}) 不是本引擎认得的 4")
        emin = manifest.get("engine_min")
        cur_schema = dnd_hub.DEFAULTS["meta"]["schema"]
        if isinstance(emin, bool) or not isinstance(emin, int):
            c6.append("engine_min 缺失/非整数")
        elif emin > cur_schema:
            c6.append(f"engine_min({emin}) > 本引擎 schema({cur_schema})，需升级引擎")
        if "spatial" in manifest and emin != 7:
            c6.append("manifest.spatial 存在时 engine_min 必须精确等于 7")
        for field in ("id", "schema_version", "engine_min", "srd_basis", "name", "name_zh",
                      "worldview_value", "level_range", "language", "start", "pack", "worldbook"):
            v = manifest.get(field)
            if v is None or (isinstance(v, str) and not v.strip()) or (isinstance(v, dict) and not v):
                c6.append(f"缺必填字段: {field}")
    else:
        c6.append("manifest.json 不是对象/加载失败（见上）")
    if not c6:
        print(f"  {OK} v4 必填字段齐全 · id/schema_version 一致")
    else:
        for msg in c6:
            print(f"  {BAD} {msg}")
            errors.append(f"[manifest-v4] {msg}")
    print()

    # ── check 7 — worldview_value globally unique across sibling packs ───────
    print("[7] worldview_value — unique across sibling packs (packs/*)")
    c7 = []
    wv = manifest.get("worldview_value") if isinstance(manifest, dict) else None
    if isinstance(wv, str) and wv.strip():
        packs_root = os.path.dirname(os.path.normpath(pack_dir))
        collisions = []
        if os.path.isdir(packs_root):
            for sib in sorted(os.listdir(packs_root)):
                if sib == pack_id or sib.startswith("_"):
                    continue
                sib_dir = os.path.join(packs_root, sib)
                sib_manifest_path = os.path.join(sib_dir, "manifest.json")
                if not os.path.isdir(sib_dir) or not os.path.exists(sib_manifest_path):
                    continue
                try:
                    with open(sib_manifest_path, encoding="utf-8") as f:
                        sib_manifest = json.load(f)
                except Exception:  # noqa: BLE001 — a broken sibling is that sibling's own problem
                    continue
                if isinstance(sib_manifest, dict) and sib_manifest.get("worldview_value") == wv:
                    collisions.append(sib)
        if collisions:
            c7.append(f"worldview_value {wv!r} 与其他 pack 撞车: {', '.join(collisions)}")
    elif isinstance(manifest, dict):
        c7.append("worldview_value 为空（见 check 6）")
    if not c7:
        print(f"  {OK} worldview_value {wv!r} 全局唯一（同目录下无撞车）")
    else:
        for msg in c7:
            print(f"  {BAD} {msg}")
            errors.append(f"[worldview] {msg}")
    print()

    # ── check 8 — worldbook: exists/JSON/entries-count/fail-closed/gate-match/keys ─
    print("[8] worldbook — file exists/JSON valid/entries count/fail-closed gate/中英key+preventRecursion")
    c8 = []
    wb_field = manifest.get("worldbook") if isinstance(manifest, dict) else None
    wb_content = None
    wb_abs_path = None
    if not isinstance(wb_field, dict):
        c8.append("manifest 缺 worldbook 字段（见 check 6）")
    else:
        wb_file = wb_field.get("file")
        if not (isinstance(wb_file, str) and wb_file):
            c8.append("worldbook.file 缺失")
        elif _is_absolute(wb_file):
            c8.append(f"worldbook.file 是绝对路径: {wb_file}")
        else:
            wb_abs_path = os.path.join(pack_dir, wb_file)
            if not os.path.exists(wb_abs_path):
                c8.append(f"worldbook 文件不存在: {wb_file}")
            else:
                try:
                    with open(wb_abs_path, encoding="utf-8") as f:
                        wb_content = json.load(f)
                except Exception as e:  # noqa: BLE001
                    c8.append(f"worldbook JSON 解析失败: {e}")

        if isinstance(wb_content, dict):
            entries = wb_content.get("entries")
            if not isinstance(entries, dict):
                c8.append("worldbook.entries 不是对象")
            else:
                declared = wb_field.get("entries")
                if declared != len(entries):
                    c8.append(f"entries 条数不符: manifest 声明 {declared!r}·实际 {len(entries)}")
                orig = wb_content.get("originalData")
                if isinstance(orig, dict) and isinstance(orig.get("entries"), (dict, list)):
                    oe_len = len(orig["entries"])
                    if oe_len != len(entries):
                        c8.append(f"entries({len(entries)}) 与 originalData.entries({oe_len}) 条数不一致")

                gate_targets = set()
                bad_fallback = []
                missing_zh_en = []
                missing_pr = []
                for ek, ev in entries.items():
                    if not isinstance(ev, dict):
                        continue
                    content = ev.get("content") or ""
                    for m in re.finditer(r"getvar\([^)]*世界观[^)]*\)\s*\|\|\s*'([^']*)'", content):
                        if m.group(1):                             # non-empty fallback = still fail-open
                            bad_fallback.append(f"{ek}({ev.get('comment')})")
                    for m in re.finditer(r"\.includes\('([^']*)'\)", content):
                        if m.group(1):
                            gate_targets.add(m.group(1))
                    is_const = str(ev.get("constant")) == "True" or ev.get("constant") is True
                    if not is_const:
                        keys = list(ev.get("key") or []) + list(ev.get("keysecondary") or [])
                        zh = any(_has_cjk(x) for x in keys)
                        en = any(_has_ascii_word(x) for x in keys)
                        if not (zh and en):
                            missing_zh_en.append(f"{ek}({ev.get('comment')})")
                        pr = ev.get("preventRecursion")
                        if str(pr) != "True" and pr is not True:
                            missing_pr.append(f"{ek}({ev.get('comment')})")
                if bad_fallback:
                    shown = ", ".join(bad_fallback[:5]) + (" ..." if len(bad_fallback) > 5 else "")
                    c8.append(f"{len(bad_fallback)} 条门控仍带非空缺省回退(fail-open): {shown}")
                if gate_targets and isinstance(wv, str) and wv:
                    unmatched = sorted(t for t in gate_targets if t not in wv)
                    if unmatched:
                        c8.append(f"门控匹配目标 {unmatched} 不是 worldview_value({wv!r}) 的子串")
                if missing_zh_en:
                    shown = ", ".join(missing_zh_en[:5]) + (" ..." if len(missing_zh_en) > 5 else "")
                    c8.append(f"{len(missing_zh_en)} 条 keyed 条目缺中英 key: {shown}")
                if missing_pr:
                    shown = ", ".join(missing_pr[:5]) + (" ..." if len(missing_pr) > 5 else "")
                    c8.append(f"{len(missing_pr)} 条 keyed 条目 preventRecursion 未开: {shown}")

    if not c8:
        print(f"  {OK} worldbook 结构/门控/key 校验通过")
    else:
        for msg in c8:
            print(f"  {BAD} {msg}")
            errors.append(f"[worldbook] {msg}")

    # sha256 — WARN only (drift is meant to be seen, not gated — authors edit live copies often)
    if isinstance(wb_field, dict) and wb_abs_path and os.path.exists(wb_abs_path) and wb_content is not None:
        declared_sha = wb_field.get("sha256")
        if declared_sha:
            actual = _sha256_file(wb_abs_path)
            if actual != declared_sha:
                print(f"  {WARN} sha256 漂移：manifest={declared_sha}·实际={actual}")
                warnings.append(f"[worldbook] sha256 漂移（非拒挂项·作者常改）：manifest={declared_sha}·实际={actual}")
            else:
                print(f"  {OK} sha256 一致（{actual[:12]}…）")
        else:
            print(f"  {INFO} worldbook.sha256 未声明（跳过完整性比对）")
    print()

    # ── check 9 — statblock monster name appears in worldbook body (WARN·heuristic) ─
    print("[9] Statblock names appear in worldbook body (WARN·heuristic, not authoritative)")
    c9 = []
    if isinstance(wb_content, dict) and isinstance(wb_content.get("entries"), dict):
        blob = " ".join(
            (ev.get("content") or "") + " " + (ev.get("comment") or "")
            for ev in wb_content["entries"].values() if isinstance(ev, dict)
        )
        for key in sorted(referenced):
            if key not in blob:
                c9.append(f"statblock '{key}' (referenced by encounter) not found in worldbook text")
    else:
        print(f"  {INFO} worldbook unavailable — skipped (see check 8)")
    if referenced and isinstance(wb_content, dict) and not c9:
        print(f"  {OK} all {len(referenced)} referenced statblock name(s) appear in worldbook body")
    for msg in c9:
        print(f"  {WARN} {msg}")
        warnings.append(f"[worldbook-name] {msg}")
    print()

    # ── check 10 — optional encounter spatial graph ─────────────────────────
    print("[10] Optional spatial — descriptor / containment / graph / selectors")
    if not isinstance(manifest, dict) or "spatial" not in manifest:
        print(f"  {INFO} manifest.spatial absent — combat lane fallback remains active")
    else:
        try:
            loaded = spatial_graph.load_pack_spatial(
                pack_dir, manifest, locations=locations.keys(), encounter_rows=None)
            normalized = loaded["normalized"]
            compiled_count = 0
            for scene_id, scene in normalized["scenes"].items():
                spatial_graph.compile_scene(
                    scene, module_id=pack_id,
                    source_file=loaded["descriptor"]["file"],
                    file_sha256=loaded["file_sha256"], scene_def_id=scene_id)
                compiled_count += 1
            for location_id, rows in encounters.items():
                if not isinstance(rows, list):
                    continue
                for idx, raw in enumerate(rows):
                    if not isinstance(raw, dict):
                        continue
                    selector = raw.get("spatial_scene")
                    if selector is None:
                        selector = normalized["location_defaults"].get(location_id)
                    if selector == "$lane" or selector is None:
                        if (raw.get("spawn_node") is not None
                                or raw.get("party_spawn_node") is not None):
                            raise spatial_graph.SpatialGraphError(
                                "SPATIAL_SCENE_INVALID",
                                f"encounter {location_id}#{idx} 的 "
                                "spawn_node/party_spawn_node 没有 graph scene")
                        continue
                    scene = normalized["scenes"].get(selector)
                    if scene is None:
                        raise spatial_graph.SpatialGraphError(
                            "SPATIAL_SCENE_NOT_FOUND",
                            f"encounter {location_id}#{idx} 指向未知 scene {selector!r}")
                    spawn = raw.get("spawn_node")
                    if spawn is not None and spawn not in scene["mechanics"]["nodes"]:
                        raise spatial_graph.SpatialGraphError(
                            "SPATIAL_LOCATOR_INVALID",
                            f"encounter {location_id}#{idx} spawn_node {spawn!r} 不存在")
                    party_spawn = raw.get("party_spawn_node")
                    if (party_spawn is not None
                            and party_spawn not in scene["mechanics"]["nodes"]):
                        raise spatial_graph.SpatialGraphError(
                            "SPATIAL_LOCATOR_INVALID",
                            f"encounter {location_id}#{idx} "
                            f"party_spawn_node {party_spawn!r} 不存在")
            print(f"  {OK} spatial schema1: {compiled_count} scene(s) normalized/compiled/hash reproducible")
        except (spatial_graph.SpatialGraphError, OSError) as exc:
            msg = str(exc)
            print(f"  {BAD} {msg}")
            errors.append(f"[spatial] {msg}")
    print()

    # ── check 11 — optional scene-view (map image + token UI, T-054F) ────────
    print("[11] Optional scene_view — descriptor / scene-view.json / background image")
    if not isinstance(manifest, dict) or "scene_view" not in manifest:
        print(f"  {INFO} manifest.scene_view absent — map UI disabled, lane/graph unaffected")
    else:
        try:
            descriptor = spatial_view.validate_scene_view_descriptor(manifest)
            spatial_scene_ids = set()
            if "spatial" in manifest:
                sloaded = spatial_graph.load_pack_spatial(pack_dir, manifest, locations=locations.keys())
                if sloaded is not None:
                    spatial_scene_ids = set(sloaded["normalized"]["scenes"].keys())
            view_path = spatial_graph.resolve_pack_file(pack_dir, descriptor["file"])
            scene_view = spatial_view.normalize_scene_view_document(
                view_path.read_bytes(), scene_ids=spatial_scene_ids,
                location_ids=set(locations.keys()))
            bg_count = 0
            for scene_id, entry in scene_view["scenes"].items():
                if entry.get("background"):
                    spatial_view.resolve_background(pack_dir, entry["background"]["file"])
                    bg_count += 1
            print(f"  {OK} scene_view schema1: {len(scene_view['scenes'])} player-safe scene(s), "
                  f"{bg_count} background image(s) header-validated")
        except (spatial_graph.SpatialGraphError, OSError) as exc:
            msg = str(exc)
            print(f"  {BAD} {msg}")
            errors.append(f"[scene_view] {msg}")
    print()

    # ── de-duplicate errors while preserving first-seen order ────────────────
    seen, uniq = set(), []
    for e in errors:
        if e not in seen:
            seen.add(e)
            uniq.append(e)
    return uniq, warnings


def _print_verdict(errors, warnings):
    """Tail block: Warnings (non-fatal) + separator + RESULT — unchanged text/order from
    Handoff L's original main(), just extracted so validate()/main() can share it."""
    if warnings:
        print("Warnings (non-fatal):")
        for w in warnings:
            print(f"  {WARN} {w}")
        print()

    print("=" * 60)
    if errors:
        print(f"RESULT: {BAD} FAIL — {len(errors)} problem(s):")
        for e in errors:
            print(f"  {BAD} {e}")
    else:
        print(f"RESULT: {OK} PASS — all checks green")


def validate(pack_dir, display=None):
    """Programmatic entry point — dnd_bridge.py's mount endpoint and dnd_hub.py's CLI
    `mount` subcommand both lazy-`import validate_pack` and call THIS (never a subprocess,
    never re-parsing printed text). Prints the full report same as the CLI, then returns
    (ok, errors, warnings): ok=True iff errors is empty (WARN never blocks)."""
    errors, warnings = validate_one(pack_dir, display=display)
    _print_verdict(errors, warnings)
    return (not errors), errors, warnings


def _discover_packs(packs_root):
    """packs/*/ scan mirroring dnd_hub.list_modules()'s ignore-rules (non-dir / _-prefixed /
    no-manifest skipped) — kept independent of dnd_hub.list_modules() on purpose: this tool
    is the deep validator, list_modules() is the light discovery scan; they may disagree
    (that disagreement — e.g. list_modules says valid but this tool finds a worldbook bug —
    is exactly the point of having both)."""
    out = []
    if not os.path.isdir(packs_root):
        return out
    for name in sorted(os.listdir(packs_root)):
        if name.startswith("_"):
            continue
        pdir = os.path.join(packs_root, name)
        if not os.path.isdir(pdir):
            continue
        if not os.path.exists(os.path.join(pdir, "manifest.json")):
            continue
        out.append(pdir)
    return out


def main(argv):
    if len(argv) == 1:
        # NEW (T-039): no pack arg → validate every packs/*/ under cwd (repo-root convention;
        # scripts/test.ps1 Push-Location's the repo root before calling this).
        packs_root = os.path.join(os.getcwd(), "packs")
        pack_dirs = _discover_packs(packs_root)
        if not pack_dirs:
            print(f"{BAD} no packs found under {packs_root}", file=sys.stderr)
            return 2
        overall_ok = True
        for i, pd in enumerate(pack_dirs):
            if i:
                print()
            rel = os.path.relpath(pd, os.getcwd()).replace("\\", "/")
            ok, _, _ = validate(pd, display=rel)
            overall_ok = overall_ok and ok
        print()
        print("#" * 60)
        print(f"{'PASS' if overall_ok else 'FAIL'}: {len(pack_dirs)} pack(s) checked")
        return 0 if overall_ok else 1

    if len(argv) != 2:
        print("usage: python validate_pack.py [packs/<name>]", file=sys.stderr)
        return 2

    pack_arg = argv[1]
    pack_dir = os.path.abspath(pack_arg)
    if not os.path.isdir(pack_dir):
        print(f"{BAD} pack directory not found: {pack_arg}", file=sys.stderr)
        return 2

    ok, _, _ = validate(pack_dir, display=pack_arg)
    return 0 if ok else 1


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8")   # Windows consoles default to cp/gbk
    except Exception:  # noqa: BLE001
        pass
    sys.exit(main(sys.argv))
