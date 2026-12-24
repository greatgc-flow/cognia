#!/usr/bin/env bash
# merge_selftest.sh [-k]: proof for the merge tools next to it (merge_gate, merge_lane, merge_after, merge_deps, hand_lane,
# suite_gap, wait_merged, lane_reseat, routing settings). It builds a throwaway repo, origin, briefs folder and queue in a new temp folder and points the tools
# there (MERGE_REPO, MERGE_BRIEFS, MERGE_QUEUE); a tiny script stands in for the full suite, uv sync, the reviewer ask and the
# load reading. It starts no lane, peer, review or real suite and writes nothing in the workspace. -k keeps the temp folder.
# Prints one line per check and "RESULT pass=N fail=M"; exit 0 only when no check failed. About 4 minutes.
T=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P) || exit 2
X=$(mktemp -d) || exit 2
if command -v cygpath > /dev/null; then T=$(cygpath -m "$T"); X=$(cygpath -m "$X"); fi
[[ ${1:-} == -k ]] && echo "KEEP $X" || trap 'rm -rf "$X"' EXIT
R=$X/repo; B=$X/briefs; Q=$X/q; O=$X/out
mkdir -p "$B" "$Q" "$O"
unset MERGE_NEED ROUTE_CONF ROUTE_NOW HAND_BRANCH WM_BRIEFS WM_CANDIDATE EARLY REV_PROFILES REV_FALLBACK ASK_DIRS PT_SHARDS_FULL
export MERGE_REPO=$R MERGE_BRIEFS=$B MERGE_QUEUE=$Q MERGE_SUITE=$X/suite.sh MERGE_SYNC=$X/sync.sh MERGE_POLL=1 MERGE_GATHER=1
export MERGE_ALONE=1 MERGE_PUSH_RETRY=0 LANE_CONF=$X/lane.conf HAND_ASK=$X/ask.sh WM_POLL=1
export ROUTE_NOW="2026-12-25 12:00"
export GAP_CONF=$X/gap.conf GAP_LOAD=$X/load.sh GAP_STOP=$X/stop.sh GAP_POLL=1 GAP_SETTLE=0
# --- stand-ins
sed '/private\/lane[.]private[.]conf/d' "$T/lane.conf" > "$LANE_CONF"
printf 'COMMIT_TRAILER="Co-Authored-By: selftest <selftest@example.invalid>"\n' >> "$LANE_CONF"
. "$LANE_CONF" || exit 2
cat > "$X/suite.sh" <<EOF
#!/usr/bin/env bash
# ROOT LOG PATH...: fails when a file under ROOT/src holds FAIL_ME or $X/suite.fail exists; blocks while $X/suite.block exists.
root=\$1; log=\$2; echo run >> "$X/suite.runs"
if [[ \$log == *.probe.log && -e $X/suite.probe.block ]]; then
  touch "$X/probe.started"
  while [[ ! -e $X/suite.kill ]]; do sleep 0.2; done
  rm -f "$X/suite.probe.block" "$X/suite.kill"
  exit 1
fi
while [[ -e $X/suite.block && ! -e $X/suite.kill ]]; do sleep 0.2; done
[[ -e $X/suite.kill ]] && { rm -f "$X/suite.kill" "$X/suite.block"; echo "stopped from outside" > "\$log"; exit 1; }
n=\$(ls "\$root/tests" | wc -l)
if [[ -e $X/suite.fail ]] || grep -rqs FAIL_ME "\$root/src"; then printf 'FAILED tests/test_x.py::test_a - boom\n1 failed, %s passed\n' "\$n" > "\$log"; exit 1; fi
echo "\$n passed" > "\$log"
EOF
printf '#!/usr/bin/env bash\ncat "$1/uv.lock" >> "%s/sync.log"\n' "$X" > "$X/sync.sh"
cat > "$X/ask.sh" <<EOF
#!/usr/bin/env bash
# NAME DIR PROFILE FALLBACK: answers as $X/ask.mode says, in the form of ask_doc.sh.
echo "\$1" >> "$X/ask.calls"
case \$(cat "$X/ask.mode") in
  approve) printf 'VERDICT: approve\nSCORE: $REVIEW_PASS/100\nreason\n' > "$B/\$1.\$3.out.md"; echo "\$1 BY \$3" ;;
  changes) printf 'VERDICT: changes\nSCORE: $((REVIEW_PASS - 1))/100\nreason\n' > "$B/\$1.\$3.out.md"; echo "\$1 BY \$3" ;;
  noscore) printf 'VERDICT: approve\nreason\n' > "$B/\$1.\$3.out.md"; echo "\$1 BY \$3" ;;
  *) echo "\$1 FAIL"; exit 1 ;;
esac
EOF
printf 'HEAVY_LOCK=%s/heavy\n' "$X" > "$X/gap.conf"
printf '#!/usr/bin/env bash\necho "100 5"\n' > "$X/load.sh"
cat > "$X/stop.sh" <<EOF
#!/usr/bin/env bash
touch "$X/gap.stopped"
if [[ -e "$X/probe.started" ]]; then
    rm -f "$X/suite.fail"
    touch "$X/suite.kill"
