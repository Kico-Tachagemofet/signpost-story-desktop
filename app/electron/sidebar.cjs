'use strict';

// The Host owns randomness, records and context. IPC forwards bounded references.
const crypto = require('node:crypto');
const ID = /^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$/;
const TOOLS = new Set(['tarot', 'supplement', 'astro', 'wordcards', 'yijing', 'jiaobei', 'lenormand']);
const PACKAGES = new Set(['method', 'meanings']);
const clone = value => JSON.parse(JSON.stringify(value));
const isObject = value => value !== null && typeof value === 'object' && !Array.isArray(value);
const PUBLIC_ERRORS = {
  VALIDATION: '请检查这一笔的内容。', NO_GAME: '先打开一局，再选择带入去向。',
  SPIRIT_PACKET_INCOMPLETE: '完整包还缺少工具结果，请查看右页的缺项。', PACKET_INCOMPLETE: '完整包还缺少工具结果，请查看右页的缺项。',
  SPIRIT_SOURCE_CONFIG: '本地通道资料需要检查，可在解读与资料中重新选择。',
  CHANNEL_SEALED: '通道已封存，请检查资料后恢复。', SPIRIT_CHANNEL_SEALED: '通道已封存，请检查资料后恢复。',
  SIDEBAR_CONTEXT_CHANGED: '手札或场景已变化，请核对当前目标再带入。', CONTEXT_CHANGED: '手札或场景已变化，请重新确认这一轮。',
  SPIRIT_CONTEXT_CHANGED: '手札或场景已变化，请核对当前目标再继续。',
  SPIRIT_REQUEST_REUSED: '这次请求已用于另一份内容，请重新发起。',
  READING_MATERIALS: '请核对已有材料的原始格式与来源；解读不要求补齐所有工具。',
  SPIRIT_REPORT_UNKNOWN: '这份人工原话不属于所选对象或会话，请从原记录打开。',
  SPIRIT_SUBJECT_UNKNOWN: '请选择已有真实来源的对象；旧记录保留原对象。',
  SPIRIT_SUBJECT_MISMATCH: '所选对象与实际来源不一致，请核对同伴。',
  SPIRIT_SUBJECT_UNBOUND: '这个符号对象还没有本局角色绑定；原话已留档，可选择当前队伍里的实际对象记录。',
  SPIRIT_PROFILE_UNAVAILABLE: '此对象可接人工转述；尚未配置它自己的符号通道。',
  COMPANION_DECISION_BINDING: '这份原话不对应所选同伴当前等待的决定，请核对明确锚点。',
  SPIRIT_TOOL_UNAVAILABLE: '这项工具的本地资料尚未就绪，请在解读与资料里检查通道。',
  SPIRIT_BINDING_VERSION_CONFLICT: '对象绑定已经变化，请保留选择后重新读取。',
  SPIRIT_WORDCARDS_VERSION_CONFLICT: '字卡已有新版本，请保留草稿后重新读取。',
  SPIRIT_WORDCARDS_INVALID: '字卡池需要至少三张不重复的非空字卡。',
  SPIRIT_WORDCARDS_UNAVAILABLE: '当前资料适配器尚未提供字卡编辑。',
  SPIRIT_SETTINGS_WRITE_PENDING: '原设置结果待确认，请保留原内容和编号并完成原操作。',
  SOURCE_STALE: '这一轮的来源已经变化，请从当前记录重新打开。',
  REQUEST_REUSED: '这次请求已用于另一份内容，请重新发起。',
  SUBSCRIPTION_OFF: '先打开这份资料的 GitHub 订阅，再检查更新。',
  SUBSCRIPTION_DISABLED: '先打开这份资料的 GitHub 订阅，再检查更新。',
  PACKAGE_INVALID: '这份资料未通过完整性检查，仍保留当前版本。',
};
function fail(code, detail) { throw Object.assign(new Error(detail), { code, publicDetail: detail }); }
function object(value, message = '请提供操作内容') { if (!isObject(value)) fail('VALIDATION', message); return value; }
function id(value, field = '标识', optional = false) {
  if (optional && value == null) return null;
  if (typeof value !== 'string' || !ID.test(value) || value.includes('..')) fail('VALIDATION', field + '需要检查');
  return value;
}
function text(value, fallback = '', maximum = 64000) {
  if (value == null) return fallback;
  if (typeof value !== 'string' || value.length > maximum || value.includes('\0')) fail('VALIDATION', '文字内容需要检查');
  return value;
}
function subject(input) { return id(input.subject_id ?? input.subject?.subject_id ?? 'leon', '对象'); }
function reference(input, { drawRequired = false } = {}) {
  object(input); const result = { subject_id: subject(input) };
  for (const key of ['sidebar_session_id', 'draw_id', 'thread_id', 'turn_id', 'note_id']) if (input[key] != null) result[key] = id(input[key], key);
  if (drawRequired && !result.draw_id) fail('VALIDATION', '请提供抽取记录');
  return result;
}
function scope(input) {
  const result = {};
  if (input.anchored_field != null) result.anchored_field = id(input.anchored_field, '原决定');
  for (const key of ['game_id', 'branch_id']) if (input[key] != null) result[key] = id(input[key], '游戏目标');
  if (Object.hasOwn(input, 'expected_scene_id')) result.expected_scene_id = id(input.expected_scene_id, '场景', true);
  if (input.asked_at != null) {
    const at = object(input.asked_at);
    if (!Number.isInteger(at.at_seq) || at.at_seq < 0) fail('VALIDATION', '原问时点需要检查');
    result.asked_at = { ask_id: id(at.ask_id, '问题标识', true), beat_id: id(at.beat_id, '拍标识', true), at_seq: at.at_seq };
  }
  return result;
}
function packageName(value) { if (!PACKAGES.has(value)) fail('VALIDATION', '请选择方法包或牌意包'); return value; }

