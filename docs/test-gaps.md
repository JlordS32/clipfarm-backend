# Backend test gaps

Survey of 25 November 2026. Line coverage was measured with `coverage run -m unittest discover -s tests` on disposable PostgreSQL: **87% overall** (9,489 statements, 1,268 not run). The list below keeps only core, feature-critical logic that no test exercises. Command-line wiring, model adapters that need downloads, and superseded code are listed separately as deliberately out of scope. Every gap below was covered the same day, raising line coverage to 89%; see [Resolution](#resolution).

Priority: **critical** is logic whose silent failure loses work, spends model budget or produces wrong clips; **high** is a feature's main behaviour; **medium** is a branch that matters when something goes wrong.

| Priority | Area | What is not tested | Where (uncovered lines) | Tests to add |
|---|---|---|---|---|
| Critical | Editorial stages | `select` and `assess` with an agent: the decision becoming the disposition, the next stage, the verdict history, budget exhaustion turning into `needs_review`, and an assessment replacement reserving a rerender or falling back to review | `app/pipeline/stages.py` 163-198, 289-317 | Stage tests with a stub agent for keep, reject, needs review, budget exhausted, replacement with and without a rerender slot; assert result, next stage and `verdicts` |
| Critical | Chat replay download | `fetch_chat_replay`: the byte limit, the time limit, progress callbacks and cleanup of partial files; only offset parsing is covered | `features/providers/chat_replay.py` 47-56, 68-129 | Run against a stub downloader process; assert a partial replay is kept at the byte limit, the timeout stops it, progress is reported and scratch is removed |
| Critical | Source window extraction | `fetch_video_window` and the ffmpeg seek input, including the protocol allow-list for remote media | `features/imports/window.py` 26-31, 147-165 | Assert the built ffmpeg arguments (TLS verification, `-protocol_whitelist`, seek before input, bounded duration). Host allow-listing happens earlier, in provider resolution |
| High | Twitch resolution | `request_helix` and `TwitchProvider.resolve`: token use, error mapping and CDN host selection, the area of the latest VOD fixes | `features/providers/twitch.py` 44-46, 55-80, 111-142 | Stub HTTP responses for success, expired token, missing VOD and an unexpected CDN host |
| High | Webcam box memory | `remembered_webcam_boxes`: reusing a recording's webcam box for every clip, owner box over detected box | `app/pipeline/webcam_memory.py` 27, 37-64, 76-77 | PostgreSQL test: first detection is stored, later clips reuse it, an owner box always wins |
| High | Owner webcam box | `ScanStore.set_webcam_box` validation and its change event | `features/scans/store.py` 530-542 | Set, replace and clear a box; reject a box outside the frame |
| High | Editorial sign-in status | Parsing `codex login status` and `claude auth status`, and `run_auth` for login, logout and profiles | `features/editorial/accounts.py` 28-51, 95-109 | Feed recorded CLI outputs (signed in, signed out, API-key login, malformed) and assert the reported status; assert `--console` and API keys are never used |
| High | Queue state transitions | Failure branches in job outcomes and admission: quota, auth and blocked states, ambiguous invocations and resume | `features/jobs/outcomes.py` 23-34, 74-83, 106-170; `features/jobs/admission.py` 16-27, 55-102, 155-171 | PostgreSQL tests per failure state: a job pauses, the account state changes, resume requeues exactly the paused work |
| Medium | Owner edits | Edit validation branches: trim outside the source, layouts the recording cannot use, stale revisions | `features/clips/edits.py` 46-47, 68, 81, 140-170 | Request-level tests for each refusal |
| Medium | Streamer profiles | Binding a run to a profile, merge conflicts, linking a channel already owned by another profile | `features/streamers/profiles.py` 99-101, 129-135, 151-157, 195-245, 282-302, 346 | PostgreSQL tests for bind, merge and link conflicts |
| Medium | Channel identity | Channel URL parsing and avatar choice from provider metadata | `features/providers/channel_profiles.py` 29-69, 89-107, 122 | Table tests for handle, channel ID and Twitch URLs, and for avatar selection (square, preferred, allowed host) |
| Medium | Chat signal | Chat replay parsing edge branches: malformed actions, missing offsets, emoji-only messages | `features/detection/audience.py` 87-114, 138-144, 174-175, 224 | Feed crafted replay lines and assert the series and top words |
| Medium | Codex usage | Reading Codex limits from its output | `features/editorial/providers/codex/usage.py` 26-31, 73-124 | Recorded outputs with and without limits |
| Medium | Local settings | `.env` loading: comments, quotes, existing variables winning | `app/local_env.py` 10-23 | Table test over sample files; assert terminal variables take precedence |

## Deliberately out of scope

| Module | Coverage | Why it is left |
|---|---|---|
| `app/commands/service.py`, `live.py`, `offline.py` | 0-26% | Command-line wiring; the logic they call is tested in its own feature. The single-instance guard it uses is tested in `tests/processes/test_instance_guard.py` |
| `features/processing/framing/yunet.py` | 0% | Adapter over a downloaded face model; covered by the native framing tests when the model is present |
| `features/processing/framing/legacy_estimator.py` | 38% | Kept only so old runs replay with the estimator they recorded |
| `app/live/observer.py`, `service.py`, `materializer.py` | 17-73% | Long-running process loops around tested live components; P7 pilots are deferred |
| `app/worker/process_tree.py`, `bootstrap.py` | 43-84% | Windows process plumbing exercised by the native recovery test |

## Resolution

Covered 25 November 2026: 424 tests, line coverage 89% (from 87%). One live capture timing test can miss a segment under coverage's slowdown and passes on its own.

| Area | Tests | Coverage after |
|---|---|---|
| Editorial stages | `tests/pipeline/test_editorial_stages.py` | `stages.py` 72% to 97% |
| Chat replay download | `tests/detection/test_chat_replay_download.py` | 38% to 97% |
| Source window extraction | `tests/pipeline/test_video_window.py` | 70% to 96% |
| Twitch resolution | `tests/live/test_twitch_provider.py` | 59% to 92% |
| Webcam box memory | `tests/pipeline/test_webcam_memory.py` | 56% to 94% |
| Owner webcam box, streamer profiles | `tests/streamers/test_profile_paths.py` | `profiles.py` 89% to 95% |
| Sign-in status, Codex usage, `.env` loading | `tests/editorial/test_account_parsing.py` | `accounts.py` 82% to 90%, `usage.py` 84% to 89%, `local_env.py` 32% to 100% |
| Queue admission | `tests/jobs/test_admission_paths.py` | `admission.py` 87% to 95% |
| Owner edits | `tests/api/test_owner_edit_refusals.py` | `edits.py` 88% to 96% |
| Chat parsing, heatmap, channel identity | `tests/detection/test_parsing_edges.py` | `audience.py` 89% to 94%, `channel_profiles.py` 78% to 87% |

Found and fixed while testing: an exhausted model budget at assessment recorded no verdict, so the clip kept showing its earlier selection verdict.
