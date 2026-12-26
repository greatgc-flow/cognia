VERDICT: CHANGES
SCORE: 59/100

Overall: The problem is real (`stdio._input_schema` embeds whole `common` and `rev5_base` in all 9 tools) and the core approach (reachability pruning while preserving `$id` and `$ref`) is sound and minimal. However, the package misses `kb_propose`'s embedded `patch`/`correct` schemas, states false facts about `common.schema.json`, has a broken measurement script/step, contradicts R4 in Step 2-3, and leaves material R2/R3 test gaps.

## Findings

1. **Major (-12): `kb_propose` embeds `patch.request` and `correct.request`, omitted from the package**
   - Place: `REQUIREMENTS.md:5`, `DESIGN.md:9-15`, `PLAN.md:9`, `estimate.py:13,23` vs `src/cognia/mcp/stdio.py:53-54`, `contracts/cks/v1/kb_propose.request.schema.json:59-83`, `patch.request.schema.json`, `correct.request.schema.json`.
   - Reason: `stdio._input_schema` embeds `patch` and `correct` (full request schemas with `$id`, top-level `properties`/`required`, and `$defs`) into `kb_propose`'s `$defs`. The docs mention only `common` and `rev5_base`. If an implementer scopes only `("common", "rev5_base")` as `$id` sub-documents and traverses `patch`/`correct` as root-owned, their relative `#/$defs/PatchChange` and `#/$defs/AnchorV1_1` refs fail against `kb_propose`'s root `$defs` and crash tool listing (DESIGN step 4). Conversely, if all `$id` sub-documents are replaced by `{$schema, $id, $defs}` (DESIGN step 3), `patch`/`correct` lose their unused top-level envelopes, breaking `PLAN.md` Step 3's "equal outside the shared documents" check unless `patch`/`correct` are included there.
   - Fix: Define embedded sub-documents as every `$defs` entry carrying `$id` (`common`, `rev5_base`, `patch`, `correct`); explicitly specify pruning `patch`/`correct` to `{$schema, $id, $defs}` (safe because `kb_propose` only refs `#/$defs/Payload`); cover all `$id` sub-documents in Step 3.

2. **Major (-8): Factual error on `$ref` syntax inside shared files**
   - Place: `DESIGN.md:4` vs `contracts/cks/v1/common.schema.json:20,58,61,64,1344,1367` and operation schemas (e.g. `search.request.schema.json:35`).
   - Reason: `DESIGN.md` claims "inside a shared file the form is `#/$defs/NAME`. No other form occurs in the nine schemas." In reality, `common.schema.json` never uses `#/$defs/NAME`: every internal ref is a full URN (`urn:cks:contracts:v1:common:1.1#/$defs/...`, e.g. `ScopeIds`, `RefV1`, `OriginV1`), and `AnchorV1_2` uses a cross-file URN (`urn:cks:mvp:contracts:1.0#/$defs/Ref`). Operation schemas also use `#/$defs/Payload`. Assuming `#/$defs/NAME`-only inside shared files drops transitive `common` defs (`OpaqueId`, `NamespaceId`, `RefKind`, `Id128`).
   - Fix: State that both URN refs (same-doc or cross-doc, including self-URN) and `#/$defs/NAME` occur inside both operation and embedded schemas; resolve every ref against the target URN or current document's `$id`.

3. **Moderate (-6): `estimate.py` diverges from DESIGN step 3 and breaks PLAN Step 5**
   - Place: `DESIGN.md:5,12`, `REQUIREMENTS.md:5`, `PLAN.md:11`, `estimate.py:5-10,18-23`.
   - Reason: DESIGN step 3 strips `title`/`$comment` and keeps only `$schema`, `$id`, `$defs`, but `estimate.py:23` uses `{**D[k], '$defs': ...}`, retaining `title`, `$comment`, and `patch`/`correct`'s top-level envelopes; thus the reported "after" sizes (`30,634` total; `8,479` for `kb_propose`) do not match the design. Also PLAN Step 5 re-runs `estimate.py` after the change, when `stdio._input_schema(op)` is already pruned, so `estimate.py` will report `after -> after` instead of `before -> after`. (`estimate.py` also walks non-schema data and uses `p.strip('/')`, accepting malformed fragments like `#$defs/Foo`.)
   - Fix: Align `estimate.py` with DESIGN step 3, refresh the reported byte counts, and in Step 5 measure pruned `stdio._input_schema` output against the recorded pre-change baseline (or unpruned build).

