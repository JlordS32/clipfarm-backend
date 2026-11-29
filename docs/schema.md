# Database schema

Current PostgreSQL schema after migrations 001-025. This document is a source of truth for table meaning, ownership and allowed values. The executable source is [the migrations](../src/clip_factory/infrastructure/migrations).

## Migrations

`Database.migrate()` in [database.py](../src/clip_factory/infrastructure/database.py) applies every `*.sql` file in `infrastructure/migrations/` in filename order, under an advisory lock, recording each as `schema_migrations.version` (1-based position). Version numbers come from position, so:

- Never edit, rename, reorder or delete an applied migration. Add a new, higher-numbered file instead.
- `/health/ready` reports ready only when the applied count and latest version both equal the number of migration files.

| Version | File                            | Adds                                                                                |
| ------- | ------------------------------- | ----------------------------------------------------------------------------------- |
| 1       | `001_initial.sql`             | Queue, runs, artifacts, clip revisions, reviews, account state, invocations, events |
| 2       | `002_submission_commands.sql` | Submission idempotency and run deduplication index                                  |
| 3       | `003_retention.sql`           | Artifact tombstones (`artifacts.deleted_at`)                                      |
| 4       | `004_streamers.sql`           | Watched channels, observer leadership, capture sessions                             |
| 5       | `005_capture.sql`             | Retired-session cleanup marker, capture segments and windows                        |
| 6       | `006_live_signals.sql`        | Persisted live detector state                                                       |
| 7       | `007_recording_scans.sql`     | Manual recording scans and their candidates                                         |
| 8       | `008_app_settings.sql`        | Owner-editable operational settings                                                 |
| 9       | `009_process_heartbeats.sql`  | Scanner and worker heartbeats                                                       |
| 10      | `010_recording_names.sql`     | Owner-given recording names                                                         |
| 11 | `011_clip_edit_requests.sql` | Owner edit records tied to a base revision and render job |
| 12 | `012_owner_deletion.sql` | Soft deletion markers and linked-run lookup index |
| 13 | `013_dashboard_changes.sql` | Transactional dashboard change feed with commit-ordered cursors |
| 14 | `014_recording_webcam_box.sql` | Webcam box shared by every clip of a recording |
| 15 | `015_recording_clip_layout.sql` | Per-recording layout preference and dashboard change events |
| 16 | `016_streamer_profiles.sql` | Streamer profiles and links from watches, scans and runs |
| 17 | `017_streamer_channels.sql` | Streamer channels with handle, name and avatar |
| 18 | `018_scan_signal_fusion.sql` | Per-second scan audio levels, scan signal availability and fused candidate scores |
| 19 | `019_scan_signal_lanes.sql` | Downsampled signal lanes for the recording page |
| 20 | `020_chat_replay_progress.sql` | Chat replay download progress while a scan ranks |
| 21 | `021_custom_layouts.sql` | Owner-designed clip layouts; recordings may choose one |
| 22 | `022_retired_candidates.sql` | `retired` candidate state for picks a rescan released |
| 23 | `023_account_state_per_provider.sql` | Editorial provider on runs and invocations, with independent account admission |
| 24 | `024_editorial_credential_mode.sql` | Persist the owner's chosen credential mode per provider |
| 25 | `025_scan_editorial_models.sql` | Preserve scan creation identity and the model of a pick awaiting admission |
| 26 | `026_scan_thumbnail.sql` | Provider still for a recording |
| 27 | `027_stored_secrets.sql` | Encrypted owner credentials and the master key check |
| 28 | `028_api_usage.sql` | Tokens and calls per API editor provider per month, and monthly limits |
| 29 | `029_clip_webcam_box.sql` | A webcam box set for one clip, kept with the edit that rendered it |
| 30 | `030_recording_name_origin.sql` | Who named a recording: the owner, the stream's title or the AI editor |
| 31 | `031_publishing.sql` | YouTube channels, sign-in attempts, streamer routing and publications; numbered secret names; the `publisher` process role |
| 32 | `032_channel_sign_in_expiry.sql` | When a channel's Google sign-in ends by itself (7 days for an OAuth app in Testing) |
| 33 | `033_publishing_schedule.sql` | Scheduled uploads and per-channel auto-publish |
| 34 | `034_clip_archive.sql` | `runs.clip_archived_at`: deleted clips wait in an archive until restored or purged |
| 35 | `035_scan_source_quality.sql` | `recording_scans.source_quality`: the tallest picture (720, 1080, 1440 or 2160) a scan's picks are fetched at; NULL is 1080 |
| 36 | `036_more_platforms.sql` | TikTok, Facebook and Instagram channels (`tiktok`/`meta` sign-ins) and `publications.public_url` |
| 37 | `037_live_processes.sql` | `process_heartbeats.role` also allows `live` and `recorder` |
| 39 | `039_live_chat.sql` | `live_chat_state` and `live_chat_activity`: whether a session's live chat is read, and distinct chatters per second |
| 38 | `038_automations.sql` | `streamer_automation`, `automation_rules`, and `automation` on `watched_channels` and `capture_sessions` |

## Ownership

Each table has one owning feature that writes it. Other features go through the owner's public API, except where noted.

| Feature            | Tables                                                                                                                                                               |
| ------------------ | -------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `jobs`           | `streams`, `runs`, `jobs`, `submission_commands`, `invocations`, `account_state`, `events`, `artifacts`, `artifact_references`, `clip_revisions` |
| `clips`          | `reviews`; also updates `runs.approved_revision_id`/`disposition` for the reviewed revision and records events through `jobs.record_event`                   |
| `storage`        | Tombstones and deletes `artifacts` rows during retention                                                                                                           |
| `automations`    | `streamer_automation`, `automation_rules`; decides capture intent through the `CaptureGate` the observer passes to `streamers` |
| `streamers`      | `streamer_profiles`, `watched_channels`, `observer_leadership`, `capture_sessions`                                                                                                  |
| `capture`        | `capture_segments`, `capture_windows`; reads/marks `capture_sessions` only through the injected `SessionLedger` that streamers provides                      |
| `detection`      | `live_signal_state`, `live_chat_state`, `live_chat_activity`                                                                                                                                                |
| `scans`          | `recording_scans`, `scan_candidates`; queues production only through the `imports` manual video-link submission and reads run summaries through `JobQueue`        |
| `settings`       | `app_settings`; records `settings_updated` events through `jobs.record_event`                                                                                     |
| `processes`      | `process_heartbeats`                                                                                                                                                |
| `infrastructure` | `schema_migrations`                                                                                                                                                |

