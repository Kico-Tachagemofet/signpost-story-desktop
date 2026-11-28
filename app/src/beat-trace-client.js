import { effectiveEvents } from './events.js';

export const traceSections = Object.freeze([
  ['prompt', '实际提示词'], ['memory', '记忆读取'], ['director', '本拍导演安排'],
]);

export function traceScope(state) {
  return { game_id: state.game?.game_id || null, branch_id: state.game?.branch_id || null };
}

export function sameTraceScope(left, right) {
  return Boolean(left?.game_id && left.game_id === right?.game_id && left.branch_id === right?.branch_id);
}

export async function loadBeatTrace(client, eventId, { signal } = {}) {
  const initial = client.getSnapshot(), scope = traceScope(initial), epoch = client.epoch;
  if (!scope.game_id || !scope.branch_id || !eventId) throw new Error('先打开一份手札，再从正文右上角选择要查看的一拍。');
  const query = new URLSearchParams({ ...scope, event_id: eventId });
  const result = await client.request(`/view/beat-trace?${query}`, undefined, { signal, endpoint: initial.endpoint });
  if (signal?.aborted || epoch !== client.epoch || !sameTraceScope(scope, traceScope(client.getSnapshot()))) return null;
  if (result?.schema !== 'beat-trace/1' || !sameTraceScope(scope, result.scope) || result.beat?.event_id !== eventId)
    throw new Error('返回记录与所选正文不一致，请重新读取这一拍。');
  return result;
}

export function sectionText(section, messages = []) {
  if (typeof section?.text === 'string') return section.text;
  const content = messages[section?.message_index]?.content;
  if (typeof content !== 'string' || !Number.isInteger(section?.start) || !Number.isInteger(section?.end)) return null;
  return Array.from(content).slice(section.start, section.end).join('');
}

// Every character in an actual message belongs to exactly one composition row.
// Whole-message fallbacks remain an original-text entry, not another ingredient.
export function promptComposition(prompt = {}) {
  const messages = Array.isArray(prompt.messages) ? prompt.messages : [];
  if (!prompt.available || messages.some(message => typeof message.content !== 'string'))
    return { available: false, total: null, groups: [] };
  const sources = Array.isArray(prompt.sources) ? prompt.sources : [];
  const sections = Array.isArray(prompt.sections) ? prompt.sections : [];
  const groups = new Map();
  const roleNames = { system: '系统规则', user: '本次输入', assistant: '先前答复', tool: '补读结果' };
  let total = 0;
  messages.forEach((message, messageIndex) => {
    const characters = Array.from(message.content), length = characters.length;
    total += length;
    const located = sections.flatMap((section, index) => {
      if (section.kind === 'whole_message' || section.message_index !== messageIndex
        || !Number.isInteger(section.start) || !Number.isInteger(section.end)
        || section.start < 0 || section.end <= section.start || section.end > length
        || !(section.source_status === 'recorded' || section.source_id && section.source_status !== 'not_recorded')) return [];
      const source = sources.find(item => (item.source_id || item.id) === section.source_id
        && (section.revision == null || item.revision === section.revision)) || {};
      const name = section.name || source.name || section.source_name || '已记录来源';
      return [{ section, index, source, name,
        id: JSON.stringify(['source', section.source_id || name, section.revision ?? source.revision ?? null]) }];
    });
    const boundaries = [...new Set([0, length, ...located.flatMap(item => [item.section.start, item.section.end])])].sort((a, b) => a - b);
    for (let i = 0; i < boundaries.length - 1; i++) {
      const start = boundaries[i], end = boundaries[i + 1];
      if (end === start) continue;
      const matches = located.filter(item => item.section.start <= start && item.section.end >= end);
      const owners = new Set(matches.map(item => item.id));
      const known = owners.size === 1 ? matches[0] : null;
      const id = known?.id || JSON.stringify(['unclassified', message.role || 'message']);
      if (!groups.has(id)) groups.set(id, known ? {
        id, name: known.name, sourceName: known.source.name || known.section.source_name || known.name,
        purpose: known.section.purpose || '本次实际发送且已记录位置的来源原文。',
        revision: known.section.revision ?? known.source.revision,
        origin: known.section.origin || known.source.origin || known.section.source_description?.origin,
        unclassified: false, characterCount: 0, segments: [],
      } : {
        id, name: `${roleNames[message.role] || '实际消息'} · 未细分`, sourceName: '细分来源当时未记录',
        purpose: '实际消息中尚不能可靠归到某一来源的文字，保留原文查看。',
        unclassified: true, characterCount: 0, segments: [],
      });
      const group = groups.get(id), previous = group.segments.at(-1);
      group.characterCount += end - start;
      if (!known && owners.size > 1) group.overlap = true;
      // Adjacent ranges from the same source form one exact, copyable excerpt.
      if (previous?.message_index === messageIndex && previous.end === start) {
        previous.end = end;
        previous.text += characters.slice(start, end).join('');
      } else group.segments.push({ message_index: messageIndex, role: message.role, start, end, text: characters.slice(start, end).join('') });
    }
  });
  return { available: true, total, groups: [...groups.values()] };
}

