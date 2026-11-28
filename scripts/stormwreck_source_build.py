"""Build the private, source-faithful Stormwreck text layer.

This script never ships book text. It reads the locally held PDF and writes
private page extracts, canonical units, a coverage ledger, and a corrections
ledger under an explicit private directory.

The raw layer is the unmodified PDF text-layer extraction. Canonical text is
produced only by deterministic, recorded typographic rules:
  * remove intra-word narrow spaces (a space glyph much narrower than the
    normal space advance for its own font/size);
  * join lines, resolving soft hyphen (U+00AD) breaks and broken word fragments
    with a book-vocabulary check;
  * repair only mechanical number/dice glyph splits that are unambiguous
    (for example ``1 5`` -> ``15`` and ``ld6`` -> ``1d6``), each recorded;
  * drop running footers / bare page numbers into a separate layout record.

No model is used to rewrite, summarise, or "polish" the text. Suspect glyph
substitutions that cannot be resolved by a deterministic rule are flagged for
visual review rather than silently guessed.
"""
from __future__ import annotations

import argparse
import datetime as dt
import difflib
import hashlib
import json
import re
import statistics
import sys
from collections import Counter, defaultdict
from pathlib import Path

import fitz

VERSION = "stormwreck-source-build/2"
SCHEMA = "stormwreck-source/1"

# Adventure booklet contents (printed page = physical page - 33).  These are
# navigation anchors only; the canonical text is always the page's own text.
ADVENTURE_TOC = {
    "Running the Adventure": (34, 2),
    "Overview": (34, 2),
    "Adventure Background": (36, 3),
    "The Dungeon Master": (37, 4),
    "Ch. 1: Dragon's Rest": (39, 6),
    "Welcome to Dragon's Rest": (39, 6),
    "Drowned Sailors": (40, 7),
    "Meeting the Inhabitants": (40, 7),
    "Dragon's Rest Locations": (43, 10),
    "Cloister Quests": (45, 12),
    "Exploring the Island": (47, 14),
    "Additional Encounters": (47, 14),
    "Ch. 2: Seagrow Caves": (49, 16),
    "Caves Overview": (49, 16),
    "Seagrow Caves Features": (49, 16),
    "Running This Chapter": (50, 17),
    "Approaching at Sea Level": (50, 17),
    "Approaching from Above": (50, 17),
    "Entering the Caves": (50, 17),
    "Interacting with Myconids": (50, 17),
    "Seagrow Caves Locations": (51, 18),
    "Ending This Chapter": (54, 21),
    "Gain a Level": (54, 21),
    "Ch. 3: Cursed Shipwreck": (55, 22),
    "Shipwreck Overview": (55, 22),
    "Shipwreck Features": (56, 23),
    "Running This Chapter": (56, 23),
    "Shipwreck Locations": (56, 23),
    "Harpy's Return": (60, 27),
    "Ch. 4: Clifftop Observatory": (61, 28),
    "Observatory Overview": (61, 28),
    "Observatory Features": (62, 29),
    "Running This Chapter": (62, 29),
    "Approaching by Land": (62, 29),
    "Approaching by Water": (62, 29),
    "Sparkrender's Kobold Allies": (62, 29),
    "Observatory Locations": (63, 30),
    "Sparkrender's Ritual": (67, 34),
    "Ending the Adventure": (68, 35),
    "Appendix A: Magic Items": (69, 36),
    "Using a Magic Item": (69, 36),
    "Item Descriptions": (69, 36),
    "Appendix B: Creatures": (70, 37),
    "Creature Stat Blocks": (70, 37),
    "Creature Descriptions": (72, 39),
}

NPC_HEADINGS = {"RUNARA", "TARAK", "VARNOTH", "MYLA", "SINENSA", "AIDRON", "SPARKRENDER"}
CREATURE_HEADINGS = {"BRONZE DRAGONS", "FIRE SNAKE", "FUME DRAKE", "GHOUL", "HARPY",
                     "KOBOLDS", "MYCONID SPROUT", "MYCONID ADULT", "SPORE SERVANT OCTOPUS",
                     "STIRGE", "VIOLET FUNGUS", "ZOMBIE", "BLUE DRAGON", "BRONZE DRAGON", "OWLBEAR", "0WLBEAR"}
EXTRA_HEADINGS = {"MAP 1: STORMWRECK ISLE", "MAP 2: DRAGON'S REST"}
STAT_BLOCK_LABELS = {"ACTIONS", "TRAITS", "CHALLENGE", "ARMOR CLASS", "HIT POINTS", "SPEED",
                     "SENSES", "LANGUAGES", "PROFICIENCY BONUS", "CONDITION IMMUNITIES",
                     "DAMAGE IMMUNITIES", "DAMAGE RESISTANCES", "DAMAGE VULNERABILITIES",
                     "SKILLS", "SAVING THROWS", "ABILITIES", "CREATURE DESCRIPTIONS",
                     "CREATURE STAT BLOCKS", "APPENDIX A: MAGIC ITEMS", "APPENDIX B: CREATURES",
                     "ITEM DESCRIPTIONS", "USING A MAGIC ITEM"}

# Short words that form real compounds ("star-in-a-circle", "mother-of-pearl").
FUNCTION_WORDS = {"in", "of", "to", "on", "up", "by", "and", "or", "the", "a", "an"}
# Prefixes that form printed compounds but are too short to enter the
# three-letter vocabulary.
COMPOUND_PREFIXES = {"non", "semi", "anti", "multi", "co", "pre", "post"}
# Right-hand fragments that are almost always a broken word, not a compound.
HYPHEN_FRAGMENTS = {"ing", "ed", "ly", "tion", "sion", "ment", "ness", "er", "est", "ous", "ive"}


def _norm_heading(text: str) -> str:
    return re.sub(r"[^A-Z0-9]+", " ", text.upper()).strip()


