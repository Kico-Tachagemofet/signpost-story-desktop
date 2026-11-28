const MESSAGES = {
  MEMORY_SCOPE_CHANGED: '手札或分支已切换，请重新读取记忆状态。',
  MEMORY_NO_MODEL: '请先在设置中配置记忆模型。空白旧页的清理不需要模型。',
  MEMORY_IN_PROGRESS: '记忆任务正在进行，请等它收好这一页。',
  MEMORY_PLAN_CHANGED: '这组记忆的状态已变化，已重新读取；请查看后再选择操作。',
  MEMORY_REQUEST_CONFLICT: '这次请求已有其他处理记录，正在查询原结果。',
  VALIDATION: '请求资料已失效，请重新读取这一页。',
  NO_GAME: '请先打开一份可以继续的手札。',
  GAME_NOT_OPEN: '请先打开一份可以继续的手札。',
  SCHEMA_AHEAD: '这份存档由较新版本写入，当前只能回看。',
  application_closing: '正在收好手札，请稍候。',
  MODEL_OUTCOME_UNKNOWN: '原模型结果未知，可能已计费。请先查询原请求。',
  MODEL_REQUEST_RECORDED: '这次请求已有记录，查询不会启动新调用。',
  MEMORY_MATERIAL_CHANGED: '原记忆材料已变化，请重新读取本页。',
  MEMORY_MATERIAL_UNAVAILABLE: '原记忆材料当前不可恢复，请打开原手札后查询。',
};
const sameScope = (a, b) => Boolean(a && b && ['game_id', 'branch_id', 'session_id'].every(key => a[key] === b[key]));
const validScope = value => Boolean(value && ['game_id', 'branch_id', 'session_id'].every(key => typeof value[key] === 'string' && value[key]));
const publicError = error => MESSAGES[error?.code || error?.error] || '暂时无法确认结果，请稍后查询。';
const REJECTED_BEFORE_CLAIM = new Set(['VALIDATION', 'MEMORY_SCOPE_CHANGED', 'MEMORY_NO_MODEL', 'MEMORY_IN_PROGRESS', 'MEMORY_PLAN_CHANGED', 'NO_GAME', 'GAME_NOT_OPEN', 'SCHEMA_AHEAD']);
const TERMINAL_STATUSES = new Set(['ok', 'empty', 'failed', 'dropped', 'cancelled']);
const NOOP_REASONS = new Set(['nothing_to_repair', 'closed_empty', 'needs_review', 'awaiting_replacement', 'no_text', 'cancelled']);
const terminalReport = result => Boolean(result && (TERMINAL_STATUSES.has(result.status)
  || (result.ok === true && result.started === false && NOOP_REASONS.has(result.reason))));
const matchesOperation = (result, ticket) => (!result.intent || result.intent === ticket.intent)
  && (ticket.intent !== 'clear_empty' || !result.target_page_ids || JSON.stringify([...new Set(result.target_page_ids)].sort()) === JSON.stringify(ticket.target_page_ids));
function checked(value) {
  const code = value?.error?.code || value?.error || 'CONNECTION_UNKNOWN';
  if (!value || (value.ok === false && !value.status)) throw Object.assign(new Error('memory request unresolved'), { code, rejected: REJECTED_BEFORE_CLAIM.has(code) });
  return value;
}

export function memoryAvailability(state, supported = true) {
  if (!supported) return '请从桌面应用入口打开记忆页。';
  if (!state.game) return '先打开一份手札，就能查看这一局的记忆。';
  if (state.readOnly) return '当前是只读回看。继续打开这一局后，再查看和修复记忆。';
  if (state.endpoint?.status !== 'ready' || !state.connected) return '引擎正在连接，记忆状态暂不可用。';
  if (state.loading || state.recovery || state.openFailure || state.sidebarImporting) return '正在核对这一局，完成后再查看记忆。';
  return null;
}

