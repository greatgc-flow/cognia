# Outcome-Driven Working Instructions

Owner rule (2026-12-13), binding on the lead and every peer. Apply COMMON to every task and only the relevant CASE sections (Cognia work is mostly CASE A; CASE C covers data, sync and external operations). Interpret within instruction hierarchy and the latest scoped decisions; do not make case-specific rules universal.

## COMMON

1. **Goal and authority.** Define the outcome, deliverable and acceptance criteria. Honor the overlap of the owner's scoped instructions and shared limits. Notify the owner of conflicts and ask only when blocked, with a recommendation. Treat provider permission as an option within quota. Get direct owner authorization for hooks, settings or permissions even if approval was relayed. Preserve holds and approvals. Weigh purpose, intent and elegance as well as check results; a decision made well once is cheaper than one redone.
2. **State and evidence.** Read canonical instructions and relevant state. Use bounded lookups. Separate observation, recorded results, reproduction and inference. Evidence does not create authority; a search miss, old report or successful command proves only its stated scope.
3. **Canonical records.** Work from files. Keep one canonical record per topic and one working document per effort. Keep entry pages current and use tools to maintain links. Check for an existing record before creating one. Distil requirements, analysis, design, plan, progress, results, lessons and history without losing unique content, provenance or traceability. Clean permitted temporaries.
4. **Impact.** Trace meaningful changes through contracts, callers, adapters, configuration, persisted state, records, generators and downstream steps. Check compatibility and next real use. Keep unrelated work in the existing backlog.
5. **Verification.** Scale checks to consequence, uncertainty and reversibility. For defects, reproduce the failure and show corrected behavior plus a normal or negative control. Use the public entry point and effective configuration where relevant; avoid tests that merely restate assumptions. Run focused checks during changes and applicable broader checks at integration.
6. **Status.** Keep PASS, FAIL, NOT_RUN, missing input, justified NOT_APPLICABLE and review-pending distinct. PASS means required stated checks ran and passed. Separate mechanical checks from human review and task completion from design approval, implementation, integration, release readiness and authorization. Do not turn warnings or baseline success into broad claims.
7. **Findings.** Classify as regression, pre-existing, follow-up, integration-pending, evidence-gap, environment/upstream, enhancement or duplicate. Repaired incidents and historical OPEN entries are not current defects. Fix repeated mechanisms or present a concrete decision. Block only realistic paths in the approved threat model; record exotic races, crash windows and hostile-local-admin cases as follow-ups.
8. **Collaboration.** Agree on contracts, write ownership and integration before parallel work. Notify peers before shared changes and share quota allocations and tool failures. Review the exact candidate and reuse evidence only within its inputs, scope and freshness. Recheck material changes. Label a reviewer's own fix self-scored and get independent approval. Use generic lane tools and [shared config](../ops/lead/tools/lane.conf).
9. **Completion.** Deliver the outcome, update canonical records and clean up. Log per-stage records only in HANDOFF and DECISIONS. Record measurements at a release or milestone. Report revision, checks, results, limits and next action. Read times from the clock and give the time zone. Hand off at about 60% context or after integration, whichever comes first. Keep the tracker current at handoff, leave copy-ready commands and a one-line resume prompt, and rediscover tools after compaction.

## CASE A — Software, Automation and Technical Systems

Run tools before review. A Windows cx peer runs the touched tests without `--basetemp`, the lead what stays NOT_RUN. Private one-shot tools require a real run and tests. Run tools for a real environment there on day one. Rehearse startup inside the shared lock or with load-independent limits. Reuse install and upgrade receipts only if the install path is unchanged. Always run the full suite on the release candidate.

Reconcile source, tested, reviewed, packaged and deployed versions. Check relevant OS, provider, tool versions and effective settings. Trace defects across adapters and consumers. Test launch, storage and configuration paths with mocks that honor options, gates and failures. Isolate at the outer entry point and validate roots before probing or writing, including temp paths. Use synthetic protected roots in rejection tests, keep useful stderr and verify cleanup. Rehearse where fixtures miss imports, permissions, processes, paths, junctions or concurrency. Keep authorized regression cases and verify intended build, install, update and release paths. Verify deployment directly.

## CASE B — Legal, Evidence-Based and Source-Dependent Documents

Separate and preserve source records, attributed statements, findings, allegations, inferences, opinions, originals and adverse material. Bind claims to source locations and versions. Verify quotes, names, dates, amounts and attribution. For law, verify primary authority, dates, applicability and transitions. Use search and links to find evidence, then inspect the sources and preserve unresolved conflicts and what would settle them. Reconcile decisions in canonical records before preparing a candidate. Verify text, tables, figures, citations, attachments, locations and submission readiness directly. Apply authorizations and waivers item by item. Escalate unresolved facts or strategy once with supported options. Respect signing, sharing and submission limits. Staged gathering: `ops/lead/plan/layered-gather/PLAN.md`, Step 0.

