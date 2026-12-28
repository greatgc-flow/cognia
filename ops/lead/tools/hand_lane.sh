#!/usr/bin/env bash
# hand_lane.sh SUFFIX TAG R "paths" "commit subject" "merge title": for a worktree the lead edited by hand (contracts, docs).
# Set HAND_BRANCH=deps/SUFFIX to review and merge a lock-only dependency branch.
# Commits the paths in a gap, asks R reviewers (briefs/rev-SUFFIX-TAG-r1.md, -r2.md), merges when all approve.
# A clean worktree (all committed already) is reviewed and merged as it is; paths and subject are then unused.
# A reviewer counts only if its ask ended with exit 0 and its reply is from this run and has a passing scored approval.
# The approved commit goes into the receipt briefs/rev-SUFFIX.hand.approved; the merge train merges only that commit
# (merge_gate.sh). The exit code is the one of the merge. Lines of the merge are passed on as they come (waits are visible).
. "$(dirname "${BASH_SOURCE[0]}")/merge_gate.sh" || exit 2
{ P=$MG_ROOT/_pkg; T=$MG_T; B=$MG_B; s=${1:-} tag=${2:-} n=${3:-} paths=${4:-}; W=$MG_R/.worktrees/$s; branch=${HAND_BRANCH:-lane/$s}
ASK=${HAND_ASK:-$T/ask_doc.sh}; rcpt=$B/rev-$s.hand.approved; t0=$B/$s.$tag.hand.start; outs=(); pids=()
[[ $s =~ ^[A-Za-z0-9][A-Za-z0-9._-]*$ && $tag =~ ^[A-Za-z0-9][A-Za-z0-9._-]*$ && ( $branch == "lane/$s" || $branch == "deps/$s" ) && $n =~ ^[12]$ && -n ${6:-} ]] || { echo "USAGE hand_lane.sh SUFFIX TAG 1|2 \"paths\" \"commit subject\" \"merge title\""; exit 2; }
next=0; [[ -n ${MERGE_ALONE:-} ]] || while ps -ef | grep -qE "[l]ane_(review|ci|reci|rereview)\.sh"; do
  if (( SECONDS >= next )); then echo "CI_WAIT $s: active checks and reviews must finish before the hand review"; next=$((SECONDS + MERGE_STATUS_INTERVAL)); fi
  sleep 10
done
git -C "$W" rev-parse -q --verify HEAD > /dev/null || { echo "NO_WORKTREE $s: restore $W and retry"; exit 1; }
[[ -z $(git -C "$W" status --porcelain) ]] || { git -C "$W" add -A -- $paths && git -C "$W" commit -q -m "$5

$COMMIT_TRAILER"; } || { echo "COMMIT_FAIL $s: inspect git status in $W, fix the commit and retry"; exit 1; }
tip=$(git -C "$W" rev-parse HEAD)
[[ $(git -C "$MG_R" rev-parse -q --verify "refs/heads/$branch") == "$tip" ]] || { echo "NOT_LANE_TIP $s the worktree HEAD $(mg_short "$tip") is not $branch. Check out the intended branch and retry."; exit 1; }
mg_policy "$tip" || { echo "$MG_LINE"; exit 1; }
brief=none; asked=
if [[ -e $B/rev-$s.md ]]; then
  brief=$(mg_digest "$B/rev-$s.md") || { echo "REVIEW_UNREADABLE $s: repair rev-$s.md and retry"; exit 1; }
  if [[ $(head -n1 "$B/rev-$s.md") == *" tip=$tip "* ]]; then
    read -r _ asked < <(mg_round "$B/rev-$s.md")
  fi
fi
if (( n < MG_MIN || n < ${asked:-0} )); then
  echo "NOT_APPROVED $s: R=$n is below the required count (classes=$MG_CLASSES_HIT, floor=$MG_MIN, current round=${asked:-0}). Supply the required reviewer briefs and rerun."
  exit 1
fi
for ((k=1;k<=n;k++)); do
  [[ -s $B/rev-$s-$tag-r$k.md ]] || { echo "NO_BRIEF $s: create rev-$s-$tag-r$k.md and retry"; exit 2; }
done
source "$T/peer_route.sh" || exit 2
ROUTE_SEATS=$n route_start review || exit 2
read -ra prof <<< "$REV_PROFILES"
(( ${#prof[@]} >= n )) || { echo "REVIEW_SEATS $s needs $n profiles. Configure reviewer seats and retry."; exit 2; }
round=$BASHPID-$RANDOM-$RANDOM
round_file=$B/rev-$s.hand.round
printf '%s\n' "$round" > "$round_file.$round.new" && mv -f "$round_file.$round.new" "$round_file" ||
  { echo "REVIEW_ROUND_FAIL $s: restore write access to $B and retry"; exit 1; }
git -C "$W" show --stat --oneline HEAD | tail -n 2
base=$(git -C "$W" merge-base dev HEAD) && git -C "$W" diff HEAD~1 HEAD > "$B/$s.$tag.diff" && git -C "$W" diff "$base" HEAD > "$B/$s.diff" || { echo "DIFF_FAIL $s: repair the lane history or restore write access to $B"; exit 1; }
touch "$t0" || { echo "NO_MARKER $t0: restore write access to $B and retry"; exit 1; }
sleep 1  # file times step in whole seconds on some file systems
for ((k=1;k<=n;k++)); do
  others=("${prof[@]:0:n}"); unset "others[k-1]"; log=$B/$s.$tag.ask$k.txt; : > "$log"
  ASK_REVIEW_PASS=$REVIEW_PASS ASK_DIRS="$W ${ASK_DIRS:-}" ASK_NOT="${others[*]}" bash "$ASK" "rev-$s-$tag-r$k" "$P/tmp/rev/$s-$tag-r$k" "${prof[k-1]}" "$REV_FALLBACK" >> "$log" 2> >(tee -a "$log" >&2) & pids[k]=$!
done
ok=0; used=" "
for ((k=1;k<=n;k++)); do
  wait "${pids[k]}"; rc=$?
  said=$(grep -a "^rev-$s-$tag-r$k " "$B/$s.$tag.ask$k.txt" | tail -n 1)  # ask_doc.sh ends with "NAME BY profile" or "NAME FAIL"
  by=$(sed -n "s/^rev-$s-$tag-r$k BY //p" <<< "$said"); f=$B/rev-$s-$tag-r$k.$by.out.md
  v=; [[ -n $by && -f $f ]] && v=$(mg_verdict "$f")
  if (( rc != 0 )) || [[ -z $by ]]; then echo "ASK_FAIL r$k exit=$rc: ${said:-no answer line} (see $B/$s.$tag.ask$k.txt)"
  elif [[ ! $f -nt $t0 ]]; then echo "ASK_STALE r$k ${f##*/} predates this run. Retry the ask."
  elif [[ $used == *" $by "* ]]; then echo "REVIEW_TWICE r$k: $by cannot fill two seats"
  elif [[ $v == approve ]]; then used+="$by "; echo "r$k $by: VERDICT: approve"; ok=$((ok + 1)); outs+=("$f")
  else echo "r$k $by: ${v:-no verdict}. Rerun with a verdict and score of at least $REVIEW_PASS/100."; fi
done
((ok == n)) || { echo "NOT_APPROVED $s: resolve the seat failures above and rerun the hand review"; exit 1; }
now=$(git -C "$W" rev-parse HEAD); [[ $now == "$tip" ]] || { echo "STALE_APPROVAL $s tip $(mg_short "$now") reviewed $(mg_short "$tip"): review the current tip"; exit 1; }
{ echo "hand lane=$s tag=$tag tip=$tip n=$n round=$round brief=$brief"; for f in "${outs[@]}"; do echo "$(sha256sum < "$f" | cut -c1-64) ${f##*/}"; done; } > "$rcpt.new" && mv -f "$rcpt.new" "$rcpt" || { echo "NO_RECEIPT $s cannot write $rcpt. Restore write access to $B and retry."; exit 1; }
if [[ $branch == deps/* ]]; then
  bash "$T/merge_deps.sh" "$branch" "$tip" 2>&1 | tee "$B/$s.merge.run.log"
  rc=${PIPESTATUS[0]}
else
  bash "$T/merge_after.sh" merge_lane "$s" "$6" 2>&1 | tee "$B/$s.merge.run.log"
  rc=${PIPESTATUS[0]}
fi
exit "$rc"; }
