'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { HostManager } = require('../electron/host-manager.cjs');
const { createSidebar } = require('../electron/sidebar.cjs');
const appDir = path.resolve(__dirname, '..'), repoDir = path.resolve(appDir, '..');
const dataDir = path.join(appDir, '.testdata-bg-redteam', `adapter-${Date.now()}`);
const fake = { providers: [{ id: 'bg-redteam-fake', kind: 'fake' }], roles: { beat: { provider: 'bg-redteam-fake', model: 'fake-fixture' } }, rules: {} };
const actualFetch = globalThis.fetch;
const requests = [];
globalThis.fetch = async (url, opts) => {
  const route = new URL(url).pathname;
  assert.ok(route !== '/input' && !route.startsWith('/model/'), 'no input or model requests');
  requests.push(`${opts?.method || 'GET'} ${route}`);
  return actualFetch(url, opts);
};
const manager = new HostManager({ repoDir, appDir, dataDir, settingsStore: { get: () => fake },
  env: { ...process.env, ENGINE_CMD: JSON.stringify([process.env.DND_TEST_PYTHON || 'python', '-B', '-X', 'utf8', path.join(repoDir, 'service', 'main.py')]) } });
const originalRequest = manager.request.bind(manager);
let intercept = null, n = 0, passed = 0;
manager.request = (route, opts) => intercept ? intercept(route, opts, () => originalRequest(route, opts)) : originalRequest(route, opts);
const get = route => manager.request(route), post = (route, body = {}) => manager.request(route, { method: 'POST', body });
function check(label, condition) { assert.ok(condition, label); passed++; console.log(`[PASS] ${label}`); }
async function reject(label, action, code) {
  await assert.rejects(async () => action(), error => error.code === code, `${label}: ${code}`);
  passed++; console.log(`[PASS] ${label} -> ${code}`);
}
function ref(draw) { return { subject_id: draw.subject.subject_id, sidebar_session_id: draw.sidebar_session_id, draw_id: draw.draw_id }; }
function payload(draw, fields = {}) { return { ...ref(draw), import_request_id: `bg-adapter-${++n}`, into: 'record', sentence: '', ...fields }; }
function entries(draw) { return fs.readFileSync(path.join(dataDir, 'sidebar', draw.subject.subject_id, 'sessions', `${draw.sidebar_session_id}.jsonl`), 'utf8').trim().split('\n').map(JSON.parse); }
async function openGame(gameId) { await post('/game/open', { game_id: gameId }); }
async function target() {
  const game = (await get('/health')).current_game;
  const state = await get('/dnd/state/slice?scope=presence');
  return { game_id: game.game_id, branch_id: game.branch_id, expected_scene_id: state.presence.scene_id };
}

