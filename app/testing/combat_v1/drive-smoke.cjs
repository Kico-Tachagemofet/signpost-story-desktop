// T-057 K5-A Electron smoke driver.
// Connects to the app's local CDP port, opens the four prepared isolated games,
// drives the real runtime endpoints through the visible UI, and records
// screenshots plus the observed text. It never sends free-form model input.
const fs = require('node:fs');
const path = require('node:path');

const repoDir = path.resolve(__dirname, '../../..');
const args = process.argv.slice(2);
const options = {
  port: 9230,
  out: path.join(repoDir, 'app', 'evidence', 't057-k5'),
  report: path.join(repoDir, 'app', 'evidence', 't057-k5', 'smoke-report.json'),
  dataDir: path.join(repoDir, 'app', '.testdata-t057-k5'),
};
for (let i = 0; i < args.length; i += 1) {
  const flag = args[i], value = args[i + 1];
  if (flag === '--port') { options.port = Number(value); i += 1; }
  else if (flag === '--out') { options.out = path.resolve(repoDir, value); i += 1; }
  else if (flag === '--report') { options.report = path.resolve(repoDir, value); i += 1; }
  else if (flag === '--data-dir') { options.dataDir = path.resolve(repoDir, value); i += 1; }
  else throw new Error(`Unknown option: ${flag}`);
}
if (!Number.isInteger(options.port) || options.port < 1024) throw new Error('Expected a local debug port');
fs.mkdirSync(options.out, { recursive: true });

const delay = ms => new Promise(resolve => setTimeout(resolve, ms));

async function connect() {
  const deadline = Date.now() + 30000;
  let last = '';
  while (Date.now() < deadline) {
    try {
      const response = await fetch(`http://127.0.0.1:${options.port}/json/list`, { signal: AbortSignal.timeout(2000) });
      const targets = await response.json();
      const target = targets.find(item => item.type === 'page' && item.url.startsWith('app://grimoire'));
      if (target) return target.webSocketDebuggerUrl;
      last = JSON.stringify(targets.map(item => [item.type, item.url]));
    } catch (error) { last = error.message; }
    await delay(250);
  }
  throw new Error(`No app://grimoire page on ${options.port}: ${last}`);
}

class CDP {
  constructor(url) {
    this.id = 0;
    this.pending = new Map();
    this.events = [];
    this.socket = new WebSocket(url);
    this.ready = new Promise((resolve, reject) => {
      this.socket.addEventListener('open', resolve, { once: true });
      this.socket.addEventListener('error', () => reject(new Error('CDP socket error')), { once: true });
    });
    this.socket.addEventListener('message', event => {
      const message = JSON.parse(event.data);
      if (message.id && this.pending.has(message.id)) {
        const { resolve, reject } = this.pending.get(message.id);
        this.pending.delete(message.id);
        if (message.error) reject(new Error(message.error.message)); else resolve(message.result);
      } else if (message.method) this.events.push(message);
    });
  }
  async send(method, params = {}) {
    await this.ready;
    const id = ++this.id;
    this.socket.send(JSON.stringify({ id, method, params }));
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => { this.pending.delete(id); reject(new Error(`CDP timeout: ${method}`)); }, 15000);
      this.pending.set(id, {
        resolve: value => { clearTimeout(timer); resolve(value); },
        reject: error => { clearTimeout(timer); reject(error); },
      });
    });
  }
  async evaluate(expression) {
    const result = await this.send('Runtime.evaluate', { expression, awaitPromise: true, returnByValue: true });
    if (result.exceptionDetails) {
      throw new Error(result.exceptionDetails.exception?.description || result.exceptionDetails.text || 'page evaluation failed');
    }
    return result.result?.value;
  }
  close() { try { this.socket.close(); } catch { /* closed */ } }
}

async function waitFor(cdp, expression, label, timeout = 15000) {
  const deadline = Date.now() + timeout;
  let last;
  while (Date.now() < deadline) {
    last = await cdp.evaluate(expression);
    if (last) return last;
    await delay(120);
  }
  throw new Error(`Timed out waiting for ${label}: ${JSON.stringify(last)}`);
}

