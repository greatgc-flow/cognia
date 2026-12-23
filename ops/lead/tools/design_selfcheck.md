
## Self-check before you finish (added by doc_gate.sh; from the deductions of waves 1229 to 1237)

First scores were 79 to 89, and the same seven causes took most of the points. Check each one in the current code and fix what fails. Do not write a section about this check.

1. Every file:line, symbol, enum value, error code, CLI option and test name you cite exists on the current `dev`. Re-read it now; `dev` moves while you write. Say what is merged and what is not.
2. Every caller, test double and test that a change affects is listed. Search for the name; do not reason from memory.
3. Every file a lane must touch is in that lane's `Owned`, including the enum, reason table, fake or test it needs. No file has two owners at the same time.
4. A lane waits for another only if they share a file or a contract. Name that file. Drop waits on merged lanes.
5. Authorization, deletion, publish and other safety paths are R=2. Tests, docs and test doubles are R=1.
6. Each cost, size or growth claim has a number from a short read-only measurement, or a stated bound. Also say how the cost grows with sources, rows and requests.
7. Each guard has a control that fails when the guard is absent, and each red test fails for the named reason on `dev` as it is.
