# Layered gathering: design (2026-12-23)

## Recommendation
Keep records as plain files. Run the method with current tools first. Then add a small package
`cognia.gather` that reads the canon snapshot, pages the material and checks the records.
No database, no index, no change to `cognia kb`.

## Layers: what each needs, what works today
| Layer | Needs | Today with no new code | Weak today |
|---|---|---|---|
| 0 Frame | subjects, other names, points, source list | plain files; file list and hashes | list freeze is manual |
| 1 Gather | every mention; an outcome per source x subject | Grep per name, Read in ranges | "nothing missed" is self-attested |
| 2 Facts (bottom-up) | quotation + `ID:line` | agent writes JSON lines | quotations unchecked |
| 3 Points (top-down) | points from law or spec, with basis facts | same files | nothing |
| 4 Inferences | conclusion + fact ids, kept apart | same files | dangling ids |
| 5 Join | cells: for, against, gaps | one JSON file per subject | empty cells, unused facts |
| 6 Draft | cites fact ids | agent writes | stale or unknown citations |

`cognia kb search` is for discovery only: it needs ingested copies, returns at most 100 hits with no
cursor (default 20), requires all query words, and hits name a source id, not a file.
`cognia kb context` drops what does not fit and has no continuation. Neither can prove coverage.

## Flow
Two starts run side by side: points from the basis sources (top-down) and facts from content
(bottom-up). They meet in the cells. A gap names what is needed and search terms: that is the next
pass. A fact that fits no point is either set aside with a reason or becomes a new point.
Each source is read once for all subjects together, not once per subject.
Records per source never collide, so parallel subagents may read different sources.

## Data model (work folder: outside the KB and the repo)
```
work.json          {purpose, snapshot, allowlist, commit, recipient, pass,
                    subjects:[{id,names:[{text,since}]}], points:[{id,per:"once"|"subject",text,basis:[fact ids]}]}
sources.jsonl      {key, source, sha256, lines, bytes}         written by start and refresh
reads/<key>.jsonl  line 1: {source, sha256, pass, lines:[[a,b]], used:[subjects], not:[subjects], note?}
                   next lines, one fact each: {id:"<ID>#n", at:"<ID>:a-b", quote, about:[subjects]}
join/<subject>.json {cells:[{point, for:[ids], against:[ids], gaps:[G], na?}],
                    inferences:[{id:"<subject>.i<n>", text, from:[ids]}], set_aside:{reason: [fact ids]}}
old/               records of changed sources (ids are never reused)
G = {id, need, terms:[...], state:"open"|"not_found"}
```
`key` is the source id if that is a safe file name (`[A-Za-z0-9._-]`, at most 64, starts and ends
alphanumeric, no case-only twin); otherwise `h-` + 12 hex of sha256(id). Entry ids may hold `/`
and non-ASCII text, so they are not used as file names directly.
`unread` is never written. It is computed: a source x subject pair is unread when it is in neither
`used` nor `not`, when the record sha differs from the frozen sha, or when a name with
`since` > record pass matches the source and the subject is not in `used`.
`per:"once"` points have their cell in `join/all.json`.
A filled gap is deleted and its facts go into `for` or `against`.
No stance is stored on a fact. Stance belongs to the cell, because one fact can serve two points.

## Checks without a model (`check`)
| Code | Fails when |
|---|---|
| NO_OUTCOME / LINES_NOT_COVERED | a pair is unread; lines of a source are not covered |
| QUOTE_MISMATCH | quote is not an exact substring of the passage at `at` |
| USED_WITHOUT_FACT / FACT_WITHOUT_USED | `used` and the facts' `about` disagree |
| CELL_MISSING / CELL_EMPTY | point x subject has no cell; cell has no item, gap or `na` |
| UNKNOWN_ID / INFERENCE_EMPTY | dangling id, cycle, or inference with no `from` |
| FACT_UNPLACED | for a subject in `about`, its join file does not reach the fact (cell, inference in a cell, or set_aside); `all` facts may be reached anywhere or be a point basis |
| GAP_UNCHECKED | a `not_found` gap has no terms, or a source matching them is not current |
| STALE / ID_REUSED / WITHDRAWN | cites a changed source; reuses an old id; holds a withdrawn quote |

Warnings, not failures: open gaps; subjects with no `against` fact; counts of sources with no name
match; a source that matches a name, is not `used` for it and has no `note`.
`check --draft FILE` also fails on a `[fact or inference id]` that is unknown or stale.

