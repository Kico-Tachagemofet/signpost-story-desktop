import React, { useEffect, useId, useState } from 'react';
import { httpEfforts, isCliProvider, isVertexClaude, nativeAnthropicAddress, providerSupportsPurpose, supportsChatCompat, supportsHttpEffort, supportsThinking, usesAdc } from './settings.js';
import { ModelCatalog } from './ModelCatalog.jsx';
import { keyDisplayName } from './key-manager.js';
import { kimiThinkingOptions, kimiUnsupportedFields } from './kimi-cli-options.js';
import { connectionLabel, probeExecutionNote, saveServiceAccountKey, serviceChoices, serviceForDraft, vertexAuthModes, vertexLocations } from './model-ui.js';

export function VertexFields({ options = {}, projectHint, onChange, disabled, inlineSecret = false }) {
  const locationId = useId(), auth = options.auth_mode || 'api_key';
  return <>
    <label>认证方式<select value={auth} disabled={disabled} onChange={event => onChange({ ...options, auth_mode: event.target.value })}>
      {Object.entries(vertexAuthModes).map(([value, label]) => <option value={value} key={value}>{label}</option>)}
    </select></label>
    <label>Project ID{auth === 'api_key' ? '（可选）' : ''}<input value={options.project_id || ''} maxLength={256} disabled={disabled}
      placeholder={auth === 'sa_json' ? projectHint || '留空从服务账号 JSON 读取' : auth === 'api_key' ? 'Express 无需项目' : 'Google Cloud 项目 ID'}
      autoComplete="off" spellCheck={false} onChange={event => onChange({ ...options, project_id: event.target.value })} /></label>
    <label>Location / 区域<input value={options.location ?? ''} maxLength={128} list={locationId} disabled={disabled} placeholder="global"
      autoComplete="off" spellCheck={false} onChange={event => onChange({ ...options, location: event.target.value })} />
      <datalist id={locationId}>{vertexLocations.map(location => <option key={location} value={location} />)}</datalist></label>
    {auth === 'adc' && <p className="field-note">从本机 gcloud ADC 登录读取。请选择已开通模型的项目与区域。</p>}
    {auth === 'sa_json' && <p className="field-note">{inlineSecret ? '在服务账号栏粘贴整个 .json 文件内容。' : '点「新建 Key」，把整个服务账号 .json 文件内容粘贴进去。'}保存后存入加密的软件密钥库。Project ID 可留空使用 JSON 中的值。</p>}
    {auth === 'api_key' && <p className="field-note">Express Key 用于 Gemini；Project ID 不会送出，Location 默认 global。选择 Claude 时，请改用服务账号 JSON 或 gcloud ADC。</p>}
  </>;
}

