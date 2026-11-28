param([string]$RunId = '', [switch]$Reopen)
$ErrorActionPreference = 'Stop'
if (-not $RunId) {
    $RunId = 'c6-ship-eye-' + (Get-Date -Format 'yyyyMMdd-HHmmss')
}
Write-Host '二维分层与机关隔离训练局；不会修改正式存档。' -ForegroundColor Cyan
Write-Host "本次名称：$RunId"
Write-Host '关闭后重开同一局：'
Write-Host ".\c6-ship-launch.ps1 -RunId $RunId -Reopen"
$LaunchArgs = @((Join-Path $PSScriptRoot 'c6-ship-launch.cjs'), '--run-id', $RunId)
if ($Reopen) { $LaunchArgs += '--reopen' }
& node @LaunchArgs
if ($LASTEXITCODE -ne 0) { throw "隔离训练局启动失败（$LASTEXITCODE）" }
Read-Host '窗口已关闭；按回车结束'
