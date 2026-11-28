const checked = value => {
  if (!value || value.ok === false) throw Object.assign(new Error(value?.error?.detail || value?.detail || '本次操作未完成。'),
    { code: value?.error?.code || value?.error || 'ST_RESULT_UNKNOWN',
      registered: value?.error?.registered, model_sent: value?.error?.model_sent });
  return value;
};
const clone = value => JSON.parse(JSON.stringify(value));
const scopeKey = scope => scope ? JSON.stringify([scope.theater_id, scope.branch_id, scope.session_id]) : '';
const branchKey = scope => scope ? JSON.stringify([scope.theater_id, scope.branch_id]) : '';
const PRE_REGISTRATION_ERROR_CODES = new Set([
  'ST_MODEL_OVERRIDE_INVALID',
  'MODEL_OVERRIDE_NOT_FOUND',
  'MODEL_OVERRIDE_INVALID',
  'MODEL_OVERRIDE_UNSUPPORTED',
  'MODEL_OVERRIDE_MODEL_REQUIRED',
  'ST_DIRECTOR_NOT_CONFIGURED',
  'ST_NATIVE_PROVIDER_UNSUPPORTED',
  'ST_INPUT_REQUIRED',
  'ST_MEMORY_BUSY',
  'ST_JOB_RUNNING',
  'ST_SERVICE_CLOSING',
  'ST_REVISION_CONFLICT',
  'ST_STALE_SESSION',
  'ST_BRANCH_NOT_FOUND',
  'ST_SCOPE_REQUIRED',
  'ST_MODEL_SETTINGS_PENDING',
  'ST_REQUEST_ID_CONFLICT',
]);
const STALE_OVERRIDE_ERROR_CODES = new Set([
  'MODEL_OVERRIDE_NOT_FOUND',
  'MODEL_OVERRIDE_MODEL_REQUIRED',
  'ST_MODEL_OVERRIDE_INVALID',
]);

const running = job => ['queued', 'running', 'pending', 'accepted', 'save_pending'].includes(job?.status);
const STORAGE = 'sillytavern-extension/1';
const DIRECTORY_LIMIT = 24;
const TRANSLATION_BATCH_LIMIT = 60;
const TRANSLATION_MAX_PARAGRAPH_CHARS = 32000;
const TRANSLATION_SAFE_CHUNK_CHARS = 30000;
const VALID_TRANSLATION_MODES = new Set(['off', 'bilingual', 'zh_only']);
const normalizeTranslationMode = value => VALID_TRANSLATION_MODES.has(value) ? value : 'off';

function splitOversizeParagraph(text) {
  if (text.length <= TRANSLATION_MAX_PARAGRAPH_CHARS) return [text];
  const chunks = [];
  let cursor = 0;
  while (cursor < text.length) {
    if (text.length - cursor <= TRANSLATION_MAX_PARAGRAPH_CHARS) {
      chunks.push(text.slice(cursor));
      break;
    }
    const windowEnd = cursor + TRANSLATION_SAFE_CHUNK_CHARS;
    const slice = text.slice(cursor, windowEnd);
    let cut = Math.max(slice.lastIndexOf('\n'), slice.lastIndexOf('. '), slice.lastIndexOf('! '), slice.lastIndexOf('? '));
    if (cut < Math.floor(TRANSLATION_SAFE_CHUNK_CHARS * 0.5)) {
      cut = slice.lastIndexOf(' ');
    }
    const nextCursor = cut >= Math.floor(TRANSLATION_SAFE_CHUNK_CHARS * 0.5)
      ? cursor + cut + 1
      : windowEnd;
    chunks.push(text.slice(cursor, nextCursor));
    cursor = nextCursor;
  }
  return chunks.filter(Boolean);
}
const directoryKey = (source_id, version) => `${source_id}:${version ?? ''}`;

const normalizeDirectorModelOverride = (override, catalogModels = null) => {
  if (!override || override === 'default') return null;
  if (typeof override === 'string') {
    const options = Array.isArray(catalogModels?.options) ? catalogModels.options : [];
    const matched = options.find(opt => opt?.option_id === override);
    if (matched?.provider_id) {
      return { provider_id: String(matched.provider_id), model: matched.model ? String(matched.model) : null };
    }
    const sep = override.indexOf('::');
    if (sep > 0) {
      const provider_id = override.slice(0, sep).trim();
      const model = override.slice(sep + 2).trim();
      return provider_id ? { provider_id, model: model || null } : null;
    }
    return null;
  }
  if (typeof override === 'object') {
    if (override.option_id === 'default') return null;
    const provider_id = typeof override.provider_id === 'string' ? override.provider_id.trim() : '';
    if (!provider_id) return null;
    const model = typeof override.model === 'string' && override.model.trim() ? override.model.trim() : null;
    return { provider_id, model };
  }
  return null;
};

const normalizeLiveStream = (primary, secondary = null) => {
  const base = primary || secondary;
  if (!base || typeof base !== 'object') return null;
  const activeTool = base.active_tool !== undefined ? base.active_tool : (secondary?.active_tool ?? null);
  const traces = Array.isArray(base.tool_traces)
    ? base.tool_traces
    : (Array.isArray(secondary?.tool_traces) ? secondary.tool_traces : []);
  return {
    ...base,
    active_tool: activeTool ?? null,
    tool_traces: traces,
  };
};

