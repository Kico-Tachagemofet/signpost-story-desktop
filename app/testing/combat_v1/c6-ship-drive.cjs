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
if (!/^c6-ship-[a-zA-Z0-9_-]+$/.test(options.runId || '') || !['play', 'resume', 'normal', 'reopen', 'eye'].includes(options.phase)) throw new Error('Provide a c6-ship run-id and play/resume/normal/reopen/eye phase');
const evidenceDir = path.join(repoDir, 'app/evidence/t057-c6-ship', options.runId);
const run = JSON.parse(fs.readFileSync(path.join(evidenceDir, 'run.json'), 'utf8'));
if (path.resolve(run.data_dir) !== path.join(repoDir, 'app', `.testdata-${options.runId}`) || !['app/testing/combat_v1/c6-ship-host.py','app/testing/combat_v1/c6-ship-fault-host.py'].includes(run.host_entry)) throw new Error('Unexpected run identity');
const shotsDir = path.join(evidenceDir, options.phase);
fs.mkdirSync(shotsDir, { recursive: true });
const gameDir = path.join(run.data_dir, 'games/g-c6-layered-ship');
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
            const record = { request_id: item.params.requestId, route, query: new URL(request.url).search, method: request.method, request: body, started_monotonic: item.params.timestamp };
            this.requests.set(item.params.requestId, record); this.traffic.push(record);
          }
        }
        if (item.method === 'Network.responseReceived' && this.requests.has(item.params.requestId)) {
          const record = this.requests.get(item.params.requestId);
          record.status = item.params.response.status;
          record.response_ms = Math.round((item.params.timestamp - record.started_monotonic) * 1000);
        }
        if (item.method === 'Network.loadingFailed' && this.requests.has(item.params.requestId)) {
          Object.assign(this.requests.get(item.params.requestId), { loading_failed: item.params.errorText, cancelled: item.params.canceled });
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
    if (!info.found) { if (tries < 9) { await delay(180); continue; } throw new Error(`No enabled visible control ${selector}: ${text}`); }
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
async function waitTraffic(cdp, predicate, label, timeout = 20000) {
  const deadline = Date.now() + timeout;
  while (Date.now() < deadline) {
    await cdp.settle(); const found = cdp.traffic.findLast(predicate); if (found) return found;
    await delay(100);
  }
  throw new Error(`Timed out waiting for UI traffic: ${label}`);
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

async function openGame(cdp, gameId) {
  const trafficStart = cdp.traffic.length;
  if (!await cdp.read(`Boolean(document.querySelector('.game-row'))`)) await click(cdp, '.app-footer button', '新游戏 / 继续');
  await waitFor(cdp, `Boolean([...document.querySelectorAll('.game-row')].find(row => row.textContent.includes(${JSON.stringify(gameId)})))`, 'prepared game row');
  const point = await cdp.read(`(() => { const row = [...document.querySelectorAll('.game-row')].find(node => node.textContent.includes(${JSON.stringify(gameId)}));
    const button = [...row.querySelectorAll('button')].find(node => node.textContent.trim() === '继续'); const r = button.getBoundingClientRect(); return {x:r.left+r.width/2,y:r.top+r.height/2}; })()`);
  await mouse(cdp, point.x, point.y);
  await waitFor(cdp, `Boolean(document.querySelector('.runtime-combat select[aria-label="选择地图楼层"]'))`, 'runtime map');
  const current = await waitTraffic(cdp, (record, index) => index >= trafficStart && record.route === '/combat/runtime/view'
    && record.response?.view?.scope?.game_id === gameId, `current view for ${gameId}`);
  await waitFor(cdp, `document.querySelector('.rc-title .eyebrow')?.textContent === ${JSON.stringify(current.response.view.map_display.title)}`, 'current map title');
  await delay(200);
  assert(current.response.view.map_display.profile_id === 'layered_2d.v1', 'New profile missing from public view');
  return current.response.view;
}

async function confirmed(cdp) {
  await click(cdp, '.rc-preview button', '确认执行');
  await waitFor(cdp, `!document.querySelector('.rc-submission') && !document.querySelector('.rc-preview')`, 'confirmed result');
  const response = await last(cdp, '/combat/runtime/commit');
  assert(response?.response?.ok, 'Commit response missing or rejected'); return response;
}

async function main() {
  const cdp = new CDP(await debuggerUrl());
  const report = { ...run, phase: options.phase, generated_at: new Date().toISOString(), steps: [],
    fixture: options.phase === 'play'
      ? 'First commit delayed 65 seconds; after real successful commit, injected follow-up failure and 12-second view failure exercise original-id replay; no state change by fixture; UI timeout remains 60000 ms'
      : 'No artificial delay or failure is triggered during this phase; all inputs use real UI and normal installed rules.' };
  const step = async (name, action) => {
    const started = Date.now();
    try { const detail = await action(); report.steps.push({ name, ok: true, ms: Date.now() - started, ...detail }); process.stdout.write(`OK ${name}\n`); }
    catch (error) { report.steps.push({ name, ok: false, ms: Date.now() - started, error: error.message, screenshot: await shot(cdp, 'failure').catch(() => null) }); throw error; }
  };
  try {
    await cdp.send('Page.enable'); await cdp.send('Runtime.enable'); await cdp.send('Network.enable', { maxTotalBufferSize: 30000000, maxResourceBufferSize: 8000000 });
    await cdp.send('Page.bringToFront');
    await waitFor(cdp, `document.readyState === 'complete' && Boolean(document.querySelector('.topbar'))`, 'app ready');
    await step('open new layered ship from visible list and expand the same map panel', async () => {
      const view = await openGame(cdp, 'g-c6-layered-ship');
      await click(cdp, '.rc-expand', '展开战斗地图');
      assert(await cdp.read(`document.querySelectorAll('.runtime-combat').length === 1 && document.querySelector('.runtime-combat').classList.contains('rc-expanded')`), 'Expansion duplicated the panel');
      assert(await cdp.read(`getComputedStyle(document.querySelector('.journal-scroll')).display === 'none' && Boolean(document.querySelector('.sidebar'))`), 'Expanded layout did not retain companion area');
      return { map_display: view.map_display, dom: await dom(cdp), screenshot: await shot(cdp, '01-expanded-lower') };
    });
    if (['play', 'resume', 'normal'].includes(options.phase)) {
      assert(run.first_commit_fixture_delay_ms === (options.phase === 'normal' ? 0 : 65000), 'Selected phase does not match explicit injection setting');
      let move, area;
      if (options.phase !== 'resume') {
      await step('preview a same-floor move to the stairs with authoritative quote and continuous terrain', async () => {
        const before = hash(statePath);
        await click(cdp, '.rc-actions button', '移动'); await mapClick(cdp, 34000, 22064);
        await waitFor(cdp, `Boolean(document.querySelector('.rc-preview'))`, 'move preview');
        move = (await last(cdp, '/combat/runtime/preview')).response;
        assert(move.preview.legal, JSON.stringify(move.preview.reasons));
        assert(move.resolved_command.destination.layer_id === 'lower', 'Move became cross-floor');
        const visible = await dom(cdp);
        assert(visible.preview.includes('预计剩余') && visible.preview.includes('路线长度'), 'Readable authoritative quote missing');
        assert(!visible.preview.includes('高度'), 'Layer encoding rendered as real height');
        assert(await cdp.read(`document.querySelectorAll('.rc-terrain-group').length > 0 && [...document.querySelectorAll('.rc-difficult')].every(node => getComputedStyle(node).stroke === 'none')`), 'Difficult terrain still has triangle strokes');
        await layer(cdp, 'main'); assert(await cdp.read(`document.querySelector('.rc-actions button[aria-pressed="true"]')?.textContent === '移动'`), 'Switching floor lost mode');
        assert(await cdp.read(`document.querySelector('.rc-own-layer').textContent.includes('下')`), 'Viewed floor replaced actual position floor');
        await layer(cdp, 'lower'); assert(hash(statePath) === before, 'Preview changed gameplay');
        return { quote: move, dom: visible, screenshot: await shot(cdp, '02-move-preview') };
      });
      if (options.phase === 'play') await step('real 60-second HTTP expiry recovers same request pending then committed and matching view', async () => {
        const startIndex = cdp.traffic.length;
        const submittedAt = Date.now();
        await click(cdp, '.rc-preview button', '确认执行');
        await waitFor(cdp, `document.querySelector('.rc-submission strong')?.textContent === '正在提交…'`, 'sending state');
        await waitFor(cdp, `['正在结算…','结果待确认'].includes(document.querySelector('.rc-submission strong')?.textContent)`, 'unknown/pending after product timeout', 70000);
        if (Date.now() - submittedAt < 61100) await delay(61100 - (Date.now() - submittedAt));
        const waiting = await cdp.read(`({ text: document.querySelector('.rc-submission').innerText, request_id: document.querySelector('.rc-submission').dataset.requestId,
          commands_disabled: [...document.querySelectorAll('.rc-actions button')].every(button => button.disabled) })`);
        assert(waiting.commands_disabled, 'Unknown result allowed a new command');
        const screenshotWaiting = await shot(cdp, '03-delayed-result-pending');
        const postsBeforeReplay = cdp.traffic.slice(startIndex).filter(item => item.route === '/combat/runtime/commit' && item.method === 'POST');
        assert(postsBeforeReplay.length === 1, 'Before explicit retry there must be only the original POST');
        await waitFor(cdp, `document.querySelector('.rc-submission strong')?.textContent === '结果已确认 · 正在更新画面' && ![...document.querySelectorAll('.rc-submission button')].find(button => button.textContent === '重试这一次')?.disabled`, 'durable commit still waiting for view', 15000);
        assert(await cdp.read(`[...document.querySelectorAll('.rc-actions button')].every(button => button.disabled)`), 'Durable commit unlocked stale screen');
        const committedWaitingShot = await shot(cdp, '03b-committed-waiting-view');
        await click(cdp, '.rc-submission button', '重试这一次');
        const replay = await waitTraffic(cdp, record => record.route === '/combat/runtime/commit' && record.response?.result_pending === true, 'HTTP 200 durable replay with no view');
        assert(replay.status === 200 && replay.response.view === null && replay.response.receipt.status === 'completed', 'Replay did not exercise completed receipt with null view');
        assert(await cdp.read(`Boolean(document.querySelector('.rc-submission')) && [...document.querySelectorAll('.rc-actions button')].every(button => button.disabled) && !document.querySelector('.rc-result')`), 'HTTP 200 null view falsely unlocked or showed completion');
        const replayWaitingShot = await shot(cdp, '03c-replayed-200-waiting-view');
        await waitFor(cdp, `!document.querySelector('.rc-submission') && Boolean(document.querySelector('.rc-result'))`, 'same-request recovery', 25000);
        await cdp.settle();
        const traffic = cdp.traffic.slice(startIndex), commits = traffic.filter(item => item.route === '/combat/runtime/commit' && item.method === 'POST');
        const statuses = traffic.filter(item => item.route === '/combat/runtime/request-status' && item.response);
        assert(commits.length === 2 && equal(commits[0].request, commits[1].request), 'Only one explicit original-body/id replay is allowed');
        assert(equal(commits[0].request.command, move.resolved_command), 'Committed different command');
        assert(statuses.some(item => item.response.status === 'pending') && statuses.some(item => item.response.status === 'committed'), 'Pending to committed real status chain missing');
        assert(statuses.every(item => item.response.request_id === commits[0].request.request_id && item.response.game_id === 'g-c6-layered-ship'), 'Unbound status result');
        const committed = statuses.findLast(item => item.response.status === 'committed').response;
        const fresh = (await last(cdp, '/combat/runtime/view')).response.view;
        assert(fresh.revision >= committed.view_revision, 'UI recovered before current view caught up');
        const saved = JSON.parse(fs.readFileSync(statePath, 'utf8')); assert(equal(ownPosition(saved), move.resolved_command.destination), 'Delayed move not saved');
        const receipts = Object.values(saved.combat_runtime.state.receipts).filter(receipt => receipt.intent.request_id === commits[0].request.request_id);
        assert(receipts.length === 1, 'Original request did not create exactly one receipt');
        const events = fs.readFileSync(path.join(gameDir, 'events.jsonl'), 'utf8').trim().split(/\r?\n/).map(JSON.parse);
        const expectedViewFailures = traffic.filter(item => item.route === '/combat/runtime/view' && item.status === 500 && item.response?.error?.code === 'C6_FIXTURE_VIEW');
        assert(expectedViewFailures.length > 0, 'Explicit view-failure injection was not observed');
        report.expected_view_error_ids = expectedViewFailures.map(item => item.request_id);
        return { waiting, minimum_pending_screenshot_ms: 61100, posts_before_explicit_replay: postsBeforeReplay.length, total_posts_after_explicit_replay: commits.length,
          receipt_count: receipts.length, replay_response: replay.response, status_chain: statuses.map(item => item.response), final_view_revision: fresh.revision,
          expected_injected_view_failures: expectedViewFailures,
          domain_event_count: events.length, dom: await dom(cdp), screenshots: [screenshotWaiting, committedWaitingShot, replayWaitingShot, await shot(cdp, '04-delayed-result-confirmed')] };
      });
      else await step('normal no-injection move commits the exact quote once and shows the paid receipt', async () => {
        const trafficStart = cdp.traffic.length;
        const committed = await confirmed(cdp);
        assert(equal(committed.request.command, move.resolved_command), 'Normal move changed the reviewed command');
        const commits = cdp.traffic.slice(trafficStart).filter(item => item.method === 'POST' && item.route === '/combat/runtime/commit');
        assert(commits.length === 1, 'Normal move submitted more than once');
        const state = JSON.parse(fs.readFileSync(statePath, 'utf8')); assert(equal(ownPosition(state), move.resolved_command.destination), 'Normal move was not persisted');
        assert(await cdp.read(`document.querySelector('.rc-result')?.innerText.includes('已支付：移动')`), 'Paid movement result not visible');
        return { request_id: committed.request.request_id, commit_ms: committed.complete_ms, receipt: committed.response.receipt,
          result: await cdp.read(`document.querySelector('.rc-result').innerText`), screenshot: await shot(cdp, '04-normal-move-completed') };
      });
      await step('explicit connector uses supplied fixed fee and persists destination floor once', async () => {
        await click(cdp, '.rc-entry button', '使用连接点'); await waitFor(cdp, `Boolean(document.querySelector('.rc-preview'))`, 'connector preview');
        const quoted = (await last(cdp, '/combat/runtime/preview')).response;
        assert(quoted.preview.legal && quoted.resolved_command.action === 'use_connection' && quoted.preview.path === null, 'Connection not quoted as explicit action');
        assert(quoted.action_summary.movement_cost_u === 13070, 'Declared fixed fee missing');
        const before = await shot(cdp, '05-connector-preview'); const committed = await confirmed(cdp);
        assert(equal(committed.request.command, quoted.resolved_command), 'Connection command changed');
        await click(cdp, '.rc-map-layers button', '回到所在层');
        const saved = JSON.parse(fs.readFileSync(statePath, 'utf8')); assert(ownPosition(saved).layer_id === 'main', 'Connector did not transfer floor');
        return { preview: quoted, position: ownPosition(saved), dom: await dom(cdp), screenshots: [before, await shot(cdp, '06-connector-completed')] };
      });
      } else {
        await step('resume only after previously proven recovery and already committed connector without replaying either action', async () => {
          const previous = JSON.parse(fs.readFileSync(path.join(evidenceDir, 'play-report.json'), 'utf8'));
          assert(previous.steps.some(item => item.ok && item.name.startsWith('real 60-second')), 'No prior verified recovery evidence');
          const connection = previous.traffic.findLast(item => item.method === 'POST' && item.request?.command?.action === 'use_connection' && item.response?.receipt?.status === 'completed');
          assert(connection, 'No prior committed connector');
          const saved = JSON.parse(fs.readFileSync(statePath, 'utf8')); assert(ownPosition(saved).layer_id === 'main', 'Resume is restricted to post-connector main deck');
          return { prior_report: 'play-report.json', prior_connection_request: connection.request.request_id,
            position: ownPosition(saved), dom: await dom(cdp), screenshot: await shot(cdp, '06-connector-completed') };
        });
      }
      await step('two prior slow main-deck destinations use ordinary remaining movement through visible UI', async () => {
        const results = [];
        await click(cdp, '.rc-actions button', '移动');
        for (const [index, target] of [[33091, 14485], [28838, 10216]].entries()) {
          await mapClick(cdp, target[0], target[1]); await waitFor(cdp, `Boolean(document.querySelector('.rc-preview'))`, 'former slow point preview');
          const quoted = await last(cdp, '/combat/runtime/preview'); assert(quoted.response.preview.legal, JSON.stringify(quoted.response.preview.reasons));
          const committed = await confirmed(cdp); assert(equal(committed.request.command, quoted.response.resolved_command), 'Old-point command changed after quote');
          const saved = JSON.parse(fs.readFileSync(statePath, 'utf8')); assert(equal(ownPosition(saved), quoted.response.resolved_command.destination), 'Old-point move not saved');
          results.push({ requested_map_point: target, resolved_command: quoted.response.resolved_command, preview_ms: quoted.complete_ms,
            commit_ms: committed.complete_ms, quote: quoted.response.action_summary, screenshot: await shot(cdp, `06-old-slow-point-${index + 1}`) });
        }
        return { results, note: 'Raw preview/commit timings are recorded without a sub-second PASS claim; normal remaining grants only.' };
      });
      await step('same-floor cloud area uses real quote then visible confirmation and reactions', async () => {
        const position = ownPosition(JSON.parse(fs.readFileSync(statePath, 'utf8'))), before = hash(statePath);
        await click(cdp, '.rc-actions button', '施法'); await mapClick(cdp, position.x_u, position.y_u);
        await waitFor(cdp, `Boolean(document.querySelector('.rc-preview'))`, 'spell preview');
        const quoted = (await last(cdp, '/combat/runtime/preview')).response; area = quoted.preview.area;
        assert(quoted.preview.legal && area, 'Area preview illegal'); assert(hash(statePath) === before, 'Preview paid resources');
        const previewShot = await shot(cdp, '07-area-preview'); await confirmed(cdp);
        for (let index = 0; index < 6; index++) {
          const id = await cdp.read(`document.querySelector('.rc-reaction')?.dataset.windowId || null`); if (!id) break;
          await click(cdp, '.rc-reaction button', '拒绝'); await waitFor(cdp, `document.querySelector('.rc-reaction')?.dataset.windowId !== ${JSON.stringify(id)}`, 'reaction finish');
        }
        const state = JSON.parse(fs.readFileSync(statePath, 'utf8')); assert(state.combat_runtime.state.scene.regions.some(region => equal(region.area, area)), 'Area not saved');
        const fresh = await waitTraffic(cdp, record => record.route === '/combat/runtime/view' && record.response?.view?.scope?.game_id === 'g-c6-layered-ship'
          && record.response.view.revision >= state.combat_runtime.state.revision, 'settled area view');
        const saved = { position: ownPosition(state), area, runtime_revision: state.combat_runtime.state.revision,
          budget: fresh.response.view.own_budget, state_sha256: hash(statePath) };
        fs.writeFileSync(path.join(evidenceDir, 'reopen-expected.json'), JSON.stringify(saved, null, 2) + '\n');
        return { saved, dom: await dom(cdp), screenshots: [previewShot, await shot(cdp, '08-area-completed')] };
      });
      await step('visible training lever quote, cancellation and real open-door appearance', async () => {
        await openGame(cdp, 'g-c6-mechanism'); await click(cdp, '.rc-expand', '展开战斗地图');
        const mechanismPath = path.join(run.data_dir, 'games/g-c6-mechanism/engine_state.json'), before = hash(mechanismPath);
        assert(await cdp.read(`document.querySelector('[data-obstacle-id="training.gate.obstacle"]').dataset.doorState === 'closed'`), 'Gate not shown closed');
        assert(!await cdp.read(`document.querySelector('.runtime-combat').innerText.includes('隐蔽拉杆')`), 'Hidden lever leaked');
        await click(cdp, '.rc-entry button', '查看操作'); await waitFor(cdp, `Boolean(document.querySelector('.rc-preview'))`, 'lever preview');
        let quote = (await last(cdp, '/combat/runtime/preview')).response; assert(quote.preview.legal && quote.resolved_command.interaction_id === 'training.pull_lever', 'Wrong lever quote');
        await click(cdp, '.rc-preview button', '取消'); assert(hash(mechanismPath) === before, 'Cancel spent interaction');
        await click(cdp, '.rc-entry button', '查看操作'); await waitFor(cdp, `Boolean(document.querySelector('.rc-preview'))`, 'lever preview again');
        const beforeShot = await shot(cdp, '09-lever-preview'); const committed = await confirmed(cdp);
        const opened = await cdp.read(`(() => { const door = document.querySelector('[data-obstacle-id="training.gate.obstacle"]'); return {state:door.dataset.doorState, fill:door.getAttribute('fill'), dash:door.getAttribute('stroke-dasharray'), result:document.querySelector('.rc-result')?.innerText, request:document.querySelector('.rc-result')?.dataset.requestId}; })()`);
        assert(opened.state === 'open' && opened.fill === 'none' && opened.dash, 'Open passage still looks solid');
        assert(opened.request === committed.request.request_id && opened.result.includes('已完成'), 'Lever result not bound to committed request');
        const state = JSON.parse(fs.readFileSync(mechanismPath, 'utf8')); assert(state.combat_runtime.state.scene.doors.find(door => door.door_id === 'training.gate').state === 'open', 'Saved door not open');
        fs.writeFileSync(path.join(evidenceDir, 'mechanism-expected.json'), JSON.stringify({ budget: committed.response.view.own_budget, state_sha256: hash(mechanismPath) }, null, 2) + '\n');
        return { quote, opened, screenshots: [beforeShot, await shot(cdp, '10-lever-completed')] };
      });
    } else if (options.phase === 'reopen') {
      await step('new process reopens exact ship position, budget and area', async () => {
        const expected = JSON.parse(fs.readFileSync(path.join(evidenceDir, 'reopen-expected.json'), 'utf8'));
        const state = JSON.parse(fs.readFileSync(statePath, 'utf8')), view = (await last(cdp, '/combat/runtime/view')).response.view;
        assert(equal(ownPosition(state), expected.position) && state.combat_runtime.state.scene.regions.some(region => equal(region.area, expected.area)), 'Reopen lost position or area');
        assert(equal(view.own_budget, expected.budget), 'Reopen changed actual resources'); assert(hash(statePath) === expected.state_sha256, 'Reopen changed saved ship');
        return { expected, dom: await dom(cdp), screenshot: await shot(cdp, '02-ship-restored') };
      });
      await step('new process reopens saved open gate and paid interaction without replay', async () => {
        const view = await openGame(cdp, 'g-c6-mechanism'); await click(cdp, '.rc-expand', '展开战斗地图');
        const expected = JSON.parse(fs.readFileSync(path.join(evidenceDir, 'mechanism-expected.json'), 'utf8'));
        const mechanismPath = path.join(run.data_dir, 'games/g-c6-mechanism/engine_state.json');
        assert(hash(mechanismPath) === expected.state_sha256 && equal(view.own_budget, expected.budget), 'Gate reopen changed save or budget');
        assert(await cdp.read(`document.querySelector('[data-obstacle-id="training.gate.obstacle"]').dataset.doorState === 'open' && document.querySelector('[data-obstacle-id="training.gate.obstacle"]').getAttribute('fill') === 'none'`), 'Reopened gate appears closed');
        return { screenshot: await shot(cdp, '03-gate-restored'), state_unchanged: true };
      });
      await step('nearby destination label stays separate from player text and Escape retracts the same panel', async () => {
        const mechanismPath = path.join(run.data_dir, 'games/g-c6-mechanism/engine_state.json'), before = hash(mechanismPath);
        const position = ownPosition(JSON.parse(fs.readFileSync(mechanismPath, 'utf8')));
        await click(cdp, '.rc-actions button', '移动'); await mapClick(cdp, position.x_u + 300, position.y_u + 200);
        await waitFor(cdp, `Boolean(document.querySelector('.rc-preview'))`, 'nearby destination preview');
        const quoted = (await last(cdp, '/combat/runtime/preview')).response; assert(quoted.preview.legal, 'Read-only nearby preview was rejected');
        const labels = await cdp.read(`(() => { const box = selector => { const rect = document.querySelector(selector).getBoundingClientRect(); return {left:rect.left,right:rect.right,top:rect.top,bottom:rect.bottom}; };
          return {destination:box('.rc-destination text'),player:box('.rc-token.player .rc-token-label'),map:box('.rc-map')}; })()`);
        const { destination, player, map } = labels;
        assert(!(destination.left < player.right && destination.right > player.left && destination.top < player.bottom && destination.bottom > player.top), 'Destination and player labels overlap');
        assert(player.left >= map.left && player.right <= map.right, 'Player label clips outside the map');
        const screenshot = await shot(cdp, '04-near-destination-layout');
        await click(cdp, '.rc-preview button', '取消'); await click(cdp, '.rc-actions button', '移动'); await key(cdp, 'Escape', 'Escape', 27);
        assert(await cdp.read(`!document.querySelector('.runtime-combat').classList.contains('rc-expanded')`), 'Escape did not retract the focused combat panel');
        assert(hash(mechanismPath) === before, 'Read-only preview/cancel/keyboard changed gameplay');
        await click(cdp, '.rc-expand', '展开战斗地图');
        return { labels, quote: quoted, state_unchanged: true, screenshot };
      });
    }
    if (options.phase === 'eye') await step('Ada entry is untouched initial ship state with no injected fault or mechanical command', async () => {
      assert(run.first_commit_fixture_delay_ms === 0 && run.post_commit_view_fixture_failure_ms === 0
        && run.host_entry === 'app/testing/combat_v1/c6-ship-host.py', 'Eye entry must not enable injection');
      assert(hash(statePath) === run.initial_state_sha256, 'Eye startup changed prepared game state');
      assert(!cdp.traffic.some(item => item.method === 'POST' && item.route.startsWith('/combat/runtime/')), 'Eye opening sent a mechanical command');
      const state = JSON.parse(fs.readFileSync(statePath, 'utf8'));
      assert(ownPosition(state).layer_id === 'lower', 'Eye game did not start in the lower deck');
      return { position: ownPosition(state), state_unchanged: true, artificial_delay_ms: 0, artificial_failures: false };
    });
    await step('renderer and formal save stay clean; fixture uses zero external model calls', async () => {
      assert(hash(path.join(repoDir, 'dnd_hub.json')) === run.formal_hub_sha256, 'Formal hub changed');
      const errors = cdp.events.filter(event => event.method === 'Runtime.exceptionThrown' || event.method === 'Runtime.consoleAPICalled' && event.params.type === 'error');
      assert(errors.length === 0, 'Renderer error');
      const expectedIds = new Set(report.expected_view_error_ids || []);
      const unexpectedHttpErrors = cdp.traffic.filter(item => item.status >= 400 && !expectedIds.has(item.request_id));
      assert(unexpectedHttpErrors.length === 0, `Unexpected HTTP failure: ${JSON.stringify(unexpectedHttpErrors.map(item => ({ route: item.route, status: item.status })))}`);
      const modelCalls = ['g-c6-layered-ship', 'g-c6-mechanism'].flatMap(game => fs.readFileSync(path.join(run.data_dir, 'games', game, 'events.jsonl'), 'utf8').trim().split(/\r?\n/).map(JSON.parse)).filter(event => event.type === 'model.call_recorded');
      assert(modelCalls.length === 0, 'Unexpected narration call');
      return { formal_hub_unchanged: true, renderer_errors: errors, unexpected_http_errors: unexpectedHttpErrors,
        expected_injected_http_500: cdp.traffic.filter(item => item.route === '/combat/runtime/view' && item.status === 500).map(item => ({ request_id: item.request_id, route: item.route, response: item.response })), external_model_calls: 0 };
    });
    report.status = 'passed';
  } catch (error) { report.status = 'failed'; report.error = error.stack || error.message; process.exitCode = 1; }
  finally {
    await cdp.settle(); report.traffic = cdp.traffic; report.passed = report.steps.filter(item => item.ok).length; report.total = report.steps.length;
    report.renderer_errors = cdp.events.filter(event => event.method === 'Runtime.exceptionThrown' || event.method === 'Runtime.consoleAPICalled' && event.params.type === 'error');
    fs.writeFileSync(path.join(evidenceDir, `${options.phase}-report.json`), JSON.stringify(report, null, 2) + '\n');
    process.stdout.write(`C6_SHIP_REPORT ${evidenceDir}\n`); cdp.close();
  }
}
main().catch(error => { process.stderr.write(`${error.stack || error.message}\n`); process.exitCode = 1; });
