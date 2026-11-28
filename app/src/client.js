import { mergeEvents, deriveSession, encounterAnswered } from './events.js';
import { recoverDiscussionTaskId, sameDiscussionGame, sameDiscussionScene } from './director-user.js';
import { knownOpeningRejection, openingScope, openingStatuses, openingTicketSettled, reconcileOpeningState, sameOpeningGame, sameOpeningScene } from './scene-opening.js';

export function requestId() {
  if (typeof globalThis.crypto?.randomUUID === 'function') return `ui-${globalThis.crypto.randomUUID()}`;
  const bytes = new Uint8Array(16);
  if (typeof globalThis.crypto?.getRandomValues === 'function') globalThis.crypto.getRandomValues(bytes);
  else for (let index = 0; index < 16; index += 1) bytes[index] = Math.floor(Math.random() * 256);
  bytes[6] = (bytes[6] & 0x0f) | 0x40;
  bytes[8] = (bytes[8] & 0x3f) | 0x80;
  const hex = Array.from(bytes, byte => byte.toString(16).padStart(2, '0')).join('');
  return `ui-${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
}

export function engineRequestTarget(endpoint, path, extraHeaders = {}) {
  if (endpoint?.baseUrl) {
    return {
      url: `${endpoint.baseUrl}${path}`,
      headers: { 'X-Grimoire-Lan': '1', ...extraHeaders },
      credentials: 'same-origin',
    };
  }
  return {
    url: `http://127.0.0.1:${endpoint.port}${path}`,
    headers: { 'X-Host-Token': endpoint.token, ...extraHeaders },
  };
}

// This is the Host's replay scope, not a claim that every historical prompt
// was saved. Keep it separate from transient stream, error and toast state.
export function regenerationStyleReplay(value) {
  if (!value || Array.isArray(value) || typeof value.exact !== 'boolean') return null;
  const source = typeof value.source === 'string' ? value.source : null;
  const detail = typeof value.detail === 'string' ? value.detail.trim() : '';
  const fallback = source === 'no_saved_snapshot'
    ? '旧记录没有可复用输入包；本次按统一场景化重建。'
    : source === 'saved_input_packet'
      ? '原事实和表达选择沿保存输入包恢复，完整历史提示未保存。'
      : '后端标记本次来源不完整，旧完整提示的恢复范围尚未确认。';
  const message = value.exact === false
    ? `无法完整历史重放。${detail || fallback}`
    : source === 'frozen_selection'
      ? '表达选择的版本与正文已冻结；整个核心提示未标为逐字重放。'
      : source === 'saved_model_request'
        ? '使用原调用中已保存的完整提示，仅更新本次调用身份。'
        : detail || '已收到表达来源记录；完整提示的历史重放范围尚未确认。';
  return { exact: value.exact, source, mode: typeof value.mode === 'string' ? value.mode : null, detail, message };
}

export class EngineError extends Error {
  constructor(payload, status) {
    const raw = payload?.error;
    const error = raw && typeof raw === 'object' ? { ...raw } : {};
    if (typeof raw === 'string') error.detail = raw;
    if (!error.code && payload?.code) error.code = payload.code;
    if (!error.detail) error.detail = payload?.detail || `请求未完成（${status}）`;
    if (!error.fields && Array.isArray(payload?.fields)) error.fields = payload.fields;
    super(error.detail);
    this.code = error.code || 'REQUEST_FAILED';
    this.fields = error.fields || [];
    this.data = error;
    this.payload = payload;
    this.status = status;
  }
}

export class GameClient {
  constructor(host) {
    this.host = host;
    this.listeners = new Set();
    this.liveNarrationListeners = new Set();
    this.playbackInvalidationListeners = new Set();
    this.streamLiveFloor = null;
    this.epoch = 0;
    this.hostRevision = 0;
    this.writeQueue = Promise.resolve();
    this.controller = null;
    this.finishedCalls = new Set();
    this.openedGameId = null;
    this.constraintsRequest = 0;
    this.constraintsScheduled = false;
    this.clockRequest = 0;
    this.clockScheduled = false;
    this.healthRequest = 0;
    this.createOptionsRequest = 0;
    this.charactersRequest = 0;
    this.existingRequest = 0;
    this.characterOptionsRequest = 0;
    this.characterPreviewRequest = 0;
    this.partyPreviewRequest = 0;
    this.directorRequest = 0;
    this.directorScheduled = false;
    this.modelLookups = new Map();
    this.snapshot = {
      endpoint: { status: 'starting' }, games: [], game: null, events: [],
      cursor: 0, revision: 0, loading: false, submitting: false, connected: false,
      call: null, lastCallStatus: null, preview: '', error: null, recovery: null, readOnly: false, styleReplay: null,
      narratorPending: false, lastAction: null, readWarnings: [], openFailure: false,
      constraints: [], constraintHistory: [], constraintsStatus: 'idle', constraintsError: null,
      sidebarImporting: false, encounterConfirmation: null,
      settings: null,
      director: null, directorStatus: 'idle', directorError: null, directorPending: null,
      opening: null, openingStatus: 'idle', openingError: null, openingRequest: null, openingOutcomeUnknown: false,
      lastModelRequest: null,
      modules: [], createOptions: null, createOptionsModuleId: null, createOptionsStatus: 'idle', createOptionsError: null,
      characters: [], characterImports: [], charactersStatus: 'idle', charactersError: null,
      characterOptions: null, characterOptionsStatus: 'idle', characterOptionsError: null,
      existingCharacters: [], existingStatus: 'idle', existingError: null,
      characterPreview: null, characterPreviewStatus: 'idle', characterPreviewError: null,
      partyPreview: null, partyPreviewStatus: 'idle', partyPreviewError: null,
    };
  }

  subscribe = callback => {
    this.listeners.add(callback);
    return () => this.listeners.delete(callback);
  };
  getSnapshot = () => this.snapshot;
  subscribeLiveNarrations = callback => { this.liveNarrationListeners.add(callback); return () => this.liveNarrationListeners.delete(callback); };
  subscribePlaybackInvalidation = callback => { this.playbackInvalidationListeners.add(callback); return () => this.playbackInvalidationListeners.delete(callback); };
  invalidatePlayback(reason) { for (const callback of this.playbackInvalidationListeners) callback(reason); }
  applySettings(settings) { if (settings) this.patch({ settings }); }
  patch(values) {
    this.snapshot = { ...this.snapshot, ...values };
    for (const callback of this.listeners) callback();
  }

  async start() {
    if (!this.host?.engine) {
      this.patch({ endpoint: { status: 'failed', detail: '请从桌面应用入口打开这份手札。' } });
      return;
    }
    this.unsubscribe = this.host.engine.onStatus(endpoint => {
      this.hostRevision++;
      this.onHostStatus(endpoint);
    });
    const before = this.hostRevision;
    try {
      const endpoint = await this.host.engine.endpoint();
      if (before === this.hostRevision) await this.onHostStatus(endpoint);
    } catch (error) {
      this.patch({ endpoint: { status: 'failed', detail: error.message } });
    }
  }

  dispose() {
    this.invalidatePlayback('dispose');
    this.epoch++;
    this.constraintsRequest++;
    this.clockRequest++;
    this.createOptionsRequest++;
    this.charactersRequest++;
    this.existingRequest++;
    this.characterOptionsRequest++;
    this.characterPreviewRequest++;
    this.partyPreviewRequest++;
    this.directorRequest++;
    this.controller?.abort();
    this.unsubscribe?.();
  }

  async onHostStatus(endpoint) {
    const previous = this.snapshot.endpoint;
    const newEndpoint = previous.status !== endpoint.status || previous.port !== endpoint.port || previous.token !== endpoint.token;
    this.patch({ endpoint, ...(newEndpoint ? {
      modules: [], createOptions: null, createOptionsModuleId: null, createOptionsStatus: 'idle', createOptionsError: null,
      characters: [], characterImports: [], charactersStatus: 'idle', charactersError: null,
      characterOptions: null, characterOptionsStatus: 'idle', characterOptionsError: null,
      existingCharacters: [], existingStatus: 'idle', existingError: null,
      characterPreview: null, characterPreviewStatus: 'idle', characterPreviewError: null,
      partyPreview: null, partyPreviewStatus: 'idle', partyPreviewError: null,
    } : {}) });
    if (endpoint.status !== 'ready') {
      this.openedGameId = null;
      this.epoch++;
      this.controller?.abort();
      this.constraintsRequest++;
      this.charactersRequest++;
      this.existingRequest++;
      this.characterOptionsRequest++;
      this.characterPreviewRequest++;
      this.partyPreviewRequest++;
      this.directorRequest++;
      this.patch({ connected: false, loading: false, submitting: false,
        constraints: [], constraintHistory: [], constraintsStatus: 'idle', constraintsError: null,
        director: null, directorStatus: 'idle', directorError: null, directorPending: null });
      if (['mismatch', 'failed'].includes(endpoint.status)) await this.loadGames();
      return;
    }
    const changed = previous.status !== 'ready' || previous.port !== endpoint.port || previous.token !== endpoint.token;
    if (!changed) return;
    this.openedGameId = endpoint.health?.current_game?.game_id || this.openedGameId;
    const current = this.snapshot.game;
    if (current && !this.snapshot.readOnly) {
      this.connectGame(current.game_id, { preserve: true, engineRecovery: true });
      if (!this.snapshot.modules?.length) void this.loadModules(endpoint);
    } else {
      this.patch({ connected: true });
      await this.loadGames();
    }
  }

