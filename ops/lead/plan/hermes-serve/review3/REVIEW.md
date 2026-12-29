VERDICT: approve
SCORE: 100/100
READY HR2: 100/100

| Item from the second look | Status | Plan lines | Verification |
|---|---|---|---|
| 1. Process cleanup | Closed | [84](../PLAN.md#L84), [87–88](../PLAN.md#L87), [98](../PLAN.md#L98) | The helper owns a non-inherited, kill-on-close job handle and disallows breakaway. Assignment failure terminates the suspended child by handle, bounds reaping and closes handles. Resume failure uses assigned-job cleanup. Cleanup has its own limits, including 5 s for job emptiness and bounded reaping and reader shutdown. It preserves the first error, always closes handles and fails the test on cleanup error. The plant captures both PID and creation-time identities, checks both at timeout and confirms both are gone after the job empties. The natural-end check still observes emptiness before forced cleanup. |
| 2. Admission before stdio | Closed | [93](../PLAN.md#L93) | The recorder distinguishes the stdio factory call from context entry. Refusal records one admission and neither event. Success records one admission, one factory call, one entry, the session on the identical snapshot and the run on the identical streams, in order. |
| 3. Session unwind | Closed | [65](../PLAN.md#L65), [127](../PLAN.md#L127) | Both passages describe a possible wait. The design specifies the blocked SDK input worker, and the launcher must be able to close stdin or end its owned process tree. |
| 4. Wire and Red evidence | Closed | [86](../PLAN.md#L86), [93–94](../PLAN.md#L93) | The helper sends complete UTF-8 JSON-RPC 2.0 frames with distinct IDs and merged tool-call metadata. It validates envelope, ID and result or error type before comparing payloads, enforces both stream caps as fragments arrive and retains bytes through EOF. Both process rejection rows compare all stderr to the exact ASCII diagnostic plus one Windows newline. |
| 5. Exact results and refusals | Closed | [80](../PLAN.md#L80), [92](../PLAN.md#L92), [96](../PLAN.md#L96) | The merged `_outcome` compares text and structured content for successes and refusals. Hit lists are complete and ordered. The alpha read requires lines 1–5 with LF separators and the blank third line. Both tool refusals require complete merged code-and-message objects and the error flag. |
| 6. Socket observation | Closed | [98](../PLAN.md#L98), [108](../PLAN.md#L108) | The post-answer check forbids internet listeners throughout the job, limits the product interpreter to zero internet sockets or the connected asyncio loopback pair, requires 127.0.0.1 at both ends of connections elsewhere in the job and fails on incomplete or failed inspection. The observer still accounts for the transient setup listener. |
| 7. Scope of EOF proof | Closed | [13](../PLAN.md#L13), [92](../PLAN.md#L92), [95](../PLAN.md#L95) | The Windows proof assigns SDK discovery and calls of both tools to each invented export and direct raw server EOF to A. The named rejection cases retain the diagnostic, nonzero exit and empty stdout. |

No wording remains to add before dispatch or in the lane block. The superseded claims are absent. All 11 points deducted in the second look are restored, with no new deductions in this delta.

## Checked

- Read the 134-line plan in full. Compared the seven items in the prior review with the writer’s record and checked the surrounding plan text. [Prior review](../review2/REVIEW.md#L17) · [Writer’s record](../../hermes-link/STEP9-PREP.md#L825)
- Checked HR2-1 through HR2-9 in order, the requirement mappings and the Red table, the named tests and plants, and the references to the design clauses and observer. Text checks found 19 distinct test names in the clause and plant text. [Requirements](../PLAN.md#L19) · [Red table](../PLAN.md#L71) · [Clauses](../PLAN.md#L90)
- Confirmed two owned files and seven focused test paths in the same order as the dispatch argument. The test command retains the stated interpreter, root and scratch placeholders. The 15 helper starts reconcile as two SDK clients, four refusals, two arity cases, one raw-wire case, two session starts, one observer case, one process inspection and two plant starts. The plant’s 3 s wait and the helper’s separate cleanup limits agree with the run notes. The single plan Ready line remains OPEN pending the lead’s update. [Ready and ownership](../PLAN.md#L35) · [Test run and clean-up](../PLAN.md#L115)

## NOT_RUN

Pytest, Red/Green, runtime or Windows Job Object probes, timing, scratch cleanup, full-suite and release checks, pyright, lane tools, Git operations, peers and providers. This was a static delta review. No review operation was denied.
