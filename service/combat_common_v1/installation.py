"""Fixed-code compiler and physical installation for the new shared executor."""
from copy import deepcopy
import ast
import importlib
import hashlib
import json
import sys
from types import MappingProxyType
from pathlib import Path

from service.combat_rules.validator import (ROOT as BP_ROOT, fingerprint, manifest_fingerprint,
    definition_content_fingerprint, pin_from_content_manifest, require_mechanical_content, strict_loads)
from service.combat_rules.baseline import source_snapshot
from service.combat_rules.bp_b.fingerprint import candidate_snapshot
from service.combat_rules.bp_b.catalogue import SOURCES
from service.combat_runtime import installation as old_installation
from . import RUNTIME_VERSION, EXECUTION_PROFILE, DTO_CONTRACT, ABSTRACT_PROFILE, MAP_PROFILE
from .contracts import need, exact, closed, schema_description
from .content import compile_content, source_material

HERE = Path(__file__).absolute().parent
REPO = HERE.parents[1]
LEGACY_PIN = "sha256:df98e9f602048456a04d49307c3747f9290c3230093587adb8cd0b5b48a122ee"
TOKEN = object()
PAYLOADS = ("definitions.json", "policies.json", "operations.json", "sources.json", "profile.json", "schema.json", "closure.json")


