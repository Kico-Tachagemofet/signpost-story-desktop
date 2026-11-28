"""Strict DTO and bundle validation, with no production imports or save access.

JSON Schema establishes closed shapes; semantic checks establish local invariants;
bundle checks bind identities, knowledge and ledger references across documents.
No function in this module mutates supplied objects or executes mechanics.
"""
from __future__ import annotations

import copy
from dataclasses import asdict, dataclass
from functools import lru_cache
import hashlib
import json
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator, FormatChecker

from . import CONTRACT_VERSION, SPATIAL_CONTRACT_VERSION
from .path_costs import path_cost_errors, path_prefix_cost, PathCostError

ROOT = Path(__file__).resolve().parent


@dataclass(frozen=True)
class Issue:
    code: str
    path: str
    message: str

    def as_dict(self):
        return asdict(self)


def _json_domain(value):
    if value is None or type(value) in (bool, int, str):
        return True
    if type(value) is list:
        return all(_json_domain(v) for v in value)
    if type(value) is dict:
        return all(type(k) is str and _json_domain(v) for k, v in value.items())
    return False


def canonical_json(value: Any) -> str:
    if not _json_domain(value):
        raise ValueError("Only JSON values with integer numbers are accepted")
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def fingerprint(value: Any) -> str:
    return "sha256:" + hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON object key")
        result[key] = value
    return result


def _bad_number(_):
    raise ValueError("Floating point and non-finite numbers are not part of this contract")


def strict_loads(text: str):
    return json.loads(text, object_pairs_hook=_unique_pairs, parse_float=_bad_number, parse_constant=_bad_number)


def read_json(path):
    return strict_loads(Path(path).read_text(encoding="utf-8-sig"))


@lru_cache(maxsize=1)
def _schema():
    return read_json(ROOT / "contracts" / "v1_2" / "schema.json")


def load_schema():
    return copy.deepcopy(_schema())


def rules_pin():
    """Contract-fixture metadata pin only; never use this as a production new-game default."""
    rules = read_json(ROOT / "data" / "ruleset-v1.json")
    return {key: rules[key] for key in ("ruleset_id", "version", "variant", "contract_version", "interpreter_version", "spatial_contract_version")} | {"content_fingerprint": fingerprint(rules)}


def definition_content_fingerprint(definition):
    """Hash the immutable definition body, omitting its pack back-reference to avoid a cycle."""
    return fingerprint({key: value for key, value in definition.items() if key != "rules"})


def manifest_fingerprint(manifest):
    return fingerprint({key: value for key, value in manifest.items() if key != "content_fingerprint"})


def pin_from_content_manifest(manifest):
    """Derive identity only; validate the manifest before installing it."""
    return {key: manifest[key] for key in ("ruleset_id", "version", "variant", "contract_version", "interpreter_version", "spatial_contract_version", "content_fingerprint")}


def require_mechanical_content(installed_content):
    """Require the trusted installer's closed context, never a client-supplied demo pin.

    BP-B/K3 must verify artifact bytes and fetch approvals from their authoritative log
    before constructing this context. This function checks its serialized coherence,
    not the authenticity or existence of files named by an untrusted caller.
    """
    if installed_content is None:
        return [Issue("CONTENT_MANIFEST_REQUIRED", "", "A validated immutable mechanical content manifest is required")]
    if not isinstance(installed_content, dict) or installed_content.get("kind") != "ContentInstallation":
        return [Issue("CONTENT_MANIFEST_REQUIRED", "", "Installed context must be a closed ContentInstallation DTO")]
    return validate_document(installed_content)


def require_compatible_pin(saved_pin, installed_pin=None):
    """Return [] for the exact installed identity; never silently upgrade a save."""
    expected = rules_pin() if installed_pin is None else installed_pin
    return [] if saved_pin == expected else [Issue("RULES_PIN_MISMATCH", "/rules", "Exact matching rules and interpreter/spatial adapters are required")]


def _walk(value, path=""):
    if isinstance(value, dict):
        yield value, path
        for key, child in value.items():
            yield from _walk(child, path + "/" + key)
    elif isinstance(value, list):
        for index, child in enumerate(value):
            yield from _walk(child, path + "/" + str(index))


def _duplicates(items, key):
    values = [key(x) for x in items]
    keys = [canonical_json(list(value) if isinstance(value, tuple) else value) for value in values]
    return len(keys) != len(set(keys))


def _rounded_ratio(num, den):
    sign = -1 if num < 0 else 1
    q, r = divmod(abs(num), den)
    return sign * (q + (2*r >= den))


def _read_gate_valid(gate):
    presentation, status = gate["presentation"], gate["status"]
    if status == "not_required":
        return presentation == "none" and gate["completed_round"] == 0 and all(gate[k] is None for k in
            ("narrative_event_id", "ack_request_id", "settled_event_range", "narrative_failure_event_id", "log_only_choice_request_id"))
    if gate["settled_event_range"] is None or gate["completed_round"] < 1:
        return False
    if (status == "acknowledged") != (gate["ack_request_id"] is not None):
        return False
    if presentation == "generating":
        return status == "awaiting" and all(gate[k] is None for k in ("narrative_event_id", "narrative_failure_event_id", "log_only_choice_request_id"))
    if presentation == "narrative_failed":
        return status == "awaiting" and gate["narrative_event_id"] is None and gate["narrative_failure_event_id"] is not None and gate["log_only_choice_request_id"] is None
    if presentation == "narrative_ready":
        return gate["narrative_event_id"] is not None and gate["narrative_failure_event_id"] is None and gate["log_only_choice_request_id"] is None
    if presentation == "combat_log_selected":
        return gate["narrative_event_id"] is None and gate["narrative_failure_event_id"] is not None and gate["log_only_choice_request_id"] is not None
    return False


def projected_geometry(scene, observer_id):
    """Stable known-world identity only. This is projection, not a spatial query."""
    knowledge = next((k for k in scene["knowledge"] if k["observer_id"] == observer_id), None)
    if knowledge is None:
        raise ValueError("Observer is not registered in the scene")
    result = copy.deepcopy(knowledge["geometry_snapshot"])
    result["ambient_light"] = knowledge["ambient_light_snapshot"]
    result["observations"] = copy.deepcopy(knowledge["entity_observations"])
    for output, observations in (("objects", "object_observations"), ("doors", "door_observations"),
                                  ("regions", "region_observations"), ("lights", "light_observations")):
        result[output] = copy.deepcopy(knowledge[observations])
    return result


def query_identity(scene, observer_id=None):
    if observer_id is None:
        observer = None
        geom_hash = scene["geometry_fingerprint"]
    else:
        known = next(k for k in scene["knowledge"] if k["observer_id"] == observer_id)
        observer = {"observer_id": observer_id, "knowledge_revision": known["revision"]}
        geom_hash = fingerprint(projected_geometry(scene, observer_id))
    return {"scope": copy.deepcopy(scene["scope"]), "scene_revision": scene["revision"],
        "geometry_fingerprint": geom_hash, "rules": copy.deepcopy(scene["rules"]),
        "spatial_contract_version": SPATIAL_CONTRACT_VERSION,
        "audience": "authority" if observer is None else "observer", "observer": observer}


