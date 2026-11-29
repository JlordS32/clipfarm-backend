# Live observation and rolling capture

P5 backend implementation, 21 November 2026. The Night Studio frontend lives in its own repository. P6 Discord and P7 unattended pilots are deferred. This guide describes local development, not an installed Windows service.

```mermaid
flowchart LR
    W[Configured channels] --> O[Observer]
    O --> I[PostgreSQL observations and intent]
    I --> C[Coordinator and recorder leases]
    C --> R[Independent native recorder]
    R --> B[Closed rolling segments]
    B --> D[Audio change proposals]
    D --> P[Pinned pre and post roll]
    P --> M[Recorder-local materialization]
    M --> Q[Existing durable clip queue]
    Q --> E[Preparation and bounded editorial work]
    E --> V[Render and private review API]
```

## Setup

Follow [the root setup guide](../README.md) and [the PostgreSQL service guide](service-setup.md). Sync the lock and activate the environment in each terminal. FFmpeg/ffprobe must be on PATH; yt-dlp is now installed inside the locked project environment. No global yt-dlp installation is required.

Use the same database, artifact root, work root, node identity and policies in all related processes. Keep these in ignored local configuration. `.env` is a storage file and is not loaded automatically. For basic `CLIPFARM_NAME=value` entries, this PowerShell snippet loads values as data into the current process, without executing them:

```powershell
foreach ($line in Get-Content .env) {
    if ($line -match '^\s*(CLIPFARM_[A-Z0-9_]+)\s*=(.*)$') {
        [Environment]::SetEnvironmentVariable($Matches[1], $Matches[2].Trim().Trim('"').Trim("'"), 'Process')
    }
}
```

The existing Twitch entries alone do not configure PostgreSQL or API access. Supply the variables from the service guide. Keep credentials out of tracked files and watch configuration.

```powershell
clipfarm migrate
clipfarm-live --help
```

## Register a channel

Copy [the watch example](live-watch.example.json) into ignored local storage such as `output/watch.json`. Replace the channel, creator and model. YouTube accepts `@handle` or a canonical `UC...` channel ID; Twitch accepts a lowercase login. An empty category list permits any category on that configured channel. Fill it with exact provider category names when a category restriction is required. A title mentioning GTA is not a category verification.

```powershell
clipfarm-live watch output/watch.json
clipfarm-live status
```

Registration is idempotent for the same provider/channel. Provider/broadcast identity prevents aliases from producing two active recordings. Configuration starts with one recorder slot and one node slot; it has no three-stream maximum. Selection is a configured watchlist, not unrestricted streamer discovery.

## Run under `clipfarm start`

`clipfarm start` supervises two live processes next to the scanner, worker and publisher, restarting them if they stop: `live` (observer, coordinator and moment intake in one loop) and `recorder` (native capture, kept separate so slow analysis never stalls recording). Both report heartbeats in `GET /v1/processes`. They idle until live watching is switched on (`live_enabled` in Settings, or `CLIPFARM_LIVE_ENABLED=true`), and follow the switch without a restart. `clipfarm live --once` runs one pass by hand.

## Run the backend by hand

Run these in separate activated terminals with matching configuration:

| Command | Responsibility |
|---|---|
| `clipfarm-live observer` | Bounded provider checks and persisted observations/intent |
| `clipfarm-live coordinator` | Reconcile intent, staleness, sessions and drain requests |
| `clipfarm-live recorder` | Claim recorder leases and capture independently in native FFmpeg |
| `clipfarm-live moments` | Bounded audio analysis, proposal merging, pinned extraction and queue submission |
| `clipfarm worker` | Existing preparation, editorial and render stages |
| `clipfarm start` | Private status, controls, artifacts and reviews |

For bounded checks, observer/coordinator/moments accept `--once`. Recorder accepts `--duration 30` for a development run. Ctrl+C stops the selected process and closes native recorder children. Stopping a recorder does not disable its watch; the persisted lease expires and a future recorder can resume with a fresh epoch. Disable capture explicitly when that is intended.

Real editorial execution still follows the existing explicit `CLIPFARM_EDITORIAL_ENABLED` gate, normal Codex sign-in and persistent account/source budgets. None of the P5 automated tests or live transport checks invokes the model. Capture, source detection and status do not need an LLM.

```powershell
clipfarm-live disable WATCH_ID --candidates-only
clipfarm-live enable WATCH_ID --candidates-only
clipfarm-live disable WATCH_ID
clipfarm-live enable WATCH_ID
```

Candidate pause stops new proposals while recording continues. Already pinned candidates can finish. Capture disable is reconciled into a drain, with bounded post-roll and explicit missing-post-roll outcomes. It does not silently cancel existing review jobs.

## Buffer, timing and recovery

