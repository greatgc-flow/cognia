#!/usr/bin/env bash
# merge_selftest.sh [-k] [PART ...]
# Run the merge checks in isolated throwaway repositories. -k retains the logs and fixtures.
# MERGE_SELFTEST_JOBS lowers concurrency. MERGE_SELFTEST_PART_TIMEOUT may extend the part deadline.

setup(){
R=$X/repo; B=$X/briefs; Q=$X/q; O=$X/out
mkdir -p "$B" "$Q" "$O" "$X/bin" "$X/no-hooks" && cd -- "$X" || exit 2
printf '#!/usr/bin/env bash\n[[ "$*" == "diag --plan --json --brief" ]] || exit 9\ncat "%s"\n' "$X/plan.json" > "$X/bin/peerhub"; chmod +x "$X/bin/peerhub"; export PATH="$(cygpath -u "$X" 2> /dev/null || echo "$X")/bin:$PATH"
echo '{"v":"2.0","pool_cols":["ref","state","left_pct","pace_pp","action"],"pools":[["quota:cc:C-7D","ok",90,0,"use"],["quota:cx:X-7D","ok",90,0,"use"],["quota:ag:G-7D","ok",90,0,"use"]]}' > "$X/plan.json"
unset MERGE_NEED ROUTE_CONF ROUTE_NOW HAND_BRANCH WM_BRIEFS WM_CANDIDATE EARLY REV_PROFILES REV_FALLBACK ASK_DIRS PT_SHARDS_FULL
export MERGE_REPO=$R MERGE_BRIEFS=$B MERGE_QUEUE=$Q MERGE_SUITE=$X/suite.sh MERGE_SYNC=$X/sync.sh MERGE_POLL=0.2 MERGE_GATHER=0
export MERGE_COPY_CHECK=$X/copy.sh
export MERGE_ALONE=1 MERGE_PUSH_RETRY=0 LANE_CONF=$X/lane.conf HAND_ASK=$X/ask.sh WM_POLL=0.2
export ROUTE_NOW="2026-12-25 12:00"
export GAP_CONF=$X/gap.conf GAP_LOAD=$X/load.sh GAP_STOP=$X/stop.sh GAP_POLL=0.2 GAP_SETTLE=0
# --- stand-ins
sed '/private\/lane[.]private[.]conf/d' "$T/lane.conf" > "$LANE_CONF"
printf 'COMMIT_TRAILER="Co-Authored-By: selftest <selftest@example.invalid>"\nCC_ONLY_UNTIL="2027-01-02 09:00"\n' >> "$LANE_CONF"
echo 'MERGE_COUNT_product=2' >> "$LANE_CONF"   # the cases test how a count is enforced, not which count is in force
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
if [[ -e $X/suite.block ]]; then touch "$X/suite.started"; fi
while [[ -e $X/suite.block && ! -e $X/suite.kill ]]; do sleep 0.2; done
[[ -e $X/suite.kill ]] && { rm -f "$X/suite.kill" "$X/suite.block"; echo "stopped from outside" > "\$log"; exit 1; }
n=\$(ls "\$root/tests" | wc -l)
if [[ -e $X/suite.fail ]] || grep -rqs FAIL_ME "\$root/src"; then printf 'FAILED tests/test_x.py::test_a - boom\n1 failed, %s passed\n' "\$n" > "\$log"; exit 1; fi
echo "\$n passed" > "\$log"
EOF
# ROOT: fails when sync.fail exists; notes the lock it follows, then blocks half way while sync.block exists.
printf '#!/usr/bin/env bash\n[[ ! -e "%s/sync.fail" ]] || exit 1\ncat "$1/uv.lock" >> "%s/sync.log"\necho "$1" > "%s/sync.root"\nwhile [[ -e "%s/sync.block" ]]; do sleep 0.2; done\n' "$X" "$X" "$X" "$X" > "$X/sync.sh"
# ROOT: stands in for git_copy.py --check; notes the tree it was given and fails while copy.fail exists.
printf '#!/usr/bin/env bash\necho "$1" >> "%s/copy.calls"\n[[ ! -e "%s/copy.fail" ]] || { echo "STALE tools/x"; exit 1; }\n' "$X" "$X" > "$X/copy.sh"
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
# A blocked suite ends and its pid is told, as mg_stop_suite does.
if [[ -e "$X/suite.block" ]]; then
  touch "$X/suite.kill"
  for ((i = 0; i < 100; i++)); do [[ -e "$X/suite.block" ]] || break; sleep 0.2; done
  echo 4242
fi
EOF
chmod +x "$X"/*.sh; : > "$X/suite.runs"; : > "$X/ask.calls"; : > "$X/sync.log"

# --- repo: dev with product code, tests, docs and a lock file; a bare origin
git init -q -b dev "$R" && git -C "$R" config user.email selftest@example.invalid && git -C "$R" config user.name selftest
git -C "$R" config core.hooksPath "$X/no-hooks"; git -C "$R" config commit.gpgsign false; git -C "$R" config core.autocrlf false
mkdir -p "$R/src" "$R/tests" "$R/docs"
echo base > "$R/src/a.txt"; echo "def test_a(): pass" > "$R/tests/test_x.py"; echo doc > "$R/docs/d.md"; echo lock0 > "$R/uv.lock"; echo ".worktrees/" > "$R/.gitignore"
git -C "$R" add -A && git -C "$R" commit -q -m base && git init -q --bare "$X/origin.git" && git -C "$X/origin.git" config core.hooksPath "$X/no-hooks" && git -C "$R" remote add origin "$X/origin.git" && git -C "$R" push -q origin dev || { echo "SETUP_FAIL $X"; exit 2; }
}

ok(){ pass=$((pass + 1)); echo "ok   $1"; }
no(){ fail=$((fail + 1)); echo "FAIL $1"; [[ -z ${2:-} ]] || head -n 12 "$2" | cut -c1-220 | sed 's/^/     | /'; }
# Command timeouts stay in the part's process group so the supervisor can reap descendants.
run(){
  local n=$1 status=0; shift
  timeout --foreground --kill-after=10 120 "$@" > "$O/$n.txt" 2>&1 || status=$?
  printf '%s\n' "$status" > "$O/$n.rc"
  # The recovery cases deliberately hard-kill commands and expect exit 137.
  if (( status == 124 )); then
    printf '%s\n' "$n (exit $status)" >> "$O/timeouts"
  fi
}
bg(){ run "$@" & BG=$!; }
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
    [[ $k == 1 ]] && echo cc.deepthink > "$B/rev-$s.astra$k.by" || echo cc.standard > "$B/rev-$s.astra$k.by"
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
hand(){ git -C "$R" worktree add -q -b "lane/$1" "$R/.worktrees/$1" dev > /dev/null 2>&1; mkdir -p "$(dirname "$R/.worktrees/$1/$2")"; echo hand > "$R/.worktrees/$1/$2"; echo "review this" > "$B/rev-$1-t1-r1.md"; cp "$B/rev-$1-t1-r1.md" "$B/rev-$1-t1-r2.md"; }
gate(){ bash "$X/gate.sh" "$@"; }  # gate FUNCTION ARG...: one function of merge_gate.sh
runs(){ wc -l < "$X/suite.runs"; }
await(){ waitfor "$@" || exit 2; }
make_gate(){
printf '#!/usr/bin/env bash\n. "%s/merge_gate.sh" || exit 2\n"$@"\n' "$T" > "$X/gate.sh"
}

# Date-only fixtures use one instant for a relative input and its printed age.
make_clock(){
  mkdir "$X/clock" || exit 2
  cat > "$X/clock/date" <<'EOF'
#!/usr/bin/env bash
if [[ $1 == -d && $2 =~ ^[0-9]{2}:[0-9]{2}$ ]]; then
  day=$("$REAL_DATE" -d "@$SELFTEST_NOW" +%F)
  exec "$REAL_DATE" -d "$day $2" "${@:3}"
fi
if [[ $1 == +* ]]; then
  exec "$REAL_DATE" -d "@$SELFTEST_NOW" "$@"
fi
exec "$REAL_DATE" "$@"
EOF
  chmod +x "$X/clock/date" || exit 2
  CLOCK_PATH="$(cygpath -u "$X" 2> /dev/null || echo "$X")/clock:$PATH"
  REAL_DATE=$(command -v date) || exit 2
}

part_approvals() {
echo "== syntax"
for f in merge_gate merge_lane merge_after merge_deps hand_lane suite_gap wait_merged lane_reseat lane_complete lane_after lane_review doc_gate peer_common merge_selftest; do yes "bash -n $f.sh" bash -n "$T/$f.sh"; done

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
make_clock
lane b2 src/b2.txt one; review b2 "1 2"; old=$(short b2)
now=$(date +%s); echo $(( now + 3600 )) > "$Q/hold"
bg b2 env PATH="$CLOCK_PATH" REAL_DATE="$REAL_DATE" SELFTEST_NOW="$now" bash "$T/merge_after.sh" merge_lane b2 "b2: fix while the lane waits"
await test -s "$Q/b2.req"; ps -ef | grep -E "[b]ash [^ ]*merge_lane\.sh b2" > "$O/b2.ps"; more b2 src/b2.txt two; await grep -q "^HOLD_WAIT b2 " "$O/b2.txt"; rm -f "$Q/hold"; wait "$BG"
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
lane e2 tests/test_e2.py "def test_e2(): pass"; review e2 "1"; now=$(date +%s); h=$(( now - 600 )); echo "$h" > "$Q/hold"
run e2raise env MERGE_NEED=2 bash "$ML" e2 "e2: caller raises the floor"
has e2raise "^NOT_APPROVED e2 1 of 2 approvals" "e2: caller can raise the test-only floor"
run e2 env PATH="$CLOCK_PATH" REAL_DATE="$REAL_DATE" SELFTEST_NOW="$now" bash "$ML" e2 "e2: tests only"
has e2 "^HOLD_PAST e2 hold $h = $KST ended 10 min ago: the suite starts without waiting" "e2: a hold that is already over is reported in one line"
has e2 "^REQUEST e2 reviewed $(short e2) \(1 of 1 approvals" "e2: tests only needs one approval"
has e2 "^MERGED_PUSHED e2 " "e2: merges"
is "$(cat "$Q/hold")" "$h" "e2: the hold file is not changed by the train"
rm -f "$Q/hold"

echo "== 13 wait_merged.sh"
run w1 bash "$T/wait_merged.sh" a1 e2
has w1 "^ALL_MERGED a1 e2$" "wait: merged lanes are found"
lane k1 src/k1.txt one  # an unmerged candidate from a killed train
printf '%s q1 \n' "$(tip k1)" > "$Q/candidate"   # left by a killed train: no lock
bg w2 env EARLY=1 bash "$T/wait_merged.sh" q1
await grep -qE '^WAIT_MERGED waiting for: q1 |^ALL_MERGED' "$O/w2.txt"
echo "WT_KEPT q1" > "$B/q1.merge.run.log"; wait "$BG"; rm -f "$Q/candidate"
has w2 "^WAIT_MERGED waiting for: q1 " "wait: says what it waits for"
hasnt w2 "ALL_MERGED" "wait: a candidate without a living train does not count"

echo orphan > "$Q/zz.orphan"; run w3 bash "$T/wait_merged.sh" zz
has w3 "^NOT_MERGED zz: requester exited" "wait: a dead request fails visibly"
rm -f "$Q/zz.orphan"
printf 'MERGE_WAIT_MAX=1\n' >> "$LANE_CONF"
run w4 bash "$T/wait_merged.sh" missing
has w4 "^WAIT_TIMEOUT: missing" "wait: an absent request ends with a deadline and remedy"
sleep 3600 & sp=$!; printf '%s\n' "busy: in a long queue" "sha=$(dev)" "need=1" "pid=$sp" "born=1" > "$Q/busy.req"
bg w5 bash "$T/wait_merged.sh" busy
await grep -qE '^WAIT_MERGED waiting for: busy |^WAIT_TIMEOUT' "$O/w5.txt"
status=0; timeout --foreground 5 tail --pid="$BG" -f /dev/null > /dev/null || status=$?
if (( status == 124 )) && ! kill -0 "$BG" 2> /dev/null; then status=0; fi
echo "WT_KEPT busy" > "$B/busy.merge.run.log"; wait "$BG"
kill "$sp" 2> /dev/null; wait "$sp" 2> /dev/null; rm -f "$Q/busy.req"
printf '%s\n' "$status" > "$O/w5.rc"
hasnt w5 "WAIT_TIMEOUT" "wait: a lane with a living request has no deadline"
rc w5 124 "wait: it was still waiting when the test ended it"
}

part_train() {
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
bg g1 bash "$ML" g1 "g1: train"; p1=$BG; await test -s "$Q/lock/pid"; bg g2 bash "$ML" g2 "g2: joins"; await grep -q "^QUEUED g2 " "$O/g2.txt"; rm -f "$Q/hold"; wait "$p1" "$BG"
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
bg h1 bash "$ML" h1 "h1: fails"; p1=$BG; await test -s "$Q/lock/pid"; bg h2 bash "$ML" h2 "h2: passes"; await test -s "$Q/h2.req"; rm -f "$Q/hold"; wait "$p1" "$BG"; rm -f "$Q/hold"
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
}

part_hand() {
echo "== 10 hand_lane.sh"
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
hand n6 tests/n6.txt; echo $(( $(date +%s) + 3600 )) > "$Q/hold"
bg n6 bash "$T/hand_lane.sh" n6 t1 1 tests "docs: n6" "n6: reviewed by hand"
await grep -q '^HOLD_WAIT n6' "$O/n6.txt"
review n6 ""; rm -f "$Q/hold"; wait "$BG"
has n6 "STALE_HAND_ROUND" "n6: a newer same-tip review round invalidates the queued hand receipt"
not "n6: never merged" indev lane/n6

echo "== 14 counts, seats and routing settings come from lane.conf"
lane r1 docs/r1.md one; review r1 "1"; echo 'MERGE_COUNT_documents=2' >> "$LANE_CONF"
run r1a bash "$ML" r1 "r1: documents now need two"
has r1a "^NOT_APPROVED r1 1 of 2 approvals .*classes=documents=2" "conf: the approval count of a path class is read from lane.conf"
sed -i '/^MERGE_COUNT_documents=2$/d' "$LANE_CONF"
run r1b bash "$ML" r1 "r1: default count"
has r1b "^MERGED_PUSHED r1 " "conf: with the default count one approval merges"
lane t1 README.md one; review t1 "1"; echo "SCORE: 100/100" >> "$B/rev-t1.astra1.out.md"
run t1a bash "$ML" t1 "t1: two score lines"
has t1a "^NOT_APPROVED t1 on [0-9a-f]{7}: astra1 NO_SCORE [(]2_score_lines[)];" "reply: the refusal names what is wrong with its form"
review t1 "1"; run t1b bash "$ML" t1 "t1: README.md"
has t1b "^REQUEST t1 .*need=1, classes=documents=1[)]" "paths: capital letters do not change the class (README.md)"
has t1b "^MERGED_PUSHED t1 " "paths: one approval merges README.md"
lane t2 Dockerfile one; review t2 "1"; run t2 bash "$ML" t2 "t2: Dockerfile"
has t2 "^NOT_APPROVED t2 1 of 2 .*classes=release_tooling=2" "paths: Dockerfile is release tooling"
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
lane s1 src/s1.txt one; review s1 "1 2" approve noscore; d=$(dev)
echo fail > "$X/reseat.mode"; run s1a bash "$T/lane_reseat.sh" s1 g1 2 2 "s1: reseat" "selftest"
has s1a "^REVIEW_STOP s1: .*exit 1" "reseat: a review step that fails stops the lane"
hasnt s1a "MERGE_START" "reseat: nothing starts to merge after the failed review"
is "$(dev)" "$d" "s1: dev unchanged"
echo approve > "$X/reseat.mode"; run s1c bash "$T/lane_reseat.sh" s1 g3 2 2 "s1: reseat" "selftest"
has s1c "^MERGE_START s1 $(short s1)$" "reseat: the same command works again after a refusal"
rc s1c 0 "reseat: exit 0"
yes "s1: in dev and pushed" eval 'indev lane/s1 && pushed'
is "$(tail -n 1 "$X/reseat.calls")" "cc.standard" "reseat: seat 2 takes its profile from lane.conf"
lane s2 src/s2.txt one; review s2 "1 2" approve noscore; d=$(dev)
echo changes > "$X/reseat.mode"; run s2a bash "$T/lane_reseat.sh" s2 g1 2 2 "s2: reseat" "selftest"
has s2a "^NOT_APPROVED s2 seat1" "reseat: a new changes verdict refuses the lane"
n=$(wc -l < "$X/reseat.calls"); echo approve > "$X/reseat.mode"
run s2b bash "$T/lane_reseat.sh" s2 g2 2 2 "s2: ask someone else" "selftest"
has s2b "^SEAT_HAS_VERDICT s2 seat2: changes on $(short s2)," "reseat: a seat that asked for changes is not asked again on the same commit"
rc s2b 1 "reseat: exit 1"
review s2 "1 2" approve low; run s2c bash "$T/lane_reseat.sh" s2 g3 2 2 "s2: low score" "selftest"
has s2c "^SEAT_HAS_VERDICT s2 seat2: LOW_SCORE" "reseat: nor is one that scored below the pass mark"
is "$(wc -l < "$X/reseat.calls") $(dev)" "$n $d" "reseat: no review was spent, dev unchanged"
unset RESEAT_REVIEW
}

part_deps() {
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
await grep -q '^HOLD_BAD up1' "$O/u1.txt"
is "$(dev)" "$d" "up1: malformed hold blocks the dependency merge"
not "up1: malformed hold blocks dependency sync" test -s "$X/sync.log"
echo $(( $(date +%s) + 3600 )) > "$Q/hold"
await grep -q '^HOLD_WAIT up1' "$O/u1.txt"
rm -f "$Q/hold"; wait "$BG"
has u1 "^HOLD_BAD up1 .*Replace it with one epoch second" "up1: bad hold gives the repair"
has u1 "^FULL [0-9]+ passed$" "up1: suite ran after hold repair and removal"
has u1 "^MERGED_PUSHED up1 [0-9a-f]{7}$" "up1: merges and pushes"
has u1 "^WORKTREE_REMOVED up1$" "up1: worktree removed"
is "$(tail -n 1 "$X/sync.log")" lock1 "up1: the venv followed the new lock"
is "$(cat "$X/sync.root")" "$R" "up1: the venv points at the main checkout, not at the removed worktree"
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

# A dependency merge waits for a gap like a lane does, and a gap that ends during its suite does not lose it.
rm -f "$X/probe.started"; future=$(( $(date +%s) + 3600 )); echo "$future" > "$Q/hold"
lane up6 uv.lock lock6 deps/up6; REVIEW_REF=deps/up6 review up6 "1 2"
bg u6 bash "$T/merge_deps.sh" deps/up6 "$(git -C "$R" rev-parse --short deps/up6)"; await grep -q '^HOLD_WAIT up6' "$O/u6.txt"
not "up6: it waits for the hold without the queue lock" test -e "$Q/lock"
run u6b bash "$T/merge_deps.sh" deps/up6 "$(git -C "$R" rev-parse --short deps/up6)"
has u6b "^DUPLICATE_REQUEST up6 pid [0-9]+ " "up6: a second request for the same branch is refused"
run gap6 bash "$T/suite_gap.sh" "$(TZ=$ROUTE_TZ date +%H%M)" 5 1; wait "$BG"
has gap6 "^GAP_OPEN hold $future .* for lanes: up6;" "gap: opens for a waiting dependency merge"
has gap6 "^IN up6$" "gap: and reports its result"
has u6 "^MERGED_PUSHED up6 " "up6: merged in the gap"
is "$(cat "$Q/hold") $(ls "$Q" | grep up6)" "$future " "up6: the hold is back and the request is closed"
rm -f "$Q/hold"
lane up7 uv.lock lock7 deps/up7; REVIEW_REF=deps/up7 review up7 "1 2"; touch "$X/suite.block"
bg u7 bash "$T/merge_deps.sh" deps/up7 "$(git -C "$R" rev-parse --short deps/up7)"; await test -e "$X/suite.started"
 date +%s > "$Q/suite-stopped"; touch "$X/suite.kill"; wait "$BG"
has u7 "^SUITE_STOPPED up7: .*stays queued" "up7: a suite stopped by the gap is said"
hasnt u7 "FULL_FAIL" "up7: and is no failure of the lock"
has u7 "^MERGED_PUSHED up7 " "up7: merges with the next suite, without a new command"
rc u7 0 "up7: exit 0"
is "$(tail -n 1 "$X/sync.log") $(ls "$Q" | grep -E 'up7|state|lock')" "lock7 " "up7: the venv follows the new lock, nothing is left in the queue"
}

part_gaps() {
echo "== 12 suite_gap.sh"
lane p0 tests/p0.txt one; review p0 "1"; : > "$Q/hold"
n=$(wc -l < "$X/suite.runs")
bg p0 bash "$ML" p0 "p0: empty hold blocks the train"
await grep -q '^HOLD_BAD p0' "$O/p0.txt"
is "$(wc -l < "$X/suite.runs")" "$n" "p0: no suite starts while the hold is unreadable"
has p0 "^HOLD_BAD p0 .*Replace it with one epoch second" "p0: gives the operator a remedy"
rm -f "$Q/hold"; wait "$BG"
has p0 "^MERGED_PUSHED p0 " "p0: the lane merges after hold repair"
future=$(( $(date +%s) + 3600 )); echo "$future" > "$Q/hold"
lane p1 src/p1.txt one; review p1 "1 2"
bg p1 bash "$ML" p1 "p1: waits for the gap"; await grep -q "^HOLD_WAIT p1" "$O/p1.txt"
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
make_clock
now=$(date +%s); late=$(TZ=$ROUTE_TZ date -d "@$((now - 1800))" +%H%M)
run gap2 env PATH="$CLOCK_PATH" REAL_DATE="$REAL_DATE" SELFTEST_NOW="$now" bash "$T/suite_gap.sh" "$late" 5 1
has gap2 "^GAP_LATE [0-9]{2}:[0-9]{2} was (29|30) min ago: the gap opens now$" "gap: a start time that has passed is said, the gap does not wait a day"
has gap2 "^ORPHAN_REQUEST zz " "gap: a request without a requester is not waited for"
has gap2 "^NO_LANES " "gap: NO_LANES"
rc gap2 4 "gap: exit 4"
is "$(cat "$Q/hold")" "$future" "gap: the hold is untouched"
lane p3 src/p3.txt one  # the live request names a commit outside dev
rm -f "$Q/zz.req"; sleep 3600 & sp=$!
printf '%s\n' "p3: its suite never ends" "sha=$(tip p3)" "need=2" "pid=$sp" "born=1" > "$Q/p3.req"
run gap3 bash "$T/suite_gap.sh" "$(TZ=$ROUTE_TZ date +%H%M)" 0 1; kill "$sp" 2> /dev/null; wait "$sp" 2> /dev/null; rm -f "$Q/p3.req"
has gap3 "STOPPED after 0 minutes" "gap: stops the suite after MAX minutes"
has gap3 "^HOLD_RESTORED $future = $KST$" "gap: restores the hold after the stop"
has gap3 "^OUT p3$" "gap: OUT keeps its form"
yes "gap: the stop is recorded for the train and the suite was stopped" eval '[[ -s $Q/suite-stopped && -e $X/gap.stopped ]]'
rm -f "$Q/hold" "$Q/suite-stopped"
lane p4 src/p4.txt one; review p4 "1 2"; touch "$X/suite.block"
bg p4 bash "$ML" p4 "p4: suite stopped by the gap"; await test -e "$X/suite.started"; date +%s > "$Q/suite-stopped"; touch "$X/suite.kill"; wait "$BG"
has p4 "^SUITE_STOPPED lanes=p4: " "p4: a suite stopped by the gap is not a failure of the lane"
hasnt p4 "FULL_FAIL" "p4: no FULL_FAIL"
has p4 "^MERGED_PUSHED p4 " "p4: stays queued and merges with the next suite"

lane p5 src/p5.txt one; review p5 "1 2"; lane p6 docs/p6.md two; review p6 "1"
d=$(dev); echo $(( $(date +%s) + 3600 )) > "$Q/hold"
touch "$X/suite.fail" "$X/suite.probe.block"
bg p5 bash "$ML" p5 "p5: shared failure"; p=$BG
await grep -q '^HOLD_WAIT p5' "$O/p5.txt"
bg p6 bash "$ML" p6 "p6: shares the suite"; await test -s "$Q/p6.req"
rm -f "$Q/hold"; await test -e "$X/probe.started"
# The gap closes during the probe and leaves a future hold. Clearing only the synthetic
# failure makes the next full suite pass without changing either reviewed branch.
echo $(( $(date +%s) + 3600 )) > "$Q/hold"
run gap_probe bash "$T/suite_gap.sh" "$(TZ=$ROUTE_TZ date +%H%M)" 0 1
has gap_probe "STOPPED after 0 minutes" "probe: the gap stops the active train probe"
await grep -q '^SUITE_STOPPED lanes=p5 p6:' "$O/p5.txt"
yes "probe stop leaves both approvals queued" eval '[[ -f $Q/p5.req && -f $Q/p6.req ]]'
is "$(dev)" "$d" "probe stop leaves dev unchanged"
hasnt p5 "FULL_FAIL" "p5: stop during a probe is never a lane result"
rm -f "$Q/hold"; wait "$p" "$BG"
has p5 "^MERGED_PUSHED p5 " "p5: stays queued and merges after the retry"
has p6 "^MERGED_PUSHED p6 " "p6: stays queued and merges after the retry"
}

part_recovery() {
echo "== 16 leftovers of a hard kill"
make_gate
owner_of(){ local f; for f in "$Q/state.$1".*; do f=${f##*.}; [[ $f == *-*-* ]] && { echo "${f%%-*}"; return; }; done; return 1; }  # the pid that a state file of KIND names
states(){ ls "$Q" | grep '^state' | tr '\n' ' '; }
# A process is its pid AND its start: another process under the same pid is not the owner.
sleep 3600 & sp=$!
live_id=$(gate mg_ident "$sp"); fake_id=${live_id%-*}-1000000000
yes "identity: a live process is alive" gate mg_ident_alive "$live_id"
not "identity: a later process with the same pid is not the owner" gate mg_ident_alive "$fake_id"
mkdir "$Q/lock"; echo "$sp" > "$Q/lock/pid"; echo "$live_id" > "$Q/lock/owner"
not "lock: a live owner keeps it" gate mg_lock_reclaim tester
yes "lock: and it is untouched" test -s "$Q/lock/pid"
echo "$fake_id" > "$Q/lock/owner"
run look bash "$X/gate.sh" mg_lock_reclaim tester
has look "^LOCK_RECLAIMED tester pid $sp held the queue lock and is gone$" "lock: freed when only a look-alike has the pid"
not "lock: gone after the reclaim" test -e "$Q/lock"
# Only the heavy lock that the dead gap itself wrote is freed, and only the hold it wrote is put back.
gapfile(){ printf '%s\n' "owner=$1" "heavy=$X/heavy" "who=cognia test $1" had=1 old=4102444800 mine=1700000000 > "$Q/state.gap.$1"; }
mkdir "$X/heavy"; echo "another project" > "$X/heavy/who.txt"; echo 1800000000 > "$Q/hold"; gapfile "$fake_id"
run other bash "$X/gate.sh" mg_recover_gap
has other "^GAP_RECOVERED .*hold is 1800000000, not the value of the gap: kept; heavy lock has another owner: kept$" "gap: a changed hold and a lock of someone else are kept"
is "$(cat "$X/heavy/who.txt") $(cat "$Q/hold") $(states)" "another project 1800000000 " "gap: both are untouched, the leftover is closed"
echo "cognia test $live_id" > "$X/heavy/who.txt"; echo 1700000000 > "$Q/hold"; gapfile "$live_id"
run alive bash "$X/gate.sh" mg_recover_gap
is "$(cat "$O/alive.txt")$(cat "$X/heavy/who.txt") $(cat "$Q/hold")" "cognia test $live_id 1700000000" "gap: nothing of a live gap is touched"
rm -f "$Q/state.gap.$live_id" "$Q/hold" "$X/heavy/who.txt"; rmdir "$X/heavy"

# Kill in an open gap while no suite runs: the next gap puts the hold back and frees the lock first.
future=$(( $(date +%s) + 3600 )); echo "$future" > "$Q/hold"
printf '%s\n' "g1: waits" "sha=$(dev)" "need=2" "pid=$sp" "born=1" > "$Q/g1.req"
bg kgap1 bash "$T/suite_gap.sh" "$(TZ=$ROUTE_TZ date +%H%M)" 5 1; await grep -q '^GAP_OPEN' "$O/kgap1.txt"
kill -9 "$(owner_of gap)"; wait "$BG"; rm -f "$Q/g1.req"
yes "kill in a gap: the kill left the lowered hold and the heavy lock" eval '[[ $(cat "$Q/hold") != "$future" && -s $X/heavy/who.txt ]]'
run kgap2 bash "$T/suite_gap.sh" "$(TZ=$ROUTE_TZ date +%H%M)" 5 1
has kgap2 "^GAP_RECOVERED killed gap [0-9]+: hold restored to $future; heavy lock freed$" "kill in a gap: the next start says what it put back"
is "$(grep -c RECOVERED "$O/kgap2.txt")" 1 "kill in a gap: in one line"
rc kgap2 4 "kill in a gap: the next gap then runs normally (no lanes)"
is "$(cat "$Q/hold") $(ls -d "$X/heavy" 2> /dev/null)$(states)" "$future " "kill in a gap: hold back, heavy lock free, no state left"

# Kill of the gap while the train runs its suite: the hold is put back at once, the heavy lock is freed when that suite ends.
lane rk1 src/rk1.txt one; review rk1 "1 2"; lane rk2 tests/rk2.txt two; review rk2 "1"
touch "$X/suite.block"
bg rk1 bash "$ML" rk1 "rk1: suite outlives its gap"; rk1=$BG; await grep -q '^HOLD_WAIT rk1' "$O/rk1.txt"
bg kgap3 bash "$T/suite_gap.sh" "$(TZ=$ROUTE_TZ date +%H%M)" 5 1; await owner_of suite
kill -9 "$(owner_of gap)"; wait "$BG"
bg rk2 bash "$ML" rk2 "rk2: asks after the kill"; rk2=$BG; await grep -q RECOVERED "$O/rk2.txt"
has rk2 "^GAP_RECOVERED .*hold restored to $future; heavy lock stays until the running suite ends$" "kill in a gap with a suite: hold back, lock kept"
is "$(cat "$Q/hold")" "$future" "kill in a gap with a suite: the hold is the old one"
yes "kill in a gap with a suite: the heavy lock still covers it" test -s "$X/heavy/who.txt"
rm -f "$X/suite.block"; wait "$rk1"
has rk1 "^MERGED_PUSHED rk1 " "kill in a gap with a suite: the tested lane merges"
yes "kill in a gap with a suite: one of the waiting tools frees the lock" waitfor eval '[[ ! -e $X/heavy ]]'
is "$(cat "$O/rk1.txt" "$O/rk2.txt" | grep -c '^GAP_RECOVERED .*heavy lock freed$')" 1 "kill in a gap with a suite: and says so once"
rm -f "$Q/hold"; wait "$rk2"
has rk2 "^MERGED_PUSHED rk2 " "kill in a gap with a suite: the next lane merges"

# Kill during the dependency sync: .venv is half way to a lock that dev never got.
d=$(dev); lane up5 uv.lock lock5 deps/up5; REVIEW_REF=deps/up5 review up5 "1 2"; touch "$X/sync.block"
bg k5 bash "$T/merge_deps.sh" deps/up5 "$(git -C "$R" rev-parse --short deps/up5)"; await grep -q lock5 "$X/sync.log"
kill -9 "$(cat "$Q/lock/pid")"; rm -f "$X/sync.block"; wait "$BG"
yes "kill in a sync: the kill left the lock, the state and the worktree" eval '[[ -s $Q/lock/pid && -n $(owner_of deps) && -e $R/.worktrees/merge-train-deps ]]'
lane rk3 tests/rk3.txt three; review rk3 "1"; n=$(wc -l < "$X/suite.runs"); touch "$X/sync.fail"
run rk3a bash "$ML" rk3 "rk3: environment not repaired"; rm -f "$X/sync.fail"
has rk3a "^ORPHAN_REQUEST up5 requester pid [0-9]+ is gone; .*merge_deps.sh" "kill in a sync: the request of the killed merge is set aside"
has rk3a "^VENV_NOT_RESTORED up5 .*uv sync --frozen" "kill in a sync: a failed repair gives the remedy"
is "$(cat "$O/rk3a.rc") $(wc -l < "$X/suite.runs") $(dev)" "1 $n $d" "kill in a sync: no suite and no merge in a wrong environment"
echo $(( $(date +%s) + 3600 )) > "$Q/hold"
bg rk3 bash "$ML" rk3 "rk3: after the kill"; await grep -q '^HOLD_WAIT rk3' "$O/rk3.txt"
has rk3 "^DEPS_RECOVERED killed dependency merge up5: .venv synced to the dev lock, worktree removed, nothing of it was merged, ask for it again$" "kill in a sync: one line says what was put back"
is "$(tail -n 1 "$X/sync.log")" "$(git -C "$R" show dev:uv.lock)" "kill in a sync: .venv follows the dev lock"
is "$(dev) $(git -C "$X/origin.git" rev-parse dev)" "$d $d" "kill in a sync: dev and origin did not move"
not "kill in a sync: the worktree is gone" test -e "$R/.worktrees/merge-train-deps"
rm -f "$Q/hold"; wait "$BG"
has rk3 "^MERGED_PUSHED rk3 " "kill in a sync: the next lane merges"
not "kill in a sync: the killed candidate is not in dev" indev "$(git -C "$R" rev-parse deps/up5)"

# Kill of a train in its suite: its candidate is never used.
lane rk4 src/rk4.txt four; review rk4 "1 2"; lane rk5 docs/rk5.md five; review rk5 "1"; touch "$X/suite.block"
rm -f "$X/suite.started"
bg k4 bash "$ML" rk4 "rk4: killed in its suite"; await test -e "$X/suite.started"
kill -9 "$(cat "$Q/lock/pid")"; wait "$BG"
run rk5 bash "$ML" rk5 "rk5: after the kill"
has rk5 "^SUITE_RECOVERED .*[(]pid 4242[)]$" "kill in a suite: the suite it left running is stopped"
is "$(ls "$X" | grep '^suite[.][bk]')" "" "kill in a suite: that suite has ended"
has rk5 "^TRAIN_RECOVERED .*candidate [0-9a-f]{7} .*not used" "kill in a suite: the next train says so"
has rk5 "^MERGED_PUSHED rk5 " "kill in a suite: the next lane merges"
not "kill in a suite: the killed lane is not in dev" indev "$(tip rk4)"
kill "$sp" 2> /dev/null; wait "$sp" 2> /dev/null
is "$(ls "$Q" | grep -v '[.]orphan$' | tr '\n' ' ')" "" "after the kills the queue is clean"
# The real stop, on two processes of this test that end by themselves when py.stop exists: only the one of this repo's train is stopped.
printf 'import pathlib, sys, time\npathlib.Path(sys.argv[3]).touch()\nfor _ in range(6000):\n    if pathlib.Path(sys.argv[4]).exists(): break\n    time.sleep(0.2)\n' > "$X/pt_shards.py"
if command -v powershell > /dev/null; then
  root=$(cygpath -w "$R/.worktrees/merge-train-deps")
  "${PYTHON:-python}" "$X/pt_shards.py" --root "${root^^}" "$X/py1.on" "$X/py.stop" & py1=$!
  "${PYTHON:-python}" "$X/pt_shards.py" --root "$X/other/.worktrees/merge-train" "$X/py2.on" "$X/py.stop" & py2=$!
  await test -e "$X/py1.on"; await test -e "$X/py2.on"
  run stop1 env -u GAP_STOP bash "$X/gate.sh" mg_stop_suite
  rc stop1 0 "stop: the process list could be read"
  has stop1 "^[0-9]+$" "stop: the pid of the stopped suite is told"
  yes "stop: a suite in the worktree of this train ends, in any spelling of the path" waitfor eval '! kill -0 "$py1" 2> /dev/null'
  yes "stop: a suite of another repo goes on" kill -0 "$py2"
  touch "$X/py.stop"; wait "$py1" "$py2"
fi
}

part_completion() {
make_gate
echo "== 17 one reader of review replies, one pass score"
P=$REVIEW_PASS; L=$((REVIEW_PASS - 1))
while IFS='|' read -r want id body; do
  printf "$body" > "$X/reply.md"; is "$(gate mg_verdict "$X/reply.md" "$id")" "$want" "reply: $want for ${id:+bound }${body:-an empty file}"
done <<END
approve||VERDICT: approve\nSCORE: $P/100\ntext
approve||VERDICT approve\r\nSCORE 100/100\r\n
approve||VERDICT: approve  \nSCORE: $P/100  \ntext
approve||REVIEW x 1\nVERDICT approve\nSCORE: $P/100
approve|REVIEW x 1|REVIEW x 1\nVERDICT: approve\nSCORE: $P/100
none|REVIEW x 1|REVIEW x 2\nVERDICT: approve\nSCORE: $P/100
none|REVIEW x 1|VERDICT: approve\nSCORE: $P/100
changes||VERDICT changes\nSCORE $P/100
changes||VERDICT: approve\nSCORE: $P/100\nVERDICT: changes
changes||VERDICT: approved\nSCORE: $P/100
NO_SCORE||text\nVERDICT: approve\nSCORE: $P/100
LOW_SCORE||VERDICT: approve\nSCORE: $L/100
NO_SCORE||VERDICT: approve\ntext
NO_SCORE||VERDICT: approve\nSCORE: 101/100
NO_SCORE||VERDICT: approve\ntext\nSCORE: $P/100
none||SCORE: $P/100
none||
END
# lane_complete.sh and lane_ready.py in a small tree of their own; the CI, review and merge steps are stubs.
C=$X/tree; mkdir -p "$C/_pkg/tools" "$C/_pkg/plan/w1"; cp "$T/lane_complete.sh" "$T/merge_gate.sh" "$T/lane_ready.py" "$C/_pkg/tools/"
echo 'echo "FULL $1 ok"' > "$C/_pkg/tools/lane_ci.sh"; echo 'echo "MERGED_PUSHED $2 stub"' > "$C/_pkg/tools/merge_after.sh"
cat > "$C/_pkg/tools/lane_review.sh" <<END
echo "REVIEW rev-\$1 h" > "$B/rev-\$1.astra1.md"; { echo "REVIEW rev-\$1 h"; cat "$X/lc.reply"; } > "$B/rev-\$1.astra1.out.md"
END
lane lc docs/lc.md one; echo more > "$R/.worktrees/lc/docs/more.md"
printf 'VERDICT: approve\nSCORE: %s/100\n' "$L" > "$X/lc.reply"; run lc1 bash "$C/_pkg/tools/lane_complete.sh" lc a 1 title msg evidence
has lc1 "^NOT_APPROVED lc seat1 LOW_SCORE$" "lane_complete: an approval below the pass score is refused"
printf 'VERDICT: approve\nSCORE: %s/100\n' "$P" > "$X/lc.reply"; run lc2 bash "$C/_pkg/tools/lane_complete.sh" lc b 1 title msg evidence
has lc2 "^MERGE_START lc " "lane_complete: the current reply form is accepted"
git clone -q "$R" "$C/cognia" 2> /dev/null; git -C "$C/cognia" branch -q dev 2> /dev/null
echo "Ready L1: score $L, base $(dev | cut -c1-12), carried " > "$C/_pkg/plan/w1/PLAN.md"
ready(){ echo src/a.txt | "${PYTHON:-python}" -B "$C/_pkg/tools/lane_ready.py" w1 L1 ""; }
run ready1 true; ready > "$O/ready1.txt" 2>&1
has ready1 "score $L is below $P" "lane_ready: the limit is REVIEW_PASS"
sed "s/^REVIEW_PASS=.*/REVIEW_PASS=$L/" "$LANE_CONF" > "$X/low.conf"; run ready2 true; LANE_CONF=$X/low.conf ready > "$O/ready2.txt" 2>&1
has ready2 "^READY L1: score $L," "lane_ready: it follows lane.conf"

echo "== 18 waits for running checks"
for f in ci review; do printf '#!/usr/bin/env bash\nwhile [[ -e "%s/%s.block" ]]; do sleep 0.2; done\n' "$X" "$f" > "$X/lane_$f.sh"; touch "$X/$f.block"; done
lane t3 src/t3.txt one; review t3 "1 2"; lane t4 src/t3.txt two; d=$(dev); echo 'CI_WAIT_MAX=2' >> "$LANE_CONF"
bash "$X/lane_ci.sh" T_9.x & c1=$!; bash "$X/lane_review.sh" t4 & c2=$!
await eval 'ps -ef | grep -qE "[b]ash [^ ]*lane_ci[.]sh T_9[.]x"'
await eval 'ps -ef | grep -qE "[b]ash [^ ]*lane_review[.]sh t4"'
bg t3 env -u MERGE_ALONE bash "$ML" t3 "t3: next to a check and a review"; await grep -q '^DEV_WAIT' "$O/t3.txt"
has t3 "^CI_WAIT t3 waits up to 2 s for lane checks to finish: .*T_9[.]x" "waits: a running check is named, with the limit of lane.conf"
has t3 "^SUITE_START lanes=t3 " "waits: after the limit the suite starts next to the check"
has t3 "^DEV_WAIT .*t4" "waits: dev does not move under a review that shares a file"
is "$(dev)" "$d" "waits: dev unchanged until then"
rm -f "$X/review.block"; wait "$BG"
has t3 "^MERGED_PUSHED t3 " "waits: merges when the review ends; the check without a shared file does not hold it"
rm -f "$X/ci.block"; wait "$c1" "$c2"; sed -i '/^CI_WAIT_MAX=2$/d' "$LANE_CONF"
}