  async request(path, body, { signal, timeout = 20000, endpoint = this.snapshot.endpoint, allowFailure = false } = {}) {
    if (endpoint.status !== 'ready' || !endpoint.port || !endpoint.token) throw new Error('引擎正在连接，请稍候。');
    const controller = new AbortController();
    const abort = () => controller.abort();
    signal?.addEventListener('abort', abort, { once: true });
    if (signal?.aborted) controller.abort();
    const timer = setTimeout(abort, timeout);
    try {
      const target = engineRequestTarget(endpoint, path, body === undefined ? {} : { 'Content-Type': 'application/json' });
      const response = await fetch(target.url, {
        method: body === undefined ? 'GET' : 'POST',
        headers: target.headers,
        ...(target.credentials ? { credentials: target.credentials } : {}),
        body: body === undefined ? undefined : JSON.stringify(body), signal: controller.signal,
      });
      const data = await response.json();
      if (!response.ok || (data?.ok === false && !allowFailure)) throw new EngineError(data, response.status);
      return data;
    } finally {
      clearTimeout(timer);
      signal?.removeEventListener('abort', abort);
    }
  }

  lookupRequest(originalRequestId) {
    const game = this.snapshot.game, epoch = this.epoch;
    if (!game || typeof originalRequestId !== 'string' || !originalRequestId || originalRequestId.length > 512)
      return Promise.reject(new Error('请打开原手札后查询原请求。'));
    const key = `${game.game_id}/${game.branch_id}/${originalRequestId}`;
    if (this.modelLookups.has(key)) return this.modelLookups.get(key);
    const lookup = this.request(`/requests/${encodeURIComponent(originalRequestId)}`, undefined, {
      signal: this.controller?.signal,
    }).then(result => {
      if (!this.current(epoch) || this.snapshot.game?.game_id !== game.game_id || this.snapshot.game?.branch_id !== game.branch_id) return null;
      if (result?.request_id !== originalRequestId || result?.game_id !== game.game_id || result?.branch_id !== game.branch_id)
        throw new Error('原结果与当前手札不对应，请打开原手札后查询。');
      return result;
    }).finally(() => { if (this.modelLookups.get(key) === lookup) this.modelLookups.delete(key); });
    this.modelLookups.set(key, lookup);
    return lookup;
  }

  async recoverModelRequest(originalRequestId) {
    const game = this.snapshot.game, epoch = this.epoch, endpoint = this.snapshot.endpoint;
    if (!game || typeof originalRequestId !== 'string' || !originalRequestId || originalRequestId.length > 512)
      throw new Error('请打开原手札后恢复原请求的本地记录。');
    const opened = await this.enqueue(() => this.current(epoch)
      ? this.request('/game/open', { game_id: game.game_id }, { endpoint }) : null);
    if (!this.current(epoch) || this.snapshot.game?.game_id !== game.game_id || this.snapshot.game?.branch_id !== game.branch_id) return null;
    if (!opened || opened.game_id !== game.game_id || opened.branch_id !== game.branch_id)
      throw new Error('当前手札范围已变化，本次没有重新生成正文。');
    await this.loadHistory(epoch, endpoint, this.controller?.signal);
    return this.lookupRequest(originalRequestId);
  }

  async requestAudio(path, { signal, timeout = 30000, endpoint = this.snapshot.endpoint } = {}) {
    if (endpoint.status !== 'ready' || !endpoint.port || !endpoint.token) throw new Error('引擎正在连接，请稍候。');
    const controller = new AbortController(), abort = () => controller.abort();
    signal?.addEventListener('abort', abort, { once: true });
    if (signal?.aborted) controller.abort();
    const timer = setTimeout(abort, timeout);
    try {
      const target = engineRequestTarget(endpoint, path);
      const response = await fetch(target.url, {
        headers: target.headers,
        ...(target.credentials ? { credentials: target.credentials } : {}),
        signal: controller.signal,
      });
      if (!response.ok) throw new EngineError(await response.json().catch(() => ({})), response.status);
      const type = (response.headers.get('Content-Type') || '').split(';')[0].trim();
      if (!type.startsWith('audio/') || Number(response.headers.get('Content-Length') || 0) > 25 * 1024 * 1024) throw new EngineError({ error: { code: 'AUDIO_UNAVAILABLE' } }, 502);
      const blob = await response.blob();
      if (!blob.size || blob.size > 25 * 1024 * 1024) throw new EngineError({ error: { code: 'AUDIO_UNAVAILABLE' } }, 502);
      return { blob, type };
    } finally { clearTimeout(timer); signal?.removeEventListener('abort', abort); }
  }

  validModules(list = this.snapshot?.modules) {
    return (Array.isArray(list) ? list : []).filter(row => row?.id && row.valid !== false);
  }

  async loadModules(endpoint = this.snapshot?.endpoint) {
    if (endpoint?.status !== 'ready') return [];
    try {
      const response = await this.request('/dnd/module/list', undefined, { endpoint });
      const current = this.snapshot.endpoint;
      if (Array.isArray(response?.modules) && current.status === 'ready'
          && current.port === endpoint.port && current.token === endpoint.token) {
        this.patch({ modules: response.modules });
        return response.modules;
      }
    } catch {}
    return [];
  }

  async chooseModuleSourceFile(options = {}) {
    const picker = this.host?.moduleImport?.chooseFile || globalThis.window?.host?.moduleImport?.chooseFile;
    if (typeof picker !== 'function') return { unavailable: true, cancelled: true };
    return (await picker(options)) || { cancelled: true };
  }

  async chooseModuleSourceDirectory() {
    const dirPicker = this.host?.moduleImport?.chooseDirectory || globalThis.window?.host?.moduleImport?.chooseDirectory;
    if (typeof dirPicker === 'function') return (await dirPicker()) || { cancelled: true };
    return this.chooseModuleSourceFile({ mode: 'directory' });
  }

  async inspectModuleSources(payload) {
    return this.request('/module-import/inspect', payload || {}, { timeout: 60000 });
  }

  async startModuleImport(payload) {
    return this.request('/module-import/jobs', payload || {}, { timeout: 60000 });
  }

  async listModuleImports() {
    return this.request('/module-import/jobs', undefined, { timeout: 20000 });
  }

  async getModuleImportJob(jobId) {
    if (!jobId) throw new Error('请提供模组导入任务编号。');
    return this.request(`/module-import/jobs/${encodeURIComponent(jobId)}`, undefined, { timeout: 20000 });
  }

  async previewModuleImportJob(jobId, draft, { overwrite = false } = {}) {
    if (!jobId) throw new Error('请提供模组导入任务编号。');
    return this.request(`/module-import/jobs/${encodeURIComponent(jobId)}/preview`, { draft, overwrite: Boolean(overwrite) }, { timeout: 60000 });
  }

  async installModuleImportJob(jobId, { draft, overwrite = false } = {}) {
    if (!jobId) throw new Error('请提供模组导入任务编号。');
    const body = { overwrite: Boolean(overwrite), ...(draft !== undefined ? { draft } : {}) };
    const res = await this.request(`/module-import/jobs/${encodeURIComponent(jobId)}/install`, body, { timeout: 60000 });
    await this.loadModules();
    await this.loadCreateOptions(res?.module_id);
    return res;
  }

  async loadGames() {
    const endpoint = this.snapshot.endpoint;
    try {
      const response = endpoint.status === 'ready'
        ? await this.request('/game/list', undefined, { endpoint })
        : await this.host?.game?.listReadOnly();
      if (response?.ok === false) throw new EngineError(response);
      let modules = Array.isArray(response?.modules) ? response.modules : null;
      if (!modules && endpoint.status === 'ready') {
        const listed = await this.request('/dnd/module/list', undefined, { endpoint }).catch(() => null);
        if (Array.isArray(listed?.modules)) modules = listed.modules;
      }
      const current = this.snapshot.endpoint;
      if (current.status !== endpoint.status || current.port !== endpoint.port || current.token !== endpoint.token) return;
      this.patch({ games: response?.games || [], ...(modules ? { modules } : {}) });
    } catch (error) { this.patch({ error: { message: error.message, scope: 'list' } }); }
  }

  async refreshHealth() {
    const endpoint = this.snapshot.endpoint;
    const request = ++this.healthRequest;
    if (endpoint.status !== 'ready') return null;
    const health = await this.request('/health', undefined, { endpoint });
    const current = this.snapshot.endpoint;
    if (request === this.healthRequest && current.status === 'ready' && current.port === endpoint.port && current.token === endpoint.token) {
      this.patch({ endpoint: { ...current, health } });
    }
    return health;
  }

  scheduleClock() {
    if (this.clockScheduled || this.snapshot.loading || this.snapshot.readOnly || !this.snapshot.connected) return;
    const epoch = this.epoch;
    this.clockScheduled = true;
    queueMicrotask(() => {
      this.clockScheduled = false;
      if (this.current(epoch)) void this.refreshClock();
    });
  }

  async refreshClock() {
    const epoch = this.epoch, game = this.snapshot.game, endpoint = this.snapshot.endpoint;
    if (!game || this.snapshot.loading || this.snapshot.readOnly || !this.snapshot.connected || endpoint.status !== 'ready') return null;
    const request = ++this.clockRequest;
    const belongs = () => this.current(epoch) && request === this.clockRequest
      && this.snapshot.game?.game_id === game.game_id && this.snapshot.game?.branch_id === game.branch_id
      && this.snapshot.endpoint.status === 'ready' && this.snapshot.endpoint.port === endpoint.port && this.snapshot.endpoint.token === endpoint.token
      && this.snapshot.connected && !this.snapshot.loading && !this.snapshot.readOnly;
    try {
      const response = await this.request('/dnd/state/slice?scope=clock', undefined, { endpoint, signal: this.controller?.signal });
      if (!belongs() || response?.ok !== true || response.branch_id !== game.branch_id
          || !response.clock || typeof response.clock !== 'object' || Array.isArray(response.clock)) return null;
      this.patch({ game: { ...this.snapshot.game, state_slice: { ...this.snapshot.game.state_slice, clock: response.clock } } });
      return response.clock;
    } catch { return null; }
  }

