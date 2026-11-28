import React from 'react';
import { KINDS } from './labels.js';
import { RecordDirectory } from './shared.jsx';
import { sourceKey } from './model.js';

export function SourcePage({ state, controller, params, go, blocked }) {
  const source = (state.catalog?.sources || []).find(item => item.source_id === params?.source_id);
  if (!source) return <div className="st-page"><p className="st-note">这份资料已经不在列表里了，可能是刚被收起或移走。</p>
    <button type="button" className="button" onClick={() => go('home')}>返回资料</button></div>;
  const versions = [...(source.versions || [])].reverse();
  const active = params?.version ?? source.latest_version ?? versions[0]?.version;
  const entry = state.directories[sourceKey({ source_id: source.source_id, version: active })];
  const read = version => controller.loadDirectory(source.source_id, version);
  return <div className="st-page">
    <header className="st-page-head"><div><h2>{source.filename}</h2><p className="st-note">{KINDS[source.kind] || source.kind} · 共 {versions.length} 个版本{source.archived ? ' · 已收起（现在还在用）' : ''}</p></div>
      <button type="button" className="text-button" onClick={() => go('home')}>返回</button></header>
    <ul className="st-version-rows">{versions.map(version => <li key={version.version} className={version.version === active ? 'is-active' : ''}>
      <div><strong>v{version.version}</strong><small>{version.filename}{version.saved_at ? ` · ${version.saved_at}` : ''}</small></div>
      <div className="st-actions">
        <button type="button" className="button small" onClick={() => read(version.version)}>看内容</button>
        <button type="button" className="button small" onClick={() => controller.readOriginal(source.source_id, version.version)}>看原文件</button>
        <button type="button" className="button small" onClick={() => go('adopt', { preselect: { source_id: source.source_id, version: version.version, kind: source.kind } })}>用这份接续</button>
      </div>
    </li>)}</ul>
    {entry?.status === 'loading' && <p className="st-note" role="status">正在读取内容…</p>}
    {entry?.status === 'error' && <p className="st-error-text" role="alert">{entry.error}</p>}
    {entry?.status === 'ready' && entry.data && <section className="st-directory" aria-label="内容清单">
      <h3>内容清单 · v{active}</h3>
      <RecordDirectory records={entry.data.records || []} preset={source.kind === 'preset'} emptyText="这份资料没有可列的条目。"
        onRead={record => controller.readOriginal(source.source_id, active, record.record_id)} />
    </section>}
    <section className="st-page-foot">
      <button type="button" className="button" disabled={state.importing || blocked} onClick={() => controller.importFile(source.kind, source.source_id)}>导入这个来源的新版本</button>
      {!source.archived && <button type="button" className="text-button danger" disabled={blocked} onClick={() => controller.archive(source.source_id)}>收起这份资料（保留原文件）</button>}
    </section>
    {state.archive?.dependencies?.length > 0 && <section className="st-confirm" aria-label="确认收起">
      <h3>这份资料还有地方在用</h3>
      <ul>{state.archive.dependencies.map((dependency, index) => <li key={index}>{dependency.title || dependency.theater_id || String(dependency)}</li>)}</ul>
      <p className="st-note">确认后只是以后不再自动用它；原文件、已有正文和引用都保留。</p>
      <button type="button" className="button" onClick={() => controller.archive(state.archive.source_id, true)}>确认收起，保留原文件</button>
    </section>}
  </div>;
}
