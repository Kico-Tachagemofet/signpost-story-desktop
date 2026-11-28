"""Closed integer JSON documents. Semantic bundle checks live with owners."""
from copy import deepcopy
import json
import re

from service.combat_rules.validator import canonical_json, fingerprint, strict_loads
from service.combat_runtime.common import RuntimeRule
from . import DTO_CONTRACT

MAX_BYTES = 16 * 1024 * 1024
ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,159}\Z")


def need(value, code, detail):
    if not value:
        raise RuntimeRule(code, detail)


def exact(a, b):
    try:
        return canonical_json(a) == canonical_json(b)
    except (TypeError, ValueError, RecursionError):
        return False


def uint(value, maximum=10_000_000):
    return type(value) is int and 0 <= value <= maximum


def closed(value, fields, code="COMMON_CONTRACT_INVALID"):
    need(type(value) is dict and set(value) == set(fields), code, "Closed fields required")
    try:
        raw = canonical_json(value)
    except (TypeError, ValueError, RecursionError):
        raise RuntimeRule(code, "Finite integer JSON required") from None
    need(len(raw.encode("utf8")) <= MAX_BYTES, code, "Document exceeds bounded size")


def identity(prefix, value):
    return prefix + "." + fingerprint(value)[7:39]


def scoped(scope):
    closed(scope, {"game_id", "branch_id", "scene_id"})
    need(all(type(v) is str and ID.fullmatch(v) for v in scope.values()), "COMMON_SCOPE", "Stable bounded scope required")


def checked_hash(value, field):
    need(type(value.get(field)) is str and value[field] == fingerprint({k: v for k, v in value.items() if k != field}),
         "COMMON_FINGERPRINT", "Fingerprint must match actual typed JSON")


FIELDS = {
    'CommonAreaProof': 'scope profile_id scene_revision source_fingerprint caster_id anchor_id area_kind dimensions origin geometry candidate_entity_ids covered_entity_ids proof_fingerprint',
    "CommonActionIntent": "request_id scope rules actor_id turn_token expected_revision scene_revision definition_id definition_version target choices order movement",
    "CommonActionPreview": "preview_id intent_fingerprint based_on_revision identity definition_id legal costs budget_quote legal_target_ids legal_object_ids spatial_plan area known_risks missing_choices reasons check_methods side_effects",
    "CommonActionReceipt": "action_id intent request_fingerprint budget_quote status revision executed_phases paid_costs roll_refs event_range continuation_stack pending_window_ids spatial_plan outcome",
    "CommonBudgetContext": "context_id scope rules based_on_revision budget scene_identity path path_request movement_speed_u slot_resources item_resources movement_profile proof",
    "CommonBudgetQuote": "scope rules actor_id turn_token based_on_revision intent_fingerprint definition_id definition_version definition_content_fingerprint budget_fingerprint scene_identity path_fingerprint context_fingerprint interpreter bindings quote_id quote_fingerprint",
    "CommonSpatialState": "profile_id scope revision authority map_runtime movement_records source",
    "CommonSpatialIdentity": "profile_id scope rules scene_revision observer_id knowledge_revision spatial_fingerprint source_fingerprint",
    "CommonSpatialPlan": "profile_id scope actor_id target_id request_id scene_revision public_identity source_fingerprint command authority_before distance_u movement_cost_u map_path boundaries plan_fingerprint",
    "CommonPublicSpatialPlan": "profile_id identity distance_u movement_cost_u map_path known_boundaries plan_fingerprint",
    "CommonSpatialCursor": "profile_id scope request_id plan_fingerprint distance_u movement_spent_u processed_boundary_event_ids map_cursor checkpoint_fingerprint cursor_fingerprint",
    "CommonReactionWindow": "window_id scope rules root_action_id continuation_frame_id trigger responders status selected_response opened_event_id closed_event_id",
    "CommonReactionResponse": "response_id window_id root_action_id responder_id expected_revision decision option_id",
    "CommonReactionResponseReceipt": "response status event_id child_action_id",
    "CommonActionFrame": "frame_id action_id root_action_id parent_frame_id parent_window_id intent context operation facts step phase cursor processed_event_ids paid_costs outcome waiting_boundary resolution",
    "CommonContinuationFrame": "frame_id action_id root_action_id parent_frame_id phase cursor processed_event_ids",
    "CommonDamagePacket": "damage_id source_actor_id target_id amount raw_amount damage_type critical source_roll_refs attack_roll_ref damage_scale packet_binding reductions",
    "CommonDamageResolution": "damage_id root_action_id action_id request_id source_actor_id target_id attack_roll_ref damage_roll_ref weapon critical raw_amount damage_type hp_before hp_after temp_before temp_after amount damage_scale zero_hp_replacement event_id packet",
    "CommonRuleEffect": "effect_id source_actor_id target_id condition source_ref source_fingerprint applied_event_id removed_event_id status remaining_turns expires_elapsed_ms recipe_key parameters concentration_owner_id dependent_on expiry",
    "CommonEffect": "effect_id source_actor_id target_id condition source_ref source_fingerprint applied_event_id removed_event_id status remaining_turns expires_elapsed_ms",
    "CommonCombatEvent": "event_id seq scope rules root_action_id request_id payload",
    "CommonEventTransaction": "transaction_id scope rules expected_revision committed_revision root_action_id request_id before_fingerprint after_fingerprint spatial_fingerprint budget_fingerprints events receipt_after",
    "CommonClockState": "scope rules elapsed_ms round_duration_ms slices",
    "CommonTurnState": "scope rules combat_id round phase participants shared_groups active_group_id selected_actor_id selection_authority budgets pending_root_action_id round_read_gate",
    "CommonPublicView": "scope revision phase round combat_id selected_actor_id selection_authority participants observer_id knowledge spatial_profile spatial map_display own_budget own_body known_spells known_features read_gate pending_options mechanical_log stage",
    "CommonNarrativeSpatialFacts": "observer_id profile_id knowledge_revision units_per_ft entities relations regions geometry_omitted",
    "CommonCombatState": "format_version execution_profile scope rules revision spatial actors actor_origins budget_origins budget_history initial_resource_import effects effect_regions region_triggers events random_facts damage_resolutions action_inputs receipts windows responses frames frame_history cost_contexts command_records reaction_policies combat clock pending_turn_hooks narrative_generation_id presentations round_first_seq recovery_status",
}
FIELDS = {k: set(v.split()) | {"kind", "contract_version"} for k, v in FIELDS.items()}


