import React, { useEffect, useMemo, useRef, useState } from 'react';
import { decodeReference, display, markedPrivate, reference, sourceLabel } from './model.js';
import { AUDIENCES, BOOK_POSITIONS, MODES } from './labels.js';

function parseJobTimestamp(value) {
  if (typeof value === 'number' && Number.isFinite(value)) return value;
  if (typeof value === 'string' && value.trim()) {
    const parsed = Date.parse(value);
    if (Number.isFinite(parsed)) return parsed;
  }
  return null;
}

export function RawDataFold({ data, label = '查看底层数据' }) {
  if (data == null) return null;
  return <details className="st-raw-fold"><summary>{label}</summary><pre>{display(data)}</pre></details>;
}

export function LiveStreamCard({ job, director = false, onCancel }) {
  const [mountTs] = useState(() => Date.now());
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    setNow(Date.now());
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, [job?.request_id]);
  if (!job) return null;
  const startedAt = parseJobTimestamp(job.started_at || job.created_at) ?? job.localStartedAt ?? mountTs;
  const elapsedSeconds = Math.max(0, Math.floor((now - startedAt) / 1000));
  const stream = job.live_stream || {};
  const charCount = Number(stream.char_count || 0) || 0;
  const thoughtChunks = Number(stream.thought_chunks || 0) || 0;
  const isThinking = Boolean(stream.thinking || thoughtChunks > 0);
  const previewText = typeof stream.preview_text === 'string' ? stream.preview_text : '';
  return <article className={`st-live-card${director ? ' is-director' : ''}`} role="status" aria-live="polite">
    <header className="st-live-head">
      <div className="st-live-meta">
        <strong>{director ? '正在与导演讨论…' : '正在续写…'}</strong>
        <span>已耗时 {elapsedSeconds} 秒 / 已生成 {charCount} 字</span>
      </div>
      {onCancel && <button type="button" className="button small danger" onClick={() => onCancel(job.request_id)}>停止生成</button>}
    </header>
    {previewText ? <div className="st-live-preview">{previewText}</div>
      : isThinking ? <p className="st-note">模型已连接，正在思考中…（已收到 {thoughtChunks} 段思考流）</p>
        : <p className="st-note">正在等待模型返回首个片段…</p>}
  </article>;
}

export function FailedJobBar({ job, pending = false, onRetry, onAcceptPartial, onDismiss }) {
  if (!job) return null;
  const hasPartial = Boolean(job.has_partial || job.partial || (job.partial_char_count || 0) > 0);
  const title = job.status === 'interrupted' || job.status === 'cancelled' ? '生成已停止' : '本次生成未完成';
  return <div className="st-failed-bar" role="alert">
    <div className="st-failed-copy">
      <strong>{title}</strong>
      <p>{job.errorMessage || job.error?.detail || '请求没有正常完成。'}</p>
      {job.hint && <small>{job.hint}</small>}
    </div>
    <div className="st-actions">
      {!hasPartial && onRetry && <button type="button" className="button small primary" disabled={pending} onClick={() => onRetry(job.request_id)}>重试</button>}
      {hasPartial && onAcceptPartial && <button type="button" className="button small primary" disabled={pending} onClick={() => onAcceptPartial(job.request_id)}>保留已生成的正文</button>}
      {onDismiss && <button type="button" className="text-button" disabled={pending} onClick={onDismiss}>关闭</button>}
    </div>
  </div>;
}

const ST_WRAPPER_SHELL_TAG = /<\/?(?:Gal|game_start|game_end|game_content|chat_content|main_text|content|output|response)\b[^>]*>/gi;

function maskCodeAndHtmlRegions(source) {
  const saved = [];
  const put = chunk => {
    saved.push(chunk);
    return `\u0000STBLK${saved.length - 1}\u0000`;
  };
  let masked = String(source || '');
  masked = masked.replace(/<!--\s*code\s*-->[\s\S]*?(?:<!--\s*\/code\s*-->|$)/gi, put);
  masked = masked.replace(/(?:^|\n)[ \t]*(?:`{3,}|~{3,})[^\n]*\n[\s\S]*?(?:\n[ \t]*(?:`{3,}|~{3,})[ \t]*(?=\n|$)|$)/g, match => {
    return match.startsWith('\n') ? '\n' + put(match.slice(1)) : put(match);
  });
  masked = masked.replace(/<!doctype\s+html\b[\s\S]*?<\/html\s*>/gi, put);
  return {
    masked,
    restore: text => text.replace(/\u0000STBLK(\d+)\u0000/g, (_, idx) => saved[Number(idx)] ?? ''),
  };
}

function cleanNativeFragment(rawFragment, folds) {
  const withoutMemory = String(rawFragment || '').replace(/<tidal_memory\b[^>]*>[\s\S]*?<\/tidal_memory>/gi, '');
  const { masked, restore } = maskCodeAndHtmlRegions(withoutMemory);
  let cleaned = masked;

  cleaned = cleaned.replace(/<tableEdit\b[^>]*>([\s\S]*?)<\/tableEdit>/gi, (_, inner) => {
    const withoutEmptyComments = String(inner || '').replace(/<!--\s*-->/g, '').trim();
    if (!withoutEmptyComments) return '';
    const unwrapped = withoutEmptyComments.replace(/^<!--\s*([\s\S]*?)\s*-->$/, '$1').trim();
    if (unwrapped) folds.push({ label: '状态表记录', text: unwrapped });
    return '';
  });

  cleaned = cleaned.replace(/<(?:thinking|think|cot)\b[^>]*>([\s\S]*?)<\/(?:thinking|think|cot)>/gi, (_, inner) => {
    const trimmed = String(inner || '').trim();
    if (trimmed) folds.push({ label: '思考过程', text: trimmed });
    return '';
  });

  cleaned = cleaned
    .replace(ST_WRAPPER_SHELL_TAG, '')
    .replace(/<!--\s*-->/g, '')
    .replace(/[ \t]+\n/g, '\n')
    .replace(/\n{3,}/g, '\n\n');

  const restored = restore(cleaned);
  return restored !== withoutMemory ? restored.trim() : restored;
}

export function splitNativeText(value) {
  const original = typeof value === 'string' ? value : display(value);
  const memories = [...original.matchAll(/<tidal_memory\b[^>]*>([\s\S]*?)<\/tidal_memory>/gi)].map(match => match[1]);
  const folds = [];
  const { masked, restore } = maskCodeAndHtmlRegions(original);
  const proseMatches = [...masked.matchAll(/<prose\b[^>]*>([\s\S]*?)<\/prose>/gi)];

  if (proseMatches.length > 0) {
    const addons = [];
    const proseParts = [];
    const blocks = [];
    let cursor = 0;
    proseMatches.forEach((match, index) => {
      const gap = restore(masked.slice(cursor, match.index));
      const cleanedGap = cleanNativeFragment(gap, folds).trim();
      if (cleanedGap) {
        const position = index === 0 ? 'before' : 'after';
        addons.push({ position, text: cleanedGap });
        blocks.push({ type: 'addon', position, text: cleanedGap });
      }
      const innerRaw = restore(match[1]);
      const cleanedInner = cleanNativeFragment(innerRaw, folds);
      if (cleanedInner) {
        proseParts.push(cleanedInner);
        blocks.push({ type: 'prose', text: cleanedInner });
      }
      cursor = match.index + match[0].length;
    });
    const tail = restore(masked.slice(cursor));
    const cleanedTail = cleanNativeFragment(tail, folds).trim();
    if (cleanedTail) {
      addons.push({ position: 'after', text: cleanedTail });
      blocks.push({ type: 'addon', position: 'after', text: cleanedTail });
    }
    const prose = proseParts.length === 1 ? proseParts[0] : proseParts.map(part => part.trim()).filter(Boolean).join('\n\n');
    return { original, prose, memories, folds, addons, blocks };
  }

  const prose = cleanNativeFragment(original, folds);
  return { original, prose, memories, folds, addons: [], blocks: null };
}

const READY = ['ready', 'failed', 'cancelled'];
const SPEECH_LIMIT = 700;

/** ElevenLabs 单次有长度上限，按句读切开再顺序播放；方括号里的语气指令不参与切句。 */
function splitSpeech(text) {
  const source = String(text || ''), tags = [];
  const masked = source.replace(/\[[^\[\]\n]*\]/g, match => {
    tags.push(match);
    return `\u0001${tags.length - 1}\u0001`;
  });
  const restore = value => value.replace(/\u0001(\d+)\u0001/g, (_, index) => tags[Number(index)] || '');
  const parts = []; let buf = '';
  for (const piece of masked.split(/(?<=[。！？!?…；;.])\s*/)) {
    buf += piece;
    while (buf.length > SPEECH_LIMIT) { parts.push(buf.slice(0, SPEECH_LIMIT)); buf = buf.slice(SPEECH_LIMIT); }
  }
  if (buf.trim()) parts.push(buf);
  const cleaned = parts.map(part => restore(part.trim())).filter(Boolean);
  return cleaned.length ? cleaned : [source.trim()];
}

/** 一段一个喇叭：朗读单位是段落（与 DND 的语音单元一致）。 */
const DIALOGUE_TAG_BEFORE = /(?:said|asked|replied|answered|whispered|murmured|called|snapped|growled|laughed|sighed|added|continued|began|muttered|shouted|yelled|offered|admitted|explained|told|spoke|breathed|说|问|答|道|喊|叫|低语|嘟囔|喃喃|笑道|骂道|补充|解释|开口|回应|回答)\s*[,，:：]?\s*$/i;
const DIALOGUE_TAG_AFTER = /^\s*[,，]?\s*(?:(?:he|she|they|it|I|you|[A-Z][a-z]+)\s*)?(?:said|asked|replied|answered|whispered|murmured|called|snapped|growled|laughed|sighed|added|continued|began|muttered|shouted|yelled|offered|admitted|explained|told|spoke|breathed)\b/i;
const DIALOGUE_TAG_AFTER_ZH = /^\s*[,，]?\s*(?:他|她|它|我|你)?\s*(?:说|问|答|道|喊|叫|低语|嘟囔|喃喃|笑道|骂道|补充|解释|开口|回应|回答)/;

