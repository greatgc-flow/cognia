#!/usr/bin/env bash
# merge_lane.sh suffix "title": merge a reviewed lane into dev and push. Owner grant 2026-12-13: reviewed lane merges to dev + push.
# Merge train: every lane that is waiting shares one full suite. The first caller takes the lock, merges all waiting lanes in a
# separate worktree, tests the combined code once, then fast-forwards dev and pushes. If a shared run fails, only its
# failed test files run on each lane alone; the lanes that fail them drop out and the others share a new suite.
# So dev never holds untested code. Prints "MERGED_PUSHED suffix sha", or MERGE_CONFLICT / FULL_FAIL / PUSH_FAIL (dev unchanged on origin).
#
# Only reviewed commits reach dev (merge_gate.sh, mg_gate): the request records the lane tip only if the required reviewers
# approved exactly that commit in the latest round, and the train merges that recorded commit, not the branch name. A lane
# whose tip moved, or whose approvals are for another commit or an older round, ends with STALE_APPROVAL or NOT_APPROVED.
# A request whose requester is gone is set aside as SUFFIX.orphan (ORPHAN_REQUEST), never merged for it.
# Waits report what is blocking progress: QUEUED, CI_WAIT, HOLD_WAIT, DEV_WAIT.
. "$(dirname -- "${BASH_SOURCE[0]}")/merge_gate.sh" || exit 2
set +e
S=${1:-}; TITLE=${2:-}; R=$MG_R; B=$MG_B; Q=$MG_Q; W=$R/.worktrees/merge-train; PY=$R/.venv/Scripts/python.exe
[[ -n $S && -n $TITLE ]] || { echo "USAGE merge_lane.sh suffix \"title\""; exit 2; }
mkdir -p "$Q" || { echo "NO_QUEUE $S: restore write access to $Q"; exit 1; }
done_here(){ (( $(stat -c %Y "$Q/$S.done" 2>/dev/null || echo 0) >= BORN )) || return 1; cat "$Q/$S.done"; grep -q "^MERGED_PUSHED" "$Q/$S.done"; local rc=$?; rm -f "$Q/$S.done"; exit $rc; }
BORN=$(date +%s)  # a result left by an earlier run never answers a new request
[[ $S =~ ^[A-Za-z0-9][A-Za-z0-9._-]*$ ]] || { echo "BAD_LANE $S: provide a lane suffix"; exit 2; }
mg_req_alive "$S" && { echo "DUPLICATE_REQUEST $S pid $(mg_req "$S" pid) already waits for this lane. Follow its merge log or retry when that request ends."; exit 1; }
mg_gate "$S" || { echo "$MG_LINE"; exit 1; }
rm -f "$Q/$S.orphan" "$Q/$S.done"
printf '%s\n' "${TITLE//$'\n'/ }" "sha=$MG_SHA" "need=$MG_NEED" "pid=$$" "born=$BORN" > "$Q/$S.req.new" && mv -f "$Q/$S.req.new" "$Q/$S.req" || { echo "NO_REQUEST $S cannot write $Q/$S.req. Restore write access and retry."; exit 1; }
# The request lives as long as this process: a normal end or a signal removes it, a hard kill leaves an orphan for the next train.
trap '[[ $(mg_req "$S" pid) == "$$" ]] && rm -f "$Q/$S.req"; mg_lock_free' EXIT
trap 'echo "REQUEST_CANCELLED $S: submit the reviewed lane again to resume"; exit 130' INT
trap 'echo "REQUEST_CANCELLED $S: submit the reviewed lane again to resume"; exit 143' TERM
echo "REQUEST $S reviewed $(mg_short "$MG_SHA") ($MG_NOTE, need=$MG_NEED, classes=$MG_CLASSES_HIT${MERGE_NEED:+, caller MERGE_NEED=$MERGE_NEED})"
mg_lock_take "$S" done_here || exit 1
rm -f "$Q/candidate"  # one left by a killed train would tell wait_merged.sh that a suite is running
done_here
finish(){ local s=$1; shift; printf '%s\n' "$@" > "$Q/$s.done"; rm -f "$Q/$s.req"; [[ $s == "$S" ]] || echo "TRAIN $s: ${*: -1}"; }
running(){ ps -ef | grep -oE "[b]ash [^ ]*$1\.sh [a-z0-9-]+" | awk '{print $NF}' | sort -u; }
files(){ git -C "$R" diff --no-renames --name-only "dev...$1" | LC_ALL=C sort -u; }
# suite NICE ROOT LOG SHARDS PATH...: one test run. MERGE_SUITE names a stand-in that takes ROOT LOG PATH... (merge_selftest.sh).
suite(){
  local nice=$1 root=$2 log=$3 n=$4; shift 4
  if [[ -n ${MERGE_SUITE:-} ]]; then "$MERGE_SUITE" "$root" "$log" "$@" > /dev/null 2>&1
  else nice -n "$nice" "$PY" "$MG_T/pt_shards.py" --root "$root" --log "$log" --shards "$n" "$@" > /dev/null 2>&1; fi
}