def _heading_collapsed(text: str) -> str:
    """Collapse a heading for matching; normalize CHAPTER to CH.

    The PDF letter-spaces some chapter labels (``CHAP T ER 3``); removing all
    non-alphanumerics rejoins them.  The table of contents writes chapter
    headings as ``Ch. 3``, so the leading CHAPTER is folded to CH.
    """
    value = re.sub(r"[^A-Z0-9]+", "", text.upper())
    return re.sub(r"^CHAPTER(?=\d)", "CH", value)


MAIN_HEADING_NORMS = {_norm_heading(k) for k in ADVENTURE_TOC} | {
    _norm_heading(x) for x in NPC_HEADINGS | CREATURE_HEADINGS | EXTRA_HEADINGS}
MAIN_HEADING_COLLAPSED = {_heading_collapsed(k) for k in ADVENTURE_TOC} | {
    re.sub(r"[^A-Z0-9]+", "", k) for k in MAIN_HEADING_NORMS}
CHAPTER_DISPLAY = {_heading_collapsed(k): k for k in ADVENTURE_TOC if k.startswith("Ch.")}
CHAPTER_TITLE_COLLAPSED = {
    _heading_collapsed(k.split(":", 1)[1]) for k in ADVENTURE_TOC if k.startswith("Ch.") and ":" in k}
APPENDIX_DISPLAY = {
    "APPENDIXA": "Appendix A: Magic Items",
    "APPENDIXB": "Appendix B: Creatures",
    "APPENDIXAMAGICITEMS": "Appendix A: Magic Items",
    "APPENDIXBCREATURES": "Appendix B: Creatures",
}
APPENDIX_CREATURE_COLLAPSED = {
    re.sub(r"[^A-Z0-9]+", "", x) for x in CREATURE_HEADINGS | NPC_HEADINGS}


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _text_sha(text: str) -> str:
    return _sha256(text.encode("utf-8"))


def _slug(text: str) -> str:
    value = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return value or "section"


def _space_medians(page: fitz.Page) -> dict:
    """Median space advance per (font, rounded size) on this page."""
    buckets = defaultdict(list)
    for block in page.get_text("rawdict")["blocks"]:
        if block.get("type") != 0:
            continue
        for line in block.get("lines", []):
            for span in line.get("spans", []):
                key = (span.get("font", ""), round(float(span.get("size", 0)), 2))
                for char in span.get("chars", []):
                    if char["c"] == " ":
                        buckets[key].append(char["bbox"][2] - char["bbox"][0])
    return {key: statistics.median(values) for key, values in buckets.items() if values}


def _line_text(line: dict, medians: dict) -> tuple[str, str, list[dict]]:
    """Return (raw, repaired, correction_candidates) for one PDF line."""
    chars = []
    for span in line.get("spans", []):
        key = (span.get("font", ""), round(float(span.get("size", 0)), 2))
        normal = medians.get(key, 0.0)
        size = float(span.get("size", 0)) or 0.0
        for char in span.get("chars", []):
            chars.append((char, normal, size))
    if not chars:
        raw = "".join(span.get("text", "") for span in line.get("spans", []))
        return raw, raw, []
    raw = "".join(char["c"] for char, _, _ in chars)
    repaired = []
    records = []
    for index, (char, normal, size) in enumerate(chars):
        value = char["c"]
        if value == " ":
            width = char["bbox"][2] - char["bbox"][0]
            if normal and width < normal * 0.8:
                continue
        if value in ("-", "­"):
            width = char["bbox"][2] - char["bbox"][0]
            wide = bool(size) and width / size >= 0.75
            prev = chars[index - 1][0]["c"] if index else ""
            nxt = chars[index + 1][0]["c"] if index + 1 < len(chars) else ""
            alphabetic_neighbour = prev.isalpha() and (nxt.isalpha() or not nxt)
            if wide and alphabetic_neighbour:
                # In this PDF the printed em dash is often encoded as a
                # hyphen or soft hyphen glyph.  Its advance is about 0.9 em,
                # while a real hyphen is about 0.3 em; the width is decided
                # by the glyph itself, not by the line-break convention.
                repaired.append("—")
                records.append({"kind": "em_dash_glyph", "old": value, "new": "—",
                                "raw_start": index, "raw_end": index + 1,
                                "reason": "glyph_width_em_dash"})
                continue
        repaired.append(value)
    clean = "".join(repaired)
    if raw != clean:
        sm = difflib.SequenceMatcher(a=raw, b=clean, autojunk=False)
        for tag, a0, a1, b0, b1 in sm.get_opcodes():
            if tag == "equal":
                continue
            if any(r.get("raw_start") == a0 for r in records):
                continue
            records.append({"kind": "narrow_space", "old": raw[a0:a1], "new": clean[b0:b1],
                            "raw_start": a0, "raw_end": a1,
                            "reason": "font_aware_narrow_space_removal"})
    return raw, clean, records


def _alpha_upper_ratio(text: str) -> float:
    alpha = [c for c in text if c.isalpha()]
    if not alpha:
        return 0.0
    return sum(c.isupper() for c in alpha) / len(alpha)


def _is_main_heading(text: str, max_size: float, physical: int | None = None) -> bool:
    stripped = re.sub(r"\s+", " ", text).strip()
    if not stripped or len(stripped) > 140:
        return False
    if physical is not None and 69 <= physical <= 81:
        collapsed = re.sub(r"[^A-Z0-9]+", "", stripped.upper())
        if collapsed in APPENDIX_CREATURE_COLLAPSED and max_size >= 7.2:
            return True
    # Structural labels are headings even when the map page sets them smaller
    # than body text (e.g. "MAP 2: DRAGON'S REST" on a full-page map).
    if (re.match(r"^(MAP|CHAPTER|APPENDIX|PART)\s+\d", stripped, re.I)
            and _alpha_upper_ratio(stripped) >= 0.8):
        return True
    if max_size < 7.2:
        return False
    normalized = _norm_heading(stripped)
    collapsed = _heading_collapsed(stripped)
    if normalized in MAIN_HEADING_NORMS or collapsed in MAIN_HEADING_COLLAPSED:
        return True
    # A chapter number or title printed on its own line ("CHAP T ER 3",
    # "C URSED SHIPWRECK"); the display heading uses the table-of-contents
    # form.  The text itself is never rewritten by this match.
    if re.fullmatch(r"CH\d", collapsed) and _alpha_upper_ratio(stripped) >= 0.8:
        return True
    if collapsed in CHAPTER_TITLE_COLLAPSED and _alpha_upper_ratio(stripped) >= 0.8:
        return True
    if collapsed in APPENDIX_DISPLAY and _alpha_upper_ratio(stripped) >= 0.8:
        return True
    # Room / area headings: A1:, B2:, Al: (font maps 1 to l), D 4 :, etc.
    if re.match(r"^[A-D]\s*[1-9lI]\s*:", stripped) and _alpha_upper_ratio(stripped) >= 0.8:
        return True
    if stripped.upper() in NPC_HEADINGS and _alpha_upper_ratio(stripped) >= 0.8:
        return True
    return False


