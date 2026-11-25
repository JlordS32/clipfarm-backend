# Backend edge cases and potential bugs

Audit of 25 November 2026, from reading the code and from behaviour seen during development. All ten findings were fixed the same day; see [Resolution](#resolution). Severity is the expected effect on the owner: **high** loses or corrupts work, **medium** gives wrong figures or wastes resources, **low** is confusing or cosmetic. The frontend has its own report at `docs/edge-case-audit.md` in the clipfarm-frontend repository.

| # | Severity | Finding | Where | Suggested fix |
|---|---|---|---|---|
| 1 | High | **A second `clipfarm start` runs silently beside the first.** Uvicorn binds with `SO_REUSEADDR`, which on Windows lets a second process bind a port already in use, and `start` launches its scanner and worker before the API binds. Seen on 24 November: two complete factories ran at once, doubling scanners and workers on the same queue. | `app/commands/service.py` (`start`) | Before starting children, try to bind the port exclusively (`SO_EXCLUSIVEADDRUSE` on Windows) or hold a lock file under the data root; refuse with a clear message when another instance owns it. |
| 2 | High | **Scanner and worker outlive a killed `clipfarm start`.** Children are plain `Popen` processes; only Ctrl+C stops them through the supervisor. Closing the terminal or killing the parent leaves them running, still claiming work on old code (a worker from 23 November was still running a day later). | `features/processes/supervisor.py` | Put children in a Windows Job Object with kill-on-close (the worker already does this for stage processes), and on POSIX use a process group with a parent-death signal. |
| 3 | Medium | **Retired picks still count in the figures.** A rescan retires picks that made nothing (`state='retired'`), but the analytics overview and quality figures count every candidate row, so each rescan inflates "moments found" and skews the pick rate. | `features/analytics/overview.sql:36`, `features/quality/figures.py:14` | Exclude `state='retired'` from candidate totals, keeping retired picks in pick counts only if the figure means "ever picked". Decide which, and document it in `api.md`. |
| 4 | Medium | **The change feed and activity events grow without limit.** `dashboard_changes` and `events` are never pruned; every scan chunk and job stage adds rows. | `features/events`, `features/jobs` | Prune changes older than a reconnect window (for example 7 days) in `clipfarm cleanup`; keep activity events but page them. |
| 5 | Medium | **A deleted job leaves its moment stuck until a rescan.** The candidate stays `queued` pointing at the deleted run, so it cannot be picked again. The recording page now says "Clip job deleted", and a rescan retires it, but nothing frees it in between. | `features/storage/deletion.py`, `features/scans/store.py` | When a run is deleted, set its candidate back to `available` (or `retired`) in the same transaction. |
| 6 | Medium | **Recording list pages can skip recordings.** `GET /v1/scans?before=` compares `created_at` strictly, so recordings sharing a timestamp across a page boundary are skipped. The jobs list has the same documented limit. The recordings library uses a `(created_at, id)` cursor and is not affected. | `features/scans/listing.py` (`scan_list_query`) | Use a composite `(created_at, id)` cursor as the library and gallery do. |
| 7 | Low | **Busy limits are per process.** Previews (2) and event streams (8) are capped in memory, so a second API process (see 1) doubles them, and a ninth browser tab gets 429 on its stream and falls back to polling. | `features/layouts/routes.py`, `features/events/routes.py` | Acceptable for one owner; revisit when more than one API process runs. |
| 8 | Low | **Shutdown prints a `CancelledError` traceback.** An open event stream outlives the 5-second graceful shutdown and Uvicorn cancels it, which reads like a crash. | `features/events/routes.py`, `app/commands/service.py` | End streams on shutdown (a shared shutdown event checked in `stream_frames`) so they close before the timeout. |
| 9 | Low | **The editorial verdict shows the latest decision only.** After an owner edit or an automatic recut, `editorial` reflects the newest decision, so the reason for the original skip or keep is no longer visible. | `features/jobs/queries.py` (`editorial_verdict`) | Fine for now; keep a verdict per revision if the history matters. |
| 10 | Low | **Unauthenticated health checks are free to call.** `/health/live` and `/health/ready` need no token and hit the database (`ready`). Bodies are now capped at 64 KiB, but request floods are only limited at the edge. | `app/api.py` | Covered by the Cloudflare rate limiting in [setup](setup.md#hosting-behind-cloudflare-proposed); keep the routes off the public hostname. |

## Checked and fine

- Authentication, URL allow-lists, artifact paths, caption escaping and subprocess arguments, from the [security audit](setup.md#hosting-behind-cloudflare-proposed) of the same day.
- Endpoint speed: every list and detail route answers in about 2 ms in-process with indexed queries. Over HTTP on Windows loopback some routes show a steady 15 ms, which is socket timing on Windows rather than ClipFarm.
- Fusion keeps picked windows, and new candidates stay 30 seconds clear of them; retired picks keep their `run_id`, so recording deletion still finds their runs.

## Resolution

Fixed 25 November 2026. Each finding has a test.

| # | Fix | Test |
|---|---|---|
| 1 | `clipfarm start` takes an exclusive lock under the work folder and binds the port exclusively before starting children (`1a57c7f`) | `tests/processes/test_instance_guard.py` |
| 2 | Children join a Windows Job Object owned by `start`; Linux has no equivalent yet (`1a57c7f`) | `tests/processes/test_instance_guard.py` (Windows only) |
| 3 | Retired picks are left out of the quality figures and the analytics overview (`3b75dd0`) | `tests/scans/test_edge_case_fixes.py` |
| 4 | `clipfarm cleanup` prunes the change feed to its newest 50,000 changes (`3b75dd0`) | `tests/scans/test_edge_case_fixes.py` |
| 5 | Deleting a job retires its moment and offers the same window as a new candidate (`3b75dd0`) | `tests/scans/test_edge_case_fixes.py` |
| 6 | `GET /v1/scans` pages by `(created_at, id)` with `before_id` (`3b75dd0`; Night Studio sends it) | `tests/scans/test_edge_case_fixes.py` |
| 7 | One API process per data folder (item 1) makes the per-process caps the service's caps (`61facb2`) | `tests/layouts/test_preview_busy.py`, `tests/api/test_event_stream.py` |
| 8 | Open event streams end as soon as shutdown begins (`1a57c7f`) | `tests/api/test_event_stream.py` |
| 9 | Runs keep `editorial_history`; the verdict is its latest entry, which also stops a stale assessment hiding a retry (`61facb2`) | `tests/jobs/test_verdicts.py` |
| 10 | `/health/ready` reuses a database check for 2 seconds (`61facb2`) | `tests/api/test_health_cache.py` |
