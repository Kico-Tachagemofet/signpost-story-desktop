import React, { useEffect, useRef, useState } from 'react';
import { DirectorAgentChat } from './DirectorAgentChat.jsx';
import { DirectorDiscussion } from './DirectorDiscussion.jsx';

const TASK_ALERT_STATUSES = new Set([
  'waiting', 'waiting_input', 'insufficient_context', 'awaiting_main_director',
  'failed', 'invalid_output', 'outcome_unknown', 'interrupted', 'save_pending',
]);

const chatBudget = Object.freeze({ reading: 112, standardChrome: 110, standardComposer: 160, compactComposer: 72 });
const preferenceKey = 'tidemark/director-work-window/1';
export function directorChatPresentation(height) {
  const compact = height < chatBudget.reading + chatBudget.standardChrome + chatBudget.standardComposer;
  return { compact, readingMin: chatBudget.reading, composerBudget: compact ? chatBudget.compactComposer : chatBudget.standardComposer };
}
export function directorChatBounds({ layoutHeight, visualTop = 0, visualHeight = layoutHeight, headerBottom = 76, blockers = [] }) {
  const viewportBottom = Math.min(layoutHeight, visualTop + visualHeight);
  const top = Math.max(visualTop + 12, headerBottom + 12);
  const edges = blockers.filter(rect => rect.bottom > top && rect.top < viewportBottom).map(rect => rect.top);
  const boundary = Math.min(viewportBottom - 12, ...edges);
  const height = Math.max(0, Math.min(640, boundary - top - 12));
  return { top, height, bottom: Math.max(0, layoutHeight - top - height) };
}
function readPreference() {
  try { return JSON.parse(globalThis.localStorage?.getItem(preferenceKey) || 'null') || {}; } catch { return {}; }
}
function writePreference(placement, geometry) {
  try { globalThis.localStorage?.setItem(preferenceKey, JSON.stringify({ placement, geometry })); } catch { /* Layout remains usable in memory. */ }
}
export function directorWindowGeometry(value = {}, bounds, width) {
  const availableWidth = Math.max(220, width - 24), availableHeight = Math.max(44, bounds.height);
  const panelWidth = Math.max(Math.min(320, availableWidth), Math.min(availableWidth, Number.isFinite(value.width) ? value.width : 420));
  const panelHeight = Math.max(Math.min(260, availableHeight), Math.min(availableHeight, Number.isFinite(value.height) ? value.height : 580));
  return {
    left: Math.max(12, Math.min(width - panelWidth - 12, Number.isFinite(value.left) ? value.left : width - panelWidth - 48)),
    top: Math.max(bounds.top, Math.min(bounds.top + availableHeight - panelHeight, Number.isFinite(value.top) ? value.top : bounds.top)),
    width: panelWidth, height: panelHeight,
  };
}

