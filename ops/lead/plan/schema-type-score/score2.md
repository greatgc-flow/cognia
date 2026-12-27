VERDICT: CHANGES
SCORE: 89/100

## Findings

- **−6, PLAN.md:30–32,58–59.** The enum/const rewrite can compete with the same-key enum intersection. With base `enum: ["a","b"]` and an overlay containing `enum: ["a"]` and `const: "b"`, no present value passes. A singleton rewrite based on the base enum and overlay const alone admits `"b"`. Multiple overlays create the same problem if a later overlay is applied to the original base. Fix by folding into the accumulated property schema, checking every constraint. The small rule can fall back when either side carries both enum and const, and on any empty intersection. Add the mixed case and a three-branch case.
- **−3, PLAN.md:31–32,59.** “Equal on both” needs JSON equality. Python equates `1` and `True`, but Draft 2020-12 distinguishes `const: 1` from `const: true`, including inside `enum` or `not`. Keeping only one of those assertions changes a verdict. Specify a conservative, recursively type-sensitive comparison and add one boolean-versus-number regression.
- **−2, PLAN.md:30–31,33,59.** Boolean subschemas are valid and the predecessor explicitly preserves them. A closed `properties: {"x": false}` with an overlay on `x` must still reject every object containing `x`. Likewise, a boolean combination branch has no stated type. Make the walker and inference tolerate booleans and require object schemas for the join operands it inspects. Preserve the combination on an unsupported operand.

## Round 1

- **Anchor join settled for the served schemas.** Both source fields intersect the base kind enum with the singleton const and retain the string type, positive ID pattern and negated pattern. Both untyped overlay ID nodes disappear.
- **Ownership and green gate settled.** The grants test is owned, with an independent changed expectation and the description and deadline checks retained.
- **T2 structural coverage settled.** The seven references include both anchor sources and the proposal item reference. Closure, required keys and exact kind values are asserted.
- **Red gate and verdict inputs settled.** Explicit positive shapes establish red. The two new read inputs exercise the verdict oracle without editing its body. The preservation cases pass on the predecessor as expected.

## Checked

- Read the pinned resolver, listing paths, contracts and MCP tests. Worktree HEAD `2e0f5b3` was clean before and after.
- A read-only Python probe of all nine tools found 11 untyped places per mode. The simulated change covered five enum-only joins, two anchor joins and their two overlay IDs, and two typed `oneOf` nodes. It preserved the sampled verdicts and left no untyped locations. Simulated compact schema bytes fell from 22,530 to 21,024 unfiltered and 22,695 to 21,189 allow-listed.
- Compared five representative positive fixtures and verified verdict witnesses for all nine listed preservation guards against lossy rewrites with Draft 2020-12. The allowed scalar keywords act as separate assertions, and `not` negates its whole child. The findings concern how the join combines or compares those assertions.
- PASS, 2 cases, predecessor only. Ran the clone interpreter with `-B -m pytest -q -p no:cacheprovider tests/mcp/test_stdio_schema_size.py::test_r3_full_and_advertised_schemas_give_equal_request_verdicts --rootdir . -m 'not live'` and worktree `src` on `PYTHONPATH`.
- A PowerShell native-output pipe was denied. The direct search succeeded.

NOT_RUN — Proposed implementation red/green and regression checks, post-change listing integration and size test, remaining MCP and contract tests, full suite, CI and Hermes trial.
