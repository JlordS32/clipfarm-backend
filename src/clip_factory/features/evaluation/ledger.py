import hashlib
import json
import tempfile
from pathlib import Path
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

from .contracts import OwnerReview

MAXIMUM_JSON_BYTES = 8 * 1024 * 1024
JSON_OBJECT = TypeAdapter(dict[str, object])


class UsageRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")
    entry_id: str = Field(default_factory=lambda: str(uuid4()))
    source_digest: str
    reserved: int = Field(ge=0, le=3)
    reported_calls: int | None = Field(default=None, ge=0)
    report_path: str | None = None
    report_digest: str | None = None
    state: Literal["reserved", "imported", "completed", "unknown"] = "reserved"
    elapsed_seconds: float | None = Field(default=None, ge=0)
    error: str | None = None

    @property
    def charged(self) -> int:
        return self.reserved if self.reported_calls is None else self.reported_calls


class EvaluationLedger(BaseModel):
    model_config = ConfigDict(extra="forbid")
    schema_version: Literal[1] = 1
    evaluation_id: str
    case_sources: dict[str, str] = Field(default_factory=dict)
    source_digests: list[str] = Field(default_factory=list)
    usage: list[UsageRecord] = Field(default_factory=list)
    owner_reviews: dict[str, list[OwnerReview]] = Field(default_factory=dict)

    def calls(self, source_digest: str | None = None) -> int:
        return sum(
            record.charged
            for record in self.usage
            if source_digest is None or record.source_digest == source_digest
        )


def digest_file(path: Path) -> str:
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def read_json(path: Path) -> dict[str, object]:
    if path.stat().st_size > MAXIMUM_JSON_BYTES:
        raise ValueError("Evaluation JSON exceeds the bounded input size")
    return JSON_OBJECT.validate_python(json.loads(path.read_text(encoding="utf-8")))


def write_json(path: Path, value: object) -> None:
    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, delete=False
        ) as output:
            temporary = Path(output.name)
            json.dump(value, output, indent=2, sort_keys=True)
            output.write("\n")
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
