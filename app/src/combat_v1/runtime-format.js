// T-057 K5-A: presentation helpers only. No rules, distances, hits or costs are
// computed here; every number shown is copied from a server projection.

const RESOURCE_NAMES = {
  'turn|main': '主动作',
  'turn|bonus': '附赠动作',
  'turn|reaction': '反应',
  'turn|movement': '移动',
  'turn|interaction': '交互',
  'class.Bard|bardic_inspiration': '激励',
  'class.Bard|song_of_rest': '休憩曲',
  'class.Barbarian|rages': '狂暴',
  'class.Monk|ki': '气',
  'class.Sorcerer|sorcery_points': '术法点',
  'class.Paladin|lay_on_hands': '疗愈之手',
  'class.Warlock|pact_slot': '契约法术位',
  'class.Cleric|channel_divinity': '引导神力',
  'class.Druid|wild_shape': '野性形态',
};

const COST_NAMES = {
  'cost.movement': '移动',
  'cost.action': '主动作',
  'cost.bonus_action': '附赠动作',
  'cost.reaction': '反应',
  'cost.spell_slot': '法术位',
  'cost.interaction': '交互',
};

const CONDITION_NAMES = {
  poisoned: '中毒', frightened: '恐慌', prone: '倒地', incapacitated: '失能',
  unconscious: '昏迷', paralyzed: '麻痹', blinded: '目盲', deafened: '耳聋',
  grappled: '擒抱', restrained: '束缚', stunned: '震慑', charmed: '魅惑',
  exhaustion: '力竭', invisible: '隐形', prone_condition: '倒地',
};

export function resourceName(ref, kind) {
  if (!ref) return kind || '资源';
  const key = `${ref.namespace}|${ref.resource_id}`;
  if (RESOURCE_NAMES[key]) return RESOURCE_NAMES[key];
  if (ref.namespace === 'casting' && /^slot\.\d+$/.test(ref.resource_id)) {
    return `${ref.resource_id.slice(5)} 环法术位`;
  }
  if (kind === 'spell_slot' && /^slot\.\d+$/.test(ref.resource_id || '')) {
    return `${ref.resource_id.slice(5)} 环法术位`;
  }
  return ref.resource_id || kind || '资源';
}

export function costName(cost) {
  if (!cost) return '费用';
  if (cost.cost_id && COST_NAMES[cost.cost_id]) return COST_NAMES[cost.cost_id];
  return resourceName(cost.resource, cost.kind);
}

export function feet(units) {
  if (!Number.isFinite(units)) return '—';
  const value = units / 1000;
  return `${Number.isInteger(value) ? value : value.toFixed(1)} 尺`;
}

export function conditionName(value) {
  return CONDITION_NAMES[value] || value;
}

export function severityClass(value) {
  return value === 'player' ? 'player' : value === 'foe' ? 'foe' : 'ally';
}

export function seatOf(participant) {
  if (!participant) return 'other';
  if (participant.controller === 'player') return 'player';
  if (participant.controller === 'hostile_ai') return 'foe';
  if (participant.controller === 'autonomous_player') return 'ally';
  return 'other';
}

export function participantLabels(view) {
  const participants = Array.isArray(view?.participants) ? view.participants : [];
  const seen = { ally: 0, foe: 0, other: 0 };
  const labels = new Map();
  const names = new Map();
  for (const participant of participants) {
    const seat = seatOf(participant);
    if (seat === 'player') { labels.set(participant.entity_id, '你'); continue; }
    const serverName = typeof participant.name === 'string' ? participant.name.trim() : '';
    if (serverName) {
      names.set(serverName, (names.get(serverName) || 0) + 1);
      labels.set(participant.entity_id, serverName);
      continue;
    }
    seen[seat] = (seen[seat] || 0) + 1;
    const base = seat === 'foe' ? '敌人' : seat === 'ally' ? '同伴' : '席位';
    labels.set(participant.entity_id, `${base}${seen[seat] > 1 ? seen[seat] : ''}`);
  }
  // Two identical statblock names still need distinguishable labels.
  const duplicates = new Map();
  for (const [entityId, label] of labels) {
    if (label === '你' || (names.get(label) || 0) < 2) continue;
    const index = (duplicates.get(label) || 0) + 1;
    duplicates.set(label, index);
    labels.set(entityId, `${label} ${index}`);
  }
  return labels;
}

export function labelFor(labels, id) {
  return labels.get(id) || '已不在场的单位';
}

