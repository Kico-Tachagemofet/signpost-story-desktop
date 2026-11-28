'use strict';

const PUBLIC_ERRORS = Object.freeze({
  VALIDATION: '这一页的请求资料需要重新读取。',
  MEMORY_SCOPE_CHANGED: '手札或分支已切换，请重新打开记忆页。',
  MEMORY_NO_MODEL: '请先在设置中配置记忆模型，再修复有正文的记忆。',
  MEMORY_IN_PROGRESS: '记忆任务正在进行，请等它收好这一页。',
  MEMORY_PLAN_CHANGED: '这组记忆的状态已变化，请重新读取后再选择操作。',
  MEMORY_REQUEST_CONFLICT: '这次请求已有其他处理记录，请先查询原结果。',
  NO_GAME: '请先打开一份可以继续的手札。',
  GAME_NOT_OPEN: '请先打开一份可以继续的手札。',
  ENGINE_DISCONNECTED: '引擎连接中断，暂时无法确认结果。',
  application_closing: '正在收好手札，请稍候。',
  INDEX_SAVE_PENDING: '索引已生成，本地文件仍待保存；请查询原操作并只恢复本地文件。',
  INDEX_SAVE_SCOPE_CHANGED: '这次索引保存属于另一份手札或分支，当前未改动。',
  INDEX_SAVE_CONFLICT: '索引基底已变化，请保留原保存资料并核对诊断。',
  MODEL_OUTCOME_UNKNOWN: '原模型结果未知，可能已计费。请查原请求；明确新调用可能再次计费。',
  MODEL_REQUEST_RECORDED: '这次请求已有记录，请查询原结果。',
  MODEL_AUDIT_PENDING: '原调用有本地记录待补齐，恢复不会再调用模型。',
  INDEX_REMOTE_UNKNOWN_UNPROVEN: '原未知索引记录尚未核对，本次没有启动新调用。',
  INDEX_HANDOFF_SAVE_PENDING: '原操作仍待本地交接，请查询原记录。',
});

function fail(code = 'VALIDATION') {
  throw Object.assign(new Error(PUBLIC_ERRORS[code] || '记忆请求暂未完成，请稍后查询。'), { code, publicDetail: PUBLIC_ERRORS[code] || '记忆请求暂未完成，请稍后查询。' });
}
function object(value) {
  if (!value || typeof value !== 'object' || Array.isArray(value)) fail();
  return value;
}
function id(value) {
  if (typeof value !== 'string' || !value.trim() || value.length > 256 || /[\x00-\x1f\x7f]/.test(value)) fail();
  return value;
}
function target(input) {
  object(input);
  return { game_id: id(input.game_id), branch_id: id(input.branch_id) };
}
function ticket(input) {
  object(input); const scope = object(input.scope);
  return { request_id: id(input.request_id), scope: { ...target(scope), session_id: id(scope.session_id) } };
}
function repairTicket(input) {
  const body = ticket(input);
  if (input.intent === undefined && input.target_page_ids === undefined) return body;
  if (!['repair', 'clear_empty'].includes(input.intent)) fail();
  body.intent = input.intent;
  if (input.intent === 'clear_empty') {
    if (!Array.isArray(input.target_page_ids) || !input.target_page_ids.length) fail();
    body.target_page_ids = [...new Set(input.target_page_ids.map(id))].sort();
  } else if (input.target_page_ids !== undefined) fail();
  return body;
}
function query(values) { return new URLSearchParams(values).toString(); }
function indexVersion(value) { if (typeof value !== 'string' || !/^[a-f0-9]{16}$/.test(value)) fail(); return value; }
function saveOperation(value) { if (typeof value !== 'string' || !/^[A-Za-z0-9][A-Za-z0-9_.:-]{0,159}$/.test(value)) fail(); return value; }
function exact(value, keys) {
  object(value); if (Object.keys(value).sort().join('/') !== [...keys].sort().join('/')) fail(); return value;
}
function hex(value, length) { if (typeof value !== 'string' || !new RegExp(`^[a-f0-9]{${length}}$`).test(value)) fail(); return value; }
function strictTicket(input, keys) {
  exact(input, keys); exact(input.scope, ['game_id', 'branch_id', 'session_id']); return ticket(input);
}

function createMemory(manager, { beforePaid = async () => {}, canPay = () => true } = {}) {
  async function request(route, options) {
    try { return await manager.request(route, options); }
    catch (error) {
      // Never forward a provider response, endpoint, key, or stack to the renderer.
      error.publicDetail = PUBLIC_ERRORS[error.code] || '暂时无法确认这次记忆请求的结果，请稍后查询。';
      throw error;
    }
  }
  return Object.freeze({
    view(input) { return request('/view/memory?' + query(target(input))); },
    repair(input) { return request('/memory/repair', { method: 'POST', body: repairTicket(input) }); },
    repairStatus(input) {
      const value = ticket(input);
      return request('/memory/repair/status?' + query({ request_id: value.request_id, ...value.scope }));
    },
    indexSaveStatus(input) {
      object(input); const scope = object(input.scope);
      const fields = { ...target(scope), session_id: id(scope.session_id) };
      if (input.index_version !== undefined) fields.index_version = indexVersion(input.index_version);
      if (input.operation_id !== undefined) { fields.operation_id = saveOperation(input.operation_id); if (!fields.index_version) fail(); }
      return request('/memory/index/save-status?' + query(fields));
    },
    recoverIndexSave(input) {
      object(input); const scope = object(input.scope);
      return request('/memory/index/save-recover', { method: 'POST', body: {
        scope: { ...target(scope), session_id: id(scope.session_id) }, index_version: indexVersion(input.index_version), operation_id: saveOperation(input.operation_id) } });
    },
    recoverMaterial(input) {
      const value = strictTicket(input, ['request_id', 'scope', 'model_operation_id', 'attempt_id', 'expected_material_sha256']);
      return request('/memory/recover', { method: 'POST', body: { ...value,
        model_operation_id: hex(input.model_operation_id, 64), attempt_id: hex(input.attempt_id, 32),
        expected_material_sha256: hex(input.expected_material_sha256, 64) } });
    },
    reindexUnknown(input) {
      const value = strictTicket(input, ['request_id', 'scope', 'confirm_unknown']);
      const confirm = exact(input.confirm_unknown, ['index_version', 'operation_id', 'model_operation_id']);
      return request('/memory/reindex', { method: 'POST', body: { ...value, confirm_unknown: {
        index_version: indexVersion(confirm.index_version), operation_id: saveOperation(confirm.operation_id),
        model_operation_id: hex(confirm.model_operation_id, 64) } } });
    },
    reindexNew(input) {
      const value = strictTicket(input, ['request_id', 'scope', 'expected_index_version']);
      const body = { ...value, expected_index_version: indexVersion(input.expected_index_version) };
      return Promise.resolve().then(async () => {
        await beforePaid();
        if (!canPay()) throw Object.assign(new Error('本机设置或密钥仍待收好。'), { code: 'LOCAL_MODEL_SETTINGS_PENDING', publicDetail: '本机设置或密钥仍待收好，本次没有开始重建。' });
        return request('/memory/reindex-new', { method: 'POST', body });
      });
    },
    passNew(input) {
      return request('/memory/pass-new', { method: 'POST', body: strictTicket(input, ['request_id', 'scope']) });
    },
  });
}

module.exports = { createMemory, PUBLIC_ERRORS };
