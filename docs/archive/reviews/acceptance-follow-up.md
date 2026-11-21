# Acceptance follow-up review

> Archived historical document. It may describe superseded behavior or old acceptance status. Use [active documentation](../../README.md) for current instructions.


Updated 21 November 2026 (Australia/Sydney).

## Outcome and scope

Public YouTube is the selected development source. The local P0 editorial/source feasibility gate is supported by real structured model calls, native restriction tests, anonymous uploaded/live/category/unavailable metadata probes and bounded media retrieval. Twitch is an optional later adapter; owner credentials and bounded authenticated API checks subsequently passed on 21 November. No continuous source observer or live recorder was implemented in this follow-up.

A new 100-second GTA RP development source completed autonomous selection, title/caption creation, native rendering and model preview in two invocations. The resulting 37.567-second clip is ready for owner review, with owner_approved=false. The independent assistant pre-label was recorded before model output and remained needs_review because only transcript and sampled frames were inspected. This is a functional positive path, not a completed quality benchmark.

## Code and review changes

- Named typed detector/ranker configuration now serves CLI and saved-source service wiring. Jobs resolve their recorded IDs. Configuration validation does not construct algorithm instances in API/settings or non-preparation stages, preserving separation from expensive future ML initialization.
- Candidate and ranked outputs are validated for source identity, valid bounded intervals, finite scores, unique IDs and references to unchanged actual proposals.
- Frame sampling records observed decoded PTS independently of requested time, with source-origin normalization and bounded missing-tail fallback. Native cases include non-grid seeks, short/single-frame videos, shifted origins and VFR gaps. Source snapshot p3-offline-v3 and offline report p2-offline-v2 explicitly identify the observed-PTS sampler; old evaluation artifacts were not rewritten.
- Unknown launched editorial exits, disconnects, timeouts and missing/unreadable completion evidence retain ambiguity and block automatic retry/account reuse. Known quota/auth failures remain explicit. Failure usage/events metadata survives where available.
- Windows supervisors own process-lifetime containment before spawning. A bootstrap readiness gate prevents application adapters from starting before per-stage containment. Native testing found the venv redirector's separate interpreter/job; base-interpreter launch with CPython's venv marker preserves environment resolution and allows a verified PID handshake. Normal per-stage closure and hard-killed supervisors terminate their descendants.
- API provenance serialization preserves valid HTTP(S) URLs with path/query punctuation while retaining private local-path/DSN filtering. Source provenance rejects embedded URL credentials, and serialization redacts such values. Wrong and duplicate bearer tests fail before parsing.
- Real PostgreSQL acceptance cases protect approved revision/source references during retention, preserve media processing during account waits, fence cancelled/expired publishers and retain source budgets across retries/reanalysis.
- Native CLI import checks show stable source identity/provenance from unrelated working directories.

## Validation

75 tests passed with native PostgreSQL and FFmpeg, including the opt-in installed-CLI protocol mock checks. The tests do not call real model services. Ruff lint/format and strict mypy passed. The wheel built with all three migrations and new modules; locked dependency audit reported no known vulnerabilities or adverse statuses in 48 audited packages. This is an advisory check, not a security guarantee.

A resumed run initially encountered a stopped development database and timed out during class setup. The database was started and verified before the successful rerun. Earlier failed native containment tests were retained until the venv launch/handshake fix passed; assertions were not removed to force success.

Scoped agents performed code/scope review, test writing and independent follow-up reviews. Roles were constrained by instruction, not claimed as tool-enforced permissions. No nested agents, account switching, billing fallback, deployment or remote push occurred. Generated media, database data and full runtime diagnostics remain ignored. Source metadata retained locally was reduced to provenance fields rather than playback URLs.

## Reproduce checks

After the normal setup and environment activation:

```powershell
ruff check src tests
ruff format --check src tests
mypy
$env:CLIPFARM_TEST_CODEX = 'true'
python -m unittest discover -s tests -v
Remove-Item Env:CLIPFARM_TEST_CODEX
```

Supply a dedicated PostgreSQL test connection through CLIPFARM_TEST_DATABASE_URL and CLIPFARM_DATABASE_URL to include integration tests. Without those variables, database tests skip. CLIPFARM_TEST_CODEX enables only the loopback protocol-mock tests with an isolated empty Codex home, not real account calls. Native FFmpeg and Windows are required for their respective checks. Do not treat skipped checks as verified.

The existing local-file pipeline still accepts recordings, not arbitrary online URLs. Public YouTube retrieval in this follow-up was a bounded development preparation step using yt-dlp 2026.10.26; the packaged P5 provider/observer remains future work. New implementations are registered in app/components.py without arbitrary dynamic imports. CLI selection uses --detector and --ranker; service submission defaults come from CLIPFARM_DETECTOR_ID and CLIPFARM_RANKER_ID. Only baseline registrations ship today; tests inject separate fixtures.

## Remaining acceptance

The owner subsequently watched the clip and gave positive initial feedback on 21 November. Final quality thresholds and broader representative acceptance remain pending. More independent/held-out sources, strong reactions, quiet events and scene/webcam changes are needed. Blur/fill remain supported; automatic reaction/webcam estimation is unfinished. Controlled sleeping stages prove supervisor/lease recovery, while native rendering/transcription happy paths are tested separately; internal Whisper/FFmpeg interruption and long-duration resource/fault drills remain open. Channel offline transitions, precise game eligibility, capture continuity, Discord, the unattended pilot and deployment remain later milestones.

See [the gate ledger](acceptance-gates.md) and [owner checklist](../../todo.md). No production 24/7 readiness or publishing approval is claimed.
