import { cleanDialogueText, cleanQuotedPreview, readingSlice } from './speech.js';
import { checkedProviderAddress, isCliProvider, providerDefinitions, providerSupportsPurpose } from './settings.js';

export function mergeEvents(previous, incoming, { gameId, branchId, allowInherited = false } = {}) {
  const byId = new Map(previous.filter(event => !gameId || event.game_id === gameId).map(event => [event.event_id, event]));
  for (const event of incoming) {
    if (!event || !event.event_id || !Number.isInteger(event.seq)) continue;
    if (gameId && event.game_id !== gameId) continue;
    if (branchId && !allowInherited && event.branch_id !== branchId) continue;
    if (!byId.has(event.event_id)) byId.set(event.event_id, event);
  }
  return [...byId.values()].sort((a, b) => a.seq - b.seq);
}

export function voidedIds(events) {
  const ids = new Set();
  for (const event of events) {
    if (event.type !== 'record.voided') continue;
    for (const id of [...(event.payload?.target_ids || []), ...(event.payload?.cascade || [])]) ids.add(id);
  }
  return ids;
}

export function effectiveEvents(events) {
  const removed = voidedIds(events);
  return events.filter(event => !removed.has(event.event_id));
}

function runtimeFailureRecovered(failure, narration) {
  const failed = failure?.payload?.runtime_round, completed = narration.payload?.runtime_round;
  // Runtime rounds finish through their reading gate, without the legacy
  // await.input event. A new generation only resolves the same settled round.
  return Boolean(failed && completed && narration.seq > failure.seq
    && ['game_id', 'branch_id', 'combat_id', 'round', 'settled_sha256'].every(key => failed[key] != null && failed[key] === completed[key])
    && ['first_seq', 'last_seq'].every(key => failed.event_range?.[key] != null && failed.event_range[key] === completed.event_range?.[key]));
}

export function deriveSession(events) {
  const effective = effectiveEvents(events);
  const narrations = effective.filter(event => event.type === 'narration.rendered');
  const latestNarration = narrations.at(-1) || null;
  const latestAwait = effective.findLast(event => event.type === 'await.input') || null;
  const latestFailure = effective.findLast(event => event.type === 'beat.failed') || null;
  const failure = latestFailure && (!latestAwait || latestFailure.seq > latestAwait.seq)
    && !narrations.some(narration => runtimeFailureRecovered(latestFailure, narration)) ? latestFailure : null;
  const proposals = effective.filter(event => event.type === 'check.proposed').map(event => {
    const id = event.payload?.proposal_id;
    const resolution = effective.findLast(item => ['check.resolved', 'check.waived', 'check.proposal_voided'].includes(item.type) && item.payload?.proposal_id === id);
    return { event, resolution: resolution || null };
  });
  const lastAction = effective.findLast(event => event.type === 'player.action' && event.payload?.kind !== 'ui');
  const sceneChange = effective.findLast(event => ['scene.entered', 'scene.left'].includes(event.type));
  const currentNarration = latestNarration && (!lastAction || lastAction.seq < latestNarration.seq)
    && (!latestFailure || latestFailure.seq < latestNarration.seq) && (!sceneChange || sceneChange.seq < latestNarration.seq)
    ? latestNarration : null;
  const combatEvent = effective.findLast(event => event.type === 'engine.combat' && ['encounter_started', 'combat_ended'].includes(event.payload?.kind));
  const combat = combatEvent ? { active: combatEvent.payload.kind === 'encounter_started', source_event_id: combatEvent.event_id } : null;
  return { effective, narrations, latestNarration, currentNarration, latestAwait, failure, proposals, combat };
}

export function pendingEncounter(state, projection = deriveSession(state.events)) {
  if (!state.game || state.readOnly || state.loading || state.recovery || state.openFailure) return null;
  const event = projection.latestAwait;
  if (event?.payload?.awaiting !== 'encounter' || !event.payload.proposal_id) return null;
  if (encounterAnswered(event, projection)) return null;
  if (projection.latestNarration && projection.latestNarration.seq > event.seq) return null;
  return event;
}