_SUFFIXES = ("ing", "ed", "ly", "ion", "ation", "ity", "ness", "ment", "able", "ible", "ous", "ive", "er", "est", "s")


def _keep_compound_hyphen(left_word: str, right_word: str, vocabulary: set[str]) -> bool:
    """Decide whether a line-break hyphen belongs to a printed compound.

    A hyphen at a line end is ambiguous in this PDF: it can be a discretionary
    syllable break or the hyphen of a real compound that happened to break
    there.  Keep it only when both sides are words attested intact elsewhere
    and the joined spelling is not itself attested as one word.
    """
    if not left_word or not right_word:
        return False
    if _attested(left_word + right_word, vocabulary):
        return False
    left_ok = (len(left_word) >= 3 and _attested(left_word, vocabulary)) or left_word in COMPOUND_PREFIXES
    right_ok = right_word in FUNCTION_WORDS or (len(right_word) >= 3 and _attested(right_word, vocabulary))
    return left_ok and right_ok and right_word not in HYPHEN_FRAGMENTS


def _join_lines(parts: list[str], vocabulary: set[str], common: set[str],
                corrections: list[dict], page: int) -> str:
    parts = [re.sub(r"\s+", " ", part).strip() for part in parts if part.strip()]
    if not parts:
        return ""
    out = parts[0]
    for nxt in parts[1:]:
        nxt = nxt.strip()
        if not nxt:
            continue
        if out.endswith("­"):
            left = out[:-1]
            token_left = re.search(r"([A-Za-z]+)$", left)
            token_right = re.match(r"([A-Za-z]+)", nxt)
            merged = (token_left.group(1) + token_right.group(1)) if token_left and token_right else ""
            # U+00AD marks a hyphen at a line break.  It is usually a
            # discretionary syllable break, but it can also be the hyphen of
            # a printed compound ("glass-/shielded"); _keep_compound_hyphen
            # separates the two using intact spellings elsewhere in the book.
            reason = ("soft_hyphen_vocabulary_merge" if merged and merged.lower() in vocabulary
                      else "soft_hyphen_discretionary_merge")
            left_word = token_left.group(1).lower() if token_left else ""
            right_word = token_right.group(1).lower() if token_right else ""
            if _keep_compound_hyphen(left_word, right_word, vocabulary):
                # Two independently attested words joined by a soft hyphen:
                # this is a printed compound that happened to break at the
                # line end ("glass-/shielded"), not a syllable break.
                corrections.append({"kind": "soft_hyphen", "old": out[-28:] + " " + nxt[:28],
                                    "new": left[-28:] + "-" + nxt[:28], "page": page,
                                    "reason": "soft_hyphen_compound_keep"})
                out = left + "-" + nxt
            else:
                corrections.append({"kind": "soft_hyphen", "old": out[-28:] + " " + nxt[:28],
                                    "new": left[-28:] + nxt[:28], "page": page,
                                    "reason": reason})
                out = left + nxt
        elif out.endswith("—"):
            out = out + nxt
        elif out.endswith("-") and nxt[:1].islower():
            left_token = re.search(r"([A-Za-z0-9]+)-$", out)
            right_token = re.match(r"([A-Za-z0-9]+)", nxt)
            left_word = left_token.group(1).lower() if left_token else ""
            right_word = right_token.group(1).lower() if right_token else ""
            if _keep_compound_hyphen(left_word, right_word, vocabulary):
                out = out + nxt
            else:
                out = out[:-1] + nxt
        else:
            # A line break can split a word because of the PDF's glyph spacing.
            # Merge only when the concatenation is a book word and the left
            # fragment is not itself a common standalone word.
            token_left = re.search(r"([A-Za-z]+)$", out)
            token_right = re.match(r"([A-Za-z]+)", nxt)
            if token_left and token_right:
                left, right = token_left.group(1), token_right.group(1)
                merged = (left + right).lower()
                if (merged in vocabulary and left.lower() not in common
                        and len(left) <= 6 and len(right) >= 1):
                    corrections.append({"kind": "line_break_word_merge",
                                        "old": out[-28:] + " " + nxt[:28],
                                        "new": out[:-len(left)] + left + nxt[:28], "page": page,
                                        "reason": "line_break_vocabulary_merge"})
                    out = out + nxt
                    out = re.sub(r" {2,}", " ", out)
                    continue
            out = out + " " + nxt
    # Soft hyphens that survived the line loop are still discretionary breaks.
    # Remove them; the spelling is already joined in the printed word.
    def soft(match):
        left = re.search(r"([A-Za-z]+)$", out[:match.start()])
        right = re.match(r"([A-Za-z]+)", out[match.end():])
        merged = (left.group(1) + right.group(1)).lower() if left and right else ""
        reason = ("inline_soft_hyphen_vocabulary" if merged and merged in vocabulary
                  else "inline_soft_hyphen_discretionary")
        corrections.append({"kind": "soft_hyphen_inline", "old": out[max(0, match.start() - 20):match.end() + 20],
                            "new": "", "page": page, "reason": reason})
        return ""
    out = re.sub(r"­\s*", soft, out)
    out = re.sub(r"\s*—\s*", "—", out)
    return re.sub(r" {2,}", " ", out).strip()


