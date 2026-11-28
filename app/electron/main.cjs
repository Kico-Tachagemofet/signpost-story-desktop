'use strict';
process.env.DND_PUBLIC_EDITION = '1';
{
  const { app: desktopApp } = require('electron');
  const fs = require('node:fs');
  const path = require('node:path');
  const desktopRoot = desktopApp.isPackaged
    ? path.dirname(process.env.PORTABLE_EXECUTABLE_FILE || process.execPath)
    : path.resolve(__dirname, '../..');
  const dataKeys = ["DND_DATA_DIR", "DND_APP_DATA_DIR"];
  const dataRoot = dataKeys.map((key) => process.env[key]).find(Boolean) || path.join(desktopRoot, '.local');
  for (const key of dataKeys) {
    if (!process.env[key]) process.env[key] = dataRoot;
  }
  fs.mkdirSync(dataRoot, { recursive: true });
  desktopApp.setPath('userData', dataRoot);
}


const fs = require('node:fs');
const path = require('node:path');
const { HostManager } = require('./host-manager.cjs');
const { SettingsStore, SecretsStore, RedactingLogger, listReadOnly, readEvents, atomicWrite } = require('./storage.cjs');
const { writeDiagnostics } = require('./diagnostics.cjs');
const { createSidebar } = require('./sidebar.cjs');
const { createExtensionManager } = require(path.join(__dirname, 'extensions.cjs'));
const { createMemory } = require('./memory.cjs');
const { createModels } = require(path.join(__dirname, 'models.cjs'));
const { createKeyManager } = require(path.join(__dirname, 'key-manager.cjs'));
const { createOpening } = require(path.join(__dirname, 'opening.cjs'));
const { createStyles } = require(path.join(__dirname, 'styles.cjs'));
const { createMemoryManagement, CHANNELS: MANAGEMENT_CHANNELS } = require(path.join(__dirname, 'memory-management.cjs'));
const { createSpreads, CHANNELS: SPREAD_CHANNELS } = require(path.join(__dirname, 'spreads.cjs'));
const { createRuntime, CHANNELS: RUNTIME_CHANNELS } = require(path.join(__dirname, 'runtime.cjs'));
const { createPlay, CHANNELS: PLAY_CHANNELS } = require(path.join(__dirname, 'play.cjs'));
const { createWorld, CHANNELS: WORLD_CHANNELS } = require(path.join(__dirname, 'world.cjs'));
const { createSillyTavern, CHANNELS: SILLYTAVERN_CHANNELS } = require(path.join(__dirname, 'sillytavern.cjs'));
const { createLanAccess } = require(path.join(__dirname, 'lan-access.cjs'));
const { ST_SANDBOX_FILENAME, ST_SANDBOX_CSP, ST_SANDBOX_HTML } = require(path.join(__dirname, 'st-sandbox-page.cjs'));
const { verifyWardIntegrity } = require(path.join(__dirname, 'ward-verify.cjs'));

const APP_ORIGIN = 'app://grimoire';
const CSP = "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: http://127.0.0.1:*; connect-src 'self' http://127.0.0.1:*; media-src blob:; font-src 'self' data:; object-src 'none'; frame-src 'self'; frame-ancestors 'none'; base-uri 'none'";

