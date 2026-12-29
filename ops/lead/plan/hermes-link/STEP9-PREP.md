# Step 9: launch preparation

Prepared 2026-12-30 against `dev` = `main` = `ba45bc7`. No lane was started; no tests, peers or Git writes. Paths are relative to the workspace folder.

## 1. Findings of the last score

Last score: round 3, 96/100, approve, three findings, none blocking. None was in the plan yet; all three are now.

| Finding | Worked in |
|---|---|
| 3.1 A rule can stay present while the firewall itself is off (-2) | DESIGN, Result check: firewall on for every active profile, and the rule active with the expected action, direction and account. HL3 test `test_firewall_off_on_an_active_profile_refuses`. R8 names it. |
| 3.2 Who owns the guard hook between lanes 2 and 3 (-1) | HL2 exposes the hook, HL3 supplies the checks. HL4 does the wiring, where the finding named lane 3: `mcp` may import only `application` and `contracts`, and `system` may not import `application` (`tests/qualification/test_g1.py`, rules IB-4 and IB-5). |
| 3.3 Relative link to the score folder (-1) | Plain text. |

## 2. Drift and corrections

Backlog 94 does not collide with step 9: it changed none of the files that a lane owns. The reader, the lexical index and the span code are unchanged since the plan was written.

| Seen in the repository | Correction |
|---|---|
| The lane tools accept only `src/`, `tests/`, `static/` and three root files, so `tools/hermes_link/` cannot be a lane path | Launcher and guard go to `src/cognia/system/hermes_link/`; the evidence runner is a lead tool in `run/` of this folder |
| Everything under `src/cognia` goes into the wheel, but the link stays out of the first release | One name pattern `hermes_link*`, excluded in `pyproject.toml` (HL0). Tried on an invented tree: the probe files are in the wheel without the line and absent with it |
| The plan named folders, not files | Exact file lists, test names and red causes per lane |
| `load_allowlist(recipient="local")` also accepts `any`, and the parser accepts later 1.x schemas | The link checks for exactly `local` and `1.0` itself (HL2) |
| `test_s12_no_switch` fixes the parameters of `load_snapshot`; `canon_snapshot.py` may import only the standard library | Shared parser stays in that file, span adapter in a new one, a disposition row in `test_g1.py` |
| Job Object code already exists in `src/cognia/lab/engines/_windows_job.py`; it starts one process per Job and gives it no input or output | HL3 extends and reuses it. DESIGN now says "Job members at creation" instead of "assign while suspended" |
| `tests/integration/` does not exist | HL0 creates it |
| Export files stored in Git could change bytes at checkout | HL0 builds them in code |
| Backlog 92 is closed (`4eb2f3f`); some line numbers in ANALYSIS have moved | Noted in ANALYSIS |
| `lane_block.py` found no lane in the plan of wave 1245 | Lanes now have headings and `Owned` rows that it reads, so `lane_after.sh` can build the blocks and check readiness and overlap itself |

For the next docs lane: `docs/BACKLOG.md` section G still asks who writes the exporter; the decision of 2026-12-28 answers it.

## 3 to 6. Dependencies, lanes, rescore, questions

