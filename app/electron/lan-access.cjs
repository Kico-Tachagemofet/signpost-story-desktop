'use strict';

const fs = require('node:fs');
const path = require('node:path');
const os = require('node:os');
const http = require('node:http');
const crypto = require('node:crypto');
const childProcess = require('node:child_process');
const { isDeepStrictEqual } = require('node:util');
const { atomicWrite } = require('./file-save.cjs');
const { ST_SANDBOX_FILENAME, ST_SANDBOX_CSP, ST_SANDBOX_HTML } = require('./st-sandbox-page.cjs');
const { encodeQrSvg } = require('./qr-code.cjs');

const DEFAULT_PORT = 7788;
const COOKIE_NAME = 'grimoire_lan';
const COOKIE_MAX_AGE_SECONDS = 31536000;
const MAX_IPC_BODY_BYTES = 2 * 1024 * 1024;
const MAX_ENGINE_POST_BYTES = 4 * 1024 * 1024;
const MAX_RATE_LIMIT_KEYS = 256;
const TUNNEL_TAIL_LIMIT = 4096;
const ROBOTS_NOINDEX = 'noindex, nofollow, noarchive';
const TRYCLOUDFLARE_URL_RE = /https:\/\/([a-z0-9-]{3,100}\.trycloudflare\.com)\b/gi;
const TRYCLOUDFLARE_HOST_RE = /^[a-z0-9-]{3,100}\.trycloudflare\.com$/;
const EDGE_REGISTERED_RE = /Registered tunnel connection\b/i;
const CLOUDFLARE_EDGE_ENDPOINTS = Object.freeze(['198.41.192.7:7844', '198.41.200.13:7844']);
const FORBIDDEN_ENGINE_PREFIXES = Object.freeze([
  '/host',
  '/model',
  '/module-import',
  '/spirit',
  '/extensions',
  '/sillytavern',
  '/memory/history/import',
]);
const LAN_DISALLOWED_EXTENSION_METHODS = Object.freeze(new Set([
  'chooseFile',
  'chooseDirectory',
  'stRoot',
  'stSources',
  'export',
  'install',
]));
const VIRTUAL_IFACE_RE = /vethernet|wsl|hyper-v|vmware|vmnet|virtualbox|vbox|docker|loopback|clash|mihomo|sing-box|wintun|tap-|tun|tailscale|zerotier|wireguard/i;
const CONTENT_TYPES = Object.freeze({
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
  '.jpeg': 'image/jpeg',
  '.webp': 'image/webp',
  '.ico': 'image/x-icon',
  '.woff': 'font/woff',
  '.woff2': 'font/woff2',
  '.txt': 'text/plain; charset=utf-8',
});
const GATEWAY_CSP = "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; connect-src 'self'; media-src 'self' blob:; font-src 'self' data:; object-src 'none'; frame-src 'self'; frame-ancestors 'none'; base-uri 'none'";

const LAN_ALLOWED_IPC_CHANNELS = Object.freeze(new Set([
  'host:engine:retry',
  'host:extensions:catalog',
  'host:extensions:invoke',
  'host:extensions:speech',
  'host:runtime:options',
  'host:runtime:begin',
  'host:runtime:intent-form',
  'host:runtime:intent-communicate',
  'host:runtime:intent-status',
  'host:play:view',
  'host:play:preview',
  'host:play:act',
  'host:play:request-status',
  'host:play:journey-view',
  'host:play:journey-preview',
  'host:play:journey-act',
  'host:play:journey-status',
  'host:world:view',
  'host:world:preview',
  'host:world:act',
  'host:world:request-status',
  'host:memory:view',
  'host:memory:repair',
  'host:memory:repair-status',
  'host:memory:index-save-status',
  'host:memory:index-save-recover',
  'host:memory:recover',
  'host:memory:reindex-unknown',
  'host:memory:pass-new',
  'host:memory:reindex-new',
  'host:memory-management:view',
  'host:memory-management:page',
  'host:memory-management:history-preview',
  'host:memory-management:history-import',
  'host:memory-management:history-group',
  'host:memory-management:history-inherit',
  'host:memory-management:history-source',
  'host:memory-management:history-process',
  'host:memory-management:history-status',
  'host:memory-management:history-recover',
  'host:memory-management:fact-revise',
  'host:memory-management:knowledge-declare',
  'host:memory-management:request-status',
  'host:sillytavern:catalog',
  'host:sillytavern:operate',
  'host:opening:get',
  'host:opening:act',
  'host:styles:list',
  'host:styles:get',
  'host:styles:save',
  'host:styles:activate',
  'host:styles:preview',
  'host:spreads:list',
  'host:spreads:read',
  'host:spreads:save',
  'host:spreads:status',
  'host:spreads:recover',
  'host:models:describe',
  'host:settings:get',
  'host:settings:set',
  'host:settings:save-status',
  'host:settings:sync',
  'host:game:list-read-only',
  'host:game:read-events',
  'host:sidebar:open-session',
  'host:sidebar:draw',
  'host:sidebar:note',
  'host:sidebar:copy',
  'host:sidebar:allowed-into',
  'host:sidebar:import',
  'host:sidebar:close-session',
  'host:sidebar:status',
  'host:sidebar:history',
  'host:sidebar:packet',
  'host:sidebar:read',
  'host:sidebar:read-status',
  'host:sidebar:cancel-reading',
  'host:sidebar:revalidate-reading',
  'host:sidebar:channel',
  'host:sidebar:bind-subject',
  'host:sidebar:wordcards',
  'host:sidebar:save-wordcards',
  'host:app:info',
]));

function safeEqual(left, right) {
  if (typeof left !== 'string' || typeof right !== 'string' || !left || !right) return false;
  const a = Buffer.from(left, 'utf8');
  const b = Buffer.from(right, 'utf8');
  if (a.length !== b.length) return false;
  return crypto.timingSafeEqual(a, b);
}

function encryptionReady(safeStorage) {
  if (process.platform === 'linux' && typeof safeStorage?.getSelectedStorageBackend === 'function') {
    if (safeStorage.getSelectedStorageBackend() === 'basic_text') return false;
  }
  return Boolean(
    safeStorage
    && typeof safeStorage.isEncryptionAvailable === 'function'
    && safeStorage.isEncryptionAvailable()
    && typeof safeStorage.encryptString === 'function'
    && typeof safeStorage.decryptString === 'function'
  );
}

function subnetTier(address) {
  if (address.startsWith('192.168.')) return 0;
  if (address.startsWith('10.')) return 1;
  if (/^172\.(1[6-9]|2\d|3[01])\./.test(address)) return 2;
  return 3;
}

function isPrivateLanIpv4(address) {
  if (!address || !/^\d{1,3}(?:\.\d{1,3}){3}$/.test(address)) return false;
  const parts = address.split('.').map(Number);
  if (parts.some(num => !Number.isInteger(num) || num < 0 || num > 255)) return false;
  if (parts[0] === 10) return true;
  if (parts[0] === 192 && parts[1] === 168) return true;
  if (parts[0] === 172 && parts[1] >= 16 && parts[1] <= 31) return true;
  if (parts[0] === 100 && parts[1] >= 64 && parts[1] <= 127) return true;
  return false;
}

function listLanAddresses(port, token, interfaces = os.networkInterfaces()) {
  const validUrlBase = Number.isInteger(port) && port > 0 && typeof token === 'string' && token.length > 0;
  const rows = [];
  for (const [name, entries] of Object.entries(interfaces || {})) {
    if (!Array.isArray(entries)) continue;
    for (const entry of entries) {
      if (!entry || (entry.family !== 'IPv4' && entry.family !== 4) || entry.internal) continue;
      const address = String(entry.address || '').trim();
      if (!isPrivateLanIpv4(address)) continue;
      const virtual = VIRTUAL_IFACE_RE.test(name);
      rows.push({
        name,
        address,
        virtual,
        tier: subnetTier(address),
        endsWithOne: address.endsWith('.1') ? 1 : 0,
        url: validUrlBase ? `http://${address}:${port}/?t=${token}` : null,
      });
    }
  }
  rows.sort((a, b) => (Number(a.virtual) - Number(b.virtual))
    || (a.tier - b.tier)
    || (a.endsWithOne - b.endsWithOne)
    || a.name.localeCompare(b.name)
    || a.address.localeCompare(b.address));
  const seen = new Set();
  const candidates = [];
  for (const row of rows) {
    if (seen.has(row.address)) continue;
    seen.add(row.address);
    candidates.push({ name: row.name, address: row.address, url: row.url, virtual: row.virtual });
  }
  return {
    primaryUrl: candidates[0]?.url || null,
    candidates,
  };
}

function extractHostname(hostHeader) {
  if (typeof hostHeader !== 'string') return null;
  const raw = hostHeader.trim();
  if (!raw || /[\s/@\\]/.test(raw)) return null;
  if (raw.startsWith('[')) {
    const close = raw.indexOf(']');
    if (close < 0) return null;
    const inside = raw.slice(1, close).toLowerCase();
    const rest = raw.slice(close + 1);
    if (rest && !/^:\d{1,5}$/.test(rest)) return null;
    return inside;
  }
  const colon = raw.indexOf(':');
  if (colon >= 0) {
    if (raw.indexOf(':', colon + 1) >= 0) return null;
    const portPart = raw.slice(colon + 1);
    if (!/^\d{1,5}$/.test(portPart)) return null;
    return raw.slice(0, colon).toLowerCase();
  }
  return raw.toLowerCase();
}

function isExecutableFile(candidate) {
  if (typeof candidate !== 'string') return false;
  const trimmed = candidate.trim();
  if (!trimmed) return false;
  try {
    return fs.statSync(trimmed).isFile();
  } catch {
    return false;
  }
}

