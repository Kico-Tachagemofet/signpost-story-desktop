"""Closed fields for the new profile; no BQ geometry compatibility projection."""
from service.combat_rules.bp_b.resources import BudgetError, check_projection as legacy_check_projection
from service.combat_rules.validator import canonical_json, fingerprint

from . import PROFILE


def need(value, code, detail):
    if not value:
        raise BudgetError(code, detail)


def closed(value, fields, code):
    need(isinstance(value, dict) and set(value) == set(fields), code, "Closed profile fields required")
    try:
        fingerprint(value)
    except (ValueError, TypeError, RecursionError):
        raise BudgetError(code, "Bounded integer JSON values required") from None


def uint(value, maximum=10_000_000):
    return type(value) is int and 0 <= value <= maximum


def exact(actual, expected):
    """Compare JSON values with their types intact; never coerce a payload."""
    try:
        return canonical_json(actual) == canonical_json(expected)
    except (ValueError, TypeError, RecursionError):
        return False


def digest(value, code="ABSTRACT_HASH"):
    need(isinstance(value, str) and value.startswith("sha256:") and len(value) == 71
         and all(c in "0123456789abcdef" for c in value[7:]), code, "Exact SHA256 required")


def checked_fingerprint(value, field, code):
    """Check the supplied hash against this actual payload before recomputation."""
    digest(value.get(field), code)
    need(value[field] == fingerprint({k: v for k, v in value.items() if k != field}),
         code, "Supplied fingerprint differs from the actual typed JSON payload")


def cost_parameters(value, code):
    need(uint(value["movement_speed_u"]), code, "Exact integer movement speed required")
    for key in ("slot_resources", "item_resources"):
        need(type(value[key]) is list, code, "Explicit resource arrays required")
        for entry in value[key]:
            fields = {"resource", "level"} if key == "slot_resources" else {"resource", "item_instance_id", "allowed_definition_ids"}
            closed(entry, fields, code)
            closed(entry["resource"], {"namespace", "resource_id", "source_scope", "source_instance_id"}, code)
            need(all(type(v) is str and v for v in entry["resource"].values()), code, "Exact string resource identities required")
            if key == "slot_resources":
                need(uint(entry["level"], 9) and entry["level"] > 0, code, "Exact integer slot level required")
            else:
                need(type(entry["item_instance_id"]) is str and entry["item_instance_id"]
                     and type(entry["allowed_definition_ids"]) is list
                     and all(type(v) is str and v for v in entry["allowed_definition_ids"]), code, "Exact item identities required")


def context_projection(context, projection):
    need(all(exact(context[key], projection[key]) for key in ("budget", "scope", "movement_speed_u", "slot_resources", "item_resources")),
         "ABSTRACT_CONTEXT", "Context must retain the exact typed actor projection inputs")


INTENT = {"kind", "contract_version", "request_id", "scope", "actor_id", "turn_token", "expected_revision", "scene_revision", "rules",
          "definition_id", "definition_version", "target", "choices", "order", "movement"}
CHOICES = {"weapon_instance_id", "item_instance_id", "spell_slot", "resource_grant_ids", "attack_sequence_id"}
CONTEXT = {"kind", "contract_version", "context_id", "scope", "rules", "based_on_revision", "budget", "scene_identity", "path", "path_request",
           "movement_speed_u", "slot_resources", "item_resources", "movement_profile", "authority_scene", "proof"}
PROOF = {"kind", "contract_version", "rules", "scope", "intent_fingerprint", "actor_id", "target_id", "authority_before_fingerprint",
         "public_identity", "source_declaration_fingerprint", "spatial_proof", "segments", "distance_u", "movement_cost_u", "proof_fingerprint"}
CURSOR = {"kind", "contract_version", "rules", "scope", "request_id", "proof_fingerprint", "prefixes", "segment_index", "offset_u",
          "distance_u", "movement_spent_u", "processed_boundary_event_ids", "spatial_record_fingerprint", "authority_checkpoint_fingerprint", "cursor_fingerprint"}
QUOTE = {"kind", "contract_version", "scope", "rules", "actor_id", "turn_token", "based_on_revision", "intent_fingerprint", "definition_id",
         "definition_version", "definition_content_fingerprint", "budget_fingerprint", "scene_identity", "path_fingerprint", "context_fingerprint",
         "interpreter", "bindings", "proof_fingerprint", "quote_id", "quote_fingerprint"}
BINDING = {"cost_id", "source", "source_fingerprint", "resource", "kind", "grant_id", "attack_sequence_id", "amount", "debit_phase", "interruption_policy", "rule_ref"}
RECORD = {"request_id", "intent_fingerprint", "context_fingerprint", "quote", "paid", "refunds", "operation_applied", "status", "last_stage",
          "movement_spent_u", "execution", "nested", "nested_budget_updates", "original_intent", "original_context", "original_basis",
          "after_budget_fingerprint", "path_cursor", "abstract_progress"}
DECLARATION = {"source_ref", "issuer", "scene_id", "valid_from_revision", "valid_until_revision", "open_ground", "entity_radii_u"}
PROJECTION = {"format_version", "rules", "profile_fingerprint", "scope", "combat_id", "movement_speed_u", "attacks_per_action",
              "capabilities", "slot_resources", "item_resources", "unlimited_resources", "known_spell_ids", "attack_roll_method",
              "derivation_scope", "budget", "budget_records", "refresh_records"}


def check_projection(value, pack):
    closed(value, PROJECTION, "ABSTRACT_PROJECTION")
    need(exact(value["rules"], pack.pin) and uint(value["attacks_per_action"]) and value["attacks_per_action"] > 0,
         "ABSTRACT_PROJECTION", "Exact profile pin and integer attack capacity required")
    cost_parameters(value, "ABSTRACT_PROJECTION")
    need(isinstance(value["budget_records"], list) and isinstance(value["refresh_records"], list),
         "ABSTRACT_PROJECTION", "Explicit record arrays required, not a dict or scalar")
    for record in value["budget_records"]:
        closed(record, RECORD, "ABSTRACT_RECORD")
    legacy_check_projection(value, pack)


def schema_description():
    return {"profile": PROFILE, "integer_units_per_ft": 1000,
            "json_integrity": "exact JSON types; self-fingerprints checked against actual payload; no scalar coercion",
            "closed_fields": {name: sorted(value) for name, value in (("intent", INTENT), ("context", CONTEXT), ("proof", PROOF),
                ("cursor", CURSOR), ("quote", QUOTE), ("binding", BINDING), ("record", RECORD), ("declaration", DECLARATION), ("projection", PROJECTION))},
            "unsupported": ["arbitrary client amount", "BQ geometry identity", "multi-entity route", "regions", "nested reaction execution", "Host persistence"]}
