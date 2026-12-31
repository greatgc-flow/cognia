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
# A full suite runs under the shared heavy lock on a quiet host (merge_gate.sh); after HEAVY_WAIT_MAX: SUITE_NOT_STARTED.
# Waits report what is blocking progress: QUEUED, CI_WAIT, HOLD_WAIT, HEAVY_LOCK_WAIT, DEV_WAIT.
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
printf '%s\n' "${TITLE//$'\n'/ }" "sha=$MG_SHA" "need=$MG_NEED" "pid=$$" "owner=$(mg_ident)" "born=$BORN" > "$Q/$S.req.new" && mv -f "$Q/$S.req.new" "$Q/$S.req" || { echo "NO_REQUEST $S cannot write $Q/$S.req. Restore write access and retry."; exit 1; }
# The request lives as long as this process: a normal end or a signal removes it, a hard kill leaves an orphan for the next train.
trap '[[ $(mg_req "$S" pid) == "$$" ]] && rm -f "$Q/$S.req"; mg_heavy_free; mg_lock_free' EXIT
trap 'echo "REQUEST_CANCELLED $S: submit the reviewed lane again to resume"; exit 130' INT
trap 'echo "REQUEST_CANCELLED $S: submit the reviewed lane again to resume"; exit 143' TERM
echo "REQUEST $S reviewed $(mg_short "$MG_SHA") ($MG_NOTE, need=$MG_NEED, classes=$MG_CLASSES_HIT${MERGE_NEED:+, caller MERGE_NEED=$MERGE_NEED})"
mg_recover_gap
mg_lock_take "$S" done_here || exit 1
mg_recover || { echo "NOT_STARTED $S: resolve the recovery error above and submit the lane again"; exit 1; }
done_here
finish(){ local s=$1; shift; printf '%s\n' "$@" > "$Q/$s.done"; rm -f "$Q/$s.req"; [[ $s == "$S" ]] || echo "TRAIN $s: ${*: -1}"; }
running(){ ps -ef | grep -oE "[b]ash [^ ]*$1\.sh [A-Za-z0-9._-]+" | awk '{print $NF}' | sort -u; }
# A check that waits for the heavy lock is not waited for: the holder of the lock may be waiting for this train.
busy(){ local s; for s in $(running "$1"); do mg_heavy_blocked "$s" || echo "$s"; done; }
files(){ git -C "$R" diff --no-renames --name-only "dev...$1" | LC_ALL=C sort -u; }
# suite NICE ROOT LOG SHARDS PATH...: one test run. MERGE_SUITE names a stand-in that takes ROOT LOG PATH... (merge_selftest.sh).
suite(){
  local nice=$1 root=$2 log=$3 n=$4; shift 4
  if [[ -n ${MERGE_SUITE:-} ]]; then "$MERGE_SUITE" "$root" "$log" "$@" > /dev/null 2>&1
  else nice -n "$nice" "$PY" "$MG_T/pt_shards.py" --root "$root" --log "$log" --shards "$n" "$@" > /dev/null 2>&1; fi
}

