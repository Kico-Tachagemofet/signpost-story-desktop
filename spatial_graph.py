"""T-054E optional encounter-graph loader/compiler.

The module deliberately has no dependency on dnd_hub.  Pack validation and the
runtime can therefore share one strict parser and one deterministic compiler
without importing each other.  Runtime callers pin the returned scene snapshot;
none of the path helpers below re-open the authored file.
"""

from __future__ import annotations

import hashlib
import heapq
import json
import os
import re
import unicodedata
from pathlib import Path


MAX_FILE_BYTES = 4 * 1024 * 1024
MAX_SCENES = 256
MAX_AUTHORED_NODES = 512
MAX_AUTHORED_EDGES = 2048
MAX_COMPILED_NODES = 4096
MAX_COMPILED_ARCS = 8192
MAX_COMPILED_BYTES = 8 * 1024 * 1024
MAX_EXITS = 64
MAX_POSITIONS = 512
MAX_TAGS = 16

SCENE_ID_RE = re.compile(r"^[a-z][a-z0-9_.-]{0,127}$")
NODE_ID_RE = re.compile(r"^[a-z][a-z0-9_-]{0,63}$")
HEX64_RE = re.compile(r"^[0-9a-f]{64}$")


class SpatialGraphError(ValueError):
    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(f"{code}: {message}")


def _fail(code: str, message: str):
    raise SpatialGraphError(code, message)


def canonical_bytes(value) -> bytes:
    try:
        return json.dumps(value, ensure_ascii=False, sort_keys=True,
                          separators=(",", ":"), allow_nan=False).encode("utf-8")
    except (TypeError, ValueError) as exc:
        _fail("SPATIAL_SCENE_INVALID", f"数据不可 canonical JSON: {exc}")


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _strict_object(value, *, required=(), optional=(), comments=False, where="对象"):
    if not isinstance(value, dict):
        _fail("SPATIAL_SCENE_INVALID", f"{where} 必须是对象")
    keys = set(value)
    allowed = set(required) | set(optional)
    extras = {key for key in keys - allowed if not (comments and isinstance(key, str) and key.startswith("_"))}
    missing = set(required) - keys
    if missing or extras:
        _fail("SPATIAL_SCENE_INVALID", f"{where} 键集合非法 missing={sorted(missing)} extra={sorted(extras)}")
    return value


def _strict_int(value, lo, hi, where):
    if isinstance(value, bool) or not isinstance(value, int) or not lo <= value <= hi:
        _fail("SPATIAL_SCENE_INVALID", f"{where} 必须是真整数 {lo}..{hi}")
    return value


def _is_noncharacter(ch: str) -> bool:
    code = ord(ch)
    return 0xFDD0 <= code <= 0xFDEF or (code & 0xFFFF) in (0xFFFE, 0xFFFF)


def _safe_text(value, max_scalars, max_bytes, where, *, identifier=False):
    if not isinstance(value, str):
        _fail("SPATIAL_SCENE_INVALID", f"{where} 必须是字符串")
    value = unicodedata.normalize("NFC", value)
    if not value or value != value.strip() or len(value) > max_scalars or len(value.encode("utf-8")) > max_bytes:
        _fail("SPATIAL_SCENE_INVALID", f"{where} 为空、首尾空白或超长")
    if any(unicodedata.category(ch) in ("Cc", "Cf", "Cs") or _is_noncharacter(ch) for ch in value):
        _fail("SPATIAL_SCENE_INVALID", f"{where} 含控制/格式/代理/noncharacter")
    return value


def _safe_id(value, pattern, where):
    if not isinstance(value, str) or pattern.fullmatch(value) is None:
        _fail("SPATIAL_SCENE_INVALID", f"{where} ID 非法: {value!r}")
    return value


def _normalize_tags(value, where):
    if not isinstance(value, list) or len(value) > MAX_TAGS:
        _fail("SPATIAL_SCENE_INVALID", f"{where}.tags 非法或超过 {MAX_TAGS}")
    tags = [_safe_text(tag, 64, 256, f"{where}.tag") for tag in value]
    if len(tags) != len(set(tags)):
        _fail("SPATIAL_SCENE_INVALID", f"{where}.tags NFC 后重复")
    return sorted(tags, key=lambda s: s.encode("utf-8"))


def _pairs_no_duplicates(pairs):
    out = {}
    for key, value in pairs:
        if key in out:
            _fail("SPATIAL_PACK_INVALID", f"JSON duplicate key: {key!r}")
        out[key] = value
    return out


