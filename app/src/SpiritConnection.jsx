import React, { useEffect, useRef, useState } from 'react';
import { buildReadingSettings, readingConnection, readingKeyName } from './spirit-connection.js';
import { checked, sidebarError } from './sidebar.js';
import { isCliProvider, isVertexClaude, nativeAnthropicAddress, usesAdc } from './settings.js';
import { projectFromServiceAccount, serviceChoices, serviceDraftPatch, serviceForDraft } from './model-ui.js';
import { VertexFields } from './ModelConnectionFields.jsx';

const ConnectionVertexFields = typeof VertexFields === 'function' ? VertexFields : ({ options = {}, onChange, disabled }) => <>
  <label>认证方式<select value={options.auth_mode || 'api_key'} disabled={disabled} onChange={event => onChange({ ...options, auth_mode: event.target.value })}>
    <option value="api_key">Express API Key</option><option value="sa_json">服务账号 JSON</option><option value="adc">本机 gcloud ADC</option>
  </select></label>
  <label>Project ID<input value={options.project_id || ''} disabled={disabled} onChange={event => onChange({ ...options, project_id: event.target.value })} /></label>
  <label>Location<input value={options.location ?? ''} disabled={disabled} placeholder="global" onChange={event => onChange({ ...options, location: event.target.value })} /></label>
</>;