function defaultResolveTunnelBinary(env = process.env) {
  const envOverride = typeof env?.DND_CLOUDFLARED_PATH === 'string' ? env.DND_CLOUDFLARED_PATH.trim() : '';
  if (envOverride) {
    return isExecutableFile(envOverride) ? envOverride : null;
  }
  if (process.platform === 'win32') {
    const winCandidates = [
      path.join(env?.['ProgramFiles(x86)'] || 'C:\\Program Files (x86)', 'cloudflared', 'cloudflared.exe'),
      path.join(env?.ProgramFiles || 'C:\\Program Files', 'cloudflared', 'cloudflared.exe'),
    ];
    if (typeof env?.LOCALAPPDATA === 'string' && env.LOCALAPPDATA.trim()) {
      winCandidates.push(path.join(env.LOCALAPPDATA.trim(), 'Microsoft', 'WinGet', 'Links', 'cloudflared.exe'));
    }
    for (const candidate of winCandidates) {
      if (isExecutableFile(candidate)) return candidate;
    }
  }
  const rawPath = String(env?.PATH ?? env?.Path ?? '');
  const binNames = process.platform === 'win32' ? ['cloudflared.exe', 'cloudflared'] : ['cloudflared'];
  for (const dir of rawPath.split(path.delimiter)) {
    const trimmedDir = dir.trim().replace(/^"+|"+$/g, '');
    if (!trimmedDir) continue;
    for (const name of binNames) {
      const full = path.join(trimmedDir, name);
      if (isExecutableFile(full)) return full;
    }
  }
  return null;
}

function detectTunBypassBindIp(getNetworkInterfaces) {
  let interfaces = {};
  try { interfaces = getNetworkInterfaces() || {}; } catch { interfaces = {}; }
  let hasVirtualOrTun = false;
  for (const [name, entries] of Object.entries(interfaces)) {
    if (VIRTUAL_IFACE_RE.test(name) && Array.isArray(entries) && entries.some(e => e && !e.internal)) {
      hasVirtualOrTun = true;
    }
    if (!Array.isArray(entries)) continue;
    for (const entry of entries) {
      if (!entry || entry.internal) continue;
      const addr = String(entry.address || '').trim();
      if (addr.startsWith('198.18.') || addr.startsWith('198.19.')) {
        hasVirtualOrTun = true;
      }
    }
  }
  if (!hasVirtualOrTun) return null;
  const { candidates } = listLanAddresses(0, '', interfaces);
  const physical = candidates.find(item => !item.virtual && item.address);
  return physical ? physical.address : null;
}

function allowedHostnames(getNetworkInterfaces, extraTunnelHost = null) {
  const allowed = new Set(['127.0.0.1', 'localhost', '::1']);
  let interfaces = {};
  try { interfaces = getNetworkInterfaces() || {}; } catch { interfaces = {}; }
  for (const entries of Object.values(interfaces)) {
    if (!Array.isArray(entries)) continue;
    for (const entry of entries) {
      if (!entry || (entry.family !== 'IPv4' && entry.family !== 4) || entry.internal) continue;
      const addr = String(entry.address || '').trim();
      if (addr && isPrivateLanIpv4(addr)) allowed.add(addr.toLowerCase());
    }
  }
  if (typeof extraTunnelHost === 'string' && TRYCLOUDFLARE_HOST_RE.test(extraTunnelHost)) {
    allowed.add(extraTunnelHost);
  }
  return allowed;
}

function parseCookies(cookieHeader) {
  const out = new Map();
  if (typeof cookieHeader !== 'string' || !cookieHeader) return out;
  for (const part of cookieHeader.split(';')) {
    const idx = part.indexOf('=');
    if (idx <= 0) continue;
    const key = part.slice(0, idx).trim();
    const val = part.slice(idx + 1).trim();
    if (key) out.set(key, val);
  }
  return out;
}

function parseForcedPort(env) {
  const raw = env?.DND_LAN_PORT;
  if (raw === undefined || raw === null || String(raw).trim() === '') return null;
  const text = String(raw).trim();
  if (!/^\d+$/.test(text)) return null;
  const value = Number(text);
  return Number.isInteger(value) && value >= 0 && value <= 65535 ? value : null;
}

function unauthorizedPageHtml() {
  return `<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>路标台 · 需要重新验证</title>
<style>
  body { margin: 0; min-height: 100dvh; display: grid; place-items: center; padding: 24px; box-sizing: border-box;
    background: #f5f0e6; color: #24312d; font: 15px/1.8 system-ui, -apple-system, "PingFang SC", "Microsoft YaHei", sans-serif; }
  main { max-width: 440px; padding: 26px 24px; border: 1px solid #c9bc9d; background: #fffdf7;
    box-shadow: 0 8px 24px rgba(36, 49, 45, 0.08); }
  h1 { margin: 0 0 12px; font-size: 20px; color: #214c41; }
  p { margin: 0 0 10px; }
  .note { color: #59645e; font-size: 13px; margin-bottom: 0; }
</style>
</head>
<body>
  <main>
    <h1>手札访问口令已失效或尚未验证</h1>
    <p>这台手机当前没有有效的访问口令，或电脑端刚刚重新生成了口令、关闭了手机访问。</p>
    <p class="note">请回到电脑端「路标台 → 设置 → 手机访问」，重新扫码或复制最新链接打开一次。</p>
  </main>
</body>
</html>`;
}

function rateLimitedPageHtml() {
  return `<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>路标台 · 请求过于频繁</title>
<style>
  body { margin: 0; min-height: 100dvh; display: grid; place-items: center; padding: 24px; box-sizing: border-box;
    background: #f5f0e6; color: #24312d; font: 15px/1.8 system-ui, -apple-system, "PingFang SC", "Microsoft YaHei", sans-serif; }
  main { max-width: 440px; padding: 26px 24px; border: 1px solid #c9bc9d; background: #fffdf7;
    box-shadow: 0 8px 24px rgba(36, 49, 45, 0.08); }
  h1 { margin: 0 0 12px; font-size: 20px; color: #7a2e28; }
  p { margin: 0 0 10px; }
  .note { color: #59645e; font-size: 13px; margin-bottom: 0; }
</style>
</head>
<body>
  <main>
    <h1>口令尝试过于频繁，请稍后再试</h1>
    <p>短时间内检测到多次无效的访问口令验证，已暂时限制当前地址的校验请求。</p>
    <p class="note">请等待约 1 分钟后重试，并在电脑端「路标台 → 设置 → 手机访问」确认最新二维码或链接。</p>
  </main>
</body>
</html>`;
}

