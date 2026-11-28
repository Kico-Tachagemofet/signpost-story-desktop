import React from 'react';
import { primaryPurposes, purposeInfo } from './model-ui.js';

export function ModelPurposePicker({ value, onChange, disabled = false }) {
  const card = purpose => <button type="button" key={purpose} className="model-purpose-card" aria-pressed={value === purpose} disabled={disabled} onClick={() => onChange(purpose)}>
    <strong>{purposeInfo[purpose].title}</strong><span>{purposeInfo[purpose].what}</span>
  </button>;
  return <nav className="model-purpose-picker" aria-label="模型用途">
    <div className="model-purpose-cards">{primaryPurposes.map(card)}</div>
    <details className="future-model-purposes" open={purposeInfo[value]?.future || undefined}><summary>尚未接入的用途</summary><div className="model-purpose-cards">{Object.keys(purposeInfo).filter(purpose => purposeInfo[purpose].future).map(card)}</div></details>
  </nav>;
}

export function PurposeIntro({ purpose }) {
  const info = purposeInfo[purpose];
  return info ? <div className="model-purpose-intro"><h3>{info.title}</h3><p>{info.what}</p><small>{info.when}</small></div> : null;
}
