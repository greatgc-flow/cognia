# Tool schemas and refusals that a client can read: requirements

## Why

Smoke test of Hermes trial step 4 (2026-12-27, local model, invented files): the model called `kb_search` five times with `payload` and `budget` as strings; Cognia refused every call and the model never saw why. Two causes, both measured:

1. **No type reaches the model.** Every property of our request schemas is a `$ref`, most of them to another document by its URN. The chat template of the local model server prints each such property with an empty type (`budget:{type:""}`, `payload:{type:""}`; `/apply-template` with the served `search` schema). Clients that convert schemas (Hermes) follow only references inside the document. The same schema with the references resolved shows objects, their fields and their types. A property that has only `enum` still shows an empty type and no values until it carries `type`.
2. **No reason reaches the model.** An error result has `content=[]` and its reason only in `structuredContent`. A client that shows the text of an error result (Hermes) has nothing to show. The reason exists already: `error.code` and `error.safe_message` of the outcome.

Resolved schemas are also smaller: seven of the served operations measured together 22,700 -> 18,153 bytes (`kb_propose` alone grows from 6,212 to 7,214). Adding `type` costs a few bytes per enum.

## Requirements

| ID | Requirement |
|---|---|
| R1 | No schema in `tools/list` contains a `$ref`, a `$defs` or an embedded document, at any depth, in both listing modes |
| R2 | Every subschema whose `enum` holds only strings, or whose `const` is a string, and that is the schema of a property or of array items, states `"type": "string"`. Places inside `if`, `not` and other conditions stay as the contract has them |
| R3 | For every request the advertised schema gives the same verdict as the schema before resolving: the contract schema with the capture payload, the served values and the optional deadline of that listing mode, both under plain Draft 2020-12 (the baseline of the existing oracle in `test_stdio_schema_size.py`). Conditions count too: none may get lost |
| R4 | A result with an error carries exactly one text block, `CODE: safe_message`, taken from the outcome that is returned. `structuredContent` and `isError` stay as they are. A result without an error keeps `content=[]` |
| R5 | A `$dynamicRef`, a reference that cannot be resolved, a recursive one, a form other than `[URN]#/$defs/NAME`, any keyword beside `$ref` other than `description`, and a `description` on both sides, each raise `ValueError` when the schema is built. Nothing is dropped silently |
| R6 | The contract files and the admission by CKS (its own pattern translation and UTC check) do not change; the advertised schema is not used for admission |
