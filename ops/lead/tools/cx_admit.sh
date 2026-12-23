#!/usr/bin/env bash
# cx_admit.sh suffix: staggers cx lane starts (lane.conf CX_ADMIT_GAP / CX_PACE_CAP) so parallel chains do not burst past the owner's cx pace cap.
T=$(dirname -- "$0"); B=D:/Engram2/workspace/_pkg/briefs; source "$T/lane.conf"
L=$B/.cx_admit.lock; S=${1:-?}
cxpace() { peerhub diag --plan 2>/dev/null | awk '/^cx X-7D/{gsub(/\+/,"",$5); print $5}'; }
while :; do
    if mkdir "$L" 2>/dev/null; then
        last=$(cat $B/.cx_admit.last 2>/dev/null || echo 0); now=$(date +%s); v=$(cxpace)
        if (( now - last >= CX_ADMIT_GAP )) && [[ -n $v ]] && awk -v v="$v" -v c="$CX_PACE_CAP" 'BEGIN{exit !(v<=c)}'; then
            echo "$now" > $B/.cx_admit.last; echo "$(date +%H:%M) $S pace=$v" >> $B/cx_admit.log; rmdir "$L"; echo "CX_ADMIT pace=$v"; exit 0
        fi; rmdir "$L"
    elif [[ -n $(find "$L" -maxdepth 0 -mmin +10 2>/dev/null) ]]; then rmdir "$L" 2>/dev/null
    fi; sleep 120
done
