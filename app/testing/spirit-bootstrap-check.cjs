// Pure-read production source check. No session/draw/reading/game is created.
const fs = require('node:fs');
const path = require('node:path');
const assert = require('node:assert/strict');
const { HostManager } = require('../electron/host-manager.cjs');
const { SettingsStore } = require('../electron/storage.cjs');
const { appDir, repoDir } = require('../tests/helpers.cjs');

(async () => {
  const dataDir = path.join(appDir, '.testdata-t065-source-' + Date.now());
  fs.mkdirSync(dataDir, { recursive: true });
  const env = { ...process.env, DND_HOST_ENTRY: 'service/main.py' };
  delete env.DND_APP_TESTING;
  const manager = new HostManager({ repoDir, appDir, dataDir, env, settingsStore: new SettingsStore(dataDir) });
  try {
    const endpoint = await manager.start();
    assert.equal(endpoint.status, 'ready', endpoint.detail);
    const status = await manager.request('/spirit/status');
    assert.equal(status.contract, 'spirit/1'); assert.equal(status.channel.state, 'HELD');
    assert.equal(status.channel.protected, true); assert.equal(status.resources.tarot_cards, 92);
    assert.ok(status.resources.wordcards > 0); assert.equal(status.packages.meanings_enabled, true);
    assert.equal(status.packages.packages.method.subscription.enabled, false);
    assert.equal(status.packages.packages.meanings.subscription.enabled, false);
    const history = await manager.request('/spirit/history?subject_id=leon');
    assert.equal(history.groups.length, 0); assert.equal(history.threads.length, 0);
    console.log(JSON.stringify({ passed: true, scope: 'production local source status only', data_dir: dataDir,
      channel: status.channel.state, resources: status.resources,
      method: status.packages.packages.method.version, meanings: status.packages.packages.meanings.version,
      groups: history.groups.length, readings: history.threads.length }, null, 2));
  } finally { await manager.stop(); }
})().catch(error => { console.error(error.stack); process.exitCode = 1; });