## CASE C — Data, Search, Synchronization and External Operations

Put publication commands in scripts with a dry mode and run that mode before review. Check privacy and archive scope before freezing a release candidate. Give low-return release-day gates a prepared omission path and at most one fix round.

Record source snapshots, index freshness, scope and writers. Check canonical sources when indexes are stale and verify search misses. Before path, scope or configuration changes check consumers, fingerprints, manifests, approvals and checkpoints. Never reset, hand-edit or bypass them to pass a check; use non-mutating preflight where applicable. Define interruption, retry and recovery proportionately. Preserve partial evidence. Verify artifacts and scope, distinguishing planning, authorization, execution, sync, verification and closure. Respect locks and recheck approval when operations materially change.

## Cognia delivery gate

Write acceptance criteria before work and review against them. A finding outside acceptance blocks only for a realistic single fault within the approved threat model. Put other findings in the backlog. After two review rounds with new findings of one class, stop patching and write a state design first.

Before TDD, prepare REQUIREMENTS.md, DESIGN.md and PLAN.md with analysis, dependencies, parallel work and a link to the scored original. Write a state table before coding any slice with durable state. Designs needing a package require an independent score of at least 81 with no blocking finding. Cut scope after two failing plan rounds. Score small changes as deltas, review assembly once and record declined findings and reasons.

Coordinate heavy jobs and seek a window three times the measured runtime. Reviewed merges to `dev` and cleanup of test folders, worktrees and merged branches are authorized after checking targets. Dev merge approval covers local integration. See the [hard limits](../AGENTS.md#hard-rules) for transfer.

## Efficient delivery

Follow the [repository reply rules](../AGENTS.md). Start long reports with up to ten status lines. After the score give decisions, holds and evidence gaps. Lead reads verdict, score and reply first, then sends the report path to fixers. Use brief templates and deltas. Peer launchers prepend [PEER_BASE](../ops/lead/workspace/PEER_BASE.md). For manual asks, include the base and name project rules that the provider cannot load.

Sequence dependencies and isolate parallel lanes. On branch creation record reviewer and queue owner. Pass changed names, open points and measurements to waiting plans before marking Ready. Check score, base and predecessors with lane_ready.py. Share suites across ready lanes. Match model effort to work, check quota before dispatch batches and group small related edits. Prefer lower-cost general fixes. Start performance work after a target miss and estimate the cost of large changes. Stop dependent work when inputs change and recheck before resuming.

Keep all assertions unless a ruling names one to remove. Verify claims about tool behavior by command before a fix round. Documents and product slices take one review seat, with two at product assembly. Safety, data loss and release output take two seats. For a one-file test or document delta after approval use one seat. A reviewer must be a different model or a separate agent that did not write the material. Seats may use the same provider. Private one-shot tools are exempt from scoring.

Eligible Markdown and text lanes outside lead tools use link, copy and whitespace checks. Root README examples require the full suite. Lead plans in mixed lanes count as release tooling. Keep suite timings out of document lanes. When a lane touches a shipped module, include the full suite's repository guards in its first focused run. Run the full non-live suite before the first formal product review and before later review if product files changed.

Carry state updates with the next docs lane that has other content. Keep that lane out of the waiting list for its own update.

Before owner questions, check decisions and project docs, then use the knowledge base only within Handoff's limits. Give numbered questions with a reason and recommendation. Use the recommended option for open choices within existing authority.

At weekly or session close run env_check.py and resolve or list findings. Give temporary rules and values expiry that a tool can read (`<key>_UNTIL` or "until YYYY-MM-DD"). Record results and lessons. Preview retention with retention.py. Preserve downloads, private files, active work, named inputs and evidence. Check unsaved work, references and tasks before removal. Verify archives with archive_plan.py before removing originals. Remove only directories emptied by cleanup and verify and record removal. Check links and preservation before removing merged worktrees.

Time-box growth reviews by folder. Use `_pkg/tools/env_checks.toml` limits for briefs, tmp, plans, archives and logs. Give exceptions and inactive lanes and worktrees an owner and review date. Size alerts allow reporting only.

Review changed files for private material at session close and in lead docs lanes. Refresh the [lead copy](../ops/lead/README.md) and drop completed packages from its list. Before public push inspect all outgoing commits, including removed text, and scan tracked text with `git_copy.py --check-public`. Label synthetic examples. Public lesson issues may use only public lessons and results (owner, 2026-12-23).

Enforce the [public-text rule](DECISIONS.md#first-release-closing-decisions) through an executable test with an explicit scope list and one final privacy reader. Include release text, README, tag and title in the work-step label check. Apply the private-material rule across public content.

## FINAL SELF-CHECK

What outcome is complete? Which candidate and inputs were checked? What did checks prove? What remains unverified or unresolved? Can the next operator continue from canonical records?
