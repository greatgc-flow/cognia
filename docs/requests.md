# Collected requests

The ordered list of open steps and of what the owner is asked. State: [Handoff](HANDOFF.md). Remove a step when its result is recorded.

## To do, in this order

| # | Step | How | Done when |
|---|---|---|---|
| 10 | Tool update (owner order of 2026-12-28, first) | [Rest of step 10](#rest-of-step-10-tool-update) | Every line there done or put to the owner |
| 7 | Install and upgrade checks, then the external drive | The runner passed its review ([guide](../ops/lead/plan/user-path/RELEASE-RUN.md)); run it on the frozen `dev` head in an agreed PC slot (about 35 minutes, estimate; package downloads into throwaway environments are approved), then ask for the drive | Results in Measurements, release scope proposed to the owner |
| 11 | Clean-up and self-improvement (same order, second; starts only when step 10 is complete) | [Scope of step 11](#scope-of-step-11-clean-up-and-self-improvement) | Each point done or listed with a reason |
| 9 | Read-only Hermes link with invented text | Plan approved (96/100, [plan](../ops/lead/plan/hermes-link/PLAN.md)); work in the findings of its last score, then the lanes, after the release checks | Trial with invented text passed; real access stays with the owner |

One line goes to the other sessions at start and end of each heavy run.

### Rest of step 10 (tool update)

Done on 2026-12-28: audit of rules, hooks, settings, permissions and lead tools; packages; new lead tools; start-up check of the base rules per provider ([Lessons](LESSONS.md#reviews-and-peers-peerhub)). Open:

1. PeerHub 0.47.20 to 0.47.24 with `annotated-types` 0.9.0, only in the lead's own environment. Every session that shares the store must have no ask running: agree a quiet moment with the other sessions, then `peerhub update --plan`, apply, `peerhub diag health`, `peerhub diag --plan`. No migration is needed. Before the first read-only ag ask run `peerhub probe --live --only ag.read_only_tools` once, but only after the other sessions agree: older clients that share the configuration then refuse such asks.
2. The four proposals Q1 to Q4 below, after the owner's answer. Test each with harmless files first.

### Scope of step 11 (clean-up and self-improvement)

The owner's points of 2026-12-28; each ends as done or as a proposal with a reason:

1. Tidy temporary folders, the workspace root and what would be deleted later anyway; check for folders and files that keep growing and propose how each is limited (`retention.py`, `env_check.py` growth limits).
2. The Git repository alone is enough to continue: complete what is missing and prove it with `clone_proof.py`.
3. Start reading with few tokens, per role (lead, writer, reviewer, scorer): purpose, scope, steps, checkpoints, closing, feedback. Check docs, onboarding and harness for gaps.
4. Packages and tools at the newest version at once; handle trouble when it appears.
5. Stop background processes and shells that nobody needs (only own ones, by id).
6. Record every lesson and measurement, or file it where it belongs, for example as an issue in the owner's peerhub repository.
7. Then refresh indexes and links and cross-check them.
8. When the input of running work changes: stop it, finish the predecessor, check again, go on.
9. Improve the environment from the findings.

## Waiting for the owner

Asked on 2026-12-28, no answer yet (hooks, settings and permissions change only with the owner's yes; recommendation: yes to all four):

| # | Today | Proposed |
|---|---|---|
| Q1 | The folder for credentials is forbidden in the rules only; the Claude settings do not block it | Add read-deny rules for it |
| Q2 | Forced branch deletion and `pip install` run without any check | Take both out of the automatic allow list; push and issues stay |
| Q3 | Every interactive session in the workspace is treated as the lead by the hand-over hook and may see the lead's private record | Show it only to a session registered as lead |
| Q4 | The command guard counts different logs with the same file name as one, and its hand-over notice does not match the real way | Tell files apart by full path, correct the notice |

Three more audit points need no change now: overlapping deny and ask rules, the idle-clear checks, the skill list.

Asked later, each with a recommendation: a USB drive when the external-drive check is ready; licence, version and scope of the first release after the checks; the first real export and the first real connection for Hermes after the trial with invented text ([Decisions](DECISIONS.md#hermes-link-and-release-checks-owner-decision-2026-12-28)).

## Standing requests of the owner

- Route work by live quota, not by a fixed profile. Take the recommended option without waiting; collect what is unclear and report it together.
- At a clean-up update packages and tools at once; record every lesson and measurement; keep the repository alone sufficient to continue.
- Finish a predecessor step completely before its successor starts.