4. **Moderate (-6): R4 contradicts PLAN Steps 2-3, and Step 2 proof fails before Step 3**
   - Place: `REQUIREMENTS.md:11` (R4), `PLAN.md:7-9` vs `tests/mcp/test_stdio_grants.py:390-403`, `tests/mcp/test_stdio_agent.py:224-232`.
   - Reason: R4 requires "the remaining tests of `tests/mcp` and `tests/contracts` pass unchanged", yet Step 3 modifies `test_full_tool_list_is_unchanged` and `test_agent_hybrid_discovery[unfiltered]`. Step 2's proof also claims `tests/mcp` passes before Step 3 updates those two tests, which is impossible. Step 3's replacement check ("each kept shared definition equal to the contract's") also omits verifying kept sub-documents' `$schema`/`$id` and exact key set.
   - Fix: Scope R4 to note the two whole-schema snapshot updates; merge Step 3 into Step 2 (or exclude those two tests from Step 2 proof); assert exact `$schema`, `$id`, and key set on kept embedded sub-documents in Step 3.

5. **Moderate (-6): PLAN checks do not prove R2, R3, or DESIGN edge cases**
   - Place: `REQUIREMENTS.md:9-10`, `PLAN.md:7,13` vs `tests/mcp/test_stdio.py:31-41,371-378`, `tests/mcp/test_stdio_grants.py:181,383`.
   - Reason: (a) R2 requires `_advertised_validator` for all 9 tools listed and unlisted, but PLAN Step 1 omits R2 and existing tests cover 9 unlisted + only 5 listed `READ_TOOLS` (missing listed `kb_job_status`, `kb_ingest`, `kb_propose`, `kb_job_cancel`). (b) R3 uses only `TOOL_CASES`, which tests `kb_propose` with `patch` only—never `correct` (the sole path reaching `correct#Payload`, `AnchorV1_1`, `OriginV1`)—and mutating only top-level fields skips nested/optional refs (`payload.ref`, `payload.cursor`, `payload.arguments`, `budget.*`, `scope_ids[*]`). (c) Step 1 omits tests for missing definitions (DESIGN step 4), `enum`/`const`/`default`/`examples` containing `$ref` (DESIGN p. 1), dropping an unused embedded document (DESIGN step 3), and cross-doc URN refs.
   - Fix: Add R2 for all 9 tools (listed and unlisted), add `kb_propose`/`correct` and nested/optional payload mutations to R3, and add helper unit tests for missing-def errors, non-schema data keywords, unused-doc removal, and cross-doc URN refs.

6. **Minor (-3): Schema-position traversal rule is underspecified and R1 check misses unreachable cycles**
   - Place: `DESIGN.md:15`, `REQUIREMENTS.md:8` (R1).
   - Reason: Listing four excluded keywords (`enum`, `const`, `default`, `examples`) plus a property named `$ref` invites a fragile blacklist that misses map-of-subschemas keywords (`patternProperties`, `dependentSchemas`) or annotations. Also R1's single-removal check does not catch an unreachable mutual cycle `A <-> B` if both are kept.
   - Fix: Specify an explicit JSON Schema 2020-12 subschema-keyword allowlist (single, array, map) and verify R1 via reachability from root in addition to single-removal.

## Checked
- Read and cross-checked: `REQUIREMENTS.md`, `DESIGN.md`, `PLAN.md`, `estimate.py`, `src/cognia/mcp/stdio.py`, `src/cognia/contracts/cks.py`, `contracts/cks/v1/{operations.json,common.schema.json,rev5_base.schema.json,kb_propose,patch,correct,capabilities,search,read,trace,context,status,capture,cancel}.request.schema.json`, `tests/mcp/{test_stdio,test_stdio_grants,test_stdio_agent,test_stdio_readonly}.py`.
- `NOT_RUN`: `pytest` (`python -I -B -m pytest --collect-only -q {{REPOSITORY}}/tests/mcp` denied outside writable grant), `estimate.py` (plain `python` not granted), `pyright` (not needed; no code changed), `git`/`gh` (read-only design review; no repo edits).
