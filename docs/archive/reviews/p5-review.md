# P5 backend verification

> Archived historical document. It may describe superseded behavior or old acceptance status. Use [active documentation](../../README.md) for current instructions.


21 November 2026. The owner authorized P5 and deferred P6/P7. Frontend implementation belongs to a separate agent. This increment adds local source observation, coordination, recording and automatic saved-source intake; it does not install supervision, publish clips or claim unattended production readiness.

## Delivered and checked

- PostgreSQL watches, observations/last-success freshness, leadership fencing, atomic capture intent, confirmed offline/category grace, stale handling and persisted recorder sessions. Provider/broadcast uniqueness prevents alias duplicates. Four recorder slots across six configured watches prove capacity beyond three and visible pending intent.
- Replaceable YouTube/Twitch metadata and media adapters. Bounded yt-dlp/Helix access, canonical public provenance, safe reason codes and runtime-only playback URLs. Current anonymous chat is explicitly unavailable, with audio-based moment intake.
- Native FFmpeg muxed/separate-input recording into closed segments, a ten-minute unpinned rolling buffer, physical byte checks, reconnect epochs and timestamp/sequence continuity checks. Pins include future post-roll. Cleanup preserves pinned footage, removes old unpinned media and reclaims failed-epoch/retired orphans.
- Persisted bounded audio-baseline state, overlap merging/cooldown, pinning, native source extraction and existing durable queue submission. Per-session analysis/materialization serialization is independent of recorder ingestion. Capture source context preserves identity, signal semantics and capture-relative timing; original broadcast offset remains unknown.
- Separate observer/coordinator/recorder/moments CLI commands and authenticated watch/status/control endpoints. No frontend code or dependencies were introduced.

The final full suite passed **181 tests in 99.516 seconds with no skips**, using real PostgreSQL, FFmpeg/OpenCV, installed-CLI protocol mocks and opt-in offline cached Whisper inference. This includes 15 streamers tests, 16 capture tests, five native live integration tests and six recorder-control tests. The five initial audio/chat component tests, provider/CLI tests and existing API suite also pass. Tests perform no model-service calls.

Strict mypy passed for 93 source files. Ruff lint/format passed. The locked environment passed compatibility checks for 50 packages; the dependency audit found no known vulnerabilities or adverse project statuses. The built wheel contains six SQL migrations, the live modules and `clipfarm-live` entry point. Code-graph impact inspection covered existing source registration, queue admission and API entry paths. Documentation links, sanitized watch validation, ignored runtime/credential paths and the identical AGENTS.md/CLAUDE.md mirror were checked before completion.

## Native evidence

The local end-to-end fixture uses 60 seconds of synthetic separate video/audio with an amplitude change around 20 seconds. Automatic analysis generated a source window of roughly 47 seconds, materialized playable audio/video, registered immutable provenance and queued one P2-P4 job. Repeated processing did not duplicate it, pins released after registration and the invocation table remained empty. Other cases prove lease loss immediately before admission cannot register a stale result, missing footage is marked missed, candidate pause preserves capture and application status exposes the same persisted state.

A separate bounded external transport check observed IShowSpeed offline and used the public LofiGirl Music stream strictly as a transport fixture. Fresh separate video/audio produced a 15,000 ms, 1920x1080 segment with audio, 2,489,469 bytes. The recorder stopped after 12.844 seconds, and all temporary media was removed. Only sanitized metadata/script remain in ignored `output/engineering/p5-live-probe`. This was not a GTA highlight test, stream selection policy or model call.

## Review findings resolved

Scoped agents implemented/reviewed providers, observation and capture; a separate test-writing pass exercised actual application integration. Reviews found and prompted fixes for stale materialization admission, alias broadcast duplication, mutable-window races, pressure-generated raw orphans, analysis-pin starvation at capacity one, and epoch reuse after storage pressure clears.

Native integration also exposed a PostgreSQL self-deadlock: an outer detector-state foreign-key insert held KEY SHARE while a nested capture fence requested FOR UPDATE on the same session. FOR NO KEY UPDATE preserves lease mutation serialization while allowing that foreign-key lock. Integration connections use a five-second lock timeout so a regression fails instead of hanging. A final regression run found one pre-existing mock that rejected the new optional queue guard keyword; its interface stub was updated and the full suite rerun successfully.

Final source admission validates the recorder lease inside the same transaction as queue admission. Detector/materializer share a per-session advisory lock, so window extension cannot race extraction. One analysis pin is reserved separately from pending candidate capacity. Failed/reclaimed recording epochs remove unregistered orphan files, and ledger pressure advances the epoch before resuming. No account/billing fallback, persistent watch registration, publishing or remote push was performed during validation.

## Limits and next work

This completes the initial local P5 backend with audio proposals and explicit chat unavailability. Continuous authenticated chat ingestion, token refresh and low-frequency semantic scanning are not implemented. The replaceable interfaces and chat-burst component preserve those extension points. Representative editorial quality, quiet-moment recall and held-out labels remain separate evaluation work.

Raw byte checks are sampled policies and can briefly overshoot; they are not OS filesystem quotas. Increasing recorder capacity multiplies raw storage needs. Node-local materialization requires matching node ID/storage, and shared policy configuration must stay consistent. UTC mapping is recorder-derived; capture-relative offsets are not verified original-broadcast offsets. External provider access is subject to availability and normal authentication.

Discord, installed supervision, backup/restore drills, 24/72-hour unattended pilots, frontend, publishing and deployment were not part of this implementation. The next authorized workstream is the separately delegated frontend. Use [P5 setup](../../live-service.md) and the [backend handoff](../../frontend-backend-handoff.md).
