const same = (a, b) => a?.game_id === b?.game_id && a?.branch_id === b?.branch_id;
const checked = value => {
  if (!value || value.ok === false) throw Object.assign(new Error(value?.detail || '暂未收到本次开战结果。'), {
    code: value?.error?.code || value?.error, not_started: value?.not_started });
  return value;
};
const ready = state => Boolean(state?.game?.game_id && state.game.branch_id && state.endpoint?.status === 'ready'
  && state.connected && !state.loading && !state.readOnly && !state.recovery && !state.openFailure);
const keyOf = state => JSON.stringify([state.game?.game_id, state.game?.branch_id, state.endpoint?.port, state.endpoint?.token]);

export class RuntimeBeginController {
  constructor(client, host, options = {}) {
    this.client = client; this.api = host?.runtime; this.listeners = new Set(); this.generation = 0;
    this.makeId = options.makeId || (() => 'combat-begin-' + crypto.randomUUID());
    this.storage = options.storage === undefined ? globalThis.localStorage : options.storage;
    this.snapshot = { options: null, selected: null, clockDeclarationId: null, loading: false, pending: false, attempt: null, error: null, result: null, completed: null };
  }
  subscribe = fn => { this.listeners.add(fn); return () => this.listeners.delete(fn); };
  getSnapshot = () => this.snapshot;
  publish(value) { this.snapshot = { ...this.snapshot, ...value }; for (const fn of this.listeners) fn(); }
  start() { if (!this.unsubscribe) this.unsubscribe = this.client.subscribe(() => this.sync()); this.sync(); return () => this.dispose(); }
  dispose() { this.unsubscribe?.(); this.unsubscribe = null; this.generation++; }
  pointer(value) {
    try {
      const key = 'combat-begin/1:' + JSON.stringify([this.client.getSnapshot().game?.game_id, this.client.getSnapshot().game?.branch_id]);
      if (!arguments.length) return JSON.parse(this.storage?.getItem(key) || 'null');
      if (value) this.storage?.setItem(key, JSON.stringify(value)); else this.storage?.removeItem(key);
    } catch { /* The server request binding remains authoritative. */ }
  }
  sync() {
    const state = this.client.getSnapshot(), key = JSON.stringify([keyOf(state), this.client.epoch]);
    if (key === this.key) return;
    this.key = key; this.generation++;
    this.publish({ options: null, selected: null, clockDeclarationId: null, loading: false, pending: false, attempt: null, error: null, result: null, completed: null });
    if (ready(state)) {
      const old = this.pointer();
      if (old?.request_id && same(old.scope, state.game)) this.publish({ attempt: old });
    }
  }
  async refresh() {
    this.sync(); const state = this.client.getSnapshot();
    if (!this.api || !ready(state) || this.snapshot.loading || this.snapshot.pending) return;
    const generation = this.generation;
    this.publish({ loading: true, error: null, result: null, completed: null });
    try {
      const result = checked(await this.api.options({ scope: { game_id: state.game.game_id, branch_id: state.game.branch_id } }));
      if (generation !== this.generation || !same(result.scope, this.client.getSnapshot().game)) return;
      this.publish({ options: result, selected: null, clockDeclarationId: null, loading: false });
    } catch (error) {
      if (generation === this.generation) this.publish({ loading: false, error: error.message });
    }
  }
  select(choice) {
    if (this.snapshot.pending || this.snapshot.attempt) return;
    const offered = this.snapshot.options?.choices?.find(row => row.encounter_id === choice?.encounter_id
      && row.source_sha256 === choice?.source_sha256 && JSON.stringify(row.selection) === JSON.stringify(choice.selection));
    this.publish({ selected: offered ? structuredClone(offered) : null, clockDeclarationId: null, error: null });
  }
  selectClock(id) {
    if (this.snapshot.pending || this.snapshot.attempt) return;
    const offered = this.snapshot.selected?.clock?.declarations?.some(row => row.id === id);
    this.publish({ clockDeclarationId: offered ? id : null, error: null });
  }
  async begin(encounterProposal = null) {
    this.sync(); const { selected, options, attempt, pending } = this.snapshot;
    if (!selected || !options || attempt || pending || !ready(this.client.getSnapshot())) return;
    const actual = options.encounter_proposal;
    if (encounterProposal) {
      if (!actual || actual.proposal_id !== encounterProposal.proposal_id || actual.event_id !== encounterProposal.event_id) {
        this.publish({ error: '原遭遇提议已变化，请返回手札重新查看。' }); return;
      }
      if (actual.status !== 'supported' || !actual.encounter_ids?.includes(selected.encounter_id)) {
        this.publish({ error: actual.reason || '这项遭遇尚无已接入的新规则来源，可先保留或先不开战。' }); return;
      }
    } else if (actual) {
      this.publish({ error: '请从原遭遇确认打开本次模式选择。' }); return;
    }
    if (selected.clock?.required && !this.snapshot.clockDeclarationId) {
      this.publish({ error: '请先明确采用一个开局时间。' }); return;
    }
    const ticket = { request_id: this.makeId(), scope: structuredClone(options.scope),
      selection: structuredClone(selected.selection), encounter_id: selected.encounter_id, source_sha256: selected.source_sha256,
      ...(encounterProposal ? { encounter_proposal: { proposal_id: actual.proposal_id, event_id: actual.event_id } } : {}),
      ...(selected.clock?.required ? { clock_declaration_id: this.snapshot.clockDeclarationId } : {}) };
    const generation = this.generation;
    // Claim the fixed intent before the first await. Changing the form cannot
    // alter a lost request or turn a lookup into another roll.
    this.pointer(ticket); this.publish({ pending: true, attempt: ticket, error: null, result: null, completed: null });
    try {
      const result = checked(await this.api.begin(structuredClone(ticket)));
      if (generation !== this.generation || !same(ticket.scope, this.client.getSnapshot().game)) return;
      if (!result.view || !same(result.view.scope, ticket.scope) || result.view.combat_id !== result.combat_id || result.view.spatial_profile !== ticket.selection.spatial_profile
        || result.content_pin !== ticket.selection.content_pin) throw new Error('开战回执还需核对，请查询原结果。');
      this.pointer(null); this.publish({ pending: false, attempt: null, selected: null, result, completed: ticket, error: null });
    } catch (error) {
      if (generation === this.generation) {
        if (error.not_started === true) {
          const reasons = {
            RUNTIME_ENCOUNTER_SELECTION_REQUIRED: '请重新查看当前遭遇并选择模式，本次尚未开战。',
            RUNTIME_PROPOSAL_UNSUPPORTED: '这项遭遇尚无已接入的新规则来源，可先保留或先不开战。',
            ENCOUNTER_PROPOSAL_CHANGED: '原遭遇提议已变化，本次没有开战。请返回手札重新查看。',
            ENCOUNTER_PROPOSAL_SOURCE_MISMATCH: '所选模式与原遭遇来源不符，本次没有开战。请重新查看。',
          };
          this.pointer(null); this.publish({ pending: false, attempt: null, selected: null, clockDeclarationId: null,
            error: reasons[error.code] || '这次开战尚未开始，请重新查看当前状态后再确认。' });
        } else this.publish({ pending: false, error: '本次开战结果尚待确认，请先查询原操作。' });
      }
    }
  }
  async check() {
    this.sync(); const attempt = this.snapshot.attempt;
    if (!attempt || this.snapshot.pending || !ready(this.client.getSnapshot())) return;
    const generation = this.generation; this.publish({ pending: true, error: null });
    try {
      const query = new URLSearchParams({ game_id: attempt.scope.game_id, branch_id: attempt.scope.branch_id, request_id: attempt.request_id });
      const result = checked(await this.client.request('/combat/runtime/request-status?' + query));
      if (generation !== this.generation || result.request_id !== attempt.request_id || !same(result, attempt.scope)) return;
      if (result.status === 'committed') {
        if (result.archived) {
          this.pointer(null); this.publish({ pending: false, attempt: null, selected: null, result, completed: attempt, error: null });
          return;
        }
        const fresh = checked(await this.client.request('/combat/runtime/view'));
        if (generation !== this.generation) return;
        if (!same(fresh.view?.scope, attempt.scope) || result.combat_id && fresh.combat_id !== result.combat_id
          || fresh.content_pin !== attempt.selection.content_pin
          || fresh.view?.spatial_profile !== attempt.selection.spatial_profile) throw new Error('已保存的战斗身份与原操作仍待核对。');
        this.pointer(null); this.publish({ pending: false, attempt: null, selected: null, result: fresh, completed: attempt, error: null });
      } else if (result.status === 'failed') {
        this.pointer(null); this.publish({ pending: false, attempt: null, selected: null, result: null, completed: null, error: result.error?.message || '这次开战未执行；请重新查看场景。' });
      } else this.publish({ pending: false, error: '原操作结果仍待确认；查询不会再次开战。' });
    } catch (error) { if (generation === this.generation) this.publish({ pending: false, error: error.message }); }
  }
}
