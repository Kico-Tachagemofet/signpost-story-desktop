// Real Electron + production Host/HTTP/storage using the explicitly fixed T061
// model fixture. No API keys, production saves, or paid generation are used.
const fs = require('node:fs');
const path = require('node:path');
const assert = require('node:assert/strict');
const { spawn, spawnSync } = require('node:child_process');
const { setTimeout: delay } = require('node:timers/promises');

const appDir = path.resolve(__dirname, '..'), repoDir = path.resolve(appDir, '..');
const runId = `run-${Date.now()}`;
const options = { port: 9392, dataDir: path.join(appDir, 'evidence/t061-speech', runId, 'data'),
  evidenceDir: path.join(appDir, 'evidence/t061-speech', runId), build: true, launchOnly: false };
const args = process.argv.slice(2);
for (let index = 0; index < args.length; index += 1) {
  const flag = args[index];
  if (flag === '--skip-build') options.build = false;
  else if (flag === '--launch-only') options.launchOnly = true;
  else if (['--data-dir', '--evidence-dir', '--port'].includes(flag)) {
    const value = args[++index];
    if (!value) throw new Error(`${flag} needs a value`);
    if (flag === '--port') options.port = Number(value);
    else options[flag === '--data-dir' ? 'dataDir' : 'evidenceDir'] = path.resolve(repoDir, value);
  } else throw new Error(`Unknown option ${flag}`);
}
for (const directory of [options.dataDir, options.evidenceDir]) {
  const relative = path.relative(appDir, directory);
  if (!relative || relative.startsWith('..') || path.isAbsolute(relative)) throw new Error('Use a dedicated directory inside app/');
}
if (!Number.isInteger(options.port) || options.port < 1024 || options.port > 65535) throw new Error('Invalid local debug port');
fs.mkdirSync(options.evidenceDir, { recursive: true });
const report = { fixture: 'fake-t061-english-script', data_dir: options.dataDir, port: options.port, checks: [], screenshots: [] };
const note = (name, detail) => { report.checks.push({ name, passed: true, detail }); process.stdout.write(`PASS ${name}\n`); };
let child, connection, transcript = '';

async function until(predicate, message, timeout = 30000) {
  const deadline = Date.now() + timeout;
  while (Date.now() < deadline) {
    try { const value = await predicate(); if (value) return value; } catch { /* wait for the app, not a different test condition */ }
    await delay(150);
  }
  throw new Error(message);
}

async function connect() {
  const target = await until(async () => {
    const response = await fetch(`http://127.0.0.1:${options.port}/json/list`, { signal: AbortSignal.timeout(1000) });
    return (await response.json()).find(item => item.type === 'page' && item.url.startsWith('app://grimoire'));
  }, 'Isolated Electron page did not open');
  const url = new URL(target.webSocketDebuggerUrl);
  assert.ok(['127.0.0.1', 'localhost'].includes(url.hostname) && Number(url.port) === options.port);
  const socket = new WebSocket(target.webSocketDebuggerUrl), pending = new Map();
  let sequence = 0;
  await new Promise((resolve, reject) => { socket.addEventListener('open', resolve, { once: true }); socket.addEventListener('error', reject, { once: true }); });
  socket.addEventListener('message', event => {
    const response = JSON.parse(event.data), ticket = pending.get(response.id);
    if (!ticket) return;
    pending.delete(response.id); clearTimeout(ticket.timer);
    response.error ? ticket.reject(new Error(response.error.message)) : ticket.resolve(response.result);
  });
  return { socket, call(method, params = {}) {
    return new Promise((resolve, reject) => {
      const id = ++sequence;
      const timer = setTimeout(() => { pending.delete(id); reject(new Error(`${method} timed out`)); }, 15000);
      pending.set(id, { resolve, reject, timer }); socket.send(JSON.stringify({ id, method, params }));
    });
  } };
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
  const environment = { ...process.env, DND_APP_TESTING: '1', DND_HOST_ENTRY: 'app/testing/speech-fixture-host.py',
    DND_APP_DATA_DIR: options.dataDir, DND_APP_DEBUG_PORT: String(options.port), DND_SPEECH_DELAY_MS: '900' };
  delete environment.ELECTRON_RUN_AS_NODE;
  child = spawn(require('electron'), [appDir], { cwd: appDir, env: environment, windowsHide: true, stdio: ['ignore', 'pipe', 'pipe'] });
  child.stdout.on('data', bytes => { transcript += bytes.toString(); });
  child.stderr.on('data', bytes => { transcript += bytes.toString(); });
  connection = await connect();
  await until(() => evaluate("window.host.engine.endpoint().then(e => e.status === 'ready')"), 'Fixture host did not become ready');
  const safety = await evaluate("window.host.engine.endpoint().then(e => ({adapter:e.health?.narrator?.adapter, model:e.health?.narrator?.model, memoryAuto:e.health?.memory?.auto, memoryAdapter:e.health?.memory?.extractor?.adapter}))");
  assert.equal(safety.adapter, 'fake'); assert.equal(safety.model, 'fake-t061-english-script');
  assert.equal(safety.memoryAuto, false); assert.equal(safety.memoryAdapter, 'fake');
  note('fixed-model-safety', safety);
}

