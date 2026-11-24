# Current project status

Updated 24 November 2026. Backend through P5 is implemented locally. Streamer profiles group watches, recordings and clips. The Night Studio frontend lives in its own repository and uses this API. P6 Discord and P7 operational pilots are deferred by the owner.

| Area | Current state |
|---|---|
| Saved-source processing | Import, transcription/evidence, heuristic proposals, bounded editorial selection/preview, native rendering and exact-revision review |
| Durable service | PostgreSQL jobs, separate workers, leases/fencing, source/account budgets, retry and artifact retention; `clipfarm start` runs the API with a supervised scanner and worker and reports their heartbeats |
| Private API | Owner bearer authentication, source imports, job/clip/artifact access, reviews, account status and live watch controls, recording scans and picks, owner edit revisions, deletion, storage usage, dashboard events, quality figures, streamer profiles, recording analytics, custom clip layouts and the paged clip gallery and recordings library. [API reference](api.md) |
| Manual scans | "Find moments" for public YouTube recordings and Twitch VODs: resumable audio-only chunk scans, merged candidates with coverage/gaps, owner picks queued as one production run each; real-network smoke scan of a 52-minute recording in 29 seconds |
| Live intake | Persisted observation/intent, recorder assignment, rolling segments, pinned source windows and automatic queue submission |
| Providers | Public YouTube development; optional Twitch metadata/media adapters. Authenticated chat and token refresh are not implemented |
| Detection and framing | Recording scans fuse audio rise, the YouTube heatmap and chat replay into ranked candidates, with rescans. Audio-change live proposals, saved-source heuristics and conservative static webcam framing. No live chat scanning or webcam tracking |
| Model access | Subscription-authenticated Codex adapter, per-provider admission and selectable terminal or dedicated credential profiles. The owner can check both CLI logins and read Codex subscription limits from Night Studio. CLI sign-in and status work for Claude, whose editorial runtime is planned |

The owner workflow verification ran 246 tests against PostgreSQL with three opt-in skips. Native FFmpeg recovery, lint, typing and wheel packaging passed. See the [implementation log](archive/log/codex-181215-2026-11-22.md).

Representative independent quality coverage, quieter-moment recall and sustained capacity remain open. A playable reviewed prototype does not establish a general benchmark, publication permission or unattended readiness. Capture-relative timing does not establish an original-broadcast offset.

Ongoing use also needs an approved watchlist and deliberate service/model configuration. See [the PRD](PRD.md), [setup](service-setup.md) and [follow-up](todo.md).

Publishing, monetization integrations, cloud deployment, Discord, installed supervision and 24/72-hour pilots remain outside the current completed scope. Historical sequencing and test records are preserved under [archive](archive/README.md).
