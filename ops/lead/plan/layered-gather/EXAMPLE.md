# Layered gathering: worked example (all text invented; `h01` etc. stand for sha256 values)
## Sources (`S09:1` means line 1 of S09)
```
S01:1 Disposal of a listed asset needs a signed approval from the site manager.
S01:2 A person who helps an unapproved disposal is responsible.
S02:1 G-7, diesel generator. Owner: Harbor Tools Ltd.
S03:1 2030-03-04 22:10 truck out, load: generator G-7.    S03:2 Gate opened by: Cleo Marsh.
S04:1 Ada Quill to yard staff: move the old generator out Monday night.
S05:1 Quill: Fenn will find the buyer.
S06:1 2030-03-06 Northside Scrap paid 4,000 to account 88-12.
S07:1 Canteen closed on Friday.
S08:1 Staff no. 31: Boris Fenn, storekeeper.
S09:1 2030-03-01 Site manager: approved, Ada Quill may dispose of the old generator.
S10:1 Payroll: staff no. 31 is paid to account 88-12.
S11:1 Night roster 2030-03-04: C. Marsh.
S12:1 Marsh: I was told the load had approval.
```
## Pass 0: frame (`work.json`, `sources.jsonl`)
Subjects A = "Ada Quill", "Quill"; B = "Boris Fenn", "Fenn"; C = "Cleo Marsh", "Marsh" (since 1).
Points: P1 once "the company owned the asset"; P2 once "it left the site";
P3 per subject "took part" (basis S01#2); P4 per subject "no approval covered it" (basis S01#1);
P5 per subject "received money". `sources.jsonl`: 12 rows like `{"key":"S03","source":"S03",...}`.
## Pass 1: each source read once, for all subjects
```
reads/S03.jsonl  {"source":"S03","sha256":"h03","pass":1,"lines":[[1,2]],"used":["all","C"],"not":["A","B"]}
                 {"id":"S03#1","at":"S03:1","quote":"load: generator G-7","about":["all"]}
                 {"id":"S03#2","at":"S03:2","quote":"Gate opened by: Cleo Marsh.","about":["C"]}
```
The other records (`used`; other subjects are in `not`; each fact quotes its whole line):
S01 all (#1, #2). S02 all. S04 A. S05 A,B (about both). S06 all. S07 none. S08 B. S09 A.
S10 none. S11 C. S12 C. Total: 12 records x 4 subjects = 48 outcomes.
```
join/all  P1 for S02#1 | P2 for S03#1 | set_aside "account holder unknown": S06#1
join/A    P3 for S04#1,S05#1
          P4 against S09#1; g1 open "is the old generator G-7?" [G-7, G-2]
          P5 g2 not_found "money to Quill" [Quill, paid]
join/B    P3 for S05#1
          P4 g3 not_found "approval for Fenn" [approv, Fenn]
          P5 g4 open "whose is account 88-12?" [88-12]
          set_aside "identity only": S08#1
join/C    P3 for S03#2,S11#1
          P4 against S12#1; g5 not_found "approval for G-7" [approv]
          P5 g6 not_found "money to Marsh" [Marsh, paid]
```
`check`: 0 findings. Warnings: open g1, g4; no contrary fact for `all` and B.
## Pass 2: gap g4 starts it
`find --term 88-12` returns S06:1 and S10:1. S10 names "staff no. 31", which S08 gives to Fenn.
The agent adds name "staff no. 31" to B (since 2) and sets `pass` 2.
`check` now says NO_OUTCOME S10 x B (new name, record from pass 1). S08 also matches but is used.
```
reads/S10.jsonl  {"source":"S10","sha256":"h10","pass":2,"lines":[[1,1]],"used":["B"],"not":["all","A","C"]}
                 {"id":"S10#1","at":"S10:1","quote":"staff no. 31 is paid to account 88-12","about":["B"]}
join/B    inference B.i1 "The 4,000 went to Boris Fenn's account 88-12." from S06#1,S08#1,S10#1
          P5 for B.i1; g7 not_found "is the 4,000 for G-7?" [Northside]      (g4 deleted)
          set_aside now empty, also in join/all (B.i1 reaches S06#1 and S08#1)
```
g7 is the agent's judgment: no check would notice that S06 never mentions G-7.
## Pass 3: S09 is corrected in the KB in the middle of the task
New S09:1: `2030-03-01 Site manager: approved, Ada Quill may dispose of generator G-2.`
`refresh`: changed S09; record moved to `old/`. `check`: NO_OUTCOME S09 x all, A, B, C;
STALE join/A P4 cites S09#1 (`--draft` flags any `[S09#1]`); GAP_UNCHECKED g2 ("Quill"), g3 and
g5 ("approv"), because S09 matches and is not current. A new session runs `next`, gets S09 only:
```
reads/S09.jsonl  {"source":"S09","sha256":"h09b","pass":3,"lines":[[1,1]],"used":["A"],"not":["all","B","C"]}
                 {"id":"S09#2","at":"S09:1","quote":"may dispose of generator G-2","about":["A"]}
join/A    inference A.i1 "The approval found for Quill covers G-2; the load was G-7." from S09#2,S02#1,S03#1
          P4 for A.i1                                                          (against and g1 removed)
```
Writing S09#1 again would fail with ID_REUSED.
## Result (the draft is written from this table only)
| Point | all | A | B | C |
|---|---|---|---|---|
| P1 owned | S02#1 | | | |
| P2 left | S03#1 | | | |
| P3 took part | | S04#1, S05#1 | S05#1 | S03#2, S11#1 |
| P4 no approval | | A.i1 | gap g3 | against S12#1; gap g5 |
| P5 money | | gap g2 | B.i1; gap g7 | gap g6 |

Final `check`: 0 findings. 48 outcomes; 13 facts, all reached; 11 cells, none empty.
Named gaps: g2, g3, g5, g6, g7. They go into the draft as gaps, not as claims.
