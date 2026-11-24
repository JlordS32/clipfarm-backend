import json
import re
import tempfile
from collections.abc import Callable
from dataclasses import asdict
from importlib.metadata import version
from pathlib import Path
from typing import TYPE_CHECKING, Any, BinaryIO

from psycopg import Connection

from clip_factory.features.detection import DEFAULT_DETECTOR_ID, DEFAULT_RANKER_ID
from clip_factory.features.editorial import RUNTIME_POLICY_VERSION, editorial_runtime_for_model
from clip_factory.features.processing import (
    DEFAULT_FRAMING_POLICY,
    FFMPEG_RENDERER_ID,
    FRAME_SAMPLER_ID,
    FRAMING_ESTIMATOR_ID,
    WHISPER_TRANSCRIBER_ID,
)
from clip_factory.features.storage import FilesystemArtifactStore
from clip_factory.limits import SOURCE_WINDOW_MAX_MS

from .provenance import CaptureSourceContext
from .sources import SourceCredit

if TYPE_CHECKING:
    from clip_factory.features.jobs import JobQueue

MODEL_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}")
COPY_CHUNK_BYTES = 1048576
PIPELINE_VERSION = "p3-offline-v4"


def pipeline_snapshot(
    model: str,
    *,
    detector_id: str = DEFAULT_DETECTOR_ID,
    ranker_id: str = DEFAULT_RANKER_ID,
    transcriber_id: str = WHISPER_TRANSCRIBER_ID,
    renderer_id: str = FFMPEG_RENDERER_ID,
    framing_estimator_id: str = FRAMING_ESTIMATOR_ID,
    editorial_runtime: str = RUNTIME_POLICY_VERSION,
) -> dict[str, object]:
    if not MODEL_NAME.fullmatch(model):
        raise ValueError("Invalid model identifier")
    return {
        "pipeline_version": PIPELINE_VERSION,
        "model": model,
        "editorial_runtime": editorial_runtime,
        "detector_id": detector_id,
        "ranker_id": ranker_id,
        "transcriber_id": transcriber_id,
        "renderer_id": renderer_id,
        "source_max_ms": SOURCE_WINDOW_MAX_MS,
        "clip_max_ms": 60000,
        "frame_limit": 12,
        "frame_sampler_id": FRAME_SAMPLER_ID,
        "framing_estimator_id": framing_estimator_id,
        "framing_policy": asdict(DEFAULT_FRAMING_POLICY),
        "packages": {
            name: version(name)
            for name in [
                "clipfarm",
                "faster-whisper",
                "numpy",
                "pydantic",
                "opencv-python-headless",
            ]
        },
    }


class SourceRegistrar:
    def __init__(
        self,
        queue: "JobQueue",
        store: FilesystemArtifactStore,
        work_root: Path,
        upload_limit_bytes: int = 134217728,
        storage_limit_bytes: int = 5368709120,
        *,
        detector_id: str = DEFAULT_DETECTOR_ID,
        ranker_id: str = DEFAULT_RANKER_ID,
        editorial_runtime: str = RUNTIME_POLICY_VERSION,
    ) -> None:
        self.queue = queue
        self.store = store
        self.work_root = work_root.resolve()
        self.upload_limit_bytes = upload_limit_bytes
        self.storage_limit_bytes = storage_limit_bytes
        self.detector_id = detector_id
        self.ranker_id = ranker_id
        self.editorial_runtime = editorial_runtime
        if store.max_bytes is None or store.max_bytes > storage_limit_bytes:
            raise ValueError("Source registration requires a byte-bounded artifact store")

    def submit_file(
        self,
        path: Path,
        credit: SourceCredit,
        model: str,
        idempotency_key: str,
        *,
        capture_context: CaptureSourceContext | None = None,
        admission_guard: Callable[[Connection[dict[str, Any]]], None] | None = None,
    ) -> dict[str, object]:
        with path.open("rb") as stream:
            return self.submit_stream(
                stream,
                credit,
                model,
                idempotency_key,
                capture_context=capture_context,
                admission_guard=admission_guard,
            )

    def submit_stream(
        self,
        stream: BinaryIO,
        credit: SourceCredit,
        model: str,
        idempotency_key: str,
        *,
        capture_context: CaptureSourceContext | None = None,
        admission_guard: Callable[[Connection[dict[str, Any]]], None] | None = None,
    ) -> dict[str, object]:
        snapshot = pipeline_snapshot(
            model,
            detector_id=self.detector_id,
            ranker_id=self.ranker_id,
            editorial_runtime=editorial_runtime_for_model(model, self.editorial_runtime),
        )
        if not idempotency_key.strip() or len(idempotency_key) > 200:
            raise ValueError("Idempotency key must contain 1-200 characters")
        staging = self.work_root / "ingest"
        staging.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=staging) as temporary:
            source = Path(temporary) / "upload"
            size = 0
            with source.open("wb") as output:
                while chunk := stream.read(COPY_CHUNK_BYTES):
                    size += len(chunk)
                    if size > self.upload_limit_bytes:
                        raise ValueError("Source exceeds upload byte limit")
                    output.write(chunk)
            if size == 0:
                raise ValueError("Source is empty")
            with self.store.lock():
                media_id = self.store.put_file(source)
                manifest: dict[str, object] = {
                    "schema_version": 1,
                    "media_artifact_id": media_id,
                    "credit": credit.provenance(),
                }
                if capture_context is not None:
                    manifest["capture_context"] = capture_context.model_dump(mode="json")
                path = Path(temporary) / "source.json"
                path.write_text(json.dumps(manifest, sort_keys=True) + "\n", encoding="utf-8")
                source_id = self.store.put_file(path)
                manifest["artifacts"] = [
                    {"id": media_id, "size_bytes": size, "kind": "source"},
                    {
                        "id": source_id,
                        "size_bytes": self.store.path_for(source_id).stat().st_size,
                        "kind": "json",
                    },
                ]
                return self.queue.submit(
                    source_id,
                    manifest,
                    snapshot,
                    credit.creator.casefold(),
                    idempotency_key,
                    admission_guard=admission_guard,
                )
