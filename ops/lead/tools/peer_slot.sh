#!/usr/bin/env bash
# peer_slot.sh (sourced): what every peer ask shares: the hold, the slot of its provider and the line that names the base rules.
# Hold: SLOT_ROOT/ask-hold holds an epoch second; no new ask starts before it (a gap for a PeerHub upgrade; remove the file to end it).
# Slots: CC_SLOTS, CX_SLOTS, AG_SLOTS=<n> limit how many asks of one provider run at the same time, over all lanes and design asks; empty or 0 =
# no limit. A temporary value gets <key>_UNTIL="YYYY-MM-DD HH:MM" (ROUTE_TZ) beside it and ends by itself. Both are read again while waiting.
# slot_take PROVIDER [JOB] sets SLOT_DIR (empty without a limit); slot_free gives it back. A slot whose shell is gone is taken over.
# It says on stderr what it waits for, at once and every ASK_SAY seconds. 75 = no slot within SLOT_WAIT_MAX, 2 = a setting cannot be read.
SLOT_ROOT=${SLOT_ROOT:-{{PACKAGE}}/tmp/mergeq}; SLOT_CONF=${SLOT_CONF:-{{PACKAGE}}/tools/lane.conf}; SLOT_DIR=
base_rules_line() { echo "The workspace base rules apply. If they are not in your context yet, read them once before you start: $1"; }
_slot_count() {  # prints the limit of key $1, nothing when there is none
    . "$SLOT_CONF" > /dev/null || return 2
    local n=${!1:-} until=$1_UNTIL end; until=${!until:-}
    [[ $n =~ ^(0|[1-9][0-9]?)?$ ]] || return 2
    if [[ -n $until ]]; then
        [[ $until =~ ^20[0-9]{2}-[0-9]{2}-[0-9]{2}\ [0-9]{2}:[0-9]{2}$ ]] || return 2
        end=$(TZ=${ROUTE_TZ:-KST-9} date -d "$until" +%s 2> /dev/null) || return 2
        (( $(date +%s) < end )) || return 0
    fi
    (( ${n:-0} == 0 )) || echo "$n"
}
slot_take() {
    local job=${2:-ask} n i d pid until why t0=$SECONDS next=$SECONDS; SLOT_DIR=
    while :; do
        until=; [[ ! -s $SLOT_ROOT/ask-hold ]] || read -r until < "$SLOT_ROOT/ask-hold" || true; [[ -z $until || $until =~ ^[1-9][0-9]{8,10}$ ]] || { echo "ASK_HOLD_BAD $job: $SLOT_ROOT/ask-hold holds no epoch second" >&2; return 2; }
        if [[ -n $until ]] && (( $(date +%s) < until )); then
            why="ASK_HOLD $job: waits until $(date -d "@$until" '+%m-%d %H:%M') ($SLOT_ROOT/ask-hold)"; t0=$SECONDS
        else
            n=$(_slot_count "${1^^}_SLOTS") || { echo "ASK_SLOT_BAD $job: ${1^^}_SLOTS or its _UNTIL in the lane settings cannot be read" >&2; return 2; }
            [[ -n $n ]] || return 0
            mkdir -p "$SLOT_ROOT" || return 2
            for ((i=1; i<=n; i++)); do
                d=$SLOT_ROOT/$1-slot.$i
                if mkdir "$d" 2>/dev/null; then echo "$BASHPID" > "$d/pid" || { rmdir "$d"; return 2; }; SLOT_DIR=$d; return 0; fi
                pid=$(cat "$d/pid" 2>/dev/null) || pid=
                if [[ -n $pid ]]; then ! kill -0 "$pid" 2>/dev/null || continue
                else [[ -n $(find "$d" -maxdepth 0 -mmin +1 2> /dev/null) ]] || continue; fi  # its shell died before it wrote the pid
                rm -f "$d/pid"; if rmdir "$d" 2>/dev/null; then continue 2; fi
            done
            why="ASK_WAIT $job: all $n $1 slots are busy (${1^^}_SLOTS)"
        fi
        if (( SECONDS >= next )); then echo "$why" >&2; next=$((SECONDS + ${ASK_SAY:-300})); fi
        (( SECONDS - t0 < ${SLOT_WAIT_MAX:-7200} )) || { echo "ASK_SLOT_TIMEOUT $job: no free $1 slot in $((SECONDS - t0)) s" >&2; return 75; }
        sleep "${SLOT_POLL:-10}" || return 2
    done
}
slot_free() { [[ -z $SLOT_DIR ]] || { rm -f "$SLOT_DIR/pid"; rmdir "$SLOT_DIR" 2>/dev/null; } || true; SLOT_DIR=; }
