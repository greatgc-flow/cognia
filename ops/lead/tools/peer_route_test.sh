#!/usr/bin/env bash
# peer_route_test.sh: self-test of peer_route.sh, lane.conf and the lane scripts that use them. It starts no peer and touches no lane state:
# a fake peerhub on PATH serves a canned plan JSON and refuses every other call, "now" comes from ROUTE_NOW, and the scripts run as copies
# in a temp tree whose other tools are stubs that only record their arguments and profile env.
# Rerun: bash peer_route_test.sh     ROUTE_TEST_KEEP=1 keeps the temp tree; ROUTE_TEST_SUFFIX=.new tests <script>.new files before they are moved in.
T=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
SBU=$(mktemp -d) || exit 2; SB=$SBU; if command -v cygpath >/dev/null; then SB=$(cygpath -m "$SBU"); fi
[[ -n ${ROUTE_TEST_KEEP:-} ]] || trap 'rm -rf "$SBU"' EXIT
unset WAVE_PROFILE WAVE_PEER WAVE_STREAM FIX_PROFILE REV_PROFILES REV_PROFILE REV_FALLBACK FIX_BY LANE_RESUME LANE_FROM ROUTE_NOW ROUTE_CONF LANE_CONF MERGE_REPO MERGE_BRIEFS MERGE_QUEUE MERGE_NEED
SUF=${ROUTE_TEST_SUFFIX:-}; ST=$SB/ws/_pkg/tools; SBR=$SB/ws/_pkg/briefs
OWNED="lane.conf peer_route.sh peer_common.sh lane_go.sh lane_run.sh lane_resume.sh fix_round.sh cx_admit.sh merge_gate.sh"
mkdir -p "$SB/bin" "$ST" "$SBR" "$SB/ws/cognia/.worktrees/sfx"
export FAKE_PLAN=$SB/plan.json FAKE_CALLS=$SB/peerhub.calls STUB_LOG=$SB/stub.log SLOT_ROOT=$SB/slots SLOT_CONF=$ST/lane.conf; : > "$FAKE_CALLS"; : > "$STUB_LOG"
cat > "$SB/bin/peerhub" <<'EOF'
#!/usr/bin/env bash
echo "$*" >> "$FAKE_CALLS"
[[ "$*" == "diag --plan --json --brief" ]] || { echo "FAKE_PEERHUB_REFUSED $*" >&2; exit 9; }
cat "$FAKE_PLAN"
EOF
chmod +x "$SB/bin/peerhub"; export PATH="$SBU/bin:$PATH"
[[ $(command -v peerhub) == "$SBU/bin/peerhub" ]] || { echo "ABORT the fake peerhub is not first on PATH: $(command -v peerhub)"; exit 2; }
# The repository may live outside the workspace (a restored clone), so its path is rewritten on its own, and first: here it contains the other.
REAL_R={{REPOSITORY}}; REAL_W={{WORKSPACE}}
for f in $OWNED peer_slot.sh; do s=$T/$f; [[ -z $SUF || ! -f $T/$f$SUF ]] || s=$T/$f$SUF; sed "s#$REAL_R#$SB/ws/cognia#g; s#$REAL_W#$SB/ws#g" "$s" > "$ST/$f"; done
for f in wave.sh lane_ci.sh lane_review.sh lane_rereview.sh merge_after.sh fix_chain.sh; do
    printf '%s\n' '#!/usr/bin/env bash' 'echo "STUB $(basename "$0") $* | WAVE_PROFILE=${WAVE_PROFILE:-} WAVE_PEER=${WAVE_PEER:-} WAVE_STREAM=${WAVE_STREAM:-} FIX_PROFILE=${FIX_PROFILE:-} REV_PROFILES=${REV_PROFILES:-} REV_FALLBACK=${REV_FALLBACK:-}" | tee -a "$STUB_LOG"; exit 1' > "$ST/$f"
