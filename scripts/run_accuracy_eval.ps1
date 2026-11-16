# Accuracy work: run golden cases on the local evaluation model (same settings as E1 to E4).
#   -Split dev|heldout   -Arms c2   -Runs 1,2,3   -Cases <jsonl>   -Ids P05,W16   -Final (held-out only)
# Results go to -ReportsDirectory (git-ignored). Resumable: an answered case is skipped.
param(
    [string]$ReportsDirectory = 'eval/reports/accuracy/dev',
    [string]$Split = 'dev',
    [string[]]$Arms = @('c2'),
    [string]$Runs = '1',   # one or more run numbers: 1 or 1,2,3 (a string: -File passes 1,2,3 as one word)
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
    $env:EAI_LLM_CONTEXT_WINDOW = '16384'
    $env:OLLAMA_BASE_URL = 'http://127.0.0.1:11434/v1'
    $env:EAI_GOLDEN_REPORTS = $reports
    $env:HF_HUB_OFFLINE = '1'
    $env:PYTHONUTF8 = '1'
    if ($Cases) { $env:EAI_GOLDEN_CASES = (Resolve-Path $Cases).Path } else { Remove-Item Env:EAI_GOLDEN_CASES -ErrorAction SilentlyContinue }
    # The server's real context, not the one assumed: Ollama's default on an 8 GB GPU is 4,096 tokens.
    # Start it with scripts/start_local_model.ps1. The model must also sit wholly on the GPU (speed).
    # Load the model (it unloads after a few idle minutes) and keep it loaded for the run.
    $warm = @{ model = $model; prompt = 'Say OK.'; stream = $false; think = $false; keep_alive = '60m'
               options = @{ num_predict = 2 } } | ConvertTo-Json
    Invoke-RestMethod 'http://127.0.0.1:11434/api/generate' -Method Post -Body $warm -ContentType 'application/json' -TimeoutSec 300 | Out-Null
    $loaded = (Invoke-RestMethod 'http://127.0.0.1:11434/api/ps' -TimeoutSec 5).models | Where-Object name -eq $model
    if (-not $loaded) { throw "Load $model first: scripts/start_local_model.ps1" }
    if ($loaded.context_length -lt 16384) { throw "The server gives $model a $($loaded.context_length)-token context; start it with scripts/start_local_model.ps1." }
    if ($loaded.size_vram -lt $loaded.size) { Write-Warning "Only part of $model is on the GPU; runs will be slow." }
    $manifest = Join-Path $reports 'model.json'
    if ((Test-Path -LiteralPath $manifest) -and ((Get-Content -Raw -LiteralPath $manifest | ConvertFrom-Json).digest -ne $installed.digest)) {
        throw 'The installed model digest changed. Use a new reports directory.'
    }
    @{ model = $model; digest = $installed.digest; server_context = $loaded.context_length; cases = $Cases } |
        ConvertTo-Json | Set-Content -LiteralPath $manifest

    $eai = Join-Path $project '.venv/Scripts/eai.exe'
    foreach ($number in ($Runs -split ',' | ForEach-Object { [int]$_.Trim() })) {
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
