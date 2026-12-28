#!/usr/bin/env bash
# lane_fix.sh suffix tag "expect-globs" uses the dispatched wave's fix brief.
source "$(dirname -- "$0")/peer_common.sh" || exit 2
(( $# == 3 )) || die "Expected suffix tag paths"
S=$1; T=$2; G=$3
valid "$T"
lane_lock
ownership
prefix=$B/$wave-$S.$T
[[ -s $prefix.md && ! -L $prefix.md ]] || die "Missing fix brief"
[[ -n $G && $G != *..* && $G != *, && $G != ,* && $G != *,,* && $G != *$'\n'* ]] || die "Bad paths"
IFS=, read -ra requested <<< "$G"
selected=()
for pattern in "${requested[@]}"; do
    [[ $pattern =~ ^(src|tests|static)/[A-Za-z0-9_./*?-]+$ &&
       $pattern != *//* && $pattern != */.* ]] || die "Invalid path pattern"
    for path in "${owned[@]}"; do
        if [[ $pattern == $path ]]; then selected+=("$pattern")
        elif [[ $path == $pattern ]]; then selected+=("$path"); fi
    done
done
(( ${#selected[@]} )) || die "No authorized paths"
G=$(IFS=,; echo "${selected[*]}")
query=$prefix.query.md
unused "$prefix.out.md" "$prefix.log"
fix_query() {
    base_rules_line "ops/lead/workspace/AGENTS.md in the lane folder"
    printf 'Follow the current fix brief for the candidate, authorized focused command, runner and expected red. Edit only these paths: %s. No Git writes.\n' "$G"
    printf 'Reply in at most 10 lines with runner, command, cause, changes and counts. Use PASS, FAIL or NOT_RUN with reasons. If Windows cx scratch is unavailable, report affected tmp_path checks as NOT_RUN and hand them back to the lead. The launcher saves the report to %s.\n\n' "$prefix.out.md"
    cat "$prefix.md"
}
if [[ -f $query && ! -L $query ]]; then
    fix_query | cmp -s "$query" - || die "Fix query changed"
else
    unused "$query"
    (set -C; fix_query > "$query")
fi
fp=$FIX_PROFILE; ask "$prefix" "${fp%%.*}" -p "$fp" --query-file "$query" --stream "$wave-$S-$T-$(date +%H%M)" --fresh --class implement --writable -w "$R/.worktrees/$S" --expect-paths "$G"
