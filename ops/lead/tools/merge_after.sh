#!/usr/bin/env bash
# merge_after.sh PREV_PATTERN suffix "title": wait until no process matches PREV_PATTERN, then join the merge train (merge_lane.sh) and remove the worktree.
# PREV_PATTERN "merge_lane" (the usual value) means no wait: waiting lanes share one full suite.
T=D:/Engram2/workspace/_pkg/tools; R=D:/Engram2/workspace/cognia; P=$1; S=$2; TI=$3
[[ $P == merge_lane ]] || while ps -ef | grep -aqE "[b]ash [^ ]*($P)"; do sleep 30; done
# Optional lane gate: briefs/SUFFIX.gate.sh must exit 0 before the lane may join the train.
G=D:/Engram2/workspace/_pkg/briefs/$S.gate.sh; if [[ -s $G ]] && ! bash "$G"; then echo "GATE_STOP $S"; echo "WT_KEPT $S"; exit 1; fi
out=$(bash $T/merge_lane.sh "$S" "$TI"); echo "$out"
# 2026-12-21: keep the worktree as evidence unless the merge was pushed (FULL_FAIL/conflict keep it).
grep -q "^MERGED_PUSHED $S " <<< "$out" || { echo "WT_KEPT $S"; exit 1; }
git -C $R/.worktrees/$S status --short | head -3; git -C $R worktree remove $R/.worktrees/$S && echo WT_REMOVED
