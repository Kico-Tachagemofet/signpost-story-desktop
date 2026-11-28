# scripts/test.ps1 — DnD 引擎/桥 一键测试 runner（开发 / CI 用）
# 跑：powershell -File scripts/test.ps1
# 做：① flake 类 python 单测(含 validate_pack_test)各跑 8 次报汇总 ①b classes5e_test.py(纯数据·跑1次)
#     ①d multiclass_test.py(纯数据·兼职系统·跑1次·Handoff Y) ①e libs5e_test.py(纯数据·四库全量·跑1次·Handoff W)
#     ①f pools_test.py(纯数据+引擎·资源池通用机制+子职文本层·跑1次·Handoff Z)
#     ② py_compile 三个引擎 ②b validate_pack 对 packs/ 全量校验闸(T-039)
#     ③ node --check 扩展 active 源 ④ check_no_prompt 守 index.js
# 隔离：临时 DND_HUB（环境变量指临时文件），绝不碰真 dnd_hub.json（见 dnd_hub.py 头注）。
# 退出码：0 = 全绿；非 0 = 失败项数。
$ErrorActionPreference = 'Continue'
$root = Split-Path -Parent $PSScriptRoot
Push-Location $root

# ── 隔离：临时账本，绝不碰真 dnd_hub.json ──
$env:DND_HUB = Join-Path $env:TEMP 'dnd_test_hub.json'
if (Test-Path $env:DND_HUB) { Remove-Item $env:DND_HUB -Force }
Write-Host "DND_HUB(隔离) = $($env:DND_HUB)"
Write-Host ""

$fail = 0

# ── ① flake 类：python 单测各跑 8 次（确定性桩骰，期望 8/8）──
$RUNS = 8
foreach ($t in @('tests/dnd5e_test.py', 'tests/dnd_bridge_test.py', 'tests/spatial_test.py', 'tests/movement_test.py', 'tests/spatial_event_test.py', 'tests/ai_policy_test.py', 'tests/spatial_graph_test.py', 'tests/spatial_view_test.py', 'tests/validate_pack_test.py')) {
    $pass = 0; $fl = 0; $lastOut = ''
    for ($i = 1; $i -le $RUNS; $i++) {
        $out = python $t
        if ($LASTEXITCODE -eq 0) { $pass++ } else { $fl++; $lastOut = ($out -join "`n") }
    }
    if ($fl -eq 0) {
        Write-Host ("OK   {0}  {1}/{2} 次通过" -f $t, $pass, $RUNS)
    } else {
        Write-Host ("FAIL {0}  {1}/{2} 次失败" -f $t, $fl, $RUNS)
        Write-Host $lastOut
        $fail++
    }
}
Write-Host ""

# ── ①b tests/classes5e_test.py：纯数据测试(职业进阶表)，无 flake 面，跑 1 次即可（Handoff U）──
python tests/classes5e_test.py
if ($LASTEXITCODE -eq 0) { Write-Host "OK   tests/classes5e_test.py（12 职业数据地基）" }
else { Write-Host "FAIL tests/classes5e_test.py"; $fail++ }
Write-Host ""

# ── ①c tests/spells5e_test.py：法术库全量数据测试(无 flake 面·骰源已打桩)，跑 1 次即可（Handoff V）──
python tests/spells5e_test.py
if ($LASTEXITCODE -eq 0) { Write-Host "OK   tests/spells5e_test.py（法术库全量·T-042）" }
else { Write-Host "FAIL tests/spells5e_test.py"; $fail++ }
Write-Host ""

# ── ①d tests/multiclass_test.py：兼职系统数据+引擎测试(无 flake 面)，跑 1 次即可（Handoff Y·T-045）──
python tests/multiclass_test.py
if ($LASTEXITCODE -eq 0) { Write-Host "OK   tests/multiclass_test.py（兼职系统·T-045）" }
else { Write-Host "FAIL tests/multiclass_test.py"; $fail++ }
Write-Host ""

# ── ①e tests/libs5e_test.py：四库全量数据测试(种族/背景/装备/专长·纯数据·无 flake 面)，跑 1 次即可（Handoff W·T-043）──
python tests/libs5e_test.py
if ($LASTEXITCODE -eq 0) { Write-Host "OK   tests/libs5e_test.py（四库全量·T-043）" }
else { Write-Host "FAIL tests/libs5e_test.py"; $fail++ }
Write-Host ""

# ── ①f tests/pools_test.py：资源池通用机制+子职文本层(纯数据+引擎·无 flake 面)，跑 1 次即可（Handoff Z·T-046/T-047）──
python tests/pools_test.py
if ($LASTEXITCODE -eq 0) { Write-Host "OK   tests/pools_test.py（资源池+子职文本层·T-046/T-047）" }
else { Write-Host "FAIL tests/pools_test.py"; $fail++ }
Write-Host ""

# ── ①g tests/chargen_test.py：建卡引擎(12 职业标准数组建卡→升到20·纯数据+引擎+桥·无 flake 面)，跑 1 次即可（Handoff AA·T-048）──
python tests/chargen_test.py
if ($LASTEXITCODE -eq 0) { Write-Host "OK   tests/chargen_test.py（建卡引擎·T-048）" }
else { Write-Host "FAIL tests/chargen_test.py"; $fail++ }
Write-Host ""

# ── ①h D1/D2 通用角色契约、实例与编队绑定测试（临时目录隔离·无 flake 面·各跑 1 次）──
foreach ($t in @('tests/character_contract_test.py', 'tests/character_instance_test.py', 'tests/character_binding_test.py')) {
    python $t
    if ($LASTEXITCODE -eq 0) { Write-Host "OK   $t（D1/D2 角色库与编队绑定）" }
    else { Write-Host "FAIL $t"; $fail++ }
}
Write-Host ""

