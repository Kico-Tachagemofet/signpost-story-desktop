'use strict';
const RID = /^[A-Za-z0-9][A-Za-z0-9_.-]{0,95}$/;
function fail() { throw Object.assign(new Error('首场景请求来源需要检查。'), { code: 'OPENING_REQUEST_INVALID', publicDetail: '请刷新当前首场景状态后再操作。' }); }
function rid(value) { if (typeof value !== 'string' || !RID.test(value) || value.includes('..')) fail(); return value; }
function createOpening(manager, { beforeStart = async () => {}, canStart = () => true } = {}) {
  const active = new Map();
  return Object.freeze({
    get(input = {}) {
      if (!input || typeof input !== 'object' || Array.isArray(input) || Object.keys(input).some(key => key !== 'request_id')) fail();
      return manager.request('/scene/opening' + (input.request_id ? '?request_id=' + encodeURIComponent(rid(input.request_id)) : ''));
    },
    act(input) {
      if (!input || typeof input !== 'object' || Array.isArray(input) || !['start', 'continue', 'cancel'].includes(input.operation)) fail();
      const keys = ['request_id', 'operation', 'game_id', 'branch_id', 'expected_scene_id', 'expected_revision'];
      if (input.operation !== 'start') keys.push('opening_request_id');
      if (Object.keys(input).sort().join() !== keys.sort().join()) fail();
      const body = { ...input, request_id: rid(input.request_id), game_id: rid(input.game_id), branch_id: rid(input.branch_id) };
      if (body.expected_scene_id != null) rid(body.expected_scene_id);
      if (!Number.isSafeInteger(body.expected_revision) || body.expected_revision < 0) fail();
      if (body.operation !== 'start') rid(body.opening_request_id);
      const signature = JSON.stringify(body), previous = active.get(body.request_id);
      if (previous) { if (previous.signature !== signature) fail(); return previous.promise; }
      const entry = { signature, promise: null };
      active.set(body.request_id, entry);
      entry.promise = Promise.resolve().then(async () => {
        if (body.operation !== 'cancel') {
          await beforeStart();
          if (!canStart()) throw Object.assign(new Error('模型设置尚未同步。'), { code: 'LOCAL_MODEL_SETTINGS_PENDING', publicDetail: '先恢复已保存连接；本次未启动首场景。' });
        }
        return manager.request('/scene/opening', { method: 'POST', body, timeoutMs: 30000 });
      }).finally(() => active.delete(body.request_id));
      return entry.promise;
    },
  });
}
module.exports = { createOpening };