def _local(doc, path, issues):
    def check(condition, code, suffix, message):
        if not condition:
            issues.append(Issue(code, path + suffix, message))

    kind = doc.get("kind")
    if kind == "ContentInstallation":
        base, active, approval = doc["base"], doc["active"], doc["approval_event"]
        extension = active["extension"]
        check(base["extension"] is None, "CONTENT_EXTENSION_BASE", "/base", "A scoped overlay preserves one immutable unextended base")
        if extension is None:
            check(base == active and approval is None, "CONTENT_INSTALLATION", "/active", "Base installation has identical base/active manifest and no extension approval")
        else:
            check(extension["base_content_fingerprint"] == base["content_fingerprint"], "CONTENT_EXTENSION_BASE", "/active/extension", "Overlay references another immutable base")
            base_definitions = {x["definition_id"]: x for x in base["definitions"]}
            active_definitions = {x["definition_id"]: x for x in active["definitions"]}
            additions = set(extension["added_definition_ids"])
            check(not additions.intersection(base_definitions) and set(active_definitions) == set(base_definitions) | additions and all(active_definitions.get(k) == value for k, value in base_definitions.items()), "CONTENT_EXTENSION_REPLACES_BASE", "/active/definitions", "Overlay adds reviewed definitions without removing or replacing base definitions")
            check(active["effects"] == base["effects"] and active["dependencies"] == base["dependencies"], "CONTENT_EXTENSION_RESOLVERS", "/active", "Temporary adjudication only composes the base white-listed mechanics")
            check(set(extension["allowed_effect_ids"]) <= {x["effect_id"] for x in base["effects"]}, "CONTENT_EXTENSION_WHITELIST", "/active/extension", "Overlay effect whitelist must come from base effects")
            check(approval is not None, "CONTENT_EXTENSION_APPROVAL", "/approval_event", "Scoped overlay requires its immutable player-approval event")
            if approval:
                p = approval["payload"]
                check(approval["scope"] == extension["scope"] and approval["event_id"] == extension["approval_event_id"] and approval["rules"] == pin_from_content_manifest(base), "CONTENT_EXTENSION_APPROVAL", "/approval_event", "Approval must come from this game/branch and the preserved base content")
                check(p["type"] == "content_extension_approved" and p.get("base_content_fingerprint") == base["content_fingerprint"] and p.get("extension_content_fingerprint") == active["content_fingerprint"] and set(p.get("added_definition_ids", [])) == additions and set(p.get("allowed_effect_ids", [])) == set(extension["allowed_effect_ids"]) and p.get("approval_request_id") == approval["request_id"], "CONTENT_EXTENSION_APPROVAL", "/approval_event", "Approval must bind the complete overlay, white list and explicit player request")
    elif kind == "ContentManifest":
        check(doc["metadata_fingerprint"] == rules_pin()["content_fingerprint"], "CONTENT_METADATA_PIN", "/metadata_fingerprint", "Mechanical pack must bind the approved high-level metadata")
        check(doc["content_fingerprint"] == manifest_fingerprint(doc), "CONTENT_MANIFEST_FINGERPRINT", "/content_fingerprint", "Full immutable manifest content does not match its identity")
        check(not _duplicates(doc["definitions"], lambda x: x["definition_id"]), "DUPLICATE_CONTENT_DEFINITION", "/definitions", "Definition identity is unique in a mechanical pack")
        check(not _duplicates(doc["effects"], lambda x: x["effect_id"]), "DUPLICATE_CONTENT_EFFECT", "/effects", "Effect identity is unique in a mechanical pack")
        check(not _duplicates(doc["dependencies"], lambda x: x["artifact_id"]), "DUPLICATE_CONTENT_DEPENDENCY", "/dependencies", "Dependency artifact identity is unique")
        check({"rule_data", "interpreter"} <= {x["kind"] for x in doc["dependencies"]}, "CONTENT_DEPENDENCIES", "/dependencies", "Mechanical content pins both rule data and its interpreter implementation")
        if doc["extension"]:
            extension = doc["extension"]
            check(extension["base_content_fingerprint"] != doc["content_fingerprint"] and set(extension["added_definition_ids"]) <= {x["definition_id"] for x in doc["definitions"]}, "CONTENT_EXTENSION_BASE", "/extension", "Overlay identity and added definitions must be explicit")
    elif kind == "SceneState":
        geo = doc["geometry"]
        check(bool(geo["surfaces"]), "SCENE_SURFACES", "/geometry/surfaces", "An authoritative scene needs declared surfaces")
        check(doc["geometry_fingerprint"] == fingerprint(geo), "GEOMETRY_FINGERPRINT", "/geometry_fingerprint", "Geometry content does not match its fingerprint")
        ids = {}
        groups = [(geo["surfaces"], "surface_id"), (geo["obstacles"], "obstacle_id"),
                  (geo["connections"], "connection_id"), (doc["entities"], "entity_id"),
                  (doc["objects"], "object_id"), (doc["doors"], "door_id"), (doc["regions"], "region_id"), (doc["lights"], "light_id")]
        for items, key in groups:
            check(not _duplicates(items, lambda x: x[key]), "DUPLICATE_ID", "/"+key, "Stable IDs must be unique")
            ids[key] = {x[key] for x in items}
        surfaces = {s["surface_id"]: s for s in geo["surfaces"]}
        authoritative_positions = {k: v for k, v in doc.items() if k != "knowledge"}
        for node, at in _walk(authoritative_positions):
            if set(("x_u", "y_u", "z_u", "surface_id", "layer_id")) <= node.keys() and node["surface_id"] is not None:
                surface = surfaces.get(node["surface_id"])
                check(surface is not None, "SURFACE_REFERENCE", at, "Grounded position needs a scene surface")
                if surface:
                    check(node["layer_id"] == surface["layer_id"], "SURFACE_LAYER", at, "Position and surface layers differ")
                    plane = surface["height_plane"]
                    residual = plane["a_num"]*node["x_u"]+plane["b_num"]*node["y_u"]+plane["c_num"]-plane["denominator"]*node["z_u"]
                    normal_squared = plane["a_num"]**2+plane["b_num"]**2+plane["denominator"]**2
                    check(residual**2 <= normal_squared, "SURFACE_HEIGHT", at, "Grounded position must be within 1u normal distance of the exact rational plane")
        for surface in geo["surfaces"]:
            rings = [surface["polygon"], *surface["holes"]]
            for ring in rings:
                check(len({(p["x_u"], p["y_u"]) for p in ring}) >= 3, "DEGENERATE_RING", "/geometry/surfaces", "A ring needs at least three distinct vertices; BQ validates geometry")
        for conn in geo["connections"]:
            check(conn["from_surface_id"] in surfaces and conn["to_surface_id"] in surfaces,
                  "SURFACE_REFERENCE", "/geometry/connections", "Connection endpoints need declared surfaces")
            check(conn["from_position"]["surface_id"] == conn["from_surface_id"] and conn["to_position"]["surface_id"] == conn["to_surface_id"],
                  "CONNECTION_SURFACE", "/geometry/connections", "Connection position does not bind its endpoint surface")
        for obstacle in geo["obstacles"]:
            check(obstacle["z_min_u"] <= obstacle["z_max_u"], "HEIGHT_INTERVAL", "/geometry/obstacles", "Height interval is reversed")
        for light in doc["lights"]:
            check(light["bright_radius_u"] <= light["dim_radius_u"], "LIGHT_RADIUS", "/lights", "Dim-light envelope must contain bright light")
        for door in doc["doors"]:
            check(door["obstacle_id"] in ids["obstacle_id"], "DOOR_OBSTACLE", "/doors", "Door needs its declared obstacle")
        check(not _duplicates(doc["knowledge"], lambda x: x["observer_id"]), "DUPLICATE_OBSERVER", "/knowledge", "Each observer has one knowledge revision")
        for known in doc["knowledge"]:
            check(not _duplicates(known["entity_observations"], lambda x: x["entity_id"]), "DUPLICATE_OBSERVATION", "/knowledge", "An entity has one observation per observer")
            entities = {e["entity_id"]: e for e in doc["entities"]}
            for obs in known["entity_observations"]:
                if obs["visibility"] == "current":
                    check(obs["entity_id"] in entities, "KNOWLEDGE_REFERENCE", "/knowledge/entity_observations", "Current observation entity is absent")
                    if obs["entity_id"] in entities:
                        check(obs["last_known_position"] == entities[obs["entity_id"]]["position"] and obs["last_known_footprint"] == entities[obs["entity_id"]]["footprint"], "CURRENT_OBSERVATION", "/knowledge/entity_observations", "Current observation must match authoritative position and footprint")
            for field, source, key in (("object_observations", "objects", "object_id"), ("door_observations", "doors", "door_id"), ("region_observations", "regions", "region_id"), ("light_observations", "lights", "light_id")):
                check(not _duplicates(known[field], lambda x: x[key]), "DUPLICATE_OBSERVATION", "/knowledge/"+field, "One snapshot per observed object")
                authority = {x[key]: x for x in doc[source]}
                for observation in known[field]:
                    check(observation[key] == observation["last_known_state"][key], "OBSERVATION_IDENTITY", "/knowledge/"+field, "Observation and snapshot identify different objects")
                    if observation["visibility"] == "current":
                        check(observation[key] in authority and observation["last_known_state"] == authority[observation[key]], "CURRENT_OBSERVATION", "/knowledge/"+field, "Current observed state must match authority; remembered state must not refresh silently")
    elif kind == "ActionDefinition":
        status = doc["status"]
        check(status["entry"] != "available" or (status["definition"] == "defined" and status["resolver"] == "implemented" and status["verification"] != "unverified"),
              "MISSING_RESOLVER", "/status", "Available entries require defined, implemented and verified mechanics")
        check(status["resolver"] != "implemented" or all(e["resolver_id"] for e in doc["effects"]), "MISSING_RESOLVER", "/effects", "Implemented effect entries require resolver identity")
        target = doc["target"]
        check(target["min_targets"] <= target["max_targets"], "TARGET_COUNT", "/target", "Target count is reversed")
        check((target["selection"] == "area") == bool(target["area_shapes"]), "TARGET_SHAPE", "/target", "Only area selection declares nonempty area shapes")
        for checkdef in doc["checks"]:
            check(checkdef["method"] != "jiaobei" or (checkdef["stage"] in ("attack_roll", "ability_check") and checkdef["modifier_policy"] == "no_probability_conversion"), "JIAOBEI_STAGE", "/checks", "Cup adjudication replaces designated hit/check stages, never a save or probability conversion")
        check(not _duplicates(doc["checks"], lambda x: x["stage"]), "DUPLICATE_CHECK_STAGE", "/checks", "One adjudication method per check stage")
        check(not _duplicates(doc["costs"]+doc["cost_templates"], lambda x: x["cost_id"]), "DUPLICATE_COST", "/costs", "Fixed and templated cost IDs are jointly unique per definition")
        for template in doc["cost_templates"]:
            rule, selector, kind = template["rule_ref"], template["resource_selector"]["type"], template["kind"]
            fixed = template["calculation"] == "fixed"
            check(fixed == (template["amount"] is not None) and fixed == (rule == "cost.fixed.v1"),
                  "COST_TEMPLATE_RULE", "/cost_templates", "Only a fixed template supplies an amount; rule amounts are computed")
            expected = {"cost.path_movement.v1": ("movement", {"actor", "fixed", "selected_grant"}),
                "cost.stand_half_speed.v1": ("movement", {"actor", "fixed", "selected_grant"}),
                "cost.selected_slot.v1": ("spell_slot", {"selected_slot"}),
                "cost.selected_item.v1": ("item", {"selected_item"}),
                "cost.attack_sequence.v1": ("attack", {"attack_sequence"})}.get(rule)
            check((kind == expected[0] and selector in expected[1]) if expected else
                  (selector in {"actor", "fixed", "selected_grant"} and kind != "attack"),
                  "COST_TEMPLATE_RULE", "/cost_templates", "Rule, resource selector and cost kind must match the bounded interpreter table")
        if doc["definition_id"] == "reaction.cutting_words.legacy":
            check("save_roll" not in {x["stage"] for x in doc["checks"]} and "before_save_roll" not in doc["interruptible_phases"], "CUTTING_WORDS_VARIANT", "/checks", "Frozen Cutting Words does not reduce saves")
    elif kind == "ActionPreview":
        check(doc["identity"]["audience"] == "observer", "PREVIEW_AUTHORITY_LEAK", "/identity", "Player previews must use observer identity")
        check(not doc["legal"] or (not doc["reasons"] and not doc["missing_choices"]), "PREVIEW_LEGALITY", "/legal", "Legal preview cannot have rejection reasons or missing choices")
        check(doc["legal"] or bool(doc["reasons"] or doc["missing_choices"]), "PREVIEW_LEGALITY", "/legal", "Illegal preview requires an actionable reason")
    elif kind == "BudgetContext":
        check((doc["path"] is None) == (doc["path_request"] is None), "COST_PATH_BINDING", "/path_request", "Planned path and original trusted request binding are present together")
        check(doc["scope"] == doc["scene_identity"]["scope"] and doc["rules"] == doc["scene_identity"]["rules"],
              "COST_CONTEXT_BINDING", "/scene_identity", "Projection identity must match its scope and pin")
        check(doc["path"] is None or doc["path"]["identity"] == doc["scene_identity"],
              "COST_PATH_BINDING", "/path", "Path and cost projection must identify the same scene/knowledge")
        check(not _duplicates(doc["slot_resources"], lambda x: x["resource"])
              and not _duplicates(doc["item_resources"], lambda x: x["item_instance_id"])
              and not _duplicates(doc["item_resources"], lambda x: x["resource"]),
              "COST_CONTEXT_RESOURCE", "", "A projected slot/item resource has one unambiguous identity")
        resources = [g["resource"] for g in doc["budget"]["grants"]]
        check(all(item["resource"] in resources for item in doc["slot_resources"]+doc["item_resources"]),
              "COST_CONTEXT_RESOURCE", "", "Projected slot/item resources must exist in the same personal budget")
    elif kind == "BudgetQuote":
        from .costs import quote_fingerprint
        check(doc["quote_fingerprint"] == quote_fingerprint(doc), "COST_QUOTE_FINGERPRINT", "/quote_fingerprint", "Quote content changed")
        check(not _duplicates(doc["bindings"], lambda x: x["cost_id"]), "DUPLICATE_COST", "/bindings", "One binding per fixed cost/template")
        check(doc["scope"] == doc["scene_identity"]["scope"] and doc["rules"] == doc["scene_identity"]["rules"],
              "COST_CONTEXT_BINDING", "/scene_identity", "Quote identity cannot cross a scope/rule pin")
        for binding in doc["bindings"]:
            check((binding["kind"] == "attack") == (binding["attack_sequence_id"] is not None),
                  "COST_BINDING_TARGET", "/bindings", "Attack quota debit is distinct from its original main-action grant")
            check(binding["amount"] > 0 or (binding["source"] == "template" and binding["rule_ref"] == "cost.path_movement.v1"),
                  "COST_BINDING_ZERO", "/bindings", "Only actual path movement may have a zero binding")
    elif kind == "ActionReceipt":
        check(doc["request_fingerprint"] == fingerprint(doc["intent"]), "REQUEST_FINGERPRINT", "/request_fingerprint", "Receipt must bind the complete original intent")
        pending = doc["status"] == "pending"
        check((bool(doc["continuation_stack"]) and bool(doc["pending_window_ids"]) and doc["outcome"] is None) if pending else (not doc["continuation_stack"] and not doc["pending_window_ids"] and doc["outcome"] is not None),
              "RECEIPT_LIFECYCLE", "/status", "Pending needs stack/windows; completed needs only final outcome")
        check(bool(doc["executed_phases"]), "PREFLIGHT_RECEIPT", "/executed_phases", "Preflight rejection is not an executed receipt")
        check(all(x["phase"] != "preflight" for x in doc["executed_phases"]), "PREFLIGHT_RECEIPT", "/executed_phases", "Receipt records executed stages only")
        if pending:
            check(not any(x["phase"] == "finalize" for x in doc["executed_phases"]), "RECEIPT_LIFECYCLE", "/executed_phases", "Pending action cannot already be finalized")
        else:
            check(doc["executed_phases"][-1]["phase"] == "finalize", "RECEIPT_LIFECYCLE", "/executed_phases", "Completed receipt ends at finalize")
        stack = doc["continuation_stack"]
        check(not _duplicates(stack, lambda x: x["frame_id"]), "DUPLICATE_FRAME", "/continuation_stack", "Continuation frame IDs must be unique")
        for i, frame in enumerate(stack):
            check(frame["root_action_id"] == doc["action_id"] and frame["parent_frame_id"] == (stack[i-1]["frame_id"] if i else None), "CONTINUATION_PARENT", "/continuation_stack", "Frames form one ordered root-owned parent chain")
            cursor = frame["path_cursor"]
            if cursor:
                pathdoc = doc["path_snapshot"]
                check(pathdoc is not None, "PATH_CURSOR_BINDING", "/path_snapshot", "A path cursor requires the original immutable path")
                if pathdoc:
                    for key in ("path_id", "path_fingerprint", "input_fingerprint"):
                        check(cursor[key] == pathdoc[key], "PATH_CURSOR_BINDING", "/continuation_stack", "Cursor identifies a different path/input")
                    check(cursor["geometry_fingerprint"] == pathdoc["identity"]["geometry_fingerprint"], "PATH_CURSOR_BINDING", "/continuation_stack", "Cursor geometry differs from original path")
                    segs = pathdoc["segments"]
                    idx = cursor["segment_index"]
                    check(idx <= len(segs), "PATH_CURSOR_POSITION", "/continuation_stack", "Cursor segment is out of bounds")
                    all_boundaries = [boundary["event_id"] for segment in segs for boundary in segment["boundaries"]]
                    if idx == len(segs):
                        check(cursor["offset_u"] == 0 and cursor["distance_travelled_u"] == pathdoc["distance_u"],
                              "PATH_CURSOR_POSITION", "/continuation_stack", "Terminal cursor uses one-past-last index, zero offset and the full path distance")
                        check(cursor["movement_spent_u"] == pathdoc["movement_cost_u"], "PATH_CURSOR_COST", "/continuation_stack", "Terminal cursor binds the full actual movement cost")
                        check(cursor["processed_boundary_event_ids"] == all_boundaries,
                              "PATH_BOUNDARY_PROGRESS", "/continuation_stack", "Terminal cursor records all boundaries in original traversal order")
                        check(set(all_boundaries) <= set(frame["processed_event_ids"]), "PATH_BOUNDARY_PROGRESS", "/continuation_stack", "Completed boundaries must also be recorded by the frame")
                    if idx < len(segs):
                        check(cursor["offset_u"] <= segs[idx]["distance_u"], "PATH_CURSOR_POSITION", "/continuation_stack", "Cursor offset exceeds segment")
                        check(cursor["distance_travelled_u"] == sum(s["distance_u"] for s in segs[:idx]) + cursor["offset_u"], "PATH_CURSOR_POSITION", "/continuation_stack", "Cursor distance differs from segment+offset")
                        try:
                            exact = path_prefix_cost(pathdoc, idx, cursor["offset_u"])
                            check(cursor["movement_spent_u"] == exact, "PATH_CURSOR_COST", "/continuation_stack", "Cursor movement cost must equal the exact reached cost spans")
                        except PathCostError as error:
                            check(False, error.code, "/continuation_stack", str(error))
                        before = {b["event_id"] for j, s in enumerate(segs) for b in s["boundaries"] if j < idx or (j == idx and b["offset_u"] < cursor["offset_u"])}
                        reached = before | {b["event_id"] for b in segs[idx]["boundaries"] if b["offset_u"] == cursor["offset_u"]}
                        processed = set(cursor["processed_boundary_event_ids"])
                        check(before <= processed <= reached, "PATH_BOUNDARY_PROGRESS", "/continuation_stack", "Processed boundaries must be exactly from the reached prefix")
                        check(cursor["processed_boundary_event_ids"] == [identity for identity in all_boundaries if identity in processed],
                              "PATH_BOUNDARY_PROGRESS", "/continuation_stack", "Processed boundary events retain original traversal order")
                        check(processed <= set(frame["processed_event_ids"]), "PATH_BOUNDARY_PROGRESS", "/continuation_stack", "Processed boundary IDs must also be recorded by the frame")
        check(not _duplicates(doc["roll_refs"], lambda x: x["roll_ref"]), "DUPLICATE_ROLL", "/roll_refs", "Recorded rolls are referenced once")
        check(not _duplicates(doc["paid_costs"], lambda x: (x["event_id"], x["cost_id"], x["grant_id"])), "DUPLICATE_PAID_COST", "/paid_costs", "The same cost ledger event cannot be paid twice")
    elif kind in ("ReactionResponse", "ReactionResponseReceipt"):
        response = doc if kind == "ReactionResponse" else doc["response"]
        check((response["decision"] == "accept") == (response["option_id"] is not None), "RESPONSE_OPTION", "/option_id", "Accept selects one option; decline selects none")
        if kind == "ReactionResponseReceipt":
            check(doc["response_fingerprint"] == fingerprint(response), "RESPONSE_FINGERPRINT", "/response_fingerprint", "Response receipt must bind complete independent response")
            check(response["decision"] != "decline" or not doc["paid_costs"], "DECLINE_COST", "/paid_costs", "Declining pays nothing")
            check(not _duplicates(doc["paid_costs"], lambda x: (x["event_id"], x["cost_id"], x["grant_id"])) and not _duplicates(doc["paid_costs"], lambda x: x["cost_id"]), "DUPLICATE_RESPONSE_PAID_COST", "/paid_costs", "A response pays each declared cost/ledger event once")
    elif kind == "ReactionWindow":
        opened = doc["status"] == "open"
        check((doc["selected_response"] is None and doc["closed_event_id"] is None) if opened else (doc["selected_response"] is not None and doc["closed_event_id"] is not None), "WINDOW_LIFECYCLE", "/status", "Open and closed window fields contradict each other")
        check(not _duplicates(doc["responders"], lambda x: x["entity_id"]), "DUPLICATE_RESPONDER", "/responders", "Responder IDs must be unique")
        for responder in doc["responders"]:
            check(not _duplicates(responder["options"], lambda x: x["option_id"]), "DUPLICATE_OPTION", "/responders", "Option IDs must be unique per responder")
            for option in responder["options"]:
                check(option["uses_reaction_resource"] == any(c["kind"] == "reaction" for c in option["costs"]), "REACTION_COST", "/responders", "Window existence and reaction-resource consumption are distinct")
                check((option["policy"] == "auto") == (option["auto_policy_rule_id"] is not None), "REACTION_POLICY", "/responders", "Automatic policy needs an explicit rule identity")
        response = doc["selected_response"]
        if response:
            check(response["root_action_id"] == doc["root_action_id"] and response["window_id"] == doc["window_id"], "RESPONSE_WINDOW", "/selected_response", "Response is bound to a different root/window")
            match = next((x for x in doc["responders"] if x["entity_id"] == response["responder_id"]), None)
            check(match is not None, "RESPONSE_RESPONDER", "/selected_response", "Responder is not offered this window")
            if match and response["decision"] == "accept":
                check(response["option_id"] in {x["option_id"] for x in match["options"] if x["policy"] != "off"}, "RESPONSE_OPTION", "/selected_response", "Accepted option was not offered or is off")
    elif kind == "TurnBudget":
        check(not _duplicates(doc["grants"], lambda x: x["grant_id"]), "DUPLICATE_GRANT", "/grants", "Grant identity is unique")
        check(not _duplicates(doc["grants"], lambda x: (x["kind"], x["stacking_key"])), "DUPLICATE_STACKING_SOURCE", "/grants", "Equivalent grant sources cannot stack twice")
        check(not _duplicates(doc["grants"], lambda x: x["resource"]), "DUPLICATE_RESOURCE", "/grants", "Resource namespace/source instance must distinguish pools")
        phase = doc["phase"]
        check((doc["start_hook_event_id"] is None and doc["end_hook_event_id"] is None) if phase == "not_started" else
            (doc["start_hook_event_id"] is not None and (doc["end_hook_event_id"] is not None) == (phase == "ended")), "TURN_HOOK_LIFECYCLE", "/phase", "Personal hook state must match the persisted turn phase")
        grants = {x["grant_id"]: x for x in doc["grants"]}
        for grant in grants.values():
            check(grant["remaining"] <= grant["capacity"], "RESOURCE_BALANCE", "/grants", "Resource balance exceeds capacity")
            check(grant["refresh"]["owner_id"] == doc["actor_id"], "RESOURCE_OWNER", "/grants", "Refresh is owned by the actor's personal lifecycle")
            check(grant["kind"] != "reaction" or grant["refresh"]["on"] == "turn_start", "REACTION_REFRESH", "/grants", "Reaction refresh is personal-turn based")
            check((grant["eligibility"] == "defined_actions") == bool(grant["allowed_action_ids"]), "GRANT_ELIGIBILITY", "/grants", "Only defined-actions eligibility carries a nonempty action list")
        check(not _duplicates(doc["attack_sequences"], lambda x: x["sequence_id"]), "DUPLICATE_ATTACK_SEQUENCE", "/attack_sequences", "Attack sequence IDs are unique")
        for seq in doc["attack_sequences"]:
            check(seq["remaining"] <= seq["capacity"], "ATTACK_BALANCE", "/attack_sequences", "Remaining attacks exceed capacity")
            check(seq["turn_token"] == doc["turn_token"], "ATTACK_TURN_TOKEN", "/attack_sequences", "Attack quota cannot escape its personal turn")
            check(seq["source_action_grant_id"] in grants and grants[seq["source_action_grant_id"]]["kind"] == "action", "ATTACK_SOURCE", "/attack_sequences", "Attack count originates from a main-action grant")
        for limit in doc["limits"]:
            check(limit["remaining"] <= limit["capacity"], "RESOURCE_BALANCE", "/limits", "Limited-use balance exceeds capacity")
    elif kind == "CombatState":
        participants = doc["participants"]
        by_actor = {x["entity_id"]: x for x in participants}
        budgets = {x["actor_id"]: x for x in doc["budgets"]}
        check(len(by_actor) == len(participants) and len(budgets) == len(doc["budgets"]) and set(by_actor) == set(budgets), "PERSONAL_TURN_COUNT", "/budgets", "Every participant has exactly one personal turn budget")
        check(not _duplicates(doc["budgets"], lambda x: x["turn_token"]), "DUPLICATE_TURN_TOKEN", "/budgets", "A token cannot refresh multiple personal turns")
        check(all(b["round"] == doc["round"] for b in doc["budgets"]), "BUDGET_ROUND", "/budgets", "Budgets must belong to this round")
        groups = {g["group_id"]: g for g in doc["shared_groups"]}
        all_members = [e for g in doc["shared_groups"] for e in g["member_ids"]]
        check(len(groups) == len(doc["shared_groups"]) and len(all_members) == len(set(all_members)) and set(all_members) == set(by_actor), "SHARED_GROUP_MEMBERSHIP", "/shared_groups", "Each participant belongs to one shared group")
        order = list(by_actor)
        for group in groups.values():
            members = group["member_ids"]
            if all(x in by_actor for x in members):
                indices = [order.index(x) for x in members]
                check(indices == list(range(min(indices), max(indices)+1)) and len({by_actor[x]["faction_id"] for x in members}) == 1, "SHARED_GROUP_ADJACENCY", "/shared_groups", "Shared groups need adjacent same-faction initiative positions")
        selected = doc["selected_actor_id"]
        check((selected is None) == (doc["selection_authority"] is None), "SELECTION_AUTHORITY", "/selection_authority", "Selection needs its authority")
        if selected is not None:
            check(selected in budgets and budgets[selected]["phase"] == "active", "SELECTED_TURN", "/selected_actor_id", "Selected actor must have an active personal turn")
            check(doc["active_group_id"] in groups and selected in groups[doc["active_group_id"]]["member_ids"], "SELECTED_GROUP", "/active_group_id", "Selection must belong to the active group")
            check(doc["selection_authority"] != "player" or (selected in by_actor and by_actor[selected]["controller"] == "player"), "AUTONOMOUS_SEAT", "/selected_actor_id", "Player selection cannot take over an autonomous seat")
        phase, gate = doc["phase"], doc["round_read_gate"]
        check(_read_gate_valid(gate), "ROUND_READ_GATE", "/round_read_gate", "Read presentation, failure/choice and acknowledgement fields contradict each other")
        check((phase == "awaiting_reaction") == (doc["pending_root_action_id"] is not None), "PENDING_ROOT_PHASE", "/pending_root_action_id", "Exactly the reaction-wait phase owns one pending root")
        if phase == "awaiting_round_read":
            check(gate["status"] == "awaiting" and gate["completed_round"] == doc["round"] and selected is None and doc["active_group_id"] is None and all(x["phase"] == "ended" for x in budgets.values()), "ROUND_READ_GATE", "/round_read_gate", "Read gate is after all personal turns and before the next round")
        elif phase != "ended":
            check(selected is not None, "SELECTED_TURN", "/selected_actor_id", "Active combat requires a current actor")
            check((doc["round"] == 1 and gate["status"] == "not_required") or
                (gate["status"] == "acknowledged" and gate["completed_round"] == doc["round"]-1), "ROUND_READ_GATE", "/round_read_gate", "Starting a later round requires explicit narrative or failed-narrative log-only acknowledgement")
        else:
            check(selected is None and doc["active_group_id"] is None and doc["selection_authority"] is None, "ENDED_COMBAT_SELECTION", "/selected_actor_id", "Ended combat has no current selection")
    elif kind == "ClockState":
        check(sum(x["duration_ms"] for x in doc["slices"]) == doc["elapsed_ms"], "CLOCK_TOTAL", "/elapsed_ms", "Explicit slices must account for elapsed game time")
        check(not _duplicates(doc["slices"], lambda x: x["slice_id"]), "CLOCK_DUPLICATE_SLICE", "/slices", "Clock slices have stable unique IDs")
        rounds = []
        for item in doc["slices"]:
            combat = item["reason"] in ("combat_round", "combat_partial")
            check((item["combat_id"] is not None and item["round"] is not None) == combat and (combat or (item["combat_id"] is None and item["round"] is None)), "CLOCK_SLICE_SCOPE", "/slices", "Only combat slices bind combat and round")
            if combat:
                rounds.append((item["combat_id"], item["round"]))
                check(item["duration_ms"] == 6000 if item["reason"] == "combat_round" else item["duration_ms"] <= 6000, "CLOCK_ROUND_DURATION", "/slices", "Round slice exceeds its single time quantum")
        check(len(rounds) == len(set(rounds)), "CLOCK_DOUBLE_ROUND", "/slices", "Full and residual slices cannot count the same combat round twice")
    elif kind == "EffectLifetime":
        if doc["concentration_owner_id"] is not None:
            check({"concentration_broken", "combat_end"} <= set(doc["end_conditions"]), "CONCENTRATION_END_CHAIN", "/end_conditions", "Concentration declares both end chains")
        if doc["ended"]:
            check(doc["ended"]["reason"] in doc["end_conditions"], "EFFECT_END_REASON", "/ended", "Ended reason must be allowed by the effect")
        check(doc["effect_instance_id"] not in doc["dependent_effect_ids"], "EFFECT_CYCLE", "/dependent_effect_ids", "Effect cannot depend on itself")
    elif kind == "EventTransaction":
        events = doc["events"]
        receipt = doc["receipt_after"]
        check(doc["committed_revision"] == doc["expected_revision"]+1 == receipt["revision"], "TRANSACTION_REVISION", "/committed_revision", "Commit changes exactly one authoritative revision")
        check(doc["state"]["before_fingerprint"] != doc["state"]["after_fingerprint"], "TRANSACTION_NO_CHANGE", "/state", "A mechanical commit binds changed authoritative state")
        check([x["seq"] for x in events] == list(range(events[0]["seq"], events[0]["seq"]+len(events))), "EVENT_SEQUENCE", "/events", "Transaction events must be contiguous and ordered")
        check(not _duplicates(events, lambda x: x["event_id"]), "DUPLICATE_EVENT", "/events", "Event IDs are unique")
        check(receipt["action_id"] == doc["root_action_id"] and receipt["intent"]["scope"] == doc["scope"] and receipt["intent"]["rules"] == doc["rules"], "TRANSACTION_RECEIPT", "/receipt_after", "Receipt binds the same root, scope and rules")
        check(receipt["event_range"]["last_seq"] == events[-1]["seq"] and receipt["event_range"]["first_seq"] <= events[0]["seq"], "TRANSACTION_EVENT_RANGE", "/receipt_after/event_range", "Receipt covers cumulative root history through this batch")
        binding = [x for x in doc["state"]["subobjects"] if x["kind"] == "ActionReceipt" and x["object_id"] == receipt["action_id"]]
        check(len(binding) == 1 and len([b for b in doc["state"]["subobjects"] if b["kind"] == "ActionReceipt"]) == 1 and binding[0]["fingerprint"] == fingerprint(receipt), "TRANSACTION_BINDING", "/state/subobjects", "Same-authority commit must bind exactly its one receipt-after")
        check(not _duplicates(doc["state"]["subobjects"], lambda x: (x["kind"], x["object_id"])), "DUPLICATE_STATE_BINDING", "/state/subobjects", "A subobject has exactly one content binding")
        committed_damage = set()
        for event in events:
            check(all(event[k] == doc[k] for k in ("scope", "rules", "root_action_id", "request_id")), "TRANSACTION_EVENT_IDENTITY", "/events", "Event escaped its transaction identity")
            payload = event["payload"]
            if payload["type"] == "hp_committed":
                committed_damage.add(payload["damage_id"])
            if payload["type"] == "damage_modified":
                check(payload["damage_id"] not in committed_damage, "DAMAGE_AFTER_HP", "/events", "Damage modification must precede HP commit for this damage instance")
        if receipt["status"] == "completed":
            check(events[-1]["payload"]["type"] == "action_completed" and events[-1]["payload"]["outcome"] == receipt["outcome"]["status"] and events[-1]["event_id"] == receipt["outcome"]["final_event_id"], "FINAL_EVENT", "/events", "Completed receipt must bind the final completion event")
    elif kind == "CombatEvent":
        payload = doc["payload"]
        if payload["type"] in ("round_read_opened", "round_read_acknowledged"):
            check(_read_gate_valid(payload["gate"]) and payload["gate"]["status"] == ("awaiting" if payload["type"] == "round_read_opened" else "acknowledged"), "ROUND_READ_GATE", "/payload/gate", "Read event must bind a valid matching read-gate phase")
        if payload["type"] == "roll_recorded":
            result = payload["result"]
            method = result["method"]
            check(payload["method"] == method and payload["result_fingerprint"] == fingerprint(result), "ROLL_RESULT_FINGERPRINT", "/payload", "Recorded method/result must bind its exact immutable engine result")
            expected_producer = "engine.jiaobei" if method == "jiaobei" else "deterministic" if method == "deterministic" else "engine.dice"
            check(payload["producer"] == expected_producer, "ROLL_PRODUCER", "/payload/producer", "Only the existing engine producer supplies this result")
            if method == "d20":
                faces, mode, index = result["faces"], result["selection"], result["kept_index"]
                check((mode == "single") == (len(faces) == 1) and index < len(faces), "D20_SELECTION", "/payload/result", "D20 selection does not match recorded faces")
                if index < len(faces):
                    expected = faces[0] if mode == "single" else max(faces) if mode == "higher" else min(faces)
                    check(faces[index] == expected and result["total"] == expected+result["modifier"], "ROLL_TOTAL", "/payload/result", "Recorded d20 total/kept face is inconsistent")
            elif method == "dice":
                check(all(all(face <= group["sides"] for face in group["faces"]) for group in result["groups"]), "DIE_FACE", "/payload/result", "A recorded die face exceeds its die sides")
                check(result["total"] == sum(sum(g["faces"])+g["modifier"] for g in result["groups"]), "ROLL_TOTAL", "/payload/result", "Recorded dice total is inconsistent")
            elif method == "jiaobei":
                check(result["success"] == (result["code"] != "YIN_CUP"), "JIAOBEI_RESULT", "/payload/result", "Cup outcome differs from the existing engine rule")
                check(payload["phase"] == ("attack_roll" if result["purpose"] == "attack_hit" else "ability_check"), "JIAOBEI_STAGE", "/payload", "Cup purpose differs from its recorded stage")
                scale = {"HOLY_CUP": {"numerator": 1, "denominator": 1}, "LAUGHING_CUP": {"numerator": 1, "denominator": 2}, "YIN_CUP": {"numerator": 0, "denominator": 1}}[result["code"]] if result["purpose"] == "attack_hit" else None
                check(result["damage_scale"] == scale, "JIAOBEI_RESULT", "/payload/result", "Cup damage scaling applies only to attack-hit adjudication")
        if payload["type"] == "hp_committed":
            check(payload["hp_after"] == max(0, payload["hp_before"]-payload["damage"]), "HP_DELTA", "/payload", "HP delta must match committed effective damage")
        if payload["type"] == "healing_committed":
            check(payload["hp_before"] <= payload["hp_after"] <= payload["hp_before"]+payload["healing"], "HEALING_DELTA", "/payload", "Healing delta exceeds its effective amount")


