#!/usr/bin/env python
"""lane_ready.py WAVE LANE "predecessor ..." < owned-file list: may this lane start? Exit 0 = yes, 1 = no (every reason is printed).

The lead writes one line per lane in plan/WAVE/PLAN.md after the score and after the hand-over of each predecessor (checklist in plan/TRACKER.md):
    Ready LANE: score 93, base 0159783, carried suffix-a suffix-b
A lane starts when the score is GATE or more, every predecessor is carried over, the base is part of dev, and no owned file changed in dev since that base.
"""
import pathlib, re, subprocess, sys

GATE = 91
ROOT = pathlib.Path(__file__).resolve().parents[1]
REPO = ROOT.parent / "cognia"
wave, lane, after = sys.argv[1], sys.argv[2], sys.argv[3].split()
owned = [x.strip() for x in sys.stdin if x.strip()]


def git(*args):
    return subprocess.run(["git", "-C", str(REPO), *args], capture_output=True, text=True, encoding="utf-8")


text = (ROOT / "plan" / wave / "PLAN.md").read_text("utf-8")
found = re.findall(rf"^Ready {re.escape(lane)}: score (\d+), base ([0-9a-f]{{7,40}}), carried ?(.*)$", text, re.M)
if not owned:
    sys.exit(f"NOT_READY {lane}: no owned files given")
if len(found) != 1:
    sys.exit(f"NOT_READY {lane}: {len(found)} Ready lines in plan/{wave}/PLAN.md, one is needed")
score, base, carried = found[0]
why = []
if int(score) < GATE:
    why.append(f"score {score} is below {GATE}")
missing = [x for x in after if x not in carried.split()]
if missing:
    why.append("no hand-over from " + " ".join(missing))
if git("merge-base", "--is-ancestor", base, "dev").returncode:
    why.append(f"base {base} is not part of dev")
else:
    diff = git("diff", "--name-only", base, "dev", "--", *owned)
    if diff.returncode:
        why.append("git diff failed: " + diff.stderr.strip()[:200])
    elif diff.stdout.strip():
        why.append(f"changed in dev since {base}, check the plan again: " + " ".join(diff.stdout.split()))
if why:
    sys.exit(f"NOT_READY {lane}: " + "; ".join(why))
print(f"READY {lane}: score {score}, base {base}, {len(owned)} owned files unchanged")
