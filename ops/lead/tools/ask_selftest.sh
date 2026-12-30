#!/usr/bin/env bash
# ask_selftest.sh: proof for ask_doc.sh, peer_slot.sh, route_select and the seats of lane_review.sh. A fake peerhub on PATH answers; nothing outside a temp
# folder is read or written. Prints one line per failed check and "RESULT pass=N fail=M"; exit 0 only without a failure. About one minute.
T=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P); XU=$(mktemp -d) || exit 2; X=$XU; ! command -v cygpath > /dev/null || X=$(cygpath -m "$XU"); trap 'rm -rf "$XU"' EXIT
unset REV_PROFILES REV_FALLBACK ASK_DIRS ASK_NOT ASK_FALLBACK_SEAT ROUTE_NOW ROUTE_CONF CC_SLOTS CX_SLOTS AG_SLOTS
pass=0; fail=0
is() { if [[ $1 == "$2" ]]; then pass=$((pass+1)); else fail=$((fail+1)); echo "FAIL $3: got '$1', want '$2'"; fi; }
has() { if grep -qE -- "$2" <<< "$1"; then pass=$((pass+1)); else fail=$((fail+1)); echo "FAIL $3: no /$2/ in: ${1:0:300}"; fi; }
mkdir -p "$X/bin" "$X/ws/_pkg/briefs" "$X/ws/_pkg/tools" "$X/ws/_pkg/plan" "$X/ws/cognia" "$X/slots" "$X/t"
cp "$T"/{ask_doc,peer_slot,peer_route,merge_gate,lane_review}.sh "$X/t/"
grep -v "^_lane_conf\|^for _lane_conf\|^unset _lane_conf" "$T/lane.conf" > "$X/t/lane.conf"; cat >> "$X/t/lane.conf" <<END
PEER_BASE_FILE="$X/ws/PEER_BASE.md"
SEAT_IMPLEMENT=cx.a; SEAT_FIX=cx.a; SEAT_REVIEW="cc.a cx.a"; SEAT_GATE_AUTHOR=cc.a; SEAT_GATE_SCORER=cx.a; SEAT_GATE_SCORER_FALLBACK=ag.a
SEAT_DOCUMENT="cc.a|cx.a"; SEAT_REVIEW_FALLBACK="cx.a|cx.b|cc.b"
. "$X/slots.conf"
END
printf 'Invented base rules.\n' > "$X/ws/PEER_BASE.md"
printf 'Invented repository rules.\n' > "$X/ws/cognia/AGENTS.md"
: > "$X/slots.conf"
cat > "$X/bin/peerhub" <<END
#!/usr/bin/env bash
echo "\$1" >> "$X/peerhub.calls"
if [[ \$1 == diag ]]; then cat "$X/plan.json"; exit; fi
prof=; out=; w=; q=; : > "$X/last.query"
while (( \$# )); do
  case \$1 in
    -p) prof=\$2; shift ;;
    --response-out) out=\$2; shift ;;
    -w) w=\$2; shift ;;
    --query-file) q=\$2; cat "\$q" >> "$X/last.query"; shift ;;
  esac
  shift
