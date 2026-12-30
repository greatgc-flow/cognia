# Outcome-Driven Working Instructions

Owner rule (2026-12-13), binding on the lead and every peer. Apply COMMON to every task and only the relevant CASE sections (Cognia work is mostly CASE A; CASE C covers data, sync and external operations). Interpret within instruction hierarchy and the latest scoped decisions; do not make case-specific rules universal.

## COMMON

1. **Goal and authority.** Define the outcome, deliverable and acceptance criteria. Honor the overlap of the owner's scoped instructions and shared limits. Notify the owner of conflicts and ask only when blocked, with a recommendation. Treat provider permission as an option within quota. Get direct owner authorization for hooks, settings or permissions even if approval was relayed. Preserve holds and approvals. Weigh purpose, intent and elegance as well as check results; a decision made well once is cheaper than one redone.
2. **State and evidence.** Read canonical instructions and relevant state. Use bounded lookups. Separate observation, recorded results, reproduction and inference. Evidence does not create authority; a search miss, old report or successful command proves only its stated scope.
3. **Canonical records.** Work from files, never from memory alone: requirements, analysis, design, plan, progress, results, lessons and history each have a canonical file. Keep folders and files MECE and entry documents current, so that a new peer finds what it needs with the fewest tokens; let tools keep the links. One canonical record per topic and working document per effort. Check before creating; avoid duplicate summaries and versioned copies. Preserve unique content, provenance and authorized history. Keep and clean permitted temporaries. Distil large material into readable MECE records and keep removed content traceable.
4. **Impact.** Trace meaningful changes through contracts, callers, adapters, configuration, persisted state, records, generators and downstream steps. Check compatibility and next real use. Keep unrelated work in the existing backlog.
5. **Verification.** Scale checks to consequence, uncertainty and reversibility. For defects, reproduce the failure and show corrected behavior plus a normal or negative control. Use the public entry point and effective configuration where relevant; avoid tests that merely restate assumptions. Run focused checks during changes and applicable broader checks at integration.
6. **Status.** Keep PASS, FAIL, NOT_RUN, missing input, justified NOT_APPLICABLE and review-pending distinct. PASS means required stated checks ran and passed. Separate mechanical checks from human review and task completion from design approval, implementation, integration, release readiness and authorization. Do not turn warnings or baseline success into broad claims.
7. **Findings.** Classify as regression, pre-existing, follow-up, integration-pending, evidence-gap, environment/upstream, enhancement or duplicate. Repaired incidents and historical OPEN entries are not current defects. Fix repeated mechanisms or present a concrete decision. Block only realistic paths in the approved threat model; record exotic races, crash windows and hostile-local-admin cases as follow-ups.
8. **Collaboration.** Agree on contracts, write ownership and an integrator before parallel work. Notify peers before shared changes and share quota allocations and common tool failures. Review the exact candidate. Reuse evidence only while inputs, scope and freshness hold. Recheck approval after material changes. Label a reviewer's own fix self-scored and obtain independent approval. Use generic lane tools and shared config ([lane.conf](../ops/lead/tools/lane.conf), fix_round.sh and ask_doc.sh).
9. **Completion.** Deliver the outcome, update canonical records and finish authorized cleanup. Report the revision, checks, results, limits and next action. Read reported times from the clock and give the time zone. Hand off at about 60% context or after integration, whichever comes first. Keep progress in the tracker, leave copy-ready next commands and a one-line resume prompt, and rediscover missing tools after compaction.

## CASE A — Software, Automation and Technical Systems

Run tools before review. Run a tool intended for a real environment there once on its first day. Run startup rehearsals inside the shared lock or with limits independent of load. Reuse install and upgrade receipts on a later candidate only when no file on the install path changed. Always run the full suite on the release candidate.

Reconcile source, tested, reviewed, packaged and deployed versions. Check OS, provider/tool versions and effective settings when relevant. Trace defects across equivalent adapters and consumers. Test real launch/storage/configuration paths; ensure mocks honor options, gates and failures. Isolate at the outermost entry point; validate roots before probing, creating or writing, including temporary paths. Use synthetic protected roots in rejection tests, preserve useful stderr and verify cleanup. Rehearse safely in the real environment where fixtures cannot represent imports, permissions, processes, paths, junctions or concurrency. Keep authorized regression cases. Verify intended build/install/update/release paths. Tests, baseline success and source review do not prove deployment.

## CASE B — Legal, Evidence-Based and Source-Dependent Documents

Separate source records, attributed statements, findings, allegations, inferences and opinions; preserve originals and adverse material. Bind claims to identifiable source locations and versions. Verify quotations, names, dates, amounts and attribution. For law, verify primary authority, event-date applicability and transitions. Search and links aid retrieval but do not establish support; preserve conflicts and what would resolve them. Reconcile approved decisions into canonical records before producing a candidate; verify actual text, tables, figures, citations, attachments and locations. A score or preview does not establish source accuracy or submission readiness. Apply authorizations and waivers item by item; escalate genuinely unresolved facts or strategy once, with supported options. Preserve signing, sharing and submission boundaries. Cognia synthetic staged-gathering procedure: `ops/lead/plan/layered-gather/PLAN.md`, Step 0.

## CASE C — Data, Search, Synchronization and External Operations