  scheduleConstraints() {
    if (this.constraintsScheduled || this.snapshot.loading || this.snapshot.readOnly || !this.snapshot.connected) return;
    this.constraintsScheduled = true;
    queueMicrotask(() => {
      this.constraintsScheduled = false;
      void this.refreshConstraints();
    });
  }

  async refreshConstraints() {
    const epoch = this.epoch;
    const game = this.snapshot.game;
    const endpoint = this.snapshot.endpoint;
    if (!game || this.snapshot.loading || this.snapshot.readOnly || !this.snapshot.connected || endpoint.status !== 'ready') return;
    const request = ++this.constraintsRequest;
    const belongs = () => this.current(epoch) && request === this.constraintsRequest && this.snapshot.game?.game_id === game.game_id
      && this.snapshot.game?.branch_id === game.branch_id && this.snapshot.endpoint.port === endpoint.port
      && this.snapshot.endpoint.token === endpoint.token && !this.snapshot.readOnly;
    this.patch({ constraintsStatus: 'loading', constraintsError: null });
    try {
      const [live, history] = await Promise.all([
        this.request('/view/constraints', undefined, { endpoint, signal: this.controller?.signal }),
        this.request('/view/constraints?include=expired', undefined, { endpoint, signal: this.controller?.signal }),
      ]);
      if (!belongs()) return;
      this.patch({ constraints: live.constraints || [],
        constraintHistory: [...(history.constraints || []), ...(history.expired || [])],
        constraintsStatus: 'ready', constraintsError: null });
    } catch (error) {
      if (belongs()) this.patch({ constraintsStatus: 'error', constraintsError: error.message });
    }
  }

  scheduleDirector() {
    if (this.directorScheduled || this.snapshot.loading || this.snapshot.readOnly || !this.snapshot.connected) return;
    this.directorScheduled = true;
    queueMicrotask(() => {
      this.directorScheduled = false;
      void this.refreshDirector().catch(() => null);
    });
  }

  async refreshDirector() {
    const epoch = this.epoch, game = this.snapshot.game, endpoint = this.snapshot.endpoint;
    if (!game || this.snapshot.loading || this.snapshot.readOnly || !this.snapshot.connected || endpoint.status !== 'ready') return null;
    const request = ++this.directorRequest;
    const belongs = () => this.current(epoch) && request === this.directorRequest
      && this.snapshot.game?.game_id === game.game_id && this.snapshot.game?.branch_id === game.branch_id
      && this.snapshot.endpoint.port === endpoint.port && this.snapshot.endpoint.token === endpoint.token
      && this.snapshot.connected && !this.snapshot.readOnly;
    if (!this.snapshot.director) this.patch({ directorStatus: 'loading', directorError: null });
    try {
      const response = await this.request('/director/state', undefined, { endpoint, signal: this.controller?.signal });
      if (!belongs()) return null;
      if (response.game_id !== game.game_id || response.branch_id !== game.branch_id) throw new Error('导演工作视图与当前分支不一致，请重新读取。');
      const pending = response.v2_pending || null;
      const derived = pending ? {
        reviewId: pending.task_id || pending.probe_id || pending.request_id,
        taskId: pending.task_id || null, probeId: pending.probe_id || null,
        kind: pending.kind || 'director', phase: pending.phase || 'director_running',
        status: pending.status || 'running', beatId: pending.beat_id || null,
        blocking: pending.blocking === true, inputSaved: pending.input_saved === true,
        error: pending.error || null,
      } : (response.current_review ? {
        reviewId: response.current_review.review_request_id, taskId: null, probeId: null,
        kind: 'legacy', phase: 'director_running', status: 'running',
        beatId: null, blocking: true, inputSaved: false, error: null,
      } : null);
      const keepLegacy = !derived && this.snapshot.directorPending?.kind === 'legacy';
      this.patch({ director: response, directorStatus: 'ready', directorError: null,
        ...(derived ? { directorPending: derived }
          : keepLegacy ? {} : (this.snapshot.call ? {} : { directorPending: null })) });
      return response;
    } catch (error) {
      if (belongs()) this.patch({ directorStatus: 'error', directorError: error.message });
      throw error;
    }
  }

  async getDirectorReview(reviewId) {
    if (!reviewId) throw new Error('请先选择一条导演审核。');
    return this.request(`/director/reviews/${encodeURIComponent(reviewId)}`, undefined, { signal: this.controller?.signal });
  }

  async directorWrite(path, body) {
    const epoch = this.epoch, endpoint = this.snapshot.endpoint;
    const result = await this.enqueue(() => this.current(epoch) ? this.request(path, body, { endpoint }) : null);
    if (!result || !this.current(epoch)) return result;
    const reviewId = result.director_review_id || result.review?.review_request_id;
    if (result.call_id && !this.finishedCalls.has(result.call_id)) {
      const same = this.snapshot.call?.id === result.call_id;
      this.patch({ lastModelRequest: { request_id: body.request_id, call_id: result.call_id },
        call: same ? this.snapshot.call : { id: result.call_id, elapsed: 0, started: Date.now() },
        preview: same ? this.snapshot.preview : '', narratorPending: false, directorPending: null, directorError: null });
    } else if (reviewId) {
      const status = result.director?.status || result.review?.status || 'queued';
      this.patch({ directorPending: { reviewId, status, beatId: result.beat_id || this.snapshot.directorPending?.beatId || null },
        directorError: null });
    }
    await this.refreshDirector().catch(() => null);
    return result;
  }

  async requestDirectorReview() {
    return this.directorWrite('/director/review-requests', { request_id: requestId() });
  }

  readOpeningResponse(result) {
    if (result?.ok === false) throw new EngineError(result, result.http_status || 500);
    if (!openingStatuses.includes(result?.status) || !Array.isArray(result.allowed_actions)) throw new Error('首场景回执尚未完整，请保留原编号查询。');
    if (result.source && !sameOpeningGame(this.snapshot, result.source)) throw new Error('开场回执不属于当前局与分支。');
    return result;
  }

  applyOpeningResponse(result, values = {}) {
    if (!sameOpeningScene(this.snapshot, result.source)) {
      this.patch(reconcileOpeningState(this.snapshot));
      return;
    }
    const update = { opening: result, openingStatus: 'ready', openingError: null, ...values };
    this.patch({ ...update, ...reconcileOpeningState({ ...this.snapshot, ...update }) });
    result = this.snapshot.opening;
    if (result.call_id && ['running', 'cancelling'].includes(result.status) && !this.finishedCalls.has(result.call_id)) {
      const same = this.snapshot.call?.id === result.call_id;
      this.patch({ call: same ? this.snapshot.call : { id: result.call_id, elapsed: 0, started: Date.now() }, preview: same ? this.snapshot.preview : '', narratorPending: false });
    } else if (result.call_id === this.snapshot.call?.id && ['failed', 'cancelled', 'completed', 'stale'].includes(result.status)) this.patch({ call: null, preview: '' });
    if (result.director_task_id) void this.refreshDirector().catch(() => null);
  }

  async getSceneOpening(request_id = null, ticket = null) {
    const epoch = this.epoch, scope = openingScope(this.snapshot), endpoint = this.snapshot.endpoint;
    if (!scope.game_id || this.snapshot.loading || this.snapshot.readOnly || !this.snapshot.connected) return null;
    if (!this.host.opening?.get) throw new Error('当前桌面接口尚不能读取首场景状态，请保留正常输入或更新候选。');
    const result = await this.host.opening.get(request_id ? { request_id } : {});
    if (!this.current(epoch) || !sameOpeningScene(this.snapshot, scope)) return null;
    const view = this.readOpeningResponse(result);
    const original = ticket || (this.snapshot.openingOutcomeUnknown && this.snapshot.openingRequest ? { body: this.snapshot.openingRequest } : null);
    this.applyOpeningResponse(view, { openingOutcomeUnknown: Boolean(original && !openingTicketSettled(original, view)),
      openingRequest: original?.body || null });
    if (view.narration_event_id && !this.snapshot.events.some(row => row.event_id === view.narration_event_id)) await this.loadHistory(epoch, endpoint, this.controller?.signal);
    const currentView = this.snapshot.opening;
    return this.current(epoch) && sameOpeningScene(this.snapshot, scope)
      ? currentView?.opening_request_id === view.opening_request_id ? currentView : view : null;
  }

