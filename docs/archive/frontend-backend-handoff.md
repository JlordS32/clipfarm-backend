# Backend handoff for the frontend agent

21 November 2026. This workstream implements P5 backend only. The owner will delegate frontend implementation separately; P6 Discord and P7 operational pilots are deferred. Use [local backend setup](../live-service.md) and [service setup](../service-setup.md) and [API reference](../api.md).

All `/v1/` routes use the existing owner bearer boundary. API binding stays on loopback. Docs/OpenAPI endpoints are disabled. Authentication precedes parsing; responses omit lease tokens, local paths, database credentials and raw execution context. No browser cookie or playback URL is a frontend input.

The backend does not enable permissive browser CORS. Use a same-origin development proxy or define a narrowly scoped origin policy in the frontend workstream. Keep the owner bearer token out of source control and public frontend bundles.

| Method and endpoint | Contract |
|---|---|
| `GET /v1/watches` | Persisted config, enabled/candidate-enabled flags, observation/last-success times, staleness, capture intent and reason |
| `POST /v1/watches` | WatchConfig JSON from the example; upsert by canonical provider/channel; returns 201 with persisted watch ID |
| `POST /v1/watches/{id}/state` | `{"enabled": false, "scope": "capture"}` or scope `candidates`; omitted scope means capture |
| `GET /v1/live/status` | Observer lease/status, watches, recent sessions with aggregate segment/window state and persisted detector watermark/reason, explicit chat capability |
| `POST /v1/scans`, `GET /v1/scans`, `GET /v1/scans/{id}` | "Find moments" for a pasted recording link; scan state, coverage, gaps and candidates with their production run summaries |
| `POST /v1/scans/{id}/picks`, `POST /v1/scans/{id}/cancel` | "Create clips" for selected candidate IDs, with a per-candidate result; cancel keeps found candidates |
| Existing `/v1/jobs`, `/v1/clips`, `/v1/artifacts`, review routes | Continue using the current saved-source contracts; live candidates enter the same queue. List jobs, clips and scans with `profile_id` to group by streamer. |
| `GET /v1/streamers`, `GET /v1/streamers/{id}` | Profile list with recording/clip/watch counts, and a detail that includes linked watches and recent recordings |
| `POST /v1/streamers/{id}`, `POST /v1/streamers/merge` | Rename or notes; merge source into target |
| `POST /v1/scans/{id}/streamer` | Attach or detach a recording from a profile |

Keep creator attribution strings for display. Use `profile_id` as the grouping key. Offer a Streamers page and filter chips on Recordings, Clips and Clip jobs. Do not treat live `allowed_categories` as streamer tags.

Manual scans: offer "Find moments" next to the existing time-range import. Show "Awaiting your picks" for `ready` and `partial` scans that have candidates, and keep it across reloads, since candidates persist until picked. Show `no_candidates` (full coverage, nothing found), `partial` (show `coverage` intervals and `gaps` reasons; candidates are still usable) and `failed` (`reason`) as distinct outcomes. Candidate `start_ms`/`end_ms` are original recording timestamps; `evidence.summary` explains why it was proposed, and `preview_url` opens the recording at the window start. "Create clips" posts the selected IDs: `queued` and `existing` return a `run_id`, `waiting` means queue capacity is full and the backend queues it later, and `failed` means pick it again. Group each candidate's `run` (state, disposition, `current_revision_id`) under the recording; finished clips use the existing exact-revision review. A failed or rejected run stays attached to its candidate.

## Owner edits, storage and dashboard updates

- Open the edit form with `GET /v1/clips/{run_id}/edits`. Use its exact current revision ID and source-relative timing when posting an edit. Submit the Request changes form to the edit endpoint. The review action `changes_requested` records feedback. Keep the prior player available while the new version renders. Display the request's own state and let the owner review the new revision after publication.
- Use `GET /v1/storage` for the quota bar. Show which item will be removed before sending a delete action, and distinguish immediate reclamation from deferred bytes. A 409 means the referenced work must finish or be cancelled and reconciled first.
- Open `GET /v1/events/stream` with bearer authorization. After the ready frame, buffer changes while fetching snapshots, then refresh the affected views on changes. Resume with the last applied SSE cursor. Reset the cursor when switching databases. The activity history uses a separate ID.
- Use `GET /v1/quality` for the three figures. Show counts or label the rate denominators, and display an unavailable value when the API returns null.

See the [API reference](../api.md) for payload shapes and error handling.

Useful watch states include never observed, fresh live/offline, unknown with last good observation, stale, pending intent without recorder capacity, recording, draining, reconnecting and ended. Show observation freshness separately from process/lease liveness. Reasons such as `transport_reconnect`, `media_resolution_retry`, `storage_pressure`, `awaiting_materialization` and `candidate_processing_blocked` explain the latest recorder outcome; heartbeat alone does not prove fresh media is arriving.

Capture pause and candidate pause are separate. Existing pinned windows can finish during candidate pause. Capture stop is asynchronous through coordinator drain; toggling the flag does not mean FFmpeg has already stopped. Recorder shutdown does not disable a watch. No frontend operation should launch a long-running recorder in an HTTP request.

The default chat capability is unavailable, so do not graph zero chat messages as an observed quiet channel. Audio-change scores are source-relative heuristic evidence. A queued or technically rendered clip is not owner approval; retain exact revision IDs when approving/rejecting clips. Publishing is not implemented.

`capture_context.start_ms/end_ms` are capture-relative, and `anchor_utc` describes the materialized window start using the recorder's estimated UTC mapping. Do not present these as verified original-broadcast offsets. Retired/expired raw footage may be gone while durable selected sources and review artifacts remain. Recent session status is capped at 100 rows; watch status is bounded by the configured watch limit. A later session-history API can add pagination if the frontend needs it.

The backend already supervises its scanner and worker during local startup. The separate frontend workstream consumes these contracts. P7 backup/restore drills and 24/72-hour pilots remain deferred.
