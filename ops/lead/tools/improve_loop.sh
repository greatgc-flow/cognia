#!/usr/bin/env bash
# improve_loop.sh : synthesis (cx.astra) -> two independent cx.astra audits until score >= REVIEW_PASS, max 4 rounds
source "$(dirname -- "$0")/peer_common.sh" || exit 2
W=$root/_pkg/an-repo;  # independent clone: lane commits must not trip read-only asks
P=$root/_pkg/plan; max=4
target=$(route_value REVIEW_PASS); [[ $target =~ ^([1-9][0-9]?|100)$ ]] || die "REVIEW_PASS in lane.conf is not a score: $target"
for s in arch code proc ag; do [[ -s $B/an-$s.out.md ]] || die "Missing analysis an-$s"; done
rubric='Rubric (100): 1 Evidence/traceability of each finding to code, docs, git or reports (15); 2 Prioritization by impact x confidence with explicit rationale (15); 3 Integration with the existing wave plan (PLAN_DETAILED, STATUS_SCHEDULE): dependencies, WIP<=2, lane file ownership, no conflict with running lanes E2a/F4 (15); 4 Concrete, TDD-ready actions (owned paths, red tests, steps) (15); 5 Measurable numeric acceptance criteria (10); 6 Risks, owner gates and NOT_RUN honesty (10); 7 Feasibility under env constraints and peer quota (cx sandbox pytest ACL, Windows host, PACE) (10); 8 Internal consistency (10).'
present() { [[ -e $1 || -L $1 ]]; }
artifact() { [[ -f $1 && ! -L $1 && -s $1 ]]; }

save_prompt() {
  local path=$1 body=$2
  if present "$path"; then
    artifact "$path" && printf '%s\n' "$body" | cmp -s - "$path" ||
      die "Prompt mismatch: $path"
  else
    (set -C; printf '%s\n' "$body" > "$path") || die "Cannot create prompt: $path"
  fi
}

# ask writes its exit status last. A partial response is never proof of success.
completed() {
  artifact "$1.log" && [[ $(tail -n 1 "$1.log") == EXIT=0 ]]
}

resume_ask() {
  local prefix=$1 log=$1.log reply=$1.out.md n=1 reason=failed
  if completed "$prefix"; then
    artifact "$reply" || die "Missing completed reply: $reply"
    # A successful transport can still leave an unusable audit on replay.
    if [[ $prefix != "$left" && $prefix != "$right" ]] || read_score "$reply" >/dev/null; then
      return 0
    fi
    reason=rejected
  fi
  # Reserve a free number for both parts of the attempt.
  if present "$log"; then
    [[ -f $log && ! -L $log ]] || die "Invalid log: $log"
    while present "$prefix.$reason$n.log" || present "$prefix.$reason$n.out.md"; do
      ((n++))
    done
    if present "$reply"; then
      [[ -f $reply && ! -L $reply ]] || die "Invalid reply: $reply"
      mv -n -- "$reply" "$prefix.$reason$n.out.md" && ! present "$reply" || die "Cannot archive $reply"
    fi
    mv -n -- "$log" "$prefix.$reason$n.log" && ! present "$log" || die "Cannot archive $log"
  fi
  ask "$@"
}

synthesis_prompt() {
  if (( i == 1 )); then
    echo "Author the Cognia improvement plan (read-only; no edits, no git writes). Inputs: four independent analyses, read in full:"
    for s in arch code proc ag; do echo "- $B/an-$s.out.md"; done
    echo "Also read bounded: $P/PLAN_DETAILED.md (L0-L2, wave table), $P/STATUS_SCHEDULE_20261213.md section 6, cognia docs/HANDOFF.md top, AGENTS.md lane table."
    echo "Merge and deduplicate findings; resolve disagreements explicitly (say which analysis and why). Produce IMPROVE_PLAN: ranked items, each with class, evidence, change, owned paths, red test or check, numeric acceptance, effort, R=1/R=2, owner decision needed, and placement into waves (new WP ids IMP-n) without breaking WIP 2 or file ownership. Include an owner-decision batch list and a revised schedule delta."
    echo "$rubric"
    echo "Your reply IS the plan file: start with a summary of at most 20 lines, then '=== PLAN ===' and the full plan (max ~350 lines). End with an Appendix 'Self-score' (not used as evidence)."
  else
    echo "Revise the improvement plan to round $i (read-only). Previous plan: $P/IMPROVE_PLAN.r$((i-1)).md.out.md. Independent audit: $P/IMPROVE_SCORE.r$((i-1)).md.out.md. Fix every deduction you agree with; rebut others with evidence. Add an appendix change log for this round."
    echo "$rubric"
    echo "Reply IS the full revised plan in the same format (summary <=20 lines, '=== PLAN ===', full plan)."
  fi
}

