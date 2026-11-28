"""Installed-source weapon facts for the two current PCs.

Damage dice, damage type, property words and every range come from the pinned
``equipment5e.json`` bytes.  This module does not carry a second damage table:
the closed vocabularies below only translate source words into the generic 5e
property semantics (reach, thrown/ammunition bands, versatile grip, loading,
heavy) and classify weapons for proficiency.  Unknown source words fail closed.
"""
from functools import lru_cache
import re

from service.combat_rules.bp_b.catalogue import resolve_pointer, value_fingerprint

from .common import require
from .content import read_source_bytes

SOURCE_ID = "equipment5e.json"
SOURCE_PREFIX = "/weapons/"
DAMAGE_TYPES = {"穿刺": "piercing", "挥砍": "slashing", "钝击": "bludgeoning", "力场": "force"}
# PHB weapon categories, used only to answer "is this character proficient?".
# Damage, ranges and properties are never taken from these sets.
SIMPLE_WEAPONS = {
    "徒手打击", "短棒", "匕首", "巨棒", "手斧", "标枪", "轻锤", "硬头锤", "长棍", "镰刀", "矛",
    "轻弩", "飞镖", "短弓", "投石索",
}
MARTIAL_WEAPONS = {
    "战斧", "链枷", "长柄刀", "巨斧", "巨剑", "戟", "骑枪", "长剑", "巨锤", "钉头锤", "长矛",
    "刺剑", "弯刀", "短剑", "三叉戟", "战镐", "战锤", "鞭", "吹箭筒", "手弩", "重弩", "长弓",
    "捕网", "手枪", "滑膛枪",
}
SPECIAL_WEAPONS = {"动力手套"}
# Class source uses this older spelling for the rapier.
NAME_ALIASES = {"细剑": "刺剑"}

_RANGE = re.compile(r"射程(\d+)/(\d+)")
_VERSATILE = re.compile(r"两用（(\d*[dD]\d+)）")
_TRAINING = re.compile(r"具有(.+?)的武器熟练项")


def category(name):
    if name in SIMPLE_WEAPONS: return "simple"
    if name in MARTIAL_WEAPONS: return "martial"
    require(name in SPECIAL_WEAPONS, "WEAPON_SOURCE", "Weapon is not classified for proficiency: " + name)
    return "special"


def parse_props(props):
    """Translate the source property sentence into closed executable facts."""
    result = {"finesse": False, "light": False, "heavy": False, "two_handed": False,
              "reach_u": 5000, "versatile": None, "thrown": None, "ammunition": None,
              "loading": False, "special": False}
    for token in (props or "").replace(" ", "").split("，"):
        token = token.strip()
        if not token or token == "-": continue
        if token == "灵巧": result["finesse"] = True
        elif token == "轻型": result["light"] = True
        elif token == "重型": result["heavy"] = True
        elif token == "双手": result["two_handed"] = True
        elif token == "触及": result["reach_u"] = 10000
        elif token == "装填": result["loading"] = True
        elif token == "特殊": result["special"] = True
        elif token.startswith("两用"):
            match = _VERSATILE.search(token)
            require(match is not None, "WEAPON_SOURCE", "Versatile property has no source die: " + token)
            require(result["versatile"] is None, "WEAPON_SOURCE", "Duplicate versatile property")
            result["versatile"] = match.group(1).lower()
        elif token.startswith("投掷") or token.startswith("弹药"):
            match = _RANGE.search(token)
            require(match is not None, "WEAPON_SOURCE", "Thrown/ammunition property has no source range: " + token)
            key = "thrown" if token.startswith("投掷") else "ammunition"
            require(result[key] is None, "WEAPON_SOURCE", "Duplicate " + key + " property")
            result[key] = {"normal_u": int(match.group(1)) * 1000, "long_u": int(match.group(2)) * 1000}
        else:
            require(False, "WEAPON_SOURCE", "Unknown installed weapon property: " + token)
    return result


def source_weapon(pack, pointer):
    require(isinstance(pointer, str) and pointer.startswith(SOURCE_PREFIX), "WEAPON_SOURCE",
            "PC weapon needs an installed equipment5e.json pointer")
    source = resolve_pointer(read_source_bytes(pack.source_bytes(SOURCE_ID)), pointer)
    require(isinstance(source, dict) and "dice" in source and "dmg_type" in source, "WEAPON_SOURCE",
            "Installed equipment record has no source damage facts")
    return source


