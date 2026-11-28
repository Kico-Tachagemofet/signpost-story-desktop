// T-054F map UI tests — pure renderer-core oracles (buildViewModel / staged move / strict
// payload / URL lock / aspect+pointer math) PLUS a fake-DOM layer that mounts the REAL
// mountMap() controller and locks the QA regressions: bridge-origin background URL, floating
// window default size/position/drag/clamp, raster aspect, same-scene incremental updates
// (DOM identity + viewport + staged + active drag preserved), and interaction gating.
const path = require('path');
const fs = require('fs');
const M = require(path.join(__dirname, '..', 'st_ext', 'st-dnd', 'map_view.js'));
const INDEX_SOURCE = fs.readFileSync(path.join(__dirname, '..', 'st_ext', 'st-dnd', 'index.js'), 'utf8');

let pass = 0, fail = 0;
function ok(c, msg) { if (c) { pass++; } else { fail++; console.log('  ✗ FAIL:', msg); } }
function near(a, b, eps) { return Math.abs(a - b) <= (eps == null ? 1e-9 : eps); }

// ── live ST stacking contract: DND surfaces above the 99990 FAB, below ST modals ──
const Z = M.UI_Z_INDEX || {};
ok(Z.EXTERNAL_FAB_CEILING < Z.SCENE && Z.SCENE < Z.SIDE && Z.SIDE < Z.PANEL
   && Z.PANEL < Z.MAP_TOGGLE && Z.MAP_TOGGLE < Z.MAP_WINDOW
   && Z.MAP_WINDOW < Z.ST_MODAL_FLOOR,
   'z-index contract: external FAB < scene < side < panel < map toggle < map window < ST modal');
ok(INDEX_SOURCE.includes('const DND_UI_Z      = STDNDMap.UI_Z_INDEX;')
   && INDEX_SOURCE.includes('z-index:${DND_UI_Z.MAP_TOGGLE}')
   && INDEX_SOURCE.includes('z-index:${DND_UI_Z.PANEL}')
   && INDEX_SOURCE.includes('z-index:${DND_UI_Z.SIDE}')
   && INDEX_SOURCE.includes('z-index:${DND_UI_Z.SCENE}'),
   'index panel/toggle CSS and inline fallbacks all consume the shared map_view z-index contract');
ok(!/z-index:(?:10039|10040|99997|99998|99999)\b/.test(
     INDEX_SOURCE + fs.readFileSync(path.join(__dirname, '..', 'st_ext', 'st-dnd', 'map_view.js'), 'utf8')),
   'obsolete hard-coded DND stacking values cannot silently cover the map entry again');

function rasterDto() {
  return {
    ok: true, view_schema: 1, available: true, scene_instance_id: 'scene-000123', revision: 3,
    model: 'graph', scene_def_id: 's.demo', title: '船长室',
    background: { url: '/dnd/spatial/asset/background?scene_instance_id=scene-000123',
      mime: 'image/webp', width_px: 1800, height_px: 1200, alt: '图' },
    layout: { mode: 'raster',
      nodes: [
        { view_id: 'n0', label: '甲板', x: 0.2, y: 0.6, destination: { model: 'graph', node_id: 'a' } },
        { view_id: 'n1', label: '门口', x: 0.5, y: 0.5, destination: { model: 'graph', node_id: 'b' } },
        { view_id: 'n2', label: '内室', x: 0.8, y: 0.4, destination: { model: 'graph', node_id: 'c' } }
      ],
      edges: [ { from: 'n0', to: 'n1', cost_ft: 20, parallel: 0 },
               { from: 'n1', to: 'n2', cost_ft: 5, parallel: 0 },
               { from: 'n0', to: 'n1', cost_ft: 30, parallel: 1 } ] },
    tokens: [
      { entity_id: 'entity-000001', name: 'Ada', side: 'party', status: 'active', is_current: true, controllable: true, position: { kind: 'node', view_id: 'n0', label: '甲板' } },
      { entity_id: 'entity-000002', name: '守卫', side: 'foe', status: 'active', is_current: false, controllable: false, position: { kind: 'edge', from: 'n0', to: 'n1', fraction: 0.25, label: '途中' } },
      { entity_id: 'entity-000003', name: '尸', side: 'foe', status: 'dead', is_current: false, controllable: false, position: { kind: 'node', view_id: 'n2', label: '内室' } },
      { entity_id: 'entity-000004', name: 'Leon', side: 'party', status: 'active', is_current: false, controllable: false, position: { kind: 'node', view_id: 'n0', label: '甲板' } },
      { entity_id: 'entity-000005', name: '漂', side: 'party', status: 'down', is_current: false, controllable: false, position: null }
    ],
    regions: [ { region_id: 'region-000001', name: '匕首之云', anchors: [
      { kind: 'node', view_id: 'n1', label: '门口' }, { kind: 'edge', from: 'n0', to: 'n1', fraction: 0.5, label: '途中' } ] } ],
    warnings: []
  };
}

// ════════ pure core ════════