done
# The account's own window and pace line are never read here: the sandbox gets an invented lane.local.conf.
UNTIL="2027-01-02 09:00"; D=2026-12
cat > "$ST/lane.local.conf" <<EOF
CC_ONLY_UNTIL="$UNTIL"
PACE_LINE_cc="$D-25 12:00 91; $D-26 00:00 60; $D-29 22:00 10"
PEER_BASE_FILE="$SB/ws/PEER_BASE.md"
EOF
printf "Invented base rules.\n" > "$SB/ws/PEER_BASE.md"
if grep -lF -e "$REAL_R" -e "$REAL_W" -e "{{HOST_HOME}}" "$ST"/* >/dev/null; then echo "ABORT a sandbox copy still names the real workspace"; exit 2; fi
echo "block" > "$SBR/w8-WPX.block.txt"
RT=$ST/peer_route.sh
export LANE_CONF=$ST/lane.conf

pass=0; fail=0; out=
ok() { if eval "$2"; then pass=$((pass+1)); echo "PASS $1"; else fail=$((fail+1)); echo "FAIL $1 :: $2"; echo "  out: ${out:0:400}"; fi; }
has() { grep -qE -- "$1" <<< "$out"; }
# plan CC_STATE CC_LEFT CX_LEFT [CX_PACE] [AG_LEFT] [V]: the canned answer of `peerhub diag --plan --json --brief`
plan() {
    printf '{"v":"%s","pool_cols":["ref","state","left_pct","pace_pp","resets_in","resets_at","action","parent"],"pools":[["quota:cc:C-7D","%s",%s,-25.0,"4d19h","2026-12-29T13:00:00Z","use",null],["quota:cx:X-7D","ok",%s,%s,"2d05h","2026-12-26T22:08:04Z","ok",null],["quota:ag:3P-7D","ok",94.5,3.3,"6d20h","2026-12-31T13:31:17Z","ok",null],["quota:ag:G-7D","fast",%s,21.2,"2d09h","2026-12-27T02:13:47Z","rest",null]],"status":"OK"}\n' \
        "${6:-2.0}" "$1" "$2" "$3" "${4:--1.45}" "${5:-12.8}" > "$FAKE_PLAN"
}
# rs NOW "ENV ASSIGNMENTS" SEAT...: route_start under `set -euo pipefail`, as in peer_common.sh; out = its lines, rc=N and the resulting env
rs() {
    local now=$1 envs=$2; shift 2
    out=$( set -euo pipefail; export ROUTE_NOW="$now"; eval "$envs"; . "$RT"; rc=0; route_start "$@" || rc=$?
           echo "rc=$rc"; echo "ENV i=${WAVE_PROFILE:-} peer=${WAVE_PEER:-} f=${FIX_PROFILE:-} r=${REV_PROFILES:-} fb=${REV_FALLBACK:-}" ) || true
}
calls() { wc -l < "$FAKE_CALLS" | tr -d ' '; }
IN="2026-12-25 12:00"; AFTER="2027-01-05 10:00"

echo "== 1 cc-only window (real lane.conf, invented lane.local.conf)"
plan ok 95 33; rs "$IN" "" implement fix review
ok "window: mode line names the end time" 'has "^ROUTE cc-only until 2027-01-02 09:00 KST:"'
ok "window: implement, fix are cc" 'has "^rc=0" && has "ENV i=cc\.effort peer=cc f=cc\.effort "'
r=$(sed -n 's/^ENV .* r=\(.*\) fb=.*/\1/p' <<< "$out"); r1=${r%% *}; r2=${r##* }
ok "window: two different cc reviewer profiles, neither is the implementer profile ($r)" '[[ $r1 == cc.* && $r2 == cc.* && $r1 != "$r2" && $r1 != cc.effort && $r2 != cc.effort ]]'
ok "window: review fallback is cc" 'has " fb=cc\."'
rs "2027-01-02 08:59" "" implement; ok "one minute before the end: cc-only" 'has "^ROUTE cc-only" && has "i=cc\.effort"'
rs "2027-01-02 09:00" "" implement; ok "at the end time: normal, no manual step" 'has "^ROUTE normal \(cc-only window ended 2027-01-02 09:00 KST\)" && has "i=cx\.effort peer=cx"'

