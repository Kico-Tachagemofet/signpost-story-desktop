'use strict';
// This entry selects a server-owned encounter; it has no authority-data route.
const CHANNELS = Object.freeze({ options: 'host:runtime:options', begin: 'host:runtime:begin',
  intentForm: 'host:runtime:intent-form', intentCommunicate: 'host:runtime:intent-communicate', intentStatus: 'host:runtime:intent-status' });
const ID = /^[A-Za-z0-9][A-Za-z0-9_.-]{0,159}$/;
const HEX = /^[a-f0-9]{64}$/;
function invalid() { throw Object.assign(new Error('请重新查看本场战斗并确认模式。'), { code: 'VALIDATION', publicDetail: '请重新查看本场战斗并确认模式。' }); }
function object(value, keys) {
  if (!value || typeof value !== 'object' || Array.isArray(value) || Object.keys(value).sort().join() !== [...keys].sort().join()) invalid();
}
function text(value) { if (typeof value !== 'string' || !ID.test(value) || value.includes('..')) invalid(); return value; }
function scope(value, session) {
  const keys = session ? ['game_id', 'branch_id', 'session_id'] : ['game_id', 'branch_id']; object(value, keys);
  return Object.fromEntries(keys.map(key => [key, text(value[key])]));
}
function createRuntime(manager, { beforePaid = async () => {}, canPay = () => true } = {}) {
  const active = new Map();
  function paid(body, path) {
    const signature = JSON.stringify([path, body]), previous = active.get(body.request_id);
    if (previous) { if (previous.signature !== signature) invalid(); return previous.promise; }
    const row = { signature, promise: null }; active.set(body.request_id, row);
    row.promise = Promise.resolve().then(async () => {
      await beforePaid();
      if (!canPay()) throw Object.assign(new Error('请先保存叙述用途设置。'), { code: 'MODEL_SETTINGS_PENDING', publicDetail: '请先保存叙述用途设置。' });
      return manager.request(path, { method: 'POST', body, timeoutMs: 60000 });
    }).finally(() => active.delete(body.request_id));
    return row.promise;
  }
  function base(input, fields, optional = []) {
    if (!input || Array.isArray(input) || !fields.every(k => Object.hasOwn(input, k))
        || Object.keys(input).some(k => ![...fields, ...optional].includes(k))) invalid();
    if (!Number.isSafeInteger(input.expected_revision) || input.expected_revision < 0) invalid();
    return { request_id: text(input.request_id), scope: scope(input.scope, true), expected_revision: input.expected_revision };
  }
  return Object.freeze({
    options(input) {
      object(input, ['scope']);
      return manager.request('/combat/runtime/options?' + new URLSearchParams(scope(input.scope, false)));
    },
    begin(input) {
      const required = ['request_id', 'scope', 'selection', 'encounter_id', 'source_sha256'];
      object(input, [...required, ...['clock_declaration_id', 'encounter_proposal'].filter(key => Object.hasOwn(input || {}, key))]);
      const selection = input.selection;
      object(selection, ['runtime_version', 'execution_profile', 'content_pin', 'spatial_profile']);
      const known = (selection.runtime_version === '2.0.0' && selection.execution_profile === 'common.dual_space.v1'
          && ['abstract_space/2', 'layered_2d.v1'].includes(selection.spatial_profile))
        || (selection.runtime_version === '2.1.0' && selection.execution_profile === 'common.dual_space.v2'
          && ['abstract_space/3', 'layered_2d.v1'].includes(selection.spatial_profile))
        || (selection.runtime_version === '2.2.0' && selection.execution_profile === 'common.dual_space.v3'
          && ['abstract_space/3', 'layered_2d.v1'].includes(selection.spatial_profile));
      if (!known
        || typeof selection.content_pin !== 'string' || !/^sha256:[a-f0-9]{64}$/.test(selection.content_pin)
        || typeof input.source_sha256 !== 'string' || !HEX.test(input.source_sha256)) invalid();
      const body = { request_id: text(input.request_id), scope: scope(input.scope, true), selection: { ...selection },
        encounter_id: text(input.encounter_id), source_sha256: input.source_sha256 };
      if (Object.hasOwn(input, 'clock_declaration_id')) {
        if (!['2.1.0', '2.2.0'].includes(selection.runtime_version)) invalid();
        body.clock_declaration_id = text(input.clock_declaration_id);
      }
      if (Object.hasOwn(input, 'encounter_proposal')) {
        object(input.encounter_proposal, ['proposal_id', 'event_id']);
        body.encounter_proposal = { proposal_id: text(input.encounter_proposal.proposal_id), event_id: text(input.encounter_proposal.event_id) };
      }
      const signature = JSON.stringify(body), previous = active.get(body.request_id);
      if (previous) { if (previous.signature !== signature) invalid(); return previous.promise; }
      const row = { signature, promise: null }; active.set(body.request_id, row);
      row.promise = Promise.resolve().then(async () => {
        try {
          await beforePaid();
          if (!canPay()) throw Object.assign(new Error('请先保存叙述用途设置。'), { code: 'MODEL_SETTINGS_PENDING' });
        } catch (error) {
          if (['LOCAL_MODEL_SETTINGS_PENDING', 'MODEL_SETTINGS_PENDING', 'MODEL_SETTINGS_NOT_SYNCED'].includes(error.code)) error.not_started = true;
          throw error;
        }
        return manager.request('/combat/runtime/begin', { method: 'POST', body, timeoutMs: 60000 });
      }).finally(() => active.delete(body.request_id));
      return row.promise;
    },
    intentStatus(input) {
      object(input, ['scope']); return manager.request('/combat/runtime/intent?' + new URLSearchParams(scope(input.scope, true)), { timeoutMs: 15000 });
    },
    intentForm(input) {
      const body = base(input, ['request_id', 'scope', 'expected_revision'], ['confirm_unknown', 'response_window_id']);
      if (Object.hasOwn(input, 'confirm_unknown')) { if (typeof input.confirm_unknown !== 'boolean') invalid(); body.confirm_unknown = input.confirm_unknown; }
      if (Object.hasOwn(input, 'response_window_id')) body.response_window_id = text(input.response_window_id);
      return paid(body, '/combat/runtime/intent');
    },
    intentCommunicate(input) {
      const body = base(input, ['request_id', 'scope', 'expected_revision', 'text', 'tactic'], ['target_id', 'reply_to', 'withdraws_request_id', 'response_window_id']);
      if (typeof input.text !== 'string' || !input.text.trim() || input.text.trim() !== input.text || input.text.length > 3000
          || input.text.includes('\0') || !['free_text', 'preserve_life', 'withdraw'].includes(input.tactic)) invalid();
      Object.assign(body, { text: input.text, tactic: input.tactic });
      for (const k of ['target_id', 'reply_to', 'withdraws_request_id']) if (Object.hasOwn(input, k)) body[k] = text(input[k]);
      if (Object.hasOwn(input, 'response_window_id')) {
        if (input.tactic !== 'free_text' || ['target_id', 'reply_to', 'withdraws_request_id'].some(k => Object.hasOwn(input, k))) invalid();
        body.response_window_id = text(input.response_window_id);
        // Local material storage grants no paid call or settings synchronization.
        return manager.request('/combat/runtime/communicate', { method: 'POST', body, timeoutMs: 60000 });
      }
      return paid(body, '/combat/runtime/communicate');
    },
  });
}
module.exports = { CHANNELS, createRuntime };
