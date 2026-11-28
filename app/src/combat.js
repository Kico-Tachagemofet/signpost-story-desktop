import { effectiveEvents } from './events.js';

const ruleMessages = {
  OUT_OF_REACH: '够不到这个目标，先移动靠近再出手。',
  NO_MOVEMENT_LEFT: '本回合的移动步数已用完。',
  NO_SPATIAL: '这场战斗没有距离信息，暂时无法移动。',
  TARGET_INVALID: '这个目标已不在可选范围，请重新选择。',
  ACTION_ALREADY_USED: '本回合的标准动作已用，可使用附赠动作、移动或结束回合。',
  BONUS_ALREADY_USED: '本回合的附赠动作已用。',
};

export function combatErrorText(error) {
  if (!error) return '';
  const code = error.code || error.data?.code;
  const rule = error.rule_code || error.data?.rule_code;
  const detail = error.message || error.detail || error.data?.detail || '';
  if (code === 'NOT_YOUR_TURN') return '现在还没轮到你，请等这一回合结算完。';
  if (code === 'ENGINE_RULE') {
    if (ruleMessages[rule]) return ruleMessages[rule];
    if (/够不到/.test(detail)) return ruleMessages.OUT_OF_REACH;
    if (/没有剩余移动|移动额度/.test(detail)) return ruleMessages.NO_MOVEMENT_LEFT;
    if (/没有空间|没有距离/.test(detail)) return ruleMessages.NO_SPATIAL;
    if (/不是能|不在场|已倒下/.test(detail)) return ruleMessages.TARGET_INVALID;
  }
  return detail || '这个动作暂未完成，请稍后重试。';
}

const selectionFields = { cast: 'spell', ability: 'ability_id', use_item: 'item' };

export function combatInput(action, details = {}) {
  const { target, intent, slot_level } = details;
  if (!['attack', 'move', 'wait', 'freeform', ...Object.keys(selectionFields)].includes(action)) {
    throw new Error('请选择一个战斗动作。');
  }
  const input = { kind: 'combat_action', action };
  if (action === 'attack') {
    if (typeof target !== 'string' || !target.trim()) throw new Error('请先选一个攻击目标。');
    input.target = target;
  }
  if (action === 'move') {
    if (!['approach', 'pull'].includes(intent)) throw new Error('请先选靠近或拉开。');
    input.intent = intent;
    if (target) input.target = target;
  }
  const field = selectionFields[action];
  if (field) {
    if (typeof details[field] !== 'string' || !details[field].trim()) throw new Error('请先选定要使用的能力或物品。');
    input[field] = details[field];
    if (target) input.target = target;
    if (action === 'cast' && Number.isInteger(slot_level)) input.slot_level = slot_level;
  }
  if (action === 'freeform' || (action === 'ability' && details.text)) {
    if (typeof details.text !== 'string' || !details.text.trim()) throw new Error('请写下你的战斗动作。');
    input.text = details.text.trim();
    if (target) input.target = target;
  }
  return input;
}

function actionTargets(view, row) {
  const actor = view?.actions?.actor;
  const allies = (view?.party || []).filter(unit => !unit.dead && (row.id !== 'bardic' || unit.name !== actor));
  const foes = (view?.foes || []).filter(unit => !unit.dead && unit.hp > 0);
  const mode = row.target_mode;
  if (mode === 'self') return allies.filter(unit => unit.name === actor);
  if (mode === 'ally') return allies;
  if (mode === 'foe') return foes;
  return mode === 'any' ? [...allies, ...foes] : [];
}

