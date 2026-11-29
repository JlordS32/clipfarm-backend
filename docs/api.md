# API reference

Current backend, 24 November 2026. Base URL: `http://127.0.0.1:8000`. Start it with `clipfarm start` after [service setup](service-setup.md); that also starts a supervised scanner and worker. API requests submit commands or read state; those separate processes perform scanning and processing.

## Authentication and conventions

Every `/v1` request, including unknown routes, requires exactly one header:

```http
Authorization: Bearer YOUR_OWNER_TOKEN
```

The configured token must contain at least 32 characters. Missing, wrong or duplicate authorization headers return 401 before parsing the request. During a token rotation the API also accepts `CLIPFARM_API_TOKEN_PREVIOUS`. Health endpoints are public. A request outside `/v1` may carry at most 64 KiB of body (413 beyond that); `/v1` bodies are bounded by the upload limit only after authentication. Tokens never belong in URLs. Browser CORS is not enabled; use a same-origin proxy or explicitly configure the intended origin in the frontend workstream. `/docs`, `/redoc` and `/openapi.json` are disabled.

JSON requests, including manual clipping, use `Content-Type: application/json`. Lists return plain arrays, not pagination envelopes. Run/watch/session IDs are opaque strings, artifact IDs are 64 lowercase hexadecimal SHA-256 characters, and revision/event IDs are positive integers. Timestamps use ISO 8601; nullable fields may be `null`.

Responses omit internal `snapshot`, `context`, `error`, `result`, workspace/path fields, connection strings and lease tokens. Do not depend on raw worker error details appearing in API responses. The field descriptions below cover the current row-shaped responses, not a separately versioned OpenAPI schema; clients should tolerate additional fields.

## Routes

All successful responses are 200 unless specified.

| Method | Route                             | Result                                                                                |
| ------ | --------------------------------- | ------------------------------------------------------------------------------------- |
| GET    | `/health/live`                  | `{"status":"live"}`; process liveness                                               |
| GET    | `/health/ready`                 | `{"status":"ready"}` or 503 `{"status":"unavailable"}`; database/schema readiness |
| POST | `/v1/imports` | 202 for a queued or reused manual video-link run |
| POST   | `/v1/scans`                     | 202 for a queued or reused recording scan                                             |
| GET    | `/v1/scans`                     | Scan array with `candidate_count`; optional `profile_id`                              |
| GET    | `/v1/scans/library`             | Filtered, sorted and paged scan summaries for the recordings library                  |
| GET    | `/v1/scans/{scan_id}`           | Scan with coverage, gaps and candidates, each with its production run summary         |
| POST   | `/v1/scans/{scan_id}/picks`     | Per-candidate pick results                                                            |
| POST   | `/v1/scans/{scan_id}/layout`    | Set or clear the recording's clip layout                                              |
| GET    | `/v1/layouts`                   | Saved custom layouts, by name                                                         |
| POST   | `/v1/layouts`                   | Save a new custom layout (201)                                                        |
| POST   | `/v1/layouts/preview`           | One PNG frame of a layout description                                                 |
| GET    | `/v1/layouts/frame`             | The raw source frame a layout editor draws on                                         |
| GET    | `/v1/layouts/fonts`             | Bundled and uploaded clip fonts: `{"default", "fonts": [{"id", "name", "custom"}]}` |
| POST   | `/v1/layouts/fonts`             | Upload a font: the raw `.ttf` or `.otf` file as the body, up to 8 MB; 201 with `{"id", "name", "custom": true}`, 409 with a reason when it is not a usable font |
| GET    | `/v1/layouts/fonts/{font_id}`   | One font file (`font/ttf` or `font/otf`), so an editor can show each choice in its face |
| DELETE | `/v1/layouts/fonts/{font_id}`   | Delete an uploaded font; 409 naming a saved layout that still uses it |
| GET    | `/v1/layouts/{layout_id}`       | One saved layout                                                                      |
| POST   | `/v1/layouts/{layout_id}`       | Rename it or replace its description                                                  |
| DELETE | `/v1/layouts/{layout_id}`       | Delete it; returns `{"id", "deleted": true}`                                        |
| POST   | `/v1/scans/{scan_id}/name`      | Renamed scan                                                                          |
| POST   | `/v1/scans/{scan_id}/cancel`    | Updated scan                                                                          |
| POST   | `/v1/scans/{scan_id}/rescan`    | Requeued scan (202)                                                                   |
| POST | `/v1/scans/{scan_id}/webcam` | Scan with the owner's webcam box set or cleared |
| GET    | `/v1/processes`                 | Scanner and worker heartbeats and online counts                                      |
| GET    | `/v1/settings`                  | Effective operational settings, editorial model catalogue additions and a read-only environment summary |
| POST   | `/v1/settings`                  | Save changed operational settings; returns the same shape as GET                      |
| GET    | `/v1/secrets`                   | Secrets key state and every credential group's status, never a secret value |
| POST   | `/v1/secrets/{group}`           | Check credentials with their provider, then store them encrypted; 409 with a reason when the check fails |
| POST   | `/v1/secrets/{group}/check`     | Re-run the check against the stored credentials |
| DELETE | `/v1/secrets/{group}`           | Remove a group's stored credentials, including backend-managed tokens; returns the group's now-empty status |
| GET    | `/v1/editorial/api-usage`       | Calls, tokens, reported cost and monthly token limit per API editor provider, this calendar month (UTC) |
| POST   | `/v1/editorial/api-usage/{group}/limit` | Set (`{"monthly_tokens": 500000}`) or clear (`null`) a provider's monthly token limit |
| POST   | `/v1/editorial/probe`           | Paid: one editorial select on a tiny fixed sample moment with `{"model": "api:..."}` |
| GET    | `/v1/jobs`                      | Run array with editorial outcomes; optional `profile_id` and `group`                   |
| GET    | `/v1/jobs/counts`               | Counts by job group across all pages, optionally scoped to a streamer                 |
| GET    | `/v1/jobs/{run_id}`             | Run with stage jobs and invocation records                                            |
| POST   | `/v1/jobs/{run_id}/cancel`      | Updated run                                                                           |
| POST   | `/v1/jobs/{run_id}/retry`       | Requeued run, subject to policy                                                       |
| POST   | `/v1/jobs/{run_id}/recover-pass` | Queue an as-found render or another editorial selection for a passed moment           |
| GET    | `/v1/clips`                     | Current rendered revision summaries; optional `profile_id`                            |
| GET    | `/v1/clips/gallery`             | Filtered render summaries ordered by render time                                      |
| GET    | `/v1/clips/{run_id}`            | Current revision pointers, all revisions and reviews                                  |
| POST   | `/v1/clips/{run_id}/reviews`    | Created review record                                                                 |
| GET | `/v1/clips/{run_id}/edits` | Current edit inputs and recent edit requests |
| POST | `/v1/clips/{run_id}/edits` | 202 for a queued or previously submitted owner edit |
| GET    | `/v1/artifacts/{artifact_id}`   | Registered artifact bytes; supports Range                                             |
| GET    | `/v1/events`                    | Event array                                                                           |
| GET | `/v1/events/stream` | Authenticated SSE change notifications and replay |
| GET | `/v1/analytics/overview` | Date-filtered recording analytics with the previous period, daily, streamer and stage breakdowns |
| GET | `/v1/quality` | Recording scan pick rate, approval rate and clips per recording |
| GET | `/v1/storage` | Artifact bytes used, limit and remaining allowance |
| GET | `/v1/storage/clips/clear` | Preview clearing rendered clips by date |
| POST | `/v1/storage/clips/clear` | Clear the previewed rendered clips |
| GET    | `/v1/archive` | Archived clips, newest first, with title, artifact, size and `archived_at` |
| POST   | `/v1/archive` | Archive clips: `{"run_ids": [...]}` (up to 200); returns `{"archived": [...]}` |
| POST   | `/v1/archive/rejected` | Archive every rejected clip not approved since; returns `{"archived": [...]}` |
| POST   | `/v1/archive/restore` | Restore archived clips: `{"run_ids": [...]}`; returns `{"restored": [...]}` |
| DELETE | `/v1/clips/{run_id}` | Delete an archived clip for good, releasing its artifact references; 409 for a clip not in the archive |
| DELETE | `/v1/jobs/{run_id}` | Remove a terminal run and release its artifact references |
| DELETE | `/v1/scans/{scan_id}` | Remove a terminal recording scan and its exclusively linked production runs |
| GET    | `/v1/agent/status`              | Account admission state and editorial switch                                          |
| POST   | `/v1/operations/resume-account` | Updated account state                                                                 |
| POST   | `/v1/operations/move-waiting-runs` | Count of waiting runs moved to the Settings editor |
| GET    | `/v1/editorial/providers` | Editorial CLI versions, credential modes and subscription sign-in status |
| POST   | `/v1/editorial/providers/{provider}/check` | Fresh status for one editorial provider |
| POST   | `/v1/editorial/providers/{provider}/profile` | Switch the credential profile used by one provider |
| GET    | `/v1/editorial/providers/{provider}/usage` | Reported subscription limits for the selected Codex or Claude profile |
| GET    | `/v1/watches`                   | Configured watch array                                                                |
| POST   | `/v1/watches`                   | 201; created or updated watch                                                         |
| POST   | `/v1/watches/{watch_id}/state`  | Updated watch                                                                         |
| GET    | `/v1/streamers`                 | Streamer profile array with recording, clip and watch counts                          |
| POST   | `/v1/streamers`                 | Add a streamer from a public channel or video link                                    |
| GET    | `/v1/streamers/{profile_id}`    | Profile with linked watches and recent recordings                                     |
| POST   | `/v1/streamers/{profile_id}`    | Renamed profile or updated notes                                                      |
| POST   | `/v1/streamers/merge`           | Target profile after source recordings, clips and watches are moved onto it           |
| POST   | `/v1/streamers/{profile_id}/channels` | Add or replace a linked channel from a public URL                                |
| DELETE | `/v1/streamers/{profile_id}/channels/{channel_id}` | Remove a linked channel                                              |
| POST   | `/v1/streamers/{profile_id}/avatar` | Set or reset a custom profile icon                                                  |
| POST   | `/v1/scans/{scan_id}/streamer`  | Recording attached to a profile, or detached when `profile_id` is null                |
| GET    | `/v1/live/status`               | Observer, watches, sessions, capture/detector state and capacity                      |
| GET    | `/v1/automations`               | Automated profiles and every automation rule in order                                 |
| POST   | `/v1/automations/profiles/{profile_id}` | Turn a profile's automation on or off                                         |
| POST   | `/v1/automations/rules`         | Create a rule                                                                         |
| POST   | `/v1/automations/rules/{rule_id}` | Replace a rule; its `version` goes up by one                                        |
| DELETE | `/v1/automations/rules/{rule_id}` | Delete a rule; returns the same body as `GET /v1/automations`                       |
| POST   | `/v1/automations/rules/order`   | Reorder every rule                                                                    |
| GET    | `/v1/publishing/channels`       | Connected channels on every platform, which apps are set up, posts today and the quota reset |
| POST   | `/v1/publishing/{youtube,tiktok,meta}/connect` | Start a sign-in; returns the platform's `url` |
| POST   | `/v1/publishing/{youtube,tiktok,meta}/callback` | Finish it with `code` and `state`; returns `{"channels": [...]}` |
| POST   | `/v1/publishing/channels/{channel_id}` | Change a channel's defaults or streamer routing |
| DELETE | `/v1/publishing/channels/{channel_id}` | Revoke and disconnect a channel |
| GET    | `/v1/clips/{run_id}/publish-draft` | Approved revision, proposed channel, metadata per channel and the credit line |
| GET    | `/v1/clips/{run_id}/publications` | A clip's publications with progress |
| GET    | `/v1/publications`              | Every upload across clips, newest first; filter by `state` (repeatable), `provider`, `channel_id`; page with `limit` (1-100) and `before` (an ID) |
| GET    | `/v1/publications/counts`       | Uploads per state, such as `{"published": 12, "queued": 2}` |
| POST   | `/v1/publications`              | Queue approved clips for upload, one or many |
| POST   | `/v1/publications/{id}/retry`, `/cancel`, `/confirm` | Retry a failed upload, cancel a queued one, resolve an unconfirmed one |
| POST   | `/v1/publications/{id}/schedule` | Move a queued upload to another time (`{"publish_at": "..."}`) or to now (`null`) |