def strict_load_json_bytes(raw: bytes):
    if not isinstance(raw, (bytes, bytearray)) or len(raw) > MAX_FILE_BYTES:
        _fail("SPATIAL_PACK_INVALID", f"spatial.json 超过 {MAX_FILE_BYTES} bytes")
    try:
        text = bytes(raw).decode("utf-8", errors="strict")
        return json.loads(text, object_pairs_hook=_pairs_no_duplicates,
                          parse_constant=lambda value: _fail("SPATIAL_PACK_INVALID", f"非有限数 {value}"))
    except SpatialGraphError:
        raise
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        _fail("SPATIAL_PACK_INVALID", f"JSON/UTF-8 解析失败: {exc}")


def validate_descriptor(manifest):
    if not isinstance(manifest, dict):
        _fail("SPATIAL_PACK_INVALID", "manifest 不是对象")
    if "spatial" not in manifest:
        return None
    desc = _strict_object(manifest.get("spatial"), required=("schema", "file", "fallback"),
                          where="manifest.spatial")
    if isinstance(desc["schema"], bool) or desc["schema"] != 1 or desc["fallback"] != "lane":
        _fail("SPATIAL_PACK_INVALID", "manifest.spatial schema/fallback 非法")
    if isinstance(manifest.get("engine_min"), bool) or manifest.get("engine_min") != 7:
        _fail("SPATIAL_PACK_INVALID", "声明 spatial 时 engine_min 必须精确等于 7")
    ref = desc["file"]
    if (not isinstance(ref, str) or not ref.endswith(".json") or "\\" in ref
            or ref.startswith("/") or re.match(r"^[A-Za-z]:", ref) or ref.startswith("//")
            or any(ord(ch) < 32 for ch in ref)):
        _fail("SPATIAL_PACK_INVALID", "manifest.spatial.file 必须是安全相对 JSON 路径")
    parts = ref.split("/")
    if not parts or any(part in ("", ".", "..") for part in parts):
        _fail("SPATIAL_PACK_INVALID", "manifest.spatial.file 含空段/dot traversal")
    return {"schema": 1, "file": ref, "fallback": "lane"}


def resolve_pack_file(pack_dir, ref):
    try:
        root = Path(pack_dir).resolve(strict=True)
        candidate = (root / ref).resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        _fail("SPATIAL_PACK_INVALID", f"spatial.file 不存在或无法解析: {exc}")
    try:
        candidate.relative_to(root)
    except ValueError:
        _fail("SPATIAL_PACK_INVALID", "spatial.file 逃出 pack root")
    if not candidate.is_file():
        _fail("SPATIAL_PACK_INVALID", "spatial.file 不是普通文件")
    # Junction/symlink escapes have already been caught by resolve+relative_to.
    return candidate


def normalize_spatial_document(author, *, locations=None, encounter_rows=None):
    root = _strict_object(author, required=("schema", "scenes"), optional=("location_defaults",),
                          comments=True, where="spatial root")
    if isinstance(root["schema"], bool) or root["schema"] != 1:
        _fail("SPATIAL_PACK_INVALID", "spatial.schema 必须为 1")
    scenes = root["scenes"]
    if not isinstance(scenes, dict) or len(scenes) > MAX_SCENES:
        _fail("SPATIAL_PACK_INVALID", "scenes 非法或超限")
    normalized_scenes = {}
    for scene_id in sorted(scenes):
        _safe_id(scene_id, SCENE_ID_RE, "scene")
        normalized_scenes[scene_id] = normalize_scene(scenes[scene_id])
    defaults = root.get("location_defaults", {})
    if not isinstance(defaults, dict) or len(defaults) > MAX_SCENES:
        _fail("SPATIAL_PACK_INVALID", "location_defaults 非法或超限")
    location_ids = set(locations or [])
    normalized_defaults = {}
    for location_id in sorted(defaults):
        scene_id = defaults[location_id]
        if not isinstance(location_id, str) or (location_ids and location_id not in location_ids):
            _fail("SPATIAL_PACK_INVALID", f"location default 指向未知 location: {location_id!r}")
        if scene_id not in normalized_scenes:
            _fail("SPATIAL_SCENE_NOT_FOUND", f"location {location_id} 指向未知 scene {scene_id!r}")
        normalized_defaults[location_id] = scene_id
    normalized = {"schema": 1, "location_defaults": normalized_defaults,
                  "scenes": normalized_scenes}
    for encounter in encounter_rows or []:
        if not isinstance(encounter, dict):
            continue
        scene_id = encounter.get("spatial_scene")
        spawn = encounter.get("spawn_node")
        party_spawn = encounter.get("party_spawn_node")
        if scene_id is not None and scene_id != "$lane" and scene_id not in normalized_scenes:
            _fail("SPATIAL_SCENE_NOT_FOUND", f"encounter 指向未知 scene {scene_id!r}")
        selected = normalized_scenes.get(scene_id) if scene_id not in (None, "$lane") else None
        if spawn is not None or party_spawn is not None:
            if selected is None:
                _fail("SPATIAL_SCENE_INVALID",
                      "spawn_node/party_spawn_node 需要明确 graph spatial_scene")
            if spawn is not None and spawn not in selected["mechanics"]["nodes"]:
                _fail("SPATIAL_LOCATOR_INVALID", f"encounter spawn_node 不存在: {spawn!r}")
            if party_spawn is not None and party_spawn not in selected["mechanics"]["nodes"]:
                _fail("SPATIAL_LOCATOR_INVALID",
                      f"encounter party_spawn_node 不存在: {party_spawn!r}")
    return normalized


