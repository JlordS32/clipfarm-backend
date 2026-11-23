import json
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path
from urllib.parse import urlsplit

from clip_factory.features.processing import inspect_media
from clip_factory.features.providers import ChannelIdentity
from clip_factory.features.storage import ArtifactStore

from .provenance import CaptureSourceContext

SOURCE_SCHEMA_VERSION = 1


@dataclass(frozen=True)
class SourceCredit:
    creator: str
    original_url: str
    broadcast_offset_ms: int | None = None
    source_channel: ChannelIdentity | None = None

    def provenance(self) -> dict[str, str | int | None]:
        return {
            "creator": self.creator,
            "original_url": self.original_url,
            "broadcast_offset_ms": self.broadcast_offset_ms,
        }

    def __post_init__(self) -> None:
        parsed = urlsplit(self.original_url)
        if (
            not self.creator.strip()
            or parsed.scheme not in {"http", "https"}
            or not parsed.netloc
            or parsed.username is not None
            or parsed.password is not None
        ):
            raise ValueError("Creator and an original HTTP(S) URL without credentials are required")
        if self.broadcast_offset_ms is not None and self.broadcast_offset_ms < 0:
            raise ValueError("Broadcast offset cannot be negative")


def import_source(
    source: Path,
    credit: SourceCredit,
    store: ArtifactStore,
    *,
    capture_context: CaptureSourceContext | None = None,
) -> str:
    media_artifact_id = store.put_file(source)
    # Inspect the immutable copy so metadata and digest describe exactly the same bytes.
    media = inspect_media(store.path_for(media_artifact_id))
    manifest = {
        "schema_version": SOURCE_SCHEMA_VERSION,
        "media_artifact_id": media_artifact_id,
        "credit": credit.provenance(),
        "media": asdict(media),
    }
    if capture_context is not None:
        manifest["capture_context"] = capture_context.model_dump(mode="json")
    with tempfile.TemporaryDirectory(prefix="clipfarm-import-") as scratch:
        path = Path(scratch) / "source.json"
        path.write_text(json.dumps(manifest, sort_keys=True, indent=2) + "\n", encoding="utf-8")
        return store.put_file(path)