def facts(pack, pointer):
    """Source-derived facts; no die or range is supplied by the caller."""
    source = source_weapon(pack, pointer)
    props = parse_props(source.get("props") or "")
    name = pointer.rsplit("/", 1)[-1]
    raw_dice = str(source.get("dice") or "").strip().lower()
    damage_type = DAMAGE_TYPES.get(str(source.get("dmg_type") or "").strip())
    special_kind = "net" if name == "捕网" else "lance" if name == "骑枪" else None
    if special_kind == "net":
        require(raw_dice == "" and damage_type is None and props["special"], "WEAPON_SOURCE",
                "Net must stay the pinned no-damage special thrown weapon")
    else:
        require(bool(raw_dice) and damage_type is not None, "WEAPON_SOURCE",
                "Installed weapon lacks a translatable source damage die/type: " + name)
    require(not (props["ammunition"] and props["thrown"]), "WEAPON_SOURCE",
            "A weapon with both source ammunition and thrown bands is not supported")
    return {"name": name, "source_id": SOURCE_ID, "source_pointer": pointer,
            "source_value_fingerprint": value_fingerprint(source),
            "dice": raw_dice or None, "damage_type": damage_type, "props": props,
            "finesse": props["finesse"], "light": props["light"], "heavy": props["heavy"],
            "two_handed": props["two_handed"] or special_kind == "lance",
            "reach_u": props["reach_u"], "versatile_dice": props["versatile"],
            "thrown": props["thrown"], "ammunition": props["ammunition"], "loading": props["loading"],
            "special": props["special"], "special_kind": special_kind, "category": category(name)}


def equipment_entry(pack, pointer, instance_id, *, grip="one_handed", ammunition_remaining=None,
                    equipped=True, attack_modifier=None):
    """Materialized loadout entry.  Facts are re-read from source on every attack."""
    value = facts(pack, pointer)
    require(grip in ("one_handed", "two_handed"), "WEAPON_GRIP", "Grip must be one_handed or two_handed")
    if grip == "two_handed":
        require(value["versatile_dice"] is not None or value["two_handed"], "WEAPON_GRIP",
                "This source weapon has no two-handed grip")
    if ammunition_remaining is not None:
        require(value["ammunition"] is not None and type(ammunition_remaining) is int and ammunition_remaining >= 0,
                "AMMUNITION_SHAPE", "Only a source ammunition weapon may carry an ammunition counter")
    if attack_modifier is not None:
        require(type(attack_modifier) is int, "WEAPON_SOURCE", "Materialized attack modifier must be an integer")
    entry = {"instance_id": instance_id, "kind": "weapon", "equipped": bool(equipped),
             "source_id": SOURCE_ID, "source_pointer": pointer,
             "source_value_fingerprint": value["source_value_fingerprint"],
             "grip": grip, "ammunition_remaining": ammunition_remaining,
             "dice": value["dice"] or "", "damage_type": value["damage_type"] or "",
             "finesse": value["finesse"], "ranged": value["ammunition"] is not None,
             "reach_u": value["reach_u"]}
    if value["ammunition"] is not None:
        # Explicit policy: only an explicit counter is consumed; otherwise the
        # character carries unlimited mundane ammunition for this weapon.
        entry["ammunition_policy"] = "tracked" if ammunition_remaining is not None else "unlimited_mundane"
    if attack_modifier is not None: entry["attack_modifier"] = attack_modifier
    return entry


def proficiency_bonus(profile):
    level = sum(int(c["level"]) for c in profile["classes"])
    return 2 + (level - 1) // 4


@lru_cache(maxsize=None)
def _class_tokens(pack, class_id):
    source = resolve_pointer(read_source_bytes(pack.source_bytes("classes5e.json")), "/" + class_id)
    text = (source.get("start_prof") or {}).get("weapons") or ""
    return tuple(token.strip() for token in text.split("、") if token.strip())


@lru_cache(maxsize=None)
def _race_tokens(pack, race_id, subrace_id):
    if not subrace_id: return ()
    source = resolve_pointer(read_source_bytes(pack.source_bytes("races5e.json")), "/" + race_id)
    subrace = (source.get("subraces") or {}).get(subrace_id) or {}
    tokens = []
    for feature in subrace.get("features") or ():
        if "武器训练" not in (feature.get("name") or ""): continue
        match = _TRAINING.search(feature.get("desc") or "")
        if match is None: continue
        tokens += [token.strip() for token in re.split(r"[、和]", match.group(1)) if token.strip()]
    return tuple(tokens)


def proficiencies(profile, pack):
    tokens = []
    for c in profile["classes"]: tokens += list(_class_tokens(pack, c["class_id"]))
    tokens += list(_race_tokens(pack, profile.get("race_id"), profile.get("subrace_id")))
    return tuple(dict.fromkeys(tokens))


def proficient(profile, pack, name):
    if name == "徒手打击": return True
    tokens = set(proficiencies(profile, pack))
    accepted = {name} | {alias for alias, target in NAME_ALIASES.items() if target == name}
    if tokens & accepted: return True
    kind = category(name)
    return (kind == "simple" and "简易武器" in tokens) or (kind == "martial" and "军用武器" in tokens)


def attack_ability(value, body):
    abilities = body["abilities"]
    if value["ammunition"] is not None: return abilities["dex"]
    if value["finesse"]: return max(abilities["str"], abilities["dex"])
    return abilities["str"]


def heavy_disadvantage(profile, value, mode):
    if not value["heavy"]: return False
    scores = profile["abilities"]
    return scores.get("dex", 0) < 13 if mode == "ranged" else scores.get("str", 0) < 13
