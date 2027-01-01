# env_check: workspace environment health check

## Restore and prove a clone

Clone the repository into `<workspace>/cognia`. From the clone root, run:

```powershell
python -B ops/lead/tools/git_copy.py --restore ../_pkg
```

The manifest restores the lead set under `_pkg` and `AGENTS.md`, `CLAUDE.md` and
`GEMINI.md` plus `PEER_BASE.md` at the workspace root. Existing files are reported and kept. The command creates
`_pkg/private/git_copy.roots` on first restore. The workspace, package and repository
roots refer to the target workspace, restored package and current clone. Optional
installations get isolated paths under the target workspace. The tracked
`git_copy.roots.example` documents each root. You can use `--roots FILE` for
an owner-supplied table with concrete absolute paths. Use the same file with `--check`
when you supply an explicit table. Configure the keys in `lane.private.conf.example`
with the owner if you need managed lane routing. `lane.conf` holds public defaults;
it reads `lane.local.conf` next to it and then `_pkg/private/lane.private.conf`, when
they exist. Neither file is copied, so a restored package starts from the defaults.
Restore works without the deny list below; publishing a mirror needs it.

Run this from the clone root to verify the `dev` ref end to end:

```powershell
python -B ops/lead/tools/clone_proof.py . dev
```

The proof accepts a local repository path or URL. It builds a fresh checkout and
workspace under a disposable directory, restores, compares, checks prerequisites,
and runs offline Python and stubbed shell tool tests. Python needs pytest installed
for the tool tests. The final line has the number of passed and failed steps.
Use `--suite` to add `uv sync --locked` and the non-live repository tests.
Shell entry points are listed in `[proof].shell_tests` in `env_checks.toml`.
Ordinary shell checks have `shell_timeout_seconds` to finish. Clone proof lists
the merge self-test parts with `--list`, gives each part its configured
`shell_part_timeout_seconds`, and prints the part summaries. Its outer deadline
allows every part to finish even with one job.

From the restored tools directory, `bash merge_selftest.sh` runs all parts.
Use `bash merge_selftest.sh --list` to see the part names and
`bash merge_selftest.sh -k deps recovery` to run just those parts and retain
their logs and fixtures. Set `MERGE_SELFTEST_JOBS=1` to lower concurrency on
a busy PC. By default the test uses half the logical CPUs, rounded up and
capped at four jobs. Each part has its own repository, queue and logs.

`pt_durations.json` (suite timings) is refreshed, and reported by `--check`, only together with another
change under `tools/`, so a documents change does not carry it.

## Refresh the lead mirror

Two private files must exist first: the owner roots table, and the deny list
`_pkg/private/git_copy.deny` with names and account identifiers that must never be
published. Write the deny list from `git_copy.deny.example`, one entry per line:
`LABEL = TERM` for plain text, `LABEL ~ REGEX` for figures. Without a list, with an empty
one, or with an invented entry of the example left in it, `git_copy.py` publishes nothing
and exits with status 2 (`GIT_COPY_ERROR NO_DENY_LIST ...` when it is missing or empty).
`--deny FILE` names another list.

From the live `_pkg/tools` folder run `python -B git_copy.py --check`. Use `--tree PATH` if the clone is outside
the live workspace's `cognia` folder. The check validates tool coverage against
`git_copy.list`, compares tokenized content, and names missing, stale and unexpected
files. Running `python -B git_copy.py` refreshes the mirror after validation and removes
mirror entries outside its manifest. Every root of the table is replaced by its token in
each spelling: drive path, backslashes, escaped backslashes, the Git Bash form, and the
dashed folder-name form. The privacy patterns and deny list then report file, line and
match class or deny label. Both private files stay in the local package.