async function clickText(cdp, text, scope = 'button') {
  const result = await cdp.evaluate(`(() => {
    const nodes = [...document.querySelectorAll(${JSON.stringify(scope)})];
    const target = nodes.find(node => node.textContent.trim().includes(${JSON.stringify(text)}) && !node.disabled);
    if (!target) return { ok: false, texts: nodes.map(node => node.textContent.trim()).filter(Boolean).slice(0, 30) };
    target.click();
    return { ok: true, text: target.textContent.trim() };
  })()`);
  if (!result?.ok) throw new Error(`Could not click "${text}" (${scope}): ${JSON.stringify(result?.texts)}`);
  return result;
}

async function openGame(cdp, gameId, { expectRuntime = true } = {}) {
  const hasRows = await cdp.evaluate(`document.querySelectorAll('.game-row').length > 0`);
  if (!hasRows) {
    await cdp.evaluate(`document.querySelector('.brand')?.click()`);
    await waitFor(cdp, `document.querySelectorAll('.game-row').length > 0`, 'game list');
  }
  const opened = await cdp.evaluate(`(() => {
    const row = [...document.querySelectorAll('.game-row')].find(item => item.textContent.includes(${JSON.stringify(gameId)}));
    if (!row) return { ok: false, rows: [...document.querySelectorAll('.game-row')].map(item => item.textContent.slice(0, 80)) };
    const button = [...row.querySelectorAll('button')].find(item => item.textContent.trim() === '继续');
    if (!button) return { ok: false, texts: [...row.querySelectorAll('button')].map(item => item.textContent) };
    button.click();
    return { ok: true };
  })()`);
  if (!opened?.ok) throw new Error(`Could not open ${gameId}: ${JSON.stringify(opened)}`);
  if (expectRuntime) {
    await waitFor(cdp, `Boolean(document.querySelector('.runtime-combat'))`, `runtime combat for ${gameId}`, 20000);
  } else {
    await waitFor(cdp, `Boolean(document.querySelector('.composer textarea:not(:disabled)'))`, `legacy composer for ${gameId}`, 20000);
  }
}

async function mapPoint(cdp, x_u, y_u) {
  const point = await cdp.evaluate(`(() => {
    const svg = document.querySelector('.rc-map');
    const rect = svg.getBoundingClientRect();
    const vb = svg.viewBox.baseVal;
    return { x: rect.left + (${x_u} - vb.x) / vb.width * rect.width,
             y: rect.top + (${y_u} - vb.y) / vb.height * rect.height,
             rect: { left: rect.left, top: rect.top, width: rect.width, height: rect.height },
             viewBox: { x: vb.x, y: vb.y, width: vb.width, height: vb.height } };
  })()`);
  return point;
}

async function dispatchMapClick(cdp, x_u, y_u) {
  const point = await mapPoint(cdp, x_u, y_u);
  const result = await cdp.evaluate(`(() => {
    const svg = document.querySelector('.rc-map');
    const event = new MouseEvent('click', { bubbles: true, cancelable: true, clientX: ${point.x}, clientY: ${point.y}, view: window });
    svg.dispatchEvent(event);
    return { x: ${point.x}, y: ${point.y} };
  })()`);
  return { ...result, point };
}

async function screenshot(cdp, name) {
  const result = await cdp.send('Page.captureScreenshot', { format: 'png', fromSurface: true });
  const filename = path.join(options.out, name);
  fs.writeFileSync(filename, Buffer.from(result.data, 'base64'));
  return filename;
}

function readJson(file) {
  try { return JSON.parse(fs.readFileSync(file, 'utf8')); } catch { return null; }
}

