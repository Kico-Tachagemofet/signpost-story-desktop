'use strict';

const fs = require('node:fs');
const path = require('node:path');
const crypto = require('node:crypto');
const { unzipSync } = require('fflate');
const { atomicWrite } = require('./file-save.cjs');
const SCHEMA = 'story-extension-registry/1';
const ID = /^[a-z][a-z0-9-]{0,63}$/;
const METHOD = /^[A-Za-z][A-Za-z0-9]{0,63}$/;
const MAX_ARCHIVE = 64 * 1024 * 1024, MAX_TOTAL = 128 * 1024 * 1024, MAX_FILES = 4096;
const clone = value => JSON.parse(JSON.stringify(value));
const object = value => value !== null && typeof value === 'object' && !Array.isArray(value);
function fail(code, detail) { throw Object.assign(new Error(detail), { code, publicDetail: detail }); }
function relative(value) {
  if (typeof value !== 'string' || !value || value.includes('\\') || /[:\x00-\x1f]/.test(value) || value.startsWith('/')
    || value.split('/').some(part => !part || part === '.' || part === '..')) fail('EXTENSION_PATH', '拓展路径必须留在包内。');
  return value;
}
function inside(root, value) {
  const target = path.resolve(root, relative(value));
  if (!target.startsWith(path.resolve(root) + path.sep)) fail('EXTENSION_PATH', '拓展路径超出安装目录。');
  return target;
}
function existingInside(root, value) {
  const target = inside(root, value), base = fs.realpathSync(root), actual = fs.realpathSync(target);
  if (!actual.startsWith(base + path.sep)) fail('EXTENSION_PATH', '拓展路径超出安装目录。');
  return actual;
}
function manifestOf(value, files = null) {
  if (!object(value) || value.schema !== 'story-extension/1' || typeof value.id !== 'string' || !ID.test(value.id) || ![1, 2].includes(value.host_api)
    || typeof value.name !== 'string' || !value.name.trim() || value.name.length > 120
    || typeof value.version !== 'string' || !/^[0-9]+\.[0-9]+\.[0-9]+(?:[-+][A-Za-z0-9.-]+)?$/.test(value.version)) fail('EXTENSION_MANIFEST', '拓展说明或宿主接口版本需要检查。');
  const entry = filename => { relative(filename); if (files && !Object.hasOwn(files, filename)) fail('EXTENSION_MANIFEST', '拓展缺少入口文件：' + filename); };
  if (!object(value.backend) || !Array.isArray(value.backend.modules) || !value.backend.modules.length || value.backend.modules.length > 64) fail('EXTENSION_MANIFEST', '拓展缺少后台模块清单。');
  const names = value.backend.modules.map(filename => {
    entry(filename); if (!/^service\/[A-Za-z_][A-Za-z0-9_]*\.py$/.test(filename)) fail('EXTENSION_MANIFEST', '后台模块需明确列在service目录。');
    return 'service.' + path.posix.basename(filename, '.py');
  });
  const parts = typeof value.backend.entry === 'string' ? value.backend.entry.split(':') : [];
  if (new Set(names).size !== names.length || parts.length !== 2 || !names.includes(parts[0]) || !/^[A-Za-z_][A-Za-z0-9_]*$/.test(parts[1])) fail('EXTENSION_MANIFEST', '拓展后台入口不在模块清单中。');
  const prefix = 'service.' + value.id.replaceAll('-', '_');
  if (names.some(name => name !== prefix && !name.startsWith(prefix + '_'))) fail('EXTENSION_MANIFEST', '后台模块名称需要使用拓展自己的前缀：' + prefix);
  if (value.backend.maintenance !== undefined) {
    const maintenance = value.backend.maintenance, entry = typeof maintenance?.entry === 'string' ? maintenance.entry.split(':') : [];
    if (!object(maintenance) || Object.keys(maintenance).some(key => !['entry', 'actions'].includes(key))
      || entry.length !== 2 || !names.includes(entry[0]) || !/^[A-Za-z_][A-Za-z0-9_]*$/.test(entry[1])
      || !Array.isArray(maintenance.actions) || !maintenance.actions.length
      || maintenance.actions.some(action => !['status', 'migrate'].includes(action))
      || new Set(maintenance.actions).size !== maintenance.actions.length) fail('EXTENSION_MANIFEST', '拓展维护入口与固定动作需要明确列出。');
  }
  if (!object(value.electron) || !Array.isArray(value.electron.methods) || !value.electron.methods.length || value.electron.methods.length > 64
    || value.electron.methods.some(method => typeof method !== 'string' || !METHOD.test(method)) || new Set(value.electron.methods).size !== value.electron.methods.length) fail('EXTENSION_MANIFEST', '拓展调用方法需要明确列出。');
  entry(value.electron.entry);
  if (!value.electron.entry.startsWith('electron/') || !value.electron.entry.endsWith('.cjs')) fail('EXTENSION_MANIFEST', '拓展本机入口需要在electron目录。');
  if (!Array.isArray(value.views) || value.views.length > 8 || !Array.isArray(value.data_roots) || value.data_roots.some(root => typeof root !== 'string' || !ID.test(root))) fail('EXTENSION_MANIFEST', '拓展页面与保留数据目录需要明确列出。');
  const ids = new Set();
  for (const view of value.views) {
    if (!object(view) || typeof view.id !== 'string' || !ID.test(view.id) || ids.has(view.id) || !['page', 'sidebar'].includes(view.slot)
      || typeof view.label !== 'string' || !view.label.trim() || view.label.length > 80) fail('EXTENSION_MANIFEST', '拓展页面说明需要检查。');
    ids.add(view.id); entry(view.entry);
    if (!view.entry.startsWith('ui/') || !view.entry.endsWith('.js') || !Array.isArray(view.css) || view.css.length > 8) fail('EXTENSION_MANIFEST', '拓展页面入口需要在ui目录。');
    view.css.forEach(filename => { entry(filename); if (!filename.startsWith('ui/') || !filename.endsWith('.css')) fail('EXTENSION_MANIFEST', '拓展样式需要在ui目录。'); });
  }
  return clone(value);
}