Replaced by [Fix round 1](#fix-round-1-2026-12-30). The two checks quote the earlier text.

## 7. Not checked in the first preparation

- No test, lane tool or launch command was run, and no lane started, apart from the block, ready and wheel trials named above. `LANE_CHECK_ONLY=1` is `NOT_RUN`.
- Loopback under the rule, reading firewall state without elevation and the time of that reading before each result: `NOT_RUN`.
- Whether Hermes starts a new MCP server per question: not tested; Q4 rests on the trial record.
- The state of the exporter in the other repository: not opened.
- Line numbers in ANALYSIS were not rechecked one by one.
- The copy of the plan under `cognia/ops/lead/` is now older than this one; the lead refreshes it.

## Fix round 1 (2026-12-30)

Input: `REVIEW-P1.md` (78/100, F1 to F10, here P1) and `review-ag/REVIEW.md` (84/100, F1 to F6, here AG), plus the lead's five directions. All 16 findings are accepted. In three places the solution differs from the proposed one; the reason stands in the row.

### Findings

| Finding | Change |
|---|---|
| P1-F1, AG-F1 replacement without a lane | DESIGN, Replacement and proof: five steps, one owner `lifecycle.py`. PLAN, lane HL3B, tests HL3B-1 to 8; HL4-4 only rehearses that code. HL4 now has its own test table. |
| P1-F2 linked account not shut out | R12. DESIGN, Account, folders and who acts. Kit lane HLM sets the entries, M0 probes them, HL3B-15 refuses a start while a closed place is reachable. |
| P1-F3 no lane for the Hermes setup | HL3B: `profile.py` with instruction, access list and runtime copy (HL3B-9 to 12). DESIGN names how code, Python, Hermes and model reach the account: copies in `runtime/` with a manifest. A checkout with venv alone would not do, because its base Python lies on the closed drive. |
| P1-F4 reply side, deadline, link error | DESIGN, Answer handling: four outcomes. `reply.py` in HL3 (HL3-14, 15), time limit HL3-9, link errors HL3-7 and 8, contract oracle HL0-3 and 4. |
| P1-F5 end of the server, one session per question | DESIGN, One session per question. Differs: an exclusively created `server.json` with process ID and start time and a wait on that process, instead of a named mutex. It also notices a crash, needs no Windows call in the server and refuses the second start by itself. The model server stays up between questions, so the model is not loaded for each. |
| P1-F6 cheap stop too late | M0 with the kit lane HLM as first deliverable. The real Windows readers moved to HL4, which is last anyway. The probe whether Hermes starts a new server per question is in M1, not M0: it needs the runtime copy, and the design no longer depends on the answer, because each question gets its own Job. |
| P1-F7 checks without a test | HL3B-11, 13, 14 and 15, HL3-4 and 5, HL4-1 for the real readers; M1 runs them all under the linked account. Restore points and other values that need elevation come from the host receipt of the administrator session. |
| P1-F8 who acts | DESIGN, table "Who"; PLAN, Runs on the PC, including `heavy.lock`. |
| P1-F9, AG-F6 request not answerable alone | `_pkg/briefs/w9-hermes-exporter.request.md` rewritten: format, allowlist, open points, seeded faults, flag `synthetic: false`, 16 MiB, delivery folder. No reference to a plan file. |
| P1-F10 constants and blocks | DESIGN, table of limits. The constants are in product code, HL2-8 and HL3-9 compare them with the contract. The rows of HL0, HL2, HL3 and HL3B name the contract file and its symbols. The "generated handoff" sentence is gone. |
| AG-F2 decisions Q2, Q4, Q5 not in the plan | DESIGN (limits, one session per question) and PLAN, HL4 row Start. The sentence that made HL4 wait for all lanes is gone. |
| AG-F3 allowlist is not exact | DESIGN, Export and admission 4; HL2, Repository limits; HL2-5 names all cases. |
| AG-F4 stale HL3 text, host tests, `cwd` | HL3 covers the three guard decisions only; the control record and the server's exit are in HL2 (HL2-6, 13, 14). Host tests HL3B-11 and 14. `cwd` in HL3, Repository limits, and HL3-1, 2. |
| AG-F5 wheel probe | HL0-1: one flat file and a nested folder with `.py` and `.ps1`. Tried on an invented tree: present without the exclusion, absent with it. |

Follow-ups taken: the guard's expected rule is compared with the setup script (HL3-12); `test_guard_cases_cover_every_check` is dropped; HL3 is split; `test_g1.py` is in the HL3 and HL3B test paths; refusal text also in the content (HL2-17); the index is built at the first search because of the discovery deadline. Not taken: a source distribution would still carry the link files. The repository is public anyway.

**Completeness.** REQUIREMENTS now has 46 numbered pass clauses. The lane tables (clause, design element, test, oracle) hold 66 tests in six lanes and 10 seeded faults for the maintainer. The coverage index in PLAN is generated from them. The generator stops at a clause without proof and at a test with an unknown clause; it passed. It proves that every clause has an entry, not that each oracle is strong enough.

### Lanes

| Lane | Suffix | Owned files | Starts after | Kind of work |
|---|---|---|---|---|
| HLM | `hermes-kit` | 4 (new) | nothing | Product code: PowerShell for the owner, needs careful review |
| HL0 | `hermes-contract` | 5 (`pyproject.toml` exists) | nothing | Tests, one build setting |
| HL1 | none | the maintainer's | the request | Outside Cognia |
| HL2 | `hermes-reader` | 9 (3 exist) | HL0 | Product code, core |
| HL3 | `hermes-launcher` | 8 (1 exists) | HL0, HLM | Product code, Windows processes |
| HL3B | `hermes-workspace` | 6 (new) | HL0, HLM | Product code, files and access lists |
| HL4 | `hermes-wiring` | 7 (new) | HL2, HL3, HL3B | Product code, integration tests |

The 39 `Owned:` lines of the six blocks have no duplicate. Previews: `_pkg/briefs/w9-<lane>.block.txt`; `lane_after.sh` builds the real ones from the plan. What is at risk if a lane runs before M0 stands in PLAN, Ordered lanes.

Ready lines, each at the start of a line in `PLAN.md`, with the score of the new check. On a temporary copy with an invented score `lane_ready.py` accepted those of HLM, HL0, HL3 and HL3B.

```text
Ready HLM: score SCORE, base ba45bc7, carried
Ready HL0: score SCORE, base ba45bc7, carried
Ready HL2: score SCORE, base <dev after both merges>, carried hermes-contract hermes-kit
Ready HL3: score SCORE, base <dev after both merges>, carried hermes-contract hermes-kit
Ready HL3B: score SCORE, base <dev after both merges>, carried hermes-contract hermes-kit
Ready HL4: score SCORE, base <dev after the three merges>, carried hermes-reader hermes-launcher hermes-workspace
```

From Git Bash in the workspace folder. `LANE_CHECK_ONLY=1` in front checks and starts nothing.

```sh
LANE_FULL=1 bash _pkg/tools/lane_after.sh hermes-link "" <<'S'
HLM|hermes-kit|auto|2|tests/system/test_hermes_link_kit.py|feat: setup and measurement kit for the Hermes link account
HL0|hermes-contract|auto|2|tests/integration/test_hermes_link_contract.py|test: contract, oracle and wheel exclusion for the Hermes link
S
```

```sh
LANE_FULL=1 bash _pkg/tools/lane_after.sh hermes-link "hermes-contract hermes-kit" <<'S'
HL2|hermes-reader|auto|2|tests/retrieval/test_canon_snapshot.py tests/retrieval/test_hermes_link_spans.py tests/application/test_hermes_link.py tests/mcp/test_hermes_link.py tests/qualification/test_g1.py|feat: read-only snapshot link with two tools (invented text only)
HL3|hermes-launcher|auto|2|tests/system/test_hermes_link_launcher.py tests/system/test_hermes_link_guard.py tests/system/test_hermes_link_reply.py tests/lab/engines/test_windows_job.py tests/lab/engines/test_engines.py tests/qualification/test_g1.py|feat: contained launcher, guard and reply check for the Hermes link
HL3B|hermes-workspace|auto|2|tests/system/test_hermes_link_lifecycle.py tests/system/test_hermes_link_profile.py tests/system/test_hermes_link_host_checks.py tests/qualification/test_g1.py|feat: replacement, locked profile and host checks for the Hermes link
S
```

```sh
LANE_FULL=1 bash _pkg/tools/lane_after.sh hermes-link "hermes-reader hermes-launcher hermes-workspace" <<'S'
HL4|hermes-wiring|auto|2|tests/integration/test_hermes_link.py tests/system/test_hermes_link_readers.py tests/qualification/test_g1.py|feat: wire the Hermes link and its Windows readers
S
```

`lane_go.sh` merges by itself after fresh approvals. If a session agent writes both phases, it leaves the edits uncommitted, or the lane tools cannot resume from green. Any departure from DESIGN is tested by its effect. The 4 to 5 h in the request list were estimated for fewer lanes.

### Questions

Lead decisions now in the plan: link code may merge before the first release, with new release checks afterwards; HL4 on stand-in exports; one session per question; 16 MiB; order of step 11 unchanged. No lead question is open.

For the owner, in PLAN, Owner questions:

- **Q3 (changed).** One administrator session with our script: account, link root, rule, deny entries and measurement together. Recommendation: yes, as soon as HLM is merged. No lane waits for the answer.
- **Q5 (new).** Close whole data drives for the linked account? Recommendation: yes, with the link root outside the entry.
- **Q6 (new).** Start the runs under the linked account and type the password: once for M2, twice each for M1 and M3. Recommendation: yes.

Q1, Q2 and Q4 of PLAN stay for the gate.

### Not checked

- No test, lane, launch command or `LANE_CHECK_ONLY=1` was run. The trials were: block builder, `read_owned`, `review_scope`, `lane_ready.py` on a temporary copy, and the wheel build of an invented tree.
- Nothing was measured on the linked account. Open until M0: loopback under the rule, reading rule and firewall state without elevation, the time for that, starting a program as the account from the administrator session, and the time to write the deny entry over a data drive.
- That a copied Python runs from `runtime/` for another account, and how large the copy is.
- Hermes was not started. That its one-shot call reads the question and ends as described rests on the trial record.
- Whether 16 MiB fits the 10-second discovery deadline. M1 measures it.
- The exporter's repository was not opened, and the request was not sent.
- The copy of this plan under `cognia/ops/lead/` is older; the lead refreshes it.