export function memoryActions(view) {
  const plans = view?.repair?.plans || [];
  const ready = plans.filter(plan => ['ready', 'abandoned'].includes(plan.readiness));
  const empty = plans.filter(plan => plan.readiness === 'closed_empty');
  const waiting = plans.filter(plan => plan.readiness === 'awaiting_replacement');
  const review = view?.repair?.needs_review || [];
  const operation = !validScope(view?.scope) ? null : ready.length ? Object.freeze({ intent: 'repair', scope: Object.freeze({ ...view.scope }) })
    : empty.length ? Object.freeze({ intent: 'clear_empty', scope: Object.freeze({ ...view.scope }), target_page_ids: Object.freeze([...new Set(empty[0].page_ids || [])].sort()) }) : null;
  return { ready, empty, waiting, review, actionable: ready.length + empty.length,
    operation,
    needsModel: ready.length > 0 && !view?.model?.adapter,
    readOnly: Boolean(view?.read_only), busy: Boolean(view?.busy || view?.task || view?.chaining || view?.queued?.length) };
}

export function memoryOutcomeUnknown(result) {
  return [result, result?.extract, result?.repair, result?.result].some(value => value?.error?.code === 'MODEL_OUTCOME_UNKNOWN'
    || value?.model_outcome === 'outcome_unknown' || value?.model_attempts?.some(row => row.model_outcome === 'outcome_unknown'));
}

export function memoryResult(result) {
  if (!result) return null;
  if (memoryOutcomeUnknown(result)) return { title: '原记忆调用结果未知', detail: '模型可能已执行或计费。原记录保留；可查询原请求，或明确另开新调用。' };
  const reason = result.extract?.reason || result.reason;
  if (reason === 'cleared_empty' || reason === 'already_cleared') return { title: '旧空白记忆已清理', detail: '这次清理没有调用模型，旧页原文仍保留。' };
  if (reason === 'nothing_to_repair') return { title: '当前没有需要修复的记忆', detail: '没有启动新的模型任务。' };
  if (reason === 'awaiting_replacement') return { title: '正在等待替换正文', detail: '新正文写下后才能修复，旧页没有被当作完成。' };
  if (reason === 'needs_review') return { title: '仍有内容需要核对', detail: '未确定的事实仍保留，没有调用模型强行清空。' };
  if (result.status === 'ok' && result.partial) return { title: '记忆页已补写，后续检查尚未完成', detail: '索引或核查尚未完成。请保留下方待处理状态；这一页已经补写，无需重复调用模型。' };
  if (result.status === 'ok') return { title: '这一组记忆已修复', detail: '下方列出当前仍待处理的内容；原有旧页仍保留。' };
  if (result.status === 'cancelled' || reason === 'cancelled') return { title: '这次修复已取消', detail: '请核对下方状态，再决定是否重试。' };
  if (result.status === 'dropped') return { title: '这次结果未写入', detail: '修复期间记录发生了变化。请核对当前状态后重试。' };
  if (result.status === 'failed' || result.ok === false) return { title: '这次修复未完成', detail: '旧页仍保留。确认设置后，可以明确重试这一组。' };
  return { title: '这次处理已结束', detail: '请以下方最新记忆状态为准。' };
}

