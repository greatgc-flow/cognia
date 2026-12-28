VERDICT: approve
SCORE: 96/100

## Delta assessment (round 2 → round 3)

- **Round 2 findings settled:** Yes.
  1. **Finding 1 (WFP `ALE_USER_ID` vs. `Dnscache` & sublayer mechanics):** Replaced self-built WFP filters with one built-in Windows Defender Firewall outbound block rule (`New-NetFirewallRule -Direction Outbound -Action Block -LocalUser <SDDL of the account>`). Loopback behavior is explicitly `NOT_RUN` and measured first in Lane 3 with a stop-and-return-to-owner gate if it fails. System DNS (`Dnscache`) is openly disclosed as an uncovered remaining risk at the owner gate, mitigated by a numeric-only loopback endpoint and disabled web/hostname tools, and Lane 3 probes direct connections only.
  2. **Finding 2 (Non-elevated WFP reads & unspecified pre-tool-call supervisor hook):** Dropped the one-second watchdog and separate supervisor in the tool path. The MCP server is the sole channel for entry text over direct stdio and runs the four checks (control record, locked profile digest, firewall rule, model endpoint) at startup and before returning any result, exiting without a result on mismatch or unreadable state (which ends the launcher and Job Object). Non-elevated reading of effective firewall rule state is explicitly `NOT_RUN` and measured first in Lane 3 with a stop-and-return-to-owner gate if it fails.
- **Remaining risks stated openly for the owner:** Yes. Both system DNS outside the firewall rule (`REQUIREMENTS.md` R8, `DESIGN.md` Network, `PLAN.md` Gate #3) and raw pagefile forensics (`REQUIREMENTS.md` R7, `ANALYSIS.md`, `DESIGN.md` Storage, `PLAN.md` Gate #3) are stated clearly, alongside the between-calls limit (`DESIGN.md` Result check: no new entry text leaves between calls, while Hermes may still use text already received).
- **Leftovers from dropped parts:** None found. No stale references to WFP, BFE, sublayers, one-second polling, or a supervisor in the tool path remain across the four files.
- **Four-file agreement:** `REQUIREMENTS.md`, `ANALYSIS.md`, `DESIGN.md`, and `PLAN.md` agree on scope, firewall rule, `NOT_RUN` qualification gates, Job Object containment, four MCP checks, two-step owner gate, and the review record table.

## Remaining findings (ordered by weight)

### 1. MCP firewall check should explicitly verify that Windows Defender Firewall is enabled on the active profile(s) (Blocking: no, -2)
- **Place:** `DESIGN.md` ("Locked Windows profile" — Result check), `PLAN.md` (Lane 3).
- **Reason:** In Windows Defender Firewall, a rule can remain present and `Enabled = True` in the policy store while Windows Defender Firewall itself is turned off on the active network profile (e.g., disabled by an operator mistake or overridden by a third-party firewall). Checking only the *"recorded rule’s effective settings"* could miss a disabled firewall profile under the stated threat model (operator mistake / wrong host profile).
- **Fix:** In `DESIGN.md` ("Result check") and `PLAN.md` (Lane 3), specify that the firewall check verifies both that Windows Defender Firewall is enabled on the active profile(s) (or all profiles) and that the recorded rule is active with the expected action, direction, and account SDDL.

### 2. Clarify Lane 2 vs. Lane 3 ownership of the MCP pre-start/pre-result guard hook (Blocking: no, -1)
- **Place:** `PLAN.md` ("Ordered lanes", Lanes 2 and 3).
- **Reason:** Lane 2 owns `src/cognia/mcp/` and Lane 3 owns `tools/hermes_link/` and tests all four MCP checks at startup and before a result. Without naming the seam, parallel work on Lanes 2 and 3 could diverge on how the Windows firewall/profile/endpoint checks plug into the MCP server.
- **Fix:** Add one clause to `PLAN.md` Lane 2 stating that the MCP stdio surface exposes the pre-start and pre-result guard hook that Lane 3 wires to the Windows profile, firewall, and endpoint checks.

### 3. Relative link to `../hermes-link-score/SCORE2.md` is scratch-layout specific (Blocking: no, -1)
- **Place:** `PLAN.md` ("Review record", lines 69–72).
- **Reason:** `[round-2]: ../hermes-link-score/SCORE2.md` resolves in the local `_pkg/plan/` layout but will break if the plan package is moved or imported into a repository without the sibling scoring directory (unlike the Round 1 rows, which use plain text).
- **Fix:** Reference Round 2 in plain text (`Round 2.1`, `Round 2.2`, matching Round 1) or strip the relative link before moving the package out of `_pkg/plan/`.
