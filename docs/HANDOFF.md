# Cognia handoff

## State

- **Newest, 2026-12-30.** `dev` = `3b4e82c` plus the docs commit that records it; `main` follows `dev` by fast-forward; no tag, no release. Step 9 slices A (read-only reader and two-tool server, `596db75`), B (start as a program, `98d09db`), C (a running session refuses once its export is withdrawn, `4f10776`) and the first exporter slice HE1 (the writer of a snapshot export, `121ce08`, fix `6f3d4c9`, merge `20835ae`; round 1 cx 89 changes with one blocking finding, ag 98 approve; after the fix cc 94 and cx 97 approve; merge suite 4,433 passed, 5 skipped, 28 deselected; live tests and pyright NOT_RUN) are merged. Invented data and Windows only; nothing about isolation, Hermes or a model, and no live run (`_pkg/plan/hermes-export/PLAN.md`). The account kit is withdrawn, unmerged. Follow-ups: [Backlog](BACKLOG.md#h-hermes-link-step-9-2026-12-30). The owner decided the [exporter split](DECISIONS.md#exporter-split-and-decisions-store-owner-decision-2026-12-30) and the [first release](DECISIONS.md#first-release-owner-decision-2026-12-30).
- Merged on 2026-12-28: `be70ba5` (backlog 92), `49c24c3` (path race; elsewhere: backlog 93), `e8727e9` (`uv.lock`). `regex` comes only with the optional `torch` extra, so the suite does not cover the real tokenizer.
- Release checks on `51912f4` (2026-12-30): install for Python 3.13 and upgrades 7 to 7 and 6 to 7 PASS; installs for 3.12 and 3.14 passed only on `0384d6a`. Shipped code changed since (backlog 104). The external-drive check is a draft, NOT_RUN, and is now reduced ([Decisions](DECISIONS.md#first-release-owner-decision-2026-12-30); [Measurements, section 2.4](MEASUREMENTS.md#24-whole-user-path-on-windows-cmd-one-run)).
- Search-speed package: merged as `e44bb06` on 2026-12-26 ([Gate 1 record](../ops/lead/plan/search-speed/PLAN.md#review-round-h5-the-merge-and-the-gate-1-acceptance-on-dev-lead-2026-12-26-0952); suite counts: [Measurements, section 4.2](MEASUREMENTS.md#42-full-non-live-suite-count-progression-selected-checkpoints)). `pyright` (not installed) and live tests are NOT_RUN.
- Waves 1241, 1243, 1244 complete; user path: `docs/MEASUREMENTS.md` 2.4 (M04 diagnostic remains).
- Meaning-search practice measurement and one sealed run are done; sealed results stay private, figures unpublished (owner decision of 2026-12-25, `docs/DECISIONS.md`).
- External canon remains read/propose only. Real knowledge-base files and private documents are not approved; synthetic data only.
- No product lane is open. `schema-type` ([plan](../ops/lead/plan/schema-type/PLAN.md)) is merged (`e28c1b6`), after `schema-inline` (`f0233fd`). Earlier lanes and scores are in the [tracker archive](../ops/lead/plan/archive/TRACKER-2026-12.md).
- Lead tools: earlier re-review 97 and 94 (2026-12-25). NOT_RUN: the real suite-stop path. Follow-ups: [Backlog](BACKLOG.md#f-lead-tools-re-review-of-2026-12-25). Since 2026-12-30 every peer ask starts with a shared base text (`823898f`); the owner accepted the change of the lead PC's working rules it belongs to after a gate of checks, with no probes from before the change (a file comparison stands in) and sessions started earlier keeping the old rules until restarted. The tool-use guard got three fixes (`3b4e82c`: right file after a PowerShell directory move, in-place sed is an edit, linear lexer; cx 88, then 95).

## How to continue

1. Clone with `git clone -b dev https://github.com/greatgc-flow/cognia` and compare Git history to this state. The lead may push, merge to `main` and release once the checks have passed (owner, 2026-12-26); no release is made yet.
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
- Browser walkthrough pending; follow-ups: `docs/BACKLOG.md`; unmeasured items are in `docs/MEASUREMENTS.md` §8.
- The local Gemma trial is complete with 9/10 in each run ([Measurements, section 3](MEASUREMENTS.md#3-models-and-gpu)). The Hermes trial is done ([Measurements, section 3.3](MEASUREMENTS.md#33-hermes-trial-with-a-real-local-model-2026-12-27-7c1af7f-invented-text)): every question is passed or measured. H2 failed at first (one question without an answer ran into the time limit) and passed in the repeat of 2026-12-28 with a limit of three searches.
- Owner decisions still needed before real data access or external transfer. Do not open sealed comparison answers.
- No exporter or link slice refuses real text in code; that rests on the rule that a run over real entries needs its own design and the owner's yes.
- The full suite waits for the suite hold and the shared test lock on the lead PC (`_pkg/tools/suite_gap.sh` can open a gap).
- The guard hook on the lead PC counts only reads whose file it can name for certain, and shows its context notice again after a compaction (2026-12-28, owner's yes; last score 86, its three findings fixed with tests, not scored again; [env check](../ops/lead/tools/ENV-CHECK.md)).
- PeerHub could not read the cc weekly quota after the reset of 2026-12-29 (peerhub issue #1453); until that is fixed the lead lists cc seats last in its local routing setting.
- Not checked: whether the subagent default (Sonnet, set 2026-12-26 with the owner's yes) takes effect.
- Tool versions on the lead PC, checked 2026-12-28: Claude Code 2.1.358, Codex 0.180.0, Git for Windows 2.56.1.windows.2, GitHub CLI 2.108.0, uv 0.14.0, PowerShell 7.7.1, ripgrep 16.0.0, Node.js 26.15.1; PeerHub 0.47.24 with annotated-types 0.9.0 (package check clean, `diag health` OK; the ag probe is open, see [requests](requests.md#rest-of-step-10-tool-update)). Update rule: `docs/DECISIONS.md`, "Updates at a clean-up".
- Start from a clone: the clone proof on `0384d6a` (2026-12-28) gave 7 pass, 1 fail: `merge_selftest.sh` did not end within its 1,200 s on a busy PC. The cause is not proven; a repeat is open (step 11). The proof on `5fc1586` (2026-12-27) gave 8 pass, 0 fail.

## Next steps

The order is the list in [requests](requests.md#to-do-in-this-order). Step 9 goes on only slice by slice, each with its own small plan and score ([Backlog](BACKLOG.md#h-hermes-link-step-9-2026-12-30) 102); the next exporter slices are HE2 to HE7 with invented data (HE8 needs the knowledge-base side), the launcher needs facts about Hermes, and the owner's question R7 gates the live run only. `main` follows `dev` by fast-forward since 2026-12-27. A first release (0.1.0, MIT, GitHub pre-release) is next to be prepared, not started: `_pkg/plan/release-1/PROPOSAL.md`, section 4 from step 2; it waits for a licence file, the release checks on a later release commit and the reduced drive check, or the statement that it was not done; the first real export and the first real connection of Hermes wait for the owner ([Decisions](DECISIONS.md#hermes-link-and-release-checks-owner-decision-2026-12-28), [first release](DECISIONS.md#first-release-owner-decision-2026-12-30)).

After each step record measurements and decisions in their canonical docs, then update tracker, resume and this handoff.
