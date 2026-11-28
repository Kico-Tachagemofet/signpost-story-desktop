import { addressIdentity, optionsIdentity, usesAdc } from './settings.js';

// Product copy and explicit service choices. A model ID never changes an address.
export const purposeInfo = {
  beat: { title: '故事正文', what: '把你的行动、对白和规则结果写成故事。', when: '送出输入、生成下一拍时使用。', advice: '先选你已经能用、擅长长文与遵循要求的模型。' },
  director: { title: '主导演', what: '结合相关资料，处理需要扩大判断的问题。', when: '轻指导转交，或你主动请导演讨论时使用。', advice: '适合阅读较多资料、稳定给出指导的模型。' },
  director_light: { title: '轻指导', what: '先处理局部的剧情与表达问题。', when: '按需导演收到局部请求时优先使用。', advice: '可以沿用主导演；有需要再单独选速度更快的模型。' },
  memory: { title: '记忆整理', what: '从已保存的原文中整理事实和条件。', when: '现有记忆整理、修复或资料处理流程需要时使用。', advice: '可沿用故事正文的连接，优先保证忠实提取。' },
  embedding: { title: '记忆插件 · Embedding 模型配置', what: '把文字转为向量，用来检索相关记忆。', when: '记忆索引与语义检索需要向量时使用。', advice: '选择提供 Embedding 的接口与模型；聊天模型不能替代。' },
  director_probe: { title: '正文探针', what: '检查刚提交的正式正文，把需要处理的问题交给导演。', when: '开启后，在正式正文提交后检查；会增加模型调用。', advice: '单独配置 CLI 或 HTTP 连接，并先开启按需导演。' },
  speech_translation: { title: '旁白翻译', what: '把选中的中文旁白转为英文朗读材料。', when: '播放旁白且缺少英文材料时使用。', advice: '选择稳定的翻译模型；声音合成另用 ElevenLabs。' },
  reading: { title: '独立解读', what: '结合抽取的符号和解读资料生成解读。', when: '在同伴回应中主动发起独立解读时使用。', advice: '单独配置连接，按阅读材料的长度和理解能力选择。' },
  scene: { title: '场景规划', what: '为后续场景规划预留的模型配置。', when: '当前尚未接入故事运行。', advice: '暂时可以留空。', future: true },
  event_gen: { title: '按需事件', what: '为后续事件生成预留的模型配置。', when: '当前尚未接入故事运行。', advice: '暂时可以留空。', future: true },
  sidequest_gen: { title: '支线生成', what: '按导演任务书生成单盲盖牌支线底稿（含可选符号定调种子）。', when: '点击「支线暗匣 → 后台生成暗卡」或由导演筹备支线时使用。', advice: '可单独配连接，留空则自动沿用主导演或叙述连接。' },
};