export function DirectorChatWindow({ state, client, openRequest = 0, requestedView = 'director', suspended = false, dockRef = null,
  dockVisible = false, onDockRequest, onFloatingChange, onExpandedChange, onOpenSettings, onOpenRecords, onLocate, onOpenBeatTrace,
  onOpenTraceWindow }) {
  const [mode, setMode] = useState('hidden'), [pane, setPane] = useState('director');
  const [placement, setPlacement] = useState(() => dockRef ? readPreference().placement === 'floating' ? 'floating' : 'docked' : 'floating');
  const [limits, setLimits] = useState({ top: 88, bottom: 120, height: 520 });
  const [geometry, setGeometry] = useState(() => readPreference().geometry || {});
  const [dockBounds, setDockBounds] = useState(null);
  const panel = useRef(null), launcher = useRef(null), opener = useRef(null), geometryRef = useRef(geometry);
  geometryRef.current = geometry;
  const floating = placement === 'floating';
  const expanded = mode === 'open' && !suspended && (floating || dockVisible || !dockRef);
  const activeGeometry = floating || !dockBounds ? directorWindowGeometry(geometry, limits, window.innerWidth) : dockBounds;
  const presentation = directorChatPresentation(activeGeometry.height), compact = presentation.compact;
  useEffect(() => {
    if (!openRequest) { setMode('hidden'); return; }
    opener.current = document.activeElement;
    setMode('open'); setPane('director');
  }, [openRequest]);
  useEffect(() => { onExpandedChange?.(expanded); return () => onExpandedChange?.(false); }, [expanded, onExpandedChange]);
  useEffect(() => { onFloatingChange?.(floating); }, [floating, onFloatingChange]);
  useEffect(() => {
    if (!expanded) return;
    const measure = () => {
      const blockers = ['.story-composer', '.ability-dock', '.party-hotbar', '.app-footer'].map(selector => document.querySelector(selector))
        .filter(element => element && element.getClientRects().length).map(element => element.getBoundingClientRect());
      const next = directorChatBounds({ layoutHeight: window.innerHeight,
        visualTop: window.visualViewport?.offsetTop || 0, visualHeight: window.visualViewport?.height || window.innerHeight,
        headerBottom: document.querySelector('.topbar')?.getBoundingClientRect().bottom || 76, blockers });
      setLimits(old => old.top === next.top && old.height === next.height ? old : next);
      setGeometry(old => directorWindowGeometry(old, next, window.innerWidth));
      const marker = dockRef?.current;
      if (marker?.getClientRects().length) {
        const rect = marker.getBoundingClientRect();
        const nextDock = { left: rect.left, top: rect.top, width: rect.width, height: rect.height };
        setDockBounds(old => old && Object.keys(nextDock).every(key => old[key] === nextDock[key]) ? old : nextDock);
      } else setDockBounds(null);
    };
    measure();
    const observer = typeof ResizeObserver === 'function' ? new ResizeObserver(measure) : null;
    ['.topbar', '.story-composer', '.ability-dock', '.party-hotbar', '.workspace'].forEach(selector => { const element = document.querySelector(selector); if (element) observer?.observe(element); });
    if (dockRef?.current) observer?.observe(dockRef.current);
    window.addEventListener('resize', measure);
    window.visualViewport?.addEventListener('resize', measure);
    window.visualViewport?.addEventListener('scroll', measure);
    const escape = event => {
      if (event.key === 'Escape' && !event.defaultPrevented && !event.isComposing && !document.querySelector('dialog[open]')) {
        event.preventDefault(); close();
      }
    };
    document.addEventListener('keydown', escape);
    return () => { observer?.disconnect(); window.removeEventListener('resize', measure); window.visualViewport?.removeEventListener('resize', measure); window.visualViewport?.removeEventListener('scroll', measure); document.removeEventListener('keydown', escape); };
  }, [expanded, floating, dockVisible, dockRef]);
  const returnFocus = () => { const target = opener.current?.isConnected ? opener.current : launcher.current; target?.focus?.({ preventScroll: true }); };
  const close = () => { setMode('hidden'); if (!floating) onDockRequest?.('operation'); returnFocus(); };
  const switchPane = value => { setPane(value); if (!floating) onDockRequest?.(value === 'tasks' ? 'director' : value); };
  const float = () => {
    const next = directorWindowGeometry(geometryRef.current, limits, window.innerWidth);
    setGeometry(next); setPlacement('floating'); onFloatingChange?.(true); writePreference('floating', next);
  };
  const dock = () => { setPlacement('docked'); onFloatingChange?.(false); onDockRequest?.(pane === 'tasks' ? 'director' : pane); writePreference('docked', geometryRef.current); };
  const v2Pending = state.director?.v2_pending;
  const hasTaskAlert = Boolean(
    state.director?.waiting
    || state.directorPending?.blocking
    || v2Pending?.blocking
    || (v2Pending && TASK_ALERT_STATUSES.has(v2Pending.status))
    || (state.director?.current_review && ['defer', 'escalate', 'failed', 'invalid_output'].includes(state.director.current_review.status)),
  );
  const reset = () => {
    const next = directorWindowGeometry({}, limits, window.innerWidth);
    setGeometry(next); writePreference(placement, next);
  };
  const pointerAdjust = (event, resize = false) => {
    if (!floating || event.button !== 0 || !resize && event.target.closest('button,a,input,select,textarea,summary')) return;
    event.preventDefault();
    const element = event.currentTarget, start = { x: event.clientX, y: event.clientY, ...activeGeometry };
    element.setPointerCapture?.(event.pointerId);
    const move = pointer => {
      const change = resize ? { ...start, width: start.width + pointer.clientX - start.x, height: start.height + pointer.clientY - start.y }
        : { ...start, left: start.left + pointer.clientX - start.x, top: start.top + pointer.clientY - start.y };
      const next = directorWindowGeometry(change, limits, window.innerWidth); geometryRef.current = next; setGeometry(next);
    };
    const stop = () => { element.removeEventListener('pointermove', move); element.removeEventListener('pointerup', stop); element.removeEventListener('pointercancel', stop); writePreference(placement, geometryRef.current); };
    element.addEventListener('pointermove', move); element.addEventListener('pointerup', stop, { once: true }); element.addEventListener('pointercancel', stop, { once: true });
  };
  return <div className="director-chat-host" hidden={suspended}>
    {!dockRef && <button type="button" ref={launcher} className="director-chat-launcher" aria-label="打开导演聊天" aria-expanded={expanded} disabled={state.sidebarImporting}
      onClick={() => setMode(value => value === 'open' ? 'hidden' : 'open')}>导演{state.director?.busy ? <span className="status-dot" /> : null}</button>}
    <aside className={['director-chat-window', floating ? 'is-floating' : 'is-docked', compact ? 'is-compact' : ''].join(' ')} aria-label="导演工作窗" hidden={!expanded || !floating && dockRef && !dockBounds}
      ref={panel} style={{ left: activeGeometry.left, top: activeGeometry.top, width: activeGeometry.width, height: activeGeometry.height, right: 'auto',
        '--director-chat-height': activeGeometry.height + 'px', '--chat-min-reading': presentation.readingMin + 'px', '--chat-composer-budget': presentation.composerBudget + 'px' }}>
      <header className="director-chat-heading" onPointerDown={event => pointerAdjust(event)}>
        <div><strong>和导演聊聊</strong><small>{floating ? '拖动标题栏移动' : '停靠工作栏'}{state.director?.busy ? ' · 导演处理中' : ''}</small></div>
        <div className="director-window-actions">
          <button type="button" className="text-button" onClick={floating && dockRef ? dock : float}>{floating && dockRef ? '停靠' : '浮动'}</button>
          <button type="button" className="text-button" onClick={reset}>复位</button>
          <button type="button" className="text-button" onClick={close} aria-label="收起导演工作窗">收起</button>
        </div>
      </header>
      <nav className="director-window-tabs" aria-label="工作窗内容">
        <button type="button" aria-pressed={pane === 'director'} onClick={() => switchPane('director')}>和导演聊聊</button>
        <button type="button" aria-pressed={pane === 'tasks'} onClick={() => switchPane('tasks')}>拍次工单{hasTaskAlert ? <span className="director-tab-alert-dot" aria-label="有待处理的导演任务" /> : null}</button>
        <button type="button" aria-haspopup="dialog" onClick={onOpenTraceWindow}>本拍来源</button>
      </nav>
      <div className="director-chat-body" hidden={pane !== 'director'}>
        <DirectorAgentChat state={state} client={client} onOpenSettings={onOpenSettings} visible={expanded && pane === 'director'} compact={compact} />
      </div>
      <div className="director-chat-body" hidden={pane !== 'tasks'}>
        <DirectorDiscussion state={state} client={client} onOpenSettings={onOpenSettings} onOpenRecords={onOpenRecords}
          onLocate={onLocate} onOpenBeatTrace={onOpenBeatTrace} visible={expanded && pane === 'tasks'} compact={compact} />
      </div>
      <footer className="director-chat-links"><button type="button" className="text-button" onClick={onOpenRecords}>底稿与记录</button><button type="button" className="text-button" onClick={onOpenSettings}>导演设置</button></footer>
      {floating && <button type="button" className="director-window-resize" aria-label="调整工作窗大小，左右改变宽度，上下改变高度" onPointerDown={event => pointerAdjust(event, true)} onKeyDown={event => {
        if (!['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown'].includes(event.key)) return;
        event.preventDefault();
        const next = directorWindowGeometry({ ...activeGeometry, width: activeGeometry.width + (event.key === 'ArrowRight' ? 20 : event.key === 'ArrowLeft' ? -20 : 0), height: activeGeometry.height + (event.key === 'ArrowDown' ? 20 : event.key === 'ArrowUp' ? -20 : 0) }, limits, window.innerWidth);
        setGeometry(next); writePreference(placement, next);
      }}><svg viewBox="0 0 16 16" aria-hidden="true"><path d="M4 13L13 4M9 13L13 9" fill="none" stroke="currentColor" strokeWidth="1.5" /></svg></button>}
    </aside>
  </div>;
}

