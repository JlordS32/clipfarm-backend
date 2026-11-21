# Implementation plan review

> Archived historical document. It may describe superseded behavior or old acceptance status. Use [active documentation](../../README.md) for current instructions.


Reviewed 20 November 2026. Scope: modularity, future ML integration, continuous source observation, storage and multi-stream growth. Findings refer to draft 1; the proposed remedies are incorporated in [draft 2](../implementation-plan.md). They are documentation changes, not implemented or runtime-validated capabilities.

## Outcome

Keep the local-first P0-P7 sequence. The current heuristic detector is an accepted starting point, not a quality benchmark. The most important changes are explicit module contracts and a persistent source observer, with evidence/versioning and admission policies that allow later replacements.

Implementation remains deferred until requested. No new ML runtime, continuous semantic scan, training pipeline, host or publishing integration is introduced by this review.

## Findings and changes

| Priority | Gap in draft 1 | Consequence if left implicit | Change in draft 2 | Required implementation evidence |
|---|---|---|---|---|
| High | Continuous monitoring was mentioned inside the coordinator, without a full observer lifecycle | A supplied live URL could still be required after restart; duplicate or missed transitions could create broken capture behavior | P5 and section 3.2 define a supervised source observer, persisted observations/intent, unknown/stale states and coordinator reconciliation | Already-live startup, live/offline/category transitions, provider failure, leadership loss and duplicate events produce correct capture intent without duplicate sessions |
| High | Feature folders and an editorial provider boundary existed, but detector/ranker/media substitution was underspecified | Replacing a heuristic with ML could require changes in capture, queues or API handlers | P1-P2 and section 3.1 add typed feature-owned detector, ranker, transcriber and renderer contracts with configuration-only wiring | Substitute lightweight test adapters and run downstream invariants; reject incompatible contracts and invalid output |
| High | Stage versions existed, but inference implementations, model artifacts and score semantics were not explicit | Old predictions could be reused after a model change or unrelated scores could be compared as probabilities | Store relevant implementation/contract/configuration/model identities and keep source, feature, prediction and edit versions distinct | Reanalysis retains old results; changed model identity invalidates its own cache; unsupported score combinations fail |
| Medium | Review feedback existed, but later dataset preparation and sampling bias were not addressed | Training could confuse expired work with bad moments or learn only the heuristic's preferred examples | Section 3.3 retains bounded provenance, separate labels, negative/rejected examples and independent source-window evaluation | Missing reviews stay unlabeled; export reports expired inputs; later evaluation separates overlapping broadcasts/windows |
| Medium | Configurable capacity and leases existed, but fair cross-stream admission was implicit | One busy source could consume all processing capacity even with extra workers | P3/P7 and section 3.4 add per-stream/stage budgets, fair scheduling and source-scoped algorithm state | Replay more than three registered channels under low capacity; work remains bounded and streams receive eligible processing slots |
| Medium | Rolling segments and artifact storage were described, but the database/download distinction was easy to miss | Implementation could store media blobs in ordinary job rows or assume clipping avoids continuous live bandwidth | Section 3.5 explicitly separates database state, temporary rolling footage and retained candidate/output artifacts | Old unpinned footage expires; active input survives cleanup; finalization and cleanup recover after failure |

## Observer proposal

Source observation is ordinary backend code in the `streamers` feature, exposed through a dedicated process entry point. It checks a configured watchlist through `StreamProvider`. The coordinator consumes persisted capture intent and owns capacity/recorder assignment. Detection and editorial workers inspect captured evidence separately.

| Observed or requested state | Proposed behavior |
|---|---|
| Enabled channel is already live on observer startup | Reconcile the known broadcast and request capture if eligible and capacity allows |
| Fresh eligible live transition | Persist observation and capture intent; coordinator creates or reuses one session |
| Provider lookup fails or observation becomes stale | Show unknown/stale state and last successful check; apply bounded retry and configured grace rather than invent offline status |
| Confirmed offline or disallowed category | Reconcile a stop/drain according to configured confirmation and post-roll policy |
| Owner disables a channel | Update desired state and request drain without waiting for a new provider event |
| Eligible source with no recorder capacity | Keep visible pending intent and reconsider it; do not exceed capacity |
| Observer restarts or receives duplicate notifications | Resume from persisted state and reconcile idempotently |

The owner initially configures one channel once, rather than supplying a new video URL every session. Later discovery can select from an approved creator/category pool if enabled by policy. The original skill has live-recording code for a supplied URL; it does not by itself provide this persistent watchlist lifecycle.

## Module replacement policy

Keep the same source/candidate/revision contracts when replacing an implementation. Do not pass concrete model classes, framework tensors or provider-specific result objects across feature boundaries. Large features and media move through artifact references; bounded validated metadata identifies them.

Initially ship one heuristic detector/ranker, the selected speech model, native FFmpeg rendering and the Codex editorial adapter. Test alternatives can establish substitution without shipping a general plugin platform. A later learned ranker may change candidate priority while leaving capture and rendering untouched. A future detector may propose different intervals, with its own versioned results and evaluation.

Model inference, dataset preparation, feature extraction, training and evaluation remain separate responsibilities. Promotion/rollback selects explicit tested model/configuration versions. Optional shadow inference has its own budget and cannot launch edits or change production approval state.

## Storage clarification

The live recorder continuously receives media into a short local buffer; this still consumes live bandwidth. The service keeps roughly ten minutes of unpinned segments plus protected active inputs, bounded by byte budgets. Selected windows are copied/materialized into immutable candidate sources and processed into clips. The whole broadcast is not retained by default.

PostgreSQL stores watch/session state, timing, jobs, artifact references, predictions and reviews. Video/audio/model payloads live in the artifact store. Later object storage changes that adapter; it does not change the clip/review API or make recorder-local segments directly accessible to every worker.

## Remaining limits and verification

- Heuristic detection can miss quiet moments and mistake game dialogue for streamer reactions. Keep this limitation visible; semantic scanning and ML improvements remain later work.
- A successful local clip or interface substitution test does not prove hosted uptime, GPU throughput, source access or sufficient subscription allowance.
- Observer polling introduces detection delay and can fail while its own process remains alive. Record observation freshness independently from heartbeats and capture progress.
- ML-ready provenance cannot recover recordings already expired by retention. Future dataset requirements must include an explicit retention/storage decision.
- The P0 runtime feasibility checks, PostgreSQL concurrency tests, source-provider checks and P7 fault/soak evidence are still required. This review ran documentation consistency checks only.

The plan is suitable for a modular first implementation increment once development is requested. The service is not yet implemented or proven to run unattended 24/7.
