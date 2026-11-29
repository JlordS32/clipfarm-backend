# ClipFarm product requirements

Version 1.2, 24 November 2026. Owner: project owner. Scope: local clip-production backend and the Night Studio owner frontend. Backend through P5, manual recording scans with signal fusion, and the frontend are implemented; the frontend lives in its own repository. P6 Discord and P7 operational pilots are deferred.

## Problem and outcome

Turning long streamer broadcasts into reviewable short videos requires finding moments, preserving context, editing/captioning, checking quality and tracking source credit. Manual orchestration makes the process difficult to repeat or scale.

ClipFarm should monitor configured creators, retain a bounded rolling buffer, propose moments, use bounded AI editorial judgment and produce vertical clips for owner review. It began with GTA VI streamer content and is now a general automated clipper (owner decision, 29 November 2026; see [the live clipping plan](live-clipping-plan.md)), with public YouTube as the development source and optional Twitch adapters. The current development samples do not establish clip quality on any particular game or creator.

The long-term product can feed multiple social platforms. Uploading, scheduling, monetization and publication permissions are outside the current release; approval here identifies an exact clip revision only.

## Users and priorities

The initial user is one owner operating the service locally, configuring channels and reviewing clips. Night Studio, a local frontend, runs over the existing authenticated backend. Additional operators, role hierarchies, public accounts and a multi-tenant service are not current requirements.

| Priority | Outcome |
|---|---|
| Must | A configured source can feed the same review queue as an imported recording |
| Must | Capture continues independently of slow transcription/editorial/render work, within storage/admission limits |
| Must | The owner can distinguish unavailable, paused, waiting, failed and reviewable work |
| Must | Source provenance and approval remain tied to exact media/revision identity |
| Must | Start with one stream and expand by configuration/modules, without a fixed three-stream design |
| Must | A pasted long recording yields as many reviewable candidate moments as the configured cap allows, and only owner-picked moments are produced |
| Must | A frontend makes configuration, status, playback and review usable without shell orchestration |
| Later | Discord operations, unattended pilots, cloud migration and downstream publishing |

## Main user journeys

1. Configure a channel, creator credit, category policy and available editorial model. The observer checks it without asking the owner for a fresh stream URL each time.
2. Watch live/offline/unknown state, capture intent and recorder progress. Capacity waits remain visible; provider errors do not silently become offline.
3. Let cheap detectors propose source windows. Preserve pre/post-roll, materialize valid windows and send them through transcription, evidence, editorial selection and rendering.
4. Review a clip with its source, technical/editorial result and exact revision. Approve, reject or request changes. A later revision requires its own approval.
5. Pause new candidate admission independently from capture, cancel/retry a processing run within its budgets, and inspect account/quota waits.
6. Import a bounded local recording for reproducible development and evaluation through the same processing/review path.
7. Paste a public YouTube recording or Twitch VOD link and either clip a known time range (up to 120 seconds) or choose "Find moments". The scan covers the whole recording, presents distinct candidates with original timestamps, a reason and a preview link, and waits for picks across reloads and restarts. The owner picks one or more, each queues one production run, and the rest stay available for later. Finished clips use the same exact-revision review.

## Functional requirements

