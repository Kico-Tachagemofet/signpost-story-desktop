import React, { useEffect, useState, useSyncExternalStore } from 'react';
import { CombatController, combatAvailability } from './combat.js';
import './combat.css';

const value = number => number ?? '—';
const intentNames = { approach: '靠近', pull: '拉开' };
const pickerLabels = { cast: '法术', ability: '技能', use_item: '物品' };
const choiceField = { cast: 'spell', ability: 'ability_id', use_item: 'item' };
const choiceKey = item => item.id || item.name;

function CombatUnit({ unit, spatial }) {
  const conditions = Array.isArray(unit.conditions) ? unit.conditions : [];
  return <li className={`combat-unit ${unit.down || unit.dead ? 'combat-unit-down' : ''}`}>
    <div className="combat-unit-name"><strong>{unit.name}</strong>{unit.dead ? <span>死亡</span> : unit.down ? <span>倒地</span> : null}</div>
    <div className="combat-unit-numbers"><span>生命 <b>{value(unit.hp)} / {value(unit.max)}</b></span><span>临时 <b>{value(unit.temp_hp)}</b></span><span>护甲 <b>{value(unit.ac)}</b></span></div>
    {(conditions.length > 0 || (spatial && unit.distance?.band_name)) && <div className="combat-unit-meta">
      {spatial && unit.distance?.band_name && <span className="combat-distance">{unit.distance.band_name}</span>}
      {conditions.map((condition, index) => <span key={`${condition}-${index}`}>{condition}</span>)}
    </div>}
  </li>;
}

function CapabilityPicker({ action, rows, onUse }) {
  const [selection, setSelection] = useState('');
  const [target, setTarget] = useState('');
  const [slot, setSlot] = useState('');
  const [text, setText] = useState('');
  const row = rows.find(item => choiceKey(item) === selection);
  const defaultTarget = row?.needsTarget ? row.targets[0]?.name || '' : '';
  const selectedTarget = row?.targets.some(item => item.name === target) ? target : defaultTarget;
  const slots = row?.slot_levels || [];
  const validSlot = slot !== '' && (slots.includes(Number(slot)) || (row?.level == null && slot === '0'));
  const selectedSlot = validSlot ? slot : row?.level > 0 && slots.length ? String(slots[0]) : '';
  const select = item => {
    setSelection(choiceKey(item));
    setTarget('');
    setSlot('');
    setText('');
  };
  const ready = row?.enabled && (!row.needsTarget || selectedTarget);
  return <div className="combat-capability-picker" aria-label={`${pickerLabels[action]}选择`}>
    <div className="combat-picker">
      {rows.map(item => <button key={choiceKey(item)} type="button" className="combat-target" disabled={!item.enabled}
        aria-pressed={item === row} onClick={() => select(item)}><strong>{item.name}</strong>
        {(action === 'cast' || action === 'ability') && <span className={`combat-cost-tag ${item.action_cost === 'bonus' ? 'is-bonus' : ''}`}>{item.action_cost === 'bonus' ? '附赠' : '动作'}</span>}
        <span>{action === 'cast' ? item.level === 0 ? '戏法' : item.level == null ? '环位自定' : `${item.level} 环`
          : action === 'use_item' ? `×${item.quantity}` : item.remaining != null ? `剩 ${item.remaining}${item.max == null ? '' : ` / ${item.max}`}` : ''}</span>
        {item.reason && <small>{item.reason}</small>}
      </button>)}
    </div>
    {row && <div className="combat-picker combat-move-picker">
      {row.summary && <small className="combat-capability-note">{row.summary}</small>}
      {action === 'cast' && row.level !== 0 && <label>法术位<select aria-label="法术环位" value={selectedSlot} disabled={!row.enabled}
        onChange={event => setSlot(event.target.value)}>
        {row.level == null && <><option value="">由裁判判定</option><option value="0">戏法</option></>}
        {slots.map(level => <option key={level} value={level}>{level} 环{row.pact_level === level ? '契约位' : '法术位'}</option>)}
      </select></label>}
      {row.targets.length > 0 && row.target_mode !== 'self' && <label>目标<select aria-label={`${pickerLabels[action]}目标`}
        value={selectedTarget} disabled={!row.enabled} onChange={event => setTarget(event.target.value)}>
        {!row.needsTarget && <option value="">由行动决定</option>}
        {row.targets.map(item => <option key={item.name} value={item.name}>{item.name}</option>)}
      </select></label>}
      {action === 'ability' && row.accepts_text && <label>用法<input aria-label="技能用法" value={text} disabled={!row.enabled}
        onChange={event => setText(event.target.value)} /></label>}
      <button type="button" className="button small" disabled={!ready} onClick={() => onUse(action, {
        [choiceField[action]]: choiceKey(row), target: selectedTarget || undefined,
        ...(selectedSlot === '' ? {} : { slot_level: Number(selectedSlot) }), ...(text.trim() ? { text: text.trim() } : {}),
      })}>{action === 'cast' ? '施放' : '使用'}</button>
    </div>}
  </div>;
}

