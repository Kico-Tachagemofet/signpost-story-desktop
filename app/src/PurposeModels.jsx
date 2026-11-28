import React, { useEffect, useRef, useState } from 'react';
import { buildPurposeSettings, directorProbeNote, isCliProvider, isHttpProvider, providerDefinitions, providerDraftConfig, purposeDefinitions, rolesUsing, supportsHttpEffort, usesAdc } from './settings.js';
import { ModelRecommendation } from './SetupPurposeEditor.jsx';
import { ModelConnectionFields } from './ModelConnectionFields.jsx';
import { publicProbeOutcome } from './model-connection.js';
import { ModelPurposePicker, PurposeIntro } from './ModelPurposePicker.jsx';
import { messagesServiceNeedsAddress, probeExecutionNote, probeStartBlock, savedPurposeMatches, serviceDraftPatch, serviceForDraft, shortModelError, vertexAuthModes } from './model-ui.js';
import { compactConnectionStatus, publicModelDiagnostics, probeCancelledBeforeSend } from './compact-model-state.js';
import { messagesDraftFields } from './messages-parameters.js';
import { roleDraftParameters, savedReasoningEffort } from './setup-model.js';

const id = prefix => `${prefix}-${globalThis.crypto?.randomUUID?.() || `${Date.now()}-${Math.random().toString(36).slice(2)}`}`;
const messageFor = failure => failure?.detail || failure?.publicDetail || failure?.message || '这次操作尚未确认，请查询原记录。';

