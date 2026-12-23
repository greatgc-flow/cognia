#!/usr/bin/env bash
# merge_lane.sh suffix "title": merge a reviewed lane into dev and push. Owner grant 2026-12-13: reviewed lane merges to dev + push.
# Merge train: every lane that is waiting shares one full suite. The first caller takes the lock, merges all waiting lanes in a
# separate worktree, tests the combined code once, then fast-forwards dev and pushes. If a shared run fails, only its
# failed test files run on each lane alone; the lanes that fail them drop out and the others share a new suite.
# So dev never holds untested code. Prints "MERGED_PUSHED suffix sha", or MERGE_CONFLICT / FULL_FAIL / PUSH_FAIL (dev unchanged on origin).
source "$(dirname -- "$0")/peer_common.sh" || exit 2
set +e
S=$1; TITLE=$2; Q=D:/Engram2/workspace/_pkg/tmp/mergeq; LOCK=$Q/lock; W=$R/.worktrees/merge-train; PY=$R/.venv/Scripts/python.exe
mkdir -p "$Q"
done_here(){ (( $(stat -c %Y "$Q/$S.done" 2>/dev/null || echo 0) >= BORN )) || return 1; cat "$Q/$S.done"; grep -q "^MERGED_PUSHED" "$Q/$S.done"; local rc=$?; rm -f "$Q/$S.done"; exit $rc; }
BORN=$(date +%s)  # a result left by an earlier run never answers a new request
printf '%s\n' "$TITLE" > "$Q/$S.req"
until mkdir "$LOCK" 2>/dev/null; do
  sleep 20; done_here
  owner=$(cat "$LOCK/pid" 2>/dev/null)
  [[ -n $owner ]] && ! kill -0 "$owner" 2>/dev/null && { rm -f "$LOCK/pid"; rmdir "$LOCK" 2>/dev/null; }
done
echo $$ > "$LOCK/pid"
trap 'rm -f "$LOCK/pid"; rmdir "$LOCK" 2>/dev/null' EXIT
done_here
finish(){ local s=$1; shift; printf '%s\n' "$@" > "$Q/$s.done"; rm -f "$Q/$s.req"; }
running(){ ps -ef | grep -oE "[b]ash [^ ]*$1\.sh [a-z0-9-]+" | awk '{print $NF}' | sort -u; }
files(){ git -C "$R" diff --no-renames --name-only "dev...$1" | LC_ALL=C sort -u; }

