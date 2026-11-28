// speech/1 is a reading-derived companion track. These checks are also applied
// client-side so imported or older records never turn Chinese prose into TTS.
export const AUDIO_TAGS = Object.freeze([
  'happy', 'sad', 'excited', 'angry', 'annoyed', 'thoughtful', 'surprised', 'curious',
  'sarcastic', 'amused', 'warm', 'playful', 'casual', 'relaxed', 'calm', 'serious',
  'gentle', 'softly', 'soft', 'quiet', 'whisper', 'whispers', 'whispering', 'laughs',
  'laughing', 'chuckles', 'light chuckle', 'soft chuckle', 'soft laugh', 'sighs',
  'exhales', 'exhales sharply', 'inhales deeply', 'wheezing', 'groan', 'snorts',
  'clears throat', 'short pause', 'long pause',
]);
export const SOUND_TEXT = Object.freeze({
  laughs: '笑了起来', laughing: '笑了起来', chuckles: '轻笑', 'light chuckle': '轻笑',
  'soft chuckle': '轻笑', 'soft laugh': '轻笑', sighs: '叹气', exhales: '呼气',
  'exhales sharply': '急促呼气', 'inhales deeply': '深吸一口气', wheezing: '喘息',
  groan: '低哼', snorts: '轻哼', 'clears throat': '清了清嗓子', 'short pause': '短暂停顿',
  'long pause': '停顿片刻',
});
const tagSet = new Set(AUDIO_TAGS);
const tagName = value => value.trim().toLowerCase().replace(/\s+/g, ' ');
const bracketPattern = /\[([^\[\]\r\n]+)\]/g;
const nonLatinLetter = character => /\p{L}/u.test(character) && !/\p{Script=Latin}/u.test(character);
const pointLength = text => Array.from(text).length;
const pointSlice = (text, start, end) => Array.from(text).slice(start, end).join('');
const stripQuotes = text => text.trim().replace(/^["“”*()（）「」『』\s]+|["“”*()（）「」『』\s]+$/g, '').trim();
const normalizedWords = text => stripQuotes(stripAudioTags(text)).replace(/\s+/g, ' ');

function protectedRanges(text) {
  const ranges = [];
  for (let cursor = 0; cursor < text.length;) {
    if (text[cursor] === '\\' && text[cursor + 1] === '[') {
      const end = text.indexOf(']', cursor + 2);
      ranges.push([cursor, end < 0 ? text.length : end + 1]); cursor = ranges.at(-1)[1];
    } else if (text[cursor] === '`') {
      let count = 1;
      while (text[cursor + count] === '`') count += 1;
      const end = text.indexOf('`'.repeat(count), cursor + count);
      ranges.push([cursor, end < 0 ? text.length : end + count]); cursor = ranges.at(-1)[1];
    } else cursor += 1;
  }
  return ranges;
}
const unprotectedTags = text => {
  const protectedSpans = protectedRanges(text);
  return [...text.matchAll(bracketPattern)].filter(match => !protectedSpans.some(([a, b]) => a <= match.index && match.index < b));
};

export function stripAudioTags(text) {
  const raw = String(text || ''), protectedSpans = protectedRanges(raw);
  return raw.replace(bracketPattern, (whole, name, index) => tagSet.has(tagName(name))
    && !protectedSpans.some(([a, b]) => a <= index && index < b) ? '' : whole);
}

