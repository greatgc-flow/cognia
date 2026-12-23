#!/usr/bin/env python
"""lane_block.py WAVE LANE WP SUFFIX R PROFILE: build briefs/w8-WP.block.txt from a passed _pkg/plan/WAVE package.

Owned files = back-quoted src/tests/static paths in the chunks titled "Lane <LANE>" or "**<LANE>**" that sit under a heading with "own" in it.
If a table has "Own..." columns (all of them count), or sits under a heading with "own" in it, the row whose first cell names the lane wins (sentences that give a file to the lead are skipped).
Prints the owned list; the lead checks it before lane_go.sh. The package files stay the only source, nothing is retyped.
"""
import pathlib, re, sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
wave, lane, wp, suffix, r, prof = sys.argv[1:7]
pkg = ROOT / "plan" / wave
docs = {n: (pkg / f"{n}.md").read_text("utf-8") for n in ("REQUIREMENTS", "DESIGN", "PLAN")}

title = re.compile(r"^\s*(?:#{1,6}\s+|\*\*|[-*]\s+\*\*)\s*(?:\d[\d.]*\s+)?(?:Lane\s+)([A-Za-z0-9-]+)|^\*\*([A-Z]\d*[a-z]?)\*\*(?:\s*$|\s+[—–-]\s|\s+\()|^#{2,6}\s+([A-Z]+-[A-Z][A-Z0-9]*)\b|^#{3,6}\s+([A-Z][A-Z0-9]{2,})\s+[—–-]\s")
chunks, heading, cur, table, own_col = [], "", None, [], None
for line in docs["PLAN"].splitlines():
    cells = [c.strip() for c in line.strip().strip("|").split("|")] if line.lstrip().startswith("|") else None
    if not cells:
        own_col = None
    elif own_col is None:
        own_col = [i for i, c in enumerate(cells) if re.match(r"own", c, re.I)] or ([0] if re.search(r"\bown", heading, re.I) else [])
    elif own_col and re.match(rf"\**(?:Lane\s+)?{re.escape(lane)}\b", cells[0], re.I):
        table.append((line, re.sub(r"\*\*Lead\*\*.*", "", " | ".join(cells[1:] if own_col == [0] else [cells[i] for i in own_col if i < len(cells)]))))
    m = title.match(line)
    if m:
        cur = [heading, next(filter(None, m.groups())), [line]]
        chunks.append(cur)
    elif re.match(r"^#{1,2}\s", line):
        heading, cur = line, None
    elif cur:
        cur[2].append(line)
mine = [c for c in chunks if c[1].upper() == lane.upper()]
if not mine:
    sys.exit(f"NO_LANE {lane}; lanes found: {sorted({c[1] for c in chunks})}")
src = [c for c in mine if re.search(r"\bown", c[0], re.I)] or mine
path = re.compile(r"`([\w.-]+/[\w./-]+\.\w+|[\w-]+\.\w+)`")
SRC = ROOT.parent / "cognia" / "src" / "cognia"
TOP = {"pyproject.toml", "README.md"}  # AGENTS.md: the only top-level files a lane may own; uv.lock is refreshed and committed by the lead


def full(p):
    """Package-relative source paths (`web/server.py`) get their src/cognia prefix; anything unknown is dropped."""
    if p in TOP or re.match(r"(src|tests|static)/", p):
        return p
    return f"src/cognia/{p}" if (SRC / p.split("/")[0]).is_dir() else None



def paths(line):
    """A bare `name.py` belongs to the folder of the path before it in the same line; without one it is dropped."""
    last = None
    for p in path.findall(line):
        if "/" not in p and p not in TOP:
            p = f"{last.rsplit('/', 1)[0]}/{p}" if last and p.endswith(".py") else None
        p = p and full(p)
        last = p if p and "/" in p else last
        yield p


owned = []
for c in [(None, None, [t[1]]) for t in table] or src:
    # A lane's own "| Owned | ... |" row is exact: files named elsewhere in the lane text are only read.
    for line in [x for x in c[2] if re.match(r"\s*\|\s*\**own", x, re.I)] or c[2]:
        if re.search(r"not owned|read-only|do(es)? not touch|no lane", line, re.I):
            continue
        owned += [p for p in paths(line) if p and p not in owned]
if not owned:
    sys.exit("NO_OWNED_FILES")
nl = "\n"
out = ROOT / "briefs" / f"w8-{wp}.block.txt"
out.write_text(f"""w8-{wp} block: lane/{suffix} in D:/Engram2/workspace/cognia/.worktrees/{suffix} (R={r}, {prof}). Base dev = full dev SHA at dispatch.
Work package: {wp} = Lane {lane} of {wave}. Implement Lane {lane} only; the other lanes in the package below belong to other workers.
{nl.join('Owned: ' + p for p in owned)}
Tier: {prof}

Do not edit any unowned path. Other lanes may edit the same files at the same time: change only the functions your lane names, and do not move, rename or reformat other code. Line numbers in the package can be old: find the function by name. If the design conflicts with the code, report the conflict instead of redesigning. No GPU, network or real model.
Audit repro tests named below (`test_r_*.py`) are copied into the worktree by the host after Phase 1: do not write or report them as blocked. In Phase 2 keep their tests unchanged and cut the docstring to one line that says what they prove.
If your sandbox denies pytest: write the tests and code anyway, mark the runs NOT_RUN and still answer STATUS done; the lead runs red and green on the host. Self-check every named test against your code by reading before you answer.

=== Review scope and acceptance ===
Lane {lane} of {wave}: judge only this lane.
{nl.join([t[0] for t in table] + [nl.join(c[2]).strip() for c in mine])}
Tests, requirement IDs and decisions named above are defined in the implementation brief (requirements and design of {wave}).
=== End review scope ===

--- {wave}/REQUIREMENTS.md ---
{docs['REQUIREMENTS']}
--- {wave}/DESIGN.md ---
{docs['DESIGN']}
""", "utf-8", newline="\n")
print(out, out.stat().st_size, *owned, sep="\n")
