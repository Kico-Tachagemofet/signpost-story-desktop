# -*- coding: utf-8 -*-
"""M2.1 Multi-file, ZIP archive, and directory bundle triage + deduplicated ingest.

Inspects heterogeneous D&D module bundles (main adventure PDFs, printer-friendly
variants, preview samples, appendices, player handouts, battlemaps, tokens)
without any LLM calls, skips redundant variants safely, enforces Zip-Slip and
size caps, merges selected textual sources via `ingest_document`, and stages
selected maps/handouts for `packs/<id>/assets/`.
"""
from __future__ import annotations

from dataclasses import dataclass
from difflib import SequenceMatcher
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import re
import shutil
import stat
import tempfile
from typing import Callable, Optional, Sequence
import zipfile
import zlib

from .pdf_ingest import (
    ModuleIngestError,
    SUPPORTED_EXTENSIONS as TEXT_DOC_EXTENSIONS,
    ingest_document,
    inspect_pdf_header,
)


IMAGE_EXTENSIONS = frozenset((".png", ".jpg", ".jpeg", ".webp"))
ZIP_EXTENSION = ".zip"

MAX_ZIP_FILE_BYTES = 300 * 1024 * 1024
MAX_ZIP_ENTRIES = 400
MAX_BUNDLE_ENTRIES = 400
MAX_ZIP_BOMB_MIN_BYTES = 10 * 1024 * 1024
MAX_ZIP_BOMB_RATIO = 200
MAX_EXTRACTED_TOTAL_BYTES = 500 * 1024 * 1024
MAX_TEXT_DOC_BYTES = 80 * 1024 * 1024
MAX_ASSET_FILE_BYTES = 50 * 1024 * 1024
MAX_ASSETS_TOTAL_BYTES = 200 * 1024 * 1024
MAX_ASSET_COUNT = 64
MAX_AUTO_MAP_ASSETS = 24

_JUNK_NAMES = frozenset((".ds_store", "thumbs.db"))
_JUNK_DIRS = frozenset(("__macosx", ".git"))

_PREVIEW_TOKENS = frozenset(("preview", "sample", "teaser"))
_PREVIEW_CJK = ("试读", "样章")

_DUPLICATE_TOKENS = frozenset(("bw",))
_DUPLICATE_COMPOUND_RE = re.compile(
    r"(?:printer[-_\s]?friendly|print[-_\s]?friendly|ink[-_\s]?saver|low[-_\s]?ink|省墨|打印版)",
    re.I,
)

_HANDOUT_TOKENS = frozenset(("handout", "handouts", "clue", "clues", "letter", "letters"))
_HANDOUT_COMPOUND_RE = re.compile(r"(?:player[-_\s]?handout|讲义|玩家资料|线索)", re.I)

_MAP_BASE_TOKENS = frozenset(("map", "maps", "battlemap", "battlemaps", "grid", "gridded", "ungridded"))
_MAP_TOKENS = _MAP_BASE_TOKENS | frozenset(("vtt",))
_MAP_CLUTTER_TOKENS = frozenset(("token", "tokens", "cover", "covers"))
_MAP_CJK = ("地图", "指示物", "立绘", "封面")
_MAP_CLUTTER_CJK = ("指示物", "封面")

_SUPPLEMENT_TOKENS = frozenset((
    "appendix", "appendices", "monster", "monsters", "statblock", "statblocks",
    "bestiary", "spell", "spells", "item", "items",
))
_SUPPLEMENT_CJK = ("附录", "怪物", "数据卡")

_GENERIC_TITLE_STEMS = frozenset(("adventure", "main", "module", "book", "readme", "index"))

_ROLE_LABELS = {
    "primary_doc": "主模组正文",
    "supplement_doc": "附录/怪物资料",
    "handout": "玩家讲义/线索",
    "map_or_art": "地图/美术素材",
    "duplicate_variant": "重复/省墨打印版",
    "preview_sample": "试读/样章",
    "unsupported": "暂不支持格式",
}

_ROLE_PRIORITY = {
    "primary_doc": 0,
    "handout": 1,
    "supplement_doc": 2,
    "map_or_art": 3,
    "duplicate_variant": 4,
    "preview_sample": 5,
    "unsupported": 6,
}


@dataclass
class _RawItem:
    name: str
    source_kind: str  # "file" | "zip_member"
    container_path: str
    rel_source: str
    size_bytes: int
    ext: str
    disk_path: Optional[Path] = None
    zip_path: Optional[Path] = None
    zip_member: Optional[str] = None
    page_count: Optional[int] = None
    p1_norm: str = ""
    clean_chars_p12: int = 0
    encrypted_pdf: bool = False
    corrupt_pdf_error: str = ""


def _natural_sort_key(text: str) -> tuple:
    return tuple(int(part) if part.isdigit() else part.casefold() for part in re.split(r"(\d+)", text))


def _tokenize_source(rel_source: str) -> tuple[set[str], str]:
    no_ext = os.path.splitext(rel_source)[0]
    camel_split = re.sub(r"([a-z])([A-Z])", r"\1 \2", no_ext)
    tokens = set(re.findall(r"[a-z0-9]+", camel_split.lower()))
    return tokens, no_ext


def _is_junk_parts(parts: Sequence[str]) -> bool:
    if not parts:
        return True
    if any(part.lower() in _JUNK_DIRS for part in parts[:-1]):
        return True
    last = parts[-1].lower()
    if last in _JUNK_NAMES or last in _JUNK_DIRS:
        return True
    return False


