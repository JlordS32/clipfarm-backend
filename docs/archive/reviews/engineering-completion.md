# Saved-source engineering completion

> Archived historical document. It may describe superseded behavior or old acceptance status. Use [active documentation](../../README.md) for current instructions.


21 November 2026. Scope: the remaining engineering items in [the completion plan](../engineering-completion-plan.md), through the current saved-source service. This does not declare P5-P7 or production readiness complete.

## Delivered

- Automatic source-bound webcam-region estimation with conservative fallback and a validated native reaction layout. Typed detector/estimator interfaces allow later ML replacements.
- Framing evidence survives offline/durable packets and preview filtering. Script-provided source IDs, dimensions, timestamps and rectangles are validated before editorial execution and again at rendering. Model text never becomes an arbitrary filter.
- Reproducible evaluation CLI/manifests with analysis by default, explicit bounded execution, persistent source-digest accounting, retained ambiguous reservations and exact-revision review handling. Only independently labeled verified sources earn quality metrics.
- Actual FFmpeg encoding and cached Whisper/CTranslate2 inference interruption/restart tests using the production worker containment/bootstrap path. Sources/provenance survive; failed attempts cannot publish and stale owners remain fenced.
- Bounded shared media admission: prepare 1, render 1, combined 2 by default. Account model admission is separate. SQL capacity checks occur under the existing admission lock and count only live leases. Cancellation/completion/expiry release logical slots. Configurable capacity beyond three is tested; these are database-wide caps for the current local service, not a multi-host node allocator or hard RAM limit.

## Observed checks

The final full suite passed 122 tests in 104.649 seconds with no skips, including native PostgreSQL, FFmpeg, installed-CLI protocol mocks, OpenCV and opt-in cached Whisper tests. Strict mypy passed for 65 source files; Ruff lint and formatting passed. The locked environment passed compatibility checks for 49 installed packages, and the dependency audit found no known vulnerabilities or adverse project statuses in those packages. The built wheel contains the three SQL migrations, framing/evaluation/resource modules and evaluation entry point. Documentation links, manifest validation, ignored local state and the identical AGENTS.md/CLAUDE.md mirror also passed checks.

The final native fault drills measured checkpoint working sets of 738,430,976 bytes for Whisper and 825,589,760 bytes for FFmpeg on this machine. Their interruption/restart cases completed in 46.750 and 11.735 seconds respectively. These are observations, not guaranteed capacity or hard memory ceilings. Restarts completed with real transcribed words or a decoded rendered clip. [The native recovery report](native-processing-recovery.md) records the proof method and timing variability.

The new evaluation analysis verified both existing source identities, imported their recorded usage and correctly suppressed quality metrics for non-independent labels. It reports missing representative coverage. No new editorial calls came from evaluation analysis or automated tests. One separate bounded real preview call rejected the synthetic camera-panel compatibility fixture. The original owner-reviewed clip remains unchanged.

Scoped agents implemented/reviewed framing, evaluation and native tests; independent reviews found and prompted fixes for early framing source/evidence validation and non-independent/mismatched scoring. Final local review also fixed total-budget admission so every supplied historical report is charged before any new case can execute, with a regression test. One agent hit its usage limit during resource-cap work. The primary agent completed that unit and its real PostgreSQL tests locally, without account/billing fallback. No deployment, publishing or remote push occurred.

## Remaining milestones and evidence

Broader independently labeled/held-out footage and final quality thresholds remain iterative evaluation, not something code can manufacture. Static estimation does not prove continuous webcam identity/tracking or unsampled scene coverage. Scratch/model/database storage and long-run resource/restore procedures still require the operational pilot; artifact cleanup remains explicit.

P5 provider observation/live rolling capture, P6 Discord, P7 supervision/24-hour and 72-hour pilots, frontend, publishing and cloud deployment remain separate work. Unattended editorial stays disabled by default. [The checklist](../../todo.md) distinguishes completed engineering from these later items.
