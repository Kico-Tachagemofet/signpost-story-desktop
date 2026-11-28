// T-057 K5-A: the only client-side bridge to /combat/runtime/*.
// Version routing is explicit: the runtime_begin event marks a runtime game;
// games without it stay on legacy. No field guessing and no local rule math.
import { beginVisual, copyVisual, finishVisual } from './runtime-visual.js';

const PREVIEW_ROUTE = '/combat/runtime/preview';
const COMMIT_ROUTE = '/combat/runtime/commit';
const END_TURN_ROUTE = '/combat/runtime/end-turn';
const ADVANCE_ROUTE = '/combat/runtime/advance';
const RESPONSE_ROUTE = '/combat/runtime/response';
const CONTROL_ROUTE = '/combat/runtime/control';
const VIEW_ROUTE = '/combat/runtime/view';
const REQUEST_STATUS_ROUTE = '/combat/runtime/request-status';

const RULE_TEXT = {
  OUT_OF_RANGE: '目标超出这个动作的实际射程。',
  KNOWN_BLOCKED: '已知地形挡住了路线或效果。',
  RESOURCE_REQUIRED: '没有可支付的资源；这一项不能执行。',
  SPELL_SLOT_REQUIRED: '没有可用的法术位。',
  MISSING_RESOLVER: '这个能力还没有接入执行器，不能扣费执行。',
  PENDING_ROOT: '上一个动作还在等待反应或结算。',
  STALE_REVISION: '战斗状态已更新，请重新预览。',
  COST_RESOURCE_BINDING: '服务端没有找到唯一可支付的资源。',
  BUDGET_EXCEEDED: '本回合的资源不足以支付这个动作。',
  INVALID_TARGET: '目标已不在可选范围。',
  TARGET_INVALID: '目标已不在可选范围。',
  COMMAND_SHAPE: '这个操作缺少服务端需要的选择。',
  REQUEST_REUSE: '这个请求号已经属于另一条命令。',
  REQUEST_ID_MISMATCH: '回应窗口已经变化，请重新读取。',
  RESPONSE_WINDOW: '这个反应窗口已经关闭。',
  RESPONSE_RESPONDER: '这个反应窗口没有发给你。',
  RESPONSE_OPTION: '这个回应选项已不在窗口里。',
  ROUND_READ_REQUIRED: '现在停在整轮阅读门。',
  READ_NOT_PRESENTED: '这一轮还没有可确认的正文或战斗记录选择。',
  NARRATIVE_PHASE: '正文状态已经变化，请重新读取。',
  READ_RANGE_MISMATCH: '阅读记录的范围已经变化，请重新读取。',
  CONTROL_SHAPE: '控制命令不完整。',
  CONTROL_DATA: '控制命令的数据不完整。',
  CONTROL_OPERATION: '服务端不接受这个控制操作。',
  SCOPE_MISMATCH: '这场战斗不属于当前局。',
  COMBAT_ENDED: '战斗已经结束。',
  NO_RUNTIME_COMBAT: '这一局没有运行战斗记录。',
  RUNTIME_COMBAT_EXISTS: '这一局已有运行战斗记录。',
  RUNTIME_COMBAT_ACTIVE: '新版本战斗进行中，旧战斗入口已关闭。',
  RUNTIME_CONTENT_MISMATCH: '保存的战斗内容版本与当前安装不一致。',
  RUNTIME_VERSION_MISMATCH: '保存的战斗运行版本与当前版本不一致。',
  UNAUTHORIZED: '引擎令牌失效，请重新打开应用。',
  AUTONOMOUS_SEAT: '这是同伴/引擎的席位，你不能替他行动。',
  MAP_SUPPORT_REQUIRED: '这个落点有多个已知支撑面，请先选择落在哪一面。',
  MAP_POINT_OUTSIDE: '这个点不在所选楼层的已知地面上。',
  MAP_LAYER_UNKNOWN: '这层尚未出现在你的地图资料中，请重新读取。',
};

const CODE_TEXT = {
  NO_RUNTIME_COMBAT: '这一局没有运行战斗记录。',
  RUNTIME_COMBAT_EXISTS: '这一局已有运行战斗记录。',
  RUNTIME_COMBAT_ACTIVE: '新版本战斗进行中，旧战斗入口已关闭。',
  RUNTIME_CONTENT_MISMATCH: '保存的战斗内容版本与当前安装不一致。',
  RUNTIME_VERSION_MISMATCH: '保存的战斗运行版本与当前版本不一致。',
  UNAUTHORIZED: '引擎令牌失效，请重新打开应用。',
  NOT_YOUR_TURN: '现在不是你的回合。',
};

function cleanDetail(detail) {
  if (typeof detail !== 'string') return '';
  return detail.replace(/^[A-Z][A-Z0-9_]*\s*[：:]\s*/, '').trim();
}

