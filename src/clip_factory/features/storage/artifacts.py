import hashlib
import os
import re
import tempfile
from pathlib import Path
from typing import Protocol

ARTIFACT_ID = re.compile(r"[0-9a-f]{64}")
COPY_BUFFER_BYTES = 1024 * 1024


class ArtifactStore(Protocol):
    def put_file(self, source: Path) -> str: ...

    def path_for(self, artifact_id: str) -> Path: ...


class FilesystemArtifactStore:
    def __init__(self, root: Path) -> None:
        self.root = root.expanduser().resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def path_for(self, artifact_id: str) -> Path:
        if not ARTIFACT_ID.fullmatch(artifact_id):
            raise ValueError("Invalid artifact ID")
        return self.root / artifact_id

    def put_file(self, source: Path) -> str:
        temporary: Path | None = None
        try:
            with (
                source.open("rb") as incoming,
                tempfile.NamedTemporaryFile(dir=self.root, delete=False) as outgoing,
            ):
                temporary = Path(outgoing.name)
                digest = hashlib.sha256()
                while chunk := incoming.read(COPY_BUFFER_BYTES):
                    digest.update(chunk)
                    outgoing.write(chunk)
                outgoing.flush()
                os.fsync(outgoing.fileno())

            artifact_id = digest.hexdigest()
            destination = self.path_for(artifact_id)
            # Publish only a fully written file; interrupted copies never become artifacts.
            os.replace(temporary, destination)
            return artifact_id
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