// This store outlives the panel. Dismissing and reopening it only resumes reads;
// it never forgets an uncertain ticket and silently starts another paid task.
export class MemoryController {
  constructor(client, host = client.host, options = {}) {
    this.client = client; this.api = host?.memory;
    this.listeners = new Set(); this.visible = false; this.generation = 0; this.readSequence = 0;
    this.receiptSequence = 0; this.pollMs = options.pollMs ?? 1500;
    this.liveRefreshMs = options.liveRefreshMs ?? 40;
    this.makeId = options.makeId || (() => `memory-ui-${crypto.randomUUID()}`);
    this.snapshot = { view: null, loading: false, error: null, attempt: null, checking: false, unavailable: null,
      materialAttempt: null, indexAttempt: null, passAttempt: null, index: null, indexLoading: false, indexError: null };
    this.context = null; this.started = false;
  }
  subscribe = callback => { this.listeners.add(callback); return () => this.listeners.delete(callback); };
  getSnapshot = () => this.snapshot;
  patch(value) { this.snapshot = { ...this.snapshot, ...value }; for (const listener of this.listeners) listener(); }
  start() {
    if (this.started) return;
    this.started = true; this.unsubscribe = this.client.subscribe(() => { this.syncContext(); this.observeClient(); }); this.syncContext(); this.observeClient();
  }
  dispose() {
    this.started = false; this.unsubscribe?.(); clearTimeout(this.timer); clearTimeout(this.liveTimer); this.generation++; this.visible = false;
  }
  observeClient() {
    const state = this.client.getSnapshot();
    const observation = { key: this.context?.key, cursor: state.cursor, call: state.call?.id,
      terminal: state.lastCallStatus ? `${state.lastCallStatus.call_id}/${state.lastCallStatus.status}` : null };
    const prior = this.observation; this.observation = observation;
    if (prior?.key === observation.key && (prior.cursor !== observation.cursor || prior.terminal !== observation.terminal || (prior.call && !observation.call))) this.queueLiveRefresh();
  }
  queueLiveRefresh() {
    clearTimeout(this.liveTimer);
    if (!this.visible || this.context?.unavailable) return;
    const generation = this.generation;
    this.liveTimer = setTimeout(() => {
      if (this.visible && this.belongs(generation) && !this.context.unavailable) void this.refresh();
    }, this.liveRefreshMs);
  }
  syncContext() {
    const state = this.client.getSnapshot();
    const unavailable = memoryAvailability(state, Boolean(this.api));
    const key = JSON.stringify([this.client.epoch, state.game?.game_id, state.game?.branch_id,
      state.endpoint?.status, state.endpoint?.port, state.endpoint?.token]);
    if (this.context?.key === key) {
      // Loading/importing or a brief stream disconnect is not a new Session.
      // Freeze access, retaining the paid-request identity until scope is known.
      if (this.context.unavailable !== unavailable) {
        this.context = { ...this.context, unavailable };
        clearTimeout(this.timer); clearTimeout(this.liveTimer); this.patch({ unavailable });
        if (this.visible && !unavailable) { void this.refresh(); void this.checkResult(); }
      }
      return;
    }
    this.generation++; this.readSequence++; this.receiptSequence++; clearTimeout(this.timer); clearTimeout(this.liveTimer);
    this.context = { key, game_id: state.game?.game_id, branch_id: state.game?.branch_id, unavailable };
    this.patch({ view: null, loading: false, error: null, attempt: null, checking: false, unavailable,
      materialAttempt: null, indexAttempt: null, passAttempt: null, index: null, indexLoading: false, indexError: null });
    if (this.visible && !unavailable) void this.refresh();
  }
  setVisible(value) {
    this.start(); this.visible = value; clearTimeout(this.timer); clearTimeout(this.liveTimer);
    if (!value) return;
    this.syncContext();
    if (!this.context.unavailable) {
      void this.refresh();
      if (this.snapshot.attempt && this.snapshot.attempt.state !== 'complete') void this.checkResult();
    }
  }
  belongs(generation) { this.syncContext(); return this.generation === generation; }
  schedule() {
    clearTimeout(this.timer);
    const attempt = this.snapshot.attempt;
    if (!this.visible || this.context?.unavailable || !(memoryActions(this.snapshot.view).busy || (attempt && attempt.state !== 'complete'))) return;
    this.timer = setTimeout(async () => {
      await Promise.allSettled([this.refresh(), this.checkResult()]); this.schedule();
    }, this.pollMs);
  }
  async refresh() {
    this.syncContext(); if (this.context.unavailable) return;
    const generation = this.generation, sequence = ++this.readSequence;
    const target = { game_id: this.context.game_id, branch_id: this.context.branch_id };
    this.patch({ loading: true, error: null });
    try {
      const view = checked(await this.api.view(target));
      if (!this.belongs(generation) || sequence !== this.readSequence) return;
      if (!validScope(view.scope) || view.scope.game_id !== target.game_id || view.scope.branch_id !== target.branch_id) throw { code: 'MEMORY_SCOPE_CHANGED' };
      const oldScope = this.snapshot.view?.scope;
      if (oldScope && !sameScope(oldScope, view.scope)) {
        this.receiptSequence++;
        this.patch({ attempt: null, checking: false, materialAttempt: null, indexAttempt: null, passAttempt: null });
      }
      const index = sameScope(this.snapshot.index?.scope, view.scope) ? this.snapshot.index : null;
      this.patch({ view, loading: false, error: null, index, indexLoading: true, indexError: null });
      await this.refreshIndex({ ...view.scope }, generation, sequence);
    } catch (error) {
      if (this.belongs(generation) && sequence === this.readSequence) this.patch({ loading: false, error: publicError(error),
        index: null, indexLoading: false, indexError: '暂未读取当前手札的索引状态。' });
    } finally { if (this.belongs(generation)) this.schedule(); }
  }
  async refreshIndex(scope, generation, sequence) {
    const current = () => this.belongs(generation) && sequence === this.readSequence && sameScope(this.snapshot.view?.scope, scope);
    if (!current()) return;
    if (typeof this.client.request !== 'function') {
      this.patch({ index: null, indexLoading: false, indexError: '暂未读取索引状态，请从桌面应用入口重新打开记忆。' });
      return;
    }
    try {
      const endpoint = this.client.getSnapshot().endpoint;
      const index = checked(await this.client.request('/view/memory/index', undefined, { endpoint }));
      if (!current()) return;
      if (!validScope(index.scope) || !sameScope(index.scope, scope)) throw { code: 'MEMORY_SCOPE_CHANGED' };
      this.patch({ index, indexLoading: false, indexError: null });
    } catch (error) {
      if (current()) this.patch({ index: null, indexLoading: false,
        indexError: error?.code === 'MEMORY_SCOPE_CHANGED' ? '索引状态已变化，请点“刷新状态”重新读取。'
          : '索引状态暂时读取失败，请点“刷新状态”重读。记忆页仍保留。' });
    }
  }
  async repair(operation) {
    this.syncContext();
    const { view, attempt, loading } = this.snapshot;
    const action = memoryActions(view);
    if (this.context.unavailable || loading || !validScope(view?.scope) || action.busy || action.readOnly || (attempt && attempt.state !== 'complete')) return;
    const selected = operation === undefined ? action.operation : operation;
    if (!selected || !['repair', 'clear_empty'].includes(selected.intent)) return;
    if (!sameScope(selected.scope, view.scope)) {
      const current = this.generation; await this.refresh(); if (this.belongs(current)) this.patch({ error: MESSAGES.MEMORY_SCOPE_CHANGED }); return;
    }
    if (selected.intent === 'clear_empty' && !Array.isArray(selected.target_page_ids)) return;
    const target = selected.intent === 'clear_empty' ? [...new Set(selected.target_page_ids || [])].sort() : null;
    if (selected.intent === 'clear_empty') {
      if (!target.length || !action.empty.some(plan => JSON.stringify([...new Set(plan.page_ids || [])].sort()) === JSON.stringify(target))) {
        const current = this.generation; await this.refresh(); if (this.belongs(current)) this.patch({ error: MESSAGES.MEMORY_PLAN_CHANGED }); return;
      }
    } else if (!action.ready.length || action.needsModel) return;
    const generation = this.generation;
    const ticket = { request_id: this.makeId(), scope: { ...selected.scope }, intent: selected.intent,
      ...(target ? { target_page_ids: target } : {}), state: 'submitting', result: null, error: null };
    // Claim synchronously, before invoking IPC, so two clicks share one ticket.
    this.patch({ attempt: ticket, error: null });
    try {
      const result = checked(await this.api.repair({ request_id: ticket.request_id, scope: ticket.scope, intent: ticket.intent,
        ...(ticket.target_page_ids ? { target_page_ids: ticket.target_page_ids } : {}) }));
      if (!this.belongs(generation) || this.snapshot.attempt?.request_id !== ticket.request_id) return;
      if (result.request_id !== ticket.request_id || (result.scope && !sameScope(result.scope, ticket.scope))) throw { code: 'MEMORY_SCOPE_CHANGED' };
      if (!matchesOperation(result, ticket)) throw { code: 'MEMORY_REQUEST_CONFLICT' };
      if (result.status !== 'running' && !terminalReport(result)) throw { code: 'CONNECTION_UNKNOWN' };
      this.patch({ attempt: { ...ticket, state: result.status === 'running' ? 'running' : 'complete', result: result.status === 'running' ? null : result } });
      await this.refresh();
    } catch (error) {
      if (!this.belongs(generation) || this.snapshot.attempt?.request_id !== ticket.request_id) return;
      this.patch({ attempt: { ...ticket, state: error.rejected ? 'complete' : 'unknown', error: publicError(error), result: null } });
      if (error.rejected) await this.refresh();
    } finally { if (this.belongs(generation)) this.schedule(); }
  }
  async checkResult() {
    this.syncContext();
    const ticket = this.snapshot.attempt;
    if (this.context.unavailable || !ticket || ticket.state === 'complete' || ticket.state === 'submitting' || this.snapshot.checking) return;
    const generation = this.generation, sequence = ++this.receiptSequence;
    this.patch({ checking: true });
    try {
      const receipt = checked(await this.api.repairStatus({ request_id: ticket.request_id, scope: ticket.scope }));
      if (!this.belongs(generation) || sequence !== this.receiptSequence || this.snapshot.attempt?.request_id !== ticket.request_id) return;
      if (receipt.request_id !== ticket.request_id || !sameScope(receipt.scope, ticket.scope) || !['running', 'complete', 'unknown'].includes(receipt.status)) throw { code: 'MEMORY_SCOPE_CHANGED' };
      if (receipt.status === 'complete' && (!terminalReport(receipt.result) || receipt.result.request_id !== ticket.request_id)) throw { code: 'CONNECTION_UNKNOWN' };
      if (receipt.status === 'complete' && !matchesOperation(receipt.result, ticket)) throw { code: 'MEMORY_REQUEST_CONFLICT' };
      this.patch({ checking: false, attempt: { ...ticket, state: receipt.status, result: receipt.result || null, error: null } });
      if (receipt.status === 'complete') await this.refresh();
    } catch (error) {
      if (this.belongs(generation) && sequence === this.receiptSequence) this.patch({ checking: false, attempt: { ...ticket, error: publicError(error) } });
    } finally { if (this.belongs(generation)) this.schedule(); }
  }

