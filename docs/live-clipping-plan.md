# Live clipping plan: an automated clip factory from live streams

Proposed 29 November 2026; the owner's decisions are recorded [below](#decisions). L1 (supervision), L2 (automations) and L3 (chat, ranking and the hourly limit) are implemented; the L0 checks are recorded in [the L0 log](logs/2026-11-29-live-l0-checks.md), with moment finding on a real streamer still to measure. L4 onward is proposed. ClipFarm is now a general automated clipper, not limited to GTA VI. It builds on the P5 live intake ([live setup](live-service.md)), which already watches channels, records rolling segments, proposes moments from audio and queues them for the editor, but has only run in bounded development checks.

## Goal

- The owner turns on automation for streamer profiles they already have, with rules for when to watch, record, clip, review and publish. ClipFarm observes around the clock, records when the rules say so, finds the moments worth clipping and turns them into clips, with no terminal commands and no babysitting.
- Within the owner's editor budget, the AI editor cuts each clip and also reviews it, and approved clips publish automatically to the channels the rules name: an unattended clip factory. Past the budget, ClipFarm falls back to a deterministic cut and leaves the clips for the owner in Review.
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

From the code and docs on 29 November 2026, then checked in L0 on 29-30 November ([L0 log](logs/2026-11-29-live-l0-checks.md)). An hour of recording a live stream used about 2% of one core for the live processes, 1.7% for FFmpeg, under 300 MB of memory and a flat 108 MB of disk.

- yt-dlp can resolve a YouTube live stream's HLS and a Twitch live stream from public pages; the recorder and observer already use it. YouTube's anti-bot checks and Twitch's ad breaks (discontinuities) are the known risks; both surface today as unknown observations or reconnect epochs.
- Twitch chat can be read without a user sign-in over its IRC/WebSocket interface as an anonymous read-only user. **Verified in L0.**
- yt-dlp follows a YouTube live stream's chat while it is live (`live_chat`), the same path ClipFarm already uses for finished streams' chat replay. **Verified in L0** over a short read (newest message about 20 s old); keeping up for hours is still unchecked.
- Twitch's API returns `viewer_count` with each live stream, and Twitch's Get Clips endpoint lists clips viewers made of a broadcast. Both are reachable with the app token ClipFarm already manages. Viewer counts from both platforms now reach rules (L2); the usefulness of viewers' clips is still unchecked.
- Joining a live stream does not give the broadcast's start time. A YouTube replay's metadata does (`release_timestamp`), so a live clip can be mapped onto the replay afterwards. **Verified in L0**: present while live and on a `was_live` replay.

## Design

### Automations: streamer profiles and rules

- Automation is set up on its own **Automations** page in Night Studio, built on the existing streamer profiles. Each automated profile is observed around the clock on every channel linked to it (YouTube and Twitch today), using the existing watches underneath; the JSON file and `POST /v1/watches` keep working.
- **Rules** decide what happens. A rule has conditions, all of which must hold, and actions. Rules apply to one profile or to every automated profile, and are evaluated in order on every observation; the first matching rule wins, and no match means observe only.
  - Conditions: platform; live; the stream's category is or isn't in a list; its title contains or doesn't contain words; days and hours (in the owner's time zone); at least N viewers where the platform says; minutes since the stream started.
  - Actions: record or not; how moments become clips (AI editor within budget, deterministic only, or proposals only for the owner); clips per hour; how clips are reviewed (owner, or the AI editor within budget); which channels approved clips publish to.
  - Rules are validated data, never code or model output. Each recording keeps the rule and version that started it, for later review.
- No category limit by default. A rule such as "record only when the category is Grand Theft Auto VI" is one rule among others.
- The page lists every automated profile with its channels' state (live, offline, unknown and why), the rule in force, the current session's recording health (buffer, last segment, reconnects), the moments found and their clips, today's editor calls against the budget, and controls to pause clipping or stop recording. It reads `GET /v1/live/status` and the dashboard event stream.

### Capacity

- One concurrent recording to start, on the owner's laptop. Nothing assumes one: recorder slots, node slots and leases are already counted (`CLIPFARM_RECORDER_CAPACITY`, `CLIPFARM_NODE_CAPACITY`), and more recorder nodes can join later. When more profiles are live than there are slots, the rule order decides who records and the others wait visibly.

### Supervised live processes

- `clipfarm start` supervises the live processes next to the scanner, worker and publisher when live watching is on in Settings: `observer`, `coordinator`, `recorder` and `moments`. The same heartbeats and restart-with-backoff apply, and `GET /v1/processes` shows them.
- One combined `live` child (observer, coordinator and moments in one loop) is considered if four processes are too heavy on the laptop; recording stays its own process so a slow analysis can never stall capture.

### Finding moments live

- **Signals.** Audio rise stays. Live chat is added where it can be read: message rate against the stream's own baseline, laughter and hype tokens, and a burst of new chatters. Twitch viewer-count jumps and viewers' own clips are added if L0 shows they help. Each signal is honest about being unavailable, as scans already are.
- **Fusion.** The same rank fusion the recording scans use, over a rolling window, so a moment is strong when several signals agree. Its score keeps the existing meaning (agreement in this stream, not a probability of being good).
- **Ranking and budgets.** Instead of clipping every threshold crossing, the detector keeps the best proposals in each rolling interval (for example the top 3 per 15 minutes) and admits them when the interval closes, within a per-stream hourly budget. A dull hour produces fewer clips, not lower-quality ones.
- **Replaceable.** Behind the existing `LiveMomentDetector` contract, versioned in each proposal's evidence, with its score semantics kept for later ML evaluation.

### From moment to clip

