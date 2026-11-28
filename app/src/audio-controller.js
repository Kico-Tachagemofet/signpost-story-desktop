import { effectiveEvents } from './events.js';
import { sourceUnits, isEnglishAudioText } from './speech.js';

export const DEFAULT_SPEECH = Object.freeze({ enabled: false, autoplay: false, narration: false, model: 'eleven_v4', key_ref: null,
  voices: { default: '', narrator: '', Leon: '', Ada: '' }, stability: 0.5, similarity_boost: 0.6, playback_rate: 1 });
const terminal = new Set(['ready', 'failed', 'cancelled']);
const initialState = () => ({ enabled: false, autoplay: false, narration: false, loaded: false, status: 'idle',
  eventId: null, span: null, speaker: null, kind: null, text: '', error: '', errorCode: null, jobId: null,
  queueLength: 0, playbackRate: 1, cached: false, retrying: false, retryMode: null, preview: false });
const identifier = () => `voice-${globalThis.crypto.randomUUID()}`;
const sourceKey = (event, span, branch) => `${event.game_id}:${branch || event.branch_id}:${event.event_id}:${span.start}:${span.end}`;
const speechError = {
  SPEECH_DISABLED: '请先在设置中启用朗读。', SPEECH_KEY_MISSING: '请先在朗读设置中保存 ElevenLabs API 密钥。',
  VOICE_MISSING: '请先为这个角色或默认角色选择声音。', VOICE_NOT_CONFIGURED: '请先为这个角色或默认角色选择声音。',
  NARRATION_DISABLED: '旁白朗读尚未开启。', TRANSLATION_NOT_CONFIGURED: '请先配置独立的旁白翻译模型。',
  MODEL_UNAVAILABLE: '当前账户暂不能使用 Eleven v4，请检查账户能力。', SOURCE_STALE: '这段正文已被替换或撤回，旧朗读已停止。',
  OUTCOME_UNKNOWN: '上次生成结果未确认。普通点播不会再次生成；需要时可明确发起新请求。',
  CANCELLED: '本次朗读已停止。', AUDIO_UNAVAILABLE: '音频暂不可用，请重新点播。',
  SPEECH_AUTH_FAILED: 'ElevenLabs 密钥或账户权限不可用，请在设置中检查。', SPEECH_RATE_LIMITED: '语音服务暂时达到调用上限，请稍后再试。',
  VOICE_UNAVAILABLE: '所选声音暂不可用，请刷新声音列表。', VOICE_NOT_SELECTED: '请先选择有效的声音。',
  TRANSLATION_FAILED: '英文旁白未生成，请检查独立翻译模型与密钥。', TRANSLATION_INVALID: '翻译没有返回完整的英文旁白。',
  SPEECH_TEXT_INVALID: '这一段没有通过英文朗读检查。', INTERRUPTED: '上次准备已中断，没有自动重新请求。',
};
export function voiceError(error) {
  const code = error?.code || error?.error?.code;
  return speechError[code] || (typeof error?.detail === 'string' ? error.detail : typeof error?.data?.detail === 'string' ? error.data.detail : '朗读暂未完成，请检查连接与声音设置。');
}

