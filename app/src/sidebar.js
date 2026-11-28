import { deriveSession, stopReasons } from './events.js';
import { requestId } from './client.js';

export const sidebarSubject = { subject_id: 'leon', display_name: 'Leon' };
export const litePositions = ['我的状态（他视角下的我）', '他的状态', '当前语境', '他的态度', '态度的原因', '他想说的'];
export const spiritTools = [
  { id: 'tarot', label: '塔罗六位', caption: '六个位置' },
  { id: 'supplement', label: '奇迹补牌', caption: '对应最新主牌' },
  { id: 'astro', label: '占星骰子', caption: '行星 · 星座 · 宫位' },
  { id: 'wordcards', label: '字卡', caption: '本地对象牌库' },
  { id: 'yijing', label: '易经', caption: '本卦 · 变爻 · 之卦' },
  { id: 'jiaobei', label: '筊杯', caption: '可选' },
  { id: 'lenormand', label: '雷诺曼', caption: '可选' },
];
export const spiritToolShortLabels = {
  tarot: '塔罗', supplement: '补牌', astro: '星骰', wordcards: '字卡', yijing: '易经', jiaobei: '茭杯', lenormand: '雷诺曼',
};
export const spiritLocationNames = {
  dragons_rest: '巨龙憩所',
  drowned_sailors: '溺亡水手滩',
  seagrow_caves: '海藻洞窟',
  cursed_shipwreck: '诅咒沉船',
  clifftop: '崖顶观星台',
};
export const toolLabel = id => spiritTools.find(tool => tool.id === id)?.label || id;
export const readingIsActive = value => ['queued', 'running'].includes(value?.status);

const SELECTED_TOOLS_PREFIX = 'chaohen.spirit.selectedTools.';
const normalizeSelectedTools = list => Array.isArray(list)
  ? spiritTools.filter(tool => list.includes(tool.id)).map(tool => tool.id)
  : [];

export function loadSelectedSpiritTools(subjectId = 'default') {
  try {
    const store = typeof globalThis !== 'undefined' ? globalThis.localStorage : null;
    if (!store || typeof store.getItem !== 'function') return ['tarot'];
    const keys = [
      subjectId ? `${SELECTED_TOOLS_PREFIX}${subjectId}` : '',
      `${SELECTED_TOOLS_PREFIX}default`,
    ].filter(Boolean);
    for (const key of keys) {
      const raw = store.getItem(key);
      if (!raw) continue;
      const normalized = normalizeSelectedTools(JSON.parse(raw));
      if (normalized.length) return normalized;
    }
  } catch { /* ignore unavailable or malformed localStorage */ }
  return ['tarot'];
}

export function saveSelectedSpiritTools(subjectId, tools) {
  const normalized = normalizeSelectedTools(tools);
  if (!normalized.length) return normalized;
  try {
    const store = typeof globalThis !== 'undefined' ? globalThis.localStorage : null;
    if (store && typeof store.setItem === 'function') {
      const serialized = JSON.stringify(normalized);
      if (subjectId) store.setItem(`${SELECTED_TOOLS_PREFIX}${subjectId}`, serialized);
      store.setItem(`${SELECTED_TOOLS_PREFIX}default`, serialized);
    }
  } catch { /* ignore unavailable localStorage */ }
  return normalized;
}

export function resolveLocationLabel(locationId, locationName = '') {
  if (typeof locationName === 'string' && locationName.trim()) return locationName.trim();
  if (locationId && spiritLocationNames[locationId]) return spiritLocationNames[locationId];
  if (typeof locationId === 'string' && locationId.trim() && !/^[a-z0-9_-]+$/i.test(locationId.trim())) return locationId.trim();
  return '当前场景';
}

export function formatSpiritQuestion(raw) {
  if (typeof raw !== 'string' || !raw.trim()) return '自由提问';
  const trimmed = raw.trim();
  const autoMatch = trimmed.match(/^([^\n，,]+)[，,]\s*(?:这一拍停在：([^\n]*)|刚上岸)。?\s*\n这件事上[，,]?\s*(.+)$/s);
  if (autoMatch) {
    const place = resolveLocationLabel(autoMatch[1].trim(), '');
    const stopPart = (autoMatch[2] || '').trim();
    const rest = autoMatch[3].trim();
    const decisionMatch = stopPart.match(/^等你转述他的决定：(.+?)[。.]?$/);
    if (decisionMatch) return `在「${place}」（${decisionMatch[1].trim()}）这件事上，${rest}`;
    return `在「${place}」眼下这件事上，${rest}`;
  }
  return trimmed
    .replace(/\b(dragons_rest|drowned_sailors|seagrow_caves|cursed_shipwreck|clifftop)\b/g, id => spiritLocationNames[id] || id)
    .replace(/这一拍停在：留在这里，等你落笔：本轮已结算，等你阅读后继续。?/g, '本轮刚结算完')
    .replace(/留在这里，等你落笔：本轮已结算，等你阅读后继续/g, '本轮刚结算完，等你下一步行动');
}