| ID | Requirement | Current status / acceptance |
|---|---|---|
| FR-01 | Persist a configured watchlist and provider/category policy | Implemented; canonical provider/channel upsert, bounded config and alias broadcast deduplication |
| FR-02 | Observe availability continuously through ordinary backend code | Implemented local entry point; persisted freshness, unknown/offline distinction, grace/backoff and leadership fencing |
| FR-03 | Assign recording ownership under configurable capacity | Implemented; leased/fenced sessions with visible pending intent; capacity beyond three tested |
| FR-04 | Keep a rolling raw buffer instead of the entire broadcast | Implemented; target 15-second closed segments, ten-minute unpinned retention and byte budgets |
| FR-05 | Protect candidate context and reject discontinuous media | Implemented; pre/post-roll pins, gap/epoch checks, immutable extraction and explicit missed/expired outcomes |
| FR-06 | Propose moments with replaceable algorithms | Implemented audio-change detector, saved-source heuristics and persistent bounded live state. Recording scans fuse audio rise, the YouTube heatmap and public chat replay by rank agreement into one score. Semantic/ML improvements remain future work |
| FR-07 | Treat unavailable signals honestly | Implemented; anonymous YouTube live chat reports unavailable, and a scan lists each signal as available or unavailable with a reason. Continuous authenticated chat ingestion is not implemented |
| FR-08 | Use AI for bounded editorial selection and preview | Implemented subscription-authenticated Codex adapter; keep/reject/review, validated edit proposals, at most three source invocations and one automatic rerender |
| FR-09 | Render reviewable vertical outputs | Implemented native 1080x1920 rendering in four built-in layouts (blur, fill, react, stack) and owner-designed custom layouts, grouped word-highlight captions, technical checks and conservative source-bound framing; uncertain webcam evidence preserves the scene |
| FR-10 | Persist durable processing and recover bounded failures | Implemented PostgreSQL jobs, attempts, fencing, ambiguity accounting and native fault tests; long-duration unattended acceptance deferred |
| FR-11 | Review exact revisions through a private API | Implemented bearer boundary, registered artifact playback and revision-checked review |
| FR-12 | Provide local operational controls | Implemented watch/candidate pause, run cancel/retry, account status and explicit recovery commands |
| FR-13 | Evaluate outcomes without inventing quality labels | Implemented analysis-first manifests, explicit bounded execution and independent-label gating |
| FR-14 | Provide an owner frontend over existing commands/state | Implemented as Night Studio in its own repository; see requirements below and [API](api.md) |
| FR-15 | Scan a pasted recording for candidate moments | Implemented; resumable audio-only chunk scans of public YouTube recordings and Twitch VODs, recall-oriented audio-change detection with merged, non-overlapping windows, coverage intervals and gap reasons, and distinct ready, no-candidate, partial, failed and cancelled outcomes. Bounded by recording length, scan time, consecutive failures, concurrent scans and `CLIPFARM_MANUAL_MAX_CLIPS`. Real-network smoke scan of a 52-minute recording completed in 29 seconds. A finished scan ranks candidates from every available signal and can be rescanned |
| FR-16 | Produce only owner-picked moments | Implemented; no production run or model call before a pick, one run per picked candidate with retry-safe identity, waiting picks admitted when queue capacity frees, and failed or rejected production kept attached to its candidate. Editorial refines the cut within the picked window and may reject or request review With the AI editor off, a picked moment renders as picked instead (whole window up to 60 seconds, recording name as title) and goes straight to review. |
| FR-17 | Request changes and render a new version | Implemented; owner can submit trim, layout, captions and notes against a specific revision. The prior version stays playable until replacement succeeds. |
| FR-18 | Delete recordings and clips and inspect storage | Implemented; expose the artifact quota and remove items with protection for active work and shared files. |
| FR-19 | Receive live updates on the dashboard | Implemented; authenticated SSE delivers replayable change signals for jobs, scans, reviews and storage. |
| FR-20 | Display owner workflow metrics | Implemented; pick rate, approval rate and clips per recording with counts and explicit denominators, plus date-filtered recording analytics by day, streamer and stage. |
| FR-21 | Group work by streamer | Implemented; streamer profiles group watches, recordings, jobs and clips, with linked channels, custom icons and merging. |
| FR-22 | Design custom clip layouts | Implemented; the owner arranges 1-4 gameplay, webcam or region panels, a title band and the caption position, previews a frame, and chooses the layout per recording or as the default. A run keeps a copy of the layout it rendered with. |
| FR-23 | Browse recordings and clips at scale | Implemented; a filtered, sorted and paged recordings library and clip gallery. |

Source windows are bounded to 120 seconds. Final clip policy defaults to a 60-second maximum. Shorter useful edits are preferred when the setup/payoff remains intact. These technical bounds do not establish editorial quality, virality or earning potential.