async function stop() {
  if (connection) {
    try { await evaluate('window.host.app.quit()'); } catch { /* app may already be quitting */ }
    connection.socket.close(); connection = null;
  }
  if (child && child.exitCode === null && child.signalCode === null) {
    await until(() => child.exitCode !== null || child.signalCode !== null, 'Isolated app did not close', 15000);
  }
}

const byText = (selector, text) => `Array.from(document.querySelectorAll(${JSON.stringify(selector)})).find(e=>e.textContent.trim()===${JSON.stringify(text)})`;
async function click(expression) { assert.equal(await evaluate(`(()=>{const e=${expression};if(!e||e.disabled)return false;e.click();return true})()`), true); }
async function setVoice(enabled) {
  await click('document.querySelector(\'button[aria-label="打开设置"]\')');
  await until(() => evaluate('Boolean(document.querySelector(\'input[aria-label="语音表演"]\'))'), 'Voice setting missing');
  const current = await evaluate('document.querySelector(\'input[aria-label="语音表演"]\').checked');
  if (current !== enabled) await click('document.querySelector(\'input[aria-label="语音表演"]\')');
  await click(byText('dialog button', '保存设置'));
  await until(() => evaluate(`window.host.settings.get().then(s=>s.rules.voice_performance===${enabled})`), 'Voice setting was not saved');
  await until(() => evaluate(`Boolean(${byText('dialog button', '保存设置')} && !${byText('dialog button', '保存设置')}.disabled)`), 'Settings save did not finish');
  await screenshot(`setting-${enabled ? 'on' : 'off'}`);
  await click('document.querySelector(\'button[aria-label="关闭设置"]\')');
  note(`setting-${enabled ? 'on' : 'off'}`, 'Saved through actual settings form and IPC');
}

async function input(text) {
  const before = await evaluate('document.querySelectorAll("article.beat").length');
  await until(() => evaluate('Boolean(document.querySelector(".composer textarea") && !document.querySelector(".composer textarea").disabled)'), 'Composer unavailable');
  await evaluate(`(()=>{const e=document.querySelector('.composer textarea');Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype,'value').set.call(e,${JSON.stringify(text)});e.dispatchEvent(new Event('input',{bubbles:true}));})()`);
  await until(() => evaluate('Boolean(document.querySelector(".composer button[type=submit]") && !document.querySelector(".composer button[type=submit]").disabled)'), 'Submit button unavailable');
  await click('document.querySelector(".composer button[type=submit]")');
  let samples = 0;
  const deadline = Date.now() + 30000;
  while (Date.now() < deadline) {
    const state = await evaluate(`({count:document.querySelectorAll('article.beat').length,preview:document.querySelector('.preview-beat p')?.textContent||''})`);
    if (state.preview) { samples += 1; assert.doesNotMatch(state.preview, /\[(?:calm|amused|light chuckle)\]/); }
    if (state.count === before + 1) break;
    await delay(40);
  }
  assert.equal(await evaluate('document.querySelectorAll("article.beat").length'), before + 1, 'Narration did not commit');
  await until(() => evaluate('!document.querySelector(".composer textarea").disabled'), 'Narration did not settle');
  const shown = await evaluate('Array.from(document.querySelectorAll(".beat-body")).at(-1).textContent');
  assert.match(shown, /\[north\]/); assert.match(shown, /他轻笑/);
  assert.doesNotMatch(shown, /\[(?:calm|amused|light chuckle)\]/);
  note(`clean-prose-${before + 1}`, { preview_samples: samples, literal_bracket_preserved: true });
  return before + 1;
}

function clipboardText() {
  const result = spawnSync('powershell.exe', ['-NoProfile', '-Command', '[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new(); Get-Clipboard -Raw'], { encoding: 'utf8', windowsHide: true });
  if (result.status !== 0) throw new Error('Cannot inspect the fixture text just copied to the Windows clipboard');
  return result.stdout.replace(/\r\n/g, '\n').trim();
}

async function verifyCopy(root = 'Array.from(document.querySelectorAll("article.beat .speech-copy")).at(-1)') {
  await evaluate(`(()=>{const d=${root}; if(!d)throw new Error('copy panel missing'); d.open=true; d.scrollIntoView({block:'center'});})()`);
  const keys = await evaluate(`Array.from((${root}).querySelectorAll('select option')).map(e=>e.value)`);
  const expected = {
    narrator: '[calm] Sea air drifts through the old doorway. A sign points north.',
    'dialogue:Leon': '[amused] You remembered.\n\n[light chuckle]',
    'dialogue:Ada': 'You remembered.',
  };
  for (const key of keys) {
    await evaluate(`(()=>{const e=(${root}).querySelector('select');Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype,'value').set.call(e,${JSON.stringify(key)});e.dispatchEvent(new Event('change',{bubbles:true}));})()`);
    await until(() => evaluate(`(${root}).querySelector('textarea').value===${JSON.stringify(expected[key])}`), `Wrong preview for ${key}`);
    await click(`(${root}).querySelector('button[data-speech-track]')`);
    await until(() => evaluate(`(${root}).querySelector('button[data-speech-track]').textContent.includes('已复制')`), 'Clipboard receipt missing');
    assert.equal(clipboardText(), expected[key]);
    note(`clipboard-${key}`, 'Actual Windows clipboard equals only that role’s tagged English text');
  }
  return keys;
}