export const primaryPurposes = ['beat', 'director', 'director_light', 'sidequest_gen', 'memory', 'embedding', 'director_probe', 'speech_translation', 'reading'];
export const serviceChoices = {
  'google-vertex': { label: 'Google Vertex AI · Gemini / Claude', kind: 'google_vertex', url: '', options: { auth_mode: 'api_key' }, note: 'Gemini 可用 Express Key；Claude 使用服务账号或本机 gcloud ADC。列表是候选，可手填项目已开通的模型 ID。' },
  'google-gemini': { label: 'Google Gemini API · 原生 v1beta', kind: 'google_gemini', url: '', options: { auth_mode: 'api_key' }, note: '使用 Gemini API Key。' },
  anthropic: { label: 'Anthropic Claude', kind: 'anthropic', url: 'https://api.anthropic.com', note: '使用 Messages 协议。' },
  'openai-responses': { label: 'OpenAI API · Responses', kind: 'openai_responses', url: 'https://api.openai.com/v1', note: '使用 OpenAI Responses 协议。' },
  openai: { label: 'OpenAI · Chat Completions', kind: 'openai-compatible', url: 'https://api.openai.com/v1', options: { compat: { max_tokens_field: 'max_completion_tokens', thinking_format: 'openai' } } },
  deepseek: { label: 'DeepSeek 官方', kind: 'openai-compatible', url: 'https://api.deepseek.com/v1', options: { compat: { thinking_format: 'deepseek' } } },
  openrouter: { label: 'OpenRouter', kind: 'openai-compatible', url: 'https://openrouter.ai/api/v1', options: { compat: { thinking_format: 'openrouter' } } },
  moonshot: { label: 'Moonshot / Kimi API', kind: 'openai-compatible', url: 'https://api.moonshot.cn/v1', options: { compat: { thinking_format: 'zai' } } },
  minimax: { label: 'MiniMax · Anthropic 兼容', kind: 'anthropic', url: 'https://api.minimaxi.com/anthropic' },
  zai: { label: '智谱 Z.ai / GLM', kind: 'openai-compatible', url: 'https://open.bigmodel.cn/api/paas/v4', options: { compat: { thinking_format: 'zai' } } },
  qwen: { label: '通义千问 DashScope', kind: 'openai-compatible', url: 'https://dashscope.aliyuncs.com/compatible-mode/v1', options: { compat: { thinking_format: 'qwen' } } },
  xai: { label: 'xAI Grok', kind: 'openai-compatible', url: 'https://api.x.ai/v1', options: { compat: { thinking_format: 'openai' } } },
  groq: { label: 'Groq', kind: 'openai-compatible', url: 'https://api.groq.com/openai/v1', options: { compat: { max_tokens_field: 'max_completion_tokens', thinking_format: 'openai' } } },
  mistral: { label: 'Mistral', kind: 'openai-compatible', url: 'https://api.mistral.ai/v1' },
  'azure-openai': { label: 'Azure OpenAI', kind: 'azure_openai', url: '', options: { auth_mode: 'azure_api_key' }, note: '填写 Azure 资源地址和部署名称；可在高级参数设置 API 版本。' },
  'local-openai': { label: '本地 Ollama / vLLM / LM Studio', kind: 'openai-compatible', url: 'http://127.0.0.1:11434/v1', note: '按本地服务实际端口修改，服务无需 Key 时可留空。' },
  google: { label: 'Google Gemini · OpenAI 兼容', kind: 'openai-compatible', url: 'https://generativelanguage.googleapis.com/v1beta/openai/', note: '通过 Google 的 OpenAI 兼容接口连接。' },
  'custom-openai': { label: '其他服务 · OpenAI 兼容', kind: 'openai-compatible', url: '', note: '填写服务商提供的基础地址。' },
  'custom-anthropic': { label: '其他服务 · Messages 兼容', kind: 'anthropic', url: '', note: '填写支持 Messages 的服务地址。' },
  claude_cli: { label: '本地 Claude Code', kind: 'claude_cli', url: '', note: '沿用本机 Claude CLI 配置，可使用已登录账户或已配置的自定义服务。' },
  codex_cli: { label: '本地 Codex CLI', kind: 'codex_cli', url: '', note: '使用本机已有登录，无需 API Key。' },
  kimi_cli: { label: '本地 Kimi Code CLI', kind: 'kimi_cli', url: '', note: '使用本机已有登录，型号与思考选项可从会话目录读取。' },
};

export const vertexAuthModes = {
  sa_json: 'Service Account JSON（存入软件密钥库）',
  adc: '本机 gcloud ADC 登录态',
  api_key: 'Vertex Express API Key',
};
export const vertexLocations = ['global', 'us-central1', 'us-east5', 'europe-west1', 'asia-east1', 'us', 'eu'];
export const messagesServiceNeedsAddress = service => ['custom-anthropic', 'custom-messages'].includes(service);

export function serviceForDraft(draft) {
  if (['claude_cli', 'codex_cli', 'kimi_cli'].includes(draft.kind)) return draft.kind;
  const preset = draft.options?.preset;
  if (Object.hasOwn(serviceChoices, preset) && serviceChoices[preset].kind === draft.kind) return preset;
  const dedicated = { google_vertex: 'google-vertex', google_gemini: 'google-gemini', openai_responses: 'openai-responses', azure_openai: 'azure-openai' }[draft.kind];
  if (dedicated) return dedicated;
  const match = Object.entries(serviceChoices).find(([, row]) => row.url && row.kind === draft.kind && addressIdentity(row.kind, row.url) === addressIdentity(draft.kind, draft.url));
  return match?.[0] || (draft.kind === 'anthropic' ? 'custom-anthropic' : 'custom-openai');
}
export function serviceDraftPatch(service) {
  const row = serviceChoices[service === 'custom-messages' ? 'custom-anthropic' : service];
  if (!row) throw new Error('请选择可用的服务或本地 CLI。');
  const options = service.endsWith('_cli') ? {} : { preset: service, ...row.options,
    ...(row.options?.compat ? { compat: { ...row.options.compat } } : {}) };
  return { kind: row.kind, url: row.url, options, model: '', maxOutputTokens: '', reasoningEffort: '', thinkingMode: '', thinkingBudget: '', thinkingDisplay: '', outputEffort: '', clearUnsupportedCli: false, secret: '', legacyEnv: false };
}
export function connectionLabel(provider) {
  const service = serviceChoices[serviceForDraft({ kind: provider.kind, url: provider.base_url, options: provider.options })]?.label || provider.kind;
  let host = ''; try { host = new URL(provider.base_url).host; } catch { /* Local connection. */ }
  const location = provider.kind === 'google_vertex' ? provider.options?.location || 'global' : '';
  return [service, host, location, provider.id].filter(Boolean).join(' · ');
}

export function projectFromServiceAccount(text) {
  try {
    const value = JSON.parse(text.replace(/^\uFEFF/, ''));
    if ((value.type && value.type !== 'service_account') || typeof value.client_email !== 'string' || typeof value.private_key !== 'string'
      || !/-----BEGIN (RSA )?PRIVATE KEY-----/.test(value.private_key)) throw new Error();
    return typeof value.project_id === 'string' && /^[A-Za-z0-9._:-]{1,256}$/.test(value.project_id) ? value.project_id : '';
  } catch { throw new Error('请粘贴完整的 Google Cloud 服务账号 JSON。'); }
}

