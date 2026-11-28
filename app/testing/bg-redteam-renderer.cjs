'use strict';
// Execute the real JSX component functions with a tiny in-memory hook runner.
// No browser, no DOM, no network, no /input and no model path.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const { pathToFileURL } = require('node:url');
const { SettingsStore } = require('../electron/storage.cjs');
const appDir = path.resolve(__dirname, '..');
const root = path.join(appDir, '.testdata-bg-redteam', `renderer-${Date.now()}`);
let passed = 0;
function check(label, condition) { assert.ok(condition, label); passed++; console.log(`[PASS] ${label}`); }
function hooks() {
  const cells = []; let cursor = 0, dirty = true, effects = [], component, props, tree;
  const useState = initial => {
    const index = cursor++;
    cells[index] ||= { value: typeof initial === 'function' ? initial() : initial };
    return [cells[index].value, value => { const next = typeof value === 'function' ? value(cells[index].value) : value; if (!Object.is(next, cells[index].value)) { cells[index].value = next; dirty = true; } }];
  };
  const useRef = initial => { const index = cursor++; cells[index] ||= { current: initial }; return cells[index]; };
  const useEffect = (callback, deps) => {
    const index = cursor++, old = cells[index];
    if (!old || !deps || deps.some((value, i) => !Object.is(value, old.deps[i]))) { cells[index] = { deps, cleanup: old?.cleanup }; effects.push(() => { old?.cleanup?.(); cells[index].cleanup = callback(); }); }
  };
  return { useState, useRef, useEffect,
    React: { Fragment: Symbol('fragment'), createElement: (type, attrs, ...children) => ({ type, props: attrs || {}, children: children.flat(Infinity) }) },
    async mount(fn, initial) { component = fn; props = initial; return this.update(); },
    async update(next) {
      if (next) { props = next; dirty = true; }
      for (let i = 0; i < 30; i++) {
        if (dirty) { cursor = 0; dirty = false; effects = []; tree = component(props); effects.forEach(effect => effect()); }
        await new Promise(resolve => setImmediate(resolve));
        if (!dirty) return tree;
      }
      throw new Error('hook runner failed to settle');
    },
  };
}
function find(node, predicate) {
  if (node && typeof node === 'object') {
    if (predicate(node)) return node;
    for (const child of node.children || []) { const value = find(child, predicate); if (value) return value; }
  }
  return null;
}
async function compiled(filename, names, runner, imports) {
  const { transformWithOxc } = await import('vite');
  const result = await transformWithOxc(fs.readFileSync(path.join(appDir, 'src', filename), 'utf8'), filename, { jsx: { runtime: 'classic' } });
  const source = result.code.replace(/^import[^\n]*\n/gm, '').replace(/\bexport\s+(?=(?:function|const|class)\b)/g, '');
  return vm.runInNewContext(source + `\n({${names.join(',')}})`, { ...runner, ...imports, console, crypto: globalThis.crypto, setTimeout, clearTimeout, queueMicrotask });
}
function persisted(label, saved) {
  const directory = path.join(root, label), filename = path.join(directory, 'settings', 'settings.json');
  fs.mkdirSync(path.dirname(filename), { recursive: true }); fs.writeFileSync(filename, JSON.stringify(saved));
  return new SettingsStore(directory);
}

