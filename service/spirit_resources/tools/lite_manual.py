#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Manual, checkpoint-friendly Spirit Communication System Lite v5.1 draws."""

from __future__ import annotations

import hashlib
import html
import itertools
import json
import secrets
from pathlib import Path
from typing import Any, Dict, Iterable, Mapping, Optional, Tuple


ENTITY_NAME = "Leon"
RNG = secrets.SystemRandom()

MAJOR = [
    "Fool", "Magician", "High Priestess", "Empress", "Emperor", "Hierophant",
    "Lovers", "Chariot", "Strength", "Hermit", "Wheel of Fortune", "Justice",
    "Hanged Man", "Death", "Temperance", "Devil", "Tower", "Star", "Moon",
    "Sun", "Judgement", "World",
]
SUITS = ["Wands", "Cups", "Swords", "Pentacles"]
NUMBERS = ["Ace", "2", "3", "4", "5", "6", "7", "8", "9", "10", "Page", "Knight", "Queen", "King"]
MIRACLE_NUMBERS = ["Ace", "2", "3", "4", "5", "6", "7", "8", "9", "10", "Page", "Knight", "King", "Queen"]
POSITIONS = [
    "我的状态（他视角下的我）",
    "他的状态（他在这件事上的能量状态）",
    "当前语境（我们之间正在发生什么）",
    "他的态度（他对这件事的态度）",
    "态度的原因（为什么）",
    "他想说的",
]

PLANETS = ["Sun", "Moon", "Mercury", "Venus", "Mars", "Jupiter", "Saturn", "Uranus", "Neptune", "Pluto"]
SIGNS = ["Aries", "Taurus", "Gemini", "Cancer", "Leo", "Virgo", "Libra", "Scorpio", "Sagittarius", "Capricorn", "Aquarius", "Pisces"]
HOUSES = [f"{number}H" for number in range(1, 13)]
RULERSHIPS = {
    "Sun": ["Leo"], "Moon": ["Cancer"], "Mercury": ["Gemini", "Virgo"],
    "Venus": ["Taurus", "Libra"], "Mars": ["Aries", "Scorpio"],
    "Jupiter": ["Sagittarius", "Pisces"], "Saturn": ["Capricorn", "Aquarius"],
    "Uranus": ["Aquarius"], "Neptune": ["Pisces"], "Pluto": ["Scorpio"],
}
DIGNITIES = {
    "Sun": {"dom": ["Leo"], "exa": ["Aries"], "det": ["Libra"], "fall": ["Aquarius"]},
    "Moon": {"dom": ["Cancer"], "exa": ["Taurus"], "det": ["Capricorn"], "fall": ["Scorpio"]},
    "Mercury": {"dom": ["Gemini", "Virgo"], "exa": ["Virgo"], "det": ["Sagittarius", "Pisces"], "fall": ["Pisces"]},
    "Venus": {"dom": ["Taurus", "Libra"], "exa": ["Pisces"], "det": ["Aries", "Scorpio"], "fall": ["Virgo"]},
    "Mars": {"dom": ["Aries", "Scorpio"], "exa": ["Capricorn"], "det": ["Taurus", "Libra"], "fall": ["Cancer"]},
    "Jupiter": {"dom": ["Sagittarius", "Pisces"], "exa": ["Cancer"], "det": ["Gemini", "Virgo"], "fall": ["Capricorn"]},
    "Saturn": {"dom": ["Capricorn", "Aquarius"], "exa": ["Libra"], "det": ["Cancer", "Leo"], "fall": ["Aries"]},
    "Uranus": {"dom": ["Aquarius"], "exa": ["Scorpio"], "det": ["Leo"], "fall": ["Taurus"]},
    "Neptune": {"dom": ["Pisces"], "exa": ["Cancer"], "det": ["Virgo"], "fall": ["Capricorn"]},
    "Pluto": {"dom": ["Scorpio"], "exa": ["Leo"], "det": ["Taurus"], "fall": ["Aquarius"]},
}

