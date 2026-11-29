# Live clipping plan: watching target streamers around the clock

Proposed 29 November 2026. Nothing here is implemented yet. It builds on the P5 live intake ([live setup](live-service.md)), which already watches channels, records rolling segments, proposes moments from audio and queues them for the editor, but has only run in bounded development checks.

## Goal

- The owner picks target streamers once. ClipFarm notices when they go live, records while they are live, finds the moments worth clipping and turns them into clips in Review, with no terminal commands and no babysitting.
- It runs for days on the owner's Windows laptop without filling the disk, overheating the machine, spending the AI editor's allowance on noise or losing a moment to a crash.
- The owner can see at a glance who is live, what is being recorded, what was found and why, and can stop or pause any of it from Night Studio.
- Live clips keep the creator, the original stream link and, once the broadcast's replay exists, a link to the exact moment in it.

## Where it starts

| Area | Today (P5 and later work) | Gap for unattended use |
|---|---|---|
| Watching | `observer` polls each watch (YouTube through yt-dlp, Twitch through Helix), keeps live/offline/unknown with confirmations and freshness | Started by hand (`clipfarm-live observer`); watches are made from a JSON file or `POST /v1/watches`, not from Night Studio |
| Recording | `coordinator` and `recorder`: leased, fenced FFmpeg capture in 15-second segments, a 10-minute rolling buffer, reconnect epochs, 2 GiB per session | Not supervised by `clipfarm start`; one recorder slot; never run for more than a development check |
| Moments | `moments`: rolling-median audio rise (+9 dB over a 5-minute baseline), 20 s pre-roll, 25 s post-roll, 45 s cooldown, pinned windows up to 120 s | Audio only; a loud stream produces many weak proposals, a quiet one few. No ranking across a stream, no budget per hour |
| Chat | `ChatSource` contract and a chat-burst detector component exist; YouTube live chat reports unavailable | No live chat is read on either platform |
| Clips | Pinned windows are materialized and queued as runs with `capture_context`; the editor chooses the cut | Live runs always wait for the editor, so with the editor off they never become clips; nothing limits editor spend per stream |
| After the stream | Nothing | The replay (with YouTube's "Most replayed" graph and chat replay) is never scanned; live clips have no replay timestamp |
| Night Studio | Streamer profiles list their watches; an unrouted Sources page and watch form exist in the code | No way to start watching, no live view, no recording health |
| Operations | Heartbeats for scanner, worker and publisher; CPU thread caps and below-normal priority | No disk, thermal or stall guards for days of capture; P7 pilots deferred |

## Verified facts and open checks

From the code and docs on 29 November 2026. No live stream was recorded for this plan.

- yt-dlp can resolve a YouTube live stream's HLS and a Twitch live stream from public pages; the recorder and observer already use it. YouTube's anti-bot checks and Twitch's ad breaks (discontinuities) are the known risks; both surface today as unknown observations or reconnect epochs.
- Twitch chat can be read without a user sign-in over its IRC/WebSocket interface as an anonymous read-only user. **To verify in phase L0.**
- yt-dlp follows a YouTube live stream's chat while it is live (`live_chat`), the same path ClipFarm already uses for finished streams' chat replay. **To verify in phase L0** that it keeps up for hours and how far behind it runs.
- Twitch's API returns `viewer_count` with each live stream, and Twitch's Get Clips endpoint lists clips viewers made of a broadcast. Both are reachable with the app token ClipFarm already manages. **Usefulness to verify in L0.**
- Joining a live stream does not give the broadcast's start time. A YouTube replay's metadata does (`release_timestamp`), so a live clip can be mapped onto the replay afterwards. **To verify in L0** against a real replay.

## Design

### Watching from Night Studio

- Each streamer profile's channel gets a **Watch live** switch. It creates or enables the existing watch for that provider and channel; turning it off disables capture (draining as today). The JSON file and `POST /v1/watches` keep working.
- Per-streamer live settings, defaulting from Settings: allowed game categories (for example only GTA VI, by the platform's category, not the title), clip budget per hour, and whether to keep proposals only (no editor).
- A **Live** page lists every watched channel with its state (live, offline, unknown and why), the current session's recording health (buffer, last segment, reconnects), the moments found and their clips, and controls to pause proposals or stop recording. It reads `GET /v1/live/status` and the dashboard event stream.

### Supervised live processes

- `clipfarm start` supervises the live processes next to the scanner, worker and publisher when live watching is on in Settings: `observer`, `coordinator`, `recorder` and `moments`. The same heartbeats and restart-with-backoff apply, and `GET /v1/processes` shows them.
- One combined `live` child (observer, coordinator and moments in one loop) is considered if four processes are too heavy on the laptop; recording stays its own process so a slow analysis can never stall capture.

### Finding moments live

- **Signals.** Audio rise stays. Live chat is added where it can be read: message rate against the stream's own baseline, laughter and hype tokens, and a burst of new chatters. Twitch viewer-count jumps and viewers' own clips are added if L0 shows they help. Each signal is honest about being unavailable, as scans already are.
- **Fusion.** The same rank fusion the recording scans use, over a rolling window, so a moment is strong when several signals agree. Its score keeps the existing meaning (agreement in this stream, not a probability of being good).
- **Ranking and budgets.** Instead of clipping every threshold crossing, the detector keeps the best proposals in each rolling interval (for example the top 3 per 15 minutes) and admits them when the interval closes, within a per-stream hourly budget. A dull hour produces fewer clips, not lower-quality ones.
- **Replaceable.** Behind the existing `LiveMomentDetector` contract, versioned in each proposal's evidence, with its score semantics kept for later ML evaluation.

### From moment to clip

- Admitted windows are materialized and queued as today. The editor decides the cut, title and caption within the window and may reject it.
- **Editor budget.** A per-stream and per-day cap on editor calls for live moments, on top of the existing account budgets. When it is reached, further moments are kept as proposals for the owner (pinned and materialized, not edited) instead of being dropped or spending more.
- **Editor off.** Live moments become clips as picked (the window itself, the default layout), like a scan pick with the editor off, so live clipping works without any AI account.
- Every live clip lands in Review. Auto-publish keeps its current rule: only approved clips are published. Approving automatically is out of scope.

### After the stream

- When a session ends and the platform offers a replay, a **sweep** queues a recording scan of it. YouTube replays bring the "Most replayed" graph and chat replay; Twitch VODs bring audio.
- Moments the scan finds that overlap a live clip are merged into it rather than clipped twice; new strong ones become proposals in the recording, as with any scan.
- Live clips get their replay link and timestamp, so "Original source" opens the replay at the moment.

### Running for days

- **Disk.** A whole-machine budget for raw capture and for clips, checked before each new session and segment; when it is reached, new sessions wait with a visible reason, and unreviewed live clips older than a set age move to the Archive.
- **CPU and heat.** Recording is FFmpeg stream copy (cheap). Analysis, transcription and rendering stay capped by `CLIPFARM_MEDIA_THREADS` and below-normal priority, and live rendering can be limited to one at a time. A recommended starting point on the owner's laptop is one or two concurrent recordings.
- **Stalls.** A recorder whose newest segment is older than a limit is restarted; an observer that keeps returning unknown is surfaced on the Live page and in the banner; a session that loses the platform for longer than the grace period ends cleanly and a new one starts on return.
- **Quiet hours** (optional): a window when watching continues but editing and rendering wait, so the laptop is quiet overnight.

## Phases

Each phase is its own verified commit with API, schema and setup docs in the same unit.

| Phase | Work | Acceptance |
|---|---|---|
| L0. Checks | With the owner's approval, run the current P5 processes on one real live stream for an hour. Measure CPU, disk and memory; check yt-dlp live HLS and reconnects; check anonymous Twitch chat, YouTube live chat through yt-dlp, viewer counts, viewers' clips and replay timestamps | A dated record in `docs/` of each answer and the measured load |
| L1. Supervision | Live processes under `clipfarm start` behind a Settings switch, heartbeats, restarts, `GET /v1/processes` | Tests for start/stop and restart; a 30-minute supervised run |
| L2. Night Studio | Watch live switch per channel, per-streamer live settings, Live page with health and controls | Browser tests against fixture live routes; screenshots at 1440 and 390 |
| L3. Signals | Live chat sources (as L0 allows), rank fusion over a rolling window, top-k per interval, hourly budget | Replayed recorded segments and chat produce the same proposals deterministically; unavailable signals stay labelled |
| L4. Clip policy | Editor budgets per stream and day, editor-off clips as picked, proposals kept when the budget is spent | Queue tests for each budget path; no live moment is lost silently |
| L5. Sweep | Replay scan after a session, merge with live clips, replay links and timestamps | Tests with a recorded replay fixture; one real replay with approval |
| L6. Endurance | Disk and archive budgets, stall restarts, quiet hours; then a 24-hour and a 72-hour pilot on the owner's laptop | Pilot records: uptime, clips per hour, editor calls, disk and temperature, every restart explained |

## Decisions for the owner

1. **Who to watch.** The initial streamer list, and whether watching is limited to GTA VI by the platform's category.
2. **How many at once.** Concurrent recordings on this laptop. Recommended: start with one, then two after L6's 24-hour pilot.
3. **Editor spend.** A daily cap of editor calls for live clips, and whether live clipping should run with the editor off.
4. **Review.** Whether every live clip waits in Review (recommended) or a later phase may approve by rule.
5. **P7.** L6 is the deferred P7 pilot work. Confirm it is no longer deferred.
6. **Kick.** Whether Kick channels join the watch list (a separate plan; Kick needs yt-dlp's browser impersonation package).

## Risks

- Platform access changes (YouTube anti-bot checks, Twitch ad discontinuities, chat interfaces) can stop watching or chat for a while. Failures stay visible and the rest of the pipeline keeps working.
- Rights: clipping and posting other creators' streams needs their permission or a clear licence. ClipFarm credits and links every clip; choosing whom to watch is the owner's responsibility.
- The laptop is the single host. A crash or sleep stops watching; the leases and epochs recover cleanly, but the stream time in between is lost.
- Detector quality is unproven on live footage. L3's deterministic replays and the L6 pilots measure it; nothing here claims a highlight probability.
