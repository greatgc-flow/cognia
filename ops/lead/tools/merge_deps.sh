#!/usr/bin/env bash
# merge_deps.sh BRANCH TIP : merge a reviewed lock-only branch into dev (no-ff), sync .venv from the lock, full suite, push dev on green, remove its worktree.
# Stage the reviewed commit off dev, sync the shared venv to the candidate lock, and test before moving dev.
# It waits for a hold before it takes the queue lock, as tmp/mergeq/SUFFIX.deps, so suite_gap.sh opens a gap for it. A gap that ends
# during its suite sends it back to that wait.
. "$(dirname -- "${BASH_SOURCE[0]}")/merge_gate.sh" || exit 2
set +e
BR=${1:-}; TIP=${2:-}; S=${BR#*/}; R=$MG_R; B=$MG_B; L="$B/merge-$S.full.log"; PYV="$R/.venv/Scripts/python.exe"
[[ $BR =~ ^deps/[A-Za-z0-9][A-Za-z0-9._-]*$ && $TIP =~ ^[0-9a-f]{7,40}$ ]] ||
  { echo "USAGE merge_deps.sh deps/SUFFIX TIP"; exit 2; }
ref=refs/heads/$BR
gated(){
  mg_gate "$S" "$ref" || { echo "$MG_LINE"; return 1; }
  [[ $MG_SHA == "$TIP"* ]] || { echo "TIP_CHANGED $BR: review the current tip and retry with its SHA"; return 1; }
}
gated || exit 1
approved=$MG_SHA; need=$MG_NEED
echo "REQUEST $S reviewed $(mg_short "$approved") ($MG_NOTE, need=$need, classes=$MG_CLASSES_HIT)"
mkdir -p "$MG_Q" || { echo "NO_QUEUE $S: restore write access to $MG_Q"; exit 1; }
if [[ $(mg_req "$S" pid) != "$$" ]] && mg_req_alive "$S"; then
  echo "DUPLICATE_REQUEST $S pid $(mg_req "$S" pid) already waits for this branch. Follow its log or retry when that request ends."; exit 1
fi
rm -f "$MG_Q/$S.orphan"
mg_state_put "$MG_Q/$S.deps" "$BR (uv.lock only)" "sha=$approved" "need=$need" "pid=$$" "owner=$(mg_ident)" "born=$(date +%s)" ||
  { echo "NO_REQUEST $S cannot write $MG_Q/$S.deps. Restore write access and retry."; exit 1; }
drop(){ [[ $(sed -n 's/^pid=//p' "$MG_Q/$S.deps" 2> /dev/null) != "$$" ]] || rm -f "$MG_Q/$S.deps"; }
trap 'mg_heavy_free; mg_lock_free; drop' EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
mg_recover_gap
mg_hold_wait "$S"
mg_lock_take "$S" || exit 1
W=$R/.worktrees/merge-train-deps; created=; dirty_venv=; state=$MG_Q/state.deps.$(mg_ident)
# note FIELD...: what a kill from here on would leave behind (merge_gate.sh, mg_recover).
note(){ mg_state_put "$state" "lane=$S" "$@" || { echo "NO_STATE $S: restore write access to $MG_Q and retry"; exit 1; }; }
cleanup(){
  if [[ $dirty_venv ]]; then
    if mg_sync "$R" > "$B/merge-$S.unsync.log" 2>&1; then dirty_venv=; echo "VENV_RESTORED from the dev lock"
    else echo "VENV_NOT_RESTORED: see $B/merge-$S.unsync.log and run uv sync --frozen in $R (the next merge tries it again)"; fi
  fi
  [[ ! $created ]] || git -C "$R" worktree remove --force "$W"
  [[ $dirty_venv ]] || rm -f "$state"
  mg_heavy_free
  mg_lock_free
}
trap 'cleanup; drop' EXIT
mg_recover || { echo "NOT_STARTED $S: resolve the recovery error above and retry"; exit 1; }
mg_hold_wait "$S"
MERGE_NEED=$need gated && [[ $MG_SHA == "$approved" ]] ||
  { echo "STALE_REQUEST $S: review the current tip and submit again"; exit 1; }
[[ $(git -C "$R" branch --show-current) == dev ]] || { echo "NOT_ON_DEV: check out dev in $R and retry"; exit 1; }
[[ -z $(git -C "$R" status --porcelain) ]] || { echo "DIRTY_DEV: save local changes in $R and retry"; exit 1; }
[[ $(git -C "$R" diff --no-renames --name-only "dev...$approved") == uv.lock ]] ||
  { echo "NOT_LOCK_ONLY $BR: use this entry point for uv.lock only"; exit 1; }
PRE=$(git -C "$R" rev-parse HEAD) || { echo "DEV_UNREADABLE: restore the dev ref in $R and retry"; exit 1; }
note
if [[ -e $W/.git ]]; then
  git -C "$W" checkout -q -f --detach "$PRE"
else
  git -C "$R" worktree add -q --detach "$W" "$PRE"
fi || { echo "NO_WORKTREE $S: repair $W and retry"; exit 1; }
created=1
# MERGE_SUITE names a stand-in (merge_selftest.sh).
suite(){
  if [[ -n ${MERGE_SUITE:-} ]]; then "$MERGE_SUITE" "$W" "$L" "$W/tests" > /dev/null 2>&1
  else "$PYV" "$MG_T/pt_shards.py" --root "$W" --log "$L" --shards "${PT_SHARDS_FULL:-$SUITE_SHARDS}" "$W/tests" > /dev/null 2>&1; fi
}
if ! git -C "$W" merge --no-ff "$approved" -m "merge: $BR (uv.lock only, lane $TIP)" -m "$COMMIT_TRAILER" >/dev/null 2>&1; then
  echo "MERGE_CONFLICT $S: resolve against dev and re-review"; exit 1
fi
M=$(git -C "$W" rev-parse HEAD) || { echo "CANDIDATE_UNREADABLE $S: restore the candidate worktree and retry"; exit 1; }
heavy(){
  mg_heavy_take HEAVY "$HEAVY_WAIT_MAX" "$(mg_heavy_who merge_deps "$S")" queue "$S" ||
    { echo "SUITE_NOT_STARTED $S: blocked by $MG_HEAVY_WHY for $HEAVY_WAIT_MAX s (dev unchanged). Wait for the holder or a quiet host, then retry."; exit 1; }
}
heavy
note venv=dirty "candidate=$M"
dirty_venv=1
mg_sync "$W" > "$B/merge-$S.sync.log" 2>&1 ||
  { echo "SYNC_FAIL $S: see $B/merge-$S.sync.log, fix the lock or sync environment and retry"; exit 1; }
# A hold set during the sync is waited for without the lock, so that a gap can take it.
! mg_held_off || mg_heavy_free
heavy
t0=$(date +%s)
rc=0; mg_suite suite || rc=$?
mg_heavy_free
if mg_stopped_since "$t0"; then
  rm -f "$MG_Q/suite-stopped"
  echo "SUITE_STOPPED $S: suite_gap.sh ended the gap. The request stays queued for the next permitted suite."
  cleanup
  [[ -z $dirty_venv ]] || { echo "NOT_REQUEUED $S: put .venv back as said above, then run: bash $MG_T/merge_deps.sh $BR $TIP"; exit 1; }
  trap - EXIT  # the new run has the same pid and takes the request over
  exec bash "$MG_T/merge_deps.sh" "$BR" "$TIP"
fi
(( rc == 0 )) || { echo "FULL_FAIL $(tail -n1 "$L") (dev unchanged). See $L and repair the failure before retrying."; exit 1; }
echo "FULL $(tail -n1 "$L")"
MERGE_NEED=$need gated && [[ $MG_SHA == "$approved" ]] ||
  { echo "STALE_REQUEST $S: review the current tip and submit again"; exit 1; }
[[ $(git -C "$R" branch --show-current) == dev && $(git -C "$R" rev-parse HEAD) == "$PRE" ]] &&
  git -C "$R" merge -q --ff-only "$M" ||
  { echo "DEV_MOVED $S: reconcile dev and rerun the dependency merge"; exit 1; }
# dirty_venv stays set: cleanup syncs .venv from the merged dev, since its editable install still points at $W.
git -C "$R" push origin dev 2>&1 | tail -n 1; [[ ${PIPESTATUS[0]} == 0 ]] || { echo "PUSH_FAIL (local dev holds the tested merge $(mg_short "$M"); run: git -C $R push origin dev)"; exit 1; }
echo "MERGED_PUSHED $S ${M:0:7}"
git -C "$R" worktree remove "$R/.worktrees/$S" && echo "WORKTREE_REMOVED $S" ||
  echo "WT_REMOVE_FAIL $S: check and remove $R/.worktrees/$S manually"
