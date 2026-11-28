// chargen_ui_test.js — T-052 建卡向导 pure helpers + active integration/static guards（零 DOM/零桥）。
const fs = require('fs');
const path = require('path');

const root = path.resolve(__dirname, '..');
const modulePath = path.join(root, 'st_ext', 'st-dnd', 'chargen.js');
const indexPath = path.join(root, 'st_ext', 'st-dnd', 'index.js');
const exporterPath = path.join(root, 'tools', 'export_public.py');
const source = fs.readFileSync(modulePath, 'utf8');
let pass = 0, fail = 0;
function ok(cond, msg) { if (cond) pass++; else { fail++; console.error('  ✗ FAIL:', msg); } }

(async () => {
  const uri = 'data:text/javascript;base64,' + Buffer.from(source).toString('base64');
  const M = await import(uri);
  const A = M.ABILITIES;
  const classes = {};
  const names = ['Barbarian','Bard','Cleric','Druid','Fighter','Monk','Paladin','Ranger','Rogue','Sorcerer','Warlock','Wizard'];
  for (const name of names) classes[name] = {
    hit_die: 8, caster: 'none', casting_ability: null,
    start_prof: { save_prof:['力量','体质'], skills:{n:1,from:['历史','洞悉','运动']}, armor:'无', weapons:'简易武器' },
    l1_cantrips:0, l1_spells:null, l1_has_slots:false, magic_active:false,
    l1_spell_limit:{kind:'fixed',value:0}, l1_cantrip_choices:[], l1_spell_choices:[], subclasses:[],
  };
  classes.Wizard = {...classes.Wizard, caster:'full', casting_ability:'智力', l1_cantrips:1, l1_has_slots:true, magic_active:true,
    l1_spell_limit:{kind:'prepared',formula:'level+mod',ability:'智力',level:1,enabled:true},
    l1_cantrip_choices:[{name:'小幻象',level:0,summary:''}], l1_spell_choices:[{name:'警报术',level:1,summary:''}]};
  classes.Warlock = {...classes.Warlock, caster:'pact', casting_ability:'魅力', l1_cantrips:1, l1_has_slots:true, resource_kind:'pact', magic_active:true,
    l1_spell_limit:{kind:'fixed',value:2}, l1_cantrip_choices:[{name:'冻寒之触',level:0,summary:''}], l1_spell_choices:[{name:'艾嘉西斯之铠',level:1,summary:''},{name:'哈达之臂',level:1,summary:''}]};
  classes.Paladin = {...classes.Paladin, caster:'half', casting_ability:'魅力', l1_has_slots:false,
    l1_spell_limit:{kind:'prepared',formula:'half_level+mod',ability:'魅力',level:1,enabled:false}, l1_spell_choices:[{name:'祝福术',level:1,summary:''}]};
  const options = { abilities:A,
    scores_rules:{standard:[15,14,13,12,10,8],pointbuy:{budget:27,cost:{8:0,9:1,10:2,11:3,12:4,13:5,14:7,15:9},range:[8,15]},free:'不校验'},
    races:{
      人类:{requires_subrace:false,asi_schema:{kind:'fixed',fixed:{力量:1,敏捷:1,体质:1,智力:1,感知:1,魅力:1}},subraces:{变体人类:{asi_schema:{kind:'choice',text:'自选两项不同属性各+1',variants:[{fixed:{},n:2,each:1,exclude:[]}]}}}},
      半精灵:{requires_subrace:false,asi_schema:{kind:'choice',text:'魅力+2，自选两项其他属性各+1',variants:[{fixed:{魅力:2},n:2,each:1,exclude:['魅力']}]},subraces:{}},
      龙裔:{requires_subrace:false,asi_schema:{kind:'choice',text:'either',variants:[{fixed:{},n:2,multiset:[2,1],exclude:[]},{fixed:{},n:3,each:1,exclude:[]}]},subraces:{色彩龙血统:{asi_schema:{kind:'fixed',fixed:{力量:2,魅力:1}}}}},
      矮人:{requires_subrace:true,asi_schema:{kind:'subrace_required'},subraces:{山地矮人:{asi_schema:{kind:'fixed',fixed:{体质:2,力量:2}}}}},
    },
    backgrounds:{士兵:{skills:['运动'],supported:true},智者:{skills:['奥秘'],supported:true},坏背景:{skills:['从三项中选择'],supported:false,unsupported_reason:'尚未结构化'}},
    classes,
    equipment:{weapons:{徒手打击:{dice:'1'},长剑:{dice:'1d8'}},armor:{皮甲:{type:'轻甲'},链甲:{type:'重甲'},盾:{type:'盾',ac_bonus:2}}},
  };

  const d = M.createInitialDraft(options);
  ok(d.scoreMode === 'standard' && A.map(a=>d.scores[a]).join(',') === '15,14,13,12,10,8', '初始标准数组按六维落位');
  ok(d.background === '士兵', '初始背景跳过 unsupported');
  ok(M.pointBuySpent({力量:15,敏捷:14,体质:13,智力:12,感知:10,魅力:8}, options.scores_rules.pointbuy) === 27, '27 点购 oracle');
  ok(Number.isNaN(M.pointBuySpent({力量:16,敏捷:14,体质:13,智力:12,感知:10,魅力:8}, options.scores_rules.pointbuy)), '点购越界 → NaN');

  Object.assign(d,{name:'测试者',race:'人类',subrace:'',background:'士兵',class:'Fighter',skills:['历史'],weapon:'长剑',armor:'链甲',shield:true});
  let built=M.buildCharacterSpec(d,options);
  ok(!built.error && built.spec.equipment.armor==='链甲' && built.spec.equipment.shield===true, '装备/盾进入最终 spec');
  ok(!('race_asi_choice' in built.spec), '固定 ASI 不发多余 race_asi_choice');
  ok(JSON.stringify(built.spec.scores.values)===JSON.stringify(d.scores), '最终 spec 属性六维逐值一致');

  const dup={...d,scores:{力量:15,敏捷:15,体质:13,智力:12,感知:10,魅力:8}};
  ok(M.validateDraftStep(dup,options,1).includes('各用一次'), '标准数组重复占位拒绝');
  const under={...d,scoreMode:'pointbuy',scores:Object.fromEntries(A.map(a=>[a,8]))};
  ok(M.validateDraftStep(under,options,1).includes('恰好花完'), '点购少花拒绝');
  const decimal={...d,scoreMode:'free',scores:{...d.scores,力量:8.7}};
  ok(M.validateDraftStep(decimal,options,1).includes('整数'), '自由属性小数拒绝（不 parseInt）');

  const half={...d,race:'半精灵',asiPicks:['敏捷','体质'],asiVariant:0};
  let asi=M.buildRaceAsiChoice(half,options);
  ok(!asi.error && JSON.stringify(asi.choice)==='{"敏捷":1,"体质":1}', '半精灵 ASI payload');
  ok(M.buildRaceAsiChoice({...half,asiPicks:['敏捷','敏捷']},options).error.includes('重复'), 'ASI 重复属性拒绝');
  ok(M.buildRaceAsiChoice({...half,asiPicks:['魅力','敏捷']},options).error.includes('固定'), 'ASI 固定属性排除');
  const dragon={...d,race:'龙裔',asiVariant:0,asiPicks:['力量','敏捷']};
  ok(JSON.stringify(M.buildRaceAsiChoice(dragon,options).choice)==='{"力量":2,"敏捷":1}', 'either 方案 2+1');
  const dragon3={...dragon,asiVariant:1,asiPicks:['力量','敏捷','体质']};
  ok(JSON.stringify(M.buildRaceAsiChoice(dragon3,options).choice)==='{"力量":1,"敏捷":1,"体质":1}', 'either 方案三项+1');
  ok(M.activeAsiSchema({...d,race:'矮人',subrace:'山地矮人'},options).kind==='fixed', '亚种族 ASI schema 生效');
  ok(M.activeAsiSchema({...d,race:'人类',subrace:''},options).fixed.力量===1, '可选亚种族：人类空选走基础 ASI');
  ok(M.activeAsiSchema({...d,race:'人类',subrace:'变体人类'},options).kind==='choice', '可选亚种族：变体人类覆盖基础 ASI');
  const variantHuman={...d,race:'人类',subrace:'变体人类',asiPicks:['力量','敏捷'],skills:['历史']};
  ok(M.buildCharacterSpec(variantHuman,options).spec.subrace==='变体人类', '可选亚种族写入最终 spec.subrace');
  ok(M.activeAsiSchema({...d,race:'龙裔',subrace:'色彩龙血统'},options).fixed.力量===2, '龙裔色彩血统 schema 覆盖基础种族');

  ok(M.validateDraftStep({...d,skills:['运动']},options,2).includes('背景提供'), '背景/职业技能冲突拒绝');
  ok(M.validateDraftStep({...d,skills:[]},options,2).includes('恰好'), '职业技能数量不足拒绝');
  ok(M.validateDraftStep({...d,background:'坏背景'},options,0).includes('尚未结构化'), 'unsupported 背景 UI fail-closed');

  const wiz={...d,class:'Wizard',background:'智者',skills:['历史'],scores:{力量:8,敏捷:10,体质:12,智力:15,感知:14,魅力:13},cantrips:['小幻象'],spells:['警报术']};
  ok(M.spellCapForDraft(wiz,options)===4, 'Wizard prepared cap = L1 + 人类后智力16(mod3) = 4');
  ok(!M.validateDraftStep(wiz,options,4), 'Wizard 合法职业候选通过');
  ok(M.validateDraftStep({...wiz,spells:['别职法术']},options,4).includes('候选外'), '法术候选外拒绝');
  const war={...d,class:'Warlock',skills:['历史'],cantrips:['冻寒之触'],spells:['艾嘉西斯之铠','哈达之臂']};
  ok(M.spellCapForDraft(war,options)===2 && !M.validateDraftStep(war,options,4), 'Warlock pact L1 两法术不误藏');
  ok(M.spellCapForDraft({...d,class:'Paladin'},options)===0, 'Paladin L1 无法位 cap=0');
  ok(M.formatSpellResources({slots:{1:2,2:1},slots_max:{1:3,2:2}})==='1环 2/3 · 2环 1/2', '标准法位结构化格式');
  ok(M.formatSpellResources({pact:{level:2,left:1,max:2}})==='契约位 2环 1/2', 'Warlock 契约位结构化格式');
  ok(M.formatSpellResources({})==='', '非施法角色不显示空资源卡');

  for (const cls of names) {
    const x={...M.createInitialDraft(options),name:`${cls}卡`,race:'人类',subrace:'',background:'士兵',class:cls,skills:['历史'],weapon:'徒手打击'};
    const r=M.buildCharacterSpec(x,options);
    ok(!r.error && r.spec.class===cls, `${cls} pure helper golden spec`);
  }

  const index=fs.readFileSync(indexPath,'utf8');
  const exporter=fs.existsSync(exporterPath)?fs.readFileSync(exporterPath,'utf8'):'';
  ok(index.includes("import { createChargenUi } from './chargen.js';"), 'index 真相对 import chargen.js');
  ok(index.includes('id="stdnd-chargen"') && index.includes("$('#stdnd-chargen').on('click'"), '面板建卡按钮 + click 接线');
  ok(index.includes("chargenUi.close();") && index.includes('CHAT_CHANGED'), 'CHAT_CHANGED 关闭向导');
  ok(index.includes('AbortController') && index.includes('cancelChargenRequests') && index.includes('timeoutMs'), '建卡请求 abort + timeout');
  ok(index.includes('refreshState: fetchState') && source.includes('创建结果可能已落账，请先刷新队伍核对') && source.includes('deps.refreshState()'), 'create 超时/重名先刷新队伍并明示可能已落账');
  ok(source.includes('formatSpellResources(preview)') && source.includes('施法资源'), '预览页显示服务端 slots/pact 结构化资源');
  ok(index.indexOf('clearDraft: clearChargenDraft')>=0 && source.includes('deps.clearDraft(sessionKey); await deps.onCreated(r);'), '成功回包才清草稿/写镜像');
  ok(source.includes("if (busy || !preview) return") && source.includes("if(busy&&!force)"), 'preview/create busy 防重复提交');
  ok(!/\bprompt\s*\(/.test(source+index) && !/\balert\s*\(/.test(source+index), 'active JS 无浏览器阻塞弹窗调用');
  if(exporter) {
    ok(exporter.includes('st_ext/st-dnd/chargen.js'), 'exporter 显式复制 chargen.js');
    ok(exporter.includes('scripts/chargen_ui_test.js'), 'exporter 显式复制 UI 测试');
  } else {
    ok(fs.existsSync(modulePath), '公开产物包含 chargen.js');
    ok(index.includes("from './chargen.js'"), '公开产物 index import 闭包完整');
  }

  console.log(`\n[chargen_ui_test] ${pass} passed, ${fail} failed`);
  process.exitCode = fail ? 1 : 0;
})().catch((e)=>{console.error(e);process.exitCode=1;});
