# Cognia — Final pre-TDD handoff (2026-12-12)

**Owner-selected product name:** Cognia. **Design status:** 92/100 conservative self-review, meets requested ≥91 design threshold; G0 and Q0 OPEN, product/real-model execution NOT_RUN. This is the final design handoff for this revision, not a finished application or authorization to deploy. Existing CKS IDs and source filenames are intentionally preserved. No public package/repository/domain/trademark uniqueness check or registration has been performed.

## Read in order

1. `CKS_Pre_TDD_Design_Rev5.md` §§20–27: immutable normative baseline; all earlier requirements and deferred dispositions remain applicable. SHA-256 `8cb35026f92fbfb0d6e91e4805426222ac1030cf8d4a7ae5ee36bd2f4d1fe75d`.
2. `G0_REVIEW.md`: decision register M-O01–06, inherited O01–17, DTO-01–08, approval boundaries. This historical review remains valid; the product display name alone is now selected. Actual repository/base, contract owner and integration boundary remain open.
3. `Cognia_Execution_Plan.md` (Rev.3): current sequencing/Workbench/WebUI supplement. Replaces the earlier execution-plan revision within this package, not the original CKS design. Includes UI01–24, experimental-only scope and gate separation.
4. `package_audit.json`, `audit_results.json`, candidate DTOs and vectors: generated review evidence, never a substitute for normative text or signed approval.

## Score and changes

Fixed baseline rubric Rev.5 §26.2: 46 of 50 documented criteria × 2 = **92/100**. The exact category breakdown is below. Four criteria remain open and score zero. No bonus for passing static scripts or selecting a name. Preserve the fixed rubric instead of changing weights to reach target.

| Category | Score / 10 | Evidence / remaining issue |
|---|---:|---|
| Scope & trace | 10 | §§20,27; original hash and ID checks |
| Architecture & abstraction | 10 | §§15–23; execution plan §§4.3,4.7 |
| Data & provenance | 10 | §§21,24; immutable experiment provenance §4.8 |
| Compiler & Wiki | 10 | §§21–25; unchanged promotion boundary |
| Execution & recovery | 10 | §§21–25; attempt/fence/reconnect candidate §4.8 |
| Retrieval & scale | 10 | §§23,25; model-free and real-model comparison plan |
| Interface contracts | 8 | DTO-01–08 and full operation response/port freeze still OPEN |
| Safety & operations | 8 | reference host and concrete approved retention policy OPEN |
| TDD & evidence | 8 | independent 460-case gold labeling/freeze OPEN |
| Delivery & governance | 8 | independent review and owner G0 approval OPEN |
| Total | 92 | Author design assessment, not empirical readiness or independent review |

Extension review: new Workbench scope is assessed separately from the fixed product rubric. Ten categories with five equally weighted design criteria (2 points each); a criterion counts only when the corresponding deliverable is documented; actual runtime checks remain NOT_RUN. This is an author checklist, not external certification.

| Category | Documented criteria (each 2 points) | Score |
|---|---|---:|
| Product/ownership | name, CKS boundary, integration ownership policy, shared facade; actual Engram API/repo mapping OPEN | 8 |
| UX | navigation, simple/advanced, first-run readiness, progress/cancel, localization/accessibility | 10 |
| Artifacts | inspect/plan/confirm, revision/hash, shard/auxiliary files, cache/ref removal, gated/license | 10 |
| Runtime | capability detection, explicit unsupported, admission, retry/fence, offline baseline | 10 |
| Data & evaluation | dataset mapping, fixed sample, comparison axes, coverage/denominator, gold separation | 10 |
| Evidence | immutable run spec, per-case refs, metric units, export/rerun, feedback vs approval | 10 |
| Interface | use-case families, common facade, status semantics, actor/namespace; exact frozen lab schema OPEN | 8 |
| Security | localhost, egress/secret guard, untrusted formats, cache deletion guard; approved Q0 policy/host OPEN | 8 |
| Scheduling/TDD | two quick wins, 4 lanes, DAG checks, UI01–24, G1/G2/G4 separation | 10 |
| Governance | name/ID preservation, no main merge, handoff, NOT_RUN separation; independent extension review OPEN | 8 |
| Total | 46/50 × 2 | 92 |

Conservative final design score = min(fixed core score, extension score) = 92/100. Both meet ≥91; no increase in numerical score is claimed from a changed rubric. Improvements are substantive: formal brand/ownership boundary, immutable acquisition and run plans, job lifecycle and retry semantics, explicit scope/consent and integrity distinction, comparison fairness, eight additional acceptance oracles, normalized schedule with actual precedence and capacity checks, and reproducible handoff. Actual product score remains NOT_RUN.

## Reproduce evidence

From an extracted copy, verify `SHA256SUMS` before regenerating reports (e.g. `sha256sum -c SHA256SUMS` on Linux, or equivalent SHA-256 tooling on Windows). Run with Python and jsonschema available: `python verify_package.py`. This runs the two original scripts, rechecks the plan DAG and checkpoints and rewrites derived JSON; regenerated environment strings can differ, so original distribution checksums need not match the regenerated files. The observed toolchain is recorded in `audit_results.json`; the scripts require no external network or model. Do not install dependencies into a production host without approval. The reference-host dependency lock is not established. All scripts are design audits, not product source.

## Immediate implementation order

Q0 limited lab approval can proceed separately from G0. After Q0: Q1/Q2a/Q3a in parallel; QW1 at estimated slot 3 (local model installation/chat), QW2 at slot 5 (dataset and comparisons). After G0/W0-A freeze: A authority, B runtime/RAG, C compiler, D surfaces/operations in the documented lane schedule. Use fakes before real integration; owner experiment feedback must not stall independent work. Freeze profile evidence before actual provider integration. Optional large MoE/PLE are not critical-path blockers. All schedule slots assume authorizations, resource availability and independent staffing; estimates only. No automatic private data, paid services, arbitrary remote code or network fallback.

## Resume prompt

Read Cognia final package README.md, immutable CKS_Pre_TDD_Design_Rev5.md §§20–27, G0_REVIEW.md and Cognia_Execution_Plan.md Rev.3; reproduce verify_package.py; record Q0/G0 approvals and resolve M-O01–06, O01–17 and DTO-01–08 with actual evidence; freeze contracts/fixtures and repo/base; deliver QW1 local Hugging Face install/chat WebUI then QW2 dataset/benchmark comparison, run authorized MVP-A/B/C strict red-green-refactor in four lanes by dependency order while owner evaluates models, preserve all IDs/invariants/provenance and hard gates, independently review, commit/push only to authorized branches, mark unexecuted checks NOT_RUN, never merge main without approval.
