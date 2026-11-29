import os
from dataclasses import dataclass, field, replace
from pathlib import Path

from pydantic import TypeAdapter

from clip_factory.app.components import ComponentConfig, validate_component_config
from clip_factory.features.editorial import editorial_runtime_for_model
from clip_factory.features.jobs import QueuePolicy
from clip_factory.features.processing import DEFAULT_CLIP_LAYOUT, ClipLayoutPreference
from clip_factory.features.providers import DEFAULT_SOURCE_QUALITY, SourceQuality
from clip_factory.features.settings import (
    MAXIMUM_MANUAL_CLIPS,
    MAXIMUM_RUNNING_SCANS,
    OperationalSettings,
)

DEFAULT_QUEUE_POLICY = QueuePolicy()
# Google's default upload allowance per project per day.
DEFAULT_PUBLISHING_DAILY_CAP = 100
MAXIMUM_PUBLISHING_DAILY_CAP = 10_000


@dataclass(frozen=True)
class ServiceSettings:
    database_url: str = field(repr=False)
    api_token: str = field(default="", repr=False)
    api_token_previous: str | None = field(default=None, repr=False)
    artifact_root: Path = field(default_factory=lambda: Path.home() / ".clipfarm" / "artifacts")
    work_root: Path = field(default_factory=lambda: Path.home() / ".clipfarm" / "work")
    # Fonts the owner uploaded for clip text, kept on this computer.
    font_root: Path = field(default_factory=lambda: Path.home() / ".clipfarm" / "fonts")
    host: str = "127.0.0.1"
    port: int = 8000
    upload_limit_bytes: int = 134217728
    storage_limit_bytes: int = 5368709120
    editorial_enabled: bool = False
    editorial_naming: bool = True
    live_enabled: bool = False
    heartbeat_seconds: float = 5.0
    stage_timeout_seconds: float = 600.0
    idle_seconds: float = 2.0
    detector_id: str = ComponentConfig().detector_id
    ranker_id: str = ComponentConfig().ranker_id
    max_running_prepare: int = DEFAULT_QUEUE_POLICY.max_running_prepare
    max_running_render: int = DEFAULT_QUEUE_POLICY.max_running_render
    max_running_media: int = DEFAULT_QUEUE_POLICY.max_running_media
    manual_max_clips: int = 20
    max_running_scans: int = 1
    default_model: str = "gpt-5.6-sol"
    editorial_runtime: str = ComponentConfig().editorial_runtime
    default_clip_layout: ClipLayoutPreference = DEFAULT_CLIP_LAYOUT
    source_quality: SourceQuality = DEFAULT_SOURCE_QUALITY
    # The OAuth client of the Google Cloud project ClipFarm owns, used by "Connect YouTube" by default.
    youtube_client_id: str = ""
    youtube_client_secret: str = field(default="", repr=False)
    publishing_daily_cap: int = DEFAULT_PUBLISHING_DAILY_CAP
    # Uploads each YouTube channel may start in 24 hours, kept under YouTube's own per-channel limit.
    youtube_channel_daily_cap: int = 10

    def __post_init__(self) -> None:
        validate_component_config(
            ComponentConfig(
                self.detector_id, self.ranker_id, editorial_runtime=self.editorial_runtime
            )
        )
        self.queue_policy()
        if self.host not in {"127.0.0.1", "::1", "localhost"}:
            raise ValueError("The private service must bind to loopback")
        if not 0 < self.port <= 65535:
            raise ValueError("Invalid service port")
        if min(self.upload_limit_bytes, self.storage_limit_bytes) <= 0:
            raise ValueError("Storage and upload limits must be positive")
        if min(self.heartbeat_seconds, self.stage_timeout_seconds, self.idle_seconds) <= 0:
            raise ValueError("Worker intervals must be positive")
        if not 1 <= self.manual_max_clips <= MAXIMUM_MANUAL_CLIPS:
            raise ValueError(f"Manual clip limit must be between 1 and {MAXIMUM_MANUAL_CLIPS}")
        if not 1 <= self.max_running_scans <= MAXIMUM_RUNNING_SCANS:
            raise ValueError(f"Concurrent scans must be between 1 and {MAXIMUM_RUNNING_SCANS}")
        if not 1 <= self.youtube_channel_daily_cap <= MAXIMUM_PUBLISHING_DAILY_CAP:
            raise ValueError("CLIPFARM_YOUTUBE_CHANNEL_DAILY_CAP is out of range")
        if not 1 <= self.publishing_daily_cap <= MAXIMUM_PUBLISHING_DAILY_CAP:
            raise ValueError(
                f"Daily upload cap must be between 1 and {MAXIMUM_PUBLISHING_DAILY_CAP}"
            )

    def operational(self) -> OperationalSettings:
        fields = {name: getattr(self, name) for name in OperationalSettings.model_fields}
        fields["editorial_runtime"] = editorial_runtime_for_model(
            self.default_model, self.editorial_runtime
        )
        return OperationalSettings.model_validate(fields)

    def with_operational(self, operational: OperationalSettings) -> "ServiceSettings":
        return replace(self, **operational.model_dump())

    def queue_policy(self) -> QueuePolicy:
        return QueuePolicy(
            max_running_prepare=self.max_running_prepare,
            max_running_render=self.max_running_render,
            max_running_media=self.max_running_media,
        )

    @classmethod
    def from_env(cls) -> "ServiceSettings":
        dsn = os.getenv("CLIPFARM_DATABASE_URL", "")
        if not dsn:
            raise ValueError("Set CLIPFARM_DATABASE_URL to a PostgreSQL connection string")
        defaults = cls(database_url=dsn)
        return cls(
            database_url=dsn,
            api_token=os.getenv("CLIPFARM_API_TOKEN", ""),
            api_token_previous=os.getenv("CLIPFARM_API_TOKEN_PREVIOUS") or None,
            port=int(os.getenv("CLIPFARM_API_PORT", str(defaults.port))),
            artifact_root=Path(os.getenv("CLIPFARM_ARTIFACT_ROOT", str(defaults.artifact_root)))
            .expanduser()
            .resolve(),
            work_root=Path(os.getenv("CLIPFARM_WORK_ROOT", str(defaults.work_root)))
            .expanduser()
            .resolve(),
            font_root=Path(os.getenv("CLIPFARM_FONT_ROOT", str(defaults.font_root)))
            .expanduser()
            .resolve(),
            editorial_enabled=os.getenv("CLIPFARM_EDITORIAL_ENABLED", "false").lower() == "true",
            editorial_naming=os.getenv("CLIPFARM_EDITORIAL_NAMING", "true").lower() == "true",
            live_enabled=os.getenv("CLIPFARM_LIVE_ENABLED", "false").lower() == "true",
            detector_id=os.getenv("CLIPFARM_DETECTOR_ID", defaults.detector_id),
            ranker_id=os.getenv("CLIPFARM_RANKER_ID", defaults.ranker_id),
            max_running_prepare=int(
                os.getenv("CLIPFARM_MAX_RUNNING_PREPARE", str(defaults.max_running_prepare))
            ),
            max_running_render=int(
                os.getenv("CLIPFARM_MAX_RUNNING_RENDER", str(defaults.max_running_render))
            ),
            max_running_media=int(
                os.getenv("CLIPFARM_MAX_RUNNING_MEDIA", str(defaults.max_running_media))
            ),
            manual_max_clips=int(
                os.getenv("CLIPFARM_MANUAL_MAX_CLIPS", str(defaults.manual_max_clips))
            ),
            max_running_scans=int(
                os.getenv("CLIPFARM_MAX_RUNNING_SCANS", str(defaults.max_running_scans))
            ),
            default_model=os.getenv("CLIPFARM_DEFAULT_MODEL", defaults.default_model),
            editorial_runtime=os.getenv("CLIPFARM_EDITORIAL_RUNTIME", defaults.editorial_runtime),
            default_clip_layout=TypeAdapter(ClipLayoutPreference).validate_python(
                os.getenv("CLIPFARM_DEFAULT_CLIP_LAYOUT", defaults.default_clip_layout)
            ),
            source_quality=TypeAdapter(SourceQuality).validate_python(
                int(os.getenv("CLIPFARM_SOURCE_QUALITY", str(defaults.source_quality)))
            ),
            youtube_client_id=os.getenv("CLIPFARM_YOUTUBE_CLIENT_ID", "").strip(),
            youtube_client_secret=os.getenv("CLIPFARM_YOUTUBE_CLIENT_SECRET", "").strip(),
            youtube_channel_daily_cap=int(
                os.getenv(
                    "CLIPFARM_YOUTUBE_CHANNEL_DAILY_CAP", str(defaults.youtube_channel_daily_cap)
                )
            ),
            publishing_daily_cap=int(
                os.getenv("CLIPFARM_PUBLISHING_DAILY_CAP", str(defaults.publishing_daily_cap))
            ),
        )
