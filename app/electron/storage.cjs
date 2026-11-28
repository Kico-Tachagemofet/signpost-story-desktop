'use strict';

const fs = require('node:fs');
const path = require('node:path');
const { atomicWrite } = require('./file-save.cjs');
const { LocalSave, operationId, byteHash } = require('./local-save.cjs');
const { isDeepStrictEqual } = require('node:util');

const clone = (value) => JSON.parse(JSON.stringify(value));
const isObject = (value) => value !== null && typeof value === 'object' && !Array.isArray(value)
  && [Object.prototype, null].includes(Object.getPrototypeOf(value));
const NAME_RE = /^[A-Za-z0-9][A-Za-z0-9_.-]{0,95}$/;
const CLI_KINDS = ['claude_cli', 'codex_cli', 'kimi_cli'];
const HTTP_KINDS = ['anthropic', 'openai-compatible', 'google_vertex', 'google_gemini', 'openai_responses', 'azure_openai'];
const PROVIDER_KINDS = [...CLI_KINDS, ...HTTP_KINDS];
const EMBEDDING_KINDS = ['openai-compatible', 'azure_openai', 'google_gemini', 'google_vertex'];
const HTTP_EFFORTS = ['none', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max'];
const AUTH_MODES = {
  google_vertex: ['api_key', 'sa_json', 'adc'], google_gemini: ['api_key'],
  azure_openai: ['azure_api_key', 'bearer'], anthropic: ['api_key'],
  'openai-compatible': ['bearer', 'api_key'], openai_responses: ['bearer', 'api_key'],
};
const QUERY_KINDS = ['openai-compatible', 'openai_responses', 'azure_openai'];
const SECRET_QUERY_KEYS = /^(?:key|apikey|token|accesstoken|refreshtoken|authorization|password|signature|sig)$/i;

function providerOptionsProblem(kind, options) {
  if (!isObject(options) || Object.keys(options).some(key => !['preset', 'auth_mode', 'project_id', 'location', 'api_version', 'compat'].includes(key))) return '连接选项需要检查';
  if (Object.keys(options).length && CLI_KINDS.includes(kind)) return 'CLI 连接无需 HTTP 选项';
  for (const [key, limit] of Object.entries({ preset: 96, project_id: 256, location: 128, api_version: 64 })) {
    if (Object.hasOwn(options, key) && (typeof options[key] !== 'string' || !options[key] || options[key].length > limit || /[\s\x00-\x1f\x7f]/.test(options[key]))) return `连接的 ${key} 需要检查`;
  }
  if (Object.hasOwn(options, 'auth_mode') && !(Object.hasOwn(AUTH_MODES, kind) && AUTH_MODES[kind].includes(options.auth_mode))) return '请选择当前接口支持的认证方式';
  if (Object.hasOwn(options, 'location') && !/^[a-z0-9][a-z0-9-]*$/.test(options.location)) return 'Location 请输入 Google Cloud 的区域 ID';
  if (Object.hasOwn(options, 'project_id') && !/^[A-Za-z0-9._:-]+$/.test(options.project_id)) return 'Project ID 格式需要检查';
  if (Object.hasOwn(options, 'api_version') && !/^[A-Za-z0-9._-]+$/.test(options.api_version)) return 'API 版本格式需要检查';
  if (kind === 'google_vertex' && options.auth_mode === 'adc' && !options.project_id) return '使用 gcloud ADC 需要填写 Project ID';
  if (Object.hasOwn(options, 'compat')) {
    const optionsByKey = { max_tokens_field: ['max_tokens', 'max_completion_tokens'], thinking_format: ['openai', 'deepseek', 'openrouter', 'qwen', 'zai'], developer_role: [true, false] };
    if (!isObject(options.compat) || Object.entries(options.compat).some(([key, value]) => !Object.hasOwn(optionsByKey, key) || !optionsByKey[key].includes(value))) return 'Chat Completions 兼容选项需要检查';
  }
  return null;
}

function providerAddressProblem(kind, address) {
  if (address == null || typeof address === 'string' && !address.trim() && ['google_vertex', 'google_gemini'].includes(kind)) return null;
  const problem = '请填写此协议支持的 HTTP 地址；密钥请使用软件密钥库';
  try {
    const url = new URL(address);
    if (typeof address !== 'string' || address.length > 2048 || /[\x00-\x1f\x7f]/.test(address.trim())
        || !(kind === 'google_vertex' ? ['https:'] : ['http:', 'https:']).includes(url.protocol)
        || /\/\/[^/?#]*@/.test(address) || url.username || url.password || address.includes('#')
        || address.includes('?') && !QUERY_KINDS.includes(kind)
        || [...url.searchParams.keys()].some(key => SECRET_QUERY_KEYS.test(key.replace(/[-_]/g, '')))) return problem;
  } catch { return problem; }
  return null;
}

function messagesParameterProblem(role, kind) {
  if (Object.hasOwn(role, 'thinking')) {
    const value = role.thinking;
    if (!isObject(value) || !['adaptive', 'enabled', 'disabled'].includes(value.type)) return '请选择明确的thinking对象；未设置时移除字段';
    const allowed = value.type === 'enabled' ? ['type', 'budget_tokens', 'display'] : value.type === 'adaptive' ? ['type', 'display'] : ['type'];
    if (Object.keys(value).some(key => !allowed.includes(key)) || Object.hasOwn(value, 'display') && !['summarized', 'omitted'].includes(value.display)) return 'thinking字段或display需要检查';
    if (value.type === 'enabled' && (!Number.isSafeInteger(value.budget_tokens) || value.budget_tokens < 1024
        || role.max_output_tokens != null && value.budget_tokens >= role.max_output_tokens)) return '思考预算至少1024，且小于已明确填写的输出token数';
  }
  if (Object.hasOwn(role, 'output_config') && (!isObject(role.output_config)
      || Object.keys(role.output_config).sort().join() !== 'effort'
      || !(kind === 'anthropic' ? HTTP_EFFORTS.slice(2) : HTTP_EFFORTS).includes(role.output_config.effort))) return 'output_config只收明确的effort档位';
  return null;
}
const GAME_RE = /^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$/;
const DEFAULT_TRANSLATION = Object.freeze({ key_ref: null, monthly_char_limit: 450000 });
const DEFAULT_SETTINGS = Object.freeze({
  providers: [{ id: 'claude-cli', kind: 'claude_cli', base_url: null, key_ref: null }],
  roles: { beat: { provider: 'claude-cli', model: null } },
  rules: { check_proposal_cap: 2, recent_beats: 6, sidequest_module: 'off', auto_begin_forced_encounter: false, voice_performance: false, narrative_style: 'unified_scene' },
  director: { mode: 'off', probe: { enabled: false } },
  speech: { enabled: false, autoplay: false, narration: false, model: 'eleven_v4', key_ref: null,
    voices: { default: '', narrator: '', Leon: '', Ada: '' }, stability: 0.5, similarity_boost: 0.6, playback_rate: 1 },
});

function validateSettings(current, patch) {
  const errors = [];
  const issue = (field, reason) => errors.push({ field, reason });
  if (!isObject(patch)) return { ok: false, errors: [{ field: 'settings', reason: '请提供设置对象' }] };
  for (const key of Object.keys(patch)) if (!['providers', 'roles', 'rules', 'director', 'speech', 'translation'].includes(key)) issue(key, '此项不在当前设置范围内');
  const next = clone(current);
  if (Object.hasOwn(patch, 'providers')) next.providers = patch.providers;
  if (Object.hasOwn(patch, 'roles')) {
    if (!isObject(patch.roles)) issue('roles', '请提供角色与模型的对应关系');
    else {
      next.roles = { ...next.roles, ...patch.roles };
      if (patch.roles.speech_translation === null) delete next.roles.speech_translation;
      if (patch.roles.memory === null) delete next.roles.memory;
      if (patch.roles.director_light === null) delete next.roles.director_light;
      if (patch.roles.sidequest_gen === null) delete next.roles.sidequest_gen;
    }
  }
  if (Object.hasOwn(patch, 'rules')) {
    if (!isObject(patch.rules)) issue('rules', '请提供规则设置');
    else next.rules = { ...next.rules, ...patch.rules };
  }
  next.director = { ...clone(DEFAULT_SETTINGS.director), ...(isObject(next.director) ? next.director : {}) };
  if (Object.hasOwn(patch, 'director')) {
    if (!isObject(patch.director)) issue('director', '请提供导演模式');
    else next.director = { ...next.director, ...patch.director };
  }
  if (!isObject(next.director) || Object.keys(next.director).some(key => !['mode', 'probe'].includes(key))
      || !['off', 'shadow', 'pre_beat', 'on'].includes(next.director.mode)) issue('director.mode', '导演模式只支持关闭、影子、拍前指导或按需导演');
  if (next.director.probe !== undefined && (!isObject(next.director.probe)
      || Object.keys(next.director.probe).some(key => key !== 'enabled')
      || typeof next.director.probe.enabled !== 'boolean')) issue('director.probe', '探针开关只接受开启或关闭');
  if (next.director.probe?.enabled === true && next.director.mode !== 'on') issue('director.probe', '开启探针前请先选择按需导演；不会暗改开关');
  next.speech = { ...clone(DEFAULT_SETTINGS.speech), ...(next.speech || {}) };
  if (Object.hasOwn(patch, 'speech')) {
    if (!isObject(patch.speech)) issue('speech', '请提供朗读设置');
    else next.speech = { ...next.speech, ...patch.speech,
      voices: isObject(patch.speech.voices) ? { ...next.speech.voices, ...patch.speech.voices } : patch.speech.voices === undefined ? next.speech.voices : patch.speech.voices };
  }
  const hasTranslation = Object.hasOwn(next, 'translation') || Object.hasOwn(patch, 'translation');
  if (hasTranslation) {
    const baseTranslation = { ...clone(DEFAULT_TRANSLATION), ...(isObject(next.translation) ? next.translation : {}) };
    if (Object.hasOwn(patch, 'translation')) {
      if (!isObject(patch.translation)) { issue('translation', '请提供翻译设置'); next.translation = baseTranslation; }
      else next.translation = { ...baseTranslation, ...patch.translation };
    } else {
      next.translation = baseTranslation;
    }
  }
  const ids = new Set();
  if (!Array.isArray(next.providers) || next.providers.length > 30) issue('providers', '供应商列表需在 30 项以内');
  else next.providers.forEach((provider, index) => {
    const field = `providers.${index}`;
    if (!isObject(provider)) return issue(field, '请提供供应商设置');
    for (const key of Object.keys(provider)) if (!['id', 'kind', 'base_url', 'key_ref', 'options'].includes(key)) issue(`${field}.${key}`, '此项不在当前供应商设置范围内');
    if (typeof provider.id !== 'string' || !NAME_RE.test(provider.id) || ids.has(provider.id)) issue(`${field}.id`, '名称需为不重复的英文字母、数字、点、短横线或下划线');
    else ids.add(provider.id);
    if (!PROVIDER_KINDS.includes(provider.kind)) issue(`${field}.kind`, '请选择已支持的供应商');
    if (provider.kind === 'codex_cli' && (provider.base_url != null || provider.key_ref != null)) issue(field, 'Codex CLI使用本机登录，无需地址或API Key');
    if (provider.kind === 'kimi_cli' && (provider.base_url != null || provider.key_ref != null)) issue(field, 'Kimi Code CLI使用本机登录，无需地址或API Key');
    const addressProblem = providerAddressProblem(provider.kind, provider.base_url);
    if (addressProblem) issue(`${field}.base_url`, addressProblem);
    if (Object.hasOwn(provider, 'options')) {
      const problem = providerOptionsProblem(provider.kind, provider.options);
      if (problem) issue(`${field}.options`, problem);
    }
    if (provider.key_ref != null) {
      const ref = provider.key_ref;
      if (!isObject(ref) || !['os_keychain', 'env'].includes(ref.store) || typeof ref.name !== 'string' || !NAME_RE.test(ref.name)
        || Object.keys(ref).some((key) => !['store', 'name'].includes(key))) issue(`${field}.key_ref`, '密钥引用需包含保存位置与名字');
    }
  });
  // A purpose patch cannot silently rewrite a connection owned by other roles.
  if (Array.isArray(patch.providers)) for (const provider of patch.providers) {
    const prior = current.providers?.find(item => item.id === provider?.id);
    if (!prior || JSON.stringify(prior) === JSON.stringify(provider)) continue;
    for (const [purpose, role] of Object.entries(current.roles || {})) {
      if (role?.provider === provider.id && !Object.hasOwn(patch.roles || {}, purpose)) issue('providers', '共享连接已变化，请刷新；要修改共享连接请明确选择全部受影响用途。');
    }
  }
  if (!isObject(next.roles)) issue('roles', '请提供角色与模型的对应关系');
  else for (const [purpose, role] of Object.entries(next.roles)) {
    const field = `roles.${purpose}`;
    if (!['beat', 'scene', 'sidequest_gen', 'event_gen', 'reading', 'memory', 'embedding', 'speech_translation', 'director', 'director_light', 'director_probe'].includes(purpose)) issue(field, '此角色尚未接入');
    if (!isObject(role)) { issue(field, '请选择已配置的供应商与模型'); continue; }
    const provider = Array.isArray(next.providers) ? next.providers.find(item => item?.id === role.provider) : null;
    const cliDefault = purpose !== 'embedding' && ['claude_cli', 'codex_cli', 'kimi_cli'].includes(provider?.kind) && (role.model == null || (typeof role.model === 'string' && !role.model.trim()));
    if (provider?.kind === 'codex_cli' && !['beat', 'director', 'director_light', 'sidequest_gen', 'memory', 'reading', 'director_probe', 'speech_translation'].includes(purpose)) issue(field, 'Codex CLI不支持当前用途，请选择该用途支持的连接');
    if (provider?.kind === 'kimi_cli' && !['beat', 'director', 'director_light', 'sidequest_gen', 'memory', 'reading', 'director_probe', 'speech_translation'].includes(purpose)) issue(field, 'Kimi Code CLI不支持当前用途，请选择该用途支持的连接');
    if (!ids.has(role.provider) || (!cliDefault && (typeof role.model !== 'string' || !role.model.trim() || role.model.length > (provider?.kind === 'kimi_cli' ? 256 : 200)
      || /[\x00-\x1f]/.test(role.model))) || Object.keys(role).some((key) => !(purpose === 'embedding' ? ['provider', 'model', 'dimensions'] : ['provider', 'model', 'max_output_tokens', 'thinking', 'output_config', 'reasoning_effort']).includes(key))) issue(field, '请选择已配置的供应商与模型');
    else if (cliDefault) next.roles[purpose] = { ...role, model: null };
    if (Object.hasOwn(role, 'max_output_tokens') && (purpose === 'embedding' || !HTTP_KINDS.includes(provider?.kind)
      || !Number.isSafeInteger(role.max_output_tokens) || role.max_output_tokens <= 0)) issue(`${field}.max_output_tokens`, '输出 token 数需为明确的正整数；留空时移除此字段，不能填写0或null');
    if (Object.hasOwn(role, 'thinking') || Object.hasOwn(role, 'output_config')) {
      if (purpose === 'embedding' || !HTTP_KINDS.includes(provider?.kind)) issue(field, '此接口不支持 thinking 或 output_config');
      const problem = messagesParameterProblem(role, provider?.kind);
      if (problem) issue(field, problem);
    }
    if (Object.hasOwn(role, 'reasoning_effort')) {
      if (HTTP_KINDS.includes(provider?.kind) && provider.kind !== 'anthropic' && HTTP_EFFORTS.includes(role.reasoning_effort)) {
        // /host/config already accepts this role object for HTTP thinking options.
        const { reasoning_effort, ...rest } = role;
        next.roles[purpose] = { ...rest, output_config: { effort: reasoning_effort } };
      } else if (!['codex_cli', 'kimi_cli'].includes(provider?.kind)
        || typeof role.reasoning_effort !== 'string' || !role.reasoning_effort.trim()
        || role.reasoning_effort !== role.reasoning_effort.trim() || role.reasoning_effort.length > 256
        || /[\x00-\x1f\x7f]/.test(role.reasoning_effort)) issue(`${field}.reasoning_effort`, '请使用当前服务支持的明确思考档位，或留空');
    }
    if (purpose === 'embedding' && (!EMBEDDING_KINDS.includes(provider?.kind) || provider?.kind === 'google_vertex'
        && /(?:^claude-|(?:^|\/)publishers\/anthropic\/)/.test(role.model || ''))) issue(field, '语义检索需要支持向量的兼容接口');
    if (purpose === 'embedding' && role.dimensions != null && (!Number.isInteger(role.dimensions) || role.dimensions < 0 || role.dimensions > 65536)) issue(`${field}.dimensions`, '向量维度需为有效整数或留空');
  }
  for (const key of Object.keys(next.rules)) if (!['check_proposal_cap', 'recent_beats', 'sidequest_module', 'auto_begin_forced_encounter', 'voice_performance', 'memory_auto', 'narrative_style'].includes(key)) issue(`rules.${key}`, '此规则尚未接入');
  if (!Number.isInteger(next.rules.check_proposal_cap) || next.rules.check_proposal_cap < 0 || next.rules.check_proposal_cap > 10) issue('rules.check_proposal_cap', '每场景提议上限为 0 至 10 的整数');
  if (!Number.isInteger(next.rules.recent_beats) || next.rules.recent_beats < 1 || next.rules.recent_beats > 30) issue('rules.recent_beats', '最近拍数为 1 至 30 的整数');
  if (next.rules.sidequest_module !== 'off') issue('rules.sidequest_module', '支线模块将在后续接入');
  if (typeof next.rules.auto_begin_forced_encounter !== 'boolean') issue('rules.auto_begin_forced_encounter', '请选择进场自动开强制遭遇的开关状态');
  if (typeof next.rules.voice_performance !== 'boolean') issue('rules.voice_performance', '请选择语音表演的开关状态');
    if (!['unified_scene', 'default', 'sultan', 'modular'].includes(next.rules.narrative_style)) issue('rules.narrative_style', '文风使用统一场景化；旧值仅兼容读取');
  if (next.rules.memory_auto !== undefined && typeof next.rules.memory_auto !== 'boolean') issue('rules.memory_auto', '请选择记忆整理的开关状态');
  const speech = next.speech;
  for (const key of Object.keys(speech)) if (!['enabled', 'autoplay', 'narration', 'model', 'key_ref', 'voices', 'stability', 'similarity_boost', 'playback_rate'].includes(key)) issue(`speech.${key}`, '此项不在当前朗读设置范围内');
  for (const key of ['enabled', 'autoplay', 'narration']) if (typeof speech[key] !== 'boolean') issue(`speech.${key}`, '请选择开关状态');
  if (speech.model !== 'eleven_v4') issue('speech.model', '当前朗读使用 Eleven v4');
  if (speech.key_ref !== null && (!isObject(speech.key_ref) || !['os_keychain', 'env'].includes(speech.key_ref.store)
      || typeof speech.key_ref.name !== 'string' || !NAME_RE.test(speech.key_ref.name)
      || Object.keys(speech.key_ref).some(key => !['store', 'name'].includes(key)))) issue('speech.key_ref', '请使用已保存的密钥引用');
  if (!isObject(speech.voices) || Object.keys(speech.voices).some(speaker => !['default', 'narrator', 'Leon', 'Ada'].includes(speaker))) issue('speech.voices', '请检查默认、主持人与队伍角色的声音分配');
  else for (const [speaker, voice] of Object.entries(speech.voices)) if (!speaker.trim() || speaker.length > 120 || /[\x00-\x1f]/.test(speaker)
      || typeof voice !== 'string' || (voice !== '' && !/^[A-Za-z0-9_-]{1,128}$/.test(voice))) issue(`speech.voices.${speaker}`, '请选择有效的声音');
  for (const key of ['stability', 'similarity_boost']) if (typeof speech[key] !== 'number' || !Number.isFinite(speech[key]) || speech[key] < 0 || speech[key] > 1) issue(`speech.${key}`, '请填 0 到 1 的数值');
  if (typeof speech.playback_rate !== 'number' || !Number.isFinite(speech.playback_rate) || speech.playback_rate < 0.5 || speech.playback_rate > 2) issue('speech.playback_rate', '播放倍速为 0.5 到 2');
  if (hasTranslation) {
    const translation = next.translation;
    for (const key of Object.keys(translation)) if (!['key_ref', 'monthly_char_limit'].includes(key)) issue(`translation.${key}`, '此项不在当前翻译设置范围内');
    if (translation.key_ref !== null && (!isObject(translation.key_ref) || translation.key_ref.store !== 'os_keychain'
        || typeof translation.key_ref.name !== 'string' || !NAME_RE.test(translation.key_ref.name)
        || Object.keys(translation.key_ref).some(key => !['store', 'name'].includes(key)))) issue('translation.key_ref', '请使用已保存的密钥引用');
    if (!Number.isSafeInteger(translation.monthly_char_limit) || translation.monthly_char_limit < 0 || translation.monthly_char_limit > 50000000) {
      issue('translation.monthly_char_limit', '月度字符上限需为 0 至 50000000 的整数');
    }
  }
  if (errors.length) return { ok: false, error: 'invalid_settings', errors };
  next.providers = next.providers.map(provider => {
    if (CLI_KINDS.includes(provider.kind) && Object.hasOwn(provider, 'options')) {
      const { options, ...rest } = provider;
      return rest;
    }
    return provider.kind === 'google_vertex' && provider.options?.auth_mode === 'adc'
      ? { ...provider, key_ref: null } : provider;
  });
  return { ok: true, settings: clone(next) };
}

class SettingsStore {
  constructor(dataDir) {
    this.filename = path.join(dataDir, 'settings', 'settings.json');
    this.saves = new LocalSave(this.filename, 'settings');
    this.baseSha = null;
    this.settings = clone(DEFAULT_SETTINGS);
    if (fs.existsSync(this.filename)) {
      const bytes = fs.readFileSync(this.filename);
      const saved = JSON.parse(bytes.toString('utf8'));
      this.baseSha = byteHash(bytes);
      // Only the old, unconfigured empty list migrates to CLI. Existing
      // providers and role selections remain exactly as the user saved them.
      const oldEmpty = isObject(saved) && Array.isArray(saved.providers) && saved.providers.length === 0
        && isObject(saved.roles) && Object.keys(saved.roles).length === 0;
      const baseline = Array.isArray(saved?.providers) && saved.providers.length ? { ...this.settings, providers: [], roles: {} } : this.settings;
      const result = validateSettings(baseline, oldEmpty ? { ...saved, providers: this.settings.providers, roles: this.settings.roles } : saved);
      if (!result.ok) throw Object.assign(new Error('保存的设置需要检查'), { code: 'invalid_settings', errors: result.errors });
      this.settings = result.settings;
    }
  }
  get() { return clone(this.settings); }
  saveStatus(id = null) { return this.saves.status(id); }
  recoverSave(id) {
    const pending = this.saves.pending();
    let frozen, validation;
    if (pending) {
      frozen = JSON.parse(Buffer.from(pending.payload_b64, 'base64').toString('utf8'));
      validation = validateSettings({ ...clone(DEFAULT_SETTINGS), providers: [], roles: {} }, frozen);
      if (!validation.ok) return { ok: false, error: 'LOCAL_SAVE_INVALID', operation_id: id };
    }
    const result = this.saves.recover(id);
    if (result.ok && result.status === 'committed') {
      if (pending?.operation_id === id && validation) { this.settings = validation.settings; this.baseSha = pending.new_sha256; }
      else {
        try {
          const bytes = fs.readFileSync(this.filename);
          const loaded = JSON.parse(bytes.toString('utf8'));
          const revalidated = validateSettings({ ...clone(DEFAULT_SETTINGS), providers: [], roles: {} }, loaded);
          this.settings = revalidated.ok ? revalidated.settings : loaded;
          this.baseSha = byteHash(bytes);
        } catch { return { ...result, warning: 'LOCAL_SETTINGS_RELOAD_PENDING', usable: false }; }
      }
    }
    return { ...result, ...(result.status === 'committed' ? { settings: this.get() } : {}) };
  }
  set(patch, options = {}) {
    const id = operationId(options?.operation_id);
    const previous = this.saves.preflight(id);
    if (previous) return { ...previous, ...(previous.status === 'committed' ? { settings: this.get() } : {}) };
    if (Object.hasOwn(options, 'expected_settings')) {
      let matches = false;
      try { matches = isDeepStrictEqual(this.settings, clone(options.expected_settings)); } catch { /* malformed snapshot is a conflict */ }
      if (!matches) {
        this.saves.remember({ operation_id: id, status: 'not_started', reason: 'SETTINGS_CHANGED' });
        return { ok: false, operation_id: id, status: 'not_started', error: 'SETTINGS_CHANGED',
          detail: '保存前设置已变化，草稿仍保留；请重读已保存设置并核对后再保存。' };
      }
    }
    const result = validateSettings(this.settings, patch);
    if (!result.ok) {
      this.saves.remember({ operation_id: id, status: 'not_started', reason: 'invalid_settings' });
      return { ...result, operation_id: id, status: 'not_started' };
    }
    const serialized = JSON.stringify(result.settings, null, 2);
    const saved = this.saves.save(serialized, id, this.baseSha);
    if (!saved.ok || saved.status !== 'committed') return saved;
    this.settings = result.settings;
    this.baseSha = byteHash(serialized);
    return { ...saved, ok: true, settings: this.get() };
  }
}

class SecretsStore {
  constructor(dataDir, safeStorage, logger = null) {
    this.filename = path.join(dataDir, 'settings', 'secrets.bin');
    this.saves = new LocalSave(this.filename, 'secrets');
    this.baseSha = null;
    this.safeStorage = safeStorage;
    this.logger = logger;
    this.entries = {};
    this.plain = {};
    this.available = false;
    this.generations = new Map();
    this.recovering = false;
    this.usable = true;
  }
  async load() {
    if (this.safeStorage?.isEncryptionAvailable) this.available = this.safeStorage.isEncryptionAvailable();
    else if (this.safeStorage?.isAsyncEncryptionAvailable) this.available = await this.safeStorage.isAsyncEncryptionAvailable();
    if (process.platform === 'linux' && this.safeStorage?.getSelectedStorageBackend?.() === 'basic_text') this.available = false;
    const bytes = fs.existsSync(this.filename) ? fs.readFileSync(this.filename) : null;
    const entries = bytes ? JSON.parse(bytes.toString('utf8')) : {};
    const plain = {};
    if (!isObject(entries) || Object.keys(entries).some((name) => !NAME_RE.test(name) || typeof entries[name] !== 'string')) throw new Error('加密密钥文件需要检查');
    if (!this.available && Object.keys(entries).length) throw Object.assign(new Error('本机没有可用的系统钥匙串'), { code: 'keychain_unavailable' });
    if (Object.keys(entries).length) {
      for (const [name, encrypted] of Object.entries(entries)) {
        const buffer = Buffer.from(encrypted, 'base64');
        if (this.safeStorage.decryptStringAsync) {
          const decoded = await this.safeStorage.decryptStringAsync(buffer);
          plain[name] = typeof decoded === 'string' ? decoded : decoded.result;
        } else plain[name] = this.safeStorage.decryptString(buffer);
      }
      this.logger?.addSecrets(Object.values(plain));
    }
    this.entries = entries;
    this.plain = plain; // publish one complete table after all async decrypts
    this.baseSha = bytes ? byteHash(bytes) : null;
    this.usable = this.available || Object.keys(entries).length === 0;
    return this;
  }
  list() { return Object.keys(this.entries).sort(); }
  values() { return { ...this.plain }; }
  saveStatus(id = null) { return { ...this.saves.status(id), usable: this.usable }; }
  logMutation(message, details) {
    try { this.logger?.info(message, details); return null; }
    catch { return 'LOCAL_LOG_PENDING'; }
  }
  async recoverSave(id) {
    if (this.recovering) return { ok: false, error: 'LOCAL_SAVE_BUSY', operation_id: id };
    this.recovering = true;
    for (const [name, generation] of this.generations) this.generations.set(name, generation + 1);
    try {
      const pending = this.saves.pending();
      if (pending) {
        const entries = JSON.parse(Buffer.from(pending.payload_b64, 'base64').toString('utf8'));
        if (!isObject(entries) || Object.keys(entries).some(name => !NAME_RE.test(name) || typeof entries[name] !== 'string')) return { ok: false, error: 'LOCAL_SAVE_INVALID', operation_id: id };
      }
      const result = this.saves.recover(id);
      if (result.status === 'committed') {
        try { await this.load(); }
        catch { this.usable = false; return { ...result, usable: false, warning: 'LOCAL_KEYS_RELOAD_PENDING' }; }
      }
      return result;
    } finally { this.recovering = false; }
  }
  async set(input, { beforeCommit = null } = {}) {
    const id = operationId(input?.operation_id);
    const reject = error => ({ ...this.saves.remember({ operation_id: id, status: 'not_started', reason: error }), ok: false, error });
    if (!this.available) return reject('keychain_unavailable');
    if (!this.usable) return reject('LOCAL_KEYS_RELOAD_PENDING');
    if (!isObject(input) || typeof input.name !== 'string' || !NAME_RE.test(input.name) || typeof input.value !== 'string' || !input.value.trim() || input.value.length > 16384) return reject('invalid_secret');
    const previous = this.saves.preflight(id);
    if (previous) return previous;
    if (this.recovering) return { ok: false, error: 'LOCAL_SAVE_BUSY', operation_id: id };
    const name = input.name, value = input.value;
    const generation = (this.generations.get(name) || 0) + 1;
    this.generations.set(name, generation); // claim before async encryption
    this.logger?.addSecrets([value]);
    const encrypted = this.safeStorage.encryptStringAsync ? await this.safeStorage.encryptStringAsync(value) : this.safeStorage.encryptString(value);
    if (this.generations.get(name) !== generation) return { ...this.saves.remember({ operation_id: id, status: 'superseded' }), ok: false, error: 'LOCAL_SAVE_SUPERSEDED' };
    const rejected = beforeCommit?.();
    if (rejected) return { ...this.saves.remember({ operation_id: id, status: 'not_started', reason: rejected.error }), ok: false, ...rejected };
    const next = { ...this.entries, [name]: Buffer.from(encrypted).toString('base64') };
    const serialized = JSON.stringify(next);
    const saved = this.saves.save(serialized, id, this.baseSha);
    if (!saved.ok || saved.status !== 'committed') return saved;
    this.entries = next;
    this.baseSha = byteHash(serialized);
    this.plain[name] = value;
    const warning = this.logMutation('secret saved', { name });
    return { ...saved, ok: true, name, ...(warning ? { warning } : {}) };
  }
  remove(name, options = {}) {
    const id = operationId(options?.operation_id);
    if (typeof name !== 'string' || !NAME_RE.test(name)) return { ...this.saves.remember({ operation_id: id, status: 'not_started', reason: 'invalid_secret_name' }), ok: false, error: 'invalid_secret_name' };
    const previous = this.saves.preflight(id);
    if (previous) return previous;
    if (this.recovering) return { ok: false, error: 'LOCAL_SAVE_BUSY', operation_id: id };
    if (!this.usable) return { ok: false, error: 'LOCAL_KEYS_RELOAD_PENDING', operation_id: id };
    this.generations.set(name, (this.generations.get(name) || 0) + 1);
    const next = { ...this.entries };
    delete next[name];
    const serialized = JSON.stringify(next);
    const saved = this.saves.save(serialized, id, this.baseSha);
    if (!saved.ok || saved.status !== 'committed') return saved;
    this.entries = next;
    this.baseSha = byteHash(serialized);
    delete this.plain[name];
    const warning = this.logMutation('secret removed', { name });
    return { ...saved, ok: true, name, ...(warning ? { warning } : {}) };
  }
}

class RedactingLogger {
  constructor(logDir) {
    this.logDir = logDir;
    this.secretValues = new Set();
    fs.mkdirSync(logDir, { recursive: true });
    for (const entry of fs.readdirSync(logDir, { withFileTypes: true })) {
      if (entry.isFile() && /^app-\d{8}\.log$/.test(entry.name)) {
        const filename = path.join(logDir, entry.name);
        if (Date.now() - fs.statSync(filename).mtimeMs > 14 * 86400000) fs.unlinkSync(filename);
      }
    }
  }
  addSecrets(values) { for (const value of values) if (typeof value === 'string' && value) this.secretValues.add(value); }
  redact(value) {
    let text = typeof value === 'string' ? value : JSON.stringify(value);
    for (const secret of [...this.secretValues].sort((a, b) => b.length - a.length)) text = text.split(secret).join('<redacted>');
    return text.replace(/(Bearer\s+)[A-Za-z0-9_./+\-=]+/gi, '$1<redacted>')
      .replace(/([?&](?:t|token|key|api_key)=)[^\s"&]+/gi, '$1<redacted>');
  }
  write(level, message, details) {
    const date = new Date().toISOString();
    const filename = path.join(this.logDir, `app-${date.slice(0, 10).replaceAll('-', '')}.log`);
    fs.appendFileSync(filename, this.redact(`${date} ${level} ${message}${details === undefined ? '' : ` ${JSON.stringify(details)}`}\n`), { encoding: 'utf8', mode: 0o600 });
  }
  info(message, details) { this.write('INFO', message, details); }
  warn(message, details) { this.write('WARN', message, details); }
  error(message, details) { this.write('ERROR', message, details); }
}

function confinedGameDir(dataDir, gameId) {
  if (typeof gameId !== 'string' || !GAME_RE.test(gameId)) throw new Error('局名格式需要检查');
  const root = path.resolve(dataDir, 'games');
  const gameDir = path.resolve(root, gameId);
  const realDataDir = fs.realpathSync(dataDir);
  const realRoot = fs.realpathSync(root);
  const realGame = fs.realpathSync(gameDir);
  if (!realRoot.startsWith(realDataDir + path.sep)) throw new Error('存档目录不在当前数据目录中');
  if (realGame === realRoot || !realGame.startsWith(realRoot + path.sep)) throw new Error('局目录不在当前数据目录中');
  return realGame;
}

function confinedRead(gameDir, name) {
  const filename = path.join(gameDir, name);
  const real = fs.realpathSync(filename);
  if (!real.startsWith(gameDir + path.sep)) throw new Error('文件位置需要检查');
  if (fs.statSync(real).size > 64 * 1024 * 1024) throw new Error('日志超过本次回看的读取范围');
  return fs.readFileSync(real, 'utf8');
}

function listReadOnly(dataDir) {
  const root = path.join(dataDir, 'games');
  if (!fs.existsSync(root)) return { ok: true, games: [] };
  const games = [];
  for (const name of fs.readdirSync(root)) {
    if (!GAME_RE.test(name)) continue;
    try {
      const gameDir = confinedGameDir(dataDir, name);
      const meta = JSON.parse(confinedRead(gameDir, 'game.json'));
      const record = { game_id: name, read_only: true };
      for (const field of ['module_id', 'created_at', 'updated_at', 'branch_id', 'state_schema', 'last_seq', 'revision', 'app_version']) record[field] = meta[field] ?? null;
      games.push(record);
    } catch { games.push({ game_id: name, read_only: true, error: '这一局的资料需要检查' }); }
  }
  return { ok: true, games };
}

function readEvents(dataDir, gameId) {
  const gameDir = confinedGameDir(dataDir, gameId);
  const meta = JSON.parse(confinedRead(gameDir, 'game.json'));
  const lines = confinedRead(gameDir, 'events.jsonl').split(/\r?\n/);
  const events = [], warnings = [];
  for (let index = 0; index < lines.length; index += 1) {
    if (!lines[index].trim()) continue;
    try {
      const event = JSON.parse(lines[index]);
      if (!isObject(event)) throw new Error();
      events.push(event);
    } catch { warnings.push(`第 ${index + 1} 行不完整，回看时略过`); }
  }
  const branches = meta.branches || {};
  const caps = new Map();
  let branchId = meta.branch_id || 'main', cap = null;
  while (branchId && !caps.has(branchId)) {
    caps.set(branchId, cap);
    const info = branches[branchId] || {};
    // A second fork can be made earlier than an ancestor fork point.
    const ancestorCap = Number.isInteger(info.fork_seq) ? info.fork_seq : null;
    cap = cap === null ? ancestorCap : ancestorCap === null ? cap : Math.min(cap, ancestorCap);
    branchId = info.parent || null;
  }
  const visible = events.filter((event) => caps.has(event.branch_id) &&
    (caps.get(event.branch_id) === null || Number(event.seq || 0) <= caps.get(event.branch_id)))
    .sort((left, right) => Number(left.seq || 0) - Number(right.seq || 0));
  return { ok: true, game_id: gameId, branch_id: meta.branch_id || 'main', events: visible, warnings };
}

module.exports = { SettingsStore, SecretsStore, RedactingLogger, atomicWrite, validateSettings, listReadOnly, readEvents,
  confinedGameDir, confinedRead, DEFAULT_SETTINGS, DEFAULT_TRANSLATION, NAME_RE, PROVIDER_KINDS, CLI_KINDS, providerAddressProblem, providerOptionsProblem };
