import React from 'react';
import { providerDefinitions, providerSupportsPurpose, purposeDefinitions } from './settings.js';
import { purposeInfo } from './model-ui.js';
import { modelGuidance } from './setup-model.js';
import { ModelConnectionFields } from './ModelConnectionFields.jsx';

export function ModelRecommendation({ purpose }) {
  const help = modelGuidance[purpose];
  if (!help) return null;
  return <details className="setup-model-help"><summary>怎么选模型</summary>
    <p>{help.why}</p>
    {help.candidates.length > 0 && <ul>{help.candidates.map(row => <li key={row.name}>
      <a href={row.url} target="_blank" rel="noreferrer">{row.name} · 官方说明</a>{row.id && <small> 型号：{row.id}</small>}
    </li>)}</ul>}
  </details>;
}

export function SetupPurposeEditor({ settings, host, draft, names, disabled, onChange, title, inheritanceLabel, onSaveKey, onManageKeys, keyMetadata, credentialRevision, children }) {
  return <fieldset className="setup-purpose compact-setup-purpose" aria-disabled={disabled || undefined}>
    <legend>{title || purposeDefinitions[draft.purpose]}</legend>
    <p className="purpose-use-copy">{purposeInfo[draft.purpose]?.what}<small>{purposeInfo[draft.purpose]?.when}</small></p>
    {inheritanceLabel && <label>模型来源<select aria-label={`${draft.purpose}模型来源`} value={draft.inherit ? 'inherit' : 'own'} disabled={disabled} onChange={event => onChange('inherit', event.target.value === 'inherit')}><option value="inherit">{inheritanceLabel}</option><option value="own">独立选择连接和模型</option></select></label>}
    <ModelConnectionFields settings={settings} host={host} draft={draft} names={names} disabled={disabled} onChange={onChange} onSaveKey={onSaveKey}
      onManageKeys={onManageKeys} keyMetadata={keyMetadata} credentialRevision={credentialRevision} footer={children} />
    {draft.inherit && !providerSupportsPurpose(draft.kind, draft.purpose) && <p className="field-error">当前上游是{providerDefinitions[draft.kind]?.label || draft.kind}，不支持此用途；请取消沿用并独立配置。不会回退或自动启动CLI。</p>}
    <ModelRecommendation purpose={draft.purpose} />
  </fieldset>;
}
