#!/usr/bin/env bash
# merge_deps.sh BRANCH TIP : merge a reviewed lock-only branch into dev (no-ff), sync .venv from the lock, full suite, push dev on green, remove its worktree.
# Stage the reviewed commit off dev, sync the shared venv to the candidate lock, and test before moving dev.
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
mg_lock_take "$S" || exit 1
W=$R/.worktrees/merge-train-deps; created=; dirty_venv=
cleanup(){
  if [[ $dirty_venv ]]; then
    sync "$R" > "$B/merge-$S.unsync.log" 2>&1 && echo "VENV_RESTORED from the dev lock" ||
      echo "VENV_NOT_RESTORED: see $B/merge-$S.unsync.log and run uv sync --frozen in $R"
  fi
  [[ ! $created ]] || git -C "$R" worktree remove --force "$W"
  mg_lock_free
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
mg_hold_wait "$S"
MERGE_NEED=$need gated && [[ $MG_SHA == "$approved" ]] ||
  { echo "STALE_REQUEST $S: review the current tip and submit again"; exit 1; }
[[ $(git -C "$R" branch --show-current) == dev ]] || { echo "NOT_ON_DEV: check out dev in $R and retry"; exit 1; }
[[ -z $(git -C "$R" status --porcelain) ]] || { echo "DIRTY_DEV: save local changes in $R and retry"; exit 1; }
[[ $(git -C "$R" diff --no-renames --name-only "dev...$approved") == uv.lock ]] ||
  { echo "NOT_LOCK_ONLY $BR: use this entry point for uv.lock only"; exit 1; }
PRE=$(git -C "$R" rev-parse HEAD) || { echo "DEV_UNREADABLE: restore the dev ref in $R and retry"; exit 1; }
if [[ -e $W/.git ]]; then
  git -C "$W" checkout -q -f --detach "$PRE"
else
  git -C "$R" worktree add -q --detach "$W" "$PRE"
fi || { echo "NO_WORKTREE $S: repair $W and retry"; exit 1; }
created=1
# sync: .venv follows the uv.lock of the checkout. MERGE_SYNC and MERGE_SUITE name stand-ins (merge_selftest.sh).
sync(){
  if [[ -n ${MERGE_SYNC:-} ]]; then "$MERGE_SYNC" "$1"; return; fi
  local base; base=$(sed -n 's/^home = //p' "$R/.venv/pyvenv.cfg" | tr -d '\r')
  (cd "$1" && env -u VIRTUAL_ENV UV_PROJECT_ENVIRONMENT="$R/.venv" uv sync --frozen --extra torch --python "$base\\python.exe")
}
suite(){
  if [[ -n ${MERGE_SUITE:-} ]]; then "$MERGE_SUITE" "$W" "$L" "$W/tests" > /dev/null 2>&1
  else "$PYV" "$MG_T/pt_shards.py" --root "$W" --log "$L" --shards "${PT_SHARDS_FULL:-4}" "$W/tests" > /dev/null 2>&1; fi
}
if ! git -C "$W" merge --no-ff "$approved" -m "merge: $BR (uv.lock only, lane $TIP)" -m "$COMMIT_TRAILER" >/dev/null 2>&1; then
  echo "MERGE_CONFLICT $S: resolve against dev and re-review"; exit 1
fi
M=$(git -C "$W" rev-parse HEAD) || { echo "CANDIDATE_UNREADABLE $S: restore the candidate worktree and retry"; exit 1; }
dirty_venv=1
sync "$W" > "$B/merge-$S.sync.log" 2>&1 ||
  { echo "SYNC_FAIL $S: see $B/merge-$S.sync.log, fix the lock or sync environment and retry"; exit 1; }
mg_hold_wait "$S"
t0=$(date +%s)
rc=0; suite || rc=$?
if mg_stopped_since "$t0"; then
  rm -f "$MG_Q/suite-stopped"
  echo "SUITE_STOPPED $S: suite_gap.sh ended the gap. Retry the reviewed dependency merge in the next gap."; exit 1
fi
(( rc == 0 )) || { echo "FULL_FAIL $(tail -n1 "$L") (dev unchanged). See $L and repair the failure before retrying."; exit 1; }
echo "FULL $(tail -n1 "$L")"
MERGE_NEED=$need gated && [[ $MG_SHA == "$approved" ]] ||
  { echo "STALE_REQUEST $S: review the current tip and submit again"; exit 1; }
[[ $(git -C "$R" branch --show-current) == dev && $(git -C "$R" rev-parse HEAD) == "$PRE" ]] &&
  git -C "$R" merge -q --ff-only "$M" ||
  { echo "DEV_MOVED $S: reconcile dev and rerun the dependency merge"; exit 1; }
dirty_venv=
git -C "$R" push origin dev 2>&1 | tail -n 1; [[ ${PIPESTATUS[0]} == 0 ]] || { echo "PUSH_FAIL (local dev holds the tested merge $(mg_short "$M"); run: git -C $R push origin dev)"; exit 1; }
echo "MERGED_PUSHED $S ${M:0:7}"
git -C "$R" worktree remove "$R/.worktrees/$S" && echo "WORKTREE_REMOVED $S" ||
  echo "WT_REMOVE_FAIL $S: check and remove $R/.worktrees/$S manually"
