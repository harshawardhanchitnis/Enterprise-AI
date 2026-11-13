# Runs signature challenge B's evaluation in batches of six cases, each batch to its own report, so an
# interrupted run keeps what it finished. Usage: powershell -File scripts/run_data_eval_batches.ps1 verified,team
param([string]$Runners = "verified,team")
$ErrorActionPreference = "Continue"
$runnerList = @($Runners -split "[,\s]+" | Where-Object { $_ })  # -File may hand a comma list over joined by spaces
Set-Location (Split-Path $PSScriptRoot -Parent)
$batches = @("B01,B02,B03,B04,B05,B06", "B07,B08,B09,B10,B11,B12", "B13,B14,B15,B16,B17,B18")
$dir = "eval/reports/data-batches"
New-Item -ItemType Directory -Force $dir | Out-Null
foreach ($runner in $runnerList) {
  for ($i = 0; $i -lt $batches.Count; $i++) {
    $out = "$dir/$runner-$($i + 1).json"
    if (Test-Path $out) { continue }  # finished earlier: keep it
    & .venv/Scripts/eai.exe data-eval --runner $runner --only $batches[$i] --out $out *>> "$dir/$runner.log"
  }
}
"done" | Out-File -Encoding utf8 "$dir/finished.txt"
