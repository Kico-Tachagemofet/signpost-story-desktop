# -*- coding: utf-8 -*-
"""M2 Slice 1: Dual-path PDF/Markdown/TXT ingestion and semantic chunking.

Extracts clean text from `.pdf` (dual-column reading order, running
header/footer stripping, hyphenation and OCR dice repair, lazy RapidOCR /
vision callback fallback) and `.md`/`.markdown`/`.txt`, then splits content
into semantic ~3k-5.2k chunks without character-offset locks while keeping
D&D statblocks intact.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re
from typing import Callable, Optional


SUPPORTED_OCR_MODES = frozenset(("auto", "off", "force"))
SUPPORTED_EXTENSIONS = {
    ".pdf": "pdf",
    ".md": "markdown",
    ".markdown": "markdown",
    ".txt": "text",
}

OCR_MISSING_WARNING = "可安装 rapidocr-onnxruntime 启用离线扫描件识别"

_HYPHEN_BREAK_RE = re.compile(r"([A-Za-z])-\n([a-z])")
_OCR_DICE_RE = re.compile(r"\b[lI](d(?:4|6|8|10|12|20|100))\b")

_MD_HEADING_RE = re.compile(r"^\s{0,3}(#{1,6})\s+(.+?)\s*#*\s*$")
_EN_CHAPTER_RE = re.compile(
    r"^\s*(?:Chapter|Part|Act)\s+(?:\d+|[IVXLC]+|One|Two|Three|Four|Five|Six|Seven|Eight|Nine|Ten)\b"
    r"(?:\s*[:：.\-—–]\s*.*)?\s*$",
    re.I,
)
_EN_APPENDIX_RE = re.compile(
    r"^\s*Appendix(?:\s+(?:[A-Z]|\d+|[IVXLC]+))?(?:\s*[:：.\-—–]\s*.*)?\s*$",
    re.I,
)
_ZH_CHAPTER_RE = re.compile(
    r"^\s*第\s*[0-9一二三四五六七八九十百零两]+\s*[章幕部卷](?:\s*[:：.\-—–\s].*)?\s*$"
)
_ZH_SUBSECTION_RE = re.compile(
    r"^\s*第\s*[0-9一二三四五六七八九十百零两]+\s*[节回](?:\s*[:：.\-—–\s].*)?\s*$"
)
_ZH_APPENDIX_RE = re.compile(
    r"^\s*附录(?:\s*[A-Z0-9一二三四五六七八九十]+)?(?:\s*[:：.\-—–\s].*)?\s*$"
)
_AREA_HEADING_RE = re.compile(
    r"^\s*(?:(?:Area|Room|Location|Scene|区域|地点|场景)\s+)?[A-Z]{1,3}\d{1,3}[a-z]?"
    r"(?:\s*[.:：\-—–]\s*\S.*|\s+[—\-–]\s+\S.*)\s*$"
)
_OVERVIEW_HEADING_RE = re.compile(
    r"^\s*(?:Overview|Introduction|Background|Synopsis|Prologue|Epilogue|"
    r"Adventure\s+Hooks?|Running\s+the\s+Adventure|"
    r"概述|模组概述|故事背景|背景概述|背景介绍|引言|导言|序言|序幕|尾声|冒险钩子|人物表)"
    r"(?:\s*[:：\-—–]\s*.*)?\s*$",
    re.I,
)
_BESTIARY_HEADING_RE = re.compile(
    r"(?:Appendix|附录|Bestiary|Monsters?|Creatures?|Enemies?|Statblocks?|NPCs?|"
    r"怪物|图鉴|敌人|生物数据|非玩家角色)",
    re.I,
)

_OVERVIEW_CUES_RE = re.compile(
    r"(?:\b(?:overview|introduction|background|synopsis|prologue|epilogue|"
    r"adventure\s+hooks?|running\s+the\s+adventure|table\s+of\s+contents)\b|"
    r"(?:概述|模组概述|背景故事|故事背景|引言|导言|序言|序幕|尾声|冒险钩子|模组简介|人物表))",
    re.I,
)
_SCENE_AREA_CUES_RE = re.compile(
    r"(?:^\s*(?:#{1,6}\s+)?(?:(?:Area|Room|Location|Scene|区域|地点|场景)\s+)?[A-Z]{1,3}\d{1,3}[a-z]?\s*[.:：\-—–]|"
    r"^\s*(?:#{1,6}\s+)?第\s*[0-9一二三四五六七八九十百零两]+\s*[幕节])",
    re.M,
)

_AC_CUE_RE = re.compile(r"(?:\bArmor\s+Class\b|护甲等级|\bAC\s*[:：]?\s*\d+)", re.I)
_HP_CUE_RE = re.compile(r"(?:\bHit\s+Points\b|生命值|\bHP\s*[:：]?\s*\d+)", re.I)
_CR_CUE_RE = re.compile(r"(?:\bChallenge\b|挑战等级|\bCR\s*[:：]?\s*\d)", re.I)
_STAT_SECONDARY_RE = re.compile(
    r"(?:\b(?:Speed|Saving\s+Throws|Skills|Damage\s+(?:Vulnerabilities|Resistances|Immunities)|"
    r"Condition\s+Immunities|Senses|Languages|Proficiency\s+Bonus|Traits|Actions|Bonus\s+Actions|"
    r"Reactions|Legendary\s+Actions|Multiattack|Melee\s+Weapon\s+Attack|Ranged\s+Weapon\s+Attack)\b|"
    r"\bSTR\b.*\bDEX\b.*\bCON\b|"
    r"(?:速度|豁免|技能|伤害抗性|伤害免疫|状态免疫|感官|语言|熟练加值|特性|动作|附赠动作|反应|传奇动作|"
    r"多重攻击|近战武器攻击|远程武器攻击|力量.*敏捷.*体质))",
    re.I,
)
_CREATURE_TYPE_RE = re.compile(
    r"(?:\b(?:Tiny|Small|Medium|Large|Huge|Gargantuan)\s+"
    r"(?:aberration|beast|celestial|construct|dragon|elemental|fey|fiend|giant|"
    r"humanoid|monstrosity|ooze|plant|undead)\b|"
    r"(?:微型|小型|中型|大型|巨型|超巨型)(?:异怪|野兽|天界生物|构装体|龙类|元素|精类|邪魔|"
    r"巨人|类人生物|怪兽|泥怪|植物|不死生物))",
    re.I,
)
_ABILITY_SCORES_LINE_RE = re.compile(
    r"(?:\bSTR\b|\bDEX\b|\b力量\b|\b敏捷\b|\d+\s*\([+\-−]\d+\))"
)


class ModuleIngestError(Exception):
    """Structured error raised when a source document cannot be ingested."""

    def __init__(self, code: str, detail: str):
        super().__init__(detail)
        self.code = str(code)
        self.detail = str(detail)


@dataclass
class _Paragraph:
    page_num: int
    text: str
    heading_level: Optional[int] = None
    heading_title: Optional[str] = None
    is_statblock: bool = False


@dataclass
class _Unit:
    page_start: int
    page_end: int
    text: str
    heading_level: Optional[int] = None
    heading_title: Optional[str] = None
    is_statblock: bool = False
    section_title: str = ""
    section_kind: str = ""


def _fitz():
    try:
        import fitz
    except ImportError as exc:
        raise ModuleIngestError(
            "PDF_DEPENDENCY_MISSING",
            "缺少 PyMuPDF 依赖，请参考 scripts/requirements-source-build.txt 安装。",
        ) from exc
    return fitz


def _load_rapidocr():
    """Lazy-import RapidOCR only when scanned/garbled OCR is triggered."""
    try:
        from rapidocr_onnxruntime import RapidOCR
    except ImportError:
        return None
    return RapidOCR()


def _is_bad_char(ch: str) -> bool:
    code = ord(ch)
    if ch == "\ufffd":
        return True
    if (code < 32 and ch not in "\t\n\r\f\v") or code == 127:
        return True
    if 0xE000 <= code <= 0xF8FF or 0xF0000 <= code <= 0x10FFFF:
        return True
    return False


def _page_quality(text: str) -> tuple[int, float]:
    non_ws = 0
    bad = 0
    for ch in text:
        if ch.isspace():
            continue
        non_ws += 1
        if _is_bad_char(ch):
            bad += 1
    clean = non_ws - bad
    ratio = (bad / non_ws) if non_ws else 0.0
    return clean, ratio


def _strip_bad_chars(text: str) -> str:
    return "".join(ch for ch in text if not _is_bad_char(ch))


def _repair_text(text: str) -> str:
    cleaned = text.replace("\r\n", "\n").replace("\r", "\n")
    cleaned = re.sub(r"[ \t]+\n", "\n", cleaned)
    cleaned = _HYPHEN_BREAK_RE.sub(r"\1\2", cleaned)
    cleaned = _OCR_DICE_RE.sub(r"1\1", cleaned)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned.strip()


def _normalize_heading_key(text: str) -> str:
    return " ".join(re.sub(r"^#+\s*", "", text).strip().casefold().split())


def _normalize_margin_key(text: str) -> str:
    collapsed = " ".join(text.strip().casefold().split())
    return re.sub(r"\d+", "#", collapsed)


def _lines_from_dict_block(dict_blk: dict) -> list[dict]:
    lines: list[dict] = []
    for ln in dict_blk.get("lines") or ():
        bbox = ln.get("bbox")
        if not bbox or len(bbox) < 4:
            continue
        text = "".join(str(sp.get("text") or "") for sp in (ln.get("spans") or ()))
        if not text.strip():
            continue
        lines.append({
            "x0": float(bbox[0]),
            "y0": float(bbox[1]),
            "x1": float(bbox[2]),
            "y1": float(bbox[3]),
            "text": text.strip(),
        })
    return lines


def _pack_line_cluster(lines: list[dict], block_no: int) -> dict:
    return {
        "x0": min(ln["x0"] for ln in lines),
        "y0": min(ln["y0"] for ln in lines),
        "x1": max(ln["x1"] for ln in lines),
        "y1": max(ln["y1"] for ln in lines),
        "text": "\n".join(ln["text"] for ln in lines),
        "block_no": block_no,
    }


def _split_merged_two_col_block(blk: dict, dict_blk: dict, width: float) -> list[dict]:
    lines = _lines_from_dict_block(dict_blk)
    if not lines:
        return [blk]

    left_lines: list[dict] = []
    right_lines: list[dict] = []
    span_lines: list[dict] = []
    for ln in lines:
        side = _classify_block_column(ln, width)
        if side == "left":
            left_lines.append(ln)
        elif side == "right":
            right_lines.append(ln)
        else:
            span_lines.append(ln)

    if not (left_lines and right_lines):
        return [blk]

    has_overlap = any(
        min(l["y1"], r["y1"]) > max(l["y0"], r["y0"])
        for l in left_lines
        for r in right_lines
    )
    if not has_overlap:
        return [blk]

    span_lines.sort(key=lambda ln: (ln["y0"], ln["x0"]))
    left_lines.sort(key=lambda ln: (ln["y0"], ln["x0"]))
    right_lines.sort(key=lambda ln: (ln["y0"], ln["x0"]))

    span_mids = [(ln["y0"] + ln["y1"]) / 2.0 for ln in span_lines]

    def band_clusters(col_lines: list[dict]) -> list[dict]:
        bands: list[list[dict]] = [[] for _ in range(len(span_mids) + 1)]
        for ln in col_lines:
            mid = (ln["y0"] + ln["y1"]) / 2.0
            band_idx = 0
            while band_idx < len(span_mids) and mid >= span_mids[band_idx]:
                band_idx += 1
            bands[band_idx].append(ln)
        return [_pack_line_cluster(b, blk["block_no"]) for b in bands if b]

    result: list[dict] = []
    for ln in span_lines:
        result.append({**ln, "block_no": blk["block_no"]})
    result.extend(band_clusters(left_lines))
    result.extend(band_clusters(right_lines))
    return result


def _extract_pdf_blocks(page, width: float = 0.0) -> list[dict]:
    blocks: list[dict] = []
    for item in page.get_text("blocks", sort=False):
        if len(item) < 7 or item[6] != 0:
            continue
        raw = str(item[4] or "")
        if not raw.strip():
            continue
        blocks.append({
            "x0": float(item[0]),
            "y0": float(item[1]),
            "x1": float(item[2]),
            "y1": float(item[3]),
            "text": raw,
            "block_no": int(item[5]),
        })

    if width <= 0:
        return blocks

    need_dict_split = any(
        blk["x0"] < width * 0.40 and blk["x1"] > width * 0.60
        for blk in blocks
    )
    if not need_dict_split:
        return blocks

    try:
        page_dict = page.get_text("dict", sort=False)
    except Exception:
        return blocks
    if not isinstance(page_dict, dict):
        return blocks

    by_num: dict[int, dict] = {}
    by_bbox: dict[tuple[float, float, float, float], dict] = {}
    for dblk in page_dict.get("blocks") or ():
        if not isinstance(dblk, dict) or dblk.get("type") != 0:
            continue
        if "number" in dblk:
            by_num[int(dblk["number"])] = dblk
        bbox = dblk.get("bbox")
        if bbox and len(bbox) >= 4:
            key = tuple(round(float(v), 1) for v in bbox[:4])
            by_bbox[key] = dblk

    split_blocks: list[dict] = []
    for blk in blocks:
        if blk["x0"] < width * 0.40 and blk["x1"] > width * 0.60:
            key = (
                round(blk["x0"], 1),
                round(blk["y0"], 1),
                round(blk["x1"], 1),
                round(blk["y1"], 1),
            )
            dblk = by_num.get(blk["block_no"]) or by_bbox.get(key)
            if dblk is not None:
                split_blocks.extend(_split_merged_two_col_block(blk, dblk, width))
                continue
        split_blocks.append(blk)
    return split_blocks


def _strip_running_headers_footers(
    pages_blocks: list[list[dict]],
    page_sizes: list[tuple[float, float]],
) -> list[list[dict]]:
    if len(pages_blocks) < 2:
        return pages_blocks

    margin_pages: dict[tuple[str, str], set[int]] = {}
    candidates: list[list[tuple[int, str, str]]] = [[] for _ in pages_blocks]

    for page_idx, (blocks, (_width, height)) in enumerate(zip(pages_blocks, page_sizes)):
        if height <= 0:
            continue
        top_limit = height * 0.11
        bottom_limit = height * 0.89
        for blk_idx, blk in enumerate(blocks):
            stripped = blk["text"].strip()
            if not stripped or len(stripped) > 90 or stripped.count("\n") > 1:
                continue
            zone = ""
            if blk["y1"] <= top_limit:
                zone = "top"
            elif blk["y0"] >= bottom_limit:
                zone = "bottom"
            if not zone:
                continue
            norm = _normalize_margin_key(stripped)
            if not norm:
                continue
            margin_pages.setdefault((zone, norm), set()).add(page_idx)
            candidates[page_idx].append((blk_idx, zone, norm))

    repeated = {key for key, seen in margin_pages.items() if len(seen) >= 2}
    if not repeated:
        return pages_blocks

    filtered: list[list[dict]] = []
    for page_idx, blocks in enumerate(pages_blocks):
        drop_indices = {
            blk_idx
            for blk_idx, zone, norm in candidates[page_idx]
            if (zone, norm) in repeated
        }
        filtered.append([blk for idx, blk in enumerate(blocks) if idx not in drop_indices])
    return filtered


def _classify_block_column(blk: dict, width: float) -> str:
    left_limit = width * 0.54
    right_limit = width * 0.46
    mid = width * 0.50
    fits_left = blk["x1"] <= left_limit
    fits_right = blk["x0"] >= right_limit
    if fits_left and not fits_right:
        return "left"
    if fits_right and not fits_left:
        return "right"
    if fits_left and fits_right:
        if blk["x0"] >= mid:
            return "right"
        if blk["x1"] <= mid:
            return "left"
    return "span"


def _order_blocks_two_column(
    blocks: list[dict],
    width: float,
    page_toc_map: Optional[dict[str, int]] = None,
) -> list[dict]:
    if not blocks:
        return []
    if width <= 0:
        return sorted(blocks, key=lambda b: (round(b["y0"] / 3.0), b["x0"], b["y0"]))

    left: list[dict] = []
    right: list[dict] = []
    spanning: list[dict] = []
    for blk in blocks:
        side = _classify_block_column(blk, width)
        if side == "left":
            left.append(blk)
        elif side == "right":
            right.append(blk)
        else:
            spanning.append(blk)

    if not (left and right):
        return sorted(blocks, key=lambda b: (round(b["y0"] / 3.0), b["x0"], b["y0"]))

    # Promote unopposed single-line top-level / TOC headings in the left column (whose tight
    # glyph bbox didn't cross center) so they act as full-width vertical-band dividers.
    toc_map = page_toc_map or {}
    remaining_left: list[dict] = []
    for blk in left:
        stripped = blk["text"].strip()
        heading = _detect_heading(stripped, toc_map) if "\n" not in stripped else None
        overlaps_right = any(
            not (r["y1"] <= blk["y0"] or r["y0"] >= blk["y1"])
            for r in right
        )
        if heading is not None and heading[0] == 1 and not overlaps_right:
            spanning.append(blk)
        else:
            remaining_left.append(blk)
    left = remaining_left

    if not (left and right):
        return sorted(blocks, key=lambda b: (round(b["y0"] / 3.0), b["x0"], b["y0"]))

    spanning.sort(key=lambda b: (b["y0"], b["x0"]))
    left.sort(key=lambda b: (b["y0"], b["x0"]))
    right.sort(key=lambda b: (b["y0"], b["x0"]))

    ordered: list[dict] = []
    l_idx = 0
    r_idx = 0

    for span_blk in spanning:
        span_mid = (span_blk["y0"] + span_blk["y1"]) / 2.0
        while l_idx < len(left) and ((left[l_idx]["y0"] + left[l_idx]["y1"]) / 2.0) < span_mid:
            ordered.append(left[l_idx])
            l_idx += 1
        while r_idx < len(right) and ((right[r_idx]["y0"] + right[r_idx]["y1"]) / 2.0) < span_mid:
            ordered.append(right[r_idx])
            r_idx += 1
        ordered.append(span_blk)

    ordered.extend(left[l_idx:])
    ordered.extend(right[r_idx:])
    return ordered


def _parse_rapidocr_result(raw_result, img_width: float) -> str:
    items = raw_result[0] if isinstance(raw_result, tuple) and len(raw_result) == 2 else raw_result
    if items is None:
        return ""
    if isinstance(items, str):
        return items

    lines: list[str] = []
    boxes: list[dict] = []
    for entry in items:
        if isinstance(entry, str):
            if entry.strip():
                lines.append(entry.strip())
            continue
        if isinstance(entry, (list, tuple)) and len(entry) >= 2:
            box, text = entry[0], entry[1]
            if not isinstance(text, str) or not text.strip():
                continue
            lines.append(text.strip())
            if isinstance(box, (list, tuple)) and len(box) >= 4 and img_width > 0:
                try:
                    xs = [float(pt[0]) for pt in box]
                    ys = [float(pt[1]) for pt in box]
                except (TypeError, ValueError, IndexError):
                    continue
                if max(xs) > min(xs):
                    boxes.append({
                        "x0": min(xs),
                        "y0": min(ys),
                        "x1": max(xs),
                        "y1": max(ys),
                        "text": text.strip(),
                    })

    if boxes and len(boxes) == len(lines):
        left_cnt = sum(1 for b in boxes if _classify_block_column(b, img_width) == "left")
        right_cnt = sum(1 for b in boxes if _classify_block_column(b, img_width) == "right")
        if left_cnt >= 2 and right_cnt >= 2:
            ordered = _order_blocks_two_column(boxes, img_width)
            return "\n".join(b["text"] for b in ordered)
    return "\n".join(lines)


def _run_page_ocr(
    page,
    page_num: int,
    *,
    rapidocr_cache: dict,
    vision_ocr_fn: Optional[Callable[[bytes, int], str]],
) -> tuple[str, Optional[str]]:
    """Render page to 200-DPI PNG and run RapidOCR or vision_ocr_fn fallback."""
    pix = page.get_pixmap(dpi=200)
    png_bytes = pix.tobytes("png")
    img_width = float(getattr(pix, "width", 0) or 0)

    if not rapidocr_cache.get("checked"):
        rapidocr_cache["checked"] = True
        try:
            rapidocr_cache["engine"] = _load_rapidocr()
        except Exception as exc:
            rapidocr_cache["engine"] = None
            rapidocr_cache["error"] = str(exc)

    engine = rapidocr_cache.get("engine")
    if engine is not None:
        try:
            text = _parse_rapidocr_result(engine(png_bytes), img_width)
            if text.strip():
                return text, None
        except Exception as exc:
            rapidocr_cache["error"] = str(exc)

    if vision_ocr_fn is not None:
        try:
            text = str(vision_ocr_fn(png_bytes, page_num) or "")
            if text.strip():
                return text, None
        except Exception as exc:
            return "", f"第 {page_num} 页视觉 OCR 回调失败：{exc}"

    if engine is None:
        return "", "missing_engine"
    return "", f"第 {page_num} 页 OCR 未识别出有效文本。"


def _extract_pdf_pages(
    source_path: Path,
    *,
    ocr_mode: str,
    vision_ocr_fn: Optional[Callable[[bytes, int], str]],
) -> tuple[list[tuple[int, str]], list[dict], list[int], list[str], int]:
    fitz = _fitz()
    try:
        doc = fitz.open(str(source_path))
    except Exception as exc:
        raise ModuleIngestError("UNSUPPORTED_FORMAT", f"无法读取 PDF 文件：{exc}") from exc

    with doc:
        if getattr(doc, "needs_pass", False):
            raise ModuleIngestError("PDF_ENCRYPTED", "PDF 文件已加密受密码保护，请先解除密码后再导入。")
        page_count = len(doc)
        if page_count < 1:
            raise ModuleIngestError("EMPTY_DOCUMENT", "PDF 文件不包含任何页面。")

        toc: list[dict] = []
        for row in doc.get_toc():
            if len(row) >= 3 and str(row[1] or "").strip():
                raw_page = int(row[2]) if isinstance(row[2], int) else 1
                toc.append({
                    "level": max(1, int(row[0])),
                    "title": str(row[1]).strip(),
                    "page": min(page_count, max(1, raw_page)),
                })

        raw_pages_blocks: list[list[dict]] = []
        page_sizes: list[tuple[float, float]] = []
        page_has_media: list[bool] = []
        for idx in range(page_count):
            page = doc[idx]
            width = float(page.rect.width or 0.0)
            height = float(page.rect.height or 0.0)
            raw_pages_blocks.append(_extract_pdf_blocks(page, width=width))
            page_sizes.append((width, height))
            has_media = bool(page.get_images()) or bool(page.get_drawings())
            page_has_media.append(has_media)

        cleaned_blocks = _strip_running_headers_footers(raw_pages_blocks, page_sizes)

        pages_text: list[tuple[int, str]] = []
        ocr_pages: list[int] = []
        warnings: list[str] = []
        rapidocr_cache: dict = {}
        missing_engine_pages: list[int] = []
        ocr_off_pages: list[int] = []
        had_ocr_need = False

        toc_lookup_by_page: dict[int, dict[str, int]] = {}
        for entry in toc:
            toc_lookup_by_page.setdefault(entry["page"], {})[
                _normalize_heading_key(entry["title"])
            ] = entry["level"]

        for idx in range(page_count):
            page_num = idx + 1
            width, _height = page_sizes[idx]
            ordered = _order_blocks_two_column(
                cleaned_blocks[idx],
                width,
                page_toc_map=toc_lookup_by_page.get(page_num),
            )
            ordered_text = "\n\n".join(b["text"].strip() for b in ordered if b["text"].strip())
            clean_chars, bad_ratio = _page_quality(ordered_text)
            is_scanned_or_garbled = (
                (page_has_media[idx] and clean_chars < 40)
                or bad_ratio > 0.08
            )
            if is_scanned_or_garbled:
                had_ocr_need = True

            trigger_ocr = (ocr_mode == "force") or (ocr_mode == "auto" and is_scanned_or_garbled)
            if trigger_ocr:
                ocr_text, err_reason = _run_page_ocr(
                    doc[idx],
                    page_num,
                    rapidocr_cache=rapidocr_cache,
                    vision_ocr_fn=vision_ocr_fn,
                )
                if ocr_text.strip():
                    repaired = _repair_text(_strip_bad_chars(ocr_text))
                    if repaired:
                        ocr_pages.append(page_num)
                        pages_text.append((page_num, repaired))
                        continue
                if err_reason == "missing_engine":
                    missing_engine_pages.append(page_num)
                elif err_reason:
                    warnings.append(err_reason)

                # If force OCR was requested without an engine, keep clean text layer when readable.
                if not is_scanned_or_garbled and clean_chars >= 40:
                    repaired_fallback = _repair_text(_strip_bad_chars(ordered_text))
                    pages_text.append((page_num, repaired_fallback))
                else:
                    pages_text.append((page_num, ""))
                continue

            if is_scanned_or_garbled and ocr_mode == "off":
                ocr_off_pages.append(page_num)
                if bad_ratio > 0.08 and clean_chars < 40:
                    pages_text.append((page_num, ""))
                    continue

            repaired = _repair_text(_strip_bad_chars(ordered_text))
            pages_text.append((page_num, repaired))

        if missing_engine_pages:
            page_label = "、".join(str(p) for p in missing_engine_pages[:8])
            if len(missing_engine_pages) > 8:
                page_label += " 等"
            warnings.append(
                f"第 {page_label} 页需要 OCR 识别，未检测到离线 OCR 引擎；{OCR_MISSING_WARNING}。"
            )
        if ocr_off_pages:
            page_label = "、".join(str(p) for p in ocr_off_pages[:8])
            if len(ocr_off_pages) > 8:
                page_label += " 等"
            warnings.append(f"第 {page_label} 页疑似扫描件或存在乱码，但当前 ocr_mode=off，已跳过 OCR。")

        if not any(text.strip() for _, text in pages_text):
            if had_ocr_need:
                raise ModuleIngestError(
                    "OCR_REQUIRED",
                    f"未能从 PDF 提取有效文本（页面疑似扫描件或乱码）；{OCR_MISSING_WARNING}。",
                )
            raise ModuleIngestError("EMPTY_DOCUMENT", "PDF 文件未包含可提取的文本内容。")

        return pages_text, toc, ocr_pages, warnings, page_count


def _decode_text_file(source_path: Path) -> tuple[str, list[str]]:
    raw = source_path.read_bytes()
    if b"\x00" in raw:
        raise ModuleIngestError("UNSUPPORTED_FORMAT", "检测到二进制空字节，请确认输入为有效的文本或 PDF 文件。")
    warnings: list[str] = []
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        try:
            text = raw.decode("gb18030")
            warnings.append("文本文件非 UTF-8 编码，已自动按 GB18030 解码。")
        except UnicodeDecodeError as exc:
            raise ModuleIngestError("UNSUPPORTED_FORMAT", "文本文件无法解码为 UTF-8 或 GB18030。") from exc

    text = text.replace("\r\n", "\n").replace("\r", "\n")
    if not text.strip():
        raise ModuleIngestError("EMPTY_DOCUMENT", "文档内容为空，无法提取模组文本。")
    return text, warnings


def _detect_heading(line: str, page_toc_map: dict[str, int]) -> Optional[tuple[int, str]]:
    stripped = line.strip()
    if not stripped:
        return None

    md_match = _MD_HEADING_RE.match(stripped)
    if md_match:
        hashes, title = md_match.group(1), md_match.group(2).strip()
        if not title:
            return None
        level = len(hashes)
        if (
            _EN_CHAPTER_RE.match(title)
            or _EN_APPENDIX_RE.match(title)
            or _ZH_CHAPTER_RE.match(title)
            or _ZH_APPENDIX_RE.match(title)
            or _OVERVIEW_HEADING_RE.match(title)
        ):
            level = 1
        return level, title

    norm = _normalize_heading_key(stripped)
    if norm in page_toc_map and len(stripped) <= 120:
        return page_toc_map[norm], stripped

    if len(stripped) > 100:
        return None

    if (
        _EN_CHAPTER_RE.match(stripped)
        or _EN_APPENDIX_RE.match(stripped)
        or _ZH_CHAPTER_RE.match(stripped)
        or _ZH_APPENDIX_RE.match(stripped)
        or _OVERVIEW_HEADING_RE.match(stripped)
    ):
        return 1, stripped

    if _ZH_SUBSECTION_RE.match(stripped) or _AREA_HEADING_RE.match(stripped):
        return 2, stripped

    return None


def _extract_text_toc(text: str) -> list[dict]:
    toc: list[dict] = []
    for line in text.splitlines():
        heading = _detect_heading(line, {})
        if heading is not None:
            level, title = heading
            toc.append({"level": level, "title": title, "page": 1})
    return toc


def _is_statblock_core_para(text: str) -> bool:
    has_ac = bool(_AC_CUE_RE.search(text))
    has_hp = bool(_HP_CUE_RE.search(text))
    has_cr = bool(_CR_CUE_RE.search(text))
    has_secondary = bool(_STAT_SECONDARY_RE.search(text))
    return (has_ac and has_hp) or ((has_ac or has_hp) and (has_cr or has_secondary))


def _is_statblock_continuation(text: str) -> bool:
    if _CR_CUE_RE.search(text) or _STAT_SECONDARY_RE.search(text):
        return True
    if _CREATURE_TYPE_RE.search(text) and _ABILITY_SCORES_LINE_RE.search(text):
        return True
    if _ABILITY_SCORES_LINE_RE.search(text) and len(text) <= 220:
        return True
    return False


def _is_creature_header_candidate(para: _Paragraph) -> bool:
    if para.is_statblock:
        return False
    if para.heading_level == 1:
        return False
    lines = [ln.strip() for ln in para.text.splitlines() if ln.strip()]
    if not lines or len(lines) > 3 or len(para.text) > 160:
        return False
    if para.heading_level is not None and _AREA_HEADING_RE.match(lines[0]):
        return False
    if _CREATURE_TYPE_RE.search(para.text):
        return True
    # Short creature title line (no sentence punctuation ending a prose paragraph).
    if len(lines) <= 2 and not re.search(r"[.!?。！？]\s*$", lines[-1]):
        return True
    return False


def _split_pages_into_paragraphs(
    pages_text: list[tuple[int, str]],
    toc: list[dict],
) -> list[_Paragraph]:
    toc_by_page: dict[int, list[tuple[int, str]]] = {}
    toc_lookup_by_page: dict[int, dict[str, int]] = {}
    for entry in toc:
        pnum = int(entry.get("page", 1) or 1)
        lvl = max(1, int(entry.get("level", 1) or 1))
        title = str(entry.get("title") or "").strip()
        if not title:
            continue
        toc_by_page.setdefault(pnum, []).append((lvl, title))
        toc_lookup_by_page.setdefault(pnum, {})[_normalize_heading_key(title)] = lvl

    paragraphs: list[_Paragraph] = []
    seen_headings: set[str] = set()

    for page_num, page_text in pages_text:
        if not page_text.strip():
            continue
        page_toc_map = toc_lookup_by_page.get(page_num, {})
        page_start_idx = len(paragraphs)
        buf: list[str] = []

        def flush_buf():
            if not buf:
                return
            joined = "\n".join(buf).strip()
            buf.clear()
            if joined:
                paragraphs.append(_Paragraph(page_num=page_num, text=joined))

        for line in page_text.splitlines():
            stripped = line.strip()
            if not stripped:
                flush_buf()
                continue

            heading = _detect_heading(line, page_toc_map)
            if heading is not None:
                flush_buf()
                lvl, title = heading
                seen_headings.add(_normalize_heading_key(title))
                paragraphs.append(
                    _Paragraph(
                        page_num=page_num,
                        text=stripped,
                        heading_level=lvl,
                        heading_title=title,
                    )
                )
                continue

            # Split right before a new creature/statblock when earlier lines look like prose.
            if _AC_CUE_RE.match(stripped) and buf:
                tail_start = len(buf)
                while tail_start > 0 and (len(buf) - tail_start) < 2:
                    cand = buf[tail_start - 1].strip()
                    if len(cand) <= 80 and not re.search(r"[.!?。！？]\s*$", cand):
                        tail_start -= 1
                    else:
                        break
                if tail_start > 0:
                    head = "\n".join(buf[:tail_start]).strip()
                    tail = buf[tail_start:]
                    buf[:] = tail
                    if head:
                        paragraphs.append(_Paragraph(page_num=page_num, text=head))

            buf.append(line.rstrip())

        flush_buf()

        # If a TOC entry points to this page without matching any heading line in text,
        # promote the earliest bookmark onto the first paragraph of this page.
        unmatched_toc = [
            (lvl, title)
            for lvl, title in toc_by_page.get(page_num, [])
            if _normalize_heading_key(title) not in seen_headings
        ]
        if unmatched_toc and len(paragraphs) > page_start_idx:
            first_para = paragraphs[page_start_idx]
            if first_para.heading_level is None:
                lvl, title = unmatched_toc[0]
                first_para.heading_level = lvl
                first_para.heading_title = title
                seen_headings.add(_normalize_heading_key(title))

    # Attach short creature title/type paragraphs and statblock continuations into atomic statblocks.
    merged: list[_Paragraph] = []
    idx = 0
    while idx < len(paragraphs):
        curr = paragraphs[idx]
        if _is_statblock_core_para(curr.text):
            parts = [curr.text]
            page_start = curr.page_num
            # Pull 1-2 short preceding creature header / size-type lines when appropriate.
            sb_heading_level = None
            sb_heading_title = None
            for _ in range(2):
                if merged and _is_creature_header_candidate(merged[-1]):
                    prev = merged.pop()
                    parts.insert(0, prev.text)
                    page_start = prev.page_num
                    if prev.heading_level is not None:
                        sb_heading_level = prev.heading_level
                        sb_heading_title = prev.heading_title
                else:
                    break

            j = idx + 1
            while j < len(paragraphs):
                nxt = paragraphs[j]
                if nxt.heading_level is not None:
                    break
                if _AC_CUE_RE.search(nxt.text) and _HP_CUE_RE.search(nxt.text):
                    break
                if _is_statblock_continuation(nxt.text):
                    parts.append(nxt.text)
                    j += 1
                else:
                    break

            merged.append(
                _Paragraph(
                    page_num=page_start,
                    text="\n\n".join(parts),
                    heading_level=sb_heading_level,
                    heading_title=sb_heading_title,
                    is_statblock=True,
                )
            )
            idx = j
            continue

        merged.append(curr)
        idx += 1

    return merged


def _pack_segments(
    segments: list[str],
    *,
    sep: str,
    max_chars: int,
    target_chars: int,
    fallback_splitter: Callable[[str], list[str]],
) -> list[str]:
    pieces: list[str] = []
    buf: list[str] = []
    buf_len = 0
    sep_len = len(sep)

    def flush():
        nonlocal buf_len
        if buf:
            pieces.append(sep.join(buf))
            buf.clear()
            buf_len = 0

    for seg in segments:
        if len(seg) > max_chars:
            flush()
            pieces.extend(fallback_splitter(seg))
            continue

        extra = (sep_len if buf else 0) + len(seg)
        if buf and (
            buf_len + extra > max_chars
            or (buf_len >= target_chars * 0.85 and buf_len + extra > target_chars)
        ):
            flush()
            buf = [seg]
            buf_len = len(seg)
        else:
            buf.append(seg)
            buf_len += extra

    flush()
    return pieces


def _split_hard_slice(text: str, target_chars: int) -> list[str]:
    return [text[start : start + target_chars] for start in range(0, len(text), target_chars)]


def _split_sentences(text: str, max_chars: int, target_chars: int) -> list[str]:
    sentences = [s.strip() for s in re.split(r"(?<=[。！？.!?])\s+", text) if s.strip()]
    if len(sentences) <= 1:
        return _split_hard_slice(text, target_chars)
    return _pack_segments(
        sentences,
        sep=" ",
        max_chars=max_chars,
        target_chars=target_chars,
        fallback_splitter=lambda s: _split_hard_slice(s, target_chars),
    )


def _split_lines_or_sentences(text: str, max_chars: int, target_chars: int) -> list[str]:
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if len(lines) <= 1:
        return _split_sentences(text, max_chars, target_chars)
    return _pack_segments(
        lines,
        sep="\n",
        max_chars=max_chars,
        target_chars=target_chars,
        fallback_splitter=lambda ln: _split_sentences(ln, max_chars, target_chars),
    )


def _split_oversized_text(text: str, max_chars: int, target_chars: int) -> list[str]:
    if len(text) <= max_chars:
        return [text]

    paragraphs = [p.strip() for p in re.split(r"\n{2,}", text) if p.strip()]
    if len(paragraphs) <= 1:
        return _split_lines_or_sentences(text, max_chars, target_chars)

    return _pack_segments(
        paragraphs,
        sep="\n\n",
        max_chars=max_chars,
        target_chars=target_chars,
        fallback_splitter=lambda p: _split_lines_or_sentences(p, max_chars, target_chars),
    )


def _classify_section_kind(title: str, units_in_section: list[_Paragraph]) -> str:
    body_text = "\n".join(u.text for u in units_in_section)
    if any(u.is_statblock for u in units_in_section):
        return "statblock"
    if _BESTIARY_HEADING_RE.search(title):
        return "statblock"
    if _OVERVIEW_CUES_RE.search(title) or (_OVERVIEW_CUES_RE.search(body_text) and not _SCENE_AREA_CUES_RE.search(body_text)):
        return "overview"
    return "scene"


def _paragraphs_to_units(
    paragraphs: list[_Paragraph],
    *,
    target_chars: int,
    max_chars: int,
    fallback_title: str,
) -> list[_Unit]:
    # Group paragraphs under active headings first so each paragraph carries section context.
    sections: list[tuple[Optional[int], str, list[_Paragraph]]] = []
    curr_lvl: Optional[int] = None
    curr_title = fallback_title
    curr_paras: list[_Paragraph] = []

    for para in paragraphs:
        if para.heading_level is not None and para.heading_title:
            if curr_paras:
                sections.append((curr_lvl, curr_title, curr_paras))
                curr_paras = []
            curr_lvl = para.heading_level
            curr_title = para.heading_title
            curr_paras.append(para)
        else:
            curr_paras.append(para)
    if curr_paras:
        sections.append((curr_lvl, curr_title, curr_paras))

    units: list[_Unit] = []
    for sec_lvl, sec_title, sec_paras in sections:
        sec_kind = _classify_section_kind(sec_title, sec_paras)
        # Merge heading-only intro paragraph with the immediate body paragraph if both are tiny,
        # otherwise emit units sequentially while keeping statblocks whole.
        for idx, para in enumerate(sec_paras):
            heading_lvl = para.heading_level if idx == 0 else None
            heading_title = para.heading_title if idx == 0 else None
            split_parts = (
                _split_oversized_text(para.text, max_chars=max_chars, target_chars=target_chars)
                if len(para.text) > max_chars
                else [para.text]
            )
            for part_idx, part in enumerate(split_parts):
                units.append(
                    _Unit(
                        page_start=para.page_num,
                        page_end=para.page_num,
                        text=part,
                        heading_level=heading_lvl if part_idx == 0 else None,
                        heading_title=heading_title if part_idx == 0 else None,
                        is_statblock=para.is_statblock,
                        section_title=sec_title,
                        section_kind=sec_kind,
                    )
                )
    return units


def _classify_chunk_kind(chunk_units: list[_Unit], chunk_text: str, chunk_title: str) -> str:
    stat_chars = sum(len(u.text) for u in chunk_units if u.is_statblock)
    non_stat_chars = 0
    for u in chunk_units:
        if u.is_statblock:
            continue
        if u.heading_level is not None and len(u.text.splitlines()) <= 1 and len(u.text) <= 100:
            continue
        non_stat_chars += len(u.text)

    cue_hits = sum(
        1
        for pat in (_AC_CUE_RE, _HP_CUE_RE, _CR_CUE_RE)
        if pat.search(chunk_text)
    )
    has_statblock = stat_chars > 0 or cue_hits >= 2
    if has_statblock:
        total_body = stat_chars + non_stat_chars
        if stat_chars > 0 and (total_body == 0 or (stat_chars / total_body) >= 0.65):
            return "statblock"
        if stat_chars == 0 and non_stat_chars <= 120:
            return "statblock"
        return "mixed"

    has_overview = bool(_OVERVIEW_CUES_RE.search(chunk_title) or _OVERVIEW_CUES_RE.search(chunk_text))
    has_area = bool(_SCENE_AREA_CUES_RE.search(chunk_text))
    if has_overview and not has_area:
        return "overview"
    if has_overview and has_area:
        return "mixed"
    return "scene"


def _pack_units_into_chunks(
    units: list[_Unit],
    *,
    target_chars: int,
    max_chars: int,
    fallback_title: str,
) -> list[dict]:
    if not units:
        return []

    raw_chunks: list[list[_Unit]] = []
    current: list[_Unit] = []
    current_len = 0

    def flush():
        nonlocal current, current_len
        if current:
            raw_chunks.append(current)
            current = []
            current_len = 0

    for unit in units:
        if not current:
            current = [unit]
            current_len = len(unit.text)
            continue

        added_len = 2 + len(unit.text)
        projected = current_len + added_len

        if projected > max_chars:
            flush()
            current = [unit]
            current_len = len(unit.text)
            continue

        prev_kind = current[-1].section_kind
        current_has_body = any(
            (u.heading_level is None) or (len(u.text.splitlines()) > 1)
            for u in current
        )
        is_top_heading = unit.heading_level == 1 and current_has_body
        is_bestiary_heading = bool(
            unit.heading_title
            and unit.heading_level is not None
            and unit.heading_level <= 2
            and _BESTIARY_HEADING_RE.search(unit.heading_title)
        )
        kind_transition = (
            unit.heading_level is not None
            and current_has_body
            and (
                (prev_kind == "overview" and unit.section_kind != "overview")
                or (prev_kind != "statblock" and is_bestiary_heading and current_len >= 100)
                or (prev_kind == "statblock" and unit.section_kind != "statblock")
            )
        )
        soft_cap_boundary = (
            (current_len >= target_chars and projected > target_chars)
            or (
                (unit.heading_level is not None or unit.is_statblock)
                and current_len >= int(target_chars * 0.85)
                and projected > target_chars
            )
        )

        if is_top_heading or kind_transition or soft_cap_boundary:
            flush()
            current = [unit]
            current_len = len(unit.text)
            continue

        current.append(unit)
        current_len = projected

    flush()

    title_counts: dict[str, int] = {}
    result: list[dict] = []
    for idx, chunk_units in enumerate(raw_chunks, 1):
        chunk_text = "\n\n".join(u.text for u in chunk_units).strip()
        if not chunk_text:
            continue

        base_title = ""
        for u in chunk_units:
            if u.heading_title:
                base_title = u.heading_title
                break
        if not base_title:
            base_title = chunk_units[0].section_title or fallback_title

        count = title_counts.get(base_title, 0) + 1
        title_counts[base_title] = count
        chunk_title = base_title if count == 1 else f"{base_title} (续 {count})"

        page_start = min(u.page_start for u in chunk_units)
        page_end = max(u.page_end for u in chunk_units)
        kind_hint = _classify_chunk_kind(chunk_units, chunk_text, chunk_title)
        result.append({
            "chunk_id": f"chunk-{idx:04d}",
            "title": chunk_title,
            "page_start": page_start,
            "page_end": page_end,
            "kind_hint": kind_hint,
            "text": chunk_text,
        })

    return result


def inspect_pdf_header(source: Path | bytes) -> tuple[int, str, int]:
    """Fast zero-OCR page count, page-1 text, and page-1/2 clean-char count for bundle triage."""
    fitz = _fitz()
    try:
        doc = (
            fitz.open(stream=source, filetype="pdf")
            if isinstance(source, (bytes, bytearray))
            else fitz.open(str(source))
        )
    except Exception as exc:
        raise ModuleIngestError("UNSUPPORTED_FORMAT", f"无法读取 PDF 文件：{exc}") from exc

    with doc:
        if getattr(doc, "needs_pass", False):
            raise ModuleIngestError("PDF_ENCRYPTED", "PDF 文件已加密受密码保护，请先解除密码后再导入。")
        try:
            page_count = len(doc)
            if page_count < 1:
                return 0, "", 0
            p1 = doc[0].get_text("text") or ""
            p2 = doc[1].get_text("text") or "" if page_count >= 2 else ""
        except Exception as exc:
            raise ModuleIngestError("UNSUPPORTED_FORMAT", f"无法解析 PDF 页面：{exc}") from exc
        clean_chars_p12, _ = _page_quality(f"{p1}\n{p2}")
        return page_count, p1, clean_chars_p12


def ingest_document(
    path,
    *,
    ocr_mode: str = "auto",
    vision_ocr_fn: Optional[Callable[[bytes, int], str]] = None,
    target_chars: int = 4000,
    max_chars: int = 5200,
) -> dict:
    """Ingest a PDF, Markdown, or TXT module source into normalized semantic chunks."""
    if not path:
        raise ModuleIngestError("FILE_NOT_FOUND", "未提供模组文件路径。")

    source_path = Path(path).expanduser()
    if not source_path.exists() or not source_path.is_file():
        raise ModuleIngestError("FILE_NOT_FOUND", f"找不到模组文件：{source_path}")

    fmt = SUPPORTED_EXTENSIONS.get(source_path.suffix.lower())
    if not fmt:
        raise ModuleIngestError(
            "UNSUPPORTED_FORMAT",
            f"暂不支持的文件格式 {source_path.suffix or '(无扩展名)'}，请提供 PDF、Markdown 或 TXT 文件。",
        )

    normalized_ocr_mode = str(ocr_mode or "auto").strip().lower()
    if normalized_ocr_mode not in SUPPORTED_OCR_MODES:
        raise ModuleIngestError(
            "UNSUPPORTED_FORMAT",
            f"不支持的 OCR 模式：{ocr_mode}（可选 auto / off / force）。",
        )

    safe_target = max(1, int(target_chars))
    safe_max = max(safe_target, int(max_chars))

    if fmt == "pdf":
        pages_text, toc, ocr_pages, warnings, page_count = _extract_pdf_pages(
            source_path,
            ocr_mode=normalized_ocr_mode,
            vision_ocr_fn=vision_ocr_fn,
        )
    else:
        raw_text, warnings = _decode_text_file(source_path)
        toc = _extract_text_toc(raw_text)
        pages_text = [(1, raw_text.strip())]
        ocr_pages = []
        page_count = 1

    paragraphs = _split_pages_into_paragraphs(pages_text, toc)
    units = _paragraphs_to_units(
        paragraphs,
        target_chars=safe_target,
        max_chars=safe_max,
        fallback_title=source_path.stem or "模组正文",
    )
    chunks = _pack_units_into_chunks(
        units,
        target_chars=safe_target,
        max_chars=safe_max,
        fallback_title=source_path.stem or "模组正文",
    )
    if not chunks:
        raise ModuleIngestError("EMPTY_DOCUMENT", "未能从文档中切分出有效文本块。")

    return {
        "source_name": source_path.name,
        "format": fmt,
        "page_count": page_count,
        "ocr_pages": ocr_pages,
        "warnings": warnings,
        "toc": toc,
        "chunks": chunks,
    }
