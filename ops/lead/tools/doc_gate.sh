#!/usr/bin/env bash
# doc_gate.sh WAVE [NOT_BEFORE] : delivery gate for a wave package. WAVE-design.md ask -> WAVE-score.md ask -> one revision and rescore when below GATE_MIN (91).
# Two scores at most (owner 2026-12-23): below the gate after the rescore, the lead closes small points or makes the plan smaller. GATE_ROUND=2 (env) only when the owner asks: one more revision and rescore from the last score notes, without a new design; GATE_NOTE (env) = lead facts and decisions for the author.
# Package dir: _pkg/plan/WAVE. Asks run one at a time and only when no pt_shards run is active. Author and scorer come from different families: GATE_AUTHOR / GATE_SCORER, fallbacks GATE_AUTHOR_FB / GATE_SCORER_FB.
T=$(cd -- "$(dirname -- "$0")" && pwd); W=D:/Engram2/workspace; B=$W/_pkg/briefs; N=$1; O=$W/_pkg/plan/$N
[[ -s $B/$N-design.md && -s $B/$N-score.md ]] || { echo "USAGE doc_gate.sh WAVE [NOT_BEFORE] (needs $B/WAVE-design.md and WAVE-score.md)"; exit 2; }
if [[ -n $2 ]]; then t=$(date -d "$2" +%s) || exit 2; s=$((t - $(date +%s))); (( s > 0 )) && sleep "$s"; fi
idle() { while ps -ef | grep -q "[p]t_shards.py"; do sleep 30; done; }
score() { # NAME : ask the scorer, print the score
  local out by; out=$(bash "$T/ask_doc.sh" "$1" "$O-score" "${GATE_SCORER:-cx.deepthink}" "${GATE_SCORER_FB:-ag.deepthink}") || { echo "$out" >&2; return 1; }
  by=${out##* BY }; cp "$B/$1.$by.out.md" "$O-score/$1.md"
  grep -oE '^SCORE: [0-9]+' "$O-score/$1.md" | tail -n1 | grep -oE '[0-9]+'; }
# The self-check holds the repeated deduction causes; it is the one place to extend when a new cause repeats.
grep -q "^## Self-check before you finish" "$B/$N-design.md" || cat "$T/design_selfcheck.md" >> "$B/$N-design.md"
R=${GATE_ROUND:-}; last=$O-score/$N-score.md
if [[ -n $R ]]; then last=$(ls -t "$O-score/$N"-*score*.md | head -n 1); s=$(grep -oE '^SCORE: [0-9]+' "$last" | tail -n1 | grep -oE '[0-9]+')
else
idle; bash "$T/ask_doc.sh" "$N-design" "$O" "${GATE_AUTHOR:-cc.deepthink}" "${GATE_AUTHOR_FB:-cx.effort}" || exit 1
for f in REQUIREMENTS ANALYSIS DESIGN PLAN; do [[ -s $O/$f.md ]] || { echo "GATE_MISSING $f.md"; exit 1; }; done
idle; s=$(score "$N-score"); echo "GATE_SCORE ${s:-none}"
fi
if [[ -n $s ]] && (( s < ${GATE_MIN:-91} )); then
  { echo "# Revise the $N package"; echo; echo "Goal: raise the package in \`_pkg/plan/$N/\` to ${GATE_MIN:-91} or more. Original request: \`_pkg/briefs/$N-design.md\` (its limits still apply). Close every finding below in this one round by editing the four files; where a finding is wrong, say so in ANALYSIS.md with evidence."; echo "A fix can break a neighbour: after the edits, act as a strict scorer of the whole package, check each changed claim against the source, walk each red test through the code by hand, and fix what you find.";echo "Reply in at most 20 lines: each finding and how it was closed.";  echo; echo "## Scorer findings"; echo; cat "$last"; [[ -n ${GATE_NOTE:-} ]] && { echo; echo "## Lead facts and decisions"; echo; echo "$GATE_NOTE"; }; } > "$B/$N-revise$R.md"
  cp "$B/$N-score.md" "$B/$N-rescore$R.md"; [[ -n $R ]] && { echo; echo "Earlier findings: \`$last\`. First check that each one is closed, then the package as a whole."; } >> "$B/$N-rescore$R.md"
  idle; bash "$T/ask_doc.sh" "$N-revise$R" "$O" "${GATE_AUTHOR:-cc.deepthink}" "${GATE_AUTHOR_FB:-cx.effort}" || exit 1
  idle; s=$(score "$N-rescore$R"); echo "GATE_RESCORE ${s:-none}"
fi
[[ -n $s ]] && (( s >= ${GATE_MIN:-91} )) && echo "GATE_PASS $N $s" || { echo "GATE_FAIL $N ${s:-none}"; exit 1; }
