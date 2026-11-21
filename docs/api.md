# API reference

Current backend, 21 November 2026. Base URL: `http://127.0.0.1:8000`. Start it with `clipfarm-service api` after [service setup](service-setup.md). API requests submit commands or read state; separate backend processes perform capture and processing.

## Authentication and conventions

Every `/v1` request, including unknown routes, requires exactly one header:

```http
Authorization: Bearer YOUR_OWNER_TOKEN
```

The configured token must contain at least 32 characters. Missing, wrong or duplicate authorization headers return 401 before parsing the request. Health endpoints are public. Tokens never belong in URLs. Browser CORS is not enabled; use a same-origin proxy or explicitly configure the intended origin in the frontend workstream. `/docs`, `/redoc` and `/openapi.json` are disabled.

JSON requests use `Content-Type: application/json`; imports use multipart form data. Lists return plain arrays, not pagination envelopes. Run/watch/session IDs are opaque strings, artifact IDs are 64 lowercase hexadecimal SHA-256 characters, and revision/event IDs are positive integers. Timestamps use ISO 8601; nullable fields may be `null`.

Responses omit internal `snapshot`, `context`, `error`, `result`, workspace/path fields, connection strings and lease tokens. Do not depend on raw worker error details appearing in API responses. The field descriptions below cover the current row-shaped responses, not a separately versioned OpenAPI schema; clients should tolerate additional fields.

## Routes

All successful responses are 200 unless specified.

| Method | Route | Result |
|---|---|---|
| GET | `/health/live` | `{"status":"live"}`; process liveness |
| GET | `/health/ready` | `{"status":"ready"}` or 503 `{"status":"unavailable"}`; database/schema readiness |
| POST | `/v1/imports` | 202; queued/reused run |
| GET | `/v1/jobs` | Run array |
| GET | `/v1/jobs/{run_id}` | Run with stage jobs and invocation records |
| POST | `/v1/jobs/{run_id}/cancel` | Updated run |
| POST | `/v1/jobs/{run_id}/retry` | Requeued run, subject to policy |
| GET | `/v1/clips` | Current rendered revision summaries |
| GET | `/v1/clips/{run_id}` | Current revision pointers, all revisions and reviews |
| POST | `/v1/clips/{run_id}/reviews` | Created review record |
| GET | `/v1/artifacts/{artifact_id}` | Registered artifact bytes; supports Range |
| GET | `/v1/events` | Event array |
| GET | `/v1/agent/status` | Account admission state and editorial switch |
| POST | `/v1/operations/resume-account` | Updated account state |
| GET | `/v1/watches` | Configured watch array |
| POST | `/v1/watches` | 201; created or updated watch |
| POST | `/v1/watches/{watch_id}/state` | Updated watch |
| GET | `/v1/live/status` | Observer, watches, sessions, capture/detector state and capacity |

## Imports and jobs

`POST /v1/imports` requires `Idempotency-Key` containing 1-200 characters and these multipart fields:

| Field | Constraints |
|---|---|
| `creator` | Nonblank, at most 200 characters |
| `original_url` | Original HTTP(S) page, without embedded credentials, at most 2000 characters |
| `model` | Available Codex model identifier; letters/numbers, dots, underscores or hyphens; at most 100 characters |
| `file` | Local recording bytes; default file limit 128 MiB |

The request-body allowance is the configured file limit plus 1 MiB of multipart overhead. The file has a separate actual-byte check. Import queues processing; it does not prove that arbitrary uploaded bytes are playable. Preparation performs media validation and accepts source windows at most 120 seconds.

```powershell
curl.exe -H "Authorization: Bearer $env:CLIPFARM_API_TOKEN" -H "Idempotency-Key: recording-001" -F "creator=Creator" -F "original_url=https://example.com/broadcast" -F "model=gpt-5.6-sol" -F "file=@recording.mp4" http://127.0.0.1:8000/v1/imports
```

Use an account-available model. Matching command identity reuses work. Reusing a key for different source/configuration conflicts with 409. Equivalent source/configuration/stream submissions can also reuse a run across different keys. Submission is not a way to reset source invocation budgets. No arbitrary server-file-path or remote-download endpoint exists.

A run contains `id`, `source_id`, `source_metadata`, `stream_key`, `state`, `disposition`, `revision`, `rerenders`, nullable `current_revision_id`/`approved_revision_id`, command identity and timestamps. Source metadata preserves creator/original URL and registered artifact descriptors. Live sources additionally retain bounded `capture_context`.

