# Wave 1237 — DESIGN

Marks: **[C]** code fact at cognia `dev` d673f5c, **[A]** assumption the lane confirms in its red step, **[M]** measured by the lead. No code is written here; signatures are the contract between lanes. Lane numbers are PLAN's: L1 QSTART, L2 REASONS, L3 CAPTRUTH, L4 ORIGIN, L5 STARTMSG, L6 REMOVE, L7 BUSYMSG.

## 0. Shape of the change
One mapping from cause to message (`ingest.REASONS`), one place for each fact, no new dependency, no new config format, no file split, no new error code (CKS or lab), no new table, no new job mechanism. Deleted: the `_status` literals, all four copies of "No evidence facade is configured." (`cli/evidence.py:113,121,143,177`), the `INTERNAL` mapping of `NamespaceBusy`. New test dir `tests/kb_user/` (user-level tests through `main([...])`). Every message is asserted by `==` with its template (lead decision 6).

## 1. H1 — setup that works (R1–R4)

**Template** (L1, `service.example.toml`): `namespace = "local"`; `service_root` comment: "must equal `--data-root` (default `%USERPROFILE%\.cognia`) or `COGNIA_HOME`; use `/` in paths, e.g. `C:/Users/you/.cognia`"; `import_roots` comment: "the folder needs a small file `.cognia-root` (any text, 1–4096 bytes); create it yourself". The block stays commented (`# [[evidence]]` then `# ` lines) [C], so `test_policy_config.py:339-342` stays green.

**Unconfigured** (L5, `cli/evidence.py`). One module constant and one helper replace all four copies:
```python
UNCONFIGURED = ("Knowledge base not set up for data root {root}. Create {config} (copy service.example.toml; "
                "keep the name service.toml), uncomment [[evidence]], make service_root equal this data root "
                "or pass --data-root, or set COGNIA_SERVICE_CONFIG to use another file.{problem} "
                "Waiting or retrying will not help until this is set up.")
def _unconfigured(request_id: str, root: Path, problem: str | None = None) -> dict:
    return _failure(request_id, "UNAVAILABLE", UNCONFIGURED.format(
        root=_tail(str(root)), config=_tail(_config_text()),
        problem=f" Problem: {problem}." if problem else ""), retryable=True)
```
- **`retryable=True` is required, not chosen.** `Error.allOf` (`cognia/contracts/cks/v1/common.schema.json:220-225`, inside `Error` 206-251) makes `retryable` `const true` for `UNAVAILABLE`; `operations.json:89-91` lists `UNAVAILABLE` as retryable [C]. A `False` envelope fails `cks.validate("envelope.result", …)` in `_dispatch` (190, 194) or `validate_result` (204), and `run` (208-222) then prints `PERMANENT_FAILURE` (213-216) instead of the message. Lead decision 1 keeps `UNAVAILABLE`/true; the last sentence of the template tells a person that waiting does not help. Schema and pinned tests are unchanged.
- `{config}` = `policy_config.service_config_path()` (`policy_config.py:77-83` [C]); when None (no override, no `LOCALAPPDATA`) the text is `a service.toml (no location: set COGNIA_SERVICE_CONFIG)`. `{root}` = `Path(args.data_root)`. `{problem}` is empty or ` Problem: <CODE>: <field path or rule>.` (codes and field paths only, DESIGN Broken config).
- **Size bound.** Fixed text ≤300 characters (296 by count); `problem` ≤120 (longest: `INVALID_CONFIG_SYNTAX: Invalid service TOML` or `a data path lies inside a service_root or import root`, both <60, plus prefix); each path through `_tail(s, 700)` (longer paths keep their last 697 characters after `...`; Windows long paths can reach 32,767). Total ≤300 + 120 + 2·700 = 1,820 ≤ 2,048 = `Error.safe_message` maxLength [C]. Constant in the input sizes once the cap applies.
- Call sites: `_UnconfiguredFacade.init` (111-114) and `.dispatch` (119-122) — the class gets `__init__(self, root, problem=None)`; `_reindex` `pending is None` (142-144) and `after is None` (176-178) call `_unconfigured(request_id, Path(args.data_root))`. `_UnconfiguredFacade.unpublish` (L6) calls it too. `facade.py` is not on this path (the CLI builds the envelope, `cli/evidence.py:104-107` [C]).
- **Tests (L5).** `test_unconfigured_kb_says_what_to_do`: `r["error"]["safe_message"] == UNCONFIGURED.format(root=str(data_root), config=str(expected_config), problem="")` with `expected_config` from the test's own `COGNIA_SERVICE_CONFIG`. `test_unconfigured_envelope_validates[init|search|reindex]`: runs `main(["kb", …])`, parses stdout, asserts stderr is empty, the exact text, `cks.validate("envelope.result", r)` and, for `search`, `cks.validate_result("search", r)`; **control**: `bad = deepcopy(r); bad["error"]["retryable"] = False` → `pytest.raises(cks.ContractViolation)`. Red on dev: `from cognia.cli.evidence import UNCONFIGURED` raises `ImportError` (the constant does not exist); the schema part is a guard that is green on dev, and its control shows it would catch a `False`.

