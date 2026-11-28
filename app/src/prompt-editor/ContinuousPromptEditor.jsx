import React, { useCallback, useEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react';
import { PromptEditorSession } from './editor-session.js';
import { estimateTokens } from './source-document.js';
import { SourceDocument } from './SourceDocument.jsx';
import './prompt-editor.css';

export function ContinuousPromptEditor({ adapter, onClose, onReady, title = '提示词编辑器', disabled = false,
  attemptId = null, onDirtyChange, registerCloseGuard, embedded = false }) {
  const session = useMemo(() => new PromptEditorSession(adapter), [adapter]);
  const snapshot = useSyncExternalStore(session.subscribe, session.getSnapshot), editor = useRef(null), root = useRef(null), leaveDialog = useRef(null), leaveFocus = useRef(null), alive = useRef(true);
  const [mode, setMode] = useState('draft'), [notice, setNotice] = useState(''), [leave, setLeave] = useState(null), [history, setHistory] = useState({ undo: false, redo: false });
  const confirmation = useRef(null), current = useRef(null);
  current.current = { mode, onClose, disabled, attemptId };
  const requestLeave = useCallback(reason => {
    const state = session.leaveState();
    if (state === 'clean') return Promise.resolve(true);
    if (state === 'busy' || state === 'pending') {
      session.publish({ error: state === 'busy' ? '正在确认原操作，草稿保持打开。' : '原操作结果未知，请先完成原操作；可以继续编辑。' });
      return Promise.resolve(false);
    }
    if (confirmation.current) return confirmation.current.promise;
    let resolve; const promise = new Promise(done => { resolve = done; });
    confirmation.current = { promise, resolve }; leaveFocus.current = document.activeElement; setLeave(reason); return promise;
  }, [session]);
  const close = async reason => { if (await requestLeave(reason)) current.current.onClose?.(reason); };
  useEffect(() => {
    alive.current = true; session.load(); onReady?.({ session, editor, requestLeave, showRequest: () => setMode('request'), showDraft: () => setMode('draft') });
    return () => { alive.current = false; confirmation.current?.resolve(false); confirmation.current = null; session.dispose(); };
  }, [session]);
  useEffect(() => { registerCloseGuard?.(() => requestLeave('external')); return () => registerCloseGuard?.(null); }, [registerCloseGuard, requestLeave]);
  useEffect(() => { onDirtyChange?.(snapshot.dirtyKeys.length > 0 || snapshot.metadataDirty || snapshot.pendingOperation !== null || snapshot.saving || snapshot.applying); }, [snapshot.dirtyKeys.length, snapshot.metadataDirty, snapshot.pendingOperation, snapshot.saving, snapshot.applying, onDirtyChange]);
  useEffect(() => {
    const keydown = event => {
      if (event.key !== 'Escape' || event.defaultPrevented || event.isComposing || !root.current?.contains(document.activeElement)) return;
      if (embedded) return;
      event.preventDefault(); if (confirmation.current) { confirmation.current.resolve(false); confirmation.current = null; setLeave(null); } else void close('escape');
    };
    const beforeUnload = event => { if (session.leaveState() !== 'clean') { event.preventDefault(); event.returnValue = ''; } };
    document.addEventListener('keydown', keydown); window.addEventListener('beforeunload', beforeUnload);
    return () => { document.removeEventListener('keydown', keydown); window.removeEventListener('beforeunload', beforeUnload); };
  }, [session, embedded]);
  useEffect(() => {
    const dialog = leaveDialog.current;
    if (leave && dialog && !dialog.open) dialog.showModal();
    return () => { if (dialog?.open) dialog.close(); if (leaveFocus.current?.isConnected) leaveFocus.current.focus?.(); };
  }, [leave]);
  useEffect(() => { if (mode === 'request') void session.readRequest({ attempt_id: attemptId, force: true }); }, [attemptId, session, mode]);
  const save = () => {
    if (current.current.disabled) return Promise.resolve(false);
    if (current.current.mode === 'draft') return session.save();
    setNotice('保存请回到草稿。'); return Promise.resolve(false);
  };
  const selectMode = value => { setNotice(''); setMode(value); };
  const reload = async () => { if (!await requestLeave('reload')) return; if (await session.load({ discard: true }) && alive.current) setMode('draft'); };
  const finishLeave = async saveFirst => {
    if (saveFirst && !await session.save()) return;
    if (!alive.current || saveFirst && session.leaveState() !== 'clean') return;
    const pending = confirmation.current; confirmation.current = null; setLeave(null); pending?.resolve(true);
  };
  const cancelLeave = () => { const pending = confirmation.current; confirmation.current = null; setLeave(null); pending?.resolve(false); };
  const sources = mode === 'draft' ? snapshot.sources : mode === 'saved' ? snapshot.savedSources : snapshot.request?.sources || [];
  const sections = mode === 'request' ? snapshot.request?.sections || [] : (snapshot.bundle?.sections || []).filter(section => sources.some(source => source.source_key === section.source_key));
  const readonly = mode !== 'draft', busy = snapshot.saving || snapshot.applying, dirty = snapshot.dirtyKeys.length > 0 || snapshot.metadataDirty;
  const demo = snapshot.capabilities.mode === 'demo' || adapter?.kind === 'memory-demo';
  const documentKey = mode === 'draft' ? `draft:${snapshot.bundle?.document_id}:${snapshot.layoutRevision}` : mode === 'saved' ? `saved:${snapshot.bundle?.document_id}:${snapshot.documentRevision}` : snapshot.request ? `request:loaded:${snapshot.request.request_id}` : `request:awaiting:${attemptId || 'missing'}`;
  const saveDisabled = disabled || readonly || !snapshot.capabilities.save || !dirty || busy || snapshot.loading || Boolean(snapshot.pendingOperation) || snapshot.requiresReload;
  const applyDisabled = disabled || !snapshot.capabilities.apply || dirty || snapshot.requiresReload || busy || snapshot.loading || !snapshot.bundle || Boolean(snapshot.pendingOperation);
  const modeText = mode === 'draft' ? '来源草稿' : mode === 'saved' ? '已保存来源 · 只读' : `${demo ? '示例' : '实际'}请求 · 只读`;
  const showHistory = value => setHistory(previous => previous.undo === value.undo && previous.redo === value.redo ? previous : value);
  return <section ref={root} className="continuous-prompt-editor" aria-label="连续提示词编辑器">
    <header className="pe-heading"><div><h1>{title}</h1><p>{demo ? '交互演示 · 仅在本页内存中保存和应用' : '按来源编辑原文，保存完整配置后再应用。折叠只改变显示。'}</p></div>{!embedded && <div className="pe-navigation"><button type="button" onClick={() => void close('back')}>返回</button><button type="button" aria-label="关闭提示词编辑器" onClick={() => void close('close')}>关闭</button></div>}</header>
    <div className="pe-toolbar">
      <span className="pe-token-estimate" title="按字符粗估，实际token由所用模型决定">约 {estimateTokens(sources).toLocaleString()} tokens <small>估算</small></span>
      <div className="pe-edit-actions"><button type="button" disabled={readonly || !history.undo || snapshot.loading} onClick={() => editor.current?.undo()}>撤销</button><button type="button" disabled={readonly || !history.redo || snapshot.loading} onClick={() => editor.current?.redo()}>重做</button><button type="button" disabled={readonly || !snapshot.dirtyKeys.length || busy} onClick={() => { editor.current?.restore(snapshot.savedSources); setNotice('正文已还原到上次保存；包与目录的草稿分别保留。'); }}>正文还原到上次保存</button><button type="button" onClick={() => editor.current?.expandAll()} disabled={!sources.length}>展开全部</button></div>
      <div className="pe-save-actions"><button type="button" disabled={saveDisabled} title="保存不会改变当前应用配置" onClick={() => void save()}>{snapshot.saving ? '保存中…' : `保存完整配置${demo ? '（演示）' : ''}`}</button><button type="button" className="pe-primary" disabled={applyDisabled} title={dirty ? '请先保存完整配置' : '用于显示范围内的后续新请求'} onClick={() => void session.apply()}>{snapshot.applying ? '应用中…' : `应用已保存配置${demo ? '（演示）' : ''}`}</button></div>
    </div>
    <div className="pe-version-row"><nav aria-label="提示词版本">{[['draft', '草稿'], ['saved', '已保存'], ['request', '实际请求']].map(([value, label]) => <button type="button" key={value} aria-pressed={mode === value} disabled={snapshot.loading || value === 'request' && snapshot.historyLoading} onClick={() => void selectMode(value)}>{label}</button>)}</nav><span>{modeText}{mode === 'draft' && dirty ? ` · ${snapshot.dirtyKeys.length} 段正文${snapshot.metadataDirty ? ' / 包或目录' : ''}未保存` : ''}</span><button type="button" className="pe-reload" disabled={busy || snapshot.loading || Boolean(snapshot.pendingOperation)} onClick={() => void reload()}>重新读取</button></div>
    {mode === 'request' ? <p className="pe-context-note">{snapshot.request?.request_id || attemptId || '尚未选择请求'} · 配置 {snapshot.request?.template_revision ?? '未记录'}{snapshot.request && !snapshot.request.exact ? ' · 原记录未标为完整重放，按实际可用内容显示' : ''}</p> : <p className="pe-context-note">每个来源只编辑一份；共享来源的影响位置见右侧。实际请求按外层选择的尝试读取。</p>}
    {snapshot.error && <p className="pe-error" role="alert">{snapshot.error}</p>}
    {snapshot.requiresReload && <div className="pe-error"><p>服务器版本已变化，当前草稿仍保留。先读取并核对版本，再保存或应用。</p>{!snapshot.metadataDirty && !snapshot.pendingOperation && <button type="button" disabled={busy || snapshot.loading} onClick={() => void session.load({ preserveDraft: true })}>读取服务器版本并保留正文草稿</button>}</div>}
    {snapshot.pendingOperation && !busy && <div className="pe-pending" role="status"><p>原{snapshot.pendingOperation.type === 'save' ? '保存' : '应用'}结果未知。编号：<code>{snapshot.pendingOperation.payload.operation_id}</code>。完成原操作沿用原载荷和范围；新草稿继续保留。</p><button type="button" onClick={() => void session.recover()}>完成原操作</button></div>}
    {snapshot.failures.length > 0 && <ul className="pe-failures">{snapshot.failures.map(failure => <li key={failure.source_key}><code>{failure.source_key}</code> · {failure.status === 'conflict' ? '版本冲突' : '保存未完成'}：{failure.message}</li>)}</ul>}
    {snapshot.loading ? <p role="status">正在读取提示词…</p> : snapshot.bundle ? <><SourceDocument documentKey={documentKey} sources={sources} sections={sections} readOnly={readonly} apiRef={editor} onChange={value => session.edit(value)} onSave={save} onNotice={setNotice} onHistory={showHistory} />{sources.length === 0 && <p className="pe-context-note">这个视图没有可用内容。实际请求缺失时保持缺失显示。</p>}</> : <div className="pe-empty-state"><p>文档尚未载入。</p><button type="button" onClick={() => void reload()}>重试读取</button></div>}
    {mode === 'request' && snapshot.request && <details className="pe-request-metadata"><summary>本次实际请求的配置、指导与包</summary><pre>{JSON.stringify({ scope: snapshot.request.scope, applied_binding: snapshot.request.applied_binding, guidance: snapshot.request.guidance, packages: snapshot.request.packages, sources: snapshot.request.source_versions }, null, 2)}</pre></details>}
    <footer className="pe-status"><span role="status">{notice || snapshot.notice || ' '}</span><span>保存配置 {snapshot.documentRevision ?? '—'} · 应用配置 {snapshot.appliedConfigRevision ?? '尚未应用'} · 应用记录 {snapshot.appliedRevision ?? '—'}</span></footer>
    {leave && <dialog ref={leaveDialog} className="pe-leave-dialog" aria-label="处理未保存草稿" onCancel={event => { event.preventDefault(); cancelLeave(); }}><h2>还有未保存的草稿</h2><p>保存后继续，或放弃这次草稿。已保存版本与历史请求保持在库中。</p>{snapshot.error && <p className="pe-error">{snapshot.error}</p>}<div><button type="button" autoFocus onClick={cancelLeave}>继续编辑</button><button type="button" disabled={busy} onClick={() => void finishLeave(false)}>放弃草稿并继续</button><button type="button" className="pe-primary" disabled={busy || disabled || !snapshot.capabilities.save || snapshot.requiresReload} onClick={() => void finishLeave(true)}>保存后继续</button></div></dialog>}
  </section>;
}
