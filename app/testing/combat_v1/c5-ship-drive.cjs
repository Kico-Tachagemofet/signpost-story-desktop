// Real Electron input only: no DOM writes, direct IPC, or mechanical HTTP calls.
// DOM and the UI's own network DTOs are read for evidence. Run play, restart the
// same launcher with --reopen, then run --phase reopen to check persistence.
const fs = require('node:fs');
const path = require('node:path');
const crypto = require('node:crypto');
const { isDeepStrictEqual } = require('node:util');
const repoDir = path.resolve(__dirname, '../../..');
const options = { phase: 'play' };
for (let index = 2; index < process.argv.length; index += 1) {
  if (process.argv[index] === '--run-id') options.runId = process.argv[++index];
  else if (process.argv[index] === '--phase') options.phase = process.argv[++index];
  else throw new Error(`Unknown option: ${process.argv[index]}`);
}
if (!/^c5-ship-[a-zA-Z0-9_-]+$/.test(options.runId || '') || !['play', 'reopen'].includes(options.phase)) throw new Error('Provide a c5-ship run-id and play/reopen phase');
const evidenceDir = path.join(repoDir, 'app/evidence/t057-c5-ship', options.runId);
const run = JSON.parse(fs.readFileSync(path.join(evidenceDir, 'run.json'), 'utf8'));
if (path.resolve(run.data_dir) !== path.join(repoDir, 'app', `.testdata-${options.runId}`) || run.host_entry !== 'app/testing/combat_v1/c5-ship-host.py') throw new Error('Unexpected run identity');
const shotsDir = path.join(evidenceDir, options.phase);
fs.mkdirSync(shotsDir, { recursive: true });
const gameDir = path.join(run.data_dir, 'games/g-c5-surveyed-ship');
const statePath = path.join(gameDir, 'engine_state.json');
const hash = filename => crypto.createHash('sha256').update(fs.readFileSync(filename)).digest('hex');
const delay = ms => new Promise(resolve => setTimeout(resolve, ms));
const assert = (condition, message) => { if (!condition) throw new Error(message); };
const equal = isDeepStrictEqual;
async function debuggerUrl() {
  const deadline = Date.now() + 40000;
  while (Date.now() < deadline) {
    try {
      const targets = await (await fetch(`http://127.0.0.1:${run.cdp_port}/json/list`, { signal: AbortSignal.timeout(2000) })).json();
      const target = targets.find(item => item.type === 'page' && item.url.startsWith('app://grimoire'));
      if (target) return target.webSocketDebuggerUrl;
    } catch { /* app is starting */ }
    await delay(250);
  }
  throw new Error('Isolated app did not expose its local page');
}
class CDP {
  constructor(url) {
    this.id = 0; this.pending = new Map(); this.events = []; this.traffic = []; this.requests = new Map(); this.bodyTasks = new Set();
    this.socket = new WebSocket(url);
    this.ready = new Promise((resolve, reject) => { this.socket.addEventListener('open', resolve, { once: true }); this.socket.addEventListener('error', reject, { once: true }); });
    this.socket.addEventListener('message', event => {
      const item = JSON.parse(event.data);
      if (item.id && this.pending.has(item.id)) {
        const pending = this.pending.get(item.id); this.pending.delete(item.id);
        if (item.error) pending.reject(new Error(item.error.message)); else pending.resolve(item.result);
      } else if (item.method) {
        this.events.push(item);
        if (item.method === 'Network.requestWillBeSent') {
          const request = item.params.request, route = new URL(request.url).pathname;
          if (/^\/combat\/runtime\//.test(route) || /^\/game\/(open|close)$/.test(route)) {
            let body = null; try { body = JSON.parse(request.postData || 'null'); } catch { /* evidence */ }
            const record = { request_id: item.params.requestId, route, method: request.method, request: body, started_monotonic: item.params.timestamp };
            this.requests.set(item.params.requestId, record); this.traffic.push(record);
          }
        }
        if (item.method === 'Network.responseReceived' && this.requests.has(item.params.requestId)) {
          const record = this.requests.get(item.params.requestId);
          record.status = item.params.response.status;
          record.response_ms = Math.round((item.params.timestamp - record.started_monotonic) * 1000);
        }
        if (item.method === 'Network.loadingFinished' && this.requests.has(item.params.requestId)) {
          const record = this.requests.get(item.params.requestId);
          record.complete_ms = Math.round((item.params.timestamp - record.started_monotonic) * 1000);
          const task = this.send('Network.getResponseBody', { requestId: item.params.requestId }).then(result => {
            const raw = result.base64Encoded ? Buffer.from(result.body, 'base64').toString('utf8') : result.body;
            try { record.response = JSON.parse(raw); } catch { record.response_text = raw.slice(0, 1000); }
          }).catch(error => { record.capture_error = error.message; }).finally(() => this.bodyTasks.delete(task));
          this.bodyTasks.add(task);
        }
      }
    });
  }
  async send(method, params = {}) {
    await this.ready;
    const id = ++this.id;
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => { this.pending.delete(id); reject(new Error(`CDP timeout ${method}`)); }, 20000);
      this.pending.set(id, { resolve: value => { clearTimeout(timer); resolve(value); }, reject: error => { clearTimeout(timer); reject(error); } });
      this.socket.send(JSON.stringify({ id, method, params }));
    });
  }
  async read(expression) {
    const value = await this.send('Runtime.evaluate', { expression, returnByValue: true });
    if (value.exceptionDetails) throw new Error(value.exceptionDetails.exception?.description || value.exceptionDetails.text);
    return value.result?.value;
  }
  async settle() { await Promise.all([...this.bodyTasks]); }
  close() { this.socket.close(); }
}
async function waitFor(cdp, expression, label, timeout = 120000) {
  const deadline = Date.now() + timeout;
  while (Date.now() < deadline) { const found = await cdp.read(expression); if (found) return found; await delay(130); }
  throw new Error(`Timed out: ${label}`);
}
async function mouse(cdp, x, y) {
  await cdp.send('Input.dispatchMouseEvent', { type: 'mouseMoved', x, y });
  await cdp.send('Input.dispatchMouseEvent', { type: 'mousePressed', button: 'left', clickCount: 1, x, y });
  await cdp.send('Input.dispatchMouseEvent', { type: 'mouseReleased', button: 'left', clickCount: 1, x, y });
  await delay(160);
}
async function key(cdp, value, code = value, keyCode = 0) {
  const event = { key: value, code, windowsVirtualKeyCode: keyCode, nativeVirtualKeyCode: keyCode };
  await cdp.send('Input.dispatchKeyEvent', { type: 'keyDown', ...event });
  await cdp.send('Input.dispatchKeyEvent', { type: 'keyUp', ...event });
}
async function click(cdp, selector, text = null) {
  for (let tries = 0; tries < 10; tries += 1) {
    const info = await cdp.read(`(() => {
      const target = [...document.querySelectorAll(${JSON.stringify(selector)})].find(node => !node.disabled && (${JSON.stringify(text)} === null || node.textContent.trim() === ${JSON.stringify(text)}));
      if (!target) return { found: false };
      const rect = target.getBoundingClientRect(), x = rect.left + rect.width / 2, y = rect.top + rect.height / 2;
      const hit = document.elementFromPoint(x, y);
      let parent = target.parentElement;
      while (parent && !['auto','scroll'].includes(getComputedStyle(parent).overflowY)) parent = parent.parentElement;
      const scroll = (parent || document.documentElement).getBoundingClientRect();
      return { found: true, x, y, visible: rect.width > 0 && rect.height > 0 && Boolean(hit && (hit === target || target.contains(hit))),
        scrollX: scroll.left + scroll.width * .7, scrollY: Math.max(20, Math.min(innerHeight - 20, scroll.top + scroll.height / 2)),
        delta: y > scroll.bottom ? 220 : -220 };
    })()`);
    if (!info.found) throw new Error(`No enabled visible control ${selector}: ${text}`);
    if (info.visible) { await mouse(cdp, info.x, info.y); return info; }
    await cdp.send('Input.dispatchMouseEvent', { type: 'mouseWheel', x: info.scrollX, y: info.scrollY, deltaX: 0, deltaY: info.delta });
    await delay(180);
  }
  throw new Error(`Control could not be brought into view: ${selector}: ${text}`);
}
async function layer(cdp, id) {
  const values = await cdp.read(`[...document.querySelector('select[aria-label="选择地图楼层"]').options].map(option => option.value)`);
  const index = values.indexOf(id); assert(index >= 0, `Missing layer ${id}`);
  await click(cdp, 'select[aria-label="选择地图楼层"]');
  await key(cdp, 'Home', 'Home', 36);
  for (let count = 0; count < index; count += 1) await key(cdp, 'ArrowDown', 'ArrowDown', 40);
  await key(cdp, 'Enter', 'Enter', 13);
  await waitFor(cdp, `document.querySelector('select[aria-label="选择地图楼层"]')?.value === ${JSON.stringify(id)}`, `layer ${id}`);
  await delay(180);
}
async function mapClick(cdp, x_u, y_u) {
  const point = await cdp.read(`(() => { const svg = document.querySelector('.rc-map'), rect = svg.getBoundingClientRect(), box = svg.viewBox.baseVal;
    return { x: rect.left + (${x_u} - box.x) / box.width * rect.width, y: rect.top + (${y_u} - box.y) / box.height * rect.height }; })()`);
  await mouse(cdp, point.x, point.y);
}
async function shot(cdp, name) {
  await cdp.send('Page.bringToFront');
  await delay(220);
  const result = await cdp.send('Page.captureScreenshot', { format: 'png', fromSurface: false });
  const filename = path.join(shotsDir, `${name}.png`); fs.writeFileSync(filename, Buffer.from(result.data, 'base64')); return filename;
}
async function last(cdp, route) {
  await delay(100); await cdp.settle();
  return cdp.traffic.findLast(record => record.route === route && record.response);
}
async function dom(cdp) {
  return cdp.read(`({ title: document.querySelector('.rc-title')?.innerText, layer: document.querySelector('select[aria-label="选择地图楼层"]')?.value,
    preview: document.querySelector('.rc-preview')?.innerText, resources: document.querySelector('.rc-resources')?.innerText,
    paths: [...document.querySelectorAll('.rc-preview-path')].map(node => node.getAttribute('d')),
    transitions: [...document.querySelectorAll('.rc-layer-transition title')].map(node => node.textContent),
    areas: [...document.querySelectorAll('.rc-area')].map(node => ({ class: node.getAttribute('class'), shape: node.dataset.areaShape,
      cx: node.getAttribute('cx'), cy: node.getAttribute('cy'), r: node.getAttribute('r'), title: node.textContent })),
    player: (() => { const circle = document.querySelector('.rc-token.player .rc-token-body'); return circle ? { x_u: Number(circle.getAttribute('cx')), y_u: Number(circle.getAttribute('cy')) } : null; })() })`);
}
function ownPosition(state) {
  const runtime = state.combat_runtime.state;
  // The saved combat participants define control; names and turn order do not.
  const id = runtime.combat.participants.find(actor => actor.controller === 'player')?.entity_id;
  return runtime.scene.entities.find(entity => entity.entity_id === id)?.position;
}
function checkLayerPath(visible, preview, layerId) {
  const segments = preview.path.segments;
  const sameLayer = segments.filter(part => part.start.layer_id === layerId && part.end.layer_id === layerId);
  const expected = sameLayer.map(part => `M${part.start.x_u},${part.start.y_u} L${part.end.x_u},${part.end.y_u}`);
  assert(equal(visible.paths, expected), `Visible ${layerId} path differs from same-layer server segments`);
  const transitions = segments.filter(part => (part.start.layer_id === layerId) !== (part.end.layer_id === layerId));
  assert(visible.transitions.length === transitions.length, `Visible ${layerId} connector count differs from server crossings`);
}
async function main() {
  const cdp = new CDP(await debuggerUrl());
  const report = { ...run, phase: options.phase, generated_at: new Date().toISOString(), steps: [],
    screenshot_strategy: 'Page.captureScreenshot fromSurface:false; intermediate floor changes use DOM evidence; no surface retry delay' };
  const step = async (name, action) => {
    const started = Date.now();
    try { const detail = await action(); report.steps.push({ name, ok: true, ms: Date.now() - started, ...detail }); process.stdout.write(`OK ${name}\n`); }
    catch (error) { report.steps.push({ name, ok: false, ms: Date.now() - started, error: error.message, screenshot: await shot(cdp, 'failure').catch(() => null) }); throw error; }
  };
  try {
    await cdp.send('Page.enable'); await cdp.send('Runtime.enable'); await cdp.send('Network.enable', { maxTotalBufferSize: 20000000, maxResourceBufferSize: 5000000 });
    await cdp.send('Page.bringToFront');
    await waitFor(cdp, `document.readyState === 'complete' && Boolean(document.querySelector('.topbar'))`, 'app ready');
    await step('open the prepared surveyed ship from the visible game list', async () => {
      if (!await cdp.read(`Boolean(document.querySelector('.game-row'))`)) await click(cdp, '.app-footer button', '新游戏 / 继续');
      await waitFor(cdp, `Boolean([...document.querySelectorAll('.game-row')].find(row => row.textContent.includes('g-c5-surveyed-ship')))`, 'prepared game row');
      await click(cdp, '.game-row button', '继续');
      await waitFor(cdp, `Boolean(document.querySelector('.runtime-combat select[aria-label="选择地图楼层"]'))`, 'runtime map');
      const info = await dom(cdp); assert(info.title.includes('已勘查'), 'Training title missing');
      return { dom: info, screenshot: await shot(cdp, '01-open') };
    });
    if (options.phase === 'play') {
      await step('switch the actual hold, lower and main deck through the selector', async () => {
        const layers = await cdp.read(`[...document.querySelector('select[aria-label="选择地图楼层"]').options].map(option => ({ id: option.value, label: option.textContent }))`);
        assert(!layers.some(item => item.id.startsWith('ceiling')), 'Ceiling is selectable');
        const visibleLayers = [];
        for (const id of ['hold', 'lower', 'main']) { await layer(cdp, id); visibleLayers.push(await dom(cdp)); }
        return { layers, visible_layers: visibleLayers };
      });
      let quotedMove;
      await step('main deck move preview is read-only, priced and split across real layers', async () => {
        const before = hash(statePath);
        await click(cdp, '.rc-actions button', '移动'); await mapClick(cdp, 33098, 14525);
        await waitFor(cdp, `Boolean(document.querySelector('.rc-preview'))`, 'move preview');
        quotedMove = (await last(cdp, '/combat/runtime/preview')).response;
        assert(quotedMove.preview.legal, `Illegal move: ${JSON.stringify(quotedMove.preview.reasons)}`);
        assert(quotedMove.resolved_command.destination.layer_id === 'main' && quotedMove.resolved_command.destination.z_u === 8000, 'Host did not resolve upper support');
        const main = await dom(cdp);
        assert(main.preview.includes('费用') && main.preview.includes('路径费用'), 'Visible path cost missing');
        assert(main.transitions.length > 0, 'Main deck lacks cross-layer connection marker');
        checkLayerPath(main, quotedMove.preview, 'main');
        const mainShot = await shot(cdp, '03-move-preview-main');
        await layer(cdp, 'lower'); const lower = await dom(cdp);
        assert(lower.paths.length > 0 && lower.transitions.length > 0, 'Lower deck path or connector missing');
        checkLayerPath(lower, quotedMove.preview, 'lower');
        const lowerShot = await shot(cdp, '04-move-preview-lower');
        assert(hash(statePath) === before, 'Preview or layer switching changed saved gameplay');
        await layer(cdp, 'main');
        return { main, lower, preview: quotedMove.preview, resolved_command: quotedMove.resolved_command, state_unchanged: true, screenshots: [mainShot, lowerShot] };
      });
      await step('visible confirm submits the exact quoted move and reaches main deck', async () => {
        await click(cdp, '.rc-preview button', '确认执行');
        await waitFor(cdp, `!document.querySelector('.rc-preview')`, 'move commit');
        const committed = await last(cdp, '/combat/runtime/commit');
        assert(committed, `Move response was not received: ${await cdp.read(`document.querySelector('.rc-error')?.innerText || 'no visible error'`)}`);
        assert(equal(committed.request.command, quotedMove.resolved_command), 'UI changed resolved move before commit');
        assert(committed.request.expected_revision === quotedMove.runtime_revision, 'UI did not carry quoted runtime revision');
        assert(committed.response.ok, 'Move was rejected');
        const state = JSON.parse(fs.readFileSync(statePath, 'utf8'));
        const player = ownPosition(state); assert(equal(player, quotedMove.resolved_command.destination), 'Persisted support differs from preview');
        const visible = await dom(cdp); assert(visible.player && visible.player.x_u === player.x_u && visible.player.y_u === player.y_u, 'Player token does not match landed position');
        return { position: player, dom: visible, screenshot: await shot(cdp, '05-move-committed') };
      });
      let quotedArea;
      await step('cloud of daggers shows its real area before spending resources', async () => {
        const before = hash(statePath), point = quotedMove.resolved_command.destination;
        await click(cdp, '.rc-actions button', '施法');
        await waitFor(cdp, `document.querySelector('.rc-spell strong')?.textContent === '匕首之云'`, 'cloud spell');
        await mapClick(cdp, point.x_u, point.y_u);
        await waitFor(cdp, `Boolean(document.querySelector('.rc-preview'))`, 'spell preview');
        quotedArea = (await last(cdp, '/combat/runtime/preview')).response;
        assert(quotedArea.preview.legal, `Illegal cast: ${JSON.stringify(quotedArea.preview.reasons)}`);
        const area = quotedArea.preview.area, visible = await dom(cdp), circle = visible.areas.find(item => item.class.includes('preview'));
        assert(area.radius_u === 7000 && area.z_min_u === 8000, 'Unexpected installed spell area');
        assert(circle && Number(circle.r) === area.radius_u && Number(circle.cx) === area.center.x_u && Number(circle.cy) === area.center.y_u, 'Visible shape is not the supplied area');
        assert(hash(statePath) === before, 'Spell preview spent or changed saved gameplay');
        return { area, resolved_command: quotedArea.resolved_command, dom: visible, state_unchanged: true, screenshot: await shot(cdp, '06-area-preview') };
      });
      await step('visible confirm persists the quoted region, then ordinary reaction choices finish', async () => {
        await click(cdp, '.rc-preview button', '确认执行'); await waitFor(cdp, `!document.querySelector('.rc-preview')`, 'spell commit');
        const committed = await last(cdp, '/combat/runtime/commit');
        assert(committed, `Spell response was not received: ${await cdp.read(`document.querySelector('.rc-error')?.innerText || 'no visible error'`)}`);
        assert(equal(committed.request.command, quotedArea.resolved_command) && committed.request.expected_revision === quotedArea.runtime_revision, 'Spell commit changed quotation');
        assert(committed.response.ok, 'Spell was rejected');
        for (let index = 0; index < 6; index += 1) {
          const window = await cdp.read(`document.querySelector('.rc-reaction')?.dataset.windowId || null`);
          if (!window) break;
          await shot(cdp, `07-reaction-${index + 1}`); await click(cdp, '.rc-reaction button', '拒绝');
          await waitFor(cdp, `document.querySelector('.rc-reaction')?.dataset.windowId !== ${JSON.stringify(window)}`, 'reaction finish');
        }
        const state = JSON.parse(fs.readFileSync(statePath, 'utf8'));
        assert(state.combat_runtime.state.scene.regions.some(region => equal(region.area, quotedArea.preview.area)), 'Persisted region differs from quote');
        const saved = { position: ownPosition(state), area: quotedArea.preview.area, runtime_revision: state.combat_runtime.state.revision, state_sha256: hash(statePath) };
        fs.writeFileSync(path.join(evidenceDir, 'reopen-expected.json'), JSON.stringify(saved, null, 2) + '\n');
        const visible = await dom(cdp); assert(visible.areas.some(item => item.class.includes('known')), 'Committed known region is absent from map');
        return { saved, dom: visible, screenshot: await shot(cdp, '08-area-committed') };
      });
    } else {
      await step('restarted app restores the same player support and spell area', async () => {
        const expected = JSON.parse(fs.readFileSync(path.join(evidenceDir, 'reopen-expected.json'), 'utf8'));
        const state = JSON.parse(fs.readFileSync(statePath, 'utf8'));
        assert(equal(ownPosition(state), expected.position), 'Restart lost exact position or support');
        assert(state.combat_runtime.state.scene.regions.some(region => equal(region.area, expected.area)), 'Restart lost spell region');
        const visible = await dom(cdp), circle = visible.areas.find(item => item.class.includes('known') && Number(item.r) === expected.area.radius_u && Number(item.cx) === expected.area.center.x_u && Number(item.cy) === expected.area.center.y_u);
        assert(visible.layer === 'main' && visible.player.x_u === expected.position.x_u && visible.player.y_u === expected.position.y_u, 'Reopened player token not on saved main deck');
        assert(circle && Number(circle.r) === expected.area.radius_u && Number(circle.cx) === expected.area.center.x_u && Number(circle.cy) === expected.area.center.y_u, 'Reopened known region mismatches saved area');
        const view = (await last(cdp, '/combat/runtime/view')).response.view;
        assert(view.knowledge.region_observations.some(region => equal(region.last_known_state.area, expected.area)), 'Player view lost area observation');
        return { expected, dom: visible, screenshot: await shot(cdp, '02-restored-position-and-area') };
      });
    }
    await step('no external model call, renderer error or formal hub change', async () => {
      const events = fs.readFileSync(path.join(gameDir, 'events.jsonl'), 'utf8').trim().split(/\r?\n/).map(line => JSON.parse(line));
      const calls = events.filter(event => event.type === 'model.call_recorded');
      assert(calls.length === 0, 'This movement/cast flow unexpectedly invoked narration');
      assert(hash(path.join(repoDir, 'dnd_hub.json')) === run.formal_hub_sha256, 'Formal hub changed');
      const errors = cdp.events.filter(event => event.method === 'Runtime.exceptionThrown' || event.method === 'Runtime.consoleAPICalled' && event.params.type === 'error');
      assert(errors.length === 0, 'Renderer or console error captured');
      return { model_calls: calls.length, external_model_calls: 0, renderer_errors: errors, formal_hub_unchanged: true };
    });
    report.status = 'passed';
  } catch (error) { report.status = 'failed'; report.error = error.stack || error.message; process.exitCode = 1; }
  finally {
    await cdp.settle(); report.traffic = cdp.traffic; report.screenshot_retries = cdp.screenshotRetries || [];
    report.renderer_errors = cdp.events.filter(event => event.method === 'Runtime.exceptionThrown' || event.method === 'Runtime.consoleAPICalled' && event.params.type === 'error');
    report.passed = report.steps.filter(item => item.ok).length; report.total = report.steps.length;
    const output = path.join(evidenceDir, `${options.phase}-report.json`);
    fs.writeFileSync(output, JSON.stringify(report, null, 2) + '\n');
    process.stdout.write(`C5_SHIP_REPORT ${output}\n`);
    cdp.close();
  }
}
main().catch(error => { process.stderr.write(`${error.stack || error.message}\n`); process.exitCode = 1; });
