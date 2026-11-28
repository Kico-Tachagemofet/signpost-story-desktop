// Root-authorized system exit only. No game command is sent. Read the target's
// own app identity and process IDs, call the product's quit entry, then verify
// both Electron and Host exited before recording the lifecycle evidence.
const fs = require('node:fs');
const path = require('node:path');
const repoDir = path.resolve(__dirname, '../../..');
const runId = process.argv[2];
const inspectOnly = process.argv.slice(3).includes('--inspect');
const identityOnly = process.argv.slice(3).includes('--identity');
if (!/^c6-ship-[a-zA-Z0-9_-]+$/.test(runId || '')) throw new Error('Provide the existing c6-ship run-id');
const evidenceDir = path.join(repoDir, 'app/evidence/t057-c6-ship', runId);
const run = JSON.parse(fs.readFileSync(path.join(evidenceDir, 'run.json'), 'utf8'));
class Session {
  constructor(url) {
    this.id = 0; this.pending = new Map(); this.socket = new WebSocket(url);
    this.ready = new Promise((resolve, reject) => { this.socket.addEventListener('open', resolve, { once: true }); this.socket.addEventListener('error', reject, { once: true }); });
    this.socket.addEventListener('message', event => { const data = JSON.parse(event.data); const pending = this.pending.get(data.id);
      if (!pending) return; this.pending.delete(data.id); clearTimeout(pending.timer);
      if (data.error) pending.reject(new Error(data.error.message)); else pending.resolve(data.result); });
  }
  async send(method, params = {}) {
    await this.ready;
    const id = ++this.id;
    return new Promise((resolve, reject) => { const timer = setTimeout(() => { this.pending.delete(id); reject(new Error(`Timeout ${method}`)); }, 10000);
      this.pending.set(id, { resolve, reject, timer }); this.socket.send(JSON.stringify({ id, method, params })); });
  }
  close() { this.socket.close(); }
}
const alive = pid => { try { process.kill(pid, 0); return true; } catch (error) { if (error.code === 'ESRCH') return false; throw error; } };
(async () => {
  const base = `http://127.0.0.1:${run.cdp_port}`;
  const targets = await (await fetch(`${base}/json/list`)).json();
  const target = targets.find(item => item.type === 'page' && item.url.startsWith('app://grimoire'));
  if (!target) throw new Error('Target app is not open');
  const page = new Session(target.webSocketDebuggerUrl);
  const infoResult = await page.send('Runtime.evaluate', { expression: 'window.host.app.info()', awaitPromise: true, returnByValue: true });
  if (infoResult.exceptionDetails) throw new Error('App identity read failed');
  const info = infoResult.result.value;
  if (path.resolve(info.dataDir) !== path.resolve(run.data_dir)) throw new Error('Refusing to close a different app data directory');
  const version = await (await fetch(`${base}/json/version`)).json();
  const browser = new Session(version.webSocketDebuggerUrl);
  const processes = (await browser.send('SystemInfo.getProcessInfo')).processInfo;
  const browserPid = processes.find(item => item.type === 'browser')?.id;
  if (!Number.isInteger(browserPid) || !Number.isInteger(info.pythonPid)) throw new Error('Process identities unavailable');
  const report = { run_id: runId, at: new Date().toISOString(), method: 'product window.host.app.quit() system exit',
    electron_pid: browserPid, host_pid: info.pythonPid, before_alive: { electron: alive(browserPid), host: alive(info.pythonPid) } };
  if (identityOnly) {
    report.method = 'read-only current isolated process identity'; report.data_dir = info.dataDir;
    report.ok = report.before_alive.electron && report.before_alive.host;
    fs.writeFileSync(path.join(evidenceDir, 'current-processes.json'), JSON.stringify(report, null, 2) + '\n');
    process.stdout.write(JSON.stringify(report, null, 2) + '\n'); page.close(); browser.close();
    if (!report.ok) process.exitCode = 1;
    return;
  }
  if (inspectOnly) {
    const previousFile = fs.readdirSync(evidenceDir).filter(name => /^close-\d+\.json$/.test(name)).sort().at(-1);
    const previous = previousFile ? JSON.parse(fs.readFileSync(path.join(evidenceDir, previousFile), 'utf8')) : null;
    report.method = 'read-only process inspection after reopening';
    report.previous_close = previousFile;
    report.new_processes = Boolean(previous?.ok && browserPid !== previous.electron_pid && info.pythonPid !== previous.host_pid);
    report.ok = report.new_processes && report.before_alive.electron && report.before_alive.host;
    fs.writeFileSync(path.join(evidenceDir, 'reopen-processes.json'), JSON.stringify(report, null, 2) + '\n');
    process.stdout.write(JSON.stringify(report, null, 2) + '\n');
    page.close(); browser.close();
    if (!report.ok) process.exitCode = 1;
    return;
  }
  const started = Date.now();
  await page.send('Runtime.evaluate', { expression: 'window.host.app.quit()', awaitPromise: true, returnByValue: true });
  page.close(); browser.close();
  const deadline = Date.now() + 30000;
  while (Date.now() < deadline && (alive(browserPid) || alive(info.pythonPid))) await new Promise(resolve => setTimeout(resolve, 200));
  report.after_alive = { electron: alive(browserPid), host: alive(info.pythonPid) };
  report.elapsed_ms = Date.now() - started;
  report.ok = !report.after_alive.electron && !report.after_alive.host;
  fs.writeFileSync(path.join(evidenceDir, `close-${Date.now()}.json`), JSON.stringify(report, null, 2) + '\n');
  process.stdout.write(JSON.stringify(report, null, 2) + '\n');
  if (!report.ok) process.exitCode = 1;
})().catch(error => { process.stderr.write(`${error.stack || error.message}\n`); process.exitCode = 1; });
