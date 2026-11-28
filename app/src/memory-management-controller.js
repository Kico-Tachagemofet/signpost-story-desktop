const sameScope = (a, b) => Boolean(a && b && ['game_id', 'branch_id', 'session_id'].every(k => a[k] === b[k]));
const validScope = a => Boolean(a && ['game_id', 'branch_id', 'session_id'].every(k => typeof a[k] === 'string' && a[k]));
const WRITES = new Set(['historyImport', 'historyInherit', 'historyProcess', 'historyRecover', 'factRevise', 'knowledgeDeclare']);
const SAFE_MESSAGES = {
  HISTORY_SOURCE_CONFLICT: '同一原页存在不同版本，请只选其中一版。', MEMORY_SCOPE_CHANGED: '手札或分支已切换，请重新读取。',
  MEMORY_FACT_CHANGED: '事实已变化，请重新读取后修订。', MEMORY_KNOWLEDGE_CHANGED: '人物知情已变化，请重新读取。',
  MEMORY_SOURCE_CHANGED: '所选依据已撤回或不在本分支。', HISTORY_PAGE_SELECTION: '原页选择已变化，请重新读取历史组。',
  MEMORY_NO_MODEL: '请先在设置中配置记忆模型。', MEMORY_IN_PROGRESS: '已有记忆任务，请等完成后再处理。',
  HISTORY_PREVIEW_CHANGED: '材料已变化，请重新预览。', HISTORY_PARTIAL_CONFIRM: '请核对无法转换的页，再确认可用资料。',
  VALIDATION: '请求资料需要重新读取。', SCHEMA_AHEAD: '这份手札当前只能回看。',
  INTERNAL: '历史与事实暂时读取失败，请点“刷新资料”重新读取。已有操作请先查询原操作。',
  MANAGEMENT_RESPONSE_INVALID: '返回的资料不完整，请点“刷新资料”重新读取。',
};
const errorText = error => SAFE_MESSAGES[error?.code] || '暂时无法确认结果，请查询原操作。';
const errorDetail = error => ({ code: typeof error?.code === 'string' ? error.code : 'MANAGEMENT_UNRESOLVED',
  detail: typeof error?.detail === 'string' ? error.detail : null });
const errorState = error => ({ error: errorText(error), errorDetail: errorDetail(error) });
function checkedResult(value) {
  if (!value || value.ok === false && !value.status) {
    const code = typeof value?.error === 'string' ? value.error : value?.error?.code;
    const detail = typeof value?.detail === 'string' ? value.detail : value?.error?.detail;
    throw Object.assign(new Error('memory management request failed'), {
      code: typeof code === 'string' ? code : 'MANAGEMENT_UNRESOLVED',
      detail: typeof detail === 'string' ? detail : null,
    });
  }
  return value;
}
const unresolved = value => value?.status === 'outcome_unknown' || value?.model_attempts?.some(row => row.model_outcome === 'outcome_unknown');
const pending = value => ['queued', 'running', 'interrupted'].includes(value?.status);
const REJECTED = new Set(['VALIDATION', 'MEMORY_SCOPE_CHANGED', 'MEMORY_FACT_CHANGED', 'MEMORY_KNOWLEDGE_CHANGED',
  'MEMORY_SOURCE_CHANGED', 'MEMORY_FACT_MISSING', 'MEMORY_NO_MODEL', 'MEMORY_IN_PROGRESS', 'SCHEMA_AHEAD',
  'HISTORY_SOURCE_CONFLICT', 'HISTORY_PAGE_SELECTION', 'HISTORY_PREVIEW_CHANGED', 'HISTORY_PARTIAL_CONFIRM',
  'HISTORY_MODEL_CONFIRM', 'HISTORY_NOTHING_TO_PROCESS', 'HISTORY_GROUP_MISSING', 'LOCAL_MODEL_SETTINGS_PENDING']);
const clone = value => structuredClone(value);

