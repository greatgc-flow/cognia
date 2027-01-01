#!/usr/bin/env bash
# Offline proof for ask_doc.sh, peer_slot.sh, route_select and the seats of lane_review.sh.
# ASK_SELFTEST_SCRATCH selects the parent for disposable fixtures. RESULT reports pass/fail counts.
# Lead's separate managed proof: under fix6/scratch/managed create briefs/fix6-proof.md,
# reads.txt (the absolute paths to reviewed and to reviewed/input with space, on separate lines),
# and note.txt with an invented token inside input with space. Put the test_sandbox.py below in reviewed, omitting
# the FAIL_TEST assertion. Ask the peer to read note.txt, run the named pytest node from reviewed
# with the generated command for that external target and report the token and pytest result.
# Compare reviewed before/after and verify the exact attempt child is gone after launcher exit.
T=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P) || exit 2
scratch=$(cd -P -- "${ASK_SELFTEST_SCRATCH:-${TMPDIR:-/tmp}}" && pwd -P) || exit 2
XU=$(mktemp -d "$scratch/ask-selftest.XXXXXXXX") || exit 2
trap '[[ -d $XU && ! -L $XU ]] && rm -rf -- "$XU"' EXIT
X=$XU
if command -v cygpath > /dev/null; then
  X=$(cygpath -m "$XU") || exit 2
  X=$(PYTHONIOENCODING=utf-8 python -c 'from pathlib import Path; import sys; sys.stdout.write(Path(sys.argv[1]).resolve(strict=True).as_posix())' "$X") || exit 2
fi
unset REV_PROFILES REV_FALLBACK ASK_DIRS ASK_DIRS_FILE ASK_NOT ASK_FALLBACK_SEAT ROUTE_NOW ROUTE_CONF CC_SLOTS CX_SLOTS AG_SLOTS
pass=0; fail=0
is() { if [[ $1 == "$2" ]]; then pass=$((pass+1)); else fail=$((fail+1)); echo "FAIL $3: got '$1', want '$2'"; fi; }
has() { if grep -qE -- "$2" <<< "$1"; then pass=$((pass+1)); else fail=$((fail+1)); echo "FAIL $3: no /$2/ in: ${1:0:300}"; fi; }
mkdir -p "$X/bin" "$X/ws/_pkg/briefs" "$X/ws/_pkg/tools" "$X/ws/_pkg/plan" "$X/ws/cognia" "$X/slots" "$X/t" || exit 2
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
prof=; out=; w=; q=; stream=; roots=(); : > "$X/last.query"
while (( \$# )); do
  case \$1 in
    -p) prof=\$2; shift ;;
    --response-out) out=\$2; shift ;;
    -w) w=\$2; shift ;;
    --stream) stream=\$2; shift ;;
    --add-dir) roots+=("\$2"); shift ;;
    --query-file) q=\$2; cat "\$q" >> "$X/last.query"; shift ;;
  esac
  shift
done
echo "\$prof \$w" >> "$X/calls"
if [[ -e "$X/probe-dispatch" ]]; then
  printf '%s\n' "\${TMP-<unset>}" "\${TEMP-<unset>}" "\${TMPDIR-<unset>}" > "$X/env.\$prof"
  printf '%s\n' "\$stream" >> "$X/streams"
fi
if [[ -e "$X/probe-warning" ]]; then
  echo 'WARNING: the prompt names 2 absolute path(s) outside the workspace and --add-dir roots' >&2