def _validate_zip_member(info: zipfile.ZipInfo) -> str:
    raw = info.filename
    if not raw or "\x00" in raw:
        raise ModuleIngestError("UNSAFE_ARCHIVE_PATH", f"压缩包包含非法空路径条目：{raw!r}")
    if raw.startswith(("/", "\\")):
        raise ModuleIngestError("UNSAFE_ARCHIVE_PATH", f"压缩包包含绝对路径条目（安全拒绝）：{raw}")
    if re.match(r"^[A-Za-z]:", raw) or PureWindowsPath(raw).drive:
        raise ModuleIngestError("UNSAFE_ARCHIVE_PATH", f"压缩包包含盘符路径条目（安全拒绝）：{raw}")
    normalized = raw.replace("\\", "/")
    posix_parts = [p for p in PurePosixPath(normalized).parts if p not in ("", ".")]
    if ".." in posix_parts or ".." in raw.replace("\\", "/").split("/"):
        raise ModuleIngestError("UNSAFE_ARCHIVE_PATH", f"压缩包包含路径穿越条目（安全拒绝）：{raw}")
    unix_mode = (info.external_attr >> 16) & 0xFFFF
    if unix_mode and stat.S_ISLNK(unix_mode):
        raise ModuleIngestError("UNSAFE_ARCHIVE_PATH", f"压缩包包含符号链接条目（安全拒绝）：{raw}")
    return "/".join(posix_parts)


def _is_symlink_or_reparse(path: Path) -> bool:
    if path.is_symlink():
        return True
    try:
        attrs = getattr(path.lstat(), "st_file_attributes", 0)
    except OSError:
        return False
    return bool(attrs & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x0400))


