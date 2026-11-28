// T062: actual Electron Audio events + real local HTTP provider/translator.
// Uses only explicit fixture credentials and isolated data; never real accounts.
const fs = require('node:fs');
const path = require('node:path');
const assert = require('node:assert/strict');
const { spawn, spawnSync } = require('node:child_process');
const { setTimeout: delay } = require('node:timers/promises');
const appDir = path.resolve(__dirname, '..'), repoDir = path.resolve(appDir, '..');
const runId = `run-${Date.now()}`;
const options = { port: 9412, upstreamPort: 9422, dataDir: path.join(appDir, 'evidence/t062-voice', runId, 'data'),
  evidenceDir: path.join(appDir, 'evidence/t062-voice', runId), build: true, launchOnly: false, scenario: 'ordinary' };
const args = process.argv.slice(2);
for (let i = 0; i < args.length; i++) {
  const flag = args[i];
  if (flag === '--skip-build') options.build = false;
  else if (flag === '--launch-only') options.launchOnly = true;
  else if (['--port', '--upstream-port', '--data-dir', '--evidence-dir', '--scenario'].includes(flag)) {
    const value = args[++i]; if (!value) throw new Error(`${flag} needs a value`);
    if (flag === '--port') options.port = Number(value);
    else if (flag === '--upstream-port') options.upstreamPort = Number(value);
    else if (flag === '--scenario') options.scenario = value;
    else options[flag === '--data-dir' ? 'dataDir' : 'evidenceDir'] = path.resolve(repoDir, value);
  } else throw new Error(`Unknown option ${flag}`);
}
for (const directory of [options.dataDir, options.evidenceDir]) {
  const relative = path.relative(appDir, directory);
  if (!relative || relative.startsWith('..') || path.isAbsolute(relative)) throw new Error('Use isolated data inside app/');
}
for (const port of [options.port, options.upstreamPort]) if (!Number.isInteger(port) || port < 1024 || port > 65535) throw new Error('Invalid local port');
if (!['ordinary', 'runtime'].includes(options.scenario)) throw new Error('Unknown fixture scenario');
fs.mkdirSync(options.evidenceDir, { recursive: true });
const report = { fixture: 'fake-t062-dialogue-only', data_dir: options.dataDir, checks: [], screenshots: [], audio_events: [] };
const note = (name, detail) => { report.checks.push({ name, passed: true, detail }); process.stdout.write(`PASS ${name}\n`); };
let child, connection, gateway, ordinaryGame;

