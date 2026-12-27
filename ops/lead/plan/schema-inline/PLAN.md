# Tool schemas and refusals that a client can read: plan

One lane, product code, two reviewers. No predecessor. It replaces the pruning of lane `schema-size` (`f1aee19`) by resolving.

## Owned files

### Lane SCHEMAINLINE

This lane owns `src/cognia/mcp/stdio.py`, `tests/mcp/test_stdio.py`, `tests/mcp/test_stdio_schema_size.py`, `tests/mcp/test_stdio_grants.py`, `tests/mcp/test_stdio_agent.py`, `tests/mcp/test_stdio_readonly.py`.

| Step | Work | Proof |
|---|---|---|
| 1 red | New tests for R1, R2, R4, R5. The tests that describe pruning (exactly the reachable definitions kept, all references resolve in isolation, pruning helper cases) are replaced by the ones for R1 and R5; the verdict oracle (R3) stays word for word and gets the two condition cases below | On the base R1 and R2 fail because the listing has references, R4 because `content` is empty, R5 because the function is missing. R3 passes and guards the change |
| 2 green | The resolver, the call in `_input_schema`, the text block. Tests that read `input_schema["$defs"]["Payload"]` read `input_schema["properties"]["payload"]`; the two comparisons with today's schema compare with a resolved form that the test builds itself from the contract files with the `referencing` library, not with the product function | `tests/mcp` and `tests/contracts` pass |
| 3 | Focused CI, two reviews (done); after the pause a short trial on the approved commit; only if it passes, the full non-live suite in the merge train under the shared lock, then merge | an accepted `kb_search`; merge receipt |
| 4 (lead) | Listing size before and after in `docs/MEASUREMENTS.md`; HANDOFF, tracker | size line |

**R1 and R2 cases:** all nine tools, in both listing modes; one test also reads `search` in the allow-list mode and expects `payload` and `budget` as objects with their fields, and `mode`, `version` as strings with their values.

**R3 condition cases.** The present oracle does not notice when a condition is lost, so two requests differ from a valid one in one value only: a valid served search with a cursor, `snapshot` changed to `latest`; a valid correction, `supporting_anchors[0].source.id` changed to `C:fixture`. In both listing modes the valid one is accepted and the changed one refused, by the baseline and by the advertised schema.

**Grant case:** the listing in the allow-list mode still names the hybrid mode when it is served and leaves it out otherwise (existing tests).

**R4 cases:** a refused request (a string as `payload`; the text names the field and does not repeat the value), an error from the dispatcher, a `PARTIAL` result without an error, and a hostile text in a successful read (`content` stays empty, `test_mfx25_tool` unchanged).

**R5 cases** (invented schemas): recursion inside one document and across two; an unknown document; a missing definition; an unknown reference form; an embedded document as a whole, by its URN and by its local path; `$dynamicRef` in a schema position; the document's own URN (valid); a keyword other than `description` beside a reference; a `description` on both sides; a property named `$ref`; `$ref` as data under `enum`, `const`, `default` and `examples`; the input schema is not changed by the call.

**Not in this lane:** a shorter request form for small models; the quality of a real model (Hermes trial step 4).

**Score:** round 1, 77/100 (`plan/schema-inline-score/score.md`). All four findings accepted and worked in. Round 2, 100/100, approved (`score2.md`). Added afterwards: `$dynamicRef` and both spellings of a whole embedded document, which closes backlog item 89.

**State 2026-12-27:** implemented (`2e0f5b3`), red 24 failed, green 84 passed, lane CI 110 passed, reviews 92 and 97. Full suite and merge NOT_RUN; the reviews came before the full suite, against the order in Working Instructions, so a product change after the suite needs a new review round. Low follow-ups of the second review, for the backlog at the merge: refuse an `$id` on a nested subschema; refuse two documents with the same URN.

Ready SCHEMAINLINE: score 100, base 6bdaefa, carried predecessors: none
