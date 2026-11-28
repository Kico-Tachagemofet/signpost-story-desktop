import { keyDisplayName } from './key-manager.js';
import React, { useEffect, useId, useRef, useState } from 'react';
import { PurposeModels } from './PurposeModels.jsx';
import { SetupPurposeEditor } from './SetupPurposeEditor.jsx';
import { createStepDraft, hasStepChanges, refreshStepDraft, setupSteps, styleDescriptions, updateRoleDraft } from './setup-model.js';
import { saveSetupDraft } from './setup-save.js';
import { isCliProvider, purposeDefinitions, readVoiceCatalog } from './settings.js';

const errorText = error => error?.detail || error?.message || '本步尚未保存，请核对原保存状态。';
const modeLabel = mode => ({ off: '关闭', on: '按需启用', shadow: '影子（高级旧模式）', pre_beat: '拍前指导（高级旧模式）' })[mode] || mode;
const purposeOrder = ['beat', 'director', 'director_light', 'memory', 'embedding', 'director_probe', 'speech_translation', 'reading'];
const cachedVoices = speech => { try { return readVoiceCatalog({ speech }, globalThis.localStorage); } catch { return []; } };

function StepIntro({ title, children, effect, calls }) {
  return <div className="setup-intro"><h3>{title}</h3><p>{effect}</p><details><summary>使用说明</summary><div>{children}</div><p>{calls}</p></details></div>;
}

function OptionalSetupPanel({ title, description, open, onToggle, children }) {
  const id = useId(), [visited, setVisited] = useState(open);
  return <section className="setup-optional product-optional"><button type="button" className="setup-panel-toggle" aria-expanded={open} aria-controls={id} onClick={() => { setVisited(true); onToggle(!open); }}><span><strong>{title}</strong><small>{description}</small></span><span aria-hidden="true">{open ? '−' : '+'}</span></button>
    {(open || visited) && <div id={id} hidden={!open} className="setup-panel-content">{children}</div>}
  </section>;
}

function SavedSummary({ settings, effective, receipt, state }) {
  return <div className="setup-summary">
    <h3>已保存的设置</h3>
    <p>{receipt?.synced === false ? '设置已保存在本机，正在等待同步到引擎。' : '这里列出本机保存的设置和最近读到的引擎状态。'}</p>
    <dl className="setup-status-summary"><dt>本机导演开关</dt><dd>{modeLabel(settings.director?.mode || 'off')}</dd>
      <dt>引擎导演状态</dt><dd>{state.director ? modeLabel(state.director.mode) : '尚未读回'}</dd>
      <dt>本机正文探针开关</dt><dd>{settings.director?.probe?.enabled ? '开启' : '关闭'}</dd>
      <dt>引擎探针状态</dt><dd>{state.director?.probe ? state.director.probe.enabled ? '开启' : '关闭' : '尚未读回'}</dd>
      <dt>文风</dt><dd>场景化与文风预设{['default', 'sultan'].includes(settings.rules?.narrative_style) ? ' · 已识别旧设置' : ''}</dd>
      <dt>朗读／自动播放／旁白</dt><dd>{[settings.speech?.enabled ? '朗读开' : '朗读关', settings.speech?.autoplay ? '自动播放开' : '自动播放关', settings.speech?.narration ? '旁白开' : '旁白关'].join(' · ')}</dd>
    </dl>
    {settings.speech?.enabled && !settings.speech?.voices?.default && <p className="field-note">朗读尚未选择默认声音。请在高级声音设置明确读取声音列表并选择；保存开关不等于可以合成。</p>}
    {settings.speech?.narration && !settings.roles?.speech_translation && <p className="field-note">旁白尚未配置独立翻译用途，向导不会自动借用演员。</p>}
    <details><summary>各用途的连接状态</summary><div className="setup-purpose-summary">{purposeOrder.map(purpose => {
      const row = effective?.purposes?.find(item => item.purpose === purpose);
      const upstream = purpose === 'memory' ? 'beat' : purpose === 'director_light' ? 'director' : null;
      const inherited = upstream && !settings.roles?.[purpose];
      const role = settings.roles?.[purpose] || (inherited ? settings.roles?.[upstream] : null);
      const kind = settings.providers?.find(provider => provider.id === role?.provider)?.kind;
      return <article key={purpose}><h4>{purposeDefinitions[purpose]}</h4>
        <p>本机：{inherited ? `沿用${purposeDefinitions[upstream]}` : role ? '独立用途' : '未独立配置'}{role ? ` · ${role.provider} · ${role.model || (kind === 'codex_cli' ? '受限进程内置默认' : 'CLI默认')}` : ''}</p>
        <p>引擎：{!row ? '尚未读回' : row.state !== 'ready' ? '尚待配置' : `${row.mode === 'inherited' ? `沿用${purposeDefinitions[row.effective_role] || row.effective_role}` : row.mode === 'default' ? row.provider?.kind === 'codex_cli' ? '受限进程内置默认' : '自身CLI默认' : '独立用途'} · ${row.model || (row.provider?.kind === 'codex_cli' ? '受限进程内置默认' : 'CLI默认')}`}
          {row && ` · ${({ present: '已读到软件Key', missing: 'Key不可用', not_required: '无需Key', unavailable: '配置未就绪' })[row.credentials] || 'Key状态未知'}`}</p>
        {row?.issues?.map(issue => <p className="field-error" key={issue.code}>{issue.detail}</p>)}
        {row?.latest_probe && <small>{row.latest_probe.probe_ok && row.latest_probe.configuration_matches_current && row.latest_probe.credentials_match_current ? '原单用途测试与引擎当前配置一致。' : '原测试不能证明当前配置可用；保留原编号可查询。'}</small>}
      </article>;
    })}</div></details>
    <p className="field-note">保存模型不等于开启相应功能；未填写输出参数时请求省略，没有默认应用上限。配置可用不代表已经验证文游效果。</p>
  </div>;
}

