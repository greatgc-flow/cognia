#!/usr/bin/env bash
{  # bash reads a running script piece by piece: the braces load it whole, so an edit cannot break a running lane
# lane_go.sh WP suffix profile R(1|2) testpath "commit msg": one ready block (_pkg/briefs/w8-WP.block.txt) -> admission wait -> lane_run (p1, p2, CI, review) -> merge on fresh approvals from all R reviewers.
# LANE_FROM=p2 (with LANE_RESUME=1): reuse the red log on disk (a test defect was fixed since; name it in WAVE_P2_NOTE).
# LANE_FROM=green (with LANE_RESUME=1): phase 2 is done too; continue with the host green run.
# LANE_RESUME=1: worktree and phase 1 exist (e.g. after PEER_BLOCKED); fast-forwards the lane to dev, then restarts at p2.
# Reviewers and pace caps come from lane.conf; caller env REV_PROFILES wins.
T=D:/Engram2/workspace/_pkg/tools; B=D:/Engram2/workspace/_pkg/briefs; R=D:/Engram2/workspace/cognia; export WIP_MAX=${WIP_MAX:-99} LANE_FULL=${LANE_FULL:-0}
(( $# == 6 )) || { echo "usage: lane_go.sh WP suffix profile R testpath msg"; exit 2; }
W=$1; S=$2; PROF=$3; N=$4; TP=$5; MSG=$6
[[ -s $B/w8-$W.block.txt && $N =~ ^[12]$ && $TP == tests/* ]] || { echo "BAD_LANE $W $S $N $TP"; exit 2; }
pool() { peerhub diag --plan 2>/dev/null | awk -v p="$1" '$1==substr(p,1,2) && $2==substr(p,4){print}'; }
# The cx pace gate holds cx implementers only (2026-12-22: cc lanes do not spend X-7D).
source $T/lane.conf
[[ $PROF == cx.* ]] && while :; do v=$(pool "cx X-7D" | awk '{gsub(/\+/,"",$5); print $5}'); source $T/lane.conf
  [[ -n $v ]] && awk -v v="$v" -v c="$CX_PACE_CAP" 'BEGIN{exit !(v<=c)}' && break; echo "CX_WAIT pace=$v $(date +%H:%M)"; sleep 900; done; echo "CX_OK pace=$v"
if [[ -z ${REV_PROFILES:-} ]]; then
  # Select cc reviewers only when the weekly pool is healthy and meets the minimum remaining allowance.
  if pool "cc C-7D" | awk '{l=$4; sub(/%/,"",l); exit !($NF=="ok" && l+0>=15)}'; then REV_PROFILES="cc.standard cx.standard"; else REV_PROFILES=${REV_PROFILES_CC_REST:-cx.effort cx.deepthink}; fi
fi; export REV_PROFILES; echo "REV_PROFILES=$REV_PROFILES"
run() { local p=$1 s=$2 wp=$3 tp=$4 msg=$5 first=lane_run.sh; [[ -z ${LANE_RESUME:-} ]] || first=lane_resume.sh
  WAVE_PROFILE=$p bash $T/$first "$s" "$wp" "$tp" "$msg" > $B/w8-$s.run.log 2>&1
  local i W=$R/.worktrees/$s
  for i in 1 2 3 4 5; do  # dev moved between p1 and p2 (NZ merges): ff lane, rewrite dispatch base, resume from p2
    grep -aq "Stale phase 1" $B/w8-$s.run.log || break
    while ps -ef | grep -qE "[b]ash [A-Za-z]:/[^ ]*(lane_review|merge_lane)\.sh"; do sleep 30; done
    git -C $W merge --ff-only -q dev || break
    sed -i "1s/.*/Dispatch base $(git -C $W rev-parse HEAD)/" $B/w8-$s.md
    echo "RESUME_P2 $i" >> $B/w8-$s.run.log
    WAVE_PROFILE=$p bash $T/lane_resume.sh "$s" "$wp" "$tp" "$msg" > $B/w8-$s.run.log.tmp 2>&1; cat $B/w8-$s.run.log.tmp >> $B/w8-$s.run.log
    grep -aq "Stale phase 1" $B/w8-$s.run.log.tmp || { sed -i "s/Stale phase 1/Stale phase 1 (resolved)/" $B/w8-$s.run.log; break; }
  done
  if grep -aqE "Dev changed|Stale base" $B/w8-$s.run.log && ! grep -aq "${s}_REVIEW_DONE\|REVIEW_DONE" $B/w8-$s.run.log; then
    echo "RESUME_REREVIEW $s" >> $B/w8-$s.run.log
    bash $T/lane_rereview.sh "$s" rr1 ${REV_COUNT:-2} "Full review against dev." >> $B/w8-$s.run.log 2>&1
  fi; echo "$s: $(tail -n1 $B/w8-$s.run.log)"; }
if [[ -n ${LANE_RESUME:-} ]]; then git -C $R/.worktrees/$S merge --ff-only -q dev && sed -i "1s/.*/Dispatch base $(git -C $R/.worktrees/$S rev-parse HEAD)/" $B/w8-$S.md || { echo "RESUME_FF_FAIL $S"; echo "LANE_GO_DONE $S"; exit 1; }
  # wave.sh refuses to overwrite p2 evidence: keep the stopped attempt under a timestamp.
  k=$(date +%m%d%H%M%S); [[ ${LANE_FROM:-} == green ]] || for f in $B/w8-$S.p2.*; do [[ -e $f ]] && mv "$f" "${f/.p2./.p2-$k.}"; done; fi
t0=$B/lane-go.$S.start; touch "$t0"; echo "LANE_START $W $S $PROF R=$N"
REV_COUNT=$N WAVE_STREAM=w8-$S-${PROF%%.*}-$(date +%H%M) WAVE_PEER=${PROF%%.*} run "$PROF" "$S" "$W" "$TP" "$MSG"
ok=1; for ((k=1; k<=N; k++)); do f=$B/rev-$S.astra$k.out.md; grep -m1 -q "^VERDICT approve" "$f" 2>/dev/null && [[ $f -nt $t0 ]] || ok=0; done
if ((ok)); then sha=$(git -C $R/.worktrees/$S rev-parse --short HEAD); echo "MERGE_START $S $sha"
  bash $T/merge_after.sh "merge_lane" "$S" "$W $S: $(git -C $R/.worktrees/$S log -1 --format=%s) (R=$N approve on $sha); owner grant 2026-12-13 dev merge" > $B/$S.merge.run.log 2>&1; tail -n 2 $B/$S.merge.run.log
else echo "NOT_APPROVED $S: $(grep -h -m1 '^VERDICT' $B/rev-$S.astra*.out.md 2>/dev/null | tr '\n' ' ')"; fi
echo "LANE_GO_DONE $S"
exit; }
