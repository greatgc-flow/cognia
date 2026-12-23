#!/usr/bin/env bash
# REV_SCOPE_NOTE (env, optional): lead scope decision added to the re-review ask.
# fix_round.sh suffix WP fixN testpath "commit msg" [R]: generic fix round (replaces per-wave *_fixN.sh copies, 2026-12-21 flow audit).
# Auto-drafts w8-<suffix>.<fixN>.md from the current reviews unless a lead brief exists; waits for cx pace <= lane.conf CX_PACE_CAP; fix_chain on FIX_PROFILE; merges on fresh R approvals.
T=D:/Engram2/workspace/_pkg/tools; B=D:/Engram2/workspace/_pkg/briefs; R=D:/Engram2/workspace/cognia
S=$1; WP=$2; G=$3; TP=$4; MSG=$5; N=${6:-2}; W=$R/.worktrees/$S
export WIP_MAX=99 LANE_FULL=${LANE_FULL:-0} FIX_PROFILE=${FIX_PROFILE:-cx.effort} REV_COUNT=$N
[[ -d $W ]] || { echo "NO_WORKTREE $S"; exit 1; }
for k in $(seq 1 $N); do [[ -s $B/rev-$S.astra$k.out.md ]] && cp $B/rev-$S.astra$k.out.md $B/rev-$S.$G.prior$k.md; done
brief=$B/w8-$S.$G.md
if [[ ! -s $brief ]]; then
  { echo "$WP $G on lane/$S (worktree $W, committed tip $(git -C $W rev-parse --short HEAD)). Reviews to close: $(ls $B/rev-$S.$G.prior*.md | tr '\n' ' ')"
    echo "Close every blocking finding that is reachable on a realistic path, each with a red test first (named after the oracle it protects), then self-check every oracle in the lane block w8-$WP.block.txt."
    echo "A finding that needs an exotic race, a hostile local admin or other unrealistic setup is NOT fixed: list it under 'Follow-ups' in VERDICT.md with one line of reason (owner rule: no edge-case hardening)."
    echo "Prefer the general fix (one code path, data-driven) over per-case branches; keep the diff minimal and inside the lane's Owned paths."; } > $brief
  echo "BRIEF_AUTO $brief"
fi
cxpace() { peerhub diag --plan 2>/dev/null | awk '/^cx X-7D/{gsub(/\+/,"",$5); print $5}'; }
# The cx pace gate holds cx implementers only; caller env REV_PROFILES wins (2026-12-22, as in lane_go.sh).
source $T/lane.conf; [[ ${FIX_BY:-} != lead && $FIX_PROFILE == cx.* ]] && while :; do source $T/lane.conf; v=$(cxpace); [[ -n $v ]] && awk -v v="$v" -v c="$CX_PACE_CAP" 'BEGIN{exit !(v<=c)}' && break; echo "CX_WAIT pace=$v $(date +%H:%M)"; sleep 300; done
if [[ -n ${REV_PROFILES:-} ]]; then export REV_PROFILES; elif [[ $(peerhub diag --plan 2>/dev/null | awk '/^cc C-7D/{print $NF}') == ok ]]; then export REV_PROFILES="cc.standard cx.standard"; else export REV_PROFILES="cx.effort cx.deepthink"; fi
t0=$B/$S.$G.start; touch $t0
if [[ ${FIX_BY:-} == lead ]]; then  # the lead already fixed the worktree: commit it, then CI and re-review
  while ps -ef | grep -qE "[l]ane_(review|ci|reci)\.sh"; do sleep 15; done
  git -C $W add -A -- src tests README.md && git -C $W commit -q -m "$MSG

$COMMIT_TRAILER" || { echo "COMMIT_FAIL $S"; exit 1; }
  bash $T/lane_rereview.sh "$S" "$G" "$N" "Re-review: the $G delta and closure of the findings in rev-$S.$G.prior*.md per $brief; classify anything else as new behavior; block only on realistic paths." > $B/w8-$S.$G.run.log 2>&1
else
bash $T/fix_chain.sh "$S" "$G" "$N" "$TP" "$MSG" "Re-review: the $G delta and closure of the findings in rev-$S.$G.prior*.md per $brief; classify anything else as new behavior; block only on realistic paths.${REV_SCOPE_NOTE:+ $REV_SCOPE_NOTE}" > $B/w8-$S.$G.run.log 2>&1
fi
echo "$S $G: $(tail -n1 $B/w8-$S.$G.run.log)"
ok=1; for k in $(seq 1 $N); do x=$B/rev-$S.astra$k.out.md; grep -m1 -q "^VERDICT approve" $x 2>/dev/null && [[ $x -nt $t0 ]] || ok=0; done
if ((ok)); then sha=$(git -C $W rev-parse --short HEAD); echo "MERGE_START $S $sha"
  bash $T/merge_after.sh "merge_lane" "$S" "$WP $S: $(git -C $W log -1 --format=%s) ($G; R=$N approve on $sha); owner grant 2026-12-13 dev merge" > $B/$S.merge.run.log 2>&1; tail -n 2 $B/$S.merge.run.log
else echo "NOT_APPROVED $S $G: $(grep -h -m1 '^VERDICT' $B/rev-$S.astra*.out.md 2>/dev/null | tr '\n' ' ')"; fi
echo "FIX_ROUND_DONE $S $G"