// ── buildViewModel ──
const vm = M.buildViewModel(rasterDto());
ok(vm.available && vm.mode === 'raster' && vm.nodeList.length === 3, 'view model keeps raster mode + all nodes');
ok(vm.background && vm.background.url.indexOf('scene-000123') >= 0, 'background url carried through');
const parallel = vm.edges.filter(function (e) { return e.from === 'n0' && e.to === 'n1'; });
ok(parallel.length === 2 && parallel[0].curve !== parallel[1].curve, 'parallel edges get distinct curve offsets (never overlap)');
const onN0 = vm.tokens.filter(function (t) { return t.token.position.kind === 'node' && t.token.position.view_id === 'n0'; });
ok(onN0.length === 2 && (onN0[0].x !== onN0[1].x || onN0[0].y !== onN0[1].y), 'same-node tokens fan out (no full overlap)');
const edgeTok = vm.tokens.find(function (t) { return t.token.entity_id === 'entity-000002'; });
ok(edgeTok && Math.abs(edgeTok.x - (0.2 + (0.5 - 0.2) * 0.25)) < 0.05, 'internal edge token placed at fraction along the edge');
ok(vm.unlocated.length === 1 && vm.unlocated[0].entity_id === 'entity-000005', 'unlocated (position null) token goes to the unplaced bin');
ok(vm.regions[0].points.length === 2, 'region anchors (node + edge) both projected to points');

// ── P1-3: world aspect from the DTO's intrinsic image ratio ──
ok(near(vm.world.w, 1) && near(vm.world.h, 1200 / 1800), '1800×1200 raster → world 1 × 2/3 (landscape, not square)');
ok(near(vm.nodes.n1.wx, 0.5) && near(vm.nodes.n1.wy, 0.5 * (1200 / 1800)), 'node world y scales by aspect');
const portrait = rasterDto();
portrait.background.width_px = 1200; portrait.background.height_px = 1800;
const pvm = M.buildViewModel(portrait);
ok(near(pvm.world.h, 1.5) && near(pvm.nodes.n1.wy, 0.75), '1200×1800 raster → world 1 × 1.5, node y scales up');
ok(near(M.worldOf(null).h, 1) && near(M.worldOf({ width_px: 0, height_px: 5 }).h, 1), 'schematic / bad dims → square world');

// ── P1-3: meet-aware pointer transform (client px → world) ──
const vbL = { x: 0, y: 0, w: 1, h: 2 / 3 };
let w1 = M.clientToWorld({ left: 0, top: 0, width: 900, height: 600 }, vbL, 450, 300);
ok(w1 && near(w1[0], 0.5) && near(w1[1], 1 / 3), 'matching-aspect rect: center px → world center');
let w2 = M.clientToWorld({ left: 0, top: 0, width: 900, height: 900 }, vbL, 450, 450);
ok(w2 && near(w2[0], 0.5) && near(w2[1], 1 / 3), 'square rect letterboxes landscape world: y offset compensated');
let w3 = M.clientToWorld({ left: 0, top: 0, width: 900, height: 900 }, { x: 0, y: 0, w: 1, h: 1.5 }, 450, 450);
ok(w3 && near(w3[0], 0.5) && near(w3[1], 0.75), 'square rect letterboxes portrait world: x offset compensated');
ok(M.clientToWorld({ left: 0, top: 0, width: 0, height: 0 }, vbL, 1, 1) === null, 'degenerate rect → null (no hit)');

// ── schematic: partial coords still deterministic + byte-stable ──
const schDto = rasterDto();
schDto.background = null; schDto.layout.mode = 'schematic';
schDto.layout.nodes[1].x = null; schDto.layout.nodes[1].y = null;   // n1 unplaced
const s1 = M.buildViewModel(schDto), s2 = M.buildViewModel(schDto);
ok(s1.mode === 'schematic' && JSON.stringify(s1.nodeList) === JSON.stringify(s2.nodeList), 'schematic view model byte-stable');

// ── clamp ──
ok(M.clampZoom(0.1) === M.ZOOM_MIN && M.clampZoom(99) === M.ZOOM_MAX && M.clampZoom(1.5) === 1.5, 'zoom clamped to [0.5,3.5]');
ok(M.tokenStackOffsets(1).length === 1 && M.tokenStackOffsets(4).length === 4, 'stack offsets scale with token count');

// ── P1-1: bridge-origin background URL lock ──
const BASE = 'http://127.0.0.1:8849';
const ASSET = '/dnd/spatial/asset/background?scene_instance_id=scene-000123';
ok(M.resolveBackgroundUrl(ASSET, BASE) === BASE + ASSET, 'DTO-relative asset path re-bases onto the bridge origin');
ok(M.resolveBackgroundUrl(ASSET, BASE + '/') === BASE + ASSET, 'trailing-slash base normalized');
const ATLAS_ASSET = '/dnd/map/asset/background?view_id=scene%3As.demo';
ok(M.resolveBackgroundUrl(ATLAS_ASSET, BASE) === BASE + ATLAS_ASSET,
   'atlas preview asset path is also bridge-origin locked and accepted');
