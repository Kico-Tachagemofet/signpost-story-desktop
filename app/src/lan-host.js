function generateUuidV4(cryptoObj = globalThis.crypto) {
  const bytes = new Uint8Array(16);
  if (typeof cryptoObj?.getRandomValues === 'function') {
    cryptoObj.getRandomValues(bytes);
  } else {
    for (let index = 0; index < 16; index += 1) {
      bytes[index] = Math.floor(Math.random() * 256);
    }
  }
  bytes[6] = (bytes[6] & 0x0f) | 0x40;
  bytes[8] = (bytes[8] & 0x3f) | 0x80;
  const hex = Array.from(bytes, byte => byte.toString(16).padStart(2, '0')).join('');
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
}

export function ensureRandomUUID(targetGlobal = globalThis) {
  const cryptoObj = targetGlobal?.crypto;
  if (cryptoObj && typeof cryptoObj.randomUUID === 'function') return cryptoObj.randomUUID.bind(cryptoObj);
  const polyfill = () => generateUuidV4(cryptoObj);
  if (cryptoObj) {
    try {
      cryptoObj.randomUUID = polyfill;
      if (typeof cryptoObj.randomUUID === 'function') return cryptoObj.randomUUID.bind(cryptoObj);
    } catch { /* fall through to defineProperty */ }
    try {
      Object.defineProperty(cryptoObj, 'randomUUID', { value: polyfill, configurable: true, writable: true });
      if (typeof cryptoObj.randomUUID === 'function') return cryptoObj.randomUUID.bind(cryptoObj);
    } catch { /* fallback on proto or global */ }
    try {
      const proto = Object.getPrototypeOf(cryptoObj);
      if (proto) {
        Object.defineProperty(proto, 'randomUUID', { value: polyfill, configurable: true, writable: true });
      }
    } catch { /* ignore read-only Crypto prototype */ }
  } else if (targetGlobal) {
    try {
      Object.defineProperty(targetGlobal, 'crypto', {
        value: { getRandomValues: bytes => { for (let i = 0; i < bytes.length; i += 1) bytes[i] = Math.floor(Math.random() * 256); return bytes; }, randomUUID: polyfill },
        configurable: true,
        writable: true,
      });
    } catch { /* ignore */ }
  }
  return polyfill;
}

async function copyFallback(text) {
  if (typeof document === 'undefined' || !document.body) return false;
  const textarea = document.createElement('textarea');
  textarea.value = text;
  textarea.setAttribute('readonly', '');
  textarea.style.position = 'fixed';
  textarea.style.top = '-9999px';
  textarea.style.left = '-9999px';
  textarea.style.opacity = '0';
  document.body.appendChild(textarea);
  let ok = false;
  try {
    textarea.focus();
    textarea.select();
    textarea.setSelectionRange?.(0, text.length);
    ok = typeof document.execCommand === 'function' ? document.execCommand('copy') : false;
  } catch {
    ok = false;
  } finally {
    textarea.remove();
  }
  return ok;
}

