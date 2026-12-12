# Cognia decision register (canonical)

Normative baseline: `docs/design/package/CKS_Pre_TDD_Design_Rev5.md` (SHA-256 `8cb35026f92fbfb0d6e91e4805426222ac1030cf8d4a7ae5ee36bd2f4d1fe75d`, immutable), `G0_REVIEW.md`, `Cognia_Execution_Plan.md` Rev.3. This file records decisions only; it never restates or weakens requirements. All R/AT/X/I/G/C/O/MFX/UI IDs keep their original meaning.

Evidence of approval: owner answers in the lead Claude Code session, 2026-12-12 (structured question, four items). No signed document exists; "APPROVED (session)" means exactly that.

## Gates

| Gate | Status | Scope / limits | Evidence |
|---|---|---|---|
| Q0 lab | APPROVED (session) 2026-12-12 | Isolated lab, public/synthetic data only. Public HF model/dataset downloads; gated only with the owner's own local HF credential. No remote inference, paid services, `trust_remote_code`, pickle/remote dataset scripts, automatic upload or canonical writes. Data root `D:/Engram2/workspace/cognia-data` (outside Git), disk cap 300 GiB. | owner answer "Approve as proposed" |
| G0 | PARTIALLY CLOSED | M-O01, M-O05 approved; M-O04/M-O03/M-O06 accepted as bounded risk (below). Gold, retention, independent human review remain OPEN blockers for G2/G4. | owner answers |
| G1 | NOT_RUN | per package | - |
| G2/G3/G4 | NOT_RUN | - | - |

## G0 register (Rev.5 §26.3, G0_REVIEW §2)

| ID | Decision | Status |
|---|---|---|
| M-O01 | Reference host = owner PC: Windows 11 Pro for Workstations, RTX 3060 12 GiB (driver 610.88), 32 GiB RAM, 12 logical cores, D: NTFS. CPython 3.12 (Engram portable build `D:/Engram2/_sys/env/python-versions/3.12`) in an isolated Cognia venv created with uv. Exact lock: `uv.lock` in repo once created. GPU optional, never required for core tests. | APPROVED (session); lock file pending |
| M-O02 | Deterministic fakes for all contract tests. Real local providers chosen from QW lab evidence; no cloud fallback. | OPEN (profiles via PROFILE task) |
| M-O03 | Synthetic/public-only lab namespace; deny egress for product; no automatic purge. Production retention/hold/key custody NOT approved; protected data admission forbidden. | BOUNDED RISK ACCEPTED; production policy OPEN |
| M-O04 | G1 engineering reviews by independent AI peers distinct from the implementing author (PeerHub cx/ag, or a separate Claude subagent). 40 starter MFX cases retained. Human 460-case gold labeling and independent human verdict OPEN; G2 quality claims blocked. | BOUNDED RISK ACCEPTED; gold OPEN |
| M-O05 | Repository `github.com/greatgc-flow/cognia`. Standalone Cognia package. `main` = docs-only baseline; code on feature branches; no main merge without owner approval. Lead session is the single contract owner. | APPROVED (session) |
| M-O06 | Rev.5 §22.3/§25.3 provisional SLOs retained (FTS p95 <=300 ms, hybrid p95 <=1.5 s at 100k); not lab assertions. | BOUNDED RISK ACCEPTED; measurement NOT_RUN |
| O01–O17 | Inherited; open unless a row above resolves them. | OPEN |

## Stack (owner-approved 2026-12-12, session)

- Web: FastAPI + uvicorn + vanilla HTML/JS (no Gradio, no Node toolchain). Localhost `127.0.0.1` only.
- Artifacts: `huggingface_hub` (revision-pinned plans, filtered downloads).
- GGUF runtime: prebuilt `llama.cpp` `llama-server` (official GitHub release, version + SHA-256 pinned in repo manifest).
- Safetensors runtime (optional extra): `transformers` + `torch` CUDA, `trust_remote_code=False`.
- Reuse: no code imports from Engram/LocalAI/ContentFlow/PeerHub; copy small patterns with attribution (see `docs/design/reuse_inventory.md`). Engram portable Python reused.

## Contract issues DTO-01..08

Status OPEN until `docs/contracts/` freeze lands on the core branch; each resolution is recorded there with its vector file hash.

## Change log

- 2026-12-12: register created; Q0 approved; G0 M-O01/M-O05 approved; M-O03/M-O04/M-O06 bounded risk accepted; stack approved.
