'use strict';
function invalid() { throw Object.assign(new Error('请检查文风预设请求。'), { code: 'STYLE_REQUEST_INVALID', publicDetail: '请检查文风预设请求。' }); }
function identifier(value) {
  if (typeof value !== 'string' || !/^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$/.test(value) || value.includes('..')) invalid();
  return value;
}
function object(value, keys, required = keys) {
  if (!value || typeof value !== 'object' || Array.isArray(value)
      || Object.keys(value).some(key => !keys.includes(key)) || required.some(key => !Object.hasOwn(value, key))) invalid();
}
function version(value) {
  if (typeof value !== 'string' || !value || value.length > 128) invalid();
  return encodeURIComponent(value);
}
function createStyles(manager) {
  const active = new Map();
  function request(route, options) {
    return Promise.resolve().then(() => manager.request(route, options)).catch(error => ({ ok: false, error: {
      code: error.code || 'STYLE_REQUEST_FAILED', detail: ({
        VERSION_CONFLICT: '此预设已保存新版本；草稿保留，请查看当前版本再保存。',
        REQUEST_ID_CONFLICT: '原请求编号已用于不同内容，请核对原写入。',
        READ_ONLY_PRESET: '内置原件只读，请复制为个人版本。',
        PRESET_NOT_FOUND: '没有这份文风预设。', VERSION_NOT_FOUND: '没有这个版本。',
        STYLE_STORAGE_PENDING: '本地写入结果尚未确认；保留草稿与原RID，可明确重发同一POST补完。',
      })[error.code] || '文风预设操作未完成；保留原草稿和请求编号。',
      ...(typeof error.current_version === 'string' ? { current_version: error.current_version } : {}),
    } }));
  }
  function post(path, body, keys, required = keys) {
    object(body, keys, required);
    if (path !== 'preview') identifier(body.request_id);
    const signature = JSON.stringify(body), key = path + ':' + body.request_id, old = active.get(key);
    if (path !== 'preview' && old) { if (old.signature !== signature) invalid(); return old.promise; }
    const entry = { signature, promise: null };
    if (path !== 'preview') active.set(key, entry);
    entry.promise = Promise.resolve().then(() => request('/style/presets/' + path,
      { method: 'POST', body, timeoutMs: 30000 })).finally(() => { if (path !== 'preview') active.delete(key); });
    return entry.promise;
  }
  return Object.freeze({
    list() { return request('/style/presets'); },
    get(id, selectedVersion) {
      return request('/style/presets/' + encodeURIComponent(identifier(id))
        + (selectedVersion == null ? '' : '?version=' + version(selectedVersion)));
    },
    save(body) { return post('save', body, ['request_id', 'preset_id', 'expected_version', 'copy_from', 'draft']); },
    activate(body) { return post('activation', body, ['request_id', 'preset_id', 'version', 'enabled']); },
    preview(body) { return post('preview', body, ['selected', 'draft', 'model', 'presentation', 'draft_source'], []); },
  });
}
module.exports = { createStyles };
