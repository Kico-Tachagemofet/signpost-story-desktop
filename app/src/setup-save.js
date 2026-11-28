import { buildSetupPatch, rolesForStep } from './setup-model.js';
import { isCliProvider } from './settings.js';

const operationId = prefix => `${prefix}-${globalThis.crypto.randomUUID()}`;
const message = result => result?.errors?.map(row => row.reason).join('；') || result?.detail || '原保存尚未确认，请查询原操作。';

export async function saveSetupKey({ host, purpose, name, value, onSecretReceipt, onSecretPending, onSecretCommitted }) {
  if (!/^[A-Za-z0-9][A-Za-z0-9_.-]{0,95}$/.test(name || '') || !value) throw new Error('请填写API Key草稿并核对软件引用名称。');
  const operation_id = operationId('setup-key');
  onSecretPending?.(purpose, name, operation_id);
  onSecretReceipt?.({ operation_id, status: 'unknown' });
  const result = await host.secrets.set({ name, value, operation_id });
  onSecretReceipt?.({ operation_id, status: 'unknown', ...result });
  if (result.ok === false || result.status !== 'committed' || result.usable === false) throw new Error(message(result));
  const ref = { store: 'os_keychain', name };
  onSecretCommitted?.(purpose, ref);
  return ref;
}

// This function performs only the explicit Save-and-continue operation. It never
// starts a connection probe, actor, director review, voice sample or model call.
export async function saveSetupDraft({ host, client, settings, step, draft, onSettingsReceipt, onSecretReceipt, onSaved, onSecretPending, onSecretCommitted }) {
  const changes = buildSetupPatch(settings, step, draft); // Validate all role drafts before storing any key.
  if (step === 'director' && draft.modeChanged && draft.mode !== 'on' && settings.director?.probe?.enabled) throw new Error('正文探针仍开着；先在可选增强里明确关闭探针，再关闭按需导演。');
  if (step === 'extras' && draft.probeChanged && draft.probeEnabled && settings.director?.mode !== 'on') throw new Error('先在第2步明确开启按需导演，再开启正文探针。');
  let saved = settings;
  const keyWrites = rolesForStep(settings, step, draft).filter(role => !role.inherit && !isCliProvider(role.kind) && role.secret)
    .map(role => ({ purpose: role.purpose, name: role.keyName.trim(), value: role.secret }));
  if (step === 'extras' && draft.speechSecret) keyWrites.push({ purpose: 'voice', name: draft.speechKeyName, value: draft.speechSecret });
  for (const key of keyWrites) {
    await saveSetupKey({ host, ...key, onSecretReceipt, onSecretPending, onSecretCommitted });
  }
  if (Object.keys(changes).length) {
    const operation_id = operationId('setup-settings');
    onSettingsReceipt?.({ operation_id, status: 'unknown' });
    const result = await host.settings.set(changes, { operation_id, expected_settings: settings });
    onSettingsReceipt?.({ operation_id, status: result.errors ? 'not_started' : 'unknown', ...result });
    if (result.ok === false || result.status !== 'committed' || result.usable === false || !result.settings) throw new Error(message(result));
    saved = result.settings; onSaved?.(saved);
  }
  const configure = step === 'director' && draft.modeChanged ? () => client.setDirectorMode(draft.mode)
    : step === 'extras' && draft.probeChanged ? () => client.setDirectorProbe(draft.probeEnabled) : null;
  if (configure) {
    let result;
    try { result = await configure(); }
    catch (failure) {
      // The existing client owns this operation ID; read its original receipt,
      // never issue a replacement write or repeat a model operation here.
      try { const receipt = await host.settings.saveStatus?.(); if (receipt?.operation_id) onSettingsReceipt?.(receipt); } catch { /* Original receipt remains queryable in Settings. */ }
      throw new Error(`本步连接保存与功能开关分别处理。${failure?.message || '开关尚未确认，请查询原设置保存。'}`);
    }
    if (!result || result.ok === false || result.status !== 'committed' || result.usable === false || !result.settings) throw new Error(message(result));
    saved = result.settings;
    if (result.operation_id) onSettingsReceipt?.(result);
    onSaved?.(saved);
  }
  return saved;
}
