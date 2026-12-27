VERDICT: CHANGES
SCORE: 77/100

## Findings

- **−8 points | High | DESIGN.md:6, PLAN.md:14, `stdio.py:168,204–208`.** The allow-list path passes the resolved schema to `_grant`, where `kb_search` still reads `$defs.Payload`. Removing `$defs` as planned raises `KeyError` before the session serves its listing. Update `_grant` to read `properties.payload.properties.mode.enum` and retain the existing hybrid listing and description checks.
- **−8 points | High | PLAN.md:13,18, `test_stdio_schema_size.py:109–159,192–223`.** The existing verdict oracle passes with the search cursor condition removed in allow-list mode. The latest-plus-cursor reject vector uses `hybrid` and unserved views, so it already fails the allow-list schema. The oracle also misses removal of the nested `not` on `kb_propose` correction anchor source IDs in both modes. Keep the oracle and add narrowly targeted comparisons. Start with a valid served search with a cursor and change only `snapshot` to `latest`. Start with a valid correction and change only `supporting_anchors[0].source.id` to `C:fixture`. Both mutations must be rejected by the baseline and the advertised schema.
- **−4 points | Medium | DESIGN.md:3–4, REQUIREMENTS.md:18,20.** Merging disjoint keywords can change verdicts. A target with `properties.label` and a reference site with `additionalProperties: false` independently reject `{"label":"fixture"}`, while their merged dict accepts it. Keep the direct merge for today's `description` sibling. Preserve the independent evaluation of other supported siblings, or explicitly limit the supported sibling set and fail closed. Keep the specified duplicate-key error.
- **−3 points | Low | REQUIREMENTS.md:18,21, PLAN.md:13.** Name the R3 baseline precisely. The existing oracle compares schemas under plain Draft 2020-12 after capture, served-value and deadline adaptations. CKS uses ECMA pattern translation and a UTC format checker. An otherwise valid search with a newline appended to `deadline_at` passes the current oracle baseline and fails CKS. State equivalence to the adapted, pre-resolution advertised schema under the existing oracle, and state separately that CKS and server admission stay unchanged.

## Checked

- Read the three design documents, the MCP listing and call paths, the CKS loader and validator, and the MCP tests. Traced the nine advertised operations through their request schemas, the shared definitions, and the patch/correct targets. Reviewed the request vectors and the existing refusal and success assertions.
- Ran the clone's `.venv/Scripts/python.exe -m pytest -q -p no:cacheprovider tests/mcp/test_stdio_schema_size.py::test_r3_full_and_advertised_schemas_give_equal_request_verdicts` with `PYTHONPATH` set to the clone's `src` and bytecode writes disabled. Both base cases passed.
- Read-only Python probes replayed the oracle's vectors, seeds and mutations against in-memory schema deletions. The allow-list search deletion escaped all 564 probes. The correction deletion escaped all 364 probes in each mode. The targeted witnesses above rejected in the baseline and accepted in the mutated schema. Also verified the sibling merge and the CKS deadline examples in memory.
- `git status --short` was clean before and after the review. A piped native file inventory was denied by the Windows sandbox. Recovered with standalone `rg` commands.

## NOT_RUN

- Proposed R1/R2/R4/R5 tests and post-change R3 checks have no implementation in this design review. Other MCP and contract nodes, focused CI, the full suite, Pyright, listing-size measurement, and the Hermes smoke test were outside the granted checks.