fi
EOF
chmod +x "$X"/*.sh; : > "$X/suite.runs"; : > "$X/ask.calls"; : > "$X/sync.log"

# --- repo: dev with product code, tests, docs and a lock file; a bare origin
git init -q -b dev "$R" && git -C "$R" config user.email selftest@example.invalid && git -C "$R" config user.name selftest
git -C "$R" config commit.gpgsign false; git -C "$R" config core.autocrlf false
mkdir -p "$R/src" "$R/tests" "$R/docs"
echo base > "$R/src/a.txt"; echo "def test_a(): pass" > "$R/tests/test_x.py"; echo doc > "$R/docs/d.md"; echo lock0 > "$R/uv.lock"; echo ".worktrees/" > "$R/.gitignore"
git -C "$R" add -A && git -C "$R" commit -q -m base && git init -q --bare "$X/origin.git" && git -C "$R" remote add origin "$X/origin.git" && git -C "$R" push -q origin dev || { echo "SETUP_FAIL $X"; exit 2; }

# --- helpers
pass=0; fail=0; N=0
ok(){ pass=$((pass + 1)); echo "ok   $1"; }
no(){ fail=$((fail + 1)); echo "FAIL $1"; [[ -z ${2:-} ]] || head -n 12 "$2" | cut -c1-220 | sed 's/^/     | /'; }
run(){ local n=$1; shift; timeout 120 "$@" > "$O/$n.txt" 2>&1; echo $? > "$O/$n.rc"; }       # run NAME CMD...: output and exit code under NAME
bg(){ local n=$1; shift; ( timeout 120 "$@" > "$O/$n.txt" 2>&1; echo $? > "$O/$n.rc" ) & BG=$!; }
has(){ grep -qE -- "$2" "$O/$1.txt" && ok "$3" || no "$3 [no line matches: $2]" "$O/$1.txt"; }
hasnt(){ grep -qE -- "$2" "$O/$1.txt" && no "$3 [a line matches: $2]" "$O/$1.txt" || ok "$3"; }
rc(){ [[ $(cat "$O/$1.rc" 2> /dev/null) == "$2" ]] && ok "$3" || no "$3 [exit $(cat "$O/$1.rc" 2> /dev/null), expected $2]" "$O/$1.txt"; }
is(){ [[ $1 == "$2" ]] && ok "$3" || no "$3 [got '$1', expected '$2']"; }
yes(){ local d=$1; shift; "$@" > /dev/null 2>&1 && ok "$d" || no "$d [false: $*]"; }
not(){ local d=$1; shift; "$@" > /dev/null 2>&1 && no "$d [true: $*]" || ok "$d"; }
waitfor(){ local i; for ((i = 0; i < 300; i++)); do "$@" > /dev/null 2>&1 && return 0; sleep 0.2; done; echo "TIMEOUT waiting for: $*"; return 1; }
tip(){ git -C "$R" rev-parse "${2:-lane/$1}"; }
short(){ local t; t=$(tip "$@"); echo "${t:0:7}"; }
dev(){ git -C "$R" rev-parse dev; }
indev(){ git -C "$R" merge-base --is-ancestor "$1" dev; }
pushed(){ [[ $(git -C "$X/origin.git" rev-parse dev) == "$(dev)" ]]; }
more(){ local w=$R/.worktrees/$1; mkdir -p "$(dirname "$w/$2")"; echo "$3" > "$w/$2"; git -C "$w" add -A && git -C "$w" commit -q -m "$1: $2"; }  # more SUFFIX PATH TEXT: one more commit
lane(){ git -C "$R" worktree add -q -b "${4:-lane/$1}" "$R/.worktrees/$1" dev > /dev/null 2>&1 && more "$1" "$2" "$3"; }  # lane SUFFIX PATH TEXT [BRANCH]
# review SUFFIX "SEATS" [VERDICT...]: the evidence lane_review.sh leaves for the lane tip: a new record rev-S.md (a new round),
# and for each seat the bound query and its reply (approve by default; "-" leaves the reply of the round before).
review(){
  local s=$1 k t b h id; local -a seats=($2); shift 2
  t=$(tip "$s" "${REVIEW_REF:-lane/$s}"); b=$(git -C "$R" merge-base dev "$t"); N=$((N + 1))
  { echo "lane=$s base=$b tip=$t tree=$(git -C "$R" rev-parse "$t^{tree}") coverage=selftest owner=$(printf '%064d' 0)"
    git -C "$R" diff --name-only "$b" "$t"
    printf 'rc=0 evidence=%064d\n' "$N"
    echo "review_round=selftest-$N reviewers=${#seats[@]}"; } > "$B/rev-$s.md"
  h=$(sha256sum < "$B/rev-$s.md" | cut -c1-64)
  rm -f "$B/rev-$s.astra.complete"
  for k in "${seats[@]}"; do
    id="REVIEW rev-$s-astra$k-round$N $h"
    { echo "$id"; echo "Reply with the binding, verdict and score."; cat "$B/rev-$s.md"; } > "$B/rev-$s.astra$k.md"
    case ${1:-approve} in
      -) ;;
      noscore) printf '%s\nVERDICT: approve\nreason\n' "$id" > "$B/rev-$s.astra$k.out.md" ;;
      low) printf '%s\nVERDICT: approve\nSCORE: %s/100\n' "$id" "$((REVIEW_PASS - 1))" > "$B/rev-$s.astra$k.out.md" ;;
      *) printf '%s\nVERDICT: %s\nSCORE: %s/100\nreason\n' "$id" "${1:-approve}" "$REVIEW_PASS" > "$B/rev-$s.astra$k.out.md" ;;
    esac
    (( $# )) && shift
  done
  (( ${#seats[@]} == 0 )) || printf '%s\n' "$h" > "$B/rev-$s.astra.complete"
}
ML=$T/merge_lane.sh
KST="20[0-9]{2}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2} $(TZ=$ROUTE_TZ date +%Z)"

echo "== syntax"
for f in merge_gate merge_lane merge_after merge_deps hand_lane suite_gap wait_merged lane_reseat merge_selftest; do yes "bash -n $f.sh" bash -n "$T/$f.sh"; done

echo "== 1 the approved tip merges"
lane a1 src/a1.txt one; review a1 "1 2"; t=$(tip a1)
run a1 bash "$ML" a1 "a1: first lane"
has a1 "^REQUEST a1 reviewed ${t:0:7} \(2 of 2 approvals in the lane_review round [0-9a-f]{8}, need=2, classes=product=2\)$" "a1: the request names the reviewed commit"
has a1 "^FULL [0-9]+ passed lanes=a1$" "a1: one suite ran"
has a1 "^MERGED_PUSHED a1 [0-9a-f]{7}$" "a1: MERGED_PUSHED keeps its form"
rc a1 0 "a1: exit 0"
is "$(git -C "$R" rev-parse dev^2)" "$t" "a1: dev merged exactly the approved commit"
yes "a1: origin has the merge" pushed
is "$(ls "$Q" | tr '\n' ' ')" "" "a1: the queue is empty afterwards (no request, result, lock or candidate)"

echo "== 2 the tip moved after the approval"
lane b1 src/b1.txt one; review b1 "1 2"; old=$(short b1); more b1 src/b1.txt two; d=$(dev)
run b1 bash "$ML" b1 "b1: fix after approval"
has b1 "^STALE_APPROVAL b1 tip $(short b1) reviewed $old:" "b1: refused at the request, both commits named"
rc b1 1 "b1: exit 1"
lane b2 src/b2.txt one; review b2 "1 2"; old=$(short b2); echo $(( $(date +%s) + 3600 )) > "$Q/hold"   # the test ends the wait itself, so a slow machine changes nothing
bg b2 bash "$T/merge_after.sh" merge_lane b2 "b2: fix while the lane waits"; waitfor test -s "$Q/b2.req"; ps -ef | grep -E "[b]ash [^ ]*merge_lane\.sh b2" > "$O/b2.ps"; more b2 src/b2.txt two; waitfor grep -q "^HOLD_WAIT b2 " "$O/b2.txt"; rm -f "$Q/hold"; wait "$BG"
yes "b2: the waiting train is in the process list as bash .../merge_lane.sh (lane_rereview.sh waits on that form)" test -s "$O/b2.ps"
has b2 "^REQUEST b2 reviewed $old " "b2: the request recorded the approved commit"
has b2 "^HOLD_WAIT b2 no suite before $KST \(epoch [0-9]+ in .*/hold, (59|60) min from now\); the wait ends then, or earlier when" "b2: the wait for the hold names the time in KST and what ends it"
has b2 "^HOLD_OVER b2 at $KST$" "b2: the end of the wait is said"
has b2 "^STALE_APPROVAL b2 tip $(short b2) reviewed $old:" "b2: refused by the train when the tip moved after the request"
rc b2 1 "b2: exit 1"
is "$(dev)" "$d" "b1 b2: dev unchanged"
rm -f "$Q/hold"

