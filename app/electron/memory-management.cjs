'use strict';

// This closed namespace accepts data, never a renderer-selected route or path.
const METHODS = Object.freeze({ view: 'view', page: 'page', historyPreview: 'history.preview',
  historyImport: 'history.import', historyGroup: 'history.group', historyInherit: 'history.inherit',
  historySource: 'history.source', historyProcess: 'history.process', historyStatus: 'history.status',
  historyRecover: 'history.recover', factRevise: 'fact.revise', knowledgeDeclare: 'knowledge.declare', requestStatus: 'request.status' });
const CHANNELS = Object.freeze(Object.fromEntries(Object.keys(METHODS).map(name => [name,
  'host:memory-management:' + name.replace(/[A-Z]/g, value => '-' + value.toLowerCase())])));
const READS = Object.freeze(['view', 'page', 'historyGroup', 'historySource', 'historyStatus', 'requestStatus']);
const SCHEMA = Object.freeze({
  view: [[], []], page: [['page_id'], []], historyPreview: [['document'], []],
  historyImport: [['request_id', 'document', 'expected_digest', 'selected_group_ids'], ['allow_partial']],
  historyGroup: [['group_id'], []], historyInherit: [['request_id', 'selections'], []], historySource: [['page_id'], []],
  historyProcess: [['request_id', 'group_id', 'page_keys', 'confirm_model_use'], []],
  historyStatus: [[], ['job_id', 'original_request_id']], historyRecover: [['request_id', 'job_id'], []],
  factRevise: [['request_id', 'fact_ref', 'expected_fact_version', 'changes', 'reason', 'source_event_ids'], []],
  knowledgeDeclare: [['request_id', 'fact_ref', 'expected_fact_version', 'expected_knowledge_version', 'character', 'level', 'source_event_ids', 'basis'], ['attributed_to']],
  requestStatus: [['original_request_id'], []],
});
const PUBLIC_ERRORS = Object.freeze({
  VALIDATION: '管理请求需要重新读取后再提交。', MEMORY_SCOPE_CHANGED: '手札或分支已变化，请重新打开管理页。',
  HISTORY_SOURCE_CONFLICT: '同一原页有不同事实或知情版本，请为每条来源只选一版。',
  HISTORY_PAGE_SELECTION: '所选原页已变化，请重新读取历史组。', HISTORY_GROUP_MISSING: '本机缺少该历史组，请重新导入原件。',
  HISTORY_PREVIEW_CHANGED: '材料与预览不同，请重新预览。', HISTORY_PARTIAL_CONFIRM: '请核对无法导入的页，再明确选择可用资料。',
  HISTORY_MODEL_CONFIRM: '请确认处理所选页会调用记忆模型。', HISTORY_NOTHING_TO_PROCESS: '请选择尚未提取事实的原页。',
  HISTORY_JOB_UNKNOWN: '本分支没有这次历史处理记录。', HISTORY_RECOVERY_UNAVAILABLE: '没有可本地恢复的成功材料；不会自动重发。',
  HISTORY_TOO_LARGE: '历史材料超过4MiB，请分组选取。', HISTORY_FORMAT: '请选择支持的JSON历史导出。',
  HISTORY_REQUEST_CONFLICT: '原请求已经绑定其他材料，请查询原结果。', MEMORY_REQUEST_CONFLICT: '原请求已经绑定其他修订，请查询原结果。',
  MEMORY_FACT_CHANGED: '这条事实已变化，请重新读取后修订。', MEMORY_KNOWLEDGE_CHANGED: '人物知情状态已变化，请重新读取。',
  MEMORY_FACT_MISSING: '该事实在当前分支不可用。', MEMORY_SOURCE_CHANGED: '所选依据已撤回或不在本分支。',
  MEMORY_NO_MODEL: '请先在设置中配置记忆模型；原页会保留。', MEMORY_IN_PROGRESS: '已有记忆任务，请等它收好后再处理。',
  SCHEMA_AHEAD: '这份手札由较新版本保存，当前只能回看。', MODEL_OUTCOME_UNKNOWN: '原模型结果未知，可能已计费；请查询原请求。',
  MODEL_REQUEST_RECORDED: '原请求已有记录；查询不会重新调用模型。', LOCAL_MODEL_SETTINGS_PENDING: '本机设置或密钥仍待收好，本次未开始处理。',
});
const invalid = () => { throw Object.assign(new Error(PUBLIC_ERRORS.VALIDATION), { code: 'VALIDATION', publicDetail: PUBLIC_ERRORS.VALIDATION }); };
const object = value => { if (!value || typeof value !== 'object' || Array.isArray(value)) invalid(); return value; };
function exact(value, required, optional = []) {
  object(value); if (required.some(k => !Object.hasOwn(value, k)) || Object.keys(value).some(k => ![...required, ...optional].includes(k))) invalid();
  return value;
}
function text(value, limit = 256, empty = false) {
  if (typeof value !== 'string' || (!empty && !value.trim()) || value.length > limit || /[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]/.test(value)) invalid();
  return value;
}
function id(value) { text(value); if (/[\r\n\t]/.test(value)) invalid(); return value; }
function hex(value) { if (typeof value !== 'string' || !/^[a-f0-9]{64}$/.test(value)) invalid(); return value; }
function group(value) { if (typeof value !== 'string' || !/^hg-[a-f0-9]{64}$/.test(value)) invalid(); return value; }
function list(value, max, check, allowEmpty = true) {
  if (!Array.isArray(value) || value.length > max || (!allowEmpty && !value.length)) invalid(); return value.map(check);
}
function validate(name, input) {
  const [required, optional] = SCHEMA[name]; exact(input, ['scope', ...required], optional);
  exact(input.scope, ['game_id', 'branch_id', 'session_id']); Object.values(input.scope).forEach(id);
  for (const key of ['request_id', 'page_id', 'job_id', 'original_request_id', 'fact_ref']) if (key in input) id(input[key]);
  if ('character' in input) text(input.character, 200);
  for (const key of ['expected_digest', 'expected_fact_version', 'expected_knowledge_version']) if (key in input) hex(input[key]);
  if ('document' in input && (typeof input.document !== 'string' || Buffer.byteLength(input.document, 'utf8') > 4 * 1024 * 1024)) invalid();
  if ('group_id' in input) group(input.group_id);
  if ('selected_group_ids' in input) list(input.selected_group_ids, 128, group, false);
  if ('page_keys' in input) list(input.page_keys, 2048, hex, false);
  if ('allow_partial' in input && typeof input.allow_partial !== 'boolean') invalid();
  if ('source_event_ids' in input) list(input.source_event_ids, 2048, id);
  if (name === 'historyStatus' && (('job_id' in input) === ('original_request_id' in input))) invalid();
  if (name === 'historyInherit') list(input.selections, 128, selection => {
    exact(selection, ['group_id', 'page_keys']); group(selection.group_id); list(selection.page_keys, 2048, hex, false);
  });
  if (name === 'historyProcess' && input.confirm_model_use !== true) invalid();
  if (name === 'factRevise') {
    exact(input.changes, [], ['text', 'kind', 'status', 'conditions']); if (!Object.keys(input.changes).length) invalid();
    if ('text' in input.changes) text(input.changes.text, 65536);
    if ('conditions' in input.changes) text(input.changes.conditions, 65536, true);
    if ('kind' in input.changes && !['promise', 'secret', 'conflict', 'relation', 'open_question', 'event'].includes(input.changes.kind)) invalid();
    if ('status' in input.changes && !['open', 'resolved'].includes(input.changes.status)) invalid();
    text(input.reason, 65536);
  }
  if (name === 'knowledgeDeclare') {
    if (!['known', 'reported', 'suspected', 'unknown'].includes(input.level)) invalid();
    text(input.basis, 65536, input.level === 'unknown');
    if (input.level !== 'unknown' && !input.source_event_ids.length) invalid();
    if ('attributed_to' in input) text(input.attributed_to, 200, true);
  }
  return structuredClone({ operation: METHODS[name], ...input });
}

