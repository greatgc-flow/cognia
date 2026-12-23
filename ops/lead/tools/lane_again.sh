#!/usr/bin/env bash
# Resume a stopped lane: lane_again.sh red|green "NOTE for phase 2 and review" <lane_go.sh arguments>
# red = from the host red run (phase 2 follows); green = from the host green run.
P=D:/Engram2/workspace/_pkg; T=$P/tools; B=$P/briefs
from=$1; export WAVE_P2_NOTE=$2; shift 2; suffix=$2
case $from in green) export LANE_FROM=green;; red) unset LANE_FROM;; *) echo "red|green expected"; exit 2;; esac
export LANE_RESUME=1 FIX_PROFILE=${FIX_PROFILE:-cx.effort} REV_PROFILES=${REV_PROFILES:-"cx.deepthink ag.deepthink"} REV_FALLBACK=${REV_FALLBACK:-cx.standard}
log=$B/go-$suffix.log
[[ -f $log ]] && mv "$log" "$P/tmp/old/go-$suffix.$(date +%m%d%H%M%S).log"
while ps -ef | grep -qE "[l]ane_(review|ci|reci)\.sh"; do sleep 15; done
bash $T/lane_go.sh "$@" > "$log" 2>&1
tail -n 3 "$log" | cut -c1-300