export function runtimeErrorText(error) {
  if (!error) return '';
  const code = error.code || error.data?.code;
  const rule = error.rule_code || error.data?.rule_code;
  const raw = String(error.message || error.data?.detail || error.detail || '');
  const wrapped = raw.match(/^RuntimeRule:\s*([A-Z][A-Z0-9_]*)\s*[：:]\s*([\s\S]*)$/);
  if (wrapped) {
    const innerCode = wrapped[1], innerDetail = wrapped[2].trim();
    if (RULE_TEXT[innerCode]) return RULE_TEXT[innerCode];
    if (CODE_TEXT[innerCode]) return CODE_TEXT[innerCode];
    return innerDetail || '服务端拒绝了这个动作。';
  }
  const detail = cleanDetail(raw);
  if (code === 'AUTONOMOUS_SEAT') return RULE_TEXT.AUTONOMOUS_SEAT;
  if (code === 'RUNTIME_RULE') {
    if (RULE_TEXT[rule]) return RULE_TEXT[rule];
    const prefix = (error.message || '').match(/^([A-Z][A-Z0-9_]*)\s*[：:]/);
    if (prefix && RULE_TEXT[prefix[1]]) return RULE_TEXT[prefix[1]];
    return detail || '服务端拒绝了这个动作。';
  }
  if (code && CODE_TEXT[code]) return CODE_TEXT[code];
  if (code && RULE_TEXT[code]) return RULE_TEXT[code];
  if (/Failed to fetch|NetworkError|Load failed/i.test(detail)) return '引擎连接中断，请重试。';
  return detail || code || '这个战斗操作暂未完成。';
}

function timeoutText(error) {
  return error?.name === 'AbortError' ? '战斗结算等待超时；可以重试提交。' : runtimeErrorText(error);
}

function requestId(prefix) {
  const uuid = globalThis.crypto?.randomUUID?.() || `${Date.now()}-${Math.random().toString(16).slice(2)}`;
  return `ui-k5-${prefix}-${uuid}`;
}

function readable(state) {
  return Boolean(state?.game?.game_id && state.game.branch_id && state.endpoint?.status === 'ready'
    && state.connected && !state.loading && !state.readOnly && !state.recovery && !state.openFailure);
}

function contextKey(client, state) {
  return JSON.stringify([state.game?.game_id, state.game?.branch_id, client.epoch,
    state.endpoint?.port, state.endpoint?.token, Boolean(state.readOnly)]);
}

function playerIdOf(view) {
  return (view?.participants || []).find(participant => participant.controller === 'player')?.entity_id || null;
}

function mapPoint(point) {
  const xy = { x_u: Math.round(point.x_u), y_u: Math.round(point.y_u) };
  if (typeof point.layer_id === 'string') return { ...xy, layer_id: point.layer_id,
    ...(typeof point.surface_id === 'string' ? { surface_id: point.surface_id } : {}) };
  return { ...xy, z_u: Math.round(point.z_u || 0) };
}

function pointField(command) {
  return command?.action === 'move' ? 'destination' : ['cast', 'spell'].includes(command?.action) ? 'point' : null;
}

function isResolvedMapCommand(command, field) {
  const point = command?.[field];
  return Boolean(point && ['x_u', 'y_u', 'z_u'].every(key => Number.isFinite(point[key]))
    && typeof point.surface_id === 'string' && typeof point.layer_id === 'string');
}

// The service now maps a missing runtime record to 409 NO_RUNTIME_COMBAT. The
// explicit `combat.runtime` event written by runtime_begin remains the cheap
// marker so legacy games never call the runtime endpoint at all.
export function isMissingRuntime(error) {
  return (error?.code || error?.data?.code) === 'NO_RUNTIME_COMBAT';
}

export function hasRuntimeRecord(state) {
  return (state?.events || []).some(event => event.type === 'combat.runtime');
}

const EMPTY = Object.freeze({
  status: 'idle', view: null, error: null, actionError: null,
  pending: false, previewPending: false, preview: null, visual: null, retry: null,
  observerId: null, playerId: null, advanceNote: null, receipt: null, lastResult: null,
  submission: null, checkingSubmission: false, requestStateError: null, requestScope: null,
  advancing: false,
});

export class RuntimeCombatController {
  constructor(client) {
    this.client = client;
    this.started = false;
    this.scope = null;
    this.operation = 0;
    this.probeOperation = 0;
    this.abort = null;
    this.scheduled = false;
    this.probeSchedule = null;
    this.probeFlight = null;
    this.probeQueued = false;
    this.observer = null;
    this.signature = null;
    this.snapshot = { ...EMPTY };
    this.advanceRun = null;
  }

  subscribe = callback => { this.listeners = this.listeners || new Set(); this.listeners.add(callback); return () => this.listeners.delete(callback); };
  getSnapshot = () => this.snapshot;

  publish(values = {}) {
    this.snapshot = { ...this.snapshot, ...values };
    for (const callback of this.listeners || []) callback();
  }

  start() {
    if (this.started) return () => this.dispose();
    this.started = true;
    this.unsubscribe = this.client.subscribe(() => this.synchronise());
    this.synchronise();
    return () => this.dispose();
  }

  dispose() {
    this.interruptAdvance();
    this.started = false;
    this.operation++;
    this.probeOperation++;
    this.abort?.abort();
    this.previewAbort?.abort();
    this.stopRecovery();
    this.unsubscribe?.();
    this.unsubscribe = null;
    this.scheduled = false;
    this.probeSchedule = null;
    this.probeFlight = null;
    this.probeQueued = false;
    this.scope = null;
  }

