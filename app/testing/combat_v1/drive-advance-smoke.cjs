// T-057 K3-B4 Electron end-to-end driver.
// Drives ONE prepared isolated game from Ada's turn to victory using only the
// visible UI and the public /combat/runtime/* endpoints. It clicks the advance
// button (never sends an actor/action list), declines the player's own reaction
// windows, and verifies the fake narrator's failure -> retry -> prose path.
const fs = require('node:fs');
const path = require('node:path');

const repoDir = path.resolve(__dirname, '../../..');
const options = {
  port: 9231,
  out: path.join(repoDir, 'app', 'evidence', 't057-k5', 'advance'),
  report: path.join(repoDir, 'app', 'evidence', 't057-k5', 'advance-smoke-report.json'),
  dataDir: path.join(repoDir, 'app', '.testdata-t057-k3b4'),
};
for (let i = 0; i < process.argv.length - 2; i += 1) {
  const flag = process.argv[i + 2], value = process.argv[i + 3];
  if (flag === '--port') { options.port = Number(value); i += 1; }
  else if (flag === '--out') { options.out = path.resolve(repoDir, value); i += 1; }
  else if (flag === '--report') { options.report = path.resolve(repoDir, value); i += 1; }
  else if (flag === '--data-dir') { options.dataDir = path.resolve(repoDir, value); i += 1; }
  else throw new Error(`Unknown option: ${flag}`);
}
fs.mkdirSync(options.out, { recursive: true });

const delay = ms => new Promise(resolve => setTimeout(resolve, ms));

