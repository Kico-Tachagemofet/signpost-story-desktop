// Layout editing is local metadata. Only Sidebar's separate draw action draws.
const same = (a, b) => Boolean(a && b && ['id', 'version', 'hash'].every(k => a[k] === b[k]));
export const spreadSelection = value => value ? { id: value.id, version: value.version, hash: value.hash } : null;
const known = new Set(['SPREAD_INVALID', 'SPREAD_CHANGED', 'SPREAD_REQUEST_REUSED', 'SPREAD_LIBRARY_FULL', 'VALIDATION']);
const messages = {
  SPREAD_INVALID: '请检查牌阵名称、牌位和标签。', SPREAD_MISSING: '所选牌阵版本不在本机，请重新选择。',
  SPREAD_CHANGED: '牌阵已有新版本；草稿保留，请重新读取后再保存。',
  SPREAD_REQUEST_REUSED: '原保存请求已用于其他内容，请先查询原结果。',
  SPREAD_SAVE_PENDING: '本次牌阵尚待本地保存，请查询原操作并恢复文件。',
  SPREAD_SAVE_CONFLICT: '待保存资料与当前原件不一致，已保留原文件。',
  SPREAD_LIBRARY_INVALID: '牌阵库需要检查，原文件保留；本次没有改用其他牌阵。',
  SPREAD_LIBRARY_FULL: '牌阵库已达到本地上限，请保留原件后整理。',
};
function checked(value) {
  if (!value || value.ok === false) throw Object.assign(new Error('layout request failed'), { code: value?.error?.code || value?.error || 'CONNECTION_UNKNOWN' });
  return value;
}
const failure = value => messages[value?.code] || '暂时无法确认牌阵保存结果，请查询原操作。';

