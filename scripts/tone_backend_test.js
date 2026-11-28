// scripts/tone_backend_test.js — st-api tone hydration/quiet 隔离单测（全 stub，不消耗模型 API）。
// 从 active st_ext/st-dnd/index.js 抽真 helper：解析、幂等、90s 有界等待、abort/unsafe latch、异步 emitter 竞态。
const fs = require('fs');
const path = require('path');
const vm = require('vm');

const idx = path.join(__dirname, '..', 'st_ext', 'st-dnd', 'index.js');
const src = fs.readFileSync(idx, 'utf8');
const sm = /\/\/ TONE_BACKEND_SETTING_HELPERS_START[\s\S]*?\/\/ TONE_BACKEND_SETTING_HELPERS_END/.exec(src);
const m = /\/\/ TONE_BACKEND_HELPERS_START[\s\S]*?\/\/ TONE_BACKEND_HELPERS_END/.exec(src);
const em = /\/\/ TONE_EVENT_HELPERS_START[\s\S]*?\/\/ TONE_EVENT_HELPERS_END/.exec(src);
if (!sm || !m || !em) {
  console.log('  ✗ COULD NOT EXTRACT tone backend helpers (index.js markers changed?)');
  process.exit(2);
}

let toneQuietDepth = 0;
let toneQuietUnsafeCount = 0;
let toneQuietUnsafeWarned = false;
function getCtx() { return null; }
let infoCalls = 0;
const T = { info() { infoCalls++; } };
eval(m[0] + '\n;globalThis.__stdndToneTest = { parseToneJson, hydrateToneEntry, hydrateToneEntries, runToneQuietPrompt, toneNormalGenerationAllowed };');
const toneApi = globalThis.__stdndToneTest;
delete globalThis.__stdndToneTest;

let pass = 0, fail = 0;
function ok(c, msg) { if (c) pass++; else { fail++; console.log('  ✗ FAIL:', msg); } }

