import { toolboxWriteOutcomeUnknown } from '../style-presets.js';

const clone = value => JSON.parse(JSON.stringify(value));
const same = (left, right) => JSON.stringify(left) === JSON.stringify(right);
const revisionIs = (left, right) => left != null && right != null && String(left) === String(right);
const identity = prefix => `${prefix}.${globalThis.crypto.randomUUID()}`;
const packageFields = value => ({ name: value.name || '', purpose: value.purpose || '', prerequisites: value.prerequisites || '',
  readers: [...(value.readers || [])], source_ids: [...(value.source_ids || [])] });
const configFields = value => ({ resident_sources: [...(value.resident_sources || [])], available_packages: [...(value.available_packages || [])] });

export function promptScopeKey(scope) {
  return JSON.stringify([scope?.kind, scope?.game_id || null, scope?.branch_id || null]);
}

export function promptScopeLabel(scope) {
  return scope?.kind === 'current_branch' ? `当前局 ${scope.game_id} / 分支 ${scope.branch_id}` : '今后新局的默认配置';
}

export function checkedToolbox(value) {
  if (value?.schema !== 'prompt-toolbox/1' || value.library_revision == null || value.saved_config?.revision == null
    || !Array.isArray(value.sources) || !Array.isArray(value.packages)) throw new Error('工具箱尚未提供完整的真实版本。');
  const sources = new Set(), packages = new Set();
  for (const source of value.sources) {
    if (!source.source_id || source.revision == null || typeof source.text !== 'string' || sources.has(source.source_id)) throw new Error('来源身份、版本或原文不完整。');
    sources.add(source.source_id);
  }
  for (const pack of value.packages) {
    if (!pack.package_id || pack.revision == null || packages.has(pack.package_id) || !Array.isArray(pack.source_ids)
      || pack.source_ids.some(id => !sources.has(id))) throw new Error('完整包的来源与顺序不完整。');
    packages.add(pack.package_id);
  }
  if (!Array.isArray(value.saved_config.resident_sources) || !Array.isArray(value.saved_config.available_packages)
    || value.saved_config.resident_sources.some(id => !sources.has(id)) || value.saved_config.available_packages.some(id => !packages.has(id))) throw new Error('保存配置中的来源或包不存在。');
  return value;
}

const sourceTitle = source => source.name || ({
  'resident.expression': '表达常驻', 'shared.detail-selection': '具体细节与艺术选择 · 共享',
  'place-anomaly.heading': '场所与异常 · 标题', 'place-anomaly.intro': '初见与共用说明',
  'place-anomaly.methods': '场所与异常 · 完整方法与原例',
}[source.source_id]) || source.source_id;

export function toolboxDocument(data, { sources = data.sources, packages = data.packages, config = data.saved_config, actionsEnabled = true } = {}) {
  const byId = new Map(sources.map(source => [source.source_id, source]));
  const technicalSources = data.saved_config.technical_sources || [];
  const order = [...new Set([...(config.resident_sources || []), ...technicalSources, ...packages.flatMap(pack => pack.source_ids || []), ...sources.map(source => source.source_id)])];
  const occurrences = id => [
    ...(config.resident_sources || []).flatMap((sourceId, index) => sourceId === id ? [{ kind: 'resident', index }] : []),
    ...packages.flatMap(pack => pack.source_ids.flatMap((sourceId, index) => sourceId === id ? [{ kind: 'package', package_id: pack.package_id, package_name: pack.name, index }] : [])),
  ];
  const records = order.filter(id => byId.has(id)).map(id => {
    const source = byId.get(id);
    return { source_key: id, revision: source.revision, text: source.text, access: source.editable === true ? 'editable' : 'readonly', kind: 'template',
      name: sourceTitle(source), origin: source.origin, derived_from: source.derived_from || null, original_revision: source.original_revision ?? null,
      latest_revision: source.latest_revision ?? source.revision, provenance: clone(source.provenance || {}), occurrences: clone(source.occurrences || []),
      draft_occurrences: occurrences(id), technical_protocol: technicalSources.includes(id), pending_create: source.pending_create === true, applied_config_revision: data.applied_binding?.config_revision || null,
      saved_config_revision: data.saved_config.revision };
  });
  return { document_id: 'prompt-toolbox:library', view_id: 'sources', document_revision: data.saved_config.revision,
    applied_revision: data.applied_binding?.applied_revision || null, applied_config_revision: data.applied_binding?.config_revision || null,
    scope: clone(data.scope), applied_binding: data.applied_binding ? clone(data.applied_binding) : null,
    sources: records, sections: records.map(source => ({ id: `source:${source.source_key}`, source_key: source.source_key, title: source.name,
      tone: (config.resident_sources || []).includes(source.source_key) ? 'base' : 'style' })),
    capabilities: { mode: 'connected', save: actionsEnabled && data.capabilities?.save === true, apply: actionsEnabled && data.capabilities?.apply === true } };
}

