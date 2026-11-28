// C7: presentation snapshots only. Legality, route, costs and blocker witnesses
// come from the service; the local line is explicitly just an unquoted intent.
export const copyVisual = value => value ? JSON.parse(JSON.stringify(value)) : null;
const point = value => value && Number.isFinite(value.x_u) && Number.isFinite(value.y_u)
  && typeof value.layer_id === 'string' ? { x_u: value.x_u, y_u: value.y_u, layer_id: value.layer_id } : null;
const samePoint = (a, b) => a && b && a.x_u === b.x_u && a.y_u === b.y_u && a.layer_id === b.layer_id;
const drawingArea = value => value && Object.hasOwn(value, 'geometry') ? value.area || value.geometry || null : value;

export function beginVisual(view, command, requestId) {
  const origin = point((view?.knowledge?.entity_observations || []).find(item => item.entity_id === view.observer_id
    && item.visibility === 'current')?.last_known_position);
  const targetId = command?.target_id || command?.anchor_id || command?.target_ids?.[0];
  const targetObservation = (view?.knowledge?.entity_observations || []).find(item => item.entity_id === targetId
    && ['current', 'remembered'].includes(item.visibility));
  const target = point(command?.destination || command?.point || targetObservation?.last_known_position);
  return { request_id: requestId, scope: copyVisual(view?.scope), combat_id: view?.combat_id,
    observer_id: view?.observer_id, based_on_revision: view?.revision, action: command?.action,
    phase: 'calculating', origin, target, line: origin && target && origin.layer_id === target.layer_id
      ? { origin, target, purpose: command.action === 'move' ? 'move_intent' : 'spell_aim' } : null,
    path: null, area: null, blocker: null, explanation: null };
}

export function boundFeedback(feedback, visual, preview) {
  if (!feedback || feedback.format_version !== '1.0.0' || !visual || !preview) return null;
  if (['request_id', 'combat_id', 'observer_id', 'based_on_revision'].some(key => feedback[key] !== visual[key])
    || !Number.isInteger(feedback.based_on_revision)
    || ['game_id', 'branch_id', 'scene_id'].some(key => typeof visual.scope?.[key] !== 'string' || feedback.scope?.[key] !== visual.scope[key])
    || ['preview_id', 'intent_fingerprint'].some(key => typeof preview[key] !== 'string' || feedback[key] !== preview[key])
    || preview.based_on_revision !== visual.based_on_revision) return null;
  let line = null;
  if (feedback.line && ['move_intent', 'spell_aim', 'teleport_destination'].includes(feedback.line.purpose)) {
    const origin = point(feedback.line.origin), target = point(feedback.line.target);
    if (samePoint(origin, visual.origin) && samePoint(target, visual.target) && origin.layer_id === target.layer_id) {
      line = { purpose: feedback.line.purpose, origin, target };
    }
  }
  const candidate = feedback.blocker, location = point(candidate?.point);
  const blocker = !preview.legal && line && location?.layer_id === line.origin.layer_id
    && ['known_map', 'current', 'remembered'].includes(candidate?.knowledge)
    && ['door', 'obstacle', 'object', 'floor'].includes(candidate?.kind) && typeof candidate?.label === 'string'
    && visual.action !== 'move' ? { ...candidate, point: location } : null;
  const explanation = typeof feedback.explanation?.code === 'string' && typeof feedback.explanation?.message === 'string'
    ? { code: feedback.explanation.code, message: feedback.explanation.message } : null;
  return { line, blocker, explanation };
}

export function finishVisual(visual, response) {
  const preview = response.preview;
  const feedback = boundFeedback(response.preview_feedback, visual, preview);
  const area = drawingArea(preview?.area);
  return { ...visual, phase: preview?.legal ? 'ready' : 'rejected',
    // A rejected move has no authoritative route. Never turn a center ray into
    // a claim that every possible route is blocked.
    line: visual.action === 'move' ? null : feedback?.line || null,
    path: preview?.legal ? copyVisual(preview.path || preview.spatial_plan?.map_path) : null,
    area: copyVisual(area), blocker: copyVisual(feedback?.blocker), explanation: feedback?.explanation || null };
}

export function displayVisual(runtime) {
  if (runtime.submission) return runtime.submission.visual ? { ...runtime.submission.visual,
    phase: runtime.pending ? 'submitting' : runtime.submission.waitingForView ? 'awaiting_view' : 'unknown' } : null;
  if (runtime.lastResult?.receipt?.status === 'pending') return runtime.lastResult.visual
    ? { ...runtime.lastResult.visual, phase: 'reaction' } : null;
  if (runtime.visual) return runtime.visual;
  // Older view-only consumers can still render a server route without gaining
  // an inferred aim line or a precise blocker.
  const preview = runtime.preview;
  return preview ? { phase: preview.data?.legal ? 'ready' : 'rejected', action: preview.command?.action,
    target: point(preview.command?.destination || preview.command?.point), path: preview.data?.legal ? preview.data.path || preview.data.spatial_plan?.map_path : null,
    area: drawingArea(preview.data?.area), line: null, blocker: null } : null;
}

export function visualLabel(visual) {
  if (!visual) return '';
  const phase = { calculating: '正在计算', submitting: '提交中', awaiting_view: '正在更新画面', unknown: '结果待确认', reaction: '等待反应', rejected: '不可执行' }[visual.phase];
  if (phase) return phase;
  return visual.line?.purpose === 'teleport_destination' ? '传送落点' : visual.action === 'move' ? '目的地' : '瞄准点';
}
