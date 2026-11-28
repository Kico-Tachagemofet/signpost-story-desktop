"""Read installed mechanical data; explicit builders retain authoring provenance.

Saved content identity, fixed operations, source references and resource data are
checked without requiring current source files to match a historical closure.
"""
from copy import deepcopy
import json
from pathlib import Path

from service.combat_rules import CONTRACT_VERSION, SPATIAL_CONTRACT_VERSION
from service.combat_rules.baseline import verify_baseline
from service.combat_rules.bp_b.catalogue import byte_fingerprint
from service.combat_rules.bp_b.fingerprint import candidate_snapshot
from service.combat_rules.bp_b.loader import load_pack as load_base, _safe_file, RUNTIME_ARTIFACTS as BASE_RUNTIME
from service.combat_rules.validator import (ROOT, read_json, rules_pin, manifest_fingerprint,
    definition_content_fingerprint, pin_from_content_manifest, require_mechanical_content, validate_document)

from . import RUNTIME_VERSION, BP_A_PIN, BP_B_SOURCE_PIN, BP_B_CONTENT_PIN, BQ_SOURCE_PIN
from .common import require
from .content import capture_recipes, compile_content, BASE_OPERATIONS, SPELL_OPERATIONS, RECIPE_KEYS
from . import installed_material
from .families import catalog as family_catalog
from .installation_cache import POLICY_VERSION as CACHE_POLICY_VERSION
from .physical_profiles import capture as capture_physical, SOURCE_FILES as PHYSICAL_SOURCE_FILES
from .map_adapter import runtime_assets as map_runtime_assets
from service.combat_content.maps.stormwreck_v1.layered2d import declarations as spatial_declarations

HERE = Path(__file__).absolute().parent
REPO = HERE.parents[1]
BASE_DIRECTORY = ROOT / "data/bp_b/packs/1.1.0" / BP_B_CONTENT_PIN[7:]
FILES = ("__init__.py", "common.py", "content.py", "installation.py", "actors.py", "randomness.py",
         "state.py", "effects.py", "engine.py", "movement.py", "lifecycle.py", "projection.py", "recovery.py", "transactions.py", "fixtures.py", "families.py", "damage_resolution.py", "installation_cache.py", "integrity.py", "bridge.py", "weapons.py", "map_adapter.py", "physical_profiles.py", "spatial_profiles.py", "layered2d.py", "scene_interactions.py", "preview_feedback.py")
DATA_FILES = {"runtime.definitions": "definitions.json", "runtime.policies": "policies.json",
              "runtime.operations": "operations.json", "runtime.adopted": "adopted-recipes.json",
              "runtime.rules": "rule-data.json", "runtime.dependencies": "approved-dependencies.json", "runtime.families": "families.json",
              "runtime.physical": "physical-profiles.json", "runtime.spatial": "spatial-profiles.json"}
_VERIFIED = object()


def _base(directory=None):
    """Read the installed BP tables; old source receipts are diagnostic metadata."""
    path = Path(directory) if directory is not None else BASE_DIRECTORY
    manifest = read_json(_safe_file(path, 'manifest.json'))
    return load_base(path, expected_content_fingerprint=manifest['content_fingerprint'])


def _spatial_snapshot():
    from service.combat_space.probes.implementation_manifest import snapshot
    value = snapshot()
    require(value["snapshot_sha256"] == BQ_SOURCE_PIN, "BQ_GATE", "Spatial files differ from the external approved pin")
    return value


def _runtime_artifacts():
    result = {"runtime.code." + name.removesuffix(".py"): (HERE / name, "resolver") for name in FILES}
    result.update(BASE_RUNTIME)
    result["runtime.engine.dice"] = (REPO / "dice.py", "interpreter")
    result["runtime.engine.jiaobei"] = (REPO / "symbols/jiaobei.py", "interpreter")
    result.update(map_runtime_assets())
    result.update({"runtime.physical.source." + kind: (path, "rule_data") for kind, path in PHYSICAL_SOURCE_FILES.items()})
    for item in _spatial_snapshot()["files"]:
        # Fixed approved BQ inventory, never a manifest-directed code path.
        aid = "runtime.bq." + byte_fingerprint(item["path"].encode())[7:31]
        result[aid] = (HERE.parent / "combat_space" / item["path"], "interpreter")
    return result


