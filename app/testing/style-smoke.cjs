// T063 real Electron/IPC/Host/narrator integration with an isolated fixed model.
const fs = require('node:fs');
const path = require('node:path');
const assert = require('node:assert/strict');
const { spawn, spawnSync } = require('node:child_process');
const { setTimeout: delay } = require('node:timers/promises');
const appDir = path.resolve(__dirname, '..'), repoDir = path.resolve(appDir, '..');
const runId = `run-${Date.now()}`;
const options = { port: 9397, dataDir: path.join(appDir, 'evidence/t063-style', runId, 'data'),
  evidenceDir: path.join(appDir, 'evidence/t063-style', runId), build: true };
for (let i = 2; i < process.argv.length; i++) {
  const flag = process.argv[i];
  if (flag === '--skip-build') options.build = false;
  else if (['--data-dir', '--evidence-dir', '--port'].includes(flag)) {
    const value = process.argv[++i]; if (!value) throw new Error(`Missing ${flag}`);
    if (flag === '--port') options.port = Number(value);
    else options[flag === '--data-dir' ? 'dataDir' : 'evidenceDir'] = path.resolve(repoDir, value);
  } else throw new Error(`Unknown ${flag}`);
}
for (const dir of [options.dataDir, options.evidenceDir]) {
  const relative = path.relative(path.join(appDir, 'evidence/t063-style'), dir);
  assert.ok(relative && !relative.startsWith('..') && !path.isAbsolute(relative), 'Use a new isolated T063 evidence directory');
}
assert.ok(Number.isInteger(options.port) && options.port >= 1024 && options.port <= 65535);
fs.mkdirSync(options.evidenceDir, { recursive: true });
const report = { fixture: 'fake-t063-style', data_dir: options.dataDir, port: options.port, checks: [], screenshots: [] };
const note = (name, detail) => { report.checks.push({ name, passed: true, detail }); process.stdout.write(`PASS ${name}\n`); };
let child, connection, gameId;
async function until(predicate, message, timeout = 30000) {
  const deadline = Date.now() + timeout;
  while (Date.now() < deadline) { try { const value = await predicate(); if (value) return value; } catch { /* bounded readiness wait */ } await delay(100); }
  throw new Error(message);
}
async function connect() {
  const target = await until(async () => {
    const response = await fetch(`http://127.0.0.1:${options.port}/json/list`, { signal: AbortSignal.timeout(1000) });
    return (await response.json()).find(item => item.type === 'page' && item.url.startsWith('app://grimoire'));
  }, 'Isolated app page missing');
  const address = new URL(target.webSocketDebuggerUrl);
  assert.ok(['127.0.0.1', 'localhost'].includes(address.hostname) && Number(address.port) === options.port);
  const socket = new WebSocket(target.webSocketDebuggerUrl), pending = new Map(); let sequence = 0;
  await new Promise((resolve, reject) => { socket.addEventListener('open', resolve, { once: true }); socket.addEventListener('error', reject, { once: true }); });
  socket.addEventListener('message', event => { const response = JSON.parse(event.data), item = pending.get(response.id); if (!item) return;
    pending.delete(response.id); clearTimeout(item.timer); response.error ? item.reject(new Error(response.error.message)) : item.resolve(response.result); });
  return { socket, call(method, params = {}) { return new Promise((resolve, reject) => {
    const id = ++sequence, timer = setTimeout(() => { pending.delete(id); reject(new Error(`${method} timed out`)); }, 15000);
    pending.set(id, { resolve, reject, timer }); socket.send(JSON.stringify({ id, method, params }));
  }); } };
}
async function evaluate(expression) {
  const result = await connection.call('Runtime.evaluate', { expression, awaitPromise: true, returnByValue: true });
  if (result.exceptionDetails) throw new Error(result.exceptionDetails.exception?.description || result.exceptionDetails.text);
  return result.result?.value;
}
async function screenshot(name) {
  const shot = await connection.call('Page.captureScreenshot', { format: 'png', captureBeyondViewport: false, fromSurface: true });
  const filename = path.join(options.evidenceDir, `${name}.png`);
  fs.writeFileSync(filename, Buffer.from(shot.data, 'base64')); report.screenshots.push(filename);
}
async function launch() {
  const env = { ...process.env, DND_APP_TESTING: '1', DND_HOST_ENTRY: 'app/testing/style-fixture-host.py',
    DND_APP_DATA_DIR: options.dataDir, DND_APP_DEBUG_PORT: String(options.port), DND_STYLE_DELAY_MS: '2200' };
  delete env.ELECTRON_RUN_AS_NODE;
  child = spawn(require('electron'), [appDir], { cwd: appDir, env, windowsHide: true, stdio: ['ignore', 'ignore', 'ignore'] });
  connection = await connect();
  await until(() => evaluate("window.host.engine.endpoint().then(e=>e.status==='ready')"), 'Fixed host not ready');
  const safety = await evaluate("window.host.engine.endpoint().then(e=>({adapter:e.health?.narrator?.adapter,model:e.health?.narrator?.model,memoryAuto:e.health?.memory?.auto,memoryAdapter:e.health?.memory?.extractor?.adapter}))");
  assert.equal(safety.adapter, 'fake'); assert.equal(safety.model, report.fixture);
  assert.equal(safety.memoryAuto, false); assert.equal(safety.memoryAdapter, 'fake');
  note('fixed-model-safety', safety);
}
async function stop() {
  if (connection) { try { await evaluate('window.host.app.quit()'); } catch { /* quitting */ } connection.socket.close(); connection = null; }
  if (child && child.exitCode === null && child.signalCode === null) await until(() => child.exitCode !== null || child.signalCode !== null, 'Isolated process did not quit', 15000);
}
const byText = (selector, text) => `Array.from(document.querySelectorAll(${JSON.stringify(selector)})).find(e=>e.textContent.trim()===${JSON.stringify(text)})`;
async function click(expression) {
  await until(() => evaluate(`(()=>{const e=${expression};return Boolean(e&&!e.disabled)})()`), `Control not ready: ${expression}`);
  assert.equal(await evaluate(`(()=>{const e=${expression};if(!e||e.disabled)return false;e.click();return true})()`), true, expression);
}
async function api(route, body) {
  return evaluate(`(async()=>{const e=await window.host.engine.endpoint();const r=await fetch('http://127.0.0.1:'+e.port+${JSON.stringify(route)},{method:${body ? "'POST'" : "'GET'"},headers:{'X-Host-Token':e.token,'Content-Type':'application/json'},${body ? `body:JSON.stringify(${JSON.stringify(body)}),` : ''}});const value=await r.json();if(!r.ok)throw new Error(JSON.stringify(value));return value;})()`);
}
function events() {
  return fs.readFileSync(path.join(options.dataDir, 'games', gameId, 'events.jsonl'), 'utf8').split(/\r?\n/).filter(Boolean).map(line => JSON.parse(line));
}
const calls = () => events().filter(item => item.type === 'model.call_recorded' && item.payload?.input_packet?.narrator_contract === 'narrator/1');
const lastCall = () => calls().at(-1).payload;
async function idle() { await until(() => evaluate('Boolean(document.querySelector(".composer textarea") && !document.querySelector(".composer textarea").disabled)'), 'Composer did not settle'); }
async function setStyle(enabled) {
  await click('document.querySelector(\'button[aria-label="打开设置"]\')');
  await until(() => evaluate('Boolean(document.querySelector(\'input[aria-label="苏丹文风"]\') && !document.querySelector(\'input[aria-label="苏丹文风"]\').disabled)'), 'Style switch missing');
  if (await evaluate('document.querySelector(\'input[aria-label="苏丹文风"]\').checked') !== enabled)
    await click('document.querySelector(\'input[aria-label="苏丹文风"]\')');
  await click(byText('dialog button', '保存设置'));
  await until(() => evaluate(`window.host.settings.get().then(s=>s.rules.narrative_style===${JSON.stringify(enabled ? 'sultan' : 'default')})`), 'Style was not persisted');
  await until(() => evaluate(`!${byText('dialog button', '保存设置')}.disabled`), 'Settings save incomplete');
  await evaluate('document.querySelector(\'input[aria-label="苏丹文风"]\').scrollIntoView({block:"center"})');
  await screenshot(`setting-${enabled ? 'on' : 'off'}-${report.checks.length}`);
  await click('document.querySelector(\'button[aria-label="关闭设置"]\')');
  note(`setting-${enabled ? 'on' : 'off'}`, 'Actual checkbox/form/IPC save');
}
async function submit(text) {
  await idle();
  const before = calls().length;
  await evaluate(`(()=>{const e=document.querySelector('.composer textarea');Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype,'value').set.call(e,${JSON.stringify(text)});e.dispatchEvent(new Event('input',{bubbles:true}));})()`);
  await until(() => evaluate('Boolean(document.querySelector(".composer button[type=submit]") && !document.querySelector(".composer button[type=submit]").disabled)'), 'Input did not become sendable');
  await click('document.querySelector(".composer button[type=submit]")');
  return before;
}
async function finish(before) { await until(() => calls().length > before, 'Narrator call did not record'); await idle(); return lastCall(); }
async function regenerate() { const before = calls().length; await click(byText('article.beat button', '重新生成这一拍')); return finish(before); }
function sameFacts(before, after) {
  for (const key of ['state_slice', 'pending_engine_results', 'standing', 'retrieved', 'input', 'recent_beats', 'active_constraints'])
    assert.deepEqual(after.input_packet[key], before.input_packet[key], `Regeneration changed ${key}`);
}
function styleOf(record) { return record.input_packet.rules.narrative_style || 'default'; }
async function verify() {
  assert.equal(await evaluate('window.host.settings.get().then(s=>s.rules.narrative_style)'), 'default', 'Use a fresh data directory');
  await click(byText('button', '新游戏')); await idle();
  gameId = fs.readdirSync(path.join(options.dataDir, 'games')).find(name => fs.existsSync(path.join(options.dataDir, 'games', name, 'events.jsonl')));
  assert.ok(gameId); report.game_id = gameId;
  const initial = await api('/dnd/state/slice');
  const roll = await api('/dnd/check', { request_id: `t063-check-${Date.now()}`, expected_revision: initial.revision, actor: 'Ada', key: '察觉', dc: 12, origin: 'module' });
  assert.equal(roll.ok, true);
  const first = await finish(await submit('我留在门边，和他聊一句。'));
  assert.equal(styleOf(first), 'default');
  assert.ok(first.input_packet.pending_engine_results.length > 0, 'Baseline must include a real settled engine result');
  const rollEvents = events().filter(item => item.type === 'check.resolved');
  const mechanical = await api('/dnd/state/slice');
  const firstRendered = events().filter(item => item.type === 'narration.rendered').at(-1);
  note('default-beat-with-real-dice', { call_id: first.call_id, settled_results: first.input_packet.pending_engine_results.length, roll_events: rollEvents.length });
  await setStyle(true);
  assert.deepEqual(events().filter(item => item.type === 'narration.rendered').at(-1), firstRendered, 'Switch rewrote old prose');
  const regenerated = await regenerate();
  assert.equal(styleOf(regenerated), 'sultan'); sameFacts(first, regenerated);
  assert.notEqual(regenerated.prompt_rendered_sha256, first.prompt_rendered_sha256);
  assert.deepEqual(events().filter(item => item.type === 'check.resolved'), rollEvents);
  const afterRegen = await api('/dnd/state/slice'); delete mechanical.last_seq; delete afterRegen.last_seq;
  assert.deepEqual(afterRegen, mechanical, 'Style regeneration changed engine state');
  note('regenerate-current-style-keeps-facts-and-dice', { original_call: first.call_id, new_call: regenerated.call_id });
  await screenshot('sultan-regenerated');
  const next = await finish(await submit('我继续留在这里。'));
  assert.equal(styleOf(next), 'sultan'); note('next-beat-current-style', 'Subsequent input uses sultan');
  // Save a new setting while a packet is already streaming, rather than only between calls.
  const pending = await submit('我再说一句，仍留在原地。');
  await until(() => evaluate('Boolean(document.querySelector(".preview-beat"))'), 'In-flight packet did not start');
  await setStyle(false);
  assert.equal(calls().length, pending, 'The setting must save before the active call finishes');
  const inFlight = await finish(pending); assert.equal(styleOf(inFlight), 'sultan');
  note('inflight-style-frozen', 'Switch off during a live fixed-model stream preserves the already-started style');
  const off = await regenerate(); assert.equal(styleOf(off), 'default'); sameFacts(inFlight, off);
  note('switch-off-regeneration', 'Current default selected without touching prior input facts');
  // Existing voice settings are saved from their own panel, then preserved by the new switch.
  await click('document.querySelector(\'button[aria-label="打开设置"]\')');
  await until(() => evaluate('Boolean(document.querySelector(\'input[aria-label="语音表演"]\'))'), 'Voice panel missing');
  await click('document.querySelector(\'input[aria-label="语音表演"]\')');
  await click(byText('dialog button', '保存朗读设置'));
  await until(() => evaluate('window.host.settings.get().then(s=>s.rules.voice_performance===true)'), 'Voice option not saved');
  await click('document.querySelector(\'button[aria-label="关闭设置"]\')');
  await setStyle(true);
  const voiced = await finish(await submit('我说，我会在这里等。'));
  assert.equal(voiced.input_packet.rules.voice_performance, true); assert.equal(styleOf(voiced), 'sultan');
  const voicedProse = events().filter(item => item.type === 'narration.rendered').at(-1).payload;
  assert.equal(voicedProse.npc_lines.length, 2);
  for (const line of voicedProse.npc_lines) assert.equal(Array.from(voicedProse.prose).slice(line.prose_span.start, line.prose_span.end).join(''), line.text);
  assert.ok(voicedProse.speech?.segments?.length >= 2);
  note('voice-and-bilingual-spans-preserved', 'Multi-sentence bilingual utterance and Ada line retain source spans and English voice script');
  await screenshot('sultan-voice-prose');
  const renderedCount = events().filter(item => item.type === 'narration.rendered').length;
  await stop(); await launch();
  assert.equal(await evaluate('window.host.settings.get().then(s=>s.rules.narrative_style)'), 'sultan');
  assert.equal(await evaluate('window.host.settings.get().then(s=>s.rules.voice_performance)'), true);
  await until(() => evaluate(`Boolean(${byText('.game-actions button', '继续')})`), 'Saved game list missing');
  await click(byText('.game-actions button', '继续')); await idle();
  assert.equal(events().filter(item => item.type === 'narration.rendered').length, renderedCount);
  note('new-process-reopen', 'Persisted style and voice restore without generating or changing history');
  await screenshot('reopened-journal');
  // Global scope is deliberate: a new game inherits the application preference.
  await click('document.querySelector(\'button[aria-label="打开冒险手札列表"]\')');
  await until(() => evaluate(`Boolean(${byText('button', '新游戏')})`), 'Library did not open');
  await click(byText('button', '新游戏')); await idle();
  assert.equal(await evaluate('window.host.settings.get().then(s=>s.rules.narrative_style)'), 'sultan');
  const previousGame = gameId;
  gameId = fs.readdirSync(path.join(options.dataDir, 'games')).find(name => name !== previousGame && fs.existsSync(path.join(options.dataDir, 'games', name, 'events.jsonl')));
  assert.ok(gameId); report.second_game_id = gameId;
  const newGameCall = await finish(await submit('我停在门边。'));
  assert.equal(styleOf(newGameCall), 'sultan');
  note('new-game-inherits-setting', 'A new game actually generates with the same persisted sultan preference');
}
(async () => {
  if (options.build) {
    const result = spawnSync(process.execPath, [path.join(appDir, 'node_modules/vite/bin/vite.js'), 'build'], { cwd: appDir, windowsHide: true, encoding: 'utf8' });
    if (result.status !== 0) throw new Error(result.stderr || result.stdout || 'Build failed');
  }
  await launch(); await verify();
})().then(async () => { await stop(); report.passed = true; }).catch(async error => {
  report.passed = false; report.error = error.message;
  try { if (connection) await screenshot('failure'); } catch { /* retain first error */ }
  try { await stop(); } catch { /* leave dedicated process only */ }
  process.exitCode = 1; process.stderr.write(`${error.stack || error.message}\n`);
}).finally(() => {
  fs.writeFileSync(path.join(options.evidenceDir, 'report.json'), JSON.stringify(report, null, 2) + '\n');
  process.stdout.write(`T063_REPORT ${path.join(options.evidenceDir, 'report.json')}\n`);
});
