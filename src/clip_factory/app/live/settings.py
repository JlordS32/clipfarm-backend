import os
import socket
from dataclasses import dataclass, field
from pathlib import Path

from clip_factory.app.settings import ServiceSettings
from clip_factory.features.capture import CapturePolicy
from clip_factory.features.streamers import ObserverPolicy


@dataclass(frozen=True)
class LiveSettings:
    capture_root: Path
    node_id: str = field(default_factory=socket.gethostname)
    tick_seconds: float = 2.0
    observer_policy: ObserverPolicy = field(default_factory=ObserverPolicy)
    capture_policy: CapturePolicy = field(default_factory=CapturePolicy)

    def __post_init__(self) -> None:
        if not self.node_id.strip() or len(self.node_id) > 100:
            raise ValueError("Invalid recorder node identity")
        if not 0 < self.tick_seconds <= 60:
            raise ValueError("Invalid live service interval")

    @classmethod
    def from_env(cls, service: ServiceSettings) -> "LiveSettings":
        return cls(
            capture_root=Path(
                os.getenv("CLIPFARM_CAPTURE_ROOT", str(service.work_root / "capture"))
            )
            .expanduser()
            .resolve(),
            node_id=os.getenv("CLIPFARM_NODE_ID", socket.gethostname()),
            tick_seconds=float(os.getenv("CLIPFARM_LIVE_TICK_SECONDS", "2")),
            observer_policy=ObserverPolicy(
                recorder_capacity=int(os.getenv("CLIPFARM_RECORDER_CAPACITY", "1")),
                node_capacity=int(os.getenv("CLIPFARM_NODE_CAPACITY", "1")),
            ),
            capture_policy=CapturePolicy(
                max_bytes=int(os.getenv("CLIPFARM_CAPTURE_MAX_BYTES", str(2 * 1024**3))),
                rolling_seconds=int(os.getenv("CLIPFARM_ROLLING_SECONDS", "600")),
                segment_seconds=int(os.getenv("CLIPFARM_SEGMENT_SECONDS", "15")),
            ),
        )
