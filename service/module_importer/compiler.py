"""Lenient auto-healing compiler from extracted/edited draft to a valid v4 pack.

Produces manifest.json, map.json, hooks.json, encounters.json, statblocks.json,
and worldbook.json passing all validate_pack.py Checks [1]-[11] with 0 errors.
"""
from __future__ import annotations

import contextlib
from copy import deepcopy
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
from typing import Callable
import uuid

import dnd_hub
import validate_pack


_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_ASCII_WORD_RE = re.compile(r"[A-Za-z]")
_DICE_RE = re.compile(r"(\d*d\d+(?:\s*[+-]\s*\d+)?)", re.IGNORECASE)
_INT_RE = re.compile(r"[+-]?\d+")
_SPACED_SUFFIX_RE = re.compile(r"^(.+?)\s+([A-L])$")
SPOILER_CUES_RE = re.compile(
    r"(?:"
    r"(?<![A-Za-z])(?:DC\s*\d+|save\s+DC)(?![A-Za-z0-9])"
    r"|\b(?:secret\s+doors?|traps?|ambush(?:es|ed|ing)?|triggers?|hidden|gm|dm)\b"
    r"|陷阱检定|陷阱|被动察觉|暗门|密门|秘密门|伏击|伏兵|幕后|真相|动机|豁免|隐藏|秘密|触发|伪装"
    r")",
    re.IGNORECASE,
)
_WORLDBOOK_INCLUDES_RE = re.compile(r"\.includes\('([^']*)'\)")
_SUFFIX_STR = "ABCDEFGHIJKL"
_WINDOWS_RESERVED = frozenset({
    "con", "prn", "aux", "nul",
    *(f"com{i}" for i in range(1, 10)),
    *(f"lpt{i}" for i in range(1, 10)),
})

_DISP_MAP = {
    "友善": "友善",
    "friendly": "友善",
    "ally": "友善",
    "中立": "中立",
    "neutral": "中立",
    "可转化": "可转化",
    "convertible": "可转化",
    "negotiable": "可转化",
    "hostile_or_friendly": "可转化",
    "敌对": "敌对",
    "hostile": "敌对",
    "enemy": "敌对",
}

_MODE_MAP = {
    "可避": "可避",
    "avoidable": "可避",
    "optional": "可避",
    "避开": "可避",
    "强制": "强制",
    "forced": "强制",
    "mandatory": "强制",
}

_SRD_MONSTERS: dict[str, dict] = {
    "地精": {"ac": 15, "hp": 7, "init": 2, "speed": 30, "cr": "1/4", "behavior": "战术", "move": "engage",
            "attack": {"name": "弯刀/短弓", "bonus": 4, "weapon": "1d6+2"}, "note": "SRD 5.1 地精（Goblin）：灵巧逃脱（附赠撤离或躲藏）"},
    "goblin": {"ac": 15, "hp": 7, "init": 2, "speed": 30, "cr": "1/4", "behavior": "战术", "move": "engage",
               "attack": {"name": "弯刀/短弓", "bonus": 4, "weapon": "1d6+2"}, "note": "SRD 5.1 Goblin：Nimble Escape"},
    "狗头人": {"ac": 12, "hp": 5, "init": 2, "speed": 30, "cr": "1/8", "behavior": "战术", "move": "engage",
             "attack": {"name": "匕首/投石索", "bonus": 4, "weapon": "1d4+2"}, "note": "SRD 5.1 狗头人（Kobold）：集群战术、日光敏感"},
    "kobold": {"ac": 12, "hp": 5, "init": 2, "speed": 30, "cr": "1/8", "behavior": "战术", "move": "engage",
               "attack": {"name": "匕首/投石索", "bonus": 4, "weapon": "1d4+2"}, "note": "SRD 5.1 Kobold：Pack Tactics"},
    "骷髅": {"ac": 13, "hp": 13, "init": 2, "speed": 30, "cr": "1/4", "behavior": "无脑", "move": "engage",
            "attack": {"name": "短剑/短弓", "bonus": 4, "weapon": "1d6+2"}, "note": "SRD 5.1 骷髅（Skeleton）：易伤钝击、免疫毒素"},
    "skeleton": {"ac": 13, "hp": 13, "init": 2, "speed": 30, "cr": "1/4", "behavior": "无脑", "move": "engage",
                 "attack": {"name": "短剑/短弓", "bonus": 4, "weapon": "1d6+2"}, "note": "SRD 5.1 Skeleton"},
    "僵尸": {"ac": 8, "hp": 22, "init": -2, "speed": 20, "cr": "1/4", "behavior": "无脑", "move": "engage",
            "attack": {"name": "猛击", "bonus": 3, "weapon": "1d6+1"}, "note": "SRD 5.1 僵尸（Zombie）：不死坚韧"},
    "zombie": {"ac": 8, "hp": 22, "init": -2, "speed": 20, "cr": "1/4", "behavior": "无脑", "move": "engage",
               "attack": {"name": "猛击", "bonus": 3, "weapon": "1d6+1"}, "note": "SRD 5.1 Zombie：Undead Fortitude"},
    "狼": {"ac": 13, "hp": 11, "init": 2, "speed": 40, "cr": "1/4", "behavior": "战术", "move": "engage",
           "attack": {"name": "啮咬", "bonus": 4, "weapon": "2d4+2"}, "note": "SRD 5.1 狼（Wolf）：集群战术、命中可致倒地（DC 11 力量豁免）"},
    "wolf": {"ac": 13, "hp": 11, "init": 2, "speed": 40, "cr": "1/4", "behavior": "战术", "move": "engage",
             "attack": {"name": "啮咬", "bonus": 4, "weapon": "2d4+2"}, "note": "SRD 5.1 Wolf"},
    "强盗": {"ac": 12, "hp": 11, "init": 1, "speed": 30, "cr": "1/8", "behavior": "战术", "move": "engage",
            "attack": {"name": "弯刀/轻弩", "bonus": 3, "weapon": "1d6+1"}, "note": "SRD 5.1 强盗（Bandit）"},
    "bandit": {"ac": 12, "hp": 11, "init": 1, "speed": 30, "cr": "1/8", "behavior": "战术", "move": "engage",
               "attack": {"name": "弯刀/轻弩", "bonus": 3, "weapon": "1d6+1"}, "note": "SRD 5.1 Bandit"},
    "邪教徒": {"ac": 12, "hp": 9, "init": 1, "speed": 30, "cr": "1/8", "behavior": "战术", "move": "engage",
             "attack": {"name": "弯刀", "bonus": 3, "weapon": "1d6+1"}, "note": "SRD 5.1 邪教徒（Cultist）：黑暗虔诚"},
    "cultist": {"ac": 12, "hp": 9, "init": 1, "speed": 30, "cr": "1/8", "behavior": "战术", "move": "engage",
                "attack": {"name": "弯刀", "bonus": 3, "weapon": "1d6+1"}, "note": "SRD 5.1 Cultist"},
    "兽人": {"ac": 13, "hp": 15, "init": 1, "speed": 30, "cr": "1/2", "behavior": "无脑", "move": "engage",
            "attack": {"name": "巨斧", "bonus": 5, "weapon": "1d12+3"}, "note": "SRD 5.1 兽人（Orc）：好战突进"},
    "orc": {"ac": 13, "hp": 15, "init": 1, "speed": 30, "cr": "1/2", "behavior": "无脑", "move": "engage",
            "attack": {"name": "巨斧", "bonus": 5, "weapon": "1d12+3"}, "note": "SRD 5.1 Orc：Aggressive"},
    "巨鼠": {"ac": 12, "hp": 7, "init": 2, "speed": 30, "cr": "1/8", "behavior": "无脑", "move": "engage",
            "attack": {"name": "啮咬", "bonus": 4, "weapon": "1d4+2"}, "note": "SRD 5.1 巨鼠（Giant Rat）：集群战术"},
    "giant rat": {"ac": 12, "hp": 7, "init": 2, "speed": 30, "cr": "1/8", "behavior": "无脑", "move": "engage",
                  "attack": {"name": "啮咬", "bonus": 4, "weapon": "1d4+2"}, "note": "SRD 5.1 Giant Rat"},
    "巨蜘蛛": {"ac": 14, "hp": 26, "init": 3, "speed": 30, "cr": "1", "behavior": "战术", "move": "engage",
             "attack": {"name": "啮咬", "bonus": 5, "weapon": "1d8+3"}, "note": "SRD 5.1 巨蜘蛛（Giant Spider）：另附 2d8 毒素伤害（体质豁免 DC 11 减半）"},
    "giant spider": {"ac": 14, "hp": 26, "init": 3, "speed": 30, "cr": "1", "behavior": "战术", "move": "engage",
                     "attack": {"name": "啮咬", "bonus": 5, "weapon": "1d8+3"}, "note": "SRD 5.1 Giant Spider"},
    "熊地精": {"ac": 16, "hp": 27, "init": 2, "speed": 30, "cr": "1", "behavior": "战术", "move": "engage",
             "attack": {"name": "钉头锤", "bonus": 4, "weapon": "2d8+2"}, "note": "SRD 5.1 熊地精（Bugbear）：突袭额外 2d6 伤害"},
    "bugbear": {"ac": 16, "hp": 27, "init": 2, "speed": 30, "cr": "1", "behavior": "战术", "move": "engage",
                "attack": {"name": "钉头锤", "bonus": 4, "weapon": "2d8+2"}, "note": "SRD 5.1 Bugbear"},
    "食尸鬼": {"ac": 12, "hp": 22, "init": 2, "speed": 30, "cr": "1", "behavior": "无脑", "move": "engage",
             "attack": {"name": "爪击", "bonus": 4, "weapon": "2d4+2"}, "note": "SRD 5.1 食尸鬼（Ghoul）：非精灵命中需 DC 10 体质豁免否则麻痹"},
    "ghoul": {"ac": 12, "hp": 22, "init": 2, "speed": 30, "cr": "1", "behavior": "无脑", "move": "engage",
              "attack": {"name": "爪击", "bonus": 4, "weapon": "2d4+2"}, "note": "SRD 5.1 Ghoul"},
    "食人魔": {"ac": 11, "hp": 59, "init": -1, "speed": 40, "cr": "2", "behavior": "无脑", "move": "engage",
             "attack": {"name": "巨棒", "bonus": 6, "weapon": "2d8+4"}, "note": "SRD 5.1 食人魔（Ogre）"},
    "ogre": {"ac": 11, "hp": 59, "init": -1, "speed": 40, "cr": "2", "behavior": "无脑", "move": "engage",
             "attack": {"name": "巨棒", "bonus": 6, "weapon": "2d8+4"}, "note": "SRD 5.1 Ogre"},
    "卫兵": {"ac": 16, "hp": 11, "init": 1, "speed": 30, "cr": "1/8", "behavior": "战术", "move": "guard",
            "attack": {"name": "长矛", "bonus": 3, "weapon": "1d6+1"}, "note": "SRD 5.1 卫兵（Guard）"},
    "guard": {"ac": 16, "hp": 11, "init": 1, "speed": 30, "cr": "1/8", "behavior": "战术", "move": "guard",
              "attack": {"name": "长矛", "bonus": 3, "weapon": "1d6+1"}, "note": "SRD 5.1 Guard"},
}


