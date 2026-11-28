import { deriveSession } from './events.js';

export const discussionScope = state => ({ game_id: state.game?.game_id || null, branch_id: state.game?.branch_id || null,
  expected_scene_id: state.game?.scene?.scene_id || null });
export const sameDiscussionGame = (state, body) => Boolean(body?.game_id && body.game_id === state.game?.game_id && body.branch_id === state.game?.branch_id);
export const sameDiscussionScene = (state, body) => sameDiscussionGame(state, body) && body.expected_scene_id === (state.game?.scene?.scene_id || null);
const targetKey = target => target?.task_id ? `task:${target.task_id}` : target?.event_id ? `event:${target.event_id}` : '';
export const discussionTargetKey = targetKey;
export function discussionReply(task) {
  if (typeof task?.chat_reply?.text === 'string' && task.chat_reply.text.trim()) return task.chat_reply;
  return task?.status === 'answered' && typeof task.reply?.text === 'string' && task.reply.text.trim() ? task.reply : null;
}
export const hasDiscussionReply = task => Boolean(discussionReply(task));
export function discussionReplyStatus(task, fallback = '') {
  if (!hasDiscussionReply(task)) return fallback;
  return task?.chat_update_status === 'not_applied' ? '已答复 · 附带更新未生效' : '导演已答复';
}
export function discussionUpdateNotice(task) {
  if (!hasDiscussionReply(task)) return '';
  if (task?.chat_update_status === 'not_applied') return '本次附带更新未生效，答复仍可阅读，也可以继续聊。';
  if (task?.chat_update_status === 'applied') return '本次正式更新已采用，具体内容见记录。';
  if (task?.chat_update_status === 'none') return '本次仅聊天，没有更新笔记或指导。';
  return '';
}
const isInput = row => ['player.action', 'action.narration_requested'].includes(row.type);
const contextFromEvents = events => ({ input_event_id: events.findLast(isInput)?.event_id || null,
  published_event_id: events.findLast(row => row.type === 'narration.rendered')?.event_id || null });
export function discussionContextChanged(state, ticket) {
  if (!ticket?.context) return false;
  const current = contextFromEvents(deriveSession(state.events || []).effective || []);
  return current.input_event_id !== ticket.context.input_event_id || current.published_event_id !== ticket.context.published_event_id;
}

export function discussionTargets(state) {
  const events = deriveSession(state.events || []).effective || [];
  const scene = state.game?.scene?.scene_id || null;
  const latestPublished = events.findLast(event => event.type === 'narration.rendered');
  const published = latestPublished && (latestPublished.scene_id || null) === scene
    && !events.some(event => isInput(event) && Number(event.seq) > Number(latestPublished.seq)) ? latestPublished : null;
  const input = events.findLast(isInput);
  const pending = state.director?.v2_pending;
  const task = state.director?.v2_tasks?.find(row => row.task_id === pending?.task_id);
  const choices = [];
  if (task && task.timing === 'before_current' && (task.scene_id || null) === scene) choices.push({ key: `task:${task.task_id}`, target: { task_id: task.task_id },
    label: '当前挂起、尚待续演的一拍', excerpt: typeof input?.payload?.text === 'string' ? input.payload.text.slice(0, 180) : '', beat_id: task.beat_id || null });
  if (published) choices.push({ key: `event:${published.event_id}`, target: { event_id: published.event_id },
    label: '最近已正式发表的正文', excerpt: typeof published.payload?.prose === 'string' ? published.payload.prose.slice(0, 180) : '', beat_id: published.beat_id || null });
  return choices;
}

export function createDiscussionTicket(state, choice, text, request_id, { kind = 'request', replyTo = null, feedbackIds = [] } = {}) {
  if (!state.game || !choice?.target || !request_id) throw new Error('请先明确选择当前有效正文或实际挂起任务。');
  if (!text.trim() || text.trim().length > 4000) throw new Error('请写一段不超过4000字的问题或反馈。');
  const scope = discussionScope(state);
  const body = kind === 'feedback' ? { request_id, text: text.trim(), scope: { kind: 'scene', scene_id: scope.expected_scene_id, beat_id: choice.beat_id || null }, target: { ...choice.target } }
    : { request_id, ...scope, target: { ...choice.target }, text: text.trim(), reply_to_task_id: replyTo, feedback_ids: [...feedbackIds] };
  return { schema: 'director-discussion-ticket/1', kind, binding: scope, body, target: { ...choice.target },
    label: choice.label, excerpt: choice.excerpt, context: contextFromEvents(deriveSession(state.events || []).effective || []),
    phase: 'prepared', task_id: null, feedback_id: null };
}