async function until(predicate, message, timeout = 30000) {
  const deadline = Date.now() + timeout;
  while (Date.now() < deadline) { try { const value = await predicate(); if (value) return value; } catch {} await delay(100); }
  throw new Error(message);
}
async function connect() {
  const target = await until(async () => {
    const response = await fetch(`http://127.0.0.1:${options.port}/json/list`, { signal: AbortSignal.timeout(1000) });
    return (await response.json()).find(item => item.type === 'page' && item.url.startsWith('app://grimoire'));
  }, 'Isolated Electron page did not open');
  const socket = new WebSocket(target.webSocketDebuggerUrl), tickets = new Map(); let sequence = 0;
  await new Promise((resolve, reject) => { socket.addEventListener('open', resolve, { once: true }); socket.addEventListener('error', reject, { once: true }); });
  socket.addEventListener('message', event => {
    const response = JSON.parse(event.data), ticket = tickets.get(response.id); if (!ticket) return;
    tickets.delete(response.id); clearTimeout(ticket.timer);
    response.error ? ticket.reject(new Error(response.error.message)) : ticket.resolve(response.result);
  });
  return { socket, call(method, params = {}) { return new Promise((resolve, reject) => {
    const id = ++sequence, timer = setTimeout(() => { tickets.delete(id); reject(new Error(`${method} timed out`)); }, 15000);
    tickets.set(id, { resolve, reject, timer }); socket.send(JSON.stringify({ id, method, params }));
  }); } };
}
async function evaluate(expression, userGesture = false) {
  const result = await connection.call('Runtime.evaluate', { expression, awaitPromise: true, returnByValue: true, userGesture });
  if (result.exceptionDetails) throw new Error(result.exceptionDetails.exception?.description || result.exceptionDetails.text);
  return result.result?.value;
}
async function screenshot(name) {
  const result = await connection.call('Page.captureScreenshot', { format: 'png', captureBeyondViewport: false, fromSurface: true });
  const filename = path.join(options.evidenceDir, `${name}.png`); fs.writeFileSync(filename, Buffer.from(result.data, 'base64')); report.screenshots.push(filename);
}
async function instrumentAudio() {
  await evaluate(`(()=>{const Original=window.Audio;window.__voiceTest={audios:[],events:[]};window.Audio=function(...args){const a=new Original(...args),id=window.__voiceTest.audios.length;window.__voiceTest.audios.push(a);for(const name of ['loadeddata','playing','pause','ended','error'])a.addEventListener(name,()=>window.__voiceTest.events.push({id,event:name,duration:Number.isFinite(a.duration)?a.duration:null,time:a.currentTime,src:a.src}));return a;};window.Audio.prototype=Original.prototype;})()`);
  await evaluate(`(()=>{const element=document.querySelector('.app');let fiber=element?.[Object.getOwnPropertyNames(element).find(k=>k.startsWith('__reactFiber$'))];let controller;for(let i=0;fiber&&i<30;i++,fiber=fiber.return){const values=[fiber.memoizedProps?.value,fiber.pendingProps?.value,fiber.alternate?.memoizedProps?.value];const value=values.find(v=>v&&typeof v.playBeat==='function'&&v.client);if(value){controller=value;break;}}if(!controller){window.__voiceTest.trace=[{kind:'trace-unavailable',reason:'React context was not available to optional fixture observer'}];return;}const client=controller.client,trace=[];window.__voiceTest.trace=trace;const add=(kind,data)=>trace.push({time:Date.now(),kind,...data});const frame=client.frame;client.frame=function(f,e){if(f.frame==='engine.status'||f.event?.type==='narration.rendered')add('frame',{frame:f.frame,id:f.event?.event_id,seq:f.event?.seq,last_seq:f.last_seq,floor:this.streamLiveFloor,exists:this.snapshot.events.some(x=>x.event_id===f.event?.event_id),connected:this.snapshot.connected,loading:this.snapshot.loading});return frame.call(this,f,e);};const ingest=client.ingest;client.ingest=function(items,history){for(const e of items)if(e.type==='narration.rendered')add('ingest',{id:e.event_id,seq:e.seq,history:!!history});return ingest.call(this,items,history);};const auto=controller.autoplayEvent;controller.autoplayEvent=function(e){add('auto-before',{id:e.event_id,enabled:this.settings.speech.enabled,autoplay:this.settings.speech.autoplay,status:this.snapshot.status,current:!!this.current,seen:this.seenAuto.has(e.game_id+':'+e.branch_id+':'+e.event_id),queue:this.queue.length});const r=auto.call(this,e);add('auto-after',{status:this.snapshot.status,current:!!this.current,queue:this.queue.length});return r;};const configure=controller.configure;controller.configure=function(s,o){add('configure',{enabled:s?.speech?.enabled,autoplay:s?.speech?.autoplay,narration:s?.speech?.narration});return configure.call(this,s,o);};})()`);
}
async function launch(scenario = options.scenario) {
  const environment = { ...process.env, DND_APP_TESTING: '1', DND_HOST_ENTRY: 'app/testing/voice-fixture-host.py', DND_APP_DATA_DIR: options.dataDir,
    DND_APP_DEBUG_PORT: String(options.port), DND_FIXTURE_VOICE_UPSTREAM_PORT: String(options.upstreamPort), DND_FIXTURE_VOICE_SCENARIO: scenario };
  delete environment.ELECTRON_RUN_AS_NODE;
  child = spawn(require('electron'), [appDir], { cwd: appDir, env: environment, windowsHide: true, stdio: ['ignore', 'ignore', 'ignore'] });
  connection = await connect();
  await evaluate(`document.title=${JSON.stringify(`路标台 · T062语音验收 · ${options.port}`)}`);
  await until(() => evaluate("window.host.engine.endpoint().then(e=>e.status==='ready')"), 'Fixture host did not become ready', 45000);
  const info = await evaluate('window.host.app.info()');
  assert.equal(path.resolve(info.dataDir), path.resolve(options.dataDir)); assert.equal(info.testing, true);
  const safety = await evaluate('window.host.engine.endpoint().then(e=>({adapter:e.health?.narrator?.adapter,model:e.health?.narrator?.model,memoryAuto:e.health?.memory?.auto,memoryAdapter:e.health?.memory?.extractor?.adapter}))');
  assert.equal(safety.adapter, 'fake'); assert.equal(safety.model, report.fixture); assert.equal(safety.memoryAuto, false); assert.equal(safety.memoryAdapter, 'fake');
  gateway = JSON.parse(fs.readFileSync(path.join(options.dataDir, 'fixture-voice-info.json'), 'utf8'));
  assert.equal(new URL(gateway.upstream_url).hostname, '127.0.0.1');
  await instrumentAudio(); note(`isolated-${scenario}-startup`, safety);
}
async function stop() {
  if (connection) {
    try { report.audio_events.push(...await evaluate('window.__voiceTest?.events || []')); report.trace ||= []; report.trace.push(...await evaluate('window.__voiceTest?.trace || []')); await evaluate('window.host.app.quit()'); } catch {}
    connection.socket.close(); connection = null;
  }
  if (child?.exitCode === null && child.signalCode === null) await until(() => child.exitCode !== null || child.signalCode !== null, 'Fixture app did not close', 15000);
}
const byText = (selector, text) => `Array.from(document.querySelectorAll(${JSON.stringify(selector)})).find(e=>e.textContent.trim()===${JSON.stringify(text)})`;
async function click(expression) { assert.equal(await evaluate(`(()=>{const e=${expression};if(!e||e.disabled)return false;e.click();return true;})()`, true), true, `Cannot click ${expression}`); }
async function setValue(selector, value) {
  await evaluate(`(()=>{const e=document.querySelector(${JSON.stringify(selector)});if(!e)throw new Error('Missing input');const proto=e.tagName==='SELECT'?HTMLSelectElement.prototype:e.tagName==='TEXTAREA'?HTMLTextAreaElement.prototype:HTMLInputElement.prototype;Object.getOwnPropertyDescriptor(proto,'value').set.call(e,${JSON.stringify(value)});e.dispatchEvent(new Event(e.tagName==='SELECT'?'change':'input',{bubbles:true}));})()`, true);
}
async function toggle(label, checked) {
  const selector = `input[aria-label="${label}"]`;
  if (await evaluate(`document.querySelector(${JSON.stringify(selector)}).checked`) !== checked) await click(`document.querySelector(${JSON.stringify(selector)})`);
}
async function openSettings() {
  await click('document.querySelector(\'button[aria-label="打开设置"]\')');
  await until(() => evaluate('Boolean(document.querySelector(".voice-settings"))'), 'Voice settings missing');
  await until(() => evaluate('Boolean(document.querySelector(\'input[aria-label="启用朗读"]\') && !document.querySelector(\'input[aria-label="启用朗读"]\').disabled)'), 'Voice settings did not load');
  await evaluate('document.querySelector(".voice-settings").open=true');
}
async function saveVoice() {
  await click(byText('.voice-settings button', '保存朗读设置'));
  // Let the actual click's React state commit before checking its completion;
  // otherwise a fast test can mistake the previous enabled button for success.
  await delay(25);
  await until(() => evaluate(`Boolean(${byText('.voice-settings button', '保存朗读设置')} && !${byText('.voice-settings button', '保存朗读设置')}.disabled)`), 'Voice settings save did not finish');
  const error = await evaluate('document.querySelector(".voice-settings .field-error")?.textContent || ""'); assert.equal(error, '');
}
async function closeSettings() { await click('document.querySelector(\'button[aria-label="关闭设置"]\')'); await until(() => evaluate('!document.querySelector(\'dialog[aria-label="设置"]\')'), 'Settings dialog did not close'); }
async function stats() { return (await fetch(`${gateway.upstream_url}/fixture/stats`)).json(); }
async function control(patch) { return fetch(`${gateway.upstream_url}/fixture/control`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(patch) }); }
async function input(text) {
  const before = await evaluate('document.querySelectorAll("article.beat").length');
  await until(() => evaluate('Boolean(document.querySelector(".composer textarea") && !document.querySelector(".composer textarea").disabled)'), 'Composer not ready');
  await setValue('.composer textarea', text);
  await click('document.querySelector(".composer button[type=submit]")');
  await until(() => evaluate(`document.querySelectorAll('article.beat').length===${before + 1} && !document.querySelector('.composer textarea').disabled`), 'Beat did not finish');
  return before + 1;
}
const latestBeat = 'Array.from(document.querySelectorAll("article.beat")).at(-1)';
const paragraphButton = (index, root = latestBeat) => `(${root}).querySelectorAll('.beat-body p .paragraph-speaker')[${index}]`;
async function waitPlaying(previous = 0) {
  await until(() => evaluate(`window.__voiceTest.events.filter(e=>e.event==='playing').length>${previous}`), 'No actual Audio playing event');
  const event = await evaluate("window.__voiceTest.events.filter(e=>e.event==='playing').at(-1)");
  assert.ok(event.duration > 0 && event.src.startsWith('blob:'), 'Audio must decode a Blob and report duration');
  assert.ok(await evaluate('window.__voiceTest.audios.filter(a=>!a.paused && !a.ended).length<=1'));
  return event;
}
async function stopAudio() { const button = await evaluate(`Boolean(${byText('.voice-status button', '停止')})`); if (button) await click(byText('.voice-status button', '停止')); }
async function playingCount() { return evaluate("window.__voiceTest.events.filter(e=>e.event==='playing').length"); }
async function endpointEvents() {
  return evaluate("window.host.engine.endpoint().then(async e=>{const r=await fetch('http://127.0.0.1:'+e.port+'/events?limit=1000',{headers:{'X-Host-Token':e.token}});return (await r.json()).events})");
}

