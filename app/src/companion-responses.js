import { checked } from './sidebar.js';
import { requestId } from './client.js';

// Actor IDs repeat between games; a configured profile is a separate source.
export const responseSubjectKey = subject => JSON.stringify([subject.subject_id, subject.game_id || null]);
export const sameResponseScope = (left, right) => ['game_id', 'branch_id', 'expected_scene_id'].every(key => (left?.[key] ?? null) === (right?.[key] ?? null));

export function responseHistory(history, subject) {
  const sessions = (history?.sessions || []).filter(session => responseSubjectKey(session.subject) === responseSubjectKey(subject));
  const ids = new Set(sessions.map(session => session.sidebar_session_id));
  return { ...history, sessions,
    groups: (history?.groups || []).filter(group => ids.has(group.sidebar_session_id)),
    notes: (history?.notes || []).filter(note => ids.has(note.sidebar_session_id)),
    threads: (history?.threads || []).filter(thread => ids.has(thread.sidebar_session_id)) };
}

export function reportMatchesSubject(note, subject) {
  return note?.source_kind === 'human_report' && Boolean(note.subject?.subject_id)
    && responseSubjectKey(note.subject) === responseSubjectKey(subject);
}

export function reportCanImport(note, subject, target) {
  return Boolean(target && subject.can_report !== false && reportMatchesSubject(note, subject)
    && (!note.target || sameResponseScope(note.target, target))
    && (!note.subject.game_id || note.subject.game_id === target.game_id));
}

export class HumanReportTransfer {
  constructor(host, { note, target, assertCurrent = () => {} }, newId = requestId) {
    if (note?.source_kind !== 'human_report' || !note.subject?.subject_id) throw new Error('这份记录没有可核对的人工原话来源。');
    this.host = host; this.note = JSON.parse(JSON.stringify(note)); this.target = { ...target };
    this.assertCurrent = assertCurrent; this.newId = newId; this.pending = null; this.inFlight = null;
  }
  send({ sentence, into }) {
    if (this.inFlight) return this.inFlight;
    if (!reportCanImport(this.note, this.note.subject, this.target)) return Promise.reject(new Error('原话属于另一局、分支或场景，请保留其来源。'));
    if (!['record', 'constraint'].includes(into) || (into === 'constraint' && !sentence.trim())) return Promise.reject(new Error('先写下带入文字。'));
    const fields = { subject_id: this.note.subject.subject_id, sidebar_session_id: this.note.sidebar_session_id,
      note_id: this.note.id, into, sentence: sentence.trim(), ...this.target };
    const signature = JSON.stringify(fields);
    if (!this.pending || this.pending.signature !== signature) this.pending = { signature, payload: { ...fields, import_request_id: this.newId() } };
    this.inFlight = (async () => {
      this.assertCurrent();
      const result = checked(await this.host.sidebar.import(this.pending.payload));
      // A durable receipt remains visible even if the UI scope changed during delivery.
      this.pending = null; return result;
    })().finally(() => { this.inFlight = null; });
    return this.inFlight;
  }
}
