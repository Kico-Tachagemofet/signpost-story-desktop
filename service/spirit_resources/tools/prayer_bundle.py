#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Deterministic binary prayer container with integrity verification."""

from __future__ import annotations

import hashlib
import json
import struct
import unicodedata
import zlib
from pathlib import Path
from typing import Any, Dict


MAGIC = b"ASTPRAY1"
FORMAT_VERSION = 1


class PrayerBundleError(RuntimeError):
    pass


def canonicalize_prayer(text: str) -> str:
    normalized = unicodedata.normalize("NFC", text)
    normalized = normalized.replace("\r\n", "\n").replace("\r", "\n")
    return normalized.strip() + "\n"


def build_bundle(source_path: Path, output_path: Path) -> Dict[str, Any]:
    text = canonicalize_prayer(Path(source_path).read_text(encoding="utf-8"))
    payload = text.encode("utf-8")
    header = {
        "format_version": FORMAT_VERSION,
        "encoding": "utf-8",
        "normalization": "NFC",
        "compression": "zlib-9",
        "payload_length": len(payload),
        "payload_sha256": hashlib.sha256(payload).hexdigest(),
    }
    header_bytes = json.dumps(
        header,
        ensure_ascii=True,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("ascii")
    blob = MAGIC + struct.pack(">I", len(header_bytes)) + header_bytes + zlib.compress(payload, 9)
    Path(output_path).write_bytes(blob)
    return {**header, "bundle_sha256": hashlib.sha256(blob).hexdigest()}


def load_bundle(bundle_path: Path) -> Dict[str, Any]:
    blob = Path(bundle_path).read_bytes()
    if len(blob) < len(MAGIC) + 4 or not blob.startswith(MAGIC):
        raise PrayerBundleError("Prayer bundle magic/version is invalid")
    header_offset = len(MAGIC)
    header_length = struct.unpack(">I", blob[header_offset:header_offset + 4])[0]
    header_start = header_offset + 4
    header_end = header_start + header_length
    if header_end > len(blob):
        raise PrayerBundleError("Prayer bundle header is truncated")
    try:
        header = json.loads(blob[header_start:header_end].decode("ascii"))
        payload = zlib.decompress(blob[header_end:])
    except (UnicodeDecodeError, json.JSONDecodeError, zlib.error) as exc:
        raise PrayerBundleError(f"Prayer bundle cannot be decoded: {exc}") from exc
    if header.get("format_version") != FORMAT_VERSION:
        raise PrayerBundleError("Unsupported prayer bundle version")
    if header.get("encoding") != "utf-8" or header.get("normalization") != "NFC":
        raise PrayerBundleError("Prayer bundle encoding contract is invalid")
    if header.get("payload_length") != len(payload):
        raise PrayerBundleError("Prayer payload length mismatch")
    payload_hash = hashlib.sha256(payload).hexdigest()
    if header.get("payload_sha256") != payload_hash:
        raise PrayerBundleError("Prayer payload checksum mismatch")
    try:
        text = payload.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise PrayerBundleError("Prayer payload is not valid UTF-8") from exc
    if canonicalize_prayer(text) != text:
        raise PrayerBundleError("Prayer payload is not canonical NFC/LF text")
    return {
        "text": text,
        "payload_sha256": payload_hash,
        "bundle_sha256": hashlib.sha256(blob).hexdigest(),
        "header": header,
    }
