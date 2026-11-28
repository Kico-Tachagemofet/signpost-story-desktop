import { publicProbeOutcome } from './model-connection.js';

export function consumeOpenPickerEscape(event, open, close) {
  if (!open || event.key !== 'Escape') return false;
  event.preventDefault(); event.stopPropagation(); close(); return true;
}

export function probeCancelledBeforeSend(cancellation, ticket) {
  if (!cancellation || !ticket) return false;
  const requestId = cancellation.request_id;
  return typeof requestId === 'string' && requestId.length > 0 && requestId.trim() === requestId
    && !/[\u0000-\u001f\u007f]/.test(requestId) && requestId === ticket.request_id
    && cancellation.local_only === true && cancellation.model_calls === 0;
}

// Search labels without changing the supplier's exact model ID or order.
export function catalogOptions(models, query = '') {
  const seen = new Set(), needle = query.trim().toLowerCase();
  return (Array.isArray(models) ? models : []).filter(row => {
    if (typeof row?.id !== 'string' || !row.id || typeof row.label !== 'string' || seen.has(row.id)) return false;
    seen.add(row.id);
    return !needle || row.id.toLowerCase().includes(needle) || row.label.toLowerCase().includes(needle);
  });
}

export function selectedCatalogModel(models, value) {
  return catalogOptions(models).find(row => row.id === value) || null;
}

export function compactConnectionStatus({ selected, probe, dirty = false, pending = false }) {
  if (dirty) return { kind: 'changed', label: '配置已修改', detail: '先保存，再测试已保存连接。' };
  const outcome = publicProbeOutcome(probe);
  if (outcome?.failed) return { kind: 'failed', label: `失败${outcome.http_status != null ? ` · HTTP ${outcome.http_status}` : ''}`,
    detail: probe.configuration_matches_current === true && probe.credentials_match_current === true ? '' : '这是原测试结果，当前连接尚未验证。' };
  if (pending || outcome?.unknown) return { kind: 'unknown', label: '测试结果未知', detail: '先查原测试；新测试可能再次计费。' };
  if (!selected || selected.state !== 'ready') return { kind: 'incomplete', label: '配置待补齐', detail: selected?.issues?.map(row => row.detail).join('；') || '引擎尚未确认可用配置。' };
  if (probe?.probe_ok === true && probe.configuration_matches_current === true && probe.credentials_match_current === true)
    return selected?.provider?.kind === 'kimi_cli' || probe.provider === 'kimi_cli'
      ? { kind: 'responded', label: 'CLI测试收到文本', detail: '未核验套餐或CLI登录持续有效；正式演员／导演仍需结构校验。' }
      : { kind: 'connected', label: '已连接', detail: '已保存的连接收到有效测试回复。' };
  return { kind: 'untested', label: '未测试', detail: probe ? '原测试未验证当前配置或Key。' : '读取型号、保存配置都不等于测试连接。' };
}

// Only the public diagnostic DTO is shown; full probe objects may contain
// response text and are not request-shape evidence.
export function publicModelDiagnostics(probe) {
  const scalar = value => typeof value === 'string' || typeof value === 'number' ? value : null;
  const boolean = value => typeof value === 'boolean' ? value : null;
  const error = probe?.provider_error;
  const provider_error = error && typeof error === 'object' ? { type: scalar(error.type), code: scalar(error.code), param: scalar(error.param), message: typeof error.message === 'string' ? error.message : '' } : null;
  const row = probe?.request_summary;
  const request_summary = row && typeof row === 'object' ? {
    endpoint: row.endpoint ? { host: scalar(row.endpoint.host), path: scalar(row.endpoint.path) } : null,
    model: scalar(row.model), max_tokens: scalar(row.max_tokens), max_tokens_sent: boolean(row.max_tokens_sent),
    thinking: row.thinking ? { type: scalar(row.thinking.type), ...(row.thinking.budget_tokens !== undefined ? { budget_tokens: scalar(row.thinking.budget_tokens) } : {}), ...(row.thinking.display !== undefined ? { display: scalar(row.thinking.display) } : {}) } : null,
    output_config: row.output_config ? { effort: scalar(row.output_config.effort) } : null,
    reasoning_effort: scalar(row.reasoning_effort), stream: boolean(row.stream), system_format: scalar(row.system_format), system_block_count: scalar(row.system_block_count),
    message_shapes: (Array.isArray(row.message_shapes) ? row.message_shapes : []).map(item => ({ role: scalar(item.role), content_format: scalar(item.content_format), block_count: scalar(item.block_count) })),
    header_names: (Array.isArray(row.header_names) ? row.header_names : []).filter(value => typeof value === 'string'),
    prepared: boolean(row.prepared), sent: boolean(row.sent),
  } : null;
  const cli = probe?.provider === 'kimi_cli' ? { provider: 'kimi_cli', selected_model: scalar(probe.selected_model), credential_scope: scalar(probe.credential_scope), cli_login_verified: boolean(probe.cli_login_verified), usage_note: 'context_usage是上下文占用，不是计费用量；所选型号不是服务独立报告。' } : undefined;
  return { provider_error, request_summary, ...(cli ? { cli } : {}) };
}