  synchronise() {
    if (!this.started) return;
    const state = this.client.getSnapshot();
    if (this.advanceRun && (state.submitting || state.sidebarImporting)) this.interruptAdvance();
    const scope = contextKey(this.client, state);
    if (scope !== this.scope) this.reset(scope);
    if (!readable(state)) {
      this.abort?.abort();
      this.abort = null;
      this.probeFlight = null;
      this.probeQueued = false;
      this.probeSchedule = null;
      this.scheduled = false;
      if (this.snapshot.previewPending) { this.previewAbort?.abort(); this.operation++; }
      this.stopRecovery();
      this.probeOperation++;
      // A temporary transport outage is not a result. Preserve the original
      // request until the same scope reconnects or a different scope resets it.
      if (this.snapshot.submission) this.publish({ error: '引擎连接暂时中断；这次操作的结果仍待确认。' });
      else if (this.snapshot.status !== 'idle') this.publish({ ...EMPTY, status: 'idle' });
      this.signature = null;
      return;
    }
    const signature = JSON.stringify([state.cursor, state.revision, state.game?.branch_id,
      state.lastCallStatus?.call_id, state.lastCallStatus?.status]);
    if (!hasRuntimeRecord(state)) {
      this.abort?.abort();
      this.abort = null;
      this.probeFlight = null;
      this.probeQueued = false;
      this.probeSchedule = null;
      this.scheduled = false;
      if (this.snapshot.previewPending) { this.previewAbort?.abort(); this.operation++; }
      this.probeOperation++;
      this.signature = null;
      if (this.snapshot.status !== 'absent' || this.snapshot.view) {
        this.observer = null;
        this.publish({ ...EMPTY, status: 'absent' });
      }
      return;
    }
    if (signature !== this.signature) {
      this.signature = signature;
      this.scheduleProbe();
      if (this.snapshot.submission && !this.snapshot.pending) this.scheduleRecovery();
    }
  }

  reset(scope) {
    this.interruptAdvance();
    this.abort?.abort();
    this.previewAbort?.abort();
    this.stopRecovery();
    this.probeOperation++;
    this.operation++;
    this.scope = scope;
    this.observer = null;
    this.scheduled = false;
    this.probeSchedule = null;
    this.probeFlight = null;
    this.probeQueued = false;
    this.signature = null;
    this.snapshot = { ...EMPTY };
    for (const callback of this.listeners || []) callback();
  }

  scheduleProbe() {
    if (this.advanceRun) { this.signature = null; return; }
    if (this.probeFlight?.scope === this.scope) { this.probeQueued = true; return; }
    if (this.scheduled || !this.started) return;
    const scheduled = { scope: this.scope };
    this.probeSchedule = scheduled;
    this.scheduled = true;
    queueMicrotask(() => {
      if (this.probeSchedule !== scheduled) return;
      this.probeSchedule = null;
      this.scheduled = false;
      if (this.started && scheduled.scope === this.scope && readable(this.client.getSnapshot())) void this.probe();
    });
  }

  async probe() {
    if (!this.started || !readable(this.client.getSnapshot())) return;
    if (this.probeFlight?.scope === this.scope) {
      this.probeQueued = true;
      return this.probeFlight.promise;
    }
    if (this.snapshot.pending || this.snapshot.previewPending) {
      // Do not swallow a signature while a mutation owns the wire: the event
      // that arrived during the mutation must trigger a probe once it settles.
      this.signature = null;
      return;
    }
    const operation = ++this.probeOperation;
    const scope = this.scope;
    const flight = { scope, abort: new AbortController(), promise: null };
    this.probeFlight = flight;
    this.probeQueued = false;
    this.abort = flight.abort;
    const belongs = () => this.started && operation === this.probeOperation && scope === this.scope
      && scope === contextKey(this.client, this.client.getSnapshot()) && readable(this.client.getSnapshot());
    flight.promise = Promise.resolve().then(async () => {
      try {
        if (!belongs()) return;
        this.publish({ status: this.snapshot.view ? this.snapshot.status : 'probing', error: null });
        // Same-scope notifications share this read. Aborting fetch cannot
        // remove a GET already admitted to the Host's work queue.
        const response = await this.client.request(VIEW_ROUTE, undefined, { signal: flight.abort.signal });
        if (!belongs()) return;
        const view = response?.view;
        if (!view) throw new Error('运行战斗状态没有带回视图。');
        const playerId = playerIdOf(view);
        this.applyView(view, playerId, { fromProbe: true, requestScope: response.request_scope });
      } catch (error) {
        if (!belongs() || error.name === 'AbortError') return;
        if (isMissingRuntime(error)) {
          this.observer = null;
          this.publish({ ...EMPTY, status: 'absent' });
          return;
        }
        this.publish({ status: this.snapshot.view ? this.snapshot.status : 'error', error: runtimeErrorText(error) });
      } finally {
        if (this.probeFlight === flight) {
          this.probeFlight = null;
          const follow = this.probeQueued;
          this.probeQueued = false;
          if (this.abort === flight.abort) this.abort = null;
          if (follow && belongs()) {
            if (this.snapshot.pending || this.snapshot.previewPending || this.advanceRun) this.signature = null;
            else this.scheduleProbe();
          }
        }
      }
    });
    return flight.promise;
  }