part_docs() {
echo "== 19 a documents-only batch runs document checks, not the suite"
lane o1 ops/lead/plan/w/PLAN.md one; review o1 "1"; lane o2 docs/o2.md two; review o2 "1"; n=$(runs); : > "$X/copy.calls"
echo $(( $(date +%s) + 3600 )) > "$Q/hold"
# Let the first train gather until the second request is visible, even under load.
real_sleep=$(command -v sleep) || exit 2
mkdir "$X/gather" || exit 2
cat > "$X/gather/sleep" <<'EOF'
#!/usr/bin/env bash
if [[ $1 == 0.31 && -n $GATHER_REQUEST ]]; then
  until [[ -s $GATHER_REQUEST ]]; do "$REAL_SLEEP" 0.2; done
else
  exec "$REAL_SLEEP" "$@"
fi
EOF
chmod +x "$X/gather/sleep" || exit 2
gather_path="$(cygpath -u "$X" 2> /dev/null || echo "$X")/gather:$PATH"
bg o1 env PATH="$gather_path" MERGE_GATHER=0.31 GATHER_REQUEST="$Q/o2.req" REAL_SLEEP="$real_sleep" bash "$ML" o1 "o1: lead plan"
p=$BG; await test -s "$Q/lock/pid"
bg o2 bash "$ML" o2 "o2: docs"; wait "$p" "$BG"; rm -f "$Q/hold"
has o1 "^REQUEST o1 .*need=1, classes=documents=1[)]" "docs: a lead plan is a document, one approval"
has o1 "^MERGED_PUSHED o1 " "docs: merges under a future hold"
has o2 "^MERGED_PUSHED o2 " "docs: the second documents lane merges"
is "$(cat "$O/o1.txt" "$O/o2.txt" | grep -cE '^(HOLD_WAIT|SUITE_START|FULL )')" 0 "docs: no hold wait, no suite"
is "$(runs)" "$n" "docs: the suite did not run"
has o1 "^DOCS_ONLY lanes=.*o1.*: no full suite [(]class documents[)]; passed: link check, git_copy --check, git diff --check$" "docs: the receipt names the checks and why no suite ran"
yes "docs: the copy check ran on the candidate" grep -q '[.]worktrees/merge-train$' "$X/copy.calls"

refused(){  # refused NAME REASON DESCRIPTION: the lane S=NAME is refused by a document check and dev stays
  d=$(dev); run "$1" bash "$ML" "$1" "$1: $3"
  has "$1" "^DOCS_CHECK_FAIL $1 $2" "docs: $3 blocks the merge"; rc "$1" 1 "$1: exit 1"; is "$(dev) $(runs)" "$d $n" "$1: dev unchanged, no suite"; }
lane o3 docs/o3.md "see docs/nowhere.md"; review o3 "1"; refused o3 "link check" "a new missing link"
lane o4 ops/lead/briefs/o4.txt one; review o4 "1"; touch "$X/copy.fail"; refused o4 "git_copy --check" "a stale lead copy"; rm -f "$X/copy.fail"
lane o5 docs/o5.md "trailing   "; review o5 "1"; refused o5 "git diff --check" "a whitespace error"
echo "old: docs/gone.md and docs/d.md" > "$R/docs/old.md"; git -C "$R" add -A; git -C "$R" commit -q -m "old link"; git -C "$R" push -q origin dev
lane o6 docs/o6.md one; review o6 "1"; run o6 bash "$ML" o6 "o6: next to an old broken link"
has o6 "^MERGED_PUSHED o6 " "docs: a link that was missing before does not block"
git -C "$R" worktree add -q -b lane/o7 "$R/.worktrees/o7" dev > /dev/null 2>&1; git -C "$R/.worktrees/o7" rm -q docs/d.md; git -C "$R/.worktrees/o7" commit -q -m "o7: delete"
review o7 "1"; n=$(runs); refused o7 "link check" "deleting a referenced document"
}

