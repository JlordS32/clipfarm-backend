# Local service setup

Current local backend, 24 November 2026. PostgreSQL, separate workers and the private API support saved recordings and live candidate sources. Use [live setup](live-service.md) for observation/capture and [the API reference](api.md) for HTTP contracts. Operational pilots remain deferred.

## Setup and configuration

Complete the root [setup guide](../README.md), then activate `.venv` in every terminal. A native PostgreSQL server or an owner-provided PostgreSQL connection must exist separately. Docker and SQLite are not prerequisites or substitutes. The project-local PostgreSQL 18.7 archive used for integration verification is test tooling under ignored `output/`; it is not an installed production service.

From the ClipFarm repo root, put the PostgreSQL connection and owner API token in the ignored `.env` file. Use one plain `CLIPFARM_NAME=value` entry per line. Generate an owner token with `python -c "import secrets; print(secrets.token_urlsafe(32))"` and save the result in that file.

```dotenv
CLIPFARM_DATABASE_URL=postgresql://USER:PASSWORD@127.0.0.1:5432/clipfarm
CLIPFARM_API_TOKEN=REPLACE_WITH_YOUR_GENERATED_TOKEN
```

Use the actual database credentials in place of the example. The `clipfarm` service commands read `.env` from the current directory on startup. Variables already set in the terminal take precedence. Start each service process from the repo root with the environment activated. Run `clipfarm migrate` to apply schema changes explicitly.