## Relationships

```mermaid
erDiagram
    streams ||--o{ runs : "stream_key"
    runs ||--o{ jobs : "run_id"
    runs ||--o{ submission_commands : "run_id"
    runs ||--o{ artifact_references : "run_id"
    artifacts ||--o{ artifact_references : "artifact_id"
    runs ||--o{ clip_revisions : "run_id"
    artifacts ||--o{ clip_revisions : "artifact_id"
    runs }o--o| clip_revisions : "current/approved_revision_id"
    runs ||--o{ reviews : "run_id"
    clip_revisions ||--o{ reviews : "revision_id"
    jobs ||--o{ invocations : "job_id"
    runs ||--o{ events : "run_id (nullable)"
    watched_channels ||--o{ capture_sessions : "watch_id"
    capture_sessions ||--o{ capture_segments : "session_id"
    capture_sessions ||--o{ capture_windows : "session_id"
    capture_sessions ||--o| live_signal_state : "session_id"
    capture_sessions ||--o| live_chat_state : "session_id"
    capture_sessions ||--o{ live_chat_activity : "session_id"
    recording_scans ||--o{ scan_candidates : "scan_id"
    recording_scans ||--o{ scan_audio_levels : "scan_id"
    streamer_profiles ||--o{ watched_channels : "profile_id"
    streamer_profiles ||--o| streamer_automation : "profile_id"
    streamer_profiles ||--o{ automation_rules : "profile_id"
    streamer_profiles ||--o{ streamer_channels : "profile_id"
    streamer_profiles ||--o{ recording_scans : "profile_id"
    streamer_profiles ||--o{ runs : "profile_id"
```

`capture_windows.source_id`/`run_id`, `invocations.source_id` and `scan_candidates.run_id` are soft references without foreign keys.

## Processing queue (`jobs` feature)

### `streams`

Fair-scheduling key per source stream (creator for saved sources, canonical URL for video links).

| Column         | Type                               | Notes                                      |
| -------------- | ---------------------------------- | ------------------------------------------ |
| `stream_key` | text PK                            |                                            |
| `last_claim` | timestamptz, default `-infinity` | Claim orders by this so streams take turns |

### `runs`

One processing request for one source and pipeline snapshot.