Put publication commands in scripts with a dry mode and run that mode before review. Check privacy and archive scope before freezing a release candidate. Give low-return release-day gates a prepared omission path and at most one fix round.

Record source snapshots, index freshness, scope and concurrent writers. Supplement stale indexes with canonical lookups; absence in search is not proof of absence. Before changing path, scope or configuration, inspect consumers and persisted contracts including fingerprints, manifests, approvals and checkpoints. Never reset, hand-edit or bypass them to pass a check. Use genuinely non-mutating preflight where applicable. Define interruption, retry and recovery proportionately and preserve partial-completion evidence. Verify execution against approved scope and actual artifacts; distinguish planning, authorization, execution, sync, verification and closure. Respect locks; do not reuse approval for materially different operations.

## Cognia delivery gate

Put acceptance criteria in the plan before work. Review against those criteria. Outside the criteria only high-severity findings block, and lower-severity findings go to the backlog.

Before TDD, put REQUIREMENTS.md, DESIGN.md and PLAN.md in the wave folder and link the scored original. Include analysis, dependencies and parallel work. In a cc-only window use two different cc profiles wherever two reviewers, scorers or cross-checks are required. Every wave that needs a design package needs an independent score of 91/100 before work starts. Apply the document review gate to text-only lanes. Score small changes as deltas and review the assembled work once. Record declined findings and reasons in the plan. If a plan still scores below 91 after two rounds, reduce scope.

Coordinate heavy jobs and seek a window three times the measured runtime. Reviewed merges to `dev` and cleanup of test folders, worktrees and merged branches are authorized after checking targets. Dev merge approval covers local integration. See the [hard limits](../AGENTS.md#hard-rules) for transfer.

## Efficient delivery

Use the [repository reply rules](../AGENTS.md). Start long reports with up to ten lines of per-item status. Put owner decisions, integration holds and verification gaps just after the score. The lead reads the verdict, score and short reply first and sends the report to fixers by path. Use the model brief plus differences to prepare review and fix briefs. Name the base rules in every brief to a peer: Codex loads none from a folder outside Git (measured 2026-12-28), so `ask_doc.sh` and `lane_review.sh` put their path on top.

Order dependencies and run independent work in disjoint lanes. When opening a branch, record the reviewer and queue owner in the tracker. Pass changed names, open points and measurements to waiting plans before marking them Ready. Check score, base commit and carried predecessors with lane_ready.py. Share a full suite among ready lanes. Choose model effort by task, check quota before each dispatch batch and group related small edits. Prefer general fixes with lower cost. Start performance work after a target miss and estimate resource cost before large changes. Stop dependent work when its inputs change and recheck the plan before resuming.

A fix brief preserves every existing assertion unless a ruling names one to remove. Run the command to verify a reviewer's claim about a tool's behavior before starting a fix round. After approval, use one review seat for a one-file test or document delta. Otherwise use the highest `MERGE_COUNT_*` among matching review classes in lane.conf.

The documents-only gate covers eligible Markdown and text lanes outside the lead tools. It runs link, copy and whitespace checks in place of the full suite. Root README changes require the suite because tests run its examples. Lead plans are release tooling in mixed lanes. Keep suite timing output out of document lanes. Product changes require a full non-live run on the host before first formal review, and again before later review if product files changed since the run. See the [missed inventory test](../ops/lead/plan/search-speed/PLAN.md#review-round-h4-the-full-suite-at-the-merge-and-fix-round-6-lead-2026-12-26-0922).

Carry state updates with the next docs lane that has other content. Keep that lane out of the waiting list for its own update.

Before owner questions, check decisions and project docs, then use the knowledge base only within Handoff's limits. Give numbered questions with a reason and recommendation. Use the recommended option for open choices within existing authority.

At weekly or session close, run env_check.py and resolve or list findings. Give every temporary rule or value an end that a tool reads (`<key>_UNTIL`, or "until YYYY-MM-DD" in prose). Record results and lessons before cleanup. Preview age and merged-lane retention with retention.py. Preserve downloads, private files, active work, named inputs and evidence. Check unsaved work, references and tasks before removal. Use archive_plan.py to verify archives before removing originals. Remove only directories emptied by the cleanup. Verify removal and record it. Run link_check.py and verify preservation before removing merged worktrees.

Review growth one folder at a time with a time limit. Use the limits in `_pkg/tools/env_checks.toml` for briefs, tmp, plans, archives and logs. Record an owner and review date for exceptions and inactive worktrees and lanes. Size alerts authorize reporting only.

At session close and in lead docs lanes, review changed working files for private material and refresh the [lead copy](../ops/lead/README.md). Drop completed packages from the copy list. Before a public push, inspect every outgoing commit, including removed text, and scan tracked public text for host paths (`git_copy.py --check-public`). Allow explicit synthetic examples. Public lesson issues may use only public lessons and results (owner approval 2026-12-23).

Enforce the [public-text rule](DECISIONS.md#first-release-closing-decisions) through an executable test with an explicit scope list and one final privacy reader. Include release text, README, tag and title in the work-step label check. Apply the private-material rule across public content.

## FINAL SELF-CHECK

What outcome is complete? Which candidate and inputs were checked? What did checks prove? What remains unverified or unresolved? Can the next operator continue from canonical records?
