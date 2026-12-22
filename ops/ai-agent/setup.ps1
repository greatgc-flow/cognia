<#
setup.ps1 - copy this kit to a target folder and install the components there. Idempotent; a rerun applies kit changes.
  pwsh -NoProfile -File setup.ps1 [-Root <folder>] [-Components llm,hermes,openclaw] [-Autostart hermes]
-Root defaults to <Engram>\workspace\AI_Agent when ENGRAM_ROOT is set, else to this folder. Guide: cognia docs/AI-AGENT-ENV.md.
#>
param(
    [string]$Root = $(if ($env:ENGRAM_ROOT) { "$env:ENGRAM_ROOT\workspace\AI_Agent" } else { $PSScriptRoot }),
    [string[]]$Components = @('llm', 'hermes', 'openclaw'),
    [string[]]$Autostart = @()
)
$ErrorActionPreference = 'Stop'
$src = $PSScriptRoot
if ((New-Item -ItemType Directory -Force $Root).FullName.TrimEnd('\') -ne $src.TrimEnd('\')) {
    foreach ($f in Get-ChildItem $src -Recurse -File) {
        $rel = $f.FullName.Substring($src.Length + 1); $dst = Join-Path $Root $rel
        if ($rel -eq 'localai\llm-profiles.json' -and (Test-Path $dst)) { continue }  # the user's model list (ai.cmd model ...)
        New-Item -ItemType Directory -Force (Split-Path $dst) | Out-Null
        Copy-Item $f.FullName $dst -Force
    }
}
foreach ($c in $Components) { & "$Root\ai.cmd" install $c; if ($LASTEXITCODE) { throw "install $c failed" } }
if ($Autostart) { & "$Root\ai.cmd" autostart @Autostart }
& "$Root\ai.cmd" status