`GET /v1/jobs/{run_id}` also returns:

- `jobs`: stage `id`, `stage`, `revision`, `status`, `attempts`, `available_at`, `lease_until`, `created_at`.
- `invocations`: `id`, `job_id`, `state`, `created_at`, `finished_at`.

Stages are `prepare`, `select`, `render`, `assess`. Run states include `queued`, `running`, `succeeded`, `failed`, `cancelled`, `expired`, `waiting_quota`, `auth_required`, `blocked`. A successful rejected candidate may have no rendered clip. Processing success, editorial assessment and owner approval are separate concepts.

Cancel/retry POSTs have no body. Cancel is harmless for already cancelled or succeeded runs; a successful run is left successful. Retry accepts failed/blocked/quota/auth states only, requires a retryable stage within its attempt budget and refuses unresolved invocations. It does not reset model-call accounting. Capture is controlled separately through watches.

## Clips, artifact playback and review

`GET /v1/clips` returns `run_id`, `state`, `disposition`, current/approved revision IDs, `artifact_id`, `decision`, `technical`, `assessment`, `created_at`. A rendered revision can appear before its run finishes assessment, so disable owner review until the run is `succeeded`.

`GET /v1/clips/{run_id}` returns the revision pointers plus `revisions` and `reviews` arrays. Each revision includes an integer database `id`, zero-based `revision` number, artifact digest, decision, technical checks, optional assessment and creation timestamp. These two revision identifiers are different: submit the database `id` as `expected_revision_id`.

```json
{
  "expected_revision_id": 123,
  "action": "approve"
}
```

Allowed actions are `approve`, `reject`, `changes_requested`; extra request fields are rejected. Review requires a succeeded run and the exact current revision. A stale revision returns 409. The response is the review row: `id`, `run_id`, `revision_id`, `action`, `created_at`. Approval sets `approved_revision_id`; rejection/change requests clear it. A change request records feedback state, not a new edit command. Review POSTs do not accept an idempotency key and repeated submissions append review records. There is no publishing endpoint.

`GET /v1/artifacts/{artifact_id}` serves only registered, nondeleted artifacts still present in storage. Video artifacts use `video/mp4` with inline disposition; other kinds use `application/octet-stream` as attachments. HTTP Range requests can return 206 with `Content-Range`; invalid ranges can return 416.

Playback also requires the bearer header. A plain `<video src>` cannot add that header: the frontend needs an authenticated fetch/blob or a same-origin authenticated proxy, with Range handling appropriate for playback. Do not append the bearer token to the URL.

## Pagination and events

| Route | Query parameters | Ordering and next page |
|---|---|---|
| `/v1/jobs` | `limit`: 1-100, default 50; `before`: ISO datetime | Newest `created_at`, then ID; pass the last timestamp as `before` |
| `/v1/clips` | Same limit; `before`: positive integer | Current revision ID descending; pass the last `current_revision_id` |
| `/v1/events` | Same limit; `before`: positive integer | Event ID descending; pass the last `id` |

The jobs cursor compares timestamps strictly. Runs with identical timestamps at a page boundary can be skipped; the current API has no composite cursor. Watches are bounded by configured watch capacity and have no pagination. Live status returns at most 100 recent sessions, without a history cursor.

Events contain `id`, nullable `run_id`, `kind`, `data`, `created_at`. They are polled JSON, not SSE/WebSockets or a forward subscription. `before` reads older events. Events describe durable run/review/account operations; use live status for provider/capture state.

## Account operations

`GET /v1/agent/status` returns `id`, `state`, nullable `reason`/`reset_at`, `updated_at`, `active_invocations` and `editorial_enabled`. Account states include `ready`, `waiting_quota`, `auth_required`, `blocked`. This is admission state, not a guaranteed remaining subscription allowance or continuous model-health probe.

`POST /v1/operations/resume-account` has no body. It resets the account to ready and requeues quota/auth waits only when no reserved/ambiguous invocation exists. It does not enable editorial execution, repair login, grant quota or bypass source budgets. Ambiguous invocation reconciliation is a CLI operation documented in [service setup](service-setup.md), not an HTTP endpoint.

## Watch configuration and live status

