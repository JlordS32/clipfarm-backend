# Backend handoff for the frontend agent

21 November 2026. This workstream implements P5 backend only. The owner will delegate frontend implementation separately; P6 Discord and P7 operational pilots are deferred. Use [local backend setup](live-service.md) and [service setup](service-setup.md) and [API reference](api.md).

All `/v1/` routes use the existing owner bearer boundary. API binding stays on loopback. Docs/OpenAPI endpoints are disabled. Authentication precedes parsing; responses omit lease tokens, local paths, database credentials and raw execution context. No browser cookie or playback URL is a frontend input.

The backend does not enable permissive browser CORS. Use a same-origin development proxy or define a narrowly scoped origin policy in the frontend workstream. Keep the owner bearer token out of source control and public frontend bundles.

| Method and endpoint | Contract |
|---|---|
| `GET /v1/watches` | Persisted config, enabled/candidate-enabled flags, observation/last-success times, staleness, capture intent and reason |
| `POST /v1/watches` | WatchConfig JSON from the example; upsert by canonical provider/channel; returns 201 with persisted watch ID |
| `POST /v1/watches/{id}/state` | `{"enabled": false, "scope": "capture"}` or scope `candidates`; omitted scope means capture |
| `GET /v1/live/status` | Observer lease/status, watches, recent sessions with aggregate segment/window state and persisted detector watermark/reason, explicit chat capability |
| Existing `/v1/jobs`, `/v1/clips`, `/v1/artifacts`, review routes | Continue using the current saved-source contracts; live candidates enter the same queue |

Useful watch states include never observed, fresh live/offline, unknown with last good observation, stale, pending intent without recorder capacity, recording, draining, reconnecting and ended. Show observation freshness separately from process/lease liveness. Reasons such as `transport_reconnect`, `media_resolution_retry`, `storage_pressure`, `awaiting_materialization` and `candidate_processing_blocked` explain the latest recorder outcome; heartbeat alone does not prove fresh media is arriving.

Capture pause and candidate pause are separate. Existing pinned windows can finish during candidate pause. Capture stop is asynchronous through coordinator drain; toggling the flag does not mean FFmpeg has already stopped. Recorder shutdown does not disable a watch. No frontend operation should launch a long-running recorder in an HTTP request.

The default chat capability is unavailable, so do not graph zero chat messages as an observed quiet channel. Audio-change scores are source-relative heuristic evidence. A queued or technically rendered clip is not owner approval; retain exact revision IDs when approving/rejecting clips. Publishing is not implemented.

`capture_context.start_ms/end_ms` are capture-relative, and `anchor_utc` describes the materialized window start using the recorder's estimated UTC mapping. Do not present these as verified original-broadcast offsets. Retired/expired raw footage may be gone while durable selected sources and review artifacts remain. Recent session status is capped at 100 rows; watch status is bounded by the configured watch limit. A later session-history API can add pagination if the frontend needs it.

No frontend files, UI dependencies, Discord connection, publishing integration or deployment were created for P5. P7 backup/restore drills, installed supervision and 24/72-hour pilots remain deferred, so this handoff does not declare unattended production readiness.
