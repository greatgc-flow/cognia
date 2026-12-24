#!/usr/bin/env bash
# suite_gap.sh HHMM [MAX_MIN [RETRY_MIN]]: open one agreed full-suite gap for the lanes waiting in tmp/mergeq, then close it.
# It first takes the shared directory lock HEAVY_LOCK (private/lane.private.conf), so no other project runs a suite meanwhile, and
# frees it at the end. Then it needs 6 GB free commit and under 50% CPU (else it frees the lock and tries again for an hour, then "GAP_SKIPPED"). A suite still running
# after MAX_MIN (default 15) is stopped, so it cannot run into other work (2026-12-24: 39 minutes under load, 7 timeouts).
# Prints one line per lane: IN or OUT of dev.
set +e
P=$(cd "$(dirname "$0")/.." && pwd); Q=$P/tmp/mergeq; R=$P/../cognia; AT=$1; MAX=${2:-15}; RETRY=${3:-60}
ps1(){ powershell -NoProfile -Command "$1" | tr -d '\r'; }
setq(){ printf '%s\n' "$1" > "$Q/hold.new" && mv -f "$Q/hold.new" "$Q/hold"; }
HEAVY_LOCK=; . "$P/private/lane.private.conf"
held=; old=; bye(){ [[ -n $old ]] && setq "$old"; free; }
trap bye EXIT
until (( 10#$(date +%H%M) >= 10#$AT )); do sleep 10; done
free(){ [[ -n $held ]] && { rm -f "$HEAVY_LOCK/who.txt"; rmdir "$HEAVY_LOCK"; held=; }; }
ok=; last=$((SECONDS + RETRY * 60))
while [[ -z $ok ]] && (( SECONDS < last )); do
  if [[ -n $HEAVY_LOCK && -z $held ]]; then
    mkdir "$HEAVY_LOCK" 2>/dev/null || { sleep 2; continue; }
    held=1; echo "cognia $(date +%H:%M)" > "$HEAVY_LOCK/who.txt"
  fi
  read -r mem cpu < <(ps1 '$o=Get-CimInstance Win32_OperatingSystem; $c=1..5|%{(Get-CimInstance Win32_Processor|Measure-Object LoadPercentage -Average).Average; Start-Sleep 1}; "{0} {1}" -f [int]($o.FreeVirtualMemory/1MB*10),[int]($c|Measure-Object -Average).Average')
  echo "$(date +%H:%M) lock ${held:-0}, free commit ${mem:-?}/10 GB, CPU ${cpu:-?}%"
  (( ${mem:-0} >= 60 && ${cpu:-100} < 50 )) && ok=1 || { free; sleep 60; }
done
[[ -n $ok ]] || { echo GAP_SKIPPED; exit 3; }
mapfile -t lanes < <(cd "$Q" && ls -- *.req 2>/dev/null | sed 's/\.req$//')
(( ${#lanes[@]} )) || { echo NO_LANES; exit 4; }
old=$(cat "$Q/hold")
setq "$(date +%s)"; end=$((SECONDS + MAX * 60))
while ls "$Q"/*.req > /dev/null 2>&1; do
  if (( SECONDS > end )); then
    setq "$old"
    ps1 'Get-CimInstance Win32_Process | ? { $_.Name -eq "python.exe" -and $_.CommandLine -match "pt_shards\.py" -and $_.CommandLine -match "merge-train" } | % { taskkill /T /F /PID $_.ProcessId } | Out-Null'
    echo "$(date +%H:%M) STOPPED after $MAX minutes"; break
  fi
  sleep 10
done
setq "$old"; sleep 30
echo "$(date +%H:%M) hold $(cat "$Q/hold"), dev $(git -C "$R" rev-parse --short dev)"
for l in "${lanes[@]}"; do git -C "$R" merge-base --is-ancestor "lane/$l" dev && echo "IN $l" || echo "OUT $l"; done
