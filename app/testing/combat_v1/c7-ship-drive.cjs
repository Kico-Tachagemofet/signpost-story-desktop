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
  else if (process.argv[index] === '--defer-screenshots') options.deferScreenshots = true;
  else throw new Error(`Unknown option: ${process.argv[index]}`);
}
if (!/^c7-ship-[a-zA-Z0-9_-]+$/.test(options.runId || '') || !['play', 'resume', 'normal', 'reopen', 'reopen-state', 'eye'].includes(options.phase) && !/^finish(?:-\d+)?$/.test(options.phase)) throw new Error('Provide a c7-ship run-id and play/resume/finish/normal/reopen/eye phase');
const deferredScreenshots = [];
const evidenceDir = path.join(repoDir, 'app/evidence/t057-c7-ship', options.runId);
const run = JSON.parse(fs.readFileSync(path.join(evidenceDir, 'run.json'), 'utf8'));
if (path.resolve(run.data_dir) !== path.join(repoDir, 'app', `.testdata-${options.runId}`) || !['app/testing/combat_v1/c7-ship-host.py','app/testing/combat_v1/c7-ship-fault-host.py'].includes(run.host_entry)) throw new Error('Unexpected run identity');
const shotsDir = path.join(evidenceDir, options.phase);
fs.mkdirSync(shotsDir, { recursive: true });
const gameDir = path.join(run.data_dir, 'games/g-c7-layered-ship');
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
  if (options.deferScreenshots) { deferredScreenshots.push(name); return null; }
  await cdp.send('Page.bringToFront');
  await delay(220);
  const result = await cdp.send('Page.captureScreenshot', { format: 'png', fromSurface: true, captureBeyondViewport: false });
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

