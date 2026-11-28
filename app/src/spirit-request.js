// An unresolved paid submission is immutable until its original request is
// reconciled. Keep only its bounded text/reference payload, never credentials.
const fallback = new Map();
const memoryStore = { getItem: key => fallback.get(key) ?? null, setItem: (key, value) => fallback.set(key, value), removeItem: key => fallback.delete(key) };
export function readingRequestStore() {
  try { return globalThis.localStorage || memoryStore; }
  catch { throw new Error('本机无法保存待确认的请求，本次尚未提交解读。'); }
}
export function readingRequestKey(packet, threadId = null) {
  return 'dnd.spirit.pending.v1:' + [packet.subject?.subject_id || 'leon', packet.sidebar_session_id, packet.draw_id, threadId || 'initial'].map(encodeURIComponent).join('/');
}
export function loadReadingRequest(key, storage = readingRequestStore()) {
  const raw = storage.getItem(key);
  if (!raw) return null;
  let parsed;
  try { parsed = JSON.parse(raw); } catch { throw new Error('有一笔待确认的解读记录无法读取，请保留记录后检查。'); }
  if (raw.length > 200000 || !parsed || typeof parsed.request_id !== 'string' || typeof parsed.draw_id !== 'string') throw new Error('待确认解读的记录需要检查，本次不会另发请求。');
  return parsed;
}
export function saveReadingRequest(key, payload, storage = readingRequestStore()) {
  storage.setItem(key, JSON.stringify(payload));
}
export function clearReadingRequest(key, storage = readingRequestStore()) { storage.removeItem(key); }
export function definitiveReadingRejection(error) {
  return ['VALIDATION', 'SPIRIT_CONTEXT_CHANGED', 'NO_GAME', 'SPIRIT_PACKET_INCOMPLETE', 'SPIRIT_SESSION_UNKNOWN',
    'SPIRIT_DRAW_UNKNOWN', 'SPIRIT_SUBJECT_MISMATCH', 'SPIRIT_TARGET_REQUIRED', 'SPIRIT_BUSY', 'SPIRIT_READING_BUSY'].includes(error?.code);
}
