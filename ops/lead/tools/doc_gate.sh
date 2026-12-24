#!/usr/bin/env bash
# doc_gate.sh WAVE [NOT_BEFORE] : delivery gate for a wave package. WAVE-design.md ask -> WAVE-score.md ask -> one revision and rescore when below REVIEW_PASS.
# Two scores at most (owner 2026-12-23): below the gate after the rescore, the lead closes small points or makes the plan smaller. GATE_ROUND=2 (env) only when the owner asks: one more revision and rescore from the last score notes, without a new design; GATE_NOTE (env) = lead facts and decisions for the author.
# Package dir: _pkg/plan/WAVE. Asks run one at a time and only when no pt_shards run is active. Author and scorer come from different families: GATE_AUTHOR / GATE_SCORER, fallbacks GATE_AUTHOR_FB / GATE_SCORER_FB.
source "$(dirname -- "${BASH_SOURCE[0]}")/merge_gate.sh" || exit 2
T=$MG_T; W=$MG_ROOT; B=$W/_pkg/briefs; N=${1:-}; O=$W/_pkg/plan/$N
[[ -s $B/$N-design.md && -s $B/$N-score.md ]] || { echo "USAGE doc_gate.sh WAVE [NOT_BEFORE] (needs $B/WAVE-design.md and WAVE-score.md)"; exit 2; }
source "$T/peer_route.sh" || exit 2
pass=$REVIEW_PASS
[[ ${GATE_MIN:-$pass} =~ ^([1-9][0-9]?|100)$ ]] || { echo "GATE_MIN_BAD: set a score from 1 to 100 or unset GATE_MIN"; exit 2; }
(( ${GATE_MIN:-pass} <= pass )) || pass=$GATE_MIN  # a caller may raise the shared score, never lower it
if [[ ! ${GATE_AUTHOR:-} ]]; then GATE_AUTHOR=$(route_value SEAT_GATE_AUTHOR) || { echo "$GATE_AUTHOR"; exit 2; }; fi
if [[ ! ${GATE_SCORER:-} ]]; then GATE_SCORER=$(route_value SEAT_GATE_SCORER) || { echo "$GATE_SCORER"; exit 2; }; fi
if [[ ! ${GATE_AUTHOR_FB:-} ]]; then GATE_AUTHOR_FB=$(route_value SEAT_REVIEW_FALLBACK) || { echo "$GATE_AUTHOR_FB"; exit 2; }; fi
if [[ ! ${GATE_SCORER_FB:-} ]]; then GATE_SCORER_FB=$(route_value SEAT_GATE_SCORER_FALLBACK) || { echo "$GATE_SCORER_FB"; exit 2; }; fi
if [[ -n ${2:-} ]]; then
  now=$(TZ="$(route_value ROUTE_TZ)" date -d "$2" +%s) || { echo "GATE_TIME_BAD $2: provide a valid start time"; exit 2; }
  s=$((now - $(date +%s)))
  if (( s > 0 )); then echo "GATE_WAIT $N: starts at $2. Change NOT_BEFORE to adjust the wait."; sleep "$s"; fi
fi
idle() { while ps -ef | grep -q "[p]t_shards.py"; do echo "GATE_WAIT $N: active suite must finish before the ask starts"; sleep 30; done; }
read_reply(){ # sets s (empty when unscored) and v from the shared reader
  read -r _ s _ < <(mg_parse "$1"); s=${s#-}
  v=$(REVIEW_PASS=$pass mg_verdict "$1")
}
score(){ # Asks the scorer and records its attributed report.
  local out by
  out=$(ASK_REVIEW_PASS=$pass bash "$T/ask_doc.sh" "$1" "$O-score" "$GATE_SCORER" "$GATE_SCORER_FB") ||
    { echo "$out" >&2; return 1; }
  by=${out##* BY }
  cp "$B/$1.$by.out.md" "$O-score/$1.md" || return 1
  last=$O-score/$1.md
  read_reply "$last"
}
# The self-check holds the repeated deduction causes; it is the one place to extend when a new cause repeats.
grep -q "^## Self-check before you finish" "$B/$N-design.md" || cat "$T/design_selfcheck.md" >> "$B/$N-design.md"
R=${GATE_ROUND:-}; last=$O-score/$N-score.md
if [[ -n $R ]]; then
  last=$(ls -t "$O-score/$N"-*score*.md 2>/dev/null | head -n 1)
  [[ -f $last ]] || { echo "GATE_MISSING $N: obtain a scorer report before requesting another round"; exit 1; }
  read_reply "$last"
else
idle; bash "$T/ask_doc.sh" "$N-design" "$O" "$GATE_AUTHOR" "$GATE_AUTHOR_FB" || exit 1
for f in REQUIREMENTS ANALYSIS DESIGN PLAN; do [[ -s $O/$f.md ]] || { echo "GATE_MISSING $f.md"; exit 1; }; done
idle; score "$N-score" || { echo "GATE_SCORE_FAIL $N: check the scorer log and rerun"; exit 1; }; echo "GATE_SCORE ${s:-NO_SCORE} $v"
fi
if [[ -n $s && $v != approve ]]; then
  { echo "# Revise the $N package"; echo; echo "Goal: raise the package in \`_pkg/plan/$N/\` to $pass or more. Original request: \`_pkg/briefs/$N-design.md\` (its limits still apply). Close every finding below in this one round by editing the four files; where a finding is wrong, say so in ANALYSIS.md with evidence."; echo "A fix can break a neighbour: after the edits, act as a strict scorer of the whole package, check each changed claim against the source, walk each red test through the code by hand, and fix what you find.";echo "Reply in at most 20 lines: each finding and how it was closed.";  echo; echo "## Scorer findings"; echo; cat "$last"; [[ -n ${GATE_NOTE:-} ]] && { echo; echo "## Lead facts and decisions"; echo; echo "$GATE_NOTE"; }; } > "$B/$N-revise$R.md"
  cp "$B/$N-score.md" "$B/$N-rescore$R.md"; [[ -n $R ]] && { echo; echo "Earlier findings: \`$last\`. First check that each one is closed, then the package as a whole."; } >> "$B/$N-rescore$R.md"
  idle; bash "$T/ask_doc.sh" "$N-revise$R" "$O" "$GATE_AUTHOR" "$GATE_AUTHOR_FB" || exit 1
  idle; score "$N-rescore$R" || { echo "GATE_SCORE_FAIL $N: check the rescore log and rerun"; exit 1; }; echo "GATE_RESCORE ${s:-NO_SCORE} $v"
fi
[[ $v == approve ]] && echo "GATE_PASS $N $s" || { echo "GATE_FAIL $N ${s:-NO_SCORE} $v. Check the scorer reply and resolve the findings before requesting another round"; exit 1; }
