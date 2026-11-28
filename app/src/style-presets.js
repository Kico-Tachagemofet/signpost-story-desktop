/** Transport-independent helpers for the local preset editor. */
export const stylePresetKinds = Object.freeze({
  style: '个人文风', scene_technique: '场景写法', base: '表达基底（只读）',
  protocol: '输出合同（只读）', adapter: '模型适配（只读）', routing_policy: '导演路由（只读）',
});
export const draftFields = Object.freeze(['name', 'kind', 'description', 'when_to_use', 'guide', 'examples']);

export function presetDraft(preset = {}) {
  return Object.fromEntries(draftFields.map(key => [key, preset[key] ?? (key === 'kind' ? 'style' : '')]));
}

export function draftChanged(draft, original) {
  return draftFields.some(key => draft?.[key] !== original?.[key]);
}

export function validatePresetDraft(draft) {
  if (!['style', 'scene_technique'].includes(draft.kind)) return '基础协议与模型适配只能查看。';
  if (!draft.name.trim()) return '请填写名称。';
  if (!draft.when_to_use.trim()) return '请说明导演何时选择它。';
  if (!draft.guide.trim()) return '请填写实际写法指导。';
  return null;
}

function businessResult(response) {
  if (response?.ok === false || response?.error) {
    const detail = response.error || response;
    const error = new Error(detail.detail || detail.message || '预设操作未完成。');
    error.code = detail.code || 'PRESET_REQUEST_FAILED';
    error.detail = error.message;
    error.current_version = detail.current_version;
    error.status = response.http_status || detail.http_status || detail.status;
    error.result_status = detail.result_status;
    throw error;
  }
  return response?.result ?? response?.data ?? response;
}

/** request({method,path,body?}) uses the app's existing authenticated transport. */
export function createStylePresetsApi(request) {
  if (typeof request !== 'function') throw new Error('请连接现有宿主传输。');
  const send = async (method, path, body) => businessResult(await request({ method, path, ...(body === undefined ? {} : { body }) }));
  return {
    list: () => send('GET', '/style/presets'),
    get: (id, version) => send('GET', `/style/presets/${encodeURIComponent(id)}${version == null ? '' : `?version=${encodeURIComponent(version)}`}`),
    save: payload => send('POST', '/style/presets/save', payload),
    activate: payload => send('POST', '/style/presets/activation', payload),
    preview: payload => send('POST', '/style/presets/preview', payload),
  };
}

export function savePresetCommand({ record, draft, copyFrom = null }, requestId) {
  const problem = validatePresetDraft(draft);
  if (problem) throw new Error(problem);
  if (record?.read_only && !copyFrom) throw new Error('请先复制内置原件。');
  return {
    request_id: requestId,
    preset_id: copyFrom ? null : (record?.id || null),
    expected_version: copyFrom ? null : (record?.latest_version || null),
    copy_from: copyFrom ? { id: copyFrom.id, version: copyFrom.version } : null,
    draft: presetDraft(draft),
  };
}

export function activationCommand(record, enabled, requestId) {
  return { request_id: requestId, preset_id: record.id, version: record.version, enabled };
}

export function presetError(error) {
  const detail = error?.detail || error?.message || '操作未完成。';
  return error?.code === 'VERSION_CONFLICT'
    ? `${detail} 当前版本：${error.current_version ?? '未启用'}。草稿仍保留。`
    : detail;
}

export function writeOutcomeUnknown(error) {
  const rejected = ['VERSION_CONFLICT', 'REQUEST_ID_CONFLICT', 'INVALID_DRAFT', 'READ_ONLY_KIND',
    'READ_ONLY_PRESET', 'INVALID_COPY_SOURCE', 'INVALID_ACTIVATION', 'PRESET_NOT_FOUND',
    'VERSION_NOT_FOUND', 'REQUEST_ID_REQUIRED', 'PRESET_PACK_INVALID', 'BUILTIN_SOURCE_MISSING',
    'BUILTIN_SOURCE_INVALID', 'UNAUTHORIZED', 'FORBIDDEN'];
  return !rejected.includes(error?.code);
}

/** The toolbox has explicit saved configurations and separately applied bindings. */
export function toolboxScopeQuery(scope, extra = {}) {
  const values = scope?.kind === 'current_branch'
    ? { game_id: scope.game_id, branch_id: scope.branch_id }
    : { scope_kind: 'new_game_defaults' };
  const query = new URLSearchParams();
  for (const [key, value] of Object.entries({ ...values, ...extra })) if (value !== undefined && value !== null && value !== '') query.set(key, String(value));
  return query.toString() ? `?${query}` : '';
}

export function createPromptToolboxApi(request) {
  if (typeof request !== 'function') throw new Error('请连接现有宿主传输。');
  const send = async (method, path, body) => businessResult(await request({ method, path, ...(body === undefined ? {} : { body }) }));
  return {
    load: (scope, extra) => send('GET', `/style/toolbox${toolboxScopeQuery(scope, extra)}`),
    save: payload => send('POST', '/style/toolbox/save', payload),
    apply: payload => send('POST', '/style/toolbox/apply', payload),
    preview: payload => send('POST', '/style/toolbox/preview', payload),
    history: (scope, extra) => send('GET', `/style/toolbox/history${toolboxScopeQuery(scope, extra)}`),
    requestSnapshot: (attemptId, scope) => send('GET', `/style/toolbox/requests/${encodeURIComponent(attemptId)}${toolboxScopeQuery(scope)}`),
  };
}

export function toolboxWriteOutcomeUnknown(error) {
  if (error?.result_status === 'unknown' || error?.code === 'STYLE_STORAGE_PENDING') return true;
  const rejected = ['VERSION_CONFLICT', 'LIBRARY_VERSION_CONFLICT', 'APPLIED_VERSION_CONFLICT', 'REQUEST_ID_CONFLICT',
    'TOOLBOX_SCOPE_CHANGED', 'SOURCE_NOT_FOUND', 'PACKAGE_NOT_FOUND', 'CONFIG_NOT_FOUND', 'REQUEST_SNAPSHOT_NOT_FOUND',
    'UNAUTHORIZED', 'FORBIDDEN'];
  if (rejected.includes(error?.code) || error?.status >= 400 && error?.status < 500) return false;
  return true;
}