## Frontend requirements

- Connect to the private local backend without exposing the owner token in a public bundle or URL. Define a same-origin proxy or explicit origin policy.
- Provide watch configuration and separate capture/candidate controls, with asynchronous draining shown accurately.
- Show provider freshness, actual capture progress, processing stage, queue/account waits and actionable failures separately.
- Provide authenticated clip playback, source attribution, technical/editorial outcomes and exact-revision approve/reject/change-request controls.
- Refresh stale state before mutations. Handle idempotent imports, non-idempotent review records, pagination limits and recoverable API failures.
- Show unavailable chat as unavailable; do not imply a complete quiet-moment detector or continuous webcam tracking.
- Offer "Find moments" beside the time-range import. Show scan progress and coverage, distinguish no candidates, partial coverage and failure, list candidates with timestamps, reasons and preview links, and support multi-select "Create clips" with per-candidate results. Group production runs and finished clips under the original recording.

Detailed screens, visual design and frontend implementation choices live in the frontend repository. The original backend contracts for it are in [the archived handoff](archive/frontend-backend-handoff.md).

## Nonfunctional requirements

| Area | Requirement and boundary |
|---|---|
| Modularity | Feature-based modules with public APIs and replaceable provider, detector, transcription, editorial, rendering and storage seams; no monolithic orchestrator |
| Persistence | PostgreSQL is authoritative for jobs/leases/reviews; immutable artifact digests identify media; recorder-local files hold raw segments |
| Safety | Validate model proposals, fence stale writers, preserve unresolved invocation reservations and never silently rotate accounts or enable paid fallback |
| Resource use | Separate recorder/media/model admission, bounded pending work and byte policies; sampled storage checks are not hard OS quotas |
| Privacy | Keep credentials, runtime playback URLs and local paths out of tracked files/model evidence/public status |
| Reproducibility | Python/uv lock, activated-environment workflow, named producer/configuration versions and recorded provenance |
| Local operation | Initial use on the owner's Windows machine; future cloud moves preserve existing boundaries rather than force a rewrite |
| Observability | Expose last successful source observation, capture progress, stage status, waits, expiry and review state; a heartbeat alone is insufficient |

## Acceptance and measurement

Implemented engineering has bounded native evidence: provider transitions, separate audio/video capture, pin/cleanup/gap behavior, stale-owner rejection, automatic source-to-queue intake, API authentication and exact-revision review. The P5 regression passed 181 tests, with dated proof in [the archived P5 review](archive/reviews/p5-review.md). The manual recording scan increment passed 220 tests with disposable PostgreSQL (3 opt-in skips) and a real-network smoke scan. These are dated implementation results, not a new test run for this document.

Evaluate useful-clip yield, scan candidate usefulness and owner pick rate, missed independently labeled moments (including quieter events), setup/payoff completeness, grounded titles, framing/caption acceptance, review effort, end-to-end latency, invocation use and storage/backlog behavior. Establish numeric quality thresholds from reviewed representative footage; current evidence does not justify a target precision, recall or clips-per-hour promise. Separate technical success, model acceptance, owner approval and later publishing outcomes.

## Release sequence and open decisions

1. Backend through P5 and manual recording scans: implemented locally, with the provider/chat/quality limits above.
2. Frontend: Night Studio implemented in its own repository, over the current API.
3. P6 Discord and P7 boot-time (installed) supervision, backup/restore drills and 24-hour and 72-hour pilots: deferred by owner. Starting and restarting the scanner and worker with the API is not deferred: `clipfarm start` does it, because the product is unusable without it.
4. Publishing, monetization integrations, multi-tenant support and cloud deployment: future proposals.

Before ongoing use, choose the approved creator/watchlist and category policy, configure local services/credentials, select an account-available model and deliberately enable editorial execution. Provider access and subscription capacity can vary. Longer unattended operation still needs the deferred operational evidence. Current follow-up is tracked in [todo](todo.md); historical design detail remains in [archive](archive/README.md).