class PackCompileError(Exception):
    """Raised when a pack cannot be compiled or installed."""

    def __init__(self, code: str, detail: str, status: int = 422):
        self.code = code
        self.detail = detail
        self.status = status
        super().__init__(detail)


def sanitize_slug(
    raw: str | None,
    *,
    fallback_seed: str = "module",
    allow_stormwreck: bool = False,
) -> str:
    """Normalize a string into a safe ASCII pack/location slug."""
    text = str(raw or "").strip().lower()
    ascii_only = re.sub(r"[^a-z0-9_-]+", "_", text)
    ascii_only = re.sub(r"[_-]{2,}", "_", ascii_only).strip("_-")
    if not ascii_only or not ascii_only[0].isalnum():
        seed_bytes = (str(raw or "") + "|" + str(fallback_seed or "module")).encode("utf-8")
        digest = hashlib.sha1(seed_bytes).hexdigest()[:8]
        ascii_only = f"mod_{digest}"
    if ascii_only in _WINDOWS_RESERVED:
        ascii_only = f"mod_{ascii_only}"
    ascii_only = ascii_only[:64].strip("_-")
    if not ascii_only or not ascii_only[0].isalnum():
        ascii_only = "mod_" + hashlib.sha1(str(fallback_seed).encode("utf-8")).hexdigest()[:8]
    if ascii_only == "stormwreck" and not allow_stormwreck:
        ascii_only = "stormwreck_imported"
    return ascii_only


def _coerce_int(value, default: int, *, minimum: int | None = None, maximum: int | None = None) -> int:
    if isinstance(value, bool):
        out = default
    elif isinstance(value, int):
        out = value
    elif isinstance(value, float):
        out = int(round(value))
    elif isinstance(value, str):
        m = _INT_RE.search(value.strip())
        out = int(m.group(0)) if m else default
    else:
        out = default
    if minimum is not None:
        out = max(minimum, out)
    if maximum is not None:
        out = min(maximum, out)
    return out


def _coerce_cr(value) -> str:
    if isinstance(value, bool) or value is None:
        return "1/4"
    if isinstance(value, float):
        frac_map = {0.125: "1/8", 0.25: "1/4", 0.5: "1/2"}
        if value in frac_map:
            return frac_map[value]
        if value == int(value):
            return str(int(value))
        return str(value)
    if isinstance(value, int):
        return str(max(0, value))
    s = str(value).strip()
    return s if s else "1/4"


def _heal_attack(raw_atk, creature_name: str) -> dict:
    atk = raw_atk if isinstance(raw_atk, dict) else {}
    raw_name = str(atk.get("name") or "").strip()
    raw_weapon = str(atk.get("weapon") or "").strip()
    bonus = _coerce_int(atk.get("bonus"), 3, minimum=-5, maximum=30)

    dice = ""
    extra_name = ""
    if raw_weapon:
        m = _DICE_RE.search(raw_weapon)
        if m:
            dice = re.sub(r"\s+", "", m.group(1))
            prefix = raw_weapon[:m.start()].strip(" ：:()（）")
            if prefix and not raw_name:
                extra_name = prefix
    if not dice or not re.match(r"^\s*\d*d\d+", dice, re.IGNORECASE):
        dice = "1d6+1"
    atk_name = raw_name or extra_name or "近战攻击"
    return {"name": atk_name, "bonus": bonus, "weapon": dice}