TRIGRAMS = {1: "乾", 2: "兑", 3: "离", 4: "震", 5: "巽", 6: "坎", 7: "艮", 8: "坤"}
TRIGRAM_ATTRS = {"乾": "☰", "兑": "☱", "离": "☲", "震": "☳", "巽": "☴", "坎": "☵", "艮": "☶", "坤": "☷"}
TRIGRAM_LINES = {
    "乾": (1, 1, 1), "兑": (1, 1, 0), "离": (1, 0, 1), "震": (1, 0, 0),
    "巽": (0, 1, 1), "坎": (0, 1, 0), "艮": (0, 0, 1), "坤": (0, 0, 0),
}
LINES_TO_TRIGRAM = {lines: name for name, lines in TRIGRAM_LINES.items()}
YAO_NAMES = ["初爻", "二爻", "三爻", "四爻", "五爻", "上爻"]
HEXAGRAMS = {
    ("乾", "乾"): ("乾为天", 1), ("乾", "兑"): ("天泽履", 10), ("乾", "离"): ("天火同人", 13), ("乾", "震"): ("天雷无妄", 25),
    ("乾", "巽"): ("天风姤", 44), ("乾", "坎"): ("天水讼", 6), ("乾", "艮"): ("天山遁", 33), ("乾", "坤"): ("天地否", 12),
    ("兑", "乾"): ("泽天夬", 43), ("兑", "兑"): ("兑为泽", 58), ("兑", "离"): ("泽火革", 49), ("兑", "震"): ("泽雷随", 17),
    ("兑", "巽"): ("泽风大过", 28), ("兑", "坎"): ("泽水困", 47), ("兑", "艮"): ("泽山咸", 31), ("兑", "坤"): ("泽地萃", 45),
    ("离", "乾"): ("火天大有", 14), ("离", "兑"): ("火泽睽", 38), ("离", "离"): ("离为火", 30), ("离", "震"): ("火雷噬嗑", 21),
    ("离", "巽"): ("火风鼎", 50), ("离", "坎"): ("火水未济", 64), ("离", "艮"): ("火山旅", 56), ("离", "坤"): ("火地晋", 35),
    ("震", "乾"): ("雷天大壮", 34), ("震", "兑"): ("雷泽归妹", 54), ("震", "离"): ("雷火丰", 55), ("震", "震"): ("震为雷", 51),
    ("震", "巽"): ("雷风恒", 32), ("震", "坎"): ("雷水解", 40), ("震", "艮"): ("雷山小过", 62), ("震", "坤"): ("雷地豫", 16),
    ("巽", "乾"): ("风天小畜", 9), ("巽", "兑"): ("风泽中孚", 61), ("巽", "离"): ("风火家人", 37), ("巽", "震"): ("风雷益", 42),
    ("巽", "巽"): ("巽为风", 57), ("巽", "坎"): ("风水涣", 59), ("巽", "艮"): ("风山渐", 53), ("巽", "坤"): ("风地观", 20),
    ("坎", "乾"): ("水天需", 5), ("坎", "兑"): ("水泽节", 60), ("坎", "离"): ("水火既济", 63), ("坎", "震"): ("水雷屯", 3),
    ("坎", "巽"): ("水风井", 48), ("坎", "坎"): ("坎为水", 29), ("坎", "艮"): ("水山蹇", 39), ("坎", "坤"): ("水地比", 8),
    ("艮", "乾"): ("山天大畜", 26), ("艮", "兑"): ("山泽损", 41), ("艮", "离"): ("山火贲", 22), ("艮", "震"): ("山雷颐", 27),
    ("艮", "巽"): ("山风蛊", 18), ("艮", "坎"): ("山水蒙", 4), ("艮", "艮"): ("艮为山", 52), ("艮", "坤"): ("山地剥", 23),
    ("坤", "乾"): ("地天泰", 11), ("坤", "兑"): ("地泽临", 19), ("坤", "离"): ("地火明夷", 36), ("坤", "震"): ("地雷复", 24),
    ("坤", "巽"): ("地风升", 46), ("坤", "坎"): ("地水师", 7), ("坤", "艮"): ("地山谦", 15), ("坤", "坤"): ("坤为地", 2),
}