  async actSceneOpening(body) {
    this.patch(reconcileOpeningState(this.snapshot));
    const epoch = this.epoch, scope = openingScope(this.snapshot), endpoint = this.snapshot.endpoint;
    if (!sameOpeningScene(this.snapshot, body) || this.snapshot.revision !== body.expected_revision || this.snapshot.readOnly || !this.snapshot.connected || this.snapshot.loading || this.snapshot.submitting || this.snapshot.sidebarImporting || this.snapshot.recovery || this.snapshot.openFailure) throw new EngineError({ error: { code: 'OPENING_SOURCE_STALE', detail: '原开场来源或版本已变化，请先查询。' } }, 409);
    if (this.snapshot.openingOutcomeUnknown || body.operation !== 'cancel' && (this.snapshot.call || this.snapshot.narratorPending)) throw new EngineError({ error: { code: 'OPENING_BUSY', detail: '原演员或开场请求尚未确认，请先查询，不另开调用。' } }, 409);
    if (!this.host.opening?.act) throw new Error('当前桌面接口尚不能载入首场景；本次没有发送。');
    let dispatched = false;
    this.patch({ submitting: true, openingRequest: body, openingOutcomeUnknown: true, openingError: null });
    try {
      const result = await this.enqueue(() => {
        if (!this.current(epoch) || !sameOpeningScene(this.snapshot, body) || this.snapshot.revision !== body.expected_revision) throw new EngineError({ error: { code: 'OPENING_SOURCE_STALE', detail: '排队期间原开场来源已变化，本次没有发送。' } }, 409);
        dispatched = true;
        return this.host.opening.act(body);
      });
      if (!this.current(epoch) || !sameOpeningScene(this.snapshot, scope)) return null;
      const view = this.readOpeningResponse(result);
      if (body.opening_request_id && body.opening_request_id !== view.opening_request_id) throw new Error('返回的原开场编号不对应，请查询原请求。');
      this.applyOpeningResponse(view, { openingOutcomeUnknown: false });
      if (view.narration_event_id && !this.snapshot.events.some(row => row.event_id === view.narration_event_id)) {
        try { await this.loadHistory(epoch, endpoint, this.controller?.signal); }
        catch { if (this.current(epoch)) this.patch({ openingError: '原开场正文已提交，正文回读尚未完成；查询原开场即可，不再生成。' }); }
      }
      const currentView = this.snapshot.opening;
      return this.current(epoch) && sameOpeningScene(this.snapshot, scope)
        ? currentView?.opening_request_id === view.opening_request_id ? currentView : view : null;
    } catch (failure) {
      if (this.current(epoch)) {
        const update = { openingOutcomeUnknown: dispatched && !knownOpeningRejection(failure), openingError: failure.message };
        this.patch({ ...update, ...reconcileOpeningState({ ...this.snapshot, ...update }) });
        if (openingTicketSettled({ body }, this.snapshot.opening)
            && ['completed', 'cancelled', 'stale'].includes(this.snapshot.opening?.status)) return this.snapshot.opening;
      }
      throw failure;
    } finally { if (this.current(epoch)) this.patch({ submitting: false }); }
  }

  async retryDirectorReview(reviewId) {
    // The panel collects a separate paid-call acknowledgement before reaching here.
    return this.directorWrite(`/director/reviews/${encodeURIComponent(reviewId)}/retry`, {
      request_id: requestId(), confirm_model_call: true });
  }

  async continueDirectorWithout(reviewId) {
    return this.directorWrite(`/director/reviews/${encodeURIComponent(reviewId)}/continue`, { request_id: requestId() });
  }

  async setDirectorMode(mode) {
    if (!['off', 'shadow', 'pre_beat', 'on'].includes(mode)) throw new Error('请选择有效的导演模式。');
    const previous = this.snapshot.director?.mode || this.snapshot.settings?.director?.mode || 'off';
    const patch = { mode };
    const probeOn = Boolean(this.snapshot.director?.probe?.enabled || this.snapshot.settings?.director?.probe?.enabled);
    if (mode !== 'on' && probeOn) {
      // Never silently flip the probe: require the user to close it first.
      throw new Error('探针仍开着。请先关闭探针，再把导演模式切离按需导演。');
    }
    return this.setDirectorConfig(patch);
  }

  async setDirectorProbe(enabled) {
    if (typeof enabled !== 'boolean') throw new Error('请选择探针开关。');
    const mode = this.snapshot.director?.mode || this.snapshot.settings?.director?.mode || 'off';
    if (enabled && mode !== 'on') throw new Error('开启探针前请先把导演模式设为按需；不会暗改开关。');
    return this.setDirectorConfig({ probe: { enabled } });
  }

  async setDirectorConfig(patch) {
    const epoch = this.epoch;
    if (!this.host?.settings?.get || !this.host?.settings?.set) {
      const result = await this.directorWrite('/director/config', patch);
      await this.refreshDirector().catch(() => null);
      return result;
    }
    const result = await this.enqueue(async () => {
      if (!this.current(epoch)) return null;
      const current = await this.host.settings.get();
      const operation_id = requestId();
      return this.host.settings.set({ director: patch }, { operation_id, expected_settings: current });
    });
    if (!result || !this.current(epoch)) return result;
    if (result.ok === false || result.status !== 'committed') {
      throw new Error(result.errors?.map(row => row.reason).join('；') || result.detail || '导演配置尚未保存，请查询原设置操作。');
    }
    this.applySettings(result.settings);
    await this.refreshDirector().catch(() => null);
    return result;
  }

  async getDirectorTask(taskId) {
    if (!taskId) throw new Error('请先选择一条导演任务。');
    const epoch = this.epoch, game = this.snapshot.game, endpoint = this.snapshot.endpoint;
    const result = await this.request(`/director/tasks/${encodeURIComponent(taskId)}`, undefined, { endpoint, signal: this.controller?.signal });
    if (!this.current(epoch) || game?.game_id !== this.snapshot.game?.game_id || game?.branch_id !== this.snapshot.game?.branch_id) return null;
    return result;
  }

  async requestDirectorUser(body) {
    const epoch = this.epoch, endpoint = this.snapshot.endpoint;
    if (!sameDiscussionScene(this.snapshot, body) || this.snapshot.readOnly || !this.snapshot.connected) throw new Error('原目标的手札或场景已变化；保留原问题，请明确重新选择目标。');
    const result = await this.enqueue(() => {
      if (!this.current(epoch) || !sameDiscussionScene(this.snapshot, body) || this.snapshot.readOnly) throw new Error('原目标已变化，本次没有重新提交。');
      return this.request('/director/user-requests', body, { endpoint });
    });
    if (!this.current(epoch) || !sameDiscussionGame(this.snapshot, body)) return null;
    if (result.request_id !== body.request_id || !result.director_task_id || result.task?.task_id !== result.director_task_id) throw new Error('导演返回的原请求身份尚未对应，请查询原编号。');
    // call_id:null means no actor started. Director calls remain in the returned
    // task, director_calls and model_attempts; never turn this into a free-call claim.
    await this.refreshDirector().catch(() => null);
    return result;
  }

  async queryDirectorUser(ticket) {
    const epoch = this.epoch, endpoint = this.snapshot.endpoint;
    if (!sameDiscussionGame(this.snapshot, ticket.binding) || this.snapshot.readOnly || !this.snapshot.connected) throw new Error('请打开原手札和分支后查询这份导演请求。');
    await this.loadHistory(epoch, endpoint, this.controller?.signal);
    if (!this.current(epoch) || !sameDiscussionGame(this.snapshot, ticket.binding)) return null;
    await this.refreshDirector();
    if (!this.current(epoch)) return null;
    if (ticket.kind === 'feedback') return { ok: true, feedback: this.snapshot.director?.feedback?.find(row => row.feedback_id === ticket.feedback_id || row.client_request_id === ticket.body.request_id) || null };
    const taskId = ticket.task_id || recoverDiscussionTaskId(this.snapshot, ticket.body.request_id);
    if (!taskId) return { ok: true, located: false, request_id: ticket.body.request_id };
    const result = await this.getDirectorTask(taskId);
    if (!this.current(epoch) || !sameDiscussionGame(this.snapshot, ticket.binding)) return null;
    if (result?.task?.task_id !== taskId) throw new Error('原任务身份不对应，请保留原编号。');
    return { ...result, director_task_id: taskId };
  }

  async saveDirectorUserFeedback(body, binding) {
    const epoch = this.epoch, endpoint = this.snapshot.endpoint;
    if (!sameDiscussionScene(this.snapshot, binding) || this.snapshot.readOnly || !this.snapshot.connected) throw new Error('原反馈目标已变化，请重新选择。');
    const result = await this.enqueue(() => {
      if (!this.current(epoch) || !sameDiscussionScene(this.snapshot, binding)) throw new Error('原反馈没有重新绑定到新场景。');
      return this.request('/director/feedback', body, { endpoint });
    });
    if (!this.current(epoch) || !sameDiscussionGame(this.snapshot, binding)) return null;
    if (result.feedback?.client_request_id !== body.request_id) throw new Error('原反馈身份尚未查回，请保留原编号。');
    await this.refreshDirector().catch(() => null);
    return result;
  }

  async retryDirectorTask(taskId, operationId = requestId()) {
    return this.directorWrite(`/director/tasks/${encodeURIComponent(taskId)}/retry`, {
      request_id: operationId, confirm_model_call: true });
  }

  async continueDirectorTask(taskId, operationId = requestId()) {
    return this.directorWrite(`/director/tasks/${encodeURIComponent(taskId)}/continue`, { request_id: operationId });
  }

  async getDirectorProbe(probeId) {
    if (!probeId) throw new Error('请先选择一次探针记录。');
    return this.request(`/director/probes/${encodeURIComponent(probeId)}`, undefined, { signal: this.controller?.signal });
  }

  async retryDirectorProbe(probeId) {
    return this.directorWrite(`/director/probes/${encodeURIComponent(probeId)}/retry`, {
      request_id: requestId(), confirm_model_call: true });
  }

  async skipDirectorProbe(probeId) {
    return this.directorWrite(`/director/probes/${encodeURIComponent(probeId)}/skip`, { request_id: requestId() });
  }

  async sendDirectorFeedback(text, scope = {}) {
    return this.directorWrite('/director/feedback', {
      request_id: requestId(), text, scope: { kind: scope.kind || 'scene', scene_id: scope.scene_id || null, beat_id: scope.beat_id || null },
    });
  }

