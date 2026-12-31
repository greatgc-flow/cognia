#!/usr/bin/env bash
{  # bash reads a running script piece by piece: the braces load it whole, so an edit cannot break a running lane
# lane_go.sh WP suffix profile R(1|2) testpath "commit msg": one ready block (_pkg/briefs/w8-WP.block.txt) -> admission wait -> lane_run (p1, p2, CI, review) -> merge on fresh approvals from all R reviewers.
# LANE_FROM=p2 (with LANE_RESUME=1): reuse the red log on disk (a test defect was fixed since; name it in WAVE_P2_NOTE).
# LANE_FROM=green (with LANE_RESUME=1): phase 2 is done too; continue with the host green run.
# LANE_RESUME=1: worktree and phase 1 exist (e.g. after PEER_BLOCKED); fast-forwards the lane to dev, then restarts at p2.
# Seats, quota stops and pace caps come from lane.conf through peer_route.sh; the profile argument and caller env REV_PROFILES are tried first. Profile "auto" = the lane.conf implementer (or env WAVE_PROFILE).
T={{PACKAGE}}/tools; B={{PACKAGE}}/briefs; R={{REPOSITORY}}; export WIP_MAX=${WIP_MAX:-99} LANE_FULL=${LANE_FULL:-0}
(( $# == 6 )) || { echo "usage: lane_go.sh WP suffix profile R testpath msg"; exit 2; }
W=$1; S=$2; PROF=$3; N=$4; TP=$5; MSG=$6
[[ -s $B/w8-$W.block.txt && $N =~ ^[12]$ && $TP == tests/* ]] || { echo "BAD_LANE $W $S $N $TP"; exit 2; }
source "$T/merge_gate.sh" || exit 2
source "$T/peer_route.sh"
[[ $PROF == auto ]] || WAVE_PROFILE=$PROF
# One ROUTE line says which mode applies and until when; a seat below its quota stop is rerouted or ends the lane here with QUOTA_STOP.
route_start implement review || { echo "LANE_GO_DONE $S"; exit 3; }
PROF=$WAVE_PROFILE
# The cx pace gate holds cx implementers only.
if [[ $PROF == cx.* ]]; then
  route_cx_wait 900 "$S" || { rc=$?; echo "LANE_GO_DONE $S"; exit "$rc"; }; echo "CX_OK pace=$CX_PACE"
  if [[ -z ${LANE_RESUME:-} ]]; then WAVE_PROFILE=$PROF bash "$T/cx_admit.sh" "$S" || { rc=$?; echo "LANE_GO_DONE $S"; exit "$rc"; }; export CX_ADMITTED=$S; fi
fi
echo "REV_PROFILES=$REV_PROFILES"
run() { local p=$1 s=$2 wp=$3 tp=$4 msg=$5 first=lane_run.sh; [[ -z ${LANE_RESUME:-} ]] || first=lane_resume.sh
  local i rc=0 W=$R/.worktrees/$s
  WAVE_PROFILE=$p bash $T/$first "$s" "$wp" "$tp" "$msg" > $B/w8-$s.run.log 2>&1 || rc=$?
  for i in 1 2 3 4 5; do  # dev moved between p1 and p2 (NZ merges): ff lane, rewrite dispatch base, resume from p2
    grep -aq "Stale phase 1" $B/w8-$s.run.log || break
    while ps -ef | grep -qE "[b]ash [A-Za-z]:/[^ ]*(lane_review|merge_lane)\.sh"; do echo "RESUME_WAIT $s: waiting for active reviews and the merge train to finish before rebasing"; sleep 30; done
    git -C $W merge --ff-only -q dev || break
    sed -i "1s/.*/Dispatch base $(git -C $W rev-parse HEAD)/" $B/w8-$s.md
    echo "RESUME_P2 $i" >> $B/w8-$s.run.log
    rc=0; WAVE_PROFILE=$p bash $T/lane_resume.sh "$s" "$wp" "$tp" "$msg" > $B/w8-$s.run.log.tmp 2>&1 || rc=$?
    cat $B/w8-$s.run.log.tmp >> $B/w8-$s.run.log
    grep -aq "Stale phase 1" $B/w8-$s.run.log.tmp || { sed -i "s/Stale phase 1/Stale phase 1 (resolved)/" $B/w8-$s.run.log; break; }
  done
  if grep -aqE "Dev changed|Stale base" $B/w8-$s.run.log && ! grep -aq "${s}_REVIEW_DONE\|REVIEW_DONE" $B/w8-$s.run.log; then
    echo "RESUME_REREVIEW $s" >> $B/w8-$s.run.log
    rc=0; bash $T/lane_rereview.sh "$s" rr1 ${REV_COUNT:-2} "Full review against dev." >> $B/w8-$s.run.log 2>&1 || rc=$?
  fi; echo "$s: $(tail -n1 $B/w8-$s.run.log)"; return "$rc"; }
if [[ -n ${LANE_RESUME:-} ]]; then git -C $R/.worktrees/$S merge --ff-only -q dev && sed -i "1s/.*/Dispatch base $(git -C $R/.worktrees/$S rev-parse HEAD)/" $B/w8-$S.md || { echo "RESUME_FF_FAIL $S"; echo "LANE_GO_DONE $S"; exit 1; }
  # wave.sh refuses to overwrite p2 evidence: keep the stopped attempt under a timestamp.
  k=$(date +%m%d%H%M%S); [[ ${LANE_FROM:-} == green ]] || for f in $B/w8-$S.p2.*; do [[ -e $f ]] && mv "$f" "${f/.p2./.p2-$k.}"; done; fi
t0=$B/lane-go.$S.start; touch "$t0" || exit 1
echo "LANE_START $W $S $PROF R=$N"
rc=0
REV_COUNT=$N WAVE_STREAM=w8-$S-${PROF%%.*}-$(date +%H%M) WAVE_PEER=${PROF%%.*} run "$PROF" "$S" "$W" "$TP" "$MSG" || rc=$?
if (( rc != 0 )); then
  echo "REVIEW_STOP $S exit=$rc: resolve the failure in $B/w8-$S.run.log and rerun"
elif mg_fresh_gate "$S" "$t0"; then
  sha=$(mg_short "$MG_SHA"); echo "MERGE_START $S $sha"
  bash "$T/merge_after.sh" merge_lane "$S" "$W $S: $(git -C "$R/.worktrees/$S" log -1 --format=%s) (R=$MG_NEED approve on $sha)" 2>&1 | tee "$B/$S.merge.run.log"
  rc=${PIPESTATUS[0]}
else
  echo "$MG_LINE"; rc=1
fi
echo "LANE_GO_DONE $S"
exit "$rc"; }