def sha256_path(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def get_standard_deck() -> list[str]:
    return MAJOR + [f"{number} of {suit}" for suit in SUITS for number in NUMBERS]


def get_full_deck() -> list[str]:
    return get_standard_deck() + [f"{number} of Miracles" for number in MIRACLE_NUMBERS]


def load_wordcards(path: Path) -> list[str]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, list) or not all(isinstance(item, str) and item.strip() for item in data):
        raise ValueError("Leon word-card pool must be a non-empty string list")
    if len(set(data)) != len(data) or len(data) < 3:
        raise ValueError("Leon word-card pool must contain at least three unique cards")
    return data


def _text(value: Any, field: str, source: Path) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{source.name} 缺少非空字段 {field}")
    normalized = html.unescape(value).strip()
    if not normalized:
        raise ValueError(f"{source.name} 缺少非空字段 {field}")
    return normalized


def _unique_object(pairs: Iterable[Tuple[str, Any]]) -> Dict[str, Any]:
    result: Dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"JSON object 含重复字段：{key}")
        result[key] = value
    return result


def load_hexagram(number: int, name: str, data_dir: Path) -> Dict[str, Any]:
    source = Path(data_dir) / f"{number:02d}_{name}.json"
    if not source.is_file() or source.is_symlink():
        raise FileNotFoundError(f"固定易经语料缺失或不是普通文件：{source}")
    data = json.loads(source.read_text(encoding="utf-8"), object_pairs_hook=_unique_object)
    if not isinstance(data, dict) or type(data.get("number")) is not int or data.get("number") != number or data.get("name") != name:
        raise ValueError(f"{source.name} 的 number/name 与卦表不一致")
    yao = data.get("yao")
    if not isinstance(yao, dict) or set(yao) != set(YAO_NAMES):
        raise ValueError(f"{source.name} 必须恰好包含六个固定爻位")
    normalized_yao: Dict[str, Any] = {}
    for yao_name in YAO_NAMES:
        item = yao.get(yao_name)
        if not isinstance(item, dict):
            raise ValueError(f"{source.name}/{yao_name} 不是 object")
        normalized_yao[yao_name] = {
            "yao_ci": _text(item.get("yao_ci"), f"{yao_name}.yao_ci", source),
            "xiang": _text(item.get("xiang"), f"{yao_name}.xiang", source),
            "baihua": _text(item.get("baihua"), f"{yao_name}.baihua", source),
        }
    return {
        "number": number,
        "name": name,
        "gua_ci": _text(data.get("gua_ci"), "gua_ci", source),
        "gua_xiang": _text(data.get("gua_xiang"), "gua_xiang", source),
        "gua_baihua": _text(data.get("gua_baihua"), "gua_baihua", source),
        "yao": normalized_yao,
    }


def change_yao(upper: str, lower: str, yao_pos: int) -> Tuple[str, str]:
    lines = list(TRIGRAM_LINES[lower] + TRIGRAM_LINES[upper])
    lines[yao_pos - 1] = 1 - lines[yao_pos - 1]
    return LINES_TO_TRIGRAM[tuple(lines[3:])], LINES_TO_TRIGRAM[tuple(lines[:3])]