export class SillyTavernController {
  constructor(api, options = {}) {
    this.api = api?.sillytavern || api;
    this.storage = options.storage === undefined ? globalThis.localStorage : options.storage;
    this.makeId = options.makeId || (() => 'st-' + crypto.randomUUID());
    this.schedule = options.setTimeout || ((...args) => globalThis.setTimeout(...args));
    this.unschedule = options.clearTimeout || (timer => globalThis.clearTimeout(timer));
    this.listeners = new Set(); this.generation = 0; this.sourceSequence = 0; this.catalogSequence = 0; this.previewSequence = 0; this.originalSequence = 0; this.applySequence = 0;
    this.directorySequences = new Map();
    this.requestDetailSequence = 0; this.requestHistorySequence = 0;
    this.translationSequence = 0; this.inFlightTranslations = new Set();
    this.translationScopeTheaterId = null; this.translationCacheScope = null;
    this.snapshot = { catalog: null, view: null, loading: false, pending: false, error: null, notice: '',
      preview: null, directory: null, directories: {}, sourceLoading: false, original: null, request: null, requestDetail: null,
      requestHistory: null, requestHistoryLoading: false, requestHistoryError: null,
      attempt: null, lastFailedJob: null, applyPreview: null, draft: '', directorDraft: '', offset: 0, limit: 20, query: '', started: false,
      importing: false, importResult: null, stSources: null,
      outline: null, outlineLoading: false, outlineRevision: null, outlineError: null,
      currentIndex: null, focusMessage: null, latestToken: 0, userProfile: this.readLocal('user-profile'),
      directorModelOverride: normalizeDirectorModelOverride(this.readLocal('director-model-override')),
      worldbookDebug: null, worldbookDebugLoading: false, worldbookDebugError: null,
      translationMode: normalizeTranslationMode(this.readLocal('st.translation.mode')),
      translations: {}, translationLoading: false, translationError: null, translationStatus: null, translationEpoch: 0 };
  }
  subscribe = listener => { this.listeners.add(listener); return () => this.listeners.delete(listener); };
  getSnapshot = () => this.snapshot;
  publish(values) { this.snapshot = { ...this.snapshot, ...values }; for (const listener of this.listeners) listener(); }
  readLocal(key) { try { return JSON.parse(this.storage?.getItem(STORAGE + ':' + key) || 'null'); } catch { return null; } }
  writeLocal(key, value) { try { if (value == null) this.storage?.removeItem(STORAGE + ':' + key); else this.storage?.setItem(STORAGE + ':' + key, JSON.stringify(value)); } catch { /* Server files own accepted inputs/results; this only retains drafts and lookup pointers. */ } }
  setDirectorModelOverride(override) {
    const normalized = normalizeDirectorModelOverride(override, this.snapshot.catalog?.director_models);
    this.writeLocal('director-model-override', normalized);
    this.publish({ directorModelOverride: normalized });
    return normalized;
  }
  saveUserProfile(profile) {
    const value = { user_name: String(profile?.user_name || '').slice(0, 200),
      persona: String(profile?.persona || '').slice(0, 8000) };
    this.writeLocal('user-profile', value);
    this.publish({ userProfile: value });
  }
  setDraft(text, director = false) {
    const key = branchKey(this.snapshot.view?.scope); if (!key) return;
    const values = { draft: director ? this.snapshot.draft : text, directorDraft: director ? text : this.snapshot.directorDraft };
    this.writeLocal('draft:' + key, values); this.publish(values);
  }
  moveDraftToDirector() {
    const key = branchKey(this.snapshot.view?.scope);
    const currentDraft = this.snapshot.draft || '';
    const existingDirector = this.snapshot.directorDraft || '';
    const nextDirector = existingDirector.trim() && currentDraft.trim()
      ? `${existingDirector.trim()}\n${currentDraft}`
      : (currentDraft || existingDirector);
    const values = { draft: '', directorDraft: nextDirector };
    if (key) this.writeLocal('draft:' + key, values);
    this.publish(values);
  }
  async start() {
    this.live = true; this.disposed = false; this.publish({ started: true, pending: false, loading: false }); await this.catalog();
    if (!this.live) return;
    if (this.snapshot.view) {
      await this.refresh();
      if (this.live && this.snapshot.translationMode !== 'off' && !this.snapshot.translationStatus) {
        void this.loadTranslationStatus(this.snapshot.view?.scope?.theater_id);
      }
      return;
    }
    const pointer = this.readLocal('current');
    if (pointer?.theater_id) await this.open(pointer.theater_id, pointer.branch_id);
    if (this.live && this.snapshot.translationMode !== 'off' && !this.snapshot.translationStatus) {
      void this.loadTranslationStatus(this.snapshot.view?.scope?.theater_id);
    }
  }
  dispose() { this.live = false; this.disposed = true; this.generation++; this.sourceSequence++; this.previewSequence++; this.translationSequence++; this.inFlightTranslations.clear(); this.unschedule(this.timer); }
  dismissError() { this.publish({ error: null }); }
  dismissTranslationError() { if (this.snapshot.translationError) this.publish({ translationError: null }); }
  retryTranslation() {
    this.publish({
      translationError: null,
      translationEpoch: (this.snapshot.translationEpoch || 0) + 1,
    });
    if (this.snapshot.translationMode !== 'off' || this.snapshot.translationStatus) {
      void this.loadTranslationStatus(this.snapshot.view?.scope?.theater_id);
    }
  }
  setTranslationMode(mode) {
    const next = normalizeTranslationMode(mode);
    this.writeLocal('st.translation.mode', next);
    if (next === 'off') {
      this.translationSequence++;
      this.inFlightTranslations.clear();
      this.publish({ translationMode: 'off', translationLoading: false, translationError: null });
      return next;
    }
    this.publish({ translationMode: next, translationError: null });
    if (!this.snapshot.translationStatus) {
      void this.loadTranslationStatus(this.snapshot.view?.scope?.theater_id);
    }
    return next;
  }
  cycleTranslationMode() {
    const cur = this.snapshot.translationMode;
    const next = cur === 'off' ? 'bilingual' : cur === 'bilingual' ? 'zh_only' : 'off';
    return this.setTranslationMode(next);
  }
  async loadTranslationStatus(theaterId = this.snapshot.view?.scope?.theater_id) {
    if (!this.api?.operate) return null;
    try {
      const res = await this.api.operate({
        operation: 'translation_status',
        ...(theaterId ? { theater_id: theaterId } : {}),
      });
      if (this.disposed || !res || res.ok === false) return null;
      const status = {
        configured: Boolean(res.configured),
        key_source: res.key_source || null,
        year_month: res.year_month || '',
        used_chars: Number(res.used_chars) || 0,
        monthly_char_limit: Number.isInteger(res.monthly_char_limit) ? res.monthly_char_limit : 450000,
        global_glossary: Array.isArray(res.global_glossary) ? res.global_glossary : [],
        theater_glossary: Array.isArray(res.theater_glossary) ? res.theater_glossary : [],
      };
      this.publish({ translationStatus: status });
      return status;
    } catch {
      return null;
    }
  }
  async saveTranslationGlossary(glossaryScope, entries, theaterId = this.snapshot.view?.scope?.theater_id) {
    if (!this.api?.operate) return null;
    const scopeKind = glossaryScope === 'theater' ? 'theater' : 'global';
    const cleanEntries = (Array.isArray(entries) ? entries : [])
      .map(row => ({
        source: String(row?.source ?? '').trim(),
        target: String(row?.target ?? '').trim(),
      }))
      .filter(row => row.source.length > 0);
    const res = checked(await this.api.operate({
      operation: 'translation_glossary_save',
      glossary_scope: scopeKind,
      ...(theaterId ? { theater_id: theaterId } : {}),
      entries: cleanEntries,
    }));
    if (this.disposed) return res;
    const prev = this.snapshot.translationStatus || {};
    const status = {
      configured: res.configured !== undefined ? Boolean(res.configured) : Boolean(prev.configured),
      key_source: res.key_source !== undefined ? res.key_source : (prev.key_source || null),
      year_month: res.year_month || prev.year_month || '',
      used_chars: res.used_chars !== undefined ? (Number(res.used_chars) || 0) : (prev.used_chars || 0),
      monthly_char_limit: Number.isInteger(res.monthly_char_limit)
        ? res.monthly_char_limit
        : (Number.isInteger(prev.monthly_char_limit) ? prev.monthly_char_limit : 450000),
      global_glossary: Array.isArray(res.global_glossary)
        ? res.global_glossary
        : (scopeKind === 'global' ? cleanEntries : (prev.global_glossary || [])),
      theater_glossary: Array.isArray(res.theater_glossary)
        ? res.theater_glossary
        : (scopeKind === 'theater' ? cleanEntries : (prev.theater_glossary || [])),
    };
    this.translationSequence++;
    this.inFlightTranslations.clear();
    this.publish({
      translationStatus: status,
      translations: {},
      translationLoading: false,
      translationError: null,
      translationEpoch: (this.snapshot.translationEpoch || 0) + 1,
    });
    return res;
  }
  async requestParagraphTranslations(texts, theaterId = this.snapshot.view?.scope?.theater_id) {
    if (!this.api?.operate || !Array.isArray(texts) || this.snapshot.translationMode === 'off') return null;
    const targetScope = theaterId || '__global__';
    if (this.translationCacheScope !== null && this.translationCacheScope !== targetScope) {
      this.translationSequence++;
      this.inFlightTranslations.clear();
      this.translationCacheScope = targetScope;
      this.publish({ translations: {}, translationLoading: false });
    } else if (this.translationCacheScope === null) {
      this.translationCacheScope = targetScope;
    }
    const scopePrefix = `${targetScope}::`;
    const cached = this.snapshot.translations || {};
    const seen = new Set();
    const pending = [];
    let hasCachedTranslation = false;
    for (const raw of texts) {
      const trimmed = typeof raw === 'string' ? raw.trim() : '';
      if (!trimmed || seen.has(trimmed)) continue;
      seen.add(trimmed);
      if (!/[A-Za-z]/.test(trimmed)) continue;
      if (Object.hasOwn(cached, trimmed)) {
        if (typeof cached[trimmed] === 'string' && cached[trimmed].trim()) {
          hasCachedTranslation = true;
        }
        continue;
      }
      if (this.inFlightTranslations.has(scopePrefix + trimmed)) continue;
      pending.push(trimmed);
    }
    if (!pending.length) {
      if (hasCachedTranslation && this.snapshot.translationError && this.inFlightTranslations.size === 0) {
        this.publish({ translationError: null });
      }
      return this.snapshot.translations;
    }
    const seq = this.translationSequence;
    for (const item of pending) this.inFlightTranslations.add(scopePrefix + item);
    this.publish({ translationLoading: true });
    const transportUnits = [];
    const multiPartAcc = new Map();
    for (const origText of pending) {
      const parts = splitOversizeParagraph(origText);
      if (parts.length > 1) {
        multiPartAcc.set(origText, new Array(parts.length));
      }
      parts.forEach((partText, partIndex) => {
        transportUnits.push({
          origText,
          partIndex,
          partCount: parts.length,
          text: partText,
        });
      });
    }
    try {
      for (let start = 0; start < transportUnits.length; start += TRANSLATION_BATCH_LIMIT) {
        if (this.disposed || seq !== this.translationSequence || this.translationCacheScope !== targetScope || this.snapshot.translationMode === 'off') break;
        const chunk = transportUnits.slice(start, start + TRANSLATION_BATCH_LIMIT);
        const items = chunk.map((unit, idx) => ({ id: `p${idx}`, text: unit.text }));
        let res;
        try {
          res = await this.api.operate({
            operation: 'translate_paragraphs',
            ...(theaterId ? { theater_id: theaterId } : {}),
            target_lang: 'zh-CN',
            items,
          });
        } catch (err) {
          if (!this.disposed && seq === this.translationSequence) {
            this.publish({
              translationError: {
                code: err?.code || 'ST_TRANSLATION_FAILED',
                detail: err?.message || '翻译请求暂未完成。',
              },
            });
          }
          break;
        }
        if (this.disposed || seq !== this.translationSequence || this.translationCacheScope !== targetScope || this.snapshot.translationMode === 'off') break;
        if (!res || res.ok === false) {
          this.publish({
            translationError: {
              code: res?.error?.code || res?.code || 'ST_TRANSLATION_FAILED',
              detail: res?.error?.detail || res?.detail || '翻译暂不可用。',
            },
          });
          break;
        }
        const merged = { ...(this.snapshot.translations || {}) };
        const map = res.translations && typeof res.translations === 'object' ? res.translations : {};
        const skippedSet = new Set(Array.isArray(res.skipped_ids) ? res.skipped_ids : []);
        chunk.forEach((unit, idx) => {
          const itemId = `p${idx}`;
          const hasStr = typeof map[itemId] === 'string';
          const isSkipped = skippedSet.has(itemId);
          if (!hasStr && !isSkipped) return;
          if (unit.partCount === 1) {
            merged[unit.origText] = hasStr ? map[itemId] : '';
          } else {
            const slots = multiPartAcc.get(unit.origText);
            if (slots) {
              slots[unit.partIndex] = hasStr ? map[itemId] : unit.text;
              if (slots.every(slot => typeof slot === 'string')) {
                merged[unit.origText] = slots.join('');
              }
            }
          }
        });
        const statusPatch = Number.isFinite(res.used_chars)
          ? {
              translationStatus: {
                configured: true,
                key_source: this.snapshot.translationStatus?.key_source || null,
                global_glossary: this.snapshot.translationStatus?.global_glossary || [],
                theater_glossary: this.snapshot.translationStatus?.theater_glossary || [],
                ...(this.snapshot.translationStatus || {}),
                used_chars: Number(res.used_chars),
                ...(Number.isInteger(res.monthly_char_limit) ? { monthly_char_limit: res.monthly_char_limit } : {}),
                ...(res.year_month ? { year_month: res.year_month } : {}),
              },
            }
          : {};
        this.publish({
          translations: merged,
          translationError: null,
          ...statusPatch,
        });
      }
      return this.snapshot.translations;
    } finally {
      for (const item of pending) this.inFlightTranslations.delete(scopePrefix + item);
      if (!this.disposed && seq === this.translationSequence) {
        this.publish({ translationLoading: this.inFlightTranslations.size > 0 });
      }
    }
  }
  dismissLastFailedJob() { this.publish({ lastFailedJob: null, error: null }); }
  clearApplyPreview() { this.applySequence++; if (this.snapshot.applyPreview) this.publish({ applyPreview: null }); }
  async catalog() {
    if (!this.api?.catalog) { this.publish({ error: '小剧场拓展尚未连接，请检查安装状态。' }); return null; }
    const sequence = ++this.catalogSequence;
    try {
      const catalog = checked(await this.api.catalog());
      if (sequence === this.catalogSequence) this.publish({ catalog }); return catalog;
    } catch (error) { if (sequence === this.catalogSequence) this.publish({ error: error.message }); return null; }
  }
  _acceptView(view, generation, { reset = false } = {}) {
    if (generation !== this.generation || !view?.scope) return false;
    if (!reset && this.snapshot.view && scopeKey(view.scope) !== scopeKey(this.snapshot.view.scope)) return false;
    if (!reset && this.snapshot.view && view.revision < this.snapshot.view.revision) return false;
    const key = branchKey(view.scope), drafts = this.readLocal('draft:' + key) || {};
    const storedAttempt = this.readLocal('request:' + key);
    const activeJob = running(view.active_job) ? view.active_job : null;
    const liveStream = normalizeLiveStream(view.active_job?.live_stream, view.live_stream);
    // The host view is authoritative: attach active_job even when local storage
    // is empty, and clear stale local pointers once the host reports none.
    const attempt = activeJob
      ? {
          ...(storedAttempt || {}),
          ...(this.snapshot.attempt?.request_id === activeJob.request_id ? this.snapshot.attempt : {}),
          ...activeJob,
          scope: view.scope,
          ...(liveStream ? { live_stream: liveStream } : {}),
          localStartedAt:
            (this.snapshot.attempt?.request_id === activeJob.request_id && this.snapshot.attempt?.localStartedAt)
            || storedAttempt?.localStartedAt
            || Date.now(),
        }
      : null;
    if (attempt) this.writeLocal('request:' + key, attempt);
    else if (storedAttempt) this.writeLocal('request:' + key, null);
    this.writeLocal('current', { theater_id: view.scope.theater_id, branch_id: view.scope.branch_id });
    const nextTheaterId = view.scope?.theater_id || null;
    const nextCacheScope = nextTheaterId || '__global__';
    const theaterChanged = (this.translationScopeTheaterId !== null && this.translationScopeTheaterId !== nextTheaterId)
      || (this.translationCacheScope !== null && this.translationCacheScope !== nextCacheScope);
    this.translationScopeTheaterId = nextTheaterId;
    this.translationCacheScope = nextCacheScope;
    if (theaterChanged) {
      this.translationSequence++;
      this.inFlightTranslations.clear();
    }
    const nextAttemptPatch = reset || attempt
      ? { attempt }
      : (!view.active_job && this.snapshot.attempt && this.snapshot.attempt.status !== 'unknown' ? { attempt: null } : {});
    this.publish({ view, loading: false, ...(Number.isInteger(view.offset) ? { offset: view.offset } : {}),
      ...(Number.isInteger(view.offset) ? { currentIndex: view.offset } : {}),
      ...nextAttemptPatch,
      ...(theaterChanged ? { translations: {}, translationLoading: false, translationEpoch: (this.snapshot.translationEpoch || 0) + 1 } : {}),
      ...(reset ? { draft: drafts.draft || '', directorDraft: drafts.directorDraft || '',
      request: null, requestDetail: null, requestHistory: null, requestHistoryLoading: false, requestHistoryError: null,
      lastFailedJob: null, applyPreview: null, outline: null, outlineRevision: null,
      outlineError: null, focusMessage: null } : {}) });
    if (theaterChanged && this.live && this.snapshot.translationMode !== 'off') {
      void this.loadTranslationStatus(nextTheaterId);
    }
    const job = activeJob || attempt;
    if (job?.request_id && !this.disposed) void this.checkRequest(job.request_id);
    if (this.live && (reset || !this.snapshot.outline || this.snapshot.outlineRevision !== view.revision)) {
      void this.loadOutline();
    }
    return true;
  }
  async create(title, options = {}) {
    const generation = ++this.generation; this.unschedule(this.timer);
    const keep = this.snapshot.view;
    const mode = options?.copy === 'full' ? 'full' : options?.copy === 'settings' ? 'settings' : 'blank';
    const note = mode === 'full' ? '已复制当前小剧场；原小剧场没有改动。'
      : mode === 'settings' ? '已新建小剧场并沿用当前设置；正文从空白开始。'
        : '小剧场已创建并保存。';
    this.publish({ loading: true, pending: false, error: null, ...(keep ? {} : { view: null, offset: 0, query: '', attempt: null }) });
    try {
      const payload = { operation: 'create', title, request_id: this.makeId() };
      if (mode !== 'blank') {
        if (!keep) throw new Error('请先打开一个要沿用的小剧场。');
        payload.copy_from = clone(keep.scope);
        payload.expected_revision = keep.revision;
        payload.copy_messages = mode === 'full';
      }
      const view = checked(await this.api.operate(payload));
      if (this._acceptView(view, generation, { reset: true })) { this.publish({ notice: note }); void this.catalog(); }
    } catch (error) { if (generation === this.generation) this.publish({ loading: false, error: error.message }); }
  }
  async open(theater_id, branch_id) {
    const generation = ++this.generation; this.unschedule(this.timer);
    this.publish({ loading: true, pending: false, error: null, view: null, offset: 0, query: '', attempt: null,
      request: null, requestDetail: null, requestHistory: null, requestHistoryLoading: false, requestHistoryError: null, applyPreview: null });
    try {
      const view = checked(await this.api.operate({ operation: 'open', theater_id, ...(branch_id ? { branch_id } : {}) }));
      if (this._acceptView(view, generation, { reset: true })) {
        const position = this.readLocal('position:' + branchKey(view.scope));
        if (position && (Number.isInteger(position.offset) || position.query)) await this.refresh(position);
      }
    } catch (error) { if (generation === this.generation) this.publish({ loading: false, error: error.message }); }
  }
  async refresh({ offset = this.snapshot.offset, query = this.snapshot.query } = {}) {
    const scope = this.snapshot.view?.scope; if (!scope || this.snapshot.loading) return;
    const generation = this.generation;
    this.followResult = false;
    this.publish({ loading: true, error: null });
    try {
      const view = checked(await this.api.operate({ operation: 'view', scope: clone(scope), offset, limit: 20, query }));
      if (this._acceptView(view, generation)) {
        this.writeLocal('position:' + branchKey(scope), { offset, query }); this.publish({ offset, query });
      } else if (generation === this.generation && scopeKey(scope) === scopeKey(this.snapshot.view?.scope)) this.publish({ loading: false });
    } catch (error) { if (generation === this.generation) this.publish({ loading: false, error: error.message }); }
  }
  async loadWorldbookDebug() {
    const scope = this.snapshot.view?.scope;
    if (!scope) return null;
    const generation = this.generation;
    this.publish({ worldbookDebug: null, worldbookDebugLoading: true, worldbookDebugError: null });
    try {
      const value = checked(await this.api.operate({ operation: 'worldbook_debug', scope: clone(scope) }));
      if (generation !== this.generation) return null;
      this.publish({ worldbookDebug: value, worldbookDebugLoading: false });
      return value;
    } catch (error) {
      if (generation === this.generation) this.publish({ worldbookDebugLoading: false, worldbookDebugError: error.message });
      return null;
    }
  }
  async loadOutline() {
    const scope = this.snapshot.view?.scope;
    if (!scope) return null;
    const generation = this.generation;
    this.publish({ outlineLoading: true, outlineError: null });
    try {
      const value = checked(await this.api.operate({ operation: 'outline', scope: clone(scope) }));
      if (generation !== this.generation || scopeKey(scope) !== scopeKey(this.snapshot.view?.scope)) return null;
      this.publish({ outline: Array.isArray(value.items) ? value.items : [],
        outlineRevision: Number.isInteger(value.revision) ? value.revision : null, outlineLoading: false });
      return value;
    } catch (error) {
      if (generation === this.generation) this.publish({ outlineLoading: false, outlineError: error.message });
      return null;
    }
  }
  async sortMessages() {
    const current = this.snapshot, view = current.view;
    if (!view || current.loading || current.pending) return null;
    const generation = this.generation;
    const anchor = (current.outline || []).find(item => item.index === current.currentIndex)?.message_id || null;
    this.publish({ pending: true, error: null });
    try {
      const value = checked(await this.api.operate({ operation: 'sort_messages', scope: clone(view.scope),
        expected_revision: view.revision, request_id: this.makeId(), offset: current.offset }));
      if (generation !== this.generation) return value;
      this._acceptView(value, generation);
      await this.loadOutline();
      if (value.sorted && anchor) {
        const item = (this.snapshot.outline || []).find(row => row.message_id === anchor);
        if (item && Number.isInteger(item.index)) await this.jumpTo(item.index);
      }
      this.publish({ pending: false, notice: value.sorted ? '已按原始行号整理；正文没有删除。' : '已经是原始行号顺序，无需整理。' });
      return value;
    } catch (error) {
      if (generation === this.generation) this.publish({ pending: false, error: error.message });
      return null;
    }
  }
  setCurrentIndex(index) {
    if (!Number.isInteger(index) || index === this.snapshot.currentIndex) return;
    this.publish({ currentIndex: index });
  }
  async jumpTo(index) {
    if (!Number.isInteger(index)) return;
    const item = (this.snapshot.outline || []).find(row => row.index === index);
    this.publish({ focusMessage: item?.message_id || null });
    // A first open may still be restoring its page; queue behind it instead
    // of silently dropping the click.
    for (let step = 0; step < 40 && this.snapshot.loading; step += 1) {
      await new Promise(resolve => this.schedule(resolve, 100));
    }
    if (this.snapshot.loading) return;
    await this.refresh({ offset: Math.max(0, index - 2), query: '' });
  }
  clearFocus() { if (this.snapshot.focusMessage) this.publish({ focusMessage: null }); }
  async latest() {
    const total = this.snapshot.view?.message_total || 0;
    if (!total) return;
    this.publish({ latestToken: (this.snapshot.latestToken || 0) + 1 });
    await this.refresh({ offset: Math.max(0, total - 20), query: '' });
  }
  readScroll() {
    const key = branchKey(this.snapshot.view?.scope);
    return key ? this.readLocal('scroll:' + key) : null;
  }
  writeScroll(value) {
    const key = branchKey(this.snapshot.view?.scope);
    if (key) this.writeLocal('scroll:' + key, value);
  }
  async chooseFile(kind, source_id) {
    if (this.snapshot.pending) return;
    const sequence = ++this.previewSequence; this.publish({ sourceLoading: true, error: null, preview: null });
    try {
      const value = checked(await this.api.chooseFile({ kind, ...(source_id ? { source_id } : {}) }));
      if (sequence !== this.previewSequence) return;
      this.publish({ sourceLoading: false, ...(value.cancelled ? { notice: '已取消文件选择。' } : { preview: value, notice: '仅预览，原件尚未保存或采用。' }) });
    } catch (error) { if (sequence === this.previewSequence) this.publish({ sourceLoading: false, error: error.message }); }
  }
  closePreview() { if (!this.snapshot.pending) { this.previewSequence++; this.publish({ preview: null }); } }
  async savePreview() {
    const preview = this.snapshot.preview; if (!preview?.preview_id || this.snapshot.pending) return;
    const sequence = this.previewSequence; this.publish({ pending: true, error: null });
    try {
      const result = checked(await this.api.operate({ operation: 'save', preview_id: preview.preview_id, request_id: this.makeId() }));
      if (sequence === this.previewSequence) this.publish({ pending: false, preview: null, notice: result.reused ? '同版原件已复用；当前采用版本保持。' : '原件已保存，尚未采用。' });
      void this.catalog();
    } catch (error) { if (sequence === this.previewSequence) this.publish({ pending: false, error: error.message }); }
  }
  _publishDirectory(key, entry) {
    const entries = Object.entries(this.snapshot.directories).filter(([item]) => item !== key);
    entries.push([key, entry]);
    this.publish({ directories: Object.fromEntries(entries.slice(-DIRECTORY_LIMIT)) });
  }
  async loadDirectory(source_id, version, { force = false } = {}) {
    if (!source_id) return null;
    const key = directoryKey(source_id, version), existing = this.snapshot.directories[key];
    if (!force && existing?.status === 'ready' && existing.data) return existing.data;
    const sequence = (this.directorySequences.get(key) || 0) + 1;
    this.directorySequences.set(key, sequence);
    this._publishDirectory(key, { status: 'loading', data: existing?.data || null, error: null });
    try {
      const value = checked(await this.api.operate({ operation: 'read', source_id, version, metadata_only: true }));
      if (this.directorySequences.get(key) !== sequence) return null;
      this._publishDirectory(key, { status: 'ready', data: value, error: null });
      return value;
    } catch (error) {
      if (this.directorySequences.get(key) !== sequence) return null;
      this._publishDirectory(key, { status: 'error', data: null, error: error.message });
      this.publish({ error: error.message });
      return null;
    }
  }
  async savePresetCopy({ source_id, base_version, entries }) {
    const current = this.snapshot;
    if (!source_id || current.pending) return null;
    this.publish({ pending: true, error: null });
    try {
      const value = checked(await this.api.operate({ operation: 'preset_edit', source_id, base_version,
        entries: clone(entries), request_id: this.makeId() }));
      if (value.source) await this.loadDirectory(value.source.source_id, value.source.version, { force: true });
      this.publish({ pending: false, notice: `预设已另存为 v${value.version ?? value.source?.version ?? ''}；原版本保留。` });
      void this.catalog();
      return value;
    } catch (error) {
      this.publish({ pending: false, error: error.message });
      return null;
    }
  }
  async directory(source_id, version) {
    const sequence = ++this.sourceSequence;
    this.publish({ sourceLoading: true, error: null, directory: null, original: null });
    const value = await this.loadDirectory(source_id, version);
    if (sequence !== this.sourceSequence) return;
    this.publish({ sourceLoading: false, ...(value ? { directory: value } : {}) });
  }
  async importFile(kind, source_id, st_id) {
    if (this.snapshot.pending || this.snapshot.importing) return null;
    const sequence = ++this.previewSequence;
    this.publish({ importing: true, error: null, importResult: null, notice: '' });
    try {
      const preview = checked(await this.api.chooseFile({ kind,
        ...(source_id ? { source_id } : {}), ...(st_id ? { st_id } : {}) }));
      if (sequence !== this.previewSequence) return null;
      if (preview.cancelled) { this.publish({ importing: false, notice: '已取消导入。' }); return null; }
      const saved = checked(await this.api.operate({ operation: 'save', preview_id: preview.preview_id, request_id: this.makeId() }));
      if (sequence !== this.previewSequence) return null;
      const source = saved.source || null;
      const result = { status: 'saved', kind: preview.kind || kind, filename: source?.filename || '',
        source, summary: preview.summary || {}, diff: preview.diff || null, issues: preview.issues || [],
        requiresSelection: preview.requires_selection === true, reused: saved.reused === true,
        records: preview.records || [], memory_pages: preview.memory_pages || [] };
      if (source?.source_id) this._publishDirectory(directoryKey(source.source_id, source.version),
        { status: 'ready', data: { source, records: result.records, memory_pages: result.memory_pages }, error: null });
      this.publish({ importing: false, importResult: result,
        notice: saved.reused ? '这份文件以前存过，已直接复用原文件。' : '文件已保存，还没用到故事里。' });
      void this.catalog();
      return result;
    } catch (error) {
      if (sequence !== this.previewSequence) return null;
      this.publish({ importing: false, importResult: { status: 'error', kind, message: error.message }, error: null });
      return null;
    }
  }
  dismissImportResult() { this.publish({ importResult: null }); }
  setSpeechScript(enabled) { return this.write('speech_script', { enabled: enabled === true }); }
  async listStSources() {
    if (!this.api?.stSources) { this.publish({ stSources: { ok: false, error: { code: 'ST_BRIDGE', detail: '这个入口没有连接酒馆目录扫描。' }, groups: {} } }); return null; }
    const value = await this.api.stSources();
    this.publish({ stSources: value });
    return value;
  }
  async chooseStRoot() {
    if (!this.api?.stRoot) return null;
    const value = await this.api.stRoot();
    if (value && !value.cancelled) this.publish({ stSources: value });
    return value;
  }
  async readOriginal(source_id, version, record_id, page_id) {
    const sequence = this.sourceSequence, originalSequence = ++this.originalSequence;
    try {
      const value = checked(await this.api.operate({ operation: 'read', source_id, version,
        ...(record_id ? { record_id } : {}), ...(page_id ? { page_id } : {}) }));
      if (sequence === this.sourceSequence && originalSequence === this.originalSequence) this.publish({ original: value });
    } catch (error) { if (sequence === this.sourceSequence && originalSequence === this.originalSequence) this.publish({ error: error.message }); }
  }
  closeOriginal() { this.originalSequence++; this.publish({ original: null }); }
  async write(operation, fields = {}) {
    const current = this.snapshot, scope = current.view?.scope;
    if (!scope || current.loading || current.pending || current.attempt || running(current.view.active_job)) return null;
    const generation = this.generation; this.publish({ pending: true, error: null });
    try {
      const value = checked(await this.api.operate({ operation, scope: clone(scope), expected_revision: current.view.revision,
        request_id: this.makeId(), ...clone(fields) }));
      if (generation !== this.generation) return value;
      if (operation === 'branch') {
        this.generation++; this._acceptView(value, this.generation, { reset: true });
      } else this._acceptView(value, generation);
      this.publish({ pending: false, applyPreview: null, notice: '本小剧场已保存；后续请求采用当前设置。' });
      void this.catalog(); return value;
    } catch (error) { if (generation === this.generation) this.publish({ pending: false, error: error.message }); return null; }
  }
  async branchAt(message_id) {
    const current = this.snapshot, view = current.view;
    if (!view || !message_id || current.loading || current.pending || current.attempt || running(view.active_job)) return null;
    const item = (current.outline || []).find(row => row.message_id === message_id);
    const title = item && Number.isInteger(item.index) ? `从第 ${item.index + 1} 条分支` : '从这条消息分支';
    const value = await this.write('branch', { title, through_message_id: message_id });
    if (value) this.publish({ notice: '已从这条消息另开分支；原分支和后面的正文都还在。' });
    return value;
  }
  async deleteBranch() {
    const current = this.snapshot, view = current.view;
    if (!view || current.loading || current.pending || current.attempt || running(view.active_job)
        || (view.branches || []).length <= 1) return null;
    const generation = this.generation, scope = clone(view.scope), key = branchKey(scope);
    this.unschedule(this.timer);
    this.publish({ pending: true, error: null });
    try {
      const value = checked(await this.api.operate({ operation: 'delete_branch', scope,
        expected_revision: view.revision, request_id: this.makeId() }));
      if (generation !== this.generation) return value;
      this.writeLocal('draft:' + key, null);
      this.writeLocal('position:' + key, null);
      this.writeLocal('request:' + key, null);
      const next = ++this.generation;
      if (!this._acceptView(value, next, { reset: true })) {
        this.publish({ pending: false, error: '分支已删除，但页面没有切过去；请重新打开另一个分支。' });
        return value;
      }
      this.publish({ pending: false, notice: `已删除分支「${value.deleted_branch_title || view.branch_title || '原分支'}」；已切到「${value.branch_title || '其他分支'}」。` });
      void this.catalog();
      return value;
    } catch (error) {
      if (generation === this.generation) this.publish({ pending: false, error: error.message });
      return null;
    }
  }
  async reroll(reply_message_id) {
    const current = this.snapshot, view = current.view;
    if (!view || !reply_message_id || current.loading || current.pending || current.attempt || running(view.active_job)) return null;
    const generation = this.generation, request_id = this.makeId(), scope = clone(view.scope);
    const payload = { operation: 'reroll', scope, expected_revision: view.revision,
      request_id, reply_message_id };
    const known = new Set(['ST_REVISION_CONFLICT', 'ST_JOB_RUNNING', 'ST_REROLL_NOT_AVAILABLE',
      'ST_MODEL_SETTINGS_PENDING', 'ST_SERVICE_CLOSING', 'ST_OPERATION_NOT_ALLOWED', 'ST_REQUEST_ID_CONFLICT']);
    this.followResult = true;
    this.publish({ pending: true, error: null, notice: '正在另存旧版并生成新回复…' });
    try {
      let value;
      try { value = checked(await this.api.operate(payload)); }
      catch (error) {
        // A lost response may still have committed the child branch; replaying the
        // identical request is idempotent and returns the stored view.
        if (known.has(error.code)) throw error;
        value = checked(await this.api.operate(payload));
      }
      const job = value.job || value.active_job || { request_id, operation: 'reroll', status: 'queued', scope: value.scope || scope };
      this.writeLocal('request:' + branchKey(value.scope), { ...job, scope: value.scope });
      const next = ++this.generation;
      if (!this._acceptView(value, next, { reset: true })) {
        this.publish({ pending: false, error: '新分支已经保存，但页面没有切换过来；请刷新后查看分支列表。' });
        return value;
      }
      this.publish({ pending: false, notice: '旧版已留在原分支；正在生成新版本。' });
      void this.catalog();
      void this.checkRequest(job.request_id || request_id);
      return value;
    } catch (error) {
      this.followResult = false;
      if (generation === this.generation) this.publish({ pending: false, error: error.message,
        notice: '本次重 Roll 尚未确认；请查看分支列表，原分支和旧回复都还在。' });
      return null;
    }
  }
  async previewArrangement(arrangement, director_request_id = null) {
    const current = this.snapshot; if (!current.view || current.pending) return null;
    const generation = this.generation, sequence = ++this.applySequence; this.publish({ pending: true, error: null, applyPreview: null });
    try {
      const value = checked(await this.api.operate({ operation: director_request_id ? 'adopt_arrangement' : 'apply', scope: clone(current.view.scope),
        expected_revision: current.view.revision, request_id: this.makeId(),
        ...(director_request_id ? { director_request_id } : { arrangement: clone(arrangement) }), preview_only: true }));
      if (generation === this.generation && sequence !== this.applySequence) { this.publish({ pending: false }); return null; }
      if (generation !== this.generation) return null;
      const entry = { response: value.preview, operation: director_request_id ? 'adopt_arrangement' : 'apply',
        arrangement: clone(arrangement), director_request_id, revision: current.view.revision, scopeKey: scopeKey(current.view.scope) };
      this.publish({ pending: false, applyPreview: entry });
      return entry;
    } catch (error) { if (generation === this.generation) this.publish({ pending: false, error: error.message }); return null; }
  }
  async adoptArrangement(arrangement) {
    const current = this.snapshot;
    if (!current.view || current.loading || current.pending) return { status: 'blocked' };
    const preview = await this.previewArrangement(arrangement);
    if (!preview) return { status: 'failed' };
    const unsupported = (preview.response?.unsupported || []).filter(item => item.severity !== 'info');
    if (unsupported.length) return { status: 'needs-acknowledgement', unsupported };
    const applied = await this.applyArrangement([]);
    return applied ? { status: 'applied' } : { status: 'failed' };
  }
  async previewSelection(selection) {
    const current = this.snapshot; if (!current.view || current.pending) return null;
    const generation = this.generation, sequence = ++this.applySequence; this.publish({ pending: true, error: null, applyPreview: null });
    try {
      const value = checked(await this.api.operate({ operation: 'adopt', scope: clone(current.view.scope),
        expected_revision: current.view.revision, request_id: this.makeId(), selection: clone(selection), preview_only: true }));
      if (generation === this.generation && sequence !== this.applySequence) { this.publish({ pending: false }); return null; }
      if (generation !== this.generation) return null;
      const entry = { response: value.preview, operation: 'adopt', selection: clone(selection),
        selectionKey: JSON.stringify(selection), revision: current.view.revision, scopeKey: scopeKey(current.view.scope) };
      this.publish({ pending: false, applyPreview: entry });
      return entry;
    } catch (error) { if (generation === this.generation) this.publish({ pending: false, error: error.message }); return null; }
  }
  async adoptSelection(selection) {
    const current = this.snapshot;
    if (!current.view || current.loading || current.pending || current.attempt || running(current.view.active_job)) {
      if (current.view && (current.attempt || running(current.view.active_job))) {
        this.publish({ error: '当前有生成或请求正在进行，请等待完成后再保存。' });
      }
      return { status: 'blocked' };
    }
    const alreadyAcked = new Set(
      (current.view.warnings || [])
        .filter(w => w && w.severity !== 'info' && w.code)
        .map(w => w.code),
    );
    const preview = await this.previewSelection(selection);
    if (!preview) {
      if (!this.snapshot.error) {
        this.publish({ error: '保存预览在发送前已被新操作打断，请再试一次。' });
      }
      return { status: 'failed' };
    }
    const unsupported = (preview.response?.unsupported || []).filter(item => item && item.severity !== 'info');
    const hasUncoded = unsupported.some(item => !item.code);
    const unsupportedCodes = [...new Set(unsupported.map(item => item.code).filter(Boolean))];
    const newCodes = unsupportedCodes.filter(code => !alreadyAcked.has(code));
    if (!hasUncoded && newCodes.length === 0) {
      const applied = await this.applyArrangement(unsupportedCodes);
      if (!applied) return { status: 'failed' };
      if (unsupportedCodes.length > 0) {
        this.publish({ notice: `本小剧场已保存；沿用已确认的 ${unsupportedCodes.length} 类提醒。` });
      }
      return { status: 'applied' };
    }
    return { status: 'needs-acknowledgement', unsupported };
  }
  async applyArrangement(acknowledged_unsupported = []) {
    const preview = this.snapshot.applyPreview, view = this.snapshot.view;
    if (!preview || !view || preview.revision !== view.revision || preview.scopeKey !== scopeKey(view.scope)) {
      this.publish({ error: '本小剧场已有变化，请重新预览编排。', applyPreview: null }); return;
    }
    return this.write(preview.operation || 'apply', {
      ...(preview.director_request_id ? { director_request_id: preview.director_request_id }
        : preview.operation === 'adopt' ? { selection: preview.selection } : { arrangement: preview.arrangement }),
      acknowledged_unsupported });
  }
  async submit(director = false) {
    const current = this.snapshot, view = current.view, text = director ? current.directorDraft : current.draft;
    if (!view || !text.trim() || current.pending || current.attempt || running(view.active_job)) return;
    const generation = this.generation, request_id = this.makeId(), scope = clone(view.scope);
    const modelOverride = director ? normalizeDirectorModelOverride(current.directorModelOverride, current.catalog?.director_models) : null;
    this.followResult = !director;
    const attempt = { request_id, scope, operation: director ? 'discuss' : 'send', status: 'unknown', localStartedAt: Date.now() };
    this.writeLocal('request:' + branchKey(scope), attempt);
    this.publish({ pending: true, attempt, error: null, lastFailedJob: null, request: null, requestDetail: null });
    try {
      const value = checked(await this.api.operate({ operation: attempt.operation, scope,
        expected_revision: view.revision, request_id, text,
        ...(modelOverride ? { model_override: clone(modelOverride) } : {}) }));
      if (generation !== this.generation || scopeKey(scope) !== scopeKey(this.snapshot.view?.scope)) return;
      const job = { ...attempt, ...value.job, localStartedAt: attempt.localStartedAt };
      this.writeLocal('request:' + branchKey(scope), job);
      if ((director ? this.snapshot.directorDraft : this.snapshot.draft) === text) this.setDraft('', director);
      const curView = this.snapshot.view;
      const nextView = { ...curView, revision: value.revision ?? curView.revision, active_job: job };
      if (director) {
        const existing = Array.isArray(curView.director_messages) ? curView.director_messages : [];
        const userMsgId = value.user_message_id || value.message?.message_id || `optimistic-dir-${request_id}`;
        const already = existing.some(msg => (msg.message_id && msg.message_id === userMsgId)
          || (msg.request_id && msg.request_id === request_id && msg.role === 'user'));
        if (!already) {
          nextView.director_messages = [
            ...existing,
            { message_id: userMsgId, role: 'user', text, request_id, optimistic: true, ...(value.message || {}) },
          ];
        }
      } else {
        const existing = Array.isArray(curView.messages) ? curView.messages : [];
        const userMsgId = value.user_message_id || value.message?.message_id || `optimistic-msg-${request_id}`;
        const already = existing.some(msg => (msg.message_id && msg.message_id === userMsgId)
          || (msg.request_id && msg.request_id === request_id && msg.role === 'user'));
        if (!already) {
          nextView.messages = [
            ...existing,
            {
              message_id: userMsgId,
              role: 'user',
              origin: 'user',
              name: curView.selection?.mapping?.user_name || undefined,
              text,
              request_id,
              optimistic: true,
              ...(value.message || {}),
            },
          ];
          if (Number.isInteger(curView.message_total)) nextView.message_total = curView.message_total + 1;
        }
      }
      this.publish({
        pending: false,
        attempt: job,
        view: nextView,
        ...(director ? {} : { latestToken: (this.snapshot.latestToken || 0) + 1 }),
        notice: '已登记本次请求，正在等待真实结果。',
      });
      void this.checkRequest(request_id);
    } catch (error) {
      if (generation === this.generation) {
        const unregistered = (error.registered === false && error.model_sent === false)
          || PRE_REGISTRATION_ERROR_CODES.has(error.code);
        if (unregistered) {
          this.writeLocal('request:' + branchKey(scope), null);
          const extraPatch = (director && STALE_OVERRIDE_ERROR_CODES.has(error.code))
            ? (() => {
              this.writeLocal('director-model-override', null);
              return { directorModelOverride: null };
            })()
            : {};
          this.publish({ pending: false, attempt: null, error: error.message, ...extraPatch,
            notice: '输入尚未登记，没有调用模型；草稿保留，可稍后重新发送。' });
        } else this.publish({ pending: false, error: error.message,
          notice: '本次结果尚未确认；请查询原请求，草稿仍保留。' });
      }
    }
  }
  async setMemoryInterval(interval) {
    const current = this.snapshot, view = current.view;
    if (!view || current.loading || current.pending) return null;
    const generation = this.generation;
    this.publish({ pending: true, error: null });
    try {
      const value = checked(await this.api.operate({ operation: 'memory_config', scope: clone(view.scope),
        request_id: this.makeId(), expected_revision: view.revision, interval }));
      if (this._acceptView(value, generation)) this.publish({ pending: false, notice: `记忆整理间隔改为每 ${interval} 条正文。` });
      return value;
    } catch (error) {
      if (generation === this.generation) this.publish({ pending: false, error: error.message });
      return null;
    }
  }

