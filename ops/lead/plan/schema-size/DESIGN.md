# Smaller MCP tool schemas: design

**Facts** (`estimate.py` on `021ccdd`; it changes nothing).
- Two reference forms occur, both in tool schemas and in embedded documents: `#/$defs/NAME`, which means the document it stands in, and `URN#/$defs/NAME`, which means the document with that `$id`. The URN can be the document's own (`common` refers to itself this way) or another one (`common` refers to `rev5_base`).
- `kb_propose` refers only to `#/$defs/Payload` of `patch` and `correct`; their top-level fields are never used from there.
- Bytes before and after: search 26,690 to 2,707; read 26,334 to 2,899; trace 26,897 to 3,734; `kb_propose` 31,308 to 6,216; all nine 242,885 to 26,987.
- The contract files use no `$anchor`, `$dynamicRef` or `$dynamicAnchor`.
- `cks.schema` returns a private copy: `_input_schema` already edits it.

**Change.** One helper in `mcp/stdio.py`, the last step of `_input_schema`, after the served values and the capture payload are set:
1. Start from every reference in the tool schema and in its own definitions.
2. Resolve each reference against the document it stands in, take the definition, and go on with the references in it. Visit each pair (document `$id`, name) once, so a cycle ends.
3. Reduce each embedded document to `$schema`, `$id` and the reached definitions, unchanged and in their order. Drop a document from which nothing is reached. `title`, `$comment` and the top-level fields of `patch` and `correct` go.
4. A reference in another form, to an unknown document, to an embedded document as a whole (`#/$defs/patch`) or to a missing definition raises an error while the tool list is built. The server then does not start with a broken schema.

References are read only where JSON Schema 2020-12 places a schema, by three keyword lists: one schema (`additionalProperties`, `propertyNames`, `items`, `contains`, `not`, `if`, `then`, `else`, `unevaluatedItems`, `unevaluatedProperties`, `contentSchema`), a list of schemas (`allOf`, `anyOf`, `oneOf`, `prefixItems`), a map of schemas (`properties`, `patternProperties`, `dependentSchemas`). So a property named `$ref` and data under `enum`, `const`, `default` or `examples` are not references.

**Kept.** `$id` values and reference texts stay, so a client that resolves by URN works as before. `_input_schema` keeps its signature, since tests replace it.

**Rejected.**
| Option | Reason |
|---|---|
| Flatten all definitions into one `$defs` and rewrite the references | needs a rename rule for equal names and changes more of what clients see |
| Inline each definition at its place | repeats text and cannot express a cycle |
| Hand-kept list of needed definitions per tool | goes stale with the next contract change |
| Smaller contract files | they are frozen candidates and used by the whole product |

**Risk.** Too much is removed, and a request gets another verdict on the client side. R1 to R3 test this directly. The server still validates with the full contracts, so a mistake here cannot let a bad request through.
