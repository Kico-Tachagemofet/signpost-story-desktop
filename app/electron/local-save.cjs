'use strict';
// A local-only journal. Secret callers provide encrypted bytes; this module
// never receives an encryption key or forwards journal payloads through IPC.
const fs = require('node:fs');
const crypto = require('node:crypto');
const { atomicWrite, removeFile } = require('./file-save.cjs');
const OP = /^[A-Za-z0-9][A-Za-z0-9_.:-]{0,159}$/;
const HASH = /^[a-f0-9]{64}$/;
const hash = bytes => crypto.createHash('sha256').update(bytes).digest('hex');
const MAX_BYTES = 8 * 1024 * 1024;

function operationId(value) {
  const id = value ?? crypto.randomUUID();
  if (typeof id !== 'string' || !OP.test(id)) throw Object.assign(new Error('保存操作编号需要检查'), { code: 'LOCAL_SAVE_INVALID' });
  return id;
}
function readJson(filename) {
  try {
    if (fs.statSync(filename).size > MAX_BYTES * 2) throw new Error('Local save journal too large');
    return JSON.parse(fs.readFileSync(filename, 'utf8'));
  } catch (error) { if (error.code === 'ENOENT') return null; throw error; }
}
function fileHash(filename) {
  try { return hash(fs.readFileSync(filename)); }
  catch (error) { if (error.code === 'ENOENT') return null; throw error; }
}

