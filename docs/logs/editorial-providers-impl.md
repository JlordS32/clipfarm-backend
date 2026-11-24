# Editorial providers implementation log

Running log for implementing [editorial-providers-plan.md](../editorial-providers-plan.md). Newest entries at the bottom of each phase. This is a working trace, not a doc of record; the API, schema and status docs are updated in Phase 7.

## Constraints noted at start (24 November 2026)

- The owner's Claude weekly limit is at 95%, and claude-mem memory saving is paused. Any phase needing real Claude CLI calls (Phase 0 gates, the one bounded Phase 3 call, the Phase 5 real sign-in) must wait for explicit owner approval, since it spends subscription quota. Codex real calls equally need approval.
- Phase 6 (Night Studio frontend) belongs to the separate frontend agent per AGENTS.md and is out of scope here.
- Backend work order chosen: Phases that need no real provider calls first (1 runtime selection, 2 account state per provider), then pause for approval on the gate/adapter/broker phases.

## Phase 1 - Runtime selection

Goal (plan): move Codex under `providers/codex`; add the `editorial_runtime` setting and record it in the run snapshot instead of a constant; make the component registry key runtimes to providers. Acceptance: existing runs unchanged, Codex behaviour identical, tests for snapshot and settings.

### Starting map (verified by reading the code)

- Contract `EditorialAgent` and `Decision`/`PreviewAssessment` live in `features/editorial/contracts.py` (shared, provider-agnostic).
- `features/editorial/codex.py` is `CodexAgent`; `features/editorial/policy.py` is the Codex lockdown and `RUNTIME_POLICY_VERSION = "codex-tool-free-v1"`; `features/editorial/runtime.py` holds both shared process containment (`run_editorial`, `EditorialFailure`, budget/disabled errors) and Codex-specific helpers (`codex_command`, `subscription_environment`, `execution_usage`, `reported_failure`, `KNOWN_FAILURE_CODES`).
- `app/components.py`: `ComponentRegistry.agents` maps runtime id -> `AgentFactory`; `ComponentConfig.editorial_runtime` already defaults to `RUNTIME_POLICY_VERSION` and is part of the snapshot; `create_agent`/`validate_component_config` look the runtime up in `agents`.
- Snapshot: `pipeline_snapshot` already carries `editorial_runtime` but every caller lets it default to the constant. The worker (`app/pipeline/stages.py`) rebuilds `ComponentConfig.from_snapshot` and re-derives `pipeline_snapshot` for a self-consistent check, so recording a real selected runtime is safe as long as the runtime is registered.
- Threading of per-run component ids today: `detector_id`/`ranker_id` flow statically from `ServiceSettings` through `SourceRegistrar`, `submit_video_link`, `ScanService`, the API import route and the live/scan builders. `editorial_enabled` instead flows into the API route as a `Callable[[], bool]` read from `effective_settings` at request time.

### Decisions

- Keep churn minimal and behaviour identical: move only `codex.py` -> `providers/codex/agent.py` and `policy.py` -> `providers/codex/policy.py`. Leave `runtime.py`, `contracts.py`, `recording_box.py` at the feature root as shared. The Codex-specific helpers still in `runtime.py` get split out when Claude needs its own failure mapping (Phase 3); noted as deferred so Phase 1 stays small.
- Registry keyed by runtime with a provider: introduce a small `RuntimeEntry(provider, factory)` and change `ComponentRegistry.agents` to map runtime id -> `RuntimeEntry`. Add `provider_for_runtime(config, registry)` for Phase 2's per-provider admission. Add `CODEX_PROVIDER = "codex"` beside `RUNTIME_POLICY_VERSION`.
- `editorial_runtime` as an operational setting (plan), alongside `default_model`. It becomes a `ServiceSettings` field included in `OperationalSettings`, so `effective_settings` reflects live owner changes. Validation that the value is a registered runtime happens in `ServiceSettings.__post_init__` via `validate_component_config`.
- Record the selected runtime at submission: mirror the existing threading exactly - a request-time callable at the API import route (like `editorial_enabled`), and static `ServiceSettings.editorial_runtime` for the CLI submit and live paths (like `detector_id`). The scan service takes a `Callable[[], str]` so scan picks follow live operational changes, matching its `max_candidates` callable. Per-run selection from the frontend is a later concern and is left out.

### What changed