export function cleanDialogueText(text) {
  const raw = String(text || '');
  const stripped = stripAudioTags(raw);
  if (stripped === raw) return raw;
  const cleaned = stripped.replace(/["“]\s*["”]/g, '');
  // A sound must remain visible even when an old or streamed line has no words.
  if (cleaned.replace(/[\s"“”'‘’*.,!?…—-]/g, '')) return cleaned;
  const sounds = unprotectedTags(raw).map(match => SOUND_TEXT[tagName(match[1])]).filter(Boolean);
  return sounds.length ? [...new Set(sounds)].join('，') : cleaned;
}

export function cleanQuotedPreview(text) {
  // Audio words are reserved controls in generated prose. Unknown brackets,
  // escaped literals and inline code remain intact, including while streaming.
  let raw = String(text || '');
  const unfinished = /\[([^\[\]\r\n]*)$/.exec(raw);
  if (unfinished && AUDIO_TAGS.some(name => name.startsWith(tagName(unfinished[1])))
      && !protectedRanges(raw).some(([a, b]) => a <= unfinished.index && unfinished.index < b)) raw = raw.slice(0, unfinished.index);
  return raw.split(/(\r?\n[^\S\r\n]*\r?\n(?:[^\S\r\n]*\r?\n)*)/).map(cleanDialogueText).join('');
}

function validSpan(span, length) {
  return span && Number.isInteger(span.start) && Number.isInteger(span.end)
    && span.start >= 0 && span.end > span.start && span.end <= length;
}

export function validNpcLines(prose, npcLines) {
  const length = pointLength(prose);
  const lines = (Array.isArray(npcLines) ? npcLines : []).filter(line => line && typeof line.npc_ref === 'string' && line.npc_ref && !['narrator', 'npc:unknown'].includes(line.npc_ref)
    && typeof line.text === 'string' && validSpan(line.prose_span, length)
    && pointSlice(prose, line.prose_span.start, line.prose_span.end) === line.text)
    .sort((left, right) => left.prose_span.start - right.prose_span.start);
  // Ambiguous overlapping owners are not eligible for voice export.
  return lines.filter((line, index) => !lines.some((other, otherIndex) => otherIndex !== index
    && other.prose_span.start < line.prose_span.end && other.prose_span.end > line.prose_span.start));
}

export function readingSlice(prose, start, end, npcLines) {
  return cleanDialogueText(pointSlice(prose, start, end));
}

function narrativeUnits(prose, lines) {
  const chars = Array.from(prose), units = [];
  const append = (start, end) => {
    const text = chars.slice(start, end).join('');
    let cursor = 0;
    for (const part of text.split(/(\r?\n[^\S\r\n]*\r?\n(?:[^\S\r\n]*\r?\n)*)/)) {
      const count = pointLength(part), lead = pointLength(part) - pointLength(part.trimStart());
      const trail = pointLength(part) - pointLength(part.trimEnd());
      if (part.trim()) units.push({ kind: 'narration', speaker: 'narrator', ambiguous: /["“]([^"”]*[A-Za-z][^"”]*)["”]/.test(part),
        prose_span: { start: start + cursor + lead, end: start + cursor + count - trail } });
      cursor += count;
    }
  };
  let cursor = 0;
  for (const line of lines) { append(cursor, line.prose_span.start); cursor = line.prose_span.end; }
  append(cursor, chars.length);
  return units;
}

function sourceLayout(payload = {}) {
  const prose = typeof payload.prose === 'string' ? payload.prose : '';
  const length = pointLength(prose), candidates = [], blocked = [];
  let incomplete = payload.npc_lines != null && !Array.isArray(payload.npc_lines);
  const blockOccurrences = text => {
    if (typeof text !== 'string' || !text) return;
    for (let at = prose.indexOf(text); at >= 0; at = prose.indexOf(text, at + 1)) {
      const start = pointLength(prose.slice(0, at)); blocked.push({ start, end: start + pointLength(text) });
    }
  };
  for (const line of Array.isArray(payload.npc_lines) ? payload.npc_lines : []) {
    if (!line || !validSpan(line.prose_span, length) || typeof line.text !== 'string'
        || pointSlice(prose, line.prose_span.start, line.prose_span.end) !== line.text
        || typeof line.npc_ref !== 'string' || !line.npc_ref || ['narrator', 'npc:unknown'].includes(line.npc_ref)) {
      incomplete = true; blockOccurrences(line?.text); continue;
    }
    candidates.push(line);
  }
  const lines = candidates.filter(line => {
    const overlap = candidates.filter(other => other.prose_span.start < line.prose_span.end && other.prose_span.end > line.prose_span.start).length;
    if (overlap === 1) return true;
    blocked.push(line.prose_span); incomplete = true; return false;
  }).sort((left, right) => left.prose_span.start - right.prose_span.start);
  const narrations = narrativeUnits(prose, lines).filter(unit => {
    if (unit.ambiguous || blocked.some(span => span.start < unit.prose_span.end && span.end > unit.prose_span.start)) { incomplete = true; return false; }
    return true;
  });
  const units = [...narrations, ...lines.map(line => ({ kind: 'dialogue', speaker: line.npc_ref,
    text: line.text, prose_span: line.prose_span }))].sort((left, right) => left.prose_span.start - right.prose_span.start);
  return { units, incomplete };
}

export const sourceUnits = payload => sourceLayout(payload).units;

export function sourceEnglish(text) {
  const cleaned = stripAudioTags(text).trim();
  const quoted = /^["“]([^"”]*)["”]/.exec(cleaned);
  if (quoted) {
    const content = quoted[1].trim(), characters = Array.from(content), index = characters.findIndex(nonLatinLetter);
    // English and its Chinese translation may share one pair of quotes.
    return normalizedWords(index > 0 ? characters.slice(0, index).join('') : content);
  }
  const characters = Array.from(cleaned), index = characters.findIndex(nonLatinLetter);
  return normalizedWords((index < 0 ? cleaned : characters.slice(0, index).join('')).replace(/[\s*（(“”]+$/g, ''));
}

function englishAudio(text) {
  if (typeof text !== 'string' || !text.trim() || pointLength(text) > 20000 || Array.from(text).some(nonLatinLetter) || /[\x00-\x08\x0b\x0c\x0e-\x1f]/.test(text)) return false;
  let known = true;
  for (const match of text.matchAll(bracketPattern)) if (!tagSet.has(tagName(match[1]))) known = false;
  // Brackets are audio instructions in this track, not narration citations.
  const words = stripAudioTags(text);
  return known && !/[\[\]]/.test(words) && (/[A-Za-z]/.test(words) || [...text.matchAll(bracketPattern)].some(match => SOUND_TEXT[tagName(match[1])]));
}
export const isEnglishAudioText = text => englishAudio(text);

function soundMatches(text, source, speaker) {
  if (normalizedWords(text).replace(/[.,!?…—-]/g, '')) return false;
  if (/["“]([^"”]*[A-Za-z][^"”]*)["”]/.test(source)) return false;
  const prefix = sourceEnglish(source).replace(/[:：]\s*$/, '');
  if (prefix && prefix !== speaker) return false;
  const tags = [...text.matchAll(bracketPattern)].map(match => tagName(match[1]));
  const sounds = tags.map(tag => SOUND_TEXT[tag]).filter(Boolean);
  return sounds.length > 0 && sounds.every(sound => source.includes(sound));
}

export function speechTracks(payload = {}) {
  const speech = payload.speech, { units, incomplete } = sourceLayout(payload);
  const deferredNarration = speech?.coverage === 'dialogue';
  const expectedUnits = deferredNarration ? units.filter(unit => unit.kind === 'dialogue') : units;
  const empty = { status: 'unavailable', tracks: [], missing: !speech, rejected: 0, deferredNarration };
  if (!speech || speech.version !== 'speech/1' || speech.language !== 'en'
      || !['ready', 'partial', 'unavailable'].includes(speech.status) || !Array.isArray(speech.segments) || speech.segments.length > 256) return empty;
  if (speech.status === 'unavailable') return { ...empty, missing: false };
  const accepted = [], seen = new Set();
  let rejected = 0;
  for (const segment of speech.segments) {
    const unit = segment && units.find(candidate => candidate.kind === segment.kind && candidate.speaker === segment.speaker
      && candidate.prose_span.start === segment.prose_span?.start && candidate.prose_span.end === segment.prose_span?.end);
    const key = unit && `${unit.kind}:${unit.speaker}:${unit.prose_span.start}:${unit.prose_span.end}`;
    const spoken = unit?.kind === 'dialogue' ? sourceEnglish(unit.text) : '';
    if (!unit || unit.ambiguous || seen.has(key) || !englishAudio(segment.text)
        || (unit.kind === 'narration' && !/[A-Za-z]/.test(stripAudioTags(segment.text)))
        || (unit.kind === 'dialogue' && !(spoken && normalizedWords(segment.text) === spoken) && !soundMatches(segment.text, unit.text, unit.speaker))) {
      rejected += 1; continue;
    }
    seen.add(key); accepted.push({ ...segment, text: segment.text.trim() });
  }
  accepted.sort((left, right) => left.prose_span.start - right.prose_span.start);
  const groups = new Map();
  for (const segment of accepted) {
    const key = segment.kind === 'narration' ? 'narrator' : `dialogue:${segment.speaker}`;
    if (!groups.has(key)) groups.set(key, { key, kind: segment.kind, speaker: segment.speaker, pieces: [] });
    groups.get(key).pieces.push(segment.text);
  }
  const tracks = [...groups.values()].sort((left, right) => (left.kind === 'narration' ? -1 : 0) - (right.kind === 'narration' ? -1 : 0))
    .map(({ pieces, ...track }) => ({ ...track, text: pieces.join('\n\n'), count: pieces.length }));
  const status = !tracks.length ? 'unavailable' : speech.status === 'ready' && !incomplete && rejected === 0 && accepted.length === expectedUnits.length ? 'ready' : 'partial';
  return { status, tracks, missing: false, rejected, deferredNarration };
}