  async editMemoryPage(page_id, title, text) {
    const current = this.snapshot, view = current.view;
    if (!view || current.loading || current.pending) return null;
    const generation = this.generation;
    this.publish({ pending: true, error: null });
    try {
      const value = checked(await this.api.operate({ operation: 'memory_edit', scope: clone(view.scope),
        request_id: this.makeId(), expected_revision: view.revision, page_id, title, text }));
      if (this._acceptView(value, generation)) this.publish({ pending: false, notice: '记忆页已保存。' });
      return value;
    } catch (error) {
      if (generation === this.generation) this.publish({ pending: false, error: error.message });
      return null;
    }
  }

  async deleteMemoryPage(page_id) {
    const current = this.snapshot, view = current.view;
    if (!view || current.loading || current.pending) return null;
    const generation = this.generation;
    this.publish({ pending: true, error: null });
    try {
      const value = checked(await this.api.operate({ operation: 'memory_delete', scope: clone(view.scope),
        request_id: this.makeId(), expected_revision: view.revision, page_id }));
      if (this._acceptView(value, generation)) this.publish({ pending: false, notice: '记忆页已删除；向量索引已同步。' });
      return value;
    } catch (error) {
      if (generation === this.generation) this.publish({ pending: false, error: error.message });
      return null;
    }
  }