  async disableDirector() {
    return this.setDirectorMode('off');
  }

  async getDirectorAgentState() {
    const epoch = this.epoch, game = this.snapshot.game, endpoint = this.snapshot.endpoint;
    const result = await this.request('/director/agent/state', undefined, { endpoint, signal: this.controller?.signal });
    if (!this.current(epoch) || (game && (game.game_id !== this.snapshot.game?.game_id || game.branch_id !== this.snapshot.game?.branch_id))) return null;
    return result;
  }

  async sendDirectorAgent({ request_id = requestId(), text, model_override } = {}) {
    const epoch = this.epoch, game = this.snapshot.game, endpoint = this.snapshot.endpoint;
    if (!game || this.snapshot.readOnly) throw new Error('当前手札只读或尚未打开，不能向导演发送消息。');
    const body = { request_id, text, ...(model_override !== undefined ? { model_override } : {}) };
    const result = await this.enqueue(() => {
      if (!this.current(epoch) || game?.game_id !== this.snapshot.game?.game_id || game?.branch_id !== this.snapshot.game?.branch_id || this.snapshot.readOnly) {
        throw new Error('当前手札或分支已变化，本次没有发送。');
      }
      return this.request('/director/agent/send', body, { endpoint, timeout: 60000 });
    });
    if (!this.current(epoch) || game?.game_id !== this.snapshot.game?.game_id || game?.branch_id !== this.snapshot.game?.branch_id) return null;
    return result;
  }

  async pollDirectorAgentRequest(request_id) {
    if (!request_id) throw new Error('请提供导演请求编号。');
    const epoch = this.epoch, game = this.snapshot.game, endpoint = this.snapshot.endpoint;
    const result = await this.request(`/director/agent/requests/${encodeURIComponent(request_id)}`, undefined, { endpoint, signal: this.controller?.signal });
    if (!this.current(epoch) || (game && (game.game_id !== this.snapshot.game?.game_id || game.branch_id !== this.snapshot.game?.branch_id))) return null;
    return result;
  }

  async cancelDirectorAgent(request_id) {
    if (!request_id) return null;
    const epoch = this.epoch, game = this.snapshot.game, endpoint = this.snapshot.endpoint;
    const result = await this.request('/director/agent/cancel', { request_id }, { endpoint });
    if (!this.current(epoch) || (game && (game.game_id !== this.snapshot.game?.game_id || game.branch_id !== this.snapshot.game?.branch_id))) return null;
    return result;
  }

  async applyDirectorAgentProposal({ request_id, proposal_id } = {}) {
    if (!request_id || !proposal_id) throw new Error('缺少导演提案标识。');
    const epoch = this.epoch, game = this.snapshot.game, endpoint = this.snapshot.endpoint;
    if (!game || this.snapshot.readOnly) throw new Error('当前手札只读或尚未打开，无法应用导演提案。');
    const result = await this.enqueue(() => {
      if (!this.current(epoch) || game?.game_id !== this.snapshot.game?.game_id || game?.branch_id !== this.snapshot.game?.branch_id || this.snapshot.readOnly) {
        throw new Error('当前手札或分支已变化，本次没有应用提案。');
      }
      return this.request('/director/agent/apply', { request_id, proposal_id }, { endpoint, timeout: 30000 });
    });
    if (!this.current(epoch) || game?.game_id !== this.snapshot.game?.game_id || game?.branch_id !== this.snapshot.game?.branch_id) return null;
    void this.refreshDirector().catch(() => null);
    return result;
  }

  async clearDirectorAgent() {
    const epoch = this.epoch, game = this.snapshot.game, endpoint = this.snapshot.endpoint;
    if (!game || this.snapshot.readOnly) throw new Error('当前手札只读或尚未打开，不能清空导演对话。');
    const result = await this.enqueue(() => {
      if (!this.current(epoch) || game?.game_id !== this.snapshot.game?.game_id || game?.branch_id !== this.snapshot.game?.branch_id || this.snapshot.readOnly) {
        throw new Error('当前手札或分支已变化，本次没有清空。');
      }
      return this.request('/director/agent/clear', {}, { endpoint });
    });
    if (!this.current(epoch) || game?.game_id !== this.snapshot.game?.game_id || game?.branch_id !== this.snapshot.game?.branch_id) return null;
    return result;
  }

  async expireConstraint(id) {
    const epoch = this.epoch;
    const endpoint = this.snapshot.endpoint;
    if (!this.snapshot.game || this.snapshot.loading || this.snapshot.readOnly || !this.snapshot.connected) throw new Error('请先打开可以继续的手札。');
    const result = await this.enqueue(() => {
      if (!this.current(epoch)) throw new Error('手札已切换，请在当前页重试。');
      return this.request(`/constraints/${encodeURIComponent(id)}/expire`, { request_id: requestId() }, { endpoint });
    });
    if (this.current(epoch)) await this.refreshConstraints();
    return result;
  }

  createModuleId(moduleId) {
    return moduleId || this.validModules()[0]?.id || this.snapshot?.modules?.[0]?.id || 'stormwreck';
  }

  async loadCreateOptions(moduleId) {
    const endpoint = this.snapshot.endpoint;
    if (endpoint.status !== 'ready') return;
    if (!moduleId && !this.validModules().length) await this.loadModules(endpoint);
    if (this.snapshot.endpoint.status !== 'ready' || this.snapshot.endpoint.port !== endpoint.port
        || this.snapshot.endpoint.token !== endpoint.token) return;
    const selected = this.createModuleId(moduleId);
    const request = ++this.createOptionsRequest;
    const current = () => request === this.createOptionsRequest && this.snapshot.endpoint.status === 'ready'
      && this.snapshot.endpoint.port === endpoint.port && this.snapshot.endpoint.token === endpoint.token;
    this.patch({ createOptions: null, createOptionsModuleId: selected, createOptionsStatus: 'loading', createOptionsError: null });
    try {
      const response = await this.request(`/game/create/options?module_id=${encodeURIComponent(selected)}`, undefined, { endpoint });
      if (current()) this.patch({ createOptions: response, createOptionsStatus: 'ready', createOptionsError: null,
        ...(Array.isArray(response.modules) ? { modules: response.modules } : {}) });
    } catch (error) {
      if (current()) this.patch({ createOptionsStatus: 'error', createOptionsError: error.message });
    }
  }

  async createGame({ module_id, authorFixtureId, clockDeclarationId, partySpec } = {}) {
    if (this.snapshot.loading || this.snapshot.submitting || this.snapshot.call || this.snapshot.sidebarImporting) return false;
    const moduleId = this.createModuleId(module_id || partySpec?.module_id);
    if (authorFixtureId && ((this.snapshot.createOptionsModuleId && this.snapshot.createOptionsModuleId !== moduleId)
        || !this.snapshot.createOptions?.author_fixtures?.some(row => row.fixture_id === authorFixtureId)
        || !this.snapshot.createOptions?.clock_declarations?.some(row => row.id === clockDeclarationId))) {
      this.showError(new Error('请先选择当前安装提供的临时样本和起始时间声明。')); return false;
    }
    if (partySpec && (partySpec.schema !== 'dnd.party-spec/1' || !Array.isArray(partySpec.members) || !partySpec.members.length)) {
      this.showError(new Error('队伍编排至少需要一名成员。')); return false;
    }
    this.patch({ loading: true, error: null });
    try {
      const created = await this.request('/game/create', { module_id: moduleId, request_id: requestId(),
        ...(authorFixtureId ? { author_fixture_id: authorFixtureId, clock_declaration_id: clockDeclarationId } : {}),
        ...(partySpec ? { party_spec: { ...partySpec, module_id: moduleId } } : {}) });
      await this.connectGame(created.game_id);
      await this.loadGames();
      return true;
    } catch (error) { this.showError(error); return false; }
    finally { this.patch({ loading: false }); }
  }

  async loadCharacters() {
    const endpoint = this.snapshot.endpoint;
    if (endpoint.status !== 'ready') return;
    const request = ++this.charactersRequest;
    const current = () => request === this.charactersRequest && this.snapshot.endpoint.status === 'ready'
      && this.snapshot.endpoint.port === endpoint.port && this.snapshot.endpoint.token === endpoint.token;
    this.patch({ charactersStatus: 'loading', charactersError: null });
    try {
      const response = await this.request('/character/list', undefined, { endpoint });
      if (current()) this.patch({ characters: response.characters || [], characterImports: response.imports || [],
        charactersStatus: 'ready', charactersError: null });
    } catch (error) {
      if (current()) this.patch({ charactersStatus: 'error', charactersError: error.message });
    }
  }

  async loadCharacterOptions() {
    const endpoint = this.snapshot.endpoint;
    if (endpoint.status !== 'ready') return;
    const request = ++this.characterOptionsRequest;
    const current = () => request === this.characterOptionsRequest && this.snapshot.endpoint.status === 'ready'
      && this.snapshot.endpoint.port === endpoint.port && this.snapshot.endpoint.token === endpoint.token;
    this.patch({ characterOptionsStatus: 'loading', characterOptionsError: null });
    try {
      const response = await this.request('/character/options', undefined, { endpoint, timeout: 60000 });
      if (current()) this.patch({ characterOptions: response, characterOptionsStatus: 'ready', characterOptionsError: null });
    } catch (error) {
      if (current()) this.patch({ characterOptions: null, characterOptionsStatus: 'error', characterOptionsError: error.message });
    }
  }

