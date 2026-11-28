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
from service.combat_runtime import installed_material
from . import RUNTIME_VERSION, EXECUTION_PROFILE, DTO_CONTRACT, ABSTRACT_PROFILE, MAP_PROFILE
from .contracts import need, exact, closed, schema_description
from .content import compile_content, source_material, ACTIONS, CLASS_ACTIONS, SELECTED_EXECUTORS, SELECTED_ABILITY_OPERATIONS, HARPY_ACTION_OPERATIONS

HERE = Path(__file__).absolute().parent
REPO = old_installation.REPO
LEGACY_PIN = "sha256:df98e9f602048456a04d49307c3747f9290c3230093587adb8cd0b5b48a122ee"
TOKEN = object()
PAYLOADS = ("definitions.json", "policies.json", "operations.json", "sources.json", "profile.json", "schema.json", "closure.json")


def _bytes(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n").encode("utf8")


def _hash(raw):
    return "sha256:" + hashlib.sha256(raw).hexdigest()


def legacy_installation(directory=None, *, base_directory=None):
    """Read an installed dependency. The historical pin only locates the default."""
    path = Path(directory) if directory is not None else old_installation.HERE / 'data/packs' / old_installation.RUNTIME_VERSION / LEGACY_PIN[7:]
    manifest = strict_loads((path / 'manifest.json').read_text(encoding='utf-8-sig'))
    return old_installation.load_installation(path,
        expected_content_fingerprint=manifest['content_fingerprint'], base_directory=base_directory)


def dependency_paths(legacy):
    """Actual fixed import/load closure; no path supplied by a content manifest."""
    paths = {p.absolute() for p, _ in old_installation._runtime_artifacts().values()}
    paths.update(HERE.glob("*.py"))
    paths.update((HERE / "space").glob("*.py"))
    paths.update((HERE / 'ports').glob('*.py'))
    paths.update((HERE / "contracts").glob("*.json"))
    paths.update((HERE / "data/sources").glob("*.json"))
    selected = strict_loads((HERE / "data/sources/selected-party.json").read_text(encoding="utf8"))
    paths.update(REPO / row["path"] for row in selected["source_refs"])
    adopted = strict_loads((HERE / 'data/sources/house-world-adoptions.json').read_text(encoding='utf8'))
    paths.update(REPO / row['path'] for row in adopted['source_refs'])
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
    dispatcher = HERE.parent / "combat_router_v3.py"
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
            "capabilities": ["source_multi_entity_route", "source_weapon_attack_d20_jiaobei", "opportunity", "zombie_slam", "undead_fortitude", "ghoul_claw", "ghoul_save_ends", "end_turn", "round_read", "same_request_replay",
                "selected_eight_source_spells", "cutting_words_attack_check_damage", "uncanny_dodge", "sneak_attack_source_quota", "fixed_origin_cloud_triggers",
                "source_supported_cube", "source_faerie_light_outline", "observed_cat_illusion_investigation", "trusted_companion_response_choice",
                'bardic_grant_postroll_personal_use','bardic_precheck_toggle','song_of_rest_long_rest_quota','cunning_dash_disengage_source_hide',
                'equipped_offhand_shortbow_tracked_ammunition','source_same_support_abstract_jump','world_transfer_and_second_battle','noncombat_casting_rest_worldtime'],
            "pending": ['source_jump_and_fall_map_adapter',
                "other_legal_cube_placements", "illusion_proxy_combat_and_interest_radius", "other_stormwreck_abilities", "autonomous_intent_production", "full_k6_k7", "scene_mode_conversion", "native_ui", "self_use_package"],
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
    def descriptor(self): return {**self._data('profile.json'), "content_pin": self.pin["content_fingerprint"], "execution_closure_pin": self._closure_pin}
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
    def family_recipe(self, did):
        return self._legacy.family_recipe(did) if self.operation(did) == 'family.restore_hp' else None
    def source_bytes(self, source_id): return self._legacy.source_bytes(source_id)


def verified(pack, *, physical=False):
    need(type(pack) is CommonPack and pack._token is TOKEN, "INSTALLATION_REQUIRED", "Verified common physical installation required")
    need(pack._frozen and type(pack._payload_json) is MappingProxyType, "EXECUTION_CLOSURE_MISMATCH", "Verified installation object is not immutable")
    # ``physical`` remains a compatible internal argument. Installed material is
    # read once by load_installation; actions validate their actual state/DTOs.
    return pack


def _compiled(legacy, *, source_diagnostics=False):
    schema_path = HERE / "contracts/common-v3.schema.json"
    need(schema_path.is_file() and exact(strict_loads(schema_path.read_text(encoding="utf8")), schema_description()),
         "COMMON_SCHEMA", "Physical common schema must match its closed validator field registry")
    definitions, policies, operations = compile_content(legacy)
    return {"definitions.json": definitions, "policies.json": policies, "operations.json": operations,
            "sources.json": source_material(legacy), "profile.json": profile_document(), "schema.json": schema_description(),
            "closure.json": closure(legacy) if source_diagnostics else {
                'profile': EXECUTION_PROFILE, 'files': [], 'external_libraries': [], 'python': {},
                'scope': 'Diagnostic source collection is opt-in; installed mechanical data drives runtime'}}


def _installed_material(legacy, payloads, manifest):
    need(exact(payloads['schema.json'], schema_description()), 'COMMON_SCHEMA', 'Installed common DTO vocabulary is unsupported')
    profile = payloads['profile.json']
    need(type(profile) is dict and profile.get('runtime_version') == RUNTIME_VERSION
         and profile.get('execution_profile') == EXECUTION_PROFILE and profile.get('dto_contract') == DTO_CONTRACT
         and set(profile.get('spatial_profiles') or []) == {ABSTRACT_PROFILE, MAP_PROFILE},
         'RUNTIME_VERSION_MISMATCH', 'Installed execution and spatial profiles are unsupported')
    defined = installed_material.definitions(manifest, payloads['definitions.json'])
    installed_material.policies(payloads['policies.json'], defined)
    fixed = {**ACTIONS, **CLASS_ACTIONS, **SELECTED_ABILITY_OPERATIONS, **HARPY_ACTION_OPERATIONS, 'action.investigate_illusion': 'investigate_illusion'}
    operations = payloads['operations.json']
    installed_material.operations(operations, defined, fixed, SELECTED_EXECUTORS)
    effects = {row['effect_id']: row for row in manifest['effects']}
    enabled = {effect['effect_id'] for did in operations for effect in defined[did]['effects']}
    need(set(effects) == enabled, 'RESOLVER_BINDING', 'Installed enabled effects are incomplete')
    for did, operation in operations.items():
        for effect in defined[did]['effects']:
            need(effect['resolver_id'] == 'common.' + operation + '.v2'
                 and effects[effect['effect_id']]['resolver_id'] == effect['resolver_id'],
                 'RESOLVER_BINDING', 'Definition does not bind its built-in common operation')
    installed_material.common_sources(payloads['sources.json'], legacy, RUNTIME_VERSION)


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
                     "implementation_fingerprint": engine_hash} for e in sorted({e["effect_id"]: e for did, d in payloads["definitions.json"].items()
                     if did in payloads['operations.json'] for e in d['effects']}.values(), key=lambda e: e['effect_id'])]
    m["content_fingerprint"] = manifest_fingerprint(m)
    return m


