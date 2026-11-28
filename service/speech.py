"""Optional English performance copies; reading prose remains the narrative source.

The language gate is intentionally conservative, not a full English detector.
It excludes non-Latin scripts and refuses unrecognized bracket instructions.
No translation, model call, or story fact is invented here.
"""
from __future__ import annotations

from copy import deepcopy
import re
import unicodedata


VERSION = "speech/1"
AUDIO_TAGS = frozenset({
    "happy", "sad", "excited", "angry", "annoyed", "thoughtful", "surprised",
    "curious", "sarcastic", "amused", "warm", "playful", "casual", "relaxed",
    "calm", "serious", "gentle", "softly", "soft", "quiet", "whisper",
    "whispers", "whispering", "laughs", "laughing", "chuckles", "light chuckle",
    "soft chuckle", "soft laugh", "sighs", "exhales", "exhales sharply",
    "inhales deeply", "wheezing", "groan", "snorts", "clears throat",
    "short pause", "long pause", "appalled", "mischievously", "mischievous",
    "crying", "kissing", "laughs harder", "starts laughing",
})
SOUND_LABELS = {
    "laughs": "笑了起来", "laughing": "笑了起来", "chuckles": "轻笑",
    "light chuckle": "轻笑", "soft chuckle": "轻笑", "soft laugh": "轻笑",
    "sighs": "叹气", "exhales": "呼气", "exhales sharply": "急促呼气",
    "inhales deeply": "深吸一口气", "wheezing": "喘息", "groan": "低哼",
    "snorts": "轻哼", "clears throat": "清了清嗓子",
    "short pause": "短暂停顿", "long pause": "停顿片刻",
}
_TAG = re.compile(r"\[([^\[\]\r\n]+)\]")
_PARAGRAPH = re.compile(r"\r?\n[^\S\r\n]*\r?\n(?:[^\S\r\n]*\r?\n)*")
_EN_QUOTE = re.compile(r'["“]([^"”]*[A-Za-z][^"”]*)["”]')
_CODE = re.compile(r"(?<!`)(`+)(?!`)(.*?)\1(?!`)", re.DOTALL)
_EDGE_MARKS = ' \t\r\n"“”*()（）「」『』'


def tag_name(value):
    return " ".join(value.lower().split())


def strip_tags(text):
    """Remove recognized auditory tokens only; preserve ordinary square brackets."""
    return _TAG.sub(lambda m: "" if tag_name(m[1]) in AUDIO_TAGS else m[0], text)


def has_audio_tag(text):
    return any(tag_name(match[1]) in AUDIO_TAGS for match in _TAG.finditer(text or ""))


def strip_all_tags(text):
    """Remove every square-bracket token, including free-form delivery directions."""
    return _TAG.sub("", text)


def audio_text_loose(text):
    """小剧场 read-aloud: any short English bracket direction, not only the DND vocabulary.

    ElevenLabs v4 accepts free-form directions such as
    "[casual, conversational, brisk natural pace, light emphasis]".  The DND
    prose path keeps its strict vocabulary; only st_text/st_say use this.
    """
    if not isinstance(text, str) or not text.strip() or len(text) > 20000:
        return None
    tags = []
    for match in _TAG.finditer(text):
        tag = " ".join(match.group(1).split())
        if not tag or len(tag) > 160:
            return None
        tags.append(tag)
    plain = strip_all_tags(text)
    if "[" in plain or "]" in plain:
        return None
    if any(c.isalpha() and "LATIN" not in unicodedata.name(c, "") for c in plain):
        return None
    if any(ord(c) < 32 and c not in "\n\r\t" for c in text):
        return None
    return plain, tags


def drop_unknown_tags(text):
    """Drop bracketed tokens that are not in the audio-tag vocabulary.

    Used on model-supplied read-aloud scripts so one unrecognized tag cannot
    make an otherwise good line unreadable. Ordinary text is untouched.
    """
    return _TAG.sub(lambda m: "" if tag_name(m[1]) not in AUDIO_TAGS else m[0], text)