def normalize_scene(author_scene):
    scene = _strict_object(author_scene, required=("mechanics",), optional=("environment", "visual"),
                           comments=True, where="scene")
    mechanics = _strict_object(scene["mechanics"],
                              required=("model", "step_ft", "nodes", "edges", "starts"),
                              where="mechanics")
    if mechanics["model"] != "graph" or isinstance(mechanics["step_ft"], bool) or mechanics["step_ft"] != 5:
        _fail("SPATIAL_SCENE_INVALID", "mechanics.model/step_ft 必须是 graph/5")
    nodes = mechanics["nodes"]
    if not isinstance(nodes, dict) or not 1 <= len(nodes) <= MAX_AUTHORED_NODES:
        _fail("SPATIAL_SCENE_INVALID", "authored nodes 必须 1..512")
    nnodes = {}
    for node_id in sorted(nodes):
        _safe_id(node_id, NODE_ID_RE, "node")
        rec = _strict_object(nodes[node_id], required=("name",), optional=("capacity", "tags"),
                             where=f"node {node_id}")
        nnodes[node_id] = {
            "name": _safe_text(rec["name"], 128, 512, f"node {node_id}.name"),
            "capacity": _strict_int(rec.get("capacity", 512), 1, 512, f"node {node_id}.capacity"),
            "tags": _normalize_tags(rec.get("tags", []), f"node {node_id}"),
        }
    edges = mechanics["edges"]
    if not isinstance(edges, list) or len(edges) > MAX_AUTHORED_EDGES:
        _fail("SPATIAL_SCENE_INVALID", "edges 非法或超限")
    nedges, edge_ids = [], set()
    for idx, raw in enumerate(edges):
        edge = _strict_object(raw, required=("id", "from", "to", "cost_ft"),
                              optional=("capacity", "tags"), where=f"edge[{idx}]")
        edge_id = _safe_id(edge["id"], NODE_ID_RE, "edge")
        if edge_id in edge_ids:
            _fail("SPATIAL_SCENE_INVALID", f"edge ID 重复: {edge_id}")
        edge_ids.add(edge_id)
        start, end = edge["from"], edge["to"]
        if start not in nnodes or end not in nnodes or start == end:
            _fail("SPATIAL_SCENE_INVALID", f"edge {edge_id} 端点不存在或自环")
        cost = _strict_int(edge["cost_ft"], 5, 1000, f"edge {edge_id}.cost_ft")
        if cost % 5:
            _fail("SPATIAL_SCENE_INVALID", f"edge {edge_id}.cost_ft 不是 5ft 倍数")
        nedges.append({"id": edge_id, "from": start, "to": end, "cost_ft": cost,
                       "capacity": _strict_int(edge.get("capacity", 512), 1, 512,
                                               f"edge {edge_id}.capacity"),
                       "tags": _normalize_tags(edge.get("tags", []), f"edge {edge_id}")})
    nedges.sort(key=lambda e: e["id"])
    starts = _strict_object(mechanics["starts"], required=("party", "foes"), where="starts")
    if starts["party"] not in nnodes or starts["foes"] not in nnodes:
        _fail("SPATIAL_SCENE_INVALID", "starts 必须指 authored node")
    environment = _strict_object(scene.get("environment", {}), optional=("exits",), where="environment")
    exits = environment.get("exits", [])
    if not isinstance(exits, list) or len(exits) > MAX_EXITS:
        _fail("SPATIAL_SCENE_INVALID", "environment.exits 非法或超限")
    nexits, exit_ids = [], set()
    for idx, raw in enumerate(exits):
        exit_rec = _strict_object(raw, required=("id", "node", "priority"), where=f"exit[{idx}]")
        exit_id = _safe_id(exit_rec["id"], NODE_ID_RE, "exit")
        if exit_id in exit_ids or exit_rec["node"] not in nnodes:
            _fail("SPATIAL_SCENE_INVALID", f"exit {exit_id} 重复或节点不存在")
        exit_ids.add(exit_id)
        nexits.append({"id": exit_id, "node": exit_rec["node"],
                       "priority": _strict_int(exit_rec["priority"], 0, 1000,
                                               f"exit {exit_id}.priority")})
    nexits.sort(key=lambda x: (x["priority"], x["id"]))
    visual = _strict_object(scene.get("visual", {"schema": 1}), required=("schema",),
                            optional=("node_positions",), where="visual")
    if isinstance(visual["schema"], bool) or visual["schema"] != 1:
        _fail("SPATIAL_SCENE_INVALID", "visual.schema 必须为 1")
    positions = visual.get("node_positions", {})
    if not isinstance(positions, dict) or len(positions) > MAX_POSITIONS:
        _fail("SPATIAL_SCENE_INVALID", "visual.node_positions 非法或超限")
    npositions = {}
    for node_id in sorted(positions):
        if node_id not in nnodes:
            _fail("SPATIAL_SCENE_INVALID", f"visual position 指向未知 node {node_id}")
        pos = _strict_object(positions[node_id], required=("x", "y"), where=f"visual {node_id}")
        coords = []
        for axis in ("x", "y"):
            value = pos[axis]
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= 1:
                _fail("SPATIAL_SCENE_INVALID", f"visual {node_id}.{axis} 非法")
            coords.append(value)
        npositions[node_id] = {"x": coords[0], "y": coords[1]}
    return {"mechanics": {"model": "graph", "step_ft": 5, "nodes": nnodes,
                            "edges": nedges,
                            "starts": {"party": starts["party"], "foes": starts["foes"]}},
            "environment": {"exits": nexits},
            "visual": {"schema": 1, "node_positions": npositions}}