export function createBrowserHost() {
  if (typeof window === 'undefined' || window.host) return undefined;
  const protocol = window.location?.protocol || '';
  if (!/^https?:$/i.test(protocol)) return undefined;

  ensureRandomUUID(globalThis);

  async function fetchStatus() {
    try {
      const response = await fetch('/lan/status', {
        method: 'GET',
        headers: { 'X-Grimoire-Lan': '1' },
        credentials: 'same-origin',
      });
      if (response.status === 401) {
        return {
          status: 'failed',
          detail: '手机访问口令已失效或已关闭，请用电脑端最新链接重新打开。',
          lanUnauthorized: true,
        };
      }
      const data = await response.json().catch(() => null);
      if (!response.ok || !data?.endpoint) {
        return { status: 'down', detail: data?.error?.detail || '暂未取得电脑端引擎状态，正在重试。' };
      }
      return data.endpoint;
    } catch {
      return { status: 'down', detail: '与电脑端的 Wi-Fi 连接暂时中断，正在重试。' };
    }
  }

  async function invokeIpc(channel, ...args) {
    const response = await fetch('/lan/ipc', {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'X-Grimoire-Lan': '1',
      },
      credentials: 'same-origin',
      body: JSON.stringify({ channel, args }),
    });
    if (response.status === 401) {
      return { ok: false, error: 'LAN_UNAUTHORIZED', detail: '手机访问口令已失效或已关闭，请用电脑端最新链接重新打开。' };
    }
    const data = await response.json().catch(() => null);
    if (!data || typeof data !== 'object') {
      return { ok: false, error: 'LAN_IPC_FAILED', detail: '这项操作暂未得到电脑端回应，请稍后重试。' };
    }
    return data;
  }

  const invoke = channel => (...args) => invokeIpc(channel, ...args);

  return Object.freeze({
    engine: Object.freeze({
      endpoint: () => fetchStatus(),
      retry: invoke('host:engine:retry'),
      onStatus(callback) {
        if (typeof callback !== 'function') throw new TypeError('状态回调需为函数');
        let active = true;
        let lastKey = '';
        let inFlight = false;
        const poll = async () => {
          if (!active || inFlight) return;
          inFlight = true;
          try {
            const ep = await fetchStatus();
            if (!active || !ep) return;
            const key = JSON.stringify({
              s: ep.status,
              t: ep.token,
              d: ep.detail,
              r: ep.restart_attempt,
              n: ep.health?.narrator,
            });
            if (key !== lastKey) {
              lastKey = key;
              callback(ep);
            }
          } finally {
            inFlight = false;
          }
        };
        const timer = setInterval(() => { void poll(); }, 3000);
        const onVisible = () => {
          if (typeof document !== 'undefined' && document.visibilityState === 'visible') void poll();
        };
        const onOnline = () => { void poll(); };
        if (typeof document !== 'undefined') document.addEventListener('visibilitychange', onVisible);
        if (typeof window !== 'undefined') window.addEventListener('online', onOnline);
        return () => {
          active = false;
          clearInterval(timer);
          if (typeof document !== 'undefined') document.removeEventListener('visibilitychange', onVisible);
          if (typeof window !== 'undefined') window.removeEventListener('online', onOnline);
        };
      },
    }),
    extensions: Object.freeze({
      catalog: invoke('host:extensions:catalog'),
      previewInstall: invoke('host:extensions:preview-install'),
      install: invoke('host:extensions:install'),
      setEnabled: invoke('host:extensions:set-enabled'),
      remove: invoke('host:extensions:remove'),
      invoke: invoke('host:extensions:invoke'),
      maintain: invoke('host:extensions:maintain'),
      speech: invoke('host:extensions:speech'),
    }),
    runtime: Object.freeze({
      options: invoke('host:runtime:options'),
      begin: invoke('host:runtime:begin'),
      intentForm: invoke('host:runtime:intent-form'),
      intentCommunicate: invoke('host:runtime:intent-communicate'),
      intentStatus: invoke('host:runtime:intent-status'),
    }),
    play: Object.freeze({
      view: invoke('host:play:view'),
      preview: invoke('host:play:preview'),
      act: invoke('host:play:act'),
      requestStatus: invoke('host:play:request-status'),
      journeyView: invoke('host:play:journey-view'),
      journeyPreview: invoke('host:play:journey-preview'),
      journeyAct: invoke('host:play:journey-act'),
      journeyStatus: invoke('host:play:journey-status'),
    }),
    world: Object.freeze({
      view: invoke('host:world:view'),
      preview: invoke('host:world:preview'),
      act: invoke('host:world:act'),
      requestStatus: invoke('host:world:request-status'),
    }),
    memory: Object.freeze({
      view: invoke('host:memory:view'),
      repair: invoke('host:memory:repair'),
      repairStatus: invoke('host:memory:repair-status'),
      indexSaveStatus: invoke('host:memory:index-save-status'),
      recoverIndexSave: invoke('host:memory:index-save-recover'),
      recoverMaterial: invoke('host:memory:recover'),
      reindexUnknown: invoke('host:memory:reindex-unknown'),
      passNew: invoke('host:memory:pass-new'),
      reindexNew: invoke('host:memory:reindex-new'),
    }),
    opening: Object.freeze({
      get: invoke('host:opening:get'),
      act: invoke('host:opening:act'),
    }),
    styles: Object.freeze({
      list: invoke('host:styles:list'),
      get: invoke('host:styles:get'),
      save: invoke('host:styles:save'),
      activate: invoke('host:styles:activate'),
      preview: invoke('host:styles:preview'),
    }),
    models: Object.freeze({
      describe: invoke('host:models:describe'),
      catalog: invoke('host:models:catalog'),
      probe: invoke('host:models:probe'),
      catalogStatus: invoke('host:models:catalog-status'),
      cancelCatalog: invoke('host:models:cancel-catalog'),
      probeStatus: invoke('host:models:probe-status'),
      cancelProbe: invoke('host:models:cancel-probe'),
      recoverProbe: invoke('host:models:recover-probe'),
    }),
    sillytavern: Object.freeze({
      catalog: invoke('host:sillytavern:catalog'),
      chooseFile: invoke('host:sillytavern:choose-file'),
      operate: invoke('host:sillytavern:operate'),
      stSources: invoke('host:sillytavern:st-sources'),
      stRoot: invoke('host:sillytavern:st-root'),
    }),
    memoryManagement: Object.freeze({
      view: invoke('host:memory-management:view'),
      page: invoke('host:memory-management:page'),
      historyPreview: invoke('host:memory-management:history-preview'),
      historyImport: invoke('host:memory-management:history-import'),
      historyGroup: invoke('host:memory-management:history-group'),
      historyInherit: invoke('host:memory-management:history-inherit'),
      historySource: invoke('host:memory-management:history-source'),
      historyProcess: invoke('host:memory-management:history-process'),
      historyStatus: invoke('host:memory-management:history-status'),
      historyRecover: invoke('host:memory-management:history-recover'),
      factRevise: invoke('host:memory-management:fact-revise'),
      knowledgeDeclare: invoke('host:memory-management:knowledge-declare'),
      requestStatus: invoke('host:memory-management:request-status'),
    }),
    spreads: Object.freeze({
      list: invoke('host:spreads:list'),
      read: invoke('host:spreads:read'),
      save: invoke('host:spreads:save'),
      status: invoke('host:spreads:status'),
      recover: invoke('host:spreads:recover'),
    }),
    settings: Object.freeze({
      get: invoke('host:settings:get'),
      set: invoke('host:settings:set'),
      saveStatus: invoke('host:settings:save-status'),
      recoverSave: invoke('host:settings:recover-save'),
      sync: invoke('host:settings:sync'),
    }),
    secrets: Object.freeze({
      set: invoke('host:secrets:set'),
      list: invoke('host:secrets:list'),
      describe: invoke('host:secrets:describe'),
      rename: invoke('host:secrets:rename'),
      remove: invoke('host:secrets:remove'),
      saveStatus: invoke('host:secrets:save-status'),
      recoverSave: invoke('host:secrets:recover-save'),
    }),
    game: Object.freeze({
      listReadOnly: invoke('host:game:list-read-only'),
      readEvents: invoke('host:game:read-events'),
    }),
    sidebar: Object.freeze({
      openSession: invoke('host:sidebar:open-session'),
      draw: invoke('host:sidebar:draw'),
      note: invoke('host:sidebar:note'),
      copy: invoke('host:sidebar:copy'),
      allowedInto: invoke('host:sidebar:allowed-into'),
      import: invoke('host:sidebar:import'),
      closeSession: invoke('host:sidebar:close-session'),
      status: invoke('host:sidebar:status'),
      history: invoke('host:sidebar:history'),
      packet: invoke('host:sidebar:packet'),
      export: invoke('host:sidebar:export'),
      read: invoke('host:sidebar:read'),
      readStatus: invoke('host:sidebar:read-status'),
      cancelReading: invoke('host:sidebar:cancel-reading'),
      probe: invoke('host:sidebar:probe'),
      revalidateReading: invoke('host:sidebar:revalidate-reading'),
      settings: invoke('host:sidebar:settings'),
      channel: invoke('host:sidebar:channel'),
      bindSubject: invoke('host:sidebar:bind-subject'),
      wordcards: invoke('host:sidebar:wordcards'),
      saveWordcards: invoke('host:sidebar:save-wordcards'),
      packagesConfig: invoke('host:sidebar:packages-config'),
      packagesUpdate: invoke('host:sidebar:packages-update'),
      packagesRollback: invoke('host:sidebar:packages-rollback'),
      packagesInstall: invoke('host:sidebar:packages-install'),
      chooseDirectory: invoke('host:sidebar:choose-directory'),
    }),
    character: Object.freeze({ exportFile: invoke('host:character:export') }),
    moduleImport: Object.freeze({
      chooseFile: invoke('host:module-import:choose-file'),
      chooseDirectory: () => invokeIpc('host:module-import:choose-file', { mode: 'directory' }),
    }),
    clipboard: Object.freeze({
      async writeText(value) {
        const text = typeof value === 'string' ? value : String(value ?? '');
        try {
          if (globalThis.navigator?.clipboard?.writeText) {
            await globalThis.navigator.clipboard.writeText(text);
            return { ok: true };
          }
        } catch { /* fall back to textarea copy under non-HTTPS */ }
        const ok = await copyFallback(text);
        return ok ? { ok: true } : { ok: false, error: 'CLIPBOARD_UNAVAILABLE', detail: '浏览器暂未允许自动复制，请长按文字手动复制。' };
      },
    }),
    lan: Object.freeze({
      isRemoteClient: true,
      get: async () => ({ ok: true, remoteClient: true }),
    }),
    app: Object.freeze({
      quit: invoke('host:app:quit'),
      openLogs: invoke('host:app:open-logs'),
      exportDiagnostics: invoke('host:app:diagnostics'),
      info: invoke('host:app:info'),
    }),
  });
}