def _repair_mechanics(text: str, page: int, corrections: list[dict]) -> str:
    """Deterministic, conservative repairs for mechanical values.

    Each rule is applied only in a narrow context and records old/new.  Rules
    that would guess a glyph substitution are deliberately absent; those are
    reported as quality flags instead.
    """
    rules = [
        (r"\bDC(?=\d)", "DC ", "restore_dc_space"),
        (r"\bAC(?=\d)", "AC ", "restore_ac_space"),
        (r"\bHP(?=\d)", "HP ", "restore_hp_space"),
        (r"(?<=\d)(?=(?:gp|pp|sp|cp|ep|ft|lb)\b)", " ", "restore_unit_space"),
        (r"(?<=\d) (?=\d)", "", "digit_space_join"),
        (r"\bld(?=\d)", "1d", "dice_leading_l_to_1"),
        (r"(?<=\d)dl(?=\d)", "d1", "dice_inner_l_to_1"),
        (r"\bldlO\b", "1d10", "dice_ldlO_to_1d10"),
        (r"\bdlOO\b", "d100", "dice_dlOO_to_d100"),
        (r"\bdlO\b", "d10", "dice_dlO_to_d10"),
        (r"\bdl2\b", "d12", "dice_dl2_to_d12"),
        (r"\bof2\b", "of 2", "missing_space"),
        (r"\bowl bear\b", "owlbear", "missing_space"),
        (r"\(\+O\)", "(+0)", "modifier_O_to_zero"),
        (r"\(-O\)", "(-0)", "modifier_O_to_zero"),
        (r"\+O\b", "+0", "modifier_O_to_zero"),
        (r"\bACT I O N S\b", "ACTIONS", "heading_spacing"),
        (r"\bACTI ONS\b", "ACTIONS", "heading_spacing"),
        (r"\bACTIO N S\b", "ACTIONS", "heading_spacing"),
        (r"\bBON US ACTIONS\b", "BONUS ACTIONS", "heading_spacing"),
        (r"\bChallenge l\b", "Challenge 1", "challenge_l_to_1"),
        (r"\blgnan\b", "Ignan", "glyph_l_to_I"),
        (r"Languages - (?=Challenge)", "Languages — ", "stat_block_em_dash"),
        (r"\bTurs\b", "THIS", "glyph_Turs"),
        (r"\bTlus\b", "THIS", "glyph_Tlus"),
        (r"\+l\b", "+1", "plus_l_to_1"),
        (r"\bisa\b", "is a", "restore_word_space"),
        (r"(?<=[A-Za-z])·\s*(?=[A-Za-z])", "", "middle_dot_hyphen"),
        (r"\bDC (?=\d)", "DC ", "dc_normalize"),
        (r"\bAl(?=\s*:)", "A1", "heading_al_to_a1"),
        (r"\bD (?=\d\s*:)", "D", "heading_d_space"),
        # Font/glyph substitutions verified against the page image for the
        # named contexts only.  Unverified candidates stay in quality_flags.
        (r"Scholar's\]ournal", "Scholar's Journal", "glyph_J_to_bracket"),
        (r"\bAoods\b", "floods", "glyph_fl_ligature"),
        (r"\bAoor\b", "floor", "glyph_fl_ligature"),
        (r"\bl<ITCHEN\b", "KITCHEN", "glyph_K_to_l_angle"),
        (r"(?<=area )Dl\b", "D1", "glyph_l_to_digit_1"),
        (r"(?<=area )Al\b", "A1", "glyph_l_to_digit_1"),
        (r"(?<=area )BS\b", "B5", "glyph_S_to_digit_5"),
        (r"\bofthis\b", "of this", "missing_space"),
        (r"\bofhealing\b", "of healing", "missing_space"),
        (r"\bofwater\b", "of water", "missing_space"),
        (r"\binthe\b", "in the", "missing_space"),
        (r"\btothe\b", "to the", "missing_space"),
        (r"\bonthe\b", "on the", "missing_space"),
        (r"\bforthe\b", "for the", "missing_space"),
    ]
    out = text
    for pattern, replacement, kind in rules:
        def repl(match):
            corrections.append({"kind": kind, "old": match.group(0),
                                "new": match.expand(replacement) if "\\" in replacement else replacement,
                                "page": page, "reason": "deterministic_mechanical_repair"})
            return match.expand(replacement) if "\\" in replacement else replacement
        out = re.sub(pattern, repl, out)
    return out


def _quality_flags(text: str) -> list[str]:
    flags = []
    if re.search(r"\bld\d", text):
        flags.append("suspicious_ld_dice")
    if (re.search(r"\d \d", text)
            and "Score Modifier" not in text and "Spell Level" not in text):
        flags.append("suspicious_digit_space")
    if re.search(r"\b(?:Aoods|Aoor|Aesh|Aame|Alames|Aight|Aow)\b", text):
        flags.append("suspicious_fl_ligature")
    if "]" in text:
        flags.append("bracket_glyph")
    if "l<" in text:
        flags.append("angle_glyph")
    if "­" in text:
        flags.append("soft_hyphen_remaining")
    return sorted(set(flags))