echo "== 2 normal mode after the window"
plan ok 95 33; rs "$AFTER" "" implement fix review
ok "normal: implement, fix are cx.effort" 'has "^rc=0" && has "ENV i=cx\.effort peer=cx f=cx\.effort "'
ok "normal: cc at 95% state ok is chosen for review (audit M1)" 'has " r=cc\.standard cx\.standard fb=cx\.effort"'
plan fast 95 33; rs "$AFTER" "" review
ok "normal: cc state fast -> cc-rest reviewers" 'has "^QUOTA_REROUTE review .*cc state fast, need ok" && has " r=cx\.effort cx\.standard "'
plan ok 14 33; rs "$AFTER" "" review
ok "normal: cc 14% -> cc-rest reviewers" 'has "cc 14% < 15%" && has " r=cx\.effort cx\.standard "'
plan ok 95 33; rs "$AFTER" 'export REV_PROFILES="cx.deepthink ag.sonnet" FIX_PROFILE=cx.deepthink REV_FALLBACK=cx.standard' fix review
ok "caller env wins" 'has "^rc=0" && has " f=cx\.deepthink r=cx\.deepthink ag\.sonnet fb=cx\.standard"'

echo "== 3 quota stops"
plan ok 95 9; rs "$AFTER" "" implement review
ok "normal: cx 9% refused before start" 'has "^QUOTA_STOP cx 9% < 10% \(implement, normal mode\)" && has "^rc=3" && has "ENV i= "'
plan ok 95 10; rs "$AFTER" "" implement; ok "normal: cx 10% allowed" 'has "^rc=0" && has "i=cx\.effort"'
plan ok 95 9; rs "$IN" "export WAVE_PROFILE=cx.effort" implement
ok "window: caller cx.effort at cx 9% rerouted to cc" 'has "^QUOTA_REROUTE implement cx\.effort -> cc\.effort \(cx 9% < 10%\)" && has "i=cc\.effort peer=cc"'
plan ok 95 33; rs "$IN" "export WAVE_PROFILE=cx.effort" implement
ok "window: caller cx.effort above its stop is kept and flagged" 'has "i=cx\.effort peer=cx" && has "WARN non-cc seat set by the caller: implement=cx\.effort"'
printf '. "%s/lane.conf"\nSEAT_REVIEW="cc.standard cx.standard|cx.effort ag.standard"\n' "$ST" > "$SB/ag.conf"
plan fast 95 33 -1.45 4; rs "$AFTER" "export ROUTE_CONF=$SB/ag.conf" review
ok "normal: ag 4% and cc resting -> stop names both" 'has "^QUOTA_STOP cc state fast, need ok; ag 4% < 5% \(review, normal mode\)" && has "^rc=3"'
plan ok 54 33; rs "2026-12-26 00:00" "" implement
ok "cc pace line: 54% at line 60 -> stop" 'has "^QUOTA_STOP cc 54% < 55% \(pace line 60% - 5\)" && has "^rc=3"'
plan ok 55 33; rs "2026-12-26 00:00" "" implement; ok "cc pace line: 55% at line 60 -> allowed" 'has "^rc=0" && has "i=cc\.effort"'
plan ok 70 33; rs "2026-12-25 18:00" "" implement; ok "cc pace line is linear between points (75.5 at 18:00)" 'has "^QUOTA_STOP cc 70% < 70\.5% \(pace line 75\.5% - 5\)"'
plan ok 71 33; rs "2026-12-25 18:00" "" implement; ok "cc pace line: 71% at 18:00 -> allowed" 'has "^rc=0"'
plan fast 6 33; rs "2026-12-30 10:00" "" implement review; ok "window after the last line point: line holds 10, cc 6% allowed, state not asked" 'has "^rc=0" && has "i=cc\.effort"'
printf '. %s/lane.conf\nPACE_LINE_cc=""\n' "$ST" > "$SB/noline.conf"
plan ok 6 33; rs "2026-12-26 00:00" "export ROUTE_CONF=$SB/noline.conf" implement; ok "empty pace line: no cc check" 'has "^rc=0" && has "i=cc\.effort"'

