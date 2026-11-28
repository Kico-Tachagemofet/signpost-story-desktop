// Reuse the existing visible UI sequence, then independently verify production
// call records and their exact prose/read-gate binding from the isolated save.
// The reused driver's old `model_calls:0` report is kept explicitly as raw UI
// output, never used as the C5 call-count result.
const fs = require('node:fs');
const path = require('node:path');
const crypto = require('node:crypto');
const { spawn } = require('node:child_process');
const repoDir = path.resolve(__dirname, '../../..');
let runId;
for (let i = 2; i < process.argv.length; i += 1) {
  if (process.argv[i] === '--run-id') runId = process.argv[++i];
  else throw new Error(`Unknown option: ${process.argv[i]}`);
}
if (!/^c5-narrator-[a-zA-Z0-9_-]+$/.test(runId || '')) throw new Error('Provide the run-id printed by c5-narrator-launch');
const evidenceDir = path.join(repoDir, 'app/evidence/t057-c5-narrator', runId);
const run = JSON.parse(fs.readFileSync(path.join(evidenceDir, 'run.json'), 'utf8'));
const expectedData = path.join(repoDir, 'app', `.testdata-${runId}`);
if (path.resolve(run.data_dir) !== expectedData || run.host_entry !== 'app/testing/combat_v1/c5-narrator-host.py') throw new Error('Manifest is not this isolated production-narrator fixture');
const rawReport = path.join(evidenceDir, 'raw-ui-sequence-report.json');
const reportPath = path.join(evidenceDir, 'production-narrator-ui-report.json');
const checks = [];
const check = (ok, label) => {
  checks.push({ ok: Boolean(ok), label });
  process.stdout.write(`${ok ? 'OK' : 'FAIL'} ${label}\n`);
  if (!ok) throw new Error(label);
};
async function watchFinalComposer(port) {
  // Read-only DOM observer: the reused driver quits Electron after its final
  // screenshot, so capture the final composer before that quit occurs.
  let target;
  const deadline = Date.now() + 40000;
  while (!target && Date.now() < deadline) {
    try {
      const response = await fetch(`http://127.0.0.1:${port}/json/list`, { signal: AbortSignal.timeout(2000) });
      target = (await response.json()).find(row => row.type === 'page' && row.url.startsWith('app://grimoire'));
    } catch { /* launcher may still be starting */ }
    if (!target) await new Promise(resolve => setTimeout(resolve, 150));
  }
  if (!target) throw new Error('No isolated app page for composer observation');
  const socket = new WebSocket(target.webSocketDebuggerUrl);
  const pending = new Map();
  let nextId = 0;
  const watcher = { latest: null, close: () => { try { socket.close(); } catch { /* already closed */ } } };
  socket.addEventListener('message', event => {
    const message = JSON.parse(event.data);
    if (message.id && pending.has(message.id)) {
      const entry = pending.get(message.id); pending.delete(message.id);
      clearTimeout(entry.timer);
      if (message.error) entry.reject(new Error(message.error.message)); else entry.resolve(message.result);
    } else if (message.method === 'Runtime.bindingCalled' && message.params?.name === '__c5ComposerSnapshot') {
      watcher.latest = JSON.parse(message.params.payload);
    }
  });
  await new Promise((resolve, reject) => {
    socket.addEventListener('open', resolve, { once: true });
    socket.addEventListener('error', () => reject(new Error('Composer observer connection failed')), { once: true });
  });
  const send = (method, params = {}) => new Promise((resolve, reject) => {
    const id = ++nextId;
    const timer = setTimeout(() => { pending.delete(id); reject(new Error(`Composer observer timeout: ${method}`)); }, 10000);
    pending.set(id, { resolve, reject, timer });
    socket.send(JSON.stringify({ id, method, params }));
  });
  await send('Runtime.enable');
  await send('Runtime.addBinding', { name: '__c5ComposerSnapshot' });
  await send('Runtime.evaluate', { expression: `(() => {
    let sawCombat = Boolean(document.querySelector('.runtime-combat'));
    let timer;
    const capture = () => {
      if (document.querySelector('.runtime-combat')) { sawCombat = true; return; }
      const composer = document.querySelector('.composer');
      if (!sawCombat || !composer?.querySelector('textarea:not(:disabled)')) return;
      window.__c5ComposerSnapshot(JSON.stringify({
        composer_error: composer.querySelector('.composer-error')?.textContent?.trim() || '',
        status_has_error: Boolean(composer.querySelector('.statusbar.error')),
        status_text: composer.querySelector('.statusbar')?.textContent?.trim() || '',
        runtime_panel_absent: true, textarea_enabled: true,
      }));
    };
    new MutationObserver(() => { clearTimeout(timer); timer = setTimeout(capture, 80); })
      .observe(document.documentElement, { childList: true, subtree: true, attributes: true, characterData: true });
    capture();
    return true;
  })()`, returnByValue: true });
  return watcher;
}
const childExit = () => new Promise((resolve, reject) => {
  const child = spawn(process.execPath, [path.join(__dirname, 'drive-advance-smoke.cjs'),
    '--port', String(run.cdp_port), '--data-dir', run.data_dir,
    '--out', path.join(evidenceDir, 'screenshots'), '--report', rawReport],
    { cwd: repoDir, windowsHide: true, stdio: 'inherit' });
  child.once('error', reject);
  child.once('exit', code => resolve(code));
});