def _page_blocks(page: fitz.Page, medians: dict) -> tuple[list[dict], list[dict]]:
    width, height = page.rect.width, page.rect.height
    raw_blocks = [b for b in page.get_text("rawdict")["blocks"] if b.get("type") == 0]
    items = []
    for block in raw_blocks:
        lines = []
        for line in block.get("lines", []):
            raw, clean, records = _line_text(line, medians)
            if not clean.strip():
                continue
            spans = line.get("spans", [])
            max_size = max((s.get("size", 0) for s in spans), default=0)
            x0, y0, x1, y1 = line["bbox"]
            lines.append({"raw": raw, "clean": clean, "records": records,
                          "size": max_size, "bbox": [x0, y0, x1, y1],
                          "heading": _is_main_heading(clean, max_size, page.number + 1)})
        if not lines:
            continue
        text = " ".join(l["clean"] for l in lines).strip()
        x0, y0, x1, y1 = block["bbox"]
        items.append({"lines": lines, "text": text, "bbox": [x0, y0, x1, y1],
                      "column": 0 if (x0 + x1) / 2 < width / 2 else 1,
                      "heading": any(l["heading"] for l in lines)})
    body, layout = [], []
    for item in items:
        y0, y1 = item["bbox"][1], item["bbox"][3]
        text = item["text"].strip()
        is_footer = y0 > height * 0.93 and (
            re.fullmatch(r"\d{1,3}", text) is not None
            or re.match(r"^(CHAPTER|APPENDIX)\b", text, re.I) is not None
            or len(text) < 80)
        if is_footer:
            layout.append({"kind": "footer", "text": text, "bbox": item["bbox"]})
        else:
            body.append(item)
    left = sorted([i for i in body if i["column"] == 0], key=lambda i: (i["bbox"][1], i["bbox"][0]))
    right = sorted([i for i in body if i["column"] == 1], key=lambda i: (i["bbox"][1], i["bbox"][0]))
    ordered = left + right
    result = []
    for item in ordered:
        if not item["heading"]:
            result.append(item)
            continue
        heading_lines = [l for l in item["lines"] if l["heading"]]
        body_lines = [l for l in item["lines"] if not l["heading"]]
        if heading_lines:
            result.append({"lines": heading_lines,
                           "text": " ".join(l["clean"] for l in heading_lines).strip(),
                           "bbox": [min(l["bbox"][0] for l in heading_lines),
                                    min(l["bbox"][1] for l in heading_lines),
                                    max(l["bbox"][2] for l in heading_lines),
                                    max(l["bbox"][3] for l in heading_lines)],
                           "column": item["column"], "heading": True})
        if body_lines:
            result.append({"lines": body_lines,
                           "text": " ".join(l["clean"] for l in body_lines).strip(),
                           "bbox": [min(l["bbox"][0] for l in body_lines),
                                    min(l["bbox"][1] for l in body_lines),
                                    max(l["bbox"][2] for l in body_lines),
                                    max(l["bbox"][3] for l in body_lines)],
                           "column": item["column"], "heading": False})
    paragraphs = []
    for item in result:
        if not paragraphs:
            paragraphs.append({"lines": list(item["lines"]), "heading": item["heading"],
                               "bbox": item["bbox"], "column": item["column"]})
            continue
        prev = paragraphs[-1]
        gap = item["bbox"][1] - prev["bbox"][3]
        prev_single = len(prev["lines"]) == 1
        cur_single = len(item["lines"]) == 1
        same_column = prev["column"] == item["column"]
        boundary = prev["column"] == 0 and item["column"] == 1
        prev_text = " ".join(line["clean"] for line in prev["lines"]).strip()
        continues = not re.search(r'[.!?…:;"”’)]\s*$', prev_text)
        merge = (not prev["heading"] and not item["heading"] and (
            (same_column and prev_single and cur_single and gap <= 6.0)
            or (continues and (same_column or boundary))))
        if merge:
            prev["lines"].extend(item["lines"])
            prev["bbox"][2] = max(prev["bbox"][2], item["bbox"][2])
            prev["bbox"][3] = max(prev["bbox"][3], item["bbox"][3])
            prev["line_run"] = True
        else:
            paragraphs.append({"lines": list(item["lines"]), "heading": item["heading"],
                               "bbox": item["bbox"], "column": item["column"]})
    return paragraphs, layout


def _build_vocabulary(pages: list[dict]) -> tuple[set[str], set[str]]:
    counts = Counter()
    for page in pages:
        lines = page["raw"].splitlines()
        for index, raw_line in enumerate(lines):
            line = raw_line
            previous_broke = (index > 0 and re.search(r"[­-]\s*$", lines[index - 1]) is not None)
            if re.search(r"[­-]\s*$", line):
                # Drop the fragment before the line-break hyphen.
                line = re.sub(r"[A-Za-z]+[­-]\s*$", "", line)
            if previous_broke:
                # Drop the continuation fragment at the start of this line.
                line = re.sub(r"^([^A-Za-z]*)[A-Za-z]+", r"\1", line)
            for token in re.findall(r"[A-Za-z]{3,}", line):
                counts[token.lower()] += 1
    common = {token for token, _ in counts.most_common(250)}
    return set(counts), common


def _attested(word: str, vocabulary: set[str]) -> bool:
    if not word:
        return False
    if word in vocabulary:
        return True
    for suffix in ("s", "es", "ed", "d", "ing"):
        if word.endswith(suffix) and word[: -len(suffix)] in vocabulary:
            return True
    return False


def _extract(pdf_path: Path) -> dict:
    doc = fitz.open(pdf_path)
    pages = []
    for index in range(doc.page_count):
        page = doc[index]
        medians = _space_medians(page)
        paragraphs, layout = _page_blocks(page, medians)
        raw_text = page.get_text("text")
        pages.append({"index": index, "physical": index + 1, "raw": raw_text,
                      "paragraphs": paragraphs, "layout": layout,
                      "chars": len(raw_text), "images": len(page.get_images())})
    vocabulary, common = _build_vocabulary(pages)
    for page in pages:
        text_parts, corrections = [], []
        for paragraph in page["paragraphs"]:
            parts = [line["clean"] for line in paragraph["lines"]]
            joined = _join_lines(parts, vocabulary, common, corrections, page["physical"])
            joined = _repair_mechanics(joined, page["physical"], corrections)
            if joined.startswith("\\ "):
                corrections.append({"kind": "layout_artifact", "old": "\\ ", "new": "",
                                    "page": page["physical"], "reason": "leading_map_marker"})
                joined = joined[2:]
            if re.fullmatch(r"[\\·•\-–—\s]+", joined):
                corrections.append({"kind": "layout_artifact", "old": joined, "new": "",
                                    "page": page["physical"], "reason": "non_text_map_or_rule_marker"})
                paragraph["text"] = ""
                continue
            for line in paragraph["lines"]:
                for record in line["records"]:
                    record["page"] = page["physical"]
                    corrections.append(record)
            paragraph["text"] = joined
            text_parts.append(joined)
        page["canonical"] = "\n\n".join(text_parts).strip() + ("\n" if text_parts else "")
        page["corrections"] = corrections
        page["quality_flags"] = _quality_flags(page["canonical"])
    return {"doc": doc, "pages": pages, "vocabulary": vocabulary}