audit_prompt() {
  echo "Independent audit (you did not write this plan). Read-only. Plan: $P/IMPROVE_PLAN.r$i.md.out.md. Verify claims against the repo {{REPOSITORY}} (dev), $P/PLAN_DETAILED.md and the four analyses $B/an-{arch,code,proc,ag}.out.md, by sampling. Ignore the author's self-score."
  (( i > 1 )) && echo "Previous audits: $P/IMPROVE_SCORE.r$((i-1)).md.out.md and $P/IMPROVE_SCORE.r$((i-1)).b.md.out.md (same rubric; check whether deductions were fixed)."
  echo "$rubric"
  echo "Reply: first line exactly 'TOTAL: <n>/100', then a score table (criterion, max, given). Then for EVERY criterion: (a) score rationale with concrete evidence (file:line, plan section, report path) for each point given and each point deducted; (b) detailed improvement actions: what to change, where, how to verify, and the expected points regained. End with the top 5 improvements ranked by points regained x effort. Max ~200 lines."
}

read_score() {
  local file=$1 line extra
  [[ -f $file && ! -L $file ]] || return 1
  IFS= read -r line < "$file" || [[ -n $line ]] || return 1
  [[ $line =~ ^TOTAL:\ (0|[1-9][0-9]?|100)/100$ ]] || return 1
  extra=$(tail -n +2 "$file" | grep -cE '^TOTAL:' || true)
  [[ $extra == 0 ]] || return 1
  printf '%s' "${BASH_REMATCH[1]}"
}

# Replay the recorded prefix and append only missing lines.
history_file=$P/IMPROVE_LOOP.log
records=()
cursor=0
if present "$history_file"; then
  [[ -f $history_file && ! -L $history_file ]] || die "Invalid loop log"
  mapfile -t records < "$history_file"
fi
record() {
  if (( cursor < ${#records[@]} )); then
    [[ ${records[cursor]} == "$1" ]] || die "Conflicting loop log: $1"
  else
    echo "$1" >> "$history_file"
  fi
  ((cursor+=1))
  echo "$1"
}

for ((i=1; i<=max; i++)); do
  syn=$P/IMPROVE_PLAN.r$i
  src=$syn.out.md
  dst=$syn.md.out.md
  q=$B/imp-syn.r$i.md
  a=$B/imp-aud.r$i.md
  left=$P/IMPROVE_SCORE.r$i.md
  right=$P/IMPROVE_SCORE.r$i.b.md
  if ! artifact "$dst" && { present "$a" || present "$B/imp-syn.r$((i+1)).md" ||
      present "$left.log" || present "$right.log" || (( cursor < ${#records[@]} )); }; then
    die "Missing predecessor plan r$i"
  fi
  if (( i > 1 )); then
    artifact "$P/IMPROVE_PLAN.r$((i-1)).md.out.md" || die "Missing predecessor plan r$((i-1))"
  fi
  save_prompt "$q" "$(synthesis_prompt)"
  if present "$dst"; then
    unused "$src"
    completed "$syn" && artifact "$dst" || die "Invalid transferred plan r$i"
  else
    fresh=()
    if (( i == 1 )); then fresh=(--fresh); fi
    resume_ask "$syn" cx -p cx.astra --query-file "$q" --stream imp-syn-astra "${fresh[@]}" -w "$W" ||
      die "synthesis r$i failed"
    unused "$dst"
    mv -- "$src" "$dst" || die "Cannot transfer synthesis artifact r$i"
    artifact "$dst" && ! present "$src" || die "Incomplete transfer r$i"
  fi

  save_prompt "$a" "$(audit_prompt)"
  resume_ask "$left" cx -p cx.astra --query-file "$a" --stream imp-aud-r$i-a --fresh -w "$W" & p1=$!
  resume_ask "$right" cx -p cx.astra --query-file "$a" --stream imp-aud-r$i-b --fresh -w "$W" & p2=$!
  failed=
  wait "$p1" || failed=a
  wait "$p2" || failed=b
  [[ -z $failed ]] || die "audit r$i $failed failed"

  s1=$(read_score "$left.out.md") || die "Invalid scorer a first-line score"
  s2=$(read_score "$right.out.md") || die "Invalid scorer b first-line score"
  score=$(( s1 < s2 ? s1 : s2 ))
  record "ROUND $i SCORES a=$s1 b=$s2" > /dev/null
  record "ROUND $i SCORE $score"
  if (( score >= target )); then
    record "DONE r$i $score"
    exit 0
  fi
done
record "STOP max rounds, last $score"
exit 1
