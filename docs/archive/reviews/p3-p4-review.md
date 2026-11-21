# P3/P4 implementation review

> Archived historical document. It may describe superseded behavior or old acceptance status. Use [active documentation](../../README.md) for current instructions.


Updated 20 November 2026.

## Scope and outcome

Implemented a saved-recording service with native PostgreSQL state, leased/fenced stage execution, persistent source invocation budgets, process supervision, bounded artifact storage, explicit retention, a private local API and exact-revision owner review. The offline command remains available independently. Deployment and P5 live capture are deferred.

## Review work and corrections

Scoped agents handled PostgreSQL implementation/integration tests, API implementation/documentation, and read-only P2/service scope and security checks. A test-writing follow-up owned the P2 fixes. The primary agent integrated changes and performed final local review and verification. These were instruction-scoped roles, not tool-enforced permission restrictions.

The review found and corrected:

- Shared transcription scratch paths could collide between attempts. Temporary workspaces and atomic transcript-cache publication isolate concurrent work.
- An assessment error could hide a rendered offline revision. Rendered artifacts and revision metadata are retained before subsequent assessment.
- Reused preview evidence IDs could refer to the wrong revision. Evidence and render directories are revision-specific; rerenders validate against their actual preview packet.
- An unanchored jobs ignore rule hid feature source. Runtime ignore paths are now root-anchored.
- API imports could bypass the configured storage budget. Service stores enforce quotas, with deduplication allowed at capacity and serialized publication.
- Long-running Windows descendants needed explicit ownership. A Job Object terminates the stage tree when its handle closes; a native integration test verifies parent and grandchild cleanup.
- Failed API migration startup could leak its owned database pool. Startup now closes it on failure.
- Private-service configuration accepts only loopback binding and positive resource/timing values.

API review covered authentication before parsing, actual upload-byte limits, registered artifact access, sanitized errors, idempotency conflicts, cancellation and stale-revision rejection. Queue review covered transactional completion, fencing, persistent account/source budgets, ambiguous invocation reconciliation and retry admission. Retention is an explicit dry-run/apply command and preserves active/approved references; unknown files are kept by default.

## Verification

- 37 unittest checks passed with native PostgreSQL 18.7 and FFmpeg, including queue/API integration, a real worker render, retention/storage limits and Windows descendant cleanup.
- Ruff lint/format and strict mypy passed.
- A wheel built successfully and contained all three SQL migrations.
- Locked dependency audit reported no known vulnerabilities or adverse statuses in 48 audited packages. This is an advisory-database check, not a security guarantee.
- No real editorial/model calls were made during this increment. No deployment or remote push was performed.

## Remaining limits

The review agents encountered an account usage limit before every planned independent final audit completed. Local verification continued; the final scope/security assessment is not a completed independent audit. No paid fallback or alternate account was enabled.

P0 enforceable tool/filesystem/network isolation, representative editorial quality, P2 gameplay/webcam framing, resource benchmarks, whole-worker hard-crash and long-duration recovery evidence remain open. Process-tree termination is not a sandbox. Real editorial admission remains disabled by default. Scratch directories/logs/model caches are outside the artifact quota and require separate monitoring/cleanup. Approval, storage, backups and account availability still need the later unattended pilot. Passing these tests does not establish a production-ready 24/7 farm.
