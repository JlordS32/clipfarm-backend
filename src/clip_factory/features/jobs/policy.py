from dataclasses import dataclass

STAGES = frozenset({"prepare", "select", "render", "assess"})
MODEL_STAGES = frozenset({"select", "assess"})
WAIT_STATES = frozenset({"waiting_quota", "auth_required", "blocked"})
TERMINAL_STATES = frozenset({"succeeded", "cancelled", "failed", "expired"})
MAX_MEDIA_CAPACITY = 64
LEGACY_EDITORIAL_PROVIDER = "codex"


@dataclass(frozen=True)
class QueuePolicy:
    max_backlog: int = 100
    max_stream_backlog: int = 25
    max_age_seconds: int = 86400
    lease_seconds: int = 120
    max_attempts: int = 3
    retry_seconds: int = 30
    max_invocations_per_source: int = 3
    max_rerenders: int = 1
    max_running_prepare: int = 1
    max_running_render: int = 1
    max_running_media: int = 2

    def __post_init__(self) -> None:
        if any(value <= 0 for value in self.__dict__.values()):
            raise ValueError("Queue policy values must be positive")
        for capacity in (self.max_running_prepare, self.max_running_render, self.max_running_media):
            if type(capacity) is not int or capacity > MAX_MEDIA_CAPACITY:
                raise ValueError(
                    f"Media capacity must be an integer between 1 and {MAX_MEDIA_CAPACITY}"
                )
