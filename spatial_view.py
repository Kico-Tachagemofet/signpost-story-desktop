"""T-054F optional scene-view (map image + token visualization) support.

Pure module: it reuses ``spatial_graph``'s strict parser / containment / caps but has NO
dependency on ``dnd_hub`` (so hub can call it without a cycle).  It validates the optional
``manifest.scene_view`` descriptor + ``scene-view.json`` + background image *headers*
(structurally, never decoding a whole image), and projects a pinned graph snapshot +
roster/regions into the exact public view DTO the ST map renderer consumes.

Nothing here changes ``spatial.json`` schema, the compiled hash, pinned mechanics, the
state schema, or any movement receipt.  F is a read-only visual layer on top of E.
"""

from __future__ import annotations

import io
import json
import math
import os
import struct
import unicodedata

import spatial_graph as sg


# ── caps (AK/AM §5, §7) ──────────────────────────────────────────────────────
MAX_SCENE_VIEW_BYTES = 1 * 1024 * 1024
MAX_SCENE_VIEW_SCENES = 256
MAX_BACKGROUND_BYTES = 12 * 1024 * 1024
MAX_IMAGE_SIDE_PX = 8192
MAX_IMAGE_PIXELS = 40_000_000
MAX_VIEW_JSON_BYTES = 512 * 1024
MAX_VIEW_NODES = 256
MAX_VIEW_EDGES = 1024
MAX_VIEW_TOKENS = 512
MAX_VIEW_REGIONS = 128
MAX_REGION_ANCHORS = 128
MAX_WORLD_LOCATIONS = 256
MAX_WORLD_EDGES = 1024

VIEW_SCHEMA = 1
UNAVAILABLE_REASONS = {"inactive", "lane", "not_declared", "scene_not_declared",
                       "source_mismatch", "too_large"}
_IMAGE_EXT_MIME = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
                   ".webp": "image/webp"}


class SceneViewError(sg.SpatialGraphError):
    """Same stable (code, message) contract as spatial_graph errors."""


def _fail(code, message):
    raise SceneViewError(code, message)


# ── manifest.scene_view descriptor ───────────────────────────────────────────
def validate_scene_view_descriptor(manifest):
    """Return the normalized descriptor, or ``None`` when absent (absent is legal)."""
    if not isinstance(manifest, dict):
        _fail("SCENE_VIEW_INVALID", "manifest 不是对象")
    if "scene_view" not in manifest:
        return None
    desc = sg._strict_object(manifest.get("scene_view"), required=("schema", "file"),
                             where="manifest.scene_view")
    if isinstance(desc["schema"], bool) or desc["schema"] != 1:
        _fail("SCENE_VIEW_INVALID", "manifest.scene_view.schema 必须为 1")
    ref = desc["file"]
    if (not isinstance(ref, str) or not ref.endswith(".json") or "\\" in ref
            or ref.startswith("/") or _looks_like_drive(ref) or ref.startswith("//")
            or any(ord(ch) < 32 for ch in ref)):
        _fail("SCENE_VIEW_INVALID", "manifest.scene_view.file 必须是安全相对 JSON 路径")
    parts = ref.split("/")
    if not parts or any(part in ("", ".", "..") for part in parts):
        _fail("SCENE_VIEW_INVALID", "manifest.scene_view.file 含空段/dot traversal")
    return {"schema": 1, "file": ref}


def _looks_like_drive(ref):
    return len(ref) >= 2 and ref[1] == ":" and ref[0].isalpha()


def _safe_relative_image_ref(ref, where):
    if (not isinstance(ref, str) or "\\" in ref or ref.startswith("/")
            or _looks_like_drive(ref) or ref.startswith("//")
            or any(ord(ch) < 32 for ch in ref)):
        _fail("SCENE_VIEW_INVALID", f"{where} 必须是安全相对路径")
    parts = ref.split("/")
    if not parts or any(part in ("", ".", "..") for part in parts):
        _fail("SCENE_VIEW_INVALID", f"{where} 含空段/dot traversal")
    ext = ref[ref.rfind("."):].lower() if "." in parts[-1] else ""
    if ext not in _IMAGE_EXT_MIME:
        _fail("SCENE_VIEW_INVALID", f"{where} 扩展名不被支持: {ext!r}")
    return ext


