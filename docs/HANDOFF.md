# Cognia handoff

## State

- **Newest, 2026-12-30.** `dev` = `3b4e82c` plus the docs commits that record it; `main` follows `dev` by fast-forward; no tag, no release. Step 9 slices A, B, C and the first exporter slice HE1 (`20835ae`) are merged ([requests](requests.md#to-do-in-this-order), step 9). Invented data and Windows only; nothing about isolation, Hermes or a model, and no live run. The account kit is withdrawn, never merged. The owner decided the [exporter split](DECISIONS.md#exporter-split-and-decisions-store-owner-decision-2026-12-30) and the [first release](DECISIONS.md#first-release-owner-decision-2026-12-30). Follow-ups: [Backlog](BACKLOG.md#h-hermes-link-step-9-2026-12-30).
- Release checks on `51912f4` (2026-12-30): install for Python 3.13 and upgrades 7 to 7 and 6 to 7 PASS; installs for 3.12 and 3.14 passed only on `0384d6a`. Shipped code changed since (backlog 104). The external-drive check is a draft, NOT_RUN, and is now reduced ([Decisions](DECISIONS.md#first-release-owner-decision-2026-12-30); [Measurements, section 2.4](MEASUREMENTS.md#24-whole-user-path-on-windows-cmd-one-run)).
- Search-speed package: merged as `e44bb06` on 2026-12-26 ([Gate 1 record](../ops/lead/plan/search-speed/PLAN.md#review-round-h5-the-merge-and-the-gate-1-acceptance-on-dev-lead-2026-12-26-0952); suite counts: [Measurements, section 4.2](MEASUREMENTS.md#42-full-non-live-suite-count-progression-selected-checkpoints)). `pyright` (not installed) and live tests are NOT_RUN.
- Waves 1241, 1243, 1244 complete (M04 diagnostic remains; user path: `docs/MEASUREMENTS.md` 2.4).
- Meaning-search practice measurement and one sealed run are done; sealed results stay private, figures unpublished (owner decision of 2026-12-25, `docs/DECISIONS.md`).
- External canon remains read/propose only. Real knowledge-base files and private documents are not approved; synthetic data only.
- No product lane is open. `schema-type` ([plan](../ops/lead/plan/schema-type/PLAN.md)) is merged (`e28c1b6`), after `schema-inline` (`f0233fd`). Earlier lanes and scores are in the [tracker archive](../ops/lead/plan/archive/TRACKER-2026-12.md).
- Lead tools: earlier re-review 97 and 94 (2026-12-25). NOT_RUN: the real suite-stop path. [Backlog](BACKLOG.md#f-lead-tools-re-review-of-2026-12-25). Since 2026-12-30 every peer ask starts with a shared base text (`823898f`). The owner accepted that change of the lead PC's working rules after a gate of checks; gaps: no probes from before it (a file comparison stands in), and older sessions keep the old rules until restarted. Three guard fixes: `3b4e82c` (cx 88, then 95).

## How to continue

1. Clone with `git clone -b dev https://github.com/greatgc-flow/cognia` and compare Git history to this state. The lead may push, merge to `main` and release once the checks have passed (owner, 2026-12-26); no release is made yet.
2. Follow `ops/lead/README.md` to install/restore lead files. In a clone, the files of `_pkg/` are under `ops/lead/`; local private files are not in Git.
3. Read `ops/lead/briefs/resume.txt`, then open work and handover steps in `ops/lead/plan/TRACKER.md`. Read working rules before a lane; consult decisions, measurements or backlog only as needed.
4. Continue with the first open step under Next steps; the collected list is [requests](requests.md). Approvals stay valid on the same commit; a merge on a PC without the review receipts needs a new round ([why](../ops/lead/README.md#an-unmerged-lane)). New work requires written handover, refreshed plan, score >=91 and Ready line. Before a full suite, follow the tracker's pre-suite check.
5. On Windows, use Python 3.12+, Git/Git Bash and uv. Install/restore and test commands are in `ops/lead/README.md`; downloads are required for optional torch/model checks.

## Decisions

- Why the lead tools and checks work as they do: [lead decision of 2026-12-28](DECISIONS.md#lead-tools-and-checks-lead-decision-2026-12-28).
- External canon authority and approved recommendations: `docs/DECISIONS.md`, “External canon” and “Approved recommendations”.
- Meaning search settings and frozen-run policy: `docs/DECISIONS.md`, “Search by meaning”; evidence in `docs/MEASUREMENTS.md` §§1.1, 6 and `ops/lead/plan/wave-1239/`.
- The KURE-v3 trial is deferred, `e5-small` stays for meaning search, and the item is closed. [Lead decision of 2026-12-26](DECISIONS.md#kure-v3-practice-trial-deferred-e5-small-stays-lead-decision-2026-12-26)
- Lane ordering, 91-point Ready gate and review counts: `docs/WORKING-INSTRUCTIONS.md` and `ops/lead/plan/TRACKER.md`.

- Release rule (owner, 2026-12-26): passed checks suffice for push, merge to `main` and release here. Any other transfer outside the lead PC, real data, hooks and settings still need the owner.
- Without an answer from the owner the lead takes the recommended option and goes on, except where this file or `AGENTS.md` requires the owner's yes. A pause ends only with the owner's word.
- A merge takes only the commit that reviewers approved; a new commit needs a new round. Review counts and suite: Working Instructions, Efficient delivery.

## Open issues

- Common-word search: measured on `e44bb06`; larger corpora and several checks on merged `dev` are NOT_RUN ([Measurements, section 2.1](MEASUREMENTS.md#21-scale-by-file-count-kb_scalepy-synthetic-60-linesfile)).
- Browser walkthrough pending; follow-ups: `docs/BACKLOG.md`; unmeasured items are in `docs/MEASUREMENTS.md` §8.
- The local Gemma and Hermes trials are done ([Measurements, section 3](MEASUREMENTS.md#3-models-and-gpu)).
- Owner decisions still needed before real data access or external transfer. Do not open sealed comparison answers.
- No exporter or link slice refuses real text in code; that rests on the rule that a run over real entries needs its own design and the owner's yes.
- The full suite waits for the suite hold and the shared test lock on the lead PC (`_pkg/tools/suite_gap.sh` can open a gap).
- Guard hook on the lead PC: what it counts and its last score are in [requests](requests.md#waiting-for-the-owner) Q4; [env check](../ops/lead/tools/ENV-CHECK.md).
- PeerHub could not read the cc weekly quota after the reset of 2026-12-29 (peerhub issue #1453); until that is fixed the lead lists cc seats last in its local routing setting.
- Not checked: whether the subagent default (Sonnet, set 2026-12-26 with the owner's yes) takes effect.
- Lead PC tool versions and clone proofs: [Measurements, section 4.3](MEASUREMENTS.md#43-lead-tool-checks-2026-12-25-after-fix-round-1d-windows-git-bash). Open: the ag probe ([requests](requests.md#rest-of-step-10-tool-update)) and a clone-proof repeat (step 11).

## Next steps

The order is the list in [requests](requests.md#to-do-in-this-order). Step 9 goes on only slice by slice, each with its own small plan and score ([Backlog](BACKLOG.md#h-hermes-link-step-9-2026-12-30) 102); after a plan revision the next exporter slices are HE2 to HE7 with invented data (HE8 needs the knowledge-base side), the launcher needs facts about Hermes, and the owner's question R7 gates the live run only. `main` follows `dev` by fast-forward since 2026-12-27. A first release (0.1.0, MIT, GitHub pre-release) is next to be prepared, not started: `_pkg/plan/release-1/PROPOSAL.md`, section 4 from step 2; it waits for a licence file, the release checks on a later release commit and the reduced drive check, or the statement that it was not done; the first real export and the first real connection of Hermes wait for the owner ([Decisions](DECISIONS.md#hermes-link-and-release-checks-owner-decision-2026-12-28), [first release](DECISIONS.md#first-release-owner-decision-2026-12-30)).

After each step record measurements and decisions in their canonical docs, then update tracker, resume and this handoff.
