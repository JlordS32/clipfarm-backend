# ClipFarm

> [!NOTE]
> **ClipFarm may be buggy, and I'm not actively working on it anymore.** I've lost interest in taking it further for now, but I may pick it up again if it gains traction. Pull requests and fixes are welcome. See [how to contribute](CONTRIBUTING.md), and star the repo if you'd like to see it continue.

ClipFarm turns long streams and recordings into short vertical clips. It finds the moments worth keeping, cuts and captions them, and waits for you to approve each one. Everything runs on your own computer.

[![ClipFarm trailer: a live stream is recorded at 3 AM, cut into a captioned clip, approved and uploaded](docs/images/clipfarm-trailer.webp)](docs/images/clipfarm-trailer.mp4)

[Watch the trailer with sound](docs/images/clipfarm-trailer.mp4) (48 seconds). The live watching and upload screens are the real app with sample data. Stream footage is from the Kai Cenat Live channel on YouTube. Kai Cenat is not affiliated with ClipFarm and does not endorse it. The footage is not covered by this repository's MIT licence.

![Reviewing a finished clip in Night Studio](docs/images/clip-review.png)

This repository is the backend. [Night Studio](https://github.com/JlordS32/clipfarm-night-studio) is the web app shown above, with demo data.

## What it does

- Scans a YouTube recording or Twitch VOD and ranks moments by loudness, YouTube's "Most replayed" graph and chat activity.
- Renders 1080x1920 clips with word-by-word captions, built-in layouts for webcam and gameplay, and layouts you design yourself.
- Can ask Codex, Claude Code or a model API to choose the cut and write the title. This is off by default, and clips render without it.
- Watches live channels and records only what your rules allow.
- Queues approved clips for YouTube, TikTok, Instagram and Facebook, using developer apps you register.

It is an early project built for one owner on one Windows machine. One real clip has been uploaded to YouTube so far. The other platforms have only been tested against stand-in services, and live watching has had only short checks. [Current status](docs/project-status.md) lists what works and what does not.

## Use it responsibly

Get permission from the creator before you clip or repost their stream, and follow the terms of each platform and model provider you connect. ClipFarm credits and links the source, but it cannot give you the rights to it.

## Install on Windows

You need 64-bit Windows 10 or 11, about 3 GB of free disk space plus room for your clips, and Microsoft's Visual C++ runtime, which most PCs already have. The installer tells you if it is missing. Nothing else needs administrator rights.

1. [Download ClipFarm](https://github.com/JlordS32/clipfarm-backend/archive/refs/heads/main.zip) and extract it to a folder you will keep, such as `Documents\ClipFarm`.
2. Double-click `install.cmd`. It downloads everything ClipFarm needs, including Night Studio and its own database.
3. Double-click `start.cmd`. Your browser opens Night Studio, and the sign-in code is already copied for you to paste.

Windows may warn that the files came from the internet. The scripts are plain text in [`scripts/windows`](scripts/windows), so you can read them first.

Keep the `start.cmd` window open while you use ClipFarm, and press Ctrl+C in it to stop. Your clips, settings and database stay in `%LOCALAPPDATA%\ClipFarm`. The [Windows install guide](docs/windows-install.md) covers updating, removing and fixing problems.

## Setup for development

Use the same Git commit and dependency lock when reproducing a run. `pyproject.toml` is the single editable dependency declaration; generated `uv.lock` records the exact resolved Python dependencies. Both are committed. There are no separately maintained requirements files.

### Prerequisites

The current development target is Windows with PowerShell. The test suite, API and workers also run on Linux, but only Windows gets regular use. These versions were exercised locally:

| Tool               | Tested version    | Purpose                                                        |
| ------------------ | ----------------- | -------------------------------------------------------------- |
| Python             | 3.12.10           | Application runtime; project requires Python 3.12 or newer     |
| uv                 | 0.13.4            | Create `.venv`, install locked dependencies and run commands |
| FFmpeg and FFprobe | 8.1               | Media processing, inspection and native integration tests      |
| Codex CLI          | 0.154.0           | Editorial calls only; requires normal ChatGPT sign-in          |
| Git                | Installed locally | Checkout traceability                                          |

Make the tools available on `PATH`. Codex is not needed for import-only use or the test suite. FFmpeg/FFprobe are required for media work and native tests. Dependencies and speech-model weights may need downloading on first setup; model-backed runs need network access.

### Create and activate the environment

Clone the repository, open its root directory in PowerShell, and check out the commit or release you want to reproduce. For the tested Python version:

```powershell
uv sync --locked --python 3.12.10
.\.venv\Scripts\Activate.ps1
python --version
uv pip check
clipfarm --help
clipfarm-evaluate --help
clipfarm-live --help
```

The sync command creates or updates the ignored `.venv`, installs runtime and development dependencies, and installs the local `clipfarm` command. `--locked` fails if the dependency declaration and lock disagree rather than silently choosing a new resolution. Synchronization prepares the environment; activation selects it for the current PowerShell session. After activation, run Python, ClipFarm and development tools directly.

For a fresh reproduction, use a new checkout and run the same commands. Do not copy `.venv` from another machine. No database, Docker setup or cloud service is needed for the offline prototype.

## Daily development

From the repository root, activate the environment in each new terminal:

```powershell
.\.venv\Scripts\Activate.ps1
```

Source changes are picked up by the editable installation. Run the checks directly:

```powershell
ruff check src tests
ruff format --check src tests
mypy
python -m unittest discover -s tests -v
```

The tests include real FFmpeg rendering and decoding, alongside stubbed editorial orchestration. They do not call the model service or require account credentials. PostgreSQL integration tests run when `CLIPFARM_TEST_DATABASE_URL` points to a disposable database; otherwise they skip.

## Run with your own recording

For import and media inspection only:

```powershell
clipfarm offline recording.mp4 --creator creator --source-url https://example.com/broadcast --store output/artifacts
```

Replace the input file, creator and original broadcast URL with your source details. The media is copied into content-addressed storage and its provenance is retained. An omitted broadcast offset remains unknown.

To exercise the model-backed pipeline, first complete normal Codex sign-in and check its status:

```powershell
codex login
codex login status
clipfarm offline recording.mp4 --creator creator --source-url https://example.com/broadcast --store output/artifacts --make-clip --model gpt-5.6-sol --work output/runs
```

The model name is an explicit example tested with the development account, not a promise of availability on another account. Use an account-available model. The prototype accepts source recordings up to 120 seconds and may return reject or needs_review instead of rendering a clip. It does not upload results.

## Run the full app

The Windows installer above sets all of this up. To do it by hand, the full app adds a PostgreSQL queue, separate workers and a private local API, which Night Studio needs. Install PostgreSQL, copy `.env.example` to `.env`, fill in the two values, then follow the [service setup guide](docs/service-setup.md). `clipfarm offline` keeps working without a database.

```powershell
clipfarm migrate
clipfarm start
```

`clipfarm start` runs the API, scanner, worker and publisher together. With it running, set up [Night Studio](https://github.com/JlordS32/clipfarm-night-studio) and open it in your browser.

To queue a file from a second terminal instead:

```powershell
clipfarm submit recording.mp4 --creator creator --source-url https://example.com/broadcast --model gpt-5.6-sol --key recording-001
clipfarm status
```

Submission queues work; the worker does it. AI editing is off until you turn it on.

## Dependency updates and reproducibility

Record the Git commit, Python/native-tool/CLI versions, source media digest, selected model and run report when comparing results. The report, packet, decisions and execution metadata are written under the selected work directory. `output/`, `.venv`, credentials and generated media stay out of Git; the historical sample from the separate upstream checkout is not included in a fresh clone.

The lock reproduces Python dependency resolution. It does not pin operating-system libraries, FFmpeg builds, fonts, downloaded speech-model weights or the remote editorial model. The current speech adapter uses the `small` model on CPU/int8. Model decisions can vary between runs, so reproducing an environment does not guarantee identical editorial decisions or video bytes.

After pulling dependency changes, run `uv sync --locked` before continuing. Change dependencies through uv, validate the affected behavior, and commit the declaration and lock together:

```powershell
uv add package-name
uv add --dev development-tool
uv remove package-name
```

Do not manually edit `uv.lock`, install ad hoc dependencies into the project environment, or maintain a parallel dependency list. See [architecture](docs/architecture.md) and [current status](docs/project-status.md) for implementation boundaries and open work.

For analysis of saved reports or explicitly bounded evaluation runs, follow the [evaluation setup guide](docs/evaluation-guide.md). Syncing the lock also installs the headless CPU framing dependency and its bundled classifier.

For local live observation and capture, follow the [live setup guide](docs/live-service.md).

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md). Report security problems privately, as described in [SECURITY.md](SECURITY.md).

## License

[MIT](LICENSE). Code, fonts and models from others are listed in [third-party notices](THIRD_PARTY_NOTICES.md).