def validate_document(document, *, installed_content=None):
    """Return stable Issues. Shapes + local invariants only; no hidden implicit context."""
    if not _json_domain(document):
        return [Issue("JSON_DOMAIN", "", "Only strict JSON values with integer numbers are accepted")]
    if not isinstance(document, dict) or not isinstance(document.get("kind"), str) or document.get("kind") not in _schema()["$defs"] or "contract_version" not in document:
        return [Issue("SCHEMA_KIND", "", "A supported document kind and contract_version are required")]
    if document["contract_version"] != CONTRACT_VERSION:
        return [Issue("CONTRACT_VERSION_MISMATCH", "/contract_version", "Exact contract version is required")]
    kind = document["kind"]
    schema = {"$defs": _schema()["$defs"], "$ref": f"#/$defs/{kind}"}
    errors = sorted(Draft202012Validator(schema, format_checker=FormatChecker()).iter_errors(document), key=lambda e: str(list(e.absolute_path)))
    if errors:
        return [Issue("SCHEMA", "/"+"/".join(map(str, e.absolute_path)), f"Closed schema constraint failed: {e.validator}") for e in errors]
    expected_pin = None
    active_manifest = None
    manifest_definitions = None
    if installed_content is not None:
        content_issues = require_mechanical_content(installed_content)
        if content_issues:
            return [Issue(i.code, "/installed_content"+i.path, i.message) for i in content_issues]
        active_manifest = installed_content["active"]
        expected_pin = pin_from_content_manifest(active_manifest)
        manifest_definitions = {x["definition_id"]: x for x in active_manifest["definitions"]}
    issues = []
    for node, path in _walk(document):
        if "ruleset_id" in node and "content_fingerprint" in node and node.get("kind") != "ContentManifest":
            node_expected = pin_from_content_manifest(document["base"]) if document.get("kind") == "ContentInstallation" and path.startswith("/approval_event/") else expected_pin
            if require_compatible_pin(node, node_expected):
                issues.append(Issue("RULES_PIN_MISMATCH", path, "Pinned rule content is unsupported or changed"))
        if manifest_definitions is not None and node.get("contract_version") == CONTRACT_VERSION:
            if node.get("kind") == "ActionDefinition":
                entry = manifest_definitions.get(node["definition_id"])
                if entry is None or entry["definition_version"] != node["definition_version"] or entry["content_fingerprint"] != definition_content_fingerprint(node):
                    issues.append(Issue("DEFINITION_CONTENT_MISMATCH", path, "Definition body differs from the installed immutable content manifest"))
                for effect in node["effects"]:
                    installed_effect = next((x for x in active_manifest["effects"] if x["effect_id"] == effect["effect_id"]), None)
                    if effect["resolver_id"] is not None and (installed_effect is None or installed_effect["resolver_id"] != effect["resolver_id"]):
                        issues.append(Issue("EFFECT_CONTENT_MISMATCH", path, "Definition resolver is absent from the immutable effect manifest"))
                extension = active_manifest["extension"]
                if extension and node["definition_id"] in extension["added_definition_ids"] and not {x["effect_id"] for x in node["effects"]} <= set(extension["allowed_effect_ids"]):
                    issues.append(Issue("CONTENT_EXTENSION_WHITELIST", path, "Scoped adjudication may only compose its approved base effect whitelist"))
            if node.get("kind") in ("ActionIntent", "ActionPreview") and node["definition_id"] not in manifest_definitions:
                issues.append(Issue("DEFINITION_CONTENT_MISMATCH", path, "Requested definition is absent from the installed content manifest"))
        if active_manifest and active_manifest["extension"]:
            extension_scope = active_manifest["extension"]["scope"]
            for scope_key in ("scope", "state_scope"):
                if isinstance(node.get(scope_key), dict) and {"game_id", "branch_id", "scene_id"} == node[scope_key].keys() and node[scope_key] != extension_scope:
                    issues.append(Issue("CONTENT_EXTENSION_SCOPE", path+"/"+scope_key, "Installed adjudication cannot cross its approved game/branch/scene scope"))
        if node.get("kind") and node.get("contract_version") == CONTRACT_VERSION:
            _local(node, path, issues)
        if {"audience", "observer", "geometry_fingerprint", "scene_revision"} <= node.keys():
            if (node["audience"] == "observer") != (node["observer"] is not None):
                issues.append(Issue("QUERY_AUDIENCE", path, "Observer identity is required only for observer queries"))
        if {"surface_id", "height_plane", "walkable", "traversal_modes", "floor_blocks"} <= node.keys():
            if node["walkable"] != ("walk" in node["traversal_modes"]):
                issues.append(Issue("SURFACE_TRAVERSAL", path, "walkable must exactly match explicit walk traversal; missing material fields are not inferred"))
        if {"path_id", "path_fingerprint", "segments", "distance_u"} <= node.keys():
            expected = fingerprint({k: v for k, v in node.items() if k != "path_fingerprint"})
            if node["path_fingerprint"] != expected:
                issues.append(Issue("PATH_FINGERPRINT", path, "Immutable path content changed"))
            segs = node["segments"]
            for code, index in path_cost_errors(node):
                issues.append(Issue(code, path+"/segments"+("/"+str(index) if index is not None else ""), "Path cost spans must cover the segment and integrate to its exact total"))
            if node["distance_u"] != sum(x["distance_u"] for x in segs) or node["movement_cost_u"] != sum(x["movement_cost_u"] for x in segs):
                issues.append(Issue("PATH_TOTAL", path, "Path length and cost must separately match their segments"))
            if _duplicates(segs, lambda x: x["segment_id"]) or any(a["end"] != b["start"] for a, b in zip(segs, segs[1:])):
                issues.append(Issue("PATH_SEGMENT_CHAIN", path, "Path segments must be uniquely identified and contiguous"))
            boundaries = [b for s in segs for b in s["boundaries"]]
            if _duplicates(boundaries, lambda x: x["event_id"]) or _duplicates(boundaries, lambda x: x["boundary_id"]):
                issues.append(Issue("PATH_BOUNDARY_ID", path, "Path boundary and event IDs must be stable and unique"))
            for seg in segs:
                if seg["movement_mode"] == "jump" and seg["movement_cost_u"] != 0:
                    issues.append(Issue("JUMP_DISTANCE_COST", path, "Jump retains actual arc distance but its path-based movement cost is zero; fixed action payment is separate"))
                if seg["distance_u"] == 0:
                    same_xyz = all(seg["start"][key] == seg["end"][key] for key in ("x_u", "y_u", "z_u"))
                    identity_changed = any(seg["start"][key] != seg["end"][key] for key in ("surface_id", "layer_id"))
                    if seg["connection_id"] is None or not same_xyz or not identity_changed or seg["movement_cost_u"] != 0:
                        issues.append(Issue("PATH_ZERO_SEGMENT", path, "Only an explicit zero-cost surface/layer seam can be a zero-length segment"))
                if seg["connection_id"] is None and (seg["required_action_ids"] or seg["movement_authorization_ids"]):
                    issues.append(Issue("MOVEMENT_AUTHORIZATION", path, "Action-requiring traversal must name its exact connection"))
                offsets = [b["offset_u"] for b in seg["boundaries"]]
                if offsets != sorted(offsets) or any(x > seg["distance_u"] for x in offsets):
                    issues.append(Issue("PATH_BOUNDARY_ORDER", path, "Boundary offsets must be ordered within their segment"))
            used_authorizations = [identity for segment in segs for identity in segment["movement_authorization_ids"]]
            if len(used_authorizations) != len(set(used_authorizations)):
                issues.append(Issue("MOVEMENT_AUTHORIZATION_REUSE", path, "An authorization may be consumed by at most one connection segment"))
        if {"selected_movement_actions", "remaining_movement_u", "maximum_jump_distance_u"} <= node.keys():
            if any(_duplicates(node["selected_movement_actions"], lambda action: action[key])
                   for key in ("authorization_id", "action_request_id", "action_intent_fingerprint")):
                issues.append(Issue("MOVEMENT_AUTHORIZATION_REUSE", path, "One selected action request/intent authorizes at most one connection use"))
        if {"first_seq", "last_seq"} == node.keys() and node["first_seq"] > node["last_seq"]:
            issues.append(Issue("EVENT_RANGE", path, "Event range is reversed"))
        if {"refunded_amount", "amount", "paid_phase"} <= node.keys() and (node["refunded_amount"] > node["amount"] or node["paid_phase"] == "preflight"):
            issues.append(Issue("PAID_COST", path, "Paid cost cannot be negative net or occur in preflight"))
        if {"cost_id", "debit_phase", "interruption_policy"} <= node.keys() and node["debit_phase"] == "preflight":
            issues.append(Issue("PREFLIGHT_COST", path, "Preflight is always zero-consumption"))
        if {"z_min_u", "z_max_u"} <= node.keys() and node["z_min_u"] > node["z_max_u"]:
            issues.append(Issue("HEIGHT_INTERVAL", path, "Height interval is reversed"))
    return issues