async function connect() {
  const deadline = Date.now() + 40000;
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
      const timer = setTimeout(() => { this.pending.delete(id); reject(new Error(`CDP timeout: ${method}`)); }, 20000);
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

async function waitFor(cdp, expression, label, timeout = 20000) {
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

async function openGame(cdp, gameId) {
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
  await waitFor(cdp, `Boolean(document.querySelector('.runtime-combat'))`, `runtime combat for ${gameId}`, 25000);
}

async function mapPoint(cdp, x_u, y_u) {
  return cdp.evaluate(`(() => {
    const svg = document.querySelector('.rc-map');
    const rect = svg.getBoundingClientRect();
    const vb = svg.viewBox.baseVal;
    return { x: rect.left + (${x_u} - vb.x) / vb.width * rect.width,
             y: rect.top + (${y_u} - vb.y) / vb.height * rect.height };
  })()`);
}

async function dispatchMapClick(cdp, x_u, y_u) {
  const point = await mapPoint(cdp, x_u, y_u);
  await cdp.evaluate(`(() => {
    const svg = document.querySelector('.rc-map');
    const event = new MouseEvent('click', { bubbles: true, cancelable: true, clientX: ${point.x}, clientY: ${point.y}, view: window });
    svg.dispatchEvent(event);
    return true;
  })()`);
  return point;
}

async function screenshot(cdp, name) {
  // Let React paint the state that was just read from the DOM; CDP otherwise
  // occasionally returns the previous compositor frame.
  await delay(180);
  const result = await cdp.send('Page.captureScreenshot', { format: 'png', fromSurface: true });
  const filename = path.join(options.out, name);
  fs.writeFileSync(filename, Buffer.from(result.data, 'base64'));
  return filename;
}

async function main() {
  const url = await connect();
  const cdp = new CDP(url);
  const steps = [];
  const windows = [];
  const autoNotes = [];
  let gateProse = '';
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
  const reactionState = () => cdp.evaluate(`(() => {
    const card = document.querySelector('.rc-reaction');
    const advance = [...document.querySelectorAll('.rc-advance button')].find(button => button.textContent.includes('推进') && !button.disabled);
    return { present: Boolean(card), windowId: card?.dataset?.windowId || null,
      text: card?.innerText || '', gate: Boolean(document.querySelector('.rc-gate')), advance: Boolean(advance) };
  })()`);
  const collectAuto = async () => {
    const lines = await cdp.evaluate(`[...document.querySelectorAll('.rc-auto-note .rc-auto-reactions li')].map(node => node.textContent.trim())`);
    for (const line of lines) if (!autoNotes.includes(line)) autoNotes.push(line);
  };

  try {
    await cdp.send('Page.enable');
    await cdp.send('Runtime.enable');
    await waitFor(cdp, `document.readyState === 'complete' && Boolean(document.querySelector('.topbar'))`, 'app shell', 40000);
    await cdp.evaluate(`(() => {
      window.__k3b4Errors = [];
      window.addEventListener('error', event => window.__k3b4Errors.push(String(event.message || event.error)));
      window.addEventListener('unhandledrejection', event => window.__k3b4Errors.push(String(event.reason?.message || event.reason)));
      return true;
    })()`);

    await step('open one isolated runtime game', async () => {
      await openGame(cdp, 'g-k3b4-advance');
      const turn = await waitFor(cdp, `document.querySelector('.rc-turn')?.textContent`, 'turn line');
      const chips = await cdp.evaluate(`[...document.querySelectorAll('.rc-order-chip')].map(node => node.innerText.replace(/\\n/g, ' '))`);
      const shot = await screenshot(cdp, 'advance-01-ada-turn.png');
      if (!/轮到你/.test(turn)) throw new Error(`not the player turn: ${turn}`);
      if (!/你|Ada/.test(chips.join(' ')) || !chips.join(' ').includes('Leon') || !chips.join(' ').includes('僵尸')) {
        throw new Error(`participant names missing: ${JSON.stringify(chips)}`);
      }
      if (!/\d+\/\d+/.test(chips.join(' ')) || !/AC/.test(chips.join(' '))) throw new Error(`participant numbers missing: ${JSON.stringify(chips)}`);
      return { note: turn, turn, chips, screenshot: shot };
    });

    await step('Ada moves with a server preview (readable feet)', async () => {
      await clickText(cdp, '移动', '.rc-actions button');
      await waitFor(cdp, `document.querySelector('.rc-map')?.classList.contains('mode-move')`, 'move mode');
      await dispatchMapClick(cdp, 30000, 20000);
      await waitFor(cdp, `Boolean(document.querySelector('.rc-preview'))`, 'move preview');
      const text = await cdp.evaluate(`document.querySelector('.rc-preview').innerText`);
      const shot = await screenshot(cdp, 'advance-02-move-preview.png');
      if (!/可执行/.test(text)) throw new Error(`move preview is not legal: ${text}`);
      if (!/尺/.test(text) || /移动 ×\d+/.test(text)) throw new Error(`movement cost is not player-readable: ${text}`);
      await clickText(cdp, '确认执行', '.rc-preview button');
      await waitFor(cdp, `!document.querySelector('.rc-preview')`, 'move commit');
      return { note: text.replace(/\s+/g, ' ').slice(0, 180), screenshot: shot, text };
    });

    await step('end player turn exposes only the advance intent', async () => {
      await clickText(cdp, '结束回合', '.rc-actions button');
      await waitFor(cdp, `Boolean([...document.querySelectorAll('.rc-advance button')].find(button => button.textContent.includes('推进') && !button.disabled))`, 'advance button');
      const state = await cdp.evaluate(`({
        actions: Boolean(document.querySelector('.rc-actions')),
        targets: Boolean(document.querySelector('.rc-targets')),
        advance: document.querySelector('.rc-advance')?.innerText || '',
        turn: document.querySelector('.rc-turn')?.textContent || '',
      })`);
      const shot = await screenshot(cdp, 'advance-03-autonomous-turn.png');
      if (state.actions || state.targets) throw new Error('ally action controls are still exposed');
      return { note: state.turn, screenshot: shot, state };
    });

    await step('advance reaches the player reaction with name/effect/cost', async () => {
      await clickText(cdp, '推进', '.rc-advance button');
      await waitFor(cdp, `Boolean(document.querySelector('.rc-reaction'))`, 'player reaction window');
      const text = await cdp.evaluate(`document.querySelector('.rc-reaction').innerText`);
      const shot = await screenshot(cdp, 'advance-04-player-reaction.png');
      if (!/锋锐言辞/.test(text)) throw new Error(`reaction name missing: ${text}`);
      if (!/削减|伤害|命中/.test(text)) throw new Error(`reaction effect summary missing: ${text}`);
      if (!/反应|激励/.test(text)) throw new Error(`reaction cost missing: ${text}`);
      windows.push(text);
      return { note: text.replace(/\s+/g, ' ').slice(0, 240), screenshot: shot, text };
    });

    await step('reactions and advance until the round gate', async () => {
      for (let index = 0; index < 16; index += 1) {
        await collectAuto();
        const state = await reactionState();
        if (state.gate) {
          const shot = await screenshot(cdp, 'advance-05-round-gate.png');
          return { note: `windows=${windows.length} auto=${autoNotes.length}`, screenshot: shot, windows: windows.length, auto: autoNotes };
        }
        if (state.present) {
          windows.push(state.text);
          const shot = await screenshot(cdp, `advance-reaction-${windows.length}.png`);
          await clickText(cdp, '拒绝', '.rc-reaction button');
          await waitFor(cdp, `(() => {
            const card = document.querySelector('.rc-reaction');
            return !card || card.dataset.windowId !== ${JSON.stringify(state.windowId)};
          })()`, 'reaction window change', 20000);
          await delay(150);
          continue;
        }
        if (state.advance) {
          await clickText(cdp, '推进', '.rc-advance button');
          await waitFor(cdp, `(() => {
            const card = document.querySelector('.rc-reaction');
            const gate = document.querySelector('.rc-gate');
            const advance = [...document.querySelectorAll('.rc-advance button')].find(button => button.textContent.includes('推进') && !button.disabled);
            return Boolean(card || gate || advance);
          })()`, 'advance result', 25000);
          await delay(150);
          continue;
        }
        await delay(200);
      }
      throw new Error('advance loop did not reach the round read gate');
    });

    await step('autonomous Leon reaction is visible to the player', async () => {
      await collectAuto();
      await waitFor(cdp, `Boolean(document.querySelector('.rc-gate'))`, 'round gate');
      const shot = await screenshot(cdp, 'advance-06-auto-reaction-and-gate.png');
      if (!autoNotes.some(line => line.includes('Leon') && line.includes('诡谲闪避'))) {
        throw new Error(`Leon automatic reaction note missing: ${JSON.stringify(autoNotes)}`);
      }
      return { note: autoNotes.join(' | '), screenshot: shot, auto: autoNotes, windows };
    });

    await step('narrative failure offers retry; retry shows the prose', async () => {
      await waitFor(cdp, `Boolean(document.querySelector('.rc-gate.narrative_failed'))`, 'narrative failure', 20000);
      const failed = await cdp.evaluate(`document.querySelector('.rc-gate').innerText`);
      const failedButtons = await cdp.evaluate(`[...document.querySelectorAll('.rc-gate button')].map(button => button.textContent.trim())`);
      const failedShot = await screenshot(cdp, 'advance-07-narrative-failed.png');
      if (!/失败/.test(failed)) throw new Error(`failure is not visible: ${failed}`);
      if (failedButtons.includes('继续下一轮')) throw new Error('failed narrative still exposed continue');
      if (!failedButtons.includes('重试正文')) throw new Error(`retry button missing: ${JSON.stringify(failedButtons)}`);
      await clickText(cdp, '重试正文', '.rc-gate button');
      await waitFor(cdp, `Boolean(document.querySelector('.rc-prose'))`, 'round prose', 25000);
      gateProse = await cdp.evaluate(`document.querySelector('.rc-prose').innerText`);
      const proseShot = await screenshot(cdp, 'advance-08-narrative-ready.png');
      if (!gateProse.includes('潮声')) throw new Error(`prose is not the fake narrator output: ${gateProse}`);
      const buttons = await cdp.evaluate(`[...document.querySelectorAll('.rc-gate button')].map(button => button.textContent.trim())`);
      if (!buttons.includes('继续下一轮')) throw new Error(`continue button missing after prose: ${JSON.stringify(buttons)}`);
      return { note: gateProse.replace(/\s+/g, ' ').slice(0, 180), failed: failedShot, screenshot: proseShot, prose: gateProse };
    });

    await step('explicit continue enters round two', async () => {
      await clickText(cdp, '继续下一轮', '.rc-gate button');
      await waitFor(cdp, `document.querySelector('.rc-title strong')?.textContent?.includes('第 2 回合')`, 'round two', 20000);
      const title = await cdp.evaluate(`document.querySelector('.rc-title strong')?.textContent`);
      const journal = await cdp.evaluate(`document.querySelector('.journal-scroll')?.innerText || ''`);
      const shot = await screenshot(cdp, 'advance-09-round-two.png');
      if (!journal.includes('潮声')) throw new Error('the fake narration is not visible in the journal');
      return { note: title, screenshot: shot, title };
    });

    await step('round two: player move then killing blow ends combat', async () => {
      await clickText(cdp, '移动', '.rc-actions button');
      await waitFor(cdp, `document.querySelector('.rc-map')?.classList.contains('mode-move')`, 'move mode');
      await dispatchMapClick(cdp, 35000, 20000);
      await waitFor(cdp, `Boolean(document.querySelector('.rc-preview'))`, 'round-two move preview');
      const moveText = await cdp.evaluate(`document.querySelector('.rc-preview').innerText`);
      if (!/可执行/.test(moveText)) throw new Error(`round-two move preview is not legal: ${moveText}`);
      await clickText(cdp, '确认执行', '.rc-preview button');
      await waitFor(cdp, `!document.querySelector('.rc-preview')`, 'round-two move commit');
      await clickText(cdp, '攻击', '.rc-actions button');
      await waitFor(cdp, `Boolean(document.querySelector('.rc-target.foe'))`, 'foe target');
      await clickText(cdp, '僵尸', '.rc-target.foe');
      await waitFor(cdp, `Boolean(document.querySelector('.rc-preview'))`, 'attack preview');
      const attackText = await cdp.evaluate(`document.querySelector('.rc-preview').innerText`);
      const attackShot = await screenshot(cdp, 'advance-10-killing-blow-preview.png');
      if (!/可执行/.test(attackText)) throw new Error(`attack preview is not legal: ${attackText}`);
      await clickText(cdp, '确认执行', '.rc-preview button');
      await waitFor(cdp, `!document.querySelector('.runtime-combat')`, 'combat panel closed', 25000);
      await waitFor(cdp, `Boolean(document.querySelector('.composer textarea:not(:disabled)'))`, 'exploration composer');
      const state = await cdp.evaluate(`({
        runtime: Boolean(document.querySelector('.runtime-combat')),
        composerDisabled: document.querySelector('.composer textarea')?.disabled,
        title: document.querySelector('.hero h1')?.textContent || '',
      })`);
      const shot = await screenshot(cdp, 'advance-11-victory-returned-to-exploration.png');
      return { note: state.title, screenshot: shot, attackScreenshot: attackShot, state };
    });

    const errors = await cdp.evaluate(`window.__k3b4Errors || []`);
    const consoleErrors = cdp.events.filter(event => event.method === 'Runtime.consoleAPICalled' && event.params?.type === 'error')
      .map(event => event.params.args?.map(arg => arg.value ?? arg.description).join(' '));
    const report = {
      generated_at: new Date().toISOString(),
      data_dir: options.dataDir,
      cdp_port: options.port,
      game_id: 'g-k3b4-advance',
      steps,
      player_reaction_windows: windows,
      autonomous_reactions: autoNotes,
      gate_prose: gateProse,
      renderer_errors: errors,
      console_errors: consoleErrors,
      screenshots: fs.readdirSync(options.out).filter(name => name.endsWith('.png')).sort()
        .map(name => path.join(options.out, name)),
      model_calls: 0,
      note: 'One isolated game; all combat progress came from visible UI clicks and /combat/runtime/*; the fake narrator is a fixture, not a model.',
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
  process.stderr.write(`ADVANCE SMOKE FAILED: ${error.message}\n`);
  process.exitCode = 1;
});