export class SpreadController {
  constructor(host, options = {}) {
    this.api = host?.spreads; this.listeners = new Set(); this.generation = 0; this.sequence = 0; this.selectSequence = 0;
    this.makeId = options.makeId || (() => 'spread-save-' + crypto.randomUUID());
    this.storage = options.storage === undefined ? globalThis.localStorage : options.storage;
    this.snapshot = { spreads: [], selected: null, loading: false, error: null, attempt: null, checking: false, recovering: false };
  }
  subscribe = fn => { this.listeners.add(fn); return () => this.listeners.delete(fn); };
  getSnapshot = () => this.snapshot;
  patch(update) { this.snapshot = { ...this.snapshot, ...update }; for (const fn of this.listeners) fn(); }
  pointer(key, value) {
    try {
      if (arguments.length === 1) return JSON.parse(this.storage?.getItem('spirit-spreads/1:' + key) || 'null');
      this.storage?.setItem('spirit-spreads/1:' + key, JSON.stringify(value));
    } catch { /* Local author files remain the authority. */ }
  }
  setContext(key) {
    if (key === this.context) return;
    this.context = key; this.generation++; this.sequence++; this.selectSequence++;
    this.patch({ spreads: [], selected: null, error: null, loading: false, attempt: null, checking: false, recovering: false });
    if (this.api) void this.refresh();
  }
  dispose() { this.generation++; this.sequence++; this.selectSequence++; }
  async refresh() {
    if (!this.api) return;
    const generation = this.generation, seq = ++this.sequence, selectionSeq = this.selectSequence;
    this.patch({ loading: true });
    try {
      const result = checked(await this.api.list());
      if (generation !== this.generation || seq !== this.sequence) return;
      this.patch({ spreads: result.spreads, loading: false, error: null });
      if (result.save) this.patch({ attempt: { ...result.save, state: 'pending' } });
      else if (!this.snapshot.attempt) {
        const pointer = this.pointer('save');
        if (typeof pointer?.request_id === 'string') {
          this.patch({ attempt: { request_id: pointer.request_id, state: 'unknown' } });
          void this.checkResult();
        }
      }
      if (!this.snapshot.selected && selectionSeq === this.selectSequence) {
        const selected = this.pointer('selection');
        if (selected) await this.select(selected);
        else {
          const builtin = result.spreads.find(row => row.id === 'lite_six');
          if (builtin) await this.select(spreadSelection(builtin));
        }
      }
    } catch (error) {
      if (generation === this.generation && seq === this.sequence) this.patch({ loading: false, error: failure(error), selected: null });
    }
  }
  async select(selection) {
    const generation = this.generation, seq = ++this.selectSequence;
    // Selection is unavailable until the exact version is verified. A bad saved
    // pointer never falls back to the built-in six positions.
    this.patch({ selected: null });
    try {
      const result = checked(await this.api.read(structuredClone(selection)));
      if (generation !== this.generation || seq !== this.selectSequence) return;
      if (!same(selection, result.spread)) throw { code: 'SPREAD_CHANGED' };
      this.patch({ selected: result.spread, error: null }); this.pointer('selection', spreadSelection(result.spread));
    } catch (error) {
      if (generation === this.generation && seq === this.selectSequence) this.patch({ selected: null, error: failure(error) });
    }
  }
  async save(fields) {
    if (!this.api || ['submitting', 'unknown', 'pending'].includes(this.snapshot.attempt?.state)) return;
    const generation = this.generation, body = structuredClone({ ...fields, request_id: this.makeId() });
    const attempt = { request_id: body.request_id, state: 'submitting' };
    this.pointer('save', { request_id: body.request_id }); this.patch({ attempt, error: null });
    try {
      const result = checked(await this.api.save(body));
      if (generation !== this.generation || this.snapshot.attempt?.request_id !== body.request_id) return;
      if (result.request_id !== body.request_id) throw { code: 'SPREAD_SAVE_CONFLICT' };
      this.patch({ attempt: { ...result, state: result.status === 'committed' ? 'complete' : result.status === 'pending' ? 'pending' : 'unknown' } });
      if (result.status === 'committed') {
        this.patch({ selected: result.spread }); this.pointer('selection', spreadSelection(result.spread));
      }
      await this.refresh();
    } catch (error) {
      if (generation === this.generation && this.snapshot.attempt?.request_id === body.request_id) {
        this.patch({ attempt: { ...attempt, state: known.has(error?.code) ? 'not_started' : 'unknown' }, error: failure(error) });
      }
    }
  }
  async checkResult() {
    const attempt = this.snapshot.attempt;
    if (!attempt || this.snapshot.checking || attempt.state === 'submitting') return;
    const generation = this.generation; this.patch({ checking: true });
    try {
      const result = checked(await this.api.status({ request_id: attempt.request_id }));
      if (generation !== this.generation || this.snapshot.attempt?.request_id !== attempt.request_id) return;
      if (result.request_id !== attempt.request_id) throw { code: 'SPREAD_SAVE_CONFLICT' };
      this.patch({ checking: false, attempt: { ...result, state: result.status === 'committed' ? 'complete' : result.status === 'pending' ? 'pending' : result.status === 'not_recorded' ? 'not_recorded' : 'unknown' } });
      if (result.status === 'committed') await this.refresh();
    } catch (error) {
      if (generation === this.generation && this.snapshot.attempt?.request_id === attempt.request_id) this.patch({ checking: false, error: failure(error) });
    }
  }
  async recover() {
    const attempt = this.snapshot.attempt;
    if (this.snapshot.recovering || attempt?.state !== 'pending' || !attempt.material_sha256) return;
    const generation = this.generation; this.patch({ recovering: true });
    try {
      const result = checked(await this.api.recover({ request_id: attempt.request_id, expected_material_sha256: attempt.material_sha256 }));
      if (generation !== this.generation || this.snapshot.attempt?.request_id !== attempt.request_id) return;
      if (result.request_id !== attempt.request_id || result.status !== 'committed') throw { code: 'SPREAD_SAVE_PENDING' };
      this.patch({ recovering: false, attempt: { ...result, state: 'complete' }, selected: result.spread, error: null });
      this.pointer('selection', spreadSelection(result.spread)); await this.refresh();
    } catch (error) {
      if (generation === this.generation && this.snapshot.attempt?.request_id === attempt.request_id) this.patch({ recovering: false, error: failure(error) });
    }
  }
}