const urlRejects = [
  ['http://evil.example/x.png', BASE], ['https://evil.example/x.png', BASE],
  ['//evil.example/dnd/spatial/asset/x', BASE], ['/other/path.png', BASE],
  ['dnd/spatial/asset/x', BASE], ['/dnd/spatial/asset/../secret', BASE],
  ['/dnd/map/asset/../secret', BASE], ['/dnd/map/asset\\x', BASE],
  ['/dnd/spatial/asset\\x', BASE], ['javascript:alert(1)', BASE],
  ['data:text/html;base64,AAAA', BASE], ['data:image/svg+xml;base64,AAAA', BASE],
  [ASSET, null], [ASSET, ''], [ASSET, 'not-a-url'], [ASSET, 'http://h/withpath'],
  ['', BASE], [null, BASE]
];
ok(urlRejects.every(function (p) { return M.resolveBackgroundUrl(p[0], p[1]) === null; }),
   'external/ST-origin/traversal/scriptish URLs + bad bases ALL resolve to null (no image)');
ok(M.resolveBackgroundUrl('data:image/png;base64,iVBORw0KGgo=', null) === 'data:image/png;base64,iVBORw0KGgo=',
   'self-contained data:image URI allowed (offline demo harness)');

// ── P1-2: window geometry pure helpers ──
const dwr = M.defaultWindowRect(1280, 800);
ok(dwr.width === 860 && dwr.height === 560 && dwr.left === 210 && dwr.top > 0
   && dwr.left + dwr.width <= 1280 && dwr.top + dwr.height <= 800,
   'default window rect: responsive nonzero size, visible, inside viewport');
const small = M.defaultWindowRect(320, 480);
ok(small.width === 288 && small.height >= 240 && small.left >= 0 && small.top >= 0,
   'narrow viewport still yields a usable nonzero window');
ok(M.clampWindowPos(-50, -50, 400, 300, 1280, 800).left === 0
   && M.clampWindowPos(-50, -50, 400, 300, 1280, 800).top === 0
   && M.clampWindowPos(9999, 9999, 400, 300, 1280, 800).left === 880
   && M.clampWindowPos(9999, 9999, 400, 300, 1280, 800).top === 500,
   'window position clamps into the viewport on both sides');
const fitShrink = M.fitWindowRect(210, 48, 860, 504, 640, 480);
ok(fitShrink.width === 640 && fitShrink.height === 480 && fitShrink.left === 0 && fitShrink.top === 0,
   'fitWindowRect shrinks an oversized window to the viewport, then clamps position');
const fitKeep = M.fitWindowRect(100, 60, 400, 300, 1280, 720);
ok(fitKeep.width === 400 && fitKeep.height === 300 && fitKeep.left === 100 && fitKeep.top === 60,
   'fitWindowRect leaves a fitting window untouched');
const fitTiny = M.fitWindowRect(0, 0, 860, 504, 200, 200);
ok(fitTiny.width === 200 && fitTiny.height === 200 && fitTiny.left === 0 && fitTiny.top === 0,
   'fitWindowRect handles a viewport below the CSS minimums (window == viewport)');
const resizeGrow = M.resizeWindowRect(210, 48, 860, 504, 100, 80, 1280, 720);
ok(resizeGrow.left === 210 && resizeGrow.top === 48
   && resizeGrow.width === 960 && resizeGrow.height === 584,
   'resizeWindowRect grows from the bottom-right while keeping the top-left anchor');
const resizeFloor = M.resizeWindowRect(210, 48, 860, 504, -9999, -9999, 1280, 720);
ok(resizeFloor.width === 280 && resizeFloor.height === 240,
   'resizeWindowRect enforces the normal 280×240 usability floor');
const resizeViewport = M.resizeWindowRect(1200, 700, 400, 300, 9999, 9999, 1280, 720);
ok(resizeViewport.left === 1200 && resizeViewport.top === 700
   && resizeViewport.width === 80 && resizeViewport.height === 20,
   'resizeWindowRect relaxes minimums at the viewport edge and never crosses it');

// ── drop / stage / strict payload ──
ok(M.resolveDropTarget(vm, 'n1').destination.node_id === 'b', 'drop on authored node resolves its destination');
ok(M.resolveDropTarget(vm, 'nX') === null, 'drop on unknown/blank resolves to no destination (snap back, zero request)');
let st = M.stageReducer(null, { type: 'reset' });
ok(st.phase === 'idle', 'initial stage idle');
st = M.stageReducer(st, { type: 'stage', target: M.resolveDropTarget(vm, 'n1') });
ok(st.phase === 'staged' && st.target.view_id === 'n1', 'valid stage → staged');
const cancelled = M.stageReducer(st, { type: 'cancel' });
ok(cancelled.phase === 'idle', 'cancel → idle (zero request)');
const sending = M.stageReducer(st, { type: 'confirm', requestId: 'req-1' });
ok(sending.phase === 'sending' && sending.requestId === 'req-1', 'confirm → sending with request id');
ok(M.stageReducer(sending, { type: 'confirm', requestId: 'req-2' }).requestId !== 'req-2'
   || M.stageReducer(M.stageReducer(null, {type:'reset'}), {type:'confirm'}).phase === 'idle',
   'confirm only fires from staged (no double-send from idle)');

const envelope = { name: 'Ada', request_id: 'move-map-0001', scene_instance_id: 'scene-000123',
  turn_token: 'scene-000123:turn-2:entity-000001', expected_revision: 3 };
const payload = M.buildMovePayload(envelope, M.resolveDropTarget(vm, 'n1').destination);
ok(JSON.stringify(Object.keys(payload).sort()) ===
   JSON.stringify(['destination', 'expected_revision', 'name', 'request_id', 'scene_instance_id', 'turn_token']),
   'strict payload = envelope + destination ONLY');
