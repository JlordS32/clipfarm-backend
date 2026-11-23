# Current architecture

24 November 2026. Backend through P5 is implemented locally. Streamer profiles group watches, recordings and clips. The Night Studio frontend lives in its own repository and uses the private API; Discord, unattended pilots and deployment are deferred. Product intent and release boundaries are in [the PRD](PRD.md).

```mermaid
flowchart LR
    Watch[Configured channels] --> Observer[Provider observer]
    Observer --> DB[(PostgreSQL)]
    DB --> Coordinator[Intent and session coordinator]
    Coordinator --> Capture[Leased native recorder]
    Capture --> Buffer[Rolling closed segments]
    Buffer --> Signals[Cheap moment proposals]
    Signals --> Pins[Pinned source windows]
    Pins --> Materialize[Recorder-local materializer]
    Materialize --> Queue[Durable processing queue]
    Import[Saved recording import] --> Queue
    Queue --> Prepare[Transcript and sampled frames]
    Prepare --> Editorial[Bounded editorial decisions]
    Editorial --> Render[Native render and checks]
    Render --> Review[Private owner review API]
    Review --> Assets[(Immutable artifacts)]
```

## Architecture style

**Selected (22 November 2026): modular monolith with background workers.** One Python codebase organized by feature, one PostgreSQL database and one artifact store. The API, scanner, worker and live processes are separate entry points of the same package, deployed and versioned together, and they coordinate through leased rows in PostgreSQL rather than service-to-service APIs. `clipfarm start` runs the API with a supervised scanner and worker; more workers, or a worker on another machine, scale processing without splitting the codebase. Splitting into independently deployed microservices is not planned; revisit only with a measured need.

## Ownership and boundaries

| Module                        | Owns                                                                                                                                                |
| ----------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------- |
| `streamers`                 | Streamer profiles, watch policies, observations/freshness, capture intent, observer leadership and recorder sessions                                                   |
| `providers`                 | YouTube/Twitch metadata/media adapters and explicit chat capability contracts                                                                       |
| `capture`                   | Native recording, segment manifests, pins, continuity, raw retention and source extraction                                                          |
| `detection`                 | Saved-source proposals/ranking, bounded persisted live audio-change state, and the signal series (audio rise, YouTube heatmap, chat replay) and rank fusion used by recording scans |
| `imports`, `storage`      | Attribution/source registration, immutable artifact digests and reference-aware retention                                                           |
| `jobs`                      | PostgreSQL stage scheduling, leases/fencing, retries, account/source admission and invocation reservations                                          |
| `processing`, `editorial` | Transcription/evidence/framing/rendering and validated tool-free model proposals                                                                    |
| `clips`, `api`            | Exact-revision reviews, owner boundary and private artifacts/status/commands                                                                        |
| `scans`                     | Manual recording scans: bounded audio-only chunk scanning, a fusion stage that ranks candidates from every available signal, rescans, coverage, the filtered recordings library and owner picks queued as manual video-link runs |
| `layouts`                   | Owner-designed custom clip layouts, their validation and one-frame previews; a run keeps a copy of the layout it renders with |
| `analytics`, `quality`      | Date-filtered recording analytics and the owner workflow figures (pick rate, approval rate, clips per recording) |
| `events`, `processes`, `settings` | Dashboard change feed and SSE stream, scanner/worker heartbeats, and owner-editable operational settings |
| `evaluation`                | Reproducible report analysis, independent labels and explicitly bounded new executions                                                              |
| `app`                       | Composition only: `settings`/`components` (configuration and component registry), `api`, `commands/` (CLI entry points), `pipeline/` (stage actions and offline pipeline), `worker/` (contained stage processes), `live/` (observer, recorder and moment processes) and `scanning` (recording scan loop) |
| `infrastructure`            | PostgreSQL connection pool and the shared schema migrations                                                                                         |

Observer, coordinator, recorder, moment intake, recording scanner, processing worker and API have separate entry points. Recording is independent of slow transcription/model/render work. Shared PostgreSQL admission protects configured slots; recorder-local materialization uses the recorder node's storage. The architecture allows later remote adapters, but multi-host deployment/object storage is not implemented.

## Source and processing lifecycle

Provider facts update persisted intent; the coordinator reconciles freshness, capacity and drain requests. Recorder ownership is leased and fenced. Runtime playback URLs are resolved afresh and remain in memory. Closed segments carry sequence, local media times, UTC mapping and reconnect epoch. Unpinned media ages out; pending source windows protect required pre/post-roll. Gaps or epoch crossings prevent silent concatenation.

The materializer validates an immutable source window, preserves capture-relative provenance and admits it under the recorder lease in the same transaction as queue submission. The processing worker runs `prepare -> select -> render -> assess`, with rejection/review as valid bounded outcomes. Selection and sampled preview use the subscription-authenticated Codex adapter; code performs execution and validates every edit. Default source invocation ceiling is three, with one automatic rerender. Owner review is tied to an exact rendered database revision ID and artifact digest.

The API queues commands and reads persisted state; it does not own long-running capture. Filesystem blobs alone do not establish a winning result: database registration must succeed under the active lease. Unknown model outcomes keep their reservation for explicit reconciliation.

## Current limits

One recorder initially, configurable capacity beyond three. Live proposals currently use relative audio changes; anonymous live chat is unavailable. Recording scans add the YouTube heatmap and the public chat replay of a finished live stream when they exist. Framing is conservative static sampling, not continuous webcam tracking. Source windows are at most 120 seconds and final clip policy defaults to at most 60 seconds. Selected sources/revisions persist separately from the raw rolling buffer.

Editorial execution remains disabled by default. Real model quality, representative quiet-moment recall and sustained unattended throughput remain unproven. P7 operational pilots are deferred, not completed by bounded tests.

Use [service setup](service-setup.md), [live setup](live-service.md), [API](api.md), [schema](schema.md), [evaluation](evaluation-guide.md) and [framing](framing.md) for operational details. Historical alternatives and test records belong to [archive](archive/README.md).
