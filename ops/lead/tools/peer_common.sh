#!/usr/bin/env bash
# Shared by the Git Bash launchers.
set -euo pipefail
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd -P) || exit 2
if command -v cygpath >/dev/null; then root=$(cygpath -m "$root") || exit 2; fi
B=$root/_pkg/briefs
R=$root/cognia
dispatch_lock=
. "$root/_pkg/tools/peer_slot.sh"
# Seats by date from lane.conf (cc-only window): the profile env of wave.sh, lane_fix.sh and lane_review.sh is set here when the caller left it unset.
unset PEER_BASE_FILE
. "$root/_pkg/tools/peer_route.sh"
route_defaults || exit 2
die() { echo "$*" >&2; exit 2; }
PEER_BASE_FILE=$(route_value PEER_BASE_FILE) || { echo "$PEER_BASE_FILE" >&2; exit 2; }
[[ -n ${PEER_BASE_FILE:-} && -f $PEER_BASE_FILE && -r $PEER_BASE_FILE && -s $PEER_BASE_FILE ]] ||
    die "PEER_BASE_FILE must name a readable, non-empty file"
valid() { [[ $1 =~ ^[A-Za-z0-9][A-Za-z0-9._-]*$ && $1 != *..* && $1 != *. ]] || die "Invalid name: $1"; }
unused() {
    local path
    for path in "$@"; do
        [[ ! -e $path && ! -L $path ]] || die "Preserve existing evidence: $path"
    done
}
ask() {
    local prefix=$1 peer=$2 rc=0 writable= arg agents
    shift 2
    local query=()
    [[ -n ${PEER_BASE_FILE:-} && -f $PEER_BASE_FILE && -r $PEER_BASE_FILE && -s $PEER_BASE_FILE ]] ||
        die "PEER_BASE_FILE must name a readable, non-empty file"
    query=(--query-file "$PEER_BASE_FILE")
    for arg in "$@"; do
        case $arg in
            --) break ;;
            --writable|--exclusive-writable-root|--exclusive-writable-root=*) writable=1 ;;
        esac
    done
    if [[ $peer == cc || ( $peer == ag && -z $writable ) ]]; then
        agents=$root/cognia/AGENTS.md
        [[ -f $agents && -r $agents && -s $agents ]] || die "Cognia AGENTS.md is missing or empty"
        query+=(--query-file "$agents")
    fi
    unused "$prefix.out.md" "$prefix.log"
    (set -C; : > "$prefix.log") || die "Log busy"
    slot_take "$peer" "${prefix##*/}" || { rc=$?; printf 'No slot\n\nEXIT=%s\n' "$rc" >> "$prefix.log"; return "$rc"; }
    peerhub ask "$peer" "${query[@]}" "$@" --final-only --response-out "$prefix.out.md" >> "$prefix.log" 2>&1 || { echo "PEER_EXIT=$?" >> "$prefix.log"; rc=1; }  # 2, 75 and 76 are local stops
    slot_free
    if (( rc == 0 )) && [[ ! -s $prefix.out.md || ! -f $prefix.out.md || -L $prefix.out.md ]]; then
        echo "Missing peer reply" >> "$prefix.log"
        rc=1
    fi
    printf '\nEXIT=%s\n' "$rc" >> "$prefix.log"
    return "$rc"
}
lane_lock() {
    valid "$S"
    W=$R/.worktrees/$S
    [[ -d $W && ! -L $W && -f $W/.git ]] || die "Missing worktree"
    mkdir "$B/.lane-$S.lock" || die "Lane busy"
    trap '! declare -F mg_heavy_free > /dev/null || mg_heavy_free; rmdir "$B/.lane-$S.lock"; if [[ -n ${dispatch_lock:-} ]]; then rmdir "$dispatch_lock"; fi' EXIT
    [[ $(git -C "$W" symbolic-ref HEAD) == "refs/heads/lane/$S" ]] || die "Wrong lane"
}

