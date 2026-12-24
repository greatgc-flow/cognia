# env_check: workspace environment health check

## Restore and prove a clone

From the root of a clone that contains the lead mirror, with an empty target workspace
named `lead-workspace` in the parent directory, run:

```powershell
python -B ops/lead/tools/git_copy.py --restore ../lead-workspace/_pkg
```

The manifest restores the lead set under `_pkg` and the four base documents at the
workspace root. Existing files are reported and kept. The command creates
`_pkg/private/git_copy.roots` on first restore. The workspace, package and repository
roots refer to the target workspace, restored package and current clone. Optional
installations get isolated paths under the target workspace. The tracked
`git_copy.roots.example` documents each root. You can use `--roots FILE` for
an owner-supplied table with concrete absolute paths. Use the same file with `--check`
when you supply an explicit table. Configure the keys in `lane.private.conf.example`
with the owner if you need managed lane routing.

Run this from the clone root to verify the `dev` ref end to end:

```powershell
python -B ops/lead/tools/clone_proof.py . dev
```

The proof accepts a local repository path or URL. It builds a fresh checkout and
workspace under a disposable directory, restores, compares, checks prerequisites,
and runs offline Python and stubbed shell tool tests. Python needs pytest installed
for the tool tests. The final line has the number of passed and failed steps.
Use `--suite` to add `uv sync --locked` and the non-live repository tests.

## Refresh the lead mirror

From the live `_pkg/tools` folder, install the owner roots table under `_pkg/private`
and run `python -B git_copy.py --check`. Use `--tree PATH` if the clone is outside
the live workspace's `cognia` folder. The check validates tool coverage against
`git_copy.list`, compares tokenized content, and names missing, stale and unexpected
files. Running `python -B git_copy.py` refreshes the mirror after validation and removes
mirror entries outside its manifest. The privacy patterns in `git_copy.privacy.toml`
run after root substitution and report each rejected file and line. The private
roots table itself stays in the local package.

## Check the environment

From `_pkg`, use:

```powershell
python -B tools/env_check.py --prereq
python -B tools/env_check.py
python -B tools/env_check.py --quota
python -B tools/env_check.py --only hold-epoch,doc-paths
python -B tools/env_check.py --list
python -B -m pytest -p no:cacheprovider -q tools/test_env_check.py tools/test_git_copy.py
```

The prerequisite mode prints one line per issue. Required items set exit status 1.
Hooks and settings are owner-provided for managed lane work. Use
`--presence-only-optional` to inspect optional executables on PATH without starting them.
The proof uses that flag. Startup reading budgets and the terminal line cap come from
`env_checks.toml`. Findings are ordered HIGH, MED, then LOW. The status line gives counts
and the path to the full report at `_pkg/tmp/env-check/last.txt`. The mirror drift check
uses the local roots table. The other environment checks exclude private package paths.

Exit codes for the health check are 0 for no HIGH or MED, 1 for any HIGH or MED,
and 2 for configuration or execution errors.

## Preview retention

From `_pkg`, run `python -B tools/retention.py`. Each rule prints counts and bytes, and
`tmp/env-check/retention-dry-run.jsonl` records candidates. Use `--report FILE` to write
the preview to a new file at another path. Apply with `python -B tools/retention.py --apply`.
Apply scans again, verifies references and source files, and writes its own JSONL log.

The merged-lane rule uses the configured local Git branch, lane refs and recognized train
merge subjects. Unmerged lane refs, attached lane worktrees, running lane locks and
pending merge requests hold back cleanup. Artifact patterns match complete basenames
and identify the lane with a named capture. The configured age threshold applies to
all eligible artifacts in that lane. Briefs go into one verified ZIP per lane before
the rule removes the archived originals and matching scratch. Unknown artifact names
stay out of the merged-lane rule. Each ZIP has an index of workspace-relative names
and SHA-256 hashes, so a tool input can be extracted to its original path.

Age rules handle other inactive temporary entries, monthly brief archives and stray
drafts or caches. `keep` patterns are relative to the rule folder. Protected records
and roots are also enforced by the tool. The environment check reports limits and
retention candidates using the same configuration.

## Severity

- HIGH: work is blocked, or can be lost or merged unprotected. Act before starting anything.
- MED: wrong instructions, broken references or drift that wastes time or quota. Fix in this session.
- LOW: tidy-up (piles, old files). Fix when convenient.

A check that itself fails prints `check broken: ...` as MED (HIGH for a HIGH check); the others still run.

