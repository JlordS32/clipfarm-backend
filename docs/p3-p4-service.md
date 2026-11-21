# P3/P4 local service

Updated 20 November 2026. This increment adds PostgreSQL job state, separate workers and an authenticated local API for saved recordings. It does not establish unattended production readiness. [P0 feasibility](p0-feasibility.md) and [P2 acceptance gates](p2-offline-pipeline.md) remain open.

## Setup and configuration

Complete the root [setup guide](../README.md), then activate `.venv` in every terminal. A native PostgreSQL server or an owner-provided PostgreSQL connection must exist separately. Docker and SQLite are not prerequisites or substitutes. The project-local PostgreSQL 18.7 archive used for integration verification is test tooling under ignored `var/`; it is not an installed production service.

Set process environment variables in PowerShell before starting the service:

```powershell
.\.venv\Scripts\Activate.ps1
$env:CLIPFARM_DATABASE_URL = 'postgresql://USER:PASSWORD@127.0.0.1:5432/clipfarm'
$env:CLIPFARM_API_TOKEN = python -c "import secrets; print(secrets.token_urlsafe(32))"
$env:CLIPFARM_ARTIFACT_ROOT = Join-Path $PWD 'var/artifacts'
$env:CLIPFARM_WORK_ROOT = Join-Path $PWD 'var/service-work'
clipfarm-service migrate
```

Replace the sample DSN with the separately provisioned database credentials. Keep credentials out of versioned files and shared command output. Settings read the process environment; no `.env` file is loaded automatically. Use the same database and storage roots in every API/worker terminal. Each terminal needs the same owner token for authenticated requests.

| Variable | Default or requirement |
|---|---|
| `CLIPFARM_DATABASE_URL` | Required PostgreSQL connection string |
| `CLIPFARM_API_TOKEN` | Required for API startup, at least 32 characters |
| `CLIPFARM_ARTIFACT_ROOT` | `~/.clipfarm/artifacts` |
| `CLIPFARM_WORK_ROOT` | `~/.clipfarm/work` |
| `CLIPFARM_DETECTOR_ID` | `heuristic-v1`; validated named registration |
| `CLIPFARM_RANKER_ID` | `source-relative-v1`; validated named registration |
| `CLIPFARM_MAX_RUNNING_PREPARE` | `1`; shared live preparation slots |
| `CLIPFARM_MAX_RUNNING_RENDER` | `1`; shared live render slots |
| `CLIPFARM_MAX_RUNNING_MEDIA` | `2`; combined media slots, separate from model admission |
| `CLIPFARM_EDITORIAL_ENABLED` | `false`; real editorial admission remains explicitly gated pending remaining acceptance |

The local API binds to `127.0.0.1:8000`. Upload defaults are 128 MiB per file and a 5 GiB artifact-storage budget. Queue policy defaults include 100 pending runs globally, 25 per creator stream, a 24-hour pending age, 120-second leases, three attempts, three editorial invocations per source and one automatic rerender. These are implementation defaults, not measured sustainable production capacity or a guaranteed account allowance.

## Submit and process saved recordings

Submission copies immutable input and provenance into storage, snapshots pipeline configuration and enqueues work. It does not run transcription, editorial judgment or rendering in the submitting command or API request.

```powershell
clipfarm-service submit recording.mp4 --creator creator --source-url https://example.com/broadcast --model gpt-5.6-sol --key recording-001
clipfarm-service status
```

Use a model available through the intended subscription account. A matching command reuses its existing work; reusing a key for different content/configuration conflicts. Durable source identity and invocation accounting survive new command keys and process restarts. A changed configuration requires explicit new work rather than silently altering an active run.

In a separate configured terminal:

```powershell
.\.venv\Scripts\Activate.ps1
clipfarm-service worker --once
```

`--once` processes at most one claimed stage, not an entire clip. Run the worker continuously without this option to process eligible stages. The stages are `prepare`, `select`, `render` and `assess`. With editorial disabled, prepare can run while model stages remain visibly blocked. Enabling real model work is a separate decision after remaining quality and operational acceptance checks; the integration tests use substitute editorial behavior and make no paid model calls.

