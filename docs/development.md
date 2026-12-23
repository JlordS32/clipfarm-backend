# Development

How to set up ClipFarm to work on the code, run the checks and reproduce a run. To only use ClipFarm, follow the [Windows install guide](windows-install.md) instead.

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

## Dependency updates and reproducibility

Record the Git commit, Python/native-tool/CLI versions, source media digest, selected model and run report when comparing results. The report, packet, decisions and execution metadata are written under the selected work directory. `output/`, `.venv`, credentials and generated media stay out of Git; the historical sample from the separate upstream checkout is not included in a fresh clone.

The lock reproduces Python dependency resolution. It does not pin operating-system libraries, FFmpeg builds, fonts, downloaded speech-model weights or the remote editorial model. The current speech adapter uses the `small` model on CPU/int8. Model decisions can vary between runs, so reproducing an environment does not guarantee identical editorial decisions or video bytes.

After pulling dependency changes, run `uv sync --locked` before continuing. Change dependencies through uv, validate the affected behavior, and commit the declaration and lock together:

```powershell
uv add package-name
uv add --dev development-tool
uv remove package-name
```

Do not manually edit `uv.lock`, install ad hoc dependencies into the project environment, or maintain a parallel dependency list. See [architecture](architecture.md) and [current status](project-status.md) for implementation boundaries and open work.

For analysis of saved reports or explicitly bounded evaluation runs, follow the [evaluation setup guide](evaluation-guide.md). Syncing the lock also installs the headless CPU framing dependency and its bundled classifier.

For local live observation and capture, follow the [live setup guide](live-service.md).