def _compile_mechanics_environment(authored_mechanics, environment):
    """Pure, deterministic compile core shared by ``compile_scene`` and the runtime
    snapshot validator.  It consumes only the *authored* mechanics (authored nodes +
    weighted edges + starts) and environment exits, so the validator can recompile a
    pinned snapshot from its retained provenance and exact-compare the result.  There
    is exactly one compiler; the two callers cannot drift."""
    nodes = {}
    for node_id, rec in sorted(authored_mechanics["nodes"].items()):
        nodes[node_id] = {"kind": "authored", "name": rec["name"],
                          "capacity": rec["capacity"], "tags": list(rec["tags"])}
    arcs = []
    for edge in authored_mechanics["edges"]:
        steps = edge["cost_ft"] // 5
        chain = [edge["from"]]
        for ordinal in range(1, steps):
            internal_id = f"@edge:{edge['id']}:{ordinal}"
            nodes[internal_id] = {"kind": "edge_step",
                                  "name": f"途中（{edge['id']} {ordinal}/{steps}）",
                                  "capacity": edge["capacity"], "tags": list(edge["tags"]),
                                  "edge_id": edge["id"], "ordinal": ordinal,
                                  "steps_total": steps}
            chain.append(internal_id)
        chain.append(edge["to"])
        for start, end in zip(chain, chain[1:]):
            arcs.append({"from": start, "to": end, "edge_id": edge["id"], "cost_steps": 1})
            arcs.append({"from": end, "to": start, "edge_id": edge["id"], "cost_steps": 1})
    nodes = {key: nodes[key] for key in sorted(nodes)}
    arcs.sort(key=lambda arc: (arc["from"], arc["to"], arc["edge_id"]))
    if len(nodes) > MAX_COMPILED_NODES or len(arcs) > MAX_COMPILED_ARCS:
        _fail("SPATIAL_SCENE_TOO_LARGE", "compiled nodes/arcs 超限")
    mechanics = {"model": "graph", "step_ft": 5, "nodes": nodes, "arcs": arcs,
                 "starts": dict(authored_mechanics["starts"])}
    environment_out = {"exits": list(environment["exits"])}
    return mechanics, environment_out