def _envelope(value, kind=None):
    need(type(value) is dict and value.get("kind") in FIELDS, "COMMON_DOCUMENT_KIND", "Unknown common document kind")
    need(kind is None or value["kind"] == kind, "COMMON_DOCUMENT_KIND", "Wrong document kind")
    closed(value, FIELDS[value["kind"]])
    need(value["contract_version"] == DTO_CONTRACT, "COMMON_DOCUMENT_VERSION", "Exact common contract required")
    for key in ("revision", "scene_revision", "expected_revision", "based_on_revision", "committed_revision", "distance_u", "movement_spent_u", "movement_cost_u", "seq"):
        if key in value:
            need(uint(value[key]), "COMMON_INTEGER", "Exact bounded integer required: " + key)
    if "scope" in value:
        scoped(value["scope"])
    return value


def document(value, kind=None):
    _envelope(value, kind)
    from .validation import check
    check(value, value["kind"])
    return value


def make(kind, **fields):
    value = {"kind": kind, "contract_version": DTO_CONTRACT, **deepcopy(fields)}
    # Constructors may fill a temporary identity/fingerprint before returning
    # their completed value. Consumers and bundle owners validate final docs.
    return _envelope(value, kind)


def loads(raw):
    need(type(raw) is str and len(raw.encode("utf8")) <= MAX_BYTES, "COMMON_JSON", "Bounded text JSON required")
    return strict_loads(raw)


def schema_description():
    from .validation import properties
    return {"$schema": "https://json-schema.org/draft/2020-12/schema", "$id": "urn:dnd:common-combat:2",
            "oneOf": [{"$ref": "#/$defs/" + k} for k in sorted(FIELDS)],
            "$defs": {k: {"type": "object", "additionalProperties": False, "required": sorted(fields),
                           "properties": properties(k, fields), "x-semantic-owner": "combat_common_v2.validation plus owning source/replay validator"}
                      for k, fields in sorted(FIELDS.items())}}