export class AudioController {
  constructor(client, { host = client.host, audioFactory = () => new Audio(), createObjectURL = blob => URL.createObjectURL(blob),
    revokeObjectURL = url => URL.revokeObjectURL(url), pollMs = 300, maxPollMs = 180000, maxQueue = 64 } = {}) {
    Object.assign(this, { client, host, audioFactory, createObjectURL, revokeObjectURL, pollMs, maxPollMs, maxQueue });
    this.listeners = new Set(); this.snapshot = initialState(); this.settings = { speech: DEFAULT_SPEECH };
    this.epoch = 0; this.queue = []; this.attempts = new Map(); this.audio = null; this.url = null;
    this.current = null; this.context = null; this.abort = null; this.seenAuto = new Set(); this.disposed = false;
    this.configRevision = 0;
  }
  subscribe = callback => { this.listeners.add(callback); return () => this.listeners.delete(callback); };
  getSnapshot = () => this.snapshot;
  patch(values) { this.snapshot = { ...this.snapshot, ...values }; for (const callback of this.listeners) callback(); }
  async start() {
    if (this.unsubscribe) return;
    this.disposed = false;
    this.unsubscribe = this.client.subscribe(() => this.reconcile());
    this.unsubscribeLive = this.client.subscribeLiveNarrations?.(event => this.autoplayEvent(event));
    this.unsubscribeInvalidation = this.client.subscribePlaybackInvalidation?.(() => this.stop());
    this.reconcile();
    const before = this.configRevision;
    try { const saved = await this.host.settings.get(); if (before === this.configRevision) this.configure(saved); }
    catch { if (!this.disposed) this.patch({ loaded: true }); }
  }
  dispose() { this.disposed = true; this.stop(); this.unsubscribe?.(); this.unsubscribeLive?.(); this.unsubscribeInvalidation?.(); this.unsubscribe = null; this.listeners.clear(); }
  contextKey() {
    const state = this.client.getSnapshot();
    const scene = effectiveEvents(state.events || []).findLast(event => ['scene.entered', 'scene.left'].includes(event.type));
    return JSON.stringify([this.client.epoch, state.endpoint?.status, state.endpoint?.port, state.game?.game_id, state.game?.branch_id,
      state.readOnly, state.loading, scene?.event_id]);
  }
  reconcile() {
    const state = this.client.getSnapshot();
    if (state.settings && state.settings !== this.lastSettings) this.configure(state.settings);
    const context = this.contextKey();
    if (this.context !== null && context !== this.context) this.stop();
    this.context = context;
    if (this.current?.event && !effectiveEvents(state.events || []).some(event => event.event_id === this.current.event.event_id
        && event.payload?.prose === this.current.event.payload?.prose)) this.stop();
  }
  configure(settings, { credentialsChanged = false } = {}) {
    if (!settings || this.disposed) return;
    this.configRevision += 1;
    const speech = { ...DEFAULT_SPEECH, ...(settings.speech || {}), voices: { ...DEFAULT_SPEECH.voices, ...(settings.speech?.voices || {}) } };
    const signature = JSON.stringify({ ...speech, playback_rate: undefined, autoplay: undefined,
      translator: settings.roles?.speech_translation || null, providers: settings.providers || [] });
    const changed = Boolean(this.signature && signature !== this.signature);
    if (changed || credentialsChanged || (this.settings.speech.autoplay && !speech.autoplay)) this.stop();
    // The server invalidates job handles when synthesis configuration changes.
    // A later explicit click rechecks its durable cache/dedup gate; it does not
    // revive a cancelled handle or automatically start another paid request.
    if (changed || credentialsChanged) this.attempts.clear();
    this.signature = signature; this.settings = { ...settings, speech }; this.lastSettings = settings;
    if (this.audio) this.audio.playbackRate = speech.playback_rate;
    this.patch({ enabled: speech.enabled, autoplay: speech.autoplay, narration: speech.narration, playbackRate: speech.playback_rate, loaded: true });
  }
  eligibility(unit) {
    const speech = this.settings.speech;
    if (!speech.enabled) return { ok: false, code: 'SPEECH_DISABLED' };
    if (!speech.key_ref?.name) return { ok: false, code: 'SPEECH_KEY_MISSING' };
    if (unit.kind === 'narration' && !speech.narration) return { ok: false, code: 'NARRATION_DISABLED' };
    const voice = speech.voices[unit.kind === 'narration' ? 'narrator' : unit.speaker] || speech.voices.default;
    if (!voice) return { ok: false, code: 'VOICE_MISSING' };
    return { ok: true };
  }
  units(event, paragraph = null) {
    return sourceUnits(event?.payload || {}).filter(unit => (this.settings.speech.narration || unit.kind === 'dialogue')
      && (!paragraph || unit.prose_span.start >= paragraph.start && unit.prose_span.end <= paragraph.end));
  }
  playParagraph(event, paragraph) { return this.play(event, this.units(event, paragraph), `paragraph:${paragraph.start}:${paragraph.end}`); }
  playBeat(event) { return this.play(event, this.units(event), 'beat'); }
  async play(event, units, mode) {
    if (!this.settings.speech.enabled) { this.patch({ error: voiceError({ code: 'SPEECH_DISABLED' }), errorCode: 'SPEECH_DISABLED' }); return; }
    const state = this.client.getSnapshot();
    if (state.game?.game_id !== event?.game_id || !effectiveEvents(state.events || []).some(current => current.event_id === event.event_id && current.payload?.prose === event.payload?.prose)) {
      this.patch({ error: voiceError({ code: 'SOURCE_STALE' }), errorCode: 'SOURCE_STALE' }); return;
    }
    if (!units.length) { this.patch({ error: this.settings.speech.narration ? '这段没有可确认的朗读来源。' : '这段没有角色台词；可在设置中单独开启旁白。' }); return; }
    if (units.length > this.maxQueue) { this.patch({ error: '这一拍较长，请逐段点播。' }); return; }
    const branch = this.client.getSnapshot().game?.branch_id || event.branch_id;
    const selection = `${event.game_id}:${branch}:${event.event_id}:${mode}`;
    if (this.current?.selection === selection && ['preparing', 'translating', 'generating'].includes(this.snapshot.status)) return;
    if (this.current?.selection === selection && this.audio && ['playing', 'paused'].includes(this.snapshot.status)) return this.togglePause();
    this.stop();
    this.queue = units.map(unit => ({ event, unit, selection, branch, automatic: false }));
    return this.next();
  }
  autoplayEvent(event) {
    const key = `${event.game_id}:${event.branch_id}:${event.event_id}`;
    if (this.seenAuto.has(key)) return;
    this.seenAuto.add(key);
    if (this.seenAuto.size > 2000) this.seenAuto.delete(this.seenAuto.values().next().value);
    const state = this.client.getSnapshot();
    if (!this.settings.speech.enabled || !this.settings.speech.autoplay || state.readOnly || state.loading || !state.connected || this.disposed) return;
    const units = this.units(event);
    if (!units.length || units.some(unit => !this.eligibility(unit).ok)) return;
    if (this.queue.length + units.length > this.maxQueue) { this.patch({ error: '后续朗读较多，较新的拍请手动点播。' }); return; }
    this.queue.push(...units.map(unit => ({ event, unit, selection: `${key}:auto`, branch: state.game?.branch_id || event.branch_id, automatic: true })));
    this.patch({ queueLength: this.queue.length });
    if (!this.current && this.snapshot.status === 'idle') void this.next();
  }
  async preview(voiceId) {
    if (!this.settings.speech.enabled || !this.settings.speech.key_ref?.name || !voiceId) {
      this.patch({ error: voiceError({ code: !this.settings.speech.enabled ? 'SPEECH_DISABLED' : !this.settings.speech.key_ref?.name ? 'SPEECH_KEY_MISSING' : 'VOICE_MISSING' }) }); return;
    }
    this.stop(); this.queue = [{ previewVoice: voiceId, selection: `preview:${voiceId}` }]; return this.next();
  }
  async next() {
    const entry = this.queue.shift();
    if (!entry || this.disposed || !this.settings.speech.enabled) { this.current = null; this.patch({ status: 'idle', queueLength: 0, eventId: null, span: null, text: '', jobId: null }); return; }
    if (entry.unit) {
      const allowed = this.eligibility(entry.unit);
      if (!allowed.ok) { this.queue = []; this.patch({ status: 'failed', error: voiceError(allowed), errorCode: allowed.code }); return; }
    }
    this.current = entry;
    entry.phase = 'submitting'; entry.terminalStatus = null; entry.readyJob = null;
    const epoch = this.epoch, endpoint = this.client.getSnapshot().endpoint;
    const key = `${this.signature}|${entry.previewVoice ? `preview:${entry.previewVoice}` : sourceKey(entry.event, entry.unit.prose_span, entry.branch)}`;
    let attempt = this.attempts.get(key);
    if (!attempt) {
      attempt = { requestId: identifier(), jobId: null, retryRequestId: null }; this.attempts.set(key, attempt);
      if (this.attempts.size > 256) this.attempts.delete(this.attempts.keys().next().value);
    }
    entry.attempt = attempt; entry.endpoint = endpoint;
    this.abort = new AbortController();
    this.patch({ status: 'preparing', eventId: entry.event?.event_id || null, span: entry.unit?.prose_span || null,
      speaker: entry.unit?.speaker || '试听', kind: entry.unit?.kind || null, text: '', error: '', errorCode: null,
      jobId: attempt.jobId, queueLength: this.queue.length, cached: false, retryMode: null, preview: Boolean(entry.previewVoice) });
    try {
      let response;
      if (entry.retryParent) {
        attempt.retryRequestId ||= identifier();
        response = await this.client.request(`/speech/jobs/${encodeURIComponent(entry.retryParent)}/retry`, { request_id: attempt.retryRequestId }, { endpoint });
      } else if (attempt.jobId) response = await this.client.request(`/speech/jobs/${encodeURIComponent(attempt.jobId)}`, undefined, { endpoint });
      else response = await this.client.request(entry.previewVoice ? '/speech/preview' : '/speech/jobs', entry.previewVoice
        ? { request_id: attempt.requestId, voice_id: entry.previewVoice }
        : { request_id: attempt.requestId, game_id: entry.event.game_id, branch_id: entry.branch,
          event_id: entry.event.event_id, prose_span: entry.unit.prose_span }, { endpoint });
      let job = response?.job;
      if (!job?.job_id || !['queued', 'translating', 'generating', 'ready', 'failed', 'cancelled'].includes(job.status)) throw { code: 'INVALID_JOB' };
      attempt.jobId = job.job_id;
      delete entry.retryParent;
      if (!this.active(epoch, entry)) { this.cancelJob(job, endpoint); return; }
      const deadline = Date.now() + this.maxPollMs;
      entry.phase = 'polling';
      while (!terminal.has(job.status)) {
        this.patch({ jobId: job.job_id, status: job.status === 'queued' ? 'preparing' : job.status });
        await this.wait(this.pollMs, this.abort.signal);
        if (!this.active(epoch, entry)) return;
        if (Date.now() > deadline) throw { code: 'OUTCOME_UNKNOWN' };
        response = await this.client.request(`/speech/jobs/${encodeURIComponent(job.job_id)}`, undefined, { signal: this.abort.signal, endpoint });
        if (!this.active(epoch, entry)) return;
        job = response?.job;
        if (!job?.job_id || job.job_id !== attempt.jobId || !['queued', 'translating', 'generating', 'ready', 'failed', 'cancelled'].includes(job.status)) throw { code: 'INVALID_JOB' };
      }
      if (job.status !== 'ready') { entry.terminalStatus = job.status; throw job.error || { code: 'CANCELLED' }; }
      if (!job.audio_id || !isEnglishAudioText(job.text)) throw { code: 'SPEECH_TEXT_INVALID' };
      if (entry.unit && (job.kind !== entry.unit.kind || job.speaker !== entry.unit.speaker
          || job.prose_span?.start !== entry.unit.prose_span.start || job.prose_span?.end !== entry.unit.prose_span.end)) throw { code: 'SOURCE_STALE' };
      entry.phase = 'audio'; entry.readyJob = job;
      this.patch({ jobId: job.job_id, text: job.text, cached: Boolean(job.cached) });
      const { blob } = await this.client.requestAudio(`/speech/audio/${encodeURIComponent(job.audio_id)}`, { signal: this.abort.signal, endpoint });
      if (!this.active(epoch, entry)) return;
      this.releaseAudio();
      const url = this.createObjectURL(blob), audio = this.audioFactory(); this.url = url; this.audio = audio;
      audio.src = url; audio.playbackRate = this.settings.speech.playback_rate;
      audio.onended = () => { if (this.active(epoch, entry)) { this.releaseAudio(); this.current = null; void this.next(); } };
      audio.onerror = () => { if (this.active(epoch, entry)) this.fail({ code: 'AUDIO_UNAVAILABLE' }, entry); };
      audio.onplaying = () => { if (this.active(epoch, entry)) this.patch({ status: 'playing', error: '' }); };
      try { await audio.play(); if (this.active(epoch, entry)) this.patch({ status: 'playing' }); }
      catch (error) {
        if (this.active(epoch, entry) && error?.name === 'NotAllowedError') this.patch({ status: 'paused', error: '音频已准备好，点“继续播放”即可收听。' });
        else throw error;
      }
    } catch (error) {
      // Only epoch-changing user cancellation is silent. A request's own
      // timeout also throws AbortError, but must leave a recoverable UI state.
      if (this.active(epoch, entry)) this.fail(typeof error?.code === 'string' ? error : { code: 'OUTCOME_UNKNOWN' }, entry);
    }
  }
  active(epoch, entry) { return !this.disposed && this.epoch === epoch && this.current === entry && this.settings.speech.enabled; }
  fail(error, entry) {
    this.releaseAudio(); this.queue = [];
    const retryMode = entry?.phase === 'audio' ? 'audio' : entry?.terminalStatus ? 'generation' : 'confirm';
    this.patch({ status: 'failed', error: retryMode === 'audio' ? '音频已生成，读取或播放暂未完成。可以重试同一份音频。' : voiceError(error), errorCode: error?.code || null,
      jobId: entry?.attempt?.jobId || null, queueLength: 0, retrying: false, retryMode });
  }
  async resumeExisting() {
    const previous = this.current;
    if (!previous || this.snapshot.status !== 'failed' || this.snapshot.retryMode === 'generation' || this.snapshot.retrying || !this.settings.speech.enabled) return;
    this.stop(); const entry = { ...previous }; this.queue = [entry]; this.patch({ retrying: true });
    try { await this.next(); } finally { if (this.current === entry) this.patch({ retrying: false }); }
  }
  async retry() {
    const previous = this.current;
    if (!previous || !this.snapshot.jobId || this.snapshot.status !== 'failed' || this.snapshot.retryMode !== 'generation' || this.snapshot.retrying || !this.settings.speech.enabled) return;
    const parent = this.snapshot.jobId;
    const retryId = previous.attempt.retryParentId === parent ? previous.attempt.retryRequestId || identifier() : identifier();
    this.stop();
    const entry = { ...previous, retryParent: parent };
    entry.attempt.retryRequestId = retryId;
    entry.attempt.retryParentId = parent;
    this.queue = [entry]; this.patch({ retrying: true });
    try { await this.next(); } finally { if (this.current === entry) this.patch({ retrying: false }); }
  }
  async togglePause() {
    if (!this.audio) return;
    if (this.snapshot.status === 'playing') { this.audio.pause(); this.patch({ status: 'paused' }); }
    else if (this.snapshot.status === 'paused') {
      const epoch = this.epoch, entry = this.current;
      try { await this.audio.play(); if (this.active(epoch, entry)) this.patch({ status: 'playing', error: '' }); }
      catch { if (this.active(epoch, entry)) this.patch({ error: '暂时无法播放，请再点一次继续。' }); }
    }
  }
  cancelJob(job, endpoint) {
    const id = typeof job === 'string' ? job : job?.job_id;
    if (id) void this.client.request(`/speech/jobs/${encodeURIComponent(id)}/cancel`, {}, { endpoint }).catch(() => {});
  }
  stop() {
    const old = this.current;
    this.epoch++; this.abort?.abort(); this.abort = null; this.releaseAudio(); this.queue = []; this.current = null;
    if (old?.attempt?.jobId && !old.terminalStatus && old.phase !== 'audio') this.cancelJob(old.attempt.jobId, old.endpoint);
    this.patch({ status: 'idle', eventId: null, span: null, speaker: null, text: '', error: '', errorCode: null, jobId: null, queueLength: 0, retrying: false, retryMode: null, preview: false });
  }
  releaseAudio() {
    const audio = this.audio; this.audio = null;
    if (audio) { audio.onended = null; audio.onerror = null; audio.onplaying = null; audio.pause(); if (audio.removeAttribute) audio.removeAttribute('src'); else audio.src = ''; audio.load?.(); }
    if (this.url) { this.revokeObjectURL(this.url); this.url = null; }
  }
  wait(milliseconds, signal) {
    return new Promise(resolve => {
      const finish = () => { clearTimeout(timer); signal.removeEventListener('abort', finish); resolve(); };
      const timer = setTimeout(finish, milliseconds); signal.addEventListener('abort', finish, { once: true });
      if (signal.aborted) finish();
    });
  }
}
