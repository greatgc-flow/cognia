# llm-serve.ps1 [-Profile MODEL] [-Stop] (2026-12-21): start an on-demand llama-server from llm-profiles.json, or stop it.
# Exit 0 = healthy (already running or started), 3 = GPU0 busy (not enough free VRAM), 1 = failed to start.
# GPU0 hand-off for other GPU jobs (Cognia live tests): -Yield stops the server and remembers it was running; -Resume restarts it only if a -Yield stopped it.
param([string]$Profile = "", [switch]$Stop, [switch]$Yield, [switch]$Resume, [switch]$Status, [int]$TimeoutSec = 600)
$ErrorActionPreference = "Stop"
$root = $PSScriptRoot
$sel = "$root/../selection.json"  # written by ai.py; default profile = the selected model
if (-not $Profile) { $Profile = if (Test-Path $sel) { (Get-Content $sel -Raw | ConvertFrom-Json).model } else { "qwen4" } }
$p = (Get-Content "$root/llm-profiles.json" -Raw | ConvertFrom-Json).$Profile
if (-not $p) { Write-Error "unknown profile $Profile"; exit 1 }
foreach ($k in "server", "model") { if (-not [IO.Path]::IsPathRooted($p.$k)) { $p.$k = Join-Path $root $p.$k } }  # profile paths are relative to this folder (relocatable)
$url = "http://127.0.0.1:$($p.port)"
$pidFile = "$root/runtime/logs/llm-$Profile.pid"
$yieldFile = "$root/runtime/logs/llm-$Profile.yielded"
if ($Status) { try { $null = Invoke-RestMethod "$url/health" -TimeoutSec 5; "UP $Profile $url"; exit 0 } catch { "DOWN $Profile $url"; exit 1 } }
function Send-Notice([string]$text) {
    # Optional owner notice via Telegram Bot API (no LLM tokens). Key file: $env:LLM_NOTIFY_ENV or Keys/telegram.env.
    $kf = if ($env:LLM_NOTIFY_ENV) { $env:LLM_NOTIFY_ENV } else { "$root/../../Keys/telegram.env" }
    if (-not (Test-Path $kf)) { return }
    $kv = @{}; Get-Content $kf | Where-Object { $_ -match '^[A-Z_]+=' } | ForEach-Object { $k, $v = $_ -split '=', 2; $kv[$k] = $v }
    if (-not ($kv.TELEGRAM_BOT_TOKEN -and $kv.TELEGRAM_USER_ID)) { return }
    try { Invoke-RestMethod -Method Post -Uri "https://api.telegram.org/bot$($kv.TELEGRAM_BOT_TOKEN)/sendMessage" -Body @{ chat_id = $kv.TELEGRAM_USER_ID; text = $text } -TimeoutSec 10 | Out-Null } catch { }
}
function Test-Up { try { (Invoke-WebRequest "$url/health" -TimeoutSec 3 -UseBasicParsing).StatusCode -eq 200 } catch { $false } }

if ($Stop -or $Yield) {
    if (Test-Path $pidFile) {
        $id = [int](Get-Content $pidFile); Stop-Process -Id $id -ErrorAction SilentlyContinue; Remove-Item $pidFile
        if ($Yield) { Get-Date -Format s | Set-Content $yieldFile; Send-Notice "[Hermes] 로컬 모델 서버 잠시 내림 (GPU 테스트 중). 끝나면 자동으로 다시 켜고 알려드릴게요."; Start-Sleep 3 }  # let the driver release VRAM
        "STOPPED $Profile pid=$id"
    } else { "NOT_RUNNING $Profile" }
    exit 0
}
if ($Resume) {
    if (-not (Test-Path $yieldFile)) { "NO_RESUME $Profile (was not running before the yield)"; exit 0 }
    Remove-Item $yieldFile
    $resumed = $true
}
if (Test-Up) { "UP $Profile $url"; exit 0 }
$free = [int](nvidia-smi --query-gpu=memory.free --format=csv,noheader,nounits -i 0)
if ($free -lt $p.min_free_mib) { "GPU0_BUSY free=${free}MiB need=$($p.min_free_mib)MiB"; exit 3 }
$log = "$root/runtime/logs/llm-$Profile.log"
$cliArgs = @("-m", $p.model, "--alias", $p.alias, "--host", "127.0.0.1", "--port", "$($p.port)") + $p.args
$env:CUDA_VISIBLE_DEVICES = "0"
$proc = Start-Process -FilePath $p.server -ArgumentList $cliArgs -RedirectStandardError $log -RedirectStandardOutput "$log.out" -WindowStyle Hidden -PassThru
$proc.Id | Set-Content $pidFile
$deadline = (Get-Date).AddSeconds($TimeoutSec)
while ((Get-Date) -lt $deadline) {
    if (Test-Up) { if ($resumed) { Send-Notice "[Hermes] 로컬 모델 서버 다시 켬. 이제 다시 말 거셔도 돼요." }; "STARTED $Profile pid=$($proc.Id) $url"; exit 0 }
    if ($proc.HasExited) { "EXITED rc=$($proc.ExitCode); see $log"; Remove-Item $pidFile -ErrorAction SilentlyContinue; exit 1 }
    Start-Sleep 5
}
"TIMEOUT after ${TimeoutSec}s; see $log"; exit 1