echo "== 3 approvals from an older round"
lane c1 src/c1.txt one; review c1 "1 2"; t=$(short c1); d=$(dev)
review c1 ""    # a new round wrote its record, no seat was asked (the review died)
run c1a bash "$ML" c1 "c1: old approvals"
has c1a "^STALE_APPROVAL c1 tip $t reviewed $t in an older round" "c1: approvals of the round before are refused (same commit, new record)"
rc c1a 1 "c1: exit 1"
review c1 "1 2" - -   # the new round asked both seats, no reply came: the replies of the round before are still there
run c1b bash "$ML" c1 "c1: old replies"
has c1b "^NOT_APPROVED c1 0 of 2 approvals on $t" "c1: old replies next to new queries count as no approval"
is "$(dev)" "$d" "c1: dev unchanged"
review c1 "1 2"; run c1c bash "$ML" c1 "c1: full new round"
has c1c "^MERGED_PUSHED c1 " "c1: merges after a complete new round"
lane c2 src/c2.txt one; review c2 "1 2"; review c2 "1"   # seat 1 asked again in a new round, seat 2 keeps its approval of the same commit
run c2 bash "$ML" c2 "c2: reseat"
has c2 "^MERGED_PUSHED c2 " "c2: one seat of the new round plus the kept approval of the same commit merges (lane_reseat.sh)"

echo "== 4 a changes verdict"
lane d1 src/d1.txt one; review d1 "1 2" approve changes; d=$(dev)
run d1 bash "$ML" d1 "d1: one seat says changes"
has d1 "^NOT_APPROVED d1 on $(short d1): astra2 changes;" "d1: refused, the seat and its verdict named"
rc d1 1 "d1: exit 1"
is "$(dev)" "$d" "d1: dev unchanged"

