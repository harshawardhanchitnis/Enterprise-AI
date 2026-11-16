# Accuracy work: run golden cases on the local evaluation model (same settings as E1 to E4).
#   -Split dev|heldout   -Arms c2,...   -Runs 1..3   -Cases <jsonl>   -Ids P05,W16   -Final (held-out only)
# Results go to -ReportsDirectory (git-ignored). Resumable: an answered case is skipped.
param(
    [string]$ReportsDirectory = 'eval/reports/accuracy/dev',
    [string]$Split = 'dev',
    [string[]]$Arms = @('c2'),
    [int[]]$Runs = @(1),
    [string]$Cases = '',
    [string[]]$Ids = @(),
    [switch]$Final
)

$ErrorActionPreference = 'Stop'
$project = Split-Path -Parent $PSScriptRoot
Push-Location $project
try {
    $model = 'qwen3.5:9b'
    $installed = (Invoke-RestMethod 'http://127.0.0.1:11434/api/tags' -TimeoutSec 5).models | Where-Object name -eq $model
    if (-not $installed) { throw "Pull $model into the local Ollama server first." }
    $reports = if ([IO.Path]::IsPathRooted($ReportsDirectory)) { $ReportsDirectory } else { Join-Path $project $ReportsDirectory }
    New-Item -ItemType Directory -Force $reports | Out-Null
    $env:EAI_DOTENV = Join-Path $reports 'no-dotenv'
    $env:EAI_LLM_PROVIDER = 'ollama'
    $env:EAI_LLM_MODEL = $model
    $env:EAI_LLM_CONTEXT_WINDOW = '8192'
    $env:OLLAMA_BASE_URL = 'http://127.0.0.1:11434/v1'
    $env:EAI_GOLDEN_REPORTS = $reports
    $env:HF_HUB_OFFLINE = '1'
    $env:PYTHONUTF8 = '1'
    if ($Cases) { $env:EAI_GOLDEN_CASES = (Resolve-Path $Cases).Path } else { Remove-Item Env:EAI_GOLDEN_CASES -ErrorAction SilentlyContinue }
    $manifest = Join-Path $reports 'model.json'
    if ((Test-Path -LiteralPath $manifest) -and ((Get-Content -Raw -LiteralPath $manifest | ConvertFrom-Json).digest -ne $installed.digest)) {
        throw 'The installed model digest changed. Use a new reports directory.'
    }
    @{ model = $model; digest = $installed.digest; context = 8192; cases = $Cases } | ConvertTo-Json | Set-Content -LiteralPath $manifest

    $eai = Join-Path $project '.venv/Scripts/eai.exe'
    foreach ($number in $Runs) {
        foreach ($arm in $Arms) {
            $cli = @('golden', 'run', '--arm', $arm, '--split', $Split, '--run', $number)
            if ($Final) { $cli += '--final' }
            if ($Ids) { $cli += @('--only', ($Ids -join ',')) }
            & $eai @cli
            if ($LASTEXITCODE) { throw "Evaluation command failed (exit $LASTEXITCODE): $arm run $number" }
        }
    }
}
finally {
    Pop-Location
}
