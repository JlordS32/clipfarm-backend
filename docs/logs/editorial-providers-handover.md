# Editorial providers - handover

Handover for continuing [editorial-providers-plan.md](../editorial-providers-plan.md). Full working trace is in [editorial-providers-impl.md](editorial-providers-impl.md); read it before starting. Follow AGENTS.md / CLAUDE.md, keep dumping your thought process into the impl log, and commit each verified unit.

## State

- Phase 1 added runtime selection and snapshots.
- Phase 2 added independent provider admission, preserving the Codex account row and source invocation limits. Migration and queue tests ran on a disposable PostgreSQL cluster.
- The credential and status work adds dedicated profiles, local CLI login/logout commands and owner-authenticated status routes for Codex and Claude. Codex workers use the configured profile.
- The Claude adapter, model selection for new jobs and the profile-bound usage view are implemented. Both providers still sign in through their local CLIs.

## What Phase 1 delivered

- Codex adapter and lockdown moved to `src/clip_factory/features/editorial/providers/codex/` (`agent.py`, `policy.py`) via `git mv`. The feature's public API (`clip_factory.features.editorial`) is unchanged and still exports `CodexAgent`, `RUNTIME_POLICY_VERSION`, and now `CODEX_PROVIDER`.
- `app/components.py`: `RuntimeEntry(provider, factory)`; `ComponentRegistry.agents` maps runtime id -> `RuntimeEntry`; new `provider_for_runtime(editorial_runtime, registry=None)`.
- `editorial_runtime` is an operational setting (`OperationalSettings`, `SettingsPatch`, `ServiceSettings`, env `CLIPFARM_EDITORIAL_RUNTIME`), validated against the registry in `ServiceSettings.__post_init__`.
- The selected runtime is recorded in each run snapshot at submission (`SourceRegistrar`, `submit_video_link`, `ScanService`, wired at the API import route, CLI submit, live registrar and scan builders). `operational.environment_summary` reports the configured runtime.

## Owner decisions (24 Nov 2026)

- Database for verification: the owner will provide a disposable `CLIPFARM_TEST_DATABASE_URL`. Do not run Phase 2+ tests without it; do not commit admission/fencing SQL unverified.
- Real provider calls are deferred: the owner's Claude weekly limit is at ~95%. Do not run Phase 0 gates, the Phase 3 bounded Claude call, or the Phase 5 real sign-in until the owner approves. This blocks completing Phase 0, which in turn gates the Claude-fact-dependent parts of Phases 3 and 5.
- Frontend (Phase 6) is out of scope here; it belongs to the separate frontend agent.

## Environment notes

- Tests use `unittest`, not pytest (pytest is not installed). Run, from the repo root:
  - No DB, no ffmpeg: `uv run python -m unittest discover -s tests/editorial -t tests`
  - A single module: `uv run python -m unittest discover -s tests/<dir> -t tests -p "test_x.py"`
  - DB-backed tests (`tests/settings`, `tests/scans`, API, jobs) skip unless `CLIPFARM_TEST_DATABASE_URL` is set to a disposable DSN; they create and drop schemas.
- Lint/type: `uv run ruff check src tests` and `uv run mypy`. Both are clean as of Phase 1.
- `rtk pytest` reports "No tests collected" here because the suite is unittest-based; use the `unittest` commands above. Prefix other shell commands with `rtk` per AGENTS.md.

## Phase 2 reference

Goal: quota or a sign-in wait on one provider must not block the other. Scope the single-row gate to the run's provider.

1. Migration `src/clip_factory/infrastructure/migrations/023_account_state_per_provider.sql`: give `account_state` a `provider` key with one row per provider; drop the `id=1` singleton check; migrate the existing row to `provider='codex'`. Update `invocations` to record a `provider`. Keep it forward-only; follow the existing migration style. Update `docs/schema.md` in the same unit.
2. `features/jobs/admission.py`: `reserve_invocation` takes the run's `provider` and checks `account_state` for that provider; the "one invocation at a time" slot and the source budget stay as designed but the account gate and slot occupancy become per-provider. `set_account_state`, `account_status`, `resume_account`, `reconcile_invocation` act on one provider; `resume_account` and `POST /v1/operations/resume-account` gain an optional `provider`.
3. `features/jobs/outcomes.py`: `fail` and `cancel` set `account_state` for the invocation's own provider (read it from the invocation/run), not the global row.
4. `JobQueue` wrappers (`features/jobs/queue.py`) thread `provider` through; keep the jobs feature provider-agnostic.
5. Worker call site (`app/pipeline/stages.py` `_agent`/`select`/`assess`): resolve the run's provider from its snapshot runtime with `app.components.provider_for_runtime(self.components.editorial_runtime)` and pass it to `reserve_invocation`.
6. `GET /v1/agent/status` (find it near the operations routes): return one entry per provider, and keep the current top-level fields for the default provider so the existing frontend keeps working. Update `docs/api.md`.
7. Tests: extend `tests/jobs` (admission/acceptance/resource) to prove a block on one provider still admits the other, plus the per-provider resume and status shape. All are `@requires_postgres`.

Acceptance (plan): quota on one provider leaves the other admitting; schema and API docs updated.

## Remaining gates

- The pinned Claude CLI accepted the adapter flags and dispatched `/usage` locally in a signed-out scratch profile. Fixtures verify model routing, image packaging, structured results and usage parsing. A signed-in quota read and one bounded editorial invocation still require owner approval.
- Use the pinned Codex CLI's supported device-code flow for the proposed Night Studio broker. Verify it with a scratch login before enabling it.
- The credential profiles and local account commands are documented in [service setup](../service-setup.md).

## Key files

- Plan: `docs/editorial-providers-plan.md`. Trace: `docs/logs/editorial-providers-impl.md`.
- Editorial: `src/clip_factory/features/editorial/` (contracts, runtime, providers/codex).
- Wiring: `src/clip_factory/app/components.py`, `app/settings.py`, `app/operational.py`, `app/api.py`.
- Admission/jobs: `src/clip_factory/features/jobs/{admission,outcomes,queue,leases}.py`.
- Migrations: `src/clip_factory/infrastructure/migrations/`. Schema doc: `docs/schema.md`. API doc: `docs/api.md`.
