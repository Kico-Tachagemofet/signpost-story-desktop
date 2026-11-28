// Read-only current test-window diagnostics; never dispatches game actions.
const fs = require('node:fs'), path = require('node:path');
const runId = process.argv[2];
if (!/^c7-ship-[a-zA-Z0-9_-]+$/.test(runId || '')) throw new Error('Existing C7 run-id required');
const run = JSON.parse(fs.readFileSync(path.resolve(__dirname, '../../evidence/t057-c7-ship', runId, 'run.json'), 'utf8'));
(async () => {
  const targets = await (await fetch(`http://127.0.0.1:${run.cdp_port}/json/list`)).json();
  const target = targets.find(item => item.type === 'page' && item.url.startsWith('app://grimoire'));
  const socket = new WebSocket(target.webSocketDebuggerUrl);
  await new Promise(resolve => socket.addEventListener('open', resolve, { once: true }));
  socket.addEventListener('message', event => { const result = JSON.parse(event.data); if (result.id === 1) { process.stdout.write(JSON.stringify(result.result?.result?.value, null, 2) + '\n'); socket.close(); } });
  socket.send(JSON.stringify({ id: 1, method: 'Runtime.evaluate', params: { expression: `({text:document.querySelector('.runtime-combat')?.innerText,dialog:document.querySelector('[role="dialog"]')?.innerText,phase:document.querySelector('.rc-action-overlay')?.dataset.visualPhase,mode:document.querySelector('.rc-actions button[aria-pressed="true"]')?.textContent,layer:document.querySelector('select[aria-label="选择地图楼层"]')?.value,buttons:[...document.querySelectorAll('.rc-preview button,.rc-submission button')].map(n=>({text:n.textContent,disabled:n.disabled}))})`, returnByValue: true } }));
})().catch(error => { process.stderr.write(error.stack + '\n'); process.exitCode = 1; });
