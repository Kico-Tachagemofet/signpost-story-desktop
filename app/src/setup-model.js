import { messagesDraftFields, messagesDraftParameters } from './messages-parameters.js';
import { messagesServiceNeedsAddress, serviceDraftPatch, serviceForDraft, purposeInfo } from './model-ui.js';
import { buildPurposeSettings, isCliProvider, isVertexClaude, normalizeNarrativeStyle, normalizedSpeech, providerDefinitions, providerDraftConfig, providerSupportsPurpose, supportsHttpEffort, supportsThinking, usesAdc } from './settings.js';

export const setupSteps = [
  ['actor', '演员连接', '让故事先运行起来'], ['director', '按需导演', '决定是否增加指导'],
  ['style', '故事笔触', '选择后续正文的写法'], ['memory', '记忆与资料', '选择整理与查找方式'],
  ['extras', '可选增强', '按需配置检查、声音与解读'], ['summary', '核对与开始', '看清保存、同步和缺口'],
];

export const styleDescriptions = {
  modular: '统一使用场景化与文风预设。有效的v2按需导演指导可安排0–2个场景块、规模、软篇幅与停点；演员按指导表达，不自己挑菜单。没有选块时仍有统一基础协议和模型适配。保存不自动调用导演，新版本待后续采用；历史与已冻结请求保持原快照。影子与旧拍前模式不提供这条按需选块路由。',
};

export const modelGuidance = Object.fromEntries(Object.entries(purposeInfo).map(([purpose, info]) => [purpose, { why: info.advice, candidates: [] }]));

export function savedReasoningEffort(kind, model, role) {
  return role?.reasoning_effort || (supportsHttpEffort(kind) && !isVertexClaude(kind, model) ? role?.output_config?.effort || '' : '');
}

export function roleDraftParameters(draft) {
  const text = draft.purpose !== 'embedding';
  const messages = draft.kind === 'anthropic' || isVertexClaude(draft.kind, draft.model);
  const options = text && supportsThinking(draft.kind) ? { ...draft, outputEffort: messages ? draft.outputEffort : '' }
    : draft.kind === 'kimi_cli' ? draft : messagesDraftFields();
  return { ...messagesDraftParameters(options),
    reasoningEffort: ['codex_cli', 'kimi_cli'].includes(draft.kind) || text && supportsHttpEffort(draft.kind) && !messages ? draft.reasoningEffort : undefined,
    clearUnsupportedCli: draft.clearUnsupportedCli === true,
    maxOutputTokens: draft.kind === 'kimi_cli' || text && !isCliProvider(draft.kind) ? draft.maxOutputTokens : '' };
}

export function createRoleDraft(settings, purpose, names = []) {
  const upstream = purpose === 'memory' ? 'beat' : (purpose === 'director_light' || purpose === 'sidequest_gen') ? 'director' : null;
  const inherited = Boolean(upstream && !Object.hasOwn(settings.roles || {}, purpose));
  const role = settings.roles?.[purpose] || (upstream ? settings.roles?.[upstream] : null);
  const provider = settings.providers?.find(row => row.id === role?.provider);
  return { purpose, changed: false, inherit: inherited, providerId: provider?.id || '__new__',
    kind: provider?.kind || (['embedding', 'director_probe'].includes(purpose) ? 'openai-compatible' : 'claude_cli'),
    model: role?.model || '', url: provider?.base_url || '', options: provider?.options || {},
    keyName: provider?.key_ref?.store === 'os_keychain' ? provider.key_ref.name : '',
    legacyEnv: provider?.key_ref?.store === 'env', secret: '', ...messagesDraftFields(role || {}),
    reasoningEffort: savedReasoningEffort(provider?.kind, role?.model, role), clearUnsupportedCli: false,
    maxOutputTokens: Number.isSafeInteger(role?.max_output_tokens) && role.max_output_tokens > 0 ? String(role.max_output_tokens) : '',
    dimensions: role && Object.hasOwn(role, 'dimensions') ? role.dimensions == null ? '' : String(role.dimensions) : '256' };
}

