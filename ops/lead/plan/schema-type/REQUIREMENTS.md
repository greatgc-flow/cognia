# A type for every served field: requirements

## Why

Second short Hermes trial (2026-12-27, `gemma4-12b`, `plan/hermes-trial/STEP4.md`, Runs): `kb_search` was accepted 4 of 4 times, `kb_read` refused 6 of 6 times. The model sent a string as `payload.ref`. Cause: after resolving, `ref` is served as `{"allOf": [...]}` without a `type` or `properties` beside it. The chat template of that model prints only `type`, `properties`, `items`, `enum`, `required` and `description`; for `ref` nothing is left. The template of `qwen4` prints the whole schema and is not affected.

Places today, 11 in each listing mode, of three forms:

| Form | Where |
|---|---|
| `allOf` of the closed reference object and `{"properties": {"kind": {"enum": [...]}}}` | `payload.ref` of `kb_read` and `kb_evidence`; in `kb_propose`: `base_ref`, `target_ref`, `item_refs[]` |
| `allOf` of the closed reference object and an overlay `{"properties": {"kind": {"const": "source_version"}, "id": {"not": {"pattern": ...}}}}` | `source` in both anchor lists of `kb_propose`; the overlay's `id` has no type either |
| `oneOf` of objects that differ in one `const` | `kb_propose`: `payload`, `changes[]` |

## Requirements

| ID | Requirement |
|---|---|
| T1 | Every schema of a property or of array items in `tools/list`, outside conditions, states a `type`, in both listing modes |
| T2 | A reference field is one plain object schema: `type`, `properties` with the narrowed `kind`, `required`, `additionalProperties`; no `allOf` is left there |
| T3 | Every request gets the same verdict as before: the existing oracle in `tests/mcp/test_stdio_schema_size.py` stays word for word |
| T4 | What cannot be joined with the same verdicts stays a combination; nothing is dropped or guessed |