ok(payload.destination.model === 'graph' && payload.destination.node_id === 'b'
   && !('intent' in payload) && !('target' in payload) && !('path' in payload) && !('route' in payload) && !('cost' in payload),
   'payload never mixes intent/target/path/route/cost');
ok(M.buildMovePayload(envelope, { model: 'lane', index: 1 }) === null, 'non-graph destination rejected');

// ── P2-1: controllable resolution + staging gate ──
ok(M.controllableToken(vm).token.name === 'Ada', 'controllable token = current manual actor');
const noCtrl = rasterDto(); noCtrl.tokens.forEach(function (t) { t.controllable = false; });
ok(M.controllableToken(M.buildViewModel(noCtrl)) === null, 'no controllable token when none flagged');
ok(M.stageTarget(vm, 'n1') && M.stageTarget(vm, 'n1').destination.node_id === 'b', 'stageTarget: valid different node stages');
ok(M.stageTarget(vm, 'n0') === null, 'stageTarget: target == current node → null (snap back, zero request)');
ok(M.stageTarget(M.buildViewModel(noCtrl), 'n1') === null, 'stageTarget: no controllable token → nodes not operable');
ok(M.stageTarget(vm, 'nX') === null, 'stageTarget: unknown node → null');

// ── unavailable DTO renders nothing interactive ──
const un = M.buildViewModel({ ok: true, view_schema: 1, available: false, reason: 'lane' });
ok(!un.available && un.nodeList.length === 0 && un.tokens.length === 0, 'unavailable DTO → empty non-interactive model');

// ════════ fake-DOM layer: mount the REAL controller ════════
function makeDoc() {
  const doc = { _ids: {} };
  function makeEl(tag) {
    const el = {
      tagName: String(tag).toUpperCase(), ownerDocument: doc,
      children: [], parentNode: null, attrs: {}, style: {}, _listeners: {},
      textContent: '', className: '', title: '', type: '',
      setAttribute: function (k, v) { el.attrs[k] = String(v); if (k === 'id') { doc._ids[v] = el; } },
      getAttribute: function (k) { return (k in el.attrs) ? el.attrs[k] : null; },
      removeAttribute: function (k) { delete el.attrs[k]; },
      setAttributeNS: function (_ns, k, v) { el.attrs[k] = String(v); },
      appendChild: function (c) {
        if (c.parentNode) { c.parentNode.removeChild(c); }
        c.parentNode = el; el.children.push(c); return c;
      },
      append: function () { for (let i = 0; i < arguments.length; i++) { el.appendChild(arguments[i]); } },
      removeChild: function (c) { const i = el.children.indexOf(c); if (i >= 0) { el.children.splice(i, 1); } c.parentNode = null; },
      remove: function () { if (el.parentNode) { el.parentNode.removeChild(el); } },
      addEventListener: function (t, fn) { (el._listeners[t] = el._listeners[t] || []).push(fn); },
      dispatch: function (t, ev) {
        ev = ev || {};
        ev.type = t; if (!ev.target) { ev.target = el; }
        if (!ev.preventDefault) { ev.preventDefault = function () {}; }
        if (!ev.stopPropagation) { ev.stopPropagation = function () {}; }
        (el._listeners[t] || []).slice().forEach(function (fn) { fn(ev); });
      },
      setPointerCapture: function () {}, releasePointerCapture: function () {},
      getBoundingClientRect: function () { return el._rect || { left: 0, top: 0, width: 800, height: 600 }; },
      focus: function () {}, blur: function () {},
      classList: null
    };
    const set = new Set();
    el.classList = {
      add: function () { for (let i = 0; i < arguments.length; i++) { set.add(arguments[i]); } },
      remove: function () { for (let i = 0; i < arguments.length; i++) { set.delete(arguments[i]); } },
      contains: function (c) { return set.has(c); }
    };
    Object.defineProperty(el, 'firstChild', { get: function () { return el.children[0] || null; } });
    Object.defineProperty(el, 'id', {
      get: function () { return el.attrs.id || ''; },
      set: function (v) { el.attrs.id = v; doc._ids[v] = el; }
    });
    return el;
  }
  doc.createElement = function (t) { return makeEl(t); };
  doc.createElementNS = function (_ns, t) { return makeEl(t); };
  doc.getElementById = function (id) { return doc._ids[id] || null; };
  doc.head = makeEl('head');
  doc.documentElement = makeEl('html');
  const winListeners = {};
  doc.defaultView = {
    innerWidth: 1280, innerHeight: 720,
    addEventListener: function (t, fn) { (winListeners[t] = winListeners[t] || []).push(fn); },
    removeEventListener: function (t, fn) {
      const a = winListeners[t] || []; const i = a.indexOf(fn); if (i >= 0) { a.splice(i, 1); }
    },
    dispatch: function (t, ev) { (winListeners[t] || []).slice().forEach(function (fn) { fn(ev || {}); }); }
  };
  return doc;
}