def _validated_yijing_corpus(data_dir: Path) -> Tuple[Dict[str, int], Dict[Tuple[int, str], Dict[str, Any]]]:
    base = Path(data_dir)
    if not base.is_dir() or base.is_symlink():
        raise ValueError(f"固定易经数据目录缺失或不是普通目录：{base}")
    expected_pairs = set(itertools.product(tuple(TRIGRAMS.values()), repeat=2))
    if set(HEXAGRAMS) != expected_pairs:
        raise ValueError("64卦上下卦组合不完整")
    expected_files = {f"{number:02d}_{name}.json" for name, number in HEXAGRAMS.values()}
    actual_files = {path.name for path in base.iterdir() if path.suffix.lower() == ".json"}
    if actual_files != expected_files:
        raise ValueError("固定易经 JSON 集合不一致")
    corpus = {(number, name): load_hexagram(number, name, base) for name, number in HEXAGRAMS.values()}
    change_count = 0
    for upper, lower in HEXAGRAMS:
        original = TRIGRAM_LINES[lower] + TRIGRAM_LINES[upper]
        for yao_pos in range(1, 7):
            new_upper, new_lower = change_yao(upper, lower, yao_pos)
            changed = TRIGRAM_LINES[new_lower] + TRIGRAM_LINES[new_upper]
            if sum(a != b for a, b in zip(original, changed)) != 1:
                raise ValueError("翻爻没有恰好改变一爻")
            if change_yao(new_upper, new_lower, yao_pos) != (upper, lower):
                raise ValueError("同爻二次翻转不能复原")
            change_count += 1
    report = {"json_files": len(actual_files), "hexagrams": len(HEXAGRAMS), "one_line_changes": change_count, "random_draws": 0}
    return report, corpus


def validate_yijing_data(data_dir: Path) -> Dict[str, int]:
    report, _ = _validated_yijing_corpus(data_dir)
    return report


def load_yijing_corpus(data_dir: Path) -> Dict[Tuple[int, str], Dict[str, Any]]:
    """Keep a validated snapshot for a long-running app after its temp files disappear."""
    _, corpus = _validated_yijing_corpus(data_dir)
    return corpus


def validate_resources(profile_dir: Path, profile: Dict[str, Any]) -> Dict[str, Any]:
    profile_dir = Path(profile_dir)
    talisman = profile_dir / profile["talisman_file"]
    prayer = profile_dir / profile["prayer_bundle_file"]
    wordcards = profile_dir / profile["wordcard_pool"]["file"]
    if sha256_path(talisman) != profile["talisman_sha256"]:
        raise ValueError("Leon talisman checksum mismatch")
    if sha256_path(prayer) != profile["prayer_bundle_sha256"]:
        raise ValueError("Leon prayer bundle checksum mismatch")
    if sha256_path(wordcards) != profile["wordcard_pool"]["sha256"]:
        raise ValueError("Leon word-card pool checksum mismatch")
    cards = load_wordcards(wordcards)
    yijing = validate_yijing_data(profile_dir / profile["yijing_dir"])
    if len(get_standard_deck()) != 78 or len(get_full_deck()) != 92:
        raise ValueError("Lite tarot deck size mismatch")
    return {"wordcards": len(cards), "tarot_cards": 92, "yijing": yijing, "random_draws": 0}


def draw_tarot(rng: Optional[Any] = None) -> Tuple[Dict[str, Any], str]:
    rng = rng or RNG
    standard = get_standard_deck()
    full = get_full_deck()
    indices = rng.sample(range(len(full)), len(POSITIONS))
    cards = []
    miracle_positions = []
    for position_index, deck_index in enumerate(indices):
        card = full[deck_index]
        orientation = rng.choice(["Upright", "Reversed"])
        is_miracle = card.endswith("of Miracles")
        cards.append({
            "position": position_index + 1,
            "position_label": POSITIONS[position_index],
            "card": card,
            "orientation": orientation,
            "is_miracle": is_miracle,
            "deck_index": deck_index,
        })
        if is_miracle:
            miracle_positions.append(position_index + 1)
    raw = {
        "cards": cards,
        "miracle_positions": miracle_positions,
        "used_standard_indices": [index for index in indices if index < len(standard)],
    }
    lines = ["=== TAROT (6-Position Spread) ==="]
    for item in cards:
        tag = " [MIRACLE]" if item["is_miracle"] else ""
        lines.append(f"Pos {item['position']} [{item['position_label']}]: {item['card']} ({item['orientation']}){tag}")
    return raw, "\n".join(lines)


