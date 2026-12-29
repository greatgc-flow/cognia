VERDICT: approve
SCORE: 92/100

# Recheck: read-only Hermes link (step 9), assembled plan after fix round 1

Candidate reviewed: `_pkg/plan/hermes-link/` (`REQUIREMENTS.md`, `ANALYSIS.md`, `DESIGN.md`, `PLAN.md`, `STEP9-PREP.md`), the six preview blocks `_pkg/briefs/w9-{HLM,HL0,HL2,HL3,HL3B,HL4}.block.txt`, and `_pkg/briefs/w9-hermes-exporter.request.md`, against `cognia` (`dev` = `main` = `932e4ed`, product code unchanged since `ba45bc7`).

The fix round closed all 16 findings from `REVIEW-P1.md` (78/100) and `review-ag/REVIEW.md` (84/100) at their causes in the canonical files. The remaining four findings below (-8 points total) are targeted, concrete fixes that should be applied before dispatching `HLM`, `HL3B`, and `HL4` (especially F2 before `HLM` and F1 before `HL3B`), without requiring another full-plan rescore.

---

## 1. Status of the 16 earlier findings

| Earlier finding | Status | Canonical evidence |
|---|---|---|
| P1-F1 Replacement and withdrawal have no implementing lane | **closed** | `DESIGN.md:54-62` (`lifecycle.py`, 5 steps); `PLAN.md:145-156` (lane `HL3B`, `HL3B-1` to `HL3B-8`); `PLAN.md:177` (`HL4-4` rehearses it). |
| P1-F2 Nothing establishes or checks that the linked account is shut out | **closed** | `REQUIREMENTS.md:20` (`R12a`–`R12c`); `DESIGN.md:37-45`; `PLAN.md:51-63` (`HLM`), `:163` (`HL3B-15`), `:196` (`M0`). |
| P1-F3 "Hermes setup" has no lane (profile, instructions, ACLs, runtime) | **closed** | `DESIGN.md:41,69`; `PLAN.md:145-160` (`HL3B`, `profile.py`, `HL3B-9` to `HL3B-12`). |
| P1-F4 Reply-side rules have no component; deadline and link error untested | **closed** | `DESIGN.md:73-81`; `PLAN.md:74-75` (`HL0-3`, `HL0-4`), `:133-135,140-141` (`HL3`, `reply.py`, `HL3-7` to `HL3-9`, `HL3-14`, `HL3-15`). |
| P1-F5 Launcher cannot learn MCP server ended; one session per question | **closed** | `DESIGN.md:68` (`server.json` exclusive create + PID/start time + Job check + process wait); `PLAN.md:111` (`HL2-15`), `:131-133` (`HL3-5` to `HL3-7`). |
| P1-F6 Cheap stop point comes after the lanes | **closed** | `PLAN.md:35-63,196` (`HLM` first deliverable with `HL0`; `M0` runs as soon as `HLM` merges; real readers moved to `HL4`). |
| P1-F7 R7 and R8 checks without a test | **closed** | `PLAN.md:130-131` (`HL3-4`, `HL3-5`), `:159-163` (`HL3B-11`, `HL3B-13` to `HL3B-15`), `:174` (`HL4-1`), `:197` (`M1`); elevated settings via admin host receipt. |
| P1-F8 Who acts under the linked account is not said | **closed** | `DESIGN.md:47-52` ("Who" table); `PLAN.md:20,194-201` (`Q6`, Runs on the PC, `heavy.lock` held by agent in normal account). |
| P1-F9 Request to maintainer not answerable alone | **closed** | `_pkg/briefs/w9-hermes-exporter.request.md:1-63` rewritten self-contained with v1.0 schema, allowlist, 4 open points, 11 seeded faults, `synthetic: false`, 16 MiB, delivery folder, no plan references. |
| P1-F10 Contract constants and blocks | **closed** | `DESIGN.md:21-33` (limits table in product code); `PLAN.md:104` (`HL2-8`), `:135` (`HL3-9`); `w9-{HL0,HL2,HL3,HL3B}.block.txt` name `contract.py` and symbols; "generated handoff" sentence removed. |
| AG-F1 R6 replacement, purge, lock and crash recovery unowned; HL4 missing tests | **closed** | Same as P1-F1; `PLAN.md:166-180` adds `HL4` test table (`HL4-1` to `HL4-6`). |
| AG-F2 Lead decisions Q4 and Q5 absent from DESIGN/PLAN/blocks; Q2 conflict | **closed** | `DESIGN.md:23,28,68` (`MAX_SNAPSHOT_BYTES = 16 MiB`, `MAX_SEARCHES = 3` per session, one session per question); `PLAN.md:170` (`HL4` starts on `HL0` stand-ins without waiting for `HL1`). |
| AG-F3 HL2 misses `canon_snapshot.py` non-exact allowlist behavior | **closed** | `DESIGN.md:11`; `PLAN.md:94,101` (`HL2` Repository limits + `HL2-5` `test_admission_refusals`); `w9-HL2.block.txt:25,32`. |
| AG-F4 Stale HL3 text, missing host tests, missing `cwd` in `_windows_job.py` | **closed** | `PLAN.md:122,124,127-128` (`HL3` covers 3 guard decisions only; `cwd` added to `_windows_job.py` and `HL3-1`/`HL3-2`); host tests in `HL3B-11,14`. |
| AG-F5 HL0 wheel-exclusion test does not probe nested directory + `.ps1` | **closed** | `PLAN.md:72` (`HL0-1` tests flat `retrieval/hermes_link_probe.py` plus nested `system/hermes_link/{__init__.py, launcher.py, setup.ps1}`). |
| AG-F6 Maintainer request omits `synthetic` flag and assumes plan access | **closed** | Same as P1-F9 (`w9-hermes-exporter.request.md:39,63`). |

