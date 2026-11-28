// Source text is the payload. Titles, colours, folds and separators are presentation.
export const DISPLAY_SEPARATOR = '\n\n';
export const editorText = raw => raw.replace(/\r\n|\r/g, '\n');
export const sourceNewline = raw => raw.match(/\r\n|\r|\n/)?.[0] || '\n';

export function rawOffset(raw, position) {
  if (!Number.isInteger(position) || position < 0) throw new RangeError('Invalid source position');
  let offset = 0, logical = 0;
  while (logical < position && offset < raw.length) { offset += raw[offset] === '\r' && raw[offset + 1] === '\n' ? 2 : 1; logical++; }
  if (logical !== position) throw new RangeError('Position exceeds the source');
  return offset;
}

export function compileSources(sources) {
  let doc = '';
  const ranges = sources.map(source => {
    const from = doc.length, text = editorText(source.text);
    doc += text;
    const to = doc.length;
    doc += DISPLAY_SEPARATOR;
    return { ...source, from, to };
  });
  return { doc, ranges };
}

export function changeOwner(ranges, from, to) {
  return ranges.find(source => from >= source.from && to >= from && to <= source.to) || null;
}

export function projectChanges(ranges, changes) {
  const edits = new Map();
  for (const change of changes) {
    const source = changeOwner(ranges, change.from, change.to);
    if (!source) return { ok: false, reason: '一次修改请留在同一来源内，分隔位置用于查看。' };
    if (source.access !== 'editable' || source.kind === 'generated') return { ok: false, reason: '这段是只读内容，请选择标为可编辑的模板。' };
    const raw = change.raw === undefined ? change.insert.replace(/\n/g, sourceNewline(source.text)) : change.raw;
    if (editorText(raw) !== change.insert) return { ok: false, reason: '文本换行映射未确认，这次修改已保留原文。' };
    if (!edits.has(source.source_key)) edits.set(source.source_key, []);
    edits.get(source.source_key).push({ from: rawOffset(source.text, change.from - source.from), to: rawOffset(source.text, change.to - source.from), raw });
  }
  const sources = ranges.map(({ from, to, ...source }) => {
    let text = source.text;
    for (const edit of (edits.get(source.source_key) || []).sort((a, b) => b.from - a.from)) text = text.slice(0, edit.from) + edit.raw + text.slice(edit.to);
    return { ...source, text };
  });
  return { ok: true, sources, ...compileSources(sources) };
}

export function checkDocument(value) {
  if (!value || !value.document_id || !value.view_id || !value.document_revision || !Array.isArray(value.sources) || !Array.isArray(value.sections)) throw new Error('提示词文档信息不完整。');
  const seen = new Set(), sources = new Map();
  for (const source of value.sources) {
    if (!source.source_key || typeof source.text !== 'string' || source.revision == null && source.pending_create !== true || sources.has(source.source_key)
      || !['editable', 'readonly'].includes(source.access) || !['template', 'generated'].includes(source.kind)
      || source.kind === 'generated' && source.access !== 'readonly') throw new Error('来源、版本或读写权限未确认。');
    sources.set(source.source_key, { source_key: source.source_key, revision: source.revision, text: source.text, access: source.access, kind: source.kind,
      name: source.name || '', origin: source.origin || null, derived_from: source.derived_from || null,
      original_revision: source.original_revision ?? null, latest_revision: source.latest_revision ?? source.revision,
      provenance: source.provenance || {}, occurrences: Array.isArray(source.occurrences) ? source.occurrences : [],
      draft_occurrences: Array.isArray(source.draft_occurrences) ? source.draft_occurrences : [], pending_create: source.pending_create === true,
      technical_protocol: source.technical_protocol === true,
      applied_config_revision: source.applied_config_revision ?? null, saved_config_revision: source.saved_config_revision ?? null,
      coordinate_unit: source.coordinate_unit || null, message_index: source.message_index ?? null });
  }
  const ids = new Set();
  const sections = value.sections.map(section => {
    if (!section.id || ids.has(section.id) || !sources.has(section.source_key) || seen.has(section.source_key) || !section.title) throw new Error('文档来源顺序未确认。');
    ids.add(section.id); seen.add(section.source_key);
    return { id: section.id, source_key: section.source_key, title: section.title, tone: ['base', 'actor', 'style', 'generated'].includes(section.tone) ? section.tone : 'base' };
  });
  if (seen.size !== sources.size) throw new Error('有来源未列入当前视图。');
  const capabilities = value.capabilities || {};
  const mode = ['demo', 'connected'].includes(capabilities.mode) ? capabilities.mode : 'unavailable';
  return { document_id: value.document_id, view_id: value.view_id, document_revision: value.document_revision,
    applied_revision: value.applied_revision ?? null, applied_config_revision: value.applied_config_revision ?? null,
    applied_binding: value.applied_binding || null, scope: value.scope || null,
    sources: sections.map(section => sources.get(section.source_key)), sections,
    capabilities: { mode, save: mode !== 'unavailable' && capabilities.save === true, apply: mode !== 'unavailable' && capabilities.apply === true } };
}