def _read_zip_member_bounded(
    zf: zipfile.ZipFile,
    member_name: str,
    *,
    max_bytes: int,
    stop_after_bytes: Optional[int] = None,
) -> bytes:
    total = 0
    chunks: list[bytes] = []
    with zf.open(member_name, "r") as handle:
        while True:
            read_size = 1024 * 1024
            if stop_after_bytes is not None:
                remaining = stop_after_bytes - total
                if remaining <= 0:
                    break
                read_size = min(read_size, remaining)
            block = handle.read(read_size)
            if not block:
                break
            total += len(block)
            if total > max_bytes:
                limit_mb = max(1, max_bytes // (1024 * 1024))
                raise ModuleIngestError(
                    "FILE_TOO_LARGE",
                    f"压缩包条目 {member_name} 解压后超过 {limit_mb} MiB 上限，已拒绝读取。",
                )
            chunks.append(block)
    return b"".join(chunks)


def _normalize_p1_text(text: str) -> str:
    return " ".join(re.findall(r"[a-z0-9\u4e00-\u9fff]+", text.casefold()))


def _scan_raw_item_text_meta(item: _RawItem, *, remaining_budget: int = MAX_EXTRACTED_TOTAL_BYTES) -> int:
    """Scan page-1/2 metadata for PDFs or prefix for text docs; return decompressed zip bytes consumed."""
    if item.ext == ".pdf":
        if item.size_bytes > MAX_TEXT_DOC_BYTES:
            return 0
        consumed = 0
        try:
            if item.source_kind == "file" and item.disk_path is not None:
                page_count, p1, clean_chars = inspect_pdf_header(item.disk_path)
            elif item.source_kind == "zip_member" and item.zip_path is not None and item.zip_member is not None:
                cap = min(MAX_TEXT_DOC_BYTES, remaining_budget)
                if cap <= 0:
                    raise ModuleIngestError("FILE_TOO_LARGE", "模组压缩包预扫描总解压大小超过 500 MiB 上限。")
                with zipfile.ZipFile(item.zip_path, "r") as zf:
                    data = _read_zip_member_bounded(zf, item.zip_member, max_bytes=cap)
                consumed = len(data)
                page_count, p1, clean_chars = inspect_pdf_header(data)
            else:
                return 0
            item.page_count = page_count
            item.p1_norm = _normalize_p1_text(p1)[:2000]
            item.clean_chars_p12 = clean_chars
        except ModuleIngestError as exc:
            if exc.code == "PDF_ENCRYPTED":
                item.encrypted_pdf = True
            elif exc.code == "FILE_TOO_LARGE":
                raise
            else:
                item.corrupt_pdf_error = exc.detail
        except (zipfile.BadZipFile, EOFError, RuntimeError, OSError, zlib.error) as exc:
            item.corrupt_pdf_error = f"无法读取 PDF 条目：{exc}"
        return consumed

    if item.ext in (".md", ".markdown", ".txt"):
        item.page_count = 1
        if item.size_bytes <= MAX_TEXT_DOC_BYTES:
            consumed = 0
            try:
                if item.source_kind == "file" and item.disk_path is not None:
                    with item.disk_path.open("rb") as handle:
                        raw = handle.read(65536)
                elif item.source_kind == "zip_member" and item.zip_path is not None and item.zip_member is not None:
                    stop_at = min(65536, max(1, remaining_budget))
                    if remaining_budget <= 0:
                        raise ModuleIngestError("FILE_TOO_LARGE", "模组压缩包预扫描总解压大小超过 500 MiB 上限。")
                    with zipfile.ZipFile(item.zip_path, "r") as zf:
                        raw = _read_zip_member_bounded(
                            zf,
                            item.zip_member,
                            max_bytes=min(MAX_TEXT_DOC_BYTES, remaining_budget),
                            stop_after_bytes=stop_at,
                        )
                    consumed = len(raw)
                else:
                    raw = b""
                decoded = raw.decode("utf-8-sig", errors="ignore")
                item.clean_chars_p12 = sum(1 for ch in decoded if not ch.isspace())
                item.p1_norm = _normalize_p1_text(decoded)[:2000]
            except ModuleIngestError:
                raise
            except (zipfile.BadZipFile, EOFError, RuntimeError, OSError, zlib.error) as exc:
                item.corrupt_pdf_error = f"无法读取文本条目：{exc}"
            return consumed
    return 0


def _bump_entry_count(entry_counter: list[int], delta: int) -> None:
    entry_counter[0] += delta
    if entry_counter[0] > MAX_BUNDLE_ENTRIES:
        raise ModuleIngestError(
            "TOO_MANY_FILES",
            f"模组资源包条目总数超过 {MAX_BUNDLE_ENTRIES} 个上限，请分批或精简后导入。",
        )


def _collect_zip_items(zip_path: Path, entry_counter: list[int]) -> list[_RawItem]:
    size = zip_path.stat().st_size
    if size > MAX_ZIP_FILE_BYTES:
        raise ModuleIngestError(
            "FILE_TOO_LARGE",
            f"ZIP 压缩包 {zip_path.name} 超过 {MAX_ZIP_FILE_BYTES // (1024 * 1024)} MiB 上限。",
        )
    try:
        zf_ctx = zipfile.ZipFile(zip_path, "r")
    except zipfile.BadZipFile as exc:
        raise ModuleIngestError("UNSUPPORTED_FORMAT", f"无法打开 ZIP 压缩包 {zip_path.name}：{exc}") from exc

    collected: list[_RawItem] = []
    with zf_ctx as zf:
        infos = zf.infolist()
        if len(infos) > MAX_ZIP_ENTRIES:
            raise ModuleIngestError(
                "TOO_MANY_FILES",
                f"ZIP 压缩包 {zip_path.name} 包含 {len(infos)} 个条目，超过 {MAX_ZIP_ENTRIES} 条目上限。",
            )
        valid_infos: list[tuple[str, zipfile.ZipInfo]] = []
        for info in infos:
            rel_posix = _validate_zip_member(info)
            if info.is_dir():
                continue
            parts = PurePosixPath(rel_posix).parts
            if _is_junk_parts(parts):
                continue
            if info.flag_bits & 0x1:
                raise ModuleIngestError(
                    "ARCHIVE_ENCRYPTED",
                    f"ZIP 压缩包 {zip_path.name} 中的条目 {rel_posix} 已加密，请先解密后再导入。",
                )
            if (
                info.file_size > MAX_ZIP_BOMB_MIN_BYTES
                and (info.file_size / max(1, info.compress_size)) > MAX_ZIP_BOMB_RATIO
            ):
                raise ModuleIngestError(
                    "FILE_TOO_LARGE",
                    f"压缩包条目 {rel_posix} 压缩比异常（疑似压缩炸弹），已拒绝读取。",
                )
            valid_infos.append((rel_posix, info))

        _bump_entry_count(entry_counter, len(valid_infos))
        valid_infos.sort(key=lambda pair: _natural_sort_key(pair[0]))
        for rel_posix, info in valid_infos:
            name = PurePosixPath(rel_posix).name
            ext = Path(name).suffix.lower()
            collected.append(
                _RawItem(
                    name=name,
                    source_kind="zip_member",
                    container_path=str(zip_path),
                    rel_source=rel_posix,
                    size_bytes=int(info.file_size),
                    ext=ext,
                    zip_path=zip_path,
                    zip_member=info.filename,
                )
            )
    return collected


def _collect_dir_items(
    dir_path: Path,
    warnings: list[str],
    seen_files: set[Path],
    entry_counter: list[int],
) -> list[_RawItem]:
    collected: list[_RawItem] = []
    all_files: list[Path] = []
    for root, dirs, files in os.walk(dir_path, followlinks=False):
        kept_dirs: list[str] = []
        for d in sorted(dirs):
            dpath = Path(root) / d
            if d.lower() in _JUNK_DIRS:
                continue
            if _is_symlink_or_reparse(dpath):
                warnings.append(f"已跳过符号链接或目录联接：{dpath.name}")
                continue
            kept_dirs.append(d)
        dirs[:] = kept_dirs

        for fname in sorted(files):
            fpath = Path(root) / fname
            if _is_symlink_or_reparse(fpath):
                warnings.append(f"已跳过符号链接：{fpath.name}")
                continue
            rel_parts = fpath.relative_to(dir_path).parts
            if _is_junk_parts(rel_parts):
                continue
            all_files.append(fpath)

    all_files.sort(key=lambda p: _natural_sort_key(p.relative_to(dir_path).as_posix()))
    for fpath in all_files:
        resolved = fpath.resolve()
        if resolved in seen_files:
            continue
        seen_files.add(resolved)
        ext = fpath.suffix.lower()
        if ext == ZIP_EXTENSION:
            collected.extend(_collect_zip_items(fpath, entry_counter))
            continue
        _bump_entry_count(entry_counter, 1)
        rel_posix = fpath.relative_to(dir_path).as_posix()
        collected.append(
            _RawItem(
                name=fpath.name,
                source_kind="file",
                container_path=str(dir_path),
                rel_source=rel_posix,
                size_bytes=int(fpath.stat().st_size),
                ext=ext,
                disk_path=fpath,
            )
        )
    return collected


def _collect_all_items(paths: Sequence[Path], warnings: list[str]) -> list[_RawItem]:
    items: list[_RawItem] = []
    seen_files: set[Path] = set()
    entry_counter = [0]
    for path in paths:
        if path.is_dir():
            if _is_symlink_or_reparse(path):
                warnings.append(f"已跳过符号链接或目录联接：{path.name}")
                continue
            items.extend(_collect_dir_items(path, warnings, seen_files, entry_counter))
            continue
        resolved = path.resolve()
        if resolved in seen_files:
            continue
        seen_files.add(resolved)
        ext = path.suffix.lower()
        if ext == ZIP_EXTENSION:
            items.extend(_collect_zip_items(path, entry_counter))
        else:
            _bump_entry_count(entry_counter, 1)
            items.append(
                _RawItem(
                    name=path.name,
                    source_kind="file",
                    container_path=str(path),
                    rel_source=path.name,
                    size_bytes=int(path.stat().st_size),
                    ext=ext,
                    disk_path=path,
                )
            )
    return items


def _has_cue(tokens: set[str], raw_no_ext: str, *, token_set: frozenset[str] = frozenset(), cjk_terms: tuple[str, ...] = (), compound_re: Optional[re.Pattern] = None) -> bool:
    if token_set and tokens.intersection(token_set):
        return True
    if compound_re is not None and compound_re.search(raw_no_ext):
        return True
    if any(term in raw_no_ext for term in cjk_terms):
        return True
    return False


def _is_preview_cue(tokens: set[str], raw_no_ext: str) -> bool:
    return _has_cue(tokens, raw_no_ext, token_set=_PREVIEW_TOKENS, cjk_terms=_PREVIEW_CJK)


def _is_duplicate_cue(tokens: set[str], raw_no_ext: str) -> bool:
    return _has_cue(tokens, raw_no_ext, token_set=_DUPLICATE_TOKENS, compound_re=_DUPLICATE_COMPOUND_RE)


def _is_handout_cue(tokens: set[str], raw_no_ext: str) -> bool:
    return _has_cue(tokens, raw_no_ext, token_set=_HANDOUT_TOKENS, compound_re=_HANDOUT_COMPOUND_RE)


def _is_map_cue(tokens: set[str], raw_no_ext: str, *, is_image: bool = False) -> bool:
    token_set = (_MAP_TOKENS | _MAP_CLUTTER_TOKENS) if is_image else (_MAP_BASE_TOKENS | _MAP_CLUTTER_TOKENS)
    return _has_cue(tokens, raw_no_ext, token_set=token_set, cjk_terms=_MAP_CJK)


def _is_map_clutter(tokens: set[str], raw_no_ext: str) -> bool:
    return _has_cue(tokens, raw_no_ext, token_set=_MAP_CLUTTER_TOKENS, cjk_terms=_MAP_CLUTTER_CJK)


def _is_supplement_cue(tokens: set[str], raw_no_ext: str) -> bool:
    return _has_cue(tokens, raw_no_ext, token_set=_SUPPLEMENT_TOKENS, cjk_terms=_SUPPLEMENT_CJK)


def _normalize_input_paths(paths: str | Path | Sequence[str | Path]) -> list[Path]:
    if isinstance(paths, (str, Path)):
        raw_list = [paths]
    elif isinstance(paths, Sequence):
        raw_list = list(paths)
    else:
        raise ModuleIngestError("FILE_NOT_FOUND", "请提供有效的模组文件或目录路径。")

    cleaned: list[Path] = []
    for raw in raw_list:
        if not raw or (isinstance(raw, str) and not raw.strip()):
            continue
        p = Path(str(raw).strip() if isinstance(raw, str) else raw).expanduser()
        if not p.exists():
            raise ModuleIngestError("FILE_NOT_FOUND", f"找不到模组路径：{p}")
        cleaned.append(p)
    if not cleaned:
        raise ModuleIngestError("FILE_NOT_FOUND", "未提供模组文件或目录路径。")
    return cleaned


def _suggest_title_hint(entries: list[dict], input_paths: list[Path]) -> str:
    primary_names = [e["name"] for e in entries if e["role"] == "primary_doc"]
    if primary_names:
        stem = Path(primary_names[0]).stem
        if stem.lower() not in _GENERIC_TITLE_STEMS:
            return stem
    if len(input_paths) == 1:
        stem = input_paths[0].stem or input_paths[0].name
        if stem:
            return stem
    if entries:
        return Path(entries[0]["name"]).stem or entries[0]["name"]
    return "imported_module"


def inspect_sources(paths: str | Path | Sequence[str | Path]) -> dict:
    """Inspect files, ZIP archives, and folders with zero LLM calls and smart triage."""
    input_paths = _normalize_input_paths(paths)
    warnings: list[str] = []
    raw_items = _collect_all_items(input_paths, warnings)
    if not raw_items:
        raise ModuleIngestError("EMPTY_DOCUMENT", "所选目录或压缩包内未包含可识别的文件。")

    inspect_decompressed = 0
    for item in raw_items:
        if item.ext in TEXT_DOC_EXTENSIONS:
            remaining_budget = MAX_EXTRACTED_TOTAL_BYTES - inspect_decompressed
            inspect_decompressed += _scan_raw_item_text_meta(item, remaining_budget=remaining_budget)
            if inspect_decompressed > MAX_EXTRACTED_TOTAL_BYTES:
                raise ModuleIngestError("FILE_TOO_LARGE", "模组压缩包预扫描总解压大小超过 500 MiB 上限。")

    if len(raw_items) == 1 and raw_items[0].encrypted_pdf:
        raise ModuleIngestError("PDF_ENCRYPTED", "PDF 文件已加密受密码保护，请先解除密码后再导入。")

    # Precompute sibling counts so standalone Printer_Friendly / Preview files are never dropped if alone.
    non_preview_text_docs = 0
    non_variant_primary_docs = 0
    parsed_meta: list[tuple[set[str], str]] = []
    for item in raw_items:
        tokens, no_ext = _tokenize_source(item.rel_source)
        parsed_meta.append((tokens, no_ext))
        if item.ext in TEXT_DOC_EXTENSIONS and not item.encrypted_pdf and not item.corrupt_pdf_error:
            is_map_like = _is_map_cue(tokens, no_ext, is_image=False) and not _is_handout_cue(tokens, no_ext)
            has_textual_content = (
                (item.ext in (".md", ".markdown", ".txt") and item.clean_chars_p12 > 0)
                or (item.ext == ".pdf" and item.clean_chars_p12 >= 60)
            )
            if not _is_preview_cue(tokens, no_ext) and not is_map_like:
                if has_textual_content:
                    non_preview_text_docs += 1
                if (
                    (item.ext != ".pdf" or item.clean_chars_p12 > 0)
                    and not _is_duplicate_cue(tokens, no_ext)
                    and not _is_handout_cue(tokens, no_ext)
                    and not _is_supplement_cue(tokens, no_ext)
                ):
                    non_variant_primary_docs += 1

    entries: list[dict] = []
    seen_primary_pdfs: list[tuple[str, str]] = []
    auto_map_count = 0

    for idx, (item, (tokens, no_ext)) in enumerate(zip(raw_items, parsed_meta), 1):
        entry_id = f"item-{idx:04d}"
        is_text_ext = item.ext in TEXT_DOC_EXTENSIONS
        is_image_ext = item.ext in IMAGE_EXTENSIONS

        role = "unsupported"
        reason = "文件格式暂不支持导入。"
        can_extract_text = False
        can_archive_asset = False
        extract_text = False
        archive_asset = False

        if item.encrypted_pdf:
            role = "unsupported"
            reason = "PDF 已加密受密码保护，无法直接解析。"
            warnings.append(f"{item.name} 已加密受密码保护，已跳过。")
        elif item.corrupt_pdf_error:
            role = "unsupported"
            reason = item.corrupt_pdf_error
            warnings.append(f"{item.name} 无法读取：{item.corrupt_pdf_error}")
        elif is_image_ext:
            can_archive_asset = True
            if _is_handout_cue(tokens, no_ext):
                role = "handout"
                archive_asset = True
                reason = "图像版玩家讲义/线索，默认归档至 packs/<id>/assets/。"
            else:
                role = "map_or_art"
                if _is_map_clutter(tokens, no_ext):
                    archive_asset = False
                    reason = "指示物/封面等美术切片，默认不自动归档（可手动勾选）。"
                elif auto_map_count >= MAX_AUTO_MAP_ASSETS:
                    archive_asset = False
                    reason = f"地图/美术数量超过自动归档上限（{MAX_AUTO_MAP_ASSETS}），默认不勾选（可手动勾选）。"
                else:
                    auto_map_count += 1
                    archive_asset = True
                    reason = "地图/场景美术文件，默认归档至 packs/<id>/assets/。"
        elif is_text_ext:
            can_extract_text = True
            if _is_preview_cue(tokens, no_ext) and non_preview_text_docs >= 1:
                role = "preview_sample"
                reason = "试读/样章文档（已存在完整模组正文），默认跳过。"
            elif _is_duplicate_cue(tokens, no_ext) and non_variant_primary_docs >= 1:
                role = "duplicate_variant"
                reason = "省墨/打印版重复副本（已存在主模组正文），默认跳过以防重复提取。"
            elif _is_handout_cue(tokens, no_ext):
                role = "handout"
                can_archive_asset = True
                archive_asset = True
                if item.ext in (".md", ".markdown", ".txt") or item.clean_chars_p12 >= 60:
                    extract_text = True
                    reason = "包含可读文本的玩家讲义/线索，默认同时解析正文并归档至 assets/。"
                else:
                    extract_text = False
                    reason = "图像型玩家讲义 PDF（可提取文字不足 60 字），默认仅归档至 assets/。"
            elif _is_map_cue(tokens, no_ext, is_image=False):
                role = "map_or_art"
                can_archive_asset = True
                if _is_map_clutter(tokens, no_ext):
                    archive_asset = False
                    reason = "封面/指示物类 PDF，默认不自动归档或解析正文。"
                elif auto_map_count >= MAX_AUTO_MAP_ASSETS:
                    archive_asset = False
                    reason = f"地图文件超过自动归档上限（{MAX_AUTO_MAP_ASSETS}），默认不勾选。"
                else:
                    auto_map_count += 1
                    archive_asset = True
                    reason = "地图 PDF，默认仅归档至 packs/<id>/assets/（可手动勾选解析文字）。"
            elif _is_supplement_cue(tokens, no_ext):
                role = "supplement_doc"
                extract_text = True
                reason = "附录/怪物数据卡补充文档，默认纳入正文解析。"
            else:
                # Check normalized page-1 text similarity against earlier primary/supplement PDFs.
                dup_match_name = ""
                dup_ratio = 0.0
                if item.ext == ".pdf" and len(item.p1_norm) >= 80:
                    for prev_name, prev_norm in seen_primary_pdfs:
                        ratio = SequenceMatcher(None, prev_norm, item.p1_norm).ratio()
                        if ratio >= 0.85:
                            dup_match_name = prev_name
                            dup_ratio = ratio
                            break
                if dup_match_name:
                    role = "duplicate_variant"
                    extract_text = False
                    reason = f"首页文本与 {dup_match_name} 高度重复（相似度 {dup_ratio:.0%}），默认跳过以免重复提取。"
                else:
                    role = "primary_doc"
                    extract_text = True
                    reason = "主模组文档，默认纳入正文解析。"
                    if item.ext == ".pdf" and len(item.p1_norm) >= 80:
                        seen_primary_pdfs.append((item.name, item.p1_norm))
        else:
            role = "unsupported"
            reason = f"暂不支持的文件扩展名（{item.ext or '无'}）。"

        entries.append({
            "entry_id": entry_id,
            "name": item.name,
            "source_kind": item.source_kind,
            "container_path": item.container_path,
            "rel_source": item.rel_source,
            "size_bytes": item.size_bytes,
            "page_count": item.page_count,
            "role": role,
            "role_label": _ROLE_LABELS[role],
            "reason": reason,
            "can_extract_text": can_extract_text,
            "can_archive_asset": can_archive_asset,
            "extract_text": extract_text,
            "archive_asset": archive_asset,
        })

    return {
        "bundle_title_hint": _suggest_title_hint(entries, input_paths),
        "source_paths": [str(p) for p in input_paths],
        "entries": entries,
        "warnings": list(dict.fromkeys(warnings)),
    }


def _sanitize_asset_filename(name: str, used_lower: set[str]) -> str:
    stem, ext = os.path.splitext(os.path.basename(name))
    clean_stem = re.sub(r"[^A-Za-z0-9._\-\u4e00-\u9fff]+", "_", stem).strip("._-")
    if not clean_stem or clean_stem in (".", ".."):
        clean_stem = "asset"
    clean_ext = re.sub(r"[^A-Za-z0-9.]", "", ext.lower())
    candidate = f"{clean_stem}{clean_ext}"
    if candidate.lower() not in used_lower:
        used_lower.add(candidate.lower())
        return candidate
    suffix_idx = 2
    while True:
        numbered = f"{clean_stem}_{suffix_idx}{clean_ext}"
        if numbered.lower() not in used_lower:
            used_lower.add(numbered.lower())
            return numbered
        suffix_idx += 1


def _entry_lookup_key(entry: dict) -> tuple[str, str, str]:
    return (entry["source_kind"], entry["container_path"], entry["rel_source"])


def _build_raw_item_map(input_paths: list[Path]) -> dict[tuple[str, str, str], _RawItem]:
    raw_items = _collect_all_items(input_paths, [])
    return {
        (item.source_kind, item.container_path, item.rel_source): item
        for item in raw_items
    }


def ingest_bundle(
    paths: str | Path | Sequence[str | Path],
    *,
    extract_entry_ids: Optional[Sequence[str]] = None,
    asset_entry_ids: Optional[Sequence[str]] = None,
    ocr_mode: str = "auto",
    vision_ocr_fn: Optional[Callable[[bytes, int], str]] = None,
    asset_staging_dir: Optional[str | Path] = None,
    target_chars: int = 4000,
    max_chars: int = 5200,
) -> dict:
    """Triage, deduplicate, ingest text sources, and stage selected assets for a bundle."""
    inspection = inspect_sources(paths)
    entries = inspection["entries"]
    entry_by_id = {e["entry_id"]: e for e in entries}

    input_paths = _normalize_input_paths(paths)
    is_single_non_zip_file = (
        len(input_paths) == 1
        and input_paths[0].is_file()
        and input_paths[0].suffix.lower() != ZIP_EXTENSION
    )

    if extract_entry_ids is None:
        extract_entries = [e for e in entries if e["extract_text"]]
        if not extract_entries and is_single_non_zip_file:
            extract_entries = [e for e in entries if e["can_extract_text"]]
    else:
        wanted_extract = set(extract_entry_ids)
        extract_entries = [
            e for e in entries
            if e["entry_id"] in wanted_extract and e["can_extract_text"]
        ]

    if not extract_entries:
        raise ModuleIngestError("NO_TEXT_SOURCES", "请至少勾选一份用于解析正文的模组文档。")

    if asset_entry_ids is None:
        asset_entries = [e for e in entries if e["archive_asset"]]
    else:
        wanted_assets = set(asset_entry_ids)
        asset_entries = [
            e for e in entries
            if e["entry_id"] in wanted_assets and e["can_archive_asset"]
        ]

    if len(asset_entries) > MAX_ASSET_COUNT:
        raise ModuleIngestError(
            "TOO_MANY_ASSETS",
            f"随包归档附件超过 {MAX_ASSET_COUNT} 个上限（当前 {len(asset_entries)} 个），请精简勾选。",
        )

    raw_map = _build_raw_item_map(input_paths)

    # Order extract docs: primary_doc (natural) -> handout -> supplement_doc -> others.
    ordered_extract = sorted(
        extract_entries,
        key=lambda e: (_ROLE_PRIORITY.get(e["role"], 9), _natural_sort_key(e["rel_source"])),
    )

    total_extracted_bytes = 0
    doc_results: list[tuple[dict, dict]] = []
    doc_errors: list[ModuleIngestError] = []
    merged_warnings: list[str] = list(inspection["warnings"])

    with tempfile.TemporaryDirectory(prefix="dnd-bundle-extract-") as tmp_dir:
        tmp_root = Path(tmp_dir)
        zip_handles: dict[Path, zipfile.ZipFile] = {}
        try:
            def read_raw_bytes(raw_item: _RawItem, max_bytes: int) -> bytes:
                nonlocal total_extracted_bytes
                if raw_item.source_kind == "file" and raw_item.disk_path is not None:
                    try:
                        fsize = int(raw_item.disk_path.stat().st_size)
                        if fsize > max_bytes:
                            raise ModuleIngestError(
                                "FILE_TOO_LARGE",
                                f"文件 {raw_item.name} 超过 {max_bytes // (1024 * 1024)} MiB 上限。",
                            )
                        if total_extracted_bytes + fsize > MAX_EXTRACTED_TOTAL_BYTES:
                            raise ModuleIngestError("FILE_TOO_LARGE", "所选文档及附件总大小超过 500 MiB 上限。")
                        total_extracted_bytes += fsize
                        return raw_item.disk_path.read_bytes()
                    except ModuleIngestError:
                        raise
                    except OSError as exc:
                        raise ModuleIngestError("FILE_NOT_FOUND", f"无法读取模组文件 {raw_item.name}：{exc}") from exc

                assert raw_item.zip_path is not None and raw_item.zip_member is not None
                try:
                    zf = zip_handles.get(raw_item.zip_path)
                    if zf is None:
                        zf = zipfile.ZipFile(raw_item.zip_path, "r")
                        zip_handles[raw_item.zip_path] = zf
                    remaining_budget = MAX_EXTRACTED_TOTAL_BYTES - total_extracted_bytes
                    effective_cap = min(max_bytes, remaining_budget)
                    if effective_cap < 0:
                        raise ModuleIngestError("FILE_TOO_LARGE", "压缩包解压总大小超过 500 MiB 上限。")
                    data = _read_zip_member_bounded(zf, raw_item.zip_member, max_bytes=effective_cap)
                except ModuleIngestError:
                    raise
                except (KeyError, FileNotFoundError, OSError) as exc:
                    raise ModuleIngestError("FILE_NOT_FOUND", f"找不到压缩包内模组文件 {raw_item.name}：{exc}") from exc
                except (zipfile.BadZipFile, zlib.error, EOFError) as exc:
                    raise ModuleIngestError("UNSUPPORTED_FORMAT", f"读取压缩包条目 {raw_item.name} 失败：{exc}") from exc
                total_extracted_bytes += len(data)
                return data

            # 1. Extract textual docs
            for doc_idx, entry in enumerate(ordered_extract, 1):
                raw_item = raw_map.get(_entry_lookup_key(entry))
                if raw_item is None:
                    raise ModuleIngestError("FILE_NOT_FOUND", f"模组文件已不存在：{entry['name']}")
                if raw_item.source_kind == "file" and raw_item.disk_path is not None:
                    try:
                        fsize = int(raw_item.disk_path.stat().st_size)
                    except OSError as exc:
                        raise ModuleIngestError("FILE_NOT_FOUND", f"无法访问模组文件 {entry['name']}：{exc}") from exc
                    if fsize > MAX_TEXT_DOC_BYTES:
                        raise ModuleIngestError(
                            "FILE_TOO_LARGE",
                            f"文档 {entry['name']} 超过 {MAX_TEXT_DOC_BYTES // (1024 * 1024)} MiB 上限。",
                        )
                    if total_extracted_bytes + fsize > MAX_EXTRACTED_TOTAL_BYTES:
                        raise ModuleIngestError("FILE_TOO_LARGE", "所选文档总大小超过 500 MiB 上限。")
                    total_extracted_bytes += fsize
                    source_for_ingest = raw_item.disk_path
                else:
                    data = read_raw_bytes(raw_item, MAX_TEXT_DOC_BYTES)
                    safe_tmp_name = f"{doc_idx:04d}_{re.sub(r'[^A-Za-z0-9._-]+', '_', entry['name'])}"
                    tmp_file = tmp_root / safe_tmp_name
                    tmp_file.write_bytes(data)
                    source_for_ingest = tmp_file

                try:
                    res = ingest_document(
                        source_for_ingest,
                        ocr_mode=ocr_mode,
                        vision_ocr_fn=vision_ocr_fn,
                        target_chars=target_chars,
                        max_chars=max_chars,
                    )
                    doc_results.append((entry, res))
                except ModuleIngestError as exc:
                    if len(ordered_extract) == 1:
                        raise
                    doc_errors.append(exc)
                    merged_warnings.append(f"{entry['name']} 未能提取有效正文（{exc.detail}），已跳过。")

            if not doc_results:
                raise doc_errors[0]

            # 2. Stage selected assets
            used_asset_names: set[str] = set()
            total_asset_bytes = 0
            staged_assets: list[dict] = []
            staging_root: Optional[Path] = None
            if asset_staging_dir is not None:
                staging_root = Path(asset_staging_dir).expanduser().resolve()
                staging_root.mkdir(parents=True, exist_ok=True)

            for entry in asset_entries:
                raw_item = raw_map.get(_entry_lookup_key(entry))
                if raw_item is None:
                    raise ModuleIngestError("FILE_NOT_FOUND", f"附件文件已不存在：{entry['name']}")
                safe_name = _sanitize_asset_filename(entry["name"], used_asset_names)
                rel_path = f"assets/{safe_name}"

                if raw_item.source_kind == "file" and raw_item.disk_path is not None:
                    try:
                        fsize = int(raw_item.disk_path.stat().st_size)
                    except OSError as exc:
                        raise ModuleIngestError("FILE_NOT_FOUND", f"无法访问附件文件 {entry['name']}：{exc}") from exc
                    if fsize > MAX_ASSET_FILE_BYTES:
                        raise ModuleIngestError(
                            "FILE_TOO_LARGE",
                            f"附件 {entry['name']} 超过 {MAX_ASSET_FILE_BYTES // (1024 * 1024)} MiB 单文件上限。",
                        )
                    if total_asset_bytes + fsize > MAX_ASSETS_TOTAL_BYTES:
                        raise ModuleIngestError(
                            "FILE_TOO_LARGE",
                            f"随包归档附件总大小超过 {MAX_ASSETS_TOTAL_BYTES // (1024 * 1024)} MiB 上限。",
                        )
                    total_asset_bytes += fsize
                    staged_path_str: Optional[str] = None
                    if staging_root is not None:
                        dest = (staging_root / safe_name).resolve()
                        if dest.parent != staging_root:
                            raise ModuleIngestError("UNSAFE_ARCHIVE_PATH", f"非法附件目标路径：{safe_name}")
                        try:
                            shutil.copyfile(raw_item.disk_path, dest)
                        except OSError as exc:
                            raise ModuleIngestError("FILE_NOT_FOUND", f"复制附件 {entry['name']} 失败：{exc}") from exc
                        staged_path_str = str(dest)
                    actual_size = fsize
                else:
                    data = read_raw_bytes(raw_item, MAX_ASSET_FILE_BYTES)
                    actual_size = len(data)
                    if total_asset_bytes + actual_size > MAX_ASSETS_TOTAL_BYTES:
                        raise ModuleIngestError(
                            "FILE_TOO_LARGE",
                            f"随包归档附件总大小超过 {MAX_ASSETS_TOTAL_BYTES // (1024 * 1024)} MiB 上限。",
                        )
                    total_asset_bytes += actual_size
                    staged_path_str = None
                    if staging_root is not None:
                        dest = (staging_root / safe_name).resolve()
                        if dest.parent != staging_root:
                            raise ModuleIngestError("UNSAFE_ARCHIVE_PATH", f"非法附件目标路径：{safe_name}")
                        dest.write_bytes(data)
                        staged_path_str = str(dest)

                staged_assets.append({
                    "entry_id": entry["entry_id"],
                    "name": entry["name"],
                    "rel_path": rel_path,
                    "role": entry["role"],
                    "role_label": entry["role_label"],
                    "size_bytes": actual_size,
                    "staged_path": staged_path_str,
                })
        finally:
            for zf in zip_handles.values():
                zf.close()

    # Merge multi-doc results while preserving 100% single-doc compatibility.
    multi_doc = len(doc_results) > 1
    merged_chunks: list[dict] = []
    merged_toc: list[dict] = []
    merged_ocr_pages: list[int] = []
    total_pages = 0
    formats_seen: set[str] = set()

    for entry, res in doc_results:
        doc_stem = Path(entry["name"]).stem
        formats_seen.add(res["format"])
        for w in res.get("warnings") or ():
            merged_warnings.append(f"[{entry['name']}] {w}" if multi_doc else w)
        for p in res.get("ocr_pages") or ():
            merged_ocr_pages.append(total_pages + int(p))
        for t in res.get("toc") or ():
            merged_toc.append({
                "level": t["level"],
                "title": f"[{doc_stem}] {t['title']}" if multi_doc else t["title"],
                "page": total_pages + int(t["page"]) if multi_doc else int(t["page"]),
            })
        for chunk in res.get("chunks") or ():
            new_chunk = dict(chunk)
            if multi_doc:
                new_chunk["title"] = f"[{doc_stem}] {chunk['title']}"
                new_chunk["page_start"] = total_pages + int(chunk["page_start"])
                new_chunk["page_end"] = total_pages + int(chunk["page_end"])
            merged_chunks.append(new_chunk)
        total_pages += int(res.get("page_count") or 0)

    for idx, chunk in enumerate(merged_chunks, 1):
        chunk["chunk_id"] = f"chunk-{idx:04d}"

    if not multi_doc:
        only_entry, only_res = doc_results[0]
        source_name = only_entry["name"] if only_entry["source_kind"] == "zip_member" else only_res["source_name"]
        fmt = only_res["format"]
    else:
        source_name = (
            input_paths[0].name
            if len(input_paths) == 1 and input_paths[0].suffix.lower() == ZIP_EXTENSION
            else doc_results[0][0]["name"]
        )
        fmt = next(iter(formats_seen)) if len(formats_seen) == 1 else "bundle"

    return {
        "source_name": source_name,
        "format": fmt,
        "page_count": total_pages,
        "ocr_pages": merged_ocr_pages,
        "warnings": list(dict.fromkeys(merged_warnings)),
        "toc": merged_toc,
        "chunks": merged_chunks,
        "inspection": inspection,
        "staged_assets": staged_assets,
    }
