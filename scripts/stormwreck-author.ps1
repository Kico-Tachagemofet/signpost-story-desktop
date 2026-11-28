param(
    [string]$Pdf,
    [string]$RunId,
    [string]$SeedSource
)

$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
$OutputEncoding = [Console]::OutputEncoding

try {
    $releaseRoot = [System.IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
    $authorScript = Join-Path $PSScriptRoot 'stormwreck_author.py'
    if (-not (Test-Path -LiteralPath $authorScript -PathType Leaf)) {
        throw 'Author tool missing: scripts/stormwreck_author.py. Keep the release folder together.'
    }
    if (-not $Pdf) {
        Add-Type -AssemblyName System.Windows.Forms
        $picker = New-Object System.Windows.Forms.OpenFileDialog
        try {
            $picker.Title = 'Choose your local Stormwreck PDF'
            $picker.Filter = 'PDF files (*.pdf)|*.pdf'
            $picker.CheckFileExists = $true
            $picker.Multiselect = $false
            if ($picker.ShowDialog() -ne [System.Windows.Forms.DialogResult]::OK) {
                Write-Host 'Selection cancelled. No candidate was created.'
                exit 0
            }
            $Pdf = $picker.FileName
        } finally {
            $picker.Dispose()
        }
    }

    $pythonArguments = @()
    if ($env:DND_PYTHON) {
        $pythonCommand = $env:DND_PYTHON
    } elseif (Test-Path -LiteralPath (Join-Path $releaseRoot '.venv\Scripts\python.exe') -PathType Leaf) {
        $pythonCommand = Join-Path $releaseRoot '.venv\Scripts\python.exe'
    } elseif (Get-Command py -ErrorAction SilentlyContinue) {
        $pythonCommand = (Get-Command py -ErrorAction Stop).Source
        $pythonArguments += '-3.13'
    } elseif (Get-Command python.exe -ErrorAction SilentlyContinue) {
        $pythonCommand = (Get-Command python.exe -ErrorAction Stop).Source
    } else {
        throw 'Python was not found. Use the release README to install Python and the author dependencies.'
    }
    $pythonArguments += @('-X', 'utf8', $authorScript, '--pdf', $Pdf)
    if ($RunId) { $pythonArguments += @('--run-id', $RunId) }
    if ($SeedSource) { $pythonArguments += @('--seed-source', $SeedSource) }
    & $pythonCommand @pythonArguments
    exit $LASTEXITCODE
} catch {
    Write-Host ('Author flow stopped: ' + $_.Exception.Message) -ForegroundColor Red
    exit 1
}
