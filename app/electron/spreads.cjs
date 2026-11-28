'use strict';

const CHANNELS = Object.freeze(Object.fromEntries(['list', 'read', 'save', 'status', 'recover'].map(name => [name, 'host:spreads:' + name])));
const MESSAGES = Object.freeze({
  SPREAD_INVALID: '请检查牌阵名称、牌位和标签。', SPREAD_MISSING: '所选牌阵版本不在本机，请重新选择。',
  SPREAD_CHANGED: '牌阵已变化，请保留草稿后重新读取。', SPREAD_INTEGRITY: '牌阵内容与保存版本不一致，请重新读取。',
  SPREAD_REQUEST_REUSED: '原保存请求已用于其他内容，请先查询原结果。',
  SPREAD_SAVE_PENDING: '本次牌阵尚待本地保存，请查询原操作并恢复文件。',
  SPREAD_SAVE_CONFLICT: '待保存资料与原文件不一致，请保留原件后核对。',
  SPREAD_LIBRARY_INVALID: '牌阵库未通过校验，原文件保留；本次没有替换牌阵。',
  SPREAD_LIBRARY_FULL: '牌阵库已达到本地上限，请保留原件后整理。',
});
function fail() { throw Object.assign(new Error(MESSAGES.SPREAD_INVALID), { code: 'SPREAD_INVALID', publicDetail: MESSAGES.SPREAD_INVALID }); }
function exact(value, required, optional = []) {
  if (!value || typeof value !== 'object' || Array.isArray(value) || required.some(k => !Object.hasOwn(value, k))
    || Object.keys(value).some(k => !required.includes(k) && !optional.includes(k))) fail();
}
function text(value, limit) {
  if (typeof value !== 'string' || !value.trim() || value.trim() !== value || value.length > limit || /[\x00-\x1f\x7f]/.test(value)) fail();
  return value;
}
function id(value) { if (typeof value !== 'string' || !/^[A-Za-z0-9][A-Za-z0-9_.-]{0,95}$/.test(value) || value.includes('..')) fail(); return value; }
function hash(value) { if (typeof value !== 'string' || !/^[a-f0-9]{64}$/.test(value)) fail(); return value; }
function version(value) { if (!Number.isInteger(value) || value < 1 || value > 2048) fail(); return value; }
function selection(value) { exact(value, ['id', 'version', 'hash']); return { id: id(value.id), version: version(value.version), hash: hash(value.hash) }; }
function saveBody(input) {
  exact(input, ['request_id', 'name', 'positions'], ['spread_id', 'expected_version', 'expected_hash']);
  const body = { request_id: id(input.request_id), name: text(input.name, 120), positions: input.positions };
  if (!Array.isArray(body.positions) || body.positions.length < 1 || body.positions.length > 32) fail();
  body.positions = body.positions.map(p => {
    exact(p, ['label', 'tags']); if (!Array.isArray(p.tags) || p.tags.length > 12) fail();
    const tags = p.tags.map(tag => text(tag, 60)); if (new Set(tags).size !== tags.length) fail();
    return { label: text(p.label, 200), tags };
  });
  if (['spread_id', 'expected_version', 'expected_hash'].some(k => Object.hasOwn(input, k))) {
    if (!['spread_id', 'expected_version', 'expected_hash'].every(k => Object.hasOwn(input, k)) || input.spread_id === 'lite_six') fail();
    Object.assign(body, { spread_id: id(input.spread_id), expected_version: version(input.expected_version), expected_hash: hash(input.expected_hash) });
  }
  return body;
}
function createSpreads(manager) {
  async function request(route, options) {
    try { return await manager.request(route, options); }
    catch (error) {
      const code = typeof error?.code === 'string' ? error.code : 'SPREAD_RESULT_UNKNOWN';
      const message = MESSAGES[code] || '暂时无法确认牌阵结果，请查询原保存。';
      throw Object.assign(new Error(message), { code, publicDetail: message });
    }
  }
  return Object.freeze({
    list(input) { if (input !== undefined) exact(input, []); return request('/spirit/spreads'); },
    read(input) { const value = selection(input); return request('/spirit/spreads/' + encodeURIComponent(value.id)
      + '?' + new URLSearchParams({ version: String(value.version), hash: value.hash })); },
    save(input) { return request('/spirit/spreads', { method: 'POST', body: saveBody(input) }); },
    status(input) { exact(input, ['request_id']); return request('/spirit/spreads/requests/' + encodeURIComponent(id(input.request_id))); },
    recover(input) {
      exact(input, ['request_id', 'expected_material_sha256']);
      return request('/spirit/spreads/requests/' + encodeURIComponent(id(input.request_id)) + '/recover', {
        method: 'POST', body: { expected_material_sha256: hash(input.expected_material_sha256) } });
    },
  });
}
module.exports = { createSpreads, CHANNELS, MESSAGES };
