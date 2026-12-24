#!/usr/bin/env bash
# hand_lane.sh SUFFIX TAG R "paths" "commit subject" "merge title": for a worktree the lead edited by hand (contracts, docs).
# Commits the paths in a gap, asks R reviewers (briefs/rev-SUFFIX-TAG-r1.md, -r2.md), merges when all approve.
# A clean worktree (all committed already) is reviewed and merged as it is; paths and subject are then unused.
. "$(dirname "${BASH_SOURCE[0]}")/lane.conf"
{ P=D:/Engram2/workspace/_pkg; B=$P/briefs; s=$1 tag=$2 n=$3 paths=$4; W=D:/Engram2/workspace/cognia/.worktrees/$s; prof=(${REV_PROFILES:-cc.effort cc.standard})
for ((k=1;k<=n;k++)); do [[ -s $B/rev-$s-$tag-r$k.md ]] || { echo "NO_BRIEF rev-$s-$tag-r$k.md"; exit 2; }; done
while ps -ef | grep -qE "[l]ane_(review|ci|reci|rereview)\.sh"; do sleep 10; done
[[ -z $(git -C $W status --porcelain) ]] || { git -C $W add -A -- $paths && git -C $W commit -q -m "$5

$COMMIT_TRAILER"; } || { echo COMMIT_FAIL; exit 1; }
git -C $W show --stat --oneline HEAD | tail -n 2; git -C $W diff HEAD~1 HEAD > $B/$s.$tag.diff; git -C $W diff $(git -C $W merge-base dev HEAD) HEAD > $B/$s.diff
for ((k=1;k<=n;k++)); do ASK_DIRS="$W ${ASK_DIRS:-}" bash $P/tools/ask_doc.sh rev-$s-$tag-r$k $P/tmp/rev/$s-$tag-r$k ${prof[k-1]} ${REV_FALLBACK:-cc.standard} & done; wait
ok=0; for ((k=1;k<=n;k++)); do grep -h -m1 "^VERDICT" $B/rev-$s-$tag-r$k.*.out.md; grep -q -m1 "^VERDICT approve" $B/rev-$s-$tag-r$k.*.out.md 2>/dev/null && ((++ok)); done
((ok == n)) || { echo "NOT_APPROVED $s"; exit 1; }
bash $P/tools/merge_after.sh merge_lane $s "$6" 2>&1 | tee $B/$s.merge.run.log | tail -n 2
exit; }
