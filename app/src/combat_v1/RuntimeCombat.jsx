import React, { useEffect, useMemo, useRef, useState } from 'react';
import {
  attackCountText, costListText, feet, gateText, grantSummary, labelFor, mechanicalLogText, ownBodySummary,
  participantLabels, phaseLabel, actorTurnText, readGateControls, seatOf, actionLabel, resultSummary,
} from './runtime-format.js';
import { displayLayers, safeMapLabel, selectedDisplayLayer } from './runtime-map.js';
import { RuntimeMap } from './RuntimeMap.jsx';
import { RuntimeCombatController, runtimeErrorText } from './runtime-controller.js';
import { BeatProse } from '../beat-presentation.jsx';
import { SpeechCopy } from '../SpeechCopy.jsx';
import { BeatAudio } from '../SpeechPlayer.jsx';
import { ModelOutcomeNotice } from '../ModelOutcomeNotice.jsx';
import { originalModelRequest, runtimeFailureEvent } from '../model-outcome.js';
import { CommonSpells } from './CommonSpells.jsx';
import { SelectedAbilities } from './SelectedAbilities.jsx';
import { CompanionIntent } from './CompanionIntent.jsx';
import { companionName, companionStopsTurn, hasPendingRuntimeReading, isCurrentCompanion } from './combat-presentation.js';
import './runtime.css';

export { RuntimeCombatController };
const BeatPlayer = typeof BeatAudio === 'function' ? BeatAudio : () => null;
const ModelResultNotice = typeof ModelOutcomeNotice === 'function' ? ModelOutcomeNotice : () => null;

const WINDOW_PHASE = {
  before_attack_result: '攻击结果确定前', before_save_result: '豁免结果确定前', before_damage_roll: '伤害掷骰前', before_check_result: '检定结果确定前',
  movement_boundary: '离开接战范围时',
  before_damage: '伤害前', before_hit: '命中前', after_hit: '命中后',
  before_hp_commit: '生命结算前', after_hp_commit: '生命结算后',
  before_attack: '攻击前', after_attack: '攻击后', start_of_turn: '回合开始',
};

function reasonText(reason) {
  return runtimeErrorText({ code: 'RUNTIME_RULE', rule_code: reason?.code, message: `${reason?.code || ''}：${reason?.message || ''}` });
}

function WindowCard({ window, runtime, controller }) {
  const busy = runtime.pending || Boolean(runtime.submission);
  const subject = window.trigger_subject_name ? ` · 来自 ${window.trigger_subject_name}` : '';
  const bardic = (window.options || []).some(option => option.definition_id === 'action.bardic_use');
  return <section className="rc-reaction" data-window-id={window.window_id} aria-label="反应窗口">
    <div className="rc-card-head"><span className="eyebrow">RESPONSE</span><strong>{bardic ? '使用吟游激励' : '反应窗口'}</strong></div>
    <p className="rc-muted">时点：{WINDOW_PHASE[window.phase] || window.phase || '服务端未标注'}{subject} · 由服务端开启</p>
    {(window.options || []).map((option, index) => <div className="rc-option" key={option.option_id || index}>
      <div>
        <strong>{option.name || `回应 ${index + 1}`}</strong>
        {option.summary && <p className="rc-option-effect">{option.summary}</p>}
        <p className="rc-option-cost">{option.definition_id === 'action.bardic_use' ? '消耗持有的吟游激励，不消耗普通反应。'
          : <>{option.uses_reaction_resource ? '消耗反应 · ' : ''}{costListText(option.costs)}</>}</p>
      </div>
      <button type="button" className="rc-button primary" disabled={busy} onClick={() => void controller.respond(window, 'accept', option)}>接受</button>
    </div>)}
    <div className="rc-option decline">
      <div><strong>拒绝</strong><p>{bardic ? '保留这份吟游激励，原结果继续结算。' : '不消耗这项反应资源，原动作继续。'}</p></div>
      <button type="button" className="rc-button" disabled={busy} onClick={() => void controller.respond(window, 'decline', null)}>拒绝</button>
    </div>
  </section>;
}

function GateCard({ view, runtime, controller, narrative, narrativePayload, narrativeEvent, renderNarrative = true }) {
  const gate = view.read_gate || {};
  const final = view.phase === 'ended';
  const controls = readGateControls(gate);
  const busy = runtime.pending || Boolean(runtime.submission);
  const prose = typeof narrative === 'string' && narrative.trim() ? narrative.trim() : null;
  const canAck = controls.canAck && (gate.presentation !== 'narrative_ready' || Boolean(prose));
  const clientState = controller.client?.getSnapshot?.() || {};
  const failed = typeof runtimeFailureEvent === 'function' ? runtimeFailureEvent(view, clientState.events || []) : null;
  const requestId = typeof originalModelRequest === 'function' ? originalModelRequest(failed, clientState.events || []) : null;
  const recorded = (clientState.events || []).findLast(event => event.type === 'model.call_recorded' && event.call_id === failed?.payload?.call_id);
  return <section className={`rc-gate ${gate.presentation || 'none'}`} aria-label="整轮阅读门">
    <div className="rc-card-head"><strong>{final ? '战斗收尾' : gateText(gate)}</strong></div>
    <p className="rc-muted">{final ? '战斗已经结束。读完最后一段结算后，回到故事。' : `第 ${gate.completed_round || view.round} 轮已结算，读完后再进入下一轮。`}</p>
    {controls.generating && <p className="rc-generating" role="status"><span className="status-dot" />{final ? '正在生成战斗收尾正文…' : '正在生成本轮正文，完成后可以继续下一轮。'}</p>}
    {gate.presentation === 'narrative_failed' && <p className="rc-failure" role="alert">这一轮尚未发布正文。可以查询原调用，明确另开生成，或选择本轮只看战斗记录；未选择前不会推进。</p>}
    {renderNarrative && gate.presentation === 'narrative_ready' && prose && <div className="rc-prose" aria-label="本轮正文">
      {narrativePayload && typeof BeatProse === 'function' ? <><BeatPlayer event={narrativeEvent} /><BeatProse payload={narrativePayload} event={narrativeEvent} className="runtime-prose" /><SpeechCopy payload={narrativePayload} /></>
        : prose.split(/\n{2,}/).filter(Boolean).map((paragraph, index) => <p key={index}>{paragraph}</p>)}
    </div>}
    {gate.presentation === 'narrative_ready' && !prose && <p className="rc-generating" role="status"><span className="status-dot" />正文已写入，正在同步到这一页…</p>}
    <div className="rc-row">
      {controls.canRetry && <ModelResultNotice scope={clientState.game} requestId={requestId}
        delivery={failed?.payload?.delivery || recorded?.payload?.delivery} disabled={busy}
        onQuery={id => controller.client.lookupRequest(id)} onRecover={id => controller.client.recoverModelRequest(id)}
        onNew={() => controller.retryNarrative(gate)} newLabel="重新生成本轮正文（新请求）" />}
      {controls.canChooseLog && <button type="button" className="rc-button" disabled={busy} onClick={() => void controller.chooseLogOnly(gate)}>{final ? '本次只看战斗记录' : '本轮只看战斗记录继续'}</button>}
      {canAck && <button type="button" className="rc-button primary" disabled={busy} onClick={() => void controller.ackRound(gate)}>{final ? '读完，回到故事' : '继续下一轮'}</button>}
    </div>
  </section>;
}