function findAll(root, pred, out) {
  out = out || [];
  if (pred(root)) { out.push(root); }
  (root.children || []).forEach(function (c) { findAll(c, pred, out); });
  return out;
}
function hasClass(el, cls) {
  return String(el.attrs && el.attrs.class || '').split(/\s+/).indexOf(cls) >= 0
    || String(el.className || '').split(/\s+/).indexOf(cls) >= 0;
}
function makeHost(doc) {
  const host = doc.createElement('div');
  // Browser-consistent: while closed the window is display:none, and a real
  // getBoundingClientRect() returns an all-zero rect — the fake DOM must match,
  // or hidden-state clamp bugs (QA REWORK-1) become invisible to these tests.
  host.getBoundingClientRect = function () {
    if (!host.classList.contains('is-open')) { return { left: 0, top: 0, width: 0, height: 0 }; }
    return { left: parseFloat(host.style.left) || 0, top: parseFloat(host.style.top) || 0,
             width: parseFloat(host.style.width) || 0, height: parseFloat(host.style.height) || 0 };
  };
  return host;
}
function mountFor(dto, lockRef, confirmed, selected) {
  const doc = makeDoc();
  const host = makeHost(doc);
  const ctrl = M.mountMap(host, {
    assetBase: BASE,
    moveLocked: function () { return lockRef.v; },
    getEnvelope: function () { return envelope; },
    nextRequestId: function () { return null; },
    onConfirm: function (p) { confirmed.push(p); },
    onSelectView: function (id) { if (selected) { selected.push(id); } }
  });
  if (dto) { ctrl.update(dto); }
  const frame = host.children[0], canvas = host.children[1];
  const svg = canvas.children[0];
  svg._rect = { left: 0, top: 0, width: 900, height: 600 };
  return { doc: doc, host: host, ctrl: ctrl, frame: frame, canvas: canvas, svg: svg,
    layer: function (i) { return svg.children[i]; } };   // 0 defs·1 paper·2 bg·3 regions·4 edges·5 nodes·6 tokens
}

// ── DOM · H1: world/local selector is renderer-owned, safe, and non-dragging ──
{
  const selected = [];
  const m = mountFor(rasterDto(), { v: false }, [], selected);
  const nav = findAll(m.frame, function (e) { return e.tagName === 'SELECT'; })[0];
  m.ctrl.setViews([
    { id: 'world', title: 'Stormwreck · 世界地图', live: false },
    { id: 'scene:s.demo', title: '沉船下层', live: true }
  ], 'scene:s.demo');
  ok(nav && nav.children.length === 2 && nav.value === 'scene:s.demo'
     && nav.style.display === ''
     && nav.children[1].textContent.indexOf('当前战斗') >= 0,
     'setViews renders a visible world/local selector and marks the live map');
  nav.value = 'world';
  nav.dispatch('change', {});
  ok(selected.length === 1 && selected[0] === 'world',
     'changing the selector emits exactly the selected opaque view id');
  m.ctrl.open();
  const l0 = parseFloat(m.host.style.left), t0 = parseFloat(m.host.style.top);
  m.frame.dispatch('pointerdown', { target: nav, clientX: 400, clientY: 80, pointerId: 22 });
  m.frame.dispatch('pointermove', { target: nav, clientX: 900, clientY: 400, pointerId: 22 });
  ok(parseFloat(m.host.style.left) === l0 && parseFloat(m.host.style.top) === t0,
     'using the map selector never starts a title-bar window drag');
  m.ctrl.setViews([{ id: 'world', title: '世界地图', live: false }], 'world');
  ok(nav.style.display === 'none', 'single world-only view hides the redundant selector');
}

ok(INDEX_SOURCE.includes("fetch(BRIDGE + '/dnd/map/catalog'")
   && INDEX_SOURCE.includes("fetch(BRIDGE + '/dnd/map/view?view_id='")
   && !INDEX_SOURCE.includes("if (!sp || !sp.active) { hideMap(); return; }"),
   'index lifecycle is atlas-backed and no longer hides the entry outside active graph combat');
function nodeGroupByLabel(m, label) {
  return findAll(m.layer(5), function (e) { return hasClass(e, 'stdnd-map-nodegroup'); })
    .find(function (g) { return g.children[2] && g.children[2].textContent === label; }) || null;
}
function tokenGroups(m) {
  return findAll(m.layer(6), function (e) { return hasClass(e, 'stdnd-map-tokengroup'); });
}
function stagedEl(m) { return m.canvas.children[2]; }