def _reading_tags(text):
    """Reserved tokens are literal only when escaped or in a paired code span."""
    code = [(m.start(), m.end()) for m in _CODE.finditer(text)]
    for match in _TAG.finditer(text):
        if tag_name(match[1]) not in AUDIO_TAGS or any(a <= match.start() < b for a, b in code):
            continue
        slash, at = 0, match.start() - 1
        while at >= 0 and text[at] == "\\":
            slash += 1; at -= 1
        if slash % 2:
            continue
        yield match


def _strip_reading_tags(text):
    tags = list(_reading_tags(text))
    for match in reversed(tags):
        text = text[:match.start()] + text[match.end():]
    return text


def _occurrences(text, prose):
    if not text:
        return []
    found, at = [], 0
    while (at := prose.find(text, at)) >= 0:
        found.append((at, at + len(text)))
        at += 1
    return found


def valid_span(span, prose):
    if not isinstance(span, dict):
        return None
    a, b = span.get("start"), span.get("end")
    if type(a) is int and type(b) is int and 0 <= a < b <= len(prose):
        return a, b
    return None


def resolve_span(span, text, prose):
    """Unlike the legacy first-find fallback, repeated text is never guessed."""
    pair = valid_span(span, prose)
    if pair and prose[pair[0]:pair[1]] == text:
        return {"start": pair[0], "end": pair[1]}, None
    matches = _occurrences(text, prose)
    if len(matches) == 1:
        a, b = matches[0]
        return {"start": a, "end": b}, "relocated"
    return None, "ambiguous" if matches else "out_of_range"


def paragraphs(prose):
    cursor = 0
    for match in _PARAGRAPH.finditer(prose):
        if prose[cursor:match.start()].strip():
            yield cursor, match.start()
        cursor = match.end()
    if prose[cursor:].strip():
        yield cursor, len(prose)


def _trim_range(prose, a, b):
    while a < b and prose[a].isspace():
        a += 1
    while b > a and prose[b - 1].isspace():
        b -= 1
    return a, b


def _only_punctuation(text):
    return not any(c.isalnum() for c in text)


def _apply_edits(text, edits):
    """Return edited text and a Unicode-codepoint boundary map."""
    chunks, mapping, cursor, size = [], [0] * (len(text) + 1), 0, 0
    for a, b, replacement in sorted(edits):
        if a < cursor:
            continue
        chunks.append(text[cursor:a])
        for old in range(cursor, a + 1):
            mapping[old] = size + old - cursor
        size += a - cursor
        chunks.append(replacement)
        for old in range(a, b):
            mapping[old] = size
        size += len(replacement)
        mapping[b] = size
        cursor = b
    chunks.append(text[cursor:])
    for old in range(cursor, len(text) + 1):
        mapping[old] = size + old - cursor
    return "".join(chunks), mapping


