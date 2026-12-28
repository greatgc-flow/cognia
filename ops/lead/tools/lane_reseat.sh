#!/usr/bin/env bash
# lane_reseat.sh suffix tag K R "WP title" "evidence" [WAIT_GLOB]: rerun review seat K (1|2) that did not start or gave no valid verdict,
# keep the other seat's approval on the same lane HEAD, then merge when all R seats approve.
# WAIT_GLOB: wait until no such file exists first (e.g. shard logs of a running suite; a loaded CPU fails the reviewer start).
# Seats come from lane.conf through peer_route.sh (caller env REV_PROFILES first); approval and pass mark are merge_gate.sh's.
# RESEAT_REVIEW names a stand-in for lane_review.sh (merge_selftest.sh).
. "$(dirname -- "${BASH_SOURCE[0]}")/merge_gate.sh" || exit 2
T=$MG_T; B=$MG_B; R=$MG_R
S=${1:-}; G=${2:-}; K=${3:-}; N=${4:-}; TITLE=${5:-}; EV=${6:-}; WG=${7:-}; W=$R/.worktrees/$S
[[ $S && $G && $TITLE && $K =~ ^[12]$ && $N =~ ^[12]$ ]] && (( K <= N )) && [[ -d $W ]] ||
  { echo "BAD_ARGS: lane_reseat.sh suffix tag K R \"title\" \"evidence\" [WAIT_GLOB]"; exit 2; }
next=0
while [[ -n $WG ]] && compgen -G "$WG" > /dev/null; do
  if (( SECONDS >= next )); then echo "RESEAT_WAIT $S: waits until no file matches $WG"; next=$((SECONDS + MERGE_STATUS_INTERVAL)); fi
  sleep 15
done
done_line(){ echo "RESEAT_DONE $S $G"; }
# passing PREFIX: the reply of that seat is a scored approval bound to its own query.
passing(){ [[ -f $1.md && $(mg_verdict "$1.out.md" "$(head -n 1 "$1.md" | tr -d '\r')") == approve ]]; }
sha=$(git -C "$W" rev-parse HEAD) || exit 1
o=$((3 - K)); other=$B/rev-$S.astra$o
if (( N == 2 )); then
  passing "$other" && grep -q "tip=$sha " "$other.md" ||
    { echo "OTHER_SEAT_NOT_APPROVED $S: seat $o has no scored approval of $(mg_short "$sha"). Start a full review round."; exit 1; }
fi
# A seat that asked for changes or scored below the pass mark has judged this tip: another reviewer in its place would only hide that.
seat=$B/rev-$S.astra$K
if [[ -f $seat.md ]] && grep -q "tip=$sha " "$seat.md"; then
  bind=$(head -n 1 "$seat.md" | tr -d '\r'); v=$(mg_verdict "$seat.out.md" "$bind")
  if [[ $v != none && $v != approve ]] && grep -qE '^VERDICT:? changes' "$seat.out.md"; then v=changes; fi
  if [[ $v == changes || $v == LOW_SCORE ]]; then
    echo "SEAT_HAS_VERDICT $S seat$K: $v on $(mg_short "$sha"), see $seat.out.md. Fix its findings and start a full review round on the new tip."; exit 1
  fi
fi
. "$T/peer_route.sh" || exit 2
route_defaults || exit 2
read -ra prof <<< "$REV_PROFILES"
(( ${#prof[@]} >= K )) || { echo "REVIEW_SEATS $S needs $K profiles. Configure reviewer seats and retry."; exit 2; }
kept=; if (( N == 2 )); then kept=$(cat "$other.by" 2> /dev/null); [[ -n $kept ]] || { echo "KEPT_SEAT_UNKNOWN $S: no $other.by names its reviewer. Start a full review round."; exit 1; }; fi
[[ ${prof[K-1]} != "$kept" ]] || { echo "REVIEW_TWICE $S: $kept already fills seat $o. Name another profile in REV_PROFILES."; exit 1; }
hold=$B/rev-$S.reseat$G.$(date +%H%M%S)
for x in "$B/rev-$S.astra$K".* "$B/rev-$S.astra.complete" "$B/rev-$S.md"; do [[ -f $x ]] && mv "$x" "$hold.${x#"$B/rev-$S."}"; done
# lane_review always writes seat 1 when R=1: park the approved seat as seat 2.
if (( N == 2 && K == 2 )); then for x in "$other".*; do mv "$x" "$B/rev-$S.astra2.${x#"$other".}"; done; fi
# After a refusal the kept approval goes back to seat 1, so the same command can run again.
unpark(){
  (( N == 2 && K == 2 )) || return 0
  local x
  for x in "$B/rev-$S.astra1".*; do [[ ! -f $x ]] || mv "$x" "$hold.new.${x#"$B/rev-$S.astra1."}"; done
  for x in "$B/rev-$S.astra2".*; do [[ ! -f $x ]] || mv "$x" "$B/rev-$S.astra1.${x#"$B/rev-$S.astra2."}"; done
  for x in "$hold.new".*; do [[ ! -f $x ]] || mv "$x" "$B/rev-$S.astra2.${x#"$hold.new."}"; done
}
REV_PROFILES=${prof[K-1]} REV_NOT=$kept REV_RESEAT=1 bash "${RESEAT_REVIEW:-$T/lane_review.sh}" "$S" 1 "$EV" 2>&1 | tail -n 4
rc=${PIPESTATUS[0]}
(( rc == 0 )) && [[ -f $B/rev-$S.astra.complete ]] ||
  { echo "REVIEW_STOP $S: the reseated review did not finish successfully (exit $rc). Resolve it and rerun."; unpark; done_line; exit 1; }
for ((k = 1; k <= N; k++)); do
  passing "$B/rev-$S.astra$k" ||
    { echo "NOT_APPROVED $S seat$k: needs VERDICT: approve and SCORE at least $REVIEW_PASS/100"; unpark; done_line; exit 1; }
done
[[ $(git -C "$W" rev-parse HEAD) == "$sha" ]] || { echo "HEAD_MOVED $S: review the current tip"; done_line; exit 1; }
[[ ${MERGE_NEED:-0} =~ ^[0-9]$ ]] && (( ${MERGE_NEED:-0} >= N )) || export MERGE_NEED=$N
mg_gate "$S" || { echo "$MG_LINE"; done_line; exit 1; }
echo "MERGE_START $S ${sha:0:7}"
bash "$T/merge_after.sh" merge_lane "$S" "$TITLE ($G; R=$N approve on ${sha:0:7}); owner grant 2026-12-13 dev merge" > "$B/$S.merge.run.log" 2>&1
rc=$?; tail -n 3 "$B/$S.merge.run.log"
done_line; exit "$rc"
