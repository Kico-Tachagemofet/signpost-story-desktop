$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
$OutputEncoding = [Console]::OutputEncoding
$inheritedNames = [System.Collections.Generic.List[string]]::new()

try {
    $releaseRoot = [System.IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
    $desktopApp = Join-Path $releaseRoot 'app'
    if (-not (Test-Path -LiteralPath (Join-Path $desktopApp 'package.json') -PathType Leaf)) {
        throw '启动文件不完整。请把整个仓库放在同一目录，再从根目录的 start.cmd 启动。'
    }
    if (-not (Get-Command node -ErrorAction SilentlyContinue)) {
        throw '没有找到 Node.js。请安装 Node.js 22.12 或更新版本，并重新打开终端。'
    }
    $npmLauncher = Get-Command npm.cmd -ErrorAction SilentlyContinue
    if (-not $npmLauncher) { $npmLauncher = Get-Command npm -ErrorAction SilentlyContinue }
    if (-not $npmLauncher) {
        throw '没有找到 npm。请安装包含 npm 的 Node.js，然后按 README 安装 app 依赖。'
    }
    $processNames = @{}
    foreach ($environmentName in [Environment]::GetEnvironmentVariables('Process').Keys) {
        $processNames[$environmentName.ToUpperInvariant()] = $true
    }
    $cliEnvironmentNames = @(
        'ANTHROPIC_BASE_URL', 'ANTHROPIC_AUTH_TOKEN', 'ANTHROPIC_API_KEY', 'ANTHROPIC_MODEL',
        'ANTHROPIC_DEFAULT_HAIKU_MODEL', 'ANTHROPIC_DEFAULT_SONNET_MODEL', 'ANTHROPIC_DEFAULT_OPUS_MODEL',
        'CLAUDE_CONFIG_DIR', 'HTTP_PROXY', 'HTTPS_PROXY', 'ALL_PROXY', 'NO_PROXY'
    )
    foreach ($environmentName in $cliEnvironmentNames) {
        if ($processNames.ContainsKey($environmentName)) { continue }
        $inheritedValue = [Environment]::GetEnvironmentVariable($environmentName, 'User')
        if ($null -eq $inheritedValue) { $inheritedValue = [Environment]::GetEnvironmentVariable($environmentName, 'Machine') }
        if ($null -ne $inheritedValue) {
            [Environment]::SetEnvironmentVariable($environmentName, $inheritedValue, 'Process')
            $inheritedNames.Add($environmentName)
        }
    }
    Push-Location -LiteralPath $desktopApp
    try {
        & $npmLauncher.Source start
        $launchCode = $LASTEXITCODE
    } finally {
        Pop-Location
    }
    exit $launchCode
} catch {
    Write-Host ('启动未完成：' + $_.Exception.Message) -ForegroundColor Red
    exit 1
} finally {
    foreach ($environmentName in $inheritedNames) {
        [Environment]::SetEnvironmentVariable($environmentName, $null, 'Process')
    }
}
