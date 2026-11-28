import React, { useEffect, useState } from 'react';
import { effectiveEvents } from './events.js';

const terminal = phase => ['committed', 'cancelled', 'context_changed'].includes(phase);
const sameBranch = (a, b) => a?.game_id === b?.game_id && a?.branch_id === b?.branch_id;
const sameScope = (a, b) => sameBranch(a, b) && typeof a?.session_id === 'string' && a.session_id === b?.session_id;
const unavailable = state => state.readOnly || state.loading || state.submitting || !state.connected || state.endpoint?.status !== 'ready'
  || Boolean(state.call) || Boolean(state.recovery) || state.openFailure || state.sidebarImporting;

export function journeyInputItems(events = [], game) {
  const view = effectiveEvents(events), byId = new Map(view.map(event => [event.event_id, event])), latest = new Map();
  for (const event of view) {
    if (event.type !== 'journey.input_state' || event.source !== 'engine' || event.payload?.schema !== 'journey-input/1') continue;
    const body = event.payload, input = byId.get(body.input_event_id);
    if (input?.type !== 'player.action' || input.source !== 'player' || !sameBranch(input, event)) continue;
    let actorRequest = null;
    if (body.actor_action_request_id != null) {
      const requests = view.filter(row => row.type === 'actor.action_requested' && row.source === 'narrator'
        && row.payload?.request_id === body.actor_action_request_id && row.payload?.input_event_id === input.event_id
        && sameBranch(row, event) && row.causation_id === input.event_id);
      if (typeof body.actor_action_request_id !== 'string' || body.actor_action_request_id !== body.journey_request_id
          || requests.length !== 1 || typeof body.actor_id !== 'string' || !body.actor_id
          || input.payload?.actor_id !== body.actor_id || requests[0].payload.actor_id !== body.actor_id
          || requests[0].payload.proposal?.actor_id !== body.actor_id || event.causation_id !== input.event_id) continue;
      actorRequest = requests[0];
      const ticket = body.ticket;
      if (ticket && (ticket.actor_id !== body.actor_id || ticket.intent?.request_id !== body.journey_request_id
          || !sameBranch(ticket.scope, event) || !['journey.travel', 'journey.wait'].includes(ticket.intent?.action_id))) continue;
    } else if (input.payload?.journey_input_candidate !== true) continue;
    latest.set(body.input_event_id, { event, input, actorRequest });
  }
  return [...latest.values()].map(({ event, input, actorRequest }) => {
    const body = event.payload;
    const source = view.find(row => row.type === 'engine.journey' && row.source === 'engine'
      && sameBranch(row, event) && row.payload?.receipt?.request_id === body.journey_request_id && row.payload.input_event_id === body.input_event_id);
    return { event, input, actorRequest, body, source, phase: source ? 'committed'
      : !sameBranch(event, game) || body.phase === 'committed' ? 'context_changed' : body.phase };
  });
}

function currentItem(client, original) {
  const state = client.getSnapshot();
  if (unavailable(state) || !sameBranch(original.event, state.game) || typeof state.game?.session_id !== 'string') return null;
  const item = journeyInputItems(state.events, state.game).find(row => row.event.event_id === original.event.event_id
    && row.body.journey_request_id === original.body.journey_request_id);
  if (!item || terminal(item.phase) || item.body.actor_id !== original.body.actor_id
      || item.actorRequest?.event_id !== original.actorRequest?.event_id) return null;
  return { state, item, scope: { game_id: state.game.game_id, branch_id: state.game.branch_id, session_id: state.game.session_id } };
}

function preparedFor(item, state, declarationId) {
  const { body } = item, ticket = body.ticket;
  return Boolean(item.actorRequest && item.phase === 'confirm' && sameScope(ticket?.scope, state.game)
    && ticket.actor_id === body.actor_id && ticket.intent?.request_id === body.actor_action_request_id
    && Number.isSafeInteger(ticket.expected_revision) && ticket.expected_revision === state.revision
    && typeof ticket.intent.clock_declaration_id === 'string' && ticket.intent.clock_declaration_id === declarationId
    && body.declarations?.some(row => row.id === declarationId));
}