## Manual clipping from a video link

`POST /v1/imports` accepts JSON and requires an `Idempotency-Key` of 1-200 characters. An optional `max_height` of 720, 1080, 1440 or 2160 caps the fetched picture; without it the run takes the `source_quality` setting. The download byte limit grows with the picture area above 1080p (1440p 1.8x, 2160p 4x). HTTP 202 returns a queued or reused run. Poll `GET /v1/jobs/{run_id}` for progress.

```json
{
  "url": "https://www.youtube.com/watch?v=iatsOnNoLiI",
  "model": "gpt-5.6-sol",
  "start_ms": 15000,
  "end_ms": 60000"
}
```

- `url` is required. Use a public HTTPS YouTube watch, youtu.be, Shorts or completed replay link, or a public Twitch VOD link. Twitch desktop, mobile, and channel-specific video links are normalized to `https://www.twitch.tv/videos/123456789`. Share parameters are removed. Set offsets explicitly to use a timestamp from the pasted link.
- `model` is required. Use a Codex model available to the configured account.
- `start_ms` defaults to zero. `end_ms` defaults to the earlier of the recording end and 120 seconds after the start. Use integer milliseconds. An explicit end must follow the start, and the window can span at most 120 seconds.
- Multipart uploads receive 422 when within the request size limit. Active broadcasts use the watch workflow.

The worker retrieves the selected window during `prepare`. Editorial execution must be enabled to render clips. The offsets choose the footage to analyze. Editorial chooses the final cut and can reject the candidate or request review. The worker checks playback access, seekability and media before processing.

`source_metadata.video_link` records the canonical URL and requested bounds. After preparation, `source_metadata.credit` records the creator, source URL and offset, and `source_metadata.media_artifact_id` identifies the stored source window.

Equivalent link forms with the same bounds and model reuse a run. Reusing an idempotency key for a different window or configuration returns 409. Inspect the job state after a failure and use the existing retry endpoint when eligible.

## Manual recording scans

"Find moments" scans a whole public YouTube recording or Twitch VOD for candidate moments, then waits for the owner to pick which ones to produce. Use the time-range import above for known timestamps.

`GET /v1/scans/library` returns the same summaries as `GET /v1/scans` and applies filters before pagination. Optional filters are `q` (literal, case-insensitive substring across recording name, source creator, URL, and linked streamer name), `profile_id` or `unassigned=true`, `provider` (`youtube` or `twitch`), and `state` (`active` for queued or scanning, or one of `ready`, `partial`, `failed`, `no_candidates`, `cancelled`). Use `sort=newest` (default) or `sort=oldest`. For the next page, send the last row's `created_at` and `id` as `cursor_at` and `cursor_id`, together with the same filters and sort order.

`POST /v1/scans` requires an `Idempotency-Key` of 1-200 characters and accepts `{"url": "...", "model": "...", "name": "..."}` with the same link and model rules as manual clipping; `name` is optional (trimmed, at most 120 characters). An optional `quality` of 720, 1080, 1440 or 2160 sets the tallest picture its picked moments are fetched at; without it the scan takes the `source_quality` setting, and the scan returns the value it kept as `source_quality`. HTTP 202 returns the scan. Repeating the key returns the same scan; reusing it for a different link or model returns 409. Scanning happens in the separate `clipfarm scanner` process; the only model call is the optional recording name after the scan (`editorial_naming`). Audio proposes candidates while the scan runs. When it finishes, a fusion stage rebuilds the candidate pool from every available signal: the per-second audio rise, YouTube's "Most replayed" graph and the public YouTube chat replay of a recording that was live, downloaded without signing in and cut off after 8 minutes or 256 MB (a partial replay is used as far as it arrived). Twitch scans fuse audio only. `GET /v1/scans/{scan_id}/poster` redirects to that recording's still. YouTube stills are also available directly from the video id. A Twitch still comes from the VOD's own metadata, recorded when the scan runs; before that, or for a recording scanned earlier, it is read once from the VOD's metadata and remembered. Twitch's site-wide logo, which every VOD page shares, is never used as a recording's still. 404 when the recording is unknown or has no still.

A scan contains `id`, `url`, `model`, `name` (the stream's own title once the scan reads its metadata, replaced by the AI editor's name after the scan when `editorial_naming` is on, and never replacing a name the owner set), `name_origin` (`owner`, `stream`, `editor` or null), `state`, `reason`, `creator`, `profile_id`, `duration_ms`, `scan_end_ms`, `scanned_through_ms`, `coverage`, `gaps`, `detector`, `signals`, `max_candidates`, `suppressed_candidates` and timestamps. `signals` lists each signal the fusion stage tried with `name` (`audio_rise`, `heatmap`, `chat`), `family`, `producer`, `state` (`available` or `unavailable`) and `reason` (`no_heatmap`, `no_chat_replay`, `fetch_failed`, `unsupported_provider`, or null); `chat` adds `reaction_delay_ms` and, after a partial replay, `observed_until_ms`. It is null until the scan is fused and stays null for scans finished before fusion. An unavailable signal was not observed; it is not a zero. `signal_lanes` (null until fused) draws each available signal across the recording: `step_ms` (a whole number of seconds) and `lanes`, each with `name`, `family`, `unit` (`dB`, `replay share`, `weighted chatters`) and `values`, at most 600 per lane, each the peak of its step or null where nothing was observed. Chat is shifted back by its reaction delay. While a finished audio pass ranks moments, `chat_replay_through_ms` reports how far into the recording the chat replay download has reached, updated about every 5 seconds; it is null before the download starts and when there is none. `GET /v1/scans/{scan_id}` adds `candidates`. `GET /v1/scans`, `GET /v1/jobs` and `GET /v1/clips` accept `profile_id` to list only that streamer's items.

| State | Meaning |
|---|---|
| `queued`, `scanning` | Waiting for or held by a scanner; candidates found so far are already listed |
| `ready` | The whole planned range was scanned and candidates were found |
| `no_candidates` | The whole planned range was scanned and nothing was proposed |
| `partial` | Some of the recording was not analyzed; `coverage` lists `[start_ms, end_ms]` intervals that were, `gaps` lists `{start_ms, end_ms, reason}`, and `reason` is `media_unavailable`, `scan_time_limit`, `recording_length_limit` or `coverage_gaps` |
| `failed` | No usable coverage; `reason` is `recording_unavailable` or `media_unavailable` |
| `cancelled` | Stopped by the owner; found candidates remain pickable |