export function updateRoleDraft(settings, draft, field, value, names = []) {
  let next = { ...draft, [field]: value, changed: true };
  if (field === 'providerId') {
    const provider = settings.providers?.find(row => row.id === value), role = settings.roles?.[draft.purpose];
    const selectedRole = provider && role?.provider === provider.id ? role : null;
    next = { ...next, kind: provider?.kind || (['embedding', 'director_probe'].includes(draft.purpose) ? 'openai-compatible' : 'claude_cli'),
      model: selectedRole?.model || '', url: provider?.base_url || '', options: provider?.options || {},
      keyName: provider?.key_ref?.store === 'os_keychain' ? provider.key_ref.name : '',
      legacyEnv: provider?.key_ref?.store === 'env', secret: '', maxOutputTokens: selectedRole?.max_output_tokens?.toString() || '',
      ...messagesDraftFields(selectedRole || {}), reasoningEffort: savedReasoningEffort(provider?.kind, selectedRole?.model, selectedRole), clearUnsupportedCli: false };
  }
  if (field === 'service') {
    const patch = serviceDraftPatch(value);
    next = { ...next, ...patch, service: value, keyName: '' };
  }
  if (['providerId', 'kind'].includes(field)) next.service = undefined;
  if (field === 'url' && !draft.options?.preset) next.service = serviceForDraft(draft).startsWith('custom-') ? serviceForDraft(draft) : undefined;
  if (field === 'kind') next = { ...next, model: '', url: '', options: {}, secret: '', legacyEnv: false,
    keyName: isCliProvider(value) ? '' : draft.keyName, maxOutputTokens: '' };
  if (field === 'url' || field === 'model' || field === 'inherit' && !value) next.maxOutputTokens = '';
  if (field === 'keyName') { next.secret = ''; next.legacyEnv = false; }
  if (field === 'options' && draft.options?.auth_mode !== value?.auth_mode) { next.keyName = ''; next.secret = ''; next.legacyEnv = false; }
  if (['kind', 'url', 'model'].includes(field) || field === 'inherit' && !value) Object.assign(next, messagesDraftFields(), { reasoningEffort: '', clearUnsupportedCli: false });
  if (field === 'clearUnsupportedCli') Object.assign(next, messagesDraftFields(), { maxOutputTokens: '', clearUnsupportedCli: true });
  if (field === 'thinkingMode') { next.thinkingBudget = ''; next.thinkingDisplay = ''; }
  if (field === 'secret' && value) next.legacyEnv = false;
  return next;
}

export function createStepDraft(settings, step, names = []) {
  const role = purpose => createRoleDraft(settings, purpose, names);
  if (step === 'actor') return { roles: { beat: role('beat') } };
  if (step === 'director') return { mode: settings.director?.mode || 'off', modeChanged: false,
    roles: { director: role('director'), director_light: role('director_light') } };
  if (step === 'style') return { style: normalizeNarrativeStyle(settings.rules?.narrative_style), styleChanged: settings.rules?.narrative_style !== 'modular' };
  if (step === 'memory') return { embeddingOpen: false, roles: { memory: role('memory'), embedding: role('embedding') } };
  if (step === 'extras') return { panels: { probe: false, voice: false, reading: false },
    probeEnabled: settings.director?.probe?.enabled === true, probeChanged: false,
    speech: normalizedSpeech(settings), speechChanged: false, speechSecret: '', speechKeyName: settings.speech?.key_ref?.store === 'os_keychain' ? settings.speech.key_ref.name : '',
    performance: settings.rules?.voice_performance === true, performanceChanged: false,
    roles: { director_probe: role('director_probe'), speech_translation: role('speech_translation'), reading: role('reading') } };
  return {};
}

export function refreshStepDraft(settings, step, previous, names = []) {
  const fresh = createStepDraft(settings, step, names), next = { ...fresh, ...previous };
  if (fresh.roles) next.roles = Object.fromEntries(Object.keys(fresh.roles).map(purpose => [purpose,
    previous.roles?.[purpose]?.changed ? previous.roles[purpose] : fresh.roles[purpose]]));
  if ('mode' in fresh && !previous.modeChanged) next.mode = fresh.mode;
  if ('style' in fresh && !previous.styleChanged) next.style = fresh.style;
  if ('probeEnabled' in fresh && !previous.probeChanged) next.probeEnabled = fresh.probeEnabled;
  if ('speech' in fresh && !previous.speechChanged && !previous.speechSecret) next.speech = fresh.speech;
  if ('performance' in fresh && !previous.performanceChanged) next.performance = fresh.performance;
  return next;
}