/** Draft metadata lives here; applied state is accepted only from Host receipts. */
export class RealPromptToolboxAdapter {
  constructor(api, scope) {
    this.kind = 'host-toolbox'; this.api = api; this.scope = clone(scope); this.data = null;
    this.packageDrafts = new Map(); this.newSources = new Map(); this.configDraft = null; this.operations = new Map();
    this.listeners = new Set(); this.actionsEnabled = true; this.publish();
  }
  subscribe = listener => { this.listeners.add(listener); return () => this.listeners.delete(listener); };
  getSnapshot = () => this.snapshot;
  publish() {
    this.snapshot = { data: this.data, packages: this.effectivePackages(), config: this.configDraft,
      sources: this.effectiveSources(), dirty: this.hasDraft(), actionsEnabled: this.actionsEnabled };
    this.listeners.forEach(listener => listener());
  }
  setActionsEnabled(value) { if (this.actionsEnabled !== value) { this.actionsEnabled = value; this.publish(); } }
  effectiveSources() { return [...(this.data?.sources || []), ...this.newSources.values()]; }
  effectivePackages() {
    const packs = new Map((this.data?.packages || []).map(pack => [pack.package_id, pack]));
    for (const [id, pack] of this.packageDrafts) packs.set(id, pack);
    return [...packs.values()];
  }
  hasDraft() {
    return this.packageDrafts.size > 0 || this.newSources.size > 0 || Boolean(this.data && this.configDraft && !same(this.configDraft, configFields(this.data.saved_config)));
  }
  isOutcomeUnknown = toolboxWriteOutcomeUnknown;
  document() {
    if (!this.data) throw new Error('请先读取工具箱。');
    return toolboxDocument(this.data, { sources: this.effectiveSources(), packages: this.effectivePackages(), config: this.configDraft, actionsEnabled: this.actionsEnabled });
  }
  async load() {
    const value = checkedToolbox(await this.api.load(this.scope));
    if (promptScopeKey(value.scope) !== promptScopeKey(this.scope)) throw new Error('宿主返回的应用范围与编辑器不一致。');
    this.data = clone(value); this.packageDrafts.clear(); this.newSources.clear(); this.configDraft = configFields(value.saved_config); this.publish();
    return this.document();
  }
  updatePackage(packageId, patch) {
    const current = this.effectivePackages().find(pack => pack.package_id === packageId);
    if (!current) throw new Error('要编辑的完整包不存在。');
    const next = { ...current, ...clone(patch) }, saved = this.data.packages.find(pack => pack.package_id === packageId);
    if (saved && same(packageFields(next), packageFields(saved))) this.packageDrafts.delete(packageId);
    else this.packageDrafts.set(packageId, next);
    this.publish();
  }
  updateConfig(patch) { this.configDraft = { ...this.configDraft, ...clone(patch) }; this.publish(); }
  addSource({ name = '个人正文', text = '', derived_from = null, provenance = {} } = {}) {
    const source = { source_id: identity('user.source'), revision: null, text, name, editable: true, origin: 'personal',
      derived_from, provenance, occurrences: [], pending_create: true };
    this.newSources.set(source.source_id, source); this.publish(); return source;
  }
  createPackage(copyPackageId = null, sourceTexts = []) {
    const sourceMap = new Map(sourceTexts.map(source => [source.source_key, source.text]));
    const original = copyPackageId && this.effectivePackages().find(pack => pack.package_id === copyPackageId);
    const source_ids = [];
    if (copyPackageId && !original) throw new Error('复制的包不存在。');
    if (original) {
      const originals = new Map(this.effectiveSources().map(source => [source.source_id, source]));
      const copies = new Map();
      for (const id of original.source_ids) {
        if (!copies.has(id)) {
          const source = originals.get(id), text = sourceMap.get(id) ?? source.text;
          copies.set(id, this.addSource({ name: sourceTitle(source), text,
            derived_from: { source_id: id, revision: source.revision },
            provenance: { ...clone(source.provenance || {}), copied_from_draft: text !== source.text } }).source_id);
        }
        source_ids.push(copies.get(id));
      }
    } else source_ids.push(this.addSource().source_id);
    const pack = { package_id: identity('user.package'), revision: null, name: original ? `${original.name} · 独立副本` : '新建完整包',
      purpose: original?.purpose || '', prerequisites: original?.prerequisites || '', readers: [...(original?.readers || ['director', 'actor'])],
      source_ids, origin: 'personal', derived_from: original ? { package_id: original.package_id, revision: original.revision } : null };
    this.packageDrafts.set(pack.package_id, pack); this.publish(); return pack;
  }
  saveDraft(changes) {
    const sourceMap = new Map(this.effectiveSources().map(source => [source.source_id, source]));
    return {
      expected_library_revision: this.data.library_revision,
      source_changes: changes.map(change => {
        const source = sourceMap.get(change.source_key);
        if (!source) throw new Error('保存来源不属于当前工具箱。');
        return { source_id: source.source_id, expected_revision: source.pending_create ? null : source.latest_revision ?? source.revision, text: change.text,
          ...(source.pending_create ? { name: source.name, derived_from: source.derived_from, provenance: source.provenance } : {}) };
      }),
      package_changes: [...this.packageDrafts.values()].map(pack => ({ package_id: pack.package_id,
        expected_revision: pack.revision == null ? null : pack.latest_revision ?? pack.revision, ...packageFields(pack),
        ...(pack.revision == null ? { derived_from: pack.derived_from } : {}) })),
      config: { expected_revision: this.data.saved_config.revision, ...clone(this.configDraft) },
    };
  }
  async save(input) {
    let operation = this.operations.get(input.operation_id);
    if (!operation) {
      if (!this.actionsEnabled) throw Object.assign(new Error('当前连接或手札范围已变化，草稿仍保留。'), { code: 'TOOLBOX_SCOPE_CHANGED' });
      const draft = this.saveDraft(input.changes);
      operation = { type: 'save', payload: { request_id: input.operation_id, scope: clone(this.scope), ...draft },
        packageDrafts: clone([...this.packageDrafts]), configDraft: clone(this.configDraft) };
      this.operations.set(input.operation_id, operation);
    }
    const response = await this.api.save(operation.payload);
    const value = checkedToolbox({ ...this.data, ...response, schema: response.schema || 'prompt-toolbox/1', scope: this.scope });
    const returned = new Map(value.sources.map(source => [source.source_id, source]));
    for (const change of operation.payload.source_changes) {
      if (returned.get(change.source_id)?.text !== change.text || returned.get(change.source_id)?.revision == null) throw new Error('宿主保存回执中的原文或版本未确认，保留原请求。');
    }
    const oldApplied = this.data.applied_binding;
    this.data = clone({ ...value, applied_binding: response.applied_binding === undefined ? oldApplied : response.applied_binding });
    for (const [id, submitted] of operation.packageDrafts) if (same(this.packageDrafts.get(id), submitted)) this.packageDrafts.delete(id);
    for (const id of [...this.newSources.keys()]) if (returned.has(id)) this.newSources.delete(id);
    if (same(this.configDraft, operation.configDraft)) this.configDraft = configFields(value.saved_config);
    this.publish();
    return { document_revision: value.saved_config.revision, document: this.document(),
      results: operation.payload.source_changes.map(change => ({ source_key: change.source_id, status: 'saved', text: returned.get(change.source_id).text, revision: returned.get(change.source_id).revision })) };
  }
  async apply(input) {
    let operation = this.operations.get(input.operation_id);
    if (!operation) {
      if (!this.actionsEnabled) throw Object.assign(new Error('应用范围已变化，原已保存配置仍保留。'), { code: 'TOOLBOX_SCOPE_CHANGED' });
      operation = { type: 'apply', payload: { request_id: input.operation_id, scope: clone(this.scope), saved_config_revision: input.document_revision,
        expected_applied_revision: this.data.applied_binding?.applied_revision ?? null } };
      this.operations.set(input.operation_id, operation);
    }
    const response = await this.api.apply(operation.payload), binding = response.applied_binding;
    if (!binding || binding.applied_revision == null || !revisionIs(binding.config_revision, operation.payload.saved_config_revision)
      || promptScopeKey(binding.scope) !== promptScopeKey(this.scope)) throw new Error('宿主应用回执的范围或配置版本未确认，保留原请求。');
    this.data = { ...this.data, applied_binding: clone(binding), library_revision: response.library_revision ?? this.data.library_revision }; this.publish();
    return { applied_revision: binding.applied_revision, config_revision: binding.config_revision, applied_binding: binding,
      guidance_needs_review: response.guidance_needs_review, scope_label: promptScopeLabel(binding.scope) };
  }
  async preview(sources, packageIds, savedRevision = null) {
    const saved = new Map((this.data?.sources || []).map(source => [source.source_id, source]));
    const changes = sources.filter(source => !saved.has(source.source_key) || source.text !== saved.get(source.source_key).text)
      .map(source => ({ source_key: source.source_key, text: source.text }));
    const value = await this.api.preview({ scope: clone(this.scope), package_ids: packageIds,
      ...(savedRevision == null ? { draft: this.saveDraft(changes) } : { config_revision: savedRevision }) });
    if (value?.illustrative !== true || !Array.isArray(value.messages)) throw new Error('宿主未提供明确标记的装配示意。');
    return value;
  }
  history = () => this.api.history(this.scope);
  historicalConfig = revision => this.api.load(this.scope, { config_revision: revision });
  requestSnapshot = ({ attempt_id }) => attempt_id ? this.api.requestSnapshot(attempt_id, this.scope) : Promise.resolve(null);
}