| Column                         | Type                               | Notes                                                                                                                                                              |
| ------------------------------ | ---------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `id`                         | text PK                            | UUID                                                                                                                                                               |
| `idempotency_key`            | text, unique                       | First submission key; later keys live in `submission_commands`                                                                                                   |
| `source_id`                  | text                               | Source manifest artifact digest, or a video-link window hash                                                                                                       |
| `source_metadata`            | jsonb                              | Source manifest (credit, media artifact, optional `capture_context`, `artifacts`) or `video_link` (plus `origin` with `scan_id`, `candidate_id`, `anchor_ms` for scan picks); `prepare` merges `fetched_source`; `profile_id` is copied here as well as the column |
| `snapshot`                   | jsonb                              | Pipeline configuration snapshot (`pipeline_version`, model, component IDs, limits, package versions); validated against the installed pipeline before each stage |
| `editorial_provider`         | text FK `account_state.provider`  | Resolved from the submitted editorial runtime. Existing runs are assigned to Codex |
| `context`                    | jsonb, default `{}`              | Accumulated stage results                                                                                                                                          |
| `stream_key`                 | text FK `streams`                |                                                                                                                                                                    |
| `profile_id`                 | text FK `streamer_profiles`, null | Copied from the scan, watch or creator credit so clip and job lists can filter without joining scans |
| `state`                      | text, default `queued`           | See [run and job states](#run-and-job-states)                                                                                                                       |
| `disposition`                | text, null                         | Latest editorial or review outcome, see [dispositions](#dispositions)                                                                                               |
| `rerenders`                  | integer, default 0                 | Reserved rerender budget, capped by `QueuePolicy.max_rerenders`                                                                                                  |
| `revision`                   | integer, default 0                 | Current render revision number                                                                                                                                     |
| `current_revision_id`        | bigint FK `clip_revisions`, null | Latest rendered revision                                                                                                                                           |
| `approved_revision_id`       | bigint FK `clip_revisions`, null | Set only by an `approve` review; cleared by a new render                                                                                                         |
| `created_at`, `updated_at` | timestamptz                        |                                                                                                                                                                    |

Indexes: `(created_at, id)`, `(source_id)`, unique `(source_id, md5(snapshot::text), stream_key)` so the same source and snapshot on one stream is one run.

### `jobs`

One stage attempt slot of a run. Stages run `prepare -> select -> render -> assess`, with an optional `assess -> render` revision.

| Column                                          | Type                                                     | Notes                                                                                     |
| ----------------------------------------------- | -------------------------------------------------------- | ----------------------------------------------------------------------------------------- |
| `id`                                          | bigint identity PK                                       |                                                                                           |
| `run_id`                                      | text FK `runs`                                         |                                                                                           |
| `stage`                                       | text, check `prepare`/`select`/`render`/`assess` |                                                                                           |
| `revision`                                    | integer                                                  | Unique with `(run_id, stage)`                                                           |
| `status`                                      | text, default `queued`                                 | See [run and job states](#run-and-job-states)                                              |
| `attempts`                                    | integer, default 0                                       | Incremented on claim; capped by `QueuePolicy.max_attempts`; quota/auth waits refund one |
| `available_at`                                | timestamptz                                              | Retry delay gate                                                                          |
| `lease_token`, `lease_until`, `worker_id` | text, timestamptz, text; null                            | Active lease; every write is fenced on token, `running` status and an unexpired lease   |
| `error`, `result`                           | jsonb, null                                              | Failure detail (`ambiguous` flag) or stage result                                       |
| `created_at`                                  | timestamptz                                              |                                                                                           |

Indexes: queued `(available_at, id)`, running `(lease_until)`, `(run_id)`.

### `submission_commands`

Maps every accepted idempotency key to its run, so a retried command returns the same run.

| Column              | Type             | Notes                                                            |
| ------------------- | ---------------- | ---------------------------------------------------------------- |
| `idempotency_key` | text PK          | Reusing a key for a different source/snapshot/stream is rejected |
| `run_id`          | text FK `runs` | Indexed                                                          |

### `invocations`

Durable reservation of one model call, made before the call starts.

| Column                          | Type                       | Notes                                                                   |
| ------------------------------- | -------------------------- | ----------------------------------------------------------------------- |
| `id`                          | bigint identity PK         |                                                                         |
| `source_id`                   | text                       | Counts toward `QueuePolicy.max_invocations_per_source`                |
| `job_id`                      | bigint FK `jobs`         |                                                                         |
| `provider`                    | text FK `account_state.provider` | Provider of the associated run |
| `lease_token`                 | text                       | Job lease that reserved it                                              |
| `workspace`                   | text                       | Attempt directory, private in API output                                |
| `state`                       | text, default `reserved` | `reserved`, `completed`, `failed`, `ambiguous`, `not_started` |
| `created_at`, `finished_at` | timestamptz                | `finished_at` stays null while ambiguous                              |

Unique partial index `invocation_account_slot` on `provider` enforces one active or unresolved call per provider. An `ambiguous` invocation blocks its provider until the owner reconciles it to `completed`, `failed` or `not_started`. The invocation budget counts all providers for the same source.

### `account_state`

One row per editorial provider gates that provider's model stages. The existing row and its state belong to Codex.

| Column         | Type                      | Notes                                                        |
| -------------- | ------------------------- | ------------------------------------------------------------ |
| `id`         | integer identity PK | Codex retains ID 1 |
| `provider`   | text, unique | Editorial provider ID |
| `credential_mode` | text, null | `shared` or `dedicated`. Null inherits the provider folder setting |
| `state`      | text, default `ready`   | `ready`, `waiting_quota`, `auth_required`, `blocked` |
| `reason`     | text, null                | e.g. `ambiguous_invocation`, `cancelled_invocation`      |
| `reset_at`   | timestamptz, null         | Provider-reported reset time when known                      |
| `updated_at` | timestamptz               |                                                              |

### `events`

Append-only audit log.

| Column         | Type                   | Notes                                                                                                                                                                                                                       |
| -------------- | ---------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `id`         | bigint identity PK     | API pages by descending ID                                                                                                                                                                                                  |
| `run_id`     | text FK `runs`, null | Null for account-level events                                                                                                                                                                                               |
| `kind`       | text                   | `submitted`, `claimed`, `completed`, `failed`, `cancelled`, `retried`, `expired`, `lease_expired`, `invocation_reserved`, `invocation_reconciled`, `account_state`, `account_resumed`, `runs_moved` (null `run_id`; `from_provider`, `to_provider`, `count`), `reviewed`, `settings_updated`, `scan_created`, `scan_restarted`, `scan_finished` (scan events have a null `run_id` and carry `scan_id`, `name`, for a restart `mode` (`resume` or `full`), and, when finished, `state`, `reason` and `moments`) |
| `data`       | jsonb, default `{}`  | Kind-specific detail such as stage, next stage or state                                                                                                                                                                     |
| `created_at` | timestamptz            |                                                                                                                                                                                                                             |

### `artifacts` and `artifact_references`

Database registration of content-addressed files in the artifact store. A file on disk is not a result until it is registered under an active lease.

`artifacts`:

| Column         | Type                              | Notes                                             |
| -------------- | --------------------------------- | ------------------------------------------------- |
| `id`         | text PK, check `^[0-9a-f]{64}$` | SHA-256 of the bytes                              |
| `size_bytes` | bigint, check `>= 0`            | Re-registration with a different size is rejected |
| `kind`       | text                              | `source`, `json`, `frame`, `video`        |
| `created_at` | timestamptz                       |                                                   |
| `deleted_at` | timestamptz, null                 | Retention tombstone; re-registration clears it    |

`artifact_references` (PK `run_id, artifact_id, purpose`, indexed by `artifact_id`): which run uses which artifact; `purpose` is `source` or the producing stage name. Retention keeps artifacts referenced by active runs, approved revisions or unresolved invocations.

### `clip_revisions`

One rendered clip per `(run_id, revision)`.

| Column          | Type                  | Notes                                                                   |
| --------------- | --------------------- | ----------------------------------------------------------------------- |
| `id`          | bigint identity PK    | Review commands must name this exact ID                                 |
| `run_id`      | text FK `runs`      |                                                                         |
| `revision`    | integer               | Unique with `run_id`                                                  |
| `artifact_id` | text FK `artifacts` | Rendered video                                                          |
| `decision`    | jsonb                 | Validated editorial edit (bounds, layout, title, caption, evidence IDs) |
| `technical`   | jsonb                 | Render validation result                                                |
| `assessment`  | jsonb, null           | Preview assessment written by `assess`                                |
| `created_at`  | timestamptz           |                                                                         |

## Review (`clips` feature)

### `reviews`

| Column          | Type                                                     | Notes                                                                           |
| --------------- | -------------------------------------------------------- | ------------------------------------------------------------------------------- |
| `id`          | bigint identity PK                                       |                                                                                 |
| `run_id`      | text FK `runs`                                         | Indexed with `id`                                                             |
| `revision_id` | bigint FK `clip_revisions`                             | Must equal the run's `current_revision_id`, and the run must be `succeeded` |
| `action`      | text, check `approve`/`reject`/`changes_requested` | `approve` sets `runs.approved_revision_id`                                  |
| `created_at`  | timestamptz                                              |                                                                                 |

## Streamer profiles (`streamers` feature)

### `streamer_profiles`

One owner-facing identity for a creator. Watches, recorded sources, and live capture jobs use linked provider identities when available. The normalized source name remains a fallback after a display-name edit. Merge transfers channel links, watches, scans and runs to the target before deleting the source profile.

| Column | Type | Notes |
|---|---|---|
| `id` | text PK | UUID |
| `name` | text, 1-200 characters | Owner-visible label |
| `name_key` | text, 1-600 characters | Original normalized lookup key, indexed and non-unique |
| `notes` | text, null, at most 2000 characters | Owner notes |
| `avatar_override` | text, null, at most 32,768 characters | Custom WebP data URL |
| `created_at`, `updated_at` | timestamptz | |

### `streamer_channels`

Stores one link per provider identity. YouTube links prefer a stable UC ID and can also retain a handle. Removing a link clears its profile reference and preserves the identity so scans respect the removal.

| Column | Type | Notes |
|---|---|---|
| `id` | text PK | UUID used by edit and remove commands |
| `profile_id` | text FK `streamer_profiles`, null | Null for owner-removed links |
| `provider`, `channel_id` | text | Unique together |
| `handle` | text, null | YouTube alias, unique when present |
| `name`, `avatar_url` | text, null | Public channel metadata |
| `created_at` | timestamptz | |

### `watched_channels`

Configured channel plus its latest observation and capture intent.

| Column                               | Type                                         | Notes                                                                                           |
| ------------------------------------ | -------------------------------------------- | ----------------------------------------------------------------------------------------------- |
| `id`                               | text PK                                      |                                                                                                 |
| `provider`, `channel_id`         | text                                         | Unique together                                                                                 |
| `config`                           | jsonb                                        | Validated `WatchConfig` (creator, model, category policy, `stale_after_seconds`, intervals) |
| `enabled`                          | boolean, default true                        | Observation and capture switch                                                                  |
| `candidate_enabled`                | boolean, default true                        | Candidate admission switch; recording can continue while paused                                 |
| `observed_state`                   | text, check `live`/`offline`/`unknown` |                                                                                                 |
| `observation`                      | jsonb                                        | Latest bounded provider fact                                                                    |
| `observed_at`, `last_success_at` | timestamptz, null                            | A watch is stale when `last_success_at` is older than `config.stale_after_seconds`          |
| `next_check_at`                    | timestamptz                                  | Due-watch scheduling, indexed where enabled                                                     |
| `failures`, `offline_count`      | integer                                      | Backoff and confirmed-offline counting                                                          |
| `transition_since`                 | timestamptz, null                            | Start of the current live/offline transition grace                                              |
| `capture_intent`                   | boolean                                      | Whether a recorder session should exist                                                         |
| `intent_reason`                    | text                                         | Public reason code, e.g. `not_observed`, `capture_disabled`                                 |
| `broadcast_id`, `original_url`   | text, null                                   | Current broadcast identity                                                                      |
| `created_at`, `updated_at`       | timestamptz                                  |                                                                                                 |
| `profile_id`                     | text FK `streamer_profiles`, null            | Auto-attached from the watch's creator and channel                                              |
| `automation`                     | jsonb, null                                  | The rule (`rule_id`, `version`, `name`, `actions`) that decided to record the current broadcast; kept through the end-of-stream grace |

### `observer_leadership`

Singleton row (`id = 1`) electing one observer. `owner_id`, `token` and `lease_until` form a fenced lease; observations are recorded only with the current token.

### `capture_sessions`

One recorder session per broadcast.

| Column                                        | Type                                                         | Notes                                                                                                                                                                                |
| --------------------------------------------- | ------------------------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `id`                                        | text PK                                                      | UUID                                                                                                                                                                                 |
| `watch_id`                                  | text FK `watched_channels`                                 | Unique with `broadcast_id`                                                                                                                                                         |
| `provider`, `broadcast_id`                | text                                                         | Unique together, so aliases cannot duplicate a broadcast                                                                                                                             |
| `original_url`, `creator`, `model`      | text                                                         | Attribution and editorial model copied from the watch                                                                                                                                |
| `state`                                     | text, check `pending`/`recording`/`draining`/`ended` |                                                                                                                                                                                      |
| `reason`                                    | text                                                         | Public status code, e.g. `awaiting_recorder`, `recording`, `transport_reconnect`, `storage_pressure`, `awaiting_materialization`, `capture_policy_stop` |
| `node_id`, `lease_token`, `lease_until` | null                                                         | Recorder ownership; capture and queue writes are fenced on this lease                                                                                                                |
| `epoch`                                     | integer, default -1                                          | Incremented on every recorder (re)start; media never concatenates across epochs                                                                                                      |
| `created_at`, `updated_at`, `ended_at`  | timestamptz                                                  |                                                                                                                                                                                      |
| `raw_cleanup_at`                            | timestamptz, null                                            | Set once a retired session has no pending windows and no raw media left                                                                                                              |
| `automation`                                | jsonb, null                                                  | The rule and version that started this recording, copied from the watch; null when its profile is not automated                                                                     |

Indexes: `(state, lease_until, created_at)` for claims; `(node_id, ended_at) WHERE state='ended' AND raw_cleanup_at IS NULL` for retired cleanup.

## Automations (`automations` feature)

### `streamer_automation`

One row per profile whose automation has been set: `profile_id` (PK, FK `streamer_profiles`, cascade), `enabled`, `created_at`, `updated_at`. Only profiles with `enabled` true have their live streams decided by rules.

### `automation_rules`

| Column | Type | Notes |
|---|---|---|
| `id` | text PK | UUID |
| `name` | text, 1-80 characters | |
| `profile_id` | text FK `streamer_profiles`, null, cascade | Null applies the rule to every automated profile; a streamer merge moves rules to the target |
| `position` | integer > 0 | Owner's order; profile rules are tried before rules for every profile |
| `enabled` | boolean | |
| `conditions`, `actions` | jsonb objects | Validated `Conditions` and `Actions`; see [the API](api.md#automations) |
| `version` | integer, default 1 | Raised on every update |
| `created_at`, `updated_at` | timestamptz | |

Index: `(profile_id, position)`.

## Capture buffer (`capture` feature)

### `capture_segments`

Closed media segments of the rolling buffer.

| Column                   | Type                                     | Notes                                                                             |
| ------------------------ | ---------------------------------------- | --------------------------------------------------------------------------------- |
| `session_id`           | text FK `capture_sessions`             | PK with `epoch`, `sequence`                                                   |
| `epoch`, `sequence`  | integer, check `>= 0`                  |                                                                                   |
| `start_ms`, `end_ms` | bigint, check `0 <= start_ms < end_ms` | Capture-relative timeline; segments of one session may not overlap                |
| `relative_path`        | text, unique                             | Path under the capture root, confined to the session directory                    |
| `anchor_utc`           | timestamptz                              | UTC wall time of `start_ms`; capture-relative, not an original-broadcast offset |
| `size_bytes`           | bigint, check `> 0`                    | Must match the file on append                                                     |
| `created_at`           | timestamptz                              |                                                                                   |
| `deleted_at`           | timestamptz, null                        | Set in the transaction; the file is unlinked only after commit                    |

Index: `(session_id, start_ms)`. Unpinned segments age out by `CapturePolicy.rolling_seconds` and `max_bytes`; segments overlapping a pending window are kept.

### `capture_windows`

Pinned source windows that protect segments until materialized or released.

| Column                         | Type                                                                          | Notes                                                                                                                                                |
| ------------------------------ | ----------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------- |
| `session_id`                 | text FK `capture_sessions`                                                  | PK with `candidate_key`                                                                                                                            |
| `candidate_key`              | text                                                                          | `CandidateKind` key: `signal-<epoch>-<at_ms>` for moment candidates, `analysis-<epoch>-<sequence>` for the single in-flight audio-analysis pin |
| `start_ms`, `end_ms`       | bigint                                                                        | At most `SOURCE_WINDOW_MAX_MS` (120 seconds)                                                                                                       |
| `state`                      | text, check `pending`/`materialized`/`missed`/`expired`/`discarded` | Only `pending` pins segments                                                                                                                       |
| `reason`                     | text, null                                                                    | e.g. `source_gap_or_expired`, `incomplete_postroll_at_end`, `admission_timeout`, `postroll_or_materializer_timeout`                          |
| `source_id`, `run_id`      | text, null                                                                    | Set when materialized into the queue                                                                                                                 |
| `evidence`                   | jsonb, default `{}`                                                         | Bounded signal evidence, at most `SIGNAL_EVIDENCE_MAX_BYTES` (16 KiB); `admission_state` marks a window waiting for queue capacity. Live moments carry `score`, `anchor_ms`, `chat` (`observed`/`unavailable`) and `selection`: `held` until ranked, then `selected` for materialization; windows without it count as selected |
| `created_at`, `updated_at` | timestamptz                                                                   | Pending windows expire after `CapturePolicy.window_max_age_seconds` without renewal                                                                |

Index: `(session_id, state)`.

## Live detection (`detection` feature)

### `live_signal_state`

One row per capture session holding the serialized `LiveSignalState` (rolling audio and chat baselines, processed position, active candidate, and `selection_through_ms`, the session time up to which held moments have been ranked). Updated under a per-session advisory lock so detection, ranking and materialization do not interleave.

### `live_chat_state`

One row per session whose chat reader has started: `availability` (`available`, `unavailable`, `unknown`), public `reason` (`chat_connecting` while `unknown`; `chat_connected` once the first message arrives; `chat_closed`, `chat_stalled`, `chat_ended`, `chat_unreachable`, `chat_unsupported`, `chat_failed`, `chat_storage_unavailable` or `chat_stopped` when unavailable), `source` (`twitch_irc`, `youtube_live_chat`), `producer`, `observed_through` (every second before it is closed), `late_messages` and `updated_at`. Cascades with its session.

### `live_chat_activity`

`(session_id, at_second)` primary key and `chatters` (real, at least 0): distinct chatters in the trailing 10 seconds, a reacting chatter counted twice. A missing second was not observed. Rows older than 30 minutes are pruned while the session records; the table cascades with its session.

## Manual recording scans (`scans` feature)

### `recording_scans`

The nullable `clip_layout` overrides the workspace layout for upcoming automated renders from this recording. Null inherits the workspace setting. Explicit values are `auto`, `blur`, `fill`, `react`, `stack` and `custom:<clip_layouts.id>`; a check constraint enforces the form, and the layout must exist when it is chosen.
One owner-requested scan of a public YouTube recording or Twitch VOD. The scanner retrieves mono audio excerpts chunk by chunk, never a full copy of the recording.

| Column | Type | Notes |
|---|---|---|
| `id` | text PK | UUID |
| `idempotency_key` | text, unique | Repeating the key returns the same scan; a different URL or model is rejected |
| `url` | text | Canonical recording URL |
| `model` | text | Editorial model assigned to new picks |
| `initial_model` | text, null | Original model for create-request replay, saved on the first rescan |
| `name` | text, null, 1-120 characters | Recording name; null falls back to the creator |
| `name_origin` | text, null, check | `owner` (typed in Night Studio), `stream` (the video's or stream's own title, set when the scan reads its metadata) or `editor` (the AI editor's name after the scan); automatic names never replace `owner`, and `editor` only replaces `stream` |
| `webcam_box` | jsonb, null | Normalized `{x, y, width, height}` webcam box for every clip of this recording; webcams do not move within a stream |
| `webcam_box_origin` | text, null, check | `detected` (first clip whose v3 estimate found the box) or `owner` (drawn by the owner; detection never overwrites it); null exactly when `webcam_box` is null |
| `state` | text, check | `queued`, `scanning`, `ready` (full coverage, candidates found), `no_candidates` (full coverage, none found), `partial` (some coverage missing), `failed` (no usable coverage), `cancelled` |
| `reason` | text, null | `recording_unavailable`, `media_unavailable`, `scan_time_limit`, `recording_length_limit`, `coverage_gaps`, `owner_cancelled` |
| `creator`, `duration_ms` | text, bigint; null | From the provider when the scan starts |
| `thumbnail_url` | text, null | Public still from the provider. Empty means a lookup found none. YouTube cards can still be built from the video id |
| `profile_id` | text FK `streamer_profiles`, null | Auto-attached from the recording's creator and channel when the scan starts; the owner can reassign it |
| `profile_assigned` | boolean, default false | Preserves an explicit owner assignment or detachment during scan initialization |
| `scan_end_ms` | bigint, null | End of the planned range: the recording duration capped by `ScanPolicy.max_recording_ms` (12 hours) |
| `scanned_through_ms` | bigint, default 0 | Resume checkpoint; everything before it is committed as coverage or a gap |
| `coverage` | jsonb, default `[]` | Scanned intervals as `[start_ms, end_ms]` pairs, contiguous chunks merged |
| `gaps` | jsonb, default `[]` | `{start_ms, end_ms, reason}` for chunks that could not be analyzed |
| `detector` | jsonb | Detector ID, score semantics, chunk size and policy used for this scan. Fused scans name the fusion stage with the audio detector under `audio` |
| `signals` | jsonb array, null | Signals the fusion stage tried when the scan finished: `name`, `family`, `producer`, `state` (`available`/`unavailable`), `reason`, and for chat `reaction_delay_ms` and, after a partial replay, `observed_until_ms`. Null for scans finished before fusion or whose audio was not stored per second |
| `signal_lanes` | jsonb object, null | `step_ms` and `lanes` (`name`, `family`, `unit`, `values`): each fused signal as at most 600 per-step peaks across the recording, null where unobserved; written with `signals`, cleared by a rescan |
| `chat_replay_through_ms` | bigint, null | Latest video offset in the chat replay downloaded so far, fenced on the scan lease; cleared by a rescan |
| `detector_state` | jsonb | Serialized `LiveSignalState`, so the rolling baseline continues across chunks and restarts |
| `open_candidate_id` | bigint, null | Candidate the next chunk may still extend |
| `candidate_floor_ms` | bigint, default 0 | End of the latest candidate; new windows start at or after it, so candidates never overlap even after a pick or eviction |
| `consecutive_failures` | integer | Unavailable chunks in a row; `ScanPolicy.max_consecutive_failures` stops the scan |
| `scan_elapsed_ms` | bigint | Accumulated scanning time, bounded by `ScanPolicy.max_scan_seconds` across restarts |
| `max_candidates` | integer, check `> 0` | `CLIPFARM_MANUAL_MAX_CLIPS` at creation |
| `suppressed_candidates` | integer | Weaker candidates dropped to stay within `max_candidates` |
| `worker_id`, `lease_token`, `lease_until` | null | Scanner lease; every chunk commit is fenced on it, and cancel clears it |
| `created_at`, `updated_at`, `finished_at` | timestamptz | |

Indexes: `(state, lease_until, created_at)` for claims and `(created_at, id)` for listing. At most `CLIPFARM_MAX_RUNNING_SCANS` scans hold live leases, enforced under a dedicated advisory lock.

### `scan_candidates`
Distinct moments proposed by a scan, and the owner's pick of each.

| Column | Type | Notes |
|---|---|---|
| `id` | bigint identity PK | Candidate ID used in picks |
| `scan_id` | text FK `recording_scans` | Indexed with `id` |
| `start_ms`, `end_ms` | bigint, check `0 <= start_ms < end_ms` | Original recording timestamps of the source window; candidates of one scan never overlap |
| `anchor_ms` | bigint, check within the window | Strongest signal in the window |
| `strength` | double precision | Peak audio rise in dB over the recording's rolling baseline; relative within the recording, not a highlight probability. Zero when the window had no audio rise |
| `evidence` | jsonb | `producer`, `kind` (`audio` while scanning, `fused` after fusion), `peak_rise_db`, `signals` (nominating signal count) and a human-readable `summary`; fused candidates add `nominated_by`, `agreeing_families` and `chat_words` |
| `score` | double precision, null | Fused score: reciprocal rank agreement across the recording's signals; relative within the scan, not a probability. Null until the scan is fused |
| `signals` | jsonb array, null | Per-signal breakdown: `name`, `family`, `producer`, `percentile`, `rank`, `contribution`, `nominated`, `peak_ms` |
| `preview_url` | text | Recording link opening at `start_ms` |
| `state` | text, check `available`/`requested`/`queued`/`retired` | `requested` = picked but waiting for queue capacity; `retired` = a pick a rescan released because it produced nothing usable, or whose job was deleted (the same window is then inserted again as a new `available` candidate). Retired rows are not listed or counted but keep `run_id`, so recording deletion still finds their runs |
| `reason` | text, null | Why a pick is waiting or was returned, e.g. `queue_capacity`, `submission_rejected` |
| `run_id` | text, null | Production run; stays set even if that run fails, is cancelled or needs review |
| `picked_model` | text, null | Editorial model captured when a moment is picked; backfilled for picks awaiting admission |
| `picked_at`, `queued_at`, `created_at`, `updated_at` | timestamptz | |

Partial index on `(picked_at, id) WHERE state='requested'` drives admission of waiting picks. While scanning, the cap keeps the strongest audio candidates and never evicts a picked one. When the scan finishes, the fusion stage replaces unpicked candidates with the fused pool; picked candidates keep their window and gain `score` and `signals`, and new candidates stay at least 30 seconds (`KEPT_MOMENT_CLEARANCE_MS`) from them. A rescan first retires queued picks whose run was skipped, failed, cancelled, expired or finished without a clip, or whose run or clip was deleted. Each pick submits with the idempotency key `scan:<scan_id>:<candidate_id>`, so repeated or concurrent picks converge on one run.

### `scan_audio_levels`

Per-second audio levels (dBFS) of each scanned chunk, committed with the chunk so a resumed scan keeps them. The fusion stage reads them when the scan finishes.

| Column | Type | Notes |
|---|---|---|
| `scan_id` | text FK `recording_scans` | Part of the primary key |
| `start_ms` | bigint, check `>= 0` | Chunk start; part of the primary key |
| `levels` | real[], 1-3600 values | One level per second from `start_ms`, covering only the analyzed part of the chunk |

## Custom layouts (`layouts` feature)

### `clip_layouts`

Owner-designed clip layouts. A run copies the description it renders with, so editing or deleting a layout never changes rendered clips.

| Column | Type | Notes |
|---|---|---|
| `id` | text PK | UUID; chosen as `custom:<id>` |
| `name` | text, 1-80 characters | Shown in layout pickers |
| `spec` | jsonb object | Validated `CustomLayoutSpec` (version 1): background, 1-4 panels, optional title band, caption position (`centre_y`, `centre_x`) |
| `created_at`, `updated_at` | timestamptz | |
| `deleted_at` | timestamptz, null | Soft delete; deleting resets recordings and the workspace default that chose it |

Partial index on `(lower(name), id) WHERE deleted_at IS NULL` for listing.

## Operational settings (`settings` feature)

### `app_settings`
Singleton row (`id = 1`) holding the owner's saved operational settings as JSON. Credentials live encrypted in `stored_secrets`; the database URL, storage folders and host/port stay in the process environment.

| Column | Type | Notes |
|---|---|---|
| `id` | integer PK, check `= 1` | |
| `settings` | jsonb | Only keys the owner saved, including `editorial_enabled`, `editorial_naming`, `editorial_runtime`, `default_model` and the scan and worker limits |
| `updated_at` | timestamptz | |

Effective settings are the `.env` defaults overlaid with saved keys; a key never saved keeps following `.env`. The API reads them per request; the worker and scanner re-read them before each claim, so a change applies to the next job without a restart. Runs keep their own configuration snapshot, so a change never alters work already queued. Each update records a `settings_updated` event listing the changed keys.

## Stored credentials (`credentials` feature)

Migration 027. Provider credentials encrypted with AES-256-GCM under a master key that never enters the database. See [the plan](api-keys-plan.md) for the design.

### `secrets_key_check`
Singleton row proving which master key sealed the secrets, without storing it.

| Column | Type | Notes |
|---|---|---|
| `id` | smallint PK, check `= 1` | |
| `key_version` | integer, at least 1 | Raised by each rotation |
| `fingerprint` | text | HMAC-SHA256 of a fixed label under the master key. A process whose key gives another fingerprint refuses to read or write |
| `created_at` | timestamptz | |
| `rotated_at` | timestamptz, nullable | |

### `stored_secrets`

| Column | Type | Notes |
|---|---|---|
| `name` | text PK, check `^[a-z]+\.[a-z0-9_]+$` | `group.field`, from the allow-list in code (for example `twitch.client_secret`), or a value owned by another feature under its own prefix, such as `publishing.channel_3_refresh` |
| `ciphertext` | bytea | AES-256-GCM, with `name` as associated data, so a row copied under another name does not decrypt |
| `nonce` | bytea, 12 bytes | Fresh for every write |
| `key_version` | integer | Master key version that sealed the row |
| `last_four` | text | Empty for values under 16 characters |
| `fingerprint` | text | First 8 hex characters of an HMAC of the value under the master key |
| `expires_at` | timestamptz, nullable | For backend-managed values such as the Twitch app token |
| `checked_at`, `check_result` | timestamptz, jsonb | Last provider check, `{"ok", "message"}` |
| `created_at`, `updated_at` | timestamptz | |

Saving a group writes every field and its managed values in one transaction, after the provider check passed. Renewal of a managed value takes a PostgreSQL advisory lock on its name, so one process renews it across machines.

## API editor usage (`editorial` feature)

Migration 028.

### `api_usage`

| Column | Type | Notes |
|---|---|---|
| `provider`, `month` | text, date; PK | Admission provider (`openai-api` and so on) and the first day of the UTC month |
| `calls` | integer | Calls that returned a response, including ones whose result was then refused |
| `input_tokens`, `output_tokens` | bigint | As reported by the provider |
| `cost_usd` | numeric(14,6), nullable | Only where the provider reports a charge (OpenRouter) |
| `updated_at` | timestamptz | |

### `api_token_limits`

| Column | Type | Notes |
|---|---|---|
| `provider` | text PK | |
| `monthly_tokens` | bigint, check `> 0` | Input plus output tokens allowed per UTC month. No row means no limit |
| `updated_at` | timestamptz | |

## Process heartbeats (`processes` feature)

### `process_heartbeats`
One row per running scanner, worker or publisher process, written every 10 seconds from a background thread.

| Column | Type | Notes |
|---|---|---|
| `instance_id` | text PK | The process's worker ID |
| `role` | text, check `scanner`/`worker`/`publisher` | Indexed with `last_seen_at` |
| `host`, `pid` | text, integer | Where it runs |
| `started_at`, `last_seen_at` | timestamptz | Online while `last_seen_at` is within 30 seconds |

A clean stop deletes the row; rows silent for 24 hours are pruned when status is read.

## Publishing (`publishing` feature)

Migration 031. Refresh tokens (`publishing.channel_<id>_refresh`), upload session URLs (`publishing.publication_<id>_session`) and PKCE verifiers (`publishing.attempt_<id>_verifier`) live encrypted in `stored_secrets`, never in these tables.

### `publishing_attempts`
One YouTube sign-in started from Night Studio. Rows a day past expiry are deleted when the next attempt starts.

| Column | Type | Notes |
|---|---|---|
| `id` | bigint identity PK | |
| `provider` | text, check `youtube` | |
| `state_digest` | text, unique, 64 hex | SHA-256 of the single-use `state`; the state itself is not stored |
| `client_mode` | text, check `clipfarm`/`own` | Which Google project's OAuth client signs in |
| `redirect_uri` | text, at most 200 | The loopback callback Google returns to |
| `expires_at`, `used_at` | timestamptz | Usable once, for 10 minutes |
| `created_at` | timestamptz | |

### `publishing_channels`

| Column | Type | Notes |
|---|---|---|
| `id` | bigint identity PK | |
| `provider`, `channel_id` | text; unique together | YouTube's channel ID |
| `title`, `avatar_url` | text | From `channels.list` at sign-in |
| `client_mode` | text, check `clipfarm`/`own` | |
| `client_key` | text | The Google project whose daily quota it spends: `clipfarm` or `own:<12 hex of the client ID's SHA-256>` |
| `state` | text, check `connected`/`reconnect_required`/`disconnected` | |
| `paused_until`, `pause_reason` | timestamptz, text | Set for every channel of a project when YouTube reports its daily limit |
| `defaults` | jsonb | `visibility`, `description_template`, `tags` |
| `auto_publish_since` | timestamptz, nullable | Migration 033. Clips approved from this time on are queued automatically; null when off |
| `sign_in_expires_at` | timestamptz, nullable | Migration 032. From Google's `refresh_token_expires_in`; null when the sign-in has no time limit |
| `connected_at`, `checked_at`, `updated_at` | timestamptz | |

### `publishing_routes`

| Column | Type | Notes |
|---|---|---|
| `profile_id` | text PK, FK `streamer_profiles` on delete cascade | A streamer routes to one channel |
| `channel_id` | bigint, FK `publishing_channels` on delete cascade | |

### `publications`
One approved revision sent to one channel.

| Column | Type | Notes |
|---|---|---|
| `id` | bigint identity PK | |
| `run_id`, `revision_id`, `artifact_id` | FKs | The exact approved revision and its digest at queue time |
| `channel_id` | bigint, FK `publishing_channels` | |
| `idempotency_key` | text, unique | `<request key>:<run>:<channel>` |
| `metadata` | jsonb | Title, description with the credit line, tags, visibility, category |
| `state` | text | `queued`, `uploading`, `processing`, `published`, `failed`, `cancelled` or `unconfirmed` |
| `attempts`, `available_at` | integer, timestamptz | Retries after network failures back off from 30 seconds to 30 minutes; ten fail it |
| `lease_token`, `lease_until`, `worker_id` | | Fencing: a publisher writes only while it holds the lease |
| `size_bytes`, `bytes_sent` | bigint | Upload progress |
| `final_chunk_sent` | boolean | True while the last bytes are in flight; a session lost then makes the publication `unconfirmed` |
| `video_id`, `applied_privacy`, `private_locked` | | What YouTube made and the privacy it applied |
| `error_code`, `error_message` | text | Owner-safe reason |
| `upload_started_at` | timestamptz | Counted against the project's uploads for the quota day |
| `scheduled_for` | timestamptz, nullable | Migration 033. When the owner asked for the upload to go out |
| `processing_since`, `published_at`, `created_at`, `updated_at` | timestamptz | |

A partial unique index allows one non-cancelled publication per revision and channel. Indexes cover due work (`available_at` for active states), a clip's publications and uploads started today.

## Owner edits and deletion

`clip_edit_requests` stores an identity ID, `run_id`, `base_revision_id`, unique `job_id`, `idempotency_key`, requested `changes` JSON, the validated `edit_decision` JSON, optional replacement `captions` JSON, the optional clip `webcam_box` JSON (normalized `x`, `y`, `width`, `height`) and `created_at`. A clip's `webcam_box` is the box its revision rendered with when the owner set one for that clip; later edits keep it unless they replace it, and it wins over the recording's box. The idempotency key is unique per run. The render output becomes a normal row in `clip_revisions`. The base revision and review records remain intact.

`recording_scans.deleted_at` and `runs.deleted_at` hide removed entities from active reads. `runs.clip_deleted_at` hides rendered versions while keeping the run and input. Deletion detaches artifact references and tombstones files with no remaining references. Files may be removed later when writes are no longer in flight. `scan_candidates_run_idx` supports linked-run lookup.

## Dashboard changes

`dashboard_changes` stores a numeric `cursor` primary key and a small `payload` JSON envelope. Deferred triggers mirror committed activity, scan progress and pick changes. A transaction-scoped advisory lock serializes cursor assignment so a reconnect cannot miss a lower cursor from a later commit. No connection is reserved for the lifetime of a subscriber. Quality figures aggregate scan, candidate, clip revision and owner review records directly.

## Shared value sets

### Run and job states

- `queued`, `running`: active.
- `waiting_quota`, `auth_required`, `blocked`: waiting on the model account or an unresolved invocation; `resume-account` requeues quota/auth waits once no invocation is unresolved.
- `succeeded`, `failed`, `cancelled`, `expired`: terminal. Queued or waiting runs expire after `QueuePolicy.max_age_seconds` unless an invocation is unresolved.

Jobs share these values. Admission capacity counts runs outside the terminal states.

### Dispositions

`runs.disposition` holds the latest of: editorial `keep`, `reject`, `needs_review`; assessment `ready_for_review` (accepted), `reject`, `revise`, `needs_review`; or a review action `approve`, `reject`, `changes_requested`.

## Concurrency rules

- Admission decisions (claim, submit, fail, invocation reservation, account changes, cancel, retry, reconcile) serialize on one transaction-scoped advisory lock. Heartbeat, complete and rerender reservation rely on row locks.
- Row lock order is always job, then run, which prevents deadlocks between complete and cancel.
- Scan claims serialize on a separate advisory lock; scan chunk commits are fenced by the scan lease row lock.
- Migrations take their own advisory lock, so concurrent processes cannot apply the same migration twice.