  async loadExistingCharacters(gameId = '') {
    const endpoint = this.snapshot.endpoint;
    if (endpoint.status !== 'ready') return;
    const request = ++this.existingRequest;
    const current = () => request === this.existingRequest && this.snapshot.endpoint.status === 'ready'
      && this.snapshot.endpoint.port === endpoint.port && this.snapshot.endpoint.token === endpoint.token;
    this.patch({ existingStatus: 'loading', existingError: null });
    try {
      const query = gameId ? `?game_id=${encodeURIComponent(gameId)}` : '';
      const response = await this.request(`/character/existing${query}`, undefined, { endpoint });
      if (current()) this.patch({ existingCharacters: response.records || [], existingStatus: 'ready', existingError: null });
    } catch (error) {
      if (current()) this.patch({ existingStatus: 'error', existingError: error.message });
    }
  }

  async previewCharacter(spec) {
    const endpoint = this.snapshot.endpoint;
    if (endpoint.status !== 'ready') return null;
    const request = ++this.characterPreviewRequest;
    const current = () => request === this.characterPreviewRequest && this.snapshot.endpoint.status === 'ready'
      && this.snapshot.endpoint.port === endpoint.port && this.snapshot.endpoint.token === endpoint.token;
    this.patch({ characterPreviewStatus: 'loading', characterPreviewError: null });
    try {
      const response = await this.request('/character/preview', { spec }, { endpoint, timeout: 60000, allowFailure: true });
      if (current()) this.patch({ characterPreview: response, characterPreviewStatus: response.ok ? 'ready' : 'error',
        characterPreviewError: response.ok ? null : response.error });
      return response;
    } catch (error) {
      if (current()) this.patch({ characterPreview: null, characterPreviewStatus: 'error', characterPreviewError: error.message });
      return null;
    }
  }

  async getCharacterAssistantModels() {
    const endpoint = this.snapshot.endpoint;
    if (endpoint.status !== 'ready') return null;
    return this.request('/character/assistant/models', undefined, { endpoint });
  }

  async sendCharacterAssistantChat(payload) {
    const endpoint = this.snapshot.endpoint;
    if (endpoint.status !== 'ready') throw new Error('尚未连接本地服务。');
    return this.request('/character/assistant/chat', payload, { endpoint, timeout: 180000 });
  }

  async getWorldOracleModels() {
    const endpoint = this.snapshot.endpoint;
    if (endpoint.status !== 'ready') return null;
    return this.request('/world-oracle/models', undefined, { endpoint });
  }

  async castWorldOmen(payload) {
    const endpoint = this.snapshot.endpoint;
    if (endpoint.status !== 'ready') throw new Error('尚未连接本地服务。');
    const result = await this.enqueue(() => this.request('/world-oracle/omen', payload, { endpoint, timeout: 180000 }));
    if (result?.import_receipt?.constraint_id) this.scheduleConstraints();
    return result;
  }

  async castWorldEmergence(payload) {
    const endpoint = this.snapshot.endpoint;
    if (endpoint.status !== 'ready') throw new Error('尚未连接本地服务。');
    const result = await this.enqueue(() => this.request('/world-oracle/emergence', payload, { endpoint, timeout: 180000 }));
    if (result?.import_receipt?.constraint_id) this.scheduleConstraints();
    return result;
  }

  async getSidequestState() {
    const endpoint = this.snapshot.endpoint;
    if (endpoint.status !== 'ready') return null;
    return this.request('/sidequest/state', undefined, { endpoint });
  }

  async generateSidequest(payload = {}) {
    const endpoint = this.snapshot.endpoint;
    if (endpoint.status !== 'ready') throw new Error('尚未连接本地服务。');
    return this.enqueue(() => this.request('/sidequest/generate', payload, { endpoint, timeout: 180000 }));
  }

  async confirmSidequest(lineId) {
    const endpoint = this.snapshot.endpoint;
    if (endpoint.status !== 'ready') throw new Error('尚未连接本地服务。');
    const res = await this.enqueue(() => this.request('/sidequest/confirm', { line_id: lineId }, { endpoint }));
    await this.pollEvents?.().catch(() => null);
    return res;
  }

  async dismissSidequest(lineId) {
    const endpoint = this.snapshot.endpoint;
    if (endpoint.status !== 'ready') throw new Error('尚未连接本地服务。');
    return this.enqueue(() => this.request('/sidequest/dismiss', { line_id: lineId }, { endpoint }));
  }

  async resolveSidequest(payload) {
    const endpoint = this.snapshot.endpoint;
    if (endpoint.status !== 'ready') throw new Error('尚未连接本地服务。');
    const res = await this.enqueue(() => this.request('/sidequest/resolve', payload, { endpoint }));
    await this.pollEvents?.().catch(() => null);
    return res;
  }

  async revealSidequest(lineId) {
    const endpoint = this.snapshot.endpoint;
    if (endpoint.status !== 'ready') throw new Error('尚未连接本地服务。');
    return this.request(`/sidequest/${encodeURIComponent(lineId)}/reveal`, undefined, { endpoint });
  }

  async createCharacter({ spec, persona = {}, tags }) {
    const endpoint = this.snapshot.endpoint;
    if (endpoint.status !== 'ready') return null;
    const result = await this.enqueue(() => this.request('/character/create', {
      request_id: requestId(),
      spec,
      persona,
      ...(tags !== undefined ? { tags } : {}),
    }, { endpoint, timeout: 60000 }));
    await this.loadCharacters();
    return result;
  }

  async getCharacter(characterId, revision) {
    const suffix = revision != null ? `?revision=${encodeURIComponent(revision)}` : '';
    return this.request(`/character/${encodeURIComponent(characterId)}${suffix}`);
  }

  async updateCharacter({ record_id, character_id, expected_revision, edits }) {
    const targetId = record_id || character_id;
    const result = await this.enqueue(() => this.request('/character/update', {
      request_id: requestId(),
      record_id: targetId,
      character_id: character_id || targetId,
      expected_revision,
      edits,
    }, { timeout: 60000 }));
    await this.loadCharacters();
    return result;
  }

  async copyCharacter({ record_id, character_id, revision, name, tags }) {
    const targetId = record_id || character_id;
    const result = await this.enqueue(() => this.request('/character/copy', {
      request_id: requestId(),
      record_id: targetId,
      character_id: character_id || targetId,
      revision,
      name,
      ...(tags !== undefined ? { tags } : {}),
    }, { timeout: 60000 }));
    await this.loadCharacters();
    return result;
  }

  async deleteCharacter({ record_id, character_id }) {
    const targetId = record_id || character_id;
    const result = await this.enqueue(() => this.request('/character/delete', {
      request_id: requestId(),
      record_id: targetId,
      character_id: character_id || targetId,
    }, { timeout: 60000 }));
    await this.loadCharacters();
    return result;
  }

  async importCharacter({ source, usage, importPayload }) {
    const result = await this.enqueue(() => this.request('/character/import', {
      request_id: requestId(),
      ...(source ? { source, usage } : {}),
      ...(importPayload ? { import: importPayload } : {}),
    }, { timeout: 60000 }));
    await this.loadCharacters();
    return result;
  }

  async exportCharacter(source) {
    return this.request('/character/export', { source }, { timeout: 60000 });
  }

  async previewParty(partySpec) {
    const endpoint = this.snapshot.endpoint;
    if (endpoint.status !== 'ready') return null;
    const request = ++this.partyPreviewRequest;
    const current = () => request === this.partyPreviewRequest && this.snapshot.endpoint.status === 'ready'
      && this.snapshot.endpoint.port === endpoint.port && this.snapshot.endpoint.token === endpoint.token;
    this.patch({ partyPreviewStatus: 'loading', partyPreviewError: null });
    try {
      const response = await this.request('/party/preview', { ...partySpec, module_id: this.createModuleId(partySpec?.module_id) },
        { endpoint, timeout: 60000, allowFailure: true });
      if (!current()) return null;
      this.patch({ partyPreview: response, partyPreviewStatus: response.ok ? 'ready' : 'error',
        partyPreviewError: response.ok ? null : response.error });
      return response;
    } catch (error) {
      if (current()) this.patch({ partyPreview: null, partyPreviewStatus: 'error', partyPreviewError: error.message });
      return null;
    }
  }

  enqueue(operation) {
    const job = this.writeQueue.catch(() => {}).then(operation);
    this.writeQueue = job.catch(() => {});
    return job;
  }