  async recoverMaterial(selected) {
    this.syncContext();
    const view = this.snapshot.view, prior = this.snapshot.materialAttempt;
    if (this.context.unavailable || !this.api?.recoverMaterial || !validScope(view?.scope) || memoryActions(view).busy
      || prior && prior.state !== 'complete') return;
    const material = (view.producer_materials || []).find(row => row.model_operation_id === selected?.model_operation_id
      && row.attempt_id === selected?.attempt_id && row.material_sha256 === selected?.material_sha256);
    if (!material?.can_recover_locally) return;
    const generation = this.generation, ticket = { request_id: this.makeId(), scope: { ...view.scope },
      material: { ...material }, state: 'submitting' };
    this.patch({ materialAttempt: ticket, error: null });
    try {
      const result = checked(await this.api.recoverMaterial({ request_id: ticket.request_id, scope: ticket.scope,
        model_operation_id: material.model_operation_id, attempt_id: material.attempt_id, expected_material_sha256: material.material_sha256 }));
      if (!this.belongs(generation) || this.snapshot.materialAttempt?.request_id !== ticket.request_id) return;
      if (result.request_id !== ticket.request_id || !sameScope(result.scope, ticket.scope) || result.local_only !== true
        || result.model_operation_id !== material.model_operation_id || result.attempt_id !== material.attempt_id
        || result.material_sha256 !== material.material_sha256 || !['recovered', 'already_written'].includes(result.status)) throw { code: 'MEMORY_SCOPE_CHANGED' };
      this.patch({ materialAttempt: { ...ticket, state: 'complete', result } });
      await this.refresh();
    } catch (error) {
      if (this.belongs(generation)) this.patch({ materialAttempt: { ...ticket, state: 'unknown', error: publicError(error) } });
    }
  }

