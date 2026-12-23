#!/usr/bin/env bash
# lane_after.sh WAVE "suffix ..." < spec : when the named lanes are merged and pushed, check that every lane of the spec is ready (lane_ready.py), then start them together.
# Strict order (owner, 2026-12-23): no lane starts from a commit that is still under test. Lanes of one spec must not own the same file.
# Name every lane whose result or file the new lane needs.
# Spec line: LANE|suffix|profile|R|test paths|commit message   (LANE is the lane name in the wave's PLAN.md)
{ P=D:/Engram2/workspace/_pkg; T=$P/tools; B=$P/briefs; wave=$1; after=$2; spec=$(cat)
export REV_PROFILES=${REV_PROFILES:-"cx.effort cc.standard"} REV_FALLBACK=${REV_FALLBACK:-cx.standard} FIX_PROFILE=${FIX_PROFILE:-cx.effort}
unset LANE_RESUME LANE_FROM WAVE_P2_NOTE FIX_BY EARLY LANE_BASE
[[ -z $after ]] || bash $T/wait_merged.sh $after || { echo "NOT_STARTED $wave: $after"; exit 1; }
all=""
while IFS='|' read -r lane suffix profile r tests msg; do
  [[ -n $lane ]] || continue
  block=$(cd D:/Engram2/workspace && cognia/.venv/Scripts/python.exe -X utf8 _pkg/tools/lane_block.py $wave $lane $lane $suffix $r $profile | tr -d '\r'; exit ${PIPESTATUS[0]}) || { echo "BLOCK_FAIL $lane $block"; exit 1; }
  owned=$(tail -n +3 <<< "$block"); echo "$block"
  D:/Engram2/workspace/cognia/.venv/Scripts/python.exe -X utf8 $T/lane_ready.py $wave $lane "$after" <<< "$owned" || { echo "NOT_STARTED $wave $lane"; exit 1; }
  all+=$owned$'\n'
done <<< "$spec"
twice=$(grep . <<< "$all" | sort | uniq -d); [[ -z $twice ]] || { echo "NOT_STARTED $wave: two lanes own" $twice; exit 1; }
[[ -z ${LANE_CHECK_ONLY:-} ]] || exit 0
while IFS='|' read -r lane suffix profile r tests msg; do
  [[ -n $lane ]] || continue
  { bash $T/lane_go.sh $lane $suffix $profile $r "$tests" "$msg" > $B/go-$suffix.log 2>&1 < /dev/null; tail -n 2 $B/go-$suffix.log | cut -c1-300; } &
  sleep 8
done <<< "$spec"
wait; exit; }