# suspects LOG suffix...: run the failed files of a shared suite on each lane alone and refuse the lanes that fail (2026-12-23: one
# full suite per lane cost 4-5 minutes each and overwrote the log with the reason).
suspects(){
  local log=$1 keep=$B/merge-train.failed.log s f bad=0; shift; local -a all=() some=()
  cp -f "$log" "$keep"
  mapfile -t all < <(grep -aoE '^(FAILED|ERROR) [^:]+\.py' "$keep" | tr '\\' '/' | sed -E 's#.*[ /]tests/#tests/#' | sort -u)
  for s in "$@"; do
    some=(); git -C "$W" checkout -q --detach dev && git -C "$W" merge -q --no-ff "lane/$s" -m "probe $s" > /dev/null 2>&1 || { git -C "$W" merge --abort; continue; }
    for f in "${all[@]}"; do [[ -f $W/$f ]] && some+=("$f"); done
    (( ${#some[@]} )) || continue
    "$PY" D:/Engram2/workspace/_pkg/tools/pt_shards.py --root "$W" --log "$B/merge-$s.probe.log" --shards 2 "${some[@]}" > /dev/null 2>&1 || { bad=1; finish "$s" "FULL_FAIL $(tail -n1 "$B/merge-$s.probe.log") files=${some[*]} (dev unchanged)"; }
  done
  # Nobody fails alone: the lanes only clash together, or the failure passes on a rerun. The lead decides.
  (( bad )) || for s in "$@"; do finish "$s" "FULL_FAIL shared only: files=${all[*]} log=$keep (dev unchanged)"; done
}

# train suffix...: 0 = every lane has a result; 1 = the shared suite failed, the guilty lanes are refused and the others wait for a new suite.
train(){
  local -a in=(); local s tip log out rev
  if [[ -e $W/.git ]]; then git -C "$W" checkout -q --detach dev; else git -C "$R" worktree add -q --detach "$W" dev; fi || { for s in "$@"; do finish "$s" "NO_WORKTREE $s"; done; return 0; }
  for s in "$@"; do
    tip=$(git -C "$R" rev-parse --short "lane/$s")
    if git -C "$W" merge -q --no-ff "lane/$s" -m "merge: $(cat "$Q/$s.req") (lane $tip)" > /dev/null 2>&1; then in+=("$s"); else git -C "$W" merge --abort; finish "$s" "MERGE_CONFLICT $s"; fi
  done
  (( ${#in[@]} )) || return 0
  # The next lanes may start from this commit while its suite runs (wait_merged.sh, lane_after.sh).
  printf '%s %s \n' "$(git -C "$W" rev-parse HEAD)" "${in[*]}" > "$Q/candidate.new" && mv -f "$Q/candidate.new" "$Q/candidate"
  log=$B/merge-${in[0]}.full.log
  if ! nice -n 5 "$PY" D:/Engram2/workspace/_pkg/tools/pt_shards.py --root "$W" --log "$log" --shards "${PT_SHARDS_FULL:-4}" "$W/tests" > /dev/null 2>&1; then
    rm -f "$Q/candidate"
    (( ${#in[@]} > 1 )) && { suspects "$log" "${in[@]}"; return 1; }
    finish "${in[0]}" "FULL_FAIL $(tail -n1 "$log") (dev unchanged)"; return 0
  fi
  # A check or review compares its lane with dev, so only a running one that shares a file with this train makes dev wait.
  while rev=; for rev in $(running "lane_(ci|reci|review)"); do [[ -n $(LC_ALL=C comm -12 <(files "lane/$rev") <(files "$(git -C "$W" rev-parse HEAD)")) ]] && break; rev=; done; [[ -n ${rev:-} ]]; do sleep 30; done
  [[ $(git -C "$R" branch --show-current) == dev ]] && git -C "$R" merge -q --ff-only "$(git -C "$W" rev-parse HEAD)" || { for s in "${in[@]}"; do finish "$s" "NOT_FAST_FORWARD $s"; done; return 0; }
  out=$(git -C "$R" push origin dev 2>&1) || { for s in "${in[@]}"; do finish "$s" "PUSH_FAIL $s ${out: -200}"; done; return 0; }
  for s in "${in[@]}"; do finish "$s" "FULL $(tail -n1 "$log") lanes=${in[*]}" "MERGED_PUSHED $s $(git -C "$R" rev-parse --short HEAD)"; done
}

# One heavy test at a time, but never starve: after 15 minutes the train leaves anyway.
for ((i = 0; i < 45; i++)); do [[ -z $(running "lane_(ci|reci)") ]] && break; sleep 20; done
while :; do
  # A teammate may ask for a quiet host: tmp/mergeq/hold holds an epoch second; no new full suite starts before it (remove or edit the file to go earlier).
  while [[ -s $Q/hold ]] && (( $(date +%s) < $(tr -dc 0-9 < "$Q/hold") )); do sleep 20; done
  sleep 30  # lanes approved together arrive seconds apart; gather them before the batch is fixed
  mapfile -t batch < <(cd "$Q" && ls -tr -- *.req 2>/dev/null | sed 's/\.req$//')
  (( ${#batch[@]} )) || break
  train "${batch[@]}" && break
done
rm -f "$Q/candidate"
git -C "$R" worktree remove --force "$W" 2>/dev/null
done_here
echo "NO_RESULT $S"; exit 1
