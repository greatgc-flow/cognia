# Tool schemas and refusals that a client can read: design

- `_prune_embedded_definitions` in `src/cognia/mcp/stdio.py` goes away. In its place one function returns the schema with all references resolved: it walks subschemas only (the existing keyword sets `_SINGLE_SCHEMA`, `_SCHEMA_LISTS`, `_SCHEMA_MAPS`; data under `enum`, `const`, `default`, `examples` is copied as it is, and a property that is named `$ref` is a name), carries the id of the document it is in, and keeps the chain of open targets to find recursion.
- A `$ref` node becomes the resolved target; a `description` beside the reference is added (`deadline_at`, the only case today). Every other keyword beside `$ref` is an error (R5): merging it into the target can change verdicts even when the keywords differ (`properties` in the target, `additionalProperties` beside the reference), and no contract needs it. The root keeps `$schema`, `$id`, `title`.
- The type is added in the same walk, at property and item places only (R2).
- `_input_schema` changes served values, the optional deadline and the capture payload before resolving, as now.
- `_grant` reads the served search modes at `properties.payload.properties.mode.enum`; its text and the hybrid clause stay.
- `call_tool` builds the text block of R4 from `outcome["error"]`. No new wording, no value from the request beyond what `safe_message` already holds.