export function combatAvailability(view, state = {}, { pending = false, waitingForTurn = false, ending = false, status = 'ready' } = {}) {
  const actions = view?.actions || {};
  const enabled = Boolean(view?.active && view.phase === 'ada_turn' && actions.available
    && status === 'ready' && !pending && !waitingForTurn && !ending
    && state.game && state.endpoint?.status === 'ready' && state.connected
    && !state.loading && !state.submitting && !state.call && !state.readOnly
    && !state.recovery && !state.openFailure && !state.sidebarImporting && !state.directorPending?.blocking);
  const intents = (actions.move?.intents || []).filter(intent => ['approach', 'pull'].includes(intent));
  const choices = rows => (rows || []).map(row => {
    const targets = actionTargets(view, row);
    const needsTarget = ['foe', 'ally'].includes(row.target_mode) && !row.target_optional;
    const reason = row.reason || (needsTarget && !targets.length ? '当前没有可选目标' : null);
    return { ...row, targets, needsTarget, reason, enabled: enabled && row.usable && !reason };
  });
  const attackAvailable = actions.attack?.available !== false;
  return {
    enabled,
    attackAvailable,
    attack: (actions.attack?.targets || []).map(target => ({
      ...target,
      enabled: enabled && attackAvailable && target.usable !== false && target.in_reach !== false,
    })),
    cast: choices(actions.cast?.spells),
    ability: choices(actions.ability?.items),
    use_item: choices(actions.item?.items),
    move: { enabled: enabled && intents.length > 0 && actions.move?.remaining_steps > 0,
      intents, targets: actions.move?.targets || [], remaining_steps: actions.move?.remaining_steps },
    wait: { enabled: enabled && Boolean(actions.wait?.available) },
    turnEconomy: actions.turn_economy || null,
  };
}

function contextKey(client, state) {
  return JSON.stringify([state.game?.game_id, state.game?.branch_id, client.epoch,
    state.endpoint?.port, state.endpoint?.token, Boolean(state.readOnly)]);
}

function readable(state) {
  return Boolean(state.game?.game_id && state.game?.branch_id && state.endpoint?.status === 'ready'
    && state.connected && !state.loading && !state.readOnly && !state.recovery && !state.openFailure);
}

function factsFor(state) {
  const events = effectiveEvents(state.events || []).filter(event => !event.game_id || event.game_id === state.game?.game_id);
  const last = predicate => events.findLast(predicate) || null;
  const engine = last(event => event.type.startsWith('engine.'));
  const awaiting = last(event => event.type === 'await.input');
  const input = last(event => event.type === 'player.action');
  const narration = last(event => event.type === 'narration.rendered');
  const started = last(event => event.type === 'engine.combat' && event.payload?.kind === 'encounter_started');
  const ended = last(event => event.type === 'engine.combat' && event.payload?.kind === 'combat_ended');
  const failure = last(event => event.type === 'beat.failed'
    || (event.type === 'model.call_recorded' && event.payload?.status === 'cancelled'));
  const end = ended && (!started || ended.seq > started.seq) ? ended : null;
  let closing = null;
  if (end) {
    for (const event of events) {
      if (event.type !== 'await.input' || event.seq <= end.seq
        || !['none', 'scene_end_or_move'].includes(event.payload?.reason)) continue;
      const beat = events.findLast(item => item.type === 'narration.rendered' && item.seq > end.seq && item.seq < event.seq
        && (!event.beat_id || !item.beat_id || event.beat_id === item.beat_id));
      if (beat) closing = { beat, awaiting: event };
    }
  }
  return { events, engine, awaiting, input, narration, started, end, failure, closing,
    seq: Math.max(engine?.seq || 0, awaiting?.seq || 0, input?.seq || 0),
    signature: events.filter(event => event.type.startsWith('engine.') || ['await.input', 'narration.rendered',
      'player.action', 'beat.failed', 'record.voided', 'model.call_recorded'].includes(event.type)).map(event => event.event_id || `${event.type}:${event.seq}`).join('|') };
}

export class CombatController {
  constructor(client) {
    this.client = client;
    this.listeners = new Set();
    this.started = false;
    this.scope = null;
    this.version = 0;
    this.operation = 0;
    this.scheduled = false;
    this.readable = false;
    this.fingerprint = null;
    this.view = null;
    this.status = 'idle';
    this.error = null;
    this.actionError = null;
    this.pending = false;
    this.turnFence = null;
    this.callFence = null;
    this.hadActive = false;
    this.closedEndSeq = 0;
    this.staleRetry = null;
    this.snapshot = { view: null, status: 'idle', visible: false, ending: false,
      pending: false, waitingForTurn: false, error: null, actionError: null };
  }

  subscribe = callback => { this.listeners.add(callback); return () => this.listeners.delete(callback); };
  getSnapshot = () => this.snapshot;

  start() {
    if (this.started) return () => this.dispose();
    this.started = true;
    this.unsubscribe = this.client.subscribe(() => this.synchronise());
    this.synchronise();
    return () => this.dispose();
  }

  dispose() {
    this.started = false;
    this.version++;
    this.operation++;
    this.abort?.abort();
    this.unsubscribe?.();
    this.unsubscribe = null;
    this.scheduled = false;
    this.scope = null;
  }