  async rebuildMemory() {
    const current = this.snapshot, view = current.view;
    if (!view || current.loading || current.pending) return null;
    const generation = this.generation;
    this.publish({ pending: true, error: null });
    try {
      const value = checked(await this.api.operate({ operation: 'memory_rebuild', scope: clone(view.scope),
        request_id: this.makeId(), expected_revision: view.revision, offset: this.snapshot.offset, limit: 20 }));
      if (this._acceptView(value, generation)) this.publish({ pending: false, notice: '正在从头整理记忆；会分页调用记忆模型。' });
      return value;
    } catch (error) {
      if (generation === this.generation) this.publish({ pending: false, error: error.message });
      return null;
    }
  }

  async extractMemory() {
    const current = this.snapshot, view = current.view;
    if (!view || current.loading || current.pending) return null;
    const generation = this.generation, request_id = this.makeId();
    this.publish({ pending: true, error: null });
    try {
      const value = checked(await this.api.operate({ operation: 'memory_extract', scope: clone(view.scope),
        expected_revision: view.revision, request_id, offset: this.snapshot.offset, limit: 20 }));
      if (this._acceptView(value, generation)) this.publish({ pending: false, notice: '正在整理最近一段记忆；完成后点刷新状态。' });
      return value;
    } catch (error) {
      if (generation === this.generation) this.publish({ pending: false, error: error.message });
      return null;
    }
  }