(async () => {
  // 1) success：真调用 options 形 + tone 落回原对象 + draw 原样保留。
  let calls = 0, gotOpts = null;
  const draw1 = { cards: [{ cn: '钥匙' }], astro: '火' };
  const e1 = { tone_backend: 'st-api', tone_prompt: 'PROMPT-1', draw: draw1 };
  const ctx1 = { generateQuietPrompt: async (opts) => {
    calls++; gotOpts = opts;
    return '{"主调":"稳住","副调":"利落","这一刀":"切入后抽身"}';
  } };
  await toneApi.hydrateToneEntries([e1], ctx1, () => {});
  ok(calls === 1 && e1.tone && e1.tone['主调'] === '稳住', `success：调用一次并填 tone (${calls} ${JSON.stringify(e1.tone)})`);
  ok(e1.draw === draw1, 'success：draw 对象原样保留');
  ok(gotOpts && gotOpts.quietPrompt === 'PROMPT-1' && gotOpts.quietToLoud === false
     && gotOpts.skipWIAN === true && gotOpts.removeReasoning === true && gotOpts.trimToSentence === false,
     `generateQuietPrompt options 契约 (${JSON.stringify(gotOpts)})`);
  ok(toneQuietDepth === 0, `success 后 quiet depth 归零 (${toneQuietDepth})`);

  // fenced JSON：容错剥 fence，只采三白名单键，额外字段不进 tone。
  const fenced = toneApi.parseToneJson('```json\n{"主调":"A","副调":"B","这一刀":"C","secret":"NO"}\n```');
  ok(fenced['主调'] === 'A' && fenced['这一刀'] === 'C' && !('secret' in fenced), `fenced JSON + 白名单 (${JSON.stringify(fenced)})`);
  const firstObj = toneApi.parseToneJson('前言 {"主调":"第一","副调":"括号 } 在串里"} 后言 {"主调":"第二"}');
  ok(firstObj['主调'] === '第一' && firstObj['副调'] === '括号 } 在串里', `多对象只抓第一个完整 object (${JSON.stringify(firstObj)})`);

  // 2) bad JSON：不抛到动作流；保 draw；记 tone_error；单 warning。
  const draw2 = { cards: [{ cn: '山' }], astro: '土' };
  const e2 = { tone_backend: 'st-api', tone_prompt: 'PROMPT-BAD', draw: draw2 };
  const warns2 = [];
  let threw2 = false;
  try {
    await toneApi.hydrateToneEntries([e2], { generateQuietPrompt: async () => 'not-json-at-all' }, m => warns2.push(m));
  } catch (_) { threw2 = true; }
  ok(!threw2 && !!e2.tone_error && !e2.tone, `bad JSON：内部吞并写 error (${e2.tone_error})`);
  ok(e2.draw === draw2, 'bad JSON：原始 draw 不丢');
  ok(warns2.length === 1 && /判定已生效不会重掷/.test(warns2[0]), `bad JSON：只 warning 一次 (${warns2})`);

  // 3) reject：同一批两刀都失败也只 toast 一次；结果对象保留、不抛。
  const es3 = [
    { tone_prompt: 'P3-A', draw: { cards: [1] } },
    { tone_prompt: 'P3-B', draw: { cards: [2] } },
  ];
  const warns3 = [];
  let threw3 = false, rejectCalls = 0;
  try {
    await toneApi.hydrateToneEntries(es3, { generateQuietPrompt: async () => { rejectCalls++; throw new Error('API down'); } }, m => warns3.push(m));
  } catch (_) { threw3 = true; }
  ok(!threw3 && es3.every(e => /API down/.test(e.tone_error || '')), `reject：不抛 + 每刀 error (${JSON.stringify(es3)})`);
  ok(rejectCalls === 2 && warns3.length === 1, `reject：串行尝试两刀、单 toast (${rejectCalls}/${warns3.length})`);
  ok(toneQuietDepth === 0, `reject 后 quiet depth 归零 (${toneQuietDepth})`);

  // 无 generateQuietPrompt：能力缺失也只降 tone_error，不炸已经完成的判定。
  const eNoApi = { tone_prompt: 'NO-API', draw: { cards: ['keep'] } };
  const warnsNoApi = [];
  await toneApi.hydrateToneEntries([eNoApi], {}, m => warnsNoApi.push(m));
  ok(/generateQuietPrompt/.test(eNoApi.tone_error || '') && eNoApi.draw.cards[0] === 'keep',
     `无 generateQuietPrompt：error + draw 留存 (${eNoApi.tone_error})`);
  ok(warnsNoApi.length === 1, `无 generateQuietPrompt：单 toast (${warnsNoApi.length})`);

  // empty / 合法 JSON 但缺三字段：同批均 fail，单 toast。
  let emptyIx = 0;
  const eEmpty = { tone_prompt: 'EMPTY', draw: { id: 1 } };
  const eMissing = { tone_prompt: 'MISSING', draw: { id: 2 } };
  const warnsEmpty = [];
  await toneApi.hydrateToneEntries([eEmpty, eMissing], {
    generateQuietPrompt: async () => (++emptyIx === 1 ? '' : '{"other":"x"}'),
  }, m => warnsEmpty.push(m));
  ok(!!eEmpty.tone_error && !!eMissing.tone_error && !eEmpty.tone && !eMissing.tone,
     `empty/缺字段：都降 error (${eEmpty.tone_error} / ${eMissing.tone_error})`);
  ok(warnsEmpty.length === 1, `empty/缺字段同批单 toast (${warnsEmpty.length})`);

  // 两刀一成一败：严格串行、原数组/对象顺序不换、成功调与失败 draw 各自留在原位，单 toast。
  const mixA = { tone_prompt: 'MIX-A', draw: { id: 'A' } };
  const mixB = { tone_prompt: 'MIX-B', draw: { id: 'B' } };
  const mixed = [mixA, mixB], mixOrder = [], warnsMix = [];
  await toneApi.hydrateToneEntries(mixed, { generateQuietPrompt: async (opts) => {
    mixOrder.push(opts.quietPrompt);
    if (opts.quietPrompt === 'MIX-A') return '{"主调":"先成","副调":"A"}';
    throw new Error('second failed');
  } }, m => warnsMix.push(m));
  ok(mixed[0] === mixA && mixed[1] === mixB && mixOrder.join(',') === 'MIX-A,MIX-B',
     `一成一败：原序串行保留 (${mixOrder})`);
  ok(mixA.tone && mixA.tone['主调'] === '先成' && /second failed/.test(mixB.tone_error || '') && mixB.draw.id === 'B',
     `一成一败：成功/失败各归原位 (${JSON.stringify(mixed)})`);
  ok(warnsMix.length === 1, `一成一败：单 toast (${warnsMix.length})`);

  // 4) idempotence：同一个 response object 再 hydrate 不会再调 ST（成功/失败都由 WeakSet 封住）。
  let idemCalls = 0;
  const e4 = { tone_prompt: 'P4', draw: { cards: [] } };
  const ctx4 = { generateQuietPrompt: async () => { idemCalls++; return '{"主调":"一次","副调":"够了","这一刀":"不重来"}'; } };
  await toneApi.hydrateToneEntries([e4], ctx4, () => {});
  await toneApi.hydrateToneEntries([e4], ctx4, () => {});
  ok(idemCalls === 1 && e4.tone['这一刀'] === '不重来', `幂等：同对象只调用一次 (${idemCalls})`);

  // 5) existing tone bypass：私用 bridge-harness 回包绝不碰 ST API；若同时有 tone_error 仍须单次提示。
  let bypassCalls = 0;
  const e5 = { tone: { '主调': '桥已填' }, tone_prompt: 'SHOULD-NOT-RUN', draw: { cards: [] } };
  const warns5 = [];
  await toneApi.hydrateToneEntries([e5], { generateQuietPrompt: async () => { bypassCalls++; return '{}'; } }, m => warns5.push(m));
  ok(bypassCalls === 0 && e5.tone['主调'] === '桥已填', `已有 tone bypass (${bypassCalls})`);
  ok(warns5.length === 0, `已有健康 tone 不误报 (${warns5.length})`);

  const e5err = { tone: { _claude_err: 'harness down' }, tone_error: 'harness down', draw: { cards: ['still-here'] } };
  const warns5err = [];
  await toneApi.hydrateToneEntries([e5err], { generateQuietPrompt: async () => { bypassCalls++; return '{}'; } }, m => warns5err.push(m));
  ok(bypassCalls === 0 && warns5err.length === 1 && /判定已生效不会重掷/.test(warns5err[0]),
     `已有 tone+tone_error：不碰 API 且单提示 (${bypassCalls}/${warns5err})`);

  // 6) timeout + stop：上层及时返回、只请求一次；stop 让底层 settle 时不挂 unsafe latch。
  let stopCalls = 0, timeoutCalls = 0, rejectStopped;
  const eTimeoutStopped = { tone_prompt: 'TIMEOUT-STOP', draw: { id: 'mechanic-kept' } };
  const warnsTimeoutStopped = [];
  const startStopped = Date.now();
  await toneApi.hydrateToneEntries([eTimeoutStopped], {
    generateQuietPrompt: () => {
      timeoutCalls++;
      return new Promise((resolve, reject) => { rejectStopped = reject; });
    },
    stopGeneration: () => {
      stopCalls++;
      rejectStopped(new Error('aborted by ST'));
      return true;
    },
  }, m => warnsTimeoutStopped.push(m), 15);
  ok(timeoutCalls === 1 && stopCalls === 1 && Date.now() - startStopped < 400,
     `timeout+stop：一次请求/一次中止/及时返回 (${timeoutCalls}/${stopCalls}/${Date.now() - startStopped}ms)`);
  ok(/超时/.test(eTimeoutStopped.tone_error || '') && eTimeoutStopped.draw.id === 'mechanic-kept'
     && warnsTimeoutStopped.length === 1 && toneQuietDepth === 0 && toneQuietUnsafeCount === 0,
     `timeout+stop：机械保留、单提示、无 unsafe (${eTimeoutStopped.tone_error}; ${warnsTimeoutStopped.length}; depth=${toneQuietDepth}; unsafe=${toneQuietUnsafeCount})`);

  // 7) timeout + stop 不可用：动作锁仍释放，但 orphan quiet settle 前 normal GM 被单次告警闩住。
  let lateResolve, lateCalls = 0;
  const eTimeoutOrphan = { tone_prompt: 'TIMEOUT-ORPHAN', draw: { id: 'orphan-mechanic-kept' } };
  const warnsTimeoutOrphan = [];
  await toneApi.hydrateToneEntries([eTimeoutOrphan], {
    generateQuietPrompt: () => {
      lateCalls++;
      return new Promise(resolve => { lateResolve = resolve; });
    },
  }, m => warnsTimeoutOrphan.push(m), 15);
  ok(lateCalls === 1 && /超时/.test(eTimeoutOrphan.tone_error || '') && eTimeoutOrphan.draw.id === 'orphan-mechanic-kept'
     && warnsTimeoutOrphan.length === 1 && toneQuietDepth === 0 && toneQuietUnsafeCount === 1,
     `orphan timeout：不重试、机械保留、动作层返回并挂闩 (${lateCalls}/${warnsTimeoutOrphan.length}/depth=${toneQuietDepth}/unsafe=${toneQuietUnsafeCount})`);
  infoCalls = 0;
  ok(toneApi.toneNormalGenerationAllowed() === false && toneApi.toneNormalGenerationAllowed() === false && infoCalls === 1,
     `unsafe latch：normal GM 禁止且只告警一次 (${infoCalls})`);
  lateResolve('{"主调":"迟到，但不再使用"}');
  await new Promise(resolve => setTimeout(resolve, 600)); // production 给 terminal emit/microtask 500ms grace 后才解闩
  ok(toneQuietUnsafeCount === 0 && toneApi.toneNormalGenerationAllowed() === true,
     `orphan 真 settle + grace 后解闩 (${toneQuietUnsafeCount})`);

  // 8) ST 1.18 异步 emitter 回归：makeFirst 必须让 terminal handler 在前置慢 listener 前同步读到 quiet latch。
  let clearCalls = 0;
  const emitterWarnings = [];
  const eventContext = {
    console: { warn: m => emitterWarnings.push(String(m)) },
    MODULE: 'stdnd-test',
    lastGenerationStartedType: '',
    generating: false,
    blockArmed: false,
    beatStateText: null,
    STATE_KEY: 'state', BLOCK_KEY: 'block', STATE_DEPTH: 1, BLOCK_DEPTH: 0, MD_KEY: 'mirror',
    isDndChat: () => true,
    setInj: () => {},
    getCtx: () => ({ chatMetadata: {} }),
    getLastBeat: () => null,
    clearLastBeat: () => {},
    clearBlock: () => { clearCalls++; },
    stateInjectionText: () => 'state',
  };
  vm.createContext(eventContext);
  vm.runInContext(em[0] + '\n;globalThis.__stdndEvents = { registerGenerationTerminal, onGenerationStarted, onGenerationDone };', eventContext);
  const eventApi = eventContext.__stdndEvents;
  class AsyncEmitter {
    constructor() { this.events = Object.create(null); }
    on(name, fn) { (this.events[name] ||= []).push(fn); }
    makeFirst(name, fn) { (this.events[name] ||= []).unshift(fn); }
    async emit(name, ...args) {
      for (const fn of [...(this.events[name] || [])]) await fn(...args);
    }
  }
  const emitter = new AsyncEmitter();
  emitter.on('ended', async () => { await new Promise(resolve => setTimeout(resolve, 20)); });
  const firstEnd = eventApi.registerGenerationTerminal(emitter, 'ended', eventApi.onGenerationDone);
  const firstStop = eventApi.registerGenerationTerminal(emitter, 'stopped', eventApi.onGenerationDone);
  ok(firstEnd === true && firstStop === true && emitter.events.ended[0] === eventApi.onGenerationDone,
     'terminal handler 通过 makeFirst 注册为第一 listener');

  // ST dryRun 只有 STARTED、没有 terminal：它不能覆盖正在等待 terminal 的真实生成 latch。
  eventApi.onGenerationStarted('normal', {}, false);
  eventApi.onGenerationStarted('quiet', {}, true);        // real normal → dry quiet：仍应由 normal END 收口
  await emitter.emit('ended');
  ok(clearCalls === 1 && eventContext.generating === false && eventContext.lastGenerationStartedType === 'normal',
     `real normal → dry quiet → normal END：dryRun 不污染，正常清理 (${clearCalls}/${eventContext.lastGenerationStartedType})`);

  clearCalls = 0;
  eventApi.onGenerationStarted('quiet', {}, false);
  eventApi.onGenerationStarted('normal', {}, true);       // real quiet → dry normal：仍应隔离 quiet END
  await emitter.emit('ended');
  ok(clearCalls === 0 && eventContext.lastGenerationStartedType === 'quiet',
     `real quiet → dry normal → quiet END：dryRun 不覆盖，仍隔离 (${clearCalls}/${eventContext.lastGenerationStartedType})`);

  eventApi.onGenerationStarted('quiet', {}, false);       // 外部 quiet：不依赖 toneQuietDepth
  const endPending = emitter.emit('ended');               // 模拟 hideStopButton：调用 emit 但不 await
  await Promise.resolve();
  ok(clearCalls === 0 && eventContext.generating === false && eventContext.lastGenerationStartedType === 'quiet',
     `未 await END + 慢 listener：quiet 不误清 normal 状态 (${clearCalls}/${eventContext.lastGenerationStartedType})`);
  await endPending;
  await emitter.emit('stopped');                          // stopGeneration 的 END + STOPPED 双 terminal 都不得误清
  ok(clearCalls === 0, `quiet END+STOPPED 均隔离 (${clearCalls})`);

  eventApi.onGenerationStarted('normal', {}, false);      // 下一次 non-quiet START 覆盖 latch
  await emitter.emit('ended');
  ok(clearCalls === 1 && eventContext.generating === false && eventContext.lastGenerationStartedType === 'normal',
     `non-quiet START 覆盖 latch，正常 END 清一次 (${clearCalls}/${eventContext.lastGenerationStartedType})`);

  const fallback = { handlers: [], on(name, fn) { this.handlers.push([name, fn]); } };
  const fallbackOk = eventApi.registerGenerationTerminal(fallback, 'ended', eventApi.onGenerationDone);
  ok(fallbackOk === false && fallback.handlers.length === 1 && emitterWarnings.some(m => /best-effort/.test(m)),
     `无 makeFirst 明示 best-effort fallback (${fallbackOk}/${fallback.handlers.length}/${emitterWarnings})`);

  // 9) action wiring：request 显式传播 backend；机械镜像/log render 必须早于最长 90s hydration。
  ok(/\/dnd\/combat\/advance',[\s\S]{0,100}tone_backend: toneBackendSetting\(\)/.test(src)
     && /\/dnd\/combat\/begin',[\s\S]{0,160}tone_backend: toneBackendSetting\(\)/.test(src),
     'begin/advance request 显式传播 tone_backend');
  const advanceBody = /async function actAdvance\(\)[\s\S]*?\n}/.exec(src)?.[0] || '';
  const beginBody = /async function actBegin\([^)]*\)[\s\S]*?\n}/.exec(src)?.[0] || '';
  ok(advanceBody.indexOf('render();') >= 0 && advanceBody.indexOf('render();') < advanceBody.indexOf('await hydrateToneEntries'),
     'advance：机械镜像/log 先 render，再 await hydration');
  ok(beginBody.indexOf('render();') >= 0 && beginBody.indexOf('render();') < beginBody.indexOf('await hydrateToneEntries'),
     'begin：机械镜像/log 先 render，再 await hydration');

  // 10) setting helpers 抽真执行：private 可选；public 无论旧持久值/UI 输入都硬锁 st-api。
  function settingHarness(flavor, persisted) {
    let saved = 0;
    const option = { disabled: false };
    const select = {
      value: '', title: '',
      querySelector: selector => selector.includes('bridge-harness') ? option : null,
    };
    const settings = { stdnd: {} };
    if (persisted !== undefined) settings.stdnd.tone_backend = persisted;
    const context = {
      BUILD_FLAVOR: flavor,
      TONE_BACKEND_ST_API: 'st-api',
      TONE_BACKEND_HARNESS: 'bridge-harness',
      getCtx: () => ({
        extensionSettings: settings,
        saveSettingsDebounced: () => { saved++; },
      }),
      document: { getElementById: id => id === 'stdnd-tone-backend' ? select : null },
    };
    vm.createContext(context);
    vm.runInContext(sm[0] + '\n;globalThis.__stdndSettings = { toneBackendSetting, saveToneBackendSetting, syncToneBackendControl };', context);
    return { api: context.__stdndSettings, settings, select, option, saved: () => saved };
  }

  const privateDefault = settingHarness('private');
  ok(privateDefault.api.toneBackendSetting() === 'bridge-harness',
     `private：无持久值默认 harness (${privateDefault.api.toneBackendSetting()})`);
  privateDefault.api.saveToneBackendSetting('st-api');
  ok(privateDefault.settings.stdnd.tone_backend === 'st-api' && privateDefault.saved() === 1
     && privateDefault.select.value === 'st-api' && privateDefault.option.disabled === false,
     `private：可保存/选择 st-api (${JSON.stringify(privateDefault.settings)}/${privateDefault.saved()})`);

  const publicLocked = settingHarness('public', 'bridge-harness');
  ok(publicLocked.api.toneBackendSetting() === 'st-api',
     `public：旧 persisted harness 仍强制 st-api (${publicLocked.api.toneBackendSetting()})`);
  publicLocked.api.saveToneBackendSetting('bridge-harness');
  ok(publicLocked.settings.stdnd.tone_backend === 'st-api' && publicLocked.saved() === 1
     && publicLocked.select.value === 'st-api' && publicLocked.option.disabled === true,
     `public：保存 harness 输入也锁 st-api + 禁 option (${JSON.stringify(publicLocked.settings)}/${publicLocked.option.disabled})`);

  console.log(`[tone_backend_test] ${pass} passed, ${fail} failed`);
  process.exit(fail ? 1 : 0);
})().catch(err => {
  console.error(err);
  process.exit(2);
});
