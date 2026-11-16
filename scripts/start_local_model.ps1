# Starts the local evaluation model server (Ollama) the way the accuracy runs need it:
# - a 16,384-token context (Ollama's own default on an 8 GB GPU is 4,096, which cut long prompts and replies);
# - a small GPU memory margin, so all 33 layers of qwen3.5:9b stay on the GPU next to other apps.
# Then loads the model once and prints its context and how much of it is on the GPU.
param(
    [string]$Ollama = 'D:\Projects\Ollama Local\v0.40.16\ollama.exe',
    [string]$Models = 'D:\Projects\Ollama Local\models',
    [int]$Context = 16384,
    [int]$GpuMarginMiB = 300
)

$ErrorActionPreference = 'Stop'
Get-Process ollama, llama-server -ErrorAction SilentlyContinue | Stop-Process -Force -Confirm:$false
Start-Sleep -Seconds 2
$env:OLLAMA_CONTEXT_LENGTH = "$Context"
$env:LLAMA_ARG_FIT_TARGET = "$GpuMarginMiB"
$env:OLLAMA_MODELS = $Models
$env:OLLAMA_KEEP_ALIVE = '60m'  # stay loaded between evaluation steps (the default unloads after 5 idle minutes)
$log = Join-Path $env:TEMP 'ollama-serve.log'
Start-Process -FilePath $Ollama -ArgumentList 'serve' -WindowStyle Hidden -RedirectStandardError $log `
    -RedirectStandardOutput (Join-Path $env:TEMP 'ollama-serve.out.log')
Start-Sleep -Seconds 6
$body = '{"model":"qwen3.5:9b","prompt":"Say OK.","stream":false,"think":false,"options":{"num_predict":5}}'
Invoke-RestMethod 'http://127.0.0.1:11434/api/generate' -Method Post -Body $body -ContentType 'application/json' -TimeoutSec 300 | Out-Null
(Invoke-RestMethod 'http://127.0.0.1:11434/api/ps').models | Select-Object name, context_length, size, size_vram | Format-List
