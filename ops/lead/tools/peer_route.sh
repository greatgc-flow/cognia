#!/usr/bin/env bash
# peer_route.sh (sourced; run it directly to print what applies now): which peer profile takes which seat, and the quota stops.
# All values are data in lane.conf (private values such as CC_ONLY_UNTIL: lane.local.conf): CC_ONLY_UNTIL, SEAT_*, POOL_*, MIN_LEFT_*, NEED_STATE_*, PACE_LINE_*, PACE_SLACK_*, and CC_ONLY_<KEY> for the window.
#   route_start SEAT...   seats: implement | fix | review. Sets and exports WAVE_PROFILE + WAVE_PEER, FIX_PROFILE, REV_PROFILES + REV_FALLBACK and
#                         prints one ROUTE line (mode, until when, seats). A caller's env value is tried first; a value whose pool is below its stop
#                         gives way to the next allowed lane.conf alternative (QUOTA_REROUTE line). No allowed value: one QUOTA_STOP line, return 3.
#   route_defaults        the same seats by date only, without a quota read; sets only what the caller left unset (peer_common.sh calls it).
#   route_pools           rows "family pool state left_pct pace_pp action": the only reader of `peerhub diag --plan --json --brief`.
#   route_cx_pace         prints the cx pace; 0 = at or below lane.conf CX_PACE_CAP, 1 = above, 2 = bad config, 3 = unreadable plan. route_cx_wait SECONDS waits for 0, at most CX_WAIT_MAX.
# The plan JSON must be v 2.x and name its pool columns in pool_cols; anything else is POOLS_UNREADABLE (return 3), never a silent pass.
# Tests: ROUTE_NOW="YYYY-MM-DD HH:MM" sets "now"; ROUTE_CONF names another conf file. Self-test without peers: peer_route_test.sh.
ROUTE_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)

