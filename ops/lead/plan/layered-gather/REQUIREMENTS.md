# Layered gathering: requirements (2026-12-23)
Goal: a task has more source material than fits in one context. The agent prepares it in passes.
No source is dropped silently. Every claim in the result traces to an exact passage.

## Words
- Source: one entry of the knowledge base (KB). Frame: purpose, subjects, points.
- Subject: who or what the work is about, with other names. `all` means the work as a whole.
- Point: a statement to prove or answer, once or per subject.
- Fact: an exact quotation at a locator. Inference: the agent's conclusion from facts.
- Cell: one point for one subject: facts for, facts against, named gaps.
- Pass: one round of reading. Gaps or changed sources start later passes.

## Fixed frame
- The KB is the only canon. Outputs are derived, never written back to the KB.
- Synthetic material only. The agent judges. The program searches, locates, counts and records.
- A derived file takes the highest class of its inputs. One user, one Windows PC.

## Acceptance criteria (program version; synthetic fixtures; no model)
- A1 Freeze: `start` lists every source the allowlist permits, with sha256 and line count.
  The same input gives byte-identical output.
- A2 Coverage: `check` fails while any source x subject pair (including `all`) has no outcome,
  or any line of a source is not covered by its read record. It names each one.
- A3 Quote: a quotation changed by one character, or placed on the wrong line, fails `check`.
- A4 Join: `check` fails for a point x subject cell that is missing, or has no fact,
  no inference, no gap and no not-applicable reason.
- A5 Use: `check` fails for a fact that no cell, point basis or set-aside reason of its
  subject reaches. So a contrary fact cannot vanish.
- A6 Names: after a name is added, `check` lists each unused source that contains it as unread.
- A7 Paging: `find` returns 250 matching lines in pages, each once, in a stable order.
  No page is larger than the byte limit. Nothing is cut silently.
- A8 Change: after one source changes, `refresh` marks its facts stale, and `check` fails for
  every inference, cell and draft citation that uses them. Other records stay valid.
- A9 Withdrawal: a source that became withheld or not allowed is reported; `check` fails
  while any work file still holds a quotation from it.
- A10 Second session: with only the work folder, `next` returns the first unread material.
  No conversation memory and no hand-kept progress file is needed.
- A11 Bounds: `next`, `show` and `find` output at most `--max-bytes` (default 40,000).
  `work.json` is at most 16 KiB, one join file at most 64 KiB. Over limit is an error.
- A12 Privacy: a local-only allowlist is refused without `--recipient local`.
- A13 Generality: a legal and a technical-report fixture pass the same code.
  No field, verb or message is legal-only.

## Acceptance (procedure with no new code)
- B1 By hand on the 12-source fixture: the same record files; a second session can finish them.

## Not promised (a program cannot check these)
- That the agent read what it recorded as read, or that "not used" is right.
- That a quotation supports the point, or that the list of points and names is complete.

Out of scope: model calls inside Cognia, meaning search, KB writes, drafting, real case material.