FFmpeg targets 15-second segments; source keyframes can change actual boundaries. It writes a bounded closed-segment list. PostgreSQL records append-only identity, duration, local timeline, UTC anchor and reconnect epoch. The ten-minute policy applies to unpinned raw footage. Selected pre/post-roll is pinned before cleanup and becomes an immutable artifact before those pins release. The whole stream passes through the network, but the service does not retain the whole broadcast.

Defaults are a 2 GiB raw budget per capture session, a 256 MiB maximum segment, 25 pending windows plus one reserved analysis pin, and source windows at most 120 seconds. Physical checks include inflight files. Old-epoch orphan cleanup handles failed/unregistered recording fragments; retired-session cleanup reclaims remaining raw media after pending pins finish or expire. Artifact retention is separate. Limits are admission/cleanup policies, not OS filesystem quotas; a write can overshoot between polls. Increasing recorder count multiplies raw capacity, so set both capacity and byte budgets for the machine.

Reconnects resolve fresh media and advance the epoch; existing recording directories are never reused. Source gaps, missing segments, sequence jumps and epoch crossings prevent candidate assembly. UTC anchors are estimates from recorder time and retained segment timestamps. `capture_context.start_ms/end_ms` describe the local session timeline. Original broadcast offsets remain unknown unless separately verified; joining a live stream does not establish its broadcast start.

Observers record unknown on transient lookup errors and preserve last successful observation. Default polling is 60 seconds, offline confirmation is two checks, transition grace is 120 seconds and freshness is 180 seconds. Stale state eventually drains capture. Claims, heartbeats, manifest mutations and final source admission are fenced. Source registration checks the recorder lease inside the same PostgreSQL transaction as job admission. A failed or expired owner cannot register a late result.

Queue/storage pressure retains bounded pins for retry and exposes a reason. Default pin age is 900 seconds; admission retry also enforces age from original creation. Analysis and materialization share a per-session database lock; recording does not take that lock. Slow downstream model work does not block fresh segment arrival.

## Detection and provider capabilities

The initial live detector uses a rolling median audio baseline, a minimum absolute energy and relative rise, ten-second warmup, 20-second pre-roll, 25-second post-roll and a 45-second cooldown. Overlapping pending proposals merge within the 120-second source limit. State is persisted per session, with duplicate segments skipped and baselines reset across gaps/epochs. Its score means relative audio change in this source, not highlight quality or probability. Cheap proposals still go through the existing editorial judgment/review pipeline.

`LiveMomentDetector`, `StreamProvider`, `ChatSource` and the capture/media contracts are replaceable. Chat burst scoring is available as a detector component, but the current anonymous YouTube adapter reports chat unavailable and uses audio proposals. It does not pretend missing chat is zero messages. Continuous authenticated chat ingestion and quiet-moment semantic detection are not claimed by this initial adapter.

YouTube observation/resolution uses the locked yt-dlp version with bounded subprocess output/time, disabled external configuration/plugins, and no browser cookies. Twitch observation uses an optional app client ID/token from process environment; missing/expired authentication is visible as unknown. Token refresh and user-authorized chat are not implemented. Playback URLs are short-lived runtime values and are excluded from status, database records, evidence and logs. External access can change; failures remain visible instead of silently swapping accounts or providers. Adapter references: [yt-dlp documentation](https://github.com/yt-dlp/yt-dlp), [Twitch streams API](https://dev.twitch.tv/docs/api/reference/#get-streams).

## Configuration

| Variable | Default |
|---|---|
| `CLIPFARM_CAPTURE_ROOT` | `CLIPFARM_WORK_ROOT/capture` |
| `CLIPFARM_NODE_ID` | Machine hostname; use a stable unique name per recorder node |
| `CLIPFARM_RECORDER_CAPACITY` | `1`, database-wide live recorder slots, configurable through 64 |
| `CLIPFARM_NODE_CAPACITY` | `1`, recorder slots on this node, configurable through 64 |
| `CLIPFARM_CAPTURE_MAX_BYTES` | `2147483648` per session |
| `CLIPFARM_ROLLING_SECONDS` | `600` |
| `CLIPFARM_SEGMENT_SECONDS` | `15` target |
| `CLIPFARM_LIVE_TICK_SECONDS` | `2` |

Twitch observation and recording read the client ID and secret saved in Night Studio Settings, and renew the app token themselves. Their machine needs the secrets master key; see [stored credentials](service-setup.md#stored-credentials).

Keep policy values consistent across processes sharing the same database. Node-local materialization must run with the recorder's node ID and filesystem. This increment preserves future cloud seams but does not implement remote node deployment or shared object storage.

The [review record](archive/reviews/p5-review.md) records bounded evidence and limits. The [API reference](api.md) documents watch commands and live status.