part_policy() {
echo "== path classes and mixed batches"
mkdir -p "$R/ops/lead/plan/w"
echo one > "$R/ops/lead/plan/w/PLAN.md"
git -C "$R" add -A && git -C "$R" commit -q -m "existing lead plan" && git -C "$R" push -q origin dev || exit 2
lane o8 ops/lead/tools/x.sh one; review o8 "1"; run o8a bash "$ML" o8 "o8: lead tool"
has o8a "^NOT_APPROVED o8 1 of 2 .*classes=release_tooling=2" "tools: a lead tool needs two approvals"
review o8 "1 2"; n=$(runs); run o8b bash "$ML" o8 "o8: lead tool"
has o8b "^FULL [0-9]+ passed lanes=o8$" "tools: a lead tool runs the suite"
is "$(( $(runs) - n ))" 1 "tools: one suite"
lane o9 ops/lead/plan/w/probe.py one; review o9 "1"; run o9 bash "$ML" o9 "o9: a script in a plan"
has o9 "^NOT_APPROVED o9 1 of 2 .*release_tooling=2" "paths: a script under plan/ stays tooling"
git -C "$R" worktree add -q -b lane/q1m "$R/.worktrees/q1m" dev > /dev/null 2>&1; git -C "$R/.worktrees/q1m" mv ops/lead/tools/x.sh docs/moved.md; git -C "$R/.worktrees/q1m" commit -q -m "q1m: move"
review q1m "1"; run q1m bash "$ML" q1m "q1m: tool renamed to a document"
has q1m "^NOT_APPROVED q1m 1 of 2 .*classes=documents=1,release_tooling=2" "paths: a rename from tools to docs keeps the tooling class"
lane q2p docs/q2p.py "x = 1"; review q2p "1"; n=$(runs); run q2p bash "$ML" q2p "q2p: code under docs"
has q2p "^FULL [0-9]+ passed lanes=q2p$" "docs: a script under docs/ still runs the suite"
lane o10 ops/lead/plan/w/PLAN.md mixed; more o10 tests/test_o10.py "def test_o10(): pass"
review o10 "1"; n=$(runs); run o10a bash "$ML" o10 "o10: lead plan with a test"
has o10a "^NOT_APPROVED o10 1 of 2 .*classes=tests=1,release_tooling=2" "paths: a lead plan with a test needs two approvals"
is "$(runs)" "$n" "paths: a mixed lane with one review does not reach the suite"
review o10 "1 2"; run o10b bash "$ML" o10 "o10: lead plan with a test"
has o10b "^FULL [0-9]+ passed lanes=o10$" "paths: a reviewed mixed lane runs the suite"
lane o11 README.md "readme command example"; review o11 "1"; n=$(runs)
run o11 bash "$ML" o11 "o11: README only"
has o11 "^REQUEST o11 .*need=1, classes=documents=1[)]" "docs: README still needs one approval"
has o11 "^FULL [0-9]+ passed lanes=o11$" "docs: README alone runs the full suite"
is "$(( $(runs) - n ))" 1 "docs: README runs one suite"
lane o12 README.md "readme with lead plan"; more o12 ops/lead/plan/w/PLAN.md "readme plan"
review o12 "1"; n=$(runs); run o12 bash "$ML" o12 "o12: README and lead plan"
has o12 "^REQUEST o12 .*need=1, classes=documents=1[)]" "docs: README with a lead plan needs one approval"
has o12 "^FULL [0-9]+ passed lanes=o12$" "docs: README with a lead plan runs the full suite"
is "$(( $(runs) - n ))" 1 "docs: README with a lead plan runs one suite"
lane o13 docs/o13.svg '<svg xmlns="http://www.w3.org/2000/svg" width="1" height="1"/>'
review o13 "1"; run o13 bash "$ML" o13 "o13: SVG under docs"
has o13 "^REQUEST o13 .*need=1, classes=documents=1[)]" "docs: an SVG alone needs one approval"
has o13 "^FULL [0-9]+ passed lanes=o13$" "docs: an SVG alone runs the full suite"
lane o14 docs/diagram.svg '<svg xmlns="http://www.w3.org/2000/svg" width="2" height="2"/>'
more o14 ops/lead/plan/w/PLAN.md "diagram plan"
review o14 "1 2"; run o14 bash "$ML" o14 "o14: SVG and lead plan"
has o14 "^REQUEST o14 .*need=2, classes=documents=1,release_tooling=2[)]" "docs: an SVG with a lead plan needs two approvals"
has o14 "^FULL [0-9]+ passed lanes=o14$" "docs: an SVG with a lead plan runs the full suite"
lane o15 ops/lead/plan/w/PLAN.md "tool plan"; more o15 ops/lead/tools/o15.sh "# sample lead tool"
review o15 "1 2"; run o15 bash "$ML" o15 "o15: lead plan and tool"
has o15 "^REQUEST o15 .*need=2, classes=release_tooling=2[)]" "tools: a lead tool with a lead plan needs two approvals"
has o15 "^FULL [0-9]+ passed lanes=o15$" "tools: a lead tool with a lead plan runs the full suite"
lane o16 docs/o16.md "sample document"; more o16 ops/lead/plan/w/PLAN.md "document plan"
review o16 "1"; run o16 bash "$ML" o16 "o16: Markdown and lead plan"
has o16 "^REQUEST o16 .*need=1, classes=documents=1[)]" "docs: Markdown with a lead plan needs one approval"
has o16 "^DOCS_ONLY lanes=o16:" "docs: Markdown with a lead plan skips the suite"
lane o17 ops/lead/plan/w/PLAN.md "rename plan"
git -C "$R/.worktrees/o17" mv docs/o16.md docs/o17.MD
git -C "$R/.worktrees/o17" commit -q -m "o17: rename document"
review o17 "1"; run o17 bash "$ML" o17 "o17: renamed Markdown and lead plan"
has o17 "^REQUEST o17 .*need=1, classes=documents=1[)]" "docs: a renamed uppercase Markdown file with a lead plan needs one approval"
has o17 "^DOCS_ONLY lanes=o17:" "docs: a renamed uppercase Markdown file with a lead plan skips the suite"
lane q3 docs/q3.md one; review q3 "1"; lane q4 src/q4.txt two; review q4 "1 2"; n=$(runs); echo $(( $(date +%s) + 3600 )) > "$Q/hold"
bg q4 bash "$ML" q4 "q4: product"; p=$BG; await grep -q '^HOLD_WAIT q4' "$O/q4.txt"; bg q3 bash "$ML" q3 "q3: docs"; await test -s "$Q/q3.req"; rm -f "$Q/hold"; wait "$p" "$BG"
has q4 "^TRAIN lanes: q4 q3$" "mixed batch: one train"
is "$(( $(runs) - n ))" 1 "mixed batch: the suite runs"
has q3 "^FULL [0-9]+ passed lanes=q4 q3$" "mixed batch: the documents lane reports the suite"
# Paths that Git itself does not produce, or that differ only in case: the list of changed paths is stood in for.
printf '. "%s/merge_gate.sh" || exit 2\ngit(){ printf "%%s\\0" "$P"; }\nmg_policy x && echo "$MG_CLASSES_HIT"\n' "$T" > "$X/paths.sh"
while read -r want path; do
  is "$(P=$path bash "$X/paths.sh")" "$want" "paths: $path is $want"
done <<END
documents=1 ops/lead/plan/w/PLAN.md
documents=1 ops/lead/briefs/resume.txt
documents=1 ops/lead/WORKING.MD
release_tooling=2 ops/lead/plan/../tools/x.md
release_tooling=2 ops/lead/./tools/x.md
release_tooling=2 ops/lead//tools/x.md
release_tooling=2 ops/lead/Tools/x.md
release_tooling=2 OPS/LEAD/TOOLS/x.txt
release_tooling=2 ops/lead/tools/ENV-CHECK.md
release_tooling=2 ops/ai-agent/x.md
release_tooling=2 ops/lead/plan/x.jsonl
release_tooling=2,security=2 ops/lead/plan/security/x.md
END
}

