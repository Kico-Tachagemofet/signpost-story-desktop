'use strict';

const fs = require('node:fs');
const path = require('node:path');
const net = require('node:net');
const crypto = require('node:crypto');
const readline = require('node:readline');
const { spawn } = require('node:child_process');
const { EventEmitter } = require('node:events');
const { withSpiritSources } = require('./spirit-bootstrap.cjs');

const EXPECTED = Object.freeze({ api_contract: 'engine-api/1', event_contract: 'events/1', narrator_contract: 'narrator/1' });
const RESTART_DELAYS_MS = Object.freeze([0, 2000, 5000]);
const NO_LOGGER = { info() {}, warn() {}, error() {}, addSecrets() {}, redact: (text) => String(text) };
const CLAUDE_CLI_ENVIRONMENT = new Set(['anthropic_base_url', 'anthropic_auth_token', 'anthropic_api_key', 'anthropic_model',
  'anthropic_default_haiku_model', 'anthropic_default_sonnet_model', 'anthropic_default_opus_model', 'claude_config_dir',
  'http_proxy', 'https_proxy', 'all_proxy', 'no_proxy']);
const KIMI_CLI_ENVIRONMENT = new Set(['dnd_kimi_exe', 'dnd_kimi_home', 'dnd_kimi_cache_dir', 'dnd_kimi_shell_path']);

function checkHealth(health, appVersion = '0.1.0+dev') {
  if (!health || typeof health !== 'object' || health.ok !== true) return { status: 'failed', detail: '引擎健康检查没有完成' };
  for (const [key, value] of Object.entries(EXPECTED)) {
    if (health[key] !== value) return { status: 'mismatch', detail: `引擎版本不匹配：期望 ${value}，得到 ${health[key] ?? '空值'}`, mismatch: key };
  }
  if (health.ready !== true) return { status: 'failed', detail: `引擎未就绪：${health.reason || '自检尚未完成'}` };
  if (!Number.isInteger(health.state_schema) || !Number.isInteger(health.pack_schema)) return { status: 'failed', detail: '引擎版本资料不完整' };
  if (!health.scripts || ['jiaobei', 'lenormand', 'astro'].some((name) => health.scripts[name] !== true)) return { status: 'failed', detail: '引擎未就绪：符号脚本需要补齐' };
  return { status: 'ready', detail: '引擎就绪', version_warning: health.engine_version !== appVersion };
}

function parseEngineCommand(value, fallback) {
  if (!value) return [...fallback];
  if (Array.isArray(value)) {
    if (!value.length || value.some((part) => typeof part !== 'string' || !part || part.includes('\0'))) throw new Error('ENGINE_CMD 需要非空的字符串参数列表');
    return [...value];
  }
  if (typeof value !== 'string' || value.includes('\0') || /[\r\n]/.test(value)) throw new Error('ENGINE_CMD 格式需要检查');
  if (value.trim().startsWith('[')) return parseEngineCommand(JSON.parse(value), fallback);
  const argv = [];
  let word = '', quote = null, active = false;
  for (let i = 0; i < value.length; i += 1) {
    const char = value[i];
    if (quote) {
      if (char === quote) { quote = null; active = true; }
      else if (char === '\\' && value[i + 1] === quote) { word += value[++i]; }
      else word += char;
    } else if (char === '"' || char === "'") { quote = char; active = true; }
    else if (/\s/.test(char)) { if (active || word) { argv.push(word); word = ''; active = false; } }
    else { word += char; active = true; }
  }
  if (quote) throw new Error('ENGINE_CMD 的引号需要成对');
  if (active || word) argv.push(word);
  if (!argv.length || argv.some((part) => !part)) throw new Error('ENGINE_CMD 需要可执行文件与参数');
  return argv;
}

function findScriptsDir(repoDir, env = process.env) {
  const required = ['jiaobei.py', 'lenormand.py', 'tarot_astro_draw.py'];
  const candidates = env.DND_SCRIPTS_DIR ? [path.resolve(repoDir, env.DND_SCRIPTS_DIR)]
    : [path.join(repoDir, 'symbols'), path.join(path.dirname(repoDir), '.claude', 'scripts')];
  return candidates.find((directory) => required.every((name) => fs.existsSync(path.join(directory, name)))) || candidates[0];
}

