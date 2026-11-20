import hashlib
import os
import re
import tempfile
from pathlib import Path
from typing import Protocol

from filelock import FileLock

ARTIFACT_ID = re.compile(r"[0-9a-f]{64}")
COPY_BUFFER_BYTES = 1024 * 1024


class ArtifactStore(Protocol):
    def put_file(self, source: Path) -> str: ...

    def path_for(self, artifact_id: str) -> Path: ...


class FilesystemArtifactStore:
    def __init__(self, root: Path, max_bytes: int | None = None) -> None:
        self.root = root.expanduser().resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.max_bytes = max_bytes

    def path_for(self, artifact_id: str) -> Path:
        if not ARTIFACT_ID.fullmatch(artifact_id):
            raise ValueError("Invalid artifact ID")
        path = self.root / artifact_id
        if path.is_symlink():
            raise ValueError("Artifact symlinks are not supported")
        return path

    def put_file(self, source: Path) -> str:
        if self.max_bytes is None:
            return self._copy_file(source)
        with FileLock(str(self.root / ".storage.lock")):
            with source.open("rb") as incoming:
                digest = hashlib.file_digest(incoming, "sha256").hexdigest()
            if self.path_for(digest).is_file():
                self.path_for(digest).touch()
                return digest
            used = sum(p.stat().st_size for p in self.root.iterdir() if p.is_file())
            return self._copy_file(source, self.max_bytes - used)

    def _copy_file(self, source: Path, remaining: int | None = None) -> str:
        temporary: Path | None = None
        try:
            with (
                source.open("rb") as incoming,
                tempfile.NamedTemporaryFile(dir=self.root, delete=False) as outgoing,
            ):
                temporary = Path(outgoing.name)
                digest = hashlib.sha256()
                copied = 0
                while chunk := incoming.read(COPY_BUFFER_BYTES):
                    copied += len(chunk)
                    if remaining is not None and copied > remaining:
                        raise ValueError("Artifact storage byte budget exhausted")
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