  async connectGame(gameId, { preserve = false, force = false, engineRecovery = false } = {}) {
    if (this.snapshot.sidebarImporting && !engineRecovery) return;
    const sameGame = this.snapshot.game?.game_id === gameId;
    const preserveEvents = preserve && sameGame && !force;
    const epoch = ++this.epoch;
    this.constraintsRequest++;
    this.directorRequest++;
    this.controller?.abort();
    this.controller = new AbortController();
    const signal = this.controller.signal;
    const oldGame = this.snapshot.game;
    this.finishedCalls = new Set();
    this.patch({
      game: preserveEvents ? oldGame : { game_id: gameId }, events: preserveEvents ? this.snapshot.events : [],
      cursor: preserveEvents ? this.snapshot.cursor : 0, revision: preserveEvents ? this.snapshot.revision : 0,
      loading: true, connected: false, call: null, preview: '', readOnly: false,
      error: null, recovery: null, narratorPending: false, lastAction: null, readWarnings: [], openFailure: false, encounterConfirmation: null,
      constraints: [], constraintHistory: [], constraintsStatus: 'idle', constraintsError: null, lastModelRequest: null,
      director: null, directorStatus: 'idle', directorError: null, directorPending: null,
      opening: null, openingStatus: 'idle', openingError: null, openingRequest: null, openingOutcomeUnknown: false,
      styleReplay: sameGame ? this.snapshot.styleReplay : null,
    });
    const endpoint = this.snapshot.endpoint;
    try {
      await this.enqueue(async () => {
        if (!this.current(epoch)) return;
        if (this.openedGameId && this.openedGameId !== gameId && endpoint.status === 'ready') {
          await this.request('/game/close', {}, { endpoint, signal });
          this.openedGameId = null;
        }
        if (!this.current(epoch)) return;
        let opened;
        try {
          opened = await this.request('/game/open', { game_id: gameId }, { endpoint, signal });
        } catch (openError) {
          if (openError?.code !== 'GAME_ALREADY_OPEN' || !this.current(epoch)) throw openError;
          await this.request('/game/close', {}, { endpoint, signal });
          this.openedGameId = null;
          if (!this.current(epoch)) return;
          opened = await this.request('/game/open', { game_id: gameId }, { endpoint, signal });
        }
        if (!this.current(epoch)) return;
        this.openedGameId = gameId;
        const changedBranch = preserveEvents && oldGame.branch_id !== opened.branch_id;
        this.patch({ game: opened, revision: opened.revision,
          styleReplay: this.snapshot.styleReplay?.game_id === opened.game_id && this.snapshot.styleReplay?.branch_id === opened.branch_id
            ? this.snapshot.styleReplay : null,
          ...(changedBranch ? { events: [], cursor: 0 } : {}) });
        await this.loadHistory(epoch, endpoint, signal);
      });
      if (!this.current(epoch)) return;
      this.patch({ loading: false, connected: true });
      void this.refreshConstraints();
      void this.refreshDirector().catch(() => null);
      void this.streamLoop(epoch, endpoint, signal);
    } catch (error) {
      if (!this.current(epoch)) return;
      this.patch({ loading: false, connected: false, openFailure: true });
      if (error.code === 'NEEDS_RECOVERY') {
        this.patch({ recovery: { gameId, snapshots: error.data.snapshots || [], message: error.message } });
      } else if (error.code === 'SCHEMA_AHEAD') {
        await this.openReadOnly(gameId);
      } else this.showError(error);
    }
  }

  current(epoch) { return epoch === this.epoch; }

  ingest(incoming, allowInherited = false) {
    const game = this.snapshot.game;
    if (!game) return;
    const events = mergeEvents(this.snapshot.events, incoming, { gameId: game.game_id, branchId: game.branch_id, allowInherited });
    const cursor = events.at(-1)?.seq || 0;
    let call = this.snapshot.call;
    let preview = this.snapshot.preview;
    for (const event of events) {
      const id = event.call_id || event.payload?.call_id;
      if (id && ['await.input', 'beat.failed'].includes(event.type)) this.finishedCalls.add(id);
      if (id && event.type === 'model.call_recorded' && event.payload?.status === 'cancelled') this.finishedCalls.add(id);
    }
    if (call && this.finishedCalls.has(call.id)) { call = null; preview = ''; }
    const projection = deriveSession(events);
    const lastInput = projection.effective.findLast(event => event.type === 'player.action');
    const awaitingCurrent = projection.latestAwait && (!lastInput || projection.latestAwait.seq > lastInput.seq);
    const narratedCurrent = projection.latestNarration && (!lastInput || projection.latestNarration.seq > lastInput.seq);
    const confirmation = this.snapshot.encounterConfirmation;
    const confirmationDone = confirmation && (projection.latestAwait?.event_id !== confirmation.awaitEventId
      || encounterAnswered(projection.latestAwait, projection));
    const directorContinued = incoming.some(event => ['narration.rendered', 'await.input'].includes(event.type));
    const directorChanged = incoming.some(event => event.type?.startsWith('director.'));
    const update = { events, cursor, call, preview, revision: events.at(-1)?.engine_revision ?? this.snapshot.revision,
      ...(confirmationDone ? { encounterConfirmation: null } : {}),
      ...(directorContinued ? { directorPending: null } : {}),
      ...(awaitingCurrent || narratedCurrent ? { narratorPending: false } : {}) };
    this.patch({ ...update, ...reconcileOpeningState({ ...this.snapshot, ...update }) });
    this.scheduleConstraints();
    if (incoming.some(event => event.type === 'engine.journey')) this.scheduleClock();
    if (directorChanged) this.scheduleDirector();
  }

  async loadHistory(epoch, endpoint, signal) {
    while (this.current(epoch)) {
      const after = this.snapshot.cursor;
      const branch = this.snapshot.game?.branch_id || 'main';
      const page = await this.request(`/events?branch=${encodeURIComponent(branch)}&after_seq=${after}&limit=200`, undefined, { endpoint, signal });
      if (!this.current(epoch)) return;
      this.ingest(page.events || [], true);
      this.patch({ revision: page.revision ?? this.snapshot.revision });
      if (!page.has_more) break;
      if (this.snapshot.cursor <= after) throw new Error('事件分页没有前进，请重新打开这一局。');
    }
  }

  async streamLoop(epoch, endpoint, signal) {
    let reconnect = false;
    while (this.current(epoch) && !signal.aborted) {
      try {
        if (reconnect) {
          const opened = await this.enqueue(() => this.request('/game/open', { game_id: this.snapshot.game.game_id }, { endpoint, signal }));
          if (!this.current(epoch)) return;
          if (opened.branch_id !== this.snapshot.game.branch_id) {
            void this.connectGame(opened.game_id, { force: true });
            return;
          }
          this.patch({ game: opened, revision: opened.revision, call: null, preview: '' });
          await this.loadHistory(epoch, endpoint, signal);
        }
        this.streamLiveFloor = null;
        const target = engineRequestTarget(endpoint, `/events/stream?after_seq=${this.snapshot.cursor}`);
        const response = await fetch(target.url, {
          headers: target.headers,
          ...(target.credentials ? { credentials: target.credentials } : {}),
          signal,
        });
        if (!response.ok) throw new EngineError(await response.json(), response.status);
        if (!response.body) throw new Error('事件连接未返回可读内容。');
        const reader = response.body.getReader();
        const decoder = new TextDecoder();
        let pending = '';
        this.patch({ connected: true });
        this.scheduleConstraints();
        try {
          while (this.current(epoch)) {
            const { value, done } = await reader.read();
            if (!this.current(epoch)) return;
            pending += decoder.decode(value || new Uint8Array(), { stream: !done });
            const lines = pending.split('\n');
            pending = lines.pop() || '';
            for (const line of lines) {
              if (line.trim()) this.frame(JSON.parse(line), epoch);
            }
            if (done) {
              if (pending.trim()) this.frame(JSON.parse(pending), epoch);
              throw new Error('事件连接已断开。');
            }
          }
        } finally { reader.cancel().catch(() => {}); reader.releaseLock(); }
      } catch (error) {
        if (!this.current(epoch) || signal.aborted) return;
        this.streamLiveFloor = null;
        this.invalidatePlayback('stream_disconnected');
        this.patch({ connected: false });
        reconnect = true;
        await new Promise(resolve => {
          const timer = setTimeout(finish, 1400);
          function finish() { clearTimeout(timer); signal.removeEventListener('abort', finish); resolve(); }
          signal.addEventListener('abort', finish, { once: true });
        });
      }
    }
  }

  frame(frame, epoch) {
    if (!this.current(epoch)) return;
    if (frame.frame === 'event') {
      if (frame.event?.game_id !== this.snapshot.game?.game_id) return;
      if (frame.event.branch_id !== this.snapshot.game.branch_id) {
        void this.connectGame(this.snapshot.game.game_id, { force: true });
        return;
      }
      const fresh = this.streamLiveFloor !== null && frame.event.seq > this.streamLiveFloor
        && !this.snapshot.events.some(event => event.event_id === frame.event.event_id);
      this.ingest([frame.event]);
      if (fresh && frame.event.type === 'narration.rendered' && !this.snapshot.loading && !this.snapshot.readOnly && this.snapshot.connected)
        for (const callback of this.liveNarrationListeners) callback(frame.event);
    } else if (frame.frame === 'engine.status') {
      const current = this.snapshot.game;
      if (this.streamLiveFloor === null && Number.isInteger(frame.last_seq)) this.streamLiveFloor = frame.last_seq;
      if (frame.game_id && frame.game_id !== current?.game_id) {
        void this.connectGame(current.game_id, { preserve: true });
      } else if (frame.branch_id && frame.branch_id !== current?.branch_id) {
        void this.connectGame(current.game_id, { force: true });
      }
    } else if (frame.frame === 'director.status') {
      const taskId = frame.task_id || this.snapshot.directorPending?.taskId;
      const probeId = frame.probe_id || this.snapshot.directorPending?.probeId;
      const reviewId = taskId || probeId || this.snapshot.directorPending?.reviewId;
      if (reviewId) this.patch({ directorPending: {
        reviewId, taskId: taskId || null, probeId: probeId || null,
        kind: probeId && !taskId ? 'probe' : 'director',
        phase: frame.phase || (probeId && !taskId ? 'probe_running' : 'director_running'),
        status: frame.status || 'running', beatId: this.snapshot.directorPending?.beatId || null,
        blocking: true, inputSaved: this.snapshot.directorPending?.inputSaved === true,
        error: frame.error || null } });
      this.scheduleDirector();
    } else if (frame.frame === 'call.status') {
      if (frame.status === 'running' && !this.finishedCalls.has(frame.call_id)) {
        this.patch({ call: { id: frame.call_id, elapsed: frame.elapsed_ms || 0,
          started: this.snapshot.call?.id === frame.call_id ? this.snapshot.call.started : Date.now() },
          directorPending: null });
      } else if (frame.status !== 'running') {
        this.finishedCalls.add(frame.call_id);
        this.patch({ lastCallStatus: { call_id: frame.call_id, status: frame.status, error: frame.error },
          ...(this.snapshot.call?.id === frame.call_id ? { call: null, preview: '' } : {}) });
      }
    } else if (frame.frame === 'call.delta' && !this.finishedCalls.has(frame.call_id)) {
      const same = this.snapshot.call?.id === frame.call_id;
      this.patch({ call: same ? this.snapshot.call : { id: frame.call_id, elapsed: 0, started: Date.now() },
        preview: (same ? this.snapshot.preview : '') + (frame.text || '') });
    }
  }

