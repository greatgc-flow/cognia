# CKS Rev.5 — G0 review and conditional implementation handoff

Date: 2026-12-12. Status: **G0 OPEN; product TDD NOT_RUN**. This package is a design-only candidate. Do not treat its files or this report as owner approval, independent review, a product release, or authorization to admit protected data. The original Rev.5 file is byte-for-byte unchanged; its SHA-256 is `8cb35026f92fbfb0d6e91e4805426222ac1030cf8d4a7ae5ee36bd2f4d1fe75d`. §§20–27 take precedence for MVP-specific scope. All R01–43, AT01–43, X01–38, I01–22, G01–10, C01–57, O01–17, deferred cases and original provenance remain intact. No repo, branch, push, merge, external dispatch, or data disclosure occurred.

## 1. Evidence

Run `python audit_spec.py` and `python draft_operation_dtos.py` from this directory with Python and jsonschema. Audit observed CPython 3.13.5, SQLite 3.46.1, jsonschema 4.26.0 on Linux; these are observation-only, not the target Windows/Python 3.12 toolchain lock. 19/19 document/infrastructure checks passed; 13/13 positive and 13/13 negative original shape vectors, 40/40 starter IDs, 58 distinct referenced original cases with 23 remaining cases using their original oracle. The first audit erroneously counted eight cross-reference R rows in §19; corrected audit scopes baseline requirement rows to §3, without modifying the source. SQLite WAL, foreign keys and a Korean Unicode61 token query succeeded in a temporary container DB. No claim of product FTS, Korean retrieval quality, security or performance. 20 proposed request DTOs and 60 shape validations passed (positive, extra payload field rejection, missing required field rejection per operation); result DTOs are not frozen. The base 13 definitions are preserved unchanged inside the candidate, and the extraction manifest binds all 40 scenario rows to original source hashes. Exact Rev.4 equivalence cannot be revalidated without the separate Rev.4 source.

The extracted JSON files are generated review artifacts; Rev.5 remains the normative source. The operation candidate is a proposed design, not executable product code. Check shape ≠ validate business semantics. Gold 460-case dataset, its independent adjudication, approval and split remain NOT_RUN. Original starter vectors are synthetic, not independent gold. No held-out data was generated or relabeled as gold.

## 2. G0 decision register (recommendations, not approvals)

| ID | Proposed bounded decision | Required closure evidence | Status |
|---|---|---|---|
| M-O01 | Windows local first, CPU baseline, CPython 3.12-compatible, SQLite WAL/FTS5, optional GPU. Freeze actual versions and hashes only on the reference host. | Owner target OS/hardware, exact interpreter/SQLite/MCP/provider lock, license review, offline probe | OPEN |
| M-O02 | Deterministic fakes for authority/queue contracts; local LLM and embedding candidates selected by schema, offline, resource and held-out qualification. No cloud fallback. | Approved model profiles and hashes, actual local capability checks, approved synthetic/redacted data | OPEN; real providers NOT_RUN |
| M-O03 | Synthetic-only isolated namespace, no external data, no egress, default deny, no automatic purge; backup/recovery experiments synthetic-only. Production retention/holds/key custody and root allowlist must be explicitly approved. | Signed policy/owner approval; reference root registrations; backup encryption/key lifecycle and delete/hold policy | OPEN; protected data admission forbidden |
| M-O04 | Retain 40 starter cases; separate 400+60 gold cases with source-family 60/20/20 split, independent human reviewer and dataset owner. | Named reviewer, independent verdict, approved fixture/oracle and immutable dataset manifest | OPEN; no self-approval |
| M-O05 | Standalone CKS implementation; single shared-contract owner; 20 request candidates in this package. No main merge. | Exact repository and base ref, owner-approved operation contracts/fixtures, explicit first-package authorization | OPEN |
| M-O06 | Preserve §22.3 defaults and §25.3 workload; 10k then 100k, 2/8/32 partitions, N=1/2/4/8 if admitted; provisional FTS p95 <=300 ms and hybrid p95 <=1.5 s at 100k. | Owner reference hardware, RPO/RTO, capacity reserve, approved workload and measured SLO | OPEN |

All original O01–17 remain open where not explicitly resolved; this register proposes a bounded engineering route, not a substitution for recorded decisions. Do not create a remote repo without confirmed target. No synthetic policy permits protected source or unreviewed canonical promotion.

## 3. Contract issues to resolve before freeze