export function ModelConnectionFields({ settings, host, draft, names = [], disabled = false, credentialRevision = '', onChange, onManageKeys, onBusy, onSecretReceipt, keyMetadata, modelInputLabel, children, footer }) {
  const [newKey, setNewKey] = useState(null);
  const keyIds = [...new Set([...(keyMetadata ? keyMetadata.keys.map(row => row.key_id) : names), ...(newKey && newKey === draft.keyName ? [newKey] : [])])];
  const http = !isCliProvider(draft.kind), knownKey = keyIds.includes(draft.keyName);
  const options = draft.options || {}, vertex = draft.kind === 'google_vertex', adc = usesAdc(draft.kind, options);
  const sa = vertex && options.auth_mode === 'sa_json', claude = isVertexClaude(draft.kind, draft.model);
  const messages = draft.kind === 'anthropic' || claude, text = draft.purpose !== 'embedding';
  const google = ['google_gemini', 'google_vertex'].includes(draft.kind) && !claude;
  const usesBudget = messages || google && !/(?:^|\/)gemini-3/.test(draft.model);
  const saved = settings.providers?.find(row => row.id === draft.providerId);
  const upstream = draft.purpose === 'memory' ? 'beat' : (draft.purpose === 'director_light' || draft.purpose === 'sidequest_gen') ? 'director' : null;
  const inheritedRole = settings.roles?.[upstream], inheritedProvider = settings.providers?.find(row => row.id === inheritedRole?.provider);
  const [catalog, setCatalog] = useState(null), effortId = useId(), editorId = useId();
  const [editing, setEditing] = useState(!saved);
  const [keyOpen, setKeyOpen] = useState(!knownKey || Boolean(draft.secret) || Boolean(draft.legacyEnv));
  const [jsonOpen, setJsonOpen] = useState(false), [json, setJson] = useState(''), [jsonBusy, setJsonBusy] = useState(false), [jsonError, setJsonError] = useState('');
  const thinkingOptions = kimiThinkingOptions(catalog, draft.model), unsupportedKimi = kimiUnsupportedFields(settings, draft);
  const service = draft.service === 'custom-messages' ? 'custom-anthropic' : draft.service || serviceForDraft(draft);
  useEffect(() => { setEditing(!saved); }, [draft.purpose, draft.providerId]);
  useEffect(() => { setKeyOpen(!knownKey || Boolean(draft.secret) || Boolean(draft.legacyEnv)); }, [draft.purpose, draft.keyName, knownKey, draft.legacyEnv]);
  useEffect(() => { setJsonOpen(false); setJson(''); setJsonError(''); }, [draft.purpose, draft.providerId, sa]);
  const field = (name, value) => onChange(name, value);
  const setOption = (name, value) => field('options', { ...options, [name]: value });
  const setCompat = (name, value) => setOption('compat', { ...options.compat, [name]: value });
  const saveJson = async () => {
    if (jsonBusy || disabled) return;
    setJsonBusy(true); setJsonError(''); onBusy?.(true);
    try {
      const { name, hint } = await saveServiceAccountKey(host, json, options.project_id, onSecretReceipt);
      setNewKey(name);
      if (hint && !options.project_id?.trim()) setOption('project_id', hint);
      field('keyName', name);
      setJson(''); setJsonOpen(false);
    } catch (error) { setJsonError(error.message); }
    finally { setJsonBusy(false); onBusy?.(false); }
  };
  const editDisabled = disabled || jsonBusy;
  const addressField = <label>{vertex ? '自定义 HTTPS 地址（可选）' : draft.kind === 'google_gemini' ? '自定义 API 地址（可选）' : '服务地址'}
    <input aria-label={`${draft.purpose}地址`} value={draft.url} disabled={editDisabled} onChange={event => field('url', event.target.value)}
      placeholder={vertex ? '留空按 Location 使用 Vertex 地址' : draft.kind === 'google_gemini' ? '留空使用 Google Gemini 地址' : '服务商提供的完整基础地址'}
      autoComplete="off" spellCheck={false} /></label>;
  return <div className="compact-model-fields product-model-connection">
    {!draft.inherit && <label className="model-connection-source">使用连接<select aria-label={`${draft.purpose}连接`} value={draft.providerId} disabled={editDisabled} onChange={event => field('providerId', event.target.value)}>
      <option value="__new__">新建连接…</option>
      {(settings.providers || []).filter(row => providerSupportsPurpose(row.kind, draft.purpose) || row.id === draft.providerId).map(row => <option key={row.id} value={row.id}>{connectionLabel(row)}</option>)}
    </select></label>}
    <div className="model-saved-summary">
      <div><strong>{draft.inherit ? inheritedProvider ? `沿用：${connectionLabel(inheritedProvider)}` : '上游连接尚未配置' : saved ? connectionLabel(saved) : '新连接'}</strong>
        <span>{(draft.inherit ? inheritedRole?.model : draft.model) || (isCliProvider(draft.inherit ? inheritedProvider?.kind : draft.kind) ? 'CLI 默认模型' : '尚未选择模型')}{draft.changed || draft.dirty ? ' · 有未保存修改' : ''}</span>
        <small>{draft.inherit ? '模型与参数来自已保存的上游用途' : adc ? vertexAuthModes.adc : http ? `Key：${draft.legacyEnv ? '需要重新选择' : keyDisplayName(keyMetadata, draft.keyName) || '未附加'}` : draft.kind === 'claude_cli' ? '沿用本机 CLI 配置（登录或自定义服务）' : '使用本机已有登录'}</small></div>
      {!draft.inherit && saved && <button type="button" className="button small" disabled={editDisabled} aria-expanded={editing} aria-controls={editorId} onClick={() => setEditing(value => !value)}>{editing ? '收起编辑' : '编辑连接与模型'}</button>}
    </div>
    {draft.inherit ? <p className="field-note">{inheritedProvider && !providerSupportsPurpose(inheritedProvider.kind, draft.purpose) ? '上游连接暂不支持这个用途，请选择独立配置。' : '保存后沿用上游连接和模型。需要单独选择时，切换为独立配置。'}</p> : <div id={editorId} hidden={!editing && Boolean(saved)} className="model-connection-editor">
      <div className="model-flow-step"><span className="model-step-number">1</span><div><h4>选择服务或本地 CLI</h4>
        <label>服务<select aria-label={`${draft.purpose}服务`} value={service} disabled={editDisabled} onChange={event => field('service', event.target.value)}>
          {Object.entries(serviceChoices).filter(([, row]) => providerSupportsPurpose(row.kind, draft.purpose)).map(([key, row]) => <option value={key} key={key}>{row.label}</option>)}
        </select></label><p className="field-note">{serviceChoices[service]?.note}</p>
        {http ? <>
          {vertex ? <VertexFields options={options} projectHint={draft.projectHint} disabled={editDisabled} onChange={value => field('options', value)} /> : draft.kind !== 'google_gemini' && addressField}
          {!adc && <><div className="compact-key-summary"><span>{sa ? '服务账号 JSON' : 'API Key'} · {draft.legacyEnv ? '需要重新选择' : knownKey ? keyDisplayName(keyMetadata, draft.keyName) : draft.keyName ? '引用缺失' : '未附加'}</span>
            <button type="button" className="text-button" aria-expanded={keyOpen} disabled={editDisabled} onClick={() => setKeyOpen(value => !value)}>{keyOpen ? '收起选择' : '选择 / 更换'}</button>
            {onManageKeys && <button type="button" className="text-button" disabled={editDisabled} onClick={() => onManageKeys({ selectedId: draft.keyName, onSelect: keyId => field('keyName', keyId) })}>管理 Key</button>}
          </div>
          <div className="compact-key-editor" hidden={!keyOpen}>
            <label>已保存的 Key<select aria-label={`${draft.purpose}软件Key引用`} value={draft.keyName} disabled={editDisabled} onChange={event => field('keyName', event.target.value)}>
              <option value="">不附加 Key</option>{!knownKey && draft.keyName && <option value={draft.keyName}>缺失引用 · {draft.keyName}</option>}
              {keyIds.map(name => <option key={name} value={name}>{keyDisplayName(keyMetadata, name)}</option>)}
            </select></label>
            {!sa && onManageKeys && <button type="button" className="button small" disabled={disabled} onClick={() => onManageKeys({ mode: 'create', onSelect: keyId => field('keyName', keyId) })}>新建 Key</button>}
          </div>
          {sa && <><button type="button" className="button small" disabled={editDisabled} onClick={() => setJsonOpen(true)}>新建 Key</button>
            {jsonOpen && <div className="compact-key-editor">
              <label>服务账号 JSON<textarea rows={5} maxLength={16384} value={json} disabled={editDisabled} autoComplete="off" spellCheck={false}
                onChange={event => setJson(event.target.value)} /></label>
              <button type="button" className="button small" disabled={editDisabled || !json.trim()} onClick={() => void saveJson()}>存入软件密钥库</button>
              <button type="button" className="text-button" disabled={editDisabled} onClick={() => { setJsonOpen(false); setJson(''); setJsonError(''); }}>取消</button>
              {jsonError && <p className="field-error" role="alert">{jsonError}</p>}
            </div>}</>}
          {draft.legacyEnv && <p className="field-error">旧 Key 引用不可用，请从软件中重新选择。</p>}
          </>}
        </> : <p className="field-note">{draft.kind === 'codex_cli' ? '型号留空时使用受限进程内置默认；不加载用户 config。' : draft.kind === 'kimi_cli' ? '型号留空时使用这次 CLI 会话的当前模型。' : '沿用本机 Claude CLI 配置（登录或自定义服务）；型号留空时使用该配置的默认模型。'}</p>}
      </div></div>
      <div className="model-flow-step"><span className="model-step-number">2</span><div><h4>选择模型</h4>
        <ModelCatalog settings={settings} host={host} purpose={draft.purpose} draft={draft} names={keyIds} disabled={editDisabled} credentialRevision={credentialRevision}
          inputLabel={modelInputLabel} onChoose={value => field('model', value)} onCatalogChange={setCatalog} />
      </div></div>
      {unsupportedKimi.length > 0 && <p className="field-error">这份 Kimi 配置含不支持的参数：{unsupportedKimi.join('、')}。<button type="button" className="text-button" disabled={disabled} onClick={() => field('clearUnsupportedCli', true)}>清除这些参数</button></p>}
      <details className="compact-connection-advanced"><summary>高级参数</summary>
        <p className="field-note">协议：{vertex ? claude ? 'Vertex Claude · Messages' : 'Vertex Gemini' : serviceChoices[service]?.label || draft.kind}。</p>
        <div className="compact-advanced-grid">
          {(vertex || draft.kind === 'google_gemini') && addressField}
          {['google_gemini', 'azure_openai'].includes(draft.kind) && <label>API 版本<input value={options.api_version || ''} maxLength={64} disabled={disabled}
            placeholder={draft.kind === 'google_gemini' ? 'v1beta' : '2024-10-21（部署接口默认）'} onChange={event => setOption('api_version', event.target.value)} />
            <small>{draft.kind === 'google_gemini' ? '自定义地址留空时使用此版本。' : '地址已有 api-version 时优先使用地址中的版本。'}</small></label>}
          {draft.kind === 'azure_openai' && <label>Azure 认证方式<select value={options.auth_mode || 'azure_api_key'} disabled={disabled} onChange={event => setOption('auth_mode', event.target.value)}>
            <option value="azure_api_key">Azure API Key</option><option value="bearer">Bearer 令牌</option></select></label>}
          {draft.purpose === 'embedding' ? <label>向量维度<input type="number" aria-label="向量维度草稿" min="0" max="65536" value={draft.dimensions} disabled={disabled} onChange={event => field('dimensions', event.target.value)} /><small>0 或留空由接口决定；更换模型或维度后，旧资料需要另行重建索引。</small></label>
            : http && <label>最大输出 tokens{claude ? '' : '（可选）'}<input aria-label={`${draft.purpose}输出token数草稿`} inputMode="numeric" value={draft.maxOutputTokens} disabled={disabled} onChange={event => field('maxOutputTokens', event.target.value)} placeholder={claude ? '填写正整数' : '留空由服务决定'} /><small>{claude || nativeAnthropicAddress(draft.kind, draft.url) ? '此接口要求填写正整数，应用不代填。' : '留空省略此参数，应用不设默认输出上限。'}</small></label>}
          {text && supportsThinking(draft.kind) && <>
            <label>思考模式<select aria-label={`${draft.purpose}思考模式`} value={draft.thinkingMode || ''} disabled={disabled} onChange={event => field('thinkingMode', event.target.value)}><option value="">使用服务默认</option><option value="adaptive">启用 · adaptive</option>{(usesBudget || draft.thinkingMode === 'enabled') && <option value="enabled">启用预算 · enabled</option>}<option value="disabled">关闭或最低 · disabled</option></select><small>{google ? 'Gemini 3 使用档位；Gemini 2.5 可填预算。' : '按当前模型支持的模式选择。'}</small></label>
            {draft.thinkingMode === 'enabled' && <label>思考预算 tokens<input aria-label={`${draft.purpose}思考预算`} inputMode="numeric" value={draft.thinkingBudget || ''} disabled={disabled} onChange={event => field('thinkingBudget', event.target.value)} placeholder="至少 1024，小于输出上限" /></label>}
            {(messages || ['google_gemini', 'google_vertex'].includes(draft.kind)) && ['adaptive', 'enabled'].includes(draft.thinkingMode) && <label>思考内容<select aria-label={`${draft.purpose}思考显示`} value={draft.thinkingDisplay || ''} disabled={disabled} onChange={event => field('thinkingDisplay', event.target.value)}><option value="">使用服务默认</option><option value="summarized">摘要 · summarized</option><option value="omitted">省略 · omitted</option></select></label>}
            {messages ? <label>Messages effort（可选）<input aria-label={`${draft.purpose}Messages effort`} value={draft.outputEffort || ''} disabled={disabled} onChange={event => field('outputEffort', event.target.value)} placeholder="按服务文档填写精确值" /></label>
              : supportsHttpEffort(draft.kind) && <label>思考档位（可选）<select value={draft.reasoningEffort || ''} disabled={disabled} onChange={event => field('reasoningEffort', event.target.value)}>
                <option value="">使用服务默认</option>{httpEfforts.map(effort => <option key={effort} value={effort}>{effort}</option>)}</select>
                <small>选择服务与模型实际支持的档位。</small></label>}
          </>}
          {text && supportsChatCompat(draft.kind) && <>
            <label>输出限制字段<select value={options.compat?.max_tokens_field || ''} disabled={disabled} onChange={event => setCompat('max_tokens_field', event.target.value)}>
              <option value="">按协议默认</option><option value="max_tokens">max_tokens</option><option value="max_completion_tokens">max_completion_tokens</option></select></label>
            <label>指令角色<select value={options.compat?.developer_role === undefined ? '' : String(options.compat.developer_role)} disabled={disabled}
              onChange={event => setCompat('developer_role', event.target.value === '' ? '' : event.target.value === 'true')}>
              <option value="">按协议默认</option><option value="false">system</option><option value="true">developer</option></select></label>
            <label>思考参数格式<select value={options.compat?.thinking_format || ''} disabled={disabled} onChange={event => setCompat('thinking_format', event.target.value)}>
              <option value="">保留兼容格式</option>{['openai', 'deepseek', 'openrouter', 'qwen', 'zai'].map(format => <option key={format} value={format}>{format}</option>)}</select></label>
          </>}
          {draft.kind === 'kimi_cli' && <label>CLI 思考档位<input aria-label={`${draft.purpose}Kimi思考档位`} list={effortId} maxLength={256} value={draft.reasoningEffort || ''} disabled={disabled} placeholder="留空使用 CLI 当前档位" onChange={event => field('reasoningEffort', event.target.value)} />
            <datalist id={effortId}>{thinkingOptions?.map(value => <option value={value} key={value} />)}</datalist><small>{thinkingOptions === null ? '读取目录后可查看当前模型提供的档位，也可填写精确值。' : '选项来自这次 CLI 会话的当前模型。'}</small></label>}
          {draft.kind === 'codex_cli' && <label>Codex 思考档位（可选）<input aria-label={`${draft.purpose}Codex思考档位`} maxLength={256} value={draft.reasoningEffort || ''} disabled={disabled} placeholder="留空使用 CLI 默认" onChange={event => field('reasoningEffort', event.target.value)} /><small>填写当前 Codex CLI 与模型支持的精确值，留空省略此参数。</small></label>}
          {children}
        </div>
        {draft.purpose === 'director_probe' && <p className="field-note">{probeExecutionNote(draft.kind, draft.reasoningEffort)}</p>}
        {http && <p className="field-note">更换服务、地址或模型时会清空旧的输出与思考参数。</p>}
      </details>
      {draft.purpose === 'embedding' && draft.kind !== 'openai-compatible' && <p className="field-note">可保存并测试此向量连接。记忆索引目前仍使用 OpenAI 兼容连接。</p>}
    </div>}
    {footer && <div className="model-connection-footer">{footer}</div>}
  </div>;
}