# ── scene-view.json strict schema ────────────────────────────────────────────
def normalize_scene_view_document(raw_bytes, *, scene_ids, location_ids=None):
    if not isinstance(raw_bytes, (bytes, bytearray)) or len(raw_bytes) > MAX_SCENE_VIEW_BYTES:
        _fail("SCENE_VIEW_INVALID", f"scene-view.json 超过 {MAX_SCENE_VIEW_BYTES} bytes")
    author = sg.strict_load_json_bytes(bytes(raw_bytes))   # strict UTF-8/JSON, dup/nonfinite reject
    root = sg._strict_object(author, required=("schema", "scenes"), where="scene_view root")
    if isinstance(root["schema"], bool) or root["schema"] != 1:
        _fail("SCENE_VIEW_INVALID", "scene_view.schema 必须为 1")
    scenes = root["scenes"]
    if not isinstance(scenes, dict) or len(scenes) > MAX_SCENE_VIEW_SCENES:
        _fail("SCENE_VIEW_INVALID", "scene_view.scenes 非法或超限")
    known = set(scene_ids or ())
    known_locations = None if location_ids is None else set(location_ids)
    out = {}
    for scene_id in sorted(scenes):
        if not isinstance(scene_id, str) or sg.SCENE_ID_RE.fullmatch(scene_id) is None:
            _fail("SCENE_VIEW_INVALID", f"scene_view scene id 非法: {scene_id!r}")
        if scene_id not in known:
            _fail("SCENE_VIEW_INVALID", f"scene_view 指向 spatial 未声明的 scene: {scene_id!r}")
        out[scene_id] = _normalize_view_scene(
            scenes[scene_id], scene_id, known_locations=known_locations)
    return {"schema": 1, "scenes": out}


def _normalize_view_scene(scene, scene_id, *, known_locations=None):
    obj = sg._strict_object(scene, required=("audience", "topology"),
                            optional=("background", "title", "location"),
                            where=f"scene_view scene {scene_id}")
    if obj["audience"] != "player":
        _fail("SCENE_VIEW_INVALID", f"scene {scene_id}.audience 只接受 'player'")
    if obj["topology"] != "all":
        _fail("SCENE_VIEW_INVALID", f"scene {scene_id}.topology 只接受 'all'")
    # Optional public display title (T-054G2): same safe-text contract as every other
    # player-visible string (NFC, non-empty, no lead/trail whitespace, no control/format
    # chars, ≤128 scalars / ≤512 UTF-8 bytes).  Absent → None (callers keep the old
    # scene_def_id fallback); it is a display label only, never a rich-text container.
    title = None
    if "title" in scene:
        title = sg._safe_text(scene["title"], 128, 512, f"scene {scene_id}.title")
    location = None
    if "location" in scene:
        location = scene["location"]
        if (not isinstance(location, str)
                or sg.SCENE_ID_RE.fullmatch(location) is None):
            _fail("SCENE_VIEW_INVALID", f"scene {scene_id}.location 非法")
        if known_locations is not None and location not in known_locations:
            _fail("SCENE_VIEW_INVALID",
                  f"scene {scene_id}.location 指向未知 location: {location!r}")
    background = None
    if "background" in scene:
        bg = sg._strict_object(scene["background"], required=("file",), optional=("alt",),
                               where=f"scene {scene_id}.background")
        _safe_relative_image_ref(bg["file"], f"scene {scene_id}.background.file")
        alt = None
        if "alt" in bg:
            alt = sg._safe_text(bg["alt"], 128, 512, f"scene {scene_id}.background.alt")
        background = {"file": bg["file"], "alt": alt}
    return {"audience": "player", "topology": "all", "background": background,
            "title": title, "location": location}


# ── background image header validation (structural; never decodes the image) ──
def image_header(path):
    """Return {'mime','width','height'} for a supported image, or raise SceneViewError.

    Reads only the structural header (magic + dimension fields + animation flags); it
    never decodes pixels and adds no Pillow / network dependency.
    """
    ext = path.suffix.lower()
    expected = _IMAGE_EXT_MIME.get(ext)
    if expected is None:
        _fail("SCENE_VIEW_INVALID", "背景扩展名不被支持")
    try:
        size = path.stat().st_size
    except OSError as exc:
        _fail("SCENE_VIEW_INVALID", f"背景无法 stat: {exc}")
    if size > MAX_BACKGROUND_BYTES:
        _fail("SCENE_VIEW_INVALID", f"背景超过 {MAX_BACKGROUND_BYTES} bytes")
    try:
        with open(path, "rb") as f:
            head = f.read(64)
            mime, (width, height) = _sniff_dims(f, head)
    except SceneViewError:
        raise
    except (OSError, struct.error, ValueError, IndexError) as exc:
        _fail("SCENE_VIEW_INVALID", f"背景头解析失败: {exc}")
    return _finish_header(ext, expected, mime, width, height)


