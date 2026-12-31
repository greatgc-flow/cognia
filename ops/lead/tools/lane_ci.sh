#!/usr/bin/env bash
# lane_ci.sh suffix "commit msg" : commit src/tests, full non-live; prints FULL line, exit 1 on red
. "$(dirname "${BASH_SOURCE[0]}")/lane.conf"
source "$(dirname -- "$0")/peer_common.sh" || exit 2
(( $# == 2 )) || die "Expected suffix and message"
S=$1; MSG=$2; PY=$R/.venv/Scripts/python.exe
N=${REV_COUNT:-2}
lane_lock
ownership
status=$(git -C "$W" status --porcelain=v1 --untracked-files=all --no-renames)
[[ -n $status ]] || die "No changes"
paths=()
while IFS= read -r row; do
    case ${row:0:3} in
        ' M '|' D '|'?? ') ;;
        *) die "Staged or unexpected change: $row" ;;
    esac
    path=${row:3}
    authorized "$path"
    [[ ! -d $W/$path && ! -L $W/$path ]] || die "Expected individual file"
    paths+=("$path")
done <<< "$status"
git -C "$W" add -A -- "${paths[@]}"
staged=$(git -C "$W" diff --cached --no-renames --name-only --)
expected=$(printf '%s\n' "${paths[@]}" | LC_ALL=C sort)
[[ $staged == "$expected" ]] || die "Index inventory changed"
git -C "$W" commit -q -m "$MSG

$COMMIT_TRAILER" || die "commit failed"
# Lanes may edit the same files at the same time (different functions). When dev moved in this lane's files, take dev in now,
# so that CI and the reviewers judge the combined code. A real conflict stops the lane for the lead (then lane_rejoin.sh).
# A full run waits for the heavy lock here, before the candidate is fixed: dev may move meanwhile.
if [[ ${LANE_FULL:-1} != 0 ]] || ! git -C "$W" diff --diff-filter=d --name-only dev...HEAD -- tests | grep -qE "(^|/)test_[^/]*\.py$"; then heavy_for lane_ci "$S" "$W" tests; fi
synced=; tip=$(git -C "$W" rev-parse HEAD)
if ! git -C "$W" merge-base --is-ancestor "$(lane_base)" HEAD; then
    git -C "$W" merge -q --no-edit dev > /dev/null 2>&1 || { x=$(git -C "$W" diff --name-only --diff-filter=U | tr "\n" " "); git -C "$W" merge --abort; echo "SYNC_CONFLICT $S $x"; exit 1; }
    synced=1; echo "SYNCED $S with dev $(git -C "$R" rev-parse --short dev)"
fi
snapshot
before=$candidate
unused "$L" "$receipt"
set -C
rc=0
unset PYTEST_ADDOPTS
targets=("$W/tests"); if [[ ${LANE_FULL:-1} == 0 ]]; then mapfile -t ft < <(git -C "$W" diff --diff-filter=d --name-only "$dev...$tip" -- tests | grep -E "(^|/)test_[^/]*\.py$"); ((${#ft[@]})) && targets=("${ft[@]/#/$W/}"); fi  # LANE_FULL=0 (owner 2026-12-20): focused lane CI; merge_lane.sh full suite on dev gates the push
if [[ -n $synced && ${LANE_FULL:-1} == 0 && -n ${SYNC_TESTS:-} ]]; then read -ra ft <<< "$SYNC_TESTS"; targets=("${ft[@]/#/$W/}"); fi  # combined code: the lane's whole focused set again
guards=$(guard_tests "$W" "$dev" "${targets[@]}")
[[ -z $guards ]] || mapfile -t -O "${#targets[@]}" targets <<< "$guards"
heavy_for lane_ci "$S" "$W" "${targets[@]}"
"$PY" "$(dirname -- "$0")/pt_shards.py" --root "$W" --log "$L" "${targets[@]}" > /dev/null 2>&1 || rc=$?
echo "FULL $S $tip rc=$rc scope=$( [[ ${targets[0]} == "$W/tests" ]] && echo full || echo focused:${#targets[@]} ) $(tail -n1 "$L")"
(( rc == 0 )) || exit "$rc"
snapshot
[[ $before == "$candidate" ]] || die "Candidate changed during CI"
evidence
check_dev
printf '%s\n' "$record" > "$receipt"
