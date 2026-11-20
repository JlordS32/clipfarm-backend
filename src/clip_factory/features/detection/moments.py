import hashlib
import re
from typing import Protocol

import numpy as np
from pydantic import BaseModel, ConfigDict

from clip_factory.features.processing import Transcript

HYPE_WORDS = re.compile(
    r"\b(no way|oh my god|omg|what|wait|bro|let'?s go|holy|insane|crazy|yo+|wtf|dude|look at|nah|run|go go)\b",
    re.IGNORECASE,
)


class Candidate(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    candidate_id: str
    source_digest: str = ""
    start_ms: int
    end_ms: int
    score: float
    producer: str = "heuristic-v1"
    score_meaning: str = "relative activity within this source; not a probability"


class MomentDetector(Protocol):
    def detect(
        self, transcript: Transcript, energy: list[float], duration_ms: int
    ) -> list[Candidate]: ...


class CandidateRanker(Protocol):
    def rank(self, candidates: list[Candidate]) -> list[Candidate]: ...


class ScoreRanker:
    def rank(self, candidates: list[Candidate]) -> list[Candidate]:
        if len({c.source_digest for c in candidates}) > 1:
            raise ValueError("Relative activity scores cannot rank different sources together")
        if any(c.producer != "heuristic-v1" for c in candidates):
            raise ValueError("Unsupported score producer")
        return sorted(candidates, key=lambda c: (-c.score, c.start_ms, c.candidate_id))


class HeuristicDetector:
    def __init__(self, window_ms: int = 25000, top: int = 3) -> None:
        self.window_ms = window_ms
        self.top = top

    def detect(
        self, transcript: Transcript, energy: list[float], duration_ms: int
    ) -> list[Candidate]:
        if not energy or duration_ms <= 0:
            return []
        levels = np.asarray(energy, dtype=float)
        local_level = np.convolve(
            levels, np.ones(min(30, len(levels))) / min(30, len(levels)), mode="same"
        )
        jumps = levels - local_level
        loud = np.maximum((jumps - np.median(jumps)) / (jumps.std() + 1e-9), 0)
        loud = np.convolve(loud, np.ones(min(3, len(loud))) / min(3, len(loud)), mode="same")
        hype = np.zeros(len(levels))
        for word in transcript.words:
            if HYPE_WORDS.search(word.text):
                hype[min(word.start_ms // 1000, len(levels) - 1)] += 1
        hype = np.convolve(hype, np.ones(min(5, len(hype))) / min(5, len(hype)), mode="same")
        keyword_weight = 0.8
        scores = loud + keyword_weight * np.maximum(
            (hype - np.median(hype)) / (hype.std() + 1e-9), 0
        )
        candidates: list[Candidate] = []
        for second in np.argsort(-scores, kind="stable"):
            if scores[second] <= 0 or len(candidates) == self.top:
                break
            start = max(0, int(second) * 1000 - round(0.55 * self.window_ms))
            end = min(duration_ms, start + self.window_ms)
            words = [w for w in transcript.words if w.start_ms >= start and w.end_ms <= end]
            if words:
                start = max(0, words[0].start_ms - 300)
                end = min(duration_ms, words[-1].end_ms + 600)
            minimum_ms = 15000
            end = min(duration_ms, start + self.window_ms, max(end, start + minimum_ms))
            if any(start < c.end_ms and end > c.start_ms for c in candidates):
                continue
            identity = f"{transcript.source_digest}:{start}:{end}:heuristic-v1"
            candidates.append(
                Candidate(
                    source_digest=transcript.source_digest,
                    candidate_id=hashlib.sha256(identity.encode()).hexdigest(),
                    start_ms=start,
                    end_ms=end,
                    score=float(scores[second]),
                )
            )
        return candidates
