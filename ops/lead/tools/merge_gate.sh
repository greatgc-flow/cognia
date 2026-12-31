#!/usr/bin/env bash
# merge_gate.sh: sourced by merge_lane.sh, merge_after.sh, merge_deps.sh, hand_lane.sh, suite_gap.sh and wait_merged.sh.
# One place for: where the repo, the briefs and the merge queue are; the approval rule of the merge train; the queue lock; the hold;
# the shared heavy lock of every full suite (the lane tools source it for that too, through peer_common.sh).
# The paths default to this workspace. MERGE_REPO, MERGE_BRIEFS and MERGE_QUEUE point a test at a throwaway copy (merge_selftest.sh).
MG_T=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P) || return 2
if command -v cygpath > /dev/null; then MG_T=$(cygpath -m "$MG_T") || return 2; fi
MG_ROOT=${MG_T%/*/*}  # the tools live in ROOT/_pkg/tools; MG_T has the drive form that other tools look for in the process list
MG_R=${MERGE_REPO:-$MG_ROOT/cognia}; MG_B=${MERGE_BRIEFS:-$MG_ROOT/_pkg/briefs}; MG_Q=${MERGE_QUEUE:-$MG_ROOT/_pkg/tmp/mergeq}
MG_POLL=${MERGE_POLL:-20}

MG_CONF=${LANE_CONF:-$MG_T/lane.conf}
if [[ ! -r $MG_CONF ]] || ! . "$MG_CONF"; then
  echo "MERGE_CONF_BAD $MG_CONF: restore the shared merge policy"; return 2
fi
if [[ ! ${REVIEW_PASS:-} =~ ^([1-9][0-9]?|100)$ || ! ${MERGE_CLASSES:-} ||
      ! ${MERGE_DEFAULT_CLASS:-} || ! ${ROUTE_TZ:-} ||
      ! ${MERGE_STATUS_INTERVAL:-} =~ ^[1-9][0-9]*$ || ! ${MERGE_WAIT_MAX:-} =~ ^[1-9][0-9]*$ ]]; then
  echo "MERGE_CONF_BAD $MG_CONF: repair review, path, time and wait settings"; return 2
fi
for MG_KEY in CI_WAIT_MAX HEAVY_WAIT_MAX MERGE_LOCK_GRACE SUITE_SHARDS GAP_MIN_FREE_GB GAP_MAX_CPU GAP_LOAD_RETRY; do
  [[ ${!MG_KEY:-} =~ ^[1-9][0-9]*$ ]] || { echo "MERGE_CONF_BAD $MG_CONF: set $MG_KEY to a whole number above 0"; return 2; }
done

mg_kst(){ TZ=$ROUTE_TZ date -d "@$1" '+%Y-%m-%d %H:%M %Z'; }
mg_short(){ echo "${1:0:7}"; }

# --- process identity: PID-WINPID-START (epoch second). A bare pid is not proof: pids are reused, and a second Git Bash install
# does not see the pids of the first. mg_ident_alive fails only when the recorded process is provably gone.
mg_ident(){
  local p=${1:-$$} win=0 start
  start=$(stat -c %Y "/proc/$p" 2> /dev/null) || return 1
  [[ ! -r /proc/$p/winpid ]] || read -r win < "/proc/$p/winpid"
  echo "$p-${win:-0}-$start"
}
mg_ident_alive(){
  local p w t rows st  # an identity that cannot be read or judged counts as alive
  [[ $1 =~ ^([0-9]+)-([0-9]+)-([0-9]+)$ ]] || return 0
  p=${BASH_REMATCH[1]}; w=${BASH_REMATCH[2]}; t=${BASH_REMATCH[3]}
  if [[ $(mg_ident "$p") == "$1" ]]; then
    st=$(cat "/proc/$p/stat" 2> /dev/null)
    [[ ${st##*) } != Z* ]]; return  # a killed process that its parent has not collected yet is gone
  fi
  # Not a process of this Git Bash. It may belong to another install: then Windows lists its pid as a bash (or hides the name),
  # under a number that /proc here does not know, or knows from no later than the recorded start when this install launched it.
  # A process that got the Windows pid after the owner ended started later.
  rows=$(ps -W 2> /dev/null) && [[ $rows == *WINPID* ]] || return 0
  p=$(awk -v w="$w" '{ sub(/^[A-Z] /, "  ") } $4 == w && /bash([.]exe)?$|[*][*][*]/ { print $1; exit }' <<< "$rows")
  [[ -n $p ]] || return 1
  st=$(stat -c %Y "/proc/$p" 2> /dev/null) || return 0
  (( st <= t ))
}
# mg_owner_alive LOCKDIR: LOCKDIR/pid is the bare pid (other readers use it), LOCKDIR/owner its identity.
mg_owner_alive(){
  local pid id
  pid=$(cat "$1/pid" 2> /dev/null); [[ -n $pid ]] || return 1
  id=$(cat "$1/owner" 2> /dev/null)
  if [[ $id == "$pid"-* ]]; then mg_ident_alive "$id"; else kill -0 "$pid" 2> /dev/null; fi
}

# --- requests: tmp/mergeq/SUFFIX.req = line 1 the merge title, then sha= (reviewed commit), need=, pid= and owner= (requester and its identity), born=.
# SUFFIX.deps has the same form: a dependency merge that merge_deps.sh does itself. A train never takes it, a gap opens for both.
mg_req(){
  local f=$MG_Q/$1.req; [[ -f $f ]] || f=$MG_Q/$1.deps
  sed -n "2,\$s/^$2=//p" "$f" 2> /dev/null | head -n 1
}
mg_req_alive(){
  local p id; p=$(mg_req "$1" pid); [[ -n $p ]] || return 1
  id=$(mg_req "$1" owner)
  if [[ $id == "$p"-* ]]; then mg_ident_alive "$id"; else kill -0 "$p" 2> /dev/null; fi
}

# --- hold: tmp/mergeq/hold holds an epoch second; no full suite starts before it.
mg_hold(){
  local h
  [[ -e $MG_Q/hold || -L $MG_Q/hold ]] || return 1
  [[ -f $MG_Q/hold && -r $MG_Q/hold ]] && h=$(cat -- "$MG_Q/hold" 2>/dev/null) &&
    [[ $h =~ ^[0-9]{1,12}$ ]] || return 2
  echo "$((10#$h))"
}
mg_hold_bad(){ echo "HOLD_BAD $1 $MG_Q/hold is unreadable or malformed. Replace it with one epoch second or remove it to release the wait."; }
mg_hold_wait(){
  local h rc now seen= next=0
  while :; do
    mg_recover_gap  # a killed gap leaves its lowered hold
    now=$(date +%s); rc=0; h=$(mg_hold) || rc=$?
    if (( rc == 2 )); then
      if [[ $seen != bad ]] || (( SECONDS >= next )); then
        mg_hold_bad "$1"; seen=bad; next=$((SECONDS + MERGE_STATUS_INTERVAL))
      fi
    elif (( rc == 1 || h <= now )); then
      if [[ -n $seen ]]; then echo "HOLD_OVER $1 at $(mg_kst "$now")"
      elif (( rc == 0 )); then
        echo "HOLD_PAST $1 hold $h = $(mg_kst "$h") ended $(( (now - h) / 60 )) min ago: the suite starts without waiting (for a new hold write an epoch second to $MG_Q/hold)"
      fi
      return 0
    elif [[ $seen != "$h" ]] || (( SECONDS >= next )); then
      echo "HOLD_WAIT $1 no suite before $(mg_kst "$h") (epoch $h in $MG_Q/hold, $(( (h - now + 59) / 60 )) min from now); the wait ends then, or earlier when suite_gap.sh opens a gap or the file is edited or removed"
      seen=$h; next=$((SECONDS + MERGE_STATUS_INTERVAL))
    fi
    sleep "$MG_POLL"
  done
}

# --- queue lock: tmp/mergeq/lock/pid = the process that runs the train (or merge_deps.sh).
# mg_lock_reclaim WHO: free the lock of an owner that is provably gone. The reclaim folder lets one waiter do it, and only for the owner it judged.
mg_lock_reclaim(){
  local d=$MG_Q/lock pid age now; now=$(date +%s)
  mg_owner_alive "$d" && return 1
  pid=$(cat "$d/pid" 2> /dev/null); age=$(( now - $(stat -c %Y "$d" 2> /dev/null || echo "$now") ))
  [[ -n $pid ]] || (( age > MERGE_LOCK_GRACE )) || return 1  # a lock without a pid is normal for an instant only
  if ! mkdir "$d/reclaim" 2> /dev/null; then
    (( now - $(stat -c %Y "$d/reclaim" 2> /dev/null || echo "$now") <= MERGE_LOCK_GRACE )) || rmdir "$d/reclaim" 2> /dev/null
    return 1
  fi
  if [[ $(cat "$d/pid" 2> /dev/null) != "$pid" ]] || mg_owner_alive "$d"; then rmdir "$d/reclaim"; return 1; fi
  if [[ -n $pid ]]; then echo "LOCK_RECLAIMED $1 pid $pid held the queue lock and is gone"
  else echo "LOCK_RECLAIMED $1 the queue lock had no owner for $age s"; fi
  rm -f "$d/pid" "$d/owner"; rmdir "$d/reclaim"; rmdir "$d" 2> /dev/null
}
# mg_lock_take WHO [each-poll command]: returns with the lock held, periodically naming its owner.
mg_lock_take(){
  local who=$1 each=${2:-} owner told=- h next=0
  until mkdir "$MG_Q/lock" 2> /dev/null; do
    [[ -d $MG_Q/lock ]] || { echo "LOCK_UNAVAILABLE $who: restore write access to $MG_Q and retry"; return 1; }
    owner=$(cat "$MG_Q/lock/pid" 2> /dev/null)
    if [[ $told != "$owner" ]] || (( SECONDS >= next )); then
      h=$(mg_hold) && (( h > $(date +%s) )) && h=", no suite before $(mg_kst "$h")" || h=
      echo "QUEUED $who behind pid ${owner:-unknown} (lanes in its suite: $(cut -d' ' -f2- "$MG_Q/candidate" 2> /dev/null || echo "none yet")$h); the wait ends with its result for $who or when it releases the lock. Follow the owner log for progress."
      told=$owner; next=$((SECONDS + MERGE_STATUS_INTERVAL))
    fi
    sleep "$MG_POLL"; [[ -z $each ]] || "$each"
    mg_lock_reclaim "$who"
  done
  if ! { mg_ident > "$MG_Q/lock/owner" && echo $$ > "$MG_Q/lock/pid"; }; then
    rm -f "$MG_Q/lock/owner"; rmdir "$MG_Q/lock" 2>/dev/null
    echo "LOCK_UNAVAILABLE $who: restore write access to $MG_Q/lock/pid and retry"; return 1
  fi
}
mg_lock_free(){
  [[ $(cat "$MG_Q/lock/pid" 2> /dev/null) == "$$" ]] || return 0
  rm -f "$MG_Q/state.suite.$(mg_ident)" "$MG_Q/lock/pid" "$MG_Q/lock/owner"; rmdir "$MG_Q/lock" 2> /dev/null; return 0
}

# --- heavy lock: every full suite takes the directory lock HEAVY_LOCK (private/lane.private.conf), shared with other projects, and starts
# only on a quiet host. HEAVY_LOCK/who.txt names the holder and only the holder removes it; a lock of someone else is waited for, never
# removed. GAP_CONF and GAP_LOAD name stand-ins for the private conf and the load reading (merge_selftest.sh).
MG_HEAVY=; MG_HEAVY_WHO=; MG_HEAVY_WHY=; MG_HEAVY_STATE=; MG_HEAVY_WAITING=
mg_heavy_conf(){
  local conf=${GAP_CONF:-$MG_ROOT/_pkg/private/lane.private.conf}
  HEAVY_LOCK=
  if [[ ! -r $conf ]] || ! . "$conf" || [[ -z $HEAVY_LOCK ]]; then echo "GAP_CONF_BAD $conf: restore the configuration and shared HEAVY_LOCK"; return 2; fi
}
mg_load(){
  if [[ -n ${GAP_LOAD:-} ]]; then "$GAP_LOAD"; return; fi
  # CPU is the share of non-idle time over 5 s. Not LoadPercentage: its spot readings ran 10 to 20 points too high and closed quiet windows (2026-12-27).
  powershell -NoProfile -Command '$o=Get-CimInstance Win32_OperatingSystem; function Get-Idle { Get-CimInstance Win32_PerfRawData_PerfOS_Processor -Filter "Name='\''_Total'\''" }; $a=Get-Idle; Start-Sleep 5; $b=Get-Idle; "{0} {1}" -f [int]($o.FreeVirtualMemory/1MB*10),[int](100*(1-($b.PercentIdleTime-$a.PercentIdleTime)/($b.Timestamp_Sys100NS-$a.Timestamp_Sys100NS)))' | tr -d '\r'
}
mg_heavy_who(){ echo "cognia $1${2:+ $2} pid $$ $(date +%H:%M) id $(mg_ident)"; }
# The open gap of suite_gap.sh holds the lock for the merge queue: it names its own who.txt in tmp/mergeq/heavy.grant.
mg_heavy_covered(){
  local who; who=$(cat "$MG_Q/heavy.grant" 2> /dev/null) || return 1
  [[ -n $who && $who == "$(cat "$HEAVY_LOCK/who.txt" 2> /dev/null)" ]] && mg_ident_alive "${who##* id }"
}
mg_held_off(){ local h rc=0; h=$(mg_hold) || rc=$?; (( rc == 2 || (rc == 0 && h > $(date +%s)) )); }
# mg_heavy_blocked NAME: the lane check NAME is alive and waits for the lock, so whoever holds it must not wait for that check.
mg_heavy_blocked(){ local id; id=$(cat "$MG_Q/heavy.wait.$1" 2> /dev/null); [[ -n $id ]] && mg_ident_alive "$id"; }
# mg_full_suite ROOT PATH...: true when a PATH is the whole tests folder of ROOT.
mg_full_suite(){ local root=$1 p; shift; for p in "$@"; do p=${p%/}; [[ $p != tests && $p != "$root/tests" ]] || return 0; done; return 1; }
mg_heavy_free(){
  if [[ -n $MG_HEAVY && $(cat "$MG_HEAVY/who.txt" 2> /dev/null) == "$MG_HEAVY_WHO" ]]; then rm -f "$MG_HEAVY/who.txt"; rmdir "$MG_HEAVY"; fi
  MG_HEAVY=
  if [[ -n $MG_HEAVY_STATE ]]; then rm -f "$MG_HEAVY_STATE"; MG_HEAVY_STATE=; fi
  if [[ -n $MG_HEAVY_WAITING ]]; then rm -f "$MG_HEAVY_WAITING"; MG_HEAVY_WAITING=; fi
}
# mg_heavy_take TAG SECONDS WHO MODE NAME: 0 = the lock is held (or, MODE queue, the open gap holds it); 1 = not within SECONDS
# (MG_HEAVY_WHY says what blocked); 2 = no usable configuration. MODE queue: a train or dependency merge, which also keeps to the hold;
# check: a lane check; gap: suite_gap.sh, which records its own state. Waits say TAG_LOCK_WAIT or show the load reading.
mg_heavy_take(){
  local tag=$1 secs=$2 who=$3 mode=$4 name=$5 mem cpu last next=0 holder
  [[ -z $MG_HEAVY ]] || return 0
  mg_heavy_conf || return 2
  MG_HEAVY_WHO=$who
  if [[ $mode != gap ]]; then  # what a hard kill would leave behind (mg_recover_gap)
    MG_HEAVY_STATE=$MG_Q/state.heavy.$(mg_ident)
    mkdir -p "$MG_Q" && mg_state_put "$MG_HEAVY_STATE" "owner=$(mg_ident)" "heavy=$HEAVY_LOCK" "who=$who" ||
      { MG_HEAVY_WHY="unwritable $MG_Q"; MG_HEAVY_STATE=; return 1; }
  fi
  MG_HEAVY_WHY="host load"; last=$((SECONDS + secs))
  while (( SECONDS < last )); do
    if [[ $mode == queue ]]; then
      if mg_heavy_covered; then echo "HEAVY_COVERED $name: the open gap holds the lock ($(cat "$HEAVY_LOCK/who.txt"))"; mg_heavy_free; return 0; fi
      if mg_held_off; then mg_hold_wait "$name"; last=$((SECONDS + secs)); continue; fi
    fi
    if ! mkdir "$HEAVY_LOCK" 2> /dev/null; then
      mg_recover_gap
      holder=$(head -n 1 "$HEAVY_LOCK/who.txt" 2> /dev/null)
      MG_HEAVY_WHY="shared lock $HEAVY_LOCK (${holder:-holder not named})"
      if (( SECONDS >= next )); then
        echo "${tag}_LOCK_WAIT $MG_HEAVY_WHY. Wait for its owner to release it, up to $(( (secs + 59) / 60 )) min."
        next=$((SECONDS + MERGE_STATUS_INTERVAL))
      fi
    elif ! echo "$who" > "$HEAVY_LOCK/who.txt"; then
      rmdir "$HEAVY_LOCK"; MG_HEAVY_WHY="unwritable $HEAVY_LOCK/who.txt"; break
    else
      MG_HEAVY=$HEAVY_LOCK; MG_HEAVY_WHY="host load"
      read -r mem cpu < <(mg_load)
      echo "$(date +%H:%M) lock 1, free commit ${mem:-?}/10 GB, CPU ${cpu:-?}%"
      if (( ${mem:-0} >= GAP_MIN_FREE_GB * 10 && ${cpu:-100} < GAP_MAX_CPU )); then
        [[ -z $MG_HEAVY_WAITING ]] || rm -f "$MG_HEAVY_WAITING"; MG_HEAVY_WAITING=
        return 0
      fi
      rm -f "$HEAVY_LOCK/who.txt"; rmdir "$HEAVY_LOCK"; MG_HEAVY=
    fi
    if [[ $mode == check && -z $MG_HEAVY_WAITING ]]; then MG_HEAVY_WAITING=$MG_Q/heavy.wait.$name; mg_ident > "$MG_HEAVY_WAITING"; fi
    if [[ $MG_HEAVY_WHY == "host load" ]]; then sleep "$GAP_LOAD_RETRY"; else sleep "${GAP_POLL:-2}"; fi
  done
  mg_heavy_free; return 1
}

# --- leftovers of a hard kill (kill -9, power loss), which runs no trap. A tool writes what it is about to change to
# tmp/mergeq/state.KIND.IDENT and removes the file at its normal end; a file whose IDENT is provably gone is a leftover:
#   gap    suite_gap.sh: the hold it replaced and the heavy lock it took
#   heavy  a train, dependency merge or lane check: the heavy lock it took
#   deps   merge_deps.sh: its worktree and the .venv that may follow the candidate lock
#   suite  a train that runs its suite now; the heavy lock of a killed gap stays until that suite ends
# Recovery only puts things back. It never merges, fast-forwards or pushes; a killed merge is asked for again.
mg_state(){ sed -n "s/^$2=//p" "$1" 2> /dev/null | head -n 1; }
mg_state_put(){ local f=$1; shift; printf '%s\n' "$@" > "$f.new" && mv -f "$f.new" "$f"; }
# mg_left KIND: the state files of KIND whose writer is gone (.c = claimed by a recovery that was killed itself).
mg_left(){
  local f
  for f in "$MG_Q/state.$1".*; do
    [[ $f =~ \.([0-9]+-[0-9]+-[0-9]+)(\.c|\.new)?$ ]] || continue
    mg_ident_alive "${BASH_REMATCH[1]}" && continue
    if [[ $f == *.new ]]; then rm -f "$f"; else echo "$f"; fi
  done
}
# mg_stop_suite: stop the full suites that run in the worktrees of the merge train (merge-train, merge-train-deps) of this repo and
# print their pids. Fails when Windows cannot list the processes. GAP_STOP names a stand-in (merge_selftest.sh).
mg_stop_suite(){
  if [[ -n ${GAP_STOP:-} ]]; then "$GAP_STOP"; return; fi
  local root=$MG_R/.worktrees/merge-train out rc=0
  if command -v cygpath > /dev/null; then root=$(cygpath -m "$root") || return 1; fi
  root=${root,,}; root=${root//\'/\'\'}
  out=$(powershell -NoProfile -Command "\$root = '$root'"'
    try { $all = Get-CimInstance Win32_Process -ErrorAction Stop } catch { exit 1 }
    $all | ? { $_.Name -eq "python.exe" -and $_.CommandLine -match "pt_shards\.py" -and $_.CommandLine.ToLower().Replace([char]92, [char]47).Contains($root) } |
      % { taskkill /T /F /PID $_.ProcessId *> $null; $_.ProcessId }
    exit 0') || rc=1
  out=${out//$'\r'/}; [[ -z $out ]] || echo "$out"
  return "$rc"
}
# mg_suite_live: 0 while a train runs its suite. A train killed outright leaves its suite running with nobody to read the result:
# that suite is stopped here, unless a living train has one in the same worktrees.
mg_suite_live(){
  local f dead= live= pids
  while IFS= read -r f; do rm -f "$f"; dead=1; done < <(mg_left suite)
  for f in "$MG_Q"/state.suite.*; do [[ ! -f $f ]] || live=1; done
  [[ -z $live ]] || return 0
  [[ $dead ]] || return 1
  if ! pids=$(mg_stop_suite 2> /dev/null); then echo "SUITE_NOT_STOPPED a train was killed during its suite and the processes cannot be listed: look for pt_shards.py under $MG_R/.worktrees/merge-train and stop it by hand"
  elif [[ $pids ]]; then echo "SUITE_RECOVERED a killed train left its suite running: stopped (pid $(tr '\n' ' ' <<< "$pids" | sed 's/ *$//'))"; fi
  return 1
}
# mg_suite COMMAND...: run a suite and say so to the recovery.
mg_suite(){
  local rc=0 f; f=$MG_Q/state.suite.$(mg_ident)
  : > "$f"; "$@" || rc=$?
  rm -f "$f"; mg_recover_gap; return "$rc"
}
mg_recover_gap(){
  local f c kind owner mine old had cur heavy who said
  while IFS= read -r f; do
    kind=${f##*/state.}; kind=${kind%%.*}; c=$MG_Q/state.$kind.$(mg_ident).c
    mine=$(mg_state "$f" mine)
    [[ -z $mine ]] && mg_suite_live && continue  # hold done or never changed; the heavy lock waits for the suite
    mv -T "$f" "$c" 2> /dev/null || continue     # one recovery wins
    owner=$(mg_state "$c" owner); heavy=$(mg_state "$c" heavy); who=$(mg_state "$c" who); said=
    [[ -z $who || $(cat "$MG_Q/heavy.grant" 2> /dev/null) != "$who" ]] || rm -f "$MG_Q/heavy.grant"
    if [[ -n $mine ]]; then
      had=$(mg_state "$c" had); old=$(mg_state "$c" old); cur=$(cat "$MG_Q/hold" 2> /dev/null)
      if [[ $cur != "$mine" ]]; then said="hold is ${cur:-absent}, not the value of the gap: kept"
      elif [[ -z $had ]]; then rm -f "$MG_Q/hold"; said="hold removed, none existed before the gap"
      elif mg_state_put "$MG_Q/hold" "$old"; then said="hold restored to $old"
      else echo "GAP_NOT_RECOVERED cannot write $MG_Q/hold, it should hold $old. Restore write access and retry."; mv -T "$c" "$f"; continue; fi
    fi
    if [[ -z $heavy || ! -e $heavy ]]; then :
    elif [[ ! -e $heavy/who.txt ]]; then said+="${said:+; }heavy lock $heavy names no owner: kept, remove it by hand if no suite runs"
    elif [[ $(cat "$heavy/who.txt") != "$who" ]]; then said+="${said:+; }heavy lock has another owner: kept"
    elif mg_suite_live; then
      echo "${kind^^}_RECOVERED killed $kind ${owner%%-*}: ${said:-hold unchanged}; heavy lock stays until the running suite ends"
      mg_state_put "$c" "owner=$owner" "heavy=$heavy" "who=$who" && mv -T "$c" "$f"; continue
    else rm -f "$heavy/who.txt"; rmdir "$heavy" && said+="${said:+; }heavy lock freed" || said+="${said:+; }heavy lock $heavy is not empty: remove it by hand"; fi
    rm -f "$c"; [[ $kind == heavy && -z $said ]] || echo "${kind^^}_RECOVERED killed $kind ${owner%%-*}: ${said:-nothing to put back}"
  done < <(mg_left gap; mg_left heavy)
  return 0
}
# mg_sync ROOT: .venv follows the uv.lock of ROOT. MERGE_SYNC names a stand-in (merge_selftest.sh).
mg_sync(){
  if [[ -n ${MERGE_SYNC:-} ]]; then "$MERGE_SYNC" "$1"; return; fi
  local base; base=$(sed -n 's/^home = //p' "$MG_R/.venv/pyvenv.cfg" | tr -d '\r')
  (cd "$1" && env -u VIRTUAL_ENV UV_PROJECT_ENVIRONMENT="$MG_R/.venv" uv sync --frozen --extra torch --python "$base\\python.exe")
}
# mg_orphan SUFFIX req|deps TOOL: set the request of a requester that is gone aside. It is never merged for it.
mg_orphan(){
  local f=$MG_Q/$1.$2 line
  line="ORPHAN_REQUEST $1 requester pid $(mg_req "$1" pid | grep . || echo unknown) is gone; set aside as $MG_Q/$1.orphan, not merged (ask again with $3)"
  echo "$line" >> "$f"; mv -f "$f" "$MG_Q/$1.orphan"; echo "$line"
}
# mg_recover: called by the holder of the queue lock before it merges anything. Fails when .venv cannot be put back, since a
# suite in a wrong environment proves nothing.
mg_recover(){
  local f s c w lock log i said
  mg_recover_gap; mg_suite_live  # the second also stops the suite of a dead train
  for f in "$MG_Q"/*.deps; do
    [[ -f $f ]] || continue; s=${f##*/}; s=${s%.deps}
    mg_req_alive "$s" || mg_orphan "$s" deps merge_deps.sh
  done
  while IFS= read -r f; do
    s=$(mg_state "$f" lane); c=$(mg_state "$f" candidate); w=$MG_R/.worktrees/merge-train-deps; log=$MG_B/merge-$s.recover.log; said=
    if [[ $(mg_state "$f" venv) == dirty ]]; then
      mg_sync "$MG_R" > "$log" 2>&1 || { echo "VENV_NOT_RESTORED $s was killed during its dependency sync: see $log, run uv sync --frozen in $MG_R and retry"; return 1; }
      said=".venv synced to the dev lock, "
    fi
    if [[ -e $w ]]; then git -C "$MG_R" worktree remove --force "$w" > /dev/null 2>&1 && said+="worktree removed, " || said+="worktree $w not removed, "; fi
    if [[ -n $c ]] && git -C "$MG_R" merge-base --is-ancestor "$c" refs/heads/dev 2> /dev/null; then said+="its tested merge $(mg_short "$c") had already reached dev"
    else said+="nothing of it was merged, ask for it again"; fi
    rm -f "$f"; echo "DEPS_RECOVERED killed dependency merge $s: $said"
  done < <(mg_left deps)
  w=$MG_R/.worktrees/merge-train; c=
  [[ -e $MG_Q/candidate || -e $w/.git ]] || return 0
  read -r c _ 2> /dev/null < "$MG_Q/candidate"
  rm -f "$MG_Q/candidate"  # it would tell wait_merged.sh that a suite is running
  lock=$(git -C "$w" rev-parse --path-format=absolute --git-path index.lock 2> /dev/null)
  if [[ -n $lock ]]; then for ((i = 0; i < 5; i++)); do [[ -e $lock ]] || break; sleep 1; done; rm -f "$lock"; fi
  echo "TRAIN_RECOVERED a train that ended early left ${c:+candidate $(mg_short "$c") and }its worktree: not used, waiting lanes are merged and tested again from dev"
}