function unpack(bytes) {
  if (bytes.length > MAX_ARCHIVE || bytes.length < 22) fail('EXTENSION_SIZE', '拓展ZIP超过64MiB或格式不完整。');
  // Central-directory attributes contain the Unix symlink bit; fflate's filter does not expose it.
  let end = -1;
  for (let index = bytes.length - 22; index >= Math.max(0, bytes.length - 65557); index -= 1) {
    if (bytes.readUInt32LE(index) === 0x06054b50 && index + 22 + bytes.readUInt16LE(index + 20) === bytes.length) { end = index; break; }
  }
  if (end < 0 || bytes.readUInt16LE(end + 4) || bytes.readUInt16LE(end + 6)) fail('EXTENSION_ZIP', '请选择完整的单文件ZIP包。');
  const count = bytes.readUInt16LE(end + 10), centralSize = bytes.readUInt32LE(end + 12), offset = bytes.readUInt32LE(end + 16);
  if (!count || count > MAX_FILES || offset + centralSize !== end || bytes.readUInt16LE(end + 8) !== count) fail('EXTENSION_SIZE', '拓展文件数量或ZIP目录需要检查。');
  let at = offset, total = 0; const seen = new Set();
  for (let index = 0; index < count; index += 1) {
    if (at + 46 > end || bytes.readUInt32LE(at) !== 0x02014b50) fail('EXTENSION_ZIP', 'ZIP目录不完整。');
    const size = bytes.readUInt32LE(at + 24), length = bytes.readUInt16LE(at + 28), extra = bytes.readUInt16LE(at + 30), comment = bytes.readUInt16LE(at + 32);
    const attrs = bytes.readUInt32LE(at + 38), mode = (attrs >>> 16) & 0xf000;
    if ((bytes.readUInt16LE(at + 8) & 1) || mode === 0xa000 || size === 0xffffffff || bytes.readUInt32LE(at + 42) === 0xffffffff) fail('EXTENSION_ZIP', '拓展包不能包含加密、链接或ZIP64条目。');
    const name = bytes.subarray(at + 46, at + 46 + length).toString('utf8');
    const clean = name.endsWith('/') ? name.slice(0, -1) : name;
    relative(clean); const key = clean.toLowerCase();
    if (seen.has(key)) fail('EXTENSION_ZIP', '拓展包中有重复的文件路径。');
    seen.add(key); total += size;
    if (total > MAX_TOTAL) fail('EXTENSION_SIZE', '拓展解压后超过128MiB。');
    at += 46 + length + extra + comment;
    if (at > end) fail('EXTENSION_ZIP', 'ZIP目录不完整。');
  }
  if (at !== end) fail('EXTENSION_ZIP', 'ZIP目录不完整。');
  const files = unzipSync(bytes, { filter(file) { const clean = file.name.endsWith('/') ? file.name.slice(0, -1) : file.name; relative(clean); return !file.name.endsWith('/'); } });
  let actual = 0;
  for (const [name, content] of Object.entries(files)) { relative(name); actual += content.length; }
  if (actual > MAX_TOTAL) fail('EXTENSION_SIZE', '拓展解压后超过128MiB。');
  if (!files['extension.json'] || files['extension.json'].length > 65536) fail('EXTENSION_MANIFEST', 'ZIP根目录需要extension.json。');
  let manifest;
  try { manifest = manifestOf(JSON.parse(Buffer.from(files['extension.json']).toString('utf8')), files); }
  catch (error) { if (error.code) throw error; fail('EXTENSION_MANIFEST', '拓展说明无法读取。'); }
  return { files, manifest, bytes: actual, file_count: Object.keys(files).length };
}

