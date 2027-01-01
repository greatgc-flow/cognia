# Lane brief templates

## Planner ask

Read the supplied current Now record and the named decision sections. Use the lead-supplied live tier and capability allowlist for this wave. Plan disjoint lanes within the supplied WIP limit. Keep repository access read-only, leave Git writes to the lead and write only under the assigned output directory. Give each lane one focused non-live command, the expected red cause, and the authorized red and green runners. Record missing runner authorization as NOT_RUN with a reason. Use COMMON §§6–7 for status and finding class. Reply in at most 12 lines.

## Dispatch block

Check the extracted block against the plan before dispatch.

```text
<wave>-<WP> block: lane/<suffix> in <ABS_WORKTREE_PATH> (R=<count>, <profile>). Base dev <DEV_SHA>.
Work package: <plan reference and prerequisites>
Owned: <one exact file per line>
Tier: <approved profile>

=== Review scope and acceptance ===
<Current scope, named oracles with numeric acceptance, behavior to preserve, parked items and changed gates.>
=== End review scope ===

Focused non-live command: <exact command with named pytest node>
Expected red: <specific cause>
Red runner: <assigned runner and any host grant, or NOT_RUN with reason>
Green runner: <assigned runner and any host grant, or NOT_RUN with reason>
Launcher report: record base, command, runner, red cause, counts, test corrections, integration gaps and review state.
```

## Fix or p2b ask

```text
Candidate: <absolute worktree and revision>
Owned: <one exact file per line>
=== Review scope and acceptance ===
<Current delta or closure criteria, relevant prior findings and unchanged acceptance constraints.>
=== End review scope ===
Test correction and retained p2 oracles: <precise correction and still-valid tasks, when applicable>
Focused non-live command: <exact command with named pytest node>
Expected red: <specific cause>
Red and green runners: <authorized assignments, or NOT_RUN with reason>
```

Keep every existing assertion and check unless a ruling removes it by name. List every removed check in your reply, or report “none”.

## Static review dispatch

Set `REV_PROFILES` for the wave. Keep replies and logs outside the reviewed snapshot. Pass runner-labelled focused evidence and NOT_RUN reasons in the existing evidence argument. For closure, put the marked scope section first with current criteria and unchanged constraints. `REV_PRIOR` carries validated prior coverage and reports. Use `REV_EXTRA` only for authorized evidence. Initial extras must be free of other reviewers’ verdicts. Scoped extras should address the cited findings.

The scope section carries the plan's acceptance criteria, each with its oracle (command or named line). The reviewer judges against them by the **Cognia delivery gate** and COMMON 7 of `WORKING-INSTRUCTIONS.md`: a missing in-scope oracle fails its criterion, a high-severity finding outside the criteria blocks, a lower one goes to the backlog and leaves readiness unchanged.

Use the seat counts in the Cognia repository’s `docs/WORKING-INSTRUCTIONS.md`, Efficient delivery, including the two-seat gates for safety and data loss.

Put this instruction in the reviewer brief. On line 1 of your reply, write exactly `VERDICT: approve` or `VERDICT: changes`. On line 2, write exactly `SCORE: n/100`, replacing `n` with an integer from 0 to 100. If the query supplies a `REVIEW` binding, copy it verbatim to line 1 and put the verdict and score on lines 2 and 3. Keep each header on its own line without extra text. Give the full review in the reply below the headers.

## Mechanical peer ask

Split disjoint writable roots into separate asks. For read-only audits, name forbidden roots, exclude them through the sandbox and report any breach.

```text
Target: <absolute worktree and revision>. Run git status and only these authorized commands: <exact command list and named pytest node, if assigned>. No Git writes. Save the report at <assigned writable path>. Reply in at most 10 lines with target, runner, command, counts and PASS, FAIL or NOT_RUN for each check. Give the reason for NOT_RUN, retain actual failures and omit a semantic verdict. If Windows cx scratch is unavailable, report affected tmp_path checks as NOT_RUN and hand them back to the lead.
```

A writable ask (`ask_doc.sh`) writes only inside its output folder, which must lie outside the read roots (`cognia`, `briefs`, `tools`, `plan`): stage copies in a folder under `_pkg/tmp`, name it in the brief, compare and move the result afterwards. In a fix round, `REV_SCOPE_NOTE` and `REV_EXTRA` reach both seats; check once that the sent review query carries them. A new file of a lane needs its `Owned:` line before the round.
