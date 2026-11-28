import { messagesRoleOptions } from './messages-parameters.js';
import { kimiEffort } from './kimi-cli-options.js';
export const providerDefinitions = {
  claude_cli: { id: 'claude-cli', label: 'Claude Code CLI（本机配置：登录或自定义服务）', model: '' },
  codex_cli: { id: 'codex-cli', label: 'Codex CLI（本机已登录，无密钥）', model: '' },
  kimi_cli: { id: 'kimi-cli', label: 'Kimi Code CLI', model: '' },
  anthropic: { id: 'anthropic-main', label: 'Anthropic Messages 兼容接口', model: '' },
  'openai-compatible': { id: 'local-oai', label: 'OpenAI 兼容接口', model: 'local-model' },
  google_vertex: { id: 'google-vertex', label: 'Google Vertex AI · Gemini / Claude', model: '' },
  google_gemini: { id: 'google-gemini', label: 'Google Gemini API · 原生 v1beta', model: '' },
  openai_responses: { id: 'openai-responses', label: 'OpenAI Responses', model: '' },
  azure_openai: { id: 'azure-openai', label: 'Azure OpenAI', model: '' },
};

export const isCliProvider = kind => ['claude_cli', 'codex_cli', 'kimi_cli'].includes(kind);
export const isHttpProvider = kind => Object.hasOwn(providerDefinitions, kind) && !isCliProvider(kind);
export const supportsThinking = kind => isHttpProvider(kind);
export const supportsHttpEffort = kind => isHttpProvider(kind) && kind !== 'anthropic';
export const supportsChatCompat = kind => ['openai-compatible', 'azure_openai'].includes(kind);
export const isVertexClaude = (kind, model) => kind === 'google_vertex' && /(?:^claude-|(?:^|\/)publishers\/anthropic\/)/.test(model?.trim() || '');
export const usesAdc = (kind, options) => kind === 'google_vertex' && options?.auth_mode === 'adc';
export const httpEfforts = ['none', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max'];
export const providerSupportsPurpose = (kind, purpose) => purpose === 'director_probe'
  ? ['openai-compatible', 'anthropic', 'claude_cli', 'codex_cli', 'kimi_cli'].includes(kind)
  : ['codex_cli', 'kimi_cli'].includes(kind) ? ['beat', 'director', 'director_light', 'sidequest_gen', 'memory', 'reading', 'speech_translation'].includes(purpose)
    : purpose !== 'embedding' || ['openai-compatible', 'azure_openai', 'google_gemini', 'google_vertex'].includes(kind);

export function cleanProviderOptions(options) {
  const result = {};
  for (const name of ['preset', 'auth_mode', 'project_id', 'location', 'api_version']) {
    const value = options?.[name]?.trim();
    if (value) result[name] = value;
  }
  const compat = {};
  for (const name of ['max_tokens_field', 'developer_role', 'thinking_format']) {
    const value = options?.compat?.[name];
    if (value !== undefined && value !== '') compat[name] = value;
  }
  if (Object.keys(compat).length) result.compat = compat;
  return result;
}

export const optionsIdentity = options => JSON.stringify(cleanProviderOptions(options));

export function defaultProviderAddress(kind, options) {
  return kind === 'anthropic' ? 'https://api.anthropic.com' :
    kind === 'google_gemini' ? 'https://generativelanguage.googleapis.com/' + (options?.api_version || 'v1beta') : '';
}

export function addressIdentity(kind, address, options) {
  const raw = address?.trim() || defaultProviderAddress(kind, options);
  try {
    const url = new URL(raw);
    return JSON.stringify([url.origin, url.pathname.replace(/\/+$/, ''), url.search]);
  } catch { return raw; }
}

export function checkedProviderAddress(kind, address) {
  if (isCliProvider(kind)) return null;
  const base = address?.trim() || '';
  if (!base && ['anthropic', 'google_vertex', 'google_gemini'].includes(kind)) return null;
  try {
    const url = new URL(base);
    if (base.length > 2048 || /[\x00-\x1f\x7f]/.test(base) || !(kind === 'google_vertex' ? ['https:'] : ['http:', 'https:']).includes(url.protocol)
      || /\/\/[^/?#]*@/.test(base) || url.username || url.password || base.includes('#')
      || base.includes('?') && !supportsChatCompat(kind) && kind !== 'openai_responses'
      || [...url.searchParams.keys()].some(key => /^(?:key|apikey|token|accesstoken|refreshtoken|authorization|password|signature|sig)$/i.test(key.replace(/[-_]/g, '')))) throw new Error();
  } catch { throw new Error('请填写当前接口支持的有效 API 地址；密钥请选用软件密钥库。'); }
  return base;
}

export function providerDraftConfig(draft) {
  const options = isCliProvider(draft.kind) ? {} : cleanProviderOptions(draft.options);
  if (usesAdc(draft.kind, options) && !options.project_id) throw new Error('使用 gcloud ADC 需要填写 Project ID。');
  return { kind: draft.kind, base_url: checkedProviderAddress(draft.kind, draft.url),
    key_ref: isCliProvider(draft.kind) || usesAdc(draft.kind, options) || !draft.keyName?.trim() ? null
      : { store: draft.keyStore || 'os_keychain', name: draft.keyName.trim() },
    ...(Object.keys(options).length ? { options } : {}) };
}

export const purposeDefinitions = {
  beat: '故事正文（演员）', memory: '记忆整理', embedding: '记忆插件 · Embedding 模型配置', reading: '独立解读',
  speech_translation: '旁白翻译', scene: '场景规划', event_gen: '按需事件', sidequest_gen: '支线生成',
  director: '主导演', director_light: '轻指导', director_probe: '正文探针',
};
export const DEFAULT_TRANSLATION = Object.freeze({ key_ref: null, monthly_char_limit: 450000 });
export function normalizedTranslation(settings) {
  return {
    key_ref: settings?.translation?.key_ref || null,
    monthly_char_limit: Number.isInteger(settings?.translation?.monthly_char_limit)
      ? settings.translation.monthly_char_limit
      : 450000,
  };
}
export const directorProbeDefaults = Object.freeze({
  model: 'deepseek-flash', reasoning_effort: 'max', thinking: 'enabled', maxOutputTokens: 'omitted', timeoutMs: 600000,
});
export const directorProbeNote = '正文探针需要独立保存 CLI 或 HTTP 连接，并在按需导演开启后启用。HTTP 沿用专用检查参数，Codex 明确请求 Max，Kimi 使用已保存且实际可用的档位或 CLI 当前配置，Claude 沿用本机 CLI 配置；连接测试只说明该连接是否收到回复。';
export const embeddingDefaults = Object.freeze({ base_url: 'https://api.oaipro.com/v1', model: 'text-embedding-3-large', dimensions: 256 });
export const narrativeStyleOptions = Object.freeze([
  { value: 'modular', label: '场景化与文风预设' },
]);
export const normalizeNarrativeStyle = () => 'modular';
export const narrativeStyleLabel = value => ({ default: '默认文风（历史快照）', sultan: '苏丹文风（历史快照）', modular: '场景化与文风预设' })[value] || value || '场景化与文风预设';

export function buildNarrativeStylePatch(settings, style) {
  if (!['default', 'sultan', 'modular'].includes(style)) throw new Error('请选择现有场景化路径。');
  return { rules: { ...settings.rules, narrative_style: normalizeNarrativeStyle(style) } };
}

export function providerForKind(settings, kind, purpose = 'beat') {
  return settings?.providers?.find(item => item.id === settings.roles?.[purpose]?.provider && item.kind === kind);
}

export function providerKeyName(configured, kind) {
  return isCliProvider(kind) ? '' : configured ? configured.key_ref?.name || '' : providerDefinitions[kind].id;
}

export function rolesUsing(settings, id) {
  return Object.keys(settings?.roles || {}).filter(purpose => settings.roles[purpose]?.provider === id);
}

function uniqueName(base, used) {
  let value = base;
  for (let suffix = 2; used.includes(value); suffix++) value = `${base}-${suffix}`;
  return value;
}

export function privateKeyName(settings, purpose, names = []) {
  return uniqueName(`${purpose}-key`, [...names, ...(settings.providers || []).map(p => p.key_ref?.name).filter(Boolean)]);
}

export function nativeAnthropicAddress(kind, address) {
  if (kind !== 'anthropic') return false;
  try { return new URL(address?.trim() || 'https://api.anthropic.com').hostname.toLowerCase() === 'api.anthropic.com'; }
  catch { return false; }
}

function outputBinding(provider, role) {
  return JSON.stringify([provider?.id, provider?.kind, addressIdentity(provider?.kind, provider?.base_url, provider?.options),
    provider?.kind === 'kimi_cli' ? role?.model || null : role?.model?.trim() || null]);
}

function withOutputParameter(settings, purpose, provider, role, value) {
  const previous = settings.roles?.[purpose], oldProvider = settings.providers?.find(row => row.id === previous?.provider);
  if (!provider) throw new Error('请选择已保存的模型连接。');
  if (!isHttpProvider(provider.kind) || purpose === 'embedding') {
    if (value !== undefined && value !== '') throw new Error('此接口不使用文本输出参数。');
    return role;
  }
  if (value === undefined) {
    if (previous && outputBinding(oldProvider, previous) === outputBinding(provider, role) && Object.hasOwn(previous, 'max_output_tokens')) role.max_output_tokens = previous.max_output_tokens;
    return role;
  }
  if (typeof value === 'string' && value.trim() === '') return role;
  if (typeof value !== 'number' && (typeof value !== 'string' || !/^\d+$/.test(value.trim()))) throw new Error('输出 token 数请填写正整数，或清空以省略。');
  const number = Number(value);
  if (!Number.isSafeInteger(number) || number <= 0) throw new Error('输出 token 数请填写正整数，不能用0或null代替留空。');
  role.max_output_tokens = number;
  return role;
}

export function buildPurposeSettings({ settings, purpose, providerId, providerDraft, model = '', dimensions, maxOutputTokens, thinking, outputConfig, reasoningEffort, clearUnsupportedCli = false, editMode = 'private', inherit = false }) {
  if (!Object.hasOwn(purposeDefinitions, purpose)) throw new Error('请选择模型用途。');
  if (inherit && ['memory', 'director_light', 'sidequest_gen'].includes(purpose)) return { roles: { [purpose]: null } };
  const existing = settings.providers?.find(item => item.id === providerId);
  if (!existing && !providerDraft) throw new Error('请先选择或添加连接。');
  const draft = providerDraft || existing;
  if (draft.key_ref?.store === 'env') throw new Error('请在软件中填写并保存API key；不会读取系统环境变量。');
  if (!providerSupportsPurpose(draft.kind, purpose)) throw new Error(isCliProvider(draft.kind) ? '所选CLI暂不支持这个用途，请选择此用途支持的连接。' : '语义检索需要支持向量的兼容接口。');
  if (purpose === 'embedding' && isVertexClaude(draft.kind, model)) throw new Error('请选择 Vertex 的向量模型。');
  const configured = { ...(existing || {}), kind: draft.kind,
    base_url: isCliProvider(draft.kind) ? null : draft.base_url?.trim() || null,
    key_ref: isCliProvider(draft.kind) || usesAdc(draft.kind, draft.options) ? null : draft.key_ref || null };
  const options = isCliProvider(draft.kind) ? {} : cleanProviderOptions(Object.hasOwn(draft, 'options')
    ? draft.options : draft.kind === existing?.kind ? existing.options : undefined);
  if (Object.keys(options).length) configured.options = options;
  else if (optionsIdentity(existing?.options) !== optionsIdentity(options)) delete configured.options;
  const changed = existing && (['kind', 'base_url', 'key_ref'].some(key => JSON.stringify(existing[key] ?? null) !== JSON.stringify(configured[key]))
    || optionsIdentity(existing.options) !== optionsIdentity(configured.options));
  if (!changed && existing) {
    // Keep absent fields and their original shapes when only the role changes.
    for (const key of ['base_url', 'key_ref', 'options']) {
      if (Object.hasOwn(existing, key)) configured[key] = existing[key];
      else delete configured[key];
    }
  }
  const shared = existing && rolesUsing(settings, existing.id).some(role => role !== purpose);
  const fork = !existing || changed && shared && editMode !== 'shared';
  const id = fork ? uniqueName(`${purpose}-${draft.kind.replaceAll('_', '-')}`, (settings.providers || []).map(p => p.id)) : existing.id;
  configured.id = id;
  const role = { provider: id, model: draft.kind === 'kimi_cli' ? model || null : model.trim() || null };
  if (purpose === 'embedding') role.dimensions = dimensions === '' || dimensions == null ? null : Number(dimensions);
  withOutputParameter(settings, purpose, configured, role, maxOutputTokens);
  const previous = settings.roles?.[purpose], oldProvider = settings.providers?.find(row => row.id === previous?.provider);
  if (configured.kind === 'kimi_cli' && !clearUnsupportedCli && previous && outputBinding(oldProvider, previous) === outputBinding(configured, role)
      && ['max_output_tokens', 'thinking', 'output_config'].some(name => Object.hasOwn(previous, name))) throw new Error('原Kimi用途含不支持的输出／Messages参数，请明确清除后再保存。');
  const sameBinding = outputBinding(oldProvider, previous) === outputBinding(configured, role);
  if (purpose !== 'embedding') {
    const nativeMessages = configured.kind === 'anthropic' || isVertexClaude(configured.kind, model);
    Object.assign(role, messagesRoleOptions({
      kind: supportsThinking(configured.kind) ? 'anthropic' : configured.kind, previous, sameBinding,
      thinking, outputConfig: nativeMessages ? outputConfig : '', maxOutputTokens: role.max_output_tokens,
    }));
    if (supportsHttpEffort(configured.kind) && !nativeMessages) {
      const effort = reasoningEffort === undefined ? outputConfig?.effort ?? (sameBinding ? previous?.output_config?.effort ?? previous?.reasoning_effort : '') : reasoningEffort;
      if (effort !== undefined && effort !== '') {
        if (!httpEfforts.includes(effort)) throw new Error('请选择当前接口支持的思考档位。');
        // The Host settings route accepts this role object for HTTP providers.
        role.output_config = { effort };
      }
    }
  }
  if (configured.kind === 'kimi_cli') Object.assign(role, kimiEffort(reasoningEffort, previous, sameBinding));
  if (configured.kind === 'codex_cli') {
    const value = reasoningEffort === undefined && outputBinding(oldProvider, previous) === outputBinding(configured, role) ? previous?.reasoning_effort : reasoningEffort;
    if (value !== undefined && value !== '') {
      if (typeof value !== 'string' || !value.trim() || value !== value.trim() || value.length > 256 || /[\x00-\x1f\x7f]/.test(value)) throw new Error('Codex思考档位需为CLI支持的精确值，或留空。');
      role.reasoning_effort = value;
    }
  }
  const roles = { [purpose]: role };
  if (changed && shared && editMode === 'shared') for (const other of rolesUsing(settings, id)) if (other !== purpose) {
    roles[other] = { ...settings.roles[other] };
    if (outputBinding(existing, roles[other]) !== outputBinding(configured, roles[other])) {
      delete roles[other].max_output_tokens; delete roles[other].thinking; delete roles[other].output_config; delete roles[other].reasoning_effort;
    }
  }
  return { providers: fork ? [...(settings.providers || []), configured] : settings.providers.map(item => item.id === id ? configured : item), roles };
}

export function buildBeatSettings({ settings, provider, model, baseUrl, keyName, keyStore, options, cap, recent, autoBeginForcedEncounter, voicePerformance, narrativeStyle }) {
  const existing = providerForKind(settings, provider);
  return { ...buildPurposeSettings({ settings, purpose: 'beat', providerId: existing?.id, model,
    providerDraft: { kind: provider, base_url: baseUrl, options: options ?? existing?.options, key_ref: provider !== 'claude_cli' && keyName.trim()
      ? { store: keyStore || existing?.key_ref?.store || 'os_keychain', name: keyName.trim() } : null } }),
    rules: { ...settings.rules, check_proposal_cap: Number(cap), recent_beats: Number(recent),
      auto_begin_forced_encounter: autoBeginForcedEncounter ?? settings.rules?.auto_begin_forced_encounter ?? false,
      voice_performance: voicePerformance ?? settings.rules?.voice_performance ?? false,
      narrative_style: normalizeNarrativeStyle(narrativeStyle ?? settings.rules?.narrative_style) } };
}
import { DEFAULT_SPEECH } from './audio-controller.js';


export function normalizedSpeech(settings) {
  return { ...DEFAULT_SPEECH, ...(settings?.speech || {}), voices: { ...DEFAULT_SPEECH.voices, ...(settings?.speech?.voices || {}) } };
}

export function buildVoiceSettingsPatch(settings, draft) {
  const speech = { ...normalizedSpeech(settings), ...draft.speech, model: 'eleven_v4',
    voices: { ...normalizedSpeech(settings).voices, ...(draft.speech?.voices || {}) } };
  const providers = [...(settings.providers || [])];
  let selected = draft.translationProvider || '';
  if (selected === '__new__') {
    const base = draft.translationId?.trim() || 'speech-translation';
    selected = base;
    for (let suffix = 2; providers.some(provider => provider.id === selected); suffix += 1) selected = `${base}-${suffix}`;
    const kind = draft.translationKind || 'openai-compatible';
    providers.push({ id: selected, kind, base_url: isCliProvider(kind) ? null : draft.translationUrl?.trim() || null,
      key_ref: isCliProvider(kind) ? null : draft.translationKeyRef || null });
  }
  const selectedProvider = providers.find(provider => provider.id === selected), rawModel = draft.translationModel || '';
  const translationModel = selectedProvider?.kind === 'kimi_cli' ? rawModel : rawModel.trim();
  if (selected && !isCliProvider(selectedProvider?.kind) && !translationModel) throw new Error('请明确填写旁白翻译模型名称。');
  const role = selected ? { provider: selected, model: translationModel || null } : null;
  if (role && !providerSupportsPurpose(selectedProvider?.kind, 'speech_translation')) throw new Error('所选连接尚不支持旁白翻译。');
  const previous = settings.roles?.speech_translation, previousProvider = settings.providers?.find(provider => provider.id === previous?.provider);
  if (role && outputBinding(previousProvider, previous) === outputBinding(selectedProvider, role)) {
    for (const key of ['thinking', 'output_config', 'reasoning_effort']) {
      if (previous?.[key] !== undefined) role[key] = previous[key];
    }
  }
  if (role) withOutputParameter(settings, 'speech_translation', providers.find(provider => provider.id === selected), role, undefined);
  return { speech, providers, roles: { speech_translation: role },
    rules: { ...settings.rules, voice_performance: draft.voicePerformance === true } };
}

export async function loadVoicePages(request, { signal } = {}) {
  const voices = [], ids = new Set(), cursors = new Set();
  let cursor = null, modelAvailable = true;
  for (let page = 0; page < 100; page += 1) {
    if (signal?.aborted) throw new DOMException('Cancelled', 'AbortError');
    const response = await request(`/speech/voices${cursor ? `?cursor=${encodeURIComponent(cursor)}` : ''}`, undefined, { signal });
    if (!Array.isArray(response?.voices) || typeof response.model_available !== 'boolean') throw new Error('声音列表暂未完整返回，请重新读取。');
    modelAvailable = modelAvailable && response.model_available;
    for (const voice of response.voices) if (typeof voice?.voice_id === 'string' && typeof voice.name === 'string' && !ids.has(voice.voice_id)) {
      ids.add(voice.voice_id); voices.push({ voice_id: voice.voice_id, name: voice.name });
    }
    if (response.next_cursor == null || response.next_cursor === '') return { voices, modelAvailable };
    if (typeof response.next_cursor !== 'string' || cursors.has(response.next_cursor)) throw new Error('声音分页没有前进，请稍后重试。');
    cursor = response.next_cursor; cursors.add(cursor);
  }
  throw new Error('声音列表过长，请稍后重新读取。');
}

function voiceCatalogKey(settings) {
  const ref = settings?.speech?.key_ref;
  return ref?.name ? `dnd.voice-catalog.v1:${ref.store}:${ref.name}` : null;
}
export function readVoiceCatalog(settings, storage) {
  try {
    const key = voiceCatalogKey(settings);
    const rows = key ? JSON.parse(storage?.getItem(key) || '[]') : [];
    return Array.isArray(rows) ? rows.filter(row => typeof row?.voice_id === 'string' && typeof row.name === 'string').slice(0, 10000) : [];
  } catch { return []; }
}
export function saveVoiceCatalog(settings, voices, storage) {
  try { const key = voiceCatalogKey(settings); if (key) storage?.setItem(key, JSON.stringify(voices.map(({ voice_id, name }) => ({ voice_id, name })))); } catch { /* Names can be refreshed without blocking playback. */ }
}
