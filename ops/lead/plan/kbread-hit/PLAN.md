# Plan: tell callers which search reference to read

## Decision

Keep `source_version` unreadable in the local evidence implementation. A source version is provenance attached to a search anchor; the readable object from a hit is its `target`. Reading a source version as a whole would expose broader captured content than the quoted passage and expand the operation's behavior and authorization surface. The local refusal is correct.

Clarify the shared `kb_read` tool description so it guides callers who receive that listing, while leaving direct reads and supported kinds to the configured service. Keep `NOT_FOUND` generic: it must not distinguish absent refs from hidden refs. Do not change CKS schemas or hit shape.

## Facts

- `docs/BACKLOG.md:54` records 6/11 and 13/30 trial cases making the refused call before reading the span.
- `src/cognia/application/evidence.py:165-169,231-255,664-689` builds local search targets and returns them separately from anchors. `:989-1000` reads only spans; `:905-909` rejects disallowed ref kinds as `NotFound`. The same resolver routes source versions for trace (`:897-903`), which does not make them readable.
- `src/cognia/cli/evidence.py:285-297,564-585` configures local evidence. `src/cognia/mcp/stdio.py:298-322,349-359` also lists `kb_read` for host supplied facades and forwards reads to the facade.
- `contracts/cks/v1/search.result.schema.json:254-299` defines separate `target` and `anchors` without fixing target kind. `contracts/cks/v1/read.request.schema.json:49-78` allows several kinds in the general request shape.
- `docs/contracts/CKS_CONTRACTS_W0.md:33,150,240` requires hidden existence to remain indistinguishable as `NOT_FOUND`.
- `tests/mcp/test_stdio_grants.py:151-165,450-462` pins the existing description in allow-list and full-list checks. `:239-269` covers reading a hit's target. `tests/application/test_evidence_read.py:129-140` covers generic `NOT_FOUND` for real source versions and missing refs.
- `_pkg/plan/hermes-trial/PLAN.md:16,32-44` records measured waste and unchanged trial verdicts.

## Options compared

| Option | Tokens and calls | Contract and compatibility | Disclosure/risk |
|---|---|---|---|
| Clarify `kb_read` description (choose) | A few extra tokens for callers receiving that listing; can prevent the failed call and response. | MCP description/test only; no CKS change. Direct reads remain available to services that support them. | Guidance is the same for all callers and does not reveal existence. |
| Say it in the `kb_search` description | 99 bytes against 70 for the chosen text. | MCP description/test only. | Missing where only the read tool is offered, also for a hit from an earlier search. |
| Helpful `NOT_FOUND` message | Failure still costs a tool call and error response. | Changes safe-message behavior; clients may depend on text. | A specific error could leak whether a source exists; generic guidance arrives later. |
| Change hit shape | Grows with the number of hits and may duplicate existing data. | A new field changes the closed result schema; downstream updates. | Could expose more source identity; unnecessary to explain target selection. |
| Make `source_version` readable | Adds payload/response tokens and encourages full-source reads. | Expands local evidence implementation and authorization semantics. | Larger disclosure surface; conflicts with passage-scoped evidence reading. |

## Exact change

In `cognia/src/cognia/mcp/stdio.py`, set `_TOOLS["kb_read"]` description to:

> Read by ref. For a search hit, pass its target as payload.ref. The anchor's source_version records provenance.

In `cognia/tests/mcp/test_stdio_grants.py`, update only `TODAY["kb_read"]` to that exact text. Do not add substring assertions. Keep existing successful target-read coverage. Limit edits to the named description and test expectation.

## Tests and effect check

- With the updated expectation and old production description, `test_tool_list_states_the_grant` and `test_full_tool_list_is_unchanged` fail on the pinned wording; the successful target-read control remains green.
- After the description change, run from `cognia/`: `python -m pytest tests/mcp/test_stdio_grants.py::test_tool_list_states_the_grant tests/mcp/test_stdio_grants.py::test_full_tool_list_is_unchanged 'tests/mcp/test_stdio_grants.py::test_first_call_from_the_tool_list[kb_read]'`. The first two verify the wording and the third verifies target reading.
- Model effect check: repeat the same Hermes trial cases, model and configuration. Count every refused `kb_read` that sends the hit anchor's `source_version`, including refusals with no recovery. Separately confirm valid target reads and verdicts are preserved. **NOT_RUN — needs a PC slot.** Baseline is 6/11 and 13/30 cases; verdicts did not change. Record the reason if any such refused reads remain.

## Risks

- Descriptions are model-facing hints, not server enforcement; local evidence can still return the same safe `NOT_FOUND` for a source ref.
- The general CKS read schema allows kinds the local evidence implementation does not. The shared wording leaves supported kinds to the service.
- The description adds a small fixed token cost for callers receiving the listing. No instruction is added to each hit.

## Findings applied

Round 2: 97/100; its three wording findings are worked in above. The lead makes the two-line edit by hand (`hand_lane.sh`, two reviews) instead of a full lane.

1. Applied, Decision and Exact change: scoped span-only refusal to local evidence and used the accepted shared wording verbatim.
2. Applied, Exact change and Tests and effect check: update `TODAY` only, remove substring assertions, and name both wording checks plus the target-read control.
3. Applied, Options compared and Risks: include the missing `kb_search` option comparison and qualify description reach to callers receiving the listing; retain the hint with `kb_read`.
4. Applied, Tests and effect check: count all refused source-version reads, including those without recovery, and separately preserve target reads and verdicts.
