import React, { useState } from 'react';
import { KINDS, importSummary, resultTitle } from './labels.js';
import { Issues } from './shared.jsx';
import { itemCount } from './model.js';

function ImportCard({ state, controller, go }) {
  const [kind, setKind] = useState('chat');
  const result = state.importResult;
  const start = async () => {
    const source = result?.source;
    if (!state.view) {
      const name = (result?.filename || '新小剧场').replace(/\.[^.]+$/, '') + ' 的接续';
      await controller.create(name);
    }
    controller.dismissImportResult();
    if (result?.kind === 'preset') { go('style'); return; }
    go('adopt', source ? { preselect: source } : null);
  };
  const nextLabel = () => {
    if (!state.view) return '新建小剧场并设置接续';
    if (result?.kind === 'preset') return '去设置文风';
    if (result?.kind === 'worldbook') return '去选择要用的条目';
    return '去设置接续范围';
  };
  return <section className="st-import-block" aria-label="导入资料">
    <div className="st-import-row">
      <label className="st-field">导入什么<select value={kind} onChange={event => setKind(event.target.value)}>
        {Object.entries(KINDS).map(([id, label]) => <option key={id} value={id}>{label}</option>)}</select></label>
      <button type="button" className="button primary" disabled={state.importing} onClick={() => controller.importFile(kind)}>
        {state.importing ? '正在读取并保存…' : '导入文件'}</button>
      <button type="button" className="button" disabled={state.importing} onClick={() => go('st')}>从本机酒馆导入</button>
    </div>
    <p className="st-note">聊天记录用 .jsonl；角色卡用 .png；世界书和预设用 .json。「从本机酒馆导入」会直接列出酒馆目录里的文件，不用逐个翻文件夹。</p>
    {result && <section className={`st-import-result ${result.status === 'error' ? 'is-error' : ''}`} role={result.status === 'error' ? 'alert' : 'status'} aria-label="导入结果">
      <h3>{resultTitle(result)}</h3>
      {result.status === 'error' ? <>
        <p>{result.message}</p>
        <div className="st-actions"><button type="button" className="button" onClick={() => controller.dismissImportResult()}>知道了</button></div>
      </> : <>
        <p className="st-import-summary">{importSummary(result.kind, result.summary)}</p>
        {result.diff && result.diff.base_version != null && <p className="st-note">比上一版：新增 {itemCount(result.diff.added)} 项，改了 {itemCount(result.diff.changed)} 项，去掉 {itemCount(result.diff.removed)} 项。原来用的版本还在。</p>}
        {result.requiresSelection && <p className="st-note">这份文件有些内容要你确认，接续时会逐条列出来。</p>}
        <Issues values={result.issues} />
        <p className="st-note">原文件已经存好，但还没用到故事里。</p>
        <div className="st-actions">
          <button type="button" className="button primary" onClick={start}>{nextLabel()}</button>
          <button type="button" className="text-button" onClick={() => controller.dismissImportResult()}>先放着</button>
        </div>
      </>}
    </section>}
  </section>;
}

function SourceList({ state, go }) {
  const sources = state.catalog?.sources || [];
  if (!sources.length) return <section className="st-home-section"><h3>已保存的资料</h3><p className="st-note">还没有。先导入一份聊天记录或角色卡。</p></section>;
  return <section className="st-home-section" aria-label="已保存的资料"><h3>已保存的资料 <span className="st-count">{sources.length}</span></h3>
    <ul className="st-source-rows">{sources.map(source => {
      const latest = source.latest_version ?? source.versions?.at(-1)?.version;
      return <li key={source.source_id}>
        <button type="button" className="st-source-row" onClick={() => go('source', { source_id: source.source_id, version: latest })}>
          <span className="st-source-name">{source.filename || '未命名资料'}</span>
          <span className="st-source-meta">{KINDS[source.kind] || source.kind} · v{latest}{source.versions?.length > 1 ? ` · ${source.versions.length} 个版本` : ''}{source.defaults && Object.keys(source.defaults).length > 0 ? ' · 已设全局默认' : ''}</span>
          {source.archived && <span className="tag">已收起</span>}
        </button>
      </li>;
    })}</ul>
  </section>;
}

function Entries({ state, go }) {
  const view = state.view;
  return <section className="st-home-section" aria-label="快捷入口">
    <h3>工作台与辅助工具</h3>
    <div className="st-entry-grid">
      <button type="button" className="st-entry" onClick={() => go('adopt')}><strong>世界书与接续</strong><span>{view?.selection?.chat ? '已经选过聊天范围' : '还没设置'}</span></button>
      <button type="button" className="st-entry" onClick={() => go('style')}><strong>预设与文风</strong><span>{view?.arrangement?.mode ? '已经设过' : '还没设置'}</span></button>
      <button type="button" className="st-entry" onClick={() => go('director')}><strong>导演讨论</strong><span>{view?.director_messages?.length || 0} 条讨论</span></button>
      <button type="button" className="st-entry" onClick={() => go('requests')}><strong>发送记录</strong><span>{view?.active_job ? '有一次发送在处理' : '查看上一次发送'}</span></button>
    </div>
  </section>;
}

function Manage({ state, controller, blocked }) {
  const [title, setTitle] = useState(''), [branchTitle, setBranchTitle] = useState(''), [newMode, setNewMode] = useState('blank');
  return <details className="st-manage"><summary>小剧场管理</summary>
    <form className="st-actions" onSubmit={event => {
      event.preventDefault();
      controller.create(title || '新小剧场', state.view && newMode !== 'blank' ? { copy: newMode } : {});
      setNewMode('blank');
    }}>
      <label className="st-field">新小剧场名字<input value={title} onChange={event => setTitle(event.target.value)} placeholder="比如：路标台" /></label>
      {state.view && <label className="st-field">起点<select value={newMode} onChange={event => setNewMode(event.target.value)}>
        <option value="blank">空白（重新设置）</option>
        <option value="settings">沿用当前设置（不带正文）</option>
        <option value="full">连正文一起复制</option>
      </select></label>}
      <button className="button" disabled={state.view ? blocked : (state.loading || state.pending)}>新建</button>
    </form>
    {state.view && <p className="st-note">“沿用设置”会带上接续范围、人物映射、世界书和预设；正文从空白开始。</p>}
    {state.view && <>
      <form className="st-actions" onSubmit={event => { event.preventDefault(); controller.write('branch', { title: branchTitle || '新分支' }); }}>
        <label className="st-field">从当前位置另存一个分支<input value={branchTitle} onChange={event => setBranchTitle(event.target.value)} placeholder="比如：另一种走法" /></label>
        <button className="button" disabled={blocked}>另存分支</button>
      </form>
      <button type="button" className="button" disabled={blocked} onClick={() => controller.write('stop')}>以后不再自动用这些资料</button>
      <p className="st-note">只影响以后发出去的内容；原文件、已有正文和记录都保留。</p>
    </>}
    <button type="button" className="button small" disabled={state.loading} onClick={() => { controller.catalog(); if (state.view) controller.refresh(); }}>刷新已保存状态</button>
  </details>;
}

export function HomePage({ state, controller, blocked, go }) {
  return <div className="st-page">
    <ImportCard state={state} controller={controller} go={go} />
    <SourceList state={state} go={go} />
    <Entries state={state} go={go} />
    <Manage state={state} controller={controller} blocked={blocked} />
  </div>;
}