_route_ts() {
    [[ $1 =~ ^[0-9]{4}-[0-9]{2}-[0-9]{2}\ [0-9]{2}:[0-9]{2}$ ]] &&
        TZ=$ROUTE_TZ date -d "$1" +%s 2>/dev/null
}
_route_number() { [[ $1 =~ ^[+-]?[0-9]+([.][0-9]+)?$ ]]; }
_route_percent() { _route_number "$1" && awk -v n="$1" 'BEGIN{exit !(n>=0 && n<=100)}'; }
_route_conf_bad() { echo "ROUTE_CONF_BAD $*: repair the routing settings in $ROUTE_CONFIG"; }
_route_now() { if [[ -n ${ROUTE_NOW:-} ]]; then _route_ts "$ROUTE_NOW"; else date +%s; fi; }
_route_trim() { local s=$1; s=${s#"${s%%[![:space:]]*}"}; printf %s "${s%"${s##*[![:space:]]}"}"; }
_route_pct() { awk -v x="$1" 'BEGIN{s=sprintf("%.1f",x); sub(/\.0$/,"",s); print s}'; }

# Loads lane.conf and decides the mode. Call it inside $( ) only, so the conf never changes the calling script.
_route_init() {
    local end now key value family p zone='^[A-Z]{3,}[+-]?(0?[0-9]|1[0-9]|2[0-3])(:[0-5][0-9])?$'
    ROUTE_CONFIG=${ROUTE_CONF:-${LANE_CONF:-$ROUTE_DIR/lane.conf}}
    # Preflight syntax because a failed source inside a conditional can otherwise mask errors.
    if [[ ! -r $ROUTE_CONFIG ]] || ! bash -n "$ROUTE_CONFIG" 2>/dev/null || ! . "$ROUTE_CONFIG"; then
        _route_conf_bad "cannot load configuration"; return 2
    fi
    if [[ ! ${ROUTE_TZ:-} =~ $zone ]]; then _route_conf_bad "ROUTE_TZ must be a POSIX zone and offset"; return 2; fi
    if [[ ! ${CX_FALLBACK_POOL:-} =~ ^[A-Za-z0-9_-]+$ ]]; then _route_conf_bad "CX_FALLBACK_POOL"; return 2; fi
    if [[ ! ${CX_ADMIT_GAP:-} =~ ^(0|[1-9][0-9]*)$ ]] || ! _route_number "${CX_PACE_CAP:-}"; then
        _route_conf_bad "CX_ADMIT_GAP or CX_PACE_CAP"; return 2
    fi
    if [[ ! ${CX_WAIT_MAX:-3600} =~ ^[1-9][0-9]*$ ]]; then _route_conf_bad "CX_WAIT_MAX"; return 2; fi
    if [[ ! ${REVIEW_PASS:-} =~ ^([1-9][0-9]?|100)$ ]]; then _route_conf_bad "REVIEW_PASS"; return 2; fi
    now=$(_route_now) || { _route_conf_bad "ROUTE_NOW must be YYYY-MM-DD HH:MM"; return 2; }
    ROUTE_MODE=normal
    if [[ -n ${CC_ONLY_UNTIL:-} ]]; then
        end=$(_route_ts "$CC_ONLY_UNTIL") || { _route_conf_bad "CC_ONLY_UNTIL must be YYYY-MM-DD HH:MM"; return 2; }
        if (( now < end )); then ROUTE_MODE=cc-only; fi
    fi
    for key in ${!POOL_@} ${!CC_ONLY_POOL_@}; do
        value=${!key}
        [[ -z $value || $value =~ ^[A-Za-z0-9_-]+$ ]] || { _route_conf_bad "$key"; return 2; }
    done
    for family in cc cx ag; do
        for p in MIN_LEFT PACE_SLACK; do
            key=${p}_$family; value=$(_route_key "$key")
            [[ -z $value ]] || _route_percent "$value" || { _route_conf_bad "$key must be a percentage"; return 2; }
        done
        key=NEED_STATE_$family; value=$(_route_key "$key")
        [[ $value =~ ^[A-Za-z0-9_[:space:]-]*$ ]] || { _route_conf_bad "$key"; return 2; }
        value=$(_route_line_now "$family") || { echo "$value"; return 2; }
    done
    for key in SEAT_IMPLEMENT SEAT_FIX SEAT_REVIEW SEAT_REVIEW_FALLBACK SEAT_DOCUMENT SEAT_GATE_AUTHOR SEAT_GATE_SCORER SEAT_GATE_SCORER_FALLBACK; do
        value=$(_route_key "$key")
        _route_profiles "$value" "$key" || return 2
    done
}

# Implementer, fixer and fallback seats take one profile per alternative. Review can take a list.
_route_profiles() {
    local value=$1 key=$2 candidate profile
    local -a alternatives profiles
    if [[ -z $value || $value == '|'* || $value == *'|' || $value == *'||'* || $value == *$'\n'* ]]; then
        _route_conf_bad "$key needs profile alternatives separated by |"; return 2
    fi
    IFS='|' read -ra alternatives <<< "$value"
    for candidate in "${alternatives[@]}"; do
        read -ra profiles <<< "$candidate"
        if [[ -z ${profiles[*]:-} ]] || { [[ $key != SEAT_REVIEW ]] && (( ${#profiles[@]} > 1 )); }; then
            _route_conf_bad "$key profile count"; return 2
        fi
        for profile in "${profiles[@]}"; do
            if [[ ! $profile =~ ^(cc|cx|ag)\.[A-Za-z0-9][A-Za-z0-9._-]*$ ]]; then
                _route_conf_bad "$key profile '$profile'"; return 2
            fi
        done
    done
}

# Value of lane.conf key $1 for the current mode: inside the window CC_ONLY_<key> when that is set (also when set to empty), else <key>.
_route_key() {
    local k=$1 w=CC_ONLY_$1
    if [[ $ROUTE_MODE == cc-only && -v $w ]]; then printf %s "${!w}"; else printf %s "${!k:-}"; fi
}

route_pools() {
    local json rows rc=0
    command -v jq >/dev/null || { echo "POOLS_UNREADABLE jq is not on PATH. Restore jq and retry."; return 3; }
    json=$(peerhub diag --plan --json --brief 2>/dev/null) || rc=$?
    if (( rc != 0 )) || [[ -z $json ]]; then echo "POOLS_UNREADABLE peerhub diag --plan --json --brief failed (rc $rc). Restore plan diagnostics and retry."; return 3; fi
    rows=$(jq -r '
        def col($n): (.pool_cols | if type == "array" then index($n) else null end) // error("pool_cols has no " + $n);
        if ((.v // "none") | tostring | startswith("2.")) then . else error("v is " + ((.v // "none") | tostring) + ", want 2.x") end
        | col("ref") as $r | col("state") as $s | col("left_pct") as $l | col("pace_pp") as $p | col("action") as $a
        | .pools[] | (.[$r] | split(":")) as $ref
        | [$ref[1], $ref[2], (.[$s] // "?"), (.[$l] // "?"), (.[$p] // "?"), (.[$a] // "?")] | map(tostring) | join(" ")' <<< "$json" 2>&1) || rc=$?
    rows=${rows//$'\r'/}
    if (( rc != 0 )) || [[ -z $rows ]]; then echo "POOLS_UNREADABLE plan JSON: ${rows:0:160}. Restore the supported plan format and retry."; return 3; fi
    printf '%s\n' "$rows"
}

# Percent of the pace line of family $1 now (empty without a line). Points "time percent" in time order, separated by ";", linear between them.
_route_line_now() {
    local line pair t now previous=0 pts="" pairs=()
    line=$(_route_key "PACE_LINE_$1"); line=${line//$'\n'/;}
    [[ -n ${line//[[:space:];]/} ]] || return 0
    now=$(_route_now) || { echo "ROUTE_CONF_BAD time ROUTE_NOW='${ROUTE_NOW:-}'"; return 2; }
    IFS=';' read -r -a pairs <<< "$line"
    for pair in "${pairs[@]}"; do
        pair=$(_route_trim "$pair"); [[ -n $pair ]] || continue
        if ! t=$(_route_ts "${pair% *}") || ! _route_percent "${pair##* }" || (( t <= previous )); then
            _route_conf_bad "PACE_LINE_$1 point '$pair' (use YYYY-MM-DD HH:MM PERCENT in chronological order)"; return 2
        fi
        previous=$t
        pts+="$t ${pair##* } "
    done
    awk -v now="$now" -v pts="$pts" 'BEGIN{ n=split(pts,a," "); if(n<2) exit
        if(now<=a[1]){ print a[2]; exit }
        for(i=3;i<n;i+=2) if(now<=a[i]){ printf "%.2f\n", a[i-1]+(a[i+1]-a[i-1])*(now-a[i-2])/(a[i]-a[i-2]); exit }
        print a[n] }'
}

# Sets ROUTE_WHY to the reason why profile $1 may not start now (empty = allowed). Returns 3 when a pool that has a rule cannot be read.
_route_block() {
    local prof=$1 fam=${1%%.*} v pool min need line slack row state left
    ROUTE_WHY=
    v=POOL_${prof//[.-]/_}; pool=$(_route_key "$v")
    if [[ -z $pool ]]; then pool=$(_route_key "POOL_$fam"); fi
    if [[ $fam == cx && -z $pool ]]; then pool=$CX_FALLBACK_POOL; fi
    [[ -n $pool ]] || return 0
    min=$(_route_key "MIN_LEFT_$fam"); need=$(_route_key "NEED_STATE_$fam")
    line=$(_route_line_now "$fam") || { echo "$line"; return 2; }
    [[ -n $min$need$line ]] || return 0
    row=$(awk -v f="$fam" -v p="$pool" '$1==f && $2==p' <<< "$ROUTE_POOLS_TXT")
    read -r _ _ state left _ <<< "$row" || true
    if ! _route_percent "${left:-}"; then echo "POOLS_UNREADABLE no percent left for $fam $pool in the plan JSON. Refresh the quota plan or repair the pool setting."; return 3; fi
    if [[ -n $need && " $need " != *" $state "* ]]; then ROUTE_WHY="$fam state $state, need $need"; return 0; fi
    if [[ -n $min ]] && awk -v l="$left" -v m="$min" 'BEGIN{exit !(l+0<m+0)}'; then ROUTE_WHY="$fam $(_route_pct "$left")% < $(_route_pct "$min")%"; return 0; fi
    if [[ -n $line ]]; then
        slack=$(_route_key "PACE_SLACK_$fam"); slack=${slack:-0}
        if awk -v l="$left" -v p="$line" -v s="$slack" 'BEGIN{exit !(l+0<p-s)}'; then
            ROUTE_WHY="$fam $(_route_pct "$left")% < $(_route_pct "$(awk -v p="$line" -v s="$slack" 'BEGIN{print p-s}')")% (pace line $(_route_pct "$line")% - $slack)"
        fi
    fi
    return 0
}

# Sets ROUTE_PICK to the first allowed value among the caller's value ($2, may be empty) and the alternatives of seat $1; none with a profile of the list $3.
_route_pick() {
    local seat=$1 key=SEAT_${1^^} cand p first="" whys="" alts=() cands=()
    ROUTE_PICK=
    IFS='|' read -r -a alts <<< "$(_route_key "$key")"
    [[ -z ${2:-} ]] || cands+=("$2")
    for cand in "${alts[@]}"; do cand=$(_route_trim "$cand"); [[ -z $cand || $cand == "${2:-}" ]] || cands+=("$cand"); done
    (( ${#cands[@]} > 0 )) || { echo "ROUTE_CONF_BAD lane.conf has no $key"; return 2; }
    for cand in "${cands[@]}"; do
        ROUTE_WHY=
        if [[ -n ${ROUTE_SEATS:-} ]]; then  # quota for the asked seats only; each needs a profile of its own
            read -ra p <<< "$cand"; p=("${p[@]:0:ROUTE_SEATS}"); cand=${p[*]}
            [[ $(printf '%s\n' "${p[@]}" | sort -u | wc -l) -eq $ROUTE_SEATS ]] || ROUTE_WHY="${cand// /,} is not $ROUTE_SEATS different profiles"
        fi
        [[ -n $ROUTE_WHY ]] || for p in $cand; do
            if [[ " ${3:-} " == *" $p "* ]]; then ROUTE_WHY="$p is taken"; else _route_block "$p" || return $?; fi
            [[ -z $ROUTE_WHY ]] || break
        done
        if [[ -z $ROUTE_WHY ]]; then
            [[ -z $first ]] || echo "QUOTA_REROUTE $seat ${first// /,} -> ${cand// /,} ($whys)"
            ROUTE_PICK=$cand; return 0
        fi
        [[ -n $first ]] || first=$cand
        [[ "; $whys; " == *"; $ROUTE_WHY; "* ]] || whys+="${whys:+; }$ROUTE_WHY"
    done
    echo "QUOTA_STOP $whys ($seat, $ROUTE_MODE mode). Wait for the pool to recover or choose an eligible configured seat."; return 3
}

# Prints "SET VAR=value" lines and message lines for route_start (how=quota) and route_defaults (how=date). Runs inside $( ).
_route_resolve() {
    local how=$1 seat var cur fb seats="" warn="" p; shift
    _route_init || return 2
    if [[ $how == quota ]]; then ROUTE_POOLS_TXT=$(route_pools) || { echo "$ROUTE_POOLS_TXT"; return 3; }; fi
    for seat; do
        case $seat in implement) var=WAVE_PROFILE ;; fix) var=FIX_PROFILE ;; review) var=REV_PROFILES ;; *) echo "ROUTE_BAD_SEAT $seat: use implement, fix or review"; return 2 ;; esac
        cur=${!var:-}
        if [[ $cur ]]; then _route_profiles "$cur" "SEAT_${seat^^}" || return 2; fi
        if [[ $how == quota ]]; then
            _route_pick "$seat" "$cur" || return $?
        else
            ROUTE_PICK=$cur
            if [[ -z $cur ]]; then cur=$(_route_key "SEAT_${seat^^}"); ROUTE_PICK=$(_route_trim "${cur%%|*}"); fi
            [[ -n $ROUTE_PICK ]] || { echo "ROUTE_CONF_BAD lane.conf has no SEAT_${seat^^}"; return 2; }
        fi
        echo "SET $var=$ROUTE_PICK"; seats+=" $seat=${ROUTE_PICK// /,}"
        if [[ $ROUTE_MODE == cc-only ]]; then for p in $ROUTE_PICK; do [[ $p == cc.* ]] || warn+=" $seat=$p"; done; fi
        if [[ $seat == implement && ( $how == quota || -z ${WAVE_PEER:-} ) ]]; then echo "SET WAVE_PEER=${ROUTE_PICK%%.*}"; fi
        if [[ $seat == review ]]; then
            fb=${REV_FALLBACK:-}
            if [[ $fb ]]; then _route_profiles "$fb" SEAT_REVIEW_FALLBACK || return 2; fi
            if [[ -z $fb ]]; then fb=$(_route_key SEAT_REVIEW_FALLBACK); fb=$(_route_trim "${fb%%|*}"); fi
            if [[ -n $fb ]]; then echo "SET REV_FALLBACK=$fb"; seats+=" review_fallback=$fb"; fi
            if [[ $ROUTE_MODE == cc-only && -n $fb && $fb != cc.* ]]; then warn+=" review_fallback=$fb"; fi
        fi
    done
    [[ $how == quota ]] || return 0
    if [[ $ROUTE_MODE == cc-only ]]; then p="cc-only until $CC_ONLY_UNTIL $(TZ=$ROUTE_TZ date +%Z)"; else p="normal${CC_ONLY_UNTIL:+ (cc-only window ended $CC_ONLY_UNTIL $(TZ=$ROUTE_TZ date +%Z))}"; fi
    echo "ROUTE $p:$seats${warn:+ WARN non-cc seat set by the caller:$warn}"
}

_route_apply() {  # applies the output of _route_resolve in the calling shell
    local line
    while IFS= read -r line; do
        if [[ $line == "SET "* ]]; then line=${line#SET }; export "${line%%=*}=${line#*=}"; elif [[ -n $line ]]; then echo "$line"; fi
    done <<< "$1"
}
route_start() { local out rc=0; out=$(_route_resolve quota "$@") || rc=$?; if (( rc == 0 )); then _route_apply "$out"; else sed '/^SET /d' <<< "$out"; fi; return $rc; }
route_defaults() { local out rc=0; out=$(_route_resolve date implement fix review) || rc=$?; if (( rc == 0 )); then _route_apply "$out"; else sed '/^SET /d' <<< "$out"; fi; return $rc; }

# route_select SEAT [PREFERRED [NOT...]]: prints the one profile a single ask of this seat uses now, by the live quota; why another one was passed over goes to stderr.
route_select() {
    ( seat=$1; want=${2:-}; shift $(( $# > 2 ? 2 : $# )); taken=$*
      _route_init >&2 || exit 2
      if [[ -n $want ]]; then _route_profiles "$want" "SEAT_${seat^^}" >&2 || exit 2; fi
      ROUTE_POOLS_TXT=$(route_pools) || { echo "$ROUTE_POOLS_TXT" >&2; exit 3; }
      _route_pick "$seat" "$want" "$taken" >&2 || exit $?
      echo "$ROUTE_PICK" )
}

# Value of a scalar used by a caller, without querying a provider.
route_value(){
    ( _route_init || exit 2
      local value
      value=$(_route_key "$1")
      _route_trim "${value%%|*}"; echo )
}

route_cx_pace() {
    ( _route_init || exit 2
      local rows pool v
      rows=$(route_pools) || { echo "$rows"; exit 3; }
      pool=$(_route_key POOL_cx); pool=${pool:-$CX_FALLBACK_POOL}
      v=$(awk -v p="$pool" '$1=="cx" && $2==p{print $5}' <<< "$rows")
      _route_number "$v" || { echo "POOLS_UNREADABLE no pace for cx $pool in the plan JSON. Refresh the quota plan or repair the pool setting."; exit 3; }
      awk -v v="$v" -v c="$CX_PACE_CAP" 'BEGIN{printf "%.2f\n", v; exit !(v+0<=c+0)}' )
}
# route_cx_held TAG NAME PACE SECONDS: one look at a wait that the cap (or an unreadable plan) causes. The first look says why and what
# the lead can do; after CX_WAIT_MAX seconds it returns 7, else it sets CX_NAP, at most SECONDS. Unset CX_HELD_SINCE ends the wait.
route_cx_held() {
    local cap max why
    cap=$(route_value CX_PACE_CAP); max=$(route_value CX_WAIT_MAX); max=${max:-3600}
    why="pace=$3 above CX_PACE_CAP=$cap"; [[ $3 != POOLS_UNREADABLE* ]] || why="$3 (CX_PACE_CAP=$cap)"
    if [[ -z ${CX_HELD_SINCE:-} ]]; then
        CX_HELD_SINCE=$SECONDS
        echo "$1 $2: held by the cx pace cap: $why. Waits up to $max s, then exit 7. Lead: wait, raise CX_PACE_CAP (private/lane.private.conf), or start the lane on another family (profile, e.g. cc.effort)."
    fi
    CX_NAP=$(( CX_HELD_SINCE + max - SECONDS ))
    if (( CX_NAP <= 0 )); then echo "CX_WAIT_TIMEOUT $2: still held after $max s: $why. Not started; raise the cap or choose another family, then run again."; return 7; fi
    (( CX_NAP <= $4 )) || CX_NAP=$4
}
route_cx_wait() {  # route_cx_wait SECONDS [NAME]: holds until the cx pace is at or below CX_PACE_CAP, looking every SECONDS; sets CX_PACE. 7 after CX_WAIT_MAX. For cx implementers and fixers only.
    local rc
    CX_HELD_SINCE=
    while :; do
        rc=0; CX_PACE=$(route_cx_pace) || rc=$?
        if (( rc == 0 )); then return 0; fi
        if (( rc == 2 )); then echo "$CX_PACE"; return 2; fi
        route_cx_held CX_WAIT "${2:-cx}" "$CX_PACE" "$1" || return $?
        sleep "$CX_NAP"
    done
}

if [[ ${BASH_SOURCE[0]} == "$0" ]]; then route_start implement fix review; fi
