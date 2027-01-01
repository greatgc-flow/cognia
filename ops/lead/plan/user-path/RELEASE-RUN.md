# Windows install and upgrade release checks

Use `<private work parent>`, an existing private internal NTFS parent with at least 8 GiB free. Keep it outside the user profile, checkout, wheelhouse and other protected locations. Only the running user and trusted Windows system principals may have access beyond the runner's ACL limits. The ACL seen by the account that runs the checks is what matters. Each booked invocation creates a fresh child containing synthetic fixtures and evidence.

Release checks require ASCII-only work, repository and interpreter paths.

Run the runner self-tests and all five startup rehearsals at the start of each booking, inside the shared lock, under the same account and with the same paths and Python selection as the booked checks. Use the R6 block of the release runbook (`release-1/runbook/RUNBOOK.md` in the lead package). Ask the owner for this external input and use Python 3.13 or later for its tests. Exit 0 means startup passed and the rehearsal root was removed. Any other exit lists the failures and blocks the booking. The rehearsal archives local Git objects, creates venvs and requires successful offline seeding of bundled pip. It exercises the seeded pip entry point, activation, working directories, PATH and package source configuration. The online rehearsal binds a loopback listener that rejects every connection. Cognia installation, dependency resolution and wheel compatibility are booked checks. `install-receipt.json`, which gates the upgrades, is written only by a booked 3.13 install that exits 0 online through the launcher; it names that install's environment, so keep that run folder while a later check may use it. Allow about a minute per rehearsal plus cleanup time if a child stalls.

The rehearsals verify the inherited profile ACL and the selected Python's SQLite FTS5 support. Run the 3.13 install rehearsal and booked install from a Windows console so WebUI shutdown can use Ctrl+Break. The rehearsal probes an OS-assigned loopback port and checks which `nvidia-smi.exe` Windows resolves in the WebUI launch environment. The stand-in in the private server working directory must win. The booked W00 repeats that check and records the first executable in the evidence.

~~~powershell
$Repo = '<absolute Cognia checkout>'
$Candidate = '<full frozen candidate commit>'
$Work = '<private work parent>'
$Runner = '<runner-folder>\user_path.py'
$Py312 = '<absolute 3.12 python.exe>'
$Py314 = '<absolute 3.14 python.exe>'
$Common = @('--repo', $Repo, '--candidate', $Candidate, '--work', $Work)
py --list-paths
py -3.13 -I -B $Runner --help
~~~

During the booked slot, use the same PowerShell variables and approved PyPI access. A repeat sets `$Again` to the minors that still lack a record meeting the runbook's Pass lines, and names the saved record of each one it leaves out. The upgrades start only when every minor, run now or kept, has an evidence folder that passes the check in the block.

~~~powershell
$Kept = ''                  # a repeat: this candidate's passing 3.13 install-receipt.json
$Again = @('3.12', '3.14')  # a repeat: only the minors without a passing record
$Saved = @{}                # a repeat: for '3.12' or '3.14' left out, its passing run's evidence folder
$Exits = [ordered]@{}
$Records = @{}               # each minor's evidence folder: of the run made here, else the saved one
foreach ($Minor in @('3.12', '3.14') | Where-Object { $_ -notin $Again }) { $Records[$Minor] = $Saved[$Minor] }
if ($Kept) { $Records['3.13'] = Split-Path -Parent $Kept }
foreach ($Minor in @(if (-not $Kept) { '3.13' }) + $Again) {
    $Prior = @(Get-ChildItem -LiteralPath $Work -Directory -Filter 'release-install-*').FullName
    $Python = @(if ($Minor -ne '3.13') { '--python', @{ '3.12' = $Py312; '3.14' = $Py314 }[$Minor] })
    py -3.13 -I -B $Runner --release-phase install --minor $Minor @Python @Common
    $Exits[$Minor] = $LASTEXITCODE
    $New = @(Get-ChildItem -LiteralPath $Work -Directory -Filter 'release-install-*' |
        Where-Object { $_.FullName -notin $Prior })
    $Records[$Minor] = if ($New.Count -eq 1) { Join-Path $New[0].FullName 'evidence' }
}
$Found = if ($Kept) { $Kept } elseif ($Records['3.13']) { Join-Path $Records['3.13'] 'install-receipt.json' }
$Receipt = @($Found | Where-Object { $_ -and (Test-Path -LiteralPath $_ -PathType Leaf) } |
    Where-Object {
        $Row = Get-Content -Raw -LiteralPath $_ | ConvertFrom-Json
        $Row.status -eq 'pass' -and $Row.minor -eq '3.13' -and $Row.candidate -eq $Candidate -and $Row.readme_launcher
    })
# One check for all three minors: an online pass for this candidate and minor, each row the runner schedules
# exactly once and passed (clean-up rows included), not_in_scope only for its external-drive rows.
$Check = @'
import json, sys
from pathlib import Path
from types import SimpleNamespace