function findPython(repoDir, env = process.env) {
  if (env.DND_PYTHON) return env.DND_PYTHON;
  const candidates = [
    path.join(repoDir, 'runtime', 'python', 'python.exe'),
    path.join(repoDir, 'python', 'python.exe'),
    path.join(repoDir, '.venv', 'Scripts', 'python.exe'),
    path.join(repoDir, '.venv', 'bin', 'python'),
  ];
  return candidates.find(filename => fs.existsSync(filename)) || (process.platform === 'win32' ? 'python' : 'python3');
}

function usesBundledPython(pythonExecutable) {
  if (!pythonExecutable || pythonExecutable === 'python' || pythonExecutable === 'python3') return false;
  const resolved = path.resolve(String(pythonExecutable));
  const dir = path.dirname(resolved);
  if (/[\\/](?:runtime[\\/])?python$/i.test(dir)) return true;
  try {
    return fs.readdirSync(dir).some(name => /^python\d+\._pth$/i.test(name));
  } catch {
    return false;
  }
}

function cleanEnvironment(env, settings, { isolatedPython = false } = {}) {
  const allowed = new Set([
    'path', 'pathext', 'systemroot', 'windir', 'comspec', 'temp', 'tmp', 'userprofile', 'appdata', 'localappdata',
    'homedrive', 'homepath', 'home', 'username', 'user', 'lang', 'lc_all', 'py_python', 'pylauncher_allow_install',
    'dnd_narrator_transport_retries', 'dnd_narrator_repair_retries', 'DND_PUBLIC_EDITION',
    'google_translate_api_key',
  ].map((item) => item.toLowerCase()));
  const secrets = new Set((settings.providers || []).filter((provider) => provider.key_ref?.store === 'env').map((provider) => provider.key_ref.name.toLowerCase()));
  if (settings.speech?.key_ref?.store === 'env') secrets.add(settings.speech.key_ref.name.toLowerCase());
  const out = {};
  for (const [key, value] of Object.entries(env)) {
    const name = key.toLowerCase();
    // CLI backend configuration is inherited separately from app HTTP key references.
    if (CLAUDE_CLI_ENVIRONMENT.has(name) || KIMI_CLI_ENVIRONMENT.has(name)
        || (allowed.has(name) || key.startsWith('DND_FIXTURE_')) && !secrets.has(name)) out[key] = value;
  }
  out.PYTHONUTF8 = '1';
  out.PYTHONIOENCODING = 'utf-8';
  if (isolatedPython || env.PYTHONNOUSERSITE === '1') {
    out.PYTHONNOUSERSITE = '1';
  }
  return out;
}

function allocatePort(preferred = 0) {
  return new Promise((resolve, reject) => {
    const server = net.createServer();
    server.unref();
    server.once('error', (error) => { if (preferred) allocatePort(0).then(resolve, reject); else reject(error); });
    server.listen({ port: preferred, host: '127.0.0.1', exclusive: true }, () => {
      const port = server.address().port;
      server.close((error) => error ? reject(error) : resolve(port));
    });
  });
}