export function requestDocument(snapshot) {
  const requestId = snapshot?.attempt_id || snapshot?.request_id;
  if (!requestId || !Array.isArray(snapshot.messages) || snapshot.messages.some(message => typeof message.content !== 'string' || typeof message.role !== 'string')) throw new Error('请求快照尚未提供完整内容。');
  const messages = snapshot.messages.map(message => Object.freeze({ role: message.role, content: message.content }));
  const occurrences = Array.isArray(snapshot.occurrences) ? snapshot.occurrences : [];
  return Object.freeze({ request_id: requestId, captured_at: snapshot.captured_at || snapshot.created_at || '',
    template_revision: snapshot.applied_binding?.config_revision ?? snapshot.template_revision ?? null,
    applied_binding: snapshot.applied_binding || null, guidance: snapshot.guidance || null, packages: snapshot.packages || [],
    source_versions: snapshot.sources || [], occurrences, coordinate_unit: snapshot.coordinate_unit || null,
    exact: snapshot.exact === true, scope: snapshot.scope || null, messages: Object.freeze(messages),
    sources: Object.freeze(messages.map((message, index) => Object.freeze({ source_key: `request:${requestId}:message:${index}`, revision: requestId,
      text: message.content, access: 'readonly', kind: 'generated', provenance: { attempt_id: requestId, message_index: index, role: message.role },
      occurrences: occurrences.filter(occurrence => occurrence.message_index === index), coordinate_unit: snapshot.coordinate_unit || null,
      message_index: index, applied_config_revision: snapshot.applied_binding?.config_revision ?? null }))),
    sections: Object.freeze(messages.map((message, index) => Object.freeze({ id: `message-${index}`, source_key: `request:${requestId}:message:${index}`, title: `${index + 1} · ${message.role}`, tone: 'generated' }))) });
}

export function occurrenceOffsets(text, occurrence, unit) {
  if (!Number.isInteger(occurrence?.start) || !Number.isInteger(occurrence?.end) || occurrence.start < 0 || occurrence.end < occurrence.start) return null;
  if (unit === 'unicode_codepoint') {
    const points = [...text];
    if (occurrence.end > points.length) return null;
    return { from: points.slice(0, occurrence.start).join('').length, to: points.slice(0, occurrence.end).join('').length };
  }
  if (unit === 'utf16' && occurrence.end <= text.length) return { from: occurrence.start, to: occurrence.end };
  return null;
}

export function estimateTokens(sources) {
  let units = 0;
  for (const source of sources) for (const point of source.text) units += /[\u2e80-\u9fff\uf900-\ufaff]/u.test(point) ? 1 : /\s/u.test(point) ? 0.2 : 0.28;
  return Math.ceil(units);
}