// The journal owns the single prose/audio presentation. This component keeps
// the original read gate and request recovery controls beside that same Beat.
export function RuntimeReadGate(props) {
  if (!props.runtime?.view || !(props.runtime.view.phase === 'awaiting_round_read' || hasPendingRuntimeReading(props.runtime.view))) return null;
  return <GateCard {...props} view={props.runtime.view} renderNarrative={false} />;
}

function ReadingLocation({ view, onReadNarrative }) {
  const final = view.phase === 'ended';
  return <section className="rc-reading-location" aria-label="本轮阅读位置">
    <strong>{final ? '战斗收尾在阅读区' : `第 ${view.read_gate?.completed_round || view.round} 轮正文在阅读区`}</strong>
    <p className="rc-muted">{view.read_gate?.presentation === 'narrative_ready' ? '阅读确认与原请求恢复都在对应正文旁。' : '生成进度与原请求恢复在阅读区，不会重复执行已结算动作。'}</p>
    <button type="button" className="rc-button" onClick={onReadNarrative}>定位本轮正文</button>
  </section>;
}

function autoReactionText(reaction, labels) {
  const who = labelFor(labels, reaction.responder_id);
  if (reaction.decision !== 'accept') return `${who}未回应${reaction.name ? ` ${reaction.name}` : '反应'}`;
  return `${who}自动回应：${reaction.name || '反应'}${reaction.summary ? ` · ${reaction.summary}` : ''}`;
}

function AdvanceCard({ view, runtime, controller, labels, compact = false }) {
  const who = view.selected_actor_id ? labelFor(labels, view.selected_actor_id) : '引擎';
  const enemy = view.participants?.find(row => row.entity_id === view.selected_actor_id)?.controller === 'hostile_ai';
  return <section className={compact ? 'rc-next-step' : 'rc-advance'} aria-label="推进回合">
    {!compact && <div className="rc-card-head"><strong>{runtime.advancing ? `${who}正在行动` : `轮到${who}`}</strong></div>}
    <p className="rc-muted">{view.phase === 'awaiting_reaction' ? '回应已有选择，可以继续原动作。' : enemy ? '按规则结算敌方行动，遇到需要你回应的时点会停下。' : '执行已准备的行动计划，新的决定仍由同伴自己作出。'}</p>
    <div className="rc-row">
      <button type="button" className="rc-button primary" disabled={runtime.pending || runtime.advancing} onClick={() => void controller.advance()}>{runtime.pending || runtime.advancing ? '正在执行…' : view.phase === 'awaiting_reaction' ? '继续原动作' : enemy ? '继续敌方行动' : '执行已准备的行动'}</button>
      {runtime.advancing && <button type="button" className="rc-button" onClick={() => controller.interruptAdvance()}>停止继续推进</button>}
    </div>
  </section>;
}

function AutoReactionNote({ runtime, labels }) {
  const reactions = runtime.advanceNote?.reactions || [];
  if (!reactions.length) return null;
  return <section className="rc-auto-note" aria-label="同伴自动反应">
    <ul className="rc-auto-reactions">
      {reactions.map((reaction, index) => <li key={`${reaction.responder_id}-${index}`}>{autoReactionText(reaction, labels)}</li>)}
    </ul>
  </section>;
}