export function encounterAnswered(event, projection) {
  const id = event?.payload?.proposal_id;
  const proposal = encounterProposalReference(event, projection);
  return Boolean(id && projection.effective.some(item => item.seq > event.seq && item.payload?.proposal_id === id
    && (item.type === 'encounter.proposal_voided' || (item.type === 'engine.combat' && item.payload.kind === 'encounter_started')
      || (item.type === 'combat.runtime' && item.payload.kind === 'combat_start' && proposal
        && item.payload.proposal_event_id === proposal.event_id && projection.effective.some(confirmation => confirmation.event_id === item.payload.confirmation_event_id
          && confirmation.type === 'player.action' && confirmation.payload?.kind === 'confirm'
          && confirmation.payload.confirms?.proposal_id === id && confirmation.payload.confirms.choice === 'begin')))));
}

export function encounterProposalReference(event, projection) {
  const id = event?.payload?.proposal_id;
  if (!id) return null;
  const original = projection.effective.findLast(item => item.type === 'encounter.proposed' && item.payload?.proposal_id === id && item.seq <= event.seq);
  return original ? { proposal_id: id, event_id: original.event_id } : null;
}

// Offsets in the record count Unicode code points, including the original line endings.
export function proseParagraphs(prose = '', npcLines = []) {
  const paragraphs = [];
  const length = Array.from(prose).length;
  const lines = (Array.isArray(npcLines) ? npcLines : []).filter(line => {
    const span = line.prose_span;
    return span && Number.isInteger(span.start) && Number.isInteger(span.end)
      && span.start >= 0 && span.end > span.start && span.end <= length;
  });
  const separator = /\r?\n[^\S\r\n]*\r?\n(?:[^\S\r\n]*\r?\n)*/g;
  let cursor = 0;
  let point = 0;
  const append = end => {
    const text = prose.slice(cursor, end);
    const start = point;
    point += Array.from(text).length;
    if (!text.trim()) return;
    const speakers = [...new Set(lines.filter(line => line.prose_span.start < point && line.prose_span.end > start)
      .map(line => line.npc_ref))];
    paragraphs.push({ text: readingSlice(prose, start, point, npcLines), start, end: point, dialogue: speakers.length > 0, speaker: speakers.length === 1 ? speakers[0] : null });
  };
  for (const match of prose.matchAll(separator)) {
    append(match.index);
    point += Array.from(match[0]).length;
    cursor = match.index + match[0].length;
  }
  append(prose.length);
  return paragraphs;
}

export const sources = {
  engine: '引擎', player: '你', narrator: '叙述', sidebar: '侧栏', author: '作者',
};

export const stopReasons = {
  check_or_engine: '等检定与引擎结果', consequential_branch: '走到一个分岔',
  his_big_decision: '等你转述他的决定', new_info: '发现了新信息',
  scene_end_or_move: '这一场告一段落', none: '留在这里，等你落笔',
};

export const suggestionSources = {
  module_hook: '模组线索', recent_event: '最近发生', active_material: '本场材料', wild: '随处境想到',
};

const encounterVoidReasons = {
  combat_active: '战斗正在进行', unknown_or_engaged: '这组敌情已不在当前地点或已开过战',
  missing_justification: '开战理由不完整', held_by_ada: '你选择先不开战',
};

const settlementTypes = {
  'engine.attack': 'attack', 'engine.move': 'move', 'engine.turn': 'turn_segment', 'engine.check': 'check',
};

export function stripDndSys(text, { brackets = true } = {}) {
  if (typeof text !== 'string') return '';
  const clean = text.replace(/<\s*\/?\s*DND_SYS(?:\s+[^>]*)?\s*>/gi, '');
  return brackets ? clean.replace(/[〔〕]/g, '').trim() : clean;
}

