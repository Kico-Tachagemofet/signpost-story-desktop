'use strict';
// Metadata and explicit local key operations. No plaintext value getter.
const fs = require('node:fs');
const path = require('node:path');
const { isDeepStrictEqual } = require('node:util');
const { LocalSave, operationId, byteHash } = require('./local-save.cjs');
const KEY = /^[A-Za-z0-9][A-Za-z0-9_.-]{0,95}$/;
const PURPOSES = ['beat', 'memory', 'embedding', 'reading', 'speech_translation', 'scene', 'event_gen',
  'sidequest_gen', 'director', 'director_light', 'director_probe'];
const object = value => value && typeof value === 'object' && !Array.isArray(value);
const fail = (id, error, detail, extra = {}) => ({ ok: false, status: 'not_started', operation_id: id, error, detail, ...extra });

function references(settings, keyId) {
  const roles = settings.roles || {};
  const result = [];
  for (const provider of settings.providers || []) {
    if (provider.key_ref?.store !== 'os_keychain' || provider.key_ref.name !== keyId) continue;
    const purposes = [], inherited = [];
    for (const purpose of PURPOSES) {
      const effective = !Object.hasOwn(roles, purpose) && purpose === 'memory' ? 'beat'
        : !Object.hasOwn(roles, purpose) && purpose === 'director_light' ? 'director' : purpose;
      if (roles[effective]?.provider !== provider.id) continue;
      purposes.push(purpose);
      if (effective !== purpose) inherited.push(purpose);
    }
    result.push({ kind: 'provider', connection_id: provider.id, purposes: purposes.sort(), inherited_purposes: inherited.sort() });
  }
  if (settings?.speech?.key_ref?.store === 'os_keychain' && settings.speech.key_ref.name === keyId) {
    result.push({ kind: 'speech', connection_id: 'speech', purposes: ['speech'], inherited_purposes: [] });
  }
  if (settings?.translation?.key_ref?.store === 'os_keychain' && settings.translation.key_ref.name === keyId) {
    result.push({ kind: 'translation', connection_id: 'google-translate', purposes: ['st_translation'], inherited_purposes: [] });
  }
  return result.sort((a, b) => (a.kind + ':' + a.connection_id).localeCompare(b.kind + ':' + b.connection_id));
}

class KeyLabels {
  constructor(dataDir) {
    this.filename = path.join(dataDir, 'settings', 'secret-labels.json');
    this.saves = new LocalSave(this.filename, 'secret-labels');
    this.labels = {}; this.baseSha = null; this.warning = null;
    this.load();
  }
  load() {
    try {
      const bytes = fs.readFileSync(this.filename);
      const value = JSON.parse(bytes.toString('utf8'));
      if (value.schema !== 'secret-labels/1' || !object(value.labels)
          || Object.entries(value.labels).some(([id, label]) => !KEY.test(id) || !validLabel(label))) throw new Error('invalid labels');
      this.labels = value.labels; this.baseSha = byteHash(bytes); this.warning = null;
    } catch (error) {
      if (error.code === 'ENOENT') { this.labels = {}; this.baseSha = null; this.warning = null; }
      else this.warning = 'KEY_LABELS_UNREADABLE';
    }
  }
  name(id) { return Object.hasOwn(this.labels, id) ? this.labels[id] : id; }
  rename(input) {
    const id = operationId(input?.operation_id);
    const prior = this.saves.preflight(id);
    if (prior) return prior;
    if (this.warning) return fail(id, this.warning, '密钥显示名称记录暂不可读；原密钥未改动。');
    if (input.expected_display_name !== this.name(input.key_id)) return fail(id, 'KEY_LABEL_CHANGED',
      '显示名称已变化，请刷新后再改名。', { current_display_name: this.name(input.key_id) });
    const next = { ...this.labels, [input.key_id]: input.display_name.trim() };
    const serialized = JSON.stringify({ schema: 'secret-labels/1', labels: next });
    const saved = this.saves.save(serialized, id, this.baseSha);
    if (!saved.ok || saved.status !== 'committed') return saved;
    this.labels = next; this.baseSha = byteHash(serialized);
    return { ...saved, key_id: input.key_id, display_name: next[input.key_id] };
  }
  recover(id) {
    const pending = this.saves.pending();
    if (pending) {
      try {
        const value = JSON.parse(Buffer.from(pending.payload_b64, 'base64').toString('utf8'));
        if (value.schema !== 'secret-labels/1' || !object(value.labels)
            || Object.entries(value.labels).some(([key, label]) => !KEY.test(key) || !validLabel(label))) throw new Error('invalid labels');
      } catch { return fail(id, 'LOCAL_SAVE_INVALID', '待恢复的显示名称记录需要核对，原密钥未改动。'); }
    }
    const result = this.saves.recover(id);
    if (result.status === 'committed') {
      this.load();
      if (this.warning) return { ...result, usable: false, warning: this.warning };
    }
    return result;
  }
}