export function SetupWizard({ settings, host, client, state, disabled, settingsReceipt, secretReceipt, onSaved, onSettingsReceipt, onSecretReceipt, onBusy, onAdvanced, onDone, onOpenStylePresets, onManageKeys, keyMetadata, onDirtyChange }) {
  const [stepIndex, setStepIndex] = useState(0), [names, setNames] = useState([]);
  const [drafts, setDrafts] = useState(() => Object.fromEntries(setupSteps.map(([key]) => [key, createStepDraft(settings, key)])));
  const [busy, setBusy] = useState(false), [message, setMessage] = useState(''), [effective, setEffective] = useState(null);
  const [expanded, setExpanded] = useState({ embedding: false, probe: false, voice: false, reading: false });
  const [directorPurpose, setDirectorPurpose] = useState('director');
  const togglePanel = (key, open) => setExpanded(old => ({ ...old, [key]: open }));
  const active = useRef(true), working = useRef(false), descriptionGeneration = useRef(0);
  const pendingKeys = useRef(new Map());
  const [step] = setupSteps[stepIndex], draft = drafts[step], locked = disabled || busy;
  const refresh = async () => {
    const generation = ++descriptionGeneration.current;
    try { const result = await host.models?.describe?.(); if (active.current && generation === descriptionGeneration.current && result?.ok !== false) setEffective(result || null); }
    catch { if (active.current && generation === descriptionGeneration.current) setMessage('有效用途尚未读回；本机保存仍可核对，请稍后明确刷新。'); }
  };
  useEffect(() => { active.current = true; host.secrets.list().then(value => { if (active.current) setNames(Array.isArray(value) ? value : []); }).catch(() => {});
    return () => { active.current = false; descriptionGeneration.current++; }; }, [host]);
  useEffect(() => { void refresh(); }, [settings]);
  useEffect(() => { setDrafts(old => Object.fromEntries(setupSteps.map(([key]) => [key, refreshStepDraft(settings, key, old[key], names)]))); }, [settings]);
  useEffect(() => {
    const pending = pendingKeys.current.get(secretReceipt?.operation_id);
    if (!pending || secretReceipt.status !== 'committed' || secretReceipt.usable === false) return;
    pendingKeys.current.delete(secretReceipt.operation_id);
    setNames(old => [...new Set([...old, pending.name])]);
    setDrafts(old => ({ ...old, [pending.step]: pending.purpose === 'voice'
      ? { ...old[pending.step], speechSecret: '', speech: { ...old[pending.step].speech, key_ref: { store: 'os_keychain', name: pending.name } }, speechChanged: true }
      : { ...old[pending.step], roles: { ...old[pending.step].roles, [pending.purpose]: { ...old[pending.step].roles[pending.purpose], secret: '', keyName: pending.name, legacyEnv: false } } } }));
  }, [secretReceipt]);
  const userDirty = Object.values(drafts).some(value => Object.values(value.roles || {}).some(role => role.changed || role.secret) || value.modeChanged || value.probeChanged || value.speechChanged || value.speechSecret || value.performanceChanged);
  useEffect(() => { onDirtyChange?.(userDirty); }, [userDirty, onDirtyChange]);
  useEffect(() => () => onDirtyChange?.(false), []);
  const update = change => setDrafts(old => ({ ...old, [step]: typeof change === 'function' ? change(old[step]) : { ...old[step], ...change } }));
  const roleField = (purpose, field, value) => update(old => ({ ...old, roles: { ...old.roles,
    [purpose]: updateRoleDraft(settings, old.roles[purpose], field, value, names) } }));
  const editor = (purpose, props = {}) => <SetupPurposeEditor key={purpose} settings={settings} host={host} draft={draft.roles[purpose]} names={names} disabled={locked}
    onChange={(field, value) => roleField(purpose, field, value)} onManageKeys={onManageKeys} keyMetadata={keyMetadata} credentialRevision={secretReceipt?.operation_id || ''} {...props}>
      <PurposeModels key={`test-${purpose}`} settings={settings} host={host} initialPurpose={purpose} fixedPurpose compact diagnosticsOnly disabled={locked}
        secretReceipt={secretReceipt} onBusy={onBusy} onSaved={onSaved} onSettingsReceipt={onSettingsReceipt} onSecretReceipt={onSecretReceipt}
        onSaveDraft={() => save(false)} saveDraftLabel="保存修改"
        probeDisabledReason={hasStepChanges(settings, step, draft) ? '先保存本步修改，再测试这份连接。' : ''} />
    </SetupPurposeEditor>;
  const resetStep = () => { update(createStepDraft(settings, step, names)); setMessage('只取消了本步未保存草稿；已保存设置保持原样。'); };
  const next = () => setStepIndex(index => Math.min(setupSteps.length - 1, index + 1));
  const secretPending = (purpose, name, operation_id) => pendingKeys.current.set(operation_id, { purpose, name, step });
  const secretCommitted = (purpose, ref) => {
    if (!active.current) return;
    for (const [key, value] of pendingKeys.current) if (value.purpose === purpose && value.name === ref.name) pendingKeys.current.delete(key);
    setNames(old => [...new Set([...old, ref.name])]);
    setDrafts(old => ({ ...old, [step]: purpose === 'voice'
      ? { ...old[step], speechSecret: '', speech: { ...old[step].speech, key_ref: ref }, speechChanged: true }
      : { ...old[step], roles: { ...old[step].roles, [purpose]: { ...old[step].roles[purpose], secret: '', keyName: ref.name, legacyEnv: false } } } }));
  };
  const save = async (advance = true) => {
    if (working.current || locked) return;
    working.current = true; setBusy(true); onBusy?.(true); setMessage('');
    let lastSaved = settings;
    try {
      const value = await saveSetupDraft({ host, client, settings, step, draft,
        onSettingsReceipt, onSecretReceipt, onSaved: saved => { lastSaved = saved; onSaved?.(saved); },
        onSecretPending: secretPending, onSecretCommitted: secretCommitted });
      if (!active.current) return;
      setDrafts(old => Object.fromEntries(setupSteps.map(([key]) => [key,
        key === step || !hasStepChanges(settings, key, old[key]) ? createStepDraft(value, key, names) : old[key]])));
      setMessage('本步已保存，可在本步明确测试连接；功能开关与引擎实际状态请分别核对。'); if (advance) next();
    } catch (failure) {
      if (active.current) {
        if (lastSaved !== settings) setDrafts(old => ({ ...old, [step]: { ...createStepDraft(lastSaved, step, names),
          ...(step === 'director' ? { mode: draft.mode, modeChanged: draft.mode !== lastSaved.director?.mode } : {}),
          ...(step === 'extras' ? { panels: draft.panels, probeEnabled: draft.probeEnabled, probeChanged: draft.probeEnabled !== lastSaved.director?.probe?.enabled } : {}) } }));
        setMessage(errorText(failure));
      }
    } finally { working.current = false; if (active.current) { setBusy(false); onBusy?.(false); } }
  };
  const voiceField = change => update(old => ({ ...old, speech: { ...old.speech, ...change }, speechChanged: true }));
  const voiceRows = step === 'extras' && !draft.speechSecret ? cachedVoices(draft.speech) : [];
  return <section className="setup-wizard" aria-label="分步设置向导">
    <p className="setup-lead">先连上故事正文，就可以开始。其他功能按需要配置；修改后点保存。</p>
    <nav className="setup-steps" aria-label="设置步骤">{setupSteps.map(([key, label], index) => <button type="button" key={key} disabled={locked} aria-current={index === stepIndex ? 'step' : undefined} onClick={() => { setStepIndex(index); setMessage(''); }}><span>{index + 1}</span>{label}</button>)}</nav>
    <div className="setup-step-body" key={step}>
      {step === 'actor' && <><StepIntro title="1 · 先让演员连上" effect="这份连接实际生成正文。最简单是沿用已经可用的演员。" calls="填写和保存不调用模型；明确单用途连接测试可能计费。">
        <p>选择你已有的CLI或HTTP接口，在软件内填写地址、Key和模型。不从系统环境变量找连接。</p></StepIntro>{editor('beat', { title: '正文演员' })}</>}
      {step === 'director' && <><StepIntro title="2 · 要不要按需导演" effect="局部问题先交轻指导；需要扩大判断时才交主导演，不是每拍固定调用两次。" calls="启用后按实际请求增加指导调用与等待；保存连接和切换开关本身不发起导演任务。">
        <p>最简单的一组是主导演一份连接，轻指导沿用它。它们不会自动借用演员。</p></StepIntro>
        <label className="setup-mode">本机导演模式<select aria-label="向导导演模式" disabled={locked || state.readOnly} value={draft.mode} onChange={event => update({ mode: event.target.value, modeChanged: true })}>
          <option value="off">关闭 · 先按原流程玩</option><option value="on">按需启用 · 有请求时处理</option>
          {!['off', 'on'].includes(draft.mode) && <option value={draft.mode}>{modeLabel(draft.mode)} · 保留现有值</option>}
        </select></label>
        <p className="field-note">先在第5步关闭正文探针，才能关闭按需导演。旧模式可在“导演与检查”设置中查看。</p>
        <nav className="panel-tabs" aria-label="选择导演用途">{[['director', '主导演'], ['director_light', '轻指导']].map(([key, label]) => <button type="button" key={key} disabled={locked} aria-pressed={directorPurpose === key} onClick={() => setDirectorPurpose(key)}>{label}</button>)}</nav>
        {editor(directorPurpose, { title: directorPurpose === 'director' ? '主导演' : '轻指导', ...(directorPurpose === 'director_light' ? { inheritanceLabel: '沿用主导演' } : {}) })}
        <p className="field-note">主动讨论从手札右侧的“导演”聊天窗进入。</p>
      </>}
      {step === 'style' && <><StepIntro title="3 · 场景化与文风预设" effect="统一用预设与场景块组织后续表达，已提交正文和规则结果保持原样。" calls="保存、查看与启用预设不调用模型；不会自动付费重规划。">
        <p>写法统一从场景化路径进入；不再独立切换旧默认或苏丹整包。</p></StepIntro>
        <details className="style-explanation"><summary>当前文风规则</summary><p>{styleDescriptions.modular}</p></details>
        <p className="field-note">本机保存的导演模式：{modeLabel(settings.director?.mode || 'off')}。场景化不会替你开启导演，也不等于已经取得有效选块。预设的保存与启用分开，旧版本指导不读取latest偷换。</p>
        {onOpenStylePresets && <><button type="button" className="button" disabled={locked} onClick={onOpenStylePresets}>编辑文风与场景写法</button><p className="field-note">会打开创作中的编辑器；离开前可选择继续编辑或放弃未保存修改。预设的保存与启用分别操作。</p></>}
      </>}
      {step === 'memory' && <><StepIntro title="4 · 记忆与查资料" effect="整理模型保存原文中的事实与条件；向量接口支持语义查找，两者分开配置。" calls="已有记忆流程及明确的资料处理可能调用模型；本步不处理历史、不自动重建索引。">
        <p>通常可先让记忆沿用演员；演员使用Codex CLI时，本批记忆需另选已支持连接。选继承只改变模型来源，不是自动整理开关。</p></StepIntro>
        {editor('memory', { inheritanceLabel: '记忆整理沿用演员' })}
        <OptionalSetupPanel title="记忆插件 · Embedding 模型配置" description="把文字转为向量，用来检索相关记忆。" open={expanded.embedding} onToggle={open => togglePanel('embedding', open)}>{editor('embedding')}</OptionalSetupPanel>
        <p className="field-note">这里没有新增自动整理开关。原有本局记忆修复、历史资料和人物知情仍从“创作 → 资料与记忆”进入。</p>
      </>}
      {step === 'extras' && <><StepIntro title="5 · 只展开你需要的增强" effect="检查、声音与独立解读分别配置，不影响未调整的功能。" calls="正文探针、翻译、声音合成和独立解读各有自己的实际调用。此处不会测试全部或自动试听。">
        <p>展开查看或调整；功能开关单独设置，保存后生效。</p></StepIntro>
        <OptionalSetupPanel title="正文探针" description="提交正文后检查，把需要处理的问题交给导演。" open={expanded.probe} onToggle={open => togglePanel('probe', open)}><p>开启后增加一次检查调用。需要独立 HTTP 连接，并先开启按需导演。</p>
          {editor('director_probe')}
          <label className="setup-check"><input type="checkbox" aria-label="向导正文探针开关" disabled={locked || state.readOnly} checked={draft.probeEnabled} onChange={event => update({ probeEnabled: event.target.checked, probeChanged: true })} role="switch" />启用正文探针</label>
          <p className="field-note">检查使用引擎的探针策略，保存模型连接后还需单独开启探针。</p>
        </OptionalSetupPanel>
        <OptionalSetupPanel title="朗读与旁白" description="用 ElevenLabs 朗读台词，也可播放旁白。" open={expanded.voice} onToggle={open => togglePanel('voice', open)}><p>台词与旁白分别朗读；旁白缺英文时，播放阶段先调用旁白翻译模型。</p>
          <div className="setup-switches">{[['enabled', '启用朗读'], ['autoplay', '自动播放新一拍'], ['narration', '启用旁白']].map(([key, label]) => <label className="setup-check" key={key}><input type="checkbox" checked={draft.speech[key]} disabled={locked} onChange={event => voiceField({ [key]: event.target.checked })} />{label}</label>)}</div>
          <div className="compact-key-summary"><span>ElevenLabs Key · {draft.speech.key_ref?.store === 'env' ? '旧引用需重填' : keyDisplayName(keyMetadata, draft.speech.key_ref?.name) || '未选择'}</span><button type="button" className="text-button" disabled={locked || !onManageKeys} onClick={() => onManageKeys({ selectedId: draft.speech.key_ref?.name, onSelect: keyId => update(old => ({ ...old, speech: { ...old.speech, key_ref: { store: 'os_keychain', name: keyId } }, speechSecret: '', speechChanged: true })) })}>选择／管理Key</button></div>
          <label>默认声音（已有缓存）<select disabled={locked || Boolean(draft.speechSecret)} value={draft.speech.voices.default || ''} onChange={event => voiceField({ voices: { ...draft.speech.voices, default: event.target.value } })}><option value="">稍后明确选择</option>
            {draft.speech.voices.default && !voiceRows.some(row => row.voice_id === draft.speech.voices.default) && <option value={draft.speech.voices.default}>已保存声音 · {draft.speech.voices.default}</option>}
            {voiceRows.map(row => <option value={row.voice_id} key={row.voice_id}>{row.name}</option>)}
          </select></label><p className="field-note">向导不联网读取声音。新账号或新Key保存后，到高级声音设置明确读取列表、分配声音与试听；现有声音分配保持，是否可用以该服务实际返回为准。</p>
          {editor('speech_translation', { title: '旁白翻译 · 独立模型' })}
          <label className="setup-check"><input type="checkbox" disabled={locked} checked={draft.performance} onChange={event => update({ performance: event.target.checked, performanceChanged: true })} />让演员为英文台词附加声音标签</label>
          <button type="button" className="text-button" disabled={locked} onClick={() => onAdvanced('voice')}>到高级声音设置（这里未保存的草稿暂留）</button>
        </OptionalSetupPanel>
        <OptionalSetupPanel title="独立解读" description="在同伴回应中，结合符号与资料生成解读。" open={expanded.reading} onToggle={open => togglePanel('reading', open)}><p>主动发起独立解读时使用。解读方法、牌意与通道资料仍在“解读与资料”中管理。</p>{editor('reading')}</OptionalSetupPanel>
      </>}
      {step === 'summary' && <><SavedSummary settings={settings} effective={effective} receipt={settingsReceipt} state={state} />
        <button type="button" className="text-button" disabled={locked} onClick={() => void refresh()}>重新读取引擎有效用途（不调用模型）</button>
        <details className="setup-diagnostic"><summary>测试已保存的连接</summary><PurposeModels settings={settings} host={host} diagnosticsOnly secretReceipt={secretReceipt} disabled={locked} onBusy={onBusy} onSettingsReceipt={onSettingsReceipt} onSecretReceipt={onSecretReceipt} onSaved={onSaved} /></details>
        <p className="field-note">场景规划、按需事件仍是配置占位，自动背团尚未接入；支线生成（单盲暗匣）已在底部操作栏与高级模型设置中启用，默认沿用主导演连接。</p>
      </>}
    </div>
    {message && <p className="setup-message" role="status">{message}</p>}
    <div className="setup-actions">
      {stepIndex > 0 && <button type="button" className="button" disabled={locked} onClick={() => setStepIndex(index => index - 1)}>上一步</button>}
      {step !== 'summary' && <><button type="button" className="text-button" disabled={locked} onClick={resetStep}>放弃本步修改</button><button type="button" className="button" disabled={locked} onClick={() => { update(createStepDraft(settings, step, names)); setMessage('已跳过；原设置没有改变。'); next(); }}>跳过</button>
        <button type="button" className="button" disabled={locked} onClick={() => void save(false)}>保存修改</button>
        <button type="button" className="button primary" disabled={locked} onClick={() => void save()}>{busy ? '正在保存本步…' : '保存并继续'}</button></>}
      {step === 'summary' && <button type="button" className="button primary" disabled={locked} onClick={onDone}>回到手札</button>}
    </div>
    <button type="button" className="text-button setup-advanced-link" disabled={locked} onClick={() => onAdvanced('models')}>直接选择模型与连接</button>
  </section>;
}
