# Windows install and upgrade release checks

Use the booked slot with approved access to PyPI. Set an existing private internal NTFS parent with at least 8 GiB free. Each invocation creates one fresh child containing its synthetic fixtures and evidence. Start a stopped check again with the same parent to create a new child.

~~~powershell
$Repo = '<absolute Cognia checkout>'
$Candidate = '<full frozen candidate commit>'
$Work = '<work>'
$Runner = '<runner-folder>\user_path.py'
$Py312 = '<absolute 3.12 python.exe>'
$Py314 = '<absolute 3.14 python.exe>'
$Common = @('--repo', $Repo, '--candidate', $Candidate, '--work', $Work)
py -0p
py -3.13 -I -B $Runner --help
py -3.13 -I -B (Join-Path (Split-Path $Runner) 'test_release_runner.py')
if ($LASTEXITCODE -ne 0) { throw 'Release self-tests failed' }
$Prior = @(Get-ChildItem -LiteralPath $Work -Directory -Filter 'release-install-*').FullName
$Exits = [ordered]@{}
py -3.13 -I -B $Runner --release-phase install --minor 3.13 @Common
$Exits['3.13'] = $LASTEXITCODE
$Receipt = @(Get-ChildItem -LiteralPath $Work -Directory -Filter 'release-install-*' |
    Where-Object { $_.FullName -notin $Prior } |
    ForEach-Object { Join-Path $_.FullName 'evidence\install-receipt.json' } |
    Where-Object { Test-Path -LiteralPath $_ -PathType Leaf } |
    Where-Object {
        $Row = Get-Content -Raw -LiteralPath $_ | ConvertFrom-Json
        $Row.status -eq 'pass' -and $Row.minor -eq '3.13' -and $Row.candidate -eq $Candidate -and $Row.readme_launcher
    })
py -3.13 -I -B $Runner --release-phase install --minor 3.12 --python $Py312 @Common
$Exits['3.12'] = $LASTEXITCODE
py -3.13 -I -B $Runner --release-phase install --minor 3.14 --python $Py314 @Common
$Exits['3.14'] = $LASTEXITCODE
if ($Exits['3.13'] -eq 0 -and $Receipt.Count -eq 1) {
    py -3.13 -I -B $Runner --release-phase upgrade --baseline 6ed7e60 @Common
    $Exits['7 to 7'] = $LASTEXITCODE
    py -3.13 -I -B $Runner --release-phase upgrade --baseline acc0569 @Common
    $Exits['6 to 7'] = $LASTEXITCODE
} else {
    $Exits['7 to 7'] = 'not_run'
    $Exits['6 to 7'] = 'not_run'
}
$Exits
~~~

Run one build at a time. Allow 1–5 minutes per alternate-minor install, 4–8 minutes for the 3.13 install with history and interface checks, and 5–10 minutes per upgrade. A required additional same-version case can bring the 7 → 7 phase near its 18-minute limit. These are estimates. Install has a 15-minute limit, and each phase reserves 40 seconds for cleanup.

For an independently authorized offline repeat, add `--wheelhouse <absolute qualified wheelhouse>` to an invocation. Supply prepared build and dependency wheels. Each repeat gets fresh work and cache. The summary labels offline repeats, and the online 3.13 result supplies the upgrade receipt.

Each invocation prints its evidence path. Read `<work>\release-<phase>-<id>\evidence\summary.txt` beside `results.jsonl`, raw command logs and pip reports. Exit 0 means all scheduled requirements passed, 1 means a completed check failed or cleanup failed, 2 means incomplete, and 3 means admission refused. An unqualified parent produces a console refusal. The result includes external-drive plan rows as `not_in_scope`. Keep original logs locally and share an audited copy with redacted host paths and volume identifiers.

## Replacement wording for PLAN.md step 2

Inventory launchers and verify the private internal parent, available space, sanitized child environment and frozen oracles before the slot. For uv-registered Python 3.12 and 3.14, pass `--minor` and the absolute registered executable via `--python` to record the tested interpreter separately from launcher evidence. Run the 3.13 README case without an override.