function CombatActions({ clientState, combat, controller }) {
  const [mode, setMode] = useState(null);
  const [intent, setIntent] = useState('approach');
  const [target, setTarget] = useState('');
  const availability = combatAvailability(combat.view, clientState, combat);
  const moves = availability.move;
  const selectedIntent = moves.intents.includes(intent) ? intent : moves.intents[0] || '';
  const selectedTarget = moves.targets.some(item => item.name === target) ? target : moves.targets[0]?.name || '';
  const fire = (action, details) => { setMode(null); void controller.submit(action, details); };
  const title = clientState.call || combat.view.phase === 'narrating' ? '叙述中' : combat.ending ? '等待收尾一拍' :
    combat.pending || clientState.submitting ? '引擎结算中' : !clientState.connected || clientState.endpoint?.status !== 'ready' ? '正在连接引擎' :
      combat.status === 'loading' ? '正在核对战斗状态' : combat.waitingForTurn ? '等待这一拍落下' :
        combat.view.phase === 'ada_turn' ? '轮到你出手' : '引擎结算中';
  const economy = availability.turnEconomy;
  const turnInProgress = Boolean(economy?.action_used || economy?.bonus_used || economy?.moved);
  const attackDisabled = !availability.enabled || availability.attackAvailable === false || availability.attack.length === 0;
  const generating = title === '叙述中' || (combat.ending && Boolean(clientState.call));
  return <div className="combat-actions">
    <div className={`statusbar combat-status ${generating ? 'generating' : ''}`} role="status" aria-live="polite"><span className="status-dot" /><strong>{title}</strong>
      {combat.view.phase === 'ada_turn' && economy && <span className="combat-economy-bar">
        <span className={`combat-economy-pill ${economy.action_used ? 'used' : 'ready'}`}>{`标准动作：${economy.action_used ? '已用' : '可用'}`}</span>
        {(economy.bonus_available || economy.bonus_used) && <span className={`combat-economy-pill ${economy.bonus_used ? 'used' : 'ready'}`}>{`附赠动作：${economy.bonus_used ? '已用' : '可用'}`}</span>}
      </span>}
    </div>
    <div className="combat-action-buttons" aria-label="战斗动作">
      <button type="button" className="button small" disabled={attackDisabled}
        aria-expanded={mode === 'attack'} onClick={() => setMode(mode === 'attack' ? null : 'attack')}>攻击 <span aria-hidden="true">▸</span></button>
      {Object.entries(pickerLabels).map(([action, label]) => availability[action].length > 0 &&
        <button key={action} type="button" className="button small" disabled={!availability.enabled}
          aria-expanded={mode === action} onClick={() => setMode(mode === action ? null : action)}>{label} <span aria-hidden="true">▸</span></button>)}
      <button type="button" className="button small" disabled={!moves.enabled}
        aria-expanded={mode === 'move'} onClick={() => setMode(mode === 'move' ? null : 'move')}>移动 <span aria-hidden="true">▸</span></button>
      <button type="button" className={`button small${turnInProgress ? ' primary' : ''}`} disabled={!availability.wait.enabled} onClick={() => fire('wait')}>{turnInProgress ? '结束回合' : '等待'}</button>
      {moves.remaining_steps !== null && moves.remaining_steps !== undefined && <span className="combat-movement">剩 {moves.remaining_steps} 步</span>}
      <span className="combat-freeform">自由落笔：在下方继续写</span>
    </div>
    {mode === 'attack' && <div className="combat-picker" aria-label="攻击目标">
      {availability.attack.map(item => <button type="button" className="combat-target" key={item.name} disabled={!item.enabled}
        onClick={() => fire('attack', { target: item.name })}><strong>{item.name}</strong>
        <span>{combat.view.spatial_model && item.distance?.band_name ? item.distance.band_name : ''}{item.in_reach === false ? `${combat.view.spatial_model && item.distance?.band_name ? ' · ' : ''}够不到` : ''}</span></button>)}
    </div>}
    {pickerLabels[mode] && <CapabilityPicker key={mode} action={mode} rows={availability[mode]} onUse={fire} />}
    {mode === 'move' && <div className="combat-picker combat-move-picker" aria-label="移动选择">
      <label>方向<select aria-label="移动方向" value={selectedIntent} disabled={!moves.enabled} onChange={event => setIntent(event.target.value)}>
        {moves.intents.map(item => <option key={item} value={item}>{intentNames[item]}</option>)}
      </select></label>
      <label>目标<select aria-label="移动目标" value={selectedTarget} disabled={!moves.enabled} onChange={event => setTarget(event.target.value)}>
        {moves.targets.map(item => <option key={item.name} value={item.name}>{item.name}{combat.view.spatial_model && item.distance?.band_name ? ` · ${item.distance.band_name}` : ''}</option>)}
      </select></label>
      <button type="button" className="button small" disabled={!moves.enabled || !selectedIntent || !selectedTarget}
        onClick={() => fire('move', { intent: selectedIntent, target: selectedTarget })}>移动</button>
    </div>}
    {combat.actionError && <p className="combat-error" role="alert">{combat.actionError}</p>}
    {combat.error && <p className="combat-error" role="alert">{combat.error}<button type="button" className="text-button" onClick={() => void controller.refresh()}>重新读取</button></p>}
  </div>;
}

