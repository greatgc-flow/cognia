#!/usr/bin/env bash
# peer_slot.sh (sourced): limits how many asks of one provider run at the same time, over all lanes and design asks.
# CX_SLOTS or AG_SLOTS=<n> in lane.conf or private/lane.private.conf; no value = no limit. Read again while waiting, so a change works at once.
# slot_take PROVIDER sets SLOT_DIR (empty without a limit); slot_free gives it back. A slot whose shell is gone is taken over.
SLOT_ROOT=${SLOT_ROOT:-D:/Engram2/workspace/_pkg/tmp/mergeq}; SLOT_CONF=${SLOT_CONF:-D:/Engram2/workspace/_pkg/tools/lane.conf}; SLOT_DIR=
slot_take() {
    local name=${1^^}_SLOTS n i d pid; SLOT_DIR=
    while :; do
        n=$( . "$SLOT_CONF" >/dev/null 2>&1; printf %s "${!name:-}" ); [[ $n =~ ^[1-9][0-9]*$ ]] || return 0
        for ((i=1; i<=n; i++)); do
            d=$SLOT_ROOT/$1-slot.$i
            if mkdir "$d" 2>/dev/null; then echo "$BASHPID" > "$d/pid"; SLOT_DIR=$d; return 0; fi
            pid=$(cat "$d/pid" 2>/dev/null) || continue
            [[ -z $pid ]] || kill -0 "$pid" 2>/dev/null || { rm -f "$d/pid"; rmdir "$d" 2>/dev/null; } || true
        done
        sleep "${SLOT_POLL:-10}"
    done
}
slot_free() { [[ -z $SLOT_DIR ]] || { rm -f "$SLOT_DIR/pid"; rmdir "$SLOT_DIR" 2>/dev/null; } || true; SLOT_DIR=; }