part_heavy() {
echo "== 20 every full suite takes the shared heavy lock and passes the load check"
other(){ mkdir "$X/heavy" && echo "another project" > "$X/heavy/who.txt"; }
release(){ rm -f "$X/heavy/who.txt"; rmdir "$X/heavy"; }
printf '#!/usr/bin/env bash\n[[ ! -e "%s/load.high" ]] || { echo "100 99"; exit; }\necho "100 5"\n' "$X" > "$X/load.sh"
lane h1 src/h1.txt one; review h1 "1 2"; other; n=$(runs)
bg h1 bash "$ML" h1 "h1: waits for the lock"; await grep -qE '^(HEAVY_LOCK_WAIT|MERGED_PUSHED)' "$O/h1.txt"
has h1 "^HEAVY_LOCK_WAIT shared lock .*another project.*up to 60 min" "held lock: the wait names the holder and the bound"
is "$(runs) $(cat "$X/heavy/who.txt" 2> /dev/null)" "$n another project" "held lock: no suite, the lock of someone else is untouched"
release; wait "$BG"
has h1 "^MERGED_PUSHED h1 " "held lock: the suite starts after its release"
not "held lock: free after the suite" test -e "$X/heavy"

lane h2 src/h2.txt one; review h2 "1 2"; other; d=$(dev); n=$(runs); echo 'HEAVY_WAIT_MAX=3' >> "$LANE_CONF"
run h2 bash "$ML" h2 "h2: the lock stays held"
has h2 "^SUITE_NOT_STARTED h2: .*shared lock .*submit" "bounded wait: ends with what blocked it and what to do"
rc h2 1 "bounded wait: exit 1"
is "$(dev) $(runs) $(cat "$X/heavy/who.txt" 2> /dev/null) $(ls "$Q" | tr '\n' ' ')" "$d $n another project " "bounded wait: nothing moved, lock kept, queue clean"
release; sed -i '/^HEAVY_WAIT_MAX=3$/d' "$LANE_CONF"

lane h3 src/h3.txt one; review h3 "1 2"; touch "$X/load.high"; echo 'GAP_LOAD_RETRY=1' >> "$LANE_CONF"; n=$(runs)
bg h3 bash "$ML" h3 "h3: busy host"; await grep -qE 'CPU 99%|^MERGED_PUSHED' "$O/h3.txt"
is "$(runs)" "$n" "load: no suite on a busy host"
rm -f "$X/load.high"; wait "$BG"
has h3 "CPU 5%$" "load: looked again"
has h3 "^MERGED_PUSHED h3 " "load: then the suite runs"

lane h4 src/h4.txt FAIL_ME; review h4 "1 2"; touch "$X/suite.block"; rm -f "$X/suite.started"
bg h4 bash "$ML" h4 "h4: failing suite"; await test -e "$X/suite.started"
yes "failing suite: who.txt names the holder while it runs" grep -qE '^cognia merge_lane h4 pid [0-9]+ .* id [0-9]+-[0-9]+-[0-9]+$' "$X/heavy/who.txt"
rm -f "$X/suite.block"; wait "$BG"
has h4 "^FULL_FAIL " "failing suite: reported"
is "$(ls -d "$X/heavy" 2> /dev/null)$(ls "$Q" | grep -E 'state|heavy' | tr '\n' ' ')" "" "failing suite: the lock is released"

lane h5 src/h5.txt one; review h5 "1 2"; touch "$X/suite.block"; rm -f "$X/suite.started"
bg h5 bash "$ML" h5 "h5: interrupted"; await test -e "$X/suite.started"
yes "interrupt: the lock is held" test -s "$X/heavy/who.txt"
kill -TERM "$(sed -n 's/^pid=//p' "$Q/h5.req")"; rm -f "$X/suite.block"; wait "$BG"
has h5 "^REQUEST_CANCELLED h5" "interrupt: the request ends"
not "interrupt: the lock is released" test -e "$X/heavy"

lane h6 src/h6.txt one; review h6 "1 2"; echo $(( $(date +%s) + 3600 )) > "$Q/hold"
bg h6 bash "$ML" h6 "h6: merges in a gap"; await grep -q '^HOLD_WAIT h6' "$O/h6.txt"
run gaph6 bash "$T/suite_gap.sh" "$(TZ=$ROUTE_TZ date +%H%M)" 5 1; wait "$BG"
has h6 "^HEAVY_COVERED .*suite_gap" "gap: the train runs under the lock of the gap"
hasnt h6 "^HEAVY_LOCK_WAIT" "gap: and never waits for it"
has h6 "^MERGED_PUSHED h6 " "gap: merged"
has gaph6 "^IN h6$" "gap: reports it"
is "$(ls -d "$X/heavy" 2> /dev/null)$(ls "$Q" | grep -E 'state|heavy' | tr '\n' ' ')" "" "gap: lock and grant are gone"
rm -f "$Q/hold"

lane h7 docs/h7.md one; review h7 "1"; other; run h7 bash "$ML" h7 "h7: documents"
has h7 "^DOCS_ONLY lanes=h7:" "documents only: no lock needed"
has h7 "^MERGED_PUSHED h7 " "documents only: merges while the lock is held"
lane h8 uv.lock lock8 deps/h8; REVIEW_REF=deps/h8 review h8 "1 2"; n=$(runs)
bg h8 bash "$T/merge_deps.sh" deps/h8 "$(git -C "$R" rev-parse --short deps/h8)"; await grep -qE '^(HEAVY_LOCK_WAIT|MERGED_PUSHED)' "$O/h8.txt"
is "$(runs) $(wc -l < "$X/sync.log")" "$n 0" "dependency merge: neither sync nor suite while the lock is held"
release; wait "$BG"
has h8 "^MERGED_PUSHED h8 " "dependency merge: merges after the release"
not "dependency merge: the lock is free" test -e "$X/heavy"

# A lane check that waits for the lock is no reason for the train to wait: the gap that holds the lock waits for the train.
printf '#!/usr/bin/env bash\nwhile [[ -e "%s/ci.block" ]]; do sleep 0.2; done\n' "$X" > "$X/lane_ci.sh"; touch "$X/ci.block"
bash "$X/lane_ci.sh" hw & c1=$!; await eval 'ps -ef | grep -qE "[b]ash [^ ]*lane_ci[.]sh hw"'
mkdir -p "$Q"; gate_id=$(bash -c '. "$1/merge_gate.sh" && mg_ident "$2"' _ "$T" "$c1"); echo "$gate_id" > "$Q/heavy.wait.hw"
lane h9 src/h9.txt one; review h9 "1 2"
run h9 env -u MERGE_ALONE bash "$ML" h9 "h9: next to a waiting check"
hasnt h9 "^CI_WAIT" "a check that waits for the lock does not hold the train"
has h9 "^MERGED_PUSHED h9 " "and the lane merges"
rm -f "$X/ci.block" "$Q/heavy.wait.hw"; wait "$c1"
}