def _layout_label(text: str) -> bool:
    """Map/deck labels that are layout, not room prose."""
    value = re.sub(r"\s+", " ", (text or "").strip())
    if not value or len(value) > 180:
        return False
    upper = value.upper()
    if re.match(r"^(UPPER DECK|LOWER DECK|MAIN DECK|HOLD)\b", value, re.I) and _alpha_upper_ratio(value) >= 0.8:
        return True
    if re.match(r"^MAP \d", value, re.I) and ("DECK" in upper or "MAP" in upper):
        return True
    # Map titles and deck labels ("THE WRECK OF COMPASS ROSE / MAIN DECK")
    # are artwork labels, not room prose, even when the OCR mangles a label.
    if (len(value) <= 120 and "DECK" in upper
            and _alpha_upper_ratio(value) >= 0.8):
        return True
    return False


def _display_heading(text: str | None) -> str | None:
    if not text:
        return text
    value = re.sub(r"\b([A-D])l(?=\s*:)", lambda m: m.group(1) + "1", text)
    value = re.sub(r"\b([A-D])\s+(\d)\s*:", lambda m: m.group(1) + m.group(2) + ":", value)
    value = re.sub(r"\b([A-D])(\d)\s*:", lambda m: m.group(1) + m.group(2) + ":", value)
    value = re.sub(r"^\.\s*", "", value)
    value = value.replace('ADV"ENTURE', "ADVENTURE")
    value = value.replace("BAHAM UT", "BAHAMUT").replace("CLtFFTOP", "CLIFFTOP")
    value = value.replace("KO BOLDS", "KOBOLDS")
    appendix = APPENDIX_DISPLAY.get(_heading_collapsed(value))
    if appendix:
        return appendix
    chapter = CHAPTER_DISPLAY.get(_heading_collapsed(value))
    if chapter:
        return chapter
    return value


def _reorder_ability_rows(text: str) -> str:
    """Put a six-row ability block in printed STR/DEX/CON/INT/WIS/CHA order.

    The column reader sometimes emits the six rows in a scrambled order.  The
    values are never changed; only the row order is restored.
    """
    row = r"(?:STR|DEX|CON|INT|WIS|CHA) \d+ \([+-]\d+\)"
    pattern = re.compile(r"(?:" + row + r"\s*){6}")

    def repl(match):
        rows = re.findall(row, match.group(0))
        by_name = {value.split()[0]: value for value in rows}
        if set(by_name) != {"STR", "DEX", "CON", "INT", "WIS", "CHA"}:
            return match.group(0)
        trailing = re.search(r"\s*$", match.group(0)).group(0)
        return "\n\n".join(by_name[name] for name in ("STR", "DEX", "CON", "INT", "WIS", "CHA")) + trailing

    return pattern.sub(repl, text)


def _unit_id(physical: int, heading: str | None, seq: int) -> str:
    suffix = _slug(_display_heading(heading) or heading) if heading else f"p{physical:03d}"
    return f"SW-SRC-{physical:03d}-{seq:02d}-{suffix}"


def _part_for_page(physical: int) -> str:
    if physical == 1:
        return "cover"
    if 2 <= physical <= 33:
        return "rulebook"
    if 34 <= physical <= 81:
        return "adventure"
    if 82 <= physical <= 91:
        return "character_sheets"
    if 92 <= physical <= 94:
        return "maps"
    return "unknown"


def _printed_page(physical: int) -> int | None:
    if 2 <= physical <= 33:
        return physical - 1
    if 34 <= physical <= 81:
        return physical - 33
    return None


def _apply_manual(page: dict, rules: list[dict]) -> tuple[list[dict], list[dict]]:
    """Apply page-scoped corrections; report rules that did not match."""
    applied, skipped = [], []
    for rule in rules:
        old, new = rule.get("old"), rule.get("new")
        if not isinstance(old, str) or not isinstance(new, str) or old == new:
            continue
        count = 0
        for paragraph in page["paragraphs"]:
            if old in paragraph["text"]:
                count += paragraph["text"].count(old)
                paragraph["text"] = paragraph["text"].replace(old, new)
        matched = old in page["canonical"]
        if matched:
            page["canonical"] = page["canonical"].replace(old, new)
        if count or matched:
            applied.append({"kind": "manual_visual", "old": old, "new": new,
                            "page": page["physical"], "reason": rule.get("reason") or "visual_page_review",
                            "count": count})
        else:
            skipped.append({"page": page["physical"], **rule})
    return applied, skipped


