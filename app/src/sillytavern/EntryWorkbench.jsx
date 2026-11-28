import React, { useEffect, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { BOOK_POSITIONS } from './labels.js';
import { display, markedPrivate } from './model.js';

const sourceOf = record => record.source_settings || {};
const sourcePosition = record => sourceOf(record).position ?? record.position;
const sourceDepth = record => sourceOf(record).depth ?? record.depth;
const sourceRole = record => sourceOf(record).role ?? record.role;
const sourceOrder = record => sourceOf(record).order ?? record.order;
const sourcePreventRecursion = record => Boolean(sourceOf(record).preventRecursion ?? sourceOf(record).prevent_recursion ?? record.raw?.preventRecursion ?? record.raw?.prevent_recursion);
const sourceExcludeRecursion = record => Boolean(sourceOf(record).excludeRecursion ?? sourceOf(record).exclude_recursion ?? record.raw?.excludeRecursion ?? record.raw?.exclude_recursion);
const boolSelectValue = value => (value === true ? 'true' : value === false ? 'false' : '');
const nameOf = record => display(record.name || record.comment || record.identifier || record.record_id);
const keyOf = record => display(record.key || record.identifier || record.record_id);
const roleLabel = role => ({ system: '系统材料', user: '用户材料', assistant: '演员材料' })[role] || display(role);

function WorldbookRow({ record, selected, override, disabled, maxChars = 524288, onSelect, onChange }) {
  const value = override || {};
  const keyList = Array.isArray(record.key) ? record.key : record.key ? [record.key] : [];
  const triggerText = [record.source_settings?.constant ? '常驻' : null, keyList.length ? '关键词' : null,
    (record.source_settings?.vectorized || record.vectorized) ? '向量（未实现）' : null].filter(Boolean).join(' + ') || '未设置触发';
  const srcRecursionParts = [
    sourcePreventRecursion(record) ? '防递归' : null,
    sourceExcludeRecursion(record) ? '不被递归' : null,
  ].filter(Boolean);
  const update = (key, next) => {
    const values = { ...value };
    if (next === '' || next === null) {
      delete values[key];
    } else if (key === 'prevent_recursion' || key === 'exclude_recursion') {
      values[key] = next === 'true';
    } else {
      values[key] = key === 'role' ? next : Number(next);
      if (key === 'depth') values.position = 4;
    }
    onChange(Object.keys(values).length ? values : {}, true);
  };
  const changed = selected && Object.keys(value).length > 0;
  return <tr className={changed ? 'is-changed' : undefined}>
    <td><input type="checkbox" checked={selected} disabled={disabled} aria-label={`选择 ${nameOf(record)}`}
      onChange={() => onSelect(!selected)} /></td>
    <td className="st-wb-title"><strong>{nameOf(record)}</strong>
      <small>{keyOf(record)} · {record.character_count || 0} 字</small>
      <small>触发：{triggerText}{keyList.length ? `（${keyList.join('、')}）` : ''}</small>
      <small>原设置：位置 {display(sourcePosition(record))} · 深度 {display(sourceDepth(record))} · 岗位 {roleLabel(sourceRole(record))}{sourceOrder(record) != null ? ` · 顺序 ${sourceOrder(record)}` : ''}{srcRecursionParts.length ? ` · ${srcRecursionParts.join('/')}` : ''}</small>
      {disabled && <small className="st-warning">超过 {Number(maxChars).toLocaleString()} 字，不能采用</small>}</td>
    {selected ? <>
      <td><select aria-label={`${nameOf(record)} 插入位置`} value={value.position ?? ''} onChange={event => update('position', event.target.value)}>
        <option value="">跟原设置</option>{BOOK_POSITIONS.map((label, index) => <option key={index} value={index}>{label}</option>)}</select></td>
      <td><input aria-label={`${nameOf(record)} 消息深度`} type="number" min="0" step="1" placeholder={display(sourceDepth(record))} value={value.depth ?? ''} onChange={event => update('depth', event.target.value)} /></td>
      <td><select aria-label={`${nameOf(record)} 消息角色`} value={value.role ?? ''} onChange={event => update('role', event.target.value)}>
        <option value="">跟原设置</option><option value="system">系统材料</option><option value="user">用户材料</option><option value="assistant">演员材料</option></select></td>
      <td><input aria-label={`${nameOf(record)} 优先顺序`} type="number" step="1" placeholder={display(sourceOrder(record))} value={value.order ?? ''} onChange={event => update('order', event.target.value)} /></td>
      <td><select aria-label={`${nameOf(record)} 防递归`} title="开启后，本条被激活时不会再去递归触发其他条目" value={boolSelectValue(value.prevent_recursion)} onChange={event => update('prevent_recursion', event.target.value)}>
        <option value="">跟原设置</option><option value="true">是</option><option value="false">否</option></select></td>
      <td><select aria-label={`${nameOf(record)} 不被递归`} title="开启后，本条不会被其他条目递归触发（仅聊天记录触发）" value={boolSelectValue(value.exclude_recursion)} onChange={event => update('exclude_recursion', event.target.value)}>
        <option value="">跟原设置</option><option value="true">是</option><option value="false">否</option></select></td>
      <td>{changed && <button type="button" className="text-button" onClick={() => onChange({}, true)}>恢复</button>}</td>
    </> : <td colSpan="7" className="st-wb-muted">勾选后可以改这一条在这里的插入方式与递归设置</td>}
  </tr>;
}

export function EntryWorkbench({ mode = 'worldbook', title, subtitle, records = [], selected = [], overrides = {},
  blockedIds = [], maxRecordCharacters = 524288, itemId, onClose, onApply, onEdit }) {
  const idOf = itemId || (record => record.record_id);
  const [draftSelected, setDraftSelected] = useState(selected);
  const [draftOverrides, setDraftOverrides] = useState(overrides || {});
  const [query, setQuery] = useState('');
  const [filter, setFilter] = useState('all');
  const [bulk, setBulk] = useState({ position: '', depth: '', role: '', order: '', prevent_recursion: '', exclude_recursion: '' });
  const search = useRef(null), closeRef = useRef(onClose);
  closeRef.current = onClose;
  const selectedSet = useMemo(() => new Set(draftSelected), [draftSelected]);
  const blocked = useMemo(() => new Set(blockedIds), [blockedIds]);
  const isPreset = mode === 'preset';
  const privateIds = useMemo(() => new Set(records.filter(markedPrivate).map(idOf)), [records, idOf]);

  useEffect(() => {
    const onKey = event => { if (event.key === 'Escape') closeRef.current?.(); };
    window.addEventListener('keydown', onKey);
    const previous = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    const timer = setTimeout(() => search.current?.focus(), 40);
    return () => { window.removeEventListener('keydown', onKey); document.body.style.overflow = previous; clearTimeout(timer); };
  }, []);

  const visible = useMemo(() => {
    const needle = query.trim().toLowerCase();
    return records.filter(record => {
      const id = idOf(record);
      if (filter === 'selected' && !selectedSet.has(id)) return false;
      if (filter === 'changed' && !isPreset && !Object.keys(draftOverrides[id] || {}).length) return false;
      if (filter === 'private' && !privateIds.has(id)) return false;
      if (!needle) return true;
      return `${nameOf(record)} ${keyOf(record)} ${record.name || ''} ${record.comment || ''}`.toLowerCase().includes(needle);
    });
  }, [records, query, filter, selectedSet, draftOverrides, privateIds, isPreset, idOf]);

  const select = (id, next) => {
    if (blocked.has(id) && !selectedSet.has(id)) return;
    setDraftSelected(previous => next
      ? records.filter(record => idOf(record) === id || previous.includes(idOf(record))).map(idOf)
      : previous.filter(value => value !== id));
  };
  const selectVisible = next => {
    const ids = visible.map(idOf).filter(id => !blocked.has(id));
    setDraftSelected(previous => next
      ? records.filter(record => previous.includes(idOf(record)) || ids.includes(idOf(record))).map(idOf)
      : previous.filter(id => !ids.includes(id)));
  };
  const changeOverride = (id, value) => {
    setDraftOverrides(previous => {
      const next = { ...previous };
      if (!value || !Object.keys(value).length) delete next[id];
      else next[id] = value;
      return next;
    });
  };
  const applyBulk = () => {
    if (isPreset) return;
    const values = {};
    if (bulk.position !== '') values.position = Number(bulk.position);
    if (bulk.depth !== '') {
      values.depth = Number(bulk.depth);
      if (bulk.position === '') values.position = 4;
    }
    if (bulk.role !== '') values.role = bulk.role;
    if (bulk.order !== '') values.order = Number(bulk.order);
    if (bulk.prevent_recursion !== '') values.prevent_recursion = bulk.prevent_recursion === 'true';
    if (bulk.exclude_recursion !== '') values.exclude_recursion = bulk.exclude_recursion === 'true';
    if (!Object.keys(values).length) return;
    setDraftOverrides(previous => {
      const next = { ...previous };
      for (const id of draftSelected) next[id] = { ...(next[id] || {}), ...values };
      return next;
    });
  };
  const resetSelected = () => {
    setDraftOverrides(previous => {
      const next = { ...previous };
      for (const id of draftSelected) delete next[id];
      return next;
    });
  };
  const enableVisible = () => {
    const ids = visible.map(idOf);
    setDraftSelected(previous => records.filter(record => previous.includes(idOf(record)) || ids.includes(idOf(record))).map(idOf));
  };
  const disableVisible = () => {
    const ids = new Set(visible.map(idOf));
    setDraftSelected(previous => previous.filter(id => !ids.has(id)));
  };
  const save = () => {
    const clean = Object.fromEntries(Object.entries(draftOverrides)
      .filter(([id]) => selectedSet.has(id))
      .filter(([, value]) => value && Object.keys(value).length));
    const ids = records.map(idOf).filter(id => selectedSet.has(id));
    onApply({ selected: ids, overrides: clean });
  };
  const changedCount = Object.keys(draftOverrides).filter(id => selectedSet.has(id)).length;
  if (typeof document === 'undefined') return null;
  return createPortal(<div className="st-wb-overlay" onMouseDown={event => { if (event.target === event.currentTarget) onClose(); }}>
    <section className="st-wb" role="dialog" aria-modal="true" aria-label={title}>
      <header className="st-wb-head">
        <div><h2>{title}</h2><p>{subtitle}</p></div>
        <button type="button" className="text-button st-wb-close" onClick={onClose}>关闭</button>
      </header>
      <div className="st-wb-tools">
        <label className="st-wb-search"><input ref={search} aria-label="搜索条目" value={query} onChange={event => setQuery(event.target.value)} placeholder="搜索条目名或关键词…" /></label>
        <div className="st-wb-filters" role="group" aria-label="筛选条目">
          {[['all', '全部'], ['selected', isPreset ? '已启用' : '已选'], ...(isPreset ? [['private', '私人']] : [['changed', '已改']])].map(([id, label]) => <button type="button" key={id} aria-pressed={filter === id} onClick={() => setFilter(id)}>{label}</button>)}
        </div>
        <span className="st-wb-count">可见 {visible.length} / 共 {records.length}{isPreset ? ` · 已启用 ${draftSelected.length}` : ` · 已选 ${draftSelected.length} · 已改 ${changedCount}`}</span>
      </div>
      {!isPreset && <div className="st-wb-bulk">
        <span>批量改已选：</span>
        <select aria-label="批量插入位置" value={bulk.position} onChange={event => setBulk({ ...bulk, position: event.target.value })}>
          <option value="">位置不改</option>{BOOK_POSITIONS.map((label, index) => <option key={index} value={index}>{label}</option>)}</select>
        <input aria-label="批量消息深度" type="number" min="0" step="1" placeholder="深度不改" value={bulk.depth} onChange={event => setBulk({ ...bulk, depth: event.target.value })} />
        <select aria-label="批量消息角色" value={bulk.role} onChange={event => setBulk({ ...bulk, role: event.target.value })}>
          <option value="">岗位不改</option><option value="system">系统材料</option><option value="user">用户材料</option><option value="assistant">演员材料</option></select>
        <input aria-label="批量优先顺序" type="number" step="1" placeholder="顺序不改" value={bulk.order} onChange={event => setBulk({ ...bulk, order: event.target.value })} />
        <select aria-label="批量防递归" value={bulk.prevent_recursion} onChange={event => setBulk({ ...bulk, prevent_recursion: event.target.value })}>
          <option value="">防递归不改</option><option value="true">防递归：是</option><option value="false">防递归：否</option></select>
        <select aria-label="批量不被递归" value={bulk.exclude_recursion} onChange={event => setBulk({ ...bulk, exclude_recursion: event.target.value })}>
          <option value="">不被递归不改</option><option value="true">不被递归：是</option><option value="false">不被递归：否</option></select>
        <button type="button" className="button small" onClick={applyBulk}>应用到已选</button>
        <button type="button" className="text-button" onClick={resetSelected}>恢复已选的原设置</button>
      </div>}
      <div className="st-wb-table-wrap">
        <table className="st-wb-table">
          {isPreset ? <thead><tr><th>启用</th><th className="st-wb-title">条目</th><th>角色 / 标记</th><th>顺序</th><th>字数</th><th>备注</th></tr></thead>
            : <thead><tr><th>选</th><th className="st-wb-title">条目</th><th>插入位置</th><th>深度</th><th>岗位</th><th>顺序</th><th title="本条激活后不会去触发其他条目">防递归</th><th title="本条不会被其他条目递归触发">不被递归</th><th>操作</th></tr></thead>}
          <tbody>{visible.map(record => {
            const id = idOf(record);
            if (isPreset) {
              const isPrivate = markedPrivate(record) || privateIds.has(id);
              return <tr key={id} className={isPrivate ? 'is-private' : undefined}>
                <td><input type="checkbox" checked={selectedSet.has(id)}
                  aria-label={`启用 ${nameOf(record)}`}
                  onChange={() => select(id, !selectedSet.has(id))} /></td>
                <td className="st-wb-title"><strong>{nameOf(record)}</strong><small>{keyOf(record)}</small></td>
                <td>{roleLabel(record.role) || '未指定'} / <span className="st-wb-muted">{display(record.marker || record.position)}</span></td>
                <td>{display(record.order)}</td>
                <td>{record.character_count || 0}</td>
                <td>{isPrivate ? <span className="st-wb-muted">私人内容</span> : record.enabled === false ? <span className="st-wb-muted">原文件里关着</span> : '原文件里开着'}</td>
              </tr>;
            }
            return <WorldbookRow key={id} record={record} selected={selectedSet.has(id)}
              disabled={blocked.has(id) && !selectedSet.has(id)} maxChars={maxRecordCharacters}
              override={draftOverrides[id]} onSelect={next => select(id, next)} onChange={value => changeOverride(id, value)} />;
          })}</tbody>
        </table>
        {!visible.length && <p className="st-note st-wb-empty">没有匹配的条目。</p>}
      </div>
      <footer className="st-wb-foot">
        <div className="st-actions">
          <button type="button" className="text-button" onClick={() => selectVisible(true)}>{isPreset ? '启用可见' : '全选可见'}</button>
          {isPreset ? <button type="button" className="text-button" onClick={disableVisible}>停用可见</button>
            : <button type="button" className="text-button" onClick={() => selectVisible(false)}>全不选可见</button>}
          {isPreset && onEdit && <button type="button" className="button small" onClick={onEdit}>编辑正文/另存副本</button>}
        </div>
        <div className="st-actions">
          <button type="button" className="button" onClick={onClose}>取消</button>
          <button type="button" className="button primary" onClick={save}>{isPreset ? '保存这些启用项' : '保存这些调整'}</button>
        </div>
      </footer>
    </section>
  </div>, document.body);
}
