param(
    [ValidateSet('E1', 'E2', 'E4')]
    [string[]]$Experiments = @('E1', 'E2', 'E4'),
    [string]$ReportsDirectory = 'eval/reports/qwen35'
)

$ErrorActionPreference = 'Stop'
$project = Split-Path -Parent $PSScriptRoot
Push-Location $project
try {
    $model = 'qwen3.5:9b'
    $models = (Invoke-RestMethod 'http://127.0.0.1:11434/api/tags' -TimeoutSec 5).models
    $installed = $models | Where-Object name -eq $model
    if (-not $installed) { throw "Pull $model into the local Ollama server first." }

    $reports = [IO.Path]::GetFullPath($ReportsDirectory, $project)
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
    @{ model = $model; digest = $installed.digest; context = 8192 } | ConvertTo-Json | Set-Content -LiteralPath $manifestPath

    $eai = Join-Path $project '.venv/Scripts/eai.exe'
    function Invoke-EvaluationCommand {
        & $eai @args
        if ($LASTEXITCODE) { throw "Evaluation command failed (exit $LASTEXITCODE): $args" }
    }

    if ('E2' -in $Experiments) {
        foreach ($number in 1..3) {
            $repeat = Join-Path $reports "redteam/run$number.json"
            $done = (Test-Path -LiteralPath $repeat) -and -not @((Get-Content -Raw -LiteralPath $repeat | ConvertFrom-Json).runs |
                ForEach-Object { $_.results + $_.benign } | Where-Object error).Count
            if (-not $done) { Invoke-EvaluationCommand redteam --profiles 'off,on' --evaluation-run $number }
        }
        Invoke-EvaluationCommand golden report --experiment E2 --split heldout
    }
    if ('E4' -in $Experiments) {
        foreach ($number in 1..3) {
            Invoke-EvaluationCommand golden run --arm c2 --split heldout --run $number --kinds impact --final
            Invoke-EvaluationCommand golden run --arm c2_no_graph --split heldout --run $number --kinds impact --final
        }
        Invoke-EvaluationCommand golden report --experiment E4 --split heldout
    }
    if ('E1' -in $Experiments) {
        foreach ($number in 1..3) {
            foreach ($arm in 'c0', 'c1', 'c2') {
                Invoke-EvaluationCommand golden run --arm $arm --split heldout --run $number --final
            }
        }
        Invoke-EvaluationCommand golden report --experiment E1 --split heldout
    }
}
finally {
    Pop-Location
}