async function main() {
  const url = await connect();
  const cdp = new CDP(url);
  const steps = [];
  let failure = null;
  const step = async (name, action) => {
    const started = Date.now();
    try {
      const detail = await action();
      steps.push({ name, ok: true, ms: Date.now() - started, ...detail });
      process.stdout.write(`OK ${name}${detail?.note ? ` · ${detail.note}` : ''}\n`);
      return detail;
    } catch (error) {
      const shot = await screenshot(cdp, `failure-${steps.length + 1}.png`).catch(() => null);
      steps.push({ name, ok: false, ms: Date.now() - started, error: error.message, screenshot: shot });
      process.stderr.write(`FAIL ${name}: ${error.message}\n`);
      failure = error;
      throw error;
    }
  };
  try {
    await cdp.send('Page.enable');
    await cdp.send('Runtime.enable');
    await waitFor(cdp, `document.readyState === 'complete' && Boolean(document.querySelector('.topbar'))`, 'app shell', 30000);
    await cdp.evaluate(`(() => {
      window.__k5Errors = [];
      window.addEventListener('error', event => window.__k5Errors.push(String(event.message || event.error)));
      window.addEventListener('unhandledrejection', event => window.__k5Errors.push(String(event.reason?.message || event.reason)));
      return true;
    })()`);

    await step('turn · open active game', async () => {
      await openGame(cdp, 'g-k5-turn');
      const title = await waitFor(cdp, `document.querySelector('.rc-title strong')?.textContent`, 'round title');
      await screenshot(cdp, '01-turn-open.png');
      return { note: title, title };
    });

    await step('turn · move preview', async () => {
      await clickText(cdp, '移动');
      await waitFor(cdp, `document.querySelector('.rc-map')?.classList.contains('mode-move')`, 'move mode');
      const click = await dispatchMapClick(cdp, 33000, 20000);
      await waitFor(cdp, `Boolean(document.querySelector('.rc-preview'))`, 'move preview', 15000);
      const text = await cdp.evaluate(`document.querySelector('.rc-preview').innerText`);
      const shot = await screenshot(cdp, '02-move-preview.png');
      if (!/可执行/.test(text)) throw new Error(`move preview is not legal: ${text}`);
      return { note: text.replace(/\\s+/g, ' ').slice(0, 180), screenshot: shot, click };
    });

    await step('turn · commit move', async () => {
      await clickText(cdp, '确认执行');
      await waitFor(cdp, `!document.querySelector('.rc-preview') && !document.querySelector('.rc-error')`, 'move commit');
      const resources = await cdp.evaluate(`document.querySelector('.rc-resources')?.innerText || ''`);
      const log = await cdp.evaluate(`document.querySelector('.rc-log')?.innerText || ''`);
      const shot = await screenshot(cdp, '03-after-move.png');
      if (!/移动/.test(log)) throw new Error(`combat log did not record the move: ${log}`);
      return { note: resources.replace(/\\s+/g, ' ').slice(0, 180), screenshot: shot, resources, log: log.slice(0, 400) };
    });

    await step('turn · attack target preview', async () => {
      await clickText(cdp, '攻击');
      await waitFor(cdp, `Boolean(document.querySelector('.rc-target'))`, 'attack targets');
      await clickText(cdp, '敌人', '.rc-target.foe');
      await waitFor(cdp, `Boolean(document.querySelector('.rc-preview'))`, 'attack preview');
      const text = await cdp.evaluate(`document.querySelector('.rc-preview').innerText`);
      const shot = await screenshot(cdp, '04-attack-preview.png');
      if (!/可执行/.test(text)) throw new Error(`attack preview is not legal: ${text}`);
      return { note: text.replace(/\\s+/g, ' ').slice(0, 200), screenshot: shot };
    });

    await step('turn · commit attack', async () => {
      await clickText(cdp, '确认执行');
      await waitFor(cdp, `!document.querySelector('.rc-preview')`, 'attack commit');
      const log = await cdp.evaluate(`document.querySelector('.rc-log')?.innerText || ''`);
      const resources = await cdp.evaluate(`document.querySelector('.rc-resources')?.innerText || ''`);
      const shot = await screenshot(cdp, '05-after-attack.png');
      return { note: resources.replace(/\\s+/g, ' ').slice(0, 160), screenshot: shot, log: log.slice(0, 400) };
    });

    await step('turn · end turn reaches autonomous seat', async () => {
      await clickText(cdp, '结束回合');
      await waitFor(cdp, `(() => { const text = document.querySelector('.rc-turn')?.textContent || ''; return text.includes('行动中') && !text.includes('轮到你'); })()`, 'end turn', 15000);
      const turn = await cdp.evaluate(`document.querySelector('.rc-turn')?.textContent || ''`);
      const shot = await screenshot(cdp, '06-after-end-turn.png');
      return { note: turn, screenshot: shot, turn };
    });

    await step('cast · open active game', async () => {
      await openGame(cdp, 'g-k5-cast');
      await screenshot(cdp, '07-cast-open.png');
      return { note: await cdp.evaluate(`document.querySelector('.rc-title strong')?.textContent`) };
    });

    await step('cast · cloud daggers preview and commit', async () => {
      await clickText(cdp, '施法');
      await waitFor(cdp, `Boolean(document.querySelector('.rc-spells'))`, 'cast picker');
      await dispatchMapClick(cdp, 40000, 20000);
      await waitFor(cdp, `Boolean(document.querySelector('.rc-preview'))`, 'cast preview');
      const text = await cdp.evaluate(`document.querySelector('.rc-preview').innerText`);
      const previewShot = await screenshot(cdp, '08-cast-preview.png');
      if (!/可执行/.test(text)) throw new Error(`cast preview is not legal: ${text}`);
      await clickText(cdp, '确认执行');
      await waitFor(cdp, `!document.querySelector('.rc-preview')`, 'cast commit');
      const resources = await cdp.evaluate(`document.querySelector('.rc-resources')?.innerText || ''`);
      const shot = await screenshot(cdp, '09-after-cast.png');
      return { note: resources.replace(/\\s+/g, ' ').slice(0, 180), screenshot: shot, previewScreenshot: previewShot, resources };
    });

    await step('reaction · open paused window', async () => {
      await openGame(cdp, 'g-k5-reaction');
      await waitFor(cdp, `Boolean(document.querySelector('.rc-reaction'))`, 'reaction window');
      const text = await cdp.evaluate(`document.querySelector('.rc-reaction').innerText`);
      const shot = await screenshot(cdp, '10-reaction-window.png');
      return { note: text.replace(/\\s+/g, ' ').slice(0, 220), screenshot: shot, text };
    });

    await step('reaction · decline continues the root action', async () => {
      await clickText(cdp, '拒绝', '.rc-reaction button');
      await waitFor(cdp, `!document.querySelector('.rc-reaction')`, 'reaction close');
      const shot = await screenshot(cdp, '11-after-reaction.png');
      return { note: await cdp.evaluate(`document.querySelector('.rc-turn')?.textContent || ''`), screenshot: shot };
    });

    await step('read gate · generating is visible and cannot be skipped', async () => {
      await openGame(cdp, 'g-k5-readgen');
      await waitFor(cdp, `Boolean(document.querySelector('.rc-gate'))`, 'generating read gate');
      const text = await cdp.evaluate(`document.querySelector('.rc-gate').innerText`);
      const buttons = await cdp.evaluate(`[...document.querySelectorAll('.rc-gate button')].map(button => button.textContent.trim())`);
      const shot = await screenshot(cdp, '12-read-gate-generating.png');
      if (!/生成中/.test(text)) throw new Error(`read gate did not show generating: ${text}`);
      if (buttons.length) throw new Error(`generating gate exposed advance buttons: ${JSON.stringify(buttons)}`);
      return { note: text.replace(/\\s+/g, ' ').slice(0, 220), screenshot: shot, text, buttons };
    });

    await step('read gate · failed narrative is visible', async () => {
      await openGame(cdp, 'g-k5-readfail');
      await waitFor(cdp, `Boolean(document.querySelector('.rc-gate'))`, 'read gate');
      const text = await cdp.evaluate(`document.querySelector('.rc-gate').innerText`);
      const shot = await screenshot(cdp, '13-read-gate-failed.png');
      if (!/生成失败|失败/.test(text)) throw new Error(`read gate did not show failure: ${text}`);
      return { note: text.replace(/\\s+/g, ' ').slice(0, 220), screenshot: shot, text };
    });

    await step('read gate · explicit log-only choice', async () => {
      await clickText(cdp, '本轮只看战斗记录继续', '.rc-gate button');
      await waitFor(cdp, `Boolean([...document.querySelectorAll('.rc-gate button')].find(button => button.textContent.includes('继续下一轮')))`, 'ack button', 15000);
      const text = await cdp.evaluate(`document.querySelector('.rc-gate').innerText`);
      const shot = await screenshot(cdp, '14-log-only-selected.png');
      return { note: text.replace(/\\s+/g, ' ').slice(0, 220), screenshot: shot };
    });

    await step('read gate · continue once to round two', async () => {
      await clickText(cdp, '继续下一轮', '.rc-gate button');
      await waitFor(cdp, `document.querySelector('.rc-title strong')?.textContent?.includes('第 2 回合')`, 'round two', 15000);
      const title = await cdp.evaluate(`document.querySelector('.rc-title strong')?.textContent`);
      const shot = await screenshot(cdp, '15-round-two.png');
      return { note: title, screenshot: shot, title };
    });

    await step('persistence · close and reopen restores round two', async () => {
      // Switch to another game first so the host closes this game and later
      // reopens it from the saved state, not from the in-memory session.
      await openGame(cdp, 'g-k5-turn');
      await openGame(cdp, 'g-k5-readfail');
      await waitFor(cdp, `document.querySelector('.rc-title strong')?.textContent?.includes('第 2 回合')`, 'restored round two', 20000);
      const title = await cdp.evaluate(`document.querySelector('.rc-title strong')?.textContent`);
      const shot = await screenshot(cdp, '16-reopened-round-two.png');
      return { note: title, screenshot: shot, title };
    });

    await step('ended · combat end returns to exploration', async () => {
      await openGame(cdp, 'g-k5-ended', { expectRuntime: false });
      await delay(600);
      const state = await cdp.evaluate(`({
        runtime: Boolean(document.querySelector('.runtime-combat')),
        runtimeError: Boolean(document.querySelector('.runtime-combat-error')),
        composerDisabled: document.querySelector('.composer textarea')?.disabled,
        title: document.querySelector('.hero h1')?.textContent || '',
      })`);
      const shot = await screenshot(cdp, '17-ended-returns-to-exploration.png');
      if (state.runtime || state.runtimeError) throw new Error(`ended combat still shows the runtime panel: ${JSON.stringify(state)}`);
      if (state.composerDisabled) throw new Error('ended combat did not re-enable the exploration composer');
      return { note: `exploration composer enabled · ${state.title}`, screenshot: shot, state };
    });

    await step('legacy · game without runtime record stays on legacy UI', async () => {
      await openGame(cdp, 'g-k5-legacy', { expectRuntime: false });
      await delay(600);
      const state = await cdp.evaluate(`({
        runtime: Boolean(document.querySelector('.runtime-combat')),
        runtimeError: Boolean(document.querySelector('.runtime-combat-error')),
        composerDisabled: document.querySelector('.composer textarea')?.disabled,
        title: document.querySelector('.hero h1')?.textContent || '',
      })`);
      const shot = await screenshot(cdp, '18-legacy-no-runtime.png');
      if (state.runtime || state.runtimeError) throw new Error(`legacy game entered the runtime UI: ${JSON.stringify(state)}`);
      if (state.composerDisabled) throw new Error('legacy game composer is locked');
      return { note: `legacy composer enabled · ${state.title}`, screenshot: shot, state };
    });

    const errors = await cdp.evaluate(`window.__k5Errors || []`);
    const consoleErrors = cdp.events.filter(event => event.method === 'Runtime.consoleAPICalled' && event.params?.type === 'error')
      .map(event => event.params.args?.map(arg => arg.value ?? arg.description).join(' '));
    const report = {
      generated_at: new Date().toISOString(),
      data_dir: options.dataDir,
      cdp_port: options.port,
      prepared: readJson(path.join(options.out, 'prepare-report.json')),
      steps,
      renderer_errors: errors,
      console_errors: consoleErrors,
      screenshots: fs.readdirSync(options.out).filter(name => name.endsWith('.png')).sort().map(name => path.join(options.out, name)),
      model_calls: 0,
      note: 'All combat actions were driven through the visible UI and the real /combat/runtime/* endpoints. No free-form input was submitted.',
    };
    fs.writeFileSync(options.report, JSON.stringify(report, null, 2) + '\n');
    process.stdout.write(`REPORT ${options.report}\n`);
    process.stdout.write(`RENDERER_ERRORS ${JSON.stringify(errors)}\n`);
    if (consoleErrors.length) process.stdout.write(`CONSOLE_ERRORS ${JSON.stringify(consoleErrors)}\n`);
    await cdp.evaluate(`window.host?.app?.quit?.()`).catch(() => {});
    await delay(400);
  } finally {
    cdp.close();
  }
  if (failure) return 1;
  return 0;
}

main().then(code => { process.exitCode = code; }).catch(error => {
  process.stderr.write(`SMOKE FAILED: ${error.message}\n`);
  process.exitCode = 1;
});