export function directorMaterialState(prompt, key, actualValue) {
  if (actualValue != null) return 'used';
  const packet = prompt?.input_packet;
  return packet && Object.hasOwn(packet, key) && packet[key] === null ? 'absent' : 'not_recorded';
}

export const queryStateName = state => ({
  not_run: '本次未运行额外检索', no_candidates: '没有需要额外检索的候选', cache_hit: '使用已有查询缓存',
  queried: '本次已发出向量查询', degraded: '检索降级，保留已有材料', cancelled: '本次查询已取消',
  reused_input_packet: '复用原请求的已保存输入', not_recorded: '查询细节当时未记录',
})[state] || '查询细节当时未记录';

export const directorStatusName = status => ({
  queued: '已提出', running: '处理中', answered: '已答复', failed: '处理失败', invalid_output: '回复格式不正确',
  insufficient_context: '仍需材料', awaiting_main_director: '等待主导演配置', cancelled: '已取消',
  outcome_unknown: '原结果尚未确认', interrupted: '已中断', save_pending: '本地保存待确认',
  stale: '原目标已失效', continued_without_direction: '已无指导继续',
})[status] || status || '状态当时未记录';

export function currentDirectorWork(state) {
  const names = {
    'director.request_saved': '问题已提出', 'director.task_opened': '导演任务已开启',
    'director.read_result': '补读结果已记录', 'director.task_recorded': '导演处理已有结果',
    'director.notes_changed': '笔记采用结果', 'director.guidance_changed': '指导采用结果',
    'director.probe_recorded': '正文检查结果', 'director.request_closed': '导演请求已收束',
  };
  return effectiveEvents(state.events || []).filter(event => names[event.type]).slice(-24).map(event => {
    const value = event.payload || {}, request = value.user_request_body;
    const reasons = Array.isArray(value.reasons) ? value.reasons.map(row => typeof row === 'string' ? row : row.text || row.kind).filter(Boolean) : [];
    const detail = request?.text || value.question || (typeof value.issue === 'string' ? value.issue : value.issue?.question || value.issue?.detail)
      || value.reply?.text || value.chat_reply?.text || value.detail || value.reason
      || (event.type === 'director.read_result' && Number.isFinite(value.coverage?.requested)
        ? `已返回 ${value.coverage.requested} 项资料操作${Number.isFinite(value.coverage.read) ? `，其中 ${value.coverage.read} 段文字已实际读取` : ''}。` : '')
      || (event.type === 'director.guidance_changed' ? { replace: '新指导已采用', keep: '保留原指导', clear: '原指导已清除' }[value.action] : '')
      || reasons.join('；') || '';
    return { event_id: event.event_id, seq: event.seq, ts: event.ts || event.created_at, name: names[event.type],
      task_id: value.task_id || null, beat_id: event.beat_id || value.beat_id || null, status: value.status || '',
      detail: typeof detail === 'string' ? detail : '', record: value };
  });
}