def _bytes(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n").encode("utf8")


def _hash(raw):
    return "sha256:" + hashlib.sha256(raw).hexdigest()


def legacy_installation():
    pack = old_installation.build_installation()
    need(pack.pin["content_fingerprint"] == LEGACY_PIN, "LEGACY_CONTENT_CHANGED", "Approved legacy runtime bytes changed")
    return pack


def dependency_paths(legacy):
    """Actual fixed import/load closure; no path supplied by a content manifest."""
    paths = {p.absolute() for p, _ in old_installation._runtime_artifacts().values()}
    paths.update(HERE.glob("*.py"))
    paths.update((HERE / "space").glob("*.py"))
    paths.update((HERE / "contracts").glob("*.json"))
    paths.update(BP_ROOT / p for p in source_snapshot())
    paths.add(BP_ROOT / "baseline.lock.json")
    paths.update(BP_ROOT / p for p in candidate_snapshot(legacy._base)["files"])
    paths.update(p for p in legacy.directory.iterdir() if p.is_file())
    paths.update(REPO / p for p in SOURCES)
    paths.update((REPO / "service/combat_content/source_recipes").rglob("*.json"))
    vendor = REPO / "service/combat_space/.deps"
    if vendor.is_dir():
        paths.update(p for p in vendor.rglob("*") if p.is_file() and "__pycache__" not in p.parts and p.suffix not in (".pyc", ".pyo"))
    paths.update(REPO / p for p in ("service/__init__.py", "service/engine_ops.py", "service/events.py",
                 "dnd5e.py", "dnd_hub.py", "dice.py", "atomic_io.py", "spatial_graph.py", "spatial_view.py"))
    dispatcher = REPO / "service/combat_dispatch.py"
    if dispatcher.is_file():
        paths.add(dispatcher)
    # Follow repository Python imports without executing them. This includes
    # package __init__ files and indirect startup modules such as events.config;
    # data manifests never choose an import or an executable file.
    todo = [p for p in paths if p.suffix == ".py" and not p.is_relative_to(vendor)]
    seen = set()
    def include(parts):
        stem = REPO.joinpath(*parts)
        candidate = stem.with_suffix(".py") if stem.with_suffix(".py").is_file() else stem / "__init__.py"
        if not candidate.is_file(): return
        candidates = [candidate]
        candidates.extend(REPO.joinpath(*parts[:i]) / "__init__.py" for i in range(1, len(parts)))
        for path in candidates:
            if path.is_file() and path not in paths:
                paths.add(path); todo.append(path)
    while todo:
        path = todo.pop()
        if path in seen: continue
        seen.add(path)
        rel = path.relative_to(REPO)
        package = list(rel.parts[:-1])
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8-sig"), filename=rel.as_posix())):
            if isinstance(node, ast.Import):
                for alias in node.names: include(alias.name.split("."))
            elif isinstance(node, ast.ImportFrom):
                base = package[:len(package) - node.level + 1] if node.level else []
                base += node.module.split(".") if node.module else []
                if base: include(base)
                for alias in node.names:
                    if alias.name != "*": include([*base, *alias.name.split(".")])
    return sorted(paths, key=lambda p: p.relative_to(REPO).as_posix())


def closure(legacy):
    result = []
    for path in dependency_paths(legacy):
        relative = path.relative_to(REPO).as_posix()
        need(path.is_file() and not path.is_symlink() and not path.is_junction(), "EXECUTION_CLOSURE_MISMATCH", "Missing or linked dependency: " + relative)
        raw = path.read_bytes()
        result.append({"path": relative, "bytes": len(raw), "sha256": _hash(raw)})
    external = []
    for name, distribution in (("jsonschema", "jsonschema"), ("jsonschema_specifications", "jsonschema_specifications"),
            ("referencing", "referencing"), ("rpds", "rpds_py"), ("attr", "attrs"), ("attrs", "attrs"),
            ("typing_extensions", "typing_extensions"), ("idna", "idna"), ("numpy", "numpy"), ("shapely", "shapely")):
        module = sys.modules.get(name) or importlib.import_module(name)
        file = Path(module.__file__).absolute() if module is not None and getattr(module, "__file__", None) else None
        if file is None or file.is_relative_to(REPO): continue
        package = file.parent if file.name == "__init__.py" else file
        loaded = [p for p in package.rglob("*") if p.is_file() and "__pycache__" not in p.parts and p.suffix not in (".pyc", ".pyo")] if package.is_dir() else [package]
        parent = package.parent
        loaded += [p for d in parent.glob(distribution + "-*.dist-info") for p in d.rglob("*") if p.is_file()]
        loaded += [p for d in parent.glob(distribution + ".libs") for p in d.rglob("*") if p.is_file()]
        rows = [{"path": p.relative_to(parent).as_posix(), "bytes": p.stat().st_size, "sha256": _hash(p.read_bytes())} for p in sorted(set(loaded))]
        external.append({"module": name, "files": rows})
    return {"profile": EXECUTION_PROFILE, "files": result, "external_libraries": external,
            "python": {"implementation": sys.implementation.name, "version": sys.version.split()[0], "cache_tag": sys.implementation.cache_tag},
            "scope": "actual repository/vendored bytes and selected external third-party library bytes; CPython/stdlib, relocatable startup and native application packaging remain W10"}


def profile_document():
    return {"runtime_version": RUNTIME_VERSION, "execution_profile": EXECUTION_PROFILE, "dto_contract": DTO_CONTRACT,
            "spatial_profiles": [MAP_PROFILE, ABSTRACT_PROFILE], "budget_policy": "common.budget.v1",
            "capabilities": ["two_entity_move", "source_weapon_attack", "opportunity", "ghoul_claw", "ghoul_save_ends", "end_turn", "round_read", "same_request_replay"],
            "pending": ["multi_entity_abstract_routes", "regions", "all_spells", "full_k6_k7", "scene_mode_conversion", "native_ui", "self_use_package"],
            "automatic_legacy_migration": False}


class CommonPack:
    __slots__ = ("_token", "directory", "_legacy", "_installation_json", "_payload_json", "_pin_json", "_closure_pin", "_frozen")

    def __setattr__(self, name, value):
        if getattr(self, "_frozen", False): raise AttributeError("Verified common installation is immutable")
        object.__setattr__(self, name, value)

    def __init__(self, token, directory, legacy, installation, payloads):
        need(token is TOKEN, "INSTALLATION_REQUIRED", "Use the fixed physical loader")
        self._token, self.directory, self._legacy = token, Path(directory).absolute(), legacy
        self._installation_json = _bytes(installation).decode("utf8")
        self._payload_json = MappingProxyType({k: _bytes(v).decode("utf8") for k, v in payloads.items()})
        self._pin_json = _bytes(pin_from_content_manifest(installation["active"])).decode("utf8")
        self._closure_pin = fingerprint(payloads["closure.json"])
        self._frozen = True

    @property
    def _payloads(self): return {k: json.loads(raw) for k, raw in self._payload_json.items()}
    def _data(self, name): return json.loads(self._payload_json[name])

    @property
    def pin(self): return json.loads(self._pin_json)
    @property
    def installation(self): return json.loads(self._installation_json)
    @property
    def definitions(self): return {k: {**v, "rules": self.pin} for k, v in self._data("definitions.json").items()}
    @property
    def rule_data(self): return self._legacy.rule_data
    @property
    def adopted(self): return self._legacy.adopted
    @property
    def physical_profiles(self): return self._legacy.physical_profiles
    @property
    def spatial_recipes(self): return self._legacy.spatial_recipes
    @property
    def source_material(self): return self._data("sources.json")
    @property
    def descriptor(self): return {**profile_document(), "content_pin": self.pin["content_fingerprint"], "execution_closure_pin": self._closure_pin}
    def definition(self, did):
        definitions = self._data("definitions.json")
        need(did in definitions, "MISSING_RESOLVER", "Action is not implemented in the selected common profile")
        return {**definitions[did], "rules": self.pin}
    def policy(self, did):
        self.definition(did)
        return self._data("policies.json")[did]
    def operation(self, did):
        self.definition(did)
        return self._data("operations.json")[did]
    def family_recipe(self, did): return None
    def source_bytes(self, source_id): return self._legacy.source_bytes(source_id)


def verified(pack, *, physical=False):
    need(type(pack) is CommonPack and pack._token is TOKEN, "INSTALLATION_REQUIRED", "Verified common physical installation required")
    need(pack._frozen and type(pack._payload_json) is MappingProxyType, "EXECUTION_CLOSURE_MISMATCH", "Verified installation object is not immutable")
    if physical:
        need(exact(closure(pack._legacy), pack._data("closure.json")), "EXECUTION_CLOSURE_MISMATCH", "Actual execution/source closure changed")
    return pack


def _compiled(legacy):
    schema_path = HERE / "contracts/common-v1.schema.json"
    need(schema_path.is_file() and exact(strict_loads(schema_path.read_text(encoding="utf8")), schema_description()),
         "COMMON_SCHEMA", "Physical common schema must match its closed validator field registry")
    definitions, policies, operations = compile_content(legacy)
    return {"definitions.json": definitions, "policies.json": policies, "operations.json": operations,
            "sources.json": source_material(legacy), "profile.json": profile_document(), "schema.json": schema_description(),
            "closure.json": closure(legacy)}


def _manifest(legacy, payloads):
    m = deepcopy(legacy.installation["active"])
    # BP's frozen fields identify the shared rules/portable language, not this
    # runtime's execution profile. The new version is explicit in profile.json,
    # resolver bindings and the actual complete code closure.
    m.update(content_fingerprint="sha256:" + "0" * 64)
    m["definitions"] = [{"definition_id": k, "definition_version": v["definition_version"], "content_fingerprint": definition_content_fingerprint(v)} for k, v in sorted(payloads["definitions.json"].items())]
    deps = {d["artifact_id"]: d for d in m["dependencies"]}
    for row in payloads["closure.json"]["files"]:
        aid = "common.file." + hashlib.sha256(row["path"].encode()).hexdigest()[:24]
        deps[aid] = {"artifact_id": aid, "kind": "interpreter", "version": RUNTIME_VERSION, "content_fingerprint": row["sha256"]}
    for name in PAYLOADS:
        aid = "common.payload." + name.removesuffix(".json")
        deps[aid] = {"artifact_id": aid, "kind": "rule_data", "version": RUNTIME_VERSION, "content_fingerprint": _hash(_bytes(payloads[name]))}
    m["dependencies"] = [deps[k] for k in sorted(deps)]
    engine_hash = _hash((HERE / "engine.py").read_bytes())
    m["effects"] = [{"effect_id": e["effect_id"], "resolver_id": e["resolver_id"], "resolver_version": RUNTIME_VERSION,
                     "implementation_fingerprint": engine_hash} for e in sorted({e["effect_id"]: e for d in payloads["definitions.json"].values() for e in d["effects"]}.values(), key=lambda e: e["effect_id"])]
    m["content_fingerprint"] = manifest_fingerprint(m)
    return m


def build_installation(output_root=None):
    legacy = legacy_installation()
    payloads = _compiled(legacy)
    manifest = _manifest(legacy, payloads)
    directory = Path(output_root or HERE / "data/packs") / RUNTIME_VERSION / manifest["content_fingerprint"][7:]
    encoded = {name: _bytes(value) for name, value in payloads.items()}
    encoded["manifest.json"] = _bytes(manifest)
    if directory.exists():
        need(all((directory / name).read_bytes() == raw for name, raw in encoded.items()), "IMMUTABLE_CONTENT", "Existing installation cannot be overwritten")
    else:
        directory.mkdir(parents=True)
        for name, raw in encoded.items():
            with (directory / name).open("xb") as stream:
                stream.write(raw)
    return load_installation(directory, expected_content_fingerprint=manifest["content_fingerprint"])


def load_installation(directory, *, expected_content_fingerprint):
    directory = Path(directory).absolute()
    for p in (directory, *directory.parents):
        need(not p.is_symlink() and not p.is_junction(), "PACK_PATH", "Installation ancestors cannot be links")
    need({p.name for p in directory.iterdir()} == set(PAYLOADS) | {"manifest.json"}, "PACK_FILES", "Exact installation files required")
    decoded = {name: strict_loads((directory / name).read_text(encoding="utf8")) for name in (*PAYLOADS, "manifest.json")}
    manifest = decoded.pop("manifest.json")
    need(manifest_fingerprint(manifest) == manifest["content_fingerprint"] == expected_content_fingerprint,
         "CONTENT_PIN", "Exact externally selected common pin required")
    legacy = legacy_installation()
    compiled = _compiled(legacy)
    need(exact(decoded, compiled) and exact(manifest, _manifest(legacy, compiled)), "CONTENT_RECIPE", "Actual fixed compiler/closure differs from installation")
    installed = {"kind": "ContentInstallation", "contract_version": "1.2.0", "base": manifest, "active": manifest, "approval_event": None}
    issues = require_mechanical_content(installed)
    need(not issues, "INSTALLATION_SHAPE", "; ".join(i.code + ":" + i.path for i in issues[:8]))
    return CommonPack(TOKEN, directory, legacy, installed, decoded)
