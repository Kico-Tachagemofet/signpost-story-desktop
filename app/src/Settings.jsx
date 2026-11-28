import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { KeyManager } from './KeyManager.jsx';
import { checkedKeyMetadata, createKeyPayload, keyDisplayName, keyReceipt, keyWritePending } from './key-manager.js';
import { normalizedTranslation } from './settings.js';
import { checked, sidebarError } from './sidebar.js';
import { PurposeModels } from './PurposeModels.jsx';
import { VoiceSettings } from './VoiceSettings.jsx';
import { LocalSaveNotice } from './LocalSaveNotice.jsx';
import { SetupWizard } from './SetupWizard.jsx';
import { DirectorSettings } from './DirectorSettings.jsx';
import { createDraftLeaveGate } from './draft-leave.js';
import { PromptToolboxManager } from './PromptToolboxManager.jsx';
import { ExtensionManager } from './ExtensionManager.jsx';
import { LanAccessSettings } from './LanAccessSettings.jsx';

const useMemoSafe = typeof useMemo === 'function' ? useMemo : fn => fn();
const useCallbackSafe = typeof useCallback === 'function' ? useCallback : fn => fn;
const VoiceSettingsPanel = typeof VoiceSettings === 'function' ? VoiceSettings : () => null;
const LocalSavePanel = typeof LocalSaveNotice === 'function' ? LocalSaveNotice : null;
const PurposeModelsPanel = typeof PurposeModels === 'function' ? PurposeModels : () => null;
const SetupWizardPanel = typeof SetupWizard === 'function' ? SetupWizard : () => null;
const DirectorSettingsPanel = typeof DirectorSettings === 'function' ? DirectorSettings : () => null;
const ExtensionManagerPanel = typeof ExtensionManager === 'function' ? ExtensionManager : () => null;
const LanAccessSettingsPanel = typeof LanAccessSettings === 'function' ? LanAccessSettings : () => null;
const KeyManagerModal = typeof KeyManager === 'function' ? KeyManager : () => null;
const checkKeysMeta = typeof checkedKeyMetadata === 'function' ? checkedKeyMetadata : value => value;
const isKeyWritePending = typeof keyWritePending === 'function' ? keyWritePending : () => false;
const makeKeyPayload = typeof createKeyPayload === 'function' ? createKeyPayload : (keyId, value, opId) => ({ operation_id: opId, name: keyId, value });
const getKeyDisplayName = typeof keyDisplayName === 'function' ? keyDisplayName : (metadata, keyId) => metadata?.keys?.find(row => row.key_id === keyId)?.display_name || keyId;
const makeKeyReceipt = typeof keyReceipt === 'function' ? keyReceipt : (result, opId, scope) => ({ operation_id: opId, scope, status: result?.status || 'unknown' });
const normTranslation = typeof normalizedTranslation === 'function' ? normalizedTranslation : s => ({
  key_ref: s?.translation?.key_ref || null,
  monthly_char_limit: Number.isInteger(s?.translation?.monthly_char_limit) ? s.translation.monthly_char_limit : 450000,
});
const makeLeaveGate = typeof createDraftLeaveGate === 'function' ? createDraftLeaveGate : () => ({ request: async () => true, decide() {}, dispose() {} });
const makeUuid = () => globalThis.crypto?.randomUUID?.() || `${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
const operationId = prefix => `${prefix}-${makeUuid()}`;
const unsettled = receipt => Boolean(receipt && (['unknown', 'pending', 'conflict', 'save_pending'].includes(receipt.status) || receipt.cleanup_pending || receipt.usable === false));

export function NarratorStatus({ state }) {
  const narrator = state.endpoint.status === 'ready' ? state.endpoint.health?.narrator : null;
  const adapter = narrator?.adapter;
  const adapterName = adapter === 'codex_cli' ? 'Codex CLI（本机登录）' : adapter === 'claude_cli' ? 'Claude Code 命令行' : adapter === 'fake' ? '固定回复'
    : adapter === 'unavailable' ? '当前未配置可用连接' : adapter || '尚未就绪';
  return <><dt>叙述接口</dt><dd>{adapterName}</dd><dt>当前模型</dt><dd>{narrator?.model || (adapter === 'codex_cli' ? '受限进程内置默认（服务未报告型号）' : adapter === 'claude_cli' ? '命令行默认' : '尚未报告')}</dd></>;
}

function SaveReceipt({ title, receipt, api, onChange, onRecovered, disabled = false, onManage }) {
  const [busy, setBusy] = useState(false), [error, setError] = useState('');
  if (!receipt?.operation_id || receipt.status === 'idle') return null;
  const perform = async recover => {
    if (busy) return;
    setBusy(true); setError('');
    try {
      const value = await api[recover ? 'recoverSave' : 'saveStatus']({ operation_id: receipt.operation_id, ...(receipt.scope ? { scope: receipt.scope } : {}) });
      onChange({ ...value, ...(receipt.scope ? { scope: receipt.scope } : {}) });
      if (recover && value.status === 'committed' && value.usable !== false) await onRecovered?.();
      if (value.ok === false) setError('这次本地保存仍待确认，请保留原操作并查询。');
    } catch { setError('暂未查回原保存结果，原操作编号仍保留。'); }
    finally { setBusy(false); }
  };
  const label = receipt.status === 'committed' ? receipt.usable === false ? '已写入本机，仍待重新载入' : receipt.synced === false ? '已保存在本机，引擎同步待完成' : '已保存在本机'
    : receipt.status === 'not_started' ? '这次保存没有开始' : receipt.status === 'superseded' ? '已有更新的保存' : '原保存结果仍待确认';
  return <section className="local-save-receipt" aria-label={`${title}保存状态`}>
    <p role="status">{title} · {label}。</p>
    {api?.saveStatus && <button type="button" className="text-button" disabled={disabled || busy} onClick={() => void perform(false)}>查询原保存</button>}
    {api?.recoverSave && (unsettled(receipt) || receipt.usable === false) && (onManage ? <button type="button" className="button small" disabled={disabled || busy} onClick={onManage}>到Key管理核对并补完</button> : <button type="button" className="button small" disabled={disabled || busy} onClick={() => void perform(true)}>补完这次本地保存</button>)}
    {error && <p role="alert">{error}</p>}
  </section>;
}

export function NarrativeStyleSettings({ client, host, state, requestOptions = [], notify, disabled = false, onDirtyChange, registerCloseGuard }) {
  const [style, setStyle] = useState('default'), [saving, setSaving] = useState(false), [message, setMessage] = useState(''), [loaded, setLoaded] = useState(false);
  useEffect(() => {
    if (!host?.settings?.get || typeof PromptToolboxManager === 'function' && !host) return;
    let active = true;
    host.settings.get().then(saved => { if (!active) return; checked(saved); setStyle(saved.rules?.narrative_style || 'default'); setLoaded(true); }).catch(failure => { if (active) setMessage(sidebarError(failure)); });
    return () => { active = false; };
  }, [host]);
  if (typeof PromptToolboxManager === 'function' && !host) {
    return <section className="creation-style style-preset-integration">
      <PromptToolboxManager client={client} state={state || client.getSnapshot()} requestOptions={requestOptions} disabled={disabled} onDirtyChange={onDirtyChange} registerCloseGuard={registerCloseGuard} notify={notify} />
    </section>;
  }
  const submit = async event => {
    event?.preventDefault(); if (saving || !host?.settings) return;
    setSaving(true); setMessage('');
    try {
      const current = checked(await host.settings.get());
      const result = await host.settings.set({ rules: { ...current.rules, narrative_style: style } }, { operation_id: operationId('style'), expected_settings: current });
      const committed = result.ok !== false && (!result.status || result.status === 'committed');
      if (!committed) setMessage('文风保存尚未确认，请先查询原保存。');
      else { client?.applySettings?.(result.settings); setMessage(result.synced === false ? '文风已保存在本机，引擎同步待完成。' : '文风已保存。'); notify?.('文风已保存'); }
    } catch (failure) { setMessage(sidebarError(failure)); }
    finally { setSaving(false); }
  };
  return <section className="creation-style style-preset-integration">
    <form onSubmit={submit} className="settings-form" noValidate>
      <label>叙述文风<select aria-label="叙述文风" value={style} disabled={disabled || saving || !loaded} onChange={event => setStyle(event.target.value)}>
        <option value="default">原默认文风</option><option value="sultan">苏丹文风</option><option value="modular">积木预设文风</option>
      </select></label>
      {message && <p role="status">{message}</p>}
      <button type="submit" className="button primary" disabled={disabled || saving || !loaded}>保存文风</button>
    </form>
  </section>;
}

function TranslationSettingsPanel({
  settings,
  host,
  disabled = false,
  onSaved,
  onTranslationSaved,
  onSettingsReceipt,
  onSecretReceipt,
  onLabelReceipt,
  onManageKeys,
  keyMetadata,
  reloadKeys,
  onDirtyChange,
  onBusy,
  notify,
}) {
  const canManageSecrets = Boolean(host?.secrets?.set && !host?.lan?.isRemoteClient);
  const initialCfg = normTranslation(settings);
  const [keyRef, setKeyRef] = useState(() => initialCfg.key_ref);
  const [limitInput, setLimitInput] = useState(() => String(initialCfg.monthly_char_limit));
  const [secret, setSecret] = useState('');
  const [statusInfo, setStatusInfo] = useState(null);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState('');
  const [error, setError] = useState('');
  const alive = useRef(true);
  const baselineRef = useRef(initialCfg);

  const dirty = canManageSecrets && Boolean(
    secret.trim()
    || JSON.stringify(keyRef || null) !== JSON.stringify(baselineRef.current.key_ref || null)
    || limitInput.trim() !== String(baselineRef.current.monthly_char_limit),
  );

  useEffect(() => { onDirtyChange?.(dirty); }, [dirty, onDirtyChange]);
  useEffect(() => () => { alive.current = false; onDirtyChange?.(false); }, []);

  useEffect(() => {
    if (dirty || !settings) return;
    const next = normTranslation(settings);
    baselineRef.current = next;
    setKeyRef(next.key_ref);
    setLimitInput(String(next.monthly_char_limit));
  }, [settings]);

  const refreshStatus = useCallbackSafe(async () => {
    if (typeof host?.sillytavern?.operate !== 'function') return null;
    try {
      const res = await host.sillytavern.operate({ operation: 'translation_status' });
      if (alive.current && res && res.ok !== false) setStatusInfo(res);
      return res;
    } catch {
      return null;
    }
  }, [host]);

  useEffect(() => {
    void refreshStatus();
  }, [refreshStatus, settings?.translation?.key_ref?.name, settings?.translation?.monthly_char_limit]);

  const saveAndMaybeTest = async andTest => {
    if (busy || disabled || !canManageSecrets || !host?.settings?.get || !host?.settings?.set) return;
    const trimmedLimit = limitInput.trim();
    const parsedLimit = Number(trimmedLimit);
    if (trimmedLimit === '' || !Number.isInteger(parsedLimit) || parsedLimit < 0 || parsedLimit > 50000000) {
      setError('月度免费保护上限请填写 0 到 50,000,000 的整数（0 表示不限，推荐 450000）。');
      setMessage('');
      return;
    }
    setBusy(true);
    onBusy?.(true);
    setError('');
    setMessage('');
    try {
      let nextKeyRef = keyRef || null;
      const trimmedSecret = secret.trim();
      const hadNewSecret = Boolean(trimmedSecret);
      if (hadNewSecret) {
        let keyId = 'gtrans-' + makeUuid().slice(0, 8);
        if (keyMetadata?.keys?.some(row => row.key_id === keyId)) {
          keyId = 'gtrans-' + makeUuid().replace(/[^A-Za-z0-9]/g, '').slice(0, 10);
        }
        const keyOpId = 'translation-key-' + makeUuid();
        const keyRes = await host.secrets.set(makeKeyPayload(keyId, trimmedSecret, keyOpId, keyMetadata));
        onSecretReceipt?.(makeKeyReceipt(keyRes, keyOpId, 'keys'));
        if (keyRes?.ok === false || (keyRes?.status && keyRes.status !== 'committed') || keyRes?.usable === false) {
          throw new Error(keyRes?.detail || keyRes?.error?.detail || 'API Key 写入本机保险箱尚未确认，请核对下方密钥保存状态。');
        }
        if (typeof host.secrets?.rename === 'function') {
          try {
            const labelOpId = 'translation-label-' + makeUuid();
            const labelRes = await host.secrets.rename({
              operation_id: labelOpId,
              key_id: keyId,
              display_name: 'Google Cloud 翻译',
              expected_display_name: keyId,
            });
            if (labelRes?.operation_id || labelRes?.status) {
              onLabelReceipt?.({ ...makeKeyReceipt(labelRes, labelOpId, 'labels'), scope: 'labels' });
            }
          } catch { /* 显示名为尽力设置，不阻塞主密钥保存 */ }
        }
        nextKeyRef = { store: 'os_keychain', name: keyId };
      }

      const current = checked(await host.settings.get());
      const settingsOpId = operationId('translation');
      onSettingsReceipt?.({ operation_id: settingsOpId, status: 'unknown' });
      const nextTranslation = { key_ref: nextKeyRef, monthly_char_limit: parsedLimit };
      const patch = current.providers
        ? { ...current, translation: nextTranslation }
        : { translation: nextTranslation };
      const result = await host.settings.set(patch, { operation_id: settingsOpId, expected_settings: current });
      const committed = result?.ok !== false && (!result?.status || result.status === 'committed');
      onSettingsReceipt?.({
        operation_id: settingsOpId,
        status: committed ? 'committed' : result?.errors ? 'not_started' : 'unknown',
        ...result,
      });
      if (!committed) {
        throw new Error((result?.errors || []).map(item => item.reason).join('；') || result?.detail || '翻译设置保存尚未确认。');
      }
      const saved = result.settings || { ...current, translation: nextTranslation };
      baselineRef.current = normTranslation(saved);
      onSaved?.(saved);
      onTranslationSaved?.(saved);
      if (alive.current) {
        setKeyRef(nextKeyRef);
        setLimitInput(String(parsedLimit));
        setSecret('');
      }
      if (hadNewSecret) await reloadKeys?.().catch(() => {});
      await refreshStatus();

      if (andTest) {
        if (typeof host?.sillytavern?.operate !== 'function') {
          throw new Error('设置已保存，但当前未连接小剧场服务，暂无法发起测试。');
        }
        const testRes = await host.sillytavern.operate({ operation: 'translation_test' });
        if (!alive.current) return;
        if (!testRes || testRes.ok === false) {
          setError(testRes?.error?.detail || testRes?.detail || '设置已保存，但连接测试未通过，请核对 API Key 与网络。');
          return;
        }
        setStatusInfo(prev => ({
          ...(prev || {}),
          configured: true,
          year_month: testRes.year_month || prev?.year_month || '',
          used_chars: Number.isFinite(testRes.used_chars) ? testRes.used_chars : (prev?.used_chars || 0),
          monthly_char_limit: Number.isInteger(testRes.monthly_char_limit) ? testRes.monthly_char_limit : parsedLimit,
        }));
        const srcSample = testRes.sample_source || 'Hello, traveler.';
        const zhSample = testRes.sample_translation || '';
        setMessage(`✓ 连接成功 · "${srcSample}" → "${zhSample}"`);
        notify?.('Google 翻译连接成功');
      } else if (alive.current) {
        setMessage(result.synced === false ? '翻译设置已保存在本机，引擎同步待完成。' : '翻译设置已保存。');
        notify?.('翻译设置已保存');
      }
    } catch (failure) {
      if (alive.current) setError(sidebarError(failure));
    } finally {
      if (alive.current) {
        setBusy(false);
        onBusy?.(false);
      }
    }
  };

  const locked = disabled || busy;
  const boundName = keyRef?.name ? getKeyDisplayName(keyMetadata, keyRef.name) : '';
  const usedChars = Number.isFinite(statusInfo?.used_chars) ? Number(statusInfo.used_chars) : null;
  const shownLimit = Number.isInteger(statusInfo?.monthly_char_limit)
    ? statusInfo.monthly_char_limit
    : (Number.isInteger(Number(limitInput)) && limitInput.trim() !== '' ? Number(limitInput) : 450000);

  return <section className="settings-form translation-settings-panel" aria-label="翻译与对照">
    <h3>翻译与对照 · Google Cloud Translation v2</h3>
    <p className="field-note">供「小剧场」逐段中英对照与纯译文阅读使用（纯神经机器翻译 NMT，不调用大模型、不改动原存档）。</p>
    <div className="model-saved-summary">
      <div>
        <strong>
          {keyRef?.name
            ? `${boundName === keyRef.name && keyRef.name.startsWith('gtrans-') ? 'Google Cloud 翻译' : boundName} · ••••••••`
            : statusInfo?.configured && statusInfo?.key_source === 'env'
              ? 'Google Cloud 翻译 · 已通过环境变量配置'
              : statusInfo?.configured
                ? 'Google Cloud 翻译 · 已配置就绪'
                : '尚未绑定 Google Cloud 翻译 API Key'}
        </strong>
        {usedChars !== null && (
          <small>
            {shownLimit > 0
              ? `本月已用 ${usedChars.toLocaleString('en-US')} / ${shownLimit.toLocaleString('en-US')} 字符（Google 官方每月前 500,000 字符免费）`
              : `本月已用 ${usedChars.toLocaleString('en-US')} 字符 · 不设软件保护上限（Google 官方每月前 500,000 字符免费）`}
          </small>
        )}
      </div>
      {canManageSecrets && (
        <div className="row wrap">
          {onManageKeys && (
            <button type="button" className="button small" disabled={locked} onClick={() => onManageKeys({
              selectedId: keyRef?.name || '',
              onSelect: selectedId => {
                setKeyRef({ store: 'os_keychain', name: selectedId });
                setError('');
                setMessage('已选择已有 Key，请点击下方保存按钮生效。');
              },
            })}>选择／管理已有Key</button>
          )}
          {keyRef?.name && (
            <button type="button" className="text-button" disabled={locked} onClick={() => {
              setKeyRef(null);
              setError('');
              setMessage('已标记解绑 Key，请点击「仅保存设置」生效。');
            }}>解绑Key</button>
          )}
        </div>
      )}
    </div>

    {canManageSecrets ? (
      <>
        <div className="settings-grid">
          <label className="full">
            Google Cloud Translation API Key
            <input
              type="password"
              aria-label="Google Cloud 翻译 API Key"
              value={secret}
              disabled={locked}
              autoComplete="off"
              placeholder="直接粘贴 AIza... 密钥，点保存自动加密存入本机保险箱"
              onChange={event => { setSecret(event.target.value); setError(''); setMessage(''); }}
            />
            <small>密钥由系统级安全存储加密保存在本机，不会写入明文设置文件或拼接到 URL 参数。</small>
          </label>
          <label className="full">
            月度免费保护上限（字符）
            <input
              type="number"
              min="0"
              max="50000000"
              step="1000"
              aria-label="月度免费保护上限（字符）"
              value={limitInput}
              disabled={locked}
              onChange={event => { setLimitInput(event.target.value); setError(''); setMessage(''); }}
            />
            <small>默认 450,000 字符自动熔断保护避免超额扣费；填 0 表示不限制。</small>
          </label>
        </div>
        {error && <p className="field-error" role="alert">{error}</p>}
        {message && <p className="field-note" role="status">{message}</p>}
        <div className="row wrap">
          <button type="button" className="button primary" disabled={locked || !settings} onClick={() => void saveAndMaybeTest(true)}>
            {busy ? '正在保存…' : '保存并测试连接'}
          </button>
          <button type="button" className="button" disabled={locked || !settings} onClick={() => void saveAndMaybeTest(false)}>
            仅保存设置
          </button>
        </div>
      </>
    ) : (
      <p className="field-note">API 密钥由电脑端加密保管；如需粘贴或更换 Google Cloud 翻译密钥，请在电脑端窗口打开「设置 → 翻译与对照」操作。</p>
    )}
  </section>;
}

export function Settings({ state, client, host, Modal, onClose, notify, audioController, initialPurpose = 'beat', onOpenCreation, onExtensionCatalogChange, onTranslationSaved }) {
  const canManageSecrets = Boolean(host?.secrets?.set && !host?.lan?.isRemoteClient);
  const [section, setSection] = useState(initialPurpose === 'extensions' ? 'extensions' : initialPurpose === 'director-settings' ? 'director' : initialPurpose === 'translation' ? 'translation' : initialPurpose === 'beat' ? 'wizard' : 'models'), [settings, setSettings] = useState(null);
  const [advancedPurpose, setAdvancedPurpose] = useState(initialPurpose === 'director-settings' ? 'director' : initialPurpose);
  const [purposeRequest, setPurposeRequest] = useState(0);
  const showModels = purpose => { setAdvancedPurpose(purpose); setPurposeRequest(value => value + 1); setSection('models'); };
  useEffect(() => { if (initialPurpose === 'translation') setSection('translation'); }, [initialPurpose]);
  const [cap, setCap] = useState('2'), [recent, setRecent] = useState('6');
  const [autoBeginForcedEncounter, setAutoBeginForcedEncounter] = useState(false);
  const [loadError, setLoadError] = useState(''), [draftDirty, setDraftDirty] = useState({}), [leaving, setLeaving] = useState(false);
  const leaveGate = useMemoSafe(() => makeLeaveGate(setLeaving), []);
  const wizardDirty = useCallbackSafe(value => setDraftDirty(old => ({ ...old, wizard: value })), []);
  const modelsDirty = useCallbackSafe(value => setDraftDirty(old => ({ ...old, models: value })), []);
  const directorDirty = useCallbackSafe(value => setDraftDirty(old => ({ ...old, director: value })), []);
  const voiceDirty = useCallbackSafe(value => setDraftDirty(old => ({ ...old, voice: value })), []);
  const translationDirty = useCallbackSafe(value => setDraftDirty(old => ({ ...old, translation: value })), []);
  useEffect(() => () => leaveGate.dispose(), [leaveGate]);
  const [errors, setErrors] = useState([]), [message, setMessage] = useState('');
  const [saving, setSaving] = useState(false), [modelBusy, setModelBusy] = useState(false);
  const [settingsReceipt, setSettingsReceipt] = useState(null), [secretReceipt, setSecretReceipt] = useState(null);
  const [labelReceipt, setLabelReceipt] = useState(null), [keyEditor, setKeyEditor] = useState(null), [keyMetadata, setKeyMetadata] = useState(null), [keyMetadataError, setKeyMetadataError] = useState('');
  const keyGeneration = useRef(0);
  const reloadKeys = useCallbackSafe(async () => {
    const generation = ++keyGeneration.current;
    try {
      if (!host?.secrets?.describe) throw new Error('当前桌面接口尚未提供Key管理。');
      const value = checkKeysMeta(await host.secrets.describe());
      if (generation === keyGeneration.current) { setKeyMetadata(value); setKeyMetadataError(''); }
      return value;
    } catch (error) { if (generation === keyGeneration.current) setKeyMetadataError(error.message || 'Key元数据尚未读到。'); throw error; }
  }, [host]);
  useEffect(() => { void reloadKeys().catch(() => {}); return () => { keyGeneration.current++; }; }, [reloadKeys, secretReceipt?.operation_id, secretReceipt?.status, secretReceipt?.usable, labelReceipt?.operation_id, labelReceipt?.status, labelReceipt?.usable]);
  const openKeys = options => setKeyEditor({ initialId: options?.selectedId || '', initialMode: options?.mode || 'view', onSelect: options?.onSelect });
  const keyReceiptChanged = receipt => (receipt.scope === 'labels' ? setLabelReceipt : setSecretReceipt)(receipt);
  const applySaved = saved => {
    if (!saved) return;
    setSettings(saved); client?.applySettings?.(saved); audioController?.configure(saved);
  };
  const reload = async () => { const saved = checked(await host.settings.get()); applySaved(saved); setLoadError(''); setCap(String(saved.rules?.check_proposal_cap ?? 2)); setRecent(String(saved.rules?.recent_beats ?? 6)); setAutoBeginForcedEncounter(saved.rules?.auto_begin_forced_encounter === true); return saved; };
  useEffect(() => {
    let active = true;
    host.settings.get().then(value => {
      if (!active) return;
      const saved = checked(value); setSettings(saved);
      setCap(String(saved.rules?.check_proposal_cap ?? 2)); setRecent(String(saved.rules?.recent_beats ?? 6));
      setAutoBeginForcedEncounter(saved.rules?.auto_begin_forced_encounter === true);
    }).catch(failure => { if (active) setLoadError(sidebarError(failure)); });
    for (const [api, update] of [[host.settings, setSettingsReceipt], [host.secrets, setSecretReceipt]]) {
      api?.saveStatus?.().then(value => { if (active && value?.operation_id) update(value); }).catch(() => {});
    }
    host.secrets?.saveStatus?.({ scope: 'labels' }).then(value => { if (active && value?.operation_id) setLabelReceipt({ ...value, scope: 'labels' }); }).catch(() => {});
    return () => { active = false; };
  }, [host]);
  const saveRules = async event => {
    event.preventDefault(); if (saving || unsettled(settingsReceipt)) return;
    const validation = [];
    if (!Number.isInteger(Number(cap)) || cap.trim() === '' || Number(cap) < 0 || Number(cap) > 10) validation.push({ field: 'rules.check_proposal_cap', reason: '请输入 0 到 10 的整数。' });
    if (!Number.isInteger(Number(recent)) || recent.trim() === '' || Number(recent) < 1 || Number(recent) > 30) validation.push({ field: 'rules.recent_beats', reason: '请输入 1 到 30 的整数。' });
    setErrors(validation); setMessage(''); if (validation.length) return;
    setSaving(true); const operation_id = operationId('rules');
    try {
      const current = checked(await host.settings.get());
      setSettingsReceipt({ operation_id, status: 'unknown' });
      const patch = current.providers ? { ...current, rules: { ...current.rules, check_proposal_cap: Number(cap), recent_beats: Number(recent), auto_begin_forced_encounter: autoBeginForcedEncounter } }
        : { rules: { ...current.rules, check_proposal_cap: Number(cap), recent_beats: Number(recent), auto_begin_forced_encounter: autoBeginForcedEncounter } };
      const result = await host.settings.set(patch, { operation_id, expected_settings: current });
      const committed = result.ok !== false && (!result.status || result.status === 'committed');
      setSettingsReceipt({ operation_id, status: committed ? 'committed' : result.errors ? 'not_started' : 'unknown', ...result });
      if (!committed) {
        setErrors(result.errors || []);
        setMessage(result.status === 'pending' ? '本次保存仍待写入，可在下方仅补本地文件。' : '规则保存尚未确认，请先查询原保存。');
      } else {
        applySaved(result.settings);
        setMessage(result.synced === false ? '规则已保存在本机，引擎同步待完成。' : '规则已保存。');
        notify?.('规则已保存');
      }
    } catch (failure) { setMessage(sidebarError(failure)); }
    finally { setSaving(false); }
  };
  const locked = saving || modelBusy;
  const pendingSave = unsettled(settingsReceipt) || isKeyWritePending(secretReceipt) || isKeyWritePending(labelReceipt);
  const rulesDirty = Boolean(settings && (cap !== String(settings.rules?.check_proposal_cap ?? 2) || recent !== String(settings.rules?.recent_beats ?? 6) || autoBeginForcedEncounter !== (settings.rules?.auto_begin_forced_encounter === true)));
  const hasDrafts = rulesDirty || Object.values(draftDirty).some(Boolean);
  const beforeClose = () => leaveGate.request(hasDrafts, locked || Boolean(keyEditor));
  const requestClose = async () => { if (await beforeClose()) onClose(); };
  const openCreation = async () => { if (await beforeClose()) onOpenCreation?.(); };
  return <Modal title="设置" subtitle="配置故事使用的模型和可选功能。" onClose={onClose} beforeClose={beforeClose} dismissible={!locked} wide className="settings-dialog product-settings-dialog">
    <nav className="panel-tabs" aria-label="设置分类">{[['wizard', '分步设置'], ['models', '模型与连接'], ['director', '导演与检查'], ['rules', '阅读与规则'], ['voice', '朗读与声音'], ['translation', '翻译与对照'], ['mobile', '手机访问'], ['extensions', '拓展管理']].map(([key, label]) => <button type="button" key={key} disabled={locked} aria-pressed={section === key} onClick={() => { setSection(key); setMessage(''); }}>{label}</button>)}</nav>
    {section !== 'extensions' && section !== 'mobile' && !(section === 'translation' && !canManageSecrets) && <div className="settings-key-manager-entry"><button type="button" className="text-button" disabled={locked || !host?.secrets?.describe} onClick={() => openKeys()}>管理软件Key{keyMetadata ? ' · ' + keyMetadata.keys.length : ''}</button>{keyMetadataError && <span className="field-note">{keyMetadataError}</span>}</div>}
    {!settings && section !== 'extensions' && section !== 'mobile' && !(section === 'translation' && !canManageSecrets) && (loadError ? <div className="settings-load-error" role="alert"><p>设置暂未读到，草稿尚未开始。</p><button type="button" className="button" onClick={() => { setLoadError(''); void reload().catch(failure => setLoadError(sidebarError(failure))); }}>重新读取</button><details><summary>查看原因</summary><p>{loadError}</p></details></div> : <p role="status">正在读取设置…</p>)}
    {settings && <div hidden={section !== 'wizard'}><SetupWizardPanel settings={settings} host={host} client={client} state={state}
      disabled={locked || pendingSave} settingsReceipt={settingsReceipt} secretReceipt={secretReceipt} onSaved={applySaved} onSettingsReceipt={setSettingsReceipt} onSecretReceipt={setSecretReceipt} onBusy={setModelBusy}
      onOpenStylePresets={openCreation} onDirtyChange={wizardDirty} onManageKeys={openKeys} keyMetadata={keyMetadata}
      onAdvanced={(target, purpose = advancedPurpose) => { if (target === 'models') showModels(purpose); else setSection(target); }} onDone={() => void requestClose()} /></div>}
    {settings && <div hidden={section !== 'models'}>
      <p className="field-note">先选要配置的用途，再选择连接与模型。</p>
      <PurposeModelsPanel settings={settings} host={host} initialPurpose={advancedPurpose} purposeRequest={purposeRequest} disabled={locked || pendingSave} secretReceipt={secretReceipt} onSaved={applySaved} onSettingsReceipt={setSettingsReceipt} onSecretReceipt={setSecretReceipt} onBusy={setModelBusy} onManageKeys={openKeys} keyMetadata={keyMetadata} onDirtyChange={modelsDirty} />
      <details className="running-narrator"><summary>引擎当前报告的叙述连接</summary><dl className="info-list"><NarratorStatus state={state} /></dl></details>
    </div>}
    {settings && <div hidden={section !== 'director'}><DirectorSettingsPanel settings={settings} state={state} client={client} host={host} disabled={locked || pendingSave} onSaved={applySaved} onSettingsReceipt={setSettingsReceipt} onBusy={setModelBusy} onDirtyChange={directorDirty} onModels={showModels} /></div>}
    <div hidden={section !== 'rules'}><form onSubmit={saveRules} className="settings-form" noValidate>
      <h3>阅读与规则</h3><div className="settings-grid">
        <label>每场景提议上限<input type="number" min="0" max="10" step="1" value={cap} disabled={locked} onChange={event => setCap(event.target.value)} /><small>0 到 10，默认 2。</small></label>
        <label>最近拍数<input type="number" min="1" max="30" step="1" value={recent} disabled={locked} onChange={event => setRecent(event.target.value)} /><small>1 到 30，默认 6。</small></label>
        <label className="full style-choice"><input type="checkbox" aria-label="进场自动开强制遭遇" checked={autoBeginForcedEncounter} disabled={locked} onChange={event => setAutoBeginForcedEncounter(event.target.checked)} /><span>进场自动开强制遭遇</span></label>
      </div><p className="field-note">开启后，进入标有“强制”的地点时，第一拍就在战斗中；保存后下一次进场生效。</p>
      {errors.map((error, index) => <p className="field-error" role="alert" key={index}>{error.reason}</p>)}
      <button type="submit" className="button primary" disabled={locked || !settings || unsettled(settingsReceipt)}>保存设置</button>
      {onOpenCreation && <p><button type="button" className="text-button" onClick={() => void openCreation()}>在创作中调整文风</button></p>}
    </form></div>
    {settings && <div hidden={section !== 'voice'}><VoiceSettingsPanel settings={settings} host={host} client={client} controller={audioController} disabled={locked || pendingSave} onSaved={applySaved} onManageKeys={openKeys} keyMetadata={keyMetadata} onDirtyChange={voiceDirty} onBusy={setModelBusy} /></div>}
    {(settings || !canManageSecrets) && <div hidden={section !== 'translation'}><TranslationSettingsPanel settings={settings} host={host} disabled={locked || pendingSave} onSaved={applySaved} onTranslationSaved={onTranslationSaved} onSettingsReceipt={setSettingsReceipt} onSecretReceipt={setSecretReceipt} onLabelReceipt={setLabelReceipt} onManageKeys={openKeys} keyMetadata={keyMetadata} reloadKeys={reloadKeys} onDirtyChange={translationDirty} onBusy={setModelBusy} notify={notify} /></div>}
    {section === 'mobile' && <div className="settings-mobile-pane"><LanAccessSettingsPanel host={host} notify={notify} disabled={locked} /></div>}
    {section === 'extensions' && <div className="settings-extensions-pane"><ExtensionManagerPanel host={host} onChange={onExtensionCatalogChange} /></div>}
    {leaving && <div className="settings-draft-notice" role="alert"><p>还有未保存的修改。继续编辑，或放弃修改后离开。</p><div className="row wrap"><button type="button" className="button primary" autoFocus onClick={() => leaveGate.decide(false)}>继续编辑</button><button type="button" className="button" onClick={() => leaveGate.decide(true)}>放弃修改并离开</button></div></div>}
    {message && <p className="notice" role="status">{message}</p>}
    {LocalSavePanel ? <>
      <LocalSavePanel api={host.settings} label="设置" receipt={settingsReceipt} sync={host.settings?.sync} copyDetails={host.clipboard?.writeText}
        onStatus={value => setSettingsReceipt(prior => !prior || prior.operation_id === value.operation_id ? { ...prior, ...value } : prior)} onSaved={result => applySaved(result.settings)} />
      <LocalSavePanel api={host.secrets} label="密钥" receipt={secretReceipt} copyDetails={host.clipboard?.writeText}
        onStatus={value => setSecretReceipt(prior => !prior || prior.operation_id === value.operation_id ? { ...prior, ...value } : prior)} onSaved={setSecretReceipt} />
    </> : <>
      <SaveReceipt title="设置" receipt={settingsReceipt} api={host.settings} onChange={setSettingsReceipt} onRecovered={reload} disabled={locked} />
      <SaveReceipt title="密钥" receipt={secretReceipt} api={host.secrets} onChange={setSecretReceipt} onRecovered={reload} disabled={locked} onManage={() => openKeys()} />
    </>}
    <SaveReceipt title="Key显示名" receipt={labelReceipt} api={host.secrets} onChange={setLabelReceipt} onRecovered={reloadKeys} disabled={locked} />
    {keyEditor && <KeyManagerModal host={host} Modal={Modal} metadata={keyMetadata} reloadMetadata={reloadKeys} keySaveReceipt={secretReceipt} labelSaveReceipt={labelReceipt}
      onReceipt={keyReceiptChanged} initialId={keyEditor.initialId} initialMode={keyEditor.initialMode} onClose={() => setKeyEditor(null)}
      onSelected={keyEditor.onSelect ? keyId => { keyEditor.onSelect(keyId); setKeyEditor(null); } : undefined} />}
    <div className="dialog-actions">{hasDrafts && <span className="field-note">有未保存修改</span>}<button type="button" className="button primary" disabled={locked} onClick={() => void requestClose()}>完成</button></div>
  </Modal>;
}