  applyView(view, playerId = null, { fromProbe = false, requestScope } = {}) {
    const id = playerId || playerIdOf(view) || this.observer;
    const game = this.client.getSnapshot().game;
    if (view?.scope?.game_id !== game?.game_id || view?.scope?.branch_id !== game?.branch_id) return false;
    if (view.contract_version === 'common-combat/2' && (!requestScope || requestScope.game_id !== game.game_id
      || requestScope.branch_id !== game.branch_id || typeof requestScope.session_id !== 'string')) {
      this.publish({ error: '当前战斗缺少这次打开手札的确认，请重新读取。' }); return false;
    }
    if (this.snapshot.submission && view.combat_id !== this.snapshot.submission.combat_id) return false;
    // A read begun before a mutation may finish afterward. It cannot roll the
    // visible budget/position back once the newer revision has been applied.
    if (view.combat_id === this.snapshot.view?.combat_id && Number.isInteger(view.revision)
      && Number.isInteger(this.snapshot.view.revision) && view.revision < this.snapshot.view.revision) return false;
    // Mutation endpoints return the default observer view. After ending the
    // player's turn that is the autonomous seat, not the player. Never replace
    // the player's body/budget with another seat's view; re-read with the
    // explicit observer instead.
    if (this.observer && view?.observer_id && view.observer_id !== this.observer) {
      if (fromProbe) {
        this.publish({ error: '服务端返回的观察者视图与当前玩家席位不一致，请重新读取。' });
        return false;
      }
      this.signature = null;
      this.scheduleProbe();
      return false;
    }
    if (id) this.observer = id;
    const stalePreview = this.snapshot.preview && this.snapshot.preview.data?.based_on_revision !== view.revision;
    const staleVisual = this.snapshot.visual && (this.snapshot.visual.based_on_revision !== view.revision
      || this.snapshot.visual.combat_id !== view.combat_id || this.snapshot.visual.observer_id !== view.observer_id);
    if (staleVisual && !this.snapshot.submission) {
      this.previewAbort?.abort(); this.operation++;
    }
    const roundChanged = Boolean(this.snapshot.view && Number.isInteger(view.round)
      && view.round !== this.snapshot.view.round);
    this.publish({
      status: view.phase === 'ended' ? 'ended' : 'active',
      view,
      requestScope: view.contract_version === 'common-combat/2' ? { ...requestScope } : null,
      playerId: id,
      observerId: view.observer_id || id,
      error: null,
      ...(stalePreview || staleVisual ? { preview: null, visual: null, previewPending: false } : {}),
      ...(this.snapshot.view?.combat_id && this.snapshot.view.combat_id !== view.combat_id ? { lastResult: null } : {}),
      // A new round starts clean; the previous round's autonomous reaction note
      // belongs to the settled round, not to the player's fresh turn.
      ...(roundChanged ? { advanceNote: null } : {}),
    });
    return true;
  }

  canAct() {
    const { view, playerId, pending, previewPending, error, submission } = this.snapshot;
    return Boolean(readable(this.client.getSnapshot()) && view && view.phase === 'active_turn' && view.selected_actor_id === playerId
      && view.own_budget?.phase === 'active' && !(view.pending_options || []).length
      && !pending && !previewPending && !error && !submission && !this.advanceRun);
  }

  runtimeBody(body) {
    if (this.snapshot.view?.contract_version !== 'common-combat/2') return body;
    if (!this.snapshot.requestScope) throw new Error('请先重新读取当前战斗。');
    return { ...body, scope: { ...this.snapshot.requestScope } };
  }

  canAim() {
    const { view, playerId, pending, error, submission } = this.snapshot;
    return Boolean(readable(this.client.getSnapshot()) && view?.phase === 'active_turn' && view.selected_actor_id === playerId
      && view.own_budget?.phase === 'active' && !(view.pending_options || []).length && !pending && !error && !submission && !this.advanceRun);
  }

  canAdvance(internal = false) {
    const { view, playerId, pending, previewPending, error, submission } = this.snapshot;
    if (!readable(this.client.getSnapshot()) || !view || pending || previewPending || error || submission || this.advanceRun && !internal) return false;
    if ((view.pending_options || []).length) return false;
    if (view.phase === 'awaiting_reaction') return true;
    if (view.kind === 'CommonPublicView' && view.phase === 'active_turn' && view.selected_actor_id !== playerId) return true;
    return Boolean(view.phase === 'active_turn' && view.selected_actor_id && view.selected_actor_id !== playerId);
  }

  async advance() {
    const view = this.snapshot.view;
    if (!view || !this.canAdvance()) return null;
    const run = { scope: this.scope, requestScope: JSON.stringify(this.snapshot.requestScope), combatId: view.combat_id, cancelled: false };
    this.advanceRun = run; this.publish({ advancing: true });
    let response = null, previous = null, reactions = [];
    const belongs = () => this.started && this.advanceRun === run && !run.cancelled && this.scope === run.scope
      && run.scope === contextKey(this.client, this.client.getSnapshot()) && JSON.stringify(this.snapshot.requestScope) === run.requestScope
      && this.snapshot.view?.combat_id === run.combatId && readable(this.client.getSnapshot());
    try {
      for (let segment = 0; segment < 32 && belongs(); segment++) {
        const current = this.snapshot.view, beforeRevision = current.revision;
        const body = { request_id: requestId('advance'), expected_revision: beforeRevision, ...(previous ? { continuation_from: previous } : {}) };
        response = await this.mutate(ADVANCE_ROUTE, body, { advanceRun: run });
        if (!response || !belongs()) break;
        reactions.push(...(response.autonomous_reactions || []));
        this.publish({ advanceNote: { stopped_reason: response.stopped_reason, reactions, ended: response.combat_ended || null } });
        const proof = response.advance_confirmation;
        const internal = ['automatic_step_completed', 'automatic_turn_completed'].includes(response.stopped_reason);
        const scope = this.snapshot.requestScope;
        const confirmed = proof?.schema === 'runtime-advance-confirmation/1' && proof.status === 'committed'
          && proof.request_id === body.request_id && proof.game_id === scope?.game_id && proof.branch_id === scope?.branch_id
          && proof.session_id === scope?.session_id && proof.combat_id === run.combatId
          && typeof proof.commit_event_id === 'string' && proof.commit_event_id.length > 0 && /^sha256:[a-f0-9]{64}$/.test(proof.result_digest || '')
          && Number.isSafeInteger(proof.host_revision) && Number.isSafeInteger(proof.view_revision) && proof.view_revision === response.view?.revision
          && response.view.revision === this.snapshot.view.revision && response.view.revision > beforeRevision;
        // Only a direct successful normal segment authorizes the next POST.
        // GET reconciliation, replay, empty progress and every real stop end it.
        if (!internal || !confirmed || response.replayed || response.result_pending || !this.canAdvance(true)) break;
        previous = body.request_id;
      }
      return response;
    } finally {
      if (this.advanceRun === run) { this.advanceRun = null; this.publish({ advancing: false }); this.scheduleProbe(); }
    }
  }