function d20Text(roll) {
  if (roll?.d20 == null) return '';
  const die = roll.detail?.includes('(') ? roll.detail : `d20 ${roll.d20}`;
  const mod = roll.mod ?? roll.bonus;
  const modifier = mod == null ? '' : ` ${mod < 0 ? '−' : '+'} ${Math.abs(mod)}`;
  const inspiration = roll.bardic?.roll == null ? '' : ` + 激励 ${roll.bardic.roll}`;
  return roll.total == null ? die : `${die}${modifier}${inspiration} = ${roll.total}`;
}

function effectRoll(row, fallback) {
  const rolled = row.heal_roll || row.damage_roll || row.temp_hp_roll;
  if (rolled?.notation && Array.isArray(rolled.rolls)) {
    return `${rolled.notation}（${rolled.rolls.join(' + ')}）= ${rolled.total}`;
  }
  const dice = row.roll || fallback;
  return Array.isArray(dice) && dice.length ? `骰点 ${dice.join(' + ')}` : '';
}

function settlementRoll(data, lines) {
  return d20Text(data) || (lines.join(' ').match(/(?:优势\s*|劣势\s*)?d20(?:\s*[=:：]?\s*\d+|\s*\(\s*\d+(?:\s*[,，]\s*\d+)?\s*\)(?:→\d+)?)(?:\s*[+−-]\s*\d+\s*=\s*\d+)?/i)?.[0] || '')
    .replace(/^d20\s*=\s*/i, 'd20 ');
}

function settlementOutcome(roll, text) {
  if (roll?.kind === 'save') return roll.success ? '豁免成功' : '豁免失败';
  if (roll?.fumble || (roll?.kind === 'attack' && roll.d20 === 1)) return '大失败';
  if (roll?.crit || roll?.critical) return '暴击';
  if (roll?.hit != null) return roll.hit ? '命中' : '未命中';
  if (roll?.success != null) return roll.success ? '成功' : '失败';
  return text.match(/大失败|暴击|未命中|未中|豁免成功|豁免失败|命中|成功|失败/)?.[0].replace('未中', '未命中') || '';
}

function impactText(row, fallback = []) {
  const damage = row.damage ?? row.auto_dmg;
  const heal = row.healed ?? row.heal;
  const state = row.damage_event || row.event || row;
  const text = [];
  if (damage > 0) text.push(`伤害 ${damage}`);
  if (heal != null) text.push(`恢复 ${heal}`);
  if (state.dead) text.push('死亡');
  else if (state.downed) text.push('倒地');
  if (row.woke || row.revived) text.push('恢复意识');
  const added = row.conditions_added || row.conds;
  if (added?.length) text.push(added.map(item => stripDndSys(String(item))).join('、'));
  if (row.conditions_removed?.length) text.push(`解除 ${row.conditions_removed.map(item => stripDndSys(String(item))).join('、')}`);
  if (text.length || !fallback.length) return text.join(' · ');
  for (const line of fallback) {
    const amount = line.match(/(?:伤害|治疗|恢复)[：:]?\s*(?:[^=]*=\s*(\d+)$|(\d+))/);
    if (amount) text.push(`${/伤害/.test(line) ? '伤害' : '恢复'} ${amount[1] || amount[2]}`);
    else if (/毁灭\/倒地|濒死/.test(line)) text.push('倒地');
  }
  return [...new Set(text)].join(' · ');
}

function resourceText(data, lines) {
  const slot = data.slot_used ?? data.slot_level_cost;
  if (slot) return `${slot} 环${data.slot_source === 'pact' ? '契约位' : '法术位'}`;
  const cost = data.resource_cost;
  if (cost?.name === 'pact' && data.pact_level) return `${data.pact_level} 环契约位`;
  if (cost?.name) return `${stripDndSys(String(data.resource_label || (cost.name === 'bardic' ? '诗人激励' : cost.name)))} ×${cost.amount}`;
  const line = lines.join(' ').match(/(?:消耗|耗)\s*(\d+)\s*环(契约位|法术位)?/);
  return line ? `${line[1]} 环${line[2] || '法术位'}` : '';
}

