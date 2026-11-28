import { worldActionDisplay, worldCommandKey, worldCostLabel, worldSelectionKey } from './world-ability-model.js';
import { actorWorld, companionOptions, worldActors } from './party-world.js';

const same = (a, b) => a?.game_id === b?.game_id && a?.branch_id === b?.branch_id;
const ready = s => Boolean(s?.game?.game_id && s.game.branch_id && s.connected && !s.loading && !s.readOnly
  && !s.recovery && !s.openFailure && s.endpoint?.status === 'ready');
const clone = value => structuredClone(value);
const checked = value => {
  if (!value || value.ok !== true) throw Object.assign(new Error(value?.detail || '本次结果尚未完整返回。'),
    { code: value?.error?.code || value?.error, status: value?.status, not_started: value?.not_started });
  return value;
};

export class WorldController {
  constructor(client, host, options = {}) {
    this.client = client; this.api = host?.world; this.listeners = new Set(); this.generation = 0; this.refreshQueued = false;
    this.previewGeneration = 0; this.requestDisplays = new Map();
    this.makeId = options.makeId || (() => 'world-' + crypto.randomUUID());
    this.storage = options.storage === undefined ? globalThis.localStorage : options.storage;
    this.snapshot = { view: null, rawView: null, controlledActorId: null, scope: null, revision: null, preview: null, material: null, choice: null,
      result: null, receipts: [], selection: null, previewPending: false,
      actionPending: null, openings: [], tickets: [], pending: false, loading: false, checking: null, error: null, peerBlocked: false };
  }
  subscribe = fn => { this.listeners.add(fn); return () => this.listeners.delete(fn); };
  getSnapshot = () => this.snapshot;
  publish(patch) {
    this.snapshot = { ...this.snapshot, ...patch }; for (const fn of this.listeners) fn();
    const blocked = this.snapshot.pending || Boolean(this.snapshot.actionPending)
      || this.snapshot.openings.some(row => row.status === 'waiting_turn')
      || this.snapshot.tickets.some(row => row.kind !== 'companion_request');
    for (const peer of this.peers || []) if (peer.getSnapshot().worldBlocked !== blocked) peer.publish({ worldBlocked: blocked });
  }
  bindPeers(peers) {
    this.peerCleanup?.(); this.peers = peers;
    // Normal success clears the peer's attempt in the same publish, so peers hand
    // that completion back here; the attempt watcher below only covers lookups.
    for (const peer of peers) peer.world = this;
    const observed = new Set();
    const sync = () => {
      const blocked = peers.some(peer => peer.getSnapshot().pending || peer.getSnapshot().attempt);
      if (blocked !== this.snapshot.peerBlocked) this.publish({ peerBlocked: blocked });
      for (const peer of peers) {
        const state = peer.getSnapshot(), requestId = state.attempt?.intent?.request_id;
        const key = requestId && JSON.stringify([state.attempt.scope?.game_id, state.attempt.scope?.branch_id, requestId]);
        if (key && !state.pending && !observed.has(key)) {
          observed.add(key);
          queueMicrotask(() => { void this.refresh(); });
        }
      }
    };
    const subscriptions = peers.map(peer => peer.subscribe(sync)); sync();
    this.peerCleanup = () => subscriptions.forEach(fn => fn());
    return this.peerCleanup;
  }
  pointer(value) {
    const game = this.client.getSnapshot().game;
    const key = 'world-actions/1:' + JSON.stringify([game?.game_id, game?.branch_id]);
    try {
      if (!arguments.length) return JSON.parse(this.storage?.getItem(key) || '[]');
      if (value.length) this.storage?.setItem(key, JSON.stringify(value)); else this.storage?.removeItem(key);
    } catch { /* Only a lookup aid; the Host owns every original result. */ }
  }
  tickets(values) { this.pointer(values); this.publish({ tickets: values }); }
  start() { if (!this.unsubscribe) this.unsubscribe = this.client.subscribe(() => this.sync()); this.sync(); return () => this.dispose(); }
  dispose() { this.unsubscribe?.(); this.peerCleanup?.(); this.unsubscribe = null; this.generation++; this.previewGeneration++; this.refreshQueued = false; }
  sync() {
    const s = this.client.getSnapshot(), key = JSON.stringify([s.game?.game_id, s.game?.branch_id, this.client.epoch, s.endpoint?.port, s.endpoint?.token]);
    if (key === this.key) {
      if (this.cursor !== s.cursor) { this.cursor = s.cursor; this.previewGeneration++; this.publish({ preview: null, previewPending: false }); }
      return;
    }
    this.key = key; this.cursor = s.cursor; this.generation++; this.previewGeneration++; this.refreshQueued = false;
    this.requestDisplays.clear();
    const old = this.pointer();
    this.latestChoice = null; this.latestMaterial = null;
    this.publish({ view: null, rawView: null, controlledActorId: null, scope: null, revision: null, preview: null, previewPending: false, selection: null,
      material: null, choice: null, result: null, receipts: [],
      actionPending: null, openings: [], pending: false, loading: false, checking: null, error: null,
      tickets: ready(s) && Array.isArray(old) ? old.filter(row => row?.request_id && same(row.scope, s.game)) : [] });
  }
  writable(kind = 'command') {
    const continuation = ['pending_response', 'companion_material', 'companion_request', 'companion_continue', 'opening_continue'].includes(kind);
    const entryRequestId = this.pendingRequestId();
    const samePending = continuation && entryRequestId && (this.peers || []).every(peer => {
      const state = peer.getSnapshot(), attempt = state.attempt;
      return !state.pending && (!attempt || same(attempt.scope, this.snapshot.scope) && attempt.intent?.request_id === entryRequestId);
    });
    const session = this.client.getSnapshot();
    return (kind !== 'command' || this.snapshot.view?.actor?.can_control === true)
      && ready(session) && !session.call && !session.submitting && !session.sidebarImporting && !session.encounterConfirmation
      && this.snapshot.scope && !this.snapshot.pending && !this.snapshot.loading && !this.snapshot.checking && (!this.snapshot.peerBlocked || samePending)
      && (continuation || !this.snapshot.actionPending && !this.snapshot.openings.some(row => row.status === 'waiting_turn'))
      && !this.snapshot.tickets.some(row => row.kind !== 'companion_request');
  }
  pendingRequestId() {
    return this.snapshot.actionPending?.entry_request_id || this.snapshot.actionPending?.owner_request_id || null;
  }
  actorPointer(value) {
    const game = this.client.getSnapshot().game;
    const key = 'tidemark/ui-preferences/controlled-actor/1:' + JSON.stringify([game?.game_id, game?.branch_id]);
    try {
      if (!arguments.length) return this.storage?.getItem(key) || null;
      this.storage?.setItem(key, value);
    } catch { /* Only a local UI preference, never mechanical state. */ }
  }
  controlActor(actorId) {
    const actor = worldActors(this.snapshot.rawView).find(row => row.actor_id === actorId);
    if (actor?.can_control !== true || actor.can_view !== true || actorId === this.snapshot.controlledActorId || this.snapshot.pending) return;
    this.previewGeneration++; this.actorPointer(actorId);
    this.publish({ controlledActorId: actorId, view: actorWorld(this.snapshot.rawView, actorId),
      selection: null, preview: null, previewPending: false });
  }
  requestActor(kind, fields) {
    if (fields.actor_id) return fields.actor_id;
    if (kind === 'command') return this.snapshot.controlledActorId;
    if (kind === 'opening_continue') return this.snapshot.openings.find(row => row.request_id === fields.opening_request_id)?.actor_id;
    if (kind === 'pending_response' || this.snapshot.actionPending?.pending_window)
      return this.snapshot.actionPending?.pending_window?.responder_id;
    if (kind === 'companion_request') return this.snapshot.material?.actor_id || null;
    if (kind === 'companion_continue') return this.snapshot.choice?.actor_id || null;
    return this.snapshot.material?.actor_id || this.snapshot.choice?.actor_id || null;
  }
  refreshPeers(completedRequestId = null) {
    for (const peer of this.peers || []) {
      const attempt = peer.getSnapshot().attempt;
      if (completedRequestId && same(attempt?.scope, this.snapshot.scope) && attempt?.intent?.request_id === completedRequestId)
        void peer.check();
      else void peer.refresh();
    }
  }
  async refresh() {
    this.sync(); if (!this.api || !ready(this.client.getSnapshot()) || this.snapshot.pending) return;
    // Coalesce completion notifications while the current world read is in flight.
    if (this.snapshot.loading) { this.refreshQueued = true; return; }
    const generation = this.generation, game = this.client.getSnapshot().game;
    this.refreshQueued = false;
    this.previewGeneration++;
    this.publish({ loading: true, error: null, preview: null, previewPending: false });
    try {
      const response = checked(await this.api.view({ scope: { game_id: game.game_id, branch_id: game.branch_id } }));
      if (generation !== this.generation || !same(response.scope, this.client.getSnapshot().game)) return;
      const companion = response.pending?.companion || response.companion;
      this.latestMaterial = companion?.material?.request_id || null;
      this.latestChoice = companion?.choice?.request_id || null;
      const actors = worldActors(response), preferred = this.snapshot.controlledActorId || this.actorPointer();
      const controlledActorId = actors.find(row => row.actor_id === preferred && row.can_control === true && row.can_view === true)?.actor_id
        || actors.find(row => row.actor_id === (response.controlled_actor_id || response.public?.observer_id) && row.can_control === true && row.can_view === true)?.actor_id
        || actors.find(row => row.can_control === true && row.can_view === true)?.actor_id || null;
      const view = actorWorld(response, controlledActorId || response.public?.observer_id);
      const selection = controlledActorId === this.snapshot.controlledActorId ? this.snapshot.selection : null;
      const currentOption = selection?.command && view.options?.find(row => worldCommandKey(row.command) === worldCommandKey(selection.command));
      this.publish({ view, rawView: response, controlledActorId, scope: response.scope, revision: response.revision, loading: false,
        selection: selection?.command ? { ...selection, optionId: currentOption?.option_id || '' } : selection,
        material: companion?.material || null, choice: companion?.choice || null,
        actionPending: response.pending || null, openings: response.openings || [], preview: null });
    } catch (error) { if (generation === this.generation) this.publish({ loading: false, error: error.publicDetail || error.message }); }
    finally {
      if (generation === this.generation && this.refreshQueued) {
        this.refreshQueued = false;
        if (this.snapshot.loading) this.publish({ loading: false });
        void this.refresh();
      }
    }
  }
  apply(response, ticket, { lookup = false } = {}) {
    if (response.request_id !== ticket.request_id || !same(response.scope, ticket.scope)
        || response.scope?.session_id !== (lookup ? this.snapshot.scope?.session_id : ticket.scope?.session_id)
        || ticket.kind === 'command' && ticket.actor_id && response.actor_id && ticket.actor_id !== response.actor_id) throw new Error('原请求的返回身份不匹配，请查询原结果。');
    const pendingEntry = this.snapshot.actionPending;
    const completedPeer = pendingEntry && pendingEntry.entry_kind !== 'world' && response.mechanical_committed === true
      && (response.owner_request_id === this.pendingRequestId() || response.request_id === this.pendingRequestId()) && response.result;
    if (response.status === 'committed' && response.committed === true && !response.opening && !completedPeer) {
      const expected = ticket.kind === 'companion_material' ? 'companion_material_saved'
        : ticket.kind === 'companion_request' ? 'companion_world_choice' : 'world_action_completed';
      if (response.result?.kind !== expected || expected === 'world_action_completed' && response.mechanical_committed !== true)
        throw new Error('返回尚未证明原操作已经完成，请查询原结果。');
    }
    const values = { pending: false, checking: null, scope: response.scope,
      ...(Number.isSafeInteger(response.revision) ? { revision: response.revision } : {}) };
    if (Object.hasOwn(response, 'pending')) values.actionPending = response.pending;
    if (response.opening) {
      values.openings = [...this.snapshot.openings.filter(row => row.request_id !== response.opening.request_id), clone(response.opening)];
      values.preview = null;
    }
    if (response.result?.kind === 'companion_material_saved' && (!this.latestMaterial || response.request_id === this.latestMaterial)) values.material = response;
    if (response.result?.kind === 'companion_world_choice' && (!this.latestChoice || response.request_id === this.latestChoice)) values.choice = response;
    values.lookup = response;
    if (response.mechanical_committed) {
      if (response.result?.kind === 'world_action_completed') {
        values.result = response.result;
        const id = response.event_id || response.owner_request_id || response.request_id;
        const ui = ticket.ui || this.requestDisplays.get(response.owner_request_id || ticket.request_id);
        if (!this.snapshot.receipts.some(row => row.id === id)) {
          const outcome = response.result.outcome || {};
          const command = ticket.command || { action: response.result.action, target_id: outcome.target_id, definition_id: outcome.definition_id,
            ...(response.result.action === 'rest' ? { kind: response.result.operation_key === 'rest.long' ? 'long' : 'short' } : {}) };
          values.receipts = [...this.snapshot.receipts, { id, requestId: response.request_id, actorId: ticket.actor_id, scope: clone(response.scope),
            result: clone(response.result), display: clone(ui?.display || worldActionDisplay(this.snapshot.view, command, outcome.name || outcome.spell)),
            quotedCosts: clone(ui?.quotedCosts || []) }];
        }
        if (ui?.actorId === this.snapshot.controlledActorId && ui?.selectionKey && ui.selectionKey === worldSelectionKey(this.snapshot.selection)) values.selection = null;
      }
      else if (completedPeer) values.result = null;
      this.previewGeneration++;
      values.actionPending = response.pending || null; values.preview = null; values.previewPending = false;
    }
    const savedStage = response.status === 'pending' && response.pending && ticket.kind !== 'companion_request'
      || Boolean(response.opening);
    if (response.status === 'committed' && response.committed === true || savedStage) {
      this.tickets(this.snapshot.tickets.filter(row => row.request_id !== ticket.request_id));
      values.error = null;
    } else values.error = response.status === 'local_pending'
      ? '原结果仍待补齐本地文件；请重新打开当前手札，再查询原结果。'
      : response.status === 'pending' ? '他正在考虑；查看原回应不会再调用模型。'
      : '本次结果未知；先查询原结果。另一次考虑需要你再次明确确认。';
    this.publish(values);
  }
  async submit(kind, fields) {
    this.sync(); if (!this.writable(kind) || kind === 'command' && this.snapshot.previewPending) return;
    if (kind === 'command' && (!this.snapshot.preview?.response?.legal || this.snapshot.preview.serial !== this.previewGeneration
        || worldCommandKey(fields.command) !== worldCommandKey(this.snapshot.preview.command))) return;
    const actorId = this.requestActor(kind, fields);
    const intent = { request_id: this.makeId(), scope: clone(this.snapshot.scope), expected_revision: this.snapshot.revision, kind,
      ...clone(fields), ...(actorId ? { actor_id: actorId } : {}) };
    const command = intent.command || (kind === 'companion_continue' ? this.snapshot.choice?.result?.command : null);
    const preview = command && this.snapshot.preview && worldCommandKey(command) === worldCommandKey(this.snapshot.preview.command) ? this.snapshot.preview : null;
    const ui = command ? { actorId, display: worldActionDisplay(this.snapshot.view, command, preview?.label || this.snapshot.choice?.result?.chosen_label),
      quotedCosts: preview?.response?.costs?.map(cost => worldCostLabel(cost, this.snapshot.view)) || [], selectionKey: preview?.selectionKey || null } : null;
    const ticket = { ...intent, ...(ui ? { ui } : {}) };
    if (ui) this.requestDisplays.set(ticket.request_id, ui);
    const generation = this.generation, pendingEntry = this.pendingRequestId();
    if (kind === 'companion_material') this.latestMaterial = ticket.request_id;
    if (kind === 'companion_request') this.latestChoice = ticket.request_id;
    this.previewGeneration++;
    this.tickets([...this.snapshot.tickets, ticket]); this.publish({ pending: true, error: null, preview: null, previewPending: false });
    try {
      // Display metadata stays local; the Host receives the original intent contract.
      const response = checked(await this.api.act(clone(intent)));
      if (generation !== this.generation) return;
      this.apply(response, ticket);
      if (response.mechanical_committed || response.pending || response.opening) void this.refresh();
      if (response.mechanical_committed || response.opening) this.refreshPeers(pendingEntry);
    } catch (error) {
      if (generation !== this.generation) return;
      if (error.not_started === true) this.tickets(this.snapshot.tickets.filter(row => row.request_id !== ticket.request_id));
      this.publish({ pending: false, error: error.not_started === true ? error.publicDetail || error.message
        : '本次结果尚待确认，请查询原结果；这里不会自动再发一次。' });
    }
  }
  saveMaterial(text, optionId, actorId = null) {
    const trimmed = text.trim(), original = this.snapshot.material;
    const pending = this.snapshot.actionPending;
    if (pending) {
      if (!trimmed || pending.can_respond || !pending.pending_window?.window_id) return;
      const old = original?.actor_id === pending.pending_window.responder_id
        && original?.result?.window_id === pending.pending_window.window_id ? original.result.source_request_id : null;
      return this.submit('companion_material', { text: trimmed, requested_option_id: null,
        window_id: pending.pending_window.window_id, ...(old ? { replaces_request_id: old } : {}) });
    }
    const optionActor = actorId || this.snapshot.material?.actor_id || this.snapshot.choice?.actor_id;
    if (!trimmed || !companionOptions(this.snapshot.rawView, optionActor).some(row => row.option_id === optionId)) return;
    const old = original?.actor_id === optionActor && original.result?.window_id == null ? original.result?.source_request_id : null;
    return this.submit('companion_material', { text: trimmed, requested_option_id: optionId,
      ...(optionActor ? { actor_id: optionActor } : {}), ...(old ? { replaces_request_id: old } : {}) });
  }
  consider({ confirmUnknown = false } = {}) {
    const source = this.snapshot.material?.result;
    if (!source?.source_effective) return;
    const uncertain = this.snapshot.tickets.some(row => row.kind === 'companion_request' && row.source_request_id === source.source_request_id)
      || this.snapshot.choice?.result?.source_request_id === source.source_request_id && this.snapshot.choice.model_outcome === 'outcome_unknown';
    if (uncertain && !confirmUnknown) { this.publish({ error: '原选择尚未确认；先查原回应。另一次考虑会新调用模型。' }); return; }
    return this.submit('companion_request', { source_request_id: source.source_request_id, ...(confirmUnknown ? { confirm_unknown: true } : {}) });
  }
  continueChoice() {
    const choice = this.snapshot.choice?.result;
    if (!choice?.can_continue || choice.phase !== 'ready') return;
    return this.submit('companion_continue', { choice_request_id: choice.choice_request_id });
  }
  respond(decision, optionId = null) {
    const pending = this.snapshot.actionPending, window = pending?.pending_window;
    if (!pending?.can_respond || !window || !['accept', 'decline'].includes(decision)) return;
    if (decision === 'accept' && !window.options?.some(row => row.option_id === optionId)
        || decision === 'decline' && (!window.can_decline || optionId !== null)) return;
    return this.submit('pending_response', { window_id: window.window_id, decision, option_id: optionId });
  }
  continueOpening(requestId) {
    const opening = this.snapshot.openings.find(row => row.request_id === requestId);
    if (opening?.status !== 'waiting_turn' || !opening.can_continue) return;
    return this.submit('opening_continue', { opening_request_id: requestId });
  }
  async choose(optionId, inputs = {}) {
    this.sync(); if (!this.writable()) return;
    const offered = this.snapshot.view?.options?.find(row => row.option_id === optionId); if (!offered) return;
    const command = clone(offered.command);
    if (offered.input_schema?.label) {
      if (Object.keys(inputs).some(key => key !== 'label')) return;
      const label = typeof inputs.label === 'string' ? inputs.label.trim() : '';
      if (!label || label.length > 80 || label.includes('\0')) {
        this.publish({ error: '请先填写本次假身份的名称。' }); return;
      }
      command.label = label;
    } else if (Object.keys(inputs).length) return;
    const generation = this.generation, serial = ++this.previewGeneration;
    const selectionKey = this.snapshot.selection?.optionId === optionId ? worldSelectionKey(this.snapshot.selection) : null;
    const fixed = { scope: clone(this.snapshot.scope), expected_revision: this.snapshot.revision, actor_id: this.snapshot.controlledActorId, command };
    this.publish({ previewPending: true, error: null, preview: null });
    try {
      const response = checked(await this.api.preview(clone(fixed)));
      if (generation !== this.generation || serial !== this.previewGeneration) return;
      if (!same(response.scope, this.client.getSnapshot().game) || response.scope?.session_id !== fixed.scope.session_id
          || response.revision !== fixed.expected_revision || selectionKey && selectionKey !== worldSelectionKey(this.snapshot.selection)) {
        this.publish({ previewPending: false, preview: null, error: '当前选择或手札已有变化，请重新查看后核对本次预览。' }); return;
      }
      this.publish({ previewPending: false, preview: { ...worldActionDisplay(this.snapshot.view, command, offered.label),
        command: fixed.command, actorId: fixed.actor_id, scope: fixed.scope, optionId, offeredKey: worldCommandKey(offered.command), selectionKey, serial,
        revision: fixed.expected_revision, response: response.preview } });
    } catch (error) { if (generation === this.generation && serial === this.previewGeneration) this.publish({ previewPending: false, error: error.publicDetail || error.message }); }
  }
  confirm() {
    const preview = this.snapshot.preview;
    if (!preview?.response?.legal || preview.actorId !== this.snapshot.controlledActorId || this.snapshot.previewPending || preview.revision !== this.snapshot.revision
        || preview.serial !== this.previewGeneration || !same(preview.scope, this.snapshot.scope)
        || preview.scope.session_id !== this.snapshot.scope?.session_id
        || preview.selectionKey && preview.selectionKey !== worldSelectionKey(this.snapshot.selection)
        || !this.snapshot.view?.options?.some(row => row.option_id === preview.optionId && worldCommandKey(row.command) === preview.offeredKey)) return;
    return this.submit('command', { command: clone(preview.command) });
  }
  setSelection(selection) {
    if (this.snapshot.pending || worldSelectionKey(selection) === worldSelectionKey(this.snapshot.selection)) return;
    this.previewGeneration++; this.publish({ selection: clone(selection), preview: null, previewPending: false, error: null });
  }
  cancelSelection() {
    if (this.snapshot.pending) return;
    this.previewGeneration++; this.publish({ selection: null, preview: null, previewPending: false });
  }
  cancelPreview() { if (!this.snapshot.pending) { this.previewGeneration++; this.publish({ preview: null, previewPending: false }); } }
  async check(requestId) {
    this.sync(); if (!ready(this.client.getSnapshot()) || this.snapshot.pending || this.snapshot.checking) return;
    if (!this.snapshot.scope) { await this.refresh(); if (!this.snapshot.scope) return; }
    const ticket = this.snapshot.tickets.find(row => row.request_id === requestId)
      || (this.snapshot.choice?.request_id === requestId ? { request_id: requestId, scope: this.snapshot.choice.scope, kind: 'companion_request' } : null)
      || (this.pendingRequestId() === requestId || this.snapshot.openings.some(row => row.request_id === requestId)
        ? { request_id: requestId, scope: this.snapshot.scope, kind: 'command' } : null);
    if (!ticket) return;
    const generation = this.generation, pendingEntry = this.pendingRequestId(); this.publish({ checking: requestId, error: null });
    try {
      const response = checked(await this.api.requestStatus({ request_id: requestId,
        scope: { game_id: ticket.scope.game_id, branch_id: ticket.scope.branch_id } }));
      if (generation !== this.generation) return;
      this.apply(response, ticket, { lookup: true });
      if (response.mechanical_committed || response.pending || response.opening) void this.refresh();
      if (response.mechanical_committed || response.opening) this.refreshPeers(pendingEntry);
    } catch (error) { if (generation === this.generation) this.publish({ checking: null, error: error.publicDetail || error.message }); }
  }
}