export function drawSubjectFor(subject, status) {
  const sourceId = subject?.draw_subject_id || subject?.subject_id;
  const profile = status?.response_subjects?.find(row => row.subject_id === sourceId && row.source_kind === 'configured_profile');
  return { subject_id: sourceId, display_name: profile?.display_name || subject?.display_name || sourceId };
}

export function symbolDrawBlock({ ready, loading, busy, stopped, sealed, subject, channel, available }) {
  if (!ready) return '本地工具尚未连接，连接恢复后可抽取。';
  if (loading) return '正在读取工具和记录，请稍候。';
  if (busy) return '正在处理这一组选择，请等当前操作完成。';
  if (sealed) return channel?.detail || channel?.error || '通道已封存，请先在“对象与字卡”中检查并恢复。';
  if (!subject?.can_draw) return subject?.draw_reason || '这个回应对象还没有绑定自己的符号资料，请先在“对象与字卡”中设置。';
  if (stopped) return '上次抽取已停住；结果保留，另开一页后再抽取。';
  if (Array.isArray(available) && available.length && available.every(row => row.available === false)) return available.find(row => row.reason)?.reason || '本地符号资料尚未就绪，请打开“对象与字卡”检查。';
  return '';
}

export function symbolResultGroups(entries) {
  return spiritTools.map(tool => ({ ...tool, entries: entries.filter(entry => entry.kind === 'draw' && !entry.group.is_packet && entry.group.items?.some(item => item.tool === tool.id)) }))
    .filter(group => group.entries.length);
}

export const unfinishedDrawBatch = batch => batch?.items?.some(item => ['pending', 'unknown'].includes(item.phase)) ? batch : null;

// These errors are returned before draw.started; a missing reply keeps the original request instead.
export const drawWasRejected = failure => ['VALIDATION', 'SPIRIT_SESSION_UNKNOWN', 'SPIRIT_SESSION_STOPPED',
  'SPIRIT_PROFILE_UNAVAILABLE', 'SPIRIT_TOOL_UNKNOWN', 'SPIRIT_TOOL_UNAVAILABLE', 'SPIRIT_SUBJECT_UNKNOWN',
  'SPIRIT_SUBJECT_MISMATCH', 'SPIRIT_REQUEST_REUSED', 'SIDEBAR_CLOSING'].includes(failure?.code);

export function sidebarImportBlock(state) {
  if (!state.game) return '先打开一份手札，再选择作用角色和场景。';
  if (state.readOnly) return '当前是只读回看，切回可继续的手札后才能带入。';
  if (state.endpoint?.status !== 'ready' || !state.connected) return '手札连接尚未恢复，内容仍保留。';
  if (state.loading || state.recovery || state.openFailure) return '手札正在读取或恢复，完成后可带入。';
  if (state.call || state.submitting) return '当前正文正在生成或提交，完成后再带入下一次新叙述。';
  if (state.sidebarImporting) return '正在完成上一份带入，请稍候。';
  return '';
}

export function importActorBinding(source, status, target) {
  if (!target?.game_id) return null;
  const rows = status?.response_subjects || [];
  if (source?.actor_id && source.game_id === target.game_id) return { actor_id: source.actor_id, actor_label: source.display_name || source.actor_id, game_id: source.game_id };
  const profile = rows.find(row => row.source_kind === 'configured_profile' && row.subject_id === (source?.draw_subject_id || source?.subject_id));
  const binding = source?.binding || profile?.binding;
  if (!binding || binding.game_id !== target.game_id || binding.branch_id && binding.branch_id !== target.branch_id) return null;
  return { ...binding, actor_label: source?.actor_label || profile?.actor_label || binding.actor_label || rows.find(row => row.actor_id === binding.actor_id && row.game_id === target.game_id)?.display_name || binding.actor_id };
}

