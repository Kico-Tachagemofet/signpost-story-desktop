'use strict';
// Prove the UI fixture keeps its explicit adapter even with a real CLI boot config.
const assert = require('node:assert/strict');
const path = require('node:path');
const { HostManager } = require('../electron/host-manager.cjs');
const appDir = path.resolve(__dirname, '..'), repoDir = path.resolve(appDir, '..');
const root = path.join(appDir, '.testdata-bg-redteam', `fixture-${Date.now()}`);
const actualFetch = globalThis.fetch;
globalThis.fetch = (url, options) => {
  const route = new URL(url).pathname;
  assert.ok(['/health', '/host/shutdown'].includes(route), 'fixture safety probe never enters any gameplay/model route');
  return actualFetch(url, options);
};
(async () => {
  try {
    for (const scenario of ['beats', 'slow', 'error']) {
      const manager = new HostManager({ repoDir, appDir, dataDir: path.join(root, scenario),
        settingsStore: { get: () => ({ providers: [{ id: 'real-cli-boot', kind: 'claude_cli' }], roles: { beat: { provider: 'real-cli-boot', model: null } } }) },
        env: { ...process.env, ENGINE_CMD: JSON.stringify(['python', '-B', '-X', 'utf8', path.join(appDir, 'testing', 'fixture_host.py'), '--scenario', scenario, '--delay-ms', '1']) } });
      try {
        const endpoint = await manager.start();
        assert.equal(endpoint.status, 'ready', endpoint.detail);
        assert.equal(endpoint.health.narrator?.adapter, 'fake', 'fixture must prove fake before any input is allowed');
        const fresh = await manager.request('/health');
        assert.equal(fresh.narrator?.adapter, 'fake');
        console.log(`[PASS] ${scenario}: conflicting CLI boot config still reports ${fresh.narrator.adapter}/${fresh.narrator.model}`);
      } finally { await manager.stop(); }
    }
    console.log(JSON.stringify({ scenarios: 3, startup_and_fresh_health_assertions: 6, input_requests: 0, model_calls: 0, root }));
  } finally { globalThis.fetch = actualFetch; }
})().catch(error => { console.error(error.stack); process.exitCode = 1; });