export function grantSummary(budget) {
  const grants = Array.isArray(budget?.grants) ? budget.grants : [];
  const primary = { action: 0, bonus_action: 0, reaction: 0, movement: 0, interaction: 0 };
  const capacities = { action: 0, bonus_action: 0, reaction: 0, movement: 0, interaction: 0 };
  const classResources = [];
  const slots = new Map();
  for (const grant of grants) {
    if (Object.hasOwn(primary, grant.kind)) {
      primary[grant.kind] += Math.max(0, grant.remaining || 0);
      capacities[grant.kind] += Math.max(0, grant.capacity || 0);
    } else if (grant.kind === 'spell_slot') {
      const level = (grant.resource?.resource_id || '').replace('slot.', '');
      const entry = slots.get(level) || { level, remaining: 0, capacity: 0 };
      entry.remaining += Math.max(0, grant.remaining || 0);
      entry.capacity += Math.max(0, grant.capacity || 0);
      slots.set(level, entry);
    } else if (grant.kind === 'class_resource') {
      const name = resourceName(grant.resource, grant.kind);
      const entry = classResources.find(item => item.name === name);
      if (entry) { entry.remaining += Math.max(0, grant.remaining || 0); entry.capacity += Math.max(0, grant.capacity || 0); }
      else classResources.push({ name, remaining: Math.max(0, grant.remaining || 0), capacity: Math.max(0, grant.capacity || 0) });
    }
  }
  return {
    primary, capacities, classResources,
    slots: [...slots.values()].sort((a, b) => Number(a.level) - Number(b.level)),
    actionRemaining: primary.action,
    bonusRemaining: primary.bonus_action,
    reactionRemaining: primary.reaction,
    movementRemaining: primary.movement,
  };
}

export function costListText(costs) {
  const list = Array.isArray(costs) ? costs : [];
  if (!list.length) return '不消耗已列资源';
  return list.map(cost => {
    if (cost.cost_id === 'cost.movement' || cost.kind === 'movement') return `移动 ${feet(cost.amount)}`;
    return `${costName(cost)} ×${cost.amount}`;
  }).join('、');
}

export function ownBodySummary(body) {
  if (!body) return { hp: '—', max: '—', temp: 0, conditions: [] };
  return {
    hp: body.hp ?? '—', max: body.max_hp ?? '—', temp: body.temp_hp ?? 0,
    conditions: (body.conditions || []).map(conditionName),
  };
}

export const PHASE_LABELS = {
  active_turn: '行动中',
  awaiting_reaction: '等待反应',
  awaiting_round_read: '轮末阅读',
  ended: '已结束',
};

export function phaseLabel(view) {
  return PHASE_LABELS[view?.phase] || view?.phase || '状态未知';
}

export function actorTurnText(view, labels, playerId = view?.observer_id) {
  if (!view) return '等待战斗状态';
  if (view.phase === 'awaiting_round_read') return '整轮结束 · 先读正文再继续';
  if (view.phase === 'awaiting_reaction') return '动作暂停 · 等你回应';
  if (view.phase === 'ended') return '战斗已结束';
  const selected = view.selected_actor_id;
  if (!selected) return '引擎正在推进';
  if (selected === playerId) return '轮到你行动';
  return `${labelFor(labels, selected)}行动中`;
}

export const GATE_PRESENTATIONS = {
  none: '无需阅读',
  generating: '本轮正文生成中',
  narrative_ready: '本轮正文已就绪',
  narrative_failed: '本轮正文生成失败',
  combat_log_selected: '已选择只看战斗记录',
};

export function gateText(gate) {
  if (!gate) return GATE_PRESENTATIONS.none;
  return GATE_PRESENTATIONS[gate.presentation] || gate.presentation || '阅读门状态未知';
}

const LOG_TYPE_LABELS = {
  combat_started: '战斗开始',
  combat_ended: '战斗结束',
  initiative_set: '先攻顺序已排定',
  movement_segment: '移动',
  hp_committed: '伤害结算',
  healing_committed: '治疗结算',
  temp_hp_changed: '临时生命变化',
  effect_applied: '效果施加',
  condition_changed: '状态变化',
  clock_advanced: '时间推进',
  round_read_opened: '整轮阅读门打开',
  round_read_acknowledged: '整轮阅读已确认',
};

