# peerhub diagnostics and live probes

## Inventory (read-only, no quota cost)
- `peerhub profile list` — all profiles with model/effort, ask counts, use-for notes.
- `peerhub peer list` — registered peers.
- `peerhub diag --plan --all` — full quota picture including n/a pools, live load, and reset times.
- `peerhub diag readiness` — cached per-profile readiness (READY / UNVERIFIED / UNKNOWN); never probes, so it is NOT a live test.
- `peerhub profile check` — profile bindings, CLI version drift warnings, measurement age.

## Live probe (ping) recipe
There is no dedicated ping command; a live measurement is a minimal ask:

    peerhub ask cx "Reply with exactly: PONG" --fresh --stream peer:cx:pingtest \
      --class lookup -p cx.standard --probe-quota \
      -w <small-git-free-scratch-dir> --final-only --timeout-seconds 60

- `--probe-quota` bypasses the cached quota gate — use only when the owner explicitly asks for a live measurement.
- `-w` must be a small git-free scratch dir (SKILL.md Step 2 pitfall); never `--writable`.
- Use the cheapest profile for the peer; at most one probe per profile.
- Success check: JSON with `"response":"PONG"` and `"status":"delivered"`; keep the record id for the report.

## Batch probes (all profiles)
Run a sequential loop as a background terminal job, appending one line per profile so partial progress survives a long run:

    for p in <profiles from profile list>; do peer="${p%%.*}";
      r=$(peerhub ask "$peer" "Reply with exactly: PONG" --fresh \
        --stream "peer:${peer}:pingtest-$RANDOM" --class lookup -p "$p" --probe-quota \
        -w <scratch-dir> --final-only --timeout-seconds 60 2>&1 | tr '\n' ' ');
      echo "$p | $r" >> results.txt; done

Report from the results file; expect host-resource warnings to slow each probe.

- The `-w` scratch dir must be a native Windows path and must exist (`mkdir -p` it first). An MSYS path (`$TMPDIR`, `/tmp/...`) makes EVERY profile fail with `ask_delivery_failed: workspace is not a directory` before any peer is reached — fix the path and rerun the whole batch, don't debug individual profiles.

- Stateless peers (ca, ga, oa): ONE ask per stream. Reusing a stream for a second ask fails with `request_rejected: <peer> is stateless; use a new stream`. Give every ask a unique stream ID (and request-id), even for the same peer/profile.

## Known peer blockers (verify with `peerhub diag permissions`)
- ag: read-only asks need a saved tool-denial PASS for the exact agy executable PATH finds. Check order with `Get-Command agy -All`; fix by putting the probed agy first on PATH or re-probing it (`python -m tools.cli_option_probe --live --only ag.read_only_tools` from the peerhub source checkout). Workspace must also be under agy trustedWorkspaces or the file reader cannot open files.
- ca: needs the `ant` CLI installed and signed in, else `ask_launch_failed: ant executable not found`.
- ga / oa: need `GEMINI_API_KEY` / `OPENAI_API_KEY` in peerhub's environment, else `ask_delivery_failed: set ..._API_KEY`.
- These are setup changes, not probe-loop bugs: report them to the owner and do not install keys/CLIs without approval.

## Host-resource and failure behavior
- Under RAM below minimum or CPU above ~80%, an ask prints a warning and waits up to 120s before starting — expected under load, not a failure; run batches in the background.
- `failed_not_started` + `ask_delivery_failed` is a pre-spawn failure: fix the binding (usually the workspace) and retry; never blind-loop retries.
- "stale pool reading" warnings mean quota evidence is old; `peerhub observation refresh --peers <peer>` updates it, but a probe can still succeed.