export class MemoryManagementController {
  constructor(client, host = client.host, options = {}) {
    this.client = client; this.api = host?.memoryManagement; this.memory = host?.memory;
    this.makeId = options.makeId || (() => 'memory-manage-' + crypto.randomUUID());
    try { this.storage = options.storage === undefined ? globalThis.localStorage : options.storage; } catch { this.storage = null; }
    this.listeners = new Set(); this.generation = 0; this.sequence = 0; this.paneSequence = 0; this.previewSequence = 0;
    this.visible = false; this.started = false;
    this.snapshot = { view: null, loading: false, unavailable: null, error: null, errorDetail: null, page: null, group: null,
      document: '', preview: null, selections: [], attempt: null, checking: false, historyResult: null };
  }
  subscribe = callback => { this.listeners.add(callback); return () => this.listeners.delete(callback); };
  getSnapshot = () => this.snapshot;
  patch(value) { this.snapshot = { ...this.snapshot, ...value }; for (const listener of this.listeners) listener(); }
  start() {
    if (this.started) return;
    this.started = true;
    this.unsubscribe = this.client.subscribe(() => { this.sync(); });
    this.sync();
  }
  dispose() { this.unsubscribe?.(); this.started = false; this.visible = false; this.generation++; this.sequence++; }
  sync() {
    const s = this.client.getSnapshot();
    const key = JSON.stringify([this.client.epoch, s.game?.game_id, s.game?.branch_id, s.endpoint?.port, s.endpoint?.token]);
    const unavailable = !this.api || !this.memory ? '请从桌面应用打开记忆管理。'
      : !s.game ? '先打开一份手札，再管理历史和事实。'
      : s.readOnly ? '请先继续打开这一局，再查看管理页。'
      : !s.connected || s.endpoint?.status !== 'ready' ? '引擎正在连接，请稍候。'
      : s.loading || s.recovery || s.openFailure || s.sidebarImporting ? '正在核对这一局，请稍候。' : null;
    if (key !== this.context?.key) {
      this.generation++; this.sequence++; this.paneSequence++; this.previewSequence++;
      this.context = { key, game_id: s.game?.game_id, branch_id: s.game?.branch_id, unavailable };
      this.patch({ view: null, page: null, group: null, document: '', preview: null, selections: [],
        attempt: null, historyResult: null, loading: false, checking: false, error: null, errorDetail: null, unavailable });
      if (this.visible && !unavailable) void this.refresh();
    } else if (this.context.unavailable !== unavailable) {
      this.context.unavailable = unavailable; this.patch({ unavailable });
      if (this.visible && !unavailable) void this.refresh();
    }
  }
  setVisible(value) { this.start(); this.visible = value; this.sync(); if (value && !this.context.unavailable) void this.refresh(); }
  belongs(generation) { this.sync(); return this.generation === generation; }
  checked(value, scope) {
    checkedResult(value);
    if (value.contract !== 'memory-management/1' || !validScope(value.scope)) throw { code: 'MANAGEMENT_RESPONSE_INVALID' };
    if (!sameScope(value.scope, scope)) throw Object.assign(new Error('response scope changed'), { code: 'MEMORY_SCOPE_CHANGED' });
    return value;
  }
  storageKey() { return 'memory-management-ticket/1:' + JSON.stringify([this.context.game_id, this.context.branch_id]); }
  saveTicket(ticket) {
    // Only a recovery pointer is persisted, never authored text or a model input.
    try { this.storage?.setItem(this.storageKey(), JSON.stringify({ schema: 'memory-management-ticket/1',
      request_id: ticket.request_id, operation: ticket.operation, game_id: ticket.scope.game_id, branch_id: ticket.scope.branch_id })); } catch { /* Original server receipt remains queryable. */ }
  }
  restoreTicket(scope) {
    if (this.snapshot.attempt) return;
    try {
      const item = JSON.parse(this.storage?.getItem(this.storageKey()) || 'null');
      if (item?.schema === 'memory-management-ticket/1' && WRITES.has(item.operation) && typeof item.request_id === 'string'
          && item.request_id.length <= 256 && item.game_id === scope.game_id && item.branch_id === scope.branch_id) {
        this.patch({ attempt: { ...item, scope: clone(scope), state: 'unknown', result: null } });
      }
    } catch { /* A damaged renderer pointer grants no operation. */ }
  }
  async refresh() {
    this.sync(); if (this.context.unavailable) return;
    const generation = this.generation, sequence = ++this.sequence;
    const target = { game_id: this.context.game_id, branch_id: this.context.branch_id };
    this.patch({ loading: true, error: null, errorDetail: null });
    try {
      const base = checkedResult(await this.memory.view(target)); // Existing read-only scope bootstrap.
      if (!this.belongs(generation) || sequence !== this.sequence) return;
      if (base.ok !== true || !validScope(base.scope)) throw { code: 'MANAGEMENT_RESPONSE_INVALID' };
      if (base.scope.game_id !== target.game_id || base.scope.branch_id !== target.branch_id) throw { code: 'MEMORY_SCOPE_CHANGED' };
      const result = this.checked(await this.api.view({ scope: base.scope }), base.scope);
      if (!this.belongs(generation) || sequence !== this.sequence) return;
      if (this.snapshot.view && !sameScope(this.snapshot.view.scope, result.scope)) {
        this.paneSequence++; this.previewSequence++;
        this.patch({ page: null, group: null, preview: null, selections: [], attempt: null, historyResult: null });
      }
      this.patch({ view: result, loading: false });
      this.restoreTicket(result.scope);
      if (this.snapshot.attempt && ['unknown', 'running'].includes(this.snapshot.attempt.state)) void this.checkResult();
    } catch (error) {
      if (this.belongs(generation) && sequence === this.sequence) this.patch({ loading: false, ...errorState(error) });
    }
  }
  setDocument(value) { this.previewSequence++; this.patch({ document: value, preview: null }); }
  async preview() {
    const scope = this.snapshot.view?.scope; if (!scope || this.context.unavailable) return;
    const generation = this.generation, sequence = ++this.previewSequence, document = this.snapshot.document;
    this.patch({ error: null, errorDetail: null });
    try {
      const result = this.checked(await this.api.historyPreview({ scope, document }), scope);
      if (this.belongs(generation) && sequence === this.previewSequence && sameScope(this.snapshot.view?.scope, scope)) this.patch({ preview: result });
    } catch (error) { if (this.belongs(generation) && sequence === this.previewSequence && sameScope(this.snapshot.view?.scope, scope)) this.patch(errorState(error)); }
  }
  async openPage(page_id) { return this.readPane('page', { page_id }, 'page'); }
  async openGroup(group_id) { return this.readPane('historyGroup', { group_id }, 'group'); }
  async readPane(method, fields, slot) {
    const scope = this.snapshot.view?.scope; if (!scope || this.context.unavailable) return;
    const generation = this.generation, sequence = ++this.paneSequence;
    try {
      const result = this.checked(await this.api[method]({ scope, ...fields }), scope);
      if (this.belongs(generation) && sequence === this.paneSequence && sameScope(this.snapshot.view?.scope, scope)) this.patch({ [slot]: result, error: null, errorDetail: null });
    } catch (error) { if (this.belongs(generation) && sequence === this.paneSequence && sameScope(this.snapshot.view?.scope, scope)) this.patch(errorState(error)); }
  }
  togglePage(group_id, page_key, checked) {
    const selections = clone(this.snapshot.selections);
    let row = selections.find(x => x.group_id === group_id);
    if (!row) { row = { group_id, page_keys: [] }; selections.push(row); }
    row.page_keys = checked ? [...new Set([...row.page_keys, page_key])] : row.page_keys.filter(x => x !== page_key);
    this.patch({ selections: selections.filter(x => x.page_keys.length) });
  }
  async perform(method, fields, { newOperation = false } = {}) {
    this.sync(); const scope = this.snapshot.view?.scope;
    if (!WRITES.has(method) || !scope || this.context.unavailable || this.snapshot.view.read_only) return;
    const prior = this.snapshot.attempt;
    if (prior?.state === 'submitting' || ['unknown', 'running'].includes(prior?.state) && !newOperation && method !== 'historyRecover') return;
    if (method === 'historyProcess' && (this.snapshot.view.busy || fields.confirm_model_use !== true)) return;
    const generation = this.generation, ticket = { operation: method, request_id: this.makeId(), scope: clone(scope), state: 'submitting', result: null };
    this.saveTicket(ticket); this.patch({ attempt: ticket, error: null, errorDetail: null }); // Claim before the first await.
    try {
      const result = this.checked(await this.api[method]({ ...clone(fields), scope, request_id: ticket.request_id }), scope);
      if (result.request_id && result.request_id !== ticket.request_id) throw { code: 'MEMORY_REQUEST_CONFLICT' };
      if (!this.belongs(generation) || !sameScope(this.snapshot.view?.scope, scope) || this.snapshot.attempt?.request_id !== ticket.request_id) return;
      this.patch({ attempt: { ...ticket, state: unresolved(result) ? 'unknown' : pending(result) ? 'running' : 'complete', result } });
      await this.refresh();
      if (this.snapshot.page?.page_id && this.belongs(generation)) await this.openPage(this.snapshot.page.page_id);
    } catch (error) {
      if (this.belongs(generation) && sameScope(this.snapshot.view?.scope, scope) && this.snapshot.attempt?.request_id === ticket.request_id) {
        this.patch({ attempt: { ...ticket, state: REJECTED.has(error?.code) ? 'complete' : 'unknown', ...errorState(error) }, ...errorState(error) });
      }
    }
  }
  async checkResult() {
    const ticket = this.snapshot.attempt, scope = this.snapshot.view?.scope;
    if (!ticket || !scope || this.context.unavailable || this.snapshot.checking || ticket.state === 'submitting') return;
    const generation = this.generation; this.patch({ checking: true });
    try {
      const response = this.checked(await this.api.requestStatus({ scope, original_request_id: ticket.request_id }), scope);
      if (!this.belongs(generation) || !sameScope(this.snapshot.view?.scope, scope) || this.snapshot.attempt?.request_id !== ticket.request_id) return;
      const result = response.result;
      this.patch({ checking: false, error: null, errorDetail: null, attempt: { ...ticket, scope: clone(scope), result,
        state: response.status !== 'recorded' ? 'not_recorded' : unresolved(result) ? 'unknown' : pending(result) ? 'running' : 'complete', error: null, errorDetail: null } });
    } catch (error) { if (this.belongs(generation) && this.snapshot.attempt?.request_id === ticket.request_id) this.patch({ checking: false, ...errorState(error) }); }
  }
  async checkHistory(job_id) { return this.readPane('historyStatus', { job_id }, 'historyResult'); }
  importGroups(ids, allow_partial = false) {
    const pre = this.snapshot.preview; if (!pre) return;
    return this.perform('historyImport', { document: this.snapshot.document, expected_digest: pre.digest, selected_group_ids: ids, allow_partial });
  }
  inherit() { return this.perform('historyInherit', { selections: clone(this.snapshot.selections) }); }
  stopInheritance() { return this.perform('historyInherit', { selections: [] }); }
  processSelected(group_id, page_keys, confirm, newOperation = false) {
    return this.perform('historyProcess', { group_id, page_keys: clone(page_keys), confirm_model_use: confirm === true }, { newOperation });
  }
  recoverHistory(job_id) { return this.perform('historyRecover', { job_id }); }
  reviseFact(row, changes, reason, source_event_ids) {
    return this.perform('factRevise', { fact_ref: row.fact_ref, expected_fact_version: row.fact_version, changes, reason, source_event_ids });
  }
  declareKnowledge(row, character, level, source_event_ids, basis, attributed_to = '') {
    const known = row.knowledge[character]; if (!known) return;
    return this.perform('knowledgeDeclare', { fact_ref: row.fact_ref, expected_fact_version: row.fact_version,
      expected_knowledge_version: known.knowledge_version, character, level, source_event_ids, basis, attributed_to });
  }
}

export const memoryManagementUnknown = unresolved;