- Files moved with `git mv`: `editorial/codex.py` -> `editorial/providers/codex/agent.py`, `editorial/policy.py` -> `editorial/providers/codex/policy.py`. New `providers/__init__.py` and `providers/codex/__init__.py` expose the provider's public names; `CODEX_PROVIDER = "codex"` added in `policy.py`. The feature's `__init__.py` now re-exports from `providers.codex` and adds `CODEX_PROVIDER`, so external imports (`clip_factory.features.editorial`) are unchanged.
- `app/components.py`: new `RuntimeEntry(provider, factory)`; `ComponentRegistry.agents` maps runtime id -> `RuntimeEntry`; `create_agent` uses `.factory`; new `provider_for_runtime(editorial_runtime, registry)`.
- Settings: `OperationalSettings`/`SettingsPatch` gain `editorial_runtime` (pattern-checked); `ServiceSettings` gains the field, reads `CLIPFARM_EDITORIAL_RUNTIME`, and `__post_init__` validates it against the registry via `validate_component_config`.
- Snapshot threading: `SourceRegistrar`, `submit_video_link` and `ScanService` pass the configured `editorial_runtime` into `pipeline_snapshot`; wired at the API import route, CLI submit, live registrar and scan service builders. `operational.environment_summary` reports `settings.editorial_runtime` instead of the constant.
- Test imports updated for the moved modules; `tests/editorial/test_runtime_selection.py` added; a runtime round-trip/rejection case added to `tests/settings/test_settings.py`.

### Verification

- `uv run ruff check src tests`: clean (after one auto-fixed import order). `uv run mypy`: success, 168 files.
- `unittest`: `tests/editorial` (29, 2 opt-in skips), `tests/editorial/test_runtime_selection.py` (5), `tests/pipeline/test_component_substitution.py` (7, exercises the submission -> worker snapshot verification) all pass.
- Not run locally: PostgreSQL-backed tests (`tests/settings`, `tests/scans`, API) skip without `CLIPFARM_TEST_DATABASE_URL`. No disposable DSN was available in this environment; these need a run on the owner's PostgreSQL before the phase is fully gated. The one real provider call is not part of Phase 1.

### Deferred to later phases (noted so Phase 1 stays minimal)

- Codex-specific helpers still in the shared `editorial/runtime.py` (`codex_command`, `subscription_environment`, `execution_usage`, `reported_failure`, `KNOWN_FAILURE_CODES`) move under `providers/codex` when Claude needs its own failure mapping (Phase 3).
- Per-run runtime selection (frontend-driven) and a per-runtime model list stay for Phases 4/6.

### Status: committed

Commit `Select the editorial runtime per workspace and record it per run` on `main`.

## Phase 2 - Account state per provider

Planned work: migrate `account_state` to one row per provider (seed the existing row as `codex`); admission, resume, quota reset and ambiguous-invocation blocks act on the run's provider; invocation reservations record their provider; `GET /v1/agent/status` returns one entry per provider plus the current fields for the default provider; `POST /v1/operations/resume-account` gains an optional `provider`.

This rewrites the admission/fencing core (`features/jobs/admission.py`, `outcomes.py`, the `JobQueue` wrappers and worker call sites) and adds a migration. The worker resolves the run's provider from its snapshot runtime via `provider_for_runtime` and passes it to `reserve_invocation`, so the jobs feature stays provider-agnostic.

Implemented migration 023 and provider-scoped claiming, recovery, reservation, failure, cancellation, resume and status. The migration preserves the existing Codex row and backfills existing runs and invocations. The registry initializes its provider accounts before the API serves requests. The source-wide budget and admission lock still cover every provider. Settings writes validate the runtime before persistence.

Verification used a disposable loopback PostgreSQL 18.7 cluster from the bundled test tooling. The 31 targeted queue, settings and acceptance tests passed, including legacy migration, independent provider resume and a shared source budget. Ruff, mypy and the Git whitespace check passed.

## Phase 4 - Credential profiles and provider status

- Shared mode uses each CLI's existing profile. Dedicated mode resolves and uses a separate directory for each configured provider. Codex selects its file-based credential store in dedicated mode. Its worker, local account commands and status probes use the same profile and subscription-only environment.
- The owner can use `clipfarm editorial-auth <provider> <login|status|logout>`. The private API lists installed and pinned CLI versions, profile mode, subscription status and registered runtimes. Explicit checks publish a dashboard event with the provider identifier.
- On 24 November 2026, installed Codex 0.154.0 and Claude Code 2.1.331 each reported signed out in a separate empty dedicated profile. Stub tests cover routing, environment filtering, output sanitization and API authorization. Live sign-in, calls, and shared-mode Codex verification with a custom keyring remain open.
- The installed Codex CLI and its documentation confirm device-code login is supported. The plan now uses that supported flow for the future Night Studio broker. The Claude runtime and the broker still need the live CLI gates.