# Unclassified paths use the default class. A path can contribute to several classes. Rules match in any letter case (README.md, Dockerfile).
mg_policy(){
  local tip=$1 path c key rc=1 matched nocase lead document non_document documents_only=1
  local -A found=() count=() pattern=()
  MG_MIN=0; MG_CLASSES_HIT=; MG_LINE=; MG_DOCS_ONLY=1
  for c in $MERGE_CLASSES; do
    [[ $c =~ ^[a-z_]+$ ]] || { MG_LINE="MERGE_CONF_BAD $MG_CONF: repair class $c"; return 1; }
    key=MERGE_COUNT_$c; count[$c]=${!key:-}
    key=MERGE_PATH_$c; pattern[$c]=${!key:-}
    rc=0; [[ '' =~ ${pattern[$c]} ]] || rc=$?
    if [[ ! ${count[$c]} =~ ^[1-9]$ || ! ${pattern[$c]} || $rc == 2 ]]; then
      MG_LINE="MERGE_CONF_BAD $MG_CONF: repair count or path rule for $c"; return 1
    fi
  done
  if [[ ! ${count[$MERGE_DEFAULT_CLASS]:-} ]]; then
    MG_LINE="MERGE_CONF_BAD $MG_CONF: define the default class $MERGE_DEFAULT_CLASS"; return 1
  fi
  # An empty NUL-delimited record introduces the Git exit status.
  rc=1; nocase=$(shopt -p nocasematch) || :; shopt -s nocasematch
  while IFS= read -rd '' path; do
    if [[ -z $path ]]; then IFS= read -rd '' rc; break; fi
    matched=; lead=; document=; non_document=
    if [[ ! ${count[documents]:-} || ! ${MERGE_SUITE_FREE:-} || ! $path =~ $MERGE_SUITE_FREE ]]; then
      documents_only=
      MG_DOCS_ONLY=
    elif [[ ${MERGE_SUITE_REQUIRED:-} && $path =~ $MERGE_SUITE_REQUIRED ]]; then
      MG_DOCS_ONLY=
    fi
    # A path with an empty or dot segment is never taken for a lead document.
    if [[ ${MERGE_LEAD_DOCS:-} && $path =~ $MERGE_LEAD_DOCS && ! $path =~ $MERGE_LEAD_TOOLS && ! /$path/ =~ /([.]{0,2})/ ]]; then
      lead=1; document=1
    fi
    for c in $MERGE_CLASSES; do
      [[ $path =~ ${pattern[$c]} ]] || continue
      found[$c]=1; matched=1
      if [[ $c == documents ]]; then
        document=1
      elif [[ ! $lead || $c != release_tooling ]]; then
        non_document=1
      fi
    done
    if [[ ! $matched ]]; then
      found[$MERGE_DEFAULT_CLASS]=1
      [[ $MERGE_DEFAULT_CLASS != documents ]] || document=1
    fi
    [[ $document && ! $non_document ]] || documents_only=
  done < <(git -C "$MG_R" diff --no-renames --name-only -z "refs/heads/dev...$tip" -- 2>/dev/null; printf '\0%s\0' "$?")
  $nocase
  if [[ $rc != 0 ]]; then
    MG_LINE="PATHS_UNREADABLE $(mg_short "$tip"): repair the dev ref and lane history in $MG_R, then retry"; return 1
  fi
  # Grant the lead document classification only once the entire lane qualifies.
  if [[ -z ${found[*]:-} ]]; then
    found[$MERGE_DEFAULT_CLASS]=1
  elif [[ $documents_only && ${count[documents]:-} ]]; then
    found=([documents]=1)
  fi
  for c in $MERGE_CLASSES; do
    [[ ${found[$c]:-} ]] || continue
    MG_CLASSES_HIT+="${MG_CLASSES_HIT:+,}$c=${count[$c]}"
    (( count[$c] <= MG_MIN )) || MG_MIN=${count[$c]}
  done
  if [[ -n ${MERGE_NEED:-} && ! $MERGE_NEED =~ ^[1-9]$ ]]; then
    MG_LINE="MERGE_NEED_BAD $MERGE_NEED: set a count from 1 to 9 or unset MERGE_NEED"; return 1
  fi
  (( ${MERGE_NEED:-0} <= MG_MIN )) || MG_MIN=$MERGE_NEED
  [[ $documents_only && $MG_CLASSES_HIT =~ ^documents=[1-9]$ ]] || MG_DOCS_ONLY=
}