async function verify() {
  assert.equal(await evaluate('window.host.settings.get().then(s=>s.rules.voice_performance)'), false, 'Use a fresh data directory for a complete smoke run');
  await click(byText('button', '新游戏'));
  await input('我停在门边，和他聊一句。');
  assert.equal(await evaluate('document.querySelector("article.beat .speech-copy").dataset.speechStatus'), 'unavailable');
  note('disabled-new-beat', 'No speech track generated while switch is off');
  await setVoice(true);
  await input('我笑着回应，继续刚才的话。');
  assert.equal(await evaluate('Array.from(document.querySelectorAll("article.beat .speech-copy")).at(-1).dataset.speechStatus'), 'ready');
  assert.deepEqual(await verifyCopy(), ['narrator', 'dialogue:Leon', 'dialogue:Ada']);
  await screenshot('journal-english-copy');
  await click(byText('nav button', '时间线'));
  await until(() => evaluate('Boolean(document.querySelector(".timeline-prose"))'), 'Timeline prose missing');
  assert.doesNotMatch(await evaluate('Array.from(document.querySelectorAll(".timeline-prose")).map(e=>e.textContent).join("\\n")'), /\[(?:calm|amused|light chuckle)\]/);
  await verifyCopy('Array.from(document.querySelectorAll(".speech-copy")).at(-1)');
  await screenshot('timeline-english-copy');
  await click(byText('nav button', '冒险日志'));
  await input('测试缺稿：保留能确认的台词。');
  assert.equal(await evaluate('Array.from(document.querySelectorAll("article.beat .speech-copy")).at(-1).dataset.speechStatus'), 'partial');
  assert.deepEqual(await verifyCopy(), ['dialogue:Leon', 'dialogue:Ada']);
  assert.match(await evaluate('Array.from(document.querySelectorAll("article.beat .speech-copy")).at(-1).textContent'), /不完整/);
  note('partial-no-chinese-fallback', 'Malformed untranslated narrator track omitted; confirmed actors remain');
  await screenshot('partial-script');
  await setVoice(false);
  await input('这拍关闭语音表演，继续阅读。');
  assert.equal(await evaluate('Array.from(document.querySelectorAll("article.beat .speech-copy")).at(-1).dataset.speechStatus'), 'unavailable');
  note('switch-off-reversible', 'New beat has no speech track; old English copies remain saved');
  await setVoice(true);
  await stop();
  await launch();
  assert.equal(await evaluate('window.host.settings.get().then(s=>s.rules.voice_performance)'), true);
  await until(() => evaluate(`Boolean(${byText('.game-actions button', '只读回看')} && !${byText('.game-actions button', '只读回看')}.disabled)`), 'Saved game list did not load after restart');
  await click(byText('.game-actions button', '只读回看'));
  await until(() => evaluate('document.querySelectorAll("article.beat").length===4'), 'Saved beats did not reopen');
  await verifyCopy('Array.from(document.querySelectorAll("article.beat .speech-copy"))[1]');
  note('process-reopen-readonly', 'Same persisted speech tracks and enabled setting restored in a new Electron/Host process');
  await screenshot('reopened-readonly');
}

(async () => {
  if (options.build) {
    const build = spawnSync(process.execPath, [path.join(appDir, 'node_modules/vite/bin/vite.js'), 'build'], { cwd: appDir, windowsHide: true, encoding: 'utf8' });
    if (build.status !== 0) throw new Error(build.stderr || build.stdout || 'Build failed');
  }
  await launch();
  if (options.launchOnly) {
    process.stdout.write(`T061_LAUNCHED ${JSON.stringify({ dataDir: options.dataDir, port: options.port, fixture: report.fixture })}\n`);
    await new Promise(resolve => child.once('exit', resolve));
  } else await verify();
})().then(async () => {
  await stop(); report.passed = true;
}).catch(async error => {
  report.passed = false; report.error = error.message;
  try { if (connection) await screenshot('failure'); } catch { /* preserve the original failure */ }
  try { await stop(); } catch { /* process details remain in the transcript */ }
  process.exitCode = 1; process.stderr.write(`${error.stack || error.message}\n`);
}).finally(() => {
  fs.writeFileSync(path.join(options.evidenceDir, 'report.json'), JSON.stringify(report, null, 2) + '\n');
  // Do not persist raw process output: host bootstrap diagnostics can contain sensitive configuration.
  process.stdout.write(`T061_REPORT ${path.join(options.evidenceDir, 'report.json')}\n`);
});
