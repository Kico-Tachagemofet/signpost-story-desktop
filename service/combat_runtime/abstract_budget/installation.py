"""New physical profile installation over an unchanged verified BP-B package."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path

from service.combat_rules.bp_b.loader import load_pack, _safe_file
from service.combat_rules.validator import fingerprint, strict_loads
from service.combat_runtime import BP_B_CONTENT_PIN

from . import ACTION, PROFILE, RULE
from .contracts import DECLARATION, checked_fingerprint, closed, digest, exact, need, schema_description, uint

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
BASE = REPO / "service/combat_rules/data/bp_b/packs/1.1.0" / BP_B_CONTENT_PIN[7:]
CODE = ("__init__.py", "contracts.py", "proofs.py", "installation.py", "adapter.py")
_VERIFIED = object()


def _sha(path):
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


def _read(path):
    try:
        return strict_loads(path.read_text(encoding="utf-8"))
    except (ValueError, TypeError, RecursionError):
        need(False, "ABSTRACT_INSTALLATION", "Exact integer JSON with unique object keys required")


def artifacts():
    files = {"abstract." + p: HERE / p for p in CODE}
    files["approved.abstract_space"] = HERE.parent / "abstract_space.py"
    for name in ("budget.py", "resources.py", "loader.py"):
        files["approved.bp." + name] = REPO / "service/combat_rules/bp_b" / name
    for name in ("costs.py", "path_costs.py", "validator.py", "__init__.py"):
        files["approved.shared." + name] = REPO / "service/combat_rules" / name
    return files


def declaration(value):
    closed(value, DECLARATION, "ABSTRACT_DECLARATION")
    need(isinstance(value["source_ref"], str) and value["source_ref"] and value["issuer"] == "installed_module_author"
         and isinstance(value["scene_id"], str) and value["scene_id"] and value["open_ground"] is True,
         "ABSTRACT_DECLARATION", "Explicit installed open-ground author declaration required")
    need(uint(value["valid_from_revision"]) and uint(value["valid_until_revision"])
         and value["valid_from_revision"] <= value["valid_until_revision"], "ABSTRACT_DECLARATION", "Bounded source validity required")
    sizes = value["entity_radii_u"]
    need(isinstance(sizes, dict) and len(sizes) == 2 and all(isinstance(k, str) and k and uint(v) for k, v in sizes.items()),
         "ABSTRACT_DECLARATION", "This profile requires two source-declared body sizes")
    return deepcopy(value)


def _definition(base):
    body = base.definition("action.move")
    body.pop("rules")
    body.update(kind="AbstractActionDefinition", contract_version=PROFILE, definition_id=ACTION,
                definition_version="1.0.0", display_name="Abstract movement budget proof (execution not connected)",
                target={"selection": "entities", "min_targets": 1, "max_targets": 1, "area_shapes": [], "spatial_rule_ids": []})
    body["cost_templates"][0].update(rule_ref=RULE, calculation="derived", amount=0)
    body["status"] = {"catalogue": "present", "definition": "defined", "resolver": "missing", "entry": "unavailable", "verification": "isolated"}
    body["effects"] = [{"effect_id": "abstract.move.pending_engine", "resolver_id": None,
                         "lifetime_rule_id": "abstract.move.once", "end_rule_ids": []}]
    return body


class AbstractBudgetPack:
    def __init__(self, token, directory, manifest, base, definition, policy, source):
        need(token is _VERIFIED, "ABSTRACT_INSTALLATION", "Use the verified physical loader")
        self.directory = directory
        self._manifest, self._base = deepcopy(manifest), base
        self._definition, self._policy, self._source = deepcopy(definition), deepcopy(policy), deepcopy(source)

    @property
    def pin(self):
        return {**self._base.pin, "contract_version": PROFILE, "interpreter_version": "abstract-settlement/1",
                "spatial_contract_version": "abstract_space/1", "content_fingerprint": self._manifest["content_fingerprint"]}

    @property
    def installation(self): return deepcopy(self._manifest)
    @property
    def rule_data(self): return self._base.rule_data
    @property
    def source_declaration(self): return deepcopy(self._source)
    @property
    def base_pin(self): return self._base.pin
    @property
    def definitions(self): return {ACTION: self.definition(ACTION)}

    def definition(self, definition_id):
        need(definition_id == ACTION, "ABSTRACT_DEFINITION", "Old definitions use their original pin/loader, not this profile")
        return {**deepcopy(self._definition), "rules": self.pin}

    def policy(self, definition_id):
        need(definition_id == ACTION, "ABSTRACT_DEFINITION", "This profile installs one generic proof-driven movement definition")
        return deepcopy(self._policy)

    def verify_current(self):
        need(isinstance(self.directory, Path) and self.directory.is_absolute(), "ABSTRACT_INSTALLATION", "Physical installation required")
        current = _read(_safe_file(self.directory, "manifest.json"))
        need(exact(current, self._manifest), "ABSTRACT_INSTALLATION", "Selected installation manifest changed")
        checked_fingerprint(current, "content_fingerprint", "ABSTRACT_INSTALLATION")
        need(exact(current["artifacts"], {k: _sha(p) for k, p in artifacts().items()}), "ABSTRACT_IMPLEMENTATION", "Actual loaded implementation files changed")
        for name in ("definition.json", "policy.json", "source.json", "schema.json"):
            need(_sha(_safe_file(self.directory, name)) == current["data"][name], "ABSTRACT_INSTALLATION", "Installed bytes changed")
        return self


def load_installation(directory, *, expected_content_fingerprint):
    directory = Path(directory).absolute()
    manifest = _read(_safe_file(directory, "manifest.json"))
    closed(manifest, {"kind", "profile", "base_pin", "artifacts", "data", "content_fingerprint"}, "ABSTRACT_INSTALLATION")
    digest(expected_content_fingerprint, "ABSTRACT_INSTALLATION")
    checked_fingerprint(manifest, "content_fingerprint", "ABSTRACT_INSTALLATION")
    need(manifest["kind"] == "AbstractBudgetInstallation" and manifest["profile"] == PROFILE
         and manifest["content_fingerprint"] == expected_content_fingerprint, "ABSTRACT_INSTALLATION", "Explicit selected profile pin required")
    base = load_pack(BASE, expected_content_fingerprint=BP_B_CONTENT_PIN)
    need(exact(manifest["base_pin"], base.pin) and exact(manifest["artifacts"], {k: _sha(p) for k, p in artifacts().items()}),
         "ABSTRACT_IMPLEMENTATION", "Exact approved base and runtime inventory required")
    names = {"definition.json", "policy.json", "source.json", "schema.json"}
    closed(manifest["data"], names, "ABSTRACT_INSTALLATION")
    need(all(_sha(_safe_file(directory, name)) == manifest["data"][name] for name in names),
         "ABSTRACT_INSTALLATION", "Closed physical data inventory required")
    read = lambda name: _read(_safe_file(directory, name))
    definition, policy, source = read("definition.json"), read("policy.json"), declaration(read("source.json"))
    expected_policy = base.policy("action.move")
    expected_policy.update(operation="spend")
    need(exact(definition, _definition(base)) and exact(policy, expected_policy) and exact(read("schema.json"), schema_description()),
         "ABSTRACT_INSTALLATION", "Definitions/policies/schema must match the actual compiler")
    return AbstractBudgetPack(_VERIFIED, directory, manifest, base, definition, policy, source).verify_current()


def build_installation(output, *, source_declaration):
    base = load_pack(BASE, expected_content_fingerprint=BP_B_CONTENT_PIN)
    source = declaration(source_declaration)
    policy = base.policy("action.move"); policy.update(operation="spend")
    payloads = {"definition.json": _definition(base), "policy.json": policy, "source.json": source, "schema.json": schema_description()}
    encoded = {name: (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2)+"\n").encode("utf-8") for name, value in payloads.items()}
    manifest = {"kind": "AbstractBudgetInstallation", "profile": PROFILE, "base_pin": base.pin,
                "artifacts": {k: _sha(p) for k, p in artifacts().items()},
                "data": {name: "sha256:"+hashlib.sha256(raw).hexdigest() for name, raw in encoded.items()}}
    manifest["content_fingerprint"] = fingerprint(manifest)
    encoded["manifest.json"] = (json.dumps(manifest, ensure_ascii=False, sort_keys=True, indent=2)+"\n").encode("utf-8")
    directory = Path(output).absolute() / manifest["content_fingerprint"][7:]
    if directory.exists():
        need(all(_safe_file(directory, name).read_bytes() == raw for name, raw in encoded.items()), "ABSTRACT_IMMUTABLE", "Existing installation cannot be overwritten")
    else:
        directory.mkdir(parents=True)
        for name, raw in encoded.items():
            with (directory / name).open("xb") as stream: stream.write(raw)
    return load_installation(directory, expected_content_fingerprint=manifest["content_fingerprint"])


def verified(pack):
    need(type(pack) is AbstractBudgetPack, "ABSTRACT_INSTALLATION", "An actual verified new-profile pack is required")
    return pack.verify_current()
