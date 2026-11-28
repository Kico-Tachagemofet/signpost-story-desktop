"""Versioned reusable effect families; no per-spell Python effect branch.

K4 supplies source semantics. An owner-approved recipe binds those facts to this
closed family vocabulary and enters a new immutable installation. Client input
cannot register a recipe, choose code, provide a formula or patch state.
"""
from jsonschema import Draft202012Validator

from .common import require

RECIPE_SCHEMA = {"type": "object", "additionalProperties": False,
    "required": ["family", "version", "delivery", "maximum_range_u", "targets", "count", "sides", "modifier", "flat_modifier", "excludes_types", "source_recipe_key"],
    "properties": {"family": {"const": "restore_hp"}, "version": {"const": "1.0.0"}, "delivery": {"enum": ["spell", "item"]},
        "maximum_range_u": {"type": "integer", "minimum": 0, "maximum": 120000}, "targets": {"enum": ["selected", "selected_or_self"]},
        "count": {"oneOf": [{"const": "selected_slot_level"}, {"type": "integer", "minimum": 1, "maximum": 20}]},
        "sides": {"type": "integer", "enum": [4, 6, 8, 10, 12]}, "modifier": {"enum": ["spell_ability", "none"]},
        "flat_modifier": {"type": "integer", "minimum": -30, "maximum": 30}, "excludes_types": {"type": "array", "items": {"enum": ["undead", "construct"]}, "uniqueItems": True},
        "source_recipe_key": {"type": "string", "minLength": 1}}}


def catalog(base, adopted):
    """Source adapters select a recipe; both names share one running primitive."""
    by_name = {d["display_name"]: d["definition_id"] for d in base.definitions.values()}
    recipe = lambda delivery, reach, count, sides, modifier, flat, key: {
        "family": "restore_hp", "version": "1.0.0", "delivery": delivery, "maximum_range_u": reach,
        "targets": "selected" if delivery == "spell" else "selected_or_self", "count": count, "sides": sides,
        "modifier": modifier, "flat_modifier": flat, "excludes_types": ["undead", "construct"] if delivery == "spell" else [], "source_recipe_key": key}
    result = {
        by_name["治疗真言"]: recipe("spell", 60000, "selected_slot_level", 4, "spell_ability", 0, "healing_word"),
        by_name["疗伤术"]: recipe("spell", 5000, "selected_slot_level", 8, "spell_ability", 0, "source.cure_wounds"),
        "action.item.drink": recipe("item", 0, 2, 4, "none", 2, "healing_potion"),
        "action.item.feed": recipe("item", 5000, 2, 4, "none", 2, "healing_potion"),
    }
    for entry in result.values():
        require(not list(Draft202012Validator(RECIPE_SCHEMA).iter_errors(entry)), "FAMILY_RECIPE", "Closed trusted family recipe required")
    return result


def execute_restore_hp(state, receipt, frame, recipe, provider):
    from .state import roll
    from .effects import heal
    actor = state["actors"][frame["intent"]["actor_id"]]
    count = frame["intent"]["choices"]["spell_slot"]["level"] if recipe["count"] == "selected_slot_level" else recipe["count"]
    modifier = recipe["flat_modifier"]
    if recipe["modifier"] == "spell_ability":
        require(actor["body"]["spell_ability"] is not None, "SPELL_ABILITY", "Trusted spellcasting source is missing")
        modifier += actor["body"]["abilities"][actor["body"]["spell_ability"]]
    notation = f"{count}d{recipe['sides']}{modifier:+d}"
    targets = frame["intent"]["target"].get("entity_ids", [])
    if not targets and recipe["targets"] == "selected_or_self": targets = [frame["intent"]["actor_id"]]
    for target in targets:
        result = roll(state, receipt, frame, "family.restore_hp." + target, "damage_roll", {"method": "dice", "notations": [notation]}, provider)
        heal(state, receipt, frame, target, result["total"])


def extension_interface():
    return {"version": "1.0.0", "family": "restore_hp", "recipe_schema": RECIPE_SCHEMA,
            "primitive_sequence": ["recorded_engine_dice", "unified_healing_and_survival"],
            "registration": "Owner-adopted source recipe -> catalog compiler -> physical new manifest/pin -> load_installation; requests never register code/data",
            "unsupported": "Other effect families require a real closed handler plus tests and a new installation; catalogue presence grants no execution"}