async function ordinary() {
  const initial = await evaluate('window.host.settings.get()');
  for (const key of ['enabled', 'autoplay', 'narration']) assert.equal(initial.speech[key], false, 'Use a fresh fixture directory');
  await click(byText('button', '新游戏')); await input('我在门边和他聊一句。');
  const events = await endpointEvents(); ordinaryGame = events.find(event => event.type === 'narration.rendered').game_id;
  assert.equal((await stats()).tts_calls, 0); assert.equal((await stats()).translation_calls, 0);
  note('default-off-no-audio', 'No TTS or translation until explicit enable and play');

  await openSettings(); await toggle('启用朗读', true);
  await evaluate('document.querySelector(".voice-connection").open=true');
  await setValue('input[aria-label="ElevenLabs API 密钥"]', 't062-fixture-voice-key');
  await click(byText('.voice-settings button', '保存并读取声音'));
  await until(() => evaluate('document.querySelector(".voice-connection").textContent.includes("3 个声音")'), 'Voice catalog did not paginate');
  await setValue('select[aria-label="default 声音"]', 'fixture-a');
  await setValue('select[aria-label="narrator 声音"]', 'fixture-n');
  await setValue('select[aria-label="Ada 声音"]', 'fixture-k');
  await evaluate('document.querySelector(".voice-advanced").open=true'); await toggle('语音表演', true);
  await saveVoice(); await screenshot('voice-settings'); await closeSettings();
  const connected = await stats(); assert.equal(connected.voices_calls, 2); assert.equal(connected.tts_calls, 0);
  assert.equal(fs.readFileSync(path.join(options.dataDir, 'settings/settings.json'), 'utf8').includes('t062-fixture-voice-key'), false);
  note('secure-key-and-paged-catalog', 'Local secure key reference; two read-only pages, no synthesis while connecting');

  let played = await playingCount(); await click(paragraphButton(1)); await waitPlaying(played);
  assert.match(await evaluate('document.querySelector(".voice-status").textContent'), /Leon/);
  assert.equal((await stats()).translation_calls, 0);
  await click(byText('.voice-status button', '暂停')); assert.equal(await evaluate('document.querySelector(".voice-status").dataset.audioStatus'), 'paused');
  await click(byText('.voice-status button', '继续播放'));
  played = await playingCount(); await click(paragraphButton(2)); await waitPlaying(played);
  assert.match(await evaluate('document.querySelector(".voice-status").textContent'), /Ada/);
  assert.ok(await evaluate('window.__voiceTest.audios.filter(a=>!a.paused && !a.ended).length<=1'));
  await stopAudio();
  note('paragraph-switch-and-pause', 'Real decoded Audio events, single live player, role-specific English, no narration translation');

  const afterFirst = await stats();
  played = await playingCount(); await click(paragraphButton(1)); await waitPlaying(played); await stopAudio();
  assert.equal((await stats()).tts_calls, afterFirst.tts_calls);
  note('same-source-cache', 'Replaying an existing paragraph did not send another synthesis request');

  await input('我轻笑着继续回应。');
  played = await playingCount();
  await click(`(${latestBeat}).querySelector('button[aria-label="朗读这一拍"]')`);
  await until(() => evaluate(`window.__voiceTest.events.filter(e=>e.event==='playing').length>=${played + 3}`), 'Whole beat did not play all three actor segments');
  await until(() => evaluate('!document.querySelector(".voice-status")'), 'Whole beat did not finish');
  assert.equal((await stats()).translation_calls, 0);
  const actorCalls = (await stats()).tts.slice(-3);
  assert.deepEqual(actorCalls.map(call => call.voice_id), ['fixture-a', 'fixture-k', 'fixture-a']);
  note('whole-beat-ordered-dialogue-only', 'Three role segments play in prose order; narrator remains off');

  await openSettings(); await toggle('启用旁白', true); await saveVoice(); await closeSettings();
  const beforeMissing = await stats(); await click(paragraphButton(0));
  await until(() => evaluate('document.querySelector(".voice-status")?.textContent.includes("独立的旁白翻译模型")'), 'Missing translator did not explain configuration');
  assert.equal((await stats()).translation_calls, beforeMissing.translation_calls); await stopAudio();
  note('missing-translator-no-fallback', 'No actor-model fallback or TTS; clear independent-model configuration message');

  await openSettings(); await evaluate('document.querySelector(".voice-translation").open=true');
  await setValue('select[aria-label="翻译连接"]', '__new__'); await setValue('input[aria-label="翻译连接名称"]', 'fixture-translation');
  await setValue('input[aria-label="翻译接口地址"]', gateway.translation_url); await setValue('input[aria-label="翻译模型"]', 'fixture-small');
  await saveVoice();
  assert.deepEqual(await evaluate('window.host.settings.get().then(s=>s.roles.beat)'), initial.roles.beat);
  await screenshot('independent-translation-settings'); await closeSettings();
  played = await playingCount(); await click(paragraphButton(0)); await waitPlaying(played);
  const narrationStats = await stats(); assert.equal(narrationStats.translation_calls, beforeMissing.translation_calls + 1);
  assert.equal(narrationStats.translations.at(-1).model, 'fixture-small'); assert.equal(narrationStats.tts.at(-1).voice_id, 'fixture-n');
  assert.doesNotMatch(narrationStats.tts.at(-1).body.text, /[\p{Script=Han}]/u);
  await screenshot('english-narration-playing'); await stopAudio();
  note('on-demand-small-model-then-v4', 'Independent real loopback translation runs once, then English-only narrator synthesis');

  const beforeRate = await stats();
  played = await playingCount(); await click(paragraphButton(0)); await waitPlaying(played);
  const activeAudio = await evaluate('window.__voiceTest.audios.length-1');
  await openSettings(); await evaluate('document.querySelector(".voice-advanced").open=true'); await setValue('input[aria-label="播放倍速"]', '1.25'); await saveVoice(); await closeSettings();
  assert.equal(await evaluate('window.__voiceTest.audios.length-1'), activeAudio, 'rate-only save must retain the current Audio');
  assert.equal(await evaluate(`window.__voiceTest.audios[${activeAudio}].paused`), false, 'rate-only save must not pause active playback');
  assert.equal(await evaluate('window.__voiceTest.audios.at(-1).playbackRate'), 1.25); await stopAudio();
  assert.equal((await stats()).tts_calls, beforeRate.tts_calls); assert.equal((await stats()).translation_calls, beforeRate.translation_calls);
  note('local-rate-no-resynthesis', 'Playback rate changes Audio only; translation and TTS counters unchanged');

  await openSettings(); await evaluate('document.querySelector(".voice-connection").open=true');
  await setValue('select[aria-label="Leon 声音"]', 'fixture-k'); await saveVoice(); await closeSettings();
  await control({ fail_next_tts: true });
  const beforeFailure = await stats(); await click(paragraphButton(1));
  await until(() => evaluate('document.querySelector(".voice-status")?.textContent.includes("上次生成结果未确认")'), 'Uncertain result message missing');
  assert.equal((await stats()).tts_calls, beforeFailure.tts_calls + 1);
  await click(paragraphButton(1)); await delay(250);
  assert.equal((await stats()).tts_calls, beforeFailure.tts_calls + 1, 'ordinary repeat must not generate again after an unknown outcome');
  played = await playingCount();
  await evaluate(`(()=>{const b=${byText('.voice-status button', '重新生成（新请求）')};if(!b)throw new Error('Explicit retry missing');b.click();b.click();})()`, true);
  await waitPlaying(played); await stopAudio();
  assert.equal((await stats()).tts_calls, beforeFailure.tts_calls + 2);
  note('unknown-result-explicit-retry', 'Unconfirmed generation does not repeat on ordinary clicks; explicit double-click submits only one new generation');
  await openSettings(); await evaluate('document.querySelector(".voice-connection").open=true');
  await setValue('select[aria-label="Leon 声音"]', ''); await saveVoice(); await closeSettings();

  await openSettings(); await toggle('启用旁白', false); await toggle('自动播放新一拍', true); await saveVoice(); await closeSettings();
  const beforeAuto = await stats(); played = await playingCount(); await input('这一拍测试新提交后的自动朗读。');
  await waitPlaying(played); await until(() => evaluate('!document.querySelector(".voice-status")'), 'Automatic queue did not finish');
  assert.equal((await stats()).tts_calls, beforeAuto.tts_calls + 3); assert.equal((await stats()).translation_calls, beforeAuto.translation_calls);
  note('new-commit-autoplay', 'Only the newly committed beat starts its actor playlist automatically');

  const beforeHistory = await stats(); await click(byText('nav button', '时间线')); await delay(400);
  assert.equal((await stats()).tts_calls, beforeHistory.tts_calls); assert.equal(await evaluate('window.__voiceTest.audios.some(a=>!a.paused && !a.ended)'), false);
  const timeline = 'Array.from(document.querySelectorAll(".timeline-prose")).at(-1)';
  played = await playingCount(); await click(`(${timeline}).querySelectorAll('.paragraph-speaker')[1]`); await waitPlaying(played); await stopAudio();
  note('history-manual-only', 'Opening history is silent; explicitly clicking its paragraph plays saved English audio');

  await stop(); await launch();
  const beforeReopen = await stats(); await delay(500); assert.equal((await stats()).tts_calls, beforeReopen.tts_calls);
  await until(() => evaluate(`Boolean(${byText('.game-actions button', '只读回看')})`), 'Saved game list missing');
  await click(byText('.game-actions button', '只读回看'));
  await until(() => evaluate('document.querySelectorAll("article.beat").length===3'), 'Read-only history did not reopen');
  await delay(400); assert.equal(await playingCount(), 0);
  played = await playingCount(); await click(paragraphButton(1)); await waitPlaying(played); await stopAudio();
  assert.equal((await stats()).tts_calls, beforeReopen.tts_calls);
  await openSettings(); await evaluate('document.querySelector(".voice-connection").open=true');
  assert.match(await evaluate('document.querySelector(\'select[aria-label="default 声音"]\').selectedOptions[0].textContent'), /Leon · Test voice/);
  await screenshot('reopen-voice-names'); await closeSettings();
  note('reopen-cache-no-auto-and-names', 'Saved enabled/autoplay settings do not resume old speech; cache and friendly voice names persist');
}

