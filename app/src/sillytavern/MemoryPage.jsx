import React, { useEffect, useState } from 'react';

export function MemoryPage({ state, controller, blocked }) {
  const [editing, setEditing] = useState(null);
  const [draft, setDraft] = useState({ title: '', text: '' });
  const [confirmRebuild, setConfirmRebuild] = useState(false);
  const [deleting, setDeleting] = useState('');
  const view = state.view;
  const memory = view?.memory || {};
  const pages = Array.isArray(memory.pages) ? memory.pages : [];
  const interval = Number.isInteger(memory.interval) ? memory.interval : 2;
  const active = memory.status === 'running' || memory.status === 'rebuilding' || memory.status === 'save_pending';
  useEffect(() => {
    if (!active) return undefined;
    const timer = setInterval(() => { void controller.refresh(); }, 2000);
    return () => clearInterval(timer);
  }, [active, controller]);
  if (!view) return <div className="st-page"><p className="st-note">还没有打开小剧场。</p></div>;
  const uncovered = Math.max(0, view.message_total - (memory.last_message_count || 0));
  const perPage = interval;
  const canExtract = uncovered >= perPage;
  const status = memory.status === 'rebuilding'
    ? `正在从头整理（${memory.progress?.done || 0}/${memory.progress?.total || '?'} 页）…`
    : memory.status === 'save_pending' ? '记忆页已收到，等待保存；刷新只会重试保存。'
      : memory.status === 'running' ? '正在整理这一页…'
      : memory.status === 'failed' ? `上次整理失败：${memory.error || '原因未确认'}`
        : memory.updated_at ? `上次整理：${memory.updated_at}` : '还没有整理过记忆。';
  const next = Math.max(0, perPage - uncovered);
  const beginEdit = page => { setEditing(page.page_id); setDraft({ title: page.title || '', text: page.text || '' }); };
  const saveEdit = async () => {
    const value = await controller.editMemoryPage(editing, draft.title, draft.text);
    if (value) { setEditing(null); setDraft({ title: '', text: '' }); }
  };
  return <div className="st-page st-memory-page">
    <p className="st-note">小剧场自己的分支记忆。每 {interval} 条正文整理一页，发送时会把相关的旧页一起带上；它不会改动来源文件或 DND 手札的记忆。</p>
    <dl className="st-facts">
      <dt>记忆页</dt><dd>{pages.length} 页</dd>
      <dt>上次整理</dt><dd>{status}</dd>
      <dt>下次自动整理</dt><dd>{active ? '进行中' : uncovered ? `再 ${next} 条正文` : `再 ${perPage} 条正文`}</dd>
    </dl>
    <div className="st-actions">
      <button type="button" className="button primary" disabled={blocked || active || !canExtract}
        onClick={() => void controller.extractMemory()}>{active ? '正在整理…' : canExtract ? `整理下一段 ${interval} 条` : '没有未整理正文'}</button>
      <label className="st-compact-field">整理间隔
        <select value={interval} disabled={blocked || active}
          onChange={event => void controller.setMemoryInterval(Number(event.target.value))}>
          {[2, 3, 5, 10].map(value => <option key={value} value={value}>每 {value} 条</option>)}
        </select>
      </label>
      <button type="button" className="button" disabled={blocked || active} onClick={() => setConfirmRebuild(true)}>从头整理记忆</button>
      <button type="button" className="button" disabled={state.loading} onClick={() => void controller.refresh()}>刷新状态</button>
    </div>
    {confirmRebuild && <div className="st-delete-confirm" role="alertdialog" aria-label="从头整理记忆">
      <p>会清空当前分支已有的记忆页，从第 1 条正文重新分页整理；每 {perPage} 条正文调用一次记忆模型。正文和来源不会被删，但旧记忆页的编辑会被替换。</p>
      <div className="st-actions">
        <button type="button" className="button danger" disabled={active}
          onClick={() => { setConfirmRebuild(false); void controller.rebuildMemory(); }}>确认从头整理</button>
        <button type="button" className="button" onClick={() => setConfirmRebuild(false)}>取消</button>
      </div>
    </div>}
    {memory.status === 'failed' && <p className="st-warning" role="status">{status}</p>}
    {memory.status === 'save_pending' && <p className="st-warning" role="status">{memory.error || status}</p>}
    <div className="st-memory-pages">
      {pages.map(page => <article className="st-memory-card" key={page.page_id}>
        {editing === page.page_id ? <>
          <label className="st-field">标题<input value={draft.title} onChange={event => setDraft({ ...draft, title: event.target.value })} /></label>
          <label className="st-field">正文<textarea rows="7" value={draft.text} onChange={event => setDraft({ ...draft, text: event.target.value })} /></label>
          <div className="st-actions">
            <button type="button" className="button primary" disabled={state.pending || !draft.title.trim() || !draft.text.trim()} onClick={() => void saveEdit()}>保存这一页</button>
            <button type="button" className="button" onClick={() => setEditing(null)}>取消</button>
          </div>
        </> : <>
          <header><h3>{page.title || '未命名记忆'}</h3><small>{page.created_at || ''}{page.message_start != null ? ` · 消息 ${page.message_start + 1}–${page.message_end}` : ''}{page.edited ? ' · 已编辑' : ''}</small></header>
          <p>{page.text || ''}</p>
          <div className="st-actions">
            <button type="button" className="text-button" disabled={blocked || active} onClick={() => beginEdit(page)}>编辑这一页</button>
            {deleting === page.page_id ? <>
              <span className="st-warning">删除这一页？索引和这次上下文会一起移除。</span>
              <button type="button" className="button danger" disabled={state.pending}
                onClick={async () => { const value = await controller.deleteMemoryPage(page.page_id); if (value) setDeleting(''); }}>确认删除</button>
              <button type="button" className="button" onClick={() => setDeleting('')}>取消</button>
            </> : <button type="button" className="text-button danger" disabled={blocked || active}
              onClick={() => setDeleting(page.page_id)}>删除这一页</button>}
          </div>
        </>}
      </article>)}
      {!pages.length && <p className="st-empty">还没有记忆页。点「整理下一段 N 条」先收一页，或「从头整理记忆」把整条分支重新分页；之后每 {interval} 条正文会自动整理。</p>}
    </div>
  </div>;
}