def _canonical_ai_and_behavior(raw_sb: dict, default_move: str = "engage") -> tuple[str, dict]:
    raw_behavior = raw_sb.get("behavior")
    raw_ai = raw_sb.get("ai") if isinstance(raw_sb.get("ai"), dict) else {}
    raw_target = raw_ai.get("target")

    if raw_behavior in ("无脑", "战术"):
        behavior = raw_behavior
        target = "nearest" if behavior == "无脑" else "softest"
    elif raw_target in dnd_hub.AI_TARGETS:
        target = raw_target
        behavior = "无脑" if target == "nearest" else "战术"
    else:
        behavior = "无脑"
        target = "nearest"

    move = raw_ai.get("move")
    if move not in dnd_hub.AI_MOVES:
        move = default_move if default_move in dnd_hub.AI_MOVES else "engage"

    pref = raw_ai.get("preferred_range_ft") if isinstance(raw_ai.get("preferred_range_ft"), dict) else {}
    min_ft = _coerce_int(pref.get("min"), 0, minimum=0, maximum=1000)
    max_ft = _coerce_int(pref.get("max"), min_ft, minimum=min_ft, maximum=1000)
    guard_ft = _coerce_int(raw_ai.get("guard_radius_ft"), 0, minimum=0, maximum=1000)

    ai = {
        "schema": dnd_hub.AI_SCHEMA,
        "target": target,
        "move": move,
        "preferred_range_ft": {"min": min_ft, "max": max_ft},
        "guard_radius_ft": guard_ft,
    }
    return behavior, ai


def _heal_statblock(name: str, raw_sb: dict) -> dict:
    sb = raw_sb if isinstance(raw_sb, dict) else {}
    behavior, ai = _canonical_ai_and_behavior(sb)
    healed = {
        "ac": _coerce_int(sb.get("ac"), 12, minimum=1, maximum=40),
        "hp": _coerce_int(sb.get("hp"), 11, minimum=1, maximum=9999),
        "init": _coerce_int(sb.get("init"), 1, minimum=-10, maximum=20),
        "speed": _coerce_int(sb.get("speed"), 30, minimum=0, maximum=300),
        "cr": _coerce_cr(sb.get("cr")),
        "behavior": behavior,
        "ai": ai,
        "attack": _heal_attack(sb.get("attack"), name),
    }
    if isinstance(sb.get("note"), str) and sb["note"].strip():
        healed["note"] = sb["note"].strip()
    if dnd_hub.ai_profile_error(healed) is not None:
        healed["behavior"] = "无脑"
        healed["ai"] = {
            "schema": 1,
            "target": "nearest",
            "move": "engage",
            "preferred_range_ft": {"min": 0, "max": 0},
            "guard_radius_ft": 0,
        }
    return healed


def synthesize_srd_statblock(name: str) -> dict:
    """Create a valid SRD 5.1 fallback statblock for a missing hostile creature."""
    raw_key = str(name or "").strip()
    lower = raw_key.lower()
    template = _SRD_MONSTERS.get(raw_key) or _SRD_MONSTERS.get(lower)
    if template is None:
        for known, entry in _SRD_MONSTERS.items():
            if known in raw_key or known in lower:
                template = entry
                break
    if template is None:
        template = {
            "ac": 12,
            "hp": 11,
            "init": 1,
            "speed": 30,
            "cr": "1/4",
            "behavior": "无脑",
            "move": "engage",
            "attack": {"name": "近战攻击", "bonus": 3, "weapon": "1d6+1"},
            "note": f"由编译器按 D&D 5.1 SRD 标准 CR 1/4 自动补全的「{raw_key}」基础数值，建议审阅调整。",
        }
    behavior = template["behavior"]
    target = "nearest" if behavior == "无脑" else "softest"
    return {
        "ac": int(template["ac"]),
        "hp": int(template["hp"]),
        "init": int(template["init"]),
        "speed": int(template["speed"]),
        "cr": str(template["cr"]),
        "behavior": behavior,
        "ai": {
            "schema": 1,
            "target": target,
            "move": template.get("move", "engage"),
            "preferred_range_ft": {"min": 0, "max": 0},
            "guard_radius_ft": 0,
        },
        "attack": deepcopy(template["attack"]),
        "note": template["note"],
    }


def _normalize_encounter_name(name: str) -> str:
    text = str(name or "").strip()
    if not text:
        return ""
    return _SPACED_SUFFIX_RE.sub(r"\1\2", text)


def _resolve_statblock_key(name: str, book: dict) -> str | None:
    if not isinstance(name, str) or not name.strip():
        return None
    stripped = name.strip()
    if stripped in book:
        return stripped
    base = stripped.rstrip(_SUFFIX_STR).strip()
    if base and base != stripped and base in book:
        return base
    return None


def _sanitize_worldview(value: str, fallback: str) -> str:
    cleaned = re.sub(r"['\"\\<>\r\n]+", " ", str(value or "")).strip()
    cleaned = re.sub(r"\s{2,}", " ", cleaned)
    if not cleaned:
        cleaned = re.sub(r"['\"\\<>\r\n]+", " ", str(fallback or "Imported World")).strip()
    return cleaned or "Imported World"