function createMemoryManagement(manager, { beforePaid = async () => {}, canPay = () => true } = {}) {
  async function send(name, body) {
    try {
      if (name === 'historyProcess') {
        await beforePaid();
        if (!canPay()) throw Object.assign(new Error('settings pending'), { code: 'LOCAL_MODEL_SETTINGS_PENDING' });
      }
      if (READS.includes(name)) {
        const { scope, ...query } = body;
        return await manager.request('/view/memory/manage?' + new URLSearchParams({ ...query, ...scope }));
      }
      return await manager.request('/memory/manage', { method: 'POST', body });
    } catch (error) {
      // A provider response or internal path is never a public error message.
      const code = typeof error?.code === 'string' && /^[A-Z][A-Z0-9_]{0,63}$/.test(error.code) ? error.code : 'MANAGEMENT_UNRESOLVED';
      const safe = new Error(PUBLIC_ERRORS[code] || '暂时无法确认结果，请查询原操作。');
      Object.assign(safe, { code, publicDetail: safe.message }); throw safe;
    }
  }
  return Object.freeze(Object.fromEntries(Object.keys(METHODS).map(name => [name, input => send(name, validate(name, input))])));
}

module.exports = { createMemoryManagement, CHANNELS, METHODS, READS, PUBLIC_ERRORS };
