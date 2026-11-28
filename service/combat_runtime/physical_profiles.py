"""Explicit installed standing envelopes, independent of movement abilities.

The approved author files select collision approximations for actual source
races/creatures. They do not grant squeezing, flight, swimming or Jump.
"""
import json
from pathlib import Path

from service.combat_rules.bp_b.catalogue import resolve_pointer, value_fingerprint, byte_fingerprint

from .common import require
from .content import read_source_bytes


DIRECTORY = Path(__file__).resolve().parents[1] / "combat_content/source_recipes/templates/physical-profiles"
SOURCE_FILES = {"pc": DIRECTORY / "pc-race-body-v2.json", "creature": DIRECTORY / "stormwreck-body-v1.json"}
PC_APPROVED_BYTES = "sha256:ce3304edcec7ab0ea4ce2f3801d0d9a37e0f055fa3d1ec6b5c766b398b4eed73"


def capture():
    raw = {kind: path.read_bytes() for kind, path in SOURCE_FILES.items()}
    require(byte_fingerprint(raw["pc"]) == PC_APPROVED_BYTES, "PHYSICAL_SOURCE",
            "PC body selections differ from the explicitly approved v2 bytes")
    return {"format_version": "1.0.0", "source_fingerprints": {k: byte_fingerprint(v) for k, v in raw.items()},
            "documents": {k: json.loads(v.decode("utf-8-sig")) for k, v in raw.items()}}


def _template(kind, row, pack, source_pointer):
    standing = row.get("standing")
    require(isinstance(standing, dict) and all(type(standing.get(k)) is int and standing[k] > 0
            for k in ("radius_u", "height_u")), "PHYSICAL_CHOICE_REQUIRED",
            "This source needs an explicit trusted standing-size choice")
    source_hash = pack.physical_profiles["source_fingerprints"][kind]
    return {"template_id": "runtime.body." + kind + "." + row["editorial_body_profile_key"] + ".standing",
            "source_reference": str(SOURCE_FILES[kind].name) + "#" + source_pointer,
            "source_fingerprint": source_hash,
            "radius_u": standing["radius_u"], "height_u": standing["height_u"],
            # This map slice exposes ordinary walking. Zero means the body
            # adapter has not supplied the separate Jump/fall capability model.
            "maximum_jump_distance_u": 0, "maximum_jump_rise_u": 0, "maximum_safe_fall_u": 0,
            "capability_scope": "standing_envelope_only; selected_jump_and_fall_adapter_pending"}


def pc_template(profile, pack):
    document = pack.physical_profiles["documents"]["pc"]
    row = next((r for r in document["selections"] if r["source_race_id"] == profile["race_id"]), None)
    require(row is not None, "PHYSICAL_SOURCE", "No installed explicit PC race envelope")
    pointer = row["source_race_pointer"]
    subrace = profile.get("subrace_id")
    if subrace:
        selected = next((r for r in row.get("subrace_selections", []) if r["source_subrace_id"] == subrace), None)
        require(selected is not None and selected["editorial_body_profile_key"] == row["editorial_body_profile_key"],
                "PHYSICAL_CHOICE_REQUIRED", "Subrace needs its explicit installed standing profile")
        pointer = selected["source_subrace_pointer"]
    ref = document["source_refs"][pointer]
    actual = read_source_bytes(pack.source_bytes(ref["source_path"]))
    require(value_fingerprint(resolve_pointer(actual, pointer)) == ref["value_fingerprint"],
            "PHYSICAL_SOURCE", "Body source no longer matches the selected installed race")
    return _template("pc", row, pack, pointer)


def creature_template(name, pack):
    document = pack.physical_profiles["documents"]["creature"]
    row = next((r for r in document["selections"] if r["template_label"] == name), None)
    require(row is not None, "PHYSICAL_SOURCE", "Creature needs its explicit installed standing envelope")
    return _template("creature", row, pack, name)
