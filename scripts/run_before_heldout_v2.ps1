# The "before" side of the accuracy work: the system as it was (code at fa4a719, the index without field
# passages) on the frozen held-out set v2, three repeats, the way E3 ran it (Ollama's 4,096-token default
# context). Needs a worktree of fa4a719 at ..\Enterprise AI System-base whose data folder holds the old
# index (data\index -> data\index-pre-fields, data\graph.db from data\graph-pre-fields.db) and whose
# eval\golden\cases.jsonl is a copy of eval\golden\heldout-v2.jsonl (the old runner reads only that file).
# Start the model server for it with: scripts\start_local_model.ps1 -Context 4096
param(
    [string]$Base = (Join-Path (Split-Path -Parent (Split-Path -Parent $PSScriptRoot)) 'Enterprise AI System-base'),
    [string]$ReportsDirectory = 'eval/reports/accuracy/before-v2',
    [string]$Runs = '1,2,3'
)

$ErrorActionPreference = 'Stop'
$project = Split-Path -Parent $PSScriptRoot
$model = 'qwen3.5:9b'
$loaded = (Invoke-RestMethod 'http://127.0.0.1:11434/api/ps' -TimeoutSec 5).models | Where-Object name -eq $model
if (-not $loaded) { throw "Load $model first: scripts/start_local_model.ps1 -Context 4096" }
$cases = Join-Path $Base 'eval/golden/cases.jsonl'
if ((Get-FileHash -Algorithm SHA256 $cases).Hash -ne (Get-FileHash -Algorithm SHA256 (Join-Path $project 'eval/golden/heldout-v2.jsonl')).Hash) {
    throw "The base worktree's cases.jsonl must be a copy of eval/golden/heldout-v2.jsonl."
}
$reports = Join-Path $project $ReportsDirectory
New-Item -ItemType Directory -Force $reports | Out-Null
$env:PYTHONPATH = Join-Path $Base 'src'
$env:EAI_DOTENV = Join-Path $reports 'no-dotenv'
$env:EAI_LLM_PROVIDER = 'ollama'
$env:EAI_LLM_MODEL = $model
$env:EAI_LLM_CONTEXT_WINDOW = '8192'
$env:OLLAMA_BASE_URL = 'http://127.0.0.1:11434/v1'
$env:EAI_GOLDEN_REPORTS = $reports
$env:HF_HUB_OFFLINE = '1'
$env:PYTHONUTF8 = '1'
@{ model = $model; digest = $loaded.digest; server_context = $loaded.context_length; code = 'fa4a719'
   index = 'data/index-pre-fields' } | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $reports 'model.json')
$python = Join-Path $project '.venv/Scripts/python.exe'
Push-Location $Base
try {
    foreach ($number in ($Runs -split ',' | ForEach-Object { [int]$_.Trim() })) {
        & $python -m eai.cli golden run --arm c2 --split heldout --run $number --final
        if ($LASTEXITCODE) { throw "Evaluation command failed (exit $LASTEXITCODE): run $number" }
    }
}
finally {
    Pop-Location
}
