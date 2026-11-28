import React, { useEffect, useState, useSyncExternalStore } from 'react';
import { spreadSelection } from './spread-controller.js';
import './spreads.css';

const choiceKey = value => value ? `${value.id}/${value.version}/${value.hash}` : '';
const editable = value => ({ name: value?.name || '', positions: value ? value.positions.map(p => ({ label: p.label, tags: p.tags.join('，') })) : [{ label: '牌位一', tags: '' }] });

export function SpreadPicker({ controller, contextKey, disabled = false, onSelect }) {
  const state = useSyncExternalStore(controller.subscribe, controller.getSnapshot);
  const [editing, setEditing] = useState(false), [base, setBase] = useState(null), [draft, setDraft] = useState(() => editable());
  const [previewOpen, setPreviewOpen] = useState(false), [manageOpen, setManageOpen] = useState(false);
  useEffect(() => { controller.setContext(contextKey); }, [controller, contextKey]);
  useEffect(() => () => controller.dispose(), [controller]);
  useEffect(() => { onSelect?.(state.selected); }, [state.selected, onSelect]);
  useEffect(() => { if (state.attempt?.state === 'complete') setEditing(false); }, [state.attempt?.request_id, state.attempt?.state]);
  const waiting = ['submitting', 'unknown', 'pending'].includes(state.attempt?.state);
  const selected = state.selected;
  const rows = [...state.spreads];
  if (selected && !rows.some(row => choiceKey(row) === choiceKey(selected))) rows.push(selected);
  const begin = (source, isCopy = false) => {
    setBase(source && !isCopy ? source : null); setDraft(editable(source)); setPreviewOpen(false); setManageOpen(false); setEditing(true);
  };
  const updatePosition = (n, key, value) => setDraft(current => ({ ...current,
    positions: current.positions.map((p, i) => i === n ? { ...p, [key]: value } : p) }));
  const save = event => {
    event.preventDefault();
    const fields = { name: draft.name.trim(), positions: draft.positions.map(p => ({ label: p.label.trim(),
      tags: p.tags.split(/[,，]/).map(x => x.trim()).filter(Boolean) })) };
    if (base) Object.assign(fields, { spread_id: base.id, expected_version: base.version, expected_hash: base.hash });
    void controller.save(fields);
  };
  return <section className="spreads" aria-label="塔罗牌阵">
    <div className="spread-bar">
      <select className="spread-bar-select" aria-label="选择塔罗牌阵" disabled={disabled || state.loading || state.attempt?.state === 'submitting'} value={choiceKey(selected)}
        onChange={e => { const choice = rows.find(row => choiceKey(row) === e.target.value); if (choice) void controller.select(spreadSelection(choice)); }}>
        <option value="" disabled>选择塔罗牌阵…</option>
        {rows.map(row => <option key={choiceKey(row)} value={choiceKey(row)}>{row.name}（{row.positions.length}位{row.version > 1 ? ` · v${row.version}` : ''}）</option>)}
      </select>
      {selected && <button type="button" className="spread-chip-btn" aria-expanded={previewOpen} onClick={() => setPreviewOpen(v => !v)}>查看牌位 ({selected.positions.length})</button>}
      <button type="button" className="spread-chip-btn" disabled={disabled || waiting} onClick={() => begin(null)}>新建牌阵</button>
      <button type="button" className="spread-chip-btn" aria-expanded={manageOpen} onClick={() => setManageOpen(v => !v)}>管理牌阵 ▾</button>
    </div>
    {selected && previewOpen && <ol className="spread-positions">{selected.positions.map((p, n) => <li key={n}><span>{p.label}</span>{p.tags.length > 0 && <small>{p.tags.join(' · ')}</small>}</li>)}</ol>}
    {manageOpen && <div className="spread-manage-bar">
      {selected && <button type="button" disabled={disabled || waiting} onClick={() => begin(selected, selected.id === 'lite_six')}>{selected.id === 'lite_six' ? '复制为新牌阵' : '编辑当前牌阵'}</button>}
      <button type="button" onClick={() => void controller.refresh()} disabled={disabled || state.loading}>刷新牌阵列表</button>
    </div>}
    {state.loading && <p className="spread-status-note" role="status">正在读取牌阵…</p>}
    {state.error && <p className="spread-error" role="alert">{state.error}</p>}
    {state.attempt && (state.attempt.state === 'complete'
      ? <p className="spread-saved-toast" role="status">牌阵已保存</p>
      : <section className="spread-save" role="status">
        <strong>{state.attempt.state === 'not_started' ? '牌阵尚未保存' : state.attempt.state === 'not_recorded' ? '尚未查到这次保存' : '牌阵保存待确认'}</strong>
        <div className="spread-actions">
          <button type="button" disabled={state.checking || state.attempt.state === 'submitting'} onClick={() => void controller.checkResult()}>查询保存状态</button>
          {state.attempt.state === 'pending' && state.attempt.material_sha256 && <button type="button" disabled={state.recovering} onClick={() => void controller.recover()}>恢复本地牌阵</button>}
        </div>
      </section>)}
    {editing && <form className="spread-editor" onSubmit={save}>
      <label>牌阵名称<input aria-label="牌阵名称" value={draft.name} maxLength={120} required disabled={disabled || waiting} onChange={e => setDraft({ ...draft, name: e.target.value })} /></label>
      {draft.positions.map((p, n) => <fieldset key={n} disabled={disabled || waiting}><legend>牌位 {n + 1}</legend>
        <label>牌位名称<input aria-label={`牌位${n + 1}名称`} maxLength={200} required value={p.label} onChange={e => updatePosition(n, 'label', e.target.value)} /></label>
        <label>标签（逗号分隔，可选）<input aria-label={`牌位${n + 1}标签`} value={p.tags} maxLength={732} onChange={e => updatePosition(n, 'tags', e.target.value)} /></label>
        <div className="spread-actions"><button type="button" disabled={n === 0} onClick={() => setDraft(current => { const positions = [...current.positions]; [positions[n - 1], positions[n]] = [positions[n], positions[n - 1]]; return { ...current, positions }; })}>上移</button>
          <button type="button" disabled={draft.positions.length === 1} onClick={() => setDraft(current => ({ ...current, positions: current.positions.filter((_, i) => i !== n) }))}>删除牌位</button></div>
      </fieldset>)}
      <div className="spread-actions"><button type="button" disabled={disabled || waiting || draft.positions.length >= 32} onClick={() => setDraft(current => ({ ...current, positions: [...current.positions, { label: `牌位${current.positions.length + 1}`, tags: '' }] }))}>添加牌位</button>
        <button type="submit" disabled={disabled || waiting || !draft.name.trim() || draft.positions.some(p => !p.label.trim())}>保存牌阵</button>
        <button type="button" disabled={state.attempt?.state === 'submitting'} onClick={() => setEditing(false)}>取消</button></div>
    </form>}
  </section>;
}