class RuntimePack:
    """Constructed only after actual files, bindings and external selection pass."""
    def __init__(self, token, directory, base, installation, definitions, policies, operations, rules, adopted, families, physical, spatial):
        require(token is _VERIFIED, "INSTALLATION_REQUIRED", "Use load_installation, never construct an unchecked runtime pack")
        self.directory = directory.absolute()
        self._base = base
        self._installation = deepcopy(installation)
        self._definitions, self._policies = deepcopy(definitions), deepcopy(policies)
        self._operations, self._rules, self._adopted = deepcopy(operations), deepcopy(rules), deepcopy(adopted)
        self._families = deepcopy(families)
        self._physical = deepcopy(physical)
        self._spatial = deepcopy(spatial)

    @property
    def installation(self): return deepcopy(self._installation)
    @property
    def pin(self): return pin_from_content_manifest(self._installation["active"])
    @property
    def definitions(self): return deepcopy(self._definitions)
    @property
    def rule_data(self): return deepcopy(self._rules)
    @property
    def adopted(self): return deepcopy(self._adopted)
    @property
    def physical_profiles(self): return deepcopy(self._physical)
    @property
    def spatial_recipes(self): return deepcopy(self._spatial)
    def definition(self, identity):
        require(identity in self._definitions, "UNKNOWN_DEFINITION", "Definition is outside the selected installation")
        return deepcopy(self._definitions[identity])
    def policy(self, identity):
        require(identity in self._policies, "UNKNOWN_DEFINITION", "Definition has no installed budget policy")
        return deepcopy(self._policies[identity])
    def operation(self, identity):
        require(identity in self._operations, "MISSING_RESOLVER", "No installed executable effect; no costs may be committed")
        return self._operations[identity]
    def source_bytes(self, identity): return self._base.source_bytes(identity)
    def family_recipe(self, identity): return deepcopy(self._families.get(identity))


def load_installation(directory, *, expected_content_fingerprint, base_directory=None):
    """Read installed mechanical data without rebuilding authoring/source closure."""
    base = _base(base_directory)
    directory = Path(directory)
    require({p.name for p in directory.iterdir()} == set(DATA_FILES.values()) | {'manifest.json'},
            'INSTALLATION_ARTIFACTS', 'Installed runtime material is incomplete')
    manifest = read_json(_safe_file(directory, "manifest.json"))
    require(manifest["content_fingerprint"] == expected_content_fingerprint == manifest_fingerprint(manifest),
            "CONTENT_PIN", "Selected/saved runtime content differs")
    require(manifest["extension"] is None, "K6_APPROVAL_REQUIRED", "Temporary adjudication requires its approval-aware installer")
    installation = {"kind": "ContentInstallation", "contract_version": CONTRACT_VERSION,
                    "base": deepcopy(manifest), "active": deepcopy(manifest), "approval_event": None}
    install_issues = require_mechanical_content(installation)
    require(not install_issues, "INSTALLATION_SHAPE", "; ".join(i.code + ":" + i.path for i in install_issues[:6]))
    deps = {d["artifact_id"]: d for d in manifest["dependencies"]}
    for key, name in DATA_FILES.items():
        require(key in deps and deps[key]['kind'] == 'rule_data', 'INSTALLATION_ARTIFACTS', 'Installed rule-data declaration missing: ' + key)
        _safe_file(directory, name)
    provenance = read_json(_safe_file(directory, 'approved-dependencies.json'))
    require(type(provenance) is dict and set(provenance) == {'bp_a', 'bp_b_source', 'bp_b_content', 'bq_source', 'pure_validation_cache'}
            and all(type(value) is str for value in provenance.values()), 'DEPENDENCY_DATA', 'Installed dependency provenance is incomplete')
    bodies = read_json(_safe_file(directory, "definitions.json"))
    definitions = installed_material.definitions(manifest, bodies)
    adopted = read_json(_safe_file(directory, "adopted-recipes.json"))
    require(type(adopted) is dict and adopted.get('format_version') == '1.0.0'
            and type(adopted.get('recipes')) is dict and set(adopted['recipes']) == RECIPE_KEYS
            and type(adopted.get('templates')) is dict and 'stormwreck_zombie_2014' in adopted['templates'],
            'RECIPE_MISSING', 'Installed adopted source recipes are incomplete')
    installed_material.references(adopted, base)
    operations = read_json(_safe_file(directory, 'operations.json'))
    fixed = {**BASE_OPERATIONS, 'action.uncanny_dodge': 'uncanny_dodge', 'action.sneak_attack': 'sneak_attack',
        'action.monster.attack': 'monster_attack', 'action.turn_start_hook': 'start_hooks', 'action.scene_interaction': 'scene_interaction'}
    installed_material.operations(operations, definitions, fixed, SPELL_OPERATIONS, connections=True)
    policies = read_json(_safe_file(directory, "policies.json"))
    installed_material.policies(policies, definitions)
    effects = {e["effect_id"]: e for e in manifest["effects"]}
    expected_effects = {"runtime." + op: {"effect_id": "runtime." + op, "resolver_id": "runtime." + op + ".v1",
                        "resolver_version": RUNTIME_VERSION, "implementation_fingerprint": deps["runtime.code.engine"]["content_fingerprint"]}
                        for op in operations.values()}
    require(effects == expected_effects and len(effects) == len(manifest["effects"]), "RESOLVER_BINDING", "Each actual resolver must bind the running executor bytes")
    rules = read_json(_safe_file(directory, "rule-data.json"))
    installed_material.rule_data(rules)
    require(rules == base.rule_data, "RULE_DATA", "Approved base numeric tables must remain exact; adopted adjustments live in the pinned actor adapter")
    families = read_json(_safe_file(directory, "families.json"))
    require(families == family_catalog(base, adopted), "FAMILY_BINDING", "Unknown or changed family recipe")
    physical = read_json(_safe_file(directory, "physical-profiles.json"))
    require(type(physical) is dict and physical.get('format_version') == '1.0.0'
            and type(physical.get('documents')) is dict and set(physical['documents']) == {'pc', 'creature'}
            and type(physical.get('source_fingerprints')) is dict,
            'PHYSICAL_SOURCE', 'Installed standing envelope documents are incomplete')
    for document in physical['documents'].values():
        require(type(document) is dict and type(document.get('selections')) is list,
                'PHYSICAL_SOURCE', 'Installed body selections must be a list')
        for row in document['selections']:
            require(type(row) is dict, 'PHYSICAL_SOURCE', 'Installed body selection must be an object')
            # The installed author catalogue includes both fixed envelopes and
            # unselected alternatives. Loading alternatives grants no choice:
            # pc_template still requires an actual selected standing profile.
            choices = [row] if 'standing' in row else row.get('body_choices')
            require(type(choices) is list and bool(choices)
                    and all(type(choice) is dict and type(choice.get('editorial_body_profile_key')) is str
                    and bool(choice['editorial_body_profile_key']) and type(choice.get('standing')) is dict
                    and all(type(choice['standing'].get(k)) is int and choice['standing'][k] > 0
                    for k in ('radius_u', 'height_u')) for choice in choices),
                    'PHYSICAL_SOURCE', 'Installed standing dimensions must be positive source values')
    installed_material.references(physical, base)
    spatial = read_json(_safe_file(directory, "spatial-profiles.json"))
    require(type(spatial) is dict and bool(spatial) and all(type(row) is dict and type(row.get('connections')) is list
            for row in spatial.values()), 'SPATIAL_SOURCE', 'Installed spatial declarations are incomplete')
    return RuntimePack(_VERIFIED, directory, base, installation, definitions, policies, operations, rules, adopted, families, physical, spatial)


