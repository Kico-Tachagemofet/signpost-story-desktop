import { purposeDefinitions } from './settings.js';

export const keyWritePending = receipt => Boolean(receipt?.operation_id && (['unknown', 'pending', 'conflict', 'save_pending'].includes(receipt.status) || receipt.status === 'committed' && receipt.usable === false));
export const keyDisplayName = (metadata, keyId) => metadata?.keys?.find(row => row.key_id === keyId)?.display_name || keyId;
export function checkedKeyMetadata(value) {
  if (value?.ok === false || !Array.isArray(value?.keys) || !Array.isArray(value?.unresolved_references)) throw new Error(value?.detail || 'Key元数据尚未读到。');
  if (value.keys.some(row => typeof row.key_id !== 'string' || typeof row.display_name !== 'string' || !Array.isArray(row.references))) throw new Error('Key元数据格式尚未确认。');
  const references = rows => rows.map(row => {
    if (!['provider', 'speech', 'translation'].includes(row.kind) || typeof row.connection_id !== 'string' || !Array.isArray(row.purposes) || !Array.isArray(row.inherited_purposes) || [...row.purposes, ...row.inherited_purposes].some(item => typeof item !== 'string')) throw new Error('Key引用范围格式尚未确认。');
    return { kind: row.kind, connection_id: row.connection_id, purposes: [...row.purposes], inherited_purposes: [...row.inherited_purposes] };
  });
  return { usable: value.usable === true,
    keys: value.keys.map(row => ({ key_id: row.key_id, display_name: row.display_name, masked: '••••••••', present: row.present === true, can_delete: row.can_delete === true, references: references(row.references) })),
    unresolved_references: value.unresolved_references.map(row => { if (typeof row.key_id !== 'string' || !Array.isArray(row.references)) throw new Error('缺失Key引用格式尚未确认。'); return { key_id: row.key_id, references: references(row.references) }; }) };
}
export function keyReferenceLabel(reference) {
  const names = rows => (rows || []).map(purpose => purpose === 'st_translation' ? '小剧场中英对照' : (purposeDefinitions[purpose] || purpose)).join('、');
  const kindPrefix = reference.kind === 'speech' ? '声音' : reference.kind === 'translation' ? '翻译' : '连接';
  return kindPrefix + ' ' + reference.connection_id
    + (reference.purposes?.length ? ' · ' + names(reference.purposes) : ' · 暂无直接用途')
    + (reference.inherited_purposes?.length ? ' · 沿用：' + names(reference.inherited_purposes) : '');
}
export function createKeyPayload(keyId, value, operationId, metadata) {
  if (!/^[A-Za-z0-9][A-Za-z0-9_.-]{0,95}$/.test(keyId || '') || !value) throw new Error('请填写有效的内部ID和新Key。');
  if (metadata?.keys?.some(row => row.key_id === keyId)) throw new Error('此ID已存在，请使用替换功能。');
  return { operation_id: operationId, name: keyId, value };
}
export function renameKeyPayload(row, displayName, operationId) {
  const label = displayName.trim();
  if (!label || label.length > 80 || /[\x00-\x1f\x7f]/.test(label)) throw new Error('显示名须为1至80字符，可用中文。');
  return { operation_id: operationId, key_id: row.key_id, display_name: label, expected_display_name: row.display_name };
}
export function replaceKeyPayload(row, value, acknowledged, operationId) {
  if (!row?.present || !Array.isArray(row.references) || !value || !acknowledged) throw new Error('请填写新Key，并确认真实引用影响。');
  return { operation_id: operationId, name: row.key_id, value, confirm_replace: true,
    expected_references: JSON.parse(JSON.stringify(row.references)) };
}
export function mayRemoveKey(row, metadata) {
  return Boolean(metadata?.usable && row?.present && row.can_delete === true && Array.isArray(row.references) && row.references.length === 0);
}
export function keyOperationError(result) {
  return { code: typeof result?.error === 'string' ? result.error : result?.error?.code || result?.code,
    message: result?.detail || result?.error?.detail || '原操作尚未确认，请查询原编号。', references: result?.references || result?.error?.references || [] };
}
export function keyReceipt(result, operationId, scope) {
  return { operation_id: operationId, scope, status: result?.status || 'unknown',
    ...(result?.usable !== undefined ? { usable: result.usable } : {}), ...(result?.synced !== undefined ? { synced: result.synced } : {}),
    ...(Array.isArray(result?.pending_key_changes) ? { pending_key_changes: result.pending_key_changes.map(row => ({ key_id: row.key_id, kind: row.kind,
      references: (row.references || []).map(reference => ({ kind: reference.kind, connection_id: reference.connection_id, purposes: [...reference.purposes], inherited_purposes: [...reference.inherited_purposes] })) })) } : {}) };
}
export function keyRecoveryBody(receipt, acknowledged) {
  const body = { operation_id: receipt.operation_id, scope: receipt.scope || 'keys' };
  if (body.scope === 'labels' || receipt.status === 'committed') return body;
  if (!Array.isArray(receipt.pending_key_changes)) throw new Error('先查询原操作，读取真实待恢复影响。');
  const used = receipt.pending_key_changes.filter(row => row.references?.length);
  if (used.some(row => row.kind === 'remove')) throw new Error('原待删除Key已被引用，请先在对应设置中解绑。');
  if (used.length > 1) throw new Error('原记录涉及多份使用中的Key，需保留记录另行核对。');
  if (used.length) {
    if (!acknowledged) throw new Error('请确认补完此替换的真实引用影响。');
    body.confirm_replace = true; body.expected_references = JSON.parse(JSON.stringify(used[0].references));
  }
  return body;
}
export function keyRecoveryReceipt(result, previous) {
  if (result?.status === 'not_started' && keyWritePending(previous)) {
    const { pending_key_changes, ...retained } = previous;
    return retained;
  }
  return keyReceipt(result, previous.operation_id, previous.scope || 'keys');
}
