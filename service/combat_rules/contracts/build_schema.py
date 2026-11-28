"""Authoring tool: serialize the current JSON Schema. Runtime consumes the JSON file."""
from __future__ import annotations

import json
from pathlib import Path

from .. import (CONTRACT_VERSION, RULESET_VERSION, DEFINITION_VERSION,
                INTERPRETER_VERSION, SPATIAL_CONTRACT_VERSION, COST_INTERPRETER_VERSION)

V = CONTRACT_VERSION
D = {}


def ref(name):
    return {"$ref": f"#/$defs/{name}"}


def obj(properties, required=None):
    return {"type": "object", "properties": properties,
            "required": list(properties) if required is None else required,
            "additionalProperties": False}


def arr(item, minimum=0, unique=False, maximum=4096):
    return {"type": "array", "items": item, "minItems": minimum,
            "maxItems": maximum, "uniqueItems": unique}


def enum(*values):
    return {"enum": list(values)}


def integer(minimum=0, maximum=2**53-1):
    return {"type": "integer", "minimum": minimum, "maximum": maximum}


def nullable(schema):
    return {"oneOf": [schema, {"type": "null"}]}


ID = {"type": "string", "pattern": r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$"}
HASH = {"type": "string", "pattern": r"^sha256:[0-9a-f]{64}$"}
TEXT = {"type": "string", "minLength": 1, "maxLength": 2048}
UINT = integer()
POS = integer(1)
COORD = integer(-1_000_000_000, 1_000_000_000)
BOOL = {"type": "boolean"}
PHASES = ("preflight", "cost_commit", "before_attack_roll", "attack_roll",
          "after_attack_roll", "before_save_roll", "save_roll", "after_save_roll",
          "before_ability_check", "ability_check", "after_ability_check",
          "before_damage_roll", "damage_roll", "after_damage_roll", "before_hp_commit",
          "hp_commit", "movement_boundary", "effect_apply", "finalize")
PHASE = enum(*PHASES)


def dto(name, props):
    result = obj({"kind": {"const": name}, "contract_version": {"const": V}, **props})
    D[name] = result
    return result


D["RulesPin"] = obj({
    "ruleset_id": {"const": "dnd.bg3"}, "version": {"const": RULESET_VERSION},
    "variant": {"const": "normal"}, "content_fingerprint": HASH,
    "contract_version": {"const": V}, "interpreter_version": {"const": INTERPRETER_VERSION},
    "spatial_contract_version": {"const": SPATIAL_CONTRACT_VERSION}})
dto("ContentManifest", {"ruleset_id": {"const": "dnd.bg3"}, "version": {"const": RULESET_VERSION},
    "variant": {"const": "normal"}, "interpreter_version": {"const": INTERPRETER_VERSION},
    "spatial_contract_version": {"const": SPATIAL_CONTRACT_VERSION}, "metadata_fingerprint": HASH,
    "content_fingerprint": HASH,
    "definitions": arr(obj({"definition_id": ID, "definition_version": {"const": DEFINITION_VERSION}, "content_fingerprint": HASH}), 1),
    "effects": arr(obj({"effect_id": ID, "resolver_id": ID, "resolver_version": ID, "implementation_fingerprint": HASH})),
    "dependencies": arr(obj({"artifact_id": ID, "kind": enum("rule_data", "resolver", "interpreter", "spatial_adapter"),
        "version": ID, "content_fingerprint": HASH}), 1),
    "extension": nullable(obj({"base_content_fingerprint": HASH, "scope": ref("Scope"),
        "approval_event_id": ID, "allowed_effect_ids": arr(ID, 1, True), "added_definition_ids": arr(ID, 1, True)}))})
dto("ContentInstallation", {"base": ref("ContentManifest"), "active": ref("ContentManifest"),
    "approval_event": nullable(ref("CombatEvent"))})
D["Scope"] = obj({"game_id": ID, "branch_id": ID, "scene_id": ID})
D["Source"] = obj({
    "source_id": ID, "kind": enum("frozen_design", "legacy_custom", "data_correction", "bg3_reference", "5e_extension"),
    "reference": TEXT, "adopted_revision": TEXT,
    "observed_on": {"type": "string", "format": "date"},
    "difference_summary": TEXT, "acceptance_case_ids": arr(ID, 1, True)})
D["Point2"] = obj({"x_u": COORD, "y_u": COORD})
D["Position"] = obj({"x_u": COORD, "y_u": COORD, "z_u": COORD,
                     "surface_id": nullable(ID), "layer_id": ID})
D["Footprint"] = obj({"shape": {"const": "cylinder"}, "radius_u": integer(1, 1_000_000),
                      "height_u": integer(1, 1_000_000)})
D["Precision"] = obj({"unit": {"const": "ft"}, "units_per_ft": {"const": 1000},
    "coordinate_quantum_u": {"const": 1}, "rounding": {"const": "half_away_from_zero"},
    "comparison_tolerance_u": {"const": 1}, "curve_max_error_u": {"const": 1},
    "boundary_inclusion": {"const": "closed"}, "position_grid": {"const": "none"}})
D["HeightPlane"] = obj({"a_num": integer(-1_000_000, 1_000_000),
    "b_num": integer(-1_000_000, 1_000_000), "c_num": integer(-10**15, 10**15),
    "denominator": integer(1, 1_000_000)})
D["Surface"] = obj({"surface_id": ID, "layer_id": ID, "polygon": arr(ref("Point2"), 3, False, 2048),
    "holes": arr(arr(ref("Point2"), 3, False, 2048)),
    "height_plane": ref("HeightPlane"), "walkable": BOOL,
    "traversal_modes": arr(enum("walk", "swim", "climb"), 0, True),
    "floor_blocks": arr(enum("movement", "vision", "effect"), 0, True)})
D["Obstacle"] = obj({"obstacle_id": ID, "polygon": arr(ref("Point2"), 3, False, 2048),
    "z_min_u": COORD, "z_max_u": COORD,
    "blocks": arr(enum("movement", "vision", "effect"), 1, True),
    "vision_opacity": enum("opaque", "partial", "none")})
D["Connection"] = obj({"connection_id": ID, "from_surface_id": ID, "to_surface_id": ID,
    "from_position": ref("Position"), "to_position": ref("Position"),
    "movement_mode": enum("walk", "climb", "jump", "swim", "fly", "fall"),
    "required_capabilities": arr(ID, 0, True), "required_action_ids": arr(ID, 0, True), "bidirectional": BOOL})
D["Geometry"] = obj({"precision": ref("Precision"), "spatial_contract_version": {"const": SPATIAL_CONTRACT_VERSION},
    "surfaces": arr(ref("Surface")), "obstacles": arr(ref("Obstacle")),
    "connections": arr(ref("Connection"))})
D["Entity"] = obj({"entity_id": ID, "position": ref("Position"), "footprint": ref("Footprint"),
    "movement_modes": arr(enum("walk", "climb", "jump", "swim", "fly"), 1, True)})
D["SceneObject"] = obj({"object_id": ID, "position": ref("Position"), "footprint": ref("Footprint"),
    "weight_millilb": UINT, "movable": BOOL, "destructible": BOOL,
    "blocks": arr(enum("movement", "vision", "effect"), 0, True)})
D["Door"] = obj({"door_id": ID, "obstacle_id": ID, "state": enum("open", "closed", "locked"),
                 "destructible": BOOL})
D["Light"] = obj({"light_id": ID, "position": ref("Position"), "bright_radius_u": UINT,
                  "dim_radius_u": UINT, "active": BOOL})
D["Area"] = {"oneOf": [
    obj({"shape": {"const": "circle"}, "center": ref("Position"), "radius_u": POS,
         "z_min_u": COORD, "z_max_u": COORD}),
    obj({"shape": {"const": "cone"}, "origin": ref("Position"), "direction_mdeg": integer(0, 359999),
         "angle_mdeg": integer(1, 360000), "length_u": POS, "z_min_u": COORD, "z_max_u": COORD}),
    obj({"shape": {"const": "line"}, "start": ref("Position"), "end": ref("Position"),
         "width_u": POS, "z_min_u": COORD, "z_max_u": COORD}),
    obj({"shape": {"const": "polygon"}, "vertices": arr(ref("Point2"), 3, False, 2048),
         "layer_id": ID, "z_min_u": COORD, "z_max_u": COORD}),
    obj({"shape": {"const": "cube"}, "origin": ref("Position"), "edge_u": POS})]}
D["Region"] = obj({"region_id": ID, "effect_instance_id": ID, "area": ref("Area"),
    "blocks_floor": BOOL, "terrain_cost_numerator": POS, "terrain_cost_denominator": POS})
D["Observation"] = obj({"entity_id": ID, "visibility": enum("current", "remembered"),
    "last_known_position": ref("Position"), "last_known_footprint": ref("Footprint")})
D["Knowledge"] = obj({"observer_id": ID, "revision": UINT,
    "entity_observations": arr(ref("Observation")), "geometry_snapshot": ref("Geometry"),
    "object_observations": arr(obj({"object_id": ID, "visibility": enum("current", "remembered"), "last_known_state": ref("SceneObject")})),
    "door_observations": arr(obj({"door_id": ID, "visibility": enum("current", "remembered"), "last_known_state": ref("Door")})),
    "region_observations": arr(obj({"region_id": ID, "visibility": enum("current", "remembered"), "last_known_state": ref("Region")})),
    "light_observations": arr(obj({"light_id": ID, "visibility": enum("current", "remembered"), "last_known_state": ref("Light")})),
    "ambient_light_snapshot": enum("bright", "dim", "dark", "unknown")})
dto("SceneState", {"scope": ref("Scope"), "revision": UINT, "rules": ref("RulesPin"),
    "geometry": ref("Geometry"), "geometry_fingerprint": HASH,
    "entities": arr(ref("Entity")), "objects": arr(ref("SceneObject")), "doors": arr(ref("Door")),
    "regions": arr(ref("Region")), "lights": arr(ref("Light")),
    "ambient_light": enum("bright", "dim", "dark", "unknown"), "knowledge": arr(ref("Knowledge"))})
D["ObserverIdentity"] = obj({"observer_id": ID, "knowledge_revision": UINT})
D["QueryIdentity"] = obj({"scope": ref("Scope"), "scene_revision": UINT,
    "geometry_fingerprint": HASH, "rules": ref("RulesPin"),
    "spatial_contract_version": {"const": SPATIAL_CONTRACT_VERSION}, "audience": enum("authority", "observer"),
    "observer": nullable(ref("ObserverIdentity"))})
D["Boundary"] = obj({"boundary_id": ID, "event_id": ID, "offset_u": UINT,
    "type": enum("enter", "exit", "opportunity", "discovery", "fall"),
    "subject_id": ID})
D["PathCostSpan"] = obj({"start_offset_u": UINT, "end_offset_u": POS,
    "cost_numerator": UINT, "cost_denominator": POS})
D["PathSegment"] = obj({"segment_id": ID, "start": ref("Position"), "end": ref("Position"),
    "distance_u": UINT, "movement_cost_u": UINT, "cost_spans": arr(ref("PathCostSpan")),
    "movement_mode": enum("walk", "climb", "jump", "swim", "fly", "teleport", "forced", "fall"),
    "required_capabilities": arr(ID, 0, True), "required_action_ids": arr(ID, 0, True),
    "connection_id": nullable(ID), "movement_authorization_ids": arr(ID, 0, True),
    "boundaries": arr(ref("Boundary"))})
D["NavigationPath"] = obj({"path_id": ID, "input_fingerprint": HASH, "path_fingerprint": HASH,
    "identity": ref("QueryIdentity"), "segments": arr(ref("PathSegment")),
    "distance_u": UINT, "movement_cost_u": UINT})
D["MovementAuthorization"] = obj({"authorization_id": ID, "definition_id": ID,
    "action_request_id": ID, "action_intent_fingerprint": HASH, "connection_id": ID})
D["MovementProfile"] = obj({"revision": UINT, "remaining_movement_u": UINT,
    "capability_ids": arr(ID, 0, True), "maximum_jump_distance_u": UINT,
    "maximum_jump_rise_u": UINT, "maximum_safe_fall_u": UINT,
    "selected_movement_actions": arr(ref("MovementAuthorization"))})
D["PerceptionContext"] = obj({"revision": UINT, "sight_range_u": UINT,
    "darkvision_range_u": UINT, "blindsight_range_u": UINT,
    "see_invisibility": BOOL, "detected_entity_ids": arr(ID, 0, True),
    "obscurement_rule_id": ID, "illumination_rule_id": ID})
D["PropagationContext"] = obj({"origin": ref("Position"), "requires_line_of_effect": BOOL,
    "penetration_rule_id": ID, "floor_policy": enum("blocked_by_floor", "cross_floor")})
D["QueryInput"] = {"oneOf": [
    obj({"type": {"const": "navigation"}, "actor_id": ID, "start": ref("Position"),
        "destination": ref("Position"), "waypoints": arr(ref("Position")),
        "allowed_movement_modes": arr(enum("walk", "climb", "jump", "swim", "fly"), 1, True),
        "allow_extra_action_costs": {"const": False}, "movement_profile": ref("MovementProfile")}),
    obj({"type": {"const": "range"}, "actor_id": ID, "target_id": ID,
        "measurement": enum("footprint_edge_3d", "origin_aim_3d", "horizontal_with_height_limit"),
        "maximum_u": UINT, "maximum_height_delta_u": nullable(UINT)}),
    obj({"type": {"const": "visibility"}, "actor_id": ID, "target_id": ID,
        "perception_context": nullable(ref("PerceptionContext"))}),
    obj({"type": {"const": "line_of_effect"}, "actor_id": ID, "target": ref("Position"),
        "penetration_rule_id": ID}),
    obj({"type": {"const": "coverage"}, "area": ref("Area"), "candidate_entity_ids": arr(ID, 0, True),
        "propagation": ref("PropagationContext")})]}
dto("SceneQuery", {"query_id": ID, "identity": ref("QueryIdentity"), "input": ref("QueryInput")})
D["QueryResult"] = {"oneOf": [
    obj({"type": {"const": "navigation"}, "status": enum("route", "known_blocked", "needs_choice"),
        "path": nullable(ref("NavigationPath")), "required_action_ids": arr(ID, 0, True)}),
    obj({"type": {"const": "range"}, "distance_u": UINT, "within_range": BOOL}),
    obj({"type": {"const": "visibility"}, "visibility": enum("visible", "not_visible", "unknown"),
        "lighting": enum("bright", "dim", "dark", "unknown")}),
    obj({"type": {"const": "line_of_effect"}, "clear": BOOL}),
    obj({"type": {"const": "coverage"}, "covered_entity_ids": arr(ID, 0, True)})]}
dto("SceneQueryResult", {"query_id": ID, "identity": ref("QueryIdentity"), "input_fingerprint": HASH,
                         "result": ref("QueryResult")})
D["ResourceRef"] = obj({"namespace": ID, "resource_id": ID,
    "source_scope": enum("actor", "class", "subclass", "item", "effect", "extension"),
    "source_instance_id": ID})
D["Cost"] = obj({"cost_id": ID, "resource": ref("ResourceRef"),
    "kind": enum("action", "bonus_action", "reaction", "movement", "interaction", "attack", "spell_slot", "class_resource", "item", "limited_use"),
    "amount": POS, "debit_phase": PHASE,
    "interruption_policy": enum("retain_paid", "refund_if_unapplied"), "rule_ref": ID})
D["CostResourceSelector"] = {"oneOf": [
    obj({"type": {"const": "fixed"}, "resource": ref("ResourceRef")}),
    obj({"type": {"const": "actor"}, "namespace": ID, "resource_id": ID}),
    obj({"type": {"const": "selected_grant"}, "choice_index": integer(0, 63)}),
    obj({"type": {"const": "selected_slot"}}),
    obj({"type": {"const": "selected_item"}}),
    obj({"type": {"const": "attack_sequence"}})]}
COST_RULES = ("cost.fixed.v1", "cost.path_movement.v1", "cost.stand_half_speed.v1",
              "cost.selected_slot.v1", "cost.selected_item.v1", "cost.attack_sequence.v1")
D["CostTemplate"] = obj({"cost_id": ID,
    "kind": D["Cost"]["properties"]["kind"], "resource_selector": ref("CostResourceSelector"),
    "calculation": enum("fixed", "rule"), "amount": nullable(POS),
    "debit_phase": PHASE, "interruption_policy": enum("retain_paid", "refund_if_unapplied"),
    "rule_ref": enum(*COST_RULES)})
D["CostBinding"] = obj({"cost_id": ID, "source": enum("fixed_cost", "template"),
    "source_fingerprint": HASH, "resource": ref("ResourceRef"),
    "kind": D["Cost"]["properties"]["kind"], "grant_id": ID,
    "attack_sequence_id": nullable(ID), "amount": UINT, "debit_phase": PHASE,
    "interruption_policy": enum("retain_paid", "refund_if_unapplied"), "rule_ref": ID})
D["PathRequestBinding"] = obj({"type": enum("navigation", "selected_jump"),
    "intent": ref("ActionIntent"), "origin": ref("Position"),
    "navigation_query": nullable(ref("SceneQuery"))})
dto("BudgetContext", {"context_id": ID, "scope": ref("Scope"), "rules": ref("RulesPin"),
    "based_on_revision": UINT, "budget": ref("TurnBudget"),
    "scene_identity": ref("QueryIdentity"), "path": nullable(ref("NavigationPath")),
    "path_request": nullable(ref("PathRequestBinding")),
    "movement_speed_u": UINT,
    "slot_resources": arr(obj({"resource": ref("ResourceRef"), "level": integer(1, 9)})),
    "item_resources": arr(obj({"resource": ref("ResourceRef"), "item_instance_id": ID,
        "allowed_definition_ids": arr(ID, 1, True)})),
    "movement_profile": nullable(ref("MovementProfile"))})
D["CostInterpreterIdentity"] = obj({"artifact_id": {"const": "combat.cost_interpreter"},
    "version": {"const": COST_INTERPRETER_VERSION}, "implementation_fingerprint": HASH})
dto("BudgetQuote", {"quote_id": ID, "scope": ref("Scope"), "rules": ref("RulesPin"),
    "actor_id": ID, "turn_token": ID, "based_on_revision": UINT,
    "intent_fingerprint": HASH, "definition_id": ID, "definition_version": {"const": DEFINITION_VERSION},
    "definition_content_fingerprint": HASH, "budget_fingerprint": HASH,
    "scene_identity": ref("QueryIdentity"), "path_fingerprint": nullable(HASH),
    "context_fingerprint": HASH, "interpreter": ref("CostInterpreterIdentity"),
    "bindings": arr(ref("CostBinding")), "quote_fingerprint": HASH})
D["PaidCost"] = obj({"cost_id": ID, "grant_id": ID, "amount": POS,
    "refunded_amount": UINT, "paid_phase": PHASE, "event_id": ID})
D["TargetDefinition"] = obj({"selection": enum("self", "entities", "point", "area", "object", "path", "none"),
    "min_targets": UINT, "max_targets": integer(0, 128),
    "area_shapes": arr(enum("circle", "cone", "line", "polygon", "cube"), 0, True),
    "spatial_rule_ids": arr(ID, 0, True)})
D["CheckDefinition"] = obj({"stage": enum("attack_roll", "save_roll", "damage_roll", "ability_check"),
    "method": enum("d20", "jiaobei", "dice", "deterministic"),
    "modifier_policy": enum("normal", "no_probability_conversion"), "rule_ref": ID})
D["EffectRef"] = obj({"effect_id": ID, "resolver_id": nullable(ID),
    "lifetime_rule_id": ID, "end_rule_ids": arr(ID, 1, True)})
dto("ActionDefinition", {"definition_id": ID, "definition_version": {"const": DEFINITION_VERSION},
    "rules": ref("RulesPin"), "display_name": TEXT, "sources": arr(ref("Source"), 1),
    "status": obj({"catalogue": {"const": "present"}, "definition": enum("pending", "defined"),
        "resolver": enum("missing", "implemented"), "entry": enum("unavailable", "available"),
        "verification": enum("unverified", "isolated", "integrated", "live")}),
    "tags": arr(ID, 0, True), "precondition_rule_ids": arr(ID, 0, True),
    "target": ref("TargetDefinition"),
    "timing": arr(enum("own_turn", "attack_sequence", "reaction", "free", "out_of_combat"), 1, True),
    "costs": arr(ref("Cost")), "cost_templates": arr(ref("CostTemplate")),
    "checks": arr(ref("CheckDefinition")), "effects": arr(ref("EffectRef")),
    "interruptible_phases": arr(PHASE, 0, True), "trigger_rule_ids": arr(ID, 0, True)})
D["TargetSelection"] = {"oneOf": [
    obj({"type": {"const": "self"}}), obj({"type": {"const": "none"}}),
    obj({"type": {"const": "entities"}, "entity_ids": arr(ID, 1, True, 128)}),
    obj({"type": {"const": "point"}, "position": ref("Position")}),
    obj({"type": {"const": "area"}, "area": ref("Area")}),
    obj({"type": {"const": "object"}, "object_id": ID}),
    obj({"type": {"const": "path"}, "destination": ref("Position"), "waypoints": arr(ref("Position"))})]}
D["Choices"] = obj({"weapon_instance_id": nullable(ID), "item_instance_id": nullable(ID),
    "spell_slot": nullable(obj({"resource": ref("ResourceRef"), "level": integer(1, 9)})),
    "resource_grant_ids": arr(ID, 0, True), "attack_sequence_id": nullable(ID)})
dto("ActionIntent", {"request_id": ID, "scope": ref("Scope"), "actor_id": ID,
    "turn_token": nullable(ID), "expected_revision": UINT, "scene_revision": UINT,
    "rules": ref("RulesPin"), "definition_id": ID, "definition_version": {"const": DEFINITION_VERSION},
    "target": ref("TargetSelection"), "choices": ref("Choices"),
    "order": obj({"plan_id": nullable(ID), "step_index": UINT, "previous_action_id": nullable(ID)})})
D["Reason"] = obj({"code": enum("NOT_YOUR_TURN", "INSUFFICIENT_RESOURCE", "INVALID_TARGET", "OUT_OF_RANGE",
    "KNOWN_BLOCKED", "NEEDS_CHOICE", "STALE_REVISION", "MISSING_RESOLVER", "VERSION_MISMATCH",
    "PENDING_ROOT", "ROUND_READ_REQUIRED", "CAPABILITY_REQUIRED", "ITEM_REQUIRED"),
    "message": TEXT, "subject_id": nullable(ID)})
D["KnownRisk"] = obj({"type": enum("opportunity", "known_hazard", "fall", "uncertain"),
    "known_subject_id": nullable(ID), "message": TEXT})
dto("ActionPreview", {"preview_id": ID, "intent_fingerprint": HASH, "based_on_revision": UINT,
    "identity": ref("QueryIdentity"), "definition_id": ID,
    "legal": BOOL, "costs": arr(ref("Cost")), "budget_quote": nullable(ref("BudgetQuote")),
    "legal_target_ids": arr(ID, 0, True),
    "legal_object_ids": arr(ID, 0, True),
    "path": nullable(ref("NavigationPath")), "area": nullable(ref("Area")),
    "known_risks": arr(ref("KnownRisk")), "missing_choices": arr(enum("target", "slot", "weapon", "item", "path", "resource_source"), 0, True),
    "reasons": arr(ref("Reason")), "check_methods": arr(ref("CheckDefinition")),
    "side_effects": obj({"dice_rolled": {"const": 0}, "resources_spent": {"const": 0}, "state_writes": {"const": 0}})})
D["EventRange"] = obj({"first_seq": POS, "last_seq": POS})
D["RollRef"] = obj({"roll_ref": ID, "action_id": ID, "method": enum("d20", "jiaobei", "dice", "deterministic"),
    "phase": PHASE, "event_id": ID, "result_fingerprint": HASH})
D["RollOutcome"] = {"oneOf": [
    obj({"method": {"const": "d20"}, "faces": arr(integer(1, 20), 1, False, 2),
         "selection": enum("single", "higher", "lower"), "kept_index": integer(0, 1),
         "modifier": integer(-10000, 10000), "total": integer(-10000, 20000)}),
    obj({"method": {"const": "dice"}, "groups": arr(obj({"sides": integer(2, 1000),
         "faces": arr(integer(1, 1000), 1, False, 100), "modifier": integer(-10000, 10000)}), 1, False, 100),
         "total": integer(-1000000, 10000000)}),
    obj({"method": {"const": "jiaobei"}, "code": enum("HOLY_CUP", "LAUGHING_CUP", "YIN_CUP"),
         "purpose": enum("attack_hit", "ability_check"), "success": BOOL,
         "damage_scale": nullable(obj({"numerator": integer(0, 1), "denominator": integer(1, 2)}))}),
    obj({"method": {"const": "deterministic"}, "value": integer(-1000000, 10000000), "rule_ref": ID})]}
D["PathCursor"] = obj({"path_id": ID, "path_fingerprint": HASH, "input_fingerprint": HASH,
    "geometry_fingerprint": HASH, "segment_index": UINT, "offset_u": UINT,
    "distance_travelled_u": UINT, "movement_spent_u": UINT,
    "processed_boundary_event_ids": arr(ID, 0, True)})
D["ContinuationFrame"] = obj({"frame_id": ID, "root_action_id": ID, "parent_frame_id": nullable(ID),
    "action_id": ID, "phase": PHASE, "trigger_event_id": ID,
    "path_cursor": nullable(ref("PathCursor")), "processed_event_ids": arr(ID, 0, True)})
dto("ActionReceipt", {"action_id": ID, "intent": ref("ActionIntent"), "request_fingerprint": HASH,
    "budget_quote": nullable(ref("BudgetQuote")),
    "status": enum("pending", "completed"), "revision": UINT,
    "executed_phases": arr(obj({"phase": PHASE, "event_id": ID})),
    "paid_costs": arr(ref("PaidCost")), "roll_refs": arr(ref("RollRef")),
    "event_range": ref("EventRange"), "continuation_stack": arr(ref("ContinuationFrame")),
    "pending_window_ids": arr(ID, 0, True), "path_snapshot": nullable(ref("NavigationPath")),
    "outcome": nullable(obj({"status": enum("succeeded", "failed_after_start", "interrupted", "countered"),
        "reason_rule_id": nullable(ID), "final_event_id": ID}))})
dto("ReactionResponse", {"response_id": ID, "window_id": ID, "root_action_id": ID,
    "responder_id": ID, "expected_revision": UINT, "decision": enum("accept", "decline"),
    "option_id": nullable(ID)})
dto("ReactionResponseReceipt", {"response": ref("ReactionResponse"), "response_fingerprint": HASH,
    "status": {"const": "completed"}, "paid_costs": arr(ref("PaidCost")), "event_range": ref("EventRange")})
D["ReactionOption"] = obj({"option_id": ID, "definition_id": ID, "costs": arr(ref("Cost")),
    "action_intent": nullable(ref("ActionIntent")), "budget_quote": nullable(ref("BudgetQuote")),
    "uses_reaction_resource": BOOL, "policy": enum("ask", "auto", "off"),
    "auto_policy_rule_id": nullable(ID)})
dto("ReactionWindow", {"window_id": ID, "root_action_id": ID,
    "trigger": obj({"phase": PHASE, "event_id": ID, "subject_id": ID}),
    "responders": arr(obj({"entity_id": ID, "options": arr(ref("ReactionOption"), 1)}), 1),
    "status": enum("open", "closed"), "selected_response": nullable(ref("ReactionResponse")),
    "continuation_frame_id": ID, "opened_seq": POS, "closed_event_id": nullable(ID)})
D["Grant"] = obj({"grant_id": ID, "resource": ref("ResourceRef"),
    "kind": enum("action", "bonus_action", "reaction", "movement", "interaction", "spell_slot", "class_resource", "item", "limited_use"),
    "stacking_key": ID, "capacity": UINT, "remaining": UINT,
    "eligibility": enum("any_action", "attack_only", "movement_only", "defined_actions"),
    "allowed_action_ids": arr(ID, 0, True), "refresh": obj({
        "on": enum("turn_start", "round_start", "short_rest", "long_rest", "never"), "owner_id": ID}),
    "expires_at_turn_end": BOOL})
D["AttackSequence"] = obj({"sequence_id": ID, "attack_action_id": ID,
    "source_action_grant_id": ID, "turn_token": ID, "capacity": POS, "remaining": UINT,
    "eligible_action_tags": arr(enum("weapon_attack", "unarmed_attack", "throw_attack", "grapple_extension"), 1, True)})
dto("TurnBudget", {"actor_id": ID, "turn_token": ID, "round": POS,
    "phase": enum("not_started", "active", "ended"), "start_hook_event_id": nullable(ID),
    "end_hook_event_id": nullable(ID), "grants": arr(ref("Grant")),
    "attack_sequences": arr(ref("AttackSequence")),
    "limits": arr(obj({"limit_id": ID, "scope": enum("turn", "round", "short_rest", "long_rest"),
        "source": ref("ResourceRef"), "capacity": UINT, "remaining": UINT}))})
D["RoundReadGate"] = obj({"status": enum("not_required", "awaiting", "acknowledged"),
    "completed_round": UINT, "narrative_event_id": nullable(ID), "ack_request_id": nullable(ID),
    "presentation": enum("none", "generating", "narrative_ready", "narrative_failed", "combat_log_selected"),
    "settled_event_range": nullable(ref("EventRange")), "narrative_failure_event_id": nullable(ID),
    "log_only_choice_request_id": nullable(ID)})
dto("CombatState", {"scope": ref("Scope"), "combat_id": ID, "rules": ref("RulesPin"), "round": POS,
    "phase": enum("active_turn", "awaiting_reaction", "awaiting_round_read", "ended"),
    "participants": arr(obj({"entity_id": ID, "initiative_roll_ref": ID,
        "initiative_total": integer(-100, 1000),
        "controller": enum("player", "autonomous_player", "hostile_ai"), "faction_id": ID}), 1),
    "shared_groups": arr(obj({"group_id": ID, "member_ids": arr(ID, 1, True)})),
    "active_group_id": nullable(ID), "selected_actor_id": nullable(ID),
    "selection_authority": nullable(enum("player", "engine")),
    "budgets": arr(ref("TurnBudget"), 1), "pending_root_action_id": nullable(ID),
    "round_read_gate": ref("RoundReadGate")})
D["ClockSlice"] = obj({"slice_id": ID, "reason": enum("combat_round", "combat_partial", "action", "travel", "short_rest", "long_rest"),
    "duration_ms": POS, "combat_id": nullable(ID), "round": nullable(POS), "event_id": ID})
dto("ClockState", {"scope": ref("Scope"), "rules": ref("RulesPin"), "elapsed_ms": UINT,
    "round_duration_ms": {"const": 6000}, "slices": arr(ref("ClockSlice"))})
D["Expiry"] = {"oneOf": [obj({"kind": {"const": "game_time"}, "at_ms": UINT}),
    obj({"kind": {"const": "turn_boundary"}, "actor_id": ID, "boundary": enum("start", "end"), "remaining_count": POS}),
    obj({"kind": {"const": "combat_end"}, "combat_id": ID}),
    obj({"kind": {"const": "source_ends"}, "source_effect_id": ID}),
    obj({"kind": {"const": "permanent"}})]}
END_REASONS = enum("expired", "dispelled", "concentration_broken", "combat_end", "source_ended", "removed", "death")
dto("EffectLifetime", {"effect_instance_id": ID, "state_scope": ref("Scope"), "rules": ref("RulesPin"),
    "source_action_id": ID, "owner_id": ID,
    "subject_ids": arr(ID, 1, True), "scope": enum("scene", "world", "combat"),
    "concentration_owner_id": nullable(ID), "expiry": ref("Expiry"),
    "end_conditions": arr(END_REASONS, 1, True), "dependent_effect_ids": arr(ID, 0, True),
    "triggers": arr(obj({"on": enum("actor_turn_start", "actor_turn_end", "target_turn_start", "target_turn_end", "enter", "exit", "within"),
        "actor_id": ID, "rule_ref": ID})),
    "ended": nullable(obj({"reason": END_REASONS, "event_id": ID, "at_game_ms": UINT}))})
EVENT_PAYLOADS = [
    obj({"type": {"const": "cost_paid"}, "cost_id": ID, "grant_id": ID, "amount": POS}),
    obj({"type": {"const": "roll_recorded"}, "roll_ref": ID, "action_id": ID,
        "method": enum("d20", "jiaobei", "dice", "deterministic"), "phase": PHASE,
        "result": ref("RollOutcome"), "result_fingerprint": HASH,
        "producer": enum("engine.dice", "engine.jiaobei", "deterministic")}),
    obj({"type": {"const": "reaction_opened"}, "window_id": ID, "phase": PHASE}),
    obj({"type": {"const": "reaction_responded"}, "window_id": ID, "response_id": ID, "decision": enum("accept", "decline")}),
    obj({"type": {"const": "damage_modified"}, "damage_id": ID, "target_id": ID,
        "damage_before": UINT, "damage_after": UINT, "reason_ability_id": ID}),
    obj({"type": {"const": "hp_committed"}, "damage_id": ID, "target_id": ID,
        "hp_before": UINT, "hp_after": UINT, "damage": UINT}),
    obj({"type": {"const": "movement_segment"}, "actor_id": ID, "path_id": ID, "segment_index": UINT,
        "offset_u": UINT, "position": ref("Position"), "movement_cost_u": UINT}),
    obj({"type": {"const": "discovery"}, "observer_id": ID, "subject_id": ID,
        "subject_type": enum("entity", "object", "obstacle", "region"), "stop_reason": enum("unknown_obstacle", "unknown_hazard")}),
    obj({"type": {"const": "effect_ended"}, "effect_instance_id": ID, "reason": END_REASONS}),
    obj({"type": {"const": "phase_completed"}, "phase": PHASE}),
    obj({"type": {"const": "action_completed"}, "outcome": enum("succeeded", "failed_after_start", "interrupted", "countered")})]
EVENT_PAYLOADS.extend([
    obj({"type": {"const": "resource_refunded"}, "cost_id": ID, "grant_id": ID, "amount": POS, "rule_ref": ID}),
    obj({"type": {"const": "resource_granted"}, "actor_id": ID, "grant": ref("Grant"), "rule_ref": ID}),
    obj({"type": {"const": "effect_applied"}, "effect_instance_id": ID, "effect_id": ID,
         "owner_id": ID, "subject_ids": arr(ID, 1, True), "lifetime_fingerprint": HASH}),
    obj({"type": {"const": "condition_changed"}, "entity_id": ID, "condition_id": ID,
         "operation": enum("added", "removed", "replaced"), "effect_instance_id": ID, "rule_ref": ID}),
    obj({"type": {"const": "healing_committed"}, "target_id": ID, "hp_before": UINT,
         "hp_after": UINT, "healing": UINT, "rule_ref": ID}),
    obj({"type": {"const": "temp_hp_changed"}, "target_id": ID, "before": UINT,
         "after": UINT, "operation": enum("granted", "absorbed", "expired"), "rule_ref": ID}),
    obj({"type": {"const": "turn_started"}, "actor_id": ID, "turn_token": ID,
         "round": POS, "hook_event_id": ID}),
    obj({"type": {"const": "turn_ended"}, "actor_id": ID, "turn_token": ID,
         "round": POS, "hook_event_id": ID}),
    obj({"type": {"const": "round_read_opened"}, "combat_id": ID, "gate": ref("RoundReadGate")}),
    obj({"type": {"const": "round_read_acknowledged"}, "combat_id": ID, "gate": ref("RoundReadGate")}),
    obj({"type": {"const": "combat_started"}, "combat_id": ID, "participant_ids": arr(ID, 1, True)}),
    obj({"type": {"const": "combat_ended"}, "combat_id": ID,
         "reason": enum("victory", "defeat", "escape", "peace", "manual"), "ended_effect_ids": arr(ID, 0, True)}),
    obj({"type": {"const": "initiative_set"}, "combat_id": ID,
         "order": arr(obj({"entity_id": ID, "roll_ref": ID, "total": integer(-100, 1000)}), 1)}),
    obj({"type": {"const": "participant_changed"}, "combat_id": ID, "entity_id": ID,
         "operation": enum("joined", "left", "incapacitated", "revived"), "rule_ref": ID}),
    obj({"type": {"const": "clock_advanced"}, "slice": ref("ClockSlice")}),
    obj({"type": {"const": "door_changed"}, "door_id": ID,
         "before": enum("open", "closed", "locked"), "after": enum("open", "closed", "locked"), "rule_ref": ID}),
    obj({"type": {"const": "object_changed"}, "object_id": ID,
         "operation": enum("moved", "picked_up", "dropped", "destroyed"), "position_after": nullable(ref("Position"))}),
    obj({"type": {"const": "scene_changed"}, "from_scene_id": ID, "to_scene_id": ID,
         "entity_ids": arr(ID, 1, True), "rule_ref": ID}),
    obj({"type": {"const": "content_extension_approved"}, "base_content_fingerprint": HASH,
         "extension_content_fingerprint": HASH, "added_definition_ids": arr(ID, 1, True),
         "allowed_effect_ids": arr(ID, 1, True), "approved_by": {"const": "player"}, "approval_request_id": ID})
])
dto("CombatEvent", {"event_id": ID, "seq": POS, "scope": ref("Scope"), "rules": ref("RulesPin"),
    "root_action_id": ID, "request_id": ID, "causation_event_id": nullable(ID),
    "payload": {"oneOf": EVENT_PAYLOADS}})
D["StateBinding"] = obj({"authority": {"const": "engine_state"}, "outer_state_schema": {"const": 7},
    "before_fingerprint": HASH, "after_fingerprint": HASH,
    "subobjects": arr(obj({"kind": enum("SceneState", "CombatState", "ClockState", "EffectLifetime", "ActionReceipt", "ReactionWindow", "ReactionResponseReceipt", "BudgetQuote", "BudgetContext"),
        "object_id": ID, "fingerprint": HASH}), 1)})
dto("EventTransaction", {"transaction_id": ID, "scope": ref("Scope"), "rules": ref("RulesPin"),
    "expected_revision": UINT, "committed_revision": POS, "root_action_id": ID, "request_id": ID,
    "state": ref("StateBinding"), "events": arr(ref("CombatEvent"), 1),
    "receipt_after": ref("ActionReceipt")})

KINDS = tuple(name for name, schema in D.items() if "properties" in schema
              and schema["properties"].get("kind") == {"const": name}
              and "contract_version" in schema["properties"])
SCHEMA = {"$schema": "https://json-schema.org/draft/2020-12/schema",
          "$id": "urn:dnd:combat:contracts:"+V, "title": "BP-A shared combat contracts "+V,
          "description": "Strict isolated DTO schemas; semantic and bundle checks are also mandatory.",
          "oneOf": [ref(name) for name in KINDS], "$defs": D}


if __name__ == "__main__":
    output = Path(__file__).resolve().parent / "v1_2" / "schema.json"
    output.parent.mkdir(exist_ok=True)
    output.write_text(json.dumps(SCHEMA, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {len(KINDS)} document kinds and {len(D)} definitions: {output}")