  async submit(body, isRetry = false) {
    if (this.snapshot.readOnly || this.snapshot.loading || this.snapshot.submitting || this.snapshot.sidebarImporting || this.snapshot.encounterConfirmation) return;
    const epoch = this.epoch;
    const gameId = this.snapshot.game?.game_id;
    const payload = isRetry ? body : { ...body, request_id: requestId(), expected_revision: this.snapshot.revision };
    this.patch({ submitting: true, error: null, lastAction: { body: payload, gameId } });
    try {
      const result = await this.enqueue(async () => {
        if (!this.current(epoch)) return null;
        return this.request('/input', payload);
      });
      if (!result || !this.current(epoch)) return;
      const isPin = result.journey_taken || payload.kind === 'ui' && (payload.register_pin || payload.action_narration || payload.journey_input);
      if (result.journey_taken) this.patch({ narratorPending: false });
      if (result.call_id) this.patch({ lastModelRequest: { request_id: payload.request_id, call_id: result.call_id } });
      const isEncounterAnswer = payload.kind === 'confirm' && ['begin', 'hold'].includes(payload.confirms?.choice);
      if (result.call_id && !this.finishedCalls.has(result.call_id)) {
        const same = this.snapshot.call?.id === result.call_id;
        this.patch({ call: same ? this.snapshot.call : { id: result.call_id, elapsed: 0, started: Date.now() },
          preview: same ? this.snapshot.preview : '', narratorPending: false, directorPending: null });
      } else if (result.director_review_id && !result.call_id) {
        const director = result.director || {};
        const v2 = Boolean(director.director_task_id || director.probe_id || director.v2_phase);
        this.patch({ narratorPending: false, call: null, preview: '', directorPending: {
          reviewId: result.director_review_id, taskId: director.director_task_id || (v2 ? result.director_review_id : null),
          probeId: director.probe_id || null, kind: director.probe_id && !director.director_task_id ? 'probe' : 'director',
          phase: director.v2_phase || (v2 ? 'director_running' : 'review'),
          beatId: result.beat_id || null, blocking: director.blocking !== false,
          inputSaved: director.v2_phase === 'waiting_probe',
          status: director.status || 'queued', error: director.error || null } });
        void this.refreshDirector().catch(() => null);
      } else if (!result.call_id && result.director?.v2_phase) {
        const director = result.director;
        this.patch({ narratorPending: false, call: null, preview: '', directorPending: {
          reviewId: director.director_task_id || director.probe_id || result.director_review_id || null,
          taskId: director.director_task_id || null, probeId: director.probe_id || null,
          kind: director.probe_id && !director.director_task_id ? 'probe' : 'director',
          phase: director.v2_phase, beatId: result.beat_id || null,
          blocking: director.blocking !== false,
          inputSaved: director.v2_phase === 'waiting_probe',
          status: director.status || 'waiting', error: director.error || null } });
        void this.refreshDirector().catch(() => null);
      } else if (isEncounterAnswer) {
        const projection = deriveSession(this.snapshot.events);
        const awaiting = projection.latestAwait;
        const waiting = awaiting?.payload.awaiting === 'encounter' && awaiting.payload.proposal_id === payload.confirms.proposal_id
          && !encounterAnswered(awaiting, projection);
        this.patch({ narratorPending: false, call: null, preview: '',
          encounterConfirmation: waiting ? { awaitEventId: awaiting.event_id, proposalId: payload.confirms.proposal_id } : null });
      }
      else if (!isPin && !result.call_id) {
        const projection = deriveSession(this.snapshot.events);
        const completed = Number.isInteger(result.seq) && (projection.latestAwait?.seq > result.seq
          || projection.latestNarration?.seq >= result.seq);
        this.patch({ narratorPending: !completed, call: null });
      }
      this.patch({ lastAction: null });
      return result;
    } catch (error) {
      if (this.current(epoch)) {
        if (error.code === 'REVISION_MISMATCH' && Number.isInteger(error.data.revision)) {
          this.patch({ revision: error.data.revision, lastAction: { gameId,
            body: { ...payload, request_id: requestId(), expected_revision: error.data.revision } } });
        }
        if (error.code === 'BEAT_IN_PROGRESS' && error.data.call_id) {
          this.patch({ call: { id: error.data.call_id, elapsed: 0, started: Date.now() }, lastAction: null });
        }
        this.showError(error, 'input');
      }
    } finally { if (this.current(epoch)) this.patch({ submitting: false }); }
  }

  async retrySubmission() {
    const action = this.snapshot.lastAction;
    if (action && action.gameId === this.snapshot.game?.game_id) return this.submit(action.body, true);
  }

  async cancel() {
    const callId = this.snapshot.call?.id;
    const epoch = this.epoch;
    if (!callId) return;
    try { await this.enqueue(() => this.current(epoch) ? this.request(`/call/${encodeURIComponent(callId)}/cancel`, {}) : null); }
    catch (error) { if (this.current(epoch)) this.showError(error); }
  }

  async regenerate(eventId, { confirmUnknown = false } = {}) {
    if (this.snapshot.sidebarImporting) return;
    this.invalidatePlayback('regenerate');
    const epoch = this.epoch, game = this.snapshot.game;
    const freshRequest = requestId();
    this.patch({ submitting: true, error: null });
    try {
      const result = await this.enqueue(() => this.current(epoch) ? this.request('/regenerate', { target_event_id: eventId, request_id: freshRequest,
        ...(confirmUnknown ? { confirm_unknown: true } : {}) }) : null);
      if (this.current(epoch) && result?.request_id === freshRequest && game?.game_id
          && this.snapshot.game?.game_id === game.game_id && this.snapshot.game?.branch_id === game.branch_id) {
        const replay = regenerationStyleReplay(result.style_replay);
        this.patch({ styleReplay: replay ? { ...replay, request_id: freshRequest, target_event_id: eventId,
          call_id: result.call_id || null, game_id: game.game_id, branch_id: game.branch_id } : null });
      }
      if (this.current(epoch) && result?.call_id) this.patch({ lastModelRequest: { request_id: freshRequest, call_id: result.call_id } });
      if (this.current(epoch) && result?.call_id && !this.finishedCalls.has(result.call_id)) {
        const same = this.snapshot.call?.id === result.call_id;
        this.patch({ call: same ? this.snapshot.call : { id: result.call_id, elapsed: 0, started: Date.now() },
          preview: same ? this.snapshot.preview : '' });
      }
    } catch (error) { if (this.current(epoch)) this.showError(error); }
    finally { if (this.current(epoch)) this.patch({ submitting: false }); }
  }

  dismissStyleReplay(originalRequestId) {
    if (this.snapshot.styleReplay?.request_id === originalRequestId) this.patch({ styleReplay: null });
  }

  async openReadOnly(gameId) {
    if (this.snapshot.sidebarImporting) return;
    const epoch = ++this.epoch;
    this.constraintsRequest++;
    this.directorRequest++;
    this.controller?.abort();
    this.patch({ loading: true, error: null, recovery: null, call: null, preview: '', openFailure: false, encounterConfirmation: null, styleReplay: null,
      constraints: [], constraintHistory: [], constraintsStatus: 'idle', constraintsError: null,
      director: null, directorStatus: 'idle', directorError: null, directorPending: null });
    try {
      const response = await this.host.game.readEvents(gameId);
      if (!this.current(epoch)) return;
      if (response.ok === false) throw new EngineError(response);
      const events = mergeEvents([], response.events || [], { gameId, allowInherited: true });
      this.patch({ game: { game_id: gameId, branch_id: response.branch_id || events.at(-1)?.branch_id || 'main' },
        events, cursor: events.at(-1)?.seq || 0, readOnly: true, loading: false, connected: false,
        readWarnings: response.warnings || [], lastAction: null });
    } catch (error) { if (this.current(epoch)) { this.showError(error); this.patch({ loading: false }); } }
  }

  async restore(snapshotId) {
    if (this.snapshot.sidebarImporting) return;
    const gameId = this.snapshot.recovery?.gameId || this.snapshot.game?.game_id;
    this.patch({ loading: true, error: null });
    try {
      await this.enqueue(() => this.request('/game/restore', {
        game_id: gameId, snapshot_id: snapshotId, new_branch_id: `recovery-${Date.now()}`, request_id: requestId(),
      }));
      await this.connectGame(gameId, { force: true });
    } catch (error) { this.showError(error); this.patch({ loading: false }); }
  }

  clearError() { this.patch({ error: null }); }
  showError(error, scope = 'game') {
    this.patch({ error: { message: error.name === 'AbortError' ? '连接暂时没有回应。可以重新提交同一次输入。' : error.message,
      code: error.code, data: error.data, rule_code: error.rule_code || error.data?.rule_code, scope } });
  }
}
