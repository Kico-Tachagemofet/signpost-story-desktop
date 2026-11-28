// T-054C region UI: canonical list, auto read-only, manual stable-ID correction.
const fs = require('fs');
const path = require('path');
const vm = require('vm');

const src = fs.readFileSync(path.join(__dirname, '..', 'st_ext', 'st-dnd', 'index.js'), 'utf8');
const match = /\/\/ REGION_UI_HELPERS_START[\s\S]*?\/\/ REGION_UI_HELPERS_END/.exec(src);
if (!match) throw new Error('missing REGION_UI_HELPERS markers');
let pass = 0, fail = 0;
function ok(c, msg) { if (c) pass++; else { fail++; console.log('  ✗ FAIL:', msg); } }

(async () => {
  const snap = {
    主角小队: {成员: {
      Ada: {_entity_id: 'entity-000001', 战斗属性: {当前生命值: 24, _区域列表: [
        {区域ID: 'region-000001', 法术: '匕首之云', 位置: '门口', 判定模式: '自动',
         模式: 'auto', 占位者列表: ['木桩A'], 占位者ID列表: ['entity-000003'], 精度: 'coarse', 尺度尺: 10},
        {区域ID: 'region-000002', 法术: '匕首之云', 位置: '船舱', 判定模式: '手动',
         模式: 'manual', 占位者列表: ['木桩A'], 占位者ID列表: ['entity-000003']},
      ]}},
      Leon: {_entity_id: 'entity-000002', 战斗属性: {当前生命值: 18}},
    }},
    战斗场景: {敌方: {
      木桩A: {_entity_id: 'entity-000003', 战斗属性: {当前生命值: 99}},
      木桩B: {_entity_id: 'entity-000004', 战斗属性: {当前生命值: 99}},
      倒下者: {_entity_id: 'entity-000005', 战斗属性: {当前生命值: 0}},
    }},
  };
  const ctx = {
    console, Set, Array, Number, actionBusy: false, snap, posts: [], mirrors: [], toasts: [], lastRun: null,
    currentSnap: () => ctx.snap,
    esc: value => String(value == null ? '' : value),
    bridgePost: async (url, body) => {
      ctx.posts.push({url, body: JSON.parse(JSON.stringify(body))});
      return {ok: true, spell: '匕首之云', occupants: ['木桩A', '木桩B'], snapshot: {fresh: true}};
    },
    storeMirror: value => ctx.mirrors.push(value), renderControls() {},
    T: {ok: value => ctx.toasts.push(value)},
    runAction: (_label, fn) => { ctx.lastRun = fn(); return ctx.lastRun; },
  };
  vm.createContext(ctx);
  vm.runInContext(match[0] + '\nthis.api={activeZones,zoneCandidateEntities,zoneOccupantHtml,actZoneOccupants,onZoneOccupantClick};', ctx);

  const zones = ctx.api.activeZones();
  ok(zones.length === 2 && zones[0].regionId === 'region-000001' && zones[1].regionId === 'region-000002',
     'reads every canonical _区域列表 item instead of only legacy singular mirror');
  ok(zones[0].mode === 'auto' && zones[1].mode === 'manual'
     && zones[1].occupantIds[0] === 'entity-000003', 'preserves geometry mode and stable occupant IDs');
  const candidates = ctx.api.zoneCandidateEntities();
  ok(candidates.some(x => x.id === 'entity-000002' && x.side === 'party')
     && candidates.some(x => x.id === 'entity-000004' && x.side === 'foes')
     && !candidates.some(x => x.id === 'entity-000005'), 'manual candidates include living units on both sides only');

  const autoHtml = ctx.api.zoneOccupantHtml(zones[0]);
  ok(/位置自动判定/.test(autoHtml) && !/data-zoneeid/.test(autoHtml),
     'automatic region is read-only and explains engine-derived occupancy');
  const manualHtml = ctx.api.zoneOccupantHtml(zones[1]);
  ok(/data-zoneregion="region-000002"/.test(manualHtml)
     && /data-zoneeid="entity-000004"/.test(manualHtml) && /手动区域/.test(manualHtml),
     'manual region renders stable-ID correction controls');

  await ctx.api.actZoneOccupants('region-000002', ['entity-000003', 'entity-000003']);
  ok(ctx.posts[0].url === '/dnd/zone/occupant'
     && JSON.stringify(ctx.posts[0].body) === JSON.stringify({region_id: 'region-000002', entity_ids: ['entity-000003']}),
     'manual request sends canonical region_id + deduplicated entity_ids only');
  ok(ctx.mirrors.length === 1 && ctx.toasts.length === 1, 'successful correction refreshes mirror and confirmation');

  ctx.posts = [];
  ctx.api.onZoneOccupantClick('region-000002', 'entity-000004');
  await ctx.lastRun;
  ok(JSON.stringify(ctx.posts[0].body.entity_ids) === JSON.stringify(['entity-000003', 'entity-000004']),
     'click toggles membership by stable ID');
  ctx.posts = [];
  ctx.api.onZoneOccupantClick('region-000001', 'entity-000004');
  ok(ctx.posts.length === 0, 'automatic region ignores correction clicks defensively');

  console.log(`\n[region_ui_test] ${pass} passed, ${fail} failed`);
  process.exit(fail ? 1 : 0);
})().catch(error => { console.error(error); process.exit(2); });