function validLabel(value) { return typeof value === 'string' && value.trim().length > 0
  && value.length <= 80 && !/[\x00-\x1f\x7f]/.test(value); }
function sameReferences(expected, actual) { return Array.isArray(expected) && isDeepStrictEqual(expected, actual); }

function createKeyManager({ dataDir, settingsStore, secretsStore, synchronize = async result => result }) {
  const labels = new KeyLabels(dataDir);
  const refs = key => references(settingsStore.get(), key);
  const exists = key => secretsStore.list().includes(key);
  const after = async result => result.ok && result.status === 'committed' ? synchronize(result) : result;
  const scope = input => input?.scope == null || input.scope === 'keys' ? 'keys' : input.scope === 'labels' ? 'labels' : null;
  function pendingChanges(operation = null) {
    const pending = secretsStore.saves.pending();
    if (!pending || operation != null && pending.operation_id !== operation) return [];
    const next = JSON.parse(Buffer.from(pending.payload_b64, 'base64').toString('utf8'));
    if (!object(next) || Object.entries(next).some(([id, value]) => !KEY.test(id) || typeof value !== 'string')) throw new Error('invalid pending keys');
    const previous = secretsStore.entries;
    return Object.keys(previous).filter(id => !Object.hasOwn(next, id) || next[id] !== previous[id]).map(key_id => ({
      key_id, kind: Object.hasOwn(next, key_id) ? 'replace' : 'remove', references: refs(key_id),
    }));
  }
  return Object.freeze({
    describe() {
      const names = secretsStore.list(), settings = settingsStore.get();
      const ids = new Set((settings.providers || []).filter(row => row.key_ref?.store === 'os_keychain').map(row => row.key_ref.name));
      if (settings.speech?.key_ref?.store === 'os_keychain' && settings.speech.key_ref.name) ids.add(settings.speech.key_ref.name);
      if (settings?.translation?.key_ref?.store === 'os_keychain' && settings.translation.key_ref.name) ids.add(settings.translation.key_ref.name);
      return { keys: names.map(key_id => { const usage = references(settings, key_id); return {
        key_id, display_name: labels.name(key_id), masked: '••••••••', present: true,
        references: usage, can_delete: usage.length === 0 && secretsStore.usable !== false,
      }; }), unresolved_references: [...ids].filter(key => !names.includes(key)).sort().map(key_id => ({
        key_id, references: references(settings, key_id),
      })), usable: secretsStore.usable !== false, ...(labels.warning ? { labels_warning: labels.warning } : {}) };
    },
    rename(input) {
      const id = operationId(input?.operation_id);
      if (!object(input) || Object.keys(input).some(key => !['operation_id', 'key_id', 'display_name', 'expected_display_name'].includes(key))
          || !KEY.test(input.key_id || '') || !validLabel(input.display_name) || typeof input.expected_display_name !== 'string') {
        return fail(id, 'INVALID_KEY_LABEL', '请填写有效的显示名称；密钥引用保持不变。');
      }
      if (!exists(input.key_id)) return fail(id, 'KEY_NOT_FOUND', '没有这个本机密钥。');
      return labels.rename(input);
    },
    async set(input) {
      const id = operationId(input?.operation_id);
      if (!object(input) || Object.keys(input).some(key => !['operation_id', 'name', 'value', 'confirm_replace', 'expected_references'].includes(key))
          || !KEY.test(input.name || '')) return fail(id, 'invalid_secret', '请检查密钥名称和保存内容。');
      const prior = secretsStore.saves.preflight(id);
      if (prior) return prior;
      const replacing = exists(input.name), actual = refs(input.name);
      if (replacing && input.confirm_replace !== true) return fail(id, 'KEY_REPLACE_CONFIRM_REQUIRED',
        '此密钥已存在，请先核对受影响连接并明确替换。', { references: actual });
      if (replacing && !sameReferences(input.expected_references, actual)) return fail(id, 'KEY_REFERENCES_CHANGED',
        '密钥引用已变化，请刷新影响清单后再确认。', { references: actual });
      const expected = replacing ? actual : null;
      return after(await secretsStore.set({ operation_id: id, name: input.name, value: input.value }, {
        beforeCommit: () => {
          const current = refs(input.name);
          if (replacing && !sameReferences(expected, current)) return { error: 'KEY_REFERENCES_CHANGED',
            detail: '保存前密钥引用已变化，原密钥未替换。', references: current };
          if (!replacing && exists(input.name)) return { error: 'KEY_REPLACE_CONFIRM_REQUIRED',
            detail: '同名密钥已由另一操作保存，请刷新后明确替换。', references: current };
          return null;
        },
      }));
    },
    async remove(name, options = {}) {
      const id = operationId(options?.operation_id);
      if (!KEY.test(name || '') || !object(options) || Object.keys(options).some(key => key !== 'operation_id')) {
        return fail(id, 'invalid_secret_name', '请检查密钥删除请求。');
      }
      const prior = secretsStore.saves.preflight(id);
      if (prior) return prior;
      const actual = refs(name);
      if (actual.length) return fail(id, 'KEY_IN_USE', '此密钥仍被使用，请先到所列连接中解绑。', { references: actual });
      if (!exists(name)) return fail(id, 'KEY_NOT_FOUND', '没有这个本机密钥。');
      return after(secretsStore.remove(name, { operation_id: id }));
    },
    saveStatus(input = {}) {
      const selected = scope(input);
      if (selected === 'labels') return labels.saves.status(input.operation_id ?? null);
      if (selected !== 'keys') return fail(input.operation_id, 'LOCAL_SAVE_INVALID', '保存记录范围需要检查。');
      const result = secretsStore.saveStatus(input.operation_id ?? null);
      if (result.status !== 'committed') {
        try { result.pending_key_changes = pendingChanges(input.operation_id ?? null); }
        catch { return { ...result, status: 'unknown', reason: 'KEY_RECOVERY_UNREADABLE' }; }
      }
      return result;
    },
    async recoverSave(input = {}) {
      const selected = scope(input);
      if (selected === 'labels') return labels.recover(input.operation_id);
      if (selected !== 'keys') return fail(input.operation_id, 'LOCAL_SAVE_INVALID', '保存记录范围需要检查。');
      if (secretsStore.saveStatus(input.operation_id ?? null).status !== 'committed') {
        let changes;
        try { changes = pendingChanges(input.operation_id ?? null); }
        catch { return fail(input.operation_id, 'KEY_RECOVERY_UNREADABLE', '待恢复的密钥记录需要核对，原内容保持。'); }
        const used = changes.filter(change => change.references.length);
        const removing = used.find(change => change.kind === 'remove');
        if (removing) return fail(input.operation_id, 'KEY_IN_USE', '原待删除密钥现在仍被使用，请先解绑。', removing);
        if (used.length > 1) return fail(input.operation_id, 'KEY_RECOVERY_REVIEW_REQUIRED', '此旧保存涉及多个使用中密钥，请保留记录核对。', { pending_key_changes: used });
        if (used.length && input.confirm_replace !== true) return fail(input.operation_id, 'KEY_REPLACE_CONFIRM_REQUIRED',
          '恢复此替换前请核对当前受影响连接。', used[0]);
        if (used.length && !sameReferences(input.expected_references, used[0].references)) return fail(input.operation_id,
          'KEY_REFERENCES_CHANGED', '恢复前引用已变化，请刷新影响清单。', used[0]);
      }
      return after(await secretsStore.recoverSave(input.operation_id));
    },
  });
}
module.exports = { createKeyManager, references };