  async acceptPartial(request_id) {
    const current = this.snapshot, view = current.view;
    if (!view || current.loading || current.pending || !request_id) return null;
    const generation = this.generation;
    this.publish({ pending: true, error: null });
    try {
      const value = checked(await this.api.operate({ operation: 'accept_partial', scope: clone(view.scope),
        request_id, offset: this.snapshot.offset, limit: 20 }));
      if (generation !== this.generation) return value;
      if (value?.scope) this._acceptView(value, generation);
      else await this.refresh();
      this.publish({ pending: false, lastFailedJob: null, notice: '已把这次收到的部分回复保存为未完成正文。' });
      if (this.live) void this.checkRequest(request_id, { detail: true, suppressFailure: true });
      return value;
    } catch (error) {
      if (generation === this.generation) this.publish({ pending: false, error: error.message });
      return null;
    }
  }

  async cancelRequest(request_id = this.snapshot.attempt?.request_id || this.snapshot.view?.active_job?.request_id) {
    const current = this.snapshot, view = current.view;
    if (!view || !request_id) return null;
    const generation = this.generation;
    this.publish({ error: null, notice: '正在请求停止生成…' });
    try {
      const value = checked(await this.api.operate({ operation: 'cancel_request', scope: clone(view.scope), request_id }));
      if (generation !== this.generation) return value;
      const job = value?.job || null;
      if (job && !running(job)) {
        if (['succeeded', 'completed'].includes(job.status) || value.cancelled === false) {
          this.publish({ notice: '生成已在停止前完成，正在载入结果…' });
          if (this.live) void this.checkRequest(request_id);
          return value;
        }
        const op = job.operation || this.snapshot.attempt?.operation || 'send';
        const allowPartial = op !== 'discuss';
        const key = branchKey(view.scope);
        const prevStreamChars = this.snapshot.attempt?.request_id === request_id ? (this.snapshot.attempt?.live_stream?.char_count || 0) : 0;
        const partialCharCount = allowPartial ? Math.max(
          Number(value.partial_char_count ?? job.partial_char_count ?? value.live_stream?.char_count ?? job.live_stream?.char_count ?? 0) || 0,
          prevStreamChars,
        ) : 0;
        const hasPartial = allowPartial && Boolean(value.partial || job.partial || partialCharCount > 0);
        const errMsg = job.error?.detail || (hasPartial ? `生成已停止，已收到 ${partialCharCount} 字局部正文。` : '生成已停止。');
        this.writeLocal('request:' + key, null);
        this.publish({
          attempt: null,
          view: {
            ...this.snapshot.view,
            revision: value.revision ?? this.snapshot.view.revision,
            active_job: null,
          },
          lastFailedJob: {
            request_id,
            operation: op,
            status: job.status,
            error: job.error || null,
            errorMessage: errMsg,
            partial: hasPartial,
            has_partial: hasPartial,
            partial_char_count: partialCharCount,
            live_stream: value.live_stream || job.live_stream || this.snapshot.attempt?.live_stream || null,
            hint: hasPartial ? `已生成 ${partialCharCount} 字局部正文，可点击「保留已生成的正文」或重试。` : '原输入已保留，可点击「重试」。',
          },
          error: errMsg,
          notice: '生成已停止。',
        });
      } else if (this.live) {
        void this.checkRequest(request_id);
      }
      return value;
    } catch (error) {
      if (generation === this.generation) {
        if (error.code === 'ST_REQUEST_NOT_FOUND' && this.snapshot.attempt?.request_id === request_id) {
          this.writeLocal('request:' + branchKey(view.scope), null);
          this.publish({ attempt: null, error: error.message, notice: '原请求未登记，已取消等待；草稿保留，可重新发送。' });
        } else {
          this.publish({ error: error.message });
        }
      }
      return null;
    }
  }

