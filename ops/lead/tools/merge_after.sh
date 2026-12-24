#!/usr/bin/env bash
# merge_after.sh PREV_PATTERN suffix "title": wait until no process matches PREV_PATTERN, then join the merge train (merge_lane.sh) and remove the worktree.
# PREV_PATTERN "merge_lane" (the usual value) means no wait: waiting lanes share one full suite.
# The lines of merge_lane.sh are passed on as they come, so a log of this script shows what the lane waits for.
. "$(dirname -- "${BASH_SOURCE[0]}")/merge_gate.sh" || exit 2
T=$MG_T; R=$MG_R; P=$1; S=$2; TI=$3
next=0; [[ $P == merge_lane ]] || while ps -ef | grep -aqE "[b]ash [^ ]*($P)"; do
  if (( SECONDS >= next )); then echo "PREV_WAIT $S until no process matches ($P); now: $(ps -ef | grep -aoE "[b]ash [^ ]*($P)[^ ]*( [A-Za-z0-9._-]+)?" | sort -u | head -n 3 | tr '\n' ';')"; next=$((SECONDS + MERGE_STATUS_INTERVAL)); fi
  sleep 30
done
# Optional lane gate: briefs/SUFFIX.gate.sh must exit 0 before the lane may join the train.
G=$MG_B/$S.gate.sh; if [[ -s $G ]] && ! bash "$G"; then echo "GATE_STOP $S: fix the issue reported by $G and retry"; echo "WT_KEPT $S"; exit 1; fi
out=$(mktemp) || { echo "NO_TEMP $S: restore write access to the temporary directory and retry"; echo "WT_KEPT $S"; exit 1; }
trap 'rm -f "$out"' EXIT
bash "$T/merge_lane.sh" "$S" "$TI" | tee "$out"
# 2026-12-21: keep the worktree as evidence unless the merge was pushed (FULL_FAIL/conflict keep it).
grep -q "^MERGED_PUSHED $S " "$out" || { echo "WT_KEPT $S"; echo "MERGE_RETRY $S: resolve the train result above before submitting again"; exit 1; }
git -C "$R/.worktrees/$S" status --short | head -3
git -C "$R" worktree remove "$R/.worktrees/$S" && echo WT_REMOVED || echo "WT_REMOVE_FAIL $S (merged and pushed; remove $R/.worktrees/$S by hand)"
exit 0