export function PurposeModels({ settings, host, disabled = false, secretReceipt, onSaved, onSettingsReceipt, onSecretReceipt, onBusy, initialPurpose = 'beat', purposeRequest = 0, diagnosticsOnly = false, fixedPurpose = false, compact = false, probeDisabledReason = '', onSaveDraft, saveDraftLabel = '保存草稿', onManageKeys, keyMetadata, onDirtyChange }) {
  const [purpose, setPurpose] = useState(initialPurpose), [providerId, setProviderId] = useState('__new__');
  const [kind, setKind] = useState('claude_cli'), [model, setModel] = useState(''), [url, setUrl] = useState('');
  const [options, setOptions] = useState({});
  const [service, setService] = useState(undefined), [pendingPurpose, setPendingPurpose] = useState(null);
  const loadedPurpose = useRef(null);
  const [descriptionState, setDescriptionState] = useState('loading');
  const descriptionRevision = useRef(0);
  const [maxOutputTokens, setMaxOutputTokens] = useState('');
  const [messages, setMessages] = useState(() => messagesDraftFields());
  const [reasoningEffort, setReasoningEffort] = useState(''), [clearUnsupportedCli, setClearUnsupportedCli] = useState(false);
  const [keyName, setKeyName] = useState(''), [keyStore, setKeyStore] = useState('os_keychain'), [secret, setSecret] = useState('');
  const [dimensions, setDimensions] = useState(256), [inherit, setInherit] = useState(false), [shared, setShared] = useState(false);
  const [names, setNames] = useState([]), [view, setView] = useState(null), [message, setMessage] = useState('');
  const [busy, setBusy] = useState(false), [keyBusy, setKeyBusy] = useState(false), [ticket, setTicket] = useState(null), [probe, setProbe] = useState(null);
  const [dirty, setDirty] = useState(false);
  const [probeCancellation, setProbeCancellation] = useState(null), [probeCancelling, setProbeCancelling] = useState(false), [probeQuerying, setProbeQuerying] = useState(false);
  const cancellationRef = useRef(null), activeProbeId = useRef(null);
  const probeControls = useRef({ querying: false, cancelling: false });
  const [credentialsStale, setCredentialsStale] = useState(false);
  const credentialEpoch = useRef(0), lastCredentialOperation = useRef(secretReceipt?.operation_id);
  const working = useRef(false), generation = useRef(0), probeTicket = useRef(null);
  const refresh = async () => {
    if (!host.models?.describe) { setDescriptionState('failed'); return; }
    const epoch = generation.current, keyEpoch = credentialEpoch.current, revision = ++descriptionRevision.current;
    setDescriptionState('loading');
    try {
      const value = await host.models.describe();
      if (epoch !== generation.current || keyEpoch !== credentialEpoch.current || revision !== descriptionRevision.current) return;
      if (value?.ok === false || !Array.isArray(value?.purposes)) throw new Error('Configuration not available');
      setView(value); setCredentialsStale(false); setDescriptionState('ready');
    } catch { if (epoch === generation.current && revision === descriptionRevision.current) { setDescriptionState('failed'); setMessage('连接状态暂未读到，可以保存修改后再刷新。'); } }
  };
  const inheritedPurpose = purpose === 'memory' ? 'beat' : (purpose === 'director_light' || purpose === 'sidequest_gen') ? 'director' : null;
  const fill = (selected, nextPurpose, saved = settings) => {
    const inherited = nextPurpose === 'memory' ? 'beat' : (nextPurpose === 'director_light' || nextPurpose === 'sidequest_gen') ? 'director' : null;
    const row = saved.providers?.find(p => p.id === selected);
    const role = saved.roles?.[nextPurpose] || (inherited ? saved.roles?.[inherited] : null);
    setProviderId(row?.id || '__new__'); setKind(row?.kind || (['embedding', 'director_probe'].includes(nextPurpose) ? 'openai-compatible' : 'claude_cli')); setService(undefined);
    setModel(row && role?.provider === row.id ? role?.model || '' : '');
    setUrl(row?.base_url || ''); setOptions(row?.options || {});
    setDimensions(role && Object.hasOwn(role, 'dimensions') ? role.dimensions || '' : 256);
    setMaxOutputTokens(row && role?.provider === row.id && Number.isSafeInteger(role.max_output_tokens) && role.max_output_tokens > 0 ? String(role.max_output_tokens) : '');
    setKeyName(row?.key_ref?.store === 'os_keychain' ? row.key_ref.name : ''); setKeyStore('os_keychain');
    setMessages(row && role?.provider === row.id ? messagesDraftFields(role) : messagesDraftFields());
    setReasoningEffort(row && role?.provider === row.id ? savedReasoningEffort(row.kind, role.model, role) : ''); setClearUnsupportedCli(false);
    setSecret(''); setShared(false);
  };
  useEffect(() => {
    const changedPurpose = loadedPurpose.current !== purpose; loadedPurpose.current = purpose;
    if (changedPurpose) {
      generation.current++; probeTicket.current = null; setTicket(null); setProbe(null);
      cancellationRef.current = null; activeProbeId.current = null; setProbeCancellation(null); setProbeCancelling(false); setProbeQuerying(false); setDirty(false);
      probeControls.current = { querying: false, cancelling: false };
    }
    if (settings && (changedPurpose || !dirty)) { setInherit(Boolean(inheritedPurpose && !Object.hasOwn(settings.roles || {}, purpose)));
      fill(settings.roles?.[purpose]?.provider || (inheritedPurpose ? settings.roles?.[inheritedPurpose]?.provider : null), purpose); }
    void refresh();
  }, [settings, purpose]);
  useEffect(() => { let active = true; host.secrets.list().then(rows => { if (active) setNames(Array.isArray(rows) ? rows : []); }).catch(() => {});
    if (secretReceipt?.operation_id && lastCredentialOperation.current !== secretReceipt.operation_id) {
      lastCredentialOperation.current = secretReceipt.operation_id; credentialEpoch.current++; setCredentialsStale(true);
      setProbe(previous => previous ? { ...previous, credentials_match_current: false } : previous);
    }
    void refresh();
    return () => { active = false; }; }, [secretReceipt?.operation_id, secretReceipt?.status, secretReceipt?.usable]);
  useEffect(() => { onDirtyChange?.(dirty); }, [dirty, onDirtyChange]);
  useEffect(() => { if (initialPurpose !== purpose) { if (dirty) setPendingPurpose(initialPurpose); else setPurpose(initialPurpose); } }, [initialPurpose, purposeRequest]);
  useEffect(() => () => { generation.current++; onDirtyChange?.(false); }, []);
  if (!settings) return null;
  const availableKeys = keyMetadata ? keyMetadata.keys.map(row => row.key_id) : names;
  const selected = view?.purposes?.find(row => row.purpose === purpose);
  const oldProbe = probe || (ticket?.purpose === purpose ? null : selected?.latest_probe);
  const proofProbe = oldProbe ? { ...oldProbe,
    configuration_matches_current: oldProbe.configuration_matches_current === true && (!oldProbe._uiConfigurationSha || oldProbe._uiConfigurationSha === selected?.configuration_sha),
    ...(credentialsStale ? { credentials_match_current: false } : {}) } : null;
  const outcome = publicProbeOutcome(oldProbe);
  const diagnostics = publicModelDiagnostics(oldProbe), publicError = diagnostics.provider_error?.message || outcome?.detail;
  const currentTicket = ticket?.purpose === purpose ? ticket : oldProbe ? { request_id: oldProbe.request_id, purpose } : null;
  activeProbeId.current = currentTicket?.request_id || null;
  const kimiSaved = selected?.provider?.kind === 'kimi_cli' || oldProbe?.provider === 'kimi_cli';
  const cancelledBeforeSend = probeCancelledBeforeSend(probeCancellation, currentTicket);
  const unknown = !cancelledBeforeSend && (oldProbe?.delivery?.state === 'outcome_unknown' || Boolean(currentTicket && !oldProbe));
  const others = rolesUsing(settings, providerId).filter(row => row !== purpose);
  const locked = disabled || busy || keyBusy;
  const execute = async action => {
    if (working.current || disabled) return;
    working.current = true; setBusy(true); onBusy?.(true); setMessage('');
    const epoch = generation.current;
    try { await action(epoch); } catch (failure) { if (epoch === generation.current) setMessage(failure?.code === 'MODEL_REQUEST_CANCELLED' && cancellationRef.current?.local_only === true && cancellationRef.current?.model_calls === 0 ? '同步阶段已本地取消，模型调用0，原编号保留。' : messageFor(failure)); }
    finally { working.current = false; setBusy(false); onBusy?.(false); }
  };
  const applyProbe = (result, epoch) => {
    if (epoch !== generation.current) return;
    if (result.ok === false) {
      const error = new Error(result.detail || result.error?.detail || '测试结果尚未确认，请查原请求。');
      error.code = result.code || result.error?.code || (typeof result.error === 'string' ? result.error : undefined); throw error;
    }
    if (!result.probe || result.probe.request_id !== activeProbeId.current) throw new Error('测试结果尚未对应原请求，请查询原测试。');
    setProbe({ ...result.probe, _uiConfigurationSha: result.probe.configuration_sha || currentTicket?.configuration_sha || selected?.configuration_sha });
  };
  const field = (name, value) => {
    setDirty(true);
    if (name === 'providerId') fill(value, purpose);
    else if (name === 'service') {
      const patch = serviceDraftPatch(value); setService(value); setKind(patch.kind); setModel(''); setUrl(patch.url); setOptions(patch.options); setMaxOutputTokens('');
      setMessages(messagesDraftFields()); setReasoningEffort(''); setClearUnsupportedCli(false); setSecret('');
      setKeyName('');
    }
    else if (name === 'kind') {
      setKind(value); setService(undefined); setModel(''); setMaxOutputTokens('');
      setUrl(''); setOptions({}); if (isCliProvider(value)) setKeyName(''); setSecret(''); setMessages(messagesDraftFields());
      setReasoningEffort(''); setClearUnsupportedCli(false);
    } else if (name === 'model') { setModel(value); setMaxOutputTokens(''); setMessages(messagesDraftFields()); setReasoningEffort(''); setClearUnsupportedCli(false); }
    else if (name === 'url') { const previousService = service || serviceForDraft({ kind, url, options }); setUrl(value); if (!options.preset) setService(previousService.startsWith('custom-') ? previousService : undefined); setMaxOutputTokens(''); setMessages(messagesDraftFields()); setReasoningEffort(''); setClearUnsupportedCli(false); }
    else if (name === 'options') { if (options.auth_mode !== value.auth_mode) { setKeyName(''); setSecret(''); } setOptions(value); }
    else if (name === 'keyName') { setKeyName(value); setKeyStore('os_keychain'); setSecret(''); }
    else if (name === 'secret') setSecret(value);
    else if (name === 'maxOutputTokens') setMaxOutputTokens(value);
    else if (name === 'dimensions') setDimensions(value);
    else if (name === 'inherit') { setInherit(value); if (!value) { setMaxOutputTokens(''); setMessages(messagesDraftFields()); setReasoningEffort(''); setClearUnsupportedCli(false); } }
    else if (name === 'reasoningEffort') setReasoningEffort(value);
    else if (name === 'clearUnsupportedCli') { setMaxOutputTokens(''); setMessages(messagesDraftFields()); setClearUnsupportedCli(true); }
    else if (['thinkingMode', 'thinkingBudget', 'thinkingDisplay', 'outputEffort'].includes(name)) setMessages(old => ({ ...old, [name]: value, ...(name === 'thinkingMode' ? { thinkingBudget: '', thinkingDisplay: '' } : {}) }));
  };
  const savePurpose = () => void execute(async () => {
    const current = settings;
    if (!inherit && messagesServiceNeedsAddress(service) && !url.trim()) throw new Error('请填写这家服务的地址。');
    if (!inherit && !isCliProvider(kind) && !usesAdc(kind, options) && current.providers?.find(row => row.id === providerId)?.key_ref?.store === 'env' && !availableKeys.includes(keyName)) throw new Error('请先在软件里保存Key，再保存本用途。');
    if (secret) throw new Error('Key仍有未保存草稿；先保存Key，再保存本用途。');
    const patch = buildPurposeSettings({ settings: current, purpose, providerId, model, dimensions, inherit,
      ...(inherit ? {} : roleDraftParameters({ purpose, kind, model, maxOutputTokens, ...messages, reasoningEffort, clearUnsupportedCli })),
      editMode: shared ? 'shared' : 'private', providerDraft: inherit ? undefined : providerDraftConfig({ kind, url, options, keyName, keyStore }) });
    const operation_id = id('local-purpose'); onSettingsReceipt?.({ operation_id, status: 'unknown' });
    const result = await host.settings.set(patch, { operation_id, expected_settings: current }); onSettingsReceipt?.({ operation_id, status: result.errors ? 'not_started' : 'unknown', ...result });
    if (result.ok === false || result.status !== 'committed' || result.usable === false || !result.settings) throw new Error(result.errors?.map(row => row.reason).join('；') || result.detail || '用途保存尚未确认，请查询原操作。');
    setDescriptionState('loading'); setDirty(false); fill(result.settings.roles?.[purpose]?.provider, purpose, result.settings); onSaved?.(result.settings); void refresh(); setMessage(result.synced === false ? '已保存，引擎同步待完成。' : '已保存。可以测试这份连接。');
  });
  const connection = { purpose, inherit, providerId, kind, service, model, url, options, keyName, secret, dimensions, dirty, maxOutputTokens, ...messages, reasoningEffort, clearUnsupportedCli,
    projectHint: selected?.provider?.id === providerId && selected?.provider?.key_ref?.name === keyName ? selected.project_id_hint : '',
    legacyEnv: !usesAdc(kind, options) && !availableKeys.includes(keyName) && settings.providers?.find(row => row.id === providerId)?.key_ref?.store === 'env' };
  const configurationMatches = savedPurposeMatches(settings, purpose, selected);
  const waitingForConfiguration = !dirty && !probeDisabledReason && (descriptionState !== 'ready' || !configurationMatches);
  const status = waitingForConfiguration ? { kind: 'incomplete', label: '连接状态待更新', detail: '读回已保存的配置后，再测试连接。' }
    : cancelledBeforeSend && !dirty && !probeDisabledReason ? { kind: 'cancelled', label: '发送前已取消', detail: '同步阶段模型调用0；原编号保留。' }
      : compactConnectionStatus({ selected, probe: proofProbe, dirty: dirty || Boolean(probeDisabledReason), pending: Boolean(currentTicket && !oldProbe) && !cancelledBeforeSend });
  const testBlocked = probeStartBlock({ disabled, busy: busy || keyBusy, querying: probeQuerying, cancelling: probeCancelling, dirty, draftReason: probeDisabledReason || (descriptionState === 'ready' ? configurationMatches ? '' : '保存的配置还未从引擎读回，请刷新连接状态。' : descriptionState === 'loading' ? '正在读取已保存连接的状态…' : '先刷新连接状态，再测试。'), selected, hasProbe: Boolean(host.models?.probe), localRecovery: oldProbe?.local_recovery, running: oldProbe?.running === true });
  const testSaved = () => {
    if (working.current || probeControls.current.querying || probeControls.current.cancelling || testBlocked) return;
    const next = { request_id: id('probe'), purpose, configuration_sha: selected.configuration_sha };
    cancellationRef.current = null; setProbeCancellation(null); activeProbeId.current = next.request_id;
    probeTicket.current = next; setTicket(next); setProbe(null);
    void execute(async epoch => applyProbe(await host.models.probe(next), epoch));
  };
  const queryKimiProbe = async () => {
    if (!currentTicket || probeControls.current.querying || !host.models?.probeStatus) return;
    const controls = probeControls.current; controls.querying = true;
    const request_id = currentTicket.request_id, epoch = generation.current; setProbeQuerying(true);
    try { const result = await host.models.probeStatus({ request_id }); if (epoch === generation.current && activeProbeId.current === request_id) applyProbe(result, epoch); }
    catch (failure) { if (epoch === generation.current && activeProbeId.current === request_id) setMessage(messageFor(failure)); }
    finally { controls.querying = false; if (epoch === generation.current) setProbeQuerying(false); }
  };
  const cancelKimiProbe = async () => {
    if (!currentTicket || probeControls.current.cancelling || !host.models?.cancelProbe) return;
    const controls = probeControls.current; controls.cancelling = true;
    const request_id = currentTicket.request_id, epoch = generation.current; setProbeCancelling(true);
    try {
      const result = await host.models.cancelProbe({ request_id });
      if (epoch !== generation.current || activeProbeId.current !== request_id) return;
      if (result?.ok === false || result?.request_id !== request_id) throw new Error(result?.detail || '取消请求尚未确认，保留原测试查询。');
      cancellationRef.current = result; setProbeCancellation(result);
      if (result.probe) applyProbe({ ok: true, probe: result.probe }, epoch);
      setMessage(result.local_only === true && result.model_calls === 0 ? '同步阶段已本地取消，模型调用0。' : result.running || result.cancellation_requested ? '已请求取消，请查询原测试的最终结果。' : '当前没有可取消的本机任务；原结果仍以查询为准。');
    } catch (failure) { if (epoch === generation.current && activeProbeId.current === request_id) setMessage(messageFor(failure)); }
    finally { controls.cancelling = false; if (epoch === generation.current) setProbeCancelling(false); }
  };
  const diagnosticsUI = <>
<div className="compact-model-actions">
      {onSaveDraft ? <button type="button" className="button" disabled={locked} onClick={() => void onSaveDraft()}>{saveDraftLabel}</button>
        : !diagnosticsOnly && <button type="button" className="button" disabled={locked} onClick={savePurpose}>保存连接</button>}
      <button type="button" className="button" disabled={Boolean(testBlocked)} title={testBlocked || '测试当前已保存连接'} onClick={testSaved}>测试连接</button>
      {(descriptionState === 'failed' || descriptionState === 'ready' && !configurationMatches) && <button type="button" className="text-button" disabled={locked} onClick={() => void refresh()}>刷新连接状态</button>}
      {currentTicket && <button type="button" className="text-button" disabled={kimiSaved ? probeQuerying : locked} onClick={() => kimiSaved ? void queryKimiProbe() : void execute(async epoch => applyProbe(await host.models.probeStatus({ request_id: currentTicket.request_id }), epoch))}>查询原测试</button>}
      {kimiSaved && currentTicket && unknown && <button type="button" className="text-button" disabled={probeCancelling || !host.models?.cancelProbe} onClick={() => void cancelKimiProbe()}>请求取消CLI测试</button>}
      {oldProbe?.local_recovery && <button type="button" className="text-button" disabled={locked} onClick={() => void execute(async epoch => applyProbe(await host.models.recoverProbe({ request_id: oldProbe.request_id, expected_material_sha256: oldProbe.local_recovery.material_sha256 }), epoch))}>仅收好原测试记录</button>}
      <span className="field-note">会调用模型</span>
    </div>
    <div className={'compact-probe-status ' + status.kind} role="status"><strong>{status.label}</strong><span>{probeDisabledReason || status.detail}</span></div>
    {outcome?.failed && <p className="field-error" role="alert">{publicError || shortModelError(oldProbe)}</p>}
    {purpose === 'director_probe' && selected?.state === 'ready' && configurationMatches && descriptionState === 'ready' && <p className="field-note">已保存探针策略：{probeExecutionNote(selected.provider?.kind, selected.reasoning_effort, selected.probe_execution)}</p>}
    {testBlocked && <p className="field-note">{testBlocked}</p>}
    {selected?.runtime_consumer === 'configuration_only' && <p className="field-note">此用途目前只保存配置，故事运行服务尚未接入。</p>}
    <details className="compact-model-diagnostics"><summary>连接与测试详情</summary>
      {publicError && <p className="field-error">{publicError}</p>}
      <div className="compact-diagnostic-actions"><button type="button" className="text-button" disabled={locked} onClick={() => void refresh()}>读取有效配置</button>
        {!diagnosticsOnly && <button type="button" className="text-button" disabled={locked || dirty} onClick={() => void execute(async () => { onSaved?.(await host.settings.get()); setMessage('已刷新保存设置。'); })}>刷新已保存设置</button>}</div>
      {selected && <dl className="connection-summary">
        <dt>用途</dt><dd>{purposeDefinitions[purpose]}{selected.mode === 'inherited' ? ' · 沿用' + (purposeDefinitions[selected.effective_role] || selected.effective_role) : ''}</dd>
        <dt>协议／连接</dt><dd>{providerDefinitions[selected.provider?.kind]?.label || selected.provider?.kind || '尚未配置'} · {selected.provider?.id || '尚未配置'}</dd>
        <dt>地址</dt><dd>{selected.provider?.base_url || (selected.provider?.kind === 'google_vertex' ? '自动使用 Vertex 地址' : selected.provider?.kind === 'claude_cli' ? '本机 CLI 配置（登录或自定义服务）' : isCliProvider(selected.provider?.kind) ? '本机登录' : '尚未配置')}</dd>
        {selected.provider?.kind === 'google_vertex' && <><dt>Vertex 认证</dt><dd>{vertexAuthModes[selected.provider.options?.auth_mode || 'api_key']}</dd>
          <dt>Project / Location</dt><dd>{selected.provider.options?.project_id || selected.project_id_hint || '未指定'} · {selected.provider.options?.location || 'global'}</dd></>}
        <dt>型号</dt><dd>{selected.model || (selected.provider?.kind === 'kimi_cli' ? '本次ACP会话当前型号' : selected.provider?.kind === 'codex_cli' ? '受限进程内置默认' : isCliProvider(selected.provider?.kind) ? '命令行默认' : '尚未配置')}</dd>
        {selected.provider?.kind === 'kimi_cli' && <><dt>CLI思考档位</dt><dd>{selected.reasoning_effort || '未指定，使用CLI当前档'}</dd><dt>能力来源</dt><dd>会话动态选项；无应用输出上限，不使用Messages思考对象</dd></>}
        {selected.provider?.kind === 'codex_cli' && <><dt>Codex思考档位</dt><dd>{selected.reasoning_effort || '未指定，使用CLI默认'}</dd></>}
        {isHttpProvider(selected.provider?.kind) && purpose !== 'embedding' && <><dt>输出参数</dt><dd>{selected.max_output_tokens == null ? '空白省略' : selected.max_output_tokens}</dd></>}
        {supportsHttpEffort(selected.provider?.kind) && purpose !== 'embedding' && <><dt>思考档位</dt><dd>{selected.reasoning_effort || selected.output_config?.effort || '使用服务默认'}</dd></>}
        <dt>{usesAdc(selected.provider?.kind, selected.provider?.options) ? '本机 ADC' : 'Key 引用'}</dt><dd>{usesAdc(selected.provider?.kind, selected.provider?.options) ? '' : (selected.provider?.key_ref?.name || '无') + ' · '}{({ present: '已读到', missing: '凭据不可用', not_required: '无需Key', unavailable: '配置未就绪' })[selected.credentials] || '尚未确认'}</dd>
      </dl>}
      {selected?.issues?.map(row => <p className="field-error" key={row.code}>{row.detail}</p>)}
      {outcome && <dl className="connection-summary"><dt>请求型号</dt><dd>{outcome.requested_model || '原记录未报告'}</dd><dt>服务报告型号</dt><dd>{outcome.reported_model || '服务未报告'}</dd>
        {oldProbe.observed_dimensions ? <><dt>实际向量维度</dt><dd>{oldProbe.observed_dimensions}</dd></> : null}<dt>用量</dt><dd>{outcome.usage ? JSON.stringify(outcome.usage) : '未知；不据此判断连接成功'}</dd></dl>}
      {currentTicket && <p>原测试编号：<code>{currentTicket.request_id}</code></p>}
      {oldProbe && <><p className="field-note">{diagnostics.request_summary ? '以下仅为实际请求结构摘要，不含正文或认证值。' : '原记录没有保存请求结构摘要。'}</p><pre>{JSON.stringify(diagnostics, null, 2)}</pre></>}
      {purpose === 'director_probe' && <p className="field-note">{directorProbeNote}</p>}
      {!diagnosticsOnly && <ModelRecommendation purpose={purpose} />}
      <p className="field-note">保存与读取型号不调用模型。测试仅用合成短句；向量用途会调用实际向量接口。</p>
    </details>
    {message && <p className="compact-model-message" role="status">{message}</p>}
  </>;
  return <section className={'settings-form compact-purpose-models' + (diagnosticsOnly ? ' diagnostics-only' : '')} aria-label="按用途选择模型">
    {!fixedPurpose && <ModelPurposePicker value={purpose} disabled={locked} onChange={value => { if (value === purpose) return; if (dirty) setPendingPurpose(value); else setPurpose(value); }} />}
    {pendingPurpose && <div className="settings-draft-notice" role="alert"><p>当前用途有未保存修改。</p><button type="button" className="button" onClick={() => { setDirty(false); setPurpose(pendingPurpose); setPendingPurpose(null); }}>放弃修改并切换</button><button type="button" className="button" onClick={() => setPendingPurpose(null)}>继续编辑</button></div>}
    {!fixedPurpose && <PurposeIntro purpose={purpose} />}
    {!diagnosticsOnly && <>
      {inheritedPurpose && <label>模型来源<select aria-label={`${purpose}模型来源`} value={inherit ? 'inherit' : 'own'} disabled={locked} onChange={event => field('inherit', event.target.value === 'inherit')}><option value="inherit">沿用{purposeDefinitions[inheritedPurpose]}</option><option value="own">独立选择连接和模型</option></select></label>}
      <ModelConnectionFields settings={settings} host={host} draft={connection} names={names} disabled={locked} credentialRevision={secretReceipt?.operation_id || ''}
        modelInputLabel="用途模型" onChange={field} onManageKeys={onManageKeys} keyMetadata={keyMetadata}
        onBusy={value => { setKeyBusy(value); onBusy?.(value); }} onSecretReceipt={onSecretReceipt} footer={diagnosticsUI}>
        {others.length > 0 && <label className="compact-shared-choice"><input type="checkbox" checked={shared} disabled={locked} onChange={event => { setDirty(true); setShared(event.target.checked); }} />同时更新共用此连接的用途（{others.map(value => purposeDefinitions[value]).join('、')}）</label>}
      </ModelConnectionFields>
    </>}
    {diagnosticsOnly && diagnosticsUI}
  </section>;
}
