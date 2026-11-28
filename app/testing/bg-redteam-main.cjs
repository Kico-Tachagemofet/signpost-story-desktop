'use strict';
// Main-process authority probe with in-memory Electron and host, no native UI.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { EventEmitter } = require('node:events');
const { SettingsStore } = require('../electron/storage.cjs');
const managerModule = require('../electron/host-manager.cjs');
const originalManager = managerModule.HostManager;
const appDir = path.resolve(__dirname, '..');
const dataDir = path.join(appDir, '.testdata-bg-redteam', `main-${Date.now()}`);
let stopped = false, passed = 0;
function check(label, condition) { assert.ok(condition, label); passed++; console.log(`[PASS] ${label}`); }
class NoModelHost extends EventEmitter {
  constructor({ settingsStore }) { super(); this.settingsStore = settingsStore; this.status = { status: 'starting' }; }
  endpoint() { return structuredClone(this.status); }
  async start() { this.status = { status: 'ready', port: 33333, token: 'in-memory-test-only', health: { engine_version: '0.1.0+dev', narrator: { adapter: 'claude_cli', model: null } } }; return this.endpoint(); }
  async stop() { stopped = true; }
  async request() { throw new Error('main-authority probe makes no host requests'); }
}
managerModule.HostManager = NoModelHost;
delete require.cache[require.resolve('../electron/main.cjs')];
const { run, APP_ORIGIN } = require('../electron/main.cjs');
managerModule.HostManager = originalManager;
const channels = new Map();
const app = new EventEmitter();
Object.assign(app, { setName() {}, setPath() {}, whenReady: async () => {}, requestSingleInstanceLock: () => true,
  releaseSingleInstanceLock() {}, commandLine: { appendSwitch() {} }, finished: false,
  quit() { const event = { prevented: false, preventDefault() { this.prevented = true; } }; this.emit('before-quit', event); if (!event.prevented) this.finished = true; } });
let window;
class InMemoryWindow extends EventEmitter {
  constructor(options) {
    super(); this.options = options; this.visible = false; this.focused = false;
    this.webContents = new EventEmitter();
    Object.assign(this.webContents, { mainFrame: { url: APP_ORIGIN + '/index.html' }, send() {}, setWindowOpenHandler() {},
      session: { setPermissionRequestHandler() {}, webRequest: { onBeforeRequest() {}, onBeforeSendHeaders() { throw new Error('preflight transition hook must be removed'); } } } });
    window = this;
  }
  isDestroyed() { return false; } isMinimized() { return false; } isVisible() { return this.visible; } isFocused() { return this.focused; }
  show() { this.visible = true; } focus() { this.focused = true; } async loadURL(url) { this.webContents.mainFrame.url = url; }
}
const electron = { app, BrowserWindow: InMemoryWindow, clipboard: { writeText() {} }, ipcMain: { handle(channel, callback) { channels.set(channel, callback); } },
  protocol: { registerSchemesAsPrivileged() {}, handle: async () => {} }, Menu: { buildFromTemplate: value => value, setApplicationMenu() {} },
  safeStorage: { isEncryptionAvailable: () => false }, shell: {}, dialog: {} };

