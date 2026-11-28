# scripts/check_no_prompt.ps1 — 守 active deliverable 无浏览器禁用 prompt( / alert(
# 酒馆 permissions policy 禁 prompt()/alert()（静默返 null）——active 扩展码绝不能含。
# 用法：powershell -File scripts/check_no_prompt.ps1 [目标文件]   默认 = st_ext/st-dnd/index.js
# 退出码：0 = 干净；1 = 发现 prompt( / alert(；2 = 目标不存在。
# 大小写敏感：只抓小写 prompt( / alert(（浏览器全局），放过 setExtensionPrompt( / extension_prompt 等 API 名。
param([string]$Path)
if (-not $Path) { $Path = Join-Path (Split-Path -Parent $PSScriptRoot) 'st_ext\st-dnd\index.js' }
if (-not (Test-Path $Path)) {
    Write-Host "check_no_prompt: 找不到目标 $Path"
    exit 2
}
$full = (Resolve-Path $Path).Path
$hits = Select-String -Path $full -Pattern 'prompt\(', 'alert\(' -CaseSensitive
if ($hits) {
    Write-Host "FAIL check_no_prompt: $full 含浏览器禁用调用："
    foreach ($h in $hits) { Write-Host ("   行 {0}: {1}" -f $h.LineNumber, $h.Line.Trim()) }
    exit 1
}
Write-Host "OK   check_no_prompt: $full 无 prompt( / alert("
exit 0