Worker attempts run in separate child processes. On Windows, stage startup uses a PID handshake and readiness gate before loading adapters, with direct base-interpreter launch preserving the virtual environment. This avoids venv redirector processes escaping per-stage containment. On Windows, a Job Object terminates the stage and its descendants when the supervising handle closes, including on worker exit. A native test verifies descendant cleanup on handle closure; this does not provide filesystem or network isolation. The parent renews the lease, checks cancellation and enforces a stage deadline. Models are not retained in a shared resident process across jobs. Completion requires the current lease token; a stale attempt cannot publish a database-visible winning result. Publishing the result and scheduling its successor happen transactionally. Files left by interrupted attempts need reconciliation/retention rather than being treated as successful output.

```powershell
clipfarm-service cancel RUN_ID
clipfarm-service retry RUN_ID
clipfarm-service resume-account
```

Retry is an explicit command subject to persistent budgets and state checks. `waiting_quota`, `auth_required` and `blocked` are visible account/job states. Restarting a worker does not reset invocation counts or silently switch billing routes. An ambiguous model invocation retains its reservation until reconciled; resuming the account cannot bypass an active or ambiguous reservation. No paid API fallback, account rotation or publishing is enabled.

## Reconciliation and retention

After checking an ambiguous invocation against its attempt records, use the explicit owner command:

```powershell
clipfarm-service reconcile-invocation INVOCATION_ID completed
clipfarm-service resume-account
```

The reconciliation outcome is one of completed, failed or not_started. Do not guess when an invocation may still be running. Reconciliation preserves source invocation accounting and must precede resuming an account with an ambiguous reservation.

Cleanup is explicit and defaults to a dry run:

```powershell
clipfarm-service cleanup
clipfarm-service cleanup --apply
```

The policy expires terminal unapproved run artifacts after seven days. Active runs, approved revisions and unresolved invocation records protect their references. Database tombstones precede physical deletion. Unknown files are preserved by default and reported as orphan candidates; the additional --include-orphans option opts into deleting eligible unknown files older than one day. Inspect the dry run first, especially when the same store contains offline P2 artifacts. Attempt scratch directories and logs are not automatically pruned; monitor the work root separately. The 5 GiB quota covers artifact storage, not scratch/model caches or PostgreSQL.

## Private API

Start the API in another activated terminal with the same environment:

```powershell
clipfarm-service api
$headers = @{ Authorization = "Bearer $env:CLIPFARM_API_TOKEN" }
Invoke-RestMethod http://127.0.0.1:8000/health/ready
Invoke-RestMethod http://127.0.0.1:8000/v1/jobs -Headers $headers
```

All `/v1` routes, including unknown routes, require the owner bearer header before body parsing. Tokens do not belong in query strings or URLs. `/health/live` reports process liveness; `/health/ready` reports database readiness. These minimal public responses do not report editorial availability. Interactive docs and OpenAPI endpoints are disabled.

| Method and route | Request and behavior |
|---|---|
| `POST /v1/imports` | Multipart `creator`, `original_url`, `model`, `file`; required `Idempotency-Key` header; returns a queued run with HTTP 202 |
| `GET /v1/jobs` | `limit` 1-100, default 50; optional ISO datetime `before` |
| `GET /v1/jobs/{run_id}` | Run and stage status |
| `POST /v1/jobs/{run_id}/cancel` | Request cancellation |
| `POST /v1/jobs/{run_id}/retry` | Explicit retry under durable policy |
| `GET /v1/clips` | `limit` 1-100; optional positive revision ID `before` |
| `GET /v1/clips/{run_id}` | Current and historical revisions and reviews |
| `POST /v1/clips/{run_id}/reviews` | JSON `expected_revision_id` and `action`: `approve`, `reject`, `changes_requested` |
| `GET /v1/artifacts/{artifact_id}` | Registered content digest only; supports HTTP Range |
| `GET /v1/events` | `limit` 1-100; optional positive event ID `before` |
| `GET /v1/agent/status` | Account availability and active invocation count |
| `POST /v1/operations/resume-account` | Explicit account resume after recovery checks |

