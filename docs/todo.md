# Current follow-up

Updated 23 November 2026. Implemented backend behavior is summarized in [status](project-status.md); this list contains outstanding work only.

## Before ongoing use

- [ ] Choose the approved creator/watchlist and exact category policy; configure a local watch using [live setup](live-service.md).
- [ ] Configure the local PostgreSQL/service environment and available editorial model. Enable real editorial work deliberately; it remains disabled by default.
- [ ] Expand independently labeled/held-out footage, including clear reactions, quieter worthwhile moments, ordinary gameplay and scene/webcam changes.
- [ ] Agree useful-clip quality thresholds from reviewed examples using [the rubric](evaluation/editorial-rubric.md).

## Next workstream

- [ ] Claude Code: implement the proposed Find-moments nominators and payoff ranker in [the detection roadmap](detection-roadmap.md). Audio-only scanning stays until that work is selected and shipped.

## Streamer profiles

Implemented: recordings, clip jobs and clips group under auto-created streamer profiles. See [the API](api.md) and [schema](schema.md). Night Studio lists Streamers and can filter recordings, clips and clip jobs by `profile_id`.

## Deferred or optional

- [ ] P6 Discord operations, deferred by owner.
- [ ] P7 boot-time (installed) supervision, resource/backup/restore drills and 24/72-hour pilots, deferred by owner. In-session supervision is done: `clipfarm start` runs and restarts the scanner and worker.
- [ ] Authenticated chat ingestion/token refresh and stronger quiet-moment/ML detectors, when explicitly prioritized.
- [ ] Cloud migration/remote storage, publishing and monetization integrations, as separate proposals.

The initial reviewed clip and historical setup/recovery checks are preserved in [archive](archive/README.md); completed items are not repeated here.
