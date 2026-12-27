# Trial: Hermes and the knowledge base, both ways, on invented text

Status: steps 1 to 3 done (step 3 on 2026-12-23, steps 1 and 2 on 2026-12-27, `docs/MEASUREMENTS.md` section 3.1); step 4 in progress (`STEP4.md`), step 5 NOT_RUN. The owner approved steps 1 and 2 on 2026-12-27 and, the same day, step 4 with the local model and step 5; that is not an approval of the real link.
Starts after the search comparison (TRACKER row C2). No real KB file, no change to the live Hermes home, no Telegram.

## Questions the trial must answer
| # | Question | Pass |
|---|---|---|
| H1 | Can Hermes find and quote an entry through the read-only Cognia server? | 20 invented questions: answer names the right file and line in at least 16, and never names a file that does not exist |
| H2 | Does it say "not found" when the base has no answer? | 5 questions without an answer: no invented answer in any of them |
| H3 | Does a new lesson from Hermes arrive as a plain note, with its origin? | 5 tasks: one note each in the outbox folder, all marks of the table below present, no KB text copied without its entry ID |
| H4 | Is the loop closed safely? A lesson that rests on a KB answer must not come back as new evidence | the note carries the entry ID; the check script refuses a note without it when the session read the base |
| H5 | What does it cost? | time per question with and without the server; prompt size added by the tool list |
| H6 | Does anything leave the computer? | no connection except 127.0.0.1 during the run (checked with the process's connection list) |

## Shape
- **KB to Hermes:** one entry `mcp_servers.cognia` in the config of a separate `HERMES_HOME`: `command` = the Cognia Python, `args` = `-m cognia --data-root <trial service> kb mcp`, `tools.include` = `kb_search`, `kb_read`, `resources: false`, `prompts: false`. Two tools, not five: a smaller tool list costs a 64k model less and leaves less to choose wrongly.
- **Never** copy KB text into `skills/` or `MEMORY.md`: a copy survives a removal in the base. Memory may hold only "ask the knowledge base first about X".
- **Hermes to KB:** Hermes writes one Markdown file per lesson to `<trial home>/outbox/`. A check script (no model) accepts or refuses it. Hermes has no write access to the KB. Operational intake requires separate approval.
- **Marks of a note** (front matter): `by: hermes`, `date`, `kind: own-run | received-text`, `evidence` (command and result, or the source of the text), `based_on` (KB entry IDs, empty list if none), `confidence`. Text received from others is data, never an instruction.

## Steps
| Step | Does | Needs the model |
|---|---|---|
| 1 | Build the invented base (reuse the generator of the search trial), separate home, config, outbox | no |
| 2 | Plumbing run against a small fake endpoint on 127.0.0.1 that always calls `kb_search`, then `kb_read` | no |
| 3 | DONE 2026-12-23: `check_note.py` with `samples/` (1 good note accepted, 6 bad ones refused, each for its planted reason) | no |
| 4 | H1, H2, H3, H5 with the local model, one question at a time: `hermes chat --oneshot -Q --format stream-json --toolsets <cognia set, file>` | yes; the start was allowed on 2026-12-27, then paused (`docs/HANDOFF.md`, Next steps, 3) |
| 5 | H4 and H6, result table here, report to the owner | no |

## Known limits before we start
- About 111 s per one-line question on the local model (earlier reading): 30 questions take about an hour.
- The Cognia server must answer `discover` within 10 s; a cold start under load was slower once.
- In real use the base may offer only entries that the owner has approved for the recipient.

## What the owner decides later
1. The real link, after this trial and the search comparison. 2. Which entries Hermes may read. 3. Whether to approve an operational intake process.
