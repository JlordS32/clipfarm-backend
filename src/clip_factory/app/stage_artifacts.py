import json
from pathlib import Path
from typing import Any

from clip_factory.features.editorial import EvidencePacket
from clip_factory.features.storage import FilesystemArtifactStore


class StageArtifacts:
    def __init__(self, store: FilesystemArtifactStore, workspace: Path) -> None:
        self.store = store
        self.workspace = workspace
        self.registered: list[dict[str, Any]] = []

    def put(self, path: Path, kind: str) -> str:
        artifact_id = self.store.put_file(path)
        self.registered.append(
            {
                "id": artifact_id,
                "size_bytes": self.store.path_for(artifact_id).stat().st_size,
                "kind": kind,
            }
        )
        return artifact_id

    def json(self, payload: Any, name: str) -> str:
        path = self.workspace / name
        path.write_text(json.dumps(payload, sort_keys=True), encoding="utf-8")
        return self.put(path, "json")

    def load(self, artifact_id: str) -> Any:
        return json.loads(self.store.path_for(artifact_id).read_text(encoding="utf-8"))

    def persist_packet(self, packet: EvidencePacket, name: str) -> str:
        data = packet.model_dump()
        for frame in data["frames"]:
            if "file" in frame:
                frame["artifact_id"] = self.put(Path(frame.pop("file")), "frame")
        return self.json(data, name)

    def packet(self, artifact_id: str) -> EvidencePacket:
        data = self.load(artifact_id)
        for frame in data["frames"]:
            frame["file"] = str(self.store.path_for(frame["artifact_id"]))
        return EvidencePacket.model_validate(data)