  interruptAdvance() {
    if (this.advanceRun) this.advanceRun.cancelled = true;
  }

  async preview(command) {
    if (!this.snapshot.view || this.snapshot.pending || this.snapshot.submission) return null;
    // Only a changed map point replaces an in-flight read. Double clicks and
    // entity attacks retain the existing request guard and expensive query.
    if (this.snapshot.previewPending && (!command?.[pointField(command)]
      || JSON.stringify(command) === JSON.stringify(this.previewCommand))) return null;
    this.previewAbort?.abort();
    this.previewAbort = new AbortController();
    this.previewCommand = copyVisual(command);
    const operation = ++this.operation;
    const scope = this.scope;
    const visual = beginVisual(this.snapshot.view, command, requestId('preview'));
    const belongs = () => this.started && operation === this.operation && scope === this.scope
      && scope === contextKey(this.client, this.client.getSnapshot()) && readable(this.client.getSnapshot())
      && this.snapshot.view?.combat_id === visual.combat_id && this.snapshot.view?.revision === visual.based_on_revision;
    this.publish({ previewPending: true, preview: null, visual, actionError: null, retry: null, lastResult: null });
    try {
      const response = await this.client.request(PREVIEW_ROUTE, this.runtimeBody({ request_id: visual.request_id, command }), { timeout: 60000, signal: this.previewAbort.signal });
      if (!belongs()) return null;
      if (Number.isInteger(response.preview?.based_on_revision) && response.preview.based_on_revision !== visual.based_on_revision) {
        this.publish({ previewPending: false, preview: null, visual: null, actionError: RULE_TEXT.STALE_REVISION });
        this.scheduleProbe(); return null;
      }
      const field = pointField(command);
      const resolutionRequired = Boolean(field && typeof command[field]?.layer_id === 'string');
      const resolved = response.resolved_command;
      const sceneKey = command.action === 'use_connection' ? 'connection_id' : command.action === 'interact' ? 'interaction_id' : null;
      const canConfirm = (!resolutionRequired || isResolvedMapCommand(resolved, field))
        && (!sceneKey || Boolean(resolved?.action === command.action && resolved[sceneKey] === command[sceneKey]
          && Number.isInteger(response.preview?.based_on_revision)));
      this.publish({ previewPending: false, visual: finishVisual(visual, response), preview: {
        command: resolved || command, requestCommand: command, data: response.preview,
        supports: Array.isArray(response.supports) ? response.supports : [], canConfirm,
        summary: response.action_summary || null,
      }, actionError: response.preview?.legal && !canConfirm ? (sceneKey ? '尚未收到这项操作的完整确认信息，请重新预览。' : '宿主尚未返回这个落点的完整位置，请重新预览。') : null });
      return response.preview;
    } catch (error) {
      if (belongs()) this.publish({ previewPending: false, visual: null, actionError: timeoutText(error) });
      return null;
    }
  }

  moveTo(point) {
    return this.preview({
      action: 'move', actor_id: this.snapshot.playerId,
      destination: mapPoint(point),
    });
  }

  async attackTarget(targetId, { weaponInstanceId = null, hand = null } = {}) {
    if (!this.canAct() || this.snapshot.previewPending || this.snapshot.pending || this.snapshot.submission) return null;
    if (hand !== null && !['main', 'offhand'].includes(hand)) return null;
    if (weaponInstanceId !== null && !this.selectedAbilities()?.equipment?.some(row => row.instance_id === weaponInstanceId)) return null;
    const scope = this.scope, combatId = this.snapshot.view.combat_id;
    const command = { action: 'attack', actor_id: this.snapshot.playerId, target_id: targetId,
      ...(weaponInstanceId === null ? {} : { weapon_instance_id: weaponInstanceId }), ...(hand === null ? {} : { hand }) };
    const result = await this.preview(command), current = this.snapshot.preview;
    // A click on a known combat foe is the user's attack instruction. Keep the
    // same server preview/revision gate, then commit that exact plain attack.
    // Other resources or targets retain the existing preview confirmation.
    const ordinaryCosts = Array.isArray(result?.costs) && result.costs.every(cost =>
      ['cost.action', 'cost.bonus_action'].includes(cost.cost_id)
      || cost.resource?.namespace === 'turn' && ['main', 'bonus'].includes(cost.resource?.resource_id));
    if (result?.legal && ordinaryCosts && current?.requestCommand === command && current.canConfirm !== false
        && Number.isInteger(result.based_on_revision) && result.based_on_revision === this.snapshot.view?.revision
        && scope === this.scope && this.snapshot.view?.combat_id === combatId && this.canAct()
        && this.snapshot.view.participants?.some(row => row.entity_id === targetId && row.controller === 'hostile_ai')) return this.confirmPreview();
    return result;
  }

  selectedAbilities() { return this.snapshot.view?.own_body?.selected_abilities || null; }

