#!/usr/bin/env bash
# suite_gap.sh HHMM [MAX_MIN [RETRY_MIN]]: open one agreed full-suite gap for the lanes and dependency merges waiting in tmp/mergeq, then close it.
# HHMM is the nearest such time: one that is still ahead is waited for (GAP_WAIT), one that has passed opens the gap at once (GAP_LATE).
# It first takes the shared directory lock HEAVY_LOCK (private/lane.private.conf), so no other project runs a suite meanwhile, and
# frees it at the end. Then it needs GAP_MIN_FREE_GB free commit and less than GAP_MAX_CPU percent CPU (lane.conf; else it frees the lock and
# tries again for RETRY_MIN, default 60, then "GAP_SKIPPED"). A suite still running
# after MAX_MIN (default 15) is stopped, so it cannot run into other work (2026-12-24: 39 minutes under load, 7 timeouts);
# the train then keeps its lanes queued (SUITE_STOPPED) instead of refusing them.
# Says what it changed and what it put back: GAP_OPEN, then HOLD_RESTORED / HOLD_REMOVED / HOLD_KEPT. Only requests whose requester
# is alive count as waiting lanes. Prints one line per lane: IN or OUT of dev.
. "$(dirname -- "${BASH_SOURCE[0]}")/merge_gate.sh" || exit 2
set +e
P=$MG_ROOT/_pkg; Q=$MG_Q; R=$MG_R; AT=${1:-}; MAX=${2:-15}; RETRY=${3:-60}
[[ $AT =~ ^([01][0-9]|2[0-3])[0-5][0-9]$ && $MAX =~ ^[0-9]+$ && $RETRY =~ ^[0-9]+$ ]] || { echo "USAGE suite_gap.sh HHMM [MAX_MIN [RETRY_MIN]]"; exit 2; }
ps1(){ powershell -NoProfile -Command "$1" | tr -d '\r'; }
setq(){ printf '%s\n' "$1" > "$Q/hold.new" && mv -f "$Q/hold.new" "$Q/hold"; }
# GAP_CONF and GAP_LOAD name stand-ins for the private conf and the load reading (merge_selftest.sh); GAP_STOP: see mg_stop_suite.
load(){
  if [[ -n ${GAP_LOAD:-} ]]; then "$GAP_LOAD"; return; fi
  # CPU is the share of non-idle time over 5 s. Not LoadPercentage: its spot readings ran 10 to 20 points too high and closed quiet windows (2026-12-27).
  ps1 '$o=Get-CimInstance Win32_OperatingSystem; function Get-Idle { Get-CimInstance Win32_PerfRawData_PerfOS_Processor -Filter "Name='\''_Total'\''" }; $a=Get-Idle; Start-Sleep 5; $b=Get-Idle; "{0} {1}" -f [int]($o.FreeVirtualMemory/1MB*10),[int](100*(1-($b.PercentIdleTime-$a.PercentIdleTime)/($b.Timestamp_Sys100NS-$a.Timestamp_Sys100NS)))'
}
asked(){ local f; for f in "$Q"/*.req "$Q"/*.deps; do [[ -f $f ]] || continue; f=${f##*/}; echo "${f%.*}"; done; }
live(){ local s; for s in $(asked); do mg_req_alive "$s" && echo "$s"; done; }
when(){ [[ $1 =~ ^[0-9]{1,12}$ ]] || return 0; echo " = $(mg_kst "$1")$( (( 10#$1 <= $(date +%s) )) && echo ", already over: nothing is held back")"; }
HEAVY_LOCK=
gap_conf=${GAP_CONF:-$P/private/lane.private.conf}
if [[ ! -r $gap_conf ]] || ! . "$gap_conf" || [[ -z $HEAVY_LOCK ]]; then
  echo "GAP_CONF_BAD $gap_conf: restore the configuration and shared HEAVY_LOCK"; exit 2
fi
held=; opened=; had=; old=; mine=; keep=
me=$(mg_ident); state=$Q/state.gap.$me; who="cognia pid $$ $(date +%H:%M) id $me"
# note FIELD...: what a kill from here on would leave behind (merge_gate.sh, mg_recover_gap). It is written before the change itself.
note(){ mg_state_put "$state" "owner=$me" "heavy=$HEAVY_LOCK" "who=$who" "$@" || { echo "GAP_FAIL cannot write $state. Restore queue write access and retry."; exit 1; }; }
free(){ [[ -n $held ]] && { rm -f "$HEAVY_LOCK/who.txt"; rmdir "$HEAVY_LOCK"; held=; }; }
# restore: put the hold back as it was before the gap, once, and say so. A hold that someone changed during the gap is theirs.
restore(){
  [[ -n $opened ]] || return 0; opened=
  local cur; cur=$(cat "$Q/hold" 2> /dev/null)
  if [[ $cur != "$mine" ]]; then echo "HOLD_KEPT hold is now ${cur:-absent}$(when "$cur"), changed during the gap by someone else: not put back to ${old:-none}"
  elif [[ -n $had ]]; then setq "$old" && echo "HOLD_RESTORED $old$(when "$old")" || { keep=1; echo "HOLD_NOT_RESTORED cannot write $Q/hold, it holds $cur and should hold $old"; }
  else rm -f "$Q/hold"; echo "HOLD_REMOVED no hold existed before the gap"; fi
}
bye(){ restore; free; [[ -n $keep ]] || rm -f "$state"; }
trap bye EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
mg_recover_gap
note
now=$(date +%s); at=$(TZ=$ROUTE_TZ date -d "${AT:0:2}:${AT:2:2}" +%s) || { echo "USAGE suite_gap.sh HHMM [MAX_MIN [RETRY_MIN]]"; exit 2; }
(( at - now > 43200 )) && at=$((at - 86400)); (( now - at > 43200 )) && at=$((at + 86400))
start=$at
(( start >= now )) || start=$now
echo "GAP_START $(mg_kst "$start") (nearest scheduled time $(mg_kst "$at"))"
if (( at > now )); then
  echo "GAP_WAIT the gap opens at $(mg_kst "$at"), $(( (at - now + 59) / 60 )) min from now"
  next=$((SECONDS + MERGE_STATUS_INTERVAL))
  while (( $(date +%s) < at )); do
    if (( SECONDS >= next )); then echo "GAP_WAIT waiting until $(mg_kst "$at"). Restart with another HHMM to change the time."; next=$((SECONDS + MERGE_STATUS_INTERVAL)); fi
    sleep "${GAP_POLL:-10}"
  done
