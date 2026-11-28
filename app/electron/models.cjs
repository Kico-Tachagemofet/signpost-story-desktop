'use strict';
const { PROVIDER_KINDS, CLI_KINDS, providerAddressProblem, providerOptionsProblem } = require('./storage.cjs');
const PURPOSES = new Set(['beat', 'memory', 'embedding', 'reading', 'speech_translation', 'scene', 'event_gen', 'sidequest_gen', 'director', 'director_light', 'director_probe']);
const RID = /^[A-Za-z0-9][A-Za-z0-9_.-]{0,95}$/;
const HEX = /^[a-f0-9]{64}$/;
function invalid() { throw Object.assign(new Error('请从已保存的用途配置发起连接测试。'), { code: 'VALIDATION', publicDetail: '请从已保存的用途配置发起连接测试。' }); }
function object(value, keys) {
  if (!value || typeof value !== 'object' || Array.isArray(value) || Object.keys(value).sort().join() !== [...keys].sort().join()) invalid();
  return value;
}
function rid(value) { if (typeof value !== 'string' || !RID.test(value) || value.includes('..')) invalid(); return value; }
function sha(value) { if (typeof value !== 'string' || !HEX.test(value)) invalid(); return value; }
function cancelled() { return Object.assign(new Error('本次请求在发送前取消。'), {
  code: 'MODEL_REQUEST_CANCELLED', publicDetail: '本次请求在发送Host前取消，未启动CLI或模型。' }); }

function createModels({ manager, beforeProbe = async () => {}, canProbe = () => true }) {
  const active = new Map();
  return Object.freeze({
    describe(input) { if (input !== undefined && (!input || typeof input !== 'object' || Object.keys(input).length)) invalid(); return manager.request('/model/purposes'); },
    catalog(input) {
      const source = Object.hasOwn(input || {}, 'provider_id') ? 'provider_id' : 'connection';
      object(input, ['request_id', 'purpose', source]);
      if (!PURPOSES.has(input.purpose)) invalid();
      const body = { request_id: rid(input.request_id), purpose: input.purpose };
      if (source === 'provider_id') body.provider_id = rid(input.provider_id);
      else {
        const connection = input.connection;
        if (!connection || typeof connection !== 'object' || Array.isArray(connection)
            || Object.keys(connection).some(key => !['kind', 'base_url', 'key_ref', 'options'].includes(key))
            || !PROVIDER_KINDS.includes(connection.kind)) invalid();
        if (CLI_KINDS.includes(connection.kind) && (connection.base_url != null || connection.key_ref != null)) invalid();
        if (connection.key_ref != null) {
          object(connection.key_ref, ['store', 'name']);
          if (connection.key_ref.store !== 'os_keychain') invalid();
          rid(connection.key_ref.name);
        }
        if (providerAddressProblem(connection.kind, connection.base_url)
            || Object.hasOwn(connection, 'options') && providerOptionsProblem(connection.kind, connection.options)) invalid();
        const options = connection.options;
        body.connection = { kind: connection.kind, base_url: connection.base_url ?? null,
          key_ref: connection.key_ref && !(connection.kind === 'google_vertex' && options?.auth_mode === 'adc') ? { ...connection.key_ref } : null };
        if (options && Object.keys(options).length) body.connection.options = JSON.parse(JSON.stringify(options));
      }
      const key = 'catalog:' + body.request_id, signature = JSON.stringify(body), previous = active.get(key);
      if (previous) { if (previous.signature !== signature) invalid(); return previous.promise; }
      const entry = { signature, promise: null, started: false, cancelled: false };
      active.set(key, entry);
      entry.promise = Promise.resolve().then(async () => {
        await beforeProbe();
        if (entry.cancelled) throw cancelled();
        if (!canProbe()) throw Object.assign(new Error('已保存连接尚未同步。'), { code: 'LOCAL_MODEL_SETTINGS_PENDING', publicDetail: '请先恢复已保存连接与密钥；目录请求未发送。' });
        entry.started = true;
        return manager.request('/model/catalog', { method: 'POST', body, timeoutMs: 30000 });
      }).finally(() => active.delete(key));
      return entry.promise;
    },
    catalogStatus(input) { object(input, ['request_id']); return manager.request('/model/catalog/' + encodeURIComponent(rid(input.request_id))); },
    cancelCatalog(input) {
      object(input, ['request_id']);
      const requestId = rid(input.request_id), entry = active.get('catalog:' + requestId);
      if (entry && !entry.started) {
        entry.cancelled = true;
        return Promise.resolve({ ok: true, request_id: requestId, cancellation_requested: true,
          running: false, local_only: true, model_calls: 0, result: null });
      }
      return manager.request('/model/catalog/' + encodeURIComponent(requestId) + '/cancel', { method: 'POST' });
    },
    probe(input) {
      object(input, ['request_id', 'purpose', 'configuration_sha']);
      const body = { request_id: rid(input.request_id), purpose: input.purpose, configuration_sha: sha(input.configuration_sha) };
      if (!PURPOSES.has(body.purpose)) invalid();
      const signature = JSON.stringify(body), previous = active.get(body.request_id);
      if (previous) { if (signature !== previous.signature) invalid(); return previous.promise; }
      const entry = { signature, promise: null, started: false, cancelled: false };
      active.set(body.request_id, entry);
      entry.promise = Promise.resolve().then(async () => {
        await beforeProbe();
        if (entry.cancelled) throw cancelled();
        if (!canProbe()) throw Object.assign(new Error('本机设置或密钥仍待收好。'), { code: 'LOCAL_MODEL_SETTINGS_PENDING', publicDetail: '本机设置或密钥仍待收好；本次没有测试，请先查询保存。' });
        entry.started = true;
        return manager.request('/model/probes', { method: 'POST', body, timeoutMs: 135000 });
      }).finally(() => active.delete(body.request_id));
      return entry.promise;
    },
    probeStatus(input) { object(input, ['request_id']); return manager.request('/model/probes/' + encodeURIComponent(rid(input.request_id))); },
    cancelProbe(input) {
      object(input, ['request_id']);
      const requestId = rid(input.request_id), entry = active.get(requestId);
      if (entry && !entry.started) {
        entry.cancelled = true;
        return Promise.resolve({ ok: true, request_id: requestId, cancellation_requested: true,
          running: false, local_only: true, model_calls: 0, probe: null });
      }
      return manager.request('/model/probes/' + encodeURIComponent(requestId) + '/cancel', { method: 'POST' });
    },
    recoverProbe(input) {
      object(input, ['request_id', 'expected_material_sha256']);
      return manager.request('/model/probes/' + encodeURIComponent(rid(input.request_id)) + '/recover', {
        method: 'POST', body: { expected_material_sha256: sha(input.expected_material_sha256) } });
    },
  });
}
module.exports = { createModels };
