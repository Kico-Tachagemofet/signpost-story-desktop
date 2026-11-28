import { effectiveEvents } from './events.js';

export const openingStatuses = ['not_started', 'running', 'awaiting_director', 'cancelling', 'failed', 'cancelled', 'completed', 'stale', 'unavailable'];
export const openingScope = state => ({ game_id: state.game?.game_id || null, branch_id: state.game?.branch_id || null, scene_id: state.game?.scene?.scene_id || null });
export const sameOpeningGame = (state, source) => Boolean(source?.game_id && source.game_id === state.game?.game_id && source.branch_id === state.game?.branch_id);
export const sameOpeningScene = (state, source) => sameOpeningGame(state, source) && (source.scene_id ?? source.expected_scene_id ?? null) === (state.game?.scene?.scene_id || null);
export function openingBlocksInput(state) {
  return Boolean(openingInputGate(state));
}
export function openingInputGate(state) {
  const current = { ...state, ...reconcileOpeningState(state) };
  if (current.openingOutcomeUnknown && sameOpeningScene(current, current.openingRequest))
    return { reason: 'outcome_unknown', detail: '原开场操作的结果尚未确认，请先查询原开场；当前输入草稿保留' };
  if (!sameOpeningScene(current, current.opening?.source)) return null;
  const reason = current.opening.status;
  const detail = { running: '开场正文仍在生成，请等待原调用完成；当前输入草稿保留',
    awaiting_director: '原开场仍在等待导演处理，请查看原导演任务或查询原开场；当前输入草稿保留',
    cancelling: '原开场正在取消，请等待取消结果；当前输入草稿保留' }[reason];
  return detail ? { reason, detail } : null;
}
export function reconcileOpeningState(state) {
  const requestCurrent = sameOpeningScene(state, state.openingRequest);
  const viewCurrent = sameOpeningScene(state, state.opening?.source);
  const request = requestCurrent ? openingQueryId({ body: state.openingRequest }) : null;
  const viewId = viewCurrent ? state.opening?.opening_request_id : null;
  const id = state.openingOutcomeUnknown && request ? request : viewId || request;
  const events = effectiveEvents(state.events || []);
  const root = events.findLast(event => event.type === 'scene.opening_requested'
    && sameOpeningScene(state, event.payload?.source) && (!id || event.payload?.opening_request_id === id));
  const openingId = id || root?.payload?.opening_request_id;
  const prose = openingId && events.findLast(event => event.type === 'narration.rendered'
    && sameOpeningGame(state, event)
    && (event.payload?.opening_request_id === openingId || root && event.causation_id === root.event_id));
  if (prose) return {
    opening: { ...(viewCurrent && viewId === openingId ? state.opening : {}), status: 'completed', can_start: false,
      opening_request_id: openingId, source: { ...(root?.payload?.source || openingScope(state)), engine_revision: state.revision },
      narration_event_id: prose.event_id, call_id: prose.call_id || prose.payload?.call_id || null,
      allowed_actions: [], continuation_kind: null, error: null, busy: false, actor_busy: false,
      director_busy: false, waiting_for_continuation: false },
    openingStatus: 'ready', openingOutcomeUnknown: false, openingError: null,
  };
  if (state.openingOutcomeUnknown && !requestCurrent)
    return { openingOutcomeUnknown: false, openingRequest: null };
  return {};
}
export function buildOpeningBody(state, view, operation, request_id) {
  if (!['start', 'continue', 'cancel'].includes(operation) || !request_id) throw new Error('请明确选择一个开场操作。');
  if (!sameOpeningScene(state, view?.source) || view.status === 'stale') throw new Error('原开场来源已变化，请先查询原请求或明确读取当前场景。');
  if (['completed', 'unavailable'].includes(view.status) || operation === 'start' && view.status !== 'not_started'
      || operation === 'continue' && (!['failed', 'cancelled', 'awaiting_director'].includes(view.status) || !['actor_retry', 'resume_after_director', 'continue_without_direction'].includes(view.continuation_kind))) throw new Error('原开场当前不允许此操作，请先查询真实状态。');
  if (!Array.isArray(view.allowed_actions) || !view.allowed_actions.includes(operation) || operation === 'start' && view.can_start !== true) throw new Error('原开场当前不允许此操作，请先查询真实状态。');
  if (!Number.isInteger(view.source.engine_revision) || view.source.engine_revision !== state.revision) throw new Error('规则版本已变化，请先重新查询开场状态。');
  if (operation !== 'start' && !view.opening_request_id) throw new Error('原开场编号尚未读回，不能另开请求代替。');
  return { request_id, operation, game_id: view.source.game_id, branch_id: view.source.branch_id,
    expected_scene_id: view.source.scene_id, expected_revision: view.source.engine_revision,
    ...(operation === 'start' ? {} : { opening_request_id: view.opening_request_id }) };
}
export function openingQueryId(ticket) { return ticket?.opening_request_id || ticket?.body?.opening_request_id || (ticket?.body?.operation === 'start' ? ticket.body.request_id : null); }
export function openingTicketSettled(ticket, view) {
  if (!ticket || ['recorded', 'rejected'].includes(ticket.phase)) return true;
  if (!view || openingQueryId(ticket) !== view.opening_request_id) return false;
  if (view.status === 'completed' || ['cancelled', 'stale'].includes(view.status) && view.busy !== true) return true;
  if (ticket.body.operation === 'start') return true;
  if (ticket.body.operation === 'cancel') return ['cancelling', 'cancelled', 'completed', 'stale'].includes(view.status);
  const previousCallKnown = ticket.previous_call_id === null || typeof ticket.previous_call_id === 'string';
  return Boolean(view.narration_event_id || previousCallKnown && view.call_id && view.call_id !== ticket.previous_call_id);
}
export const knownOpeningRejection = failure => ['OPENING_REQUEST_INVALID', 'OPENING_SOURCE_STALE', 'OPENING_REQUEST_REUSED', 'OPENING_ALREADY_PRESENT', 'OPENING_NOT_CONTINUABLE', 'OPENING_BUSY', 'OPENING_REQUEST_NOT_FOUND', 'NO_GAME_OPEN'].includes(failure?.code);
const cacheKey = state => `tidemark/scene-opening/1:${JSON.stringify([state.game?.game_id, state.game?.branch_id])}`;
export function readOpeningTickets(state, storage) {
  try { const rows = JSON.parse(storage?.getItem(cacheKey(state)) || '[]');
    return Array.isArray(rows) ? rows.filter(row => row?.schema === 'scene-opening-ticket/1' && sameOpeningGame(state, row.body)
      && typeof row.body.request_id === 'string' && ['start', 'continue', 'cancel'].includes(row.body.operation)) : [];
  } catch { return []; }
}
export function storeOpeningTicket(state, ticket, storage) {
  if (!sameOpeningGame(state, ticket?.body)) return;
  try { const rows = readOpeningTickets(state, storage), index = rows.findIndex(row => row.body.request_id === ticket.body.request_id);
    if (index < 0) rows.push(ticket); else rows[index] = ticket;
    storage?.setItem(cacheKey(state), JSON.stringify(rows));
  } catch { /* The original operation remains in memory and in Host events if committed. */ }
}