| Variable | Default or requirement |
|---|---|
| `CLIPFARM_DATABASE_URL` | Required PostgreSQL connection string |
| `CLIPFARM_API_TOKEN` | Required for API startup, at least 32 characters |
| `CLIPFARM_API_TOKEN_PREVIOUS` | Optional. A second accepted token while clients move to a rotated one, at least 32 characters and different from the current token. Remove it once rotation is done; see [rotating the token](setup.md#rotating-the-api-token) |
| `CLIPFARM_API_PORT` | Loopback API port, defaults to `8000` |
| `CLIPFARM_ARTIFACT_ROOT` | `~/.clipfarm/artifacts` |
| `CLIPFARM_WORK_ROOT` | `~/.clipfarm/work` |
| `CLIPFARM_DETECTOR_ID` | `heuristic-v1`; validated named registration |
| `CLIPFARM_RANKER_ID` | `source-relative-v1`; validated named registration |
| `CLIPFARM_MAX_RUNNING_PREPARE` | `1`; shared live preparation slots |
| `CLIPFARM_MAX_RUNNING_RENDER` | `1`; shared live render slots |
| `CLIPFARM_MAX_RUNNING_MEDIA` | `2`; combined media slots, separate from model admission |
| `CLIPFARM_EDITORIAL_NAMING` | `true`. When the AI editor is on, a recording whose scan finished is renamed by the editor chosen in Settings from its stream title and strongest moments: one call capped at one invocation, made only while that editor is ready and idle, never replacing a name the owner typed. Saved from Settings once changed there |
| `CLIPFARM_EDITORIAL_ENABLED` | `false`. On, the AI editor selects and assesses each clip. Off, moments the owner picked (and time-range imports) render as picked with no model call, and moments from live capture wait for the editor. Saved from Settings once changed there |
| `CLIPFARM_DEFAULT_MODEL` | `gpt-5.6-sol`; model the UI preselects for new scans |
| `CLIPFARM_CODEX_HOME` | Optional dedicated Codex profile directory. Use an absolute path or a path starting with `~/` |
| `CLIPFARM_CLAUDE_CONFIG_DIR` | Optional dedicated Claude Code profile directory. Use an absolute path or a path starting with `~/` |
| `CLIPFARM_MANUAL_MAX_CLIPS` | `20` (1-200); most candidates a manual recording scan keeps, and so the most clips produced from one scan |
| `CLIPFARM_MAX_RUNNING_SCANS` | `1` (1-8); concurrent recording scans across scanner processes |
| `CLIPFARM_LOG_LEVEL` | `INFO`. `DEBUG`, `INFO`, `WARNING` or `ERROR` for notes in the `clipfarm` terminal |
| `CLIPFARM_YOUTUBE_CHANNEL_DAILY_CAP` | Optional, default 10. Uploads each YouTube channel may start in any 24 hours, under YouTube's own per-channel limit; raise it once a channel is verified and YouTube allows more |
| `CLIPFARM_YOUTUBE_CLIENT_ID`, `CLIPFARM_YOUTUBE_CLIENT_SECRET` | Optional. The Desktop OAuth client of the Google Cloud project ClipFarm owns, used by "Connect YouTube". Unset, only an owner's own Google project (saved in Settings) can connect channels. See [publish to YouTube](#publish-to-youtube) |
| `CLIPFARM_MEDIA_THREADS` | Threads each video encode, transcription, webcam detection (OpenCV) and numeric library (numpy BLAS, OpenMP) may use, 1-64; defaults to half the logical processors. `OMP_NUM_THREADS` and similar variables you set yourself are kept. Lower it if a laptop runs hot during long renders. `clipfarm start` also runs the scanner, workers and publisher below normal priority |
| `CLIPFARM_FONT_ROOT` | `~/.clipfarm/fonts`; fonts uploaded in the layout editor. Workers render with them, so a worker on another machine needs the same folder |
| `CLIPFARM_PUBLISHING_DAILY_CAP` | `100` (1-10000); uploads started per Google project per quota day (midnight to midnight Pacific time) |

Editorial on/off, the default model, the default clip layout, the source quality, the manual clip cap, concurrent scans and the media slots are first-run defaults. Once saved from Night Studio Settings (or `POST /v1/settings`), the database value wins and the worker and scanner apply it from their next claim. `CLIPFARM_DEFAULT_CLIP_LAYOUT` defaults to `auto`. `CLIPFARM_SOURCE_QUALITY` (720, 1080, 1440 or 2160) defaults to 1080. A recording can override it for its upcoming automated renders. Database, token, folders and storage limits stay `.env`-only. Twitch credentials are entered in Night Studio Settings; see [stored credentials](#stored-credentials).

The local API binds to `127.0.0.1:8000`. Upload defaults are 128 MiB per file and a 5 GiB artifact-storage budget. Queue policy defaults include 100 pending runs globally, 25 per creator stream, a 24-hour pending age, 120-second leases, three attempts, three editorial invocations per source and one automatic rerender. These are implementation defaults, not measured sustainable production capacity or a guaranteed account allowance.

## Stored credentials

Provider credentials (Twitch now, LLM API keys later) are entered in Night Studio Settings and stored encrypted in PostgreSQL. They are not read from `.env`. The key that encrypts them, the master key, stays on each machine outside the database, so a database backup alone reveals nothing.

The first save creates the master key. Where a machine keeps it is set by `CLIPFARM_SECRETS_KEY_SOURCE`:

| Source | Use it on | Setting |
|---|---|---|
| `keyring` (default) | Windows, macOS and Linux desktops: the OS credential store | Nothing to set |
| `file` | Headless Linux, Docker or Kubernetes secrets, systemd credentials | `CLIPFARM_SECRETS_KEY_FILE`, a file only its owner can read (`chmod 600`). On Windows the file's permissions are not checked, so prefer `keyring` there |
| `env` | Simple hosts | `CLIPFARM_SECRETS_KEY`, the base64 key. Environments leak more easily than the other two |

When the source is unset, `env` is used if `CLIPFARM_SECRETS_KEY` is set, then `file` if `CLIPFARM_SECRETS_KEY_FILE` is set, else `keyring`.

Every machine that reads credentials needs the same master key: the API host, and for Twitch the live observer and recorder. Workers, scanners and renderers do not. To copy the key to another machine:

```powershell
clipfarm secrets export-key --yes
```

On the other machine, run `clipfarm secrets import-key` and paste the key into standard input. It is accepted only if it matches the database.

| Command | Purpose |
|---|---|
| `clipfarm secrets status` | `ready`, `uninitialized`, `locked` (no key on this machine), `mismatched` (a different key) or `unavailable` (the source cannot be used) |
| `clipfarm secrets init` | Create the master key before the first save |
| `clipfarm secrets export-key --yes` | Print the master key once |
| `clipfarm secrets import-key` | Save a master key read from standard input |
| `clipfarm secrets rotate-key` | Re-encrypt every credential under a new key, then retire the old one. Other machines report `locked` until they import the new key. Needs a source that can save (`keyring`, or a `file` that does not exist yet) |
| `clipfarm secrets import-env` | One time: check and store `CLIPFARM_TWITCH_CLIENT_ID` and `CLIPFARM_TWITCH_CLIENT_SECRET` from `.env`, then remove those lines |

If the master key is lost, stored credentials cannot be recovered; enter them again. Service commands warn when the old Twitch variables are still set, because they are ignored.

## Editorial accounts

ClipFarm inherits each CLI's terminal login by default. Use **Settings → General → Editorial accounts → Switch account** in Night Studio to select a separate ClipFarm account or return to the terminal account. The default dedicated profile folders are under your home directory. Add these entries to the ignored `.env` if you want to choose the profile paths explicitly.

```dotenv
CLIPFARM_CODEX_HOME=~/.clipfarm/providers/codex
CLIPFARM_CLAUDE_CONFIG_DIR=~/.clipfarm/providers/claude
```

From the backend repository root, run the login command for the profile you want to set up, then choose the account in the provider's sign-in flow. Changes to `.env` require a backend restart. Night Studio profile changes apply without a restart.

```powershell
clipfarm editorial-auth codex login --profile dedicated
clipfarm editorial-auth codex status --profile dedicated
clipfarm editorial-auth claude login --profile dedicated
clipfarm editorial-auth claude status --profile dedicated
```

Use `--profile shared` for the terminal account. Use `logout` in place of `status` to clear the selected CLI profile. The default CLI command profile follows `.env`, while the server uses Night Studio's saved selection when present.

Choose Claude Sonnet 5.5, Opus 5.5 or Haiku 5.5 in **Settings → General → Default model**, **Find moments** or **Clip a time range**. ClipFarm routes those jobs to Claude Code and uses its selected credential profile. Claude model access depends on the account's plan. [Claude Code model configuration](https://code.claude.com/docs/en/model-config)

Open **Usage** on the Codex or Claude Code account to see the rate limits the CLI reports for that subscription. A shared terminal account's limits include activity outside ClipFarm. Claude reports usage when the login and plan support its local `/usage` command. [Claude Code usage report](https://code.claude.com/docs/en/agent-sdk/typescript#sdkusagereport)

## Scan recordings for moments

`POST /v1/scans` records a scan request; the separate scanner process does the work. `clipfarm start` runs one for you; to run one separately (for example with `clipfarm start --api-only`):

```powershell
.\.venv\Scripts\Activate.ps1
clipfarm scanner
```

The scanner claims one queued scan at a time, up to `CLIPFARM_MAX_RUNNING_SCANS` across processes. It retrieves the recording's audio in 5-minute excerpts under `CLIPFARM_WORK_ROOT/scans`, deleting each excerpt after analysis, so it never stores a full copy. It makes no model calls and uses no worker slot. A scan commits after every chunk, so a restarted scanner resumes after the last committed chunk. Limits: 12 hours of recording, 3 hours of accumulated scanning time and three consecutive unavailable chunks; reaching one ends the scan as `partial` (or `failed` with no coverage). Each tick also queues picks that were waiting for queue capacity. `--once` processes at most one scan.

When the audio pass reaches the end, the scanner ranks moments: it fuses the audio rise with YouTube's "Most replayed" graph and, for a recording that was live, the public chat replay, downloaded without signing in and capped at 8 minutes and 256 MB. The scan stays `scanning` while this runs; the [API reference](api.md) describes the fused candidates, signal lanes and rescans.

## Submit and process saved recordings

Submission copies immutable input and provenance into storage, snapshots pipeline configuration and enqueues work. It does not run transcription, editorial judgment or rendering in the submitting command or API request.

```powershell
clipfarm submit recording.mp4 --creator creator --source-url https://example.com/broadcast --model gpt-5.6-sol --key recording-001
clipfarm status
```

Use a model available through the intended subscription account. A matching command reuses its existing work; reusing a key for different content/configuration conflicts. Durable source identity and invocation accounting survive new command keys and process restarts. A changed configuration requires explicit new work rather than silently altering an active run.

In a separate configured terminal:

```powershell
.\.venv\Scripts\Activate.ps1
clipfarm worker --once
```

`--once` processes at most one claimed stage, not an entire clip. Run the worker continuously without this option to process eligible stages. The stages are `prepare`, `select`, `render` and `assess`. With editorial disabled, owner-picked moments go from `prepare` straight to `render` as picked: the whole window up to 60 seconds (centred on the peak when longer), the recording's name as title, the layout preference and transcript captions, then straight to review. Live capture moments keep waiting at `select`, visibly blocked. Enabling real model work is a separate decision after remaining quality and operational acceptance checks; the integration tests use substitute editorial behavior and make no paid model calls.

Worker attempts run in separate child processes. On Windows, stage startup uses a PID handshake and readiness gate before loading adapters, with direct base-interpreter launch preserving the virtual environment. This avoids venv redirector processes escaping per-stage containment. On Windows, a Job Object terminates the stage and its descendants when the supervising handle closes, including on worker exit. A native test verifies descendant cleanup on handle closure; this does not provide filesystem or network isolation. The parent renews the lease, checks cancellation and enforces a stage deadline. Models are not retained in a shared resident process across jobs. Completion requires the current lease token; a stale attempt cannot publish a database-visible winning result. Publishing the result and scheduling its successor happen transactionally. Files left by interrupted attempts need reconciliation/retention rather than being treated as successful output.

```powershell
clipfarm cancel RUN_ID
clipfarm retry RUN_ID
clipfarm resume-account
```

Retry is an explicit command subject to persistent budgets and state checks. `waiting_quota`, `auth_required` and `blocked` are visible account/job states. Resume applies to the default editorial provider, or to an existing account selected with `--provider`. An ambiguous model invocation retains its provider's slot until reconciled. Source invocation budgets span providers and survive worker restarts.

## Reconciliation and retention

After checking an ambiguous invocation against its attempt records, use the explicit owner command:

```powershell
clipfarm reconcile-invocation INVOCATION_ID completed
clipfarm resume-account
```

The reconciliation outcome is one of completed, failed or not_started. Do not guess when an invocation may still be running. Reconciliation preserves source invocation accounting and must precede resuming an account with an ambiguous reservation.

Cleanup is explicit and defaults to a dry run:

```powershell
clipfarm cleanup
clipfarm cleanup --apply
```

The policy expires terminal unapproved run artifacts after seven days. Active runs, approved revisions and unresolved invocation records protect their references. Database tombstones precede physical deletion. Owner deletions with deferred files can reclaim them on a later cleanup run once publishers or file handles release them. Unknown files are preserved by default and reported as orphan candidates; the additional --include-orphans option opts into deleting eligible unknown files older than one day. Inspect the dry run first, especially when the same store contains offline P2 artifacts. Cleanup also prunes the dashboard change feed to its newest 50,000 changes (`pruned_changes` in the output); activity events are kept. Attempt scratch directories and logs are not automatically pruned; monitor the work root separately. The 5 GiB quota covers artifact storage, not scratch/model caches or PostgreSQL.

## Publish to YouTube

Approved clips can be uploaded to YouTube channels from Night Studio. Uploading always needs the channel owner's Google sign-in; an API key cannot upload. There are two ways to sign in:

- **ClipFarm's Google project (default).** Whoever runs this install sets `CLIPFARM_YOUTUBE_CLIENT_ID` and `CLIPFARM_YOUTUBE_CLIENT_SECRET` to a Desktop OAuth client of a Google Cloud project they own. Every channel connected this way shares that project's daily upload quota.
- **Your own Google project.** A power user creates their own project and saves its client ID and secret in Night Studio under Settings, Publishing, "Your Google project". Their channels get their own quota.

Uploads keep the visibility you choose. Until 2 November 2026 YouTube set every upload from a project that had not passed its API compliance audit to private; Google lifted that rule, so the audit now matters only for more than 100 uploads a day. If your channel's own settings still hold a video private, Night Studio marks it as kept private by YouTube. While the OAuth app is in Testing, only Google accounts listed as test users can sign in, Google shows an "unverified app" warning, and each sign-in expires after 7 days, so the channel needs reconnecting weekly until the app is verified.

To create a project and client:

1. In the Google Cloud console, create a project.
2. Enable the **YouTube Data API v3** for it.
3. Configure the OAuth consent screen: user type External, publishing status Testing, and add the scopes `https://www.googleapis.com/auth/youtube.upload` and `https://www.googleapis.com/auth/youtube.readonly`.
4. Add each Google account that will connect a channel as a test user.
5. Create an OAuth client ID of type **Desktop app**. Copy its client ID and client secret.
6. Put them in `.env` (ClipFarm's project) or in Settings, Publishing, "Your Google project" (your own project).
7. For your own project, set the OAuth consent screen's publishing status to **In production**. Your own use needs no verification: click past Google's "unverified app" warning when you connect. In Testing, every sign-in expires after 7 days.

Night Studio receives Google's answer on its own address (`http://127.0.0.1:<port>/oauth/youtube/callback`); a Desktop client accepts any loopback port, so nothing else needs registering.

`clipfarm start` runs a `publisher` process next to the scanner and worker. It uploads one clip at a time and never runs inside clip production. To run it elsewhere, use `clipfarm publisher` on a machine with the same database and the secrets master key. It reads clip files from `CLIPFARM_ARTIFACT_ROOT`, so it must share that folder with the workers.

## Publish to TikTok, Instagram and Facebook

These follow the same bring-your-own model as your own Google project: you register a developer app on each platform and save its keys in Night Studio under Settings, Publishing. Nothing is shared with other ClipFarm users. Sign-in pages return to Night Studio on this computer (`http://127.0.0.1:<port>/oauth/<platform>/callback`); Settings shows the exact address to register.

**TikTok**

1. At developers.tiktok.com, create an app and add **Login Kit** (platform **Desktop**) and the **Content Posting API** with **Direct Post** turned on.
2. Add the scopes `user.info.basic`, `user.info.profile` and `video.publish`.
3. Under Login Kit, add the redirect URI Night Studio shows, such as `http://127.0.0.1:5173/oauth/tiktok/callback`. TikTok accepts only `localhost` or `127.0.0.1`, with a port.
4. Save the client key and client secret in Settings, Publishing, "Your TikTok app", then connect your account.

Until TikTok audits your app, it accepts posts only as **Only me** ("Private" in ClipFarm), only while your TikTok account is private, and from at most 5 accounts a day. Request the audit from the app's Content Posting API page to post publicly.

**Instagram and Facebook (one Meta app)**

1. At developers.facebook.com, create an app of type **Business** and add **Facebook Login for Business**.
2. Under Facebook Login settings, add the redirect URI Night Studio shows, such as `http://127.0.0.1:5173/oauth/meta/callback`, to Valid OAuth Redirect URIs. If Meta refuses an `http` address, turn off "Enforce HTTPS" while the app is in Development mode.
3. Leave the app in **Development** mode with yourself as an admin: you can then use the permissions ClipFarm asks for (`pages_show_list`, `pages_read_engagement`, `pages_manage_posts`, `instagram_basic`, `instagram_content_publish`, `business_management`) without App Review.
4. Your Instagram account must be a professional (creator or business) account linked to a Facebook Page you manage.
5. Save the app ID and app secret in Settings, Publishing, "Your Meta app", then connect. Choose the Pages to share on Meta's page; each Page and the Instagram account linked to it appear as channels.

Facebook and Instagram Reels are always public. Meta allows 30 API posts a day per Page and 50 per Instagram account; ClipFarm waits when a channel reaches its limit.

## Start the factory

From the repo root, in an activated terminal:

```powershell
clipfarm start
```

This starts the whole factory: the API plus a supervised scanner, worker and publisher as child processes. Rejected commands, scan gaps, job failures and live reconnects are written to this terminal as named events. The [operational event catalogue](operational-events.md) lists each name, its severity, and whether Night Studio shows a toast. A stage that exits also keeps the end of its output in that attempt's `process.log` under the work root. A child that exits is restarted automatically after a short delay (2 seconds, doubling to at most 60 while it keeps failing), and Ctrl+C stops all of them; open dashboard connections such as the event stream are closed after 5 seconds. Use `clipfarm start --workers 2` for more workers (up to 8), or `clipfarm start --api-only` to start only the API and run `clipfarm scanner` / `clipfarm worker` yourself, for example on another machine. Scanners and workers report a heartbeat every 10 seconds; `GET /v1/processes` and Night Studio show which are online, so a missing scanner or worker is visible instead of work silently waiting.

From another terminal, check readiness. For authenticated requests, set `CLIPFARM_API_TOKEN` in the client terminal to the same token saved in `.env`.

```powershell
$headers = @{ Authorization = "Bearer $env:CLIPFARM_API_TOKEN" }
Invoke-RestMethod http://127.0.0.1:8000/health/ready
Invoke-RestMethod http://127.0.0.1:8000/v1/jobs -Headers $headers
```

All routes, request/response fields, pagination, playback and error behavior are documented in [the API reference](api.md). Frontend integration semantics are in [the handoff](archive/frontend-backend-handoff.md).

## Development checks and capacity

After activation:

```powershell
ruff check src tests
ruff format --check src tests
mypy
python -m unittest discover -s tests -v
```

PostgreSQL tests require a dedicated disposable database. All database tests, including the API tests, read only CLIPFARM_TEST_DATABASE_URL and never the service's CLIPFARM_DATABASE_URL. Each test class creates an isolated, migrated schema through tests/support/postgres.py and drops it afterwards; connections use a five-second lock timeout so a locking regression fails instead of hanging. Native recovery/Whisper and installed-CLI checks have explicit opt-ins and prerequisites; baseline discovery can skip them. Do not point tests at a production database.

Shared media limits are positive integers through 64, enforced using live leases. Use matching policy configuration for all workers sharing a database. Lower limits block new claims until slots free; they do not terminate active work. Recorder limits are separate from processing and account admission. These are shared capacity policies, not hard RAM quotas or a multi-host node allocator.

Representative editorial quality and sustained unattended capacity remain open. Native framing, recovery and live intake are implemented, with bounded evidence in [the archived P5 review](archive/reviews/p5-review.md). See [current status](project-status.md) and [follow-up](todo.md).
