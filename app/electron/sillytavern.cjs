'use strict';

// The extension's finite bridge. The host/extension loader supplies its native
// chooser; renderer data never selects a local path, HTTP route, or URL.
const fs = require('node:fs');
const path = require('node:path');

const CHANNELS = Object.freeze({ catalog: 'host:sillytavern:catalog',
  chooseFile: 'host:sillytavern:choose-file', operate: 'host:sillytavern:operate',
  stSources: 'host:sillytavern:st-sources', stRoot: 'host:sillytavern:st-root' });
const OPERATIONS = Object.freeze(['preview', 'save', 'read', 'create', 'open', 'view', 'outline', 'sort_messages', 'worldbook_debug', 'adopt', 'apply',
  'stop', 'cancel_request', 'save_source_defaults', 'branch', 'delete_branch', 'preset_edit', 'send', 'discuss', 'reroll', 'retry_unsent', 'accept_partial', 'memory_extract', 'memory_config', 'memory_edit', 'memory_delete', 'memory_rebuild', 'requests', 'request', 'adopt_arrangement', 'archive_source', 'speech_script',
  'translation_status', 'translation_glossary_save', 'translation_test', 'translate_paragraphs']);
const KINDS = Object.freeze(['chat', 'worldbook', 'character', 'preset']);
const MAX_BYTES = 32 * 1024 * 1024;
const MAX_LIST = 300;
const DEFAULT_ST_ROOT = 'D:\\SillyTavern\\data\\default-user';
const ST_KINDS = Object.freeze({
  chat: { dir: 'chats', exts: ['.jsonl'], recursive: true },
  character: { dir: 'characters', exts: ['.png', '.json'], recursive: false },
  worldbook: { dir: 'worlds', exts: ['.json'], recursive: false },
  preset: { dir: 'OpenAI Settings', exts: ['.json'], recursive: false },
});
const failure = (code, detail) => ({ ok: false, error: { code, detail } });
function copyErrorMeta(target, source) {
  for (const key of ['registered', 'model_sent', 'result_saved']) {
    if (typeof source?.[key] === 'boolean') target[key] = source[key];
  }
  if (['registration', 'result'].includes(source?.storage_stage)) target.storage_stage = source.storage_stage;
}
function normalized(value) {
  if (value?.ok !== false) return value;
  const result = failure(value.error?.code || value.error || 'ST_OPERATION_FAILED',
    value.error?.detail || value.detail || '本次操作未完成，请查看当前状态后重试。');
  copyErrorMeta(result.error, value.error);
  return result;
}
function errorResult(error) {
  const result = failure(error?.code || 'ST_CONNECTION_UNKNOWN', error?.publicDetail || error?.detail
    || '暂时未得到确定结果；已发送的内容请查询原请求，确认前保留草稿。');
  copyErrorMeta(result.error, error);
  return result;
}
function object(value) { return value && typeof value === 'object' && !Array.isArray(value); }

