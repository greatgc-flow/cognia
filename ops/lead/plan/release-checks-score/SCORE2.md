VERDICT: approve
SCORE: 100/100

# Delta Review of First-Release Checks Plan Package (Round 2)

Checked all 7 findings from `SCORE.md` (80/100) and the lead's decisions in `release-checks-fix1.md` against the updated `REQUIREMENTS.md`, `ANALYSIS.md`, `DESIGN.md`, and `PLAN.md`, and verified new citations against `cognia` (`1188968`) and `_pkg/tools/git_copy.list`.

## Disposition of Round-1 Findings

1. **[Resolved] External-mode CLI inputs (`--external-parent`, `--install-receipt`).**
   - `DESIGN.md:7,9–10,12,18` defines `install-receipt.json` emission on passing 3.13 install, requires both `--external-parent` and `--install-receipt` for every external stage, validates the receipt (passed 3.13, commit, resolved venv, fingerprint, disjointness from lead venv), and validates `--external-parent` per stage (`attached`, `absent`, `returned`, `relettered`).
   - `PLAN.md:25,36,38–39` threads `$ExternalParent` and `$InstallReceipt` through Steps 3, 5, and 6 consistently.

2. **[Resolved] False-pass ambiguity in E1, E3, and other pass conditions.**
   - `REQUIREMENTS.md:13` and `DESIGN.md:9` make a failed NTFS private-parent precheck `blocked` rather than a passing refusal, keeping expected privacy refusals for exFAT/FAT32.
   - `REQUIREMENTS.md:15–16`, `DESIGN.md:31`, and `PLAN.md:39` split E3 into independent rows `E3a` (direct move; rejection of absent old path is `fail`) and `E3b` (internal-backup fallback recovery, run even if `E3a` fails).
   - Verified no remaining ambiguous fallback `"or"` exists in any pass condition of `REQUIREMENTS.md`.

3. **[Resolved] Stale PowerShell selector claim in `ANALYSIS.md`.**
   - Removed from "Likely findings and proposed fixes" in `ANALYSIS.md`; recorded as a selector regression check at `ANALYSIS.md:42` and `DESIGN.md:7` (B07/F05). Verified `src/cognia/application/next_command.py:20–24` returns `set "COGNIA_HOME=<value>"`.

4. **[Resolved] Damaged-backup refusal in `DESIGN.md`.**
   - `DESIGN.md:7` adds the explicit payload-byte flip on a copy of the verified backup and requires `PERMANENT_FAILURE`, `"Backup is damaged"`, and an unchanged target. Verified exact error code and message in `src/cognia/application/kb_backup.py:478–479,500–502`.

5. **[Resolved] U3 (`SCHEMA_NEWER`) baseline split.**
   - `REQUIREMENTS.md:12`, `DESIGN.md:8`, and `PLAN.md:37` scope the `SCHEMA_NEWER` old-writer oracle to `acc0569` (ledger 6 → 7), verify pre-update backup restore for `6ed7e60` (ledger 7 → 7), and require quiesced checkpoint rollback for both.

6. **[Resolved] Cleanup-precedence exit code.**
   - `DESIGN.md:31` explicitly instructs reordering `user_path.py:1395` so `survivors or errors` returns `1` ahead of the incomplete (`2`) branch.

7. **[Resolved / Settled] Citation, scope boundary, Q4, and declined link rewrite.**
   - `ANALYSIS.md:30` now cites `src/cognia/application/evidence_config.py:107–124,306–320` (verified accurate).
   - `REQUIREMENTS.md:23` states that the full `user_path.py` run covers Korean/mixed-file skip rules, manual setup, and `UNSUPPORTED_CAPABILITY` refusals (`README.md:34,92–103,117–139`).
   - `PLAN.md:17,27` keeps Q4 strictly on the owner's PyPI download approval for throwaway test environments and moves slot booking to Execution order.
   - Declined link rewrite is factually supported: `tools/git_copy.list:92–93` includes `plan/user-path/PLAN.md` and `plan/user-path/user_path.py`.

## Lead Additions and Cross-File Check

- **Q1–Q3 (`PLAN.md:12–25`):** Q1 (MIT) and Q2 (`0.1.0`) have concrete recommendations and reasons and are marked non-blocking for runner, install, and upgrade checks. Q3 records the 2026-12-28 owner agreement, ordered 5-step USB procedure, NTFS recommendation for a single filesystem, and explicit unverified release text for untested exFAT/FAT32.
- **Review round 1 table (`PLAN.md:56–69`):** Accurately summarizes all round-1 dispositions and locations.
- **Cross-file consistency & public-repo fit:** Requirement IDs (`I1`–`I3`, `U1`–`U3`, `E1`, `E2`, `E3a`, `E3b`, `E4`), CLI flags, stage transitions (`attached` → `absent` → `returned` → `relettered`), and isolation rules align across all four files with no private names, account figures, or private host paths.

## Remaining Findings

None (0 blocking, 0 non-blocking).