  async checkMaterialResult() {
    const ticket = this.snapshot.materialAttempt;
    if (!ticket || ticket.state === 'submitting' || this.context?.unavailable) return null;
    const generation = this.generation;
    const result = await this.client.lookupRequest(ticket.request_id);
    if (!this.belongs(generation) || this.snapshot.materialAttempt?.request_id !== ticket.request_id) return null;
    await this.refresh();
    if (!this.belongs(generation)) return null;
    const written = (this.snapshot.view?.producer_materials || []).some(row => row.model_operation_id === ticket.material.model_operation_id
      && row.attempt_id === ticket.material.attempt_id && row.reason === 'already_written');
    if (result?.status === 'committed' || written) this.patch({ materialAttempt: { ...ticket, state: 'complete', result } });
    return result;
  }

  async passNew() {
    this.syncContext();
    const view = this.snapshot.view;
    if (this.context.unavailable || !this.api?.passNew || !validScope(view?.scope) || memoryActions(view).busy
      || view.read_only || this.snapshot.passAttempt?.state === 'submitting') return;
    if (!view.model?.adapter) { this.patch({ error: MESSAGES.MEMORY_NO_MODEL }); return; }
    const generation = this.generation, ticket = { request_id: this.makeId(), scope: { ...view.scope }, state: 'submitting' };
    this.patch({ passAttempt: ticket, error: null });
    try {
      const result = checked(await this.api.passNew({ request_id: ticket.request_id, scope: ticket.scope }));
      if (!this.belongs(generation) || this.snapshot.passAttempt?.request_id !== ticket.request_id) return;
      if (result.request_id !== ticket.request_id || result.scope && !sameScope(result.scope, ticket.scope)) throw { code: 'MEMORY_SCOPE_CHANGED' };
      this.patch({ passAttempt: { ...ticket, state: result.status === 'recorded' ? 'unknown' : 'complete', result } });
      await this.refresh();
    } catch (error) {
      if (this.belongs(generation)) this.patch({ passAttempt: { ...ticket, state: 'unknown', error: publicError(error) } });
    }
  }