(async () => {
  fs.mkdirSync(dataDir, { recursive: true });
  const sidebar = await createSidebar({ repoDir, dataDir, manager, clipboard: { writeText() {} } });
  try {
    const endpoint = await manager.start();
    check('formal host explicitly uses fake', endpoint.status === 'ready' && endpoint.health.narrator.adapter === 'fake');
    for (const game_id of ['bg-adapter-a', 'bg-adapter-b']) await post('/game/create', { game_id, module_id: 'stormwreck', request_id: `${game_id}-create` });
    await openGame('bg-adapter-a');
    for (const subject of [{ subject_id: 'leon', display_name: 'Leon' }, { subject_id: 'hermes', display_name: 'Hermes' }]) sidebar.openSession({ subject });
    const free = sidebar.draw({ subject_id: 'leon', question: '自由抽取', request_id: 'bg-adapter-draw-free' });
    const same = sidebar.draw({ subject_id: 'leon', question: '重试中改字也不能重抽', request_id: 'bg-adapter-draw-free' });
    check('draw request retry returns original cards and question', JSON.stringify(free) === JSON.stringify(same) && entries(free).filter(e => e.type === 'sb.draw_started').length === 1);
    const other = sidebar.draw({ subject_id: 'hermes', request_id: 'bg-adapter-draw-other' });
    check('same draw id across subjects stays distinct', free.draw_id === other.draw_id && free.sidebar_session_id !== other.sidebar_session_id && sidebar.copy({ ...ref(other), raw: 'FORGED_RAW' }).includes('对象：Hermes') && !sidebar.copy({ ...ref(other), raw: 'FORGED_RAW' }).includes('FORGED_RAW'));
    await reject('wrong subject/session reference', () => sidebar.copy({ ...ref(free), subject_id: 'hermes' }), 'SIDEBAR_DRAW_UNKNOWN');
    for (const subject_id of ['..', '../leon', 'x'.repeat(129)]) await reject(`unsafe subject ${subject_id.slice(0, 20)}`, () => sidebar.openSession({ subject: { subject_id } }), 'VALIDATION');
    await reject('array input', () => sidebar.draw([]), 'VALIDATION');
    await reject('NUL question', () => sidebar.draw({ subject_id: 'leon', question: '\0' }), 'VALIDATION');
    check('blank import options offer only record', JSON.stringify(sidebar.allowedInto(' \r\n ')) === '["record"]');
    const beforeBlank = requests.length;
    await reject('blank constraint stops before HTTP', () => sidebar.import(payload(free, { into: 'constraint', sentence: '  ' })), 'VALIDATION');
    check('blank constraint made zero HTTP requests', beforeBlank === requests.length);
    const recordPayload = payload(free, { raw: { tarot: 'FORGED_RAW' }, reading: { text: 'FORGED_READING' }, purpose: 'scene_field' });
    const record = await sidebar.import(recordPayload);
    let events = (await get('/events?limit=1000')).events;
    const imported = events.find(e => e.event_id === record.symbol_imported_event_id).payload;
    check('free draw imported as record has asked_at null and no constraint', imported.asked_at === null && imported.ask_id === null && !record.constraint_id && (await get('/view/constraints')).constraints.length === 0);
    check('renderer cannot forge raw reading or purpose', imported.raw.tarot.cards.length === 6 && imported.reading === null && imported.purpose === 'record_only' && !JSON.stringify(imported).includes('FORGED'));
    const askedAt = { ask_id: 'ask-bg-probe', beat_id: 'b-probe', at_seq: 1 };
    const asked = sidebar.draw({ subject_id: 'leon', question: '抽取时的原问题', situation: '抽取时的海滩', ask_ref: askedAt.ask_id, request_id: 'bg-adapter-draw-asked' });
    const sentencePayload = payload(asked, { into: 'constraint', sentence: '这一场先仔细观察', asked_at: askedAt, ask_id: askedAt.ask_id, ...(await target()) });
    const concurrent = await Promise.all([sidebar.import(sentencePayload), sidebar.import(sentencePayload)]);
    check('concurrent imports share one receipt and one local ledger entry', concurrent[0].symbol_imported_event_id === concurrent[1].symbol_imported_event_id && entries(asked).filter(e => e.type === 'sb.import_sent' && e.import_request_id === sentencePayload.import_request_id).length === 1);
    const countBeforeLost = (await get('/events?limit=1000')).events.length;
    let drop = true;
    intercept = async (route, opts, perform) => {
      const response = await perform();
      if (route === '/imports' && drop) { drop = false; throw Object.assign(new Error('simulated lost response after commit'), { code: 'BG_LOST_RECEIPT' }); }
      return response;
    };
    const lostPayload = payload(asked, { sentence: '', ...(await target()) });
    await reject('lost receipt after host commit', () => sidebar.import(lostPayload), 'BG_LOST_RECEIPT');
    const retried = await sidebar.import(lostPayload);
    intercept = null;
    const countAfterLost = (await get('/events?limit=1000')).events.length;
    check('lost receipt retry reuses host event without duplicate local receipt', retried.replayed === true && countAfterLost === countBeforeLost + 1 && entries(asked).filter(e => e.type === 'sb.import_sent' && e.import_request_id === lostPayload.import_request_id).length === 1);
    const filename = path.join(dataDir, 'sidebar', 'leon', 'sessions', `${asked.sidebar_session_id}.jsonl`);
    const held = `${filename}.bg-held`;
    fs.renameSync(filename, held); fs.mkdirSync(filename);
    const diskPayload = payload(asked, { into: 'constraint', sentence: '本地回执写失败仍只带入一次', asked_at: askedAt, ask_id: askedAt.ask_id, ...(await target()) });
    try { await reject('host commit followed by local ledger write failure', () => sidebar.import(diskPayload), 'SIDEBAR_RECEIPT_PENDING'); }
    finally { fs.rmdirSync(filename); fs.renameSync(held, filename); }
    const importsBeforeRepair = requests.filter(r => r === 'POST /imports').length;
    const repaired = await sidebar.import(diskPayload);
    check('retry repairs local receipt without another POST', repaired.constraint_id && requests.filter(r => r === 'POST /imports').length === importsBeforeRepair && entries(asked).filter(e => e.type === 'sb.import_sent' && e.import_request_id === diskPayload.import_request_id).length === 1);
    await reject('same id with modified asked_at is rejected', () => sidebar.import({ ...diskPayload, asked_at: { ...askedAt, at_seq: 999 } }), 'SIDEBAR_IMPORT_REUSED');
    drop = true;
    intercept = async (route, opts, perform) => { const response = await perform(); if (route === '/imports' && drop) { drop = false; throw Object.assign(new Error('lost'), { code: 'BG_LOST_RECEIPT' }); } return response; };
    const switchPayload = payload(asked);
    await reject('prepare lost receipt before switching games', () => sidebar.import(switchPayload), 'BG_LOST_RECEIPT');
    await post('/game/close'); await openGame('bg-adapter-b');
    await reject('retry cannot write into another game', () => sidebar.import(switchPayload), 'SIDEBAR_CONTEXT_CHANGED');
    check('other game remains empty after retry attempt', (await get('/events?limit=1000')).events.filter(e => e.type === 'symbol.imported').length === 0);
    await post('/game/close'); await openGame('bg-adapter-a');
    const back = await sidebar.import(switchPayload); intercept = null;
    check('retry resumes on original game and replays', back.replayed === true);
    await manager.stop(); manager.stopPromise = null; await manager.start(); await openGame('bg-adapter-a');
    const restartReceipt = await sidebar.import(payload(asked));
    check('adapter follows restarted host endpoint and new token', Boolean(restartReceipt.symbol_imported_event_id));
    await sidebar.closeSession('leon');
    sidebar.openSession({ subject: { subject_id: 'leon', display_name: 'Leon' } });
    const renewed = sidebar.draw({ subject_id: 'leon', request_id: 'bg-adapter-new-session' });
    check('draw id resets in a new session without aliasing old copy', renewed.draw_id === free.draw_id && renewed.sidebar_session_id !== free.sidebar_session_id && sidebar.copy(ref(free)).includes('问题：自由抽取'));
    await reject('closed session cannot import into current session', () => sidebar.import(payload(free)), 'SIDEBAR_SESSION_CHANGED');
    let release;
    const gate = new Promise(resolve => { release = resolve; });
    let reached;
    const atPost = new Promise(resolve => { reached = resolve; });
    intercept = async (route, opts, perform) => { if (route === '/imports') { reached(); await gate; } return perform(); };
    const pending = sidebar.import(payload(other)); await atPost;
    const close = sidebar.closeSession('hermes');
    await reject('closing session blocks new draws', () => sidebar.draw({ subject_id: 'hermes' }), 'SIDEBAR_CLOSING');
    release(); await pending; await close; intercept = null;
    check('close waits for import receipt before session_closed', entries(other).at(-1).type === 'sb.session_closed' && entries(other).at(-2).type === 'sb.import_sent');
    sidebar.openSession({ subject: { subject_id: 'hermes', display_name: 'Hermes' } });
    await sidebar.shutdown();
    const states = ['leon', 'hermes'].map(subject => JSON.parse(fs.readFileSync(path.join(dataDir, 'sidebar', subject, 'session_state.json'))));
    check('shutdown closes every open object', states.every(state => state.status === 'CLOSED' && state.closed_reason === 'app_exit'));
    const crashDir = path.join(dataDir, 'crash-case');
    const crash1 = await createSidebar({ repoDir, dataDir: crashDir, manager, clipboard: { writeText() {} } });
    const oldSession = crash1.openSession({ subject: { subject_id: 'leon' } });
    const crash2 = await createSidebar({ repoDir, dataDir: crashDir, manager, clipboard: { writeText() {} } });
    const newSession = crash2.openSession({ subject: { subject_id: 'leon' } });
    const oldEntries = fs.readFileSync(path.join(crashDir, 'sidebar', 'leon', 'sessions', `${oldSession.sidebar_session_id}.jsonl`), 'utf8').trim().split('\n').map(JSON.parse);
    check('crash reopen adds interrupted and opens a distinct session', oldEntries.at(-1).type === 'sb.session_interrupted' && oldSession.sidebar_session_id !== newSession.sidebar_session_id);
    await crash2.shutdown();
    check('no model events or model/input requests', !(await get('/events?limit=1000')).events.some(e => e.type === 'model.call_recorded') && requests.every(r => !r.includes('/input') && !r.includes('/model/')));
    console.log(JSON.stringify({ passed, model_calls: 0, input_requests: 0, dataDir, requests: requests.length }));
  } finally { intercept = null; await sidebar.shutdown().catch(() => {}); await manager.stop(); globalThis.fetch = actualFetch; }
})().catch(error => { console.error(error.stack); process.exitCode = 1; });
