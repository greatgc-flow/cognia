# Cognia handoff

## State

- The lead closed the 50 MB rebuild item with the pilot and inferred projection in [Measurements §2.5](MEASUREMENTS.md#25-ingest-cost-by-line-count-pilot-for-the-50-mb-rebuild-item). The full run was NOT_RUN. The product follow-up is [Backlog item 86](BACKLOG.md#a-search-indexing--storage-publishpy-cataloguepy-lexicalpy-semantic_storepy).
- Git and merge receipts record the state of `dev`. The search-speed lane merged as `e44bb06` on 2026-12-26 after two approvals (94/100 and 99/100) and 4,216 passes in the full non-live suite at merge. See the [Gate 1 acceptance record](../ops/lead/plan/search-speed/PLAN.md#review-round-h5-the-merge-and-the-gate-1-acceptance-on-dev-lead-2026-12-26-0952). Earlier merges include ANSWERS, STORAGE, ROOTS, TIE-ORDER, BACKUP, FOLDER, README, HONEST and NEXTCMD (`6ed7e60`), followed by the docs and lock updates listed below. See [Measurements, section 4.2](MEASUREMENTS.md#42-full-non-live-suite-count-progression-selected-checkpoints) for suite counts and timings. `pyright` and live tests are NOT_RUN. Nothing released.
- Waves 1243, 1241 and 1244 are complete. Whole user path ran on merged product (`docs/MEASUREMENTS.md` 2.4); M04 diagnostic remains. Install, upgrade and external-drive checks are NOT_RUN.
- Meaning-search practice measurement and one sealed run are complete; sealed results remain private and the aggregate figures are not published (owner decision of 2026-12-25, `docs/DECISIONS.md`).
- External canon remains read/propose only. Real knowledge-base files and private documents are not approved; synthetic data only.
- No product lane is open (2026-12-26). `lane/docs-readme` (two reviewers: 86 and 83 with changes, then 100 and 96) and `deps/deps-update` (the lock-only branch at the tip of `lane/deps-update`; the remote has only `lane/deps-update`; 98 and 95) were merged through `tools/hand_lane.sh` and one gap of `tools/suite_gap.sh`; each candidate passed the full non-live suite (`docs/MEASUREMENTS.md` §4.2). `lane/docs-state` (88 and 90 with changes, then 98 and 96) was merged the same way as `8294fcd`, `lane/docs-step2` (84 with changes and 98, then 97 and 98) as `3a67dc8`, and `lane/docs-step3` (81 with changes and 98, then 98 and 100) as `01ce4da`. The clean-up after these merges is finished; its follow-ups are `docs/BACKLOG.md` 60-78 and section G.
- Lead tools changed on 2026-12-25: merge gate, review routing, repository copy with privacy gate, clone proof, retention, environment check. Two fix rounds, then an independent re-review by two reviewers approved them at 97 and 94 (first pass 85 and 87). Self-tests pass (counts in `docs/MEASUREMENTS.md` §4.3). The gate to run real lanes and merges with these tools is open. Run with the fixed tools on 2026-12-25: two hand-lane merges (one lane, one dependency merge with sync) in one suite gap, `clone_proof.py` (8 pass, 0 fail on `cadac54`; the full suite is not part of the proof) and `retention.py --apply` (148 merged lanes, 3,416 files archived, 0 errors). NOT_RUN: the real suite-stop path. The lead copy under `ops/lead/` is refreshed with each docs lane and passes the copy check. The lead-PC tool-update step of 2026-12-25 found nothing to update: `uv tool list` shows no installed tools, and `npm outdated -g` lists no package other than a provider CLI, which is left as it is. Follow-ups: `docs/BACKLOG.md` 60-78.

## How to continue

1. Clone/check out `dev`; confirm current branch and compare Git history to this state. `main` remains the 2026-12-12 baseline and is not changed absent release approval.
2. Follow `ops/lead/README.md` to install/restore lead files. In clone, `_pkg/X` maps to `ops/lead/X`; local private files are not in Git.
3. Read `ops/lead/briefs/resume.txt`, then open work and handover steps in `ops/lead/plan/TRACKER.md`. Read working rules before a lane; consult decisions, measurements or backlog only as needed.
4. Continue first open authorized step. No prior approval needs repeating. New work requires written handover, refreshed plan, score >=91 and Ready line. Before full suite, follow tracker pre-suite check and coordinate host/GPU.
5. On Windows, use Python 3.12+, Git/Git Bash and uv. Install/restore and test commands are in `ops/lead/README.md`; downloads are required for optional torch/model checks.

## Decisions

- External canon authority and approved recommendations: `docs/DECISIONS.md`, “External canon” and “Approved recommendations”.
- Meaning search settings and frozen-run policy: `docs/DECISIONS.md`, “Search by meaning”; evidence in `docs/MEASUREMENTS.md` §§1.1, 6 and `ops/lead/plan/wave-1239/`.
- The KURE-v3 trial is deferred, `e5-small` stays for meaning search, and the item is closed. [Lead decision of 2026-12-26](DECISIONS.md#kure-v3-practice-trial-deferred-e5-small-stays-lead-decision-2026-12-26)
- Lane ordering, 91-point Ready gate and review counts: `docs/WORKING-INSTRUCTIONS.md` and `ops/lead/plan/TRACKER.md`.
- Gate 1 accepted the search-speed package on `e44bb06`. See [Measurements, section 2.1](MEASUREMENTS.md#21-scale-by-file-count-kb_scalepy-synthetic-60-linesfile) and the [search-speed plan](../ops/lead/plan/search-speed/PLAN.md#review-round-h5-the-merge-and-the-gate-1-acceptance-on-dev-lead-2026-12-26-0952).

## Open issues

- External-drive backup, install and upgrade checks remain NOT_RUN.
- Common-word search on `e44bb06` had a median of 0.406 s CPU and 0.402 s wall on a busy PC with 1,000 invented files. Larger corpora were outside the measurement. The SS-3 gate and memory runs carry from `9d55be8`. NOT_RUN on merged `dev`: the SS-3 gate, the memory run, a profile, the static type check and live tests. See [Measurements, section 2.1](MEASUREMENTS.md#21-scale-by-file-count-kb_scalepy-synthetic-60-linesfile) and the [merged measurement record](../ops/lead/plan/results/gate1/measure-dev-e44bb06.jsonl).
- Browser walkthrough time pending; smaller reviewer follow-ups are in `docs/BACKLOG.md`; unmeasured items are in `docs/MEASUREMENTS.md` §8.
- The local Gemma trial is complete with 9/10 in each run ([Measurements, section 3](MEASUREMENTS.md#3-models-and-gpu)). The standalone note checker for Hermes step 3 is complete. No Hermes trial run has taken place. The search comparison is complete, and steps 1 and 2 await the owner’s approval, confirmation of the exact live-home path, and confirmation that live Hermes and all scheduled or automatic starts will stay idle throughout the trial. See [Steps 1 and 2, section 6](../ops/lead/plan/hermes-trial/STEP12.md#6-owner-decisions) for the full start gate.
- Owner decisions still needed before real data access or external transfer. Do not open sealed comparison answers.

- Host paths of the lead PC still stand in repository docs outside `ops/lead/` (`AGENTS.md`, `docs/DECISIONS.md`, `docs/MEASUREMENTS.md`, `docs/contracts/`, `docs/design/`); they were published before the privacy gate existed and the gate checks only the lead copy. Extend the gate to the whole tree and replace them with placeholders as a docs lane.

## Next steps

The remaining item is the Hermes trial. Follow its steps in order.

1. Start Hermes trial steps 1 and 2 only after the owner approves the trial and its residual risks, confirms the exact live-home path, and confirms that live Hermes and all scheduled or automatic starts will stay idle throughout the trial. See [Steps 1 and 2, section 6](../ops/lead/plan/hermes-trial/STEP12.md#6-owner-decisions) for the full start gate. The plan scored 100/100 and the fake endpoint passed its self-check. No Hermes trial run has taken place (NOT_RUN). Once approved, build the invented base, then run the plumbing check against the fake endpoint on 127.0.0.1. The search comparison is complete. See the lexical result and the sealed run status in [Measurements, section 1.2](MEASUREMENTS.md#12-other-quality-and-parity-checks). The standalone note checker for step 3 is complete. Step 4 needs the local model, and step 5 (checks and report, no model) follows it. The real link is not approved.

After each step record measurements and decisions in their canonical docs, then update tracker, resume and this handoff.