echo "== 5 how many approvals; a hold in the past"
lane e1 src/e1.txt one; review e1 "1 2" approve -; d=$(dev)   # the round asked two seats, one answered
run e1a bash "$ML" e1 "e1: two asked, one approval"
has e1a "^NOT_APPROVED e1 1 of 2 approvals on $(short e1)" "e1: one approval where the round asked two is refused"
is "$(dev)" "$d" "e1: dev unchanged"
run e1b env MERGE_NEED=1 bash "$ML" e1 "e1: caller requests one"
has e1b "^NOT_APPROVED e1 1 of 2 approvals" "e1: MERGE_NEED cannot reduce the count"
lane e3 src/e3.txt one; review e3 "1"
run e3 bash "$ML" e3 "e3: product with one seat"
has e3 "^NOT_APPROVED e3 1 of 2 approvals .*classes=product=2" "e3: one-seat product round fails by default"
review e3 "1 2" approve noscore
run e4 bash "$ML" e3 "e3: missing score"
has e4 "^NOT_APPROVED e3 .*astra2 NO_SCORE" "e3: an approval with no score is refused"
review e3 "1 2" approve low
run e5 bash "$ML" e3 "e3: below pass score"
has e5 "^NOT_APPROVED e3 .*astra2 LOW_SCORE" "e3: an approval below the configured pass is refused"
review e3 "1 2"; rm -f "$B/rev-e3.astra.complete"
run e6 bash "$ML" e3 "e3: review process did not complete"
has e6 "^NOT_APPROVED e3 .*finish a successful current review" "e3: two replies cannot stand in for a successful review process"
lane mixed docs/security-model.md one; more mixed tests/test_mixed.py "def test_mixed(): pass"; more mixed tools/release.sh a
more mixed docs/migrations/schema.md schema; review mixed "1"
run mixed1 bash "$ML" mixed "mixed: only one approval"
has mixed1 "^NOT_APPROVED mixed 1 of 2 .*classes=tests=1,documents=1,release_tooling=2,stored_data=2,security=2" "mixed: all overlapping classes contribute"
review mixed "1 2"
run mixed2 bash "$ML" mixed "mixed: all classes reviewed"
has mixed2 "^REQUEST mixed .*need=2, classes=tests=1,documents=1,release_tooling=2,stored_data=2,security=2" "mixed: request shows every matched class"
has mixed2 "^MERGED_PUSHED mixed " "mixed: merges with two"
lane e2 tests/test_e2.py "def test_e2(): pass"; review e2 "1"; h=$(( $(date +%s) - 600 )); echo "$h" > "$Q/hold"
run e2raise env MERGE_NEED=2 bash "$ML" e2 "e2: caller raises the floor"
has e2raise "^NOT_APPROVED e2 1 of 2 approvals" "e2: caller can raise the test-only floor"
run e2 bash "$ML" e2 "e2: tests only"
has e2 "^HOLD_PAST e2 hold $h = $KST ended 10 min ago: the suite starts without waiting" "e2: a hold that is already over is reported in one line"
has e2 "^REQUEST e2 reviewed $(short e2) \(1 of 1 approvals" "e2: tests only needs one approval"
has e2 "^MERGED_PUSHED e2 " "e2: merges"
is "$(cat "$Q/hold")" "$h" "e2: the hold file is not changed by the train"
rm -f "$Q/hold"

