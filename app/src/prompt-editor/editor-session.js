import { checkDocument, requestDocument } from './source-document.js';

const operationId = () => globalThis.crypto?.randomUUID?.() || `prompt-${Date.now()}-${++operationId.serial}`;
operationId.serial = 0;
const noCapabilities = Object.freeze({ mode: 'unavailable', save: false, apply: false });
export const unavailablePromptAdapter = Object.freeze({ async load() { throw new Error('提示词接口尚未接通。'); } });

export class PromptEditorSession {
  constructor(adapter = unavailablePromptAdapter) {
    this.adapter = adapter; this.listeners = new Set(); this.generation = 0; this.requestSequence = 0; this.disposed = false;
    this.bundle = null; this.sources = []; this.savedSources = []; this.request = null; this.operationPromise = null; this.layoutRevision = 0;
    this.state = { loading: false, saving: false, applying: false, historyLoading: false, requiresReload: false, error: '', notice: '', failures: [], pendingOperation: null };
    this.unsubscribeAdapter = adapter.subscribe?.(() => this.publish()); this.publish();
  }
  subscribe = listener => { this.listeners.add(listener); return () => this.listeners.delete(listener); };
  getSnapshot = () => this.snapshot;
  publish(patch = {}) {
    this.state = { ...this.state, ...patch };
    const saved = new Map(this.savedSources.map(source => [source.source_key, source]));
    const dirtyKeys = this.sources.filter(source => source.pending_create || source.text !== saved.get(source.source_key)?.text).map(source => source.source_key);
    const capabilities = this.bundle ? { ...this.bundle.capabilities, ...(this.adapter.actionsEnabled === false ? { save: false, apply: false } : {}) } : noCapabilities;
    this.snapshot = { ...this.state, bundle: this.bundle, sources: this.sources, savedSources: this.savedSources, request: this.request, dirtyKeys,
      metadataDirty: this.adapter.hasDraft?.() === true, capabilities, layoutRevision: this.layoutRevision,
      documentRevision: this.bundle?.document_revision ?? null, appliedRevision: this.bundle?.applied_revision ?? null,
      appliedConfigRevision: this.bundle?.applied_config_revision ?? null };
    if (!this.disposed) this.listeners.forEach(listener => listener());
  }
  async load({ discard = false, preserveDraft = false } = {}) {
    if (this.operationPromise || this.state.pendingOperation || this.snapshot.dirtyKeys.length && !discard && !preserveDraft || this.snapshot.metadataDirty && !discard) return false;
    this.disposed = false;
    const previousDrafts = preserveDraft ? new Map(this.sources.filter(source => this.snapshot.dirtyKeys.includes(source.source_key)).map(source => [source.source_key, source.text])) : new Map();
    const generation = ++this.generation;
    this.loadAbort?.abort(); this.loadAbort = new AbortController(); this.publish({ loading: true, error: '', notice: '', failures: [] });
    try {
      const bundle = checkDocument(await this.adapter.load({ signal: this.loadAbort.signal }));
      if (this.disposed || generation !== this.generation) return false;
      this.bundle = bundle; this.savedSources = bundle.sources.filter(source => !source.pending_create);
      this.sources = bundle.sources.map(source => previousDrafts.has(source.source_key) ? { ...source, text: previousDrafts.get(source.source_key) } : source);
      this.request = null; this.layoutRevision++;
      this.publish({ requiresReload: false, notice: preserveDraft ? '已读取服务器版本并保留正文草稿，请核对后再保存。' : bundle.capabilities.mode === 'demo' ? '假数据演示：保存和应用仅在本页内存中模拟。' : '已读取真实保存稿；当前应用版单独显示。' });
      return true;
    } catch (error) { if (!this.disposed && generation === this.generation) this.publish({ error: error.message || '文档读取失败，可重试。' }); return false; }
    finally { if (!this.disposed && generation === this.generation) this.publish({ loading: false }); }
  }
  edit(sources) {
    if (!this.bundle || this.state.loading || sources.length !== this.sources.length) return false;
    const previous = new Map(this.sources.map(source => [source.source_key, source]));
    if (sources.some((source, index) => source.source_key !== this.sources[index].source_key || typeof source.text !== 'string'
      || previous.get(source.source_key).access !== 'editable' && source.text !== previous.get(source.source_key).text)) return false;
    this.sources = this.sources.map((source, index) => ({ ...source, text: sources[index].text }));
    this.publish({ error: '' }); return true;
  }
  refreshDocument() {
    if (!this.bundle || typeof this.adapter.document !== 'function') { this.publish(); return; }
    const next = checkDocument(this.adapter.document()), current = new Map(this.sources.map(source => [source.source_key, source]));
    if (next.sources.map(source => source.source_key).join('\0') !== this.sources.map(source => source.source_key).join('\0')) this.layoutRevision++;
    this.sources = next.sources.map(source => ({ ...source, text: current.get(source.source_key)?.text ?? source.text }));
    const metadata = new Map(next.sources.map(source => [source.source_key, source]));
    this.savedSources = this.savedSources.map(source => ({ ...(metadata.get(source.source_key) || source), text: source.text, revision: source.revision, pending_create: false }));
    this.bundle = next; this.publish();
  }
  save() {
    if (this.operationPromise) return this.operationPromise;
    if (this.state.pendingOperation) { this.publish({ error: '原操作结果仍未知，请先完成原操作；新草稿已保留。' }); return Promise.resolve(false); }
    if (!this.bundle || !this.snapshot.capabilities.save || typeof this.adapter.save !== 'function') { this.publish({ error: '当前范围的真实保存尚未接通。' }); return Promise.resolve(false); }
    if (this.state.requiresReload) { this.publish({ error: '版本已变化，请先读取并核对服务器版本；草稿仍保留。' }); return Promise.resolve(false); }
    if (!this.snapshot.dirtyKeys.length && !this.snapshot.metadataDirty) return Promise.resolve(true);
    const base = new Map(this.savedSources.map(source => [source.source_key, source]));
    const changes = this.sources.filter(source => this.snapshot.dirtyKeys.includes(source.source_key))
      .map(source => ({ source_key: source.source_key, base_revision: base.get(source.source_key)?.revision ?? null, text: source.text }));
    return this.perform({ type: 'save', payload: { document_id: this.bundle.document_id, base_document_revision: this.bundle.document_revision,
      operation_id: operationId(), changes } });
  }
  apply({ configRevision = null } = {}) {
    if (this.operationPromise) return this.operationPromise;
    if (this.state.pendingOperation) { this.publish({ error: '原操作结果仍未知，请先完成原操作。' }); return Promise.resolve(false); }
    if (!this.bundle || !this.snapshot.capabilities.apply || typeof this.adapter.apply !== 'function') { this.publish({ error: '当前范围的应用接口尚未接通。' }); return Promise.resolve(false); }
    if (configRevision == null && (this.snapshot.dirtyKeys.length || this.snapshot.metadataDirty || this.state.requiresReload)) {
      this.publish({ error: '请先保存并核对完整配置，再应用。' }); return Promise.resolve(false);
    }
    return this.perform({ type: 'apply', payload: { document_id: this.bundle.document_id,
      document_revision: configRevision ?? this.bundle.document_revision, operation_id: operationId() } });
  }
  recover() {
    if (this.operationPromise) return this.operationPromise;
    if (!this.state.pendingOperation) return Promise.resolve(false);
    return this.perform(this.state.pendingOperation, true);
  }
  perform(operation, recovering = false) {
    const generation = this.generation, { type, payload } = operation;
    this.publish({ [type === 'save' ? 'saving' : 'applying']: true, pendingOperation: operation, error: '', failures: [],
      notice: type === 'save' ? '正在保存完整配置；可以继续编辑。' : '正在应用明确的已保存配置。' });
    const pending = (async () => {
      try {
        const result = await this.adapter[type](payload);
        if (this.disposed || generation !== this.generation) return false;
        if (type === 'save') {
          if (result?.document_revision == null || !Array.isArray(result.results)) throw new Error('保存结果未确认，草稿与原请求仍保留。');
          const rows = new Map();
          for (const row of result.results) {
            if (rows.has(row.source_key) || !payload.changes.some(change => change.source_key === row.source_key)) throw new Error('保存回执的来源不匹配，保留原请求。');
            rows.set(row.source_key, row);
          }
          if (rows.size !== payload.changes.length || result.results.some(row => !['saved', 'failed', 'conflict'].includes(row.status))) throw new Error('部分来源的保存结果尚未确认。');
          for (const change of payload.changes) {
            const row = rows.get(change.source_key);
            if (row.status === 'saved' && (row.revision == null || row.text !== change.text)) throw new Error('保存回执的原文或版本尚未确认。');
          }
          const failures = result.results.filter(row => row.status !== 'saved').map(row => ({ source_key: row.source_key, status: row.status, message: row.message || '保存未完成。' }));
          if (result.document && !failures.length) {
            const document = checkDocument(result.document), drafts = new Map(this.sources.map(source => [source.source_key, source.text]));
            if (document.sources.map(source => source.source_key).join('\0') !== this.sources.map(source => source.source_key).join('\0')) this.layoutRevision++;
            this.bundle = document; this.savedSources = document.sources.filter(source => !source.pending_create);
            this.sources = document.sources.map(source => ({ ...source, text: drafts.get(source.source_key) ?? source.text }));
          } else {
            this.savedSources = this.savedSources.map(source => rows.get(source.source_key)?.status === 'saved' ? { ...source, text: rows.get(source.source_key).text, revision: rows.get(source.source_key).revision } : source);
            this.sources = this.sources.map(source => rows.get(source.source_key)?.status === 'saved' ? { ...source, revision: rows.get(source.source_key).revision } : source);
            if (!failures.some(row => row.status === 'conflict')) this.bundle = { ...this.bundle, document_revision: result.document_revision };
          }
          this.publish({ pendingOperation: null, failures, requiresReload: failures.some(row => row.status === 'conflict'),
            notice: failures.length ? '部分保存未完成，草稿仍保留。' : '已确认保存；应用版保持独立，新编辑的文字继续留在草稿。' });
          return !failures.length && !this.snapshot.dirtyKeys.length && !this.snapshot.metadataDirty;
        }
        const configRevision = result?.config_revision ?? result?.applied_revision;
        if (result?.applied_revision == null || String(configRevision) !== String(payload.document_revision)) throw new Error('应用回执的配置版本尚未确认，保留原请求。');
        this.bundle = { ...this.bundle, applied_revision: result.applied_revision, applied_config_revision: configRevision,
          ...(result.applied_binding ? { applied_binding: result.applied_binding } : {}) };
        if (typeof this.adapter.document === 'function') this.refreshDocument();
        this.publish({ pendingOperation: null, notice: `已应用配置 ${configRevision}${result.scope_label ? ` 到${result.scope_label}` : ''}，用于后续新请求。${result.guidance_needs_review ? '选材发生变化，指导将按原流程复核。' : ''}` });
        return true;
      } catch (error) {
        if (!this.disposed && generation === this.generation) {
          const unknown = (typeof this.adapter.isOutcomeUnknown === 'function' ? this.adapter.isOutcomeUnknown(error) : true)
            || recovering && ['UNAUTHORIZED', 'FORBIDDEN'].includes(error.code);
          this.publish({ pendingOperation: unknown ? operation : null,
            requiresReload: !unknown && ['VERSION_CONFLICT', 'LIBRARY_VERSION_CONFLICT', 'APPLIED_VERSION_CONFLICT'].includes(error.code),
            error: `${error.message || '操作尚未确认。'}${unknown ? ' 结果未知，原编号、载荷和范围均已保留；可直接完成原操作。' : ' 草稿仍保留。'}` });
        }
        return false;
      } finally { if (!this.disposed && generation === this.generation) this.publish({ saving: false, applying: false }); }
    })();
    this.operationPromise = pending;
    pending.finally(() => { if (this.operationPromise === pending) { this.operationPromise = null; this.publish(); } });
    return pending;
  }
  async readRequest({ attempt_id = null, force = false } = {}) {
    if (!force && this.request && (attempt_id == null || this.request.request_id === attempt_id)) return true;
    if (typeof this.adapter.requestSnapshot !== 'function') return false;
    const sequence = ++this.requestSequence, generation = this.generation;
    this.request = null; this.publish({ historyLoading: true, error: '' });
    try {
      const value = await this.adapter.requestSnapshot({ attempt_id });
      if (this.disposed || generation !== this.generation || sequence !== this.requestSequence) return false;
      if (!value || value.available === false) { this.publish({ notice: attempt_id ? '这次尝试没有完整的实际请求记录；保留缺失状态。' : '请先选择要查看的实际请求。' }); return false; }
      this.request = requestDocument(value); this.publish(); return true;
    } catch (error) { if (!this.disposed && generation === this.generation && sequence === this.requestSequence) this.publish({ error: error.message || '实际请求读取失败。' }); return false; }
    finally { if (!this.disposed && generation === this.generation && sequence === this.requestSequence) this.publish({ historyLoading: false }); }
  }
  leaveState() { return this.operationPromise || this.state.saving || this.state.applying ? 'busy' : this.state.pendingOperation ? 'pending' : this.snapshot.dirtyKeys.length || this.snapshot.metadataDirty ? 'dirty' : 'clean'; }
  dispose() { this.disposed = true; this.generation++; this.requestSequence++; this.loadAbort?.abort(); this.unsubscribeAdapter?.(); this.listeners.clear(); }
}
