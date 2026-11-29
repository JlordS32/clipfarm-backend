# Current follow-up

Updated 24 November 2026. Implemented backend behavior is summarized in [status](project-status.md); this list contains outstanding work only.

## Before ongoing use

- [ ] Choose the approved creator/watchlist and exact category policy; configure a local watch using [live setup](live-service.md).
- [ ] Configure the local PostgreSQL/service environment and available editorial model. Enable real editorial work deliberately; it remains disabled by default.
- [ ] Expand independently labeled/held-out footage, including clear reactions, quieter worthwhile moments, ordinary gameplay and scene/webcam changes.
- [ ] Agree useful-clip quality thresholds from reviewed examples using [the rubric](evaluation/editorial-rubric.md).

## Next workstream

- [ ] Editorial providers: Claude as a second editor and sign-in from Night Studio, per [the plan](editorial-providers-plan.md). Phase 0 CLI gates need the owner's approval for a few real calls.

- [ ] Publishing Phase 0: create the Google Cloud project and Desktop OAuth client, connect a channel and make one private test upload, per [the plan](publishing-plan.md#phase-0-for-the-owner). Phases 1-3 are implemented and stub-tested.

- [ ] Live clipping around the clock: decisions and phases L0-L6 in [the plan](live-clipping-plan.md). L0 needs the owner's approval to record one real live stream.

## Deferred or optional

- [ ] P6 Discord operations, deferred by owner.
- [ ] P7 boot-time (installed) supervision, resource/backup/restore drills and 24/72-hour pilots, deferred by owner. In-session supervision is done: `clipfarm start` runs and restarts the scanner and worker.
- [ ] Authenticated chat ingestion/token refresh and stronger quiet-moment/ML detectors, when explicitly prioritized.
- [ ] Cloud migration/remote storage, publishing and monetization integrations, as separate proposals.

The initial reviewed clip and historical setup/recovery checks are preserved in [archive](archive/README.md); completed items are not repeated here.