// Import uses only the completed answer; technical analysis is never a fallback.
export function answerText(turn) {
  if (!turn || turn.status !== 'completed') return '';
  if (typeof turn.answer_text === 'string' && turn.answer_text.trim()) return turn.answer_text.trim();
  if (turn.answer && typeof turn.answer === 'object') {
    const parts = [['attitude', '态度'], ['action', '行动'], ['speech', '说什么']]
      .filter(([key]) => typeof turn.answer[key] === 'string' && turn.answer[key].trim())
      .map(([key, label]) => `${label}：${turn.answer[key].trim()}`).join('\n');
    if (parts) return parts;
  }
  return typeof turn.natural_answer === 'string' ? turn.natural_answer.trim() : '';
}

export function readingUsage(turns = []) {
  return turns.reduce((sum, turn) => ({ calls: sum.calls + (turn.usage ? 1 : 0),
    input: sum.input + (Number(turn.usage?.input_tokens) || 0), output: sum.output + (Number(turn.usage?.output_tokens) || 0) }), { calls: 0, input: 0, output: 0 });
}

export function historyEntries(history) {
  return [...(history?.groups || []).map(group => ({ kind: 'draw', group, askedAt: group.asked_at,
    receipts: (group.receipts || []).map(value => value.receipt ? value : ({ receipt: value,
      into: value.into || (value.constraint_id ? 'constraint' : 'record'),
      sentence: value.sentence || (typeof value.content === 'string' ? value.content : [value.content?.attitude, value.content?.wants].filter(Boolean).join('；')) })), ts: group.created_at })),
    ...(history?.notes || []).map(entry => ({ kind: 'note', entry, text: entry.text, ts: entry.ts }))]
    .sort((a, b) => String(a.ts || '').localeCompare(String(b.ts || '')));
}

export function sidebarError(value) {
  const error = value?.error ?? value;
  return value?.detail || (typeof error === 'string' ? error : error?.detail || error?.message) || '这一页暂未完成，请再试一次。';
}

export function checked(value) {
  if (value?.ok === false) throw Object.assign(new Error(sidebarError(value)), {
    code: typeof value.error === 'string' ? value.error : value.error?.code || value.code,
    status: value.status,
  });
  return value;
}

export function gameTarget(state) {
  if (!state.game) return null;
  const effective = deriveSession(state.events || []).effective;
  const boundary = effective.findLast(event => ['scene.entered', 'scene.left'].includes(event.type));
  const sceneId = boundary ? boundary.type === 'scene.entered' ? boundary.scene_id || boundary.payload?.scene_id || null : null
    : state.game.scene?.scene_id || state.game.state_slice?.presence?.scene_id || null;
  return { game_id: state.game.game_id, branch_id: state.game.branch_id || 'main', expected_scene_id: sceneId };
}

export function askContext(state, narration = null, options = {}) {
  const projection = deriveSession(state.events || []);
  const beat = narration || projection.latestNarration;
  const scene = projection.effective.findLast(event => event.type === 'scene.entered' && (!narration || event.seq <= narration.seq));
  const location = scene?.payload?.location_id || state.game?.scene?.location_id || state.game?.state_slice?.presence?.location_id;
  const explicitLocationName = scene?.payload?.location_name || state.game?.scene?.location_name || state.game?.state_slice?.presence?.location_name || '';
  const placeLabel = resolveLocationLabel(location, explicitLocationName);
  const stop = beat?.payload?.stop;
  const rawReason = stop ? [stopReasons[stop.reason] || stop.reason, stop.detail || stop.slot?.summary].filter(Boolean).join('：') : '刚上岸';
  const cleanReason = !stop
    ? '刚上岸'
    : stop.reason === 'none'
      ? (/本轮已结算/.test(stop.detail || '') ? '本轮刚结算完，等你下一步行动' : (stop.detail || '等你下一步行动'))
      : (rawReason || '等你下一步行动');
  const humanSituation = `${placeLabel}，${cleanReason}。`;
  const decisionDetail = stop?.reason === 'his_big_decision' ? (stop.detail || stop.slot?.summary || '') : '';
  const humanQuestion = decisionDetail
    ? `在「${placeLabel}」（${decisionDetail}）这件事上，他的态度、可能的行动，以及想说什么？`
    : `在「${placeLabel}」眼下这件事上，他的态度、可能的行动，以及想说什么？`;
  const useHuman = options?.humanize === true || Boolean(explicitLocationName);
  const legacyReason = stop?.reason === 'none' ? cleanReason : rawReason;
  const situation = useHuman
    ? humanSituation
    : `${location || '当前地点尚未记录'}，${beat ? `这一拍停在：${legacyReason || '等你的输入'}` : legacyReason}。`;
  const question = useHuman
    ? humanQuestion
    : `${situation}\n这件事上他的态度、可能的行动，以及想说什么。`;
  const askId = `ask-${crypto.randomUUID()}`;
  return {
    ask_id: askId, situation, question,
    human_situation: humanSituation,
    human_question: humanQuestion,
    prose: typeof beat?.payload?.prose === 'string' ? beat.payload.prose : '',
    asked_at: { ask_id: askId, beat_id: beat?.beat_id || beat?.payload?.beat_id || null, at_seq: narration?.seq || state.cursor || 0 },
  };
}