def image_header_from_bytes(body, ext):
    """Same structural validation as :func:`image_header`, but over an in-memory buffer.

    Used by the TOCTOU-safe serving path: the caller reads the file ONCE and the bytes it
    validated here are the exact bytes it returns.
    """
    expected = _IMAGE_EXT_MIME.get(ext)
    if expected is None:
        _fail("SCENE_VIEW_INVALID", "背景扩展名不被支持")
    if not isinstance(body, (bytes, bytearray)) or len(body) > MAX_BACKGROUND_BYTES:
        _fail("SCENE_VIEW_INVALID", f"背景超过 {MAX_BACKGROUND_BYTES} bytes")
    f = io.BytesIO(bytes(body))
    head = f.read(64)
    try:
        mime, (width, height) = _sniff_dims(f, head)
    except SceneViewError:
        raise
    except (struct.error, ValueError, IndexError) as exc:
        _fail("SCENE_VIEW_INVALID", f"背景头解析失败: {exc}")
    return _finish_header(ext, expected, mime, width, height)


def _sniff_dims(f, head):
    """Single shared magic dispatch — the file path and the bytes path can never diverge."""
    if head[:8] == b"\x89PNG\r\n\x1a\n":
        f.seek(8)
        return "image/png", _png_dims(f)
    if head[:2] == b"\xff\xd8":
        return "image/jpeg", _jpeg_dims(f)
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image/webp", _webp_dims(f, head)
    _fail("SCENE_VIEW_INVALID", "背景 magic 不是 PNG/JPEG/WEBP")


def _finish_header(ext, expected, mime, width, height):
    if mime != expected:
        _fail("SCENE_VIEW_INVALID", f"背景扩展名 {ext} 与实际格式 {mime} 不一致")
    if not (isinstance(width, int) and isinstance(height, int) and 1 <= width and 1 <= height):
        _fail("SCENE_VIEW_INVALID", "背景尺寸非法")
    if width > MAX_IMAGE_SIDE_PX or height > MAX_IMAGE_SIDE_PX:
        _fail("SCENE_VIEW_INVALID", f"背景单边超过 {MAX_IMAGE_SIDE_PX}px")
    if width * height > MAX_IMAGE_PIXELS:
        _fail("SCENE_VIEW_INVALID", f"背景总像素超过 {MAX_IMAGE_PIXELS}")
    return {"mime": mime, "width": width, "height": height}


def _png_dims(f):
    # f is positioned just past the 8-byte signature.
    width = height = None
    saw_idat = False
    for _ in range(64):                       # bounded chunk walk; header chunks come first
        header = f.read(8)
        if len(header) < 8:
            break
        length = int.from_bytes(header[:4], "big")
        ctype = header[4:8]
        if length < 0 or length > MAX_BACKGROUND_BYTES:
            _fail("SCENE_VIEW_INVALID", "PNG chunk 长度非法")
        if ctype == b"IHDR":
            data = f.read(13)
            if len(data) < 13:
                _fail("SCENE_VIEW_INVALID", "PNG IHDR 截断")
            width = int.from_bytes(data[0:4], "big")
            height = int.from_bytes(data[4:8], "big")
            f.seek(length - 13 + 4, 1)        # rest of IHDR data (0) + CRC
        elif ctype == b"acTL":
            _fail("SCENE_VIEW_INVALID", "拒绝 APNG 动图")
        elif ctype == b"IDAT":
            saw_idat = True                    # static image confirmed: acTL must precede IDAT
            break
        else:
            f.seek(length + 4, 1)              # skip data + CRC
    if width is None:
        _fail("SCENE_VIEW_INVALID", "PNG 缺 IHDR")
    if not saw_idat:
        # Fail closed: scan bound (or EOF) reached WITHOUT proving the image is static.
        # A delayed acTL (e.g. IHDR + 63 filler chunks + acTL + IDAT) would otherwise pass.
        _fail("SCENE_VIEW_INVALID", "PNG 头部扫描上限内未见 IDAT，无法排除 APNG，拒绝")
    return width, height