echo "== 4 plan JSON is read by column name; a bad JSON stops"
plan ok 95 9; jq -c '.pool_cols as $c | ["action","ref","left_pct","state","pace_pp"] as $n | .pools |= map(. as $row | $n | map(. as $k | $row[$c | index($k)])) | .pool_cols = $n' "$FAKE_PLAN" > "$SB/p2.json"; cp "$SB/p2.json" "$FAKE_PLAN"
rs "$AFTER" "" review; ok "columns in another order: cx 9% still found" 'has "^QUOTA_STOP cx 9% < 10%"'
rs "$IN" "" implement review; ok "columns in another order: cc 95% ok still found" 'has "^rc=0" && has " r=cc\.deepthink cc\.standard "'
plan ok 95 33 -1.45 12.8 3.0; rs "$IN" "" implement; ok "v 3.0 -> POOLS_UNREADABLE, nothing set" 'has "^POOLS_UNREADABLE .*v is 3\.0" && has "^rc=3" && has "ENV i= " && ! has "^ROUTE "'
plan ok 95 33; sed -i 's/"left_pct"/"left"/' "$FAKE_PLAN"; rs "$IN" "" implement; ok "no left_pct column -> POOLS_UNREADABLE" 'has "^POOLS_UNREADABLE .*pool_cols has no left_pct" && has "^rc=3"'
rm -f "$FAKE_PLAN"; rs "$IN" "" implement; ok "peerhub fails -> POOLS_UNREADABLE" 'has "^POOLS_UNREADABLE peerhub diag --plan --json --brief failed" && has "^rc=3"'
plan ok 95 33; sed -i 's/quota:cx:X-7D/quota:cx:X-1D/' "$FAKE_PLAN"; rs "$AFTER" "" implement; ok "no row for a pool that has a stop -> POOLS_UNREADABLE" 'has "^POOLS_UNREADABLE no percent left for cx X-7D" && has "^rc=3"'

echo "== 5 defaults by date (peer_common.sh) and the cx pace"
plan ok 95 33; n0=$(calls)
out=$( set -euo pipefail; export ROUTE_NOW="$IN"; . "$RT"; route_defaults; echo "ENV i=$WAVE_PROFILE peer=$WAVE_PEER f=$FIX_PROFILE r=$REV_PROFILES fb=$REV_FALLBACK" ) || true
ok "route_defaults in the window: cc seats, no peerhub call" 'has "^ENV i=cc\.effort peer=cc f=cc\.effort r=cc\.deepthink cc\.standard fb=cc\.effort" && [[ $(calls) == "$n0" ]]'
out=$( set -euo pipefail; export ROUTE_NOW="$AFTER" FIX_PROFILE=cx.deepthink; . "$RT"; route_defaults; echo "ENV i=$WAVE_PROFILE f=$FIX_PROFILE r=$REV_PROFILES fb=$REV_FALLBACK" ) || true
ok "route_defaults after the window: normal values, caller value kept" 'has "^ENV i=cx\.effort f=cx\.deepthink r=cc\.standard cx\.standard fb=cx\.effort"'
printf '. %s/lane.conf\nCX_PACE_CAP=15\n' "$ST" > "$SB/cap.conf"
plan ok 95 33 12.3; out=$( export ROUTE_CONF=$SB/cap.conf; . "$RT"; rc=0; v=$(route_cx_pace) || rc=$?; echo "v=$v rc=$rc" ); ok "cx pace 12.3 <= cap 15" 'has "^v=12\.30 rc=0"'
plan ok 95 33 20; out=$( export ROUTE_CONF=$SB/cap.conf; . "$RT"; rc=0; v=$(route_cx_pace) || rc=$?; echo "v=$v rc=$rc" ); ok "cx pace 20 > cap 15" 'has "^v=20\.00 rc=1"'
plan ok 95 33 null; out=$( export ROUTE_CONF=$SB/cap.conf; . "$RT"; rc=0; v=$(route_cx_pace) || rc=$?; echo "v=$v rc=$rc" ); ok "cx pace unknown -> unreadable, not a pass" 'has "POOLS_UNREADABLE no pace for cx X-7D" && has "rc=3"'

