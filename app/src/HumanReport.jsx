import React, { useRef, useState } from 'react';
import { requestId } from './client.js';
import { checked, gameTarget, sidebarError } from './sidebar.js';
import { responseSubjectKey, sameResponseScope } from './companion-responses.js';

export function HumanReport({ subject, drafts, host, client, ready, canImport, decision, onSaved, onBring, onBusy, notify }) {
  const key = responseSubjectKey(subject);
  const initial = drafts.current.get(key) || { text: '', anchor: false, pending: null };
  const [draft, setDraft] = useState(initial);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const running = useRef(false);
  const update = value => { drafts.current.set(key, value); setDraft(value); };
  const target = gameTarget(client.getSnapshot());
  const canRecord = ready && subject.can_report !== false && (!subject.game_id || subject.game_id === target?.game_id);
  const matchingDecision = decision && subject.actor_id && subject.actor_id === decision.actor_id && sameResponseScope(decision, target);
  const save = async bring => {
    if (running.current || !canRecord || !draft.text.trim() || (bring && !canImport)) return;
    running.current = true; setBusy(true); onBusy(true); setError('');
    try {
      let payload = draft.pending;
      if (!payload) {
        if (draft.anchor && (!matchingDecision || draft.anchor !== decision.decision_id)) throw new Error('当前场景的待回应事项已变化，请重新确认后再保存。');
        const fixedTarget = gameTarget(client.getSnapshot());
        const opened = checked(await host.sidebar.openSession({ subject, origin: { kind: 'human_report' },
          ...(subject.actor_id ? { actor_id: subject.actor_id } : {}), ...(fixedTarget || {}) }));
        payload = { subject_id: subject.subject_id, sidebar_session_id: opened.sidebar_session_id,
          source_kind: 'human_report', text: draft.text.trim(), request_id: requestId(),
          ...(subject.actor_id ? { actor_id: subject.actor_id } : {}), ...(fixedTarget || {}),
          ...(draft.anchor ? { anchored_field: draft.anchor } : {}) };
        update({ ...draft, pending: payload });
      }
      const note = checked(await host.sidebar.note(payload));
      update({ text: '', anchor: false, pending: null });
      onSaved(note); notify('已记下他的原话');
      if (bring) onBring(note);
    } catch (failure) { setError(sidebarError(failure)); }
    finally { running.current = false; setBusy(false); onBusy(false); }
  };
  return <section className="spirit-human-report" aria-label="记下他的原话（手动转述）">
    <h3 className="spirit-step-subtitle">记下他的原话（手动转述）</h3>
    <p className="field-note">你在场外收到的回应或想亲手记下的一句话（对象：{subject.display_name || subject.subject_id}），可留档也可直接带入本场故事。</p>
    <label><span className="sr-only">他的原话</span><textarea aria-label="转述同伴原话" value={draft.text} disabled={busy}
      placeholder="写下他刚才对你说的话或回应……" onChange={event => update({ ...draft, text: event.target.value, pending: null })} /></label>
    {matchingDecision && <label className="spirit-anchor-check"><input type="checkbox" checked={draft.anchor === decision.decision_id} disabled={busy}
      onChange={event => update({ ...draft, anchor: event.target.checked ? decision.decision_id : false, pending: null })} /><span>关联当前待定行动：{decision.summary || '当前回应项'}</span></label>}
    {draft.anchor && (!matchingDecision || draft.anchor !== decision.decision_id) && <p className="field-note">原先关联的待定行动已结束。<button type="button" className="text-button" disabled={busy} onClick={() => update({ ...draft, anchor: false, pending: null })}>解除关联并保留文字</button></p>}
    {!canRecord && <p className="field-note">{subject.game_id ? '请先打开该角色所在的故事手札后再记录或带入。' : '等待本地服务就绪…'}</p>}
    {error && <p className="field-error" role="alert">{error}</p>}
    <div className="side-actions">
      <button type="button" className="button" disabled={busy || !canRecord || !draft.text.trim()} onClick={() => save(false)}>{busy ? '正在保存…' : draft.pending ? '重试保存' : '仅存记录'}</button>
      <button type="button" className="button primary" disabled={busy || !canRecord || !canImport || !draft.text.trim()} onClick={() => save(true)}>带入故事…</button>
    </div>
  </section>;
}