def _jpeg_dims(f):
    f.seek(2)                                  # past SOI
    for _ in range(4096):
        marker = f.read(1)
        if not marker:
            break
        if marker != b"\xff":
            continue
        code = f.read(1)
        while code == b"\xff":                 # skip fill bytes
            code = f.read(1)
        if not code:
            break
        m = code[0]
        if m in (0xD8, 0xD9) or 0xD0 <= m <= 0xD7:
            continue                            # no length payload
        seg = f.read(2)
        if len(seg) < 2:
            break
        seglen = int.from_bytes(seg, "big")
        if seglen < 2:
            _fail("SCENE_VIEW_INVALID", "JPEG segment 长度非法")
        if 0xC0 <= m <= 0xCF and m not in (0xC4, 0xC8, 0xCC):
            data = f.read(5)
            if len(data) < 5:
                _fail("SCENE_VIEW_INVALID", "JPEG SOF 截断")
            height = int.from_bytes(data[1:3], "big")
            width = int.from_bytes(data[3:5], "big")
            return width, height
        f.seek(seglen - 2, 1)
    _fail("SCENE_VIEW_INVALID", "JPEG 缺 SOF 尺寸")


def _webp_dims(f, head):
    fourcc = head[12:16]
    if fourcc == b"VP8X":
        f.seek(20)
        payload = f.read(10)
        if len(payload) < 10:
            _fail("SCENE_VIEW_INVALID", "WEBP VP8X 截断")
        flags = payload[0]
        if flags & 0x02:                        # animation flag
            _fail("SCENE_VIEW_INVALID", "拒绝动画 WEBP")
        width = int.from_bytes(payload[4:7], "little") + 1
        height = int.from_bytes(payload[7:10], "little") + 1
        return width, height
    if fourcc == b"VP8 ":
        f.seek(23)                              # past RIFF/WEBP/VP8 hdr + frame tag → start code
        start = f.read(3)
        if start != b"\x9d\x01\x2a":
            _fail("SCENE_VIEW_INVALID", "WEBP VP8 start code 非法")
        dims = f.read(4)
        if len(dims) < 4:
            _fail("SCENE_VIEW_INVALID", "WEBP VP8 尺寸截断")
        width = int.from_bytes(dims[0:2], "little") & 0x3FFF
        height = int.from_bytes(dims[2:4], "little") & 0x3FFF
        return width, height
    if fourcc == b"VP8L":
        f.seek(20)
        sig = f.read(1)
        if sig != b"\x2f":
            _fail("SCENE_VIEW_INVALID", "WEBP VP8L signature 非法")
        bits = f.read(4)
        if len(bits) < 4:
            _fail("SCENE_VIEW_INVALID", "WEBP VP8L 尺寸截断")
        value = int.from_bytes(bits, "little")
        width = (value & 0x3FFF) + 1
        height = ((value >> 14) & 0x3FFF) + 1
        return width, height
    _fail("SCENE_VIEW_INVALID", "WEBP 内层格式非法")


def resolve_background(pack_dir, ref, *, with_bytes=False):
    """Containment-check + header-validate a pack-relative background image.

    ``with_bytes=False`` (validation/DTO path): structural header check only, returns
    {mime,width,height,path}.  ``with_bytes=True`` (serving path): reads the file through a
    SINGLE handle, validates the header on that in-memory buffer, and returns the very same
    buffer as ``bytes`` — no path in the result, so a caller cannot re-open and race a swap
    between validation and response (TOCTOU-safe by construction).
    """
    _safe_relative_image_ref(ref, "background.file")
    path = sg.resolve_pack_file(pack_dir, ref)   # resolve(strict) + relative_to (symlink escape safe)
    if not with_bytes:
        info = image_header(path)
        info["path"] = str(path)
        return info
    try:
        with open(path, "rb") as f:
            if os.fstat(f.fileno()).st_size > MAX_BACKGROUND_BYTES:
                _fail("SCENE_VIEW_INVALID", f"背景超过 {MAX_BACKGROUND_BYTES} bytes")
            body = f.read(MAX_BACKGROUND_BYTES + 1)
    except OSError as exc:
        _fail("SCENE_VIEW_INVALID", f"背景无法读取: {exc}")
    if len(body) > MAX_BACKGROUND_BYTES:
        _fail("SCENE_VIEW_INVALID", f"背景超过 {MAX_BACKGROUND_BYTES} bytes")
    info = image_header_from_bytes(body, path.suffix.lower())
    info["bytes"] = body
    return info


