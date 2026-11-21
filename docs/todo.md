# Current follow-up

Updated 21 November 2026. Implemented backend behavior is summarized in [status](project-status.md); this list contains outstanding work only.

## Before ongoing use

- [ ] Choose the approved creator/watchlist and exact category policy; configure a local watch using [live setup](live-service.md).
- [ ] Configure the local PostgreSQL/service environment and available editorial model. Enable real editorial work deliberately; it remains disabled by default.
- [ ] Expand independently labeled/held-out footage, including clear reactions, quieter worthwhile moments, ordinary gameplay and scene/webcam changes.
- [ ] Agree useful-clip quality thresholds from reviewed examples using [the rubric](evaluation/editorial-rubric.md).

## Next workstream

- [ ] Implement the separately delegated frontend for watch configuration, operational status, "Find moments" scans and picks, authenticated playback and exact-revision review using [the API](api.md) and [handoff](frontend-backend-handoff.md).

## Deferred or optional

- [ ] P6 Discord operations, deferred by owner.
- [ ] P7 boot-time (installed) supervision, resource/backup/restore drills and 24/72-hour pilots, deferred by owner. In-session supervision is done: `clipfarm start` runs and restarts the scanner and worker.
- [ ] Authenticated chat ingestion/token refresh and stronger quiet-moment/ML detectors, when explicitly prioritized.
- [ ] Cloud migration/remote storage, publishing and monetization integrations, as separate proposals.

The initial reviewed clip and historical setup/recovery checks are preserved in [archive](archive/README.md); completed items are not repeated here.