  reset(scope) {
    this.abort?.abort();
    this.version++;
    this.operation++;
    this.scope = scope;
    this.view = null;
    this.status = 'idle';
    this.error = null;
    this.actionError = null;
    this.pending = false;
    this.turnFence = null;
    this.callFence = null;
    this.hadActive = false;
    this.closedEndSeq = 0;
    this.staleRetry = null;
    this.fingerprint = null;
    this.readable = false;
  }

  synchronise() {
    if (!this.started) return;
    const state = this.client.getSnapshot();
    const scope = contextKey(this.client, state);
    if (scope !== this.scope) this.reset(scope);
    const canRead = readable(state);
    if (!canRead && this.readable) { this.abort?.abort(); this.version++; }
    this.readable = canRead;
    const facts = factsFor(state);
    if (state.call && this.callFence?.id !== state.call.id) {
      const alreadyAwaiting = (facts.awaiting?.call_id || facts.awaiting?.payload?.call_id) === state.call.id;
      this.callFence = { id: state.call.id, seq: Math.max(facts.input?.seq || 0, alreadyAwaiting ? 0 : facts.awaiting?.seq || 0) };
    }
    const fingerprint = JSON.stringify([scope, canRead, facts.signature, state.call?.id,
      state.lastCallStatus?.call_id, state.lastCallStatus?.status,
      Boolean(state.submitting), Boolean(state.narratorPending)]);
    const changed = fingerprint !== this.fingerprint;
    this.fingerprint = fingerprint;
    this.publish(state, facts);
    if (changed && canRead) this.scheduleRefresh();
  }

  scheduleRefresh() {
    if (this.scheduled || !this.started) return;
    this.scheduled = true;
    queueMicrotask(() => {
      this.scheduled = false;
      if (this.started && readable(this.client.getSnapshot())) void this.refresh();
    });
  }

  publish(state = this.client.getSnapshot(), facts = factsFor(state)) {
    const view = this.view;
    const end = facts.end;
    const closed = facts.closing;
    if (end && closed) {
      const laterInput = (facts.input?.seq || 0) > closed.awaiting.seq;
      const closingIdle = !state.call && !state.submitting && view?.phase === 'inactive';
      const failure = facts.failure;
      const sameFailedBeat = failure && failure.seq >= closed.beat.seq
        && (!failure.beat_id || !closed.beat.beat_id || failure.beat_id === closed.beat.beat_id)
        && (!failure.call_id || !closed.beat.call_id || failure.call_id === closed.beat.call_id);
      if ((!sameFailedBeat && (laterInput || closingIdle)) || this.closedEndSeq >= end.seq) this.closedEndSeq = Math.max(this.closedEndSeq, end.seq);
    }
    const unclosedEnd = Boolean(end && this.closedEndSeq < end.seq);
    const ending = Boolean(view && (unclosedEnd || (!view.active && this.hadActive && !end)));
    const endedAndClosed = Boolean(end && this.closedEndSeq >= end.seq);
    if (endedAndClosed && !view?.active) this.hadActive = false;
    const fresh = Boolean(view && (!Number.isInteger(view.last_seq) || view.last_seq >= facts.seq));
    const lastAwait = facts.awaiting;
    const currentActor = view?.actions?.actor || view?.awaiting || view?.current?.actor;
    const matchesTurn = Boolean(currentActor && lastAwait?.payload?.turn?.actor === currentActor);
    const turnArrived = boundary => Boolean(lastAwait && lastAwait.seq > boundary
      && matchesTurn
      && (!facts.failure || facts.failure.seq < (facts.narration?.seq || 0)));
    if (this.callFence && !state.call && !state.submitting && lastAwait?.seq > this.callFence.seq
      && (!facts.failure || facts.failure.seq < (facts.narration?.seq || 0))) this.callFence = null;
    if (!state.call && !state.submitting && view?.phase === 'ada_turn' && fresh) {
      if (this.turnFence && turnArrived(this.turnFence.seq)) this.turnFence = null;
    }
    const afterStart = facts.input && (!facts.started || facts.input.seq > facts.started.seq);
    const needsTurn = Boolean(afterStart && (facts.started || facts.input.payload?.kind === 'combat_action'));
    const awaited = Boolean(lastAwait && lastAwait.seq >= (facts.engine?.seq || 0)
      && lastAwait.seq > (facts.input?.seq || 0)
      && (!needsTurn || matchesTurn));
    const failureOpen = Boolean(facts.failure && facts.failure.seq > (facts.narration?.seq || 0));
    const initialTurn = Boolean(facts.started && view?.active && view.phase === 'ada_turn'
      && Number.isInteger(view.last_seq) && view.last_seq >= facts.seq
      && !state.call && !state.submitting && !this.turnFence && !this.callFence
      && !facts.events.some(event => event.seq > facts.started.seq
        && ['player.action', 'model.call_recorded', 'narration.rendered', 'beat.failed'].includes(event.type)));
    const waitingForTurn = Boolean(!fresh || this.turnFence || this.callFence || (!awaited && !initialTurn) || failureOpen);
    const visible = Boolean(view && !state.readOnly && state.game && !state.loading
      && (ending || (view.active && !(endedAndClosed && (view.last_seq || 0) < end.seq))));
    this.snapshot = { view, status: this.status, visible, ending,
      pending: this.pending, waitingForTurn, error: this.error, actionError: this.actionError };
    for (const callback of this.listeners) callback();
  }

