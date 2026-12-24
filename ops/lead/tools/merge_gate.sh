#!/usr/bin/env bash
# merge_gate.sh: sourced by merge_lane.sh, merge_after.sh, merge_deps.sh, hand_lane.sh, suite_gap.sh and wait_merged.sh.
# One place for: where the repo, the briefs and the merge queue are; the approval rule of the merge train; the queue lock; the hold.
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

mg_kst(){ TZ=$ROUTE_TZ date -d "@$1" '+%Y-%m-%d %H:%M %Z'; }
mg_short(){ echo "${1:0:7}"; }

# --- requests: tmp/mergeq/SUFFIX.req = line 1 the merge title, then sha= (reviewed commit), need=, pid= (requester), born=.
mg_req(){ sed -n "2,\$s/^$2=//p" "$MG_Q/$1.req" 2> /dev/null | head -n 1; }
mg_req_alive(){ local p; p=$(mg_req "$1" pid); [[ -n $p ]] && kill -0 "$p" 2> /dev/null; }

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
# mg_lock_take WHO [each-poll command]: returns with the lock held, periodically naming its owner.
mg_lock_take(){
  local who=$1 each=${2:-} owner told=- age h next=0
  until mkdir "$MG_Q/lock" 2> /dev/null; do
    [[ -d $MG_Q/lock ]] || { echo "LOCK_UNAVAILABLE $who: restore write access to $MG_Q and retry"; return 1; }
    owner=$(cat "$MG_Q/lock/pid" 2> /dev/null)
    if [[ $told != "$owner" ]] || (( SECONDS >= next )); then
      h=$(mg_hold) && (( h > $(date +%s) )) && h=", no suite before $(mg_kst "$h")" || h=
      echo "QUEUED $who behind pid ${owner:-unknown} (lanes in its suite: $(cut -d' ' -f2- "$MG_Q/candidate" 2> /dev/null || echo "none yet")$h); the wait ends with its result for $who or when it releases the lock. Follow the owner log for progress."
      told=$owner; next=$((SECONDS + MERGE_STATUS_INTERVAL))
    fi
    sleep "$MG_POLL"; [[ -z $each ]] || "$each"
    owner=$(cat "$MG_Q/lock/pid" 2> /dev/null)
    if [[ -n $owner ]] && ! kill -0 "$owner" 2> /dev/null; then
      echo "LOCK_RECLAIMED $who pid $owner held the queue lock and is gone"; rm -f "$MG_Q/lock/pid"; rmdir "$MG_Q/lock" 2> /dev/null
    elif [[ -z $owner ]]; then  # a lock without a pid is normal for an instant only
      age=$(( $(date +%s) - $(stat -c %Y "$MG_Q/lock" 2> /dev/null || date +%s) ))
      (( age > 120 )) && { echo "LOCK_RECLAIMED $who the queue lock had no owner for $age s"; rmdir "$MG_Q/lock" 2> /dev/null; }
    fi
  done
  if ! echo $$ > "$MG_Q/lock/pid"; then
    rmdir "$MG_Q/lock" 2>/dev/null
    echo "LOCK_UNAVAILABLE $who: restore write access to $MG_Q/lock/pid and retry"; return 1
  fi
}
mg_lock_free(){ [[ $(cat "$MG_Q/lock/pid" 2> /dev/null) == "$$" ]] && { rm -f "$MG_Q/lock/pid"; rmdir "$MG_Q/lock" 2> /dev/null; }; return 0; }

# Unclassified paths use the default class. A path can contribute to several classes.
mg_policy(){
  local tip=$1 path c key rc=1 matched
  local -A found=() count=() pattern=()
  MG_MIN=0; MG_CLASSES_HIT=; MG_LINE=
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
  rc=1
  while IFS= read -rd '' path; do
    if [[ -z $path ]]; then IFS= read -rd '' rc; break; fi
    matched=
    for c in $MERGE_CLASSES; do
      if [[ ${path,,} =~ ${pattern[$c]} ]]; then found[$c]=1; matched=1; fi
    done
    [[ $matched ]] || found[$MERGE_DEFAULT_CLASS]=1
  done < <(git -C "$MG_R" diff --no-renames --name-only -z "refs/heads/dev...$tip" -- 2>/dev/null; printf '\0%s\0' "$?")
  if [[ $rc != 0 ]]; then
    MG_LINE="PATHS_UNREADABLE $(mg_short "$tip"): repair the dev ref and lane history in $MG_R, then retry"; return 1
  fi
  if [[ -z ${found[*]:-} ]]; then found[$MERGE_DEFAULT_CLASS]=1; fi
  for c in $MERGE_CLASSES; do
    [[ ${found[$c]:-} ]] || continue
    MG_CLASSES_HIT+="${MG_CLASSES_HIT:+,}$c=${count[$c]}"
    (( count[$c] <= MG_MIN )) || MG_MIN=${count[$c]}
  done
  if [[ -n ${MERGE_NEED:-} && ! $MERGE_NEED =~ ^[1-9]$ ]]; then
    MG_LINE="MERGE_NEED_BAD $MERGE_NEED: set a count from 1 to 9 or unset MERGE_NEED"; return 1
  fi
  (( ${MERGE_NEED:-0} <= MG_MIN )) || MG_MIN=$MERGE_NEED
}

mg_digest(){ local sum; sum=$(sha256sum < "$1" 2>/dev/null) && printf '%s\n' "${sum%% *}"; }

# The round header follows the verified receipt, whose path list has variable length.
mg_round(){
  sed -nE '/^rc=0 evidence=[0-9a-f]{64}\r?$/{n;s/^review_round=([^ ]+) reviewers=([12])\r?$/\1 \2/p;q;}' "$1"
}

# Optional binding line followed by review headers. Legacy unscored replies require re-review.
mg_verdict(){
  [[ -r $1 && -f $1 ]] || { echo none; return; }
  awk -v id="${2:-}" -v pass="$REVIEW_PASS" '
    { sub(/\r$/, "") }
    NR == 1 && id != "" { if ($0 != id) { result = "none"; exit }; next }
    { line=NR-(id != "") }
    /^VERDICT([:[:space:]]|$)/ {
      verdicts++
      if (line == 1 && $0 == "VERDICT: approve") approve=1
    }
    /^SCORE([:[:space:]]|$)/ {
      scores++
      if (line == 2 && $0 ~ /^SCORE: (0|[1-9][0-9]?|100)\/100$/) { split($2, s, "/"); score=s[1]+0; scored=1 }
    }
    /^REVIEW / { duplicate=1 }
    END {
      if (result == "none" || !verdicts) print "none"
      else if (scores != 1 || !scored) print "NO_SCORE"
      else if (verdicts != 1 || duplicate || !approve) print "changes"
      else if (score < pass) print "LOW_SCORE"
      else print "approve"
    }
  ' "$1"
}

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
      *) bad+=" $k $v;" ;;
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
        elif [[ $v != none ]]; then bad+=" hand-r$seat $v;"; fi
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