function storageKey(state) { return `tidemark/director-user-requests/1:${JSON.stringify([state.game?.game_id, state.game?.branch_id])}`; }
export function readDiscussionTickets(state, storage) {
  if (!state.game) return [];
  try {
    const rows = JSON.parse(storage?.getItem(storageKey(state)) || '[]');
    return Array.isArray(rows) ? rows.filter(row => row?.schema === 'director-discussion-ticket/1'
      && ['request', 'feedback'].includes(row.kind) && row.binding?.game_id === state.game.game_id && row.binding?.branch_id === state.game.branch_id
      && typeof row.body?.request_id === 'string' && typeof row.body.text === 'string' && row.body.text.length <= 4000
      && targetKey(row.target)) : [];
  } catch { return []; }
}
export function storeDiscussionTicket(state, ticket, storage) {
  if (!sameDiscussionGame(state, ticket.binding)) return;
  try {
    const rows = readDiscussionTickets(state, storage), index = rows.findIndex(row => row.body.request_id === ticket.body.request_id);
    if (index < 0) rows.push(ticket); else rows[index] = ticket;
    storage?.setItem(storageKey(state), JSON.stringify(rows));
  } catch { /* The in-memory ticket and original request ID remain visible. */ }
}

export function recoverDiscussionTaskId(state, requestId) {
  const events = deriveSession(state.events || []).effective || [];
  const event = events.findLast(row => row.type === 'director.request_saved' && row.payload?.requested_by === 'ada' && row.payload?.client_request_id === requestId);
  return event?.payload?.task_id || state.director?.v2_tasks?.find(row => row.user_operation_id === requestId)?.task_id || null;
}

export function storedDiscussionFromEvents(state) {
  const events = deriveSession(state.events || []).effective || [];
  const event = events.findLast(row => row.type === 'director.request_saved' && row.payload?.requested_by === 'ada' && row.payload?.user_request_body);
  const body = event?.payload?.user_request_body;
  if (!body || !sameDiscussionGame(state, body) || typeof body.text !== 'string') return null;
  const source = events.find(row => row.event_id === body.target?.event_id);
  return { schema: 'director-discussion-ticket/1', kind: 'request', body, binding: { game_id: body.game_id, branch_id: body.branch_id, expected_scene_id: body.expected_scene_id },
    target: body.target, label: body.target?.task_id ? '原挂起拍' : '原已发表正文',
    excerpt: typeof source?.payload?.prose === 'string' ? source.payload.prose.slice(0, 180) : '',
    context: contextFromEvents(events.filter(row => Number(row.seq) <= Number(event.seq))), phase: 'recorded', task_id: event.payload.task_id, feedback_id: null };
}

export function allowedDiscussionActions(task) {
  if (task?.resolved_target?.phase !== 'suspended' || task.target_state === 'stale' || task.status === 'stale' || task.error?.code === 'DIRECTOR_USER_TARGET_STALE'
      || task.continuation_request_id || ['continuation_requested', 'await_query', 'proceed'].includes(task.actor_continuation)) return [];
  return Array.isArray(task.allowed_actor_actions) ? task.allowed_actor_actions.filter(action => ['resume_current', 'continue_without_direction'].includes(action)) : [];
}
export function settleDiscussionTicket(ticket, task) {
  return { ...ticket,
    ...(ticket.continuation && task?.continuation_request_id === ticket.continuation.request_id
      ? { continuation: { ...ticket.continuation, phase: 'recorded', actor_call_id: task.actor_call_id || null } } : {}),
    ...(ticket.retry && Number(task?.generation) > Number(ticket.retry.generation)
      ? { retry: { ...ticket.retry, phase: 'recorded' } } : {}),
  };
}
export const discussionContinuationPending = (task, ticket) => Boolean(task?.continuation_request_id
  || ['continuation_requested', 'await_query', 'proceed'].includes(task?.actor_continuation)
  || ticket?.continuation && ticket.continuation.phase !== 'rejected');
export function discussionCanRetry(task) {
  return Boolean(task && ['failed', 'invalid_output', 'insufficient_context', 'awaiting_main_director', 'cancelled', 'outcome_unknown', 'interrupted', 'save_pending'].includes(task.status) && task.target_state !== 'stale'
    && task.error?.code !== 'DIRECTOR_USER_TARGET_STALE');
}

export function publicAttemptRows(value) {
  return (Array.isArray(value) ? value : []).flatMap(row => (Array.isArray(row.attempts) ? row.attempts : [row]).map(attempt => ({
    id: attempt.attempt_id || attempt.operation_id || row.operation_id || row.binding?.operation_key || '',
    phase: attempt.phase || attempt.status || '', delivery: attempt.delivery || attempt.result?.delivery || null,
    usage: attempt.usage || attempt.result?.usage || null,
  })));
}