def build_installation(output_root=HERE / "data/packs"):
    """Development packaging only; immutable directory, not approval/default."""
    base = _base()
    artifacts = _runtime_artifacts()
    require(all(p.is_file() for p, _ in artifacts.values()), "IMPLEMENTATION_MISSING", "Cannot package unimplemented resolvers")
    adopted = capture_recipes(HERE.parent / "combat_content/source_recipes", base)
    defs, policies, operations = compile_content(base, adopted)
    payloads = {"definitions.json": [{k: v for k, v in d.items() if k != "rules"} for d in defs.values()],
                "policies.json": policies, "operations.json": operations, "adopted-recipes.json": adopted,
                "rule-data.json": base.rule_data, "families.json": family_catalog(base, adopted), "physical-profiles.json": capture_physical(), "spatial-profiles.json": spatial_declarations(), "approved-dependencies.json":
                {"bp_a": BP_A_PIN, "bp_b_source": BP_B_SOURCE_PIN, "bp_b_content": BP_B_CONTENT_PIN, "bq_source": BQ_SOURCE_PIN, "pure_validation_cache": CACHE_POLICY_VERSION}}
    encoded = {k: (json.dumps(v, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8") for k, v in payloads.items()}
    deps = [{"artifact_id": k, "kind": kind, "version": RUNTIME_VERSION, "content_fingerprint": byte_fingerprint(p.read_bytes())}
            for k, (p, kind) in artifacts.items()]
    deps += [{"artifact_id": k, "kind": "rule_data", "version": RUNTIME_VERSION, "content_fingerprint": byte_fingerprint(encoded[name])} for k, name in DATA_FILES.items()]
    engine_hash = next(d["content_fingerprint"] for d in deps if d["artifact_id"] == "runtime.code.engine")
    m = {"kind": "ContentManifest", "contract_version": CONTRACT_VERSION, "ruleset_id": "dnd.bg3", "version": "1.0.0",
         "variant": "normal", "interpreter_version": "1.0.0", "spatial_contract_version": SPATIAL_CONTRACT_VERSION,
         "metadata_fingerprint": rules_pin()["content_fingerprint"], "content_fingerprint": "sha256:" + "0" * 64,
         "definitions": [{"definition_id": d["definition_id"], "definition_version": d["definition_version"], "content_fingerprint": definition_content_fingerprint(d)} for d in defs.values()],
         "effects": [{"effect_id": "runtime." + op, "resolver_id": "runtime." + op + ".v1", "resolver_version": RUNTIME_VERSION,
                      "implementation_fingerprint": engine_hash} for op in sorted(set(operations.values()))], "dependencies": deps, "extension": None}
    m["content_fingerprint"] = manifest_fingerprint(m)
    encoded["manifest.json"] = (json.dumps(m, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8")
    directory = Path(output_root) / RUNTIME_VERSION / m["content_fingerprint"][7:]
    if directory.exists():
        require(all(_safe_file(directory, k).read_bytes() == v for k, v in encoded.items()), "IMMUTABLE_CONTENT", "Existing content is never overwritten")
    else:
        directory.mkdir(parents=True)
        for key, raw in encoded.items():
            with (directory / key).open("xb") as stream: stream.write(raw)
    return load_installation(directory, expected_content_fingerprint=m["content_fingerprint"])