**Broken config — kb commands** (L5). The pinned shape (`test_evidence_config.py:72-100`: exit 1, empty stderr, `UNAVAILABLE` JSON) is kept; only `problem` is filled:
- `evidence_config._entry` (105-130) raises `PolicyConfigError(code, "evidence." + field)` instead of bare `ValueError`: `UNKNOWN_CONFIG_KEY`, `INVALID_CONFIG_TYPE`, `OUT_OF_RANGE` (`policy_epoch < 1`). `PolicyConfigError` is a `ValueError` [C], so `provision`'s catch still returns None → `load`, `provision`, `wiring.load_evidence_config` and `cli/product.py:124` behave as today.
- New `evidence_config.diagnose(data_root: Path) -> str | None`: read-only; `read_service_document(service_config_path())`; on `PolicyConfigError` returns `str(exc)`; else the first `_entry` failure (`cks.validate` failures wrapped as `INVALID_CONFIG_TYPE`); else the two other `provision` refusals (159-160): `two [[evidence]] entries share one service_root` / `a data path lies inside a service_root or import root`; else `no [[evidence]] entry has service_root = this data root`; else None. Cost: one TOML read of the service file, O(entries).
- `cli/evidence.open_evidence(root)` (125-129): `except PolicyConfigError as exc: return _UnconfiguredFacade(root, str(exc))`; else `facade or _UnconfiguredFacade(root, evidence_config.diagnose(root))`.
- Hand-walk `test_evidence_config.py:72-100` `malformed`: `load` → None → `diagnose` → `INVALID_CONFIG_SYNTAX: Invalid service TOML` → `_unconfigured` → stdout `UNAVAILABLE` JSON, stderr empty, exit 1 → green unedited.