/** A quoted word or phrase is not automatically dialogue. */
function looksLikeDialogue(text, match) {
  const inner = match[0].replace(/^["“]|["”]$/g, '').trim();
  if (!inner) return false;
  // Real speech normally carries sentence punctuation; a mentioned term does not.
  if (/[.!?…。！？—]/.test(inner)) return true;
  const before = text.slice(Math.max(0, match.index - 100), match.index);
  const after = text.slice(match.index + match[0].length, match.index + match[0].length + 100);
  if (DIALOGUE_TAG_BEFORE.test(before) || DIALOGUE_TAG_AFTER.test(after) || DIALOGUE_TAG_AFTER_ZH.test(after)) return true;
  if (/[:：]\s*$/.test(before)) return true;
  // A long quoted stretch with spaces reads like speech; a short term does not.
  return inner.length >= 24 && /\s/.test(inner);
}

/**
 * 朗读单元：引号外是旁白，引号里是说话人的台词。
 * 模型交了朗读稿的句子用模型标的说话人（Leon / Ada…）和英文稿；
 * 没交的部分照原文读，说话人退回这条消息的作者。
 */
function normalizeSpeechMatch(value) {
  return String(value || '')
    .replace(/^["“”「」『』']+/, '')
    .replace(/["“”「」『』']+$/, '')
    .replace(/[“”]/g, '"')
    .replace(/[‘’]/g, "'")
    .replace(/\s+/g, ' ')
    .trim();
}

export function speakerUnits(text, author, scripts) {
  const supplied = (scripts || []).filter(seg => seg && seg.source && seg.text);
  const pending = [...supplied];
  const take = quote => {
    const rawQuote = String(quote || '');
    const normQuote = normalizeSpeechMatch(rawQuote);
    const at = pending.findIndex(seg => {
      if (rawQuote.includes(seg.source)) return true;
      const normSource = normalizeSpeechMatch(seg.source);
      if (!normQuote || !normSource) return false;
      return normQuote === normSource || (normSource.length >= 6 && normQuote.includes(normSource));
    });
    return at < 0 ? null : pending.splice(at, 1)[0];
  };
  const units = [];
  let buffer = '', last = 0;
  const flush = () => {
    if (buffer.trim()) units.push({ kind: 'st_text', text: buffer, speaker: 'narrator' });
    buffer = '';
  };
  const pattern = /("[^"]*"|“[^”]*”|「[^」]*」|『[^』]*』)/g;
  let match;
  while ((match = pattern.exec(text))) {
    const script = take(match[0]);
    if (script || (!supplied.length && looksLikeDialogue(text, match))) {
      buffer += text.slice(last, match.index);
      flush();
      units.push(script
        ? { kind: 'st_say', text: script.text, speaker: script.speaker || author || 'narrator' }
        : { kind: 'st_text', text: match[0], speaker: author || 'narrator' });
    } else {
      // Inline mentions such as the "should" and "should not" of a choice
      // stay in the surrounding narration instead of becoming a tiny voice.
      buffer += text.slice(last, match.index) + match[0];
    }
    last = match.index + match[0].length;
  }
  buffer += text.slice(last);
  flush();
  // 只有整段原文不带引号、且精确对应模型稿中的某一句时，才改念那一句；
  // 纯旁白段落必须保留旁白本身，绝不能替换成整条消息的全部对话稿。
  if (units.length === 1 && units[0].kind === 'st_text' && units[0].speaker === 'narrator' && supplied.length) {
    const normParagraph = normalizeSpeechMatch(text);
    const exact = normParagraph
      ? supplied.find(seg => normalizeSpeechMatch(seg.source) === normParagraph)
      : null;
    if (exact) {
      return [{ kind: 'st_say', text: exact.text, speaker: exact.speaker || author || 'narrator' }];
    }
  }
  return units.filter(unit => String(unit.text || '').trim());
}

export function ReadAloud({ text, speaker, scripts, request, requestAudio }) {
  const [phase, setPhase] = useState('idle'), [hint, setHint] = useState(''), [progress, setProgress] = useState('');
  const audio = useRef(null), urls = useRef(new Set()), jobs = useRef(new Set()), run = useRef(0);
  const releaseUrl = url => { if (urls.current.delete(url)) URL.revokeObjectURL(url); };
  const cancelJobs = () => {
    for (const id of jobs.current) void request(`/speech/jobs/${encodeURIComponent(id)}/cancel`, {}).catch(() => {});
    jobs.current.clear();
  };
  const stop = () => {
    run.current += 1;
    if (audio.current) { audio.current.onended = null; audio.current.onerror = null; audio.current.pause(); audio.current = null; }
    cancelJobs();
    for (const url of urls.current) URL.revokeObjectURL(url);
    urls.current.clear();
    setPhase('idle'); setProgress('');
  };
  useEffect(() => stop, []);
  if (!request || !requestAudio || !String(text || '').trim()) return null;
  const prepare = async (segment, token) => {
    const requestId = `stread-${Date.now()}-${segment.index}-${Math.random().toString(36).slice(2, 8)}`;
    const started = await request('/speech/jobs', { request_id: requestId, kind: segment.kind || 'st_text', text: segment.text, speaker: segment.speaker || speaker || 'narrator' });
    if (run.current !== token) return null;
    if (started?.ok === false) throw new Error(started.error?.detail || '朗读没有开始。');
    let job = started?.job;
    if (!job?.job_id) throw new Error('朗读没有开始。');
    jobs.current.add(job.job_id);
    for (let step = 0; step < 120 && !READY.includes(job.status); step += 1) {
      if (run.current !== token) { cancelJobs(); return null; }
      await new Promise(resolve => setTimeout(resolve, 400));
      const next = await request(`/speech/jobs/${encodeURIComponent(job.job_id)}`);
      if (run.current !== token) { cancelJobs(); return null; }
      if (next?.ok === false) throw new Error(next.error?.detail || '朗读失败。');
      job = next?.job || job;
    }
    jobs.current.delete(job.job_id);
    if (job.status !== 'ready') throw new Error(job.error?.detail || (job.status === 'failed' ? '朗读失败。' : '朗读超时。'));
    if (run.current !== token) return null;
    const { blob } = await requestAudio(`/speech/audio/${encodeURIComponent(job.audio_id)}`);
    if (run.current !== token) return null;
    const url = URL.createObjectURL(blob);
    urls.current.add(url);
    return { url };
  };
  const play = async (url, index, total, token) => {
    const current = new Audio(url);
    audio.current = current;
    setPhase('playing'); setProgress(total > 1 ? `第 ${index + 1}/${total} 段` : '');
    await new Promise(resolve => {
      current.onended = resolve;
      current.onerror = resolve;
      current.play().catch(resolve);
    });
    if (audio.current === current) audio.current = null;
    releaseUrl(url);
    return run.current === token;
  };
  const toggle = async () => {
    if (phase === 'working' || phase === 'playing') { stop(); return; }
    const token = ++run.current;
    setPhase('working'); setHint(''); setProgress('');
    try {
      const units = speakerUnits(text, speaker, scripts);
      const segments = [];
      for (const unit of units) {
        for (const chunk of splitSpeech(unit.text)) {
          segments.push({ text: chunk, kind: unit.kind, speaker: unit.speaker, index: segments.length });
        }
      }
      if (!segments.length) throw new Error('这段没有可朗读的文字。');
      // Keep two segments synthesizing ahead while the current one plays. The
      // speech worker is serial, so this is what removes the pause at each
      // quotation boundary: the next line is already waiting when this ends.
      const tasks = new Map();
      const start = index => {
        if (index >= segments.length) return null;
        if (!tasks.has(index)) tasks.set(index, prepare(segments[index], token)
          .then(value => ({ value }), error => ({ error })));
        return tasks.get(index);
      };
      const prefetch = 2;
      for (let index = 0; index < Math.min(segments.length, prefetch + 1); index += 1) start(index);
      for (let index = 0; index < segments.length; index += 1) {
        const prepared = await start(index);
        if (run.current !== token) return;
        if (prepared?.error) throw prepared.error;
        if (!prepared?.value) return;
        const keep = await play(prepared.value.url, index, segments.length, token);
        if (!keep) return;
        start(index + prefetch + 1);
      }
      if (run.current === token) { setPhase('idle'); setProgress(''); }
    } catch (error) {
      if (run.current !== token) return;
      if (audio.current) { audio.current.pause(); audio.current = null; }
      cancelJobs();
      for (const url of urls.current) URL.revokeObjectURL(url);
      urls.current.clear();
      setPhase('error');
      setHint(error.message || '朗读失败。');
    }
  };
  return <span className="st-read-aloud">
    <button type="button" className="st-speak" onClick={toggle}
      aria-label={phase === 'playing' || phase === 'working' ? '停止朗读这一段' : '朗读这一段'}
      title={phase === 'error' && hint ? hint : '朗读这一段'}>
      {phase === 'working' ? '◌' : phase === 'playing' ? '■' : '🔊'}</button>
    {phase === 'error' && hint && <small>{hint}</small>}
    {phase === 'playing' && progress && <small>{progress}</small>}
  </span>;
}

const INLINE = /(\*\*[^*\n]+\*\*|\*[^*\n]+\*|`[^`\n]+`|"[^"\n]+"|“[^”\n]+”)/g;

function inlineNodes(text, prefix) {
  const nodes = []; let last = 0; let match; let index = 0;
  INLINE.lastIndex = 0;
  while ((match = INLINE.exec(text))) {
    if (match.index > last) nodes.push(text.slice(last, match.index));
    const token = match[0], key = `${prefix}-${index++}`;
    if (token.startsWith('**')) nodes.push(<strong key={key}>{token.slice(2, -2)}</strong>);
    else if (token.startsWith('`')) nodes.push(<code key={key} className="st-inline-code">{token.slice(1, -1)}</code>);
    else if (token.startsWith('"') || token.startsWith('“')) nodes.push(<span className="st-quote" key={key}>{token}</span>);
    else nodes.push(<em key={key}>{token.slice(1, -1)}</em>);
    last = match.index + token.length;
  }
  if (last < text.length) nodes.push(text.slice(last));
  return nodes;
}

function paragraphs(text, prefix) {
  return text.split('\n').flatMap((line, index) => index === 0 ? [line] : [<br key={`${prefix}-br${index}`} />, line]);
}

async function writeClipboardText(text) {
  const value = String(text ?? '');
  try {
    const hostWrite = globalThis.window?.host?.clipboard?.writeText;
    if (typeof hostWrite === 'function') {
      const res = await hostWrite(value);
      if (!res || res.ok !== false) return true;
    }
  } catch { /* 回退浏览器剪贴板 */ }
  try {
    if (globalThis.navigator?.clipboard?.writeText) {
      await globalThis.navigator.clipboard.writeText(value);
      return true;
    }
  } catch { /* 复制失败不改变内容 */ }
  return false;
}

function CodeBlock({ text, label = '代码块' }) {
  const [copied, setCopied] = useState(false);
  const copy = async () => { if (await writeClipboardText(text)) { setCopied(true); setTimeout(() => setCopied(false), 1500); } };
  return <details className="st-code"><summary>{label}</summary>
    <div className="st-code-tools"><button type="button" className="text-button" onClick={copy}>{copied ? '已复制' : '复制'}</button></div>
    <pre>{text}</pre></details>;
}

// <!--code--> 里的简单排版片段：只留排版标签和白名单行内样式；含 <style>/<script>/表单或完整 HTML 文档则走隔离沙盒。
const HTML_TAGS = new Set(['div', 'span', 'p', 'br', 'hr', 'b', 'strong', 'i', 'em', 'u', 's', 'strike', 'del', 'ins',
  'small', 'sub', 'sup', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'blockquote', 'ul', 'ol', 'li', 'dl', 'dt', 'dd',
  'table', 'thead', 'tbody', 'tfoot', 'tr', 'td', 'th', 'caption', 'details', 'summary', 'code', 'pre',
  'figure', 'figcaption', 'section', 'article', 'header', 'footer', 'aside', 'mark', 'abbr', 'time', 'ruby', 'rt', 'rp', 'wbr']);
const HTML_DROP = new Set(['script', 'style', 'iframe', 'object', 'embed', 'link', 'meta', 'base', 'form', 'input',
  'button', 'textarea', 'select', 'option', 'template', 'noscript', 'svg', 'math', 'video', 'audio', 'source', 'track',
  'canvas', 'portal']);
const HTML_ATTRS = new Set(['class', 'style', 'title', 'colspan', 'rowspan', 'start', 'dir', 'lang']);
const HTML_STYLE_PROPS = new Set(['color', 'background', 'background-color', 'border', 'border-top', 'border-right',
  'border-bottom', 'border-left', 'border-width', 'border-style', 'border-color', 'border-radius',
  'border-top-left-radius', 'border-top-right-radius', 'border-bottom-left-radius', 'border-bottom-right-radius',
  'border-collapse', 'padding', 'padding-top', 'padding-right', 'padding-bottom', 'padding-left', 'margin',
  'margin-top', 'margin-right', 'margin-bottom', 'margin-left', 'font', 'font-family', 'font-size', 'font-weight',
  'font-style', 'font-variant', 'line-height', 'letter-spacing', 'word-spacing', 'text-align', 'text-transform',
  'text-decoration', 'text-indent', 'text-shadow', 'white-space', 'vertical-align', 'max-width', 'min-width', 'width',
  'height', 'max-height', 'min-height', 'display', 'gap', 'row-gap', 'column-gap', 'flex', 'flex-direction',
  'flex-wrap', 'flex-grow', 'flex-shrink', 'flex-basis', 'align-items', 'align-self', 'justify-content', 'box-shadow',
  'opacity', 'list-style', 'list-style-type', 'overflow', 'overflow-wrap', 'word-break']);
const HTML_LIKE = /<\/?(?:div|span|p|br|b|strong|i|em|u|s|hr|h[1-6]|blockquote|ul|ol|li|dl|dt|dd|table|thead|tbody|tfoot|tr|td|th|caption|details|summary|small|sub|sup|code|pre|figure|figcaption|section|article|header|footer|aside|mark|abbr|time)\b[^>]*>/i;
const SANDBOX_HTML_NEEDS = /(?:<!doctype\s+html\b|<html\b|<head\b|<body\b|<style\b|<script\b|<button\b|<input\b|<select\b|<textarea\b|<form\b|<svg\b|<canvas\b|\bon[a-z]+\s*=)/i;
const MAX_BRIDGE_TEXT = 32768;

export function needsSandboxHtml(source) {
  return SANDBOX_HTML_NEEDS.test(String(source || ''));
}

export function parseSlashComposerPayload(command) {
  const raw = String(command ?? '').trim();
  if (!raw) return null;
  if (!raw.startsWith('/')) return { kind: 'fill_composer', text: raw.slice(0, MAX_BRIDGE_TEXT) };
  const strippedPipe = raw.replace(/\s*\|\|?\s*\/(?:trigger|run|pass|flush\w*)\b[\s\S]*$/i, '').trim();
  const echoMatch = strippedPipe.match(/^\/echo(?:\s+[a-z0-9_-]+=(?:"[^"]*"|'[^']*'|[^\s|]+))*\s+([\s\S]+)$/i);
  if (echoMatch) return { kind: 'toast', text: echoMatch[1].trim().slice(0, 400) };
  const sendMatch = strippedPipe.match(/^\/(?:send|sendas|setinput|input)(?:\s+[a-z0-9_-]+=(?:"[^"]*"|'[^']*'|[^\s|]+))*\s*(?:\|\s*)?([\s\S]+)$/i);
  if (sendMatch && sendMatch[1].trim()) {
    return { kind: 'fill_composer', text: sendMatch[1].trim().slice(0, MAX_BRIDGE_TEXT) };
  }
  return null;
}

function escapeMacroValue(value) {
  return String(value ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

function safeJsonForHtmlScript(value) {
  return JSON.stringify(String(value ?? ''))
    .replace(/</g, '\\u003c')
    .replace(/>/g, '\\u003e')
    .replace(/&/g, '\\u0026')
    .replace(/\u2028/g, '\\u2028')
    .replace(/\u2029/g, '\\u2029');
}

function hashSandboxText(value) {
  const str = String(value ?? '');
  let h = 2166136261;
  for (let i = 0; i < str.length; i++) {
    h ^= str.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return (h >>> 0).toString(36);
}

function buildSandboxBridgeHead(instanceId, cardContext) {
  const safeId = safeJsonForHtmlScript(instanceId);
  const userName = safeJsonForHtmlScript(cardContext?.userName || '');
  const charName = safeJsonForHtmlScript(cardContext?.charName || '');
  return `<style data-st-sandbox-base>
html,body{margin:0;font-family:system-ui,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif;}
code,pre{font-family:"Cascadia Mono",Consolas,ui-monospace,monospace;}
[data-st-toast]{position:fixed;right:12px;bottom:12px;max-width:min(360px,calc(100vw - 24px));padding:7px 12px;border-radius:6px;background:rgba(20,22,20,.92);color:#f4ead5;border:1px solid rgba(245,166,35,.45);font-size:12px;line-height:1.45;z-index:2147483647;pointer-events:none;box-shadow:0 4px 14px rgba(0,0,0,.35);}
</style><script data-st-sandbox-bridge>
(function(){
  var CARD_ID = ${safeId};
  var USER_NAME = ${userName};
  var CHAR_NAME = ${charName};
  var lastGestureAt = 0;
  function markGesture(ev){
    if (!ev || ev.isTrusted === true) lastGestureAt = Date.now();
  }
  ['pointerdown','mousedown','touchend','keydown','click'].forEach(function(evt){
    document.addEventListener(evt, markGesture, true);
  });
  function hasUserGesture(){
    if (navigator.userActivation && navigator.userActivation.isActive) return true;
    return (Date.now() - lastGestureAt) <= 3000;
  }
  function post(payload){
    if (!window.parent || window.parent === window) return;
    try { window.parent.postMessage(Object.assign({ id: CARD_ID }, payload), '*'); } catch (_e) {}
  }
  var toastTimer = 0;
  function showToast(msg){
    var text = String(msg == null ? '' : msg).trim();
    if (!text) return;
    try {
      var el = document.querySelector('[data-st-toast]');
      if (!el && document.body) {
        el = document.createElement('div');
        el.setAttribute('data-st-toast', '1');
        document.body.appendChild(el);
      }
      if (el) {
        el.textContent = text.slice(0, 240);
        el.style.display = 'block';
        clearTimeout(toastTimer);
        toastTimer = setTimeout(function(){ if (el) el.style.display = 'none'; }, 2400);
      }
    } catch (_e) {}
  }
  function subMacros(input){
    var out = String(input == null ? '' : input);
    if (USER_NAME) out = out.replace(/\\{\\{user\\}\\}/gi, USER_NAME);
    if (CHAR_NAME) out = out.replace(/\\{\\{char\\}\\}/gi, CHAR_NAME);
    return out;
  }
  function runSlash(cmd){
    var raw = subMacros(cmd).trim();
    if (!raw) return Promise.resolve('');
    var unpiped = raw.replace(/\\s*\\|\\|?\\s*\\/(?:trigger|run|pass|flush\\w*)\\b[\\s\\S]*$/i, '').trim();
    var echoM = unpiped.match(/^\\/echo(?:\\s+[a-z0-9_-]+=(?:"[^"]*"|'[^']*'|[^\\s|]+))*\\s+([\\s\\S]+)$/i);
    if (echoM) { showToast(echoM[1]); return Promise.resolve(echoM[1]); }
    var sendM = unpiped.match(/^\\/(?:send|sendas|setinput|input)(?:\\s+[a-z0-9_-]+=(?:"[^"]*"|'[^']*'|[^\\s|]+))*\\s*(?:\\|\\s*)?([\\s\\S]+)$/i);
    var body = sendM ? sendM[1].trim() : (!raw.startsWith('/') ? raw : '');
    if (body) {
      if (!hasUserGesture()) return Promise.resolve('');
      post({ type: 'st-sandbox-action', action: 'fill_composer', text: body.slice(0, 32768) });
      showToast('已填入下方「继续写」草稿');
    }
    return Promise.resolve('');
  }
  window.triggerSlash = runSlash;
  window.triggerSlashWithResult = runSlash;
  window.substituteMacros = subMacros;
  window.substitudeMacros = subMacros;
  window.stSendToChat = function(text){ return runSlash('/send ' + String(text == null ? '' : text)); };
  window.TavernHelper = Object.assign({}, window.TavernHelper, {
    triggerSlash: runSlash,
    triggerSlashWithResult: runSlash,
    substitudeMacros: subMacros,
    substituteMacros: subMacros,
    createChatMessages: function(list){
      var first = Array.isArray(list) && list[0] ? (list[0].message || list[0].mes || list[0].text || '') : '';
      if (first) return runSlash('/send ' + first);
      return Promise.resolve();
    }
  });
  window.SillyTavern = Object.assign({}, window.SillyTavern, {
    getContext: function(){
      return {
        name1: USER_NAME || 'User',
        name2: CHAR_NAME || 'Character',
        substituteParams: subMacros,
        executeSlashCommandsWithOptions: function(cmd){ return runSlash(cmd); }
      };
    }
  });
  window.toastr = { info: showToast, success: showToast, warning: showToast, error: showToast };
  window.alert = function(msg){ showToast(msg); };
  function forwardCopy(text){
    var val = String(text == null ? '' : text);
    if (!val.trim() || !hasUserGesture()) return false;
    post({ type: 'st-sandbox-action', action: 'clipboard', text: val.slice(0, 32768) });
    showToast('已在卡片下方生成可填入/复制内容');
    return true;
  }
  try {
    var clipObj = {
      writeText: function(text){ forwardCopy(text); return Promise.resolve(); },
      readText: function(){ return Promise.resolve(''); }
    };
    if (navigator.clipboard && typeof navigator.clipboard.writeText === 'function') {
      try { navigator.clipboard.writeText = clipObj.writeText; }
      catch (_e) { Object.defineProperty(navigator, 'clipboard', { configurable: true, get: function(){ return clipObj; } }); }
    } else {
      Object.defineProperty(navigator, 'clipboard', { configurable: true, get: function(){ return clipObj; } });
    }
  } catch (_e) {}
  try {
    var origExec = document.execCommand ? document.execCommand.bind(document) : null;
    document.execCommand = function(command, showUI, value){
      if (String(command || '').toLowerCase() === 'copy') {
        var selected = '';
        var active = document.activeElement;
        if (active && (active.tagName === 'TEXTAREA' || active.tagName === 'INPUT') && typeof active.value === 'string') {
          var s = active.selectionStart, e = active.selectionEnd;
          selected = (typeof s === 'number' && typeof e === 'number' && e > s) ? active.value.slice(s, e) : active.value;
        }
        if (!selected && window.getSelection) selected = String(window.getSelection() || '');
        if (forwardCopy(selected)) return true;
      }
      return origExec ? origExec(command, showUI, value) : false;
    };
  } catch (_e) {}
  var lastHeight = 0, rafId = 0;
  function measure(){
    rafId = 0;
    var body = document.body, docEl = document.documentElement;
    if (!body || !docEl) return;
    var bs = window.getComputedStyle(body);
    var mt = parseFloat(bs.marginTop) || 0, mb = parseFloat(bs.marginBottom) || 0, pb = parseFloat(bs.paddingBottom) || 0;
    var bodyRect = body.getBoundingClientRect();
    var h = Math.ceil(Math.max(bodyRect.height + mt + mb, body.offsetHeight + mt + mb, body.scrollHeight + mt + mb));
    var kids = body.children;
    for (var i = 0; i < kids.length; i++) {
      var el = kids[i];
      var tag = el.tagName;
      if (tag === 'SCRIPT' || tag === 'STYLE' || tag === 'LINK' || tag === 'META' || el.hasAttribute('data-st-toast')) continue;
      var st = window.getComputedStyle(el);
      if (st.display === 'none' || st.visibility === 'hidden') continue;
      var r = el.getBoundingClientRect();
      var bottom = Math.ceil(r.bottom - bodyRect.top + pb + mt + mb);
      if (bottom > h) h = bottom;
    }
    if (!isFinite(h) || h < 56) h = 120;
    h = Math.min(4000, Math.max(56, h));
    if (Math.abs(h - lastHeight) >= 2) {
      lastHeight = h;
      post({ type: 'st-sandbox-height', height: h });
    }
  }
  function schedule(){
    if (!rafId) rafId = requestAnimationFrame(measure);
  }
  function bootObservers(){
    schedule();
    setTimeout(schedule, 80);
    setTimeout(schedule, 300);
    if (typeof ResizeObserver === 'function' && document.body) {
      var ro = new ResizeObserver(schedule);
      ro.observe(document.body);
    }
    if (typeof MutationObserver === 'function' && document.documentElement) {
      var mo = new MutationObserver(schedule);
      mo.observe(document.documentElement, { childList: true, subtree: true, attributes: true, characterData: true });
    }
    window.addEventListener('resize', schedule);
    document.addEventListener('click', function(){ schedule(); setTimeout(schedule, 120); }, true);
    document.addEventListener('input', schedule, true);
    document.addEventListener('toggle', schedule, true);
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', bootObservers);
  else bootObservers();
  window.addEventListener('load', schedule);
})();
\x3c/script>`;
}

export function prepareSandboxHtml(source, instanceId, cardContext = null) {
  let cleaned = String(source ?? '');
  if (cardContext?.userName) {
    const safeUser = escapeMacroValue(cardContext.userName);
    cleaned = cleaned.replace(/\{\{user\}\}/gi, () => safeUser);
  }
  if (cardContext?.charName) {
    const safeChar = escapeMacroValue(cardContext.charName);
    cleaned = cleaned.replace(/\{\{char\}\}/gi, () => safeChar);
  }
  cleaned = cleaned
    .replace(/<meta\b[^>]*\bhttp-equiv\s*=\s*['"]?refresh\b[^>]*>/gi, '')
    .replace(/<style(\b[^>]*)>([\s\S]*?)<\/style>/gi, (_m, attrs, css) => {
      const strippedCss = String(css).replace(/@import\s+(?:url\(\s*)?['"]?(?:https?:)?\/\/[^'")\s;]+['"]?\s*\)?[^;]*;?/gi, '/* external @import stripped */');
      return `<style${attrs}>${strippedCss}</style>`;
    })
    .replace(/<link\b[^>]*\bhref\s*=\s*['"](?:https?:)?\/\/[^'"]*['"][^>]*>/gi, '');

  const headInject = buildSandboxBridgeHead(instanceId, cardContext);
  const tailStyle = '<style data-st-sandbox-tail>html,body{height:auto !important;min-height:0 !important;overflow-y:visible !important;}</style>';

  if (/<head(?:\s[^>]*)?>/i.test(cleaned)) {
    let out = cleaned.replace(/<head(?:\s[^>]*)?>/i, match => match + headInject);
    if (/<\/head\s*>/i.test(out)) out = out.replace(/<\/head\s*>/i, match => tailStyle + match);
    else out += tailStyle;
    return out;
  }
  if (/<html(?:\s[^>]*)?>/i.test(cleaned)) {
    return cleaned.replace(/<html(?:\s[^>]*)?>/i, match => `${match}<head><meta charset="utf-8">${headInject}${tailStyle}</head>`);
  }
  return `<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1.0">${headInject}${tailStyle}</head><body>${cleaned}</body></html>`;
}

function makeSandboxInstanceSeed() {
  return 'stcard-' + Math.random().toString(36).slice(2, 10) + '-' + Date.now().toString(36);
}

function HtmlSandboxCard({ text, cardContext, onComposerFill }) {
  const seedRef = useRef('');
  if (!seedRef.current) seedRef.current = makeSandboxInstanceSeed();
  const [reloadSeq, setReloadSeq] = useState(0);
  const [height, setHeight] = useState(220);
  const [copied, setCopied] = useState(false);
  const [snippetCopied, setSnippetCopied] = useState(false);
  const [bridgeStatus, setBridgeStatus] = useState('');
  const [copiedSnippet, setCopiedSnippet] = useState('');
  const iframeRef = useRef(null);
  const instanceId = `${seedRef.current}-${reloadSeq}`;
  const textHash = useMemo(() => hashSandboxText(text), [text]);
  const preparedHtml = useMemo(
    () => prepareSandboxHtml(text, instanceId, cardContext),
    [text, instanceId, cardContext?.userName, cardContext?.charName],
  );

  const sendRender = () => {
    const win = iframeRef.current?.contentWindow;
    if (!win) return;
    try { win.postMessage({ type: 'st-sandbox-render', id: instanceId, html: preparedHtml }, '*'); } catch { /* 沙盒尚未就绪时由 ready 事件兜底 */ }
  };

  useEffect(() => {
    const onMessage = event => {
      const frameWin = iframeRef.current?.contentWindow;
      if (!frameWin || event.source !== frameWin) return;
      const data = event.data;
      if (!data || typeof data !== 'object' || data.id !== instanceId) return;
      if (data.type === 'st-sandbox-ready') {
        sendRender();
        return;
      }
      if (data.type === 'st-sandbox-height') {
        const next = Math.ceil(Number(data.height) || 0);
        if (Number.isFinite(next) && next >= 56) setHeight(Math.min(4000, Math.max(56, next)));
        return;
      }
      if (data.type === 'st-sandbox-action' && typeof data.text === 'string') {
        const clean = data.text.slice(0, MAX_BRIDGE_TEXT).trim();
        if (!clean) return;
        if (data.action === 'fill_composer') {
          onComposerFill?.(clean);
          setBridgeStatus('已将卡片生成内容填入下方「继续写」输入框，确认后点「续写」即可发送。');
        } else if (data.action === 'clipboard') {
          setCopiedSnippet(clean);
          setSnippetCopied(false);
          setBridgeStatus('卡片已生成文本，可一键填入下方输入框或复制。');
        }
      }
    };
    window.addEventListener('message', onMessage);
    return () => window.removeEventListener('message', onMessage);
  }, [instanceId, preparedHtml, onComposerFill]);

  const copySource = async () => {
    if (await writeClipboardText(text)) { setCopied(true); setTimeout(() => setCopied(false), 1500); }
  };
  const copyStagedSnippet = async () => {
    if (!copiedSnippet) return;
    if (await writeClipboardText(copiedSnippet)) {
      setSnippetCopied(true);
      setTimeout(() => setSnippetCopied(false), 1500);
    }
  };

  return <div className="st-html st-html-sandbox">
    <iframe
      ref={iframeRef}
      key={`${instanceId}:${text.length}:${textHash}`}
      className="st-html-frame"
      title="HTML 互动卡片"
      sandbox="allow-scripts"
      referrerPolicy="no-referrer"
      src={`/__st_sandbox__.html?id=${encodeURIComponent(instanceId)}`}
      style={{ height: `${height}px` }}
      onLoad={sendRender}
    />
    {(bridgeStatus || copiedSnippet) && <div className="st-html-bridge-bar" role="status">
      <span>{bridgeStatus}</span>
      {copiedSnippet && <div className="st-actions">
        <button type="button" className="button small" onClick={copyStagedSnippet}>{snippetCopied ? '已复制' : '复制内容'}</button>
        {onComposerFill && <button type="button" className="button small primary" onClick={() => {
          onComposerFill(copiedSnippet);
          setBridgeStatus('已填入下方「继续写」输入框，确认后点「续写」即可发送。');
        }}>填入下方「继续写」</button>}
      </div>}
    </div>}
    <details className="st-html-source"><summary>源码</summary>
      <div className="st-code-tools">
        <button type="button" className="text-button" onClick={() => { setReloadSeq(n => n + 1); setBridgeStatus(''); setCopiedSnippet(''); setSnippetCopied(false); }}>重置卡片</button>
        <button type="button" className="text-button" onClick={copySource}>{copied ? '已复制' : '复制'}</button>
      </div>
      <pre>{text}</pre>
    </details>
  </div>;
}

function safeStyleValue(value) {
  const declarations = String(value || '').split(';').map(part => part.trim()).filter(Boolean);
  if (!declarations.length) return false;
  return declarations.every(declaration => {
    const colon = declaration.indexOf(':');
    if (colon < 1) return false;
    const name = declaration.slice(0, colon).trim().toLowerCase();
    const content = declaration.slice(colon + 1).trim();
    return HTML_STYLE_PROPS.has(name) && Boolean(content)
      && !/\\|url\s*\(|expression\s*\(|javascript:|@import|behavior\s*:|-moz-binding/i.test(content);
  });
}

function sanitizeHtml(source) {
  if (typeof DOMParser === 'undefined') return '';
  const doc = new DOMParser().parseFromString('<body>' + source + '</body>', 'text/html');
  const visit = parent => {
    for (const node of Array.from(parent.childNodes)) {
      if (node.nodeType === 3) continue;
      if (node.nodeType !== 1) { node.remove(); continue; }
      const tag = String(node.tagName || '').toLowerCase();
      if (HTML_DROP.has(tag)) { node.remove(); continue; }
      for (const attr of Array.from(node.attributes)) {
        const name = String(attr.name || '').toLowerCase();
        if (!HTML_ATTRS.has(name) || (name === 'style' && !safeStyleValue(attr.value))) node.removeAttribute(attr.name);
      }
      visit(node);
      if (!HTML_TAGS.has(tag)) {
        const fragment = doc.createDocumentFragment();
        while (node.firstChild) fragment.appendChild(node.firstChild);
        node.replaceWith(fragment);
      }
    }
  };
  visit(doc.body);
  return doc.body.innerHTML;
}

function HtmlCard({ text }) {
  const html = useMemo(() => sanitizeHtml(text), [text]);
  const [copied, setCopied] = useState(false);
  if (!html.trim()) return <CodeBlock text={text} />;
  const copy = async () => { if (await writeClipboardText(text)) { setCopied(true); setTimeout(() => setCopied(false), 1500); } };
  return <div className="st-html">
    <div className="st-html-body" dangerouslySetInnerHTML={{ __html: html }} />
    <details className="st-html-source"><summary>源码</summary>
      <div className="st-code-tools"><button type="button" className="text-button" onClick={copy}>{copied ? '已复制' : '复制'}</button></div>
      <pre>{text}</pre></details>
  </div>;
}

function parseMarkdownBlocks(text) {
  const lines = String(text ?? '').split('\n');
  const blocks = []; let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    if (/^\s*$/.test(line)) { i += 1; continue; }
    if (/^\s*<!--\s*code\s*-->/i.test(line)) {
      const body = []; i += 1;
      while (i < lines.length && !/^\s*<!--\s*\/code\s*-->/i.test(lines[i])) { body.push(lines[i]); i += 1; }
      i += 1; blocks.push({ type: 'code', html: true, text: body.join('\n') }); continue;
    }
    const fence = line.match(/^\s*(`{3,}|~{3,})\s*([^\s`~]*)/);
    if (fence) {
      const marker = fence[1][0];
      const minLen = fence[1].length;
      const lang = (fence[2] || '').toLowerCase();
      const closeRe = new RegExp(`^\\s*${marker}{${minLen},}\\s*$`);
      const inlineCloseRe = new RegExp(`^([\\s\\S]*\\S)\\s*${marker}{${minLen},}\\s*$`);
      const body = []; i += 1;
      while (i < lines.length) {
        if (closeRe.test(lines[i])) { i += 1; break; }
        const tailMatch = (lang === 'html' || lang === 'htm' || lang === 'xhtml') ? lines[i].match(inlineCloseRe) : null;
        if (tailMatch && /<\/html\s*>/i.test(tailMatch[1])) { body.push(tailMatch[1]); i += 1; break; }
        body.push(lines[i]); i += 1;
      }
      const rawCode = body.join('\n');
      const isHtmlLang = lang === 'html' || lang === 'htm' || lang === 'xhtml';
      const isAutoHtmlDoc = !lang && /^\s*(?:<!--[\s\S]*?-->\s*)*(?:<!doctype\s+html\b|<html\b|<style\b[\s\S]*<\/style>\s*<[a-z])/i.test(rawCode);
      blocks.push({ type: 'code', html: isHtmlLang || isAutoHtmlDoc, sandbox: isHtmlLang || isAutoHtmlDoc, text: rawCode });
      continue;
    }
    if (/^\s*<!doctype\s+html\b/i.test(line)) {
      const body = [];
      while (i < lines.length) {
        const cur = lines[i];
        const endMatch = cur.match(/^([\s\S]*?<\/html\s*>)([\s\S]*)$/i);
        if (endMatch) {
          body.push(endMatch[1]);
          const rest = endMatch[2].trim();
          if (rest) lines[i] = rest; else i += 1;
          break;
        }
        body.push(cur); i += 1;
      }
      blocks.push({ type: 'code', html: true, sandbox: true, text: body.join('\n') });
      continue;
    }
    if (/^\s*(?:---+|\*\*\*+|___+)\s*$/.test(line)) { blocks.push({ type: 'hr' }); i += 1; continue; }
    const heading = line.match(/^\s*(#{1,4})\s+(.*)$/);
    if (heading) { blocks.push({ type: 'h', level: Math.min(4, heading[1].length), text: heading[2] }); i += 1; continue; }
    if (/^\s*>\s?/.test(line)) {
      const body = [];
      while (i < lines.length && /^\s*>\s?/.test(lines[i])) { body.push(lines[i].replace(/^\s*>\s?/, '')); i += 1; }
      blocks.push({ type: 'quote', text: body.join('\n') }); continue;
    }
    if (/^\s*(?:[-*+]|\d+\.)\s+/.test(line)) {
      const ordered = /^\s*\d+\./.test(line), items = [];
      while (i < lines.length && /^\s*(?:[-*+]|\d+\.)\s+/.test(lines[i])) { items.push(lines[i].replace(/^\s*(?:[-*+]|\d+\.)\s+/, '')); i += 1; }
      blocks.push({ type: 'list', ordered, items }); continue;
    }
    const body = [line]; i += 1;
    while (i < lines.length && !/^\s*$/.test(lines[i]) && !/^\s*(?:#{1,4}\s|`{3,}|~{3,}|<!--\s*code|<!doctype\s+html\b|>\s?|(?:[-*+]|\d+\.)\s)/i.test(lines[i])) { body.push(lines[i]); i += 1; }
    blocks.push({ type: 'p', text: body.join('\n') });
  }
  return blocks;
}

/** 安全的 Markdown：正文生成 React 元素；简单 <!--code--> 走白名单清洗，```html 与完整 HTML 卡片进隔离沙盒 iframe。 */
export function Markdown({ text, renderRead, cardContext = null, onComposerFill = null, translationMode = 'off', translations = null }) {
  const blocks = parseMarkdownBlocks(text);
  if (!blocks.length) return null;
  const activeMode = (translationMode === 'bilingual' || translationMode === 'zh_only') && translations && typeof translations === 'object'
    ? translationMode
    : 'off';
  const lookupZh = rawText => {
    if (activeMode === 'off') return '';
    const key = String(rawText ?? '').trim();
    if (!key) return '';
    const candidate = translations[key];
    if (typeof candidate !== 'string') return '';
    const trimmed = candidate.trim();
    return trimmed && trimmed !== key ? trimmed : '';
  };
  return <div className="st-md">{blocks.map((block, index) => {
    if (block.type === 'code') {
      if (block.html && (block.sandbox || needsSandboxHtml(block.text))) {
        return <HtmlSandboxCard key={index} text={block.text} cardContext={cardContext} onComposerFill={onComposerFill} />;
      }
      if (block.html && HTML_LIKE.test(block.text)) {
        return <HtmlCard key={index} text={block.text} />;
      }
      return <CodeBlock key={index} text={block.text} />;
    }
    if (block.type === 'hr') return <hr key={index} />;
    if (block.type === 'h') return React.createElement(`h${block.level + 2}`, { key: index, className: 'st-md-heading' }, inlineNodes(block.text, `h${index}`));
    if (block.type === 'quote') {
      const zh = lookupZh(block.text);
      if (activeMode === 'zh_only' && zh) {
        return <React.Fragment key={index}><blockquote className="st-zh-only-quote" lang="zh-CN">{paragraphs(zh, `qzh${index}`)}</blockquote>{renderRead?.(block.text)}</React.Fragment>;
      }
      return <React.Fragment key={index}><blockquote>{paragraphs(block.text, `q${index}`)}{activeMode === 'bilingual' && zh ? <span className="st-bilingual-zh" lang="zh-CN">{paragraphs(zh, `qzh${index}`)}</span> : null}</blockquote>{renderRead?.(block.text)}</React.Fragment>;
    }
    if (block.type === 'list') return React.createElement(block.ordered ? 'ol' : 'ul', { key: index },
      block.items.map((item, at) => {
        const itemZh = lookupZh(item);
        if (activeMode === 'zh_only' && itemZh) {
          return <li key={at} className="st-zh-only-li" lang="zh-CN">{paragraphs(itemZh, `lzh${index}-${at}`)}{renderRead?.(item)}</li>;
        }
        return <li key={at}>{inlineNodes(item, `l${index}-${at}`)}{renderRead?.(item)}{activeMode === 'bilingual' && itemZh ? <span className="st-bilingual-zh" lang="zh-CN">{paragraphs(itemZh, `lzh${index}-${at}`)}</span> : null}</li>;
      }));
    const zh = lookupZh(block.text);
    if (activeMode === 'bilingual' && zh) {
      return <div key={index} className="st-bilingual-pair"><p>{inlineNodes(block.text, `p${index}`)}</p><p className="st-bilingual-zh" lang="zh-CN">{paragraphs(zh, `pzh${index}`)}</p>{renderRead?.(block.text)}</div>;
    }
    if (activeMode === 'zh_only' && zh) {
      return <React.Fragment key={index}><p className="st-zh-only-p" lang="zh-CN">{paragraphs(zh, `pzh${index}`)}</p>{renderRead?.(block.text)}</React.Fragment>;
    }
    return <React.Fragment key={index}><p>{inlineNodes(block.text, `p${index}`)}</p>{renderRead?.(block.text)}</React.Fragment>;
  })}</div>;
}

function escapeRegExp(value) {
  return String(value ?? '').replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
}

function substituteRegexMacros(pattern, mode, cardContext) {
  let out = String(pattern ?? '');
  if (!mode || !cardContext) return out;
  const userVal = mode === 2 ? escapeRegExp(cardContext.userName || '') : String(cardContext.userName || '');
  const charVal = mode === 2 ? escapeRegExp(cardContext.charName || '') : String(cardContext.charName || '');
  if (cardContext.userName) out = out.replace(/\{\{user\}\}/gi, () => userVal);
  if (cardContext.charName) out = out.replace(/\{\{char\}\}/gi, () => charVal);
  return out;
}

export function compileDisplayRegex(findRegex, substituteRegex = 0, cardContext = null) {
  if (typeof findRegex !== 'string' || !findRegex) return null;
  const source = substituteRegexMacros(findRegex, Number(substituteRegex) || 0, cardContext);
  const literal = source.match(/^\/([\s\S]+)\/([dgimsuvy]*)$/);
  if (literal) {
    const unique = new Set((literal[2] || '').split(''));
    if (!unique.has('g') && !unique.has('y')) unique.add('g');
    const flags = [...unique].join('');
    try {
      return new RegExp(literal[1], flags);
    } catch {
      return null;
    }
  }
  try {
    return new RegExp(source, 'g');
  } catch {
    return null;
  }
}

export function filterDisplayRegexScripts(scripts, { role = null, depth = null, cardContext = null } = {}) {
  if (!Array.isArray(scripts) || !scripts.length) return [];
  const roleCode = role === 'user' ? 1 : role === 'assistant' ? 2 : null;
  const numericDepth = depth != null && depth !== '' && Number.isFinite(Number(depth)) ? Number(depth) : null;
  const compiled = [];
  for (const script of scripts) {
    if (!script || typeof script !== 'object') continue;
    if (script.disabled === true || script.markdownOnly === false || script.promptOnly === true) continue;
    if (Array.isArray(script.placement)) {
      if (!script.placement.length || roleCode == null || !script.placement.includes(roleCode)) continue;
    }
    if (numericDepth !== null) {
      const minD = script.minDepth != null && script.minDepth !== '' && Number.isFinite(Number(script.minDepth))
        ? Number(script.minDepth) : null;
      const maxD = script.maxDepth != null && script.maxDepth !== '' && Number.isFinite(Number(script.maxDepth))
        ? Number(script.maxDepth) : null;
      if (minD !== null && numericDepth < minD) continue;
      if (maxD !== null && numericDepth > maxD) continue;
    }
    const regex = compileDisplayRegex(script.findRegex, script.substituteRegex, cardContext);
    if (regex) compiled.push({ script, regex });
  }
  return compiled;
}

function stripTrimStrings(value, trimStrings) {
  let out = String(value ?? '');
  if (!Array.isArray(trimStrings) || !trimStrings.length) return out;
  for (const needle of trimStrings) {
    if (typeof needle === 'string' && needle) out = out.split(needle).join('');
  }
  return out;
}

function formatRegexReplacement(template, fullMatch, captures, trimStrings) {
  const trimmedMatch = stripTrimStrings(fullMatch, trimStrings);
  const trimmedCaptures = captures.map(cap => (cap == null ? '' : stripTrimStrings(cap, trimStrings)));
  return String(template ?? '').replace(/(\$\$|\$&|\$\d{1,2}|\{\{match\}\})/gi, token => {
    if (token === '$$') return '$';
    if (token === '$&' || token.toLowerCase() === '{{match}}') return trimmedMatch;
    const digits = token.slice(1);
    if (digits.length === 2) {
      const n2 = Number(digits);
      if (n2 >= 1 && n2 <= trimmedCaptures.length) return trimmedCaptures[n2 - 1];
      const n1 = Number(digits[0]);
      if (n1 >= 1 && n1 <= trimmedCaptures.length) return trimmedCaptures[n1 - 1] + digits[1];
      return token;
    }
    const n1 = Number(digits);
    if (n1 >= 1 && n1 <= trimmedCaptures.length) return trimmedCaptures[n1 - 1];
    return token;
  });
}

function stripJsFromRegexHtml(html) {
  return String(html ?? '')
    .replace(/<script\b[^>]*>[\s\S]*?<\/script\s*>/gi, '')
    .replace(/<script\b[^>]*>/gi, '')
    .replace(/<(?:iframe|object|embed)\b[^>]*>[\s\S]*?<\/(?:iframe|object|embed)\s*>/gi, '')
    .replace(/<(?:iframe|object|embed)\b[^>]*>/gi, '')
    .replace(/\s+on[a-z]+\s*=\s*(?:"[^"]*"|'[^']*'|[^\s>]+)/gi, '')
    .replace(/\b(href|src|action|formaction)\s*=\s*(["'])\s*(?:javascript|vbscript|data\s*:\s*text\/html):[\s\S]*?\2/gi, '$1=$2#$2');
}

function applyCompiledScripts(rawText, compiledScripts, defaultKind) {
  const source = String(rawText ?? '');
  if (!source.trim()) return { changed: false, segments: [] };
  if (!compiledScripts.length) {
    return { changed: false, segments: [{ kind: defaultKind, text: source.trim() }] };
  }
  const htmlTokens = [];
  let current = source;
  let changed = false;
  for (const { script, regex } of compiledScripts) {
    const template = typeof script.replaceString === 'string' ? script.replaceString : '';
    const trims = Array.isArray(script.trimStrings) ? script.trimStrings : [];
    try {
      regex.lastIndex = 0;
      current = current.replace(regex, (fullMatch, ...rest) => {
        const last = rest[rest.length - 1];
        const hasNamed = typeof last === 'object' && last !== null && !Array.isArray(last);
        const capEnd = hasNamed ? rest.length - 3 : rest.length - 2;
        const captures = rest.slice(0, Math.max(0, capEnd));
        const replaced = formatRegexReplacement(template, fullMatch, captures, trims);
        if (replaced !== fullMatch) changed = true;
        if (needsSandboxHtml(replaced) || HTML_LIKE.test(replaced)) {
          const safeReplaced = stripJsFromRegexHtml(replaced);
          if (!safeReplaced.trim()) return '';
          const idx = htmlTokens.length;
          htmlTokens.push({
            kind: needsSandboxHtml(safeReplaced) ? 'sandbox' : 'html',
            text: safeReplaced,
          });
          return `\u0000STHTML${idx}\u0000`;
        }
        return replaced;
      });
    } catch {
      continue;
    }
  }
  const segments = [];
  for (const part of current.split(/(\u0000STHTML\d+\u0000)/g)) {
    if (!part) continue;
    const tokenMatch = part.match(/^\u0000STHTML(\d+)\u0000$/);
    if (tokenMatch) {
      const entry = htmlTokens[Number(tokenMatch[1])];
      if (entry && entry.text.trim()) segments.push(entry);
      continue;
    }
    const trimmed = part.trim();
    if (trimmed) segments.push({ kind: defaultKind, text: trimmed });
  }
  return { changed, segments };
}

export function segmentDisplayContent(rawText, compiledScripts = [], { defaultKind = 'addon-md' } = {}) {
  const source = String(rawText ?? '');
  if (!source.trim()) return [];
  const { masked, restore } = maskCodeAndHtmlRegions(source);
  const parts = masked.split(/(<-TOWER_MOD->[\s\S]*?(?:<-END_MOD->|$))/g);
  const segments = [];
  for (const part of parts) {
    if (!part) continue;
    const restored = restore(part);
    if (restored.startsWith('<-TOWER_MOD->')) {
      const withoutEnd = restored.replace(/\s*<-END_MOD->\s*$/i, '').trimEnd();
      let res = applyCompiledScripts(withoutEnd, compiledScripts, 'status');
      if (!res.changed && withoutEnd !== restored) {
        const fallback = applyCompiledScripts(restored, compiledScripts, 'status');
        if (fallback.changed) res = fallback;
      }
      for (const seg of res.segments) segments.push(seg);
    } else {
      const res = applyCompiledScripts(restored, compiledScripts, defaultKind);
      for (const seg of res.segments) segments.push(seg);
    }
  }
  return segments;
}

function parseTowerStatusLines(rawText) {
  const body = String(rawText ?? '')
    .replace(/^\s*<-TOWER_MOD->\s*/i, '')
    .replace(/\s*<-END_MOD->\s*$/i, '')
    .trim();
  if (!body) return { rows: [], loose: [] };
  const rows = [];
  const loose = [];
  for (const rawLine of body.split(/\r?\n/)) {
    const line = rawLine.trimEnd();
    if (!line.trim()) continue;
    const field = line.match(/^\s*\{\{([^\n{}]+)\}\}\s*([\s\S]*)$/);
    if (field) {
      rows.push({ key: field[1].trim(), value: field[2].trim() });
    } else if (rows.length > 0) {
      rows[rows.length - 1].value = rows[rows.length - 1].value
        ? `${rows[rows.length - 1].value}\n${line.trim()}`
        : line.trim();
    } else {
      loose.push(line.trim());
    }
  }
  return { rows, loose };
}

function StatusBlock({ text }) {
  const parsed = useMemo(() => parseTowerStatusLines(text), [text]);
  if (!parsed.rows.length && !parsed.loose.length) return null;
  return <aside className="st-status-block" aria-label="状态栏">
    <div className="st-status-head"><span>状态栏</span></div>
    {parsed.loose.length > 0 && <p className="st-status-loose">{parsed.loose.join('\n')}</p>}
    {parsed.rows.length > 0 && <dl className="st-status-list">
      {parsed.rows.map((row, index) => <div className="st-status-row" key={`${row.key}-${index}`}>
        <dt>{row.key}</dt>
        <dd>{row.value || '—'}</dd>
      </div>)}
    </dl>}
  </aside>;
}

export function extractProseParagraphs(text, displayRegexScripts = null, options = {}) {
  const parts = splitNativeText(text);
  const compiledScripts = filterDisplayRegexScripts(displayRegexScripts, {
    role: options?.role ?? null,
    depth: options?.depth ?? null,
    cardContext: options?.cardContext ?? null,
  });
  const flowSegments = Array.isArray(parts.blocks) && parts.blocks.length > 0
    ? parts.blocks.flatMap(block => segmentDisplayContent(
      block.text,
      compiledScripts,
      { defaultKind: block.type === 'prose' ? 'prose-md' : 'addon-md' },
    ))
    : segmentDisplayContent(parts.prose, compiledScripts, { defaultKind: 'prose-md' });
  const result = [];
  for (const seg of flowSegments) {
    if (seg.kind !== 'prose-md') continue;
    for (const block of parseMarkdownBlocks(seg.text)) {
      if (block.type === 'p' || block.type === 'quote') {
        const trimmed = block.text.trim();
        if (trimmed) result.push(trimmed);
      } else if (block.type === 'list') {
        for (const item of block.items) {
          const trimmed = item.trim();
          if (trimmed) result.push(trimmed);
        }
      }
    }
  }
  return result;
}

export function TextBody({ text, speech, cardContext = null, onComposerFill = null, displayRegexScripts = null, role = null, depth = null, translationMode = 'off', translations = null }) {
  const parts = useMemo(() => splitNativeText(text), [text]);
  const renderRead = speech ? chunk => <ReadAloud text={chunk} speaker={speech.speaker} scripts={speech.scripts} request={speech.request} requestAudio={speech.requestAudio} /> : null;
  const compiledScripts = useMemo(
    () => filterDisplayRegexScripts(displayRegexScripts, { role, depth, cardContext }),
    [displayRegexScripts, role, depth, cardContext?.userName, cardContext?.charName],
  );
  const flowSegments = useMemo(() => {
    if (Array.isArray(parts.blocks) && parts.blocks.length > 0) {
      return parts.blocks.flatMap(block => segmentDisplayContent(
        block.text,
        compiledScripts,
        { defaultKind: block.type === 'prose' ? 'prose-md' : 'addon-md' },
      ));
    }
    return segmentDisplayContent(parts.prose, compiledScripts, { defaultKind: 'prose-md' });
  }, [parts.blocks, parts.prose, compiledScripts]);
  const renderSegments = (segments, prefix) => segments.map((seg, index) => {
    const key = `${prefix}-${index}`;
    if (seg.kind === 'sandbox') return <HtmlSandboxCard key={key} text={seg.text} cardContext={cardContext} onComposerFill={onComposerFill} />;
    if (seg.kind === 'html') return <HtmlCard key={key} text={seg.text} />;
    if (seg.kind === 'status') return <StatusBlock key={key} text={seg.text} />;
    if (seg.kind === 'addon-md') return <div key={key} className="st-addon-block"><Markdown text={seg.text} cardContext={cardContext} onComposerFill={onComposerFill} /></div>;
    return <Markdown key={key} text={seg.text} renderRead={renderRead} cardContext={cardContext} onComposerFill={onComposerFill} translationMode={translationMode} translations={translations} />;
  });
  const groupedFlow = [];
  for (const seg of flowSegments) {
    if (seg.kind === 'prose-md') {
      const prev = groupedFlow[groupedFlow.length - 1];
      if (prev && prev.kind === 'prose-group') prev.items.push(seg);
      else groupedFlow.push({ kind: 'prose-group', items: [seg] });
    } else {
      groupedFlow.push(seg);
    }
  }
  const folds = parts.folds || [];
  const hasDisplayTransform = (parts.addons || []).length > 0 || flowSegments.some(seg => seg.kind !== 'prose-md');
  return <>{groupedFlow.map((item, idx) => item.kind === 'prose-group'
      ? <div className="st-prose" key={`prose-grp-${idx}`}>{renderSegments(item.items, `prose-${idx}`)}</div>
      : renderSegments([item], `flow-ext-${idx}`))}
    {folds.map((fold, index) => <details className="st-memory" key={`fold-${index}`}><summary>{fold.label}</summary><pre>{fold.text}</pre></details>)}
    {parts.memories.map((memory, index) => <details className="st-memory" key={index}><summary>旧记忆片段 {index + 1}</summary><pre>{memory}</pre></details>)}
    {(parts.memories.length > 0 || folds.length > 0 || parts.original !== parts.prose || hasDisplayTransform) && <details className="st-original-fold"><summary>完整原文与标记</summary><pre>{parts.original}</pre></details>}</>;
}

export function Issues({ values = [] }) {
  if (!values.length) return null;
  const groups = new Map();
  for (const item of values) {
    const text = item.detail || item.message || display(item);
    const group = groups.get(text) || { text, items: [] };
    group.items.push(item); groups.set(text, group);
  }
  const where = item => item.line ? `原行 ${item.line}` : (item.record_id || '');
  return <ul className="st-issues">{[...groups.values()].map((group, index) => <li key={index}>
    <strong>{group.text}</strong>
    {group.items.length === 1
      ? (where(group.items[0]) && <small>{where(group.items[0])}</small>)
      : <details><summary>共 {group.items.length} 条，点开看具体位置</summary><ul>{group.items.map((item, at) => <li key={at}><small>{where(item) || `第 ${at + 1} 条`}</small></li>)}</ul></details>}
  </li>)}</ul>;
}

export function WorldbookLayers({ records }) {
  if (!Array.isArray(records) || !records.length) return null;
  const labelValue = (field, value) => {
    if (value == null) return '未提供';
    if (field === 'position') return BOOK_POSITIONS[Number(value)] || ({ before: BOOK_POSITIONS[0], after: BOOK_POSITIONS[1], ANTop: BOOK_POSITIONS[2], ANBottom: BOOK_POSITIONS[3], atDepth: BOOK_POSITIONS[4], EMTop: BOOK_POSITIONS[5], EMBottom: BOOK_POSITIONS[6] })[value] || display(value);
    if (field === 'role') return ({ system: '系统材料', user: '用户材料', assistant: '演员材料' })[value] || display(value);
    return display(value);
  };
  return <details className="st-worldbook-layers"><summary>世界书：原设置与此处的改动</summary>{records.map((record, index) => <section key={index}><strong>{record.name || record.comment || record.source?.name || `条目 ${index + 1}`}</strong>
    <p className="st-note">{AUDIENCES[record.audience || record.source?.audience] || (record.audience === 'author' ? '只给导演' : '公开设定')} · {record.executed ? '这次会发过去' : '这次不会发过去'}</p>
    {(record.source_values || record.effective_values) && <table className="st-layer-table"><thead><tr><th scope="col">项目</th><th scope="col">原设置</th><th scope="col">这里</th></tr></thead><tbody>{[['position', '位置'], ['depth', '深度'], ['role', '岗位'], ['order', '顺序']].map(([field, label]) => <tr key={field}><th scope="row">{label}</th><td>{labelValue(field, record.source_values?.[field])}</td><td>{labelValue(field, record.effective_values?.[field])}{Object.hasOwn(record.entry_overrides || {}, field) ? '（改过）' : ''}</td></tr>)}</tbody></table>}
    <RawDataFold data={record} /></section>)}</details>;
}

export function SourceSelect({ catalog, kinds, value, onChange, label, optional = true }) {
  const sources = (catalog?.sources || []).filter(source => (!source.archived || source.source_id === value?.source_id) && kinds.includes(source.kind));
  return <label className="st-field">{label}<select value={reference(value)} onChange={event => onChange(decodeReference(event.target.value, catalog))}>
    <option value="">{optional ? '还没选' : '选一份已保存的资料'}</option>{sources.flatMap(source => (source.versions || []).map(version =>
      <option key={`${source.source_id}:${version.version}`} disabled={source.archived && version.version !== value?.version} value={JSON.stringify([source.source_id, version.version])}>{source.filename} · v{version.version}{source.archived ? ' · 已收起（现在还在用）' : ''}</option>))}</select></label>;
}

export function RecordDirectory({ records = [], selected, onToggle, onRead, preset = false, renderControls, emptyText = '没有可显示的内容。', itemId }) {
  if (!records.length) return <p className="st-note">{emptyText}</p>;
  const idOf = itemId || (record => record.record_id);
  return <div className="st-record-directory"><p className="st-note">共 {records.length} 项{selected ? `，已选 ${selected.length} 项` : ''}；往下滚看全部。</p>
    <ul>{records.map((record, index) => <li key={idOf(record) || index}>
      <div className="st-record-label">{onToggle && <input type="checkbox" aria-label={`选择 ${record.name || record.comment || record.record_id}`} checked={selected?.includes(idOf(record)) || false} onChange={() => onToggle(idOf(record))} />}
        <div><strong>{display(record.name || record.comment || record.field || record.identifier || record.record_id)}</strong><small>
          {record.source_line ? `原行 ${record.source_line} · ` : ''}{display(record.role || record.slot || '')}{record.is_system === true || record.hidden ? ' · 隐藏' : ''}
          {record.depth != null ? ` · 深度 ${record.depth}` : ''}{record.enabled === false ? ' · 原文件里关着' : ''}
          {preset && markedPrivate(record) ? ' · 私人内容' : ''}</small>
          {record.record_type === 'worldbook_entry' && <small>原设置：位置 {display(record.source_settings?.position ?? record.position) || '未提供'} · 深度 {display(record.source_settings?.depth ?? record.depth ?? '未提供')} · 岗位 {display(record.source_settings?.role ?? record.role ?? '未映射')}{record.source_settings?.constant === true ? ' · 常驻' : ''}{record.source_settings?.disable === true || record.source_settings?.enabled === false ? ' · 原文件里关着' : ''}</small>}</div></div>
      {onRead && <button type="button" className="text-button" onClick={() => onRead(record)}>看原文</button>}
      {!onRead && !preset && record.text != null && <details><summary>看这一条</summary><pre>{display(record.text)}</pre></details>}
      {renderControls && selected?.includes(idOf(record)) && renderControls(record)}
    </li>)}</ul></div>;
}

export function WorldbookOverrides({ record, value, onChange }) {
  const update = (key, next) => { const values = { ...value }; if (next === '') delete values[key]; else values[key] = key === 'role' ? next : Number(next); onChange(values); };
  return <details className="st-entry-overrides"><summary>这一条在这里的改法{value ? ' · 改过' : ' · 跟原文件一样'}</summary>
    <p className="st-note">只改这个小剧场；原文件和其他分支不变。留空就是跟原文件一样。</p>
    <label className="st-field">设置方式<select value={value ? 'override' : 'source'} onChange={event => onChange(event.target.value === 'override' ? {} : null)}><option value="source">跟原文件一样</option><option value="override">只在这里改</option></select></label>
    {value && <div className="st-fields-two"><label className="st-field">插入位置<select value={value.position ?? ''} onChange={event => update('position', event.target.value)}><option value="">跟原位置一样</option>{BOOK_POSITIONS.map((label, position) => <option key={position} value={position}>{label}</option>)}</select></label>
      <label className="st-field">消息深度<input type="number" min="0" step="1" placeholder={display(record.source_settings?.depth ?? '跟原深度一样')} value={value.depth ?? ''} onChange={event => update('depth', event.target.value)} /></label>
      <label className="st-field">消息角色<select value={value.role ?? ''} onChange={event => update('role', event.target.value)}><option value="">跟原角色一样</option><option value="system">系统材料</option><option value="user">用户材料</option><option value="assistant">演员材料</option></select></label>
      <label className="st-field">优先顺序<input type="number" step="1" placeholder={display(record.source_settings?.order ?? '跟原顺序一样')} value={value.order ?? ''} onChange={event => update('order', event.target.value)} /></label></div>}
  </details>;
}

export function ApplicationPreview({ state, controller, blocked, title = '这次会带过去的内容' }) {
  const [acks, setAcks] = useState([]), preview = state.applyPreview;
  useEffect(() => setAcks([]), [preview]);
  if (!preview) return null;
  const response = preview.response || {};
  const all = response.unsupported || [];
  const notes = all.filter(item => item.severity === 'info');
  const unsupported = all.filter(item => item.severity !== 'info');
  const groups = (() => {
    const map = new Map();
    for (const item of unsupported) {
      const code = item.code || 'UNKNOWN';
      const group = map.get(code) || { code, count: 0, details: [], items: [] };
      group.count += 1; group.items.push(item);
      if (item.detail && !group.details.includes(item.detail)) group.details.push(item.detail);
      map.set(code, group);
    }
    return [...map.values()];
  })();
  const allAcked = groups.every(group => acks.includes(group.code));
  return <section className="st-apply-preview"><h3>{title}</h3>
    {(response.from_mode || response.to_mode) && <p>{MODES[response.from_mode] || '还没设'} → {MODES[response.to_mode] || MODES[preview.arrangement?.mode]}</p>}
    {response.selection_changed && <p className="st-note">这次会换掉角色、聊天范围、世界书用途或旧记忆页。</p>}
    {response.assembly && <p className="st-note">这次会发 {response.assembly.messages?.length || 0} 条消息，共 {response.assembly.character_count ?? '待确认'} 字。</p>}
    {response.assembly?.author_note && <details><summary>作者注的位置</summary>
      <p className="st-note">{response.assembly.author_note.text || response.assembly.author_note.position || '已配置作者注'}</p>
      <RawDataFold data={response.assembly.author_note} />
    </details>}
    <WorldbookLayers records={response.assembly?.worldbook} />
    {notes.length > 0 && <details className="st-apply-notes"><summary>这次怎么处理的（说明，不用确认）</summary><Issues values={notes} /></details>}
    {unsupported.length > 0 && <><p className="st-note">下面这些这次不会按原样执行；同类只需确认一次，确认后可以继续：</p>
      <details className="st-apply-notes"><summary>具体明细（{unsupported.length} 条）</summary><Issues values={unsupported} /></details>
      {groups.map(group => <div className="st-ack-group" key={group.code}>
        <label className="st-check"><input type="checkbox" checked={acks.includes(group.code)}
          onChange={() => setAcks(acks.includes(group.code) ? acks.filter(code => code !== group.code) : [...acks, group.code])} />
          我知道了：{group.details[0] || group.code}{group.count > 1 ? `（共 ${group.count} 处）` : ''}</label>
        {group.details.length > 1 && <details><summary>看具体位置（{group.count} 处）</summary><Issues values={group.items} /></details>}
      </div>)}
      <div className="st-actions"><button type="button" className="text-button" disabled={allAcked}
        onClick={() => setAcks(groups.map(group => group.code))}>全部确认（{groups.length} 类 / {unsupported.length} 处）</button></div></>}
    <details><summary>这次用的来源和选择</summary>
      <dl className="st-facts">
        {(response.arrangement || preview.arrangement) && <><dt>文风</dt><dd>{MODES[(response.arrangement || preview.arrangement).mode] || '未设'}{(response.arrangement || preview.arrangement).preset ? ` · ${sourceLabel(state.catalog, (response.arrangement || preview.arrangement).preset, '预设')}` : ''}</dd></>}
        {(response.selection || preview.selection)?.character && <><dt>角色卡</dt><dd>{sourceLabel(state.catalog, (response.selection || preview.selection).character, '角色卡')}</dd></>}
        {(response.selection || preview.selection)?.books?.length > 0 && <><dt>世界书</dt><dd>{(response.selection || preview.selection).books.map(b => sourceLabel(state.catalog, b, '世界书')).join('、')}</dd></>}
      </dl>
      <RawDataFold data={{ arrangement: response.arrangement || preview.arrangement,
        previous_selection: response.previous_selection, selection: response.selection || preview.selection }} />
    </details>
    {response.assembly && <details><summary>核对实际消息顺序与来源</summary>{(response.assembly.messages || []).map((message, index) => <details key={index}><summary>{index + 1}. {message.role} · {message.slot || '正文'}</summary><pre>{display(message.content)}</pre>{message.sources?.length > 0 && <small>{message.sources.map(s => s?.name || s?.filename || s?.kind || (typeof s === 'string' ? s : '')).filter(Boolean).join('、')}</small>}</details>)}
      <RawDataFold data={{ sources: response.assembly.sources, macro_replacements: response.assembly.macro_replacements, parameters: response.assembly.parameters }} />
    </details>}
    <div className="st-actions"><button type="button" className="button primary" disabled={blocked || !allAcked} onClick={() => controller.applyArrangement(acks)}>{preview.operation === 'adopt' ? '接续这些材料' : preview.director_request_id ? '用导演这次的建议' : '用这个设置'}</button><button type="button" className="text-button" disabled={blocked} onClick={() => controller.clearApplyPreview()}>先不接续</button></div>
  </section>;
}

export { markedPrivate } from './model.js';

export { AUDIENCES };
