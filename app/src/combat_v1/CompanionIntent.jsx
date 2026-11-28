import React from 'react';
import { feet, participantLabels } from './runtime-format.js';
import { companionName, companionProgress } from './combat-presentation.js';

const PHASE = {
  not_formed: '等待形成行动计划', generating: '正在考虑行动', ready: '计划已准备好',
  complete: '计划步骤已完成', awaiting_decision: '有一个重要决定待沟通',
  decision_received: '已收到决定，等待重新考虑', outcome_unknown: '上次考虑的结果尚未确认',
  interrupted: '上次考虑已中断', local_pending: '原选择待补回本地',
  failed: '上次考虑未成功', invalid_output: '上次回复格式不正确',
  needs_reconsideration: '行动计划暂停', awaiting_capability: '行动所需能力尚不可执行',
  cancelled: '本次考虑已取消', clarification_required: '需要明确沟通对象',
  response_choice_required: '等待决定这次回应', generating_response: '正在考虑这次回应',
  response_ready: '回应已准备好，可以继续原动作',
};

export function CompanionIntent({ value = {}, controller, onAsk, embedded = false, current = false, actorName, view }) {
  const c = value.companion;
  if (!c) return null;
  const name = companionName(c, actorName || '同伴');
  const detail = c.stop_detail;
  const targetLabel = participantLabels(view).get(detail?.target_id) || detail?.target_name;
  const originalStep = [detail?.action_name, detail?.weapon_name].filter(Boolean).join(' · ');
  const showRange = detail?.code === 'OUT_OF_RANGE' && Number.isFinite(detail.distance_u) && Number.isFinite(detail.range_u);
  const distanceLabel = Number.isFinite(detail?.minimum_distance_u) && detail.minimum_distance_u !== detail.distance_u
    ? `${feet(detail.minimum_distance_u)}—${feet(detail.distance_u)}` : feet(detail?.distance_u);
  const progress = companionProgress(c);
  const unknown = c.model_outcome === 'outcome_unknown' || c.phase === 'outcome_unknown';
  const canQuery = Boolean(value.ticket || c.request_id || c.response_request_id);
  const canRecover = c.can_recover_locally || value.lookup?.recovery === 'game.open';
  const primaryForm = !['ready', 'response_ready'].includes(c.phase) && !unknown && !canRecover;
  return <section className={`rc-companion-intent ${embedded ? 'embedded' : ''}`} aria-label={`${name}的选择`}>
    <div className="rc-companion-heading"><strong>{embedded ? PHASE[c.phase] || '选择状态待确认' : `${name} · ${PHASE[c.phase] || '选择状态待确认'}`}</strong>
      {progress && <span className="rc-plan-progress">已完成 {progress.completed} / {progress.planned} 步</span>}</div>
    {(originalStep || targetLabel) && <p><strong>{originalStep || '原步骤'}</strong>{targetLabel ? ` → ${targetLabel}` : ''}</p>}
    {showRange && <p className="rc-stop-message" role="status">目标距离 {distanceLabel}；当前作用范围 {feet(detail.range_u)}。</p>}
    {detail?.message && !showRange && <p className="rc-stop-message" role="status">{detail.message}</p>}
    {detail?.source === 'current_preview' && <p className="rc-muted">这是按当前局势核对的结果，原选择记录保留。</p>}
    {!detail?.message && c.phase === 'needs_reconsideration' && <p>原计划停在这里，需要根据当前局势重新考虑。</p>}
    {!detail?.message && c.phase === 'failed' && <p>这次考虑没有得到可用计划。可以查询原记录，或明确重新考虑。</p>}
    {!detail?.message && c.phase === 'invalid_output' && <p>这次回复没有通过行动计划的格式核对。可以查询原记录，或明确重新考虑。</p>}
    {!detail?.message && c.phase === 'awaiting_capability' && <p>这项行动所需的执行方式还未接入，后续动作暂停。</p>}
    {current && c.phase === 'complete' && <p>计划步骤已完成，但当前仍是{name}的回合。请让其重新考虑剩余行动。</p>}
    {c.clarification && <p>请在下方沟通框补充可以辨认的对象。</p>}
    {c.decision && <p>{c.decision.summary}</p>}
    {unknown && <p>原调用可能已计费；查询原记录不会重新调用模型。</p>}
    {value.ticket && <p>本次沟通的结果尚未确认，请先查询原记录。</p>}
    <div className="rc-row rc-companion-actions">
      {c.phase === 'awaiting_decision' && c.decision && <button className="rc-button primary" type="button" disabled={value.busy} onClick={() => onAsk?.(c.decision)}>就这个决定沟通</button>}
      {canRecover && <button className="rc-button primary" type="button" disabled={value.busy} onClick={() => void controller.recover()}>补回原选择（不重新调用）</button>}
      {canQuery && <button className={`rc-button ${(unknown || value.ticket) && !canRecover ? 'primary' : ''}`} type="button" disabled={value.busy} onClick={() => void controller.query()}>查询原选择</button>}
      {c.can_form && !value.ticket && <button className={`rc-button ${primaryForm ? 'primary' : ''}`} type="button" disabled={value.busy} onClick={() => void controller.form(unknown)}>
        {unknown ? '另开一次考虑（可能再次计费）' : `${c.phase === 'not_formed' ? '考虑行动' : '重新考虑'}（调用模型）`}</button>}
      {c.can_reconsider_response && !value.ticket && <button className={`rc-button ${unknown ? '' : 'primary'}`} type="button" disabled={value.busy} onClick={() => void controller.form(unknown, c.response_window_id)}>
        {unknown ? '另开这次回应（可能再次计费）' : '考虑这次回应（调用模型）'}</button>}
    </div>
    {c.can_save_response_material && <div className="rc-response-material">
      <label>补充这次回应的话<textarea rows={2} maxLength={3000} value={value.windowDraft || ''} onChange={event => controller.setWindowText(event.target.value)} /></label>
      <button className={`rc-button ${c.response_material_required ? 'primary' : ''}`} type="button" disabled={value.busy || Boolean(value.ticket) || !value.windowDraft?.trim() || value.windowDraftWindow !== c.response_window_id}
        onClick={() => void controller.saveWindowMaterial()}>保存这句话（不调用模型）</button>
      <p className="rc-muted">原动作和已支付的部分保留。保存后，再让其考虑这次回应。</p>
    </div>}
    {c.response_material_required && <p>先补充这次回应的新意思，再让其考虑。</p>}
    {value.error && <p className="rc-stop-message" role="alert">{value.error}</p>}
    {value.lookup && <p className="rc-muted" role="status">{['committed', 'committed_pending'].includes(value.lookup.status)
      ? '已找到原选择记录；当前能否继续，以上方状态为准。' : '原结果仍未确认，尚未重新调用。'}</p>}
    <details className="rc-details"><summary>原选择与沟通记录</summary>
      {showRange && detail.message && <p className="rc-muted">{detail.message}</p>}
      {detail && <dl className="rc-stop-details">
        {detail.action_name && <><dt>原步骤</dt><dd>{detail.step_number ? `第 ${detail.step_number} 步 · ` : ''}{detail.action_name}</dd></>}
        {targetLabel && <><dt>对象</dt><dd>{targetLabel}</dd></>}
        {detail.weapon_name && <><dt>武器</dt><dd>{detail.weapon_name}</dd></>}
        {Number.isFinite(detail.distance_u) && <><dt>距离</dt><dd>{distanceLabel}</dd></>}
        {Number.isFinite(detail.range_u) && <><dt>当前作用范围</dt><dd>{feet(detail.range_u)}</dd></>}
        {detail.code && <><dt>规则记录</dt><dd>{detail.code}</dd></>}
        {detail.reason && <><dt>停止记录</dt><dd>{detail.reason}</dd></>}
      </dl>}
      {(c.responses || []).map((row, index) => <p key={row.source_event_id || index}>{row.reply}</p>)}
      {(c.response_materials || []).map(row => <p key={row.source_event_id}>{row.text}</p>)}
      {(c.commitments || []).map(request => <p key={request.source_event_id}>{request.text}{c.can_withdraw_request && <button type="button" className="rc-link" disabled={value.busy || Boolean(value.ticket)} onClick={() => void controller.withdrawRequest(request.source_event_id)}>撤回这项请求</button>}</p>)}
      {c.request_id && <p className="rc-muted">原请求：{c.request_id}</p>}
      {c.call_id && <p className="rc-muted">调用记录：{c.call_id}</p>}
      {value.ticket && value.lookup && <button className="rc-button" type="button" disabled={value.busy} onClick={() => controller.clearUncertainForNew()}>保留原记录，准备新的明确请求</button>}
    </details>
  </section>;
}