  async adoptDirectorCandidate(director_request_id, { persistDefaults = false } = {}) {
    const current = this.snapshot, view = current.view;
    if (!view || !director_request_id || current.loading || current.pending || current.attempt || running(view.active_job)) return null;
    const generation = this.generation;
    this.publish({ pending: true, error: null });
    try {
      const value = checked(await this.api.operate({
        operation: 'adopt_arrangement',
        scope: clone(view.scope),
        expected_revision: view.revision,
        request_id: this.makeId(),
        director_request_id,
        acknowledge_all: true,
        persist_defaults: Boolean(persistDefaults),
      }));
      if (generation !== this.generation) return value;
      if (value?.scope) this._acceptView(value, generation);
      else if (value?.view?.scope) this._acceptView(value.view, generation);
      else await this.refresh();
      this.publish({
        pending: false,
        applyPreview: null,
        notice: persistDefaults ? '已将导演建议应用到本剧场，并存为全局默认。' : '已将导演建议应用到本剧场。',
      });
      if (this.api?.catalog) void this.catalog();
      return value;
    } catch (error) {
      if (generation === this.generation) this.publish({ pending: false, error: error.message });
      return null;
    }
  }

  async saveSourceDefaults(payload = {}) {
    const current = this.snapshot;
    if (!payload?.source_id || current.pending) return null;
    const generation = this.generation;
    this.publish({ pending: true, error: null });
    try {
      const value = checked(await this.api.operate({
        operation: 'save_source_defaults',
        ...(current.view?.scope ? { scope: clone(current.view.scope) } : {}),
        request_id: this.makeId(),
        ...clone(payload),
      }));
      if (generation !== this.generation) return value;
      this.publish({ pending: false, notice: '已存为该资料的全局默认设置。' });
      if (this.api?.catalog) void this.catalog();
      return value;
    } catch (error) {
      if (generation === this.generation) this.publish({ pending: false, error: error.message });
      return null;
    }
  }