function createExtensionManager({ dataDir, manager, chooseZip, context = {}, logger = { error() {} } }) {
  const root = path.join(dataDir, 'extensions'), registryFile = path.join(root, 'registry.json');
  const previews = new Map(), active = new Map(), errors = [];
  function registry() {
    if (!fs.existsSync(registryFile)) return { schema: SCHEMA, packages: {} };
    try { const saved = JSON.parse(fs.readFileSync(registryFile, 'utf8')); if (saved.schema !== SCHEMA || !object(saved.packages)) throw new Error(); return saved; }
    catch { fail('EXTENSION_REGISTRY_INVALID', '拓展登记无法读取；请保留原文件后恢复。'); }
  }
  function persist(value) { fs.mkdirSync(root, { recursive: true }); atomicWrite(registryFile, JSON.stringify(value, null, 2)); }
  let initial;
  try { initial = registry(); } catch (error) { initial = { schema: SCHEMA, packages: {} }; errors.push({ id: null, code: error.code, detail: error.publicDetail }); }
  const snapshot = { schema: 'story-extension-snapshot/1', packages: [], errors: [] };
  for (const [id, row] of Object.entries(initial.packages)) {
    if (!object(row) || row.installed !== true || row.enabled !== true) continue;
    try {
      if (!ID.test(id)) fail('EXTENSION_MANIFEST', '拓展标识需要检查。');
      const directory = existingInside(root, row.install_dir), manifest = manifestOf(JSON.parse(fs.readFileSync(path.join(directory, 'extension.json'), 'utf8')));
      if (manifest.id !== id || row.version !== manifest.version) fail('EXTENSION_MANIFEST', '安装说明与拓展登记不一致。');
      const item = { id, version: row.version, install_dir: row.install_dir, directory, manifest };
      snapshot.packages.push(item); active.set(id, { ...item, methods: null, shutdown: null, error: null, backend: null,
        maintenance: { available: false, actions: [] } });
    } catch (error) {
      const failure = { id, available: false, code: error.code || 'EXTENSION_INVALID', detail: error.publicDetail || '拓展安装文件无法读取。' };
      errors.push(failure); snapshot.errors.push(failure);
    }
  }
  function viewDTO(item, view) {
    const url = filename => 'app://grimoire/extensions/' + item.id + '/' + filename.slice(3).split('/').map(encodeURIComponent).join('/');
    return { id: view.id, extension_id: item.id, label: view.label, slot: view.slot, entry: url(view.entry), css: view.css.map(url) };
  }
  async function refreshBackend() {
    if (manager.status?.status !== 'ready') return;
    try {
      const result = await manager.request('/extensions/status');
      for (const item of active.values()) {
        const state = result.extensions?.find(row => row.id === item.id);
        item.backend = state?.available === true;
        item.maintenance = state?.maintenance || { available: false, actions: [] };
        if (state && state.available !== true) item.error = { code: state.code, detail: state.detail };
      }
    } catch { /* engine status is shown independently; retain the frozen package result */ }
  }
  async function load() {
    for (const item of active.values()) {
      try {
        const filename = existingInside(item.directory, item.manifest.electron.entry);
        const factory = require(filename).createExtension;
        if (typeof factory !== 'function') fail('EXTENSION_ENTRY', '拓展本机入口缺少createExtension。');
        const api = await factory(Object.freeze({ manager, ...context }));
        const methods = api?.methods || api;
        if (!methods || item.manifest.electron.methods.some(method => typeof methods[method] !== 'function')) fail('EXTENSION_ENTRY', '拓展没有提供登记的调用方法。');
        item.methods = Object.fromEntries(item.manifest.electron.methods.map(method => [method, methods[method].bind(methods)]));
        item.shutdown = typeof api.shutdown === 'function' ? api.shutdown.bind(api) : null;
      } catch (error) {
        item.error = { code: error.code || 'EXTENSION_LOAD_FAILED', detail: error.publicDetail || '拓展本机入口未能加载。' };
        snapshot.packages = snapshot.packages.filter(row => row.id !== item.id);
        snapshot.errors.push({ id: item.id, available: false, ...item.error });
        logger.error('extension load failed', { id: item.id, code: item.error.code });
      }
    }
  }
  async function catalog() {
    await refreshBackend(); const latest = registry();
    const ids = new Set([...Object.keys(latest.packages), ...active.keys(), ...errors.map(row => row.id).filter(Boolean)]);
    return { ok: true, host_api: 2, restart_required: [...ids].some(id => changed(id, latest.packages[id])), errors: clone(errors), extensions: [...ids].map(id => {
      const item = active.get(id), target = latest.packages[id] || {}, available = Boolean(item?.methods && !item.error && item.backend === true);
      const manifest = item?.manifest || target.manifest || {};
      return { id, name: manifest.name || id, data_roots: manifest.data_roots || [],
        current: { active: Boolean(item), available, version: item?.version || null,
          views: available ? item.manifest.views.map(view => viewDTO(item, view)) : [], error: item?.error || errors.find(row => row.id === id) || null,
          maintenance: clone(item?.maintenance || { available: false, actions: [] }) },
        target: { installed: target.installed === true, enabled: target.installed === true && target.enabled === true, version: target.installed === true ? target.version : null },
        restart_required: changed(id, target) };
    }) };
  }
  function changed(id, target = {}) { const item = active.get(id); return Boolean(item) !== (target.installed === true && target.enabled === true) || Boolean(item && (item.install_dir !== target.install_dir || item.version !== target.version)); }
  return {
    get snapshot() { return clone(snapshot); }, load, catalog,
    async previewInstall() {
      const chosen = await chooseZip(); if (chosen?.cancelled) return { cancelled: true };
      if (!chosen?.path) fail('EXTENSION_FILE', '没有选定拓展ZIP。');
      const stat = fs.statSync(chosen.path); if (!stat.isFile() || stat.size > MAX_ARCHIVE) fail('EXTENSION_SIZE', '请选择64MiB以内的拓展ZIP。');
      const unpacked = unpack(fs.readFileSync(chosen.path)), token = crypto.randomUUID(); previews.clear(); previews.set(token, unpacked);
      const { manifest, bytes, file_count } = unpacked;
      return { ok: true, preview_id: token, manifest, bytes, file_count, executable: true,
        data_roots: manifest.data_roots.map(name => 'data/' + name), restart_required: true };
    },
    async install(input) {
      if (!object(input) || typeof input.preview_id !== 'string' || input.confirm !== true) fail('EXTENSION_CONFIRM', '请先查看拓展说明，再确认安装。');
      const value = previews.get(input.preview_id); if (!value) fail('EXTENSION_PREVIEW_EXPIRED', '安装预览已关闭，请重新选择ZIP。');
      const installId = Date.now().toString(36) + '-' + crypto.randomBytes(6).toString('hex');
      const installDir = 'packages/' + value.manifest.id + '/' + installId, directory = inside(root, installDir);
      fs.mkdirSync(directory, { recursive: true });
      for (const [name, bytes] of Object.entries(value.files)) { const filename = inside(directory, name); fs.mkdirSync(path.dirname(filename), { recursive: true }); fs.writeFileSync(filename, bytes, { flag: 'wx' }); }
      const latest = registry(); latest.packages[value.manifest.id] = { installed: true, enabled: true, version: value.manifest.version, install_dir: installDir, manifest: value.manifest };
      persist(latest); previews.delete(input.preview_id); return { ok: true, extension_id: value.manifest.id, restart_required: true };
    },
    setEnabled(input) {
      if (!object(input) || typeof input.extension_id !== 'string' || !ID.test(input.extension_id) || typeof input.enabled !== 'boolean') fail('VALIDATION', '请选择拓展与启用状态。');
      const latest = registry(), target = latest.packages[input.extension_id];
      if (!target?.installed) fail('EXTENSION_UNAVAILABLE', '这个拓展尚未安装。');
      target.enabled = input.enabled; persist(latest); return { ok: true, restart_required: true };
    },
    remove(input) {
      if (!object(input) || typeof input.extension_id !== 'string' || !ID.test(input.extension_id)) fail('VALIDATION', '请选择要移除的拓展。');
      const latest = registry(), target = latest.packages[input.extension_id];
      if (target) latest.packages[input.extension_id] = { ...target, installed: false, enabled: false };
      // Retain all code versions for rollback and keep business data untouched.
      persist(latest); return { ok: true, restart_required: true, data_preserved: true };
    },
    async invoke(input) {
      if (!object(input) || typeof input.extension_id !== 'string' || !ID.test(input.extension_id) || typeof input.method !== 'string' || !METHOD.test(input.method)) fail('VALIDATION', '拓展调用需要检查。');
      await refreshBackend();
      const item = active.get(input.extension_id);
      if (!item?.methods || item.error || item.backend !== true || !Object.hasOwn(item.methods, input.method)) fail('EXTENSION_UNAVAILABLE', '这个拓展当前未接入；请查看拓展管理并重开程序。');
      return item.methods[input.method](input.payload);
    },
    async maintain(input) {
      if (!object(input) || typeof input.extension_id !== 'string' || !ID.test(input.extension_id)
        || !['status', 'migrate'].includes(input.action)
        || Object.keys(input).some(key => !['extension_id', 'action', 'confirm'].includes(key))
        || input.action === 'status' && Object.hasOwn(input, 'confirm')
        || input.action === 'migrate' && input.confirm !== true) fail('EXTENSION_MAINTENANCE_VALIDATION', '请先查看维护状态，再明确确认迁移。');
      await refreshBackend();
      const item = active.get(input.extension_id);
      if (!item?.maintenance?.available || !item.maintenance.actions.includes(input.action)) fail('EXTENSION_MAINTENANCE_UNAVAILABLE', '这个拓展当前没有可用的维护入口。');
      return manager.request('/extensions/' + input.extension_id + '/maintenance', { method: 'POST',
        body: { action: input.action, ...(input.action === 'migrate' ? { confirm: true } : {}) }, timeoutMs: 60000 });
    },
    async speech(input) {
      if (!object(input) || typeof input.extension_id !== 'string' || !ID.test(input.extension_id)
        || !['start', 'status', 'cancel'].includes(input.action)
        || Object.keys(input).some(key => !['extension_id', 'action', 'payload', 'job_id'].includes(key))
        || input.action === 'start' && (!object(input.payload) || !['st_text', 'st_say'].includes(input.payload.kind) || Object.hasOwn(input, 'job_id'))
        || input.action !== 'start' && (!/^[0-9a-f]{32}$/.test(input.job_id) || Object.hasOwn(input, 'payload'))) fail('EXTENSION_SPEECH_VALIDATION', '请从小剧场文字选择朗读或查询原朗读任务。');
      await refreshBackend();
      const item = active.get(input.extension_id);
      if (!item?.methods || item.error || item.backend !== true) fail('EXTENSION_UNAVAILABLE', '这个拓展当前未接入；请查看拓展管理。');
      if (input.action === 'start') {
        await context.beforePaid?.();
        if (context.canPay && !context.canPay()) fail('MODEL_SETTINGS_NOT_SYNCED', '已保存设置尚未同步，请先恢复连接。');
        return manager.request('/speech/jobs', { method: 'POST', body: input.payload });
      }
      const route = '/speech/jobs/' + input.job_id;
      return manager.request(route + (input.action === 'cancel' ? '/cancel' : ''), input.action === 'cancel'
        ? { method: 'POST', body: {} } : {});
    },
    resource(id, relativePath) {
      const item = active.get(id); if (!item?.methods || item.error || item.backend !== true) return null;
      return existingInside(path.join(item.directory, 'ui'), relativePath);
    },
    async shutdown() {
      let failure = null;
      for (const item of active.values()) {
        try {
          const result = await item.shutdown?.();
          const code = typeof result?.error === 'string' ? result.error : result?.error?.code;
          if (result?.ok === false && code === 'ST_STORAGE_SAVE_PENDING') fail(code, result.error?.detail || result.detail || '回复已收到但尚未保存。');
        } catch (error) {
          if (error.code === 'ST_STORAGE_SAVE_PENDING') throw error;
          failure ||= error;
        }
      }
      if (failure) throw failure;
    },
  };
}

module.exports = { createExtensionManager, manifestOf, unpack, SCHEMA };
