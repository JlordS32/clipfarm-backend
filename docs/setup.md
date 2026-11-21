# Production setup (draft)

Status: **draft, proposed**. Deployment is deferred and nothing in this document is implemented as a production install. It collects the setup decisions for running the backend beyond a development machine, so they can be refined until the backend is ready. Today's working local setup is in [service setup](service-setup.md) and [live setup](live-service.md).

## Processes and what each host needs

ClipFarm runs as separate processes that share one PostgreSQL database and one artifact store.

| Process | Command | Needs on its host |
|---|---|---|
| API | `clipfarm start` (also supervises one scanner and one worker; `--api-only` for the API alone) | Python environment, database access, artifact storage (for playback) |
| Scanner | `clipfarm scanner` | Python environment, database access, FFmpeg, yt-dlp, outbound HTTPS to YouTube/Twitch |
| Worker | `clipfarm worker` | Python environment, database access, artifact storage, FFmpeg, yt-dlp, the Whisper model cache, and the **editorial CLIs** |
| Live observer, coordinator, recorder, moments | `clipfarm-live ...` | Only when live watching is used; see [live setup](live-service.md) |
| Night Studio (frontend) | `npm start` in the frontend repository | Node.js, network access to the API |
| PostgreSQL | system service | Its data directory, regular backups |

Only the **worker** runs the editorial model. It launches the editorial CLI as a local child process for the `select` and `assess` stages; the API, scanner and database never call it.

## Editorial CLIs on the worker host

| Provider | Status | Install on the worker host |
|---|---|---|
| Codex (ChatGPT subscription) | Implemented | `npm install -g @openai/codex@0.154.0` (needs Node.js). ClipFarm accepts exactly `codex-cli 0.154.0` until the pin in `features/editorial/policy.py` is updated and re-verified |
| Claude Code (Claude subscription) | Proposed; no Claude adapter exists yet | Install and pin a verified Claude Code version once the adapter is built |

- **Sign-in:** use each CLI's supported sign-in flow for machines without a browser (typically a device code approved from another device). Do not copy authentication or token files from another machine; extracting tokens is outside the project rules.
- **Subscription terms:** ChatGPT and Claude subscriptions are personal plans. Confirm their terms allow unattended use from a server before relying on them there; their usage limits apply as usual and pause runs as `waiting_quota`.
- **Paid API keys:** the supported route for server workloads is a provider API key (OpenAI API or Anthropic API), billed per token. That is a deliberate, owner-approved choice with a budget, never a silent fallback, and needs its own adapter.
- Enable editorial work from the Night Studio Settings page or `CLIPFARM_EDITORIAL_ENABLED` only after the CLI on the worker host is signed in.

## Deployment options

### Option A: everything on one VPS (proposed)

All processes, PostgreSQL and artifact storage on one Linux server. Simplest to operate; the editorial CLIs and their subscription sign-ins live on the server (see the terms note above).

### Option B: VPS plus a home worker (proposed)

- **VPS:** API, scanner, PostgreSQL, artifact storage and Night Studio.
- **Home PC:** `clipfarm worker` only, with the editorial CLIs signed in locally, so subscriptions never leave the owner's machine.
- The worker reaches the VPS database over an SSH tunnel or VPN; PostgreSQL is never exposed publicly.
- **Gap:** the worker and API must read and write the same artifact store. Only the local-filesystem store exists today; the architecture allows a remote store adapter, but none is built. Until then Option B needs shared storage or that adapter.

## PostgreSQL

Linux (Ubuntu/Debian), installed from the official PostgreSQL apt repository so the version is current:

```bash
sudo apt install -y postgresql-common
sudo /usr/share/postgresql-common/pgdg/apt.postgresql.org.sh
sudo apt install -y postgresql-18
sudo systemctl enable --now postgresql
sudo -u postgres psql -c "CREATE ROLE clipfarm LOGIN PASSWORD 'long-random-password';"
sudo -u postgres createdb -O clipfarm clipfarm
```

Windows: the EDB installer or `winget`, which registers an auto-starting service. The current development machine runs PostgreSQL 19.0 this way; PostgreSQL 18.7 is the version the integration tests were validated on.

Then point `CLIPFARM_DATABASE_URL` at it and create the schema:

```text
CLIPFARM_DATABASE_URL=postgresql://clipfarm:long-random-password@127.0.0.1:5432/clipfarm
```

```bash
clipfarm migrate
```

- Keep PostgreSQL listening on localhost only (the default). For remote access use an SSH tunnel such as `ssh -L 5432:127.0.0.1:5432 user@server`, not an open port.
- Use a long random password on any reachable server.
- A managed PostgreSQL service is an alternative: only `CLIPFARM_DATABASE_URL` changes.

## Backups

The database and the artifact store belong together: back up and restore both.

- Database: a nightly `pg_dump -Fc clipfarm > clipfarm-YYYY-MM-DD.dump` (cron or a systemd timer), copied off the server.
- Artifacts: copy `CLIPFARM_ARTIFACT_ROOT` alongside the dump.
- Test a restore with `pg_restore` before relying on the backups. Restore drills are part of the deferred P7 work.

## Network access

- The API refuses to bind anywhere but loopback (`ServiceSettings` enforces it). Reach it from outside the server through a reverse proxy with TLS, or an SSH tunnel; never by relaxing the loopback rule.
- Night Studio keeps the API token server-side and requires its one-time sign-in code; expose it the same way as the API, never directly.
- PostgreSQL stays private (see above).

## Configuration

- Secrets and bootstrap values (`CLIPFARM_DATABASE_URL`, `CLIPFARM_API_TOKEN`, Twitch credentials, storage folders, limits) live in the server's environment or `.env`, never in the database or Git.
- Operational settings (editorial on/off, default model, moments per recording, concurrent scans, media slots) are saved from the Settings page; `.env` values are only their first-run defaults. See [the schema](schema.md).

## Open items before production

- Keep processes running across reboots: `clipfarm start` already restarts a crashed scanner or worker, but starting ClipFarm itself at boot (a systemd unit or Windows service) is not built; part of deferred P7.
- Remote artifact storage adapter (needed for Option B).
- Claude editorial adapter, and per-provider model selection in the API, settings and UI.
- Reverse proxy and TLS configuration for the API and Night Studio.
- Backup, restore and 24/72-hour pilot drills (P7).
- Confirm subscription terms for unattended server use, or approve an API-key adapter with a budget.