const REGION_EVENT_ZH = {
  turn_start: '回合初',
  turn_end: '回合末',
  enter: '踏入',
  exit: '离开',
  within: '滞留',
};
const STOPPED_REASON_ZH = {
  POSITION_CHANGED_BY_EFFECT: '被效果位移',
  REGION_MOVEMENT_STOPPED: '区域阻滞',
  SPATIAL_CAPACITY_BLOCKED: '位置拥挤受阻',
  SPATIAL_LOCATOR_INVALID: '目标位置不可达',
  SPEED_REDUCED: '移速降低',
  oa_incapacitated: '借机重创失能',
};
const COMBAT_END_REASON_ZH = {
  party_down: '队伍已倒下',
  victory: '战斗胜利',
  abandoned: '脱离战斗',
};

export function localizeSettlementLine(line = '') {
  let out = String(line || '');
  out = out.replace(/\b(turn_start|turn_end)\b/g, (_, tok) => REGION_EVENT_ZH[tok] || tok);
  out = out.replace(/(区域\s+\S+\s*·\s*)(enter|exit|within)\b/g, (_, prefix, tok) => `${prefix}${REGION_EVENT_ZH[tok] || tok}`);
  out = out.replace(/(移动中断[：:]\s*)([A-Za-z0-9_]+)/g, (_, prefix, code) => `${prefix}${STOPPED_REASON_ZH[code] || code}`);
  return out;
}