def prepare_reading(output):
    """Normalize reserved performance tags while preserving literal bracket text.

    Model audit data is untouched. Enabled output reserves unescaped known tags
    in all prose positions; unknown brackets, escaped tokens and paired code
    spans remain literal. Empty sound-only lines retain a readable description.
    All source offsets are remapped together.
    """
    result = deepcopy(output)
    prose = result.get("prose")
    if not isinstance(prose, str):
        return result, []
    ranges, anchored = set(), []
    for line in result.get("npc_lines") if isinstance(result.get("npc_lines"), list) else []:
        if not isinstance(line, dict) or not isinstance(line.get("text"), str) or not line["text"]:
            continue
        span, note = resolve_span(line.get("prose_span"), line["text"], prose)
        anchored.append((line, span))
        ranges.update(_occurrences(line["text"], prose))
        if note == "ambiguous":
            line["_speech_ambiguous"] = True
    # Also preserve readable sound-only paragraphs with absent/malformed ownership.
    ranges.update(paragraphs(prose))
    reserved = {m.start(): m for m in _reading_tags(prose)}
    edits, covered = [], set()
    # Full dialogue ranges also cover misplaced mid-sentence tags.
    for a, b in sorted(ranges):
        fragment = prose[a:b]
        tags = [m for m in _TAG.finditer(fragment) if a + m.start() in reserved]
        if not tags:
            continue
        remainder = _TAG.sub(lambda m: "" if a + m.start() in reserved else m[0], fragment)
        if _only_punctuation(remainder):
            labels = list(dict.fromkeys(SOUND_LABELS.get(tag_name(m[1])) for m in tags))
            edits.append((a, b, "，".join(label for label in labels if label)))
            covered.update(range(a, b))
            continue
        # A quoted sound token with an existing Chinese caption needs no empty quotes.
        empty_quotes = re.compile(r'["“]((?:\s*\[[^\[\]\r\n]+\]\s*)+)["”]')
        for quote in empty_quotes.finditer(fragment):
            if all(a + quote.start(1) + m.start() in reserved for m in _TAG.finditer(quote[1])) and not strip_tags(quote[1]).strip():
                x, y = a + quote.start(), a + quote.end()
                edits.append((x, y, ""))
                covered.update(range(x, y))
        for match in tags:
            x, y = a + match.start(), a + match.end()
            if x not in covered:
                edits.append((x, y, ""))
                covered.update(range(x, y))
    # Includes narration-middle and unattributed quoted-dialogue tokens.
    for at, match in reserved.items():
        if at not in covered:
            edits.append((at, match.end(), ""))
            covered.update(range(at, match.end()))
    clean, mapping = _apply_edits(prose, edits)
    result["prose"] = clean
    for line, span in anchored:
        if span:
            a, b = mapping[span["start"]], mapping[span["end"]]
            line["text"], line["prose_span"] = clean[a:b], {"start": a, "end": b}
        else:
            matches = _occurrences(line["text"], prose)
            line["text"] = clean[mapping[matches[0][0]]:mapping[matches[0][1]]] if matches else _strip_reading_tags(line["text"])
            line["prose_span"] = None
    for item in result.get("env_changes") if isinstance(result.get("env_changes"), list) else []:
        if not isinstance(item, dict) or not isinstance(item.get("description"), str):
            continue
        span, _ = resolve_span(item.get("prose_span"), item["description"], prose)
        if span:
            a, b = mapping[span["start"]], mapping[span["end"]]
            item["description"], item["prose_span"] = clean[a:b], {"start": a, "end": b}
        else:
            item["description"] = _strip_reading_tags(item["description"])
    speech = result.get("speech")
    if isinstance(speech, dict) and isinstance(speech.get("segments"), list):
        for item in speech["segments"]:
            if isinstance(item, dict) and (span := valid_span(item.get("prose_span"), prose)):
                item["prose_span"] = {"start": mapping[span[0]], "end": mapping[span[1]]}
    return result, (["recognized_audio_tags_removed_from_reading"] if clean != prose else [])


def english_source(line):
    """The English half of the established English-then-Chinese dialogue line."""
    text = _strip_reading_tags(line).strip()
    if text.startswith(('"', '“')):
        end = '"' if text[0] == '"' else '”'
        stop = text.find(end, 1)
        if stop < 0:
            return ""
        quoted = text[1:stop].strip()
        # English and its Chinese translation may share one pair of quotes.
        at = next((i for i, c in enumerate(quoted) if c.isalpha() and "LATIN" not in unicodedata.name(c, "")), len(quoted))
        return quoted[:at].strip(_EDGE_MARKS) if 0 < at < len(quoted) else quoted
    # Older records sometimes omit quotes. Stop at the first non-Latin letter.
    at = next((i for i, c in enumerate(text) if c.isalpha() and "LATIN" not in unicodedata.name(c, "")), len(text))
    return text[:at].strip(_EDGE_MARKS)


def _spoken(text):
    return " ".join(text.strip(_EDGE_MARKS).split())


def _audio_text(text):
    if not isinstance(text, str) or not text.strip() or len(text) > 20000:
        return None
    tags = [tag_name(m[1]) for m in _TAG.finditer(text)]
    if any(t not in AUDIO_TAGS for t in tags):
        return None
    plain = strip_tags(text)
    if "[" in plain or "]" in plain:
        return None
    if any(c.isalpha() and "LATIN" not in unicodedata.name(c, "") for c in plain):
        return None
    if any(ord(c) < 32 and c not in "\n\r\t" for c in text):
        return None
    return plain, tags


