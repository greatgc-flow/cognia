#!/usr/bin/env bash
# merge_deps.sh BRANCH TIP : merge a reviewed lock-only branch into dev (no-ff), sync .venv from the lock, full suite, push dev on green, remove its worktree.
. "$(dirname "${BASH_SOURCE[0]}")/lane.conf"
source "$(dirname -- "$0")/peer_common.sh" || exit 2
BR=$1; TIP=$2; S=${BR#*/}; L="$B/merge-$S.full.log"; PYV="$R/.venv/Scripts/python.exe"
[[ $(git -C "$R" branch --show-current) == dev ]] || { echo "NOT_ON_DEV"; exit 1; }
[[ -z $(git -C "$R" status --porcelain) ]] || { echo "DIRTY_DEV"; exit 1; }
[[ $(git -C "$R" rev-parse --short "$BR") == "$TIP" ]] || { echo "TIP_CHANGED"; exit 1; }
[[ $(git -C "$R" diff --name-only "dev...$BR") == uv.lock ]] || { echo "NOT_LOCK_ONLY"; exit 1; }
git -C "$R" merge --no-ff "$BR" -m "merge: $BR (uv.lock only, lane $TIP)" -m "$COMMIT_TRAILER" > /dev/null || { echo "MERGE_CONFLICT"; exit 1; }
M=$(git -C "$R" rev-parse HEAD)
BASE=$(sed -n 's/^home = //p' "$R/.venv/pyvenv.cfg" | tr -d '\r')
(cd "$R" && env -u VIRTUAL_ENV uv sync --frozen --extra torch --python "$BASE\\python.exe") > "$B/merge-$S.sync.log" 2>&1 || { echo "SYNC_FAIL $(tail -n1 "$B/merge-$S.sync.log")"; exit 1; }
echo "SYNCED $("$PYV" --version)"
"$PYV" "$(dirname -- "$0")/pt_shards.py" --root "$R" --log "$L" --shards "${PT_SHARDS_FULL:-4}" "$R/tests" > /dev/null 2>&1 || { echo "FULL_FAIL $(tail -n1 "$L")"; exit 1; }
echo "FULL $(tail -n1 "$L")"
[[ $(git -C "$R" rev-parse HEAD) == "$M" ]] || { echo "DEV_MOVED"; exit 1; }
git -C "$R" push origin dev 2>&1 | tail -n 1; [[ ${PIPESTATUS[0]} == 0 ]] || { echo "PUSH_FAIL"; exit 1; }
echo "MERGED_PUSHED $S ${M:0:7}"
git -C "$R" worktree remove "$R/.worktrees/$S" && echo "WORKTREE_REMOVED $S"