### Assessment of the three alternative solutions

1. **P1-F3 (`runtime/` copy + manifest instead of checkout + venv):** **At least as good (better for isolation).** A venv links back to its base Python on a closed drive or user profile; copying into `runtime/` avoids poking holes in the closed-drive ACL boundary. Trade-off (disk space and untested copied-Python portability) is honestly listed in `STEP9-PREP.md:155` and `PLAN.md:273`. (See section 5 on trimming the runtime manifest for the invented trial.)
2. **P1-F5 (Exclusive `server.json` with PID/start time + process wait instead of a named mutex):** **Better.** Needs no Win32 calls in `mcp/hermes_link.py`, atomically blocks a second server start in the same session folder, gives the launcher the PID/start time needed to verify Job membership, and detects crashes via OS process handle wait. Keeping the model server up in its own Job across questions avoids reloading weights per question.
3. **P1-F6 (`HLM` + `M0` first; real readers in `HL4`; Hermes one-shot probe in `M1`):** **Better.** `M0` runs with zero Cognia Python code right after `HLM` merges. Moving the Hermes one-shot probe to `M1` keeps `M0` pure OS/firewall/ACL verification, and each question now gets its own Job regardless.

---

## 2. New findings (all in one pass)

### F1 — Medium-High: `Purge` and `Install` break Windows NTFS ACLs on `export/` and `work/` (-3)
- **Where:** `_pkg/plan/hermes-link/DESIGN.md:37-45,58-59`; `_pkg/plan/hermes-link/PLAN.md:145-163` (`HL3B`, `HL3B-4`, `HL3B-6`).
- **Impact:** `DESIGN.md` gives `work/` **write** and `export/` **read** for the linked account under a non-inheriting link root, then has `Purge` delete both trees and `Install` copy to a new folder on the same volume and rename it to `export/`. On Windows NTFS this fails in ordinary use during `M1` and real replacements:
  1. Deleting `work/` destroys its explicit Write ACE for the linked account; recreating `work/` as the non-admin operator inherits only the link root's Read/Traverse ACE (or if the link root granted Write, `control/`/`profile/`/`export/` would inherit Write, violating R8c/R12a).
  2. Staging the candidate outside the link root on the same data drive (drive D) and renaming it into `export/` preserves the source folder's security descriptor (including the inherited **Deny** ACE from drive D), making `export/` unreadable to the linked account.
- **Fix:** Update `DESIGN.md` (Replacement 2 & 3) and `HL3B` (`lifecycle.py`): require `setup.ps1` to grant the operator Full Control on the link root, require `Install` to stage *inside* the link root (never outside its protected ACL), and either (a) purge all *contents* of `export/` and `work/` (verifying zero remaining entries) while keeping the ACL'd directories, or (b) explicitly re-apply and verify the linked account's Read ACE on `export/` and Write ACE on `work/` after recreation. Add an ACL check to `HL3B-4` or `HL4-4`.

