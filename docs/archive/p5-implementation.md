# P5 implementation and acceptance

> Archived historical document. It may describe superseded behavior or old acceptance status. Use [active documentation](../README.md) for current instructions.


Selected 21 November 2026. P5 is authorized. Frontend work belongs to a separate agent; P6 Discord, P7 pilots, publishing and deployment are deferred.

## Units

1. Persist configured channels, observations, leadership, capture intent and recorder ownership in PostgreSQL. Provider failure is unknown, with last good state and grace visible. Duplicate observations/restarts must not duplicate broadcast sessions. Polling/coordinator and recorder are separate processes.
2. Provide replaceable provider/media/chat contracts, anonymous YouTube development resolution and bounded optional Twitch access. Persist canonical public provenance only; short-lived playback URLs and credentials never enter status/evidence/logs. Chat unavailable differs from quiet chat.
3. Capture separate or muxed audio/video into closed timestamped segments, targeting 15 seconds. Keep a ten-minute unpinned rolling window with byte limits, epochs and explicit gaps. Pin candidate pre/post-roll before cleanup and reject windows crossing gaps. Reserved recorder capacity is independent of media/editorial workers.
4. Generate replaceable audio/chat proposals using bounded persisted per-session state, pre/post-roll, overlap merging and cooldown. Materialize immutable bounded source windows on the recorder node and submit through P2-P4 idempotently. Preserve original URL, broadcast offsets and signal provenance. Storage/backlog pressure is visible and bounded.
5. Add authenticated backend controls/status plus separate CLI entry points. Test observer startup/transitions/staleness/lease loss, more than three configured channels at low capacity, reconnects, separate media, pins/gaps, restart/idempotency and independent capture during slow processing. Perform a bounded live transport check where access permits; document unavailable external access honestly.

## Verification and handoff

Run relevant native PostgreSQL/media tests, strict typing, Ruff, dependency checks and packaging. Use scoped independent reviewers under AGENTS.md. Commit verified units locally. Leave no test recorder or provider session running. Record reproducible commands, endpoints and limitations for the future frontend agent. Do not claim P7 unattended readiness from bounded P5 tests.