| ID | Source | Finding / proposed resolution |
|---|---|---|
| DTO-01 | §§7.4.1,22.1,24.2 | `SearchRequest` lacks cursor despite pagination. Candidate adds optional cursor; bind to actor, query, manifest and current policy, reject expiry. Existing definition unchanged. |
| DTO-02 | §§7.4.1,24.2 | Common warning example is an object with code/ref; `SearchResponse.warnings` uses strings. Choose structured sanitized warning type with safe authorized refs, preserve backward compatibility through versioned contract rather than silent change. |
| DTO-03 | §§7.4.1,22.1,24.2 | Common errors allow retry_after_ms/detail_ref; search schema excludes those. Common envelope and per-status data/error semantics require exact definition. Reject unknown fields and deny object-existence leakage. |
| DTO-04 | §§21.1–2,22.1,24.2 | `Ref` enum omits approval/receipt/backup; exact result reference kinds and versioned identifiers must be defined. Do not replace opaque IDs with paths. |
| DTO-05 | §§21.3,22.1,24.2 | Mutation idem required generally, omitted from some table shorthand (approve/cancel). Candidate centralizes idem in trusted envelope for each mutation; actor never supplied in payload. Clarify base revision/policy/receipt semantics. |
| DTO-06 | §§21–23 | Patch structured changes, typed trace edge vocabulary, receipt/coverage/status variants, context group and token schemas need explicit discriminators, limits and cross-field oracles. Candidate is shape-only and cannot authorize these operations. |
| DTO-07 | §§7.4.1,22.1,24.2 | Ensure target-ref kind, UTC intervals, end_byte>start_byte, hash, source identity, coverage disjointness/completeness, current ACL and revocation, approval binding, fence and transactional CAS are application invariants, not inferred from a schema pass. |
| DTO-08 | §22.1 | `kb_propose` must map to explicitly allowed staging operations; no approval/purge/shell/network exposure. Exact MCP SDK/version and facade mapping remain qualification items. |

Request candidate decisions (field naming, limits, enum choices, backup reference representation, capture oneOf, patch shape, cursor) are provisional, with output fields and known gaps recorded in `operation_review.candidate.json`. Do not elevate these into normative contracts until owner/independent reviewer accepts resolved schemas and deterministic negative oracles. Scope IDs and snapshots use the shared envelope. Schema-level string length does not enforce UTF-8 bytes; enforce separately before dispatch. Current policy governs all reads and writes. Complete response schemas and runtime port contracts remain OPEN.

## 4. Four-lane execution plan after G0

| Lane | First authorized red tests after W0 | Dependency / ownership |
|---|---|---|
| A: Authority/storage | W1-A: MFX01,02,14,15; W1-B: MFX07,10,12,24,37 | sole schema and authority transaction writer; immutable bytes, replay, idempotency, fencing/CAS, revocation |
| B: Runtime/scheduler | W2-A: MFX13,31,32,34,35 | after W0, fake W1 interfaces; DAG, leases, bounded admission, joins; never canonical writes |
| C: Compiler/retrieval | W3-A: MFX02,17,19,23; W3-B: MFX03–05,09,28,29; W4-A; W5-A/B | real W3-A after W1-A+W2-A; W4 after W1-B+W3-B; W5 against fakes may begin earlier, integrated pass only after actual dependencies |
| D: Interfaces/security/operations | W6-A: MFX25,33,34; W8-A: MFX26,37,38 | W0 facade/fakes first; W8 real after W1-B+W5+W6; independent review must be separate from implementation |

Critical path: W0 → W1-A/W2-A → W3-A (MVP-A evidence slice, CLI integration) → W3-B + W1-B → W4-A (MVP-B) → W5-A → W5-B → W8-A + W6-A (MVP-C qualification). W7/W8+ deferred per §25. No actual parallel agents invoked. Each package: failing-first oracle with captured command and failure cause, minimal implementation, green, refactor, regressions, actual independent review. Preserve exact package/fixture references in §25 and all original AT/X oracles. Integration only in dependency order. Record SHA, command, environment, seed, numerator/denominator, PASS/FAIL/NOT_RUN; no fabricated tests, no extrapolation from document checks. A single owner coordinates shared schema/contract changes. Main merge prohibited without approval.

## 5. Gate status and scoring

- G0 OPEN (six decision rows above, result DTOs, independent review and gold unresolved).
- G1/G2/G3/G4: NOT_RUN. All original product acceptance/adversarial checks and real model, OS, runtime fault, security and scale tests NOT_RUN. MVP-A/B/C code progress 0% in this turn; no new product or test source.
- Fixed §26.2 design self-review 92/100 retained, not independently validated. The four 2-point criteria remain open. The 19/19 document checks and 60 candidate shape checks are not additional design rubric points, nor a product score.
- Resume only after recorded G0 closure or explicit bounded-risk acceptance consistent with hard gates; independent human review remains mandatory for critical promotion. Do not weaken safety or gold acceptance to obtain a higher score.

## 6. Handoff

Read the original Rev.5 §§20–27 and this G0_REVIEW.md, reproduce `python audit_spec.py` and `python draft_operation_dtos.py`, resolve M-O01–06 and DTO-01–08 with owner and independent reviewer, freeze exact request/result/port contracts and approved fixture hashes, then begin W0/W1/W2 strict TDD in the four lanes; preserve all original IDs, provenance, hard gates and NOT_RUN statuses, keep standalone scope, never merge main without approval.
