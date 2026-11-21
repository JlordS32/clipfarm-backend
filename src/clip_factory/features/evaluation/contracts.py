from pathlib import Path
from typing import Literal, Protocol, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from clip_factory.features.imports import SourceCredit
from clip_factory.limits import SOURCE_WINDOW_MAX_MS

Disposition = Literal["keep", "reject", "needs_review"]
CaseCategory = Literal["worthwhile", "ordinary", "quiet_worthwhile", "ambiguous", "scene_change"]
Digest = str
SHA256_PATTERN = r"^[0-9a-f]{64}$"
MAXIMUM_MANIFEST_CASES = 100
MAXIMUM_CASE_INVOCATIONS = 3


class EvaluationModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class EvaluationCredit(EvaluationModel):
    creator: str
    original_url: str
    broadcast_offset_ms: int | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def valid_credit(self) -> Self:
        SourceCredit(self.creator, self.original_url, self.broadcast_offset_ms)
        return self


class ExpectedLabel(EvaluationModel):
    disposition: Disposition
    reason: str = Field(min_length=1)
    reviewer: str | None = None
    independent: bool = False
    start_ms: int | None = Field(default=None, ge=0)
    end_ms: int | None = Field(default=None, gt=0)

    @model_validator(mode="after")
    def valid_label(self) -> Self:
        if self.independent and (self.reviewer is None or not self.reviewer.strip()):
            raise ValueError("Independent labels require an identified reviewer")
        if (self.start_ms is None) != (self.end_ms is None):
            raise ValueError("Expected interval requires both boundaries")
        if self.start_ms is not None and self.end_ms is not None and self.start_ms >= self.end_ms:
            raise ValueError("Expected interval must have positive duration")
        if self.disposition != "keep" and self.start_ms is not None:
            raise ValueError("Only expected keep labels have a target interval")
        return self


class OwnerReview(EvaluationModel):
    artifact_digest: Digest = Field(pattern=SHA256_PATTERN)
    revision: int = Field(ge=0)
    reviewer: str = Field(min_length=1)
    action: Literal["approve", "reject", "changes_requested"]
    viewed_entire_clip: bool = False
    reason: str = Field(min_length=1)


class EvaluationCase(EvaluationModel):
    case_id: str = Field(min_length=1, max_length=100)
    category: CaseCategory
    source_path: Path
    source_digest: Digest | None = Field(default=None, pattern=SHA256_PATTERN)
    credit: EvaluationCredit
    source_offset_ms: int = Field(default=0, ge=0)
    duration_ms: int = Field(gt=0, le=SOURCE_WINDOW_MAX_MS)
    expected: ExpectedLabel | None = None
    split: Literal["development", "held_out"] = "development"
    run_report: Path | None = None
    packet_path: Path | None = None
    artifact_path: Path | None = None
    owner_reviews: list[OwnerReview] = Field(default_factory=list)

    @model_validator(mode="after")
    def bounded_label(self) -> Self:
        if (
            self.expected
            and self.expected.end_ms is not None
            and self.expected.end_ms > self.duration_ms
        ):
            raise ValueError("Expected interval extends beyond the supplied source window")
        return self


class EvaluationManifest(EvaluationModel):
    schema_version: Literal[1] = 1
    evaluation_id: str = Field(min_length=1, max_length=100)
    max_cases: int = Field(default=10, gt=0, le=MAXIMUM_MANIFEST_CASES)
    max_total_invocations: int = Field(default=6, ge=0, le=15)
    max_invocations_per_case: int = Field(default=MAXIMUM_CASE_INVOCATIONS, gt=0, le=3)
    cases: list[EvaluationCase] = Field(default_factory=list, max_length=MAXIMUM_MANIFEST_CASES)

    @model_validator(mode="after")
    def bounded_cases(self) -> Self:
        if len(self.cases) > self.max_cases:
            raise ValueError("Manifest exceeds its case budget")
        if len({case.case_id for case in self.cases}) != len(self.cases):
            raise ValueError("Evaluation case identifiers must be unique")
        return self


class CaseRunner(Protocol):
    def __call__(self, case: EvaluationCase, *, max_invocations: int, work_root: Path) -> Path:
        """Honor the invocation ceiling and return the pipeline's persisted run report."""
        ...
