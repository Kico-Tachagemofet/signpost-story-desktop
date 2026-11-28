// scripts/parsesync_test.js — Handoff M·R2：parseSyncItems 中文动词/fail-closed/clamp + R1 syncHash 单测。
// 跑：node scripts/parsesync_test.js   退出码 0=全绿 / 1=有失败 / 2=抽不出函数（index.js 重构信号）。
// 做：从 active 源 index.js 抽出真函数（不复制·防分叉）→ eval → 断言。中文动词解析是 JS 侧·桥/python 测不到，本测补这块。
const fs = require('fs');
const path = require('path');
const idx = path.join(__dirname, '..', 'st_ext', 'st-dnd', 'index.js');
const src = fs.readFileSync(idx, 'utf8');

function grab(re, label) {
  const m = re.exec(src);
  if (!m) { console.log('  ✗ COULD NOT EXTRACT', label, '(index.js 改了名/结构？)'); process.exit(2); }
  return m[0];
}
const addVerb = grab(/const SYNC_ADD_VERB = [^\n]+/, 'SYNC_ADD_VERB');
const delVerb = grab(/const SYNC_DEL_VERB = [^\n]+/, 'SYNC_DEL_VERB');
const fnParse = grab(/function parseSyncItems\(text\) \{[\s\S]*?\n\}/, 'parseSyncItems');
const fnHash  = grab(/function syncHash\(text\) \{[\s\S]*?\n\}/, 'syncHash');
const bagHdr  = grab(/const BAG_HEADER_RE = [^\n]+/, 'BAG_HEADER_RE');
const fnSplit = grab(/function splitTopLevel\(s\) \{[\s\S]*?\n\}/, 'splitTopLevel');
const fnBag   = grab(/function parseGmBag\(text\) \{[\s\S]*?\n\}/, 'parseGmBag');
const fnLoc   = grab(/function matchGmLocation\(text, set\) \{[\s\S]*?\n\}/, 'matchGmLocation');
eval(addVerb + '\n' + delVerb + '\n' + fnParse + '\n' + fnHash + '\n' + bagHdr + '\n' + fnSplit + '\n' + fnBag + '\n' + fnLoc);

let pass = 0, fail = 0;
function ok(c, m) { if (c) pass++; else { fail++; console.log('  ✗ FAIL:', m); } }
const P = (t) => parseSyncItems(t);

// R2 命门：失去 X → remove，绝不当成 add 名为「失去 X」的物品
let r = P('失去 治疗药水 ×1');
ok(r.items.length === 1 && r.items[0].op === 'remove' && r.items[0].name === '治疗药水' && r.items[0].count === 1, `失去→remove 治疗药水/1 (${JSON.stringify(r.items)})`);
ok(r.unparsed.length === 0, '失去 X 不进 unparsed');
r = P('获得 火把×3');     ok(r.items[0] && r.items[0].op === 'add' && r.items[0].name === '火把' && r.items[0].count === 3, '获得→add 火把/3');
r = P('消耗 火把');        ok(r.items[0] && r.items[0].op === 'remove' && r.items[0].name === '火把' && r.items[0].count === 1, '消耗→remove/1');
r = P('用掉 治疗药水 ×2'); ok(r.items[0] && r.items[0].op === 'remove' && r.items[0].count === 2, '用掉→remove/2');
r = P('拾取 钥匙');        ok(r.items[0] && r.items[0].op === 'add' && r.items[0].name === '钥匙', '拾取→add');
r = P('丢弃 破布 ×2');     ok(r.items[0] && r.items[0].op === 'remove' && r.items[0].name === '破布', '丢弃→remove');

// 符号仍兼容
r = P('+绳子 ×2');         ok(r.items[0] && r.items[0].op === 'add' && r.items[0].count === 2, '+ 符号→add/2');
r = P('-金币×10');         ok(r.items[0] && r.items[0].op === 'remove' && r.items[0].count === 10, '- 符号→remove/10');
r = P('—宝剑');           ok(r.items[0] && r.items[0].op === 'remove', '— 破折号→remove');

// fail-closed：裸物品（无符号无动词）→ unparsed，绝不静默 add
r = P('治疗药水×1');
ok(r.items.length === 0 && r.unparsed.length === 1 && r.unparsed[0] === '治疗药水', `裸物品→fail-closed unparsed (${JSON.stringify(r)})`);

// count clamp [1,99]（→桥 conint 正常流不 422）
r = P('获得 宝石 ×100');   ok(r.items[0] && r.items[0].count === 99, `×100 clamp→99 (${r.items[0] && r.items[0].count})`);
r = P('获得 宝石 ×0');     ok(r.items[0] && r.items[0].count === 1, `×0 clamp→1 (${r.items[0] && r.items[0].count})`);

