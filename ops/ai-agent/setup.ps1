<#
setup.ps1 - (re)build the AI_Agent environment: Hermes agent (Telegram gateway) + local llama-server,
both run inside the Engram env via _env.cmd. Idempotent: every step skips what is already in place.
Guide: cognia docs/AI-AGENT-ENV.md.

  pwsh -NoProfile -File ops\ai-agent\setup.ps1 [-Root D:\AI_Agent] [-EngramRoot D:\Engram2]
       [-KeysEnv D:\Engram2\workspace\Keys\telegram.env] [-MigrateFrom <old HERMES_HOME>]
       [-SkipModel] [-Autostart] [-Start]
#>
param(
    [string]$Root = 'D:\AI_Agent',
    [string]$EngramRoot = 'D:\Engram2',
    [string]$KeysEnv = 'D:\Engram2\workspace\Keys\telegram.env',
    [string]$MigrateFrom = '',
    [string]$InstallerUrl = 'https://hermes-agent.nousresearch.com/install.ps1',
    [switch]$SkipModel,
    [switch]$Autostart,
    [switch]$Start
)
$ErrorActionPreference = 'Stop'
$src = $PSScriptRoot
$Root = $Root.TrimEnd('\')
function Step([string]$m) { Write-Host "== $m" }
if (-not (Test-Path "$EngramRoot\_sys\env\python\python.exe")) { throw "Engram not found at $EngramRoot (install Engram first)" }

Step 'files'
New-Item -ItemType Directory -Force $Root, "$Root\localai", "$Root\hermes" | Out-Null
foreach ($f in 'engram_env.py', 'ai_agent.env.json', '_env.cmd', 'agent.cmd', 'localai.cmd', 'hermes.cmd') {
    $t = Get-Content "$src\$f" -Raw
    if ($f -like '*.cmd') { $t = $t.Replace('D:\Engram2', $EngramRoot) -replace "(?<!`r)`n", "`r`n" }
    [IO.File]::WriteAllText("$Root\$f", $t)
}
foreach ($f in 'llm-serve.ps1', 'llm-profiles.json', 'assets.json') { Copy-Item "$src\localai\$f" "$Root\localai\$f" -Force }

if (-not $SkipModel) {
    Step 'localai assets'
    foreach ($a in (Get-Content "$Root\localai\assets.json" -Raw | ConvertFrom-Json).files) {
        $dest = Join-Path "$Root\localai" $a.dest
        $done = $a.creates -and (Test-Path (Join-Path "$Root\localai" $a.creates))
        if (-not $done -and -not (Test-Path $dest)) {
            New-Item -ItemType Directory -Force (Split-Path $dest) | Out-Null
            & curl.exe -sSfL -C - --retry 5 -o "$dest.part" $a.url
            if ($LASTEXITCODE) { throw "download failed: $($a.url)" }
            $h = (Get-FileHash "$dest.part" -Algorithm SHA256).Hash.ToLower()
            if ($h -ne $a.sha256) { throw "SHA_BAD $($a.dest) $h" }
            Move-Item "$dest.part" $dest -Force
            Write-Host "SHA_OK $($a.dest)"
        }
        if ($a.unzip_to -and -not $done) { Expand-Archive $dest (Join-Path "$Root\localai" $a.unzip_to) -Force; Write-Host "UNZIPPED $($a.dest)" }
    }
}

Step 'hermes install'
$hx = "$Root\hermes\bin\hermes.exe"
if (-not (Test-Path $hx)) {
    $inst = Join-Path ([IO.Path]::GetTempPath()) 'hermes-install.ps1'
    Invoke-WebRequest $InstallerUrl -OutFile $inst -UseBasicParsing
    & pwsh -NoProfile -ExecutionPolicy Bypass -File $inst -HermesHome "$Root\hermes" -InstallDir "$Root\hermes\hermes-agent" -NonInteractive -NoGatewayService
    if ($LASTEXITCODE) { throw 'hermes install failed' }
}
# The installer prepends hermes\bin to the user PATH, but the bare exe falls back to %LOCALAPPDATA%\hermes
# without HERMES_HOME; the wrappers (hermes.cmd / agent.cmd) are the only entry points.
$u = [Environment]::GetEnvironmentVariable('Path', 'User')
$parts = $u -split ';'
$keep = $parts | Where-Object { $_.TrimEnd('\') -ne "$Root\hermes\bin" }
if (@($keep).Count -lt $parts.Count) { [Environment]::SetEnvironmentVariable('Path', ($keep -join ';'), 'User'); Write-Host 'USER_PATH removed hermes\bin' }

Step 'hermes config'
$cfg = Get-Content "$src\hermes\config.local.json" -Raw | ConvertFrom-Json
foreach ($p in $cfg.set.PSObject.Properties) {
    & "$Root\hermes.cmd" config set $p.Name $p.Value | Out-Null
    if ($LASTEXITCODE) { throw "hermes config set $($p.Name) failed" }
}
$yaml = "$Root\hermes\config.yaml"
$add = Get-Content (Join-Path $src $cfg.append_yaml) -Raw
$firstKey = ([regex]::Match($add, '(?m)^[a-z_]+:')).Value
if (-not (Select-String -Path $yaml -Pattern "^$([regex]::Escape($firstKey))" -Quiet)) {
    Add-Content $yaml ("`r`n" + ($add -replace "(?<!`r)`n", "`r`n")); Write-Host "CONFIG appended $firstKey"
} elseif (-not (Select-String -Path $yaml -Pattern 'qwen-local:' -Quiet)) { Write-Warning "$yaml already has $firstKey without qwen-local; merge $($cfg.append_yaml) by hand" }

Step 'hermes owner files'
# The repo copy is the source of truth for owner files (SOUL.md, skills/*); a differing live copy is backed up first.
$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$owned = @(Get-Item "$src\hermes\SOUL.md") + @(Get-ChildItem "$src\hermes\skills" -Recurse -File)
foreach ($f in $owned) {
    $rel = $f.FullName.Substring("$src\hermes\".Length); $dst = "$Root\hermes\$rel"
    if ((Test-Path $dst) -and (Get-FileHash $dst).Hash -eq (Get-FileHash $f.FullName).Hash) { continue }
    if (Test-Path $dst) { $bk = "$Root\hermes\backups\$stamp\$rel"; New-Item -ItemType Directory -Force (Split-Path $bk) | Out-Null; Copy-Item $dst $bk }
    New-Item -ItemType Directory -Force (Split-Path $dst) | Out-Null; Copy-Item $f.FullName $dst -Force; Write-Host "OWNER_FILE $rel"
}
if ($MigrateFrom -and (Test-Path "$MigrateFrom\memories")) {
    New-Item -ItemType Directory -Force "$Root\hermes\memories" | Out-Null
    Get-ChildItem "$MigrateFrom\memories" -File -Filter *.md | Where-Object { -not (Test-Path "$Root\hermes\memories\$($_.Name)") } |
        ForEach-Object { Copy-Item $_.FullName "$Root\hermes\memories\"; Write-Host "memory $($_.Name) migrated" }
}

Step 'hermes .env (Telegram)'
if (Test-Path $KeysEnv) {
    $keys = @{}; Get-Content $KeysEnv | Where-Object { $_ -match '^([A-Z_]+)=(.*)$' } | ForEach-Object { $keys[$Matches[1]] = $Matches[2].Trim() }
    $envFile = "$Root\hermes\.env"
    $lines = @(if (Test-Path $envFile) { Get-Content $envFile }); $changed = $false
    foreach ($p in $cfg.env_from_keys.PSObject.Properties) {
        if ($lines -match "^$($p.Name)=\S") { continue }
        if (-not $keys[$p.Value]) { Write-Warning "$KeysEnv has no $($p.Value)"; continue }
        $lines = @($lines | Where-Object { $_ -notmatch "^$($p.Name)=" }) + "$($p.Name)=$($keys[$p.Value])"
        Write-Host "ENV set $($p.Name)"; $changed = $true
    }
    if ($changed) { Set-Content $envFile $lines }
} else { Write-Warning "no key file ${KeysEnv}: Telegram stays unconfigured (hermes.cmd gateway setup)" }

if ($Autostart) {
    Step 'autostart'
    $vbs = Join-Path ([Environment]::GetFolderPath('Startup')) 'AI_Agent_Gateway.vbs'
    Set-Content $vbs @("' AI_Agent gateway autostart (Engram env): runs $Root\agent.cmd start hidden.",
        "CreateObject(`"WScript.Shell`").Run `"cmd /c `"`"$Root\agent.cmd`"`" start`", 0, False")
    Write-Host "LOGIN_ITEM $vbs"
}

if ($Start) {
    Step 'start'
    & cmd /c "`"$Root\localai.cmd`" start"
    & cmd /c "`"$Root\agent.cmd`" start"
}
Write-Host "SETUP_OK $Root"
