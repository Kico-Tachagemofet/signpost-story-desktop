const fs = require('node:fs/promises');
const path = require('node:path');

const repoDir = path.resolve(__dirname, '../..');
const evidenceDir = path.join(repoDir, 'app', 'evidence');
const args = process.argv.slice(2);
let port = '9229', targetId, output, list = false;
for (let index = 0; index < args.length; index += 1) {
  const flag = args[index];
  if (flag === '--list') list = true;
  else if (flag === '--port') port = args[++index];
  else if (flag === '--target') targetId = args[++index];
  else if (flag === '--out') output = args[++index];
  else throw new Error(`Unknown option: ${flag}`);
}
if (!/^\d+$/.test(port) || Number(port) < 1024 || Number(port) > 65535) throw new Error('Expected a local debug port');

(async () => {
  const response = await fetch(`http://127.0.0.1:${port}/json/list`, { signal: AbortSignal.timeout(5000) });
  if (!response.ok) throw new Error(`Target list returned ${response.status}`);
  const targets = (await response.json()).filter(target => target.type === 'page');
  if (list) {
    process.stdout.write(JSON.stringify(targets.map(({ id, title, url }) => ({ id, title, url })), null, 2) + '\n');
    return;
  }
  if (!targetId || !output) throw new Error('Use --list, then --target <observed id> --out app/evidence/<name>.png');
  const target = targets.find(value => value.id === targetId);
  if (!target) throw new Error('Observed page target is no longer available');
  const targetUrl = new URL(target.webSocketDebuggerUrl);
  if (!['127.0.0.1', 'localhost'].includes(targetUrl.hostname) || targetUrl.port !== port) throw new Error('Expected a local page debugger');
  const filename = path.resolve(repoDir, output);
  const relative = path.relative(evidenceDir, filename);
  if (!relative || relative.startsWith('..') || path.isAbsolute(relative) || path.extname(filename) !== '.png') throw new Error('Output belongs inside app/evidence with a .png suffix');
  const socket = new WebSocket(target.webSocketDebuggerUrl);
  const captured = await new Promise((resolve, reject) => {
    const timer = setTimeout(() => { socket.close(); reject(new Error('Screenshot timed out')); }, 10000);
    socket.addEventListener('error', () => { clearTimeout(timer); reject(new Error('Page debugger did not connect')); }, { once: true });
    socket.addEventListener('open', () => socket.send(JSON.stringify({ id: 1, method: 'Page.captureScreenshot', params: { format: 'png', captureBeyondViewport: false, fromSurface: true } })), { once: true });
    socket.addEventListener('message', event => {
      const message = JSON.parse(event.data);
      if (message.id !== 1) return;
      clearTimeout(timer); socket.close();
      if (message.error) reject(new Error(message.error.message)); else resolve(Buffer.from(message.result.data, 'base64'));
    });
  });
  await fs.mkdir(path.dirname(filename), { recursive: true });
  await fs.writeFile(filename, captured);
  process.stdout.write(`CAPTURED ${filename} (${captured.length} bytes)\n`);
})().catch(error => { process.stderr.write(`${error.message}\n`); process.exitCode = 1; });
