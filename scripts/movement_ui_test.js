// T-054B client movement envelope/retry/reconcile tests (active index.js helpers, all network stubbed).
const fs = require('fs');
const path = require('path');
const vm = require('vm');

const src = fs.readFileSync(path.join(__dirname, '..', 'st_ext', 'st-dnd', 'index.js'), 'utf8');
function extract(start, end) {
  const re = new RegExp('// ' + start + '[\\s\\S]*?// ' + end);
  const m = re.exec(src);
  if (!m) throw new Error('missing markers: ' + start);
  return m[0];
}
let pass = 0, fail = 0;
function ok(c, msg) { if (c) pass++; else { fail++; console.log('  ✗ FAIL:', msg); } }

(async () => {
  const helperCtx = {
    console, JSON, Math, Date, SyntaxError, AbortController, setTimeout, clearTimeout,
    BRIDGE: 'http://bridge', snap: null, fetch: null,
  };
  helperCtx.currentSnap = () => helperCtx.snap;
  vm.createContext(helperCtx);
  vm.runInContext(extract('MOVEMENT_UI_HELPERS_START', 'MOVEMENT_UI_HELPERS_END')
    + '\nthis.api={newMoveRequestId,moveEnvelope,moveBridgePost};', helperCtx);

  helperCtx.snap = {_空间: {active: true, scene_instance_id: 'scene-000001', revision: 7,
                            movement: {turn_token: 'scene-000001:turn-2:entity-000001'}}};
  const env = helperCtx.api.moveEnvelope('Ada');
  ok(env && env.name === 'Ada' && env.expected_revision === 7 && env.request_id.length >= 16,
     'strict envelope freezes actor/scene/turn/revision + safe ID');
  helperCtx.snap = {战斗场景: {是否在战斗中: '是'}, _空间: {active: true, revision: 1}};
  ok(helperCtx.api.moveEnvelope('Ada') === null, 'old snapshot falls back to legacy request');

  let attempts = [], n = 0;
  helperCtx.fetch = async (_url, init) => {
    attempts.push(init.body); n++;
    if (n === 1) throw new TypeError('Failed to fetch');
    return {ok: true, json: async () => ({ok: true, request_id: 'same'})};
  };
  const body = {request_id: 'move-same-request-001', expected_revision: 7};
  const retried = await helperCtx.api.moveBridgePost(body);
  ok(retried.ok && attempts.length === 2 && attempts[0] === attempts[1],
     'network failure retries once with byte-identical body/request ID');

  n = 0; helperCtx.fetch = async () => ({ok: true, json: async () => {
    n++; if (n === 1) throw new SyntaxError('truncated json'); return {ok: true};
  }});
  ok((await helperCtx.api.moveBridgePost(body)).ok && n === 2,
     'truncated success response retries safely with the same strict receipt ID');

  n = 0; helperCtx.fetch = async () => { n++; return {ok: true, json: async () => ({ok: false, code: 'STALE_REVISION'})}; };
  const business = await helperCtx.api.moveBridgePost(body);
  ok(!business.ok && n === 1, 'business error is not retried');
  n = 0; helperCtx.fetch = async () => { n++; return {ok: false, status: 503}; };
  let httpFailed = false;
  try { await helperCtx.api.moveBridgePost(body); } catch (_) { httpFailed = true; }
  ok(httpFailed && n === 1, 'HTTP error is not retried');
  n = 0; helperCtx.fetch = async () => { n++; throw new TypeError('NetworkError'); };
  let uncertain = '';
  try { await helperCtx.api.moveBridgePost(body); } catch (e) { uncertain = e.message; }
  ok(n === 2 && /可能已落账/.test(uncertain), 'two network failures report uncertain commit and stop');
  n = 0; helperCtx.fetch = async () => { n++; throw new TypeError('NetworkError'); };
  let legacyUncertain = '';
  try { await helperCtx.api.moveBridgePost({name: 'Ada', intent: 'pull'}); } catch (e) { legacyUncertain = e.message; }
  ok(n === 1 && /可能已落账/.test(legacyUncertain) && !/旧桥/.test(legacyUncertain),
     'legacy request is never auto-replayed and preserves uncertain-commit wording');

  const actionCtx = {
    console, movedThisTurn: false, actionBusy: false, deferredPollSnapshot: null,
    posted: [], mirrors: [], logs: [], beats: [], toast: [],
    currentActor: () => 'Ada',
    moveBridgePost: async body => { actionCtx.posted.push(JSON.parse(JSON.stringify(body))); return actionCtx.reply; },
    storeMirror: s => actionCtx.mirrors.push(s),
    currentSnap: () => ({_空间: {scene_instance_id: 'old', movement: {turn_token: 'old'}}}),
    spatialIdentity: s => ({scene: s && s._空间 && s._空间.scene_instance_id,
                            turn: s && s._空间 && s._空间.movement && s._空间.movement.turn_token}),
    reconcilePollSnapshot() {},
    pushLog: b => actionCtx.logs.push(b), stashBeat: b => actionCtx.beats.push(b),
    T: {ok: m => actionCtx.toast.push(m), info() {}},
    moveLocked: () => false, movePreview: () => ({summary: '走位', warn: ''}),
    moveEnvelope: () => ({request_id: 'move-frozen-request1', scene_instance_id: 'scene-1',
                         turn_token: 'turn-old', expected_revision: actionCtx.revision, name: 'Ada'}),
    runAction: (_label, fn) => fn(), staged: null,
    stageAction: (_summary, run) => { actionCtx.staged = run; }, revision: 4,
  };
  vm.createContext(actionCtx);
  vm.runInContext(extract('MOVEMENT_ACTION_HELPERS_START', 'MOVEMENT_ACTION_HELPERS_END')
    + '\nthis.api={actMove,onMoveClick};', actionCtx);
  actionCtx.reply = {ok: true, block: 'BLOCK', snapshot: {id: 1}, move: {before: '近', after: '远', oa: []}};
  await actionCtx.api.actMove('pull', {request_id: 'move-success-request', expected_revision: 4});
  ok(actionCtx.movedThisTurn && actionCtx.mirrors.length === 1 && actionCtx.logs.length === 1
     && actionCtx.beats.length === 1, 'success applies mirror/log/beat/moved exactly once');

  actionCtx.movedThisTurn = false; actionCtx.mirrors = []; actionCtx.logs = []; actionCtx.beats = [];
  actionCtx.reply = {ok: false, error: 'stale', snapshot: {id: 2}};
  let rejected = false;
  try { await actionCtx.api.actMove('pull', {request_id: 'move-error-request'}); } catch (_) { rejected = true; }
  ok(rejected && actionCtx.mirrors.length === 1 && actionCtx.logs.length === 0
     && actionCtx.beats.length === 0 && !actionCtx.movedThisTurn,
     'error+snapshot refreshes mirror only');

  actionCtx.reply = {ok: true, block: 'B', snapshot: {}, move: {oa: []}};
  actionCtx.revision = 10; actionCtx.api.onMoveClick('pull'); actionCtx.revision = 11;
  await actionCtx.staged();
  ok(actionCtx.posted.at(-1).expected_revision === 10, 'pending confirm keeps click-time revision (no re-read)');
  actionCtx.moveEnvelope = () => null; actionCtx.api.onMoveClick('pull'); await actionCtx.staged();
  ok(!('request_id' in actionCtx.posted.at(-1)), 'old bridge snapshot sends legacy body');

  const pollCtx = {
    pendingConfirm: {x: 1}, pendingAction: {x: 1}, zoneDraft: ['x'], pendingBeat: {block: 'keep'},
    movedThisTurn: true, actedThisTurn: true, bonusUsedThisTurn: true, paused: 'old',
    deferredPollSnapshot: null, deferredPollSeq: -1, deferredPollBaseIdentity: null, mirror: null,
  };
  pollCtx.setPaused = n => { pollCtx.paused = n; };
  pollCtx.currentSnap = () => pollCtx.mirror;
  pollCtx.storeMirror = s => { pollCtx.mirror = s; };
  vm.createContext(pollCtx);
  vm.runInContext(extract('MOVEMENT_POLL_HELPERS_START', 'MOVEMENT_POLL_HELPERS_END')
    + '\nthis.api={spatialIdentity,reconcilePollIdentity,reconcilePollSnapshot,pollSnapshotChanged,queueDeferredPoll,applyDeferredPoll};', pollCtx);
  const snap = (scene, turn, awaiting, combat=true, revision=0) => ({
    战斗场景: {是否在战斗中: combat ? '是' : '否'},
    _空间: {scene_instance_id: scene, revision, movement: turn ? {turn_token: turn, awaiting_name: awaiting} : null},
  });
  pollCtx.api.reconcilePollSnapshot(snap('s1','t1','Ada'), snap('s1','t2','Ada'));
  ok(!pollCtx.pendingConfirm && !pollCtx.pendingAction && pollCtx.zoneDraft.length === 0
     && !pollCtx.movedThisTurn && pollCtx.pendingBeat === null, 'external turn clears stale controls/latches/beat');
  pollCtx.pendingBeat = {block: 'old'};
  pollCtx.api.reconcilePollSnapshot(snap('s1','t2','Ada'), snap('s2','t3','Ada'));
  ok(pollCtx.pendingBeat === null && pollCtx.paused === 'Ada', 'external scene change clears beat and reconciles awaiting');

  // busy race: a newer poll must win even when an older action response stores after it.
  const oldTurn = snap('s1','t1','Ada',true,4), newTurn = snap('s1','t2','Ada',true,5);
  pollCtx.pendingBeat = {block: 'old-turn'}; pollCtx.mirror = oldTurn;
  pollCtx.api.queueDeferredPoll(oldTurn, newTurn, 10); // poll response arrived first
  pollCtx.mirror = oldTurn;                            // delayed old action response overwrote mirror
  pollCtx.api.applyDeferredPoll();
  ok(pollCtx.mirror === newTurn && pollCtx.pendingBeat === null && pollCtx.paused === 'Ada',
     'busy newer poll reapplies after delayed old action response');

  // Own advance already applied the same new snapshot: deferred reconciliation is a no-op and keeps its legal beat flow.
  pollCtx.pendingBeat = {block: 'own-advance'}; pollCtx.mirror = newTurn;
  pollCtx.api.queueDeferredPoll(oldTurn, newTurn, 11);
  pollCtx.api.applyDeferredPoll();
  ok(pollCtx.mirror === newTurn && pollCtx.pendingBeat && pollCtx.pendingBeat.block === 'own-advance',
     'own advance current identity is not mistaken for an external turn transition');

  // A poll that observed no change since request start cannot roll back a newer caller response.
  pollCtx.pendingBeat = {block: 'new'}; pollCtx.mirror = newTurn;
  ok(!pollCtx.api.queueDeferredPoll(oldTurn, oldTurn, 12) && pollCtx.api.applyDeferredPoll() === 'none'
     && pollCtx.mirror === newTurn, 'unchanged stale poll is not queued over caller response');

  // Opaque turns cannot be ordered: queued t2 must not overwrite a caller that already reached distinct t3.
  const thirdTurn = snap('s1','t3','Ada',true,6);
  pollCtx.mirror = oldTurn;
  pollCtx.api.queueDeferredPoll(oldTurn, newTurn, 13);
  pollCtx.mirror = thirdTurn;
  ok(pollCtx.api.applyDeferredPoll() === 'refresh' && pollCtx.mirror === thirdTurn,
     'deferred t2 never rolls a later distinct caller t3 back');
  ok(/applyDeferredPoll\(\) === 'refresh'\) await fetchState\(\)/.test(src),
     'ambiguous deferred ordering triggers a fresh authoritative fetch');

  ok(/movedThisTurn \|\| serverMoveAccepted\(\)/.test(src), 'button lock includes authoritative accepted_move fallback');
  console.log(`\n[movement_ui_test] ${pass} passed, ${fail} failed`);
  process.exit(fail ? 1 : 0);
})().catch(e => { console.error(e); process.exit(2); });
