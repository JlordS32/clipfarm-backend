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
        self._usage_path = self.root / ".usage"
        self._lock = FileLock(str(self.root / ".storage.lock"))

    def path_for(self, artifact_id: str) -> Path:
        if not ARTIFACT_ID.fullmatch(artifact_id):
            raise ValueError("Invalid artifact ID")
        path = self.root / artifact_id
        if path.is_symlink():
            raise ValueError("Artifact symlinks are not supported")
        return path

    def lock(self) -> FileLock:
        return self._lock

    def used_bytes(self) -> int:
        with self.lock():
            return self._read_usage()

    def invalidate_usage(self) -> None:
        """Drop the cached byte count; callers must hold the storage lock."""
        self._usage_path.unlink(missing_ok=True)

    def put_file(self, source: Path) -> str:
        if self.max_bytes is None:
            artifact_id = self._copy_file(source)
            with self.lock():
                self.invalidate_usage()
            return artifact_id
        with self.lock():
            with source.open("rb") as incoming:
                digest = hashlib.file_digest(incoming, "sha256").hexdigest()
            if self.path_for(digest).is_file():
                self.path_for(digest).touch()
                return digest
            used = self._read_usage()
            artifact_id = self._copy_file(source, self.max_bytes - used)
            self._write_usage(used + self.path_for(artifact_id).stat().st_size)
            return artifact_id

    def _read_usage(self) -> int:
        try:
            used = int(self._usage_path.read_text(encoding="ascii"))
        except (FileNotFoundError, ValueError):
            return self._scan_usage()
        return used if used >= 0 else self._scan_usage()

    def _scan_usage(self) -> int:
        return sum(
            path.stat().st_size
            for path in self.root.iterdir()
            if ARTIFACT_ID.fullmatch(path.name) and not path.is_symlink() and path.is_file()
        )

    def _write_usage(self, used: int) -> None:
        # Replace atomically so a crash never leaves a truncated, understated count.
        pending = self._usage_path.with_name(".usage.pending")
        pending.write_text(str(used), encoding="ascii")
        os.replace(pending, self._usage_path)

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