mg_digest(){ local sum; sum=$(sha256sum < "$1" 2>/dev/null) && printf '%s\n' "${sum%% *}"; }

# The round header follows the verified receipt, whose path list has variable length.
mg_round(){
  sed -nE '/^rc=0 evidence=[0-9a-f]{64}\r?$/{n;s/^review_round=([^ ]+) reviewers=([12])\r?$/\1 \2/p;q;}' "$1"
}

# mg_parse FILE [ID]: the one reader of review replies; prints "KIND SCORE [REASON]". An optional REVIEW line (exactly ID when one is given),
# then "VERDICT: approve|changes", then "SCORE: n/100"; the colons are optional. KIND is none (no verdict, or not bound to ID),
# malformed (misplaced, unknown or repeated headers), approve or changes; SCORE is "-" unless exactly one stands in its place.
# REASON is one word that names the defect of the form; a well-formed reply has none.
mg_parse(){
  [[ -r $1 && -f $1 ]] || { echo "none - no_reply_file"; return; }
  awk -v id="${2:-}" '
    { sub(/[ \t\r]+$/, "") }  # a peer may end a line with a Markdown break (two blanks)
    NR == 1 && id != "" && $0 != id { unbound=1; exit }
    NR == 1 && (id != "" || /^REVIEW /) { header=1; next }
    { line=NR-header }
    /^VERDICT([:[:space:]]|$)/ {
      verdicts++
      if (line == 1 && /^VERDICT:? (approve|changes)$/) kind=$2
    }
    /^SCORE([:[:space:]]|$)/ {
      scores++
      if (line == 2 && /^SCORE:? (0|[1-9][0-9]?|100)\/100$/) { split($2, s, "/"); score=s[1] }
    }
    /^REVIEW / { duplicate=1 }
    END {
      if (unbound) why="not_bound_to_this_request"
      else if (!verdicts) why="no_verdict_line"
      else if (verdicts != 1) why=verdicts "_verdict_lines"
      else if (duplicate) why="second_review_line"
      else if (kind == "") why="verdict_line_misplaced_or_unknown"
      if (unbound || !verdicts) kind="none"
      else if (why != "") kind="malformed"
      if (unbound || scores != 1) score=""
      if (why == "" && score == "") why=(!scores ? "no_score_line" : scores > 1 ? scores "_score_lines" : "score_line_misplaced_or_unknown")
      print kind, (score != "" ? score : "-") (why != "" ? " " why : "")
    }
  ' "$1"
}
# mg_verdict FILE [ID]: approve only for one approval scored REVIEW_PASS or more. Legacy unscored replies require re-review.
mg_verdict(){
  local kind score
  read -r kind score _ < <(mg_parse "$@")
  if [[ $kind == none ]]; then echo none
  elif [[ $score == - ]]; then echo NO_SCORE
  elif [[ $kind != approve ]]; then echo changes
  elif (( score < REVIEW_PASS )); then echo LOW_SCORE
  else echo approve; fi
}