elif (( now - at >= 60 )); then echo "GAP_LATE ${AT:0:2}:${AT:2:2} was $(( (now - at) / 60 )) min ago: the gap opens now"; fi
ok=; next=0; reason="host load"; last=$((SECONDS + RETRY * 60))
while [[ -z $ok ]] && (( SECONDS < last )); do
  if [[ -n $HEAVY_LOCK && -z $held ]]; then
    if ! mkdir "$HEAVY_LOCK" 2>/dev/null; then
      mg_recover_gap
      reason="shared lock $HEAVY_LOCK"
      if (( SECONDS >= next )); then
        echo "GAP_LOCK_WAIT $reason ($(head -n1 "$HEAVY_LOCK/who.txt" 2>/dev/null)). Wait for its owner to release it, up to $RETRY min."
        next=$((SECONDS + MERGE_STATUS_INTERVAL))
      fi
      sleep 2; continue
    fi
    held=1; echo "$who" > "$HEAVY_LOCK/who.txt"
  fi
  reason="host load"
  read -r mem cpu < <(load)
  echo "$(date +%H:%M) lock ${held:-0}, free commit ${mem:-?}/10 GB, CPU ${cpu:-?}%"
  (( ${mem:-0} >= GAP_MIN_FREE_GB * 10 && ${cpu:-100} < GAP_MAX_CPU )) && ok=1 || { free; sleep "$GAP_LOAD_RETRY"; }
done
[[ -n $ok ]] || { echo "GAP_SKIPPED blocked by $reason for $RETRY min. Retry in a quiet window after the shared lock clears."; exit 3; }
mapfile -t lanes < <(live)
for l in $(asked); do
  mg_req_alive "$l" || echo "ORPHAN_REQUEST $l its requester is gone: not part of this gap (the next train sets it aside)"
done
(( ${#lanes[@]} )) || { echo "NO_LANES no waiting merge request in $Q. Queue a reviewed lane before opening a gap."; exit 4; }
declare -A sha; for l in "${lanes[@]}"; do sha[$l]=$(mg_req "$l" sha); done
rc=0; old=$(mg_hold) || rc=$?
if (( rc == 2 )); then mg_hold_bad gap; exit 2; fi
if (( rc == 0 )); then had=1; old=$(cat "$Q/hold"); fi
mine=$(date +%s); note "had=$had" "old=$old" "mine=$mine"; setq "$mine" || { echo "GAP_FAIL cannot write $Q/hold. Restore queue write access and retry."; exit 1; }
opened=1; end=$((SECONDS + MAX * 60)); next=$((SECONDS + MERGE_STATUS_INTERVAL))
echo "GAP_OPEN hold ${old:-none}$(when "$old") lowered to $mine for lanes: ${lanes[*]}; the gap closes when they have a result, or after $MAX min"
while [[ -n $(live) ]]; do
  if (( SECONDS > end )); then
    now=$(date +%s)
    # Make the stop visible before stopping the suite process.
    printf '%s\n' "$now" > "$Q/suite-stopped.new" && mv -f "$Q/suite-stopped.new" "$Q/suite-stopped" ||
      { echo "GAP_STOP_FAIL: restore write access to $Q so the train can recognize the stop"; exit 1; }
    cur=$(cat "$Q/hold" 2>/dev/null)
    if [[ $cur == "$mine" ]] && (( 10#${old:-0} <= now )); then
      retry_at=$((now + (RETRY > 0 ? RETRY : 1) * 60))
      if setq "$retry_at"; then opened=; echo "HOLD_RETRY until $(mg_kst "$retry_at") to keep suites outside this gap"; fi
    fi
    restore
    mg_stop_suite > /dev/null || { echo "GAP_STOP_FAIL: check the suite processes and stop the running train suite before leaving the gap"; exit 1; }
    echo "$(date +%H:%M) STOPPED after $MAX minutes: the running suite of the merge train was stopped, lanes still queued: $(live | tr '\n' ' ')"; break
  fi
  if (( SECONDS >= next )); then echo "GAP_RUNNING: waiting for queued lanes to finish or the $MAX min limit"; next=$((SECONDS + MERGE_STATUS_INTERVAL)); fi
  sleep "${GAP_POLL:-10}"
done
restore; sleep "${GAP_SETTLE:-30}"
echo "$(date +%H:%M) hold $(cat "$Q/hold" 2> /dev/null || echo none), dev $(git -C "$R" rev-parse --short dev)"
# IN: dev holds the commit that the request recorded as reviewed.
for l in "${lanes[@]}"; do git -C "$R" merge-base --is-ancestor "${sha[$l]:-lane/$l}" dev 2> /dev/null && echo "IN $l" || echo "OUT $l"; done