def _build_units(pages: list[dict]) -> list[dict]:
    """Adventure split at main headings; other parts are one unit per page."""
    units, current = [], None
    seq_by_page = Counter()

    def start_unit(physical: int, heading: str | None) -> dict:
        seq_by_page[physical] += 1
        unit = {"unit_id": _unit_id(physical, heading, seq_by_page[physical]),
                "heading": heading, "page_start": physical, "page_end": physical,
                "paragraphs": [], "part": _part_for_page(physical)}
        units.append(unit)
        return unit

    for page in pages:
        physical = page["physical"]
        part = _part_for_page(physical)
        if part != "adventure":
            current = None
            text = page["canonical"].strip()
            if text or part in ("maps", "cover"):
                unit = start_unit(physical, None)
                if text:
                    unit["paragraphs"].append(text)
            continue
        for paragraph in page["paragraphs"]:
            if not paragraph["heading"] and _layout_label(paragraph["text"]):
                pages[physical - 1]["corrections"].append({
                    "kind": "layout_artifact", "old": paragraph["text"], "new": "",
                    "page": physical, "reason": "map_or_deck_label_not_room_prose"})
                continue
            if paragraph["heading"]:
                heading = re.sub(r"\s+", " ", paragraph["text"]).strip()
                current = start_unit(physical, heading)
            elif current is None:
                current = start_unit(physical, None)
            current["paragraphs"].append(paragraph["text"])
            current["page_end"] = physical
    for unit in units:
        # The D4 "Clever Solutions" box is a left-column sidebar that the
        # column reader otherwise inserts between the trap sentence and its
        # right-column continuation. Move the sidebar block after the main
        # text so the trap effect stays contiguous.
        heading = (unit.get("heading") or "").upper()
        paragraphs = [p for p in unit.get("paragraphs") or [] if p.strip()]
        if heading.startswith("D4"):
            marker = "CLEVER SOLUTIONS"
            sidebar = next((i for i, p in enumerate(paragraphs) if marker in p), None)
            continuation = next((i for i, p in enumerate(paragraphs)
                                 if "spews out noxious green gas" in p), None)
            if sidebar is not None and continuation is not None and sidebar < continuation:
                head, sidebar_head = paragraphs[sidebar].split(marker, 1)
                before = paragraphs[:sidebar] + ([head.rstrip()] if head.strip() else [])
                after = paragraphs[continuation:]
                block = [marker + " " + sidebar_head.strip()] + paragraphs[sidebar + 1:continuation]
                unit["paragraphs"] = before + after + block
                pages[unit["page_start"] - 1]["corrections"].append({
                    "kind": "layout_reorder", "old": "CLEVER SOLUTIONS before trap continuation",
                    "new": "sidebar moved after main D4 text", "page": unit["page_start"],
                    "reason": "column_reader_sidebar_interrupted_trap_sentence"})
        body = "\n\n".join(p for p in unit.pop("paragraphs") if p.strip()).strip() + "\n"
        body = _reorder_ability_rows(body)
        unit["text"] = body
        unit["chars"] = len(body)
        unit["quality_flags"] = _quality_flags(body)
    return units