# ── public view DTO projection ───────────────────────────────────────────────
def unavailable(reason):
    if reason not in UNAVAILABLE_REASONS:
        _fail("SCENE_VIEW_INVALID", f"unavailable reason 非法: {reason!r}")
    return {"ok": True, "view_schema": VIEW_SCHEMA, "available": False, "reason": reason}


def _authored_entries(snapshot):
    """Sorted (node_id, name) for authored nodes only, plus a n-index map."""
    nodes = snapshot["mechanics"]["nodes"]
    authored = sorted(nid for nid, rec in nodes.items() if rec.get("kind") == "authored")
    view_of = {nid: f"n{i}" for i, nid in enumerate(authored)}
    return authored, view_of


def _authored_edges(snapshot):
    """Deduplicated authored edges from the pinned provenance (canonical from/to/cost)."""
    edges = snapshot["provenance"]["mechanics"]["edges"]
    return [(e["from"], e["to"], e["cost_ft"], e["id"]) for e in edges]


def _edge_fraction(edge_id, ordinal, steps_total):
    return round(ordinal / steps_total, 6)


def _schematic_positions(authored, edges, coords):
    """Deterministic layout for schematic mode.  Authored coordinates win; the rest get a
    stable BFS-layer placement (component-split, ID-sorted tie-break) → byte-stable."""
    placed = {nid: (coords[nid]["x"], coords[nid]["y"]) for nid in authored if nid in coords}
    missing = [nid for nid in authored if nid not in placed]
    if not missing:
        return placed
    adj = {nid: set() for nid in authored}
    for a, b, _cost, _eid in edges:
        if a in adj and b in adj:
            adj[a].add(b)
            adj[b].add(a)
    remaining = list(missing)
    seen = set(placed)
    layers = []                                   # list of (component, layerindex, [nodes])
    comp_idx = 0
    for root in [n for n in authored if n in missing]:
        if root in seen:
            continue
        frontier = [root]
        depth = 0
        while frontier:
            fresh = [n for n in sorted(frontier) if n not in seen]
            for n in fresh:
                seen.add(n)
            if fresh:
                layers.append((comp_idx, depth, fresh))
            nxt = sorted({m for n in fresh for m in adj[n] if m not in seen and m in missing})
            frontier = nxt
            depth += 1
        comp_idx += 1
    # Map layers to a tidy 0..1 grid in the lower "unplaced" band; deterministic.
    total_layers = max(1, len(layers))
    for li, (_comp, _depth, nodes) in enumerate(layers):
        y = round(0.14 + 0.72 * (li / max(1, total_layers - 1) if total_layers > 1 else 0.5), 6)
        span = len(nodes)
        for ci, nid in enumerate(nodes):
            x = round((ci + 1) / (span + 1), 6)
            placed[nid] = (x, y)
    return placed


