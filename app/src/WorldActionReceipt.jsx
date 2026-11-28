import React from 'react';
import { effectiveEvents } from './events.js';
import { ModelOutcomeNotice } from './ModelOutcomeNotice.jsx';
import { originalModelRequest } from './model-outcome.js';

export function publicActionReceipts(events = [], callId = null) {
  const view = effectiveEvents(events), byId = new Map(view.map(event => [event.event_id, event]));
  const rendered = new Map(), requests = new Map(), started = new Map(), failures = new Map();
  for (const event of view) {
    if (event.type === 'narration.rendered') for (const id of event.payload?.action_receipt_ids || []) rendered.set(id, event);
    if (event.type === 'action.narration_requested') for (const id of event.payload?.receipt_event_ids || []) requests.set(id, event);
    if (event.type === 'action.narration_started') started.set(event.causation_id, event);
    if (['beat.failed', 'beat.cancelled'].includes(event.type)) failures.set(event.causation_id, event);
  }
  const result = [], seen = new Set();
  for (const event of view) {
    const body = event.payload, source = byId.get(body?.source_event_id);
    if (event.type !== 'action.receipt' || body?.schema !== 'public-action-receipt/1' || !source
        || source.source !== 'engine' || source.type !== body.source_type
        || !['world.runtime', 'engine.journey'].includes(source.type) || seen.has(source.event_id)) continue;
    seen.add(source.event_id);
    const request = requests.get(event.event_id), attempt = started.get(request?.event_id);
    const candidate = failures.get(request?.event_id);
    const failure = candidate && (!attempt || candidate.seq > attempt.seq) ? candidate : null;
    const narration = rendered.get(event.event_id);
    const phase = narration ? 'complete' : failure ? 'failed' : attempt && callId === attempt.payload?.call_id ? 'generating'
      : body.narration_mode === 'deferred' ? 'deferred' : attempt ? 'unconfirmed' : 'pending';
    result.push({ event, source, request, attempt, failure, narration, phase });
  }
  return result;
}

export function WorldActionReceipt({ item, state, client, onOpenDirector, canContinue = true, historical = false }) {
  const { event, source, request, failure, narration, phase } = item;
  const body = event.payload, subject = (body.targets || []).join('、');
  const disabled = !canContinue || state.readOnly || state.loading || state.submitting || !state.connected || state.endpoint.status !== 'ready'
    || Boolean(state.call) || Boolean(state.recovery) || state.sidebarImporting;
  const retry = (confirmUnknown = false) => client.submit({ kind: 'ui', action_narration: {
    receipt_event_id: event.event_id, scope: { game_id: state.game.game_id, branch_id: state.game.branch_id, session_id: state.game.session_id },
    ...(confirmUnknown ? { confirm_unknown: true } : {}) } });
  const unknown = failure?.payload?.delivery?.state === 'outcome_unknown';
  const requestId = failure ? originalModelRequest(failure, state.events) : null;
  const card = <article className={`world-action-receipt ${historical ? 'historical' : ''}`} data-action-source={source.event_id}
    aria-label={`${body.action_name}的已结算回执`}>
    <div className="world-receipt-outcome">{(body.summary || []).map((text, index) => <p key={index}>{text}</p>)}</div>
    <div className="world-receipt-facts">
      {body.actor_name && <span>行动者：{body.actor_name}</span>}
      {Number.isInteger(body.duration_seconds) && <span>时间 +{body.duration_seconds} 秒</span>}
      {Array.isArray(body.costs) ? <span>实际费用：{body.costs.length ? body.costs.map(cost => `${cost.label} ×${cost.amount}`).join('、') : '无资源费用'}</span>
        : <span>本次资源费用未提供</span>}
    </div>
    <div className="world-receipt-narration" role={historical ? undefined : 'status'} aria-live={historical ? undefined : 'polite'}>
      <p className="world-receipt-next">{phase === 'complete' ? '本次结果已由正文承接。' : phase === 'generating' ? '行动已生效，正在生成本次结果的叙述。'
        : phase === 'failed' ? '行动已生效，叙述未完成。资源、骰值与时间保留原结算。'
        : phase === 'deferred' ? '准备结果已保存，将随下一拍带入。' : phase === 'unconfirmed' ? '行动已生效，原叙述状态待核对。'
        : '行动已生效，等待承接本次结果。'}</p>
      {narration && <button type="button" className="text-button" onClick={() => document.getElementById(`narration-${narration.event_id}`)?.scrollIntoView({ block: 'center' })}>查看承接正文</button>}
      {['pending', 'unconfirmed'].includes(phase) && state.directorPending && request && onOpenDirector
        ? <button type="button" className="text-button" onClick={onOpenDirector}>处理本次导演工作</button>
        : ['pending', 'unconfirmed', 'failed'].includes(phase) && !unknown && <button type="button" className="button small" disabled={disabled}
          onClick={() => void retry()}>{phase === 'failed' ? '仅重试叙述' : '继续本次结果的叙述'}</button>}
      {unknown && <ModelOutcomeNotice scope={state.game} requestId={requestId} delivery={failure.payload.delivery} disabled={disabled}
        onQuery={id => client.lookupRequest(id)} onRecover={id => client.recoverModelRequest(id)}
        onNew={() => retry(true)} newLabel="仅重试叙述（新调用）" />}
    </div>
  </article>;
  const phaseLabel = phase === 'complete' ? '正文已承接' : phase === 'deferred' ? '准备已保存' : phase === 'generating' ? '承接中'
    : phase === 'failed' ? '叙述未完成 · 展开恢复' : phase === 'unconfirmed' ? '叙述状态待核对' : '待承接';
  return <details id={`action-receipt-${source.event_id}`} className={`world-receipt-history compact-receipt ${historical ? 'historical' : ''}`}>
    <summary><span aria-hidden="true">✓</span> {body.outcome_kind === 'interrupted' ? '已保存 · 动作中断' : '已生效'} · {body.action_name}{subject ? ` → ${subject}` : ''}<small>{phaseLabel}</small></summary>{card}
  </details>;
}