fi
if [[ -e "$X/probe" ]]; then
  printf '%s\n' "\${roots[@]}" > "$X/roots.\$prof"
  if [[ -e "$X/probe-read" ]]; then
    wanted="$X/ws/_pkg/plan/input with space"
    for root in "\${roots[@]}"; do
      if [[ \$root == "\$wanted" ]]; then
        head -n 1 "\$root/note.txt" > "$X/read.\$prof" || exit 1
      fi
    done
  fi
  if [[ -e "$X/probe-pytest" ]]; then
    attempts=("\$w"/.ask-tmp.*)
    [[ \${#attempts[@]} == 1 && -d \${attempts[0]} ]] || exit 1
    attempt=\${attempts[0]}
    printf '%s\n' "\$attempt" > "$X/temp.\$prof"
    if [[ -s "$X/temp.cx.a" && \$prof != cx.a ]]; then
      IFS= read -r first < "$X/temp.cx.a"
      [[ ! -e \$first && \$attempt != "\$first" ]] || exit 1
    fi
    pytest_command=\$(grep -m 1 '^python -B -m pytest ' "\$q") || exit 1
    (
      cd -- "$X/ws/_pkg/plan/reviewed" || exit 1
      FAIL_TEST=\$([[ -e "$X/fail-test.\$prof" ]] && echo yes) EXPECTED_BASETEMP="\$attempt/pytest" \
        PYTEST_ADDOPTS= PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 bash -c "\$pytest_command -q test_sandbox.py::test_tmp_path"
    ) > "$X/pytest.\$prof" 2>&1 || exit 1
  fi
fi
[[ ! -e "$X/fail.\$prof" ]] || exit 75
[[ ! -e "$X/empty.\$prof" ]] || exit 0
{ [[ \$(head -n1 "\$q") != REVIEW* ]] || head -n1 "\$q"; printf 'VERDICT: approve  \nSCORE: 95/100\n'; } > "\$out"
END
chmod +x "$X/bin/peerhub" || exit 2
stub_bin="$(cygpath -u "$X" 2> /dev/null || echo "$X")/bin"
export PATH="$stub_bin:$PATH"
[[ $(command -v peerhub) == "$stub_bin/peerhub" ]] || exit 2
plan() { echo '{"v":"2.0","pool_cols":["ref","state","left_pct","pace_pp","action"],"pools":[["quota:cc:C-7D","ok",'$1',0,"use"],["quota:cx:X-7D","ok",'$2',0,"use"],["quota:ag:G-7D","ok",90,0,"use"]]}' > "$X/plan.json"; }
plan 90 90
export ASK_WORKSPACE=$X/ws ASK_BRIEFS=$X/ws/_pkg/briefs SLOT_ROOT=$X/slots SLOT_CONF=$X/t/lane.conf LANE_CONF=$X/t/lane.conf ROUTE_CONF=$X/t/lane.conf SLOT_POLL=1 ASK_SAY=1
B=$ASK_BRIEFS; echo "the task" > "$B/j.md"
O="$X/ws/_pkg/tmp/output with space"
doc() { bash "$X/t/ask_doc.sh" j "$O" "$@" 2>&1; }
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
# Give the slot code one reading before the deadline and subsequent readings at it.
# Starting Bash (or resolving read roots) can take longer than a short wall-clock hold.
real_date=$(command -v date); now=$("$real_date" +%s) || exit 2
echo $((now + 1)) > "$X/slots/ask-hold"
mkdir "$X/clock" || exit 2
cat > "$X/clock/date" <<END
#!/usr/bin/env bash
if [[ \$# == 1 && \$1 == +%s ]]; then
  if [[ -e "$X/clock/ticked" ]]; then echo "$((now + 1))"
  else : > "$X/clock/ticked"; echo "$now"; fi
elif [[ \$# == 1 && \$1 == +%H%M%S ]]; then echo 123456
else exec "$real_date" "\$@"; fi
END
chmod +x "$X/clock/date" || exit 2
clock_bin=$(cygpath -u "$X/clock" 2>/dev/null || printf '%s' "$X/clock")
route_now=$("$real_date" '+%Y-%m-%d %H:%M') || exit 2
o=$(PATH="$clock_bin:$PATH" ROUTE_NOW="$route_now" SLOT_POLL=0 doc cx.a)
has "$o" "^ASK_HOLD j: waits until" "the hold is said"; is "$(tail -n1 <<< "$o")" "j BY cx.a" "and ends by itself"
rm -- "$X/slots/ask-hold"

# Reuse one name in a single clock second, across families and within one family.
caller_tmp="$X/caller TMP"; caller_temp="$X/caller TEMP"; caller_tmpdir="$X/caller TMPDIR"
mkdir -p -- "$caller_tmp" "$caller_temp" "$caller_tmpdir" || exit 2
expected_temp=$(printf '%s\n' "$caller_tmp" "$caller_temp" "$caller_tmpdir")
touch "$X/probe-dispatch"
for prof in cc.a ag.a ag.a; do
  o=$(PATH="$clock_bin:$PATH" TMP="$caller_tmp" TEMP="$caller_temp" TMPDIR="$caller_tmpdir" doc "$prof")
  is "$o" "j BY $prof" "$prof dispatches with the caller's temp environment"
  is "$(head -n 3 "$X/env.$prof" 2>/dev/null)" "$expected_temp" "$prof hub inherits TMP, TEMP and TMPDIR unchanged"
done
is "$(sort -u "$X/streams" | grep -c .)" 3 'same-name asks in the same second use distinct streams'
rm -- "$X/probe-dispatch"

# Narrow, required grants are checked before slot admission or routing.
input="$X/ws/_pkg/plan/input with space"
reviewed="$X/ws/_pkg/plan/reviewed"
mkdir -p "$input" "$reviewed" "$X/outside" || exit 2
printf 'invented read\n' > "$input/note.txt"
printf '%s\n' "$input" "$input/../input with space" > "$X/read-roots.txt"
printf '%s\n' 'invented workspace rules' > "$X/ws/AGENTS.md"
printf '%s\n' 'invented external file' > "$X/outside/note.txt"
touch "$X/probe" "$X/probe-read"
for prof in cc.a cx.a ag.a; do
  o=$(ASK_DIRS_FILE="$X/read-roots.txt" doc "$prof")
  is "$o" "j BY $prof" "$prof can act on the named read"
  is "$(head -n 1 "$X/read.$prof" 2>/dev/null)" 'invented read' "$prof reads the named file with a space"
  is "$(grep -Fxc -- "$input" "$X/roots.$prof")" 1 "$prof receives one canonical grant for the named input"
  for d in "$X/ws/cognia" "$B" "$X/ws/_pkg/tools" "$X/ws/_pkg/plan"; do
    is "$(grep -Fxc -- "$d" "$X/roots.$prof")" 1 "$prof receives each default root once"
  done
  is "$(grep -Fxc -- "$input" "$X/last.query")" 1 "$prof sees the effective additional root in the query"
done
mkdir -p "$X/ws/_pkg/tmp/readable" || exit 2
o=$(ASK_DIRS="$X/ws/_pkg/tmp/readable" doc ag.a)
is "$o" 'j BY ag.a' 'the legacy list still grants a narrow read root'
is "$(grep -Fxc -- "$X/ws/_pkg/tmp/readable" "$X/roots.ag.a")" 1 'the legacy root reaches the shared dispatch manifest'
n=$(wc -l < "$X/peerhub.calls")
rc=0; ASK_DIRS="$X/ws/_pkg/tmp" bash "$X/t/ask_doc.sh" j "$O" > "$X/stdout" 2> "$X/stderr" || rc=$?
is "$rc" 2 "an output ancestor fails with exit 2"
is "$(wc -l < "$X/peerhub.calls")" "$n" "an output ancestor stops before even a routing call"
is "$(head -n 1 "$X/stdout")" '' "an output ancestor sends its error to stderr"
is "$(grep -Fc -- "$X/ws/_pkg/tmp/readable" "$X/stderr")" 1 "the error names an eligible sibling to pass"
for d in "$X/outside" "$X/ws/_pkg/plan/missing" "$X/ws"; do
  rc=0; o=$(ASK_DIRS="$d" doc ag.a cx.a) || rc=$?
  is "$rc" 2 "an outside, missing or broad required root fails before dispatch"
  has "$o" 'ERROR ask_doc.sh' "the refused required root has a diagnostic"
  is "$(wc -l < "$X/peerhub.calls")" "$n" "the refused root starts neither an ask nor fallback"
  n=$(wc -l < "$X/peerhub.calls")
done
if python - "$X/outside" "$X/ws/_pkg/plan/escape" <<'PY'
import os
import sys

target, link = sys.argv[1:]
try:
    if os.name == "nt":
        import _winapi

        _winapi.CreateJunction(os.path.normpath(target), os.path.normpath(link))
    else:
        os.symlink(target, link, target_is_directory=True)
except (AttributeError, ImportError, OSError):
    sys.exit(1)
PY
then
  rc=0; o=$(ASK_DIRS="$X/ws/_pkg/plan/escape" doc ag.a cx.a) || rc=$?
  is "$rc" 2 'a link or junction that escapes the approved roots is refused'
  has "$o" 'ERROR ask_doc.sh' 'the escaping required root has a diagnostic'
  is "$(wc -l < "$X/peerhub.calls")" "$n" 'the escaping root cannot reach dispatch'
  python -c 'import os, sys; p = sys.argv[1]; os.rmdir(p) if os.name == "nt" else os.unlink(p)' "$X/ws/_pkg/plan/escape" || exit 2
else
  echo 'SKIP escaping root: this host could not create the invented link or junction'
fi
touch "$X/probe-warning"
printf 'A workspace file: `%s`. Shell text: `%s%s`.\n' "$X/ws/AGENTS.md" C: '/invented/name-$$' > "$B/j.md"
o=$(doc ag.a); has "$o" '^j BY ag.a$' 'a brief with a workspace-root file and shell text still runs'
is "$(grep -Fc 'outside the workspace' <<< "$o$(tail -n 12 "$B/j.ag.a.log")")" 0 'the workspace-root file and shell expansion cause no outside-path warning'
printf 'An outside mention: `%s`.\n' "$X/outside/note.txt" >> "$B/j.md"
o=$(doc ag.a); has "$o$(tail -n 12 "$B/j.ag.a.log")" '1 absolute path.*outside the workspace' 'a genuine outside mention still warns once'
is "$(grep -Fc 'outside the workspace' <<< "$o$(tail -n 12 "$B/j.ag.a.log")")" 1 'the manifest supplies the only path advisory'
is "$(grep -Fxc -- "$X/outside" "$X/roots.ag.a")" 0 "an outside mention does not grant access"
rm -- "$X/probe-warning"
echo 'the task' > "$B/j.md"

cat > "$reviewed/test_sandbox.py" <<'PY'
import os
from pathlib import Path

def test_tmp_path(tmp_path, request):
    configured = request.config.getoption("basetemp")
    assert configured is not None
    basetemp = Path(configured)
    expected = Path(os.environ.get("EXPECTED_BASETEMP", str(basetemp)))
    assert basetemp.is_absolute()
    assert basetemp.resolve() == expected.resolve() == tmp_path.parent
    (tmp_path / "invented.txt").write_text("scratch", encoding="utf-8")
    assert os.environ["FAIL_TEST"] != "yes"
PY
touch "$X/probe-pytest"
o=$(doc cx.a)
is "$o" 'j BY cx.a' 'pytest tmp_path works in a spawned attempt with absolute paths'
has "$(tail -n 3 "$X/pytest.cx.a" 2>/dev/null)" '1 passed' 'pytest ran the tmp_path test'
first=$(head -n 1 "$X/temp.cx.a"); [[ -n $first && ! -e $first ]]; is "$?" 0 'a successful attempt removes its scratch child'
touch "$X/fail-test.cx.a"
o=$(doc cx.a cx.b)
has "$o" '^ASK_FALLBACK j: cx.a failed .* -> cx.b$' 'a pytest failure starts fallback'
is "$(tail -n 1 <<< "$o")" 'j BY cx.b' 'fallback uses clean scratch and passes'
has "$(tail -n 3 "$X/pytest.cx.a" 2>/dev/null)" '1 failed' 'the first attempt reached the intended assertion'
has "$(tail -n 3 "$X/pytest.cx.b" 2>/dev/null)" '1 passed' 'fallback ran pytest independently'
first=$(head -n 1 "$X/temp.cx.a"); second=$(head -n 1 "$X/temp.cx.b")
[[ -n $first && -n $second && $first != "$second" && ! -e $first && ! -e $second ]]
is "$?" 0 'failure and fallback attempts have distinct children and both are gone'
is "$(find "$reviewed" -mindepth 1 -maxdepth 1 -printf '%f\n')" test_sandbox.py 'no path is left in the reviewed folder'
rm -f -- "$X/probe" "$X/probe-pytest" "$X/probe-read" "$X/fail-test.cx.a"

# The repository target is already writable and uses pytest's default only for Windows cx.
o=$(O="$X/ws/cognia" doc cx.a)
is "$o" 'j BY cx.a' 'cx can target the repository'
pytest_command=$(grep -m 1 '^python -B -m pytest ' "$X/last.query")
if python -B -c 'import os; raise SystemExit(os.name != "nt")'; then
  is "$pytest_command" 'python -B -m pytest -p no:cacheprovider' 'Windows cx Cognia command uses the default basetemp'
  has "$(cat "$X/last.query")" 'PermissionError.*[.]pytest_cache/' 'the repository command describes the fixture fallback'
else
  has "$pytest_command" '^python -B -m pytest -p no:cacheprovider --basetemp ".*/pytest"$' 'non-Windows cx uses explicit scratch'
fi
o=$(O="$X/ws/cognia" doc cc.a)
is "$o" 'j BY cc.a' 'cc can target the repository'
has "$(grep -m 1 '^python -B -m pytest ' "$X/last.query")" '^python -B -m pytest -p no:cacheprovider --basetemp ".*/pytest"$' 'cc uses explicit scratch in the repository'

# lane_review.sh with stubs for the lane state and the Git read operations.
W=$X/lane; mkdir -p "$W/ops" || exit 2; echo a > "$W/ops/a.txt"
cat > "$X/bin/git" <<END
#!/usr/bin/env bash
[[ \$# == 4 && \$1 == -C && \$2 == "$W" ]] || exit 2
case \$3:\$4 in
  rev-parse:HEAD) printf '%s\n' '1234567890123456789012345678901234567890' ;;
  archive:HEAD|archive:1234567890123456789012345678901234567890) tar -c -C "$W" ops ;;
  *) exit 2 ;;
esac
END
chmod +x "$X/bin/git" || exit 2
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