### F2 — Medium: `HLM-1` and `HLM-3` conflict with `M0` and Windows SID/probe ordering (-2)
- **Where:** `_pkg/plan/hermes-link/PLAN.md:57,59,196`; `_pkg/briefs/w9-HLM.block.txt:24,26`.
- **Impact:** `HLM` is the first lane to dispatch, and its acceptance table has three contradictions:
  1. `HLM-1` orders the JSON plan as `link root with its access list, account, rule, deny entry per data drive, receipt, two probe runs` — the link root's ACL cannot name the linked account's SID before the account exists.
  2. `M0` (`PLAN.md:196`) runs `probe.ps1` **before** and **after** installing the firewall rule and deny entries, whereas `HLM-1` places both probe runs at the end (after blocking, so the "before" probe can never pass).
  3. `HLM-3` states "Each planned action has exactly one undo action, in reverse order," which does not fit read-only probe runs (only temporary canary files need cleanup).
- **Fix:** Update `HLM-1` to the executable sequence: `account`, `link root with its access list` (non-inheriting), `before-probe` (with canary cleanup), `rule`, `deny entry per data drive`, `receipt`, `after-probe` (with canary cleanup). Narrow `HLM-3` to every *state-changing* planned action (receipt, deny entries, rule, link root, account) in reverse order, with `-Undo` refusing if the link is open or Jobs are active.

### F3 — Low-Medium: `HL4-1` oracle passes even when every real Windows reader is broken (-2)
- **Where:** `_pkg/plan/hermes-link/PLAN.md:174` (`HL4-1`); `_pkg/briefs/w9-HL4.block.txt:26`.
- **Impact:** `HL4-1` (`test_real_readers_return_a_value_or_unreadable`) passes if "every reader returns a typed value or `STATE_UNREADABLE`, never a silent good value." A broken `readers.py` whose queries all fail and unconditionally return `STATE_UNREADABLE` satisfies this oracle, deferring discovery until `M1`.
- **Fix:** Split `HL4-1`'s assertion: require readers that are always readable in the normal account (profile digest on a temp file, firewall/hibernation/dump/index queries that succeed unelevated, closed-place probe on a temp folder with and without a deny ACE) to return concrete expected typed values, and verify `STATE_UNREADABLE` separately against a missing/unreadable target.

### F4 — Low: Host receipt schema is uncontracted between `HLM` and `HL3B`; `STEP9-PREP.md` Ready template still cites `ba45bc7` (-1)
- **Where:** `_pkg/plan/hermes-link/PLAN.md:53,148,162` (`HLM`, `HL3B`, `HL3B-14`); `_pkg/plan/hermes-link/STEP9-PREP.md:112-113`.
- **Impact:** Unlike `RECORD_FIELDS`, `LIMITS`, and `GUARD_REASONS`, the host receipt written by `setup.ps1` (`HLM`) and validated by `host_checks.py` (`HL3B-14`) has no named fields in `DESIGN.md`, `HLM`, or `HL3B` (and no cross-check test analogous to `HL3-12`), risking key drift until `HL4`/`M1`. Separately, `STEP9-PREP.md:112-113` templates `base ba45bc7` instead of current `dev` (`932e4ed`); `lane_ready.py` still accepts `ba45bc7` as an unchanged ancestor, so this is cosmetic.
- **Fix:** Name the receipt's JSON fields (e.g., `account_sid`, `link_root`, `restore_points_excluded`, `backup_excluded`, `written_utc`) in `DESIGN.md` or `HLM`, reference `setup.ps1`'s receipt format in `HL3B` `Seams`, and update the Ready template base in `STEP9-PREP.md` to `932e4ed`.

### Follow-ups (non-blocking, 0 points deducted)
- **Atomic + exclusive `server.json` write (`DESIGN.md:68`):** Creating `server.json` with mode `'x'` and then writing JSON leaves a brief window where the launcher could read a partial file; writing a temp file and linking it (`os.link`) or retrying `JSONDecodeError` briefly on startup closes the race.
- **`HL2-11` (`test_reading_changes_nothing`) red cause:** Marked `control` (no negative control proving the fingerprint helper detects a change, unlike `test_s9_fingerprint_detects_change` in `test_canon_snapshot.py`). Still a valid invariant check, not a tautology.
- **System DNS & raw pagefile:** Correctly disclosed as remaining risks at Owner Gate 3 (`R7d`, `R8f`).

---

## 3. Whole-plan check (the six points of the first brief + fix-round additions)

