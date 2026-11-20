import math
from typing import Protocol

from pydantic import BaseModel, ConfigDict, Field, model_validator

from clip_factory.features.processing import Transcript

DEFAULT_DETECTOR_ID = "heuristic-v1"
DEFAULT_RANKER_ID = "source-relative-v1"


class Candidate(BaseModel):
    model_config = ConfigDict(
        extra="forbid", frozen=True, strict=True, allow_inf_nan=False, revalidate_instances="always"
    )
    candidate_id: str = Field(min_length=1)
    source_digest: str = ""
    start_ms: int = Field(ge=0)
    end_ms: int = Field(gt=0)
    score: float
    producer: str = DEFAULT_DETECTOR_ID
    score_meaning: str = "relative activity within this source; not a probability"

    @model_validator(mode="after")
    def ordered_bounds(self) -> "Candidate":
        if self.start_ms >= self.end_ms:
            raise ValueError("Candidate interval must be positive")
        return self


class MomentDetector(Protocol):
    def detect(
        self, transcript: Transcript, energy: list[float], duration_ms: int
    ) -> list[Candidate]: ...


class CandidateRanker(Protocol):
    def rank(self, candidates: list[Candidate]) -> list[Candidate]: ...


def validate_proposals(proposals: list[Candidate], source_digest: str, duration_ms: int) -> None:
    identities: set[str] = set()
    for candidate in proposals:
        Candidate.model_validate(candidate)
        if (
            not candidate.candidate_id
            or candidate.candidate_id in identities
            or candidate.source_digest != source_digest
            or not 0 <= candidate.start_ms < candidate.end_ms <= duration_ms
            or not math.isfinite(candidate.score)
        ):
            raise ValueError("Invalid detector proposal identity, source, bounds or score")
        identities.add(candidate.candidate_id)


def validate_ranking(proposals: list[Candidate], ranked: list[Candidate]) -> None:
    known = {candidate.candidate_id: candidate.model_dump() for candidate in proposals}
    identities: set[str] = set()
    for candidate in ranked:
        Candidate.model_validate(candidate)
        if (
            candidate.candidate_id in identities
            or known.get(candidate.candidate_id) != candidate.model_dump()
        ):
            raise ValueError("Ranker must reference unchanged, unique detector proposals")
        identities.add(candidate.candidate_id)