- Admitted windows are materialized and queued as today. Within budget, the editor decides the cut, title and caption within the window and may reject it.
- **Editor budget.** The owner sets caps on editor calls for automation: per day overall, per stream and per hour, counted across cutting and reviewing, on top of the existing account budgets (subscription limits and API monthly token limits). Settings shows calls used today and what they cost where the provider reports it.
- **Fallback.** When a cap is reached or the editor is unavailable, moments follow the rule's fallback: a **deterministic cut** (the detector's window trimmed to the strongest stretch, the profile's default layout and a template title), or **proposals only** for the owner to pick. Nothing is dropped silently.
- **Deterministic cut.** A versioned, replaceable algorithm that trims the window around its strongest signal to the clip-length policy, with no model call. Its clips are labelled as such.

### Automated review and publishing

- Every live clip first lands in Review, as today.
- **AI review.** When the rule says so and budget remains, the AI editor reviews each new clip: it watches sampled frames with the transcript and the cut's own reasoning, scores it against [the editorial rubric](evaluation/editorial-rubric.md), and proposes approve or reject with reasons. Code validates the proposal; an approval below the rule's score threshold stays for the owner. Its approval is recorded as the editor's, with the model and rubric version, never as the owner's.
- **Automatic publishing.** A clip the AI editor approves publishes to the rule's channels through the existing queue and its per-channel auto-publish switch, schedule and daily caps. A per-day publish cap per channel stops a runaway factory.
- **Fallback clips never publish by themselves** by default. Deterministic and proposal-only clips wait for the owner; a rule can opt in to publishing deterministic clips the AI editor still reviews within budget.
- The owner can undo any automatic decision: change the review, cancel queued uploads, and pause automation for a profile or everywhere.

### After the stream

- When a session ends and the platform offers a replay, a **sweep** queues a recording scan of it. YouTube replays bring the "Most replayed" graph and chat replay; Twitch VODs bring audio.
- Moments the scan finds that overlap a live clip are merged into it rather than clipped twice; new strong ones become proposals in the recording, as with any scan.
- Live clips get their replay link and timestamp, so "Original source" opens the replay at the moment.
- **Catching up during the stream (maybe).** Recording starts from the live edge, so whatever came before it is missed: the time before the observer saw the stream go live, a stream waiting for a recorder slot, and reconnect or restart gaps. While the stream is still live, ClipFarm could scan just those missed spans: Twitch usually publishes a live broadcast's VOD as it runs, and YouTube live streams can usually be rewound for up to about 12 hours. Proposed as an optional part of L6, after the end-of-stream sweep works; to be checked against real streams first.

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
| L2. Automations | Automated profiles, rules (conditions and actions), rule evaluation in the observer, recording provenance; the Automations page with state, health and controls | Rule validation and evaluation tests; browser tests against fixture routes; screenshots at 1440 and 390 |
| L3. Signals | Live chat sources (as L0 allows), rank fusion over a rolling window, top-k per interval, hourly clip limits | Replayed recorded segments and chat produce the same proposals deterministically; unavailable signals stay labelled |
| L4. Budgets and fallback | Editor caps per day, stream and hour; the deterministic cut; proposals-only; usage shown in Settings | Queue tests for each budget path; no live moment is lost silently |
| L5. Automated review and publishing | AI review against the rubric with a score threshold, editor approvals recorded as such, publishing to the rule's channels with per-day caps, owner undo | Tests for approve, reject, below-threshold and over-budget paths; nothing publishes without an approval |
| L6. Sweep | Replay scan after a session, merge with live clips, replay links and timestamps; maybe a catch-up scan of missed spans while the stream is still live | Tests with a recorded replay fixture; one real replay with approval |
| L7. Endurance | Disk and archive budgets, stall restarts, quiet hours; then a 24-hour and a 72-hour pilot on the owner's laptop (the P7 pilots, which the owner will schedule) | Pilot records: uptime, clips per hour, editor calls, disk and temperature, every restart explained |

## Decisions

29 November 2026, by the owner:

1. **Who to watch.** Automation hooks onto existing streamer profiles, on its own Automations page. No GTA VI limit: ClipFarm is a general automated clipper. Rules decide when to watch, record and clip.
2. **How many at once.** One concurrent recording to start, with the implementation kept open to several recordings and nodes.
3. **Editor spend.** Owner-set caps on editor calls, with a fallback to no editor or a deterministic cut. Fallback clips do not publish automatically by default; they wait in Review.
4. **Review.** Every live clip lands in Review. While editor budget remains, the AI editor reviews clips without the owner and approved clips publish automatically, making the unattended factory.
5. **P7.** The 24- and 72-hour pilots stay in the plan (L7); the owner will look at them later.
6. **Kick.** Not now.

Still open: the default caps (calls per day, per stream, per hour; clips per hour; publishes per channel per day) and the AI review's score threshold. L0 and L4 propose values from measurements.

## Risks

- Platform access changes (YouTube anti-bot checks, Twitch ad discontinuities, chat interfaces) can stop watching or chat for a while. Failures stay visible and the rest of the pipeline keeps working.
- Rights: clipping and posting other creators' streams needs their permission or a clear licence, and automatic publishing removes the owner's look before each post. ClipFarm credits and links every clip and keeps publish caps and undo; choosing whom to automate and where it publishes is the owner's responsibility.
- An AI review can approve a weak or unsuitable clip. The score threshold, the rubric, per-channel caps and the record of every automatic decision limit the damage; the owner can audit and undo.
- The laptop is the single host. A crash or sleep stops watching; the leases and epochs recover cleanly, but the stream time in between is lost.
- Detector quality is unproven on live footage. L3's deterministic replays and the L6 pilots measure it; nothing here claims a highlight probability.
