#!/usr/bin/env bash
# lane_reci.sh suffix : CI-only rerun (no commit) after merging dev into a clean lane; full non-live + receipt, same as lane_ci.sh after its commit.
source "$(dirname -- "$0")/peer_common.sh" || exit 2
(( $# == 1 )) || die "Expected suffix"
S=$1; PY=$R/.venv/Scripts/python.exe
N=${REV_COUNT:-2}
lane_lock
ownership
snapshot
before=$candidate
unused "$L" "$receipt"
set -C
rc=0
unset PYTEST_ADDOPTS
targets=("$W/tests"); if [[ ${LANE_FULL:-1} == 0 ]]; then mapfile -t ft < <(git -C "$W" diff --diff-filter=d --name-only "$dev...$tip" -- tests | grep -E "(^|/)test_[^/]*\.py$"); ((${#ft[@]})) && targets=("${ft[@]/#/$W/}"); fi  # LANE_FULL=0 (owner 2026-12-20): focused lane CI; merge_lane.sh full suite on dev gates the push
g1=$W/tests/qualification/test_g1.py; [[ ${targets[0]} == "$W/tests" || " ${targets[*]} " == *" $g1 "* || ! -f $g1 ]] || targets+=("$g1")  # as lane_ci.sh
"$PY" "$(dirname -- "$0")/pt_shards.py" --root "$W" --log "$L" "${targets[@]}" > /dev/null 2>&1 || rc=$?
echo "FULL $S $tip rc=$rc scope=$( [[ ${targets[0]} == "$W/tests" ]] && echo full || echo focused:${#targets[@]} ) $(tail -n1 "$L")"
(( rc == 0 )) || exit "$rc"
snapshot
[[ $before == "$candidate" ]] || die "Candidate changed during CI"
evidence
check_dev
printf '%s\n' "$record" > "$receipt"
