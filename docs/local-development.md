# Local development

P2 commands, implemented boundaries and open gates are in [the offline pipeline guide](p2-offline-pipeline.md). The P1 details below describe the initial import increment.

P1 foundation increment: source import, media inspection and content-addressed filesystem artifacts. Python 3.12+, FFmpeg and FFprobe must be available. No database, model runtime or upstream checkout is required to import your own recording.

```powershell
rtk proxy uv sync --locked
rtk proxy uv run clipfarm recording.mp4 --creator creator --source-url https://example.com/broadcast
rtk proxy uv run ruff check src tests
rtk proxy uv run ruff format --check src tests
rtk proxy uv run mypy
rtk proxy uv run python -m unittest discover -s tests -v
```

Use `--store <absolute-directory>` or `CLIPFARM_STORE` to select storage. The default is `.clipfarm/artifacts` in the user's home, independent of the working directory. Use an ignored `var/` directory for project-local experiments. `--broadcast-offset-ms` is optional: omitted means unknown, not zero.

The CLI returns a source ID and manifest path. Artifacts use SHA-256 IDs. The source manifest records the immutable media digest, duration/dimensions/audio and original creator/URL. Different attribution produces distinct source manifests while reusing identical media. No absolute input path is stored in the manifest. Inspection runs against the stored copy to avoid input changes causing digest/metadata drift.

Failed inspection cannot publish a source manifest. It can leave an unreferenced media blob; durable reference reconciliation is P3 work. The store is a local trusted-directory adapter, not an HTTP file server. Import performs no model calls or uploads.

## Verified in this increment

- Native FFmpeg fixture import and repeated import with stable identity.
- Different creator metadata preserves separate provenance.
- Rejected path traversal IDs and cleanup after failed artifact publication.
- CLI import of the existing 90-second sample from outside the project working directory.
- Ruff, strict mypy and unittest checks.

No upstream code was copied. Transcription, candidate scoring, crop/caption/render adapters and configuration-selected editorial stages still need later P1/P2 increments. The native render diagnostic in P0 is not yet a packaged renderer. See [P0 feasibility](p0-feasibility.md) for unresolved model/runtime checks.

## Reproducing the virtual environment

`uv sync --locked` creates or updates `.venv` using `uv.lock`. The environment is ignored, not committed. Runtime versions are pinned in a readable, hash-free `requirements.txt`; tooling pins/hashes remain in `requirements-dev.txt`. `uv.lock` is the main dependency lock.

```powershell
rtk proxy uv export --locked --no-dev --no-emit-project --no-hashes --output-file requirements.txt
rtk proxy uv export --only-dev --no-emit-project --output-file requirements-dev.txt
```

For pip, create a Python 3.12+ virtual environment and install the runtime and development files separately:

```powershell
rtk proxy python -m pip install -r requirements.txt
rtk proxy python -m pip install --require-hashes -r requirements-dev.txt
rtk proxy python -m pip install --no-deps -e .
```

FFmpeg/FFprobe and the Codex CLI are external prerequisites. Regenerate exports whenever the dependency lock changes.
