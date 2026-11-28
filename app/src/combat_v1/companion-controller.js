// Actor choices share the narrator slot; GET never forms or retries a choice.
function checked(value) { if (value?.ok === false) throw Object.assign(new Error(value.detail || '这次沟通尚未确认。'), { code: value.error }); return value; }
function newId() { return 'companion-' + globalThis.crypto.randomUUID(); }
const EMPTY = { companion: null, busy: false, ticket: null, error: '', lookup: null, windowDraft: '', windowDraftWindow: null };
export class CompanionIntentController {
  constructor(client, host, runtime) {
    this.client = client; this.host = host; this.runtime = runtime; this.value = EMPTY; this.listeners = new Set();
    this.key = ''; this.sequence = 0; this.signature = ''; this.refreshFlight = null; this.refreshQueued = false;
  }
  getSnapshot = () => this.value;
  subscribe = callback => { this.listeners.add(callback); return () => this.listeners.delete(callback); };
  publish(patch) { this.value = { ...this.value, ...patch }; this.listeners.forEach(fn => fn()); }
  context() {
    const state = this.client.getSnapshot(), combat = this.runtime.getSnapshot();
    if (state.readOnly || state.loading || !state.connected || state.endpoint?.status !== 'ready'
        || combat.view?.contract_version !== 'common-combat/2' || !combat.requestScope) return null;
    return { scope: { ...combat.requestScope }, revision: combat.view.revision, cursor: state.cursor, call: state.call?.id || null };
  }
  start() { this.active = true; this.off = this.client.subscribe(() => this.sync()); this.offRuntime = this.runtime.subscribe(() => this.sync()); this.sync(); }
  dispose() { this.active = false; this.sequence++; this.signature = ''; this.refreshFlight = null; this.refreshQueued = false; this.off?.(); this.offRuntime?.(); }
  sync() {
    if (!this.active) return;
    const context = this.context();
    const endpoint = this.client.getSnapshot().endpoint;
    const key = context ? JSON.stringify([context.scope, this.client.epoch, endpoint?.port, endpoint?.token]) : '';
    if (key !== this.key) {
      this.key = key; this.sequence++; this.signature = ''; this.refreshFlight = null; this.refreshQueued = false;
      this.publish({ ...EMPTY });
    }
    if (!context) return;
    const signature = JSON.stringify(context);
    if (signature === this.signature) return;
    this.signature = signature; void this.refresh();
  }
  async refresh() {
    const context = this.context(); if (!context || !this.host.runtime?.intentStatus) return null;
    if (this.value.busy) { this.refreshQueued = true; return null; }
    if (this.refreshFlight?.key === this.key) {
      this.refreshQueued = true;
      return this.refreshFlight.promise;
    }
    const key = this.key, order = ++this.sequence;
    const flight = { key, promise: null };
    this.refreshFlight = flight; this.refreshQueued = false;
    flight.promise = Promise.resolve().then(async () => {
      try {
        if (!this.active || key !== this.key) return null;
        const value = checked(await this.host.runtime.intentStatus({ scope: context.scope }));
        if (this.active && key === this.key && order === this.sequence) this.publish({ companion: value.companion, error: '' });
        return value;
      } catch (error) { if (this.active && key === this.key && order === this.sequence) this.publish({ error: error.message }); return null; }
      finally {
        if (this.refreshFlight === flight) {
          this.refreshFlight = null;
          const follow = this.refreshQueued; this.refreshQueued = false;
          if (follow && this.active && key === this.key && this.context()) {
            if (this.value.busy) this.refreshQueued = true;
            else void this.refresh();
          }
        }
      }
    });
    return flight.promise;
  }
  async send(method, fields) {
    const context = this.context(); if (!context || this.value.busy || this.value.ticket) return null;
    this.runtime.interruptAdvance?.();
    const key = this.key, ticket = { request_id: newId(), method, body: { request_id: null, scope: context.scope, expected_revision: context.revision, ...fields } };
    this.sequence++;
    if (this.refreshFlight) this.refreshQueued = true;
    ticket.body.request_id = ticket.request_id;
    // Claim before await. Transport uncertainty only offers a read of this ID.
    this.publish({ busy: true, ticket, error: '', lookup: null });
    try {
      const result = checked(await this.host.runtime[method](ticket.body));
      if (key !== this.key) return null;
      this.publish({ companion: result.companion, ticket: null }); return result;
    } catch (error) { if (key === this.key) this.publish({ error: error.message || '结果尚未确认，请查询本次沟通。' }); return null; }
    finally {
      if (key === this.key) {
        this.publish({ busy: false });
        if (this.refreshQueued && !this.refreshFlight) { this.refreshQueued = false; void this.refresh(); }
      }
    }
  }
  form(confirmUnknown = false, responseWindow = null) { return this.send('intentForm', {
    ...(confirmUnknown ? { confirm_unknown: true } : {}), ...(responseWindow ? { response_window_id: responseWindow } : {}) }); }
  setWindowText(text) { this.publish({ windowDraft: text, windowDraftWindow: this.value.companion?.response_window_id || null }); }
  async saveWindowMaterial() {
    const window = this.value.companion?.response_window_id, draft = this.value.windowDraft;
    if (!window || !draft.trim() || !this.value.companion?.can_save_response_material) return null;
    if (this.value.windowDraftWindow !== window) { this.publish({ error: '原回应窗口已变化，这句话没有换绑；请核对后重新编辑。' }); return null; }
    const key = this.key;
    const result = await this.send('intentCommunicate', { text: draft.trim(), tactic: 'free_text', response_window_id: window });
    if (result && key === this.key && this.value.windowDraft === draft) this.publish({ windowDraft: '', windowDraftWindow: null });
    return result;
  }
  communicate(text, tactic = 'free_text', targetId = '', replyTo = null) {
    return this.send('intentCommunicate', { text: text.trim(), tactic, ...(targetId ? { target_id: targetId } : {}), ...(replyTo ? { reply_to: replyTo } : {}) });
  }
  withdrawRequest(sourceId) { return this.send('intentCommunicate', { text: '我撤回刚才这项请求。', tactic: 'free_text', withdraws_request_id: sourceId }); }
  async query() {
    const key = this.key, ticket = this.value.ticket;
    const rid = ticket?.request_id || this.value.companion?.response_request_id || this.value.companion?.request_id;
    if (!rid) return this.refresh();
    try {
      const result = await this.client.lookupRequest(rid);
      if (key !== this.key) return null;
      this.publish({ lookup: result, ...(ticket && ['committed', 'committed_pending'].includes(result?.status) ? { ticket: null } : {}) });
      await this.refresh(); return result;
    } catch (error) { if (key === this.key) this.publish({ error: error.message }); return null; }
  }
  clearUncertainForNew() { if (!this.value.busy) this.publish({ ticket: null }); }
  async recover() {
    const c = this.value.companion, rid = this.value.ticket?.request_id || c?.local_recovery_request_id || c?.response_request_id || c?.request_id;
    if (!rid || this.value.busy) return null;
    const key = this.key; this.sequence++; this.publish({ busy: true, error: '' });
    try {
      const result = await this.client.recoverModelRequest(rid);
      if (key === this.key) this.publish({ lookup: result, ticket: null });
      await this.refresh(); return result;
    } catch (error) { if (key === this.key) this.publish({ error: error.message }); return null; }
    finally {
      if (key === this.key) {
        this.publish({ busy: false });
        if (this.refreshQueued && !this.refreshFlight) { this.refreshQueued = false; void this.refresh(); }
      }
    }
  }
}