(async () => {
  const sidebar = await import(pathToFileURL(path.join(appDir, 'src', 'sidebar.js')).href);
  const settingsHelpers = await import(pathToFileURL(path.join(appDir, 'src', 'settings.js')).href);
  const { GameClient } = await import(pathToFileURL(path.join(appDir, 'src', 'client.js')).href);
  const cases = [
    ['env-reference', { providers: [{ id: 'env-http', kind: 'anthropic', base_url: null, key_ref: { store: 'env', name: 'BG_FAKE_ENV_KEY' } }], roles: { beat: { provider: 'env-http', model: 'old-model' } }, rules: { check_proposal_cap: 2, recent_beats: 6, sidequest_module: 'off' } }],
    ['same-kind-active', { providers: [{ id: 'http-1', kind: 'anthropic', base_url: 'https://one.invalid/v1', key_ref: { store: 'os_keychain', name: 'BG_FAKE_ONE' } }, { id: 'http-2', kind: 'anthropic', base_url: 'https://two.invalid/v1', key_ref: { store: 'os_keychain', name: 'BG_FAKE_TWO' } }], roles: { beat: { provider: 'http-2', model: 'selected-two-model' } }, rules: { check_proposal_cap: 2, recent_beats: 6, sidequest_module: 'off' } }],
  ];
  for (const [label, saved] of cases) {
    const runner = hooks(), store = persisted(label, saved);
    const component = await compiled('Settings.jsx', ['Settings'], runner, { ...sidebar, ...settingsHelpers, providers: settingsHelpers.providerDefinitions });
    const host = { settings: { get: async () => store.get(), set: async patch => ({ ...store.set(JSON.parse(JSON.stringify(patch))), synced: true }) }, secrets: { list: async () => [] } };
    const props = { state: { endpoint: { status: 'ready', health: { narrator: { adapter: 'unavailable' } } } }, client: { refreshHealth: async () => {} }, host, Modal() {}, onClose() {}, notify() {} };
    let tree = await runner.mount(component.Settings, props);
    const cap = find(tree, node => node.type === 'input' && node.props.type === 'number' && node.props.max === '10');
    assert.ok(cap, 'real Settings component contains the cap field');
    cap.props.onChange({ target: { value: '3' } });
    tree = await runner.update();
    await find(tree, node => node.type === 'form').props.onSubmit({ preventDefault() {} });
    await runner.update();
    const changed = store.get();
    check(`${label}: rules can be saved`, changed.rules.check_proposal_cap === 3);
    check(`${label}: selected provider survives ordinary save`, changed.roles.beat.provider === saved.roles.beat.provider);
    check(`${label}: all provider details survive ordinary rule save`, saved.providers.every(provider => JSON.stringify(changed.providers.find(item => item.id === provider.id)) === JSON.stringify(provider)));
  }
  const current = { endpoint: { status: 'ready', port: 9999, token: 'bg-no-network' }, connected: true, game: { game_id: 'bg-a', branch_id: 'main' } };
  const client = new GameClient({}); client.patch(current);
  let reads = [];
  client.request = async route => { reads.push(route); return route.includes('expired') ? { constraints: [], expired: [{ constraint_id: 'cn-1', kind: 'past_constraint', content: { attitude: '历史句子' } }] } : { constraints: [] }; };
  await client.refreshConstraints();
  check('left live collection stays empty while card history keeps the sentence', client.getSnapshot().constraints.length === 0 && sidebar.constraintText(sidebar.historicalMaterial('cn-1', client.getSnapshot())) === '历史句子');
  let release;
  const late = new Promise(resolve => { release = resolve; });
  client.request = () => late;
  const old = client.refreshConstraints();
  await client.onHostStatus({ status: 'down' });
  release({ constraints: [{ constraint_id: 'cn-stale', content: { attitude: '旧引擎句子' } }], expired: [] });
  await old;
  check('down status clears live and history and ignores stale responses', client.getSnapshot().constraints.length === 0 && client.getSnapshot().constraintHistory.length === 0);
  const blocked = new GameClient({}); blocked.patch({ ...current, sidebarImporting: true });
  blocked.request = async () => { throw new Error('blocked ordinary actions must not send requests'); };
  await Promise.all([blocked.createGame(), blocked.connectGame('other'), blocked.openReadOnly('other'), blocked.submit({}), blocked.regenerate('x'), blocked.restore('x')]);
  check('in-flight import blocks ordinary game write and switch entry points', blocked.getSnapshot().game.game_id === 'bg-a');
  let importBodies = [], first = true;
  const transfer = new sidebar.SidebarTransfer({ sidebar: { allowedInto: async () => ['record'], import: async body => { importBodies.push(structuredClone(body)); if (first) { first = false; throw new Error('lost receipt'); } return { symbol_imported_event_id: 'bg-receipt' }; } } },
    { draw: { sidebar_session_id: 'sb-bg', draw_id: 'dr-0001' }, target: { game_id: 'bg-a', branch_id: 'main' } }, () => 'bg-request-1');
  await assert.rejects(transfer.send({ into: 'record', sentence: ' ' }), /lost receipt/);
  await transfer.send({ into: 'record', sentence: ' ' });
  check('free transfer has null anchor and byte-identical retry payload', importBodies[0].asked_at === null && importBodies[0].ask_id === null && JSON.stringify(importBodies[0]) === JSON.stringify(importBodies[1]));
  const eventHelpers = await import(pathToFileURL(path.join(appDir, 'src', 'events.js')).href);
  const clientHelpers = await import(pathToFileURL(path.join(appDir, 'src', 'client.js')).href);
  const runner = hooks();
  const component = await compiled('Sidebar.jsx', ['Sidebar'], runner, { ...sidebar, ...eventHelpers, ...clientHelpers });
  const uiClient = new GameClient({});
  uiClient.refreshConstraints = async () => {};
  const uiInitial = { ...current, cursor: 1, events: [{ event_id: 'bg-scene', seq: 1, type: 'scene.entered', scene_id: 'hs-0001', payload: { location_id: 'drowned_sailors' } }] };
  uiClient.patch(uiInitial);
  let loseReceipt;
  const responseLost = new Promise(resolve => { loseReceipt = resolve; });
  const bodies = [];
  let lose = true;
  const uiHost = { sidebar: {
    openSession: async () => ({ sidebar_session_id: 'sb-ui' }),
    draw: async body => ({ ...body, draw_id: 'dr-0001', sidebar_session_id: 'sb-ui', subject: sidebar.sidebarSubject, session_status: 'OPEN', items: [] }),
    allowedInto: async () => ['constraint', 'record'],
    import: async body => { bodies.push(structuredClone(body)); return lose ? responseLost : { symbol_imported_event_id: 'ui-sent', constraint_id: 'cn-ui' }; },
  } };
  const uiProps = () => ({ state: uiClient.getSnapshot(), client: uiClient, host: uiHost, Modal() {}, Icon() {}, notify() {}, onImported() {} });
  let tree = await runner.mount(component.Sidebar, uiProps());
  await find(tree, node => node.type === 'button' && node.children.includes('抽一次')).props.onClick();
  tree = await runner.update();
  find(tree, node => node.type === 'button' && node.children.includes('带入…')).props.onClick();
  tree = await runner.update();
  const firstForm = find(tree, node => typeof node.type === 'function' && node.type.name === 'ImportDialog');
  assert.ok(firstForm);
  uiClient.patch({ sidebarImporting: true });
  const lost = firstForm.props.transfer.send({ into: 'constraint', sentence: '同一场的待补回执句子' });
  lost.catch(() => {});
  await new Promise(resolve => setImmediate(resolve));
  await uiClient.onHostStatus({ status: 'down', port: null, token: null });
  await runner.update(uiProps());
  loseReceipt({ ok: false, error: 'BG_LOST_RECEIPT' });
  await assert.rejects(lost, /BG_LOST_RECEIPT/);
  uiClient.patch({ sidebarImporting: false, endpoint: { ...current.endpoint, token: 'bg-restarted-token' }, connected: true });
  tree = await runner.update(uiProps());
  let secondForm = find(tree, node => typeof node.type === 'function' && node.type.name === 'ImportDialog');
  if (!secondForm) {
    find(tree, node => node.type === 'button' && node.children.includes('带入…')).props.onClick();
    tree = await runner.update();
    secondForm = find(tree, node => typeof node.type === 'function' && node.type.name === 'ImportDialog');
  }
  assert.ok(secondForm);
  lose = false;
  await secondForm.props.transfer.send({ into: 'constraint', sentence: '同一场的待补回执句子' });
  console.log(JSON.stringify({ lifecycle_first_id: bodies[0].import_request_id, lifecycle_retry_id: bodies[1].import_request_id, modal_recreated: firstForm.props.transfer !== secondForm.props.transfer }));
  check('engine restart after uncertain receipt preserves the same import request identity in actual Sidebar JSX', bodies[0].import_request_id === bodies[1].import_request_id);
  secondForm.props.onSuccess({ symbol_imported_event_id: 'ui-sent', constraint_id: 'cn-ui' }, '同一场的待补回执句子', 'constraint');
  tree = await runner.update(uiProps());
  find(tree, node => node.type === 'button' && node.children.includes('带入…')).props.onClick();
  tree = await runner.update();
  const cancelForm = find(tree, node => typeof node.type === 'function' && node.type.name === 'ImportDialog');
  const dialogRunner = hooks();
  const dialogComponent = await compiled('Sidebar.jsx', ['ImportDialog'], dialogRunner, { ...sidebar, ...eventHelpers, ...clientHelpers });
  let dialogTree = await dialogRunner.mount(dialogComponent.ImportDialog, cancelForm.props);
  find(dialogTree, node => node.type === 'textarea').props.onChange({ target: { value: '主动返回后继续同一句' } });
  dialogTree = await dialogRunner.update();
  find(dialogTree, node => node.type === 'input' && node.props.value === 'constraint').props.onChange();
  dialogTree = await dialogRunner.update();
  uiHost.sidebar.import = async body => { bodies.push(structuredClone(body)); return { ok: false, error: 'BG_CLOSE_RETRY' }; };
  await find(dialogTree, node => node.type === 'form').props.onSubmit({ preventDefault() {} });
  dialogTree = await dialogRunner.update();
  const pendingId = bodies.at(-1).import_request_id;
  find(dialogTree, node => node.type === 'button' && node.children.includes('返回')).props.onClick();
  tree = await runner.update(uiProps());
  check('failed import can return to the page while retaining the exact typed sentence', !find(tree, node => typeof node.type === 'function' && node.type.name === 'ImportDialog') && cancelForm.props.draft.sentence === '主动返回后继续同一句');
  find(tree, node => node.type === 'button' && node.children.includes('带入…')).props.onClick();
  tree = await runner.update();
  const resumed = find(tree, node => typeof node.type === 'function' && node.type.name === 'ImportDialog');
  check('reopening the same draw and target restores sentence destination and pending identity', resumed.props.transfer === cancelForm.props.transfer && resumed.props.draft.sentence === '主动返回后继续同一句' && resumed.props.draft.into === 'constraint' && resumed.props.transfer.pending.payload.import_request_id === pendingId);
  uiClient.patch({ game: { game_id: 'bg-b', branch_id: 'main' }, events: [{ event_id: 'bg-b-scene', seq: 1, type: 'scene.entered', scene_id: 'hs-0001', payload: { location_id: 'drowned_sailors' } }] });
  tree = await runner.update(uiProps());
  const beforeDifferentGame = bodies.length;
  await assert.rejects(resumed.props.transfer.send({ into: 'constraint', sentence: '主动返回后继续同一句' }), /手札或场景已变化/);
  check('actual game change closes the form and old transfer makes no write', !find(tree, node => typeof node.type === 'function' && node.type.name === 'ImportDialog') && bodies.length === beforeDifferentGame);
  uiClient.patch({ game: uiInitial.game, events: uiInitial.events });
  tree = await runner.update(uiProps());
  find(tree, node => node.type === 'button' && node.children.includes('带入…')).props.onClick();
  tree = await runner.update();
  const returned = find(tree, node => typeof node.type === 'function' && node.type.name === 'ImportDialog');
  uiHost.sidebar.import = async body => { bodies.push(structuredClone(body)); return { symbol_imported_event_id: 'ui-recovered', constraint_id: 'cn-recovered' }; };
  await returned.props.transfer.send({ into: 'constraint', sentence: '主动返回后继续同一句' });
  check('returning to the original target continues the original pending request', returned.props.transfer === resumed.props.transfer && bodies.at(-1).import_request_id === pendingId);
  returned.props.onSuccess({ symbol_imported_event_id: 'ui-recovered', constraint_id: 'cn-recovered' }, '主动返回后继续同一句', 'constraint');
  tree = await runner.update(uiProps());
  find(tree, node => node.type === 'button' && node.children.includes('带入…')).props.onClick();
  tree = await runner.update();
  const freshForm = find(tree, node => typeof node.type === 'function' && node.type.name === 'ImportDialog');
  check('successful import clears its draft and the next deliberate import starts fresh', freshForm.props.transfer !== returned.props.transfer && freshForm.props.transfer.pending === null && freshForm.props.draft.sentence === '');
  console.log(JSON.stringify({ passed, native_ui_opened: 0, model_calls: 0, network_requests: 0, root }));
})().catch(error => { console.error(error.stack); process.exitCode = 1; });