done
echo "\$prof \$w" >> "$X/calls"
[[ ! -e "$X/fail.\$prof" ]] || exit 75
[[ ! -e "$X/empty.\$prof" ]] || exit 0
{ [[ \$(head -n1 "\$q") != REVIEW* ]] || head -n1 "\$q"; printf 'VERDICT: approve  \nSCORE: 95/100\n'; } > "\$out"
END
chmod +x "$X/bin/peerhub"; export PATH="$(cygpath -u "$X" 2> /dev/null || echo "$X")/bin:$PATH"
plan() { echo '{"v":"2.0","pool_cols":["ref","state","left_pct","pace_pp","action"],"pools":[["quota:cc:C-7D","ok",'$1',0,"use"],["quota:cx:X-7D","ok",'$2',0,"use"],["quota:ag:G-7D","ok",90,0,"use"]]}' > "$X/plan.json"; }
plan 90 90
export ASK_WORKSPACE=$X/ws ASK_BRIEFS=$X/ws/_pkg/briefs SLOT_ROOT=$X/slots SLOT_CONF=$X/t/lane.conf LANE_CONF=$X/t/lane.conf ROUTE_CONF=$X/t/lane.conf SLOT_POLL=1 ASK_SAY=1
B=$ASK_BRIEFS; echo "the task" > "$B/j.md"
doc() { bash "$X/t/ask_doc.sh" j "$X/ws/_pkg/plan" "$@" 2>&1; }
o=$(doc cx.a); is "$o" "j BY cx.a" "a plain ask prints one line"
has "$(cat "$X/last.query")" "base rules apply.*ops/lead/workspace/AGENTS.md" "the query names the base rules"
is "$(find "$X/slots" "$B" -name '*-slot.*' -o -name '*.part' | wc -l | tr -d ' ')" 0 "slot and part file are gone"
o=$(doc); is "$o" "j BY cc.a" "default seat"
is "$(head -n1 "$X/last.query")" "Invented base rules." "the base starts the query"
is "$(grep -cFx 'Invented base rules.' "$X/last.query")" 1 "the base appears once"
is "$(sed -n '2p' "$X/last.query")" "Invented repository rules." "cc gets its repository rules next"
cp "$X/t/lane.conf" "$X/lane.saved"
sed -i '/^PEER_BASE_FILE=/d' "$X/t/lane.conf"
n=$(wc -l < "$X/peerhub.calls")
rc=0; o=$(doc) || rc=$?
is "$rc" 2 "an absent base setting exits 2"
has "$o" "PEER_BASE_FILE must name a readable, non-empty file" "an absent base setting explains the stop"
is "$(wc -l < "$X/peerhub.calls")" "$n" "a missing setting stops before any peerhub call"
mv -- "$X/lane.saved" "$X/t/lane.conf"
plan 5 90; o=$(doc); has "$o" "^j BY cx.a$" "default seat follows the quota"; has "$o" "QUOTA_REROUTE document" "and says so"; plan 90 90
echo OLD > "$B/j.cx.a.out.md"; touch "$X/empty.cx.a"; o=$(doc cx.a); rm "$X/empty.cx.a"
has "$o" "^ASK_FALLBACK j: cx.a failed .* -> cx.b$" "an empty reply is a failure and the replacement is named"; is "$(tail -n1 <<< "$o")" "j BY cx.b" "the replacement signs"; is "$(cat "$B/j.cx.a.out.md")" OLD "an empty reply does not replace the old file"
touch "$X/fail.cc.a"; o=$(ASK_NOT="cx.a cx.b" doc cc.a cx.a); is "$(tail -n1 <<< "$o")" "j BY cc.b" "no replacement from another seat"
touch "$X/fail.cc.b"; o=$(ASK_NOT="cx.a cx.b" doc cc.a); is "$(tail -n1 <<< "$o")" "j FAIL" "both failed"; rm "$X"/fail.*
echo 'CX_SLOTS=1' > "$X/slots.conf"; mkdir "$X/slots/cx-slot.1"; echo $$ > "$X/slots/cx-slot.1/pid"; n=$(wc -l < "$X/calls")
o=$(SLOT_WAIT_MAX=2 doc cx.a); has "$o" "^ASK_WAIT j: all 1 cx slots are busy" "waiting is said"; has "$o" "^ASK_SLOT_TIMEOUT j" "waiting ends"; is "$(wc -l < "$X/calls")" "$n" "nobody was asked"
echo 'CX_SLOTS=1; CX_SLOTS_UNTIL="2026-01-01 00:00"' > "$X/slots.conf"; is "$(doc cx.a)" "j BY cx.a" "an expired limit is no limit"
echo 'CX_SLOTS=1; CX_SLOTS_UNTIL="2099-01-01 00:00"' > "$X/slots.conf"; has "$(SLOT_WAIT_MAX=1 doc cx.a)" "ASK_SLOT_TIMEOUT" "a limit before its end holds"
rm -r "$X/slots/cx-slot.1"; mkdir "$X/slots/cx-slot.1"; echo 999999 > "$X/slots/cx-slot.1/pid"; is "$(doc cx.a)" "j BY cx.a" "the slot of a dead shell is taken over"
echo 'CX_SLOTS=two' > "$X/slots.conf"; has "$(doc cx.a)" "^ASK_SLOT_BAD j" "a wrong value stops the ask"; : > "$X/slots.conf"
echo 'CX_SLOTS=1; CX_SLOTS_UNTIL="tomorrow"' > "$X/slots.conf"; has "$(doc cx.a)" "^ASK_SLOT_BAD j" "a relative end is refused"; : > "$X/slots.conf"
echo $$ > "$B/.ask-j.pid"; has "$(doc cx.a)" "^ASK_BUSY j: shell $$ " "one name runs once"; echo 999999 > "$B/.ask-j.pid"; is "$(doc cx.a)" "j BY cx.a" "a dead run does not block"
has "$(ASK_REVIEW_PASS=91 bash "$X/t/ask_doc.sh" j "$X/ws/cognia/w" cx.a 2>&1)" "a reviewer writes outside" "no reviewer writes in the repository"
echo $(( $(date +%s) + 3 )) > "$X/slots/ask-hold"; o=$(doc cx.a); has "$o" "^ASK_HOLD j: waits until" "the hold is said"; is "$(tail -n1 <<< "$o")" "j BY cx.a" "and ends by itself"; rm "$X/slots/ask-hold"
# lane_review.sh with stubs for the lane state; a real small repo as the lane
W=$X/lane; git init -q "$W"; git -C "$W" config core.autocrlf false; mkdir -p "$W/ops"; echo a > "$W/ops/a.txt"; git -C "$W" add -A; git -C "$W" -c user.name=t -c user.email=t@example.invalid commit -qm a
cat > "$X/t/peer_common.sh" <<END
set -euo pipefail
root=$X/ws; B=\$root/_pkg/briefs; . "$X/t/peer_slot.sh"; . "$X/t/peer_route.sh"; route_defaults
die() { echo "\$*" >&2; exit 2; }; unused() { local p; for p; do [[ ! -e \$p ]] || die "exists \$p"; done; }; digest() { sha256sum < "\$1" | cut -c1-64; }
lane_lock() { W=$W; IB=x/y; }; ownership() { :; }; verified() { tip=\$(git -C "\$W" rev-parse HEAD); record=R1; }; check_dev() { :; }
ask() { local p=\$1 rc=0; shift; slot_take "\$1" "\${p##*/}" || return \$?; peerhub ask "\$@" --response-out "\$p.out.md" > "\$p.log" 2>&1 || rc=1; slot_free; return "\$rc"; }
END
sed -i 's/^mg_policy "\$tip".*/MG_MIN=1/' "$X/t/lane_review.sh"; echo 'printf "R1\nbody\n" > "'"$B"'/rev-$1.md"' > "$X/t/rev_brief.sh"
# as merge_gate.sh binds a query: line 1 ends with the hash of the brief, which starts on line 3
bound() { local q=$B/rev-l.astra$1.md b; b=$(sed -n 1p "$q"); is "$(tail -n +3 "$q" | sha256sum | cut -c1-64)" "${b##* }" "seat $1: the brief stands unchanged from line 3 on"; }
rev() { rm -f "$B"/rev-l*; REV_PROFILES=$1 bash "$X/t/lane_review.sh" l 2 ev 2>&1; }
: > "$X/calls"; o=$(rev "ag.a cx.a"); has "$o" "^== rev-l.astra2.out.md: VERDICT: approve" "two seats approve"; has "$o" "^astra1 ag.a exit=0" "the reviewer is named"; bound 1; bound 2; has "$(sed -n 2p "$B/rev-l.astra1.md")" "base rules apply" "the review query names the base rules"
is "$(grep -c "$W" "$X/calls")" 0 "no seat works on the lane"; has "$(grep '^ag' "$X/calls")" "rev/l-.*[.]ag1$" "the ag seat has an export of its own"; is "$(ls "$X/ws/_pkg/tmp/rev" | wc -l | tr -d ' ')" 0 "no export stays"
touch "$X/fail.ag.a"; o=$(rev "ag.a cx.a"); has "$o" "^REVIEW_FALLBACK l astra1: ag.a failed .* -> cx.b" "the replacement is named and is not the other seat"; has "$o" "^astra1 cx.b exit=0" "the replacement signs"
o=$(REV_NOT=cx.b rev "ag.a cx.a"); has "$o" "ag.a failed .* -> cc.b" "a kept seat is not asked again"
touch "$X/fail.cc.a"; o=$(rev "ag.a cc.a"); has "$o" "^REVIEW_TWICE l: cx.a" "one profile cannot fill two seats"; has "$o" "^REVIEW_STOP" "and the round stops"
echo "RESULT pass=$pass fail=$fail"; (( fail == 0 ))