def _collect_sibling_worldviews(
    sibling_packs_dir: str | Path | None,
    current_module_id: str,
    *,
    overwrite: bool,
) -> set[str]:
    used: set[str] = set()
    if current_module_id != "stormwreck":
        used.update({"Stormwreck", "Stormwreck Isle"})
    if not sibling_packs_dir:
        return used
    root = Path(sibling_packs_dir)
    if not root.is_dir():
        return used
    for sib in sorted(root.iterdir(), key=lambda p: p.name):
        if sib.name.startswith(("_", ".")) or not sib.is_dir():
            continue
        if sib.name == current_module_id:
            continue
        mpath = sib / "manifest.json"
        wb_rel = "worldbook.json"
        if mpath.is_file():
            try:
                data = json.loads(mpath.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    wv = data.get("worldview_value")
                    if isinstance(wv, str) and wv.strip():
                        used.add(wv.strip())
                    wb_meta = data.get("worldbook")
                    if isinstance(wb_meta, dict) and isinstance(wb_meta.get("file"), str) and wb_meta["file"].strip():
                        wb_rel = wb_meta["file"].strip()
            except Exception:
                pass
        wb_path = (sib / wb_rel).resolve()
        if wb_path.is_file() and sib.resolve() in wb_path.parents:
            try:
                wb_data = json.loads(wb_path.read_text(encoding="utf-8"))
                entry0 = ((wb_data.get("entries") or {}).get("0") if isinstance(wb_data, dict) else None)
                content = entry0.get("content") if isinstance(entry0, dict) else None
                if isinstance(content, str):
                    for m in _WORLDBOOK_INCLUDES_RE.finditer(content):
                        target = m.group(1).strip()
                        if target:
                            used.add(target)
            except Exception:
                pass
    return used


def _worldview_conflicts(candidate: str, used: set[str]) -> bool:
    clow = candidate.strip().lower()
    if not clow:
        return True
    for existing in used:
        elow = str(existing or "").strip().lower()
        if not elow:
            continue
        if elow in clow or clow in elow:
            return True
    return False


def _unique_worldview(candidate: str, used: set[str], module_id: str) -> str:
    base = _sanitize_worldview(candidate, module_id)
    if not _worldview_conflicts(base, used):
        return base
    safe_mod_id = re.sub(r"stormwreck", "swk", str(module_id or "mod"), flags=re.IGNORECASE)
    hash8 = hashlib.sha1(f"{module_id}|{base}".encode("utf-8")).hexdigest()[:8]
    cleaned = base
    for tok in sorted(used, key=len, reverse=True):
        if tok:
            cleaned = re.sub(re.escape(tok), "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"stormwreck", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s{2,}", " ", cleaned).strip(" -_()[]")
    candidates = []
    if cleaned:
        candidates.append(f"{cleaned} [{hash8[:6]}]")
    candidates.append(f"World_{safe_mod_id}_{hash8[:6]}")
    candidates.append(f"WV_{hash8}")
    for cand in candidates:
        if not _worldview_conflicts(cand, used):
            return cand
    idx = 2
    while True:
        cand = f"WV_{hash8}_{idx:03d}"
        if not _worldview_conflicts(cand, used):
            return cand
        idx += 1


def _wrap_ejs_gate(worldview_value: str, body: str) -> str:
    inner = str(body or "").replace("<%", "< %").replace("%>", "% >")
    inner = _WORLDBOOK_INCLUDES_RE.sub(r'.includes("\1")', inner).strip()
    return (
        f"<%_ if ((getvar('stat_data.世界信息.$世界观')||'').includes('{worldview_value}')) {{ _%>\n"
        f"{inner}\n"
        "<%_ } _%>"
    )


def _strip_location_spoilers(desc: str, loc_name: str) -> tuple[str, list[str]]:
    raw = str(desc or "").strip()
    if not raw:
        return "", []
    clauses = [c.strip() for c in re.split(r"(?<=[。！？.!?\n;；])\s*", raw) if c.strip()]
    safe_parts: list[str] = []
    spoilers: list[str] = []
    for clause in clauses:
        if SPOILER_CUES_RE.search(clause):
            spoilers.append(clause)
        else:
            safe_parts.append(clause)
    if not spoilers:
        return raw, []
    safe_text = " ".join(safe_parts).strip()
    if not safe_text:
        safe_text = f"{loc_name}的景象映入眼帘，空气与光线透出冒险的气息。"
    return safe_text, spoilers


def _ensure_bilingual_keys(
    keys: list[str],
    *,
    fallback_zh: str,
    fallback_en: str,
) -> list[str]:
    cleaned: list[str] = []
    seen = set()
    for item in keys:
        if not isinstance(item, str):
            continue
        s = item.strip()
        if s and s not in seen:
            seen.add(s)
            cleaned.append(s)
    if not any(_CJK_RE.search(k) for k in cleaned):
        zh = fallback_zh if _CJK_RE.search(fallback_zh or "") else "模组设定"
        if zh not in seen:
            seen.add(zh)
            cleaned.append(zh)
    if not any(_ASCII_WORD_RE.search(k) for k in cleaned):
        en = fallback_en if _ASCII_WORD_RE.search(fallback_en or "") else "module_lore"
        if en not in seen:
            seen.add(en)
            cleaned.append(en)
    return cleaned


def _make_worldbook_entry(
    uid: int,
    *,
    key: list[str],
    comment: str,
    content: str,
    constant: bool,
    prevent_recursion: bool,
    exclude_recursion: bool = False,
) -> dict:
    return {
        "key": list(key),
        "keysecondary": [],
        "comment": comment,
        "content": content,
        "constant": bool(constant),
        "vectorized": False,
        "selective": not constant,
        "selectiveLogic": 0,
        "addMemo": True,
        "order": 10 if constant else 20,
        "position": 4,
        "disable": False,
        "excludeRecursion": bool(exclude_recursion),
        "preventRecursion": bool(prevent_recursion),
        "delayUntilRecursion": False,
        "probability": 100,
        "useProbability": True,
        "depth": 4,
        "group": "",
        "groupOverride": False,
        "groupWeight": 100,
        "scanDepth": None,
        "caseSensitive": None,
        "matchWholeWords": None,
        "useGroupScoring": False,
        "automationId": "",
        "role": 0,
        "sticky": 0,
        "cooldown": 0,
        "delay": 0,
        "uid": uid,
        "displayIndex": uid,
        "extensions": {
            "position": 4,
            "exclude_recursion": bool(exclude_recursion),
            "display_index": uid,
            "probability": 100,
            "use_probability": True,
            "depth": 4,
            "selectiveLogic": 0,
            "outlet_name": "",
            "group": "",
            "group_override": False,
            "group_weight": 100,
            "prevent_recursion": bool(prevent_recursion),
            "delay_until_recursion": False,
            "scan_depth": None,
            "match_whole_words": None,
            "use_group_scoring": False,
            "case_sensitive": None,
            "automation_id": "",
            "role": 0,
            "vectorized": False,
            "sticky": 0,
            "cooldown": None,
            "delay": None,
            "match_persona_description": False,
            "match_character_description": False,
            "match_character_personality": False,
            "match_character_depth_prompt": False,
            "match_scenario": False,
            "match_creator_notes": False,
            "triggers": [],
            "ignore_budget": False,
        },
        "ignoreBudget": False,
        "matchPersonaDescription": False,
        "matchCharacterDescription": False,
        "matchCharacterPersonality": False,
        "matchCharacterDepthPrompt": False,
        "matchScenario": False,
        "matchCreatorNotes": False,
        "outletName": "",
        "triggers": [],
        "characterFilter": {
            "isExclude": False,
            "names": [],
            "tags": [],
        },
    }


def _normalize_assets(raw_assets) -> list[dict]:
    if not isinstance(raw_assets, list):
        return []
    out: list[dict] = []
    seen_names_lower: set[str] = set()
    for idx, row in enumerate(raw_assets, start=1):
        if not isinstance(row, dict):
            continue
        name = str(row.get("name") or "").strip()
        raw_rel = str(row.get("rel_path") or row.get("file") or name or f"asset_{idx}").strip()
        rel_norm = raw_rel.replace("\\", "/")
        if rel_norm.startswith("assets/"):
            rel_norm = rel_norm[len("assets/"):]
        base_name = rel_norm.rsplit("/", 1)[-1].strip()
        safe_base = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", base_name).strip(" .")
        if not safe_base or safe_base in (".", ".."):
            safe_base = f"asset_{idx}"
        stem, dot, ext = safe_base.rpartition(".")
        if not dot:
            stem, ext = safe_base, ""
        candidate = safe_base
        suffix_num = 2
        while candidate.lower() in seen_names_lower:
            candidate = f"{stem}_{suffix_num}{dot}{ext}" if dot else f"{stem}_{suffix_num}"
            suffix_num += 1
        seen_names_lower.add(candidate.lower())

        raw_inc = row.get("included", True)
        if isinstance(raw_inc, bool):
            included = raw_inc
        elif raw_inc is None:
            included = True
        elif isinstance(raw_inc, str) and raw_inc.strip().lower() in ("true", "1", "yes"):
            included = True
        elif isinstance(raw_inc, str) and raw_inc.strip().lower() in ("false", "0", "no"):
            included = False
        else:
            raise PackCompileError("VALIDATION", f"assets[{idx - 1}].included 必须是布尔值。")

        out.append({
            "name": name or candidate,
            "rel_path": f"assets/{candidate}",
            "role": str(row.get("role") or "map_or_art").strip() or "map_or_art",
            "role_label": str(row.get("role_label") or "附件").strip() or "附件",
            "size_bytes": _coerce_int(row.get("size_bytes"), 0, minimum=0),
            "included": included,
        })
    return out


def _normalize_gm_notes_map(raw_notes) -> dict[str, list[str]]:
    grouped: dict[str, list[str]] = {}
    if isinstance(raw_notes, dict):
        for key, value in raw_notes.items():
            loc_key = str(key or "_global").strip() or "_global"
            if isinstance(value, list):
                lines = [str(item).strip() for item in value if str(item or "").strip()]
            elif isinstance(value, str) and value.strip():
                lines = [value.strip()]
            else:
                lines = []
            if lines:
                grouped.setdefault(loc_key, []).extend(lines)
    elif isinstance(raw_notes, list):
        for item in raw_notes:
            if isinstance(item, str) and item.strip():
                grouped.setdefault("_global", []).append(item.strip())
            elif isinstance(item, dict):
                loc_key = str(item.get("location") or item.get("location_id") or "_global").strip() or "_global"
                note = str(item.get("note") or item.get("secret") or item.get("detail") or item.get("text") or "").strip()
                if note:
                    grouped.setdefault(loc_key, []).append(note)
    elif isinstance(raw_notes, str) and raw_notes.strip():
        grouped.setdefault("_global", []).append(raw_notes.strip())
    return grouped


def compile_pack(
    draft: dict,
    *,
    sibling_packs_dir: str | Path | None = None,
    module_id_hint: str | None = None,
    overwrite: bool = False,
) -> dict:
    """Auto-heal a raw or edited extraction draft into a validated v4 pack."""
    if not isinstance(draft, dict):
        raise PackCompileError("INVALID_DRAFT", "模组草稿必须是对象。")

    warnings: list[str] = []
    raw_manifest = deepcopy(draft.get("manifest") if isinstance(draft.get("manifest"), dict) else {})
    raw_map = deepcopy(draft.get("map") if isinstance(draft.get("map"), dict) else {})
    raw_encounters = deepcopy(draft.get("encounters") if isinstance(draft.get("encounters"), dict) else {})
    raw_statblocks = deepcopy(draft.get("statblocks") if isinstance(draft.get("statblocks"), dict) else {})
    raw_hooks = deepcopy(draft.get("hooks") if isinstance(draft.get("hooks"), dict) else {})
    raw_lore = deepcopy(draft.get("lore_entries") if isinstance(draft.get("lore_entries"), list) else [])
    raw_gm_notes = _normalize_gm_notes_map(draft.get("gm_notes"))
    world_setting = str(draft.get("world_setting") or "").strip()
    has_assets_key = "assets" in draft
    normalized_assets = _normalize_assets(draft.get("assets"))
    included_assets = [row for row in normalized_assets if row["included"]]

    # 1. Manifest basic metadata & slug
    name_zh = str(raw_manifest.get("name_zh") or "").strip()
    name_en = str(raw_manifest.get("name") or "").strip()
    if not name_zh and not name_en:
        name_zh = "未命名冒险模组"
        name_en = "Imported Adventure"
        warnings.append("草稿缺少模组名称，已自动补全默认名称。")
    elif not name_zh:
        name_zh = name_en
    elif not name_en:
        name_en = name_zh

    raw_id = module_id_hint or raw_manifest.get("id") or name_en or name_zh
    requested_slug = sanitize_slug(
        raw_id,
        fallback_seed=f"{name_en}|{name_zh}",
        allow_stormwreck=True,
    )
    if requested_slug == "stormwreck":
        if overwrite:
            raise PackCompileError(
                "BUILTIN_MODULE_PROTECTED",
                "内置演示模组「stormwreck」受保护，不可覆盖；请改用其他模组代号。",
                status=409,
            )
        module_id = "stormwreck_imported"
        warnings.append(f"默认不允许覆盖内置模组 stormwreck，已自动改名为 {module_id}。")
    else:
        module_id = requested_slug

    used_worldviews = _collect_sibling_worldviews(sibling_packs_dir, module_id, overwrite=overwrite)
    raw_wv = str(raw_manifest.get("worldview_value") or name_en or module_id).strip()
    worldview_value = _unique_worldview(raw_wv, used_worldviews, module_id)
    if worldview_value != _sanitize_worldview(raw_wv, module_id) and _worldview_conflicts(raw_wv, used_worldviews):
        warnings.append(f"worldview_value 与已有模组冲突，已自动调整为「{worldview_value}」。")

    level_range = str(raw_manifest.get("level_range") or "").strip() or "1-3"
    language = str(raw_manifest.get("language") or "").strip() or "zh-CN"

    # 2. Normalize map locations & remap IDs cleanly
    raw_locations = raw_map.get("locations") if isinstance(raw_map.get("locations"), dict) else {}
    locations: dict[str, dict] = {}
    loc_id_map: dict[str, str] = {}
    used_loc_ids: set[str] = set()

    if not raw_locations:
        raw_locations = {
            "start_area": {
                "name": f"{name_zh} · 起点",
                "desc": "旅途的起点区域，四周景象静待探索。",
                "exits": [],
            }
        }
        warnings.append("草稿缺少地点定义，已自动补全默认起点区域。")

    pending_loc_spoilers: dict[str, list[str]] = {}
    for idx, (orig_id, node) in enumerate(raw_locations.items()):
        if str(orig_id).startswith("_"):
            continue
        node_dict = node if isinstance(node, dict) else {}
        base_lid = sanitize_slug(str(orig_id), fallback_seed=f"loc_{idx}_{node_dict.get('name', '')}", allow_stormwreck=True)
        lid = base_lid
        suffix = 2
        while lid in used_loc_ids:
            lid = f"{base_lid}_{suffix}"
            suffix += 1
        used_loc_ids.add(lid)
        loc_id_map[str(orig_id)] = lid

        loc_name = str(node_dict.get("name") or node_dict.get("名") or "").strip() or lid
        loc_desc = str(node_dict.get("desc") or node_dict.get("player_desc") or "").strip()
        if loc_desc:
            loc_desc, stripped_spoilers = _strip_location_spoilers(loc_desc, loc_name)
            if stripped_spoilers:
                pending_loc_spoilers[lid] = stripped_spoilers
                warnings.append(f"地点「{loc_name}」({lid}) 的玩家描述含疑似剧透/检定信息，已自动隔离至 GM 笔记。")
        if not loc_desc:
            loc_desc = f"{loc_name}的景象映入眼帘，空气与光线透出冒险的气息。"
        raw_exits = node_dict.get("exits") if isinstance(node_dict.get("exits"), list) else []
        locations[lid] = {
            "name": loc_name,
            "desc": loc_desc,
            "exits": [str(ex) for ex in raw_exits if isinstance(ex, (str, int))],
        }

    # Resolve & deduplicate exits ⊆ locations
    for lid, node in locations.items():
        resolved_exits: list[str] = []
        seen_exits: set[str] = set()
        for raw_ex in node["exits"]:
            mapped = loc_id_map.get(raw_ex)
            if mapped is None and raw_ex in locations:
                mapped = raw_ex
            if mapped and mapped != lid and mapped not in seen_exits and mapped in locations:
                seen_exits.add(mapped)
                resolved_exits.append(mapped)
        node["exits"] = resolved_exits

    # Start location healing (both manifest.start.location and map.start must be in locations)
    first_loc = next(iter(locations))
    raw_manifest_start = raw_manifest.get("start") if isinstance(raw_manifest.get("start"), dict) else {}
    req_m_start = str(raw_manifest_start.get("location") or "").strip()
    req_map_start = str(raw_map.get("start") or "").strip()

    m_start_loc = loc_id_map.get(req_m_start, req_m_start)
    if m_start_loc not in locations:
        m_start_loc = loc_id_map.get(req_map_start, req_map_start)
    if m_start_loc not in locations:
        m_start_loc = first_loc

    map_start_loc = loc_id_map.get(req_map_start, req_map_start)
    if map_start_loc not in locations:
        map_start_loc = m_start_loc

    raw_act = raw_manifest_start.get("act")
    act_value = raw_act if (isinstance(raw_act, (int, str)) and not isinstance(raw_act, bool) and str(raw_act).strip()) else 1
    objective = str(raw_manifest_start.get("objective") or "").strip() or f"探索{locations[m_start_loc]['name']}，查明异变真相"

    compiled_map = {
        "start": map_start_loc,
        "locations": locations,
    }

    # Remap gm_notes keys to resolved loc_ids and append any stripped desc spoilers
    gm_notes: dict[str, list[str]] = {}
    for raw_k, notes_list in raw_gm_notes.items():
        mapped_k = loc_id_map.get(raw_k, raw_k if raw_k in locations else "_global")
        gm_notes.setdefault(mapped_k, []).extend(notes_list)
    for lid, sp_list in pending_loc_spoilers.items():
        bucket = gm_notes.setdefault(lid, [])
        for sp in sp_list:
            if sp not in bucket:
                bucket.append(sp)

    # 3. Heal encounters (keys ⊆ locations, valid disposition/mode/count)
    encounters: dict[str, list[dict]] = {}
    loc_name_to_id = {node["name"]: lid for lid, node in locations.items()}
    hostile_names: list[str] = []
    seen_hostile_names: set[str] = set()

    for raw_loc, enc_list in raw_encounters.items():
        if str(raw_loc).startswith("_") or not isinstance(enc_list, list):
            continue
        target_loc = loc_id_map.get(str(raw_loc))
        if target_loc is None:
            if str(raw_loc) in locations:
                target_loc = str(raw_loc)
            elif str(raw_loc) in loc_name_to_id:
                target_loc = loc_name_to_id[str(raw_loc)]
            else:
                target_loc = m_start_loc
                warnings.append(f"遭遇地点「{raw_loc}」不在地图中，已自动归入起点「{m_start_loc}」。")

        target_list = encounters.setdefault(target_loc, [])
        for row in enc_list:
            if not isinstance(row, dict):
                continue
            disp_raw = str(row.get("disposition") or "敌对").strip()
            disp = _DISP_MAP.get(disp_raw) or _DISP_MAP.get(disp_raw.lower())
            if disp not in dnd_hub.ALL_DISPOSITIONS:
                disp = "敌对"
                warnings.append(f"遭遇条目态度「{disp_raw}」无效，已修正为「敌对」。")

            legacy = row.get("foes") or row.get("怪")
            if isinstance(legacy, list) and legacy:
                for foe in legacy:
                    if not isinstance(foe, dict):
                        continue
                    fname = _normalize_encounter_name(foe.get("name") or row.get("name") or "")
                    if not fname:
                        continue
                    fcount = _coerce_int(foe.get("count", row.get("count", 1)), 1, minimum=1, maximum=99)
                    entry = _build_encounter_entry(row, fname, disp, fcount)
                    target_list.append(entry)
                    if disp == "敌对" and fname not in seen_hostile_names:
                        seen_hostile_names.add(fname)
                        hostile_names.append(fname)
                continue

            ename = _normalize_encounter_name(row.get("name") or "")
            if not ename:
                continue
            ecount = _coerce_int(row.get("count", 1), 1, minimum=1, maximum=99)
            entry = _build_encounter_entry(row, ename, disp, ecount)
            target_list.append(entry)
            if disp == "敌对" and ename not in seen_hostile_names:
                seen_hostile_names.add(ename)
                hostile_names.append(ename)

    # 4. Heal statblocks & synthesize SRD fallbacks for missing hostile entities
    statblocks: dict[str, dict] = {}
    for sb_key, raw_sb in raw_statblocks.items():
        if str(sb_key).startswith("_") or not isinstance(raw_sb, dict):
            continue
        clean_key = str(sb_key).strip()
        if not clean_key:
            continue
        statblocks[clean_key] = _heal_statblock(clean_key, raw_sb)

    for hname in hostile_names:
        resolved = _resolve_statblock_key(hname, statblocks)
        if resolved is None:
            base_name = hname.strip().rstrip(_SUFFIX_STR).strip() or hname.strip()
            if base_name not in statblocks:
                statblocks[base_name] = synthesize_srd_statblock(base_name)
                warnings.append(f"敌对生物「{hname}」缺少战斗数值，已按 SRD 5.1 自动补全「{base_name}」。")

    # 5. Heal hooks.json
    act_nodes = raw_hooks.get("act_nodes") if isinstance(raw_hooks.get("act_nodes"), dict) else {}
    clean_act_nodes = {str(k): str(v) for k, v in act_nodes.items() if str(k).strip() and str(v).strip()}
    if str(act_value) not in clean_act_nodes:
        clean_act_nodes[str(act_value)] = "main.act1"

    clean_hooks: list[dict] = []
    for idx, hk in enumerate(raw_hooks.get("hooks") if isinstance(raw_hooks.get("hooks"), list) else []):
        if not isinstance(hk, dict):
            continue
        text = str(hk.get("text") or "").strip()
        if not text:
            continue
        about = str(hk.get("about") or f"location:{m_start_loc}").strip()
        if about.startswith("location:"):
            ref_loc = about[len("location:"):].strip()
            mapped_loc = loc_id_map.get(ref_loc, ref_loc)
            if mapped_loc not in locations:
                mapped_loc = m_start_loc
            about = f"location:{mapped_loc}"
        hid = str(hk.get("id") or f"hook:auto.{idx + 1}").strip()
        clean_hooks.append({"id": hid, "about": about, "text": text})
    if not clean_hooks:
        clean_hooks.append({
            "id": f"hook:loc.{m_start_loc}.entry",
            "about": f"location:{m_start_loc}",
            "text": f"抵达{locations[m_start_loc]['name']}，眼前的线索直指当前目标：{objective}",
        })
    hooks_doc = {
        "schema": 1,
        "act_nodes": clean_act_nodes,
        "hooks": clean_hooks,
    }

    # 6. Build worldbook.json (entry "0" constant + "1".. keyed entries with preventRecursion & CJK+ASCII keys)
    wb_entries: dict[str, dict] = {}
    setting_lines = [
        f"[模组] {name_zh} ({name_en}) · 建议等级 {level_range}",
        f"[起点] {locations[m_start_loc]['name']} ({m_start_loc}) · 初始目标：{objective}",
    ]
    if world_setting:
        setting_lines.append(world_setting)
    if gm_notes.get("_global"):
        setting_lines.append("[GM 幕后线索]\n" + "\n".join(f"- {line}" for line in gm_notes["_global"]))
    if included_assets:
        setting_lines.append(
            "[随包地图与讲义附件]\n"
            + "\n".join(f"- {row['rel_path']}（{row['name']} · {row['role_label']}）" for row in included_assets)
        )
    entry0_body = f'<world_setting module="{name_en}">\n' + "\n".join(setting_lines) + "\n</world_setting>"
    wb_entries["0"] = _make_worldbook_entry(
        0,
        key=[],
        comment="世界观 World Setting",
        content=_wrap_ejs_gate(worldview_value, entry0_body),
        constant=True,
        prevent_recursion=False,
        exclude_recursion=True,
    )

    uid = 1

    # Location entries (carry player overview + GM secrets + encounter secrets/flags)
    for lid, node in locations.items():
        loc_encounters = encounters.get(lid) or []
        parts = [f"<location id=\"{lid}\" name=\"{node['name']}\">", f"[表层景象] {node['desc']}"]
        notes_for_loc = gm_notes.get(lid) or []
        if notes_for_loc:
            parts.append("[GM 机密 / 陷阱与触发]\n" + "\n".join(f"- {n}" for n in notes_for_loc))
        if loc_encounters:
            enc_lines = []
            for ent in loc_encounters:
                line = f"- {ent['name']}（{ent['disposition']}"
                if ent.get("count"):
                    line += f" ×{ent['count']}"
                if ent.get("mode"):
                    line += f"·{ent['mode']}"
                line += "）"
                if ent.get("persona"):
                    line += f" 表现：{ent['persona']}"
                if ent.get("flag"):
                    line += f" 触发/转圜：{ent['flag']}"
                if ent.get("secret"):
                    line += f" [秘密]：{ent['secret']}"
                enc_lines.append(line)
            parts.append("[在场实体]\n" + "\n".join(enc_lines))
        parts.append("</location>")

        raw_keys = [node["name"], lid] + [ent["name"] for ent in loc_encounters]
        keys = _ensure_bilingual_keys(raw_keys, fallback_zh=name_zh, fallback_en=lid)
        wb_entries[str(uid)] = _make_worldbook_entry(
            uid,
            key=keys,
            comment=f"地点 {node['name']} ({lid})",
            content=_wrap_ejs_gate(worldview_value, "\n".join(parts)),
            constant=False,
            prevent_recursion=True,
        )
        uid += 1

    # Additional lore entries from Pass 2
    for lore in raw_lore:
        if not isinstance(lore, dict):
            continue
        title = str(lore.get("title") or "").strip()
        body = str(lore.get("content") or "").strip()
        if not body:
            continue
        zh_keys = [str(x).strip() for x in (lore.get("lore_keywords_zh") or []) if str(x).strip()]
        en_keys = [str(x).strip() for x in (lore.get("lore_keywords_en") or []) if str(x).strip()]
        keys = _ensure_bilingual_keys(zh_keys + en_keys + ([title] if title else []), fallback_zh=name_zh, fallback_en=module_id)
        wb_entries[str(uid)] = _make_worldbook_entry(
            uid,
            key=keys,
            comment=title or f"设定词条 {uid}",
            content=_wrap_ejs_gate(worldview_value, body),
            constant=False,
            prevent_recursion=True,
        )
        uid += 1

    # Ensure EVERY statblock key gets a dedicated worldbook creature entry (Check [9])
    for sb_key, sb in statblocks.items():
        standalone_pat = re.compile(rf"(?<![A-Za-z0-9_]){re.escape(sb_key)}(?![A-Za-z0-9_])")
        has_dedicated = any(
            "<location" not in (ev.get("content") or "")
            and (
                f'<creature name="{sb_key}"' in (ev.get("content") or "")
                or bool(standalone_pat.search(ev.get("content") or ""))
            )
            for ek, ev in wb_entries.items()
            if ek != "0"
        )
        if has_dedicated:
            continue
        atk = sb.get("attack") or {}
        summary = (
            f"<creature name=\"{sb_key}\">\n"
            f"怪物档案：{sb_key}（CR {sb.get('cr')}，AC {sb.get('ac')}，HP {sb.get('hp')}，"
            f"攻击：{atk.get('name', '攻击')} +{atk.get('bonus', 0)} / {atk.get('weapon', '1d6')}）。\n"
            f"{sb.get('note') or ''}\n"
            "</creature>"
        )
        keys = _ensure_bilingual_keys([sb_key, module_id, "monster"], fallback_zh=name_zh, fallback_en=module_id)
        wb_entries[str(uid)] = _make_worldbook_entry(
            uid,
            key=keys,
            comment=f"怪物档案 {sb_key}",
            content=_wrap_ejs_gate(worldview_value, summary),
            constant=False,
            prevent_recursion=True,
        )
        uid += 1

    worldbook_doc = {
        "entries": wb_entries,
        "originalData": None,
    }
    worldbook_bytes = json.dumps(worldbook_doc, ensure_ascii=False, indent=2).encode("utf-8")
    worldbook_sha256 = hashlib.sha256(worldbook_bytes).hexdigest()

    # 7. Final v4 manifest (omit spatial and scene_view)
    manifest: dict = {
        "id": module_id,
        "schema_version": 4,
        "engine_min": 7,
        "srd_basis": "5.1",
        "name": name_en,
        "name_zh": name_zh,
        "worldview_value": worldview_value,
        "level_range": level_range,
        "language": language,
        "start": {
            "location": m_start_loc,
            "act": act_value,
            "objective": objective,
        },
        "pack": f"packs/{module_id}",
        "worldbook": {
            "file": "worldbook.json",
            "entries": len(wb_entries),
            "sha256": worldbook_sha256,
        },
    }
    if isinstance(raw_manifest.get("tone"), str) and raw_manifest["tone"].strip():
        manifest["tone"] = raw_manifest["tone"].strip()
    if included_assets:
        manifest["assets"] = [
            {"file": row["rel_path"], "name": row["name"], "role": row["role"]}
            for row in included_assets
        ]

    files_bytes = {
        "manifest.json": json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8"),
        "map.json": json.dumps(compiled_map, ensure_ascii=False, indent=2).encode("utf-8"),
        "hooks.json": json.dumps(hooks_doc, ensure_ascii=False, indent=2).encode("utf-8"),
        "encounters.json": json.dumps(encounters, ensure_ascii=False, indent=2).encode("utf-8"),
        "statblocks.json": json.dumps(statblocks, ensure_ascii=False, indent=2).encode("utf-8"),
        "worldbook.json": worldbook_bytes,
    }

    compiled_draft = {
        "manifest": deepcopy(manifest),
        "map": deepcopy(compiled_map),
        "encounters": deepcopy(encounters),
        "statblocks": deepcopy(statblocks),
        "hooks": deepcopy(hooks_doc),
        "gm_notes": {k: "\n".join(v) for k, v in gm_notes.items()},
        "lore_entries": deepcopy(raw_lore),
        "world_setting": world_setting,
        "worldbook_entry_count": len(wb_entries),
    }
    if normalized_assets or has_assets_key:
        compiled_draft["assets"] = deepcopy(normalized_assets)

    return {
        "module_id": module_id,
        "manifest": manifest,
        "map": compiled_map,
        "hooks": hooks_doc,
        "encounters": encounters,
        "statblocks": statblocks,
        "worldbook": worldbook_doc,
        "assets": normalized_assets,
        "gm_notes": compiled_draft["gm_notes"],
        "worldbook_entry_count": len(wb_entries),
        "draft": compiled_draft,
        "warnings": warnings,
        "files_bytes": files_bytes,
    }


def _build_encounter_entry(raw: dict, name: str, disposition: str, count: int) -> dict:
    entry: dict = {
        "name": name,
        "disposition": disposition,
        "count": int(count),
    }
    if disposition in ("敌对", "可转化"):
        raw_mode = str(raw.get("mode") or "").strip()
        mode = _MODE_MAP.get(raw_mode) or _MODE_MAP.get(raw_mode.lower()) or "可避"
        entry["mode"] = mode
    for field in ("label", "flag", "persona", "secret", "role"):
        val = raw.get(field)
        if isinstance(val, str) and val.strip():
            entry[field] = val.strip()
    return entry


def validate_compiled_pack(
    compiled: dict,
    *,
    sibling_packs_dir: str | Path | None = None,
    overwrite: bool = False,
) -> dict:
    """Validate a compiled pack using validate_pack.validate() in a temp sandbox."""
    module_id = compiled["module_id"]
    with tempfile.TemporaryDirectory(prefix="dnd-pack-preview-") as tmp:
        tmp_root = Path(tmp)
        if sibling_packs_dir and Path(sibling_packs_dir).is_dir():
            for sib in Path(sibling_packs_dir).iterdir():
                if sib.name.startswith(("_", ".")) or not sib.is_dir():
                    continue
                if sib.name == module_id:
                    continue
                mpath = sib / "manifest.json"
                if mpath.is_file():
                    dest = tmp_root / sib.name
                    dest.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(mpath, dest / "manifest.json")

        pack_dir = tmp_root / module_id
        pack_dir.mkdir(parents=True, exist_ok=True)
        for fname, payload in compiled["files_bytes"].items():
            (pack_dir / fname).write_bytes(payload)

        with contextlib.redirect_stdout(io.StringIO()):
            ok, errors, warnings = validate_pack.validate(str(pack_dir))

        if (
            not overwrite
            and sibling_packs_dir
            and (Path(sibling_packs_dir) / module_id).exists()
        ):
            warnings = list(warnings or []) + [
                f"目标模组目录 {module_id} 已存在；安装时需启用覆盖选项或更改模组代号。"
            ]

    return {
        "ok": bool(ok),
        "errors": list(errors or []),
        "warnings": list(warnings or []),
    }


def write_pack_atomic(
    compiled: dict,
    packs_root: str | Path,
    *,
    overwrite: bool = False,
    post_install_check: Callable[[Path, dict], None] | None = None,
    asset_files: list[tuple[str, str | Path]] | tuple[tuple[str, str | Path], ...] | None = None,
) -> tuple[Path, dict]:
    """Atomically install compiled pack into packs_root/<module_id> and run validate_pack."""
    root = Path(packs_root).resolve()
    root.mkdir(parents=True, exist_ok=True)
    module_id = compiled["module_id"]
    if module_id == "stormwreck":
        raise PackCompileError(
            "BUILTIN_MODULE_PROTECTED",
            "内置演示模组「stormwreck」受保护，不可覆盖；请改用其他模组代号。",
            status=409,
        )
    target_dir = (root / module_id).resolve()
    if target_dir.parent != root:
        raise PackCompileError("INVALID_MODULE_ID", f"非法的模组代号：{module_id}", status=422)

    if target_dir.exists() and not overwrite:
        raise PackCompileError(
            "MODULE_EXISTS",
            f"模组代号「{module_id}」已存在；如需替换现有模组，请勾选覆盖选项或修改模组代号。",
            status=409,
        )

    staging_parent = root / f".staging-{uuid.uuid4().hex[:10]}"
    staging_pack = staging_parent / module_id
    backup_dir = staging_parent / "backup"
    rollback_failed = False

    try:
        staging_pack.mkdir(parents=True, exist_ok=True)
        for fname, payload in compiled["files_bytes"].items():
            fpath = staging_pack / fname
            with fpath.open("wb") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())

        if asset_files:
            assets_dir = (staging_pack / "assets").resolve()
            assets_dir.mkdir(parents=True, exist_ok=True)
            for rel_name, src_path in asset_files:
                clean_name = str(rel_name or "").replace("\\", "/")
                if clean_name.startswith("assets/"):
                    clean_name = clean_name[len("assets/"):]
                if not clean_name or "/" in clean_name or clean_name in (".", "..") or "\x00" in clean_name:
                    raise PackCompileError("INVALID_ASSET", f"非法的附件文件名：{rel_name!r}", status=422)
                dest = (assets_dir / clean_name).resolve()
                if dest.parent != assets_dir:
                    raise PackCompileError("INVALID_ASSET", f"非法的附件目标路径：{rel_name!r}", status=422)
                src = Path(src_path)
                if not src.is_file():
                    raise PackCompileError("INVALID_ASSET", f"待归档的附件文件不存在：{clean_name}", status=422)
                with src.open("rb") as reader, dest.open("wb") as writer:
                    shutil.copyfileobj(reader, writer)
                    writer.flush()
                    os.fsync(writer.fileno())

        # Pre-validate structure in staging before touching target_dir
        with contextlib.redirect_stdout(io.StringIO()):
            ok_pre, err_pre, _ = validate_pack.validate(str(staging_pack))
        if not ok_pre:
            raise PackCompileError(
                "PACK_VALIDATION_FAILED",
                "模组包校验未通过：" + "；".join(err_pre),
                status=422,
            )

        had_existing = target_dir.exists()
        if had_existing:
            os.replace(target_dir, backup_dir)
        try:
            os.replace(staging_pack, target_dir)
            with contextlib.redirect_stdout(io.StringIO()):
                ok_final, errors, warnings = validate_pack.validate(str(target_dir))
            if not ok_final:
                raise PackCompileError(
                    "PACK_VALIDATION_FAILED",
                    "模组包校验未通过：" + "；".join(errors),
                    status=422,
                )
            validation = {
                "ok": True,
                "errors": list(errors or []),
                "warnings": list(warnings or []),
            }
            if post_install_check is not None:
                post_install_check(target_dir, validation)
            return target_dir, validation
        except Exception as exc:
            if had_existing and backup_dir.exists():
                try:
                    if target_dir.exists():
                        shutil.rmtree(target_dir)
                    os.replace(backup_dir, target_dir)
                except Exception as restore_exc:
                    rollback_failed = True
                    raise PackCompileError(
                        "PACK_ROLLBACK_FAILED",
                        f"安装失败（{exc}）且回滚原模组失败（{restore_exc}），备份保留于 {backup_dir}。",
                        status=500,
                    ) from exc
            elif target_dir.exists():
                shutil.rmtree(target_dir, ignore_errors=True)
            raise
    finally:
        if rollback_failed and backup_dir.exists():
            shutil.rmtree(staging_pack, ignore_errors=True)
        else:
            shutil.rmtree(staging_parent, ignore_errors=True)
