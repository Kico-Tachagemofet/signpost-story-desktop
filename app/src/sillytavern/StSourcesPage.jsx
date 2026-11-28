import React, { useEffect, useState } from 'react';
import { KINDS } from './labels.js';

export function StSourcesPage({ state, controller, blocked, go }) {
  const [kind, setKind] = useState('chat');
  const [query, setQuery] = useState('');
  const sources = state.stSources;
  useEffect(() => { if (!sources) void controller.listStSources(); }, []);
  const groups = sources?.groups || {};
  const items = (groups[kind]?.items || []).filter(item => !query || item.name.toLowerCase().includes(query.toLowerCase()));
  const total = Object.values(groups).reduce((sum, group) => sum + (group?.count || 0), 0);
  return <div className="st-page">
    <p className="st-note">直接读本机酒馆目录，不用再从文件对话框里找。选一个文件就导入并保存。</p>
    <div className="st-st-root">
      <span>{sources?.ok ? sources.root : (sources?.error?.detail || '正在读取酒馆目录…')}</span>
      <button type="button" className="text-button" disabled={state.importing} onClick={() => controller.chooseStRoot()}>换一个目录</button>
    </div>
    {sources?.ok === false && <div className="st-actions"><button type="button" className="button" onClick={() => controller.chooseStRoot()}>选择酒馆目录</button></div>}
    {sources?.ok && <>
      <div className="st-segmented" role="group" aria-label="资料类型">
        {Object.entries(KINDS).map(([id, label]) => <button type="button" key={id} aria-pressed={kind === id} onClick={() => { setKind(id); setQuery(''); }}>
          {label} {groups[id]?.count ? `(${groups[id].count})` : ''}</button>)}
      </div>
      <label className="st-field">找文件<input value={query} onChange={event => setQuery(event.target.value)} placeholder="输入名字的一部分" /></label>
      {items.length === 0 && <p className="st-note">{query ? '没有匹配的文件。' : '这个目录里还没有这类文件。'}</p>}
      <ul className="st-source-rows">{items.map(item => <li key={item.id}>
        <div className="st-st-row">
          <div className="st-st-meta"><strong>{item.name}</strong><small>{item.detail}</small></div>
          <button type="button" className="button small" disabled={state.importing || blocked}
            onClick={async () => { await controller.importFile(kind, null, item.id); go('home'); }}>
            {state.importing ? '导入中…' : '导入'}</button>
        </div>
      </li>)}</ul>
      {groups[kind]?.truncated && <p className="st-note">这一类文件太多，只列出最近修改的 {groups[kind].items.length} 个。</p>}
      {total === 0 && <p className="st-note">目录在，但四类文件都是空的；确认选的是酒馆的 data/default-user 目录。</p>}
    </>}
    <div className="st-actions"><button type="button" className="text-button" onClick={() => go('home')}>返回资料</button></div>
  </div>;
}
