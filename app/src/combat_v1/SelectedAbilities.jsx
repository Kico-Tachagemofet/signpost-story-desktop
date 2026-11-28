import React, { useEffect, useState } from 'react';
import { labelFor, participantLabels } from './runtime-format.js';

export function SelectedAbilitySummary({ material }) {
  if (!material) return null;
  const equipped = (material.equipment || []).filter(row => row.equipped);
  return <div aria-label="当前能力与装备">
    {material.bardic_pool && <p>吟游激励：{material.bardic_pool.remaining} / {material.bardic_pool.capacity} · d{material.bardic_pool.die_sides}</p>}
    {material.bardic_token && <p>持有吟游激励：d{material.bardic_token.die_sides}，长休前有效。</p>}
    {material.bardic_token && <p>下次数值检定：{material.bardic_roll_enabled ? '已选择使用激励' : '保留激励'}。</p>}
    {material.song_of_rest && <p>休憩曲：{material.song_of_rest.remaining} / {material.song_of_rest.capacity}（每长休）。</p>}
    {equipped.length > 0 && <p>当前装备：{equipped.map(row => row.name).join('、')}。</p>}
    {equipped.filter(row => row.ranged).map(row => <p key={row.instance_id}>{row.name}弹药：
      {row.ammunition_policy === 'unlimited_mundane' ? '普通弹药不限' : Number.isInteger(row.ammunition_remaining) ? row.ammunition_remaining : '按当前来源结算'}。</p>)}
  </div>;
}

export function SelectedAbilities({ view, controller, busy, targetId, readOnly = false }) {
  const material = view.own_body?.selected_abilities;
  const equipment = material?.equipment || [];
  const [ally, setAlly] = useState('');
  const [weapon, setWeapon] = useState('');
  const [first, setFirst] = useState('');
  const [second, setSecond] = useState('');
  useEffect(() => { setAlly(''); setWeapon(''); setFirst(''); setSecond(''); }, [view.combat_id, view.observer_id]);
  if (!material) return null;
  const labels = participantLabels(view);
  const features = material.features || [];
  const known = action => features.some(row => row.action === action && row.available && !row.trigger_only);
  const allies = view.participants.filter(row => row.entity_id !== material.actor_id && ['player', 'autonomous_player'].includes(row.controller));
  const selectedAlly = allies.some(row => row.entity_id === ally) ? ally : allies[0]?.entity_id;
  const equipped = equipment.filter(row => row.equipped);
  const attackWeapon = equipped.some(row => row.instance_id === weapon) ? weapon : equipped[0]?.instance_id;
  const firstId = equipment.some(row => row.instance_id === first) ? first : equipped[0]?.instance_id || equipment[0]?.instance_id;
  const secondId = equipment.some(row => row.instance_id === second && row.instance_id !== firstId) ? second : '';
  const disabled = busy || !controller.canAct();
  const resetPreview = callback => event => { callback(event.target.value); controller.cancelPreview(); };
  const actionNames = { dash: '疾跑', disengage: '脱离', hide: '隐藏' };
  if (readOnly) return <section className="rc-ability-reference" aria-label="装备与资源资料">
    <h3>装备与角色资源</h3><SelectedAbilitySummary material={material} />
    <ul className="rc-reference-list">{equipment.map(row => <li key={row.instance_id}><strong>{row.name}</strong><span>{row.equipped ? '已装备' : '随身携带'}</span></li>)}</ul>
  </section>;
  return <section className="rc-selected-abilities" aria-label="已选能力">
    {(features.some(row => ['dash', 'disengage', 'hide', 'bardic_grant'].includes(row.action)) || known('bardic_roll')) && <div className="rc-action-group"><h3>常用能力</h3>
    <div className="rc-row">
      {features.filter(row => ['dash', 'disengage', 'hide'].includes(row.action)).map(row => <button type="button" className="rc-button"
        key={row.definition_id} disabled={disabled || !row.available}
        onClick={() => void controller.useCunningAction(row.action, row.definition_id.endsWith('.bonus'))}>
        预览{row.definition_id.endsWith('.bonus') ? '附赠' : '主动作'}{actionNames[row.action]}</button>)}
      {known('bardic_roll') && <button type="button" className="rc-button" disabled={disabled}
        onClick={() => void controller.setBardicRoll(!material.bardic_roll_enabled)}>
        {material.bardic_roll_enabled ? '保留检定激励' : '数值检定使用激励'}</button>}
    </div>
    {features.some(row => row.action === 'bardic_grant') && <div className="rc-row">
      <label>激励盟友 <select aria-label="激励盟友" value={selectedAlly || ''} disabled={disabled} onChange={resetPreview(setAlly)}>
        {!allies.length && <option value="">当前没有已知盟友</option>}
        {allies.map(row => <option key={row.entity_id} value={row.entity_id}>{labelFor(labels, row.entity_id)}</option>)}
      </select></label>
      <button type="button" className="rc-button" disabled={disabled || !selectedAlly || !known('bardic_grant')}
        onClick={() => void controller.grantBardic(selectedAlly)}>预览给予吟游激励</button>
    </div>}
    </div>}
    {equipment.length > 0 && <>
      <div className="rc-action-group"><h3>武器攻击</h3><div className="rc-row">
        <label>当前攻击武器 <select aria-label="当前攻击武器" value={attackWeapon || ''} disabled={disabled} onChange={resetPreview(setWeapon)}>
          {!equipped.length && <option value="">尚未装备武器</option>}
          {equipped.map(row => <option key={row.instance_id} value={row.instance_id}>{row.name}</option>)}
        </select></label>
        <button type="button" className="rc-button" disabled={disabled || !targetId || !attackWeapon}
          onClick={() => void controller.attackTarget(targetId, { weaponInstanceId: attackWeapon, hand: 'main' })}>武器攻击</button>
        {features.some(row => row.action === 'attack' && row.definition_id.startsWith('action.offhand')) && <button type="button" className="rc-button"
          disabled={disabled || !targetId || !attackWeapon || !features.some(row => row.definition_id.startsWith('action.offhand') && row.available)}
          onClick={() => void controller.attackTarget(targetId, { weaponInstanceId: attackWeapon, hand: 'offhand' })}>副手攻击</button>}
      </div></div>
      {features.some(row => row.action === 'equip') && <details className="rc-details"><summary>更换装备</summary><div className="rc-row">
        <label>要装备的武器 <select aria-label="要装备的武器" value={firstId || ''} disabled={disabled} onChange={resetPreview(setFirst)}>
          {equipment.map(row => <option key={row.instance_id} value={row.instance_id}>{row.name}</option>)}
        </select></label>
        <label>另一件武器 <select aria-label="另一件武器" value={secondId} disabled={disabled} onChange={resetPreview(setSecond)}>
          <option value="">不选第二件</option>{equipment.filter(row => row.instance_id !== firstId).map(row => <option key={row.instance_id} value={row.instance_id}>{row.name}</option>)}
        </select></label>
        <button type="button" className="rc-button" disabled={disabled || !firstId || !known('equip')}
          onClick={() => void controller.equipWeapons([firstId, ...(secondId ? [secondId] : [])])}>预览更换装备</button>
      </div></details>}
    </>}
    <details className="rc-details"><summary>当前装备、资源与结算方式</summary><SelectedAbilitySummary material={material} />
      <p className="rc-muted">对已交战敌人的常规攻击核对合法后执行；能力与特殊费用保留确认。费用、射程和弹药由规则结算。</p></details>
  </section>;
}