Each candidate has `id`, `start_ms`/`end_ms` (original recording timestamps of a source window of at most 120 seconds), `anchor_ms` (strongest signal), `strength` (peak audio rise in dB over the recording's rolling baseline; relative within this recording, not a highlight probability), `evidence` (`summary` explains why it was proposed; fused candidates add `nominated_by`, `agreeing_families` and `chat_words`, the most repeated chat words, which are viewer text), `score` (fused rank agreement across signals, relative within the scan and not a probability; null before fusion), `signals` (per-signal breakdown: `name`, `family`, `producer`, `percentile` within the recording, `rank`, `contribution` to `score`, `nominated`, `peak_ms`; null before fusion), `preview_url` (recording link at the window start), `state` (`available`, `requested`, `queued`), `reason`, `run_id` and `run` (`state`, `disposition`, `revision`, `current_revision_id`, `approved_revision_id`, `clip_deleted_at`, `deleted_at` and `editorial`, the same verdict as on `GET /v1/jobs/{run_id}`; or null). A deleted run stays in `run` with `deleted_at` set, so the moment can show that its job was deleted; `GET /v1/jobs/{run_id}` returns 404 for it). A scan keeps at most `max_candidates` (`CLIPFARM_MANUAL_MAX_CLIPS`): the strongest audio candidates while scanning, then the fused pool, where each available signal keeps at least two of its own best windows and the rest go by `score`. Fusion replaces unpicked candidates, so their `id`s change when the scan finishes; picked candidates are never dropped and keep their window. Candidates are listed by `start_ms`; sort by `score` for the fused ranking.

`POST /v1/scans/{scan_id}/picks` accepts `{"candidate_ids": [3, 7]}` (1-50 IDs) and returns `{"results": [...]}` with one entry per ID:

| `status` | Meaning |
|---|---|
| `queued` | A production run was created; `run_id` is included |
| `existing` | Already picked; the same `run_id` is returned |
| `waiting` | `reason` `queue_capacity`: the pick is kept and queued automatically when capacity frees |
| `failed` | `reason` `submission_rejected`: the candidate is available to pick again |
| `unknown` | No such candidate in this scan |

`POST /v1/scans/{scan_id}/rescan` accepts an optional `model` for future picks from the recording. Each pick keeps the model captured when it was requested. The scanner re-ranks moments without a model call.

Each pick creates one manual video-link run for the candidate window, with `source_metadata.origin` recording `scan_id`, `candidate_id` and `anchor_ms`. Editorial chooses the final cut within the window and can reject or request review as for any manual clip; the result stays attached to the candidate through `run_id`. Repeated or concurrent picks of one candidate return the same run. Zero picks create zero runs. Retry a failed run with `/v1/jobs/{run_id}/retry`. `POST /v1/scans/{scan_id}/name` accepts `{"name": "..."}` (at most 120 characters; blank or null clears it) and returns the scan; 404 for an unknown scan. `POST /v1/scans/{scan_id}/cancel` stops a queued or running scan and returns the scan; repeating it is harmless. Cancelling during ranking (audio scanned through `scan_end_ms` while still `scanning`) keeps the audio-only candidates. `POST /v1/scans/{scan_id}/rescan` accepts `{"mode": "auto"}` (default) or `{"mode": "full"}` and queues a finished, partial, failed or cancelled scan again with the current candidate cap and detector; 409 while it is queued or scanning. `auto` keeps the scanned audio when its per-second levels were stored, so the scanner only scans what is missing and ranks again; scans from before fusion and `full` start over, clearing coverage, gaps and unpicked candidates. A rescan keeps picks that are waiting, in production or have a clip, and new candidates stay at least 30 seconds clear of them. It retires picks that produced nothing usable (skipped, failed, cancelled, expired, finished without a clip, or whose job or clip was deleted): they leave the scan's candidate list, their part of the recording can be found again, and their runs remain under Clip jobs. `scan_restarted` adds `retired_picks`. Unpicked candidate `id`s change. The `scan_restarted` activity event records `mode` (`resume` or `full`).

Every clip of a recording shares one webcam box unless a clip has its own (see owner edits below), for streamers who move their camera during a stream. `GET /v1/scans/{scan_id}` returns `webcam_box` (normalized `{x, y, width, height}` or null), `webcam_box_origin` (`detected`, `owner` or null) and `webcam_preview_artifact_id`, the newest clip's source video to draw the box on (fetch it from `/v1/artifacts/{id}`; null before any clip has been prepared). The first box the framing estimator finds for one of the recording's clips is kept as `detected`. `POST /v1/scans/{scan_id}/webcam` accepts `{"box": {"x": 0, "y": 0.4, "width": 0.23, "height": 0.24}}` to set the owner's box, which detection never replaces, or `{"box": null}` to clear it; each side must be at least 0.03 and the box must lie inside the frame (422 otherwise, 404 for an unknown scan). Clips prepared later use the recording's box directly. Existing clips use it in `GET /v1/clips/{run_id}/edits` (`allowed_layouts` gains `react` and `stack`) and in their next edit render: the owner's box replaces a clip's own, while a detected box only fills in for clips that found none.

## Processes

`GET /v1/processes` returns `{"processes": [...], "scanners_online": n, "workers_online": n, "publishers_online": n, "lives_online": n, "recorders_online": n}`. Each process has `role` (`scanner`, `worker`, `publisher`, `live` or `recorder`), `host`, `pid`, `started_at`, `last_seen_at` and `online` (a heartbeat within the last 30 seconds). Processes beat every 10 seconds from a background thread, so a long scan or stage still counts as online; a process that stops cleanly removes its row, and rows silent for a day are pruned. With no scanner online, new scans stay `queued`; with no worker online, picks and imports stay queued.

## Settings

`GET /v1/settings` returns `operational`, `environment` and `editorial_models`. The catalogue additions advertise the supported Claude model IDs and labels, then any API models: those listed by the last passed check of a saved API key, such as `api:anthropic/claude-sonnet-5-5` labelled "Claude Sonnet 5.5 (Anthropic API)". Existing Codex options are built into Night Studio.

Model identifiers in every request match `^[A-Za-z0-9][A-Za-z0-9._:/-]{0,159}$`. API models carry the `api:<provider>/` namespace, so they are never mistaken for a subscription CLI model. Saving an API model as `default_model` returns 409 unless its key is saved and its last check listed that model. API models are billed per token to the owner's key and are never used as a fallback for a subscription.

The model `as-picked` means no AI editor for that scan, time-range import or rescan, whatever the AI editor switch says: its picks render exactly as chosen, with no editor call at any stage (no selection, assessment or recording name). Such runs wait on no editor, so they are not counted in `waiting_runs` and are never moved by `move-waiting-runs`. When a pick has nothing sampled to cut from, it stops for the owner's review instead of asking an editor.

| `operational` field | Meaning | Bounds |
|---|---|---|
| `editorial_enabled` | Whether select/assess stages may call the editorial model | boolean |
| `editorial_naming` | Whether the AI editor names each recording when its scan finishes; default true | boolean |
| `live_enabled` | Whether ClipFarm checks watched channels and records them when live; default false (`CLIPFARM_LIVE_ENABLED`). Off, no channel is checked and no new recording starts; recordings already running drain once their observations go stale (about 3 minutes), and moments already pinned still finish | boolean |
| `default_model` | Model the UI preselects for new scans and time-range imports | model identifier |
| `editorial_runtime` | Runtime of the default model | registered runtime ID |
| `manual_max_clips` | Candidates kept per scan, and so clips producible from one scan | 1-200 |
| `max_running_scans` | Concurrent recording scans | 1-8 |
| `max_running_prepare`, `max_running_render`, `max_running_media` | Concurrent media stage slots | 1-64 each |

`environment` is read-only: `database` (host, port and name only), `api_token_configured`, `twitch_credentials_configured` (saved in the secret store), `secrets_key_state`, `storage_limit_bytes`, `upload_limit_bytes`, `editorial_runtime`, `detector_id` and `ranker_id`. It never includes secrets or local paths; change those in `.env` and restart.

`POST /v1/settings` accepts any subset of the `operational` fields. Unknown fields or out-of-range values return 422. Saved values override `.env` defaults until changed again; the worker and scanner apply them from their next claim and new scans use the current `manual_max_clips`.

Saving `default_model` also saves its editorial runtime. A mismatched explicit runtime or unsupported Claude model returns 409. Each submitted job records the runtime for its own model. Jobs picked later from a recording use the model saved when the scan was created, unless Settings has since moved the editor to another source (for example from Codex to Claude Code): then they use the current `default_model`, so picks never wait on an editor the owner stopped using.

`source_quality` (720, 1080, 1440 or 2160; default 1080, `CLIPFARM_SOURCE_QUALITY` in `.env`) is the tallest picture new scans and clip jobs fetch a recording at. A taller source keeps a 9:16 crop of 16:9 gameplay sharper but takes longer to download and render.

`default_clip_layout` accepts `auto` (editor chooses), `blur`, `fill`, `react`, `stack` or `custom:<layout id>` for a saved custom layout (404 when that layout does not exist). A non-null `clip_layout` on a recording overrides it. Read that field in `GET /v1/scans/{scan_id}` and set it with `POST /v1/scans/{scan_id}/layout` and `{"layout": "stack"}`. Sending `{"layout": null}` restores inheritance.

### Credentials

Provider credentials are pasted in Night Studio and stored encrypted; they are never read from `.env`. Each route is behind the owner token. No response carries a secret value.

`GET /v1/secrets` returns `key_state` (`ready`, `uninitialized`, `locked`, `mismatched` or `unavailable`), `key_message`, and `groups`. Each group has `group`, `label`, `configured`, `fields`, `managed`, `checked_at` and `check` (`{"ok", "message"}`). A field has `name`, `label`, `secret`, `configured`, and once saved `last_four` (only for values of 16 characters or more), `fingerprint` and `updated_at`. Non-secret fields such as the Twitch client ID also return `value`. Managed entries are values the backend obtains itself, such as the Twitch app token, and show only `expires_at`.

`POST /v1/secrets/{group}` takes `{"values": {"field": "value"}}`. Fields left out keep their stored value, so one credential can be replaced on its own; the full set is checked. The check runs before anything is written: a refused check returns 409 with a sentence such as "Twitch refused this client ID and secret." and stores nothing. Unknown groups return 404 and unknown body keys 422. Values must be printable characters without spaces, at most 512 characters.

| Group | Fields | Check | Managed |
|---|---|---|---|
| `twitch` | `client_id` (shown), `client_secret` | Obtain an app access token with the pair (client credentials flow), then one Helix read with it | `app_token`, renewed by the backend an hour before expiry or after Helix refuses it |
| `anthropic` | `api_key` | List the key's active models (no charge); at least one must accept images and structured output | `models`, the editor-capable models, refreshed by each check |
| `openai` | `api_key` | List the key's models; chat model families (`gpt-4` and later, `chatgpt-`, `o1` and later) are kept, and audio, realtime, image, search, embedding, moderation and legacy models are left out, because OpenAI's listing carries no capabilities | `models` |
| `openrouter` | `api_key` | The key endpoint must accept the key; then the public listing is filtered to models with image input and `structured_outputs` or `response_format` | `models` |
| `compatible` | `base_url` (shown, `http` or `https`), `api_key` (optional) | List the server's models. None is selectable yet: a model joins the catalogue only after it passes `POST /v1/editorial/probe` | `models` (discovered), `probed` (selectable) |
| `youtube` | `client_id` (shown, ends with `.apps.googleusercontent.com`), `client_secret` | The OAuth client of the owner's own Google Cloud project. Google's token endpoint is asked to redeem a made-up code: a real client is refused only for the code (`invalid_grant`), a wrong one as `invalid_client`. Nobody is signed in | none |

Model lists in `managed` entries return their JSON `value`; they are not secret. An optional secret field reports `empty: true` when it was saved blank, such as a local server with no key.

### API editors

API models run through their provider's SDK with the owner's key: `anthropic` through the Anthropic SDK, and `openai`, `openrouter` and `compatible` through the OpenAI SDK's chat completions with a JSON schema response format. The reply is validated against the editor's schema in code before use. Each call records its tokens (and OpenRouter's reported US-dollar cost) for the month. When a provider has a monthly token limit and this month's tokens reach it, the job waits with `waiting_quota` and the reason "Monthly API token limit reached", like an exhausted subscription; raise the limit and resume the account, or wait for the next month. An API editor never stands in for another provider.

`GET /v1/editorial/api-usage` returns `providers`: for each of `anthropic`, `openai`, `openrouter` and `compatible`, its `group`, admission `provider`, `label`, `calls`, `input_tokens`, `output_tokens`, `cost_usd` (null unless the provider reports it) and `monthly_token_limit` (null for none). Setting a limit for an unknown group is 404; a limit below 1 is 422.

`POST /v1/editorial/probe` costs one small model call and is never automatic. It returns `{"ok": true, "model", "message", "usage"}` when the model returned a valid decision, or `{"ok": false, "model", "message"}` with the provider's refusal; a passing compatible-endpoint model becomes selectable. A model not listed for a saved, checked key is 404.

A 409 with a key message (for example "This machine has no secrets key") means this machine cannot read the store; see [service setup](service-setup.md#stored-credentials).

### Custom layouts

Text styling, per `typography.title` and `typography.captions`:

| Field | Values | Default |
|---|---|---|
| `font` | A font ID from `GET /v1/layouts/fonts`: bundled, or `custom-<12 hex>` for an upload | `archivo-black` |
| `size` | Title 28-120, captions 40-140 canvas pixels. A title too long for its band, or a caption group too wide for the frame, shrinks to fit | 58, 84 |
| `color` | `#RRGGBB`. Title `null` is automatic: white above the picture, black or white by the band's shade | title `null`, captions `#FFFFFF` |
| `highlight` | Captions only: the word being said, `#RRGGBB` | `#FFE500` |
| `opacity` | 0-100 percent, for text, stroke and shadow | 100 |
| `bold`, `italic` | Booleans; bundled fonts have one weight, so bold thickens it | `true`, `false` |
| `letter_spacing` | -10 to 40 pixels | 0 |
| `case` | `as_written`, `upper` or `lower` | title `as_written`, captions `upper` |
| `stroke_color`, `stroke_width` | Outline colour and 0-16 pixels. Title width `null` is automatic: 6 above the picture, none in a band | `#000000`; title `null`, captions 7 |
| `shadow_color`, `shadow_opacity`, `shadow_offset` | Drop shadow colour, 0-100 percent and 0-12 pixels. Title offset `null` is automatic: 2 above the picture, none in a band | `#000000`, 61; title `null`, captions 3 |
| `align` | Title only: `left`, `center` or `right` | `center` |

Saving a layout whose fonts no longer exist returns 409. Uploaded fonts are kept on the API machine in `CLIPFARM_FONT_ROOT`; a font deleted later renders in the default font.

A custom layout is `{"name": "...", "spec": {...}}`; `name` is 1-80 characters and at most 50 layouts are kept. `spec` describes the 1080 x 1920 frame in canvas pixels:

| Field | Meaning |
|---|---|
| `version` | `1` |
| `background` | `{"kind": "blur" \| "fill" \| "color", "color": "#rrggbb"}`; `color` is required for, and only for, `color` |
| `panels` | 1-4 panels drawn in order, later on top: `source` (`gameplay`, `webcam`, or `region` with a normalized `region` of the source, at least 0.03 per side), `frame` (`x`, `y`, `width`, `height`, even pixels, at least 64 per side, inside the canvas), `fit` (`cover` crops to fill the frame, default; `contain` fits it whole), optional `border` (`width` 0-24 even pixels, `color`) |
| `band` | Optional title band: `y`, `height` (40-400 even pixels), `color`; the clip title is set in it, in white on a dark band |
| `captions` | `{"centre_y": 200-1800, "centre_x": 200-880}`: where spoken captions are centred; `centre_x` defaults to 540, the middle |
| `typography` | Optional `{"title": {...}, "captions": {...}}`, the text styling of the title and spoken captions. Layouts saved without it, or without a field, use the defaults, which are the original look |

Clip text is drawn only with the bundled fonts, copied beside each render's captions, so every machine renders the same face; a system font is never used. A title wider than its band wraps by the font's measured glyph width, shrinks (down to 28) until its lines fit the band's height, and is cut short with an ellipsis if even that cannot fit (at most three lines). A caption group too wide for the canvas at the chosen size shrinks to stay on one line. Built-in layouts use the default font at their original sizes.

Invalid descriptions return 422. `POST /v1/layouts/preview` accepts `{"spec": {...}, "scan_id": "...", "at_ms": 0}` and returns one 1080 x 1920 `image/png` frame with a sample title and caption in the layout's fonts and positions. With `scan_id` it uses that recording's newest clip footage at `at_ms` (clamped into the video) and its webcam box; without one, or before the recording has a clip, it draws on a bundled sample stream frame (a drawn drive with a minimap and the streamer's camera at x 0.75, y 0.05, width 0.225, height 0.3), whose camera fills webcam panels. On real footage, webcam panels without a known box show a neutral grey placeholder. 404 for an unknown recording; 409 when the frame cannot be rendered. Previews and frames render two at a time; a third concurrent request gets 429 with `Retry-After: 2`. `GET /v1/layouts/frame?scan_id=...&at_ms=0` returns the same source's untouched frame as `image/png` (the sample frame without `scan_id` or footage), so an editor can draw panels over it; the recording's webcam box comes from `GET /v1/scans/{scan_id}`. Layouts are returned with `id`, `name`, `spec`, `created_at` and `updated_at`. Deleting a layout returns recordings that chose it to the workspace default and a workspace default that named it to `auto`. Editing or deleting a layout never changes clips already rendered with it.

The preference applies to the next automated render, including previously queued clips that have yet to render. Facecam layouts use `fill` when usable webcam framing is unavailable. Completed revisions keep their rendered layout. Owner edits use the layout in the edit request. A run that renders with a custom layout copies its description into the run (`layout_spec` in the run's result); re-renders and owner edits that keep the layout use that copy, so later edits to the saved layout do not change it. `decision.layout` then holds the editor's own layout as the fallback, and an owner edit that picks another layout drops the custom one. A custom layout with a webcam panel uses `fill` when usable webcam framing is unavailable.

## Jobs

A run contains `id`, `source_id`, `source_metadata`, `stream_key`, `state`, `disposition`, `revision`, `rerenders`, nullable `current_revision_id`/`approved_revision_id`, command identity and timestamps. Source metadata preserves creator/original URL and registered artifact descriptors. Live sources additionally retain bounded `capture_context`. The jobs list and detail include the latest `editorial` verdict.

`GET /v1/jobs` accepts an optional `group` filter before pagination:

| Group | Runs |
|-------|------|
| `active` | Queued or running |
| `waiting` | Waiting for quota or authentication, or blocked |
| `failed` | Failed or expired |
| `passed` | Succeeded with disposition `reject` and no rendered revision |
| `done` | All other succeeded runs, plus cancelled runs |

`GET /v1/jobs/counts` returns an object keyed by these groups, with counts across all pages. A missing group has a count of zero. Both endpoints accept `profile_id` to scope the results to one streamer.

`GET /v1/jobs/{run_id}` also returns:

- `jobs`: stage `id`, `stage`, `revision`, `status`, `attempts`, `available_at`, `lease_until`, `created_at`.
- `invocations`: `id`, `job_id`, `state`, `created_at`, `finished_at`.
- `editorial`: the editor's latest verdict, or null before selection. `stage` is `select`, `assess` once the preview was assessed, or `as_picked` when the AI editor was off and the owner's pick was rendered as is. `outcome` is `keep`, `reject` or `needs_review` from selection, or `accept`, `reject`, `revise` or `needs_review` from assessment. `reason` is the editor's explanation and `concerns` lists concerns from selection. Display both as plain text. A selection of `needs_review` can still render a clip for owner review, preserving the verdict and its reason.
- `editorial_history`: every verdict the run has had, oldest first, in the same shape. `editorial` is its last entry, so a retry or a recut shows its new verdict while earlier reasons stay available.
- `passed_moment`: null outside the Passed group. `source_artifact_id` identifies the retained recording for playback through `GET /v1/artifacts/{id}`. `pass_job_id` identifies the pass to recover and is null if required material is unavailable.
- `pass_recovery`: the latest recovery request when present, including `action`, `pass_job_id`, `note` and `requested_at`.

Stages are `prepare`, `select`, `render`, `assess`. Run states include `queued`, `running`, `succeeded`, `failed`, `cancelled`, `expired`, `waiting_quota`, `auth_required`, `blocked`. A successful rejected candidate may have no rendered clip. Processing success, editorial assessment and owner approval are separate concepts.

Cancel/retry POSTs have no body. Cancel is harmless for already cancelled or succeeded runs; a successful run is left successful. Retry accepts failed/blocked/quota/auth states only, requires a retryable stage within its attempt budget and refuses unresolved invocations. It does not reset model-call accounting. Capture is controlled separately through watches.

### Recover a passed moment

`POST /v1/jobs/{run_id}/recover-pass` takes the current `pass_job_id` from job detail and one of these actions:

- `{"pass_job_id": 123, "action": "make_clip"}` queues a render of the saved moment as found with zero editor calls. The clip goes to Review marked “Made over the editor's pass.”
- `{"pass_job_id": 123, "action": "ask_again", "note": "The joke at 0:42 is the clip"}` queues a single editorial selection with the owner's note. The note must contain text and can be up to 1,000 characters. This action uses the existing editor and source invocation budget. If it produces a clip, it goes straight to owner Review.

Either action returns HTTP 202 and the existing run. Repeat requests for the same recovery reuse it. A changed pass, unavailable source evidence, or no available editor call returns 409. The last condition applies to `ask_again`, which also requires the AI editor to be enabled. A missing run returns 404.

## Clips, artifact playback and review

`GET /v1/clips` returns `run_id`, `state`, `disposition`, current/approved revision IDs, `artifact_id`, `decision`, `technical`, `assessment`, `created_at`. A rendered revision can appear before its run finishes assessment, so disable owner review until the run is `succeeded`.

`GET /v1/clips/gallery` returns the same summaries as `GET /v1/clips`. Gallery filters apply to all available clips before pagination. They can be combined:

| Parameter | Meaning |
| --- | --- |
| `q` | Case-insensitive literal title substring |
| `profile_id` | Exact streamer profile ID |
| `scan_id` | Only clips made from this recording scan's picked moments |
| `status` | `review` (completed and awaiting a decision), `approved`, `rejected`, `changes_requested`, or `other` |
| `publication` | `published` (published on at least one channel) or `not_published` |
| `rendered_from`, `rendered_before` | Inclusive start and exclusive end for the current revision's render time, as timezone-aware timestamps |
| `min_duration_ms`, `max_duration_ms` | Inclusive positive duration bounds, in milliseconds. Clips without a recorded duration are excluded when either bound is supplied |
| `sort` | `newest` (default) or `oldest`, by render timestamp and then by revision ID |

`GET /v1/clips/{run_id}` returns the revision pointers plus `revisions` and `reviews` arrays. Each revision includes an integer database `id`, zero-based `revision` number, artifact digest, decision, technical checks, optional assessment and creation timestamp. These two revision identifiers are different: submit the database `id` as `expected_revision_id`.

```json
{
  "expected_revision_id": 123,
  "action": "approve"
}
```

Allowed actions are `approve`, `reject`, `changes_requested`; extra request fields are rejected. Review requires a succeeded run and the exact current revision. A stale revision returns 409. The response is the review row: `id`, `run_id`, `revision_id`, `action`, `created_at`. Approval sets `approved_revision_id`; rejection/change requests clear it. A change request updates feedback state. Use the edit endpoint below to produce a revision. Review POSTs do not accept an idempotency key and repeated submissions append review records. There is no publishing endpoint.

`GET /v1/artifacts/{artifact_id}` serves only registered, nondeleted artifacts still present in storage. Rendered clips and recorded source windows use `video/mp4` with inline disposition. Other kinds use `application/octet-stream` as attachments. HTTP Range requests can return 206 with `Content-Range`. Invalid ranges can return 416.

Playback also requires the bearer header. A plain `<video src>` cannot add that header: the frontend needs an authenticated fetch/blob or a same-origin authenticated proxy, with Range handling appropriate for playback. Do not append the bearer token to the URL.

### Request changes and render a new version

Use `GET /v1/clips/{run_id}/edits` to populate the edit form. It returns `current_revision_id`, `can_edit`, `source_duration_ms`, `max_duration_ms`, `allowed_layouts`, `current_decision`, `webcam_box` (normalized `{x, y, width, height}` or null) with `webcam_box_scope` (`clip`, `recording` or null), timed `captions`, and up to 25 recent requests. The edit duration limit is 60 seconds for ordinary clips and 120 seconds for clips made over an editor pass, within the recorded source. When prepared source files are unavailable, it returns `can_edit: false`, `reason: "source_unavailable"` and the request history. The existing `changes_requested` review continues to record a decision. Use the edit endpoint to produce a revision.

Send `POST /v1/clips/{run_id}/edits` with an `Idempotency-Key` of 1-200 characters and the opened `expected_revision_id`. Supply at least one of the following fields.

| Field | Behavior |
|---|---|
| `start_ms`, `end_ms` | Trim in integer milliseconds relative to the retained source window. Omitted endpoints keep the base edit's values. |
| `layout` | `blur` (darkened blurred backdrop, gameplay raised) or `fill` (centre crop); `react` (facecam over the full scene) or `stack` (facecam, white title band, filled gameplay) when the source has usable framing evidence. |
| `title` | Replace the clip's title: one line of 1-100 characters. It appears in the title band of `stack` and custom layouts and names the clip in Night Studio. Clips rendered with the AI editor off start with the recording's name. |
| `caption` | Replace the post caption. An empty string clears it. |
| `captions` | Replace burned-in cues with an ordered array of up to 500 non-overlapping `{start_ms,end_ms,text}` entries in source-window coordinates. An empty array removes timed captions. |
| `notes` | Up to 2,000 characters of owner feedback stored with the request. A notes-only edit produces a new version with the same edit settings. |
| `webcam_box` | Where the streamer's camera is in this clip, normalized `{x, y, width, height}` with each side at least 0.03. It wins over the recording's box for this clip only, makes `react` and `stack` available, and later edits keep it unless they replace it. Use it when the streamer moved the camera during the stream. |

The response includes the edit request ID, `base_revision_id`, `job_id`, target revision number, state, attempts and `published_revision_id` when available. Poll the edit/job snapshot or refresh it on a stream change. A stale revision, concurrent edit, invalid trim, or different edit under the same key can return 409.

The worker validates and renders the requested settings without a model call. The prior video remains available while rendering or if the edit fails. On success the new version becomes current and requires its own approval. Earlier versions and their review records remain in history.

## Recording analytics and quality figures

`GET /v1/analytics/overview?start=2026-10-25&end=2026-11-24&timezone=Australia%2FSydney`
returns date-filtered recording scan analytics. The local start date is inclusive, the end
date is exclusive, and a range can span up to 366 days. The timezone defaults to UTC.
Optional `provider` (YouTube or Twitch, lowercase) and `profile_id` filter scans.

The response includes `current`, `previous` (the preceding range with the same number of
local days), `daily`, `streamers`, `scan_states`, `gaps`, `stages`, and `timings`.
Picks, renders and current approval follow the scan creation date. Render counts deduplicate
runs within each group. A shared run can appear in multiple daily or streamer groups.
Coverage counts analyzed intervals and planned scan duration. Timing summaries include
the sample count, median and p90 in milliseconds. Missing timing percentiles are null.
Stage counts report currently failed job slots and slots with more than one counted attempt.

`GET /v1/quality` returns historical figures for recording scan work. The response includes `scope: "recording_scans"` and the integer counts `recordings`, `candidates`, `picked_candidates`, `clips`, `reviewed_clips` and `approved_clips`.

| Field | Calculation |
|---|---|
| `pick_rate` | Candidates picked by the owner divided by candidates retained by the scanner |
| `approval_rate` | Approved clips divided by reviewed clips. Uses the latest owner review of each clip's latest rendered revision |
| `clips_per_recording` | Distinct runs with a rendered clip divided by scans with results, including scans with zero candidates |

Rates are fractions. Each division returns `null` when its denominator is zero. The cohort includes ready and no-candidate scans and partial scans with recorded coverage. Retired candidates (picks a rescan or a deleted job released) are left out of both figures and the analytics overview. A pick awaiting capacity counts as a pick. Revisions and shared runs do not multiply the clip count. Historical records remain in figures after file deletion. Standalone imports and live capture are outside this cohort.

## Pagination and events

| Route          | Query parameters                                       | Ordering and next page                                                |
| -------------- | ------------------------------------------------------ | --------------------------------------------------------------------- |
| `/v1/jobs`   | `limit`: 1-100, default 50; `before`: ISO datetime | Newest `created_at`, then ID; pass the last timestamp as `before` |
| `/v1/clips`  | Same limit; `before`: positive integer               | Current revision ID descending; pass the last `current_revision_id` |
| `/v1/scans`  | Same limit; `before`: ISO datetime, `before_id`: scan ID | Newest `created_at`, then ID; pass the last row's `created_at` and `id` together. `before` alone still works but can skip recordings that share a timestamp |
| `/v1/scans/library` | Same limit; `cursor_at`: timestamp, `cursor_id`: scan ID | Pass the last `created_at` and `id` together, with the same filters and sort |
| `/v1/clips/gallery` | Same limit; `cursor_at`: timestamp, `cursor_id`: positive integer | Pass the last `created_at` and `current_revision_id` together, with the same filters and sort |
| `/v1/events` | Same limit; `before`: positive integer               | Event ID descending; pass the last `id`                             |

The jobs cursor compares timestamps strictly. Runs with identical timestamps at a page boundary can be skipped; the current API has no composite cursor. Watches are bounded by configured watch capacity and have no pagination. Live status returns at most 100 recent sessions, without a history cursor.

Events contain `id`, nullable `run_id`, `kind`, `data`, `created_at`. This history route reads older events using `before`.

### Dashboard change stream

`GET /v1/events/stream` returns `text/event-stream` with the usual owner bearer header. Use an authenticated streaming fetch or a proxy that supplies the header and forwards frames as they arrive. At most eight streams are open per API process; beyond that the API answers 429 with `Retry-After: 5`.

1. Open a fresh stream and wait for `event: ready`. It contains the starting cursor. Load the snapshots for the current screen while buffering any change frames that arrive.
2. Apply `event: change` frames as invalidation signals and refresh the affected data. The payload contains `kind` and may include `run_id`, `scan_id`, `candidate_id` or `event_id`.
3. Keep the last processed SSE `id`. Reconnect with that value in `Last-Event-ID` or `?after=`. The header takes precedence when both are supplied.

The SSE cursor is separate from the activity event ID. Committed job, review, settings and deletion events, scan progress, and candidate selection/admission changes drive the stream. Idle connections send a comment heartbeat about every 15 seconds and rotate after about 60 seconds. Discard the cursor and fetch fresh snapshots after a database reset. Process heartbeats and live-capture observations continue to use their status snapshots.

## Storage and deletion

`GET /v1/storage` returns `used_bytes`, `limit_bytes` and `available_bytes` for the artifact store. The usage includes physically retained artifacts and excludes database files, raw capture, model caches and work directories.

Routine completed-run cleanup retains passed moments and their referenced artifacts so the owner can inspect or recover them. Deleting the job releases those references. Jobs whose source was already cleaned up before this policy took effect may lack playback and recovery material.

**Archive.** Deleting a clip in Night Studio archives it: `runs.clip_archived_at` is set, and the clip leaves Review, the gallery, publishing, auto-publish and streamer clip counts, but keeps its files and history. `GET /v1/clips/{run_id}` still opens it, with `archived_at`, and reviews and edits are refused until it is restored. Only `DELETE /v1/clips/{run_id}` on an archived clip removes it for good and frees its space. Clearing rendered clips by date below still deletes for good.

`GET /v1/storage/clips/clear` accepts an optional timezone-aware `rendered_from` bound. It returns `clips`, `skipped_clips` for work in progress, a snapshot cutoff `rendered_before` and a revision-based `selection`. The bounds use each clip's current render date, with an inclusive start and exclusive cutoff. `POST` takes the same `rendered_from` (or null), `rendered_before` and `selection` after confirmation. A changed selection returns 409 and requires a fresh preview. The result includes `deleted_clips`, `skipped_clips` and the same reclamation counts as an individual deletion.

- Delete a clip to remove its rendered versions from the library while keeping the input and run history.
- Delete a standalone run to remove the run and release all its artifact references. When the run came from a recording scan pick, its moment is retired and the same window is offered again as a new candidate, since the old one's pick key still names the deleted run. Delete a recording scan to remove it and its exclusively linked runs. A shared run owned by another recording or a standalone import remains available when its recording is deleted.
- Deletion requires terminal work with no reserved or ambiguous invocation. Cancel active work or reconcile outstanding invocations before retrying a 409. Repeating a successful deletion is safe.

Deletion returns `deleted`, the relevant ID, and `reclaimed_bytes`, `reclaimed_artifacts` and `deferred_artifacts`. Recording deletion also returns `run_ids`. Shared artifacts are preserved. If reclaiming bytes must wait for a publisher or an open file handle, the item is hidden immediately and its unreferenced files can be reclaimed by running `clipfarm cleanup --apply`. A run retained after clip deletion exposes `clip_deleted_at`. Picking a recording candidate that points to a deleted run returns `status: "deleted"` for that candidate. Review and scan history stay available for aggregate figures.

## Account operations

`GET /v1/editorial/providers` returns a `providers` array for Codex and Claude. Each entry contains `provider`, `credential_mode` (`shared` or `dedicated`), `cli_version`, `pinned_cli_version`, `version_matches`, nullable `signed_in` and `plan_type`, `checked_at`, nullable `error_code`, registered `runtimes` and the provider's `admission` entry if it has one. A null `signed_in` means the CLI could not confirm status. The endpoint requires the owner bearer token.

`POST /v1/editorial/providers/{provider}/check` accepts `codex` or `claude`, returns a fresh entry and publishes an `editorial_provider_checked` event. Responses omit credential paths, account identifiers and CLI output.

`POST /v1/editorial/providers/{provider}/profile` accepts `{"credential_mode":"shared"}` or `{"credential_mode":"dedicated"}` and returns the refreshed provider entry. The worker uses the selection on its next model stage. An active or unresolved invocation returns 409. A switch preserves provider admission state and source budgets.

`GET /v1/editorial/providers/{provider}/usage` accepts `codex` or `claude`. It takes the current `credential_mode` query parameter and echoes it alongside `windows`. Each window includes `used_percent`, nullable `window_minutes` and nullable `resets_at`. Claude windows include a display `label` for the session, weekly or model-scoped limit. A null `windows` means usage could not be read. A profile mismatch returns 409. The limits cover the signed-in subscription, including usage outside ClipFarm on that account.

`GET /v1/agent/status` returns `default_provider`, `editorial_enabled` and a `providers` array. Each account entry contains `id`, `provider`, `state`, nullable `reason`/`reset_at`, `updated_at`, `active_invocations` (reserved or ambiguous), `unresolved_invocations` (ambiguous only) and `waiting_runs` (clip jobs bound to that editor that have not finished). The response also includes the default provider's account fields at the top level for existing clients. Account states include `ready`, `waiting_quota`, `auth_required` and `blocked`. These describe queue admission.

`POST /v1/operations/resume-account` has no body and accepts an optional `provider` query parameter, which defaults to the workspace's editorial provider. It resets that provider's account to ready and requeues its quota/auth waits only when it has no reserved or ambiguous invocation. With `retry_unresolved=true` the owner accepts that a request with an unknown outcome may run again: that provider's ambiguous invocations are recorded as failed and their blocked jobs are queued before the resume. A reserved (running) invocation still refuses the resume with 409. Reconciling one invocation with a stated outcome remains a CLI operation documented in [service setup](service-setup.md).

A quota failure that names a reset time (Codex reports, for example, "try again at Nov 29th, 2026 12:39 PM") records it as the account's `reset_at`, in the machine's local time zone. Codex's "You've hit your usage limit" sentence is a quota wait, not an ambiguous failure.

`POST /v1/operations/move-waiting-runs?provider=<from>` moves runs waiting on that provider to the editor chosen in Settings: the default model, its runtime and provider. A run moves only while it is `queued`, `waiting_quota`, `auth_required` or `blocked` and none of its editorial invocations is reserved, ambiguous or completed, so one clip is never judged by two editors. Each moved run's snapshot records the new `model` and `editorial_runtime`, and its waiting jobs are queued. Returns `{"moved": <count>, "provider": "<to>"}` and records a `runs_moved` event; 409 when the target is the same provider.

## Streamer profiles

Profiles group watches, recordings and clips under one creator identity. A watch or recording scan creates or reuses a profile by provider and channel when known, with creator name as a fallback. YouTube scans prefer the stable channel ID and can resolve the matching channel avatar. A third-party upload initially uses the uploading channel. `allowed_categories` remains a live game-category policy.

`GET /v1/streamers` returns profiles ordered by name, with channel, recording, clip and watch counts. The first linked channel supplies `provider`, `channel_id` and `handle`. The effective `avatar_url` uses the custom icon when present, then an available linked-channel avatar. `has_custom_avatar` identifies the override. `GET /v1/streamers/{profile_id}` adds `channels` with their link IDs, provider IDs and URLs, `watches`, and up to 50 recent `recordings`. Unknown profile IDs return 404.

`POST /v1/streamers` accepts `{"url": "...", "name": "..."}` and returns the new profile with HTTP 201. `url` is a public YouTube channel, video or Twitch link, resolved as for linking a channel. `name` is optional: when empty, the profile takes the channel's name, else its handle or ID. 422 when the link is not a public YouTube or Twitch link or the channel cannot be found. 409 when the channel already belongs to a streamer, naming them.

`POST /v1/streamers/{profile_id}` accepts `name` (1-200 characters) or `notes` (at most 2000 characters). Blank or null notes clear them. `POST /v1/streamers/merge` accepts `{"source_id": "...", "target_id": "..."}` and returns the target. Source channel links, watches, scans and runs move to the target. The target keeps its notes and custom icon and inherits either field when empty. The source row is deleted. Merging a profile into itself returns 409.

`POST /v1/streamers/{profile_id}/channels` accepts a public YouTube channel or video URL, or a Twitch channel or VOD URL, as `url`. Pass the existing link's `id` as `replace_id` to replace it. A channel already linked to another profile returns 409. Removing a link with `DELETE /v1/streamers/{profile_id}/channels/{channel_id}` stops auto-assignment for that channel until an owner links it again. Existing clip and recording assignments are preserved.

`POST /v1/streamers/{profile_id}/avatar` accepts `{"avatar": "data:image/webp;base64,..."}` up to 32,768 characters. Sending `{"avatar": null}` restores the detected icon or initials. The frontend crops and encodes uploaded images before sending them.

`POST /v1/scans/{scan_id}/streamer` requires `{"profile_id": "..."}` or `{"profile_id": null}` to attach or detach a recording. The owner's assignment persists throughout scanning. If multiple recordings reuse a clip job, the original recording controls its profile. Returns 404 if the scan or profile is missing.

Clip list rows include `profile_id`. Job `source_metadata.profile_id` matches the run column.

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

| Field                              | Constraints/default                                                                                |
| ---------------------------------- | -------------------------------------------------------------------------------------------------- |
| `provider`                       | Required: `youtube` or `twitch`                                                                |
| `channel_id`                     | Required: YouTube `@handle` or canonical `UC` ID; Twitch lowercase login; no full URL          |
| `creator`                        | Required nonblank name, at most 200 characters                                                     |
| `model`                          | Required model identifier, at most 100 characters                                                  |
| `enabled`, `candidate_enabled` | Strict booleans; default true                                                                      |
| `allowed_categories`             | At most 20 nonblank names, each at most 200 characters; empty permits any category on that channel |
| `online_poll_seconds`            | Strict integer 5-3600; default 60                                                                  |
| `offline_confirmations`          | Strict integer 1-10; default 2                                                                     |
| `transition_grace_seconds`       | Strict integer 0-3600; default 120                                                                 |
| `stale_after_seconds`            | Strict integer 10-7200; default 180                                                                |

Unknown fields are rejected. YouTube handles normalize to lowercase; canonical channel IDs retain case. Registration does not start an HTTP-owned recorder or confirm media access. Run the separate processes in [live setup](live-service.md).

`GET /v1/watches` and state updates return persisted watch rows: identity/config, authoritative `enabled`/`candidate_enabled`, `observed_state`, `observation`, observation/last-success/next-check timestamps, failure/transition counters, capture intent/reason, broadcast/public URL, creation/update timestamps and derived `stale`.

`POST /v1/watches/{watch_id}/state` requires `enabled` and optional `scope`, default `capture`:

```json
{"enabled": false, "scope": "candidates"}
```

Scope `candidates` pauses new proposals while capture continues and existing pins can finish. Scope `capture` changes capture eligibility; coordinator/recorder draining is asynchronous. Disabling does not mean recording has already stopped. A missing watch returns 404. There is no delete-watch endpoint.

`GET /v1/live/status` returns:

| Field                                | Contents                                                                                            |
| ------------------------------------ | --------------------------------------------------------------------------------------------------- |
| `capacity`                         | `recorder_slots`, `node_slots`; configured limits, not guaranteed throughput                    |
| `capture_policy`                   | Segment, rolling retention, byte/window and shutdown limits                                         |
| `observer`                         | `owner_id`, `updated_at`, `lease_until`, derived `active`                                   |
| `watches`                          | Watch rows described above                                                                          |
| `sessions`                         | Up to 100 recent session rows plus `capture` aggregates and nullable persisted `detector` state |
| `chat_capability`, `chat_reason` | `anonymous_live_chat`, `read_per_session`; each session's `chat` says whether its chat is read   |

Session fields include `id`, `watch_id`, `provider`, `broadcast_id`, `original_url`, creator/model, `state`, `reason`, node, epoch, lease deadline and timestamps. `chat` has `availability` (`available`, `unavailable`, `unknown`), `reason`, `source` (`twitch_irc` or `youtube_live_chat`), `observed_through` and `late_messages`; before the reader starts it is `{"availability": "unknown", "reason": "chat_not_started"}`. A recording session's `reason` is `recording` (it was `recording_chat_unavailable` before chat was read). Session states are `pending`, `recording`, `draining`, `ended`. `capture.segments` contains count/bytes/earliest/latest bounds; `capture.windows` contains state/count groups. Detector state includes producer, bounded baseline, processing watermark, last proposal and issue. Do not treat its internal arrays as a calibrated highlight score.

A watch's `observation` also carries `viewers` and `started_at` when the platform reports them (YouTube's concurrent viewers and stream start through yt-dlp; Twitch Helix `viewer_count` and `started_at`), else null. A watch and the session it starts carry `automation`: the rule that decided to record (`rule_id`, `version`, `name`, `actions`), or null when the profile is not automated.

Observe provider freshness, recorder lease and actual media progress separately. Unknown is not offline; missing chat is not quiet chat. `capture_context.start_ms/end_ms` are session-relative, not verified original-broadcast offsets. See [the frontend handoff](archive/frontend-backend-handoff.md) for display semantics.

## Automations

Automation hooks onto streamer profiles. An automated profile is observed on every channel linked to it, and its **rules** decide which live streams are recorded. A profile that is not automated keeps its watch's own `enabled` and `allowed_categories`.

`POST /v1/automations/profiles/{profile_id}` takes `{"enabled": true}`. Turning a profile on creates a watch for each linked channel that has none (named after the profile, with the `default_model` setting) and enables the others; turning it off disables them, so recordings drain as for `POST /v1/watches/{watch_id}/state`. It returns the same body as `GET /v1/automations`: `profiles` (profile id to whether automation is on) and `rules`. 404 for an unknown profile; 409 when the watch capacity is exhausted.

A rule is validated data:

```json
{
  "name": "GTA evenings",
  "profile_id": "a-profile-id",
  "enabled": true,
  "conditions": {
    "platforms": ["twitch"],
    "categories_include": ["Grand Theft Auto VI"],
    "categories_exclude": [],
    "title_includes": [],
    "title_excludes": ["rerun"],
    "days": [4, 5, 6],
    "start_hour": 18,
    "end_hour": 2,
    "timezone": "Australia/Sydney",
    "min_viewers": 500,
    "min_minutes_live": 10
  },
  "actions": {
    "record": true,
    "clip_mode": "editor",
    "clips_per_hour": 6,
    "review": "owner",
    "publish_channel_ids": []
  }
}
```

| Field | Rule |
|---|---|
| `name` | 1-80 characters, spaces collapsed |
| `profile_id` | A streamer profile, or null for every automated profile; 404 when unknown |
| `conditions` | Every condition that is set must hold; an empty object matches any live stream. Word and category lists hold at most 20 entries of at most 100 characters, matched without case (categories exactly, titles by containing the word). `days` run from 0 (Monday) to 6; `start_hour` 0-23 and `end_hour` 1-24 come together, read in `timezone`, and a window that ends before it starts runs past midnight. `min_viewers` and `min_minutes_live` fail when the platform did not report viewers or a start time |
| `actions.record` | Whether a matching stream is recorded; false keeps it observed only |
| `actions.clip_mode` | `editor`, `deterministic` or `proposals` |
| `actions.clips_per_hour` | 1-60, default 6 |
| `actions.review` | `owner` or `editor` |
| `actions.publish_channel_ids` | Up to 20 publishing channel ids |

Only `record` acts today. The other actions are kept with each recording (`capture_sessions.automation`) for the clipping, review and publishing phases of the [live clipping plan](live-clipping-plan.md). Unknown fields are rejected with 422.

On each live observation of an automated profile, rules for that profile come first and rules for every profile after, each group in `position` order; the first enabled rule that matches decides. No match leaves the stream observed only, with `intent_reason` `no_rule_matched`; a matching rule with `record: false` gives `rule_skips_recording`. Each change to a rule raises its `version`. A rule row has `id`, `name`, `profile_id`, `position`, `enabled`, `conditions`, `actions`, `version`, `created_at` and `updated_at`.

`POST /v1/automations/rules/order` takes `{"rule_ids": [...]}` listing every rule exactly once (409 otherwise) and returns the rules in their new order. Merging two streamers moves the source's rules and automation to the target.

## Publishing

Approved clips are uploaded to connected YouTube channels, TikTok accounts, Facebook Pages and Instagram professional accounts by a separate `publisher` process that `clipfarm start` supervises. Routes never return a refresh token, an access token, an upload session or a client secret. Setup is in [service setup](service-setup.md#publish-to-youtube) (YouTube) and [other platforms](service-setup.md#publish-to-tiktok-instagram-and-facebook); the design is in [the publishing plan](publishing-plan.md).

### Channels

`GET /v1/publishing/channels` returns:

- `clients`: `{"clipfarm": bool, "own": bool}`, whether ClipFarm's Google project (from `.env`) and the owner's own project (the `youtube` credential group) are set up.
- `platforms`: `{"tiktok": bool, "meta": bool}`, whether the owner's TikTok and Meta apps (the `tiktok` and `meta` credential groups) are saved.
- `daily_cap`: uploads allowed per Google project per quota day (`CLIPFARM_PUBLISHING_DAILY_CAP`, default 100).
- `channel_caps`: `{"youtube": N}`, uploads each YouTube channel may start in any 24 hours (`CLIPFARM_YOUTUBE_CHANNEL_DAILY_CAP`, default 10), kept under YouTube's own per-channel limit, which is lower for new or unverified channels. A new upload waits while its channel has reached it.
- `daily_caps`: posts allowed per quota key per day on each platform: `youtube` (the cap above, per Google project), `tiktok` 15, `instagram` 50 and `facebook` 30 (per account).
- `resets_at`: the next midnight Pacific time, when YouTube's daily quota resets.
- `channels`: each with `id`, `provider` (`youtube`, `tiktok`, `facebook` or `instagram`), `channel_id`, `title`, `avatar_url`, `client_mode` (`clipfarm` or `own`), `client_key`, `state` (`connected`, `reconnect_required` or `disconnected`), `paused_until` and `pause_reason` (set after YouTube reports its daily limit), `defaults`, `profile_ids` (streamers routed to it), `uploads_today`, `uploads_last_24h` (counted against `channel_caps`), `project_uploads_today`, `connected_at`, `checked_at`, `auto_publish_since` (null when auto-publish is off) and `sign_in_expires_at` (when Google ends the sign-in by itself, as it does after 7 days while the OAuth app is in Testing; null when it set no limit).
- `unconfirmed`: up to 20 uploads waiting for the owner to confirm, each with `id`, `run_id`, `title` and `channel_title`.

`POST /v1/publishing/{provider}/connect` (`youtube`, `tiktok` or `meta`) takes `{"client_mode": "clipfarm" | "own", "redirect_uri": "http://127.0.0.1:<port>/oauth/<provider>/callback"}`. `client_mode` matters only for YouTube; TikTok and Meta always use the owner's saved app. The redirect must be plain `http` on a loopback host with exactly that path; anything else is 409. It returns `{"url"}`, Google's sign-in page with PKCE (S256) and a single-use `state`, both expiring after 10 minutes. A mode that is not set up returns 409 with what to do.

`POST /v1/publishing/{provider}/callback` takes `{"code", "state"}` from the platform's redirect and returns `{"channels": [...]}`. An unknown, used or expired state returns 409. Connecting a channel again updates the same record. Per platform:

- **YouTube** requires the `youtube.upload` scope and a refresh token, reads the channel with `channels.list?mine=true` and stores the refresh token encrypted.
- **TikTok** (Login Kit for Desktop, PKCE with a hex SHA-256 challenge) requires `video.publish`, reads the account with `user/info` and stores the refresh token; TikTok replaces it on every refresh and the new one is saved at once.
- **Meta** (Facebook Login) exchanges the code for a long-lived user token and connects each Page the owner shared as a `facebook` channel and the Instagram professional account linked to each as an `instagram` channel. Each stores its Page token, which does not expire. A sign-in that shares no Page is refused.

`POST /v1/publishing/channels/{id}` takes any of `auto_publish` (boolean), `defaults` (`{"visibility": "private" | "unlisted" | "public", "description_template", "tags"}`) and `profile_ids`. A streamer routes to one channel: listing it here moves it from any other. `{caption}` (the editor's description of the clip, or its title when the editor was off), `{hashtags}` (the editor's hashtags, at most three), `{title}`, `{creator}` and `{source_url}` in the template are filled in. The default template is `{caption}`, a blank line, then `#Shorts` and `{hashtags}`; `#Shorts` is never repeated from the editor's hashtags.

`DELETE /v1/publishing/channels/{id}` asks the platform to revoke the token (Google and TikTok; a Meta Page token is removed by the owner in their Facebook settings), deletes the stored copy whatever Google answers, cancels uploads that had not started, marks uploads already in flight `unconfirmed` and removes its routing. The channel's YouTube data goes at once: it stays listed as `disconnected` (its publications refer to it) with the title "Disconnected channel", no avatar and `channel_id` `removed-<id>`. Connecting the same channel again makes a new record.

### Publications

`GET /v1/clips/{run_id}/publish-draft` returns `revision_id` (the approved revision), `suggested_channel_id` (from routing, or null), `attribution` (the credit line), `drafts` (per connected channel: `channel_id`, `provider`, `visibility_options` and `metadata` built from its defaults) and `channel_ids_used` (channels that already have this revision). TikTok, Facebook and Instagram drafts use the description as the caption (cut to 2,200 characters), have no tags, and start from `{caption}` and `{hashtags}` without `#Shorts`; Facebook and Instagram are public only, TikTok starts at private ("Only me"). A clip without an approved revision returns 409.

A draft's description is the channel's template followed by the credit line, all editable. Its tags are, in order and without repeats, the channel's default tags, the streamer profile's name and the tags the editor suggested, cleaned (no `#`, `<` or `>`) and cut to YouTube's limits. The editor suggests `tags` and `hashtags` in the same call that chooses the cut, as part of its decision; decisions made before that have none.

`POST /v1/publications` takes:

```json
{"idempotency_key": "a-random-key", "allow_other_channel": false,
 "items": [{"run_id": "...", "revision_id": 12, "channel_id": 3,
            "metadata": {"title": "...", "description": "...", "tags": ["gta"], "visibility": "private"}}]}
```

It returns `{"queued": [...], "refused": [{"run_id", "reason"}]}`. With one item a refusal is 409 instead. Rules:

- Only the clip's approved revision can be queued, and the publication keeps that revision's artifact digest, so a later edit never changes what is uploaded.
- Metadata follows YouTube's limits: title 1-100 characters, description up to 5000, at most 30 tags adding up to 500 characters, no `<` or `>`. Category is Gaming (20) and the video is declared not made for kids.
- The metadata is uploaded exactly as sent: nothing is added to the description after the owner submits it, as YouTube's developer policies require. The draft places the credit line (`Clip from <creator>'s stream: <original URL>`) in the description for the owner to keep.
- TikTok, Facebook and Instagram take the description as the caption, up to 2,200 characters; their tags are dropped. The visibility must be one the platform offers: Facebook and Instagram are public only; TikTok maps `private` to "Only me", `unlisted` to friends (or followers) and `public` to everyone, among the options its `creator_info` returns for the account.
- The same revision goes to the same channel once (a cancelled publication does not count). Sending it to a second channel on the same platform needs `allow_other_channel: true`, because reused-content policies target networks posting the same clips; one channel on each platform needs nothing extra.
- Each item's key is `<idempotency_key>:<run_id>:<channel_id>`; repeating a request returns the existing publication.
- An item's optional `publish_at` (from now up to six months ahead) holds the upload in `queued` until then; it is kept in `scheduled_for`. ClipFarm does the waiting, so it works for any project.

**Auto-publish.** With `auto_publish` on, a channel's publisher queues every clip whose approval came after it was switched on, for streamers routed to that channel, with that channel's draft metadata and the key `auto:<revision_id>`. A revision already sent anywhere, or cancelled by the owner, is never queued again. Switching it off and on again starts from the new time.

A publication has `id`, `run_id`, `revision_id`, `artifact_id`, `channel_id`, `metadata`, `state`, `attempts`, `available_at`, `size_bytes`, `bytes_sent`, `final_chunk_sent`, `video_id`, `applied_privacy`, `private_locked`, `error_code`, `error_message`, `upload_started_at`, `processing_since`, `published_at`, `scheduled_for`, `public_url` (the post's own link on TikTok, Facebook or Instagram; TikTok gives one only for public posts once moderation passes), `created_at` and `updated_at`; a clip's list and `GET /v1/publications` add `channel_title`, `channel_avatar_url` and `channel_provider`; `GET /v1/publications` also adds `clip_title`. For an Instagram post, `video_id` becomes the published media's ID. `GET /v1/clips` and the gallery add `published` to each clip, `published_on` (the platforms it is published on, such as `["tiktok", "youtube"]`) and `publishing` (an upload is queued, uploading or processing).

| State | Meaning |
|---|---|
| `queued` | Waiting for the publisher, a connected channel and quota |
| `uploading` | Sending over a resumable session (YouTube 8 MiB chunks; TikTok 10 MB chunks or the whole file up to 64 MB; Meta the whole file); `bytes_sent` shows progress |
| `processing` | Uploaded; the platform is processing it. Checked every 30 seconds for up to 2 hours. Facebook Reels are published when the upload finishes; Instagram's container is published from here once it is ready |
| `published` | Done. `applied_privacy` is what YouTube applied; `private_locked` is true when public or unlisted was asked for and YouTube kept it private. Before 2 November 2026 YouTube did this to every upload from an unaudited project; it now keeps the chosen visibility, so this happens only when the channel's own settings hold a video private |
| `failed` | Refused for good (metadata, a rejected or duplicate video, a missing file) or unreachable after 10 tries; `error_message` says why |
| `cancelled` | Called off by the owner, or by disconnecting the channel before the upload started |
| `unconfirmed` | ClipFarm cannot prove whether a video was made: the session was lost, or the upload failed, after the last bytes were sent, or the platform still lists no such video (or has not published it) after 2 hours. It never uploads a second copy by itself |

`POST /v1/publications/{id}/retry` requeues a `failed` publication as a fresh upload, and is refused while a video may already exist. Each new upload session counts against the day's cap again. Network failures count towards the 10 tries only until a chunk gets through. `/cancel` cancels a `queued` or `failed` one. `/confirm` resolves an `unconfirmed` one after the owner checks the channel: `{"published": true, "video_url": "..."}` records it as published (the link is optional; a YouTube link gives the video ID, a TikTok, Facebook or Instagram link must be on that site and is kept as `public_url`), `{"published": false}` queues a fresh upload. Each returns 409 when the publication has moved on.

The upload session URL is saved encrypted before any byte is sent. After a crash the publisher asks the session how many bytes it holds and continues. If the session expired before the last chunk was sent, no video exists and a new session starts; if it expired afterwards, the publication becomes `unconfirmed`.

YouTube's project quota (`quotaExceeded`, `dailyLimitExceeded`) pauses every channel of that Google project until the next Pacific midnight. YouTube's own per-channel upload limit (`uploadLimitExceeded`, lower for new or unverified channels) pauses only that channel, with `pause_reason` `channel_upload_limit`, and it tries again after 6 hours; TikTok's `spam_risk_too_many_posts` and Instagram's publishing limit pause that one account. A new upload also waits while its quota key's posts today reach its platform's entry in `daily_caps`. A refused or expired sign-in marks the channel `reconnect_required` and its uploads wait.

Dashboard events: `channel_connected`, `channel_disconnected`, `channel_reconnect_required`, `publishing_quota_reached` (with `resets_at`), `publication_queued`, `publication_published`, `publication_failed` and `publication_unconfirmed`.

## Errors

Errors normally use `{"detail":"..."}`. Handle status codes rather than displaying raw provider diagnostics.

| Status | Meaning                                                                        |
| ------ | ------------------------------------------------------------------------------ |
| 401    | Unauthorized; includes `WWW-Authenticate: Bearer`                            |
| 404    | Resource missing, no rendered clip yet, or unavailable artifact                |
| 409    | Conflicting command, stale review, exhausted policy or invalid admission state |
| 413    | Request body too large                                                   |
| 416    | Unsatisfiable artifact byte range                                              |
| 422    | Invalid fields/query/body; input values are not echoed                         |
| 503    | Database readiness failure or generic unexpected service failure               |

For reads, show a recoverable unavailable state. Retry imports with the same command identity when the prior outcome is uncertain. Review requests append records, so refresh state before resubmitting. Do not blindly retry state conflicts or reset budgets.
