# Smaller MCP tool schemas: plan

One lane, product code, two reviewers. No predecessor.

## Owned files

### Lane SCHEMASIZE

This lane owns `src/cognia/mcp/stdio.py`, `tests/mcp/test_stdio_schema_size.py` (new file), `tests/mcp/test_stdio_grants.py`, `tests/mcp/test_stdio_agent.py`.
In the two existing test files only the whole-schema comparison changes. `estimate.py` beside this plan shows the walk and may be reused; it is not a test oracle.

| Step | Work | Proof |
|---|---|---|
| 1 red | `test_stdio_schema_size.py`: R1, R2, R3, R5 and the helper cases below | on `021ccdd` R1 and R5 fail because the files are embedded whole; the helper cases fail because the helper is missing; R2 and R3 pass and guard the change |
| 2 green | The helper and its call. In the same step, `test_full_tool_list_is_unchanged` and the `unfiltered` case in `test_stdio_agent.py` stop comparing with the whole schema. They compare: everything outside embedded documents is equal; each embedded document has exactly the keys `$schema`, `$id`, `$defs`, with the contract's `$schema` and `$id`; each kept definition equals the contract's | the new tests, `tests/mcp` and `tests/contracts` pass |
| 3 | Focused CI, two reviews, full non-live suite under the shared lock, merge to `dev` and `main` | merge receipt |
| 4 | Run `estimate.py` on the merged product. It builds the whole form from the contract files, so its first column stays the baseline and its third column shows what the product serves. Update `docs/MEASUREMENTS.md`, close backlog item 87, HANDOFF, tracker | second and third column are equal |

**R2 cases:** all nine tools without an allow-list, and all nine in one.

**R3 cases.** Two listing modes, each compared with the schema that the server advertises: without an allow-list, and all nine tools in one. The full schema is built in the test from the contract files, independently of the product code, with the capture payload, the served values and the optional deadline of that mode. Requests: the request of every positive and negative case in the contract vectors of the nine operations, with `kb_propose` once for `patch` and once for `correct`. In the allow-list mode the seeds use served values (the vectors of `search` and `context` use values that this mode refuses), and each read tool also has a valid request without a deadline. Before any change the test asserts that every tool has an accepted seed in each mode. For each valid request, one change at every place in it, nested places included: the value removed, the value replaced by one of a wrong type, and in each object one unknown field added. Optional fields that no vector sets (among them `payload.cursor`, `payload.ref`, `scope_ids` items and the `budget` fields) are added to a valid request first. The test also asserts that every kept definition is met by at least one valid request; one that cannot be met is listed with its reason.

**Helper cases** (invented schemas): a cycle; a mutual cycle that nothing reaches; a document reached only through another document; a document that nothing reaches; the URN of the document itself; an unknown reference form; an unknown document; an embedded document as a whole; a missing definition; a property named `$ref`; `$ref` as data under `enum`, `const`, `default` and `examples`.

**Not in this lane:** the effect on a real model (Hermes trial step 4).

**Score:** round 1, 59/100 (`plan/schema-size-score/score.md`). All six findings accepted and worked in. Round 2, 92/100, approved (`score2.md`); its two findings (R3 in both listing modes, references to a whole embedded document) are worked in.

Ready SCHEMASIZE: score 92, base 021ccdd, carried 

**Result:** merged as `f1aee19` on 2026-12-27; reviews 91 and 96, full non-live suite 4,233 passed; second and third column of `estimate.py` equal (26,987). Follow-ups: backlog item 89.
