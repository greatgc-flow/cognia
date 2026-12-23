#!/usr/bin/env bash
# gate_terms.sh SUFFIX TERMS: fail if an added line of the lane diff (against dev) matches a regular expression in TERMS, or if TERMS is missing or empty.
# Prints counts and file names only, never the private terms.
R=D:/Engram2/workspace/cognia; W=$R/.worktrees/$1; TF=$2
[[ -s $TF ]] || { echo "GATE_TERMS_FAIL $1 no terms file"; exit 1; }
grep -q '^[[:space:]]*$' "$TF" && { echo "GATE_TERMS_FAIL $1 blank line in terms file"; exit 1; }
d=$(git -C "$W" diff --unified=0 dev...HEAD) || { echo "GATE_TERMS_FAIL $1 no diff"; exit 1; }
[[ -n $d ]] || { echo "GATE_TERMS_FAIL $1 empty diff"; exit 1; }
# Added lines and file headers (a private path in a file name counts too).
hits=$(grep -aE '^\+' <<< "$d" | grep -aEc -f "$TF")
((hits == 0)) && { echo "GATE_TERMS_OK $1"; exit 0; }
echo "GATE_TERMS_FAIL $1 hits=$hits"; exit 1