async function runtime() {
  await stop(); await launch('runtime');
  await until(() => evaluate("Array.from(document.querySelectorAll('.game-row')).some(e=>e.textContent.includes('voice-runtime'))"), 'Prepared runtime game missing');
  await click("Array.from(document.querySelectorAll('.game-row')).find(e=>e.textContent.includes('voice-runtime')).querySelector('.game-actions button')");
  await until(() => evaluate('Boolean(document.querySelector(\'section[aria-label="整轮阅读门"] .runtime-prose .paragraph-speaker\'))'), 'Runtime source playback buttons missing', 45000);
  assert.equal(await playingCount(), 0, 'Prepared saved runtime narration must not auto-play');
  const before = await playingCount();
  await click('document.querySelectorAll(\'section[aria-label="整轮阅读门"] .runtime-prose .paragraph-speaker\')[1]');
  await waitPlaying(before); assert.match(await evaluate('document.querySelector(".voice-status").textContent'), /Leon/);
  assert.ok(await evaluate('Boolean(document.querySelector(\'section[aria-label="整轮阅读门"] [data-audio-active="true"]\'))'));
  await screenshot('runtime-gate-playing'); await stopAudio();
  note('real-runtime-reading-gate', 'Production Host-prepared saved round -> actual runtime paragraph button -> source-bound English -> decoded Audio playing event');
}

(async () => {
  if (options.build) {
    const build = spawnSync(process.execPath, [path.join(appDir, 'node_modules/vite/bin/vite.js'), 'build'], { cwd: appDir, windowsHide: true, encoding: 'utf8' });
    if (build.status !== 0) throw new Error(build.stderr || build.stdout || 'Build failed');
  }
  await launch();
  if (options.launchOnly) { process.stdout.write(`T062_LAUNCHED ${JSON.stringify({ dataDir: options.dataDir, port: options.port, upstreamPort: options.upstreamPort })}\n`); await new Promise(resolve => child.once('exit', resolve)); }
  else { await ordinary(); await runtime(); report.upstream = await stats(); }
})().then(async () => { await stop(); report.passed = true; }).catch(async error => {
  report.passed = false; report.error = error.message;
  try { if (connection) await screenshot('failure'); } catch {}
  try { await stop(); } catch {}
  process.exitCode = 1; process.stderr.write(`${error.stack || error.message}\n`);
}).finally(() => {
  fs.writeFileSync(path.join(options.evidenceDir, 'report.json'), JSON.stringify(report, null, 2) + '\n');
  process.stdout.write(`T062_REPORT ${path.join(options.evidenceDir, 'report.json')}\n`);
});
