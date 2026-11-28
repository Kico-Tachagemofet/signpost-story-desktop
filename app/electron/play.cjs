'use strict';
const CHANNELS = Object.freeze({ view: 'host:play:view', preview: 'host:play:preview', act: 'host:play:act', requestStatus: 'host:play:request-status',
  journeyView: 'host:play:journey-view', journeyPreview: 'host:play:journey-preview', journeyAct: 'host:play:journey-act', journeyStatus: 'host:play:journey-status' });
const PARAMS = Object.freeze({
  'room.enter': [], 'object.inspect': [], 'object.open': [], 'object.take': [], 'object.read': [],
  'object.bury': ['instance_id'], 'object.insert': ['instance_id'], 'object.remove': [], 'object.rotate': ['direction'],
  'quest.accept': [], 'quest.track': [], 'supplies.claim': [], 'reward.claim': [], 'mechanical.apply': ['event_id'],
});
function invalid() { throw Object.assign(new Error('请从当前页面选择玩法操作。'), { code: 'PLAY_INTENT', publicDetail: '请从当前页面选择玩法操作。' }); }
function exact(value, required, optional = []) {
  if (!value || typeof value !== 'object' || Array.isArray(value) || required.some(key => !Object.hasOwn(value, key))
    || Object.keys(value).some(key => !required.includes(key) && !optional.includes(key))) invalid();
}
function id(value) { if (typeof value !== 'string' || !/^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$/.test(value) || value.includes('..')) invalid(); return value; }
function scope(value, write = false) {
  const keys = write ? ['game_id', 'branch_id', 'session_id'] : ['game_id', 'branch_id']; exact(value, keys);
  return Object.fromEntries(keys.map(key => [key, id(value[key])]));
}
function body(input) {
  exact(input, ['scope', 'expected_revision', 'intent']);
  if (!Number.isSafeInteger(input.expected_revision) || input.expected_revision < 0) invalid();
  const value = input.intent; exact(value, ['request_id', 'action_id', 'target_id'], ['parameters']);
  const parameters = Object.hasOwn(value, 'parameters') ? value.parameters : {}, keys = PARAMS[value.action_id];
  if (!keys) invalid(); exact(parameters, keys);
  const intent = { request_id: id(value.request_id), action_id: id(value.action_id), target_id: id(value.target_id), parameters: {} };
  for (const key of keys) intent.parameters[key] = id(parameters[key]);
  return { scope: scope(input.scope, true), expected_revision: input.expected_revision, intent };
}
function journeyBody(input) {
  exact(input, ['scope', 'expected_revision', 'intent']);
  if (!Number.isSafeInteger(input.expected_revision) || input.expected_revision < 0) invalid();
  const value = input.intent, travel = value?.action_id === 'journey.travel', wait = value?.action_id === 'journey.wait';
  if (!travel && !wait) invalid();
  exact(value, ['request_id', 'action_id', travel ? 'route_id' : 'seconds'], ['clock_declaration_id']);
  const intent = { request_id: id(value.request_id), action_id: value.action_id };
  if (travel) intent.route_id = id(value.route_id);
  else { if (!Number.isSafeInteger(value.seconds) || value.seconds < 1 || value.seconds > 86400) invalid(); intent.seconds = value.seconds; }
  if (Object.hasOwn(value, 'clock_declaration_id')) intent.clock_declaration_id = id(value.clock_declaration_id);
  return { scope: scope(input.scope, true), expected_revision: input.expected_revision, intent };
}
function createPlay(manager) {
  const active = new Map();
  async function request(route, options) {
    try { return await manager.request(route, options); }
    catch (error) {
      const code = error?.code || 'PLAY_RESULT_UNKNOWN';
      const detail = ({ REVISION_MISMATCH: '手札已有变化，请重新查看再选择。', PLAY_SCOPE: '手札或会话已经改变，请重新查看。',
        PLAY_REQUEST_CONFLICT: '原操作号已经用于其它内容，请先查询原结果。', SAVE_PENDING: '本次操作仍待补齐本地保存，请重新打开手札恢复文件。',
        BEAT_IN_PROGRESS: '上一拍仍在进行，请先等待或取消。' })[code] || '这次操作暂未得到确定结果，请查询原操作。';
      return { ok: false, error: code, detail, status: Number.isInteger(error?.status) ? error.status : null };
    }
  }
  function mutate(route, fixed) {
    const key = route + ':' + fixed.intent.request_id, signature = JSON.stringify(fixed), old = active.get(key);
    if (old) { if (old.signature !== signature) invalid(); return old.promise; }
    const row = { signature, promise: null }; active.set(key, row);
    row.promise = Promise.resolve().then(() => request(route, { method: 'POST', body: fixed, timeoutMs: 60000 })).finally(() => active.delete(key));
    return row.promise;
  }
  return Object.freeze({
    view(input) { exact(input, ['scope']); return request('/play/view?' + new URLSearchParams(scope(input.scope))); },
    preview(input) { return request('/play/preview', { method: 'POST', body: body(input) }); },
    act(input) {
      const fixed = body(input), rid = fixed.intent.request_id, signature = JSON.stringify(fixed), old = active.get(rid);
      if (old) { if (old.signature !== signature) invalid(); return old.promise; }
      const row = { signature, promise: null }; active.set(rid, row);
      row.promise = Promise.resolve().then(() => request('/play/act', { method: 'POST', body: fixed, timeoutMs: 60000 }))
        .finally(() => active.delete(rid));
      return row.promise;
    },
    requestStatus(input) {
      exact(input, ['scope', 'request_id']);
      return request('/play/requests/' + encodeURIComponent(id(input.request_id)) + '?' + new URLSearchParams(scope(input.scope)));
    },
    journeyView(input) { exact(input, ['scope']); return request('/play/journey?' + new URLSearchParams(scope(input.scope))); },
    journeyPreview(input) { return request('/play/journey/preview', { method: 'POST', body: journeyBody(input) }); },
    journeyAct(input) { return mutate('/play/journey/act', journeyBody(input)); },
    journeyStatus(input) { exact(input, ['scope', 'request_id']); return request('/play/journey/requests/' + encodeURIComponent(id(input.request_id)) + '?' + new URLSearchParams(scope(input.scope))); },
  });
}
module.exports = { CHANNELS, createPlay };