printf '. "%s/lane.conf"\nROUTE_TZ=UTC0\nPOOL_cx=""\nCX_FALLBACK_POOL=TEST-7D\nCX_PACE_CAP=15\n' "$ST" > "$SB/custom.conf"
plan ok 95 33 12.3
sed -i 's/quota:cx:X-7D/quota:cx:TEST-7D/' "$FAKE_PLAN"
out=$( export ROUTE_CONF=$SB/custom.conf ROUTE_NOW=$IN; . "$RT"; route_start review; route_cx_pace )
ok "configured zone appears in the routing line and the cx fallback selects a configured pool" 'has "^ROUTE cc-only .* UTC:" && has "^12\.30$"'
for setting in 'ROUTE_TZ=bad-zone' 'MIN_LEFT_cx=101' 'PACE_SLACK_cc=1.2.3' 'CX_PACE_CAP=bad' 'CX_FALLBACK_POOL=""' 'SEAT_REVIEW="unknown.bad"'; do
    printf '. "%s/lane.conf"\n%s\n' "$ST" "$setting" > "$SB/bad.conf"
    n0=$(calls); rs "$AFTER" "export ROUTE_CONF=$SB/bad.conf" review
    ok "malformed $setting stops before pool reads" 'has "^ROUTE_CONF_BAD " && has "^rc=2" && [[ $(calls) == "$n0" ]]'
done
plan ok 95 9
printf '. "%s/lane.conf"\n%s\n' "$ST" 'SEAT_REVIEW="cc.standard cx.standard|cc.effort|cc.effort cc.effort|cc.standard cc.effort"' > "$SB/seats.conf"
rs "$AFTER" "export ROUTE_CONF=$SB/seats.conf ROUTE_SEATS=2" review
ok "two seats: a short and a double alternative are skipped for the next real pair" 'has "^rc=0" && has " r=cc\.standard cc\.effort fb="'
rs "$AFTER" "export ROUTE_CONF=$SB/seats.conf ROUTE_SEATS=1" review
ok "one seat: quota is needed for the first profile only" 'has "^rc=0" && has " r=cc\.standard fb="'

