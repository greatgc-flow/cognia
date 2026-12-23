#!/usr/bin/env bash
# lane_resume.sh suffix WP testpaths "msg": lane_run.sh from the red run (worktree and phase 1 exist). One script, so a change to the flow reaches both.
LANE_RESUME=1 exec bash "$(dirname -- "$0")/lane_run.sh" "$@"
