export function messagesDraftFields(role = {}) {
  return { thinkingMode: role.thinking?.type || '',
    thinkingBudget: Number.isSafeInteger(role.thinking?.budget_tokens) ? String(role.thinking.budget_tokens) : '',
    thinkingDisplay: role.thinking?.display || '', outputEffort: role.output_config?.effort || '' };
}

export function messagesDraftParameters(draft) {
  const thinking = draft.thinkingMode ? { type: draft.thinkingMode } : '';
  if (thinking && thinking.type === 'enabled') {
    if (!/^\d+$/.test(String(draft.thinkingBudget).trim())) throw new Error('思考预算请填写至少1024的整数。');
    thinking.budget_tokens = Number(draft.thinkingBudget);
  }
  if (thinking && thinking.type !== 'disabled' && draft.thinkingDisplay) thinking.display = draft.thinkingDisplay;
  return { thinking, outputConfig: draft.outputEffort ? { effort: draft.outputEffort } : '' };
}

// Undefined preserves an already bound saved value; empty string explicitly
// removes it. Null and zero never stand in for an omitted protocol parameter.
export function messagesRoleOptions({ kind, previous = {}, sameBinding, thinking, outputConfig, maxOutputTokens }) {
  if (kind !== 'anthropic') {
    if ([thinking, outputConfig].some(value => value !== undefined && value !== '')) throw new Error('thinking与output_config只用于Messages协议。');
    return {};
  }
  const saved = (name, value) => value === undefined ? sameBinding ? previous[name] : '' : value;
  const result = {}, thought = saved('thinking', thinking), output = saved('output_config', outputConfig);
  if (thought !== undefined && thought !== '') {
    if (!thought || Array.isArray(thought) || typeof thought !== 'object' || !['adaptive', 'enabled', 'disabled'].includes(thought.type)) throw new Error('请选择有效的Messages思考模式，或留空省略。');
    if (Object.keys(thought).some(key => !['type', 'budget_tokens', 'display'].includes(key))) throw new Error('Messages思考参数含未支持字段。');
    result.thinking = { type: thought.type };
    if (thought.type === 'enabled') {
      if (!Number.isSafeInteger(thought.budget_tokens) || thought.budget_tokens < 1024) throw new Error('思考预算至少1024，且须为整数。');
      if (Number.isSafeInteger(maxOutputTokens) && thought.budget_tokens >= maxOutputTokens) throw new Error('思考预算须小于明确填写的输出token数。');
      result.thinking.budget_tokens = thought.budget_tokens;
    } else if (Object.hasOwn(thought, 'budget_tokens')) throw new Error('此思考模式不接受budget_tokens。');
    if (thought.display !== undefined) {
      if (thought.type === 'disabled' || !['summarized', 'omitted'].includes(thought.display)) throw new Error('请选择有效的思考显示方式，或留空。');
      result.thinking.display = thought.display;
    }
  }
  if (output !== undefined && output !== '') {
    if (!output || typeof output !== 'object' || Array.isArray(output) || Object.keys(output).some(key => key !== 'effort') || !['low', 'medium', 'high', 'xhigh', 'max'].includes(output.effort)) throw new Error('请选择有效的output_config.effort，或留空省略。');
    result.output_config = { effort: output.effort };
  }
  return result;
}
