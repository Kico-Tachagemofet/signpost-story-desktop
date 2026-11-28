// Restore only the identity-verified isolated C7 Electron window; no game input.
const fs = require('node:fs');
const path = require('node:path');
const { spawnSync } = require('node:child_process');
const runId = process.argv[2];
if (!/^c7-ship-[a-zA-Z0-9_-]+$/.test(runId || '')) throw new Error('Provide existing C7 run-id');
const repo = path.resolve(__dirname, '../../..');
const run = JSON.parse(fs.readFileSync(path.join(repo, 'app/evidence/t057-c7-ship', runId, 'run.json'), 'utf8'));
const out = path.join(repo, 'app/evidence/t057-c7-ui', `screenshot-restore-${Date.now()}`);
fs.mkdirSync(out, { recursive: true });
const report = { at: new Date().toISOString(), run_id: runId, cdp_port: run.cdp_port, out };
const save = () => fs.writeFileSync(path.join(out, 'report.json'), JSON.stringify(report, null, 2) + '\n');
class Session {
  constructor(url) {
    this.id = 0; this.pending = new Map(); this.socket = new WebSocket(url);
    this.ready = new Promise((resolve, reject) => { this.socket.addEventListener('open', resolve, { once: true }); this.socket.addEventListener('error', reject, { once: true }); });
    this.socket.addEventListener('message', event => { const item = JSON.parse(event.data); const p = this.pending.get(item.id); if (!p) return; this.pending.delete(item.id); clearTimeout(p.timer); item.error ? p.reject(new Error(item.error.message)) : p.resolve(item.result); });
  }
  async send(method, params = {}) {
    await this.ready; const id = ++this.id;
    return new Promise((resolve, reject) => { const timer = setTimeout(() => { this.pending.delete(id); reject(new Error(`Timeout ${method}`)); }, 10000); this.pending.set(id, { timer, resolve, reject }); this.socket.send(JSON.stringify({ id, method, params })); });
  }
  close() { this.socket.close(); }
}
let page, browser;
const dom = async () => (await page.send('Runtime.evaluate', { expression: '({url:location.href,visibility:document.visibilityState,hidden:document.hidden,hasFocus:document.hasFocus(),innerWidth,innerHeight,outerWidth,outerHeight,screenX,screenY})', returnByValue: true })).result.value;
(async () => {
  const base = `http://127.0.0.1:${run.cdp_port}`;
  const targets = await (await fetch(`${base}/json/list`, { signal: AbortSignal.timeout(5000) })).json();
  const target = targets.find(item => item.type === 'page' && item.url.startsWith('app://grimoire'));
  if (!target) throw new Error('No matching page');
  page = new Session(target.webSocketDebuggerUrl);
  const infoResult = await page.send('Runtime.evaluate', { expression: 'window.host.app.info()', awaitPromise: true, returnByValue: true });
  if (infoResult.exceptionDetails) throw new Error('Identity read failed');
  const info = infoResult.result.value;
  if (path.resolve(info.dataDir) !== path.resolve(run.data_dir)) throw new Error('Data directory mismatch');
  const version = await (await fetch(`${base}/json/version`, { signal: AbortSignal.timeout(5000) })).json();
  browser = new Session(version.webSocketDebuggerUrl);
  const processes = (await browser.send('SystemInfo.getProcessInfo')).processInfo;
  const pid = processes.find(item => item.type === 'browser')?.id;
  if (!Number.isInteger(pid) || pid <= 0) throw new Error('No verified Electron browser PID');
  report.identity = { data_dir: info.dataDir, electron_pid: pid, host_pid: info.pythonPid, target_id: target.id };
  report.dom_before = await dom(); save();
  const ps = `
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
Add-Type @'
using System;
using System.Runtime.InteropServices;
public static class C7RestoreWindow {
 [StructLayout(LayoutKind.Sequential)] public struct RECT { public int left, top, right, bottom; }
 [DllImport("user32.dll")] public static extern bool IsIconic(IntPtr hWnd);
 [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr hWnd);
 [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr hWnd, out RECT rect);
 [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr hWnd, out uint processId);
 [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr hWnd, int command);
 [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr hWnd);
 [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
}
'@
$ErrorActionPreference = 'Stop'
$c7process = Get-Process -Id ${pid}
if ($c7process.ProcessName -ne 'electron') { throw 'Verified process is not Electron' }
$c7handle = $c7process.MainWindowHandle
if ($c7handle -eq [IntPtr]::Zero) { throw 'No main window' }
$c7owner = [uint32]0
[void][C7RestoreWindow]::GetWindowThreadProcessId($c7handle,[ref]$c7owner)
if ($c7owner -ne ${pid}) { throw 'Window owner mismatch' }
function Read-C7Window {
 $c7rect = New-Object C7RestoreWindow+RECT
 [void][C7RestoreWindow]::GetWindowRect($c7handle,[ref]$c7rect)
 [ordered]@{ pid=${pid}; window_handle=$c7handle.ToInt64(); title=$c7process.MainWindowTitle; iconic=[C7RestoreWindow]::IsIconic($c7handle); visible=[C7RestoreWindow]::IsWindowVisible($c7handle); rect=$c7rect; foreground=([C7RestoreWindow]::GetForegroundWindow() -eq $c7handle) }
}
$c7before = Read-C7Window
$c7show = [C7RestoreWindow]::ShowWindow($c7handle,9)
$c7foreground = [C7RestoreWindow]::SetForegroundWindow($c7handle)
Start-Sleep -Milliseconds 400
[ordered]@{ before=$c7before; show_return=$c7show; foreground_return=$c7foreground; after=(Read-C7Window) } | ConvertTo-Json -Depth 6
`;
  const result = spawnSync('powershell.exe', ['-NoProfile', '-NonInteractive', '-Command', ps], { encoding: 'utf8', windowsHide: true, timeout: 15000 });
  if (result.status !== 0) { report.native_error = { status: result.status, stdout: result.stdout, stderr: result.stderr }; throw new Error('Native restore failed'); }
  report.native = JSON.parse(result.stdout); report.dom_after = await dom(); save();
  const started = Date.now();
  try {
    const shot = await page.send('Page.captureScreenshot', { format: 'png', fromSurface: true, captureBeyondViewport: false });
    const bytes = Buffer.from(shot.data, 'base64'); fs.writeFileSync(path.join(out, 'after-restore.png'), bytes);
    report.screenshot = { ok: true, ms: Date.now() - started, bytes: bytes.length, width: bytes.readUInt32BE(16), height: bytes.readUInt32BE(20), file: 'after-restore.png' };
  } catch (error) { report.screenshot = { ok: false, ms: Date.now() - started, error: error.message }; }
  report.done = true; save(); page.close(); browser.close();
  process.stdout.write(JSON.stringify(report, null, 2) + '\n');
})().catch(error => { report.fatal = error.stack; save(); page?.close(); browser?.close(); process.stderr.write(error.stack + '\n'); process.exitCode = 1; });