**Broken config — lab commands** (L5, `cli/main.py` `main()`, outside WEBRO's 93-101). Add `except PolicyConfigError as exc:` after `except (LabError, NotFound)` (237-244) and before `except Exception` (245-247): prints exactly `error {exc.code}: service.toml ({path}): {message}\n  -> {action}\n` where `message = str(exc).removeprefix(exc.code + ": ")` [C: `policy_config.py:12-15`], action = `Fix that entry; see service.example.toml next to the program.`, and for `INVALID_CONFIG_SYNTAX` action = `Fix the TOML syntax; in Windows paths use / or doubled \\.` Exit 1. `test_service_toml_typo_is_named` asserts stderr `==` that two-line text.

**Marker** (L2). In `qualify_import_root` the marker step is split out of the generic catch: `except FileNotFoundError: raise Refused("ROOT_UNMARKED", root_id=root_id) from None`; empty or >4096 bytes → same `Refused`. `Refused` is a `NotFound` → `LookupError`, so the `except (OSError, RuntimeError, ValueError)` at `ingest.py:108` does not swallow it [C]. A marker that is a link or has `st_nlink != 1` keeps the generic `NotFound`. Capture never creates the file.

## 2. H2 — non-UTF-8 files: warn, do not guess (R5, L3)
In `_capture`, after `evidence = prepare(ctx, source, store)` (`application/evidence.py:279`): `_unsearchable(batch) -> (N, M, B)`: `M = len(primary)`, `N` = spans with `disposition != "text"`, `B` = their byte lengths [A: pending spans carry byte offsets; the red test pins B]. If `N > 0`: warning `LINES_NOT_SEARCHABLE` with `safe_message = f"{N} of {M} lines ({B} bytes) are not valid UTF-8 and are not searchable; save the file as UTF-8."` (≤512: the numbers are ≤7 digits for a 1 MiB file, text ≤110 characters), status stays `ACCEPTED`. `_status` re-derives (N, M, B) with `config.parse(raw)` on the stored raw: O(bytes), ≤1 MiB (`_MAX_CAPTURE_BYTES`) per status call.

## 3. One cause → message mapping (R4, R10–R13, R19; L2)
New in `application/ingest.py`:
```python
class Refused(NotFound):          # every `except NotFound` / `pytest.raises(NotFound)` still holds
    def __init__(self, reason: str, **facts: int | str): ...   # ints and curated names only

REASONS: dict[str, tuple[str, str]] = {   # reason -> (CKS error code, template)
  "ROOT_UNMARKED":  ("NOT_FOUND",        "Import root '{root_id}' has no usable .cognia-root file. Create a small text file with that name in the folder, then retry."),
  "PATH_ABSOLUTE":  ("INVALID_REQUEST",  "Give the path relative to the import root (for example 회의 자료/notes.txt), not a full path."),
  "PATH_UNSAFE":    ("INVALID_REQUEST",  "This path is refused ({rule}). Use plain folder and file names under the import root."),
  "FILE_MISSING":   ("NOT_FOUND",        "No file at that path under import root '{root_id}'. Check spelling and folders."),
  "FILE_NOT_PLAIN": ("INVALID_REQUEST",  "That path is a link, junction or folder, not a plain file. Point at the file itself."),
  "TOO_LARGE":      ("BUDGET_EXHAUSTED", "File is {size:,} bytes; the limit is {limit:,} bytes (1 MiB). Split the file."),
  "KEY_REUSED":     ("CONFLICT",         "This --idempotency-key was already used for different content. Use a new --idempotency-key."),
  "JOB_WAITING":    ("CONFLICT",         "A capture job for that file is still waiting ({job_id}). Run `kb job status {job_id}` until it shows SUCCEEDED, then remove."),
  "NOT_PUBLISHED":  ("NOT_FOUND",        "That path has no published source."),
}
def explain(exc: Refused) -> tuple[str, str]:   # (code, REASONS[reason][1].format(**facts)), ≤2048
```
`JOB_WAITING` and `NOT_PUBLISHED` are defined by L2 and raised only by L6; `KEY_REUSED` is used by the facade only.

**Exact-text tests (R12).** `tests/application/test_ingest_reasons.py::test_each_refusal_has_its_reason[<key>]` has one case per key with its own facts and asserts `error["code"] == REASONS[key][0]` and `error["safe_message"] == REASONS[key][1].format(**facts)` (for `JOB_WAITING` and `NOT_PUBLISHED`, `explain(Refused(key, **facts))` is asserted directly, since L6 raises them). `::test_every_reason_has_a_case` asserts `set(CASES) == set(REASONS)`; **control**: adding a row to `REASONS` without a case fails it. Worked R13 value: `REASONS["TOO_LARGE"][1].format(size=1_600_001, limit=1_048_576) == "File is 1,600,001 bytes; the limit is 1,048,576 bytes (1 MiB). Split the file."`.

**Facade** (`application/facade.py`, L2). Today [C]: module function `_failure(request: dict, code: str)` (86) builds `safe_message` from the code (99); `Facade.execute` catches `NotFound` (145), `PermissionError` (147), `IdempotencyConflict` (149), `TimeoutError` (151), `ValueError` (154), `_Rejection` (157). Change: `_failure(request, code, text=None)`; new `except Refused as exc: return _failure(request, *explain(exc))` **before** line 145; `except IdempotencyConflict` → `_failure(request, "CONFLICT", REASONS["KEY_REUSED"][1])`.

**Raise points** (all in `ingest.py`): `_spell(p)` at the top of `capture_registered_file` (`\` → `/`, strip leading `./`, `PureWindowsPath(s).anchor != ""` → `PATH_ABSOLUTE`); `_check_source` refusals at 71-79 → `PATH_UNSAFE(rule)`; state-name checks (63-67, 78-79, 88-89) keep `NotFound("Source not found.")` (`test_ingest.py:177`); 130-133 `FileNotFoundError` → `FILE_MISSING`; non-regular final path (only the call at line 85) → `FILE_NOT_PLAIN`; size (135-137) on the refusal path only: one `stat` → `TOO_LARGE`. `_check_component`/`_check_source` signatures stay (mocked at `test_evidence.py:284-285`).

## 4. M1 — status from stored facts (R6, L3; removal case L6)
`_status` (406-430) keeps its outbox/source_version/capture_receipt lookup [C], adds a `COUNT(*)` of the job's `SOURCE_CAPTURED` rows (indexed by `job_id UNIQUE`, `storage/capture.py:75-84`: O(log rows)), and pins the evidence view itself instead of `context["snapshot"]`:
```python
publisher = self._publisher("status")
generation = publisher.current(ctx, view="evidence")
published = None
if generation is not None:
    pinned_ctx = replace(ctx, snapshot=generation)
    try:
        with publisher.pin(pinned_ctx, generation, view="evidence") as token:
            published = publisher.published_in(pinned_ctx, token, source)
            if published is None:                               # L6 adds this line
                removed = publisher.removed_in(pinned_ctx, token, source)
    except NotFound:            # pointer moved between current() and pin(): report "not yet"
        published = None
```
- `Publisher.published_in(ctx, token, source) -> int | None` (L3, `storage/publish.py`, next to `pin` 829): `_pinned` (839-854) gives the artifacts; if one has the same `id` and `revision >= source["revision"]`, return the `event_id` of the pinned generation (one PK read of `evidence_generation`, O(log G)); else None. Manifest parse O(S + R) for S carried sources and R removal entries.
- `Publisher.removed_in(ctx, token, source) -> int | None` (L6, same file): `_removed(conn, ns, pin.generation)` (one PK read, §5) → if `removed[source["id"]]["source"]["revision"] >= source["revision"]` return its `published_order`, else None. This replaces round 2's scan of all generations (O(G·S)).
- published: `SUCCEEDED`, `committed_revision` = `published`, `searchable_snapshot` = `generation`. Removed: `SUCCEEDED`, `committed_revision` = `published_order`, `searchable_snapshot` None (the job did publish; the source was later removed). Neither: `PROJECTING`, both None, `PROJECTION_PENDING`. R5 warning when N>0.
- Counts: `total` = rows; `succeeded` = rows whose source is published or removed; `pending = total − succeeded`; `failed = cancelled = 0` [A: lane re-reads the outbox columns].

## 5. M2 — remove, waiting job, re-add, stale mark (R7–R10, R20; L6)

**Command.** `cognia kb remove --root-id R --relative-path P` (`_spell` applied). Not a CKS operation (same pattern as REINDEX's `legacy_paths`): `LocalEvidence.unpublish(root_id, relative_path) -> dict`; `_UnconfiguredFacade.unpublish → _unconfigured(...)`. Success prints `{"removed": true, "generation": g, "source_ref": {...}}`, exit 0. `cli/evidence._remove` catches `Refused` → `_failure(request_id, *explain(exc))`; a lost race (§ below) → `_failure(request_id, "UNAVAILABLE", "Remove could not finish. Run it again.", retryable=True)` — the REINDEX wording pattern at `cli/evidence.py:140,174`.

**`LocalEvidence.unpublish` (application/evidence.py).** Runs entirely inside `open_namespace(...)` (as `_capture`, 245-246), so a concurrent capture or second process gets `NamespaceBusy`:
1. Source row by origin through the `source` UNIQUE key (`storage/capture.py:40-49`): missing → `Refused("NOT_PUBLISHED")`.
2. Newest outbox row: `SELECT job_id, source_revision FROM outbox WHERE event_type='SOURCE_CAPTURED' AND source_id=? ORDER BY source_revision DESC LIMIT 1` — served by `UNIQUE(event_type, source_id, source_revision)` (capture.py:75-84), O(log rows). `latest = {**source_ref, "revision": source_revision}`.
3. Pin current evidence (as §4): `published_in(latest)` not None → go to 4. `removed_in(latest)` not None → `Refused("NOT_PUBLISHED")` (second `remove`, R7). Else → `Refused("JOB_WAITING", job_id=job_id)` (R10: the newest capture is not published yet). Cost: two PK reads and one manifest parse, O(S + R).
4. Build the lease store and `EvidenceWorkflow` exactly as `_capture` (256-267) and call `workflow.unpublish_source(ctx, latest, publisher=publisher)`. Result `swapped` → success; `reason == "current"` → success (idempotent rerun); `"lease"`, `"epoch"`, `"cas"` → retryable `UNAVAILABLE` above.

**`EvidenceWorkflow.unpublish_source(ctx, source, *, publisher) -> PublishResult`** (`ingest.py`, next to `publish_capture` 389): builds the same `claim` closure as lines 394-397 (`ExecutionIdentity(ns, "publish", target, revision=revision, input_digest=digest)` via `_claim` 299-312) and calls the publisher. No new lease kind.

**`Publisher.unpublish_source(self, ctx: AuthorityContext, source: RefV1, *, claim: Callable[[str, int, str], Lease]) -> PublishResult`** (`storage/publish.py`, after `publish_capture` 609-656). Steps:
1. `root = self._root(ctx, writer=True)`; `source["namespace"] != ctx.namespace`, `kind != "source_version"`, or `not self._allowed(ctx, (source,))` → `NotFound` (same guard as 618-622).
2. `expected = self.current(ctx, view="evidence")`; None → `NotFound`.
3. With `_connect(root / _STATE, create=False)`: `parent = snapshot(conn, ns, expected, evidence_view=True)`; find `(key, artifact)` with `artifact["source"]["id"] == source["id"]` and `revision == source["revision"]`; none → `NotFound`. `published_order` = `event_id` of row `key` (one PK read); `parent_removed = _removed(conn, ns, expected)`.
4. `digest = sha256(_json(("SOURCE_REMOVED", expected, source, _LEXICAL_INDEX_VERSION)).encode()).hexdigest()`. `expected == digest` → `PublishResult(digest, reason="current")`. `self._published(root, ns, request)` → `reason="published"` (same order as 650-653).
5. `order = _active(conn, ns, evidence_view=True)[1]` (454-459: the current generation's `event_id`).
6. `request = _Publication(digest, order, f"remove-{source['id']}-{source['revision']}", digest, evidence_view=True)`.
7. `lease = claim(request.target, order, digest)`; `_matches_event_lease(ctx, request, lease, "publish")` false → `reason="lease"`; `ctx.policy_epoch != self._epoch()` → `reason="epoch"` (the checks of `_publish` 724-727).
8. `carried = self._carry(root, ctx, request, expected, source)` — **unchanged**: its same-id `continue` (767) drops the source; its "superseded" return (765-766) refuses if a newer revision is current. Returns a `PublishResult` → return it.
9. `payload = _json({"removed": {**parent_removed, source["id"]: {"source": source, "published_order": published_order, "removed_by": digest}}, "carried": carried})`. `removed_by` is this removal generation's id; it differs for every removal because the digest covers `expected` (step 4), and it is known before `_swap`, so no value has to be read back after the commit.
10. `swapped = self._swap(root, ctx, request, (source,), payload, expected, lease)` → `PublishResult(digest, swapped=swapped, reason="" if swapped else "cas")`. `_swap` (793-826) gives everything else as it is: lease fence (`_fenced_writer` 777-791 yields None on rejection → False), visibility guard, `BEGIN IMMEDIATE`, pointer `== expected` CAS, `_allowed`, `MAX(event_id)+1` order (809-812), INSERT generation, upsert pointer. No staging directory is written; nothing new on disk beyond one `evidence_generation` row.

**Crash points and races.** (a) Crash before `_swap` commits: nothing written; a rerun computes the same digest (same `expected`, same source) and repeats. (b) Crash after commit, before the CLI prints: the pointer is `digest`; a rerun reaches step 3 with `removed_in` set → `NOT_PUBLISHED`, or, if called again through the workflow, step 4 returns `"current"`. (c) Lease lost or epoch changed: `reason="lease"`/`"epoch"`, nothing written, retryable. (d) Another publisher moved the pointer between step 2 and `_swap`: CAS fails → `"cas"`, nothing written, retryable; the rerun recomputes `expected`. (e) A capture of the same source: impossible during removal because both run under `open_namespace`; a capture that committed before removal and is unpublished makes step 3 refuse with `JOB_WAITING`. (f) A publish of that capture still waiting in the outbox later (from another process after the namespace claim is released): it carries `removed` forward and, if its revision is greater than the removed one, the source is published again — the user captured a newer file, which is the intended result; if equal, see Re-add.

**The `removed` map (internal manifest key, not a contract).** Shape `{source_id: {"source": RefV1, "published_order": int, "removed_by": str}}`. Writers: `unpublish_source` (step 9) and `_publish` (720-752): after `_carry`, `removed = _removed(...)` of `expected`, minus `source["id"]`; payload `_json({**manifest, "carried": carried} | ({"removed": removed} if removed else {}))` — **the key is omitted when empty, so every manifest written today keeps its exact bytes and digest**. `_publish` also returns `reason="superseded"` when `removed[source["id"]]["source"]["revision"] > source["revision"]`. Helper `_removed(conn, namespace, generation) -> dict` = `json.loads(manifest).get("removed", {})` of one PK row (missing row → `{}`). Size: ≈200 bytes per entry; the map holds only sources removed and not re-added, so it grows by 200·R bytes for R such sources and shrinks on re-add; each manifest parse is O(S + R).

**Readers.** A removal generation's top level has no own artifact. `generation.snapshot` (24-39) and `Publisher._pinned` (839-854) pop `"carried"` **and** `"removed"`, and set `artifacts[generation] = current` **only if `"source" in current`**. `read_pinned` (934) uses `artifacts.get(pin.generation)` and returns None when absent (today: `KeyError`). `search_pinned` (866, 888) and `legacy_sources` (905) iterate `artifacts` and need no edit. Callers checked: `snapshot` has one caller (`publish.py:760`); `_snapshot_manifest` has one (`publish.py:845`). Existing manifests always have `"source"`, so tests at `test_publish.py:454,613,745,1077-1097,1285-1292,1406`, `test_generation.py:185-188`, `test_ingest.py:630,1443-1444`, `test_evidence.py:474` see no change.

**Re-add (R20).** Same bytes after removal: `plan_capture` gives `new_revision=False` (`capture.py:306`), no outbox row is appended (`ingest.py:172`), the idempotency key is new, so `capture_registered_file` returns the **existing** `job_id` `capture-{id}-{rev}` (167), whose outbox row still exists (no code deletes or updates `outbox` rows [C: grep]). `publish_capture` then finds that row (626-634), builds the same identity and stops at `"published"` (652-653). Change in `publish_capture`, only on that path:
```python
if expected is not None and self._published(root, ctx.namespace, request):
    entry = self._removed_entry(root, ctx.namespace, expected, source["id"])
    if entry is None or entry["source"]["revision"] != source["revision"]:
        return PublishResult(digest, reason="published")            # today's behaviour
    identity = (*identity, ("REPUBLISHED_AFTER", entry["removed_by"]))
    digest = sha256(_json(identity).encode()).hexdigest()
    request = _Publication(digest, event_id, event.job_id, digest, evidence_view=True)
    if expected == digest:
        return PublishResult(digest, reason="current")
    if self._published(root, ctx.namespace, request):
        return PublishResult(digest, reason="published")
```
then the existing claim, `_stage`, `_publish` (654-656). `_removed_entry(root, ns, generation, source_id) -> dict | None` returns None when `not _managed_exists(root / _STATE)` (196), when the row is missing, or when the id is not in `removed`; otherwise the entry (one PK read through `_removed`). Remove → re-add → remove → re-add gives two different `removed_by` values, so each re-add republishes exactly once. This is the REINDEX mechanism: a changed fact in the identity (`_LEXICAL_INDEX_VERSION`, 38, used at 645-646) republishes once. `_publish` drops the id from `removed`, so a second re-ingest finds no entry and stops at `"published"` (R20 `test_readd_twice_does_not_republish`). Cost: one extra PK read, only on today's `"published"` path. Guard: `test_publish.py:1635` (`test_publish_capture_published_generation_skips_claim`) has no state file → `_removed_entry` returns None → unchanged result, claim not called. Red for `test_readd_same_bytes_is_found_once` on dev: `kb remove` is not a subcommand (argparse exit 2); with removal only (R20 code absent) the re-add returns `ACCEPTED` and search finds 0 hits.

**Stale mark (R8).** In `_search`, after hits are built, per distinct source: `origin = self._capture_reader().resolve_source(ctx, ref).origin` (as `legacy_paths`); import root = `self._root()` when `origin.root_id == self._config.root_id`; `(root / origin.key).lstat()` raising `FileNotFoundError` → warning `SOURCE_FILE_MISSING`, `ref` = source ref, exact `safe_message` of R8. Only `FileNotFoundError` counts; status stays `OK`. Cost bound: `hits` maxItems 100 (`search.result.schema.json:187`, `top_k` max 100 at `search.request.schema.json:103-106` [C]) → ≤100 `resolve_source` PK reads and ≤100 `lstat` per search, constant in corpus size.

## 6. M5 — origin and lines, one place (R16, L4)
Contract part 2 (shape and places: PLAN, last section): `origin` optional `{root_id, relative_path, line_start ≥1, line_end ≥ line_start}`. One helper `_with_origin(ctx, anchors)` in `application/evidence.py`, applied in `_search` (335), RHAND's read passages and `_trace_hit` (390). Per distinct source: origin from `resolve_source`; only `origin.kind == "path"`; `line_start = len(raw[:start].splitlines(keepends=True)) + 1`, `line_end = len(raw[:end].splitlines(keepends=True))`. Cost: one raw read (≤1 MiB) per distinct source per request, ≤100 sources (hits bound above). Worked case: `첫 줄\r\n검토 watermark\r\n`, span line 2 → `{"root_id":"documents","relative_path":"회의 자료/notes.txt","line_start":2,"line_end":2}`.

## 7. M4 — second start (R14, R15, L7)
`wiring.storage_error` (574-583): `NamespaceBusy` → `LabError(ErrorInfo(code="BUSY", stage="request" (unchanged, 577), retryable=True, message="Cognia is already running on this data root (another cognia command or cognia web). Close it, then retry.", action="Close the other cognia window, or use a different --data-root."))`. `BUSY` is in `contracts/lab.py` `ERROR_CODES` (394-404) [C]. CLI: `main()` (237-244) prints `f"error {i.code}: {i.message}"` + `f"\n  -> {i.action}"` after `redact_info` [C; A: `redact_info` keeps a message with no path — the exact-stderr test pins it]. Web: `web/app.py:206-208` calls `storage_error`, `_STATUS["BUSY"] = 409` (48) → no `web/app.py` edit. No edit to `cli/main.py` either, so L7 and L5 share no file.
- `tests/cli/test_first_run.py:16-21` becomes `test_cli_busy_namespace_says_already_running`: same mock (`main._service` with `side_effect=NamespaceBusy("private-detail")`), asserts stderr `== "error BUSY: Cognia is already running on this data root (another cognia command or cognia web). Close it, then retry.\n  -> Close the other cognia window, or use a different --data-root.\n"`. Red on dev: stderr is `error INTERNAL: Unexpected internal error.\n`.
- `tests/web/test_first_run.py:23-34` becomes `test_web_busy_namespace_says_already_running`: 409, `error["code"] == "BUSY"`, message and action `==` the two strings, `private-detail` absent. Red: 500 `INTERNAL`.
- `test_second_start_says_already_running` (repro M4): parent holds the namespace; child `main([... "jobs"])` → `open_namespace` raises `NamespaceBusy` → `wiring.py:666` → `storage_error`; asserts the exact stderr; teardown `first.store.close()` then `shutil.rmtree(layout.base)` (R15).

## 8. Quickstart and README (R17)
README gains "What works today" (files ≤1 MiB, UTF-8 Korean and English, search, trace, job status, remove and re-add; not yet: embeddings, PDF/Office, UTF-16/CP949) and a Windows quickstart in a ```console fence (`copy …`, `echo cognia> …\.cognia-root`, `cognia kb ingest --root-id documents --relative-path "회의 자료\notes.txt" --idempotency-key first`, `cognia kb search watermark --mode fts`, `cognia kb trace …`; L6 adds `cognia kb job status <job_id>` and `cognia kb remove …`). `--mode fts` is valid [C: `cli/evidence.py:43`, 63; ANALYSIS §1a]. `tests/kb_user/test_quickstart.py` runs each `cognia ` line through `main()`; a README command with no handler fails the test.

## 9. L items (L5)
L1 `_cmd_doctor` (`cli/main.py:56-66`) returns `0 if d.ready else 1` on both paths; L3 `json.dumps(result, ensure_ascii=False, allow_nan=False)` at `cli/evidence.py:212`, `UnicodeEncodeError` → `ensure_ascii=True`; L4 help strings, exact: `--root-id` "Import root id from service.toml [[evidence]] (for example documents).", `--relative-path` "File path inside that import root; / or \\ both work.", `--idempotency-key` "Any new text for each new add; reuse only to repeat the same add.". L2 not mapped; L6 out.

## 10. Repro tests → lane, name, why red today
| Repro file | Lane | Becomes | Assertion (exact) / red on dev |
|---|---|---|---|
| `test_h1_setup_from_template.py::test_template_entry_works_with_cli_defaults` | L1 | `tests/kb_user/test_setup_from_template.py` | `ACCEPTED`, 1 hit; red: template `namespace="notes"` ≠ `local` → `_UnconfiguredFacade`. |
| `…::test_unconfigured_kb_says_what_to_do` | L5 | `tests/kb_user/test_start_messages.py` | `safe_message == UNCONFIGURED.format(...)`, `retryable is True`, envelope validates; red: `ImportError` for `UNCONFIGURED`. |
| `…::test_missing_root_marker_is_named` | L2 | `tests/application/test_add_file_messages.py` | `== REASONS["ROOT_UNMARKED"][1].format(root_id="documents")`, no marker created; red: `ImportError` for `REASONS` (and `Not found.` once it exists). Fixtures imported read-only from `tests.application.test_evidence` (131-141). |
| `test_h2_non_utf8_silent.py` | L3 | `tests/application/test_capture_truth.py::test_non_utf8_lines_are_counted_in_capture_and_status` | warning text `==` R5 template; red: `warnings == []` (292). |
| `test_m1_job_status_never_done.py` | L3 | `::test_status_reads_publication`, `::test_status_before_publication_is_projecting` | exact counts dict; red: literal `PROJECTING`, `total 2`. |
| `test_m2_deleted_file_still_found.py` | L6 | `tests/kb_user/test_kb_remove.py` | R8 exact text; remove then 1 hit; red: no `remove` subcommand (exit 2), no warning. |
| (new) | L6 | `tests/application/test_source_remove.py::test_readd_same_bytes_is_found_once`, `::test_readd_twice_does_not_republish`, `::test_remove_twice_is_not_found`, `::test_remove_refused_while_job_waits`, `::test_remove_crash_before_swap_writes_nothing` (monkeypatch `Publisher._swap` to raise; pointer and `evidence_generation` row count unchanged, then an unpatched rerun removes; control: the unpatched first run does change the pointer) | red: `LocalEvidence` has no `unpublish` (`AttributeError`). |
| `test_m3_add_file_messages.py` | L2 | `tests/application/test_add_file_messages.py` | backslash, dot-prefix → `ACCEPTED`; absolute → `== PATH_ABSOLUTE` text; large → `== "File is 1,600,001 bytes; …"`; red: `Not found.` / `Budget exhausted.`. |
| `test_m4_second_start_and_bad_config.py` (second start) | **L7** | `tests/cli/test_first_run.py::test_second_start_says_already_running` | exact `BUSY` stderr; `first.store.close()`; `sys.executable`; red: `INTERNAL`. |
| `test_m4_second_start_and_bad_config.py` (typo) | L5 | `tests/kb_user/test_start_messages.py::test_service_toml_typo_is_named` | exact two-line stderr; red: `error INTERNAL`. |
| `test_m5_hit_has_no_file.py` | L4 | `tests/kb_user/test_kb_origin.py` | exact origin dict; red: no `origin` key. |
| `conftest.py` | L1 | `tests/kb_user/conftest.py` + `__init__.py` | read-only import of `tests.storage.conftest`. |