`POST /v1/watches` accepts the following JSON. Existing provider/channel identity is updated; omitted optional fields use defaults, so submit the intended complete configuration rather than treating it as PATCH.

```json
{
  "provider": "youtube",
  "channel_id": "@your_channel",
  "creator": "Creator",
  "model": "gpt-5.6-sol",
  "enabled": true,
  "candidate_enabled": true,
  "allowed_categories": [],
  "online_poll_seconds": 60,
  "offline_confirmations": 2,
  "transition_grace_seconds": 120,
  "stale_after_seconds": 180
}
```

| Field | Constraints/default |
|---|---|
| `provider` | Required: `youtube` or `twitch` |
| `channel_id` | Required: YouTube `@handle` or canonical `UC` ID; Twitch lowercase login; no full URL |
| `creator` | Required nonblank name, at most 200 characters |
| `model` | Required model identifier, at most 100 characters |
| `enabled`, `candidate_enabled` | Strict booleans; default true |
| `allowed_categories` | At most 20 nonblank names, each at most 200 characters; empty permits any category on that channel |
| `online_poll_seconds` | Strict integer 5-3600; default 60 |
| `offline_confirmations` | Strict integer 1-10; default 2 |
| `transition_grace_seconds` | Strict integer 0-3600; default 120 |
| `stale_after_seconds` | Strict integer 10-7200; default 180 |

Unknown fields are rejected. YouTube handles normalize to lowercase; canonical channel IDs retain case. Registration does not start an HTTP-owned recorder or confirm media access. Run the separate processes in [live setup](live-service.md).

`GET /v1/watches` and state updates return persisted watch rows: identity/config, authoritative `enabled`/`candidate_enabled`, `observed_state`, `observation`, observation/last-success/next-check timestamps, failure/transition counters, capture intent/reason, broadcast/public URL, creation/update timestamps and derived `stale`.

`POST /v1/watches/{watch_id}/state` requires `enabled` and optional `scope`, default `capture`:

```json
{"enabled": false, "scope": "candidates"}
```

Scope `candidates` pauses new proposals while capture continues and existing pins can finish. Scope `capture` changes capture eligibility; coordinator/recorder draining is asynchronous. Disabling does not mean recording has already stopped. A missing watch returns 404. There is no delete-watch endpoint.

`GET /v1/live/status` returns:

| Field | Contents |
|---|---|
| `capacity` | `recorder_slots`, `node_slots`; configured limits, not guaranteed throughput |
| `capture_policy` | Segment, rolling retention, byte/window and shutdown limits |
| `observer` | `owner_id`, `updated_at`, `lease_until`, derived `active` |
| `watches` | Watch rows described above |
| `sessions` | Up to 100 recent session rows plus `capture` aggregates and nullable persisted `detector` state |
| `chat_capability`, `chat_reason` | Currently `unavailable`, `anonymous_live_chat_not_configured` |

Session fields include `id`, `watch_id`, `provider`, `broadcast_id`, `original_url`, creator/model, `state`, `reason`, node, epoch, lease deadline and timestamps. Session states are `pending`, `recording`, `draining`, `ended`. `capture.segments` contains count/bytes/earliest/latest bounds; `capture.windows` contains state/count groups. Detector state includes producer, bounded baseline, processing watermark, last proposal and issue. Do not treat its internal arrays as a calibrated highlight score.

Observe provider freshness, recorder lease and actual media progress separately. Unknown is not offline; missing chat is not quiet chat. `capture_context.start_ms/end_ms` are session-relative, not verified original-broadcast offsets. See [the frontend handoff](frontend-backend-handoff.md) for display semantics.

## Errors

Errors normally use `{"detail":"..."}`. Handle status codes rather than displaying raw provider diagnostics.

| Status | Meaning |
|---|---|
| 401 | Unauthorized; includes `WWW-Authenticate: Bearer` |
| 404 | Resource missing, no rendered clip yet, or unavailable artifact |
| 409 | Conflicting command, stale review, exhausted policy or invalid admission state |
| 413 | Total request/file too large |
| 416 | Unsatisfiable artifact byte range |
| 422 | Invalid fields/query/body; input values are not echoed |
| 503 | Database readiness failure or generic unexpected service failure |

For reads, show a recoverable unavailable state. Retry imports with the same command identity when the prior outcome is uncertain. Review requests append records, so refresh state before resubmitting. Do not blindly retry state conflicts or reset budgets.