# ── ② py_compile：三个引擎语法自检 ──
python -m py_compile dnd_hub.py dnd_bridge.py dnd5e.py spatial_graph.py spatial_view.py validate_pack.py tests/spatial_test.py tests/movement_test.py tests/spatial_event_test.py tests/ai_policy_test.py tests/spatial_graph_test.py tests/spatial_view_test.py tests/character_contract_test.py tests/character_instance_test.py tests/character_binding_test.py
if ($LASTEXITCODE -eq 0) { Write-Host "OK   py_compile engine / bridge / spatial graph / validators / tests" }
else { Write-Host "FAIL py_compile"; $fail++ }

# ── ②b validate_pack：packs/ 全量校验闸（T-039·无参=扫全部 packs/*/·WARN 允许·ERROR 才算失败）──
python validate_pack.py
if ($LASTEXITCODE -eq 0) { Write-Host "OK   validate_pack.py（packs/ 全量）" }
else { Write-Host "FAIL validate_pack.py（packs/ 全量·见上方报告）"; $fail++ }

# ── ②c Stormwreck 玩家地图 allowlist / 公开边界 / 遭遇锚点 ──
foreach ($t in @('tools/stormwreck_c8_pack_test.py', 'tools/stormwreck_seagrow_pack_test.py', 'tools/stormwreck_clifftop_pack_test.py', 'tools/stormwreck_dragons_rest_pack_test.py')) {
    python $t
    if ($LASTEXITCODE -eq 0) { Write-Host "OK   $t（Stormwreck 玩家地图）" }
    else { Write-Host "FAIL $t"; $fail++ }
}

# ── ③ node --check：扩展 active 源语法自检 ──
node --check st_ext/st-dnd/index.js
if ($LASTEXITCODE -eq 0) { Write-Host "OK   node --check st_ext/st-dnd/index.js" }
else { Write-Host "FAIL node --check index.js"; $fail++ }
node --check st_ext/st-dnd/chargen.js
if ($LASTEXITCODE -eq 0) { Write-Host "OK   node --check st_ext/st-dnd/chargen.js" }
else { Write-Host "FAIL node --check chargen.js"; $fail++ }
node --check st_ext/st-dnd/map_view.js
if ($LASTEXITCODE -eq 0) { Write-Host "OK   node --check st_ext/st-dnd/map_view.js" }
else { Write-Host "FAIL node --check map_view.js"; $fail++ }

# ── ④ check_no_prompt：守 active deliverable 无浏览器禁用 prompt( / alert( ──
& (Join-Path $PSScriptRoot 'check_no_prompt.ps1')
if ($LASTEXITCODE -ne 0) { $fail++ }

# ── ⑤ parseSyncItems 解析单测（M·R2 中文动词/fail-closed/clamp + R1 syncHash·从 index.js 抽真函数跑）──
node (Join-Path $PSScriptRoot 'parsesync_test.js')
if ($LASTEXITCODE -eq 0) { Write-Host "OK   parsesync_test.js (R2 解析 + syncHash)" }
else { Write-Host "FAIL parsesync_test.js"; $fail++ }

# ── ⑤b tone backend：ST API hydration（全 stub·零 API）+ timeout/abort latch + async emitter 竞态 + 先渲机械 ──
node (Join-Path $PSScriptRoot 'tone_backend_test.js')
if ($LASTEXITCODE -eq 0) { Write-Host "OK   tone_backend_test.js（st-api 调色·有界等待·quiet 隔离·失败不重掷）" }
else { Write-Host "FAIL tone_backend_test.js"; $fail++ }

# ── ⑤c L1 建卡向导 pure helpers + active integration/static guards ──
node (Join-Path $PSScriptRoot 'chargen_ui_test.js')
if ($LASTEXITCODE -eq 0) { Write-Host "OK   chargen_ui_test.js（建卡 spec/ASI/技能/法术/接线/竞态）" }
else { Write-Host "FAIL chargen_ui_test.js"; $fail++ }

# ── ⑤d T-054B movement UI：冻结 envelope / 同 ID 重试 / error 镜像 / poll reconcile ──
node (Join-Path $PSScriptRoot 'movement_ui_test.js')
if ($LASTEXITCODE -eq 0) { Write-Host "OK   movement_ui_test.js（移动 envelope/retry/poll）" }
else { Write-Host "FAIL movement_ui_test.js"; $fail++ }

# ── ⑤e T-054C region UI：自动只读 / 手动 stable-ID 纠偏 / canonical 区域列表 ──
node (Join-Path $PSScriptRoot 'region_ui_test.js')
if ($LASTEXITCODE -eq 0) { Write-Host "OK   region_ui_test.js（区域 auto/manual + stable ID）" }
else { Write-Host "FAIL region_ui_test.js"; $fail++ }

node (Join-Path $PSScriptRoot 'map_ui_test.js')
if ($LASTEXITCODE -eq 0) { Write-Host "OK   map_ui_test.js（地图 view-model/staged/strict payload · T-054F）" }
else { Write-Host "FAIL map_ui_test.js"; $fail++ }

# ── 清理隔离账本 ──
if (Test-Path $env:DND_HUB) { Remove-Item $env:DND_HUB -Force }
Pop-Location

Write-Host ""
if ($fail -eq 0) { Write-Host "=== 全绿 OK ==="; exit 0 }
else { Write-Host ("=== 有失败：{0} 项 ===" -f $fail); exit $fail }