export function SpiritConnection({ host, disabled, onSaved, notify }) {
  const [draft, setDraft] = useState(() => readingConnection(null));
  const [secret, setSecret] = useState('');
  const [loaded, setLoaded] = useState(false);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState('');
  const running = useRef(false);
  const options = draft.options || {}, adc = usesAdc(draft.kind, options), sa = draft.kind === 'google_vertex' && options.auth_mode === 'sa_json';
  const vertex = draft.kind === 'google_vertex';
  const service = serviceForDraft({ kind: draft.kind, url: draft.baseUrl, options });
  const outputCap = isVertexClaude(draft.kind, draft.model) || nativeAnthropicAddress(draft.kind, draft.baseUrl);
  useEffect(() => {
    let cancelled = false;
    host.settings.get().then(value => { if (!cancelled) { setDraft(readingConnection(checked(value))); setLoaded(true); } })
      .catch(failure => { if (!cancelled) setMessage(sidebarError(failure)); });
    return () => { cancelled = true; };
  }, []);
  const field = (key, value) => setDraft(current => ({ ...current, [key]: value }));
  const selectService = value => {
    const next = serviceDraftPatch(value);
    setDraft(current => ({ ...current, kind: next.kind, options: next.options, baseUrl: next.url, model: '', keyRef: null, maxOutputTokens: '' }));
    setSecret('');
  };
  const selectMode = mode => {
    if (draft.mode === mode) return;
    selectService(mode === 'cli' ? 'claude_cli' : 'custom-openai');
    field('mode', mode);
  };
  const save = async (event, probe = false) => {
    event?.preventDefault();
    if (running.current) return;
    running.current = true; setBusy(true); setMessage('');
    try {
      const settings = checked(await host.settings.get());
      let keyRef = draft.keyRef, next = draft;
      if (sa && secret.trim()) {
        const hint = projectFromServiceAccount(secret);
        if (!options.project_id?.trim() && !hint) throw new Error('这份 JSON 未提供 Project ID，请先填写。');
        if (!options.project_id?.trim()) next = { ...draft, options: { ...options, project_id: hint } };
      }
      // Validate before touching credentials, and use a dedicated key name.
      buildReadingSettings(settings, next);
      if (draft.mode === 'api' && !adc && secret.trim()) {
        const names = await host.secrets.list();
        const name = readingKeyName(settings, Array.isArray(names) ? names : []);
        const result = await host.secrets.set({ name, value: secret.trim().replace(/^\uFEFF/, '') }); setSecret('');
        if (result?.ok !== true || result.status !== 'committed' || result.usable === false) throw new Error('本机密钥保存未完成，解读连接尚未更改。');
        keyRef = { store: 'os_keychain', name };
      }
      const patch = buildReadingSettings(settings, { ...next, keyRef });
      const result = checked(await host.settings.set(patch, { expected_settings: settings }));
      const restored = result.settings || { ...settings, providers: patch.providers, roles: { ...settings.roles, ...patch.roles } };
      setDraft(readingConnection(restored));
      if (result.synced === false) { setMessage('解读连接已保存，引擎恢复后同步。'); return; }
      await onSaved?.();
      if (probe) {
        const description = checked(await host.models.describe());
        const selected = description.purposes?.find(row => row.purpose === 'reading');
        if (selected?.state !== 'ready') throw new Error(selected?.issues?.[0]?.detail || '解读连接尚未就绪。');
        const receipt = checked(await host.models.probe({ request_id: 'reading-probe-' + crypto.randomUUID(), purpose: 'reading', configuration_sha: selected.configuration_sha }));
        if (!receipt.probe?.probe_ok) throw new Error(receipt.probe?.error_detail || '本次解读连接未收到有效回复。');
        setMessage('连接可用');
      } else setMessage('解读连接已单独保存。');
      notify('解读连接已保存');
    } catch (failure) { setSecret(''); setMessage(sidebarError(failure)); }
    finally { running.current = false; setBusy(false); }
  };
  const locked = disabled || busy || !loaded;
  return <section className="spirit-connection"><h3>解符号 Agent 的连接</h3>
    <p className="field-note">这套连接单独保存。修改它不会更换叙述、记忆或朗读使用的模型。</p>
    <form onSubmit={event => save(event)}>
      <fieldset className="spirit-connection-modes" disabled={locked}><legend className="sr-only">解读连接方式</legend>
        <label><input type="radio" name="spirit-connection-mode" value="cli" checked={draft.mode === 'cli'} onChange={() => selectMode('cli')} /><span>本机 CLI <small>沿用本机配置</small></span></label>
        <label><input type="radio" name="spirit-connection-mode" value="api" checked={draft.mode === 'api'} onChange={() => selectMode('api')} /><span>模型 API <small>单独配置服务、模型与认证</small></span></label>
      </fieldset>
      {draft.mode === 'api' && <div className="spirit-settings-grid">
        <label><span className="label">服务</span><select aria-label="解读 API 类型" value={service} disabled={locked} onChange={event => selectService(event.target.value)}>
          {Object.entries(serviceChoices).filter(([, row]) => !isCliProvider(row.kind)).map(([id, row]) => <option value={id} key={id}>{row.label}</option>)}
        </select></label>
        {vertex ? <ConnectionVertexFields options={options} disabled={locked} inlineSecret onChange={value => {
          if (options.auth_mode !== value.auth_mode) { setSecret(''); field('keyRef', null); }
          field('options', value);
        }} /> : <label><span className="label">API 地址</span><input aria-label="解读 API 地址" value={draft.baseUrl} disabled={locked} placeholder="https://…/v1" onChange={event => field('baseUrl', event.target.value)} /></label>}
        {!adc && <label className="full"><span className="label">{sa ? '服务账号 JSON' : 'API 密钥'} <small>{draft.keyRef ? '已保存，留空保留' : ''}</small></span>
          {sa ? <textarea rows={5} maxLength={16384} value={secret} autoComplete="off" spellCheck={false} disabled={locked} onChange={event => setSecret(event.target.value)} />
            : <input type="password" aria-label="解读 API 密钥" value={secret} autoComplete="off" disabled={locked} onChange={event => setSecret(event.target.value)} />}</label>}
        {(vertex || ['azure_openai', 'google_gemini'].includes(draft.kind) || outputCap) && <details className="full"><summary>高级参数</summary>
          {vertex && <label>自定义 HTTPS 地址（可选）<input value={draft.baseUrl} disabled={locked} onChange={event => field('baseUrl', event.target.value)} /></label>}
          {['azure_openai', 'google_gemini'].includes(draft.kind) && <label>API 版本<input value={options.api_version || ''} maxLength={64} disabled={locked}
            onChange={event => field('options', { ...options, api_version: event.target.value })} /></label>}
          {outputCap && <label>最大输出 tokens<input inputMode="numeric" value={draft.maxOutputTokens ?? ''} disabled={locked} onChange={event => field('maxOutputTokens', event.target.value)} /></label>}
        </details>}
      </div>}
      {draft.mode === 'cli' && <label>本机 CLI<select value={draft.kind} disabled={locked} onChange={event => selectService(event.target.value)}>
        {Object.entries(serviceChoices).filter(([, row]) => isCliProvider(row.kind)).map(([id, row]) => <option value={id} key={id}>{row.label}</option>)}
      </select></label>}
      <label><span className="label">解读模型名称</span><input aria-label="解读模型名称" value={draft.model} disabled={locked} placeholder={draft.mode === 'cli' ? '留空使用 CLI 默认模型' : '填写该接口支持的模型名称'} onChange={event => field('model', event.target.value)} /></label>
      <div className="spirit-package-actions"><button className="button" type="submit" disabled={locked}>{busy ? '正在保存…' : '保存解读连接'}</button><button className="button ghost" type="button" disabled={locked} onClick={event => save(event, true)}>保存并测试连接</button></div>
      <p className="field-note">保存不会调用模型；测试连接会发送一次短请求。</p>
      {message && <p className="field-note" role="status">{message}</p>}
    </form>
  </section>;
}
