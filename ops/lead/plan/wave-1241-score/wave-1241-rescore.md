**Score: 81 of 100, below the 91 needed to start work.** The main blocker is that `kb backup` as designed fails on an ordinary external drive.

| Area | Score |
|---|---|
| Requirements | 24 / 25 |
| Analysis | 20 / 25 |
| Design | 20 / 30 |
| Plan | 17 / 20 |

I walked the upgrade of both folder orders and the restore through the code, and they hold. The interrupted folder add also recovers on rerun, but its stated cost is wrong. I ran no tests or measurements. `git log` on `dev` was denied by the gate, so I did not check the package's base commit; source claims were checked by reading the files. I wrote no note files and changed nothing.

## Deductions

**1. −7, DESIGN §3 "Copy method" and "Backup sequence": backup to a non-private destination cannot work.**
- The four databases are to be copied with `copy_sqlite_snapshot` over connections from `publish._connect(path, create=False)`, with no new connect site.
- `copy_sqlite_snapshot` needs a destination connection (`storage/backup.py:126-131`).
- `publish._connect` goes through `_qualified_path`, then `_qualify_tree` (`publish.py:483-551`), which requires private storage for the database's folder.
- §3 also says the destination "need not be private (an external drive often cannot be)", and §7 backs up to `E:\cognia-backup-1`.
- As written, that example is refused. The tests would not catch it, because they use private folders.
- **Fix:** snapshot the databases into a private temporary folder, for example under the service root, then byte-copy and hash them into the destination. Restore already copies bytes. Add an L3 test that backs up to a destination `publish._private` rejects.

**2. −3, ANALYSIS §7 and DESIGN §4: no time cost for 100, 300 or 1,000 files.**
- The brief asked for cost from short measurements. The package says openly that none was established, and gives no stated time bound either.
- **Fix:** run `_pkg/tools/bench/kb_scale.py` and record first-run times with their growth. Measure or bound the unchanged second run too.

**3. −2, ANALYSIS §7 (last bullet) and DESIGN §4: the cost of an unchanged file is wrong.**
- The package says "one read, one hash, one `capture_receipt` row".
- In fact every dispatch runs all of `LocalEvidence._capture` (`application/evidence.py:272-334`): it opens the namespace, recovers leases, parses and renders, and writes routes.
- `publish_capture` then runs the pipeline again (`publish.py:944`) before it can answer "current" or "published". The completed preparation has been discarded by then (`ingest.py:385-389`), so the file is parsed again.
- Publishing nothing is correct, but a rerun over 1,000 files is far from cheap.
- **Fix:** state the real per-file work and include second-run time in the measurement. If it is too slow, design a skip that still publishes what a killed run left behind.

**4. −2, DESIGN §2 "Where a refusal appears": the permission refusal is wrapped in the wrong advice.**
- A `PolicyConfigError` becomes `_UnconfiguredFacade` (`cli/evidence.py:192-193`).
- The user therefore reads "Knowledge base not set up… Create `<config>` (copy `service.example.toml`), uncomment `[[evidence]]`…" before "Problem: FOLDER_NOT_PRIVATE".
- The config already exists and loads, so this competes with the one command the refusal should give.
- **Fix:** give `FOLDER_NOT_PRIVATE` its own message with only the folder, the reason and `kb setup`. Add `cli/evidence.py` to L2's owned files and to the PLAN shared-file table, or route the message through a file L2 already owns.

**5. −1, DESIGN §3: backup does not say what happens when a database is absent.**
- A knowledge base that was set up but never ingested may have no `capture.sqlite`, `publication.sqlite` or `lease.sqlite3`.
- Opening one with `create=False` would fail.
- **Fix:** say that absent databases are skipped and that restore accepts this, or that backup is refused with a clear reason. Add the case to L3's tests.

**6. −1, REQUIREMENTS B1–B11: no requirement says which destinations backup must accept.**
- Nothing testable requires backup to work on an external or non-private folder, which is how deduction 1 went unnoticed.
- **Fix:** add that requirement with an acceptance check.

**7. −1, PLAN L3 "Controls": no control covers a non-private destination.**
- **Fix:** add one that fails when the database copy needs a private destination.

**8. −1, PLAN, the lead's run before L4 merges: the merge gate has no pass threshold.**
- The run "tells whether a folder add of 1,000 files is usable", but "usable" is left for the lead to decide later.
- **Fix:** give a time limit and say what happens if it is exceeded.

**9. −1, PLAN L7 and L6: the README is checked only after it has merged.**
- L7 has no check of its own for the new commands. The test that parses them arrives in L6, which waits for L7.
- **Fix:** move the README parse check into L7 as its first red test.

SCORE: 81