// ── DOM · P1-2: production window default geometry + title-bar drag + clamp ──
{
  const m = mountFor(rasterDto(), { v: false }, []);
  const mapStyle = m.doc.getElementById('stdnd-map-style');
  ok(mapStyle && mapStyle.textContent.includes('z-index:' + Z.MAP_WINDOW + ';'),
     'mounted production map stylesheet uses the shared MAP_WINDOW z-index');
  ok(mapStyle.textContent.includes('box-sizing:border-box;padding:6px')
     && mapStyle.textContent.includes('height:8px;margin:4px 2px 0')
     && !mapStyle.textContent.includes('height:15px;border:1px solid #43290f'),
     'map window uses the slim nautical field-atlas frame, not the old bulky scroll roller');
  m.ctrl.open();
  const w = parseFloat(m.host.style.width), h = parseFloat(m.host.style.height);
  const l = parseFloat(m.host.style.left), t = parseFloat(m.host.style.top);
  ok(w === 860 && h === 504 && l === 210 && t > 0 && l + w <= 1280 && t + h <= 720,
     'open(): production window gets nonzero default size at a visible in-viewport position');
  m.frame.dispatch('pointerdown', { clientX: 400, clientY: 80, pointerId: 1 });
  m.frame.dispatch('pointermove', { clientX: 460, clientY: 140 });
  ok(parseFloat(m.host.style.left) === l + 60 && parseFloat(m.host.style.top) === t + 60,
     'title-bar drag moves the window');
  m.frame.dispatch('pointermove', { clientX: 99999, clientY: 99999 });
  ok(parseFloat(m.host.style.left) === 1280 - 860 && parseFloat(m.host.style.top) === 720 - 504,
     'window drag clamps inside the viewport (never lost off-screen)');
  m.frame.dispatch('pointerup', {});
  m.frame.dispatch('pointermove', { clientX: 0, clientY: 0 });
  ok(parseFloat(m.host.style.left) === 1280 - 860, 'drag ends on pointerup (no ghost drag)');
}

// ── DOM · REWORK-1: hidden → open must land centered (zero-rect clamp must not clobber) ──
{
  const m = mountFor(rasterDto(), { v: false }, []);
  const r0 = m.host.getBoundingClientRect();
  ok(r0.width === 0 && r0.height === 0 && r0.left === 0 && r0.top === 0,
     'closed window reports an all-zero rect (browser display:none behavior)');
  m.ctrl.open();
  const l = parseFloat(m.host.style.left), t = parseFloat(m.host.style.top);
  const w = parseFloat(m.host.style.width), h = parseFloat(m.host.style.height);
  ok(w === 860 && h === 504 && l === 210 && t === 48,
     '1280×720 first open: window actually lands centered, not clamped to the top-left corner');
}

// ── DOM · REWORK-2: viewport resize constrains size FIRST, then position ──
{
  const m = mountFor(rasterDto(), { v: false }, []);
  m.ctrl.open();
  m.doc.defaultView.innerWidth = 640; m.doc.defaultView.innerHeight = 480;
  m.doc.defaultView.dispatch('resize');
  const l = parseFloat(m.host.style.left), t = parseFloat(m.host.style.top);
  const w = parseFloat(m.host.style.width), h = parseFloat(m.host.style.height);
  ok(w <= 640 && h <= 480 && l >= 0 && t >= 0 && l + w <= 640 && t + h <= 480,
     '1280×720 open → 640×480 resize: window shrinks; all four edges stay inside the viewport');
  m.doc.defaultView.innerWidth = 200; m.doc.defaultView.innerHeight = 200;
  m.doc.defaultView.dispatch('resize');
  const l2 = parseFloat(m.host.style.left), t2 = parseFloat(m.host.style.top);
  const w2 = parseFloat(m.host.style.width), h2 = parseFloat(m.host.style.height);
  ok(w2 <= 200 && h2 <= 200 && l2 >= 0 && t2 >= 0 && l2 + w2 <= 200 && t2 + h2 <= 200
     && m.host.style.minWidth === '200px' && m.host.style.minHeight === '200px',
     'viewport below CSS min-width/min-height: inline min relaxed, window stays fully on-screen');
  m.doc.defaultView.innerWidth = 1280; m.doc.defaultView.innerHeight = 720;
  m.doc.defaultView.dispatch('resize');
  ok(m.host.style.minWidth === '' && m.host.style.minHeight === '',
     'viewport back above the minimums: inline min override cleared (CSS minimums restored)');
}

// ── DOM · REWORK-3: title-bar lostpointercapture ends the window drag ──
{
  const m = mountFor(rasterDto(), { v: false }, []);
  m.ctrl.open();
  const l0 = parseFloat(m.host.style.left), t0 = parseFloat(m.host.style.top);
  m.frame.dispatch('pointerdown', { clientX: 400, clientY: 80, pointerId: 1 });
  m.frame.dispatch('lostpointercapture', {});
  m.frame.dispatch('pointermove', { clientX: 900, clientY: 400 });
  ok(parseFloat(m.host.style.left) === l0 && parseFloat(m.host.style.top) === t0,
     'lostpointercapture ends the window drag: later pointermove does not move the window');
}