class LocalSave {
  constructor(filename, kind) {
    this.filename = filename; this.kind = kind;
    this.pendingFile = filename + '.save-pending.json';
    this.receiptsFile = filename + '.save-receipts.json';
    this.memory = new Map();
  }
  pending() {
    const row = readJson(this.pendingFile);
    if (!row) return null;
    if (row.v !== 1 || row.kind !== this.kind || !OP.test(row.operation_id || '')
        || !(row.base_sha256 === null || HASH.test(row.base_sha256 || '')) || !HASH.test(row.new_sha256 || '')
        || typeof row.payload_b64 !== 'string') throw new Error('Invalid local save journal');
    const bytes = Buffer.from(row.payload_b64, 'base64');
    if (bytes.length > MAX_BYTES || bytes.toString('base64') !== row.payload_b64 || hash(bytes) !== row.new_sha256) throw new Error('Invalid local save payload');
    return row;
  }
  receipts() {
    const saved = readJson(this.receiptsFile);
    if (!saved) return [];
    if (saved.v !== 1 || saved.kind !== this.kind || !Array.isArray(saved.operations) || saved.operations.length > 64
        || saved.operations.some(row => !OP.test(row.operation_id || '') || row.status !== 'committed' || !HASH.test(row.new_sha256 || ''))) throw new Error('Invalid local save receipts');
    return saved.operations;
  }
  remember(row) {
    this.memory.set(row.operation_id, row);
    while (this.memory.size > 64) this.memory.delete(this.memory.keys().next().value);
    return this.public(row);
  }
  public(row) {
    return { ok: true, kind: this.kind, operation_id: row.operation_id ?? null, status: row.status,
      ...(row.reason ? { reason: row.reason } : {}), ...(row.cleanup_pending ? { cleanup_pending: true } : {}),
      ...(row.warning ? { warning: row.warning } : {}) };
  }
  status(id = null) {
    if (id !== null) operationId(id);
    try {
      const pending = this.pending();
      if (pending && (id === null || pending.operation_id === id)) {
        const current = fileHash(this.filename);
        return this.public({ operation_id: pending.operation_id,
          status: current === pending.new_sha256 ? 'committed' : current === pending.base_sha256 ? 'pending' : 'conflict',
          cleanup_pending: current === pending.new_sha256,
          reason: current === pending.base_sha256 ? 'LOCAL_SAVE_PENDING' : current === pending.new_sha256 ? 'LOCAL_SAVE_STATUS_PENDING' : 'LOCAL_SAVE_BASE_CHANGED' });
      }
      const found = id ? this.memory.get(id) || this.receipts().find(row => row.operation_id === id)
        : [...this.memory.values()].at(-1) || this.receipts().at(-1);
      if (found) return this.public(found);
      return this.public({ operation_id: id, status: id ? 'unknown' : 'idle', reason: id ? 'operation_not_recorded' : null });
    } catch {
      const known = id ? this.memory.get(id) : [...this.memory.values()].at(-1);
      if (known?.status === 'committed') return this.public({ ...known, warning: 'LOCAL_SAVE_STATUS_UNKNOWN' });
      return this.public({ operation_id: id, status: 'unknown', reason: 'LOCAL_SAVE_STATE_UNREADABLE' });
    }
  }
  preflight(id) {
    const known = this.status(id);
    // A mutation cannot reuse a recorded identity as a new success. We retain
    // no plaintext intent or low-entropy secret digest to compare bodies.
    // The dedicated status/recover APIs still return the original outcome.
    if (known.status !== 'unknown') return { ...known, ok: false, replayed: true,
      error: 'LOCAL_SAVE_REQUEST_RECORDED', query_original: true,
      detail: '本次请求已有保存记录，请先查询原结果。新的修改请明确重新保存。' };
    if (known.reason !== 'operation_not_recorded') return { ...known, ok: false, error: 'LOCAL_SAVE_UNKNOWN' };
    try {
      const pending = this.pending();
      if (pending) return { ...this.status(pending.operation_id), ok: false, error: 'LOCAL_SAVE_PENDING', requested_operation_id: id };
      return null;
    } catch { return { ...known, ok: false, error: 'LOCAL_SAVE_UNKNOWN' }; }
  }
  finish(row) {
    let warning;
    this.remember({ operation_id: row.operation_id, status: 'committed', new_sha256: row.new_sha256 });
    try {
      const operations = this.receipts().filter(item => item.operation_id !== row.operation_id);
      operations.push({ operation_id: row.operation_id, status: 'committed', new_sha256: row.new_sha256 });
      atomicWrite(this.receiptsFile, JSON.stringify({ v: 1, kind: this.kind, operations: operations.slice(-64) }));
      removeFile(this.pendingFile);
    } catch { warning = 'LOCAL_SAVE_STATUS_PENDING'; }
    return { ...this.public({ operation_id: row.operation_id, status: 'committed', warning }), committed: true };
  }
  save(contents, id, expectedBase = undefined) {
    operationId(id);
    const previous = this.preflight(id);
    if (previous) return previous;
    const bytes = Buffer.from(contents);
    if (bytes.length > MAX_BYTES) throw Object.assign(new Error('本地保存超过范围'), { code: 'LOCAL_SAVE_INVALID' });
    let row;
    try {
      row = { v: 1, kind: this.kind, operation_id: id, base_sha256: expectedBase === undefined ? fileHash(this.filename) : expectedBase,
        new_sha256: hash(bytes), payload_b64: bytes.toString('base64') };
      atomicWrite(this.pendingFile, JSON.stringify(row));
    } catch {
      return { ...this.remember({ operation_id: id, status: 'not_started', reason: 'LOCAL_SAVE_PREPARE_FAILED' }), ok: false, error: 'LOCAL_SAVE_PREPARE_FAILED' };
    }
    return this.publish(row);
  }
  publish(row) {
    try {
      const current = fileHash(this.filename);
      if (current !== row.new_sha256 && current !== row.base_sha256) return { ...this.status(row.operation_id), ok: false, error: 'LOCAL_SAVE_CONFLICT' };
      if (current !== row.new_sha256) atomicWrite(this.filename, Buffer.from(row.payload_b64, 'base64'));
      return this.finish(row);
    } catch {
      const status = this.status(row.operation_id);
      if (status.status === 'committed') return this.finish(row);
      return { ...status, ok: false, error: status.status === 'pending' ? 'LOCAL_SAVE_PENDING' : 'LOCAL_SAVE_UNKNOWN' };
    }
  }
  recover(id) {
    operationId(id);
    try {
      const pending = this.pending();
      if (!pending) {
        const status = this.status(id);
        return { ...status, ok: status.status === 'committed', replayed: true,
          ...(status.status !== 'committed' ? { error: 'LOCAL_SAVE_UNKNOWN' } : {}) };
      }
      if (pending.operation_id !== id) return { ...this.status(id), ok: false, error: 'LOCAL_SAVE_REQUEST_CONFLICT' };
      return this.publish(pending);
    } catch { return { ...this.status(id), ok: false, error: 'LOCAL_SAVE_UNKNOWN' }; }
  }
}

module.exports = { LocalSave, operationId, byteHash: hash };
