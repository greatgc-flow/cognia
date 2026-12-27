# A type for every served field: plan

One lane, product code, two reviewers. Predecessor: `schema-inline` (`2e0f5b3`) must be merged first; this lane changes the same function. Why and what: `REQUIREMENTS.md`; how: `DESIGN.md`.

## Owned files

### Lane SCHEMATYPE

This lane owns `src/cognia/mcp/stdio.py`, `tests/mcp/test_stdio_schema_size.py`, `tests/mcp/test_stdio_grants.py`, `tests/mcp/test_stdio.py`.

| Step | Work | Proof |
|---|---|---|
| 1 red | Tests for T1, T2 and the positive cases of T4 | On the base T1 fails at the 11 places, T2 because of `allOf`, the positive T4 cases because nothing is joined or typed. T3 and the preservation cases of T4 pass and guard the change |
| 2 green | The step in `_resolve_schema`. `test_full_tool_list_is_unchanged` in `test_stdio_grants.py` compares each listing with an expansion that keeps the combinations: its expected schema gets the joined references and the added types, built by the test itself from the contract files, not by the product function; its checks of the descriptions and of the deadline stay | `tests/mcp` and `tests/contracts` pass |
| 3 | Focused CI, full non-live suite in the merge train, two reviews, merge | merge receipt |
| 4 (lead) | Listing size in `docs/MEASUREMENTS.md`; short trial again (`Q01,N01`) | an accepted `kb_read` |

**T1 cases:** all nine tools, both listing modes, every property and item place at any depth outside conditions.

**T2 cases**, one parameter per reference: `ref` of `read` and `trace`; `base_ref`, `item_refs[]`, `target_ref`, `source` of the supporting and of the refuting anchors. Each has no `allOf`, is closed, requires exactly `namespace`, `kind`, `id`, `revision`, and `kind` lists exactly the permitted values. For both `source` fields `id` keeps `type`, the positive `pattern` and the `not`.

**T3:** the body of the oracle stays; its request inputs get two cases: `ref` as a string, and a `kind` that only the wide branch allows (`raw`). Valid read, missing `revision`, an extra field in `ref` and the refused anchor id are covered already and stay.

**T4 cases** (invented schemas).
- Positive, red on the base: a join with a one-sided `pattern`, one with `const`, one with `not`; `type: object` beside a `oneOf` of objects and beside an `allOf` that cannot be joined.
- Preservation: a second branch that names a property the closed one lacks; two closed branches; two different `pattern` values; enums without a common value; a `required` in the second branch; `items` in a property on both sides; `oneOf` branches of different types (no type added); `enum` and `const` together in the overlay (`["a","b"]` against `["a"]` with `const: "b"`); two overlays whose values exclude each other; `const: 1` against `const: true`; a property that is `false` in the closed branch; a boolean branch; `allOf` below `if` and below `not`. The combination is still there, and for each guard one instance that a wrong join would judge differently gets the right verdict.

Listing size: the joined form is smaller, so the 35,000-byte limit test stays.

**Score:** round 1, 75/100 (`plan/schema-type-score/score.md`): four findings, all accepted and worked in. Round 2, 89/100 (`score2.md`): three findings on the join guards, all accepted; the rule now does not join in these cases. Round 3, 100/100, approved (`score3.md`). The scored single file was then split into these three without a change of wording.

Ready SCHEMATYPE: score 100, base = `dev` after the merge of `schema-inline`, carried predecessors: `schema-inline`