export function rolesForStep(settings, step, draft) {
  return Object.values(draft.roles || {}).filter(role => {
    return role.changed || step === 'actor' && !settings.roles?.beat
      || step === 'director' && draft.mode === 'on' && role.purpose === 'director' && !settings.roles?.director
      || step === 'extras' && draft.probeEnabled && draft.probeChanged && role.purpose === 'director_probe' && !settings.roles?.director_probe;
  });
}

function applyPatch(settings, patch) {
  const next = { ...settings, ...(patch.providers ? { providers: patch.providers } : {}),
    roles: { ...settings.roles, ...patch.roles }, rules: { ...settings.rules, ...patch.rules },
    ...(patch.speech ? { speech: patch.speech } : {}) };
  for (const [key, value] of Object.entries(patch.roles || {})) if (value === null) delete next.roles[key];
  return next;
}

function validateRoleDraft(draft) {
  if (draft.inherit) return;
  if (messagesServiceNeedsAddress(draft.service) && !draft.url.trim()) throw new Error('请填写这家服务的地址。');
  if (!Object.hasOwn(providerDefinitions, draft.kind) || !providerSupportsPurpose(draft.kind, draft.purpose)) throw new Error('此用途暂不支持所选接口，请选择该用途支持的连接。');
  if (draft.model.length > (draft.kind === 'kimi_cli' ? 256 : 200) || /[\x00-\x1f\x7f]/.test(draft.model)) throw new Error('模型名称格式需要检查。');
  if (draft.keyName.trim() && !/^[A-Za-z0-9][A-Za-z0-9_.-]{0,95}$/.test(draft.keyName.trim())) throw new Error('软件Key引用名称格式需要检查。');
  if (draft.purpose === 'embedding' && draft.dimensions !== '' && (!Number.isInteger(Number(draft.dimensions)) || Number(draft.dimensions) < 0 || Number(draft.dimensions) > 65536)) throw new Error('向量维度需为0到65536的整数，或留空。');
  if (!isCliProvider(draft.kind)) {
    if (!draft.model.trim()) throw new Error('请填写这个用途实际支持的模型名称。');
  }
  if (!isCliProvider(draft.kind) && !usesAdc(draft.kind, draft.options) && draft.legacyEnv && !draft.secret) throw new Error('旧env密钥引用需要在软件中重新填写，或明确选择已保存的软件Key。');
}

export function buildSetupPatch(settings, step, draft) {
  let current = settings, patch = {};
  for (const role of rolesForStep(settings, step, draft)) {
    validateRoleDraft(role);
    const part = buildPurposeSettings({ settings: current, purpose: role.purpose, providerId: role.providerId,
      providerDraft: role.inherit ? undefined : providerDraftConfig(role),
      model: role.model, dimensions: role.dimensions, inherit: role.inherit,
      ...(role.inherit ? {} : roleDraftParameters(role)) });
    patch = { ...patch, ...(part.providers ? { providers: part.providers } : {}), roles: { ...patch.roles, ...part.roles } };
    current = applyPatch(current, part);
  }
  if (step === 'style' && draft.styleChanged) {
    if (!Object.hasOwn(styleDescriptions, draft.style)) throw new Error('请选择已有文风。');
    patch.rules = { ...current.rules, narrative_style: draft.style };
  }
  if (step === 'extras') {
    if (draft.speechChanged || draft.speechSecret) patch.speech = { ...normalizedSpeech(current), ...draft.speech,
      model: 'eleven_v4', voices: { ...normalizedSpeech(current).voices, ...draft.speech.voices },
      ...(draft.speechSecret ? { key_ref: { store: 'os_keychain', name: draft.speechKeyName } } : {}) };
    if (draft.performanceChanged) patch.rules = { ...current.rules, voice_performance: draft.performance };
  }
  return patch;
}

export function hasStepChanges(settings, step, draft) {
  return Boolean(rolesForStep(settings, step, draft).length > 0 || draft.modeChanged || draft.styleChanged
    || draft.probeChanged || draft.speechChanged || draft.speechSecret || draft.performanceChanged);
}