(async () => {
  const fresh = new SettingsStore(path.join(dataDir, 'fresh')).get();
  check('fresh settings default to CLI with model null', fresh.providers[0].kind === 'claude_cli' && fresh.roles.beat.provider === fresh.providers[0].id && fresh.roles.beat.model === null);
  for (const [label, saved] of [
    ['old-empty', { providers: [], roles: {}, rules: { check_proposal_cap: 4, recent_beats: 9, sidequest_module: 'off' } }],
    ['old-http', { providers: [{ id: 'anthropic-old', kind: 'anthropic', base_url: null, key_ref: { store: 'env', name: 'FAKE_BG_KEY_NAME' } }, { id: 'compatible-old', kind: 'openai-compatible', base_url: 'https://example.invalid/v1', key_ref: null }],
      roles: { beat: { provider: 'compatible-old', model: 'http-old-model' }, reading: { provider: 'anthropic-old', model: 'reading-old' } },
      rules: { check_proposal_cap: 3, recent_beats: 8, sidequest_module: 'off' } }],
  ]) {
    const directory = path.join(dataDir, label), filename = path.join(directory, 'settings', 'settings.json');
    fs.mkdirSync(path.dirname(filename), { recursive: true }); fs.writeFileSync(filename, JSON.stringify(saved));
    const store = new SettingsStore(directory), loaded = store.get();
    if (label === 'old-empty') check('only old empty configuration migrates and rules survive', loaded.providers[0].kind === 'claude_cli' && loaded.rules.recent_beats === 9 && loaded.rules.check_proposal_cap === 4);
    else {
      check('legacy HTTP providers keys roles and rules survive exactly', JSON.stringify(loaded) === JSON.stringify(saved));
      check('ordinary rule edit preserves all HTTP role selections', store.set({ rules: { recent_beats: 10 } }).ok === true && store.get().roles.reading.model === 'reading-old' && store.get().roles.beat.provider === 'compatible-old');
      check('HTTP model cannot be silently cleared', store.set({ roles: { beat: { provider: 'compatible-old', model: null } } }).ok === false);
    }
  }
  const runtime = await run(electron, { DND_APP_DATA_DIR: path.join(dataDir, 'runtime') });
  const event = { sender: window.webContents, senderFrame: window.webContents.mainFrame };
  const invoke = (channel, payload, source = event) => channels.get(channel)(source, payload);
  check('preflight token-injection transition is absent', Boolean(runtime.getWindow()));
  check('renderer has no Node and keeps process isolation', window.options.webPreferences.nodeIntegration === false && window.options.webPreferences.contextIsolation === true && window.options.webPreferences.sandbox === true);
  const guarded = [...channels.keys()].filter(name => name.startsWith('host:sidebar:') || name.startsWith('host:clipboard:'));
  for (const source of [ { sender: {}, senderFrame: window.webContents.mainFrame },
    { sender: window.webContents, senderFrame: { url: APP_ORIGIN + '/index.html' } }, { sender: window.webContents, senderFrame: null } ]) {
    check('IPC rejects foreign sender or same-origin child frame', (await Promise.all(guarded.map(channel => invoke(channel, {}, source)))).every(result => result.error === 'untrusted_page'));
  }
  const originalURL = event.senderFrame.url;
  for (const url of ['https://example.invalid/', 'app://grimoire.evil/index.html', 'app://grimoire@evil/index.html']) {
    event.senderFrame.url = url;
    check(`IPC rejects false origin ${url}`, (await invoke('host:sidebar:open-session', {})).error === 'untrusted_page');
  }
  event.senderFrame.url = originalURL;
  check('untrusted subject path fails in actual IPC handler', (await invoke('host:sidebar:open-session', { subject: { subject_id: '..' } })).error === 'VALIDATION');
  check('malformed clipboard shape fails in actual IPC handler', (await invoke('host:clipboard:write-text', { text: 'bad' })).error === 'VALIDATION');
  for (const subject_id of ['leon', 'hermes']) check(`actual IPC opens ${subject_id}`, Boolean((await invoke('host:sidebar:open-session', { subject: { subject_id } })).sidebar_session_id));
  app.quit();
  const closingResult = await invoke('host:sidebar:draw', { subject_id: 'leon' });
  for (let i = 0; !app.finished && i < 100; i++) await new Promise(resolve => setImmediate(resolve));
  check('app closing refuses new IPC and stops host after cleanup', closingResult.error === 'application_closing' && app.finished && stopped);
  const states = ['leon', 'hermes'].map(subject => JSON.parse(fs.readFileSync(path.join(dataDir, 'runtime', 'sidebar', subject, 'session_state.json'))));
  check('actual main quit path closes every sidebar object', states.every(state => state.status === 'CLOSED' && state.closed_reason === 'app_exit'));
  console.log(JSON.stringify({ passed, native_ui_opened: 0, model_calls: 0, host_requests: 0, dataDir }));
})().catch(error => { console.error(error.stack); process.exitCode = 1; });
