"""Closed BP-B inputs; arbitrary profile knobs and executable formulas are rejected."""
from jsonschema import Draft202012Validator

ID = {"type": "string", "pattern": r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$"}
TEXT = {"type": "string", "minLength": 1, "maxLength": 2048}
UINT = {"type": "integer", "minimum": 0, "maximum": 9007199254740991}


def obj(properties):
    return {"type": "object", "properties": properties, "required": list(properties), "additionalProperties": False}


def arr(item, *, unique=False):
    return {"type": "array", "items": item, "uniqueItems": unique}


PROFILE = obj({
    "actor_id": ID,
    "classes": {**arr(obj({"class_id": ID, "level": {"type": "integer", "minimum": 1, "maximum": 20},
                           "subclass_id": {"oneOf": [TEXT, {"type": "null"}]}, "source_instance_id": ID})), "minItems": 1, "maxItems": 12},
    "race_id": TEXT, "subrace_id": {"oneOf": [TEXT, {"type": "null"}]},
    "abilities": obj({k: {"type": "integer", "minimum": 1, "maximum": 30} for k in ("str", "dex", "con", "int", "wis", "cha")}),
    "heavy_armor": {"type": "boolean"}, "wearing_armor": {"type": "boolean"}, "using_shield": {"type": "boolean"},
    "legacy_thief_extra_bonus": {"type": "boolean"},
    "effects": arr(obj({"kind": {"enum": ["haste"]}, "effect_instance_id": ID})),
    "items": arr(obj({"item_instance_id": ID, "quantity": UINT,
                      "allowed_definition_ids": {**arr(ID, unique=True), "minItems": 1}})),
    "known_spell_ids": arr(ID, unique=True),
    "attack_roll_method": {"enum": ["d20", "jiaobei"]},
})


def check_profile(profile):
    errors = sorted(Draft202012Validator(PROFILE).iter_errors(profile), key=lambda e: str(e.path))
    if errors:
        from .resources import BudgetError
        raise BudgetError("PROFILE_SHAPE", "; ".join(str(list(e.path)) + ": " + e.message for e in errors[:4]))
    if profile["heavy_armor"] and not profile["wearing_armor"]:
        from .resources import BudgetError
        raise BudgetError("PROFILE_ARMOR", "Heavy armor implies wearing armor")
