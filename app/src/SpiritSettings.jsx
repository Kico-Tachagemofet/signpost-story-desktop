import React, { useEffect, useRef, useState } from 'react';
import { requestId } from './client.js';
import { checked, gameTarget, sidebarError } from './sidebar.js';
import { SpiritConnection } from './SpiritConnection.jsx';

const SpiritConnectionPanel = typeof SpiritConnection === 'function' ? SpiritConnection : () => null;

function packagesOf(status) { return status?.packages?.packages || status?.packages || {}; }
function activeOf(pack) {
  if (pack?.active && typeof pack.active === 'object') return pack.active;
  if (typeof pack?.active === 'string') {
    return (pack.versions || []).find(version => version.digest === pack.active) || { version: pack.version, digest: pack.active };
  }
  return pack || {};
}
const meaningsInstalled = pack => Boolean(pack?.active && pack.installed !== false);
const meaningsEnabled = status => packagesOf(status).meanings?.enabled ?? (status?.packages?.meanings_enabled !== false);
const repositories = { method: 'Kico-Tachagemofet/symbol-anchor-check', meanings: 'Kico-Tachagemofet/kico-tarot-meanings' };

function publicRepository(name, pack) {
  const value = pack?.repository || pack?.subscription?.repository;
  return typeof value === 'string'
    ? value.trim().match(/^(?:https:\/\/github\.com\/)?([\w.-]+\/[\w.-]+?)(?:\.git)?\/?$/i)?.[1] || repositories[name]
    : repositories[name];
}

const settingWasRejected = failure => ['VALIDATION', 'NO_GAME', 'CONTEXT_CHANGED', 'SPIRIT_CONTEXT_CHANGED',
  'SPIRIT_PROFILE_UNAVAILABLE', 'SPIRIT_SUBJECT_MISMATCH', 'SPIRIT_BINDING_VERSION_CONFLICT',
  'SPIRIT_WORDCARDS_VERSION_CONFLICT', 'SPIRIT_WORDCARDS_INVALID', 'SPIRIT_WORDCARDS_UNAVAILABLE', 'SPIRIT_REQUEST_REUSED'].includes(failure?.code);

function SubjectBinding({ host, status, state, subject, sourceId, store, onBusy, onSaved, notify }) {
  const profile = status?.response_subjects?.find(row => row.source_kind === 'configured_profile' && row.subject_id === sourceId);
  const target = gameTarget(state || {});
  const actors = (status?.response_subjects || []).filter(row => row.source_kind === 'game_party' && row.game_id === target?.game_id && row.actor_id);
  const [pending, setPending] = useState(store.current.binding);
  const [actorId, setActorId] = useState(pending?.payload.actor_id || (subject?.source_kind === 'game_party' ? subject.actor_id : profile?.binding?.actor_id) || '');
  const [busy, setBusy] = useState(false), [error, setError] = useState('');
  const running = useRef(false);
  const save = async event => {
    event.preventDefault();
    if (running.current) return;
    const original = store.current.binding;
    if (!original && (!target || !actors.some(actor => actor.actor_id === actorId))) return;
    const operation = original || { sourceLabel: profile.display_name || sourceId,
      actorLabel: actors.find(actor => actor.actor_id === actorId).display_name,
      payload: { request_id: requestId(), subject_id: sourceId, actor_id: actorId, ...target, expected_revision: status.subject_bindings_revision } };
    store.current.binding = operation; setPending(operation);
    running.current = true; setBusy(true); onBusy(true); setError('');
    try {
      const result = checked(await host.sidebar.bindSubject(operation.payload));
      store.current.binding = null; setPending(null);
      notify(`已绑定：${operation.sourceLabel} → ${result.subject_binding?.actor_label || operation.actorLabel}`);
      try { await onSaved(); } catch (failure) { setError('绑定已保存；状态刷新稍后重试。' + sidebarError(failure)); }
    } catch (failure) {
      if (settingWasRejected(failure)) { store.current.binding = null; setPending(null); }
      setError(sidebarError(failure));
    } finally { running.current = false; setBusy(false); onBusy(false); }
  };
  const block = !target ? '请先打开一份故事手札，再将占卜对象关联到本局角色。'
    : state.readOnly ? '当前为只读回看模式，切回进行中的手札后即可绑定。'
      : !state.connected || state.endpoint?.status !== 'ready' || state.loading || state.recovery || state.openFailure ? '手札正在连接中，稍候即可绑定。'
        : !actors.length ? '当前手札中暂无可选的队伍角色。' : '';
  return <section className="spirit-binding-settings">
    <h3>占卜对象关联游戏角色</h3>
    <p className="field-note">关联后，占卜解读结果与手动转述可直接带入该角色的下一段剧情。</p>
    <p className="spirit-binding-current">{profile?.display_name || sourceId} → {profile?.binding?.actor_label || '尚未关联本局角色'}</p>
    <form onSubmit={save}>
      <label><span className="label">对应本局角色</span>
        <select aria-label="选择符号回应对应的游戏角色" value={actorId} disabled={busy || Boolean(pending) || Boolean(block)} onChange={event => setActorId(event.target.value)}>
          <option value="">请选择角色…</option>
          {actors.map(actor => <option key={actor.actor_id} value={actor.actor_id}>{actor.display_name || actor.actor_id}</option>)}
        </select>
      </label>
      {block && !pending && <p className="field-note">{block}</p>}
      {pending && <p className="field-note" role="status">上次绑定待确认：{pending.sourceLabel} → {pending.actorLabel}，点击保存继续完成。</p>}
      {error && <p className="field-error" role="alert">{error}</p>}
      <div className="spirit-package-actions">
        <button type="submit" className="button primary" disabled={busy || !host?.sidebar?.bindSubject || !pending && (Boolean(block) || !actorId || !profile || !Number.isSafeInteger(status?.subject_bindings_revision))}>{busy ? '正在保存…' : pending ? '继续完成绑定' : '保存角色关联'}</button>
        <button type="button" className="button ghost" disabled={busy} onClick={() => onSaved().catch(failure => setError(sidebarError(failure)))}>刷新列表</button>
      </div>
    </form>
  </section>;
}

