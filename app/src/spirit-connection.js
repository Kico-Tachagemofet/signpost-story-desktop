import { checkedProviderAddress, cleanProviderOptions, isCliProvider, isHttpProvider, isVertexClaude, nativeAnthropicAddress, optionsIdentity, usesAdc } from './settings.js';
import { projectFromServiceAccount, serviceChoices, serviceDraftPatch, serviceForDraft } from './model-ui.js';

export {
  isCliProvider,
  isVertexClaude,
  nativeAnthropicAddress,
  usesAdc,
  projectFromServiceAccount,
  serviceChoices,
  serviceDraftPatch,
  serviceForDraft,
};

export function readingConnection(settings) {
  const role = settings?.roles?.reading;
  const provider = settings?.providers?.find(item => item.id === role?.provider);
  return { mode: provider && !isCliProvider(provider.kind) ? 'api' : 'cli',
    kind: provider?.kind || 'claude_cli',
    model: role?.model || '', baseUrl: provider?.base_url || '', options: provider?.options || {}, maxOutputTokens: role?.max_output_tokens?.toString(),
    keyRef: provider && !sharedProvider(settings, provider.id) && !usesAdc(provider.kind, provider.options) ? provider.key_ref || null : null,
    providerId: provider?.id || null, configured: Boolean(provider && role) };
}

function sharedProvider(settings, id) {
  return Object.entries(settings?.roles || {}).some(([role, config]) => role !== 'reading' && config?.provider === id);
}

export function readingKeyName(settings, savedNames = []) {
  const used = new Set([...savedNames, ...(settings?.providers || []).map(provider => provider.key_ref?.name).filter(Boolean)]);
  let name = 'spirit-reading-key';
  for (let suffix = 2; used.has(name); suffix++) name = `spirit-reading-key-${suffix}`;
  return name;
}

// Reading has its own provider record. Editing it must not change a provider
// still referenced by narration, memory or voice translation.
export function buildReadingSettings(settings, draft) {
  const kind = draft.mode === 'cli' && !isCliProvider(draft.kind) ? 'claude_cli' : draft.kind;
  if (draft.mode === 'cli' ? !isCliProvider(kind) : !isHttpProvider(kind)) throw new Error('请选择本机 CLI 或已支持的 API 类型。');
  const model = (kind === 'kimi_cli' ? draft.model : draft.model.trim()) || null;
  if (!isCliProvider(kind) && !model) throw new Error('请填写解读模型名称。');
  const options = isCliProvider(kind) ? {} : cleanProviderOptions(draft.options);
  const adc = usesAdc(kind, options);
  if (adc && !options.project_id) throw new Error('使用 gcloud ADC 需要填写 Project ID。');
  const baseUrl = checkedProviderAddress(kind, draft.baseUrl);
  const providers = [...(settings?.providers || [])];
  const existingId = settings?.roles?.reading?.provider;
  const existing = providers.find(provider => provider.id === existingId);
  let id;
  if (existing && !sharedProvider(settings, existingId)) id = existingId;
  else {
    const base = isCliProvider(kind) ? 'spirit-reading-cli' : 'spirit-reading-api';
    id = base;
    for (let suffix = 2; providers.some(provider => provider.id === id); suffix++) id = `${base}-${suffix}`;
  }
  const provider = { id, kind, base_url: baseUrl, key_ref: isCliProvider(kind) || adc ? null : draft.keyRef || null,
    ...(Object.keys(options).length ? { options } : {}) };
  const index = providers.findIndex(value => value.id === id);
  if (index >= 0) providers[index] = provider; else providers.push(provider);
  const previous = settings?.roles?.reading, role = { provider: id, model };
  if (previous?.model === model && existing?.kind === kind && (existing.base_url || null) === baseUrl
      && optionsIdentity(existing.options) === optionsIdentity(options)) {
    for (const key of ['thinking', 'output_config', 'reasoning_effort', 'max_output_tokens']) {
      if (previous[key] !== undefined) role[key] = previous[key];
    }
  }
  if (!isCliProvider(kind) && draft.maxOutputTokens !== undefined) {
    if (draft.maxOutputTokens === '') delete role.max_output_tokens;
    else if (!Number.isSafeInteger(Number(draft.maxOutputTokens)) || Number(draft.maxOutputTokens) <= 0)
      throw new Error('输出 token 数请填写正整数，或清空以省略。');
    else role.max_output_tokens = Number(draft.maxOutputTokens);
  }
  return { providers, roles: { reading: role } };
}