  knowsAbility(action) {
    return Boolean(this.selectedAbilities()?.features?.some(row => row.action === action && row.available && !row.trigger_only));
  }

  grantBardic(targetId) {
    if (!this.canAct() || !this.knowsAbility('bardic_grant') || !this.snapshot.view.participants.some(row => row.entity_id === targetId)) return null;
    return this.preview({ action: 'bardic_grant', actor_id: this.snapshot.playerId, target_id: targetId });
  }

  setBardicRoll(enabled) {
    if (!this.canAct() || !this.knowsAbility('bardic_roll') || typeof enabled !== 'boolean') return null;
    return this.preview({ action: 'bardic_roll', actor_id: this.snapshot.playerId, enabled });
  }

  useCunningAction(action, bonus) {
    if (!this.canAct() || !['dash', 'disengage', 'hide'].includes(action) || !this.knowsAbility(action)
        || typeof bonus !== 'boolean') return null;
    return this.preview({ action, actor_id: this.snapshot.playerId, bonus });
  }

  equipWeapons(ids) {
    const equipment = this.selectedAbilities()?.equipment || [];
    if (!this.canAct() || !this.knowsAbility('equip') || !Array.isArray(ids) || ids.length < 1 || ids.length > 2
        || new Set(ids).size !== ids.length || ids.some(id => !equipment.some(row => row.instance_id === id))) return null;
    return this.preview({ action: 'equip', actor_id: this.snapshot.playerId, weapon_instance_ids: [...ids] });
  }

  moveRelative(targetId, direction, displacementUnits) {
    if (!this.canAct() || !['approach', 'withdraw'].includes(direction)
      || !Number.isSafeInteger(displacementUnits) || displacementUnits <= 0) return null;
    return this.preview({ action: 'move', actor_id: this.snapshot.playerId, target_id: targetId,
      direction, displacement_u: displacementUnits });
  }

  jumpRelative(targetId, direction, displacementUnits) {
    if (!this.canAct() || !this.knowsAbility('jump') || !['approach', 'withdraw'].includes(direction)
        || !Number.isSafeInteger(displacementUnits) || displacementUnits <= 0) return null;
    return this.preview({ action: 'jump', actor_id: this.snapshot.playerId, target_id: targetId,
      direction, displacement_u: displacementUnits });
  }

  castAt(spellName, slotLevel, point) {
    return this.preview({
      action: 'cast', actor_id: this.snapshot.playerId, spell_name: spellName,
      slot_level: Number(slotLevel),
      point: mapPoint(point),
    });
  }

  castKnown(definitionId, choice, slotLevel = null) {
    if (!this.canAct() || !this.snapshot.view.known_spells?.some(row => row.definition_id === definitionId && row.available)) return null;
    if (!choice || Object.keys(choice).length !== 1 || !['target_id', 'target_ids', 'anchor_id'].includes(Object.keys(choice)[0])) return null;
    const ids = Object.hasOwn(choice, 'target_ids') ? choice.target_ids : [choice.target_id || choice.anchor_id];
    const known = new Set(this.snapshot.view.participants.map(row => row.entity_id));
    if (!Array.isArray(ids) || !ids.length || new Set(ids).size !== ids.length || ids.some(id => !known.has(id))) return null;
    if (slotLevel !== null && (!Number.isSafeInteger(slotLevel) || slotLevel < 0 || slotLevel > 9)) return null;
    return this.preview({ action: 'cast', actor_id: this.snapshot.playerId, definition_id: definitionId, ...choice,
      ...(slotLevel === null ? {} : { slot_level: slotLevel }) });
  }

  castKnownAt(definitionId, point, slotLevel = null) {
    if (!this.canAim() || this.snapshot.view?.spatial_profile !== 'layered_2d.v1'
        || !this.snapshot.view.known_spells?.some(row => row.definition_id === definitionId && row.available && row.selection === 'point')) return null;
    if (!Number.isFinite(point?.x_u) || !Number.isFinite(point?.y_u) || typeof point?.layer_id !== 'string') return null;
    if (slotLevel !== null && (!Number.isSafeInteger(slotLevel) || slotLevel < 0 || slotLevel > 9)) return null;
    return this.preview({ action: 'cast', actor_id: this.snapshot.playerId, definition_id: definitionId, point: mapPoint(point),
      ...(slotLevel === null ? {} : { slot_level: slotLevel }) });
  }

  standUp() { return this.canAct() ? this.preview({ action: 'stand', actor_id: this.snapshot.playerId }) : null; }
  investigateIllusion(effectId) {
    if (!this.canAct() || !this.snapshot.view.spatial?.regions?.some(row => row.effect_id === effectId && row.shape === 'image_proxy' && row.investigable)) return null;
    return this.preview({ action: 'investigate_illusion', actor_id: this.snapshot.playerId, illusion_id: effectId });
  }

  useConnection(connectionId) {
    if (!this.canAct()) return null;
    return this.preview({ action: 'use_connection', connection_id: connectionId,
      ...(this.snapshot.view?.kind === 'CommonPublicView' ? { actor_id: this.snapshot.playerId } : {}) });
  }

  interact(interactionId) {
    if (!this.canAct()) return null;
    return this.preview({ action: 'interact', interaction_id: interactionId });
  }

  chooseSupport(support) {
    const preview = this.snapshot.preview;
    if (!preview || this.snapshot.pending || this.snapshot.previewPending) return null;
    const field = pointField(preview.requestCommand);
    const point = preview.requestCommand?.[field];
    const offered = (preview.supports || []).find(item => item.surface_id === support?.surface_id
      && item.layer_id === support?.layer_id && item.layer_id === point?.layer_id);
    if (!field || !offered) return null;
    return this.preview({ ...preview.requestCommand, [field]: {
      x_u: point.x_u, y_u: point.y_u, layer_id: point.layer_id, surface_id: offered.surface_id,
    } });
  }