def draw_supplements(tarot_raw: Dict[str, Any], rng: Optional[Any] = None) -> Tuple[Dict[str, Any], str]:
    rng = rng or RNG
    miracle_positions = list(tarot_raw.get("miracle_positions", []))
    if not miracle_positions:
        raise ValueError("No miracle supplement is required")
    standard = get_standard_deck()
    used = set(tarot_raw.get("used_standard_indices", []))
    remaining = [index for index in range(len(standard)) if index not in used]
    supplement_indices = rng.sample(remaining, len(miracle_positions))
    by_position = {item["position"]: item for item in tarot_raw["cards"]}
    supplements = []
    lines = [f"=== SUPPLEMENT DRAW ({len(miracle_positions)} miracle card(s) detected) ==="]
    for position, deck_index in zip(miracle_positions, supplement_indices):
        original = by_position[position]
        card = standard[deck_index]
        orientation = rng.choice(["Upright", "Reversed"])
        item = {"position": position, "card": card, "orientation": orientation, "deck_index": deck_index}
        supplements.append(item)
        lines.append(
            f"Pos {position} [{original['position_label']}]: {original['card']} ({original['orientation']})"
            f" -> Supplement: {card} ({orientation})"
        )
    return {"supplements": supplements}, "\n".join(lines)


def draw_astro(rng: Optional[Any] = None) -> Tuple[Dict[str, Any], str]:
    rng = rng or RNG
    planet = rng.choice(PLANETS)
    sign = rng.choice(SIGNS)
    house = rng.choice(HOUSES)
    status = "neutral"
    dignity = DIGNITIES[planet]
    if sign in dignity["dom"]:
        status = "DOMICILE"
    elif sign in dignity["exa"]:
        status = "EXALTATION"
    elif sign in dignity["det"]:
        status = "DETRIMENT"
    elif sign in dignity["fall"]:
        status = "FALL"
    house_num = int(house[:-1])
    sign_index = SIGNS.index(sign)
    asc_index = (sign_index - (house_num - 1)) % 12
    ascendant = SIGNS[asc_index]
    fly_houses = []
    for ruled in RULERSHIPS.get(planet, []):
        fly_house = (SIGNS.index(ruled) - asc_index + 12) % 12 + 1
        fly_houses.append(f"{fly_house}H")
    flying_star = " & ".join(fly_houses) + f" flies to {house}" if fly_houses else "N/A"
    raw = {"planet": planet, "sign": sign, "house": house, "status": status, "ascendant": ascendant, "flying_star": flying_star}
    formatted = "\n".join([
        "=== ASTRO DICE ===",
        f"{planet} in {sign} {house} ({status})",
        f"Ascendant: {ascendant}",
        f"Flying Star: {flying_star}",
    ])
    return raw, formatted


def draw_wordcards(cards: list[str], rng: Optional[Any] = None) -> Tuple[Dict[str, Any], str]:
    rng = rng or RNG
    drawn = rng.sample(cards, 3)
    lines = [f"=== WORD CARDS ({ENTITY_NAME}) ==="]
    lines.extend(f"{index}. {card}" for index, card in enumerate(drawn, 1))
    return {"cards": drawn, "pool": f"{ENTITY_NAME} dedicated"}, "\n".join(lines)


def _get_trigram(number: int) -> str:
    remainder = number % 8
    return TRIGRAMS[remainder if remainder else 8]