def build_view_dto(*, scene_entry, snapshot, coords, tokens, regions,
                   scene_instance_id, revision, scene_def_id, title, background_info,
                   warnings=(), background_url=None, include_destinations=True):
    """Project the authoritative graph runtime into the exact public map DTO.

    ``scene_entry`` = validated scene-view scene ({audience,topology,background}).
    ``coords`` = {authored_node_id: {x,y}} from the re-read, source-verified visual.
    ``tokens`` = [{entity_id,name,side,status,is_current,controllable,node_id|None}].
    ``regions`` = [{region_id,name,node_ids:[...]}] (node_ids may include internal @edge:*).
    ``warnings`` participates in the final serialized-size gate (fail-closed, no partial map).
    """
    authored, view_of = _authored_entries(snapshot)
    if len(authored) > MAX_VIEW_NODES:
        return unavailable("too_large")
    nodes = snapshot["mechanics"]["nodes"]
    labels = {nid: nodes[nid]["name"] for nid in authored}

    has_bg = background_info is not None
    mode = "raster" if has_bg else "schematic"
    if mode == "raster":
        positions = {nid: (coords[nid]["x"], coords[nid]["y"]) for nid in authored if nid in coords}
    else:
        positions = _schematic_positions(authored, _authored_edges(snapshot), coords)

    dto_nodes = []
    for nid in authored:
        entry = {"view_id": view_of[nid], "label": labels[nid]}
        if include_destinations:
            entry["destination"] = {"model": "graph", "node_id": nid}
        if nid in positions:
            entry["x"], entry["y"] = positions[nid]
        else:
            entry["x"], entry["y"] = None, None
        dto_nodes.append(entry)

    edges = _authored_edges(snapshot)
    if len(edges) > MAX_VIEW_EDGES:
        return unavailable("too_large")
    seen_edge, dto_edges = set(), []
    for a, b, cost, _eid in sorted(edges, key=lambda e: (view_of[e[0]], view_of[e[1]], e[3])):
        va, vb = view_of[a], view_of[b]
        key = (va, vb)
        parallel = sum(1 for e in dto_edges if (e["from"], e["to"]) == key)
        dto_edges.append({"from": va, "to": vb, "cost_ft": cost, "parallel": parallel})

    dto_tokens = _project_tokens(tokens, view_of, labels, nodes, snapshot)
    if len(dto_tokens) > MAX_VIEW_TOKENS:
        return unavailable("too_large")
    dto_regions = _project_regions(regions, view_of, labels, nodes, snapshot)
    if dto_regions is None or len(dto_regions) > MAX_VIEW_REGIONS:
        return unavailable("too_large")   # any region over the anchor cap = whole view too_large

    dto_background = None
    if has_bg:
        if background_url is None:
            background_url = f"/dnd/spatial/asset/background?scene_instance_id={scene_instance_id}"
        dto_background = {
            "url": background_url,
            "mime": background_info["mime"], "width_px": background_info["width"],
            "height_px": background_info["height"], "alt": scene_entry["background"].get("alt")}

    dto = {
        "ok": True, "view_schema": VIEW_SCHEMA, "available": True,
        "scene_instance_id": scene_instance_id, "revision": revision, "model": "graph",
        "scene_def_id": scene_def_id, "title": title, "background": dto_background,
        "layout": {"mode": mode, "nodes": dto_nodes, "edges": dto_edges},
        "tokens": dto_tokens, "regions": dto_regions, "warnings": list(warnings)}
    # Final fail-closed size gate on the FastAPI-equivalent serialization (compact
    # separators, ensure_ascii=False) — never ship a partial/truncated map instead.
    wire = json.dumps(dto, ensure_ascii=False, allow_nan=False,
                      separators=(",", ":")).encode("utf-8")
    if len(wire) > MAX_VIEW_JSON_BYTES:
        return unavailable("too_large")
    return dto


