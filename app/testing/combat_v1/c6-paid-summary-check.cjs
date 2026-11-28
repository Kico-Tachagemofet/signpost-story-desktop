// Read-only final presentation check against the actual completed UI receipt.
const fs = require('node:fs');
const path = require('node:path');
const assert = require('node:assert/strict');
const { pathToFileURL } = require('node:url');
const root = path.resolve(__dirname, '../../..');
const evidence = path.join(root, 'app/evidence/t057-c6-ship/c6-ship-ui-02');
(async () => {
  const play = JSON.parse(fs.readFileSync(path.join(evidence, 'play-report.json'), 'utf8'));
  const step = play.steps.find(item => item.ok && item.name.startsWith('real 60-second'));
  const state = JSON.parse(fs.readFileSync(path.join(play.data_dir, 'games/g-c6-layered-ship/engine_state.json'), 'utf8'));
  const receipt = Object.values(state.combat_runtime.state.receipts).find(item => item.intent.request_id === step.waiting.request_id);
  assert.equal(receipt.status, 'completed');
  const paid = receipt.paid_costs.map(item => ({ cost_id: item.cost_id, amount: item.amount }));
  assert.ok(paid.filter(item => item.cost_id === 'cost.movement').length > 1);
  const { resultSummary } = await import(pathToFileURL(path.join(root, 'app/src/combat_v1/runtime-format.js')).href);
  const display = resultSummary({ command: { action: 'move' }, receipt: { status: receipt.status, outcome: receipt.outcome, paid } });
  assert.equal(display.detail, '已支付：移动 10.2 尺');
  const report = { request_id: receipt.intent.request_id, paid, display, read_only: true, passed: true };
  fs.writeFileSync(path.join(evidence, 'final-paid-summary.json'), JSON.stringify(report, null, 2) + '\n');
  process.stdout.write(JSON.stringify(report, null, 2) + '\n');
})().catch(error => { process.stderr.write(error.stack + '\n'); process.exitCode = 1; });