class HostManager extends EventEmitter {
  constructor(options = {}) {
    super();
    this.repoDir = path.resolve(options.repoDir || path.join(__dirname, '..', '..'));
    this.appDir = path.resolve(options.appDir || path.join(this.repoDir, 'app'));
    this.dataDir = path.resolve(options.dataDir || path.join(this.appDir, '.devdata'));
    this.env = options.env || process.env;
    this.settingsStore = options.settingsStore || { get: () => ({ providers: [], roles: {}, rules: {} }) };
    this.secretsStore = options.secretsStore || { values: () => ({}) };
    this.logger = options.logger || NO_LOGGER;
    this.spawnImpl = options.spawnImpl || spawn;
    this.fetchImpl = options.fetchImpl || globalThis.fetch;
    this.readyTimeoutMs = options.readyTimeoutMs ?? 30000;
    this.shutdownTimeoutMs = options.shutdownTimeoutMs ?? 10000;
    this.appVersion = options.appVersion || '0.1.0+dev';
    this.origin = options.origin || 'app://grimoire';
    this.child = null;
    this.token = null;
    this.port = null;
    this.status = { status: 'starting', port: null, token: null, health: null, pythonPid: null, detail: '正在启动引擎' };
    this.stderr = [];
    this.restartTimes = [];
    this.restartTimer = null;
    this.startPromise = null;
    this.stopPromise = null;
    this.stopping = false;
    this.intentionalChildren = new WeakSet();
    this.generation = 0;
  }
  endpoint() { return JSON.parse(JSON.stringify(this.status)); }
  setStatus(patch) {
    this.status = { ...this.status, ...patch };
    this.emit('status', this.endpoint());
    return this.endpoint();
  }
  resolveSecrets(settings = this.settingsStore.get()) {
    const secrets = this.secretsStore.values();
    // API credentials come only from the app's existing encrypted local store.
    // Legacy env references remain visible configuration; no environment value
    // is read or migrated. Runtime selection asks the user to save a local key.
    this.logger.addSecrets(Object.values(secrets));
    return secrets;
  }
  async start() {
    if (this.startPromise) return this.startPromise;
    if (this.child && ['ready', 'mismatch', 'failed'].includes(this.status.status)) return this.endpoint();
    if (this.stopPromise) { await this.stopPromise; this.stopPromise = null; }
    this.stopping = false;
    const generation = ++this.generation;
    this.startPromise = this._start(generation).finally(() => { this.startPromise = null; });
    return this.startPromise;
  }
  async _start(generation) {
    this.setStatus({ status: this.restartTimes.length ? 'down' : 'starting', token: null, health: null, pythonPid: null,
      detail: this.restartTimes.length ? '引擎断了，正在重启' : '正在启动引擎' });
    try {
      for (let bindAttempt = 0; bindAttempt <= 3; bindAttempt += 1) {
        if (this.stopping || generation !== this.generation) return this.endpoint();
        this.port = await allocatePort(bindAttempt ? 0 : (this.port || 0));
        this.token = crypto.randomBytes(32).toString('hex');
        this.logger.addSecrets([this.token]);
        try {
          const ready = await this._spawnAndWait(generation);
          if (this.stopping || generation !== this.generation) return this.endpoint();
          this.port = ready.port;
          const health = await this.request('/health', { allowUnready: true, timeoutMs: 5000 });
          if (this.stopping || generation !== this.generation || !this.child) return this.endpoint();
          const result = checkHealth(health, this.appVersion);
          this.logger.info('engine handshake', { status: result.status, port: this.port, pid: ready.pid, launcherPid: this.child.pid,
            api_contract: health.api_contract, event_contract: health.event_contract, narrator_contract: health.narrator_contract });
          return this.setStatus({ ...result, health, port: this.port, token: this.token, pythonPid: ready.pid });
        } catch (error) {
          if (error.exitCode === 3 && bindAttempt < 3 && !this.stopping) {
            this.logger.warn('engine port retry', { attempt: bindAttempt + 1 });
            continue;
          }
          throw error;
        }
      }
    } catch (error) {
      if (this.stopping || generation !== this.generation) return this.endpoint();
      this.logger.error('engine start failed', { reason: this.logger.redact(error.message), code: error.code || null });
      const child = this.child;
      if (child) { this.intentionalChildren.add(child); child.kill(); }
      this.child = null;
      this.token = null;
      return this.setStatus({ status: 'failed', token: null, health: null, pythonPid: null,
        detail: error.code === 'READY_TIMEOUT' ? '引擎没有起来：等待就绪超时' : `引擎没有起来：${this.logger.redact(error.message)}` });
    }
    return this.endpoint();
  }
  _spawnAndWait(generation) {
    this.logger.addSecrets(Object.entries(this.env).filter(([key]) => CLAUDE_CLI_ENVIRONMENT.has(key.toLowerCase()) || KIMI_CLI_ENVIRONMENT.has(key.toLowerCase()) || key.toLowerCase() === 'google_translate_api_key').map(([, value]) => value));
    const settings = withSpiritSources(this.settingsStore.get(), this.appDir, this.env);
    const entry = this.env.DND_HOST_ENTRY ? path.resolve(this.repoDir, this.env.DND_HOST_ENTRY) : path.join(this.repoDir, 'service', 'main.py');
    const argv = parseEngineCommand(this.env.ENGINE_CMD, [findPython(this.repoDir, this.env), '-X', 'utf8', entry]);
    const boot = { boot: 1, host: '127.0.0.1', port: this.port, token: this.token, data_dir: this.dataDir,
      packs_builtin_dir: path.join(this.repoDir, 'packs'), scripts_dir: findScriptsDir(this.repoDir, this.env),
      log_dir: path.join(this.dataDir, 'logs', 'engine'), renderer_origin: this.origin, secrets: this.resolveSecrets(settings),
      config: { ...settings, ...(this.desktopExtensions ? { desktop_extensions: this.desktopExtensions } : {}) } };
    this.stderr = [];
    this.logger.info('engine spawn', { port: this.port, generation, scripts_dir: boot.scripts_dir });
    const isolatedPython = usesBundledPython(argv[0]);
    const child = this.spawnImpl(argv[0], argv.slice(1), {
      cwd: this.repoDir,
      env: cleanEnvironment(this.env, settings, { isolatedPython }),
      shell: false,
      windowsHide: true,
      stdio: ['pipe', 'pipe', 'pipe'],
    });
    this.child = child;
    let announced = false;
    const stdoutLines = readline.createInterface({ input: child.stdout });
    const stderrLines = readline.createInterface({ input: child.stderr });
    stderrLines.on('line', (line) => {
      this.stderr.push(this.logger.redact(line.slice(0, 16384)));
      if (this.stderr.length > 200) this.stderr.shift();
    });
    return new Promise((resolve, reject) => {
      let settled = false;
      const settle = (error, value) => {
        if (settled) return;
        settled = true;
        clearTimeout(timer);
        if (error) reject(error); else resolve(value);
      };
      const timer = setTimeout(() => {
        this.intentionalChildren.add(child);
        child.kill();
        settle(Object.assign(new Error('READY timeout'), { code: 'READY_TIMEOUT' }));
      }, this.readyTimeoutMs);
      stdoutLines.on('line', (line) => {
        if (!line.startsWith('READY ')) { this.logger.info('engine stdout', this.logger.redact(line.slice(0, 16384))); return; }
        if (announced) return;
        try {
          const ready = JSON.parse(line.slice(6));
          // A venv launcher can have a different PID from the READY service.
          if (!Number.isInteger(ready.port) || ready.port < 1 || ready.port > 65535 || !Number.isInteger(ready.pid) || ready.pid < 1) throw new Error('引擎就绪资料需要检查');
          announced = true;
          settle(null, ready);
        } catch (error) { settle(error); }
      });
      child.once('error', (error) => settle(error));
      child.stdin.on('error', (error) => { if (!announced) settle(error); });
      child.once('exit', (code, signal) => {
        stdoutLines.close(); stderrLines.close();
        if (this.child === child) { this.child = null; this.setStatus({ pythonPid: null }); }
        this.logger.info('engine exit', { code, signal, expected: this.stopping || this.intentionalChildren.has(child) });
        if (!settled) settle(Object.assign(new Error(`引擎提前退出（${code ?? signal ?? '未知'}）`), { exitCode: code }));
        else if (announced && !this.stopping && !this.intentionalChildren.has(child) && generation === this.generation) this._handleCrash(code, signal);
      });
      child.stdin.end(JSON.stringify(boot) + '\n');
    });
  }
  _handleCrash(code, signal) {
    if (this.stopping || this.restartTimer) return;
    this.logger.error('engine disconnected', { code, signal, stderr: this.stderr.slice(-50) });
    this.token = null;
    const now = Date.now();
    this.restartTimes = this.restartTimes.filter((time) => now - time < 120000);
    if (this.restartTimes.length >= 3) {
      this.setStatus({ status: 'failed', token: null, pythonPid: null, detail: '引擎无法启动，请查看诊断或重试' });
      return;
    }
    const delay = RESTART_DELAYS_MS[this.restartTimes.length];
    this.restartTimes.push(now);
    this.setStatus({ status: 'down', token: null, pythonPid: null, restart_attempt: this.restartTimes.length, detail: '引擎断了，正在重启' });
    this.restartTimer = setTimeout(async () => {
      this.restartTimer = null;
      if (this.stopping) return;
      // A child can exit between READY and the first health response.
      if (this.startPromise) await this.startPromise;
      const result = await this.start();
      if (result.status === 'failed' && !this.stopping && !this.child) this._handleCrash(null, 'restart_failed');
    }, delay);
  }
  async request(route, { method = 'GET', body, allowUnready = false, timeoutMs = 5000 } = {}) {
    if (!this.port || !this.token || (!allowUnready && this.status.status !== 'ready')) throw new Error('引擎尚未连接');
    const response = await this.fetchImpl(`http://127.0.0.1:${this.port}${route}`, {
      method, headers: { 'X-Host-Token': this.token, ...(body === undefined ? {} : { 'Content-Type': 'application/json' }) },
      ...(body === undefined ? {} : { body: JSON.stringify(body) }), signal: AbortSignal.timeout(timeoutMs),
    });
    const value = await response.json();
    if (!response.ok || value.ok === false) {
      // Only public error codes cross IPC; remote bodies may contain request values.
      throw Object.assign(new Error(`引擎请求未完成（${response.status}）`), { code: value.error?.code || 'ENGINE_REQUEST_FAILED', status: response.status,
        ...((route.startsWith('/sillytavern') || /^\/extensions\/[a-z][a-z0-9-]{0,63}\/maintenance$/.test(route)
          || route === '/host/shutdown' && value.error?.code === 'ST_STORAGE_SAVE_PENDING')
          && typeof value.error?.detail === 'string' && value.error.detail.length <= 500
          ? { publicDetail: value.error.detail } : {}),
        ...(route.startsWith('/sillytavern')
          ? Object.fromEntries(['registered', 'model_sent', 'result_saved'].filter(key => typeof value.error?.[key] === 'boolean')
            .map(key => [key, value.error[key]])) : {}),
        ...(route.startsWith('/sillytavern') && ['registration', 'result'].includes(value.error?.storage_stage)
          ? { storage_stage: value.error.storage_stage } : {}),
        ...(route.startsWith('/style/presets') && value.error?.code === 'VERSION_CONFLICT'
          && typeof value.error.current_version === 'string' && value.error.current_version.length <= 128
          ? { current_version: value.error.current_version } : {}),
        ...(value.error?.not_started === true ? { not_started: true } : {}) });
    }
    return value;
  }
  async refreshHealth() {
    const health = await this.request('/health');
    this.setStatus({ ...checkHealth(health, this.appVersion), health });
    return health;
  }
  async pushConfig() {
    const result = await this.request('/host/config', { method: 'POST', body: withSpiritSources(this.settingsStore.get(), this.appDir, this.env) });
    await this.refreshHealth();
    return result;
  }
  async pushSecrets() { return this.request('/host/secrets', { method: 'POST', body: { secrets: this.resolveSecrets() } }); }
  async retry() {
    await this.stop();
    this.restartTimes = [];
    this.stopPromise = null;
    this.setStatus({ status: 'starting', restart_attempt: 0, health: null, pythonPid: null, detail: '正在启动引擎' });
    return this.start();
  }
  async stop() {
    if (this.stopPromise) return this.stopPromise;
    this.stopPromise = this._stop();
    return this.stopPromise;
  }
  async _stop() {
    const previousStatus = this.endpoint(), previousGeneration = this.generation;
    this.stopping = true;
    ++this.generation;
    this.setStatus({ pythonPid: null });
    if (this.restartTimer) { clearTimeout(this.restartTimer); this.restartTimer = null; }
    const child = this.child;
    if (!child) { this.token = null; return; }
    this.intentionalChildren.add(child);
    const exited = new Promise((resolve) => { if (child.exitCode !== null || child.signalCode !== null) resolve(true); else child.once('exit', () => resolve(true)); });
    const startedAt = Date.now();
    const shutdown = this.request('/host/shutdown', { method: 'POST', body: {}, allowUnready: true, timeoutMs: this.shutdownTimeoutMs })
      .then(() => null).catch((error) => {
        this.logger.warn('engine shutdown request', { code: error.code || 'SHUTDOWN_REQUEST_FAILED' });
        return error.code === 'ST_STORAGE_SAVE_PENDING' ? { savePending: error } : null;
      });
    let timer;
    const timeout = new Promise((resolve) => { timer = setTimeout(() => resolve(false), this.shutdownTimeoutMs); });
    const refusal = shutdown.then(result => result?.savePending ? result : exited);
    const graceful = await Promise.race([exited, timeout, refusal]);
    clearTimeout(timer);
    if (graceful?.savePending) {
      this.intentionalChildren.delete(child);
      this.stopping = false;
      this.stopPromise = null;
      this.generation = previousGeneration;
      this.setStatus(previousStatus);
      throw graceful.savePending;
    }
    if (!graceful) {
      this.logger.warn('engine shutdown force', { pid: child.pid, elapsed_ms: Date.now() - startedAt });
      child.kill('SIGKILL');
      await Promise.race([exited, new Promise((resolve) => setTimeout(resolve, 1000))]);
    }
    await shutdown;
    if (this.child === child) this.child = null;
    this.token = null;
    this.setStatus({ status: 'down', token: null, pythonPid: null, detail: '引擎已关闭' });
  }
}

module.exports = { HostManager, checkHealth, parseEngineCommand, findScriptsDir, findPython, allocatePort, cleanEnvironment,
  EXPECTED, RESTART_DELAYS_MS };
