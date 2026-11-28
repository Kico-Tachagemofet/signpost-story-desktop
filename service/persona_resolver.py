# -*- coding: utf-8 -*-
"""Unified seed persona reader and per-version persona + notes composer.

Reads canonical seed cards from `party/<slug>.md` without mutating source files,
slices strictly after the FIRST `---` divider line (preserving any subsequent
`---` dividers inside the body), and composes base persona text with optional
version-specific notes.
"""
from pathlib import Path


MAX_SEED_BYTES = 256_000
NOTES_HEADER = "【本版本补充微调】"


def strip_card_header(raw_text):
    """Return everything after the FIRST `---` line, stripped."""
    if not isinstance(raw_text, str) or not raw_text:
        return ""
    lines = raw_text.splitlines()
    for idx, line in enumerate(lines):
        if line.strip() == "---":
            return "\n".join(lines[idx + 1:]).strip()
    return raw_text.strip()


def _normalize_seed_filename(name_or_ref):
    if not isinstance(name_or_ref, str):
        return None
    ref = name_or_ref.strip().replace("\\", "/")
    if not ref:
        return None
    if ref.lower().startswith("party/"):
        ref = ref[6:].strip()
    if not ref or "/" in ref or "\\" in ref or "\x00" in ref or ".." in ref:
        return None
    stem = ref[:-3] if ref.lower().endswith(".md") else ref
    stem = stem.strip().lower()
    if not stem or stem in (".", "..") or ".." in stem:
        return None
    return f"{stem}.md"


def read_seed_persona(party_dir, name_or_ref):
    """Safely read `party/<slug>.md` and return the body after the first `---`."""
    if not party_dir:
        return ""
    filename = _normalize_seed_filename(name_or_ref)
    if not filename:
        return ""
    try:
        root = Path(party_dir).resolve()
        if not root.is_dir():
            return ""
        target = (root / filename).resolve()
        if target.parent != root or not target.is_file():
            return ""
        if target.stat().st_size > MAX_SEED_BYTES:
            return ""
        raw_text = target.read_text(encoding="utf-8")
    except OSError:
        return ""
    return strip_card_header(raw_text)


def compose_persona(persona_obj, *, fallback_text=""):
    """Compose base persona text + optional version notes."""
    if isinstance(persona_obj, str):
        body = persona_obj.strip()
        notes = ""
    elif isinstance(persona_obj, dict):
        body = str(persona_obj.get("text") or "").strip()
        notes = str(persona_obj.get("notes") or "").strip()
    else:
        body = ""
        notes = ""
    if not body:
        body = str(fallback_text or "").strip()
    if notes:
        if body:
            return f"{body}\n\n---\n{NOTES_HEADER}\n{notes}"
        return notes
    return body


def resolve_member_persona(party_dir, *, name="", persona_obj=None):
    """Resolve full persona text for a party member from persona_obj or seed."""
    fallback_text = ""
    base_source = persona_obj.get("base_source") if isinstance(persona_obj, dict) else None
    if isinstance(base_source, str) and base_source.strip():
        fallback_text = read_seed_persona(party_dir, base_source.strip())
    if not fallback_text and isinstance(name, str) and name.strip():
        fallback_text = read_seed_persona(party_dir, name.strip())
    return compose_persona(persona_obj, fallback_text=fallback_text)


def has_persona_content(persona_obj):
    if isinstance(persona_obj, str):
        return bool(persona_obj.strip())
    if isinstance(persona_obj, dict):
        return bool(str(persona_obj.get("text") or "").strip()
                    or str(persona_obj.get("notes") or "").strip())
    return False


def has_persona_notes(persona_obj):
    if isinstance(persona_obj, dict):
        return bool(str(persona_obj.get("notes") or "").strip())
    return False
