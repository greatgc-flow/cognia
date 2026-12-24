#!/usr/bin/env bash
# multiwait.sh SEENFILE LOG... : exit when any LOG gains a new terminal line (REVIEW_DONE, *_FAIL, BLOCKED, Dev changed, CHAIN_STOPPED); prints it. Override the terminal regex with env MW_RE (2026-12-21 default also matches *_DONE, MERGE_START, ask BY/FAIL, NOT_APPROVED). Keys include the line number, so a repeated marker line (e.g. a rerun chain DONE) fires again.
seen=$1; shift; touch "$seen"; re=${MW_RE:-'_REVIEW_DONE|QUEUE_DONE|PAR_RECON3_DONE|WT_REMOVED [a-z]|negative review|VERDICT:? approve|WT_REMOVED|MERGE_CONFLICT|NOT_ON_DEV|Brief failed|_FAIL|BLOCKED|Dev changed|STOPPED|D10_ROUND_DONE|MERGED_PUSHED|_DONE|MERGE_START| BY |NOT_APPROVED|FAIL'}
# A new SEENFILE (empty) is seeded with the lines already present, so only events after the start fire.
[[ -s $seen ]] || for f in "$@"; do [[ -f $f ]] && grep -anE "$re" "$f" | sed "s|^|$(basename "$f"): |" >> "$seen"; done
while :; do
  for f in "$@"; do
    [[ -f $f ]] || continue
    while IFS= read -r l; do k="$(basename "$f"): $l"; grep -qxF "$k" "$seen" || { echo "$k" >> "$seen"; echo "$k"; hit=1; }; done < <(grep -anE "$re" "$f")
  done
  [[ -n ${hit:-} ]] && exit 0; sleep 60
done