echo "== 6 a request whose requester is gone"
lane z9 src/z9.txt one; review z9 "1 2"; sleep 0 & gone=$!; wait "$gone"
printf '%s\n' "z9: left behind" "sha=$(tip z9)" "need=2" "pid=$gone" "born=1" > "$Q/z9.req"; echo "z8: request in the old form" > "$Q/z8.req"
lane f1 src/f1.txt one; review f1 "1 2"
run f1 bash "$ML" f1 "f1: next train"
has f1 "^ORPHAN_REQUEST z9 requester pid $gone is gone; set aside as .*/z9.orphan, not merged" "z9: the approved request of a dead requester is set aside, with a line"
has f1 "^ORPHAN_REQUEST z8 requester pid unknown is gone" "z8: a request without a requester is set aside"
has f1 "^TRAIN lanes: f1$" "f1: the train names its lanes"
has f1 "^MERGED_PUSHED f1 " "f1: merges"
yes "z9: the request is kept as z9.orphan" test -s "$Q/z9.orphan"
not "z9: not in dev" indev lane/z9
rm -f "$Q"/*.orphan

echo "== 7 two lanes, one suite; visible queue"
lane g1 src/g1.txt one; review g1 "1 2"; lane g2 docs/g2.md one; review g2 "1"; n=$(wc -l < "$X/suite.runs"); echo $(( $(date +%s) + 3600 )) > "$Q/hold"
bg g1 bash "$ML" g1 "g1: train"; p1=$BG; waitfor test -s "$Q/lock/pid"; bg g2 bash "$ML" g2 "g2: joins"; waitfor grep -q "^QUEUED g2 " "$O/g2.txt"; rm -f "$Q/hold"; wait "$p1" "$BG"
has g1 "^TRAIN lanes: g1 g2$" "g1 g2: one train took both"
has g1 "^SUITE_START lanes=g1 g2 candidate [0-9a-f]{7} at $KST, log " "g1 g2: the suite start is said"
has g1 "^TRAIN g2: MERGED_PUSHED g2 " "g1: the train reports the other lane"
has g2 "^QUEUED g2 behind pid [0-9]+ \(lanes in its suite: none yet, no suite before $KST\)" "g2: waiting behind the train is said, with its owner and the hold"
has g2 "^MERGED_PUSHED g2 " "g2: gets its result"
rc g2 0 "g2: exit 0"
is "$(( $(wc -l < "$X/suite.runs") - n ))" 1 "g1 g2: exactly one suite ran"
yes "g1 g2: both in dev and pushed" eval 'indev lane/g1 && indev lane/g2 && pushed'
rm -f "$Q/hold"

echo "== 8 result lines of failures keep their form"
lane h1 src/h1.txt FAIL_ME; review h1 "1 2"; lane h2 src/h2.txt fine; review h2 "1 2"; echo $(( $(date +%s) + 3600 )) > "$Q/hold"
bg h1 bash "$ML" h1 "h1: fails"; p1=$BG; waitfor test -s "$Q/lock/pid"; bg h2 bash "$ML" h2 "h2: passes"; waitfor test -s "$Q/h2.req"; rm -f "$Q/hold"; wait "$p1" "$BG"; rm -f "$Q/hold"
has h1 "FULL_FAIL 1 failed, [0-9]+ passed files=tests/test_x.py \(dev unchanged\)[.]" "h1: the lane that fails alone is refused"
rc h1 1 "h1: exit 1"
has h2 "MERGED_PUSHED h2 " "h2: the other lane of the failed suite merges in the next one"
not "h1: not in dev" indev lane/h1
d=$(dev); run h1b bash "$ML" h1 "h1: alone"
has h1b "^FULL_FAIL 1 failed, [0-9]+ passed \(dev unchanged\)[.]" "h1: FULL_FAIL keeps its form"
is "$(dev)" "$d" "h1: dev unchanged"
lane i1 src/a.txt left; review i1 "1 2"; lane i2 src/a.txt right; review i2 "1 2"
run i1 bash "$ML" i1 "i1: first"; d=$(dev); run i2 bash "$ML" i2 "i2: clashes"
has i2 "^MERGE_CONFLICT i2:" "i2: MERGE_CONFLICT keeps its form"
is "$(dev)" "$d" "i2: dev unchanged"
lane j1 src/j1.txt one; review j1 "1 2"; git -C "$R" remote set-url origin "$X/nowhere.git"
run j1 bash "$ML" j1 "j1: origin is away"; git -C "$R" remote set-url origin "$X/origin.git"
has j1 "^PUSH_FAIL j1 local dev holds the merge [0-9a-f]{7}, origin does not" "j1: PUSH_FAIL says where the merge is"
rc j1 1 "j1: exit 1"
lane j2 docs/j2.md one; review j2 "1"; run j2 bash "$ML" j2 "j2: next"
has j2 "^DEV_AHEAD local dev holds 2 commit\(s\) that origin/dev does not" "j2: the next train says that it publishes the unpushed merge"
yes "j2: origin has both" eval 'pushed && indev lane/j1'
lane k1 src/k1.txt one; review k1 "1 2"; git -C "$R" checkout -q -b side
run k1 bash "$ML" k1 "k1: dev is not checked out"; git -C "$R" checkout -q dev; git -C "$R" branch -q -D side
has k1 "^NOT_FAST_FORWARD k1:" "k1: NOT_FAST_FORWARD keeps its form"

echo "== 9 merge_after.sh"
lane m1 src/m1.txt one; review m1 "1 2"; run m1 bash "$T/merge_after.sh" merge_lane m1 "m1: with worktree"
has m1 "^MERGED_PUSHED m1 " "m1: the lines of the train are passed on"
has m1 "^WT_REMOVED$" "m1: worktree removed"
rc m1 0 "m1: exit 0"
lane m2 src/m2.txt one; run m2 bash "$T/merge_after.sh" merge_lane m2 "m2: never reviewed"
has m2 "^NOT_APPROVED m2 0 of 2 approvals on [0-9a-f]{7}" "m2: a lane without a review is refused"
has m2 "^WT_KEPT m2$" "m2: WT_KEPT keeps its form"
rc m2 1 "m2: exit 1"
yes "m2: the worktree is still there" test -d "$R/.worktrees/m2"

echo "== 10 hand_lane.sh"
hand(){ git -C "$R" worktree add -q -b "lane/$1" "$R/.worktrees/$1" dev > /dev/null 2>&1; mkdir -p "$(dirname "$R/.worktrees/$1/$2")"; echo hand > "$R/.worktrees/$1/$2"; echo "review this" > "$B/rev-$1-t1-r1.md"; cp "$B/rev-$1-t1-r1.md" "$B/rev-$1-t1-r2.md"; }
hand n1 docs/n1.md; echo approve > "$X/ask.mode"
run n1 bash "$T/hand_lane.sh" n1 t1 1 docs "docs: n1" "n1: hand docs"
has n1 "^r1 cc.deepthink: VERDICT: approve$" "n1: routed verdict shown"
has n1 "^REQUEST n1 reviewed [0-9a-f]{7} \(1 of 1 approvals, hand_lane receipt, need=1, classes=documents=1\)$" "n1: the train accepts the current scored receipt"
has n1 "^MERGED_PUSHED n1 " "n1: merges"
rc n1 0 "n1: exit 0"
hand n2 docs/n2.md; echo fail > "$X/ask.mode"; printf 'VERDICT: approve\nSCORE: 100/100\n' > "$B/rev-n2-t1-r1.cc.deepthink.out.md"; d=$(dev)
run n2 bash "$T/hand_lane.sh" n2 t1 1 docs "docs: n2" "n2: ask fails, an old approval lies there"
has n2 "^ASK_FAIL r1 exit=1: rev-n2-t1-r1 FAIL" "n2: a failed ask is named"
has n2 "^NOT_APPROVED n2:" "n2: the reply of an earlier run does not count"
rc n2 1 "n2: exit 1"
hand n3 docs/n3.md; echo noscore > "$X/ask.mode"
run n3 bash "$T/hand_lane.sh" n3 t1 1 docs "docs: n3" "n3: missing score"
has n3 "^r1 cc.deepthink: NO_SCORE" "n3: unscored hand approval refused"
is "$(dev)" "$d" "n2 n3: dev unchanged"
hand n4 src/n4.txt; echo approve > "$X/ask.mode"; calls=$(wc -l < "$X/ask.calls")
run n4 bash "$T/hand_lane.sh" n4 t1 1 src "src: n4" "n4: product code with R=1"
has n4 "^NOT_APPROVED n4: R=1 is below" "n4: hand review enforces the path floor"
is "$(wc -l < "$X/ask.calls")" "$calls" "n4: no ask spent on insufficient seats"
hand n5 src/n5.txt
run n5 bash "$T/hand_lane.sh" n5 t1 2 src "src: n5" "n5: product code with R=2"
has n5 "^REQUEST n5 reviewed [0-9a-f]{7} \(2 of 2 approvals, hand_lane receipt, need=2, classes=product=2\)$" "n5: two approvals in the receipt"
has n5 "^MERGED_PUSHED n5 " "n5: merges"
hand n6 docs/n6.md; echo $(( $(date +%s) + 3600 )) > "$Q/hold"
bg n6 bash "$T/hand_lane.sh" n6 t1 1 docs "docs: n6" "n6: reviewed by hand"
waitfor grep -q '^HOLD_WAIT n6' "$O/n6.txt"
review n6 ""; rm -f "$Q/hold"; wait "$BG"
has n6 "STALE_HAND_ROUND" "n6: a newer same-tip review round invalidates the queued hand receipt"
not "n6: never merged" indev lane/n6

echo "== 11 dependency gate and hold"
lane up1 uv.lock lock1 deps/up1; lane up2 uv.lock lock2 deps/up2; d=$(dev)
u1=$(git -C "$R" rev-parse --short deps/up1)
run u0 bash "$T/merge_deps.sh" deps/up1 "$u1"
has u0 "^NOT_APPROVED up1 0 of 2 .*release_tooling=2" "up1: dependency branch requires reviews"
REVIEW_REF=deps/up1 review up1 "1"
run u1low env MERGE_NEED=1 bash "$T/merge_deps.sh" deps/up1 "$u1"
has u1low "^NOT_APPROVED up1 1 of 2" "up1: a caller cannot reduce the lock-file review floor"
REVIEW_REF=deps/up1 review up1 "1 2"
echo "broken 123 hold" > "$Q/hold"
bg u1 bash "$T/merge_deps.sh" deps/up1 "$u1"
waitfor grep -q '^HOLD_BAD up1' "$O/u1.txt"
is "$(dev)" "$d" "up1: malformed hold blocks the dependency merge"
not "up1: malformed hold blocks dependency sync" test -s "$X/sync.log"
echo $(( $(date +%s) + 3600 )) > "$Q/hold"
waitfor grep -q '^HOLD_WAIT up1' "$O/u1.txt"
rm -f "$Q/hold"; wait "$BG"
has u1 "^HOLD_BAD up1 .*Replace it with one epoch second" "up1: bad hold gives the repair"
has u1 "^FULL [0-9]+ passed$" "up1: suite ran after hold repair and removal"
has u1 "^MERGED_PUSHED up1 [0-9a-f]{7}$" "up1: merges and pushes"
has u1 "^WORKTREE_REMOVED up1$" "up1: worktree removed"
is "$(tail -n 1 "$X/sync.log")" lock1 "up1: the venv followed the new lock"
d=$(dev); REVIEW_REF=deps/up2 review up2 "1 2"; run u2 bash "$T/merge_deps.sh" deps/up2 "$(git -C "$R" rev-parse --short deps/up2)"
has u2 "^MERGE_CONFLICT up2:" "up2: conflict refused with the repair"
rc u2 1 "up2: exit 1"
is "$(git -C "$R" status --porcelain)$(ls "$R/.git/MERGE_HEAD" 2> /dev/null)" "" "up2: the dev checkout is clean, no merge in progress"
lane up3 uv.lock lock3 deps/up3; REVIEW_REF=deps/up3 review up3 "1 2"; touch "$X/suite.fail"
run u3 bash "$T/merge_deps.sh" deps/up3 "$(git -C "$R" rev-parse --short deps/up3)"; rm -f "$X/suite.fail"
has u3 "^FULL_FAIL 1 failed" "up3: reports the test failure"
has u3 "^VENV_RESTORED " "up3: the venv is synced back"
is "$(dev) $(tail -n 1 "$X/sync.log")" "$d lock1" "up3: dev and the venv are as before the failure"
not "merge_deps: the queue lock is free again" test -e "$Q/lock"

echo "== 12 suite_gap.sh"
lane p0 docs/p0.md one; review p0 "1"; : > "$Q/hold"
n=$(wc -l < "$X/suite.runs")
bg p0 bash "$ML" p0 "p0: empty hold blocks the train"
waitfor grep -q '^HOLD_BAD p0' "$O/p0.txt"
is "$(wc -l < "$X/suite.runs")" "$n" "p0: no suite starts while the hold is unreadable"
has p0 "^HOLD_BAD p0 .*Replace it with one epoch second" "p0: gives the operator a remedy"
rm -f "$Q/hold"; wait "$BG"
has p0 "^MERGED_PUSHED p0 " "p0: the lane merges after hold repair"
future=$(( $(date +%s) + 3600 )); echo "$future" > "$Q/hold"
lane p1 src/p1.txt one; review p1 "1 2"
bg p1 bash "$ML" p1 "p1: waits for the gap"; waitfor grep -q "^HOLD_WAIT p1" "$O/p1.txt"
run gap1 bash "$T/suite_gap.sh" "$(TZ=$ROUTE_TZ date +%H%M)" 5 1; wait "$BG"
has gap1 "^GAP_START $KST .*nearest scheduled time" "gap: selected start time is printed"
has gap1 "lock 1, free commit 100/10 GB, CPU 5%$" "gap: the load line keeps its form"
has gap1 "^GAP_OPEN hold $future = $KST lowered to [0-9]+ for lanes: p1; the gap closes when" "gap: says what it lowered and for whom"
has gap1 "^HOLD_RESTORED $future = $KST$" "gap: says what it restored"
has gap1 "^IN p1$" "gap: IN keeps its form"
is "$(cat "$Q/hold")" "$future" "gap: the hold is back"
has p1 "^MERGED_PUSHED p1 " "p1: merged in the gap"
not "gap: the heavy lock is free again" test -e "$X/heavy"
echo "zz: nobody waits" > "$Q/zz.req"
run gap2 bash "$T/suite_gap.sh" "$(TZ=$ROUTE_TZ date -d '30 minutes ago' +%H%M)" 5 1
has gap2 "^GAP_LATE [0-9]{2}:[0-9]{2} was (29|30) min ago: the gap opens now$" "gap: a start time that has passed is said, the gap does not wait a day"
has gap2 "^ORPHAN_REQUEST zz " "gap: a request without a requester is not waited for"
has gap2 "^NO_LANES " "gap: NO_LANES"
rc gap2 4 "gap: exit 4"
is "$(cat "$Q/hold")" "$future" "gap: the hold is untouched"
rm -f "$Q/zz.req"; sleep 60 & sp=$!
printf '%s\n' "p3: its suite never ends" "sha=$(tip k1)" "need=2" "pid=$sp" "born=1" > "$Q/p3.req"
run gap3 bash "$T/suite_gap.sh" "$(TZ=$ROUTE_TZ date +%H%M)" 0 1; kill "$sp" 2> /dev/null; rm -f "$Q/p3.req"
has gap3 "STOPPED after 0 minutes" "gap: stops the suite after MAX minutes"
has gap3 "^HOLD_RESTORED $future = $KST$" "gap: restores the hold after the stop"
has gap3 "^OUT p3$" "gap: OUT keeps its form"
yes "gap: the stop is recorded for the train and the suite was stopped" eval '[[ -s $Q/suite-stopped && -e $X/gap.stopped ]]'
rm -f "$Q/hold" "$Q/suite-stopped"
lane p4 src/p4.txt one; review p4 "1 2"; touch "$X/suite.block"
bg p4 bash "$ML" p4 "p4: suite stopped by the gap"; waitfor test -s "$Q/candidate"; sleep 1; date +%s > "$Q/suite-stopped"; touch "$X/suite.kill"; wait "$BG"
has p4 "^SUITE_STOPPED lanes=p4: " "p4: a suite stopped by the gap is not a failure of the lane"
hasnt p4 "FULL_FAIL" "p4: no FULL_FAIL"
has p4 "^MERGED_PUSHED p4 " "p4: stays queued and merges with the next suite"

lane p5 src/p5.txt one; review p5 "1 2"; lane p6 docs/p6.md two; review p6 "1"
d=$(dev); echo $(( $(date +%s) + 3600 )) > "$Q/hold"
touch "$X/suite.fail" "$X/suite.probe.block"
bg p5 bash "$ML" p5 "p5: shared failure"; p=$BG
waitfor grep -q '^HOLD_WAIT p5' "$O/p5.txt"
bg p6 bash "$ML" p6 "p6: shares the suite"; waitfor test -s "$Q/p6.req"
rm -f "$Q/hold"; waitfor test -e "$X/probe.started"
# The gap closes during the probe and leaves a future hold. Clearing only the synthetic
# failure makes the next full suite pass without changing either reviewed branch.
echo $(( $(date +%s) + 3600 )) > "$Q/hold"
run gap_probe bash "$T/suite_gap.sh" "$(TZ=$ROUTE_TZ date +%H%M)" 0 1
has gap_probe "STOPPED after 0 minutes" "probe: the gap stops the active train probe"
waitfor grep -q '^SUITE_STOPPED lanes=p5 p6:' "$O/p5.txt"
yes "probe stop leaves both approvals queued" eval '[[ -f $Q/p5.req && -f $Q/p6.req ]]'
is "$(dev)" "$d" "probe stop leaves dev unchanged"
hasnt p5 "FULL_FAIL" "p5: stop during a probe is never a lane result"
rm -f "$Q/hold"; wait "$p" "$BG"
has p5 "^MERGED_PUSHED p5 " "p5: stays queued and merges after the retry"
has p6 "^MERGED_PUSHED p6 " "p6: stays queued and merges after the retry"

echo "== 14 counts, seats and routing settings come from lane.conf"
lane r1 docs/r1.md one; review r1 "1"; echo 'MERGE_COUNT_documents=2' >> "$LANE_CONF"
run r1a bash "$ML" r1 "r1: documents now need two"
has r1a "^NOT_APPROVED r1 1 of 2 approvals .*classes=documents=2" "conf: the approval count of a path class is read from lane.conf"
sed -i '/^MERGE_COUNT_documents=2$/d' "$LANE_CONF"
run r1b bash "$ML" r1 "r1: default count"
has r1b "^MERGED_PUSHED r1 " "conf: with the default count one approval merges"
not "lane_go.sh and fix_round.sh pass no MERGE_NEED of their own" grep -qE 'MERGE_NEED=' "$T/lane_go.sh" "$T/fix_round.sh"
yes "rev_brief.sh asks reviewers for the verdict and the score first" grep -q 'Start your review with VERDICT: approve or VERDICT: changes, then SCORE: n/100' "$T/rev_brief.sh"
hand r2 docs/r2.md; echo approve > "$X/ask.mode"; echo 'CC_ONLY_SEAT_REVIEW="cc.effort cc.standard"' >> "$LANE_CONF"
run r2 bash "$T/hand_lane.sh" r2 t1 1 docs "docs: r2" "r2: seat from lane.conf"
sed -i '/^CC_ONLY_SEAT_REVIEW="cc.effort cc.standard"$/d' "$LANE_CONF"
has r2 "^r1 cc.effort: VERDICT: approve$" "seats: a changed lane.conf seat is the one that is asked"
for f in lane_after lane_again lane_rejoin wave lane_fix lane_review hand_lane ask_doc doc_gate lane_reseat; do not "seats: no profile name is written into $f.sh" grep -qE '(^|[^A-Za-z0-9_])(cc|cx|ag)\.(effort|standard|deepthink)' "$T/$f.sh"; done
for f in wave lane_fix lane_review hand_lane ask_doc doc_gate lane_reseat; do yes "seats: $f.sh reads them through peer_route.sh" grep -qE 'peer_(route|common)\.sh' "$T/$f.sh"; done
not "lane_ci.sh: no date stands in its code (a date in a comment is only a note)" eval 'awk "{ sub(/(^|[ \t])#.*/, \"\"); print }" "$T/lane_ci.sh" | grep -qE "20[0-9]{2}-?(0[1-9]|1[0-2])-?[0-3][0-9]"'
route(){ run "$1" env -u ROUTE_CONF LANE_CONF="$X/$1.conf" bash -c '. "$1" && route_value SEAT_FIX' _ "$T/peer_route.sh"; }
cp "$LANE_CONF" "$X/rgood.conf"; route rgood
has rgood "^cc[.]effort$" "route: the good settings give the window seat"
cp "$LANE_CONF" "$X/rzone.conf"; echo 'ROUTE_TZ="Asia/Seoul"' >> "$X/rzone.conf"; route rzone
has rzone "^ROUTE_CONF_BAD ROUTE_TZ " "route: a malformed time zone gives ROUTE_CONF_BAD"
rc rzone 2 "route: exit 2"
cp "$LANE_CONF" "$X/rpool.conf"; echo 'CX_FALLBACK_POOL=""' >> "$X/rpool.conf"; route rpool
has rpool "^ROUTE_CONF_BAD CX_FALLBACK_POOL" "route: an empty fallback pool gives ROUTE_CONF_BAD"
not "route: the time zone and the fallback pool are not written into peer_route.sh" grep -qE 'KST-9|X-7D' "$T/peer_route.sh"