### Coverage index and deep sample of 12 clauses
- All **46 pass clauses** (`R1a`–`R12c`) in `REQUIREMENTS.md` appear in the `Coverage` table (`PLAN.md:214-263`) and map to concrete tests (66 across 6 Cognia lanes), maintainer seeded faults (10 rows in `HL1`, expanded to 11 in the request), PC runs (`M0`–`M3`), or Owner Gate items (1–5).
- **Oracles that can only pass (or pass on a broken stub):**
  - **`HL4-1`** (`test_real_readers_return_a_value_or_unreadable`): can pass if every reader unconditionally returns `STATE_UNREADABLE` (**F3** above).
  - Control-only tests (`HL0-2`, `HL2-1`, `HL2-11`, `HL3-1`): `HL0-2` includes an invented bad import (strong); `HL2-1` and `HL3-1` are regression guards for existing callers (`R11b`, appropriate); `HL2-11` is a pure fingerprint-equality check (noted as follow-up). All other 61 Cognia tests have explicit failing-first red causes and falsifiable oracles.
- **Deep sample (12 clauses):**
  1. **R1b** -> `HL1-2` (request fault 2): ungraded companion beside graded main entry must be withheld. Falsifiable.
  2. **R2a** -> `HL1-4` (request fault 4): percent-encoded, case-folded, and alternate-Unicode withheld name across 6 fields. Falsifiable.
  3. **R4c** -> `HL2-5`: tests recipient `any`, extra entry outside allowlist, allowlisted ID absent or withheld; exact `synthetic: false` admitted. Matches `canon_snapshot.py` gaps. Strong.
  4. **R4e** -> `HL2-6`, `HL3B-8`: disabled/missing/rolled-back/unreadable record stops next result; equal/lower export number refused. Strong.
  5. **R5c** -> `HL2-3`, `HL4-3`: hits before and after blank and CRLF lines match hand-counted contract lines. Strong.
  6. **R6a** -> `HL3B-1`, `HL3B-2`: durable close survives kill; purge refuses while enabled; second concurrent operator process changes nothing. Strong.
  7. **R6d** -> `HL3-10`, `HL3B-3`: marker written before record read; live PID returns `SESSION_OPEN`; dead PID or reused PID with different start time requires purge before publish. Strong.
  8. **R7b** -> `HL3B-14`, `HL4-1`, `M1`: all 6 host settings tested bad/unreadable/good + receipt check in `HL3B-14`; real readers in `HL4-1` (**weak oracle, F3**) and `M1`.
  9. **R8b** -> `HL2-6,13,14`, `HL3-10,11,12`, `HL4-1,2`, `M1`: end-to-end coverage across control record, profile digest, active-profile firewall, rule fields tied to `setup.ps1 -Plan`, and loopback listener. Strong (modulo F3).
  10. **R8d** -> `HL3-2,3,4,5`, `M1`: shared Job + handles + `cwd`, failed assignment starts nothing, killed launcher ends grandchildren, out-of-Job server gives `LINK ERROR`. Strong.
  11. **R9e** -> `HL0-3`, `HL2-10`, `HL3-14`, `HL3B-10`, `HL4-3`, `M2`: independent oracle `check_answer` rejects missing/wrong/off-by-one citations; `reply.py` hides rejected text; `evidence.jsonl` carries no entry text. Strong.
  12. **R12c** -> `HLM-1,2,3,4`, `HL3-12`, `M0`: secure-prompt-only password, non-admin refusal, JSON plan, undo (**ordering/undo contradiction in F2**).

### Two new lanes (`HLM`, `HL3B`), owned-file disjointness, and order
- **`HLM` (`hermes-kit`, 4 files):** Clean, standalone PowerShell kit with `-Plan`/`-Apply`/`-Undo` and `probe.ps1`. Fix F2 before dispatch.
- **`HL3B` (`hermes-workspace`, 6 files):** Clean split from `HL3`, properly owning `lifecycle.py`, `profile.py`, `host_checks.py`. Fix F1 and F4 before dispatch.
- **Disjoint ownership (proven from the 6 `w9-*.block.txt` files):** `HLM` (4) + `HL0` (5) + `HL2` (9) + `HL3` (8) + `HL3B` (6) + `HL4` (7) = **39 unique paths, 0 duplicates**. Layering rules in `cognia/tests/qualification/test_g1.py` (`IB-0`..`IB-5`, `CS-1`, `FZ-1`/`FZ-2`) are respected by all 6 lanes, including `HL4` (`application/hermes_link_wiring.py` bridges `mcp` and `system`; `system/hermes_link/main.py` does not import `application` or `mcp`).
- **Order and cheap stop:** `HLM` and `HL0` start immediately with zero dependencies; `M0` runs as soon as `HLM` merges, making the OS/firewall/ACL measurement the earliest possible stop. No lane waits for the owner's answer (only `HL4` pauses if `M0` has failed by then), and the risk table (`PLAN.md:39-47`) accurately states what is at risk if `HL2`/`HL3`/`HL3B` run before `M0`.

