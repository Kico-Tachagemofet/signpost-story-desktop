import React, { useEffect, useMemo, useRef, useState } from 'react';
import { isSourceOrdered, outlineScenes } from './model.js';

const COMPACT_MEDIA = '(max-width: 1180px), (pointer: coarse), (hover: none), (max-width: 1440px) and (max-height: 560px)';

const dateLabel = value => {
  if (!value) return '';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return '';
  return `${String(date.getMonth() + 1).padStart(2, '0')}-${String(date.getDate()).padStart(2, '0')}`;
};

export function TocRail({ state, controller, onCollapse, containerRef, tabIndex, modal = false }) {
  const [query, setQuery] = useState('');
  const [confirmSort, setConfirmSort] = useState(false);
  const activeRef = useRef(null);
  const items = useMemo(() => outlineScenes(state.outline), [state.outline]);
  const outOfOrder = useMemo(() => !isSourceOrdered(state.outline), [state.outline]);
  const numbers = useMemo(() => new Map(items.map((item, index) => [item.message_id || item.index, index + 1])), [items]);
  const filtered = useMemo(() => {
    const needle = query.trim().toLowerCase();
    if (!needle) return items;
    return items.filter(item => `${item.title} ${item.name || ''} ${item.send_date || ''}`.toLowerCase().includes(needle));
  }, [items, query]);
  const current = Number.isInteger(state.currentIndex) ? state.currentIndex : (state.offset || 0);
  const currentScene = [...items].reverse().find(item => item.index <= current) || items[0];
  useEffect(() => {
    activeRef.current?.scrollIntoView({ block: 'nearest' });
  }, [currentScene?.index, items.length]);
  return <nav className="st-toc" id="st-toc" ref={containerRef} tabIndex={tabIndex}
    role={modal ? 'dialog' : undefined} aria-modal={modal ? 'true' : undefined} aria-label="章节目录">
    <header className="st-toc-head">
      <div className="st-toc-title">
        <strong>目录</strong>
        <small>{items.length} 个场景</small>
        {onCollapse && <button type="button" className="text-button st-toc-collapse" onClick={onCollapse}>收起</button>}
      </div>
      <label className="st-toc-search">
        <input aria-label="搜章节" value={query} onChange={event => setQuery(event.target.value)} placeholder="搜章节…" />
      </label>
      {outOfOrder && <div className="st-toc-sort">
        {!confirmSort
          ? <button type="button" className="text-button" disabled={state.pending} onClick={() => setConfirmSort(true)}>按原始行号整理</button>
          : <div className="st-toc-confirm" role="alertdialog" aria-label="确认按原始行号整理">
            <p>会按源文件行号重排，正文不删；当前阅读位置会跟到同一条消息。</p>
            <div className="st-actions">
              <button type="button" className="button small primary" disabled={state.pending}
                onClick={() => { setConfirmSort(false); void controller.sortMessages(); }}>确认整理</button>
              <button type="button" className="text-button" onClick={() => setConfirmSort(false)}>取消</button>
            </div>
          </div>}
      </div>}
    </header>
    <div className="st-toc-list">
      {state.outlineLoading && <p className="st-note" role="status">正在读目录…</p>}
      {state.outlineError && <p className="st-note">目录暂时没读出来：{state.outlineError}</p>}
      {!state.outlineLoading && !state.outlineError && !items.length && <p className="st-note">还没有场景。写入第一条后，这里会出现章节。</p>}
      {!state.outlineLoading && !state.outlineError && items.length > 0 && !filtered.length && <p className="st-note">没有匹配的场景。</p>}
      {filtered.map(item => {
        const active = item.index === currentScene?.index;
        const beatMark = Number.isInteger(item.index) ? `#${String(item.index + 1).padStart(3, '0')}` : '';
        return <button type="button" key={item.message_id || item.index}
          ref={active ? activeRef : null}
          className={`st-toc-item${active ? ' is-current' : ''}`}
          aria-current={active ? 'true' : undefined}
          title={item.title} data-index={item.index} data-message-id={item.message_id} data-beat-mark={beatMark}
          onClick={() => {
            controller.jumpTo(item.index);
            if (typeof window !== 'undefined' && window.matchMedia?.(COMPACT_MEDIA)?.matches) {
              onCollapse?.();
            }
          }}>
          <span className="st-toc-number">{String(numbers.get(item.message_id || item.index) || 0).padStart(2, '0')}</span>
          <span className="st-toc-text">
            <span className="st-toc-name">{item.title}</span>
            <small>{[dateLabel(item.send_date), item.name, item.hidden ? '隐藏' : ''].filter(Boolean).join(' · ')}</small>
          </span>
        </button>;
      })}
    </div>
  </nav>;
}
