#!/usr/bin/env bash
# cx_admit.sh suffix: staggers cx lane starts (lane.conf CX_ADMIT_GAP / CX_PACE_CAP) so parallel chains do not burst past the owner's cx pace cap.
# A wait at the cap ends after CX_WAIT_MAX (exit 7, route_cx_held).
# Holds cx implementers only: with another family in WAVE_PROFILE it returns at once. The pace comes from peer_route.sh (plan JSON).
T=$(dirname -- "$0"); B={{PACKAGE}}/briefs; source "$T/peer_route.sh"
[[ -n ${WAVE_PROFILE:-} ]] || route_defaults || exit 2
CX_ADMIT_GAP=$(route_value CX_ADMIT_GAP) || { echo "$CX_ADMIT_GAP"; exit 2; }
L=$B/.cx_admit.lock; S=${1:-?}
[[ $WAVE_PROFILE == cx.* ]] || { echo "CX_ADMIT skip $WAVE_PROFILE"; exit 0; }
CX_HELD_SINCE=
while :; do
    if mkdir "$L" 2>/dev/null; then
        last=$(cat $B/.cx_admit.last 2>/dev/null || echo 0); now=$(date +%s); rc=0; v=$(route_cx_pace) || rc=$?
        if (( rc == 0 && now - last >= CX_ADMIT_GAP )); then
            echo "$now" > $B/.cx_admit.last; echo "$(date +%H:%M) $S pace=$v" >> $B/cx_admit.log; rmdir "$L"; echo "CX_ADMIT pace=$v"; exit 0
        fi; rmdir "$L"
        if (( rc == 2 )); then echo "$v"; exit 2; fi
        if (( rc )); then route_cx_held CX_ADMIT_WAIT "$S" "$v" 120 || exit $?; sleep "$CX_NAP"; continue; fi
        CX_HELD_SINCE=
        echo "CX_ADMIT_WAIT $S pace=$v. Admission requires a readable plan at or below the cap and $CX_ADMIT_GAP seconds since the last cx start."
    elif [[ -n $(find "$L" -maxdepth 0 -mmin +10 2>/dev/null) ]]; then rmdir "$L" 2>/dev/null
    else echo "CX_ADMIT_WAIT $S: another admission owns $L. Retry when it releases the lock."; fi
    sleep 120
done
