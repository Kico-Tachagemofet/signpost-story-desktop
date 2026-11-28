export function kimiEffort(value, previous, sameBinding) {
  if (value === undefined) return sameBinding && previous?.reasoning_effort !== undefined ? kimiEffort(previous.reasoning_effort) : {};
  if (value === '') return {};
  if (typeof value !== 'string' || !value.trim() || value !== value.trim() || value.length > 256 || /[\x00-\x1f\x7f]/.test(value)) throw new Error('Kimi思考档位须为CLI选项的精确值，最多256字符，不加首尾空白，或留空。');
  return { reasoning_effort: value };
}
export function kimiThinkingOptions(catalog, model) {
  if (catalog?.source !== 'session_config' || catalog?.provider !== 'kimi_cli' || typeof catalog.current_model !== 'string') return null;
  const current = model || catalog.current_model;
  if (current !== catalog.current_model) return null;
  const options = catalog.models?.find(row => row.id === current)?.thinking_options;
  return Array.isArray(options) && options.every(value => typeof value === 'string' && value.length <= 256) ? [...new Set(options)] : null;
}
export function kimiUnsupportedFields(settings, draft) {
  if (draft.kind !== 'kimi_cli') return [];
  const fields = new Set();
  if (draft.maxOutputTokens !== undefined && draft.maxOutputTokens !== '') fields.add('max_output_tokens');
  if (draft.thinkingMode) fields.add('thinking');
  if (draft.outputEffort) fields.add('output_config');
  const role = settings.roles?.[draft.purpose], provider = settings.providers?.find(row => row.id === role?.provider);
  if (!draft.clearUnsupportedCli && provider?.kind === 'kimi_cli' && draft.providerId === provider.id && (role.model || '') === draft.model)
    for (const name of ['max_output_tokens', 'thinking', 'output_config']) if (Object.hasOwn(role, name)) fields.add(name);
  return [...fields];
}