(async () => {
  const report = { ...run, checks, generated_at: new Date().toISOString() };
  let composerWatcher;
  try {
    composerWatcher = await watchFinalComposer(run.cdp_port);
    check(await childExit() === 0, 'existing visible UI sequence completes through failure, retry, round two and victory');
    const raw = JSON.parse(fs.readFileSync(rawReport, 'utf8'));
    report.ui_steps = raw.steps;
    report.renderer_errors = raw.renderer_errors;
    report.console_errors = raw.console_errors;
    report.screenshots = raw.screenshots;
    report.gate_prose = raw.gate_prose;
    check(raw.steps.every(step => step.ok), 'every visible UI step passes');
    check(raw.renderer_errors.length === 0 && raw.console_errors.length === 0, 'renderer and console have no errors');
    report.final_composer = composerWatcher.latest;
    check(composerWatcher.latest?.textarea_enabled && composerWatcher.latest?.runtime_panel_absent
      && composerWatcher.latest.composer_error === '' && composerWatcher.latest.status_has_error === false,
      'after victory the enabled exploration composer contains no stale narrative failure text');
    const gameDir = path.join(run.data_dir, 'games', 'g-k3b4-advance');
    const events = fs.readFileSync(path.join(gameDir, 'events.jsonl'), 'utf8').trim().split(/\r?\n/).map(line => JSON.parse(line));
    const records = events.filter(e => e.type === 'model.call_recorded');
    const narrations = events.filter(e => e.type === 'narration.rendered' && e.payload.runtime_round);
    report.model_calls = records.length;
    report.model_call_records = records.map(e => ({ event_id: e.event_id, engine_revision: e.engine_revision,
      call_id: e.call_id, provider: e.payload.provider, model: e.payload.model, attempt: e.payload.attempt,
      status: e.payload.status, runtime_round: e.payload.input_packet.runtime_round }));
    check(records.length === 2 && records.every(e => e.payload.provider === 'fake' && e.payload.attempt === 1),
      'exactly two production adapter calls are recorded; both fixed FakeAdapter, no external model');
    check(records[0].payload.status === 'failed' && records[1].payload.status === 'ok', 'first model failure and explicit retry success are recorded');
    const first = records[0].payload.input_packet.runtime_round, second = records[1].payload.input_packet.runtime_round;
    check(first.combat_id === second.combat_id && first.round === second.round &&
      JSON.stringify(first.event_range) === JSON.stringify(second.event_range) && first.generation_id !== second.generation_id,
      'retry uses the same settled combat round with a new generation');
    check(narrations.length === 1 && narrations[0].call_id === records[1].call_id,
      'one persisted production narration belongs to the successful adapter call');
    const normalized = text => String(text || '').replace(/\s+/g, '');
    check(normalized(raw.gate_prose) === normalized(narrations[0].payload.prose), 'actual reading panel displays the persisted production prose');
    check(narrations[0].engine_revision === records[1].engine_revision, 'prose and call record share one host state/events commit');
    const finalState = JSON.parse(fs.readFileSync(path.join(gameDir, 'engine_state.json'), 'utf8'));
    const gate = finalState.combat_runtime.state.combat.round_read_gate;
    check(gate.narrative_event_id === narrations[0].event_id && gate.status === 'acknowledged',
      'persisted reading gate references the same prose and records explicit acknowledgement');
    const facts = records[1].payload.input_packet.pending_engine_results.map(e => e.payload);
    check(facts.some(e => e.type === 'reaction_damage_changed' && e.reaction_name === '诡谲闪避' && e.damage_before === 9 && e.damage_after === 4),
      'UI-generated settled reaction cause reaches the production narrator packet');
    const afterSha = crypto.createHash('sha256').update(fs.readFileSync(path.join(repoDir, 'dnd_hub.json'))).digest('hex');
    check(afterSha === run.formal_hub_sha256, 'formal hub remains unchanged through the Electron production-service run');
    report.note = 'The gameplay clicks reuse the unchanged K3-B4 driver. This run replaces only dice and model adapter; production Host/NarratorService dispatch, validation, recording and reading gate are used. Raw UI sequence report retains the old driver annotation model_calls=0; this independently checked report supersedes that annotation for C5.';
    report.passed = checks.filter(item => item.ok).length;
    report.total = checks.length;
  } catch (error) {
    report.error = error.stack || error.message;
    process.exitCode = 1;
  } finally {
    composerWatcher?.close();
    fs.writeFileSync(reportPath, JSON.stringify(report, null, 2) + '\n');
    process.stdout.write(`C5_REPORT ${reportPath}\n`);
  }
})().catch(error => { process.stderr.write(`${error.stack || error.message}\n`); process.exitCode = 1; });