# A documents-only batch has these checks on its candidate instead of the suite. MERGE_COPY_CHECK: a stand-in that takes ROOT.
docs_checks(){
  local log=$1 py=$PY; [[ -x $py ]] || py=${PYTHON:-python}
  "$py" -B "$MG_T/link_check.py" --tree "$W" --against "$R" > "$log" 2>&1 || { echo "link check" >> "$log"; return 1; }
  if [[ -n ${MERGE_COPY_CHECK:-} ]]; then "$MERGE_COPY_CHECK" "$W"; else "$py" -B "$MG_T/git_copy.py" --check --tree "$W"; fi >> "$log" 2>&1 || { echo "git_copy --check" >> "$log"; return 1; }
  git -C "$W" diff --check "$(git -C "$R" rev-parse dev)" HEAD >> "$log" 2>&1 || { echo "git diff --check" >> "$log"; return 1; }
}
# True when every waiting request is documents only: such a batch needs no hold wait.
docs_waiting(){
  local f s any=
  for f in "$Q"/*.req; do
    s=${f##*/}; s=${s%.req}; mg_req_alive "$s" || continue
    mg_policy "$(mg_req "$s" sha)" && [[ $MG_DOCS_ONLY ]] || return 1; any=1
  done
  [[ $any ]]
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
    if ! mg_suite suite 0 "$W" "$B/merge-$s.probe.log" 2 "${some[@]}"; then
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
  local -a in=() note=(); local -A tips=(); local s sha now log out rev t0 told= next=0 docs=1 ran
  if [[ -e $W/.git ]]; then git -C "$W" checkout -q -f --detach dev; else git -C "$R" worktree add -q --detach "$W" dev; fi || { for s in "$@"; do finish "$s" "NO_WORKTREE $s: repair $W and retry"; done; return 0; }
  for s in "$@"; do
    # The choke point: the rule is checked again now, with the count the request recorded, and the recorded commit is merged.
    sha=$(mg_req "$s" sha)
    MERGE_NEED=$(mg_req "$s" need) mg_gate "$s" || { finish "$s" "$MG_LINE"; continue; }
    [[ $MG_SHA == "$sha" ]] || { finish "$s" "STALE_APPROVAL $s tip $(mg_short "$MG_SHA") reviewed $(mg_short "$sha"): review the current tip"; continue; }
    if git -C "$W" merge -q --no-ff "$sha" -m "merge: $(sed -n 1p "$Q/$s.req") (lane $(git -C "$R" rev-parse --short "$sha"))" > /dev/null 2>&1; then in+=("$s"); tips[$s]=$sha; [[ $MG_DOCS_ONLY ]] || docs=; else git -C "$W" merge --abort; finish "$s" "MERGE_CONFLICT $s: resolve the conflict against dev and re-review"; fi
  done
  (( ${#in[@]} )) || return 0
  [[ $docs ]] || mg_hold_wait "$S"
  # The next lanes may start from this commit while its suite runs (wait_merged.sh, lane_after.sh).
  printf '%s %s \n' "$(git -C "$W" rev-parse HEAD)" "${in[*]}" > "$Q/candidate.new" && mv -f "$Q/candidate.new" "$Q/candidate"
  t0=$(date +%s)
  if [[ $docs ]]; then
    log=$B/merge-${in[0]}.docs.log
    echo "DOCS_CHECK lanes=${in[*]} candidate $(git -C "$W" rev-parse --short HEAD): no full suite (class documents), log $log"
    if ! docs_checks "$log"; then
      rm -f "$Q/candidate"
      for s in "${in[@]}"; do finish "$s" "DOCS_CHECK_FAIL $s $(tail -n1 "$log") lanes=${in[*]} (dev unchanged). See $log and repair before retrying."; done; return 0
    fi
    ran="DOCS_ONLY lanes=${in[*]}: no full suite (class documents); passed: link check, git_copy --check, git diff --check"
  else
    log=$B/merge-${in[0]}.full.log
    if ! mg_heavy_take HEAVY "$HEAVY_WAIT_MAX" "$(mg_heavy_who merge_lane "${in[*]}")" queue "$S"; then
      rm -f "$Q/candidate"
      for s in "${in[@]}"; do finish "$s" "SUITE_NOT_STARTED $s: blocked by $MG_HEAVY_WHY for $HEAVY_WAIT_MAX s (dev unchanged). Wait for the holder or a quiet host, then submit the lane again."; done; return 0
    fi
    t0=$(date +%s)
    echo "SUITE_START lanes=${in[*]} candidate $(git -C "$W" rev-parse --short HEAD) at $(mg_kst "$t0"), log $log"
    local red=0; mg_suite suite 5 "$W" "$log" "${PT_SHARDS_FULL:-$SUITE_SHARDS}" "$W/tests" || red=$?
    mg_heavy_free
    if (( red )); then
      rm -f "$Q/candidate"
      suite_stopped "$t0" "${in[@]}" && return 1
      (( ${#in[@]} > 1 )) && { suspects "$log" "$t0" "${in[@]}"; return 1; }
      finish "${in[0]}" "FULL_FAIL $(tail -n1 "$log") (dev unchanged). See $log and repair the failure before retrying."; return 0
    fi
    suite_stopped "$t0" "${in[@]}" && return 1
    ran="FULL $(tail -n1 "$log") lanes=${in[*]}"
  fi
  # A check or review compares its lane with dev, so only a running one that shares a file with this train makes dev wait.
  while [[ -z ${MERGE_ALONE:-} ]] && { rev=; for rev in $(busy "lane_(ci|reci|review)"); do [[ -n $(LC_ALL=C comm -12 <(files "lane/$rev") <(files "$(git -C "$W" rev-parse HEAD)")) ]] && break; rev=; done; [[ -n ${rev:-} ]]; }; do
    if [[ $told != "$rev" ]] || (( SECONDS >= next )); then
      echo "DEV_WAIT checks passed; dev moves when the running check or review of $rev ends (it shares a file with this train)"; told=$rev; next=$((SECONDS + MERGE_STATUS_INTERVAL))
    fi
    sleep "$MG_POLL"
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
    finish "$s" "${note[@]}" "$ran" "MERGED_PUSHED $s $(git -C "$R" rev-parse --short HEAD)"
  done
}

# One heavy test at a time, but never starve: after CI_WAIT_MAX seconds the train leaves anyway.
ci_end=$((SECONDS + CI_WAIT_MAX)); next=0
while [[ -z ${MERGE_ALONE:-} ]] && (( SECONDS < ci_end )); do
  r=$(busy "lane_(ci|reci)" | tr '\n' ' '); [[ -z $r ]] && break
  if (( SECONDS >= next )); then echo "CI_WAIT $S waits up to $CI_WAIT_MAX s for lane checks to finish: $r"; next=$((SECONDS + MERGE_STATUS_INTERVAL)); fi
  sleep "$MG_POLL"
done
ahead=$(git -C "$R" rev-list --count origin/dev..dev 2>/dev/null)
(( ${ahead:-0} > 0 )) && echo "DEV_AHEAD local dev holds $ahead commit(s) that origin/dev does not ($(git -C "$R" log --format=%h origin/dev..dev | head -n 5 | tr '\n' ' ')): the push of this train publishes them"
while :; do
  # A teammate may ask for a quiet host: tmp/mergeq/hold holds an epoch second; no new full suite starts before it (remove or edit the file to go earlier).
  docs_waiting || mg_hold_wait "$S"
  sleep "${MERGE_GATHER:-30}"  # lanes approved together arrive seconds apart; gather them before the batch is fixed
  mapfile -t waiting < <(cd "$Q" && ls -tr -- *.req 2>/dev/null | sed 's/\.req$//')
  batch=()
  for s in "${waiting[@]}"; do
    if mg_req_alive "$s"; then batch+=("$s"); else mg_orphan "$s" req merge_after.sh; fi
  done
  (( ${#batch[@]} )) || break
  echo "TRAIN lanes: ${batch[*]}"
  train "${batch[@]}" && break
done
rm -f "$Q/candidate"
git -C "$R" worktree remove --force "$W" 2>/dev/null
done_here
echo "NO_RESULT $S: check the train log and submit the lane again"; exit 1