export function parseSettlementEvent(event) {
  const payload = event?.payload || {};
  const kind = event?.type === 'engine.combat' ? payload.kind : settlementTypes[event?.type];
  if (!kind || kind === 'freeform_narrative') return null;
  const data = { ...payload, ...payload.data };
  const lines = stripDndSys(data.block_text).split(/\r?\n/).map(line => localizeSettlementLine(line.trim())).filter(Boolean);
  const actor = stripDndSys(data.actor || data.attacker || data.caster);
  const target = stripDndSys(data.target);
  const resultLine = lines.find(line => line.startsWith('结果'))?.split('→').at(-1) || '';
  const base = {
    actor, target, kind, lines, rollText: '', acOrDc: '', outcome: '', impact: '',
    resourceSpent: resourceText(data, lines),
  };
  const clean = value => stripDndSys(value);
  if (kind === 'attack') {
    const ac = data.ac ?? lines.join(' ').match(/AC[：:]?\s*(\d+)/i)?.[1];
    const strike = resultLine || lines.find(line => /(?:未命中|未中|大失败|暴击|命中！)/.test(line)) || '';
    return { ...base, actionLabel: '攻击', rollText: clean(data.jiaobei) || settlementRoll(data, lines),
      acOrDc: ac != null ? `AC ${ac}` : '', outcome: settlementOutcome(data, strike), impact: impactText(data, lines) };
  }
  if (kind === 'check' || kind === 'death_save') {
    const roll = data.jiaobei?.label || data.jiaobei;
    return { ...base, actionLabel: kind === 'death_save' ? '死亡豁免' : data.key || '检定',
      rollText: clean(roll) || settlementRoll(data, lines), acOrDc: data.dc == null ? '' : `DC ${data.dc}`,
      outcome: clean(data.status) || settlementOutcome(data, lines.at(-1) || ''),
      impact: data.skipped ? lines[0] : '' };
  }
  if (kind === 'cast' || kind === 'effect_applied') {
    const actionLabel = clean(data.spell ? `施放 ${data.spell}` : data.label) || '效果结算';
    const rows = (data.targets || []).map(row => {
      const roll = row.gate || (row.save && { ...row.save, kind: 'save', dc: data.dc });
      return { target: clean(row.name), rollText: d20Text(roll) || effectRoll(row, data.roll),
        acOrDc: roll?.ac != null ? `AC ${roll.ac}` : roll?.dc != null ? `DC ${roll.dc}` : '',
        outcome: roll ? settlementOutcome(roll, '') : '',
        impact: impactText({ healed: data.healed ?? data.heal, ...row }) ||
          (row.temp_hp != null && row.temp_hp !== (row.temp_hp_before ?? 0) ? `临时 HP ${row.temp_hp}` : '') };
    });
    if (rows.length === 1) return { ...base, ...rows[0], actionLabel };
    if (rows.length) return { ...base, actionLabel, rows };
    return { ...base, actionLabel, impact: clean(data.effect) || impactText(data, lines) };
  }
  if (kind === 'xp_awarded') return { ...base, actionLabel: '获得经验', impact: data.xp == null ? lines[0] || '' : `+${data.xp} XP` };
  if (kind === 'combat_ended') return { ...base, actionLabel: '战斗结束', impact: COMBAT_END_REASON_ZH[data.reason] || '' };
  if (kind === 'item_spent') return { ...base, actionLabel: `消耗 ${clean(data.name)}`, resourceSpent: `×${data.amount} · 余 ${data.remaining}` };
  if (kind === 'ability' || kind === 'action_applied') {
    const impact = data.d20 == null && lines[1] && !lines[1].startsWith('消耗 ') ? lines[1] : '';
    return { ...base, actionLabel: clean(data.label) || '使用技能', rollText: d20Text(data), impact };
  }
  // Historical movement and turn records already contain a self-contained first line.
  if (kind === 'move') {
    const first = lines[0] || clean(eventSummary(event));
    const head = first.replace(/^\[?〔?/, '').replace(/〕?\]?$/, '').trim();
    const moveVerb = data.intent === 'pull' || /拉开/.test(head) ? '移动 · 拉开'
      : data.intent === 'approach' || /靠近/.test(head) ? '移动 · 靠近' : '移动';
    const bandMatch = head.match(/([贴近远极][身距]?|[近中远])\s*(?:→|->)\s*([贴近远极][身距]?|[近中远])/);
    const beforeBand = clean(data.before) || bandMatch?.[1] || '';
    const afterBand = clean(data.after) || bandMatch?.[2] || '';
    const bandText = beforeBand && afterBand ? `${beforeBand} → ${afterBand}` : '';
    const oaText = Array.isArray(data.oa) && data.oa.length ? `借机：${data.oa.map(clean).join('、')}` : '';
    const hasExtraDetails = /[（(]/.test(head) || Boolean(oaText) || (head !== moveVerb && !/^[贴近远极]/.test(head));
    const detailLines = lines.length > 1 ? lines : (hasExtraDetails ? [moveVerb, head] : lines);
    return {
      ...base,
      actor: actor || head.split(/[\s：:]+/)[0] || '',
      target: '',
      moveTarget: target,
      actionLabel: moveVerb,
      acOrDc: bandText,
      impact: oaText,
      lines: detailLines,
    };
  }
  if (kind === 'turn_segment') {
    const roundBadge = data.boundary === 'round' ? (lines[0] || `第 ${data.round} 回合`) : '';
    const isTurnHeader = !data.note && data.boundary !== 'round';
    return { ...base, actor: '', target: '', actionLabel: lines[0] || clean(eventSummary(event)), roundBadge, isTurnHeader };
  }
  return { ...base, actor: '', target: '', actionLabel: lines[0] || clean(eventSummary(event)) };
}

function directorRoleReady(settings, description) {
  if (!settings?.roles) return description?.state === 'ready';
  const role = settings.roles.director;
  const providers = settings.providers?.filter(item => item.id === role?.provider) || [];
  if (providers.length !== 1 || description?.state === 'invalid') return false;
  const provider = providers[0];
  if (provider.kind === 'fake') return true;
  if (!Object.hasOwn(providerDefinitions, provider.kind) || !providerSupportsPurpose(provider.kind, 'director')) return false;
  if (isCliProvider(provider.kind)) return true;
  if (typeof role.model !== 'string' || !role.model.trim()) return false;
  try { checkedProviderAddress(provider.kind, provider.base_url); }
  catch { return false; }
  return true;
}

export function directorBadge(state, projection = deriveSession(state.events || [])) {
  const settings = state.settings;
  const director = state.director;
  const mode = settings?.director?.mode ?? director?.mode;
  if (!mode || mode === 'off') return { label: '未开启', tone: 'muted', hint: '导演层当前关闭，点击开启或配置' };
  if (!directorRoleReady(settings, director?.model_purposes?.director)) {
    return { label: '未配模型', tone: 'warn', hint: '已开启导演模式但尚未配置导演模型' };
  }
  const pending = state.directorPending;
  const pendingIdle = ['waiting_input', 'waiting_next_input', 'awaiting_user', 'current_beat_blocked'];
  const pendingRunning = Boolean(pending) && !pendingIdle.includes(pending.phase) && pending.status !== 'waiting_input'
    && (pending.blocking === true || ['running', 'queued'].includes(pending.status)
      || ['director_running', 'probe_running', 'continuation_pending'].includes(pending.phase));
  if (director?.busy || director?.v2_current?.status === 'running' || pendingRunning) {
    return { label: '调度中…', tone: 'active', hint: '打开导演，查看当前调度' };
  }
  const events = projection.effective || [];
  const beat = events.findLast(event => event.type === 'narration.rendered'
    || (event.type === 'player.action' && event.payload?.kind !== 'ui')) || projection.latestNarration;
  const applied = beat?.beat_id && events.some(event => (event.payload?.beat_id || event.beat_id) === beat.beat_id
    && (['director.notes_changed', 'director.notes_revised', 'director.guidance_changed', 'director.direction_changed'].includes(event.type)
      || (event.type === 'director.review_recorded' && ['guide', 'noop'].includes(event.payload?.status))
      || (event.type === 'director.task_recorded' && event.payload?.status === 'answered')));
  if (applied) return { label: '本拍已调度', tone: 'ok', hint: '打开导演，查看本拍记录' };
  return { label: mode === 'shadow' ? '暗中观察' : '守望待命', tone: 'idle', hint: '打开导演，查看模式与设置' };
}

export function previewText(raw) {
  const text = (raw || '').trimStart();
  if (!text.startsWith('{') && !text.startsWith('```')) return stripDndSys(cleanQuotedPreview(raw), { brackets: false });
  const match = /"prose"\s*:\s*"((?:[^"\\]|\\.)*)/s.exec(text);
  if (!match) return '';
  const fragment = match[1].replace(/\\u[0-9a-f]{0,3}$/i, '').replace(/\\$/, '');
  try { return stripDndSys(cleanQuotedPreview(JSON.parse(`"${fragment}"`)), { brackets: false }); } catch { return ''; }
}