async function run(electron, env = process.env) {
  const { app, BrowserWindow, ipcMain, protocol, Menu, shell, dialog, safeStorage, clipboard, powerSaveBlocker } = electron;
  const appDir = path.resolve(__dirname, '..');
  const repoDir = path.resolve(appDir, '..');
  const dataDir = path.resolve(env.DND_APP_DATA_DIR || path.join(appDir, '.local'));
  const appVersion = require('../package.json').version;
  for (const directory of ['settings', 'games', 'logs/app', 'logs/engine', 'sidebar', 'profiles', 'packs', 'exports', 'electron']) fs.mkdirSync(path.join(dataDir, directory), { recursive: true });
  app.setName('路标台');
  app.setPath('userData', path.join(dataDir, 'electron'));
  app.setPath('logs', path.join(dataDir, 'logs', 'app'));
  protocol.registerSchemesAsPrivileged([{ scheme: 'app', privileges: { standard: true, secure: true, supportFetchAPI: true, corsEnabled: true } }]);
  const debugPort = Number(env.DND_APP_DEBUG_PORT);
  if (env.DND_APP_DEBUG_PORT && Number.isInteger(debugPort) && debugPort >= 1024 && debugPort <= 65535) {
    app.commandLine.appendSwitch('remote-debugging-address', '127.0.0.1');
    app.commandLine.appendSwitch('remote-debugging-port', String(debugPort));
  }
  if (!app.requestSingleInstanceLock()) { app.quit(); return null; }
  try {
    verifyWardIntegrity({ electronDir: __dirname, appDir });
  } catch (error) {
    app.releaseSingleInstanceLock?.();
    throw error;
  }
  let window = null, manager = null, sidebar = null, extensions = null, lanAccess = null, quitting = false, readyToQuit = false;
  const logger = new RedactingLogger(path.join(dataDir, 'logs', 'app'));
  logger.info('application start', { version: appVersion });
  app.on('second-instance', () => {
    if (window && !window.isDestroyed()) { if (window.isMinimized()) window.restore(); window.show(); window.focus(); }
  });
  app.on('before-quit', (event) => {
    if (readyToQuit) return;
    event.preventDefault();
    if (quitting) return;
    quitting = true;
    // The host can refuse a close while an already-received addon result needs
    // saving. Keep other services and IPC available until that decision returns.
    Promise.resolve().then(() => manager?.stop()).catch((error) => {
      logger.error('application shutdown', { code: error.code || 'SHUTDOWN_FAILED' });
      if (error.code === 'ST_STORAGE_SAVE_PENDING') throw error;
    }).then(async () => {
      try { await extensions?.shutdown(); }
      catch (error) {
        logger.error('extension shutdown', { code: error.code || 'EXTENSION_CLOSE_FAILED' });
        if (error.code === 'ST_STORAGE_SAVE_PENDING') throw error;
      }
      try {
        await sidebar?.shutdown();
      } finally {
        try { await lanAccess?.stop(); }
        catch (error) { logger.error('lan access shutdown', { code: error.code || 'LAN_STOP_FAILED' }); }
      }
      return true;
    }).catch((error) => {
      if (error.code !== 'ST_STORAGE_SAVE_PENDING') {
        logger.error('sidebar shutdown', { code: error.code || 'SIDEBAR_CLOSE_FAILED' });
        return true;
      }
      quitting = false;
      if (window && !window.isDestroyed()) { window.show(); window.focus(); }
      const savePendingDialog = {
        type: 'warning', title: '回复尚未保存', buttons: ['返回小剧场'],
        message: '回复已收到但尚未保存，请查询原结果后退出。',
        detail: '程序会保持打开。小剧场的“查这次结果”或记忆页的“刷新状态”只会重试保存，不会重新调用模型。',
      };
      const shown = window && !window.isDestroyed()
        ? dialog.showMessageBox(window, savePendingDialog) : dialog.showMessageBox(savePendingDialog);
      Promise.resolve(shown).catch(error => logger.error('save pending dialog', { code: error.code || 'DIALOG_FAILED' }));
      return false;
    }).then((mayQuit) => {
      if (mayQuit === false) return;
      readyToQuit = true; app.releaseSingleInstanceLock(); app.quit();
    });
  });
  app.on('window-all-closed', () => app.quit());
  await app.whenReady();
  const distDir = path.join(appDir, 'dist');
  await protocol.handle('app', async (request) => {
    try {
      const url = new URL(request.url);
      if (url.host !== 'grimoire') return new Response('Not found', { status: 404 });
      const relative = decodeURIComponent(url.pathname).replace(/^\/+/, '') || 'index.html';
      if (relative === ST_SANDBOX_FILENAME) {
        return new Response(ST_SANDBOX_HTML, {
          status: 200,
          headers: new Headers({
            'Content-Type': 'text/html; charset=utf-8',
            'Content-Security-Policy': ST_SANDBOX_CSP,
            'X-Content-Type-Options': 'nosniff',
            'X-Frame-Options': 'SAMEORIGIN',
            'Referrer-Policy': 'no-referrer',
            'Cache-Control': 'no-store',
          }),
        });
      }
      const extensionPath = relative.startsWith('extensions/') ? relative.split('/') : null;
      const filename = extensionPath ? extensions?.resource(extensionPath[1], extensionPath.slice(2).join('/')) : path.resolve(distDir, relative);
      if (!filename || !extensionPath && filename !== path.join(distDir, 'index.html') && !filename.startsWith(distDir + path.sep)) return new Response('Not found', { status: 404 });
      const contentTypes = { '.html': 'text/html; charset=utf-8', '.js': 'text/javascript; charset=utf-8', '.css': 'text/css; charset=utf-8',
        '.json': 'application/json; charset=utf-8', '.svg': 'image/svg+xml', '.png': 'image/png', '.jpg': 'image/jpeg',
        '.woff': 'font/woff', '.woff2': 'font/woff2' };
      const headers = new Headers({ 'Content-Type': contentTypes[path.extname(filename)] || 'application/octet-stream' });
      headers.set('Content-Security-Policy', CSP);
      headers.set('X-Content-Type-Options', 'nosniff');
      headers.set('X-Frame-Options', 'DENY');
      return new Response(await fs.promises.readFile(filename), { status: 200, headers });
    } catch { return new Response('应用文件暂时无法读取', { status: 404, headers: { 'Content-Type': 'text/plain; charset=utf-8' } }); }
  });

  let settingsStore, secretsStore, bootFailure;
  try {
    settingsStore = new SettingsStore(dataDir);
    secretsStore = await new SecretsStore(dataDir, safeStorage, logger).load();
  } catch (error) {
    bootFailure = { code: error.code || 'SETTINGS_LOAD_FAILED', detail: '本机设置或系统钥匙串需要检查，请查看诊断' };
    logger.error('settings load failed', { code: bootFailure.code });
    settingsStore ||= { get: () => ({ providers: [], roles: {}, rules: { check_proposal_cap: 2, recent_beats: 6, sidequest_module: 'off' } }), set: () => ({ ok: false, error: bootFailure.code }) };
    secretsStore ||= { list: () => [], values: () => ({}), set: async () => ({ ok: false, error: bootFailure.code }), remove: () => ({ ok: false, error: bootFailure.code }) };
  }
  manager = new HostManager({ repoDir, appDir, dataDir, settingsStore, secretsStore, logger, env, appVersion, origin: APP_ORIGIN });
  manager.on('status', (status) => { if (window && !window.isDestroyed()) window.webContents.send('host:engine:status', status); });
  sidebar = await createSidebar({ repoDir, dataDir, manager, clipboard,
    chooseDirectory: async kind => {
      const title = { profile: '选择本地通道资料', method: '选择完整解读方法包', meanings: '选择自定义牌意包' }[kind];
      const result = await dialog.showOpenDialog(window, { title, properties: ['openDirectory'] });
      return result.canceled || !result.filePaths?.[0] ? { cancelled: true } : { ok: true, directory: result.filePaths[0] };
    },
    saveExport: async ({ text, filename }) => {
      if (typeof text !== 'string' || text.length > 2097152) throw Object.assign(new Error('导出内容需要检查'), { code: 'EXPORT_INVALID' });
      const name = typeof filename === 'string' ? path.basename(filename).replace(/[<>:"|?*\x00-\x1f]/g, '_') : 'spirit-record.txt';
      const result = await dialog.showSaveDialog(window, { title: '导出这一页', defaultPath: path.join(dataDir, 'exports', name), filters: [{ name: '文字记录', extensions: ['txt', 'md'] }] });
      if (result.canceled || !result.filePath) return { cancelled: true };
      atomicWrite(result.filePath, text);
      return { ok: true, filename: result.filePath };
    },
  });
  extensions = createExtensionManager({ dataDir, manager, logger,
    chooseZip: async () => {
      const extPackagesDir = path.join(repoDir, 'extension-packages');
      const defaultPath = fs.existsSync(extPackagesDir) ? extPackagesDir : repoDir;
      const result = await dialog.showOpenDialog(window, {
        title: '选择本机拓展包',
        defaultPath,
        properties: ['openFile'],
        filters: [{ name: '拓展ZIP', extensions: ['zip'] }],
      });
      return result.canceled || !result.filePaths?.[0] ? { cancelled: true } : { path: result.filePaths[0] };
    },
    context: {
      beforePaid: () => ensureModelSettings(), canPay: () => modelSettingsReady(),
      beforeTranslate: async () => { try { await synchronize({ ok: true }, true); } catch { /* best-effort push secrets/config */ } },
      chooseFile: async options => {
        const result = await dialog.showOpenDialog(window, options);
        return result.canceled || !result.filePaths?.[0] ? { cancelled: true } : { path: result.filePaths[0] };
      },
      chooseDirectory: async () => {
        const result = await dialog.showOpenDialog(window, { title: '选择酒馆资料目录', properties: ['openDirectory'] });
        return result.canceled || !result.filePaths?.[0] ? { cancelled: true } : { directory: result.filePaths[0] };
      },
    },
  });
  await extensions.load();
  manager.desktopExtensions = extensions.snapshot;

  const localHandlers = new Map();
  function handle(channel, callback, { reportNotStarted = false } = {}) {
    async function invokeChannel(args = []) {
      if (quitting) return { ok: false, error: 'application_closing' };
      try { return await callback(...args); }
      catch (error) { try { logger.error('IPC error', { channel, code: error.code || error.name || 'IPC_ERROR' }); } catch { /* logging cannot change the operation outcome */ } return { ok: false, error: error.code || 'operation_failed',
        ...(error.publicDetail ? { detail: error.publicDetail } : {}),
        ...(reportNotStarted && error.not_started === true ? { not_started: true } : {}) }; }
    }
    localHandlers.set(channel, invokeChannel);
    ipcMain.handle(channel, async (event, ...args) => {
      if (quitting) return { ok: false, error: 'application_closing' };
      if (!window || event.sender !== window.webContents || event.senderFrame !== window.webContents.mainFrame
        || !event.senderFrame?.url?.startsWith(APP_ORIGIN + '/')) return { ok: false, error: 'untrusted_page' };
      return invokeChannel(args);
    });
  }
  handle('host:engine:endpoint', () => manager.endpoint());
  handle('host:engine:retry', async () => bootFailure ? { ok: false, error: bootFailure.code } : manager.retry());
  handle('host:extensions:catalog', () => extensions.catalog());
  handle('host:extensions:preview-install', () => extensions.previewInstall());
  handle('host:extensions:install', input => extensions.install(input));
  handle('host:extensions:set-enabled', input => extensions.setEnabled(input));
  handle('host:extensions:remove', input => extensions.remove(input));
  handle('host:extensions:invoke', input => extensions.invoke(input));
  handle('host:extensions:maintain', input => extensions.maintain(input));
  handle('host:extensions:speech', input => extensions.speech(input));
  const runtimeCombat = createRuntime(manager, { beforePaid: () => ensureModelSettings(), canPay: () => modelSettingsReady() });
  for (const [name, channel] of Object.entries(RUNTIME_CHANNELS)) handle(channel, input => runtimeCombat[name](input), { reportNotStarted: true });
  const play = createPlay(manager);
  for (const [name, channel] of Object.entries(PLAY_CHANNELS)) handle(channel, input => play[name](input));
  const world = createWorld(manager, { beforePaid: () => ensureModelSettings(), canPay: () => modelSettingsReady() });
  for (const [name, channel] of Object.entries(WORLD_CHANNELS)) handle(channel, input => world[name](input), { reportNotStarted: true });
  const memory = createMemory(manager, { beforePaid: () => ensureModelSettings(), canPay: () => modelSettingsReady() });
  handle('host:memory:view', input => memory.view(input));
  handle('host:memory:repair', input => memory.repair(input));
  handle('host:memory:repair-status', input => memory.repairStatus(input));
  handle('host:memory:index-save-status', input => memory.indexSaveStatus(input));
  handle('host:memory:index-save-recover', input => memory.recoverIndexSave(input));
  handle('host:memory:recover', input => memory.recoverMaterial(input));
  handle('host:memory:reindex-unknown', input => memory.reindexUnknown(input));
  handle('host:memory:pass-new', input => memory.passNew(input));
  handle('host:memory:reindex-new', input => memory.reindexNew(input));
  handle('host:settings:get', () => settingsStore.get());
  let deliveryTail = Promise.resolve();
  const keysReady = () => secretsStore.usable !== false && secretsStore.recovering !== true;
  const keyReadPending = result => ({ ...result, synced: false, usable: false, warning: 'LOCAL_KEYS_RELOAD_PENDING',
    detail: '本机文件已保存，系统钥匙串尚未完整读取；请先重新读取，再同步已保存设置。' });
  async function synchronize(result, config = false) {
    if (!result.ok || manager.status.status !== 'ready') return { ...result, synced: false };
    if (!keysReady()) return keyReadPending(result);
    const delivery = deliveryTail.catch(() => {}).then(async () => {
      // Read the latest stores only after earlier deliveries finish. An old
      // whole-table request cannot arrive after a newer one and roll it back.
      if (!keysReady()) return false;
      if (config) await manager.pushConfig();
      if (!keysReady()) return false;
      await manager.pushSecrets();
      return keysReady();
    });
    deliveryTail = delivery;
    try {
      const complete = await delivery;
      return complete && keysReady() ? { ...result, synced: true, usable: true } : keyReadPending(result);
    }
    catch (error) {
      try { logger.warn('local save delivery pending', { code: error.code || 'ENGINE_DISCONNECTED' }); } catch { /* already saved */ }
      return { ...result, synced: false };
    }
  }
  function modelSettingsReady() { return keysReady() && !settingsStore.saves?.pending() && manager.status.status === 'ready'; }
  async function ensureModelSettings() {
    if (!keysReady() || settingsStore.saves?.pending()) throw Object.assign(new Error('本机设置或密钥尚待保存。'), {
      code: 'LOCAL_MODEL_SETTINGS_PENDING', publicDetail: '本机设置或密钥尚待收好，请先恢复保存，再测试连接。' });
    const result = await synchronize({ ok: true }, true);
    if (!result.synced || !keysReady()) throw Object.assign(new Error('已保存设置尚未同步。'), {
      code: 'MODEL_SETTINGS_NOT_SYNCED', publicDetail: '已保存设置尚未同步，请先恢复连接；本次没有测试。' });
  }
  const sillytavern = createSillyTavern(manager, {
    beforePaid: () => ensureModelSettings(),
    canPay: () => modelSettingsReady(),
    beforeTranslate: async () => { try { await synchronize({ ok: true }, true); } catch { /* best-effort push secrets/config */ } },
    chooseDirectory: async () => {
      const picked = await dialog.showOpenDialog(window, { title: '选择 SillyTavern 的 data/default-user 目录', properties: ['openDirectory'] });
      if (picked.canceled || !picked.filePaths?.length) return { cancelled: true };
      return { path: picked.filePaths[0] };
    },
    chooseFile: async ({ kind } = {}) => {
      const filters = kind === 'chat' ? [{ name: '聊天记录', extensions: ['jsonl', 'json'] }]
        : kind === 'character' ? [{ name: '角色卡', extensions: ['png', 'json'] }]
          : [{ name: 'JSON 文件', extensions: ['json'] }];
      const result = await dialog.showOpenDialog(window, { title: '选择要导入的原生文件', properties: ['openFile'], filters });
      if (result.canceled || !result.filePaths?.length) return { cancelled: true };
      const bytes = await fs.promises.readFile(result.filePaths[0]);
      return { filename: path.basename(result.filePaths[0]), bytes };
    },
  });
  for (const [name, channel] of Object.entries(SILLYTAVERN_CHANNELS)) handle(channel, input => sillytavern[name](input));
  const models = createModels({ manager, canProbe: modelSettingsReady, beforeProbe: ensureModelSettings });
  const opening = createOpening(manager, { beforeStart: ensureModelSettings, canStart: modelSettingsReady });
  handle('host:opening:get', input => opening.get(input));
  handle('host:opening:act', input => opening.act(input));
  const styles = createStyles(manager);
  handle('host:styles:list', () => styles.list());
  handle('host:styles:get', (id, version) => styles.get(id, version));
  handle('host:styles:save', input => styles.save(input));
  handle('host:styles:activate', input => styles.activate(input));
  handle('host:styles:preview', input => styles.preview(input));
  const memoryManagement = createMemoryManagement(manager, { beforePaid: ensureModelSettings, canPay: modelSettingsReady });
  for (const [method, channel] of Object.entries(MANAGEMENT_CHANNELS)) {
    handle(channel, input => memoryManagement[method](input));
  }
  const spreads = createSpreads(manager);
  for (const [method, channel] of Object.entries(SPREAD_CHANNELS)) {
    handle(channel, input => spreads[method](input));
  }
  handle('host:models:describe', input => models.describe(input));
  handle('host:models:catalog', input => models.catalog(input));
  handle('host:models:catalog-status', input => models.catalogStatus(input));
  handle('host:models:cancel-catalog', input => models.cancelCatalog(input));
  handle('host:models:probe', input => models.probe(input));
  handle('host:models:probe-status', input => models.probeStatus(input));
  handle('host:models:cancel-probe', input => models.cancelProbe(input));
  handle('host:models:recover-probe', input => models.recoverProbe(input));
  handle('host:sidebar:probe', input => {
    if (input?.purpose != null && input.purpose !== 'reading') throw Object.assign(new Error('请选择独立解读用途。'), { code: 'VALIDATION' });
    return models.probe({ ...input, purpose: 'reading' });
  });
  handle('host:settings:set', (patch, options) => synchronize(settingsStore.set(patch, options), true));
  handle('host:settings:save-status', input => settingsStore.saveStatus(input?.operation_id ?? null));
  handle('host:settings:recover-save', input => synchronize(settingsStore.recoverSave(input?.operation_id), true));
  handle('host:settings:sync', () => synchronize({ ok: true }, true));
  async function updateSecrets(action) {
    const result = await action();
    return synchronize(result);
  }
  const keyManager = createKeyManager({ dataDir, settingsStore, secretsStore, synchronize });
  handle('host:secrets:list', () => secretsStore.list());
  handle('host:secrets:describe', () => keyManager.describe());
  handle('host:secrets:rename', input => keyManager.rename(input));
  handle('host:secrets:set', input => keyManager.set(input));
  handle('host:secrets:remove', (name, options) => keyManager.remove(name, options));
  handle('host:secrets:save-status', input => keyManager.saveStatus(input));
  handle('host:secrets:recover-save', input => keyManager.recoverSave(input));
  handle('host:game:list-read-only', () => listReadOnly(dataDir));
  handle('host:game:read-events', (gameId) => readEvents(dataDir, gameId));
  handle('host:sidebar:open-session', input => sidebar.openSession(input));
  handle('host:sidebar:draw', input => sidebar.draw(input));
  handle('host:sidebar:note', input => sidebar.note(input));
  handle('host:sidebar:copy', input => sidebar.copy(input));
  handle('host:sidebar:allowed-into', sentence => sidebar.allowedInto(sentence));
  handle('host:sidebar:import', input => sidebar.import(input));
  handle('host:sidebar:close-session', subjectId => sidebar.closeSession(subjectId));
  for (const [channel, method] of Object.entries({
    status: 'status', history: 'history', packet: 'packet', export: 'export',
    read: 'read', 'read-status': 'readStatus', 'cancel-reading': 'cancelReading', 'revalidate-reading': 'revalidateReading',
    settings: 'settings', channel: 'channel', 'bind-subject': 'bindSubject',
    wordcards: 'wordcards', 'save-wordcards': 'saveWordcards', 'packages-config': 'packagesConfig',
    'packages-update': 'packagesUpdate', 'packages-rollback': 'packagesRollback',
    'packages-install': 'packagesInstall', 'choose-directory': 'chooseDirectory',
  })) handle(`host:sidebar:${channel}`, input => sidebar[method](input));
  handle('host:clipboard:write-text', value => sidebar.writeText(value));
  handle('host:app:info', () => ({ appVersion, engineVersion: manager.endpoint().health?.engine_version || null,
    narrator: manager.status.health?.narrator || null,
    dataDir, logDir: path.join(dataDir, 'logs'), pythonPid: manager.status.pythonPid ?? null,
    testing: env.DND_APP_TESTING === '1', electronVersion: process.versions.electron, nodeVersion: process.versions.node }));
  handle('host:character:export', async input => {
    const text = input?.text;
    if (typeof text !== 'string' || text.length > 4 * 1024 * 1024) {
      throw Object.assign(new Error('导出内容需要检查'), { code: 'CHARACTER_EXPORT_INVALID' });
    }
    const rawName = typeof input?.filename === 'string' ? path.basename(input.filename) : 'character.json';
    const filename = rawName.replace(/[<>:"|?*\x00-\x1f]/g, '_').replace(/\.json$/i, '') + '.json';
    const result = await dialog.showSaveDialog(window, {
      title: '导出角色',
      defaultPath: path.join(dataDir, 'exports', filename),
      filters: [{ name: '角色 JSON', extensions: ['json'] }],
    });
    if (result.canceled || !result.filePath) return { cancelled: true };
    atomicWrite(result.filePath, text);
    return { ok: true, filename: result.filePath };
  });
  handle('host:module-import:choose-file', async (options = {}) => {
    if (options && options.mode === 'directory') {
      const result = await dialog.showOpenDialog(window, {
        title: '选择模组文件夹',
        properties: ['openDirectory'],
      });
      if (result.canceled || !result.filePaths?.[0]) return { cancelled: true };
      return { ok: true, paths: [result.filePaths[0]], path: result.filePaths[0], mode: 'directory' };
    }
    const result = await dialog.showOpenDialog(window, {
      title: '选择模组文件或 ZIP 资源包（可多选）',
      properties: ['openFile', 'multiSelections'],
      filters: [{ name: '模组文档与资源包 (PDF / ZIP / MD / TXT / 图片)', extensions: ['pdf', 'zip', 'md', 'markdown', 'txt', 'png', 'jpg', 'jpeg', 'webp'] }],
    });
    if (result.canceled || !result.filePaths?.length) return { cancelled: true };
    return { ok: true, paths: result.filePaths, path: result.filePaths[0], mode: 'files' };
  });
  handle('host:app:open-logs', async () => {
    const error = await shell.openPath(path.join(dataDir, 'logs'));
    return error ? { ok: false, error: 'open_logs_failed' } : { ok: true };
  });
  handle('host:app:diagnostics', async () => {
    const result = await dialog.showSaveDialog(window, { title: '导出诊断包', defaultPath: path.join(dataDir, 'exports', `diagnostics-${new Date().toISOString().replaceAll(/[:.]/g, '-')}.zip`), filters: [{ name: 'ZIP', extensions: ['zip'] }] });
    if (result.canceled || !result.filePath) return { cancelled: true };
    const endpoint = manager.endpoint();
    // The latest health includes the current game; no endpoint token is exported.
    if (endpoint.status === 'ready') {
      try { endpoint.health = await manager.request('/health'); } catch { /* use last handshake */ }
    }
    const output = writeDiagnostics(result.filePath, { dataDir, logger, endpoint, settings: settingsStore.get(), appVersion });
    logger.info('diagnostics exported');
    return output;
  });
  handle('host:app:quit', () => { setImmediate(() => app.quit()); return { ok: true }; });
  const BASE_W = 1440, BASE_H = 900;
  let userZoomScale = 1.0;
  let resizeZoomTimer = null;
  const scheduleResizeTick = typeof setTimeout === 'function'
    ? fn => setTimeout(fn, 16)
    : (typeof setImmediate === 'function' ? fn => setImmediate(fn) : fn => { fn(); return null; });
  const cancelResizeTick = typeof clearTimeout === 'function' ? id => clearTimeout(id) : () => {};
  function syncProportionalZoom() {
    if (!window || window.isDestroyed?.()) return;
    const size = window?.getContentSize?.();
    if (!Array.isArray(size) || size.length < 2) return;
    const [cw, ch] = size;
    if (!Number.isFinite(cw) || !Number.isFinite(ch) || cw <= 0 || ch <= 0) return;
    const autoScale = (cw > BASE_W && ch > BASE_H)
      ? Math.min(3.0, Math.min(cw / BASE_W, ch / BASE_H))
      : 1.0;
    const effectiveZoom = Math.min(4.0, Math.max(0.6, Number((autoScale * userZoomScale).toFixed(4))));
    window.webContents?.setZoomFactor?.(effectiveZoom);
  }
  function scheduleProportionalZoom() {
    if (resizeZoomTimer !== null) return;
    resizeZoomTimer = scheduleResizeTick(() => {
      resizeZoomTimer = null;
      syncProportionalZoom();
    });
  }
  handle('host:window:minimize', () => { window?.minimize?.(); return { ok: true }; });
  handle('host:window:toggle-maximize', () => {
    if (window?.isFullScreen?.()) {
      window?.setFullScreen?.(false);
    } else if (window?.isMaximized?.()) {
      window?.unmaximize?.();
    } else {
      window?.maximize?.();
    }
    syncProportionalZoom();
    return { ok: true, maximized: Boolean(window?.isMaximized?.() || window?.isFullScreen?.()) };
  });
  handle('host:window:close', () => { window?.close?.(); return { ok: true }; });
  handle('host:window:state', () => ({
    ok: true,
    frameless: true,
    maximized: Boolean(window?.isMaximized?.() || window?.isFullScreen?.()),
  }));
  lanAccess = createLanAccess({
    dataDir,
    distDir,
    safeStorage,
    powerSaveBlocker: powerSaveBlocker || null,
    logger,
    manager,
    extensions,
    settingsStore,
    env,
    appOrigin: APP_ORIGIN,
    invokeLocalIpc: async (channel, args = []) => {
      const fn = localHandlers.get(channel);
      if (!fn) return { ok: false, error: 'LAN_DESKTOP_ONLY', detail: '这项操作需要在电脑端窗口完成。' };
      return fn(args);
    },
  });
  handle('host:lan:get', () => lanAccess.getState());
  handle('host:lan:set-enabled', input => lanAccess.setEnabled(input));
  handle('host:lan:regenerate', () => lanAccess.regenerateToken());
  handle('host:lan:set-tunnel', payload => lanAccess.setTunnelEnabled(payload || {}));
  handle('host:lan:set-keep-awake', payload => lanAccess.setKeepAwake(payload || {}));

  const menu = Menu.buildFromTemplate([
    { label: '路标台', submenu: [{ label: '退出', accelerator: 'Alt+F4', click: () => app.quit() }] },
    { label: '查看', submenu: [
      { label: '开发者工具', accelerator: 'Ctrl+Shift+I', click: () => window?.webContents?.toggleDevTools?.() },
      { label: '重新载入页面', accelerator: 'Ctrl+R', click: () => window?.webContents?.reload?.() },
      { type: 'separator' },
      { label: '实际大小', accelerator: 'CommandOrControl+0', click: () => { userZoomScale = 1.0; syncProportionalZoom(); } },
      { label: '放大', accelerator: 'CommandOrControl+Plus', click: () => { userZoomScale = Math.min(2.0, userZoomScale * 1.1); syncProportionalZoom(); } },
      { label: '放大（等号键）', accelerator: 'CommandOrControl+=', visible: false, click: () => { userZoomScale = Math.min(2.0, userZoomScale * 1.1); syncProportionalZoom(); } },
      { label: '缩小', accelerator: 'CommandOrControl+-', click: () => { userZoomScale = Math.max(0.6, userZoomScale / 1.1); syncProportionalZoom(); } },
      { type: 'separator' },
      { label: '全屏切换', accelerator: 'F11', click: () => {
        if (!window || window.isDestroyed?.()) return;
        window.setFullScreen?.(!window.isFullScreen?.());
        syncProportionalZoom();
      } },
    ] },
  ]);
  Menu.setApplicationMenu(menu);

  if (bootFailure) manager.setStatus({ status: 'failed', detail: bootFailure.detail });
  else await manager.start();
  if (quitting) return { manager, logger, lanAccess };
  await lanAccess.init();
  if (quitting) { await lanAccess.stop(); return { manager, logger, lanAccess }; }
  const workArea = electron.screen?.getPrimaryDisplay?.()?.workAreaSize;
  const hasLargeWorkArea = Boolean(workArea && workArea.width > 1512 && workArea.height > 982);
  const initialWidth = hasLargeWorkArea ? Math.max(1512, Math.round(workArea.width * 0.90)) : 1512;
  const initialHeight = hasLargeWorkArea ? Math.max(982, Math.round(workArea.height * 0.90)) : 982;
  window = new BrowserWindow({ width: initialWidth, height: initialHeight, minWidth: 1080, minHeight: 720,
    frame: false, autoHideMenuBar: true,
    title: '路标台', backgroundColor: '#13110e', icon: path.join(__dirname, 'app-icon.png'), show: false,
    webPreferences: { preload: path.join(__dirname, 'preload.cjs'), nodeIntegration: false, contextIsolation: true,
      sandbox: true, webSecurity: true, allowRunningInsecureContent: false, spellcheck: false } });
  window.setMenuBarVisibility?.(false);
  syncProportionalZoom();
  if (env.DND_APP_TESTING === '1' && typeof env.DND_FIXTURE_WINDOW_TITLE === 'string') {
    const title = env.DND_FIXTURE_WINDOW_TITLE.slice(0, 160);
    window.on('page-title-updated', event => { event.preventDefault(); window.setTitle?.(title); });
    window.setTitle?.(title);
  }
  function revealWindow(reason) {
    if (!window || window.isDestroyed()) return;
    syncProportionalZoom();
    if (window.isMinimized()) window.restore();
    if (!window.isVisible()) window.show();
    window.focus();
    logger.info('window visible', { reason, visible: window.isVisible(), focused: window.isFocused(), minimized: window.isMinimized() });
  }
  window.once('ready-to-show', () => {
    syncProportionalZoom();
    logger.info('window ready-to-show', { visible: window.isVisible() });
    revealWindow('ready-to-show');
  });
  window.webContents?.on?.('did-finish-load', () => {
    syncProportionalZoom();
    logger.info('window did-finish-load', { visible: window.isVisible() });
  });
  window.on?.('resize', scheduleProportionalZoom);
  window.on?.('maximize', syncProportionalZoom);
  window.on?.('unmaximize', syncProportionalZoom);
  window.on?.('enter-full-screen', syncProportionalZoom);
  window.on?.('leave-full-screen', syncProportionalZoom);
  window.on?.('closed', () => {
    if (resizeZoomTimer !== null) { cancelResizeTick(resizeZoomTimer); resizeZoomTimer = null; }
  });
  window.on('close', (event) => { if (!readyToQuit) { event.preventDefault(); app.quit(); } });
  window.webContents.setWindowOpenHandler(() => ({ action: 'deny' }));
  window.webContents.on('will-navigate', (event, url) => { if (!url.startsWith(APP_ORIGIN + '/')) event.preventDefault(); });
  window.webContents.on('will-frame-navigate', (details) => {
    if (!details || typeof details.url !== 'string') return;
    const allowedFrame = details.isMainFrame
      ? details.url.startsWith(APP_ORIGIN + '/')
      : details.url.startsWith(`${APP_ORIGIN}/${ST_SANDBOX_FILENAME}`);
    if (!allowedFrame) details.preventDefault?.();
  });
  window.webContents.session.setPermissionRequestHandler((_webContents, _permission, callback) => callback(false));
  window.webContents.session.webRequest.onBeforeRequest((details, callback) => {
    const allowed = details.url.startsWith(APP_ORIGIN + '/') || details.url.startsWith(`http://127.0.0.1:${manager.port}/`) || details.url.startsWith('devtools://');
    callback({ cancel: !allowed });
  });
  await window.loadURL(APP_ORIGIN + '/index.html');
  // Some desktop sessions finish loading without delivering ready-to-show.
  // A completed local document is sufficient to present the application.
  revealWindow('load-complete');
  return { manager, logger, getWindow: () => window, settingsStore, secretsStore, lanAccess };
}

// Electron's ESM bootstrap can report require.main as "electron" for a CJS
// entry, so identify the explicit application argument as well.
const entryArgument = process.argv[1] ? path.resolve(process.argv[1]) : null;
const isDesktopEntry = process.versions.electron && process.type === 'browser'
  && (entryArgument === path.resolve(__dirname, '..') || entryArgument === __filename);
if (require.main === module || isDesktopEntry) {
  const electron = require('electron');
  run(electron).catch((error) => {
    // Startup errors are identified by code so environment or secret data stays local.
    console.error(`应用启动未完成（${error.code || error.name || 'STARTUP_FAILED'}）`);
    electron.app?.quit();
  });
}

module.exports = { run, APP_ORIGIN, CSP };
