# ClipFarm

A planned local-first service for turning GTA VI streams into reviewable vertical clips.

**Current stage: P2 offline prototype.** Source import, transcription, detection, bounded editorial calls, native rendering and review reports are implemented. Acceptance and P0 isolation/quality gates remain open. Live service, containers and deployment remain deferred.

## Proposed workflow

```text
Monitor a selected stream
  -> capture footage and chat
  -> detect candidate moments
  -> transcribe and prepare visual evidence
  -> subscription-authenticated agent makes editorial decisions
  -> scripts render and validate the clip
  -> owner reviews the result
```

The initial model-access choice is a subscription-authenticated Codex worker using the owner's ChatGPT account. The service will start with one stream and allow capacity to grow through configuration and additional workers. Discord and a local frontend are planned interfaces to the same backend.

The first detector uses the current heuristics behind replaceable detection/ranking contracts. A persistent source observer will watch configured channels and request capture automatically. Later ML implementations can use the same versioned handoffs while capture, durable jobs and review stay independent.

Initial production will run on the owner's current Windows machine after local validation. Cloud hosting is an optional later migration, with backend components moved gradually through the existing boundaries.

## Reproducible local setup

Use the same Git commit and dependency lock when reproducing a run. `pyproject.toml` is the single editable dependency declaration; generated `uv.lock` records the exact resolved Python dependencies. Both are committed. There are no separately maintained requirements files.

### Prerequisites

The current development target is Windows with PowerShell. These versions were exercised locally:

| Tool | Tested version | Purpose |
|---|---|---|
| Python | 3.12.10 | Application runtime; project requires Python 3.12 or newer |
| uv | 0.13.4 | Create `.venv`, install locked dependencies and run commands |
| FFmpeg and FFprobe | 8.1 | Media processing, inspection and native integration tests |
| Codex CLI | 0.154.0 | Editorial calls only; requires normal ChatGPT sign-in |
| Git and RTK | Installed locally | Checkout traceability and command wrappers used below |

Make the tools available on `PATH`. Codex is not needed for import-only use or the test suite. FFmpeg/FFprobe are required for media work and native tests. Dependencies and speech-model weights may need downloading on first setup; model-backed runs need network access.

### Create the environment

Clone the repository, open its root directory in PowerShell, and check out the commit or release you want to reproduce. For the tested Python version:

```powershell
rtk git rev-parse HEAD
rtk proxy uv sync --locked --python 3.12.10
rtk proxy uv run --locked python --version
rtk proxy uv pip check
rtk proxy uv run --locked clipfarm --help
```

The sync command creates or updates the ignored `.venv`, installs runtime and development dependencies, and installs the local `clipfarm` command. `--locked` fails if the dependency declaration and lock disagree rather than silently choosing a new resolution. Activation is unnecessary when using `uv run`.

For a fresh reproduction, use a new checkout and run the same commands. Do not copy `.venv` from another machine. No database, Docker setup or cloud service is needed for the offline prototype.

### Verify the checkout

Run from the repository root:

```powershell
rtk proxy uv run --locked ruff check src tests
rtk proxy uv run --locked ruff format --check src tests
rtk proxy uv run --locked mypy
rtk proxy uv run --locked python -m unittest discover -s tests -v
```

The tests include real FFmpeg rendering and decoding, alongside stubbed editorial orchestration. They do not call the model service or require account credentials. P2's broader editorial and isolation acceptance gates remain open even when these checks pass.

### Run with your own recording

For import and media inspection only:

```powershell
rtk proxy uv run --locked clipfarm recording.mp4 --creator creator --source-url https://example.com/broadcast --store var/artifacts
```

Replace the input file, creator and original broadcast URL with your source details. The media is copied into content-addressed storage and its provenance is retained. An omitted broadcast offset remains unknown.

To exercise the model-backed pipeline, first complete normal Codex sign-in and check its status:

```powershell
rtk proxy codex login
rtk proxy codex login status
rtk proxy uv run --locked clipfarm recording.mp4 --creator creator --source-url https://example.com/broadcast --store var/artifacts --make-clip --model gpt-5.6-sol --work var/runs
```

The model name is an explicit example tested with the development account, not a promise of availability on another account. Use an account-available model. The prototype accepts source recordings up to 120 seconds and may return reject or needs_review instead of rendering a clip. It does not upload results.

### Preserve evidence and manage updates

Record the Git commit, Python/native-tool/CLI versions, source media digest, selected model and run report when comparing results. The report, packet, decisions and execution metadata are written under the selected work directory. `var/`, `.venv`, credentials and generated media stay out of Git; the historical sample from the separate upstream checkout is not included in a fresh clone.

The lock reproduces Python dependency resolution. It does not pin operating-system libraries, FFmpeg builds, fonts, downloaded speech-model weights or the remote editorial model. The current speech adapter uses the `small` model on CPU/int8. Model decisions can vary between runs, so reproducing an environment does not guarantee identical editorial decisions or video bytes.

Change dependencies through uv, validate the affected behavior, and commit the declaration and lock together:

```powershell
rtk proxy uv add package-name
rtk proxy uv add --dev development-tool
rtk proxy uv remove package-name
```

Do not manually edit `uv.lock`, install ad hoc dependencies into the project environment, or maintain a parallel dependency list. See [local development](docs/local-development.md) and [P2 evidence](docs/p2-offline-pipeline.md) for implementation details and open gates.

## Documentation

- [Documentation index](docs/README.md)
- [Project status and scope](docs/project-status.md)
- [Service plan - draft under review](docs/service-plan.md)
- [P2 offline pipeline and commands](docs/p2-offline-pipeline.md)
- [Implementation plan - local-first draft](docs/implementation-plan.md)
- [Implementation review - modules, observer, ML and storage](docs/reviews/implementation-plan-review.md)
- [iShowSpeed sample and proposed automated workflow](docs/workflows/clip-generation.md)
- [Video workflow comparison - research](docs/research/service-plan-video-review.md)
- [Upstream project and earlier sample](docs/references/upstream.md)
- [Project instructions for agents](AGENTS.md)

## Repository structure

```text
ClipFarm/
  AGENTS.md
  README.md
  .gitignore
  .gitattributes
  .editorconfig
  pyproject.toml
  uv.lock
  src/clip_factory/
  tests/
  licenses/
  docs/
    README.md
    project-status.md
    service-plan.md
    implementation-plan.md
    reviews/
      implementation-plan-review.md
    workflows/
      clip-generation.md
    research/
      service-plan-video-review.md
    references/
      upstream.md
```

## Git and local files

Remote: [JlordS32/ClipFarm](https://github.com/JlordS32/ClipFarm).

```powershell
rtk git status
rtk git diff
rtk git remote -v
```

The ignore rules cover credentials, local environment files, Python environments/caches, recordings, generated artifacts, model downloads, runtime data and local agent state. Commit lockfiles and sanitized configuration examples when those are introduced during implementation.

Development is authorized through P2; follow the recorded milestone gates before expanding scope. Durable jobs, live capture and Discord follow in later phases. Deployment remains later work. No software installation or agent login is required just to review the documentation.

Development commands and current limitations: [local development](docs/local-development.md).
