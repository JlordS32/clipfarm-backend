import os
from dataclasses import dataclass, field
from pathlib import Path

from .components import ComponentConfig, validate_component_config


@dataclass(frozen=True)
class ServiceSettings:
    database_url: str = field(repr=False)
    api_token: str = field(default="", repr=False)
    artifact_root: Path = field(default_factory=lambda: Path.home() / ".clipfarm" / "artifacts")
    work_root: Path = field(default_factory=lambda: Path.home() / ".clipfarm" / "work")
    host: str = "127.0.0.1"
    port: int = 8000
    upload_limit_bytes: int = 134217728
    storage_limit_bytes: int = 5368709120
    editorial_enabled: bool = False
    heartbeat_seconds: float = 5.0
    stage_timeout_seconds: float = 600.0
    idle_seconds: float = 2.0
    detector_id: str = ComponentConfig().detector_id
    ranker_id: str = ComponentConfig().ranker_id

    def __post_init__(self) -> None:
        validate_component_config(ComponentConfig(self.detector_id, self.ranker_id))
        if self.host not in {"127.0.0.1", "::1", "localhost"}:
            raise ValueError("The private service must bind to loopback")
        if not 0 < self.port <= 65535:
            raise ValueError("Invalid service port")
        if min(self.upload_limit_bytes, self.storage_limit_bytes) <= 0:
            raise ValueError("Storage and upload limits must be positive")
        if min(self.heartbeat_seconds, self.stage_timeout_seconds, self.idle_seconds) <= 0:
            raise ValueError("Worker intervals must be positive")

    @classmethod
    def from_env(cls) -> "ServiceSettings":
        dsn = os.getenv("CLIPFARM_DATABASE_URL", "")
        if not dsn:
            raise ValueError("Set CLIPFARM_DATABASE_URL to a PostgreSQL connection string")
        defaults = cls(database_url=dsn)
        return cls(
            database_url=dsn,
            api_token=os.getenv("CLIPFARM_API_TOKEN", ""),
            artifact_root=Path(os.getenv("CLIPFARM_ARTIFACT_ROOT", str(defaults.artifact_root)))
            .expanduser()
            .resolve(),
            work_root=Path(os.getenv("CLIPFARM_WORK_ROOT", str(defaults.work_root)))
            .expanduser()
            .resolve(),
            editorial_enabled=os.getenv("CLIPFARM_EDITORIAL_ENABLED", "false").lower() == "true",
            detector_id=os.getenv("CLIPFARM_DETECTOR_ID", defaults.detector_id),
            ranker_id=os.getenv("CLIPFARM_RANKER_ID", defaults.ranker_id),
        )