def compile_scene(normalized_scene, *, module_id, source_file, file_sha256, scene_def_id):
    # normalize_scene also enforces the normalized tree; its canonical output is
    # identical when defaults were already materialized.
    normalized = normalize_scene(normalized_scene)
    # Retained authored provenance: the canonical, defaults-materialized *source*
    # mechanics + environment (weighted edges, not compiled arcs).  Pinning it lets a
    # runtime validator deterministically recompile and exact-compare the arc tree, so
    # editing only the compiled tree and re-signing its hash no longer validates.
    provenance = {"mechanics": normalized["mechanics"],
                  "environment": normalized["environment"]}
    mechanics, environment = _compile_mechanics_environment(
        normalized["mechanics"], normalized["environment"])
    compiled = {"mechanics": mechanics, "environment": environment}
    compiled_raw = canonical_bytes(compiled)
    if len(compiled_raw) > MAX_COMPILED_BYTES:
        _fail("SPATIAL_SCENE_TOO_LARGE", "compiled canonical bytes 超过 8MiB")
    scene_raw = canonical_bytes(normalized)
    source_raw = canonical_bytes(provenance)
    snapshot = {"schema": 1, "module_id": module_id, "source_file": source_file,
                "file_sha256": file_sha256, "scene_def_id": scene_def_id,
                "scene_sha256": sha256_bytes(scene_raw),
                "compiled_sha256": sha256_bytes(compiled_raw),
                "compiled_bytes": len(compiled_raw),
                "source_sha256": sha256_bytes(source_raw),
                "provenance": provenance, "mechanics": mechanics,
                "environment": environment}
    err = snapshot_error(snapshot)
    if err:
        _fail(err[0], err[1])
    return snapshot


def load_pack_spatial(pack_dir, manifest, *, locations=None, encounter_rows=None):
    descriptor = validate_descriptor(manifest)
    if descriptor is None:
        return None
    path = resolve_pack_file(pack_dir, descriptor["file"])
    raw = path.read_bytes()
    author = strict_load_json_bytes(raw)
    normalized = normalize_spatial_document(author, locations=locations,
                                            encounter_rows=encounter_rows)
    return {"descriptor": descriptor, "path": str(path), "file_sha256": sha256_bytes(raw),
            "normalized": normalized}


_INTERNAL_NODE_RE = re.compile(r"^@edge:([a-z][a-z0-9_-]{0,63}):([1-9][0-9]*)$")


def _snapshot_text_ok(value, max_scalars, max_bytes):
    if not isinstance(value, str):
        return False
    try:
        encoded = value.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return (bool(value) and value == value.strip()
            and value == unicodedata.normalize("NFC", value)
            and len(value) <= max_scalars and len(encoded) <= max_bytes
            and not any(unicodedata.category(ch) in ("Cc", "Cf", "Cs")
                        or _is_noncharacter(ch) for ch in value))


def _snapshot_tags_ok(tags):
    return (isinstance(tags, list) and len(tags) <= MAX_TAGS
            and all(_snapshot_text_ok(tag, 64, 256) for tag in tags)
            and len(tags) == len(set(tags))
            and tags == sorted(tags, key=lambda value: value.encode("utf-8")))