export function decisionAskContext(state, decision) {
  if (!decision?.decision_id || !Number.isSafeInteger(decision.at_seq) || decision.at_seq > state.cursor) throw new Error('请先重新读取当前决定。');
  const askId = `ask-${crypto.randomUUID()}`;
  const summary = String(decision.summary || '').trim();
  const humanQuestion = summary ? `关于「${summary}」，他的态度、可能的行动，以及想说什么？` : '眼下这件事上，他的态度、可能的行动，以及想说什么？';
  return { ask_id: askId, situation: decision.summary, question: `${decision.summary}\n这件事上他的态度、可能的行动，以及想说什么。`,
    human_situation: decision.summary, human_question: humanQuestion,
    prose: '', anchored_field: decision.decision_id,
    asked_at: { ask_id: askId, beat_id: null, at_seq: decision.at_seq } };
}

export function constraintText(constraint) {
  const content = constraint?.content;
  if (typeof content === 'string') return content;
  return [content?.attitude, content?.wants].filter(Boolean).join('；');
}

export function historicalMaterial(id, state) {
  const fromView = (state.constraintHistory || []).find(item => item.constraint_id === id);
  if (fromView) return fromView;
  // Read-only games are not opened in the live host. Their immutable event is the source available here.
  if (state.readOnly) return state.events.find(event => event.type === 'constraint.activated' && event.payload?.constraint_id === id)?.payload || null;
  return null;
}

export async function copyDraw(host, draw) {
  const text = checked(await host.sidebar.copy(draw));
  if (typeof text !== 'string') throw new Error('复制内容暂未生成。');
  try {
    const result = await host.clipboard.writeText(text);
    return { copied: result?.ok === true, text };
  } catch { return { copied: false, text }; }
}

export class SidebarTransfer {
  constructor(host, { draw, askedAt = null, target, reading = null, assertCurrent = () => {} }, newId = requestId) {
    if (!draw?.subject?.subject_id) throw new Error('这份记录的原对象未知，请保留原来源。');
    this.host = host;
    this.draw = draw;
    this.askedAt = askedAt;
    this.target = target;
    this.assertCurrent = assertCurrent;
    this.reading = reading;
    this.newId = newId;
    this.pending = null;
    this.inFlight = null;
  }

  send({ into, sentence }) {
    if (this.inFlight) return this.inFlight;
    const text = sentence.trim();
    if (!['constraint', 'record'].includes(into) || (into === 'constraint' && !text)) return Promise.reject(new Error('写一句再带入，或选择只留记录。'));
    const fields = { subject_id: this.draw.subject.subject_id, sidebar_session_id: this.draw.sidebar_session_id,
      draw_id: this.draw.draw_id, into, sentence: text, asked_at: this.askedAt,
      ask_id: this.askedAt?.ask_id || null, ...this.target,
      ...(this.draw.anchored_field ? { anchored_field: this.draw.anchored_field } : {}),
      ...(this.reading ? { thread_id: this.reading.thread_id, turn_id: this.reading.turn_id } : {}) };
    const signature = JSON.stringify(fields);
    if (!this.pending || this.pending.signature !== signature) this.pending = { signature, payload: { ...fields, import_request_id: this.newId() } };
    const payload = this.pending.payload;
    this.inFlight = (async () => {
      this.assertCurrent();
      const allowed = checked(await this.host.sidebar.allowedInto(text));
      this.assertCurrent();
      if (!Array.isArray(allowed) || !allowed.includes(into)) throw new Error('写一句再带入，或选择只留记录。');
      const receipt = checked(await this.host.sidebar.import(payload));
      this.assertCurrent();
      this.pending = null;
      return receipt;
    })().finally(() => { this.inFlight = null; });
    return this.inFlight;
  }
}