def replay_decision(incoming, recorded, *, installed_content=None):
    """Pure root/response replay classification. No dice, costs or writes are executed."""
    for document in (incoming, recorded):
        if validate_document(document, installed_content=installed_content):
            raise ValueError("Replay inputs must first satisfy their contracts")
    if incoming["kind"] == "ActionIntent" and recorded["kind"] == "ActionReceipt":
        identity = "request_id"
        original = recorded["intent"]
    elif incoming["kind"] == "ReactionResponse" and recorded["kind"] == "ReactionResponseReceipt":
        identity = "response_id"
        original = recorded["response"]
    else:
        raise ValueError("Expected Intent/Receipt or Response/ResponseReceipt pair")
    if incoming[identity] != original[identity]:
        return {"decision": "new_request", "receipt": None}
    if fingerprint(incoming) != fingerprint(original):
        return {"decision": "conflict", "receipt": None}
    return {"decision": "same_"+recorded["status"], "receipt": copy.deepcopy(recorded)}


def validate_shared_selection(before, after, *, installed_content=None):
    """Check a selection-only transition; it cannot refresh a hook, token or balance."""
    issues = validate_document(before, installed_content=installed_content)+validate_document(after, installed_content=installed_content)
    if issues:
        return issues
    if before["kind"] != "CombatState" or after["kind"] != "CombatState":
        return [Issue("SELECTION_STATE_REQUIRED", "", "Selection transition requires two CombatState snapshots")]
    ignored = {"selected_actor_id", "selection_authority"}
    if {k: v for k, v in before.items() if k not in ignored} != {k: v for k, v in after.items() if k not in ignored}:
        issues.append(Issue("SELECTION_MUTATED_MECHANICS", "", "Shared selection changes only actor/control selection, never personal mechanics"))
    if before["phase"] != "active_turn" or after["phase"] != "active_turn":
        issues.append(Issue("SELECTION_PHASE", "/phase", "Pending response/read gates cannot be bypassed by shared selection"))
    return issues


