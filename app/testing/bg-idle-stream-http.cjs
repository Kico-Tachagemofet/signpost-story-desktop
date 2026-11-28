'use strict';

// Production service/main.py, explicit fake adapter, actual idle heartbeat.
// No /input or model endpoint is used; every round aborts the stream and
// immediately reopens the same temporary game through the normal HTTP API.
const assert = require('node:assert/strict');
const { HostManager } = require('../electron/host-manager.cjs');
const { appDir, repoDir, makeDataDir, removeDataDir, until } = require('../tests/helpers.cjs');

async function main() {
  const argv = process.argv.slice(2);
  if (argv.length && (argv.length !== 2 || argv[0] !== '--rounds')) throw new Error('用法：node app/testing/bg-idle-stream-http.cjs [--rounds 1..8]');
  const rounds = argv.length ? Number(argv[1]) : 1;
  assert.ok(Number.isInteger(rounds) && rounds >= 1 && rounds <= 8, 'rounds must be an integer from 1 to 8');
  const dataDir = await makeDataDir('bg-idle-http-');
  const manager = new HostManager({ repoDir, appDir, dataDir, env: { ...process.env, DND_HOST_ENTRY: 'service/main.py' },
    settingsStore: { get: () => ({ providers: [{ id: 'fake-local', kind: 'fake' }],
      roles: { beat: { provider: 'fake-local', model: null } },
      rules: { check_proposal_cap: 2, recent_beats: 6, sidequest_module: 'off' } }) } });
  const request = manager.request.bind(manager);
  manager.request = (route, options) => {
    assert.ok(!route.startsWith('/input') && !route.startsWith('/regenerate') && !route.startsWith('/model/'), 'this probe never calls a model entry');
    return request(route, options);
  };
  let controller = null;
  let reading = null;
  try {
    const ready = await manager.start();
    assert.equal(ready.status, 'ready', ready.detail);
    assert.equal(ready.health.narrator?.adapter, 'fake', 'prove the production service uses fake before opening a game');
    const gameId = 'bg-idle-http';
    await manager.request('/game/create', { method: 'POST', body: { module_id: 'stormwreck', game_id: gameId, request_id: 'idle-create' } });
    const opened = await manager.request('/game/open', { method: 'POST', body: { game_id: gameId } });
    for (let round = 1; round <= rounds; round++) {
      controller = new AbortController();
      const frames = [];
      const began = Date.now();
      const response = await fetch(`http://127.0.0.1:${manager.port}/events/stream?after_seq=0`, {
        headers: { 'X-Host-Token': manager.token }, signal: controller.signal,
      });
      assert.equal(response.status, 200);
      const streamController = controller;
      let streamError;
      reading = (async () => {
        const reader = response.body.getReader();
        const decoder = new TextDecoder();
        let pending = '';
        try {
          while (true) {
            const { value, done } = await reader.read();
            if (done) return;
            pending += decoder.decode(value, { stream: true });
            let end;
            while ((end = pending.indexOf('\n')) >= 0) {
              const line = pending.slice(0, end);
              pending = pending.slice(end + 1);
              if (line.trim()) frames.push(JSON.parse(line));
            }
          }
        } catch (error) {
          if (!streamController.signal.aborted) streamError = error;
        } finally {
          await reader.cancel().catch(() => {});
          reader.releaseLock();
        }
      })();
      await until(() => {
        if (streamError) throw streamError;
        return frames.filter(frame => frame.frame === 'engine.status').length >= 2;
      }, { timeout: 22000, interval: 20, message: 'actual idle heartbeat did not arrive' });
      const heartbeatMs = Date.now() - began;
      assert.ok(heartbeatMs >= 14000, 'use the production 15-second heartbeat, without a shortened fixture');
      controller.abort();
      await reading;
      reading = null;
      const reopenedAt = Date.now();
      const health = await manager.request('/health', { timeoutMs: 3000 });
      assert.equal(health.current_game.game_id, gameId);
      const reopened = await manager.request('/game/open', { method: 'POST', body: { game_id: gameId }, timeoutMs: 3000 });
      assert.equal(reopened.game_id, gameId);
      assert.equal(reopened.scene.scene_id, opened.scene.scene_id);
      assert.equal(reopened.last_seq, opened.last_seq, 'reopening does not append another scene');
      assert.equal((await manager.request('/view/constraints', { timeoutMs: 3000 })).constraints.length, 0);
      const events = (await manager.request('/events?limit=1000', { timeoutMs: 3000 })).events;
      assert.equal(events.some(event => ['model.call_recorded', 'player.action'].includes(event.type)), false);
      console.log(JSON.stringify({ round, adapter: health.narrator.adapter, heartbeat_ms: heartbeatMs,
        abort_reopen_and_reads_ms: Date.now() - reopenedAt, event_count: events.length, input_requests: 0, model_calls: 0, matched: true }));
    }
    console.log(JSON.stringify({ rounds, passed: rounds, failed: 0, input_requests: 0, model_calls: 0 }));
  } finally {
    controller?.abort();
    await reading;
    await manager.stop();
    await removeDataDir(dataDir);
  }
}

main().catch(error => { console.error(error.stack || error.message); process.exitCode = 1; });
