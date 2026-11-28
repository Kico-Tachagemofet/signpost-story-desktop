import React, { useEffect, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { AUDIENCES, BOOK_POSITIONS, WORLDBOOK_REASONS } from './labels.js';
import { display, sourceLabel } from './model.js';

const REASONS = WORLDBOOK_REASONS;
const positionLabel = value => BOOK_POSITIONS[Number(value)] || display(value);
const roleLabel = value => ({ system: '系统材料', user: '用户材料', assistant: '演员材料' })[value] || display(value);
const keysOf = value => (Array.isArray(value) ? value : value ? [value] : []).filter(Boolean);

function triggerLabel(row) {
  const trigger = row.trigger || {};
  const parts = [];
  if (trigger.constant) parts.push('常驻');
  if (keysOf(trigger.keys).length) parts.push('关键词');
  if (trigger.vectorized) parts.push('向量（未实现）');
  const rec = [];
  if (row.semantics?.preventRecursion) rec.push('防递归');
  if (row.semantics?.excludeRecursion) rec.push('不被递归');
  const base = parts.length ? parts.join(' + ') : '未设置触发';
  return rec.length ? `${base}（${rec.join(' / ')}）` : base;
}

function reasonLabel(row) {
  let label = REASONS[row.reason] || display(row.reason);
  if (row.trigger?.vectorized && !row.trigger?.constant && !keysOf(row.trigger?.keys).length) {
    label += '；向量触发本应用未实现';
  }
  return label;
}

export function WorldbookDebug({ state, controller, onClose }) {
  const [query, setQuery] = useState('');
  const [filter, setFilter] = useState('all');
  const search = useRef(null), closeRef = useRef(onClose);
  closeRef.current = onClose;
  const data = state.worldbookDebug;
  const rows = data?.worldbook || [];

  useEffect(() => { void controller.loadWorldbookDebug(); }, [controller]);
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
    return rows.filter(row => {
      const trigger = row.trigger || {};
      if (filter === 'sent' && !row.executed) return false;
      if (filter === 'unsent' && row.executed) return false;
      if (filter === 'constant' && !trigger.constant) return false;
      if (filter === 'keyword' && !keysOf(trigger.keys).length) return false;
      if (filter === 'vector' && !trigger.vectorized) return false;
      if (!needle) return true;
      return `${row.name || ''} ${row.record_id || ''} ${keysOf(trigger.keys).join(' ')} ${keysOf(trigger.secondary).join(' ')}`
        .toLowerCase().includes(needle);
    });
  }, [rows, query, filter]);

  const sent = rows.filter(row => row.executed).length;
  const vectorOnly = rows.filter(row => row.trigger?.vectorized && !row.trigger?.constant && !keysOf(row.trigger?.keys).length).length;
  if (typeof document === 'undefined') return null;
  return createPortal(<div className="st-wb-overlay" onMouseDown={event => { if (event.target === event.currentTarget) onClose(); }}>
    <section className="st-wb st-wbd" role="dialog" aria-modal="true" aria-label="世界书调试">
      <header className="st-wb-head">
        <div><h2>世界书调试</h2><p>当前已采用的世界书 · 只读预览；这里不会改动任何东西。</p></div>
        <button type="button" className="text-button" onClick={onClose}>关闭</button>
      </header>
      <div className="st-wbd-note">
        <p><strong>常驻</strong>：每次请求都发。<strong>关键词</strong>：扫描最近几条历史，主关键词命中（再按次关键词规则）才发。<strong>向量</strong>：本应用没有实现；只有向量、没有关键词或常驻的条目<strong>不会发</strong>。</p>
      </div>
      <div className="st-wb-tools">
        <label className="st-wb-search"><input ref={search} aria-label="搜索世界书条目" value={query} onChange={event => setQuery(event.target.value)} placeholder="搜索条目名或关键词…" /></label>
        <div className="st-wb-filters" role="group" aria-label="筛选世界书条目">
          {[['all', '全部'], ['sent', '会发'], ['unsent', '不会发'], ['constant', '常驻'], ['keyword', '关键词'], ['vector', '向量']].map(([id, label]) =>
            <button type="button" key={id} aria-pressed={filter === id} onClick={() => setFilter(id)}>{label}</button>)}
        </div>
        <span className="st-wb-count">可见 {visible.length} / 共 {rows.length} · 会发 {sent}{vectorOnly ? ` · 只有向量 ${vectorOnly}` : ''}</span>
      </div>
      <div className="st-wb-table-wrap">
        <table className="st-wb-table st-wbd-table">
          <thead><tr><th className="st-wb-title">条目</th><th>触发</th><th>关键词</th><th>这次</th><th>原因</th><th>位置 / 深度 / 岗位 / 顺序</th><th>字数</th></tr></thead>
          <tbody>{visible.map((row, index) => {
            const trigger = row.trigger || {};
            const effective = row.effective_values || {};
            const primary = keysOf(trigger.keys), secondary = keysOf(trigger.secondary);
            return <tr key={row.record_id || index} className={row.executed ? undefined : 'is-private'}>
              <td className="st-wb-title"><strong>{row.name || '未命名条目'}</strong>
                <small>{AUDIENCES[row.audience] || (row.audience === 'author' ? '只给导演' : '公开设定')}{row.source_id ? ` · ${sourceLabel(state.catalog, row.source_id, '世界书')}` : ''}</small></td>
              <td>{triggerLabel(row)}</td>
              <td className="st-wbd-keys">{primary.length ? primary.join('、') : '—'}
                {secondary.length > 0 && <small>次：{secondary.join('、')}（{trigger.selectiveLogic === 0 ? '任一' : trigger.selectiveLogic === 1 ? '非全部' : trigger.selectiveLogic === 2 ? '全不' : trigger.selectiveLogic === 3 ? '全部' : '规则未支持'}）</small>}
              </td>
              <td>{row.executed ? <strong>会发</strong> : <span className="st-wb-muted">不会发</span>}</td>
              <td>{reasonLabel(row)}
                {row.issues?.length > 0 && <details><summary>{row.issues.length} 条说明</summary><ul>{row.issues.map((item, at) => <li key={at}>{item.detail || item.code}</li>)}</ul></details>}
              </td>
              <td>{positionLabel(effective.position)} · {display(effective.depth)} · {roleLabel(effective.role)} · {display(effective.order)}</td>
              <td>{row.character_count || 0}</td>
            </tr>;
          })}</tbody>
        </table>
        {state.worldbookDebugLoading && !rows.length && <p className="st-note st-wb-empty" role="status">正在计算这次的世界书状态…</p>}
        {state.worldbookDebugError && <p className="st-note st-wb-empty st-warning" role="alert">{state.worldbookDebugError}</p>}
        {!state.worldbookDebugLoading && !state.worldbookDebugError && !rows.length && <p className="st-note st-wb-empty">当前分支没有已采用的世界书，或者世界书里没有条目。</p>}
        {!state.worldbookDebugLoading && rows.length > 0 && !visible.length && <p className="st-note st-wb-empty">没有匹配的条目。</p>}
      </div>
      <footer className="st-wb-foot">
        <span className="st-wb-count">共 {data?.message_count ?? 0} 条消息 · {data?.character_count ?? 0} 字（这次组装）</span>
        <div className="st-actions">
          <button type="button" className="button" onClick={() => controller.loadWorldbookDebug()}>{state.worldbookDebugLoading ? '正在刷新…' : '刷新'}</button>
          <button type="button" className="button primary" onClick={onClose}>关闭</button>
        </div>
      </footer>
    </section>
  </div>, document.body);
}