def plain_audio_text(text):
    """Spoken text for the 小剧场 read-aloud: any script, no English requirement.

    The DND path (`_audio_text`) rejects non-Latin letters because it always
    translates to English first. 小剧场 reads the prose as written, so only
    structural checks apply here.
    """
    if not isinstance(text, str) or not text.strip() or len(text) > 20000:
        return None
    tags = [tag_name(m[1]) for m in _TAG.finditer(text)]
    if any(t not in AUDIO_TAGS for t in tags):
        return None
    plain = strip_tags(text)
    if "[" in plain or "]" in plain:
        return None
    if any(ord(c) < 32 and c not in "\n\r\t" for c in text):
        return None
    return plain, tags


def _source_units(prose, lines):
    occupied, blocked, units, issues = [], [], [], False
    candidates = []
    for line in lines:
        span = valid_span(line.get("prose_span"), prose)
        text, speaker = line.get("text"), line.get("npc_ref")
        if not span or not isinstance(text, str) or prose[span[0]:span[1]] != text or not speaker or speaker in ("npc:unknown", "narrator"):
            issues = True
            blocked.extend(_occurrences(text, prose) if isinstance(text, str) else [])
            continue
        candidates.append((span[0], span[1], speaker))
    for a, b, speaker in candidates:
        if sum(x < b and y > a for x, y, _ in candidates) != 1:
            blocked.append((a, b)); issues = True
            continue
        occupied.append((a, b))
        units.append((a, b, "dialogue", speaker))
    for begin, end in paragraphs(prose):
        cuts = sorted({begin, end, *(max(begin, a) for a, b in occupied if a < end and b > begin),
                       *(min(end, b) for a, b in occupied if a < end and b > begin)})
        for a, b in zip(cuts, cuts[1:]):
            if any(x <= a and y >= b for x, y in occupied):
                continue
            a, b = _trim_range(prose, a, b)
            if a == b:
                continue
            if any(x < b and y > a for x, y in blocked) or _EN_QUOTE.search(prose[a:b]):
                issues = True
                continue
            units.append((a, b, "narration", "narrator"))
    return sorted(units), issues


def validate_speech(value, prose, lines):
    """Validate only optional performance data; failure never discards the beat."""
    result = {"version": VERSION, "language": "en", "segments": [], "status": "unavailable"}
    units, incomplete = _source_units(prose, lines)
    if not isinstance(value, dict) or value.get("version") != VERSION or value.get("language") != "en" or not isinstance(value.get("segments"), list):
        return result
    coverage = value.get("coverage", "all")
    if coverage not in ("all", "dialogue"):
        return result
    if coverage == "dialogue":
        result["coverage"] = "dialogue"
        units = [unit for unit in units if unit[2] == "dialogue"]
    accepted, seen = [], set()
    if len(value["segments"]) > 256:
        return result
    for item in value["segments"]:
        if not isinstance(item, dict) or not (span := valid_span(item.get("prose_span"), prose)):
            incomplete = True; continue
        key = (*span, item.get("kind"), item.get("speaker"))
        if key not in units or key in seen or not (audio := _audio_text(item.get("text"))):
            incomplete = True; continue
        plain, tags = audio
        source = prose[span[0]:span[1]]
        if item["kind"] == "dialogue":
            original = english_source(source)
            sounds = [t for t in tags if t in SOUND_LABELS]
            sound_only = (_only_punctuation(plain) and bool(sounds)
                          and all(SOUND_LABELS[t] in source for t in sounds)
                          and not _EN_QUOTE.search(source)
                          and (not _spoken(original) or _spoken(original).rstrip(":：") == item["speaker"]))
            if sound_only:
                pass
            elif _spoken(original):
                if _spoken(plain) != _spoken(original):
                    incomplete = True; continue
            else:
                incomplete = True; continue
        elif not any(c.isalpha() for c in plain):
            incomplete = True; continue
        seen.add(key)
        accepted.append({"kind": item["kind"], "speaker": item["speaker"], "text": item["text"].strip(),
                         "prose_span": {"start": span[0], "end": span[1]}})
    accepted.sort(key=lambda item: item["prose_span"]["start"])
    result["segments"] = accepted
    result["status"] = ("partial" if incomplete or seen != set(units) else "ready") if accepted else ("ready" if coverage == "dialogue" and not units and not incomplete else "unavailable")
    return result
