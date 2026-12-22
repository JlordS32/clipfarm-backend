# Current project status

Updated 24 November 2026. Backend through P5 is implemented locally. Streamer profiles group watches, recordings and clips. The Night Studio frontend lives in its own repository and uses this API. P6 Discord and P7 operational pilots are deferred by the owner.

| Area | Current state |
|---|---|
| Saved-source processing | Import, transcription/evidence, heuristic proposals, bounded editorial selection/preview, native rendering and exact-revision review |
| Durable service | PostgreSQL jobs, separate workers, leases/fencing, source/account budgets, retry and artifact retention; `clipfarm start` runs the API with a supervised scanner and worker and reports their heartbeats |
| Private API | Owner bearer authentication, source imports, job/clip/artifact access, reviews, account status and live watch controls, recording scans and picks, owner edit revisions, deletion, storage usage, dashboard events, quality figures, streamer profiles, recording analytics, custom clip layouts and the paged clip gallery and recordings library. [API reference](api.md) |
| Manual scans | "Find moments" for public YouTube recordings and Twitch VODs: resumable audio-only chunk scans, merged candidates with coverage/gaps, owner picks queued as one production run each; real-network smoke scan of a 52-minute recording in 29 seconds |
| Live intake | Persisted observation/intent, recorder assignment, rolling segments, pinned source windows and automatic queue submission |
| Providers | Public YouTube development; optional Twitch metadata/media adapters. Twitch client ID and secret are entered in Night Studio and stored encrypted; the backend obtains and renews the app token. Authenticated chat is not implemented |
| Publishing | YouTube channels connected through ClipFarm's or the owner's Google project, per-channel defaults and streamer routing, a publish draft per clip, queued uploads with resumable sessions, `unconfirmed` instead of a possible duplicate, applied-privacy checks and a shared daily quota per project. Verified with stub transports only. [API reference](api.md#publishing) |
| Credentials | Encrypted secret store (AES-256-GCM, master key in the OS keyring, a key file or an environment variable), write-only `/v1/secrets` routes with a provider check before saving, and `clipfarm secrets` commands to share or rotate the master key. API editors implemented for Anthropic, OpenAI, OpenRouter and OpenAI-compatible endpoints (models `api:<provider>/<model>`), with key checks, monthly token limits and a paid sample-moment test. No live provider call has been verified yet |
| Detection and framing | Recording scans fuse audio rise, the YouTube heatmap and chat replay into ranked candidates, with rescans. Audio-change live proposals, saved-source heuristics and conservative static webcam framing. No live chat scanning or webcam tracking |
| Model access | Codex and Claude Code editorial adapters with independent admission and terminal or dedicated credential profiles. Night Studio exposes model choice, sign-in status and reported subscription limits. Claude editing and signed-in usage are pending a live account check. A later patch of a pinned CLI release counts as compatible. Night Studio runs the editor on one source at a time: Codex, Claude Code or API keys. Proposed: a hosted multi-user (SaaS) version would likely deprecate the Codex and Claude Code subscription adapters, since they sign in one person's account on the host, in favour of API keys. They stay supported for local use |

The owner workflow verification ran 246 tests against PostgreSQL with three opt-in skips. Native FFmpeg recovery, lint, typing and wheel packaging passed. See the [implementation log](archive/log/codex-181215-2026-11-22.md).

Representative independent quality coverage, quieter-moment recall and sustained capacity remain open. A playable reviewed prototype does not establish a general benchmark, publication permission or unattended readiness. Capture-relative timing does not establish an original-broadcast offset.

Ongoing use also needs an approved watchlist and deliberate service/model configuration. See [the PRD](PRD.md), [setup](service-setup.md) and [follow-up](todo.md).

YouTube publishing is implemented, tested against stubbed Google endpoints and checked with one real upload: channel sign-in with PKCE for ClipFarm's Google project or the owner's own, several channels with streamer routing, a supervised `publisher` process with crash-safe resumable uploads, quota pauses and Night Studio panels. On 28 November 2026 the owner signed in and an approved clip uploaded and published. It was requested public and came back private, and the owner made it public in YouTube Studio. The cause is not confirmed: Google stopped forcing uploads from unaudited projects to private on 2 November 2026. See [the publishing plan](publishing-plan.md).

Monetization integrations, cloud deployment, Discord, installed supervision and 24/72-hour pilots remain outside the current completed scope. Historical sequencing and test records are preserved under [archive](archive/README.md).
