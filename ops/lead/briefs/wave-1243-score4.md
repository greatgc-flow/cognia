# Readiness score of the wave 1243 plan (lane ANSWERS)

Goal: decide if lane L1 ANSWERS can start; work starts at 91 or more. An independent score of `D:/Engram2/workspace/_pkg/plan/wave-1243/` (`REQUIREMENTS.md`, `ANALYSIS.md`, `DESIGN.md`, `PLAN.md`) against its request `D:/Engram2/workspace/_pkg/briefs/wave-1243-design.md` and the code in `D:/Engram2/workspace/cognia` at the head of `dev`, `bc6b723` (use absolute paths). `dev` holds every predecessor, also `semantic-cli`.

State: A7 is new in this version (agents could not find the search by meaning). A1, A3, L2, L3, L6 of the request are merged by earlier lanes and are not part of this package; do not score them. All four files were rewritten after the last score.

Do, in one pass:
1. Take the ten deductions in `D:/Engram2/workspace/_pkg/briefs/wave-1243-score3.cx.effort.out.md`. For each say `closed` with the section that closes it, or `open` with what is missing.
2. Check every named function, clause, fixture, owned-file list, "today" result and red test of L1 against the code at `dev`.
3. Check that the owned files and tests are complete: name every existing test that the design will break and that L1 does not own.
4. Check that the four files agree with each other, and that an implementer who reads only them can do the work without a new decision.
5. Report every further realistic problem now, with evidence: the aim is one round. Say for each if it can be fixed by a text edit alone.

Points: requirements 25; analysis correct against today's code 25; design sound, protection and authorization preserved 30; plan executable 20. For every deduction: points, file and section, evidence, and the exact replacement text that restores the points. Deduct only for realistic problems, not exotic races, style or wording. Read only; change nothing; run no tests.

Reply: the four subtotals, the ten earlier deductions, new deductions in order of points. The last line must be exactly `SCORE: <integer>`.
