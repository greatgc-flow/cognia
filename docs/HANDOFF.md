# Cognia handoff

## State

- The lead closed the 50 MB rebuild item with the pilot and inferred projection in [Measurements §2.5](MEASUREMENTS.md#25-ingest-cost-by-line-count-pilot-for-the-50-mb-rebuild-item). The full run was NOT_RUN. The product follow-up is [Backlog item 86](BACKLOG.md#a-search-indexing--storage-publishpy-cataloguepy-lexicalpy-semantic_storepy).
- Git and merge receipts record the state of `dev`. The search-speed lane merged as `e44bb06` on 2026-12-26 after two approvals (94/100 and 99/100) and 4,216 passes in the full non-live suite at merge. See the [Gate 1 acceptance record](../ops/lead/plan/search-speed/PLAN.md#review-round-h5-the-merge-and-the-gate-1-acceptance-on-dev-lead-2026-12-26-0952). Earlier merges include ANSWERS, STORAGE, ROOTS, TIE-ORDER, BACKUP, FOLDER, README, HONEST and NEXTCMD (`6ed7e60`). Suite counts: [Measurements, section 4.2](MEASUREMENTS.md#42-full-non-live-suite-count-progression-selected-checkpoints). `pyright` and live tests are NOT_RUN. Nothing released.
- Waves 1243, 1241 and 1244 are complete. Whole user path ran on merged product (`docs/MEASUREMENTS.md` 2.4); M04 diagnostic remains. Install, upgrade and external-drive checks are NOT_RUN.
- Meaning-search practice measurement and one sealed run are complete; sealed results remain private and the aggregate figures are not published (owner decision of 2026-12-25, `docs/DECISIONS.md`).
- External canon remains read/propose only. Real knowledge-base files and private documents are not approved; synthetic data only.
- No product lane is open. Earlier lanes and scores are in the [tracker archive](../ops/lead/plan/archive/TRACKER-2026-12.md).
- The lead tools (merge gate, review routing, repository copy with privacy gate, clone proof, retention, environment check) passed an independent re-review on 2026-12-25 (97 and 94) and run real lanes. NOT_RUN: the real suite-stop path. Follow-ups: [Backlog, lead tools](BACKLOG.md#f-lead-tools-re-review-of-2026-12-25).
- Both reviewed branches of 2026-12-26 are merged and their branches are removed. Each passed the full non-live suite first (4,216 passed, 9 skipped):
  - `6f957b5`, `uv.lock` only: fastapi 0.168.5, regex 2026.12.25, rpds-py 2026.12.2, sse-starlette 4.0.2.
  - `8d20e33`, docs, lead tools and their tests: one entry point per role in `AGENTS.md`, host paths replaced, a public-text check before each push, growth limits per folder, open lessons moved into the canonical docs, and the 2026-12-26 release rule.
- After the merges the environment check on the lead PC had no open finding except the merge hold, which ended at 00:00, and the clone proof of `dev` at `8d20e33` gave 8 pass, 0 fail.

## How to continue

1. Clone with `git clone -b dev https://github.com/greatgc-flow/cognia` and compare Git history to this state. The lead may push, merge to `main` and release once the checks have passed (owner, 2026-12-26); no release is planned yet.
2. Follow `ops/lead/README.md` to install/restore lead files. In clone, `_pkg/X` maps to `ops/lead/X`; local private files are not in Git.
3. Read `ops/lead/briefs/resume.txt`, then open work and handover steps in `ops/lead/plan/TRACKER.md`. Read working rules before a lane; consult decisions, measurements or backlog only as needed.
4. Continue with the first open step under Next steps. No prior approval needs repeating. New work requires written handover, refreshed plan, score >=91 and Ready line. Before a full suite, follow the tracker's pre-suite check.
5. On Windows, use Python 3.12+, Git/Git Bash and uv. Install/restore and test commands are in `ops/lead/README.md`; downloads are required for optional torch/model checks.

## Decisions

- External canon authority and approved recommendations: `docs/DECISIONS.md`, “External canon” and “Approved recommendations”.
- Meaning search settings and frozen-run policy: `docs/DECISIONS.md`, “Search by meaning”; evidence in `docs/MEASUREMENTS.md` §§1.1, 6 and `ops/lead/plan/wave-1239/`.
- The KURE-v3 trial is deferred, `e5-small` stays for meaning search, and the item is closed. [Lead decision of 2026-12-26](DECISIONS.md#kure-v3-practice-trial-deferred-e5-small-stays-lead-decision-2026-12-26)
- Lane ordering, 91-point Ready gate and review counts: `docs/WORKING-INSTRUCTIONS.md` and `ops/lead/plan/TRACKER.md`.
- Gate 1 accepted the search-speed package on `e44bb06`. See [Measurements, section 2.1](MEASUREMENTS.md#21-scale-by-file-count-kb_scalepy-synthetic-60-linesfile) and the [search-speed plan](../ops/lead/plan/search-speed/PLAN.md#review-round-h5-the-merge-and-the-gate-1-acceptance-on-dev-lead-2026-12-26-0952).

- Release rule (owner, 2026-12-26; replaces older text in `AGENTS.md` on `dev`): the approval step added waiting and no check, so passed checks now suffice for push, merge to `main` and release here. Any other transfer outside the lead PC, real data, hooks and settings still need the owner.
- Without an answer from the owner the lead takes the recommended option and goes on, except where this file or `AGENTS.md` requires the owner's yes.
- A merge takes only the commit that reviewers approved: 1 reviewer for docs only, otherwise 2 and the full suite. A new commit needs a new round.

## Open issues

- Common-word search on `e44bb06` had a median of 0.406 s CPU and 0.402 s wall on a busy PC with 1,000 invented files. Larger corpora were outside the measurement. The SS-3 gate and memory runs carry from `9d55be8`. NOT_RUN on merged `dev`: the SS-3 gate, the memory run, a profile, the static type check and live tests. See [Measurements, section 2.1](MEASUREMENTS.md#21-scale-by-file-count-kb_scalepy-synthetic-60-linesfile) and the [merged measurement record](../ops/lead/plan/results/gate1/measure-dev-e44bb06.jsonl).
- Browser walkthrough time pending; reviewer follow-ups: `docs/BACKLOG.md`; unmeasured items are in `docs/MEASUREMENTS.md` §8.
- The local Gemma trial is complete with 9/10 in each run ([Measurements, section 3](MEASUREMENTS.md#3-models-and-gpu)). No Hermes trial run has taken place. Steps 1 and 2 wait for the owner (Next steps, Q1).
- Owner decisions still needed before real data access or external transfer. Do not open sealed comparison answers.
- The full suite waits for the suite hold and the shared test lock on the lead PC (`_pkg/tools/suite_gap.sh` can open a gap).
- The guard hook on the lead PC counts a mere mention of a file name as polling. A fix changes a hook, so it needs the owner's yes.
- Not checked: whether the subagent default (Sonnet, set 2026-12-26 with the owner's yes) takes effect.
- Tool versions on the lead PC, checked 2026-12-26: Claude Code 2.1.358, Git for Windows 2.56.1.windows.2, PeerHub 0.47.20. Later versions need a new yes from the owner.

## Next steps

1. `main` follows `dev` by fast-forward since 2026-12-27; no tag and no release. Before a first release, record its scope and run the install, upgrade and external-drive checks (all NOT_RUN).
2. **Q1, waiting for the owner.** Start Hermes trial steps 1 and 2 only after the owner approves the trial and its residual risks, confirms the exact live-home path, and confirms that live Hermes and all scheduled or automatic starts will stay idle throughout the trial. See [Steps 1 and 2, section 6](../ops/lead/plan/hermes-trial/STEP12.md#6-owner-decisions) for the full start gate. The plan scored 100/100 and the fake endpoint passed its self-check. No Hermes trial run has taken place (NOT_RUN). Once approved, build the invented base, then run the plumbing check against the fake endpoint on 127.0.0.1. The search comparison ([Measurements, section 1.2](MEASUREMENTS.md#12-other-quality-and-parity-checks)) and the note checker for step 3 are complete. Step 4 needs the local model, and step 5 (checks and report, no model) follows it. The real link is not approved.

After each step record measurements and decisions in their canonical docs, then update tracker, resume and this handoff.
