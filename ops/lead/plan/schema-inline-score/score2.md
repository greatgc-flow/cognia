VERDICT: APPROVED
SCORE: 100/100

## Findings

- **Solved | 0 points deducted (was −8) | DESIGN.md:7, PLAN.md:22, stdio.py:168.** The fix makes `_grant` read `properties.payload.properties.mode.enum` after resolution. That removes the allow-list startup dependency on `$defs`. Existing hybrid listing and description checks are retained.
- **Solved | 0 points deducted (was −8) | PLAN.md:13,20, test_stdio_schema_size.py:192.** The fix keeps the oracle and adds two single-field mutations with explicit accept/reject expectations in both modes. Changing a served cursor request to `snapshot: latest` catches loss of the search condition. Changing a correction anchor source ID to `C:fixture` catches loss of the nested `not`.
- **Solved | 0 points deducted (was −4) | DESIGN.md:3–4, REQUIREMENTS.md:20, PLAN.md:26.** The fix permits only a lone `description` sibling and requires `ValueError` for any other sibling or a duplicate description. This prevents an unsafe merge of independently evaluated keywords. R5 includes rejection cases for both rules.
- **Solved | 0 points deducted (was −3) | REQUIREMENTS.md:18,21, cks.py:201–226.** R3 now compares the resolved schema with the pre-resolution schema after capture, served-value, and deadline adaptations under plain Draft 2020-12. R6 separately preserves CKS admission with its ECMA pattern translation and UTC check.

## Checked

- Traced both listing paths, the grant and its tests, the affected request schemas and vectors, and the CKS validator. Inspected reachable references across all nine adapted schemas in both modes. The optional-deadline `description` was the only reference sibling found.
- Ran only the existing R3 pytest node for the verdict oracle. Both cases passed. In-memory probes confirmed that both proposed valid requests pass and both mutations fail in each mode. Removing the corresponding condition makes each mutation pass. A trailing newline on a valid deadline passed the plain oracle and failed CKS.
- A baseline grant probe confirmed that the hybrid clause follows the advertised enum. The existing `test_agent_hybrid_discovery` node was attempted. All three cases stopped in setup because the private publication fixture path was unavailable. The reviewed code, contracts, and MCP tests were clean in the final scoped `git status`.

## NOT_RUN

- Implementation and post-change tests for the proposed repair, other MCP and contract nodes, the full suite, Pyright, CI, listing-size measurements, and the Hermes smoke test.