  async reindexNew() {
    this.syncContext();
    const view = this.snapshot.view;
    if (this.context.unavailable || !this.api?.reindexNew || !validScope(view?.scope) || memoryActions(view).busy || view.read_only
      || view.index?.can_reindex !== true || !/^[a-f0-9]{16}$/.test(view.index?.index_version || '') || this.snapshot.indexAttempt?.state === 'submitting') return;
    const generation = this.generation, ticket = { request_id: this.makeId(), scope: { ...view.scope }, kind: 'rebuild',
      expected_index_version: view.index.index_version, state: 'submitting' };
    this.patch({ indexAttempt: ticket, error: null });
    try {
      const result = checked(await this.api.reindexNew({ request_id: ticket.request_id, scope: ticket.scope, expected_index_version: ticket.expected_index_version }));
      if (!this.belongs(generation) || this.snapshot.indexAttempt?.request_id !== ticket.request_id) return;
      if (result.request_id !== ticket.request_id || !sameScope(result.scope, ticket.scope)) throw { code: 'MEMORY_SCOPE_CHANGED' };
      this.patch({ indexAttempt: { ...ticket, state: result.status === 'recorded' || memoryOutcomeUnknown(result) ? 'unknown' : 'complete', result } });
      await this.refresh();
    } catch (error) { if (this.belongs(generation)) this.patch({ indexAttempt: { ...ticket, state: 'unknown', error: publicError(error) } }); }
  }

  async checkIndexResult() {
    const ticket = this.snapshot.indexAttempt;
    if (!ticket || ticket.state === 'submitting' || this.context?.unavailable) return null;
    const generation = this.generation, result = await this.client.lookupRequest(ticket.request_id);
    if (!this.belongs(generation) || this.snapshot.indexAttempt?.request_id !== ticket.request_id) return null;
    this.patch({ indexAttempt: { ...ticket, queryResult: result } });
    await this.refresh(); return result;
  }

  async reindexUnknown(confirm) {
    this.syncContext();
    const view = this.snapshot.view, prior = this.snapshot.indexAttempt;
    if (this.context.unavailable || !this.api?.reindexUnknown || !validScope(view?.scope) || memoryActions(view).busy || view.read_only) return;
    const remote = (view.model_attempts || []).find(row => row.owner === 'memory.embedding.index'
      && row.operation_id === confirm?.model_operation_id && row.model_outcome === 'outcome_unknown'
      && row.correlation?.index_operation_id === confirm?.operation_id && row.correlation?.index_version === confirm?.index_version);
    if (!remote || prior?.state === 'submitting') return;
    const generation = this.generation, ticket = { request_id: this.makeId(), scope: { ...view.scope }, confirm: { ...confirm }, state: 'submitting' };
    this.patch({ indexAttempt: ticket, error: null });
    try {
      const result = checked(await this.api.reindexUnknown({ request_id: ticket.request_id, scope: ticket.scope, confirm_unknown: ticket.confirm }));
      if (!this.belongs(generation) || this.snapshot.indexAttempt?.request_id !== ticket.request_id) return;
      if (result.request_id !== ticket.request_id || result.scope && !sameScope(result.scope, ticket.scope)) throw { code: 'MEMORY_SCOPE_CHANGED' };
      const unresolved = result.status === 'recorded' || result.model_attempts?.some(row => row.model_outcome === 'outcome_unknown');
      this.patch({ indexAttempt: { ...ticket, state: unresolved ? 'unknown' : 'complete', result } });
      await this.refresh();
    } catch (error) {
      if (this.belongs(generation)) this.patch({ indexAttempt: { ...ticket, state: 'unknown', error: publicError(error) } });
    }
  }
}
