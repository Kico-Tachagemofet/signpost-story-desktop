"""Read installed mechanical packs selected by their saved content identity.

Never executes code named by a JSON file. Runtime artifacts are an explicit
allowlist in this module; installed definitions retain their actual data identity.
The demo RulesPin is not accepted as an installed new-game pack.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
import json
from pathlib import Path

from .. import CONTRACT_VERSION, SPATIAL_CONTRACT_VERSION
from ..baseline import verify_baseline
from ..costs import interpreter_identity
from ..validator import (definition_content_fingerprint, fingerprint, manifest_fingerprint,
                         pin_from_content_manifest, read_json, require_mechanical_content, rules_pin,
                         validate_document)
from . import BP_A_BASELINE, PACKAGE_VERSION
from .catalogue import REPO, SOURCES, byte_fingerprint

HERE = Path(__file__).resolve().parent
DATA = HERE.parent / "data/bp_b"
# Package artifact paths cannot be redirected by manifest/index input.
RUNTIME_ARTIFACTS = {
    "combat.cost_interpreter": (HERE.parent / "costs.py", "interpreter"),
    "combat.path_costs": (HERE.parent / "path_costs.py", "interpreter"),
    "combat.bp_b.budget": (HERE / "budget.py", "resolver"),
    "combat.bp_b.resources": (HERE / "resources.py", "interpreter"),
    "combat.bp_b.loader": (HERE / "loader.py", "interpreter"),
    "combat.bp_b.schema": (HERE / "schema.py", "rule_data"),
    "combat.bp_b.matrix": (HERE / "matrix.py", "rule_data"),
    "combat.bp_b.catalogue": (HERE / "catalogue.py", "interpreter"),
    "combat.bp_b.identity": (HERE / "__init__.py", "interpreter"),
}
SOURCE_ARTIFACTS = {"combat.source." + source.replace("/", ".").removesuffix(".json"):
                    "source-" + source.replace("/", "-") for source in SOURCES}
PACK_ARTIFACTS = {
    "combat.bp_b.definitions": "definitions.json",
    "combat.bp_b.policies": "policies.json",
    "combat.bp_b.rules": "rule-data.json",
    "combat.bp_a.identity": "bp-a-identity.json",
}
PACK_ARTIFACTS.update(SOURCE_ARTIFACTS)


class PackError(ValueError):
    def __init__(self, code, message):
        self.code = code
        super().__init__(message)


def need(condition, code, message):
    if not condition:
        raise PackError(code, message)


def _assert_bp_a():
    result = verify_baseline(expected_fingerprint=BP_A_BASELINE)
    need(result["ok"], "BP_A_BASELINE", str(result["errors"]))


def _safe_file(directory, name):
    # Windows sandbox permits lstat/read but denies GetFinalPathNameByHandle on
    # directories. Check every ancestor for reparse points, then use absolute
    # lexical containment; never silently fall back from a failed realpath.
    root = Path(directory).absolute()
    for parent in (root, *root.parents):
        info = parent.stat(follow_symlinks=False)
        need(not parent.is_symlink() and not (getattr(info, "st_file_attributes", 0) & 0x400),
             "PACK_PATH", "Pack ancestors cannot contain symlinks/junctions/reparse points")
    path = root / name
    need(path.is_file() and not path.is_symlink(), "PACK_FILE", "Missing file or symbolic link: " + name)
    need(path.parent == root and Path(name).name == name and not path.is_junction(), "PACK_PATH", "Artifact escapes selected immutable pack")
    return path


@dataclass(frozen=True)
class LoadedPack:
    """Verified input snapshot. Properties return copies, never mutable cache state."""
    directory: Path
    _installation: dict
    _definitions: dict
    _policies: dict
    _rule_data: dict
    _sources: dict

    @property
    def installation(self):
        return deepcopy(self._installation)

    @property
    def pin(self):
        return pin_from_content_manifest(self._installation["active"])

    @property
    def rule_data(self):
        return deepcopy(self._rule_data)

    @property
    def definitions(self):
        return deepcopy(self._definitions)

    def definition(self, identity):
        need(identity in self._definitions, "UNKNOWN_DEFINITION", "Definition is not installed: " + identity)
        return deepcopy(self._definitions[identity])

    def policy(self, identity):
        need(identity in self._policies, "UNKNOWN_DEFINITION", "Budget policy is not installed")
        return deepcopy(self._policies[identity])

    def source_bytes(self, source_id):
        need(source_id in self._sources, "UNKNOWN_SOURCE", "Source is outside this immutable pack")
        return bytes(self._sources[source_id])


def load_pack(directory, *, expected_content_fingerprint):
    """Explicit selection/restore only; expected pin must come from user selection/save.

    A directory self-hash is insufficient. Caller must persist the returned full
    RulesPin in the same engine state. No implicit latest-pack/new-game default.
    """
    directory = Path(directory)
    need(not directory.is_symlink(), "PACK_PATH", "Pack directory cannot be a symbolic link")
    manifest = read_json(_safe_file(directory, "manifest.json"))
    need(manifest.get("content_fingerprint") == expected_content_fingerprint
         and manifest_fingerprint(manifest) == expected_content_fingerprint, "PACK_PIN", "Selected/saved content pin differs")
    need(manifest.get("extension") is None, "EXTENSION_REQUIRES_K6", "Base loader cannot authenticate a temporary adjudication; use K6 approval-aware installation")
    installation = {"kind": "ContentInstallation", "contract_version": CONTRACT_VERSION,
                    "base": deepcopy(manifest), "active": deepcopy(manifest), "approval_event": None}
    issues = require_mechanical_content(installation)
    need(not issues, "PACK_MANIFEST", "; ".join(i.code for i in issues))
    need(expected_content_fingerprint != rules_pin()["content_fingerprint"], "DEMO_PIN", "Contract demo is not a mechanical new-game pack")
    dependencies = {item["artifact_id"]: item for item in manifest["dependencies"]}
    need(set(dependencies) == set(RUNTIME_ARTIFACTS) | set(PACK_ARTIFACTS), "PACK_ARTIFACTS", "Closed runtime and data artifact set required")
    for identity, (path, kind) in RUNTIME_ARTIFACTS.items():
        item = dependencies[identity]
        need(item["kind"] == kind and item["version"] == PACKAGE_VERSION, "PACK_ARTIFACTS", "Artifact version/kind differs")
    for identity, name in PACK_ARTIFACTS.items():
        item = dependencies[identity]
        need(item["kind"] == "rule_data" and item["version"] == PACKAGE_VERSION, "PACK_ARTIFACTS", "Rule-data version/kind differs")
        _safe_file(directory, name)
    identity = read_json(_safe_file(directory, 'bp-a-identity.json'))
    need(type(identity) is dict and type(identity.get('baseline_fingerprint')) is str,
         'BP_A_IDENTITY', 'Installed contract provenance is incomplete')
    bodies = read_json(_safe_file(directory, "definitions.json"))
    need(isinstance(bodies, list) and len(bodies) == len(manifest["definitions"]), "PACK_DEFINITIONS", "Definition list is incomplete")
    pin = pin_from_content_manifest(manifest)
    definitions = {}
    declared = {item["definition_id"]: item for item in manifest["definitions"]}
    for body in bodies:
        need(isinstance(body, dict) and "rules" not in body, "PACK_DEFINITIONS", "Stored bodies omit only the rules backreference")
        definition = {**deepcopy(body), "rules": pin}
        identity = body.get("definition_id")
        need(identity not in definitions and identity in declared, "PACK_DEFINITIONS", "Duplicate/undeclared definition")
        need(declared[identity] == {"definition_id": identity, "definition_version": body["definition_version"],
                                   "content_fingerprint": definition_content_fingerprint(definition)}, "DEFINITION_BYTES", "Actual definition body differs")
        # Shape/local mechanics validation is independent of the rules backlink.
        # The actual body hash/version/pin were checked immediately above, and
        # the manifest was validated once. Avoid O(N^2) revalidation of 566-entry
        # installations for each definition. No assertion about a demo install
        # is made; it is only a pin-neutral validation view.
        local_view = {**definition, "rules": rules_pin()}
        issues = validate_document(local_view)
        need(not issues, "PACK_DEFINITION", identity + ": " + "; ".join(i.code for i in issues))
        for effect in definition["effects"]:
            if effect["resolver_id"] is not None:
                entry = next((x for x in manifest["effects"] if x["effect_id"] == effect["effect_id"]), None)
                need(entry is not None and entry["resolver_id"] == effect["resolver_id"], "PACK_RESOLVERS", "Definition names an uninstalled resolver")
        definitions[identity] = definition
    policies = read_json(_safe_file(directory, "policies.json"))
    need(set(policies) == set(definitions), "PACK_POLICIES", "Every definition requires an explicit supported/unsupported budget policy")
    effects = {item["effect_id"]: item for item in manifest["effects"]}
    implemented = {effect["effect_id"] for d in definitions.values() for effect in d["effects"] if effect["resolver_id"]}
    need(set(effects) == implemented == {"budget.dash", "budget.action_surge"}, "PACK_RESOLVERS", "Only actual built-in budget effects may be implemented")
    code_hash = dependencies["combat.bp_b.budget"]["content_fingerprint"]
    for effect_id, resolver_id in (("budget.dash", "budget.dash.v1"), ("budget.action_surge", "budget.action_surge.v1")):
        need(effects[effect_id] == {"effect_id": effect_id, "resolver_id": resolver_id, "resolver_version": PACKAGE_VERSION,
                                    "implementation_fingerprint": code_hash}, "PACK_RESOLVERS", "Resolver binding/code bytes differ")
    source_bytes = {source: _safe_file(directory, "source-" + source.replace("/", "-")).read_bytes() for source in SOURCES}
    rule_data = read_json(_safe_file(directory, "rule-data.json"))
    from service.combat_runtime.installed_material import rule_data as validate_tables, policies as validate_policies
    validate_tables(rule_data)
    validate_policies(policies, definitions)
    result = LoadedPack(directory.absolute(), installation, definitions, policies, rule_data, source_bytes)
    return result


def build_pack(output_root=DATA / "packs"):
    """Development packaging only. Creates a new content-addressed directory, never overwrites one."""
    from .matrix import build_matrix, build_rule_data
    _assert_bp_a()
    source_snapshot = {source: (REPO / source).read_bytes() for source in SOURCES}
    definitions, policies = build_matrix()
    payloads = {"definitions.json": [{k: v for k, v in d.items() if k != "rules"} for d in definitions],
                "policies.json": policies, "rule-data.json": build_rule_data(),
                "bp-a-identity.json": {"baseline_fingerprint": BP_A_BASELINE}}
    encoded = {name: (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8") for name, value in payloads.items()}
    need(all((REPO / source).read_bytes() == raw for source, raw in source_snapshot.items()),
         "PACKAGING_SOURCE_CHANGED", "Source libraries changed while the development pack was built; retry from a stable snapshot")
    encoded.update({"source-" + source.replace("/", "-"): raw for source, raw in source_snapshot.items()})
    dependencies = [{"artifact_id": identity, "kind": kind, "version": PACKAGE_VERSION, "content_fingerprint": byte_fingerprint(path.read_bytes())}
                    for identity, (path, kind) in RUNTIME_ARTIFACTS.items()]
    dependencies += [{"artifact_id": identity, "kind": "rule_data", "version": PACKAGE_VERSION,
                      "content_fingerprint": byte_fingerprint(encoded[name])} for identity, name in PACK_ARTIFACTS.items()]
    budget_hash = next(d["content_fingerprint"] for d in dependencies if d["artifact_id"] == "combat.bp_b.budget")
    manifest = {"kind": "ContentManifest", "contract_version": CONTRACT_VERSION,
                "ruleset_id": "dnd.bg3", "version": "1.0.0", "variant": "normal", "interpreter_version": "1.0.0",
                "spatial_contract_version": SPATIAL_CONTRACT_VERSION, "metadata_fingerprint": rules_pin()["content_fingerprint"],
                "content_fingerprint": "sha256:" + "0" * 64,
                "definitions": [{"definition_id": d["definition_id"], "definition_version": d["definition_version"],
                                 "content_fingerprint": definition_content_fingerprint(d)} for d in definitions],
                "effects": [{"effect_id": eid, "resolver_id": rid, "resolver_version": PACKAGE_VERSION, "implementation_fingerprint": budget_hash}
                            for eid, rid in (("budget.dash", "budget.dash.v1"), ("budget.action_surge", "budget.action_surge.v1"))],
                "dependencies": dependencies, "extension": None}
    manifest["content_fingerprint"] = manifest_fingerprint(manifest)
    directory = Path(output_root) / PACKAGE_VERSION / manifest["content_fingerprint"][7:]
    encoded["manifest.json"] = (json.dumps(manifest, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8")
    if directory.exists():
        for name, raw in encoded.items():
            need(_safe_file(directory, name).read_bytes() == raw, "IMMUTABLE_PACK", "Existing content directory cannot be overwritten")
    else:
        directory.mkdir(parents=True)
        for name, raw in encoded.items():
            with (directory / name).open("xb") as stream:
                stream.write(raw)
    return load_pack(directory, expected_content_fingerprint=manifest["content_fingerprint"])
