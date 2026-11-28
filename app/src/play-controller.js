const same = (a, b) => a?.game_id === b?.game_id && a?.branch_id === b?.branch_id;
const ready = state => Boolean(state?.game?.game_id && state.game.branch_id && state.endpoint?.status === 'ready'
  && state.connected && !state.loading && !state.readOnly && !state.recovery && !state.openFailure);
const checked = value => {
  if (!value || value.ok === false) throw Object.assign(new Error(value?.detail || value?.error?.detail || '这次操作暂未完成。'),
    { code: value?.error?.code || value?.error, status: value?.status });
  return value;
};
const keyOf = (client, state) => JSON.stringify([state.game?.game_id, state.game?.branch_id, client.epoch, state.endpoint?.port, state.endpoint?.token]);

export class PlayController {
  constructor(client, host, options = {}) {
    this.client = client; this.api = host?.play; this.listeners = new Set(); this.generation = 0; this.sequence = 0;
    this.makeId = options.makeId || (() => 'play-' + crypto.randomUUID());
    this.namespace = options.namespace || 'stormwreck-play/1';
    this.storage = options.storage === undefined ? globalThis.localStorage : options.storage;
    this.snapshot = { view: null, scope: null, revision: null, loading: false, pending: false,
      preview: null, attempt: null, checking: false, error: null, result: null, peerBlocked: false };
  }
  subscribe = fn => { this.listeners.add(fn); return () => this.listeners.delete(fn); };
  getSnapshot = () => this.snapshot;
  publish(values) {
    this.snapshot = { ...this.snapshot, ...values }; for (const fn of this.listeners) fn();
    const blocked = Boolean(this.snapshot.pending || this.snapshot.attempt);
    if (this.peer && this.peer.snapshot.peerBlocked !== blocked) this.peer.publish({ peerBlocked: blocked });
  }
  pointer(value) {
    const game = this.client.getSnapshot().game;
    const key = this.namespace + ':' + JSON.stringify([game?.game_id, game?.branch_id]);
    try {
      if (!arguments.length) return JSON.parse(this.storage?.getItem(key) || 'null');
      if (value) this.storage?.setItem(key, JSON.stringify(value)); else this.storage?.removeItem(key);
    } catch { /* This pointer is only a lookup aid; server events own the result. */ }
  }
  start() { if (!this.unsubscribe) this.unsubscribe = this.client.subscribe(() => this.sync()); this.sync(); return () => this.dispose(); }
  dispose() { this.unsubscribe?.(); this.unsubscribe = null; this.generation++; this.sequence++; }
  sync() {
    const state = this.client.getSnapshot(), key = keyOf(this.client, state);
    if (key === this.key) return;
    this.key = key; this.generation++; this.sequence++;
    this.publish({ view: null, scope: null, revision: null, loading: false, pending: false,
      preview: null, attempt: null, checking: false, error: null, result: null });
    if (ready(state)) {
      const old = this.pointer();
      if (old?.intent?.request_id && same(old.scope, state.game)) this.publish({ attempt: old });
    }
  }
  async refresh() {
    this.sync(); const state = this.client.getSnapshot();
    if (!this.api || !ready(state) || this.snapshot.pending || this.snapshot.loading) return;
    const generation = this.generation, sequence = ++this.sequence;
    this.publish({ loading: true, error: null });
    try {
      const response = checked(await this.api.view({ scope: { game_id: state.game.game_id, branch_id: state.game.branch_id } }));
      if (generation !== this.generation || sequence !== this.sequence || !same(response.scope, this.client.getSnapshot().game)) return;
      this.publish({ view: response.view, scope: response.scope, revision: response.revision, loading: false, preview: null });
    } catch (error) { if (generation === this.generation && sequence === this.sequence) this.publish({ loading: false, error: error.message }); }
  }
  async preview(action) {
    this.sync(); const current = this.snapshot;
    if (!current.scope || current.pending || current.attempt || current.peerBlocked || current.worldBlocked || !ready(this.client.getSnapshot())) return;
    const offered = current.view?.actions?.find(row => JSON.stringify([row.action_id, row.target_id, row.parameters || {}])
      === JSON.stringify([action?.action_id, action?.target_id, action?.parameters || {}]));
    if (!offered) return;
    const ticket = { scope: structuredClone(current.scope), expected_revision: current.revision,
      intent: { request_id: this.makeId(), action_id: offered.action_id, target_id: offered.target_id, parameters: structuredClone(offered.parameters || {}) } };
    const generation = this.generation, sequence = ++this.sequence;
    this.publish({ pending: true, preview: null, error: null });
    try {
      const response = checked(await this.api.preview(structuredClone(ticket)));
      if (generation !== this.generation || sequence !== this.sequence || !same(response.scope, this.client.getSnapshot().game)) return;
      this.publish({ pending: false, preview: { ticket, response: response.preview, label: offered.display_label || offered.target_name || '' } });
    } catch (error) { if (generation === this.generation && sequence === this.sequence) this.publish({ pending: false, error: error.message }); }
  }
  cancelPreview() { if (!this.snapshot.attempt && !this.snapshot.pending) this.publish({ preview: null }); }
  async confirm() {
    this.sync(); const preview = this.snapshot.preview;
    if (!preview?.response?.executable || this.snapshot.pending || this.snapshot.attempt || this.snapshot.peerBlocked || this.snapshot.worldBlocked || !ready(this.client.getSnapshot())) return;
    const ticket = structuredClone(preview.ticket), generation = this.generation;
    this.pointer(ticket); this.publish({ pending: true, attempt: ticket, error: null });
    try {
      const response = checked(await this.api.act(structuredClone(ticket)));
      if (generation !== this.generation || response.request_id !== ticket.intent.request_id || !same(response.scope, ticket.scope)) return;
      if (response.status !== 'committed' || response.committed !== true) {
        this.publish({ pending: false, error: '本次结果还需本地确认，请查询原操作。' }); return;
      }
      this.pointer(null); this.publish({ pending: false, attempt: null, preview: null, result: response.result,
        ...(response.view ? { view: response.view, revision: response.revision, scope: response.scope } : {}) });
      if (!response.view) void this.refresh();
      if (this.peer) void this.peer.refresh();
      if (this.world) void this.world.refresh();
    } catch (error) {
      if (generation === this.generation) {
        const uncertain = new Set(['PLAY_RESULT_UNCONFIRMED', 'RESULT_UNCONFIRMED', 'SAVE_PENDING', 'NEEDS_RECOVERY']);
        if (Number.isInteger(error.status) && error.status >= 400 && error.status < 500 && !uncertain.has(error.code)) {
          this.pointer(null); this.publish({ pending: false, attempt: null, preview: null, error: error.message });
          void this.refresh();
        } else this.publish({ pending: false, error: '本次操作的结果尚待确认，请查询原操作；这里不会自动再发一次。' });
      }
    }
  }
  async check() {
    this.sync(); const ticket = this.snapshot.attempt;
    if (!ticket || this.snapshot.pending || this.snapshot.checking || !ready(this.client.getSnapshot())) return;
    const generation = this.generation;
    this.publish({ checking: true, error: null });
    try {
      const response = checked(await this.api.requestStatus({ request_id: ticket.intent.request_id,
        scope: { game_id: ticket.scope.game_id, branch_id: ticket.scope.branch_id } }));
      if (generation !== this.generation || response.request_id !== ticket.intent.request_id || !same(response.scope, ticket.scope)) return;
      if (response.status === 'committed' && response.committed === true) {
        this.pointer(null); this.publish({ attempt: null, preview: null, result: response.result, checking: false });
        void this.refresh();
        if (this.peer) void this.peer.refresh();
      } else this.publish({ checking: false, error: response.status === 'local_pending'
        ? '本次操作仍待补齐本地保存；请重新打开当前手札恢复文件，再查询原结果。'
        : '原操作尚未查到确定结果；查询不会再次执行。' });
    } catch (error) { if (generation === this.generation) this.publish({ checking: false, error: error.message }); }
  }
}