## Commands: `python -m cognia.gather <verb> --work DIR [--recipient cloud|local]`
| Verb | Inputs | Output and limits |
|---|---|---|
| start | `--snapshot --allowlist --frame` | writes work.json and sources.jsonl; subjects <= 50, names <= 20 each, name 2..200 chars, sources <= 5,000, snapshot <= 64 MiB |
| next | `--max-bytes` 4,000..100,000 (40,000) | numbered lines of the next unread sources with sha256, plus counts; long sources are cut at a line |
| show | refs `ID:a-b` (<= 20); `--max-bytes` | exact passages, or the refusal code per ref; over the page is LIMIT_EXCEEDED |
| find | `--subject ID` or `--term T` (<= 20); `--facts`; `--after CURSOR`; `--max-bytes` | matching lines (or recorded facts) in (source, line) order; `next_cursor`, total count |
| check | `--draft FILE` | first 50 findings and totals per code |
| refresh | `--snapshot --allowlist` | changed, added, removed, withdrawn; moves changed records to old/ |

Exit codes: 0 ok, 1 findings, 2 refused (as `canon_snapshot.main`).
Errors: snapshot refusal codes passed through (NOT_SYNTHETIC, SNAPSHOT_STALE, RECIPIENT_NOT_ALLOWED, ...),
WORK_EXISTS, WORK_INVALID (file, line, field), LIMIT_EXCEEDED, UNKNOWN_SUBJECT, STALE_CURSOR,
SNAPSHOT_CHANGED (snapshot commit differs from work.json: run refresh).
Record line <= 8 KiB, quote <= 2,000 chars, record file <= 256 KiB.
`next` cuts at a line; a single line longer than the page is split at a character and marked.
Matching: NFC + casefold, substring within one line. Korean particles therefore match.
Known misses: a name split across lines, pronouns, roles, unlisted spellings. So `find` never
closes a source; only a read record does. Short Latin names give extra hits.

## MCP tools (not in version 1; only for an agent with no shell)
Read only: `kb_gather_next {work, max_bytes}`, `kb_gather_show {work, refs}`,
`kb_gather_find {work, subject|terms, facts, after, max_bytes}`, `kb_gather_check {work}`.
`work` is a folder name under one configured root, never a path. Same limits and error codes.
No MCP tool for `start` or `refresh`, which write.

## Reused (all in `src/cognia/retrieval/canon_snapshot.py`, reopened and confirmed)
- `load_allowlist(path, recipient=)`: refuses a local-only list for a cloud recipient.
- `load_snapshot(path, allowlist)`: verifies hashes and commit, refuses non-synthetic, keeps only
  allowed entries, lists hidden ids as `not_allowed` or `withheld`.
- `Entry.id/path/raw/spans` (spans come from `line_spans`): frozen list, numbered lines, sha256(raw).
- `resolve(snapshot, ref)`: `ID`, `ID:12`, `ID:3-5` to passage text, or `Unresolved` with a code.
  Used by `show` and the quote check.
- `SnapshotRefused` codes and the 0/1/2 exit convention.
Not reusable: `check_evidence` (checks a KB checker report, not quotations).

## Rejected
- Cognia store and `kb search` as the pager: copies of sources, 1 MiB per file, no file name in hits,
  no cursor, no source list; search cost grows with source count (wave-1240).
- `ContextReader.build` / `kb context`: ranked and bounded, omits without continuation.
- `compiler` atoms, local, proposal for facts: policy-rule extraction, stopped (D7); the agent judges.
- Meaning search for coverage: cannot prove that nothing was missed. It may add names later (wave-1239).
- Summaries of summaries: they lose locators and contrary facts.
- A record-writing command or database: the agent's file tools suffice; `check` validates.
- Writing gathered facts into the external canon is outside this design. Cognia may stage proposals for review.
- A separate progress file: it drifts; state is computed from records.
- `canon_context` from wave-1231: not built, not needed.

## Size and cost (estimates, not measured)
Assume 4 KB per source; plan 1 token per 2 bytes (cautious for Korean).
| Item | 100 sources | 1,000 sources |
|---|---|---|
| Source text, read once | 400 KB, <= 200k tokens | 4 MB, <= 2M tokens |
| Read batches of 40 KB | 10 | 100 |
| Facts per subject (2 per source, 300 B) | 60 KB, 2 pages | 600 KB, 15 pages |
| Gap pass | only matching lines, 40 KB pages | same |

Upper bound entering context per step, enforced by the program: frame 16 KiB + page 40 KiB
+ join file 64 KiB = 120 KiB (about 60k tokens); 180 KiB at the largest page.
The 64 KiB join limit holds about 2,000 fact ids if ids are short. A subject that exceeds it must
be split into narrower subjects. A session holds about three read batches; the next runs `next`.
Without code there is no enforced bound, and at 1,000 sources comparing lists by eye fails.
`check` output is capped at 50 findings.

## Privacy
The snapshot carries no class per entry. The only class signal is the allowlist `recipient`.
The work folder inherits it. `--recipient` is declared by the caller; the program cannot verify it.
The work folder holds quotations: treat it as sensitive as its most sensitive source.