Before pushing, run `python -B ops/lead/tools/git_copy.py --check-public` from the
clean checkout of the ref to publish. To use the live tool, run `python -B git_copy.py --check-public`
from `_pkg/tools`. The scan checks the working copies of tracked `.md`, `.rst` and `.txt`
files outside `ops/lead/` for host paths. It exits 1 for findings and 2 if the scan fails.
Keep pattern exceptions in `git_copy.privacy.toml`.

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
Hooks and settings are owner-provided for managed lane work. Get owner approval for broad
push or API permissions and record a real startup check after applying approved changes. Use
`--presence-only-optional` to inspect optional executables on PATH without starting them.
The proof uses that flag. Startup reading budgets and the terminal line cap come from
`env_checks.toml`. Findings are ordered HIGH, MED, then LOW. The status line gives counts
and the path to the full report at `_pkg/tmp/env-check/last.txt`. The mirror drift check
uses the local roots table. The other environment checks exclude private package paths.
The session guard hook's source is `tools/guard.py` with its data `tools/guard.toml` (tests: `tools/test_guard.py`); the live copy under `{C}/hooks/` is replaced from that source, both files together, only after the owner's yes, never by the lead alone.
The hook gives one notice at the `context_notice_tokens` of `guard.toml`, in the main session only, and never blocks on context size. Its counters are in the state folder `cc-guard-v2`; counters of an older folder are not imported. A file counts as polled only when a parsed command reads it; when a command cannot be parsed, only the exact command counts, never the file names in its text. It takes one nonblocking state lock with short retries against one 190 ms deadline, then allows the call with one warning. The shipped `guard.toml` turns the prompt-time CSV log on (the built-in default is off; `context_log = ""` turns it off).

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
`{W}`, `{PKG}`, `{T}`, `{Q}`, `{B}`, `{R}`, `{C}`, `{M}`, `{SYS}`, `{PS}` come from `[vars]`; `{W:dashed}` is the same path
as one folder name (each separator and colon a dash). Regexes go in single quotes
(`'''...'''` if they contain a quote). `targets` are paths or globs; a plain path that is missing is a finding unless
`optional = true`; `exclude` lists name globs. The examples show only the keys of the kind; add `id`, `severity`, `fix`.

```toml
kind = "epoch"          # file holding an epoch second: past, or within warn_hours
targets = ["{Q}/hold"]
optional = true
warn_hours = 6

kind = "date"           # pattern group 1 = date, optional group 2 = zone (see `zones`; default UTC+9)
targets = ["{T}/lane.conf", "{T}/lane.local.conf"]
pattern = 'CC_ONLY_UNTIL="?(\d{4}-\d\d-\d\d(?: \d\d:\d\d)?)'
warn_days = 2           # 0 = only once passed

kind = "lock"           # lock dirs or pid files: owner gone, held too long, or no pid
targets = ["{Q}/lock"]
max_age_minutes = 180
no_pid_minutes = 10     # default: max_age_minutes
pid_style = "msys"      # bash $$ pids, listed by `ps`; leave out for Windows pids
ps = "{PS}"

kind = "leftover"       # entries matching the globs older than max_age_hours
targets = ["{Q}/*.req", "{Q}/*.deps"]
max_age_hours = 6

kind = "size"           # per target: max_kb / max_mb / max_files (any of them)
targets = ["{PKG}/example"]
max_mb = 10
max_files = 500

kind = "parse"          # JSON / TOML must parse
targets = ["{C}/settings.json"]

kind = "pycompile"      # Python files must compile
targets = ["{C}/hooks/*.py"]

kind = "config_paths"   # absolute paths (without spaces) in the named JSON keys must exist, and lie under `under`
targets = ["{C}/settings.json"]
keys = ["permissions.allow", "hooks"]
under = "{C}"           # optional
ignore = ["*/scratch/*"]  # optional path globs
outside_ok = ["<absolute path of a kept folder>"]  # optional exact paths (compared after normalizing case and separators) that may lie outside `under`; a missing path is still reported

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

kind = "git_ref_lag"    # commit id in a document (group 1) missing or too far behind ref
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

kind = "compare"        # numbers or names from files: "equal", or "below_product" (first < product of the rest * factor)
relation = "equal"
values = [
  { file = "{T}/lane.conf", pattern = '^(REVIEW_PASS)=\d+' },
  { file = "{T}/lane_ready.py", pattern = '^GATE = shared_pass\("(\w+)"\)' },
  { file = "{T}/doc_gate.sh", pattern = '^pass=\$(\w+)$' },
]

kind = "exists"         # paths must exist; never opened
targets = ["{PKG}/private/lane.private.conf"]

kind = "quota"          # only with --quota: pools below the percent of the first matching regex
command = ["peerhub", "diag", "--plan", "--json", "--brief"]
version = "2"           # expected major version of the plan (`v`)
min_left = { "^quota:cc:" = 15, "^quota:cx:" = 10, "^quota:ag:" = 5 }
```
