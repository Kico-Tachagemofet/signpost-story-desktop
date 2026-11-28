export function operationError(value) {
  const error = value?.error ?? value;
  return value?.detail || (typeof error === 'string' ? error : error?.detail || error?.message) || '这次操作尚未完成，请保留内容后重试。';
}
export function checked(value) {
  if (value?.ok === false) throw Object.assign(new Error(operationError(value)), {
    code: typeof value.error === 'string' ? value.error : value.error?.code || value.code,
  });
  return value;
}
