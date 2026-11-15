# E3: the agent team without and with the frozen Reflexion playbook, on the held-out cases, three repeats.
# Same local model and settings as scripts/run_local_evaluation.ps1 (E1, E2, E4). Both arms are run here, on
# the same code and index, alternating, so that they differ only in the playbook; the earlier E1 runs of c2
# were made on an earlier corpus and are not reused. Results go to their own folder. Resumable.
param([string]$ReportsDirectory = 'eval/reports/qwen35-e3')

$ErrorActionPreference = 'Stop'
$project = Split-Path -Parent $PSScriptRoot
Push-Location $project
try {
    $model = 'qwen3.5:9b'
    $installed = (Invoke-RestMethod 'http://127.0.0.1:11434/api/tags' -TimeoutSec 5).models | Where-Object name -eq $model
    if (-not $installed) { throw "Pull $model into the local Ollama server first." }
    if (-not (Test-Path -LiteralPath 'eval/golden/playbook.md')) { throw 'Freeze the playbook first: eai reflexion freeze' }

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

    $manifestPath = Join-Path $reports 'model.json'
    if ((Test-Path -LiteralPath $manifestPath) -and ((Get-Content -Raw -LiteralPath $manifestPath | ConvertFrom-Json).digest -ne $installed.digest)) {
        throw 'The installed model digest changed. Use a new reports directory.'
    }
    @{ model = $model; digest = $installed.digest; context = 8192
       playbook_sha256 = (Get-FileHash -Algorithm SHA256 -LiteralPath 'eval/golden/playbook.md').Hash.ToLower() } |
        ConvertTo-Json | Set-Content -LiteralPath $manifestPath

    $eai = Join-Path $project '.venv/Scripts/eai.exe'
    foreach ($number in 1..3) {
        foreach ($arm in 'c2', 'c2_playbook') {
            & $eai golden run --arm $arm --split heldout --run $number --final
            if ($LASTEXITCODE) { throw "Evaluation command failed (exit $LASTEXITCODE): $arm run $number" }
        }
    }
    & $eai golden report --experiment E3 --split heldout
}
finally {
    Pop-Location
}