export function eventSummary(event) {
  const p = event.payload || {};
  const names = {
    'narration.rendered': '一拍叙述', 'await.input': '等你的输入', 'beat.failed': '这一拍出错',
    'check.proposed': '提议检定', 'check.resolved': '检定结果', 'check.waived': '检定直接通过',
    'check.required': '引擎检定', 'check.proposal_voided': '检定提议已结束',
    'encounter.proposed': '提议开战', 'encounter.proposal_voided': '开战提议作废',
    'scene.entered': '进入场景', 'scene.left': '离开场景', 'register.pinned': '下一拍长度',
    'symbol.imported': '符号带入', 'constraint.activated': '本场材料生效',
    'constraint.expired': '本场材料成为往事', 'record.voided': '记录作废',
    'model.call_recorded': '模型调用录制', 'npc.line': '台词', 'env.changed': '环境变化',
    'director.request_saved': '导演请求已保存', 'director.task_opened': '导演任务',
    'director.task_recorded': '导演交付', 'director.notes_changed': '导演笔记',
    'director.guidance_changed': '导演指导变更', 'director.read_result': '导演补读',
    'director.probe_recorded': '探针记录', 'director.probe_handled': '探针处理',
    'director.feedback_recorded': '场外反馈', 'director.handoff_recorded': '主导演转交',
    'director.request_closed': '导演请求已结清',
  };
  if (event.type === 'player.action') {
    if (p.text) return p.text;
    const action = p.combat_action;
    if (action) {
      const verb = action.action === 'move' ? (action.intent === 'pull' ? '拉开' : '靠近')
        : { attack: '攻击', wait: '等待', cast: '施放法术', ability: '使用技能', use_item: '使用物品', freeform: '自由行动' }[action.action] || '战斗行动';
      return `你的动作：${verb}${action.target ? ` ${action.target}` : ''}`;
    }
    return { roll: '你的确认：掷', pass: '你的确认：直接过', begin: '你的确认：开战', hold: '你的确认：先不' }[p.confirms?.choice] || '你的确认';
  }
  if (event.type === 'narration.rendered') return p.prose || '一拍叙述';
  if (event.type === 'scene.entered' || event.type === 'scene.left') return `${names[event.type]} · ${p.location_name || p.location_id || event.scene_id || ''}`;
  if (event.type === 'npc.line') return `${p.npc_ref || ''}：${cleanDialogueText(p.text)}`;
  if (event.type === 'env.changed') return p.description || '环境变化';
  if (event.type === 'await.input') return `等你的输入 · ${stopReasons[p.reason] || p.reason || ''}`;
  if (event.type === 'register.pinned') return p.length ? `下一拍${p.length === 'long' ? '长一点' : '短一点'}${p.lock ? ' · 持续' : ''}` : '已解除下一拍设置';
  if (event.type === 'check.proposed') return `${p.actor} ${p.key} · 难度 ${p.dc}`;
  if (event.type === 'check.resolved') return `${p.actor} ${p.key} · ${p.total ?? p.jiaobei?.label ?? p.mode ?? ''} · ${p.success ? '成功' : '失败'}`;
  if (event.type === 'encounter.proposed') return `${names[event.type]}：${p.label || '未命名遭遇'}`;
  if (event.type === 'encounter.proposal_voided') return `${names[event.type]}：${encounterVoidReasons[p.reason] || '原因待确认'}`;
  if (event.type === 'engine.combat' && p.kind === 'encounter_started') return `遭遇开始：${p.data?.label || '未命名遭遇'}`;
  if (event.type === 'engine.combat' && p.kind === 'initiative') return `先攻：${(p.data?.order || []).map(item => `${item.name}(${item.total})`).join(' → ')}`;
  if (event.type === 'engine.combat') {
    const data = p.data || {};
    if (p.kind === 'move') return `移动：${p.actor || ''}${data.intent ? ` ${data.intent === 'pull' ? '拉开' : '靠近'}` : ''}${p.target ? ` ${p.target}` : ''}`;
    if (p.kind === 'attack') return `攻击：${p.actor || ''}${p.target ? ` → ${p.target}` : ''}`;
    if (p.kind === 'turn_segment') return data.boundary === 'round' ? `第 ${data.round} 回合开始`
      : data.note ? `${p.actor || ''} ${data.note}`.trim() : p.actor ? `轮到 ${p.actor}` : '回合推进';
    if (p.kind === 'combat_ended') return '战斗结束';
    if (p.kind === 'xp_awarded') return `获得经验${data.xp === undefined ? '' : `：${data.xp}`}`;
    if (p.kind === 'death_save') return `死亡豁免${p.actor ? `：${p.actor}` : ''}`;
    if (p.kind === 'condition') return `状态变化${p.actor ? `：${p.actor}` : ''}`;
    if (p.kind === 'damage') return `伤害结算${p.actor ? `：${p.actor}` : ''}`;
    return '战斗记录';
  }
  if (event.type === 'jiaobei.cast') return `茭杯${p.actor ? `：${p.actor}` : ''}${p.cup ? ` · ${p.cup}` : ''}`;
  if (event.type === 'model.call_recorded') return `模型调用 ${event.call_id || p.call_id || ''} · ${p.status || ''} · ${p.model || ''}`;
  if (event.type === 'constraint.activated') return `${p.subject || ''} · ${[p.content?.attitude, p.content?.wants].filter(Boolean).join('；')}`;
  if (event.type === 'beat.failed') return p.detail || '这一拍尚未完成';
  return p.description || p.text || names[event.type] || event.type;
}
