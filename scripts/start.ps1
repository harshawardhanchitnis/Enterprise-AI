# Start Enterprise AI Assistant from this folder: one command for the API, the web app and everything they need.
#
#   powershell -ExecutionPolicy Bypass -File scripts\start.ps1          # prepare what is missing, start both, open the browser
#   ... -File scripts\start.ps1 -Restart                                # first stop whatever already listens on ports 8000 and 5173
#   ... -File scripts\start.ps1 -PrepareOnly                            # only check and prepare (the VS Code task uses this)
#
# In VS Code press Ctrl+Shift+B (task "Start Enterprise AI") instead: the API and the web app get a terminal each.
# Everything this script prepares is done only when missing, so later starts take seconds.
param(
    [switch]$Restart,
    [switch]$PrepareOnly,
    [switch]$NoBrowser
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
$python = Join-Path $root '.venv\Scripts\python.exe'
$eai = Join-Path $root '.venv\Scripts\eai.exe'

function Step($text) { Write-Host "==> $text" -ForegroundColor Cyan }
function Note($text) { Write-Host "    $text" -ForegroundColor DarkGray }

function Owner-Of([int]$port) {
    $conn = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $conn) { return $null }
    $proc = Get-CimInstance Win32_Process -Filter "ProcessId=$($conn.OwningProcess)" -ErrorAction SilentlyContinue
    [pscustomobject]@{ Port = $port; Id = $conn.OwningProcess; CommandLine = "$($proc.CommandLine)" }
}

# 1. Nothing else may hold the ports: another copy of the project there gives old pages and 500 errors.
Step 'Checking ports 8000 (API) and 5173 (web app)'
$owners = @(8000, 5173 | ForEach-Object { Owner-Of $_ } | Where-Object { $_ })
foreach ($o in $owners) {
    $ours = $o.CommandLine -like "*$root*"
    if ($Restart) {
        Note "Stopping process $($o.Id) on port $($o.Port)"
        Stop-Process -Id $o.Id -Force
    } elseif ($ours) {
        Note "Port $($o.Port) is already served from this folder (process $($o.Id))."
    } else {
        Write-Host ""
        Write-Host "Port $($o.Port) is used by another program:" -ForegroundColor Yellow
        Write-Host "    $($o.CommandLine)" -ForegroundColor Yellow
        Write-Host "That is not this project folder ($root)." -ForegroundColor Yellow
        Write-Host "Close it, or run this script again with -Restart to stop it." -ForegroundColor Yellow
        exit 1
    }
}
if ($Restart -and $owners.Count) { Start-Sleep -Seconds 2 }

# 2. Python environment and package.
if (-not (Test-Path $python)) {
    Step 'Creating the Python environment (.venv)'
    python -m venv .venv
}
if (-not (Test-Path $eai)) {
    Step 'Installing the project (a few minutes, first time only)'
    & $python -m pip install --upgrade pip | Out-Null
    & $python -m pip install -e '.[ml,powerbi,dev]'
}

# 3. Keys: each teammate's own free keys in .env (never committed).
if (-not (Test-Path '.env')) {
    Copy-Item '.env.example' '.env'
    Write-Host ""
    Write-Host "Created .env from .env.example. Add your own FREE OpenRouter or Gemini key to it, then run this again." -ForegroundColor Yellow
    Write-Host "Without a key the app still runs: pick the local Ollama model, or answers are extracts." -ForegroundColor Yellow
}

# 4. Data: public projects, sample databases, the index, and sign-in users.
if (-not (Test-Path 'data\repos\fetched.json')) {
    Step 'Fetching the public source projects (about 30 seconds)'
    & $python scripts\fetch_demo_estate.py
}
if (-not (Test-Path 'data\sandbox\wideworldimporters.db')) {
    Step 'Installing the sample databases'
    & $python scripts\install_datasets.py
}
if (-not (Test-Path 'data\index\manifest.json')) {
    Step 'Building the search index (about 3 minutes, first time only)'
    & $eai ingest
}
if (-not (Test-Path 'data\users.db')) {
    Step 'Creating the demo sign-in users'
    & $eai users seed-demo
}

# 5. Web app packages.
if (-not (Test-Path 'apps\web\node_modules')) {
    Step 'Installing the web app packages (first time only)'
    Push-Location apps\web
    npm ci --no-audit --no-fund
    Pop-Location
}

if ($PrepareOnly) { Step 'Ready'; exit 0 }

# 6. Start both in their own windows, wait for the API, open the browser.
$apiUp = Owner-Of 8000
$webUp = Owner-Of 5173
if (-not $apiUp) {
    Step 'Starting the API on http://127.0.0.1:8000'
    Start-Process powershell -ArgumentList '-NoExit', '-Command', "Set-Location '$root'; `$host.UI.RawUI.WindowTitle = 'Enterprise AI API'; & '$eai' serve"
}
if (-not $webUp) {
    Step 'Starting the web app on http://localhost:5173'
    Start-Process powershell -ArgumentList '-NoExit', '-Command', "Set-Location '$root\apps\web'; `$host.UI.RawUI.WindowTitle = 'Enterprise AI web'; npm run dev"
}
Step 'Waiting for the API to answer'
$deadline = (Get-Date).AddMinutes(3)
do {
    Start-Sleep -Seconds 2
    try { $ok = (Invoke-RestMethod 'http://127.0.0.1:8000/api/health' -TimeoutSec 3).status -eq 'ok' } catch { $ok = $false }
} until ($ok -or (Get-Date) -gt $deadline)
if (-not $ok) { Write-Host 'The API did not start: read the "Enterprise AI API" window.' -ForegroundColor Red; exit 1 }
Step 'Enterprise AI Assistant is running: http://localhost:5173'
Note 'Sign-in passwords for the demo users are in data\demo-users.txt, or use Create account.'
Note 'To stop: close the two windows (or press Ctrl+C in them).'
if (-not $NoBrowser) { Start-Sleep -Seconds 4; Start-Process 'http://localhost:5173' }
