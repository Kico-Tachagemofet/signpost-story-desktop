export function originalModelRequest(event, events = []) {
  const payload = event?.payload || {};
  if (typeof payload.request_id === 'string' && payload.request_id) return payload.request_id;
  if (payload.runtime_round?.generation_id) return `runtime-narrative:${payload.runtime_round.generation_id}`;
  const source = events.find(item => item.event_id === event?.causation_id);
  return typeof source?.request_id === 'string' ? source.request_id : null;
}

export function runtimeFailureEvent(view, events = []) {
  const gate = view?.read_gate;
  if (!gate || gate.presentation !== 'narrative_failed') return null;
  const span = gate.settled_event_range;
  return events.findLast(event => {
    const round = event.payload?.runtime_round;
    return event.type === 'beat.failed' && round?.combat_id === view.combat_id
      && round.round === (gate.completed_round || view.round)
      && round.event_range?.first_seq === span?.first_seq && round.event_range?.last_seq === span?.last_seq;
  }) || null;
}

export function reportedUsageText(turns = []) {
  if (!turns.length) return '点开始才调用模型';
  let input = 0, output = 0, inputKnown = false, outputKnown = false, incomplete = false;
  for (const turn of turns) {
    const usage = turn.usage;
    if (Number.isFinite(usage?.input_tokens)) { input += usage.input_tokens; inputKnown = true; } else incomplete = true;
    if (Number.isFinite(usage?.output_tokens)) { output += usage.output_tokens; outputKnown = true; } else incomplete = true;
  }
  if (!inputKnown && !outputKnown) return '本段已有解读记录，用量尚未报告';
  return `已报告用量：输入 ${inputKnown ? input : '未报告'} / 输出 ${outputKnown ? output : '未报告'} tokens${incomplete ? ' · 部分用量尚未报告' : ''}`;
}