---

## 4. Owner's part and maintainer request

### Owner's part
- **Admin session:** Owner reviews `setup.ps1 -Plan` JSON, runs `setup.ps1 -Apply` once as administrator, and types the linked-account password at a secure prompt (never stored, passed as a parameter, or converted to plain text). Creates account, link root + explicit ACLs, firewall rule, data-drive deny entries, host receipt, and runs `probe.ps1` before/after (subject to F2 ordering fix). Undone by `setup.ps1 -Undo` in reverse order.
- **Linked-account runs:** Owner starts runs with one command and typed password: twice for `M1`, once for `M2` (agent holds `heavy.lock` in normal account), twice for `M3`. No agent handles a password, administrator action, or real data.
- **Owner questions (`PLAN.md:14-21`, `STEP9-PREP.md:144-150`):** All six (`Q1`–`Q6`) are clear, complete, carry sound recommendations, and are answerable in one line each (`Q3`, `Q5`, `Q6` now; `Q1`, `Q2`, `Q4` at the gate).

### Request to the maintainer (`_pkg/briefs/w9-hermes-exporter.request.md`)
- **Answerable alone:** Yes. Zero references to Cognia plan files; full v1.0 schema, allowlist JSON, 4 open points, 11 seeded faults, `synthetic: false`, 16 MiB cap, and delivery folder are all inline. Verified `allowlist_version`/`commit`/`recipient`/`ids` fields against `cognia/src/cognia/retrieval/canon_snapshot.py:185`.
- **Privacy and examples:** Nothing private; invented examples only (`demo-a`, `demo-b`, `demo-secret`, `p57`/`p057`). Ready to hand over as-is.

---

## 5. Weight vs. purpose (what could be cut without losing a requirement)

The fix round grew the Cognia work from 4 lanes / 27 files to 6 lanes / 39 files / 66 tests. Most of that growth was necessary to close real gaps (`HLM` for `R12`/`M0`, `HL3B` for `R6`/`R8c`). One item is heavier than an invented-text trial needs and could be trimmed without losing any requirement clause:

- **Full `runtime/` copy + digest manifest (`DESIGN.md:41`, `HL3B-12`):** Copying Python, packages, Hermes, the model server, and a multi-GB model file into `runtime/` and hashing them into a manifest adds significant disk/startup cost and an unverified copied-Python assumption (`STEP9-PREP.md:155`). `R8c` requires locking the *Hermes profile* digest, and `R12a` only requires `runtime/` to be read-only for the linked account — neither requires a full runtime digest manifest. Dropping the manifest check (`HL3B-12`) and keeping the model file in one read-only location (instead of duplicating GBs of weights) cuts weight with zero requirement loss.

---

## Checked and NOT_RUN

- **Checked (via `read_file`):**
  - Base rules: `cognia/ops/lead/workspace/AGENTS.md`, `cognia/AGENTS.md`.
  - Earlier reviews and brief: `_pkg/briefs/rev-w9plan.md`, `_pkg/plan/hermes-link/REVIEW-P1.md`, `_pkg/plan/hermes-link/review-ag/REVIEW.md`.
  - Candidate plan: `_pkg/plan/hermes-link/{REQUIREMENTS,ANALYSIS,DESIGN,PLAN,STEP9-PREP}.md`.
  - Blocks & request: `_pkg/briefs/w9-{HLM,HL0,HL2,HL3,HL3B,HL4}.block.txt` (owned headers, review scopes, embedded headers), `_pkg/briefs/w9-hermes-exporter.request.md`.
  - Repository & tools: `cognia/tests/qualification/test_g1.py` (lines 1–120, 250–360), `cognia/src/cognia/retrieval/canon_snapshot.py` (lines 160–200), `_pkg/tools/{lane_ready.py,lane_block.py}`.
- **NOT_RUN:**
  - `git log`, `git show --stat`, `rg`: not run because command CWD is the review output folder (not a Git repo) and `cd`/`git -C` are disallowed; all file checks used `read_file`. `dev` = `main` = `932e4ed` (product code unchanged since `ba45bc7`) is taken as stated by the brief.
  - Tests (`pytest`), `pyright`, lane tools, Git writes, peers, providers, and PC/firewall/ACL qualification: `NOT_RUN` per brief.