function ClockConfirmation({ item, state, client, canWrite, actors }) {
  const { event, body, phase } = item;
  const [declarationId, setDeclarationId] = useState(body.ticket?.intent?.clock_declaration_id || '');
  const [submitted, setSubmitted] = useState(null);
  useEffect(() => { setDeclarationId(body.ticket?.intent?.clock_declaration_id || ''); setSubmitted(null); }, [event.event_id]);
  const declarations = Array.isArray(body.declarations) ? body.declarations : [];
  const actor = actors.find(row => row.actor_id === body.actor_id);
  const waiting = ['executing', 'pending', 'unknown'].includes(phase);
  const unconfirmed = state.lastAction?.body?.journey_input?.input_event_id === body.input_event_id
    && state.lastAction.body.journey_input.operation === 'confirm';
  const mayConfirm = !unavailable(state) && canWrite && actor?.can_control === true && actor.can_view === true
    && submitted !== event.event_id && !unconfirmed && preparedFor(item, state, declarationId);
  const send = (operation, extra = {}) => {
    const current = currentItem(client, item);
    if (!current) return;
    const fresh = current.item;
    if (extra.declaration_id && !fresh.body.declarations?.some(row => row.id === extra.declaration_id)) return;
    if (operation === 'confirm') {
      if (!mayConfirm || !preparedFor(fresh, current.state, declarationId)) return;
      setSubmitted(event.event_id);
    } else if (operation === 'cancel' && (!canWrite || !['clarify', 'confirm', 'blocked', 'not_found'].includes(fresh.phase))) return;
    return client.submit({ kind: 'ui', journey_input: { scope: current.scope, input_event_id: fresh.body.input_event_id,
      state_event_id: fresh.event.event_id, operation, ...extra } });
  };
  const chosen = declarations.some(row => row.id === declarationId) ? { declaration_id: declarationId } : {};
  return <section className="natural-clock-choice" aria-label="原自然行动的游戏钟确认">
    <div className="clock-choice-heading"><strong>{waiting || phase === 'not_found' ? '原行动待核对' : body.ticket?.intent?.clock_declaration_id || phase === 'clarify' && declarations.length > 0 ? '本局起始时间尚未确定' : '原行动待核对'}</strong>
      {actor?.name && <small>{actor.name}的原行动</small>}</div>
    {body.message && <p>{body.message}</p>}
    {!waiting && declarations.length > 0 && <label>开局游戏钟 <select aria-label="本次采用的真实游戏钟声明" value={declarationId}
      disabled={unavailable(state)} onChange={change => setDeclarationId(change.target.value)}>
      <option value="">请选择已有声明</option>{declarations.map(row => <option key={row.id} value={row.id}>{row.name}</option>)}
    </select></label>}
    {phase === 'confirm' && (!sameScope(body.ticket?.scope, state.game) || body.ticket?.expected_revision !== state.revision)
      && <p>会话或状态已有变化，先查询更新原预览。</p>}
    <div className="clock-choice-actions">
      {phase === 'confirm' && body.ticket?.intent?.clock_declaration_id && <button type="button" className="button small" disabled={!mayConfirm}
        onClick={() => void send('confirm', chosen)}>采用此游戏钟</button>}
      <button type="button" className="text-button" disabled={unavailable(state)} onClick={() => void send('query', waiting ? {} : chosen)}>
        {!waiting && declarationId && declarationId !== body.ticket?.intent?.clock_declaration_id ? '核对此游戏钟' : '查询原请求'}</button>
      {['clarify', 'confirm', 'blocked', 'not_found'].includes(phase) && <button type="button" className="text-button"
        disabled={unavailable(state) || !canWrite} onClick={() => void send('cancel')}>取消未执行的选择</button>}
    </div>
    {(submitted === event.event_id || unconfirmed) && <p role="status">确认已送出；先查询原结果，再按真实记录继续。</p>}
  </section>;
}

// Only recorded, source-bound decisions are shown here; no text is parsed.
export function JourneyInputCard({ item, state, client, canWrite = false, actors = [], onOpenPending }) {
  const { event, body, phase } = item;
  if (terminal(phase)) return null;
  if (item.actorRequest) return <ClockConfirmation key={event.event_id} item={item} state={state} client={client} canWrite={canWrite} actors={actors} />;
  const send = operation => {
    const current = currentItem(client, item);
    if (!current || operation === 'cancel' && !['clarify', 'confirm', 'blocked', 'not_found'].includes(current.item.phase)) return;
    return client.submit({ kind: 'ui', journey_input: { input_event_id: body.input_event_id, state_event_id: event.event_id,
      operation, scope: current.scope } });
  };
  return <details className="legacy-journey-lookup"><summary>原行程请求 · 查询记录</summary>
    <p>{body.message || '旧请求保留原来源；当前行动请直接写入正文。'}</p>
    <button type="button" className="text-button" disabled={unavailable(state)} onClick={() => void send('query')}>查询原行程结果</button>
    {['clarify', 'confirm', 'blocked', 'not_found'].includes(phase) && <button type="button" className="text-button" disabled={unavailable(state)} onClick={() => void send('cancel')}>取消旧的未执行选择</button>}
    {body.pending && onOpenPending && <button type="button" className="text-button" onClick={onOpenPending}>原回应／补问</button>}
  </details>;
}

export const LegacyJourneyLookup = JourneyInputCard;
