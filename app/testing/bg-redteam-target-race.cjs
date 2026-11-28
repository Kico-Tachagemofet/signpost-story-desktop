'use strict';
// Reproduce the documented gap between app target precheck and host /imports commit.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { HostManager } = require('../electron/host-manager.cjs');
const { createSidebar } = require('../electron/sidebar.cjs');
const appDir = path.resolve(__dirname, '..'), repoDir = path.resolve(appDir, '..');
const dataDir = path.join(appDir, '.testdata-bg-redteam', `race-${Date.now()}`);
const config = { providers: [{ id: 'bg-fake', kind: 'fake' }], roles: { beat: { provider: 'bg-fake', model: 'fake-fixture' } } };
const actualFetch = globalThis.fetch;
globalThis.fetch = (url, options) => {
  const route = new URL(url).pathname;
  assert.ok(route !== '/input' && !route.startsWith('/model/'));
  return actualFetch(url, options);
};
const manager = new HostManager({ repoDir, appDir, dataDir, settingsStore: { get: () => config },
  env: { ...process.env, ENGINE_CMD: JSON.stringify(['python', '-B', '-X', 'utf8', path.join(repoDir, 'service', 'main.py')]) } });
const actualRequest = manager.request.bind(manager);
const post = (route, body = {}) => actualRequest(route, { method: 'POST', body });
(async () => {
  let sidebar;
  try {
    assert.equal((await manager.start()).status, 'ready');
    for (const game_id of ['bg-race-a', 'bg-race-b']) await post('/game/create', { game_id, module_id: 'stormwreck', request_id: `${game_id}-create` });
    await post('/game/open', { game_id: 'bg-race-a' });
    sidebar = await createSidebar({ repoDir, dataDir, manager, clipboard: { writeText() {} } });
    sidebar.openSession({ subject: { subject_id: 'leon', display_name: 'Leon' } });
    const draw = sidebar.draw({ subject_id: 'leon', request_id: 'bg-race-draw' });
    const scene = (await actualRequest('/dnd/state/slice?scope=presence')).presence.scene_id;
    let switched = false, importPosts = 0;
    manager.request = async (route, options) => {
      if (route === '/imports' && !switched) {
        importPosts++;
        switched = true;
        // Represents another writer winning after the adapter's last context check.
        await post('/game/close'); await post('/game/open', { game_id: 'bg-race-b' });
      }
      return actualRequest(route, options);
    };
    const input = { subject_id: 'leon', sidebar_session_id: draw.sidebar_session_id,
      draw_id: draw.draw_id, import_request_id: 'bg-race-import', into: 'constraint', sentence: '竞态测试句子',
      game_id: 'bg-race-a', branch_id: 'main', expected_scene_id: scene };
    for (let i = 0; i < 2; i++) {
      await assert.rejects(sidebar.import(input), error => error.code === 'TARGET_CHANGED_AFTER_IMPORT' && error.publicDetail.includes('bg-race-b'));
    }
    const actual = await actualRequest('/view/constraints');
    assert.equal(actual.constraints[0].content.attitude, '竞态测试句子');
    const journal = fs.readFileSync(path.join(dataDir, 'sidebar', 'leon', 'sessions', `${draw.sidebar_session_id}.jsonl`), 'utf8').trim().split('\n').map(JSON.parse);
    const logged = journal.filter(entry => entry.type === 'sb.import_sent');
    assert.equal(logged.length, 1); assert.equal(logged[0].receipt.game_id, 'bg-race-b'); assert.equal(importPosts, 1);
    console.log('[PASS] cross-game race is detected, real receipt is kept, retry performs no second POST');
    console.log(JSON.stringify({ expected_game: 'bg-race-a', receipt_game: logged[0].receipt.game_id,
      wrong_game_constraint_count: actual.constraints.length, detected_error: 'TARGET_CHANGED_AFTER_IMPORT', import_posts: importPosts }));
    let moved = false;
    const sceneBefore = (await actualRequest('/dnd/state/slice?scope=presence')).presence.scene_id;
    manager.request = async (route, options) => {
      if (route === '/imports' && !moved) {
        moved = true;
        const state = await actualRequest('/dnd/state/slice?scope=presence');
        await post('/dnd/move', { request_id: 'bg-race-move', expected_revision: state.revision, loc: 'dragons_rest' });
      }
      return actualRequest(route, options);
    };
    const sceneReceipt = await sidebar.import({ ...input, import_request_id: 'bg-race-scene-import', sentence: '同局场景竞态测试',
      game_id: 'bg-race-b', expected_scene_id: sceneBefore });
    const sceneAfter = await actualRequest('/view/constraints');
    const activated = sceneAfter.constraints.find(constraint => constraint.constraint_id === sceneReceipt.constraint_id);
    assert.notEqual(activated.scope.scene_id, sceneBefore);
    console.log('[REPRODUCED] same-game scene race still commits into the new scene without a mismatch receipt');
    console.log(JSON.stringify({ expected_scene: sceneBefore, actual_scene: activated.scope.scene_id, receipt_ok: sceneReceipt.ok,
      model_calls: 0, input_requests: 0, dataDir }));
  } finally { manager.request = actualRequest; await sidebar?.shutdown(); await manager.stop(); globalThis.fetch = actualFetch; }
})().catch(error => { console.error(error.stack); process.exitCode = 1; });
