import React, { useState } from 'react';
import { grantSummary, labelFor, participantLabels } from './runtime-format.js';
import { featureActivationText } from './combat-presentation.js';

// Input syntax from the selected eight ports. Legality, costs, saves and actual
// area coverage always come back from the original preview/commit.
const ANCHOR = new Set(['spell.e452f354c281dad0ed146b01', 'spell.87f4908af7965151ba4bdea6', 'spell.49f75602f466a8089496919e']);
const HOLD = 'spell.03661c848d12b33a8ec62ece';
export function CommonSpells({ view, controller, busy, readOnly = false, targetId, onTargetChange, onAimPoint, onSelectionChange }) {
  const spells = view.known_spells || [];
  const [selection, setSelection] = useState('');
  const [target, setTarget] = useState('');
  const [slot, setSlot] = useState('');
  const [multiple, setMultiple] = useState([]);
  const spell = spells.find(row => row.definition_id === selection) || spells[0];
  const targets = view.participants || [], labels = participantLabels(view);
  const requestedTarget = onTargetChange ? targetId : target;
  const chosen = targets.some(row => row.entity_id === requestedTarget) ? requestedTarget : targets[0]?.entity_id;
  const anchor = ANCHOR.has(spell?.definition_id);
  const pointSelectable = Boolean(onAimPoint && view.map_display && spell?.selection === 'point');
  const slots = grantSummary(view.own_budget).slots;
  const allowed = Boolean(spell?.available && controller.canAct() && !busy && chosen);
  const disabled = busy || !controller.canAct();
  const features = (view.known_features || []).map(feature => ({ ...feature,
    ...(view.own_body?.selected_abilities?.features?.find(row => row.definition_id === feature.definition_id) || {}),
  }));
  const preview = () => {
    onSelectionChange?.();
    const fields = anchor ? { anchor_id: chosen } : spell.definition_id === HOLD && multiple.length > 1
      ? { target_ids: multiple } : { target_id: chosen };
    return controller.castKnown(spell.definition_id, fields, slot === '' ? null : Number(slot));
  };
  if (readOnly) return <section className="rc-ability-reference" aria-label="法术与能力资料">
    <h3>已知法术</h3><p>{spells.map(row => row.name).join('、') || '没有已知法术。'}</p>
    <h3>能力与使用时机</h3><ul className="rc-reference-list">{features.map((feature, n) => <li key={feature.definition_id || feature.feature_id || n}>
      <strong>{feature.name}</strong><span>{featureActivationText(feature)}{!feature.available ? ' · 暂不支持' : ''}</span>
    </li>)}</ul>
  </section>;
  return <section className="rc-spells" aria-label="当前法术与回应能力">
    {spells.length > 0 && <><div className="rc-row">
      <label>法术 <select aria-label="选择法术" value={spell?.definition_id || ''} disabled={disabled} onChange={event => { setSelection(event.target.value); setMultiple([]); setSlot(''); onSelectionChange?.(); controller.cancelPreview(); }}>
        {spells.map(row => <option key={row.definition_id} value={row.definition_id}>{row.name}{!row.available ? ' · 暂不支持' : ''}</option>)}
      </select></label>
      <label>{anchor ? '支撑点' : '目标'} <select aria-label={anchor ? '法术支撑点' : '法术目标'} value={chosen || ''} disabled={disabled} onChange={event => { setTarget(event.target.value); onTargetChange?.(event.target.value); controller.cancelPreview(); }}>
        {targets.map(row => <option key={row.entity_id} value={row.entity_id}>{labelFor(labels, row.entity_id)}</option>)}
      </select></label>
      <label>法术位 <select aria-label="使用环位" value={slot} disabled={disabled} onChange={event => { setSlot(event.target.value); onSelectionChange?.(); controller.cancelPreview(); }}>
        <option value="">按法术需要</option>{slots.map(row => <option key={row.level} value={row.level} disabled={!row.remaining}>{row.level}环 · 剩余{row.remaining}</option>)}
      </select></label>
      <button type="button" className="rc-button" disabled={!allowed} onClick={() => void preview()}>预览法术</button>
      {pointSelectable && <button type="button" className="rc-button" disabled={disabled || !spell?.available}
        onClick={() => onAimPoint({ definitionId: spell.definition_id, name: spell.name, slotLevel: slot === '' ? null : Number(slot) })}>选择地图落点</button>}
    </div>
    {spell?.definition_id === HOLD && <details><summary>多个目标（需要合法升环）</summary>{targets.map(row => <label key={row.entity_id}>
      <input type="checkbox" checked={multiple.includes(row.entity_id)} disabled={disabled} onChange={event => { setMultiple(current => event.target.checked ? [...current, row.entity_id] : current.filter(id => id !== row.entity_id)); onSelectionChange?.(); controller.cancelPreview(); }} />{labelFor(labels, row.entity_id)}
    </label>)}</details>}
    {anchor && <p className="rc-muted">以所选对象脚下的已知支撑点放置。预览会列出已知覆盖对象，可能包含同伴；确认后才结算。</p>}
    {pointSelectable && <p className="rc-muted">也可以选择地图上的实际落点；范围与已知覆盖对象以预览为准，确认前不扣费。</p>}
    {!spell?.available && <p>{spell?.reason || '这项法术当前尚未接入。'}</p>}</>}
    <details className="rc-details"><summary>能力与使用时机</summary><ul className="rc-reference-list">{features.map((feature, n) => <li key={feature.definition_id || feature.feature_id || n}>
      <strong>{feature.name}</strong><span>{featureActivationText(feature)}{!feature.available ? ' · 暂不支持' : ''}</span>{feature.reason && <small>{feature.reason}</small>}
    </li>)}</ul></details>
    {view.own_body?.conditions?.includes('prone') && <button type="button" className="rc-button" disabled={!controller.canAct() || busy} onClick={() => void controller.standUp()}>预览起身</button>}
    {(view.spatial?.regions || []).filter(row => row.shape === 'image_proxy').map(row => <div key={row.effect_id} className="rc-row">
      <span>{row.name || '已知幻象'} · {row.disbelieved ? '已看穿' : '尚未看穿'}</span>
      {row.investigable && <button type="button" className="rc-button" disabled={!controller.canAct() || busy} onClick={() => void controller.investigateIllusion(row.effect_id)}>预览调查</button>}
    </div>)}
  </section>;
}
