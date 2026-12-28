#!/usr/bin/env bash
# wave.sh wN dispatch WP suffix | wave.sh wN p2 suffix
source "$(dirname -- "$0")/peer_common.sh" || exit 2
[[ ${1:-} =~ ^w[1-9][0-9]*$ ]] || die "Expected wN"
wave=$1
case ${2:-} in
    dispatch) (( $# == 4 )) || die "Expected WP suffix"; valid "$3"; S=$4; phase=p1 ;;
    p2) (( $# == 3 )) || die "Expected suffix only (cx runs red)"; S=$3; phase=p2 ;;
    *) die "Use dispatch or p2" ;;
esac
valid "$S"
W=$R/.worktrees/$S
prefix=$B/$wave-$S
unused "$prefix.$phase.out.md" "$prefix.$phase.log"
command -v peerhub >/dev/null || die "peerhub unavailable"
set -C
fresh=()
if [[ $phase == p1 ]]; then
    block=$B/$wave-$3.block.txt
    [[ -s $block && -r $block && ! -L $block ]] || die "Missing block: $block"
    read_owned "$block"
    F=$prefix.md
    unused "$W" "$F"
    [[ ${WIP_MAX:-2} =~ ^[1-9][0-9]{0,8}$ ]] || die "Invalid WIP_MAX"
    lock=$B/.dispatch.lock
    for ((attempt=0; attempt<150; attempt++)); do
        if mkdir "$lock" 2>/dev/null; then break; fi
        sleep 0.1
    done
    (( attempt < 150 )) || die "Dispatch busy"
    trap 'rmdir "$lock"' EXIT
    unused "$W" "$F" "$prefix.p1.out.md" "$prefix.p1.log"
    rc=0
    git -C "$R" show-ref --verify --quiet "refs/heads/lane/$S" || rc=$?
    (( rc == 1 )) || die "Branch exists or lookup failed"
    trees=$(git -C "$R" worktree list --porcelain)
    n=0
    while IFS= read -r line; do
        if [[ $line == 'branch refs/heads/lane/'* ]]; then ((n+=1)); fi
    done <<< "$trees"
    (( n < ${WIP_MAX:-2} )) || die "WIP_MAX lane worktrees already mounted. Check WIP."
    # LANE_BASE: the merge train's commit under test (lane_after.sh). It contains dev; base_landed holds phase 2 until it is dev.
    sha=$(git -C "$R" rev-parse --verify "${LANE_BASE:-refs/heads/dev}^{commit}")
    git -C "$R" merge-base --is-ancestor refs/heads/dev "$sha" || sha=$(git -C "$R" rev-parse --verify refs/heads/dev)
    [[ $sha =~ ^[0-9a-f]{40}([0-9a-f]{24})?$ ]] || die "Invalid dev"
    git -C "$R" worktree add -b "lane/$S" "$W" "$sha"
    dispatch_lock=$lock
    lane_lock
    {
        echo "Dispatch base $sha"
        base_rules_line "ops/lead/workspace/AGENTS.md in the lane folder"
        echo "Phase 1: write the named tests and necessary empty import stubs within Owned paths, then stop. Report the expected red cause. Run checks only if this phase authorizes them. No Git writes."
        echo "A name or module that does not exist yet must not break collection: import its existing parent module at the top, or import it inside each test, so that every red test reports its own cause."
        echo "Reply in at most 20 lines. Give files, exact test command, expected red and checks run or NOT_RUN with reasons. The launcher saves the reply to $prefix.p1.out.md. Follow this phase contract if the block carries older phase or report instructions."
        echo "Plan: $root/_pkg/plan/PLAN_DETAILED.md, L3 row $3."
        while IFS= read -r line || [[ -n $line ]]; do
            line=${line//<ABS_WORKTREE_PATH>/"$W"}
            printf '%s\n' "${line//<DEV_SHA>/$sha}"
        done < "$block"
    } > "$F"
    rmdir "$lock"
    dispatch_lock=
    fresh=(--fresh)
else
    F=$prefix.p2.md
    unused "$F"
    [[ -s $prefix.p1.out.md && -s $prefix.md && -d $W && -f $W/.git ]] || die "Missing phase 1 or worktree"
    [[ $(tail -n 1 "$prefix.p1.log") == EXIT=0 ]] || die "Phase 1 incomplete"
    lane_lock
    read_owned "$prefix.md"
    sha=$(git -C "$W" rev-parse --verify HEAD)
    [[ $(head -n1 "$prefix.md") == "Dispatch base $sha" &&
       $(git -C "$R" merge-base "$sha" refs/heads/dev) == "$sha" ]] || die "Stale phase 1"
    cat > "$F" <<'END'
Phase 2. Check phase 1 succeeded. Run focused non-live red yourself before implementation; only when a Lead note below supplies an observed host red result should you use that result instead of running red yourself.
Exception for unavailable Windows cx scratch: if tmp_path checks cannot run because cx scratch is unavailable and no lead red result is supplied, assign those affected tmp_path checks to the lead, mark them NOT_RUN (do not wait for the lead or report STATUS blocked), and proceed directly with implementation and all unaffected red/green checks.
Stop on unexpected causes, setup errors or missing prerequisites (other than unavailable cx scratch for tmp_path checks). Never count those as red.
Implement minimally, run green, refactor and rerun. Respect all owner gates and owned paths.
No git writes. Full suite and live checks only when explicitly assigned and authorized.
Start line 1 with exactly: STATUS done or STATUS blocked <reason>.
Reply <=15 lines with verdict, files, runner, exact commands, counts, red causes, test changes and why, and contract proposals. Use PASS, FAIL and NOT_RUN with reasons.
END
    printf 'The launcher saves evidence to %s. Use this phase contract and report path for older dispatches.\n' "$prefix.p2.out.md" >> "$F"
    # cc seats cannot read _pkg/briefs, and a resumed lane may start without its phase-1 context: send both texts inline.
    if [[ -n ${WAVE_P2_FRESH:-} || $WAVE_PROFILE == cc.* ]]; then
        fresh=(--fresh)
        { printf '\n=== Work package (phase 1 instructions in it are done) ===\n'; cat "$prefix.md"
          printf '\n=== Phase 1 report ===\n'; cat "$prefix.p1.out.md"; printf '\n=== End phase 1 report ===\n'; } >> "$F"
    fi
    [[ -n ${WAVE_P2_NOTE:-} ]] && { printf 'Lead note: %s\n' "$WAVE_P2_NOTE" | iconv -c -f UTF-8 -t UTF-8 || :; } >> "$F"  # iconv drops a character that a byte cut split, and then returns 1
fi
profile=()
profile=(-p "$WAVE_PROFILE")
paths=$(IFS=,; echo "${owned[*]}")
ask "$prefix.$phase" "$WAVE_PEER" "${profile[@]}" --query-file "$F" --stream "${WAVE_STREAM:-$wave-$S-${WAVE_PROFILE%%.*}}" "${fresh[@]}" \
    --class implement --writable -w "$W" --expect-paths "$paths"
