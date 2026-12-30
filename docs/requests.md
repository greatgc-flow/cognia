# Collected requests

The ordered list of open steps and of what the owner is asked. State: [Handoff](HANDOFF.md). Remove a step when its result is recorded.

## To do, in this order

| # | Step | How | Done when |
|---|---|---|---|
| 10 | Rest of the tool update: package of the shared standard (17 files: base rules for every peer, hooks and limits moved to the project) | Passed twice on a copy (43 and 65 checks, no new environment finding, undo exact). Then: yes of the owner, apply, disk check, one restart, live gate | [R1](#collected-for-the-next-start) answered and the gate passed |
| 13 | Routing rule "pace of cc below the others" | Draft in `_pkg/plan/cc-pace-gate` repaired and approved on copies (reviews 80, then 95 on the delta; three small points closed; tests 105/0, self-tests 44/0 and 342/0 on a copy). Files and install steps in `CHANGES.md` there; install after step 10 | Setting active in the lead's routing |
| 7 | Install and upgrade checks, then the external drive | Last run on 2026-12-30 on `51912f4`: install for Python 3.13 and upgrades 7 to 7 and 6 to 7 pass ([Measurements, section 2.4](MEASUREMENTS.md#24-whole-user-path-on-windows-cmd-one-run)). Open: all of them again on the release candidate, because shipped code changed since ([Backlog](BACKLOG.md#h-hermes-link-step-9-2026-12-30) 104), installs for 3.12 and 3.14 included; the external drive, which needs a USB drive from the owner (NOT_RUN) | Installs, upgrades and external-drive check pass on the release commit |
| 11 | Clean-up and self-improvement | Done: closed folders for walks, self-test in nine parts (337 checks, 228 s), lessons, old plans in two runs on 2026-12-30 (two verified archives in `_pkg/archive`, plan folder from 780 to 453 files; records in `_pkg/plan/env-audit-1228/OLD-PLANS-PROPOSAL.md`), retention defect repaired with a test. Open: clone proof on a quiet PC, the rest of the [scope](#scope-of-step-11-clean-up-and-self-improvement); the briefs folder stays 16 files over its limit, nothing due before 2027-01-13 | Each point done or listed with a reason |
| 9 | Read-only Hermes link with invented text | Merged: slice A, the reader, `596db75` (contract `2e14ca6`; plan `_pkg/plan/hermes-reader/PLAN.md`) slice B, its start as a program from a checkout, `98d09db` (plan `_pkg/plan/hermes-serve/PLAN.md`), and slice C, `4f10776`: a running session refuses once its export is withdrawn (plan `_pkg/plan/hermes-withdraw/PLAN.md`). The account kit (`lane/hermes-kit`) is withdrawn: four code review rounds and a failed design revision. A trial in the normal account and the large plan failed their checks; the [rest of that plan](../ops/lead/plan/hermes-link/PLAN.md) is an unapproved draft, no lane of it is dispatched. Left: the later slices one by one, each with its own small plan and score ([Backlog](BACKLOG.md#h-hermes-link-step-9-2026-12-30) 102). The launcher needs facts about Hermes first; live runs wait for [R7](#collected-for-the-next-start) (Windows Sandbox); the exporter waits for [R6](#collected-for-the-next-start) (its scope; the request is with the knowledge-base side). No live run of the link has happened | Trial with invented text passed; real access stays with the owner |

One line goes to the other sessions at start and end of each heavy run.

### Plan and time estimates (2026-12-28, 15:52)

Working time of the agents, parallel where the order allows, without waiting for the PC or the owner. Basis is this day's logs: a review 2 to 8 minutes, a fix round 8, the full suite 4, a merge with its queue 16 to 58. Everything else is an estimate.

| Step | Units and order | Parallel | Net time | Waits for |
|---|---|---|---|---|
| 10 rest | Guard and hand-over hook: design, red tests, change, review, install | Both at once | 30 to 45 min | Hook: the maintainer of the shared standard |
| 7a | Install and upgrade run, then evaluation and records | One slot, alone on the PC | 45 min | The agreed slot |
| 7b | External drive: review the draft, run, records | Review during 7a | 45 min | A USB drive |
| 11 | Three read-only audits (growth and leftovers; start from a clone and reading cost per role; lessons and records), one combined fix, one review, one clone proof | Audits may be prepared during 7a | 60 to 90 min | Steps 10 and 7a |
| 9 | Slices A, B and C merged on 2026-12-30; later slices one by one | One at a time | not estimated | A plan and score per slice; R6, R7 |

The total of about 7 to 9 hours of net time counted 4 to 5 hours for step 9, which did not hold. If an input of a running unit changes, the unit stops and its predecessor is finished and checked first.

**What cost too much, and the change**

| Seen on 2026-12-28 | Change | Expected effect (estimate) |
|---|---|---|
| Lead tools took four scored rounds (56, 71, 82, 90), the check runner four (48, 51, 88, 100): code was written before the acceptance points were settled | Half a page of design with acceptance points before each package, all findings in one pass | Two rounds instead of four: about 25 minutes and half of the review asks per package |
| Three small changes went through three merges with a full suite each | Approved changes that are ready together share one merge and one suite | One suite instead of three: 8 minutes less load, two queue waits less |
| A long job died with the session restart and left an empty log | No restart while a job runs; long jobs print a line per stage | No repeated 8-minute runs |
| The check runner passed its review with a mocked start and failed on the real PC at three start conditions, one after the other | A runner proves its start on the real PC, without a slot, before one is booked | No lost slot |
| The ag probe stood as a fixed step although it is needed only after a refusal | Check the need before a step is listed | One disturbance of other sessions less |

**Low return, not worked on unless the owner wants it:** low-ranked and unverified backlog rows (take them only when a lane touches the same file); the crash seen once in backlog 46 (wait for a second case); further tuning of overlapping permission rules, idle-clear checks and the skill list; a repeat of the speed gate while the search code is unchanged.

### Rest of step 10 (tool update)

Done on 2026-12-28: audit of rules, hooks, settings, permissions and lead tools; packages; new lead tools; start-up check of the base rules per provider ([Lessons](LESSONS.md#reviews-and-peers-peerhub)). Open:

1. PeerHub 0.47.24 with `annotated-types` 0.9.0 is installed in the lead's own environment (2026-12-28). `peerhub probe --live --only ag.read_only_tools` is needed only if a read-only ag ask is refused, and then only with the agreement of the sessions that share the configuration.
2. Q1 to Q4 are done and tested (see below).

### Scope of step 11 (clean-up and self-improvement)

The owner's points of 2026-12-28; each ends as done or as a proposal with a reason:

1. Tidy temporary folders, the workspace root and what would be deleted later anyway; check for folders and files that keep growing and propose how each is limited (`retention.py`, `env_check.py` growth limits).
2. The Git repository alone is enough to continue: complete what is missing and prove it with `clone_proof.py`. First split `merge_selftest.sh` (781 lines, one sequence) into parts that do not depend on each other, run them at the same time and give each its own time limit; the proof of 2026-12-28 ran into the limit of 1,200 s there.
3. Start reading with few tokens, per role (lead, writer, reviewer, scorer): purpose, scope, steps, checkpoints, closing, feedback. Check docs, onboarding and harness for gaps.
4. Packages and tools at the newest version at once; handle trouble when it appears.
5. Stop background processes and shells that nobody needs (only own ones, by id).
6. Record every lesson and measurement, or file it where it belongs, for example as an issue in the owner's peerhub repository.
7. Then refresh indexes and links and cross-check them.
8. When the input of running work changes: stop it, finish the predecessor, check again, go on.
9. Improve the environment from the findings.

## Collected for the next start

Answers can be given together, at any time:

| # | Question to the owner | Recommendation |
|---|---|---|
| R1 | Apply the package of step 10 to the live settings and lead tools, with one restart of Claude Code? | On hold, no answer needed yet: the maintainer's score is 86, four small points are open. Yes once it is 91 or more and our copy check has passed again; the knowledge-base session restarts first |
| R2 | A USB drive for the external-drive check | Any empty drive; the check writes only into its own folder |
| R3 | Licence, version and scope of the first release: decisions R3.1 to R3.6 in `_pkg/plan/release-1/PROPOSAL.md` | MIT; 0.1.0; promise the Windows knowledge-base functions only, the rest experimental; GitHub release only; tag, notes and source archive as a pre-release; finish and run the external-drive check |
| R4 | Is the sealed comparison set outside the folder for credentials? | Only the folder path is needed, to close it for walks |
| R5 | Delete the old work folders of the release checks on drive C (1.8 GB) | Not needed for the checks, the runner works beside them; deleting only frees the space. The lead's tool refuses; the command is in the session record |
| R6 | Step 9, exporter (Q9 of its plan): does the knowledge-base side take it on? It has the request and says the scope is your decision. Gates only the slice with the maintainer's exports | Yes, in line with the [decision of 2026-12-28](DECISIONS.md#hermes-link-and-release-checks-owner-decision-2026-12-28). A no: no real export; the trial goes on |
| R7 | Step 9, live runs (Q10): may agents start Windows Sandbox on this PC for runs with invented text, and do you agree to the clauses marked `P` in the plan? Gates only the live runs | Yes. A no: offline slices only, no live run |

The earlier step 9 questions (administrator session, closing whole data drives, a password, the link root) are withdrawn with the kit.

## Waiting for the owner

The owner approved the four proposals of 2026-12-28 on the same day:

| # | Change | State |
|---|---|---|
| Q1 | Read-deny rules for the folder for credentials | Done. An invented folder was refused to the read and search tools and to `cat` and `Get-Content`; a script that opens a file itself is not covered |
| Q2 | Forced branch deletion and `pip install` out of the automatic allow list | Done |
| Q3 | The hand-over hook shows the lead's private record only to a session registered as lead | Done and installed 2026-12-28 from the shared standard, as a setting per workspace. Scores 74, 88; the last finding was fixed by the maintainer with tests, not scored again. Checked here: an unregistered session gets only the command to register, a registered one the record. A real `/clear` is NOT_RUN |
| Q4 | The command guard tells files apart by full path; its hand-over notice matches the real way | Done and installed 2026-12-28, also registered for compactions. Scores 67, 84, 86; the last three findings are fixed and covered by tests (152 passed) and 14 real hook calls, not scored again |

Three more audit points need no change now: overlapping deny and ask rules, the idle-clear checks, the skill list.

Asked later, each with a recommendation: a USB drive when the external-drive check is ready; licence, version and scope of the first release after the checks; the first real export and the first real connection for Hermes after the trial with invented text ([Decisions](DECISIONS.md#hermes-link-and-release-checks-owner-decision-2026-12-28)).

## Standing requests of the owner

- Keep the PeerHub quota pace of cc below that of the other families, cx and so on (2026-12-28).
- Route work by live quota, not by a fixed profile. Take the recommended option without waiting; collect what is unclear and report it together.
- At a clean-up update packages and tools at once; record every lesson and measurement; keep the repository alone sufficient to continue.
- Finish a predecessor step completely before its successor starts.
