# Cognia handoff (canonical progress record)

## Now

W0: freeze lab contracts (Q0 families) and CKS contract candidates; then Q1/Q2a/Q3a and W1-A/W2-A lanes in parallel.

## State (max 5 lines)

- 2026-12-12: package verified (SHA256SUMS 13/13 OK; `verify_package.py` 12/12 PASS on Windows, CPython 3.15.2, jsonschema 4.26.0).
- Q0 approved; G0 M-O01/M-O05 approved; bounded risks recorded in `docs/DECISIONS.md`.
- Product code: none yet. UI01–24, MFX, G1–G4: NOT_RUN.
- Branches: `main` (docs only). Code branches: `feat/lab` (QW1/QW2), `feat/core` (W0–W8).

## Lanes

| Lane | Current task | Branch | Status |
|---|---|---|---|
| A authority | W1-A after W0 freeze | feat/core | waiting on W0 |
| B runtime | Q1 artifact/runtime foundation | feat/lab | starting |
| C compiler/eval | Q2a dataset/oracle prep | feat/lab | starting |
| D surfaces | Q3a install + playground WebUI (fakes first) | feat/lab | starting |

## Resume

See the resume line at the end of the latest session entry below.

## Session log

- 2026-12-12 lead: baseline docs committed to main.