  cancelPreview() {
    if (this.snapshot.pending || this.snapshot.submission) return;
    this.previewAbort?.abort(); this.operation++;
    this.publish({ preview: null, visual: null, previewPending: false, actionError: null, retry: null });
    if (this.signature === null) this.scheduleProbe();
  }

  async mutate(route, body, { clearPreview = false, retryable = true, advanceRun = null } = {}) {
    if (this.advanceRun && this.advanceRun !== advanceRun) this.interruptAdvance();
    if (this.snapshot.pending) return null;
    body = this.runtimeBody(body);
    if (this.snapshot.submission && this.snapshot.submission.request_id !== body.request_id) return null;
    this.stopRecovery();
    const operation = ++this.operation;
    const scope = this.scope;
    const belongs = () => this.started && operation === this.operation && scope === this.scope
      && scope === contextKey(this.client, this.client.getSnapshot());
    const state = this.client.getSnapshot();
    const previous = this.snapshot.submission;
    const continuation = body.response && this.snapshot.lastResult?.receipt?.status === 'pending' ? this.snapshot.lastResult : null;
    const attempt = { request_id: body.request_id, route, body,
      game_id: state.game?.game_id, branch_id: state.game?.branch_id, combat_id: this.snapshot.view?.combat_id,
      scope, command: body.command || previous?.command || continuation?.command || null,
      summary: this.snapshot.preview?.summary || previous?.summary || continuation?.summary || null,
      costs: this.snapshot.preview?.data?.costs || previous?.costs || continuation?.costs || [],
      visual: copyVisual(previous?.visual || continuation?.visual || (body.command ? this.snapshot.visual : null)),
      minimum_revision: previous?.minimum_revision ?? this.snapshot.view?.revision,
      status: 'pending', checked: false, waitingForView: false };
    this.publish({ pending: true, actionError: null, retry: null, submission: attempt,
      requestStateError: null, checkingSubmission: false, lastResult: null });
    try {
      const response = await this.client.request(route, body, { timeout: 60000 });
      if (!belongs()) return null;
      const minimum = Math.max(...[attempt.minimum_revision, response?.runtime_revision, response?.view_revision,
        response?.receipt?.revision].filter(Number.isInteger));
      const applied = !response?.result_pending && this.matchesAttemptView(response?.view, attempt, minimum)
        && this.applyView(response.view, this.snapshot.playerId, { requestScope: response.request_scope });
      if (!applied) {
        // A 200 can acknowledge a durable action while its view failed to
        // render. Confirmation still needs the same fresh-view gate as a
        // timed-out transport; an old screen must not unlock another action.
        this.publish({ pending: false, submission: { ...attempt, status: 'committed', checked: true,
          waitingForView: true, minimum_revision: minimum }, retry: retryable ? { route, body } : null,
          ...(response?.receipt ? { receipt: response.receipt } : {}), lastResult: null });
        void this.checkSubmission();
        return null;
      }
      this.publish({
        pending: false, submission: null,
        ...(clearPreview ? { preview: null, visual: null } : {}),
        ...(response?.receipt ? { receipt: response.receipt } : {}),
        lastResult: this.resultFor(response, attempt),
      });
      // A trusted narrator/engine step may settle the gate just after the
      // mutation response (e.g. retry_narrative -> narrative_ready). Refresh
      // even when the response view was applied so the UI cannot stay one
      // server revision behind.
      this.scheduleProbe();
      return response;
    } catch (error) {
      if (belongs()) {
        const code = error?.code || error?.data?.code;
        const uncertain = ['RESULT_UNCONFIRMED', 'RUNTIME_REQUEST_BINDING'].includes(code)
          || error?.name === 'AbortError' || !Number.isInteger(error?.status) || error.status >= 500;
        this.publish({ pending: false, submission: uncertain ? attempt : null,
          ...(!uncertain ? { preview: null, visual: null } : {}),
          actionError: uncertain ? null : timeoutText(error),
          retry: retryable ? { route, body } : null });
        if (uncertain) void this.checkSubmission();
      }
      return null;
    }
  }

  resultFor(response, attempt) {
    if (!response?.receipt) return null;
    return { request_id: attempt.request_id, command: attempt.command, summary: attempt.summary, costs: attempt.costs,
      visual: response.receipt.status === 'pending' ? copyVisual(attempt.visual) : null,
      receipt: response.receipt, view_revision: response.view?.revision ?? response.view_revision,
      budget: response.view?.observer_id === this.snapshot.observerId ? response.view.own_budget : null };
  }

  matchesAttemptView(view, attempt, minimum) {
    return Boolean(view && view.scope?.game_id === attempt.game_id && view.scope?.branch_id === attempt.branch_id
      && view.combat_id === attempt.combat_id && view.observer_id === this.snapshot.playerId
      && Number.isInteger(view.revision) && view.revision >= minimum);
  }

  stopRecovery() {
    clearTimeout(this.recoveryTimer);
    this.recoveryTimer = null;
    this.recoveryAbort?.abort();
    this.recoveryAbort = null;
  }

  scheduleRecovery() {
    clearTimeout(this.recoveryTimer);
    if (!this.started || !this.snapshot.submission || !readable(this.client.getSnapshot())) return;
    this.recoveryTimer = setTimeout(() => { this.recoveryTimer = null; void this.checkSubmission(); }, 2000);
    this.recoveryTimer.unref?.();
  }

