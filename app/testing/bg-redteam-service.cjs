'use strict';

// Independent BG probe: formal Python host, no renderer, no /input or model routes.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { pathToFileURL } = require('node:url');
const { HostManager } = require('../electron/host-manager.cjs');

const appDir = path.resolve(__dirname, '..');
const repoDir = path.resolve(appDir, '..');
const dataDir = path.join(appDir, '.testdata-bg-redteam', `service-${Date.now()}`);
const settings = { providers: [{ id: 'bg-redteam-fake', kind: 'fake' }],
  roles: { beat: { provider: 'bg-redteam-fake', model: 'fake-fixture' } }, rules: {} };
const actualFetch = globalThis.fetch;
const forbidden = route => route === '/input' || route.startsWith('/model/');
const requestLog = [];
globalThis.fetch = async (input, options) => {
  const url = new URL(input);
  assert.equal(forbidden(url.pathname), false, 'red-team probe never calls /input or /model/*');
  requestLog.push(`${options?.method || 'GET'} ${url.pathname}`);
  return actualFetch(input, options);
};
const manager = new HostManager({ repoDir, appDir, dataDir,
  settingsStore: { get: () => settings },
  env: { ...process.env, ENGINE_CMD: JSON.stringify([process.env.DND_TEST_PYTHON || 'python', '-B', '-X', 'utf8', path.join(repoDir, 'service', 'main.py')]) },
});
let passed = 0;
function check(name, actual) { assert.ok(actual, name); passed++; console.log(`[PASS] ${name}`); }
const get = route => manager.request(route);
const post = (route, body = {}) => manager.request(route, { method: 'POST', body });

(async () => {
  fs.mkdirSync(dataDir, { recursive: true });
  const { SidebarService } = await import(pathToFileURL(path.join(repoDir, 'sidebar', 'src', 'index.js')));
  const sidebar = new SidebarService({ root: path.join(dataDir, 'sidebar') });
  try {
    const endpoint = await manager.start();
    if (endpoint.status !== 'ready') console.log(JSON.stringify({ status: endpoint.status, detail: endpoint.detail, stderr: manager.stderr }));
    check('formal host ready with explicit fake adapter', endpoint.status === 'ready' && endpoint.health.narrator.adapter === 'fake');
    for (const origin of ['app://grimoire', 'https://evil.invalid', 'app://grimoire.evil']) {
      const response = await fetch(`http://127.0.0.1:${manager.port}/imports`, { method: 'OPTIONS',
        headers: { Origin: origin, 'Access-Control-Request-Method': 'POST', 'Access-Control-Request-Headers': 'X-Host-Token,Content-Type' } });
      check(`OPTIONS without token ${origin}`, response.status === 204 && response.headers.get('access-control-allow-origin') === (origin === 'app://grimoire' ? origin : null));
    }
    const unauthorized = await fetch(`http://127.0.0.1:${manager.port}/view/constraints`, { headers: { Origin: 'app://grimoire' } });
    check('non-preflight still needs token', unauthorized.status === 401 && unauthorized.headers.get('access-control-allow-origin') === 'app://grimoire');
    await post('/game/create', { module_id: 'stormwreck', game_id: 'bg-a', request_id: 'bg-a-create' });
    await post('/game/open', { game_id: 'bg-a' });
    sidebar.openSession({ subject: { subject_id: 'leon', display_name: 'Leon' } });
    const draw = sidebar.draw({ subjectId: 'leon', question: '红队纯符号测试', requestId: 'bg-draw-1' });
    const record = sidebar.buildImport({ draw, into: 'record', sentence: '   ', importRequestId: 'bg-record-1' });
    const recordReceipt = await post('/imports', record);
    sidebar.recordImportSent({ subjectId: 'leon', request: record, receipt: recordReceipt });
    check('blank record creates no constraint', record.content === null && !recordReceipt.constraint_id && (await get('/view/constraints')).constraints.length === 0);
    const content = { attitude: '只保留红队句子', wants: '先确认接缝' };
    const constraint = sidebar.buildImport({ draw, into: 'constraint', sentence: content, importRequestId: 'bg-constraint-1' });
    const first = await post('/imports', constraint);
    const lostReceiptRetry = await post('/imports', constraint);
    check('lost HTTP receipt retry keeps event and constraint ids', lostReceiptRetry.replayed === true && lostReceiptRetry.symbol_imported_event_id === first.symbol_imported_event_id && lostReceiptRetry.constraint_id === first.constraint_id);
    const active = await get('/view/constraints');
    check('active collection contains sentence only', active.constraints.length === 1 && JSON.stringify(active.constraints[0].content) === JSON.stringify(content) && !JSON.stringify(active).includes('deck_index') && !JSON.stringify(active).includes('raw'));
    const events = (await get('/events?limit=1000')).events;
    check('source symbols stay in import event; retry adds nothing', events.filter(e => e.type === 'symbol.imported').length === 2 && events.filter(e => e.type === 'constraint.activated').length === 1 && events.find(e => e.type === 'symbol.imported').payload.raw.tarot.cards.length === 6);
    await post(`/constraints/${first.constraint_id}/expire`, { request_id: 'bg-expire-1' });
    const expired = await get('/view/constraints?include=expired');
    check('expired history stays queryable while live collection is empty', expired.constraints.length === 0 && expired.expired.length === 1 && expired.expired[0].content.attitude === content.attitude);
    await post('/game/close');
    await post('/game/create', { module_id: 'stormwreck', game_id: 'bg-b', request_id: 'bg-b-create' });
    await post('/game/open', { game_id: 'bg-b' });
    const other = await get('/view/constraints?include=expired');
    check('switch game clears both live and expired source collections', other.constraints.length === 0 && other.expired.length === 0);
    await post('/game/close');
    await post('/game/open', { game_id: 'bg-a' });
    await manager.stop();
    manager.stopPromise = null;
    await manager.start();
    await post('/game/open', { game_id: 'bg-a' });
    const reopened = await post('/imports', constraint);
    const reloaded = await get('/view/constraints?include=expired');
    check('reopen import dedupe reconstructs original receipt', reopened.replayed === true && reopened.symbol_imported_event_id === first.symbol_imported_event_id && reloaded.constraints.length === 0 && reloaded.expired.length === 1);
    const modelEvents = (await get('/events?limit=1000')).events.filter(e => e.type === 'model.call_recorded');
    check('zero model call events', modelEvents.length === 0 && requestLog.every(r => !r.includes('/input') && !r.includes('/model/')));
    sidebar.closeSession('leon');
    console.log(JSON.stringify({ passed, model_calls: 0, input_requests: 0, dataDir, request_count: requestLog.length }));
  } finally {
    await manager.stop();
    globalThis.fetch = actualFetch;
  }
})().catch(error => { console.error(error.stack); process.exitCode = 1; });