echo "== 15 lane_reseat.sh"
cat > "$X/reseat.sh" <<EOF
#!/usr/bin/env bash
# SUFFIX 1 EVIDENCE: stands in for lane_review.sh; writes seat 1 of a one-seat round as $X/reseat.mode says.
s=\$1; echo "\$REV_PROFILES" >> "$X/reseat.calls"; v=\$(cat "$X/reseat.mode")
[[ \$v != fail ]] || exit 1
t=\$(git -C "$R" rev-parse "lane/\$s"); b=\$(git -C "$R" merge-base dev "\$t")
{ echo "lane=\$s base=\$b tip=\$t tree=\$(git -C "$R" rev-parse "\$t^{tree}") coverage=selftest owner=$(printf '%064d' 0)"
  git -C "$R" diff --name-only "\$b" "\$t"
  printf 'rc=0 evidence=%064d\n' \$RANDOM
  echo "review_round=reseat-\$v reviewers=1"; } > "$B/rev-\$s.md"
h=\$(sha256sum < "$B/rev-\$s.md" | cut -c1-64); id="REVIEW rev-\$s-astra1-reseat-\$v \$h"
{ echo "\$id"; echo "Reply with the binding, verdict and score."; cat "$B/rev-\$s.md"; } > "$B/rev-\$s.astra1.md"
printf '%s\nVERDICT: %s\nSCORE: $REVIEW_PASS/100\nreason\n' "\$id" "\$v" > "$B/rev-\$s.astra1.out.md"
printf '%s\n' "\$h" > "$B/rev-\$s.astra.complete"
EOF
export RESEAT_REVIEW=$X/reseat.sh
lane s1 src/s1.txt one; review s1 "1 2" approve changes; d=$(dev)
echo fail > "$X/reseat.mode"; run s1a bash "$T/lane_reseat.sh" s1 g1 2 2 "s1: reseat" "selftest"
has s1a "^REVIEW_STOP s1: .*exit 1" "reseat: a review step that fails stops the lane"
hasnt s1a "MERGE_START" "reseat: nothing starts to merge after the failed review"
echo changes > "$X/reseat.mode"; run s1b bash "$T/lane_reseat.sh" s1 g2 2 2 "s1: reseat" "selftest"
has s1b "^NOT_APPROVED s1 seat1" "reseat: a new changes verdict refuses the lane; the kept approval survived the failed run"
is "$(dev)" "$d" "s1: dev unchanged"
echo approve > "$X/reseat.mode"; run s1c bash "$T/lane_reseat.sh" s1 g3 2 2 "s1: reseat" "selftest"
has s1c "^MERGE_START s1 $(short s1)$" "reseat: the same command works again after a refusal"
rc s1c 0 "reseat: exit 0"
yes "s1: in dev and pushed" eval 'indev lane/s1 && pushed'
is "$(tail -n 1 "$X/reseat.calls")" "cc.standard" "reseat: seat 2 takes its profile from lane.conf"
unset RESEAT_REVIEW

echo "== 13 wait_merged.sh"
run w1 bash "$T/wait_merged.sh" a1 e2
has w1 "^ALL_MERGED a1 e2$" "wait: merged lanes are found"
printf '%s q1 \n' "$(tip k1)" > "$Q/candidate"   # left by a killed train: no lock
run w2 env EARLY=1 timeout 4 bash "$T/wait_merged.sh" q1; rm -f "$Q/candidate"
has w2 "^WAIT_MERGED waiting for: q1 " "wait: says what it waits for"
hasnt w2 "ALL_MERGED" "wait: a candidate without a living train does not count"

echo orphan > "$Q/zz.orphan"; run w3 bash "$T/wait_merged.sh" zz
has w3 "^NOT_MERGED zz: requester exited" "wait: a dead request fails visibly"
rm -f "$Q/zz.orphan"
printf 'MERGE_WAIT_MAX=1\n' >> "$LANE_CONF"
run w4 bash "$T/wait_merged.sh" missing
has w4 "^WAIT_TIMEOUT: missing" "wait: an absent request ends with a deadline and remedy"
echo "RESULT pass=$pass fail=$fail"
(( fail == 0 ))