export async function saveServiceAccountKey(host, text, projectId, onReceipt) {
  const hint = projectFromServiceAccount(text);
  if (!projectId?.trim() && !hint) throw new Error('这份 JSON 未提供 Project ID，请先填写。');
  const name = 'vertex-sa-' + globalThis.crypto.randomUUID();
  onReceipt?.({ operation_id: name, status: 'unknown' });
  let result;
  try { result = await host.secrets.set({ name, operation_id: name, value: text.trim().replace(/^\uFEFF/, '') }); }
  catch { throw new Error('未确认密钥保存结果，请在 Key 管理中查询原操作。'); }
  onReceipt?.({ operation_id: name, ...result });
  if (result?.ok !== true || result.status !== 'committed' || result.usable === false) throw new Error('服务账号未确认存入软件密钥库，请在 Key 管理中核对保存记录。');
  return { name, hint };
}
export function probeExecutionNote(kind, savedEffort = '', execution = null) {
  const actual = execution?.provider_kind === kind ? execution : null;
  if (kind === 'codex_cli') return 'Codex CLI 探针明确请求 Max；连接测试使用这里保存的档位。';
  if (kind === 'kimi_cli') {
    const effort = actual?.request_options?.reasoning_effort || savedEffort;
    return effort ? `Kimi CLI 探针使用已保存档位 ${effort}，发送前按本次 CLI 实际提供的选项核对。` : 'Kimi CLI 探针沿用当前 CLI 配置。';
  }
  if (kind === 'claude_cli') return 'Claude 探针沿用本机 CLI 配置（登录或自定义服务）。';
  return 'HTTP 探针沿用现有专用检查参数，连接测试的可选参数单独保存。';
}

export function probeStartBlock({ disabled, busy, querying, cancelling, dirty, draftReason, selected, hasProbe, localRecovery, running }) {
  if (busy || querying || cancelling || running) return '测试正在处理中，请先查询原测试。';
  if (disabled) return '请先处理当前保存或操作。';
  if (dirty || draftReason) return draftReason || '先保存修改，再测试这份连接。';
  if (!hasProbe) return '当前桌面接口暂不支持连接测试。';
  if (!selected || selected.state !== 'ready' || !selected.configuration_sha) return '连接尚未就绪，请补齐配置或刷新状态。';
  if (localRecovery) return '先收好原测试记录，再发起新测试。';
  return '';
}

export function savedPurposeMatches(settings, purpose, selected) {
  if (!selected) return false;
  const upstream = purpose === 'memory' ? 'beat' : ['director_light', 'sidequest_gen'].includes(purpose) ? 'director' : null;
  const role = settings.roles?.[purpose] || (upstream ? settings.roles?.[upstream] : null);
  if (!role) return selected.mode === 'default';
  const provider = settings.providers?.find(row => row.id === role.provider), actual = selected.provider;
  if (!provider || !actual || provider.id !== actual.id || provider.kind !== actual.kind) return false;
  const address = row => addressIdentity(row.kind, row.base_url, row.options);
  const ref = row => usesAdc(row.kind, row.options) ? null : row.key_ref;
  if (address(provider) !== address(actual) || optionsIdentity(provider.options) !== optionsIdentity(actual.options)
      || (ref(provider)?.store || null) !== (ref(actual)?.store || null) || (ref(provider)?.name || null) !== (ref(actual)?.name || null)) return false;
  const model = value => provider.kind === 'kimi_cli' ? value || '' : (value || '').trim();
  if (model(role.model) !== model(selected.model)) return false;
  // These fields describe the saved role, not provider defaults or runtime caps.
  const comparable = value => value && typeof value === 'object' ? Object.keys(value).sort().map(key => [key, value[key]]) : value ?? null;
  if (purpose === 'embedding') {
    const dimensions = Object.hasOwn(role, 'dimensions') ? role.dimensions || null : 256;
    if (dimensions !== selected.dimensions) return false;
  }
  return ['max_output_tokens', 'thinking', 'output_config', 'reasoning_effort'].every(name => JSON.stringify(comparable(role[name])) === JSON.stringify(comparable(selected[name])));
}

export function shortModelError(probe) {
  const status = probe?.http_status;
  if ([401, 403].includes(status)) return '服务拒绝了访问，请检查 Key 和账户权限。';
  if (status === 404) return '没有找到接口或模型，请检查地址和模型 ID。';
  if (status === 429) return '服务暂时无法处理，请检查额度或稍后再试。';
  if (status >= 500) return '模型服务暂时出错，可以稍后再试。';
  if (status >= 400 || probe?.probe_ok === false && probe?.delivery?.state !== 'outcome_unknown') return '这次测试未通过，请查看下方详情核对原因。';
  return '';
}