async function createSidebar({ manager, clipboard, chooseDirectory = null, saveExport = null }) {
  const sessions = new Set(), pending = new Map(), closing = new Map(), imports = new Map();
  let shuttingDown = false;
  function available(subjectId) { if (shuttingDown || closing.has(subjectId)) fail('SIDEBAR_CLOSING', '正在收好这一页，请稍候。'); }
  function track(subjectId, operation) {
    if (!pending.has(subjectId)) pending.set(subjectId, new Set());
    const promise = Promise.resolve().then(operation).finally(() => pending.get(subjectId)?.delete(promise));
    pending.get(subjectId).add(promise); return promise;
  }
  async function request(route, body, timeoutMs = 15000) {
    if (shuttingDown && route !== '/spirit/sessions/close') fail('SIDEBAR_CLOSING', '正在收好这一页，请稍候。');
    try { return clone(await manager.request(route, body === undefined ? { timeoutMs } : { method: 'POST', body, timeoutMs })); }
    catch (error) {
      if (!error.publicDetail) error.publicDetail = PUBLIC_ERRORS[error.code] || '这一笔暂未完成（' + (error.code || '连接中断') + '），原有记录仍保留。';
      throw error;
    }
  }
  async function closeSession(input) {
    const data = typeof input === 'string' ? { subject_id: id(input, '对象') } : reference(input);
    if (closing.has(data.subject_id)) return closing.get(data.subject_id);
    const promise = Promise.resolve().then(async () => {
      await Promise.allSettled([...(pending.get(data.subject_id) || [])]);
      const value = await request('/spirit/sessions/close', data); sessions.delete(data.subject_id); return value;
    }).finally(() => closing.delete(data.subject_id));
    closing.set(data.subject_id, promise); return promise;
  }
  return {
    status() { return request('/spirit/status'); },
    history(input = {}) { return request('/spirit/history?subject_id=' + encodeURIComponent(subject(object(input)))); },
    async openSession(input) {
      object(input); const source = input.subject ?? { subject_id: subject(input), display_name: subject(input) };
      const sid = id(source.subject_id, '对象'); const origin = input.origin ?? { kind: 'free' };
      available(sid);
      if (!['free', 'game_ask', 'human_report'].includes(origin.kind)) fail('VALIDATION', '会话来源需要检查');
      const value = await request('/spirit/sessions/open', { subject: { subject_id: sid, display_name: text(source.display_name, sid, 256) },
        ...(input.actor_id != null ? { actor_id: id(input.actor_id, '同伴') } : {}), ...scope(input), origin: { kind: origin.kind } });
      sessions.add(sid); return value;
    },
    closeSession,
    draw(input) {
      object(input); const tool = input.tool ?? 'tarot';
      available(subject(input));
      if (!TOOLS.has(tool)) fail('VALIDATION', '请选择已接入的抽取工具');
      const body = { ...reference(input), ...scope(input), tool, question: text(input.question), situation: text(input.situation, null),
        ask_ref: id(input.ask_ref, '问题标识', true), follow_up_of: id(input.follow_up_of, '原抽取标识', true), request_id: id(input.request_id, '请求标识') };
      if (Object.hasOwn(input, 'preset')) {
        const selected = object(input.preset);
        if (tool !== 'tarot' || Object.hasOwn(input, 'preset_id') || Object.keys(selected).sort().join('/') !== 'hash/id/version'
          || typeof selected.id !== 'string' || !/^[A-Za-z0-9][A-Za-z0-9_.-]{0,95}$/.test(selected.id) || selected.id.includes('..')
          || !Number.isInteger(selected.version) || selected.version < 1 || selected.version > 2048
          || typeof selected.hash !== 'string' || !/^[a-f0-9]{64}$/.test(selected.hash)) fail('SPREAD_INVALID', '请重新选择本机牌阵。');
        body.preset = { id: selected.id, version: selected.version, hash: selected.hash };
      } else if (Object.hasOwn(input, 'preset_id')) {
        if (tool !== 'tarot' || input.preset_id !== 'lite_six') fail('SPREAD_INVALID', '请从本机牌阵库选择完整版本。');
        body.preset_id = 'lite_six';
      }
      return track(body.subject_id, () => request('/spirit/draw', body));
    },
    note(input) {
      object(input); available(subject(input));
      if (input.source_kind != null && input.source_kind !== 'human_report') fail('VALIDATION', '笔记来源需要检查');
      return request('/spirit/note', { ...reference(input), ...scope(input),
        ...(input.actor_id != null ? { actor_id: id(input.actor_id, '同伴') } : {}),
        ...(input.source_kind ? { source_kind: input.source_kind } : {}),
        ...(input.anchored_field != null ? { anchored_field: id(input.anchored_field, '决定') } : {}),
        text: text(input.text, '', 16000), request_id: id(input.request_id ?? 'note-' + crypto.randomUUID()) });
    },
    packet(input = {}) { return request('/spirit/packet', reference(input)); },
    async copy(input) { const value = await request('/spirit/copy', reference(input)); return value.text; },
    async export(input) {
      const value = await request('/spirit/export', reference(input));
      return saveExport ? saveExport({ text: value.text, filename: value.filename }) : value;
    },
    allowedInto(sentence) {
      if (typeof sentence !== 'string') fail('VALIDATION', '请提供带入文字');
      return text(sentence).trim() ? ['constraint', 'record'] : ['record'];
    },
    import(input) {
      object(input);
      available(subject(input));
      if (!['constraint', 'record'].includes(input.into)) fail('VALIDATION', '请选择本场或只留记录');
      const sentence = text(input.sentence);
      if (input.into === 'constraint' && !sentence.trim()) fail('VALIDATION', '写一句再带入本场，或选择只留记录。');
      const ref = reference(input);
      if (Boolean(ref.draw_id) === Boolean(ref.note_id) || (ref.note_id && (ref.thread_id || ref.turn_id))) fail('VALIDATION', '请选择一份真实原话或符号来源');
      const body = { ...ref, ...scope(input), into: input.into,
        sentence, import_request_id: id(input.import_request_id), ask_id: id(input.ask_id, '问题标识', true) };
      const signature = JSON.stringify(body), prior = imports.get(body.import_request_id);
      if (prior && prior.signature !== signature) fail('SIDEBAR_IMPORT_REUSED', '这次带入已用于另一份内容，请重新发起。');
      const item = prior || { signature, promise: null, receipt: null };
      if (!prior) imports.set(body.import_request_id, item);
      if (item.receipt) return Promise.resolve(clone(item.receipt));
      if (item.promise) return item.promise.then(clone);
      item.promise = track(body.subject_id, async () => {
        item.receipt = await request('/spirit/import', body); return item.receipt;
      }).finally(() => { item.promise = null; });
      return item.promise.then(clone);
    },
    read(input) {
      object(input);
      if (input.context_mode != null && !['game', 'free'].includes(input.context_mode)) fail('VALIDATION', '请选择本场或自由解读');
      return request('/spirit/readings', { ...reference(input, { drawRequired: true }), ...scope(input),
        ...(input.context_mode ? { context_mode: input.context_mode } : {}),
        question: text(input.question, null), context_note: text(input.context_note, ''), message: text(input.message, ''), request_id: id(input.request_id) }, 30000);
    },
    readStatus(input) { const job = typeof input === 'string' ? input : object(input).job_id; return request('/spirit/readings/' + encodeURIComponent(id(job))); },
    probe(input) {
      object(input);
      if (Object.keys(input).some(key => !['request_id', 'configuration_sha'].includes(key)) || !/^[a-f0-9]{64}$/.test(input.configuration_sha || '')) fail('VALIDATION', '请从已保存的解读用途发起测试。');
      return request('/model/probes', { request_id: id(input.request_id), purpose: 'reading', configuration_sha: input.configuration_sha }, 135000);
    },
    cancelReading(input) { const job = typeof input === 'string' ? input : object(input).job_id; return request('/spirit/readings/' + encodeURIComponent(id(job)) + '/cancel', {}); },
    revalidateReading(input) { const job = typeof input === 'string' ? input : object(input).job_id; return request('/spirit/readings/' + encodeURIComponent(id(job)) + '/revalidate', {}, 30000); },
    bindSubject(input) {
      object(input);
      if (!Number.isSafeInteger(input.expected_revision) || input.expected_revision < 0) fail('VALIDATION', '请先读取实际绑定版本');
      return request('/spirit/subjects/bind', { request_id: id(input.request_id), subject_id: id(input.subject_id),
        actor_id: id(input.actor_id), ...scope(input), expected_revision: input.expected_revision }, 30000);
    },
    wordcards(input = {}) { object(input); return request('/spirit/wordcards?subject_id=' + encodeURIComponent(subject(input))); },
    saveWordcards(input) {
      object(input);
      if (!Number.isSafeInteger(input.expected_revision) || input.expected_revision < 0 || !Array.isArray(input.cards)) fail('VALIDATION', '请保留字卡列表并读取实际版本');
      return request('/spirit/wordcards', { request_id: id(input.request_id), subject_id: id(input.subject_id),
        expected_revision: input.expected_revision, cards: input.cards.map(card => {
          if (typeof card !== 'string') fail('VALIDATION', '每张字卡必须是原始文字');
          return text(card, '', 64000);
        }) }, 30000);
    },
    settings(input) {
      object(input); const body = {};
      if (input.sources !== undefined) { const source = object(input.sources); body.sources = { profile_dir: source.profile_dir == null ? null : text(source.profile_dir, '', 4096) }; }
      if (input.reading !== undefined) { const reading = object(input.reading); body.reading = reading.provider ? { provider: id(reading.provider), model: text(reading.model, null, 200) } : {}; }
      return request('/spirit/settings', body, 30000);
    },
    channel(input) {
      if (!['HELD', 'SEALED'].includes(object(input).state)) fail('VALIDATION', '请选择通道状态');
      return request('/spirit/channel', { state: input.state });
    },
    packagesConfig(input) {
      object(input); const body = {};
      if (input.meanings_enabled !== undefined) {
        if (typeof input.meanings_enabled !== 'boolean') fail('VALIDATION', '请选择牌意包开关');
        body.meanings_enabled = input.meanings_enabled;
      }
      if (input.packages !== undefined) {
        object(input.packages); body.packages = {};
        for (const [name, data] of Object.entries(input.packages)) {
          packageName(name); object(data); const out = {};
          if (data.enabled !== undefined) { if (typeof data.enabled !== 'boolean') fail('VALIDATION', '请选择订阅开关'); out.enabled = data.enabled; }
          if (data.repository !== undefined) out.repository = text(data.repository, '', 256);
          if (data.ref !== undefined) out.ref = text(data.ref, 'master', 128);
          body.packages[name] = out;
        }
      }
      return request('/spirit/packages/configure', body);
    },
    packagesUpdate(input) { object(input); return request('/spirit/packages/update', { package: packageName(input.package), request_id: id(input.request_id) }, 120000); },
    packagesRollback(input) { object(input); return request('/spirit/packages/rollback', { package: packageName(input.package), version_id: id(input.version_id), request_id: id(input.request_id) }, 30000); },
    packagesInstall(input) { object(input); return request('/spirit/packages/install-local', { package: packageName(input.package), directory: text(input.directory, '', 4096) }, 30000); },
    async chooseDirectory(input) {
      const kind = typeof input === 'string' ? input : object(input).kind;
      if (!['profile', 'method', 'meanings'].includes(kind)) fail('VALIDATION', '请选择资料类型');
      return chooseDirectory ? chooseDirectory(kind) : { cancelled: true };
    },
    writeText(value) { clipboard.writeText(text(value, '', 2097152)); return { ok: true }; },
    async shutdown() {
      shuttingDown = true;
      if (manager.status?.status !== 'ready') return;
      const results = await Promise.allSettled([...sessions].map(subject_id => closeSession({ subject_id })));
      if (results.some(result => result.status === 'rejected')) fail('SIDEBAR_CLOSE_FAILED', '部分记录将在下次打开时恢复。');
    },
  };
}

module.exports = { createSidebar };

