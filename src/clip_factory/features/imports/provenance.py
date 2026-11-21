import json
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, JsonValue, model_validator


class CaptureSourceContext(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: int = Field(default=1, ge=1, le=1)
    session_id: str = Field(min_length=1, max_length=100)
    broadcast_id: str = Field(min_length=1, max_length=200)
    epoch: int = Field(ge=0)
    start_ms: int = Field(ge=0)
    end_ms: int = Field(gt=0)
    anchor_utc: datetime
    signal_evidence: dict[str, JsonValue]

    @model_validator(mode="after")
    def bounded_window(self) -> "CaptureSourceContext":
        if not 0 < self.end_ms - self.start_ms <= 120000:
            raise ValueError("Captured source exceeds its bounded window")
        if self.anchor_utc.tzinfo is None:
            raise ValueError("Capture provenance requires a UTC anchor")
        if len(json.dumps(self.signal_evidence, allow_nan=False).encode()) > 16384:
            raise ValueError("Capture signal evidence is too large")
        return self
