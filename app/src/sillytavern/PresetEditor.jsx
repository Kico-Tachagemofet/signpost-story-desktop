import React, { useEffect, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';

const roleLabel = value => ({ system: '系统材料', user: '用户材料', assistant: '演员材料' })[value] || value || '未指定';

const entryOf = (record, selected) => ({
  identifier: record.identifier || record.record_id,
  name: record.name || record.comment || record.identifier || record.record_id,
  content: record.text ?? record.content ?? '',
  role: record.role || 'system',
  marker: record.marker === true,
  is_divider: record.is_divider === true,
  section_id: record.section_id || 'core',
  section_title: record.section_title || '基础与系统槽位',
  section_exclusive: record.section_exclusive === true,
  position: record.position === 1 || record.position === 'absolute' ? 1 : 0,
  depth: Number.isInteger(record.depth) ? record.depth : 4,
  order: Number.isFinite(record.order) ? record.order : 100,
  enabled: record.is_divider === true
    ? false
    : (selected ? selected.has(record.identifier || record.record_id) : record.enabled !== false),
});

const blankEntry = () => ({
  identifier: `custom-${crypto.randomUUID()}`,
  name: '新条目',
  content: '',
  role: 'system',
  marker: false,
  is_divider: false,
  section_id: 'core',
  section_title: '基础与系统槽位',
  section_exclusive: false,
  position: 0,
  depth: 4,
  order: 100,
  enabled: true,
  isNew: true,
});

export function PresetEditor({ records = [], selected = [], source, onClose, onSave, onSaveAndApply, onApplySelection }) {
  const [entries, setEntries] = useState(() => {
    const chosen = new Set(selected || []);
    return records.map(record => entryOf(record, chosen));
  });
  const [query, setQuery] = useState('');
  const [expandedIds, setExpandedIds] = useState(() => new Set());
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const closeRef = useRef(onClose), searchRef = useRef(null);
  closeRef.current = onClose;
  const visible = useMemo(() => {
    const needle = query.trim().toLowerCase();
    return entries.map((entry, index) => ({ entry, index })).filter(({ entry }) =>
      !needle || `${entry.name} ${entry.identifier} ${entry.section_title || ''} ${entry.content}`.toLowerCase().includes(needle));
  }, [entries, query]);

  useEffect(() => {
    const onKey = event => { if (event.key === 'Escape' && !saving) closeRef.current?.(); };
    window.addEventListener('keydown', onKey);
    const previous = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    const timer = setTimeout(() => searchRef.current?.focus(), 40);
    return () => { window.removeEventListener('keydown', onKey); document.body.style.overflow = previous; clearTimeout(timer); };
  }, [saving]);

  const update = (index, key, value) => setEntries(current => {
    const target = current[index];
    if (key === 'enabled' && value === true && target?.section_exclusive && target.section_id) {
      return current.map((entry, at) => {
        if (at === index) return { ...entry, enabled: true };
        if (!entry.is_divider && entry.section_id === target.section_id) return { ...entry, enabled: false };
        return entry;
      });
    }
    return current.map((entry, at) => (at === index ? { ...entry, [key]: value } : entry));
  });
  const move = (index, delta) => setEntries(current => {
    const next = index + delta;
    if (next < 0 || next >= current.length) return current;
    const copy = [...current];
    [copy[index], copy[next]] = [copy[next], copy[index]];
    return copy;
  });
  const toggleExpand = id => setExpandedIds(prev => {
    const next = new Set(prev);
    if (next.has(id)) next.delete(id);
    else next.add(id);
    return next;
  });
  const add = () => {
    const nextEntry = blankEntry();
    setQuery('');
    setEntries(current => [...current, nextEntry]);
    setExpandedIds(prev => new Set(prev).add(nextEntry.identifier));
  };
  const remove = index => setEntries(current => (current[index]?.marker || current[index]?.is_divider) ? current : current.filter((_, at) => at !== index));
  const buildPayload = () => entries.map(entry => entry.marker ? { ...entry, content: undefined } : entry);
  const save = async (applyNow = false) => {
    if (saving) return;
    setSaving(true); setError('');
    try {
      const payload = buildPayload();
      const handler = applyNow && onSaveAndApply ? onSaveAndApply : onSave;
      const result = await handler(payload);
      if (result) closeRef.current?.(); else setError('这次没有保存成功；上方会显示原因，编辑内容还在这里。');
    } catch (failure) { setError(failure?.message || '保存失败。'); }
    finally { setSaving(false); }
  };

  const selectableCount = entries.filter(entry => !entry.is_divider).length;
  const enabledCount = entries.filter(entry => !entry.is_divider && entry.enabled).length;

  if (typeof document === 'undefined') return null;
  return createPortal(<div className="st-wb-overlay" onMouseDown={event => { if (event.target === event.currentTarget && !saving) closeRef.current?.(); }}>
    <section className="st-wb st-pe" role="dialog" aria-modal="true" aria-label="预设条目勾选与编辑">
      <header className="st-wb-head">
        <div><h2>预设条目（勾选 / 编辑）</h2>
          <p>{source?.filename || '预设'} · 当前 v{source?.version ?? '?'} · 默认单行折叠，点击条目可展开修改正文与位置</p></div>
        <button type="button" className="text-button st-wb-close" disabled={saving} onClick={closeRef.current}>关闭</button>
      </header>
      <div className="st-wb-tools">
        <label className="st-wb-search"><input ref={searchRef} aria-label="搜索预设条目" value={query}
          onChange={event => setQuery(event.target.value)} placeholder="搜索分组、条目名或正文…" /></label>
        <button type="button" className="button small" disabled={saving} onClick={add}>新增条目</button>
        <span className="st-wb-count">共 {selectableCount} 条 · 已启用 {enabledCount} 条</span>
      </div>
      <div className="st-wb-table-wrap st-pe-scroll">
        {visible.map(({ entry, index }) => {
          if (entry.is_divider) {
            return <div className="st-pe-divider" key={entry.identifier || index}>
              <span className="st-pe-index">{index + 1}</span>
              <span className="st-pe-move">
                <button type="button" className="text-button" disabled={saving || index === 0} onClick={() => move(index, -1)} aria-label="上移">↑</button>
                <button type="button" className="text-button" disabled={saving || index === entries.length - 1} onClick={() => move(index, 1)} aria-label="下移">↓</button>
              </span>
              <strong>分组：{entry.section_title || entry.name}</strong>
              {entry.section_exclusive && <small>互斥单选</small>}
            </div>;
          }
          const expanded = expandedIds.has(entry.identifier);
          return <article className={`st-pe-entry${entry.marker ? ' is-marker' : ''}${expanded ? ' is-expanded' : ''}`} key={entry.identifier}>
            <div className="st-pe-compact-row">
              <span className="st-pe-index">{index + 1}</span>
              <span className="st-pe-move">
                <button type="button" className="text-button" disabled={saving || index === 0} onClick={() => move(index, -1)} aria-label="上移">↑</button>
                <button type="button" className="text-button" disabled={saving || index === entries.length - 1} onClick={() => move(index, 1)} aria-label="下移">↓</button>
              </span>
              <label className="st-pe-check"><input type="checkbox" checked={entry.enabled} disabled={saving}
                onChange={event => update(index, 'enabled', event.target.checked)} /> 启用</label>
              <button type="button" className="st-pe-title-btn" aria-expanded={expanded} onClick={() => toggleExpand(entry.identifier)}>
                <strong>{entry.name}</strong>
                <small>{entry.section_title ? `${entry.section_title} · ` : ''}{roleLabel(entry.role)} · 顺序 {entry.order}{entry.marker ? ' · 系统标记' : ''}</small>
              </button>
              <button type="button" className="text-button st-pe-expand-btn" aria-expanded={expanded} onClick={() => toggleExpand(entry.identifier)}>
                {expanded ? '收起' : '展开正文'}
              </button>
            </div>
            {expanded && <div className="st-pe-detail">
              <div className="st-pe-line">
                <label className="st-pe-name">名称<input value={entry.name} disabled={saving || entry.marker}
                  onChange={event => update(index, 'name', event.target.value)} /></label>
                <label className="st-pe-role">角色<select value={entry.role} disabled={saving || entry.marker}
                  onChange={event => update(index, 'role', event.target.value)}>
                  <option value="system">系统材料</option><option value="user">用户材料</option><option value="assistant">演员材料</option>
                </select></label>
                <label className="st-pe-pos">位置<select value={entry.position} disabled={saving || entry.marker}
                  onChange={event => update(index, 'position', Number(event.target.value))}>
                  <option value={0}>相对</option><option value={1}>绝对深度</option>
                </select></label>
                <label className="st-pe-num">深度<input type="number" min="0" step="1" value={entry.depth} disabled={saving || entry.marker}
                  onChange={event => update(index, 'depth', event.target.value === '' ? 0 : Number(event.target.value))} /></label>
                <label className="st-pe-num">顺序<input type="number" step="1" value={entry.order} disabled={saving || entry.marker}
                  onChange={event => update(index, 'order', event.target.value === '' ? 0 : Number(event.target.value))} /></label>
                <button type="button" className="text-button danger st-pe-delete" disabled={saving || entry.marker}
                  title={entry.marker ? '系统标记不能删除' : '删除这条'}
                  onClick={() => remove(index)}>删除</button>
              </div>
              {entry.marker ? <p className="st-pe-marker">系统标记 · {roleLabel(entry.role)} · 正文不可改、不可删除</p>
                : <label className="st-pe-content">正文<textarea rows="4" value={entry.content} disabled={saving}
                  onChange={event => update(index, 'content', event.target.value)} placeholder={entry.isNew ? '新条目的正文' : '条目正文'} /></label>}
            </div>}
          </article>;
        })}
        {!visible.length && <p className="st-note st-wb-empty">没有匹配的条目。</p>}
      </div>
      {error && <p className="st-error-text" role="alert">{error}</p>}
      <footer className="st-wb-foot">
        <div className="st-actions"><span className="st-wb-muted">点「保存新版并立即应用」会生成新版本并立刻同步到当前剧场。</span></div>
        <div className="st-actions">
          <button type="button" className="button" disabled={saving} onClick={closeRef.current}>取消</button>
          {onApplySelection && <button type="button" className="button" disabled={saving}
            onClick={() => onApplySelection(entries.filter(entry => !entry.is_divider && entry.enabled).map(entry => entry.identifier))}>只保存勾选</button>}
          <button type="button" className="button" disabled={saving} onClick={() => void save(false)}>{saving ? '正在保存…' : '另存新版本'}</button>
          <button type="button" className="button primary" disabled={saving} onClick={() => void save(true)}>{saving ? '正在保存并应用…' : '保存新版并立即应用'}</button>
        </div>
      </footer>
    </section>
  </div>, document.body);
}