export function mechanicalLogText(entry, labels) {
  const payload = entry?.payload || {};
  const type = payload.type || 'unknown';
  const who = payload.actor_id ? labelFor(labels, payload.actor_id)
    : payload.target_id ? labelFor(labels, payload.target_id) : '';
  if (type === 'turn_started') return `第 ${payload.round} 回合 · ${labelFor(labels, payload.actor_id)}的回合`;
  if (type === 'turn_ended') return `第 ${payload.round} 回合 · ${labelFor(labels, payload.actor_id)}结束回合`;
  if (type === 'initiative_set') {
    const order = (payload.order || []).map(item => `${labelFor(labels, item.entity_id)}(${item.total})`);
    return `先攻：${order.join(' → ')}`;
  }
  if (type === 'cost_paid') {
    const label = COST_NAMES[payload.cost_id] || payload.cost_id || '费用';
    if (payload.cost_id === 'cost.movement' && payload.amount != null) return `${who}支付 ${label} ${feet(payload.amount)}`;
    return `${who}支付 ${label}${payload.amount != null ? ` ×${payload.amount}` : ''}`;
  }
  if (type === 'movement_segment') return `${who}移动${Number.isFinite(payload.distance_u) ? ` · 距离 ${feet(payload.distance_u)}` : ''}`;
  if (type === 'attack_resolved') return `${labelFor(labels, payload.actor_id)}攻击${labelFor(labels, payload.target_id)}：${payload.hit ? payload.critical ? '重击命中' : '命中' : '未命中'}`;
  if (type === 'damage_committed') return `${labelFor(labels, payload.target_id)}受到 ${payload.amount} 点伤害（生命 ${payload.hp_before} → ${payload.hp_after}）`;
  if (type === 'hp_committed') {
    if (payload.hp_before != null) return `${who}受到 ${payload.damage ?? '—'} 点伤害（HP ${payload.hp_before} → ${payload.hp_after}）`;
    return `${who}受到伤害`;
  }
  if (type === 'healing_committed') {
    if (payload.hp_before != null) return `${who}恢复 ${payload.healing ?? '—'} 点生命（HP ${payload.hp_before} → ${payload.hp_after}）`;
    return `${who}恢复生命`;
  }
  if (type === 'temp_hp_changed') return `${who}临时生命 ${payload.before ?? '—'} → ${payload.after ?? '—'}`;
  if (type === 'condition_changed') return `${who}${payload.operation === 'removed' ? '移除' : '获得'}状态：${conditionName(payload.condition_id)}`;
  if (type === 'condition_applied') return `${labelFor(labels, payload.target_id)}获得状态：${conditionName(payload.condition)}`;
  if (type === 'condition_removed') return `${labelFor(labels, payload.target_id)}解除状态：${conditionName(payload.condition)}`;
  if (type === 'reaction_opened') return '行动暂停，出现回应时点';
  if (type === 'reaction_responded') return payload.decision === 'accept' ? '已接受这次回应' : '已放弃这次回应';
  if (type === 'reaction_triggered') return `${who}触发回应`;
  if (type === 'action_completed') return '动作已结算';
  if (type === 'phase_completed') return '动作步骤已记录';
  if (type === 'roll_recorded') return '掷骰结果已记录';
  if (type === 'effect_applied') return `效果生效${payload.subject_ids?.length ? `：${payload.subject_ids.map(id => labelFor(labels, id)).join('、')}` : ''}`;
  if (type === 'resource_granted') return `${labelFor(labels, payload.actor_id)}获得资源：${payload.kind}（剩余 ${payload.remaining}）`;
  if (type === 'round_read_opened') return `第 ${payload.completed_round} 轮正文阅读门打开`;
  if (type === 'round_read_acknowledged') return `第 ${payload.completed_round} 轮阅读已确认`;
  if (type === 'clock_advanced') return '战斗时间推进';
  if (type === 'zero_hp_replacement') return `${who}生命归零判定（DC ${payload.dc}，豁免 ${payload.save_total}）`;
  return LOG_TYPE_LABELS[type] || type;
}

export function readGateControls(gate) {
  const presentation = gate?.presentation;
  return {
    canChooseLog: presentation === 'narrative_failed',
    canRetry: presentation === 'narrative_failed',
    canAck: presentation === 'narrative_ready' || presentation === 'combat_log_selected',
    generating: presentation === 'generating',
  };
}

export function attackCountText(participant) {
  const count = Number(participant?.attacks_per_action);
  return Number.isFinite(count) && count > 1 ? `每动作 ${count} 击` : '每动作 1 击';
}

export function actionLabel(command, summary) {
  return summary?.label || ({ move: '移动', use_connection: '通过连接点', interact: '机关操作',
    attack: command?.hand === 'offhand' ? '副手攻击' : '攻击', cast: command?.spell_name || '施法',
    bardic_grant: '给予吟游激励', bardic_roll: command?.enabled ? '启用检定激励' : '保留检定激励',
    dash: '疾跑', disengage: '脱离', hide: '隐藏', equip: '更换装备', jump: '跳跃',
    song_of_rest: '休憩曲', stand: '起身' }[command?.action]) || '这次操作';
}

export function resultSummary(result) {
  if (!result?.receipt) return null;
  const label = actionLabel(result.command, result.summary);
  const receipt = result.receipt;
  if (receipt.status === 'pending') return { title: `${label} · 等待反应`, detail: '动作还未完成，请先处理反应窗口。' };
  if (receipt.status !== 'completed') return { title: `${label} · 已收到回执`, detail: '等待最终结算。' };
  const outcome = receipt.outcome?.status;
  const title = outcome === 'succeeded' ? `${label}已完成`
    : outcome && outcome !== 'succeeded' ? `${label}已结算 · ${outcome === 'cancelled' ? '已取消' : '未继续完成'}` : `${label}已结算`;
  const entries = (Array.isArray(receipt.paid) ? receipt.paid : []).map(item => ({
    ...(result.costs || []).find(cost => cost.cost_id === item.cost_id), ...item,
  }));
  const paid = [];
  let movement = null;
  for (const entry of entries) {
    // Sum only amounts already paid in the receipt. This never uses path
    // lengths or the preview's predicted cost, including interrupted moves.
    if ((entry.kind === 'movement' || entry.cost_id === 'cost.movement') && Number.isFinite(entry.amount)) {
      if (!movement) { movement = { ...entry, kind: 'movement', amount: 0 }; paid.push(movement); }
      movement.amount += entry.amount;
    } else paid.push(entry);
  }
  return { title, detail: paid.length ? `已支付：${costListText(paid)}` : '本次没有已列资源扣费。' };
}