def build_world_view_dto(*, map_doc, current_location, title, view_key):
    """Build a static, player-facing schematic of the already-public campaign map.

    The DTO deliberately has no ``destination`` fields: clicking a world node is browsing,
    never travel.  Only location ids/names and authored exits already present in ``map.json``
    are projected; descriptions and every encounter/spatial selector remain outside the view.
    """
    if not isinstance(map_doc, dict):
        _fail("SCENE_VIEW_INVALID", "map.json 顶层不是对象")
    locations = map_doc.get("locations")
    if not isinstance(locations, dict) or not locations or len(locations) > MAX_WORLD_LOCATIONS:
        _fail("SCENE_VIEW_INVALID", "map.locations 非法、为空或超限")
    authored = sorted(locations)
    for location_id in authored:
        if not isinstance(location_id, str) or sg.SCENE_ID_RE.fullmatch(location_id) is None:
            _fail("SCENE_VIEW_INVALID", f"map location id 非法: {location_id!r}")
    view_of = {location_id: f"l{i}" for i, location_id in enumerate(authored)}
    labels = {}
    edge_pairs = set()
    for location_id in authored:
        rec = locations[location_id]
        if not isinstance(rec, dict):
            _fail("SCENE_VIEW_INVALID", f"map location {location_id} 不是对象")
        labels[location_id] = sg._safe_text(
            rec.get("name"), 128, 512, f"map location {location_id}.name")
        exits = rec.get("exits", [])
        exit_ids = list(exits.keys()) if isinstance(exits, dict) else exits
        if not isinstance(exit_ids, list):
            _fail("SCENE_VIEW_INVALID", f"map location {location_id}.exits 非法")
        for other in exit_ids:
            if not isinstance(other, str) or other not in locations:
                _fail("SCENE_VIEW_INVALID",
                      f"map location {location_id}.exits 指向未知 location: {other!r}")
            if other != location_id:
                edge_pairs.add(tuple(sorted((location_id, other))))
    if len(edge_pairs) > MAX_WORLD_EDGES:
        return unavailable("too_large")

    # A deterministic overview, not a distance model: current location sits in the centre
    # and the remaining public locations form a ring.  Map exits remain the only ink lines.
    positions = {}
    if current_location in locations:
        positions[current_location] = (0.5, 0.5)
        ring = [location_id for location_id in authored if location_id != current_location]
    else:
        ring = list(authored)
    if len(ring) == 1 and not positions:
        positions[ring[0]] = (0.5, 0.5)
    else:
        for index, location_id in enumerate(ring):
            angle = -math.pi / 2 + (2 * math.pi * index / max(1, len(ring)))
            positions[location_id] = (
                round(0.5 + math.cos(angle) * 0.34, 6),
                round(0.5 + math.sin(angle) * 0.34, 6))

    dto_nodes = [{
        "view_id": view_of[location_id], "label": labels[location_id],
        "x": positions[location_id][0], "y": positions[location_id][1],
    } for location_id in authored]
    dto_edges = [{
        "from": view_of[a], "to": view_of[b], "cost_ft": None, "parallel": 0,
    } for a, b in sorted(edge_pairs)]
    dto_tokens = []
    if current_location in locations:
        dto_tokens.append({
            "entity_id": "map-current-party", "name": "当前队伍", "side": "party",
            "status": "active", "is_current": False, "controllable": False,
            "position": {"kind": "node", "view_id": view_of[current_location],
                         "label": labels[current_location]},
        })
    dto = {
        "ok": True, "view_schema": VIEW_SCHEMA, "available": True,
        "scene_instance_id": view_key, "revision": 0, "model": "graph",
        "scene_def_id": "world", "view_kind": "world",
        "title": sg._safe_text(title, 128, 512, "world map title"),
        "background": None,
        "layout": {"mode": "schematic", "nodes": dto_nodes, "edges": dto_edges},
        "tokens": dto_tokens, "regions": [], "warnings": [],
    }
    wire = json.dumps(dto, ensure_ascii=False, allow_nan=False,
                      separators=(",", ":")).encode("utf-8")
    if len(wire) > MAX_VIEW_JSON_BYTES:
        return unavailable("too_large")
    return dto


def _node_position_projection(node_id, view_of, labels, nodes, snapshot):
    """Public position for a locator's node_id: authored → node anchor; internal → edge
    progress (never leaks @edge:* raw id)."""
    rec = nodes.get(node_id)
    if rec is None:
        return None
    if rec.get("kind") == "authored":
        return {"kind": "node", "view_id": view_of.get(node_id), "label": labels.get(node_id)}
    edge_id = rec.get("edge_id")
    ordinal = rec.get("ordinal")
    total = rec.get("steps_total")
    endpoints = _edge_endpoints(snapshot, edge_id)
    if endpoints is None:
        return None
    a, b = endpoints
    return {"kind": "edge", "from": view_of.get(a), "to": view_of.get(b),
            "fraction": _edge_fraction(edge_id, ordinal, total), "label": "途中"}


def _edge_endpoints(snapshot, edge_id):
    for e in snapshot["provenance"]["mechanics"]["edges"]:
        if e["id"] == edge_id:
            return e["from"], e["to"]
    return None


def _project_tokens(tokens, view_of, labels, nodes, snapshot):
    out = []
    for tok in tokens:
        position = None
        node_id = tok.get("node_id")
        if node_id is not None:
            position = _node_position_projection(node_id, view_of, labels, nodes, snapshot)
        out.append({
            "entity_id": tok["entity_id"], "name": tok["name"], "side": tok["side"],
            "status": tok["status"], "is_current": bool(tok.get("is_current")),
            "controllable": bool(tok.get("controllable")), "position": position})
    return out


def _project_regions(regions, view_of, labels, nodes, snapshot):
    """Project regions, or return ``None`` (→ too_large) when any region exceeds the anchor
    cap — never silently truncate a region's anchors."""
    out = []
    for region in regions:
        node_ids = region.get("node_ids", [])
        if len(node_ids) > MAX_REGION_ANCHORS:
            return None
        anchors = []
        for node_id in node_ids:
            projected = _node_position_projection(node_id, view_of, labels, nodes, snapshot)
            if projected is None:
                continue
            anchors.append(projected)
        out.append({"region_id": region["region_id"], "name": region["name"], "anchors": anchors})
    return out
