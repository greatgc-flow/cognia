VERDICT: approve
SCORE: 100/100
READY HR1: 100/100

| Second-look finding | Status | Location and result |
|---|---|---|
| 1. File caps and hit order | Closed | `../PLAN.md:58,98`. Both files have equality and one-byte-over cases with a valid companion. The padded allowlist uses a test-local pin that is restored. The spy checks the requested read size and call count, the six-hit case checks the first five labels and lines in index order, and the Korean prefix has the required three-byte boundary. These checks replace the returned-length and count-only oracles. |
| 2. Test runs and cleanup | Closed | `../PLAN.md:111–117`. The focused and full non-live premerge runs use the absolute project interpreter, checkout imports, disabled bytecode writes and a fresh explicit scratch base. The removal check applies after success and failure, with normal fixture cleanup preserved. The lane result records default retention and any actual worktree fallback. Cleanup evidence is limited to explicit scratch runs with verified removal. |
| 3. Read-only evidence | Closed | `../PLAN.md:30,60,101,115`. HR1-10 takes its baseline after fixture setup, guards the reader's file operations through close, checks in-memory SQLite and compares the final tree. Planted changes exercise both the guard and the comparison. The R5f mapping is qualified to the exercised reader paths, and the blanket claim about where tests write is gone. |
| 4. Parser calls and file replacement | Closed | `../PLAN.md:58,95`. HR1-4 records exactly one call to each parser symbol used by admission with A's original bytes. It verifies that both files change on the first parser call after both reads and that the session still finds A's text. The parser-digest-only oracle is gone. |
| 5. Control characters | Closed | `../PLAN.md:67,100`. HR1-9 replaces the selected control characters with full C0, DEL and C1 coverage in one searchable line. It puts CR away from LF and checks exact excerpt and read strings preserving tab and Korean, with LF used for the join. |
| 6. MCP request boundary | Closed | `../PLAN.md:81,102`. The version probe covers initialization and the tool envelope after valid discovery, with the supported version in error data. The surrogate reaches the handler through a Python-valued memory-stream request and gets the exact link error. The fixed message is scoped to handler requests, and malformed envelopes follow SDK handling. |

All six findings closed. Deductions remaining **0 points**.

## Checked

- Compared the six requested texts in `../review2/REVIEW.md:34–44` and the writer's record in `../../hermes-link/STEP9-PREP.md:765–771` against the full 121-line plan. Checked for surviving versions of the superseded claims and for regressions from the edits.
- Confirmed 14 consecutive clause IDs and 14 distinct primary test names, five owned files, and four pytest paths comprising the two planned test files and the two existing controls. Checked the clause-to-file assignments, requirement mapping and later-slice list, internal references, and focused command and premerge instructions. The edited references and counts agree. Scoped read-only Git status showed no tracked changes on the checked source and test paths.
- The score reflects the static plan review. The plan's score remains `OPEN` pending the lead's dispatch step.

## NOT_RUN

Pytest, red/green checks, timing, runtime admission and MCP probes, wheel builds, cleanup verification, type checks, dispatcher and lane tools, peers and providers. The brief authorized a static delta review.
