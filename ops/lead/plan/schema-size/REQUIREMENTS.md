# Smaller MCP tool schemas: requirements

Source: backlog item 87, measured in the Hermes plumbing check of 2026-12-27 (`docs/MEASUREMENTS.md` section 3.1). Base: `dev` `021ccdd`.

**Problem.** `_input_schema` in `src/cognia/mcp/stdio.py` embeds whole contract files in every tool schema: `common` and `rev5_base` in all nine, `patch.request` and `correct.request` also in `kb_propose`. A client sends the schemas to the model with each request. They take 242,885 bytes as compact JSON; 26,987 would do (`estimate.py`). A small local model pays for this in every turn.

**Embedded document:** an entry of the schema's `$defs` that has its own `$id`. Every other entry belongs to the tool schema itself.

| # | Requirement | Check |
|---|---|---|
| R1 | Embedded documents hold exactly the definitions reached from the tool schema, directly or through others | the kept set equals the set that an independent walk in the test reaches from the root; a cycle that nothing reaches is dropped |
| R2 | Every reference resolves inside the schema alone | `_advertised_validator` for all nine tools, both unlisted and in an allow-list |
| R3 | The verdict on any request stays the same | full and reduced schema give the same verdict on the case set in PLAN.md |
| R4 | Contract files, server-side validation, tool names, descriptions, served values and deadline handling do not change | `tests/mcp` and `tests/contracts` pass; the only existing assertions that change are the two that compare with the whole schema (PLAN.md step 2) |
| R5 | The size stays small | the nine unlisted schemas together stay below 35,000 bytes as compact JSON |

Out of scope: rewriting the contract files, shorter field names, fewer tools.