// ── DOM · user-resizable floating window: visible handle + pointer/keyboard + cancellation ──
{
  const m = mountFor(rasterDto(), { v: false }, []);
  m.ctrl.open();
  const handle = findAll(m.host, function (e) { return hasClass(e, 'stdnd-map-resize'); })[0];
  const mapStyle = m.doc.getElementById('stdnd-map-style');
  ok(handle && handle.getAttribute('aria-label') === '调整地图窗口大小'
     && mapStyle.textContent.includes('cursor:nwse-resize'),
     'map exposes a visible, labelled bottom-right resize handle');
  handle.dispatch('pointerdown', { clientX: 1070, clientY: 552, pointerId: 9 });
  handle.dispatch('pointermove', { clientX: 1170, clientY: 632, pointerId: 9 });
  ok(parseFloat(m.host.style.left) === 210 && parseFloat(m.host.style.top) === 48
     && parseFloat(m.host.style.width) === 960 && parseFloat(m.host.style.height) === 584,
     'dragging the handle grows the window and keeps its top-left anchor');
  handle.dispatch('pointerup', { pointerId: 9 });
  handle.dispatch('pointermove', { clientX: 900, clientY: 400, pointerId: 9 });
  ok(parseFloat(m.host.style.width) === 960 && parseFloat(m.host.style.height) === 584,
     'pointerup ends resize (no ghost resizing)');
  handle.dispatch('pointerdown', { clientX: 1170, clientY: 632, pointerId: 10 });
  handle.dispatch('pointermove', { clientX: -9999, clientY: -9999, pointerId: 10 });
  ok(parseFloat(m.host.style.width) === 280 && parseFloat(m.host.style.height) === 240,
     'handle drag cannot shrink below the usability floor');
  handle.dispatch('lostpointercapture', { pointerId: 10 });
  handle.dispatch('pointermove', { clientX: 9999, clientY: 9999, pointerId: 10 });
  ok(parseFloat(m.host.style.width) === 280 && parseFloat(m.host.style.height) === 240,
     'lostpointercapture ends resize (no runaway window)');
  handle.dispatch('keydown', { key: 'ArrowRight', shiftKey: false });
  handle.dispatch('keydown', { key: 'ArrowDown', shiftKey: true });
  ok(parseFloat(m.host.style.width) === 312 && parseFloat(m.host.style.height) === 304,
     'resize handle supports keyboard sizing (arrows, Shift for larger step)');
}

// ── DOM · P1-1: background <image> href is bridge-origin locked ──
{
  const m = mountFor(rasterDto(), { v: false }, []);
  const img = m.layer(2).children[0];
  ok(img && img.getAttribute('href') === BASE + ASSET,
     'rendered background href re-based onto the bridge origin (not ST-relative)');
  const evil = rasterDto(); evil.background.url = 'http://evil.example/x.png';
  m.ctrl.update(evil);
  ok(m.layer(2).children.length === 0, 'external background URL → no <image> element at all');
  m.ctrl.update(rasterDto());
  ok(m.layer(2).children.length === 1, 'legit asset URL restores the background image');
}

// ── DOM · P1-3: viewBox + node placement follow the intrinsic aspect ──
{
  const m = mountFor(rasterDto(), { v: false }, []);
  const vb = m.svg.getAttribute('viewBox').split(' ').map(Number);
  ok(near(vb[0], 0) && near(vb[1], 0) && near(vb[2], 1) && near(vb[3], 2 / 3, 1e-6),
     '1800×1200 raster viewBox is 1 × 2/3 (landscape canvas, not square)');
  const img = m.layer(2).children[0];
  ok(near(parseFloat(img.getAttribute('width')), 1) && near(parseFloat(img.getAttribute('height')), 2 / 3, 1e-6),
     'background image box matches the world (intrinsic ratio; no stretch)');
  const n1 = nodeGroupByLabel(m, '门口');
  const tr = n1.getAttribute('transform').match(/translate\(([-\d.e]+) ([-\d.e]+)\)/);
  ok(tr && near(parseFloat(tr[1]), 0.5) && near(parseFloat(tr[2]), 1 / 3, 1e-6),
     'node (0.5,0.5) lands at world (0.5, 1/3) on the landscape map');
  const portraitDto = rasterDto();
  portraitDto.background.width_px = 1200; portraitDto.background.height_px = 1800;
  m.ctrl.update(portraitDto);
  const vb2 = m.svg.getAttribute('viewBox').split(' ').map(Number);
  const tr2 = nodeGroupByLabel(m, '门口').getAttribute('transform').match(/translate\(([-\d.e]+) ([-\d.e]+)\)/);
  ok(near(vb2[3], 1.5) && tr2 && near(parseFloat(tr2[2]), 0.75),
     '1200×1800 raster viewBox is 1 × 1.5 and node y scales accordingly (both orientations undistorted)');
}

// ── DOM · P1-4: same-scene refresh keeps DOM identity, viewport, staged card, active drag ──
{
  const m = mountFor(rasterDto(), { v: false }, []);
  const nodesLayer = m.layer(5), tokensLayer = m.layer(6);
  const n1 = nodeGroupByLabel(m, '门口');
  const ada = tokenGroups(m).find(function (g) { return g.children[1].textContent === 'Ki'; });
  const buttons = findAll(m.frame, function (e) { return e.tagName === 'BUTTON'; });
  buttons[0].dispatch('click', {});                               // －
  buttons[2].dispatch('click', {});                               // ＋
  buttons[2].dispatch('click', {});                               // ＋ → zoom 1.25
  const zoomBefore = m.ctrl._state.zoom;
  ok(zoomBefore > 1, 'zoom buttons change the viewport');
  n1.children[1].dispatch('click', {});                           // stage n1
  ok(m.ctrl._state.stage.phase === 'staged' && stagedEl(m).style.display === 'block',
     'node click stages a destination and shows the confirm card');
  ada.children[0].dispatch('pointerdown', { pointerId: 7, clientX: 180, clientY: 360 });
  ok(!!m.ctrl._state.dragging, 'token pointerdown starts a drag');
  const refresh = rasterDto(); refresh.revision = 4;
  m.ctrl.update(refresh);                                         // 3s same-scene poll
  ok(m.layer(5) === nodesLayer && m.layer(6) === tokensLayer
     && nodeGroupByLabel(m, '门口') === n1
     && tokenGroups(m).find(function (g) { return g.children[1].textContent === 'Ki'; }) === ada,
     'same-scene update PRESERVES svg layer/node/token DOM identity (no innerHTML rebuild)');
  ok(m.ctrl._state.zoom === zoomBefore && m.ctrl._state.stage.phase === 'staged'
     && stagedEl(m).style.display === 'block' && !!m.ctrl._state.dragging,
     'same-scene update preserves viewport + staged card + active drag');
  ada.children[0].dispatch('pointercancel', {});
  ok(m.ctrl._state.dragging === null, 'pointercancel clears the drag state');
  ada.children[0].dispatch('pointerdown', { pointerId: 8, clientX: 180, clientY: 360 });
  ada.children[0].dispatch('lostpointercapture', {});
  ok(m.ctrl._state.dragging === null, 'lostpointercapture clears the drag state');
  const other = rasterDto(); other.scene_instance_id = 'scene-000999';
  m.ctrl.update(other);
  ok(m.layer(5) !== nodesLayer && m.ctrl._state.zoom === 1 && m.ctrl._state.stage.phase === 'idle',
     'scene change rebuilds the scaffolding and resets viewport + staged state');
}