  async retryUnsent(source_request_id) {
    const current = this.snapshot, view = current.view;
    if (!view || !source_request_id || current.loading || current.pending) return null;
    const generation = this.generation, request_id = this.makeId();
    const operation = current.lastFailedJob?.operation || 'send';
    this.followResult = operation !== 'discuss';
    this.publish({ pending: true, error: null });
    try {
      const value = checked(await this.api.operate({ operation: 'retry_unsent', scope: clone(view.scope),
        expected_revision: view.revision, request_id, source_request_id }));
      if (generation !== this.generation) return value;
      const job = {
        request_id: value.job?.request_id || source_request_id,
        operation: value.job?.operation || operation,
        status: value.job?.status || 'queued',
        scope: clone(view.scope),
        localStartedAt: Date.now(),
        ...(value.job || {}),
      };
      this.writeLocal('request:' + branchKey(view.scope), job);
      this.publish({
        pending: false,
        lastFailedJob: null,
        attempt: job,
        view: { ...this.snapshot.view, active_job: job },
        notice: '已重新排队；这次不会新增一条输入。',
      });
      void this.checkRequest(job.request_id);
      return value;
    } catch (error) {
      if (generation === this.generation) this.publish({ pending: false, error: error.message });
      return null;
    }
  }

  async loadRequestHistory(offset = 0) {
    const view = this.snapshot.view; if (!view) return null;
    const generation = this.generation, key = branchKey(view.scope), sequence = ++this.requestHistorySequence;
    this.publish({ requestHistoryLoading: true, requestHistoryError: null });
    try {
      const value = checked(await this.api.operate({ operation: 'requests', scope: clone(view.scope), offset, limit: 20 }));
      if (generation !== this.generation || sequence !== this.requestHistorySequence || key !== branchKey(this.snapshot.view?.scope)) return null;
      this.publish({ requestHistory: value, requestHistoryLoading: false });
      return value;
    } catch (error) {
      if (generation === this.generation && sequence === this.requestHistorySequence)
        this.publish({ requestHistoryLoading: false, requestHistoryError: error.message });
      return null;
    }
  }