function createSillyTavern(manager, options = {}) {
  let root = options.stRoot || process.env.DND_ST_DIR || DEFAULT_ST_ROOT;
  const paths = new Map();

  function scanKind(kind) {
    const spec = ST_KINDS[kind];
    const base = path.join(root, spec.dir);
    const found = [];
    if (!fs.existsSync(base)) return { count: 0, truncated: false, items: [] };
    const walk = (dir, rel) => {
      let entries;
      try { entries = fs.readdirSync(dir, { withFileTypes: true }); } catch { return; }
      for (const entry of entries) {
        const full = path.join(dir, entry.name);
        const next = rel ? `${rel}/${entry.name}` : entry.name;
        if (entry.isDirectory()) { if (spec.recursive) walk(full, next); continue; }
        if (!spec.exts.includes(path.extname(entry.name).toLowerCase())) continue;
        let stat; try { stat = fs.statSync(full); } catch { continue; }
        found.push({ rel: next, name: path.basename(entry.name, path.extname(entry.name)), size: stat.size, mtime: stat.mtimeMs, abs: full });
      }
    };
    walk(base, '');
    found.sort((a, b) => b.mtime - a.mtime);
    const items = found.slice(0, MAX_LIST).map(item => {
      const id = `${kind}:${item.rel}`;
      paths.set(id, item.abs);
      return { id, name: item.name,
        detail: `${spec.dir} · ${Math.max(1, Math.round(item.size / 1024))} KB · ${new Date(item.mtime).toISOString().slice(0, 10)}` };
    });
    return { count: found.length, truncated: found.length > items.length, items };
  }

  function list() {
    paths.clear();
    if (!fs.existsSync(root)) {
      return { ok: false, error: { code: 'ST_ROOT_MISSING', detail: '没有找到酒馆数据目录；请先选择酒馆目录。' }, root };
    }
    const groups = {};
    for (const kind of Object.keys(ST_KINDS)) groups[kind] = scanKind(kind);
    return { ok: true, root, groups };
  }

  async function request(body) {
    try {
      if (body.operation === 'send' || body.operation === 'discuss' || body.operation === 'reroll'
          || body.operation === 'retry_unsent' || body.operation === 'memory_extract'
          || body.operation === 'memory_rebuild') {
        await options.beforePaid?.();
        if (options.canPay && !options.canPay()) return failure('ST_MODEL_SETTINGS_PENDING', '模型设置尚未同步，请先在设置中恢复连接。');
      } else if (body.operation === 'translation_test' || body.operation === 'translate_paragraphs'
          || body.operation === 'translation_status') {
        await options.beforeTranslate?.();
      }
      return normalized(await manager.request('/sillytavern/manage', { method: 'POST', body, timeoutMs: 60000 }));
    } catch (error) { return errorResult(error); }
  }
  return Object.freeze({
    async catalog() {
      try { return normalized(await manager.request('/sillytavern/catalog')); }
      catch (error) { return errorResult(error); }
    },
    async stSources() {
      try { return list(); } catch (error) { return errorResult(error); }
    },
    async stRoot() {
      if (typeof options.chooseDirectory !== 'function') return failure('ST_ROOT_PICKER', '这个入口没有连接目录选择。');
      try {
        const picked = await options.chooseDirectory();
        if (!picked || picked.cancelled || picked.canceled) return { ok: true, cancelled: true };
        const value = typeof picked === 'string' ? picked : (picked.path || picked.directory || picked.filePaths?.[0]);
        if (!value) return failure('ST_ROOT_PICKER', '没有取得目录。');
        root = value; return list();
      } catch (error) { return errorResult(error); }
    },
    async chooseFile(input = {}) {
      if (!object(input) || Object.keys(input).some(key => !['kind', 'source_id', 'st_id'].includes(key))
        || !KINDS.includes(input.kind) || input.source_id != null && typeof input.source_id !== 'string'
        || input.st_id != null && typeof input.st_id !== 'string') {
        return failure('ST_FILE_SELECTION', '请从资料类型与现有来源中选择文件。');
      }
      let selected;
      if (input.st_id) {
        if (!input.st_id.startsWith(input.kind + ':')) return failure('ST_FILE_SELECTION', '文件类型与入口不一致。');
        const file = paths.get(input.st_id);
        if (!file) return failure('ST_FILE_SELECTION', '这个文件已经不在当前列表里，请重新扫描酒馆目录。');
        try { selected = { filename: path.basename(file), bytes: await fs.promises.readFile(file) }; }
        catch { return failure('ST_FILE_SELECTION', '读不到这个文件，可能已被移动或改名。'); }
      } else {
        if (typeof options.chooseFile !== 'function') return failure('ST_FILE_CHOOSER_UNAVAILABLE', '此入口尚未连接原生文件选择，请从已安装的小剧场入口打开。');
        selected = await options.chooseFile({ kind: input.kind });
      }
      try {
        if (selected?.cancelled || selected?.canceled) return { ok: true, cancelled: true };
        if (selected?.ok === false) return normalized(selected);
        if (!selected || typeof selected.filename !== 'string' || !Buffer.isBuffer(selected.bytes)) {
          return failure('ST_FILE_SELECTION', '未取得选定文件的原始内容，请重新选择。');
        }
        if (selected.bytes.length > MAX_BYTES) return failure('ST_SOURCE_TOO_LARGE', '文件超过 32 MiB，请选择需要的范围或按组导出。');
        return request({ operation: 'preview', kind: input.kind, filename: selected.filename,
          content_base64: selected.bytes.toString('base64'), ...(input.source_id ? { source_id: input.source_id } : {}) });
      } catch (error) { return errorResult(error); }
    },
    operate(input) {
      if (!object(input) || !OPERATIONS.includes(input.operation)
        || ['url', 'route', 'path', 'filePath', 'endpoint'].some(key => Object.hasOwn(input, key))) {
        return Promise.resolve(failure('ST_OPERATION_NOT_ALLOWED', '请选择小剧场提供的操作。'));
      }
      return request({ ...input });
    },
  });
}
module.exports = { CHANNELS, OPERATIONS, MAX_BYTES, ST_KINDS, DEFAULT_ST_ROOT, createSillyTavern };