def _write_json(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")


def _write_jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as stream:
        for row in rows:
            stream.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")


def _render_pages(doc, out: Path, pages: list[int]) -> list[str]:
    target = out / "page-evidence"
    target.mkdir(parents=True, exist_ok=True)
    written = []
    for physical in pages:
        pix = doc[physical - 1].get_pixmap(dpi=144)
        path = target / f"page-{physical:03d}.png"
        pix.save(path)
        written.append(path.name)
    return written


def build(pdf_path: Path, out: Path, *, render_pages: list[int] | None = None,
          reviewed_pages: list[int] | None = None) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    data = _extract(pdf_path)
    doc, pages = data["doc"], data["pages"]
    manual_path = out / "manual-corrections.json"
    manual = {"schema": "stormwreck-manual-corrections/1", "pages": {}}
    manual_sha = None
    manual_skipped = []
    if manual_path.is_file():
        manual = json.loads(manual_path.read_text(encoding="utf-8"))
        manual_sha = _text_sha(manual_path.read_text(encoding="utf-8"))
        for page in pages:
            rules = (manual.get("pages") or {}).get(str(page["physical"])) or []
            applied, skipped = _apply_manual(page, rules)
            page["corrections"].extend(applied)
            manual_skipped.extend(skipped)

    raw_dir = out / "raw-pages"
    raw_dir.mkdir(parents=True, exist_ok=True)
    extraction = []
    layout_rows = []
    for page in pages:
        raw_path = raw_dir / f"page-{page['physical']:03d}.txt"
        raw_path.write_text(page["raw"], encoding="utf-8", newline="")
        extraction.append({"pdf_page_index": page["index"], "physical_page": page["physical"],
                           "chars": page["chars"], "images": page["images"],
                           "layout_items": len(page["layout"]),
                           "raw_sha256": _text_sha(page["raw"]),
                           "path": raw_path.relative_to(out).as_posix()})
        if page["layout"]:
            layout_rows.append({"physical_page": page["physical"], "items": page["layout"]})
    _write_json(out / "raw-pages" / "extraction.json", {
        "schema": SCHEMA, "extractor": "PyMuPDF", "extractor_version": fitz.__doc__,
        "created": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
        "source_sha256": _sha256(pdf_path.read_bytes()), "pages": extraction})
    _write_json(out / "raw-pages" / "layout.json", {
        "schema": SCHEMA, "note": "running headers, footers and bare page numbers kept as layout items, not canonical prose",
        "pages": layout_rows})

    units = _build_units(pages)
    reviewed = set(reviewed_pages or ())
    for unit in units:
        pages_in_unit = set(range(unit["page_start"], unit["page_end"] + 1))
        unit["proof_status"] = ("visual_reviewed" if pages_in_unit and pages_in_unit <= reviewed
                                else "machine_extracted_pending_visual_review")
    unit_rules = (manual.get("units") or {})
    for unit in units:
        for rule in unit_rules.get(unit["unit_id"], []):
            old, new = rule.get("old"), rule.get("new")
            if not (isinstance(old, str) and isinstance(new, str) and old in unit["text"]):
                manual_skipped.append({"unit_id": unit["unit_id"], **rule})
                continue
            count = unit["text"].count(old)
            unit["text"] = unit["text"].replace(old, new)
            unit["chars"] = len(unit["text"])
            unit["quality_flags"] = _quality_flags(unit["text"])
            pages[unit["page_start"] - 1]["corrections"].append({
                "kind": "manual_visual", "old": old, "new": new,
                "page": unit["page_start"], "unit_id": unit["unit_id"],
                "reason": rule.get("reason") or "visual_page_review", "count": count})
    unit_dir = out / "canonical-units"
    unit_dir.mkdir(parents=True, exist_ok=True)
    # A rebuild must not leave stale unit files from an earlier segmentation;
    # they would remain discoverable by the director read port.
    for stale in unit_dir.glob("*.md"):
        stale.unlink()
    unit_rows = []
    for unit in units:
        body = unit.pop("text")
        front = {
            "unit_id": unit["unit_id"], "heading": unit["heading"],
            "heading_normalized": _display_heading(unit["heading"]),
            "page_start": unit["page_start"], "page_end": unit["page_end"],
            "part": unit["part"], "schema": SCHEMA, "source_id": "stormwreck.pdf.2022",
            "printed_page_start": _printed_page(unit["page_start"]),
            "printed_page_end": _printed_page(unit["page_end"]),
            "text_sha256": _text_sha(body), "chars": len(body),
            "quality_flags": unit["quality_flags"],
            "proof_status": unit.get("proof_status") or "machine_extracted_pending_visual_review",
        }
        path = unit_dir / (front["unit_id"] + ".md")
        path.write_text("---\n" + json.dumps(front, ensure_ascii=False, indent=1, sort_keys=True)
                        + "\n---\n\n" + body, encoding="utf-8", newline="\n")
        unit_rows.append({**front, "path": path.relative_to(out).as_posix()})

    unit_by_page = {}
    for row in unit_rows:
        for physical in range(row["page_start"], row["page_end"] + 1):
            unit_by_page.setdefault(physical, []).append(row["unit_id"])
    coverage = []
    for page in pages:
        physical = page["physical"]
        part = _part_for_page(physical)
        coverage.append({"kind": "page", "physical_page": physical,
                         "pdf_page_index": page["index"], "printed_page": _printed_page(physical),
                         "part": part, "text_chars": page["chars"],
                         "unit_ids": unit_by_page.get(physical, []),
                         "destination": "reference_only" if part in ("character_sheets", "maps", "cover") else "structured_and_source_retained",
                         "reason": "page is inside the source layer; text retained in raw and canonical units",
                         "proof_status": "machine_extracted_pending_visual_review",
                         "quality_flags": page["quality_flags"]})
    for row in unit_rows:
        coverage.append({"kind": "unit", "unit_id": row["unit_id"], "heading": row["heading"],
                         "part": row["part"], "page_start": row["page_start"], "page_end": row["page_end"],
                         "destination": "structured_and_source_retained",
                         "reason": "canonical unit retained in full; index/records to reference it",
                         "proof_status": row["proof_status"],
                         "quality_flags": row["quality_flags"]})
    _write_jsonl(out / "coverage.jsonl", coverage)

    corrections = []
    for page in pages:
        for item in page["corrections"]:
            review = ("manual_rule_page_scoped" if item.get("kind") == "manual_visual"
                      else "machine_rule_pending_visual_review")
            corrections.append({"physical_page": page["physical"], **item,
                                "review_status": review})
    _write_jsonl(out / "corrections.jsonl", corrections)
    _write_json(out / "manual-unapplied.json", {
        "schema": "stormwreck-manual-unapplied/1",
        "note": "Rules that did not match the rebuilt text; the page/unit was checked and the rule is stale or the text changed.",
        "rules": manual_skipped})

    manifest = {
        "schema": SCHEMA,
        "source_id": "stormwreck.pdf.2022",
        "source": {"path": str(pdf_path), "sha256": _sha256(pdf_path.read_bytes()),
                   "bytes": pdf_path.stat().st_size, "pages": doc.page_count,
                   "language": "en", "title": "Dragons of Stormwreck Isle",
                   "edition": "D&D Starter Set, Wizards of the Coast, 2022"},
        "page_base": {"pdf_page_index": 0, "physical_page": 1},
        "printed_page_mapping": {"rulebook": "physical - 1 (2-33)",
                                 "adventure": "physical - 33 (34-81)",
                                 "character_sheets": "no adventure printed page (82-91)",
                                 "maps": "no printed page (92-94)"},
        "parts": [{"name": "cover", "physical_start": 1, "physical_end": 1},
                  {"name": "rulebook", "physical_start": 2, "physical_end": 33},
                  {"name": "adventure", "physical_start": 34, "physical_end": 81},
                  {"name": "character_sheets", "physical_start": 82, "physical_end": 91},
                  {"name": "maps", "physical_start": 92, "physical_end": 94}],
        "extractor": {"name": "PyMuPDF", "version": fitz.__doc__,
                      "raw_layer": "page.get_text('text'), unmodified",
                      "canonical_rules": ["font_aware_narrow_space_removal",
                                          "soft_hyphen_vocabulary_join",
                                          "line_break_vocabulary_merge",
                                          "hard_hyphen_line_join",
                                          "mechanical_number_repair",
                                          "footer_separation"]},
        "created": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
        "manual_corrections": {"path": manual_path.name if manual_sha else None,
                               "sha256": manual_sha,
                               "rules": (sum(len(v or []) for v in (manual.get("pages") or {}).values())
                                         + sum(len(v or []) for v in (manual.get("units") or {}).values()))},
        "visual_review": {"pages": sorted(reviewed),
                          "units": sum(1 for u in units if u.get("proof_status") == "visual_reviewed")},
        "counts": {"pages": doc.page_count, "units": len(unit_rows),
                   "corrections": len(corrections)},
        "private": True,
    }
    _write_json(out / "source-manifest.json", manifest)
    _write_json(out / "records" / "units.json", {"schema": SCHEMA, "units": unit_rows})
    if render_pages:
        _write_json(out / "review" / "rendered-pages.json",
                    {"pages": _render_pages(doc, out, render_pages)})
    doc.close()
    return manifest


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--pdf", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--render-pages", default="", help="comma separated physical page numbers")
    parser.add_argument("--reviewed-pages", default="",
                        help="comma separated physical pages actually checked against page images")
    args = parser.parse_args(argv)
    if not args.pdf.is_file():
        print(f"source PDF not found: {args.pdf}", file=sys.stderr)
        return 2
    render = [int(x) for x in args.render_pages.split(",") if x.strip()]
    reviewed = [int(x) for x in args.reviewed_pages.split(",") if x.strip()]
    manifest = build(args.pdf, args.out, render_pages=render, reviewed_pages=reviewed)
    print(json.dumps(manifest["counts"], ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