echo "== 6 the scripts themselves (sandbox copies, stub tools)"
plan ok 95 9; : > "$STUB_LOG"; out=$(ROUTE_NOW="$AFTER" bash "$ST/lane_go.sh" WPX sfx cx.effort 2 tests/x.py "msg" 2>&1; echo "rc=$?")
ok "lane_go normal, cx 9%: QUOTA_STOP before LANE_START, nothing started" 'has "^QUOTA_STOP cx 9% < 10%" && has "^rc=3" && ! has "LANE_START" && [[ ! -s $STUB_LOG && ! -e $SBR/lane-go.sfx.start ]]'
plan ok 95 33; : > "$STUB_LOG"; out=$(ROUTE_NOW="$IN" bash "$ST/lane_go.sh" WPX sfx auto 2 tests/x.py "msg" 2>&1; echo "rc=$?"; cat "$STUB_LOG"; cat "$SBR/w8-sfx.run.log")
ok "lane_go window, profile auto: mode line, cc lane, no cx gate" 'has "^ROUTE cc-only until 2027-01-02 09:00 KST:" && has "^LANE_START WPX sfx cc\.effort R=2" && ! has "CX_OK|CX_ADMIT"'
ok "lane_go window: wave.sh gets cc implementer, cc peer, cc stream, two cc reviewers" 'has "^STUB wave\.sh w8 dispatch WPX sfx \| WAVE_PROFILE=cc\.effort WAVE_PEER=cc WAVE_STREAM=w8-sfx-cc-[0-9]+ .* REV_PROFILES=cc\.deepthink cc\.standard REV_FALLBACK=cc\.effort"'
plan ok 95 33; : > "$STUB_LOG"; out=$(ROUTE_NOW="$AFTER" bash "$ST/lane_go.sh" WPX sfx cx.effort 2 tests/x.py "msg" 2>&1; echo "rc=$?"; cat "$STUB_LOG"; cat "$SBR/w8-sfx.run.log")
ok "lane_go normal, cx.effort: cx gate and cx admission run, cc+cx reviewers" 'has "^ROUTE normal" && has "^CX_OK pace=-1\.45" && has "^CX_ADMIT pace=-1\.45" && has "^STUB wave\.sh .* WAVE_PROFILE=cx\.effort WAVE_PEER=cx .* REV_PROFILES=cc\.standard cx\.standard REV_FALLBACK=cx\.effort"'
plan ok 95 33; : > "$STUB_LOG"; out=$(ROUTE_NOW="$IN" bash "$ST/lane_run.sh" sfx2 WPX tests/x.py "msg" 2>&1; echo "rc=$?")
ok "lane_run alone in the window: cc seats and stream without any caller env" 'has "^ROUTE cc-only" && has "^STUB wave\.sh w8 dispatch WPX sfx2 \| WAVE_PROFILE=cc\.effort WAVE_PEER=cc WAVE_STREAM=w8-sfx2-cc " && has "^P1_FAIL" && ! has "CX_ADMIT"'
plan ok 95 33; : > "$STUB_LOG"; out=$(ROUTE_NOW="$IN" bash "$ST/fix_round.sh" sfx WPX fix1 tests/x.py "msg" 2>&1; echo "rc=$?"; cat "$SBR/w8-sfx.fix1.run.log")
ok "fix_round window: cc fixer, two cc reviewers" 'has "^ROUTE cc-only until 2027-01-02 09:00 KST: fix=cc\.effort review=cc\.deepthink,cc\.standard" && has "^STUB fix_chain\.sh .* FIX_PROFILE=cc\.effort REV_PROFILES=cc\.deepthink cc\.standard REV_FALLBACK=cc\.effort" && has "^FIX_ROUND_DONE sfx fix1" && has "^REVIEW_STOP sfx fix1 exit=1" && ! has "^MERGE_START"'
plan ok 95 9; : > "$STUB_LOG"; rm -f "$SBR"/w8-sfx.fix2.md; out=$(ROUTE_NOW="$AFTER" bash "$ST/fix_round.sh" sfx WPX fix2 tests/x.py "msg" 2>&1; echo "rc=$?")
ok "fix_round normal, cx 9%: QUOTA_STOP before the brief and the fixer" 'has "^QUOTA_STOP cx 9% < 10% \(fix, normal mode\)" && has "^rc=3" && [[ ! -s $STUB_LOG && ! -e $SBR/w8-sfx.fix2.md ]]'
n0=$(calls); out=$(WAVE_PROFILE=cc.effort bash "$ST/cx_admit.sh" sfx 2>&1; echo "rc=$?")
ok "cx_admit passes a cc implementer at once, no pool read" 'has "^CX_ADMIT skip cc\.effort" && has "^rc=0" && [[ $(calls) == "$n0" ]]'
ok "the fake peerhub saw only plan reads ($(calls) calls)" '! grep -qv "^diag --plan --json --brief$" "$FAKE_CALLS"'

