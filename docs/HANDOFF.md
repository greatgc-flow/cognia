# Cognia handoff

## State

- **Newest, 2026-12-28, 14:57 KST (session restart asked by the owner).** Merged after two approvals each and a full non-live suite:
  - `be70ba5`: the `kb_read` description says to pass a hit's target (backlog 92; reviews 97, 97; 4,281 passed).
  - `49c24c3`: a file that another job creates or deletes no longer fails the path check of the artifact store (reviews 93, 92; 4,283 passed). The same pattern in three other places is backlog 93.
  - `e8727e9`: `uv.lock` at the newest versions (annotated-types 0.9.0, fastapi 0.169.1, regex 2026.12.31, sse-starlette 5.0.0; reviews 95, 98; 4,283 passed, 5 skipped). `regex` enters only through the optional `torch` extra, so the suite does not cover the real tokenizer.
  - Lead tools: quota-based choice of reviewers and writers with a fallback, one common hold and slot count per provider, base rules on top of every peer query, an ag reviewer works in an export of its own, unreadable or double approvals are refused. Review scores 56, 71, 82, 90; the last finding is fixed with a test and was not scored again. Tests: `merge_selftest.sh` 337 (its hand-review part again after the last change), `peer_route_test.sh` 65, `ask_selftest.sh` 37, 0 failed. `ASK_CC_SLOTS`, `ASK_CC_NOT_BEFORE` and `ASK_LOCK_POLL` no longer exist.
  - Runner for the install and upgrade checks: reviews 48, 51, then cut to install and upgrade, 88, 100. Its first real start (2026-12-28, 16:05) stopped at its own start conditions before any install; the checks are still NOT_RUN ([requests](requests.md#to-do-in-this-order)). The external-drive part is a draft on the lead PC, not reviewed.
- Git and merge receipts record the state of `dev`. The search-speed lane merged as `e44bb06` on 2026-12-26 after two approvals (94/100 and 99/100) and 4,216 passes in the full non-live suite at merge. See the [Gate 1 acceptance record](../ops/lead/plan/search-speed/PLAN.md#review-round-h5-the-merge-and-the-gate-1-acceptance-on-dev-lead-2026-12-26-0952). Earlier merges include ANSWERS, STORAGE, ROOTS, TIE-ORDER, BACKUP, FOLDER, README, HONEST and NEXTCMD (`6ed7e60`). Suite counts: [Measurements, section 4.2](MEASUREMENTS.md#42-full-non-live-suite-count-progression-selected-checkpoints). `pyright` and live tests are NOT_RUN. Nothing released.
- Waves 1243, 1241 and 1244 are complete. Whole user path ran on merged product (`docs/MEASUREMENTS.md` 2.4); M04 diagnostic remains. Install, upgrade and external-drive checks are NOT_RUN.
- Meaning-search practice measurement and one sealed run are complete; sealed results remain private and the aggregate figures are not published (owner decision of 2026-12-25, `docs/DECISIONS.md`).
- External canon remains read/propose only. Real knowledge-base files and private documents are not approved; synthetic data only.
- No product lane is open. `schema-type` ([plan](../ops/lead/plan/schema-type/PLAN.md)) is merged (`e28c1b6`), after `schema-inline` (`f0233fd`). Earlier lanes and scores are in the [tracker archive](../ops/lead/plan/archive/TRACKER-2026-12.md).
- Lead tools: earlier re-review 97 and 94 (2026-12-25). NOT_RUN: the real suite-stop path. Follow-ups: [Backlog](BACKLOG.md#f-lead-tools-re-review-of-2026-12-25).

## How to continue

1. Clone with `git clone -b dev https://github.com/greatgc-flow/cognia` and compare Git history to this state. The lead may push, merge to `main` and release once the checks have passed (owner, 2026-12-26); no release is planned yet.
2. Follow `ops/lead/README.md` to install/restore lead files. In clone, `_pkg/X` maps to `ops/lead/X`; local private files are not in Git.
3. Read `ops/lead/briefs/resume.txt`, then open work and handover steps in `ops/lead/plan/TRACKER.md`. Read working rules before a lane; consult decisions, measurements or backlog only as needed.
4. Continue with the first open step under Next steps; the collected list is [requests](requests.md). Approvals stay valid on the same commit; a merge on a PC without the review receipts needs a new round ([why](../ops/lead/README.md#an-unmerged-lane)). New work requires written handover, refreshed plan, score >=91 and Ready line. Before a full suite, follow the tracker's pre-suite check.
5. On Windows, use Python 3.12+, Git/Git Bash and uv. Install/restore and test commands are in `ops/lead/README.md`; downloads are required for optional torch/model checks.

## Decisions

- Decisions of 2026-12-28 and why: the tool update comes before the clean-up (owner's order). Fixes to lead tools drop a new feature that costs review rounds instead of repairing it (reuse of old approvals was removed). The runner leaves the external drive out, because that part failed two reviews and needs the owner's drive anyway. The path check became lexical, because every link is refused per component before it and `resolve()` is unreliable while files change.
- External canon authority and approved recommendations: `docs/DECISIONS.md`, “External canon” and “Approved recommendations”.
- Meaning search settings and frozen-run policy: `docs/DECISIONS.md`, “Search by meaning”; evidence in `docs/MEASUREMENTS.md` §§1.1, 6 and `ops/lead/plan/wave-1239/`.
- The KURE-v3 trial is deferred, `e5-small` stays for meaning search, and the item is closed. [Lead decision of 2026-12-26](DECISIONS.md#kure-v3-practice-trial-deferred-e5-small-stays-lead-decision-2026-12-26)
- Lane ordering, 91-point Ready gate and review counts: `docs/WORKING-INSTRUCTIONS.md` and `ops/lead/plan/TRACKER.md`.
- Gate 1 accepted the search-speed package on `e44bb06`. See [Measurements, section 2.1](MEASUREMENTS.md#21-scale-by-file-count-kb_scalepy-synthetic-60-linesfile) and the [search-speed plan](../ops/lead/plan/search-speed/PLAN.md#review-round-h5-the-merge-and-the-gate-1-acceptance-on-dev-lead-2026-12-26-0952).

- Release rule (owner, 2026-12-26): passed checks suffice for push, merge to `main` and release here. Any other transfer outside the lead PC, real data, hooks and settings still need the owner.
- Without an answer from the owner the lead takes the recommended option and goes on, except where this file or `AGENTS.md` requires the owner's yes. A pause ends only with the owner's word.
- A merge takes only the commit that reviewers approved; a new commit needs a new round. Review counts and suite: Working Instructions, Efficient delivery.

## Open issues

- Common-word search on `e44bb06` had a median of 0.406 s CPU and 0.402 s wall on a busy PC with 1,000 invented files. Larger corpora were outside the measurement. The SS-3 gate and memory runs carry from `9d55be8`. NOT_RUN on merged `dev`: the SS-3 gate, the memory run, a profile, the static type check and live tests. See [Measurements, section 2.1](MEASUREMENTS.md#21-scale-by-file-count-kb_scalepy-synthetic-60-linesfile) and the [merged measurement record](../ops/lead/plan/results/gate1/measure-dev-e44bb06.jsonl).
- Browser walkthrough time pending; reviewer follow-ups: `docs/BACKLOG.md`; unmeasured items are in `docs/MEASUREMENTS.md` §8.
- The local Gemma trial is complete with 9/10 in each run ([Measurements, section 3](MEASUREMENTS.md#3-models-and-gpu)). The Hermes trial is done ([Measurements, section 3.3](MEASUREMENTS.md#33-hermes-trial-with-a-real-local-model-2026-12-27-7c1af7f-invented-text)): every question is passed or measured. H2 failed at first (one question without an answer ran into the time limit) and passed in the repeat of 2026-12-28 with a limit of three searches.
- Owner decisions still needed before real data access or external transfer. Do not open sealed comparison answers.
- The full suite waits for the suite hold and the shared test lock on the lead PC (`_pkg/tools/suite_gap.sh` can open a gap).
- The guard hook on the lead PC no longer counts a mere mention of a file name (fixed 2026-12-27 with the owner's yes; [env check](../ops/lead/tools/ENV-CHECK.md)).
- Not checked: whether the subagent default (Sonnet, set 2026-12-26 with the owner's yes) takes effect.
- Tool versions on the lead PC, checked 2026-12-28: Claude Code 2.1.358, Codex 0.180.0, Git for Windows 2.56.1.windows.2, GitHub CLI 2.108.0, uv 0.14.0, PowerShell 7.7.1, ripgrep 16.0.0, Node.js 26.15.1; PeerHub 0.47.24 with annotated-types 0.9.0 (package check clean, `diag health` OK; the ag probe is open, see [requests](requests.md#rest-of-step-10-tool-update)). Update rule: `docs/DECISIONS.md`, last section.
- Start from a clone: the clone proof on `5fc1586` (2026-12-27) gave 8 pass, 0 fail, and an independent reader rated the clone 93/100 as a start.

## Next steps

The order is the list in [requests](requests.md#to-do-in-this-order). `main` follows `dev` by fast-forward since 2026-12-27; no tag and no release. A first release waits for the install, upgrade and external-drive checks; the first real export and the first real connection of Hermes wait for the owner ([Decisions](DECISIONS.md#hermes-link-and-release-checks-owner-decision-2026-12-28)).

After each step record measurements and decisions in their canonical docs, then update tracker, resume and this handoff.