function createLanAccess({
  dataDir,
  distDir,
  safeStorage,
  logger,
  manager,
  extensions,
  settingsStore = null,
  invokeLocalIpc,
  env = process.env,
  appOrigin = 'app://grimoire',
  getNetworkInterfaces = os.networkInterfaces,
  listenSocketPath = null,
  powerSaveBlocker = null,
  spawnProcess = childProcess.spawn,
  resolveTunnelBinary = null,
  tunnelStartTimeoutMs = 25_000,
  tunnelEdgeFallbackTimeoutMs = null,
  requireEdgeRegistration = true,
  tunnelTargetUrl = null,
  authRateLimitMax = 10,
  unauthRateLimitMax = 60,
  authRateLimitWindowMs = 60_000,
} = {}) {
  const settingsDir = path.join(dataDir, 'settings');
  const configFile = path.join(settingsDir, 'lan-access.json');
  const authFile = path.join(settingsDir, 'lan-auth.bin');

  let config = { version: 1, enabled: false, port: DEFAULT_PORT, keepAwake: false };
  let auth = null; // { token, cookieSecret, expectedCookie }
  let server = null;
  let listeningPort = null;
  let listeningTcpPort = null;
  let lastError = null;
  let stopping = false;
  let lastEngineKey = '';
  let bootId = null;
  let blockerId = null;
  let lifecycleChain = Promise.resolve();

  let tunnelStatus = 'stopped';
  let activeTunnelHost = null;
  let tunnelError = null;
  let tunnelProc = null;
  let tunnelAttemptId = 0;
  let pendingStartCancel = null;
  let inFlightTunnelStart = null;

  const sockets = new Set();
  const activeStreams = new Set();
  const authFailures = new Map();
  const unauthRequests = new Map();

  function enqueueLifecycle(fn) {
    const next = lifecycleChain.then(fn, fn);
    lifecycleChain = next.catch(() => {});
    return next;
  }

  function computeExpectedCookie(token, cookieSecret) {
    return crypto.createHmac('sha256', cookieSecret).update('lan-session:' + token).digest('hex');
  }

  function registerSecrets(pair) {
    if (!pair) return;
    logger?.addSecrets?.([pair.token, pair.cookieSecret, pair.expectedCookie]);
  }

  function readConfigFromDisk() {
    try {
      if (!fs.existsSync(configFile)) return { version: 1, enabled: false, port: DEFAULT_PORT, keepAwake: false };
      const parsed = JSON.parse(fs.readFileSync(configFile, 'utf8'));
      const enabled = parsed?.enabled === true;
      const port = Number.isInteger(parsed?.port) && parsed.port > 0 && parsed.port <= 65535 ? parsed.port : DEFAULT_PORT;
      const keepAwake = parsed?.keepAwake === true;
      return { version: 1, enabled, port, keepAwake };
    } catch {
      return { version: 1, enabled: false, port: DEFAULT_PORT, keepAwake: false };
    }
  }

  function writeConfigToDisk(next) {
    atomicWrite(configFile, JSON.stringify({
      version: 1,
      enabled: Boolean(next.enabled),
      port: next.port || DEFAULT_PORT,
      keepAwake: Boolean(next.keepAwake),
    }, null, 2));
  }

  function persistConfigIfNeeded(next) {
    if (next.enabled || next.keepAwake || fs.existsSync(configFile)) {
      writeConfigToDisk(next);
    }
  }

  function syncKeepAwake() {
    const isListening = Boolean(server && listeningPort && !stopping);
    const wantActive = isListening && Boolean(config.keepAwake);
    if (wantActive) {
      if (blockerId !== null && typeof powerSaveBlocker?.isStarted === 'function') {
        try {
          if (!powerSaveBlocker.isStarted(blockerId)) blockerId = null;
        } catch {
          blockerId = null;
        }
      }
      if (blockerId === null && typeof powerSaveBlocker?.start === 'function') {
        try {
          const startedId = powerSaveBlocker.start('prevent-app-suspension');
          if (startedId !== undefined && startedId !== null) {
            blockerId = startedId;
          }
        } catch {
          blockerId = null;
        }
      }
      return;
    }
    if (blockerId !== null) {
      const prevId = blockerId;
      blockerId = null;
      try { powerSaveBlocker?.stop?.(prevId); } catch {}
    }
  }

  function isTrustedLocalProxySocket(req) {
    const remote = String(req.socket?.remoteAddress || '').trim().toLowerCase();
    if (remote === '127.0.0.1' || remote === '::1' || remote === '::ffff:127.0.0.1') {
      return true;
    }
    if (Boolean(listenSocketPath) && !remote) {
      return true;
    }
    return false;
  }

  function getClientRateKey(req, hostname) {
    if (isTrustedLocalProxySocket(req) && tunnelStatus === 'running' && activeTunnelHost && hostname === activeTunnelHost) {
      const rawCfIp = req.headers?.['cf-connecting-ip'];
      const cfIp = (Array.isArray(rawCfIp) ? String(rawCfIp[0] || '') : String(rawCfIp || '')).trim();
      if (cfIp) return `cf:${cfIp.slice(0, 128)}`;
    }
    return `sock:${String(req.socket?.remoteAddress || 'local').slice(0, 128)}`;
  }

  function pruneBucket(bucket, key, now) {
    const list = bucket.get(key);
    if (!list) return [];
    const windowMs = Math.max(1, Number(authRateLimitWindowMs) || 60_000);
    const fresh = list.filter(ts => now - ts < windowMs);
    if (fresh.length === 0) {
      bucket.delete(key);
      return [];
    }
    if (fresh.length !== list.length) {
      bucket.set(key, fresh);
    }
    return fresh;
  }

  function isBucketRateLimited(bucket, key, now, limit) {
    const maxAttempts = Math.max(1, Number(limit) || 10);
    return pruneBucket(bucket, key, now).length >= maxAttempts;
  }

  function recordBucketHit(bucket, key, now, limit) {
    const maxAttempts = Math.max(1, Number(limit) || 10);
    const fresh = pruneBucket(bucket, key, now);
    fresh.push(now);
    if (fresh.length > maxAttempts * 2) fresh.splice(0, fresh.length - maxAttempts * 2);
    bucket.delete(key);
    bucket.set(key, fresh);
    if (bucket.size > MAX_RATE_LIMIT_KEYS) {
      for (const [k] of bucket) {
        pruneBucket(bucket, k, now);
        if (bucket.size <= MAX_RATE_LIMIT_KEYS) break;
      }
      while (bucket.size > MAX_RATE_LIMIT_KEYS) {
        const oldestKey = bucket.keys().next().value;
        if (oldestKey === undefined) break;
        bucket.delete(oldestKey);
      }
    }
  }

  function loadAuthFromDisk() {
    if (!fs.existsSync(authFile)) return null;
    if (!encryptionReady(safeStorage)) {
      throw Object.assign(new Error('系统加密暂不可用'), { code: 'SAFE_STORAGE_UNAVAILABLE' });
    }
    const raw = JSON.parse(fs.readFileSync(authFile, 'utf8'));
    if (!raw || typeof raw.cipher !== 'string' || !raw.cipher) {
      throw Object.assign(new Error('口令密文格式无效'), { code: 'LAN_AUTH_INVALID' });
    }
    const plain = safeStorage.decryptString(Buffer.from(raw.cipher, 'base64'));
    const decoded = JSON.parse(plain);
    if (typeof decoded?.token !== 'string' || !/^[a-f0-9]{32}$/.test(decoded.token)
      || typeof decoded?.cookieSecret !== 'string' || !/^[a-f0-9]{64}$/.test(decoded.cookieSecret)) {
      throw Object.assign(new Error('口令内容无效'), { code: 'LAN_AUTH_INVALID' });
    }
    const pair = {
      token: decoded.token,
      cookieSecret: decoded.cookieSecret,
      expectedCookie: computeExpectedCookie(decoded.token, decoded.cookieSecret),
    };
    registerSecrets(pair);
    return pair;
  }

  function createAndSaveAuth() {
    if (!encryptionReady(safeStorage)) {
      throw Object.assign(new Error('本机系统加密暂不可用，无法安全保存手机访问口令。'), {
        code: 'SAFE_STORAGE_UNAVAILABLE',
        publicDetail: '本机系统加密暂不可用，无法安全保存手机访问口令。',
      });
    }
    const token = crypto.randomBytes(16).toString('hex');
    const cookieSecret = crypto.randomBytes(32).toString('hex');
    const expectedCookie = computeExpectedCookie(token, cookieSecret);
    const pair = { token, cookieSecret, expectedCookie };
    registerSecrets(pair);
    const cipher = safeStorage.encryptString(JSON.stringify({ token, cookieSecret })).toString('base64');
    atomicWrite(authFile, JSON.stringify({ version: 1, cipher }));
    return pair;
  }

  function closeActiveConnections() {
    for (const abortStream of [...activeStreams]) {
      try { abortStream(); } catch {}
    }
    activeStreams.clear();
    for (const socket of [...sockets]) {
      try { socket.destroy(); } catch {}
    }
    sockets.clear();
  }

  function sendJson(res, status, payload, extraHeaders = {}) {
    if (res.destroyed || res.writableEnded) return;
    const body = Buffer.from(JSON.stringify(payload), 'utf8');
    res.writeHead(status, {
      'Content-Type': 'application/json; charset=utf-8',
      'Content-Length': String(body.length),
      'Cache-Control': 'no-store',
      'X-Content-Type-Options': 'nosniff',
      'Referrer-Policy': 'no-referrer',
      'X-Robots-Tag': ROBOTS_NOINDEX,
      ...extraHeaders,
    });
    res.end(body);
  }

  function sendHtml(res, status, html, extraHeaders = {}) {
    if (res.destroyed || res.writableEnded) return;
    const body = Buffer.from(html, 'utf8');
    res.writeHead(status, {
      'Content-Type': 'text/html; charset=utf-8',
      'Content-Length': String(body.length),
      'Cache-Control': 'no-store',
      'X-Content-Type-Options': 'nosniff',
      'Referrer-Policy': 'no-referrer',
      'X-Robots-Tag': ROBOTS_NOINDEX,
      ...extraHeaders,
    });
    res.end(body);
  }

  function sendUnauthorized(req, res, pathname, clearCookie = false) {
    const extra = clearCookie
      ? { 'Set-Cookie': `${COOKIE_NAME}=; HttpOnly; Path=/; SameSite=Lax; Max-Age=0` }
      : {};
    if (pathname.startsWith('/lan/') || pathname.startsWith('/engine/')) {
      sendJson(res, 401, {
        ok: false,
        error: {
          code: 'LAN_UNAUTHORIZED',
          detail: '口令已失效或尚未验证，请从电脑端「设置 → 手机访问」重新复制链接打开。',
        },
      }, extra);
      return;
    }
    sendHtml(res, 401, unauthorizedPageHtml(), extra);
  }

  function sendRateLimited(res, isApiRoute) {
    const retryAfter = String(Math.max(1, Math.ceil((Number(authRateLimitWindowMs) || 60_000) / 1000)));
    const extra = { 'Retry-After': retryAfter };
    if (isApiRoute) {
      sendJson(res, 429, {
        ok: false,
        error: {
          code: 'LAN_RATE_LIMITED',
          detail: '口令尝试过于频繁，请稍后再试。',
        },
      }, extra);
      return;
    }
    sendHtml(res, 429, rateLimitedPageHtml(), extra);
  }

  function readRequestBody(req, maxBytes = MAX_IPC_BODY_BYTES) {
    return new Promise((resolve, reject) => {
      const chunks = [];
      let total = 0;
      let settled = false;
      req.on('data', chunk => {
        if (settled) return;
        total += chunk.length;
        if (total > maxBytes) {
          settled = true;
          reject(Object.assign(new Error('请求体过大'), { code: 'PAYLOAD_TOO_LARGE', status: 413 }));
          req.destroy();
          return;
        }
        chunks.push(chunk);
      });
      req.on('end', () => {
        if (settled) return;
        settled = true;
        resolve(Buffer.concat(chunks));
      });
      req.on('error', err => {
        if (settled) return;
        settled = true;
        reject(err);
      });
      req.on('aborted', () => {
        if (settled) return;
        settled = true;
        reject(Object.assign(new Error('请求已取消'), { code: 'ABORTED', status: 499 }));
      });
    });
  }

  function sanitizeHealth(health) {
    if (!health || typeof health !== 'object') return null;
    const out = {};
    for (const key of ['ok', 'ready', 'reason', 'engine_version', 'api_contract', 'event_contract', 'narrator_contract']) {
      if (health[key] !== undefined) out[key] = health[key];
    }
    if (health.current_game && typeof health.current_game === 'object') {
      out.current_game = {
        ...(health.current_game.game_id !== undefined ? { game_id: health.current_game.game_id } : {}),
        ...(health.current_game.branch_id !== undefined ? { branch_id: health.current_game.branch_id } : {}),
      };
    }
    if (health.narrator && typeof health.narrator === 'object') {
      out.narrator = {
        ...(health.narrator.adapter !== undefined ? { adapter: health.narrator.adapter } : {}),
        ...(health.narrator.model !== undefined ? { model: health.narrator.model } : {}),
      };
    }
    return out;
  }

  function stripBaseUrl(value) {
    if (Array.isArray(value)) return value.map(stripBaseUrl);
    if (!value || typeof value !== 'object') return value;
    const out = {};
    for (const [k, v] of Object.entries(value)) {
      if (k === 'base_url') continue;
      out[k] = stripBaseUrl(v);
    }
    return out;
  }

  function sanitizedEndpoint() {
    const ep = manager?.endpoint ? manager.endpoint() : (manager?.status || { status: 'starting' });
    const hasUpstream = Boolean(manager?.socketPath) || (Number.isInteger(manager?.port) && manager.port > 0);
    const ready = ep?.status === 'ready'
      && hasUpstream
      && typeof manager?.token === 'string' && manager.token.length > 0;
    const engineKey = ready ? `${manager.socketPath || manager.port}:${manager.token}` : '';
    if (engineKey !== lastEngineKey) {
      lastEngineKey = engineKey;
      bootId = engineKey ? crypto.randomBytes(16).toString('hex') : null;
    }
    const out = {
      status: ep?.status || 'starting',
      port: ready ? 'lan' : null,
      token: ready ? bootId : null,
      baseUrl: '/engine',
      lanClient: true,
      health: sanitizeHealth(ep?.health),
      detail: ep?.detail ?? null,
    };
    if (ep?.version_warning !== undefined) out.version_warning = ep.version_warning;
    if (ep?.mismatch !== undefined) out.mismatch = ep.mismatch;
    if (ep?.restart_attempt !== undefined) out.restart_attempt = ep.restart_attempt;
    return out;
  }

  function sanitizeIpcResult(channel, result) {
    if (channel === 'host:engine:retry') {
      if (result && typeof result === 'object' && result.ok === false) {
        return {
          ok: false,
          error: result.error || 'operation_failed',
          ...(result.detail ? { detail: result.detail } : {}),
        };
      }
      return sanitizedEndpoint();
    }
    if (!result || typeof result !== 'object') return result;
    if (channel === 'host:app:info') {
      return stripBaseUrl({
        appVersion: result.appVersion ?? null,
        engineVersion: result.engineVersion ?? null,
        narrator: result.narrator ?? null,
        testing: Boolean(result.testing),
        lanClient: true,
      });
    }
    if (channel === 'host:models:describe'
      || channel === 'host:settings:get'
      || channel === 'host:settings:set'
      || channel === 'host:settings:save-status'
      || channel === 'host:settings:sync') {
      return stripBaseUrl(result);
    }
    if (channel === 'host:extensions:catalog' && Array.isArray(result.extensions)) {
      const prefix = appOrigin.endsWith('/') ? appOrigin : appOrigin + '/';
      const rewrite = value => (typeof value === 'string' && value.startsWith(prefix) ? '/' + value.slice(prefix.length) : value);
      return {
        ...result,
        extensions: result.extensions.map(ext => {
          if (!ext?.current?.views) return ext;
          return {
            ...ext,
            current: {
              ...ext.current,
              views: ext.current.views.map(view => ({
                ...view,
                entry: rewrite(view.entry),
                css: Array.isArray(view.css) ? view.css.map(rewrite) : view.css,
              })),
            },
          };
        }),
      };
    }
    return result;
  }

  function isDisallowedLanIpcCall(channel, args) {
    if (channel === 'host:settings:set') {
      const patch = args[0];
      if (!patch || typeof patch !== 'object' || Array.isArray(patch)) return true;
      const current = settingsStore?.get?.();
      if (!current) {
        if (Object.hasOwn(patch, 'providers') || Object.hasOwn(patch, 'roles') || Object.hasOwn(patch, 'translation')) return true;
        if (Object.hasOwn(patch, 'speech') && (typeof patch.speech !== 'object' || patch.speech === null || Array.isArray(patch.speech) || Object.hasOwn(patch.speech, 'key_ref') || Object.hasOwn(patch.speech, 'base_url'))) {
          return true;
        }
        return false;
      }
      if (Object.hasOwn(patch, 'providers')
        && !isDeepStrictEqual(patch.providers, current.providers)
        && !isDeepStrictEqual(patch.providers, stripBaseUrl(current.providers))) {
        return true;
      }
      if (Object.hasOwn(patch, 'roles') && !isDeepStrictEqual(patch.roles, current.roles)) return true;
      if (Object.hasOwn(patch, 'translation') && !isDeepStrictEqual(patch.translation, current.translation)) return true;
      if (Object.hasOwn(patch, 'speech')) {
        if (typeof patch.speech !== 'object' || patch.speech === null || Array.isArray(patch.speech)) return true;
        if (Object.hasOwn(patch.speech, 'key_ref') && !isDeepStrictEqual(patch.speech.key_ref, current.speech?.key_ref)) return true;
        if (Object.hasOwn(patch.speech, 'base_url') && !isDeepStrictEqual(patch.speech.base_url, current.speech?.base_url)) return true;
      }
      return false;
    }
    if (channel === 'host:extensions:invoke') {
      const call = args[0];
      const method = call?.method;
      const payload = call?.payload;
      if (typeof method !== 'string' || !method || LAN_DISALLOWED_EXTENSION_METHODS.has(method)) return true;
      if (payload && typeof payload === 'object' && !Array.isArray(payload)
        && ['st_id', 'filePath', 'directory', 'root', 'path'].some(key => Object.hasOwn(payload, key))) {
        return true;
      }
    }
    return false;
  }

  function prepareLanIpcArgs(channel, args) {
    if (channel !== 'host:settings:set') return args;
    const current = settingsStore?.get?.();
    if (!current || !args[0] || typeof args[0] !== 'object' || Array.isArray(args[0])) return args;
    const nextArgs = [...args];
    const patch = { ...args[0] };
    if (Object.hasOwn(patch, 'providers') && isDeepStrictEqual(patch.providers, stripBaseUrl(current.providers))) {
      patch.providers = current.providers;
    }
    if (Object.hasOwn(patch, 'speech') && patch.speech && typeof patch.speech === 'object'
      && !Object.hasOwn(patch.speech, 'base_url') && current.speech && Object.hasOwn(current.speech, 'base_url')) {
      patch.speech = { ...patch.speech, base_url: current.speech.base_url };
    }
    nextArgs[0] = patch;
    if (nextArgs[1] && typeof nextArgs[1] === 'object' && !Array.isArray(nextArgs[1])
      && nextArgs[1].expected_settings && isDeepStrictEqual(nextArgs[1].expected_settings, stripBaseUrl(current))) {
      nextArgs[1] = { ...nextArgs[1], expected_settings: current };
    }
    return nextArgs;
  }

  async function handleLanIpc(req, res) {
    if (req.method !== 'POST') {
      sendJson(res, 405, { ok: false, error: { code: 'METHOD_NOT_ALLOWED', detail: '请使用 POST 请求。' } });
      return;
    }
    let parsed;
    try {
      const raw = await readRequestBody(req);
      parsed = raw.length ? JSON.parse(raw.toString('utf8')) : {};
    } catch (error) {
      const status = error?.status || 400;
      sendJson(res, status, { ok: false, error: { code: error?.code || 'VALIDATION', detail: '请求内容需要检查。' } });
      return;
    }
    const channel = parsed?.channel;
    const args = Array.isArray(parsed?.args) ? parsed.args.slice(0, 4) : [];
    if (typeof channel !== 'string' || !LAN_ALLOWED_IPC_CHANNELS.has(channel) || isDisallowedLanIpcCall(channel, args)) {
      sendJson(res, 200, { ok: false, error: 'LAN_DESKTOP_ONLY', detail: '这项操作需要在电脑端窗口完成。' });
      return;
    }
    if (typeof invokeLocalIpc !== 'function') {
      sendJson(res, 503, { ok: false, error: { code: 'IPC_UNAVAILABLE', detail: '当前通道暂未连接。' } });
      return;
    }
    try {
      const preparedArgs = prepareLanIpcArgs(channel, args);
      const result = await invokeLocalIpc(channel, preparedArgs);
      sendJson(res, 200, sanitizeIpcResult(channel, result));
    } catch (error) {
      sendJson(res, 200, {
        ok: false,
        error: error?.code || 'operation_failed',
        ...(error?.publicDetail ? { detail: error.publicDetail } : {}),
      });
    }
  }

  async function handleEngineProxy(req, res, reqUrl) {
    if (req.method !== 'GET' && req.method !== 'POST') {
      sendJson(res, 405, { ok: false, error: { code: 'METHOD_NOT_ALLOWED', detail: '仅支持 GET 与 POST 请求。' } });
      return;
    }
    const rawSubpath = reqUrl.pathname.slice('/engine'.length);
    if (!rawSubpath || rawSubpath === '/' || !rawSubpath.startsWith('/')
      || /\.\.|\/\/|\\|\0|%2e|%2f|%5c|%00/i.test(rawSubpath)) {
      sendJson(res, 403, { ok: false, error: { code: 'LAN_ROUTE_FORBIDDEN', detail: '不允许访问该路径。' } });
      return;
    }
    let decodedSubpath;
    try {
      decodedSubpath = decodeURIComponent(rawSubpath);
    } catch {
      sendJson(res, 400, { ok: false, error: { code: 'VALIDATION', detail: '请求路径编码无效。' } });
      return;
    }
    if (!decodedSubpath || decodedSubpath === '/' || !decodedSubpath.startsWith('/')
      || decodedSubpath.includes('..') || decodedSubpath.includes('//')
      || decodedSubpath.includes('\\') || decodedSubpath.includes('\0')) {
      sendJson(res, 403, { ok: false, error: { code: 'LAN_ROUTE_FORBIDDEN', detail: '不允许访问该路径。' } });
      return;
    }
    const normalized = path.posix.normalize(decodedSubpath);
    const normalizedTrimmed = normalized.length > 1 && normalized.endsWith('/')
      ? normalized.replace(/\/+$/, '')
      : normalized;
    if (FORBIDDEN_ENGINE_PREFIXES.some(prefix => normalizedTrimmed === prefix
      || normalized === prefix || normalized.startsWith(prefix + '/')
      || decodedSubpath === prefix || decodedSubpath.startsWith(prefix + '/'))) {
      sendJson(res, 403, { ok: false, error: { code: 'LAN_ROUTE_FORBIDDEN', detail: '该接口仅限电脑端内部使用。' } });
      return;
    }
    const isHealthEndpoint = normalizedTrimmed === '/health';
    const usePipe = typeof manager?.socketPath === 'string' && manager.socketPath.length > 0;
    const hasUpstream = usePipe || (Number.isInteger(manager?.port) && manager.port > 0);
    const ready = manager?.status?.status === 'ready'
      && hasUpstream
      && typeof manager?.token === 'string' && manager.token.length > 0;
    if (!ready) {
      sendJson(res, 503, { ok: false, error: { code: 'ENGINE_NOT_READY', detail: '引擎正在连接，请稍候。' } });
      return;
    }

    let postBody = null;
    if (req.method === 'POST') {
      try {
        postBody = await readRequestBody(req, MAX_ENGINE_POST_BYTES);
      } catch (error) {
        const status = error?.status || 400;
        if (status !== 499) {
          sendJson(res, status, {
            ok: false,
            error: {
              code: error?.code || 'VALIDATION',
              detail: status === 413 ? '请求内容过大。' : '请求读取失败。',
            },
          });
        }
        return;
      }
    }

    const forwardHeaders = {
      host: usePipe ? '127.0.0.1' : `127.0.0.1:${manager.port}`,
      'x-host-token': manager.token,
      connection: 'close',
    };
    for (const key of ['content-type', 'accept', 'user-agent']) {
      if (req.headers[key] !== undefined) forwardHeaders[key] = req.headers[key];
    }
    if (postBody !== null) forwardHeaders['content-length'] = String(postBody.length);

    let cleaned = false;
    const forwardPath = (isHealthEndpoint ? '/health' : rawSubpath) + (reqUrl.search || '');
    const targetOptions = usePipe
      ? { socketPath: manager.socketPath, path: forwardPath, method: req.method, headers: forwardHeaders, agent: false }
      : { hostname: '127.0.0.1', port: manager.port, path: forwardPath, method: req.method, headers: forwardHeaders, agent: false };
    const upstreamReq = http.request(targetOptions);
    upstreamReq.setTimeout(0);

    const abortUpstream = () => {
      if (cleaned) return;
      cleaned = true;
      activeStreams.delete(abortUpstream);
      try { upstreamReq.destroy(); } catch {}
      try { if (!res.destroyed && !res.writableEnded) res.destroy(); } catch {}
    };
    activeStreams.add(abortUpstream);

    const onClientAbort = () => {
      if (!res.writableEnded) abortUpstream();
    };
    req.on('aborted', onClientAbort);
    res.on('close', onClientAbort);

    upstreamReq.on('response', upstreamRes => {
      if (cleaned || res.destroyed) return;
      if (isHealthEndpoint && req.method === 'GET') {
        const chunks = [];
        let total = 0;
        upstreamRes.on('data', chunk => {
          if (cleaned || res.destroyed) return;
          total += chunk.length;
          if (total > 262144) {
            abortUpstream();
            return;
          }
          chunks.push(chunk);
        });
        upstreamRes.on('end', () => {
          activeStreams.delete(abortUpstream);
          cleaned = true;
          if (res.destroyed || res.writableEnded) return;
          let payload = {};
          try {
            const parsed = JSON.parse(Buffer.concat(chunks).toString('utf8'));
            payload = (upstreamRes.statusCode || 502) < 400
              ? (sanitizeHealth(parsed) || {})
              : { ok: false, error: { code: parsed?.error?.code || 'ENGINE_ERROR', detail: parsed?.error?.detail || '请求未能完成。' } };
          } catch {
            payload = { ok: false, error: { code: 'ENGINE_PROXY_ERROR', detail: '健康状态格式无效。' } };
          }
          sendJson(res, upstreamRes.statusCode || 200, payload);
        });
        upstreamRes.on('error', () => {
          abortUpstream();
        });
        return;
      }

      const outHeaders = {};
      for (const [k, v] of Object.entries(upstreamRes.headers || {})) {
        const lower = k.toLowerCase();
        if (lower === 'set-cookie' || lower === 'location' || lower.startsWith('access-control-')) continue;
        if (v !== undefined) outHeaders[k] = v;
      }
      outHeaders['cache-control'] = outHeaders['cache-control'] || 'no-store';
      outHeaders['x-content-type-options'] = 'nosniff';
      try { res.socket?.setNoDelay?.(true); } catch {}
      res.writeHead(upstreamRes.statusCode || 502, outHeaders);
      try { res.flushHeaders?.(); } catch {}

      res.on('drain', () => {
        if (!cleaned && !upstreamRes.destroyed) upstreamRes.resume();
      });
      upstreamRes.on('data', chunk => {
        if (cleaned || res.destroyed) return;
        if (!res.write(chunk) && !upstreamRes.destroyed) upstreamRes.pause();
      });
      upstreamRes.on('end', () => {
        activeStreams.delete(abortUpstream);
        cleaned = true;
        if (!res.destroyed && !res.writableEnded) res.end();
      });
      upstreamRes.on('error', () => {
        abortUpstream();
      });
    });

    upstreamReq.on('error', () => {
      activeStreams.delete(abortUpstream);
      cleaned = true;
      if (!res.headersSent && !res.destroyed) {
        sendJson(res, 502, { ok: false, error: { code: 'ENGINE_PROXY_ERROR', detail: '暂时未能连上电脑端引擎。' } });
      } else if (!res.destroyed && !res.writableEnded) {
        res.destroy();
      }
    });

    if (postBody !== null) {
      upstreamReq.end(postBody);
    } else {
      upstreamReq.end();
    }
  }

  async function handleStatic(req, res, reqUrl) {
    if (req.method !== 'GET' && req.method !== 'HEAD') {
      res.writeHead(405, { 'Content-Type': 'text/plain; charset=utf-8', 'X-Robots-Tag': ROBOTS_NOINDEX });
      res.end('Method not allowed');
      return;
    }
    let decodedPathname;
    try {
      decodedPathname = decodeURIComponent(reqUrl.pathname);
    } catch {
      res.writeHead(400, { 'Content-Type': 'text/plain; charset=utf-8', 'X-Robots-Tag': ROBOTS_NOINDEX });
      res.end('Bad request');
      return;
    }
    const relative = decodedPathname.replace(/^\/+/, '') || 'index.html';
    if (relative.includes('\0') || relative.includes('\\') || relative.split('/').some(seg => seg === '..' || seg === '.')) {
      res.writeHead(404, { 'Content-Type': 'text/plain; charset=utf-8', 'X-Robots-Tag': ROBOTS_NOINDEX });
      res.end('Not found');
      return;
    }
    if (relative === ST_SANDBOX_FILENAME) {
      const body = Buffer.from(ST_SANDBOX_HTML, 'utf8');
      res.writeHead(200, {
        'Content-Type': 'text/html; charset=utf-8',
        'Content-Length': String(body.length),
        'Content-Security-Policy': ST_SANDBOX_CSP,
        'X-Content-Type-Options': 'nosniff',
        'X-Frame-Options': 'SAMEORIGIN',
        'Referrer-Policy': 'no-referrer',
        'X-Robots-Tag': ROBOTS_NOINDEX,
        'Cache-Control': 'no-store',
      });
      res.end(req.method === 'HEAD' ? undefined : body);
      return;
    }
    const isExt = relative.startsWith('extensions/');
    let filename = null;
    if (isExt) {
      const parts = relative.split('/');
      filename = extensions?.resource?.(parts[1], parts.slice(2).join('/')) || null;
    } else if (distDir) {
      const resolvedDist = path.resolve(distDir);
      const resolvedFile = path.resolve(resolvedDist, relative);
      if (resolvedFile === path.join(resolvedDist, 'index.html') || resolvedFile.startsWith(resolvedDist + path.sep)) {
        try {
          const realDist = fs.realpathSync(resolvedDist);
          const realFile = fs.realpathSync(resolvedFile);
          if ((realFile === path.join(realDist, 'index.html') || realFile.startsWith(realDist + path.sep))
            && fs.statSync(realFile).isFile()) {
            filename = realFile;
          }
        } catch {
          filename = null;
        }
      }
    }
    if (!filename) {
      res.writeHead(404, { 'Content-Type': 'text/plain; charset=utf-8', 'X-Robots-Tag': ROBOTS_NOINDEX });
      res.end('Not found');
      return;
    }
    try {
      const data = await fs.promises.readFile(filename);
      const ext = path.extname(filename).toLowerCase();
      res.writeHead(200, {
        'Content-Type': CONTENT_TYPES[ext] || 'application/octet-stream',
        'Content-Length': String(data.length),
        'Content-Security-Policy': GATEWAY_CSP,
        'X-Content-Type-Options': 'nosniff',
        'X-Frame-Options': 'DENY',
        'Referrer-Policy': 'no-referrer',
        'X-Robots-Tag': ROBOTS_NOINDEX,
        'Cache-Control': relative === 'index.html' || isExt ? 'no-store' : 'no-cache',
      });
      res.end(req.method === 'HEAD' ? undefined : data);
    } catch {
      if (!res.headersSent) {
        res.writeHead(404, { 'Content-Type': 'text/plain; charset=utf-8', 'X-Robots-Tag': ROBOTS_NOINDEX });
        res.end('Not found');
      }
    }
  }

  async function onRequest(req, res) {
    if (stopping || !config.enabled || !server || !listeningPort) {
      res.writeHead(503, {
        'Content-Type': 'text/plain; charset=utf-8',
        'Cache-Control': 'no-store',
        'Connection': 'close',
        'X-Robots-Tag': ROBOTS_NOINDEX,
      });
      res.end('Service unavailable');
      return;
    }

    const hostname = extractHostname(req.headers?.host);
    const activeExtraHost = tunnelStatus === 'running' && activeTunnelHost ? activeTunnelHost : null;
    const allowed = allowedHostnames(getNetworkInterfaces, activeExtraHost);
    if (!hostname || !allowed.has(hostname)) {
      res.writeHead(403, {
        'Content-Type': 'text/plain; charset=utf-8',
        'Cache-Control': 'no-store',
        'X-Robots-Tag': ROBOTS_NOINDEX,
      });
      res.end('Forbidden');
      return;
    }

    let reqUrl;
    let rawPath;
    try {
      const rawUrl = String(req.url || '/');
      if (!rawUrl.startsWith('/') || rawUrl.startsWith('//')) throw new Error('bad url');
      rawPath = rawUrl.split('?')[0];
      reqUrl = new URL(rawUrl, 'http://127.0.0.1');
    } catch {
      res.writeHead(400, {
        'Content-Type': 'text/plain; charset=utf-8',
        'X-Robots-Tag': ROBOTS_NOINDEX,
      });
      res.end('Bad request');
      return;
    }

    const pathname = reqUrl.pathname;
    if (!auth) {
      sendUnauthorized(req, res, pathname, false);
      return;
    }

    const isEngineRaw = rawPath === '/engine' || rawPath.startsWith('/engine/');
    const isApiRoute = pathname === '/lan/status' || pathname === '/lan/ipc' || pathname === '/engine' || pathname.startsWith('/engine/') || isEngineRaw;

    const cookies = parseCookies(req.headers?.cookie);
    const suppliedCookie = cookies.get(COOKIE_NAME) || '';
    const hasValidCookie = Boolean(suppliedCookie && safeEqual(suppliedCookie, auth.expectedCookie));

    if (hasValidCookie) {
      if (req.method === 'GET' && !isApiRoute && reqUrl.searchParams.has('t')) {
        const nextParams = new URLSearchParams(reqUrl.searchParams);
        nextParams.delete('t');
        const qs = nextParams.toString();
        const targetPath = pathname.startsWith('/') && !pathname.startsWith('//') ? pathname : '/';
        const location = targetPath + (qs ? '?' + qs : '');
        res.writeHead(302, {
          Location: location,
          'Cache-Control': 'no-store',
          'Referrer-Policy': 'no-referrer',
          'X-Content-Type-Options': 'nosniff',
          'X-Robots-Tag': ROBOTS_NOINDEX,
        });
        res.end();
        return;
      }
    } else {
      const now = Date.now();
      const clientRateKey = getClientRateKey(req, hostname);
      if (isBucketRateLimited(authFailures, clientRateKey, now, authRateLimitMax)
        || isBucketRateLimited(unauthRequests, clientRateKey, now, unauthRateLimitMax)) {
        sendRateLimited(res, isApiRoute);
        return;
      }
      recordBucketHit(unauthRequests, clientRateKey, now, unauthRateLimitMax);

      const trustedProxy = isTrustedLocalProxySocket(req);
      const forwardedProto = trustedProxy
        ? String(req.headers?.['x-forwarded-proto'] || '').split(',')[0].trim().toLowerCase()
        : '';
      const isHttps = Boolean(
        (trustedProxy && tunnelStatus === 'running' && activeTunnelHost && hostname === activeTunnelHost)
        || forwardedProto === 'https',
      );

      if (req.method === 'GET' && !isApiRoute && reqUrl.searchParams.has('t')) {
        const provided = reqUrl.searchParams.get('t') || '';
        if (!safeEqual(provided, auth.token)) {
          recordBucketHit(authFailures, clientRateKey, now, authRateLimitMax);
          sendUnauthorized(req, res, pathname, false);
          return;
        }
        authFailures.delete(clientRateKey);
        unauthRequests.delete(clientRateKey);
        const nextParams = new URLSearchParams(reqUrl.searchParams);
        nextParams.delete('t');
        const qs = nextParams.toString();
        const targetPath = pathname.startsWith('/') && !pathname.startsWith('//') ? pathname : '/';
        const location = targetPath + (qs ? '?' + qs : '');
        const setCookie = `${COOKIE_NAME}=${auth.expectedCookie}; HttpOnly; Path=/; SameSite=Lax; Max-Age=${COOKIE_MAX_AGE_SECONDS}${isHttps ? '; Secure' : ''}`;
        res.writeHead(302, {
          Location: location,
          'Set-Cookie': setCookie,
          'Cache-Control': 'no-store',
          'Referrer-Policy': 'no-referrer',
          'X-Content-Type-Options': 'nosniff',
          'X-Robots-Tag': ROBOTS_NOINDEX,
        });
        res.end();
        return;
      }

      if (suppliedCookie.length > 0) {
        recordBucketHit(authFailures, clientRateKey, now, authRateLimitMax);
      }
      sendUnauthorized(req, res, pathname, false);
      return;
    }

    if (isApiRoute && req.headers?.['x-grimoire-lan'] !== '1') {
      sendJson(res, 403, { ok: false, error: { code: 'LAN_CSRF_DENIED', detail: '请从手札页面内发起请求。' } });
      return;
    }

    if (pathname === '/lan/status') {
      if (req.method !== 'GET') {
        sendJson(res, 405, { ok: false, error: { code: 'METHOD_NOT_ALLOWED', detail: '请使用 GET 请求。' } });
        return;
      }
      sendJson(res, 200, { ok: true, endpoint: sanitizedEndpoint() });
      return;
    }

    if (pathname === '/lan/ipc') {
      await handleLanIpc(req, res);
      return;
    }

    if (pathname === '/engine' || pathname.startsWith('/engine/') || isEngineRaw) {
      if (isEngineRaw && /\.\.|\/\/|\\|\0|%2e|%2f|%5c|%00/i.test(rawPath)) {
        sendJson(res, 403, { ok: false, error: { code: 'LAN_ROUTE_FORBIDDEN', detail: '不允许访问该路径。' } });
        return;
      }
      await handleEngineProxy(req, res, reqUrl);
      return;
    }

    await handleStatic(req, res, reqUrl);
  }

  function bindOneTarget(target) {
    return new Promise((resolve, reject) => {
      const candidate = http.createServer((req, res) => {
        Promise.resolve(onRequest(req, res)).catch(() => {
          if (!res.headersSent && !res.destroyed) {
            res.writeHead(500, { 'Content-Type': 'text/plain; charset=utf-8', 'X-Robots-Tag': ROBOTS_NOINDEX });
            res.end('Internal error');
          }
        });
      });
      candidate.headersTimeout = 20_000;
      candidate.keepAliveTimeout = 65_000;
      candidate.requestTimeout = 0;
      candidate.on('connection', socket => {
        sockets.add(socket);
        socket.on('close', () => sockets.delete(socket));
      });
      const onError = err => {
        candidate.removeAllListeners();
        try { candidate.close(); } catch {}
        reject(err);
      };
      candidate.once('error', onError);
      const onListening = () => {
        candidate.removeListener('error', onError);
        const addr = candidate.address();
        const port = typeof addr === 'object' && addr ? addr.port : (typeof target === 'number' ? target : (config.port || DEFAULT_PORT));
        resolve({ server: candidate, port });
      };
      if (typeof target === 'string') candidate.listen(target, onListening);
      else candidate.listen(target, '0.0.0.0', onListening);
    });
  }

  async function abortBoundServer(candidate) {
    if (!candidate) return;
    await new Promise(resolve => {
      let done = false;
      const finish = () => { if (!done) { done = true; resolve(); } };
      const timer = setTimeout(finish, 500);
      try { candidate.close(() => { clearTimeout(timer); finish(); }); } catch { clearTimeout(timer); finish(); }
    });
  }

  async function startServer() {
    if (server && listeningPort) {
      syncKeepAwake();
      return listeningPort;
    }
    if (!config.enabled || stopping) {
      throw Object.assign(new Error('手机访问已关闭'), { code: 'LAN_CANCELLED', publicDetail: '手机访问已关闭。' });
    }
    if (typeof listenSocketPath === 'string' && listenSocketPath) {
      const bound = await bindOneTarget(listenSocketPath);
      if (!config.enabled || stopping) {
        await abortBoundServer(bound.server);
        throw Object.assign(new Error('手机访问已关闭'), { code: 'LAN_CANCELLED', publicDetail: '手机访问已关闭。' });
      }
      server = bound.server;
      listeningPort = config.port || DEFAULT_PORT;
      listeningTcpPort = null;
      syncKeepAwake();
      return listeningPort;
    }
    const forcedPort = parseForcedPort(env);
    const candidates = forcedPort !== null
      ? [forcedPort]
      : [...new Set([config.port || DEFAULT_PORT, 7788, 7789, 7790, 7791, 7792, 7793, 7794, 7795, 7796, 7797, 0])];
    let bound = null;
    let lastBindErr = null;
    for (const candidatePort of candidates) {
      if (!config.enabled || stopping) break;
      try {
        bound = await bindOneTarget(candidatePort);
        break;
      } catch (err) {
        lastBindErr = err;
        if (err?.code !== 'EADDRINUSE' || forcedPort !== null) break;
      }
    }
    if (!bound) throw lastBindErr || Object.assign(new Error('无法监听局域网端口'), { code: 'LAN_LISTEN_FAILED' });
    if (!config.enabled || stopping) {
      await abortBoundServer(bound.server);
      throw Object.assign(new Error('手机访问已关闭'), { code: 'LAN_CANCELLED', publicDetail: '手机访问已关闭。' });
    }
    server = bound.server;
    listeningPort = bound.port;
    listeningTcpPort = bound.port;
    if (forcedPort !== 0 && listeningPort !== config.port) {
      config.port = listeningPort;
      writeConfigToDisk(config);
    }
    syncKeepAwake();
    return listeningPort;
  }

  async function stopServer() {
    closeActiveConnections();
    const current = server;
    server = null;
    listeningPort = null;
    listeningTcpPort = null;
    syncKeepAwake();
    if (!current) return;
    await new Promise(resolve => {
      let done = false;
      const finish = () => { if (!done) { done = true; resolve(); } };
      const timer = setTimeout(finish, 1500);
      current.close(() => { clearTimeout(timer); finish(); });
    });
  }

  async function terminateTunnelProcess(proc) {
    if (!proc) return;
    const isRealSpawn = spawnProcess === childProcess.spawn;
    const hasExited = () => (proc.exitCode !== null && proc.exitCode !== undefined)
      || (proc.signalCode !== null && proc.signalCode !== undefined);

    if (!hasExited()) {
      const waitMs = isRealSpawn ? 800 : 40;
      const exitedInTime = await new Promise(resolve => {
        let settled = false;
        const done = val => {
          if (settled) return;
          settled = true;
          clearTimeout(timer);
          resolve(val);
        };
        const timer = setTimeout(() => done(false), waitMs);
        proc.once?.('exit', () => done(true));
        proc.once?.('close', () => done(true));
        try { proc.kill?.(); } catch { done(true); }
        if (hasExited()) done(true);
      });

      if (!exitedInTime && isRealSpawn && process.platform === 'win32' && Number.isInteger(proc.pid) && proc.pid > 0) {
        await new Promise(resolve => {
          const fallbackTimer = setTimeout(resolve, 1500);
          try {
            childProcess.execFile(
              'taskkill',
              ['/PID', String(proc.pid), '/T', '/F'],
              { windowsHide: true },
              () => {
                clearTimeout(fallbackTimer);
                resolve();
              },
            );
          } catch {
            clearTimeout(fallbackTimer);
            resolve();
          }
        });
      }
    }

    try { proc.stdout?.destroy?.(); } catch {}
    try { proc.stderr?.destroy?.(); } catch {}
  }

  async function stopTunnel({ kickConnections = true } = {}) {
    tunnelAttemptId += 1;
    inFlightTunnelStart = null;
    activeTunnelHost = null;
    tunnelStatus = 'stopped';
    tunnelError = null;
    if (typeof pendingStartCancel === 'function') {
      const cancel = pendingStartCancel;
      pendingStartCancel = null;
      try { cancel(); } catch {}
    }
    const proc = tunnelProc;
    tunnelProc = null;
    if (proc) {
      await terminateTunnelProcess(proc);
    }
    if (kickConnections) {
      closeActiveConnections();
    }
  }

  function getState() {
    const isListening = Boolean(server && listeningPort);
    const portForUrl = listeningPort || (config.enabled ? config.port : null);
    const addresses = config.enabled && isListening && auth?.token
      ? listLanAddresses(portForUrl, auth.token, getNetworkInterfaces())
      : { primaryUrl: null, candidates: [] };
    const candidatesWithQr = addresses.candidates.map(item => ({
      ...item,
      qr: item.url ? encodeQrSvg(item.url) : null,
    }));
    const tunnelUrl = tunnelStatus === 'running' && activeTunnelHost && isListening && auth?.token
      ? `https://${activeTunnelHost}/?t=${auth.token}`
      : null;
    return {
      ok: true,
      enabled: Boolean(config.enabled),
      listening: isListening,
      port: listeningPort || config.port || DEFAULT_PORT,
      primaryUrl: addresses.primaryUrl,
      primaryQr: addresses.primaryUrl ? encodeQrSvg(addresses.primaryUrl) : null,
      candidates: candidatesWithQr,
      keepAwake: Boolean(config.keepAwake),
      keepAwakeActive: Boolean(blockerId !== null),
      tunnel: {
        status: tunnelStatus,
        url: tunnelUrl,
        hostname: tunnelStatus === 'running' ? activeTunnelHost : null,
        qr: tunnelUrl ? encodeQrSvg(tunnelUrl) : null,
        error: tunnelError,
      },
      encryptionAvailable: encryptionReady(safeStorage),
      error: lastError,
    };
  }

  function init() {
    return enqueueLifecycle(async () => {
      if (stopping) return getState();
      config = readConfigFromDisk();
      if (!config.enabled) return getState();
      try {
        auth = loadAuthFromDisk() || createAndSaveAuth();
        await startServer();
        lastError = null;
        logger?.info?.('lan access started', { port: listeningPort });
      } catch (error) {
        config = { ...config, enabled: false };
        await stopServer();
        lastError = {
          code: error?.code || 'LAN_START_FAILED',
          detail: error?.publicDetail || '手机访问未能启动，请检查系统加密或本机防火墙端口。',
        };
        logger?.warn?.('lan access init failed', { code: lastError.code });
      }
      return getState();
    });
  }

  function setEnabled(input) {
    if (typeof input?.enabled !== 'boolean') {
      return Promise.resolve({ ...getState(), ok: false, error: 'VALIDATION', detail: '请选择开启或关闭手机访问。' });
    }
    if (!input.enabled) {
      // Signal immediate cancellation to any in-flight tunnel handshake before awaiting lifecycle lock
      tunnelAttemptId += 1;
      inFlightTunnelStart = null;
      if (typeof pendingStartCancel === 'function') {
        const cancel = pendingStartCancel;
        pendingStartCancel = null;
        try { cancel(); } catch {}
      }
    }
    return enqueueLifecycle(async () => {
      if (!input.enabled) {
        config = { ...config, enabled: false };
        persistConfigIfNeeded(config);
        await stopTunnel({ kickConnections: false });
        await stopServer();
        lastError = null;
        logger?.info?.('lan access disabled');
        return { ...getState(), ok: true };
      }
      if (stopping) {
        return { ...getState(), ok: false, error: 'APPLICATION_CLOSING', detail: '手札正在退出。' };
      }
      if (!encryptionReady(safeStorage)) {
        lastError = { code: 'SAFE_STORAGE_UNAVAILABLE', detail: '本机系统加密暂不可用，无法安全保存手机访问口令。' };
        return { ...getState(), ok: false, error: lastError.code, detail: lastError.detail };
      }
      try {
        if (!auth) {
          try { auth = loadAuthFromDisk(); } catch { auth = null; }
          if (!auth) auth = createAndSaveAuth();
        }
        config = { ...config, enabled: true };
        writeConfigToDisk(config);
        await startServer();
        lastError = null;
        logger?.info?.('lan access enabled', { port: listeningPort });
        return { ...getState(), ok: true };
      } catch (error) {
        config = { ...config, enabled: false };
        try { persistConfigIfNeeded(config); } catch {}
        await stopServer();
        const code = error?.code || 'LAN_LISTEN_FAILED';
        const detail = error?.publicDetail || '局域网端口监听失败，请检查端口占用或系统权限。';
        lastError = { code, detail };
        return { ...getState(), ok: false, error: code, detail };
      }
    });
  }

  async function setKeepAwake(input) {
    if (typeof input?.keepAwake !== 'boolean') {
      const errObj = { code: 'VALIDATION', detail: '请选择开启或关闭防自动休眠。' };
      return { ...getState(), ok: false, error: errObj, detail: errObj.detail };
    }
    config = { ...config, keepAwake: input.keepAwake };
    try {
      persistConfigIfNeeded(config);
    } catch (error) {
      const errObj = {
        code: error?.code || 'LAN_CONFIG_SAVE_FAILED',
        detail: error?.publicDetail || '保存离家防休眠设置失败。',
      };
      return { ...getState(), ok: false, error: errObj, detail: errObj.detail };
    }
    syncKeepAwake();
    logger?.info?.('lan keep-awake updated', { keepAwake: config.keepAwake, active: blockerId !== null });
    return { ...getState(), ok: true };
  }

  async function setTunnelEnabled(input) {
    if (typeof input?.enabled !== 'boolean') {
      const errObj = { code: 'VALIDATION', detail: '请选择开启或关闭远程隧道。' };
      return { ...getState(), ok: false, error: errObj, detail: errObj.detail };
    }
    if (!input.enabled) {
      await stopTunnel({ kickConnections: true });
      logger?.info?.('cloudflare tunnel stopped');
      return { ...getState(), ok: true };
    }
    if (stopping) {
      const errObj = { code: 'APPLICATION_CLOSING', detail: '手札正在退出。' };
      return { ...getState(), ok: false, error: errObj, detail: errObj.detail };
    }
    if (tunnelStatus === 'running' && tunnelProc && activeTunnelHost && server && listeningPort) {
      return { ...getState(), ok: true };
    }
    if (inFlightTunnelStart) {
      return inFlightTunnelStart;
    }

    const startPromise = (async () => {
      const attemptId = ++tunnelAttemptId;

      if (!server || !listeningPort || !config.enabled) {
        const enableRes = await setEnabled({ enabled: true });
        if (!enableRes.ok) {
          const errObj = lastError || {
            code: String(enableRes.error || 'LAN_START_FAILED'),
            detail: enableRes.detail || '本地手机访问监听启动失败。',
          };
          return { ...getState(), ok: false, error: errObj, detail: errObj.detail };
        }
        if (attemptId !== tunnelAttemptId || stopping) {
          const errObj = { code: 'TUNNEL_CANCELLED', detail: '已取消连接远程隧道。' };
          return { ...getState(), ok: false, cancelled: true, error: errObj, detail: errObj.detail };
        }
      }

      const bin = typeof resolveTunnelBinary === 'function'
        ? resolveTunnelBinary(env)
        : defaultResolveTunnelBinary(env);
      if (!bin) {
        const errObj = {
          code: 'TUNNEL_BINARY_MISSING',
          detail: '未检测到本机 cloudflared 组件，请先安装 Cloudflare.cloudflared。',
        };
        tunnelStatus = 'error';
        activeTunnelHost = null;
        tunnelError = errObj;
        return { ...getState(), ok: false, error: errObj, detail: errObj.detail };
      }

      const activePort = Number.isInteger(listeningTcpPort) && listeningTcpPort > 0 ? listeningTcpPort : 0;
      const target = tunnelTargetUrl || (activePort > 0 ? `http://127.0.0.1:${activePort}` : null);
      if (!target) {
        const errObj = {
          code: 'TUNNEL_TARGET_UNAVAILABLE',
          detail: '当前未绑定本地 TCP 端口，无法建立远程隧道转发。',
        };
        tunnelStatus = 'error';
        activeTunnelHost = null;
        tunnelError = errObj;
        return { ...getState(), ok: false, error: errObj, detail: errObj.detail };
      }

      tunnelStatus = 'starting';
      activeTunnelHost = null;
      tunnelError = null;

      const runSingleAttempt = async (args, timeoutMs) => {
        let proc;
        try {
          proc = spawnProcess(
            bin,
            args,
            { windowsHide: true, stdio: ['ignore', 'pipe', 'pipe'] },
          );
        } catch (spawnErr) {
          return { kind: 'spawn_error', err: spawnErr, proc: null };
        }

        tunnelProc = proc;
        let stdoutTail = '';
        let stderrTail = '';
        let matchedHost = null;
        let edgeRegistered = requireEdgeRegistration === false;

        const outcome = await new Promise(resolve => {
          let settled = false;
          const finish = res => {
            if (settled) return;
            settled = true;
            clearTimeout(timer);
            if (pendingStartCancel === onCancel) pendingStartCancel = null;
            resolve(res);
          };
          const onCancel = () => finish({ kind: 'cancelled' });
          pendingStartCancel = onCancel;

          const timer = setTimeout(() => finish({ kind: 'timeout' }), Math.max(30, timeoutMs));

          const inspectChunk = (chunk, isStderr) => {
            const text = Buffer.isBuffer(chunk) ? chunk.toString('utf8') : String(chunk ?? '');
            if (!text) return;
            if (isStderr) stderrTail = (stderrTail + text).slice(-TUNNEL_TAIL_LIMIT);
            else stdoutTail = (stdoutTail + text).slice(-TUNNEL_TAIL_LIMIT);
            if (settled) return;
            const combined = isStderr ? stderrTail : stdoutTail;

            if (!matchedHost) {
              TRYCLOUDFLARE_URL_RE.lastIndex = 0;
              let match;
              while ((match = TRYCLOUDFLARE_URL_RE.exec(combined)) !== null) {
                const candidateHost = match[1].toLowerCase();
                if (candidateHost !== 'api.trycloudflare.com') {
                  matchedHost = candidateHost;
                  break;
                }
              }
            }
            if (!edgeRegistered && EDGE_REGISTERED_RE.test(combined)) {
              edgeRegistered = true;
            }
            if (matchedHost && edgeRegistered) {
              finish({ kind: 'ready', host: matchedHost });
            }
          };

          proc.stdout?.on?.('data', chunk => inspectChunk(chunk, false));
          proc.stderr?.on?.('data', chunk => inspectChunk(chunk, true));
          proc.once?.('error', err => finish({ kind: 'error', err }));
          proc.once?.('exit', (code, signal) => finish({ kind: 'exit', code, signal }));
          proc.once?.('close', (code, signal) => finish({ kind: 'exit', code, signal }));
        });

        return { ...outcome, proc };
      };

      const baseArgs = ['tunnel', '--url', target, '--protocol', 'http2', '--no-autoupdate'];
      const tunBypassIp = detectTunBypassBindIp(getNetworkInterfaces);
      const totalBudgetMs = Math.max(80, Number(tunnelStartTimeoutMs) || 25_000);
      const startedAt = Date.now();

      let handshake;
      if (tunBypassIp) {
        const edgeArgs = [
          ...baseArgs,
          '--edge', CLOUDFLARE_EDGE_ENDPOINTS[0],
          '--edge', CLOUDFLARE_EDGE_ENDPOINTS[1],
          '--edge-bind-address', tunBypassIp,
        ];
        const firstTimeoutMs = tunnelEdgeFallbackTimeoutMs !== null && tunnelEdgeFallbackTimeoutMs !== undefined
          ? Math.min(Math.max(30, Number(tunnelEdgeFallbackTimeoutMs) || 10_000), totalBudgetMs)
          : Math.min(10_000, Math.max(40, Math.floor(totalBudgetMs * 0.4)));

        handshake = await runSingleAttempt(edgeArgs, firstTimeoutMs);

        const isSuccess = handshake.kind === 'ready';
        const isCancelled = handshake.kind === 'cancelled' || attemptId !== tunnelAttemptId || stopping;
        const isBinaryMissing = (handshake.kind === 'spawn_error' || handshake.kind === 'error')
          && handshake.err?.code === 'ENOENT';

        if (!isSuccess && !isCancelled && !isBinaryMissing) {
          if (handshake.proc) {
            if (tunnelProc === handshake.proc) tunnelProc = null;
            await terminateTunnelProcess(handshake.proc);
          }
          if (attemptId === tunnelAttemptId && !stopping) {
            const elapsed = Date.now() - startedAt;
            const remainingMs = Math.max(50, totalBudgetMs - elapsed);
            logger?.info?.('retrying cloudflare tunnel with default args after edge-bind fallback', {
              reason: handshake.kind,
            });
            handshake = await runSingleAttempt(baseArgs, remainingMs);
          }
        }
      } else {
        handshake = await runSingleAttempt(baseArgs, totalBudgetMs);
      }

      const proc = handshake.proc;

      if (handshake.kind === 'ready' && proc && attemptId === tunnelAttemptId && !stopping) {
        activeTunnelHost = handshake.host;
        tunnelStatus = 'running';
        tunnelError = null;

        const onUnexpectedExit = (code, signal) => {
          if (attemptId !== tunnelAttemptId || stopping) return;
          if (tunnelProc === proc) tunnelProc = null;
          activeTunnelHost = null;
          tunnelStatus = 'error';
          tunnelError = {
            code: 'TUNNEL_DISCONNECTED',
            detail: `远程隧道已意外断开（${signal || `退出码 ${code ?? 'unknown'}`}），请点击重新开启。`,
          };
          closeActiveConnections();
          logger?.warn?.('cloudflare tunnel exited unexpectedly', { code: code ?? null, signal: signal ?? null });
        };
        proc.once?.('exit', onUnexpectedExit);
        proc.once?.('error', err => {
          if (attemptId !== tunnelAttemptId || stopping) return;
          if (tunnelProc === proc) tunnelProc = null;
          activeTunnelHost = null;
          tunnelStatus = 'error';
          tunnelError = {
            code: 'TUNNEL_PROCESS_ERROR',
            detail: `远程隧道进程异常（${err?.code || 'ERROR'}），请点击重新开启。`,
          };
          closeActiveConnections();
        });

        logger?.info?.('cloudflare tunnel started', { hostname: activeTunnelHost });
        return { ...getState(), ok: true };
      }

      if (proc && tunnelProc === proc) tunnelProc = null;
      activeTunnelHost = null;
      if (proc) {
        await terminateTunnelProcess(proc);
      }

      if (handshake.kind === 'cancelled' || attemptId !== tunnelAttemptId || stopping) {
        const errObj = { code: 'TUNNEL_CANCELLED', detail: '已取消连接远程隧道。' };
        return { ...getState(), ok: false, cancelled: true, error: errObj, detail: errObj.detail };
      }

      if (handshake.kind === 'spawn_error') {
        const isMissing = handshake.err?.code === 'ENOENT';
        const errObj = {
          code: isMissing ? 'TUNNEL_BINARY_MISSING' : 'TUNNEL_SPAWN_FAILED',
          detail: isMissing
            ? '未检测到本机 cloudflared 组件，请先安装 Cloudflare.cloudflared。'
            : '启动 cloudflared 隧道进程失败，请检查组件完整性或安全软件拦截。',
        };
        tunnelStatus = 'error';
        tunnelError = errObj;
        return { ...getState(), ok: false, error: errObj, detail: errObj.detail };
      }

      if (handshake.kind === 'timeout') {
        const errObj = {
          code: 'TUNNEL_START_TIMEOUT',
          detail: '连接 Cloudflare 隧道超时，请检查网络或代理设置后重试。',
        };
        tunnelStatus = 'error';
        tunnelError = errObj;
        logger?.warn?.('cloudflare tunnel start timeout');
        return { ...getState(), ok: false, error: errObj, detail: errObj.detail };
      }

      const isMissing = handshake.err?.code === 'ENOENT';
      const errObj = {
        code: isMissing ? 'TUNNEL_BINARY_MISSING' : 'TUNNEL_EXITED_EARLY',
        detail: isMissing
          ? '未检测到本机 cloudflared 组件，请先安装 Cloudflare.cloudflared。'
          : 'Cloudflare 隧道启动失败并提前退出，请检查网络连接或防火墙设置后重试。',
      };
      tunnelStatus = 'error';
      tunnelError = errObj;
      logger?.warn?.('cloudflare tunnel failed before ready', { code: errObj.code });
      return { ...getState(), ok: false, error: errObj, detail: errObj.detail };
    })();

    inFlightTunnelStart = startPromise;
    try {
      return await startPromise;
    } finally {
      if (inFlightTunnelStart === startPromise) {
        inFlightTunnelStart = null;
      }
    }
  }

  async function regenerateToken() {
    if (!encryptionReady(safeStorage)) {
      lastError = { code: 'SAFE_STORAGE_UNAVAILABLE', detail: '本机系统加密暂不可用，无法安全保存手机访问口令。' };
      return { ...getState(), ok: false, error: lastError.code, detail: lastError.detail };
    }
    try {
      auth = createAndSaveAuth();
      closeActiveConnections();
      lastError = null;
      logger?.info?.('lan access token regenerated', { port: listeningPort });
      return { ...getState(), ok: true };
    } catch (error) {
      const code = error?.code || 'LAN_REGENERATE_FAILED';
      const detail = error?.publicDetail || '重新生成口令失败，请重试。';
      lastError = { code, detail };
      return { ...getState(), ok: false, error: code, detail };
    }
  }

  function stop() {
    stopping = true;
    tunnelAttemptId += 1;
    inFlightTunnelStart = null;
    if (typeof pendingStartCancel === 'function') {
      const cancel = pendingStartCancel;
      pendingStartCancel = null;
      try { cancel(); } catch {}
    }
    return enqueueLifecycle(async () => {
      await stopTunnel({ kickConnections: false });
      await stopServer();
      syncKeepAwake();
    });
  }

  return Object.freeze({
    init,
    getState,
    setEnabled,
    setTunnelEnabled,
    setKeepAwake,
    regenerateToken,
    stop,
  });
}

module.exports = { createLanAccess, listLanAddresses, LAN_ALLOWED_IPC_CHANNELS };