def validate_bundle(documents, *, installed_content=None, cost_contexts=None):
    """Validate one coherent snapshot plus optional queries/transactions.

    Include the scene for observer checks and the definitions for intent/availability
    checks. Include the pending receipt/windows for an awaiting-reaction CombatState.
    Omitted context is reported instead of silently weakening the requested bundle check.
    Multiple historical states belong in different bundles, not one mixed snapshot.
    Dynamic quotes need cost_contexts explicitly projected by the trusted caller.
    BudgetContext documents inside an untrusted bundle never grant this authority.
    """
    if not isinstance(documents, list):
        return [Issue("BUNDLE_TYPE", "", "Bundle must be an array of documents")]
    issues = []
    for index, document in enumerate(documents):
        issues.extend(Issue(i.code, f"/{index}"+i.path, i.message) for i in validate_document(document, installed_content=installed_content))
    if issues:
        return issues
    if cost_contexts is not None and not isinstance(cost_contexts, list):
        return [Issue("COST_CONTEXT_REQUIRED", "/cost_contexts", "Explicit trusted cost_contexts must be an array of BudgetContext DTOs")]
    trusted_contexts = {}
    for index, context in enumerate(cost_contexts or []):
        if not isinstance(context, dict) or context.get("kind") != "BudgetContext":
            issues.append(Issue("COST_CONTEXT_REQUIRED", f"/cost_contexts/{index}", "Closed trusted BudgetContext required"))
        else:
            context_issues = validate_document(context, installed_content=installed_content)
            issues.extend(Issue(issue.code, f"/cost_contexts/{index}"+issue.path, issue.message) for issue in context_issues)
            if not context_issues:
                trusted_contexts[fingerprint(context)] = context
    if issues:
        return issues

    def check(condition, code, path, message):
        if not condition:
            issues.append(Issue(code, path, message))

    contexts = []
    for index, document in enumerate(documents):
        contexts.extend((node, f"/{index}"+at) for node, at in _walk(document) if node.get("kind") in _schema()["$defs"] and node.get("contract_version") == CONTRACT_VERSION)
    views = [node for node, _ in contexts]
    scenes = {canonical_json(d["scope"]): d for d in views if d["kind"] == "SceneState"}
    definitions = {d["definition_id"]: d for d in views if d["kind"] == "ActionDefinition"}
    receipts = {d["action_id"]: d for d in views if d["kind"] == "ActionReceipt"}
    windows = {d["window_id"]: d for d in views if d["kind"] == "ReactionWindow"}
    lifetimes = {d["effect_instance_id"]: d for d in views if d["kind"] == "EffectLifetime"}
    combats = {}
    for combat in (d for d in views if d["kind"] == "CombatState"):
        key = canonical_json(combat["scope"])
        check(key not in combats or combats[key] == combat, "MULTIPLE_COMBATS", "/", "One scene snapshot has one authoritative combat state")
        combats[key] = combat
    for receipt in receipts.values():
        if receipt["status"] == "pending":
            key = canonical_json(receipt["intent"]["scope"])
            combat = combats.get(key)
            check(combat is not None, "PENDING_COMBAT_CONTEXT_REQUIRED", "/receipts", "Pending continuation cannot be validated without its current CombatState")
            if combat:
                check(combat["pending_root_action_id"] == receipt["action_id"] and combat["phase"] == "awaiting_reaction", "ORPHAN_PENDING_ROOT", "/receipts", "Every pending receipt must be the combat's single owned root")
            roots = {r["action_id"] for r in receipts.values() if r["status"] == "pending" and r["intent"]["scope"] == receipt["intent"]["scope"]}
            check(len(roots) == 1, "MULTIPLE_PENDING_ROOTS", "/receipts", "A combat scope cannot own a second pending root")
        aliases = {r["action_id"] for r in receipts.values() if r["intent"]["scope"] == receipt["intent"]["scope"] and r["intent"]["request_id"] == receipt["intent"]["request_id"]}
        check(len(aliases) == 1, "REQUEST_ROOT_CONFLICT", "/receipts", "One original request identity cannot create multiple root actions")
    for kind_name, identity in (("SceneState", "scope"), ("ActionDefinition", "definition_id"), ("ActionReceipt", "action_id"), ("ReactionWindow", "window_id"), ("EffectLifetime", "effect_instance_id"), ("BudgetQuote", "quote_id"), ("BudgetContext", "context_id")):
        seen = {}
        for d in views:
            if d["kind"] == kind_name:
                key = canonical_json(d[identity])
                check(key not in seen or seen[key] == d, "BUNDLE_ID_CONFLICT", "/", "One snapshot cannot contain conflicting documents with the same identity")
                seen[key] = d
    all_nodes = [node for d in documents for node, _ in _walk(d)]
    event_map = {}
    for node in all_nodes:
        if node.get("kind") == "CombatEvent":
            event_id = node["event_id"]
            check(event_id not in event_map or event_map[event_id] == node, "EVENT_ID_CONFLICT", "/events", "Stable event ID has conflicting content")
            event_map[event_id] = node
    query_map = {d["query_id"]: d for d in views if d["kind"] == "SceneQuery"}
    intent_map = {fingerprint(n): n for n in all_nodes if n.get("kind") == "ActionIntent"}
    option_intents = {}
    for window in windows.values():
        for responder in window["responders"]:
            for option in responder["options"]:
                if option["action_intent"] is not None:
                    option_intents[fingerprint(option["action_intent"])] = (window, responder, option)
    for quote, at in ((node, at) for node, at in contexts if node["kind"] == "BudgetQuote"):
        definition = definitions.get(quote["definition_id"])
        original = intent_map.get(quote["intent_fingerprint"])
        context = trusted_contexts.get(quote["context_fingerprint"])
        check(definition is not None and original is not None, "COST_QUOTE_INPUT_REQUIRED", at, "Quote needs its exact original intent and pinned definition")
        check(context is not None, "COST_CONTEXT_REQUIRED", at, "Hash coherence is not cost verification: explicit authoritative input projection is required")
        if context is not None and definition is not None and original is not None:
            from .costs import validate_budget_quote
            issues.extend(Issue(issue.code, at+issue.path, issue.message) for issue in
                          validate_budget_quote(quote, definition, original, context, installed_content=installed_content))
    for document, path in contexts:
        kind = document["kind"]
        if kind == "ActionIntent":
            definition = definitions.get(document["definition_id"])
            check(definition is not None, "DEFINITION_REQUIRED", path, "Bundle must include the referenced definition")
            if definition:
                check(definition["rules"] == document["rules"] and definition["definition_version"] == document["definition_version"], "DEFINITION_PIN", path, "Intent and definition pins differ")
                target = document["target"]
                check(target["type"] == definition["target"]["selection"], "TARGET_SELECTION", path+"/target", "Selection shape does not match the definition")
                if target["type"] == "entities":
                    check(definition["target"]["min_targets"] <= len(target["entity_ids"]) <= definition["target"]["max_targets"], "TARGET_COUNT", path+"/target", "Selected target count is outside the definition")
                if target["type"] == "area":
                    check(target["area"]["shape"] in definition["target"]["area_shapes"], "TARGET_SHAPE", path+"/target", "Area shape is not allowed by the definition")
                check(not (document["choices"]["item_instance_id"] and document["choices"]["spell_slot"]) or "allow_item_and_slot" in definition["tags"], "ITEM_SLOT_DOUBLE_COST", path+"/choices", "Scroll/item use must not silently double-charge an ordinary spell slot")
            for combat in (d for d in views if d["kind"] == "CombatState" and d["scope"] == document["scope"]):
                if combat["pending_root_action_id"] is not None:
                    existing = receipts.get(combat["pending_root_action_id"])
                    offered = option_intents.get(fingerprint(document))
                    offered_here = bool(offered and offered[0]["root_action_id"] == combat["pending_root_action_id"]
                        and offered[1]["entity_id"] == document["actor_id"] and document["scope"] == combat["scope"]
                        and definition and "reaction" in definition["timing"])
                    check(existing is not None and (document == existing["intent"] or offered_here), "PENDING_ROOT", path, "Only the original root or an explicitly quoted offered reaction may be queried while pending")
                    if existing and document == existing["intent"]:
                        actor_budget = next((b for b in combat["budgets"] if b["actor_id"] == document["actor_id"]), None)
                        check(actor_budget is not None and document["turn_token"] == actor_budget["turn_token"], "PENDING_TURN_TOKEN", path+"/turn_token", "Pending root actor/token must bind its personal persisted budget")
                if combat["phase"] == "awaiting_round_read":
                    check(False, "ROUND_READ_REQUIRED", path, "Mechanical actions cannot start before completed-round narrative acknowledgement")
        if kind in ("SceneQuery", "SceneQueryResult", "ActionPreview"):
            identity = document["identity"]
            scene = scenes.get(canonical_json(identity["scope"]))
            check(scene is not None, "SCENE_CONTEXT_REQUIRED", path+"/identity", "Bundle needs the matching scene for knowledge validation")
            known = None
            if scene:
                observer = identity["observer"]
                if observer:
                    known = next((k for k in scene["knowledge"] if k["observer_id"] == observer["observer_id"]), None)
                    check(known is not None, "OBSERVER_UNKNOWN", path+"/identity", "Observer has no knowledge snapshot")
                if identity["audience"] == "authority" or known:
                    expected = query_identity(scene, observer["observer_id"] if observer else None)
                    check(identity == expected, "QUERY_IDENTITY_STALE", path+"/identity", "Query does not match the pinned scene and observer projection")
            if known:
                known_entities = {x["entity_id"] for x in known["entity_observations"]}
                currently_visible = {x["entity_id"] for x in known["entity_observations"] if x["visibility"] == "current"}
                known_all = known_entities | {known["observer_id"]}
                known_objects = {x["object_id"] for x in known["object_observations"]} | {x["door_id"] for x in known["door_observations"]} | {x["light_id"] for x in known["light_observations"]}
                for field, key in (("object_observations", "object_id"), ("door_observations", "door_id"), ("region_observations", "region_id"), ("light_observations", "light_id")):
                    known_all |= {x[key] for x in known[field]}
                known_all |= {x["surface_id"] for x in known["geometry_snapshot"]["surfaces"]}
                known_all |= {x["obstacle_id"] for x in known["geometry_snapshot"]["obstacles"]}
                for node, at in _walk(document):
                    for key in ("actor_id", "target_id", "known_subject_id", "subject_id"):
                        if key in node and node[key] is not None:
                            check(node[key] in known_all, "HIDDEN_REFERENCE", path+at+"/"+key, "Observer output/query references an unknown object")
                    for key in ("legal_target_ids", "covered_entity_ids", "candidate_entity_ids", "detected_entity_ids"):
                        if key in node:
                            check(set(node[key]) <= known_entities, "HIDDEN_REFERENCE", path+at+"/"+key, "Observer entity list references an unknown entity")
                    if "legal_object_ids" in node:
                        check(set(node["legal_object_ids"]) <= known_objects, "HIDDEN_REFERENCE", path+at+"/legal_object_ids", "Observer object list references an unknown object")
                    if "surface_id" in node and node["surface_id"] is not None:
                        check(node["surface_id"] in {x["surface_id"] for x in known["geometry_snapshot"]["surfaces"]}, "HIDDEN_REFERENCE", path+at, "Observer position references an unknown surface")
                if kind == "SceneQueryResult" and document["result"]["type"] == "visibility":
                    original = query_map.get(document["query_id"])
                    if original and document["result"]["visibility"] == "visible":
                        check(original["input"]["target_id"] in currently_visible, "REMEMBERED_AS_CURRENT", path+"/result", "Remembered observation cannot be reported as currently visible")
            if kind == "SceneQueryResult":
                original = query_map.get(document["query_id"])
                check(original is not None, "QUERY_REQUIRED", path, "Query result must include its original query in the bundle")
                if original:
                    check(original["identity"] == identity and fingerprint(original["input"]) == document["input_fingerprint"] and original["input"]["type"] == document["result"]["type"], "QUERY_RESULT_BINDING", path, "Query result identifies a different input/projection/type")
                    if original["input"]["type"] == "visibility" and original["input"]["perception_context"] is None:
                        check(document["result"]["visibility"] == "unknown", "PERCEPTION_REQUIRED", path+"/result", "Missing perception context cannot establish visibility")
                    if document["result"]["type"] == "navigation":
                        result, request = document["result"], original["input"]
                        nav = result["path"]
                        check((result["status"] == "route") == (nav is not None), "NAVIGATION_RESULT", path+"/result", "Only a successful route contains a path")
                        if nav:
                            check(nav["identity"] == identity and nav["input_fingerprint"] == document["input_fingerprint"], "PATH_QUERY_BINDING", path+"/result/path", "Path must bind its exact query")
                            profile = request["movement_profile"]
                            check(nav["movement_cost_u"] <= profile["remaining_movement_u"], "NAVIGATION_BUDGET", path+"/result/path", "Successful route exceeds the explicitly provided movement budget")
                            check(not result["required_action_ids"], "NAVIGATION_EXTRA_ACTION", path+"/result", "Successful navigation cannot silently spend another action")
                            if nav["segments"]:
                                check(nav["segments"][0]["start"] == request["start"] and nav["segments"][-1]["end"] == request["destination"], "PATH_ENDPOINTS", path+"/result/path", "Route endpoints differ from requested endpoints")
                            else:
                                check(request["start"] == request["destination"], "PATH_EMPTY", path+"/result/path", "Only same-point navigation is an empty zero-cost path")
                            for segment in nav["segments"]:
                                check(segment["movement_mode"] in request["allowed_movement_modes"] and set(segment["required_capabilities"]) <= set(profile["capability_ids"]), "NAVIGATION_CAPABILITY", path+"/result/path", "Route uses an unavailable capability/mode")
                                if segment["movement_mode"] == "jump":
                                    check(segment["distance_u"] <= profile["maximum_jump_distance_u"] and segment["end"]["z_u"]-segment["start"]["z_u"] <= profile["maximum_jump_rise_u"], "NAVIGATION_JUMP_LIMIT", path+"/result/path", "Jump exceeds the provided capability envelope")
                            connections = {connection["connection_id"]: connection for connection in
                                (known["geometry_snapshot"]["connections"] if known else scene["geometry"]["connections"]) } if scene else {}
                            selected = {action["authorization_id"]: action for action in profile["selected_movement_actions"]}
                            for segment in nav["segments"]:
                                connection = connections.get(segment["connection_id"])
                                if segment["connection_id"] is not None:
                                    check(connection is not None, "PATH_CONNECTION_REQUIRED", path+"/result/path", "Path names a connection absent from this projection")
                                if connection:
                                    forward = segment["start"] == connection["from_position"] and segment["end"] == connection["to_position"]
                                    backward = connection["bidirectional"] and segment["end"] == connection["from_position"] and segment["start"] == connection["to_position"]
                                    check((forward or backward) and segment["movement_mode"] == connection["movement_mode"]
                                        and segment["required_action_ids"] == connection["required_action_ids"]
                                        and segment["required_capabilities"] == connection["required_capabilities"],
                                        "PATH_CONNECTION_BINDING", path+"/result/path", "Connection endpoints/mode/requirements must match their exact declared traversal")
                                auths = [selected.get(identity) for identity in segment["movement_authorization_ids"]]
                                check(all(auths) and len(auths) == len(segment["required_action_ids"])
                                    and {authorization["definition_id"] for authorization in auths if authorization} == set(segment["required_action_ids"])
                                    and all(authorization["connection_id"] == segment["connection_id"] for authorization in auths if authorization),
                                    "MOVEMENT_AUTHORIZATION", path+"/result/path", "Every required connection action needs a selected one-use authorization")
            if kind == "ActionPreview":
                original = intent_map.get(document["intent_fingerprint"])
                check(original is not None, "INTENT_REQUIRED", path, "Preview bundle must contain the original intent")
                definition = definitions.get(document["definition_id"])
                check(definition is not None, "DEFINITION_REQUIRED", path, "Preview bundle must contain its definition")
                if original:
                    check(original["definition_id"] == document["definition_id"] and original["expected_revision"] == document["based_on_revision"] and original["scene_revision"] == identity["scene_revision"] and original["scope"] == identity["scope"] and original["rules"] == identity["rules"], "PREVIEW_INTENT_BINDING", path, "Preview identifies a different intent/revision/scope")
                    target = original["target"]
                    if known and target["type"] == "entities":
                        check(set(target["entity_ids"]) <= known_entities, "HIDDEN_INTENT_TARGET", path+"/intent_fingerprint", "Original selected entities must belong to this observer's knowledge")
                        check(not document["legal"] or set(target["entity_ids"]) <= set(document["legal_target_ids"]), "PREVIEW_SELECTED_TARGET", path+"/legal_target_ids", "A legal preview must include the original selected targets among its legal candidates")
                    elif known and target["type"] == "object":
                        check(target["object_id"] in known_objects, "HIDDEN_INTENT_TARGET", path+"/intent_fingerprint", "Original selected object must belong to this observer's knowledge")
                        check(not document["legal"] or target["object_id"] in document["legal_object_ids"], "PREVIEW_SELECTED_TARGET", path+"/legal_object_ids", "A legal preview must include its selected object candidate")
                    elif known and target["type"] in ("point", "area", "path"):
                        known_surfaces = {x["surface_id"] for x in known["geometry_snapshot"]["surfaces"]}
                        for node, at in _walk(target):
                            if "surface_id" in node and node["surface_id"] is not None:
                                check(node["surface_id"] in known_surfaces, "HIDDEN_REFERENCE", path+"/selected_target"+at, "Blind world-point selection may not name an unknown surface")
                        if target["type"] == "path" and document["path"] and document["path"]["segments"]:
                            check(document["path"]["segments"][-1]["end"] == target["destination"], "PREVIEW_SELECTED_TARGET", path+"/path", "Preview route must end at the originally chosen destination")
                        if target["type"] == "area" and document["area"] is not None:
                            check(document["area"] == target["area"], "PREVIEW_SELECTED_TARGET", path+"/area", "Preview area must be the originally selected area")
                if definition and document["legal"]:
                    check(definition["status"]["entry"] == "available", "MISSING_RESOLVER", path, "Unavailable definitions cannot produce a legal preview")
                    quote = document["budget_quote"]
                    check(not definition["cost_templates"] or quote is not None, "COST_QUOTE_REQUIRED", path+"/budget_quote", "Templated costs require a recomputed quote before legality")
                    if quote is None:
                        check(document["costs"] == definition["costs"], "PREVIEW_DEFINITION", path, "Static costs cannot change in preview")
                    else:
                        from .costs import bound_costs
                        check(quote["intent_fingerprint"] == document["intent_fingerprint"] and quote["definition_id"] == document["definition_id"]
                            and quote["based_on_revision"] == document["based_on_revision"] and quote["scene_identity"] == identity
                            and quote["path_fingerprint"] == (document["path"]["path_fingerprint"] if document["path"] else None),
                            "PREVIEW_QUOTE_BINDING", path+"/budget_quote", "Preview quote belongs to a different intent, projection or actual path")
                        check(document["costs"] == bound_costs(quote), "PREVIEW_COST_BINDING", path+"/costs", "Legal preview must display the real resolved costs")
                        context = trusted_contexts.get(quote["context_fingerprint"])
                        combat = combats.get(canonical_json(identity["scope"]))
                        if context is not None and combat:
                            current = next((budget for budget in combat["budgets"] if budget["actor_id"] == quote["actor_id"]), None)
                            check(current == context["budget"], "COST_CONTEXT_STALE", path, "Live preview projection must equal the current personal budget")
                    check(document["check_methods"] == definition["checks"], "PREVIEW_DEFINITION", path, "Preview changed the pinned check methods")
        if kind == "CombatState":
            pending = document["pending_root_action_id"]
            if pending:
                receipt = receipts.get(pending)
                check(receipt is not None and receipt["status"] == "pending", "PENDING_RECEIPT_REQUIRED", path, "Pending root requires its pending receipt")
                if receipt:
                    check(receipt["intent"]["scope"] == document["scope"] and receipt["intent"]["rules"] == document["rules"], "PENDING_SCOPE", path, "Pending receipt belongs to a different scope/rules")
                    for window_id in receipt["pending_window_ids"]:
                        window = windows.get(window_id)
                        check(window is not None and window["status"] == "open" and window["root_action_id"] == pending, "PENDING_WINDOW_REQUIRED", path, "Pending root needs each open owned window")
                    frames = {f["frame_id"] for f in receipt["continuation_stack"]}
                    for window in windows.values():
                        if window["root_action_id"] == pending and window["status"] == "open":
                            check(window["window_id"] in receipt["pending_window_ids"] and window["continuation_frame_id"] in frames, "WINDOW_CONTINUATION", path, "Open window has no pending frame/receipt ownership")
            else:
                check(not any(r["status"] == "pending" and r["intent"]["scope"] == document["scope"] for r in receipts.values()), "ORPHAN_PENDING_ROOT", path, "A pending receipt cannot exist outside combat continuation ownership")
            if document["phase"] == "ended":
                for effect in lifetimes.values():
                    if effect["concentration_owner_id"] is not None and effect["state_scope"] == document["scope"]:
                        check(effect["ended"] is not None, "COMBAT_END_CONCENTRATION", path, "Ended combat cannot retain active concentration")
        if kind == "ReactionWindow":
            owner = receipts.get(document["root_action_id"])
            check(owner is not None, "WINDOW_ROOT_REQUIRED", path, "Window must bind an existing root receipt")
            trigger = event_map.get(document["trigger"]["event_id"])
            check(trigger is not None, "WINDOW_TRIGGER_REQUIRED", path+"/trigger", "Window trigger must be an immutable committed event")
            if owner and trigger:
                p = trigger["payload"]
                check(trigger["root_action_id"] == owner["action_id"] and trigger["scope"] == owner["intent"]["scope"] and trigger["rules"] == owner["intent"]["rules"] and trigger["seq"] == document["opened_seq"] and p["type"] == "reaction_opened" and p["window_id"] == document["window_id"] and p["phase"] == document["trigger"]["phase"], "WINDOW_TRIGGER_BINDING", path+"/trigger", "Window identity/phase/sequence must bind its owned opening event")
            if owner and document["status"] == "open":
                check(owner["status"] == "pending" and document["window_id"] in owner["pending_window_ids"] and document["continuation_frame_id"] in {f["frame_id"] for f in owner["continuation_stack"]}, "WINDOW_CONTINUATION", path, "Open window must belong to its pending continuation stack")
                frame = next((f for f in owner["continuation_stack"] if f["frame_id"] == document["continuation_frame_id"]), None)
                check(frame is not None and frame["trigger_event_id"] == document["trigger"]["event_id"] and frame["phase"] == document["trigger"]["phase"], "WINDOW_CONTINUATION", path, "Open window and continuation frame must pause at the same trigger/stage")
            if owner and document["closed_event_id"] is not None:
                close = event_map.get(document["closed_event_id"])
                response = document["selected_response"]
                close_payload = close["payload"] if close else {}
                check(close is not None and response is not None
                    and close["scope"] == owner["intent"]["scope"]
                    and close["rules"] == owner["intent"]["rules"]
                    and close["root_action_id"] == owner["action_id"]
                    and close["request_id"] == response["response_id"] != owner["intent"]["request_id"]
                    and owner["event_range"]["first_seq"] <= document["opened_seq"] < close["seq"] <= owner["event_range"]["last_seq"]
                    and close_payload.get("type") == "reaction_responded"
                    and close_payload.get("window_id") == document["window_id"]
                    and close_payload.get("response_id") == response["response_id"]
                    and close_payload.get("decision") == response["decision"],
                    "WINDOW_CLOSE_BINDING", path+"/closed_event_id",
                    "Closed window must bind its actual independently identified response event after opening")
                if close:
                    frame_indices = {f["frame_id"]: i for i, f in enumerate(owner["continuation_stack"])}
                    parent_index = frame_indices.get(document["continuation_frame_id"])
                    if parent_index is not None:
                        for child_window in windows.values():
                            child_index = frame_indices.get(child_window["continuation_frame_id"])
                            if child_window["root_action_id"] == owner["action_id"] and child_window["status"] == "open" and child_index is not None and child_index > parent_index:
                                check(close["seq"] < child_window["opened_seq"], "WINDOW_CLOSE_ORDER", path+"/closed_event_id", "Parent response is recorded before its open descendant window")
            for responder in document["responders"]:
                for option in responder["options"]:
                    definition = definitions.get(option["definition_id"])
                    check(definition is not None, "DEFINITION_REQUIRED", path+"/responders", "Offered ability requires its pinned definition")
                    if definition:
                        quote, option_intent = option["budget_quote"], option["action_intent"]
                        check((quote is None) == (option_intent is None), "REACTION_QUOTE_BINDING", path+"/responders", "Quoted reaction option carries its original complete selected intent")
                        check(not definition["cost_templates"] or quote is not None, "COST_QUOTE_REQUIRED", path+"/responders", "Templated reaction costs need a recomputed exact option quote")
                        if quote is None:
                            check(option["costs"] == definition["costs"], "REACTION_DEFINITION_COST", path+"/responders", "Window may not change the static ability costs")
                        elif option_intent is not None:
                            from .costs import bound_costs
                            check(quote["intent_fingerprint"] == fingerprint(option_intent)
                                and quote["definition_id"] == option["definition_id"] == option_intent["definition_id"]
                                and option_intent["actor_id"] == responder["entity_id"]
                                and owner is not None and option_intent["scope"] == owner["intent"]["scope"]
                                and option_intent["rules"] == owner["intent"]["rules"]
                                and "reaction" in definition["timing"] and option["costs"] == bound_costs(quote),
                                "REACTION_QUOTE_BINDING", path+"/responders", "Offered reaction binds the responder, exact intent and its real computed costs")
                            if document["status"] == "open" and owner:
                                check(quote["based_on_revision"] == owner["revision"], "COST_CONTEXT_STALE", path+"/responders", "An open reaction quote uses the current pending revision")
                                context = trusted_contexts.get(quote["context_fingerprint"])
                                combat = combats.get(canonical_json(owner["intent"]["scope"]))
                                if context is not None and combat:
                                    current = next((budget for budget in combat["budgets"] if budget["actor_id"] == responder["entity_id"]), None)
                                    check(current == context["budget"], "COST_CONTEXT_STALE", path+"/responders", "An open reaction quote uses the current responder budget")
                        check(option["policy"] == "off" or definition["status"]["entry"] == "available", "MISSING_RESOLVER", path+"/responders", "Unimplemented ability cannot be offered as executable")
        if kind == "ReactionResponse":
            owner = receipts.get(document["root_action_id"])
            window = windows.get(document["window_id"])
            check(owner is not None and window is not None and window["root_action_id"] == document["root_action_id"], "RESPONSE_WINDOW", path, "Incoming response must bind an existing owned root/window")
            if owner and window:
                responder = next((r for r in window["responders"] if r["entity_id"] == document["responder_id"]), None)
                check(responder is not None, "RESPONSE_RESPONDER", path, "Incoming responder was not offered this window")
                if document["decision"] == "accept" and responder:
                    check(document["option_id"] in {o["option_id"] for o in responder["options"] if o["policy"] != "off"}, "RESPONSE_OPTION", path, "Incoming option was not offered or is off")
                if window["status"] == "open":
                    check(owner["status"] == "pending" and document["expected_revision"] == owner["revision"], "RESPONSE_REVISION", path, "Incoming response must target the current pending revision")
                else:
                    check(window["selected_response"] == document, "RESPONSE_WINDOW", path, "A closed window only recognizes its recorded response")
        if kind == "ReactionResponseReceipt":
            response = document["response"]
            response_owner = receipts.get(response["root_action_id"])
            window = windows.get(response["window_id"])
            check(window is not None and window["root_action_id"] == response["root_action_id"], "RESPONSE_WINDOW", path, "Response receipt needs its owned window")
            if window:
                check(window["status"] == "closed" and window["selected_response"] == response, "RESPONSE_WINDOW", path, "Committed response requires its matching closed window")
                if response["decision"] == "accept":
                    responder = next((r for r in window["responders"] if r["entity_id"] == response["responder_id"]), None)
                    option = next((o for o in responder["options"] if o["option_id"] == response["option_id"]), None) if responder else None
                    if option:
                        check({c["cost_id"]: c["amount"] for c in document["paid_costs"]} == {c["cost_id"]: c["amount"] for c in option["costs"]}, "RESPONSE_COST_BINDING", path+"/paid_costs", "Committed response pays each declared cost once")
                        if option["budget_quote"] is not None:
                            quoted = {binding["cost_id"]: binding for binding in option["budget_quote"]["bindings"] if binding["amount"]}
                            check(all(cost["cost_id"] in quoted and cost["grant_id"] == quoted[cost["cost_id"]]["grant_id"]
                                and cost["paid_phase"] == quoted[cost["cost_id"]]["debit_phase"] for cost in document["paid_costs"]),
                                "RESPONSE_COST_BINDING", path+"/paid_costs", "Response pays its quoted exact source and phase, not an equal amount from another grant")
                            check(all(not cost["refunded_amount"] or quoted[cost["cost_id"]]["interruption_policy"] == "refund_if_unapplied"
                                for cost in document["paid_costs"] if cost["cost_id"] in quoted),
                                "COST_REFUND_POLICY", path+"/paid_costs", "A response refund must be explicitly permitted by its quote")
            for paid in document["paid_costs"]:
                event = event_map.get(paid["event_id"])
                check(event is not None and response_owner is not None and event["scope"] == response_owner["intent"]["scope"] and event["rules"] == response_owner["intent"]["rules"] and event["root_action_id"] == response["root_action_id"] and event["request_id"] == response["response_id"] and event["payload"]["type"] == "cost_paid" and all(event["payload"][k] == paid[k] for k in ("cost_id", "grant_id", "amount")), "RESPONSE_COST_BINDING", path+"/paid_costs", "Response paid costs bind independent-response ledger events in the same scope/rules")
        if kind == "ActionReceipt":
            definition = definitions.get(document["intent"]["definition_id"])
            check(definition is not None, "DEFINITION_REQUIRED", path, "Receipt needs the pinned original definition")
            if definition:
                quote = document["budget_quote"]
                check(not definition["cost_templates"] or quote is not None, "COST_QUOTE_REQUIRED", path+"/budget_quote", "Executed templated action preserves its original quote")
                if quote is not None:
                    check(quote["intent_fingerprint"] == document["request_fingerprint"]
                        and quote["definition_id"] == definition["definition_id"]
                        and quote["path_fingerprint"] == (document["path_snapshot"]["path_fingerprint"] if document["path_snapshot"] else None),
                        "RECEIPT_QUOTE_BINDING", path+"/budget_quote", "Receipt preserves its own original intent/path quote")
                    no_op_move = document["path_snapshot"] is not None and not document["path_snapshot"]["segments"]
                    check(not (no_op_move and quote["bindings"] and not any(binding["amount"] for binding in quote["bindings"])),
                        "ZERO_MOVEMENT_RECEIPT", path, "Ordinary same-Position zero movement has no payment or mechanical receipt; a zero seam still changes position identity")
                # A quote resolves costs; omitting it for a fixed definition never waives payment rules.
                declarations = quote["bindings"] if quote is not None else definition["costs"]
                binding_map = {binding["cost_id"]: binding for binding in declarations}
                sums = {}
                executed = {(phase["phase"], phase["event_id"]) for phase in document["executed_phases"]}
                root_phases = {phase["phase"] for phase in document["executed_phases"]
                    if phase["event_id"] in event_map and event_map[phase["event_id"]]["request_id"] == document["intent"]["request_id"]}
                for paid_cost in document["paid_costs"]:
                    event = event_map.get(paid_cost["event_id"])
                    if event is None or event["request_id"] != document["intent"]["request_id"]:
                        continue  # Independent child/reaction payments never fill the root's costs.
                    binding = binding_map.get(paid_cost["cost_id"])
                    check(binding is not None and (quote is None or paid_cost["grant_id"] == binding["grant_id"])
                        and paid_cost["paid_phase"] == binding["debit_phase"]
                        and (paid_cost["paid_phase"], paid_cost["event_id"]) in executed,
                        "RECEIPT_COST_BINDING", path+"/paid_costs", "Root payment must bind its declared debit stage and fact, plus the exact source when quoted")
                    sums[paid_cost["cost_id"]] = sums.get(paid_cost["cost_id"], 0)+paid_cost["amount"]
                    check(not paid_cost["refunded_amount"] or (binding is not None and binding["interruption_policy"] == "refund_if_unapplied"),
                        "COST_REFUND_POLICY", path+"/paid_costs", "Retain-paid costs cannot be refunded by an interruption or a renamed event")
                check(all(identity in binding_map and amount <= binding_map[identity]["amount"] for identity, amount in sums.items()),
                    "RECEIPT_COST_BINDING", path+"/paid_costs", "Executed cost cannot exceed the original declaration or resolved quote")
                succeeded = document["status"] == "completed" and document["outcome"]["status"] == "succeeded"
                for identity, binding in binding_map.items():
                    full_due = succeeded or binding["debit_phase"] == "cost_commit" or (
                        binding["debit_phase"] in root_phases and binding["debit_phase"] != "movement_boundary")
                    if full_due:
                        check(sums.get(identity, 0) == binding["amount"], "RECEIPT_COST_INCOMPLETE", path+"/paid_costs",
                            "Fixed and quoted costs both require full initial cost_commit, full successful gross payment and reached non-movement stages")
                commit_sequences = [event_map[paid["event_id"]]["seq"] for paid in document["paid_costs"]
                    if paid["paid_phase"] == "cost_commit" and paid["event_id"] in event_map
                    and event_map[paid["event_id"]]["request_id"] == document["intent"]["request_id"]]
                later_sequences = [event_map[phase["event_id"]]["seq"] for phase in document["executed_phases"]
                    if phase["phase"] != "cost_commit" and phase["event_id"] in event_map
                    and event_map[phase["event_id"]]["request_id"] == document["intent"]["request_id"]]
                check(not commit_sequences or not later_sequences or max(commit_sequences) < min(later_sequences),
                    "RECEIPT_COST_ORDER", path+"/executed_phases", "Fixed and quoted initial costs commit before the root's later executed stages")
                original_path = document["path_snapshot"]
                path_bindings = [b for b in declarations if b["kind"] == "movement" and b["debit_phase"] == "movement_boundary"]
                if original_path is not None and path_bindings:
                    progress_events = sorted((e for e in event_map.values() if e["root_action_id"] == document["action_id"]
                        and e["request_id"] == document["intent"]["request_id"] and e["payload"]["type"] == "movement_segment"), key=lambda e: e["seq"])
                    reached_cost, last_position = 0, (-1, 0)
                    for progress in progress_events:
                        p = progress["payload"]
                        check(p["actor_id"] == document["intent"]["actor_id"] and p["path_id"] == original_path["path_id"],
                            "RECEIPT_PATH_PROGRESS", path+"/path_snapshot", "Movement events bind this original actor/path")
                        try:
                            now = path_prefix_cost(original_path, p["segment_index"], p["offset_u"])
                            check((p["segment_index"], p["offset_u"]) >= last_position and p["movement_cost_u"] == now-reached_cost,
                                "RECEIPT_PATH_COST", path+"/path_snapshot", "Movement event charges only the exact additional reached spans")
                            reached_cost, last_position = now, (p["segment_index"], p["offset_u"])
                        except PathCostError as error:
                            check(False, error.code, path+"/path_snapshot", str(error))
                    root_cursor = next((f["path_cursor"] for f in document["continuation_stack"] if f["action_id"] == document["action_id"] and f["path_cursor"] is not None), None)
                    if root_cursor is not None:
                        check(reached_cost == root_cursor["movement_spent_u"], "RECEIPT_PATH_COST", path+"/continuation_stack", "Saved cursor equals the last real movement prefix")
                    check(sum(sums.get(b["cost_id"], 0) for b in path_bindings) == reached_cost,
                        "RECEIPT_PATH_COST", path+"/paid_costs", "Root path payments equal its reached prefix, excluding initial fixed and child costs")
                hit_method = next((x["method"] for x in definition["checks"] if x["stage"] == "attack_roll"), None)
                if hit_method == "jiaobei":
                    check(all(r["method"] == "jiaobei" for r in document["roll_refs"] if r["phase"] == "attack_roll" and r["action_id"] == document["action_id"]), "JIAOBEI_OVERRIDDEN", path+"/roll_refs", "A covering d20 cannot replace cup hit adjudication")
            for cost in document["paid_costs"]:
                event = event_map.get(cost["event_id"])
                check(event is not None, "COST_EVENT_REQUIRED", path+"/paid_costs", "Paid cost requires its committed ledger event in this bundle")
                if event:
                    p = event["payload"]
                    check(p["type"] == "cost_paid" and p["cost_id"] == cost["cost_id"] and p["grant_id"] == cost["grant_id"] and p["amount"] == cost["amount"], "COST_EVENT_BINDING", path+"/paid_costs", "Paid cost and ledger event disagree")
                    check(event["root_action_id"] == document["action_id"] and event["scope"] == document["intent"]["scope"] and event["rules"] == document["intent"]["rules"], "COST_EVENT_BINDING", path+"/paid_costs", "Cost ledger event belongs to another root/scope/rule identity")
                    check(document["event_range"]["first_seq"] <= event["seq"] <= document["event_range"]["last_seq"], "COST_EVENT_BINDING", path+"/paid_costs", "Paid cost event falls outside the root's recorded event range")
            refund_groups = {}
            for cost in document["paid_costs"]:
                cost_event = event_map.get(cost["event_id"])
                if cost_event:
                    key = (cost_event["request_id"], cost["cost_id"], cost["grant_id"])
                    refund_groups[key] = refund_groups.get(key, 0)+cost["refunded_amount"]
            for (request_id, cost_id, grant_id), declared in refund_groups.items():
                refunded = sum(event["payload"]["amount"] for event in event_map.values()
                    if event["root_action_id"] == document["action_id"] and event["request_id"] == request_id
                    and event["scope"] == document["intent"]["scope"] and event["rules"] == document["intent"]["rules"]
                    and event["payload"]["type"] == "resource_refunded" and event["payload"]["cost_id"] == cost_id and event["payload"]["grant_id"] == grant_id)
                check(refunded == declared, "REFUND_EVENT_BINDING", path+"/paid_costs", "Refund totals must match explicit events for that independent request/source, never another child's same cost ID")
            for refund in event_map.values():
                if refund["root_action_id"] == document["action_id"] and refund["scope"] == document["intent"]["scope"] and refund["rules"] == document["intent"]["rules"] and refund["payload"]["type"] == "resource_refunded":
                    p = refund["payload"]
                    check((refund["request_id"], p["cost_id"], p["grant_id"]) in refund_groups,
                        "REFUND_EVENT_BINDING", path+"/paid_costs", "Refund event cannot create resources without that request's recorded original payment")
            for roll in document["roll_refs"]:
                event = event_map.get(roll["event_id"])
                check(event is not None, "ROLL_EVENT_REQUIRED", path+"/roll_refs", "Recorded roll requires its immutable ledger event")
                if event:
                    p = event["payload"]
                    check(p["type"] == "roll_recorded" and all(p[k] == roll[k] for k in ("roll_ref", "action_id", "method", "phase", "result_fingerprint")), "ROLL_EVENT_BINDING", path+"/roll_refs", "Roll reference and recorded event disagree")
                    check(event["root_action_id"] == document["action_id"] and event["scope"] == document["intent"]["scope"] and event["rules"] == document["intent"]["rules"], "ROLL_EVENT_BINDING", path+"/roll_refs", "Roll event belongs to another root/scope/rule identity")
                    check(document["event_range"]["first_seq"] <= event["seq"] <= document["event_range"]["last_seq"], "ROLL_EVENT_BINDING", path+"/roll_refs", "Recorded roll falls outside the root event range")
            for phase in document["executed_phases"]:
                event = event_map.get(phase["event_id"])
                check(event is not None and event["root_action_id"] == document["action_id"] and event["scope"] == document["intent"]["scope"] and event["rules"] == document["intent"]["rules"], "PHASE_EVENT_BINDING", path+"/executed_phases", "Executed stage must bind a committed event from this root/scope/rule identity")
            for frame in document["continuation_stack"]:
                for event_id in [frame["trigger_event_id"], *frame["processed_event_ids"]]:
                    event = event_map.get(event_id)
                    check(event is not None and event["root_action_id"] == document["action_id"] and event["scope"] == document["intent"]["scope"] and event["rules"] == document["intent"]["rules"] and document["event_range"]["first_seq"] <= event["seq"] <= document["event_range"]["last_seq"], "CONTINUATION_EVENT_BINDING", path+"/continuation_stack", "Continuation only references committed events from its original root/scope/range")
            if document["status"] == "completed":
                event = event_map.get(document["outcome"]["final_event_id"])
                check(event is not None and event["root_action_id"] == document["action_id"] and event["scope"] == document["intent"]["scope"] and event["rules"] == document["intent"]["rules"] and event["payload"]["type"] == "action_completed" and event["payload"]["outcome"] == document["outcome"]["status"], "FINAL_EVENT", path+"/outcome", "Final receipt outcome must match its completion event identity and outcome")
        if kind == "EventTransaction":
            for binding in document["state"]["subobjects"]:
                if binding["kind"] == "ActionReceipt":
                    continue
                identity_key = {"SceneState": "scope", "CombatState": "combat_id", "ClockState": "scope", "EffectLifetime": "effect_instance_id", "ReactionWindow": "window_id", "ReactionResponseReceipt": "response", "BudgetQuote": "quote_id", "BudgetContext": "context_id"}[binding["kind"]]
                candidates = [d for d in documents if d["kind"] == binding["kind"] and
                    ((d[identity_key]["scene_id"] == binding["object_id"]) if identity_key == "scope" else
                     (d[identity_key]["response_id"] == binding["object_id"] if identity_key == "response" else d[identity_key] == binding["object_id"]))]
                check(len(candidates) == 1 and fingerprint(candidates[0]) == binding["fingerprint"], "STATE_BINDING_REQUIRED", path+"/state", "Commit needs the exact bound subobject in its bundle")
                if len(candidates) == 1:
                    candidate = candidates[0]
                    candidate_scope = candidate.get("state_scope", candidate.get("scope"))
                    if isinstance(candidate_scope, dict):
                        check(candidate_scope == document["scope"], "STATE_BINDING_SCOPE", path+"/state", "A valid subobject hash cannot bind another game/branch/scene")
                    if "rules" in candidate:
                        check(candidate["rules"] == document["rules"], "STATE_BINDING_RULES", path+"/state", "State subobject must use the transaction's exact rule identity")
                    if candidate["kind"] in ("ReactionWindow", "ReactionResponseReceipt"):
                        root_id = candidate["root_action_id"] if candidate["kind"] == "ReactionWindow" else candidate["response"]["root_action_id"]
                        bound_owner = receipts.get(root_id)
                        check(root_id == document["root_action_id"] and bound_owner is not None and bound_owner["intent"]["scope"] == document["scope"] and bound_owner["intent"]["rules"] == document["rules"], "STATE_BINDING_SCOPE", path+"/state", "Bound reaction subobject must belong to this transaction's one root/scope/rules")
    for effect in lifetimes.values():
        def visit(effect_id, active):
            if effect_id in active:
                return False
            current = lifetimes.get(effect_id)
            if current is None:
                return True
            return all(visit(x, active | {effect_id}) for x in current["dependent_effect_ids"])
        check(visit(effect["effect_instance_id"], set()), "EFFECT_CYCLE", "/effects", "Effect dependencies cannot cycle")
        for dependent in effect["dependent_effect_ids"]:
            check(dependent in lifetimes, "EFFECT_DEPENDENT_REQUIRED", "/effects", "End-chain bundle needs each dependent lifetime")
            if dependent in lifetimes and effect["ended"] is not None:
                check(lifetimes[dependent]["ended"] is not None, "ORPHAN_DEPENDENT_EFFECT", "/effects", "Ended source cannot leave an active dependent effect")
    return issues