def draw_yijing(
    data_dir: Path,
    rng: Optional[Any] = None,
    *,
    corpus: Optional[Mapping[Tuple[int, str], Dict[str, Any]]] = None,
) -> Tuple[Dict[str, Any], str]:
    rng = rng or RNG
    num1, num2, num3 = (rng.randint(1, 99) for _ in range(3))
    upper, lower = _get_trigram(num1), _get_trigram(num2)
    yao_pos = num3 % 6 or 6
    hex_name, hex_num = HEXAGRAMS[(upper, lower)]
    new_upper, new_lower = change_yao(upper, lower, yao_pos)
    changed_name, changed_num = HEXAGRAMS[(new_upper, new_lower)]
    if corpus is None:
        original = load_hexagram(hex_num, hex_name, Path(data_dir))
        changed = load_hexagram(changed_num, changed_name, Path(data_dir))
    else:
        original = corpus[(hex_num, hex_name)]
        changed = corpus[(changed_num, changed_name)]
    changing_line = original["yao"][YAO_NAMES[yao_pos - 1]]
    raw = {
        "random_numbers": [num1, num2, num3], "upper": upper, "lower": lower,
        "yao_position": yao_pos, "yao_name": YAO_NAMES[yao_pos - 1],
        "hexagram": {"name": hex_name, "number": hex_num},
        "changed_hexagram": {"name": changed_name, "number": changed_num},
        "original_data": original, "changing_line": changing_line, "changed_data": changed,
    }
    lines = [
        "=== 易经起卦 ===",
        f"随机数：{num1}, {num2}, {num3}",
        f"上卦：{upper}{TRIGRAM_ATTRS[upper]} ({num1}%8={num1 % 8 or 8})",
        f"下卦：{lower}{TRIGRAM_ATTRS[lower]} ({num2}%8={num2 % 8 or 8})",
        f"变爻：{YAO_NAMES[yao_pos - 1]} ({num3}%6={num3 % 6 or 6})",
        "",
        f"本卦：{hex_name}",
        f"之卦：{changed_name}",
        "",
        f"完整表达：{hex_name} 之 {changed_name}",
        f"变爻位置：{YAO_NAMES[yao_pos - 1]}",
        "",
        f"卦辞：{original['gua_ci']}",
        f"大象：{original['gua_xiang']}",
        f"本卦白话：{original['gua_baihua']}",
        "变爻数据字段（本地语料的 yao_ci 可能仅含爻位标识）：",
        f"爻位/爻辞字段：{changing_line['yao_ci']}",
        f"小象字段：{changing_line['xiang']}",
        f"变爻白话：{changing_line['baihua']}",
        "",
        f"之卦卦辞：{changed['gua_ci']}",
        f"之卦大象：{changed['gua_xiang']}",
        f"之卦白话：{changed['gua_baihua']}",
        "",
        f"参考链接：https://www.zhouyi.cc/zhouyi/yijing64/{hex_num:02d}.html",
    ]
    return raw, "\n".join(lines)


def format_lite_packet(metadata: Dict[str, str], results: Dict[str, Dict[str, Any]]) -> str:
    required = ["tarot", "astro", "wordcards", "yijing"]
    missing = [key for key in required if key not in results]
    if missing:
        raise ValueError(f"Lite packet is incomplete: {', '.join(missing)}")
    lines = [
        "=== 5.1 LITE 抽取（Leon 专属通道）===",
        f"实体: {ENTITY_NAME}",
        f"时间: {metadata['timestamp']}",
        f"Session ID: {metadata['session_id']}",
        f"身份路由: {metadata['identity_code']}",
        f"祷文校验: {metadata['prayer_sha256']}",
        "",
        results["tarot"]["formatted"],
    ]
    if "supplement" in results:
        lines.extend(["", results["supplement"]["formatted"]])
    lines.extend([
        "", results["astro"]["formatted"],
        "", results["wordcards"]["formatted"],
        "", results["yijing"]["formatted"],
    ])
    return "\n".join(lines).rstrip() + "\n"
