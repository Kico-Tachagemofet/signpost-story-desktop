import { addressIdentity, isCliProvider, optionsIdentity, providerDraftConfig, providerSupportsPurpose } from './settings.js';
import { messagesServiceNeedsAddress } from './model-ui.js';

export function catalogConnection(settings, purpose, draft, names = []) {
  let connection;
  if (draft.inherit) {
    const upstream = purpose === 'memory' ? 'beat' : (purpose === 'director_light' || purpose === 'sidequest_gen') ? 'director' : null;
    const role = settings.roles?.[upstream], provider = settings.providers?.find(row => row.id === role?.provider);
    if (!provider) throw new Error('先保存上游连接，再读取沿用连接的型号列表。');
    if (!providerSupportsPurpose(provider.kind, purpose)) throw new Error('这个用途尚不支持沿用该CLI，请选择独立连接。');
    return { purpose, provider_id: provider.id };
  }
  if (!providerSupportsPurpose(draft.kind, purpose)) throw new Error('此用途尚不支持所选连接。');
  if (messagesServiceNeedsAddress(draft.service) && !draft.url.trim()) throw new Error('请先填写这家服务的地址，再读取模型列表。');
  if (draft.secret) throw new Error('API Key仍是未保存草稿；先明确保存此Key，再读取列表。');
  if (draft.legacyEnv) throw new Error('请在软件里重新保存Key，不读取系统环境变量。');
  if (isCliProvider(draft.kind)) connection = { kind: draft.kind, base_url: null, key_ref: null };
  else {
    connection = providerDraftConfig(draft);
    const name = connection.key_ref?.name;
    if (name && !names.includes(name) && !settings.providers?.some(provider => provider.key_ref?.store === 'os_keychain' && provider.key_ref.name === name)) throw new Error('这个软件Key引用尚未保存；先保存Key，或明确选择已有引用。');
  }
  return { purpose, connection };
}

export function catalogIdentity(settings, purpose, draft, credentialRevision = '') {
  const upstream = purpose === 'memory' ? 'beat' : (purpose === 'director_light' || purpose === 'sidequest_gen') ? 'director' : null;
  const provider = draft.inherit ? settings.providers?.find(row => row.id === settings.roles?.[upstream]?.provider) : null;
  return JSON.stringify([purpose, draft.inherit, draft.providerId, draft.kind, draft.url, draft.keyName,
    Boolean(draft.secret), Boolean(draft.legacyEnv), optionsIdentity(draft.options), provider || null, credentialRevision]);
}

export function catalogBindingMatches(input, binding) {
  if (!binding || binding.purpose !== input.purpose) return false;
  if (input.provider_id) return binding.source === 'saved_provider' && binding.provider_id === input.provider_id;
  const connection = input.connection;
  if (!connection || binding.source !== 'connection' || binding.kind !== connection.kind) return false;
  const address = row => addressIdentity(row.kind, row.base_url, row.options);
  return address(binding) === address(connection)
    && optionsIdentity(binding.options) === optionsIdentity(connection.options)
    && (binding.key_ref?.store || null) === (connection.key_ref?.store || null)
    && (binding.key_ref?.name || null) === (connection.key_ref?.name || null);
}

export function publicProbeOutcome(probe) {
  if (!probe) return null;
  const http = Number.isInteger(probe.http_status) ? probe.http_status : null;
  const httpFailure = http != null && http >= 400;
  const unknown = !httpFailure && probe.delivery?.state === 'outcome_unknown';
  const failed = !unknown && (probe.probe_ok === false || httpFailure);
  const detail = typeof probe.error_detail === 'string' ? probe.error_detail
    : probe.error_detail?.detail || probe.error_detail?.message || probe.error?.detail || probe.error?.message || '';
  return { failed, unknown, http_status: http,
    label: failed ? `连接测试失败${http != null ? `（HTTP ${http}）` : ''}` : unknown ? '原测试结果未知，可能已执行或计费' : probe.probe_ok === true ? '已保存连接收到有效回复' : '原测试记录可查，尚未证明连接可用',
    detail, requested_model: typeof probe.requested_model === 'string' && probe.requested_model ? probe.requested_model : null,
    // The legacy observed_model could contain the configured model. Only the
    // new explicitly reported field establishes what the service reported.
    reported_model: typeof probe.reported_model === 'string' && probe.reported_model ? probe.reported_model : null,
    usage: probe.usage && typeof probe.usage === 'object' ? probe.usage : null };
}