export function CombatPanel({ client, state, allow = true }) {
  const [controller] = useState(() => new CombatController(client));
  const combat = useSyncExternalStore(controller.subscribe, controller.getSnapshot);
  useEffect(() => allow ? controller.start() : undefined, [controller, allow]);
  if (!allow) return null;
  if (!combat.visible || !combat.view) return null;
  const view = combat.view;
  return <section className={`combat-panel ${combat.ending ? 'combat-ending' : ''}`} aria-label="战斗面板">
    <div className="combat-banner"><strong>{combat.ending ? '战斗结束' : `第 ${value(view.round)} 回合 · 轮到 ${view.current?.actor || view.awaiting || '引擎结算'}`}</strong></div>
    {view.order?.length > 0 && <ol className="combat-order" aria-label="先攻顺序">{view.order.map((unit, index) =>
      <li key={`${unit.name}-${index}`} className={`${unit.current ? 'combat-current' : ''} ${unit.down || unit.dead ? 'combat-order-down' : ''}`}
        aria-current={unit.current ? 'step' : undefined}><span>{unit.current ? '▸ ' : ''}{unit.name}</span><b>{value(unit.total)}</b>{unit.dead ? <small>死亡</small> : unit.down ? <small>倒地</small> : null}</li>)}</ol>}
    <div className="combat-sides">{[['队伍', view.party], ['敌人', view.foes]].map(([label, units]) => <div className="combat-side" key={label}>
      <h3>{label}</h3><ul>{(units || []).map(unit => <CombatUnit key={unit.name} unit={unit} spatial={Boolean(view.spatial_model)} />)}</ul>
    </div>)}</div>
    <CombatActions clientState={state} combat={combat} controller={controller} />
  </section>;
}
