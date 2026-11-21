# Local development

> Archived historical document. It may describe superseded behavior or old acceptance status. Use [active documentation](../README.md) for current instructions.


The preferred workflow is to sync dependencies, activate `.venv` once per terminal, then run ClipFarm, Python and development tools directly. See the [onboarding guide](../../README.md).

P2 commands, implemented boundaries and open gates are in [the offline pipeline guide](p2-offline-pipeline.md). The P1 details below describe the initial import increment.

P1 foundation increment: source import, media inspection and content-addressed filesystem artifacts. Python 3.12+, FFmpeg and FFprobe must be available. No database, model runtime or upstream checkout is required to import your own recording.

```powershell
uv sync --locked
.\.venv\Scripts\Activate.ps1
clipfarm recording.mp4 --creator creator --source-url https://example.com/broadcast
ruff check src tests
ruff format --check src tests
mypy
python -m unittest discover -s tests -v
```

Use `--store <absolute-directory>` or `CLIPFARM_STORE` to select storage. The default is `.clipfarm/artifacts` in the user's home, independent of the working directory. Use an ignored `output/` directory for project-local experiments. `--broadcast-offset-ms` is optional: omitted means unknown, not zero.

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

`pyproject.toml` is the sole editable dependency declaration. `uv.lock` records the generated exact resolution and is committed with dependency changes. Do not edit the lock manually or maintain separate requirements exports.

`uv sync --locked` creates or updates `.venv` using that resolution and checks that the lock matches the project. The environment is ignored, not committed. It also installs the local package and its `clipfarm` command.

```powershell
uv sync --locked
```

Add or remove dependencies through uv, then commit both project and lock changes together:

```powershell
uv add package-name
uv add --dev development-tool
uv remove package-name
```

FFmpeg/FFprobe and the Codex CLI remain external prerequisites. Verify the relevant application checks after a dependency change; a consistent lock alone does not prove runtime compatibility.