# One stop check serves the full suite and the per-lane probes.
suite_stopped(){
  local t0=$1; shift
  mg_stopped_since "$t0" || return 1
  rm -f "$Q/suite-stopped" "$Q/candidate"
  echo "SUITE_STOPPED lanes=$*: suite_gap.sh ended the gap. Requests stay queued for the next permitted suite."
}

# Commit refusals only after all probes finish so a gap stop keeps the entire batch queued.
suspects(){
  local log=$1 t0=$2 keep=$B/merge-train.failed.log s f; shift 2
  local -a all=() some=()
  local -A failures=()
  cp -f "$log" "$keep"
  mapfile -t all < <(grep -aoE '^(FAILED|ERROR) [^:]+\.py' "$keep" | tr '\\' '/' | sed -E 's#.*[ /]tests/#tests/#' | sort -u)
  for s in "$@"; do
    suite_stopped "$t0" "$@" && return 0
    some=()
    git -C "$W" checkout -q -f --detach dev &&
      git -C "$W" merge -q --no-ff "$(mg_req "$s" sha)" -m "probe $s" >/dev/null 2>&1 ||
      { git -C "$W" merge --abort 2>/dev/null; continue; }
    for f in "${all[@]}"; do [[ -f $W/$f ]] && some+=("$f"); done
    (( ${#some[@]} )) || continue
    if ! suite 0 "$W" "$B/merge-$s.probe.log" 2 "${some[@]}"; then
      failures[$s]="FULL_FAIL $(tail -n1 "$B/merge-$s.probe.log") files=${some[*]} (dev unchanged). See $B/merge-$s.probe.log and repair the failure before retrying."
    fi
  done
  suite_stopped "$t0" "$@" && return 0
  if (( ${#failures[@]} )); then
    for s in "${!failures[@]}"; do finish "$s" "${failures[$s]}"; done
  else
    for s in "$@"; do finish "$s" "FULL_FAIL shared only: files=${all[*]} log=$keep (dev unchanged). Review the shared failure before retrying."; done
  fi
}

# train suffix...: 0 = every lane has a result; 1 = no result for some lanes yet (the shared suite failed and the guilty lanes are
# refused, or suite_gap.sh stopped the suite): they wait for a new suite.
train(){
  local -a in=() note=(); local -A tips=(); local s sha now log out rev t0 told= next=0
  if [[ -e $W/.git ]]; then git -C "$W" checkout -q -f --detach dev; else git -C "$R" worktree add -q --detach "$W" dev; fi || { for s in "$@"; do finish "$s" "NO_WORKTREE $s: repair $W and retry"; done; return 0; }
  for s in "$@"; do
    # The choke point: the rule is checked again now, with the count the request recorded, and the recorded commit is merged.
    sha=$(mg_req "$s" sha)
    MERGE_NEED=$(mg_req "$s" need) mg_gate "$s" || { finish "$s" "$MG_LINE"; continue; }
    [[ $MG_SHA == "$sha" ]] || { finish "$s" "STALE_APPROVAL $s tip $(mg_short "$MG_SHA") reviewed $(mg_short "$sha"): review the current tip"; continue; }
    if git -C "$W" merge -q --no-ff "$sha" -m "merge: $(sed -n 1p "$Q/$s.req") (lane $(git -C "$R" rev-parse --short "$sha"))" > /dev/null 2>&1; then in+=("$s"); tips[$s]=$sha; else git -C "$W" merge --abort; finish "$s" "MERGE_CONFLICT $s: resolve the conflict against dev and re-review"; fi
  done
  (( ${#in[@]} )) || return 0
  mg_hold_wait "$S"
  # The next lanes may start from this commit while its suite runs (wait_merged.sh, lane_after.sh).
  printf '%s %s \n' "$(git -C "$W" rev-parse HEAD)" "${in[*]}" > "$Q/candidate.new" && mv -f "$Q/candidate.new" "$Q/candidate"
  log=$B/merge-${in[0]}.full.log; t0=$(date +%s)
  echo "SUITE_START lanes=${in[*]} candidate $(git -C "$W" rev-parse --short HEAD) at $(mg_kst "$t0"), log $log"
  if ! suite 5 "$W" "$log" "${PT_SHARDS_FULL:-4}" "$W/tests"; then
    rm -f "$Q/candidate"
    suite_stopped "$t0" "${in[@]}" && return 1
    (( ${#in[@]} > 1 )) && { suspects "$log" "$t0" "${in[@]}"; return 1; }
    finish "${in[0]}" "FULL_FAIL $(tail -n1 "$log") (dev unchanged). See $log and repair the failure before retrying."; return 0
  fi
  suite_stopped "$t0" "${in[@]}" && return 1
  # A check or review compares its lane with dev, so only a running one that shares a file with this train makes dev wait.
  while [[ -z ${MERGE_ALONE:-} ]] && { rev=; for rev in $(running "lane_(ci|reci|review)"); do [[ -n $(LC_ALL=C comm -12 <(files "lane/$rev") <(files "$(git -C "$W" rev-parse HEAD)")) ]] && break; rev=; done; [[ -n ${rev:-} ]]; }; do
    if [[ $told != "$rev" ]] || (( SECONDS >= next )); then
      echo "DEV_WAIT suite passed; dev moves when the running check or review of $rev ends (it shares a file with this train)"; told=$rev; next=$((SECONDS + MERGE_STATUS_INTERVAL))
    fi
    sleep 30
  done
  # Evidence can change while tests run. Rebuild the batch without any cancelled or invalidated lane.
  local rebuild=0
  for s in "${in[@]}"; do
    if ! mg_req_alive "$s"; then rebuild=1; continue; fi
    if ! MERGE_NEED=$(mg_req "$s" need) mg_gate "$s"; then
      finish "$s" "$MG_LINE"; rebuild=1
    elif [[ $MG_SHA != "${tips[$s]}" ]]; then
      finish "$s" "STALE_APPROVAL $s: the tip moved during the suite. Review the current tip and queue again."; rebuild=1
    fi
  done
  if (( rebuild )); then rm -f "$Q/candidate"; return 1; fi
  [[ $(git -C "$R" branch --show-current) == dev ]] && git -C "$R" merge -q --ff-only "$(git -C "$W" rev-parse HEAD)" || { for s in "${in[@]}"; do finish "$s" "NOT_FAST_FORWARD $s: restore the dev checkout or reconcile its newer commits, then retry"; done; return 0; }
  out=$(git -C "$R" push origin dev 2>&1) || { sleep "${MERGE_PUSH_RETRY:-10}"; out=$(git -C "$R" push origin dev 2>&1); } || {
    for s in "${in[@]}"; do finish "$s" "PUSH_FAIL $s local dev holds the merge $(git -C "$R" rev-parse --short dev), origin does not (git push origin dev, or the next train pushes it): $(tr '\n' ' ' <<< "${out: -200}")"; done; return 0; }
  for s in "${in[@]}"; do
    sha=${tips[$s]}; now=$(git -C "$R" rev-parse -q --verify "refs/heads/lane/$s"); note=()
    [[ $now == "$sha" ]] || note=("TIP_MOVED $s lane/$s is now $(mg_short "$now"); dev received only the reviewed $(mg_short "$sha")")
    finish "$s" "${note[@]}" "FULL $(tail -n1 "$log") lanes=${in[*]}" "MERGED_PUSHED $s $(git -C "$R" rev-parse --short HEAD)"
  done
}

# One heavy test at a time, but never starve: after 15 minutes the train leaves anyway.
[[ -n ${MERGE_ALONE:-} ]] || for ((i = 0; i < 45; i++)); do
  r=$(running "lane_(ci|reci)" | tr '\n' ' '); [[ -z $r ]] && break
  if (( i % 3 == 0 )); then echo "CI_WAIT $S waits up to 15 min for lane checks to finish: $r"; fi
  sleep 20
done
ahead=$(git -C "$R" rev-list --count origin/dev..dev 2>/dev/null)
(( ${ahead:-0} > 0 )) && echo "DEV_AHEAD local dev holds $ahead commit(s) that origin/dev does not ($(git -C "$R" log --format=%h origin/dev..dev | head -n 5 | tr '\n' ' ')): the push of this train publishes them"
while :; do
  # A teammate may ask for a quiet host: tmp/mergeq/hold holds an epoch second; no new full suite starts before it (remove or edit the file to go earlier).
  mg_hold_wait "$S"
  sleep "${MERGE_GATHER:-30}"  # lanes approved together arrive seconds apart; gather them before the batch is fixed
  mapfile -t waiting < <(cd "$Q" && ls -tr -- *.req 2>/dev/null | sed 's/\.req$//')
  batch=()
  for s in "${waiting[@]}"; do
    if mg_req_alive "$s"; then batch+=("$s"); continue; fi
    line="ORPHAN_REQUEST $s requester pid $(mg_req "$s" pid | grep . || echo unknown) is gone; set aside as $Q/$s.orphan, not merged (ask again with merge_after.sh)"
    echo "$line" >> "$Q/$s.req"; mv -f "$Q/$s.req" "$Q/$s.orphan"; echo "$line"
  done
  (( ${#batch[@]} )) || break
  echo "TRAIN lanes: ${batch[*]}"
  train "${batch[@]}" && break
done
rm -f "$Q/candidate"
git -C "$R" worktree remove --force "$W" 2>/dev/null
done_here
echo "NO_RESULT $S: check the train log and submit the lane again"; exit 1
