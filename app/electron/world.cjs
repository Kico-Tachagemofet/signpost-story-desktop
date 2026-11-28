'use strict';
// Current-world intents. C/B remain the only mechanical/time authorities.
const CHANNELS = Object.freeze({ view: 'host:world:view', preview: 'host:world:preview',
  act: 'host:world:act', requestStatus: 'host:world:request-status' });
const IDENTIFIER = /^[A-Za-z0-9][A-Za-z0-9_.:-]{0,191}$/;
function invalid() { throw Object.assign(new Error('请从当前游玩页面选择并确认这项操作。'),
  { code: 'WORLD_INTENT', publicDetail: '请从当前游玩页面选择并确认这项操作。', status: 422, not_started: true }); }
function exact(value, required, optional = []) {
  if (!value || typeof value !== 'object' || Array.isArray(value)
      || required.some(key => !Object.hasOwn(value, key))
      || Object.keys(value).some(key => !required.includes(key) && !optional.includes(key))) invalid();
}
function id(value) { if (typeof value !== 'string' || !IDENTIFIER.test(value) || value.includes('..')) invalid(); return value; }
function scope(value, write) {
  const keys = write ? ['game_id', 'branch_id', 'session_id'] : ['game_id', 'branch_id']; exact(value, keys);
  return Object.fromEntries(keys.map(key => [key, id(value[key])]));
}
function revision(value) { if (!Number.isSafeInteger(value) || value < 0) invalid(); return value; }
function command(value) {
  // Module checks choose one current opaque option. Host resolves its real
  // actor, fixed source and private permission before the C/B transaction.
  const action = value?.action;
  if (action === 'cast') {
    exact(value, ['action', 'definition_id'], ['target_id', 'target_ids', 'anchor_id', 'slot_level']);
    const targets = ['target_id', 'target_ids', 'anchor_id'].filter(key => Object.hasOwn(value, key));
    if (targets.length !== 1) invalid();
    const fixed = { action, definition_id: id(value.definition_id) }, target = targets[0];
    if (target === 'target_ids') {
      const ids = value.target_ids;
      if (!Array.isArray(ids) || ids.length < 1 || ids.length > 16 || new Set(ids).size !== ids.length) invalid();
      fixed.target_ids = ids.map(id);
    } else fixed[target] = id(value[target]);
    if (Object.hasOwn(value, 'slot_level')) {
      if (!Number.isSafeInteger(value.slot_level) || value.slot_level < 0 || value.slot_level > 9) invalid();
      fixed.slot_level = value.slot_level;
    }
    return fixed;
  }
  if (action === 'rest') {
    exact(value, ['action', 'kind']); if (!['short', 'long'].includes(value.kind)) invalid();
    return { action, kind: value.kind };
  }
  if (action === 'stand') { exact(value, ['action']); return { action }; }
  if (action === 'check') { exact(value, ['action', 'option_id']); return { action, option_id: id(value.option_id) }; }
  if (action === 'bardic_grant') { exact(value, ['action', 'target_id']); return { action, target_id: id(value.target_id) }; }
  if (action === 'song_of_rest') { exact(value, ['action']); return { action }; }
  if (action === 'bardic_roll') {
    exact(value, ['action', 'enabled']); if (typeof value.enabled !== 'boolean') invalid();
    return { action, enabled: value.enabled };
  }
  if (action === 'equip') {
    exact(value, ['action', 'weapon_instance_ids']);
    const ids = value.weapon_instance_ids;
    if (!Array.isArray(ids) || ids.length < 1 || ids.length > 2 || new Set(ids).size !== ids.length) invalid();
    return { action, weapon_instance_ids: ids.map(id) };
  }
  const fields = {
    investigate_illusion: ['effect_id'], end_concentration: [], survival_wait: [], relocate: ['anchor_id'],
    contact: ['contact_id'], listen_sample: ['presence_id'], mimic: ['sample_id', 'listener_id'],
    prepare_disguise: ['identity_id', 'tool_instance_id'], wear_disguise: ['disguise_id'],
    forge: ['exemplar_id', 'tool_instance_id', 'paper_instance_id', 'ink_instance_id'],
    use_item: ['item_instance_id', 'anchor_id'],
  };
  if (Object.hasOwn(fields, action)) {
    const optional = action === 'relocate' ? ['mode'] : action === 'mimic' ? ['purpose'] : [];
    exact(value, ['action', ...fields[action]], optional);
    const fixed = { action, ...Object.fromEntries(fields[action].map(key => [key, id(value[key])])) };
    if (Object.hasOwn(value, 'mode')) {
      if (!['walk', 'climb'].includes(value.mode)) invalid(); fixed.mode = value.mode;
    }
    if (Object.hasOwn(value, 'purpose')) {
      if (value.purpose !== 'voice_likeness') invalid(); fixed.purpose = value.purpose;
    }
    return fixed;
  }
  if (action === 'create_identity') {
    exact(value, ['action', 'label']);
    if (typeof value.label !== 'string' || !value.label || value.label.trim() !== value.label
        || value.label.length > 80 || value.label.includes('\0')) invalid();
    return { action, label: value.label };
  }
  invalid();
}
function base(input) {
  return { request_id: id(input.request_id), scope: scope(input.scope, true), expected_revision: revision(input.expected_revision),
    ...(Object.hasOwn(input, 'actor_id') ? { actor_id: id(input.actor_id) } : {}) };
}
function intentExact(input, required, optional = []) { exact(input, required, [...optional, 'actor_id']); }
function body(input) {
  const required = ['request_id', 'scope', 'expected_revision', 'kind'];
  const kind = input?.kind;
  if (kind === 'command') {
    intentExact(input, [...required, 'command']); return { ...base(input), kind, command: command(input.command) };
  }
  if (kind === 'companion_material') {
    intentExact(input, [...required, 'text', 'requested_option_id'], ['replaces_request_id', 'window_id']);
    if (typeof input.text !== 'string' || !input.text || input.text.trim() !== input.text
        || input.text.length > 3000 || input.text.includes('\0')) invalid();
    const window = Object.hasOwn(input, 'window_id');
    if (window && input.requested_option_id !== null) invalid();
    return { ...base(input), kind, text: input.text, requested_option_id: window ? null : id(input.requested_option_id),
      ...(window ? { window_id: id(input.window_id) } : {}),
      ...(Object.hasOwn(input, 'replaces_request_id') ? { replaces_request_id: id(input.replaces_request_id) } : {}) };
  }
  if (kind === 'companion_request') {
    intentExact(input, [...required, 'source_request_id'], ['confirm_unknown']);
    const fixed = { ...base(input), kind, source_request_id: id(input.source_request_id) };
    if (Object.hasOwn(input, 'confirm_unknown')) {
      if (typeof input.confirm_unknown !== 'boolean') invalid(); fixed.confirm_unknown = input.confirm_unknown;
    }
    return fixed;
  }
  if (kind === 'companion_continue') {
    intentExact(input, [...required, 'choice_request_id']);
    return { ...base(input), kind, choice_request_id: id(input.choice_request_id) };
  }
  if (kind === 'pending_response') {
    intentExact(input, [...required, 'window_id', 'decision', 'option_id']);
    if (!['accept', 'decline'].includes(input.decision)
        || input.decision === 'decline' && input.option_id !== null) invalid();
    return { ...base(input), kind, window_id: id(input.window_id), decision: input.decision,
      option_id: input.decision === 'accept' ? id(input.option_id) : null };
  }
  if (kind === 'opening_continue') {
    intentExact(input, [...required, 'opening_request_id']);
    return { ...base(input), kind, opening_request_id: id(input.opening_request_id) };
  }
  invalid();
}
function createWorld(manager, { beforePaid = async () => {}, canPay = () => true } = {}) {
  const active = new Map();
  return Object.freeze({
    view(input) {
      exact(input, ['scope']); return manager.request('/play/world?' + new URLSearchParams(scope(input.scope, false)), { timeoutMs: 15000 });
    },
    preview(input) {
      intentExact(input, ['scope', 'expected_revision', 'command']);
      const fixed = { scope: scope(input.scope, true), expected_revision: revision(input.expected_revision), command: command(input.command),
        ...(Object.hasOwn(input, 'actor_id') ? { actor_id: id(input.actor_id) } : {}) };
      return manager.request('/play/world/preview', { method: 'POST', body: fixed });
    },
    act(input) {
      const fixed = body(input), signature = JSON.stringify(fixed), old = active.get(fixed.request_id);
      if (old) { if (old.signature !== signature) invalid(); return old.promise; }
      const row = { signature, promise: null }; active.set(fixed.request_id, row);
      row.promise = Promise.resolve().then(async () => {
        if (fixed.kind === 'companion_request') {
          try { await beforePaid(); }
          catch (error) {
            throw Object.assign(new Error('当前模型设置尚未准备好，本次请求还没有开始。'),
              { code: error.code || 'MODEL_SETTINGS_PENDING',
                publicDetail: '当前模型设置尚未准备好，本次请求还没有开始。', not_started: true });
          }
          if (!canPay()) throw Object.assign(new Error('请先保存当前叙述用途设置，再让他考虑。'),
            { code: 'MODEL_SETTINGS_PENDING', publicDetail: '请先保存当前叙述用途设置，再让他考虑。', status: 409, not_started: true });
        }
        return manager.request('/play/world/act', { method: 'POST', body: fixed, timeoutMs: 60000 });
      }).finally(() => active.delete(fixed.request_id));
      return row.promise;
    },
    requestStatus(input) {
      exact(input, ['scope', 'request_id']);
      return manager.request('/play/world/requests/' + encodeURIComponent(id(input.request_id))
        + '?' + new URLSearchParams(scope(input.scope, false)));
    },
  });
}
module.exports = { CHANNELS, createWorld };