// ── DOM · P2-1: interaction gating (controllable required / same node / lock) ──
{
  const confirmed = [];
  const lock = { v: false };
  const m = mountFor(rasterDto(), lock, confirmed);
  const adaDisc = tokenGroups(m).find(function (g) { return g.children[1].textContent === 'Ki'; }).children[0];
  // same-node drop: Ada is on n0 (world 0.2,0.4 → client 180,360 in the 900×600 rect)
  adaDisc.dispatch('pointerdown', { pointerId: 1, clientX: 180, clientY: 360 });
  adaDisc.dispatch('pointerup', { pointerId: 1, clientX: 180, clientY: 360 });
  ok(m.ctrl._state.dragging === null && m.ctrl._state.stage.phase === 'idle' && confirmed.length === 0,
     'drop on the token\'s own node → snap back, nothing staged, zero requests');
  // valid drag to n1 (world 0.5,1/3 → client 450,300), then confirm
  adaDisc.dispatch('pointerdown', { pointerId: 2, clientX: 180, clientY: 360 });
  adaDisc.dispatch('pointerup', { pointerId: 2, clientX: 450, clientY: 300 });
  ok(m.ctrl._state.stage.phase === 'staged' && m.ctrl._state.stage.target.view_id === 'n1',
     'drag onto another authored node stages it');
  stagedEl(m).children[1].dispatch('click', {});                  // 确认走位
  ok(confirmed.length === 1 && confirmed[0].destination.node_id === 'b'
     && !('intent' in confirmed[0]) && !('path' in confirmed[0]),
     'confirm sends exactly one strict destination payload');
  m.ctrl.settle();
  // movement locked → no drag, no staging, no confirmable card
  lock.v = true;
  adaDisc.dispatch('pointerdown', { pointerId: 3, clientX: 180, clientY: 360 });
  ok(m.ctrl._state.dragging === null, 'movement lock: token not draggable');
  nodeGroupByLabel(m, '内室').children[1].dispatch('click', {});
  ok(m.ctrl._state.stage.phase === 'idle' && stagedEl(m).style.display === 'none',
     'movement lock: node click stages nothing');
  lock.v = false;
  nodeGroupByLabel(m, '内室').children[1].dispatch('click', {});
  ok(m.ctrl._state.stage.phase === 'staged', 'unlock restores staging');
  lock.v = true;
  m.ctrl.update(rasterDto());                                     // poll arrives while locked
  ok(m.ctrl._state.stage.phase === 'idle' && stagedEl(m).style.display === 'none' && confirmed.length === 1,
     'lock engaging cancels an already-staged card (no confirmable action shown)');
}
{
  // no controllable token → nodes are not operable at all
  const noCtrlDto = rasterDto();
  noCtrlDto.tokens.forEach(function (t) { t.controllable = false; });
  const confirmed = [];
  const m = mountFor(noCtrlDto, { v: false }, confirmed);
  const n1 = nodeGroupByLabel(m, '门口');
  ok(n1.children[1].getAttribute('tabindex') === null, 'no controllable token: nodes lose tabindex (not keyboard-operable)');
  n1.children[1].dispatch('click', {});
  n1.children[1].dispatch('keydown', { key: 'Enter' });
  ok(m.ctrl._state.stage.phase === 'idle' && confirmed.length === 0,
     'no controllable token: click/keyboard stage nothing, zero requests');
}
{
  // unavailable DTO → everything drains
  const m = mountFor(rasterDto(), { v: false }, []);
  m.ctrl.update({ ok: true, view_schema: 1, available: false, reason: 'lane' });
  ok(findAll(m.layer(5), function (e) { return hasClass(e, 'stdnd-map-nodegroup'); }).length === 0
     && findAll(m.layer(6), function (e) { return hasClass(e, 'stdnd-map-tokengroup'); }).length === 0,
     'unavailable update empties node/token layers');
}

console.log(`\n[map_ui_test] ${pass} passed, ${fail} failed`);
process.exit(fail ? 1 : 0);