def build_installation(output_root=None, *, legacy_directory=None, base_directory=None, source_diagnostics=False):
    """Explicit author/installer operation; normal reads never call this."""
    legacy = legacy_installation(legacy_directory, base_directory=base_directory)
    payloads = _compiled(legacy, source_diagnostics=source_diagnostics)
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
    return load_installation(directory, expected_content_fingerprint=manifest["content_fingerprint"],
        legacy_directory=legacy.directory, base_directory=base_directory)


def load_installation(directory, *, expected_content_fingerprint, legacy_directory=None, base_directory=None):
    directory = Path(directory).absolute()
    for p in (directory, *directory.parents):
        need(not p.is_symlink() and not p.is_junction(), "PACK_PATH", "Installation ancestors cannot be links")
    need({p.name for p in directory.iterdir()} == set(PAYLOADS) | {"manifest.json"}, "PACK_FILES", "Exact installation files required")
    decoded = {name: strict_loads((directory / name).read_text(encoding="utf-8-sig")) for name in (*PAYLOADS, "manifest.json")}
    manifest = decoded.pop("manifest.json")
    need(manifest_fingerprint(manifest) == manifest["content_fingerprint"] == expected_content_fingerprint,
         "CONTENT_PIN", "Exact externally selected common pin required")
    installed = {"kind": "ContentInstallation", "contract_version": "1.2.0", "base": manifest, "active": manifest, "approval_event": None}
    issues = require_mechanical_content(installed)
    need(not issues, "INSTALLATION_SHAPE", "; ".join(i.code + ":" + i.path for i in issues[:8]))
    legacy = legacy_installation(legacy_directory, base_directory=base_directory)
    _installed_material(legacy, decoded, manifest)
    return CommonPack(TOKEN, directory, legacy, installed, decoded)