function WordcardPool({ host, sourceId, sourceName, store, onBusy, onSaved, notify }) {
  const [pool, setPool] = useState(() => store.current.wordcards.get(sourceId) || { view: null, cards: [], pending: null });
  const [busy, setBusy] = useState(false), [loading, setLoading] = useState(false), [error, setError] = useState('');
  const running = useRef(false), alive = useRef(true);
  useEffect(() => { alive.current = true; return () => { alive.current = false; }; }, []);
  const update = value => { store.current.wordcards.set(sourceId, value); if (alive.current) setPool(value); };
  const load = async keepDraft => {
    if (running.current || !host?.sidebar?.wordcards) return;
    running.current = true; setLoading(true); onBusy(true); setError('');
    try {
      const value = checked(await host.sidebar.wordcards({ subject_id: sourceId }));
      const prior = store.current.wordcards.get(sourceId);
      update({ view: value, cards: keepDraft && prior ? prior.cards : [...value.cards], pending: prior?.pending || null });
    } catch (failure) { if (alive.current) setError(sidebarError(failure)); }
    finally { running.current = false; if (alive.current) { setLoading(false); onBusy(false); } }
  };
  useEffect(() => {
    if (!pool.view || !pool.pending && JSON.stringify(pool.cards) === JSON.stringify(pool.view.cards)) void load(false);
  }, []);
  const changeCards = cards => update({ ...pool, cards });
  const save = async event => {
    event.preventDefault();
    if (running.current || !pool.view) return;
    const original = store.current.wordcards.get(sourceId) || pool;
    const payload = original.pending || { request_id: requestId(), subject_id: sourceId, expected_revision: original.view.revision, cards: [...original.cards] };
    update({ ...original, pending: payload });
    running.current = true; setBusy(true); onBusy(true); setError('');
    try {
      const result = checked(await host.sidebar.saveWordcards(payload));
      const latest = store.current.wordcards.get(sourceId);
      update({ view: result, cards: JSON.stringify(latest.cards) === JSON.stringify(payload.cards) ? [...result.cards] : latest.cards, pending: null });
      notify(`已保存 ${result.count} 张字卡`);
      try { await onSaved(); } catch (failure) { if (alive.current) setError('字卡已保存；状态刷新稍后重试。' + sidebarError(failure)); }
    } catch (failure) {
      if (settingWasRejected(failure)) update({ ...store.current.wordcards.get(sourceId), pending: null });
      if (alive.current) setError(sidebarError(failure));
    } finally { running.current = false; if (alive.current) { setBusy(false); onBusy(false); } }
  };
  const issue = pool.cards.length < 3 ? '至少需要三张字卡。' : pool.cards.some(card => !card.trim()) ? '请填好空白字卡，或将其移除。'
    : new Set(pool.cards).size !== pool.cards.length ? '存在重复字卡，请修改或移除重复项。' : '';
  const dirty = pool.view && JSON.stringify(pool.cards) !== JSON.stringify(pool.view.cards);
  return <section className="spirit-wordcard-settings">
    <h3>{sourceName || sourceId} 的专属字卡池</h3>
    <p className="field-note">每格代表一张字卡，保存后下次抽取字卡即生效。</p>
    {loading && <p role="status">正在读取字卡…</p>}
    {pool.view && <form onSubmit={save}>
      <p className="field-note">共 {pool.cards.length} 张 · {({ profile: '默认字卡库', personal: '自定义字卡库', unconfigured: '未配置' })[pool.view.origin] || pool.view.origin}{dirty ? ' · 有未保存修改' : ''}</p>
      <div className="spirit-wordcard-list">{pool.cards.map((card, index) => <div className="spirit-wordcard-row" key={index}><label><span>字卡 {index + 1}</span><textarea aria-label={`字卡 ${index + 1}`} value={card} disabled={busy || loading || Boolean(pool.pending) || pool.view.editable === false} onChange={event => changeCards(pool.cards.map((value, position) => position === index ? event.target.value : value))} /></label><button type="button" className="text-button" disabled={busy || loading || Boolean(pool.pending) || pool.view.editable === false} onClick={() => changeCards(pool.cards.filter((_, position) => position !== index))}>移除</button></div>)}</div>
      <button type="button" className="button small" disabled={busy || loading || Boolean(pool.pending) || pool.view.editable === false} onClick={() => changeCards([...pool.cards, ''])}>添加一张字卡</button>
      {issue && !pool.pending && <p className="field-note">{issue}</p>}
      {pool.pending && <p className="field-note" role="status">上次保存尚待确认，点击下方按钮继续完成。</p>}
      <div className="spirit-package-actions">
        <button type="submit" className="button primary" disabled={busy || loading || !host?.sidebar?.saveWordcards || pool.view.editable === false || !pool.pending && (Boolean(issue) || !dirty)}>{busy ? '正在保存…' : pool.pending ? '继续完成保存' : '保存字卡池'}</button>
        <button type="button" className="button ghost" disabled={busy || loading || Boolean(pool.pending)} onClick={() => load(true)}>重新读取（保留草稿）</button>
      </div>
    </form>}
    {!pool.view && !loading && <button type="button" className="button" onClick={() => load(false)}>重新读取字卡</button>}
    {error && <p className="field-error" role="alert">{error}</p>}
  </section>;
}