function PreviewCard({ runtime, controller }) {
  if (runtime.previewPending) return <section className="rc-preview calculating" aria-label="服务端预览" role="status">
    <div className="rc-card-head"><strong>正在计算…</strong></div>
    <p className="rc-muted">灰色虚线标出你选择的方向；路线和费用还在计算。</p>
    <button type="button" className="rc-button" onClick={() => controller.cancelPreview()}>取消</button>
  </section>;
  const preview = runtime.preview?.data;
  if (!preview) return null;
  const legal = Boolean(preview.legal);
  const supports = runtime.preview.supports || [];
  const command = runtime.preview.command;
  const position = command?.destination || command?.point;
  const layer = runtime.view?.map_display?.layers?.find(item => item.layer_id === position?.layer_id);
  const supportLabel = runtime.view?.map_display?.surface_labels?.[position?.surface_id];
  const summary = runtime.preview.summary;
  const layered2d = runtime.view?.map_display?.profile_id === 'layered_2d.v1';
  const destinationLayer = runtime.view?.map_display?.layers?.find(item => item.layer_id === summary?.destination_layer_id);
  const area = preview.area;
  const labels = participantLabels(runtime.view);
  const busy = runtime.pending || runtime.previewPending || Boolean(runtime.submission);
  return <section className={`rc-preview ${legal ? 'legal' : 'illegal'}`} aria-label="服务端预览">
    <div className="rc-card-head"><strong>{actionLabel(command, summary)} · {legal ? '可执行' : '不可执行'}</strong></div>
    {!legal && (preview.reasons || []).length > 0 && <ul className="rc-reasons">{(preview.reasons || []).map((reason, index) => <li key={`${reason.code}-${index}`}>{reasonText(reason)}</li>)}</ul>}
    {!legal && runtime.visual?.explanation?.message && <p className="rc-feedback-explanation">{runtime.visual.explanation.message}</p>}
    {supports.length > 0 && <div className="rc-supports" aria-label="选择落点支撑面">
      <p className="rc-muted">同一位置有多处可选落点。选定后会重新预览，尚未移动或施法。</p>
      {supports.map((support, index) => <button type="button" className="rc-button" key={`${support.layer_id}-${support.surface_id}`}
        disabled={busy} onClick={() => void controller.chooseSupport(support)}>
        {support.label || `落点 ${index + 1}`}{!layered2d && Number.isFinite(support.z_u) ? ` · 高度 ${feet(support.z_u)}` : ''}
      </button>)}
    </div>}
    {legal && <>
      <p className="rc-costs">费用：{costListText(preview.costs)}</p>
      {layer && <p className="rc-muted">落点：{layer.label || '所选楼层'}{supportLabel ? ` · ${supportLabel}` : ''}{!layered2d && Number.isFinite(position?.z_u) ? ` · 高度 ${feet(position.z_u)}` : ''}</p>}
      {preview.path && <p className="rc-muted">路线长度：{feet(preview.path.distance_u)} · 移动费用 {feet(preview.path.movement_cost_u)}</p>}
      {preview.spatial_plan && <p className="rc-muted">服务端预览：移动 {feet(preview.spatial_plan.distance_u)} · 移动费用 {feet(preview.spatial_plan.movement_cost_u)}</p>}
      {command?.action === 'use_connection' && destinationLayer && <p className="rc-muted">抵达：{destinationLayer.label}</p>}
      {Number.isFinite(summary?.movement_remaining_u) && <p className="rc-muted">执行后预计剩余移动：{feet(summary.movement_remaining_u)}</p>}
      {(preview.missing_choices || []).length > 0 && <p className="rc-muted">还需要补充选择，当前预览尚不能执行。</p>}
      {area && <section aria-label="实际法术区域"><p>{area.shape === 'cube' ? '立方区域' : area.shape === 'circle' ? '圆柱区域' : '幻象支撑点'}
        {Number.isFinite(area.dimensions?.radius_u) ? ` · 半径${feet(area.dimensions.radius_u)}` : ''}
        {Number.isFinite(area.dimensions?.height_u) ? ` · 高${feet(area.dimensions.height_u)}` : ''}
        {Number.isFinite(area.dimensions?.edge_u) ? ` · 边长${feet(area.dimensions.edge_u)}` : ''}</p>
        <p>已知覆盖：{(area.known_covered_entity_ids || []).map(id => labelFor(labels, id)).join('、') || '当前没有已知对象'}。</p></section>}
    </>}
    <p className="rc-note">确认前不扣资源。</p>
    <div className="rc-row">
      <button type="button" className="rc-button primary" disabled={!legal || runtime.preview.canConfirm === false || busy} onClick={() => void controller.confirmPreview()}>{runtime.pending ? '提交中…' : '确认执行'}</button>
      <button type="button" className="rc-button" disabled={busy} onClick={() => controller.cancelPreview()}>取消</button>
    </div>
  </section>;
}