  async checkSubmission() {
    const attempt = this.snapshot.submission;
    if (!attempt || this.snapshot.pending || this.snapshot.checkingSubmission || !readable(this.client.getSnapshot())) return null;
    const operation = this.operation;
    const belongs = () => this.started && operation === this.operation && this.scope === attempt.scope
      && this.scope === contextKey(this.client, this.client.getSnapshot())
      && this.snapshot.submission?.request_id === attempt.request_id
      && this.snapshot.view?.combat_id === attempt.combat_id;
    this.recoveryAbort?.abort(); this.recoveryAbort = new AbortController();
    const signal = this.recoveryAbort.signal;
    this.publish({ checkingSubmission: true, requestStateError: null });
    try {
      const query = new URLSearchParams({ game_id: attempt.game_id, branch_id: attempt.branch_id, request_id: attempt.request_id });
      const response = await this.client.request(`${REQUEST_STATUS_ROUTE}?${query}`, undefined, { signal });
      if (!belongs()) return null;
      if (response?.game_id !== attempt.game_id || response?.branch_id !== attempt.branch_id
        || response?.request_id !== attempt.request_id || !['pending', 'committed', 'not_found', 'failed'].includes(response?.status)) {
        throw new Error('操作结果与当前请求不对应，请再次查询。');
      }
      this.publish({ submission: { ...attempt, status: response.status, checked: true } });
      if (response.status === 'failed') {
        this.publish({ submission: null, retry: null, preview: null, visual: null, actionError: runtimeErrorText(response.error || { message: '这次操作未完成。' }) });
        return response;
      }
      if (response.status !== 'committed') return response;
      if (!Number.isInteger(response.view_revision)) throw new Error('操作结果缺少可核对的状态版本，请再次查询。');
      const minimum = Math.max(response.view_revision, Number.isInteger(attempt.minimum_revision) ? attempt.minimum_revision : 0);
      this.publish({ submission: { ...attempt, status: 'committed', checked: true, waitingForView: true, minimum_revision: minimum } });
      const fresh = await this.client.request(VIEW_ROUTE, undefined, { signal });
      if (!belongs()) return null;
      const view = fresh?.view;
      if (!this.matchesAttemptView(view, attempt, minimum)) {
        throw new Error('操作已写入，正在等待对应的当前画面。');
      }
      if (!this.applyView(view, this.snapshot.playerId, { fromProbe: true, requestScope: fresh.request_scope })) return null;
      this.publish({ submission: null, retry: null, actionError: null, preview: null, visual: null,
        ...(response.receipt ? { receipt: response.receipt } : {}),
        lastResult: this.resultFor({ ...response, view }, attempt) });
      return response;
    } catch (error) {
      if (belongs() && error.name !== 'AbortError') this.publish({ requestStateError: runtimeErrorText(error) });
      return null;
    } finally {
      if (belongs()) { this.publish({ checkingSubmission: false }); this.scheduleRecovery(); }
      else if (!this.snapshot.submission && operation === this.operation) this.publish({ checkingSubmission: false });
    }
  }

  confirmPreview() {
    const preview = this.snapshot.preview;
    if (!preview?.data?.legal || preview.canConfirm === false || this.snapshot.previewPending) return null;
    return this.mutate(COMMIT_ROUTE, {
      request_id: requestId('commit'), command: preview.command,
      ...(Number.isInteger(preview.data.based_on_revision) ? { expected_revision: preview.data.based_on_revision } : {}),
    }, { clearPreview: true });
  }

  endTurn() {
    if (!this.canAct()) return null;
    return this.mutate(END_TURN_ROUTE, {
      request_id: requestId('end-turn'), actor_id: this.snapshot.playerId,
    });
  }

  async respond(window, decision, option = null) {
    if (!window?.window_id || !this.snapshot.view) return null;
    const responder = this.snapshot.view.observer_id || this.snapshot.playerId;
    const responseId = decision === 'accept' ? option?.response_id : window.decline_response_id;
    if (!responseId) return null;
    const response = await this.mutate(RESPONSE_ROUTE, {
      request_id: responseId,
      response: {
        window_id: window.window_id,
        responder_id: responder,
        decision,
        option_id: decision === 'accept' ? option?.option_id ?? null : null,
      },
    }, { retryable: true });
    if (response) this.publish({ advanceNote: {
      stopped_reason: response.view?.phase,
      reactions: response.autonomous_reactions || [],
      ended: response.combat_ended || null,
    } });
    return response;
  }

  control(operation, gate) {
    const view = this.snapshot.view;
    if (!view || !gate) return null;
    return this.mutate(CONTROL_ROUTE, {
      request_id: requestId('control'),
      operation,
      data: {
        combat_id: view.combat_id,
        round: view.round,
        event_range: gate.settled_event_range,
      },
    });
  }

  chooseLogOnly(gate) { return this.control('choose_log_only', gate); }
  retryNarrative(gate) { return this.control('retry_narrative', gate); }
  ackRound(gate) { return this.control('ack_round', gate); }

  retryLast() {
    const retry = this.snapshot.retry;
    if (!retry) return null;
    return this.mutate(retry.route, retry.body, { clearPreview: retry.route === COMMIT_ROUTE });
  }

  reprobe() {
    this.publish({ status: this.snapshot.view ? this.snapshot.status : 'probing', error: null });
    this.scheduleProbe();
  }
}