async function graphic(cdp) {
  return cdp.read(`({phase:document.querySelector('.rc-action-overlay')?.dataset.visualPhase,
    request:document.querySelector('.rc-action-overlay')?.dataset.previewRequestId,
    paths:[...document.querySelectorAll('.rc-preview-path')].map(node=>({d:node.getAttribute('d'),stroke:getComputedStyle(node).stroke,width:getComputedStyle(node).strokeWidth,dash:getComputedStyle(node).strokeDasharray})),
    target:document.querySelector('.rc-destination')?.textContent,
    blocker:document.querySelector('.rc-blocker')?.textContent,
    blocker_point: (()=>{const p=document.querySelector('.rc-blocker circle');return p?{x_u:Number(p.getAttribute('cx')),y_u:Number(p.getAttribute('cy'))}:null})(),
    commands_disabled:[...document.querySelectorAll('.rc-actions button')].every(node=>node.disabled)})`);
}
async function quoted(cdp, after = 0) {
  await waitFor(cdp, `Boolean(document.querySelector('.rc-preview.legal,.rc-preview.illegal'))`, 'resolved preview');
  return waitTraffic(cdp, (item, index) => index >= after && item.route === '/combat/runtime/preview' && item.response?.preview, 'bound preview');
}
async function main() {
  const cdp = new CDP(await debuggerUrl());
  const report = { ...run, phase: options.phase, generated_at: new Date().toISOString(), steps: [],
    deferred_screenshots: deferredScreenshots,
    fixture: options.phase === 'play' ? 'First preview 2s, first commit 2.5s; real committed action followed by 5s view failure. No state or receipt edits.' : 'No injected delays or failures during this phase.' };
  const resuming = options.phase === 'resume' || /^finish(?:-\d+)?$/.test(options.phase);
  const previous = resuming ? JSON.parse(fs.readFileSync(path.join(evidenceDir,'play-report.json'),'utf8')) : null;
  const completed = new Set(previous?.steps.filter(item=>item.ok).map(item=>item.name));
  const step = async (name, fn) => { if (completed.has(name)) { report.steps.push({name,ok:true,previous_report:'play-report.json',not_repeated:true}); return; }
    const start = Date.now(); try { const result = await fn(); report.steps.push({ name, ok: true, ms: Date.now()-start, ...result }); process.stdout.write(`OK ${name}\n`); }
    catch(error) { report.steps.push({name,ok:false,ms:Date.now()-start,error:error.message,screenshot:await shot(cdp,'failure').catch(()=>null)}); throw error; } };
  try {
    await cdp.send('Page.enable'); await cdp.send('Runtime.enable'); await cdp.send('Network.enable', { maxTotalBufferSize: 30000000, maxResourceBufferSize: 8000000 });
    await cdp.send('Page.bringToFront'); await waitFor(cdp, `document.readyState==='complete'&&Boolean(document.querySelector('.topbar'))`, 'app ready');
    if (options.phase === 'eye') {
      await step('untouched C7 eye ship opens from visible game list with normal Host and no gameplay requests', async () => {
        const view = await openGame(cdp, 'g-c7-layered-ship'); await click(cdp, '.rc-expand', '展开战斗地图');
        assert(run.first_commit_fixture_delay_ms === 0 && run.first_preview_fixture_delay_ms === 0 && run.post_commit_view_fixture_failure_ms === 0, 'Eye entry enables fault');
        assert(hash(statePath) === run.initial_state_sha256, 'Eye changed prepared save');
        assert(!cdp.traffic.some(item => item.method === 'POST' && item.route.startsWith('/combat/runtime/')), 'Eye sent gameplay request');
        return { view, graphic: await graphic(cdp), screenshot: await shot(cdp, '01-initial-ship'), state_unchanged: true };
      });
    } else if (['reopen','reopen-state'].includes(options.phase)) {
      await step('same C7 data reopens committed move and open door without stale preview graphics', async () => {
        const view = await openGame(cdp, 'g-c7-mechanism'); await click(cdp, '.rc-expand', '展开战斗地图');
        const expected = JSON.parse(fs.readFileSync(path.join(evidenceDir,'reopen-expected.json'),'utf8'));
        const savedPath = path.join(run.data_dir,'games/g-c7-mechanism/engine_state.json');
        assert(hash(savedPath) === expected.state_sha256 && equal(view.own_budget,expected.budget), 'Reopen changed saved state or budget');
        assert(!await cdp.read(`Boolean(document.querySelector('.rc-action-overlay,.rc-preview,.rc-submission'))`), 'Transient graphic resurrected on reopening');
        assert(await cdp.read(`document.querySelector('[data-obstacle-id="training.gate.obstacle"]').dataset.doorState==='open'`), 'Saved gate not open');
        return { expected, screenshot: await shot(cdp,'01-restored'), state_unchanged:true };
      });
    } else {
      assert((options.phase==='play'||resuming) && run.first_preview_fixture_delay_ms===2000, 'Use explicit C7 play fixture');
      const mechanismPath = path.join(run.data_dir,'games/g-c7-mechanism/engine_state.json');
      if (resuming) {
        const expected=JSON.parse(fs.readFileSync(path.join(evidenceDir,'reopen-expected.json'),'utf8'));
        assert(hash(mechanismPath)===expected.state_sha256&&completed.has('real lever opens gate; same former-blocked cast becomes clear and shows exact returned area'),'Resume requires the exact saved completed move and open gate');
        const expectedTitle=previous.steps.find(item=>item.name==='open new mechanism map from visible list')?.view?.map_display?.title;
        if (await cdp.read(`document.querySelector('.rc-title .eyebrow')?.textContent`) !== expectedTitle) await openGame(cdp,'g-c7-mechanism');
        if (!await cdp.read(`document.querySelector('.runtime-combat').classList.contains('rc-expanded')`)) await click(cdp,'.rc-expand','展开战斗地图');
        report.previous_report='play-report.json'; report.saved_mutations_not_replayed=true;
      }
      await step('open new mechanism map from visible list', async () => {
        const view = await openGame(cdp,'g-c7-mechanism'); await click(cdp,'.rc-expand','展开战斗地图');
        return { view, screenshot:await shot(cdp,'01-initial') };
      });
      await step('slow preview shows gray intent immediately; cancel then reselect cannot resurrect old target', async () => {
        const before=hash(mechanismPath); await click(cdp,'.rc-actions button','移动');
        await mapClick(cdp,3000,5200); await waitFor(cdp,`document.querySelector('.rc-action-overlay')?.dataset.visualPhase==='calculating'`,'calculating intent',1000);
        const calculating=await graphic(cdp); assert(calculating.paths.length===1&&calculating.target.includes('正在计算'),'No calculating line');
        const screenshot=await shot(cdp,'02-calculating-intent'); await click(cdp,'.rc-preview button','取消');
        assert(!await cdp.read(`Boolean(document.querySelector('.rc-action-overlay,.rc-preview'))`),'Cancel left graphic');
        const start=cdp.traffic.length; await mapClick(cdp,3500,5200); const quote=await quoted(cdp,start); await delay(2100);
        assert((await graphic(cdp)).request===quote.request.request_id,'Late cancelled request replaced new graphic');
        assert(hash(mechanismPath)===before,'Preview/cancel paid resources'); await click(cdp,'.rc-preview button','取消');
        return { calculating, quote:quote.response, state_unchanged:true, screenshot };
      });
      await step('closed known gate places precise red cross and safe label at server first-hit point', async () => {
        const before=hash(mechanismPath),start=cdp.traffic.length; await click(cdp,'.rc-actions button','施法'); await mapClick(cdp,16000,5000);
        const quote=await quoted(cdp,start), feedback=quote.response.preview_feedback, visible=await graphic(cdp);
        assert(!quote.response.preview.legal&&feedback?.blocker?.kind==='door','Expected known gate rejection');
        assert(equal(visible.blocker_point,{x_u:feedback.blocker.point.x_u,y_u:feedback.blocker.point.y_u}),'Red cross differs from server witness');
        assert(visible.blocker.includes(feedback.blocker.label)&&visible.blocker.includes('已知阻挡'),'Safe label missing');
        assert(visible.paths.length===1&&visible.request===quote.request.request_id,'Aim/request binding missing');
        const screenshot=await shot(cdp,'03-gate-blocked');
        assert(hash(mechanismPath)===before,'Blocked preview changed save'); await click(cdp,'.rc-preview button','取消');
        return {quote:quote.response,preview_ms:quote.complete_ms,visible,state_unchanged:true,screenshot};
      });
      await step('unreachable move does not invent a blocking intersection', async () => {
        const before=hash(mechanismPath); await click(cdp,'.rc-actions button','移动'); const start=cdp.traffic.length; await mapClick(cdp,16000,5000); const move=await quoted(cdp,start);
        assert(!move.response.preview.legal,'Closed gate move unexpectedly reachable');
        assert(!(await graphic(cdp)).blocker&&(await graphic(cdp)).paths.length===0,'Failed move fabricates straight-line route witness');
        const screenshot=await shot(cdp,'05-unreachable-move'); await click(cdp,'.rc-preview button','取消'); assert(hash(mechanismPath)===before,'Invalid previews changed save');
        return {move:move.response,state_unchanged:true,screenshot};
      });
      await step('short real move remains visible while submitting and awaiting fresh view, then clears once original receipt is confirmed', async () => {
        const start=cdp.traffic.length; await mapClick(cdp,2800,5200); const quote=await quoted(cdp,start);
        assert(quote.response.preview.legal,'Short move rejected'); const quotedGraphic=await graphic(cdp); assert(quotedGraphic.paths.length>0,'Short route hidden');
        const shortShot=await shot(cdp,'06-short-route'); await click(cdp,'.rc-preview button','确认执行');
        await waitFor(cdp,`document.querySelector('.rc-action-overlay')?.dataset.visualPhase==='submitting'`,'submitting graphic',1000);
        const geometryOf = paths => paths.map(({d,width,dash})=>({d,width,dash}));
        const submitting=await graphic(cdp); assert(equal(geometryOf(submitting.paths),geometryOf(quotedGraphic.paths))&&submitting.commands_disabled,'Submitted route changed or controls unlocked');
        const submittingShot=await shot(cdp,'07-submitting');
        await waitFor(cdp,`document.querySelector('.rc-action-overlay')?.dataset.visualPhase==='awaiting_view'`,'committed awaiting view',12000);
        const waiting=await graphic(cdp); assert(equal(geometryOf(waiting.paths),geometryOf(quotedGraphic.paths))&&waiting.commands_disabled,'Recovery changed/erased graphic');
        const waitingShot=await shot(cdp,'08-awaiting-view');
        await waitFor(cdp,`!document.querySelector('.rc-submission')&&Boolean(document.querySelector('.rc-result'))`,'confirmed fresh view',15000);
        const commits=cdp.traffic.slice(start).filter(item=>item.route==='/combat/runtime/commit'&&item.method==='POST');
        assert(commits.length===1&&equal(commits[0].request.command,quote.response.resolved_command),'Move duplicated or changed quote');
        assert(!await cdp.read(`Boolean(document.querySelector('.rc-action-overlay'))`),'Completed route remains');
        const saved=JSON.parse(fs.readFileSync(mechanismPath,'utf8')); assert(equal(ownPosition(saved),quote.response.resolved_command.destination),'Move not saved');
        const receipts=Object.values(saved.combat_runtime.state.receipts).filter(item=>item.intent.request_id===commits[0].request.request_id); assert(receipts.length===1,'Move receipt duplicated');
        return {quote:quote.response,submitting,waiting,receipt_count:receipts.length,screenshots:[shortShot,submittingShot,waitingShot,await shot(cdp,'09-completed')]};
      });
      await step('real lever opens gate; same former-blocked cast becomes clear and shows exact returned area', async () => {
        await click(cdp,'.rc-entry button','查看操作'); await quoted(cdp); const commit=await confirmed(cdp);
        const before=hash(mechanismPath),start=cdp.traffic.length; await click(cdp,'.rc-actions button','施法'); await mapClick(cdp,16000,5000);
        const quote=await quoted(cdp,start); assert(quote.response.preview.legal&&quote.response.preview.area,'Open-gate cloud rejected');
        const visible=await graphic(cdp); assert(!visible.blocker&&visible.paths.length===1,'Open gate still red or aim absent');
        assert(quote.response.preview_feedback.blocker===null,'Host leaked old blocker');
        assert(await cdp.read(`Boolean(document.querySelector('.rc-area.preview[data-area-shape=${JSON.stringify(quote.response.preview.area.shape)}]'))`),'Exact returned area absent');
        const screenshot=await shot(cdp,'10-open-gate-aim-area'); await click(cdp,'.rc-preview button','取消'); assert(hash(mechanismPath)===before,'Cast preview spent resources');
        const saved={state_sha256:hash(mechanismPath),budget:commit.response.view.own_budget,position:ownPosition(JSON.parse(fs.readFileSync(mechanismPath,'utf8')))};
        fs.writeFileSync(path.join(evidenceDir,'reopen-expected.json'),JSON.stringify(saved,null,2)+'\n');
        return {commit_ms:commit.complete_ms,quote:quote.response,preview_ms:quote.complete_ms,visible,saved,screenshot};
      });
      await step('body-unreachable wall-side destination retains target and reason without fabricating a straight path', async () => {
        const before=hash(mechanismPath),start=cdp.traffic.length;
        if (await cdp.read(`document.querySelector('.rc-actions button[aria-pressed="true"]')?.textContent`) !== '移动') await click(cdp,'.rc-actions button','移动');
        await mapClick(cdp,5000,11000);
        const quote=await quoted(cdp,start); assert(!quote.response.preview.legal&&!quote.response.preview.path,'Expected known unreachable result');
        const visible=await graphic(cdp); assert(visible.paths.length===0&&!visible.blocker,'Unreachable target invents route or witness');
        const screenshot=await shot(cdp,'11-unreachable-wall-side'); await click(cdp,'.rc-preview button','取消'); assert(hash(mechanismPath)===before,'Detour preview changed save');
        return {quote:quote.response,preview_ms:quote.complete_ms,visible,screenshot,state_unchanged:true};
      });
      await step('ship route follows every server segment with fixed screen dashes and no preview side effects', async () => {
        const view=await openGame(cdp,'g-c7-layered-ship'); await click(cdp,'.rc-expand','展开战斗地图'); const before=hash(statePath), start=cdp.traffic.length;
        await click(cdp,'.rc-actions button','移动'); await mapClick(cdp,34000,22064); const quote=await quoted(cdp,start);
        assert(quote.response.preview.legal&&quote.response.preview.path.segments.length>1,'Known C6 segmented ship route rejected'); const visible=await dom(cdp); checkLayerPath(visible,quote.response.preview,'lower');
        const g=await graphic(cdp); assert(g.paths.every(item=>item.width==='2.5px'&&item.dash==='8px, 6px'),'Dashes do not stay fixed in screen pixels');
        const screenshot=await shot(cdp,'12-ship-route'); await layer(cdp,'main');
        assert((await graphic(cdp)).paths.length===0,'Other-floor route leaked'); await layer(cdp,'lower');
        assert(equal((await dom(cdp)).paths,visible.paths),'Returning floor changed authoritative route');
        await click(cdp,'.rc-preview button','取消'); assert(hash(statePath)===before,'Ship preview changed save');
        return {map_title:view.map_display.title,quote:quote.response,preview_ms:quote.complete_ms,visible,graphic:g,state_unchanged:true,screenshot};
      });
      await step('ship cross-floor cast uses no flat aim or precise blocking claim', async () => {
        const before=hash(statePath),start=cdp.traffic.length; await click(cdp,'.rc-actions button','施法'); await layer(cdp,'main'); await mapClick(cdp,34000,22064);
        const cross=await quoted(cdp,start); assert(!cross.response.preview.legal,'Cross-floor cast unexpectedly legal');
        const visible=await graphic(cdp); assert(!visible.blocker&&visible.paths.length===0,'Cross-floor cast invents line/wall');
        const screenshot=await shot(cdp,'13-cross-floor'); await click(cdp,'.rc-preview button','取消'); assert(hash(statePath)===before,'Cross-floor preview changed save');
        return {quote:cross.response,visible,state_unchanged:true,screenshot};
      });
    }
    await step('formal hub, renderer and external model count stay clean', async () => {
      assert(hash(path.join(repoDir,'dnd_hub.json'))===run.formal_hub_sha256,'Formal hub changed');
      const rendererErrors=cdp.events.filter(item=>item.method==='Runtime.exceptionThrown'||item.method==='Runtime.consoleAPICalled'&&item.params.type==='error');
      assert(rendererErrors.length===0,'Renderer exception');
      const modelCalls=['g-c7-layered-ship','g-c7-mechanism'].flatMap(game=>fs.readFileSync(path.join(run.data_dir,'games',game,'events.jsonl'),'utf8').trim().split(/\r?\n/).map(JSON.parse)).filter(item=>item.type==='model.call_recorded'); assert(modelCalls.length===0,'Unexpected model call');
      return {formal_hub_unchanged:true,renderer_errors:rendererErrors,external_model_calls:0};
    }); report.status='passed';
  } catch(error) { report.status='failed';report.error=error.stack||error.message;process.exitCode=1; }
  finally {await cdp.settle();report.traffic=cdp.traffic;report.passed=report.steps.filter(item=>item.ok).length;report.total=report.steps.length;
    fs.writeFileSync(path.join(evidenceDir,`${options.phase}-report.json`),JSON.stringify(report,null,2)+'\n');process.stdout.write(`C7_SHIP_REPORT ${evidenceDir}\n`);cdp.close();}
}
main().catch(error=>{process.stderr.write(`${error.stack||error.message}\n`);process.exitCode=1;});