runner, candidate, records = sys.argv[1], sys.argv[2], sys.argv[3:]
sys.path.insert(0, runner)
import release_checks, release_runner

def scheduled(minor):
    # The runner's own schedule of an install, collected without running a check.
    ids = []
    run = SimpleNamespace(args=SimpleNamespace(candidate=candidate, minor=minor), work=Path(), repo=None,
                          recipes=set(), web=None, mcp=None, row=lambda id_, *_, **__: ids.append(id_))
    release_runner.startup_rows(run, None)
    release_checks.fresh_install(run)
    rows = [(id_, 'pass') for id_ in ids + ['PROCESS', 'BOUNDARY']]
    return sorted(rows + [(id_, 'not_in_scope') for id_ in release_runner.OUTSIDE_SCOPE])

def met(minor, folder):
    expected = scheduled(minor)
    try:
        head = (Path(folder) / 'summary.txt').read_text(encoding='utf-8').splitlines()
        with open(Path(folder) / 'results.jsonl', encoding='utf-8') as lines:
            rows = [json.loads(line) for line in lines]
        return (bool(folder) and head[0] == f'PASS install {minor} (exit 0)'
                and head[1].startswith(f'Candidate {candidate}. ')
                and all(row['candidate'] == candidate for row in rows)
                and sorted((row['id'], row['status']) for row in rows) == expected)
    except Exception:
        return False

unmet = [minor for minor, _, folder in (record.partition('=') for record in records) if not met(minor, folder)]
sys.exit(f'no qualifying record for: {unmet}' if unmet else 0)
'@
py -3.13 -I -B -c $Check (Split-Path -Parent $Runner) $Candidate "3.13=$($Records['3.13'])" "3.12=$($Records['3.12'])" "3.14=$($Records['3.14'])"
$Qualified = $LASTEXITCODE -eq 0
if (-not @($Exits.Values | Where-Object { $_ -ne 0 }).Count -and $Receipt.Count -eq 1 -and $Qualified) {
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

Startup proofs run one after another inside the shared lock, from admission until each rehearsal root is removed. A busy or denied lock starts nothing: wait for admission with the lock's own `PL_WAIT` budget, and do not lengthen a runner time limit or repeat a failed rehearsal off the lock. For booked checks, 3.12 and 3.14 installs may overlap because they skip WebUI and MCP. Upgrades start only after every install run has exited 0, the matching frozen-candidate 3.13 receipt exists and all three minors pass the evidence check; the two upgrades may overlap each other. These runs use separate roots, profiles, jobs, caches and bound proxy ports. Keep the checkout, Git metadata, Python registrations, ACLs and any wheelhouse stable until all invocations finish.

Run the booked 3.13 install by itself. Its WebUI releases the selected port before the server binds, so another listener could take that port or confuse shutdown verification. Overlap can be reconsidered when the WebUI owns its OS-assigned port through startup and shutdown.

Qualify any overlap under load before using it for a booking. Budget aggregate peak disk usage, including retained evidence, and account for shared CPU, disk and download throughput. Keep the 40-second cleanup reserve and stay within the measured budget and command and phase deadlines. Venv creation and pip builds have 300-second caps, and other commands generally have 60 seconds. Install has 15 minutes and upgrade has 18. Serial estimates are 1–5 minutes per alternate-minor install, 4–8 minutes for the 3.13 install, and 5–10 minutes per upgrade. An additional same-version case can bring the 7 → 7 upgrade near its phase limit.

For an independently authorized offline repeat, add `--wheelhouse <absolute qualified wheelhouse>` to the rehearsal and booked invocation. Supply prepared build and dependency wheels. The rehearsal checks the local wheel source and pip settings. Wheel compatibility and completeness are resolved during the booked install. Each repeat gets fresh work and cache. The summary labels offline repeats, and the online 3.13 result supplies the upgrade receipt.

Each invocation prints its evidence path. Read `<work>\release-<phase>-<id>\evidence\summary.txt` beside `results.jsonl`, raw command logs and pip reports. Exit 0 means all scheduled requirements passed, 1 means a completed check failed or cleanup failed, 2 means incomplete, and 3 means admission refused. An unqualified parent produces a console refusal. The result includes external-drive plan rows as `not_in_scope`. Keep original logs locally and share an audited copy with redacted host paths and volume identifiers. For archived evidence from work roots removed in the 2027-01-01 clean-up, use the lead package archive `_pkg/archive/maint-20270101.zip`.

At the end of the release run, after all booked checks have used their receipts, archive only `evidence/` and remove the run’s own work root.

## Replacement wording for PLAN.md step 2

In the slot, under the shared lock, run `--start-only` for the three install selections and both upgrade baselines (runbook R6). For uv-registered Python 3.12 and 3.14, pass `--minor` and the absolute registered executable via `--python` to record the tested interpreter separately from launcher evidence. Run the 3.13 README case through the launcher.