echo "== 6b a lane held by the cx pace cap says so once and ends after CX_WAIT_MAX"
printf '. "%s/lane.conf"\nCX_PACE_CAP=15\nCX_WAIT_MAX=2\n' "$ST" > "$SB/wait.conf"
held='pace=20\.00.*CX_PACE_CAP=15'
plan ok 95 33 20; : > "$STUB_LOG"; out=$(ROUTE_CONF=$SB/wait.conf WAVE_PROFILE=cx.effort timeout 30 bash "$ST/cx_admit.sh" sfx 2>&1; echo "rc=$?")
ok "cx_admit over the cap: one start line with reason, figure, cap and the lead's options, then its own exit code" '[[ $(grep -c "^CX_ADMIT_WAIT" <<< "$out") == 1 ]] && has "^CX_ADMIT_WAIT sfx: .*$held.*Lead:" && has "^CX_WAIT_TIMEOUT sfx: .*$held" && has "^rc=7"'
out=$(ROUTE_CONF=$SB/wait.conf ROUTE_NOW="$AFTER" timeout 30 bash "$ST/lane_go.sh" WPX sfx cx.effort 2 tests/x.py "msg" 2>&1; echo "rc=$?")
ok "lane_go over the cap: the same, nothing started" '[[ $(grep -c "^CX_WAIT " <<< "$out") == 1 ]] && has "^CX_WAIT sfx: .*$held.*Lead:" && has "^CX_WAIT_TIMEOUT sfx:" && has "^rc=7" && ! has "LANE_START" && [[ ! -s $STUB_LOG ]]'
printf '. "%s/lane.conf"\nCX_WAIT_MAX=soon\n' "$ST" > "$SB/bad.conf"; rs "$AFTER" "export ROUTE_CONF=$SB/bad.conf" review
ok "malformed CX_WAIT_MAX stops" 'has "^ROUTE_CONF_BAD CX_WAIT_MAX" && has "^rc=2"'
plan ok 95 33

cat > "$ST/lane_run.sh" <<'EOF'
#!/usr/bin/env bash
# Simulate a reviewer which wrote a reply then failed its postflight check.
printf 'VERDICT: approve\nSCORE: 100/100\n' > "${SYNTHETIC_BRIEFS:?}/rev-$1.astra1.out.md"
exit 7
EOF
export SYNTHETIC_BRIEFS=$SBR
plan ok 95 33; : > "$STUB_LOG"
out=$(ROUTE_NOW="$IN" bash "$ST/lane_go.sh" WPX sfx auto 1 tests/x.py "msg" 2>&1; echo "rc=$?"; cat "$STUB_LOG")
ok "lane_go stops on a nonzero review even after an approval-looking reply" 'has "^REVIEW_STOP sfx exit=7" && has "^rc=7" && ! has "MERGE_START|STUB merge_after"'

echo "== 7 lane.conf data and syntax"
CONF=$T/lane.conf; [[ -z $SUF || ! -f $CONF$SUF ]] || CONF=$CONF$SUF
ok "lane.conf itself holds no window and no pace line: they are account data" '[[ $(grep -cE "^(CC_ONLY_UNTIL|PACE_LINE_[a-z]+)=\"\"$" "$CONF") == 2 ]] && ! grep -qE "^(CC_ONLY_UNTIL|PACE_LINE_[a-z]+)=\"?[0-9]" "$CONF"'
rm "$ST/lane.local.conf"; plan ok 95 33; rs "$IN" "" implement; ok "without lane.local.conf (a restored clone): normal mode" 'has "^ROUTE normal:" && has "^rc=0" && has "i=cx\.effort"'
out=$( . "$RT"; route_value PEER_BASE_FILE )
ok "without lane.local.conf (a restored clone): shared peer base is readable" '[[ -s $out && $out -ef "$SB/ws/PEER_BASE.md" ]]'
ok "lane.conf COMMIT_TRAILER names a Claude model" 'grep -qE "^COMMIT_TRAILER=.*Claude [A-Z][a-z]+ [0-9.]+ <" "$T/lane.conf"'
for f in $OWNED peer_route_test.sh; do s=$T/$f; [[ -z $SUF || ! -f $T/$f$SUF ]] || s=$T/$f$SUF; out=$(bash -n "$s" 2>&1); ok "bash -n $f${SUF:+ ($(basename "$s"))}" '[[ -z $out ]]'; done
echo "RESULT pass=$pass fail=$fail"
(( fail == 0 ))