def _snapshot_error_impl(snapshot):
    required = {"schema", "module_id", "source_file", "file_sha256", "scene_def_id",
                "scene_sha256", "compiled_sha256", "compiled_bytes", "source_sha256",
                "provenance", "mechanics", "environment"}
    if not isinstance(snapshot, dict) or set(snapshot) != required:
        return "SPATIAL_SCENE_HASH_MISMATCH", "scene_snapshot 键集合非法"
    if isinstance(snapshot["schema"], bool) or snapshot["schema"] != 1:
        return "SPATIAL_SCENE_HASH_MISMATCH", "scene_snapshot.schema 非法"
    source_file = snapshot["source_file"]
    if (not _snapshot_text_ok(snapshot["module_id"], 128, 512)
            or not _snapshot_text_ok(source_file, 512, 2048) or not source_file.endswith(".json")
            or "\\" in source_file or source_file.startswith("/")
            or re.match(r"^[A-Za-z]:", source_file) or source_file.startswith("//")
            or any(part in ("", ".", "..") for part in source_file.split("/"))
            or not isinstance(snapshot["scene_def_id"], str)
            or SCENE_ID_RE.fullmatch(snapshot["scene_def_id"]) is None
            or any(not isinstance(snapshot[key], str)
                   or HEX64_RE.fullmatch(snapshot[key]) is None
                   for key in ("file_sha256", "scene_sha256", "compiled_sha256", "source_sha256"))):
        return "SPATIAL_SCENE_HASH_MISMATCH", "scene_snapshot identity/hash 非法"
    mechanics, environment = snapshot["mechanics"], snapshot["environment"]
    if not isinstance(mechanics, dict) or set(mechanics) != {"model", "step_ft", "nodes", "arcs", "starts"}:
        return "SPATIAL_SCENE_HASH_MISMATCH", "pinned mechanics 键集合非法"
    if mechanics["model"] != "graph" or mechanics["step_ft"] != 5 or isinstance(mechanics["step_ft"], bool):
        return "SPATIAL_SCENE_HASH_MISMATCH", "pinned mechanics model/step 非法"
    nodes, arcs, starts = mechanics["nodes"], mechanics["arcs"], mechanics["starts"]
    if not isinstance(nodes, dict) or not 1 <= len(nodes) <= MAX_COMPILED_NODES:
        return "SPATIAL_SCENE_TOO_LARGE", "pinned nodes 非法或超限"
    authored_ids = set()
    edge_steps = {}
    for node_id, rec in nodes.items():
        if not isinstance(node_id, str) or not isinstance(rec, dict):
            return "SPATIAL_SCENE_HASH_MISMATCH", "pinned node 非法"
        if rec.get("kind") == "authored":
            expected = {"kind", "name", "capacity", "tags"}
            if NODE_ID_RE.fullmatch(node_id) is None:
                return "SPATIAL_SCENE_HASH_MISMATCH", "authored node ID 非法"
            authored_ids.add(node_id)
        elif rec.get("kind") == "edge_step":
            expected = {"kind", "name", "capacity", "tags", "edge_id", "ordinal", "steps_total"}
            match = _INTERNAL_NODE_RE.fullmatch(node_id)
            if (match is None or not isinstance(rec.get("edge_id"), str)
                    or NODE_ID_RE.fullmatch(rec["edge_id"]) is None
                    or not isinstance(rec.get("ordinal"), int) or isinstance(rec.get("ordinal"), bool)
                    or not isinstance(rec.get("steps_total"), int) or isinstance(rec.get("steps_total"), bool)
                    or not 2 <= rec["steps_total"] <= 200
                    or not 1 <= rec["ordinal"] < rec["steps_total"]
                    or match.group(1) != rec["edge_id"]
                    or int(match.group(2)) != rec["ordinal"]):
                return "SPATIAL_SCENE_HASH_MISMATCH", "edge_step ID/ordinal 非法"
        else:
            return "SPATIAL_SCENE_HASH_MISMATCH", "pinned node kind 非法"
        if (set(rec) != expected or not isinstance(rec.get("capacity"), int)
                or isinstance(rec.get("capacity"), bool) or not 1 <= rec["capacity"] <= 512):
            return "SPATIAL_SCENE_HASH_MISMATCH", "pinned node record 非法"
        if not _snapshot_text_ok(rec.get("name"), 128, 512) or not _snapshot_tags_ok(rec.get("tags")):
            return "SPATIAL_SCENE_HASH_MISMATCH", "pinned node display/tags 非法"
        if rec.get("kind") == "edge_step":
            edge_id, ordinal, total = rec["edge_id"], rec["ordinal"], rec["steps_total"]
            if rec["name"] != f"途中（{edge_id} {ordinal}/{total}）":
                return "SPATIAL_SCENE_HASH_MISMATCH", "edge_step name 与编译关系不一致"
            group = edge_steps.setdefault(edge_id, {"total": total,
                                                     "capacity": rec["capacity"],
                                                     "tags": rec["tags"], "nodes": {}})
            if (group["total"] != total or group["capacity"] != rec["capacity"]
                    or group["tags"] != rec["tags"] or ordinal in group["nodes"]):
                return "SPATIAL_SCENE_HASH_MISMATCH", "edge_step metadata/ordinal 不一致"
            group["nodes"][ordinal] = node_id
    if not isinstance(arcs, list) or len(arcs) > MAX_COMPILED_ARCS:
        return "SPATIAL_SCENE_TOO_LARGE", "pinned arcs 非法或超限"
    arc_keys, reverse, arcs_by_edge = set(), set(), {}
    for arc in arcs:
        if (not isinstance(arc, dict) or set(arc) != {"from", "to", "edge_id", "cost_steps"}
                or isinstance(arc.get("cost_steps"), bool) or arc.get("cost_steps") != 1
                or not isinstance(arc.get("from"), str) or not isinstance(arc.get("to"), str)
                or not isinstance(arc.get("edge_id"), str)
                or NODE_ID_RE.fullmatch(arc["edge_id"]) is None):
            return "SPATIAL_SCENE_HASH_MISMATCH", "pinned arc record 非法"
        if arc["from"] not in nodes or arc["to"] not in nodes or arc["from"] == arc["to"]:
            return "SPATIAL_SCENE_HASH_MISMATCH", "pinned arc endpoint 非法"
        key = (arc["from"], arc["to"], arc["edge_id"])
        if key in arc_keys:
            return "SPATIAL_SCENE_HASH_MISMATCH", "pinned arc 重复"
        arc_keys.add(key)
        reverse.add((arc["to"], arc["from"], arc["edge_id"]))
        arcs_by_edge.setdefault(arc["edge_id"], set()).add((arc["from"], arc["to"]))
    if arc_keys != reverse:
        return "SPATIAL_SCENE_HASH_MISMATCH", "pinned unit link 缺反向 arc"
    if arcs != sorted(arcs, key=lambda arc: (arc["from"], arc["to"], arc["edge_id"])):
        return "SPATIAL_SCENE_HASH_MISMATCH", "pinned arcs 非 canonical 顺序"

    # Reverse-compile every source edge.  A valid snapshot must describe exactly one
    # complete authored-endpoint chain and both directed unit arcs for every link.
    if set(edge_steps) - set(arcs_by_edge):
        return "SPATIAL_SCENE_HASH_MISMATCH", "edge_step 缺少 source edge arcs"
    for edge_id, directed in arcs_by_edge.items():
        used = {node_id for pair in directed for node_id in pair}
        group = edge_steps.get(edge_id)
        if group is None:
            if (len(used) != 2 or not used.issubset(authored_ids)
                    or len(directed) != 2):
                return "SPATIAL_SCENE_HASH_MISMATCH", "5ft edge chain 非法"
            first, second = tuple(used)
            expected_directed = {(first, second), (second, first)}
        else:
            total = group["total"]
            expected_ordinals = set(range(1, total))
            if set(group["nodes"]) != expected_ordinals:
                return "SPATIAL_SCENE_HASH_MISMATCH", "edge ordinal chain 不完整"
            internal = [group["nodes"][ordinal] for ordinal in range(1, total)]
            internal_set = set(internal)
            endpoints = used - internal_set
            if (len(endpoints) != 2 or not endpoints.issubset(authored_ids)
                    or any(node_id.startswith("@edge:") and node_id not in internal_set
                           for node_id in used)):
                return "SPATIAL_SCENE_HASH_MISMATCH", "edge authored endpoints 非法"
            undirected = {frozenset((start, end)) for start, end in directed}
            middle = {frozenset((start, end))
                      for start, end in zip(internal, internal[1:])}
            if total == 2:
                endpoint_links = {frozenset((internal[0], endpoint)) for endpoint in endpoints}
            else:
                left = {endpoint for endpoint in endpoints
                        if frozenset((internal[0], endpoint)) in undirected}
                right = {endpoint for endpoint in endpoints
                         if frozenset((internal[-1], endpoint)) in undirected}
                if len(left) != 1 or len(right) != 1 or left == right:
                    return "SPATIAL_SCENE_HASH_MISMATCH", "edge endpoint/ordinal 连接非法"
                endpoint_links = {frozenset((internal[0], next(iter(left)))),
                                  frozenset((internal[-1], next(iter(right))))}
            expected_links = middle | endpoint_links
            expected_directed = {(start, end) for link in expected_links
                                 for start in link for end in link if start != end}
        if directed != expected_directed:
            return "SPATIAL_SCENE_HASH_MISMATCH", "source edge chain/unit arcs 不精确"
    if not isinstance(starts, dict) or set(starts) != {"party", "foes"}:
        return "SPATIAL_SCENE_HASH_MISMATCH", "pinned starts 非法"
    if (any(not isinstance(node, str) for node in starts.values())
            or any(node not in authored_ids for node in starts.values())):
        return "SPATIAL_SCENE_HASH_MISMATCH", "pinned starts 不指 authored node"
    if not isinstance(environment, dict) or set(environment) != {"exits"} or not isinstance(environment["exits"], list):
        return "SPATIAL_SCENE_HASH_MISMATCH", "pinned environment 非法"
    if len(environment["exits"]) > MAX_EXITS:
        return "SPATIAL_SCENE_TOO_LARGE", "pinned exits 超限"
    exit_ids = set()
    for rec in environment["exits"]:
        if (not isinstance(rec, dict) or set(rec) != {"id", "node", "priority"}
                or not isinstance(rec.get("id"), str) or NODE_ID_RE.fullmatch(rec["id"]) is None
                or not isinstance(rec.get("node"), str)
                or rec["id"] in exit_ids or rec["node"] not in nodes
                or nodes[rec["node"]].get("kind") != "authored"
                or isinstance(rec["priority"], bool) or not isinstance(rec["priority"], int)
                or not 0 <= rec["priority"] <= 1000):
            return "SPATIAL_SCENE_HASH_MISMATCH", "pinned exit 非法"
        exit_ids.add(rec["id"])
    if environment["exits"] != sorted(environment["exits"], key=lambda rec: (rec["priority"], rec["id"])):
        return "SPATIAL_SCENE_HASH_MISMATCH", "pinned exits 非 canonical 顺序"
    # Authored provenance is the real trust anchor.  The structural arc checks above
    # only prove the compiled tree *looks like* a chain between two authored nodes;
    # they cannot tell which authored endpoints an edge was authored with.  Re-normalize
    # the retained source, verify its hash, deterministically recompile it, and exact-
    # compare against the pinned compiled tree.  This closes the "edit only the compiled
    # arcs, then re-sign compiled_sha256" forgery: provenance still describes the true
    # from/to, so a rewired chain no longer recompiles to the pinned arcs.
    #
    # NOTE (documented boundary): a plain SHA-256 is not a cryptographic trust anchor.
    # An attacker who can rewrite BOTH the authored provenance and the compiled tree
    # consistently (and recompute both hashes) can still forge a coherent snapshot; that
    # requires a signing key, which is explicitly out of scope for E v1.  What is closed
    # here is the demonstrated single-sided "re-sign the compiled tree" failure model.
    provenance = snapshot["provenance"]
    if not isinstance(provenance, dict) or set(provenance) != {"mechanics", "environment"}:
        return "SPATIAL_SCENE_HASH_MISMATCH", "scene_snapshot.provenance 键集合非法"
    scene_form = {"mechanics": provenance["mechanics"],
                  "environment": provenance["environment"], "visual": {"schema": 1}}
    renormalized = normalize_scene(scene_form)
    if (renormalized["mechanics"] != provenance["mechanics"]
            or renormalized["environment"] != provenance["environment"]):
        return "SPATIAL_SCENE_HASH_MISMATCH", "provenance 非 canonical authored 形状"
    if sha256_bytes(canonical_bytes(provenance)) != snapshot["source_sha256"]:
        return "SPATIAL_SCENE_HASH_MISMATCH", "source_sha256 与 provenance 不一致"
    expected_mechanics, expected_environment = _compile_mechanics_environment(
        provenance["mechanics"], provenance["environment"])
    if expected_mechanics != mechanics or expected_environment != environment:
        return "SPATIAL_SCENE_HASH_MISMATCH", "pinned compiled tree 与 authored provenance 不一致"
    compiled_raw = canonical_bytes({"mechanics": mechanics, "environment": environment})
    if len(compiled_raw) > MAX_COMPILED_BYTES:
        return "SPATIAL_SCENE_TOO_LARGE", "pinned compiled bytes 超限"
    if (isinstance(snapshot["compiled_bytes"], bool)
            or not isinstance(snapshot["compiled_bytes"], int)
            or snapshot["compiled_bytes"] != len(compiled_raw)
            or snapshot["compiled_sha256"] != sha256_bytes(compiled_raw)):
        return "SPATIAL_SCENE_HASH_MISMATCH", "pinned compiled bytes/hash 不一致"
    return None


