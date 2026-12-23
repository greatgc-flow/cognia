# Layered gathering: plan (2026-12-23)

## Step 0: procedure with no new code (synthetic KB as plain files; source id = file name)
1. Make a work folder outside the KB and the repo. Write `work.json`: purpose, subjects with other
   names, points, pass 1.
2. List sources with Glob. Hash them with one `Get-FileHash` command. Write `sources.jsonl`.
3. Top-down: read the rule or spec sources. Write their facts. Set each point's `basis`.
4. Bottom-up: read the other sources in batches of about 40 KB (Read, line ranges).
   Write one `reads/<ID>.jsonl` each, with an outcome for every subject and `all`.
   Steps 3 and 4 may run side by side as subagents.
5. Coverage: compare `reads/` with `sources.jsonl`. Grep each name; every hit file that is not
   `used` for that subject needs a `note`.
6. Join per subject: Grep `reads/` for the subject in `about`; write `join/<subject>.json`.
7. Gaps: Grep the gap terms; read; update records and cells; pass + 1. Repeat until each gap is
   filled or `not_found`.
8. A fresh subagent Greps every quotation in its source.
9. Before drafting: hash again. A changed source goes back to step 4; move its record to `old/`.
10. A new session reads `work.json` and repeats step 5 to find where to go on.

Good for about 50 sources (judgment, not measured). Steps 5, 8 and 9 are the weak ones: they are
done by the same kind of reader that made the records. Trial: run the 12-source example twice, the
second time in two sessions; write down every miss by check code (DESIGN table).

## Lanes (after step 0; new package, no file shared with waves 1237, 1239, 1240)
Fixtures use `tests/retrieval/canon_fixtures.py` (`write_export`, `write_allowlist`); no edits to it.
Run `pytest tests/gather` and Pyright on the package. Sizes are rough line estimates without tests.

### G1 work set and pager: `start`, `next`, `show`. About 250 lines. Value: high
- Owns: `src/cognia/gather/{__init__,__main__,model,work}.py`, `tests/gather/{fixtures,test_work}.py`.
- `model.py` loads and validates the whole record schema; `__main__.py` maps all verbs to modules,
  so later lanes edit neither.
- Depends on: `canon_snapshot` (read only).
- Red: `test_next_moves_past_recorded_source`; also `test_next_pages_long_source_without_loss`,
  `test_local_allowlist_refused_for_cloud`.
- Stated failure: `ModuleNotFoundError: No module named 'cognia.gather'`.
- Gives: fixed source list, bounded reading, second session, withheld sources never shown.

### G2 `check`. About 250 lines. Value: highest
- Owns: `src/cognia/gather/check.py`, `tests/gather/test_check.py`, the legal and report fixtures
  `tests/gather/data/`.
- Depends on: G1.
- Red: `test_one_changed_character_in_a_quote_fails`; then one test per code in the DESIGN table.
- Stated failure: `ModuleNotFoundError: No module named 'cognia.gather.check'`.
- Gives: replaces step 5, 6 and 8 self-checks. Acceptance A2 to A6, A13.

### G3 `refresh`. About 100 lines. Value: medium; high if the KB changes during a task
- Owns: `src/cognia/gather/refresh.py`, `tests/gather/test_refresh.py`.
- Depends on: G1; G2 reports STALE, ID_REUSED, WITHDRAWN.
- Red: `test_changed_source_makes_citing_cell_stale`.
- Stated failure: `ModuleNotFoundError: No module named 'cognia.gather.refresh'`.

### G4 `find`. About 120 lines. Value: medium
- Owns: `src/cognia/gather/find.py`, `tests/gather/test_find.py`.
- Depends on: G1. May run beside G3.
- Red: `test_250_hits_come_once_each_across_pages`.
- Stated failure: `ModuleNotFoundError: No module named 'cognia.gather.find'`.
- Gives: gap passes over a snapshot (its JSON lines are not readable by Grep), all names at once.

## Order
Step 0, then G1, G2, then G3 and G4. Stop after G2 if the trial shows no need for more.

## Dropped, low return
- MCP tools: the agent has a shell. Build only for a local model without one.
- Wiring into `cognia kb`, the store or the index: collides with wave-1240, adds no coverage.
- A record-writing verb, a database, a web view, automatic fact extraction, meaning search.
- Outcome learning across tasks ("which source was useful"): belongs to kb-fit C3.

## Before real material (outside this plan)
The snapshot reader accepts only synthetic exports. Any operational integration requires separate owner approval.
