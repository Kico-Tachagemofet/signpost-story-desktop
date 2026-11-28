// Presentation of authoritative seats, companion status and reading gates only.
const STOPPED_CHOICES = new Set([
  'not_formed', 'generating', 'complete', 'awaiting_decision', 'decision_received',
  'outcome_unknown', 'interrupted', 'failed', 'invalid_output', 'local_pending', 'needs_reconsideration',
  'awaiting_capability', 'cancelled', 'clarification_required',
  'response_choice_required', 'generating_response',
]);

export function hasPendingRuntimeReading(view) {
  return Boolean(view && ['ended', 'awaiting_round_read'].includes(view.phase)
    && view.read_gate?.status === 'awaiting');
}

export function companionName(companion, fallback = '同伴') {
  return companion?.actor_name || fallback;
}

export function companionProgress(companion) {
  const detail = companion?.stop_detail;
  const completed = detail?.completed_steps ?? companion?.completed_steps;
  const planned = detail?.planned_steps ?? companion?.planned_steps;
  return Number.isInteger(completed) && completed >= 0 && Number.isInteger(planned) && planned > 0
    ? { completed, planned } : null;
}

export function isCurrentCompanion(view, companion) {
  const actor = view?.participants?.find(row => row.entity_id === view.selected_actor_id);
  if (!actor || actor.controller !== 'autonomous_player' || !companion) return false;
  if (companion.actor_id) return companion.actor_id === actor.entity_id;
  const legacySeats = view.participants.filter(row => row.controller === 'autonomous_player');
  return legacySeats.length === 1 && legacySeats[0].entity_id === actor.entity_id;
}

export function companionStopsTurn(view, value) {
  const responding = view?.phase === 'awaiting_reaction' && value?.companion?.response_window_id;
  return (isCurrentCompanion(view, value?.companion) || responding)
    && Boolean(value.ticket || value.busy || STOPPED_CHOICES.has(value.companion.phase));
}

export function featureActivationText(feature) {
  if (feature.trigger_only || feature.activation === 'trigger_only') return '在触发时回应';
  if (feature.definition_id?.endsWith('.bonus')) return '附赠动作';
  if (['dash', 'disengage', 'hide'].includes(feature.action)) return '主动作';
  if (feature.activation === 'budget') return '回合额度';
  if (feature.activation === 'own_turn') return '自己回合使用';
  return '按实际触发方式使用';
}