def snapshot_error(snapshot):
    """Return a stable validation tuple for every local JSON-shaped value."""
    try:
        return _snapshot_error_impl(snapshot)
    except Exception:
        # Runtime state is an untrusted local persistence boundary.  Invalid shapes
        # fail closed instead of surfacing TypeError/KeyError into bridge mutations.
        return "SPATIAL_SCENE_HASH_MISMATCH", "scene_snapshot 结构/类型非法"


def graph_nodes(snapshot):
    return snapshot["mechanics"]["nodes"]


def authored_node(snapshot, node_id):
    rec = graph_nodes(snapshot).get(node_id)
    return rec is not None and rec.get("kind") == "authored"


def locator_label(snapshot, node_id):
    rec = graph_nodes(snapshot).get(node_id)
    return rec.get("name") if isinstance(rec, dict) else node_id


def shortest_path(snapshot, start, goal, *, blocked=None):
    nodes = graph_nodes(snapshot)
    if start not in nodes or goal not in nodes:
        return {"status": "unknown", "steps": None, "route": []}
    blocked = set(blocked or ()) - {start}
    if goal in blocked:
        return {"status": "unreachable", "steps": None, "route": []}
    adjacency = {node_id: [] for node_id in nodes}
    for arc in snapshot["mechanics"]["arcs"]:
        adjacency[arc["from"]].append((arc["to"], arc["edge_id"]))
    for neighbors in adjacency.values():
        neighbors.sort(key=lambda item: (item[0], item[1]))
    heap = [(0, (start,), start)]
    best = {start: (0, (start,))}
    while heap:
        cost, route, node = heapq.heappop(heap)
        if best.get(node) != (cost, route):
            continue
        if node == goal:
            return {"status": "known_reachable", "steps": cost, "route": list(route)}
        for nxt, _edge in adjacency[node]:
            if nxt in blocked:
                continue
            candidate = (cost + 1, route + (nxt,))
            if nxt not in best or candidate < best[nxt]:
                best[nxt] = candidate
                heapq.heappush(heap, (candidate[0], candidate[1], nxt))
    return {"status": "unreachable", "steps": None, "route": []}


def all_distances(snapshot, start):
    out = {}
    for node_id in graph_nodes(snapshot):
        packet = shortest_path(snapshot, start, node_id)
        if packet["status"] == "known_reachable":
            out[node_id] = packet["steps"]
    return out