function CommonCombatPanel({ controller, runtime, narrative, narrativePayload, narrativeEvent, companion = {}, companionController, onAskCompanion, externalReadGate = false, onReadNarrative }) {
  const view = runtime.view, labels = participantLabels(view), budget = grantSummary(view.own_budget);
  const [target, setTarget] = useState('');
  const [distance, setDistance] = useState('5');
  const [mapMode, setMapMode] = useState(null);
  const [pointSpell, setPointSpell] = useState(null);
  const [layerId, setLayerId] = useState(null);
  const [expanded, setExpanded] = useState(false);
  const panelRef = useRef(null);
  const map = Boolean(view.map_display && view.spatial_profile === 'layered_2d.v1');
  const foes = view.participants.filter(item => item.controller === 'hostile_ai');
  const battleTargets = map ? view.participants : foes;
  const selected = battleTargets.some(item => item.entity_id === target) ? target : foes[0]?.entity_id;
  const units = Number(distance) * 1000;
  const canMove = controller.canAct() && Number.isSafeInteger(units) && units > 0 && Boolean(selected);
  const busy = runtime.pending || runtime.previewPending || Boolean(runtime.submission);
  const aimable = (controller.canAim?.() ?? controller.canAct()) && !runtime.pending && !runtime.error && !runtime.submission;
  const playerId = view.observer_id || runtime.playerId;
  const owner = labelFor(labels, playerId);
  const actor = view.participants.find(row => row.entity_id === view.selected_actor_id);
  const currentName = actor ? labelFor(labels, actor.entity_id) : '当前角色';
  const playerTurn = view.phase === 'active_turn' && view.selected_actor_id === playerId;
  const reading = view.phase === 'awaiting_round_read' || hasPendingRuntimeReading(view);
  const windows = view.pending_options || [];
  const ownCompanionTurn = isCurrentCompanion(view, companion.companion);
  const companionResponse = Boolean(companion.companion?.response_window_id && view.phase === 'awaiting_reaction');
  const companionHere = ownCompanionTurn || companionResponse;
  const choiceStopped = companionStopsTurn(view, companion);
  const layers = displayLayers(view), layer = selectedDisplayLayer(view, layerId, layers);
  const connections = (view.map_display?.connections || []).filter(row => row.entry_position?.layer_id === layer?.layer_id);
  const aimingSpell = (view.known_spells || []).find(row => row.definition_id === pointSpell?.definitionId && row.available && row.selection === 'point');
  const canMapMove = aimable && budget.movementRemaining > 0;
  const canMapCast = aimable && Boolean(aimingSpell);
  useEffect(() => { setTarget(''); setMapMode(null); setPointSpell(null); setLayerId(null); setExpanded(false); }, [view.combat_id, playerId]);
  useEffect(() => { if (!playerTurn || reading || windows.length) setMapMode(null); }, [playerTurn, reading, windows.length]);
  useEffect(() => {
    const panel = panelRef.current;
    if (expanded && typeof panel?.showPopover === 'function') panel.showPopover();
    return () => { if (panel?.matches(':popover-open')) panel.hidePopover(); };
  }, [expanded]);
  const selectTarget = id => { setTarget(id); setMapMode(null); controller.cancelPreview(); };
  const aimSpell = choice => { controller.cancelPreview(); setPointSpell(choice); setMapMode('cast'); };
  const clearMapAim = () => { setMapMode(null); setPointSpell(null); controller.cancelPreview(); };
  const readNarrative = () => { setExpanded(false); onReadNarrative?.(); };
  const askCompanion = context => { setExpanded(false); onAskCompanion?.(context); };
  const title = reading ? view.phase === 'ended' ? '战斗已结束，先读收尾' : '本轮已结算，先读正文'
    : windows.length ? '行动暂停，等你回应'
        : companionResponse ? `${companion.companion.phase === 'response_ready' ? '已收到' : '等待'}${companionName(companion.companion)}的回应`
        : choiceStopped ? `${currentName}的回合暂停` : playerTurn ? `轮到${owner}行动` : `轮到${currentName}`;
  const summaryTypes = new Set(['attack_resolved', 'damage_committed', 'hp_committed', 'healing_committed', 'movement_segment', 'condition_applied', 'condition_removed', 'combat_ended']);
  const recentFacts = (view.mechanical_log || []).filter(row => summaryTypes.has(row.payload?.type)).slice(-2);
  return <section ref={panelRef} popover={expanded ? 'auto' : undefined} className={`runtime-combat rc-common ${map ? 'rc-has-map' : ''} ${expanded ? 'rc-map-expanded' : ''}`} aria-label="共同战斗"
    onToggle={event => { if (event.target === event.currentTarget && event.newState === 'closed') setExpanded(false); }}
    onKeyDown={event => { if (expanded && event.key === 'Escape') { event.stopPropagation(); setExpanded(false); } }}>
    <header className="rc-common-head"><h2>{title}</h2><span>第 {view.round} 轮 · {map ? '二维地图' : '简化空间'}</span>
      {map && <button type="button" className="rc-button rc-expand" aria-expanded={expanded} onClick={() => setExpanded(value => !value)}>{expanded ? '收回地图' : '展开战斗地图'}</button>}
    </header>
    <details className="rc-details rc-initiative"><summary>先攻顺序与生命</summary><div className="rc-order" aria-label="先攻顺序">{view.participants.map(item => <span className={`rc-order-chip ${seatOf(item)} ${item.entity_id === view.selected_actor_id ? 'current' : ''}`} key={item.entity_id}
      aria-current={item.entity_id === view.selected_actor_id ? 'step' : undefined}>
      <span>{labelFor(labels, item.entity_id)}{item.entity_id === view.selected_actor_id && <small>当前</small>}</span><small>先攻 {item.initiative_total} · 生命 {item.hp}/{item.max_hp}</small>
    </span>)}</div></details>
    {windows.map(window => <WindowCard key={window.window_id} window={window} runtime={runtime} controller={controller} />)}
    {reading ? externalReadGate ? <ReadingLocation view={view} onReadNarrative={readNarrative} /> : <GateCard view={view} runtime={runtime} controller={controller} narrative={narrative} narrativePayload={narrativePayload} narrativeEvent={narrativeEvent} />
      : <>
        {!windows.length && companionHere && <CompanionIntent value={companion} controller={companionController} onAsk={askCompanion} embedded current={ownCompanionTurn} actorName={currentName} view={view} />}
        {!windows.length && !choiceStopped && (controller.canAdvance() || runtime.advancing) && <AdvanceCard view={view} runtime={runtime} controller={controller} labels={labels} compact />}
        {playerTurn && !windows.length && <p className="rc-turn-guide">选择这名角色的行动；同伴仍使用各自的计划。</p>}
      </>}
    <SubmissionCard runtime={runtime} controller={controller} /><ResultCard runtime={runtime} />
    {(runtime.error || runtime.actionError) && <p className="rc-stop-message" role="alert">{runtime.error || runtime.actionError}</p>}
    <div className={map ? 'rc-common-map-layout' : 'rc-common-flow'}>
      {map && <div className="rc-common-map-column">
        <div className="rc-map-actionbar" aria-label="地图操作">
          <strong>{safeMapLabel(view.map_display.title) || '当前战场'}</strong>
          <div className="rc-row">
            <button type="button" className={`rc-button ${mapMode === 'move' ? 'active' : ''}`} aria-pressed={mapMode === 'move'} disabled={!canMapMove}
              onClick={() => { controller.cancelPreview(); setPointSpell(null); setMapMode(current => current === 'move' ? null : 'move'); }}>点地移动</button>
            <button type="button" className={`rc-button ${mapMode === null ? 'active' : ''}`} aria-pressed={mapMode === null} disabled={!aimable}
              onClick={clearMapAim}>选目标</button>
            {(mapMode || runtime.preview || runtime.previewPending) && <button type="button" className="rc-button" disabled={runtime.pending || Boolean(runtime.submission)} onClick={clearMapAim}>取消选点</button>}
          </div>
          {mapMode === 'cast' && aimingSpell && <p role="status">正在选择{aimingSpell.name}的落点。点击地图后核对实际范围与费用。</p>}
        </div>
        <RuntimeMap view={view} runtime={runtime} controller={controller} mode={mapMode}
          canMove={canMapMove} canCast={canMapCast} chosenSpell={aimingSpell} chosenSlot={pointSpell?.slotLevel}
          selectedLayerId={layerId} onLayerChange={setLayerId} onSelectTarget={selectTarget} targetId={selected}
          onCastPoint={point => controller.castKnownAt(pointSpell.definitionId, point, pointSpell.slotLevel)} />
        {connections.length > 0 && <section className="rc-map-connections" aria-label="已知楼梯与通路"><h3>这一层的楼梯与通路</h3>
          {connections.map(item => <div className="rc-entry" key={item.connection_id}>
            <div><strong>{safeMapLabel(item.label) || '连接点'}</strong><p>前往{item.to_layer_label || layers?.find(row => row.layer_id === item.to_layer_id)?.label || '已知楼层'} · 移动 {feet(item.movement_cost_u)}</p>
              {!item.available && item.unavailable_reason && <p className="rc-muted">{runtimeErrorText({ message: item.unavailable_reason })}</p>}</div>
            <button type="button" className={`rc-button ${runtime.preview?.command?.connection_id === item.connection_id ? 'active' : ''}`} disabled={!controller.canAct() || busy || !item.available}
              onClick={() => { setMapMode('use_connection'); setPointSpell(null); void controller.useConnection(item.connection_id); }}>预览通过</button>
          </div>)}
        </section>}
      </div>}
      <div className="rc-common-action-column">
        {playerTurn && !windows.length && !reading && <div className="rc-player-actions" aria-label="战斗动作">
          <div className="rc-owned-resources"><strong>{owner}的资源</strong><span>主动作 {budget.actionRemaining} · 附赠 {budget.bonusRemaining} · 反应 {budget.reactionRemaining} · 移动 {feet(budget.movementRemaining)}</span></div>
          <div className="rc-row rc-target-row">
            <label>目标 <select aria-label="战斗目标" value={selected || ''} disabled={busy} onChange={event => selectTarget(event.target.value)}>
              {!battleTargets.length && <option value="">当前没有已知目标</option>}{battleTargets.map(row => <option value={row.entity_id} key={row.entity_id}>{labelFor(labels, row.entity_id)}</option>)}
            </select></label>
            <button className="rc-button end" disabled={!controller.canAct() || busy} onClick={() => void controller.endTurn()}>结束我的回合</button>
          </div>
          <SelectedAbilities view={view} controller={controller} busy={busy || runtime.advancing} targetId={selected} />
          {!view.own_body?.selected_abilities && <button className="rc-button" disabled={!selected || !controller.canAct() || busy} onClick={() => void controller.attackTarget(selected)}>攻击</button>}
          <details className="rc-action-fold"><summary>施法与场景能力</summary><CommonSpells view={view} controller={controller} busy={busy || runtime.advancing}
            targetId={map ? selected : undefined} onTargetChange={map ? selectTarget : undefined} onAimPoint={map ? aimSpell : undefined} onSelectionChange={map ? clearMapAim : undefined} /></details>
          {map ? <p className="rc-muted">移动用地图点地；法术可先选目标或选择地图落点，预览后再确认。</p>
            : <details className="rc-action-fold"><summary>移动</summary><div className="rc-actions rc-common-actions">
              <label>移动距离（尺） <input aria-label="移动距离（尺）" type="number" min="0.001" step="0.001" value={distance} disabled={busy}
                onChange={event => { setDistance(event.target.value); controller.cancelPreview(); }} /></label>
              <button className="rc-button" disabled={!canMove || busy} onClick={() => void controller.moveRelative(selected, 'approach', units)}>预览靠近</button>
              <button className="rc-button" disabled={!canMove || busy} onClick={() => void controller.moveRelative(selected, 'withdraw', units)}>预览拉开</button>
              {view.own_body?.selected_abilities?.features?.some(row => row.action === 'jump') && <>
                <button className="rc-button" disabled={!canMove || busy || !controller.knowsAbility('jump')}
                  onClick={() => void controller.jumpRelative(selected, 'approach', units)}>预览跳近</button>
                <button className="rc-button" disabled={!canMove || busy || !controller.knowsAbility('jump')}
                  onClick={() => void controller.jumpRelative(selected, 'withdraw', units)}>预览跳离</button>
              </>}
            </div></details>}
        </div>}
        <PreviewCard runtime={runtime} controller={controller} />
      </div>
    </div>
    <details className="rc-details rc-combat-reference"><summary>{playerTurn ? '查看场上距离与角色资料' : `查看${owner}的法术、能力与装备`}</summary>
      {!playerTurn && <><p className="rc-owned-resources"><strong>{owner}的资源</strong><span>主动作 {budget.actionRemaining} · 附赠 {budget.bonusRemaining} · 反应 {budget.reactionRemaining} · 移动 {feet(budget.movementRemaining)}</span></p>
        <CommonSpells view={view} controller={controller} busy={busy} readOnly /><SelectedAbilities view={view} controller={controller} busy={busy} readOnly /></>}
      {view.spatial?.relations?.map((row, index) => <p key={index}>{row.entity_ids.map(id => labelFor(labels, id)).join(' 与 ')}：{row.minimum_u === row.maximum_u ? feet(row.maximum_u) : `${feet(row.minimum_u)}—${feet(row.maximum_u)}`}</p>)}
    </details>
    {!reading && !windows.length && !companionHere && companion.companion && <details className="rc-details"><summary>查看{companionName(companion.companion)}的计划与沟通</summary>
      <CompanionIntent value={companion} controller={companionController} onAsk={askCompanion} embedded view={view} />
    </details>}
    {recentFacts.length > 0 && <ul className="rc-battle-summary" aria-label="最近战果">{recentFacts.map(row => <li key={row.public_id || row.seq}>{mechanicalLogText(row, labels)}</li>)}</ul>}
    <details className="rc-details rc-log" aria-label="战斗机械记录"><summary>查看结算明细</summary>
      <ol>{(view.mechanical_log || []).slice(-14).map(row => <li key={row.public_id || row.seq}>{mechanicalLogText(row, labels) === row.payload?.type ? '已记录一项战斗变化' : mechanicalLogText(row, labels)}</li>)}</ol>
      <details className="rc-details"><summary>内部事件记录</summary><pre>{JSON.stringify((view.mechanical_log || []).slice(-14), null, 2)}</pre></details>
    </details>
  </section>;
}
function SubmissionCard({ runtime, controller }) {
  const attempt = runtime.submission;
  if (!attempt) return null;
  const title = runtime.pending ? '正在提交…' : attempt.waitingForView ? '结果已确认 · 正在更新画面' : '结果待确认';
  return <section className="rc-submission" aria-label="操作进度" role="status" data-request-id={attempt.request_id}>
    <strong>{title}</strong>
    <p>{runtime.pending ? '请稍候，这次操作仍在等待结果。' : attempt.waitingForView ? '已经收到同一次操作的回执，等待对应的战斗状态。'
      : '引擎尚未返回这次操作的最终结果，正在自动查询。'}</p>
    {runtime.requestStateError && <p className="rc-muted">{runtime.requestStateError}</p>}
    {!runtime.pending && <div className="rc-row">
      <button type="button" className="rc-button" disabled={runtime.checkingSubmission} onClick={() => void controller.checkSubmission()}>查询结果</button>
      {runtime.retry && <button type="button" className="rc-button" disabled={runtime.checkingSubmission} onClick={() => void controller.retryLast()}>重试这一次</button>}
    </div>}
  </section>;
}

