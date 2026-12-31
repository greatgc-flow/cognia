#!/usr/bin/env bash
# REV_SCOPE_NOTE (env, optional): lead scope decision added to the re-review ask.
# fix_round.sh suffix WP fixN testpath "commit msg" [R]: generic fix round (replaces per-wave *_fixN.sh copies, 2026-12-21 flow audit).
# Auto-drafts w8-<suffix>.<fixN>.md from the current reviews unless a lead brief exists; fixer and reviewers come from lane.conf through peer_route.sh (caller env FIX_PROFILE / REV_PROFILES is tried first); waits for cx pace <= lane.conf CX_PACE_CAP when the fixer is cx; fix_chain on FIX_PROFILE; merges on fresh R approvals.
T={{PACKAGE}}/tools; B={{PACKAGE}}/briefs; R={{REPOSITORY}}
S=$1; WP=$2; G=$3; TP=$4; MSG=$5; N=${6:-2}; W=$R/.worktrees/$S
export WIP_MAX=99 LANE_FULL=${LANE_FULL:-0} REV_COUNT=$N
# One ROUTE line says which mode applies and until when; a seat below its quota stop is rerouted or ends the round here with QUOTA_STOP. FIX_BY=lead starts no fixer.
source "$T/merge_gate.sh" || exit 2
source "$T/peer_route.sh"
if [[ ${FIX_BY:-} == lead ]]; then route_start review; else route_start fix review; fi || exit 3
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
# The cx pace gate holds cx fixers only (2026-12-22, as in lane_go.sh).
if [[ ${FIX_BY:-} != lead && $FIX_PROFILE == cx.* ]]; then route_cx_wait 300 "$S" || exit $?; fi
t0=$B/$S.$G.start; touch "$t0" || exit 1
rc=0
if [[ ${FIX_BY:-} == lead ]]; then  # the lead already fixed the worktree: commit it, then CI and re-review
  while ps -ef | grep -qE "[l]ane_(review|ci|reci)\.sh"; do echo "FIX_WAIT $S: waiting for active checks and reviews to finish before committing"; sleep 15; done
  git -C $W add -A -- src tests README.md && git -C $W commit -q -m "$MSG

$COMMIT_TRAILER" || { echo "COMMIT_FAIL $S"; exit 1; }
  bash $T/lane_rereview.sh "$S" "$G" "$N" "Re-review: the $G delta and closure of the findings in rev-$S.$G.prior*.md per $brief; classify anything else as new behavior; block only on realistic paths.${REV_SCOPE_NOTE:+ $REV_SCOPE_NOTE}" > "$B/w8-$S.$G.run.log" 2>&1 || rc=$?
else
bash $T/fix_chain.sh "$S" "$G" "$N" "$TP" "$MSG" "Re-review: the $G delta and closure of the findings in rev-$S.$G.prior*.md per $brief; classify anything else as new behavior; block only on realistic paths.${REV_SCOPE_NOTE:+ $REV_SCOPE_NOTE}" > "$B/w8-$S.$G.run.log" 2>&1 || rc=$?
fi
echo "$S $G: $(tail -n1 $B/w8-$S.$G.run.log)"
if (( rc != 0 )); then
  echo "REVIEW_STOP $S $G exit=$rc: resolve the failure in $B/w8-$S.$G.run.log and rerun"
elif mg_fresh_gate "$S" "$t0"; then
  sha=$(mg_short "$MG_SHA"); echo "MERGE_START $S $sha"
  bash "$T/merge_after.sh" merge_lane "$S" "$WP $S: $(git -C "$W" log -1 --format=%s) ($G, R=$MG_NEED approve on $sha)" 2>&1 | tee "$B/$S.merge.run.log"
  rc=${PIPESTATUS[0]}
else
  echo "$MG_LINE"; rc=1
fi
echo "FIX_ROUND_DONE $S $G"
exit "$rc"