## Add a check

Add one `[[check]]` table to `env_checks.toml`. Every table has `id` (unique), `kind`, `severity` and `fix`.
`{W}`, `{PKG}`, `{T}`, `{Q}`, `{B}`, `{R}`, `{C}`, `{M}`, `{SYS}`, `{PS}` come from `[vars]`. Regexes go in single quotes
(`'''...'''` if they contain a quote). `targets` are paths or globs; a plain path that is missing is a finding unless
`optional = true`; `exclude` lists name globs. The examples show only the keys of the kind; add `id`, `severity`, `fix`.

```toml
kind = "epoch"          # file holding an epoch second: past, or within warn_hours
targets = ["{Q}/hold"]
optional = true
warn_hours = 6

kind = "date"           # pattern group 1 = date, optional group 2 = zone (see `zones`; default UTC+9)
targets = ["{T}/lane.conf"]
pattern = 'CC_ONLY_UNTIL="?(\d{4}-\d\d-\d\d(?: \d\d:\d\d)?)'
warn_days = 2           # 0 = only once passed

kind = "lock"           # lock dirs or pid files: owner gone, held too long, or no pid
targets = ["{Q}/lock"]
max_age_minutes = 180
no_pid_minutes = 10     # default: max_age_minutes
pid_style = "msys"      # bash $$ pids, listed by `ps`; leave out for Windows pids
ps = "{PS}"

kind = "leftover"       # entries matching the globs older than max_age_hours
targets = ["{Q}/*.req"]
max_age_hours = 6

kind = "size"           # per target: max_kb / max_mb / max_files (any of them)
targets = ["{B}"]
max_mb = 100
max_files = 3000

kind = "parse"          # JSON / TOML must parse
targets = ["{C}/settings.json"]

kind = "pycompile"      # Python files must compile
targets = ["{C}/hooks/*.py"]

kind = "config_paths"   # absolute paths (without spaces) in the named JSON keys must exist, and lie under `under`
targets = ["{C}/settings.json"]
keys = ["permissions.allow", "hooks"]
under = "{C}"           # optional
ignore = ["*/scratch/*"]  # optional path globs

kind = "doc_paths"      # paths and script names written in documents must exist
targets = ["{R}/docs/HANDOFF.md"]
extensions = ["py", "sh", "md"]
bare_extensions = ["py", "sh"]     # names without a folder, looked up in search_dirs
bases = ["{W}", "{R}"]             # roots for relative paths (the document's folder is always one)
search_dirs = ["{T}", "{R}"]
ignore = ['(^|[/_.-])(WAVE|SUFFIX)([/_.-]|$)']  # regexes for placeholders
skip_lines = 'not cloned'          # lines that may name absent files

kind = "identical"      # every file under a (tracked copy) equals the one under b
a = "{R}/ops/lead/tools"
b = "{T}"
ignore_cr = true
exclude = ["pt_durations.json"]

kind = "git_worktrees"  # worktrees (and branches matching `branches`) already merged into base
repo = "{R}"
base = "dev"
branches = "lane/*"

kind = "git_ahead"      # commits on ref that upstream lacks (no fetch)
repo = "{R}"
ref = "dev"
upstream = "origin/dev"
max_ahead = 0

kind = "git_ref_lag"    # commit id in a document (group 1) too far behind ref
targets = ["{B}/resume.txt"]
repo = "{R}"
ref = "dev"
pattern = 'head\s+`?([0-9a-f]{7,40})\b'
max_behind = 3

kind = "memory_index"   # MEMORY.md entries and memory files match
folder = "{M}"

kind = "forbid"         # text that must not appear
targets = ["{T}/*.sh"]
pattern = '\r$'

kind = "compare"        # numbers from files: "equal", or "below_product" (first < product of the rest * factor)
relation = "equal"
values = [
  { file = "{T}/lane_ready.py", pattern = '^GATE\s*=\s*(\d+)' },
  { file = "{T}/doc_gate.sh", pattern = 'GATE_MIN:-(\d+)' },
]

kind = "exists"         # paths must exist; never opened
targets = ["{PKG}/private/lane.private.conf"]

kind = "quota"          # only with --quota: pools below the percent of the first matching regex
command = ["peerhub", "diag", "--plan", "--json", "--brief"]
version = "2"           # expected major version of the plan (`v`)
min_left = { "^quota:cc:" = 15, "^quota:cx:" = 10, "^quota:ag:" = 5 }
```
