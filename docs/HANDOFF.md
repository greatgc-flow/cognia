# Cognia handoff

## State

- The lead closed the 50 MB rebuild item with the pilot and inferred projection in [Measurements §2.5](MEASUREMENTS.md#25-ingest-cost-by-line-count-pilot-for-the-50-mb-rebuild-item). The full run was NOT_RUN. The product follow-up is [Backlog item 86](BACKLOG.md#a-search-indexing--storage-publishpy-cataloguepy-lexicalpy-semantic_storepy).
- Git and merge receipts record the state of `dev`. The search-speed lane merged as `e44bb06` on 2026-12-26 after two approvals (94/100 and 99/100) and 4,216 passes in the full non-live suite at merge. See the [Gate 1 acceptance record](../ops/lead/plan/search-speed/PLAN.md#review-round-h5-the-merge-and-the-gate-1-acceptance-on-dev-lead-2026-12-26-0952). Earlier merges include ANSWERS, STORAGE, ROOTS, TIE-ORDER, BACKUP, FOLDER, README, HONEST and NEXTCMD (`6ed7e60`). Suite counts: [Measurements, section 4.2](MEASUREMENTS.md#42-full-non-live-suite-count-progression-selected-checkpoints). `pyright` and live tests are NOT_RUN. Nothing released.
- Waves 1243, 1241 and 1244 are complete. Whole user path ran on merged product (`docs/MEASUREMENTS.md` 2.4); M04 diagnostic remains. Install, upgrade and external-drive checks are NOT_RUN.
- Meaning-search practice measurement and one sealed run are complete; sealed results remain private and the aggregate figures are not published (owner decision of 2026-12-25, `docs/DECISIONS.md`).
- External canon remains read/propose only. Real knowledge-base files and private documents are not approved; synthetic data only.
- The smaller MCP tool schemas merged as `f1aee19` on 2026-12-27 after two approvals (91/100 and 96/100) and 4,233 passes in the full non-live suite: 242,885 bytes became 26,987 ([Measurements, section 3.2](MEASUREMENTS.md#32-size-of-the-mcp-tool-schemas-2026-12-27)).
- No product lane is open. `schema-type` ([plan](../ops/lead/plan/schema-type/PLAN.md)) is merged (`e28c1b6`), after `schema-inline` (`f0233fd`). Earlier lanes and scores are in the [tracker archive](../ops/lead/plan/archive/TRACKER-2026-12.md).
- `uv.lock` was updated on 2026-12-27 without a lane, as the owner asked (regex 2026.12.28, sse-starlette 4.0.3, typer 0.30.1). The MCP, web, CLI and contract tests passed (933 passed, 1 skipped). The full non-live suite passed on this lock file with the merge of `schema-inline` (4,249 passed, 9 skipped, 28 deselected).
- The lead tools (merge gate, review routing, repository copy with privacy gate, clone proof, retention, environment check) passed an independent re-review on 2026-12-25 (97 and 94) and run real lanes. NOT_RUN: the real suite-stop path. Follow-ups: [Backlog, lead tools](BACKLOG.md#f-lead-tools-re-review-of-2026-12-25).
- `6f957b5` (lock file) and `8d20e33` (docs, lead tools: one entry point per role, public-text check, growth limits) merged on 2026-12-26 after the full non-live suite (4,216 passed, 9 skipped each).

## How to continue

1. Clone with `git clone -b dev https://github.com/greatgc-flow/cognia` and compare Git history to this state. The lead may push, merge to `main` and release once the checks have passed (owner, 2026-12-26); no release is planned yet.
2. Follow `ops/lead/README.md` to install/restore lead files. In clone, `_pkg/X` maps to `ops/lead/X`; local private files are not in Git.
3. Read `ops/lead/briefs/resume.txt`, then open work and handover steps in `ops/lead/plan/TRACKER.md`. Read working rules before a lane; consult decisions, measurements or backlog only as needed.
4. Continue with the first open step under Next steps; the collected list is [requests](requests.md). Approvals stay valid on the same commit; a merge on a PC without the review receipts needs a new round ([why](../ops/lead/README.md#an-unmerged-lane)). New work requires written handover, refreshed plan, score >=91 and Ready line. Before a full suite, follow the tracker's pre-suite check.
5. On Windows, use Python 3.12+, Git/Git Bash and uv. Install/restore and test commands are in `ops/lead/README.md`; downloads are required for optional torch/model checks.

## Decisions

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
- The local Gemma trial is complete with 9/10 in each run ([Measurements, section 3](MEASUREMENTS.md#3-models-and-gpu)). Hermes trial steps 1 to 3 are done. A short trial of step 4 with a real local model (2026-12-27) got no accepted `kb_search`: the model sees our request fields without their types, and a refusal without its reason. The second short trial, on `2e0f5b3`, got 4 accepted `kb_search` and 6 refused `kb_read` ([STEP4, Runs](../ops/lead/plan/hermes-trial/STEP4.md#runs)); the cause, three fields without a type, is removed by `schema-type`. The full step 4 and step 5 are NOT_RUN.
- Owner decisions still needed before real data access or external transfer. Do not open sealed comparison answers.
- The full suite waits for the suite hold and the shared test lock on the lead PC (`_pkg/tools/suite_gap.sh` can open a gap).
- The guard hook on the lead PC no longer counts a mere mention of a file name (fixed 2026-12-27 with the owner's yes; [env check](../ops/lead/tools/ENV-CHECK.md)).
- Not checked: whether the subagent default (Sonnet, set 2026-12-26 with the owner's yes) takes effect.
- Tool versions on the lead PC, checked 2026-12-27: Claude Code 2.1.358, Codex 0.180.0, Git for Windows 2.56.1.windows.2, uv 0.14.0 and Node.js 26.15.1 installed; PeerHub 0.47.20. PeerHub 0.47.22 is not installed yet: `peerhub update --plan` was blocked by running asks of other projects that share the store. Update rule: `docs/DECISIONS.md`, last section.

## Next steps

1. `main` follows `dev` by fast-forward since 2026-12-27; no tag and no release. Before a first release, record its scope and run the install, upgrade and external-drive checks (all NOT_RUN).
2. Hermes trial steps 1 and 2 passed on 2026-12-27, approved by the owner on that day ([Measurements, section 3.1](MEASUREMENTS.md#31-hermes-plumbing-check-2026-12-27-product-9b673c6-invented-text-fake-model)). The smaller tool schemas that step 4 waited for are merged.
3. The owner ended the pause on 2026-12-27 at 14:03. Hermes trial step 4, allowed by the owner on 2026-12-27 (local model, invented text). Lane `schema-inline` ([plan](../ops/lead/plan/schema-inline/PLAN.md): resolved tool schemas and readable refusals) is merged (`f0233fd`, reviews 92 and 97, full non-live suite 4,249 passed). The follow-up `schema-type` gives the last untyped fields a type and is merged too (`e28c1b6`, reviews 97 and 97, 4,277 passed). The order of the steps, the commands, the owner's collected requests and the open questions are in [requests](requests.md). The real link is not approved.

After each step record measurements and decisions in their canonical docs, then update tracker, resume and this handoff.