# Lane commands have no wave argument. Recover the wave from the dispatch
# brief, falling back to a unique block for lanes predating dispatch briefs.
ownership() {
    local x prefix
    IB=
    for x in "$B"/w[1-9]*-"$S".md; do
        [[ -e $x || -L $x ]] || continue
        prefix=${x##*/}
        [[ ${prefix%-"$S".md} =~ ^w[1-9][0-9]*$ ]] || continue
        [[ -z $IB ]] || die "Ambiguous lane"
        IB=$x
    done
    if [[ -z $IB ]]; then
        for x in "$B"/w[1-9]*-*.block.txt; do
            [[ -f $x ]] || continue
            prefix=${x##*/}
            [[ ${prefix%%-*} =~ ^w[1-9][0-9]*$ ]] || continue
            grep -Eq "[.]worktrees/${S//./[.]}([[:space:]]|$)" "$x" || continue
            [[ -z $IB ]] || die "Ambiguous lane"
            IB=$x
        done
    fi
    [[ -s $IB && -f $IB && ! -L $IB ]] || die "Missing lane brief"
    prefix=${IB##*/}
    wave=${prefix%%-*}
    grep -Eq "[.]worktrees/${S//./[.]}([[:space:]]|$)" "$IB" || die "Wrong lane brief"
    read_owned "$IB"
}

valid_file() {
    [[ $1 == pyproject.toml || $1 == uv.lock || $1 == README.md || $1 =~ ^(src|tests|static)/[A-Za-z0-9_-][A-Za-z0-9_./-]*$ &&
       $1 != */.* && $1 != *..* && $1 != *//* && $1 != */ && $1 != *. ]] || die "Invalid path: $1"
}

read_owned() {
    local line x
    owned=()
    while IFS= read -r line || [[ -n $line ]]; do
        line=${line%$'\r'}
        [[ $line =~ ^[[:space:]]*Owned: ]] || continue
        [[ $line == 'Owned: '* ]] || die "Invalid ownership declaration"
        x=${line#Owned: }
        valid_file "$x"
        owned+=("$x")
    done < "$1"
    (( ${#owned[@]} )) || die "Missing Owned: declaration in $1 (one exact file per line)"
}

review_scope() {
    awk '
        { sub(/\r$/, "") }
        $0 == "=== Review scope and acceptance ===" { start++; next }
        $0 == "=== End review scope ===" { end++; next }
        start == 1 && !end { print; if ($0 ~ /[^[:space:]]/) nonempty = 1 }
        END { if (start != 1 || end != 1 || !nonempty) exit 1 }
    ' "$@"
}

authorized() {
    local x
    valid_file "$1"
    for x in "${owned[@]}"; do
        [[ $1 != "$x" ]] || return 0
    done
    die "Unowned path: $1"
}

digest() {
    local sum
    sum=$(sha256sum < "$1") || die "Cannot hash $1"
    printf '%s' "${sum%% *}"
}

# The base a lane is judged against. Dev may move while a lane runs: as long as the new dev commits
# touch none of the lane's files, the merge base stays valid (merge_lane.sh runs the full suite on the
# combined code). On an overlap this returns dev, so the caller stops with "Stale base"/"Dev changed".
lane_base() {
    local cur mb
    cur=$(git -C "$R" rev-parse --verify refs/heads/dev^{commit})
    mb=$(git -C "$R" merge-base "$cur" "$tip") || die "No merge base"
    if [[ $mb != "$cur" ]] && [[ -z $(LC_ALL=C comm -12 \
        <(git -C "$R" diff --no-renames --name-only "$mb..$cur" -- | LC_ALL=C sort) \
        <(git -C "$R" diff --no-renames --name-only "$mb..$tip" -- | LC_ALL=C sort)) ]]; then
        cur=$mb
    fi
    printf '%s' "$cur"
}

snapshot() {
    local status
    [[ $(git -C "$W" symbolic-ref HEAD) == "refs/heads/lane/$S" ]] || die "Branch changed"
    status=$(git -C "$W" status --porcelain=v1 --untracked-files=all)
    [[ -z $status ]] || die "Dirty candidate"
    tip=$(git -C "$W" rev-parse --verify HEAD)
    dev=$(lane_base)
    [[ $(git -C "$R" rev-parse --verify "refs/heads/lane/$S") == "$tip" ]] || die "Tip mismatch"
    base=$dev
    prior_stem=
    # A base alone never selects a delta. Rebuild the previous full receipt
    # and validate every response again, including after archival.
    if [[ -n ${REV_PRIOR:-} ]]; then
        local expected_dev previous proof
        read -r previous expected_dev <<< "$REV_PRIOR"
        [[ $dev == "$expected_dev" ]] || die "Dev changed"
        [[ $previous == "${REV_BASE:-}" ]] || die "Prior base changed"
        prior_stem=$B/rev-$S
        if [[ -n ${REV_ARCHIVE:-} ]]; then
            valid "$REV_ARCHIVE"
            prior_stem+=.pre$REV_ARCHIVE
        fi
        proof=$(set -e; prior_reports "$prior_stem" "$previous")
        [[ $proof == "$REV_PRIOR" ]] || die "Prior reports changed"
        base=$previous
    fi
    build_candidate
    if [[ -n $prior_stem ]]; then
        candidate+=$'\n'"prior=$proof"
    fi
    check_dev
}

check_dev() {
    [[ $(lane_base) == "$dev" ]] || die "Dev changed"
}

build_candidate() {
    local path
    for path in "$base" "$tip"; do
        [[ $path =~ ^[0-9a-f]{40}([0-9a-f]{24})?$ ]] || die "Invalid object"
    done
    tree=$(git -C "$W" rev-parse --verify "$tip^{tree}")
    [[ $tree =~ ^[0-9a-f]{40}([0-9a-f]{24})?$ ]] || die "Invalid tree"
    git -C "$W" merge-base --is-ancestor "$base" "$tip" || die "Stale base"
    files=$(git -C "$W" diff --no-renames --name-only "$base..$tip" --)
    [[ -n $files ]] || die "Empty candidate"
    # uv.lock belongs to the lead, who commits it for the lane that owns pyproject.toml: reviewed, never written by a lane.
    while IFS= read -r path; do
        [[ $path == uv.lock && " ${owned[*]} " == *" pyproject.toml "* ]] || authorized "$path"
    done <<< "$files"
    L=$B/$wave-$S.full.$tip.log
    receipt=$L.receipt
    owner_hash=$(digest "$IB")
    candidate=$(printf 'lane=%s base=%s tip=%s tree=%s coverage=%s owner=%s\n%s' \
        "$S" "$base" "$tip" "$tree" "$( [[ ${LANE_FULL:-1} == 0 ]] && echo pytest-focused-non-live-full-at-merge || echo pytest-full-non-live )" "$owner_hash" "$files")
}

evidence() {
    [[ -s $L && -f $L && ! -L $L ]] || die "Missing CI log"
    log_hash=$(digest "$L")
    record=$(printf '%s\nrc=0 evidence=%s' "$candidate" "$log_hash")
}

verify_receipt() {
    evidence
    [[ -f $receipt && ! -L $receipt ]] || die "Missing CI receipt"
    printf '%s\n' "$record" | cmp -s "$receipt" - || die "Invalid CI receipt"
}

verified() {
    snapshot
    verify_receipt
}

# Only a clean, full dev..HEAD receipt and its matching review can justify
# excluding earlier commits. A previous delta alone does not cover them.
prior_reports() {
    local stem=$1 tip=$2 base=$dev
    local brief=$stem.md hash k prefix id sum request kind
    [[ $N =~ ^[12]$ ]] || exit 1
    if grep -Eq 'R=2([^0-9]|$)' "$IB" && [[ $N != 2 ]]; then exit 1; fi
    build_candidate
    verify_receipt
    [[ -f $brief && ! -L $brief ]] || exit 1
    [[ $(head -n "$(printf '%s\n' "$record" | wc -l)" "$brief") == "$record" ]] || exit 1
    hash=$(digest "$brief")
    echo "$tip $dev"
    # The caller discards the entire probe output on any failed slot.
    for ((k=1; k<=N; k++)); do
        prefix=$stem.astra$k
        [[ -f $prefix.md && ! -L $prefix.md && -f $prefix.out.md && ! -L $prefix.out.md &&
           -f $prefix.log && ! -L $prefix.log && $(tail -n1 "$prefix.log") == EXIT=0 ]] || exit 1
        id=$(head -n1 "$prefix.md")
        if (( k == 1 )); then
            request=${id#"REVIEW rev-$S-astra1-"}
            request=${request%% *}
            [[ $request =~ ^[0-9]+-[0-9]+-[0-9]+$ ]] || exit 1
        fi
        [[ $id == "REVIEW rev-$S-astra$k-$request $hash" ]] || exit 1
        tail -n+3 "$prefix.md" | cmp -s "$brief" - || exit 1
        # The shared reader is loaded in a subshell: it also loads lane.conf. Either verdict is a report.
        kind=$(. "$root/_pkg/tools/merge_gate.sh" >&2 && mg_parse "$prefix.out.md" "$id") || exit 1
        [[ $kind == approve\ * || $kind == changes\ * ]] || exit 1
        sum=$(digest "$prefix.out.md")
        echo "$k $sum"
    done
}

# A full run of a lane tool takes the shared heavy lock too (merge_gate.sh), as the merge train does.
# heavy_for USE NAME ROOT PATH...: takes it when a PATH is the whole tests folder; the caller's EXIT trap frees it.
heavy_for() {
    local use=$1 name=$2 w=$3; shift 3
    declare -F mg_heavy_take > /dev/null || . "$root/_pkg/tools/merge_gate.sh" >&2 || die "Cannot load merge_gate.sh"
    mg_full_suite "$w" "$@" || return 0
    mg_heavy_take HEAVY "$HEAVY_WAIT_MAX" "$(mg_heavy_who "$use" "$name")" check "$name" >&2 ||
        die "SUITE_NOT_STARTED $name: blocked by ${MG_HEAVY_WHY:-the configuration above}. Wait for the holder or a quiet host, then run again (a committed lane: lane_reci.sh)."
}

# guard_tests ROOT BASE PATH...: node ids of the repository guard tests that the change of ROOT against BASE can break
# (lane_guards.py), without those inside PATHs. A focused run adds them, or they fail first in the merge suite.
guard_tests() {
    local w=$1 base=$2 out; shift 2
    out=$("${COGNIA_PYTHON:-$R/.venv/Scripts/python.exe}" -B "$root/_pkg/tools/lane_guards.py" --root "$w" --base "$base" "$@") ||
        die "GUARD_SELECT_FAIL $w: repair the error above and run again"
    [[ -z $out ]] || printf '%s\n' "${out//$'\r'/}"
}

# host_tests worktree log paths... [-- pytest args]: test files in LANE_SHARDS parallel shards, one merged log.
# Returns pytest's meaning: 0 passed, 1 tests failed, 2 a shard could not run (collection, usage, crash) or nothing ran.
host_tests() {
    local w=$1 log=$2 codes; shift 2
    rm -f "$log"
    (  # a subshell, so that its traps free the heavy lock of a full run however it ends
        trap '! declare -F mg_heavy_free > /dev/null || mg_heavy_free' EXIT; trap 'exit 130' INT; trap 'exit 143' TERM
        heavy_for host_tests "${w##*/}" "$w" "$@"
        COLUMNS=240 "${COGNIA_PYTHON:-$R/.venv/Scripts/python.exe}" "$(dirname -- "${BASH_SOURCE[0]}")/pt_shards.py" --root "$w" --log "$log" --shards "${LANE_SHARDS:-2}" "$@" > "$log.start" 2>&1
    ) && { rm -f "$log.start"; return 0; }
    [[ -e $log.start ]] || return 2  # not started: heavy_for said why
    [[ -s $log ]] || { mv -f "$log.start" "$log"; return 2; }
    rm -f "$log.start"
    codes=$(tail -n 1 "$log" | sed -n 's/.*shards, rc=\([-0-9,]*\)).*/\1/p')
    [[ ,$codes, =~ ^,([015],)+$ && $codes == *1* ]] && return 1
    return 2
}

# base_landed worktree: 0 once the lane's starting commit is part of dev; 1 when the merge train dropped it (its full suite failed).
# Then: git -C WORKTREE checkout -B lane/SUFFIX dev (keeps the phase 1 files), fix line 1 of w8-SUFFIX.md, LANE_RESUME=1.
base_landed() {
    local b q=$root/_pkg/tmp/mergeq; b=$(git -C "$1" rev-parse --verify HEAD) || return 1
    until git -C "$R" merge-base --is-ancestor "$b" refs/heads/dev; do
        if [[ ! -d $q/lock ]] || ! grep -q "^$b " "$q/candidate" 2>/dev/null; then
            git -C "$R" merge-base --is-ancestor "$b" refs/heads/dev && return 0
            echo "BASE_LOST $b"; return 1
        fi
        echo "BASE_WAIT $b: waiting for the train to land the candidate on dev. If the train drops it, resume from dev."
        sleep 10
    done
}

# p1_red worktree suffix "testpaths": runs the phase 1 tests on the host before a p2 ask is spent on them (ND3 2026-12-22: two cx.effort asks lost to a missing argument and a setup error).
# Collection or setup errors stop the lane; otherwise the observed failures become the p2 lead note, so host-only tests need no red run in the peer sandbox.
p1_red() {
    local x seed rc=0 log=$B/w8-$2.red.log paths=()
    for x in $3; do  # peers cannot read _pkg/plan: the host copies a named audit repro test that phase 1 could not add
        seed=$(compgen -G "$root/_pkg/plan/*/repro/${x##*/}" | tail -n 1 || true)
        [[ ! -e $1/$x && -n $seed ]] && cp "$seed" "$1/$x" && echo "SEEDED $x"
        paths+=("$1/$x")
    done
    # Red asks only what phase 1 wrote: test files it did not touch already passed on this base. A changed helper or conftest runs all.
    local changed; changed=$(git -C "$1" status --porcelain=v1 --untracked-files=all --no-renames -- tests | grep -v '^ \?D' | cut -c4- || true)
    if [[ -n $changed ]] && ! grep -qvE '(^|/)test_[^/]*\.py$' <<< "$changed"; then
        mapfile -t paths < <(sed "s#^#$1/#" <<< "$changed")
    fi
    # LANE_FROM=p2: the red run is still valid (only a test defect was fixed since); WAVE_P2_NOTE must name that fix
    if [[ ${LANE_FROM:-} == p2 && -s $log ]]; then rc=1; else
    host_tests "$1" "$log" "${paths[@]}" -- --tb=line -rfE || rc=$?
    fi
    if (( rc != 0 && rc != 1 )) || grep -q '^ERROR [^ ]' "$log"; then
        echo "P1_SETUP_FAIL rc=$rc $(grep -m1 -E '^(ERROR [^ ]|E  |In )' "$log" | cut -c1-240) (log $log; fix the test, then LANE_RESUME=1 lane_go.sh)"
        return 1
    fi
    export WAVE_P2_NOTE="${WAVE_P2_NOTE:+$WAVE_P2_NOTE
}Observed host red (full log $log). Check each cause against the block; stop if one is not the expected cause. Tests that your sandbox cannot set up: mark them NOT_RUN, the lead runs green on the host.
$(grep '^FAILED ' "$log" | sed "s#$1/##" | cut -c1-240 | head -60)
$(tail -n 1 "$log")"
    echo "P1_RED $(tail -n 1 "$log")"
}