# mg_why FILE [ID]: " (REASON)" when the form of the reply is defective, else nothing.
mg_why(){ local why; read -r _ _ why < <(mg_parse "$@"); echo "${why:+ ($why)}"; }

# A completed current lane review may reuse a separate kept seat on the same tip.
# A hand receipt binds both its own round and the standard review record at dispatch.
mg_gate(){
  local s=$1 ref=${2:-refs/heads/lane/$1} tip q k bind hash t lane v ok=0 cur=0 asked=0 other= bad=
  local brief=none completed= hn=0 ht= hr= hb= tag= hok=0 sum f seat hand_needed hand_note= round= required
  local -A seen=() hand_seen=()
  MG_SHA=; MG_NEED=; MG_LINE=; MG_NOTE=
  [[ $s =~ ^[A-Za-z0-9][A-Za-z0-9._-]*$ ]] || { MG_LINE="NO_BRANCH $s: provide a valid lane suffix"; return 1; }
  tip=$(git -C "$MG_R" rev-parse --verify -q "$ref^{commit}") ||
    { MG_LINE="NO_BRANCH $s: restore $ref in $MG_R and retry"; return 1; }
  mg_policy "$tip" || return 1
  if [[ -e $MG_B/rev-$s.md || -L $MG_B/rev-$s.md ]]; then
    brief=$(mg_digest "$MG_B/rev-$s.md") || { MG_LINE="REVIEW_UNREADABLE $s: repair rev-$s.md and re-review"; return 1; }
    read -r round asked < <(mg_round "$MG_B/rev-$s.md")
    [[ $(head -n1 "$MG_B/rev-$s.md") == *" tip=$tip "* ]] || asked=0
  fi
  [[ -f $MG_B/rev-$s.astra.complete ]] && completed=$(cat "$MG_B/rev-$s.astra.complete")
  for q in "$MG_B/rev-$s".astra[0-9].md; do
    [[ -f $q ]] || continue
    k=${q%.md}; k=${k##*.}
    bind=$(sed -n 1p "$q" | tr -d '\r')
    [[ $bind =~ ^REVIEW\ [^\ ]+\ [0-9a-f]{64}$ ]] || continue
    hash=${bind##* }
    [[ $(tail -n +3 "$q" | sha256sum | cut -c1-64) == "$hash" ]] || continue
    read -r lane _ t _ < <(sed -n 3p "$q")
    [[ $lane == "lane=$s" ]] || continue
    t=${t#tip=}; [[ $t =~ ^[0-9a-f]{40}$ ]] || continue
    v=$(mg_verdict "${q%.md}.out.md" "$bind")
    if [[ $t != "$tip" ]]; then [[ $v == approve ]] && other=$t; continue; fi
    if [[ ${seen[$bind]:-} ]]; then continue; fi
    seen[$bind]=1
    case $v in
      approve) ok=$((ok + 1)); [[ $hash == "$brief" ]] && cur=$((cur + 1)) ;;
      none) ;;
      *) bad+=" $k $v$(mg_why "${q%.md}.out.md" "$bind");" ;;
    esac
  done
  required=$MG_MIN
  (( ${asked:-0} <= required )) || required=$asked
  if [[ -f $MG_B/rev-$s.hand.approved ]]; then
    read -r ht hn hr hb tag < <(sed -nE '1s/^hand lane=[^ ]+ tag=([^ ]+) tip=([0-9a-f]{40}) n=([1-9]) round=([^ ]+) brief=(none|[0-9a-f]{64})$/\2 \3 \4 \5 \1/p' "$MG_B/rev-$s.hand.approved")
    if [[ $ht == "$tip" && $hb == "$brief" && -n $hr && $hr == "$(cat "$MG_B/rev-$s.hand.round" 2>/dev/null)" ]]; then
      while read -r sum f; do
        [[ $f == "rev-$s-$tag-r"* && $f != */* && $f =~ -r([1-9])\.[A-Za-z0-9._-]+\.out\.md$ ]] || continue
        seat=${BASH_REMATCH[1]}
        [[ ! ${hand_seen[$seat]:-} && -f $MG_B/$f && $(mg_digest "$MG_B/$f") == "$sum" ]] || continue
        v=$(mg_verdict "$MG_B/$f")
        if [[ $v == approve ]]; then
          hand_seen[$seat]=1; hok=$((hok + 1))
        elif [[ $v != none ]]; then bad+=" hand-r$seat $v$(mg_why "$MG_B/$f");"; fi
      done < <(tail -n +2 "$MG_B/rev-$s.hand.approved")
    elif [[ -n $ht && $ht != "$tip" ]]; then other=${other:-$ht}; hn=0
    else hand_note=" STALE_HAND_ROUND: rerun the hand review for this tip."; hn=0
    fi
  fi
  hand_needed=$required; (( ${hn:-0} <= hand_needed )) || hand_needed=$hn
  if [[ -n $bad ]]; then
    MG_LINE="NOT_APPROVED $s on $(mg_short "$tip"):$bad request a new review round to clear these replies (pass $REVIEW_PASS/100)"
  elif [[ -n $round && -n $asked && $completed == "$brief" ]] && (( cur >= asked && cur >= 1 && ok >= required )); then
    MG_SHA=$tip; MG_NEED=$required; MG_NOTE="$cur of $asked approvals in the lane_review round ${brief:0:8}"
    (( ok <= cur )) || MG_NOTE+=" and $((ok - cur)) kept from an older round"
  elif (( hok >= hand_needed )); then
    MG_SHA=$tip; MG_NEED=$hand_needed; MG_NOTE="$hok of $hn approvals, hand_lane receipt"
  elif (( ok > 0 && cur == 0 && hok == 0 )); then
    MG_LINE="STALE_APPROVAL $s tip $(mg_short "$tip") reviewed $(mg_short "$tip") in an older round: finish the current review round.$hand_note"
  elif (( ok == 0 && hok == 0 )) && [[ -n $other ]]; then
    MG_LINE="STALE_APPROVAL $s tip $(mg_short "$tip") reviewed $(mg_short "$other"): review the current tip.$hand_note"
  else
    if (( hok > ok )); then ok=$hok; required=$hand_needed; fi
    MG_LINE="NOT_APPROVED $s $ok of $required approvals on $(mg_short "$tip") (classes=$MG_CLASSES_HIT, current seats $cur/${asked:-0}): finish a successful current review with $required approvals at $REVIEW_PASS/100 or higher.$hand_note"
  fi
  [[ -n $MG_SHA ]]
}

mg_stopped_since(){
  local mark
  mark=$(cat "$MG_Q/suite-stopped" 2>/dev/null) && [[ $mark =~ ^[0-9]{1,12}$ ]] && (( 10#$mark >= $1 ))
}

# The completion file is published only after the review command's final checks.
mg_fresh_gate(){
  local s=$1 started=$2
  if [[ ! $MG_B/rev-$s.astra.complete -nt $started ]]; then
    MG_LINE="REVIEW_STOP $s: the current review did not finish successfully. Read its run log and rerun the review."
    return 1
  fi
  mg_gate "$s"
}