part_checks() {
echo "== 21 lane checks: full runs take the lock, focused runs include the guard tests"
C=$X/tree; mkdir -p "$C/_pkg/tools" "$C/_pkg/briefs"; printf 'Invented base rules.\n' > "$C/PEER_BASE.md"
for f in lane_ci lane_reci lane_round peer_common peer_route peer_slot merge_gate; do cp "$T/$f.sh" "$C/_pkg/tools/"; done
cp "$T/pt_shards.py" "$C/_pkg/tools/"; [[ ! -f $T/lane_guards.py ]] || cp "$T/lane_guards.py" "$C/_pkg/tools/"
cp "$LANE_CONF" "$C/_pkg/tools/lane.conf"; printf 'PEER_BASE_FILE="%s/PEER_BASE.md"\n' "$C" >> "$C/_pkg/tools/lane.conf"
export LANE_CONF=$C/_pkg/tools/lane.conf MERGE_QUEUE=$C/q; Q=$C/q
git init -q -b dev "$C/cognia"; G=(git -C "$C/cognia" -c user.name=t -c user.email=t@example.invalid -c core.hooksPath="$X/no-hooks")
git -C "$C/cognia" config user.name t; git -C "$C/cognia" config user.email t@example.invalid; git -C "$C/cognia" config core.hooksPath "$X/no-hooks"; git -C "$C/cognia" config core.autocrlf false
mkdir -p "$C/cognia/src" "$C/cognia/tests" "$C/cognia/.venv/Scripts"; printf '.venv/\n.worktrees/\n' > "$C/cognia/.gitignore"
echo base > "$C/cognia/src/a.py"
printf 'from pathlib import Path\nROOT = Path(__file__).resolve().parents[1]\ndef test_tree():\n    list((ROOT / "src").rglob("*.py"))\ndef test_other():\n    pass\n' > "$C/cognia/tests/test_tree.py"
"${G[@]}" add -A; "${G[@]}" commit -q -m base
# The venv python: the guard selection runs for real, a test run only records its arguments.
real=$(command -v "${PYTHON:-python}")
cat > "$C/cognia/.venv/Scripts/python.exe" <<EOF
#!/usr/bin/env bash
for a; do [[ \$a != *lane_guards.py ]] || exec "$real" "\$@"; done
printf '%s\n' "\$*" >> "$X/pytest.args"
[[ -f "$X/heavy/who.txt" ]] && cat "$X/heavy/who.txt" >> "$X/pytest.lock"
while (( \$# )); do [[ \$1 != --log ]] || echo "1 passed" > "\$2"; shift; done
EOF
chmod +x "$C/cognia/.venv/Scripts/python.exe"
work(){  # work SUFFIX PATH TEXT: a lane worktree with an uncommitted change and its brief
  git -C "$C/cognia" worktree add -q -b "lane/$1" "$C/cognia/.worktrees/$1" dev; mkdir -p "$(dirname "$C/cognia/.worktrees/$1/$2")"; echo "$3" > "$C/cognia/.worktrees/$1/$2"
  printf 'Worktree .worktrees/%s\nOwned: %s\nOwned: tests/test_%s.py\n' "$1" "$2" "$1" > "$C/_pkg/briefs/w1-$1.md"; }
work c1 src/new.py "x = 1"; mkdir "$X/heavy"; echo "another project" > "$X/heavy/who.txt"; : > "$X/pytest.args"; : > "$X/pytest.lock"
bg c1 env LANE_FULL=1 bash "$C/_pkg/tools/lane_ci.sh" c1 "c1: full lane check"; await grep -qE '^(HEAVY_LOCK_WAIT|FULL )' "$O/c1.txt"
has c1 "^HEAVY_LOCK_WAIT .*another project" "full lane check: waits for the lock"
is "$(wc -l < "$X/pytest.args")" 0 "full lane check: no tests meanwhile"
rm -f "$X/heavy/who.txt"; rmdir "$X/heavy"; wait "$BG"
has c1 "^FULL c1 [0-9a-f]{40} rc=0 scope=full " "full lane check: runs after the release"
yes "full lane check: under the lock, named" grep -q '^cognia lane_ci c1 pid ' "$X/pytest.lock"
is "$(ls -d "$X/heavy" 2> /dev/null)$(ls "$Q" 2> /dev/null | tr '\n' ' ')" "" "full lane check: the lock is released"

work c2 src/new2.py "x = 2"; echo "def test_c2(): pass" > "$C/cognia/.worktrees/c2/tests/test_c2.py"; : > "$X/pytest.args"
mkdir "$X/heavy"; echo "another project" > "$X/heavy/who.txt"
run c2 env LANE_FULL=0 bash "$C/_pkg/tools/lane_ci.sh" c2 "c2: focused lane check"
has c2 "^FULL c2 [0-9a-f]{40} rc=0 scope=focused:" "focused lane check: needs no lock"
yes "focused lane check: the changed test and the matching guard run" grep -qE 'test_c2[.]py .*tests/test_tree[.]py::test_tree' "$X/pytest.args"
not "focused lane check: other tests of the guard file do not" grep -q 'test_other' "$X/pytest.args"
rm -f "$X/heavy/who.txt"; rmdir "$X/heavy"
work c3 src/new3.py "x = 3"; echo "def test_c3(): pass" > "$C/cognia/.worktrees/c3/tests/test_c3.py"; git -C "$C/cognia/.worktrees/c3" add -A; git -C "$C/cognia/.worktrees/c3" commit -q -m c3
: > "$X/pytest.args"; run c3 env LANE_FULL=0 bash "$C/_pkg/tools/lane_reci.sh" c3
yes "focused rerun: the guard runs too" grep -q 'tests/test_tree[.]py::test_tree' "$X/pytest.args"

# The shared runner of the green runs: the wait is said where the caller reads it, not only in the runner's scratch log.
printf '. "%s/_pkg/tools/peer_common.sh"\nhost_tests "$1" "$2" "$1/tests"\n' "$C" > "$X/host.sh"
mkdir "$X/heavy"; echo "another project" > "$X/heavy/who.txt"; : > "$X/pytest.args"; : > "$X/pytest.lock"
bg ht bash "$X/host.sh" "$C/cognia" "$X/host.log"; await grep -qs 'HEAVY_LOCK_WAIT' "$O/ht.txt" "$X/host.log.start" "$X/host.log"
has ht "^HEAVY_LOCK_WAIT .*another project" "full host run: the wait is visible to the caller"
rm -f "$X/heavy/who.txt"; rmdir "$X/heavy"; wait "$BG"
rc ht 0 "full host run: passes after the release"
yes "full host run: under the lock, named" grep -q '^cognia host_tests cognia pid ' "$X/pytest.lock"
not "full host run: the lock is released" test -e "$X/heavy"
}

parts=(approvals train hand deps gaps recovery completion docs policy heavy checks)

valid_part(){
  local part
  for part in "${parts[@]}"; do [[ $part != "$1" ]] || return 0; done
  return 1
}

T=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P) || exit 2
if command -v cygpath > /dev/null; then T=$(cygpath -m "$T") || exit 2; fi

if [[ ${1:-} == --worker && $# == 3 ]] && valid_part "$2"; then
  X=$3; pass=0; fail=0; N=0
  setup
  ML=$T/merge_lane.sh
  KST="20[0-9]{2}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2} $(TZ=$ROUTE_TZ date +%Z)"
  "part_$2"
  if [[ -s $O/timeouts ]]; then
    sed 's/^/COMMAND_TIMEOUT /' "$O/timeouts"
    exit 2
  fi
  printf '%s %s\n' "$pass" "$fail" > "$X/result" || exit 2
  (( fail == 0 ))
  exit
fi

if [[ ${1:-} == --list && $# == 1 ]]; then printf '%s\n' "${parts[@]}"; exit; fi
declare -a selected=()
declare -A requested=() pids=() starts=() summaries=()
keep=
for arg; do
  if [[ $arg == -k ]]; then
    keep=1
  elif valid_part "$arg"; then
    if [[ ! ${requested[$arg]:-} ]]; then selected+=("$arg"); requested[$arg]=1; fi
  else
    echo "Usage: merge_selftest.sh [-k] [${parts[*]}] or --list" >&2
    exit 2
  fi
done
(( ${#selected[@]} )) || selected=("${parts[@]}")

cores=${NUMBER_OF_PROCESSORS:-$(getconf _NPROCESSORS_ONLN 2> /dev/null || echo 2)}
[[ $cores =~ ^[1-9][0-9]{0,5}$ ]] || cores=2
jobs=$(( (cores + 1) / 2 ))
(( jobs <= 4 )) || jobs=4
job_limit=${MERGE_SELFTEST_JOBS:-$jobs}
deadline=${MERGE_SELFTEST_PART_TIMEOUT:-1200}
if [[ ! $job_limit =~ ^[1-9][0-9]{0,5}$ || ! $deadline =~ ^[1-9][0-9]{0,5}$ ]] || (( deadline < 1200 )); then
  echo 'MERGE_SELFTEST_JOBS must be positive and MERGE_SELFTEST_PART_TIMEOUT must be at least 1200 seconds.' >&2
  exit 2
fi
(( jobs < job_limit )) || jobs=$job_limit

temp=$(mktemp -d) || exit 2
cleanup(){ [[ $keep || ! $temp ]] || rm -rf -- "$temp"; }
trap cleanup EXIT
root=$(cd -- "$temp" && pwd -P) || exit 2
if command -v cygpath > /dev/null; then root=$(cygpath -am "$root") || exit 2; fi
temp=$root
[[ ! $keep ]] || echo "KEEP $root"
pass=0; fail=0; next=0; active=0; interrupted=0; shutdown_sent=0
trap 'interrupted=1' INT TERM HUP

finish(){
  local part=$1 pid=${pids[$1]} log=$root/$1.log status=0 elapsed good=0 bad=0 reason=
  wait "$pid" || status=$?
  # A hard-killed worker may have left children in its timeout process group.
  kill -KILL -- "-$pid" 2> /dev/null || true
  elapsed=$(( SECONDS - starts[$part] ))
  cat -- "$log"
  read -r good bad < <(awk '/^ok   / {p++} /^FAIL / {f++} END {print p+0, f+0}' "$log")
  if [[ $(cat -- "$root/$part/result" 2> /dev/null) != "$good $bad" ]] || (( status != (bad > 0) )); then
    reason=" incomplete (exit $status)"
    (( status != 124 )) || reason=" timed out after ${deadline}s"
    bad=$((bad + 1))
  fi
  summaries[$part]="PART $part ${elapsed}s pass=$good fail=$bad$reason"
  pass=$((pass + good)); fail=$((fail + bad)); active=$((active - 1))
  unset "pids[$part]"
}

while (( next < ${#selected[@]} || active )); do
  while (( ! interrupted && next < ${#selected[@]} && active < jobs )); do
    part=${selected[next++]}
    starts[$part]=$SECONDS
    timeout --kill-after=10 "$deadline" bash "$T/merge_selftest.sh" --worker "$part" "$root/$part" > "$root/$part.log" 2>&1 &
    pids[$part]=$!; active=$((active + 1))
  done
  if (( interrupted && ! shutdown_sent )); then
    for part in "${!pids[@]}"; do kill -TERM "${pids[$part]}" 2> /dev/null || true; done
    shutdown_sent=1
  fi
  for part in "${selected[@]}"; do
    [[ ${pids[$part]:-} ]] || continue
    if ! kill -0 "${pids[$part]}" 2> /dev/null; then finish "$part"; fi
  done
  (( ! interrupted || active )) || break
  (( active )) && sleep 0.2
done

for part in "${selected[@]}"; do
  if [[ ! ${summaries[$part]:-} ]]; then
    summaries[$part]="PART $part 0s pass=0 fail=1 interrupted before start"
    fail=$((fail + 1))
  fi
  printf '%s\n' "${summaries[$part]}"
done
if cleanup; then
  temp=
else
  echo "FAIL cleanup $temp"
  fail=$((fail + 1))
fi
printf 'RESULT pass=%s fail=%s\n' "$pass" "$fail"
(( fail == 0 && ! interrupted ))