  async loadRequestDetails(request_id) {
    const view = this.snapshot.view; if (!view || !request_id) return null;
    const generation = this.generation, key = branchKey(view.scope), sequence = ++this.requestDetailSequence;
    if (this.snapshot.requestDetail?.job?.request_id !== request_id) this.publish({ requestDetail: null });
    try {
      const value = checked(await this.api.operate({ operation: 'request', scope: clone(view.scope), request_id }));
      if (generation !== this.generation || sequence !== this.requestDetailSequence
          || key !== branchKey(this.snapshot.view?.scope) || key !== branchKey(value.scope)) return null;
      this.publish({ requestDetail: value });
      return value;
    } catch (error) {
      if (generation === this.generation && key === branchKey(this.snapshot.view?.scope)) this.publish({ error: error.message });
      return null;
    }
  }

  async checkRequest(request_id = this.snapshot.attempt?.request_id, { detail = false, suppressFailure = false } = {}) {
    const view = this.snapshot.view; if (!view || !request_id) return;
    this.unschedule(this.timer); const generation = this.generation, key = branchKey(view.scope);
    try {
      const value = checked(await this.api.operate({ operation: 'request', scope: clone(view.scope), request_id, summary_only: true }));
      // A resumed queued job can still carry its old session_id. The host
      // already validates that the theater/branch match; do not let a stale
      // session make the client ignore a completed result.
      if (generation !== this.generation || key !== branchKey(this.snapshot.view?.scope)) return;
      if (value.scope && key !== branchKey(value.scope)) return;
      const job = value.job || {}, active = running(job);
      const liveStream = normalizeLiveStream(value.live_stream, job.live_stream);
      const currentRequest = this.snapshot.attempt?.request_id || this.snapshot.view.active_job?.request_id;
      const matching = !currentRequest || currentRequest === request_id;
      const prevStreamChars = this.snapshot.attempt?.request_id === request_id ? (this.snapshot.attempt?.live_stream?.char_count || 0) : 0;
      const nextAttempt = active
        ? {
            ...(this.snapshot.attempt?.request_id === request_id ? this.snapshot.attempt : {}),
            ...job,
            scope: view.scope,
            ...(liveStream ? { live_stream: liveStream } : {}),
            localStartedAt:
              (this.snapshot.attempt?.request_id === request_id && this.snapshot.attempt?.localStartedAt)
              || Date.now(),
          }
        : null;
      const isFailedOrInterrupted = !active && ['failed', 'interrupted', 'cancelled'].includes(job.status);
      let failedUpdate = {};
      if (matching && isFailedOrInterrupted && !suppressFailure && !job.partial_accepted && !value.partial_accepted) {
        const op = job.operation || this.snapshot.attempt?.operation || 'send';
        const allowPartial = op !== 'discuss';
        const partialText = typeof value.result?.raw_text === 'string' ? value.result.raw_text : '';
        const partialCharCount = allowPartial ? Math.max(
          Number(value.partial_char_count ?? job.partial_char_count ?? 0) || 0,
          Number(liveStream?.char_count ?? 0) || 0,
          partialText.trim().length,
          prevStreamChars,
        ) : 0;
        const hasPartial = allowPartial && Boolean(value.partial || job.partial || value.has_partial || job.has_partial || partialCharCount > 0);
        const errObj = job.error || value.error || null;
        const errMsg = errObj?.detail === 'RemoteProtocolError'
          ? '模型连接被远端提前断开，没有收到完整回复。'
          : errObj?.detail || errObj?.message || (job.status === 'interrupted' || job.status === 'cancelled'
            ? (hasPartial ? `生成已停止，已收到 ${partialCharCount} 字局部正文。` : '生成已停止。')
            : '本次生成没有完成。');
        const recoveryHint = hasPartial
          ? `已生成 ${partialCharCount} 字局部正文，可点击「保留已生成的正文」或重试。`
          : '输入内容仍保留在分支里，可点击「重试」。';
        failedUpdate = {
          lastFailedJob: {
            request_id,
            operation: op,
            status: job.status,
            error: errObj,
            errorMessage: errMsg,
            partial: hasPartial,
            has_partial: hasPartial,
            partial_char_count: partialCharCount,
            live_stream: liveStream || (prevStreamChars ? this.snapshot.attempt?.live_stream : null) || null,
            hint: recoveryHint,
            recovery_hint: recoveryHint,
          },
          error: errMsg,
        };
      }
      this.publish({ request: value, ...(matching ? { attempt: nextAttempt } : {}),
        ...failedUpdate,
        ...(job.status === 'save_pending' ? { notice: value.persistence?.detail || '模型回复已收到，尚未保存；查询会重试保存，请先保持程序打开。' } : {}) });
      if (detail) void this.loadRequestDetails(request_id);
      else if (!active && this.snapshot.requestDetail?.job?.request_id === request_id
          && this.snapshot.requestDetail.job.status !== job.status) void this.loadRequestDetails(request_id);
      if (matching) this.writeLocal('request:' + key, nextAttempt);
      if (active && this.live) this.timer = this.schedule(() => { void this.checkRequest(request_id); }, 800);
      else if (!active) {
        let refreshed = checked(await this.api.operate({ operation: 'view', scope: clone(view.scope), offset: this.snapshot.offset, limit: 20, query: this.snapshot.query }));
        let newPosition = null;
        const follows = ['send', 'reroll'].includes(job.operation)
          || ['send', 'reroll'].includes(this.snapshot.attempt?.operation);
        if (this.followResult && follows && ['succeeded', 'completed'].includes(job.status)) {
          newPosition = { offset: Math.max(0, (refreshed.message_total || 0) - 20), query: '' };
          refreshed = checked(await this.api.operate({ operation: 'view', scope: clone(view.scope), ...newPosition, limit: 20 }));
        }
        if (generation === this.generation && key === branchKey(this.snapshot.view?.scope) && refreshed.revision >= this.snapshot.view.revision) {
          if (newPosition) this.writeLocal('position:' + key, newPosition);
          this.publish({
            view: refreshed,
            ...(newPosition || {}),
            ...(['succeeded', 'completed'].includes(job.status) ? { lastFailedJob: null } : {}),
            notice: job.status === 'succeeded' || job.status === 'completed' ? '本次结果已保存。' : '本次请求已结束，请查看状态与恢复操作。',
          });
          if (this.live) void this.loadOutline();
        }
      }
    } catch (error) {
      if (generation === this.generation && key === branchKey(this.snapshot.view?.scope)) {
        if (error.code === 'ST_REQUEST_NOT_FOUND' && this.snapshot.attempt?.request_id === request_id) {
          this.writeLocal('request:' + branchKey(view.scope), null);
          this.publish({ attempt: null, error: error.message, notice: '原请求未登记，草稿保留；确认输入后可重新发送。' });
        } else this.publish({ error: error.message });
      }
    }
  }
  async archive(source_id, confirmed = false) {
    try {
      const value = checked(await this.api.operate({ operation: 'archive_source', source_id, request_id: this.makeId(), confirmed }));
      this.publish({ archive: { ...value, source_id }, notice: value.dependencies?.length && !confirmed ? '此来源仍被引用，请核对依赖后确认归档。' : '来源已归档，原件与已有采用记录保留。' });
      void this.catalog();
    } catch (error) { this.publish({ error: error.message }); }
  }
}

export { scopeKey as sillytavernScopeKey, running as sillytavernJobRunning };