For an HTTP upload, `curl.exe` reads a file on the client machine. The service has no arbitrary server-path import/download route:

```powershell
curl.exe -H "Authorization: Bearer $env:CLIPFARM_API_TOKEN" -H "Idempotency-Key: recording-002" -F "creator=creator" -F "original_url=https://example.com/broadcast" -F "model=gpt-5.6-sol" -F "file=@recording.mp4" http://127.0.0.1:8000/v1/imports
```

The API counts actual request bytes, including chunked uploads, before multipart parsing. Its total-body allowance is the file limit plus 1 MiB for multipart metadata; the parsed file has its own actual-byte check. Oversize requests return 413. Pagination/input validation failures return a sanitized 422; unknown resources return 404; conflicting commands and stale reviews return 409. Authentication failures return 401. Unexpected failures return a generic 503. Internal paths, connection strings, lease tokens and worker context are omitted or sanitized from status responses.

Approve only the revision inspected by the owner:

```powershell
$review = @{ expected_revision_id = 123; action = 'approve' } | ConvertTo-Json
Invoke-RestMethod "http://127.0.0.1:8000/v1/clips/RUN_ID/reviews" -Method Post -Headers $headers -ContentType 'application/json' -Body $review
```

Replace `RUN_ID` and `123` with the returned run ID and current revision ID. Successful processing does not imply approval. A later revision cannot inherit an approval from an earlier revision.

## Verification and remaining gates

After activation, the regular suite runs without model credentials:

```powershell
ruff check src tests
ruff format --check src tests
mypy
python -m unittest discover -s tests -v
```

PostgreSQL tests require an explicitly supplied test database. Queue tests read `CLIPFARM_TEST_DATABASE_URL`; API tests read `CLIPFARM_DATABASE_URL`. They create temporary isolated schemas and remove those schemas after each test. Use a dedicated local test database. No SQLite fallback is used. API verification covers bearer authentication, body/file limits, idempotency conflicts, cancellation, registered artifact Range access, missing resources and exact-revision review. Passing these checks does not establish real-model quality or enforceable runtime isolation.

Open gates include representative editorial evaluation, gameplay/webcam framing quality, P0 tool/filesystem/network isolation, measured resource/account budgets, whole-worker hard-crash and long-running recovery evidence, and the P7 unattended pilot. The service uses the accepted heuristic detector; ML training, automatic model promotion and continuous semantic scanning remain deferred. Live source observation/capture, Discord, frontend, cloud deployment and publishing remain later phases.

See [the implementation review](reviews/p3-p4-review.md) for concrete checks and audit limits.

## Increment changelog

- Added PostgreSQL migrations, durable source/command identity, transactional stage leases and fencing, bounded retry/account admission, revisions and review records.
- Added separate saved-source submission/worker operations and private API commands with registered artifact downloads.
- Added PostgreSQL integration verification without real editorial calls.
- Repaired concurrent transcription scratch-file publication, preservation of rendered previews after assessment failures and immutable revision-specific evidence references in the offline path.

## Saved-source engineering follow-up

[Framing](framing.md), [evaluation](evaluation-guide.md) and real [native recovery checks](reviews/native-processing-recovery.md) are implemented. Capacity limits are positive integers up to 64, enforced under the database admission lock using live leases. Raising them changes processing capacity, not a maximum stream count; capacity 8 is exercised. Use consistent policy configuration for all workers sharing a database. Lowering limits does not abort active work, but blocks new claims until slots are available. These shared caps do not provide a multi-host node allocator or hard RAM limits.

The default one preparation plus one render slot is conservative given observed native working sets around 738 MB and 825 MB. Measure the actual machine before increasing parallelism. Editorial account/quota admission remains independent; unattended calls stay disabled by default. The actual 24/72-hour pilot remains P7.
