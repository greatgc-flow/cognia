# Windows install and upgrade release checks

Use `<private work parent>`, an existing private internal NTFS parent with at least 8 GiB free. Keep it outside the user profile, checkout, wheelhouse and other protected locations. Only the running user and trusted Windows system principals may have access beyond the runner's ACL limits. The ACL seen by the account that runs the checks is what matters. Each booked invocation creates a fresh child containing synthetic fixtures and evidence.

Release checks require ASCII-only work, repository and interpreter paths.

Run all five startup rehearsals before each booking, under the same account and with the same paths and Python selection planned for the slot. Exit 0 means startup passed and the rehearsal root was removed. Any other exit lists the failures and blocks the booking. The rehearsal archives local Git objects, creates venvs and requires successful offline seeding of bundled pip. It exercises the seeded pip entry point, activation, working directories, PATH and package source configuration. The online rehearsal binds a loopback listener that rejects every connection. Cognia installation, dependency resolution and wheel compatibility are booked checks. Only the completed online 3.13 install writes the upgrade gate receipt. Allow about a minute per rehearsal plus cleanup time if a child stalls.

The rehearsals verify the inherited profile ACL and the selected Python's SQLite FTS5 support. Run the 3.13 install rehearsal and booked install from a Windows console so WebUI shutdown can use Ctrl+Break. The rehearsal probes an OS-assigned loopback port and checks which `nvidia-smi.exe` Windows resolves in the WebUI launch environment. The stand-in in the private server working directory must win. The booked W00 repeats that check and records the first executable in the evidence.

~~~powershell
$Repo = '<absolute Cognia checkout>'
$Candidate = '<full frozen candidate commit>'
$Work = '<private work parent>'
$Runner = '<runner-folder>\user_path.py'
$Py312 = '<absolute 3.12 python.exe>'
$Py314 = '<absolute 3.14 python.exe>'
$Common = @('--repo', $Repo, '--candidate', $Candidate, '--work', $Work)
py -0p
py -3.13 -I -B $Runner --help
py -3.13 -I -B (Join-Path (Split-Path $Runner) 'test_release_runner.py')
if ($LASTEXITCODE -ne 0) { throw 'Release self-tests failed' }
$Starts = [ordered]@{}
py -3.13 -I -B $Runner --start-only --release-phase install --minor 3.13 @Common
$Starts['3.13'] = $LASTEXITCODE
py -3.13 -I -B $Runner --start-only --release-phase install --minor 3.12 --python $Py312 @Common
$Starts['3.12'] = $LASTEXITCODE
py -3.13 -I -B $Runner --start-only --release-phase install --minor 3.14 --python $Py314 @Common
$Starts['3.14'] = $LASTEXITCODE
py -3.13 -I -B $Runner --start-only --release-phase upgrade --baseline 6ed7e60 @Common
$Starts['7 to 7'] = $LASTEXITCODE
py -3.13 -I -B $Runner --start-only --release-phase upgrade --baseline acc0569 @Common
$Starts['6 to 7'] = $LASTEXITCODE
$Starts
if (@($Starts.Values | Where-Object { $_ -ne 0 }).Count) { throw 'Release startup rehearsal failed' }
~~~

During the booked slot, use the same PowerShell variables and approved PyPI access.

~~~powershell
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

Keep startup rehearsals outside the booked slot. Rehearsals may overlap each other and other read-only checkout work. For booked checks, 3.12 and 3.14 installs may overlap because they skip WebUI and MCP. Once the online 3.13 install has exited 0 and written the matching frozen-candidate receipt, either or both upgrades may overlap the alternate-minor installs and each other. These runs use separate roots, profiles, jobs, caches and bound proxy ports. Keep the checkout, Git metadata, Python registrations, ACLs and any wheelhouse stable until all invocations finish.

Run the booked 3.13 install by itself. Its WebUI releases the selected port before the server binds, so another listener could take that port or confuse shutdown verification. Overlap can be reconsidered when the WebUI owns its OS-assigned port through startup and shutdown.

Qualify any overlap under load before using it for a booking. Budget aggregate peak disk usage, including retained evidence, and account for shared CPU, disk and download throughput. Keep the 40-second cleanup reserve and stay within the measured budget and command and phase deadlines. Venv creation and pip builds have 300-second caps, and other commands generally have 60 seconds. Install has 15 minutes and upgrade has 18. Serial estimates are 1–5 minutes per alternate-minor install, 4–8 minutes for the 3.13 install, and 5–10 minutes per upgrade. An additional same-version case can bring the 7 → 7 upgrade near its phase limit.

For an independently authorized offline repeat, add `--wheelhouse <absolute qualified wheelhouse>` to the rehearsal and booked invocation. Supply prepared build and dependency wheels. The rehearsal checks the local wheel source and pip settings. Wheel compatibility and completeness are resolved during the booked install. Each repeat gets fresh work and cache. The summary labels offline repeats, and the online 3.13 result supplies the upgrade receipt.

Each invocation prints its evidence path. Read `<work>\release-<phase>-<id>\evidence\summary.txt` beside `results.jsonl`, raw command logs and pip reports. Exit 0 means all scheduled requirements passed, 1 means a completed check failed or cleanup failed, 2 means incomplete, and 3 means admission refused. An unqualified parent produces a console refusal. The result includes external-drive plan rows as `not_in_scope`. Keep original logs locally and share an audited copy with redacted host paths and volume identifiers.

## Replacement wording for PLAN.md step 2

Before the slot, run `--start-only` for the three install selections and both upgrade baselines. For uv-registered Python 3.12 and 3.14, pass `--minor` and the absolute registered executable via `--python` to record the tested interpreter separately from launcher evidence. Run the 3.13 README case through the launcher.
