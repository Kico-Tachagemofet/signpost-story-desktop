import React, { useCallback, useEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react';
import { bindPromptToolboxApi } from './style-preset-wiring.js';
import { ContinuousPromptEditor } from './prompt-editor/ContinuousPromptEditor.jsx';
import { SourceDocument } from './prompt-editor/SourceDocument.jsx';
import { RealPromptToolboxAdapter, checkedToolbox, promptScopeKey, promptScopeLabel, toolboxDocument } from './prompt-editor/real-adapter.js';
import './prompt-toolbox.css';

const emptySession = Object.freeze({ sources: [], dirtyKeys: [], loading: false, saving: false, applying: false, pendingOperation: null, metadataDirty: false, requiresReload: false });
const subscribeNone = () => () => {}, getEmptySession = () => emptySession;
const scopeFor = (state, kind = 'current_branch') => kind !== 'new_game_defaults' && state.game?.game_id && state.game?.branch_id
  ? { kind: 'current_branch', game_id: state.game.game_id, branch_id: state.game.branch_id }
  : { kind: 'new_game_defaults' };
const contextKey = (state, scope) => JSON.stringify([state.endpoint?.port, state.endpoint?.token, promptScopeKey(scope)]);
const move = (values, index, direction) => {
  const next = [...values], to = index + direction;
  if (to >= 0 && to < values.length) [next[index], next[to]] = [next[to], next[index]];
  return next;
};

export function PromptToolboxManager({ client, state, disabled = false, notify, onDirtyChange, registerCloseGuard,
  requestOptions = [] }) {
  const [scopeChoice, setScopeChoice] = useState('current_branch');
  const scope = scopeFor(state, scopeChoice), currentKey = contextKey(state, scope);
  const contextFor = targetScope => ({ key: contextKey(state, targetScope), requests: targetScope.kind === 'current_branch' ? [...requestOptions] : [], adapter: new RealPromptToolboxAdapter(bindPromptToolboxApi(client, state.endpoint), targetScope) });
  const makeContext = () => contextFor(scope);
  const [context, setContext] = useState(makeContext), adapter = context.adapter;
  const management = useSyncExternalStore(adapter.subscribe, adapter.getSnapshot);
  const [ready, setReady] = useState(null), activeSession = ready?.session.adapter === adapter ? ready.session : null;
  const session = useSyncExternalStore(activeSession?.subscribe || subscribeNone, activeSession?.getSnapshot || getEmptySession);
  const [selectedPackage, setSelectedPackage] = useState(''), [memberSource, setMemberSource] = useState('');
  const [history, setHistory] = useState(null), [historyBusy, setHistoryBusy] = useState(false), [historical, setHistorical] = useState(null);
  const [restoreSourceId, setRestoreSourceId] = useState(''), [attemptId, setAttemptId] = useState(requestOptions.at(-1)?.attempt_id || '');
  const [preview, setPreview] = useState(null), [readBusy, setReadBusy] = useState(false), [error, setError] = useState('');
  const currentAdapter = useRef(adapter), previewSequence = useRef(0), historySequence = useRef(0), historyEditor = useRef(null);
  currentAdapter.current = adapter;
  const changedContext = currentKey !== context.key, busy = session.loading || session.saving || session.applying;
  const locked = disabled || changedContext || busy || !management.data;
  const onReady = useCallback(value => setReady(value), []);
  useEffect(() => {
    adapter.setActionsEnabled(!disabled && !changedContext);
    if (changedContext && !management.dirty && (!activeSession || activeSession.leaveState() === 'clean')) {
      setReady(null); setContext(makeContext());
    }
  }, [adapter, currentKey, context.key, disabled, changedContext, activeSession, management.dirty]);
  useEffect(() => { setHistorical(null); setHistory(null); setSelectedPackage(''); setPreview(null); setError(''); setAttemptId(context.requests.at(-1)?.attempt_id || ''); historySequence.current++; previewSequence.current++; }, [adapter]);
  useEffect(() => {
    if (!management.packages.some(pack => pack.package_id === selectedPackage)) setSelectedPackage(management.packages[0]?.package_id || '');
  }, [management.packages, selectedPackage]);
  useEffect(() => { previewSequence.current++; setPreview(null); }, [session.sources, management.packages, management.config]);
  const loadHistory = useCallback(async () => {
    if (!adapter.data || adapter.data.capabilities?.history !== true) return;
    const sequence = ++historySequence.current; setHistoryBusy(true);
    try {
      const value = await adapter.history();
      if (currentAdapter.current === adapter && historySequence.current === sequence) setHistory(value);
    } catch (problem) { if (currentAdapter.current === adapter && historySequence.current === sequence) setError(problem.message || '历史目录尚未读回。'); }
    finally { if (currentAdapter.current === adapter && historySequence.current === sequence) setHistoryBusy(false); }
  }, [adapter]);
  useEffect(() => { void loadHistory(); }, [loadHistory, management.data?.library_revision, management.data?.applied_binding?.applied_revision]);
  const mutate = action => {
    try { action(); activeSession?.refreshDocument(); setError(''); }
    catch (problem) { setError(problem.message); }
  };
  const focusSource = id => { ready?.showDraft(); requestAnimationFrame(() => ready?.editor.current?.focusSource(id)); };
  const createPackage = copyId => mutate(() => {
    const pack = adapter.createPackage(copyId, activeSession?.sources || []); setSelectedPackage(pack.package_id);
  });
  const switchContext = async () => {
    if (ready && !await ready.requestLeave('scope-change')) return;
    setReady(null); setContext(makeContext());
  };
  const selectScope = async kind => {
    if (kind === scopeChoice || ready && !await ready.requestLeave('scope-choice')) return;
    setScopeChoice(kind); setReady(null); setContext(contextFor(scopeFor(state, kind)));
  };
  const showHistorical = async revision => {
    const sequence = ++previewSequence.current; setReadBusy(true); setError('');
    try {
      const value = checkedToolbox(await adapter.historicalConfig(revision));
      if (currentAdapter.current === adapter && sequence === previewSequence.current) {
        setHistorical(value); setRestoreSourceId(value.sources.find(source => source.editable)?.source_id || '');
      }
    } catch (problem) { if (currentAdapter.current === adapter) setError(problem.message); }
    finally { if (currentAdapter.current === adapter) setReadBusy(false); }
  };
  const restoreConfig = async revision => {
    const ok = await activeSession?.apply({ configRevision: revision });
    if (ok && currentAdapter.current === adapter) { notify?.(`已重新应用配置 ${revision}；新稿仍保留。`); void loadHistory(); }
  };
  const restoreSource = () => {
    const old = historical?.sources.find(source => source.source_id === restoreSourceId);
    const current = activeSession?.sources.find(source => source.source_key === restoreSourceId);
    if (!old || current?.access !== 'editable') { setError('这个历史来源在当前文档中不可编辑。'); return; }
    ready?.showDraft();
    requestAnimationFrame(() => {
      ready?.editor.current?.restore([{ source_key: restoreSourceId, text: old.text }]); ready?.editor.current?.focusSource(restoreSourceId);
      if (activeSession.sources.find(source => source.source_key === restoreSourceId)?.text === old.text) notify?.('旧文字已放入草稿；保存会生成新版本，应用需另行确认。');
      else setError('旧文字尚未放入草稿，请回到草稿视图再载入。');
    });
  };
  const showPreview = async packageIds => {
    if (packageIds.some(id => !management.config.available_packages.includes(id))) { setError('先将此完整包加入待应用目录，再查看它的草稿装配示意。加入后仍需保存、应用才会进入运行目录。'); return; }
    const sequence = ++previewSequence.current; setReadBusy(true); setError('');
    try {
      const value = await adapter.preview(activeSession?.sources || [], packageIds);
      if (currentAdapter.current === adapter && sequence === previewSequence.current) setPreview(value);
    } catch (problem) { if (currentAdapter.current === adapter && sequence === previewSequence.current) setError(problem.message); }
    finally { if (currentAdapter.current === adapter) setReadBusy(false); }
  };
  const pack = management.packages.find(value => value.package_id === selectedPackage);
  const sourceMap = new Map(management.sources.map(source => [source.source_id, source]));
  const packageName = id => management.packages.find(value => value.package_id === id)?.name || id;
  const historyDocument = useMemo(() => historical ? toolboxDocument(historical, { actionsEnabled: false }) : null, [historical]);
  const requests = useMemo(() => {
    const values = new Map();
    for (const value of [...context.requests, ...(!changedContext && adapter.scope.kind === 'current_branch' ? requestOptions : []), ...(history?.requests || [])]) if (value.attempt_id) values.set(value.attempt_id, { ...values.get(value.attempt_id), ...value });
    return [...values.values()];
  }, [history, requestOptions, context, changedContext]);
  const changeAttempt = id => { setAttemptId(id); ready?.showRequest(); };
  return <section className="prompt-toolbox-manager" aria-label="提示词工具箱">
    <header className="pt-heading"><div><h2>提示词工具箱</h2><p>常驻和完整包共用原文来源。保存入库后，另行应用到明确范围。</p></div><div className="pt-actions"><button type="button" disabled={locked || Boolean(session.pendingOperation)} onClick={() => createPackage(null)}>新建完整包</button><button type="button" disabled={locked || Boolean(session.pendingOperation) || !pack} onClick={() => createPackage(pack.package_id)}>复制选中包为独立新包</button></div></header>
    <div className="pt-scope" aria-label="应用范围"><label>应用范围<select value={scope.kind} disabled={busy || Boolean(session.pendingOperation)} onChange={event => void selectScope(event.target.value)}><option value="current_branch" disabled={!state.game?.game_id}>当前局 / 分支</option><option value="new_game_defaults">今后新局默认</option></select></label><strong>{promptScopeLabel(adapter.scope)}</strong><span>已保存配置 {management.data?.saved_config?.revision ?? '—'} · 当前应用 {management.data?.applied_binding?.config_revision ?? '尚未采用工具箱'} · 应用记录 {management.data?.applied_binding?.applied_revision ?? '—'}</span><p>{adapter.scope.kind === 'new_game_defaults' ? '这里只设置今后创建的新局，已有局保持各自用稿。' : '应用用于此范围的后续新请求。'}内容库可跨局复用，保存不会自动改变当前用稿。</p></div>
    {changedContext && <div className="pt-warning" role="status"><p>打开的手札或连接已变化；这里仍保留原范围的草稿和原操作。旧回执只归属上方显示的原范围。</p><button type="button" onClick={() => void switchContext()}>处理草稿后切到当前范围</button></div>}
    {error && <p role="alert" className="pt-error">{error}</p>}
    <div className="pt-management-grid"><aside className="pt-library" aria-label="常驻与完整包目录">
      <h3>常驻 · 待保存安排</h3><ol>{(management.config?.resident_sources || []).map((id, index) => <li key={id}><button type="button" className="pt-source-link" onClick={() => focusSource(id)}>{sourceMap.get(id)?.name || id}</button><div className="pt-mini-actions"><button type="button" aria-label={`上移常驻来源 ${id}`} disabled={locked || index === 0} onClick={() => mutate(() => adapter.updateConfig({ resident_sources: move(management.config.resident_sources, index, -1) }))}>↑</button><button type="button" aria-label={`下移常驻来源 ${id}`} disabled={locked || index === management.config.resident_sources.length - 1} onClick={() => mutate(() => adapter.updateConfig({ resident_sources: move(management.config.resident_sources, index, 1) }))}>↓</button><button type="button" disabled={locked} onClick={() => mutate(() => adapter.updateConfig({ resident_sources: management.config.resident_sources.filter(value => value !== id) }))}>移出常驻</button></div></li>)}</ol>
      <label>加入常驻<select value="" disabled={locked} onChange={event => { if (event.target.value) mutate(() => adapter.updateConfig({ resident_sources: [...management.config.resident_sources, event.target.value] })); }}><option value="">选择已有来源…</option>{management.sources.filter(source => source.editable === true && !management.config?.resident_sources.includes(source.source_id)).map(source => <option key={source.source_id} value={source.source_id}>{source.name || source.source_id}</option>)}</select></label>
      <h3>完整包 · 待应用目录</h3><ul className="pt-package-list">{management.packages.map(value => <li key={value.package_id}><button type="button" aria-pressed={value.package_id === selectedPackage} onClick={() => { setSelectedPackage(value.package_id); setMemberSource(''); }}><strong>{value.name}</strong><small>{value.revision == null ? '新包 · 未保存' : `保存 v${value.revision}`} · {value.origin === 'builtin' ? '内置原件' : '个人版本'}</small></button><label><input type="checkbox" checked={management.config?.available_packages.includes(value.package_id) || false} disabled={locked} onChange={event => mutate(() => adapter.updateConfig({ available_packages: event.target.checked ? [...management.config.available_packages, value.package_id] : management.config.available_packages.filter(id => id !== value.package_id) }))} />加入待应用目录</label></li>)}</ul>
      <p>目录可为空。包内方法与例子整体同读，折叠章节只影响显示。</p>
    </aside><section className="pt-package-detail" aria-label="完整包元数据">
      {pack ? <><h3>{pack.name}</h3><p className="pt-package-id">{pack.package_id} · {pack.revision == null ? '未保存' : `来源版本 ${pack.revision}`}</p><p>编辑此包会保持它的身份。独立复制会创建新包和独立来源。</p>
        {[['name', '名称', 1], ['purpose', '用途（导演可见）', 3], ['prerequisites', '使用前提', 2]].map(([field, label, rows]) => <label key={field}>{label}{rows === 1 ? <input value={pack[field] || ''} disabled={locked} onChange={event => mutate(() => adapter.updatePackage(pack.package_id, { [field]: event.target.value }))} /> : <textarea rows={rows} value={pack[field] || ''} disabled={locked} onChange={event => mutate(() => adapter.updatePackage(pack.package_id, { [field]: event.target.value }))} />}</label>)}
        <fieldset disabled={locked}><legend>读者</legend>{[['director', '导演'], ['actor', '演员']].map(([value, label]) => <label key={value}><input type="checkbox" checked={pack.readers.includes(value)} onChange={event => mutate(() => adapter.updatePackage(pack.package_id, { readers: event.target.checked ? [...pack.readers, value] : pack.readers.filter(reader => reader !== value) }))} />{label}</label>)}</fieldset>
        <h4>完整包的来源顺序</h4><ol className="pt-members">{pack.source_ids.map((id, index) => <li key={`${id}-${index}`}><button type="button" className="pt-source-link" onClick={() => focusSource(id)}>{sourceMap.get(id)?.name || id}</button><small>{sourceMap.get(id)?.revision == null ? '未保存来源' : `v${sourceMap.get(id).revision}`}{(sourceMap.get(id)?.occurrences?.length || 0) > 1 ? ' · 多处共享' : ''}</small><div className="pt-mini-actions"><button type="button" aria-label={`上移包来源 ${index + 1}`} disabled={locked || index === 0} onClick={() => mutate(() => adapter.updatePackage(pack.package_id, { source_ids: move(pack.source_ids, index, -1) }))}>↑</button><button type="button" aria-label={`下移包来源 ${index + 1}`} disabled={locked || index === pack.source_ids.length - 1} onClick={() => mutate(() => adapter.updatePackage(pack.package_id, { source_ids: move(pack.source_ids, index, 1) }))}>↓</button><button type="button" disabled={locked || pack.source_ids.length <= 1} onClick={() => mutate(() => adapter.updatePackage(pack.package_id, { source_ids: pack.source_ids.filter((_, item) => item !== index) }))}>移出此包</button></div></li>)}</ol>
        <div className="pt-member-add"><label>引用已有来源<select value={memberSource} disabled={locked} onChange={event => setMemberSource(event.target.value)}><option value="">选择来源…</option>{management.sources.filter(source => source.editable === true && !pack.source_ids.includes(source.source_id)).map(source => <option key={source.source_id} value={source.source_id}>{source.name || source.source_id}</option>)}</select></label><button type="button" disabled={locked || !memberSource} onClick={() => mutate(() => { adapter.updatePackage(pack.package_id, { source_ids: [...pack.source_ids, memberSource] }); setMemberSource(''); })}>添加到末尾</button><button type="button" disabled={locked} onClick={() => mutate(() => { const source = adapter.addSource(); adapter.updatePackage(pack.package_id, { source_ids: [...pack.source_ids, source.source_id] }); focusSource(source.source_id); })}>新建空白来源</button></div>
        <div className="pt-actions"><button type="button" disabled={locked || readBusy || !management.data?.capabilities?.preview} onClick={() => void showPreview([pack.package_id])}>查看此整包装配示意</button><button type="button" disabled={locked || readBusy || !management.data?.capabilities?.preview} onClick={() => void showPreview([])}>只看常驻示意</button></div>
      </> : <p>正在读取完整包目录…</p>}
    </section></div>
    {preview && <section className="pt-preview" aria-label="装配示意"><h3>草稿装配示意 · 未调用模型</h3><p>按真实装配函数生成，尚不是某拍实际请求。来源可在常驻和整包中出现多次。</p>{preview.messages.map((message, index) => <details key={index} open><summary>{index + 1} · {message.role}</summary><pre>{message.content}</pre></details>)}<details><summary>出现顺序与来源版本</summary><pre>{JSON.stringify({ sections: preview.sections?.map(({ text, ...section }) => section), occurrences: preview.occurrences, coordinate_unit: preview.coordinate_unit, metadata: preview.metadata }, null, 2)}</pre></details></section>}
    <section className="pt-request-picker" aria-label="选择实际请求"><label>查看某次实际请求<select value={attemptId} disabled={!management.data || session.historyLoading} onChange={event => changeAttempt(event.target.value)}><option value="">选择尝试…</option>{attemptId && !requests.some(value => value.attempt_id === attemptId) && <option value={attemptId}>{attemptId}</option>}{requests.map(value => <option key={value.attempt_id} value={value.attempt_id}>{value.seq != null ? `记录 #${value.seq} · ` : ''}{value.purpose || '演员'} · {value.attempt_id}{value.available === false ? ' · 缺完整记录' : ''}</option>)}</select></label><button type="button" disabled={!attemptId || !activeSession} onClick={() => ready?.showRequest()}>显示所选实际请求</button><button type="button" disabled={historyBusy || !management.data} onClick={() => void loadHistory()}>刷新请求与历史目录</button></section>
    <ContinuousPromptEditor key={context.key} adapter={adapter} title="连续原文" embedded disabled={disabled || changedContext}
      attemptId={attemptId || null} onReady={onReady} onDirtyChange={onDirtyChange} registerCloseGuard={registerCloseGuard} />
    <details className="pt-history"><summary>历史配置与恢复</summary><p>恢复会重新应用一个已保存的完整配置，并产生新的应用记录。较新的个人稿仍保留。</p>{historyBusy && <p role="status">正在读取历史…</p>}
      <ul>{[...(history?.configs || [])].reverse().map(value => <li key={value.revision}><strong>配置 {value.revision}</strong><span>{value.available_packages?.map(packageName).join('、') || '无按需包'}</span><button type="button" disabled={readBusy} onClick={() => void showHistorical(value.revision)}>查看原文</button><button type="button" disabled={locked || Boolean(session.pendingOperation) || session.requiresReload} onClick={() => void restoreConfig(value.revision)}>恢复应用此配置</button></li>)}</ul>
      {!historyBusy && !history?.configs?.length && <p>尚无可查看的历史配置。</p>}
      <details><summary>此范围的真实应用记录</summary><ol>{(history?.applications || []).map((value, index) => <li key={value.config_event_id || `${value.applied_revision}-${index}`}>应用记录 {value.applied_revision} · 配置 {value.config_revision} · {promptScopeLabel(value.scope || adapter.scope)}</li>)}</ol></details>
      {historical && historyDocument && <section className="pt-history-document"><h3>历史配置 {historical.saved_config.revision} · 只读</h3><SourceDocument documentKey={`history:${historical.saved_config.revision}`} sources={historyDocument.sources} sections={historyDocument.sections} readOnly apiRef={historyEditor} />
        <div className="pt-source-restore"><label>把旧文字取回草稿<select value={restoreSourceId} onChange={event => setRestoreSourceId(event.target.value)}>{historical.sources.filter(source => source.editable).map(source => <option key={source.source_id} value={source.source_id}>{source.name || source.source_id}</option>)}</select></label><button type="button" disabled={locked || !restoreSourceId} onClick={restoreSource}>载入旧文为新草稿</button></div>
      </section>}
    </details>
  </section>;
}

export default PromptToolboxManager;