  async refresh() {
    const state = this.client.getSnapshot();
    if (!this.started || !readable(state)) return null;
    const scope = contextKey(this.client, state);
    if (scope !== this.scope) this.reset(scope);
    const request = ++this.version;
    this.abort?.abort();
    this.abort = new AbortController();
    const endpoint = state.endpoint;
    const belongs = () => this.started && request === this.version && scope === this.scope
      && scope === contextKey(this.client, this.client.getSnapshot()) && readable(this.client.getSnapshot());
    this.status = 'loading';
    this.error = null;
    this.publish();
    try {
      const view = await this.client.request('/view/combat', undefined, { endpoint, signal: this.abort.signal });
      if (!belongs()) return null;
      this.view = view;
      this.hadActive ||= Boolean(view.active);
      this.status = 'ready';
      this.publish();
      const facts = factsFor(this.client.getSnapshot());
      if (Number.isInteger(view.last_seq) && view.last_seq < facts.seq && this.staleRetry !== facts.signature) {
        this.staleRetry = facts.signature;
        this.scheduleRefresh();
      } else if (!Number.isInteger(view.last_seq) || view.last_seq >= facts.seq) this.staleRetry = null;
      return view;
    } catch (error) {
      if (!belongs()) return null;
      this.status = 'error';
      this.error = error.name === 'AbortError' ? '战斗状态暂未连上，请再试一次。' : error.message || '战斗状态暂未读到。';
      this.publish();
      return null;
    }
  }

  async submit(action, details = {}) {
    const state = this.client.getSnapshot();
    if (this.pending || contextKey(this.client, state) !== this.scope) return null;
    const allowed = combatAvailability(this.view, state, this.snapshot);
    if (!allowed.enabled) return null;
    if (action === 'attack' && !allowed.attack.some(target => target.name === details.target && target.enabled)) return null;
    if (action === 'move' && (!allowed.move.enabled || !allowed.move.intents.includes(details.intent)
      || (details.target && !allowed.move.targets.some(target => target.name === details.target)))) return null;
    if (action === 'wait' && !allowed.wait.enabled) return null;
    const field = selectionFields[action];
    if (field) {
      const row = allowed[action].find(item => (item.id || item.name) === details[field]);
      if (!row?.enabled || (row.needsTarget && !details.target)
        || (details.target && !row.targets.some(target => target.name === details.target))) return null;
    }
    let body;
    try { body = combatInput(action, details); }
    catch (error) { this.actionError = error.message; this.publish(); return null; }
    const scope = this.scope;
    const operation = ++this.operation;
    const before = state.cursor || 0;
    this.pending = true;
    this.actionError = null;
    this.turnFence = { seq: before };
    this.publish();
    const belongs = () => this.started && operation === this.operation && scope === this.scope
      && scope === contextKey(this.client, this.client.getSnapshot());
    try {
      const result = await this.client.submit(body);
      if (!belongs()) return null;
      if (!result) {
        this.actionError = combatErrorText(this.client.getSnapshot().error);
        this.turnFence = null;
      } else {
        this.turnFence = { seq: Math.max(before, result.seq || 0), callId: result.call_id || null };
      }
      return result || null;
    } catch (error) {
      if (belongs()) { this.actionError = combatErrorText(error); this.turnFence = null; }
      return null;
    } finally {
      if (belongs()) { this.pending = false; this.publish(); this.scheduleRefresh(); }
    }
  }
}
