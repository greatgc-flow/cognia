#!/usr/bin/env bash
# Resume a stopped lane: lane_again.sh red|green "NOTE for phase 2 and review" <lane_go.sh arguments>
# red = from the host red run (phase 2 follows); green = from the host green run.
P={{PACKAGE}}; T=$P/tools; B=$P/briefs
from=$1; export WAVE_P2_NOTE=$2; shift 2; suffix=$2
case $from in green) export LANE_FROM=green;; red) unset LANE_FROM;; *) echo "red|green expected"; exit 2;; esac
export LANE_RESUME=1
log=$B/go-$suffix.log
[[ -f $log ]] && mv "$log" "$P/tmp/old/go-$suffix.$(date +%m%d%H%M%S).log"
while ps -ef | grep -qE "[l]ane_(review|ci|reci)\.sh"; do echo "RESUME_WAIT $suffix: active checks or reviews must finish before resuming"; sleep 15; done
rc=0; bash "$T/lane_go.sh" "$@" > "$log" 2>&1 || rc=$?
tail -n 3 "$log" | cut -c1-300
exit "$rc"