export function SpiritSettings({ host, status, state, subject, drafts, initialSection = 'overview', Modal, onClose, onChanged, notify, onOpenModels }) {
  const [current, setCurrent] = useState(status);
  const localStore = useRef({ binding: null, wordcards: new Map() });
  const store = drafts || localStore;
  const profiles = (current?.response_subjects || []).filter(row => row.source_kind === 'configured_profile');
  const wantedSource = subject?.draw_subject_id || subject?.subject_id;
  const [sourceId, setSourceId] = useState(store.current.binding?.payload.subject_id || profiles.find(row => row.subject_id === wantedSource)?.subject_id || profiles[0]?.subject_id || '');
  const [section, setSection] = useState(initialSection);
  const [subscriptions, setSubscriptions] = useState(() => Object.fromEntries(['method', 'meanings'].map(name => [name, {
    enabled: packagesOf(status)[name]?.subscription?.enabled === true,
    ref: packagesOf(status)[name]?.subscription?.ref || (name === 'method' ? 'master' : 'main'),
  }])));
  const [meaningEnabled, setMeaningEnabled] = useState(() => meaningsEnabled(status));
  const [rollback, setRollback] = useState({});
  const [busy, setBusy] = useState('');
  const [error, setError] = useState('');
  const running = useRef(false);
  useEffect(() => { if (status) setCurrent(status); }, [status]);
  const packs = packagesOf(current);
  const hasMeanings = meaningsInstalled(packs.meanings);
  const savedMeaningEnabled = meaningsEnabled(current);
  useEffect(() => { setMeaningEnabled(savedMeaningEnabled); }, [hasMeanings, savedMeaningEnabled]);
  const refresh = async () => {
    const value = checked(await host.sidebar.status()); setCurrent(value); onChanged(value); return value;
  };
  const act = async (name, action, success) => {
    if (running.current) return;
    running.current = true; setBusy(name); setError('');
    try { const result = checked(await action()); if (result?.cancelled) return; await refresh(); if (success) notify(success); }
    catch (failure) { setError(sidebarError(failure)); }
    finally { running.current = false; setBusy(''); }
  };
  const selectDirectory = kind => act(`local-${kind}`, async () => {
    const chosen = checked(await host.sidebar.chooseDirectory(kind));
    if (chosen.cancelled) return chosen;
    return kind === 'profile' ? host.sidebar.settings({ sources: { profile_dir: chosen.directory } })
      : host.sidebar.packagesInstall({ package: kind, directory: chosen.directory });
  }, kind === 'profile' ? '专属资料目录已连接' : kind === 'meanings' ? '本地牌意包已安装' : '本地资料包已启用');
  const saveSubscriptions = event => {
    event.preventDefault();
    return act('subscriptions', () => host.sidebar.packagesConfig({ ...(hasMeanings ? { meanings_enabled: meaningEnabled } : {}), packages: subscriptions }), '解读资料设置已保存');
  };
  const copyRepository = async url => {
    try { checked(await host.clipboard.writeText(url)); notify('已复制公开仓链接'); }
    catch (failure) { setError(sidebarError(failure)); }
  };
  return <Modal title="占卜对象、字卡与解读设置" subtitle="管理角色关联、专属字卡池与 AI 解读资料包。" wide onClose={() => { if (!busy) onClose(); }}>
    <div className="spirit-settings">
      <nav className="spirit-settings-tabs" aria-label="同伴回应设置">
        <button type="button" aria-current={section === 'binding' ? 'page' : undefined} disabled={!!busy} onClick={() => setSection('binding')}>角色关联</button>
        <button type="button" aria-current={section === 'wordcards' ? 'page' : undefined} disabled={!!busy} onClick={() => setSection('wordcards')}>字卡池</button>
        <button type="button" aria-current={section === 'overview' ? 'page' : undefined} disabled={!!busy} onClick={() => setSection('overview')}>解读模型与资料</button>
      </nav>
      {section !== 'overview' && <label><span className="label">占卜资料对象</span><select aria-label="选择要设置的符号资料对象" value={sourceId} disabled={!!busy || Boolean(store.current.binding)} onChange={event => setSourceId(event.target.value)}>{profiles.map(row => <option key={row.subject_id} value={row.subject_id}>{row.display_name || row.subject_id}</option>)}</select></label>}
      {section === 'binding' && (sourceId ? <SubjectBinding key={sourceId} host={host} status={current} state={state} subject={subject} sourceId={sourceId} store={store} onBusy={value => setBusy(value ? 'binding' : '')} onSaved={refresh} notify={notify} /> : <p className="field-note">尚未连接占卜对象资料，请先前往“解读模型与资料”选择目录。</p>)}
      {section === 'wordcards' && (sourceId ? <WordcardPool key={sourceId} host={host} sourceId={sourceId} sourceName={profiles.find(row => row.subject_id === sourceId)?.display_name} store={store} onBusy={value => setBusy(value ? 'wordcards' : '')} onSaved={refresh} notify={notify} /> : <p className="field-note">尚未连接占卜对象资料，请先前往“解读模型与资料”选择目录。</p>)}
      {section === 'overview' && <>
        {onOpenModels ? <section><h3>AI 解读模型连接</h3><p className="field-note">在主设置的“独立解读”用途中配置接口地址、模型与密钥。</p><button type="button" className="button" disabled={!!busy} onClick={onOpenModels}>前往配置解读模型</button></section> : <SpiritConnectionPanel host={host} disabled={!!busy} onSaved={refresh} notify={notify} />}
        <section>
          <h3>专属占卜资料目录</h3>
          <p className="field-note">{current?.channel?.detail || current?.channel?.error || (current?.channel?.state === 'HELD' ? '资料校验正常，可随时抽取。' : '选择本地专属占卜资料文件夹。')}</p>
          <p className="spirit-source-path">{current?.settings?.sources?.profile_dir || '尚未选择专属资料目录'}</p>
          <button type="button" className="button small" disabled={!!busy} onClick={() => selectDirectory('profile')}>选择资料目录…</button>
        </section>
        <form onSubmit={saveSubscriptions}>
          <h3>解读方法与牌意包</h3>
          {['method', 'meanings'].map(name => {
            const pack = packs[name], active = activeOf(pack), prior = (pack?.versions || []).filter(version => version.digest !== active.digest);
            const isMeanings = name === 'meanings';
            const repository = publicRepository(name, pack);
            const repositoryUrl = `https://github.com/${repository}`;
            const canCopyRepository = Boolean(host?.clipboard?.writeText);
            return <article className="spirit-package" key={name} data-package={name}>
              <header><h4>{isMeanings ? '大阿卡纳牌意扩展包（可选）' : 'Anchor-check 解读方法包'}</h4><span className="spirit-package-version">{isMeanings && !hasMeanings ? '未安装 · 当前使用内置公共基础牌库' : active.version || '待读取'}</span></header>
              <p className="field-note">{isMeanings ? '提供 22 张大阿卡纳的扩展牌意。未安装时，78 张塔罗、奇迹牌、易经与字卡池仍可正常抽取和解读。' : '提供场域称重、跨符号核对与奇迹扩展规则。'}</p>
              <p className="spirit-source-path"><a href={repositoryUrl} target="_blank" rel="noreferrer"
                onClick={canCopyRepository ? event => { event.preventDefault(); return copyRepository(repositoryUrl); } : undefined}>
                {repository}{canCopyRepository && ' · 复制链接'}
              </a></p>
              {isMeanings && <label className="spirit-check"><input type="checkbox" aria-label="启用 Kico 牌意包" checked={hasMeanings && meaningEnabled} disabled={!!busy || !hasMeanings} onChange={event => setMeaningEnabled(event.target.checked)} /><span>启用 Kico 大阿卡纳牌意包 <small>{hasMeanings ? '解读抽到大阿卡纳时自动附带作者牌意' : '安装后可启用'}</small></span></label>}
              <div className="spirit-package-actions">
                <button type="button" className="button small ghost" disabled={!!busy} onClick={() => selectDirectory(name)}>{isMeanings ? '从本地目录安装' : '从本地文件夹载入…'}</button>
                {(isMeanings || pack?.subscription?.enabled) && <button type="button" className="button small" disabled={!!busy}
                  onClick={() => act(`update-${name}`, () => host.sidebar.packagesUpdate({ package: name, request_id: requestId() }), isMeanings && !hasMeanings ? '牌意扩展包已安装' : '已检查公开仓更新')}>
                  {busy === `update-${name}` ? (isMeanings && !hasMeanings ? '正在安装…' : '正在检查更新…') : isMeanings && !hasMeanings ? '从公开仓拉取安装' : '从公开仓检查更新'}
                </button>}
              </div>
              <details className="spirit-package-advanced">
                <summary>GitHub 更新订阅与旧版回退</summary>
                <label className="spirit-check"><input type="checkbox" aria-label={`${name === 'method' ? '方法包' : '牌意包'} GitHub 订阅`} checked={subscriptions[name].enabled} disabled={!!busy} onChange={event => setSubscriptions(value => ({ ...value, [name]: { ...value[name], enabled: event.target.checked } }))} /><span>启用 GitHub 订阅</span></label>
                <label className="spirit-ref-label"><span>跟随分支或标签</span><input aria-label={`${name === 'method' ? '方法包' : '牌意包'}订阅版本`} value={subscriptions[name].ref} disabled={!!busy || !subscriptions[name].enabled} onChange={event => setSubscriptions(value => ({ ...value, [name]: { ...value[name], ref: event.target.value } }))} /></label>
                {prior.length > 0 && <div className="spirit-rollback"><label><span className="label">回退到历史版本</span><select aria-label={`${name === 'method' ? '方法包' : '牌意包'}回退版本`} value={rollback[name] || prior[0].digest} disabled={!!busy} onChange={event => setRollback(value => ({ ...value, [name]: event.target.value }))}>{prior.map(version => <option value={version.digest} key={version.digest}>{version.version}</option>)}</select></label>
                  <button type="button" className="button small" disabled={!!busy} onClick={() => act(`rollback-${name}`, () => host.sidebar.packagesRollback({ package: name, version_id: rollback[name] || prior[0].digest, request_id: requestId() }), '已恢复所选资料版本')}>恢复此版本</button></div>}
              </details>
            </article>;
          })}
          <button type="submit" className="button primary" disabled={!!busy}>{busy === 'subscriptions' ? '正在保存…' : '保存资料设置'}</button>
        </form>
      </>}
      {error && <p className="field-error" role="alert">{error}</p>}
      <div className="dialog-actions"><button type="button" className="button" onClick={onClose} disabled={!!busy}>完成</button></div>
    </div>
  </Modal>;
}
