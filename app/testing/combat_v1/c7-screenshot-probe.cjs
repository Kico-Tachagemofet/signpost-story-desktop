// Read-only C7 screenshot diagnostics. Never changes windows or sends game input.
const fs = require('node:fs');
const path = require('node:path');
const runId = process.argv[2];
const full = process.argv.slice(3).includes('--full');
if (!/^c7-ship-[a-zA-Z0-9_-]+$/.test(runId || '')) throw new Error('Provide existing C7 run-id');
const repo = path.resolve(__dirname, '../../..');
const run = JSON.parse(fs.readFileSync(path.join(repo, 'app/evidence/t057-c7-ship', runId, 'run.json'), 'utf8'));
const out = path.join(repo, 'app/evidence/t057-c7-ui', `screenshot-probe-${Date.now()}`);
fs.mkdirSync(out, { recursive: true });
const report = { at: new Date().toISOString(), run_id: runId, cdp_port: run.cdp_port, full, out, tests: [], events: [] };
const save = () => fs.writeFileSync(path.join(out, 'report.json'), JSON.stringify(report, null, 2) + '\n');
const delay = ms => new Promise(resolve => setTimeout(resolve, ms));
let socket, id = 0;
const pending = new Map();
async function send(method, params = {}, timeout = 7000) {
  const start = Date.now();
  const test = { method, params, at: new Date().toISOString() };
  report.tests.push(test); save();
  const thisId = ++id;
  try {
    const result = await new Promise((resolve, reject) => {
      const timer = setTimeout(() => { pending.delete(thisId); reject(new Error(`Timeout after ${timeout} ms`)); }, timeout);
      pending.set(thisId, { resolve: value => { clearTimeout(timer); resolve(value); }, reject: error => { clearTimeout(timer); reject(error); } });
      socket.send(JSON.stringify({ id: thisId, method, params }));
    });
    test.ok = true; test.ms = Date.now() - start;
    if (result.data) {
      const filename = `${String(thisId).padStart(2, '0')}-${method.replaceAll('.', '-')}.png`;
      fs.writeFileSync(path.join(out, filename), Buffer.from(result.data, 'base64'));
      test.result = { file: filename, bytes: Buffer.from(result.data, 'base64').length };
    } else test.result = result;
    save(); return result;
  } catch (error) { test.ok = false; test.ms = Date.now() - start; test.error = error.message; save(); return null; }
}
(async () => {
  const base = `http://127.0.0.1:${run.cdp_port}`;
  report.targets = await (await fetch(`${base}/json/list`, { signal: AbortSignal.timeout(5000) })).json();
  report.version = await (await fetch(`${base}/json/version`, { signal: AbortSignal.timeout(5000) })).json();
  save();
  const target = report.targets.find(item => item.type === 'page' && item.url.startsWith('app://grimoire'));
  if (!target) throw new Error('No matching app://grimoire page');
  socket = new WebSocket(target.webSocketDebuggerUrl);
  socket.addEventListener('message', event => {
    const item = JSON.parse(event.data);
    if (item.id && pending.has(item.id)) {
      const task = pending.get(item.id); pending.delete(item.id);
      item.error ? task.reject(new Error(item.error.message)) : task.resolve(item.result);
    } else if (item.method === 'Page.screencastFrame') {
      const filename = `screencast-${report.events.filter(e => e.method === item.method).length}.png`;
      fs.writeFileSync(path.join(out, filename), Buffer.from(item.params.data, 'base64'));
      report.events.push({ method: item.method, file: filename, metadata: item.params.metadata, sessionId: item.params.sessionId });
      socket.send(JSON.stringify({ id: ++id, method: 'Page.screencastFrameAck', params: { sessionId: item.params.sessionId } }));
      save();
    } else if (item.method && /visibility|lifecycle/i.test(item.method)) {
      report.events.push(item); save();
    }
  });
  await new Promise((resolve, reject) => { socket.addEventListener('open', resolve, { once: true }); socket.addEventListener('error', reject, { once: true }); });
  await send('Runtime.evaluate', { expression: `({title:document.title,url:location.href,visibility:document.visibilityState,hidden:document.hidden,hasFocus:document.hasFocus(),innerWidth,innerHeight,outerWidth,outerHeight,screenX,screenY,dpr:devicePixelRatio,screen:{width:screen.width,height:screen.height,availWidth:screen.availWidth,availHeight:screen.availHeight},preview:document.querySelector('.rc-preview')?.innerText,phase:document.querySelector('.rc-action-overlay')?.dataset.visualPhase})`, returnByValue: true });
  await send('Page.getLayoutMetrics');
  await send('Page.enable');
  await send('Page.startScreencast', full ? { format: 'png', everyNthFrame: 1 } : { format: 'png', maxWidth: 800, maxHeight: 600, everyNthFrame: 1 });
  for (let attempt = 0; attempt < 25 && !report.events.some(item => item.method === 'Page.screencastFrame'); attempt++) await delay(200);
  await send('Page.stopScreencast');
  await send('Page.captureScreenshot', { format: 'png', fromSurface: true, captureBeyondViewport: false, ...(full ? {} : { clip: { x: 0, y: 0, width: 160, height: 120, scale: 1 } }) }, 8000);
  await send('Runtime.evaluate', { expression: `({visibility:document.visibilityState,hidden:document.hidden,hasFocus:document.hasFocus(),innerWidth,innerHeight})`, returnByValue: true });
  socket.close();
  report.done = true; save();
  process.stdout.write(JSON.stringify({ out, tests: report.tests.map(item => ({ method: item.method, ok: item.ok, ms: item.ms, error: item.error })), frames: report.events.filter(item => item.method === 'Page.screencastFrame').length }, null, 2) + '\n');
})().catch(error => { report.fatal = error.stack; save(); socket?.close(); process.stderr.write(error.stack + '\n'); process.exitCode = 1; });