function ResultCard({ runtime }) {
  const result = runtime.lastResult, summary = resultSummary(result);
  if (!summary || runtime.submission) return null;
  const budget = result.budget ? grantSummary(result.budget) : null;
  return <section className="rc-result" aria-label="操作结果" data-request-id={result.request_id}>
    <strong>{summary.title}</strong><p>{summary.detail}</p>
    {budget && <p className="rc-muted">当前剩余：移动 {feet(budget.movementRemaining)} · 主动作 {budget.actionRemaining} · 附赠 {budget.bonusRemaining} · 交互 {budget.primary.interaction}</p>}
  </section>;
}

export function RuntimeCombatPanel({ controller, runtime, narrative = null, narrativePayload = null, narrativeEvent = null, companion = {}, companionController, onAskCompanion, externalReadGate = false, onReadNarrative }) {
  const view = runtime?.view;
  const [mode, setMode] = useState(null);
  const [castSlot, setCastSlot] = useState(null);
  const [layerId, setLayerId] = useState(null);
  const [expanded, setExpanded] = useState(false);
  const labels = useMemo(() => participantLabels(view), [view]);
  const resources = useMemo(() => grantSummary(view?.own_budget), [view]);
  const layers = useMemo(() => displayLayers(view), [view]);
  const selectedLayer = useMemo(() => selectedDisplayLayer(view, layerId, layers), [view, layerId, layers]);
  const connections = (view?.map_display?.connections || []).filter(item => item.entry_position?.layer_id === selectedLayer?.layer_id);
  const interactions = (view?.map_display?.interactions || []).filter(item => item.position?.layer_id === selectedLayer?.layer_id);
  const body = ownBodySummary(view?.own_body);
  const order = useMemo(() => [...(view?.participants || [])].sort((a, b) => (b.initiative_total ?? 0) - (a.initiative_total ?? 0)), [view]);
  const windows = view?.pending_options || [];
  const gate = view?.read_gate;
  useEffect(() => { setLayerId(null); setMode(null); setCastSlot(null); setExpanded(false); }, [view?.combat_id]);

  useEffect(() => {
    const command = runtime.preview?.command;
    if (['move', 'cast', 'attack', 'use_connection', 'interact'].includes(command?.action)) setMode(command.action);
    if (command?.action === 'cast' && command.slot_level) setCastSlot(command.slot_level);
  }, [runtime.preview]);

  useEffect(() => {
    if (view && (view.phase !== 'active_turn' || view.selected_actor_id !== runtime.playerId)) setMode(null);
  }, [view?.phase, view?.selected_actor_id, runtime.playerId]);

  if (!view) return null;
  if (view.kind === 'CommonPublicView') return <CommonCombatPanel controller={controller} runtime={runtime}
    narrative={narrative} narrativePayload={narrativePayload} narrativeEvent={narrativeEvent}
    companion={companion} companionController={companionController} onAskCompanion={onAskCompanion}
    externalReadGate={externalReadGate} onReadNarrative={onReadNarrative} />;
  const playable = controller.canAct() && !runtime.pending && !runtime.previewPending && !runtime.error && !runtime.submission;
  const aimable = (controller.canAim?.() ?? controller.canAct()) && !runtime.pending && !runtime.error && !runtime.submission;
  const canAdvance = controller.canAdvance() && !runtime.pending && !runtime.previewPending && !runtime.error && !runtime.submission;
  const slots = resources.slots.filter(slot => slot.remaining > 0);
  const knownSpells = Array.isArray(view.known_spells) ? view.known_spells : [];
  const pointSpells = knownSpells.filter(spell => spell.executable && spell.selection === 'point');
  const chosenSpell = pointSpells[0] || null;
  const castable = chosenSpell ? slots.filter(slot => Number(slot.level) >= Number(chosenSpell.minimum_slot || 0)) : [];
  const chosenSlot = castable.find(slot => String(slot.level) === String(castSlot))?.level || castable[0]?.level || null;
  const reasons = [];
  if (!aimable) {
    if (runtime.error) reasons.push('战斗状态暂时没有同步');
    else if (runtime.submission) reasons.push('等待这次操作的结果确认');
    else if (view.phase === 'awaiting_reaction') reasons.push('正在等待你回应反应窗口');
    else if (view.phase === 'awaiting_round_read') reasons.push('先完成轮末阅读门');
    else if (view.selected_actor_id !== runtime.playerId) reasons.push('现在是同伴或敌人的回合');
    else reasons.push('当前不能提交战斗操作');
  } else {
    if (resources.actionRemaining <= 0) reasons.push('主动作已用完');
    if (resources.movementRemaining <= 0) reasons.push('本回合移动已用完');
    if (pointSpells.length === 0) reasons.push('没有已接点选法术');
    else if (castable.length === 0) reasons.push(`没有 ${chosenSpell.minimum_slot} 环以上法术位`);
  }
  const canAttack = aimable && resources.actionRemaining > 0;
  const canMove = aimable && resources.movementRemaining > 0;
  const canCast = aimable && resources.actionRemaining > 0 && castable.length > 0;

  const chooseMode = next => {
    setMode(current => current === next ? null : next);
    controller.cancelPreview();
  };
  return <section className={`runtime-combat ${expanded ? 'rc-expanded' : ''}`} aria-label="完整战斗界面"
    onKeyDown={event => { if (expanded && event.key === 'Escape') { event.stopPropagation(); setExpanded(false); } }}>
    <header className="rc-head">
      <div className="rc-title">
        <span className="eyebrow">{view.map_display?.title || 'T-057 · 训练场'}</span>
        <strong>第 {view.round} 回合 · {phaseLabel(view)}</strong>
        <span className="rc-turn">{actorTurnText(view, labels, runtime.playerId)}</span>
      </div>
      <div className="rc-body-stat">
        <span>生命 <b>{body.hp} / {body.max}</b></span>
        {body.temp > 0 && <span>临时 <b>{body.temp}</b></span>}
        {body.conditions.length > 0 && <span className="rc-conditions">{body.conditions.join(' · ')}</span>}
        <span className="rc-stage">{view.map_display ? '隔离战斗' : '隔离训练场'}</span>
        <button type="button" className="rc-button rc-expand" aria-expanded={expanded} onClick={() => setExpanded(value => !value)}>{expanded ? '收回地图' : '展开战斗地图'}</button>
      </div>
    </header>
    <div className="rc-body">
      <RuntimeMap view={view} runtime={runtime} controller={controller} mode={mode}
        canMove={canMove} canAttack={canAttack} canCast={canCast} chosenSpell={chosenSpell} chosenSlot={chosenSlot}
        selectedLayerId={layerId} onLayerChange={setLayerId} />
      <aside className="rc-side">
        <div className="rc-order" aria-label="先攻顺序">
          {order.map(participant => <span key={participant.entity_id} title={`${labelFor(labels, participant.entity_id)} · 生命 ${participant.hp}/${participant.max_hp} · AC ${participant.ac} · ${attackCountText(participant)}`}
            className={`rc-order-chip ${seatOf(participant)} ${participant.entity_id === view.selected_actor_id ? 'current' : ''}`}>
            <span>{labelFor(labels, participant.entity_id)}<small>先攻</small><b>{participant.initiative_total}</b></span>
            <small>{participant.hp}/{participant.max_hp} · AC {participant.ac} · 攻 {participant.attacks_per_action || 1}</small>
          </span>)}
        </div>
        {runtime.error && <div className="rc-error" role="alert">{runtime.error}<button type="button" className="rc-link" onClick={() => controller.reprobe()}>重新读取</button></div>}
        <SubmissionCard runtime={runtime} controller={controller} />
        <ResultCard runtime={runtime} />
        <AutoReactionNote runtime={runtime} labels={labels} />
        {windows.length > 0 && windows.map(window => <WindowCard key={window.window_id} window={window} runtime={runtime} controller={controller} />)}
        {(view.phase === 'awaiting_round_read' || hasPendingRuntimeReading(view)) && (externalReadGate ? <ReadingLocation view={view} onReadNarrative={onReadNarrative} /> : <GateCard view={view} runtime={runtime} controller={controller} narrative={narrative} narrativePayload={narrativePayload} narrativeEvent={narrativeEvent} />)}
        {view.phase !== 'awaiting_round_read' && !hasPendingRuntimeReading(view) && canAdvance && <AdvanceCard view={view} runtime={runtime} controller={controller} labels={labels} />}
        {view.phase !== 'awaiting_round_read' && !hasPendingRuntimeReading(view) && !canAdvance && !windows.length && <>
          <div className="rc-resources" aria-label="本回合资源">
            <span className={resources.actionRemaining > 0 ? '' : 'spent'}>主动作 <b>{resources.actionRemaining}</b></span>
            <span className={resources.bonusRemaining > 0 ? '' : 'spent'}>附赠 <b>{resources.bonusRemaining}</b></span>
            <span className={resources.reactionRemaining > 0 ? '' : 'spent'}>反应 <b>{resources.reactionRemaining}</b></span>
            <span className={resources.movementRemaining > 0 ? '' : 'spent'}>移动 <b>{feet(resources.movementRemaining)}</b></span>
            <span className="attack-count">每动作攻击 <b>{view.own_budget?.attacks_per_action || 1}</b></span>
            {resources.classResources.map(resource => <span key={resource.name} className={resource.remaining > 0 ? 'class-resource' : 'spent class-resource'}>{resource.name} <b>{resource.remaining}</b> / {resource.capacity}</span>)}
            {resources.slots.map(slot => <span key={slot.level} className={slot.remaining > 0 ? 'spell-slot' : 'spent spell-slot'}>{slot.level} 环法术位 <b>{slot.remaining}</b> / {slot.capacity}</span>)}
          </div>
          <div className="rc-actions" aria-label="战斗动作">
            <button type="button" className={`rc-button ${mode === 'attack' ? 'active' : ''}`} aria-pressed={mode === 'attack'} disabled={!canAttack} title={canAttack ? '' : reasons.join('；')} onClick={() => chooseMode('attack')}>攻击</button>
            <button type="button" className={`rc-button ${mode === 'move' ? 'active' : ''}`} aria-pressed={mode === 'move'} disabled={!canMove} title={canMove ? '' : reasons.join('；')} onClick={() => chooseMode('move')}>移动</button>
            <button type="button" className={`rc-button ${mode === 'cast' ? 'active' : ''}`} aria-pressed={mode === 'cast'} disabled={!canCast} title={canCast ? '' : reasons.join('；')} onClick={() => chooseMode('cast')}>施法</button>
            <button type="button" className="rc-button end" disabled={!playable} onClick={() => void controller.endTurn()}>结束回合</button>
          </div>
          {reasons.length > 0 && <ul className="rc-reasons muted">{reasons.map(reason => <li key={reason}>{reason}</li>)}</ul>}
          {(connections.length > 0 || interactions.length > 0) && <section className="rc-entries" aria-label="楼梯与机关">
            <strong>这一层的楼梯与机关</strong>
            {connections.map(item => <div className="rc-entry" key={item.connection_id}>
              <div><b>{safeMapLabel(item.label) || '连接点'}</b><p>前往{item.to_layer_label || layers?.find(layer => layer.layer_id === item.to_layer_id)?.label || '已知楼层'} · 移动 {feet(item.movement_cost_u)}</p>
                {!item.available && item.unavailable_reason && <p className="rc-muted">{runtimeErrorText({ message: item.unavailable_reason })}</p>}</div>
              <button type="button" className={`rc-button ${runtime.preview?.command?.connection_id === item.connection_id ? 'active' : ''}`} disabled={!playable || !item.available}
                onClick={() => { setMode('use_connection'); void controller.useConnection(item.connection_id); }}>使用连接点</button>
            </div>)}
            {interactions.map(item => <div className="rc-entry" key={item.interaction_id}>
              <div><b>{safeMapLabel(item.label) || '已知机关'}</b>{!item.available && item.unavailable_reason && <p className="rc-muted">{runtimeErrorText({ message: item.unavailable_reason })}</p>}</div>
              <button type="button" className={`rc-button ${runtime.preview?.command?.interaction_id === item.interaction_id ? 'active' : ''}`} disabled={!playable || !item.available}
                onClick={() => { setMode('interact'); void controller.interact(item.interaction_id); }}>查看操作</button>
            </div>)}
          </section>}
          {mode === 'attack' && <div className="rc-targets" aria-label="攻击目标">
            {(view.participants || []).filter(participant => seatOf(participant) === 'foe').map(participant =>
              <button type="button" key={participant.entity_id} className={`rc-target ${seatOf(participant)}`} disabled={!canAttack || runtime.pending}
                onClick={() => void controller.attackTarget(participant.entity_id)}>{labelFor(labels, participant.entity_id)}
                <small>生命 {participant.hp}/{participant.max_hp} · AC {participant.ac} · {attackCountText(participant)}</small></button>)}
            <p className="rc-note">选择已交战敌人将执行常规攻击；先由服务端核对合法性，特殊费用仍保留确认。</p>
          </div>}
          {mode === 'cast' && <div className="rc-spells" aria-label="施法选择">
            <div className="rc-spell">
              <div><strong>{chosenSpell?.name || '没有已接的点选法术'}</strong><p>{chosenSpell ? `已接执行器 · 最少 ${chosenSpell.minimum_slot} 环 · 点选落点` : '当前已知法术里没有已接的点选法术，不能扣费施放。'}</p></div>
              {chosenSpell && <label>法术位
                <select aria-label="法术位环级" value={chosenSlot || ''} onChange={event => { setCastSlot(event.target.value); controller.cancelPreview(); }} disabled={runtime.pending || Boolean(runtime.submission)}>
                  {castable.map(item => <option key={item.level} value={item.level}>{item.level} 环（剩 {item.remaining}）</option>)}
                </select>
              </label>}
            </div>
            {chosenSpell && castable.length === 0 && <p className="rc-muted">没有可用的 {chosenSpell.minimum_slot} 环以上法术位。</p>}
            <details className="rc-known-spells">
              <summary>已知 / 已接法术</summary>
              <ul>
                {knownSpells.map(spell => <li key={spell.definition_id} className={spell.executable ? 'executable' : 'unsupported'}>
                  <span>{spell.name}</span>
                  <small>{spell.minimum_slot > 0 ? `${spell.minimum_slot} 环` : '戏法'} · {spell.executable ? `已接执行器（${spell.selection === 'point' ? '点选' : spell.selection === 'entities' ? '选目标' : '路径'}）` : '尚未接执行器'}</small>
                </li>)}
                {knownSpells.length === 0 && <li className="muted">这名角色没有已知法术。</li>}
              </ul>
            </details>
          </div>}
        </>}
        <PreviewCard runtime={runtime} controller={controller} />
        {runtime.actionError && <div className="rc-error" role="alert">{runtime.actionError}
          {runtime.retry && <button type="button" className="rc-link" disabled={runtime.pending} onClick={() => void controller.retryLast()}>重试提交</button>}
        </div>}
        <section className="rc-log" aria-label="战斗机械记录">
          <div className="rc-card-head"><span className="eyebrow">COMBAT LOG</span><strong>战斗记录</strong></div>
          <details><summary>展开最近的结算明细</summary><ol>
            {(view.mechanical_log || []).slice(-14).map(entry => <li key={entry.public_id || entry.seq}>{mechanicalLogText(entry, labels)}</li>)}
            {(view.mechanical_log || []).length === 0 && <li className="muted">还没有机械记录。</li>}
          </ol></details>
          <p className="rc-note">这里只显示服务端已公开的战斗事实；正文在阅读区。</p>
        </section>
      </aside>
    </div>
  </section>;
}