// 多行混合
r = P('获得 火把×2\n失去 绳子\n破石头×3');
ok(r.items.length === 2, `多行：2 条入账 (${JSON.stringify(r.items)})`);
ok(r.unparsed.length === 1 && r.unparsed[0] === '破石头×3', `多行：裸条进 unparsed (${JSON.stringify(r.unparsed)})`);

// R1 syncHash：稳定 + 区分（重载后同内容同 id 才能幂等不重弹）
ok(syncHash('同样内容') === syncHash('同样内容'), 'syncHash 稳定（同内容同 id）');
ok(syncHash('内容A') !== syncHash('内容B'), 'syncHash 区分不同内容');
ok(/^sy[0-9a-z]+$/.test(syncHash('x')), 'syncHash 形如 sy<base36>');
ok(typeof syncHash('') === 'string', 'syncHash 空串不炸');

// ── parseGmBag（GM 散文背包行 reader·M 续）──
const GM = '叙述叙述。\n━━ 背包 ━━\n金 0 · 食物残渣袋×1 · 心盖菇×2 · 治疗药水×2 · 橙水晶（烫·自燃发光）×1 · 红宝牛肝菌碎瓣×一小撮（Leon袖中）\n下一段叙述。';
let b = parseGmBag(GM);
ok(b !== null, 'parseGmBag：认出 ━━ 背包 ━━ 行');
ok(b.gold === 0, `金 0 (${b && b.gold})`);
const m = {}; (b ? b.items : []).forEach(i => m[i.name] = i.count);
ok(m['食物残渣袋'] === 1 && m['心盖菇'] === 2 && m['治疗药水'] === 2, `数字量正确 (${JSON.stringify(m)})`);
// 命门：「橙水晶（烫·自燃发光）×1」里的 · 不能被当成条目分隔
ok(m['橙水晶（烫·自燃发光）'] === 1, `括号内的·不切·橙水晶整体保留 (${Object.keys(m)})`);
ok(!('橙水晶（烫' in m) && !('自燃发光）×1' in m), '括号内·没被误切成两条');
// 非数字量(一小撮)：整条作名·count 1
ok(m['红宝牛肝菌碎瓣×一小撮（Leon袖中）'] === 1, `非数字量→整条作名 count1 (${Object.keys(m)})`);
ok(b.items.length === 5, `共 5 件 (${b.items.length})`);
ok(parseGmBag('就是一段没有背包行的叙述。') === null, '无背包行→null');
ok(parseGmBag('── 背包 ──\n金 50 · 绳子×3') && parseGmBag('── 背包 ──\n金 50 · 绳子×3').gold === 50, '── 背包 ── 变体头 + 金50');

// ── matchGmLocation（🔄 同步剧情·闭集地点匹配·命门：龙憩所崖顶 不能误中崖顶观星台）──
const MAP = [
    { id: 'dragons_rest', '名': '巨龙憩所 Dragon\'s Rest' },
    { id: 'drowned_sailors', '名': '溺亡水手滩 Drowned Sailors' },
    { id: 'seagrow_caves', '名': '海藻洞窟 Seagrow Caves' },
    { id: 'cursed_shipwreck', '名': '诅咒沉船 Cursed Shipwreck' },
    { id: 'clifftop', '名': '崖顶观星台 Clifftop Observatory' },
];
let L = matchGmLocation('现A区龙憩所崖顶（已出洞勿写重返洞内/打怪）', MAP);
ok(L && L.id === 'dragons_rest', `「龙憩所崖顶」→巨龙憩所(去头字 龙憩所 命中)·非崖顶观星台 (${L && L.id})`);
ok(matchGmLocation('一行人走进海藻洞窟深处', MAP).id === 'seagrow_caves', '「海藻洞窟」→seagrow(完整中文名)');
ok(matchGmLocation('They reached Dragon\'s Rest at last', MAP).id === 'dragons_rest', '英文名 Dragon\'s Rest 命中');
ok(matchGmLocation('崖顶观星台的星图在风里翻动', MAP).id === 'clifftop', '完整「崖顶观星台」→clifftop(不被巨龙憩所抢)');
ok(matchGmLocation('就是一段没有任何地名的叙述', MAP) === null, '无地名→null(不乱猜)');
ok(matchGmLocation('他在崖顶站了很久', MAP) === null, '裸「崖顶」(非完整名)→null(保守不误中崖顶观星台)');

console.log(`[parsesync_test] ${pass} passed, ${fail} failed`);
process.exit(fail ? 1 : 0);
